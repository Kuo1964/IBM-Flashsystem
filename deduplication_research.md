# 知識庫去重機制 (Deduplication) 技術分析報告

本文件已於 2026-12-31 依實測診斷與程式碼修正更新，與現行 [parser.py](file:///Users/johnkuo/IBM_Flashsystem/Knowledge_DB/parser.py) 及 [ingest.py](file:///Users/johnkuo/IBM_Flashsystem/Knowledge_DB/ingest.py) 保持一致。

## 1. 歷史膨脹根因紀錄（已修正）
舊版爬蟲與入庫管線曾發生兩項疊加問題，導致向量庫膨脹至 `2,273,500` 筆（約 16 GB）：
1. **TOC 導覽樹污染（78.2%）**：`extract_clean_page_content()` 轉譯整份 HTML，將 IBM Docs 左側目錄樹的 Markdown 連結清單（共 `1,778,441` 筆含 `>= 3` 個 `](/docs/en/` 連結）一併寫入向量庫。
2. **跨版本去重失效**：舊版 `ingest.py` 將 `url_scope` 納入 MD5 雜湊（`f"{url_scope}::{text}"`），使不同版本（8.5.0～9.2.0）重複的錯誤碼與指令無法跨網頁剔除。

## 2. 現行多層防禦機制（對齊 Storage Scale）
1. **正文區域鎖定 (`parser.py`)**：優先擷取 `<article>`、`<main>`、`#maincontent` / `#content` / `#topic-content`，並移除 `role="navigation"` / `banner` / `contentinfo` 與 IBM Docs 固定頁首頁尾樣板（`strip_ibm_boilerplate()`）。
2. **TOC 導覽垃圾攔截 (`is_toc_nav_chunk`)**：入庫前自動過濾含 `>= 3` 個 `](/docs/en/` 連結或無實質本文的 TOC 外框切片，並丟棄長度 `< 30` 字元的極短碎片。
3. **跨版本正規化 SHA-256 去重 (`compute_chunk_dedup_hash`)**：移除 Markdown 連結 URL、絕對網址、版本號（`7.x`/`8.x`/`9.x`）、多餘空白並轉小寫後計算 SHA-256。跨版本重複內容只保留一份，既有庫清洗時依 `pdf > text > 最新版本 web` 優先保留。
4. **網址層級去重 (`global_visited_urls.json`)**：避免爬蟲重複爬取同一網址。
5. **ChromaDB 內建 ID 去重 (`vector_store.py`)**：每個 Chunk 具唯一 `chunk_id` 防止重複寫入。
