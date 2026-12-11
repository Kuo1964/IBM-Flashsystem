#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
IBM FlashSystem Knowledge Base 專案端對端驗證驅動工具 (Verification Harness)

提供完全隔離的實例啟動、健康檢查、Playwright 真實瀏覽器操作、SQLite 副作用查詢與安全清理，
絕不干擾正式 8888 埠服務，也絕不寫入專案根目錄的正式 storage_audit.db。
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[4]
STATE_ROOT = Path("/tmp")
DEFAULT_EVIDENCE_ROOT = REPO_ROOT / ".scratch" / "verify-evidence"
DEFAULT_ADMIN_USER = "john"
DEFAULT_ADMIN_PASS = "VerifyAdmin123!"


def _run_dir(run_id: str) -> Path:
    """取得指定 run_id 的隔離執行期暫存目錄（清理時移除）"""
    return STATE_ROOT / f"flashsystem-verify-{run_id}"


def _instance_file(run_id: str) -> Path:
    """取得實例狀態檔路徑"""
    return _run_dir(run_id) / "instance.json"


def _evidence_dir(run_id: str, custom_dir: Optional[str] = None) -> Path:
    """取得證據保存目錄（清理時必須保留）"""
    path = Path(custom_dir).resolve() if custom_dir else (DEFAULT_EVIDENCE_ROOT / run_id)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _pick_free_port(preferred: int = 18888) -> int:
    """選擇可用的本機高埠位（避開正式服務 8888）"""
    for port in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return int(s.getsockname()[1])
            except OSError:
                continue
    raise RuntimeError("無法取得可用的本機測試連接埠")


def _git_rev() -> str:
    """取得目前 repo 的短 commit hash"""
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(REPO_ROOT),
            stderr=subprocess.DEVNULL,
            text=True,
        )
        return out.strip()
    except Exception:
        return "unknown"


def _is_pid_alive(pid: int) -> bool:
    """檢查指定 PID 是否仍存活"""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _load_instance(run_id: str) -> Dict[str, Any]:
    """載入指定 run_id 的實例描述檔"""
    meta_path = _instance_file(run_id)
    if not meta_path.exists():
        raise FileNotFoundError(f"找不到 run_id={run_id} 的實例紀錄檔：{meta_path}")
    return json.loads(meta_path.read_text(encoding="utf-8"))


def cmd_serve(args: argparse.Namespace) -> int:
    """內部子命令：以隔離 SQLite 與隔離 JWT Secret 啟動 uvicorn Web Portal"""
    sys.path.insert(0, str(REPO_ROOT))
    os.environ["JWT_SECRET"] = args.jwt_secret

    import audit_logger
    import auth
    import uvicorn

    db_path = Path(args.db_path).resolve()
    db_path.parent.mkdir(parents=True, exist_ok=True)

    # 先覆寫模組層級 DB_PATH，確保任何初始化與請求皆不碰正式 storage_audit.db
    auth.DB_PATH = db_path
    audit_logger.DB_PATH = db_path
    auth.JWT_SECRET = args.jwt_secret
    auth.init_auth_db()
    audit_logger.init_audit_db()

    # 預先播種驗證專用管理員帳號 john（若不存在）
    try:
        auth.register_user(
            username=args.admin_user,
            password=args.admin_password,
            display_name="Verify Admin",
            apply_reason="Verification Harness Seed Admin",
        )
    except auth.AuthError:
        pass

    import web_app

    # 再次確認 web_app 匯入後指標仍指向隔離資料庫
    auth.DB_PATH = db_path
    audit_logger.DB_PATH = db_path

    uvicorn.run(
        web_app.app,
        host="127.0.0.1",
        port=args.port,
        log_level="info",
    )
    return 0


def cmd_launch(args: argparse.Namespace) -> int:
    """啟動獨立驗證實例並等待服務與登入驗證完全就緒"""
    import httpx

    run_id = args.run_id or f"run-{int(time.time())}-{secrets.token_hex(3)}"
    rdir = _run_dir(run_id)
    rdir.mkdir(parents=True, exist_ok=True)

    if _instance_file(run_id).exists():
        existing = _load_instance(run_id)
        if _is_pid_alive(int(existing.get("pid", -1))):
            raise RuntimeError(
                f"run_id={run_id} 已在執行中（PID {existing['pid']}）。請先執行 cleanup 或使用新的 run_id。"
            )

    port = _pick_free_port(args.port)
    db_path = rdir / "storage_audit.db"
    log_path = rdir / "server.log"
    jwt_secret = secrets.token_hex(32)
    admin_user = args.admin_user
    admin_password = args.admin_password

    cmd = [
        sys.executable,
        str(Path(__file__).resolve()),
        "serve",
        "--port",
        str(port),
        "--db-path",
        str(db_path),
        "--jwt-secret",
        jwt_secret,
        "--admin-user",
        admin_user,
        "--admin-password",
        admin_password,
    ]

    log_fp = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        cmd,
        cwd=str(REPO_ROOT),
        stdout=log_fp,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    log_fp.close()

    base_url = f"http://127.0.0.1:{port}"
    deadline = time.time() + args.timeout
    ready = False
    last_error = ""

    while time.time() < deadline:
        if proc.poll() is not None:
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-1000:]
            raise RuntimeError(f"驗證伺服器提前退出（code={proc.returncode}）：\n{tail}")
        try:
            health = httpx.get(f"{base_url}/api/health", timeout=2.0)
            if health.status_code == 200 and health.json().get("status") == "ok":
                login = httpx.post(
                    f"{base_url}/api/auth/login",
                    json={"username": admin_user, "password": admin_password},
                    timeout=3.0,
                )
                if login.status_code == 200 and login.json().get("token"):
                    ready = True
                    break
                last_error = f"login status={login.status_code} body={login.text[:200]}"
        except Exception as exc:
            last_error = str(exc)
        time.sleep(0.4)

    if not ready:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except OSError:
            pass
        tail = log_path.read_text(encoding="utf-8", errors="replace")[-1000:]
        raise RuntimeError(f"驗證伺服器啟動逾時（{last_error}）：\n{tail}")

    meta = {
        "run_id": run_id,
        "pid": proc.pid,
        "port": port,
        "url": base_url,
        "db_path": str(db_path),
        "log_path": str(log_path),
        "admin_user": admin_user,
        "admin_password": admin_password,
        "git_rev": _git_rev(),
        "started_at": datetime.now(timezone.utc).isoformat(),
    }
    _instance_file(run_id).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    # 輸出不含密碼的摘要至 stdout
    public_meta = {k: v for k, v in meta.items() if k != "admin_password"}
    print(json.dumps(public_meta, ensure_ascii=False, indent=2))
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    """唯讀健康檢查：確認實例可信、隔離且可登入"""
    import httpx

    meta = _load_instance(args.run_id)
    pid = int(meta["pid"])
    url = str(meta["url"])
    db_path = Path(meta["db_path"]).resolve()
    prod_db = (REPO_ROOT / "storage_audit.db").resolve()

    checks: Dict[str, Any] = {
        "run_id": args.run_id,
        "pid": pid,
        "pid_alive": _is_pid_alive(pid),
        "url": url,
        "db_path": str(db_path),
        "db_isolated": db_path != prod_db and db_path.is_relative_to(STATE_ROOT.resolve()),
        "db_exists": db_path.exists(),
        "git_rev_expected": meta.get("git_rev"),
        "git_rev_current": _git_rev(),
        "health_ok": False,
        "admin_login_ok": False,
        "ok": False,
    }

    if checks["pid_alive"]:
        try:
            h = httpx.get(f"{url}/api/health", timeout=3.0)
            checks["health_ok"] = h.status_code == 200 and h.json().get("status") == "ok"
            login = httpx.post(
                f"{url}/api/auth/login",
                json={"username": meta["admin_user"], "password": meta["admin_password"]},
                timeout=3.0,
            )
            checks["admin_login_ok"] = login.status_code == 200 and bool(login.json().get("token"))
        except Exception as exc:
            checks["error"] = str(exc)

    checks["ok"] = bool(
        checks["pid_alive"]
        and checks["db_isolated"]
        and checks["db_exists"]
        and checks["health_ok"]
        and checks["admin_login_ok"]
    )
    print(json.dumps(checks, ensure_ascii=False, indent=2))
    return 0 if checks["ok"] else 1


def cmd_db_inspect(args: argparse.Namespace) -> int:
    """唯讀查詢隔離 SQLite 資料庫狀態（用於副作用驗證）"""
    meta = _load_instance(args.run_id)
    conn = sqlite3.connect(meta["db_path"])
    conn.row_factory = sqlite3.Row
    try:
        users = [
            dict(row)
            for row in conn.execute(
                "SELECT user_id, username, display_name, role, status, failed_login_attempts "
                "FROM users ORDER BY user_id"
            ).fetchall()
        ]
        sessions = [
            dict(row)
            for row in conn.execute(
                "SELECT session_id, user_id, title, created_at FROM sessions ORDER BY created_at DESC LIMIT 20"
            ).fetchall()
        ]
        auth_logs = [
            dict(row)
            for row in conn.execute(
                "SELECT log_id, action, actor_username, target_username, detail, created_at "
                "FROM auth_audit_logs ORDER BY log_id DESC LIMIT 20"
            ).fetchall()
        ]
    finally:
        conn.close()

    report = {
        "run_id": args.run_id,
        "db_path": meta["db_path"],
        "users": users,
        "sessions": sessions,
        "auth_audit_logs": auth_logs,
    }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        out_path = Path(args.out).resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
    print(text)
    return 0


def cmd_drive_auth(args: argparse.Namespace) -> int:
    """
    使用真實 Playwright Chromium 瀏覽器執行「註冊 -> pending 攔截 -> john 核准 -> 核准後登入」端對端驗證，
    並將截圖、DOM 文字與 SQLite 副作用寫入證據目錄。
    """
    from playwright.sync_api import sync_playwright

    meta = _load_instance(args.run_id)
    url = str(meta["url"])
    ev_dir = _evidence_dir(args.run_id, args.evidence_dir) / "auth-and-approval"
    ev_dir.mkdir(parents=True, exist_ok=True)

    test_user = args.test_username
    test_pass = args.test_password
    transcript: List[Dict[str, Any]] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 860})
        page = context.new_page()

        # 1. 開啟 Portal 並確認登入 Modal 顯示
        page.goto(url, wait_until="networkidle")
        page.wait_for_selector("#portalPinModal", state="visible", timeout=10000)
        page.screenshot(path=str(ev_dir / "01-login-modal.png"), full_page=True)
        transcript.append({"step": "open-portal", "modal_visible": page.is_visible("#portalPinModal")})

        # 2. 切換至「申請註冊」分頁並提交新工程師註冊申請
        page.click("#tabBtnRegister")
        page.wait_for_selector("#registerForm", state="visible", timeout=5000)
        page.fill("#regUsernameInput", test_user)
        page.fill("#regDisplayNameInput", "Verify Engineer")
        page.fill("#regPasswordInput", test_pass)
        page.fill("#regConfirmPasswordInput", test_pass)
        page.fill("#regReasonInput", "端對端驗證測試帳號")
        page.click("#registerForm button[type='submit']")
        page.wait_for_function(
            "() => (document.querySelector('#authSuccessMsg')?.innerText || '').trim().length > 0",
            timeout=8000,
        )
        reg_msg = page.inner_text("#authSuccessMsg").strip()
        page.screenshot(path=str(ev_dir / "02-registered-pending.png"), full_page=True)
        transcript.append({"step": "register-pending", "message": reg_msg})

        # 3. 以 pending 帳號嘗試登入，驗證系統確實攔截
        page.click("#tabBtnLogin")
        page.wait_for_selector("#loginForm", state="visible", timeout=5000)
        page.fill("#usernameInput", test_user)
        page.fill("#passwordInput", test_pass)
        page.click("#loginForm button[type='submit']")
        page.wait_for_function(
            "() => (document.querySelector('#pinAuthError')?.innerText || '').trim().length > 0",
            timeout=8000,
        )
        denied_msg = page.inner_text("#pinAuthError").strip()
        page.screenshot(path=str(ev_dir / "03-pending-login-blocked.png"), full_page=True)
        transcript.append({"step": "pending-login-blocked", "error": denied_msg})

        # 4. 管理員 john 登入並開啟「帳號審核管理」核准該申請
        page.fill("#usernameInput", meta["admin_user"])
        page.fill("#passwordInput", meta["admin_password"])
        page.click("#loginForm button[type='submit']")
        page.wait_for_selector("#adminManageBtn", state="visible", timeout=10000)
        page.click("#adminManageBtn")
        page.wait_for_selector("#adminModal", state="visible", timeout=8000)
        page.wait_for_function(
            f"() => (document.querySelector('#adminContentArea')?.innerText || '').includes({json.dumps(test_user)})",
            timeout=8000,
        )
        page.screenshot(path=str(ev_dir / "04-admin-pending-list.png"), full_page=True)

        # 點擊該筆待審核使用者的核准按鈕（需接受 window.confirm 確認對話框並等待 /approve 回應）
        page.on("dialog", lambda dialog: dialog.accept())
        approve_btn = page.locator("#adminContentArea button", has_text="核准").first
        with page.expect_response(lambda r: "/api/admin/users/" in r.url and r.url.endswith("/approve") and r.status == 200, timeout=8000):
            approve_btn.click()
        page.wait_for_timeout(500)
        page.screenshot(path=str(ev_dir / "05-admin-approved.png"), full_page=True)
        transcript.append({"step": "admin-approved", "target_user": test_user})

        # 5. 使用全新的乾淨瀏覽器 Context，以剛獲核准的帳號登入
        user_ctx = browser.new_context(viewport={"width": 1280, "height": 860})
        user_page = user_ctx.new_page()
        user_page.goto(url, wait_until="networkidle")
        user_page.wait_for_selector("#loginForm", state="visible", timeout=10000)
        user_page.fill("#usernameInput", test_user)
        user_page.fill("#passwordInput", test_pass)
        user_page.click("#loginForm button[type='submit']")
        user_page.wait_for_selector("#portalPinModal", state="hidden", timeout=10000)
        user_page.wait_for_function(
            "() => (document.querySelector('#userProfileCard')?.innerText || '').trim().length > 0",
            timeout=8000,
        )
        profile_text = user_page.inner_text("#userProfileCard").strip()
        admin_btn_visible = user_page.is_visible("#adminManageBtn")
        user_page.screenshot(path=str(ev_dir / "06-user-logged-in.png"), full_page=True)
        transcript.append(
            {
                "step": "approved-user-login",
                "profile_text": profile_text,
                "admin_btn_visible_for_non_admin": admin_btn_visible,
            }
        )

        user_ctx.close()
        context.close()
        browser.close()

    # 6. 擷取 SQLite 副作用快照作為資料庫層級證據
    conn = sqlite3.connect(meta["db_path"])
    conn.row_factory = sqlite3.Row
    try:
        user_row = conn.execute(
            "SELECT user_id, username, display_name, role, status FROM users WHERE username = ?",
            (test_user,),
        ).fetchone()
        audit_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT action, actor_username, target_username, detail, created_at "
                "FROM auth_audit_logs ORDER BY log_id DESC LIMIT 5"
            ).fetchall()
        ]
    finally:
        conn.close()

    if not user_row or user_row["status"] != "approved":
        raise RuntimeError(f"資料庫副作用檢查失敗：帳號 {test_user} 狀態並非 approved（{dict(user_row) if user_row else None}）")

    if admin_btn_visible:
        raise RuntimeError("權限邊界檢查失敗：一般使用者不應看到管理員審核按鈕 #adminManageBtn")

    summary = {
        "feature": "auth-and-approval",
        "entry_point": "browser (#portalPinModal -> #registerForm -> #adminModal -> #loginForm)",
        "run_id": args.run_id,
        "passed": True,
        "transcript": transcript,
        "db_user": dict(user_row),
        "db_admin_audit_logs": audit_rows,
        "evidence_dir": str(ev_dir),
    }
    (ev_dir / "proof.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def cmd_cleanup(args: argparse.Namespace) -> int:
    """僅終止本次驗證啟動的 PID 並移除暫存運行目錄，絕對保留證據目錄"""
    rdir = _run_dir(args.run_id)
    meta_path = _instance_file(args.run_id)
    killed = False
    pid: Optional[int] = None

    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        pid = int(meta.get("pid", -1))
        if _is_pid_alive(pid):
            try:
                os.killpg(pid, signal.SIGTERM)
            except OSError:
                try:
                    os.kill(pid, signal.SIGTERM)
                except OSError:
                    pass
            for _ in range(20):
                if not _is_pid_alive(pid):
                    killed = True
                    break
                time.sleep(0.2)
            if _is_pid_alive(pid):
                try:
                    os.killpg(pid, signal.SIGKILL)
                    killed = True
                except OSError:
                    pass
        else:
            killed = True

    if rdir.exists():
        shutil.rmtree(rdir, ignore_errors=True)

    result = {
        "run_id": args.run_id,
        "pid": pid,
        "stopped": killed,
        "removed_runtime_dir": str(rdir),
        "evidence_preserved_at": str(DEFAULT_EVIDENCE_ROOT / args.run_id),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    """建立 CLI 參數解析器"""
    parser = argparse.ArgumentParser(description="IBM FlashSystem KB Verification Harness")
    sub = parser.add_subparsers(dest="command", required=True)

    p_serve = sub.add_parser("serve", help="（內部使用）以隔離 DB 啟動 uvicorn")
    p_serve.add_argument("--port", type=int, required=True)
    p_serve.add_argument("--db-path", type=str, required=True)
    p_serve.add_argument("--jwt-secret", type=str, required=True)
    p_serve.add_argument("--admin-user", type=str, default=DEFAULT_ADMIN_USER)
    p_serve.add_argument("--admin-password", type=str, default=DEFAULT_ADMIN_PASS)
    p_serve.set_defaults(func=cmd_serve)

    p_launch = sub.add_parser("launch", help="啟動獨立隔離驗證實例")
    p_launch.add_argument("--run-id", type=str, default="")
    p_launch.add_argument("--port", type=int, default=18888)
    p_launch.add_argument("--timeout", type=int, default=30)
    p_launch.add_argument("--admin-user", type=str, default=DEFAULT_ADMIN_USER)
    p_launch.add_argument("--admin-password", type=str, default=DEFAULT_ADMIN_PASS)
    p_launch.set_defaults(func=cmd_launch)

    p_doc = sub.add_parser("doctor", help="唯讀健檢指定驗證實例")
    p_doc.add_argument("--run-id", type=str, required=True)
    p_doc.set_defaults(func=cmd_doctor)

    p_db = sub.add_parser("db-inspect", help="唯讀查詢隔離 SQLite 資料庫")
    p_db.add_argument("--run-id", type=str, required=True)
    p_db.add_argument("--out", type=str, default="")
    p_db.set_defaults(func=cmd_db_inspect)

    p_auth = sub.add_parser("drive-auth", help="以真實瀏覽器端對端驗證註冊、審核與登入流程")
    p_auth.add_argument("--run-id", type=str, required=True)
    p_auth.add_argument("--test-username", type=str, default="verify_eng_01")
    p_auth.add_argument("--test-password", type=str, default="VerifyUser123!")
    p_auth.add_argument("--evidence-dir", type=str, default="")
    p_auth.set_defaults(func=cmd_drive_auth)

    p_clean = sub.add_parser("cleanup", help="終止指定驗證實例並清除暫存運行目錄（保留證據）")
    p_clean.add_argument("--run-id", type=str, required=True)
    p_clean.set_defaults(func=cmd_cleanup)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
