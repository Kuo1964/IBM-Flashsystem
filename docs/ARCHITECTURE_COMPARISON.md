# IBM FlashSystem RAG 架構對比分析報告

本報告針對同以「**建置 IBM FlashSystem / Storage Virtualize 企業級 RAG 診斷與知識庫系統**」為目標的兩套實作方式進行架構、實作策略與工程取向的深度對比。

---

## 1. 兩大專案現況概述

| 維度 | 本機專案 (`Knowledge_DB`) | 新建專案 (`flashsystem-rag`) |
| :--- | :--- | :--- |
| **設計哲學** | **領域防禦與高可信度導向**（嚴格稽核、意圖消歧、多模態圖表） | **精準極簡與快速流水線導向**（輕量模組、兩階段推論、簡明 Web 介面） |
| **資料來源** | 完整 PDF 手冊庫、多模態架構圖、原廠線上文件、歷史維運工單 | 線上 Documentation 8.6.0 目錄結構爬取、HTML 主題文件 |
| **檢索核心** | 雙軌自訂檢索器 + 跨架構消歧 (`universal_ambiguity_detector.py`) | ChromaDB + BGE-M3 (1024 維度) + 正則錯誤碼過濾補丁 |
| **生成與推論** | 嚴格原廠 Grounding 審查 (`grounding_auditor.py`) + 審計記錄 (`storage_audit.db`) | 兩階段思考：Gemini 2.5 Flash Reasoning + Direct Answer (XML 標籤解析) |
| **工程代碼品質** | 腳本過度膨脹，歷史遺留補丁多，根目錄散落大量暫存測試與巨大 log | 結構分層清晰 (`src/`, `app.py`)，但存在 OOM 記憶體隱患與路徑硬編碼 |
| **部署與介面** | 多管道（Flask Web App + Cloudflare Tunnel + CLI + MCP Server） | 單一 Gradio UI (`app.py`) + CLI (`main.py`) |

---

## 2. 深度對比分析

### (1) 資料擷取與前處理（Ingestion & Parsing）
* **`Knowledge_DB` 的優勢**：
  * 具備完整 PDF 手冊解析與圖片多模態辨識（`vision_processor.py`、`fs9600_fc_interleaved_cabling.png`），在面對 FlashSystem 複雜的硬體接線圖、控制箱擴充埠（SAS / FC Interleaved）時具備視覺診斷潛力。
* **`flashsystem-rag` 的優勢**：
  * 爬蟲流程標準化（`ingest_web.py` + `crawl_state.py`），利用狀態紀錄爬取 8.6.0 版本文件，程式碼簡短直接，較易重現全量爬取流程。
* **差異與短板**：
  * `Knowledge_DB` 累積了大量過期 patch 腳本（`patch_ingest*.py`, `patch_parser*.py`），缺乏單一明確的流水線入口。
  * `flashsystem-rag` 完全忽略了 PDF 與圖表架構圖，僅依賴純文字 HTML，容易丟失線上手冊中包含的關鍵拓撲圖與跳線表。

### (2) 向量儲存與去重機制（Vector Store & Deduplication）
* **`Knowledge_DB`**：
  * 使用客製化持久化層，累積了多種維度相容性測試與遷移紀錄，但設定層過於複雜。
* **`flashsystem-rag`**：
  * 採用現代化 BGE-M3 (1024-dim)，語意檢索能力優秀。
  * **嚴重缺陷**：在 `build_vectorstore.py` 批次寫入時使用 `vectorstore._collection.get(include=[])["ids"]`，在規模達到數十萬筆時，每個批次都會拉出全量 ID 做集合去重，將造成嚴重的記憶體暴增（OOM）與磁碟 I/O 停頓。

### (3) 檢索與專業領域意圖判定（Retrieval & Ambiguity Resolution）
* **`Knowledge_DB`**：
  * 具備核心競爭優勢：**`universal_ambiguity_detector.py`** 能精確識別跨架構衝突（例如 Classic HyperSwap vs Policy-based HA Replication 差異、FlashSystem 5000 vs 9000 機型架構邊界），並有 `grounding_auditor.py` 與 `rag-grounding-verification` 技能把關，杜絕原廠不合規的幻覺。
* **`flashsystem-rag`**：
  * 純粹依賴 BGE-M3 向量相似度，外加一段硬編碼的正則運算式提取錯誤代碼做補丁。對於 Storage 工程師常問的雙活高可用（HA）、Quorum 仲裁機制與版本棄用語意，極易發生語意交叉污染。

### (4) 推理與生成策略（Reasoning & Generation）
* **`Knowledge_DB`**：
  * Prompt 設計詳盡嚴密，強制引用手冊章節與頁碼，但缺乏分段思考流程，有時回答長度與格式較難穩定控制。
* **`flashsystem-rag`**：
  * 採用 **兩階段推論（Reasoning Thought + Direct Answer）**，讓 LLM 先在思維鏈中比對版本生命週期與限制，再產生給工程師的操作指引。但使用 XML 標籤正則解析提取結果，遇到格式抖動時容錯率較差。

---

## 3. 核心結論與融合戰略

這兩個專案並非互相排斥，而是剛好呈現出**「深厚領域資產與防護（本機專案）」**與**「簡潔現代工程框架（新建專案）」**的互補特徵：

1. **`Knowledge_DB` 的下一步**：必須落實 **「減法原則」**（Subtract Before You Add），清理根目錄近 80 個零散檔案與測試廢棄代碼，將領域稽核與消歧模組封裝進乾淨的核心。
2. **`flashsystem-rag` 的下一步**：必須落實 **「基礎健壯性與領域深化」**，修復致命的去重 OOM 缺陷，擺脫路徑寫死，並吸收 `Knowledge_DB` 經過驗證的跨架構消歧、原廠引述合規與多模態解析能力。
