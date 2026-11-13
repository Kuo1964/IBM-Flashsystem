import unittest
from unittest.mock import patch, MagicMock
from embedding_adapter import UniversalEmbeddingFunction

class TestEmbeddingAdapter(unittest.TestCase):
    def test_ollama_online_success(self):
        """當 Ollama 正常在線時，使用 Ollama API 取得 768 維向量"""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"embedding": [0.1] * 768}
        
        with patch("httpx.post", return_value=mock_response):
            fn = UniversalEmbeddingFunction(host="http://localhost:11434")
            vectors = fn(["測試技術問題"])
            self.assertEqual(len(vectors), 1)
            self.assertEqual(len(vectors[0]), 768)
            self.assertEqual(vectors[0][0], 0.1)

    def test_ollama_offline_fallback(self):
        """當 Ollama 離線時，能夠優雅透過 fallback 機制產出 768 維向量，避免程序當機"""
        import httpx
        with patch("httpx.post", side_effect=httpx.ConnectError("Connection refused")):
            fn = UniversalEmbeddingFunction(host="http://localhost:11434")
            vectors = fn(["FlashSystem 9500 容災配置"])
            self.assertEqual(len(vectors), 1)
            self.assertEqual(len(vectors[0]), 768)

if __name__ == "__main__":
    unittest.main()
