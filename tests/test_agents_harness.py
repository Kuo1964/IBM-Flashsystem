"""針對 .agents Harness² 8 大元件配置與探針腳本的單元測試模組。

本測試模組同時相容 Python 標準庫 `unittest` 與 `pytest`，確保在無額外第三方測試依賴的環境下亦能穩定執行。
"""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path
from types import ModuleType
from typing import Any


PROJECT_ROOT: Path = Path("/Users/johnkuo/IBM_Flashsystem/Knowledge_DB")
PROBE_SCRIPT_PATH: Path = PROJECT_ROOT / ".agents" / "scripts" / "probe_agents_config.py"


def _load_probe_module() -> ModuleType:
    """動態載入 .agents/scripts/probe_agents_config.py 模組以供測試。"""
    spec = importlib.util.spec_from_file_location("probe_agents_config", PROBE_SCRIPT_PATH)
    assert spec is not None and spec.loader is not None, "無法載入 probe_agents_config.py"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestAgentsHarness(unittest.TestCase):
    """驗證 IBM FlashSystem Knowledge_DB 專案之 .agents 雙層遞迴配置與探針邏輯。"""

    def test_all_eight_harness_components_exist(self) -> None:
        """驗證專案內 .agents 8 大外圍元件對應檔案皆已建立且存在。"""
        probe_mod: ModuleType = _load_probe_module()
        status: dict[str, bool] = probe_mod.probe_component_files(PROJECT_ROOT)
        missing: list[str] = [k for k, v in status.items() if not v]
        self.assertFalse(missing, f"缺少必要的 Harness 元件檔案：{missing}")

    def test_candidate_a_invariant_edits_coverage(self) -> None:
        """驗證候選配置 A（通用不變性修改：大型日誌隔離與工作區導航）覆蓋率達 100%。"""
        probe_mod: ModuleType = _load_probe_module()
        result: dict[str, Any] = probe_mod.probe_invariant_edits(PROJECT_ROOT)
        self.assertTrue(result["passed"], f"通用不變性修改未通過：{result}")
        self.assertEqual(result["coverage"], 1.0)

    def test_candidate_b_domain_specific_edits_coverage(self) -> None:
        """驗證候選配置 B（領域特定修改：IBM CLI 禁用清單與 NVMe 硬體規則）覆蓋率達 100%。"""
        probe_mod: ModuleType = _load_probe_module()
        result: dict[str, Any] = probe_mod.probe_domain_specific_edits(PROJECT_ROOT)
        self.assertTrue(result["passed"], f"領域特定修改未通過：{result}")
        self.assertEqual(result["cli_blocklist_coverage"], 1.0)
        self.assertTrue(result["has_nvme_sas_rule"])
        self.assertTrue(result["has_citation_rule"])

    def test_compose_and_evaluate_overall_pass(self) -> None:
        """驗證 Propose-Probe-Compose 最終組合評估結果為 COMPOSED_CANDIDATE_A_AND_B。"""
        probe_mod: ModuleType = _load_probe_module()
        report: dict[str, Any] = probe_mod.compose_and_evaluate(PROJECT_ROOT)
        self.assertTrue(report["overall_passed"])
        self.assertEqual(report["adopted_harness_decision"], "COMPOSED_CANDIDATE_A_AND_B")


if __name__ == "__main__":
    unittest.main(verbosity=2)
