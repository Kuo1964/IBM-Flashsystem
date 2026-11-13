import unittest
import sys
import os

# 確保當前目錄在 sys.path
current_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(current_dir)
if parent_dir not in sys.path:
    sys.path.insert(0, parent_dir)

import prompts
import grounding_auditor

class TestUniversalCognitiveReasoning(unittest.TestCase):

    def test_universal_cognitive_protocol_in_prompt(self):
        """
        驗證公共縫隙 1：Prompt 中是否已具備跨所有問題的「通用儲存工程四步思維協議」
        確保無論任何問題，生成的解答框架皆遵循：
        1. 技術定性與微碼世代邊界 (Paradigm & Code Level)
        2. 底層機制與數據路徑推論 (Data Path & Mechanics)
        3. 生產衝擊與高可用空窗評估 (Blast Radius & Risks)
        4. 端到端實施與微碼指令合成 (Full SOP & Verification)
        """
        prompt = prompts.build_antigravity_master_prompt("客戶詢問 3-site replication 替代方案與複製塞車", "參考資料...")
        
        self.assertTrue(
            "通用儲存工程四步思維協議" in prompt or "通用儲存架構推論協議" in prompt,
            "Prompt 必須宣告『通用儲存工程四步思維協議』"
        )
        self.assertTrue(
            "技術定性與微碼世代邊界" in prompt or "Paradigm & Code Level" in prompt,
            "必須包含第一步：技術定性與微碼世代邊界"
        )
        self.assertTrue(
            "底層機制與數據路徑推論" in prompt or "Data Path & Mechanics" in prompt,
            "必須包含第二步：底層機制與數據路徑推論"
        )
        self.assertTrue(
            "生產衝擊與高可用空窗評估" in prompt or "Blast Radius & Risks" in prompt,
            "必須包含第三步：生產衝擊與高可用空窗評估"
        )
        self.assertTrue(
            "端到端實施與微碼指令合成" in prompt or "Full SOP & Verification" in prompt,
            "必須包含第四步：端到端實施與微碼指令合成"
        )

    def test_cli_syntax_integrity_and_fake_command_blocking(self):
        """
        驗證公共縫隙 2：官方合法指令字典與偽指令嚴格阻斷
        必須包含正確的 mkstoragepartition，且嚴格禁止自創的 mkpartition 與 mkquorumapp
        """
        system_prompt = prompts.ANTIGRAVITY_MASTER_SYSTEM_PROMPT
        
        # 必須包含正確官方指令
        self.assertIn("mkstoragepartition", system_prompt, "官方指令字典中必須包含 mkstoragepartition")
        
        # 必須明確列入嚴格禁止的假指令清單
        self.assertIn("mkpartition", system_prompt, "禁制清單必須明確列出 mkpartition 避免幻覺")
        self.assertIn("mkquorumapp", system_prompt, "禁制清單必須明確列出 mkquorumapp 避免幻覺")

        # 驗證 Grounding Auditor 能夠檢測出偽指令
        auditor = grounding_auditor.GroundingAuditor()
        text_with_fake = "請執行 mkpartition -name HA_Part 並使用 mkquorumapp 部署仲裁"
        audit_res = auditor.audit_response("test", text_with_fake)
        
        self.assertFalse(audit_res["passed"], "包含偽指令的回答必須被標記為 passed=False")
        invalid_cmds = [h.get("invalid_command") for h in audit_res.get("hallucinations", [])]
        self.assertIn("mkpartition", invalid_cmds, "Grounding Auditor 必須識別出 mkpartition 違規")
        self.assertIn("mkquorumapp", invalid_cmds, "Grounding Auditor 必須識別出 mkquorumapp 違規")

    def test_architecture_query_non_deflection(self):
        """
        驗證公共縫隙 3：架構技術提問不被誤判為模糊提問 (Non-Deflection)
        確保 3-site、volume mobility、safeguarded 等架構問題不會被強制降級拆成情境 A/B
        """
        query_3site = "客户在问有新的solution 取代3-site replication嗎? 他們最近又因為copy線路塞爆問題影響production IO"
        self.assertFalse(prompts.is_underspecified_query(query_3site), "包含 3-site replication 具體架構主題，不得判定為模糊提問！")
        
        query_mobility = "如何使用 volume mobility 進行跨儲存系統無中斷搬遷？"
        self.assertFalse(prompts.is_underspecified_query(query_mobility), "包含 volume mobility 具體功能，不得判定為模糊提問！")

        query_safeguard = "如何配置 safeguarded copy 快照原則？"
        self.assertFalse(prompts.is_underspecified_query(query_safeguard), "包含 safeguarded copy 具體功能，不得判定為模糊提問！")

        # 真實模糊提問仍應正確識別
        self.assertTrue(prompts.is_underspecified_query("我想備份"), "過於簡短且無具體實體，應判定為模糊提問")
        self.assertTrue(prompts.is_underspecified_query("硬碟壞了怎麼辦"), "無機型與具體代碼，應判定為模糊提問")

    def test_grounding_auditor_auto_correction(self):
        """
        驗證公共縫隙 4：Grounding Auditor 自動語法過濾與指令矯正
        將輸出文本中的非法指令 (mkpartition) 自動修正為官方合法指令 (mkstoragepartition)
        """
        auditor = grounding_auditor.GroundingAuditor()
        raw_text = "請在叢集執行 mkpartition -name HA_Part 並透過 lspartition 檢查"
        corrected_text = auditor.sanitize_and_correct_commands(raw_text)
        
        self.assertNotIn("mkpartition", corrected_text, "自動矯正後不得殘留偽指令 mkpartition")
        self.assertIn("mkstoragepartition", corrected_text, "必須自動替換為官方標準指令 mkstoragepartition")
        self.assertNotIn("lspartition", corrected_text, "自動矯正後不得殘留偽指令 lspartition")
        self.assertIn("lsstoragepartition", corrected_text, "必須自動替換為官方標準指令 lsstoragepartition")

if __name__ == '__main__':
    unittest.main()
