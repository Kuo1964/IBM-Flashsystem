# -*- coding: utf-8 -*-
"""
審核制安全使用者認證與 JWT 授權管理模組
支援：
1. PBKDF2-HMAC-SHA256 安全密碼加鹽雜湊
2. 註冊與登入分離：新同仁提交註冊申請後狀態為 pending，須經最高管理員 john 審核通過始可登入
3. JWT Token（7 天效期）結合 SQLite 即時狀態與 token_version 校驗（停權或改密碼立即失效）
4. 登入暴力破解防護（連續 5 次失敗鎖定 15 分鐘）
5. 完整管理員審核、停權、重設密碼、刪除與審計日誌紀錄
"""

import base64
import hashlib
import hmac
import json
import os
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import HTTPException, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

import config

DB_PATH: Path = config.BASE_DIR / "storage_audit.db"
JWT_SECRET_FILE: Path = config.BASE_DIR / ".jwt_secret"

PRIMARY_ADMIN_USERNAME: str = "john"
JWT_EXPIRE_SECONDS: int = 86400 * 7  # 7 天有效期
MIN_PASSWORD_LENGTH: int = 8
MAX_FAILED_LOGIN_ATTEMPTS: int = 5
LOCKOUT_DURATION_MINUTES: int = 15

VALID_STATUSES = ("pending", "approved", "rejected", "disabled")
TEST_ACCOUNT_USERNAMES = (
    "engineer_alice_99",
    "engineer_bob_88",
    "engineer_1788488105155",
    "engineer_1794444589931",
)

security = HTTPBearer(auto_error=False)


class AuthError(Exception):
    """認證與授權領域例外，攜帶對應 HTTP 狀態碼與使用者提示訊息"""

    def __init__(self, detail: str, status_code: int = 400) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def _load_or_create_jwt_secret() -> str:
    """
    載入 JWT 簽章密鑰：
    1. 優先讀取環境變數 JWT_SECRET
    2. 否則讀取或生成本機 .jwt_secret 檔案（權限 0600），避免 hardcoded 預設金鑰外洩
    """
    env_secret = os.getenv("JWT_SECRET", "").strip()
    if env_secret:
        return env_secret

    try:
        if JWT_SECRET_FILE.exists():
            stored = JWT_SECRET_FILE.read_text(encoding="utf-8").strip()
            if len(stored) >= 32:
                return stored
        generated = os.urandom(32).hex()
        JWT_SECRET_FILE.write_text(generated, encoding="utf-8")
        try:
            os.chmod(JWT_SECRET_FILE, 0o600)
        except OSError:
            pass
        return generated
    except OSError:
        # 極端唯讀環境降級為行程內隨機密鑰
        return os.urandom(32).hex()


JWT_SECRET: str = _load_or_create_jwt_secret()


def _utc_now() -> datetime:
    """取得目前 UTC 時間物件"""
    return datetime.now(timezone.utc)


def _utc_now_str() -> str:
    """取得標準 SQLite UTC 時間字串 (YYYY-MM-DD HH:MM:SS)"""
    return _utc_now().strftime("%Y-%m-%d %H:%M:%S")


def _parse_utc_str(ts_str: Optional[str]) -> Optional[datetime]:
    """將 SQLite 時間字串解析為 UTC datetime"""
    if not ts_str:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S.%f"):
        try:
            return datetime.strptime(ts_str, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _get_conn() -> sqlite3.Connection:
    """建立 SQLite 連線並啟用 Row 字典存取"""
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    return conn


def _is_primary_admin(username: str) -> bool:
    """檢查帳號是否為最高管理員 john"""
    return username.strip().lower() == PRIMARY_ADMIN_USERNAME


def _validate_password_strength(password: str) -> None:
    """檢核新密碼強度（至少 8 碼）"""
    if not password or len(password) < MIN_PASSWORD_LENGTH:
        raise AuthError(f"密碼長度至少須為 {MIN_PASSWORD_LENGTH} 個字元", status_code=400)


def _record_audit_log(
    conn: sqlite3.Connection,
    action: str,
    actor_username: str,
    target_username: str,
    detail: str = "",
) -> None:
    """寫入認證與審核審計日誌"""
    conn.execute(
        """
        INSERT INTO auth_audit_logs (action, actor_username, target_username, detail, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (action, actor_username, target_username, detail, _utc_now_str()),
    )


def init_auth_db() -> None:
    """初始化使用者與認證審計資料表，並自動平滑升級既有資料表欄位"""
    conn = _get_conn()
    c = conn.cursor()

    c.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'engineer',
            display_name TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            token_version INTEGER NOT NULL DEFAULT 1,
            apply_reason TEXT DEFAULT '',
            review_note TEXT DEFAULT '',
            reviewed_by TEXT DEFAULT '',
            reviewed_at TIMESTAMP,
            failed_login_attempts INTEGER NOT NULL DEFAULT 0,
            locked_until TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_login TIMESTAMP
        )
        """
    )

    # 檢查並補齊既有舊版資料庫缺少的欄位
    existing_cols = {row["name"] for row in c.execute("PRAGMA table_info(users)").fetchall()}
    migrations = [
        ("status", "TEXT NOT NULL DEFAULT 'approved'"),
        ("token_version", "INTEGER NOT NULL DEFAULT 1"),
        ("apply_reason", "TEXT DEFAULT ''"),
        ("review_note", "TEXT DEFAULT ''"),
        ("reviewed_by", "TEXT DEFAULT ''"),
        ("reviewed_at", "TIMESTAMP"),
        ("failed_login_attempts", "INTEGER NOT NULL DEFAULT 0"),
        ("locked_until", "TIMESTAMP"),
    ]
    for col_name, col_def in migrations:
        if col_name not in existing_cols:
            c.execute(f"ALTER TABLE users ADD COLUMN {col_name} {col_def}")

    c.execute(
        """
        CREATE TABLE IF NOT EXISTS auth_audit_logs (
            log_id INTEGER PRIMARY KEY AUTOINCREMENT,
            action TEXT NOT NULL,
            actor_username TEXT NOT NULL,
            target_username TEXT NOT NULL,
            detail TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )

    # 確保最高管理員 john 若存在則永遠具備 admin 與 approved 權限
    c.execute(
        """
        UPDATE users
        SET role = 'admin', status = 'approved'
        WHERE LOWER(username) = ?
        """,
        (PRIMARY_ADMIN_USERNAME,),
    )

    conn.commit()
    conn.close()


def migrate_existing_users(cleanup_test_accounts: bool = True) -> Dict[str, Any]:
    """
    執行一次性既有資料遷移：
    1. 升級資料庫結構
    2. 將 john 設為 admin / approved
    3. 將其餘既有實際人員設為 engineer / approved
    4. 清理 4 個自動化測試帳號及其相關 sessions 與 chat_audit_logs
    """
    init_auth_db()
    conn = _get_conn()
    c = conn.cursor()

    removed_accounts: List[str] = []
    if cleanup_test_accounts:
        placeholders = ",".join("?" for _ in TEST_ACCOUNT_USERNAMES)
        test_rows = c.execute(
            f"SELECT user_id, username FROM users WHERE username IN ({placeholders})",
            TEST_ACCOUNT_USERNAMES,
        ).fetchall()
        test_ids = [row["user_id"] for row in test_rows]
        removed_accounts = [row["username"] for row in test_rows]

        if test_ids:
            id_placeholders = ",".join("?" for _ in test_ids)
            tables = {
                row["name"]
                for row in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            if "chat_audit_logs" in tables:
                c.execute(f"DELETE FROM chat_audit_logs WHERE user_id IN ({id_placeholders})", test_ids)
            if "sessions" in tables:
                c.execute(f"DELETE FROM sessions WHERE user_id IN ({id_placeholders})", test_ids)
            c.execute(f"DELETE FROM users WHERE user_id IN ({id_placeholders})", test_ids)

            for uname in removed_accounts:
                _record_audit_log(conn, "cleanup_test_user", "system", uname, "系統升級清理自動化測試帳號")

    # 既有實際人員設為 approved，john 設為 admin
    c.execute(
        """
        UPDATE users
        SET role = 'admin', status = 'approved'
        WHERE LOWER(username) = ?
        """,
        (PRIMARY_ADMIN_USERNAME,),
    )
    c.execute(
        """
        UPDATE users
        SET role = 'engineer', status = 'approved'
        WHERE LOWER(username) != ? AND (status IS NULL OR status = '')
        """,
        (PRIMARY_ADMIN_USERNAME,),
    )
    _record_audit_log(
        conn,
        "system_migration",
        "system",
        PRIMARY_ADMIN_USERNAME,
        f"完成審核制登入升級，移除測試帳號 {len(removed_accounts)} 筆",
    )

    remaining = c.execute(
        "SELECT user_id, username, role, status FROM users ORDER BY user_id ASC"
    ).fetchall()
    conn.commit()
    conn.close()

    return {
        "removed_test_accounts": removed_accounts,
        "remaining_users": [dict(r) for r in remaining],
    }


def hash_password(password: str, salt: Optional[str] = None) -> str:
    """使用 PBKDF2-HMAC-SHA256 進行密碼加鹽雜湊"""
    if not salt:
        salt = base64.b64encode(os.urandom(16)).decode("utf-8")
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100000)
    hash_str = base64.b64encode(dk).decode("utf-8")
    return f"{salt}${hash_str}"


def verify_password(password: str, stored_hash: str) -> bool:
    """以常數時間比對驗證密碼雜湊"""
    try:
        parts = stored_hash.split("$")
        if len(parts) != 2:
            return False
        salt, _ = parts
        return hmac.compare_digest(hash_password(password, salt), stored_hash)
    except Exception:
        return False


def generate_jwt_token(payload: Dict[str, Any]) -> str:
    """生成 HMAC-SHA256 JWT Token（預設 7 天有效）"""
    header = {"alg": "HS256", "typ": "JWT"}
    body = payload.copy()
    now_ts = int(time.time())
    body["iat"] = now_ts
    body["exp"] = now_ts + JWT_EXPIRE_SECONDS

    h_b64 = base64.urlsafe_b64encode(json.dumps(header).encode()).decode().rstrip("=")
    p_b64 = base64.urlsafe_b64encode(json.dumps(body).encode()).decode().rstrip("=")
    signature = hmac.new(JWT_SECRET.encode(), f"{h_b64}.{p_b64}".encode(), hashlib.sha256).digest()
    s_b64 = base64.urlsafe_b64encode(signature).decode().rstrip("=")
    return f"{h_b64}.{p_b64}.{s_b64}"


def verify_jwt_token(token: str) -> Optional[Dict[str, Any]]:
    """驗證 JWT Token 簽名與過期時間（純密碼學層檢查）"""
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None
        h_b64, p_b64, s_b64 = parts
        expected_sig = hmac.new(JWT_SECRET.encode(), f"{h_b64}.{p_b64}".encode(), hashlib.sha256).digest()

        rem = len(s_b64) % 4
        if rem > 0:
            s_b64 += "=" * (4 - rem)
        actual_sig = base64.urlsafe_b64decode(s_b64.encode())

        if not hmac.compare_digest(expected_sig, actual_sig):
            return None

        rem_p = len(p_b64) % 4
        if rem_p > 0:
            p_b64 += "=" * (4 - rem_p)
        payload = json.loads(base64.urlsafe_b64decode(p_b64.encode()).decode())

        if payload.get("exp", 0) < time.time():
            return None
        return payload
    except Exception:
        return None


def verify_active_user(token: str) -> Optional[Dict[str, Any]]:
    """
    驗證 JWT 並即時查詢 SQLite 確認：
    1. 帳號仍存在
    2. 帳號狀態為 approved
    3. Token 內 token_version 與資料庫一致（停權或變更密碼立即踢下線）
    """
    payload = verify_jwt_token(token)
    if not payload or "user_id" not in payload:
        return None

    init_auth_db()
    conn = _get_conn()
    row = conn.execute(
        """
        SELECT user_id, username, role, display_name, status, token_version
        FROM users
        WHERE user_id = ?
        """,
        (payload["user_id"],),
    ).fetchone()
    conn.close()

    if not row:
        return None
    if row["status"] != "approved":
        return None
    if payload.get("token_version") != row["token_version"]:
        return None

    return {
        "user_id": row["user_id"],
        "username": row["username"],
        "role": row["role"],
        "display_name": row["display_name"] or row["username"],
        "status": row["status"],
        "token_version": row["token_version"],
    }


def _issue_user_token(user_row: Dict[str, Any]) -> str:
    """為已驗證之使用者簽發標準 JWT"""
    return generate_jwt_token(
        {
            "user_id": user_row["user_id"],
            "username": user_row["username"],
            "role": user_row["role"],
            "display_name": user_row.get("display_name") or user_row["username"],
            "token_version": user_row["token_version"],
        }
    )


def register_user(
    username: str,
    password: str,
    display_name: str = "",
    apply_reason: str = "",
) -> Dict[str, Any]:
    """
    新使用者送出註冊申請：
    - 強制密碼至少 8 碼
    - 新帳號預設狀態為 pending，須經管理員 john 審核通過後方可登入
    """
    init_auth_db()
    clean_username = username.strip()
    clean_display = (display_name or "").strip() or clean_username
    clean_reason = (apply_reason or "").strip()

    if not clean_username:
        raise AuthError("帳號名稱不可為空", status_code=400)
    if len(clean_username) > 40:
        raise AuthError("帳號名稱不可超過 40 個字元", status_code=400)
    _validate_password_strength(password)

    conn = _get_conn()
    c = conn.cursor()
    existing = c.execute(
        "SELECT user_id, status FROM users WHERE LOWER(username) = LOWER(?)",
        (clean_username,),
    ).fetchone()
    if existing:
        conn.close()
        if existing["status"] == "pending":
            raise AuthError("此帳號已送出申請，正等待管理員 john 審核中", status_code=409)
        if existing["status"] == "rejected":
            raise AuthError("此帳號的申請曾被拒絕，請聯繫管理員 john 處理", status_code=409)
        raise AuthError("此帳號名稱已被使用，請改用其他帳號或直接登入", status_code=409)

    p_hash = hash_password(password)
    is_admin = _is_primary_admin(clean_username)
    role = "admin" if is_admin else "engineer"
    status = "approved" if is_admin else "pending"

    c.execute(
        """
        INSERT INTO users (
            username, password_hash, role, display_name, status,
            token_version, apply_reason, created_at
        ) VALUES (?, ?, ?, ?, ?, 1, ?, ?)
        """,
        (clean_username, p_hash, role, clean_display, status, clean_reason, _utc_now_str()),
    )
    user_id = c.lastrowid
    _record_audit_log(
        conn,
        "register",
        clean_username,
        clean_username,
        f"提交註冊申請（顯示名稱：{clean_display}，理由：{clean_reason or '無'}）",
    )
    conn.commit()
    conn.close()

    return {
        "status": "pending" if not is_admin else "approved",
        "message": (
            "管理員帳號建立完成，可直接登入。"
            if is_admin
            else "註冊申請已送出！請等待管理員 john 審核通過後再登入。"
        ),
        "user": {
            "user_id": user_id,
            "username": clean_username,
            "display_name": clean_display,
            "role": role,
            "status": status,
        },
    }


def authenticate_user(username: str, password: str) -> Dict[str, Any]:
    """
    正式使用者登入：
    - 不再自動建立新帳號
    - 檢查暴力破解鎖定（連續 5 次失敗鎖定 15 分鐘）
    - 僅允許 status == 'approved' 之帳號取得 JWT Token
    """
    init_auth_db()
    clean_username = username.strip()
    if not clean_username or not password:
        raise AuthError("帳號與密碼不可為空", status_code=400)

    conn = _get_conn()
    c = conn.cursor()
    row = c.execute(
        """
        SELECT user_id, username, password_hash, role, display_name, status,
               token_version, review_note, failed_login_attempts, locked_until
        FROM users
        WHERE username = ?
        """,
        (clean_username,),
    ).fetchone()

    if not row:
        conn.close()
        raise AuthError("帳號不存在或尚未註冊，請先切換至「申請註冊」頁籤提交申請", status_code=401)

    # 1. 檢查是否處於鎖定期間
    locked_until_dt = _parse_utc_str(row["locked_until"])
    now = _utc_now()
    if locked_until_dt and locked_until_dt > now:
        remaining_minutes = max(1, int((locked_until_dt - now).total_seconds() // 60) + 1)
        conn.close()
        raise AuthError(
            f"此帳號因連續登入失敗已暫時鎖定，請約 {remaining_minutes} 分鐘後再試，或聯繫管理員 john",
            status_code=423,
        )

    # 2. 驗證密碼
    if not verify_password(password, row["password_hash"]):
        attempts = int(row["failed_login_attempts"] or 0) + 1
        if attempts >= MAX_FAILED_LOGIN_ATTEMPTS:
            lock_until = (now + timedelta(minutes=LOCKOUT_DURATION_MINUTES)).strftime("%Y-%m-%d %H:%M:%S")
            c.execute(
                "UPDATE users SET failed_login_attempts = ?, locked_until = ? WHERE user_id = ?",
                (attempts, lock_until, row["user_id"]),
            )
            _record_audit_log(
                conn,
                "login_locked",
                row["username"],
                row["username"],
                f"連續密碼錯誤達 {attempts} 次，鎖定 {LOCKOUT_DURATION_MINUTES} 分鐘",
            )
            conn.commit()
            conn.close()
            raise AuthError(
                f"密碼連續錯誤達 {MAX_FAILED_LOGIN_ATTEMPTS} 次，帳號已鎖定 {LOCKOUT_DURATION_MINUTES} 分鐘",
                status_code=423,
            )

        c.execute(
            "UPDATE users SET failed_login_attempts = ? WHERE user_id = ?",
            (attempts, row["user_id"]),
        )
        conn.commit()
        conn.close()
        left = MAX_FAILED_LOGIN_ATTEMPTS - attempts
        raise AuthError(f"密碼不正確（尚餘 {left} 次嘗試機會）", status_code=401)

    # 3. 密碼正確後檢查審核／帳號狀態
    status = row["status"]
    if status == "pending":
        conn.close()
        raise AuthError("您的帳號尚在等待管理員 john 審核，通過後即可登入", status_code=403)
    if status == "rejected":
        reason_text = f"（原因：{row['review_note']}）" if row["review_note"] else ""
        conn.close()
        raise AuthError(f"您的註冊申請未通過審核{reason_text}，請聯繫管理員 john", status_code=403)
    if status == "disabled":
        reason_text = f"（原因：{row['review_note']}）" if row["review_note"] else ""
        conn.close()
        raise AuthError(f"您的帳號已被管理員停權{reason_text}，請聯繫管理員 john", status_code=403)

    # 4. 登入成功：重設失敗次數與鎖定狀態，更新最後登入時間
    c.execute(
        """
        UPDATE users
        SET last_login = ?, failed_login_attempts = 0, locked_until = NULL
        WHERE user_id = ?
        """,
        (_utc_now_str(), row["user_id"]),
    )
    conn.commit()
    conn.close()

    user_info = {
        "user_id": row["user_id"],
        "username": row["username"],
        "role": row["role"],
        "display_name": row["display_name"] or row["username"],
        "status": row["status"],
        "token_version": row["token_version"],
    }
    token = _issue_user_token(user_info)

    return {
        "status": "success",
        "token": token,
        "user": user_info,
    }


def change_own_password(user_id: int, old_password: str, new_password: str) -> Dict[str, Any]:
    """已登入使用者自行修改密碼，並遞增 token_version 使舊裝置憑證失效"""
    init_auth_db()
    _validate_password_strength(new_password)
    if old_password == new_password:
        raise AuthError("新密碼不可與目前密碼相同", status_code=400)

    conn = _get_conn()
    c = conn.cursor()
    row = c.execute(
        """
        SELECT user_id, username, password_hash, role, display_name, status, token_version
        FROM users
        WHERE user_id = ?
        """,
        (user_id,),
    ).fetchone()

    if not row or row["status"] != "approved":
        conn.close()
        raise AuthError("帳號不存在或未啟用", status_code=403)

    if not verify_password(old_password, row["password_hash"]):
        conn.close()
        raise AuthError("目前密碼不正確", status_code=400)

    new_hash = hash_password(new_password)
    new_version = int(row["token_version"] or 1) + 1
    c.execute(
        """
        UPDATE users
        SET password_hash = ?, token_version = ?, failed_login_attempts = 0, locked_until = NULL
        WHERE user_id = ?
        """,
        (new_hash, new_version, user_id),
    )
    _record_audit_log(conn, "change_password", row["username"], row["username"], "使用者自行修改密碼")
    conn.commit()
    conn.close()

    user_info = {
        "user_id": row["user_id"],
        "username": row["username"],
        "role": row["role"],
        "display_name": row["display_name"] or row["username"],
        "status": row["status"],
        "token_version": new_version,
    }
    return {
        "status": "success",
        "message": "密碼已更新，其他裝置的舊登入憑證已立即失效",
        "token": _issue_user_token(user_info),
        "user": user_info,
    }


def list_users_for_admin() -> Dict[str, Any]:
    """管理員取得完整帳號列表與待審核統計"""
    init_auth_db()
    conn = _get_conn()
    c = conn.cursor()

    tables = {
        row["name"]
        for row in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    has_audit_tables = "sessions" in tables and "chat_audit_logs" in tables

    if has_audit_tables:
        rows = c.execute(
            """
            SELECT u.user_id, u.username, u.display_name, u.role, u.status,
                   u.apply_reason, u.review_note, u.reviewed_by, u.reviewed_at,
                   u.failed_login_attempts, u.locked_until, u.created_at, u.last_login,
                   (SELECT COUNT(*) FROM sessions s WHERE s.user_id = u.user_id) AS session_count,
                   (SELECT COUNT(*) FROM chat_audit_logs l WHERE l.user_id = u.user_id) AS query_count
            FROM users u
            ORDER BY
                CASE u.status
                    WHEN 'pending' THEN 0
                    WHEN 'approved' THEN 1
                    WHEN 'disabled' THEN 2
                    WHEN 'rejected' THEN 3
                    ELSE 4
                END,
                u.created_at DESC
            """
        ).fetchall()
    else:
        rows = c.execute(
            """
            SELECT user_id, username, display_name, role, status,
                   apply_reason, review_note, reviewed_by, reviewed_at,
                   failed_login_attempts, locked_until, created_at, last_login,
                   0 AS session_count, 0 AS query_count
            FROM users
            ORDER BY created_at DESC
            """
        ).fetchall()

    conn.close()

    users_list = []
    pending_count = 0
    for r in rows:
        item = dict(r)
        item["is_primary_admin"] = _is_primary_admin(item["username"])
        if item["status"] == "pending":
            pending_count += 1
        users_list.append(item)

    return {
        "status": "success",
        "pending_count": pending_count,
        "total_count": len(users_list),
        "users": users_list,
    }


def approve_user(target_user_id: int, actor_username: str, review_note: str = "") -> Dict[str, Any]:
    """管理員核准待審核或已拒絕之帳號"""
    init_auth_db()
    conn = _get_conn()
    c = conn.cursor()
    row = c.execute("SELECT user_id, username, status FROM users WHERE user_id = ?", (target_user_id,)).fetchone()
    if not row:
        conn.close()
        raise AuthError("找不到指定的使用者帳號", status_code=404)

    c.execute(
        """
        UPDATE users
        SET status = 'approved', review_note = ?, reviewed_by = ?, reviewed_at = ?,
            failed_login_attempts = 0, locked_until = NULL
        WHERE user_id = ?
        """,
        (review_note.strip(), actor_username, _utc_now_str(), target_user_id),
    )
    _record_audit_log(
        conn,
        "approve",
        actor_username,
        row["username"],
        f"核准帳號（原狀態：{row['status']}，備註：{review_note.strip() or '無'}）",
    )
    conn.commit()
    conn.close()
    return {"status": "success", "message": f"已核准帳號 {row['username']}"}


def reject_user(target_user_id: int, actor_username: str, review_note: str = "") -> Dict[str, Any]:
    """管理員拒絕新註冊申請（保留紀錄與審計日誌）"""
    init_auth_db()
    conn = _get_conn()
    c = conn.cursor()
    row = c.execute(
        "SELECT user_id, username, status, token_version FROM users WHERE user_id = ?",
        (target_user_id,),
    ).fetchone()
    if not row:
        conn.close()
        raise AuthError("找不到指定的使用者帳號", status_code=404)
    if _is_primary_admin(row["username"]):
        conn.close()
        raise AuthError("最高管理員 john 不可被拒絕或停權", status_code=400)

    new_version = int(row["token_version"] or 1) + 1
    c.execute(
        """
        UPDATE users
        SET status = 'rejected', review_note = ?, reviewed_by = ?, reviewed_at = ?,
            token_version = ?
        WHERE user_id = ?
        """,
        (review_note.strip(), actor_username, _utc_now_str(), new_version, target_user_id),
    )
    _record_audit_log(
        conn,
        "reject",
        actor_username,
        row["username"],
        f"拒絕申請（理由：{review_note.strip() or '未填寫'}）",
    )
    conn.commit()
    conn.close()
    return {"status": "success", "message": f"已拒絕帳號 {row['username']} 的申請"}


def set_user_status(
    target_user_id: int,
    new_status: str,
    actor_username: str,
    review_note: str = "",
) -> Dict[str, Any]:
    """管理員停權（disabled）或恢復啟用（approved）既有帳號"""
    if new_status not in ("approved", "disabled"):
        raise AuthError("僅支援切換為 'approved'（啟用）或 'disabled'（停權）", status_code=400)

    init_auth_db()
    conn = _get_conn()
    c = conn.cursor()
    row = c.execute(
        "SELECT user_id, username, status, token_version FROM users WHERE user_id = ?",
        (target_user_id,),
    ).fetchone()
    if not row:
        conn.close()
        raise AuthError("找不到指定的使用者帳號", status_code=404)
    if _is_primary_admin(row["username"]):
        conn.close()
        raise AuthError("最高管理員 john 受到保護，不可變更狀態或停權", status_code=400)

    new_version = int(row["token_version"] or 1) + 1
    c.execute(
        """
        UPDATE users
        SET status = ?, review_note = ?, reviewed_by = ?, reviewed_at = ?,
            token_version = ?, failed_login_attempts = 0, locked_until = NULL
        WHERE user_id = ?
        """,
        (new_status, review_note.strip(), actor_username, _utc_now_str(), new_version, target_user_id),
    )
    action = "disable" if new_status == "disabled" else "enable"
    action_label = "停權" if new_status == "disabled" else "恢復啟用"
    _record_audit_log(
        conn,
        action,
        actor_username,
        row["username"],
        f"{action_label}帳號（備註：{review_note.strip() or '無'}）",
    )
    conn.commit()
    conn.close()
    return {"status": "success", "message": f"已將帳號 {row['username']} {action_label}"}


def admin_reset_password(target_user_id: int, new_password: str, actor_username: str) -> Dict[str, Any]:
    """管理員重設指定帳號密碼，並遞增 token_version 強制踢出既有登入憑證"""
    init_auth_db()
    _validate_password_strength(new_password)

    conn = _get_conn()
    c = conn.cursor()
    row = c.execute(
        "SELECT user_id, username, token_version FROM users WHERE user_id = ?",
        (target_user_id,),
    ).fetchone()
    if not row:
        conn.close()
        raise AuthError("找不到指定的使用者帳號", status_code=404)

    new_hash = hash_password(new_password)
    new_version = int(row["token_version"] or 1) + 1
    c.execute(
        """
        UPDATE users
        SET password_hash = ?, token_version = ?, failed_login_attempts = 0, locked_until = NULL
        WHERE user_id = ?
        """,
        (new_hash, new_version, target_user_id),
    )
    _record_audit_log(
        conn,
        "reset_password",
        actor_username,
        row["username"],
        "管理員重設密碼並使既有憑證失效",
    )
    conn.commit()
    conn.close()
    return {"status": "success", "message": f"已重設 {row['username']} 的密碼，舊登入憑證已失效"}


def delete_user(target_user_id: int, actor_username: str) -> Dict[str, Any]:
    """管理員刪除指定帳號（例如刪除被拒絕紀錄讓對方重新申請），保護 john 不可刪除"""
    init_auth_db()
    conn = _get_conn()
    c = conn.cursor()
    row = c.execute("SELECT user_id, username FROM users WHERE user_id = ?", (target_user_id,)).fetchone()
    if not row:
        conn.close()
        raise AuthError("找不到指定的使用者帳號", status_code=404)
    if _is_primary_admin(row["username"]):
        conn.close()
        raise AuthError("最高管理員 john 受到保護，不可刪除", status_code=400)

    tables = {
        r["name"]
        for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    if "chat_audit_logs" in tables:
        c.execute("DELETE FROM chat_audit_logs WHERE user_id = ?", (target_user_id,))
    if "sessions" in tables:
        c.execute("DELETE FROM sessions WHERE user_id = ?", (target_user_id,))
    c.execute("DELETE FROM users WHERE user_id = ?", (target_user_id,))
    _record_audit_log(conn, "delete_user", actor_username, row["username"], "管理員刪除帳號")
    conn.commit()
    conn.close()
    return {"status": "success", "message": f"已刪除帳號 {row['username']}"}


def list_auth_audit_logs(limit: int = 100) -> List[Dict[str, Any]]:
    """取得最近帳號審核與安全審計日誌"""
    init_auth_db()
    conn = _get_conn()
    rows = conn.execute(
        """
        SELECT log_id, action, actor_username, target_username, detail, created_at
        FROM auth_audit_logs
        ORDER BY log_id DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


async def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Security(security),
) -> Dict[str, Any]:
    """FastAPI 依賴注入：驗證 Token 與即時帳號狀態"""
    if not credentials:
        raise HTTPException(status_code=401, detail="未提供身份驗證憑證")
    user = verify_active_user(credentials.credentials)
    if not user:
        raise HTTPException(status_code=401, detail="身份憑證無效、已過期或帳號已停用")
    return user
