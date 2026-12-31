# IBM FlashSystem 專家系統 (`Knowledge_DB`) 專案開發指引

## 技術棧
- **語言與框架**：Python 3.12（`.venv/bin/python`）、FastAPI（`web_app.py`）、FastMCP（`mcp_server.py`）
- **雙層資料庫架構**：
  - **主知識庫（受保護，~16 GB / 227 萬切片）**：`~/.ibm_flashsystem_kb/vector_db`（ChromaDB `ibm_flashsystem_kb`）+ `raw_data/pdfs/`
  - **獨立 IBM Support 知識庫（輕量 ~141 MB）**：`~/.ibm_flashsystem_kb/support_kb.sqlite3`（SQLite WAL + FTS5 + `release_note_issues` + 斷點表）+ `~/.ibm_flashsystem_kb/support_vector_db`（獨立 ChromaDB `ibm_support_kb`）
  - **認證與審計**：`storage_audit.db`（SQLite）
- **模型與爬蟲**：Gemini / OpenAI / Ollama（`nomic-embed-text` + ONNX 768d 回退）、httpx、BeautifulSoup4、Playwright

## 核心模組地圖
- `rag_core.py`：SSOT 中央推理引擎（4 階意圖分流 + Support 庫智慧並聯 + 結構化版本問題注入）
- `research_agent.py`：多輪工具代理（7 工具：主庫、紅皮書目錄、PDF 頁讀、CLI 查證、Support 檢索、即時補查、Release Notes 結構化查詢）
- `grounding_auditor.py`：497 筆官方 CLI 白名單與旗標審計（受保護模組，勿削弱防幻覺規則）
- `support_store.py` / `support_crawler.py` / `support_sync.py` / `fix_central_crawler.py`：獨立 IBM Support 與三軌 Release Notes/APAR 擷取、斷點續傳、去重與儲存層
- `web_app.py` / `scale_proxy.py` / `auth.py` / `audit_logger.py` / `cli.py`：多產品共用 Web Portal（直連 FlashSystem、反向代理 Storage Scale）、審核制 JWT 認證、審計日誌與 CLI 入口
- `scripts/bob_installer.py` / `Export_DB_For_New_Mac.command`：跨 Mac 資料庫匯出與一鍵還原（含 Support 庫）

## 常用指令
- **執行多產品閘道與認證回歸測試**：
  `.venv/bin/python -m unittest tests/test_multi_product_gateway.py tests/test_auto_provisioning_auth.py -v`
- **執行 Support 與 Release Notes 回歸測試**：
  `.venv/bin/python -m unittest tests/test_ibm_support_kb.py tests/test_fix_central_release_notes.py -v`
- **檢視知識庫與 Support 統計**：`.venv/bin/python cli.py stats`
- **增量同步 IBM Support 通告**：`.venv/bin/python cli.py sync-support`
- **三軌同步 Release Notes / APAR**：`.venv/bin/python cli.py sync-release-notes`
- **安裝/移除每週背景自動排程**：`bash scripts/install_support_sync_launchd.sh [--uninstall]`

## 專案規範與防破壞紅線
- 所有函式必須具明確 Type Hints，程式碼註解與文件一律使用繁體中文。
- **嚴禁修改或寫入既有 16 GB 主向量庫結構**；動態 Support 情報一律寫入獨立 `support_kb.sqlite3` 與 `support_vector_db`。
- 領域術語依循 [CONTEXT.md](CONTEXT.md)，Issue 追蹤依循 [AGENTS.md](AGENTS.md)。
- 變更一律先開獨立 `feature/*` 分支並通過回歸測試，再合併回 `main`。
