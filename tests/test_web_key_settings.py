# -*- coding: utf-8 -*-
"""
API Key 管理端點安全權限與讀寫測試（僅限管理員 john 存取）
使用獨立暫存資料庫與 KeyManager，避免汙染正式設定檔
"""

import sys
import tempfile
import unittest
from pathlib import Path
from typing import Dict

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))

import auth
import web_app
from key_manager import KeyManager


class TestWebKeySettings(unittest.TestCase):
    """驗證 /api/settings/keys 僅允許管理員存取且能正確讀寫金鑰"""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_auth_db = auth.DB_PATH
        self._orig_key_mgr = web_app._key_mgr

        auth.DB_PATH = Path(self._tmpdir.name) / "test_key_auth.db"
        auth.init_auth_db()
        web_app._key_mgr = KeyManager(config_path=Path(self._tmpdir.name) / ".test_env", use_os_env=False)

        self.client = TestClient(web_app.app)

        # 建立最高管理員 john 並登入取得 Token
        self.client.post(
            "/api/auth/register",
            json={"username": "john", "password": "JohnAdminPassword123!"},
        )
        login_res = self.client.post(
            "/api/auth/login",
            json={"username": "john", "password": "JohnAdminPassword123!"},
        )
        self.admin_headers: Dict[str, str] = {
            "Authorization": f"Bearer {login_res.json()['token']}"
        }

    def tearDown(self) -> None:
        auth.DB_PATH = self._orig_auth_db
        web_app._key_mgr = self._orig_key_mgr
        self._tmpdir.cleanup()

    def test_unauthenticated_access_blocked(self) -> None:
        """未登入者存取 /api/settings/keys 必須回傳 401"""
        self.assertEqual(self.client.get("/api/settings/keys").status_code, 401)
        self.assertEqual(
            self.client.post(
                "/api/settings/keys",
                json={"provider": "gemini", "api_key": "AIzaSyTest12345678", "set_active": True},
            ).status_code,
            401,
        )

    def test_get_keys_status_as_admin(self) -> None:
        """管理員呼叫 GET /api/settings/keys 返回安全遮罩資料結構"""
        response = self.client.get("/api/settings/keys", headers=self.admin_headers)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("gemini_masked", data)
        self.assertIn("openai_masked", data)
        self.assertIn("active_provider", data)

    def test_save_gemini_key_as_admin(self) -> None:
        """管理員呼叫 POST /api/settings/keys 更新 Gemini 金鑰"""
        payload = {
            "provider": "gemini",
            "api_key": "AIzaSyTestFromWeb12345678",
            "set_active": True,
        }
        response = self.client.post("/api/settings/keys", json=payload, headers=self.admin_headers)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"))
        self.assertTrue(data["status"]["gemini_masked"].startswith("AIzaSy..."))
        self.assertEqual(data["status"]["active_provider"], "gemini")

    def test_save_openai_key_as_admin(self) -> None:
        """管理員呼叫 POST /api/settings/keys 更新 OpenAI 金鑰並切換 Provider"""
        payload = {
            "provider": "openai",
            "api_key": "sk-proj-webtestkey12345678",
            "set_active": True,
        }
        response = self.client.post("/api/settings/keys", json=payload, headers=self.admin_headers)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"))
        self.assertEqual(data["status"]["active_provider"], "openai")


if __name__ == "__main__":
    unittest.main()
