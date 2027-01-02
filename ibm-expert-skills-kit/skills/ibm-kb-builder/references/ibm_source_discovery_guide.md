# IBM 公開技術資源探索實戰指引

本文件提供 Agent 在「只拿到一個 IBM 產品名稱」時，快速定位並實測驗證四大官方與社群公開資源的標準作業程序（SOP），避免 403 阻擋、兩位版本 404 與摺疊卡片漏抓。

## 1. IBM Docs（官方動態技術文件 — TOC JSON API 優先）

- **重要實戰發現**：
  - 直接用 `httpx` / `curl` 抓取 `https://www.ibm.com/docs/en/...` 會被邊緣 WAF 檢驗 TLS 指紋與自動化特徵而回傳 `403 Forbidden`。
  - IBM Docs 實際提供公開免登入的 **TOC JSON API**：
    `https://1.www.s81c.com/docs/api/v1/toc/<toc_path>?lang=en`
  - 取得完整章節樹後，應於單一 Playwright 本機 Chrome（`channel="chrome"`, `playwright-stealth`）工作階段內，透過 `page.evaluate` 以 `Promise.all` 並發呼叫同源內容 API：
    `/docs/api/v1/content/<encoded_href>?parsebody=true&lang=en`
    即可直接拿到乾淨解析好的 `<article>` HTML，速度較逐頁渲染快 50 倍以上且 0 筆 403 污染。
- **防漏抓檢查清單（必做）**：
  1. **精準三位版本號**：IBM Docs 經常不接受兩位版本（如 `/5.2` 回傳自訂 404），必須實測並確認三位版本號（如 `/5.2.3`）回傳 `HTTP 200`。
  2. **展開官網摺疊卡片與硬體 MTM**：IBM Docs 產品落地頁預設僅顯示前 8 張版本或機型卡片，務必展開「Show more」或檢查所有軟體系列與硬體機型代號（MTM，例如 `xxxx-xxx`），確保無遺漏。
  3. **由新到舊嚴格排序**：將所有實測 `HTTP 200` 的 TOC 路徑依版本「**由新到舊**」寫入 `product_profile.yaml` 的 `sources.ibm_docs_toc_paths`，讓後續跨版本正規化指紋去重永遠保留最新版。
  4. **穩定性防呆**：瀏覽器內 `fetch` 必須加 `AbortSignal.timeout(12000)`；初始化 `page.goto` 加 3 次重試（`timeout=45000`）；排除已知失效舊主機（`publibfp.boulder.ibm.com`、`public.dhe.ibm.com`、`ibmdocs-test.dcs.ibm.com`）。

## 2. IBM Redbooks 與 IBM Docs 頁內官方 PDF

- **IBM Redbooks**：
  - 網域規則：`https://www.redbooks.ibm.com/abstracts/sg24xxxx.html`（PDF 直連多為 `https://www.redbooks.ibm.com/redbooks/pdfs/sg24xxxx.pdf` 或 `redpXXXX.pdf`）。
  - 搜尋語法：`site:redbooks.ibm.com "<product_name>" filetype:pdf`。
  - 優先挑選出版年份近 3~5 年或對應 `min_supported_version` 以上之現行版本。
- **IBM Docs 頁內官方核心手冊 PDF**：
  - 許多產品的 Administration / Command Reference / Problem Determination PDF 內嵌於 `www.ibm.com/docs/en/.../pdf/...`，同樣受 WAF 限制，純 `httpx` 下載容易失敗。
  - 必須將 PDF 下載從主爬蟲迴圈解耦，透過 `scripts/download_docs_pdfs.py` 掃描 `raw_data/web_cache/*.md`，於 Playwright Chrome 工作階段以 `context.request.get()` 下載，並依檔案 SHA-256 跨版本去重。

## 3. IBM Support / Security Bulletins / Flashes / APAR（第二層動態庫）

- **實戰架構**：
  - 舊語意化 slug 網址常回傳 `404`，IBM Support 已全面改採穩定 `/node/<id>` 路徑。
  - 靜態列舉種子頁覆蓋率不足，應透過 `scripts/support_crawler.py` 直連 **IBM Search JSON API**：
    `https://www-api.ibm.com/search/api/v1/ibmcom/appid/dblue/responseFormat/json`
  - 自動依 `product_profile.yaml` 中的 `support_search_queries`、`support_lookback_years`（預設 5 年）與 `min_supported_version` 探索 Security Bulletins、Flashes、Alerts、Release Notes 與 APAR。
- **抓取禮儀與隔離原則**：
  - 遵守合理請求間隔與隨機抖動；嚴禁繞過登入牆或 CAPTCHA。
  - 保留 HTML 表格轉 Markdown，僅寫入獨立第二層 `support_kb.sqlite3`，絕不污染第一層主向量庫。

## 4. IBM Community（第三層非官方參考庫）

- **網域規則**：`https://community.ibm.com/...`
- **隔離原則**：社群文章僅存於獨立的 `community_qa.sqlite3` 與 `community_vector_db`，檢索與回答時強制標註 `[非官方社群參考: ...]`，不可覆蓋官方手冊結論。
