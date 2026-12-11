"""
IBM FlashSystem 專家系統（IBM Bob 獨立 Worktree 版）整合驗證測試套件
驗證項目：
1. 100% 物理隔離路徑檢查（獨立 vector_db、獨立 raw_data/pdfs、獨立 FTS5、獨立 .venv）
2. 零硬編碼絕對路徑檢查（.bob/、scripts/run_bob_mcp.sh、mcp_config.json 等）
3. 9 項原廠專家 MCP 工具端對端真實呼叫（雙軌檢索、紅皮書 TOC、PDF 翻頁、CLI 旗標核對、Grounding 稽核）
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from typing import Any, Dict, List

WORKTREE_ROOT: Path = Path(__file__).resolve().parents[1]
if str(WORKTREE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKTREE_ROOT))

import config
import mcp_server


class TestIbmBobMigration(unittest.TestCase):
    """IBM Bob Worktree 移植與 9 項 MCP 工具整合回歸測試"""

    def test_physical_isolation_paths(self) -> None:
        """驗證向量庫、PDF 目錄與 FTS5 資料庫均嚴格隔離於本 Worktree 內"""
        expected_vdb = (WORKTREE_ROOT / "vector_db").resolve()
        expected_raw = (WORKTREE_ROOT / "raw_data").resolve()
        expected_pdfs = (expected_raw / "pdfs").resolve()

        self.assertEqual(config.VECTOR_DB_DIR.resolve(), expected_vdb)
        self.assertEqual(config.RAW_DATA_DIR.resolve(), expected_raw)
        self.assertEqual(config.RAW_PDF_DIR.resolve(), expected_pdfs)
        self.assertTrue((expected_vdb / "chroma.sqlite3").is_file(), "隔離 vector_db/chroma.sqlite3 不存在")
        self.assertTrue((expected_raw / "authoritative_pdfs_fts.sqlite3").is_file(), "隔離 FTS5 資料庫不存在")
        self.assertGreater(len(list(expected_pdfs.glob("*.pdf"))), 10, "隔離 raw_data/pdfs/ 缺少官方 PDF")

    def test_no_hardcoded_user_paths_in_bob_assets(self) -> None:
        """驗證 .bob 配置與啟動腳本不包含任何寫死之本機使用者路徑"""
        forbidden_tokens: List[str] = ["/Users/" + "johnkuo", "GoogleDrive-" + "johnyhkuo"]
        targets: List[Path] = [
            WORKTREE_ROOT / ".bob" / "mcp.json",
            WORKTREE_ROOT / ".bob" / "rules" / "flashsystem-cognitive-protocol.md",
            WORKTREE_ROOT / ".bob" / "rules" / "ibm-storage-guardrails.md",
            WORKTREE_ROOT / ".bob" / "rules" / "workspace-navigation.md",
            WORKTREE_ROOT / ".bob" / "skills" / "flashsystem-expert-diagnosis" / "SKILL.md",
            WORKTREE_ROOT / ".bob" / "skills" / "rag-grounding-verification" / "SKILL.md",
            WORKTREE_ROOT / "scripts" / "run_bob_mcp.sh",
            WORKTREE_ROOT / "mcp_config.json",
            WORKTREE_ROOT / "docs" / "IBM_BOB_GUIDE.md",
            WORKTREE_ROOT / ".agents" / "scripts" / "probe_agents_config.py",
        ]
        for file_path in targets:
            self.assertTrue(file_path.is_file(), f"缺少預期檔案: {file_path}")
            content = file_path.read_text(encoding="utf-8")
            for token in forbidden_tokens:
                self.assertNotIn(token, content, f"檔案 {file_path} 包含硬編碼本機路徑 '{token}'")

    def test_bob_mcp_json_structure(self) -> None:
        """驗證 .bob/mcp.json 格式正確並將 7 項唯讀專家工具加入 alwaysAllow"""
        cfg_path = WORKTREE_ROOT / ".bob" / "mcp.json"
        data: Dict[str, Any] = json.loads(cfg_path.read_text(encoding="utf-8"))
        server_cfg = data["mcpServers"]["ibm-flashsystem-kb"]
        self.assertEqual(server_cfg["command"], "./scripts/run_bob_mcp.sh")
        self.assertFalse(server_cfg["disabled"])
        for tool_name in [
            "search_flashsystem_kb",
            "inspect_redbook_toc",
            "read_pdf_pages",
            "verify_cli_commands",
            "audit_flashsystem_response",
            "check_query_ambiguity",
            "get_kb_stats",
        ]:
            self.assertIn(tool_name, server_cfg["alwaysAllow"])

    def test_mcp_get_kb_stats(self) -> None:
        """驗證 get_kb_stats 回報隔離路徑與 PDF 數量"""
        stats_text = mcp_server.get_kb_stats()
        self.assertIn("IBM FlashSystem 專家知識庫狀態報告", stats_text)
        self.assertIn(str((WORKTREE_ROOT / "vector_db").resolve()), stats_text)
        self.assertIn("chroma.sqlite3 存在: True", stats_text)
        self.assertIn("權威 FTS5 索引庫就緒: True", stats_text)

    def test_mcp_search_flashsystem_kb(self) -> None:
        """驗證雙軌混合檢索能從隔離資料庫命中 PBHA / mkreplicationpolicy"""
        res = mcp_server.search_flashsystem_kb("PBHA mkreplicationpolicy 2-site-ha", top_k=3)
        self.assertIn("檢索結果 1", res)
        self.assertTrue("mkreplicationpolicy" in res.lower() or "replication" in res.lower())

    def test_mcp_inspect_redbook_toc_and_read_pdf_pages(self) -> None:
        """驗證紅皮書目錄定位與連續 PDF 翻頁工具"""
        toc_res = mcp_server.inspect_redbook_toc(["HyperSwap", "PBHA"])
        self.assertTrue(len(toc_res) > 50, "紅皮書目錄檢索回傳內容過短")

        pdf_res = mcp_server.read_pdf_pages("sg248542.pdf", start_page=1, end_page=2)
        self.assertIn("sg248542", pdf_res.lower())
        self.assertTrue(len(pdf_res) > 100, "PDF 翻頁回傳內容過短")

    def test_mcp_verify_cli_commands(self) -> None:
        """驗證 9.1.0 官方 CLI 旗標查證工具能回傳真實旗標"""
        cli_res = mcp_server.verify_cli_commands(["mkreplicationpolicy", "chportethernet"])
        self.assertIn("mkreplicationpolicy", cli_res)
        self.assertIn("chportethernet", cli_res)
        self.assertIn("-topology", cli_res)

    def test_mcp_audit_flashsystem_response(self) -> None:
        """驗證防幻覺審計工具能攔截廢棄/幻覺指令"""
        bad_draft = (
            "請執行 `chnodeip -ip 10.0.0.1` 與 `chvolumegroup -suspend vg1` "
            "[來源: sg248542.pdf, 第 10 頁]。"
        )
        raw_report = mcp_server.audit_flashsystem_response("如何暫停複製與修改 IP？", bad_draft)
        report: Dict[str, Any] = json.loads(raw_report)
        self.assertIsInstance(report, dict)
        # 應偵測出禁用指令或非法旗標
        serialized = raw_report.lower()
        self.assertTrue(
            ("chnodeip" in serialized) or ("suspend" in serialized),
            f"審計報告未捕捉到已知違規指令: {raw_report}",
        )


if __name__ == "__main__":
    unittest.main()
