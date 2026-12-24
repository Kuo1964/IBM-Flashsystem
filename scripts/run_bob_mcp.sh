#!/usr/bin/env bash
# IBM FlashSystem 專家系統 - 跨 Mac 零硬編碼路徑 MCP 啟動器（供 IBM Bob 自動調用）
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${PROJECT_ROOT}"

# 自動載入專案根目錄下的 .env（確保 VECTOR_DB_PATH 等路徑變數優先於 config.py 生效）
if [ -f "${PROJECT_ROOT}/.env" ]; then
  set -a
  # shellcheck disable=SC1091
  source "${PROJECT_ROOT}/.env"
  set +a
fi

# 若設定為相對路徑，轉為基於 PROJECT_ROOT 的絕對路徑確保子程序一致
if [ -n "${VECTOR_DB_PATH:-}" ] && [[ "${VECTOR_DB_PATH}" != /* ]]; then
  export VECTOR_DB_PATH="${PROJECT_ROOT}/${VECTOR_DB_PATH#./}"
fi

if [ -x "${PROJECT_ROOT}/.venv/bin/python" ]; then
  PYTHON_BIN="${PROJECT_ROOT}/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="$(command -v python3)"
else
  PYTHON_BIN="$(command -v python)"
fi

export PYTHONPATH="${PROJECT_ROOT}${PYTHONPATH:+:${PYTHONPATH}}"
exec "${PYTHON_BIN}" "${PROJECT_ROOT}/mcp_server.py"
