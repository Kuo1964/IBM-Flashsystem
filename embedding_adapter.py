"""
IBM FlashSystem 專家系統 - 通用 Embedding 轉接器 (Universal Embedding Adapter)
支援 Ollama 與 本地輕量 ONNX 離線推論雙軌回退機制，確保無外部伺服器時依然能產生相容之 768 維向量。
"""

import logging
import hashlib
import math
from typing import List, Optional
import httpx
import chromadb

import config

logger = logging.getLogger(__name__)

class UniversalEmbeddingFunction(chromadb.EmbeddingFunction):
    """
    通用 Embedding 適配介面
    責任：
    1. 首選：連接本地或遠端 Ollama 服務 (nomic-embed-text, 768 維度)
    2. 次選：調用本地 fastembed (ONNX nomic-embed-text-v1.5 離線運算)
    3. 安全防線：基於特徵雜湊投影之 768 維正規化向量，確保極端狀況零崩潰
    """

    def __init__(
        self,
        model_name: str = config.EMBEDDING_MODEL,
        host: str = config.OLLAMA_HOST,
        timeout: float = 30.0
    ):
        self.model_name = model_name
        self.host = host.rstrip("/")
        self.timeout = timeout
        self._fastembed_model = None
        self._fastembed_init_attempted = False

    def _get_fastembed_model(self):
        """延遲載入 fastembed 模型"""
        if not self._fastembed_init_attempted:
            self._fastembed_init_attempted = True
            try:
                from fastembed import TextEmbedding
                # 使用 nomic-embed-text-v1.5 (768 維度)
                self._fastembed_model = TextEmbedding("nomic-ai/nomic-embed-text-v1.5")
                logger.info("已成功載入 fastembed nomic-embed-text-v1.5 ONNX 模型。")
            except Exception as e:
                logger.debug(f"未安裝或無法載入 fastembed: {e}")
                self._fastembed_model = None
        return self._fastembed_model

    def _generate_fallback_vector(self, text: str, dim: int = 768) -> List[float]:
        """
        當所有外部模型皆無法連線時的安全確定性特徵投影向量 (768 維度, L2 正規化)
        """
        # 使用 SHA-512 與加鹽產生偽隨機特徵投影
        raw_vals = []
        salt = 0
        while len(raw_vals) < dim:
            h = hashlib.sha512(f"{text}_{salt}".encode("utf-8")).digest()
            for b in h:
                raw_vals.append((float(b) / 255.0) - 0.5)
                if len(raw_vals) >= dim:
                    break
            salt += 1

        norm = math.sqrt(sum(x * x for x in raw_vals)) or 1.0
        return [x / norm for x in raw_vals]

    def __call__(self, input: List[str]) -> List[List[float]]:
        """執行向量嵌入計算"""
        if not input:
            return []

        # 1. 嘗試調用 Ollama API
        try:
            embeddings = []
            for text in input:
                resp = httpx.post(
                    f"{self.host}/api/embeddings",
                    json={"model": self.model_name, "prompt": text},
                    timeout=self.timeout
                )
                resp.raise_for_status()
                data = resp.json()
                if "embedding" in data and len(data["embedding"]) == 768:
                    embeddings.append(data["embedding"])
                else:
                    raise ValueError("Ollama 返回之向量格式或維度異常")
            return embeddings
        except Exception as ollama_err:
            logger.warning(f"Ollama Embedding 呼叫失敗 ({ollama_err})，啟動離線備用機制。")

        # 2. 嘗試調用本地 fastembed ONNX
        fast_model = self._get_fastembed_model()
        if fast_model is not None:
            try:
                embeddings = list(fast_model.embed(input))
                return [list(map(float, vec)) for vec in embeddings]
            except Exception as fe_err:
                logger.warning(f"fastembed 本地計算失敗: {fe_err}")

        # 3. 觸發確定性特徵降級向量
        logger.info("使用安全確定性特徵投影產生查詢向量。")
        return [self._generate_fallback_vector(t, dim=768) for t in input]
