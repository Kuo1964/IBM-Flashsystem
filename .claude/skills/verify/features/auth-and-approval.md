# 使用者註冊、審核與登入

新工程師透過 Web Portal 登入視窗提交註冊申請（建立為 `pending` 狀態），在未獲最高管理員 `john` 審核前無法登入；經 `john` 於管理員審核面板核准後，新帳號即可登入並存取個人工作區，且不應看見管理員專屬按鈕。

## Sub-features

- `auth-register-pending`：新帳號註冊建立為 `pending`，頁面顯示待審核成功訊息。
- `auth-pending-blocked`：未審核帳號嘗試登入時遭攔截並於 `#pinAuthError` 顯示錯誤提示。
- `auth-admin-approve`：最高管理員 `john` 登入後可於 `#adminModal` 看見待審核清單並點擊核准。
- `auth-approved-login`：獲核准帳號於新瀏覽器階段可成功登入、關閉 `#portalPinModal`、顯示 `#userProfileCard`，且隱藏 `#adminManageBtn`。
- `auth-change-password`：已登入使用者透過 `#changePasswordForm` 或 `POST /api/auth/change-password` 修改密碼並換發新 JWT。

## How to get to it (user POV)

- 開啟 Web Portal 首頁（`GET /`），未登入時系統自動顯示 `#portalPinModal`。
- 點擊 `#tabBtnRegister`（「申請註冊」）填寫 `#registerForm` 提交申請。
- 點擊 `#tabBtnLogin`（「登入系統」）填寫 `#loginForm` 登入。
- 管理員 `john` 登入後點擊側邊欄 `#adminManageBtn`（「🛡️ 帳號審核管理」）開啟 `#adminModal`。
- 直接呼叫 REST API：`POST /api/auth/register`、`POST /api/auth/login`、`GET /api/auth/me`、`POST /api/admin/users/{user_id}/approve`。

## Driving it with verify_harness.py

Preconditions:

- 已透過 `verify_harness.py launch --run-id "$RUN_ID"` 啟動隔離實例且 `doctor --run-id "$RUN_ID"` 回傳 `"ok": true`。
- 測試帳號 `verify_eng_01` 尚未存在於隔離資料庫中。

- **執行完整瀏覽器端對端驅動。** 執行 `.venv/bin/python .claude/skills/verify/scripts/verify_harness.py drive-auth --run-id "$RUN_ID" --test-username verify_eng_01`。腳本依序在真實 Chromium 中完成：開啟 `#portalPinModal` → 切換 `#tabBtnRegister` 註冊 → 以 pending 帳號嘗試登入並斷言 `#pinAuthError` 非空 → 以 `john` 登入開啟 `#adminModal` 點擊「核准」→ 開啟乾淨 Context 以 `verify_eng_01` 登入並確認 `#portalPinModal` 隱藏、`#userProfileCard` 顯示、`#adminManageBtn` 不可見。
- **驗證資料庫副作用。** 執行 `.venv/bin/python .claude/skills/verify/scripts/verify_harness.py db-inspect --run-id "$RUN_ID" --out ".scratch/verify-evidence/$RUN_ID/auth-and-approval/db-snapshot.json"`。輸出中的 `users` 必須包含 `username == "verify_eng_01"` 且 `status == "approved"`，`auth_audit_logs` 必須有對應核准紀錄。
- **證據檢核。** 確認 `.scratch/verify-evidence/$RUN_ID/auth-and-approval/` 包含 `01-login-modal.png` 至 `06-user-logged-in.png`、`proof.json` 與 `db-snapshot.json`。

## Gotchas

- 管理員審核按鈕（`adminApproveUser`）會彈出瀏覽器原生 `window.confirm(...)` 確認對話框；Playwright 預設會自動取消對話框，驅動時必須先註冊 `page.on("dialog", lambda d: d.accept())` 並等待 `/approve` HTTP 200 回應。

- 密碼最短長度為 8 字元（`MIN_PASSWORD_LENGTH = 8`），短於 8 字元會被註冊驗證拒絕（HTTP 400）。
- 連續 5 次登入失敗會觸發 15 分鐘帳號鎖定（`MAX_FAILED_LOGIN_ATTEMPTS = 5`），若測試重複失敗請改用新的隔離實例或不同測試帳號。
- 管理員核准後驗證新帳號登入時，務必使用全新的瀏覽器 Context（避免沿用 `john` 留在 `localStorage` 中的 JWT Token）。
