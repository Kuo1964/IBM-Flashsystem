import os
import shutil
import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient

from web_app import app
from key_manager import KeyManager

class TestWebKeySettings(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_get_keys_status(self):
        """測試 GET /api/settings/keys 返回安全遮罩資料結構"""
        response = self.client.get("/api/settings/keys")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("gemini_masked", data)
        self.assertIn("openai_masked", data)
        self.assertIn("active_provider", data)

    def test_save_gemini_key(self):
        """測試 POST /api/settings/keys 更新 Gemini 金鑰"""
        payload = {
            "provider": "gemini",
            "api_key": "AIzaSyTestFromWeb12345678",
            "set_active": True
        }
        response = self.client.post("/api/settings/keys", json=payload)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"))
        self.assertTrue(data["status"]["gemini_masked"].startswith("AIzaSy..."))
        self.assertEqual(data["status"]["active_provider"], "gemini")

    def test_save_openai_key(self):
        """測試 POST /api/settings/keys 更新 OpenAI 金鑰並切換 Provider"""
        payload = {
            "provider": "openai",
            "api_key": "sk-proj-webtestkey12345678",
            "set_active": True
        }
        response = self.client.post("/api/settings/keys", json=payload)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"))
        self.assertEqual(data["status"]["active_provider"], "openai")

if __name__ == "__main__":
    unittest.main()
