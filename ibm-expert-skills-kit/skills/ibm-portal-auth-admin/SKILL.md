---
name: ibm-portal-auth-admin
description: 企業級共用多產品 Web Portal、審核制註冊與管理後台技能：支援 Hub/Spoke 多產品統一入口（透過 portal_registry.yaml 動態掛載新產品、共用同一網址與 SSO 審核帳號、依產品嚴格隔離會話與審計日誌），以及 BYOK API Key 動態管理與 SSE 串流問答。
---

# 企業級多產品共用 Web Portal、審核制註冊與管理 (`ibm-portal-auth-admin`)

本技能負責為 IBM 產品專家系統建置安全可控的企業級 Web 介面，並支援**多產品共用同一個 Web Portal 入口（Hub / Spoke 架構）**：每當建置新的 IBM 產品系列時，只需將其註冊至共用的 `portal_registry.yaml`，即可無縫出現在同一入口前端切換卡片，**共用同一個網址、同一套審核制 SSO 帳號、同一個管理後台與 BYOK 金鑰**，且各產品知識庫與歷史會話嚴格隔離。

## 部署模式（於 `product_profile.yaml` 的 `portal.mode` 設定）

1. **`hub`（多產品共用主入口）**：
   - 負責統一的審核制帳號註冊、JWT 核發與撤銷、管理後台、BYOK 金鑰管理與首頁產品切換介面。
   - 讀取共用 `portal_registry.yaml`（範本見 [templates/portal_registry.template.yaml](templates/portal_registry.template.yaml)），將本地產品交由本機 `rag_core.ask_expert()` 處理，將其他已註冊產品透過 [templates/proxy_client.py.tmpl](templates/proxy_client.py.tmpl) 零緩衝轉發至各產品的本機微服務。
2. **`spoke`（掛載至既有共用 Hub 入口）**：
   - 分配獨立本機微服務埠號（例如 `8889`、`8890`...），透過 `PORTAL_HUB_URL` 共用主入口的 SSO JWT 驗證（對既有產品資料庫零修改）。
   - 啟動或建置完成時，自動將本產品卡片與 `upstream_url` 登記至共用的 `portal_registry.yaml`（或呼叫 `POST /api/admin/products/register`），使用者重新整理共用入口首頁即可直接選用新產品。
3. **`standalone`（單產品獨立入口）**：
   - 單一產品自帶認證與前端介面，適合單機獨立測試。

## 安全與治理規格（必選實作）

詳細 API 合約與狀態機見 [references/portal_api_contract.md](references/portal_api_contract.md)。

1. **審核制註冊 (`auth.py`)**：
   - 新使用者透過 `/api/auth/register` 註冊後預設為 `pending`，管理員核准為 `approved` 方可登入。
   - 密碼採 `PBKDF2-HMAC-SHA256` 隨機加鹽雜湊；JWT 綁定 `token_version`，變更密碼或停權時舊 Token 立即失效。
   - 連續登入失敗 5 次鎖定帳號 15 分鐘。
2. **多產品隔離審計與會話管理 (`audit_logger.py`)**：
   - SQLite（`AUDIT_DB_PATH`）每筆紀錄皆包含 `product_id` 欄位，完整記錄提問、回答、引用來源 JSON、審計結果與耗時，並依 `product_id` 嚴格隔離各產品歷史會話。
3. **BYOK 金鑰管理 (`key_manager.py`)**：
   - 允許管理員透過 Web 介面檢視遮罩後的 Gemini / OpenAI API Key 狀態，並在執行期安全更新 `.env` 與環境變數（解決本機輕量 LLM 漏附標籤需求）。

## 執行步驟

1. 依序從範本建立並客製化：
   - [templates/auth.py.tmpl](templates/auth.py.tmpl) → `auth.py`
   - [templates/audit_logger.py.tmpl](templates/audit_logger.py.tmpl) → `audit_logger.py`
   - [templates/key_manager.py.tmpl](templates/key_manager.py.tmpl) → `key_manager.py`
   - [templates/proxy_client.py.tmpl](templates/proxy_client.py.tmpl) → `proxy_client.py`
   - [templates/portal_registry.template.yaml](templates/portal_registry.template.yaml) → 同步至共用 `PORTAL_REGISTRY_PATH`（若已存在則追加本產品條目，不覆蓋既有產品）
   - [templates/web_app.py.tmpl](templates/web_app.py.tmpl) → `web_app.py`
2. 建立響應式前端 `static/index.html`（動態呼叫 `GET /api/products` 渲染所有已註冊產品卡片與快捷提問，並依選擇的 `product` 切換對話與統計）。
3. 初始化首個管理員帳號（僅 `hub` / `standalone` 模式需要；透過環境變數 `INITIAL_ADMIN_EMAIL` / `INITIAL_ADMIN_PASSWORD` 建立，嚴禁寫死預設密碼）。

## 驗收（完成條件）

- `uvicorn web_app:app --port <PORT>` 正常啟動且 `GET /api/health` 與 `GET /api/products` 回傳 200。
- `spoke` 模式可透過 `hub_url` 驗證共用 SSO JWT，並於 Hub 首頁無縫切換查詢新產品。
- 未核准之 `pending` 帳號無法登入；連續 5 次錯誤密碼觸發鎖定；停權或改密碼後舊 JWT 立即失效（401）。
- `expert_audit.db` 正確依 `product_id` 寫入並隔離問答紀錄。
