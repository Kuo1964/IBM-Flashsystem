#!/usr/bin/env bash
# IBM FlashSystem 專家系統 - 跨機器、零硬編碼路徑之 IBM Bob MCP 啟動器
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${PROJECT_ROOT}"

# 優先使用本 Worktree 獨立虛擬環境 .venv
if [ -x "${PROJECT_ROOT}/.venv/bin/python" ]; then
  PYTHON_BIN="${PROJECT_ROOT}/.venv/bin/python"
elif [ -x "${PROJECT_ROOT}/.venv/Scripts/python.exe" ]; then
  PYTHON_BIN="${PROJECT_ROOT}/.venv/Scripts/python.exe"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="$(command -v python3)"
else
  PYTHON_BIN="$(command -v python)"
fi

export PYTHONPATH="${PROJECT_ROOT}${PYTHONPATH:+:${PYTHONPATH}}"
exec "${PYTHON_BIN}" "${PROJECT_ROOT}/mcp_server.py"
