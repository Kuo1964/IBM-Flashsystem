#!/usr/bin/env bash
# ==============================================================================
# IBM FlashSystem 專家系統 - 背景健康監控與 Gmail 告警常駐服務啟動腳本 (供 macOS launchd 呼叫)
# ==============================================================================
set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"
export PYTHONUNBUFFERED="1"

BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${BASE_DIR}"

PYTHON_BIN="${BASE_DIR}/.venv/bin/python"
if [[ ! -x "${PYTHON_BIN}" ]]; then
    echo "[ERROR] 找不到虛擬環境 Python: ${PYTHON_BIN}" >&2
    exit 1
fi

echo "[$(date '+%Y-%m-%d %H:%M:%S')] 啟動 IBM FlashSystem Web Portal 背景監控服務..."
exec "${PYTHON_BIN}" "${BASE_DIR}/scripts/portal_monitor.py"
