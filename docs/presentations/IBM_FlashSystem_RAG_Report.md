# IBM FlashSystem 企業級 AI 技術專家知識庫 (`Knowledge_DB`) 技術分享報告

> **報告版本**：2026-12-22（對齊最新 `main` 分支架構）  
> **配套簡報**：[`IBM_FlashSystem_RAG_Tech_Share.pptx`](file:///Users/johnkuo/IBM_Flashsystem/Knowledge_DB/docs/presentations/IBM_FlashSystem_RAG_Tech_Share.pptx)（19 頁）  
> **演講逐字稿**：[`IBM_FlashSystem_RAG_Transcript.md`](file:///Users/johnkuo/IBM_Flashsystem/Knowledge_DB/docs/presentations/IBM_FlashSystem_RAG_Transcript.md)（30 分鐘）

---

## 1. 專案定位與核心痛點
在 IBM FlashSystem（5000 / 5200 / 5600 / 7300 / 9500）與 SAN Volume Controller (SVC) 維運現場，通用大語言模型面臨三大限制：
1. **機型與版本邊界嚴格**：例如 9.1.0 版本已廢除傳統 Metro Mirror / Global Mirror 並由 Policy-Based Replication (PBR) 取代，裸 LLM 極易受 8.x 舊文誤導而給出過時指令。
2. **CLI 與錯誤碼零容錯**：Storage Virtualize 擁有 2,732 筆官方 CMMVC 錯誤碼與 497 條官方 CLI 指令，模型憑記憶極易自創不存在參數。
3. **靜態手冊與動態情報脫節**：Redbooks 無法即時反映最新的安全通告、Fix Central Release Notes 與已知韌體 APAR。

---

## 2. RAG 原理與本地端素材準備
* **RAG（Retrieval-Augmented Generation）**：將 AI 從「閉卷憑記憶考試」轉變為「開卷翻手冊作答」（檢索找書 ➔ 增強組裝 ➔ 生成回答）。
* **素材盤點與四步入庫管線**：
  1. **清洗去噪**：透過 `TOC Chunk Filter` 與 `is_pure_toc_chunk` 過濾目錄頁與超連結密度過高的網頁側邊欄。
  2. **本地離線看圖寫摘要**：以 Ollama `llama3.2-vision` 解析硬體接線圖與 RAID 拓撲圖並轉為繁中摘要，機密圖表無須上傳雲端。
  3. **智慧切片與分層隔離**：以 800 字切片（150 字重疊）保留出處頁碼，動態情報與社群資料獨立建庫，保護既有 3.70 GB 主向量庫。
  4. **向量化與全文索引**：以 `nomic-embed-text`（支援離線 ONNX 768d 回退）存入 ChromaDB，同步建立 SQLite FTS5 倒排索引。

---

## 3. 最新三層知識架構與 AI Agent

### 3.1 三層獨立知識資料庫
1. **第一層（官方權威主庫，受保護 3.70 GB / 640,765 筆切片）**：`~/.ibm_flashsystem_kb/vector_db`，收錄官方 Redbooks PDF、硬體與 CLI 手冊及圖表摘要（經梳理去重後大幅精簡）。
2. **第二層（IBM Support 動態庫，~219.5 MB）**：`support_kb.sqlite3`（33.48 MB）+ `support_vector_db`（186.02 MB），透過 `support_crawler.py` 與 `fix_central_crawler.py` 同步 TechNotes、安全通告及三軌 Release Notes / APAR（結構化區分 `fixed` 與 `open_known_issue`），並於 Web 端渲染可點擊的 `support_bulletin` 官方連結。
3. **第三層（IBM Community 社群 Q&A 參考庫，16.39 MB）**：`community_crawler.py` 與 `community_store.py` 爬取 Higher Logic 討論區實戰經驗，嚴格標註為補充線索，與官方手冊區隔權威層級。

### 3.2 AI Agent 多輪自主查證 (`research_agent.py`)
`ResearchAgent` 採用 **ReAct 思考與行動迴圈**，當單次檢索證據不足時，主動呼叫 **8 大專用工具** 反覆查證：
1. `search_knowledge_base`（主庫向量與圖表摘要檢索）
2. `inspect_redbook_toc`（查閱紅皮書章節目錄架構）
3. `read_pdf_pages`（直接翻閱指定 PDF 原始頁碼全文）
4. `verify_cli_commands`（核對 497 條官方 CLI 語法與旗標）
5. `search_support_bulletins`（搜尋 IBM Support 技術與安全通告）
6. `fetch_live_ibm_support`（即時連線補查最新 IBM 支援頁面）
7. `query_release_note_issues`（查詢 Release Notes / APAR 修復狀態）
8. `search_community_qa`（檢索 IBM Community 討論區實戰經驗）

---

## 4. 雙端對齊工程與 3 大精選踩坑實錄
* **網頁版與 IDE 專家回答拉齊**：透過 `rag_core.py` (SSOT) 統一大腦並下放 Agent 查證能力、建立 `error_codes.sqlite3` 錯誤碼直通車（0.001 秒命中置頂）、啟用目錄降噪，以及升級 `prompts.py` 破解原廠 `User response: None` 字面陷阱。
* **踩坑 1（D-01 & D-06）**：PDF 目錄頁搶佔排名 ➔ `TOC Chunk Filter` 降噪 **87%**；網路參數 MTU `1500/9000` 誤判為錯誤碼 ➔ 建立常見數值排除清單。
* **踩坑 2（D-09）**：第三方 SOP 夾帶 `chvolumegroup -suspend` 污染庫並繞過首詞白名單 ➔ 清理重建 REDP-5704 官方指南，升級 `GroundingAuditor` 為參數級檢查，回歸測試 **100% 攔截**。
* **踩坑 3（D-05 & D-07）**：串行生成 115 秒觸發 Cloudflare `HTTP 524` 逾時 ➔ `asyncio.gather` 並行生成 + FTS5 降為 **28–35 秒**；`Smart Context Isolation` 使多輪對話漂移率降至 **0%**。

---

## 5. 量化驗證與企業級維運
* **測試成績**：30 組錯誤碼多跳驗證（關鍵白名單 100% 對齊）、10 大架構矛盾測試（90% PASS）、Support/Release Notes/Community 回歸測試全數納管（`tests/test_ibm_support_kb.py`、`tests/test_fix_central_release_notes.py`、`tests/test_community_qa.py`）。
* **維運與部署**：具備 `auth.py` 審核制認證、`key_manager.py` (BYOK)、`audit_logger.py` 全量審計追蹤（`storage_audit.db`）、`launchd` 每週自動同步排程，以及 `bob_installer.py` / `Export_DB_For_New_Mac.command` 跨機一鍵部署工具。
