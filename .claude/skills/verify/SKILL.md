---
name: verify
description: "驅動 IBM FlashSystem Knowledge Base（Web Cloud Portal、REST API 與 CLI）進行端對端實測驗證。當需要證明登入審核、管理員權限、BYOK 金鑰、RAG 專家問答或 CLI 行為真正可用，而非僅靠單元測試時使用。"
---

# IBM FlashSystem Knowledge Base 專案驗證指南 (`verify`)

本技能為代理提供「從零啟動隔離實例 → 健檢 → 依 Feature Map 真實驅動 → 擷取不可否認之證據 → 安全清理」的標準驗證流程。

> **嚴格隔離原則：** 本機常駐的正式服務通常佔用 `8888` 埠並寫入專案根目錄 `storage_audit.db`。驗證過程**禁止**連線至 `8888` 埠，也**禁止**直接執行 `python web_app.py` 寫入正式 `storage_audit.db`。所有驗證一律透過 `verify_harness.py` 建立隔離埠位與 `/tmp/flashsystem-verify-<run-id>/storage_audit.db`。

## Launch

使用專案虛擬環境 `.venv/bin/python` 啟動完全隔離的 Web Portal 實例（自動使用獨立高埠位、獨立 `JWT_SECRET`、獨立 SQLite 資料庫，並播種驗證管理員 `john`）：

```bash
RUN_ID="v-$(date +%s)"
.venv/bin/python .claude/skills/verify/scripts/verify_harness.py launch \
  --run-id "$RUN_ID" \
  --port 18888
```

- **就緒判定（Ready）：** `launch` 不只檢查行程存活，還會輪詢 `GET /api/health` 回傳 `{"status": "ok"}` **且**以播種管理員 `john` 呼叫 `POST /api/auth/login` 成功取得 JWT Token 後才回傳 Exit Code `0`。
- **輸出資訊：** stdout 會印出 JSON（含 `run_id`、`pid`、`port`、`url`、`db_path`、`git_rev`）。預設管理員密碼為 `VerifyAdmin123!`（可透過 `--admin-password` 自訂）。
- **CLI 次介面：** CLI（`cli.py`）為短生命週期指令，不需常駐伺服器；直接以 `.venv/bin/python cli.py <subcommand>` 在獨立執行中驗證（詳見 `features/cli-and-kb-stats.md`）。

## Doctor

在開始任何驅動操作前，或結果出現異常時，先執行一次唯讀健檢：

```bash
.venv/bin/python .claude/skills/verify/scripts/verify_harness.py doctor --run-id "$RUN_ID"
```

檢查項目（全部為 `true` 且 Exit Code 為 `0` 才可繼續驅動）：
- `pid_alive`: 該 `run_id` 啟動的伺服器 PID 存活。
- `db_isolated` 與 `db_exists`: SQLite 位於 `/tmp/flashsystem-verify-<run-id>/storage_audit.db`，絕非專案根目錄正式庫。
- `health_ok`: `GET /api/health` 回傳 HTTP 200 與 `status == "ok"`。
- `admin_login_ok`: 管理員帳號可正常登入並核發 JWT。
- `git_rev_expected` / `git_rev_current`: 確認執行的程式碼版本與目前工作樹一致。

## Drive

先閱讀功能索引 [`features/README.md`](./features/README.md)，再依對應的功能檔案驅動系統：

- **瀏覽器驅動（主介面）：** 使用 `.venv/bin/python` 內建的 Playwright（headless Chromium），優先使用穩定元素 ID 與文字標籤（如 `#portalPinModal`、`#tabBtnRegister`、`#loginForm`、`#registerForm`、`#adminManageBtn`、`#adminModal`、`#apiKeySettingsBtn`、`#chatInput`、`#sendBtn`），避免依賴座標或 Tab 順序。
- **內建端對端驅動指令（註冊 → pending 攔截 → 管理員核准 → 新帳號登入）：**

```bash
.venv/bin/python .claude/skills/verify/scripts/verify_harness.py drive-auth --run-id "$RUN_ID"
```

- **API 與資料庫副作用檢視：** 可搭配 `curl` / `httpx` 呼叫隔離實例 URL（來自 `launch` 輸出的 `url`），並使用 `db-inspect` 唯讀驗證 SQLite 變更：

```bash
.venv/bin/python .claude/skills/verify/scripts/verify_harness.py db-inspect \
  --run-id "$RUN_ID" \
  --out ".scratch/verify-evidence/$RUN_ID/db-snapshot.json"
```

## Evidence

- **證據保存路徑：** 統一寫入 `.scratch/verify-evidence/<run-id>/<feature>/`（`.scratch/` 已列於 `.gitignore`，不污染 git 狀態，且不會在 cleanup 時被刪除）。
- **證明標準：**
  1. **走真實使用者路徑：** 透過真實瀏覽器 UI、正式 REST API 或 CLI 入口操作，不得繞過 UI/API 直接改寫內部變數或測試專用後門。
  2. **同時記錄動作與結果狀態：** 必須同時保存操作過程截圖／回應與最終狀態（例如註冊成功提示、pending 登入被拒畫面、管理員核准畫面、新瀏覽器 Context 登入成功畫面）。
  3. **驗證副作用（Side Effects）：** 寫入型操作（註冊、核准、停權、問答會話）必須附帶第二視角證據——重新載入頁面或透過 `db-inspect` 檢查 SQLite 實際寫入的列與 `auth_audit_logs`／`chat_audit_logs`。
  4. **外部 LLM 邊界：** 涉及 `/api/query` 或 `/api/query/stream` 時，僅可在環境已設定有效 API Key 且向量庫已就緒時宣告完整端對端通過；若缺少 Key 或向量庫未建立，必須明確回報前置條件未滿足，不得偽造通過。

## Cleanup

每次驗證結束（**包含失敗迭代**）都必須執行清理，避免殘留孤兒行程或佔用埠位：

```bash
.venv/bin/python .claude/skills/verify/scripts/verify_harness.py cleanup --run-id "$RUN_ID"
```

- **嚴禁**使用 `pkill python` 或依行程名稱殺掉程序（會誤殺正式 `8888` 服務或其他工作）。`cleanup` 只會終止 `instance.json` 記錄的專屬 PID 群組。
- `cleanup` 只移除 `/tmp/flashsystem-verify-<run-id>/` 暫存運行目錄與隔離 DB，**永遠保留** `.scratch/verify-evidence/<run-id>/` 內的證據檔。清理完成後請確認證據檔仍存在。

## Helpers

- [`.claude/skills/verify/scripts/verify_harness.py`](./scripts/verify_harness.py)（可執行）：
  - `launch --run-id <id> [--port 18888]`：啟動隔離實例並等待就緒。
  - `doctor --run-id <id>`：唯讀檢查行程、埠位、健康狀態、DB 隔離性與管理員登入。
  - `drive-auth --run-id <id> [--test-username verify_eng_01]`：以 Playwright 完整驗證註冊、pending 攔截、管理員核准與新帳號登入，輸出截圖與 `proof.json`。
  - `db-inspect --run-id <id> [--out <path>]`：唯讀傾印隔離 SQLite 的 `users`、`sessions`、`auth_audit_logs`。
  - `cleanup --run-id <id>`：精準終止該實例 PID 並刪除暫存運行目錄，保留證據。
