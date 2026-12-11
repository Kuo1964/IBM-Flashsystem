import unittest
import sqlite3
from pathlib import Path
from grounding_auditor import GroundingAuditor

class TestChvolumegroupSuspendHallucination(unittest.TestCase):
    def test_db_does_not_contain_corrupted_sop_or_suspend_command(self):
        """驗證資料庫與 FTS 全文索引中不應包含假造的 chvolumegroup -suspend 或未經原廠驗證的 SOP"""
        fts_path = Path("raw_data/authoritative_pdfs_fts.sqlite3")
        self.assertTrue(fts_path.exists(), "FTS database file must exist")
        
        conn = sqlite3.connect(fts_path)
        cur = conn.cursor()
        
        # 1. 檢查是否包含假造指令 chvolumegroup -suspend
        cur.execute("SELECT count(*) FROM pdf_pages_fts WHERE content LIKE '%chvolumegroup -suspend%'")
        suspend_count = cur.fetchone()[0]
        
        # 2. 檢查是否包含未經認證的舊 SOP PDF
        cur.execute("SELECT count(*) FROM indexed_pdfs WHERE source = 'IBM_FlashSystem_5600_PBHA_Expansion_SOP.pdf'")
        sop_count = cur.fetchone()[0]
        
        conn.close()
        
        self.assertEqual(suspend_count, 0, f"Found {suspend_count} entries containing 'chvolumegroup -suspend' in FTS DB!")
        self.assertEqual(sop_count, 0, f"Found {sop_count} entries of 'IBM_FlashSystem_5600_PBHA_Expansion_SOP.pdf' in indexed_pdfs!")

    def test_grounding_auditor_catches_chvolumegroup_suspend_and_resume(self):
        """驗證 GroundingAuditor 能精準攔截 chvolumegroup -suspend 與 -resume 並給出官方正確替換指令"""
        auditor = GroundingAuditor()
        
        bad_draft = """
        在進行維護時，請先執行以下指令：
        ```bash
        chvolumegroup -suspend vg_production
        ```
        維護完成後，執行：
        ```bash
        chvolumegroup -resume vg_production
        ```
        """
        
        result = auditor.audit_response("如何暫停 PBHA 複製？", bad_draft)
        
        self.assertFalse(result["passed"], "Auditor should fail when chvolumegroup -suspend or -resume is present")
        
        hallucination_cmds = [h.get("invalid_command") for h in result.get("hallucinations", [])]
        matched = any("-suspend" in str(cmd) or "chvolumegroup -suspend" in str(cmd) for cmd in hallucination_cmds)
        self.assertTrue(matched, f"Expected chvolumegroup -suspend in hallucinations, got: {hallucination_cmds}")
        
        corrections_text = " ".join(result.get("corrections", []))
        self.assertTrue(
            "chvolumegroupreplication -mode independent" in corrections_text or "chvolumegroup -noreplicationpolicy" in corrections_text,
            f"Expected official command in corrections, got: {corrections_text}"
        )

if __name__ == '__main__':
    unittest.main()
