# -*- coding: utf-8 -*-
"""
每週 IBM FlashSystem 專家系統使用狀況統計 Email HTML 產生器
查詢 storage_audit.db，輸出與管理面板一致的 11 欄使用者統計表與總覽摘要，
供 Gmail CLI (--html --body-file) 寄送使用。
"""

import html
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List

DB_PATH: Path = Path("/Users/johnkuo/IBM_Flashsystem/Knowledge_DB/storage_audit.db")
DEFAULT_OUTPUT_PATH: Path = Path("/tmp/flashsystem_weekly_usage_report.html")
TW_TZ = timezone(timedelta(hours=8))


def fetch_usage_data(db_path: Path) -> Dict[str, Any]:
    """從 SQLite 查詢所有註冊使用者統計與近 7 日活動摘要"""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    c = conn.cursor()

    users_rows = c.execute(
        """
        SELECT
            u.user_id,
            u.username,
            COALESCE(NULLIF(TRIM(u.display_name), ''), u.username) AS display_name,
            u.role,
            u.status,
            strftime('%Y-%m-%d %H:%M', datetime(u.created_at, '+8 hours')) AS created_at_tw,
            CASE
                WHEN u.last_login IS NOT NULL
                THEN strftime('%Y-%m-%d %H:%M', datetime(u.last_login, '+8 hours'))
                ELSE '尚未登入'
            END AS last_login_tw,
            (SELECT COUNT(*) FROM sessions s WHERE s.user_id = u.user_id) AS session_count,
            (SELECT COUNT(*) FROM chat_audit_logs l WHERE l.user_id = u.user_id) AS query_count,
            COALESCE((SELECT SUM(l.tokens_total) FROM chat_audit_logs l WHERE l.user_id = u.user_id), 0) AS total_tokens,
            ROUND(COALESCE((SELECT SUM(l.cost_twd) FROM chat_audit_logs l WHERE l.user_id = u.user_id), 0.0), 2) AS total_cost_twd
        FROM users u
        ORDER BY query_count DESC, u.last_login DESC, u.user_id ASC;
        """
    ).fetchall()

    weekly_stats = c.execute(
        """
        SELECT
            COUNT(*) AS weekly_queries,
            COUNT(DISTINCT user_id) AS weekly_active_users,
            COALESCE(SUM(tokens_total), 0) AS weekly_tokens,
            ROUND(COALESCE(SUM(cost_twd), 0.0), 2) AS weekly_cost_twd
        FROM chat_audit_logs
        WHERE created_at >= datetime('now', '-7 days');
        """
    ).fetchone()

    conn.close()

    users: List[Dict[str, Any]] = [dict(r) for r in users_rows]
    approved_cnt = sum(1 for u in users if u["status"] == "approved")
    pending_cnt = sum(1 for u in users if u["status"] == "pending")
    other_cnt = len(users) - approved_cnt - pending_cnt

    return {
        "generated_at_tw": datetime.now(TW_TZ).strftime("%Y-%m-%d %H:%M"),
        "total_users": len(users),
        "approved_count": approved_cnt,
        "pending_count": pending_cnt,
        "other_count": other_cnt,
        "total_queries": sum(u["query_count"] for u in users),
        "total_tokens": sum(u["total_tokens"] for u in users),
        "total_cost_twd": round(sum(u["total_cost_twd"] for u in users), 2),
        "weekly_queries": weekly_stats["weekly_queries"] if weekly_stats else 0,
        "weekly_active_users": weekly_stats["weekly_active_users"] if weekly_stats else 0,
        "weekly_tokens": weekly_stats["weekly_tokens"] if weekly_stats else 0,
        "weekly_cost_twd": weekly_stats["weekly_cost_twd"] if weekly_stats else 0.0,
        "users": users,
    }


def _status_badge_html(status: str) -> str:
    """回傳帶 inline CSS 的帳號狀態徽章"""
    palette = {
        "approved": ("#dcfce7", "#166534", "#86efac"),
        "pending": ("#fef3c7", "#92400e", "#fcd34d"),
        "rejected": ("#fee2e2", "#991b1b", "#fca5a5"),
        "disabled": ("#e2e8f0", "#334155", "#cbd5e1"),
    }
    bg, fg, border = palette.get(status, ("#e2e8f0", "#334155", "#cbd5e1"))
    safe_status = html.escape(status)
    return (
        f'<span style="display:inline-block;padding:2px 8px;border-radius:999px;'
        f'background:{bg};color:{fg};border:1px solid {border};'
        f'font-family:monospace;font-size:12px;font-weight:600;">{safe_status}</span>'
    )


def render_html_report(data: Dict[str, Any]) -> str:
    """組裝適用於 Gmail 顯示的 inline CSS HTML 統計報表"""
    rows_html: List[str] = []
    for idx, u in enumerate(data["users"]):
        row_bg = "#ffffff" if idx % 2 == 0 else "#f8fafc"
        rows_html.append(
            f'<tr style="background:{row_bg};">'
            f'<td style="padding:10px 12px;border-bottom:1px solid #e2e8f0;text-align:center;color:#334155;">{u["user_id"]}</td>'
            f'<td style="padding:10px 12px;border-bottom:1px solid #e2e8f0;font-family:monospace;font-weight:600;color:#0f172a;">{html.escape(str(u["username"]))}</td>'
            f'<td style="padding:10px 12px;border-bottom:1px solid #e2e8f0;color:#1e293b;">{html.escape(str(u["display_name"]))}</td>'
            f'<td style="padding:10px 12px;border-bottom:1px solid #e2e8f0;color:#475569;">{html.escape(str(u["role"]))}</td>'
            f'<td style="padding:10px 12px;border-bottom:1px solid #e2e8f0;text-align:center;">{_status_badge_html(str(u["status"]))}</td>'
            f'<td style="padding:10px 12px;border-bottom:1px solid #e2e8f0;color:#475569;white-space:nowrap;">{html.escape(str(u["created_at_tw"]))}</td>'
            f'<td style="padding:10px 12px;border-bottom:1px solid #e2e8f0;color:#475569;white-space:nowrap;">{html.escape(str(u["last_login_tw"]))}</td>'
            f'<td style="padding:10px 12px;border-bottom:1px solid #e2e8f0;text-align:center;color:#0f172a;">{u["session_count"]}</td>'
            f'<td style="padding:10px 12px;border-bottom:1px solid #e2e8f0;text-align:center;font-weight:600;color:#0f172a;">{u["query_count"]}</td>'
            f'<td style="padding:10px 12px;border-bottom:1px solid #e2e8f0;text-align:right;font-family:monospace;color:#0f172a;">{u["total_tokens"]:,}</td>'
            f'<td style="padding:10px 12px;border-bottom:1px solid #e2e8f0;text-align:right;font-family:monospace;color:#0f172a;">NT${u["total_cost_twd"]:.2f}</td>'
            f"</tr>"
        )

    pending_banner = ""
    if data["pending_count"] > 0:
        pending_banner = (
            f'<div style="margin:14px 0;padding:10px 14px;border-radius:8px;'
            f'background:#fef3c7;border:1px solid #f59e0b;color:#92400e;font-size:13px;">'
            f'⚠️ 目前有 <strong>{data["pending_count"]} 位</strong> 新註冊申請等待管理員 <code>john</code> 審核。'
            f"</div>"
        )

    return f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head><meta charset="utf-8"></head>
<body style="margin:0;padding:20px;background:#f1f5f9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Noto Sans TC',sans-serif;color:#0f172a;">
  <div style="max-width:1040px;margin:0 auto;background:#ffffff;border:1px solid #cbd5e1;border-radius:12px;padding:24px;">
    <h2 style="margin:0 0 6px 0;font-size:20px;color:#0f172a;">
      IBM FlashSystem 專家系統 — 每週使用者統計報告
    </h2>
    <p style="margin:0 0 16px 0;font-size:13px;color:#64748b;">
      統計時間：{data["generated_at_tw"]} (UTC+8) ｜
      總註冊人數：<strong>{data["total_users"]} 位</strong>（已核准 {data["approved_count"]} 位，待審核 {data["pending_count"]} 位）
    </p>

    <div style="margin-bottom:16px;padding:12px 16px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;font-size:13px;line-height:1.7;">
      <strong>近 7 日活躍統計：</strong>
      活躍提問人數 <strong>{data["weekly_active_users"]} 位</strong> ｜
      新增提問 <strong>{data["weekly_queries"]} 次</strong> ｜
      消耗 Tokens <strong>{data["weekly_tokens"]:,}</strong> ｜
      估算費用 <strong>NT${data["weekly_cost_twd"]:.2f}</strong><br>
      <strong>累計總計：</strong>
      總提問 <strong>{data["total_queries"]} 次</strong> ｜
      總 Tokens <strong>{data["total_tokens"]:,}</strong> ｜
      累計估算費用 <strong>NT${data["total_cost_twd"]:.2f}</strong>
    </div>

    {pending_banner}

    <h3 style="margin:18px 0 10px 0;font-size:16px;color:#0f172a;">
      一、註冊使用者總覽（共 {data["total_users"]} 位，已核准 {data["approved_count"]} 位，待審核 {data["pending_count"]} 位）
    </h3>

    <div style="overflow-x:auto;">
      <table style="width:100%;border-collapse:collapse;font-size:13px;border:1px solid #cbd5e1;">
        <thead>
          <tr style="background:#0f172a;color:#f8fafc;">
            <th style="padding:10px 12px;text-align:center;border-bottom:2px solid #334155;">User ID</th>
            <th style="padding:10px 12px;text-align:left;border-bottom:2px solid #334155;">帳號 (username)</th>
            <th style="padding:10px 12px;text-align:left;border-bottom:2px solid #334155;">顯示名稱</th>
            <th style="padding:10px 12px;text-align:left;border-bottom:2px solid #334155;">角色</th>
            <th style="padding:10px 12px;text-align:center;border-bottom:2px solid #334155;">狀態</th>
            <th style="padding:10px 12px;text-align:left;border-bottom:2px solid #334155;">註冊時間 (UTC+8)</th>
            <th style="padding:10px 12px;text-align:left;border-bottom:2px solid #334155;">最後登入 (UTC+8)</th>
            <th style="padding:10px 12px;text-align:center;border-bottom:2px solid #334155;">會話數</th>
            <th style="padding:10px 12px;text-align:center;border-bottom:2px solid #334155;">提問數</th>
            <th style="padding:10px 12px;text-align:right;border-bottom:2px solid #334155;">總 Tokens</th>
            <th style="padding:10px 12px;text-align:right;border-bottom:2px solid #334155;">估算費用</th>
          </tr>
        </thead>
        <tbody>
          {"".join(rows_html)}
        </tbody>
      </table>
    </div>

    <p style="margin:16px 0 0 0;font-size:12px;color:#94a3b8;">
      此信件由 IBM FlashSystem 專家系統每週排程自動化產生（資料來源：storage_audit.db）。
    </p>
  </div>
</body>
</html>
"""


def main() -> None:
    out_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUTPUT_PATH
    data = fetch_usage_data(DB_PATH)
    html_content = render_html_report(data)
    out_path.write_text(html_content, encoding="utf-8")
    print(
        f"OK: 已產生報表 {out_path}（總人數={data['total_users']}，已核准={data['approved_count']}，"
        f"待審核={data['pending_count']}，近7日提問={data['weekly_queries']}）"
    )


if __name__ == "__main__":
    main()
