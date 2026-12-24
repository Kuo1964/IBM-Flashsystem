#!/usr/bin/env python3
"""
IBM FlashSystem Web Portal 背景健康監控與 Gmail 異常告警服務
定期探測本機與公網關鍵端點，透過狀態機防抖動與防轟炸，於異常與恢復時寄送 Gmail 通知。
"""

from __future__ import annotations

import argparse
import dataclasses
import enum
import json
import os
import smtplib
import socket
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent


class ServiceHealthStatus(enum.Enum):
    """監控狀態機的服務健康狀態"""

    HEALTHY = "healthy"
    DEGRADED = "degraded"
    ALERTING = "alerting"


class AlertAction(enum.Enum):
    """狀態轉移後應執行的通知動作"""

    NONE = "none"
    SEND_ALERT = "send_alert"
    SEND_RECOVERY = "send_recovery"


@dataclasses.dataclass(frozen=True)
class CheckTarget:
    """單一 HTTP 探測目標定義"""

    name: str
    url: str
    expected_status: int = 200
    expected_substring: Optional[str] = None
    timeout_seconds: float = 8.0


@dataclasses.dataclass(frozen=True)
class ProbeResult:
    """單次探測結果"""

    target: CheckTarget
    ok: bool
    status_code: Optional[int]
    latency_ms: float
    error: Optional[str]
    checked_at: str


@dataclasses.dataclass(frozen=True)
class MonitorState:
    """監控狀態機不可變快照"""

    status: ServiceHealthStatus = ServiceHealthStatus.HEALTHY
    consecutive_failures: int = 0
    last_alert_ts: float = 0.0
    incident_started_at: Optional[str] = None


@dataclasses.dataclass(frozen=True)
class SmtpConfig:
    """Gmail SMTP 發信設定"""

    server: str
    port: int
    username: str
    password: str
    sender_email: str
    recipient_email: str


def build_default_targets(
    local_base_url: str = "http://127.0.0.1:8888",
    public_base_url: Optional[str] = None,
) -> List[CheckTarget]:
    """依本機與公網網址建立關鍵端點探測清單"""
    local_base = local_base_url.rstrip("/")
    targets: List[CheckTarget] = [
        CheckTarget("本機健康端點", f"{local_base}/api/health", 200, '"ok"', 5.0),
        CheckTarget("本機一般使用者前台", f"{local_base}/", 200, "detectDeviceMode", 5.0),
        CheckTarget("本機管理者控制台", f"{local_base}/admin", 200, "ADMIN CONSOLE", 5.0),
        CheckTarget("本機 PWA Manifest", f"{local_base}/manifest.webmanifest", 200, "standalone", 5.0),
    ]
    if public_base_url:
        pub = public_base_url.rstrip("/")
        targets.extend(
            [
                CheckTarget("公網一般使用者前台", f"{pub}/", 200, "detectDeviceMode", 10.0),
                CheckTarget("公網管理者控制台", f"{pub}/admin", 200, "ADMIN CONSOLE", 10.0),
                CheckTarget("公網健康端點", f"{pub}/api/health", 200, '"ok"', 10.0),
            ]
        )
    return targets


def probe_target(target: CheckTarget) -> ProbeResult:
    """執行單一端點 HTTP GET 探測並驗證狀態碼與關鍵特徵字串"""
    checked_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    start = time.monotonic()
    req = urllib.request.Request(
        target.url,
        headers={"User-Agent": "IBM-FlashSystem-Portal-Monitor/1.0"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=target.timeout_seconds) as resp:
            status_code = resp.getcode()
            body = resp.read().decode("utf-8", errors="replace")
            latency_ms = round((time.monotonic() - start) * 1000, 1)
            if status_code != target.expected_status:
                return ProbeResult(
                    target=target,
                    ok=False,
                    status_code=status_code,
                    latency_ms=latency_ms,
                    error=f"狀態碼不符：預期 {target.expected_status}，實際 {status_code}",
                    checked_at=checked_at,
                )
            if target.expected_substring and target.expected_substring not in body:
                return ProbeResult(
                    target=target,
                    ok=False,
                    status_code=status_code,
                    latency_ms=latency_ms,
                    error=f"回應內容缺少關鍵特徵：{target.expected_substring}",
                    checked_at=checked_at,
                )
            return ProbeResult(
                target=target,
                ok=True,
                status_code=status_code,
                latency_ms=latency_ms,
                error=None,
                checked_at=checked_at,
            )
    except urllib.error.HTTPError as exc:
        latency_ms = round((time.monotonic() - start) * 1000, 1)
        return ProbeResult(
            target=target,
            ok=False,
            status_code=exc.code,
            latency_ms=latency_ms,
            error=f"HTTP 錯誤 {exc.code}: {exc.reason}",
            checked_at=checked_at,
        )
    except Exception as exc:
        latency_ms = round((time.monotonic() - start) * 1000, 1)
        return ProbeResult(
            target=target,
            ok=False,
            status_code=None,
            latency_ms=latency_ms,
            error=f"連線異常：{type(exc).__name__}: {exc}",
            checked_at=checked_at,
        )


def evaluate_state(
    state: MonitorState,
    results: List[ProbeResult],
    now_ts: float,
    failure_threshold: int = 2,
    cooldown_seconds: float = 1800.0,
) -> Tuple[MonitorState, AlertAction]:
    """純函式狀態機：依探測結果決定下一個健康狀態與是否發送告警／恢復信"""
    failed = [r for r in results if not r.ok]
    now_str = datetime.fromtimestamp(now_ts).strftime("%Y-%m-%d %H:%M:%S")

    if not failed:
        action = (
            AlertAction.SEND_RECOVERY
            if state.status == ServiceHealthStatus.ALERTING
            else AlertAction.NONE
        )
        return (
            MonitorState(
                status=ServiceHealthStatus.HEALTHY,
                consecutive_failures=0,
                last_alert_ts=0.0,
                incident_started_at=None,
            ),
            action,
        )

    failures = state.consecutive_failures + 1
    started_at = state.incident_started_at or now_str

    if failures < failure_threshold:
        return (
            MonitorState(
                status=ServiceHealthStatus.DEGRADED,
                consecutive_failures=failures,
                last_alert_ts=state.last_alert_ts,
                incident_started_at=started_at,
            ),
            AlertAction.NONE,
        )

    # 達連續失敗門檻：首次觸發或超過冷卻期才發信，防止洗爆信箱
    should_notify = (
        state.status != ServiceHealthStatus.ALERTING
        or (now_ts - state.last_alert_ts) >= cooldown_seconds
    )
    return (
        MonitorState(
            status=ServiceHealthStatus.ALERTING,
            consecutive_failures=failures,
            last_alert_ts=now_ts if should_notify else state.last_alert_ts,
            incident_started_at=started_at,
        ),
        AlertAction.SEND_ALERT if should_notify else AlertAction.NONE,
    )


def load_smtp_config() -> SmtpConfig:
    """從環境變數載入 Gmail SMTP 設定（收件人預設回退至 SENDER_EMAIL / SMTP_USERNAME）"""
    load_dotenv(BASE_DIR / ".env")
    server = os.getenv("SMTP_SERVER", "smtp.gmail.com").strip()
    port = int(os.getenv("SMTP_PORT", "587").strip())
    username = os.getenv("SMTP_USERNAME", "").strip()
    password = os.getenv("SMTP_PASSWORD", "").strip()
    sender = os.getenv("SENDER_EMAIL", username).strip() or username
    recipient = os.getenv("ALERT_RECIPIENT_EMAIL", sender).strip() or sender

    if not username or not password or not recipient:
        raise ValueError("缺少必要 SMTP 設定（請確認 .env 中的 SMTP_USERNAME / SMTP_PASSWORD / SENDER_EMAIL）")

    return SmtpConfig(
        server=server,
        port=port,
        username=username,
        password=password,
        sender_email=sender,
        recipient_email=recipient,
    )


def format_email_content(
    action: AlertAction,
    state: MonitorState,
    results: List[ProbeResult],
) -> Tuple[str, str]:
    """組裝繁體中文告警或恢復郵件主旨與內文"""
    host = socket.gethostname()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    failed = [r for r in results if not r.ok]

    if action == AlertAction.SEND_RECOVERY:
        subject = f"【已恢復】IBM FlashSystem Web Portal 服務恢復正常 ({host})"
        lines = [
            "IBM FlashSystem Web Portal 背景監控通知",
            "=" * 50,
            f"狀態：已恢復正常（全數 {len(results)} 個端點通過檢查）",
            f"恢復時間：{now_str}",
            f"主機名稱：{host}",
            "",
            "最新巡檢結果：",
        ]
        for r in results:
            lines.append(f"- [OK] {r.target.name} ({r.target.url}) -> HTTP {r.status_code} ({r.latency_ms} ms)")
        return subject, "\n".join(lines)

    subject = f"【異常告警】IBM FlashSystem Web Portal 有 {len(failed)} 項端點失敗 ({host})"
    lines = [
        "IBM FlashSystem Web Portal 背景監控異常告警",
        "=" * 50,
        f"偵測時間：{now_str}",
        f"異常起點：{state.incident_started_at or now_str}",
        f"連續失敗次數：{state.consecutive_failures}",
        f"主機名稱：{host}",
        "",
        "異常端點明細：",
    ]
    for r in failed:
        lines.append(
            f"- [FAIL] {r.target.name} ({r.target.url}) -> {r.error} ({r.latency_ms} ms)"
        )
    lines.extend(["", "正常端點明細："])
    for r in results:
        if r.ok:
            lines.append(f"- [OK] {r.target.name} ({r.target.url}) -> HTTP {r.status_code} ({r.latency_ms} ms)")
    lines.extend(
        [
            "",
            "建議排查指令：",
            "  ./scripts/manage_launchagents.sh status",
            "  ./scripts/manage_launchagents.sh restart",
            "  tail -n 50 logs/launchd_webapp.log",
        ]
    )
    return subject, "\n".join(lines)


def send_gmail_message(cfg: SmtpConfig, subject: str, body: str) -> None:
    """透過 Gmail SMTP 發送通知郵件（支援 587 STARTTLS 與 465 SSL）"""
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = cfg.sender_email
    msg["To"] = cfg.recipient_email
    msg.set_content(body, subtype="plain", charset="utf-8")

    if cfg.port == 465:
        with smtplib.SMTP_SSL(cfg.server, cfg.port, timeout=15) as smtp:
            smtp.login(cfg.username, cfg.password)
            smtp.send_message(msg)
    else:
        with smtplib.SMTP(cfg.server, cfg.port, timeout=15) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.ehlo()
            smtp.login(cfg.username, cfg.password)
            smtp.send_message(msg)


def write_status_snapshot(
    status_file: Path,
    state: MonitorState,
    results: List[ProbeResult],
) -> None:
    """將最新監控快照寫入本機 JSON 檔案供排錯與狀態查詢"""
    status_file.parent.mkdir(parents=True, exist_ok=True)
    payload: Dict[str, object] = {
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "status": state.status.value,
        "consecutive_failures": state.consecutive_failures,
        "incident_started_at": state.incident_started_at,
        "checks": [
            {
                "name": r.target.name,
                "url": r.target.url,
                "ok": r.ok,
                "status_code": r.status_code,
                "latency_ms": r.latency_ms,
                "error": r.error,
                "checked_at": r.checked_at,
            }
            for r in results
        ],
    }
    status_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def run_probe_cycle(
    targets: List[CheckTarget],
    state: MonitorState,
    smtp_cfg: Optional[SmtpConfig],
    status_file: Path,
    failure_threshold: int,
    cooldown_seconds: float,
    email_enabled: bool = False,
) -> Tuple[MonitorState, List[ProbeResult]]:
    """執行單輪全端點探測、更新狀態機並記錄結果（僅於 email_enabled=True 時寄送 Gmail）"""
    results = [probe_target(t) for t in targets]
    now_ts = time.time()
    next_state, action = evaluate_state(
        state=state,
        results=results,
        now_ts=now_ts,
        failure_threshold=failure_threshold,
        cooldown_seconds=cooldown_seconds,
    )
    write_status_snapshot(status_file, next_state, results)

    failed = [r for r in results if not r.ok]
    now_label = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(
        f"[{now_label}] "
        f"status={next_state.status.value} passed={len(results) - len(failed)}/{len(results)} "
        f"consecutive_failures={next_state.consecutive_failures} action={action.value} "
        f"email_enabled={str(email_enabled).lower()}",
        flush=True,
    )
    for r in failed:
        print(
            f"[{now_label}] [FAIL] {r.target.name} ({r.target.url}) -> {r.error} ({r.latency_ms} ms)",
            flush=True,
        )

    if action in (AlertAction.SEND_ALERT, AlertAction.SEND_RECOVERY):
        if not email_enabled:
            print(
                f"[{now_label}] [LOG-ONLY] 郵件通知已暫停，僅記錄事件 ({action.value})，不發送 Gmail。",
                flush=True,
            )
        elif smtp_cfg is None:
            print("[WARN] SMTP 未設定，無法寄送告警郵件。", file=sys.stderr, flush=True)
        else:
            subject, body = format_email_content(action, next_state, results)
            try:
                send_gmail_message(smtp_cfg, subject, body)
                print(
                    f"[{now_label}] "
                    f"已寄出 Gmail 通知 ({action.value}) -> {smtp_cfg.recipient_email}",
                    flush=True,
                )
            except Exception as exc:
                print(f"[ERROR] 寄送 Gmail 失敗：{exc}", file=sys.stderr, flush=True)

    return next_state, results


def main() -> int:
    """命令列主進入點"""
    load_dotenv(BASE_DIR / ".env")

    parser = argparse.ArgumentParser(description="IBM FlashSystem Web Portal 背景監控與 Gmail 告警服務")
    parser.add_argument("--once", action="store_true", help="僅執行單次健康檢查並結束")
    parser.add_argument("--test-email", action="store_true", help="立即寄出一封測試通知信至 Gmail 驗證發信通路")
    parser.add_argument(
        "--interval",
        type=int,
        default=int(os.getenv("MONITOR_INTERVAL_SECONDS", "60")),
        help="巡檢間隔秒數（預設 60 秒）",
    )
    parser.add_argument(
        "--failure-threshold",
        type=int,
        default=int(os.getenv("MONITOR_FAILURE_THRESHOLD", "2")),
        help="連續失敗幾次後發送告警（預設 2 次）",
    )
    parser.add_argument(
        "--cooldown",
        type=int,
        default=int(os.getenv("MONITOR_ALERT_COOLDOWN_SECONDS", "1800")),
        help="異常持續期間重複告警冷卻秒數（預設 1800 秒）",
    )
    parser.add_argument(
        "--enable-email",
        action="store_true",
        help="強制啟用異常 Gmail 通知（預設依 MONITOR_EMAIL_ENABLED，目前預設暫停發信僅記錄）",
    )
    args = parser.parse_args()

    email_enabled = args.enable_email or (
        os.getenv("MONITOR_EMAIL_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on")
    )

    local_url = os.getenv("MONITOR_LOCAL_URL", "http://127.0.0.1:8888")
    public_url = os.getenv("CLOUDFLARE_PUBLIC_URL", "").strip() or None
    targets = build_default_targets(local_base_url=local_url, public_base_url=public_url)
    status_file = BASE_DIR / "logs" / "portal_monitor_status.json"

    smtp_cfg: Optional[SmtpConfig] = None
    try:
        smtp_cfg = load_smtp_config()
    except ValueError as exc:
        print(f"[WARN] {exc}", file=sys.stderr, flush=True)

    if args.test_email:
        if smtp_cfg is None:
            return 1
        results = [probe_target(t) for t in targets]
        passed = sum(1 for r in results if r.ok)
        subject = f"【監控啟用測試】IBM FlashSystem Web Portal 背景監控已上線 ({socket.gethostname()})"
        lines = [
            "這是一封來自 IBM FlashSystem Web Portal 背景監控服務的通路測試郵件。",
            f"時間：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
            f"巡檢間隔：每 {args.interval} 秒",
            f"連續失敗告警門檻：{args.failure_threshold} 次",
            f"異常冷卻間隔：{args.cooldown} 秒",
            f"目前端點健康度：{passed}/{len(results)} 通過",
            "",
            "監控端點清單：",
        ]
        for r in results:
            tag = "OK" if r.ok else "FAIL"
            detail = f"HTTP {r.status_code} ({r.latency_ms} ms)" if r.ok else (r.error or "未知錯誤")
            lines.append(f"- [{tag}] {r.target.name}: {r.target.url} -> {detail}")
        send_gmail_message(smtp_cfg, subject, "\n".join(lines))
        print(f"✅ 測試告警信已成功寄出至 {smtp_cfg.recipient_email}", flush=True)
        return 0

    state = MonitorState()
    if args.once:
        _, results = run_probe_cycle(
            targets=targets,
            state=state,
            smtp_cfg=smtp_cfg,
            status_file=status_file,
            failure_threshold=1,
            cooldown_seconds=args.cooldown,
            email_enabled=email_enabled,
        )
        return 0 if all(r.ok for r in results) else 1

    print(
        f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] "
        f"啟動背景監控服務：目標={len(targets)} 個，間隔={args.interval}s，"
        f"失敗門檻={args.failure_threshold}，冷卻={args.cooldown}s，"
        f"郵件通知={'啟用' if email_enabled else '暫停（僅記錄）'}",
        flush=True,
    )
    while True:
        state, _ = run_probe_cycle(
            targets=targets,
            state=state,
            smtp_cfg=smtp_cfg,
            status_file=status_file,
            failure_threshold=args.failure_threshold,
            cooldown_seconds=args.cooldown,
            email_enabled=email_enabled,
        )
        time.sleep(max(10, args.interval))


if __name__ == "__main__":
    raise SystemExit(main())
