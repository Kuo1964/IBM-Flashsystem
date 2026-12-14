"""
跨裝置自動偵測介面、PWA 資源與管理者/一般使用者介面分離自動化測試
"""

import json
from fastapi.testclient import TestClient

import web_app


client = TestClient(web_app.app)


def test_user_portal_responsive_and_separated() -> None:
    """驗證一般使用者前台 (/) 具備自動裝置偵測、手機抽屜、PWA 與純淨無管理介面特性"""
    res = client.get("/")
    assert res.status_code == 200
    html = res.text

    # 1. PWA 與行動端視口設定
    assert 'viewport-fit=cover' in html
    assert 'rel="manifest" href="/manifest.webmanifest"' in html
    assert 'apple-mobile-web-app-capable' in html
    assert '100dvh' in html
    assert 'env(safe-area-inset-bottom)' in html

    # 2. 自動裝置偵測與手機抽屜元件
    assert 'function detectDeviceMode()' in html
    assert 'id="drawerBackdrop"' in html
    assert 'id="mobileMenuBtn"' in html
    assert 'id="mobileNewChatBtn"' in html
    assert 'if (isMobileMode()) return;' in html

    # 3. 單一入口依角色自動分流，且移除公開註冊與管理員 Modal
    assert "window.location.replace('/admin')" in html
    assert 'id="registerForm"' not in html
    assert 'id="adminModal"' not in html
    assert 'id="keyModal"' not in html


def test_admin_console_route_and_responsive_guard() -> None:
    """驗證獨立管理者控制台 (/admin) 具備自動偵測與非管理員導回機制"""
    res = client.get("/admin")
    assert res.status_code == 200
    html = res.text

    assert 'ADMIN CONSOLE' in html
    assert 'function detectDeviceMode()' in html
    assert 'function verifyAdminSession()' in html
    assert "window.location.replace('/')" in html
    assert 'href="/?view=chat"' in html
    assert 'adminCreateUser' in html


def test_pwa_manifest_endpoint() -> None:
    """驗證 PWA Manifest 端點回應格式與內容正確"""
    res = client.get("/manifest.webmanifest")
    assert res.status_code == 200
    data = json.loads(res.text)
    assert data["display"] == "standalone"
    assert data["start_url"] == "/"
    assert any(icon.get("src") == "/app-icon.svg" for icon in data.get("icons", []))


def test_pwa_icon_endpoint() -> None:
    """驗證 PWA 向量圖示端點回應正確"""
    res = client.get("/app-icon.svg")
    assert res.status_code == 200
    assert "image/svg+xml" in res.headers.get("content-type", "")
    assert "<svg" in res.text
