"""
Web Portal 背景健康監控狀態機與目標探測單元測試
"""

from scripts.portal_monitor import (
    AlertAction,
    CheckTarget,
    MonitorState,
    ProbeResult,
    ServiceHealthStatus,
    build_default_targets,
    evaluate_state,
    format_email_content,
)


def _make_result(ok: bool, name: str = "公網管理者控制台", error: str | None = None) -> ProbeResult:
    target = CheckTarget(name=name, url="https://flashsystem.kb.gripe/admin")
    return ProbeResult(
        target=target,
        ok=ok,
        status_code=200 if ok else 404,
        latency_ms=42.5,
        error=None if ok else (error or "HTTP 錯誤 404: Not Found"),
        checked_at="2026-12-15 16:30:00",
    )


def test_state_machine_debounce_cooldown_and_recovery() -> None:
    """驗證防抖動門檻、冷卻抑制與恢復通知完整狀態轉移"""
    state = MonitorState()

    # 第 1 次失敗：進入 DEGRADED，不立即發信
    state, action = evaluate_state(state, [_make_result(False)], now_ts=1000.0, failure_threshold=2, cooldown_seconds=1800.0)
    assert state.status == ServiceHealthStatus.DEGRADED
    assert state.consecutive_failures == 1
    assert action == AlertAction.NONE

    # 第 2 次連續失敗：達門檻進入 ALERTING 並觸發告警信
    state, action = evaluate_state(state, [_make_result(False)], now_ts=1060.0, failure_threshold=2, cooldown_seconds=1800.0)
    assert state.status == ServiceHealthStatus.ALERTING
    assert state.consecutive_failures == 2
    assert action == AlertAction.SEND_ALERT

    # 第 3 次失敗（冷卻期內）：維持 ALERTING 且不重複轟炸
    state, action = evaluate_state(state, [_make_result(False)], now_ts=1500.0, failure_threshold=2, cooldown_seconds=1800.0)
    assert state.status == ServiceHealthStatus.ALERTING
    assert state.consecutive_failures == 3
    assert action == AlertAction.NONE

    # 第 4 次失敗（冷卻期滿）：再次發送持續異常提醒
    state, action = evaluate_state(state, [_make_result(False)], now_ts=2900.0, failure_threshold=2, cooldown_seconds=1800.0)
    assert state.status == ServiceHealthStatus.ALERTING
    assert action == AlertAction.SEND_ALERT

    # 服務恢復正常：回到 HEALTHY 並觸發恢復通知
    state, action = evaluate_state(state, [_make_result(True)], now_ts=3000.0, failure_threshold=2, cooldown_seconds=1800.0)
    assert state.status == ServiceHealthStatus.HEALTHY
    assert state.consecutive_failures == 0
    assert action == AlertAction.SEND_RECOVERY


def test_single_transient_failure_recovers_silently() -> None:
    """驗證單次瞬斷恢復時不發送多餘告警或恢復信"""
    state = MonitorState()
    state, action1 = evaluate_state(state, [_make_result(False)], now_ts=1000.0, failure_threshold=2)
    assert action1 == AlertAction.NONE
    state, action2 = evaluate_state(state, [_make_result(True)], now_ts=1060.0, failure_threshold=2)
    assert state.status == ServiceHealthStatus.HEALTHY
    assert action2 == AlertAction.NONE


def test_default_targets_and_email_formatting() -> None:
    """驗證預設端點清單與繁體中文告警郵件內容"""
    targets = build_default_targets("http://127.0.0.1:8888", "https://flashsystem.kb.gripe")
    urls = [t.url for t in targets]
    assert "http://127.0.0.1:8888/admin" in urls
    assert "https://flashsystem.kb.gripe/admin" in urls
    assert "http://127.0.0.1:8888/manifest.webmanifest" in urls

    state = MonitorState(status=ServiceHealthStatus.ALERTING, consecutive_failures=2, incident_started_at="2026-12-15 16:30:00")
    subj, body = format_email_content(AlertAction.SEND_ALERT, state, [_make_result(False)])
    assert "異常告警" in subj
    assert "HTTP 錯誤 404" in body
    assert "manage_launchagents.sh restart" in body


def test_log_only_mode_skips_gmail_sending(tmp_path=None) -> None:
    """驗證暫停發信模式 (email_enabled=False) 達告警條件時只記錄快照、不呼叫 SMTP"""
    from pathlib import Path
    import tempfile
    from unittest.mock import patch
    from scripts import portal_monitor as pm

    with tempfile.TemporaryDirectory() as tmpdir:
        status_file = Path(tmpdir) / "status.json"
        target = CheckTarget(name="測試端點", url="http://127.0.0.1:9/bad")
        fake_fail = _make_result(False)
        with patch.object(pm, "probe_target", return_value=fake_fail), patch.object(
            pm, "send_gmail_message"
        ) as mock_send:
            state = MonitorState(status=ServiceHealthStatus.DEGRADED, consecutive_failures=1)
            next_state, _ = pm.run_probe_cycle(
                targets=[target],
                state=state,
                smtp_cfg=pm.SmtpConfig("smtp.gmail.com", 587, "u", "p", "a@b.c", "a@b.c"),
                status_file=status_file,
                failure_threshold=2,
                cooldown_seconds=1800.0,
                email_enabled=False,
            )
            assert next_state.status == ServiceHealthStatus.ALERTING
            mock_send.assert_not_called()
            assert status_file.exists()
