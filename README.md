# IBM FlashSystem 企業級 AI 技術專家知識庫 (`Knowledge_DB`)

專為 **IBM FlashSystem 全系列儲存陣列**（FS5000 / FS5200 / FS5600 / FS7300 / FS9500）與 **SAN Volume Controller (SVC) / Storage Virtualize** 打造的企業級多模態 RAG（Retrieval-Augmented Generation）技術專家系統與 MCP（Model Context Protocol）知識庫伺服器。

本系統以**「領域防禦與原廠高可信度」**為核心設計哲學，整合單一真理來源中央推理引擎、跨架構歧義偵測、官方手冊防幻覺審計、多模態圖表離線解析與審核制企業級 Web Portal，讓現場工程師、售前顧問與 AI Agent 皆能取得具備精確原廠出處的診斷與維運指引。

---

## 目錄

- [核心特色與技術亮點](#核心特色與技術亮點)
- [系統架構](#系統架構)
- [專案目錄與核心模組導覽](#專案目錄與核心模組導覽)
- [環境需求與快速開始](#環境需求與快速開始)
- [啟動方式與使用介面](#啟動方式與使用介面)
- [Web Portal API 總覽](#web-portal-api-總覽)
- [MCP Server 整合](#mcp-server-整合)
- [知識庫資料更新與維護](#知識庫資料更新與維護)
- [測試與驗證](#測試與驗證)
- [延伸文件索引](#延伸文件索引)

---

## 核心特色與技術亮點

1. **單一真理來源中央推理引擎（SSOT）**：
   透過 `rag_core.py` 統一封裝檢索、意圖轉譯、防幻覺約束與原廠出處引用，確保 Web Portal、MCP Server 與 CLI 三端輸出品質完全一致。
2. **自主研究代理（Autonomous Research Agent）**：
   `research_agent.py` 支援多輪工具呼叫（Tool Calling）與 PDF 原文精準翻閱，針對複雜故障排查、多跳錯誤碼與跨版本相容性問題自動補齊官方佐證。
3. **跨架構歧義偵測與智慧上下文隔離**：
   - `universal_ambiguity_detector.py` 動態辨識跨架構衝突（例如 Classic HyperSwap vs. Policy-based HA Replication、不同機型硬體邊界），於必要時主動釐清需求。
   - 多輪對話採智慧上下文隔離策略，追問時保留脈絡，切換主題時自動隔離舊有重型檢索上下文，防止跨主題漂移。
4. **官方手冊真理審計與防幻覺防線**：
   `grounding_auditor.py` 在回覆輸出前執行多道校驗：
   - 提取回答中所有 CLI 指令，比對 **497 筆官方指令白名單**，自動攔截並糾正大模型幻想指令。
   - 核對所有 `CMMVC` / 事件錯誤代碼是否符合官方字典。
   - 執行反向語意向量比對（Reverse Semantic Grounding），確保論述有手冊依據。
5. **多模態離線資料管線**：
   - 支援官方 Redbooks PDF 解析（PyMuPDF）與動態 SPA 技術網頁遞迴爬取（Playwright + BeautifulSoup + Markdownify）。
   - 透過本地 Ollama `llama3.2-vision`（`vision_processor.py`、`process_images_ollama.py`）將硬體接線圖、SAN 拓撲圖與 RAID 架構圖轉為結構化繁體中文圖表摘要，全程純本地離線運作。
   - `embedding_adapter.py` 具備 Ollama 與本地輕量 ONNX 雙軌回退機制，在無外部推論服務時仍可產生相容的 768 維向量。
6. **企業級認證、權限與全量稽核**：
   - `auth.py` 提供審核制註冊（新帳號預設 `pending`，須管理員核准）、PBKDF2-HMAC-SHA256 加鹽密碼雜湊、JWT（結合 SQLite 即時 `token_version` 撤銷）與登入暴力破解鎖定（連續 5 次失敗鎖定 15 分鐘）。
   - `audit_logger.py` 以 SQLite (`storage_audit.db`) 完整留存對話歷史、引用來源 JSON、Token 用量、估算費用與耗時。
   - `key_manager.py` 支援 BYOK（Bring Your Own Key），管理員可透過 Web 介面動態切換並更新 Gemini / OpenAI API Key。

---

## 系統架構

```mermaid
flowchart TD
    subgraph Ingestion["資料擷取與多模態前處理"]
        PDF["IBM Redbooks / PDF 手冊<br/>raw_data/pdfs/"] --> Parser["parser.py<br/>PyMuPDF + Playwright"]
        Web["官方線上技術文件<br/>raw_data/web_urls.txt"] --> Parser
        Parser --> Vision["vision_processor.py / process_images_ollama.py<br/>Ollama llama3.2-vision 圖表摘要"]
        Parser --> Ingest["ingest.py<br/>增量切片 Chunk=800 / Overlap=150"]
        Vision --> Ingest
        Ingest --> Embed["embedding_adapter.py<br/>Ollama nomic-embed-text / ONNX 768d"]
        Embed --> VDB[("ChromaDB 向量庫<br/>~/.ibm_flashsystem_kb/vector_db")]
    end

    subgraph Core["中央 RAG 與防幻覺推理核心 (SSOT)"]
        RAG["rag_core.py<br/>中央檢索與協調引擎"]
        Ambiguity["universal_ambiguity_detector.py<br/>跨架構歧義偵測"]
        Agent["research_agent.py<br/>多輪工具呼叫與 PDF 原文查證"]
        Prompt["prompts.py<br/>4 階意圖自適應專家提示詞"]
        Audit["grounding_auditor.py<br/>CLI 白名單 + CMMVC 核對 + 反向校驗"]

        RAG <--> Ambiguity
        RAG <--> VDB
        RAG <--> Agent
        RAG --> Prompt
        Prompt --> LLM["LLM 引擎<br/>Gemini / OpenAI / Ollama"]
        LLM --> Audit
    end

    subgraph Interfaces["多端存取介面與安全稽核"]
        WebUI["web_app.py + static/index.html<br/>FastAPI Web Portal / Cloudflare Tunnel"]
        MCP["mcp_server.py<br/>FastMCP 工具伺服器"]
        CLI["cli.py / app_launcher.py<br/>命令列與獨立可攜啟動器"]
        Auth["auth.py + key_manager.py<br/>審核制 JWT 認證與 BYOK"]
        Log[("audit_logger.py<br/>storage_audit.db 全量審計")]

        WebUI <--> Auth
        WebUI <--> RAG
        WebUI --> Log
        MCP <--> RAG
        CLI <--> RAG
    end
```

---

## 專案目錄與核心模組導覽

### 核心推理與防幻覺模組

| 檔案 | 職責說明 |
| :--- | :--- |
| `rag_core.py` | 中央 RAG 引擎（Single Source of Truth），整合雙軌檢索、多輪對話與模型呼叫。 |
| `research_agent.py` | 自主研究代理，支援 Gemini Tool Calling 與 PDF 原始頁碼直接翻閱查證。 |
| `grounding_auditor.py` | 官方手冊真理審計引擎（497 筆官方 CLI 白名單、CMMVC 錯誤碼核對、反向語意檢索）。 |
| `universal_ambiguity_detector.py` | 通用架構矛盾與需求歧義動態評估器。 |
| `prompts.py` | 4 階意圖自適應中央提示詞系統，強制繁體中文專業輸出與原廠引述格式。 |

### 資料擷取與向量儲存模組

| 檔案 | 職責說明 |
| :--- | :--- |
| `vector_store.py` | ChromaDB 向量儲存封裝，提供精準代碼檢索、混合查詢與來源管理。 |
| `embedding_adapter.py` | 通用 Embedding 轉接器，支援 Ollama `nomic-embed-text` 與離線 ONNX 768 維回退。 |
| `ingest.py` | 知識庫增量掃描與多程序向量化入庫管線，搭配 `manifest.json` 追蹤已處理檔案。 |
| `parser.py` | PDF 文字/圖片提取器與 Playwright 動態網頁遞迴爬蟲。 |
| `vision_processor.py` / `process_images_ollama.py` | 純本地 Ollama (`llama3.2-vision`) 技術架構圖表摘要生成與斷點續傳工具。 |

### 介面、認證、審計與設定模組

| 檔案 | 職責說明 |
| :--- | :--- |
| `config.py` | 全域路徑解析（含 PyInstaller 打包偵測）、`.env` 自動載入、模型與切片參數設定。 |
| `web_app.py` | FastAPI Web Portal 伺服器，內建併發佇列、語意快取、速率限制、SSE 串流與按需章節生成。 |
| `static/index.html` | 響應式 Web 前端介面（支援行動裝置、桌面端與 Cloudflare Tunnel 發布）。 |
| `auth.py` | 審核制使用者認證、JWT 授權、防暴力破解鎖定與管理員帳號管理邏輯。 |
| `audit_logger.py` | SQLite (`storage_audit.db`) 全量問答審計日誌與多會話（Session）管理引擎。 |
| `key_manager.py` | Gemini / OpenAI API Key 遮罩、驗證與本地持久化管理（BYOK）。 |
| `mcp_server.py` | FastMCP 伺服器，提供 Antigravity / Claude Desktop 透過 `@mention` 調用。 |
| `cli.py` | 命令列檢索、增量更新與統計工具。 |
| `app_launcher.py` | 可攜式打包版（PyInstaller）主入口，啟動服務並自動開啟瀏覽器。 |

### 輔助目錄說明

| 目錄 | 內容說明 |
| :--- | :--- |
| `raw_data/` | 原始 PDF 手冊（`pdfs/`）、爬取目標清單（`web_urls.txt`）與去重紀錄。 |
| `scripts/` | 維運與建置腳本（如 `start_portal_daemon.py`、`stop_portal_daemon.py`、`build_executable.py`、`enrich_vector_db.py`）。 |
| `tests/` | 完整 `pytest` 單元、整合、安全認證、防幻覺與跨架構消歧回歸測試套件。 |
| `docs/` | 架構設計紀錄（`adr/`）、架構對比分析、驗證報告與演進計畫。 |
| `.agents/` | 專案專屬 AI Agent 規則、技能（如 `rag-grounding-verification`）與審查設定。 |
| `universal-rag-template/` | 由本專案抽離、泛化而成的通用型領域 RAG 範本子專案。 |

---

## 環境需求與快速開始

### 1. 環境需求

- **Python**：3.10 以上版本
- **Ollama**（本地 Embedding 與多模態圖表解析）：
  ```bash
  ollama pull nomic-embed-text
  ollama pull llama3.2-vision
  # 選用：純本地備用推理模型
  ollama pull llama3.2:latest
  ```
- **雲端 LLM API Key**（建議配置 Gemini 或 OpenAI 以啟用完整 Agentic 推理能力）

### 2. 安裝相依套件

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 若需爬取動態 JS/SPA 官方技術網頁，請安裝 Playwright 瀏覽器核心
playwright install chromium
```

### 3. 環境變數設定 (`.env`)

`config.py` 會自動載入專案根目錄 `.env` 或 `~/.ibm_flashsystem_kb/.env`。建議配置如下：

```env
# 推論模型提供者：gemini / openai / ollama
LLM_PROVIDER=gemini

# Google Gemini 設定
GEMINI_API_KEY=your_gemini_api_key
GEMINI_MODEL=gemini-2.5-flash

# OpenAI 設定（選用）
OPENAI_API_KEY=your_openai_api_key
OPENAI_MODEL=gpt-4o-mini
OPENAI_BASE_URL=https://api.openai.com/v1

# Ollama 與伺服器設定
OLLAMA_HOST=http://localhost:11434
SERVER_HOST=0.0.0.0
PORTAL_PORT=8888

# 自訂向量庫路徑（選用，預設優先讀取 ~/.ibm_flashsystem_kb/vector_db）
# VECTOR_DB_PATH=/path/to/vector_db
```

---

## 啟動方式與使用介面

### 方式一：啟動 Web Portal（開發 / 本機單機）

```bash
# 透過獨立啟動器啟動（自動開啟瀏覽器，預設 127.0.0.1:8888）
python app_launcher.py --host 127.0.0.1 --port 8888

# 或直接使用 uvicorn 啟動 FastAPI 服務
uvicorn web_app:app --host 0.0.0.0 --port 8888
```

### 方式二：背景常駐與 Cloudflare Tunnel 發布

```bash
# 啟動背景服務與隧道
python scripts/start_portal_daemon.py

# 停止背景服務
python scripts/stop_portal_daemon.py
```

### 方式三：使用 CLI 本地查詢與管理

```bash
# 執行專家問答檢索
python cli.py query "CMMVC1035E 該如何排查與處理？" --top_k 10

# 檢視知識庫統計資訊
python cli.py stats
```

### 方式四：打包為可攜式獨立執行檔

```bash
python scripts/build_executable.py
```

---

## Web Portal API 總覽

`web_app.py` 提供 RESTful 與 SSE 串流介面，所有受保護端點皆需透過 JWT Token 驗證：

| 類別 | 方法與路徑 | 功能說明 |
| :--- | :--- | :--- |
| **核心問答** | `POST /api/query` | 標準 RAG 專家問答（支援多輪對話與會話記憶）。 |
| **核心問答** | `POST /api/query/stream` | SSE 即時串流問答，回傳推理階段狀態與逐段回答。 |
| **核心問答** | `POST /api/query/section` | 依據上下文快取按需展開特定技術章節。 |
| **會話管理** | `GET /api/sessions` / `GET /api/sessions/{session_id}/messages` | 查詢使用者歷史對話清單與完整訊息內容。 |
| **會話管理** | `POST /api/sessions/{session_id}/clear` / `DELETE /api/sessions/{session_id}` | 清除或刪除指定會話。 |
| **使用者認證** | `POST /api/auth/register` / `POST /api/auth/login` | 提交帳號註冊申請（審核制）與 JWT 登入。 |
| **使用者認證** | `GET /api/auth/me` / `POST /api/auth/change-password` | 取得當前登入身分與變更密碼（舊 Token 立即失效）。 |
| **管理員控制** | `GET /api/admin/users` / `POST /api/admin/users/{user_id}/approve` | 檢視帳號清單、核准或駁回註冊申請、停權與重設密碼。 |
| **管理員控制** | `GET /api/admin/audit-logs` | 調閱全系統 SQLite 問答審計紀錄。 |
| **金鑰與系統** | `GET/POST /api/settings/keys` | 管理員檢視遮罩狀態並動態更新 Gemini / OpenAI API Key。 |
| **系統監控** | `GET /api/health` / `GET /api/stats` / `POST /api/cache/clear` | 健康檢查、知識庫統計與清除語意快取。 |

---

## MCP Server 整合

本專案內建標準 **Model Context Protocol (MCP)** 伺服器（`mcp_server.py`，服務名稱 `IBM-FlashSystem-Expert-KB`），可直接掛載至 Antigravity、Claude Desktop 等 AI Agent 客戶端。設定範本請參考 `mcp_config.json`。

提供工具列表：
- `ask_flashsystem_expert(query, top_k=25)`：呼叫中央 RAG 推理引擎，取得與 Web Portal 完全一致之專家解答與原廠出處。
- `search_flashsystem_kb(query, top_k=5)`：直接檢索向量庫中的紅皮書內文、線上官方文件與技術圖表摘要。
- `trigger_kb_ingestion()`：觸發 `raw_data/pdfs/` 與 `web_urls.txt` 的增量掃描與向量化更新。
- `get_kb_stats()`：回傳目前向量庫路徑、已入庫 PDF/URL 數量與使用模型資訊。

---

## 知識庫資料更新與維護

1. **新增官方 PDF 手冊**：將 IBM Redbooks 或硬體安裝手冊放入 `raw_data/pdfs/`。
2. **新增官方技術網頁**：將目標網址逐行加入 `raw_data/web_urls.txt`。
3. **執行增量入庫**：
   ```bash
   # 一般增量更新（自動跳過 manifest.json 中已處理項目）
   python cli.py ingest

   # 強制重抓網頁並自訂遞迴深度與頁數上限
   python cli.py ingest --force-url --depth 3 --max-pages 100
   ```
4. **離線解析 PDF 技術架構圖表**：
   ```bash
   python process_images_ollama.py
   ```

---

## 測試與驗證

本專案於 `tests/` 目錄下維護完整的自動化測試套件，涵蓋雙端一致性、審核制安全認證、CLI 指令防幻覺、跨架構消歧、多輪抗漂移與精準錯誤碼檢索：

```bash
# 執行全部測試
pytest tests/

# 執行關鍵模組回歸測試範例
pytest tests/test_auto_provisioning_auth.py
pytest tests/test_autonomous_research_agent_and_cli_verifier.py
pytest tests/test_universal_cognitive_reasoning.py
pytest tests/test_multi_turn_anti_drift.py
```

---

## 延伸文件索引

- **部署操作手冊**：[docs/DEPLOYMENT_GUIDE.md](docs/DEPLOYMENT_GUIDE.md)（涵蓋環境檢查、一鍵部署嚮導、Cloudflare 常駐守護、可攜版打包與備份排錯）
- **管理員操作指南**：[docs/ADMIN_GUIDE.md](docs/ADMIN_GUIDE.md)（涵蓋審核制帳號生命週期、JWT 撤銷、BYOK API Key 管理、安全與對話審計稽核）
- **領域術語與架構詞彙表**：[CONTEXT.md](CONTEXT.md)
- **AI Agent 協作與 Issue 追蹤規範**：[AGENTS.md](AGENTS.md)
- **RAG 架構對比與演進分析**：[docs/ARCHITECTURE_COMPARISON.md](docs/ARCHITECTURE_COMPARISON.md)
- **專案缺陷與修復歷程日誌**：[PROJECT_DEFECTS_AND_REMEDIATION_LOG.md](PROJECT_DEFECTS_AND_REMEDIATION_LOG.md)
- **架構決策紀錄 (ADR)**：`docs/adr/`
