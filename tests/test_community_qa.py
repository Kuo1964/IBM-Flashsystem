"""
獨立第三層 IBM FlashSystem Community 社群參考庫單元與整合回歸測試
全程使用 tempfile 隔離，零觸碰既有 16 GB 主向量庫與官方 Support 庫。
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import List
from unittest.mock import patch

import community_crawler
import community_store
import config
import research_agent


SAMPLE_THREAD_HTML = """
<html>
  <head><title>Windows Server 2025 Does Not Detect UNMAP Support on IBM FS5600 with FCM5 and PBHA | IBM FlashSystem</title></head>
  <body>
    <main>
      <h1>IBM FlashSystem</h1>
      <div class="col-md-12 MessageListContainer">
        <ul>
          <li id="msg-1" class="depth0">
            <h2>Windows Server 2025 Does Not Detect UNMAP Support on IBM FS5600 with FCM5 and PBHA</h2>
            <div class="ByLine"><a href="/profile/1">KuoWei Wu</a> Posted 09/13/26 02:32 AM</div>
            <div class="MessageContent">We are running Windows Server 2025 with FS5600 FCM5 and PBHA, but UNMAP is not detected.</div>
          </li>
          <li id="msg-2" class="depth1">
            <div class="ByLine"><a href="/profile/2">Johan van Arendonk</a> IBM Champions Posted 09/13/26 06:40 AM</div>
            <span class="badge best-answer-badge">Best Answer</span>
            <div class="MessageContent">Check SCSI UNMAP / Thin Provisioning flags on the host mapping and verify Windows Server 2025 MPIO DSM settings.</div>
          </li>
        </ul>
      </div>
    </main>
  </body>
</html>
"""


class TestCommunityQAReferenceDB(unittest.TestCase):
    def test_parse_thread_best_answer_and_filter_zero_reply(self) -> None:
        """驗證 Higher Logic 單篇解析、Best Answer 優先排序與零回覆空串預設排除。"""
        thread = community_crawler.parse_discussion_thread_html(
            html=SAMPLE_THREAD_HTML,
            url="https://community.ibm.com/community/user/discussion/windows-server-2025-unmap-fs5600",
        )
        self.assertEqual(thread.reply_count, 1)
        self.assertTrue(thread.has_best_answer)
        self.assertTrue(thread.has_ibm_reply)
        self.assertEqual(thread.posted_date, "2026-09-13")
        self.assertIn("MPIO DSM", thread.best_answer_body)

        with tempfile.TemporaryDirectory() as tmp:
            store = community_store.CommunityStore(
                sqlite_path=Path(tmp) / "community_qa.sqlite3",
                vector_db_dir=Path(tmp) / "community_vector_db",
                enable_vector=False,
            )
            self.assertEqual(store.upsert_thread(thread), "added")
            self.assertEqual(store.upsert_thread(thread), "skipped")

            # 寫入一筆無回覆空串（應被 require_replies=True 過濾）
            empty_thread = community_store.CommunityThread(
                thread_id="comm-empty-1",
                title="Windows Server 2025 UNMAP empty question",
                url="https://community.ibm.com/community/user/discussion/empty-unmap",
                reply_count=0,
                question_body="UNMAP not working on FS5600",
            )
            store.upsert_thread(empty_thread)

            hits = store.search_community("Windows Server 2025 FS5600 UNMAP", require_replies=True, top_k=5)
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["metadata"]["type"], "community_reference")
            self.assertTrue(hits[0]["metadata"]["has_best_answer"])

    def test_community_sync_checkpoint_resume_and_incremental(self) -> None:
        """驗證討論區分頁斷點續傳、去重與完成後自動轉為增量模式。"""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            store = community_store.CommunityStore(
                sqlite_path=tmp_path / "community_qa.sqlite3",
                vector_db_dir=tmp_path / "community_vector_db",
                enable_vector=False,
            )
            fail_p2 = {"flag": True}
            fetched: List[str] = []

            def fake_fetcher(url: str) -> str:
                fetched.append(url)
                if "page=1" in url:
                    return (
                        '<html><body>'
                        '<a href="/community/user/discussion/thread-one">Thread One</a>'
                        '<a href="/community/user/discussion/recommended?hlmlt=VT">Side Rec</a>'
                        '<a href="?page=2">2</a>'
                        '</body></html>'
                    )
                if "page=2" in url:
                    if fail_p2["flag"]:
                        raise RuntimeError("transient page 2 error")
                    return '<html><body><a href="/community/user/discussion/thread-two">Thread Two</a></body></html>'
                if "thread-one" in url or "thread-two" in url:
                    return SAMPLE_THREAD_HTML
                return "<html><body></body></html>"

            crawler = community_crawler.IBMCommunityCrawler(delay_range=(0.0, 0.0), http_fetcher=fake_fetcher)
            lock_file = tmp_path / "comm.lock"

            # 第 1 次執行：page=1 成功，page=2 模擬中斷
            with self.assertRaises(RuntimeError):
                community_crawler.run_community_sync(
                    trigger_source="test",
                    include_cross_group=False,
                    store=store,
                    crawler=crawler,
                    lock_file=lock_file,
                )
            self.assertEqual(store.get_sync_status()["total_threads"], 1)

            # 第 2 次執行：從 page=2 續傳，不重抓 page=1
            fail_p2["flag"] = False
            fetched.clear()
            res2 = community_crawler.run_community_sync(
                trigger_source="test",
                include_cross_group=False,
                store=store,
                crawler=crawler,
                lock_file=lock_file,
            )
            self.assertEqual(res2["status"], "success")
            self.assertFalse(any("page=1" in u for u in fetched))
            self.assertEqual(store.get_sync_status()["total_threads"], 2)
            # 確認 ?hlmlt=VT 側邊推薦已被過濾
            self.assertFalse(any("recommended" in u for u in fetched))

    def test_research_agent_community_tool(self) -> None:
        """驗證 ResearchAgent 呼叫 search_community_qa 回傳非官方社群參考並記錄正確來源類型。"""
        with tempfile.TemporaryDirectory() as tmp:
            store = community_store.CommunityStore(
                sqlite_path=Path(tmp) / "community_qa.sqlite3",
                vector_db_dir=Path(tmp) / "community_vector_db",
                enable_vector=False,
            )
            thread = community_crawler.parse_discussion_thread_html(
                html=SAMPLE_THREAD_HTML,
                url="https://community.ibm.com/community/user/discussion/windows-server-2025-unmap-fs5600",
            )
            store.upsert_thread(thread)

            agent = research_agent.ResearchAgent()
            with (
                patch.object(community_store, "get_community_store", return_value=store),
                patch.object(config, "COMMUNITY_QA_ENABLED", True),
            ):
                out = agent._dispatch_tool("search_community_qa", {"queries": ["Windows Server 2025 UNMAP FS5600"]})
                self.assertIn("非官方社群參考", out)
                self.assertIn("MPIO DSM", out)
                self.assertTrue(any(v.get("type") == "community_reference" for v in agent.sources_map.values()))

    def test_cross_group_sitemap_and_related_group_sync(self) -> None:
        """驗證跨群組擴展：相關群組關鍵字篩選、全站 sitemap 發掘與主群組全域去重。"""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            store = community_store.CommunityStore(
                sqlite_path=tmp_path / "community_qa.sqlite3",
                vector_db_dir=tmp_path / "community_vector_db",
                enable_vector=False,
            )

            def fake_fetcher(url: str) -> str:
                if "communitykey=259eb30e" in url:
                    return '<html><body><a href="/community/user/discussion/fs5600-main-thread">Main</a></body></html>'
                if "communitykey=rel-defender" in url:
                    return (
                        '<html><body>'
                        '<a href="/community/user/discussion/safeguarded-copy-flashsystem-integration">Relevant</a>'
                        '<a href="/community/user/discussion/unrelated-tape-backup-question">Unrelated</a>'
                        '</body></html>'
                    )
                if url.endswith("sitemap.xml"):
                    return '<sitemapindex><sitemap><loc>https://community.ibm.com/sitemap-00001.xml</loc></sitemap></sitemapindex>'
                if url.endswith("sitemap-00001.xml"):
                    return (
                        '<urlset>'
                        '<url><loc>https://community.ibm.com/community/user/discussion/fs5600-main-thread</loc></url>'
                        '<url><loc>https://community.ibm.com/community/user/discussion/ibmi-flashcopy-fs7300-quiesce</loc></url>'
                        '<url><loc>https://community.ibm.com/community/user/discussion/java-adapter-svc-unrelated</loc></url>'
                        '</urlset>'
                    )
                return SAMPLE_THREAD_HTML

            crawler = community_crawler.IBMCommunityCrawler(delay_range=(0.0, 0.0), http_fetcher=fake_fetcher)
            res = community_crawler.run_community_sync(
                trigger_source="test",
                max_pages=1,
                include_cross_group=True,
                related_community_keys=("rel-defender",),
                store=store,
                crawler=crawler,
                lock_file=tmp_path / "comm.lock",
            )
            self.assertEqual(res["status"], "success")
            # 主群組 1 篇 + 相關群組 1 篇（排除 unrelated-tape）+ sitemap 1 篇（排除重複 main 與無關 java-adapter-svc）= 3 篇
            self.assertEqual(store.get_sync_status()["total_threads"], 3)
            self.assertEqual(res["counts"]["added"], 3)
            self.assertEqual(res["counts"]["skipped"], 1)


if __name__ == "__main__":
    unittest.main()
