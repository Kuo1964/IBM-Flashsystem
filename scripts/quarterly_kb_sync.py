#!/usr/bin/env python3
"""
IBM FlashSystem / SVC 知識庫每季自動追蹤與審核後增量更新引擎 (quarterly_kb_sync.py)

兩段式設計：
1. scan  : 唯讀探測 IBM Documentation 與 IBM Redbooks（含既有紅皮書三層指紋改版偵測），
           產出 pending_plan_YYYYMMDD.json 與 report_YYYYMMDD.md，並可寄送 Gmail 摘要通知。
2. apply : 讀取人工審核後之 pending_plan JSON，自動下載、歸檔舊版紅皮書至 backups/pdfs_archive/、
           替換 ChromaDB 向量與 manifest.json、增量寫入新版本網頁並重建 FTS5 全文索引。
"""

from __future__ import annotations

import argparse
import dataclasses
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.message import EmailMessage
from enum import Enum
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import smtplib
import sys
import tempfile
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple
from urllib.parse import urljoin

import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import config

# 核心追蹤產品線（IBM Documentation）
CORE_IBM_DOCS_SLUGS: Tuple[str, ...] = (
    "flashsystem-5x00",
    "flashsystem-7x00",
    "flashsystem-9x00",
    "sanvolumecontroller",
)

IBM_DOCS_PRODUCTS_URL = "https://www.ibm.com/docs/en/products"
IBM_REDBOOKS_DOCS_URL = "https://www.ibm.com/docs/en/redbooks"
IBM_REDBOOKS_ABSTRACT_TEMPLATE = "https://www.redbooks.ibm.com/abstracts/{doc_id}.html"
IBM_REDBOOKS_PDF_TEMPLATE = "https://www.redbooks.ibm.com/redbooks/pdfs/{doc_id}.pdf"
IBM_REDBOOKS_SEARCH_URLS: Tuple[str, ...] = (
    "https://www.redbooks.ibm.com/Redbooks.nsf/searchsite?SearchView&query=FlashSystem&SearchOrder=4&SearchMax=100",
    "https://www.redbooks.ibm.com/Redbooks.nsf/searchsite?SearchView&query=%22SAN+Volume+Controller%22&SearchOrder=4&SearchMax=100",
    "https://www.redbooks.ibm.com/Redbooks.nsf/searchsite?SearchView&query=%22Storage+Virtualize%22&SearchOrder=4&SearchMax=100",
)

CORE_REDBOOK_KEYWORDS: Tuple[str, ...] = (
    "flashsystem",
    "san volume controller",
    "svc",
    "storage virtualize",
    "spectrum virtualize",
)

# 預設路徑常數
DEFAULT_STATE_FILE = config.RAW_DATA_DIR / "quarterly_sync_state.json"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "logs" / "quarterly_sync"
DEFAULT_ARCHIVE_DIR = PROJECT_ROOT / "backups" / "pdfs_archive"

# 正規表達式常數
RE_DOCS_PRODUCT_SLUG = re.compile(
    r"/docs/en/((?:flashsystem-[a-z0-9-]+)|(?:sanvolumecontroller[a-z0-9-]*)|(?:storage-virtualize[a-z0-9-]*))(?:/|\"|'|\?|$)",
    re.IGNORECASE,
)
RE_DOCS_VERSION_LINK = re.compile(
    r"/docs/en/([a-z0-9-]+)/(\d+\.\d+(?:\.\d+)?)(?:/|\"|'|\?|$)",
    re.IGNORECASE,
)
RE_REDBOOK_ID = re.compile(r"\b((?:sg24|redp|tips|redb)[-\s]?\d{4})\b", re.IGNORECASE)
RE_REDBOOK_FILENAME = re.compile(r"^((?:sg24|redp|tips|redb)[0-9a-z_-]*)\.pdf$", re.IGNORECASE)
RE_LAST_UPDATED = re.compile(
    r"(?:last\s+updated|updated|published|publish\s+date|revision\s+date)\s*[:：]?\s*"
    r"(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}|[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4}|\d{4}-\d{2}-\d{2})",
    re.IGNORECASE,
)
RE_HTML_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
RE_H1_TITLE = re.compile(r"<h1[^>]*>(.*?)</h1>", re.IGNORECASE | re.DOTALL)
RE_PDF_HREF = re.compile(r'href=["\']([^"\']+\.pdf(?:\?[^"\']*)?)["\']', re.IGNORECASE)
RE_TAG_STRIP = re.compile(r"<[^>]+>")


class SourceKind(str, Enum):
    """知識來源分類"""

    IBM_DOCS_VERSION = "ibm_docs_version"
    IBM_DOCS_PDF = "ibm_docs_pdf"
    REDBOOK_PDF = "redbook_pdf"


class ChangeType(str, Enum):
    """異動類型"""

    NEW = "new"
    REVISED = "revised"


@dataclass
class UpdateCandidate:
    """單一待審核的新增或改版項目"""

    candidate_id: str
    source_kind: SourceKind
    change_type: ChangeType
    title: str
    url: str
    local_filename: Optional[str] = None
    doc_id: Optional[str] = None
    remote_updated: Optional[str] = None
    local_updated: Optional[str] = None
    remote_etag: Optional[str] = None
    remote_last_modified: Optional[str] = None
    remote_size: Optional[int] = None
    local_size: Optional[int] = None
    reason: str = ""
    approved: bool = True

    def to_dict(self) -> Dict[str, Any]:
        """序列化為可寫入 JSON 之字典"""
        data = dataclasses.asdict(self)
        data["source_kind"] = self.source_kind.value
        data["change_type"] = self.change_type.value
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "UpdateCandidate":
        """從 JSON 字典反序列化為強型別物件"""
        return cls(
            candidate_id=str(data["candidate_id"]),
            source_kind=SourceKind(data["source_kind"]),
            change_type=ChangeType(data["change_type"]),
            title=str(data.get("title", "")),
            url=str(data["url"]),
            local_filename=data.get("local_filename"),
            doc_id=data.get("doc_id"),
            remote_updated=data.get("remote_updated"),
            local_updated=data.get("local_updated"),
            remote_etag=data.get("remote_etag"),
            remote_last_modified=data.get("remote_last_modified"),
            remote_size=data.get("remote_size"),
            local_size=data.get("local_size"),
            reason=str(data.get("reason", "")),
            approved=bool(data.get("approved", True)),
        )


@dataclass
class ScanPlan:
    """單次每季探測結果與核准清單"""

    scan_date: str
    scanned_at: str
    candidates: List[UpdateCandidate] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    stats: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "scan_date": self.scan_date,
            "scanned_at": self.scanned_at,
            "stats": self.stats,
            "warnings": self.warnings,
            "candidates": [c.to_dict() for c in self.candidates],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ScanPlan":
        return cls(
            scan_date=str(data.get("scan_date", "")),
            scanned_at=str(data.get("scanned_at", "")),
            stats=dict(data.get("stats", {})),
            warnings=list(data.get("warnings", [])),
            candidates=[UpdateCandidate.from_dict(item) for item in data.get("candidates", [])],
        )


# ==============================================================================
# 純資料解析與差異比對函式（無副作用，利於單元測試）
# ==============================================================================


def normalize_redbook_id(raw_id: str) -> str:
    """將 SG24-8543 / sg24 8543 / REDP-5742 正規化為小寫無連字號書號（如 sg248543）"""
    cleaned = re.sub(r"[-\s]+", "", raw_id.strip()).lower()
    return cleaned


def _clean_html_text(raw: str) -> str:
    """去除 HTML 標籤並壓縮多餘空白"""
    text = RE_TAG_STRIP.sub(" ", raw)
    return re.sub(r"\s+", " ", text).strip()


def compute_sha256(file_path: Path) -> str:
    """串流計算檔案 SHA-256 雜湊值"""
    digest = hashlib.sha256()
    with open(file_path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def parse_web_urls(content: str) -> Dict[str, Set[str]]:
    """解析 raw_data/web_urls.txt 內容，回傳 {product_slug: {version, ...}}"""
    catalog: Dict[str, Set[str]] = {}
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = RE_DOCS_VERSION_LINK.search(stripped)
        if match:
            slug = match.group(1).lower()
            ver = match.group(2)
            catalog.setdefault(slug, set()).add(ver)
        else:
            slug_match = RE_DOCS_PRODUCT_SLUG.search(stripped)
            if slug_match:
                catalog.setdefault(slug_match.group(1).lower(), set())
    return catalog


def parse_version_tuple(version: str) -> Tuple[int, ...]:
    """將版本字串轉為可比較之整數 Tuple"""
    return tuple(int(part) for part in re.findall(r"\d+", version))


def extract_ibm_docs_products_and_versions(
    html: str,
    base_slug: Optional[str] = None,
) -> Tuple[Set[str], Dict[str, Set[str]]]:
    """從 IBM Docs HTML / JSON 回應中萃取 FlashSystem 與 SVC 產品 slug 及版本清單"""
    products: Set[str] = set()
    versions_by_slug: Dict[str, Set[str]] = {}

    for m in RE_DOCS_PRODUCT_SLUG.finditer(html):
        products.add(m.group(1).lower())

    for m in RE_DOCS_VERSION_LINK.finditer(html):
        slug = m.group(1).lower()
        ver = m.group(2)
        if _is_target_docs_slug(slug):
            products.add(slug)
            versions_by_slug.setdefault(slug, set()).add(ver)

    if base_slug and _is_target_docs_slug(base_slug):
        slug_lower = base_slug.lower()
        products.add(slug_lower)
        # 額外匹配 JSON/選單中單獨出現的版本字串（例如 "version":"9.2.1" 或 "9.3.0"）
        for vm in re.finditer(r'["\'](?:version|label|value)["\']\s*:\s*["\'](\d+\.\d+\.\d+)["\']', html):
            versions_by_slug.setdefault(slug_lower, set()).add(vm.group(1))

    return products, versions_by_slug


def _is_target_docs_slug(slug: str) -> bool:
    """判斷 IBM Docs 產品 slug 是否屬於 FlashSystem / SVC 核心範圍"""
    lowered = slug.lower()
    return (
        lowered.startswith("flashsystem-")
        or lowered.startswith("sanvolumecontroller")
        or lowered.startswith("storage-virtualize")
    )


def extract_pdf_links_from_html(html: str, page_url: str) -> Dict[str, str]:
    """從 ?topic=download-pdf 頁面萃取 {filename: absolute_url}"""
    pdfs: Dict[str, str] = {}
    for m in RE_PDF_HREF.finditer(html):
        href = m.group(1).split("#")[0]
        abs_url = urljoin(page_url, href)
        file_name = abs_url.split("/")[-1].split("?")[0]
        if not file_name.lower().endswith(".pdf"):
            continue
        pdfs.setdefault(file_name, abs_url)
    return pdfs


def extract_redbook_revision_date(html: str) -> Optional[str]:
    """從 IBM Redbook 摘要頁萃取最後更新日期或發布日期"""
    match = RE_LAST_UPDATED.search(_clean_html_text(html))
    if match:
        return match.group(1).strip()
    return None


def extract_redbook_title(html: str, fallback: str) -> str:
    """從 IBM Redbook 摘要頁萃取書名"""
    for pattern in (RE_H1_TITLE, RE_HTML_TITLE):
        match = pattern.search(html)
        if match:
            title = _clean_html_text(match.group(1))
            if title and title.lower() not in ("ibm redbooks", "404", "error"):
                return title
    return fallback


def extract_redbook_entries_from_search_html(html: str) -> List[Dict[str, str]]:
    """從 IBM Redbooks 搜尋結果 HTML 萃取書號、標題與摘要網址"""
    entries: Dict[str, Dict[str, str]] = {}
    # 掃描含書號的 <a> 連結，盡可能取得對應標題
    anchor_pattern = re.compile(
        r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
        re.IGNORECASE | re.DOTALL,
    )
    for m in anchor_pattern.finditer(html):
        href, inner = m.group(1), _clean_html_text(m.group(2))
        id_match = RE_REDBOOK_ID.search(href) or RE_REDBOOK_ID.search(inner)
        if not id_match:
            continue
        doc_id = normalize_redbook_id(id_match.group(1))
        if doc_id not in entries or len(inner) > len(entries[doc_id]["title"]):
            entries[doc_id] = {
                "doc_id": doc_id,
                "title": inner or doc_id.upper(),
                "abstract_url": IBM_REDBOOKS_ABSTRACT_TEMPLATE.format(doc_id=doc_id),
                "pdf_url": IBM_REDBOOKS_PDF_TEMPLATE.format(doc_id=doc_id),
            }

    # 若頁面以純文字/JSON 嵌入書號，也補收（標題留待摘要頁補齊）
    for m in RE_REDBOOK_ID.finditer(html):
        doc_id = normalize_redbook_id(m.group(1))
        if doc_id not in entries:
            entries[doc_id] = {
                "doc_id": doc_id,
                "title": doc_id.upper(),
                "abstract_url": IBM_REDBOOKS_ABSTRACT_TEMPLATE.format(doc_id=doc_id),
                "pdf_url": IBM_REDBOOKS_PDF_TEMPLATE.format(doc_id=doc_id),
            }

    return list(entries.values())


def is_core_redbook_relevant(title: str, abstract_text: str = "") -> bool:
    """確認 Redbook 標題或摘要屬於 FlashSystem / SVC / Storage Virtualize 核心產品線"""
    combined = f"{title} {abstract_text}".lower()
    return any(kw in combined for kw in CORE_REDBOOK_KEYWORDS)


def detect_redbook_change(
    doc_id: str,
    title: str,
    pdf_url: str,
    remote_updated: Optional[str],
    remote_headers: Dict[str, Any],
    local_pdf_path: Optional[Path],
    state_entry: Optional[Dict[str, Any]],
) -> Optional[UpdateCandidate]:
    """
    三層指紋判定 Redbook 為全新、改版或無異動：
    1. 本地不存在 -> NEW
    2. 官網 Last Updated / Publish Date 與前次紀錄不同 -> REVISED
    3. HTTP HEAD ETag / Last-Modified / Content-Length 與本地檔案大小或紀錄不同 -> REVISED
    """
    filename = f"{doc_id}.pdf"
    remote_etag = remote_headers.get("etag")
    remote_last_mod = remote_headers.get("last_modified")
    remote_size = remote_headers.get("content_length")
    prev = state_entry or {}
    local_updated = prev.get("last_updated")

    if local_pdf_path is None or not local_pdf_path.is_file():
        return UpdateCandidate(
            candidate_id=f"redbook:{doc_id}",
            source_kind=SourceKind.REDBOOK_PDF,
            change_type=ChangeType.NEW,
            title=title,
            url=pdf_url,
            local_filename=filename,
            doc_id=doc_id,
            remote_updated=remote_updated,
            remote_etag=remote_etag,
            remote_last_modified=remote_last_mod,
            remote_size=remote_size,
            reason="本機 raw_data/pdfs/ 尚未收錄此 Redbook",
        )

    local_size = local_pdf_path.stat().st_size
    reasons: List[str] = []

    if remote_updated and local_updated and remote_updated != local_updated:
        reasons.append(f"官網更新日期變動 ({local_updated} -> {remote_updated})")
    if remote_etag and prev.get("etag") and remote_etag != prev.get("etag"):
        reasons.append("PDF ETag 變更")
    if remote_last_mod and prev.get("last_modified") and remote_last_mod != prev.get("last_modified"):
        reasons.append(f"HTTP Last-Modified 變更 ({prev.get('last_modified')} -> {remote_last_mod})")
    if remote_size is not None and remote_size > 0 and remote_size != local_size:
        reasons.append(f"PDF 檔案大小變動 (本機 {local_size:,} B -> 官網 {remote_size:,} B)")

    if not reasons:
        return None

    return UpdateCandidate(
        candidate_id=f"redbook:{doc_id}",
        source_kind=SourceKind.REDBOOK_PDF,
        change_type=ChangeType.REVISED,
        title=title,
        url=pdf_url,
        local_filename=filename,
        doc_id=doc_id,
        remote_updated=remote_updated,
        local_updated=local_updated,
        remote_etag=remote_etag,
        remote_last_modified=remote_last_mod,
        remote_size=remote_size,
        local_size=local_size,
        reason="；".join(reasons),
    )


# ==============================================================================
# HTTP / Playwright 網路探測邊界層
# ==============================================================================


DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)


class HttpFetcher:
    """輕量 HTTP 探測器（支援 httpx 與可選 Playwright 動態渲染回退）"""

    def __init__(self, timeout: float = 25.0, use_playwright_fallback: bool = True) -> None:
        self.timeout = timeout
        self.use_playwright_fallback = use_playwright_fallback
        self._client = httpx.Client(
            follow_redirects=True,
            timeout=timeout,
            headers={
                "User-Agent": DEFAULT_USER_AGENT,
                "Accept-Language": "en-US,en;q=0.9",
            },
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "HttpFetcher":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()

    def get_text(self, url: str) -> Tuple[int, str]:
        """取得網頁文字內容，回傳 (status_code, text)"""
        resp = self._client.get(url)
        return resp.status_code, resp.text

    def head_meta(self, url: str) -> Dict[str, Any]:
        """發送 HEAD 請求取得 PDF 遠端指紋（ETag / Last-Modified / Content-Length）"""
        resp = self._client.head(url)
        if resp.status_code >= 400:
            return {"status_code": resp.status_code}
        cl_raw = resp.headers.get("content-length")
        content_length = int(cl_raw) if cl_raw and cl_raw.isdigit() else None
        return {
            "status_code": resp.status_code,
            "etag": resp.headers.get("etag"),
            "last_modified": resp.headers.get("last-modified"),
            "content_length": content_length,
            "content_type": resp.headers.get("content-type", ""),
        }

    def download_pdf(self, url: str, dest_path: Path) -> Tuple[bool, str]:
        """下載 PDF 至指定暫存路徑並驗證 %PDF- 二進位檔頭"""
        with self._client.stream("GET", url, timeout=120.0) as resp:
            if resp.status_code != 200:
                return False, f"HTTP {resp.status_code}"
            first_chunk = True
            with open(dest_path, "wb") as f:
                for chunk in resp.iter_bytes(chunk_size=65536):
                    if not chunk:
                        continue
                    if first_chunk:
                        if not chunk.startswith(b"%PDF-"):
                            return False, "回應內容並非有效 PDF 檔案（缺少 %PDF- 檔頭）"
                        first_chunk = False
                    f.write(chunk)
        if first_chunk:
            return False, "下載回應為空"
        return True, "ok"

    def get_rendered_html(self, url: str) -> Optional[str]:
        """當靜態 HTTP 無法取得動態渲染之版本/PDF 連結時，回退使用 Playwright"""
        if not self.use_playwright_fallback:
            return None
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            return None

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                context = browser.new_context(user_agent=DEFAULT_USER_AGENT)
                page = context.new_page()
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
                page.wait_for_timeout(3000)
                html = page.content()
                browser.close()
                return html
        except Exception:
            return None


# ==============================================================================
# 狀態檔與既有資產載入
# ==============================================================================


def load_sync_state(state_file: Path = DEFAULT_STATE_FILE) -> Dict[str, Any]:
    """讀取每季同步狀態檔"""
    if state_file.is_file():
        try:
            return json.loads(state_file.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"redbooks": {}, "docs_pdfs": {}, "last_scan_at": None, "last_apply_at": None}


def save_sync_state(state: Dict[str, Any], state_file: Path = DEFAULT_STATE_FILE) -> None:
    """安全寫入每季同步狀態檔"""
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def list_local_redbooks(pdf_dir: Path) -> Dict[str, Path]:
    """掃描本地 raw_data/pdfs/ 已收錄之所有 Redbooks（回傳 {normalized_doc_id: Path}）"""
    found: Dict[str, Path] = {}
    if not pdf_dir.is_dir():
        return found
    for pdf_path in sorted(pdf_dir.glob("*.pdf")):
        match = RE_REDBOOK_FILENAME.match(pdf_path.name)
        if match:
            doc_id = normalize_redbook_id(match.group(1))
            found[doc_id] = pdf_path
    return found


# ==============================================================================
# 階段一：唯讀探測 (scan)
# ==============================================================================


def probe_ibm_docs(
    fetcher: HttpFetcher,
    web_urls_path: Path,
    pdf_dir: Path,
    state: Dict[str, Any],
    warnings: List[str],
    check_pdfs: bool = True,
) -> Tuple[List[UpdateCandidate], Dict[str, Any]]:
    """探測 IBM Documentation 新機型、新版本與官方 PDF 異動"""
    candidates: List[UpdateCandidate] = []
    existing_catalog = (
        parse_web_urls(web_urls_path.read_text(encoding="utf-8"))
        if web_urls_path.is_file()
        else {}
    )
    discovered_slugs: Set[str] = set(CORE_IBM_DOCS_SLUGS) | set(existing_catalog.keys())

    # 1. 掃描產品入口頁發現未來新機型 slug（遇 WAF 403 時自動回退 Playwright）
    try:
        status, html = fetcher.get_text(IBM_DOCS_PRODUCTS_URL)
        if status == 200:
            found_slugs, _ = extract_ibm_docs_products_and_versions(html)
            discovered_slugs.update(found_slugs)
        else:
            rendered = fetcher.get_rendered_html(IBM_DOCS_PRODUCTS_URL)
            if rendered:
                found_slugs, _ = extract_ibm_docs_products_and_versions(rendered)
                discovered_slugs.update(found_slugs)
            else:
                warnings.append(f"IBM Docs 產品列表頁回應 HTTP {status}，沿用已知核心產品線")
    except Exception as exc:
        warnings.append(f"無法連線 IBM Docs 產品列表頁 ({exc})，沿用已知核心產品線")

    versions_checked = 0
    latest_urls_for_pdf_check: List[str] = []

    # 2. 針對每個核心與新發現產品線探測版本清單
    for slug in sorted(discovered_slugs):
        base_url = f"https://www.ibm.com/docs/en/{slug}"
        found_versions: Set[str] = set()
        try:
            status, html = fetcher.get_text(base_url)
            if status == 200:
                _, ver_map = extract_ibm_docs_products_and_versions(html, base_slug=slug)
                found_versions.update(ver_map.get(slug, set()))
            if not found_versions:
                rendered = fetcher.get_rendered_html(base_url)
                if rendered:
                    _, ver_map = extract_ibm_docs_products_and_versions(rendered, base_slug=slug)
                    found_versions.update(ver_map.get(slug, set()))
        except Exception as exc:
            warnings.append(f"探測 IBM Docs 產品 {slug} 失敗: {exc}")
            continue

        versions_checked += 1
        existing_vers = existing_catalog.get(slug, set())
        new_vers = sorted(found_versions - existing_vers, key=parse_version_tuple)
        for ver in new_vers:
            ver_url = f"https://www.ibm.com/docs/en/{slug}/{ver}"
            candidates.append(
                UpdateCandidate(
                    candidate_id=f"docs:{slug}:{ver}",
                    source_kind=SourceKind.IBM_DOCS_VERSION,
                    change_type=ChangeType.NEW,
                    title=f"IBM Docs {slug} v{ver}",
                    url=ver_url,
                    doc_id=f"{slug}/{ver}",
                    reason=f"raw_data/web_urls.txt 尚未收錄此版本（偵測到新版本 {ver}）",
                )
            )
            latest_urls_for_pdf_check.append(ver_url)

        # 亦將現有最新版本納入 PDF 改版抽檢
        all_vers = sorted(found_versions | existing_vers, key=parse_version_tuple)
        if all_vers:
            latest_ver_url = f"https://www.ibm.com/docs/en/{slug}/{all_vers[-1]}"
            if latest_ver_url not in latest_urls_for_pdf_check:
                latest_urls_for_pdf_check.append(latest_ver_url)

    # 3. 檢查最新/新增版本之 ?topic=download-pdf 是否有新 PDF 或改版 PDF
    docs_pdfs_checked = 0
    if check_pdfs:
        docs_pdf_state = state.get("docs_pdfs", {})
        seen_pdf_names: Set[str] = set()
        for ver_url in latest_urls_for_pdf_check:
            pdf_page_url = f"{ver_url}?topic=download-pdf"
            try:
                status, html = fetcher.get_text(pdf_page_url)
                pdf_links = extract_pdf_links_from_html(html, pdf_page_url) if status == 200 else {}
                if not pdf_links:
                    rendered = fetcher.get_rendered_html(pdf_page_url)
                    if rendered:
                        pdf_links = extract_pdf_links_from_html(rendered, pdf_page_url)
            except Exception as exc:
                warnings.append(f"探測 PDF 下載頁失敗 ({pdf_page_url}): {exc}")
                continue

            for fname, pdf_url in pdf_links.items():
                if fname in seen_pdf_names:
                    continue
                seen_pdf_names.add(fname)
                docs_pdfs_checked += 1
                local_path = pdf_dir / fname
                try:
                    headers = fetcher.head_meta(pdf_url)
                except Exception:
                    headers = {}
                remote_size = headers.get("content_length")
                remote_etag = headers.get("etag")
                remote_last_mod = headers.get("last_modified")

                if not local_path.is_file():
                    candidates.append(
                        UpdateCandidate(
                            candidate_id=f"docspdf:{fname}",
                            source_kind=SourceKind.IBM_DOCS_PDF,
                            change_type=ChangeType.NEW,
                            title=f"IBM Docs PDF {fname}",
                            url=pdf_url,
                            local_filename=fname,
                            doc_id=Path(fname).stem,
                            remote_etag=remote_etag,
                            remote_last_modified=remote_last_mod,
                            remote_size=remote_size,
                            reason=f"來源頁 {ver_url} 發現本機尚未下載之官方 PDF",
                        )
                    )
                else:
                    local_size = local_path.stat().st_size
                    prev = docs_pdf_state.get(fname, {})
                    reasons: List[str] = []
                    if remote_etag and prev.get("etag") and remote_etag != prev.get("etag"):
                        reasons.append("ETag 變更")
                    if remote_size and remote_size != local_size:
                        reasons.append(f"大小變動 ({local_size:,} B -> {remote_size:,} B)")
                    if reasons:
                        candidates.append(
                            UpdateCandidate(
                                candidate_id=f"docspdf:{fname}",
                                source_kind=SourceKind.IBM_DOCS_PDF,
                                change_type=ChangeType.REVISED,
                                title=f"IBM Docs PDF {fname}",
                                url=pdf_url,
                                local_filename=fname,
                                doc_id=Path(fname).stem,
                                remote_etag=remote_etag,
                                remote_last_modified=remote_last_mod,
                                remote_size=remote_size,
                                local_size=local_size,
                                reason="；".join(reasons),
                            )
                        )

    return candidates, {
        "docs_products_checked": versions_checked,
        "docs_pdfs_checked": docs_pdfs_checked,
    }


def probe_ibm_redbooks(
    fetcher: HttpFetcher,
    pdf_dir: Path,
    state: Dict[str, Any],
    warnings: List[str],
    max_new_candidates_to_inspect: int = 40,
) -> Tuple[List[UpdateCandidate], Dict[str, Any]]:
    """
    探測 IBM Redbooks：
    1. 針對本地既有所有 Redbook 逐一執行三層指紋改版偵測（官網日期 + PDF HEAD + 大小比對）
    2. 透過官方 Redbooks 搜尋頁與 IBM Docs Redbooks 頁發現全新書號
    """
    candidates: List[UpdateCandidate] = []
    local_redbooks = list_local_redbooks(pdf_dir)
    rb_state = state.get("redbooks", {})

    # 1. 檢查本地既有 Redbooks 是否改版
    existing_checked = 0
    for doc_id, local_path in local_redbooks.items():
        abstract_url = IBM_REDBOOKS_ABSTRACT_TEMPLATE.format(doc_id=doc_id)
        pdf_url = IBM_REDBOOKS_PDF_TEMPLATE.format(doc_id=doc_id)
        remote_updated: Optional[str] = None
        title = rb_state.get(doc_id, {}).get("title") or doc_id.upper()
        remote_headers: Dict[str, Any] = {}

        try:
            status, html = fetcher.get_text(abstract_url)
            if status == 200:
                remote_updated = extract_redbook_revision_date(html)
                title = extract_redbook_title(html, fallback=title)
        except Exception as exc:
            warnings.append(f"讀取 Redbook 摘要頁失敗 ({doc_id}): {exc}")

        try:
            remote_headers = fetcher.head_meta(pdf_url)
        except Exception as exc:
            warnings.append(f"檢查 Redbook PDF 標頭失敗 ({doc_id}): {exc}")

        existing_checked += 1
        cand = detect_redbook_change(
            doc_id=doc_id,
            title=title,
            pdf_url=pdf_url,
            remote_updated=remote_updated,
            remote_headers=remote_headers,
            local_pdf_path=local_path,
            state_entry=rb_state.get(doc_id),
        )
        if cand is not None:
            candidates.append(cand)
        elif doc_id not in rb_state:
            # 首次掃描無異動之既有紅皮書，建立基線指紋供下一季比對官網更新日期與 ETag
            rb_state[doc_id] = {
                "title": title,
                "url": pdf_url,
                "filename": local_path.name,
                "last_updated": remote_updated,
                "etag": remote_headers.get("etag"),
                "last_modified": remote_headers.get("last_modified"),
                "content_length": local_path.stat().st_size,
            }
    state["redbooks"] = rb_state

    # 2. 搜尋全新 Redbooks 書號
    discovered_entries: Dict[str, Dict[str, str]] = {}
    search_sources = list(IBM_REDBOOKS_SEARCH_URLS) + [IBM_REDBOOKS_DOCS_URL]
    for search_url in search_sources:
        try:
            status, html = fetcher.get_text(search_url)
            if status == 200:
                for entry in extract_redbook_entries_from_search_html(html):
                    doc_id = entry["doc_id"]
                    if doc_id not in local_redbooks and doc_id not in discovered_entries:
                        discovered_entries[doc_id] = entry
        except Exception as exc:
            warnings.append(f"搜尋 IBM Redbooks 端點失敗 ({search_url}): {exc}")

    # 對新書號檢查摘要頁確認屬於 FlashSystem / SVC 核心範圍且 PDF 確實可下載
    new_inspected = 0
    for doc_id, entry in list(discovered_entries.items())[:max_new_candidates_to_inspect]:
        new_inspected += 1
        abstract_url = entry["abstract_url"]
        pdf_url = entry["pdf_url"]
        title = entry["title"]
        remote_updated = None
        abstract_text = ""

        try:
            status, html = fetcher.get_text(abstract_url)
            if status == 200:
                title = extract_redbook_title(html, fallback=title)
                remote_updated = extract_redbook_revision_date(html)
                abstract_text = _clean_html_text(html)[:3000]
        except Exception:
            continue

        if not is_core_redbook_relevant(title, abstract_text):
            continue

        try:
            remote_headers = fetcher.head_meta(pdf_url)
        except Exception:
            remote_headers = {}

        if remote_headers.get("status_code", 200) >= 400:
            continue

        cand = detect_redbook_change(
            doc_id=doc_id,
            title=title,
            pdf_url=pdf_url,
            remote_updated=remote_updated,
            remote_headers=remote_headers,
            local_pdf_path=None,
            state_entry=rb_state.get(doc_id),
        )
        if cand is not None:
            candidates.append(cand)

    return candidates, {
        "redbooks_existing_checked": existing_checked,
        "redbooks_new_inspected": new_inspected,
    }


def run_scan(
    *,
    web_urls_path: Path = config.RAW_URLS_FILE,
    pdf_dir: Path = config.RAW_PDF_DIR,
    state_file: Path = DEFAULT_STATE_FILE,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    send_email: bool = True,
    check_docs_pdfs: bool = True,
    use_playwright_fallback: bool = True,
    fetcher: Optional[HttpFetcher] = None,
) -> Tuple[ScanPlan, Path, Path]:
    """執行階段一唯讀官網探測，產出 JSON 核准清單與 Markdown 報告"""
    now = datetime.now(timezone.utc).astimezone()
    scan_date = now.strftime("%Y%m%d")
    scanned_at = now.isoformat(timespec="seconds")

    state = load_sync_state(state_file)
    warnings: List[str] = []
    all_candidates: List[UpdateCandidate] = []
    stats: Dict[str, Any] = {}

    owns_fetcher = fetcher is None
    active_fetcher = fetcher or HttpFetcher(use_playwright_fallback=use_playwright_fallback)
    try:
        docs_candidates, docs_stats = probe_ibm_docs(
            fetcher=active_fetcher,
            web_urls_path=web_urls_path,
            pdf_dir=pdf_dir,
            state=state,
            warnings=warnings,
            check_pdfs=check_docs_pdfs,
        )
        all_candidates.extend(docs_candidates)
        stats.update(docs_stats)

        rb_candidates, rb_stats = probe_ibm_redbooks(
            fetcher=active_fetcher,
            pdf_dir=pdf_dir,
            state=state,
            warnings=warnings,
        )
        all_candidates.extend(rb_candidates)
        stats.update(rb_stats)
    finally:
        if owns_fetcher:
            active_fetcher.close()

    stats["total_candidates"] = len(all_candidates)
    stats["new_redbooks"] = sum(
        1 for c in all_candidates if c.source_kind == SourceKind.REDBOOK_PDF and c.change_type == ChangeType.NEW
    )
    stats["revised_redbooks"] = sum(
        1 for c in all_candidates if c.source_kind == SourceKind.REDBOOK_PDF and c.change_type == ChangeType.REVISED
    )
    stats["new_docs_versions"] = sum(
        1 for c in all_candidates if c.source_kind == SourceKind.IBM_DOCS_VERSION
    )
    stats["docs_pdfs_updates"] = sum(
        1 for c in all_candidates if c.source_kind == SourceKind.IBM_DOCS_PDF
    )

    plan = ScanPlan(
        scan_date=scan_date,
        scanned_at=scanned_at,
        candidates=all_candidates,
        warnings=warnings,
        stats=stats,
    )
    plan_path, report_path = save_scan_outputs(plan, output_dir=output_dir)

    state["last_scan_at"] = scanned_at
    save_sync_state(state, state_file=state_file)

    if send_email:
        report_md = report_path.read_text(encoding="utf-8")
        send_scan_email(plan=plan, report_md=report_md, report_path=report_path, plan_path=plan_path)

    return plan, plan_path, report_path


# ==============================================================================
# 報告產出與 Gmail 通知
# ==============================================================================


def render_markdown_report(plan: ScanPlan) -> str:
    """產出人類可讀之繁體中文 Markdown 季度探測報告"""
    lines: List[str] = [
        f"# IBM FlashSystem / SVC 知識庫每季更新探測報告 ({plan.scan_date})",
        "",
        f"- 掃描時間：{plan.scanned_at}",
        f"- 偵測到待審核異動總數：**{len(plan.candidates)}** 項",
        f"- 全新 Redbooks：{plan.stats.get('new_redbooks', 0)} 本",
        f"- 改版 Redbooks：{plan.stats.get('revised_redbooks', 0)} 本",
        f"- IBM Docs 新版本：{plan.stats.get('new_docs_versions', 0)} 個",
        f"- IBM Docs 新增/改版 PDF：{plan.stats.get('docs_pdfs_updates', 0)} 本",
        "",
    ]

    if not plan.candidates:
        lines.append("✅ 本次掃描未發現任何尚未收錄的新版本或改版紅皮書，知識庫已為最新狀態。")
    else:
        sections: Tuple[Tuple[str, Callable[[UpdateCandidate], bool]], ...] = (
            (
                "## 一、改版 IBM Redbooks（需歸檔舊版並替換索引）",
                lambda c: c.source_kind == SourceKind.REDBOOK_PDF and c.change_type == ChangeType.REVISED,
            ),
            (
                "## 二、全新 IBM Redbooks",
                lambda c: c.source_kind == SourceKind.REDBOOK_PDF and c.change_type == ChangeType.NEW,
            ),
            (
                "## 三、IBM Documentation 新機型 / 新版本",
                lambda c: c.source_kind == SourceKind.IBM_DOCS_VERSION,
            ),
            (
                "## 四、IBM Documentation 新增 / 改版 PDF 手冊",
                lambda c: c.source_kind == SourceKind.IBM_DOCS_PDF,
            ),
        )

        for heading, predicate in sections:
            matched = [c for c in plan.candidates if predicate(c)]
            if not matched:
                continue
            lines.append(heading)
            lines.append("")
            lines.append("| ID | 異動 | 標題 | 判定原因 | 連結 |")
            lines.append("| --- | --- | --- | --- | --- |")
            for item in matched:
                badge = "改版" if item.change_type == ChangeType.REVISED else "新增"
                safe_title = item.title.replace("|", " ")
                safe_reason = item.reason.replace("|", " ")
                lines.append(
                    f"| `{item.candidate_id}` | {badge} | {safe_title} | {safe_reason} | {item.url} |"
                )
            lines.append("")

    if plan.warnings:
        lines.append("## 探測過程警告")
        lines.append("")
        for warn in plan.warnings:
            lines.append(f"- {warn}")
        lines.append("")

    lines.extend(
        [
            "## 審核與一鍵入庫步驟",
            "",
            "1. 如需排除特定項目，請開啟對應之 `pending_plan_*.json` 並將該項目改為 `\"approved\": false`。",
            "2. 確認無誤後，在 Finder 雙擊 `Apply_Quarterly_KB_Update.command` 即可自動下載、歸檔舊版、入庫並重建 FTS5。",
            "3. 入庫結束後可依提示順便打包 4 大資料庫資產同步至 IBM Bob。",
            "",
        ]
    )
    return "\n".join(lines)


def save_scan_outputs(plan: ScanPlan, output_dir: Path = DEFAULT_OUTPUT_DIR) -> Tuple[Path, Path]:
    """寫入 JSON 核准清單與 Markdown 報告"""
    output_dir.mkdir(parents=True, exist_ok=True)
    plan_path = output_dir / f"pending_plan_{plan.scan_date}.json"
    report_path = output_dir / f"report_{plan.scan_date}.md"

    plan_path.write_text(json.dumps(plan.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    report_path.write_text(render_markdown_report(plan), encoding="utf-8")
    return plan_path, report_path


def send_scan_email(
    plan: ScanPlan,
    report_md: str,
    report_path: Path,
    plan_path: Path,
) -> bool:
    """沿用既有 .env Gmail SMTP 設定寄送每季探測摘要；未設定時優雅降級僅印出提示"""
    server = os.getenv("SMTP_SERVER", "smtp.gmail.com").strip()
    port = int(os.getenv("SMTP_PORT", "587").strip() or "587")
    username = os.getenv("SMTP_USERNAME", "").strip()
    password = os.getenv("SMTP_PASSWORD", "").strip()
    sender = os.getenv("SENDER_EMAIL", username).strip() or username
    recipient = os.getenv("ALERT_RECIPIENT_EMAIL", sender).strip() or sender

    if not (username and password and sender and recipient):
        print("ℹ️  未設定完整 Gmail SMTP 環境變數，已略過寄信並保留本機報告。")
        return False

    msg = EmailMessage()
    msg["Subject"] = (
        f"[IBM FlashSystem KB] 每季官網更新探測完成 ({plan.scan_date}) - "
        f"發現 {len(plan.candidates)} 項待審核異動"
    )
    msg["From"] = sender
    msg["To"] = recipient
    body = (
        f"本機報告位置：{report_path}\n"
        f"核准清單位置：{plan_path}\n"
        f"確認無誤後請雙擊 Apply_Quarterly_KB_Update.command 執行一鍵入庫。\n\n"
        f"{report_md}"
    )
    msg.set_content(body, subtype="plain", charset="utf-8")

    try:
        if port == 465:
            with smtplib.SMTP_SSL(server, port, timeout=15) as smtp:
                smtp.login(username, password)
                smtp.send_message(msg)
        else:
            with smtplib.SMTP(server, port, timeout=15) as smtp:
                smtp.ehlo()
                smtp.starttls()
                smtp.ehlo()
                smtp.login(username, password)
                smtp.send_message(msg)
        print(f"📧 已透過 Gmail SMTP 寄送摘要通知至 {recipient}")
        return True
    except Exception as exc:
        print(f"⚠️  寄送通知郵件失敗（本機報告仍已安全儲存）: {exc}", file=sys.stderr)
        return False


# ==============================================================================
# 階段二：審核後一鍵入庫 (apply)
# ==============================================================================


def find_latest_plan_file(output_dir: Path = DEFAULT_OUTPUT_DIR) -> Optional[Path]:
    """尋找最新一份 pending_plan_*.json"""
    if not output_dir.is_dir():
        return None
    plans = sorted(output_dir.glob("pending_plan_*.json"))
    return plans[-1] if plans else None


def archive_existing_pdf(pdf_path: Path, archive_dir: Path, stamp: str) -> Path:
    """將即將被改版覆蓋之舊版 PDF 歸檔至 backups/pdfs_archive/（避免覆蓋歷史備份）"""
    archive_dir.mkdir(parents=True, exist_ok=True)
    candidate = archive_dir / f"{pdf_path.stem}_{stamp}{pdf_path.suffix}"
    counter = 1
    while candidate.exists():
        candidate = archive_dir / f"{pdf_path.stem}_{stamp}_{counter}{pdf_path.suffix}"
        counter += 1
    shutil.copy2(pdf_path, candidate)
    return candidate


def append_new_web_urls(web_urls_path: Path, new_urls: Sequence[str]) -> List[str]:
    """將核准的新 IBM Docs 版本 URL 去重附加至 raw_data/web_urls.txt"""
    existing_text = web_urls_path.read_text(encoding="utf-8") if web_urls_path.is_file() else ""
    existing_lines = {line.strip().rstrip("/") for line in existing_text.splitlines() if line.strip()}
    added: List[str] = []
    for url in new_urls:
        norm = url.strip().rstrip("/")
        if norm and norm not in existing_lines:
            added.append(norm)
            existing_lines.add(norm)

    if added:
        sep = "\n" if existing_text.endswith("\n") or not existing_text else "\n\n"
        stamp = datetime.now().strftime("%Y-%m-%d")
        block = f"# ================= 每季自動追蹤新增 ({stamp}) =================\n" + "\n".join(added) + "\n"
        web_urls_path.parent.mkdir(parents=True, exist_ok=True)
        web_urls_path.write_text(existing_text + sep + block, encoding="utf-8")
    return added


def _default_pdf_ingestor(pdf_path: Path, file_hash: str) -> int:
    """預設 PDF 切片與 ChromaDB 寫入器（刪除舊來源後寫入新版）"""
    from ingest_pdfs_only import load_manifest, parse_pdf_fast, save_manifest
    from vector_store import add_chunks_to_db, delete_source_from_db

    stem = pdf_path.stem
    chunks = parse_pdf_fast(pdf_path)
    delete_source_from_db(stem)
    add_chunks_to_db(chunks)

    manifest = load_manifest()
    manifest[stem] = {
        "type": "pdf",
        "filename": pdf_path.name,
        "hash": file_hash,
        "chunks_count": len(chunks),
        "images_count": 0,
    }
    save_manifest(manifest)
    return len(chunks)


def _default_web_url_ingestor(urls: Sequence[str]) -> int:
    """針對核准之新增 IBM Docs URL 執行單點增量爬取與切片寫入"""
    if not urls:
        return 0
    from parser import parse_single_page
    from vector_store import add_chunks_to_db

    total_chunks = 0
    for url in urls:
        res = parse_single_page(url)
        chunks = res.get("chunks", [])
        if chunks:
            add_chunks_to_db(chunks)
            total_chunks += len(chunks)
    return total_chunks


def _default_fts_rebuilder() -> str:
    """預設 FTS5 全文索引重建器"""
    from vector_store import build_authoritative_pdf_fts

    return build_authoritative_pdf_fts()


def apply_scan_plan(
    plan_path: Path,
    *,
    pdf_dir: Path = config.RAW_PDF_DIR,
    archive_dir: Path = DEFAULT_ARCHIVE_DIR,
    web_urls_path: Path = config.RAW_URLS_FILE,
    manifest_path: Path = config.MANIFEST_FILE,
    state_file: Path = DEFAULT_STATE_FILE,
    fetcher: Optional[HttpFetcher] = None,
    pdf_ingestor: Callable[[Path, str], int] = _default_pdf_ingestor,
    web_ingestor: Callable[[Sequence[str]], int] = _default_web_url_ingestor,
    fts_rebuilder: Callable[[], str] = _default_fts_rebuilder,
    skip_web_crawl: bool = False,
) -> Dict[str, Any]:
    """依核准清單執行下載、舊檔歸檔、向量替換、網頁增量與 FTS5 重建"""
    plan = ScanPlan.from_dict(json.loads(plan_path.read_text(encoding="utf-8")))
    state = load_sync_state(state_file)
    manifest = (
        json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest_path.is_file()
        else {}
    )

    stamp = datetime.now().strftime("%Y%m%d")
    applied_at = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

    summary: Dict[str, Any] = {
        "plan_file": str(plan_path),
        "approved_total": 0,
        "skipped_unapproved": 0,
        "pdfs_ingested": [],
        "pdfs_archived": [],
        "pdfs_skipped_same_hash": [],
        "web_urls_added": [],
        "web_chunks_added": 0,
        "errors": [],
        "fts5_db_path": None,
    }

    approved_items: List[UpdateCandidate] = []
    for item in plan.candidates:
        if item.approved:
            approved_items.append(item)
        else:
            summary["skipped_unapproved"] += 1
    summary["approved_total"] = len(approved_items)

    pdf_dir.mkdir(parents=True, exist_ok=True)
    owns_fetcher = fetcher is None
    active_fetcher = fetcher or HttpFetcher(use_playwright_fallback=False)

    new_doc_urls: List[str] = []
    try:
        for item in approved_items:
            if item.source_kind == SourceKind.IBM_DOCS_VERSION:
                new_doc_urls.append(item.url)
                continue

            if item.source_kind in (SourceKind.REDBOOK_PDF, SourceKind.IBM_DOCS_PDF):
                filename = item.local_filename or f"{item.doc_id or 'unknown'}.pdf"
                target_path = pdf_dir / filename
                with tempfile.TemporaryDirectory() as tmp_dir:
                    tmp_pdf = Path(tmp_dir) / filename
                    ok, msg = active_fetcher.download_pdf(item.url, tmp_pdf)
                    if not ok:
                        summary["errors"].append(f"{item.candidate_id}: 下載失敗 ({msg})")
                        continue

                    new_hash = compute_sha256(tmp_pdf)
                    stem = target_path.stem
                    existing_hash = manifest.get(stem, {}).get("hash")
                    if existing_hash and existing_hash == new_hash and target_path.is_file():
                        summary["pdfs_skipped_same_hash"].append(filename)
                    else:
                        if item.change_type == ChangeType.REVISED and target_path.is_file():
                            archived = archive_existing_pdf(target_path, archive_dir, stamp)
                            summary["pdfs_archived"].append(str(archived))

                        shutil.copy2(tmp_pdf, target_path)
                        chunks_count = pdf_ingestor(target_path, new_hash)
                        summary["pdfs_ingested"].append(
                            {"filename": filename, "change_type": item.change_type.value, "chunks": chunks_count}
                        )

                    # 更新狀態檔指紋，確保下次掃描不再重複觸發（redbooks 用 doc_id、docs_pdfs 用 filename 對齊 probe 讀取鍵）
                    if item.source_kind == SourceKind.REDBOOK_PDF:
                        bucket_key = "redbooks"
                        entry_key = item.doc_id or Path(filename).stem
                    else:
                        bucket_key = "docs_pdfs"
                        entry_key = filename
                    state.setdefault(bucket_key, {})[entry_key] = {
                        "title": item.title,
                        "url": item.url,
                        "filename": filename,
                        "last_updated": item.remote_updated,
                        "etag": item.remote_etag,
                        "last_modified": item.remote_last_modified,
                        "content_length": target_path.stat().st_size,
                        "sha256": new_hash,
                        "last_synced_at": applied_at,
                    }
    finally:
        if owns_fetcher:
            active_fetcher.close()

    if new_doc_urls:
        added_urls = append_new_web_urls(web_urls_path, new_doc_urls)
        summary["web_urls_added"] = added_urls
        if added_urls and not skip_web_crawl:
            try:
                summary["web_chunks_added"] = web_ingestor(added_urls)
            except Exception as exc:
                summary["errors"].append(f"增量網頁爬取失敗: {exc}")

    # 自動重建 FTS5 全文索引
    try:
        summary["fts5_db_path"] = fts_rebuilder()
    except Exception as exc:
        summary["errors"].append(f"重建 FTS5 全文索引失敗: {exc}")

    state["last_apply_at"] = applied_at
    save_sync_state(state, state_file=state_file)
    return summary


# ==============================================================================
# 命令列入口
# ==============================================================================


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="quarterly_kb_sync.py",
        description="IBM FlashSystem / SVC 知識庫每季官網探測與審核後增量更新工具",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="唯讀探測 IBM Documentation 與 Redbooks，產出待審核清單與報告")
    p_scan.add_argument("--no-email", action="store_true", help="僅產出本機報告，不寄送 Gmail 通知")
    p_scan.add_argument("--skip-docs-pdfs", action="store_true", help="略過 IBM Docs ?topic=download-pdf 掃描")
    p_scan.add_argument("--no-playwright", action="store_true", help="停用 Playwright 動態渲染回退")
    p_scan.add_argument("--output-dir", type=str, default=str(DEFAULT_OUTPUT_DIR), help="報告與核准清單輸出目錄")
    p_scan.add_argument("--json", action="store_true", help="以 JSON 格式印出摘要")

    p_apply = sub.add_parser("apply", help="依審核後之 pending_plan JSON 執行下載、歸檔、入庫與重建 FTS5")
    p_apply.add_argument("--plan", type=str, default="", help="指定 pending_plan JSON 路徑（預設自動選最新一份）")
    p_apply.add_argument("--skip-web-crawl", action="store_true", help="僅更新 web_urls.txt，暫不執行網頁增量爬取")
    p_apply.add_argument("--json", action="store_true", help="以 JSON 格式印出執行摘要")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.command == "scan":
        plan, plan_path, report_path = run_scan(
            output_dir=Path(args.output_dir),
            send_email=not args.no_email,
            check_docs_pdfs=not args.skip_docs_pdfs,
            use_playwright_fallback=not args.no_playwright,
        )
        if args.json:
            print(
                json.dumps(
                    {
                        "scan_date": plan.scan_date,
                        "stats": plan.stats,
                        "plan_path": str(plan_path),
                        "report_path": str(report_path),
                        "warnings": plan.warnings,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            print("=" * 68)
            print(f"🔎 IBM FlashSystem / SVC 每季官網探測完成 ({plan.scan_date})")
            print("=" * 68)
            print(f"  待審核異動總數  ：{len(plan.candidates)} 項")
            print(f"  ├─ 改版 Redbooks：{plan.stats.get('revised_redbooks', 0)} 本")
            print(f"  ├─ 全新 Redbooks：{plan.stats.get('new_redbooks', 0)} 本")
            print(f"  ├─ Docs 新版本  ：{plan.stats.get('new_docs_versions', 0)} 個")
            print(f"  └─ Docs PDF 異動：{plan.stats.get('docs_pdfs_updates', 0)} 本")
            print(f"\n📄 Markdown 報告：{report_path}")
            print(f"📋 JSON 核准清單：{plan_path}")
            print("💡 確認報告無誤後，請雙擊 Apply_Quarterly_KB_Update.command 執行一鍵入庫。")
            print("=" * 68)
        return 0

    if args.command == "apply":
        plan_path = Path(args.plan) if args.plan else find_latest_plan_file()
        if plan_path is None or not plan_path.is_file():
            print("❌ 找不到可執行的 pending_plan_*.json，請先執行 scan 指令。", file=sys.stderr)
            return 1

        summary = apply_scan_plan(
            plan_path,
            skip_web_crawl=args.skip_web_crawl,
        )
        if args.json:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
        else:
            print("=" * 68)
            print("✅ 每季知識庫審核入庫作業完成")
            print("=" * 68)
            print(f"  核准項目數      ：{summary['approved_total']}（未核准略過 {summary['skipped_unapproved']}）")
            print(f"  成功入庫 PDF    ：{len(summary['pdfs_ingested'])} 本")
            print(f"  已歸檔舊版 PDF  ：{len(summary['pdfs_archived'])} 本")
            print(f"  雜湊相同略過    ：{len(summary['pdfs_skipped_same_hash'])} 本")
            print(f"  新增 Docs 版本  ：{len(summary['web_urls_added'])} 個（新增網頁 {summary['web_chunks_added']} Chunks）")
            print(f"  FTS5 全文索引   ：{summary['fts5_db_path']}")
            if summary["errors"]:
                print("\n⚠️  部分項目發生錯誤：")
                for err in summary["errors"]:
                    print(f"  - {err}")
            print("=" * 68)
        return 0 if not summary["errors"] else 2

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
