"""
IBM FlashSystem Web Portal 與 Cloudflare Named Tunnel 常駐服務腳本單元測試
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR / "scripts"))

import start_portal_daemon  # noqa: E402


class TestPortalServiceScripts(unittest.TestCase):
    """驗證 .env 解析、cloudflared 指令組裝與 Shell 常駐腳本安全性"""

    def test_load_env_file_parses_values_and_ignores_comments(self) -> None:
        """應正確解析 .env 鍵值、去除引號並略過註解與空行"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            env_path = Path(tmp_dir) / ".env"
            env_path.write_text(
                '# 註解列\n'
                'CLOUDFLARE_TUNNEL_TOKEN="tok_abc123"\n'
                "CLOUDFLARE_PUBLIC_URL='https://kb.gripe'\n"
                'EMPTY_LINE_BELOW=ok\n\n',
                encoding="utf-8",
            )
            parsed = start_portal_daemon.load_env_file(env_path)
            self.assertEqual(parsed["CLOUDFLARE_TUNNEL_TOKEN"], "tok_abc123")
            self.assertEqual(parsed["CLOUDFLARE_PUBLIC_URL"], "https://kb.gripe")
            self.assertEqual(parsed["EMPTY_LINE_BELOW"], "ok")

    def test_build_cloudflared_command_named_tunnel(self) -> None:
        """提供 Token 時應組裝 Named Tunnel 指令並啟用 http2 與 no-autoupdate"""
        cmd = start_portal_daemon.build_cloudflared_command(
            cf_token="eyJtesttoken",
            cloudflared_bin="/opt/homebrew/bin/cloudflared",
        )
        self.assertEqual(
            cmd,
            [
                "/opt/homebrew/bin/cloudflared",
                "tunnel",
                "--no-autoupdate",
                "--protocol",
                "auto",
                "run",
                "--token",
                "eyJtesttoken",
            ],
        )

    def test_build_cloudflared_command_quick_tunnel_uses_ipv4_loopback(self) -> None:
        """未提供 Token 時應退回 Quick Tunnel 並預設綁定 IPv4 127.0.0.1:8888"""
        cmd = start_portal_daemon.build_cloudflared_command(cf_token="")
        self.assertEqual(
            cmd,
            [
                "cloudflared",
                "tunnel",
                "--protocol",
                "http2",
                "--url",
                "http://127.0.0.1:8888",
            ],
        )

    def test_shell_scripts_syntax_valid(self) -> None:
        """三支常駐管理 Shell 腳本皆須通過 bash -n 語法檢查"""
        scripts = [
            BASE_DIR / "scripts" / "run_webapp_service.sh",
            BASE_DIR / "scripts" / "run_cloudflared_service.sh",
            BASE_DIR / "scripts" / "manage_launchagents.sh",
        ]
        for script in scripts:
            self.assertTrue(script.exists(), f"腳本不存在: {script}")
            result = subprocess.run(
                ["bash", "-n", str(script)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(
                result.returncode,
                0,
                f"Shell 語法錯誤 ({script.name}): {result.stderr}",
            )

    def test_run_cloudflared_service_fails_safely_without_token(self) -> None:
        """缺少 CLOUDFLARE_TUNNEL_TOKEN 時應安全報錯退出，避免誤開 Quick Tunnel"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            empty_env = Path(tmp_dir) / ".env"
            empty_env.write_text("# 空設定\n", encoding="utf-8")
            env = os.environ.copy()
            env.pop("CLOUDFLARE_TUNNEL_TOKEN", None)
            env["ENV_FILE"] = str(empty_env)

            result = subprocess.run(
                ["bash", str(BASE_DIR / "scripts" / "run_cloudflared_service.sh")],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("CLOUDFLARE_TUNNEL_TOKEN", result.stderr)


if __name__ == "__main__":
    unittest.main()
