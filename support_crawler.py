"""
IBM Support 網頁爬蟲與結構化解析器
支援：
1. Support Information 主頁解析與 1 跳白名單 Release Notes / 相容性矩陣連結抽取
2. ibmsearch Flashes / Alerts / Security Bulletins 清單擷取（支援 XHR 攔截與 DOM 回退）
3. HTML 表格保留轉 Markdown 與受影響版本 / 修復版本 / APAR / CVE 自動抽取
4. 供 ResearchAgent 本地查無最新 APAR/CVE 時觸發之低延遲即時補查
"""

from __future__ import annotations

import hashlib
import json
import random
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import parse_qs, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from markdownify import markdownify as md

from support_store import DocType, SupportDocument, extract_exact_ids

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

_NODE_ID_PATTERN = re.compile(r"/node/(\d+)", re.IGNORECASE)
_VERSION_PATTERN = re.compile(r"\b([89]\.\d+\.\d+(?:\.\d+)?)\b")
_ISO_DATE_PATTERN = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")
_LONG_DATE_PATTERN = re.compile(
    r"\b(\d{1,2}\s+(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+20\d{2})\b",
    re.IGNORECASE,
)


def derive_doc_id(url: str) -> str:
    """從 IBM Support URL 推導穩定唯一的 doc_id（優先使用 /node/<id>，否則以正規化 URL SHA-1 前 16 碼）。"""
    clean_url = url.split("#", 1)[0].strip()
    m = _NODE_ID_PATTERN.search(clean_url)
    if m:
        return f"ibm-node-{m.group(1)}"
    parsed = urlparse(clean_url)
    canonical = f"{parsed.netloc.lower()}{parsed.path.rstrip('/').lower()}"
    if parsed.query:
        canonical += f"?{parsed.query}"
    digest = hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:16]
    return f"ibm-url-{digest}"


def parse_date_to_iso(raw_text: str) -> str:
    """將常見日期字串正規化為 YYYY-MM-DD。"""
    if not raw_text:
        return ""
    m_iso = _ISO_DATE_PATTERN.search(raw_text)
    if m_iso:
        return m_iso.group(1)
    m_long = _LONG_DATE_PATTERN.search(raw_text)
    if m_long:
        try:
            dt = datetime.strptime(m_long.group(1), "%d %B %Y")
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            pass
    return ""


def infer_doc_type(title: str, url: str, default_type: DocType = "flash") -> DocType:
    """依標題與網址特徵推斷 IBM Support 文件分類。"""
    blob = f"{title} {url}".lower()
    if "security bulletin" in blob or "cve-" in blob:
        return "security_bulletin"
    if "support-information-" in blob:
        return "support_home"
    if any(k in blob for k in ("interoperability", "compatibility", "support matrix", "lifecycle", "end of support")):
        return "compatibility_matrix"
    if any(k in blob for k in ("release note", "release-note", "what's new", "fix list", "code level")):
        return "release_notes"
    if "alert" in blob:
        return "alert"
    if any(
        k in blob
        for k in (
            "how to",
            "troubleshoot",
            "faq",
            "configuration limits",
            "support statement",
            "mustgather",
            "best practice",
            "collect",
        )
    ):
        return "technote"
    return default_type


def extract_versions_from_text(markdown_body: str) -> Tuple[List[str], List[str]]:
    """
    從內文逐句抽取「受影響版本 (affected_versions)」與「修復版本 (fixed_versions)」。
    依換行與句點/分號切分，避免同行同時出現 Affected 與 Fixed in 時互相覆蓋。
    """
    affected: set[str] = set()
    fixed: set[str] = set()
    clauses = re.split(r"(?<=[.;。；])\s+|\n+", markdown_body)
    for clause in clauses:
        lower = clause.lower()
        versions = _VERSION_PATTERN.findall(clause)
        if not versions:
            continue
        if any(k in lower for k in ("fixed in", "resolved in", "remediation", "upgrade to", "ptf", "fix level")):
            fixed.update(versions)
        elif any(k in lower for k in ("affected", "impacted", "vulnerable", "applies to", "earlier than")):
            affected.update(versions)
    return sorted(affected), sorted(fixed)


def is_within_scope(
    published_or_modified: str,
    versions: Sequence[str],
    lookback_years: int = 3,
    min_version: str = "8.4",
) -> bool:
    """判斷文件是否落於「近 N 年」或「Storage Virtualize >= min_version」的收錄範圍內。"""
    if versions:
        try:
            min_tuple = tuple(int(x) for x in min_version.split(".")[:2])
            for v in versions:
                v_tuple = tuple(int(x) for x in v.split(".")[:2])
                if v_tuple >= min_tuple:
                    return True
        except ValueError:
            pass

    if published_or_modified:
        iso = parse_date_to_iso(published_or_modified)
        if iso:
            try:
                dt = datetime.strptime(iso, "%Y-%m-%d").replace(tzinfo=timezone.utc)
                cutoff = datetime.now(timezone.utc) - timedelta(days=365 * lookback_years)
                return dt >= cutoff
            except ValueError:
                pass
    # 若日期與版本皆無法從清單判定，先保留待內文解析時確認
    return True


def _html_table_to_markdown(table_tag: Any) -> str:
    """將 HTML <table> 精準轉為保留表頭與對齊分隔線的 Markdown 表格。"""
    rows: List[List[str]] = []
    for tr in table_tag.find_all("tr"):
        cells = tr.find_all(["th", "td"])
        if not cells:
            continue
        row_vals = [re.sub(r"\s+", " ", c.get_text(" ", strip=True)).replace("|", "\\|") for c in cells]
        if any(row_vals):
            rows.append(row_vals)
    if not rows:
        return ""
    col_count = max(len(r) for r in rows)
    normalized = [r + [""] * (col_count - len(r)) for r in rows]
    header = "| " + " | ".join(normalized[0]) + " |"
    sep = "| " + " | ".join(["---"] * col_count) + " |"
    body = ["| " + " | ".join(r) + " |" for r in normalized[1:]]
    return "\n".join([header, sep] + body)


def html_to_clean_markdown(html: str) -> Tuple[str, str, str]:
    """
    解析 IBM Support HTML 頁面，回傳 (title, modified_date_iso, markdown_body)。
    移除導覽列、頁尾與腳本雜訊，並將 HTML 表格轉為標準 Markdown 表格。
    """
    soup = BeautifulSoup(html, "html.parser")
    title = ""
    h1 = soup.find("h1")
    if h1 and h1.get_text(strip=True):
        title = h1.get_text(" ", strip=True)
    elif soup.title and soup.title.string:
        title = soup.title.string.strip()

    modified_date = ""
    for meta_name in ("DC.Date", "dcterms.modified", "last-modified", "date"):
        meta_tag = soup.find("meta", attrs={"name": re.compile(f"^{re.escape(meta_name)}$", re.IGNORECASE)})
        if meta_tag and meta_tag.get("content"):
            modified_date = parse_date_to_iso(str(meta_tag.get("content")))
            if modified_date:
                break

    for noisy in soup(["script", "style", "noscript", "nav", "footer", "header", "aside"]):
        noisy.decompose()

    main_container = (
        soup.find("main")
        or soup.find("article")
        or soup.find("div", id=re.compile(r"content|main|ibm-content", re.IGNORECASE))
        or soup.body
        or soup
    )

    if not modified_date:
        modified_date = parse_date_to_iso(main_container.get_text(" ", strip=True)[:1200])

    # 將表格先替換成純英數佔位符，避免 markdownify 轉義底線或打散複雜表格
    table_placeholders: Dict[str, str] = {}
    for idx, table_tag in enumerate(main_container.find_all("table")):
        md_table = _html_table_to_markdown(table_tag)
        token = f"IBMTABLEBLOCK{idx}END"
        table_placeholders[token] = md_table
        table_tag.replace_with(soup.new_string(f"\n\n{token}\n\n"))

    markdown_body = md(str(main_container), heading_style="ATX")
    for token, md_table in table_placeholders.items():
        markdown_body = markdown_body.replace(token, md_table)

    markdown_body = re.sub(r"\n{3,}", "\n\n", markdown_body).strip()
    return title, modified_date, markdown_body


def extract_whitelisted_links(
    html: str,
    base_url: str,
    allowed_domains: Sequence[str],
    allowed_prefixes: Sequence[str],
    keyword_rules: Dict[str, Sequence[str]],
    max_links: int = 25,
    exclude_substrings: Sequence[str] = (),
    require_keyword_match: bool = True,
) -> List[Tuple[str, DocType]]:
    """
    從 Support 頁面提取符合白名單條件的延伸連結。
    嚴格限制網域、路徑前綴與排除字串，防止爬蟲外溢至無關頁面。
    """
    soup = BeautifulSoup(html, "html.parser")
    domain_set = {d.lower() for d in allowed_domains}
    seen_urls: set[str] = set()
    results: List[Tuple[str, DocType]] = []

    for a_tag in soup.find_all("a", href=True):
        raw_href = str(a_tag["href"]).strip()
        if not raw_href or raw_href.startswith(("#", "javascript:", "mailto:")):
            continue
        full_url = urljoin(base_url, raw_href).split("#", 1)[0].strip()
        parsed = urlparse(full_url)
        if parsed.scheme not in ("http", "https"):
            continue
        if parsed.netloc.lower() not in domain_set:
            continue
        if not any(parsed.path.startswith(prefix) for prefix in allowed_prefixes):
            continue
        if any(ex.lower() in full_url.lower() for ex in exclude_substrings):
            continue
        if full_url == base_url.split("#", 1)[0].strip() or full_url in seen_urls:
            continue

        anchor_text = a_tag.get_text(" ", strip=True)
        match_blob = f"{anchor_text} {parsed.path}".lower()
        matched_type: Optional[DocType] = None
        for dtype_key in ("compatibility_matrix", "release_notes"):
            keywords = keyword_rules.get(dtype_key, ())
            if any(kw.lower() in match_blob for kw in keywords):
                matched_type = dtype_key  # type: ignore[assignment]
                break

        if matched_type is None and not require_keyword_match:
            matched_type = infer_doc_type(anchor_text, full_url, default_type="release_notes")

        if matched_type is not None:
            seen_urls.add(full_url)
            results.append((full_url, matched_type))
            if len(results) >= max_links:
                break

    return results


def parse_support_html_to_document(
    url: str,
    html: str,
    product_codes: Sequence[str],
    default_type: DocType = "flash",
    published_date: str = "",
) -> SupportDocument:
    """將已抓取的 HTML 轉為完整的 SupportDocument 領域物件。"""
    title, modified_date, markdown_body = html_to_clean_markdown(html)
    doc_type = infer_doc_type(title, url, default_type=default_type)
    affected, fixed = extract_versions_from_text(markdown_body)
    ids = extract_exact_ids(f"{title}\n{markdown_body}")
    return SupportDocument(
        doc_id=derive_doc_id(url),
        doc_type=doc_type,
        title=title or url,
        url=url,
        product_codes=list(product_codes),
        affected_versions=affected,
        fixed_versions=fixed,
        apar_cve_ids=ids,
        published_date=parse_date_to_iso(published_date) or modified_date,
        modified_date=modified_date or parse_date_to_iso(published_date),
        markdown_body=markdown_body,
    )


class IBMSupportCrawler:
    """
    IBM Support 禮貌限速爬蟲。
    優先以輕量 httpx 抓取靜態頁，針對 JS 渲染之 ibmsearch 清單自動使用 Playwright（含 XHR 攔截與 DOM 解析）。
    """

    def __init__(
        self,
        delay_range: Tuple[float, float] = (1.2, 2.0),
        timeout_seconds: float = 20.0,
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
        """透過 httpx 下載單一網頁 HTML（支援指數退避重試）。"""
        if self._http_fetcher is not None:
            return self._http_fetcher(url)

        headers = {"User-Agent": DEFAULT_USER_AGENT, "Accept-Language": "en-US,en;q=0.9"}
        last_err: Optional[Exception] = None
        for attempt in range(3):
            try:
                with httpx.Client(timeout=self.timeout_seconds, follow_redirects=True, headers=headers) as client:
                    resp = client.get(url)
                    if resp.status_code in (429, 503):
                        time.sleep((attempt + 1) * 2.5)
                        continue
                    resp.raise_for_status()
                    return resp.text
            except Exception as exc:
                last_err = exc
                time.sleep((attempt + 1) * 1.5)
        raise RuntimeError(f"無法下載 IBM Support 頁面 ({url}): {last_err}")

    IBM_SEARCH_API_URL = "https://www-api.ibm.com/search/api/v1/ibmcom/appid/dblue/responseFormat/json"

    def _fetch_ibmsearch_api_entries(
        self,
        search_url: str,
        page_num: int = 1,
        page_size: int = 20,
    ) -> List[Dict[str, Any]]:
        """
        直接呼叫 IBM Support 搜尋頁底層 JSON API 取得精準分頁清單與 dcdate。
        免開瀏覽器且支援 fr 偏移量真正分頁。
        """
        parsed = urlparse(search_url)
        qs = parse_qs(parsed.query)
        tc = (qs.get("tc") or [""])[0].strip()
        raw_dc = (qs.get("dc") or [""])[0].strip()
        query_str = (qs.get("q") or [""])[0].strip()

        filter_parts = ["language:en"]
        if tc:
            filter_parts.append(f"(tscategory:{tc})")
        if raw_dc:
            dc_codes = [c.strip() for c in re.split(r"[\s+]+", raw_dc) if c.strip()]
            if dc_codes:
                dc_expr = " OR ".join(f"tsdoctype:{c}" for c in dc_codes)
                filter_parts.append(f"({dc_expr})")

        params = {
            "query": query_str,
            "nr": str(page_size),
            "fr": str(max(0, (page_num - 1) * page_size)),
            "sortby": "-dcdate",
            "scope": "dblue",
            "rmdt": "dcdate,ratings,socialtags,scope",
            "disableGrouping": "title_snippet",
            "filter": "(" + " AND ".join(filter_parts) + ")",
            "sm": "true",
        }
        headers = {"User-Agent": DEFAULT_USER_AGENT, "Accept": "application/json"}
        with httpx.Client(timeout=self.timeout_seconds, follow_redirects=True, headers=headers) as client:
            resp = client.get(self.IBM_SEARCH_API_URL, params=params)
            resp.raise_for_status()
            payload = resp.json()

        sr = ((payload.get("resultset") or {}).get("searchresults") or {})
        items = sr.get("searchresultlist") or []
        entries: List[Dict[str, Any]] = []
        for item in items:
            url = str(item.get("url") or "").strip()
            title = str(item.get("title") or "").strip()
            if not url or not title:
                continue
            dcdate = ""
            for attr in item.get("docattributes") or []:
                if isinstance(attr, dict) and attr.get("dcdate"):
                    dcdate = parse_date_to_iso(str(attr["dcdate"]))
                    break
            entries.append(
                {
                    "doc_id": derive_doc_id(url),
                    "title": title,
                    "url": url.split("#", 1)[0],
                    "modified_date": dcdate,
                }
            )
        return entries

    def fetch_ibmsearch_page_entries(
        self,
        search_url: str,
        page_num: int = 1,
        page_size: int = 20,
    ) -> List[Dict[str, Any]]:
        """
        抓取 ibmsearch 單頁清單：
        - 測試注入 http_fetcher 時走離線 HTML 解析路徑。
        - 正式環境優先直連 IBM Search JSON API（真正支援 fr 分頁與 dcdate），失敗再回退 Playwright。
        """
        paged_url = f"{search_url}&page={page_num}" if "?" in search_url else f"{search_url}?page={page_num}"
        if self._http_fetcher is not None:
            html = self._http_fetcher(paged_url)
            return self._dedup_entries(self._extract_search_entries_from_html(html, paged_url))

        entries: List[Dict[str, Any]] = []
        try:
            entries = self._fetch_ibmsearch_api_entries(search_url, page_num=page_num, page_size=page_size)
            self._polite_sleep()
            return self._dedup_entries(entries)
        except Exception as api_err:
            print(f"[IBMSupportCrawler 警告] IBM Search JSON API 失敗，改用 Playwright 回退 ({search_url}): {api_err}")

        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                context = browser.new_context(user_agent=DEFAULT_USER_AGENT)
                page = context.new_page()
                page.goto(paged_url, wait_until="domcontentloaded", timeout=int(self.timeout_seconds * 1000))
                page.wait_for_timeout(3500)
                rendered_html = page.content()
                browser.close()

            entries = self._extract_search_entries_from_html(rendered_html, paged_url)
        except Exception as exc:
            print(f"[IBMSupportCrawler 警告] Playwright 回退亦失敗 ({paged_url}): {exc}")

        self._polite_sleep()
        return self._dedup_entries(entries)

    @staticmethod
    def _dedup_entries(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        seen: set[str] = set()
        unique: List[Dict[str, Any]] = []
        for item in entries:
            did = item.get("doc_id") or derive_doc_id(item.get("url", ""))
            if not did or did in seen:
                continue
            seen.add(did)
            item["doc_id"] = did
            unique.append(item)
        return unique

    @staticmethod
    def _extract_entries_from_json_payload(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
        """遞迴從 IBM Search XHR JSON 找出文件結果陣列。"""
        found: List[Dict[str, Any]] = []

        def _walk(obj: Any) -> None:
            if isinstance(obj, list):
                for el in obj:
                    _walk(el)
            elif isinstance(obj, dict):
                url = obj.get("url") or obj.get("link") or obj.get("href")
                title = obj.get("title") or obj.get("headline") or obj.get("name")
                if isinstance(url, str) and "/support/pages/" in url and isinstance(title, str):
                    full_url = urljoin("https://www.ibm.com", url).split("#", 1)[0]
                    raw_date = str(
                        obj.get("date")
                        or obj.get("modifiedDate")
                        or obj.get("lastModified")
                        or obj.get("publishedDate")
                        or ""
                    )
                    found.append(
                        {
                            "doc_id": derive_doc_id(full_url),
                            "title": title.strip(),
                            "url": full_url,
                            "modified_date": parse_date_to_iso(raw_date),
                        }
                    )
                for val in obj.values():
                    if isinstance(val, (dict, list)):
                        _walk(val)

        _walk(payload)
        return found

    @staticmethod
    def _extract_search_entries_from_html(html: str, base_url: str) -> List[Dict[str, Any]]:
        """從渲染後的 ibmsearch HTML 擷取所有 /support/pages/node/ 通告連結。"""
        soup = BeautifulSoup(html, "html.parser")
        entries: List[Dict[str, Any]] = []
        for a_tag in soup.find_all("a", href=True):
            href = str(a_tag["href"]).strip()
            if "/support/pages/node/" not in href:
                continue
            full_url = urljoin(base_url, href).split("#", 1)[0]
            title = a_tag.get_text(" ", strip=True)
            if not title or len(title) < 5:
                continue
            parent_text = a_tag.parent.get_text(" ", strip=True) if a_tag.parent else ""
            entries.append(
                {
                    "doc_id": derive_doc_id(full_url),
                    "title": title,
                    "url": full_url,
                    "modified_date": parse_date_to_iso(parent_text),
                }
            )
        return entries

    def fetch_document(
        self,
        url: str,
        product_codes: Sequence[str],
        default_type: DocType = "flash",
        published_date: str = "",
    ) -> SupportDocument:
        """抓取並解析單篇 IBM Support 文件。"""
        html = self.fetch_html(url)
        self._polite_sleep()
        return parse_support_html_to_document(
            url=url,
            html=html,
            product_codes=product_codes,
            default_type=default_type,
            published_date=published_date,
        )


def live_search_ibm_support(
    query: str,
    max_results: int = 3,
    timeout_seconds: float = 8.0,
    crawler: Optional[IBMSupportCrawler] = None,
) -> List[SupportDocument]:
    """
    供 ResearchAgent 在本地查無最新 APAR / CVE 時即時補查 IBM Support。
    以總截止時間（deadline）嚴格控制整體耗時在 timeout_seconds 內，失敗或超時安全回傳已得結果而不中斷回答。
    """
    q = (query or "").strip()
    if not q:
        return []

    deadline = time.monotonic() + max(0.5, timeout_seconds)
    active_crawler = crawler or IBMSupportCrawler(delay_range=(0.1, 0.2), timeout_seconds=timeout_seconds)
    encoded_q = httpx.QueryParams({"q": q, "sortby": "desc"})
    search_url = f"https://www.ibm.com/support/pages/ibmsearch?{encoded_q}"
    docs: List[SupportDocument] = []
    try:
        entries = active_crawler.fetch_ibmsearch_page_entries(search_url, page_num=1)[:max_results]
        for entry in entries:
            remaining = deadline - time.monotonic()
            if remaining <= 0.3:
                break
            active_crawler.timeout_seconds = max(1.0, remaining)
            try:
                doc = active_crawler.fetch_document(
                    url=entry["url"],
                    product_codes=["LIVE"],
                    default_type="flash",
                    published_date=entry.get("modified_date", ""),
                )
                docs.append(doc)
            except Exception as doc_err:
                print(f"[LiveIBMSupport 警告] 單篇補查失敗 ({entry.get('url')}): {doc_err}")
    except Exception as exc:
        print(f"[LiveIBMSupport 警告] 即時查詢超時或失敗，安全降級: {exc}")
    return docs
