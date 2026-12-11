import os
import sys
import unittest
from pathlib import Path

# 確保專案根目錄在 sys.path 中
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import grounding_auditor
import rag_core
import research_agent


class TestAutonomousResearchAgentAndCliVerifier(unittest.TestCase):
    """
    針對自主多輪研究代理（ResearchAgent）與官方 CLI 指令/-flag 硬體稽核器的端到端驗收測試。
    """

    def test_cli_command_and_flag_verifier(self) -> None:
        """
        關卡 1：CLI 指令與 -flag 參數硬體檢查器與 ResearchAgent 工具單元驗證
        - 偽參數 (-action, -storagepool, -rpo, -system, -topology async) 與偽指令 (mkstoragepartition) 必須被攔截
        - 9.1.0 官方真實指令與參數必須完全放行
        """
        auditor = grounding_auditor.GroundingAuditor()

        # 1. 偽指令與偽旗標攔截驗證
        bad_text = (
            "步驟一：執行 `managegrid -action add -storagepool Pool0`。\n"
            "步驟二：執行 `mkreplicationpolicy -name pol1 -topology async -rpo 60 -system sys2`。\n"
            "步驟三：執行 `mkstoragepartition -name part1`。\n"
        )
        bad_res = auditor.audit_response("CLI 語法測試", bad_text)
        self.assertFalse(bad_res["passed"], "包含偽指令或虛構 -flag 參數的文本必須被攔截 (passed=False)")
        corrections_joined = "\n".join(bad_res.get("corrections", []))
        self.assertIn("-action", corrections_joined, "應指出 managegrid 缺少 -action 參數")
        self.assertIn("-rpo", corrections_joined, "應指出 mkreplicationpolicy 無 -rpo 參數")
        self.assertIn("async", corrections_joined, "應指出 -topology async 非合法枚舉值")
        self.assertIn("mkstoragepartition", corrections_joined, "應指出 mkstoragepartition 為 9.1.0 非法指令")

        # 2. 9.1.0 官方合法指令與參數正面放行驗證
        good_text = (
            "請依官方 9.1.0 指令建立複製策略與儲存分區：\n"
            "```bash\n"
            "mkreplicationpolicy -name PBHA_DR_Pol -topology 2-site-ha -location1system sys1 -location1iogrp 0 -location2system sys2 -location2iogrp 0\n"
            "mkreplicationpolicy -name DR_Pol -topology 2-site-async-dr -rpoalert 300 -location1system sys1 -location1iogrp 0 -location2system sys3 -location2iogrp 0\n"
            "mkpartition -name HA_Partition -replicationpolicy PBHA_DR_Pol\n"
            "stop3sitercconsistgrp 3site_cg0\n"
            "```\n"
        )
        good_res = auditor.audit_response("CLI 合法性驗證", good_text)
        self.assertTrue(
            good_res["passed"],
            f"100% 符合 9.1.0/8.5.x 官方手冊的指令竟被誤殺: {good_res.get('corrections')}",
        )

        # 3. 驗證 ResearchAgent 四大查證工具可直接運行（TOC、翻頁、CLI 核實）
        agent = research_agent.ResearchAgent()
        toc_out = agent._tool_inspect_redbook_toc({"keywords": ["Policy-Based", "HyperSwap", "3-Site"]})
        self.assertIn("sg248569.pdf", toc_out.lower(), "inspect_redbook_toc 應能定位 sg248569.pdf")

        pages_out = agent._tool_read_pdf_pages({"pdf_name": "sg248569.pdf", "start_page": 52, "end_page": 54})
        self.assertIn("第 52 頁", pages_out, "read_pdf_pages 應成功讀取 sg248569.pdf 第 52 頁")

        cli_out = agent._tool_verify_cli_commands({"command_names": ["mkpartition", "mkreplicationpolicy"]})
        self.assertIn("9.1.0_svc_bkmap_cliguidebk.pdf", cli_out, "verify_cli_commands 應附上 9.1.0 CLI 手冊出處")
        self.assertIn("-rpoalert", cli_out, "verify_cli_commands 應精確列出 -rpoalert 參數")

    def test_whitepaper_parity_3site_q1_and_q2(self) -> None:
        """
        關卡 2：真實端到端多輪深度研究驗收（對齊 CLI / 白皮書深度品質）
        測試 Q1（3-Site 替代與複製線路塞爆影響 Production I/O）與 Q2（HyperSwap 雙站點 3-Site 轉型完整遷移架構與流程），
        驗證回答涵蓋紅皮書關鍵架構機制並 100% 通過 CLI 真理稽核。
        """
        auditor = grounding_auditor.GroundingAuditor()

        # Q1：詢問取代 3-Site Replication 與複製線路塞爆影響 Production I/O
        q1 = "客户在问有新的solution 取代3-site replication嗎? 他們最近又因為copy線路塞爆問題影響production IO"
        res1 = rag_core.process_query(q1, top_k=25)
        ans1 = res1.get("answer", "")
        trace1 = res1.get("tool_trace") or []

        self.assertGreater(len(ans1), 400, "Q1 回答內容過短，未達到專家報告完整度")
        self.assertGreater(len(trace1), 0, f"Q1 必須觸發 ResearchAgent 工具調用，實際 provider={res1.get('provider')}")

        ans1_low = ans1.lower()
        self.assertTrue(
            "policy-based" in ans1_low or "pbr" in ans1_low or "pbha" in ans1_low,
            "Q1 必須點出 Policy-Based Replication (PBR) / PBHA 作為次世代替代方案",
        )
        self.assertTrue(
            "backpressure" in ans1_low or "背壓" in ans1_low or "cache" in ans1_low or "快取" in ans1_low,
            "Q1 必須解釋 Write Backpressure / 快取消耗對 Production I/O 的影響機制",
        )
        self.assertTrue(
            "journaling" in ans1_low or "cycling" in ans1_low or "gmcv" in ans1_low,
            "Q1 必須比較 PBR Journaling 與傳統 Cycling / GMCV 的差異",
        )

        audit1 = auditor.audit_response(q1, ans1)
        self.assertTrue(
            audit1["passed"],
            f"Q1 回答仍殘留非法 CLI 指令或旗標: {audit1.get('corrections')}",
        )

        # Q2：追問目前使用含 HyperSwap 雙站點之舊版 3-Site Replication，欲完全轉移至新架構之注意事項與完整流程
        chat_history = [
            {"role": "user", "content": q1},
            {"role": "assistant", "content": ans1},
        ]
        q2 = "若是他們目前就是用舊版的 3-site replication 且有兩個站點是 HyperSwap 架構，想要改用新的解決方案，請問該注意什麼? 如果要完全轉移至新架構，完整流程為何?"
        res2 = rag_core.process_query(q2, top_k=25, chat_history=chat_history)
        ans2 = res2.get("answer", "")
        trace2 = res2.get("tool_trace") or []

        self.assertGreater(len(ans2), 800, "Q2 轉移規劃回答過短，未展開多階段流程與風險")
        self.assertGreater(len(trace2), 0, f"Q2 必須觸發 ResearchAgent 工具調用，實際 provider={res2.get('provider')}")

        ans2_low = ans2.lower()
        # 關鍵技術深度項目逐一驗收
        self.assertTrue(
            "cascaded" in ans2_low or "串聯" in ans2_low or "orchestrator" in ans2_low,
            "Q2 必須論及 Cascaded（串聯拓撲）短期止血或 3-Site Orchestrator 角色除役",
        )
        self.assertTrue(
            "i/o group" in ans2_low or "io group" in ans2_low or "獨立系統" in ans2_low or "單一叢集" in ans2_low,
            "Q2 必須說明 HyperSwap 單一叢集 2-I/O Group 需拆解為兩座獨立系統以符合 PBHA",
        )
        self.assertTrue(
            "change volume" in ans2_low or "gmcv" in ans2_low,
            "Q2 必須強調不可直接轉換，須先拆除 Change Volumes (GMCV) 與傳統 RC 關係",
        )
        self.assertTrue(
            "ha" in ans2_low and ("空窗" in ans2_low or "降級" in ans2_low or "單邊" in ans2_low or "風險" in ans2_low or "window" in ans2_low),
            "Q2 必須明確警告拆解 HyperSwap 至 PBHA 轉換期間存在短暫 HA 保護空窗/降級風險",
        )
        self.assertTrue(
            "mkpartition" in ans2_low or "mkreplicationpolicy" in ans2_low,
            "Q2 應提供 9.1.0 正統建置指令 mkpartition / mkreplicationpolicy",
        )

        audit2 = auditor.audit_response(q2, ans2)
        self.assertTrue(
            audit2["passed"],
            f"Q2 回答仍殘留非法 CLI 指令或旗標: {audit2.get('corrections')}",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
