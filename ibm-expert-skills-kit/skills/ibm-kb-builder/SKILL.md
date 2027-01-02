---
name: ibm-kb-builder
description: 公開資源探索與多層向量建庫技能：依據產品名稱自動透過 IBM Docs TOC JSON API + Playwright Chrome 並發全量爬蟲、頁內官方 PDF 下載、IBM Search JSON API 探索 Support 公告，並以跨版本指紋去重、每 100 筆原子批次寫入與中斷斷點續傳建立物理隔離的三層知識庫。
---

# IBM 公開資源探索與多層向量建庫 (`ibm-kb-builder`)

本技能負責把「一個 IBM 產品名稱」轉化為**全量覆蓋、跨版去重、支援每 100 筆斷點續傳且物理隔離**的三層企業知識庫。

## 架構紅線：三層物理隔離

1. **第一層（靜態官方主庫）**：IBM Docs 官方全量網頁 + IBM Redbooks & 頁內官方 PDFs → 寫入 `VECTOR_DB_DIR`（ChromaDB）+ `PRIMARY_FTS_SQLITE_PATH`（SQLite FTS5）。
2. **第二層（動態 Support 庫）**：IBM Support 通告、Security Bulletins、Flashes、Release Notes、APAR → 寫入獨立 `SUPPORT_SQLITE_PATH` + `SUPPORT_VECTOR_DB_DIR`。**嚴禁將動態通告混寫入第一層主庫**。
3. **第三層（非官方社群參考庫，選配）**：IBM Community 討論串 → 寫入獨立 `COMMUNITY_SQLITE_PATH` + `COMMUNITY_VECTOR_DB_DIR`，檢索結果強制加註「非官方社群參考」。

## 執行步驟

### 步驟 1：探索並驗證 IBM 公開資料來源（杜絕 404 與摺疊卡片漏抓）
- 閱讀 [references/ibm_source_discovery_guide.md](references/ibm_source_discovery_guide.md) 取得 IBM Docs TOC API、摺疊卡片展開、Redbooks 與 IBM Search JSON API 檢索規範。
- 依據 `product_profile.yaml` 中的 `product.name` 與 `product.aliases`，逐一實測並確認：
  1. **IBM Docs 完整 TOC 清單**：實測官方公開免登入 API `https://1.www.s81c.com/docs/api/v1/toc/<toc_path>?lang=en` 皆回傳 `HTTP 200`（務必使用精準三位版本號與所有硬體機型代號 MTM，並檢查官網預設摺疊的前 8 張以後卡片），依**「由新到舊」**順序寫入 `sources.ibm_docs_toc_paths` 與 `sources.ibm_docs_urls`。
  2. **IBM Redbooks 官方 PDF 清單**：檢索近 3~5 年現行支援版本之 `sg24xxxx` / `redpxxxx` 並下載至 `raw_data/pdfs/`。
  3. **IBM Support 檢索條件**：設定 `sources.support_search_queries`、`sources.support_lookback_years`（預設 5 年）與穩定 `/node/<id>` 種子網址。
  4. **跨版本正規化規則**：依該產品的文件代碼鍵與版本號格式填寫 `crawler.version_normalize_patterns` 與 `crawler.version_key_prefix_regex`。

### 步驟 2：佈建爬蟲、向量化與斷點入庫模組
從範本複製並適配以下核心模組至新專案：
- [templates/embedding_adapter.py.tmpl](templates/embedding_adapter.py.tmpl) → `embedding_adapter.py`（優先 Ollama `nomic-embed-text`，自動回退離線 ONNX 768 維模型）
- [templates/vector_store.py.tmpl](templates/vector_store.py.tmpl) → `vector_store.py`（ChromaDB + SQLite FTS5 BM25 混合檢索）
- [templates/support_store_schema.sql](templates/support_store_schema.sql) → 初始化第二層 `support_kb.sqlite3`
- [templates/web_crawler.py.tmpl](templates/web_crawler.py.tmpl) → `scripts/web_crawler.py`（TOC JSON API + 本機 Chrome Playwright 並發抓取 + 單頁 12 秒超時 + 3 次初始化重試 + WAF 防污染 + 網頁層級跨版去重 + 每 100 頁原子斷點）
- [templates/download_docs_pdfs.py.tmpl](templates/download_docs_pdfs.py.tmpl) → `scripts/download_docs_pdfs.py`（從 `raw_data/web_cache/*.md` 收集所有 IBM Docs 頁內官方 PDF，改用 Playwright Chrome Context 突破 403 下載並 SHA-256 跨版去重）
- [templates/support_crawler.py.tmpl](templates/support_crawler.py.tmpl) → `scripts/support_crawler.py`（直連 IBM Search JSON API 探索近 5 年公告並保留 HTML 表格，僅寫入第二層隔離庫）
- [templates/ingest_pipeline.py.tmpl](templates/ingest_pipeline.py.tmpl) → `ingest.py`（PyMuPDF PDF 解析 + `IncrementalBatchWriter` 每滿 **100 筆**去重切片即寫入並原子落盤斷點 + Chunk 層級跨版本正規化指紋去重）

### 步驟 3：執行全量爬取與增量斷點入庫
1. **爬取全量 IBM Docs 網頁**：`python scripts/web_crawler.py`（支援中斷後無縫續傳；若需強制重爬可加 `--force-recrawl`）。
2. **補齊頁內官方 PDF 手冊**：`python scripts/download_docs_pdfs.py`（下載與主爬蟲解耦，避免失效舊主機阻塞）。
3. **執行靜態主庫斷點批次入庫**：`python ingest.py --mode all --flush-size 100`（依新到舊順序入庫，跨版本重複指令與錯誤碼只留最新版，每 100 筆原子落盤 `manifest.json`、`global_content_hashes.json`、`ingest_checkpoint.json`）。
4. **同步第二層動態 Support 庫**：`python scripts/support_crawler.py`。
5. 若 `sources.enable_vision_parsing: true`：以本機 Ollama `llama3.2-vision` 補齊 PDF 內嵌架構圖表繁體中文摘要。

### 步驟 4：建庫驗收（完成條件）
- `raw_data/web_cache/` 無 403/404 WAF 污染頁，且 `docs_crawl_dedup_state.json` 記錄完整斷點。
- `manifest.json`、`global_content_hashes.json` 與 `ingest_checkpoint.json` 均存在；重跑 `python ingest.py --mode all` 可秒跳過已完成檔案。
- 主庫向量總數 > 0、FTS5 索引可精準查到該產品真實專有名詞或錯誤碼，且第二層 `support_kb.sqlite3` 具備完整公告紀錄。
