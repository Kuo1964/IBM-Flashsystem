#!/usr/bin/env bash
# ==============================================================================
# IBM Support 獨立知識庫 - macOS launchd 每週背景增量同步排程安裝工具
# 預設每週一凌晨 03:00 以低優先權 (nice -n 15) 在背景慢慢增量同步，不影響現有作業
# 用法：
#   安裝：bash scripts/install_support_sync_launchd.sh
#   移除：bash scripts/install_support_sync_launchd.sh --uninstall
# ==============================================================================
set -euo pipefail

LABEL="com.ibm.flashsystem.support-sync"
PLIST_PATH="${HOME}/Library/LaunchAgents/${LABEL}.plist"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
PYTHON_BIN="${PROJECT_ROOT}/.venv/bin/python"
SYNC_SCRIPT="${PROJECT_ROOT}/scripts/sync_ibm_support.py"
LOG_DIR="${PROJECT_ROOT}/logs"

if [[ "${1:-}" == "--uninstall" ]]; then
  launchctl unload "${PLIST_PATH}" 2>/dev/null || true
  rm -f "${PLIST_PATH}"
  echo "✅ 已移除背景排程：${LABEL}"
  exit 0
fi

if [[ ! -x "${PYTHON_BIN}" ]]; then
  echo "❌ 找不到虛擬環境 Python：${PYTHON_BIN}"
  exit 1
fi

mkdir -p "${HOME}/Library/LaunchAgents" "${LOG_DIR}"

cat > "${PLIST_PATH}" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/nice</string>
    <string>-n</string>
    <string>15</string>
    <string>${PYTHON_BIN}</string>
    <string>${SYNC_SCRIPT}</string>
    <string>--trigger</string>
    <string>launchd</string>
  </array>
  <key>WorkingDirectory</key>
  <string>${PROJECT_ROOT}</string>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Weekday</key>
    <integer>1</integer>
    <key>Hour</key>
    <integer>3</integer>
    <key>Minute</key>
    <integer>0</integer>
  </dict>
  <key>StandardOutPath</key>
  <string>${LOG_DIR}/support_sync_launchd.out.log</string>
  <key>StandardErrorPath</key>
  <string>${LOG_DIR}/support_sync_launchd.err.log</string>
  <key>RunAtLoad</key>
  <false/>
</dict>
</plist>
EOF

launchctl unload "${PLIST_PATH}" 2>/dev/null || true
launchctl load "${PLIST_PATH}"
echo "✅ 已安裝並載入每週一 03:00 背景增量同步排程：${PLIST_PATH}"
echo "💡 如需立即於背景手動執行一次：nohup nice -n 15 ${PYTHON_BIN} ${SYNC_SCRIPT} --trigger manual >/dev/null 2>&1 &"
