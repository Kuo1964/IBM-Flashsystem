---
name: ibm-expert-factory
description: 總指揮技能：只需提供一個 IBM 產品名稱，即自動建立產品設定檔 product_profile.yaml，並依序串聯深度全量建庫、SSOT 推理與多輪研究代理、共用多產品 Web Portal 掛載、自動更新排程與跨端驗收發布，端到端產出全新 IBM 產品專家系統。
---

# IBM 產品專家系統製造工廠（總指揮 Orchestrator）

本技能為端到端入口，負責接收「IBM 產品名稱」，初始化共用契約 `product_profile.yaml` 與狀態檔 `FACTORY_STATE.json`，並依序編排 5 個專職子技能完成全新專家系統建置。

## 前置條件與共用契約

- 執行前確認目標專案目錄（預設為新建目錄 `./<product_id>_kb`）。
- 所有子技能共用專案根目錄的 `product_profile.yaml`（範本見 [templates/product_profile.template.yaml](templates/product_profile.template.yaml)）與泛化設定模組 [templates/config.py.tmpl](templates/config.py.tmpl)。
- 禁止在任何生成的程式碼中硬編碼特定產品名稱、個人家目錄路徑或 API Key。

## 執行階段（依序執行，每階段通過 Gate 才前進）

### Stage 0：產品初始化與契約建立
1. 向使用者確認（若未提供）：
   - IBM 產品全名、所有子系列與常見別名（含舊稱與硬體機型代號）
   - 目標專案資料夾路徑與最低納管版本（例如近 5 年現行支援版本）
   - **Web Portal 部署模式**：
     - `spoke`（推薦，掛載至既有共用多產品 Web Portal Hub，共用 SSO 帳號、管理後台與網址，僅分配獨立本機微服務 Port）
     - `hub`（建置新的多產品共用 Web Portal 主入口）
     - `standalone`（獨立單產品 Portal）
   - 是否啟用選配項目：PDF 圖表本地 Vision 解析、多輪自主研究代理（預設啟用）、Cloudflare Tunnel 對外發布
2. 建立專案目錄結構：`raw_data/pdfs/`、`raw_data/web_cache/`、`config/`、`scripts/`、`static/`、`tests/`、`logs/`。
3. 依據 [templates/product_profile.template.yaml](templates/product_profile.template.yaml) 產生 `product_profile.yaml`，並依據 [templates/config.py.tmpl](templates/config.py.tmpl) 產生 `config.py`。
4. 建立 `FACTORY_STATE.json` 記錄各階段狀態（`pending` / `in_progress` / `done`），支援斷點續傳。
- **完成條件（Gate 0）**：`product_profile.yaml` 可被 YAML 解析、`config.py` 通過 `python3 -m py_compile config.py`。

### Stage 1：深度公開資源探索、跨版去重與多層向量建庫
- 呼叫並完整執行技能 **`ibm-kb-builder`**。
- **完成條件（Gate 1）**：`product_profile.yaml` 已填入實測 HTTP 200 且**由新到舊排序**的完整官方 `ibm_docs_toc_paths`（含展開摺疊卡片與硬體 MTM）；已完成 TOC API + Playwright 並發爬蟲、頁內官方 PDF 下載、IBM Search JSON API Support 探索，以及每 100 筆原子斷點批次寫入與跨版本去重。

### Stage 2：SSOT 中央推理引擎、多輪研究代理與領域防幻覺
- 呼叫並完整執行技能 **`ibm-ssot-rag-engine`**。
- **完成條件（Gate 2）**：已從手冊萃取出 `CONTEXT.md`、`config/cli_allowlist.json`、`config/ambiguity_rules.yaml`；CLI 與 MCP Server 皆透過同一 `rag_core.py`（整合 `research_agent.py` 與 `grounding_auditor.py`）成功回應測試查詢且附帶原廠出處標籤。

### Stage 3：共用多產品 Web Portal、審核制註冊與管理後台
- 呼叫並完整執行技能 **`ibm-portal-auth-admin`**。
- **完成條件（Gate 3）**：FastAPI 服務啟動健康檢查 `/api/health` 回傳 200；若為 `spoke`/`hub` 模式，新產品已註冊於 `portal_registry.yaml` 並可於共用入口 `/api/products` 切換查詢，且共用 SSO 審核帳號與按產品隔離的歷史會話。

### Stage 4：知識庫自動化更新與維運排程
- 呼叫並完整執行技能 **`ibm-kb-auto-sync`**。
- **完成條件（Gate 4）**：每週動態同步腳本（呼叫 `scripts/support_crawler.py`）與季度主庫更新腳本皆可乾跑成功；已依目標作業系統產出對應 `launchd`（macOS）或 `cron`/`systemd`（Linux）排程設定。

### Stage 5：跨端一致性驗收、發布與跨 Agent 掛載
- 呼叫並完整執行技能 **`ibm-expert-verify-deploy`**。
- **完成條件（Gate 5）**：自動化回歸測試（三端一致性、防幻覺、每 100 筆斷點續傳、認證安全與多產品 Portal 路由）全數通過；已產出跨 Agent MCP 設定檔（Antigravity / Claude Code / IBM Bob / Cursor）與專案 `README.md`。

## 斷點續傳與例外處理

- 任何階段若因網路限制或缺少 API Key 暫停，先更新 `FACTORY_STATE.json` 並明確回報卡點與所需輸入；恢復後直接從未完成的 Stage 繼續，不重複覆蓋已完成之向量庫與爬蟲斷點。
- 所有階段完成後，將 `FACTORY_STATE.json` 標記為 `completed`，並提供使用者一份操作摘要（含啟動／掛載 Web Portal、查詢 CLI、核准帳號與啟動自動排程指令）。
