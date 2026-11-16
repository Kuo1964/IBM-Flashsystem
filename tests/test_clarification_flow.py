"""
單元測試：模糊提問優先釐清機制驗證 (Ambiguity Clarification Flow Test)
驗證 prompts.py 與相關邏輯在面對模糊或缺乏關鍵邊界條件提問時，能正確引導先釐清後回答。
"""

import unittest
import prompts


class TestClarificationFlow(unittest.TestCase):
    """測試模糊提問與明確提問在提示詞層級的動態行為"""

    def test_vague_queries_detection(self):
        """測試模糊、過於寬泛或缺少具體參數的提問是否被正確標記為需釐清"""
        vague_queries = [
            "儲存怎麼備份？",
            "我想做資料遷移",
            "設備故障如何處置？",
            "Volume 怎麼擴充？",
            "效能很慢怎麼辦？"
        ]
        for q in vague_queries:
            with self.subTest(query=q):
                is_vague = prompts.is_underspecified_query(q)
                self.assertTrue(
                    is_vague,
                    f"提問 '{q}' 應被判定為模糊/缺乏關鍵參數，但未被判定為需釐清。"
                )

    def test_specific_queries_detection(self):
        """測試具備明確機型、指令或錯誤碼之具體提問是否正確識別為明確提問"""
        specific_queries = [
            "FS9200 Slot 2 如何選配安裝 SAS 介面卡？",
            "migratevdisk -copy 1 進行中如何使用 chmigratestatus 動態調速？",
            "FlashSystem 遇到錯誤代碼 1620 的標準排查步驟是什麼？",
            "FS5200 更換 Canister 1 的前置步驟與安全規範",
            "如何在雙站點配置 Policy-Based HA (PBHA) 夥伴關係？"
        ]
        for q in specific_queries:
            with self.subTest(query=q):
                is_vague = prompts.is_underspecified_query(q)
                self.assertFalse(
                    is_vague,
                    f"具體提問 '{q}' 具有明確技術實體，不應被判定為模糊提問。"
                )

    def test_prompt_injection_for_vague_query(self):
        """測試模糊提問生成的提示詞是否包含先釐清再回答的引導指引"""
        vague_q = "我想進行儲存擴充"
        dummy_context = "【官方文件】：IBM FlashSystem 擴充指南..."
        prompt = prompts.build_antigravity_master_prompt(vague_q, dummy_context)

        # 驗證是否注入了 Clarify Before Answering 提示且融入四步結構第一章節
        self.assertIn("提問邊界引導提示 (Clarify Before Answering)", prompt)
        self.assertIn("技術定性與微碼世代邊界", prompt)
        self.assertIn("嚴格接續完成第二、三、四步的深入技術剖析", prompt)

    def test_prompt_injection_for_specific_query(self):
        """測試明確提問生成的提示詞不額外注入模糊警告，直接進行直答"""
        specific_q = "FS7300 如何使用 chportethernet 修改 MTU 9000？"
        dummy_context = "【官方文件】：chportethernet 指令說明..."
        prompt = prompts.build_antigravity_master_prompt(specific_q, dummy_context)

        # 具體提問應直接直擊核心，不應觸發模糊引導提示
        self.assertNotIn("提問邊界引導提示 (Clarify Before Answering)", prompt)


if __name__ == "__main__":
    unittest.main()
