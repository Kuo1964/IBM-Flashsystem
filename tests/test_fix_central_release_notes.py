"""
IBM Fix Central / Release Notes 三軌結構化解析與查詢回歸測試
全程使用 tempfile 隔離，零觸碰正式 16 GB 向量庫與線上服務。
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fix_central_crawler
import rag_core
import research_agent
import support_crawler
import support_store


SAMPLE_RELEASE_NOTE_HTML = """
<html>
  <head><title>IBM Storage Virtualize 9.1.3 Release Notes</title></head>
  <body>
    <main>
      <h1>IBM Storage Virtualize 9.1.3 Release Notes</h1>
      <h2>Problems fixed in 9.1.3.4</h2>
      <ul>
        <li>HU02610: Node canister warmstart during high NVMe compression load under PBHA replication.</li>
        <li>CVE-2026-11111: Security fix for REST API authentication bypass vulnerability.</li>
      </ul>
      <h2>Problems fixed in 9.1.3.3</h2>
      <table>
        <tr><th>APAR</th><th>Description</th></tr>
        <tr><td>HU02590</td><td>GUI displays incorrect pool capacity after drive expansion.</td></tr>
      </table>
      <h2>Known issues</h2>
      <ul>
        <li>HU02700: Snapshot restore may pause temporarily when Safeguarded Copy policy runs concurrently.</li>
      </ul>
      <h2>Limitations and restrictions</h2>
      <ul>
        <li>3-Site PBHA conversion requires breaking legacy HyperSwap cluster first.</li>
      </ul>
    </main>
  </body>
</html>
"""


class TestFixCentralReleaseNotes(unittest.TestCase):
    def test_parse_release_note_html_separates_fixed_and_open(self) -> None:
        """驗證雙狀態解析器能精準切分每一 PTF 版本的已修正、尚未修正與限制條款。"""
        doc, issues = fix_central_crawler.parse_release_note_html(
            html=SAMPLE_RELEASE_NOTE_HTML,
            source_url="https://public.dhe.ibm.com/storage/san/sanvc/release_notes/913_releasenotes.html",
            product_codes=["STPVGU", "STSLR9"],
        )
        self.assertEqual(doc.doc_type, "release_notes")
        by_apar = {it.apar_id: it for it in issues if it.apar_id}
        self.assertIn("HU02610", by_apar)
        self.assertEqual(by_apar["HU02610"].ptf_version, "9.1.3.4")
        self.assertEqual(by_apar["HU02610"].status, "fixed")

        self.assertIn("HU02590", by_apar)
        self.assertEqual(by_apar["HU02590"].ptf_version, "9.1.3.3")
        self.assertEqual(by_apar["HU02590"].status, "fixed")

        self.assertIn("HU02700", by_apar)
        self.assertEqual(by_apar["HU02700"].status, "open_known_issue")

        restrictions = [it for it in issues if it.status == "restriction"]
        self.assertEqual(len(restrictions), 1)
        self.assertIn("HyperSwap", restrictions[0].summary)

        # 驗證兩碼 LTS 檔名 (87_releasenotes.html -> 8.7.0) 與 "3. Issues Resolved / 3.2 APARs Resolved" 標題
        lts_html = (
            "<html><body><main><h1>Release Note for systems built with IBM Storage Virtualize</h1>"
            "<h2>2. Known Issues and Restrictions</h2><ul><li>HU02999: Open issue on 8.7.0.</li></ul>"
            "<h2>3. Issues Resolved</h2><h3>3.2 APARs Resolved</h3>"
            "<table><tr><th>APAR</th><th>Fixed in</th><th>Summary</th></tr>"
            "<tr><td>HU02888</td><td>8.7.0.14</td><td>Fixed node warmstart in 8.7.0.14.</td></tr></table>"
            "</main></body></html>"
        )
        _, lts_issues = fix_central_crawler.parse_release_note_html(
            html=lts_html,
            source_url="https://public.dhe.ibm.com/storage/san/sanvc/release_notes/87_releasenotes.html",
            product_codes=["STPVGU"],
        )
        lts_by_apar = {it.apar_id: it for it in lts_issues if it.apar_id}
        self.assertEqual(lts_by_apar["HU02888"].release_stream, "8.7.0")
        self.assertEqual(lts_by_apar["HU02888"].ptf_version, "8.7.0.14")
        self.assertEqual(lts_by_apar["HU02888"].status, "fixed")
        self.assertEqual(lts_by_apar["HU02999"].status, "open_known_issue")

    def test_three_track_sync_local_import_dhe_skip_and_agent_query(self) -> None:
        """驗證三軌同步：軌道一去重、軌道二 DHE 不可連通優雅跳過、軌道三本機匯入，以及 Agent 精準查詢。"""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            store = support_store.SupportStore(
                sqlite_path=tmp_path / "support_kb.sqlite3",
                vector_db_dir=tmp_path / "support_vector_db",
                enable_vector=False,
            )
            local_rn_dir = tmp_path / "release_notes"
            local_rn_dir.mkdir()
            (local_rn_dir / "913_releasenotes.html").write_text(SAMPLE_RELEASE_NOTE_HTML, encoding="utf-8")

            sources_path = tmp_path / "support_sources.json"
            sources_path.write_text(
                json.dumps(
                    {
                        "request_delay_seconds": [0.0, 0.0],
                        "products": [{"tc": "STPVGU", "family": "SVC"}],
                        "release_notes_sources": {
                            "local_import_dir": str(local_rn_dir),
                            "known_dhe_streams": ["913_releasenotes.html"],
                            "apar_search_queries": [],
                        },
                    }
                ),
                encoding="utf-8",
            )

            def fake_fetcher(url: str) -> str:
                if "6340241" in url:
                    return (
                        "<html><body><main><h1>IBM Storage Virtualize APARs</h1>"
                        "<h2>Problems fixed in 8.7.0.14</h2>"
                        "<ul><li>HU02400: Replication partnership disconnect fixed in 8.7.0.14.</li></ul>"
                        "</main></body></html>"
                    )
                return "<html><body><main></main></body></html>"

            crawler = support_crawler.IBMSupportCrawler(delay_range=(0.0, 0.0), http_fetcher=fake_fetcher)
            res = fix_central_crawler.run_release_notes_sync(
                trigger_source="test",
                local_dir=local_rn_dir,
                store=store,
                crawler=crawler,
                sources_file=sources_path,
                lock_file=tmp_path / "sync.lock",
                dhe_probe_fn=lambda: False,  # 模擬 DHE 443 不可連通
            )
            self.assertEqual(res["status"], "success")
            self.assertFalse(res["dhe_reachable"])
            self.assertGreaterEqual(res["counts"]["issues_added"], 6)

            # 第二次重跑驗證冪等去重（不重複新增）
            res2 = fix_central_crawler.run_release_notes_sync(
                trigger_source="test",
                local_dir=local_rn_dir,
                store=store,
                crawler=crawler,
                sources_file=sources_path,
                lock_file=tmp_path / "sync.lock",
                dhe_probe_fn=lambda: False,
            )
            self.assertEqual(res2["counts"]["issues_added"], 0)

            # 驗證按版本與狀態精準查詢
            fixed_9134 = store.query_release_note_issues(version="9.1.3.4", status="fixed")
            self.assertEqual(len(fixed_9134), 2)
            open_913 = store.query_release_note_issues(version="9.1.3", status="open_known_issue")
            self.assertTrue(any(it["apar_id"] == "HU02700" for it in open_913))
            apar_87 = store.query_release_note_issues(apar_id="HU02400")
            self.assertEqual(apar_87[0]["ptf_version"], "8.7.0.14")

            # 驗證 ResearchAgent 新工具 query_release_note_issues
            agent = research_agent.ResearchAgent()
            with patch.object(support_store, "get_support_store", return_value=store):
                out = agent._dispatch_tool("query_release_note_issues", {"version": "9.1.3"})
                self.assertIn("HU02610", out)
                self.assertIn("HU02700", out)
                self.assertIn("已修正問題", out)
                self.assertIn("尚未修正已知問題", out)

    def test_nested_svapar_table_and_chinese_gui_slow_recall(self) -> None:
        """紅燈回歸測試：驗證巢狀詳情子表 SVAPAR-228894 解析、意圖分流與中英跨語系不截斷召回。"""
        padding_intro = "<p>" + ("IBM Storage Virtualize release overview and license notice. " * 60) + "</p>"
        nested_html = f"""
        <html>
          <body>
            <main>
              <h1>Release Note for systems built with IBM Storage Virtualize</h1>
              {padding_intro}
              <h2>3. Issues Resolved</h2>
              <h3>3.2 APARs Resolved</h3>
              <table>
                <tr><th>APAR</th><th>Platform</th><th>Severity</th><th>Description</th><th>Fixed In</th></tr>
                <tr>
                  <td>SVAPAR-228894</td>
                  <td>All</td>
                  <td>Suggested</td>
                  <td>
                    The GUI may take a long time to display the list of partition, on systems with a large number of volumes.
                    <table>
                      <tr><th>Symptom</th><td>Configuration</td></tr>
                      <tr><th>Environment</th><td>Systems using HA or replication with partitions</td></tr>
                      <tr><th>Trigger</th><td>Navigating to the GUI partition view.</td></tr>
                      <tr><th>Workaround</th><td>None</td></tr>
                    </table>
                  </td>
                  <td>9.1.3.4</td>
                </tr>
              </table>
            </main>
          </body>
        </html>
        """
        doc, issues = fix_central_crawler.parse_release_note_html(
            html=nested_html,
            source_url="https://public.dhe.ibm.com/storage/san/sanvc/release_notes/913_releasenotes.html",
            product_codes=["STPVGU"],
        )
        by_apar = {it.apar_id: it for it in issues if it.apar_id}
        self.assertIn("SVAPAR-228894", by_apar)
        self.assertEqual(by_apar["SVAPAR-228894"].ptf_version, "9.1.3.4")
        self.assertEqual(by_apar["SVAPAR-228894"].status, "fixed")

        user_q = '那这个问题“GUI 显示 storage partitioning 的时间很慢。 ”的原因是什么？'
        intent = rag_core.RAGEngine.classify_intent(user_q)
        self.assertEqual(rag_core.RAGEngine._classify_support_relevance(user_q, intent), "high")

        with tempfile.TemporaryDirectory() as tmp:
            store = support_store.SupportStore(
                sqlite_path=Path(tmp) / "support_kb.sqlite3",
                vector_db_dir=Path(tmp) / "support_vector_db",
                enable_vector=False,
            )
            store.upsert_document(doc)
            store.upsert_release_note_issues(issues)
            hits = store.search_support(
                user_q,
                expanded_terms=["GUI", "storage partition", "slow", "take a long time"],
                top_k=5,
            )
            self.assertTrue(hits)
            self.assertTrue(
                any("SVAPAR-228894" in h["content"] for h in hits),
                f"預期召回結果包含 SVAPAR-228894，實際取得: {[h['content'][:120] for h in hits]}",
            )


if __name__ == "__main__":
    unittest.main()
