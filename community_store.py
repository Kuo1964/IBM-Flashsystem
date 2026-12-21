"""
IBM FlashSystem Community 獨立第三層「社群 Q&A 參考儲存層」
設計原則：
1. 實體完全隔離於 ~/.ibm_flashsystem_kb/community_qa.sqlite3 與 community_vector_db，
   絕不寫入或影響第一層 16 GB 官方手冊主庫與第二層官方 Support 通告庫。
2. 僅作「非官方社群參考佐證」，預設排除無回覆之空提問串（reply_count == 0），
   優先加權具備 Best Answer 與 IBMer / IBM Champions 回覆之討論串。
3. 支援斷點續傳檢查點、thread_id/content_hash 去重與 WAL 批次刷盤。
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

UpsertStatus = Literal["added", "updated", "skipped"]


def _utc_now_iso() -> str:
    """回傳 UTC ISO-8601 時間字串。"""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def compute_thread_hash(title: str, question_body: str, best_answer_body: str, reply_count: int) -> str:
    """計算討論串雜湊（含回覆數，有新回覆時自動觸發增量更新）。"""
    payload = f"{title.strip()}\n{reply_count}\n{question_body.strip()}\n{best_answer_body.strip()}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass
class CommunityThread:
    """IBM FlashSystem Community 討論串領域模型。"""

    thread_id: str
    title: str
    url: str
    community_key: str = ""
    posted_date: str = ""
    last_activity_date: str = ""
    reply_count: int = 0
    has_best_answer: bool = False
    has_ibm_reply: bool = False
    question_body: str = ""
    best_answer_body: str = ""
    replies: List[Dict[str, Any]] = field(default_factory=list)
    content_hash: str = ""

    def __post_init__(self) -> None:
        self.thread_id = str(self.thread_id).strip()
        self.title = re.sub(r"\s+", " ", str(self.title or "")).strip()
        self.url = str(self.url or "").strip()
        self.question_body = (self.question_body or "").strip()
        self.best_answer_body = (self.best_answer_body or "").strip()
        if not self.content_hash:
            self.content_hash = compute_thread_hash(
                self.title, self.question_body, self.best_answer_body, self.reply_count
            )


class CommunityStore:
    """
    獨立第三層 IBM Community 社群參考資料庫（SQLite WAL + FTS5 + 獨立 ChromaDB Collection）。
    """

    COLLECTION_NAME = "ibm_community_qa"

    def __init__(
        self,
        sqlite_path: Optional[Path] = None,
        vector_db_dir: Optional[Path] = None,
        enable_vector: bool = True,
    ) -> None:
        self.sqlite_path = Path(sqlite_path or config.COMMUNITY_SQLITE_PATH)
        self.vector_db_dir = Path(vector_db_dir or config.COMMUNITY_VECTOR_DB_DIR)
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
        """建立社群討論串主表、FTS5 全文索引、同步紀錄與斷點續傳表。"""
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS community_threads (
                    thread_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    url TEXT NOT NULL UNIQUE,
                    community_key TEXT NOT NULL DEFAULT '',
                    posted_date TEXT NOT NULL DEFAULT '',
                    last_activity_date TEXT NOT NULL DEFAULT '',
                    reply_count INTEGER NOT NULL DEFAULT 0,
                    has_best_answer INTEGER NOT NULL DEFAULT 0,
                    has_ibm_reply INTEGER NOT NULL DEFAULT 0,
                    question_body TEXT NOT NULL DEFAULT '',
                    best_answer_body TEXT NOT NULL DEFAULT '',
                    replies_json TEXT NOT NULL DEFAULT '[]',
                    content_hash TEXT NOT NULL,
                    synced_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_comm_reply_best
                    ON community_threads(reply_count, has_best_answer, last_activity_date DESC);

                CREATE VIRTUAL TABLE IF NOT EXISTS community_threads_fts USING fts5(
                    thread_id UNINDEXED,
                    title,
                    question_body,
                    best_answer_body,
                    replies_text
                );

                CREATE TABLE IF NOT EXISTS community_sync_runs (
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

                CREATE TABLE IF NOT EXISTS community_sync_checkpoints (
                    checkpoint_key TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending',
                    cursor_page INTEGER NOT NULL DEFAULT 0,
                    last_thread_id TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    error_message TEXT DEFAULT ''
                );
                """
            )

    def _get_vector_collection(self) -> Any:
        """延遲初始化獨立 ChromaDB Collection（ibm_community_qa）。"""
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
                print(f"[CommunityStore 警告] 獨立 ChromaDB 初始化失敗，降級至 SQLite/FTS5: {exc}")
                self._chroma_collection = None
            return self._chroma_collection

    def get_thread_meta(self, thread_id: str) -> Optional[Dict[str, Any]]:
        """依 thread_id 查詢現有討論串中繼資料（供增量去重跳過）。"""
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT thread_id, url, reply_count, has_best_answer, content_hash, synced_at FROM community_threads WHERE thread_id = ?",
                (thread_id,),
            ).fetchone()
            return dict(row) if row else None

    def upsert_thread(self, thread: CommunityThread) -> UpsertStatus:
        """寫入或增量更新單篇社群討論串（content_hash 相同時自動跳過）。"""
        now_iso = _utc_now_iso()
        replies_text = "\n\n".join(
            f"[{r.get('author', 'User')}{' (Best Answer)' if r.get('is_best_answer') else ''}] {r.get('body', '')}"
            for r in thread.replies
            if r.get("body")
        )
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT content_hash FROM community_threads WHERE thread_id = ?",
                (thread.thread_id,),
            ).fetchone()
            if existing and existing["content_hash"] == thread.content_hash:
                return "skipped"

            status: UpsertStatus = "updated" if existing else "added"
            conn.execute(
                """
                INSERT INTO community_threads (
                    thread_id, title, url, community_key, posted_date, last_activity_date,
                    reply_count, has_best_answer, has_ibm_reply,
                    question_body, best_answer_body, replies_json, content_hash, synced_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(thread_id) DO UPDATE SET
                    title = excluded.title,
                    url = excluded.url,
                    community_key = excluded.community_key,
                    posted_date = excluded.posted_date,
                    last_activity_date = excluded.last_activity_date,
                    reply_count = excluded.reply_count,
                    has_best_answer = excluded.has_best_answer,
                    has_ibm_reply = excluded.has_ibm_reply,
                    question_body = excluded.question_body,
                    best_answer_body = excluded.best_answer_body,
                    replies_json = excluded.replies_json,
                    content_hash = excluded.content_hash,
                    synced_at = excluded.synced_at
                """,
                (
                    thread.thread_id,
                    thread.title,
                    thread.url,
                    thread.community_key,
                    thread.posted_date,
                    thread.last_activity_date,
                    thread.reply_count,
                    1 if thread.has_best_answer else 0,
                    1 if thread.has_ibm_reply else 0,
                    thread.question_body,
                    thread.best_answer_body,
                    json.dumps(thread.replies, ensure_ascii=False),
                    thread.content_hash,
                    now_iso,
                ),
            )
            conn.execute("DELETE FROM community_threads_fts WHERE thread_id = ?", (thread.thread_id,))
            conn.execute(
                """
                INSERT INTO community_threads_fts (
                    thread_id, title, question_body, best_answer_body, replies_text
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    thread.thread_id,
                    thread.title,
                    thread.question_body,
                    thread.best_answer_body,
                    replies_text[:12000],
                ),
            )

        # 僅對有回覆的討論串建立向量索引，保持向量庫高訊噪比
        if thread.reply_count > 0:
            self._reindex_vector_thread(thread, replies_text)
        return status

    def _reindex_vector_thread(self, thread: CommunityThread, replies_text: str) -> None:
        """將討論串（問題 + Best Answer / 精選回覆）寫入獨立 ChromaDB Collection。"""
        collection = self._get_vector_collection()
        if collection is None:
            return
        try:
            collection.delete(where={"thread_id": thread.thread_id})
        except Exception:
            pass

        answer_seg = thread.best_answer_body or replies_text[:1600]
        combined = (
            f"[IBM Community 社群參考討論] {thread.title}\n"
            f"發問摘要: {thread.question_body[:900]}\n"
            f"{'最佳解答 (Best Answer)' if thread.has_best_answer else '社群回覆摘錄'}: {answer_seg[:1400]}"
        )
        # 每篇控制為 1～2 個高密度切片
        chunks = [combined[i : i + 1400] for i in range(0, min(len(combined), 2800), 1250)]
        ids = [f"{thread.thread_id}::c{idx}" for idx in range(len(chunks))]
        metadatas = [
            {
                "thread_id": thread.thread_id,
                "title": thread.title[:200],
                "url": thread.url,
                "reply_count": thread.reply_count,
                "has_best_answer": bool(thread.has_best_answer),
                "has_ibm_reply": bool(thread.has_ibm_reply),
                "posted_date": thread.posted_date,
                "type": "community_reference",
            }
            for _ in chunks
        ]
        try:
            collection.add(ids=ids, documents=chunks, metadatas=metadatas)
        except Exception as exc:
            print(f"[CommunityStore 警告] 寫入社群向量庫失敗 ({thread.thread_id}): {exc}")

    # ================= 斷點續傳與同步紀錄 API =================

    def get_checkpoint(self, checkpoint_key: str) -> Optional[Dict[str, Any]]:
        """讀取指定社群同步任務之斷點狀態。"""
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM community_sync_checkpoints WHERE checkpoint_key = ?",
                (checkpoint_key,),
            ).fetchone()
            return dict(row) if row else None

    def upsert_checkpoint(
        self,
        checkpoint_key: str,
        status: Literal["pending", "in_progress", "done", "failed"],
        cursor_page: int = 0,
        last_thread_id: str = "",
        run_id: str = "",
        error_message: str = "",
    ) -> None:
        """更新社群同步斷點檢查點。"""
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO community_sync_checkpoints (
                    checkpoint_key, run_id, status, cursor_page, last_thread_id, updated_at, error_message
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(checkpoint_key) DO UPDATE SET
                    run_id = excluded.run_id,
                    status = excluded.status,
                    cursor_page = excluded.cursor_page,
                    last_thread_id = excluded.last_thread_id,
                    updated_at = excluded.updated_at,
                    error_message = excluded.error_message
                """,
                (checkpoint_key, run_id, status, cursor_page, last_thread_id, _utc_now_iso(), error_message),
            )

    def reset_checkpoints(self, prefix: Optional[str] = None) -> None:
        """重設社群同步斷點。"""
        with self._lock, self._connect() as conn:
            if prefix:
                conn.execute("DELETE FROM community_sync_checkpoints WHERE checkpoint_key LIKE ?", (f"{prefix}%",))
            else:
                conn.execute("DELETE FROM community_sync_checkpoints")

    def flush_wal(self) -> None:
        """強制刷盤 SQLite WAL 日誌，確保每批次落盤斷線零損失。"""
        with self._lock, self._connect() as conn:
            conn.execute("PRAGMA wal_checkpoint(PASSIVE);")

    def start_sync_run(self, trigger_source: str) -> str:
        """建立一筆新的社群同步執行紀錄。"""
        run_id = str(uuid.uuid4())[:12]
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO community_sync_runs (run_id, trigger_source, started_at, status) VALUES (?, ?, ?, 'running')",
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
        """更新社群同步執行紀錄統計。"""
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE community_sync_runs
                SET finished_at = ?, status = ?, added_count = ?, updated_count = ?, skipped_count = ?, error_message = ?
                WHERE run_id = ?
                """,
                (_utc_now_iso(), status, added_count, updated_count, skipped_count, error_message, run_id),
            )

    # ================= 社群參考雙軌檢索 API =================

    def _row_to_reference_result(self, row: sqlite3.Row, score: float) -> Dict[str, Any]:
        """將社群討論列轉為明確標註為非官方參考之統一檢索結果格式。"""
        replies = json.loads(row["replies_json"] or "[]")
        best_body = row["best_answer_body"] or ""
        if not best_body and replies:
            best_body = "\n".join(
                f"- [{r.get('author', '社群成員')}] {str(r.get('body', ''))[:380]}" for r in replies[:3]
            )
        badge = "含最佳解答 (Best Answer)" if row["has_best_answer"] else f"{row['reply_count']} 則社群回覆"
        if row["has_ibm_reply"]:
            badge += " / 含 IBM 成員參與"
        content = (
            f"[非官方社群討論參考 | {badge}]\n"
            f"主題: {row['title']}\n"
            f"發問摘要: {row['question_body'][:450]}\n"
            f"社群討論重點: {best_body[:950]}"
        )
        return {
            "content": content,
            "similarity_score": round(min(1.0, max(0.0, score)), 4),
            "metadata": {
                "thread_id": row["thread_id"],
                "title": row["title"],
                "source": f"IBM Community 參考: {row['title'][:100]}",
                "page": row["posted_date"] or "Community",
                "url": row["url"],
                "type": "community_reference",
                "reply_count": row["reply_count"],
                "has_best_answer": bool(row["has_best_answer"]),
                "has_ibm_reply": bool(row["has_ibm_reply"]),
                "posted_date": row["posted_date"],
            },
        }

    def search_community(
        self,
        query: str,
        expanded_terms: Optional[Sequence[str]] = None,
        require_replies: bool = True,
        top_k: int = 3,
    ) -> List[Dict[str, Any]]:
        """
        檢索獨立第三層社群參考庫（SQLite FTS5 + 獨立 ChromaDB 語意向量）。
        預設排除 reply_count == 0 之無回覆空串，並優先加權 Best Answer 與 IBM 成員回覆。
        """
        q = (query or "").strip()
        if not q:
            return []

        extra = [str(t).strip() for t in (expanded_terms or []) if str(t).strip()]
        combined = " ".join([q] + extra).strip()
        tokens = re.findall(r"[A-Za-z0-9_\-\.]{2,}|[\u4e00-\u9fff]{2,}", combined)
        en_tokens = [t for t in tokens if re.match(r"^[A-Za-z0-9_\-\.]+$", t) and len(t) >= 2]
        stop_en = {"the", "and", "for", "with", "from", "that", "this", "are", "was", "not", "all", "can", "ibm"}
        meaningful_en = [t for t in en_tokens if t.lower() not in stop_en]
        dedup_tokens = list(dict.fromkeys(meaningful_en + [t for t in tokens if t not in meaningful_en]))

        candidates: Dict[str, float] = {}

        def _reg(tid: str, sc: float) -> None:
            if tid and (tid not in candidates or sc > candidates[tid]):
                candidates[tid] = sc

        with self._lock, self._connect() as conn:
            if dedup_tokens:
                fts_expr = " OR ".join(f'"{t}"' for t in dedup_tokens[:12])
                try:
                    rows = conn.execute(
                        """
                        SELECT thread_id, bm25(community_threads_fts) AS rank
                        FROM community_threads_fts
                        WHERE community_threads_fts MATCH ?
                        ORDER BY rank
                        LIMIT ?
                        """,
                        (fts_expr, top_k * 5),
                    ).fetchall()
                    for r in rows:
                        rank_val = float(r["rank"] or 0.0)
                        sc = min(0.86, 0.58 + min(0.28, max(0.0, -rank_val) * 0.018))
                        _reg(r["thread_id"], sc)
                except sqlite3.OperationalError:
                    pass

        collection = self._get_vector_collection()
        if collection is not None:
            try:
                if collection.count() > 0:
                    vec_res = collection.query(query_texts=[combined], n_results=min(top_k * 4, collection.count()))
                    metas = (vec_res.get("metadatas") or [[]])[0]
                    dists = (vec_res.get("distances") or [[]])[0]
                    for meta, dist in zip(metas, dists):
                        tid = str((meta or {}).get("thread_id") or "")
                        if tid:
                            _reg(tid, max(0.0, 1.0 - float(dist)))
            except Exception as exc:
                print(f"[CommunityStore 警告] 社群向量檢索略過（改用 FTS5）: {exc}")

        if not candidates:
            return []

        results: List[Dict[str, Any]] = []
        with self._lock, self._connect() as conn:
            ph = ",".join("?" for _ in candidates)
            rows = conn.execute(
                f"SELECT * FROM community_threads WHERE thread_id IN ({ph})",
                tuple(candidates.keys()),
            ).fetchall()
            for row in rows:
                if require_replies and int(row["reply_count"] or 0) <= 0:
                    continue
                score = candidates[row["thread_id"]]
                # 關鍵字覆蓋率與可信度加權
                blob = f"{row['title']} {row['question_body']} {row['best_answer_body']}".lower()
                cov = sum(1 for t in set(meaningful_en) if t.lower() in blob)
                score += min(0.12, cov * 0.025)
                if row["has_best_answer"]:
                    score += 0.06
                if row["has_ibm_reply"]:
                    score += 0.04
                results.append(self._row_to_reference_result(row, score))

        results.sort(key=lambda item: item["similarity_score"], reverse=True)
        return results[:top_k]

    def get_sync_status(self) -> Dict[str, Any]:
        """回傳獨立社群參考庫統計與同步狀態。"""
        with self._lock, self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM community_threads").fetchone()[0]
            with_replies = conn.execute("SELECT COUNT(*) FROM community_threads WHERE reply_count > 0").fetchone()[0]
            best_cnt = conn.execute("SELECT COUNT(*) FROM community_threads WHERE has_best_answer = 1").fetchone()[0]
            ibm_cnt = conn.execute("SELECT COUNT(*) FROM community_threads WHERE has_ibm_reply = 1").fetchone()[0]
            cp_rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM community_sync_checkpoints GROUP BY status"
            ).fetchall()
            recent = [
                dict(r)
                for r in conn.execute("SELECT * FROM community_sync_runs ORDER BY started_at DESC LIMIT 5").fetchall()
            ]

        vec_count = 0
        collection = self._get_vector_collection()
        if collection is not None:
            try:
                vec_count = collection.count()
            except Exception:
                vec_count = 0

        return {
            "total_threads": total,
            "threads_with_replies": with_replies,
            "threads_with_best_answer": best_cnt,
            "threads_with_ibm_reply": ibm_cnt,
            "vector_chunks": vec_count,
            "checkpoints": {r["status"]: r["cnt"] for r in cp_rows},
            "sqlite_path": str(self.sqlite_path),
            "vector_db_dir": str(self.vector_db_dir),
            "last_sync": recent[0] if recent else None,
            "recent_runs": recent,
        }


_DEFAULT_COMMUNITY_STORE: Optional[CommunityStore] = None
_DEFAULT_COMMUNITY_LOCK = threading.Lock()


def get_community_store() -> CommunityStore:
    """取得全域單例 CommunityStore。"""
    global _DEFAULT_COMMUNITY_STORE
    with _DEFAULT_COMMUNITY_LOCK:
        if _DEFAULT_COMMUNITY_STORE is None:
            _DEFAULT_COMMUNITY_STORE = CommunityStore()
        return _DEFAULT_COMMUNITY_STORE
