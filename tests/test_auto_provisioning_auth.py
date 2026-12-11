# -*- coding: utf-8 -*-
"""
審核制安全登入、管理員（john）權限控制與即時憑證失效完整單元與 API 整合測試
使用獨立暫存 SQLite，絕不汙染正式 storage_audit.db
"""

import sys
import tempfile
import unittest
from pathlib import Path
from typing import Dict

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))

import audit_logger
import auth
from web_app import app


class TestApprovalBasedAuth(unittest.TestCase):
    """測試審核制登入、管理員審核流程、暴力破解鎖定與權限邊界"""

    def setUp(self) -> None:
        """建立隔離的暫存資料庫並初始化最高管理員 john"""
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_auth_db = auth.DB_PATH
        self._orig_audit_db = audit_logger.DB_PATH

        temp_db = Path(self._tmpdir.name) / "test_storage_audit.db"
        auth.DB_PATH = temp_db
        audit_logger.DB_PATH = temp_db
        auth.init_auth_db()
        audit_logger.init_audit_db()

        self.client = TestClient(app)

        # 建立最高管理員 john（自動為 admin + approved）
        res = self.client.post(
            "/api/auth/register",
            json={
                "username": "john",
                "password": "JohnAdminPassword123!",
                "display_name": "John Kuo",
            },
        )
        self.assertEqual(res.status_code, 200)
        login_res = self.client.post(
            "/api/auth/login",
            json={"username": "john", "password": "JohnAdminPassword123!"},
        )
        self.assertEqual(login_res.status_code, 200)
        self.admin_token: str = login_res.json()["token"]
        self.admin_user_id: int = login_res.json()["user"]["user_id"]
        self.admin_headers: Dict[str, str] = {"Authorization": f"Bearer {self.admin_token}"}

    def tearDown(self) -> None:
        """還原資料庫路徑並清理暫存目錄"""
        auth.DB_PATH = self._orig_auth_db
        audit_logger.DB_PATH = self._orig_audit_db
        self._tmpdir.cleanup()

    def test_01_register_pending_and_admin_approve_flow(self) -> None:
        """新使用者註冊為 pending -> 無法登入 -> john 核准後可登入並存取個人會話"""
        # 密碼過短被拒
        short_res = self.client.post(
            "/api/auth/register",
            json={"username": "alice", "password": "1234567"},
        )
        self.assertEqual(short_res.status_code, 400)

        # 正常註冊申請
        reg_res = self.client.post(
            "/api/auth/register",
            json={
                "username": "alice",
                "password": "AlicePassword123!",
                "display_name": "Alice Chen",
                "apply_reason": "儲存維運團隊新進工程師",
            },
        )
        self.assertEqual(reg_res.status_code, 200)
        self.assertEqual(reg_res.json()["status"], "pending")
        alice_id = reg_res.json()["user"]["user_id"]

        # 審核前無法登入
        denied_login = self.client.post(
            "/api/auth/login",
            json={"username": "alice", "password": "AlicePassword123!"},
        )
        self.assertEqual(denied_login.status_code, 403)
        self.assertIn("審核", denied_login.json()["detail"])

        # john 查看待審核清單並核准
        list_res = self.client.get("/api/admin/users", headers=self.admin_headers)
        self.assertEqual(list_res.status_code, 200)
        self.assertEqual(list_res.json()["pending_count"], 1)

        approve_res = self.client.post(
            f"/api/admin/users/{alice_id}/approve",
            json={"review_note": "已確認部門身分"},
            headers=self.admin_headers,
        )
        self.assertEqual(approve_res.status_code, 200)

        # 核准後成功登入並可呼叫 /api/auth/me 與 /api/sessions
        ok_login = self.client.post(
            "/api/auth/login",
            json={"username": "alice", "password": "AlicePassword123!"},
        )
        self.assertEqual(ok_login.status_code, 200)
        alice_token = ok_login.json()["token"]
        alice_headers = {"Authorization": f"Bearer {alice_token}"}

        me_res = self.client.get("/api/auth/me", headers=alice_headers)
        self.assertEqual(me_res.status_code, 200)
        self.assertEqual(me_res.json()["user"]["username"], "alice")

        # 驗證 JWT 效期為 7 天
        payload = auth.verify_jwt_token(alice_token)
        self.assertIsNotNone(payload)
        self.assertEqual(payload["exp"] - payload["iat"], 86400 * 7)

    def test_02_reject_reapprove_and_delete_flow(self) -> None:
        """測試拒絕保留紀錄與理由，並允許 john 事後核准或刪除"""
        reg_res = self.client.post(
            "/api/auth/register",
            json={"username": "bob", "password": "BobPassword123!"},
        )
        bob_id = reg_res.json()["user"]["user_id"]

        rej_res = self.client.post(
            f"/api/admin/users/{bob_id}/reject",
            json={"review_note": "非本專案成員"},
            headers=self.admin_headers,
        )
        self.assertEqual(rej_res.status_code, 200)

        login_res = self.client.post(
            "/api/auth/login",
            json={"username": "bob", "password": "BobPassword123!"},
        )
        self.assertEqual(login_res.status_code, 403)
        self.assertIn("非本專案成員", login_res.json()["detail"])

        # john 刪除該拒絕紀錄後，bob 可重新申請
        del_res = self.client.delete(f"/api/admin/users/{bob_id}", headers=self.admin_headers)
        self.assertEqual(del_res.status_code, 200)

        rereg_res = self.client.post(
            "/api/auth/register",
            json={"username": "bob", "password": "BobPassword123!"},
        )
        self.assertEqual(rereg_res.status_code, 200)

    def test_03_immediate_token_revocation_on_disable_and_reset(self) -> None:
        """停權或重設密碼後，既有 JWT 必須立即失效（401）"""
        reg_res = self.client.post(
            "/api/auth/register",
            json={"username": "charlie", "password": "CharliePassword1!"},
        )
        cid = reg_res.json()["user"]["user_id"]
        self.client.post(f"/api/admin/users/{cid}/approve", json={}, headers=self.admin_headers)

        login_res = self.client.post(
            "/api/auth/login",
            json={"username": "charlie", "password": "CharliePassword1!"},
        )
        old_headers = {"Authorization": f"Bearer {login_res.json()['token']}"}
        self.assertEqual(self.client.get("/api/auth/me", headers=old_headers).status_code, 200)

        # john 停權 charlie -> 舊 Token 立刻 401
        dis_res = self.client.post(
            f"/api/admin/users/{cid}/status",
            json={"status": "disabled", "review_note": "離職停權"},
            headers=self.admin_headers,
        )
        self.assertEqual(dis_res.status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me", headers=old_headers).status_code, 401)

        # 恢復啟用後重新登入，再由 john 重設密碼 -> 舊 Token 亦須立即 401
        self.client.post(
            f"/api/admin/users/{cid}/status",
            json={"status": "approved"},
            headers=self.admin_headers,
        )
        login2 = self.client.post(
            "/api/auth/login",
            json={"username": "charlie", "password": "CharliePassword1!"},
        )
        token2_headers = {"Authorization": f"Bearer {login2.json()['token']}"}
        self.assertEqual(self.client.get("/api/auth/me", headers=token2_headers).status_code, 200)

        reset_res = self.client.post(
            f"/api/admin/users/{cid}/reset-password",
            json={"new_password": "NewTempPassword99!"},
            headers=self.admin_headers,
        )
        self.assertEqual(reset_res.status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me", headers=token2_headers).status_code, 401)

    def test_04_bruteforce_lockout_after_five_failures(self) -> None:
        """連續 5 次密碼錯誤應觸發 15 分鐘鎖定（423），鎖定中正確密碼亦不可登入"""
        reg_res = self.client.post(
            "/api/auth/register",
            json={"username": "dave", "password": "DaveRealPassword1!"},
        )
        did = reg_res.json()["user"]["user_id"]
        self.client.post(f"/api/admin/users/{did}/approve", json={}, headers=self.admin_headers)

        for i in range(4):
            r = self.client.post(
                "/api/auth/login",
                json={"username": "dave", "password": f"WrongPass_{i}"},
            )
            self.assertEqual(r.status_code, 401)

        # 第 5 次錯誤觸發鎖定
        r5 = self.client.post(
            "/api/auth/login",
            json={"username": "dave", "password": "WrongPass_5"},
        )
        self.assertEqual(r5.status_code, 423)

        # 鎖定期間即使輸入正確密碼仍被拒
        r6 = self.client.post(
            "/api/auth/login",
            json={"username": "dave", "password": "DaveRealPassword1!"},
        )
        self.assertEqual(r6.status_code, 423)

    def test_05_change_own_password_and_security_boundaries(self) -> None:
        """驗證自助修改密碼、PIN 碼後門移除、管理端點 403 鎖定與 john 保護"""
        # 舊 PIN 碼後門徹底失效
        self.assertEqual(self.client.post("/api/auth/verify", json={"pin": "8888"}).status_code, 404)
        self.assertEqual(
            self.client.get("/api/sessions", headers={"Authorization": "Bearer 8888"}).status_code,
            401,
        )

        # 建立一般工程師帳號並核准
        reg_res = self.client.post(
            "/api/auth/register",
            json={"username": "eve", "password": "EvePassword123!"},
        )
        eid = reg_res.json()["user"]["user_id"]
        self.client.post(f"/api/admin/users/{eid}/approve", json={}, headers=self.admin_headers)
        eve_login = self.client.post(
            "/api/auth/login",
            json={"username": "eve", "password": "EvePassword123!"},
        )
        eve_old_headers = {"Authorization": f"Bearer {eve_login.json()['token']}"}

        # 一般工程師無權存取管理端點與敏感設定（403）
        self.assertEqual(self.client.get("/api/admin/users", headers=eve_old_headers).status_code, 403)
        self.assertEqual(self.client.get("/api/settings/keys", headers=eve_old_headers).status_code, 403)
        self.assertEqual(self.client.post("/api/cache/clear", headers=eve_old_headers).status_code, 403)

        # 自助修改密碼成功，舊 Token 立即失效，新 Token 可正常使用
        chg_res = self.client.post(
            "/api/auth/change-password",
            json={"old_password": "EvePassword123!", "new_password": "EveNewPassword456!"},
            headers=eve_old_headers,
        )
        self.assertEqual(chg_res.status_code, 200)
        eve_new_headers = {"Authorization": f"Bearer {chg_res.json()['token']}"}
        self.assertEqual(self.client.get("/api/auth/me", headers=eve_old_headers).status_code, 401)
        self.assertEqual(self.client.get("/api/auth/me", headers=eve_new_headers).status_code, 200)

        # 保護 john 帳號不可被停權或刪除
        self.assertEqual(
            self.client.post(
                f"/api/admin/users/{self.admin_user_id}/status",
                json={"status": "disabled"},
                headers=self.admin_headers,
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.delete(
                f"/api/admin/users/{self.admin_user_id}",
                headers=self.admin_headers,
            ).status_code,
            400,
        )

        # 審計日誌有正確留存
        logs_res = self.client.get("/api/admin/audit-logs", headers=self.admin_headers)
        self.assertEqual(logs_res.status_code, 200)
        self.assertGreater(len(logs_res.json()["logs"]), 0)


if __name__ == "__main__":
    unittest.main()
