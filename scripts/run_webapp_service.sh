#!/usr/bin/env bash
# ==============================================================================
# IBM FlashSystem 專家系統 - Web Portal 常駐服務啟動腳本 (供 macOS launchd 呼叫)
# 說明：使用 exec 直接替換行程，讓 launchd 正確追蹤 web_app.py 的真實 PID 與生命週期。
# ==============================================================================
set -euo pipefail

# 確保 launchd 環境能找到 Homebrew 與標準系統工具
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"

BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${BASE_DIR}"

# 指定家目錄下的生產環境向量資料庫路徑
export VECTOR_DB_PATH="${HOME}/.ibm_flashsystem_kb/vector_db"
export USE_PRODUCTION_VECTOR_DB="true"
export PYTHONUNBUFFERED="1"

PYTHON_BIN="${BASE_DIR}/.venv/bin/python"
if [[ ! -x "${PYTHON_BIN}" ]]; then
    echo "[ERROR] 找不到虛擬環境 Python: ${PYTHON_BIN}" >&2
    exit 1
fi

echo "[$(date '+%Y-%m-%d %H:%M:%S')] 啟動 IBM FlashSystem Web Portal (web_app.py)..."
exec "${PYTHON_BIN}" "${BASE_DIR}/web_app.py"
