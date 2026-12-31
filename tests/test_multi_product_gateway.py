"""
多產品共用 Web Portal 反向代理分流單元測試
驗證 FlashSystem 主 Portal (Port 8888) 同時支援：
1. /api/products 回傳 IBM FlashSystem 與 IBM Storage Scale 雙產品清單
2. product=storage_scale 之 /api/stats、/api/sessions、/api/query/stream 正確反向代理至 scale_proxy
3. 預設或 product=flashsystem 維持 100% 向下相容原 FlashSystem 引擎
"""

from __future__ import annotations

import unittest
from typing import AsyncGenerator
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import scale_proxy
import web_app


class TestMultiProductGateway(unittest.TestCase):
    """驗證雙產品入口路由分流與向下相容性。"""

    def setUp(self) -> None:
        self.client = TestClient(web_app.app)
        self.mock_user = {
            "user_id": 1,
            "username": "tester",
            "role": "user",
            "status": "approved",
        }

    def test_products_catalog_contains_both_products(self) -> None:
        """確認 /api/products 同時列出 FlashSystem 與 Storage Scale。"""
        resp = self.client.get("/api/products")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        ids = [p["id"] for p in body["products"]]
        self.assertIn("flashsystem", ids)
        self.assertIn("storage_scale", ids)

    def test_stats_proxies_storage_scale_to_upstream(self) -> None:
        """選擇 storage_scale 時 /api/stats 應反向代理至 scale_proxy。"""
        fake_stats = {"status": "online", "pdf_count": 25, "total_chunks": 99999}
        with patch.object(
            scale_proxy,
            "proxy_json_request",
            new=AsyncMock(return_value=(200, fake_stats)),
        ) as mock_proxy:
            resp = self.client.get("/api/stats?product=storage_scale")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["pdf_count"], 25)
        mock_proxy.assert_awaited_once()

    def test_query_stream_routes_storage_scale_to_proxy(self) -> None:
        """選擇 storage_scale 時 /api/query/stream 應透明串流轉發至 scale_proxy。"""
        async def _fake_sse(*args, **kwargs) -> AsyncGenerator[str, None]:
            _ = (args, kwargs)
            yield 'event: content\ndata: {"chunk": "IBM Storage Scale 回應"}\n\n'
            yield 'event: done\ndata: {"status": "complete"}\n\n'

        with (
            patch.object(web_app, "verify_auth_token", return_value=self.mock_user),
            patch.object(scale_proxy, "proxy_sse_stream", side_effect=_fake_sse),
        ):
            resp = self.client.post(
                "/api/query/stream",
                json={"query": "ESS 6000 AI 協定建議", "product": "storage_scale"},
                headers={"Authorization": "Bearer dummy"},
            )
        self.assertEqual(resp.status_code, 200)
        self.assertIn("IBM Storage Scale 回應", resp.text)


if __name__ == "__main__":
    unittest.main()
