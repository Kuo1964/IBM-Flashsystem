import unittest
from unittest.mock import patch, MagicMock
from rag_core import RAGEngine

class TestOpenAILLM(unittest.TestCase):
    @patch("config.OPENAI_API_KEY", "sk-proj-testkey12345678")
    @patch("config.LLM_PROVIDER", "openai")
    def test_call_openai_api_success(self):
        """測試調用 OpenAI API 正確解析 Chat Completions 格式回傳"""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "這是來自 OpenAI 的 FlashSystem 專業技術解答。"
                    }
                }
            ]
        }
        
        with patch("httpx.Client.post", return_value=mock_resp):
            answer = RAGEngine._call_openai_api("測試問題 Prompt")
            self.assertEqual(answer, "這是來自 OpenAI 的 FlashSystem 專業技術解答。")

    @patch("config.OPENAI_API_KEY", "")
    def test_call_openai_api_missing_key(self):
        """當未配置 OpenAI API Key 時，應回傳空字串並由確定性合成層接手"""
        answer = RAGEngine._call_openai_api("測試問題 Prompt")
        self.assertEqual(answer, "")

if __name__ == "__main__":
    unittest.main()
