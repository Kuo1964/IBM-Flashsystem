"""
IBM Storage Scale 反向代理客戶端 (Scale Proxy Client)
當共用 Web Portal (Port 8888) 收到 product=storage_scale 請求時，
透明將 JSON、SSE 串流與圖表請求轉發至本機 IBM Storage Scale 後端服務 (預設 127.0.0.1:8899)。
"""

from __future__ import annotations

import json
import os
from typing import Any, AsyncGenerator, Dict, Optional, Tuple

import httpx

SCALE_UPSTREAM_URL: str = os.getenv(
    "SCALE_UPSTREAM_URL", "http://127.0.0.1:8899"
).rstrip("/")


def _build_headers(authorization: Optional[str] = None) -> Dict[str, str]:
    """組裝轉發至 Storage Scale 後端的認證標頭。"""
    headers: Dict[str, str] = {"Accept": "application/json"}
    if authorization:
        headers["Authorization"] = authorization
    return headers


async def proxy_json_request(
    method: str,
    path: str,
    authorization: Optional[str] = None,
    params: Optional[Dict[str, Any]] = None,
    json_body: Optional[Dict[str, Any]] = None,
    timeout: float = 180.0,
) -> Tuple[int, Any]:
    """轉發 JSON API 請求至 IBM Storage Scale 後端並回傳 (status_code, payload)。"""
    url = f"{SCALE_UPSTREAM_URL}{path}"
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.request(
                method=method.upper(),
                url=url,
                headers=_build_headers(authorization),
                params=params,
                json=json_body,
            )
    except httpx.RequestError as exc:
        return 503, {
            "status": "error",
            "detail": f"IBM Storage Scale 後端服務 ({SCALE_UPSTREAM_URL}) 暫時無法連線：{exc}",
        }

    try:
        data = resp.json()
    except Exception:
        data = {"detail": resp.text}
    return resp.status_code, data


async def proxy_sse_stream(
    path: str,
    authorization: Optional[str] = None,
    json_body: Optional[Dict[str, Any]] = None,
    timeout: float = 300.0,
) -> AsyncGenerator[str, None]:
    """透明代理 IBM Storage Scale SSE 串流事件 (thinking / citations / content / done)。"""
    url = f"{SCALE_UPSTREAM_URL}{path}"
    headers = _build_headers(authorization)
    headers["Accept"] = "text/event-stream"

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream(
                "POST", url, headers=headers, json=json_body
            ) as resp:
                if resp.status_code >= 400:
                    body = await resp.aread()
                    err_text = body.decode("utf-8", errors="ignore")[:300]
                    yield (
                        "event: content\n"
                        f"data: {json.dumps({'chunk': f'❌ IBM Storage Scale 後端回傳錯誤 (HTTP {resp.status_code}): {err_text}'}, ensure_ascii=False)}\n\n"
                    )
                    yield (
                        "event: done\n"
                        f"data: {json.dumps({'status': 'error', 'error': err_text}, ensure_ascii=False)}\n\n"
                    )
                    return

                async for chunk in resp.aiter_text():
                    if chunk:
                        yield chunk
    except httpx.RequestError as exc:
        err_msg = f"❌ 無法連線至 IBM Storage Scale 後端服務 ({SCALE_UPSTREAM_URL})：{exc}"
        yield (
            "event: content\n"
            f"data: {json.dumps({'chunk': err_msg}, ensure_ascii=False)}\n\n"
        )
        yield (
            "event: done\n"
            f"data: {json.dumps({'status': 'error', 'error': str(exc)}, ensure_ascii=False)}\n\n"
        )


async def proxy_binary_request(
    path: str,
    authorization: Optional[str] = None,
    timeout: float = 30.0,
) -> Tuple[int, bytes, str]:
    """轉發二進位資源請求（例如技術手冊擷取圖表）至 Storage Scale 後端。"""
    url = f"{SCALE_UPSTREAM_URL}{path}"
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(url, headers=_build_headers(authorization))
            media_type = resp.headers.get("content-type", "application/octet-stream")
            return resp.status_code, resp.content, media_type
    except httpx.RequestError:
        return 404, b"", "application/octet-stream"
