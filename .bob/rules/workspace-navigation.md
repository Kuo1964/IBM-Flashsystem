---
description: IBM FlashSystem Knowledge_DB 工作區導航、精準檢索與獨立 Worktree 隔離規範
globs: "**/*"
alwaysApply: true
---

# 工作區精準檢索與工具介面規範 (Workspace Navigation)

## 1. 精準檢索與大型檔案隔離 (Scoped Search Guardrails)
* **禁止全目錄無差別掃描**：嚴禁在專案根目錄直接對 `*` 執行未過濾的 `grep` 或 `find`。
* **強制排除大型資料與二進位資產**：檢索或讀取檔案時，必須明確略過以下目錄與檔案：
  * `vector_db/`（獨立 16 GB ChromaDB 向量庫）
  * `raw_data/pdfs/`（獨立 5.6 GB 官方 PDF 手冊）
  * `raw_data/authoritative_pdfs_fts.sqlite3`、`extracted_images/`、`backups/`、`logs/`、`.venv/`
  * `db_trace.log`、`cloudflared.log`、`trace.log`、`web_app.log`

## 2. 核心模組職責映射 (Core Module Map)
* **MCP 伺服器介面**：`mcp_server.py`（由 `.bob/mcp.json` 透過 `./scripts/run_bob_mcp.sh` 啟動）
* **自主原廠查證工具**：`research_agent.py`（紅皮書 TOC、PDF 翻頁、9.1.0 CLI 手冊核對）
* **雙軌檢索核心**：`vector_store.py`（ChromaDB 語意 + SQLite FTS5 BM25）
* **幻覺攔截與引述稽核**：`grounding_auditor.py`
* **跨架構意圖消歧**：`universal_ambiguity_detector.py`
* **中央提示詞與專家推理**：`prompts.py`、`rag_core.py`
* **獨立系統設定**：`config.py`（優先讀取本目錄 `.env` 之 `VECTOR_DB_PATH=./vector_db`）

## 3. 獨立虛擬環境與品質規範
* 執行 Python 腳本或測試時，一律使用本目錄獨立虛擬環境 `.venv/bin/python`（相對路徑，不寫死本機絕對路徑）。
* 所有新增或修改之 Python 函式必須具備明確的 Type Hints 與繁體中文註解，並通過 `tests/` 自動化測試驗證。
