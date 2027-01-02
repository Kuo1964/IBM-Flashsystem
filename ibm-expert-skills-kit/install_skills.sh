#!/usr/bin/env bash
# ==============================================================================
# IBM 產品專家系統製造工廠 (ibm-expert-skills-kit) 一鍵安裝與檢查工具
#
# 用法：
#   安裝到本機 Antigravity 全域（預設）：bash install_skills.sh
#   安裝到 Claude Code 全域：            bash install_skills.sh --target claude
#   安裝到指定新專案資料夾：             bash install_skills.sh --target project --dir /path/to/new_project
#   檢查安裝狀態：                       bash install_skills.sh --check
#   移除已安裝之 Skills：                bash install_skills.sh --uninstall
# ==============================================================================
set -euo pipefail

KIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC_SKILLS_DIR="${KIT_DIR}/skills"
TARGET="antigravity"
CUSTOM_DIR=""
ACTION="install"

SKILLS=(
  "ibm-expert-factory"
  "ibm-kb-builder"
  "ibm-ssot-rag-engine"
  "ibm-portal-auth-admin"
  "ibm-kb-auto-sync"
  "ibm-expert-verify-deploy"
)

while [[ $# -gt 0 ]]; do
  case "$1" in
    --target)
      TARGET="${2:-}"
      shift 2
      ;;
    --dir)
      CUSTOM_DIR="${2:-}"
      shift 2
      ;;
    --check)
      ACTION="check"
      shift
      ;;
    --uninstall)
      ACTION="uninstall"
      shift
      ;;
    -h|--help)
      sed -n '2,12p' "$0"
      exit 0
      ;;
    *)
      echo "❌ 不支援的參數：$1"
      exit 1
      ;;
  esac
done

case "${TARGET}" in
  antigravity)
    DEST_DIR="${HOME}/.gemini/config/skills"
    ;;
  claude)
    DEST_DIR="${HOME}/.claude/skills"
    ;;
  bob)
    if [[ -z "${CUSTOM_DIR}" ]]; then
      echo "❌ --target bob 需要搭配 --dir <專案資料夾>"
      exit 1
    fi
    DEST_DIR="${CUSTOM_DIR}/.bob/skills"
    ;;
  project)
    if [[ -z "${CUSTOM_DIR}" ]]; then
      echo "❌ --target project 需要搭配 --dir <專案資料夾>"
      exit 1
    fi
    DEST_DIR="${CUSTOM_DIR}/.agents/skills"
    ;;
  *)
    echo "❌ 不支援的目標平台：${TARGET}（可用：antigravity | claude | bob | project）"
    exit 1
    ;;
esac

if [[ "${ACTION}" == "check" ]]; then
  echo "🔍 檢查目標目錄：${DEST_DIR}"
  missing=0
  for skill in "${SKILLS[@]}"; do
    if [[ -f "${DEST_DIR}/${skill}/SKILL.md" ]]; then
      echo "  ✅ ${skill}"
    else
      echo "  ❌ ${skill}（尚未安裝）"
      missing=$((missing + 1))
    fi
  done
  if [[ ${missing} -eq 0 ]]; then
    echo "🎉 全部 6 個技能皆已正確安裝！"
    exit 0
  else
    echo "⚠️ 尚有 ${missing} 個技能未安裝。"
    exit 1
  fi
fi

if [[ "${ACTION}" == "uninstall" ]]; then
  for skill in "${SKILLS[@]}"; do
    rm -rf "${DEST_DIR:?}/${skill}"
    echo "🗑️  已移除：${DEST_DIR}/${skill}"
  done
  echo "✅ 移除完成。"
  exit 0
fi

mkdir -p "${DEST_DIR}"
for skill in "${SKILLS[@]}"; do
  rm -rf "${DEST_DIR:?}/${skill}"
  cp -R "${SRC_SKILLS_DIR}/${skill}" "${DEST_DIR}/${skill}"
  echo "✅ 已安裝：${skill} -> ${DEST_DIR}/${skill}"
done

echo ""
echo "🎉 全部 6 個 IBM 專家系統製造技能已安裝完成！"
echo "💡 下一步：打開任意新專案並輸入「請使用 ibm-expert-factory 幫我建立 <IBM 產品名稱> 專家系統」。"
