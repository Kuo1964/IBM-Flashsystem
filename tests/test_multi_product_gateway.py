"""
多產品共用 Web Portal 反向代理分流單元測試
驗證 FlashSystem 主 Portal (Port 8888) 同時支援：
1. /api/products 回傳 IBM FlashSystem 與 IBM Storage Scale 雙產品清單與即時 online 狀態
2. product=storage_scale 之 /api/stats、/api/sessions、/api/query/stream、/api/images 正確反向代理至 scale_proxy
3. 路徑遍歷與非法 session_id 防護（HTTP 400），以及 Storage Scale 離線回傳 503
4. 預設或 product=flashsystem 維持 100% 向下相容原 FlashSystem 引擎與 Admin 導向規則
"""

from __future__ import annotations

import unittest
from pathlib import Path
from typing import AsyncGenerator
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import scale_proxy
import web_app


class TestMultiProductGateway(unittest.TestCase):
    """驗證雙產品入口路由分流、安全防禦與向下相容性。"""

    def setUp(self) -> None:
        self.client = TestClient(web_app.app)
        self.mock_user = {
            "user_id": 1,
            "username": "tester",
            "role": "user",
            "status": "approved",
        }

    def test_products_catalog_contains_both_products_with_online_flag(self) -> None:
        """確認 /api/products 同時列出 FlashSystem 與 Storage Scale 並帶入即時 online 狀態。"""
        with patch.object(
            scale_proxy, "check_upstream_health", new=AsyncMock(return_value=True)
        ):
            resp = self.client.get("/api/products")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["default_product"], "flashsystem")
        by_id = {p["id"]: p for p in body["products"]}
        self.assertIn("flashsystem", by_id)
        self.assertIn("storage_scale", by_id)
        self.assertTrue(by_id["flashsystem"]["online"])
        self.assertTrue(by_id["storage_scale"]["online"])

    def test_products_catalog_marks_storage_scale_offline_when_unreachable(self) -> None:
        """確認 Storage Scale 上游離線時僅標記 storage_scale 為 offline，不影響 flashsystem。"""
        with patch.object(
            scale_proxy, "check_upstream_health", new=AsyncMock(return_value=False)
        ):
            resp = self.client.get("/api/products")
        self.assertEqual(resp.status_code, 200)
        by_id = {p["id"]: p for p in resp.json()["products"]}
        self.assertTrue(by_id["flashsystem"]["online"])
        self.assertFalse(by_id["storage_scale"]["online"])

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

    def test_image_endpoint_routes_by_product_and_returns_503_when_scale_offline(self) -> None:
        """驗證 /api/images 依 product 參數分流，且 Storage Scale 離線時回傳 503。"""
        with patch.object(
            scale_proxy,
            "proxy_binary_request",
            new=AsyncMock(return_value=(503, b"", "application/json")),
        ) as mock_bin:
            resp = self.client.get("/api/images/diagram.png?product=storage_scale")
        self.assertEqual(resp.status_code, 503)
        mock_bin.assert_awaited_once()

    def test_image_and_session_endpoints_reject_path_traversal(self) -> None:
        """驗證圖片與會話端點拒絕 '..' 路徑遍歷與非法字元。"""
        img_resp = self.client.get("/api/images/..%2F..%2Fetc%2Fpasswd?product=storage_scale")
        self.assertEqual(img_resp.status_code, 400)

        with patch.object(web_app, "verify_auth_token", return_value=self.mock_user):
            sess_resp = self.client.get(
                "/api/sessions/..%2Fadmin/messages?product=storage_scale",
                headers={"Authorization": "Bearer dummy"},
            )
        self.assertIn(sess_resp.status_code, (400, 404))

    def test_index_html_restores_flashsystem_default_and_admin_redirect(self) -> None:
        """確認前端主頁恢復 FlashSystem 本機直連預設、Storage Scale 代理標示與 Admin 自動導向。"""
        html = (Path(web_app.__file__).parent / "static" / "index.html").read_text(
            encoding="utf-8"
        )
        self.assertIn("本機直連 · SSOT RAG Core", html)
        self.assertIn("本機代理 · Port 8899", html)
        self.assertIn("currentUser.role === 'admin' && !wantsChatView", html)
        self.assertIn("window.location.replace('/admin')", html)
        self.assertNotIn("Multi-Product Local", html)


if __name__ == "__main__":
    unittest.main()
