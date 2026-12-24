"""
IBM FlashSystem Community（Higher Logic）討論區爬蟲與斷點增量同步管線
特色：
1. 透過 digestviewer?communitykey=...&page=N 免登入直連抓取全部 71 頁（~709 筆討論串）。
2. 精準解析 .MessageListContainer li[id]，分離原發問、Best Answer（.best-answer-badge）、
   IBM 員工/IBM Champions 參與標記與完整回覆串。
3. 獨立檔案鎖、斷點續傳、thread_id/content_hash 去重與每 100 筆 WAL 強制刷盤。
"""

from __future__ import annotations

import hashlib
import random
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

import config
from community_store import CommunityStore, CommunityThread, get_community_store
from support_crawler import DEFAULT_USER_AGENT
from support_sync import _acquire_sync_lock

DEFAULT_FLASHSYSTEM_COMMUNITY_KEY = "259eb30e-f20d-4433-aa35-ff2bc9bf625f"
DEFAULT_RELATED_COMMUNITY_KEYS: Tuple[str, ...] = (
    "2437e98f-10ca-4898-ae8c-c7f0d6e42e59",  # IBM Storage Defender（Safeguarded Copy / 資安備援整合）
)
DEFAULT_DIGESTVIEWER_BASE = "https://community.ibm.com/community/user/groups/community-home/digestviewer"
DEFAULT_SITEMAP_INDEX_URL = "https://community.ibm.com/sitemap.xml"

# 跨群組發掘專用關鍵字（僅收錄明確提及 FlashSystem / Storage Virtualize / SVC 生態系之討論）
CROSS_GROUP_KEYWORD_PATTERN = re.compile(
    r"(flashsystem|storage[-_ ]?virtualize|spectrum[-_ ]?virtualize|san[-_ ]?volume[-_ ]?controller"
    r"|storwize|v7000|v5000|v3700|v5100|fs5\d{3}|fs7\d{3}|fs9\d{3}|fs-?c[23]00|fcm[345]"
    r"|pbha|hyperswap|safeguarded[-_ ]?copy|flashcopy|storage[-_ ]?insights|spectrum[-_ ]?control"
    r"|mdisk|vdisk|lsarray|lsvdisk|mkvdisk|svapar)",
    re.IGNORECASE,
)

_POSTED_DATE_PATTERN = re.compile(r"Posted\s+(\d{2}/\d{2}/\d{2,4})", re.IGNORECASE)
_UI_NOISE_PATTERNS = (
    re.compile(r"\bOptions\s+Dropdown\b", re.IGNORECASE),
    re.compile(r"\bReply\s+to\s+Group\b", re.IGNORECASE),
    re.compile(r"\bReply\s+to\s+Sender\b", re.IGNORECASE),
    re.compile(r"\bMark\s+as\s+Best\s+Answer\b", re.IGNORECASE),
)


def derive_thread_id(url: str) -> str:
    """依正規化討論網址（不含 query 與 anchor）產生穩定唯一 thread_id。"""
    parsed = urlparse(url.split("#", 1)[0].strip())
    canonical = f"{parsed.netloc.lower()}{parsed.path.rstrip('/').lower()}"
    return f"comm-{hashlib.sha1(canonical.encode('utf-8')).hexdigest()[:16]}"


def normalize_posted_date(raw_text: str) -> str:
    """將 Higher Logic 的 MM/DD/YY 或 MM/DD/YYYY 日期正規化為 YYYY-MM-DD。"""
    m = _POSTED_DATE_PATTERN.search(raw_text or "")
    if not m:
        return ""
    raw = m.group(1)
    for fmt in ("%m/%d/%y", "%m/%d/%Y"):
        try:
            return datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return ""


def parse_discussion_list_html(html: str, base_url: str = DEFAULT_DIGESTVIEWER_BASE) -> Tuple[List[str], int]:
    """
    從 digestviewer 分頁 HTML 擷取該頁所有討論串網址與偵測到的最大頁數。
    自動排除帶 ?hlmlt= 等側邊推薦參數之連結。
    """
    soup = BeautifulSoup(html, "html.parser")
    seen: set[str] = set()
    urls: List[str] = []

    for a_tag in soup.find_all("a", href=True):
        href = str(a_tag["href"]).strip()
        if "/community/user/discussion/" not in href:
            continue
        if "hlmlt=" in href:
            continue
        full_url = urljoin(base_url, href).split("#", 1)[0].split("?", 1)[0].strip()
        if full_url not in seen:
            seen.add(full_url)
            urls.append(full_url)

    page_nums = [int(m) for m in re.findall(r"[?&]page=(\d+)", html)]
    max_page = max(page_nums) if page_nums else 1
    return urls, max_page


def _clean_post_text(raw: str) -> str:
    text = raw or ""
    for pat in _UI_NOISE_PATTERNS:
        text = pat.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


def parse_discussion_thread_html(
    html: str,
    url: str,
    community_key: str = DEFAULT_FLASHSYSTEM_COMMUNITY_KEY,
) -> CommunityThread:
    """
    解析單篇 IBM Community（Higher Logic）討論串 HTML，
    精準分離標題、原發問、Best Answer、IBM 成員參與標記與所有回覆。
    """
    soup = BeautifulSoup(html, "html.parser")
    title = ""
    # Higher Logic 頁面中 <h1> 往往是群組名稱（如 "IBM FlashSystem"），
    # 真實討論串標題位於 <title> 左半邊或 .MessageListContainer 的第一個 <h2>。
    if soup.title and soup.title.string:
        cand = soup.title.string.split("|", 1)[0].strip()
        if len(cand) >= 6:
            title = cand
    if not title:
        h2 = soup.select_one(".MessageListContainer h2, main h2, h2")
        if h2 and h2.get_text(strip=True):
            title = h2.get_text(" ", strip=True)
    if not title:
        h1 = soup.find("h1")
        if h1 and h1.get_text(strip=True):
            title = h1.get_text(" ", strip=True)

    for noisy in soup(["script", "style", "noscript"]):
        noisy.decompose()

    container = soup.select_one(".MessageListContainer") or soup.find("main") or soup
    items = container.select("li[id]") if container else []
    if not items and container:
        items = container.select("li.depth0, li.depth1, li.depth2, div.list-group-item")

    question_body = ""
    posted_date = ""
    last_activity_date = ""
    best_answer_body = ""
    has_best_answer = False
    has_ibm_reply = False
    replies: List[Dict[str, Any]] = []

    for idx, item in enumerate(items):
        is_best = bool(item.select_one(".best-answer-badge"))
        raw_full = item.get_text(" ", strip=True)
        item_date = normalize_posted_date(raw_full)
        if item_date:
            if not posted_date:
                posted_date = item_date
            if not last_activity_date or item_date > last_activity_date:
                last_activity_date = item_date

        # 擷取作者與 IBM 成員標記
        author = ""
        author_el = item.select_one("a[href*='profile'], .ByLine a, .user-name, [class*='Author']")
        if author_el:
            author = author_el.get_text(" ", strip=True)[:80]
        byline_el = item.select_one(".ByLine, [class*='byline'], [class*='signature']")
        byline_blob = (byline_el.get_text(" ", strip=True) if byline_el else raw_full[:260]).lower()
        is_ibm = any(k in byline_blob for k in ("ibm champion", "ibm employee", "ibmer", "ibm storage", "ibm "))

        # 擷取正文（優先找 Higher Logic 內文容器，否則退回清理後段落文字）
        body_el = item.select_one(
            ".MessageContent, .message-body, [class*='MessageBody'], [class*='ContentBody'], .digest-body"
        )
        if body_el:
            body_text = _clean_post_text(body_el.get_text(" ", strip=True))
        else:
            # 去除開頭的序號標題與 Posted 日期列
            body_text = _clean_post_text(re.sub(r"^.*?(?:Options\s+Dropdown|Reply)\s*", "", raw_full, count=1))
            if len(body_text) < 20:
                body_text = _clean_post_text(raw_full)

        if idx == 0:
            question_body = body_text[:4000]
            if not title:
                h_el = item.find(["h1", "h2", "h3", "h4"])
                if h_el:
                    title = h_el.get_text(" ", strip=True)
        else:
            if is_ibm:
                has_ibm_reply = True
            if is_best:
                has_best_answer = True
                best_answer_body = body_text[:3000]
            replies.append(
                {
                    "author": author or "Community Member",
                    "posted_date": item_date,
                    "is_best_answer": is_best,
                    "is_ibm": is_ibm,
                    "body": body_text[:2000],
                }
            )

    if not question_body:
        question_body = _clean_post_text(container.get_text(" ", strip=True))[:3000]

    return CommunityThread(
        thread_id=derive_thread_id(url),
        title=title or url,
        url=url.split("#", 1)[0].strip(),
        community_key=community_key,
        posted_date=posted_date,
        last_activity_date=last_activity_date or posted_date,
        reply_count=len(replies),
        has_best_answer=has_best_answer,
        has_ibm_reply=has_ibm_reply,
        question_body=question_body,
        best_answer_body=best_answer_body,
        replies=replies,
    )


class IBMCommunityCrawler:
    """IBM FlashSystem Community 禮貌限速爬蟲。"""

    def __init__(
        self,
        delay_range: Tuple[float, float] = (1.4, 2.2),
        timeout_seconds: float = 25.0,
        http_fetcher: Optional[Callable[[str], str]] = None,
    ) -> None:
        self.delay_range = delay_range
        self.timeout_seconds = timeout_seconds
        self._http_fetcher = http_fetcher

    def _polite_sleep(self) -> None:
        lo, hi = self.delay_range
        if hi > 0:
            time.sleep(random.uniform(max(0.0, lo), max(lo, hi)))

    def fetch_html(self, url: str) -> str:
        """透過 httpx 下載單一網頁 HTML（支援 429/503 指數退避重試）。"""
        if self._http_fetcher is not None:
            return self._http_fetcher(url)

        headers = {"User-Agent": DEFAULT_USER_AGENT, "Accept-Language": "en-US,en;q=0.9"}
        last_err: Optional[Exception] = None
        for attempt in range(3):
            try:
                with httpx.Client(timeout=self.timeout_seconds, follow_redirects=True, headers=headers) as client:
                    resp = client.get(url)
                    if resp.status_code in (429, 503):
                        time.sleep((attempt + 1) * 3.0)
                        continue
                    resp.raise_for_status()
                    return resp.text
            except Exception as exc:
                last_err = exc
                time.sleep((attempt + 1) * 1.8)
        raise RuntimeError(f"無法下載 IBM Community 頁面 ({url}): {last_err}")

    def fetch_page_thread_urls(
        self,
        community_key: str = DEFAULT_FLASHSYSTEM_COMMUNITY_KEY,
        page_num: int = 1,
    ) -> Tuple[List[str], int]:
        """抓取指定頁碼的討論串 URL 清單與最大頁數。"""
        url = f"{DEFAULT_DIGESTVIEWER_BASE}?communitykey={community_key}&page={page_num}"
        html = self.fetch_html(url)
        self._polite_sleep()
        return parse_discussion_list_html(html, base_url=DEFAULT_DIGESTVIEWER_BASE)

    def fetch_thread(self, url: str, community_key: str = DEFAULT_FLASHSYSTEM_COMMUNITY_KEY) -> CommunityThread:
        """抓取並解析單篇討論串。"""
        html = self.fetch_html(url)
        self._polite_sleep()
        return parse_discussion_thread_html(html, url=url, community_key=community_key)

    def discover_sitemap_thread_urls(
        self,
        sitemap_index_url: str = DEFAULT_SITEMAP_INDEX_URL,
        keyword_pattern: re.Pattern[str] = CROSS_GROUP_KEYWORD_PATTERN,
    ) -> List[str]:
        """
        從 IBM Community 全站 sitemap.xml 跨群組發掘包含 FlashSystem / Storage Virtualize /
        SVC / PBHA / FCM / FlashCopy / Safeguarded Copy 等關鍵字之公開討論串網址。
        """
        index_xml = self.fetch_html(sitemap_index_url)
        sub_sitemaps = re.findall(r"<loc>(https://[^<]+)</loc>", index_xml)
        seen: set[str] = set()
        matched: List[str] = []

        for sub_url in sub_sitemaps:
            try:
                sub_xml = self.fetch_html(sub_url)
            except Exception:
                continue
            for loc in re.findall(r"<loc>(https://community\.ibm\.com[^<]+)</loc>", sub_xml):
                clean_url = loc.split("#", 1)[0].split("?", 1)[0].strip()
                if "/community/user/discussion/" not in clean_url:
                    continue
                if not keyword_pattern.search(clean_url):
                    continue
                if clean_url not in seen:
                    seen.add(clean_url)
                    matched.append(clean_url)
        return matched


def run_community_sync(
    trigger_source: str = "cli",
    community_key: str = DEFAULT_FLASHSYSTEM_COMMUNITY_KEY,
    force_full: bool = False,
    max_pages: Optional[int] = None,
    incremental_pages: int = 3,
    commit_batch_size: int = 100,
    include_cross_group: bool = True,
    related_community_keys: Tuple[str, ...] = DEFAULT_RELATED_COMMUNITY_KEYS,
    store: Optional[CommunityStore] = None,
    crawler: Optional[IBMCommunityCrawler] = None,
    lock_file: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    執行 IBM FlashSystem Community Q&A 斷點續傳與跨群組增量同步：
    1. 主群組（IBM FlashSystem，約 71 頁）全量抓取，每頁落盤斷點且每 100 筆 WAL 刷盤；
       完成後每週例行同步僅掃描最新 incremental_pages 頁（預設 3 頁）。
    2. 跨群組擴展（include_cross_group=True）：
       - 掃描相關群組（如 IBM Storage Defender）命中 Storage 關鍵字之討論串；
       - 掃描全站 sitemap.xml 篩出散落於 IBM i / AIX / Power / Storage Protect 等群組之
         FlashSystem / Storage Virtualize / SVC / FlashCopy 相關討論串並全域去重。
    """
    active_store = store or get_community_store()
    active_crawler = crawler or IBMCommunityCrawler()
    active_lock = Path(lock_file or config.COMMUNITY_SYNC_LOCK_FILE)
    cp_key = f"comm_group:{community_key}"

    with _acquire_sync_lock(active_lock):
        cp = active_store.get_checkpoint(cp_key)
        is_incremental_rollover = False
        start_page = 1

        if force_full:
            active_store.reset_checkpoints(prefix="comm_")
        elif cp:
            if cp.get("status") == "done":
                is_incremental_rollover = True
                start_page = 1
            elif cp.get("status") in ("in_progress", "failed") and int(cp.get("cursor_page") or 0) >= 1:
                start_page = int(cp["cursor_page"])

        run_id = active_store.start_sync_run(trigger_source=trigger_source)
        counts = {"added": 0, "updated": 0, "skipped": 0, "errors": 0}
        errors: List[str] = []
        written_since_flush = 0
        current_page = start_page
        cross_group_discovered = 0

        def _maybe_flush(active_cp_key: str, active_page: int, last_id: str, total_pages: int) -> None:
            nonlocal written_since_flush
            if commit_batch_size > 0 and written_since_flush >= commit_batch_size:
                active_store.flush_wal()
                active_store.upsert_checkpoint(
                    active_cp_key, status="in_progress", cursor_page=active_page, last_thread_id=last_id, run_id=run_id
                )
                written_since_flush = 0
                print(
                    f"[CommunitySync 批次落盤] added={counts['added']} updated={counts['updated']} "
                    f"skipped={counts['skipped']} errors={counts['errors']} "
                    f"(source={active_cp_key}, page={active_page}/{total_pages})",
                    flush=True,
                )

        try:
            # --- 階段一：IBM FlashSystem 主群組全量／斷點／增量同步 ---
            active_store.upsert_checkpoint(cp_key, status="in_progress", cursor_page=start_page, run_id=run_id)
            effective_max_pages = max_pages if max_pages is not None else (incremental_pages if is_incremental_rollover else 80)
            discovered_max = effective_max_pages
            last_tid = ""

            page_num = start_page
            while page_num <= effective_max_pages:
                current_page = page_num
                thread_urls, page_max = active_crawler.fetch_page_thread_urls(community_key=community_key, page_num=page_num)
                if page_num == start_page and max_pages is None and not is_incremental_rollover and page_max > 1:
                    discovered_max = min(page_max, 120)
                    effective_max_pages = discovered_max

                if not thread_urls:
                    break

                for turl in thread_urls:
                    tid = derive_thread_id(turl)
                    last_tid = tid
                    existing = active_store.get_thread_meta(tid)
                    # 非強制且非首 3 頁增量追蹤區，已存在即直接跳過免重抓
                    if not force_full and existing is not None and page_num > incremental_pages:
                        counts["skipped"] += 1
                        continue
                    try:
                        thread = active_crawler.fetch_thread(turl, community_key=community_key)
                        res = active_store.upsert_thread(thread)
                        counts[res] += 1
                        if res in ("added", "updated"):
                            written_since_flush += 1
                            _maybe_flush(cp_key, page_num, tid, effective_max_pages)
                    except Exception as t_err:
                        counts["errors"] += 1
                        errors.append(f"thread {turl}: {t_err}")

                current_page = page_num + 1
                active_store.upsert_checkpoint(
                    cp_key, status="in_progress", cursor_page=current_page, last_thread_id=last_tid, run_id=run_id
                )
                page_num += 1

            active_store.flush_wal()
            active_store.upsert_checkpoint(
                cp_key, status="done", cursor_page=current_page, last_thread_id=last_tid, run_id=run_id
            )

            # --- 階段二：跨群組擴展（相關 Storage 群組關鍵字篩選 + 全站 sitemap 跨群組發掘） ---
            if include_cross_group:
                for rel_key in related_community_keys:
                    rel_cp_key = f"comm_rel:{rel_key}"
                    rel_cp = active_store.get_checkpoint(rel_cp_key)
                    rel_inc = bool(rel_cp and rel_cp.get("status") == "done" and not force_full)
                    rel_start = 1
                    if rel_cp and rel_cp.get("status") in ("in_progress", "failed") and not force_full:
                        rel_start = max(1, int(rel_cp.get("cursor_page") or 1))
                    rel_max = max_pages if max_pages is not None else (incremental_pages if rel_inc else 40)

                    rel_page = rel_start
                    rel_last_tid = ""
                    try:
                        active_store.upsert_checkpoint(rel_cp_key, status="in_progress", cursor_page=rel_start, run_id=run_id)
                        while rel_page <= rel_max:
                            rel_urls, rel_page_max = active_crawler.fetch_page_thread_urls(
                                community_key=rel_key, page_num=rel_page
                            )
                            if rel_page == rel_start and max_pages is None and not rel_inc and rel_page_max > 1:
                                rel_max = min(rel_page_max, 50)
                            if not rel_urls:
                                break

                            for turl in rel_urls:
                                # 相關群組僅收錄網址明確涉及 FlashSystem / Storage Virtualize 生態系之討論
                                if not CROSS_GROUP_KEYWORD_PATTERN.search(turl):
                                    continue
                                cross_group_discovered += 1
                                tid = derive_thread_id(turl)
                                rel_last_tid = tid
                                if not force_full and active_store.get_thread_meta(tid) is not None and rel_page > incremental_pages:
                                    counts["skipped"] += 1
                                    continue
                                try:
                                    thread = active_crawler.fetch_thread(turl, community_key=rel_key)
                                    res = active_store.upsert_thread(thread)
                                    counts[res] += 1
                                    if res in ("added", "updated"):
                                        written_since_flush += 1
                                        _maybe_flush(rel_cp_key, rel_page, tid, rel_max)
                                except Exception as t_err:
                                    counts["errors"] += 1
                                    errors.append(f"related {turl}: {t_err}")

                            rel_page += 1
                            active_store.upsert_checkpoint(
                                rel_cp_key, status="in_progress", cursor_page=rel_page, last_thread_id=rel_last_tid, run_id=run_id
                            )
                        active_store.upsert_checkpoint(
                            rel_cp_key, status="done", cursor_page=rel_page, last_thread_id=rel_last_tid, run_id=run_id
                        )
                    except Exception as rel_err:
                        counts["errors"] += 1
                        errors.append(f"related_group {rel_key}: {rel_err}")

                # 全站 sitemap.xml 跨群組發掘（涵蓋 IBM i / AIX / Power / Storage Protect 等全站討論）
                try:
                    sitemap_urls = active_crawler.discover_sitemap_thread_urls()
                    cross_group_discovered += len(sitemap_urls)
                    for idx, turl in enumerate(sitemap_urls, 1):
                        tid = derive_thread_id(turl)
                        if not force_full and active_store.get_thread_meta(tid) is not None:
                            counts["skipped"] += 1
                            continue
                        try:
                            thread = active_crawler.fetch_thread(turl, community_key="cross_group_sitemap")
                            res = active_store.upsert_thread(thread)
                            counts[res] += 1
                            if res in ("added", "updated"):
                                written_since_flush += 1
                                _maybe_flush("comm_sitemap", idx, tid, len(sitemap_urls))
                        except Exception as s_err:
                            counts["errors"] += 1
                            errors.append(f"sitemap {turl}: {s_err}")
                except Exception as sm_err:
                    counts["errors"] += 1
                    errors.append(f"sitemap_index: {sm_err}")

            active_store.flush_wal()
            final_status = "success" if counts["errors"] == 0 else "partial"
            active_store.finish_sync_run(
                run_id=run_id,
                status=final_status,
                added_count=counts["added"],
                updated_count=counts["updated"],
                skipped_count=counts["skipped"],
                error_message=" | ".join(errors[:10]),
            )
            return {
                "run_id": run_id,
                "status": final_status,
                "mode": "incremental" if is_incremental_rollover else "full_or_resume",
                "pages_scanned": max(0, current_page - start_page),
                "discovered_max_pages": discovered_max,
                "cross_group_discovered": cross_group_discovered,
                "counts": counts,
                "errors": errors[:10],
            }
        except Exception as fatal_err:
            active_store.upsert_checkpoint(
                cp_key,
                status="failed",
                cursor_page=current_page,
                run_id=run_id,
                error_message=str(fatal_err)[:300],
            )
            active_store.finish_sync_run(
                run_id=run_id,
                status="failed",
                added_count=counts["added"],
                updated_count=counts["updated"],
                skipped_count=counts["skipped"],
                error_message=str(fatal_err)[:500],
            )
            raise
