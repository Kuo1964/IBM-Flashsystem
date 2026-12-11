# 管理員帳號管理與 BYOK 金鑰設定

最高管理員 `john` 可管理所有使用者的啟用／停權狀態、重設密碼、檢視管理員審計日誌，並透過 BYOK（Bring Your Own Key）介面查詢與切換模型提供者（Gemini / OpenAI）；一般已核准使用者呼叫上述端點一律收到 HTTP 403。

## Sub-features

- `admin-disable-immediate-revoke`：停權使用者的現有 JWT Token 立即失效（`GET /api/auth/me` 回傳 HTTP 401）。
- `admin-reset-password`：管理員重設指定使用者密碼後，該使用者舊密碼與舊 Token 立即失效，新密碼可正常登入。
- `admin-audit-logs`：管理員可透過 `GET /api/admin/audit-logs` 檢視完整操作紀錄。
- `admin-byok-keys`：管理員可透過 `#apiKeySettingsBtn`（`GET /api/settings/keys`）檢視遮罩金鑰狀態，一般使用者呼叫收到 HTTP 403。

## How to get to it (user POV)

- 管理員 `john` 登入 Web Portal 後點擊側邊欄 `#adminManageBtn`（「🛡️ 帳號審核管理」）操作帳號列表與審計紀錄。
- 管理員 `john` 點擊側邊欄 `#apiKeySettingsBtn`（「⚙️ 設定 API Key (BYOK)」）開啟 `#keyModal`。
- 透過 REST API 攜帶管理員 Bearer Token 呼叫 `/api/admin/users`、`/api/admin/users/{id}/status`、`/api/admin/users/{id}/reset-password`、`/api/admin/audit-logs` 與 `/api/settings/keys`。

## Driving it with verify_harness.py

Preconditions:

- 已啟動隔離實例並通過 `doctor --run-id "$RUN_ID"`。
- 隔離資料庫中已有一般已核准使用者（可先執行 `drive-auth` 建立 `verify_eng_01`）。

- **確認權限邊界（非管理員 403）。** 取得 `verify_eng_01` 的 JWT 後呼叫 `GET $URL/api/admin/users` 與 `GET $URL/api/settings/keys`。兩者皆須回傳 HTTP `403`。
- **停權並驗證即時失效。** 以 `john` 的 JWT 呼叫 `POST $URL/api/admin/users/<id>/status`（body: `{"status": "disabled", "review_note": "verify revoke"}`），回傳 HTTP `200`。隨即持 `verify_eng_01` 原先的 JWT 呼叫 `GET $URL/api/auth/me`，必須立刻回傳 HTTP `401`。
- **重設密碼並重新啟用。** 以 `john` 呼叫 `POST $URL/api/admin/users/<id>/status` 恢復 `approved`，再呼叫 `POST $URL/api/admin/users/<id>/reset-password` 設定新密碼；驗證舊密碼登入失敗（HTTP `401`）且新密碼登入成功（HTTP `200`）。
- **檢視 BYOK 金鑰遮罩狀態與審計紀錄。** 以 `john` 呼叫 `GET $URL/api/settings/keys`（回傳 `active_provider` 與遮罩字串，不得洩漏明文金鑰）及 `GET $URL/api/admin/audit-logs`（包含前述停權與重設密碼紀錄），並執行 `db-inspect` 留存證據於 `.scratch/verify-evidence/$RUN_ID/admin-management/`。

## Gotchas

- `POST /api/settings/keys` 會透過 `KeyManager` 寫入本機金鑰設定檔（`~/.ibm_flashsystem_kb/`）。除非明確要驗證金鑰寫入並事先備份原設定，否則驗證 BYOK 時應以唯讀 `GET /api/settings/keys` 與 403 權限檢查為主，避免覆蓋使用者真實的 API Key。
- 最高管理員 `john` 無法將自己停權或刪除，嘗試對 `john` 執行停權／刪除應預期收到錯誤回應而非成功。
