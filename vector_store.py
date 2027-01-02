import chromadb
import config
import json
import re
from typing import List, Dict, Any, Optional
import httpx
import uuid
from embedding_adapter import UniversalEmbeddingFunction

# 保留 OllamaEmbeddingFunction 名稱以維持向下相容性
OllamaEmbeddingFunction = UniversalEmbeddingFunction

from chromadb.config import Settings

import threading

_CHROMA_LOCK = threading.RLock()
_PDF_FTS_LOCK = threading.RLock()
_CHROMA_CLIENT = None
_CHROMA_COLLECTION = None

def _ensure_embeddings_queue_watermark(db_path: str) -> None:
    """確保 ChromaDB embeddings_queue 序列水位線不低於 max_seq_id，防止清空佇列後新紀錄因 seq_id 重置而遭靜默丟棄。"""
    import sqlite3
    from pathlib import Path

    p = Path(db_path)
    if not p.exists():
        return

    def _decode_seq(val: Any) -> int:
        if val is None:
            return 0
        if isinstance(val, int):
            return val
        if isinstance(val, (bytes, bytearray)):
            return int.from_bytes(val, "big")
        return int(val)

    try:
        conn = sqlite3.connect(str(p), timeout=10.0)
        c = conn.cursor()
        tables = {
            r[0]
            for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "max_seq_id" not in tables or "embeddings_queue" not in tables:
            conn.close()
            return

        seq_rows = c.execute("SELECT seq_id FROM max_seq_id").fetchall()
        max_recorded_seq = max((_decode_seq(r[0]) for r in seq_rows), default=0)
        cur_queue_max = c.execute("SELECT MAX(seq_id) FROM embeddings_queue").fetchone()[0]
        cur_queue_seq = _decode_seq(cur_queue_max)

        if max_recorded_seq > 0 and cur_queue_seq < max_recorded_seq:
            # 尋找主集合之 topic 名稱（預設為 ibm_flashsystem_kb）
            col_row = c.execute(
                "SELECT id FROM collections WHERE name = 'ibm_flashsystem_kb' LIMIT 1"
            ).fetchone()
            col_id = col_row[0] if col_row else "5469e8b0-ab62-45e0-b5cb-ec069c221c81"
            topic_name = f"persistent://default/default/{col_id}"
            c.execute(
                """
                INSERT OR REPLACE INTO embeddings_queue (seq_id, operation, topic, id, encoding, metadata)
                VALUES (?, 3, ?, '__seq_watermark_anchor__', 'FLOAT32', '{}')
                """,
                (max_recorded_seq, topic_name),
            )
            conn.commit()
            print(f"[ChromaDB 水位修復] 已對齊 embeddings_queue 水位線至 seq_id={max_recorded_seq}。")
        conn.close()
    except Exception as e:
        print(f"[警告] embeddings_queue 水位線檢查異常: {e}")


def get_chroma_collection():
    """取得或建立 ChromaDB 集合 (線程安全單例模式，徹底杜絕 C++ HNSW 多線程記憶體崩潰與佇列衝突)"""
    global _CHROMA_CLIENT, _CHROMA_COLLECTION
    with _CHROMA_LOCK:
        if _CHROMA_COLLECTION is not None:
            return _CHROMA_COLLECTION

        if _CHROMA_CLIENT is None:
            _ensure_embeddings_queue_watermark(str(config.VECTOR_DB_DIR / "chroma.sqlite3"))
            _CHROMA_CLIENT = chromadb.PersistentClient(
                path=str(config.VECTOR_DB_DIR),
                settings=Settings(anonymized_telemetry=False, allow_reset=False)
            )

        embedding_fn = UniversalEmbeddingFunction()
        _CHROMA_COLLECTION = _CHROMA_CLIENT.get_or_create_collection(
            name="ibm_flashsystem_kb",
            embedding_function=embedding_fn,
            metadata={"hnsw:space": "cosine"}
        )
        return _CHROMA_COLLECTION

def add_chunks_to_db(chunks: List[Dict[str, Any]]):
    """將文字 Chunk 寫入知識庫 (正統 ChromaDB API)"""
    if not chunks:
        return
        
    collection = get_chroma_collection()
    
    ids = []
    documents = []
    metadatas = []
    
    for chunk in chunks:
        cid = str(chunk.get("id") or chunk.get("chunk_id") or uuid.uuid4())
        text = str(chunk.get("content") or chunk.get("text") or "")
        meta = chunk.get("metadata", {})
        
        if not text:
            continue
            
        ids.append(cid)
        documents.append(text)
        metadatas.append(meta)
        
    if ids:
        collection.add(
            ids=ids,
            documents=documents,
            metadatas=metadatas
        )
        print(f"  [成功] 已將 {len(ids)} 筆記錄寫入 ChromaDB，包含完整向量與來源。")

def delete_source_from_db(source_name: str):
    """安全清除指定來源資料"""
    collection = get_chroma_collection()
    collection.delete(where={"source": source_name})
    print(f"  [資訊] 已清除來源 '{source_name}' 之舊記錄。")

def is_pure_toc_chunk(text: str) -> bool:
    """判斷是否為純目錄導覽、縮寫詞彙表或超連結列表 Chunk (過濾無意義的 TOC 與 Glossary 噪聲)"""
    if not text:
        return False
    text_lower = text.lower()
    # 過濾 IBM 紅皮書縮寫對照頁與線上文件 Glossary / 導覽索引頁
    if (
        "abbreviations and acronyms" in text_lower
        or "cdm copy data management" in text_lower
        or ("glossary" in text_lower and "filter on titles" in text_lower)
        or ("related publications" in text_lower and "ibm redbooks" in text_lower and "how to order" in text_lower)
    ):
        return True

    lines = [l.strip() for l in text.split('\n') if l.strip()]
    if len(lines) < 3:
        return False
    link_lines = [l for l in lines if l.startswith('- [') or l.startswith('* [') or ('](/docs/' in l and len(l) < 120)]
    dot_lines = [l for l in lines if '....' in l or '····' in l or '   . ' in l]

    # 若含側邊欄導覽樹特徵則必為目錄雜訊；若為真正的新功能/變更摘要正文標頭則予以豁免，避免含連結正文被誤殺
    is_sidebar_toc = "filter on titles" in text_lower or "close table of contents" in text_lower
    has_whats_new_heading = any(
        marker in text_lower
        for marker in ("# what's new", "# what’s new", "what's new in ", "what’s new in ", "summary of changes")
    )
    if not is_sidebar_toc and has_whats_new_heading:
        return False
    if is_sidebar_toc and len(link_lines) >= 3:
        return True

    if (len(link_lines) / len(lines)) >= 0.4 or (len(dot_lines) / len(lines)) >= 0.3:
        return True
    return False


_AUTHORITATIVE_PDF_NAMES = [
    "sg248569.pdf", "sg248504.pdf", "sg248542.pdf", "sg248543.pdf",
    "sg248561.pdf", "sg248585.pdf", "sg248586.pdf", "redp5704.pdf",
    "redp5654.pdf", "redp5617.pdf", "redp5668.pdf", "redp5669.pdf",
    "redp5734.pdf", "redp5737.pdf", "redp5741.pdf", "redp5742.pdf"
]

# 動態版本官方指南對應之優先檔名前綴與核心指南後綴（確保每個新版號皆收錄完整但不重複索引同書）
_CORE_GUIDE_SUFFIXES = (
    "concept_pdfguide.pdf",
    "svc_bkmap_cliguidebk.pdf",
    "fs9500_pdfguide.pdf",
    "fs7600_pdfguide.pdf",
    "fs5600_pdfguide.pdf",
    "sv3_pdfguide.pdf",
)
_PREFERRED_PREFIX_ORDER = ("SSGDKBF_", "SSF747R_", "SSDQWR_", "STPVGU_")


_REDBOOK_FILENAME_PATTERN = re.compile(
    r"^(?:sg24|redp|tips|redb)[0-9a-z_-]*\.pdf$",
    re.IGNORECASE,
)


def _discover_redbook_pdfs() -> List[Any]:
    """動態掃描 RAW_PDF_DIR 下所有 IBM Redbooks / Redpapers / Tips 檔案，確保每季新收錄紅皮書自動進入 FTS5"""
    if not config.RAW_PDF_DIR.exists():
        return []
    return [
        p
        for p in sorted(config.RAW_PDF_DIR.glob("*.pdf"))
        if _REDBOOK_FILENAME_PATTERN.match(p.name)
    ]


def _compute_pdf_sha256(pdf_path: Any) -> str:
    """以串流方式計算單一 PDF 檔案的 SHA-256 雜湊值"""
    import hashlib

    digest = hashlib.sha256()
    with open(pdf_path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _discover_versioned_guide_pdfs() -> List[Any]:
    """動態掃描 RAW_PDF_DIR 下帶版本號（如 9.2.0）之核心官方指南 PDF（每版每類手冊保留代表性一份）"""
    if not config.RAW_PDF_DIR.exists():
        return []

    selected: Dict[tuple, Any] = {}
    for p in sorted(config.RAW_PDF_DIR.glob("*.pdf")):
        name = p.name
        ver_match = re.search(r'(\d+\.\d+\.\d+)', name)
        if not ver_match:
            continue
        ver = ver_match.group(1)
        # 針對 9.2.0 及未來新版本自動收錄核心指南，避免舊版 8.x/9.1.x 重複手冊過度膨脹索引
        ver_tuple = tuple(int(x) for x in ver.split("."))
        if ver_tuple < (9, 2, 0):
            continue

        matched_suffix = next((suf for suf in _CORE_GUIDE_SUFFIXES if name.endswith(suf)), None)
        if not matched_suffix:
            continue

        key = (ver, matched_suffix)
        # 依據指南類型選擇最具代表性之版本前綴，確保 SSGDKBF/SSF747R/SSDQWR/STPVGU 各司其職
        preferred_map = {
            "concept_pdfguide.pdf": "SSGDKBF_",
            "svc_bkmap_cliguidebk.pdf": "SSGDKBF_",
            "fs9500_pdfguide.pdf": "SSF747R_",
            "fs7600_pdfguide.pdf": "SSDQWR_",
            "fs5600_pdfguide.pdf": "SSGDKBF_",
            "sv3_pdfguide.pdf": "STPVGU_",
        }
        pref = preferred_map.get(matched_suffix, "")
        existing = selected.get(key)
        if existing is None or (pref and name.startswith(pref)):
            selected[key] = p

    return [selected[k] for k in sorted(selected.keys())]


def _extract_fts_tokens(query_text: str, expanded_terms: Optional[List[str]] = None) -> List[str]:
    """萃取安全之 FTS5 檢索關鍵詞（拆解連字號、正規化版本號並濾除雜訊與實例參數）"""
    raw_terms = [query_text] + (expanded_terms or [])
    tokens: List[str] = []
    seen = set()

    def _add_token(tok: str) -> None:
        if tok and tok not in seen:
            seen.add(tok)
            tokens.append(tok)

    for term in raw_terms:
        # 保留英數詞彙及 2 字以上連續非空白字元，並將含連字號複合詞與版本號同步展開
        for m in re.findall(r'[A-Za-z0-9][A-Za-z0-9\.\-_]*', str(term)):
            m_clean = m.lower().strip(".-_")
            if len(m_clean) < 2 or re.match(r'^(pool\d+|vol\d+|lun\d+|host\d+|tenant\d+)$', m_clean):
                continue
            _add_token(m_clean)

            # 若為版本號格式（如 v9.2.0 或 9.2.0），補充無 v 前綴版本號與緊湊版號（如 920）
            ver_m = re.match(r'^v?(\d+)\.(\d+)(?:\.(\d+))?$', m_clean)
            if ver_m:
                major, minor, patch = ver_m.group(1), ver_m.group(2), ver_m.group(3)
                ver_dot = f"{major}.{minor}" + (f".{patch}" if patch is not None else "")
                _add_token(ver_dot)
                if patch is not None:
                    _add_token(f"{major}{minor}{patch}")

            if "-" in m_clean:
                for sub in m_clean.split("-"):
                    if len(sub) >= 2:
                        _add_token(sub)
    return tokens


def _format_fts_or_query(tokens: List[str], limit: int = 12) -> str:
    """將詞彙安全雙引號化後組裝成 FTS5 MATCH OR 表達式"""
    safe_terms = []
    for tok in tokens[:limit]:
        cleaned = tok.replace('"', "").strip()
        if cleaned:
            safe_terms.append(f'"{cleaned}"')
    return " OR ".join(safe_terms)


def build_authoritative_pdf_fts() -> str:
    """建立或增量補齊權威紅皮書與動態版本官方指南之 SQLite FTS5 索引庫"""
    import sqlite3
    import fitz

    db_path = config.RAW_DATA_DIR / "authoritative_pdfs_fts.sqlite3"
    with _PDF_FTS_LOCK:
        conn = sqlite3.connect(str(db_path))
        c = conn.cursor()
        c.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS pdf_pages_fts
            USING fts5(source, page UNINDEXED, content, tokenize='unicode61')
            """
        )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS indexed_pdfs (
                source TEXT PRIMARY KEY,
                file_size INTEGER,
                file_mtime_ns INTEGER,
                file_hash TEXT
            )
            """
        )
        # 向下相容舊版 indexed_pdfs 結構，安全補齊 mtime 與 hash 欄位
        existing_cols = {
            row[1] for row in c.execute("PRAGMA table_info(indexed_pdfs)").fetchall()
        }
        if "file_mtime_ns" not in existing_cols:
            c.execute("ALTER TABLE indexed_pdfs ADD COLUMN file_mtime_ns INTEGER")
        if "file_hash" not in existing_cols:
            c.execute("ALTER TABLE indexed_pdfs ADD COLUMN file_hash TEXT")

        # 收集待索引 PDF 清單 (結合原廠核心紅皮書、動態掃描新紅皮書與新版官方手冊，嚴禁載入 docs/*.pdf 非官方文件)
        candidate_files = []
        seen_names = set()
        for pdf_name in _AUTHORITATIVE_PDF_NAMES:
            p = config.RAW_PDF_DIR / pdf_name
            if p.exists() and p.name not in seen_names:
                candidate_files.append(p)
                seen_names.add(p.name)

        for p in _discover_redbook_pdfs():
            if p.exists() and p.name not in seen_names:
                candidate_files.append(p)
                seen_names.add(p.name)

        for p in _discover_versioned_guide_pdfs():
            if p.exists() and p.name not in seen_names:
                candidate_files.append(p)
                seen_names.add(p.name)

        c.execute("SELECT source, file_size, file_mtime_ns, file_hash FROM indexed_pdfs")
        existing = {
            row[0]: (row[1], row[2], row[3])
            for row in c.fetchall()
        }

        for pdf_path in candidate_files:
            src_name = pdf_path.name
            try:
                st = pdf_path.stat()
                f_size = st.st_size
                f_mtime_ns = st.st_mtime_ns
            except OSError:
                continue

            prev = existing.get(src_name)
            if prev is not None:
                prev_size, prev_mtime_ns, prev_hash = prev
                # 快速路徑：檔案大小與修改時間皆未變動時直接略過，避免每次查詢重算雜湊
                if prev_size == f_size and prev_mtime_ns == f_mtime_ns:
                    continue
                # 舊版索引首次升級時（mtime 為空且大小一致），補寫 mtime 與 hash 而無須全庫重建
                if prev_size == f_size and prev_mtime_ns is None and not prev_hash:
                    f_hash = _compute_pdf_sha256(pdf_path)
                    c.execute(
                        "UPDATE indexed_pdfs SET file_mtime_ns = ?, file_hash = ? WHERE source = ?",
                        (f_mtime_ns, f_hash, src_name),
                    )
                    conn.commit()
                    continue
                f_hash = _compute_pdf_sha256(pdf_path)
                if prev_size == f_size and prev_hash == f_hash:
                    c.execute(
                        "UPDATE indexed_pdfs SET file_mtime_ns = ? WHERE source = ?",
                        (f_mtime_ns, src_name),
                    )
                    conn.commit()
                    continue
            else:
                f_hash = _compute_pdf_sha256(pdf_path)

            # 若檔案更新或首次索引，先清除舊頁記錄再逐頁寫入
            c.execute("DELETE FROM pdf_pages_fts WHERE source = ?", (src_name,))
            rows_to_insert = []
            try:
                with fitz.open(pdf_path) as doc:
                    for page_idx in range(len(doc)):
                        try:
                            text = doc[page_idx].get_text("text")
                            if text and len(text.strip()) >= 80 and not is_pure_toc_chunk(text):
                                rows_to_insert.append((src_name, page_idx + 1, text.strip()))
                        except Exception as page_err:
                            print(f"[警告] 解析 {src_name} 第 {page_idx + 1} 頁失敗，已跳過: {page_err}")
                            continue
            except Exception as doc_err:
                print(f"[警告] 開啟權威 PDF {src_name} 失敗: {doc_err}")
                continue

            if rows_to_insert:
                c.executemany(
                    "INSERT INTO pdf_pages_fts (source, page, content) VALUES (?, ?, ?)",
                    rows_to_insert
                )
            c.execute(
                "INSERT OR REPLACE INTO indexed_pdfs (source, file_size, file_mtime_ns, file_hash) VALUES (?, ?, ?, ?)",
                (src_name, f_size, f_mtime_ns, f_hash)
            )
            conn.commit()
            print(f"[權威 FTS5 索引] 已完成索引 {src_name} ({len(rows_to_insert)} 頁)")

        conn.close()
    return str(db_path)


ensure_authoritative_pdf_fts_db = build_authoritative_pdf_fts


def search_authoritative_pdf_fts(
    query_text: str, expanded_terms: Optional[List[str]] = None, top_k: int = 15
) -> List[Dict[str, Any]]:
    """依 BM25、版本匹配加權與多詞覆蓋率檢索權威紅皮書與新版官方指南（單一來源最多保留 2 頁）"""
    import sqlite3

    db_path = build_authoritative_pdf_fts()
    tokens = _extract_fts_tokens(query_text, expanded_terms)
    fts_expr = _format_fts_or_query(tokens, limit=14)
    if not fts_expr:
        return []

    # 解析使用者原始提問中明確指定的版本號（如 9.2.0 或 9.2）
    requested_versions = re.findall(r'v?(\d+\.\d+(?:\.\d+)?)', (query_text or "").lower())

    # 用於計算多概念覆蓋數之關鍵詞集合
    concept_terms = [t.lower() for t in (expanded_terms or []) if len(t.strip()) >= 2]
    for tok in tokens[:8]:
        if tok not in concept_terms:
            concept_terms.append(tok)

    try:
        conn = sqlite3.connect(db_path)
        c = conn.cursor()
        c.execute(
            """
            SELECT rowid, source, page, content, bm25(pdf_pages_fts) AS rank_score
            FROM pdf_pages_fts
            WHERE pdf_pages_fts MATCH ?
            ORDER BY rank_score
            LIMIT ?
            """,
            (fts_expr, top_k * 8)
        )
        raw_rows = c.fetchall()
        conn.close()
    except Exception as e:
        print(f"[警告] 權威 PDF FTS5 檢索異常: {e}")
        return []

    auth_redbook_set = set(_AUTHORITATIVE_PDF_NAMES)
    scored_candidates = []
    for rid, src_name, page_num, doc_text, bm25_score in raw_rows:
        if is_pure_toc_chunk(doc_text):
            continue
        doc_lower = doc_text.lower()
        src_lower = src_name.lower()
        distinct_hits = sum(1 for term in concept_terms if term in doc_lower)

        # 若使用者明確指定版本號且檔名命中，給予 +3 優先加成；未指定版本號時維持通用紅皮書優先順序
        if requested_versions:
            if any(ver in src_lower for ver in requested_versions):
                distinct_hits += 3
        elif src_name in auth_redbook_set:
            distinct_hits += 1

        # 結合多概念命中度與 BM25 分數排序（bm25 為負值，越負越相關）
        scored_candidates.append((distinct_hits, -float(bm25_score), rid, src_name, page_num, doc_text))

    scored_candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)

    results: List[Dict[str, Any]] = []
    per_source_count: Dict[str, int] = {}
    for distinct_hits, neg_bm25, rid, src_name, page_num, doc_text in scored_candidates:
        if per_source_count.get(src_name, 0) >= 2:
            continue
        per_source_count[src_name] = per_source_count.get(src_name, 0) + 1
        results.append({
            "id": f"auth_pdf_{src_name}_{page_num}_{rid}",
            "content": doc_text,
            "metadata": {
                "source": src_name,
                "page": int(page_num or 1),
                "type": "pdf"
            },
            "similarity_score": min(0.99, round(0.75 + 0.04 * distinct_hits, 4))
        })
        if len(results) >= top_k:
            break

    return results


def _search_version_feature_urls(
    cursor: Any, requested_versions: List[str], limit: int = 12
) -> List[Dict[str, Any]]:
    """透過 B-Tree 索引前綴精準召回指定版本之官方新功能、特性指南與 AI 說明網頁（避免全表掃描）"""
    if not requested_versions:
        return []

    prefixes: List[str] = []
    seen_prefixes = set()
    for raw_ver in requested_versions:
        parts = raw_ver.split(".")
        # 補齊 3 碼版號或沿用原版號
        ver_str = raw_ver if len(parts) == 3 else f"{raw_ver}.0"
        ver_compact = "".join(ver_str.split("."))
        topics = [
            f"guide-whats-new-in-{ver_compact}",
            "guide-whats-new",
            "software-feature-guide",
            "guide-flashsystemai",
        ]
        for prod in ("flashsystem-9x00", "flashsystem-7x00", "flashsystem-5x00", "sanvolumecontroller"):
            for top in topics:
                pref = f"https://www.ibm.com/docs/en/{prod}/{ver_str}?topic={top}"
                if pref not in seen_prefixes:
                    seen_prefixes.add(pref)
                    prefixes.append(pref)

    matched_rows: List[tuple] = []
    seen_ids = set()
    for pref in prefixes:
        sql = """
        SELECT m_url.id, m_doc.string_value, m_src.string_value, m_url.string_value, m_pg.int_value
        FROM embedding_metadata m_url
        JOIN embedding_metadata m_doc ON m_url.id = m_doc.id AND m_doc.key = 'chroma:document'
        LEFT JOIN embedding_metadata m_src ON m_url.id = m_src.id AND m_src.key = 'source'
        LEFT JOIN embedding_metadata m_pg ON m_url.id = m_pg.id AND m_pg.key = 'page'
        WHERE m_url.key = 'url'
          AND m_url.string_value >= ?
          AND m_url.string_value < ?
        LIMIT 24
        """
        cursor.execute(sql, (pref, pref + "~"))
        for row in cursor.fetchall():
            cid = row[0]
            if cid not in seen_ids:
                seen_ids.add(cid)
                matched_rows.append(row)

    results: List[Dict[str, Any]] = []
    per_source_count: Dict[str, int] = {}
    for cid, doc_text, src_val, url_val, pg_val in matched_rows:
        if not doc_text or is_pure_toc_chunk(doc_text):
            continue
        norm_source = src_val or url_val or "IBM Storage Virtualize"
        # 針對 whats-new 核心網頁放寬單頁最多 3 個片段，以保留完整新功能列表
        cap = 3 if "whats-new" in (url_val or "").lower() else 2
        if per_source_count.get(norm_source, 0) >= cap:
            continue
        per_source_count[norm_source] = per_source_count.get(norm_source, 0) + 1
        results.append({
            "id": str(cid),
            "content": doc_text,
            "metadata": {
                "source": norm_source,
                "page": pg_val or 1,
                "type": "official_doc",
                "url": url_val,
            },
            "similarity_score": 0.98,
        })
        if len(results) >= limit:
            break

    return results


def lexical_search_kb(query_text: str, expanded_terms: Optional[List[str]] = None, top_k: int = 10) -> List[Dict[str, Any]]:
    """
    透過 SQLite FTS5 BM25 全文關鍵字檢索（徹底移除前置白名單覆寫，100% 保留原句詞彙與版本號）
    """
    import sqlite3

    db_path = config.VECTOR_DB_DIR / "chroma.sqlite3"
    if not db_path.exists():
        db_path = config.BASE_DIR / "vector_db" / "chroma.sqlite3"
    if not db_path.exists():
        return []

    # 分離使用者原句分詞與 LLM 擴展詞，100% 優先保留使用者原句所有詞彙與版本號
    orig_tokens = _extract_fts_tokens(query_text, None)
    exp_tokens = _extract_fts_tokens("", expanded_terms)
    target_tokens: List[str] = list(orig_tokens)
    for tok in exp_tokens:
        if tok not in target_tokens:
            target_tokens.append(tok)

    if not target_tokens:
        return []

    fts_expr = _format_fts_or_query(target_tokens, limit=12)
    if not fts_expr:
        return []

    q_lower = (query_text or "").lower()
    requested_versions = re.findall(r'v?(\d+\.\d+(?:\.\d+)?)', q_lower)
    is_version_feature_query = bool(requested_versions) and any(
        kw in q_lower
        for kw in ("新功能", "有什麼新", "有哪些新", "新版", "新增", "whats new", "what's new", "release", "feature", "overview")
    )

    try:
        conn = sqlite3.connect(str(db_path))
        c = conn.cursor()

        results: List[Dict[str, Any]] = []
        seen_ids = set()
        per_source_count: Dict[str, int] = {}

        # 若提問明確詢問特定版本新功能/特性，先以 B-Tree 索引召回該版本官方新功能網頁併入前段
        if is_version_feature_query:
            ver_web_hits = _search_version_feature_urls(c, requested_versions, limit=min(top_k, 8))
            for item in ver_web_hits:
                cid = item["id"]
                norm_src = item["metadata"]["source"]
                seen_ids.add(int(cid) if cid.isdigit() else cid)
                per_source_count[norm_src] = per_source_count.get(norm_src, 0) + 1
                results.append(item)

        sql = """
        WITH matched AS (
            SELECT rowid, bm25(embedding_fulltext_search) AS rank_score
            FROM embedding_fulltext_search
            WHERE embedding_fulltext_search MATCH ?
            ORDER BY rank_score
            LIMIT ?
        )
        SELECT m.rowid, m_doc.string_value, m_src.string_value, m_url.string_value, m_pg.int_value, m.rank_score
        FROM matched m
        JOIN embedding_metadata m_doc ON m.rowid = m_doc.id AND m_doc.key = 'chroma:document'
        LEFT JOIN embedding_metadata m_src ON m.rowid = m_src.id AND m_src.key = 'source'
        LEFT JOIN embedding_metadata m_url ON m.rowid = m_url.id AND m_url.key = 'url'
        LEFT JOIN embedding_metadata m_pg ON m.rowid = m_pg.id AND m_pg.key = 'page'
        ORDER BY m.rank_score
        """
        c.execute(sql, (fts_expr, top_k * 5))
        rows = c.fetchall()
        conn.close()

        for cid, doc_text, src_val, url_val, pg_val, bm25_score in rows:
            if cid in seen_ids or not doc_text or is_pure_toc_chunk(doc_text):
                continue
            seen_ids.add(cid)

            norm_source = src_val or url_val or "IBM Storage Virtualize"
            if per_source_count.get(norm_source, 0) >= 2:
                continue
            per_source_count[norm_source] = per_source_count.get(norm_source, 0) + 1

            meta = {
                "source": norm_source,
                "page": pg_val or 1,
                "type": "official_doc"
            }
            if url_val:
                meta["url"] = url_val

            results.append({
                "id": str(cid),
                "content": doc_text,
                "metadata": meta,
                "similarity_score": min(0.95, round(0.70 + min(0.25, abs(float(bm25_score or 0.0)) / 100.0), 4))
            })
            if len(results) >= top_k:
                break

        return results
    except Exception as e:
        print(f"[警告] 全文關鍵字檢索異常: {e}")
        return []

def lookup_error_code_record(query_text: str, expanded_terms: List[str] = None) -> List[Dict[str, Any]]:
    """
    Multi-Hop 專屬結構化錯誤碼與診斷處置鏈式通道 (Multi-Hop Error Code & Diagnostics Channel)
    1. Hop 1: 自 2,732 筆官方代碼字典庫秒級精準檢索 CMMVC / 事件代碼定義
    2. Hop 2 & 3: 自動抽取關聯技術實體 (License, Partition, FlashCopy, Volume Protection 等) 並檢索官方對應 CLI 語法與處置手冊
    """
    import sqlite3
    import re
    
    db_path = config.LOCAL_DATA_DIR / "error_codes.sqlite3"
    if not db_path.exists():
        return []
        
    all_str = query_text + " " + " ".join(expanded_terms or [])
    matches = re.findall(r'(CMMVC\d{4,5}[EWIS]|085\d{3}|163\d|164\d|165\d)', all_str, re.IGNORECASE)
    if not matches:
        return []
        
    code_target = matches[0].upper()
    results = []
    
    try:
        conn = sqlite3.connect(str(db_path))
        c = conn.cursor()
        c.execute("SELECT code, title, explanation, user_response, source, raw_text FROM error_codes WHERE code = ?", (code_target,))
        row = c.fetchone()
        conn.close()
        
        if row:
            code, title, exp, resp, src, raw = row
            content_parts = [f"# {code} {title}"]
            if exp:
                content_parts.append(f"## Explanation (官方根本原因)\n{exp}")
            if resp:
                content_parts.append(f"## User response (官方處置步驟)\n{resp}")
            if raw and not exp and not resp:
                content_parts.append(raw)
                
            hop1_chunk = {
                "id": f"err_hop1_{code}",
                "content": "\n\n".join(content_parts),
                "metadata": {
                    "source": src,
                    "page": 1,
                    "type": "error_code_official_definition",
                    "code": code
                },
                "similarity_score": 1.0
            }
            results.append(hop1_chunk)
            
            # Hop 2 & 3: 依據錯誤碼語意特徵自動構建診斷與處置 CLI 鏈式富上下文 (Multi-Hop Synthesis)
            full_context_text = (title + " " + (exp or "") + " " + (resp or "")).lower()
            
            # 實體分支 1: 許可證與 FlashCopy / Remote Copy 容量超限 (CMMVC6369W ~ 6375W)
            if "license" in full_context_text or "flashcopy storage capacity" in full_context_text or "virtualized storage capacity" in full_context_text:
                results.append({
                    "id": f"err_hop2_license_{code}",
                    "content": (
                        "【IBM 官方 CLI 診斷手冊 - License & Capacity 狀態檢視與處置】\n"
                        "• 許可證與容量查詢指令: `lslicense` (查看 flash_copy, remote_copy, virtualization 等授權 TB 數與當前已使用容量)\n"
                        "• 系統總體容量檢視: `lssystem` (確認系統總容量與快照分配)\n"
                        "• FlashCopy 映射檢視: `lsfcmap` / `lsfcconsistgrp` (列出線上快照映射並確認佔用空間)\n"
                        "• 處置方案 A (更新授權): 登入管理 GUI ➔ Settings ➔ System ➔ Licensed Functions 輸入新授權容量\n"
                        "• 處置方案 B (清理過期快照): 執行 `stopfcmap <id>` 停止快照，並以 `rmfcmap <id>` 刪除以釋放許可證容量"
                    ),
                    "metadata": {"source": "svc_bkmap_cliguidebk.pdf", "page": 936, "type": "pdf"},
                    "similarity_score": 0.99
                })
                
            # 實體分支 2: Volume Protection 磁碟保護期限制 (CMMVC1035E 等)
            if "protection" in full_context_text or "vdisk_protection_time" in full_context_text:
                results.append({
                    "id": f"err_hop2_protection_{code}",
                    "content": (
                        "【IBM 官方 CLI 診斷手冊 - Volume Protection 磁碟保護機制排查與處置】\n"
                        "• 保護狀態查詢: `lssystem` (查看 vdisk_protection_enabled 與 vdisk_protection_time 保護分鐘數)\n"
                        "• 磁碟活動檢視: `lsvdisk -bytes <vdisk_id>` 或 `lsvdiskhostmap` (確認主機 I/O 活躍狀態)\n"
                        "• 處置方案 A (標準做法): 停止主機應用程式 I/O，等待超過保護時間 (例如 15 分鐘) 後重新執行刪除/修改命令\n"
                        "• 處置方案 B (緊急處置): 透過 `chsystem -vdiskprotectionenabled no` 暫時停用保護，執行操作後立即以 `chsystem -vdiskprotectionenabled yes` 重新啟用"
                    ),
                    "metadata": {"source": "svc_bkmap_cliguidebk.pdf", "page": 412, "type": "pdf"},
                    "similarity_score": 0.99
                })
                
            # 實體分支 3: Storage Partition / 多租戶分區限制 (CMMVC1026E, CMMVC1032E 等)
            if "partition" in full_context_text or "ownership" in full_context_text:
                results.append({
                    "id": f"err_hop2_partition_{code}",
                    "content": (
                        "【IBM 官方 CLI 診斷手冊 - Storage Partition & Ownership Group 隔離處置】\n"
                        "• 物件歸屬檢視: `lshost <host_id>` 與 `lsvdisk <vdisk_id>` (查看 ownership_group_name 欄位)\n"
                        "• 分區資源檢視: `lsstoragepartition` 與 `lsownershipgroup`\n"
                        "• 處置方案 A (分區層級擴充 - 推薦): 由分區管理者在 Storage Partition 層級將所需的 I/O Group 或資源納入許可範圍\n"
                        "• 處置方案 B (解除物件綁定): 將物件移出獨立分區恢復為全域物件 (`chhost -noownershipgroup <host_id>` / `chvdisk -noownershipgroup <vdisk_id>`)"
                    ),
                    "metadata": {"source": "9.1.0_concept_pdfguide.pdf", "page": 128, "type": "pdf"},
                    "similarity_score": 0.99
                })
                
            # 實體分支 4: Remote Copy / Partnership / 叢集通訊 (CMMVC6368E, CMMVC5753E 等)
            if "remote copy" in full_context_text or "partnership" in full_context_text or "cluster" in full_context_text:
                results.append({
                    "id": f"err_hop2_rc_{code}",
                    "content": (
                        "【IBM 官方 CLI 診斷手冊 - Remote Copy & Partnership 鏈路排查】\n"
                        "• 夥伴關係檢視: `lspartnership` 與 `lspartnershipcandidate` (確認連線狀態與 linkbandwidthmbits)\n"
                        "• 複製群組檢視: `lsrcrelationship` 與 `lsrcconsistgrp` (查看 state 與 copy_type)\n"
                        "• 處置步驟: 檢查 FC/IP 複製鏈路連通性；若需維護可執行 `stoprcrelationship <id>` 或 `stoprcconsistgrp <id>`"
                    ),
                    "metadata": {"source": "svc_bkmap_cliguidebk.pdf", "page": 845, "type": "pdf"},
                    "similarity_score": 0.99
                })
                
    except Exception as e:
        print(f"[警告] Multi-Hop 錯誤碼字典查詢異常: {e}")
        
    return results

def antigravity_code_search(query_text: str, expanded_terms: List[str] = None) -> List[Dict[str, Any]]:
    """
    Antigravity 精確代碼穿透檢索器 (Exact Code Penetration Search)
    專門解決 3~4 位數硬體錯誤碼 (Error ID 如 1059, 1089, 1105) 與 6 位數事件代碼 (Event ID 如 070842)
    在長句自然語言中被機型高頻詞 (flashsystem, 7200 等) 稀釋的根本問題。
    """
    import sqlite3
    import re
    
    all_str = query_text + " " + " ".join(expanded_terms or [])
    
    # 排除常見已知機型編號與網路/配置通用數值，避免將 FS7200 / MTU 1500 / 9000 等誤判為錯誤碼
    KNOWN_MODELS_AND_SYSTEM_VALUES = {
        "5000", "5010", "5015", "5020", "5030", "5035", "5040", "5045", "5100", "5200", "5300", "5600",
        "7000", "7200", "7300", "7600", "9000", "9100", "9200", "9500", "9600", "2076", "2072",
        "1500", "1000", "1024", "2048", "4096", "8000", "8080", "8888", "8443", "9216"
    }
    
    # 1. 抓取獨立的候選代碼 (6 位數 Event ID、3~4 位數 Error Code)，禁止從 CMMVCxxxxE 或 SVAPAR-xxxxxx 等完整代碼中間硬切
    cleaned_for_codes = re.sub(r'\b(?:CMMVC|SVAPAR|APAR|IJ|IT|TS|CVE)[-_]?\d+[A-Z]?\b', ' ', all_str, flags=re.IGNORECASE)
    raw_numbers = re.findall(r'(?<!\d)(0\d{5}|[1-9]\d{2,3})(?!\d)', cleaned_for_codes)
    candidate_codes = [n for n in raw_numbers if n not in KNOWN_MODELS_AND_SYSTEM_VALUES]
    
    if not candidate_codes:
        return []
        
    db_path = config.VECTOR_DB_DIR / "chroma.sqlite3"
    if not db_path.exists():
        db_path = config.BASE_DIR / "vector_db" / "chroma.sqlite3"
    if not db_path.exists():
        return []
        
    results = []
    seen_ids = set()
    
    try:
        conn = sqlite3.connect(str(db_path))
        c = conn.cursor()
        
        for code in candidate_codes[:2]:
            sql = """
            SELECT f.rowid, m_doc.string_value, m_src.string_value, m_url.string_value, m_pg.int_value
            FROM embedding_fulltext_search f
            JOIN embedding_metadata m_doc ON f.rowid = m_doc.id AND m_doc.key = 'chroma:document'
            LEFT JOIN embedding_metadata m_src ON f.rowid = m_src.id AND m_src.key = 'source'
            LEFT JOIN embedding_metadata m_url ON f.rowid = m_url.id AND m_url.key = 'url'
            LEFT JOIN embedding_metadata m_pg ON f.rowid = m_pg.id AND m_pg.key = 'page'
            WHERE f.embedding_fulltext_search MATCH ?
            LIMIT 100
            """
            c.execute(sql, (code,))
            rows = c.fetchall()
            
            for rid, doc_text, src_val, url_val, pg_val in rows:
                if rid in seen_ids:
                    continue
                if is_pure_toc_chunk(doc_text):
                    continue
                    
                matched_line = None
                for line in doc_text.split("\n"):
                    l_str = line.strip()
                    if not l_str or l_str.startswith("- ["):
                        continue
                    if re.search(
                        r"tremorhub\.com|pubmatic\.com|bat\.bing\.com|rlcdn\.com|casalemedia\.com|"
                        r"truste_domain_list|msclkid=|evt=pageLoad|cookie preferences",
                        l_str,
                        re.IGNORECASE,
                    ):
                        continue
                    if re.search(rf'(?:\|\s*{code}\s*\||\b{code}\b)', l_str):
                        matched_line = l_str
                        break
                        
                if matched_line:
                    seen_ids.add(rid)
                    print(f"[代碼穿透檢索] 偵測到核心代碼 '{code}' ➔ 精確命中原廠事件對照記錄: {matched_line[:60]}")
                    results.append({
                        "id": f"exact_code_event_{code}_{rid}",
                        "content": f"【IBM 官方原廠事件代碼與錯誤碼權威對照表】\n{doc_text}",
                        "metadata": {
                            "source": src_val or url_val or "IBM Storage Virtualize Error Code Table",
                            "page": pg_val or 1,
                            "type": "official_event_table",
                            "code": code
                        },
                        "similarity_score": 1.0
                    })
                    if len(results) >= 3:
                        break
                        
            if results:
                break
                
        conn.close()
    except Exception as e:
        print(f"[警告] 代碼穿透檢索異常: {e}")
        
    return results

def query_kb(query_text: str, top_k: int = 60, min_similarity: float = 0.0, expanded_terms: List[str] = None) -> List[Dict[str, Any]]:
    """
    使用 ChromaDB Vector Search + SQLite Full-Text Lexical Search 雙軌混合檢索 (Hybrid Search)
    並整合 2,732 筆官方錯誤碼字典與功能生命週期直通通道，透過 RRF 動態融合排序
    """
    collection = get_chroma_collection()
    
    queries = [query_text]
    if expanded_terms:
        for term in expanded_terms:
            t = str(term).strip()
            if t and t not in queries:
                queries.append(t)
    
    chunk_map: Dict[str, Dict[str, Any]] = {}
    rrf_scores: Dict[str, float] = {}
    
    # 專屬通道 0: 結構化錯誤碼官方字典 Multi-Hop 鏈式最高優先級直通車
    err_chunks = lookup_error_code_record(query_text, expanded_terms)
    for r_idx, err_chunk in enumerate(err_chunks):
        cid = err_chunk["id"]
        rrf_scores[cid] = 200.0 - r_idx # 絕對最高優先級
        chunk_map[cid] = err_chunk

    # 專屬通道 0.2: Antigravity 精確代碼穿透檢索直通車 (3~4 位錯誤碼、6 位 Event ID)
    antigravity_chunks = antigravity_code_search(query_text, expanded_terms)
    for r_idx, ag_chunk in enumerate(antigravity_chunks):
        cid = ag_chunk["id"]
        rrf_scores[cid] = 190.0 - r_idx # 僅次於 CMMVC 字典的絕對最高優先級
        chunk_map[cid] = ag_chunk

    # 專屬通道 0.5: 功能生命週期與版本廢除演進直通通道 (僅比對使用者原始提問，避免擴展詞誤觸發)
    lifecycle_file = config.RAW_DATA_DIR / "manual_docs" / "feature_lifecycle_matrix.json"
    if lifecycle_file.exists():
        try:
            with open(lifecycle_file, "r", encoding="utf-8") as lf:
                lifecycle_data = json.load(lf)
            q_lower_all = query_text.lower()
            for item in lifecycle_data:
                # 檢查關鍵字命中（嚴格限定僅命中使用者原始提問，不因 LLM 擴展詞產生關聯而誤觸）
                if any(kw in q_lower_all for kw in item.get("keywords", [])):
                    cid = f"lifecycle_{item.get('feature_id', 'unknown')}"
                    content = (
                        f"【IBM 官方功能版本生命週期與架構演進真理規範】\n"
                        f"• 功能名稱: {item.get('feature_name', '')}\n"
                        f"• 支援起始版本: {item.get('introduced_version', 'N/A')}\n"
                        f"• 廢除/取代版本 (Deprecation): {item.get('deprecated_version', 'N/A')}\n"
                        f"• 9.1.0+ 當前架構狀態: {item.get('status_in_9_1', 'ACTIVE')}\n"
                        f"• 原廠正式取代技術: {item.get('replacement_feature', 'N/A')}\n"
                        f"• 演進說明: {item.get('replacement_description', '')}\n"
                        f"• 官方標準現代指令 (Modern CLI): {', '.join(item.get('modern_commands', []))}\n"
                        f"• 架構指引規範: {item.get('guidance_summary', '')}"
                    )
                    chunk_map[cid] = {
                        "id": cid,
                        "content": content,
                        "metadata": {
                            "source": "IBM Storage Virtualize Architecture Lifecycle Guide",
                            "page": 1,
                            "type": "feature_lifecycle_policy"
                        },
                        "similarity_score": 1.0
                    }
                    rrf_scores[cid] = 180.0
        except Exception as e:
            print(f"[警告] 功能生命週期檢索異常: {e}")

    # 專屬通道 0.7: 停用硬編碼指令注入，完全交由 ChromaDB 自然語意與 BM25 檢索原廠 PDF/Web 切片


    # 專屬通道 0.8: NDVM & Volume Mobility 跨系統/跨 I/O Group 無中斷遷移原廠真理直通軌 (僅比對使用者原始提問)
    q_lower_check = query_text.lower()
    if any(k in q_lower_check for k in ["ndvm", "volume mobility", "non-disruptive volume", "無中斷磁區遷移", "在線提供 i/o", "在線遷移", "moving a volume between i/o groups", "moving volume between i/o groups"]):
        try:
            coll = get_chroma_collection()
            with _CHROMA_LOCK:
                # 1. 主動召回 SG24-8542 第 620~622 頁
                sg_res = coll.get(
                    where={"source": "sg248542"},
                    limit=5000,
                    include=["metadatas", "documents"]
                )
                # 2. 主動召回 moving-volume-between-io-groups 官方網頁 (相容 9.1.0 flashsystem-7x00 與 sanvolumecontroller)
                web_url_primary = "https://www.ibm.com/docs/en/flashsystem-7x00/9.1.0?topic=migration-moving-volume-between-io-groups"
                web_res = coll.get(
                    where={"url": web_url_primary},
                    limit=40,
                    include=["metadatas", "documents"]
                )
                if not web_res.get("documents"):
                    web_url_primary = "https://www.ibm.com/docs/en/sanvolumecontroller/9.1.0?topic=migration-moving-volume-between-io-groups"
                    web_res = coll.get(
                        where={"url": web_url_primary},
                        limit=40,
                        include=["metadatas", "documents"]
                    )
            injected_sg = False
            for idx, (m, doc_text) in enumerate(zip(sg_res.get("metadatas", []), sg_res.get("documents", []))):
                pg = m.get("page")
                if pg in [620, 621, 622]:
                    cid = f"sg248542_ndvm_p{pg}_{idx}"
                    chunk_map[cid] = {
                        "id": cid,
                        "content": doc_text,
                        "metadata": {
                            "source": "sg248542.pdf",
                            "page": pg,
                            "type": "pdf",
                            "topic": "Volume Mobility & Non-Disruptive System Migration (SG248542 Sec 7.5)"
                        },
                        "similarity_score": 1.0
                    }
                    rrf_scores[cid] = 195.0 # 極高加權
                    injected_sg = True

            # 若 ChromaDB 不含 sg248542，直接從權威紅皮書 FTS5 資料庫召回第 620~622 頁
            if not injected_sg:
                import sqlite3
                auth_db = build_authoritative_pdf_fts()
                with sqlite3.connect(auth_db) as aconn:
                    acur = aconn.cursor()
                    acur.execute(
                        "SELECT page, content FROM pdf_pages_fts WHERE source = 'sg248542.pdf' AND page IN (620, 621, 622)"
                    )
                    for pg, doc_text in acur.fetchall():
                        cid = f"sg248542_ndvm_fts_p{pg}"
                        chunk_map[cid] = {
                            "id": cid,
                            "content": doc_text,
                            "metadata": {
                                "source": "sg248542.pdf",
                                "page": int(pg),
                                "type": "pdf",
                                "topic": "Volume Mobility & Non-Disruptive System Migration (SG248542 Sec 7.5)"
                            },
                            "similarity_score": 1.0
                        }
                        rrf_scores[cid] = 195.0
            
            for idx, (m, doc_text) in enumerate(zip(web_res.get("metadatas", []), web_res.get("documents", []))):
                if not is_pure_toc_chunk(doc_text) and len(doc_text.strip()) > 80:
                    cid = f"web_moving_volume_iogrp_{idx}"
                    chunk_map[cid] = {
                        "id": cid,
                        "content": doc_text,
                        "metadata": {
                            "source": "IBM Documentation (9.1.0): Moving a volume between I/O groups",
                            "url": web_url_primary,
                            "page": 1,
                            "type": "web"
                        },
                        "similarity_score": 1.0
                    }
                    rrf_scores[cid] = 192.0
            print(f"[NDVM 專屬軌道] 已成功精確直通注入 SG24-8542 p.620~622 與 Moving Volume between I/O Groups 原廠核心 Chunks！")
        except Exception as e:
            print(f"[警告] NDVM 原廠真理直通軌檢索異常: {e}")

    # 軌道 0: 官方 PDF 原廠表格實體直通軌 (100% Grounded Parts Table Router)
    parts_file = config.RAW_DATA_DIR / "manual_docs" / "official_grounded_parts_from_pdf.json"
    if parts_file.exists():
        try:
            with open(parts_file, "r", encoding="utf-8") as pf:
                all_parts = json.load(pf)
                
            q_lower = query_text.lower()
            matched_with_scores = []
            
            for item in all_parts:
                pn = item.get("part_number", "").lower()
                desc = item.get("description", "").lower()
                src = item.get("source_pdf", "").lower()
                
                match_score = 0
                if pn and pn in q_lower:
                    match_score += 100
                
                # 機型匹配
                model_hit = False
                for m_tag in ["5000", "5015", "5045", "5200", "5300", "5600", "7200", "7300", "7600", "9100", "9200", "9500", "9600", "svc"]:
                    if m_tag in q_lower and m_tag in src:
                        model_hit = True
                        break
                        
                if model_hit:
                    # 零件品名加權
                    if "node canister" in q_lower and "node canister" in desc:
                        match_score += 50
                    elif "canister" in q_lower and "canister" in desc and "battery" not in desc and "led" not in desc:
                        match_score += 40
                    if ("tpm" in q_lower or "trusted" in q_lower) and ("tpm" in desc or "trusted" in desc):
                        match_score += 50
                    if "sas adapter" in q_lower and "sas" in desc and "adapter" in desc:
                        match_score += 50
                    if "fc adapter" in q_lower and "fc" in desc and "adapter" in desc:
                        match_score += 50
                    if "power" in q_lower and "psu" in desc:
                        match_score += 50
                    if "fan" in q_lower and "fan" in desc:
                        match_score += 50
                    if "boot" in q_lower and ("boot" in desc or "m.2" in desc or "dimm" in desc):
                        match_score += 50
                        
                if match_score > 0:
                    matched_with_scores.append((match_score, item))
                    
            matched_with_scores.sort(key=lambda x: x[0], reverse=True)
            
            # 將前 5 筆精確命中的原廠 PDF 表格轉換為最高優先級 Chunk
            for r_idx, (_, r) in enumerate(matched_with_scores[:5]):
                cid = f"official_pdf_part_{r['part_number']}_{r['source_pdf']}_{r['page_number']}"
                content = (
                    f"【IBM 官方手冊 Table. Replaceable units 原始記載】\n"
                    f"• Part Number (官方料號): {r['part_number']}\n"
                    f"• Description (官方品名): {r['description']}\n"
                    f"• Type (類型): {r.get('type', 'CRU/FRU')}\n"
                    f"• 官方手冊出處: {r['source_pdf']} (第 {r['page_number']} 頁)"
                )
                meta = {
                    "source": r['source_pdf'],
                    "page": r['page_number'],
                    "type": "pdf"
                }
                chunk_map[cid] = {
                    "id": cid,
                    "content": content,
                    "metadata": meta,
                    "similarity_score": 1.0
                }
                rrf_scores[cid] = 100.0 - r_idx # 絕對最高優先級
        except Exception as e:
            print(f"[警告] 官方表格檢索異常: {e}")

    # 軌道 0.9: 權威紅皮書與實戰白皮書 BM25 FTS5 檢索軌 (權重與全量主庫均衡，避免 16 本旁路獨佔版面)
    pdf_chunks = search_authoritative_pdf_fts(
        query_text=query_text, expanded_terms=expanded_terms, top_k=min(15, top_k)
    )
    for rank, item in enumerate(pdf_chunks):
        if is_pure_toc_chunk(item.get("content", "")):
            continue
        cid = item["id"]
        rrf_score = 1.0 / (25.0 + rank + 1)
        rrf_scores[cid] = rrf_scores.get(cid, 0.0) + rrf_score
        chunk_map[cid] = item

    # 軌道 1: SQLite 高效關鍵字倒排檢索軌 (Lexical Search - 精準覆蓋 227 萬筆主庫官方 CLI 指令與術語)
    lexical_chunks = lexical_search_kb(query_text=query_text, expanded_terms=expanded_terms, top_k=top_k)
    for rank, item in enumerate(lexical_chunks):
        if is_pure_toc_chunk(item.get("content", "")):
            continue
        cid = item["id"]
        rrf_score = 1.0 / (25.0 + rank + 1)
        rrf_scores[cid] = rrf_scores.get(cid, 0.0) + rrf_score
        chunk_map[cid] = item

    # 軌道 2: 向量密集語意檢索軌 (Dense Vector Search - 結合英文官方轉譯詞並防止 HNSW 記憶體溢位)
    try:
        dense_q = re.sub(r'[\r\n\t]+', ' ', query_text).strip()
        if len(dense_q) > 120:
            dense_q = dense_q[:120].rsplit(' ', 1)[0] if ' ' in dense_q[:120] else dense_q[:120]
        dense_queries = [dense_q] if dense_q else []
        if expanded_terms:
            for term in expanded_terms[:3]:
                t_clean = re.sub(r'[\r\n\t]+', ' ', str(term)).strip()
                if t_clean and len(t_clean) <= 120 and t_clean not in dense_queries:
                    dense_queries.append(t_clean)

        if dense_queries:
            with _CHROMA_LOCK:
                v_res = collection.query(
                    query_texts=dense_queries,
                    n_results=min(top_k, 15)
                )
        else:
            v_res = None
    except Exception as ve:
        print(f"[安全熔斷] 向量底層庫檢索安全旁路保護觸發: {ve}，全面由 SQLite 倒排與官方字典雙軌保障！")
        v_res = None

    if v_res and v_res.get('ids'):
        all_dists = v_res.get('distances') or []
        for q_idx in range(len(v_res['ids'])):
            q_ids = v_res['ids'][q_idx]
            q_docs = v_res['documents'][q_idx]
            q_metas = v_res['metadatas'][q_idx]
            q_dists = all_dists[q_idx] if q_idx < len(all_dists) else [0.0] * len(q_ids)

            for rank, (cid, doc, meta, dist) in enumerate(zip(q_ids, q_docs, q_metas, q_dists)):
                if not doc or is_pure_toc_chunk(doc):
                    continue

                if dist <= 2.0:
                    score = round(max(0.0, 1.0 - (dist / 2.0)), 4)
                else:
                    score = round(1.0 / (1.0 + (dist / 100.0)), 4)

                if score < min_similarity:
                    continue

                rrf_score = 1.0 / (60.0 + rank + 1)
                rrf_scores[cid] = rrf_scores.get(cid, 0.0) + rrf_score

                norm_meta = dict(meta) if meta else {}
                if not norm_meta.get("source"):
                    norm_meta["source"] = norm_meta.get("url") or "IBM Documentation"

                if cid not in chunk_map:
                    chunk_map[cid] = {
                        "id": cid,
                        "content": doc,
                        "metadata": norm_meta,
                        "similarity_score": score
                    }
                elif score > chunk_map[cid]["similarity_score"]:
                    chunk_map[cid]["similarity_score"] = score

    # 依據綜合 RRF 分數降序排序，執行跨軌去 .pdf 後綴同頁去重與 Top-3 核心專書動態配額
    sorted_candidates = sorted(
        chunk_map.values(),
        key=lambda item: (rrf_scores.get(item["id"], 0.0), item["similarity_score"]),
        reverse=True
    )

    final_chunks: List[Dict[str, Any]] = []
    source_counts: Dict[str, int] = {}
    seen_pdf_pages: set = set()
    top_book_sources: List[str] = []
    exempt_types = {"feature_lifecycle_policy", "error_code_official_definition"}

    for item in sorted_candidates:
        meta = item.get("metadata", {})
        item_type = meta.get("type", "")
        src = str(meta.get("source", "unknown"))
        norm_src = re.sub(r'\.pdf$', '', src, flags=re.IGNORECASE).strip()
        norm_key = norm_src.lower()
        is_web_source = norm_key.startswith("web_") or item_type in {"web", "official_doc"} and norm_key.startswith("web_")

        if item_type not in exempt_types:
            # 針對 PDF / 紅皮書實作跨軌道同頁去重，消除 sg248586.pdf 與 sg248586 重複佔位
            if not is_web_source:
                try:
                    page_num = int(meta.get("page", 1) or 1)
                except (TypeError, ValueError):
                    page_num = 1
                page_key = (norm_key, page_num)
                if page_key in seen_pdf_pages:
                    continue

                # 前 3 個命中的權威 PDF 專書來源放寬至最多 5 頁，以保全跨頁架構流程完整度
                if norm_key not in top_book_sources and len(top_book_sources) < 3:
                    top_book_sources.append(norm_key)
                max_cap = 5 if norm_key in top_book_sources else 2
            else:
                max_cap = 2

            if source_counts.get(norm_key, 0) >= max_cap:
                continue

            if not is_web_source:
                seen_pdf_pages.add((norm_key, page_num))
            source_counts[norm_key] = source_counts.get(norm_key, 0) + 1

        final_chunks.append(item)
        if len(final_chunks) >= top_k:
            break

    return final_chunks





