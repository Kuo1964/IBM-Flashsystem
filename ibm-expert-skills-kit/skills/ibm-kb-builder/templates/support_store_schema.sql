-- 第二層：獨立 IBM Support / Release Notes / APAR 知識庫 Schema
-- 採 SQLite WAL 模式與 FTS5 全文索引，與第一層靜態主庫物理隔離

PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS support_documents (
    doc_id TEXT PRIMARY KEY,
    source_type TEXT NOT NULL,           -- 'support_flash' | 'security_bulletin' | 'apar' | 'release_note'
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    product_version TEXT DEFAULT '',
    published_at TEXT DEFAULT '',
    content_hash TEXT NOT NULL,
    body_markdown TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS release_note_issues (
    issue_id TEXT PRIMARY KEY,           -- APAR / Defect 編號
    product_version TEXT NOT NULL,
    fixed_in_version TEXT DEFAULT '',
    severity TEXT DEFAULT '',
    summary TEXT NOT NULL,
    url TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sync_checkpoints (
    source_key TEXT PRIMARY KEY,
    last_cursor TEXT DEFAULT '',
    last_synced_at TEXT NOT NULL,
    status TEXT NOT NULL                 -- 'ok' | 'partial' | 'failed'
);

CREATE VIRTUAL TABLE IF NOT EXISTS support_fts USING fts5(
    doc_id UNINDEXED,
    title,
    body_markdown,
    content='support_documents',
    content_rowid='rowid'
);
