"""
IBM FlashSystem 專家系統 - 生產環境 RAG 資料庫極速無損合併與全量補齊工具
職責：
1. 階段 A：透過 SQLite ATTACH DATABASE 將備份庫 (782K: 74 本紅皮書/手冊 + 11,689 個 FlashSystem 網頁) 併入生產庫
2. 階段 B：多進程掃描磁碟 raw_data/pdfs/ 全部手冊，補齊所有增量與版本差異 Chunks 至 SQLite 與 FTS5
3. 階段 C：無損同步 HNSW 向量索引 (Queue 86 筆 + 備份庫 56,331 筆既有紅皮書/網頁向量) 並更新全域 Manifest
"""

import hashlib
import json
import pickle
import sqlite3
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

import hnswlib
import numpy as np
import pymupdf

import config
from parser import calculate_file_hash, create_text_chunks

# 生產環境與備份資料庫路徑常數
PROD_DB_DIR = Path.home() / ".ibm_flashsystem_kb" / "vector_db"
PROD_SQLITE = PROD_DB_DIR / "chroma.sqlite3"
PROD_HNSW_SEG = "b4283a32-6ad9-47c9-ac91-f7abd78a7c5a"
PROD_META_SEG = "f07d34b5-0eae-46d4-9574-d97a20e7e497"
PROD_HNSW_DIR = PROD_DB_DIR / PROD_HNSW_SEG

BACKUP_782K_DIR = Path.home() / ".ibm_flashsystem_kb" / "vector_db_backup_782k_20261116"
BACKUP_SQLITE = BACKUP_782K_DIR / "chroma.sqlite3"
BACKUP_HNSW_DIR = BACKUP_782K_DIR / "bf906129-eab8-4814-8b91-02969be215c8"

MANIFEST_HOME = Path.home() / ".ibm_flashsystem_kb" / "manifest.json"
MANIFEST_REPO = config.BASE_DIR / "manifest.json"


def _parse_single_pdf_worker(pdf_path_str: str) -> Tuple[str, str, int, List[Dict[str, Any]]]:
    """多進程工作函式：提取單一 PDF 之全頁文本切片與 MD5/SHA256 雜湊"""
    pdf_path = Path(pdf_path_str)
    stem = pdf_path.stem
    file_hash = calculate_file_hash(pdf_path)
    chunks: List[Dict[str, Any]] = []
    try:
        with pymupdf.open(pdf_path) as doc:
            for page_idx in range(len(doc)):
                try:
                    txt = doc[page_idx].get_text("text")
                except Exception:
                    continue
                if txt and txt.strip():
                    page_chunks = create_text_chunks(txt, source_name=stem, page_num=page_idx + 1)
                    for c in page_chunks:
                        c["md5"] = hashlib.md5(c["text"].encode()).hexdigest()
                        chunks.append(c)
    except Exception as e:
        print(f"  [警告] 解析 PDF 失敗 ({pdf_path.name}): {e}")
    return stem, file_hash, len(chunks), chunks


def stage_a_merge_backup_sqlite(conn: sqlite3.Connection) -> int:
    """階段 A：透過 SQLite ATTACH DATABASE 極速合併 BACKUP_782K 的所有不重複 Chunks 與 FTS5"""
    t0 = time.time()
    print("\n" + "=" * 65)
    print("🚀 [階段 A] 啟動 SQLite 原生合併 BACKUP_782K (74 本 PDF + 11,689 網頁)")
    print("=" * 65)

    cur = conn.cursor()
    cur.execute("SELECT COALESCE(MAX(id), 0) FROM embeddings")
    max_id = cur.fetchone()[0]
    print(f"  • 合併前主庫最大 ID: {max_id:,}")

    # 註冊 8-byte Big-Endian 序列號編碼函式供 SQL 直接生成 seq_id
    conn.create_function("encode_seq_id", 1, lambda n: int(n).to_bytes(8, "big"))

    cur.execute(f"ATTACH DATABASE '{BACKUP_SQLITE}' AS bdb")

    # 建立臨時 ID 映射表，利用複合覆蓋索引 (segment_id, embedding_id) 秒級排除衝突記錄
    cur.execute("DROP TABLE IF EXISTS temp_id_map")
    cur.execute(
        f"""
        CREATE TEMP TABLE temp_id_map AS
        SELECT
            be.id AS old_id,
            (ROW_NUMBER() OVER (ORDER BY be.id) + ?) AS new_id,
            be.embedding_id AS embedding_id,
            be.created_at AS created_at
        FROM bdb.embeddings be
        WHERE NOT EXISTS (
            SELECT 1 FROM main.embeddings me
            WHERE me.segment_id = ? AND me.embedding_id = be.embedding_id
        )
        """,
        (max_id, PROD_META_SEG),
    )
    cur.execute("CREATE INDEX idx_temp_id_map_old ON temp_id_map(old_id)")
    cur.execute("SELECT COUNT(*), COALESCE(MAX(new_id), ?) FROM temp_id_map", (max_id,))
    added_count, new_max_id = cur.fetchone()
    print(f"  • 預計併入 BACKUP_782K 不重複記錄數: {added_count:,} (新最大 ID: {new_max_id:,})")

    if added_count > 0:
        cur.execute("BEGIN TRANSACTION")
        try:
            print("  ⏳ [階段 A-1] 寫入 main.embeddings...", flush=True)
            cur.execute(
                """
                INSERT INTO main.embeddings (id, segment_id, embedding_id, seq_id, created_at)
                SELECT new_id, ?, embedding_id, encode_seq_id(new_id), created_at
                FROM temp_id_map
                """,
                (PROD_META_SEG,),
            )
            print("  ⏳ [階段 A-2] 寫入 main.embedding_metadata...", flush=True)
            cur.execute(
                """
                INSERT OR REPLACE INTO main.embedding_metadata
                    (id, key, string_value, int_value, float_value, bool_value)
                SELECT m.new_id, bm.key, bm.string_value, bm.int_value, bm.float_value, bm.bool_value
                FROM bdb.embedding_metadata bm
                JOIN temp_id_map m ON bm.id = m.old_id
                """
            )
            print("  ⏳ [階段 A-3] 寫入 main.embedding_fulltext_search (trigram FTS5)...", flush=True)
            cur.execute(
                """
                INSERT INTO main.embedding_fulltext_search (rowid, string_value)
                SELECT m.new_id, bm.string_value
                FROM bdb.embedding_metadata bm
                JOIN temp_id_map m ON bm.id = m.old_id
                WHERE bm.key = 'chroma:document' AND bm.string_value IS NOT NULL
                """
            )
            print("  ⏳ [階段 A-4] 提交 SQLite 事務...", flush=True)
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    cur.execute("DROP TABLE IF EXISTS temp_id_map")
    cur.execute("DETACH DATABASE bdb")
    print(f"  ✅ [階段 A 完成] 已極速併入 {added_count:,} 筆記錄 (耗時 {time.time() - t0:.2f}s)")
    return new_max_id


def stage_b_fill_incremental_pdfs(conn: sqlite3.Connection, current_max_id: int) -> Tuple[int, Dict[str, Any]]:
    """階段 B：多進程提取磁碟 raw_data/pdfs/ 中所有增量 PDF Chunks 並寫入 SQLite + FTS5"""
    t0 = time.time()
    print("\n" + "=" * 65)
    print("📄 [階段 B] 啟動多進程掃描並補齊磁碟 raw_data/pdfs/ 全部 211 本 PDF 增量 Chunks")
    print("=" * 65)

    cur = conn.cursor()

    # 1. 收集目前已存在於主庫的 PDF 來源、文件 MD5 與所有 embedding_id（直接利用主鍵關聯加速）
    cur.execute(
        """
        SELECT DISTINCT m_src.string_value
        FROM main.embeddings e
        JOIN main.embedding_metadata m_src ON e.id = m_src.id AND m_src.key = 'source'
        WHERE e.embedding_id NOT LIKE 'web_%'
        """
    )
    existing_pdf_sources: Set[str] = {r[0] for r in cur.fetchall() if r[0]}

    cur.execute(
        """
        SELECT m_doc.string_value
        FROM main.embeddings e
        JOIN main.embedding_metadata m_doc ON e.id = m_doc.id AND m_doc.key = 'chroma:document'
        WHERE e.embedding_id NOT LIKE 'web_%'
        """
    )
    seen_md5: Set[str] = {hashlib.md5(r[0].encode()).hexdigest() for r in cur.fetchall() if r[0]}

    cur.execute("SELECT embedding_id FROM embeddings")
    existing_emb_ids: Set[str] = {r[0] for r in cur.fetchall()}

    pdf_files = sorted(config.RAW_PDF_DIR.glob("*.pdf"))
    # 預先標記已完全入庫之檔案 SHA-256，防止重覆運算同檔異名本
    seen_file_hashes: Set[str] = set()
    for p in pdf_files:
        if p.stem in existing_pdf_sources:
            seen_file_hashes.add(calculate_file_hash(p))

    candidate_pdfs: List[Path] = []
    alias_only_pdfs: List[Path] = []
    for p in pdf_files:
        if p.stem in existing_pdf_sources:
            continue
        fh = calculate_file_hash(p)
        if fh not in seen_file_hashes:
            seen_file_hashes.add(fh)
            candidate_pdfs.append(p)
        else:
            alias_only_pdfs.append(p)

    print(f"  • 現有已入庫 PDF 來源數: {len(existing_pdf_sources)} | 待掃描差異 PDF 數: {len(candidate_pdfs)} | 同內容別名檔: {len(alias_only_pdfs)}")

    new_chunks_to_insert: List[Tuple[int, str, str, str, int, int]] = []
    pdf_manifest_updates: Dict[str, Any] = {}
    next_id = current_max_id

    # 2. 多進程解析尚未入庫之差異 PDF
    with ProcessPoolExecutor(max_workers=8) as executor:
        for stem, f_hash, raw_cnt, chunks in executor.map(_parse_single_pdf_worker, [str(p) for p in candidate_pdfs]):
            unique_cnt = 0
            for c in chunks:
                if c["md5"] not in seen_md5:
                    seen_md5.add(c["md5"])
                    eid = c["chunk_id"]
                    if eid in existing_emb_ids:
                        eid = f"{eid}_{f_hash[:6]}"
                    existing_emb_ids.add(eid)
                    next_id += 1
                    meta = c["metadata"]
                    new_chunks_to_insert.append(
                        (next_id, eid, c["text"], stem, int(meta.get("page", 1)), int(meta.get("chunk_index", 0)))
                    )
                    unique_cnt += 1

            # 若該手冊所有內容與他版重疊，但為確保檔名來源 100% 可查，保留第 1 筆代表性 Chunk
            if unique_cnt == 0 and chunks and stem not in existing_pdf_sources:
                c0 = chunks[0]
                eid = f"{c0['chunk_id']}_rep"
                if eid not in existing_emb_ids:
                    existing_emb_ids.add(eid)
                    next_id += 1
                    meta = c0["metadata"]
                    new_chunks_to_insert.append(
                        (next_id, eid, c0["text"], stem, int(meta.get("page", 1)), int(meta.get("chunk_index", 0)))
                    )
                    unique_cnt = 1

            pdf_manifest_updates[stem] = {
                "type": "pdf",
                "filename": f"{stem}.pdf",
                "hash": f_hash,
                "chunks_count": raw_cnt,
                "unique_chunks_count": unique_cnt,
            }
            if unique_cnt > 0:
                print(f"    + {stem}: 新增 {unique_cnt:,}/{raw_cnt:,} Chunks")

    # 處理同 SHA-256 別名檔的代表來源記錄，確保磁碟全體 211 檔皆在 source 欄位可查
    if alias_only_pdfs:
        with ProcessPoolExecutor(max_workers=4) as executor:
            for stem, f_hash, raw_cnt, chunks in executor.map(_parse_single_pdf_worker, [str(p) for p in alias_only_pdfs]):
                if chunks and stem not in existing_pdf_sources:
                    c0 = chunks[0]
                    eid = f"{c0['chunk_id']}_alias"
                    if eid not in existing_emb_ids:
                        existing_emb_ids.add(eid)
                        next_id += 1
                        meta = c0["metadata"]
                        new_chunks_to_insert.append(
                            (next_id, eid, c0["text"], stem, int(meta.get("page", 1)), int(meta.get("chunk_index", 0)))
                        )
                pdf_manifest_updates[stem] = {
                    "type": "pdf",
                    "filename": f"{stem}.pdf",
                    "hash": f_hash,
                    "chunks_count": raw_cnt,
                    "unique_chunks_count": 1 if chunks else 0,
                }

    # 3. 批次寫入 SQLite + FTS5
    if new_chunks_to_insert:
        print(f"  💾 正在批次寫入 {len(new_chunks_to_insert):,} 筆增量 PDF Chunks 至 SQLite 與 FTS5...")
        cur.execute("BEGIN TRANSACTION")
        try:
            cur.executemany(
                "INSERT INTO main.embeddings (id, segment_id, embedding_id, seq_id) VALUES (?, ?, ?, ?)",
                [(nid, PROD_META_SEG, eid, nid.to_bytes(8, "big")) for nid, eid, _, _, _, _ in new_chunks_to_insert],
            )
            meta_rows = []
            fts_rows = []
            for nid, _, doc_txt, stem, pg, cidx in new_chunks_to_insert:
                meta_rows.append((nid, "chroma:document", doc_txt, None, None, None))
                meta_rows.append((nid, "source", stem, None, None, None))
                meta_rows.append((nid, "type", "pdf", None, None, None))
                meta_rows.append((nid, "page", None, pg, None, None))
                meta_rows.append((nid, "chunk_index", None, cidx, None, None))
                fts_rows.append((nid, doc_txt))

            cur.executemany(
                "INSERT OR REPLACE INTO main.embedding_metadata (id, key, string_value, int_value, float_value, bool_value) VALUES (?, ?, ?, ?, ?, ?)",
                meta_rows,
            )
            cur.executemany(
                "INSERT INTO main.embedding_fulltext_search (rowid, string_value) VALUES (?, ?)",
                fts_rows,
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    print(f"  ✅ [階段 B 完成] 共寫入 {len(new_chunks_to_insert):,} 筆增量 PDF Chunks (耗時 {time.time() - t0:.2f}s)")
    return next_id, pdf_manifest_updates


def stage_c_sync_hnsw_and_manifests(conn: sqlite3.Connection, final_max_id: int, pdf_manifest_updates: Dict[str, Any]) -> None:
    """階段 C：無損擴充 PROD HNSW 向量索引 (Queue 86 筆 + 備份庫 56,331 筆既有向量)、同步 max_seq_id 與 Manifest"""
    t0 = time.time()
    print("\n" + "=" * 65)
    print("🧠 [階段 C] 啟動 HNSW 二進位向量索引無損同步與 Manifest 更新")
    print("=" * 65)

    cur = conn.cursor()

    # 1. 建立主庫 embedding_id -> id (seq_id) 對照表
    cur.execute("SELECT id, embedding_id FROM embeddings")
    eid_to_new_id: Dict[str, int] = {eid: rid for rid, eid in cur.fetchall()}

    # 2. 讀出 embeddings_queue 尚未持久化至 HNSW 的 86 筆向量
    cur.execute("SELECT seq_id, id, vector FROM embeddings_queue WHERE vector IS NOT NULL ORDER BY seq_id ASC")
    queue_rows = cur.fetchall()
    print(f"  • 從 embeddings_queue 擷取待寫入向量: {len(queue_rows)} 筆")

    # 3. 載入 PROD HNSW 索引與 metadata pickle
    prod_meta_path = PROD_HNSW_DIR / "index_metadata.pickle"
    with open(prod_meta_path, "rb") as f:
        prod_persist = pickle.load(f)

    # 4. 讀出 BACKUP_782K/bf906129 中的 56,331 筆既有向量 (47,527 筆核心紅皮書 + 8,804 筆網頁)
    backup_meta_path = BACKUP_HNSW_DIR / "index_metadata.pickle"
    with open(backup_meta_path, "rb") as f:
        bak_persist = pickle.load(f)
    bak_id_to_label = bak_persist["id_to_label"] if isinstance(bak_persist, dict) else bak_persist.id_to_label

    bak_idx = hnswlib.Index(space="cosine", dim=768)
    bak_idx.load_index(str(BACKUP_HNSW_DIR), is_persistent_index=True, max_elements=len(bak_id_to_label) + 1000)

    pending_eids: List[str] = []
    pending_vecs: List[np.ndarray] = []
    pending_seqs: List[int] = []

    seen_add: Set[str] = set()
    # 先收集 Queue 裡的向量
    for seq_id, eid, vblob in queue_rows:
        if eid not in prod_persist.id_to_label and eid in eid_to_new_id and eid not in seen_add:
            vec = np.frombuffer(vblob, dtype=np.float32).copy()
            if vec.shape == (768,):
                pending_eids.append(eid)
                pending_vecs.append(vec)
                pending_seqs.append(int(eid_to_new_id[eid]))
                seen_add.add(eid)

    # 再收集 bf906129 中的既有向量 (批次讀取)
    bak_eids_to_fetch = [eid for eid in bak_id_to_label if eid in eid_to_new_id and eid not in prod_persist.id_to_label and eid not in seen_add]
    if bak_eids_to_fetch:
        bak_labels = [bak_id_to_label[eid] for eid in bak_eids_to_fetch]
        bak_vectors = bak_idx.get_items(bak_labels)
        for eid, vec in zip(bak_eids_to_fetch, bak_vectors):
            pending_eids.append(eid)
            pending_vecs.append(np.asarray(vec, dtype=np.float32))
            pending_seqs.append(int(eid_to_new_id[eid]))
            seen_add.add(eid)
    bak_idx.close_file_handles()

    print(f"  • 準備寫入 PROD HNSW 之向量總數: {len(pending_eids):,} 筆")

    if pending_eids:
        target_capacity = max(1600000, int((prod_persist.total_elements_added + len(pending_eids)) * 1.25))
        prod_idx = hnswlib.Index(space="l2", dim=768)
        prod_idx.load_index(str(PROD_HNSW_DIR), is_persistent_index=True, max_elements=target_capacity)
        prod_idx.set_num_threads(10)

        next_label = prod_persist.total_elements_added + 1
        new_labels = list(range(next_label, next_label + len(pending_eids)))
        vec_matrix = np.vstack(pending_vecs).astype(np.float32)

        prod_idx.add_items(vec_matrix, new_labels)
        prod_idx.persist_dirty()
        prod_idx.close_file_handles()

        for eid, lbl, seq in zip(pending_eids, new_labels, pending_seqs):
            prod_persist.id_to_label[eid] = lbl
            prod_persist.label_to_id[lbl] = eid
            prod_persist.id_to_seq_id[eid] = seq
        prod_persist.total_elements_added += len(pending_eids)

        with open(prod_meta_path, "wb") as f:
            pickle.dump(prod_persist, f, pickle.HIGHEST_PROTOCOL)
        print(f"  ✅ HNSW 向量寫入並持久化完成！總計向量數: {len(prod_persist.id_to_label):,}")

    # 5. 同步 max_seq_id 並清空已消費完畢的 embeddings_queue
    max_seq_blob = int(final_max_id).to_bytes(8, "big")
    cur.execute("BEGIN TRANSACTION")
    try:
        cur.execute("INSERT OR REPLACE INTO max_seq_id (segment_id, seq_id) VALUES (?, ?)", (PROD_META_SEG, max_seq_blob))
        cur.execute("INSERT OR REPLACE INTO max_seq_id (segment_id, seq_id) VALUES (?, ?)", (PROD_HNSW_SEG, max_seq_blob))
        cur.execute("DELETE FROM embeddings_queue")
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    # 6. 同步更新 manifest.json (home 與 repo)
    manifest_data: Dict[str, Any] = {}
    if MANIFEST_HOME.exists():
        with open(MANIFEST_HOME, "r", encoding="utf-8") as f:
            manifest_data = json.load(f)

    # 補充所有已存在庫中之 PDF 清單至 manifest
    manifest_data.update(pdf_manifest_updates)
    with open(MANIFEST_HOME, "w", encoding="utf-8") as f:
        json.dump(manifest_data, f, ensure_ascii=False, indent=2)

    repo_manifest: Dict[str, Any] = {}
    if MANIFEST_REPO.exists():
        with open(MANIFEST_REPO, "r", encoding="utf-8") as f:
            repo_manifest = json.load(f)
    repo_manifest.update(pdf_manifest_updates)
    with open(MANIFEST_REPO, "w", encoding="utf-8") as f:
        json.dump(repo_manifest, f, ensure_ascii=False, indent=2)

    print(f"  ✅ [階段 C 完成] Manifest 與 SQLite seq_id 同步完畢 (耗時 {time.time() - t0:.2f}s)")


def main() -> None:
    total_t0 = time.time()
    conn = sqlite3.connect(str(PROD_SQLITE), timeout=60.0)
    # 啟用安全且高速的 WAL 寫入模式
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA temp_store = MEMORY")
    conn.execute("PRAGMA cache_size = -524288")  # 512MB 快取

    try:
        max_id_after_a = stage_a_merge_backup_sqlite(conn)
        final_max_id, pdf_updates = stage_b_fill_incremental_pdfs(conn, max_id_after_a)
        stage_c_sync_hnsw_and_manifests(conn, final_max_id, pdf_updates)
    finally:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.execute("PRAGMA journal_mode = DELETE")
        conn.execute("PRAGMA synchronous = FULL")
        conn.close()

    print("\n" + "=" * 65)
    print(f"🎉 全量資料庫無損合併與 PDF 補齊作業完成！總耗時: {time.time() - total_t0:.2f}s")
    print("=" * 65)


if __name__ == "__main__":
    main()
