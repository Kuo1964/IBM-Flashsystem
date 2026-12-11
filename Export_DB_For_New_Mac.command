#!/usr/bin/env bash
# ==============================================================================
# IBM FlashSystem 專家系統 - 來源 Mac 資料庫一鍵匯出工具
# 用法：在原本這台 Mac 上雙擊此檔案，將外接 SSD 資料夾拖曳進視窗即可自動打包 4 大資料庫 + 安裝程式
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALLER_PY="${SCRIPT_DIR}/scripts/bob_installer.py"

echo "=================================================================="
echo "📦 IBM FlashSystem 資料庫一鍵匯出工具 (供搬運至另一台 Mac)"
echo "=================================================================="

if [ ! -f "${INSTALLER_PY}" ]; then
  echo "❌ 找不到核心腳本：${INSTALLER_PY}"
  exit 1
fi

DEST_DIR="${1:-}"
if [ -z "${DEST_DIR}" ]; then
  echo "請將外接 SSD / 隨身碟的目標資料夾拖曳到此視窗（或輸入完整路徑），然後按 Enter："
  read -r -p "匯出目的地路徑: " DEST_DIR
fi

if [ -z "${DEST_DIR}" ]; then
  echo "❌ 未輸入目的地路徑，已取消匯出。"
  exit 1
fi

# 清理 Finder 拖曳時可能附帶的引號與跳脫空白
DEST_DIR="${DEST_DIR#\'}"
DEST_DIR="${DEST_DIR%\'}"
DEST_DIR="${DEST_DIR//\\ / }"
DEST_DIR="${DEST_DIR/#\~/${HOME}}"
DEST_DIR="$(printf "%s" "${DEST_DIR}" | sed 's/[[:space:]]*$//')"

python3 "${INSTALLER_PY}" export-db --source-dir "${SCRIPT_DIR}" --dest "${DEST_DIR}"

if [ -t 0 ]; then
  echo ""
  read -r -p "按 Enter 鍵關閉視窗..." _
fi
