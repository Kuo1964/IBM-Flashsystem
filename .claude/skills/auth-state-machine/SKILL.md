---
name: auth-state-machine
description: "對 auth.py 審核制使用者認證、JWT token_version 即時撤銷、最高管理員 john 保護與暴力破解鎖定狀態機執行有界形式驗證。凡修改 auth.py 的註冊、登入、審核、停權、改密碼、重設密碼、刪除帳號或憑證驗證邏輯時，必須執行本技能。"
---

# `auth.py` 授權狀態機形式驗證（`auth-state-machine`）

本技能使用確定性有界廣度優先搜尋（Bounded BFS State-Space Explorer），在完全隔離的暫存 SQLite 上**直接執行真實 `auth.py` 函式**，窮舉單一目標帳號（含大小寫衝突）與最高管理員 `john` 在所有合法與惡意操作交錯順序下的可達狀態，確認系統永遠維持 6 條核心安全承諾。

## 驗證的安全承諾與危害（無須懂形式工具即可讀懂）

1. **`Inv_PrimaryAdminProtected`（最高管理員不可動搖）**
   - **承諾：** 無論以何種順序嘗試拒絕、停權或刪除，最高管理員 `john` 永遠存在且維持 `role == "admin"`、`status == "approved"`。
   - **危害：** 若 `john` 被停權或刪除，整個團隊將無人可審核新帳號或解除鎖定。
2. **`Inv_NonApprovedNeverActive`（非核准帳號永不通過驗證）**
   - **承諾：** 只要帳號不是 `approved`（包含 `pending`、`rejected`、`disabled` 或已刪除），`verify_active_user` 對任何歷史 JWT 一律回傳 `None`，且無法登入。
   - **危害：** 未獲核准或已遭停權的人員仍可透過舊憑證存取企業內部儲存知識庫。
3. **`Inv_RevokedTokenNeverResurrects`（已撤銷憑證永不復活）**
   - **承諾：** 凡在停權、拒絕、自行改密碼、管理員重設密碼或刪除帳號**之前**簽發的 JWT，即使後續帳號被重新核准、恢復啟用或以同名重新註冊，`verify_active_user` 永遠回傳 `None`。
   - **危害：** 外洩的舊裝置憑證在帳號恢復啟用後重新生效，形成長期後門。
4. **`Inv_LockoutBlocksLogin`（暴力破解鎖定強制阻擋）**
   - **承諾：** 帳號連續密碼錯誤達 `MAX_FAILED_LOGIN_ATTEMPTS`（5 次）觸發鎖定後，在未過期且未經管理員解鎖前，即使輸入正確密碼呼叫 `authenticate_user` 也必須回傳 HTTP `423`。
   - **危害：** 暴力破解鎖定機制被繞過。
5. **`Inv_TokenVersionMonotonic`（憑證版本單調遞增）**
   - **承諾：** 同一 `user_id` 的 `token_version` 永不倒退，且每次拒絕、停權、改密碼、管理員重設密碼後必嚴格遞增。
   - **危害：** 版本號未遞增或回退會導致已撤銷憑證重新通過驗證。
6. **`Inv_CaseInsensitiveUniqueUsername`（帳號名稱不分大小寫唯一）**
   - **承諾：** 資料庫中永不同時存在兩個僅大小寫不同的帳號（例如 `alice` 與 `Alice`）。
   - **危害：** 攻擊者可註冊大小寫變體繞過拒絕紀錄或混淆身分。

## 執行檢查（One-command rerun）

在專案根目錄執行（預設最大深度 `6`，約 2–3 秒完成，完全不碰正式 `storage_audit.db`）：

```bash
.venv/bin/python .claude/skills/auth-state-machine/scripts/check_auth_invariants.py --max-depth 6
```

- **通過（Exit Code `0`）：** 輸出 JSON 包含 `"passed": true`、`unique_canonical_states`、`transitions_checked` 與 `invariants_verified`。
- **失敗（Exit Code `1`）：** 輸出 JSON 包含 `"passed": false`、`violated_invariant`、`detail` 與 `shortest_counterexample_trace`（可直接對照 `auth.py` 函式呼叫序列重現的最短反例路徑）。

## 覆蓋紀錄與同步檢查（Coverage & Sync Commit）

- **最後確認同步之 Commit：** `1a25584`
- **覆蓋檔案：** [`auth.py`](file:///Users/johnkuo/IBM_Flashsystem/Knowledge_DB/auth.py)
- **覆蓋函式：**
  - `init_auth_db`、`register_user`、`authenticate_user`、`verify_active_user`
  - `change_own_password`、`approve_user`、`reject_user`、`set_user_status`、`admin_reset_password`、`delete_user`

在審查或修改相關程式碼前，先執行下列指令檢查 `auth.py` 是否自上次同步後有變動：

```bash
git diff 1a25584 -- auth.py
```

- 若有變動，請務必重新執行 `check_auth_invariants.py`，並確認檢核器涵蓋新增或修改的狀態與動作。
- **只有在你確認本驗證器仍忠實對應最新 `auth.py` 行為後**，才可將上方的 Sync Commit 推進至新 commit hash。

## 區分真實 Bug 與模型差異

- **真實 Bug（不可弱化檢查）：** 若 `shortest_counterexample_trace` 顯示例如「`set_user_status(..., 'disabled')` → `set_user_status(..., 'approved')` 後舊 JWT 通過 `verify_active_user`」或「`john` 被停權／刪除」，這是真實安全漏洞。保留反例並修復 `auth.py`，絕不可放寬不變量。
- **有意設計變更（更新驗證器）：** 若需求刻意新增帳號狀態（例如 `suspended`）、調整鎖定 HTTP 狀態碼或新增管理員動作，請同步更新 `check_auth_invariants.py` 的動作清單與 `_canonical_key`，再重跑驗證並確認能抓到刻意植入的故障變體。

## 驗證邊界與未涵蓋範圍（Honest Scope）

- **已涵蓋：** 真實 `auth.py` + 真實 PBKDF2 雜湊 + 真實 HMAC-SHA256 JWT + 真實 SQLite，在單執行緒順序執行下，深度 ≤ `max_depth`（預設 6）內所有可達狀態結構（約 57 個 canonical states、735 次真實轉移）。
- **未涵蓋：**
  1. 多執行緒／多行程同時寫入 SQLite 的並發競爭條件（TOCTOU race）。
  2. JWT 7 天到期邊界與系統時鐘飄移（`time.time()` 跨過 `exp`）。
  3. FastAPI HTTP 路由層中介軟體（例如 `web_app.py` 的 `require_admin`、rate limiter、CORS）。
  4. 大量多使用者交互操作（檢核器針對 1 位最高管理員 `john` + 1 位目標帳號 `alice` 及其大小寫變體 `Alice`）。
