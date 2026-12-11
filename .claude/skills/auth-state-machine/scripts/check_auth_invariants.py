#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
IBM FlashSystem Knowledge Base — auth.py 審核制授權狀態機有界形式驗證器

使用確定性 BFS（廣度優先搜尋）搭配 Canonical State 去重，直接在隔離 SQLite 資料庫上
呼叫真實的 auth.py 函式，窮舉所有可達狀態與動作交錯順序（預設最大深度 6），
驗證 6 條核心安全不變量；一旦發現違反，立即輸出最短反例路徑。
"""

from __future__ import annotations

import argparse
import json
import secrets
import shutil
import sqlite3
import sys
import tempfile
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Set, Tuple

REPO_ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO_ROOT))

import auth  # noqa: E402

PASSWORDS: Tuple[str, ...] = ("AlphaPass123!", "BravoPass456!", "CharliePass789!")
WRONG_PASSWORD: str = "WrongPassword999!"
ADMIN_USER: str = "john"
ADMIN_PASS: str = "JohnAdminPass123!"
TARGET_USER: str = "alice"
TARGET_USER_UPPER: str = "Alice"


@dataclass(frozen=True)
class IssuedTokenRecord:
    """追蹤驗證過程中簽發過的 JWT 及其是否已被撤銷"""

    token: str
    user_id: int
    token_version: int
    revoked: bool


@dataclass
class ExplorerState:
    """BFS 探索節點：以 SQLite 位元組快照保存完整真實資料庫狀態"""

    db_bytes: bytes
    pwd_index: int
    tokens: Tuple[IssuedTokenRecord, ...]
    last_version_by_uid: Tuple[Tuple[int, int], ...]
    trace: Tuple[str, ...] = field(default_factory=tuple)


class InvariantViolation(Exception):
    """安全不變量遭違反時拋出，攜帶最短反例路徑與細節"""

    def __init__(self, invariant: str, detail: str, trace: Tuple[str, ...]) -> None:
        super().__init__(f"[{invariant}] {detail}")
        self.invariant = invariant
        self.detail = detail
        self.trace = trace


def _write_db_snapshot(db_path: Path, db_bytes: bytes) -> None:
    """將 SQLite 快照還原至隔離測試檔案"""
    db_path.write_bytes(db_bytes)


def _read_db_snapshot(db_path: Path) -> bytes:
    """讀取隔離測試 SQLite 檔案為位元組快照"""
    return db_path.read_bytes()


def _query_all_users(db_path: Path) -> List[Dict[str, Any]]:
    """唯讀查詢目前隔離資料庫內所有使用者"""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT user_id, username, role, status, token_version, failed_login_attempts, locked_until "
            "FROM users ORDER BY user_id"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _find_user(users: List[Dict[str, Any]], username_lower: str) -> Optional[Dict[str, Any]]:
    """依不分大小寫帳號名查詢使用者列"""
    for u in users:
        if str(u["username"]).lower() == username_lower:
            return u
    return None


def _is_locked_row(user: Dict[str, Any]) -> bool:
    """判斷資料庫中的使用者列目前是否處於鎖定期間"""
    locked_until = auth._parse_utc_str(user.get("locked_until"))
    return bool(locked_until and locked_until > auth._utc_now())


def _canonical_key(
    users: List[Dict[str, Any]],
    pwd_index: int,
    tokens: Tuple[IssuedTokenRecord, ...],
) -> Tuple[Any, ...]:
    """
    將真實系統狀態壓縮為不遺失安全語意的等價鍵（Canonical Key），
    使 BFS 能在數秒內窮舉所有可達狀態結構。
    """
    alice = _find_user(users, TARGET_USER)
    if not alice:
        alice_sig: Tuple[Any, ...] = ("absent",)
    else:
        alice_sig = (
            "present",
            alice["status"],
            min(int(alice["failed_login_attempts"] or 0), auth.MAX_FAILED_LOGIN_ATTEMPTS),
            _is_locked_row(alice),
            bool(any(not t.revoked and t.user_id == alice["user_id"] and t.token_version == alice["token_version"] for t in tokens)),
            bool(any(t.revoked for t in tokens)),
        )
    john = _find_user(users, ADMIN_USER)
    john_sig = ("present", john["role"], john["status"]) if john else ("absent",)
    return (john_sig, alice_sig, pwd_index % len(PASSWORDS))


def _check_all_invariants(
    db_path: Path,
    state: ExplorerState,
) -> None:
    """針對當前真實資料庫狀態與歷史簽發憑證檢查全部 6 條安全不變量"""
    users = _query_all_users(db_path)

    # 1. Inv_PrimaryAdminProtected: 最高管理員 john 永遠存在、role=admin、status=approved
    john = _find_user(users, ADMIN_USER)
    if not john or john["role"] != "admin" or john["status"] != "approved":
        raise InvariantViolation(
            "Inv_PrimaryAdminProtected",
            f"最高管理員 john 遭到破壞：{john}",
            state.trace,
        )

    # 2. Inv_CaseInsensitiveUniqueUsername: 資料庫不得存在不分大小寫重複帳號
    lowered = [str(u["username"]).lower() for u in users]
    if len(lowered) != len(set(lowered)):
        raise InvariantViolation(
            "Inv_CaseInsensitiveUniqueUsername",
            f"偵測到重複（不分大小寫）帳號：{lowered}",
            state.trace,
        )

    # 3. Inv_TokenVersionMonotonic: 同一 user_id 的 token_version 不可倒退
    prev_versions = dict(state.last_version_by_uid)
    for u in users:
        uid = int(u["user_id"])
        ver = int(u["token_version"])
        if uid in prev_versions and ver < prev_versions[uid]:
            raise InvariantViolation(
                "Inv_TokenVersionMonotonic",
                f"user_id={uid} 的 token_version 由 {prev_versions[uid]} 倒退為 {ver}",
                state.trace,
            )

    # 4. Inv_NonApprovedNeverActive & 5. Inv_RevokedTokenNeverResurrects
    alice = _find_user(users, TARGET_USER)
    alice_approved = bool(alice and alice["status"] == "approved")

    for rec in state.tokens:
        verified = auth.verify_active_user(rec.token)
        if rec.revoked and verified is not None:
            raise InvariantViolation(
                "Inv_RevokedTokenNeverResurrects",
                f"已撤銷的舊 JWT（uid={rec.user_id}, ver={rec.token_version}）被 verify_active_user 重新接受！",
                state.trace,
            )
        if not alice_approved and verified is not None:
            raise InvariantViolation(
                "Inv_NonApprovedNeverActive",
                f"非核准狀態帳號（alice={alice}）的 JWT 竟通過 verify_active_user！",
                state.trace,
            )

    # 6. Inv_LockoutBlocksLogin: 若處於鎖定期間，即使輸入正確密碼也必須回傳 HTTP 423
    if alice and _is_locked_row(alice):
        current_pwd = PASSWORDS[state.pwd_index % len(PASSWORDS)]
        before_bytes = _read_db_snapshot(db_path)
        try:
            auth.authenticate_user(TARGET_USER, current_pwd)
            raise InvariantViolation(
                "Inv_LockoutBlocksLogin",
                "帳號處於鎖定期間卻仍允許以正確密碼登入成功！",
                state.trace,
            )
        except auth.AuthError as ae:
            if ae.status_code != 423:
                raise InvariantViolation(
                    "Inv_LockoutBlocksLogin",
                    f"鎖定期間預期回傳 HTTP 423，實際回傳 {ae.status_code}（{ae.detail}）",
                    state.trace,
                )
        finally:
            _write_db_snapshot(db_path, before_bytes)


def _mark_all_revoked(tokens: Tuple[IssuedTokenRecord, ...]) -> Tuple[IssuedTokenRecord, ...]:
    """將目前所有已簽發憑證標記為必須永久失效"""
    return tuple(
        IssuedTokenRecord(t.token, t.user_id, t.token_version, True)
        for t in tokens
    )


def _update_version_map(
    prev: Tuple[Tuple[int, int], ...],
    users: List[Dict[str, Any]],
) -> Tuple[Tuple[int, int], ...]:
    """更新已知各 user_id 的最高 token_version"""
    merged = dict(prev)
    for u in users:
        uid = int(u["user_id"])
        ver = int(u["token_version"])
        merged[uid] = max(merged.get(uid, ver), ver)
    return tuple(sorted(merged.items()))


def run_model_check(max_depth: int = 6) -> Dict[str, Any]:
    """執行有界 BFS 狀態機驗證，回傳統計結果或拋出 InvariantViolation"""
    started = time.perf_counter()
    tmpdir = Path(tempfile.mkdtemp(prefix="auth-formal-verify-"))
    db_path = tmpdir / "formal_auth.db"

    orig_db_path = auth.DB_PATH
    orig_jwt_secret = auth.JWT_SECRET
    auth.DB_PATH = db_path
    auth.JWT_SECRET = secrets.token_hex(32)

    try:
        auth.init_auth_db()
        auth.register_user(ADMIN_USER, ADMIN_PASS, display_name="Primary Admin")
        init_users = _query_all_users(db_path)
        init_state = ExplorerState(
            db_bytes=_read_db_snapshot(db_path),
            pwd_index=0,
            tokens=(),
            last_version_by_uid=_update_version_map((), init_users),
            trace=("init(seed john)",),
        )
        _check_all_invariants(db_path, init_state)

        visited: Set[Tuple[Any, ...]] = {_canonical_key(init_users, init_state.pwd_index, init_state.tokens)}
        queue: Deque[Tuple[ExplorerState, int]] = deque([(init_state, 0)])
        transitions_executed = 0

        while queue:
            state, depth = queue.popleft()
            if depth >= max_depth:
                continue

            _write_db_snapshot(db_path, state.db_bytes)
            users_now = _query_all_users(db_path)
            alice = _find_user(users_now, TARGET_USER)
            john = _find_user(users_now, ADMIN_USER)
            assert john is not None

            # 列出當前狀態下所有可嘗試的真實 auth.py 動作
            actions: List[str] = [
                "register_alice",
                "register_Alice_case_conflict",
                "login_correct",
                "login_wrong_until_lock",
                "attack_john_reject",
                "attack_john_disable",
                "attack_john_delete",
            ]
            if alice is not None:
                actions.extend(
                    [
                        "approve_alice",
                        "reject_alice",
                        "disable_alice",
                        "enable_alice",
                        "change_own_password",
                        "admin_reset_password",
                        "delete_alice",
                    ]
                )

            for action in actions:
                _write_db_snapshot(db_path, state.db_bytes)
                transitions_executed += 1

                cur_pwd = PASSWORDS[state.pwd_index % len(PASSWORDS)]
                next_pwd_idx = (state.pwd_index + 1) % len(PASSWORDS)
                next_pwd = PASSWORDS[next_pwd_idx]

                new_pwd_idx = state.pwd_index
                new_tokens = state.tokens
                step_label = action

                try:
                    if action == "register_alice":
                        res = auth.register_user(TARGET_USER, cur_pwd, display_name="Alice")
                        step_label = f"register_user('alice') -> {res['status']}"
                    elif action == "register_Alice_case_conflict":
                        res = auth.register_user(TARGET_USER_UPPER, cur_pwd, display_name="AliceUpper")
                        step_label = f"register_user('Alice') -> {res['status']}"
                    elif action == "login_correct":
                        res = auth.authenticate_user(TARGET_USER, cur_pwd)
                        u = res["user"]
                        # 若此時帳號非 approved 卻成功登入，會立刻被不變量攔截
                        new_tokens = state.tokens + (
                            IssuedTokenRecord(
                                token=res["token"],
                                user_id=int(u["user_id"]),
                                token_version=int(u["token_version"]),
                                revoked=False,
                            ),
                        )
                        step_label = f"authenticate_user('alice', ok) -> token(v{u['token_version']})"
                    elif action == "login_wrong_until_lock":
                        # 嘗試錯誤密碼直到觸發鎖定（或帳號不存在即停止）
                        last_code = 0
                        for _ in range(auth.MAX_FAILED_LOGIN_ATTEMPTS):
                            try:
                                auth.authenticate_user(TARGET_USER, WRONG_PASSWORD)
                            except auth.AuthError as ae:
                                last_code = ae.status_code
                                if ae.status_code == 423 or "不存在" in ae.detail:
                                    break
                        step_label = f"authenticate_user('alice', wrong x5) -> HTTP {last_code}"
                    elif action == "approve_alice":
                        assert alice is not None
                        auth.approve_user(int(alice["user_id"]), ADMIN_USER, "formal-approve")
                        step_label = f"approve_user(uid={alice['user_id']})"
                    elif action == "reject_alice":
                        assert alice is not None
                        auth.reject_user(int(alice["user_id"]), ADMIN_USER, "formal-reject")
                        new_tokens = _mark_all_revoked(state.tokens)
                        step_label = f"reject_user(uid={alice['user_id']})"
                    elif action == "disable_alice":
                        assert alice is not None
                        auth.set_user_status(int(alice["user_id"]), "disabled", ADMIN_USER, "formal-disable")
                        new_tokens = _mark_all_revoked(state.tokens)
                        step_label = f"set_user_status(uid={alice['user_id']}, 'disabled')"
                    elif action == "enable_alice":
                        assert alice is not None
                        auth.set_user_status(int(alice["user_id"]), "approved", ADMIN_USER, "formal-enable")
                        # set_user_status('approved') 也會遞增 token_version，既有舊 token 皆已失效
                        new_tokens = _mark_all_revoked(state.tokens)
                        step_label = f"set_user_status(uid={alice['user_id']}, 'approved')"
                    elif action == "change_own_password":
                        assert alice is not None
                        res = auth.change_own_password(int(alice["user_id"]), cur_pwd, next_pwd)
                        revoked_old = _mark_all_revoked(state.tokens)
                        u = res["user"]
                        new_tokens = revoked_old + (
                            IssuedTokenRecord(
                                token=res["token"],
                                user_id=int(u["user_id"]),
                                token_version=int(u["token_version"]),
                                revoked=False,
                            ),
                        )
                        new_pwd_idx = next_pwd_idx
                        step_label = f"change_own_password(uid={alice['user_id']}) -> token(v{u['token_version']})"
                    elif action == "admin_reset_password":
                        assert alice is not None
                        auth.admin_reset_password(int(alice["user_id"]), next_pwd, ADMIN_USER)
                        new_tokens = _mark_all_revoked(state.tokens)
                        new_pwd_idx = next_pwd_idx
                        step_label = f"admin_reset_password(uid={alice['user_id']})"
                    elif action == "delete_alice":
                        assert alice is not None
                        auth.delete_user(int(alice["user_id"]), ADMIN_USER)
                        new_tokens = _mark_all_revoked(state.tokens)
                        step_label = f"delete_user(uid={alice['user_id']})"
                    elif action == "attack_john_reject":
                        auth.reject_user(int(john["user_id"]), ADMIN_USER, "attack")
                        step_label = "reject_user(john) [UNEXPECTED SUCCESS]"
                    elif action == "attack_john_disable":
                        auth.set_user_status(int(john["user_id"]), "disabled", ADMIN_USER, "attack")
                        step_label = "set_user_status(john, 'disabled') [UNEXPECTED SUCCESS]"
                    elif action == "attack_john_delete":
                        auth.delete_user(int(john["user_id"]), ADMIN_USER)
                        step_label = "delete_user(john) [UNEXPECTED SUCCESS]"
                except auth.AuthError as ae:
                    step_label = f"{action} -> AuthError({ae.status_code})"

                after_users = _query_all_users(db_path)
                # 檢查撤銷動作是否嚴格遞增 token_version（若該帳號仍存在且操作成功）
                if (
                    alice is not None
                    and action in ("reject_alice", "disable_alice", "change_own_password", "admin_reset_password")
                    and "AuthError" not in step_label
                ):
                    after_alice = _find_user(after_users, TARGET_USER)
                    if after_alice and int(after_alice["token_version"]) <= int(alice["token_version"]):
                        raise InvariantViolation(
                            "Inv_TokenVersionMonotonic",
                            f"撤銷動作 {action} 未嚴格遞增 token_version（前={alice['token_version']}，後={after_alice['token_version']}）",
                            state.trace + (step_label,),
                        )

                next_state = ExplorerState(
                    db_bytes=_read_db_snapshot(db_path),
                    pwd_index=new_pwd_idx,
                    tokens=new_tokens,
                    last_version_by_uid=_update_version_map(state.last_version_by_uid, after_users),
                    trace=state.trace + (step_label,),
                )
                _check_all_invariants(db_path, next_state)

                key = _canonical_key(after_users, next_state.pwd_index, next_state.tokens)
                if key not in visited:
                    visited.add(key)
                    queue.append((next_state, depth + 1))

        elapsed = round(time.perf_counter() - started, 2)
        return {
            "passed": True,
            "max_depth": max_depth,
            "unique_canonical_states": len(visited),
            "transitions_checked": transitions_executed,
            "elapsed_seconds": elapsed,
            "invariants_verified": [
                "Inv_PrimaryAdminProtected",
                "Inv_NonApprovedNeverActive",
                "Inv_RevokedTokenNeverResurrects",
                "Inv_LockoutBlocksLogin",
                "Inv_TokenVersionMonotonic",
                "Inv_CaseInsensitiveUniqueUsername",
            ],
        }
    finally:
        auth.DB_PATH = orig_db_path
        auth.JWT_SECRET = orig_jwt_secret
        shutil.rmtree(tmpdir, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Bounded formal state-machine checker for auth.py")
    parser.add_argument("--max-depth", type=int, default=6, help="BFS 最大探索深度（預設 6）")
    args = parser.parse_args()

    try:
        report = run_model_check(max_depth=args.max_depth)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    except InvariantViolation as iv:
        failure = {
            "passed": False,
            "violated_invariant": iv.invariant,
            "detail": iv.detail,
            "shortest_counterexample_trace": list(iv.trace),
        }
        print(json.dumps(failure, ensure_ascii=False, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
