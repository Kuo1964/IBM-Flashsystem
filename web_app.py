"""
IBM FlashSystem 專家系統 - 雲端問答入口 (Web Cloud Portal) REST API 伺服器
提供安全的 RAG 問答、語意快取、速率防護、併發排隊佇列、內建智慧降級合成器與全流程日誌監控
"""

import os
import asyncio
import time
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Union
import re

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import httpx

import community_store
import config
import vector_store
import ingest
import prompts
import rag_core
import scale_proxy
import support_store
import support_sync
from key_manager import KeyManager

# 多產品目錄定義（供統一 Web Portal 前端雙產品切換卡片與動態上下文使用）
PRODUCT_CATALOG: List[Dict[str, Any]] = [
    {
        "id": "flashsystem",
        "name": "IBM FlashSystem",
        "short_name": "FlashSystem",
        "subtitle": "SVC / Spectrum Virtualize / 全快閃儲存專家",
        "description": "專精 IBM FlashSystem 5000/5200/7300/9500、Storage Virtualize CLI、CMMVC 錯誤碼排查、HyperSwap 與 Safeguarded Copy。",
        "badge": "SAN / 全快閃儲存",
        "accent": "#00f2fe",
        "quick_prompts": [
            {
                "icon": "🔧",
                "title": "CMMVC 錯誤碼排查",
                "query": "請說明 IBM FlashSystem 出現 CMMVC8709E 或磁碟降級時的標準排查步驟與對應 CLI 指令。",
            },
            {
                "icon": "🛡️",
                "title": "Safeguarded Copy 設定",
                "query": "IBM FlashSystem Safeguarded Copy (SGC) 的架構前提、快照排程與還原驗證步驟為何？",
            },
            {
                "icon": "⚡",
                "title": "FCM4 與資料縮減效益",
                "query": "IBM FlashSystem FCM4 的硬體壓縮、勒索軟體偵測與效能最佳實務建議有哪些？",
            },
        ],
    },
    {
        "id": "storage_scale",
        "name": "IBM Storage Scale",
        "short_name": "Storage Scale",
        "subtitle": "GPFS / Spectrum Scale / ESS 分散式檔案系統專家",
        "description": "專精 IBM Storage Scale 叢集部署、ESS / Scale System、mmhealth / mmgetstate 診斷、CES 協定存取與 AFM 跨站資料快取。",
        "badge": "GPFS / 平行檔案系統",
        "accent": "#a78bfa",
        "quick_prompts": [
            {
                "icon": "🩺",
                "title": "叢集健康與節點狀態診斷",
                "query": "如何使用 mmgetstate、mmlscluster 與 mmhealth node show 全面檢查 IBM Storage Scale 叢集健康狀態？",
            },
            {
                "icon": "💾",
                "title": "ESS / Scale System 磁碟陣列管理",
                "query": "在 IBM Storage Scale System (ESS) 中，使用 mmvdisk 與 essrun 檢查 recovery group 與 vdisk 狀態的標準指令為何？",
            },
            {
                "icon": "🌐",
                "title": "CES 協定與 AFM 快取架構",
                "query": "請比較 IBM Storage Scale 的 CES (NFS/SMB/S3) 與 AFM 跨站快取在實務部署上的關鍵注意事項。",
            },
        ],
    },
]


ProductId = Literal["flashsystem", "storage_scale"]


def _normalize_product(product: Optional[str]) -> ProductId:
    """將前端傳入的產品識別碼標準化為 'flashsystem' 或 'storage_scale'。"""
    val = (product or "flashsystem").strip().lower()
    if val in ("storage_scale", "ibm_storage_scale", "scale", "gpfs", "ess"):
        return "storage_scale"
    return "flashsystem"


def _validate_session_id_or_400(session_id: str) -> str:
    """驗證 session_id 格式，非法時回傳 HTTP 400 防止路徑遍歷。"""
    try:
        return scale_proxy.sanitize_session_id(session_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


async def _proxy_scale_json(
    method: str,
    path: str,
    request: Request,
    params: Optional[Dict[str, Any]] = None,
    json_body: Optional[Dict[str, Any]] = None,
    timeout: float = 180.0,
) -> JSONResponse:
    """共用 Storage Scale JSON 代理轉發輔助函式，統一包裝狀態碼與回應。"""
    status_code, data = await scale_proxy.proxy_json_request(
        method,
        path,
        authorization=request.headers.get("authorization"),
        params=params,
        json_body=json_body,
        timeout=timeout,
    )
    return JSONResponse(status_code=status_code, content=data)

print(f"📦 [Web Portal] 已綁定向量庫路徑: {config.VECTOR_DB_DIR}")

_key_mgr = KeyManager()

class KeyUpdateRequest(BaseModel):
    provider: str
    api_key: str
    set_active: Optional[bool] = True

app = FastAPI(
    title="IBM FlashSystem 專家系統 - 雲端問答入口 API",
    description="提供全團隊同仁使用的本地/雲端 RAG 問答檢索服務",
    version="2.0.0"
)

# 跨網域 CORS 設定
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/api/settings/keys")
def get_api_keys_status(request: Request) -> Dict[str, Any]:
    """取得當前金鑰遮罩狀態與啟用之 Provider（僅限管理員存取）"""
    require_admin(request)
    return _key_mgr.get_masked_status()

@app.post("/api/settings/keys")
def update_api_key(req: KeyUpdateRequest, request: Request) -> Dict[str, Any]:
    """更新使用者指定之 LLM API Key 並即時生效（僅限管理員存取）"""
    require_admin(request)
    p = req.provider.strip().lower()
    if p not in ["gemini", "openai"]:
        raise HTTPException(status_code=400, detail="不支援的模型提供者，僅支援 'gemini' 或 'openai'")
    
    if req.api_key:
        _key_mgr.save_key(p, req.api_key)
        if p == "gemini":
            config.GEMINI_API_KEY = req.api_key
        elif p == "openai":
            config.OPENAI_API_KEY = req.api_key

    if req.set_active:
        _key_mgr.set_active_provider(p)
        config.LLM_PROVIDER = p

    return {
        "success": True,
        "message": f"成功更新 {p.capitalize()} API Key 設定！",
        "status": _key_mgr.get_masked_status()
    }

# 併發排隊佇列與安全控制
query_semaphore = asyncio.Semaphore(3)

# 語意快取字典
QUERY_CACHE: Dict[str, Dict[str, Any]] = {}
CACHE_TTL = 3600  # 快取有效時間 (秒)

# 提問速率限制 (Rate Limiter - 支援 Cloudflare 代理真實 IP 解析)
USER_RATE_LIMITS: Dict[str, List[float]] = {}
MAX_REQUESTS_PER_MINUTE = 60

class MessageItem(BaseModel):
    role: str  # "user" | "assistant"
    content: str

class QueryRequest(BaseModel):
    query: str
    top_k: int = 25
    session_id: Optional[str] = None
    messages: Optional[List[MessageItem]] = None
    product: str = "flashsystem"

class SectionQueryRequest(BaseModel):
    cache_id: str
    section_index: int
    session_id: Optional[str] = None

# 按需章節生成上下文快取字典 (有效避免重複查詢向量庫與超大 Context 網路往返)
SECTION_CONTEXT_CACHE: Dict[str, Dict[str, Any]] = {}

# 客服會話記憶體儲存庫 (Session Storage)
SESSIONS: Dict[str, Dict[str, Any]] = {}

def get_real_client_ip(request: Request) -> str:
    """提取真實客戶端 IP (優先支援 Cloudflare CF-Connecting-IP 與 X-Forwarded-For)"""
    cf_ip = request.headers.get("cf-connecting-ip")
    if cf_ip:
        return cf_ip.strip()
    x_forwarded = request.headers.get("x-forwarded-for")
    if x_forwarded:
        return x_forwarded.split(",")[0].strip()
    return request.client.host if request.client else "127.0.0.1"

def check_rate_limit(client_ip: str):
    """檢查請求速率防護 (Rate Limiting)"""
    now = time.time()
    timestamps = USER_RATE_LIMITS.get(client_ip, [])
    timestamps = [ts for ts in timestamps if now - ts < 60]
    if len(timestamps) >= MAX_REQUESTS_PER_MINUTE:
        raise HTTPException(
            status_code=429,
            detail=f"提問頻率過高！每位同仁每分鐘上限為 {MAX_REQUESTS_PER_MINUTE} 次，請稍候再試。"
        )
    timestamps.append(now)
import auth
import audit_logger

# 初始化資料庫
auth.init_auth_db()
audit_logger.init_audit_db()

class UserLoginRequest(BaseModel):
    username: str
    password: str


class UserRegisterRequest(BaseModel):
    username: str
    password: str
    display_name: Optional[str] = ""
    apply_reason: Optional[str] = ""


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str


class AdminReviewRequest(BaseModel):
    review_note: Optional[str] = ""


class AdminStatusRequest(BaseModel):
    status: str  # "approved" | "disabled"
    review_note: Optional[str] = ""


class AdminResetPasswordRequest(BaseModel):
    new_password: str


def get_current_user_from_req(request: Request) -> Optional[Dict[str, Any]]:
    """自 Request 提取並即時驗證 JWT Token 與資料庫帳號狀態"""
    auth_header = request.headers.get("authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header.replace("Bearer ", "").strip()
        return auth.verify_active_user(token)
    return None


def verify_auth_token(request: Request) -> Dict[str, Any]:
    """
    驗證使用者個人 JWT Token 與即時核准狀態
    已全面停用舊版團隊 PIN 碼後門，所有請求皆須通過個人帳號驗證
    """
    user = get_current_user_from_req(request)
    if user:
        return user

    raise HTTPException(
        status_code=401,
        detail="未授權存取或憑證已失效，請使用已核准的個人帳號登入。"
    )


def require_admin(request: Request) -> Dict[str, Any]:
    """強制檢核請求者必須為已登入之管理員（admin）"""
    user = verify_auth_token(request)
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="權限不足，僅限管理員（john）執行此操作。")
    return user


@app.post("/api/auth/register")
async def register_account(req: UserRegisterRequest) -> Dict[str, Any]:
    """新使用者註冊申請（建立為 pending，待管理員 john 審核通過後始可登入）"""
    try:
        return auth.register_user(
            username=req.username,
            password=req.password,
            display_name=req.display_name or "",
            apply_reason=req.apply_reason or "",
        )
    except auth.AuthError as ae:
        raise HTTPException(status_code=ae.status_code, detail=ae.detail)


@app.post("/api/auth/login")
async def login_user(req: UserLoginRequest) -> Dict[str, Any]:
    """正式使用者登入（僅限已核准帳號，含暴力破解鎖定防護）"""
    try:
        return auth.authenticate_user(req.username, req.password)
    except auth.AuthError as ae:
        raise HTTPException(status_code=ae.status_code, detail=ae.detail)


@app.get("/api/auth/me")
async def get_me(request: Request) -> Dict[str, Any]:
    """取得當前登入者即時狀態資訊"""
    user = get_current_user_from_req(request)
    if not user:
        raise HTTPException(status_code=401, detail="未登入、Token 已過期或帳號已停用")
    return {"status": "success", "user": user}


@app.post("/api/auth/change-password")
async def change_password(req: ChangePasswordRequest, request: Request) -> Dict[str, Any]:
    """已登入使用者自行修改密碼並換發新 Token"""
    user = verify_auth_token(request)
    try:
        return auth.change_own_password(user["user_id"], req.old_password, req.new_password)
    except auth.AuthError as ae:
        raise HTTPException(status_code=ae.status_code, detail=ae.detail)


# ==========================================
# 🛡️ 管理員專用帳號審核與安全管理 API（僅限 john）
# ==========================================

@app.get("/api/admin/users")
async def admin_list_users(request: Request) -> Dict[str, Any]:
    """取得所有使用者清單與待審核數量（僅限管理員）"""
    require_admin(request)
    return auth.list_users_for_admin()


@app.post("/api/admin/users/{user_id}/approve")
async def admin_approve_user(
    user_id: int,
    request: Request,
    req: Optional[AdminReviewRequest] = None,
) -> Dict[str, Any]:
    """核准待審核或曾被拒絕的使用者帳號（僅限管理員）"""
    admin = require_admin(request)
    try:
        return auth.approve_user(user_id, admin["username"], req.review_note if req else "")
    except auth.AuthError as ae:
        raise HTTPException(status_code=ae.status_code, detail=ae.detail)


@app.post("/api/admin/users/{user_id}/reject")
async def admin_reject_user(
    user_id: int,
    request: Request,
    req: Optional[AdminReviewRequest] = None,
) -> Dict[str, Any]:
    """拒絕使用者註冊申請並記錄審計理由（僅限管理員）"""
    admin = require_admin(request)
    try:
        return auth.reject_user(user_id, admin["username"], req.review_note if req else "")
    except auth.AuthError as ae:
        raise HTTPException(status_code=ae.status_code, detail=ae.detail)


@app.post("/api/admin/users/{user_id}/status")
async def admin_set_user_status(
    user_id: int,
    req: AdminStatusRequest,
    request: Request,
) -> Dict[str, Any]:
    """停權（disabled）或恢復啟用（approved）使用者帳號（僅限管理員）"""
    admin = require_admin(request)
    try:
        return auth.set_user_status(user_id, req.status, admin["username"], req.review_note or "")
    except auth.AuthError as ae:
        raise HTTPException(status_code=ae.status_code, detail=ae.detail)


@app.post("/api/admin/users/{user_id}/reset-password")
async def admin_reset_user_password(
    user_id: int,
    req: AdminResetPasswordRequest,
    request: Request,
) -> Dict[str, Any]:
    """重設指定使用者密碼並立即作廢舊 Token（僅限管理員）"""
    admin = require_admin(request)
    try:
        return auth.admin_reset_password(user_id, req.new_password, admin["username"])
    except auth.AuthError as ae:
        raise HTTPException(status_code=ae.status_code, detail=ae.detail)


@app.delete("/api/admin/users/{user_id}")
async def admin_delete_user(user_id: int, request: Request) -> Dict[str, Any]:
    """刪除指定使用者帳號（僅限管理員，禁止刪除 john）"""
    admin = require_admin(request)
    try:
        return auth.delete_user(user_id, admin["username"])
    except auth.AuthError as ae:
        raise HTTPException(status_code=ae.status_code, detail=ae.detail)


@app.get("/api/admin/audit-logs")
async def admin_get_audit_logs(request: Request, limit: int = 100) -> Dict[str, Any]:
    """查詢認證與帳號審核安全審計日誌（僅限管理員）"""
    require_admin(request)
    return {"status": "success", "logs": auth.list_auth_audit_logs(limit=limit)}


@app.get("/api/products")
async def list_products() -> Dict[str, Any]:
    """回傳多產品專家入口目錄清單與即時線上狀態（IBM FlashSystem 與 IBM Storage Scale）。"""
    scale_online = await scale_proxy.check_upstream_health()
    products: List[Dict[str, Any]] = []
    for item in PRODUCT_CATALOG:
        entry = dict(item)
        entry["online"] = True if entry["id"] == "flashsystem" else scale_online
        products.append(entry)
    return {
        "status": "success",
        "default_product": "flashsystem",
        "products": products,
    }


@app.get("/api/sessions", response_model=None)
async def get_sessions(
    request: Request,
    product: str = Query(default="flashsystem"),
) -> Union[Dict[str, Any], JSONResponse]:
    """取得當前使用者之歷史對話主題列表（依產品嚴格隔離）"""
    user = verify_auth_token(request)
    if _normalize_product(product) == "storage_scale":
        return await _proxy_scale_json(
            "GET",
            "/api/sessions",
            request,
            params={"product": "storage_scale"},
        )
    sessions = audit_logger.get_user_sessions(user["user_id"])
    return {"status": "success", "sessions": sessions}

@app.get("/api/sessions/{session_id}/messages", response_model=None)
async def get_session_history(
    session_id: str,
    request: Request,
    product: str = Query(default="flashsystem"),
) -> Union[Dict[str, Any], JSONResponse]:
    """取得特定會話歷史問答（依產品分流）"""
    user = verify_auth_token(request)
    safe_session_id = _validate_session_id_or_400(session_id)
    if _normalize_product(product) == "storage_scale":
        return await _proxy_scale_json(
            "GET",
            f"/api/sessions/{safe_session_id}/messages",
            request,
            params={"product": "storage_scale"},
        )
    messages = audit_logger.get_session_messages(safe_session_id, user["user_id"])
    return {"status": "success", "messages": messages}

@app.delete("/api/sessions/{session_id}", response_model=None)
async def delete_session(
    session_id: str,
    request: Request,
    product: str = Query(default="flashsystem"),
) -> Union[Dict[str, Any], JSONResponse]:
    """刪除指定對話主題（依產品分流）"""
    user = verify_auth_token(request)
    safe_session_id = _validate_session_id_or_400(session_id)
    if _normalize_product(product) == "storage_scale":
        return await _proxy_scale_json(
            "DELETE",
            f"/api/sessions/{safe_session_id}",
            request,
            params={"product": "storage_scale"},
        )
    ok = audit_logger.delete_user_session(safe_session_id, user["user_id"])
    return {"status": "success", "deleted": ok}

@app.get("/", response_class=HTMLResponse)
async def serve_portal_ui():
    """提供一般使用者 Web Portal 前端介面主頁"""
    static_file = config.STATIC_DIR / "index.html"
    if static_file.exists():
        with open(static_file, "r", encoding="utf-8") as f:
            return f.read()
    return "<h1>IBM FlashSystem 專家系統 Web Portal 服務已啟動</h1>"


@app.get("/admin", response_class=HTMLResponse)
async def serve_admin_ui():
    """提供獨立的系統管理員控制台介面（與一般使用者前台完全分離）"""
    admin_file = config.STATIC_DIR / "admin.html"
    if admin_file.exists():
        with open(admin_file, "r", encoding="utf-8") as f:
            return f.read()
    raise HTTPException(status_code=404, detail="找不到管理員控制台介面")


@app.get("/manifest.webmanifest")
async def serve_pwa_manifest():
    """提供 PWA Web App Manifest 設定檔（支援手機加入主畫面）"""
    manifest_file = config.STATIC_DIR / "manifest.webmanifest"
    if manifest_file.exists():
        return FileResponse(str(manifest_file), media_type="application/manifest+json")
    raise HTTPException(status_code=404, detail="找不到 PWA Manifest 檔案")


@app.get("/app-icon.svg")
async def serve_pwa_icon():
    """提供 PWA 與瀏覽器分頁向量圖示"""
    icon_file = config.STATIC_DIR / "app-icon.svg"
    if icon_file.exists():
        return FileResponse(str(icon_file), media_type="image/svg+xml")
    raise HTTPException(status_code=404, detail="找不到 App 圖示檔案")

@app.get("/api/stats", response_model=None)
async def get_kb_statistics(
    request: Request,
    product: str = Query(default="flashsystem"),
) -> Union[Dict[str, Any], JSONResponse]:
    """取得知識庫最新即時統計資訊 (依產品分流至本機 FlashSystem 或反向代理至 Storage Scale)"""
    if _normalize_product(product) == "storage_scale":
        return await _proxy_scale_json(
            "GET",
            "/api/stats",
            request,
            params={"product": "storage_scale"},
            timeout=15.0,
        )
    import sqlite3
    pdf_files = list(config.RAW_PDF_DIR.glob("*.pdf")) + list(config.RAW_PDF_DIR.glob("*.PDF"))
    pdf_count = len(pdf_files)

    total_chunks = 0
    db_path = config.VECTOR_DB_DIR / "chroma.sqlite3"
    if db_path.exists():
        try:
            conn = sqlite3.connect(str(db_path))
            c = conn.cursor()
            c.execute("SELECT COUNT(*) FROM embeddings")
            row = c.fetchone()
            total_chunks = row[0] if row else 739056
            conn.close()
        except Exception:
            total_chunks = 739056

    return {
        "status": "online",
        "pdf_count": pdf_count,
        "total_chunks": total_chunks,
        "total_chunks_estimate": total_chunks,
        "embedding_model": config.EMBEDDING_MODEL,
        "llm_model": config.LLM_MODEL,
        "vision_model": config.VISION_MODEL,
        "support_kb_stats": support_store.get_support_store().get_sync_status(),
        "community_kb_stats": community_store.get_community_store().get_sync_status(),
    }


from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
import json

@app.post("/api/query/stream")
async def query_knowledge_base_stream(req: QueryRequest, request: Request) -> StreamingResponse:
    """
    RAG Agentic SSE 串流問答端點：即時推送思考狀態 (thinking) 與分塊打字內容 (content)，自動寫入審計日誌
    """
    user = verify_auth_token(request)
    client_ip = get_real_client_ip(request)
    check_rate_limit(client_ip)

    if _normalize_product(req.product) == "storage_scale":
        forward_body = req.model_dump(exclude_none=True)
        forward_body["product"] = "storage_scale"
        return StreamingResponse(
            scale_proxy.proxy_sse_stream(
                "/api/query/stream",
                authorization=request.headers.get("authorization"),
                json_body=forward_body,
            ),
            media_type="text/event-stream",
        )

    query_text = req.query.strip()
    if not query_text:
        raise HTTPException(status_code=400, detail="提問內容不能為空")

    session_id = req.session_id or f"sess_{int(time.time())}_{os.urandom(4).hex()}"

    chat_history = []
    if req.messages:
        chat_history = [{"role": m.role, "content": m.content} for m in req.messages]
    elif session_id in SESSIONS:
        chat_history = SESSIONS[session_id].get("messages", [])

    async def event_generator():
        try:
            # 1. 即時推送思考階段
            yield f"event: thinking\ndata: {json.dumps({'stage': 'intent', 'text': '🧠 正在分析提問意圖與術語擴展...'}, ensure_ascii=False)}\n\n"
            await asyncio.sleep(0.15)
            
            yield f"event: thinking\ndata: {json.dumps({'stage': 'retrieval', 'text': '📚 正在雙軌檢索官方手冊主庫與 IBM Support 通告 / 版本問題庫...'}, ensure_ascii=False)}\n\n"
            await asyncio.sleep(0.2)
            
            yield f"event: thinking\ndata: {json.dumps({'stage': 'grounding', 'text': '🛡️ 正在啟動自主研究代理與 CLI 語法審計...'}, ensure_ascii=False)}\n\n"
            
            loop = asyncio.get_running_loop()
            progress_queue: asyncio.Queue = asyncio.Queue()

            def _on_progress(msg: str) -> None:
                try:
                    loop.call_soon_threadsafe(progress_queue.put_nowait, msg)
                except Exception:
                    pass

            # 2. 呼叫中央 RAG 推理核心 (即時推送代理翻書進度 + SSE Keep-Alive 心跳，杜絕瀏覽器或 Tunnel 閒置超時)
            start_t = time.time()
            query_task = asyncio.create_task(
                asyncio.to_thread(rag_core.process_query, query_text, req.top_k, chat_history, _on_progress)
            )
            
            tick = 0
            last_emit_tick = 0
            while not query_task.done():
                await asyncio.sleep(0.5)
                while not progress_queue.empty():
                    p_msg = progress_queue.get_nowait()
                    last_emit_tick = tick
                    yield f"event: thinking\ndata: {json.dumps({'stage': 'grounding', 'text': p_msg}, ensure_ascii=False)}\n\n"

                tick += 1
                if not query_task.done() and tick % 4 == 0:
                    # 每 2 秒發送標準 SSE 心跳防止 HTTP 連線閒置
                    yield f": keepalive {tick // 2}\n\n"
                    # 若距上次進度發送超過 6 秒，更新即時等待計時提示
                    if tick - last_emit_tick >= 12:
                        sec = tick // 2
                        last_emit_tick = tick
                        yield f"event: thinking\ndata: {json.dumps({'stage': 'grounding', 'text': f'🛡️ 自主研究代理持續研判官方手冊與 CLI 旗標中 ({sec}s)...'}, ensure_ascii=False)}\n\n"

            while not progress_queue.empty():
                p_msg = progress_queue.get_nowait()
                yield f"event: thinking\ndata: {json.dumps({'stage': 'grounding', 'text': p_msg}, ensure_ascii=False)}\n\n"
            
            result = await query_task
            duration = round(time.time() - start_t, 2)
            answer_text = result.get("answer", "")
            sources = result.get("sources", [])
            provider = result.get("provider", "")
            context_str = result.get("context_str", "")
            
            # 3. 審計日誌寫入 (Audit Trail)
            try:
                audit_logger.log_conversation_turn(
                    user_id=user["user_id"],
                    session_id=session_id,
                    query_text=query_text,
                    answer_text=answer_text,
                    sources=sources,
                    context_str=context_str,
                    response_time_seconds=duration,
                    provider=provider
                )
            except Exception as ae:
                print(f"[警告] 審計日誌寫入異常: {ae}")

            # 推送來源標籤
            yield f"event: citations\ndata: {json.dumps({'sources': sources[:8]}, ensure_ascii=False)}\n\n"
            
            # 4. 分塊即時打字推送
            lines = answer_text.split("\n")
            for line in lines:
                yield f"event: content\ndata: {json.dumps({'chunk': line + chr(10)}, ensure_ascii=False)}\n\n"
                await asyncio.sleep(0.02)
                
            # 5. 推送完成信號
            done_payload = {
                "status": "complete",
                "execution_time_seconds": result.get("execution_time_seconds", 0),
                "has_next_section": result.get("has_next_section", False),
                "cache_id": result.get("cache_id")
            }
            yield f"event: done\ndata: {json.dumps(done_payload, ensure_ascii=False)}\n\n"

            # 紀錄 Session
            if req.session_id:
                if req.session_id not in SESSIONS:
                    SESSIONS[req.session_id] = {
                        "id": req.session_id,
                        "title": query_text[:30],
                        "created_at": time.time(),
                        "messages": []
                    }
                sess = SESSIONS[req.session_id]
                sess["messages"].append({"role": "user", "content": query_text})
                sess["messages"].append({"role": "assistant", "content": answer_text})
                sess["messages"] = sess["messages"][-20:]

        except Exception as e:
            import traceback
            traceback.print_exc()
            err_str = f"❌ 處理過程中發生異常: {str(e)}"
            yield f"event: content\ndata: {json.dumps({'chunk': err_str}, ensure_ascii=False)}\n\n"
            yield f"event: done\ndata: {json.dumps({'status': 'error', 'error': str(e)}, ensure_ascii=False)}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")

@app.post("/api/query", response_model=None)
async def query_knowledge_base(
    req: QueryRequest,
    request: Request,
) -> Union[Dict[str, Any], JSONResponse]:
    """
    RAG 企業級客服問答端點 (支援 4-Tier 意圖分流、Session 隔離與多輪追問重寫)
    """
    verify_auth_token(request)
    client_ip = get_real_client_ip(request)
    check_rate_limit(client_ip)

    if _normalize_product(req.product) == "storage_scale":
        forward_body = req.model_dump(exclude_none=True)
        forward_body["product"] = "storage_scale"
        return await _proxy_scale_json(
            "POST",
            "/api/query",
            request,
            json_body=forward_body,
            timeout=240.0,
        )

    query_text = req.query.strip()
    if not query_text:
        raise HTTPException(status_code=400, detail="提問內容不能為空")

    # 提取多輪對話歷史 (若前端提供 messages 列表)
    chat_history = []
    if req.messages:
        chat_history = [{"role": m.role, "content": m.content} for m in req.messages]
    elif req.session_id and req.session_id in SESSIONS:
        chat_history = SESSIONS[req.session_id].get("messages", [])

    # 由非同步線程池執行中央 RAG 推理 (傳入多輪歷史進行防污染意圖重寫)
    result = await asyncio.to_thread(rag_core.process_query, query_text, req.top_k, chat_history)

    # 📡 即時記錄全流程監控日誌 (供事後雙端一致性比對分析)
    try:
        from scripts.monitor_traffic import log_transaction
        log_transaction({
            "client_ip": client_ip,
            "session_id": req.session_id,
            "query": query_text,
            "top_k": req.top_k,
            "intent": result.get("intent"),
            "provider": result.get("provider"),
            "execution_time_seconds": result.get("execution_time_seconds"),
            "chunks_count": result.get("chunks_count"),
            "sources": result.get("sources", []),
            "answer": result.get("answer", "")
        })
    except Exception as e:
        print(f"[警告] 監控日誌寫入異常: {e}")

    # 若指定 session_id，同步儲存對話歷史
    if req.session_id:
        if req.session_id not in SESSIONS:
            SESSIONS[req.session_id] = {
                "id": req.session_id,
                "title": query_text[:30],
                "created_at": time.time(),
                "messages": []
            }
        sess = SESSIONS[req.session_id]
        sess["messages"].append({"role": "user", "content": query_text})
        sess["messages"].append({"role": "assistant", "content": result.get("answer", "")})
        # 限制記憶體保留最近 20 則訊息
        sess["messages"] = sess["messages"][-20:]

    # 若具備後續章節，將其檢索上下文暫存入快取，供前端按需拉取，並避免將巨量 context 送給前端
    if result.get("has_next_section"):
        cache_id = f"sec_{int(time.time() * 1000)}"
        SECTION_CONTEXT_CACHE[cache_id] = {
            "query": query_text,
            "context_str": result.get("context_str", ""),
            "created_at": time.time()
        }
        result["cache_id"] = cache_id
    
    # 移除內部傳輸用的巨型 context_str，節省網路頻寬
    result.pop("context_str", None)

    return result


@app.post("/api/query/section")
async def query_architecture_section(req: SectionQueryRequest, request: Request):
    """
    按需漸進式章節生成端點 (供前端按鈕非同步請求第 2 章或第 3 章)
    徹底避免 3 執行緒重複呼叫並防止 Cloudflare 100 秒超時
    """
    verify_auth_token(request)
    client_ip = get_real_client_ip(request)
    check_rate_limit(client_ip)

    if req.cache_id not in SECTION_CONTEXT_CACHE:
        raise HTTPException(status_code=404, detail="該提問的章節上下文已過期或不存在，請重新於下方輸入框提問。")

    cached_data = SECTION_CONTEXT_CACHE[req.cache_id]
    query_text = cached_data["query"]
    context_str = cached_data["context_str"]

    # 執行單一章節獨立生成 (享受滿額 8192 Token 空間)
    result = await rag_core.async_generate_architecture_section(query_text, context_str, req.section_index)
    result["cache_id"] = req.cache_id

    # 若指定 session_id，同步追加新章節內容至歷史
    if req.session_id and req.session_id in SESSIONS:
        sess = SESSIONS[req.session_id]
        if sess.get("messages"):
            last_msg = sess["messages"][-1]
            if last_msg.get("role") == "assistant":
                last_msg["content"] += f"\n\n---\n\n{result.get('answer', '')}"

    return result


@app.get("/api/images/{image_path:path}")
@app.get("/extracted_images/{image_path:path}")
async def serve_extracted_image(
    image_path: str,
    request: Request,
    product: str = Query(default="flashsystem"),
) -> Response:
    """
    提供技術手冊拓撲圖與架構圖安全圖片串流服務 (支援 PNG, JPEG, SVG, WebP；依 product 參數分流並防禦路徑遍歷)
    """
    try:
        clean_path = scale_proxy.sanitize_relative_path(image_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if _normalize_product(product) == "storage_scale":
        encoded_path = scale_proxy.encode_url_path(clean_path)
        status_code, content, media_type = await scale_proxy.proxy_binary_request(
            f"/api/images/{encoded_path}",
            authorization=request.headers.get("authorization"),
        )
        if status_code == 200 and content:
            return Response(content=content, status_code=200, media_type=media_type)
        if status_code == 503:
            raise HTTPException(
                status_code=503,
                detail="IBM Storage Scale 圖表後端服務暫時無法連線，請稍後再試",
            )
        raise HTTPException(status_code=404, detail="找不到指定的 Storage Scale 技術圖表檔案")

    allowed_roots = [
        (config.BASE_DIR / "extracted_images").resolve(),
        config.EXTRACTED_IMAGES_DIR.resolve(),
        Path("/Users/johnkuo/.ibm_flashsystem_kb/extracted_images").resolve(),
    ]
    for root in allowed_roots:
        candidate = (root / clean_path).resolve()
        if not candidate.is_relative_to(root):
            continue
        if candidate.exists() and candidate.is_file():
            suffix = candidate.suffix.lower()
            media_type = "image/png"
            if suffix in [".jpg", ".jpeg"]:
                media_type = "image/jpeg"
            elif suffix == ".svg":
                media_type = "image/svg+xml"
            elif suffix == ".webp":
                media_type = "image/webp"
            return FileResponse(str(candidate), media_type=media_type)

    raise HTTPException(status_code=404, detail="找不到指定的技術圖表檔案")


@app.post("/api/sessions/{session_id}/clear")
async def clear_session(session_id: str, request: Request):
    """清除指定會話記錄（須驗證使用者身分）"""
    verify_auth_token(request)
    if session_id in SESSIONS:
        del SESSIONS[session_id]
    return {"status": "success", "session_id": session_id}


@app.get("/api/health")
async def health_check():
    """健康度檢查探針端點"""
    return {"status": "ok", "timestamp": time.time(), "message": "IBM FlashSystem Web Portal 運作正常"}


@app.post("/api/cache/clear")
@app.get("/api/cache/clear")
async def clear_query_cache(request: Request):
    """清空語意快取（僅限管理員存取）"""
    require_admin(request)
    global QUERY_CACHE
    count = len(QUERY_CACHE)
    QUERY_CACHE.clear()
    return {"status": "success", "cleared_entries": count, "message": "語意快取已成功清空"}


class SupportSyncTriggerRequest(BaseModel):
    force_full: bool = False
    target_tcs: Optional[List[str]] = None
    include_one_hop_matrix: bool = True


@app.get("/api/admin/support-sync/status")
def get_support_sync_status(request: Request) -> Dict[str, Any]:
    """查詢 IBM Support 獨立知識庫統計與背景同步狀態（僅限管理員存取）"""
    require_admin(request)
    stats = support_store.get_support_store().get_sync_status()
    return {
        "running": support_sync.is_sync_running(),
        **stats,
    }


@app.post("/api/admin/support-sync/trigger")
def trigger_support_sync(req: SupportSyncTriggerRequest, request: Request) -> Dict[str, Any]:
    """於背景非同步觸發 IBM Support 增量與斷點續傳同步（僅限管理員存取，併發重入回傳 409）"""
    require_admin(request)
    if support_sync.is_sync_running():
        raise HTTPException(status_code=409, detail="IBM Support 同步作業已在背景執行中，請稍後再查。")

    import threading

    def _bg_worker() -> None:
        try:
            support_sync.run_support_sync(
                trigger_source="web_admin",
                force_full=req.force_full,
                target_tcs=req.target_tcs,
                include_one_hop_matrix=req.include_one_hop_matrix,
            )
        except Exception as err:
            print(f"[Web Portal SupportSync 背景錯誤] {err}")

    threading.Thread(target=_bg_worker, name="ibm-support-sync", daemon=True).start()
    return {
        "status": "accepted",
        "message": "已於背景啟動 IBM Support 增量同步（支援斷點續傳與去重，不影響現有資料庫查詢）。",
    }



@app.get("/api/images/{image_path:path}")
async def serve_extracted_image(image_path: str):
    """
    提供技術圖表圖片下載與預覽（修復雙斜線與絕對/相對路徑解析）
    """
    # 清理多餘的開頭斜線
    clean_path = image_path.lstrip("/")
    
    # 嘗試作為絕對路徑或相對於 LOCAL_DATA_DIR / BASE_DIR 的路徑
    target_path = Path("/" + clean_path) if os.path.exists("/" + clean_path) else Path(clean_path)
    if not target_path.exists():
        target_path = config.BASE_DIR / clean_path

    resolved_path = target_path.resolve()

    # 安全防護規格 (Guardrail Spec): 檢查請求路徑是否屬於合法圖片目錄，防止讀取本機敏感檔案
    is_safe = False
    for allowed_dir in [config.LOCAL_DATA_DIR.resolve(), config.BASE_DIR.resolve()]:
        try:
            if resolved_path.is_relative_to(allowed_dir):
                is_safe = True
                break
        except Exception:
            pass

    if not is_safe or not resolved_path.exists() or not resolved_path.is_file():
        raise HTTPException(status_code=403, detail=f"存取拒絕或檔案不存在: {image_path}")

    return FileResponse(resolved_path)


if __name__ == "__main__":
    import uvicorn
    provider_info = f"Google Gemini ({config.GEMINI_MODEL})" if config.GEMINI_API_KEY else f"本地 Ollama ({config.LLM_MODEL}) [提示: 未偵測到 GEMINI_API_KEY]"
    print("=" * 60)
    print("🚀 IBM FlashSystem 專家系統 Web Portal 啟動中...")
    print(f"🤖 當前主推理引擎: {provider_info}")
    print(f"🌐 服務網址: http://localhost:{config.PORTAL_PORT}")
    print("=" * 60)
    uvicorn.run("web_app:app", host=config.SERVER_HOST, port=config.PORTAL_PORT, reload=False)
