"""
去重與 TOC 導覽列清洗邏輯單元測試
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from parser import (
    compute_chunk_dedup_hash,
    extract_clean_page_content,
    is_toc_nav_chunk,
    strip_ibm_boilerplate,
)
from scripts.dedup_and_clean_vector_db import extract_version_rank, parse_version_tuple


def test_is_toc_nav_chunk_blocks_sidebar_links() -> None:
    """應攔截含大量 /docs/en/ 連結的左側目錄樹垃圾切片。"""
    toc_chunk = (
        "- [CMMVC6007E](/docs/en/sanvolumecontroller/9.1.1?topic=messages-cmmvc6007e)\n"
        "- [CMMVC6008E](/docs/en/sanvolumecontroller/9.1.1?topic=messages-cmmvc6008e)\n"
        "- [CMMVC6009E](/docs/en/sanvolumecontroller/9.1.1?topic=messages-cmmvc6009e)\n"
        "- [CMMVC6010E](/docs/en/sanvolumecontroller/9.1.1?topic=messages-cmmvc6010e)"
    )
    assert is_toc_nav_chunk(toc_chunk) is True


def test_is_toc_nav_chunk_blocks_ibm_chrome_header() -> None:
    """應攔截 IBM Docs 頁首導覽外框切片。"""
    chrome_chunk = (
        "My IBM\nLog in\nDark mode\nClose table of contents\n"
        "Change version\n9.2.0 9.1.3 9.1.2\nShow full table of contents\nFilter on titles"
    )
    assert is_toc_nav_chunk(chrome_chunk) is True


def test_is_toc_nav_chunk_keeps_real_technical_content() -> None:
    """含少量連結但具備實質錯誤排查說明的技術本文不應被誤殺。"""
    tech_chunk = (
        "## CMMVC8709E\n"
        "Explanation: The Safeguarded backup cannot be restored while another restore is active.\n"
        "User Response: Run `lsvolumegroupbackup` and wait for the pending operation to complete. "
        "See [Restoring Safeguarded copies](/docs/en/flashsystem-9x00/9.1.0?topic=restore) for details."
    )
    assert is_toc_nav_chunk(tech_chunk) is False


def test_is_toc_nav_chunk_keeps_error_doc_with_related_links() -> None:
    """含 3 個以上 Related links 但同時包含實質錯誤排查本文的切片應保留，不可誤殺。"""
    mixed_chunk = (
        "command to enable new hardware that is faulty, unsupported, or incompletely installed.\n"
        "## User response\n"
        "Follow service procedures as prompted by the management GUI to correct the hardware configuration.\n"
        "- [Link 1](/docs/en/sanvolumecontroller/9.1.0?topic=a)\n"
        "- [Link 2](/docs/en/sanvolumecontroller/9.1.0?topic=b)\n"
        "- [Link 3](/docs/en/sanvolumecontroller/9.1.0?topic=c)"
    )
    assert is_toc_nav_chunk(mixed_chunk) is False


def test_strip_ibm_boilerplate_removes_noise_keeps_body() -> None:
    """應剝除 Focus sentinel、意見回饋提示、Cookie 橫幅與廣告追蹤像素，同時保留 CLI 本文。"""
    raw = (
        "Please try again later.\n\nFocus sentinel\n\n"
        "Your cookie preferences will be shared across the IBM web domains listed [here](#truste_domain_list). Accept All More options\n"
        "![](https://bat.bing.com/action/0?ti=146001191&Ver=2&mid=24abc)\n"
        "![](https://partners.tremorhub.com/sync?UIDM=abc03690-8835-4ea9-8709-a8800965dc9)\n"
        "![](https://image2.pubmatic.com/AdServer/Pug?vcode=123)\n"
        "Thank you for your submission. Submissions are limited to 1 per day per topic.\n"
        "# CLI messages\n\nCMMVC5786E The action failed because the cluster is not in a stable state."
    )
    cleaned = strip_ibm_boilerplate(raw)
    assert "Focus sentinel" not in cleaned
    assert "Please try again later." not in cleaned
    assert "bat.bing.com" not in cleaned
    assert "tremorhub.com" not in cleaned
    assert "pubmatic.com" not in cleaned
    assert "truste_domain_list" not in cleaned
    assert "Thank you for your submission" not in cleaned
    assert "CMMVC5786E The action failed" in cleaned


def test_antigravity_code_search_ignores_composite_codes_and_tracking() -> None:
    """不應從 CMMVC8709E 或 SVAPAR-228891/220964 中間切出純 4 位數觸發追蹤像素誤中。"""
    import re
    for q in ["CMMVC8709E", '可以說明一下以下這個錯誤嗎？"SVAPAR-228891"', '請提供關於這個問題"SVAPAR-220964"的相關訊息:']:
        cleaned = re.sub(r'\b(?:CMMVC|SVAPAR|APAR|IJ|IT|TS|CVE)[-_]?\d+[A-Z]?\b', ' ', q, flags=re.IGNORECASE)
        nums = re.findall(r'(?<!\d)(0\d{5}|[1-9]\d{2,3})(?!\d)', cleaned)
        assert nums == [], f"Unexpected extracted numbers for {q}: {nums}"


def test_compute_chunk_dedup_hash_normalizes_versions_and_urls() -> None:
    """跨版本與 URL 差異的相同技術說明應產生完全一致的 SHA-256 去重雜湊。"""
    v850 = (
        "CMMVC6017E The specified volume does not exist in FlashSystem 8.5.0. "
        "See [CLI guide](https://www.ibm.com/docs/en/sanvolumecontroller/8.5.0?topic=cli)."
    )
    v920 = (
        "CMMVC6017E   The specified volume does not exist in FlashSystem 9.2.0. "
        "See [CLI guide](https://www.ibm.com/docs/en/sanvolumecontroller/9.2.0?topic=cli)."
    )
    different = "CMMVC6018E The specified host cluster already exists in FlashSystem 9.2.0."
    assert compute_chunk_dedup_hash(v850) == compute_chunk_dedup_hash(v920)
    assert compute_chunk_dedup_hash(v850) != compute_chunk_dedup_hash(different)


def test_extract_version_rank_prefers_pdf_then_text_then_latest_web() -> None:
    """驗證保留優先權：pdf > text > 最新版本 web。"""
    pdf_rank = extract_version_rank("", "pdf")
    text_rank = extract_version_rank("", "text")
    web_920 = extract_version_rank("https://www.ibm.com/docs/en/sanvolumecontroller/9.2.0?topic=a", "web")
    web_913 = extract_version_rank("https://www.ibm.com/docs/en/flashsystem-9x00/9.1.3?topic=a", "web")
    web_850 = extract_version_rank("https://www.ibm.com/docs/en/sanvolumecontroller/8.5.0?topic=a", "web")

    assert parse_version_tuple("https://www.ibm.com/docs/en/sanvolumecontroller/9.2.0?topic=a") == (9, 2, 0)
    assert pdf_rank > text_rank > web_920 > web_913 > web_850


def test_extract_clean_page_content_focuses_main_article() -> None:
    """HTML 解析時應優先取 <article>/<main>，排除側邊導覽列 TOC。"""
    html = """
    <html><body>
      <div role="navigation">
        <a href="/docs/en/sanvolumecontroller/9.1.0?topic=c1">CMMVC1001E</a>
        <a href="/docs/en/sanvolumecontroller/9.1.0?topic=c2">CMMVC1002E</a>
      </div>
      <main>
        <h1>chportethernet</h1>
        <p>Use chportethernet -mtu 9000 to modify the port MTU setting.</p>
      </main>
    </body></html>
    """
    text, links = extract_clean_page_content(html)
    assert "chportethernet -mtu 9000" in text
    assert "CMMVC1001E" not in text
    assert len(links) == 2
