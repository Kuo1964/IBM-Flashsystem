# flashsystem-rag 下一版進化與改善藍圖 (Evolution Plan)

本規劃遵循 **poteto-mode** 核心原則（`principle-fix-root-causes`、`principle-type-system-discipline` 與 `principle-model-the-domain`），針對新建專案 `flashsystem-rag` 提出即刻落地的健壯性修復與下一代架構升級指南。

---

## 1. 緊急與關鍵修復清單 (P0 級)

### 1.1 根除向量去重 OOM 缺陷 (`src/build_vectorstore.py`)
* **根因**：
  目前程式碼每次寫入 batch 都呼叫 `vectorstore._collection.get(include=[])["ids"]`，在海量知識庫下會無謂將數十萬個 ID 載入記憶體。
* **修改方案**：
  ```python
  # 修正前 (嚴禁使用):
  # existing = set(vectorstore._collection.get(include=[])["ids"])

  # 修正後: 僅針對當前 batch 查詢是否存在
  batch_ids = [doc.metadata["id"] for doc in batch_docs]
  existing_records = vectorstore._collection.get(ids=batch_ids, include=[])
  existing_ids = set(existing_records.get("ids", []))

  new_docs = [doc for doc in batch_docs if doc.metadata["id"] not in existing_ids]
  if new_docs:
      vectorstore.add_documents(new_docs)
  ```

### 1.2 消除硬編碼路徑與目錄不一致
* **根因**：
  `app.py`、`main.py` 與 `src/ingest_web.py` 寫死絕對路徑 `/Users/yhkuo/...`，且預設參數指向 768 維舊目錄 `vectorstore`，與 `vectorstore_bge` 衝突。
* **修改方案**：
  建立 `src/config.py`，統一透過相對路徑與環境變數管理：
  ```python
  from pathlib import Path
  import os

  BASE_DIR = Path(__file__).resolve().parent.parent
  CHROMA_DIR = os.getenv("CHROMA_DIR", str(BASE_DIR / "vectorstore_bge"))
  CACHE_DIR = os.getenv("CACHE_DIR", str(BASE_DIR / "cache"))
  EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "BAAI/bge-m3")
  ```

### 1.3 治理靜默異常 (Silent Exceptions)
* **修改方案**：全面檢查 `src/rag_query.py` 與 `src/ingest_web.py`，移除裸 `except Exception: pass`，加入帶上下文的 logger 記錄。

---

## 2. 檢索與推論架構升級 (P1 級)

### 2.1 引入 BM25 + Dense 混合檢索 (Hybrid Search + RRF)
* **現狀**：純語意向量對 IBM FlashSystem 專有錯誤碼（如 `0x840001`、`CBM...`）及 CLI 命令參數檢索精度不足，目前程式碼僅能依靠後綴正則字串過濾補丁。
* **升級方案**：
  在檢索層加入 BM25 稀疏檢索，並透過 Reciprocal Rank Fusion (RRF) 演算法結合 BGE-M3 的稠密向量檢索結果：
  $$\text{RRF Score}(d) = \sum_{m \in M} \frac{1}{k + r_m(d)}$$
  確保硬體代碼與錯誤代碼 100% 精確召回。

### 2.2 淘汰 XML 正則標籤，改用 Pydantic 結構化推論
* **現狀**：以 `<thought>`、`<answer>` 標籤並用 Regex 解析，極易因模型輸出 Markdown 格式抖動而退化失敗。
* **升級方案**：
  改用 Gemini API 的結構化輸出功能（Structured Outputs），定義強型別 Schema：
  ```python
  from pydantic import BaseModel, Field

  class StructuredDiagnosticResponse(BaseModel):
      reasoning_steps: list[str] = Field(description="思維鏈：分析版本、機型與架構限制")
      actionable_advice: str = Field(description="面向儲存工程師的直接操作指示")
      cli_commands: list[str] = Field(default=[], description="可直接複製執行的 svctask 指令")
      verified_sources: list[str] = Field(description="引用的原廠手冊主題或網址")
  ```

---

## 3. 吸收 Knowledge_DB 核心領域資產 (P2 級)

### 3.1 跨架構消歧前置層 (Ambiguity Resolution)
* 移植 `universal_ambiguity_detector.py` 的規則庫至 `src/ambiguity.py`。
* 當用戶輸入包含易混淆主題（如不同版本 Storage Virtualize 之間的 Snapshot 與 Volume Group 差異）時，系統能主動標記提示，避免生成過期或不適用的操作指引。

### 3.2 擴充 PDF 與多模態圖表辨識
* 目前 `flashsystem-rag` 僅爬取文字 HTML，喪失了原廠 PDF 中的控制器跳線圖、燈號狀態表等關鍵視覺資料。
* 建議引進輕量級 PyMuPDF 與 Gemini Vision，將架構圖表與跳線拓撲納入向量庫元資料。

### 3.3 爬蟲狀態持久化升級
* 將 `crawl_state.jsonl` 改為輕量 SQLite 資料庫，確保在多任務或意外斷線時具備交易安全性（ACID），避免狀態檔案損毀。
