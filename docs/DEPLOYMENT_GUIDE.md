# IBM FlashSystem 專家系統 — 部署操作手冊

本手冊說明如何於本機、公司內網、Cloudflare 公網隧道或可攜式獨立環境部署與維運 **IBM FlashSystem 企業級 AI 技術專家知識庫 (`Knowledge_DB`)**。

---

## 1. 部署前檢查清單 (Pre-flight Checklist)

### 1.1 系統與軟體需求
- **作業系統**：macOS（主要驗證環境）或 Linux
- **Python**：3.10 以上版本
- **本地模型服務**：Ollama（預設監聽 `http://localhost:11434`）
- **公網穿透（選用）**：`cloudflared`（macOS 可透過 `brew install cloudflared` 安裝）

### 1.2 安裝 Python 虛擬環境與依賴
```bash
cd /Users/johnkuo/IBM_Flashsystem/Knowledge_DB
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 若需爬取動態 JS/SPA 原廠網頁，安裝 Chromium
playwright install chromium
```

### 1.3 準備 Ollama 本地模型
```bash
# 確認 Ollama 服務已啟動
curl -s http://localhost:11434/api/tags

# 下載必要模型
ollama pull nomic-embed-text     # 768 維文字向量化模型
ollama pull llama3.2-vision      # 離線技術架構圖表摘要模型
ollama pull llama3.2:latest      # 選用：純本地備用推理模型
```

### 1.4 設定環境變數 (`.env`)
`config.py` 啟動時會自動載入專案根目錄 `.env` 或 `~/.ibm_flashsystem_kb/.env`：

```env
# 推論引擎：gemini / openai / ollama
LLM_PROVIDER=gemini

# Google Gemini（預設主力）
GEMINI_API_KEY=your_gemini_api_key
GEMINI_MODEL=gemini-2.5-flash

# OpenAI（選用）
OPENAI_API_KEY=your_openai_api_key
OPENAI_MODEL=gpt-4o-mini
OPENAI_BASE_URL=https://api.openai.com/v1

# 服務綁定與端口
SERVER_HOST=0.0.0.0
PORTAL_PORT=8888
OLLAMA_HOST=http://localhost:11434

# 安全密鑰（建議於正式環境顯式指定；未指定時 auth.py 會自動產生權限 0600 的 .jwt_secret）
# JWT_SECRET=your_random_64_hex_secret

# Cloudflare 固定 Named Tunnel Token（選用；未設定則使用免費 Quick Tunnel）
# CLOUDFLARE_TUNNEL_TOKEN=your_cloudflare_tunnel_token

# 向量庫路徑覆寫（選用）
# VECTOR_DB_PATH=/Users/johnkuo/.ibm_flashsystem_kb/vector_db
```

### 1.5 向量資料庫路徑定位規則
`config.py` 依下列優先權自動定位 ChromaDB (`chroma.sqlite3`)：
1. 環境變數 `VECTOR_DB_PATH`
2. `~/.ibm_flashsystem_kb/vector_db`（預設生產向量庫）
3. 專案／執行檔同目錄下的 `vector_db/`

---

## 2. 部署模式

### 模式 A：互動式一鍵部署嚮導（建議首次部署）
專案根目錄提供 `wizard_cloud_setup.sh`，引導完成 4 個部署階段：

```bash
chmod +x wizard_cloud_setup.sh
./wizard_cloud_setup.sh
```

**執行流程**：
1. **階段 1/4**：檢查本地 Ollama API (`http://localhost:11434/api/tags`) 是否運行。
2. **階段 2/4**：設定 `PORTAL_PORT`（預設 `8888`）。
3. **階段 3/4**：選擇對外存取模式：
   - `1`：Cloudflare Quick Tunnel（自動檢查並嘗試透過 Homebrew 安裝 `cloudflared`）。
   - `2`：Cloudflare Dashboard 自訂專屬安全域名（Named Tunnel，目標指向 `http://localhost:8888`）。
   - `3`：僅本機與公司內網存取（Local & LAN Only）。
4. **階段 4/4**：呼叫 `.venv/bin/python scripts/start_portal_daemon.py` 啟動背景守護進程。

---

### 模式 B：背景常駐守護進程 + Cloudflare Tunnel（日常營運）

#### 啟動服務
```bash
.venv/bin/python scripts/start_portal_daemon.py
```

**腳本執行行為說明**：
- 自動釋放舊有的 Port `8888` 進程與殘留 `cloudflared` 進程。
- 強制綁定生產向量庫 `~/.ibm_flashsystem_kb/vector_db`（`USE_PRODUCTION_VECTOR_DB=true`）。
- 以 `start_new_session=True`（OS Session Leader）背景啟動 `web_app.py` 與 `cloudflared`，關閉終端視窗後服務仍持續運行。
- **固定隧道 vs. 快速隧道**：
  - 若有設定環境變數 `CLOUDFLARE_TUNNEL_TOKEN`，執行 `cloudflared tunnel run --token <TOKEN>`。
  - 若未設定 Token，預設採用 `--protocol http2` 啟動 Quick Tunnel（避免 macOS Wi-Fi 睡眠喚醒時 UDP/QUIC 斷線），並自動擷取最新 `https://*.trycloudflare.com` 網址寫入 `docs/ACTIVE_URL.txt`。

#### 檢視目前有效公網網址
```bash
cat docs/ACTIVE_URL.txt
```

#### 檢視即時執行日誌
```bash
# Web Portal 服務日誌
tail -f /tmp/web_app_daemon.log

# Cloudflare Tunnel 連線日誌
tail -f /tmp/cloudflared_daemon.log
```

#### 停止服務
```bash
.venv/bin/python scripts/stop_portal_daemon.py
```

---

### 模式 C：單機 / 開發模式前景啟動

```bash
# 方式 1：獨立啟動器（自動開啟預設瀏覽器）
.venv/bin/python app_launcher.py --host 127.0.0.1 --port 8888

# 若不需自動開啟瀏覽器
.venv/bin/python app_launcher.py --host 0.0.0.0 --port 8888 --no-browser

# 方式 2：直接使用 uvicorn
.venv/bin/uvicorn web_app:app --host 0.0.0.0 --port 8888
```

---

### 模式 D：打包為可攜式獨立執行檔（Portable Edition）

適用於分發給無需配置 Python 環境的工程師本機離線使用（macOS）：

```bash
# 1. 安裝 PyInstaller
.venv/bin/python -m pip install pyinstaller

# 2. 依據 flashsystem_kb.spec 自動編譯並組裝發布包
.venv/bin/python scripts/build_executable.py
```

**產出路徑**：`dist/IBM_FlashSystem_KB_Portable/`
- 包含主執行檔 `flashsystem-kb`、前端靜態檔 `static/`、一鍵啟動腳本 `run.sh` 與 `使用說明.md`。
- 將最新版的 `vector_db/` 資料夾放入該發布包同層目錄即可直接離線使用。

---

## 3. 部署後健康驗證

部署完成後，請依序驗證：

```bash
# 1. 檢查 API 健康狀態
curl -s http://localhost:8888/api/health

# 2. 檢查知識庫統計資訊
curl -s http://localhost:8888/api/stats

# 3. 檢查進程是否正常存活
lsof -i :8888
pgrep -fl cloudflared
```

---

## 4. 資料備份與遷移建議

正式環境請定期備份以下核心檔案與目錄：

| 資產路徑 | 說明 | 備份優先級 |
| :--- | :--- | :--- |
| `~/.ibm_flashsystem_kb/vector_db/` | ChromaDB 生產向量資料庫（含所有 PDF、網頁與圖表向量） | 高 |
| `storage_audit.db` | SQLite 資料庫（使用者帳號、JWT 版本、會話歷史與全量審計日誌） | 極高 |
| `.jwt_secret` | 本機 JWT 簽章密鑰（若遺失重產，所有既有使用者須重新登入） | 高 |
| `manifest.json` | 增量入庫追蹤清單（紀錄已解析之 PDF 與 URL 雜湊） | 中 |
| `.env` | API Key 與模型設定檔（請妥善加密保存，勿提交至公開版本庫） | 高 |

---

## 5. 常見部署異常排除

| 症狀 | 可能原因 | 處置方式 |
| :--- | :--- | :--- |
| 啟動時顯示 `Address already in use` | Port `8888` 被前次殘留進程佔用 | 執行 `.venv/bin/python scripts/stop_portal_daemon.py` 後重新啟動。 |
| `docs/ACTIVE_URL.txt` 未更新或連不上 | Quick Tunnel 仍在初始化或網路斷線 | 檢查 `tail -n 50 /tmp/cloudflared_daemon.log`，確認 `cloudflared` 是否成功連線；必要時重新執行 `start_portal_daemon.py`。 |
| 檢索結果為空或數量異常 | 掛載到空的 `vector_db` 目錄 | 檢查啟動日誌的 `📦 [Web Portal] 已綁定向量庫路徑`，確認 `VECTOR_DB_PATH` 指向含 `chroma.sqlite3` 的生產向量庫。 |
| Embedding 連線逾時 | Ollama 服務未啟動或未下載 `nomic-embed-text` | 啟動 Ollama 並執行 `ollama pull nomic-embed-text`（系統亦可透過 `embedding_adapter.py` 自動降級至 ONNX 離線模式）。 |
