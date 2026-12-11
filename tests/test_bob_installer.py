"""
IBM FlashSystem 專家系統 (IBM Bob 版) 一鍵安裝與資料庫搬運引擎自動化測試
驗證範圍：
1. 新 Mac 一鍵安裝（.venv、.bob/mcp.json、scripts/run_bob_mcp.sh、.env、資料庫接收目錄）
2. 同步 .agents 規則與技能時自動清除本機絕對路徑硬編碼
3. .env 冪等保護（不覆蓋既有 API 金鑰）
4. 來源 Mac 匯出 (export-db) -> 目標 Mac 自動匯入 (install --db-source) -> 健檢 (verify) 完整閉環
5. .command 執行檔權限、語法檢查與零硬編碼驗證
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import bob_installer


class TestBobInstaller(unittest.TestCase):
    """跨機 IBM Bob 一鍵安裝程式回歸測試"""

    def setUp(self) -> None:
        """建立隔離臨時測試根目錄"""
        self.temp_root = Path(tempfile.mkdtemp(prefix="test_bob_installer_")).resolve()

    def tearDown(self) -> None:
        """清理臨時目錄"""
        shutil.rmtree(self.temp_root, ignore_errors=True)

    def _create_mock_project(self, name: str) -> Path:
        """建立輕量模擬專案骨架"""
        proj = self.temp_root / name
        proj.mkdir(parents=True, exist_ok=True)
        (proj / "mcp_server.py").write_text("# mock mcp server\n", encoding="utf-8")
        (proj / "requirements.txt").write_text("# mock requirements\n", encoding="utf-8")
        return proj

    def test_install_creates_bob_config_runner_env_and_dirs(self) -> None:
        """驗證一鍵安裝自動完成環境與 IBM Bob 配置，並在未拷貝資料庫時回報明確指引"""
        target_proj = self._create_mock_project("target_mac_project")
        # 放入含本機絕對路徑的模擬 .agents 規則以驗證自動清理
        agents_rules = target_proj / ".agents" / "rules"
        agents_rules.mkdir(parents=True, exist_ok=True)
        sample_abs = "/Users/" + "johnkuo/IBM_Flashsystem/Knowledge_DB/.venv/bin/python"
        (agents_rules / "workspace-navigation.md").write_text(
            f"# Nav\n請使用 `{sample_abs}` 執行測試。\n",
            encoding="utf-8",
        )

        report = bob_installer.run_install(target_dir=target_proj, skip_pip=True)

        # 環境應 100% 就緒，但因尚未拷貝資料庫故 db_ok=False
        self.assertTrue(report["env_ok"])
        self.assertFalse(report["db_ok"])
        self.assertFalse(report["ready_for_bob"])

        # 驗證 .bob/mcp.json 結構與相對路徑啟動器
        bob_mcp = target_proj / ".bob" / "mcp.json"
        self.assertTrue(bob_mcp.is_file())
        cfg = json.loads(bob_mcp.read_text(encoding="utf-8"))
        self.assertEqual(cfg["mcpServers"]["ibm-flashsystem-kb"]["command"], "./scripts/run_bob_mcp.sh")
        self.assertIn("search_flashsystem_kb", cfg["mcpServers"]["ibm-flashsystem-kb"]["alwaysAllow"])

        # 驗證啟動腳本具可執行權限且語法正確
        runner = target_proj / "scripts" / "run_bob_mcp.sh"
        self.assertTrue(runner.is_file())
        self.assertTrue(os.access(runner, os.X_OK))
        syntax = subprocess.run(["bash", "-n", str(runner)], check=False)
        self.assertEqual(syntax.returncode, 0)

        # 驗證同步進 .bob/rules/ 的規則已清除絕對路徑
        synced_rule = (target_proj / ".bob" / "rules" / "workspace-navigation.md").read_text(encoding="utf-8")
        self.assertNotIn("/Users/" + "johnkuo", synced_rule)
        self.assertIn(".venv/bin/python", synced_rule)

        # 驗證 .env 預設指向獨立 ./vector_db
        env_text = (target_proj / ".env").read_text(encoding="utf-8")
        self.assertIn("VECTOR_DB_PATH=./vector_db", env_text)

    def test_env_idempotency_preserves_existing_keys(self) -> None:
        """驗證重複執行安裝不會覆蓋使用者既有的 API 金鑰"""
        target_proj = self._create_mock_project("idempotent_proj")
        env_file = target_proj / ".env"
        env_file.write_text("GEMINI_API_KEY=keep-my-secret-key\n", encoding="utf-8")

        bob_installer.ensure_env_file(target_proj)
        updated = env_file.read_text(encoding="utf-8")
        self.assertIn("GEMINI_API_KEY=keep-my-secret-key", updated)
        self.assertIn("VECTOR_DB_PATH=./vector_db", updated)

    def test_export_and_import_database_end_to_end(self) -> None:
        """驗證來源機一鍵匯出資料庫包 -> 目標機一鍵安裝自動匯入 -> verify 全部通過"""
        src_proj = self._create_mock_project("source_mac")
        (src_proj / "vector_db").mkdir(parents=True, exist_ok=True)
        (src_proj / "vector_db" / "chroma.sqlite3").write_bytes(b"MOCK_CHROMA_SQLITE")
        (src_proj / "raw_data" / "pdfs").mkdir(parents=True, exist_ok=True)
        (src_proj / "raw_data" / "pdfs" / "sg248542.pdf").write_bytes(b"%PDF-1.4 mock")
        (src_proj / "raw_data" / "manual_docs").mkdir(parents=True, exist_ok=True)
        (src_proj / "raw_data" / "manual_docs" / "official_cli_commands_whitelist.json").write_text(
            '{"chportethernet": true}\n', encoding="utf-8"
        )
        (src_proj / "raw_data" / "authoritative_pdfs_fts.sqlite3").write_bytes(b"MOCK_FTS5")
        shutil.copy2(PROJECT_ROOT / "Install_FlashSystem_Bob.command", src_proj / "Install_FlashSystem_Bob.command")

        ssd_bundle = self.temp_root / "external_ssd_bundle"
        export_res = bob_installer.export_database_bundle(src_proj, ssd_bundle)
        self.assertTrue(export_res["ok"])
        self.assertTrue((ssd_bundle / "Install_FlashSystem_Bob.command").is_file())

        # 在目標 Mac 模擬專案執行一鍵安裝並指定外接 SSD 來源
        dst_proj = self._create_mock_project("destination_mac")
        install_report = bob_installer.run_install(
            target_dir=dst_proj,
            db_source=ssd_bundle,
            skip_pip=True,
        )

        self.assertTrue(install_report["env_ok"])
        self.assertTrue(install_report["db_ok"])
        self.assertTrue(install_report["ready_for_bob"])
        self.assertEqual(install_report["db_checks"]["pdfs_count"], 1)
        self.assertEqual(
            (dst_proj / "vector_db" / "chroma.sqlite3").read_bytes(),
            b"MOCK_CHROMA_SQLITE",
        )
        self.assertEqual(
            (dst_proj / "raw_data" / "authoritative_pdfs_fts.sqlite3").read_bytes(),
            b"MOCK_FTS5",
        )

    def test_command_scripts_executable_and_zero_hardcoded_paths(self) -> None:
        """驗證雙擊執行檔與核心安裝引擎均具執行權限、語法正確且無硬編碼本機路徑"""
        forbidden = "/Users/" + "johnkuo"
        for script_name in (
            "Install_FlashSystem_Bob.command",
            "Export_DB_For_New_Mac.command",
            "scripts/bob_installer.py",
        ):
            path = PROJECT_ROOT / script_name
            self.assertTrue(path.is_file(), msg=f"缺少檔案：{path}")
            self.assertTrue(os.access(path, os.X_OK), msg=f"未設定可執行權限：{path}")
            content = path.read_text(encoding="utf-8")
            self.assertNotIn(forbidden, content, msg=f"檔案含有本機硬編碼路徑：{path}")
            if path.suffix == ".command":
                proc = subprocess.run(["bash", "-n", str(path)], check=False)
                self.assertEqual(proc.returncode, 0, msg=f"Shell 語法錯誤：{path}")


if __name__ == "__main__":
    unittest.main()
