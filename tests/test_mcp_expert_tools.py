"""MCP 原廠查證工具回歸測試。

驗證 mcp_server.py 新增之 5 個工具，以及既有 4 個工具的簽章維持不變。
僅依賴版本庫內追蹤之資料；需要官方 PDF 手冊的案例在 raw_data/pdfs 為空時自動略過。
"""

from __future__ import annotations

import inspect
import json
import sys
import unittest
from pathlib import Path

PROJECT_ROOT: Path = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import config
import mcp_server

HAS_OFFICIAL_PDFS: bool = config.RAW_PDF_DIR.is_dir() and any(config.RAW_PDF_DIR.glob("*.pdf"))

NEW_TOOLS: tuple[str, ...] = (
    "inspect_redbook_toc",
    "read_pdf_pages",
    "verify_cli_commands",
    "audit_flashsystem_response",
    "check_query_ambiguity",
)
EXISTING_TOOLS: tuple[str, ...] = (
    "ask_flashsystem_expert",
    "search_flashsystem_kb",
    "trigger_kb_ingestion",
    "get_kb_stats",
)


class TestMcpExpertTools(unittest.TestCase):
    def test_all_tools_are_exposed(self) -> None:
        for name in NEW_TOOLS + EXISTING_TOOLS:
            self.assertTrue(callable(getattr(mcp_server, name, None)), f"缺少工具 {name}")

    def test_existing_tool_signatures_unchanged(self) -> None:
        search_params = inspect.signature(mcp_server.search_flashsystem_kb).parameters
        self.assertEqual(search_params["top_k"].default, 5)
        ask_params = inspect.signature(mcp_server.ask_flashsystem_expert).parameters
        self.assertEqual(ask_params["top_k"].default, 25)

    def test_get_kb_stats_reports_status(self) -> None:
        text = mcp_server.get_kb_stats()
        self.assertIn("IBM FlashSystem 專家知識庫狀態報告", text)
        self.assertIn(str(config.VECTOR_DB_DIR), text)

    def test_audit_blocks_deprecated_command(self) -> None:
        draft = "請執行 `chnodeip -ip 10.0.0.1` [來源: sg248542.pdf, 第 10 頁]。"
        report = json.loads(mcp_server.audit_flashsystem_response("如何修改 IP？", draft))
        self.assertIn("chnodeip", json.dumps(report, ensure_ascii=False))

    def test_ambiguity_check_returns_json(self) -> None:
        result = json.loads(mcp_server.check_query_ambiguity("FlashSystem 7300 如何擴充 SAS 機箱？"))
        self.assertIn("has_clash", result)

    @unittest.skipUnless(HAS_OFFICIAL_PDFS, "raw_data/pdfs 無官方 PDF 手冊")
    def test_verify_cli_commands_returns_flags(self) -> None:
        text = mcp_server.verify_cli_commands(["mkreplicationpolicy"])
        self.assertIn("mkreplicationpolicy", text)
        self.assertIn("-topology", text)

    @unittest.skipUnless(HAS_OFFICIAL_PDFS, "raw_data/pdfs 無官方 PDF 手冊")
    def test_redbook_toc_and_page_reader(self) -> None:
        self.assertGreater(len(mcp_server.inspect_redbook_toc(["HyperSwap"])), 50)
        pages = mcp_server.read_pdf_pages("sg248542.pdf", start_page=1, end_page=2)
        self.assertIn("sg248542", pages.lower())


if __name__ == "__main__":
    unittest.main()
