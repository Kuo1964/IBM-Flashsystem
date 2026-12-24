"""
IBM Support 獨立知識庫與雙層混合架構整合回歸測試（相容 unittest 與 pytest）
全程使用 tempfile 隔離，零觸碰正式 16 GB 向量庫與線上服務。
"""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from typing import List
from unittest.mock import patch

from fastapi.testclient import TestClient

import config
import rag_core
import research_agent
import support_crawler
import support_store
import support_sync
import vector_store
import web_app
from scripts import bob_installer


def _make_store(base_dir: Path) -> support_store.SupportStore:
    return support_store.SupportStore(
        sqlite_path=base_dir / "support_kb.sqlite3",
        vector_db_dir=base_dir / "support_vector_db",
        enable_vector=False,
    )


class TestIBMSupportKB(unittest.TestCase):
    def test_support_store_dedup_and_product_merge(self) -> None:
        """驗證跨產品代碼之 doc_id 全域去重、product_codes 合併與 content_hash 冪等跳過。"""
        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(Path(tmp))
            doc1 = support_store.SupportDocument(
                doc_id="ibm-node-7154321",
                doc_type="flash",
                title="Flash: Storage Virtualize Node Reboot APAR HU02510",
                url="https://www.ibm.com/support/pages/node/7154321",
                product_codes=["STPVGU"],
                affected_versions=["8.6.0.0", "8.6.0.1"],
                fixed_versions=["8.6.0.4"],
                published_date="2026-09-01",
                modified_date="2026-09-10",
                markdown_body="Known issue HU02510 causes node canister reboot. Fixed in 8.6.0.4.",
            )
            self.assertEqual(store.upsert_document(doc1), "added")

            doc1_other_tc = support_store.SupportDocument(
                doc_id="ibm-node-7154321",
                doc_type="flash",
                title="Flash: Storage Virtualize Node Reboot APAR HU02510",
                url="https://www.ibm.com/support/pages/node/7154321",
                product_codes=["STSLR9"],
                affected_versions=["8.6.0.0", "8.6.0.1"],
                fixed_versions=["8.6.0.4"],
                published_date="2026-09-01",
                modified_date="2026-09-10",
                markdown_body="Known issue HU02510 causes node canister reboot. Fixed in 8.6.0.4.",
            )
            self.assertEqual(store.upsert_document(doc1_other_tc), "skipped")

            meta = store.get_document_meta("ibm-node-7154321")
            self.assertIsNotNone(meta)
            assert meta is not None
            self.assertEqual(meta["product_codes"], ["STPVGU", "STSLR9"])

            hits = store.search_support("請問 HU02510 怎麼處理？", product_codes=["STSLR9"])
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["metadata"]["doc_id"], "ibm-node-7154321")
            self.assertIn("HU02510", hits[0]["metadata"]["apar_cve_ids"])

    def test_chunk_markdown_preserving_tables(self) -> None:
        """驗證大型相容性矩陣 Markdown 表格切塊時，每個切片皆保留表頭與分隔線。"""
        header = "| Model | Min Code | Max Code | Status |\n| --- | --- | --- | --- |"
        rows = [f"| FlashSystem 9500 Node-{i} | 8.5.0.0 | 9.2.0.0 | Supported |" for i in range(40)]
        table_md = f"# Compatibility Matrix\n\n{header}\n" + "\n".join(rows)

        chunks = support_store.chunk_markdown_preserving_tables(table_md, max_chars=450)
        table_chunks = [c for c in chunks if "FlashSystem 9500 Node-" in c]
        self.assertGreaterEqual(len(table_chunks), 3)
        for tc in table_chunks:
            lines = tc.splitlines()
            self.assertTrue(lines[0].startswith("| Model | Min Code |"))
            self.assertTrue(lines[1].startswith("| --- |"))

    def test_crawler_html_table_and_whitelist_one_hop(self) -> None:
        """驗證 HTML 表格轉 Markdown、版本抽取與 1 跳白名單網域/關鍵字過濾。"""
        sample_html = """
        <html>
          <head><title>Support Information - FlashSystem 9000</title></head>
          <body>
            <main>
              <h1>Support Information - FlashSystem 9000 Family</h1>
              <p>Last Modified: 2026-10-15. Affected: 8.6.0.0. Fixed in 8.7.0.2. See CVE-2026-99999.</p>
              <table>
                <tr><th>Model</th><th>Recommended Level</th></tr>
                <tr><td>FlashSystem 9500</td><td>8.7.0.3</td></tr>
              </table>
              <a href="/support/pages/flashsystem-9500-release-notes">Release Notes 8.7</a>
              <a href="/docs/en/flashsystem-9x00/9.2.0/compatibility-matrix">Compatibility Matrix</a>
              <a href="https://evil.example.com/release-notes">External Link</a>
              <a href="/support/pages/unrelated-marketing-page">Contact Sales</a>
            </main>
          </body>
        </html>
        """
        doc = support_crawler.parse_support_html_to_document(
            url="https://www.ibm.com/support/pages/support-information-flashsystem-9000-family",
            html=sample_html,
            product_codes=["STSLR9"],
            default_type="support_home",
        )
        self.assertIn("| Model | Recommended Level |", doc.markdown_body)
        self.assertIn("| FlashSystem 9500 | 8.7.0.3 |", doc.markdown_body)
        self.assertIn("CVE-2026-99999", doc.apar_cve_ids)
        self.assertIn("8.6.0.0", doc.affected_versions)
        self.assertIn("8.7.0.2", doc.fixed_versions)

        links = support_crawler.extract_whitelisted_links(
            html=sample_html,
            base_url="https://www.ibm.com/support/pages/support-information-flashsystem-9000-family",
            allowed_domains=["www.ibm.com"],
            allowed_prefixes=["/support/pages/", "/docs/en/"],
            keyword_rules={
                "release_notes": ["release note"],
                "compatibility_matrix": ["compatibility"],
            },
        )
        urls = [u for u, _ in links]
        self.assertIn("https://www.ibm.com/support/pages/flashsystem-9500-release-notes", urls)
        self.assertIn("https://www.ibm.com/docs/en/flashsystem-9x00/9.2.0/compatibility-matrix", urls)
        self.assertTrue(all("evil.example.com" not in u for u in urls))
        self.assertTrue(all("unrelated-marketing" not in u for u in urls))

    def test_sync_resume_checkpoint_and_lock(self) -> None:
        """驗證斷點續傳：第一次同步在第 2 頁失敗，第二次重跑直接從第 2 頁續傳不重抓第 1 頁。"""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            store = _make_store(tmp_path)
            sources_path = tmp_path / "support_sources.json"
            sources_path.write_text(
                json.dumps(
                    {
                        "lookback_years": 3,
                        "min_code_version": "8.4",
                        "max_search_pages_per_tc": 2,
                        "request_delay_seconds": [0.0, 0.0],
                        "products": [
                            {
                                "tc": "STPVGU",
                                "family": "SVC",
                                "support_home_url": "https://www.ibm.com/support/pages/support-information-san-volume-controller",
                                "search_url": "https://www.ibm.com/support/pages/ibmsearch?tc=STPVGU&sortby=desc",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            fetched_urls: List[str] = []
            fail_page2 = {"enabled": True}

            def fake_fetcher(url: str) -> str:
                fetched_urls.append(url)
                if "support-information-san-volume-controller" in url:
                    return "<html><body><main><h1>SVC Support Home</h1><p>2026-10-01 Recommended 8.7.0.3</p></main></body></html>"
                if "page=1" in url:
                    return '<html><body><div>2026-10-10 <a href="/support/pages/node/1001">Flash One HU01001</a></div></body></html>'
                if "page=2" in url:
                    if fail_page2["enabled"]:
                        raise RuntimeError("Simulated transient network drop on page 2")
                    return '<html><body><div>2026-10-05 <a href="/support/pages/node/1002">Flash Two HU01002</a></div></body></html>'
                if "/node/1001" in url:
                    return "<html><body><main><h1>Flash One HU01001</h1><p>2026-10-10 Fixed in 8.7.0.2</p></main></body></html>"
                if "/node/1002" in url:
                    return "<html><body><main><h1>Flash Two HU01002</h1><p>2026-10-05 Fixed in 8.7.0.3</p></main></body></html>"
                return "<html><body><main></main></body></html>"

            crawler = support_crawler.IBMSupportCrawler(delay_range=(0.0, 0.0), http_fetcher=fake_fetcher)
            lock_file = tmp_path / "sync.lock"

            res1 = support_sync.run_support_sync(
                trigger_source="test",
                include_one_hop_matrix=False,
                store=store,
                crawler=crawler,
                sources_file=sources_path,
                lock_file=lock_file,
            )
            self.assertEqual(res1["status"], "partial")
            self.assertIsNotNone(store.get_document_meta("ibm-node-1001"))
            self.assertIsNone(store.get_document_meta("ibm-node-1002"))

            fail_page2["enabled"] = False
            fetched_urls.clear()
            res2 = support_sync.run_support_sync(
                trigger_source="test",
                include_one_hop_matrix=False,
                store=store,
                crawler=crawler,
                sources_file=sources_path,
                lock_file=lock_file,
            )
            self.assertEqual(res2["status"], "success")
            self.assertIsNotNone(store.get_document_meta("ibm-node-1002"))
            self.assertFalse(any("page=1" in u for u in fetched_urls))
            self.assertTrue(any("page=2" in u for u in fetched_urls))

            # 第三次執行（上一輪全數 done，模擬下週排程）：應開啟新週期抓到新通告 1003，且跳過舊通告 1001/1002
            def next_week_fetcher(url: str) -> str:
                if "support-information-san-volume-controller" in url:
                    return "<html><body><main><h1>SVC Support Home</h1><p>2026-10-01 Recommended 8.7.0.3</p></main></body></html>"
                if "page=1" in url:
                    return (
                        '<html><body>'
                        '<div>2026-10-18 <a href="/support/pages/node/1003">Flash Three HU01003</a></div>'
                        '<div>2026-10-10 <a href="/support/pages/node/1001">Flash One HU01001</a></div>'
                        '</body></html>'
                    )
                if "/node/1003" in url:
                    return "<html><body><main><h1>Flash Three HU01003</h1><p>2026-10-18 Fixed in 8.7.0.4</p></main></body></html>"
                return "<html><body><main></main></body></html>"

            crawler_next = support_crawler.IBMSupportCrawler(delay_range=(0.0, 0.0), http_fetcher=next_week_fetcher)
            res3 = support_sync.run_support_sync(
                trigger_source="launchd",
                include_one_hop_matrix=False,
                store=store,
                crawler=crawler_next,
                sources_file=sources_path,
                lock_file=lock_file,
            )
            self.assertEqual(res3["status"], "success")
            self.assertIsNotNone(store.get_document_meta("ibm-node-1003"))
            self.assertGreaterEqual(res3["counts"]["added"], 1)

            with support_sync._acquire_sync_lock(lock_file):
                self.assertTrue(support_sync.is_sync_running(lock_file))
                with self.assertRaises(support_sync.SyncAlreadyRunningError):
                    support_sync.run_support_sync(
                        trigger_source="test",
                        store=store,
                        crawler=crawler,
                        sources_file=sources_path,
                        lock_file=lock_file,
                    )
            self.assertFalse(support_sync.is_sync_running(lock_file))

    def test_rag_relevance_routing_and_agent_live_limit(self) -> None:
        """驗證 RAG 智慧分流與 ResearchAgent 本地查詢 + 即時補查單次上限保護。"""
        self.assertEqual(
            rag_core.RAGEngine._classify_support_relevance("FlashSystem 9500 推薦升級版本與相容性", "tier2_spec"),
            "high",
        )
        self.assertEqual(
            rag_core.RAGEngine._classify_support_relevance("HU02510 已知問題怎麼處理", "tier4_architecture"),
            "high",
        )
        self.assertEqual(
            rag_core.RAGEngine._classify_support_relevance("mkvdisk 語法範例", "tier1_cli"),
            "low",
        )

        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(Path(tmp))
            live_doc = support_store.SupportDocument(
                doc_id="ibm-node-9999",
                doc_type="security_bulletin",
                title="Security Bulletin: Storage Virtualize CVE-2026-54321",
                url="https://www.ibm.com/support/pages/node/9999",
                product_codes=["LIVE"],
                affected_versions=["9.1.0.0"],
                fixed_versions=["9.1.0.3"],
                published_date="2026-12-10",
                modified_date="2026-12-10",
                markdown_body="Vulnerability CVE-2026-54321 fixed in 9.1.0.3.",
            )

            agent = research_agent.ResearchAgent()
            with (
                patch.object(support_store, "get_support_store", return_value=store),
                patch.object(config, "SUPPORT_LIVE_FETCH_ENABLED", True),
                patch.object(support_crawler, "live_search_ibm_support", return_value=[live_doc]) as mock_live,
            ):
                out1 = agent._dispatch_tool("fetch_live_ibm_support", {"query_or_id": "CVE-2026-54321"})
                self.assertIn("CVE-2026-54321", out1)
                self.assertEqual(mock_live.call_count, 1)
                # 等待非同步快取執行緒寫入完成，驗證文件與 live_cache 執行紀錄皆落盤
                for _ in range(20):
                    if store.get_document_meta("ibm-node-9999") is not None:
                        break
                    time.sleep(0.05)
                self.assertIsNotNone(store.get_document_meta("ibm-node-9999"))
                runs = store.get_sync_status()["recent_runs"]
                self.assertTrue(any(r["trigger_source"] == "live_cache" for r in runs))

                out2 = agent._dispatch_tool("fetch_live_ibm_support", {"query_or_id": "CVE-2026-99999"})
                self.assertIn("上限", out2)
                self.assertEqual(mock_live.call_count, 1)

            # 驗證即時補查遇連線錯誤時安全降級回傳空陣列
            def broken_fetcher(url: str) -> str:
                raise RuntimeError("network timeout")

            broken_crawler = support_crawler.IBMSupportCrawler(delay_range=(0.0, 0.0), http_fetcher=broken_fetcher)
            self.assertEqual(
                support_crawler.live_search_ibm_support("CVE-2026-00000", timeout_seconds=1.0, crawler=broken_crawler),
                [],
            )

            # 驗證主庫為空但 Support 庫命中 CVE 時，不誤觸零上下文熔斷
            with (
                patch.object(vector_store, "query_kb", return_value=[]),
                patch.object(support_store, "get_support_store", return_value=store),
                patch.object(rag_core.RAGEngine, "_expand_query_terms_with_llm", return_value=[]),
                patch.object(
                    rag_core.RAGEngine,
                    "_call_gemini_api",
                    return_value=(
                        "依據 IBM Security Bulletin，漏洞 CVE-2026-54321 影響 Storage Virtualize 9.1.0.0，"
                        "官方已於微碼版本 9.1.0.3 修復，請儘速規劃線上微碼升級並確認叢集健康狀態。"
                    ),
                ),
                patch.object(config, "LLM_PROVIDER", "gemini"),
                patch.object(config, "GEMINI_API_KEY", "test-key"),
            ):
                rag_res = rag_core.RAGEngine.process_query("請問 CVE-2026-54321 如何處理？")
                self.assertNotEqual(rag_res.get("provider"), "安全熔斷保護層 (Zero-Context Guardrail)")
                self.assertIn("9.1.0.3", rag_res.get("answer", ""))
                self.assertTrue(any(s.get("type") == "support_bulletin" for s in rag_res.get("sources", [])))

    def test_web_admin_support_sync_api_guards(self) -> None:
        """驗證 Web Portal 管理端 Support Sync API 權限保護與併發 409 防護。"""
        client = TestClient(web_app.app)
        # 未登入存取應回傳 401
        r_unauth = client.get("/api/admin/support-sync/status")
        self.assertEqual(r_unauth.status_code, 401)

        # 非管理員身分存取應回傳 403
        with patch.object(web_app, "verify_auth_token", return_value={"username": "bob", "role": "user"}):
            r_forbidden = client.get("/api/admin/support-sync/status")
            self.assertEqual(r_forbidden.status_code, 403)

        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(Path(tmp))
            with (
                patch.object(web_app, "require_admin", return_value={"username": "admin", "role": "admin"}),
                patch.object(support_store, "get_support_store", return_value=store),
                patch.object(support_sync, "is_sync_running", return_value=True),
            ):
                r_status = client.get("/api/admin/support-sync/status")
                self.assertEqual(r_status.status_code, 200)
                self.assertTrue(r_status.json()["running"])

                r_conflict = client.post("/api/admin/support-sync/trigger", json={"force_full": False})
                self.assertEqual(r_conflict.status_code, 409)

    def test_bob_installer_export_and_import_support_kb(self) -> None:
        """驗證 Export_DB_For_New_Mac 底層腳本會一併匯出與還原 support_kb.sqlite3 與 support_vector_db。"""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_home = tmp_path / "fake_home"
            kb_dir = fake_home / ".ibm_flashsystem_kb"
            (kb_dir / "vector_db").mkdir(parents=True)
            (kb_dir / "vector_db" / "chroma.sqlite3").write_text("main_vdb", encoding="utf-8")
            (kb_dir / "support_kb.sqlite3").write_text("sup_sqlite", encoding="utf-8")
            (kb_dir / "support_vector_db").mkdir(parents=True)
            (kb_dir / "support_vector_db" / "chroma.sqlite3").write_text("sup_vdb", encoding="utf-8")

            src_proj = tmp_path / "src_proj"
            (src_proj / "raw_data" / "pdfs").mkdir(parents=True)
            (src_proj / "raw_data" / "pdfs" / "sample.pdf").write_bytes(b"%PDF-1.4")
            (src_proj / "raw_data" / "manual_docs").mkdir(parents=True)
            (src_proj / "raw_data" / "manual_docs" / "official_cli_commands_whitelist.json").write_text(
                "{}", encoding="utf-8"
            )
            (src_proj / "raw_data" / "authoritative_pdfs_fts.sqlite3").write_text("fts", encoding="utf-8")

            bundle_dir = tmp_path / "ssd_bundle"
            with patch.object(Path, "home", return_value=fake_home):
                exp = bob_installer.export_database_bundle(src_proj, bundle_dir)
            self.assertTrue(exp["ok"])
            self.assertTrue((bundle_dir / "support_kb" / "support_kb.sqlite3").is_file())
            self.assertTrue((bundle_dir / "support_kb" / "support_vector_db" / "chroma.sqlite3").is_file())

            target_home = tmp_path / "new_mac_home"
            target_home.mkdir()
            dst_proj = tmp_path / "dst_proj"
            dst_proj.mkdir()
            with patch.object(Path, "home", return_value=target_home):
                imp = bob_installer.import_database_from_source(dst_proj, bundle_dir)
            self.assertTrue(imp.get("support_sqlite"))
            self.assertTrue(imp.get("support_vector_db"))
            self.assertTrue((target_home / ".ibm_flashsystem_kb" / "support_kb.sqlite3").is_file())
            self.assertTrue((target_home / ".ibm_flashsystem_kb" / "support_vector_db" / "chroma.sqlite3").is_file())

    def test_second_hop_seed_incremental_sync_and_dedup(self) -> None:
        """驗證 node/690527 第 2 跳白名單僅補抓尚未入庫之頁面並跳過已存在文件與排除連結。"""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            store = _make_store(tmp_path)
            # 先預放一篇已存在的 5692850，驗證會被去重跳過
            store.upsert_document(
                support_store.SupportDocument(
                    doc_id="ibm-node-5692850",
                    doc_type="compatibility_matrix",
                    title="Concurrent Compatibility",
                    url="https://www.ibm.com/support/pages/node/5692850",
                    product_codes=["STPVGU"],
                    markdown_body="Already cached.",
                )
            )

            sources_path = tmp_path / "support_sources.json"
            sources_path.write_text(
                json.dumps(
                    {
                        "request_delay_seconds": [0.0, 0.0],
                        "allowed_one_hop_domains": ["www.ibm.com"],
                        "second_hop_seeds": [
                            {
                                "seed_url": "https://www.ibm.com/support/pages/node/690527",
                                "product_codes": ["STPVGU", "STSLR9"],
                                "allowed_path_prefixes": ["/support/pages/node/"],
                                "exclude_substrings": ["ibmsearch"],
                                "max_links": 10,
                            }
                        ],
                        "products": [],
                    }
                ),
                encoding="utf-8",
            )

            fetched: List[str] = []

            def fake_fetcher(url: str) -> str:
                fetched.append(url)
                if "/node/690527" in url:
                    return (
                        '<html><body><main>'
                        '<a href="/support/pages/node/5692850">Concurrent Compatibility</a>'
                        '<a href="/support/pages/node/6409554">https://www.ibm.com/support/pages/node/6409554</a>'
                        '<a href="/support/pages/ibmsearch?tc=STPVGU">Search</a>'
                        '<a href="https://evil.example.com/support/pages/node/999">External</a>'
                        '</main></body></html>'
                    )
                if "/node/6409554" in url:
                    return "<html><body><main><h1>CD Release Model FAQ</h1><p>2026-11-01 Fixed in 9.1.3.0</p></main></body></html>"
                return "<html><body><main></main></body></html>"

            crawler = support_crawler.IBMSupportCrawler(delay_range=(0.0, 0.0), http_fetcher=fake_fetcher)
            res = support_sync.run_support_sync(
                trigger_source="test",
                only_two_hop=True,
                store=store,
                crawler=crawler,
                sources_file=sources_path,
                lock_file=tmp_path / "sync.lock",
            )
            self.assertEqual(res["status"], "success")
            self.assertEqual(res["counts"]["added"], 1)
            self.assertEqual(res["counts"]["skipped"], 1)
            self.assertIsNotNone(store.get_document_meta("ibm-node-6409554"))
            # 已存在的 5692850 不應重複發起 HTTP 抓取
            self.assertFalse(any("/node/5692850" in u for u in fetched))
            self.assertFalse(any("evil.example.com" in u for u in fetched))

    def test_technote_expansion_filters_quickorder_and_dedups(self) -> None:
        """驗證 --only-technotes 會過濾 fixcentral/quickorder、跳過已入庫文章並正確分類 technote。"""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            store = _make_store(tmp_path)
            # 先預放一篇已入庫的 700001
            store.upsert_document(
                support_store.SupportDocument(
                    doc_id="ibm-node-700001",
                    doc_type="flash",
                    title="Existing Flash",
                    url="https://www.ibm.com/support/pages/node/700001",
                    product_codes=["STPVGU"],
                    modified_date="2026-11-01",
                    markdown_body="Existing content.",
                )
            )

            sources_path = tmp_path / "support_sources.json"
            sources_path.write_text(
                json.dumps(
                    {
                        "lookback_years": 3,
                        "min_code_version": "8.4",
                        "request_delay_seconds": [0.0, 0.0],
                        "products": [],
                        "technote_expansion": {
                            "target_tcs": ["STHGUJ"],
                            "max_pages_per_tc": 1,
                            "only_node_pages": True,
                        },
                    }
                ),
                encoding="utf-8",
            )

            fetched: List[str] = []

            def fake_fetcher(url: str) -> str:
                fetched.append(url)
                if "ibmsearch" in url:
                    return (
                        "<html><body>"
                        '<div>2026-12-01 <a href="https://www.ibm.com/support/fixcentral/quickorder?fixids=9.1.3">Fix Central Download</a></div>'
                        '<div>2026-11-01 <a href="/support/pages/node/700001">Existing Flash</a></div>'
                        '<div>2026-12-10 <a href="/support/pages/node/700002">How to collect MustGather logs for FlashSystem 5200</a></div>'
                        "</body></html>"
                    )
                if "/node/700002" in url:
                    return (
                        "<html><body><main><h1>How to collect MustGather logs for FlashSystem 5200</h1>"
                        "<p>2026-12-10 Use snap command or GUI support package for 9.1.3.</p></main></body></html>"
                    )
                return "<html><body><main></main></body></html>"

            crawler = support_crawler.IBMSupportCrawler(delay_range=(0.0, 0.0), http_fetcher=fake_fetcher)
            res = support_sync.run_support_sync(
                trigger_source="test",
                only_technotes=True,
                store=store,
                crawler=crawler,
                sources_file=sources_path,
                lock_file=tmp_path / "sync.lock",
            )
            self.assertEqual(res["status"], "success")
            self.assertEqual(res["counts"]["added"], 1)
            self.assertEqual(res["counts"]["skipped"], 1)
            meta = store.get_document_meta("ibm-node-700002")
            self.assertIsNotNone(meta)
            assert meta is not None
            self.assertEqual(meta["doc_type"], "technote")
            self.assertFalse(any("quickorder" in u for u in fetched))
            self.assertFalse(any("/node/700001" in u for u in fetched))
            cp = store.get_checkpoint("technote_tc:STHGUJ")
            self.assertIsNotNone(cp)
            assert cp is not None
            self.assertEqual(cp["status"], "done")


if __name__ == "__main__":
    unittest.main()
