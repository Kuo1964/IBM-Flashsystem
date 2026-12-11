# IBM FlashSystem 專家系統 — 管理員操作指南

本指南說明系統最高管理員（`john`）如何管理使用者帳號審核、權限控制、API Key（BYOK）、安全審計日誌與日常知識庫維運。

---

## 1. 安全模型與權限架構

系統認證與授權由 `auth.py` 統一控管，資料儲存於專案根目錄的 `storage_audit.db`：

- **最高管理員（Primary Admin）**：帳號固定為 `john`（不分大小寫）。每次資料庫初始化時，系統自動確保 `john` 具備 `role='admin'` 與 `status='approved'`，且**禁止被停權或刪除**。
- **密碼安全**：採用 `PBKDF2-HMAC-SHA256` 加鹽雜湊儲存，密碼長度強制至少 **8 個字元**。
- **JWT 授權與即時撤銷**：
  - Token 有效期限為 **7 天**。
  - 每次受保護 API 請求皆即時比對 SQLite 中的帳號 `status` 與 `token_version`。
  - 當管理員執行**停權**、**重設密碼**或使用者自行修改密碼時，`token_version` 會遞增，**所有舊 Token 立即失效**。
- **暴力破解防護**：同一帳號連續登入失敗 **5 次**，自動鎖定 **15 分鐘**（記錄於 `failed_login_attempts` 與 `locked_until`）。

---

## 2. 使用者帳號審核與管理流程

新同仁透過 `/api/auth/register`（或 Web 登入畫面之註冊表單）提交申請後，帳號狀態預設為 `pending`，**必須經管理員核准後方可登入**。

### 2.1 帳號狀態說明

| 狀態 (`status`) | 意義 | 可否登入 |
| :--- | :--- | :--- |
| `pending` | 新提交的註冊申請，等待管理員審核 | 否 |
| `approved` | 已核准之正式帳號 | 是 |
| `rejected` | 申請遭管理員駁回（日後可重新核准） | 否 |
| `disabled` | 已遭管理員停權（既有 Token 立即失效） | 否 |

### 2.2 取得管理員 Token（若需使用 CLI / `curl` 操作）
管理員可直接在 Web Portal 管理後台點選操作，亦可透過 API 進行批次或腳本化管理：

```bash
export ADMIN_TOKEN=$(curl -s -X POST http://localhost:8888/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username":"john","password":"<管理員密碼>"}' | python3 -c "import sys, json; print(json.load(sys.stdin)['token'])")
```

### 2.3 常用管理操作指令對照

#### 檢視所有使用者與待審核數量
```bash
curl -s http://localhost:8888/api/admin/users \
  -H "Authorization: Bearer $ADMIN_TOKEN" | python3 -m json.tool
```

#### 核准新同仁申請 (`approve`)
```bash
curl -s -X POST http://localhost:8888/api/admin/users/<USER_ID>/approve \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"review_note":"已核對團隊同仁身分，核准啟用"}'
```

#### 駁回註冊申請 (`reject`)
```bash
curl -s -X POST http://localhost:8888/api/admin/users/<USER_ID>/reject \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"review_note":"申請理由不明，請補填部門與工號"}'
```

#### 停權或恢復啟用帳號 (`status`)
```bash
# 停權（立即作廢該使用者所有既有 JWT Token）
curl -s -X POST http://localhost:8888/api/admin/users/<USER_ID>/status \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"status":"disabled","review_note":"人員異動停權"}'

# 恢復啟用
curl -s -X POST http://localhost:8888/api/admin/users/<USER_ID>/status \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"status":"approved","review_note":"恢復專案存取權限"}'
```

#### 協助忘記密碼之同仁重設密碼 (`reset-password`)
> 重設後新密碼須至少 8 碼，舊 Token 立即失效，建議通知同仁登入後立即透過「修改密碼」變更為個人密碼。

```bash
curl -s -X POST http://localhost:8888/api/admin/users/<USER_ID>/reset-password \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"new_password":"TempPassword1234"}'
```

#### 刪除帳號 (`DELETE`)
> 系統保護機制會拒絕刪除 `john` 帳號。

```bash
curl -s -X DELETE http://localhost:8888/api/admin/users/<USER_ID> \
  -H "Authorization: Bearer $ADMIN_TOKEN"
```

---

## 3. LLM API Key 動態管理（BYOK）

僅限管理員檢視或變更系統使用的雲端 LLM API Key（由 `key_manager.py` 管理並即時熱更新，無需重啟服務）：

- **Web 介面操作**：以管理員登入後，點擊畫面右上角 **「⚙️ 設定 API Key」**，選擇提供者（`Gemini` 或 `OpenAI`）並輸入新金鑰。
- **API 操作**：
  ```bash
  # 檢視目前金鑰遮罩狀態與啟用中之 Provider
  curl -s http://localhost:8888/api/settings/keys \
    -H "Authorization: Bearer $ADMIN_TOKEN"

  # 更新並切換主力模型提供者（支援 gemini / openai）
  curl -s -X POST http://localhost:8888/api/settings/keys \
    -H "Authorization: Bearer $ADMIN_TOKEN" \
    -H "Content-Type: application/json" \
    -d '{"provider":"gemini","api_key":"<NEW_API_KEY>","set_active":true}'
  ```

---

## 4. 安全審計日誌與對話稽核

### 4.1 查詢認證與帳號異動審計日誌
所有註冊、核准、駁回、停權、密碼重設、刪除與測試帳號清理行為皆寫入 `storage_audit.db` 的 `auth_audit_logs` 資料表：

```bash
curl -s "http://localhost:8888/api/admin/audit-logs?limit=100" \
  -H "Authorization: Bearer $ADMIN_TOKEN" | python3 -m json.tool
```

### 4.2 查詢全量問答與成本審計紀錄
`audit_logger.py` 會將每一筆專家問答的完整提問、回答 Markdown、官方引用來源 JSON、Token 用量、估算費用與耗時寫入 `storage_audit.db`（`sessions` 與 `chat_audit_logs` 資料表）。管理員可透過 `sqlite3` 進行統計分析：

```bash
# 查看近期 20 筆問答審計摘要
sqlite3 storage_audit.db "SELECT log_id, user_id, substr(query_text, 1, 50), tokens_total, cost_twd, response_time_seconds, provider, created_at FROM chat_audit_logs ORDER BY log_id DESC LIMIT 20;"

# 統計各帳號提問次數與估算費用（新台幣）
sqlite3 storage_audit.db "SELECT u.username, COUNT(c.log_id) AS total_queries, ROUND(COALESCE(SUM(c.cost_twd), 0), 2) AS total_twd FROM users u LEFT JOIN chat_audit_logs c ON u.user_id = c.user_id GROUP BY u.username ORDER BY total_queries DESC;"
```

---

## 5. 知識庫更新與系統維運操作

### 5.1 新增官方手冊或網頁至知識庫
1. 將新取得之 IBM Redbooks / 官方手冊 PDF 放入 `raw_data/pdfs/`。
2. 將新官方技術文件網址加入 `raw_data/web_urls.txt`。
3. 執行增量入庫：
   ```bash
   .venv/bin/python cli.py ingest
   ```
4. 若新增 PDF 包含大量架構與接線圖表，執行純本地離線圖表摘要：
   ```bash
   .venv/bin/python process_images_ollama.py
   ```
5. **清除語意快取**，確保使用者立即查詢到最新手冊內容：
   ```bash
   curl -s -X POST http://localhost:8888/api/cache/clear
   ```

### 5.2 常見管理問題處理

| 情境 | 處置方式 |
| :--- | :--- |
| 同仁回報帳號被鎖定無法登入 | 連續輸入錯誤 5 次會自動鎖定 15 分鐘；等待鎖定解除，或由管理員透過 `POST /api/admin/users/{user_id}/reset-password` 重設密碼協助恢復。 |
| 懷疑某同仁 Token 外洩 | 立即將該帳號停權（`status: "disabled"`）或重設密碼；系統將遞增 `token_version`，外洩之 Token 於下一次請求即刻失效。 |
| 修改提示詞或更新向量庫後回答未即時變化 | 呼叫 `POST /api/cache/clear` 清除 `QUERY_CACHE`（預設 TTL 3600 秒）與章節快取。 |
| 升級舊版 `storage_audit.db` 並清理歷史測試帳號 | 可執行 `python3 -c "import auth; print(auth.migrate_existing_users(cleanup_test_accounts=True))"` 進行平滑欄位升級與測試帳號清理。 |
