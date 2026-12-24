"""
IBM Fix Central / Storage Virtualize Release Notes 三軌結構化擷取與解析引擎
三軌架構：
- 軌道一（主力免擋）：IBM Search JSON API 公開 APAR 與 Known Issues/Fixed-in 文件 + 既有庫回填 + IBM Docs Known Issues
- 軌道二（自動偵測）：探測 public.dhe.ibm.com:443 連通性，可通即自動下載並解析各版本 *_releasenotes.html
- 軌道三（本機備援）：掃描 raw_data/release_notes/（或指定目錄）之手動下載 HTML/MD/TXT 檔案並以同套解析器入庫

全程獨立寫入 SupportStore，支援斷點續傳、去重與每 100 筆 WAL 強制刷盤，零影響既有 16 GB 主向量庫。
"""

from __future__ import annotations

import json
import re
import socket
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

import config
from support_crawler import (
    DEFAULT_USER_AGENT,
    IBMSupportCrawler,
    _VERSION_PATTERN,
    derive_doc_id,
    html_to_clean_markdown,
    parse_date_to_iso,
    parse_support_html_to_document,
)
from support_store import (
    IssueStatus,
    ReleaseNoteIssue,
    SupportDocument,
    SupportStore,
    extract_exact_ids,
    get_support_store,
)
from support_sync import _acquire_sync_lock, load_support_sources

_PTF_HEADER_PATTERN = re.compile(r"\b([89]\.\d+\.\d+\.\d+)\b")
_STREAM_PATTERN = re.compile(r"\b([89]\.\d+\.\d+)\b")
_DHE_FILENAME_STREAM = re.compile(r"(?:^|/)([89])(\d)(\d)?_releasenotes\.html?$", re.IGNORECASE)
_DHE_VALID_FILENAME = re.compile(r"^(?:8[4-9]|9\d)\d?_releasenotes\.html?$", re.IGNORECASE)

_FIXED_HEADING_MARKERS = (
    "problems fixed",
    "fixes included",
    "issues fixed",
    "issues resolved",
    "security issues resolved",
    "apars resolved",
    "fixed in",
    "resolved issues",
    "security fixes",
    "apar fixes",
    "what is fixed",
    "corrections",
)
_OPEN_HEADING_MARKERS = (
    "known issues",
    "known problems",
    "open issues",
    "open problems",
    "unresolved",
    "known defects",
    "issues not yet",
)
_RESTRICTION_HEADING_MARKERS = (
    "limitations",
    "restrictions",
    "caveats",
    "unsupported",
)

_COMPONENT_HINTS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("Replication", ("replication", "hyperswap", "metro mirror", "global mirror", "partnership", "pbha", "pbr", "3-site")),
    ("Security", ("cve-", "ssh", "tls", "openssl", "kerberos", "ldap", "certificate", "vulnerability", "auth")),
    ("GUI/REST", ("gui", "rest api", "management gui", "web", "browser")),
    ("NVMe/FCM", ("nvme", "fcm", "flashcore", "drive", "mdisk", "array", "raid", "pool")),
    ("Host/FC/iSCSI", ("fc ", "fibre channel", "iscsi", "wwpn", "host", "scsi", "alua", "multipath")),
    ("Upgrade", ("upgrade", "downgrade", "code level", "ptf", "concurrent")),
    ("Snapshot/SGC", ("snapshot", "safeguarded", "flashcopy", "volume group", "thin-clone")),
)


def infer_component(text: str) -> str:
    """依問題描述關鍵字推斷 Storage Virtualize 子系統元件分類。"""
    lower = (text or "").lower()
    for comp, keywords in _COMPONENT_HINTS:
        if any(k in lower for k in keywords):
            return comp
    return "General"


def infer_release_stream(title: str, source_url: str, fallback_version: str = "") -> str:
    """從檔名、URL、標題或版本號推導 3 碼版本流（如 9.1.3、8.7.0；支援 87_releasenotes -> 8.7.0）。"""
    m_dhe = _DHE_FILENAME_STREAM.search(source_url or "")
    if m_dhe:
        minor2 = m_dhe.group(3) if m_dhe.group(3) is not None else "0"
        return f"{m_dhe.group(1)}.{m_dhe.group(2)}.{minor2}"
    for blob in (title, source_url, fallback_version):
        m = _STREAM_PATTERN.search(blob or "")
        if m:
            return m.group(1)
    return "unknown"


def _classify_section_heading(heading_text: str) -> Optional[IssueStatus]:
    """判斷章節標題屬於已修正、尚未修正已知問題或限制條款。"""
    lower = (heading_text or "").lower()
    if any(m in lower for m in _OPEN_HEADING_MARKERS):
        return "open_known_issue"
    if any(m in lower for m in _RESTRICTION_HEADING_MARKERS):
        return "restriction"
    if any(m in lower for m in _FIXED_HEADING_MARKERS):
        return "fixed"
    return None


def parse_release_note_html(
    html: str,
    source_url: str,
    product_codes: Sequence[str] = (),
) -> Tuple[SupportDocument, List[ReleaseNoteIssue]]:
    """
    解析 Release Note HTML（適用 DHE *_releasenotes.html、本機匯入 HTML 與 IBM Docs 頁面），
    精準切分每一小版本（PTF）的「已修正問題 (fixed)」與「尚未修正問題 (open_known_issue / restriction)」。
    """
    doc = parse_support_html_to_document(
        url=source_url,
        html=html,
        product_codes=list(product_codes),
        default_type="release_notes",
    )
    doc.doc_type = "release_notes"

    stream = infer_release_stream(doc.title, source_url)
    soup = BeautifulSoup(html, "html.parser")
    for noisy in soup(["script", "style", "noscript", "nav", "footer"]):
        noisy.decompose()
    container = soup.find("main") or soup.body or soup

    current_version = "stream_open"
    current_status: Optional[IssueStatus] = None
    issues: List[ReleaseNoteIssue] = []
    seen_uids: set[str] = set()

    def _add_issue(raw_text: str, status: IssueStatus, ptf_ver: str) -> None:
        cleaned = re.sub(r"\s+", " ", raw_text or "").strip()
        if len(cleaned) < 12:
            return
        ids = extract_exact_ids(cleaned)
        apar_id = ids[0] if ids else ""
        resolved_stream = stream if stream != "unknown" else infer_release_stream(cleaned, source_url, ptf_ver)
        issue = ReleaseNoteIssue(
            doc_id=doc.doc_id,
            release_stream=resolved_stream,
            ptf_version=ptf_ver,
            status=status,
            apar_id=apar_id,
            component=infer_component(cleaned),
            summary=cleaned[:1200],
            product_codes=list(product_codes),
            source_url=source_url,
        )
        if issue.issue_uid not in seen_uids:
            seen_uids.add(issue.issue_uid)
            issues.append(issue)

    for tag in container.find_all(["h1", "h2", "h3", "h4", "h5", "li", "tr"]):
        tag_name = tag.name.lower()
        text = tag.get_text(" ", strip=True)
        if not text:
            continue

        if tag_name in ("h1", "h2", "h3", "h4", "h5"):
            m_ver = _PTF_HEADER_PATTERN.search(text)
            if m_ver:
                current_version = m_ver.group(1)
            sec_status = _classify_section_heading(text)
            if sec_status is not None:
                current_status = sec_status
                if sec_status in ("open_known_issue", "restriction") and not m_ver:
                    current_version = "stream_open"
            elif m_ver and current_status is None:
                # 僅以版本號做小節標題（例如 "9.1.3.4"）時，預設其下條目為該版修正清單
                current_status = "fixed"
            continue

        if current_status is None:
            continue

        if tag_name == "li":
            # 若 li 內含子列表，僅取自身文字避免重複
            if tag.find(["ul", "ol"]):
                continue
            _add_issue(text, current_status, current_version)
        elif tag_name == "tr":
            # 若此 <tr> 位於外層 <td> 內嵌詳情子表，略過避免重複（外層 <tr> 已包含完整詳情）
            if tag.find_parent("td") is not None:
                continue
            direct_ths = tag.find_all("th", recursive=False)
            direct_tds = tag.find_all("td", recursive=False)
            if direct_ths and not direct_tds:
                continue
            cells = [re.sub(r"\s+", " ", c.get_text(" ", strip=True)) for c in (direct_tds or direct_ths)]
            if not cells:
                continue
            row_text = " | ".join(c for c in cells if c)
            # 若表格列自帶版本號（例如固定 4 碼 PTF 欄位），優先採用該列版本號
            row_ver = current_version
            m_row_ver = _PTF_HEADER_PATTERN.search(row_text)
            if m_row_ver and current_status == "fixed":
                row_ver = m_row_ver.group(1)
            _add_issue(row_text, current_status, row_ver)

    return doc, issues


def extract_svapar_rows_from_markdown(doc: SupportDocument) -> List[ReleaseNoteIssue]:
    """
    從已儲存於本地 support_documents 的 Release Notes / APAR 總表 Markdown 中，
    精準抽出所有含 SVAPAR- / HU / IJ / DT / CVE 編號的表格資料列（含嵌套 Symptom/Environment/Trigger/Workaround）。
    此函式可於純離線狀態秒級回填，無須重新爬網。
    """
    issues: List[ReleaseNoteIssue] = []
    seen_uids: set[str] = set()
    stream = infer_release_stream(doc.title, doc.url)
    current_status: IssueStatus = "fixed"

    for raw_line in (doc.markdown_body or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#"):
            sec = _classify_section_heading(line)
            if sec is not None:
                current_status = sec
            continue
        if not line.startswith("|"):
            continue
        ids = extract_exact_ids(line)
        if not ids:
            continue
        # 清理 Markdown 表格管線與多餘空白，保留可讀文字
        cells = [c.strip() for c in line.strip("|").split("|") if c.strip()]
        cleaned = re.sub(r"\s+", " ", " | ".join(cells)).strip()
        if len(cleaned) < 20:
            continue
        m_ver = _PTF_HEADER_PATTERN.search(cleaned)
        ptf_ver = m_ver.group(1) if m_ver else ("stream_open" if current_status != "fixed" else stream)
        resolved_stream = stream if stream != "unknown" else infer_release_stream(cleaned, doc.url, ptf_ver)
        issue = ReleaseNoteIssue(
            doc_id=doc.doc_id,
            release_stream=resolved_stream,
            ptf_version=ptf_ver,
            status=current_status,
            apar_id=ids[0],
            component=infer_component(cleaned),
            summary=cleaned[:1200],
            product_codes=doc.product_codes,
            source_url=doc.url,
        )
        if issue.issue_uid not in seen_uids:
            seen_uids.add(issue.issue_uid)
            issues.append(issue)
    return issues


def reparse_stored_release_notes_offline(store: Optional[SupportStore] = None) -> Dict[str, int]:
    """純離線重新解析本地所有已入庫之 Release Notes 與 APAR 總表，補齊全部 SVAPAR/APAR 結構化條目。"""
    active_store = store or get_support_store()
    totals = {"docs_scanned": 0, "added": 0, "updated": 0, "skipped": 0}
    with active_store._connect() as conn:
        rows = conn.execute(
            "SELECT * FROM support_documents WHERE doc_type IN ('release_notes', 'apar')"
        ).fetchall()
    for row in rows:
        totals["docs_scanned"] += 1
        sdoc = SupportDocument(
            doc_id=row["doc_id"],
            doc_type=row["doc_type"],
            title=row["title"],
            url=row["url"],
            product_codes=json.loads(row["product_codes"] or "[]"),
            affected_versions=json.loads(row["affected_versions"] or "[]"),
            fixed_versions=json.loads(row["fixed_versions"] or "[]"),
            apar_cve_ids=json.loads(row["apar_cve_ids"] or "[]"),
            published_date=row["published_date"],
            modified_date=row["modified_date"],
            markdown_body=row["markdown_body"],
            content_hash=row["content_hash"],
        )
        extracted = extract_svapar_rows_from_markdown(sdoc)
        if extracted:
            st = active_store.upsert_release_note_issues(extracted)
            totals["added"] += st["added"]
            totals["updated"] += st["updated"]
            totals["skipped"] += st["skipped"]
    active_store.flush_wal()
    return totals


def extract_issues_from_support_document(doc: SupportDocument) -> List[ReleaseNoteIssue]:
    """
    從單篇 IBM Support 文件（公開 APAR / Flash / Security Bulletin / Known Issue）
    抽取結構化的「已修正 (fixed)」與「尚未修正 (open_known_issue)」條目。
    """
    issues: List[ReleaseNoteIssue] = []
    title_lower = doc.title.lower()
    body_lower = doc.markdown_body.lower()
    ids = doc.apar_cve_ids or extract_exact_ids(f"{doc.title}\n{doc.markdown_body}")
    primary_id = ids[0] if ids else ""

    # 萃取精要摘要（標題 + 正文前段）
    snippet = re.sub(r"\s+", " ", doc.markdown_body).strip()[:450]
    summary = f"{doc.title} — {snippet}" if snippet else doc.title
    comp = infer_component(f"{doc.title} {snippet}")

    # 1. 若明確記載修復版本，為每個修復版本建立 fixed 條目
    for fver in doc.fixed_versions[:6]:
        stream = infer_release_stream(doc.title, doc.url, fver)
        issues.append(
            ReleaseNoteIssue(
                doc_id=doc.doc_id,
                release_stream=stream,
                ptf_version=fver,
                status="fixed",
                apar_id=primary_id,
                component=comp,
                summary=summary[:1200],
                product_codes=doc.product_codes,
                source_url=doc.url,
            )
        )

    # 2. 若尚無修復版本，或內文明確標示為 Known Issue / Workaround / Open / Action Required，建立 open_known_issue 條目
    is_open_signal = any(
        k in title_lower or k in body_lower[:1500]
        for k in ("known issue", "workaround", "no fix", "not yet fixed", "action required", "unresolved", "limitation")
    )
    if (not doc.fixed_versions and (primary_id or doc.doc_type in ("flash", "security_bulletin", "apar"))) or is_open_signal:
        stream_hint = doc.affected_versions[0] if doc.affected_versions else ""
        stream = infer_release_stream(doc.title, doc.url, stream_hint)
        ptf_ver = doc.affected_versions[0] if doc.affected_versions else "stream_open"
        issues.append(
            ReleaseNoteIssue(
                doc_id=doc.doc_id,
                release_stream=stream,
                ptf_version=ptf_ver,
                status="open_known_issue",
                apar_id=primary_id,
                component=comp,
                summary=summary[:1200],
                product_codes=doc.product_codes,
                source_url=doc.url,
            )
        )

    return issues


def probe_dhe_reachable(host: str = "public.dhe.ibm.com", port: int = 443, timeout: float = 4.0) -> bool:
    """快速探測 public.dhe.ibm.com:443 在當前網路環境是否可連通。"""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _search_ibm_api_custom(
    query: str,
    filter_expr: str,
    page_num: int,
    page_size: int = 20,
    timeout_seconds: float = 20.0,
) -> List[Dict[str, Any]]:
    """呼叫 IBM Search JSON API 執行自訂條件之公開 APAR / Known Issues 查詢。"""
    params = {
        "query": query,
        "nr": str(page_size),
        "fr": str(max(0, (page_num - 1) * page_size)),
        "sortby": "-dcdate",
        "scope": "dblue",
        "rmdt": "dcdate,scope",
        "disableGrouping": "title_snippet",
        "filter": filter_expr,
        "sm": "true",
    }
    headers = {"User-Agent": DEFAULT_USER_AGENT, "Accept": "application/json"}
    with httpx.Client(timeout=timeout_seconds, follow_redirects=True, headers=headers) as client:
        resp = client.get(IBMSupportCrawler.IBM_SEARCH_API_URL, params=params)
        resp.raise_for_status()
        payload = resp.json()

    sr = ((payload.get("resultset") or {}).get("searchresults") or {})
    entries: List[Dict[str, Any]] = []
    for item in sr.get("searchresultlist") or []:
        url = str(item.get("url") or "").strip()
        title = str(item.get("title") or "").strip()
        if not url or not title or "/support/pages/node/" not in url:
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


def run_release_notes_sync(
    trigger_source: str = "cli",
    force_full: bool = False,
    local_dir: Optional[Path] = None,
    enable_track1_apar: bool = True,
    enable_track2_dhe: bool = True,
    enable_track3_local: bool = True,
    commit_batch_size: int = 100,
    store: Optional[SupportStore] = None,
    crawler: Optional[IBMSupportCrawler] = None,
    sources_file: Optional[Path] = None,
    lock_file: Optional[Path] = None,
    dhe_probe_fn: Optional[Any] = None,
    api_search_fn: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    執行三軌 Release Notes 與 APAR 結構化同步：
    - 軌道一：IBM Search API 公開 APAR + Known Issues 抓取與既有 Support 庫結構化回填
    - 軌道二：自動探測 public.dhe.ibm.com:443，可通即抓取全部版本流 *_releasenotes.html
    - 軌道三：掃描本機 raw_data/release_notes/ 目錄之 HTML/MD/TXT 檔案並結構化入庫
    """
    active_store = store or get_support_store()
    sources_cfg = load_support_sources(sources_file)
    rn_cfg = sources_cfg.get("release_notes_sources") or {}
    delay_cfg = sources_cfg.get("request_delay_seconds", [1.2, 2.0])
    active_crawler = crawler or IBMSupportCrawler(delay_range=(float(delay_cfg[0]), float(delay_cfg[1])))
    all_tcs = [str(p.get("tc", "")).upper() for p in sources_cfg.get("products", []) if p.get("tc")]

    active_lock = Path(lock_file or config.SUPPORT_SYNC_LOCK_FILE)
    probe_fn = dhe_probe_fn or probe_dhe_reachable
    search_fn = api_search_fn or _search_ibm_api_custom

    with _acquire_sync_lock(active_lock):
        if force_full:
            active_store.reset_checkpoints(prefix="rn_")

        run_id = active_store.start_sync_run(trigger_source=f"release_notes:{trigger_source}")
        counts = {
            "docs_added": 0,
            "docs_updated": 0,
            "docs_skipped": 0,
            "issues_added": 0,
            "issues_updated": 0,
            "issues_skipped": 0,
            "errors": 0,
        }
        dhe_reachable = False
        errors: List[str] = []
        written_since_flush = 0

        def _maybe_flush(cp_key: str, cursor_page: int, last_id: str, delta: int) -> None:
            nonlocal written_since_flush
            written_since_flush += delta
            if commit_batch_size > 0 and written_since_flush >= commit_batch_size:
                active_store.flush_wal()
                active_store.upsert_checkpoint(
                    cp_key, status="in_progress", cursor_page=cursor_page, last_doc_id=last_id, run_id=run_id
                )
                written_since_flush = 0
                print(
                    f"[ReleaseNotesSync 批次落盤] issues_added={counts['issues_added']} "
                    f"docs_added={counts['docs_added']} errors={counts['errors']} ({cp_key})",
                    flush=True,
                )

        try:
            # ================= 軌道一：既有 Support 文件結構化回填 + IBM Search API 公開 APAR/Known Issues =================
            if enable_track1_apar:
                # 1A. 先對既有 support_documents（Flashes / Security Bulletins / APARs）回填結構化 release_note_issues
                with active_store._connect() as conn:
                    existing_rows = conn.execute(
                        "SELECT * FROM support_documents WHERE doc_type IN ('flash', 'security_bulletin', 'apar')"
                    ).fetchall()
                for row in existing_rows:
                    sdoc = SupportDocument(
                        doc_id=row["doc_id"],
                        doc_type=row["doc_type"],
                        title=row["title"],
                        url=row["url"],
                        product_codes=json.loads(row["product_codes"] or "[]"),
                        affected_versions=json.loads(row["affected_versions"] or "[]"),
                        fixed_versions=json.loads(row["fixed_versions"] or "[]"),
                        apar_cve_ids=json.loads(row["apar_cve_ids"] or "[]"),
                        published_date=row["published_date"],
                        modified_date=row["modified_date"],
                        markdown_body=row["markdown_body"],
                        content_hash=row["content_hash"],
                    )
                    extracted = extract_issues_from_support_document(sdoc)
                    istats = active_store.upsert_release_note_issues(extracted)
                    counts["issues_added"] += istats["added"]
                    counts["issues_updated"] += istats["updated"]
                    counts["issues_skipped"] += istats["skipped"]
                    _maybe_flush("rn_track1:backfill", 1, sdoc.doc_id, istats["added"] + istats["updated"])

                # 1A-2. 直接抓取官方 IBM Storage Virtualize APARs 總表 (node/6340241，806 KB 公開 APAR 寶庫)
                master_apar_url = "https://www.ibm.com/support/pages/node/6340241"
                master_cp_key = "rn_track1:master_apar_6340241"
                master_cp = active_store.get_checkpoint(master_cp_key)
                if force_full or not (master_cp and master_cp.get("status") == "done"):
                    try:
                        m_html = active_crawler.fetch_html(master_apar_url)
                        m_doc, m_issues = parse_release_note_html(m_html, master_apar_url, product_codes=all_tcs)
                        m_doc.doc_type = "apar"
                        dres = active_store.upsert_document(m_doc)
                        counts[f"docs_{dres}"] += 1
                        istats = active_store.upsert_release_note_issues(m_issues)
                        counts["issues_added"] += istats["added"]
                        counts["issues_updated"] += istats["updated"]
                        counts["issues_skipped"] += istats["skipped"]
                        active_store.flush_wal()
                        active_store.upsert_checkpoint(
                            master_cp_key, status="done", last_doc_id=m_doc.doc_id, run_id=run_id
                        )
                    except Exception as m_err:
                        counts["errors"] += 1
                        errors.append(f"track1 master_apar: {m_err}")

                # 1B. 透過 IBM Search JSON API 補抓公開 APAR 與 Known Issues
                for qcfg in rn_cfg.get("apar_search_queries") or []:
                    qkey = f"rn_track1:{qcfg.get('key', 'apar')}"
                    cp = active_store.get_checkpoint(qkey)
                    start_page = 1
                    if not force_full and cp:
                        if cp.get("status") == "done":
                            continue
                        if int(cp.get("cursor_page") or 0) >= 1:
                            start_page = int(cp["cursor_page"])

                    max_pages = int(qcfg.get("max_pages", 10))
                    current_page = start_page
                    active_store.upsert_checkpoint(qkey, status="in_progress", cursor_page=start_page, run_id=run_id)
                    try:
                        last_did = ""
                        for page_num in range(start_page, max_pages + 1):
                            current_page = page_num
                            entries = search_fn(
                                str(qcfg.get("query", "APAR")),
                                str(qcfg.get("filter", "(language:en)")),
                                page_num,
                                20,
                            )
                            if not entries:
                                break
                            for entry in entries:
                                did = entry["doc_id"]
                                last_did = did
                                existing_meta = active_store.get_document_meta(did)
                                if not force_full and existing_meta is not None:
                                    counts["docs_skipped"] += 1
                                    continue
                                try:
                                    doc = active_crawler.fetch_document(
                                        url=entry["url"],
                                        product_codes=all_tcs,
                                        default_type="apar",
                                        published_date=entry.get("modified_date", ""),
                                    )
                                    dres = active_store.upsert_document(doc)
                                    counts[f"docs_{dres}"] += 1
                                    istats = active_store.upsert_release_note_issues(
                                        extract_issues_from_support_document(doc)
                                    )
                                    counts["issues_added"] += istats["added"]
                                    counts["issues_updated"] += istats["updated"]
                                    counts["issues_skipped"] += istats["skipped"]
                                    _maybe_flush(qkey, page_num, did, 1 + istats["added"] + istats["updated"])
                                except Exception as doc_err:
                                    counts["errors"] += 1
                                    errors.append(f"track1 doc {entry.get('url')}: {doc_err}")
                            current_page = page_num + 1
                            active_store.upsert_checkpoint(
                                qkey, status="in_progress", cursor_page=current_page, last_doc_id=last_did, run_id=run_id
                            )
                        active_store.upsert_checkpoint(
                            qkey, status="done", cursor_page=max_pages + 1, last_doc_id=last_did, run_id=run_id
                        )
                    except Exception as q_err:
                        counts["errors"] += 1
                        errors.append(f"track1 {qkey}: {q_err}")
                        active_store.upsert_checkpoint(
                            qkey, status="failed", cursor_page=current_page, run_id=run_id, error_message=str(q_err)[:300]
                        )

            # ================= 軌道二：DHE 自動連通偵測與目錄動態探索補抓 =================
            if enable_track2_dhe:
                dhe_reachable = bool(probe_fn())
                if dhe_reachable:
                    dhe_base = str(rn_cfg.get("dhe_base_url", "https://public.dhe.ibm.com/storage/san/sanvc/release_notes/"))
                    stream_files: List[str] = list(rn_cfg.get("known_dhe_streams") or [])
                    try:
                        idx_html = active_crawler.fetch_html(dhe_base)
                        idx_soup = BeautifulSoup(idx_html, "html.parser")
                        discovered = sorted(
                            {
                                str(a.get("href", "")).strip()
                                for a in idx_soup.find_all("a", href=True)
                                if _DHE_VALID_FILENAME.match(str(a.get("href", "")).strip())
                            }
                        )
                        if discovered:
                            stream_files = discovered
                    except Exception:
                        pass

                    for fname in stream_files:
                        rn_url = urljoin(dhe_base, str(fname))
                        did = derive_doc_id(rn_url)
                        cp_key = f"rn_track2:{did}"
                        cp = active_store.get_checkpoint(cp_key)
                        if not force_full and cp and cp.get("status") == "done":
                            counts["docs_skipped"] += 1
                            continue
                        try:
                            html = active_crawler.fetch_html(rn_url)
                            doc, parsed_issues = parse_release_note_html(html, rn_url, product_codes=all_tcs)
                            dres = active_store.upsert_document(doc)
                            counts[f"docs_{dres}"] += 1
                            istats = active_store.upsert_release_note_issues(parsed_issues)
                            counts["issues_added"] += istats["added"]
                            counts["issues_updated"] += istats["updated"]
                            counts["issues_skipped"] += istats["skipped"]
                            _maybe_flush(cp_key, 1, did, 1 + istats["added"] + istats["updated"])
                            active_store.upsert_checkpoint(cp_key, status="done", last_doc_id=did, run_id=run_id)
                        except Exception as dhe_err:
                            counts["errors"] += 1
                            errors.append(f"track2 {rn_url}: {dhe_err}")
                            active_store.upsert_checkpoint(
                                cp_key, status="failed", last_doc_id=did, run_id=run_id, error_message=str(dhe_err)[:300]
                            )

            # ================= 軌道三：本機備援目錄匯入 =================
            if enable_track3_local:
                import_dir = Path(local_dir) if local_dir else (config.BASE_DIR / str(rn_cfg.get("local_import_dir", "raw_data/release_notes")))
                if import_dir.is_dir():
                    for fpath in sorted(import_dir.iterdir()):
                        if not fpath.is_file() or fpath.suffix.lower() not in (".html", ".htm", ".txt", ".md"):
                            continue
                        local_url = f"file://{fpath.resolve()}"
                        try:
                            raw_text = fpath.read_text(encoding="utf-8", errors="ignore")
                            html_payload = raw_text if fpath.suffix.lower() in (".html", ".htm") else f"<html><body><main><h1>{fpath.stem}</h1><pre>{raw_text}</pre></main></body></html>"
                            doc, parsed_issues = parse_release_note_html(html_payload, local_url, product_codes=all_tcs)
                            dres = active_store.upsert_document(doc)
                            counts[f"docs_{dres}"] += 1
                            istats = active_store.upsert_release_note_issues(parsed_issues)
                            counts["issues_added"] += istats["added"]
                            counts["issues_updated"] += istats["updated"]
                            counts["issues_skipped"] += istats["skipped"]
                            _maybe_flush(f"rn_track3:{fpath.name}", 1, doc.doc_id, 1 + istats["added"] + istats["updated"])
                        except Exception as loc_err:
                            counts["errors"] += 1
                            errors.append(f"track3 {fpath.name}: {loc_err}")

            active_store.flush_wal()
            final_status = "success" if counts["errors"] == 0 else "partial"
            active_store.finish_sync_run(
                run_id=run_id,
                status=final_status,
                added_count=counts["docs_added"] + counts["issues_added"],
                updated_count=counts["docs_updated"] + counts["issues_updated"],
                skipped_count=counts["docs_skipped"] + counts["issues_skipped"],
                error_message=" | ".join(errors[:10]),
            )
            return {
                "run_id": run_id,
                "status": final_status,
                "dhe_reachable": dhe_reachable,
                "counts": counts,
                "errors": errors[:10],
            }
        except Exception as fatal_err:
            active_store.finish_sync_run(run_id=run_id, status="failed", error_message=str(fatal_err)[:500])
            raise
