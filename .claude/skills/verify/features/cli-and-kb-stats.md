# 知識庫統計與 CLI 工具

使用者可透過 Web Portal 統計端點（`GET /api/stats`）或本地終端機指令（`cli.py stats`、`cli.py query`）檢視已載入的 IBM Redbooks PDF 與網頁知識庫數量，並在終端機直接測試中央 RAG 核心檢索。

## Sub-features

- `web-stats`：`GET /api/stats` 回傳知識庫 PDF 數量、URL 數量與總 chunk 統計，前端 `#statsSummary` 正確呈現。
- `cli-stats`：終端機執行 `.venv/bin/python cli.py stats` 印出已載入 PDF 數、URL 數與 Manifest 總紀錄數並以 Exit Code `0` 結束。
- `cli-query`：終端機執行 `.venv/bin/python cli.py query "<question>" --top_k 5` 透過中央 `rag_core.process_query` 回傳來源分數與專家解答。

## How to get to it (user POV)

- 登入 Web Portal 後檢視左側欄 `#statsSummary` 區塊，或直接呼叫 `GET /api/stats`。
- 於專案根目錄終端機執行 `.venv/bin/python cli.py stats` 或 `.venv/bin/python cli.py query "<問題>" --top_k 5`。

## Driving it with verify_harness.py

Preconditions:

- Web 端驗證需先透過 `verify_harness.py launch --run-id "$RUN_ID"` 啟動隔離實例並通過 `doctor`。
- CLI 端驗證不需啟動 Web 伺服器，但需確認專案根目錄存在 `manifest.json`（`cli.py query` 另需有效向量庫與 LLM 金鑰）。

- **驗證 Web `/api/stats`。** 執行 `curl -sS -f "$URL/api/stats"`（將輸出寫入 `.scratch/verify-evidence/$RUN_ID/cli-and-kb-stats/web-stats.json`）。驗證 HTTP `200` 且回傳包含知識庫統計欄位。
- **驗證 CLI `stats`。** 執行 `.venv/bin/python cli.py stats > ".scratch/verify-evidence/$RUN_ID/cli-and-kb-stats/cli-stats.txt" 2>&1`。驗證 Exit Code 為 `0`，stdout 包含「已載入紅皮書 (PDF)」、「已載入網頁連結 (URL)」與「Manifest 總記錄數」。
- **驗證 CLI `query`（若 LLM 與向量庫前置條件滿足）。** 執行 `.venv/bin/python cli.py query "FlashSystem 9500" --top_k 3 > ".scratch/verify-evidence/$RUN_ID/cli-and-kb-stats/cli-query.txt" 2>&1`。驗證 Exit Code 為 `0`，stdout 包含 `[1] 分數:` 與「資深專家解答」區塊。

## Gotchas

- `cli.py ingest` 會實際爬取網頁並寫入 `manifest.json` 與向量資料庫，**切勿**在一般驗證中直接執行 `cli.py ingest`。
- 若 `VECTOR_DB_PATH` 未設定，`config.py` 會優先讀取 `~/.ibm_flashsystem_kb/vector_db`，再退回專案目錄下的 `vector_db`；若兩者皆空，`cli.py query` 會輸出「未找到匹配的技術資料」，應依實況回報而非改寫測試。
