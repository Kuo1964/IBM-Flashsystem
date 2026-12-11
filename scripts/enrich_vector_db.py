"""
IBM FlashSystem 向量庫全版本全量補齊與動態並發增量工具 (含 PDF 自動收割與向量入庫)
支援特性：
1. 動態並發調整 (Dynamic Concurrency Governor，依延遲與成功率在 3~8 Workers 間彈性升降)
2. 固定數量批次寫入 (Batch Flush，滿 50 筆 Chunks 立即持久化至 ChromaDB，零資料丟失)
3. 斷點續傳機制 (Graceful Interrupt & Resume，中斷後重啟無縫接續剩餘佇列)
4. PDF 自動收割與入庫 (遇到 PDF 連結自動下載至 raw_data/pdfs/ 並極速向量化寫入 ChromaDB)
5. 全域內容去重 (跨版本內容 Hash 比對，避免向量庫空間浪費)
"""

import os
import sys
import json
import time
import signal
import hashlib
import urllib.parse
from pathlib import Path
from typing import List, Dict, Any, Set
from concurrent.futures import ProcessPoolExecutor, as_completed
import httpx
import fitz

# 徹底停用 ONNXRuntime 遙測，避免在 macOS 多進程退出時觸發 Microsoft Telemetry SIGABRT 崩潰
os.environ["ORT_DISABLE_TELEMETRY"] = "1"
os.environ["CHROMADB_TELEMETRY"] = "0"
try:
    import onnxruntime
    if hasattr(onnxruntime, "disable_telemetry_events"):
        onnxruntime.disable_telemetry_events()
except Exception:
    pass

# 加入專案根目錄至 sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import config
from parser import parse_single_page, create_text_chunks, calculate_file_hash
from vector_store import add_chunks_to_db

# 核心設定參數
MIN_WORKERS: int = 4
MAX_WORKERS: int = 10
INITIAL_WORKERS: int = 8
FLUSH_CHUNK_THRESHOLD: int = 50   # 每累積 50 筆 Chunks 即刻 Flush 至 ChromaDB
MAX_PAGES_PER_RUN: int = 30000    # 單次執行上限 (覆蓋剩餘全量佇列)

# 狀態與儲存路徑
STATE_DIR: Path = config.RAW_DATA_DIR
ENRICH_STATE_FILE: Path = STATE_DIR / "enrichment_state.json"
GLOBAL_HASHES_FILE: Path = STATE_DIR / "global_content_hashes.json"
MANIFEST_FILE: Path = config.LOCAL_DATA_DIR / "manifest.json"
PDF_DIR: Path = config.RAW_PDF_DIR
PDF_DIR.mkdir(parents=True, exist_ok=True)

# 本次補齊之目標版本基礎網址
BASE_TARGET_URLS: List[str] = [
    # SAN Volume Controller (SVC) 全系列
    "https://www.ibm.com/docs/en/sanvolumecontroller",
    "https://www.ibm.com/docs/en/sanvolumecontroller/9.2.0",
    "https://www.ibm.com/docs/en/sanvolumecontroller/9.1.3",
    "https://www.ibm.com/docs/en/sanvolumecontroller/9.1.2",
    "https://www.ibm.com/docs/en/sanvolumecontroller/9.1.1",
    "https://www.ibm.com/docs/en/sanvolumecontroller/9.1.0",
    "https://www.ibm.com/docs/en/sanvolumecontroller/8.7.0",
    "https://www.ibm.com/docs/en/sanvolumecontroller/8.6.0",
    "https://www.ibm.com/docs/en/sanvolumecontroller/8.5.0",
    "https://www.ibm.com/docs/en/sanvolumecontroller/8.4.0",
    # 9.2.0 全系列
    "https://www.ibm.com/docs/en/flashsystem-5x00/9.2.0",
    "https://www.ibm.com/docs/en/flashsystem-7x00/9.2.0",
    "https://www.ibm.com/docs/en/flashsystem-9x00/9.2.0",
    # FS5000 8.4.0
    "https://www.ibm.com/docs/en/flashsystem-5x00/8.4.0",
    # 9.1.x 殘缺版本深層補齊
    "https://www.ibm.com/docs/en/flashsystem-5x00/9.1.3",
    "https://www.ibm.com/docs/en/flashsystem-5x00/9.1.2",
    "https://www.ibm.com/docs/en/flashsystem-5x00/9.1.1",
    "https://www.ibm.com/docs/en/flashsystem-7x00/9.1.3",
    "https://www.ibm.com/docs/en/flashsystem-7x00/9.1.2",
]


def _worker_task(url: str) -> Dict[str, Any]:
    """多進程 Worker 執行包裝函式"""
    t0 = time.time()
    try:
        res = parse_single_page(url)
        elapsed = time.time() - t0
        res["elapsed"] = elapsed
        return res
    except Exception as e:
        elapsed = time.time() - t0
        return {"url": url, "error": str(e), "chunks": [], "links": [], "pdf_links": [], "elapsed": elapsed}


def parse_pdf_fast(pdf_path: Path) -> List[Dict[str, Any]]:
    """極速純文字提取與切片：0.5秒內提取整本手冊全文與料號對照表"""
    pdf_name = pdf_path.stem
    text_chunks: List[Dict[str, Any]] = []
    
    try:
        with fitz.open(pdf_path) as doc:
            for page_num in range(len(doc)):
                try:
                    page = doc[page_num]
                    actual_page = page_num + 1
                    try:
                        page_text = page.get_text("text", flags=fitz.TEXTFLAGS_SEARCH)
                    except Exception:
                        page_text = page.get_text("text")

                    if page_text and page_text.strip():
                        page_chunks = create_text_chunks(page_text, source_name=pdf_name, page_num=actual_page)
                        text_chunks.extend(page_chunks)
                except Exception:
                    continue
    except Exception as e:
        print(f"  ❌ 解析 PDF 失敗 ({pdf_path.name}): {e}")
        
    return text_chunks


class EnrichmentManager:
    """管理動態並發、即時 Batch Flush、PDF 自動導入與中斷續傳的主控器"""

    def __init__(self, reset_state: bool = False):
        self.visited_urls: Set[str] = set()
        self.url_queue: List[str] = []
        self.downloaded_pdfs: Set[str] = set()
        self.global_hashes: Set[str] = set()
        self.manifest: Dict[str, Any] = {}
        
        self.current_workers: int = INITIAL_WORKERS
        self.chunk_buffer: List[Dict[str, Any]] = []
        self.pages_processed: int = 0
        self.total_chunks_written: int = 0
        self.total_pdfs_processed: int = 0
        self.consecutive_successes: int = 0
        self.is_running: bool = True

        self._load_state(reset_state=reset_state)
        self._setup_signals()

    def _setup_signals(self) -> None:
        """註冊優雅終止信號 (SIGINT / SIGTERM)"""
        signal.signal(signal.SIGINT, self._handle_exit)
        signal.signal(signal.SIGTERM, self._handle_exit)

    def _handle_exit(self, signum: int, frame: Any) -> None:
        """捕獲中斷信號，立即 Flush 緩衝區並保存狀態"""
        print("\n\n⚠️ 收到中斷信號 (Ctrl+C 或 SIGTERM)，正在安全持久化當前進度...")
        self.is_running = False
        self.flush_buffer(force=True)
        self._save_state()
        print("✅ 進度已安全儲存！隨時可重新執行本程式繼續未完成的佇列。")
        sys.exit(0)

    def _load_state(self, reset_state: bool = False) -> None:
        """載入斷點續傳狀態與全域 Hash"""
        if GLOBAL_HASHES_FILE.exists():
            try:
                with open(GLOBAL_HASHES_FILE, "r", encoding="utf-8") as f:
                    self.global_hashes = set(json.load(f))
                print(f"📦 已載入全域去重 Hash 庫: {len(self.global_hashes):,} 筆")
            except Exception as e:
                print(f"⚠️ 載入全域 Hash 庫失敗: {e}")

        if MANIFEST_FILE.exists():
            try:
                with open(MANIFEST_FILE, "r", encoding="utf-8") as f:
                    self.manifest = json.load(f)
            except Exception:
                self.manifest = {}

        if ENRICH_STATE_FILE.exists() and not reset_state:
            try:
                with open(ENRICH_STATE_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    self.visited_urls = set(data.get("visited_urls", []))
                    self.url_queue = data.get("url_queue", [])
                    self.downloaded_pdfs = set(data.get("downloaded_pdfs", []))
                    self.total_chunks_written = data.get("total_chunks_written", 0)
                    self.total_pdfs_processed = data.get("total_pdfs_processed", 0)
                    self.pages_processed = data.get("pages_processed", 0)
                print(f"🔄 偵測到斷點續傳進度！已完成頁面: {self.pages_processed}, 已處理 PDF: {self.total_pdfs_processed}, 待處理佇列: {len(self.url_queue)}")
            except Exception as e:
                print(f"⚠️ 讀取斷點狀態失敗，重新建立: {e}")

        # 若佇列為空，注入缺漏目標入口與 PDF 下載專區
        if not self.url_queue:
            print("🌱 初始化目標種子清單 (含 PDF 下載專區)...")
            # 優先注入 PDF 下載專區頁面
            for base in BASE_TARGET_URLS:
                pdf_topic_url = f"{base.rstrip('/')}?topic=download-pdf"
                if pdf_topic_url not in self.visited_urls and pdf_topic_url not in self.url_queue:
                    self.url_queue.append(pdf_topic_url)

            # 注入標準章節入口頁面
            for base in BASE_TARGET_URLS:
                if base not in self.visited_urls and base not in self.url_queue:
                    self.url_queue.append(base)

            print(f"✨ 已注入 {len(self.url_queue)} 個補齊目標入口與專區網址")

    def _save_state(self) -> None:
        """持久化當前進度與佇列至磁碟"""
        state_data = {
            "visited_urls": list(self.visited_urls),
            "url_queue": self.url_queue,
            "downloaded_pdfs": list(self.downloaded_pdfs),
            "total_chunks_written": self.total_chunks_written,
            "total_pdfs_processed": self.total_pdfs_processed,
            "pages_processed": self.pages_processed,
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S")
        }
        try:
            with open(ENRICH_STATE_FILE, "w", encoding="utf-8") as f:
                json.dump(state_data, f, ensure_ascii=False, indent=2)
            with open(GLOBAL_HASHES_FILE, "w", encoding="utf-8") as f:
                json.dump(list(self.global_hashes), f)
            with open(MANIFEST_FILE, "w", encoding="utf-8") as f:
                json.dump(self.manifest, f, indent=4)
        except Exception as e:
            print(f"❌ 儲存狀態失敗: {e}")

    def flush_buffer(self, force: bool = False) -> None:
        """檢查或強制將緩衝區內的 Chunks 寫入 ChromaDB 向量庫"""
        if not self.chunk_buffer:
            return

        if len(self.chunk_buffer) >= FLUSH_CHUNK_THRESHOLD or force:
            chunks_to_write = list(self.chunk_buffer)
            self.chunk_buffer.clear()
            
            t0 = time.time()
            try:
                add_chunks_to_db(chunks_to_write)
                self.total_chunks_written += len(chunks_to_write)
                write_elapsed = time.time() - t0
                print(f"  💾 [批次寫入] 成功寫入 {len(chunks_to_write)} 筆 Chunks 至 ChromaDB (耗時 {write_elapsed:.2f}s | 累計總寫入: {self.total_chunks_written:,})")
                self._save_state()
            except Exception as e:
                print(f"  ❌ 向量庫批次寫入失敗: {e}")
                self.chunk_buffer = chunks_to_write + self.chunk_buffer

    def handle_pdf_download_and_ingest(self, pdf_url: str) -> None:
        """下載發現的 PDF 文件並直接切片寫入向量資料庫"""
        clean_url = pdf_url.split("?")[0].split("#")[0]
        if clean_url in self.downloaded_pdfs:
            return

        # 產生標準化 PDF 檔名
        raw_name = clean_url.rstrip("/").split("/")[-1]
        if not raw_name.lower().endswith(".pdf"):
            raw_name += ".pdf"
        
        # 標註版本或前綴以防同名覆蓋
        parsed_path = urllib.parse.urlparse(clean_url).path
        prefix = ""
        for seg in parsed_path.split("/"):
            if any(k in seg for k in ["9.", "8.", "sanvolumecontroller", "flashsystem"]):
                prefix += f"{seg}_"
        filename = f"{prefix}{raw_name}".replace("__", "_")
        pdf_path = PDF_DIR / filename

        print(f"\n  📥 [發現 PDF 手冊] 正在下載: {clean_url} -> {filename} ...")
        self.downloaded_pdfs.add(clean_url)

        # 執行下載 (若本地已有同名檔案且有效則跳過下載)
        downloaded = False
        if pdf_path.exists() and pdf_path.stat().st_size > 10240:
            downloaded = True
        else:
            try:
                headers = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"}
                with httpx.Client(follow_redirects=True, timeout=60.0) as client:
                    resp = client.get(clean_url, headers=headers)
                    if resp.status_code == 200 and resp.content.startswith(b"%PDF"):
                        with open(pdf_path, "wb") as f:
                            f.write(resp.content)
                        downloaded = True
                        print(f"  ✅ [下載成功] {filename} (大小: {len(resp.content)/(1024*1024):.2f} MB)")
                    else:
                        print(f"  ⚠️ 下載響應非 PDF 或狀態碼異常 ({resp.status_code})")
            except Exception as e:
                print(f"  ❌ 下載 PDF 失敗: {e}")

        # 若下載成功，極速解析並切片導入向量資料庫
        if downloaded and pdf_path.exists():
            file_hash = calculate_file_hash(pdf_path)
            stem = pdf_path.stem
            
            # 若 Manifest 已存在相同 Hash 則略過
            if self.manifest.get(stem, {}).get("hash") == file_hash:
                print(f"  ⏩ 手冊已存在於知識庫，跳過重複導入 ({stem})")
                return

            print(f"  ⚙️ [向量化導入] 正在極速切片手冊: {filename} ...", end=" ", flush=True)
            t0 = time.time()
            chunks = parse_pdf_fast(pdf_path)
            if chunks:
                # 篩選去重 Chunks
                unique_pdf_chunks = []
                for c in chunks:
                    text = c.get("text", "")
                    h = hashlib.md5(text.encode()).hexdigest()
                    if h not in self.global_hashes:
                        self.global_hashes.add(h)
                        unique_pdf_chunks.append(c)

                if unique_pdf_chunks:
                    add_chunks_to_db(unique_pdf_chunks)
                    self.total_chunks_written += len(unique_pdf_chunks)
                
                self.manifest[stem] = {
                    "type": "pdf",
                    "filename": filename,
                    "url": clean_url,
                    "hash": file_hash,
                    "chunks_count": len(chunks),
                    "unique_chunks_count": len(unique_pdf_chunks)
                }
                self.total_pdfs_processed += 1
                cost = time.time() - t0
                print(f"✅ 入庫成功！寫入 {len(unique_pdf_chunks)}/{len(chunks)} 筆 Chunks (耗時 {cost:.2f}s)")
                self._save_state()

    def adjust_workers(self, batch_success_rate: float, avg_latency: float) -> None:
        """依據最近批次表現動態調整並發 Worker 數量 (配合 Turbo 模式延遲閾值)"""
        old_workers = self.current_workers
        if batch_success_rate < 0.8 or avg_latency > 20.0:
            self.current_workers = max(MIN_WORKERS, self.current_workers - 2)
            self.consecutive_successes = 0
            if old_workers != self.current_workers:
                print(f"  🔻 [動態調速] 延遲上升或有錯誤 ({avg_latency:.1f}s)，Worker 降為 {self.current_workers} 並短暫冷卻 3s")
                time.sleep(3.0)
        elif batch_success_rate >= 0.95 and avg_latency < 8.0:
            self.consecutive_successes += 1
            if self.consecutive_successes >= 2:
                self.current_workers = min(MAX_WORKERS, self.current_workers + 1)
                self.consecutive_successes = 0
                if old_workers != self.current_workers:
                    print(f"  🚀 [動態調速] 連線迅速穩定 ({avg_latency:.1f}s)，Worker 擴增為 {self.current_workers}")
        else:
            self.consecutive_successes = 0

    def run(self, max_pages: int = MAX_PAGES_PER_RUN) -> None:
        """執行核心排程迴圈"""
        print("=" * 70)
        print("🚀 啟動 IBM FlashSystem / SVC 全版本向量庫智慧補齊引擎 (含 PDF 自動入庫)")
        print(f"⚙️ 初始並發: {self.current_workers} Workers (動態範圍 {MIN_WORKERS}~{MAX_WORKERS})")
        print(f"💾 寫入閾值: 每 {FLUSH_CHUNK_THRESHOLD} 筆 Chunks 自動持久化")
        print(f"🎯 待處理佇列: {len(self.url_queue)} 個網址 | 已完成手冊: {self.total_pdfs_processed} 部")
        print("=" * 70)

        target_pages = self.pages_processed + max_pages
        while self.is_running and self.url_queue and self.pages_processed < target_pages:
            batch_urls: List[str] = []
            while self.url_queue and len(batch_urls) < self.current_workers:
                u = self.url_queue.pop(0)
                if u not in self.visited_urls:
                    batch_urls.append(u)
                    self.visited_urls.add(u)

            if not batch_urls:
                continue

            print(f"\n⚡ 派發本批 {len(batch_urls)} 個網址 (並發數: {self.current_workers} | 剩餘佇列: {len(self.url_queue)})...")

            batch_results = []
            batch_success = 0
            latencies = []
            batch_discovered_pdfs: List[str] = []

            with ProcessPoolExecutor(max_workers=self.current_workers) as executor:
                futures = {executor.submit(_worker_task, url): url for url in batch_urls}
                for future in as_completed(futures):
                    url = futures[future]
                    try:
                        res = future.result()
                        batch_results.append(res)
                        latencies.append(res.get("elapsed", 0.0))
                        
                        if res.get("error"):
                            print(f"  ❌ 抓取失敗: {url[:65]} -> {res['error']}")
                        else:
                            batch_success += 1
                            chunks = res.get("chunks", [])
                            links = res.get("links", [])
                            pdf_links = res.get("pdf_links", [])
                            if pdf_links:
                                batch_discovered_pdfs.extend(pdf_links)

                            unique_chunks = []
                            for c in chunks:
                                text = c.get("text", "")
                                h = hashlib.md5(text.encode()).hexdigest()
                                if h not in self.global_hashes:
                                    self.global_hashes.add(h)
                                    unique_chunks.append(c)

                            if unique_chunks:
                                self.chunk_buffer.extend(unique_chunks)
                                source_name = unique_chunks[0]["metadata"]["source"]
                                self.manifest[source_name] = {
                                    "type": "web",
                                    "url": url,
                                    "chunks": len(unique_chunks)
                                }

                            new_links_count = 0
                            for link in links:
                                if link not in self.visited_urls and link not in self.url_queue:
                                    self.url_queue.append(link)
                                    new_links_count += 1

                            pdf_info = f" | 發現 PDF +{len(pdf_links)}" if pdf_links else ""
                            print(f"  ✅ [完成] {url[:60]}... | 產出 {len(unique_chunks)}/{len(chunks)} Chunks | 新連結 +{new_links_count}{pdf_info} | 耗時 {res.get('elapsed', 0.0):.1f}s")

                        self.pages_processed += 1

                    except Exception as e:
                        print(f"  ❌ 處理過程異常: {url} -> {e}")

            # 處理本批發現的所有 PDF 下載與向量入庫
            for pdf_url in set(batch_discovered_pdfs):
                self.handle_pdf_download_and_ingest(pdf_url)

            # 批次完成後 Flush 緩衝區並儲存狀態
            self.flush_buffer(force=False)
            self._save_state()

            # 動態並發調整
            if batch_urls:
                success_rate = batch_success / len(batch_urls)
                avg_lat = sum(latencies) / len(latencies) if latencies else 0.0
                self.adjust_workers(success_rate, avg_lat)

        self.flush_buffer(force=True)
        self._save_state()
        print("\n" + "=" * 70)
        print(f"🎉 補齊作業執行完畢！共處理 {self.pages_processed} 個頁面，入庫 {self.total_pdfs_processed} 本手冊，累計新增寫入 {self.total_chunks_written:,} 筆 Chunks。")
        print("=" * 70)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="IBM FlashSystem 向量庫補齊工具 (含 PDF 自動收割)")
    parser.add_argument("--max-pages", type=int, default=MAX_PAGES_PER_RUN, help="本次最大處理頁面數")
    parser.add_argument("--reset-state", action="store_true", help="重置斷點狀態並從頭開始")
    args = parser.parse_args()

    manager = EnrichmentManager(reset_state=args.reset_state)
    manager.run(max_pages=args.max_pages)
