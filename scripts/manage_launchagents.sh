#!/usr/bin/env bash
# ==============================================================================
# IBM FlashSystem 專家系統 - macOS LaunchAgent 常駐服務管理工具
# 用法：
#   ./scripts/manage_launchagents.sh install     # 安裝並啟動開機自啟與崩潰自癒服務
#   ./scripts/manage_launchagents.sh restart     # 重新啟動兩支常駐服務
#   ./scripts/manage_launchagents.sh status      # 檢查服務 PID、本機與公網 HTTP 狀態
#   ./scripts/manage_launchagents.sh uninstall   # 停用並移除 LaunchAgent 設定
# ==============================================================================
set -euo pipefail

BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LAUNCH_AGENTS_DIR="${HOME}/Library/LaunchAgents"
LOG_DIR="${BASE_DIR}/logs"
UID_NUM="$(id -u)"

WEBAPP_LABEL="com.ibm.flashsystem.webapp"
CF_LABEL="com.ibm.flashsystem.cloudflared"
MONITOR_LABEL="com.ibm.flashsystem.monitor"
QUARTERLY_LABEL="com.ibm.flashsystem.quarterly_sync"
WEBAPP_PLIST="${LAUNCH_AGENTS_DIR}/${WEBAPP_LABEL}.plist"
CF_PLIST="${LAUNCH_AGENTS_DIR}/${CF_LABEL}.plist"
MONITOR_PLIST="${LAUNCH_AGENTS_DIR}/${MONITOR_LABEL}.plist"
QUARTERLY_PLIST="${LAUNCH_AGENTS_DIR}/${QUARTERLY_LABEL}.plist"

write_plists() {
    mkdir -p "${LAUNCH_AGENTS_DIR}" "${LOG_DIR}"

    cat > "${WEBAPP_PLIST}" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>${WEBAPP_LABEL}</string>
    <key>ProgramArguments</key>
    <array>
        <string>/bin/bash</string>
        <string>${BASE_DIR}/scripts/run_webapp_service.sh</string>
    </array>
    <key>WorkingDirectory</key>
    <string>${BASE_DIR}</string>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
    <key>ThrottleInterval</key>
    <integer>10</integer>
    <key>StandardOutPath</key>
    <string>${LOG_DIR}/launchd_webapp.log</string>
    <key>StandardErrorPath</key>
    <string>${LOG_DIR}/launchd_webapp.log</string>
</dict>
</plist>
EOF

    cat > "${CF_PLIST}" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>${CF_LABEL}</string>
    <key>ProgramArguments</key>
    <array>
        <string>/bin/bash</string>
        <string>${BASE_DIR}/scripts/run_cloudflared_service.sh</string>
    </array>
    <key>WorkingDirectory</key>
    <string>${BASE_DIR}</string>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
    <key>ThrottleInterval</key>
    <integer>10</integer>
    <key>StandardOutPath</key>
    <string>${LOG_DIR}/launchd_cloudflared.log</string>
    <key>StandardErrorPath</key>
    <string>${LOG_DIR}/launchd_cloudflared.log</string>
</dict>
</plist>
EOF

    cat > "${MONITOR_PLIST}" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>${MONITOR_LABEL}</string>
    <key>ProgramArguments</key>
    <array>
        <string>/bin/bash</string>
        <string>${BASE_DIR}/scripts/run_monitor_service.sh</string>
    </array>
    <key>WorkingDirectory</key>
    <string>${BASE_DIR}</string>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
    <key>ThrottleInterval</key>
    <integer>15</integer>
    <key>StandardOutPath</key>
    <string>${LOG_DIR}/launchd_monitor.log</string>
    <key>StandardErrorPath</key>
    <string>${LOG_DIR}/launchd_monitor.log</string>
</dict>
</plist>
EOF

    cat > "${QUARTERLY_PLIST}" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>${QUARTERLY_LABEL}</string>
    <key>ProgramArguments</key>
    <array>
        <string>/bin/bash</string>
        <string>${BASE_DIR}/scripts/run_quarterly_scan.sh</string>
    </array>
    <key>WorkingDirectory</key>
    <string>${BASE_DIR}</string>
    <key>StartCalendarInterval</key>
    <array>
        <dict>
            <key>Month</key><integer>1</integer>
            <key>Day</key><integer>1</integer>
            <key>Hour</key><integer>9</integer>
            <key>Minute</key><integer>0</integer>
        </dict>
        <dict>
            <key>Month</key><integer>4</integer>
            <key>Day</key><integer>1</integer>
            <key>Hour</key><integer>9</integer>
            <key>Minute</key><integer>0</integer>
        </dict>
        <dict>
            <key>Month</key><integer>7</integer>
            <key>Day</key><integer>1</integer>
            <key>Hour</key><integer>9</integer>
            <key>Minute</key><integer>0</integer>
        </dict>
        <dict>
            <key>Month</key><integer>10</integer>
            <key>Day</key><integer>1</integer>
            <key>Hour</key><integer>9</integer>
            <key>Minute</key><integer>0</integer>
        </dict>
    </array>
    <key>StandardOutPath</key>
    <string>${LOG_DIR}/launchd_quarterly_sync.log</string>
    <key>StandardErrorPath</key>
    <string>${LOG_DIR}/launchd_quarterly_sync.log</string>
</dict>
</plist>
EOF
}

cmd_install() {
    chmod +x "${BASE_DIR}/scripts/run_webapp_service.sh" "${BASE_DIR}/scripts/run_cloudflared_service.sh" "${BASE_DIR}/scripts/run_monitor_service.sh" "${BASE_DIR}/scripts/run_quarterly_scan.sh" "${BASE_DIR}/Apply_Quarterly_KB_Update.command"
    write_plists

    # 先清理舊的手動常駐進程與舊的 LaunchAgent，避免 Port 8888 衝突
    launchctl bootout "gui/${UID_NUM}" "${QUARTERLY_PLIST}" 2>/dev/null || true
    launchctl bootout "gui/${UID_NUM}" "${MONITOR_PLIST}" 2>/dev/null || true
    launchctl bootout "gui/${UID_NUM}" "${CF_PLIST}" 2>/dev/null || true
    launchctl bootout "gui/${UID_NUM}" "${WEBAPP_PLIST}" 2>/dev/null || true
    pkill -9 cloudflared 2>/dev/null || true
    lsof -ti :8888 | xargs kill -9 2>/dev/null || true
    sleep 1

    launchctl bootstrap "gui/${UID_NUM}" "${WEBAPP_PLIST}"
    launchctl bootstrap "gui/${UID_NUM}" "${CF_PLIST}"
    launchctl bootstrap "gui/${UID_NUM}" "${MONITOR_PLIST}"
    launchctl bootstrap "gui/${UID_NUM}" "${QUARTERLY_PLIST}"
    echo "✅ 已安裝並啟動 macOS LaunchAgent 常駐與每季排程服務："
    echo "   - ${WEBAPP_PLIST}"
    echo "   - ${CF_PLIST}"
    echo "   - ${MONITOR_PLIST}"
    echo "   - ${QUARTERLY_PLIST} (每季 1/4/7/10 月 1 日 09:00 自動探測官網)"
}

cmd_restart() {
    launchctl kickstart -k "gui/${UID_NUM}/${WEBAPP_LABEL}"
    launchctl kickstart -k "gui/${UID_NUM}/${CF_LABEL}"
    if [[ -f "${MONITOR_PLIST}" ]]; then
        launchctl kickstart -k "gui/${UID_NUM}/${MONITOR_LABEL}" 2>/dev/null || launchctl bootstrap "gui/${UID_NUM}" "${MONITOR_PLIST}"
    fi
    echo "✅ 已重新啟動 Web Portal、Cloudflare Tunnel 與背景監控常駐服務。"
}

cmd_uninstall() {
    launchctl bootout "gui/${UID_NUM}" "${QUARTERLY_PLIST}" 2>/dev/null || true
    launchctl bootout "gui/${UID_NUM}" "${MONITOR_PLIST}" 2>/dev/null || true
    launchctl bootout "gui/${UID_NUM}" "${CF_PLIST}" 2>/dev/null || true
    launchctl bootout "gui/${UID_NUM}" "${WEBAPP_PLIST}" 2>/dev/null || true
    rm -f "${QUARTERLY_PLIST}" "${MONITOR_PLIST}" "${CF_PLIST}" "${WEBAPP_PLIST}"
    echo "✅ 已停用並移除 LaunchAgent 設定。"
}

cmd_status() {
    echo "=== LaunchAgent 註冊狀態 ==="
    launchctl list | grep -E "com\.ibm\.flashsystem\.(webapp|cloudflared|monitor|quarterly_sync)" || echo "(尚未載入任何常駐服務)"

    echo ""
    echo "=== 服務健康度檢查 ==="
    local local_code
    local_code="$(curl -s -o /dev/null -w "%{http_code}" --max-time 3 http://127.0.0.1:8888 || true)"
    echo "本機 Web Portal (http://127.0.0.1:8888): HTTP ${local_code}"

    local pub_url=""
    if [[ -f "${BASE_DIR}/.env" ]]; then
        pub_url="$(grep -E '^[[:space:]]*CLOUDFLARE_PUBLIC_URL=' "${BASE_DIR}/.env" | tail -n 1 | cut -d= -f2- | tr -d "\"'[:space:]" || true)"
    fi
    if [[ -n "${pub_url}" ]]; then
        local pub_code
        pub_code="$(curl -s -o /dev/null -w "%{http_code}" --max-time 6 "${pub_url}" || true)"
        echo "固定公開網址 (${pub_url}): HTTP ${pub_code}"
    else
        echo "固定公開網址: (尚未於 .env 設定 CLOUDFLARE_PUBLIC_URL)"
    fi
}

case "${1:-status}" in
    install)   cmd_install ;;
    restart)   cmd_restart ;;
    status)    cmd_status ;;
    uninstall) cmd_uninstall ;;
    *)
        echo "用法: $0 {install|restart|status|uninstall}" >&2
        exit 1
        ;;
esac
