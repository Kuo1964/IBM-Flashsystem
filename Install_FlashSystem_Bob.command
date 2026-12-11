#!/usr/bin/env bash
# ==============================================================================
# IBM FlashSystem 專家系統 - 另一台 Mac (IBM Bob 版) 一鍵安裝執行程式
# 用法：在 macOS Finder 直接雙擊此檔案，或於終端執行 ./Install_FlashSystem_Bob.command
# 支援兩種情境：
#   1. 在專案資料夾內雙擊：直接於當前目錄完成環境與 IBM Bob 配置
#   2. 單獨拷貝（或連同外接硬碟資料庫包）至新 Mac 雙擊：自動下載專案、裝好環境並自動匯入資料庫
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_URL="${FLASHSYSTEM_REPO_URL:-https://github.com/Kuo1964/IBM-Flashsystem.git}"
PREFERRED_BRANCH="${FLASHSYSTEM_BRANCH:-feature/ibm-bob-migration}"
FALLBACK_BRANCH="main"
DEFAULT_INSTALL_DIR="${HOME}/IBM_FlashSystem_Bob"

echo "=================================================================="
echo "🚀 IBM FlashSystem 專家系統 (IBM Bob 版) - Mac 一鍵安裝程式"
echo "=================================================================="

# 1. 檢查基本前置工具 (python3 / git)
if ! command -v python3 >/dev/null 2>&1; then
  echo "❌ 找不到 python3！請先安裝 Python 3.10+（建議使用 Homebrew: brew install python@3.12）後重新雙擊此程式。"
  exit 1
fi

if ! command -v git >/dev/null 2>&1; then
  echo "❌ 找不到 git！請先安裝 Xcode Command Line Tools（執行 xcode-select --install）後重試。"
  exit 1
fi

# 2. 判斷執行模式：專案內執行 vs 獨立安裝程式執行
DB_SOURCE_DIR=""
if [ -f "${SCRIPT_DIR}/mcp_server.py" ]; then
  TARGET_DIR="${SCRIPT_DIR}"
  echo "📂 偵測到目前位於專案目錄內，將直接安裝於：${TARGET_DIR}"
else
  # 若與本程式同目錄下已經有 vector_db/chroma.sqlite3，自動視為外接硬碟資料庫包
  if [ -f "${SCRIPT_DIR}/vector_db/chroma.sqlite3" ]; then
    DB_SOURCE_DIR="${SCRIPT_DIR}"
    echo "💾 偵測到同目錄包含 FlashSystem 資料庫包：${DB_SOURCE_DIR}"
  fi

  if [ -t 0 ]; then
    echo ""
    read -r -p "請輸入安裝目標路徑 [直接按 Enter 使用預設 ${DEFAULT_INSTALL_DIR}]: " USER_TARGET
    TARGET_DIR="${USER_TARGET:-${DEFAULT_INSTALL_DIR}}"
  else
    TARGET_DIR="${DEFAULT_INSTALL_DIR}"
  fi
  # 展開 ~ 符號並去除拖曳路徑尾端空白
  TARGET_DIR="${TARGET_DIR/#\~/${HOME}}"
  TARGET_DIR="$(printf "%s" "${TARGET_DIR}" | sed 's/[[:space:]]*$//')"

  if [ ! -f "${TARGET_DIR}/mcp_server.py" ]; then
    echo "📥 正在從 GitHub 下載專案至 ${TARGET_DIR} ..."
    if git ls-remote --exit-code --heads "${REPO_URL}" "${PREFERRED_BRANCH}" >/dev/null 2>&1; then
      git clone -b "${PREFERRED_BRANCH}" "${REPO_URL}" "${TARGET_DIR}"
    else
      echo "ℹ️  遠端尚未建立 ${PREFERRED_BRANCH} 分支，自動切換下載 ${FALLBACK_BRANCH} 分支..."
      git clone -b "${FALLBACK_BRANCH}" "${REPO_URL}" "${TARGET_DIR}"
    fi
  else
    echo "✅ 偵測到既有的專案目錄：${TARGET_DIR}"
  fi
fi

# 3. 詢問是否指定外接硬碟資料庫來源（若尚未自動偵測到且為互動終端）
if [ -z "${DB_SOURCE_DIR}" ] && [ -t 0 ] && [ ! -f "${TARGET_DIR}/vector_db/chroma.sqlite3" ]; then
  echo ""
  echo "💡 若您已接上含資料庫的外接硬碟，可直接把資料庫資料夾拖曳到視窗內按 Enter 自動匯入；"
  read -r -p "   若想先裝完環境稍後再手動拷貝，請直接按 Enter 略過: " USER_DB_SRC
  if [ -n "${USER_DB_SRC:-}" ]; then
    # 清理 Finder 拖曳時可能帶入的單引號與反斜線跳脫空白
    USER_DB_SRC="${USER_DB_SRC#\'}"
    USER_DB_SRC="${USER_DB_SRC%\'}"
    USER_DB_SRC="${USER_DB_SRC//\\ / }"
    USER_DB_SRC="${USER_DB_SRC/#\~/${HOME}}"
    DB_SOURCE_DIR="$(printf "%s" "${USER_DB_SRC}" | sed 's/[[:space:]]*$//')"
  fi
fi

# 4. 呼叫核心安裝引擎 scripts/bob_installer.py（若目標 repo 尚未包含則回退內建安裝）
INSTALLER_PY=""
if [ -f "${TARGET_DIR}/scripts/bob_installer.py" ]; then
  INSTALLER_PY="${TARGET_DIR}/scripts/bob_installer.py"
elif [ -f "${SCRIPT_DIR}/scripts/bob_installer.py" ]; then
  INSTALLER_PY="${SCRIPT_DIR}/scripts/bob_installer.py"
fi

if [ -n "${INSTALLER_PY}" ]; then
  if [ -n "${DB_SOURCE_DIR}" ]; then
    python3 "${INSTALLER_PY}" install --target-dir "${TARGET_DIR}" --db-source "${DB_SOURCE_DIR}"
  else
    python3 "${INSTALLER_PY}" install --target-dir "${TARGET_DIR}"
  fi
else
  echo "⚙️  目標分支尚未包含 scripts/bob_installer.py，啟動內建標準安裝程序..."
  cd "${TARGET_DIR}"
  mkdir -p vector_db raw_data/pdfs raw_data/manual_docs .bob/rules .bob/skills scripts
  if [ ! -x ".venv/bin/python" ]; then
    python3 -m venv .venv
  fi
  .venv/bin/python -m pip install --upgrade pip
  if [ -f "requirements.txt" ]; then
    .venv/bin/pip install -r requirements.txt
  fi
  .venv/bin/pip install "fastembed>=0.2.0" "PyYAML>=6.0.0"

  if [ ! -f ".env" ]; then
    cat << 'EOF' > .env
VECTOR_DB_PATH=./vector_db
OLLAMA_HOST=http://localhost:11434
LLM_PROVIDER=gemini
GEMINI_API_KEY=
OPENAI_API_KEY=
EOF
  fi

  cat << 'EOF' > scripts/run_bob_mcp.sh
#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${PROJECT_ROOT}"
if [ -f "${PROJECT_ROOT}/.env" ]; then
  set -a
  source "${PROJECT_ROOT}/.env"
  set +a
fi
if [ -n "${VECTOR_DB_PATH:-}" ] && [[ "${VECTOR_DB_PATH}" != /* ]]; then
  export VECTOR_DB_PATH="${PROJECT_ROOT}/${VECTOR_DB_PATH#./}"
fi
export PYTHONPATH="${PROJECT_ROOT}${PYTHONPATH:+:${PYTHONPATH}}"
exec "${PROJECT_ROOT}/.venv/bin/python" "${PROJECT_ROOT}/mcp_server.py"
EOF
  chmod +x scripts/run_bob_mcp.sh

  cat << 'EOF' > .bob/mcp.json
{
  "mcpServers": {
    "ibm-flashsystem-kb": {
      "command": "./scripts/run_bob_mcp.sh",
      "args": [],
      "disabled": false,
      "alwaysAllow": [
        "search_flashsystem_kb",
        "inspect_redbook_toc",
        "read_pdf_pages",
        "verify_cli_commands",
        "audit_flashsystem_response",
        "check_query_ambiguity",
        "get_kb_stats",
        "ask_flashsystem_expert"
      ]
    }
  }
}
EOF
  echo "✅ 基礎環境與 IBM Bob MCP 設定已完成！請將資料庫拷貝至 ${TARGET_DIR}/vector_db 與 ${TARGET_DIR}/raw_data/。"
fi

# 5. 若是在 macOS 互動終端雙擊執行，於結束前暫停讓使用者閱讀報告
if [ -t 0 ]; then
  echo ""
  read -r -p "按 Enter 鍵關閉視窗..." _
fi
