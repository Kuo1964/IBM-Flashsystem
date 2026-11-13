import os
import shutil
import tempfile
import unittest
from pathlib import Path

from key_manager import KeyManager

class TestKeyManager(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.env_file = Path(self.test_dir) / ".env"
        # 備份並清理環境變數
        self.orig_gemini = os.environ.get("GEMINI_API_KEY")
        self.orig_openai = os.environ.get("OPENAI_API_KEY")
        self.orig_provider = os.environ.get("LLM_PROVIDER")
        os.environ.pop("GEMINI_API_KEY", None)
        os.environ.pop("OPENAI_API_KEY", None)
        os.environ.pop("LLM_PROVIDER", None)

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)
        # 還原環境變數
        if self.orig_gemini:
            os.environ["GEMINI_API_KEY"] = self.orig_gemini
        else:
            os.environ.pop("GEMINI_API_KEY", None)
        if self.orig_openai:
            os.environ["OPENAI_API_KEY"] = self.orig_openai
        else:
            os.environ.pop("OPENAI_API_KEY", None)
        if self.orig_provider:
            os.environ["LLM_PROVIDER"] = self.orig_provider
        else:
            os.environ.pop("LLM_PROVIDER", None)

    def test_key_masking(self):
        km = KeyManager(config_path=self.env_file, use_os_env=False)
        self.assertEqual(km.mask_key(""), "")
        self.assertEqual(km.mask_key("12345"), "*****")
        self.assertEqual(km.mask_key("AIzaSyAbcdEfgh123456789"), "AIzaSy...6789")
        self.assertEqual(km.mask_key("sk-proj-1234567890abcdef1234"), "sk-proj-...1234")

    def test_save_and_load_keys(self):
        km = KeyManager(config_path=self.env_file, use_os_env=False)
        
        # 預設狀態無金鑰
        keys = km.get_keys()
        self.assertEqual(keys["gemini_api_key"], "")
        self.assertEqual(keys["openai_api_key"], "")
        self.assertEqual(keys["active_provider"], "gemini")
        
        # 儲存 Gemini 金鑰
        km.save_key("gemini", "AIzaSyTestKey12345678")
        self.assertEqual(km.get_keys()["gemini_api_key"], "AIzaSyTestKey12345678")
        self.assertEqual(km.get_active_provider(), "gemini")
        
        # 儲存 OpenAI 金鑰並切換 Provider
        km.save_key("openai", "sk-proj-testkey12345678")
        km.set_active_provider("openai")
        
        # 重新讀取驗證持久化
        km2 = KeyManager(config_path=self.env_file, use_os_env=False)
        self.assertEqual(km2.get_keys()["gemini_api_key"], "AIzaSyTestKey12345678")
        self.assertEqual(km2.get_keys()["openai_api_key"], "sk-proj-testkey12345678")
        self.assertEqual(km2.get_active_provider(), "openai")

    def test_masked_status(self):
        km = KeyManager(config_path=self.env_file, use_os_env=False)
        km.save_key("gemini", "AIzaSyTestKey12345678")
        status = km.get_masked_status()
        self.assertTrue(status["gemini_masked"].startswith("AIzaSy..."))
        self.assertEqual(status["openai_masked"], "")
        self.assertEqual(status["active_provider"], "gemini")

if __name__ == "__main__":
    unittest.main()
