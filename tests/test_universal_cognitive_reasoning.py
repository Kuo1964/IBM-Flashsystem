import unittest
import inspect
import sys
import os
from unittest.mock import patch

# 確保當前目錄在 sys.path
current_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(current_dir)
if parent_dir not in sys.path:
    sys.path.insert(0, parent_dir)

from collections import Counter
import prompts
import grounding_auditor
import vector_store
import rag_core
import config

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
        必須包含 9.1.0 官方正統指令 mkpartition，且嚴格禁止幻覺指令 mkstoragepartition 與 mkquorumapp
        """
        system_prompt = prompts.ANTIGRAVITY_MASTER_SYSTEM_PROMPT
        
        # 必須包含正確官方指令
        self.assertIn("mkpartition", system_prompt, "官方指令字典中必須包含 mkpartition")
        
        # 必須明確列入嚴格禁止的假指令清單
        self.assertIn("mkstoragepartition", system_prompt, "禁制清單必須明確列出 mkstoragepartition 避免幻覺")
        self.assertIn("mkquorumapp", system_prompt, "禁制清單必須明確列出 mkquorumapp 避免幻覺")

        # 驗證 Grounding Auditor 能夠檢測出偽指令
        auditor = grounding_auditor.GroundingAuditor()
        text_with_fake = "請執行 mkstoragepartition -name HA_Part 並使用 mkquorumapp 部署仲裁"
        audit_res = auditor.audit_response("test", text_with_fake)
        
        self.assertFalse(audit_res["passed"], "包含偽指令的回答必須被標記為 passed=False")
        invalid_cmds = [h.get("invalid_command") for h in audit_res.get("hallucinations", [])]
        self.assertIn("mkstoragepartition", invalid_cmds, "Grounding Auditor 必須識別出 mkstoragepartition 違規")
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
        將輸出文本中的虛構/過時指令 (mkstoragepartition / lsstoragepartition) 自動修正為 9.1.0 官方合法指令 (mkpartition / lspartition)
        """
        auditor = grounding_auditor.GroundingAuditor()
        raw_text = "請在叢集執行 mkstoragepartition -name HA_Part 並透過 lsstoragepartition 檢查"
        corrected_text = auditor.sanitize_and_correct_commands(raw_text)
        
        self.assertNotIn("mkstoragepartition", corrected_text, "自動矯正後不得殘留偽指令 mkstoragepartition")
        self.assertIn("mkpartition", corrected_text, "必須自動替換為官方標準指令 mkpartition")
        self.assertNotIn("lsstoragepartition", corrected_text, "自動矯正後不得殘留偽指令 lsstoragepartition")
        self.assertIn("lspartition", corrected_text, "必須自動替換為官方標準指令 lspartition")

    def test_retrieval_diversity_and_cross_query_discrimination(self):
        """
        驗證縫隙 1 (Seam 1)：權威紅皮書 BM25 索引、單一來源多樣性動態上限 (Top-3 <= 5, 其餘 <= 2) 與跨問題區分度
        """
        def _norm_src(name: str) -> str:
            low = (name or "").strip().lower()
            return low[:-4] if low.endswith(".pdf") else low

        q1 = "客户在问有新的solution 取代3-site replication嗎? 他們最近又因為copy線路塞爆問題影響production IO"
        exp1 = ["Policy-Based Replication", "3-site replication", "journaling", "cycling", "backpressure"]
        res1 = vector_store.query_kb(q1, top_k=25, expanded_terms=exp1)

        q2 = "我的环境是 FlashSystem 5600 两座，做 PBHA，上面有 100TB 的资料。现在我要针对每一座去新增硬盘的空间，先把原来的硬盘全部换成两倍容量的硬盘"
        exp2 = ["FlashSystem 5600", "PBHA", "DRAID", "expansion"]
        res2 = vector_store.query_kb(q2, top_k=25, expanded_terms=exp2)

        self.assertGreater(len(res1), 0, "Q1 檢索結果不應為空")
        self.assertGreater(len(res2), 0, "Q2 檢索結果不應為空")

        sources1 = [_norm_src(r["metadata"].get("source", "")) for r in res1]
        sources2 = [_norm_src(r["metadata"].get("source", "")) for r in res2]

        # 1. Top-3 核心專書動態配額 <= 5，其餘單一來源數量上限 <= 2
        counts1 = Counter(sources1)
        counts2 = Counter(sources2)
        for src, cnt in counts1.items():
            self.assertLessEqual(cnt, 5, f"Q1 來源 {src} 重複出現 {cnt} 次，超過核心專書上限 5")
        for src, cnt in counts2.items():
            self.assertLessEqual(cnt, 5, f"Q2 來源 {src} 重複出現 {cnt} 次，超過核心專書上限 5")
        self.assertLessEqual(sum(1 for cnt in counts1.values() if cnt > 2), 3, "Q1 超過 2 筆的來源不應超過 3 本核心專書")
        self.assertLessEqual(sum(1 for cnt in counts2.values() if cnt > 2), 3, "Q2 超過 2 筆的來源不應超過 3 本核心專書")

        # 2. 前 5 名來源集合不可完全雷同
        self.assertNotEqual(sources1[:5], sources2[:5], "不同問題的前 5 名來源不應完全相同")

        # 3. Q1 應命中對應權威手冊（相容去 .pdf 後綴）
        auth_q1 = {"sg248569", "redp5704", "ibm_flashsystem_3-site_replication_modernization_architecture_guide"}
        self.assertTrue(any(s in auth_q1 for s in sources1), f"Q1 未命中預期權威手冊，實際來源: {sources1[:10]}")

        # 4. Q2 應命中對應權威手冊（相容去 .pdf 後綴）
        auth_q2 = {
            "ibm_flashsystem_5600_pbha_expansion_guide_official",
            "ibm_flashsystem_5600_pbha_expansion_sop",
            "sg248569",
            "sg248604",
            "fs5600_pdfguide",
        }
        self.assertTrue(any(s in auth_q2 for s in sources2), f"Q2 未命中預期權威手冊，實際來源: {sources2[:10]}")

    def test_unified_four_step_structure_without_conflicting_templates(self):
        """
        驗證縫隙 2 (Seam 2)：Prompt 移除衝突舊模板，統一收斂為四步儲存工程思維結構
        """
        sys_prompt = prompts.ANTIGRAVITY_MASTER_SYSTEM_PROMPT
        self.assertNotIn(
            "💡 二、 基準情境處置指引與標準 CLI",
            sys_prompt,
            "系統提示詞不應保留會造成人格分裂的舊版基準情境模板"
        )

        required_headers = [
            "### 🏛️ 一、 技術定性與微碼世代邊界 (Paradigm, Code Level & Physical Boundaries)",
            "### ⚙️ 二、 底層機制與數據路徑剖析 (Internal Mechanics & Data Path Analysis)",
            "### ⚠️ 三、 生產衝擊與風險邊界評估 (Blast Radius, Exposure Window & Risks)",
            "### 💻 四、 端到端標準實施步驟與驗證 CLI (End-to-End SOP & Verification)",
        ]
        for header in required_headers:
            self.assertIn(header, sys_prompt, f"系統提示詞必須明確定義標準章節結構: {header}")

        # 驗證 build_antigravity_master_prompt 面對模糊提問亦不強制覆蓋為舊模板
        vague_prompt = prompts.build_antigravity_master_prompt("我想備份", "參考資料...")
        self.assertNotIn("💡 二、 基準情境處置指引與標準 CLI", vague_prompt)

        # 驗證 build_grounding_judge_prompt 支援 violations 參數並要求保留四步結構
        judge_prompt = prompts.build_grounding_judge_prompt(
            "test query",
            "test context",
            "test draft",
            violations=["🚨 嚴禁使用幻想指令 `mkpartition`"]
        )
        self.assertIn("mkpartition", judge_prompt, "Judge Prompt 必須注入具體違規清單")
        self.assertIn("技術定性與微碼世代邊界", judge_prompt, "Judge Prompt 必須要求保留四步工程結構")

    def test_rag_core_unified_parameters_and_conditional_judge(self):
        """
        驗證縫隙 3 (Seam 3)：統一 top_k=25、消除重複 process_query 死代碼與條件式 Grounding Judge
        """
        self.assertEqual(
            inspect.signature(rag_core.process_query).parameters["top_k"].default,
            25,
            "模組級 rag_core.process_query 的 top_k 預設值必須統一為 25"
        )
        self.assertEqual(
            inspect.signature(rag_core.async_process_query).parameters["top_k"].default,
            25,
            "模組級 rag_core.async_process_query 的 top_k 預設值必須統一為 25"
        )
        self.assertEqual(
            inspect.getsource(rag_core.RAGEngine).count("def process_query("),
            1,
            "RAGEngine 不得存在重複覆蓋的 process_query 死代碼"
        )

        dummy_chunks = [{
            "id": "doc1",
            "content": "Policy-Based Replication (PBR) replaces legacy 3-Site Orchestrator.",
            "metadata": {"source": "sg248569.pdf", "page": 32, "type": "pdf"},
            "similarity_score": 0.95
        }]

        clean_draft = (
            "### 🏛️ 一、 技術定性與微碼世代邊界\n" + ("標準合法技術說明。" * 10) +
            "\n```bash\nlssystem\nmkreplicationpolicy -name HA_Policy\nlsreplicationpolicy\n```\n"
        )
        dirty_draft = (
            "### 🏛️ 一、 技術定性與微碼世代邊界\n" + ("包含未授權指令的技術說明。" * 10) +
            "\n```bash\nmkfakecommand -test 1\n```\n"
        )
        fixed_draft = clean_draft

        with patch.object(config, "GEMINI_API_KEY", "test_key"), \
             patch.object(config, "LLM_PROVIDER", "gemini"), \
             patch.object(rag_core.RAGEngine, "_expand_query_terms_with_llm", return_value=[]), \
             patch("vector_store.query_kb", return_value=dummy_chunks), \
             patch("universal_ambiguity_detector.UniversalAmbiguityDetector.evaluate_clash", return_value={"has_clash": False}):

            # 情境 1：初稿合法通過 GroundingAuditor ➔ 不可觸發第二次 Judge API 呼叫
            with patch.object(rag_core.RAGEngine, "_call_gemini_api", return_value=clean_draft) as mock_clean:
                res_clean = rag_core.RAGEngine.process_query("如何在雙站點建立複製原則？", top_k=25)
                self.assertEqual(mock_clean.call_count, 1, "初稿合法通過審計時，不應額外消耗 LLM Judge API")
                self.assertIn("mkreplicationpolicy", res_clean["answer"])

            # 情境 2：初稿含偽指令未通過審計 ➔ 必須觸發第二次 Judge API 呼叫並注入違規清單
            with patch.object(rag_core.RAGEngine, "_call_gemini_api", side_effect=[dirty_draft, fixed_draft]) as mock_dirty:
                res_dirty = rag_core.RAGEngine.process_query("如何在雙站點建立複製原則？", top_k=25)
                self.assertEqual(mock_dirty.call_count, 2, "初稿未通過審計時，必須觸發條件式 LLM Judge 修正")
                judge_call_prompt = mock_dirty.call_args_list[1][0][0]
                self.assertIn("mkfakecommand", judge_call_prompt, "條件式 Judge 必須收到具體偽指令違規說明")
                self.assertNotIn("mkfakecommand", res_dirty["answer"])

if __name__ == '__main__':
    unittest.main()
