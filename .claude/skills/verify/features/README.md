# IBM FlashSystem Knowledge Base 驗證功能地圖

本目錄是 IBM FlashSystem Knowledge Base 所有使用者端行為的維護中驗證清單。在驅動應用程式前請先閱讀本索引，再依對應的功能檔案執行驗證。

## 基準前置條件（Baseline preconditions）

- 透過 `.venv/bin/python .claude/skills/verify/scripts/verify_harness.py launch --run-id "$RUN_ID"` 啟動隔離的 Web Portal 實例（位於 `127.0.0.1:18888` 或自動分配之可用高埠位）。
- 隔離 SQLite 資料庫位於 `/tmp/flashsystem-verify-$RUN_ID/storage_audit.db`，並已自動播種最高管理員 `john`（預設密碼 `VerifyAdmin123!`）。
- 執行 `doctor --run-id "$RUN_ID"` 並確認回傳 `"ok": true`、`"db_isolated": true` 與 `"admin_login_ok": true`。
- **絕不**連線或驅動非本次驗證所啟動的實例（特別是正式 `8888` 埠服務）。

## 驅動慣例（Driving conventions）

- 除非功能檔案另有指定，所有流程皆從上述基準狀態出發。
- 優先使用穩定的 DOM ID 與可見文字標籤（例如 `#portalPinModal`、`#loginForm`、`#registerForm`、`#adminManageBtn`、`#chatInput`、`#sendBtn`），避免依賴座標。
- 瀏覽器操作一律透過 `.venv/bin/python` 執行 Playwright（headless Chromium）。
- 每次驗證結束（含失敗嘗試）皆須執行 `cleanup --run-id "$RUN_ID"`，且絕不刪除 `.scratch/verify-evidence/$RUN_ID/` 中的證據。

## 證據與跳過回報規範（Proof and skip reporting）

- 必須同時擷取使用者動作與結果狀態，不可只留最後一張截圖。
- UI 證據包含關鍵步驟截圖（PNG）與動作／DOM 狀態紀錄（`proof.json`）。
- CLI 證據包含完整指令、stdout、stderr 與 Exit Code。
- 寫入型操作的證據必須包含第二視角驗證（新瀏覽器 Context 重登或 `db-inspect` 輸出）。
- 若前置條件不足（例如未設定 `GEMINI_API_KEY`／`OPENAI_API_KEY` 或本地向量庫為空），必須誠實回報失敗與未滿足的前置條件，不得弱化驗證流程偽裝通過。

## 功能檔案契約（Feature entry contract）

每個功能檔案以 H1 標題與一段使用者視角摘要起頭，接著依序包含四個 H2 章節：
1. `Sub-features`：列出短 ID 與單行行為描述。
2. `How to get to it (user POV)`：列出所有使用者入口點。
3. `Driving it with verify_harness.py`：以 `Preconditions:` 起頭，逐項列出動作、實際指令與可觀察結果。
4. `Gotchas`：列出容易踩坑或會讓驗證失效的陷阱。

## 功能清單（Features）

- [使用者註冊、審核與登入](./auth-and-approval.md) 涵蓋註冊申請（`pending`）、未核准攔截、管理員 `john` 審核核准、核准後登入與非管理員權限邊界。
- [管理員帳號管理與 BYOK 金鑰設定](./admin-user-and-key-management.md) 涵蓋帳號停權即時失效、重設密碼、審計日誌查閱與 BYOK API Key 狀態檢視／更新。
- [專家 RAG 問答與多會話管理](./rag-chat-and-sessions.md) 涵蓋串流與標準問答、官方來源引用、會話清單調閱、單一會話清除與刪除。
- [知識庫統計與 CLI 工具](./cli-and-kb-stats.md) 涵蓋 Web `/api/stats` 知識庫統計面板與終端機 `cli.py stats`／`cli.py query` 操作。
- [跨智能體配置與統一 CLI 工具](./universal-multi-agent-provisioner.md) 涵蓋通用套件之跨 Agent（Claude, Bob, Codex, Antigravity, Cursor）一鍵配置與 `cli.py` 終端操作。
