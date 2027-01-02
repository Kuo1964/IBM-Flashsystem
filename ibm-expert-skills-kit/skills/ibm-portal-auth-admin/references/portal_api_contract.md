# 企業級多產品共用 Web Portal API 與權限狀態機合約

## 1. 帳號狀態機

- `pending`（剛註冊，等待管理員審核，禁止登入）
- `approved`（管理員核准，可正常登入並提問）
- `rejected`（管理員駁回，禁止登入）
- `suspended`（停權，立即遞增 `token_version` 使既有 JWT 失效）

## 2. 多產品路由與共用認證原則

- **單一入口（Hub）**維護 `portal_registry.yaml`，定義每個已掛載產品的 `id`、`name`、`upstream_url`、`quick_prompts` 等中繼資料。
- **新產品（Spoke）**啟動後不建立獨立帳號表，而是透過 `proxy_client.verify_hub_token()` 向 Hub 的 `/api/auth/me` 驗證 Bearer JWT（內建 30 秒 TTL 快取），確保同一組帳號通行所有 IBM 產品專家系統。
- 所有問答（`/api/query`、`/api/query/stream`）、會話與審計查詢均接受 `product` 參數，並於資料庫層級依 `product_id` 嚴格隔離。

## 3. REST / SSE 端點清單

| 類別 | 方法與路徑 | 權限 | 說明 |
| :--- | :--- | :--- | :--- |
| **系統** | `GET /api/health` | 公開 | 回傳當前產品 ID、名稱、部署模式 (`hub`/`spoke`/`standalone`) 與健康狀態 |
| **產品目錄** | `GET /api/products` | 公開 | 動態讀取 `portal_registry.yaml` 回傳所有已掛載產品卡片、快捷提問與線上狀態 |
| **認證** | `POST /api/auth/register` | 公開 | 提交註冊申請（帳號初始狀態必為 `pending`） |
| **認證** | `POST /api/auth/login` | 公開 | 驗證帳密、檢查鎖定與核准狀態、核發 JWT |
| **認證** | `GET /api/auth/me` | 已登入 | 取得當前登入使用者角色與狀態（亦供 Spoke 產品做 SSO 代理驗證） |
| **認證** | `POST /api/auth/change-password` | 已登入 | 變更密碼並遞增 `token_version` |
| **問答** | `POST /api/query` | 已登入 | 依 `product` 參數路由至本地 `rag_core` 或上游微服務並寫入產品隔離審計日誌 |
| **問答** | `POST /api/query/stream` | 已登入 | SSE 串流推送推理進度與最終回答（支援零緩衝透傳上游產品串流） |
| **管理** | `GET /api/admin/users` | 管理員 | 列出所有使用者與審核狀態 |
| **管理** | `POST /api/admin/users/{user_id}/approve` | 管理員 | 核准註冊申請 |
| **管理** | `POST /api/admin/users/{user_id}/suspend` | 管理員 | 停權並撤銷舊 Token |
| **管理** | `POST /api/admin/products/register` | 管理員 | 動態註冊或更新一個新產品至共用 `portal_registry.yaml` |
| **管理** | `GET /api/admin/audit-logs` | 管理員 | 調閱 SQLite 全量問答審計日誌（支援 `?product_id=` 篩選） |
| **金鑰** | `GET /api/settings/keys` | 管理員 | 檢視遮罩後的 API Key 狀態 |
| **金鑰** | `POST /api/settings/keys` | 管理員 | 動態更新 Gemini / OpenAI API Key（BYOK） |
