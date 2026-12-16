#!/usr/bin/env bash
# ==============================================================================
# IBM FlashSystem / SVC 專家系統 - 每季知識庫審核後一鍵入庫工具
# 用法：檢視 logs/quarterly_sync/report_YYYYMMDD.md 確認無誤後，雙擊此檔案執行入庫。
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SYNC_PY="${SCRIPT_DIR}/scripts/quarterly_kb_sync.py"
INSTALLER_PY="${SCRIPT_DIR}/scripts/bob_installer.py"
EXPORT_CMD="${SCRIPT_DIR}/Export_DB_For_New_Mac.command"
PLAN_DIR="${SCRIPT_DIR}/logs/quarterly_sync"

if [ -x "${SCRIPT_DIR}/.venv/bin/python" ]; then
  PYTHON_BIN="${SCRIPT_DIR}/.venv/bin/python"
else
  PYTHON_BIN="$(command -v python3)"
fi

echo "=================================================================="
echo "🚀 IBM FlashSystem / SVC 知識庫 - 每季審核後一鍵入庫工具"
echo "=================================================================="

if [ ! -f "${SYNC_PY}" ]; then
  echo "❌ 找不到核心腳本：${SYNC_PY}"
  exit 1
fi

LATEST_PLAN="${1:-}"
if [ -z "${LATEST_PLAN}" ] && [ -d "${PLAN_DIR}" ]; then
  LATEST_PLAN="$(ls -1 "${PLAN_DIR}"/pending_plan_*.json 2>/dev/null | sort | tail -n 1 || true)"
fi

if [ -z "${LATEST_PLAN}" ] || [ ! -f "${LATEST_PLAN}" ]; then
  echo "⚠️  找不到任何待審核清單 (${PLAN_DIR}/pending_plan_*.json)。"
  echo "💡 請先執行官網探測：${PYTHON_BIN} ${SYNC_PY} scan --no-email"
  exit 1
fi

REPORT_FILE="${LATEST_PLAN/pending_plan_/report_}"
REPORT_FILE="${REPORT_FILE%.json}.md"

echo "📋 使用待審核清單：${LATEST_PLAN}"
if [ -f "${REPORT_FILE}" ]; then
  echo "📄 對應閱讀報告  ：${REPORT_FILE}"
fi
"${PYTHON_BIN}" -c "import json,sys; d=json.load(open(sys.argv[1], encoding='utf-8')); c=d.get('candidates',[]); app=sum(1 for x in c if x.get('approved',True)); print(f'📊 待執行核准項目：{app} / {len(c)} 項')" "${LATEST_PLAN}"
echo ""

if [ -t 0 ]; then
  read -r -p "確認開始下載、歸檔舊版紅皮書、更新向量庫並重建 FTS5？(y/N): " CONFIRM
  case "${CONFIRM}" in
    y|Y|yes|YES) ;;
    *)
      echo "已取消執行。"
      exit 0
      ;;
  esac
fi

"${PYTHON_BIN}" "${SYNC_PY}" apply --plan "${LATEST_PLAN}"

if [ -f "${INSTALLER_PY}" ]; then
  echo ""
  echo "🔎 正在執行資料庫完整性健檢..."
  "${PYTHON_BIN}" "${INSTALLER_PY}" verify --target-dir "${SCRIPT_DIR}" || true
fi

if [ -t 0 ] && [ -x "${EXPORT_CMD}" ]; then
  echo ""
  read -r -p "是否順便啟動 Export_DB_For_New_Mac.command 打包 4 大資產給 IBM Bob？(y/N): " DO_EXPORT
  case "${DO_EXPORT}" in
    y|Y|yes|YES)
      "${EXPORT_CMD}"
      ;;
    *)
      echo "ℹ️  略過匯出；日後隨時可雙擊 Export_DB_For_New_Mac.command 同步至 IBM Bob。"
      ;;
  esac
fi

if [ -t 0 ]; then
  echo ""
  read -r -p "按 Enter 鍵關閉視窗..." _
fi
