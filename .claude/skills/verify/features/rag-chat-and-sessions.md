# 專家 RAG 問答與多會話管理

已登入工程師可在 Web Portal 輸入 IBM FlashSystem / SVC 技術問題，取得串流（SSE）或標準 JSON 解答與官方文件來源引用，並在側邊欄調閱、清除或刪除個人歷史會話。

## Sub-features

- `rag-query-stream`：透過 `#chatInput` + `#sendBtn` 呼叫 `POST /api/query/stream` 串流輸出解答至 `#chatStream`。
- `rag-query-sync`：透過 `POST /api/query` 取得完整結構化解答與 `sources` 清單。
- `session-list-and-history`：問答完成後於 `GET /api/sessions` 與 `GET /api/sessions/{session_id}/messages` 可查到對應對話紀錄，且與其他使用者隔離。
- `session-clear-and-delete`：支援 `POST /api/sessions/{session_id}/clear` 清除記憶體上下文，及 `DELETE /api/sessions/{session_id}` 刪除會話。

## How to get to it (user POV)

- 登入 Web Portal 後於底部 `#chatInput` 輸入問題，按 Enter 或點擊 `#sendBtn`（「發送 ↗」）。
- 於左側 `#sessionList` / `#historySessionsList` 切換、匯出或刪除歷史對話會話。
- 攜帶使用者 JWT 呼叫 `POST /api/query`、`POST /api/query/stream`、`GET /api/sessions`、`GET /api/sessions/{id}/messages`、`DELETE /api/sessions/{id}`。

## Driving it with verify_harness.py

Preconditions:

- 已啟動隔離實例並通過 `doctor --run-id "$RUN_ID"`。
- 具備有效 LLM 引擎（已設定 `GEMINI_API_KEY`／`OPENAI_API_KEY` 或本機 Ollama `llama3.2:latest` 可用）且 `config.VECTOR_DB_DIR` 含有已索引向量資料。若任一條件未滿足，必須回報前置條件不足並標記跳過，不得假造通過。

- **送出標準問答請求。** 使用已核准使用者 JWT 呼叫 `POST $URL/api/query`，payload 為 `{"query": "FlashSystem swapnode 前置條件為何？", "top_k": 5, "session_id": "verify-sess-1"}`。驗證回傳 HTTP `200`，JSON 包含非空 `answer` 與 `sources`。
- **驗證瀏覽器 UI 串流顯示。** 以 Playwright 登入後於 `#chatInput` 填入問題並點擊 `#sendBtn`，等待 `#thinkingIndicator` 出現後消失，並確認 `#chatStream` 出現助理回覆區塊；截圖存至 `.scratch/verify-evidence/$RUN_ID/rag-chat/stream-reply.png`。
- **驗證會話持久化與隔離。** 呼叫 `GET $URL/api/sessions` 與 `GET $URL/api/sessions/verify-sess-1/messages` 確認剛才問答已寫入隔離 SQLite，並執行 `verify_harness.py db-inspect --run-id "$RUN_ID"` 確認 `sessions` 表已有紀錄。
- **驗證清除與刪除。** 呼叫 `POST $URL/api/sessions/verify-sess-1/clear` 與 `DELETE $URL/api/sessions/verify-sess-1`，確認後續 `GET $URL/api/sessions` 不再列出該會話。

## Gotchas

- `POST /api/query` 與 `/api/query/stream` 受 `query_semaphore = asyncio.Semaphore(3)` 併發限制與每分鐘 60 次速率限制；避免在驗證中短時間併發大量請求。
- 語意快取 `QUERY_CACHE` 為記憶體內快取（TTL 3600 秒）；同一問題重複測試若需驗證真實檢索，請先以管理員呼叫 `POST /api/cache/clear` 或更換問題字句。
- 未攜帶有效 Bearer Token 呼叫 `/api/query`、`/api/sessions` 必須回傳 HTTP `401`（系統已停用舊版團隊 PIN 後門）。
