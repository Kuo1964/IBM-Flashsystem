"""
IBM FlashSystem / SVC Support 獨立輕量儲存層
負責管理 Flashes、Alerts、Security Bulletins、Support Information 主頁、
Release Notes 與相容性矩陣的結構化中繼資料（SQLite + FTS5）、斷點續傳檢查點
與獨立 ChromaDB 向量索引（零污染既有 16 GB 主向量庫）。
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple

import chromadb
from chromadb.config import Settings

import config
from embedding_adapter import UniversalEmbeddingFunction

DocType = Literal[
    "flash",
    "security_bulletin",
    "alert",
    "support_home",
    "release_notes",
    "compatibility_matrix",
    "apar",
    "technote",
]
UpsertStatus = Literal["added", "updated", "skipped"]
IssueStatus = Literal["fixed", "open_known_issue", "restriction"]

VALID_DOC_TYPES: Tuple[str, ...] = (
    "flash",
    "security_bulletin",
    "alert",
    "support_home",
    "release_notes",
    "compatibility_matrix",
    "apar",
    "technote",
)

# 精準抽取 APAR / SVAPAR / CVE / CMMVC 識別碼
_EXACT_ID_PATTERN = re.compile(
    r"\b(?:SVAPAR-\d{4,8}|CVE-\d{4}-\d{4,7}|HU\d{4,7}|IJ\d{4,7}|DT\d{4,7}|CMMVC\d{4}[EWI]?)\b",
    re.IGNORECASE,
)


def _extract_keyword_window(body: str, tokens: Sequence[str], window_chars: int = 1600) -> str:
    """
    針對大篇幅 Release Notes / APAR 總表，定位查詢關鍵字最密集的片段視窗（避免只截開頭前言）。
    """
    text = body or ""
    if len(text) <= window_chars:
        return text
    clean_tokens = [t.lower() for t in tokens if len(t) >= 2]
    if not clean_tokens:
        return text[:window_chars] + "\n...(略)"

    lower = text.lower()
    best_pos = -1
    best_hits = 0
    # 掃描每個關鍵字出現位置，計算前後 500 字內的獨立關鍵字命中數
    checked_positions: List[int] = []
    for tok in clean_tokens[:12]:
        start = 0
        for _ in range(8):
            pos = lower.find(tok, start)
            if pos == -1:
                break
            checked_positions.append(pos)
            start = pos + len(tok)

    for pos in checked_positions:
        win_lo = max(0, pos - 400)
        win_hi = min(len(lower), pos + 600)
        seg = lower[win_lo:win_hi]
        hit_cnt = sum(1 for tok in clean_tokens if tok in seg)
        if hit_cnt > best_hits:
            best_hits = hit_cnt
            best_pos = pos

    if best_pos == -1:
        return text[:window_chars] + "\n...(略)"

    half = window_chars // 2
    lo = max(0, best_pos - half)
    hi = min(len(text), lo + window_chars)
    prefix = "...(略)\n" if lo > 0 else ""
    suffix = "\n...(略)" if hi < len(text) else ""
    return f"{prefix}{text[lo:hi]}{suffix}"


def _utc_now_iso() -> str:
    """回傳 UTC ISO-8601 時間字串。"""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def compute_content_hash(title: str, markdown_body: str) -> str:
    """計算標題與正文的 SHA-256 雜湊，用於增量同步內容去重。"""
    collapsed = re.sub(r'[ \\t]+', ' ', markdown_body.strip())
    normalized = f"{title.strip()}\n{collapsed}"
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def extract_exact_ids(text: str) -> List[str]:
    """從文字中抽取並正規化所有 APAR、CVE 與 CMMVC 代碼。"""
    if not text:
        return []
    found = {m.group(0).upper() for m in _EXACT_ID_PATTERN.finditer(text)}
    return sorted(found)


def format_support_metadata_line(meta: Dict[str, Any]) -> str:
    """統一格式化 Support 通告之更新日期、受影響/修復版本、APAR/CVE 與官方 URL 摘要列。"""
    updated = meta.get("modified_date") or meta.get("published_date") or "未知"
    aff = ", ".join(meta.get("affected_versions") or []) or "未限定"
    fix = ", ".join(meta.get("fixed_versions") or []) or "請見原文"
    ids_str = ", ".join(meta.get("apar_cve_ids") or [])
    id_tag = f" | 代碼: {ids_str}" if ids_str else ""
    url = meta.get("url") or ""
    return f"更新日: {updated} | 受影響版本: {aff} | 修復版本: {fix}{id_tag} | URL: {url}"


@dataclass
class SupportDocument:
    """IBM Support 技術文件領域模型。"""

    doc_id: str
    doc_type: DocType
    title: str
    url: str
    product_codes: List[str] = field(default_factory=list)
    affected_versions: List[str] = field(default_factory=list)
    fixed_versions: List[str] = field(default_factory=list)
    apar_cve_ids: List[str] = field(default_factory=list)
    published_date: str = ""
    modified_date: str = ""
    markdown_body: str = ""
    content_hash: str = ""

    def __post_init__(self) -> None:
        self.doc_id = str(self.doc_id).strip()
        self.title = str(self.title).strip()
        self.url = str(self.url).strip()
        self.product_codes = sorted({c.strip().upper() for c in self.product_codes if c and c.strip()})
        self.affected_versions = sorted({v.strip() for v in self.affected_versions if v and v.strip()})
        self.fixed_versions = sorted({v.strip() for v in self.fixed_versions if v and v.strip()})
        auto_ids = extract_exact_ids(f"{self.title}\n{self.markdown_body}")
        merged_ids = {i.strip().upper() for i in self.apar_cve_ids if i and i.strip()} | set(auto_ids)
        self.apar_cve_ids = sorted(merged_ids)
        if not self.content_hash:
            self.content_hash = compute_content_hash(self.title, self.markdown_body)


@dataclass
class ReleaseNoteIssue:
    """每一版本 Release Note / APAR 中「已修正」或「尚未修正」問題之結構化條目。"""

    doc_id: str
    release_stream: str
    ptf_version: str
    status: IssueStatus
    summary: str
    source_url: str
    apar_id: str = ""
    component: str = "General"
    product_codes: List[str] = field(default_factory=list)
    issue_uid: str = ""

    def __post_init__(self) -> None:
        self.doc_id = str(self.doc_id).strip()
        self.release_stream = str(self.release_stream or "unknown").strip()
        self.ptf_version = str(self.ptf_version or "stream_open").strip()
        self.summary = re.sub(r"\s+", " ", str(self.summary or "")).strip()
        self.source_url = str(self.source_url or "").strip()
        self.apar_id = str(self.apar_id or "").strip().upper()
        if not self.apar_id:
            ids = extract_exact_ids(self.summary)
            if ids:
                self.apar_id = ids[0]
        self.component = str(self.component or "General").strip()
        self.product_codes = sorted({c.strip().upper() for c in self.product_codes if c and c.strip()})
        if not self.issue_uid:
            key_tail = self.apar_id or hashlib.sha1(self.summary.lower().encode("utf-8")).hexdigest()[:12]
            self.issue_uid = f"{self.release_stream}::{self.ptf_version}::{self.status}::{key_tail}"


def chunk_markdown_preserving_tables(
    markdown: str,
    max_chars: int = 1200,
    overlap_chars: int = 150,
) -> List[str]:
    """
    將 Markdown 正文切分為向量切片，並完整保留表格表頭結構。
    遇到超過 max_chars 的相容性矩陣或版本對照表時，逐列切分並在每個新切片補上表頭與分隔線。
    """
    text = (markdown or "").strip()
    if not text:
        return []

    lines = text.splitlines()
    blocks: List[Tuple[str, List[str]]] = []
    idx = 0
    n = len(lines)

    def _is_table_sep(line: str) -> bool:
        stripped = line.strip()
        return "|" in stripped and bool(re.fullmatch(r"[\|\s:\-]+", stripped)) and "-" in stripped

    while idx < n:
        line = lines[idx]
        if (
            "|" in line
            and idx + 1 < n
            and _is_table_sep(lines[idx + 1])
        ):
            table_lines = [lines[idx], lines[idx + 1]]
            idx += 2
            while idx < n and lines[idx].strip() and "|" in lines[idx]:
                table_lines.append(lines[idx])
                idx += 1
            blocks.append(("table", table_lines))
        else:
            para_lines: List[str] = []
            while idx < n:
                if (
                    "|" in lines[idx]
                    and idx + 1 < n
                    and _is_table_sep(lines[idx + 1])
                ):
                    break
                para_lines.append(lines[idx])
                idx += 1
            blocks.append(("text", para_lines))

    chunks: List[str] = []
    current_buf = ""

    def _flush_buf() -> None:
        nonlocal current_buf
        if current_buf.strip():
            chunks.append(current_buf.strip())
        current_buf = ""

    for btype, blines in blocks:
        if btype == "table":
            header = blines[:2]
            rows = blines[2:]
            table_full = "\n".join(blines)
            if len(table_full) <= max_chars:
                if current_buf and len(current_buf) + len(table_full) + 2 > max_chars:
                    _flush_buf()
                current_buf = f"{current_buf}\n\n{table_full}".strip() if current_buf else table_full
            else:
                _flush_buf()
                header_str = "\n".join(header)
                part_lines = list(header)
                part_len = len(header_str)
                for row in rows:
                    row_len = len(row) + 1
                    if part_len + row_len > max_chars and len(part_lines) > 2:
                        chunks.append("\n".join(part_lines))
                        part_lines = list(header) + [row]
                        part_len = len(header_str) + row_len
                    else:
                        part_lines.append(row)
                        part_len += row_len
                if len(part_lines) > 2 or not rows:
                    chunks.append("\n".join(part_lines))
        else:
            para_text = "\n".join(blines).strip()
            if not para_text:
                continue
            paragraphs = re.split(r"\n{2,}", para_text)
            for para in paragraphs:
                para = para.strip()
                if not para:
                    continue
                if len(para) <= max_chars:
                    if current_buf and len(current_buf) + len(para) + 2 > max_chars:
                        _flush_buf()
                    current_buf = f"{current_buf}\n\n{para}".strip() if current_buf else para
                else:
                    _flush_buf()
                    step = max(1, max_chars - overlap_chars)
                    start = 0
                    while start < len(para):
                        segment = para[start : start + max_chars].strip()
                        if segment:
                            chunks.append(segment)
                        if start + max_chars >= len(para):
                            break
                        start += step

    _flush_buf()
    return chunks


class SupportStore:
    """
    IBM Support 獨立輕量知識庫儲存引擎。
    結合 SQLite（結構化中繼資料、FTS5 全文檢索、斷點續傳檢查點）與獨立 ChromaDB 向量集合。
    """

    COLLECTION_NAME = "ibm_support_kb"

    def __init__(
        self,
        sqlite_path: Optional[Path] = None,
        vector_db_dir: Optional[Path] = None,
        enable_vector: bool = True,
    ) -> None:
        self.sqlite_path = Path(sqlite_path or config.SUPPORT_SQLITE_PATH)
        self.vector_db_dir = Path(vector_db_dir or config.SUPPORT_VECTOR_DB_DIR)
        self.enable_vector = enable_vector
        self._lock = threading.RLock()
        self._chroma_client: Any = None
        self._chroma_collection: Any = None
        self.sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        if self.enable_vector:
            self.vector_db_dir.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.sqlite_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def init_schema(self) -> None:
        """建立 SQLite 主表、FTS5 索引表、同步執行紀錄與斷點續傳檢查點表。"""
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS support_documents (
                    doc_id TEXT PRIMARY KEY,
                    doc_type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    url TEXT NOT NULL UNIQUE,
                    product_codes TEXT NOT NULL DEFAULT '[]',
                    affected_versions TEXT NOT NULL DEFAULT '[]',
                    fixed_versions TEXT NOT NULL DEFAULT '[]',
                    apar_cve_ids TEXT NOT NULL DEFAULT '[]',
                    published_date TEXT NOT NULL DEFAULT '',
                    modified_date TEXT NOT NULL DEFAULT '',
                    content_hash TEXT NOT NULL,
                    markdown_body TEXT NOT NULL,
                    synced_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_support_docs_type ON support_documents(doc_type);
                CREATE INDEX IF NOT EXISTS idx_support_docs_modified ON support_documents(modified_date DESC);

                CREATE VIRTUAL TABLE IF NOT EXISTS support_documents_fts USING fts5(
                    doc_id UNINDEXED,
                    title,
                    apar_cve_ids,
                    affected_versions,
                    fixed_versions,
                    markdown_body
                );

                CREATE TABLE IF NOT EXISTS sync_runs (
                    run_id TEXT PRIMARY KEY,
                    trigger_source TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    status TEXT NOT NULL,
                    added_count INTEGER NOT NULL DEFAULT 0,
                    updated_count INTEGER NOT NULL DEFAULT 0,
                    skipped_count INTEGER NOT NULL DEFAULT 0,
                    error_message TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS sync_checkpoints (
                    checkpoint_key TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending',
                    cursor_page INTEGER NOT NULL DEFAULT 0,
                    last_doc_id TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    error_message TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS release_note_issues (
                    issue_uid TEXT PRIMARY KEY,
                    doc_id TEXT NOT NULL,
                    release_stream TEXT NOT NULL,
                    ptf_version TEXT NOT NULL,
                    status TEXT NOT NULL,
                    apar_id TEXT NOT NULL DEFAULT '',
                    component TEXT NOT NULL DEFAULT 'General',
                    summary TEXT NOT NULL,
                    product_codes TEXT NOT NULL DEFAULT '[]',
                    source_url TEXT NOT NULL,
                    synced_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_rn_stream_ver_status
                    ON release_note_issues(release_stream, ptf_version, status);
                CREATE INDEX IF NOT EXISTS idx_rn_apar
                    ON release_note_issues(apar_id);

                CREATE VIRTUAL TABLE IF NOT EXISTS release_note_issues_fts USING fts5(
                    issue_uid UNINDEXED,
                    ptf_version,
                    status,
                    apar_id,
                    component,
                    summary
                );
                """
            )

    def _get_vector_collection(self) -> Any:
        """延遲初始化獨立 ChromaDB Collection，不與主向量庫共用連線與鎖。"""
        if not self.enable_vector:
            return None
        with self._lock:
            if self._chroma_collection is not None:
                return self._chroma_collection
            try:
                self._chroma_client = chromadb.PersistentClient(
                    path=str(self.vector_db_dir),
                    settings=Settings(anonymized_telemetry=False, allow_reset=False),
                )
                embedding_fn = UniversalEmbeddingFunction()
                self._chroma_collection = self._chroma_client.get_or_create_collection(
                    name=self.COLLECTION_NAME,
                    embedding_function=embedding_fn,
                    metadata={"hnsw:space": "cosine"},
                )
            except Exception as exc:
                print(f"[SupportStore 警告] 獨立 ChromaDB 初始化失敗，降級至 SQLite/FTS5 模式: {exc}")
                self._chroma_collection = None
            return self._chroma_collection

    def get_document_meta(self, doc_id: str) -> Optional[Dict[str, Any]]:
        """依 doc_id 查詢現有文件中繼資料（供爬蟲跳過未異動頁面）。"""
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT doc_id, doc_type, url, product_codes, modified_date, content_hash
                FROM support_documents WHERE doc_id = ?
                """,
                (doc_id,),
            ).fetchone()
            if not row:
                return None
            return {
                "doc_id": row["doc_id"],
                "doc_type": row["doc_type"],
                "url": row["url"],
                "product_codes": json.loads(row["product_codes"] or "[]"),
                "modified_date": row["modified_date"],
                "content_hash": row["content_hash"],
            }

    def merge_product_codes(self, doc_id: str, new_codes: Sequence[str]) -> bool:
        """若跨產品代碼遇到同一篇已存在文件，直接合併 product_codes 而無須重抓內文。"""
        normalized = {c.strip().upper() for c in new_codes if c and c.strip()}
        if not normalized:
            return False
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT product_codes FROM support_documents WHERE doc_id = ?",
                (doc_id,),
            ).fetchone()
            if not row:
                return False
            existing = set(json.loads(row["product_codes"] or "[]"))
            merged = sorted(existing | normalized)
            if merged == sorted(existing):
                return False
            conn.execute(
                "UPDATE support_documents SET product_codes = ? WHERE doc_id = ?",
                (json.dumps(merged, ensure_ascii=False), doc_id),
            )
            return True

    def upsert_document(self, doc: SupportDocument) -> UpsertStatus:
        """
        寫入或增量更新單篇 Support 文件：
        - 若 doc_id 已存在且 content_hash 相同，僅合併 product_codes 並回傳 'skipped'。
        - 若新增或內容有異動，更新 SQLite、FTS5 與獨立 ChromaDB 向量切片。
        """
        now_iso = _utc_now_iso()
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT content_hash, product_codes FROM support_documents WHERE doc_id = ?",
                (doc.doc_id,),
            ).fetchone()

            merged_codes = sorted(
                set(doc.product_codes)
                | (set(json.loads(existing["product_codes"] or "[]")) if existing else set())
            )

            if existing and existing["content_hash"] == doc.content_hash:
                if merged_codes != sorted(json.loads(existing["product_codes"] or "[]")):
                    conn.execute(
                        "UPDATE support_documents SET product_codes = ? WHERE doc_id = ?",
                        (json.dumps(merged_codes, ensure_ascii=False), doc.doc_id),
                    )
                return "skipped"

            status: UpsertStatus = "updated" if existing else "added"
            conn.execute(
                """
                INSERT INTO support_documents (
                    doc_id, doc_type, title, url, product_codes,
                    affected_versions, fixed_versions, apar_cve_ids,
                    published_date, modified_date, content_hash, markdown_body, synced_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(doc_id) DO UPDATE SET
                    doc_type = excluded.doc_type,
                    title = excluded.title,
                    url = excluded.url,
                    product_codes = excluded.product_codes,
                    affected_versions = excluded.affected_versions,
                    fixed_versions = excluded.fixed_versions,
                    apar_cve_ids = excluded.apar_cve_ids,
                    published_date = excluded.published_date,
                    modified_date = excluded.modified_date,
                    content_hash = excluded.content_hash,
                    markdown_body = excluded.markdown_body,
                    synced_at = excluded.synced_at
                """,
                (
                    doc.doc_id,
                    doc.doc_type,
                    doc.title,
                    doc.url,
                    json.dumps(merged_codes, ensure_ascii=False),
                    json.dumps(doc.affected_versions, ensure_ascii=False),
                    json.dumps(doc.fixed_versions, ensure_ascii=False),
                    json.dumps(doc.apar_cve_ids, ensure_ascii=False),
                    doc.published_date,
                    doc.modified_date,
                    doc.content_hash,
                    doc.markdown_body,
                    now_iso,
                ),
            )

            conn.execute("DELETE FROM support_documents_fts WHERE doc_id = ?", (doc.doc_id,))
            conn.execute(
                """
                INSERT INTO support_documents_fts (
                    doc_id, title, apar_cve_ids, affected_versions, fixed_versions, markdown_body
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    doc.doc_id,
                    doc.title,
                    " ".join(doc.apar_cve_ids),
                    " ".join(doc.affected_versions),
                    " ".join(doc.fixed_versions),
                    doc.markdown_body,
                ),
            )

        self._reindex_vector_document(doc, merged_codes)
        return status

    def _reindex_vector_document(self, doc: SupportDocument, merged_codes: List[str]) -> None:
        """將文件依表格保留切片後寫入獨立 ChromaDB Collection。"""
        collection = self._get_vector_collection()
        if collection is None:
            return
        try:
            collection.delete(where={"doc_id": doc.doc_id})
        except Exception:
            pass

        chunks = chunk_markdown_preserving_tables(doc.markdown_body, max_chars=1200, overlap_chars=150)
        if not chunks:
            chunks = [doc.title]

        ids: List[str] = []
        documents: List[str] = []
        metadatas: List[Dict[str, Any]] = []
        product_csv = ",".join(merged_codes)

        for idx, chunk in enumerate(chunks):
            ids.append(f"{doc.doc_id}::c{idx}")
            documents.append(f"[{doc.doc_type.upper()}] {doc.title}\n{chunk}")
            metadatas.append(
                {
                    "doc_id": doc.doc_id,
                    "doc_type": doc.doc_type,
                    "title": doc.title[:200],
                    "url": doc.url,
                    "product_codes": product_csv,
                    "published_date": doc.published_date,
                    "modified_date": doc.modified_date,
                    "chunk_index": idx,
                    "source": f"IBM Support ({doc.doc_type}): {doc.title[:120]}",
                    "type": "support_bulletin",
                }
            )

        try:
            collection.add(ids=ids, documents=documents, metadatas=metadatas)
        except Exception as exc:
            print(f"[SupportStore 警告] 寫入獨立向量庫失敗 ({doc.doc_id}): {exc}")

    # ================= 斷點續傳 Checkpoint API =================

    def get_checkpoint(self, checkpoint_key: str) -> Optional[Dict[str, Any]]:
        """讀取指定任務鍵的斷點續傳狀態。"""
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM sync_checkpoints WHERE checkpoint_key = ?",
                (checkpoint_key,),
            ).fetchone()
            return dict(row) if row else None

    def upsert_checkpoint(
        self,
        checkpoint_key: str,
        status: Literal["pending", "in_progress", "done", "failed"],
        cursor_page: int = 0,
        last_doc_id: str = "",
        run_id: str = "",
        error_message: str = "",
    ) -> None:
        """更新斷點續傳檢查點，中斷重跑時可從上次完成的頁數或連結續跑。"""
        now_iso = _utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO sync_checkpoints (
                    checkpoint_key, run_id, status, cursor_page, last_doc_id, updated_at, error_message
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(checkpoint_key) DO UPDATE SET
                    run_id = excluded.run_id,
                    status = excluded.status,
                    cursor_page = excluded.cursor_page,
                    last_doc_id = excluded.last_doc_id,
                    updated_at = excluded.updated_at,
                    error_message = excluded.error_message
                """,
                (checkpoint_key, run_id, status, cursor_page, last_doc_id, now_iso, error_message),
            )

    def reset_checkpoints(self, prefix: Optional[str] = None) -> None:
        """重設斷點續傳紀錄（用於強制全量重抓）。"""
        with self._lock, self._connect() as conn:
            if prefix:
                conn.execute("DELETE FROM sync_checkpoints WHERE checkpoint_key LIKE ?", (f"{prefix}%",))
            else:
                conn.execute("DELETE FROM sync_checkpoints")

    def flush_wal(self) -> None:
        """強制將 SQLite WAL 日誌刷入主資料庫檔，確保每批次寫入後斷線零遺失。"""
        with self._lock, self._connect() as conn:
            conn.execute("PRAGMA wal_checkpoint(PASSIVE);")

    # ================= Release Note 結構化問題條目 API =================

    def upsert_release_note_issues(
        self,
        issues: Sequence[ReleaseNoteIssue],
    ) -> Dict[str, int]:
        """
        批量寫入或去重更新 Release Note / APAR 問題條目（含 FTS5 同步與依版本+狀態聚合向量切片）。
        """
        stats = {"added": 0, "updated": 0, "skipped": 0}
        if not issues:
            return stats

        now_iso = _utc_now_iso()
        changed_groups: Dict[Tuple[str, str, str], List[ReleaseNoteIssue]] = {}

        with self._lock, self._connect() as conn:
            for item in issues:
                if not item.summary:
                    continue
                existing = conn.execute(
                    "SELECT summary, product_codes, status, ptf_version FROM release_note_issues WHERE issue_uid = ?",
                    (item.issue_uid,),
                ).fetchone()
                merged_codes = sorted(
                    set(item.product_codes)
                    | (set(json.loads(existing["product_codes"] or "[]")) if existing else set())
                )
                if (
                    existing
                    and existing["summary"] == item.summary
                    and existing["status"] == item.status
                    and existing["ptf_version"] == item.ptf_version
                ):
                    if merged_codes != sorted(json.loads(existing["product_codes"] or "[]")):
                        conn.execute(
                            "UPDATE release_note_issues SET product_codes = ? WHERE issue_uid = ?",
                            (json.dumps(merged_codes, ensure_ascii=False), item.issue_uid),
                        )
                    stats["skipped"] += 1
                    continue

                op = "updated" if existing else "added"
                stats[op] += 1
                conn.execute(
                    """
                    INSERT INTO release_note_issues (
                        issue_uid, doc_id, release_stream, ptf_version, status,
                        apar_id, component, summary, product_codes, source_url, synced_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(issue_uid) DO UPDATE SET
                        doc_id = excluded.doc_id,
                        release_stream = excluded.release_stream,
                        ptf_version = excluded.ptf_version,
                        status = excluded.status,
                        apar_id = excluded.apar_id,
                        component = excluded.component,
                        summary = excluded.summary,
                        product_codes = excluded.product_codes,
                        source_url = excluded.source_url,
                        synced_at = excluded.synced_at
                    """,
                    (
                        item.issue_uid,
                        item.doc_id,
                        item.release_stream,
                        item.ptf_version,
                        item.status,
                        item.apar_id,
                        item.component,
                        item.summary,
                        json.dumps(merged_codes, ensure_ascii=False),
                        item.source_url,
                        now_iso,
                    ),
                )
                conn.execute("DELETE FROM release_note_issues_fts WHERE issue_uid = ?", (item.issue_uid,))
                conn.execute(
                    """
                    INSERT INTO release_note_issues_fts (
                        issue_uid, ptf_version, status, apar_id, component, summary
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item.issue_uid,
                        item.ptf_version,
                        item.status,
                        item.apar_id,
                        item.component,
                        item.summary,
                    ),
                )
                changed_groups.setdefault((item.doc_id, item.ptf_version, item.status), []).append(item)

        self._reindex_issue_groups_to_vector(changed_groups)
        return stats

    def _reindex_issue_groups_to_vector(
        self,
        groups: Dict[Tuple[str, str, str], List[ReleaseNoteIssue]],
    ) -> None:
        """依 (doc_id, ptf_version, status) 聚合問題摘要寫入獨立 ChromaDB，強化語意現象反查。"""
        if not groups:
            return
        collection = self._get_vector_collection()
        if collection is None:
            return
        ids: List[str] = []
        documents: List[str] = []
        metadatas: List[Dict[str, Any]] = []
        for (doc_id, ptf_ver, status), items in groups.items():
            status_label = "已修正問題 (Fixed)" if status == "fixed" else "尚未修正已知問題 (Known Issue)"
            lines = [f"- [{it.apar_id or it.component}] {it.summary}" for it in items]
            text = f"[Release Note {ptf_ver} - {status_label}]\n" + "\n".join(lines)
            for idx, chunk in enumerate(chunk_markdown_preserving_tables(text, max_chars=1200, overlap_chars=100)):
                cid = f"rnissue::{doc_id}::{ptf_ver}::{status}::c{idx}"
                ids.append(cid)
                documents.append(chunk)
                metadatas.append(
                    {
                        "doc_id": doc_id,
                        "doc_type": "release_notes",
                        "title": f"Release Note {ptf_ver} ({status_label})",
                        "url": items[0].source_url,
                        "ptf_version": ptf_ver,
                        "issue_status": status,
                        "source": f"IBM Release Note {ptf_ver} ({status_label})",
                        "type": "support_bulletin",
                    }
                )
        if ids:
            try:
                collection.upsert(ids=ids, documents=documents, metadatas=metadatas)
            except Exception as exc:
                print(f"[SupportStore 警告] Release Note 問題向量聚合寫入失敗: {exc}")

    def query_release_note_issues(
        self,
        version: Optional[str] = None,
        status: Optional[str] = None,
        apar_id: Optional[str] = None,
        keyword: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        """
        精準查詢每一版本 Release Note 的「已修正問題」或「尚未修正已知問題」。
        支援按版本號（精準如 9.1.3.4 或前綴如 9.1.3）、狀態（fixed / open_known_issue / restriction）、
        APAR/CVE 編號與 FTS5 關鍵字組合過濾。
        """
        clauses: List[str] = []
        params: List[Any] = []

        if version and version.strip():
            v = version.strip()
            clauses.append("(r.ptf_version = ? OR r.ptf_version LIKE ? OR r.release_stream = ? OR r.release_stream LIKE ?)")
            params.extend([v, f"{v}%", v, f"{v}%"])
        if status and status.strip():
            clauses.append("r.status = ?")
            params.append(status.strip().lower())
        if apar_id and apar_id.strip():
            clauses.append("(UPPER(r.apar_id) = ? OR UPPER(r.summary) LIKE ?)")
            aid = apar_id.strip().upper()
            params.extend([aid, f"%{aid}%"])

        fts_uids: Optional[List[str]] = None
        if keyword and keyword.strip():
            tokens = re.findall(r"[A-Za-z0-9_\-\.]{2,}|[\u4e00-\u9fff]{2,}", keyword.strip())
            if tokens:
                fts_expr = " OR ".join(f'"{t}"' for t in tokens[:8])
                with self._lock, self._connect() as conn:
                    try:
                        rows = conn.execute(
                            "SELECT issue_uid FROM release_note_issues_fts WHERE release_note_issues_fts MATCH ? LIMIT ?",
                            (fts_expr, max(limit * 3, 100)),
                        ).fetchall()
                        fts_uids = [r["issue_uid"] for r in rows]
                    except sqlite3.OperationalError:
                        fts_uids = None

        if fts_uids is not None:
            if not fts_uids:
                return []
            placeholders = ",".join("?" for _ in fts_uids)
            clauses.append(f"r.issue_uid IN ({placeholders})")
            params.extend(fts_uids)

        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"""
            SELECT r.*
            FROM release_note_issues r
            {where_sql}
            ORDER BY r.ptf_version DESC, r.status ASC, r.apar_id ASC
            LIMIT ?
        """
        params.append(max(1, min(limit, 200)))

        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()

        results: List[Dict[str, Any]] = []
        for row in rows:
            results.append(
                {
                    "issue_uid": row["issue_uid"],
                    "doc_id": row["doc_id"],
                    "release_stream": row["release_stream"],
                    "ptf_version": row["ptf_version"],
                    "status": row["status"],
                    "apar_id": row["apar_id"],
                    "component": row["component"],
                    "summary": row["summary"],
                    "product_codes": json.loads(row["product_codes"] or "[]"),
                    "source_url": row["source_url"],
                    "synced_at": row["synced_at"],
                }
            )
        return results

    # ================= 同步紀錄 Sync Runs API =================

    def start_sync_run(self, trigger_source: str) -> str:
        """建立一筆新的同步執行紀錄並回傳 run_id。"""
        run_id = str(uuid.uuid4())[:12]
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO sync_runs (run_id, trigger_source, started_at, status)
                VALUES (?, ?, ?, 'running')
                """,
                (run_id, trigger_source, _utc_now_iso()),
            )
        return run_id

    def finish_sync_run(
        self,
        run_id: str,
        status: Literal["success", "partial", "failed"],
        added_count: int = 0,
        updated_count: int = 0,
        skipped_count: int = 0,
        error_message: str = "",
    ) -> None:
        """更新同步執行結果統計。"""
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE sync_runs
                SET finished_at = ?, status = ?, added_count = ?,
                    updated_count = ?, skipped_count = ?, error_message = ?
                WHERE run_id = ?
                """,
                (
                    _utc_now_iso(),
                    status,
                    added_count,
                    updated_count,
                    skipped_count,
                    error_message,
                    run_id,
                ),
            )

    # ================= 三軌混合檢索 API =================

    @staticmethod
    def _compute_recency_boost(date_str: str, doc_type: str) -> float:
        """依發布/修改日期與文件類型計算時效加權。"""
        boost = 0.0
        if doc_type in ("flash", "security_bulletin", "alert"):
            boost += 0.05
        if not date_str:
            return boost
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})", date_str)
        if not m:
            return boost
        try:
            doc_dt = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=timezone.utc)
            age_days = max(0, (datetime.now(timezone.utc) - doc_dt).days)
            if age_days <= 365:
                boost += 0.08
            elif age_days <= 730:
                boost += 0.04
        except ValueError:
            pass
        return boost

    def _row_to_result(self, row: sqlite3.Row, score: float, snippet: Optional[str] = None) -> Dict[str, Any]:
        """將 SQLite 資料列轉為統一檢索結果格式（與 vector_store.query_kb 相容）。"""
        product_codes = json.loads(row["product_codes"] or "[]")
        affected_versions = json.loads(row["affected_versions"] or "[]")
        fixed_versions = json.loads(row["fixed_versions"] or "[]")
        apar_cve_ids = json.loads(row["apar_cve_ids"] or "[]")
        body = snippet or row["markdown_body"]
        if len(body) > 1600:
            body = body[:1600] + "\n...(略)"

        return {
            "content": body,
            "similarity_score": round(min(1.0, max(0.0, score)), 4),
            "metadata": {
                "doc_id": row["doc_id"],
                "doc_type": row["doc_type"],
                "title": row["title"],
                "source": f"IBM Support ({row['doc_type']}): {row['title']}",
                "page": row["modified_date"] or row["published_date"] or "Latest",
                "url": row["url"],
                "type": "support_bulletin",
                "product_codes": product_codes,
                "affected_versions": affected_versions,
                "fixed_versions": fixed_versions,
                "apar_cve_ids": apar_cve_ids,
                "published_date": row["published_date"],
                "modified_date": row["modified_date"],
            },
        }

    def _issue_row_to_result(self, row: sqlite3.Row, score: float) -> Dict[str, Any]:
        """將 release_note_issues 單筆結構化條目轉為統一檢索結果格式（永不截斷核心症狀與修復版本）。"""
        product_codes = json.loads(row["product_codes"] or "[]")
        status_zh = "已修正 (Fixed)" if row["status"] == "fixed" else "尚未修正已知問題 (Known Issue)"
        apar_tag = f"{row['apar_id']} | " if row["apar_id"] else ""
        ptf = row["ptf_version"] or row["release_stream"]
        content = (
            f"[{apar_tag}版本: {ptf} | 狀態: {status_zh} | 元件: {row['component']}]\n"
            f"{row['summary']}"
        )
        return {
            "content": content,
            "similarity_score": round(min(1.0, max(0.0, score)), 4),
            "metadata": {
                "doc_id": row["doc_id"],
                "doc_type": "release_notes",
                "title": f"{row['apar_id'] or row['component']} ({ptf} {status_zh})",
                "source": f"IBM Release Note ({ptf}): {row['apar_id'] or row['component']}",
                "page": ptf,
                "url": row["source_url"],
                "type": "support_bulletin",
                "product_codes": product_codes,
                "affected_versions": [ptf] if row["status"] != "fixed" else [],
                "fixed_versions": [ptf] if row["status"] == "fixed" else [],
                "apar_cve_ids": [row["apar_id"]] if row["apar_id"] else [],
                "published_date": row["synced_at"][:10],
                "modified_date": row["synced_at"][:10],
            },
        }

    def search_support(
        self,
        query: str,
        product_codes: Optional[Sequence[str]] = None,
        doc_types: Optional[Sequence[str]] = None,
        top_k: int = 6,
        expanded_terms: Optional[Sequence[str]] = None,
    ) -> List[Dict[str, Any]]:
        """
        執行四軌混合檢索：
        0. 結構化 release_note_issues_fts（單條 SVAPAR/APAR/Known Issue，永不被大檔截斷）
        1. APAR / SVAPAR / CVE / CMMVC 精準 ID 匹配
        2. SQLite FTS5 關鍵字檢索（搭配關鍵字命中視窗擷取，不截前 1600 字）
        3. 獨立 ChromaDB 語意向量檢索（保留精準切片，支援跨語系 expanded_terms）
        合併去重並結合時效與通告類型加權排序。
        """
        q = (query or "").strip()
        if not q:
            return []

        extra_terms = [str(t).strip() for t in (expanded_terms or []) if str(t).strip()]
        # 針對常見中英現象詞做輕量雙語補強，確保中文提問可直接命中英文 Release Notes / APAR
        q_lower = q.lower()
        bilingual_hints: List[str] = []
        hint_map = (
            (("慢", "很慢", "變慢", "緩慢", "卡頓", "卡住", "延遲"), ["slow", "long time", "performance", "delay"]),
            (("顯示", "显示", "清單", "列表", "畫面"), ["display", "list", "view", "gui"]),
            (("分區", "分区", "partitioning"), ["partition", "partitions"]),
            (("加密", "密碼"), ["encryption", "cipher"]),
            (("重啟", "重启", "當機", "宕机", "重新啟動"), ["reboot", "warmstart", "restart", "crash"]),
            (("複製", "复制", "複寫", "复写"), ["replication", "mirror", "partnership"]),
            (("快照",), ["snapshot", "safeguarded"]),
            (("升級", "升级"), ["upgrade", "code level"]),
        )
        for zh_keys, en_words in hint_map:
            if any(k in q_lower for k in zh_keys):
                bilingual_hints.extend(en_words)

        combined_query = " ".join([q] + extra_terms + bilingual_hints).strip()
        tokens = re.findall(r"SVAPAR-\d{4,8}|[A-Za-z0-9_\-\.]{2,}|[\u4e00-\u9fff]{2,}", combined_query, re.IGNORECASE)
        en_tokens = [t for t in tokens if re.match(r"^[A-Za-z0-9_\-\.]+$", t) and len(t) >= 2]
        # 去除常見虛詞避免稀釋命中視窗
        stop_en = {"the", "and", "for", "with", "from", "that", "this", "are", "was", "not", "all", "can"}
        meaningful_en = [t for t in en_tokens if t.lower() not in stop_en]
        # 針對英文複數與 -ing 形式補上詞幹（如 partitioning -> partition）
        stemmed_en: List[str] = []
        for t in meaningful_en:
            stemmed_en.append(t)
            tl = t.lower()
            if tl.endswith("ing") and len(tl) > 5:
                stemmed_en.append(tl[:-3])
            elif tl.endswith("s") and len(tl) > 4:
                stemmed_en.append(tl[:-1])
        dedup_tokens = list(dict.fromkeys(stemmed_en + [t for t in tokens if t not in meaningful_en]))

        filter_products = {c.strip().upper() for c in (product_codes or []) if c and c.strip()}
        filter_types = {t.strip().lower() for t in (doc_types or []) if t and t.strip()}

        candidates: Dict[str, Tuple[float, Optional[str]]] = {}
        issue_results: List[Dict[str, Any]] = []

        def _register(doc_id: str, base_score: float, snippet: Optional[str] = None) -> None:
            prev = candidates.get(doc_id)
            if prev is None:
                candidates[doc_id] = (base_score, snippet)
            else:
                # 優先保留非空切片，避免 FTS5 高分把 ChromaDB 的精準切片覆蓋成 None
                kept_snippet = snippet if snippet is not None else prev[1]
                candidates[doc_id] = (max(base_score, prev[0]), kept_snippet)

        with self._lock, self._connect() as conn:
            # Track 0: 結構化 release_note_issues 精準檢索（直取單條 SVAPAR / APAR / Known Issue）
            if not filter_types or "release_notes" in filter_types or "apar" in filter_types:
                exact_ids = extract_exact_ids(combined_query)
                matched_issue_uids: Dict[str, float] = {}
                for eid in exact_ids:
                    for r in conn.execute(
                        "SELECT issue_uid FROM release_note_issues WHERE UPPER(apar_id) = ? OR UPPER(summary) LIKE ?",
                        (eid, f"%{eid}%"),
                    ).fetchall():
                        matched_issue_uids[r["issue_uid"]] = 0.99

                fts_terms = [t for t in dedup_tokens if len(t) >= 2][:14]
                if fts_terms:
                    fts_expr = " OR ".join(f'"{t}"' for t in fts_terms)
                    try:
                        i_rows = conn.execute(
                            """
                            SELECT issue_uid, bm25(release_note_issues_fts) AS rank
                            FROM release_note_issues_fts
                            WHERE release_note_issues_fts MATCH ?
                            ORDER BY rank
                            LIMIT ?
                            """,
                            (fts_expr, top_k * 3),
                        ).fetchall()
                        for r in i_rows:
                            uid = r["issue_uid"]
                            rank_val = float(r["rank"] or 0.0)
                            # bm25 越負代表同時命中越多查詢關鍵字
                            sc = min(0.95, 0.70 + min(0.25, max(0.0, -rank_val) * 0.015))
                            if uid not in matched_issue_uids or sc > matched_issue_uids[uid]:
                                matched_issue_uids[uid] = sc
                    except sqlite3.OperationalError:
                        pass

                if matched_issue_uids:
                    ph = ",".join("?" for _ in matched_issue_uids)
                    for irow in conn.execute(
                        f"SELECT * FROM release_note_issues WHERE issue_uid IN ({ph})",
                        tuple(matched_issue_uids.keys()),
                    ).fetchall():
                        if filter_products:
                            row_prods = set(json.loads(irow["product_codes"] or "[]"))
                            if row_prods and not (row_prods & filter_products):
                                continue
                        # 依獨立英文查詢詞覆蓋率與版本世代做二次精排，讓新版且高覆蓋之 SVAPAR 排最前
                        sum_lower = (irow["summary"] or "").lower()
                        coverage = sum(1 for t in set(stemmed_en) if t.lower() in sum_lower)
                        boost = min(0.14, coverage * 0.03)
                        if irow["apar_id"]:
                            boost += 0.03
                        ver_str = str(irow["ptf_version"] or irow["release_stream"] or "")
                        if ver_str.startswith("9."):
                            boost += 0.06
                        elif ver_str.startswith("8.7"):
                            boost += 0.04
                        elif ver_str.startswith("8.6"):
                            boost += 0.02
                        issue_results.append(self._issue_row_to_result(irow, matched_issue_uids[irow["issue_uid"]] + boost))

            # Track 1: APAR / SVAPAR / CVE / CMMVC 精準命中
            exact_ids = extract_exact_ids(combined_query)
            for eid in exact_ids:
                rows = conn.execute(
                    "SELECT doc_id FROM support_documents WHERE UPPER(apar_cve_ids) LIKE ? OR UPPER(title) LIKE ?",
                    (f"%{eid}%", f"%{eid}%"),
                ).fetchall()
                for r in rows:
                    _register(r["doc_id"], 0.96)

            # Track 2: SQLite FTS5 檢索
            fts_tokens = dedup_tokens[:12]
            if fts_tokens:
                fts_expr = " OR ".join(f'"{tok}"' for tok in fts_tokens)
                try:
                    fts_rows = conn.execute(
                        """
                        SELECT doc_id, bm25(support_documents_fts) AS rank
                        FROM support_documents_fts
                        WHERE support_documents_fts MATCH ?
                        ORDER BY rank
                        LIMIT ?
                        """,
                        (fts_expr, top_k * 3),
                    ).fetchall()
                    for r in fts_rows:
                        norm_score = min(0.88, 0.62 + 0.25 / (1.0 + max(0.0, float(r["rank"] or 0.0) + 5.0)))
                        _register(r["doc_id"], norm_score)
                except sqlite3.OperationalError:
                    pass

        # Track 3: 獨立 ChromaDB 向量檢索（以跨語系擴展查詢檢索精準切片）
        collection = self._get_vector_collection()
        if collection is not None:
            try:
                if collection.count() > 0:
                    vec_res = collection.query(query_texts=[combined_query], n_results=min(top_k * 3, collection.count()))
                    metas = (vec_res.get("metadatas") or [[]])[0]
                    docs = (vec_res.get("documents") or [[]])[0]
                    dists = (vec_res.get("distances") or [[]])[0]
                    for meta, doc_text, dist in zip(metas, docs, dists):
                        did = str((meta or {}).get("doc_id") or "")
                        if not did:
                            continue
                        sim = max(0.0, 1.0 - float(dist))
                        _register(did, sim, snippet=doc_text)
            except Exception as exc:
                print(f"[SupportStore 警告] 向量檢索略過（改用 FTS5 結果）: {exc}")

        results: List[Dict[str, Any]] = list(issue_results)
        if candidates:
            with self._lock, self._connect() as conn:
                placeholders = ",".join("?" for _ in candidates)
                rows = conn.execute(
                    f"SELECT * FROM support_documents WHERE doc_id IN ({placeholders})",
                    tuple(candidates.keys()),
                ).fetchall()

                for row in rows:
                    if filter_types and row["doc_type"].lower() not in filter_types:
                        continue
                    row_products = set(json.loads(row["product_codes"] or "[]"))
                    if filter_products and not (row_products & filter_products):
                        continue
                    base_score, snippet = candidates[row["doc_id"]]
                    if snippet is None:
                        snippet = _extract_keyword_window(row["markdown_body"], dedup_tokens, window_chars=1600)
                    boost = self._compute_recency_boost(
                        row["modified_date"] or row["published_date"],
                        row["doc_type"],
                    )
                    results.append(self._row_to_result(row, base_score + boost, snippet=snippet))

        results.sort(key=lambda item: item["similarity_score"], reverse=True)
        return results[:top_k]

    def get_sync_status(self) -> Dict[str, Any]:
        """回傳 Support 知識庫統計、各文件類型分布與最近同步紀錄。"""
        with self._lock, self._connect() as conn:
            total_docs = conn.execute("SELECT COUNT(*) FROM support_documents").fetchone()[0]
            type_rows = conn.execute(
                "SELECT doc_type, COUNT(*) AS cnt FROM support_documents GROUP BY doc_type"
            ).fetchall()
            recent_runs = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM sync_runs ORDER BY started_at DESC LIMIT 5"
                ).fetchall()
            ]
            checkpoint_rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM sync_checkpoints GROUP BY status"
            ).fetchall()
            issue_total = conn.execute("SELECT COUNT(*) FROM release_note_issues").fetchone()[0]
            issue_status_rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM release_note_issues GROUP BY status"
            ).fetchall()

        vector_count = 0
        collection = self._get_vector_collection()
        if collection is not None:
            try:
                vector_count = collection.count()
            except Exception:
                vector_count = 0

        return {
            "total_documents": total_docs,
            "vector_chunks": vector_count,
            "by_doc_type": {r["doc_type"]: r["cnt"] for r in type_rows},
            "release_note_issues_count": issue_total,
            "by_issue_status": {r["status"]: r["cnt"] for r in issue_status_rows},
            "checkpoints": {r["status"]: r["cnt"] for r in checkpoint_rows},
            "sqlite_path": str(self.sqlite_path),
            "vector_db_dir": str(self.vector_db_dir),
            "last_sync": recent_runs[0] if recent_runs else None,
            "recent_runs": recent_runs,
        }


_DEFAULT_STORE: Optional[SupportStore] = None
_DEFAULT_STORE_LOCK = threading.Lock()


def get_support_store() -> SupportStore:
    """取得全域單例 SupportStore。"""
    global _DEFAULT_STORE
    with _DEFAULT_STORE_LOCK:
        if _DEFAULT_STORE is None:
            _DEFAULT_STORE = SupportStore()
        return _DEFAULT_STORE
