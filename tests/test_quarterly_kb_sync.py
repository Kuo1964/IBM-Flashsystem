"""
每季知識庫追蹤與增量更新系統之單元測試 (tests/test_quarterly_kb_sync.py)
全部採用標準庫 unittest、暫存目錄與假網路回應隔離執行，不存取真實網路或生產資料庫。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import tempfile
from typing import Any, Dict, List, Optional, Tuple
import unittest
from unittest import mock

import fitz

import config
import vector_store
from scripts import quarterly_kb_sync as qsync


class FakeFetcher:
    """離線測試用假 HTTP 探測器"""

    def __init__(
        self,
        pages: Optional[Dict[str, Tuple[int, str]]] = None,
        heads: Optional[Dict[str, Dict[str, Any]]] = None,
        pdf_payloads: Optional[Dict[str, bytes]] = None,
    ) -> None:
        self.pages = pages or {}
        self.heads = heads or {}
        self.pdf_payloads = pdf_payloads or {}

    def get_text(self, url: str) -> Tuple[int, str]:
        return self.pages.get(url, (404, ""))

    def head_meta(self, url: str) -> Dict[str, Any]:
        return self.heads.get(url, {"status_code": 404})

    def get_rendered_html(self, url: str) -> Optional[str]:
        return None

    def download_pdf(self, url: str, dest_path: Path) -> Tuple[bool, str]:
        payload = self.pdf_payloads.get(url)
        if payload is None:
            return False, "HTTP 404"
        if not payload.startswith(b"%PDF-"):
            return False, "回應內容並非有效 PDF 檔案（缺少 %PDF- 檔頭）"
        dest_path.write_bytes(payload)
        return True, "ok"

    def close(self) -> None:
        return None


def _make_sample_pdf_bytes(text: str) -> bytes:
    """使用 PyMuPDF 產生含指定內容之最小合法 PDF 位元組"""
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    data = doc.tobytes()
    doc.close()
    return data


class TestQuarterlyKBSync(unittest.TestCase):
    """驗證每季更新探測、改版歸檔入庫與 FTS5 動態納管"""

    def test_detect_redbook_change_new_revised_and_unchanged(self) -> None:
        """驗證三層指紋：全新書號、日期改版、大小改版與無異動略過"""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pdf_url = "https://www.redbooks.ibm.com/redbooks/pdfs/sg248543.pdf"

            cand_new = qsync.detect_redbook_change(
                doc_id="sg248543",
                title="IBM FlashSystem Implementation Guide",
                pdf_url=pdf_url,
                remote_updated="10 December 2026",
                remote_headers={"etag": '"v1"', "content_length": 1000},
                local_pdf_path=None,
                state_entry=None,
            )
            self.assertIsNotNone(cand_new)
            assert cand_new is not None
            self.assertEqual(cand_new.change_type, qsync.ChangeType.NEW)

            local_pdf = tmp_path / "sg248543.pdf"
            local_pdf.write_bytes(b"%PDF-1.4\n" + b"a" * 991)
            self.assertEqual(local_pdf.stat().st_size, 1000)

            state_same = {
                "last_updated": "10 December 2026",
                "etag": '"v1"',
                "last_modified": "Thu, 10 Dec 2026 00:00:00 GMT",
                "content_length": 1000,
            }
            cand_none = qsync.detect_redbook_change(
                doc_id="sg248543",
                title="IBM FlashSystem Implementation Guide",
                pdf_url=pdf_url,
                remote_updated="10 December 2026",
                remote_headers={
                    "etag": '"v1"',
                    "last_modified": "Thu, 10 Dec 2026 00:00:00 GMT",
                    "content_length": 1000,
                },
                local_pdf_path=local_pdf,
                state_entry=state_same,
            )
            self.assertIsNone(cand_none)

            cand_rev = qsync.detect_redbook_change(
                doc_id="sg248543",
                title="IBM FlashSystem Implementation Guide",
                pdf_url=pdf_url,
                remote_updated="15 March 2027",
                remote_headers={"etag": '"v2"', "content_length": 1250},
                local_pdf_path=local_pdf,
                state_entry=state_same,
            )
            self.assertIsNotNone(cand_rev)
            assert cand_rev is not None
            self.assertEqual(cand_rev.change_type, qsync.ChangeType.REVISED)
            self.assertIn("官網更新日期變動", cand_rev.reason)
            self.assertIn("PDF ETag 變更", cand_rev.reason)
            self.assertIn("檔案大小變動", cand_rev.reason)

    def test_probe_ibm_docs_discovers_new_product_and_version(self) -> None:
        """驗證 IBM Docs 探測器可自動發現新機型 slug 與新版本，且過濾非核心產品"""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            web_urls = tmp_path / "web_urls.txt"
            web_urls.write_text(
                "https://www.ibm.com/docs/en/flashsystem-9x00/9.2.0\n"
                "https://www.ibm.com/docs/en/sanvolumecontroller/9.2.0\n",
                encoding="utf-8",
            )
            pdf_dir = tmp_path / "pdfs"
            pdf_dir.mkdir()

            fake = FakeFetcher(
                pages={
                    qsync.IBM_DOCS_PRODUCTS_URL: (
                        200,
                        '<a href="/docs/en/flashsystem-9600">FS9600</a>'
                        '<a href="/docs/en/db2/11.5">Db2</a>',
                    ),
                    "https://www.ibm.com/docs/en/flashsystem-9x00": (
                        200,
                        '<a href="/docs/en/flashsystem-9x00/9.2.0">9.2.0</a>'
                        '<a href="/docs/en/flashsystem-9x00/9.3.0">9.3.0</a>',
                    ),
                    "https://www.ibm.com/docs/en/flashsystem-9600": (
                        200,
                        '<a href="/docs/en/flashsystem-9600/9.3.0">9.3.0</a>',
                    ),
                    "https://www.ibm.com/docs/en/sanvolumecontroller": (
                        200,
                        '<a href="/docs/en/sanvolumecontroller/9.2.0">9.2.0</a>',
                    ),
                }
            )
            warnings: List[str] = []
            candidates, stats = qsync.probe_ibm_docs(
                fetcher=fake,  # type: ignore[arg-type]
                web_urls_path=web_urls,
                pdf_dir=pdf_dir,
                state={},
                warnings=warnings,
                check_pdfs=False,
            )
            ids = {c.candidate_id for c in candidates}
            self.assertIn("docs:flashsystem-9x00:9.3.0", ids)
            self.assertIn("docs:flashsystem-9600:9.3.0", ids)
            self.assertNotIn("docs:flashsystem-9x00:9.2.0", ids)
            self.assertFalse(any("db2" in cid for cid in ids))
            self.assertGreaterEqual(stats["docs_products_checked"], 3)

    def test_apply_scan_plan_archives_revised_skips_unapproved_and_is_idempotent(self) -> None:
        """驗證 apply 流程：歸檔改版舊檔、略過未核准與同雜湊項目、更新 web_urls 與重建 FTS5"""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pdf_dir = tmp_path / "pdfs"
            archive_dir = tmp_path / "archive"
            web_urls = tmp_path / "web_urls.txt"
            manifest_path = tmp_path / "manifest.json"
            state_file = tmp_path / "state.json"
            plan_file = tmp_path / "pending_plan_20261216.json"
            pdf_dir.mkdir()

            old_bytes = _make_sample_pdf_bytes("Old edition FlashSystem 9500 specification content " * 5)
            new_bytes = _make_sample_pdf_bytes("Revised edition FlashSystem 9500 v9.3 specification content " * 5)
            same_bytes = _make_sample_pdf_bytes("Unchanged Redbook content " * 5)

            (pdf_dir / "sg248543.pdf").write_bytes(old_bytes)
            (pdf_dir / "redp5742.pdf").write_bytes(same_bytes)
            same_hash = qsync.compute_sha256(pdf_dir / "redp5742.pdf")
            manifest_path.write_text(
                json.dumps({"redp5742": {"hash": same_hash, "filename": "redp5742.pdf"}}),
                encoding="utf-8",
            )
            web_urls.write_text("https://www.ibm.com/docs/en/flashsystem-9x00/9.2.0\n", encoding="utf-8")

            plan = qsync.ScanPlan(
                scan_date="20261216",
                scanned_at="2026-12-16T09:00:00+08:00",
                candidates=[
                    qsync.UpdateCandidate(
                        candidate_id="redbook:sg248543",
                        source_kind=qsync.SourceKind.REDBOOK_PDF,
                        change_type=qsync.ChangeType.REVISED,
                        title="SG24-8543 Revised",
                        url="https://www.redbooks.ibm.com/redbooks/pdfs/sg248543.pdf",
                        local_filename="sg248543.pdf",
                        doc_id="sg248543",
                        remote_updated="15 December 2026",
                        approved=True,
                    ),
                    qsync.UpdateCandidate(
                        candidate_id="redbook:redp5742",
                        source_kind=qsync.SourceKind.REDBOOK_PDF,
                        change_type=qsync.ChangeType.REVISED,
                        title="REDP-5742 Same Hash",
                        url="https://www.redbooks.ibm.com/redbooks/pdfs/redp5742.pdf",
                        local_filename="redp5742.pdf",
                        doc_id="redp5742",
                        approved=True,
                    ),
                    qsync.UpdateCandidate(
                        candidate_id="redbook:sg249999",
                        source_kind=qsync.SourceKind.REDBOOK_PDF,
                        change_type=qsync.ChangeType.NEW,
                        title="Excluded by human",
                        url="https://www.redbooks.ibm.com/redbooks/pdfs/sg249999.pdf",
                        local_filename="sg249999.pdf",
                        doc_id="sg249999",
                        approved=False,
                    ),
                    qsync.UpdateCandidate(
                        candidate_id="docs:flashsystem-9x00:9.3.0",
                        source_kind=qsync.SourceKind.IBM_DOCS_VERSION,
                        change_type=qsync.ChangeType.NEW,
                        title="IBM Docs flashsystem-9x00 v9.3.0",
                        url="https://www.ibm.com/docs/en/flashsystem-9x00/9.3.0",
                        doc_id="flashsystem-9x00/9.3.0",
                        approved=True,
                    ),
                ],
            )
            plan_file.write_text(json.dumps(plan.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

            fake = FakeFetcher(
                pdf_payloads={
                    "https://www.redbooks.ibm.com/redbooks/pdfs/sg248543.pdf": new_bytes,
                    "https://www.redbooks.ibm.com/redbooks/pdfs/redp5742.pdf": same_bytes,
                }
            )

            ingested_calls: List[Tuple[str, str]] = []
            web_calls: List[str] = []
            fts_called = {"count": 0}

            def fake_pdf_ingestor(path: Path, file_hash: str) -> int:
                ingested_calls.append((path.name, file_hash))
                return 42

            def fake_web_ingestor(urls: List[str]) -> int:
                web_calls.extend(urls)
                return 12

            def fake_fts_rebuilder() -> str:
                fts_called["count"] += 1
                return str(tmp_path / "authoritative_pdfs_fts.sqlite3")

            summary = qsync.apply_scan_plan(
                plan_file,
                pdf_dir=pdf_dir,
                archive_dir=archive_dir,
                web_urls_path=web_urls,
                manifest_path=manifest_path,
                state_file=state_file,
                fetcher=fake,  # type: ignore[arg-type]
                pdf_ingestor=fake_pdf_ingestor,
                web_ingestor=fake_web_ingestor,  # type: ignore[arg-type]
                fts_rebuilder=fake_fts_rebuilder,
            )

            self.assertEqual(summary["errors"], [])
            self.assertEqual(summary["skipped_unapproved"], 1)
            self.assertEqual(len(summary["pdfs_ingested"]), 1)
            self.assertEqual(summary["pdfs_ingested"][0]["filename"], "sg248543.pdf")
            self.assertEqual(summary["pdfs_skipped_same_hash"], ["redp5742.pdf"])
            self.assertEqual(len(summary["pdfs_archived"]), 1)
            archived_path = Path(summary["pdfs_archived"][0])
            self.assertTrue(archived_path.is_file())
            self.assertEqual(archived_path.read_bytes(), old_bytes)
            self.assertEqual((pdf_dir / "sg248543.pdf").read_bytes(), new_bytes)
            self.assertFalse((pdf_dir / "sg249999.pdf").exists())
            self.assertEqual(web_calls, ["https://www.ibm.com/docs/en/flashsystem-9x00/9.3.0"])
            self.assertIn("9.3.0", web_urls.read_text(encoding="utf-8"))
            self.assertEqual(fts_called["count"], 1)

    def test_vector_store_fts5_discovers_new_redbook_and_reindexes_revision(self) -> None:
        """驗證 vector_store.build_authoritative_pdf_fts 自動納管新 Redbook 並在改版時清除舊頁重建"""
        with tempfile.TemporaryDirectory() as tmp:
            raw_dir = Path(tmp) / "raw_data"
            pdf_dir = raw_dir / "pdfs"
            pdf_dir.mkdir(parents=True)

            with (
                mock.patch.object(config, "RAW_DATA_DIR", raw_dir),
                mock.patch.object(config, "RAW_PDF_DIR", pdf_dir),
            ):
                rb_path = pdf_dir / "sg249901.pdf"
                v1_text = "FlashSystem 9600 Revision One unique_token_alpha " * 5
                rb_path.write_bytes(_make_sample_pdf_bytes(v1_text))

                db_path = Path(vector_store.build_authoritative_pdf_fts())
                self.assertTrue(db_path.is_file())

                conn = sqlite3.connect(str(db_path))
                rows_v1 = conn.execute(
                    "SELECT content FROM pdf_pages_fts WHERE source = 'sg249901.pdf'"
                ).fetchall()
                conn.close()
                self.assertEqual(len(rows_v1), 1)
                self.assertIn("unique_token_alpha", rows_v1[0][0])

                v2_text = "FlashSystem 9600 Revision Two unique_token_bravo " * 5
                rb_path.write_bytes(_make_sample_pdf_bytes(v2_text))

                vector_store.build_authoritative_pdf_fts()

                conn = sqlite3.connect(str(db_path))
                rows_v2 = conn.execute(
                    "SELECT content FROM pdf_pages_fts WHERE source = 'sg249901.pdf'"
                ).fetchall()
                conn.close()
                self.assertEqual(len(rows_v2), 1)
                self.assertIn("unique_token_bravo", rows_v2[0][0])
                self.assertNotIn("unique_token_alpha", rows_v2[0][0])

    def test_send_scan_email_gracefully_skips_when_smtp_unconfigured(self) -> None:
        """驗證未設定 SMTP 時不會拋錯，優雅降級回傳 False"""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            env_patch = {
                "SMTP_USERNAME": "",
                "SMTP_PASSWORD": "",
                "SENDER_EMAIL": "",
                "ALERT_RECIPIENT_EMAIL": "",
            }
            with mock.patch.dict(os.environ, env_patch, clear=False):
                plan = qsync.ScanPlan(scan_date="20261216", scanned_at="2026-12-16T09:00:00+08:00")
                plan_path, report_path = qsync.save_scan_outputs(plan, output_dir=tmp_path)
                sent = qsync.send_scan_email(
                    plan=plan,
                    report_md=report_path.read_text(encoding="utf-8"),
                    report_path=report_path,
                    plan_path=plan_path,
                )
                self.assertFalse(sent)
                self.assertTrue(plan_path.is_file())
                self.assertTrue(report_path.is_file())

    def test_scan_records_baseline_for_unchanged_redbook_and_docs_pdf_key_alignment(self) -> None:
        """驗證首次掃描無異動紅皮書會寫入基線指紋，且 docs_pdfs 狀態鍵名與探測一致"""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pdf_dir = tmp_path / "pdfs"
            pdf_dir.mkdir()
            rb = pdf_dir / "sg248504.pdf"
            rb.write_bytes(b"%PDF-1.4\n" + b"x" * 991)

            fake = FakeFetcher(
                pages={
                    "https://www.redbooks.ibm.com/abstracts/sg248504.html": (
                        200,
                        "<h1>IBM FlashSystem Guide</h1><p>Last Updated: 10 December 2026</p>",
                    )
                },
                heads={
                    "https://www.redbooks.ibm.com/redbooks/pdfs/sg248504.pdf": {
                        "status_code": 200,
                        "etag": '"etag-v1"',
                        "content_length": 1000,
                    }
                },
            )
            state: Dict[str, Any] = {}
            cands, _ = qsync.probe_ibm_redbooks(
                fetcher=fake,  # type: ignore[arg-type]
                pdf_dir=pdf_dir,
                state=state,
                warnings=[],
            )
            self.assertEqual(cands, [])
            self.assertEqual(state["redbooks"]["sg248504"]["last_updated"], "10 December 2026")
            self.assertEqual(state["redbooks"]["sg248504"]["etag"], '"etag-v1"')


if __name__ == "__main__":
    unittest.main()
