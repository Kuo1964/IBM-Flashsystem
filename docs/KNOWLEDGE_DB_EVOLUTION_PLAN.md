# Knowledge_DB 下一版進化與重構藍圖 (Evolution Plan)

本規劃遵循 **poteto-mode** 核心原則（`principle-subtract-before-you-add`、`principle-model-the-domain` 與 `principle-boundary-discipline`），旨在將本機專案從「累積深厚但結構臃腫的研發工作區」蛻變為「模組化、高可靠且易於持續部署的企業級儲存知識庫」。

---

## 1. 當前痛點與技術債審查

1. **目錄結構平鋪且雜亂**：
   - 根目錄包含近 100 個檔案，散落了 12 個臨時 `test_db_*.py`、多個 `patch_*.py`、`test_selenium*.py` 等一次性測試腳本。
   - 殘留大量超大型日誌檔案（如 `db_trace.log` 高達 384MB、`cloudflared.log` 17MB），佔用儲存並干擾檢索。
2. **核心職責耦合嚴重**：
   - `rag_core.py` (40KB) 與 `vector_store.py` (34KB) 承擔過多職責，將嵌入轉換、快取、Prompt 組裝、LLM 調用與安全稽核混雜於同一檔案。
3. **介面與通訊冗餘**：
   - 同時維護 Flask Web (`web_app.py`)、CLI (`cli.py`)、MCP 伺服器 (`mcp_server.py`) 與 Cloudflare Tunnel 腳本，維護成本過高。

---

## 2. 下一版改進核心措施

### 第一階段：減法重構 (Subtract Before You Add)
在新增任何功能前，先進行工作區淨化：
1. **清理歷史大檔與日誌**：
   - 將 `db_trace.log`、`cloudflared.log`、`trace.log` 移出版本控制，並於 `.gitignore` 明確封鎖 `*.log` 與 `.scratch`。
2. **歸檔一次性測試與 Patch 腳本**：
   - 建立 `legacy_scripts/` 或 `tests/archive/`，將 `test_db_*.py`、`patch_*.py`、`clean_db*.py` 統一歸檔，保持根目錄或核心目錄清爽。
3. **標準化封裝目錄結構**：
   ```text
   Knowledge_DB/
   ├── src/
   │   ├── core/           # 領域核心 (ambiguity, grounding, domain models)
   │   ├── retrieval/      # 向量儲存、BM25 混合檢索器
   │   ├── ingestion/      # PDF、圖表 (Vision)、線上網頁解析
   │   └── api/            # 統一 API 服務 (FastAPI / Gradio)
   ├── tests/              # 正式單元測試與回歸測試
   ├── docs/               # 架構規範與變更紀錄
   └── config.py           # 統一環境變數與設定入口
   ```

### 第二階段：吸收新建專案 (`flashsystem-rag`) 的工程優點
1. **導入現代化 Embedding 與多語言模型**：
   - 評估全面對齊 BGE-M3 (1024-dim)，統一跨系統的向量維度，提升繁中與多語言儲存專業術語的表徵能力。
2. **引進結構化兩階段推論流程 (Reasoning + Solution)**：
   - 借鏡 `flashsystem-rag` 的思維鏈優點，但淘汰其脆弱的 XML 正則解析，改以 Pydantic 原生結構化輸出：
     ```python
     class FlashSystemDiagnosis(BaseModel):
         intent_type: str = Field(description="架構意圖（如 HA / Snapshot / GUI / CLI）")
         ambiguity_check: str = Field(description="是否有跨版本或跨機型衝突")
         cited_manuals: list[str] = Field(description="原廠手冊精確章節與出處")
         solution_steps: list[str] = Field(description="具體執行步驟或 CLI 指令")
     ```
3. **標準化爬蟲狀態機**：
   - 整合 `flashsystem-rag` 的 Web 爬蟲機制，並將狀態儲存改為輕量級 SQLite，取代零散的網頁下載腳本。

### 第三階段：固化 Storage 領域資產 (Encode Lessons in Structure)
1. **固化 `universal_ambiguity_detector.py` 為正式前置攔截器**：
   - 所有檢索查詢必須先通過消歧層，若遇到例如 `HyperSwap` 關鍵字，自動注入提示要求指定 Classic 或 Policy-based，杜絕架構混淆。
2. **多模態圖表查詢管線化**：
   - 將 `fs9600_fc_interleaved_cabling.png` 等圖表資料結構化，建立「硬體型號 + 擴充埠類型」的專屬檢索索引，當使用者詢問接線或控制器配置時直接輸出圖文說明。
