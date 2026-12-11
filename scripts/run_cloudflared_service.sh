#!/usr/bin/env bash
# ==============================================================================
# IBM FlashSystem 專家系統 - Cloudflare Named Tunnel 常駐啟動腳本 (供 macOS launchd 呼叫)
# 說明：安全讀取專案 .env 中的 CLOUDFLARE_TUNNEL_TOKEN，並以 http2 協定常駐連線，
#       確保 macOS 睡眠喚醒後自動重連至同一固定公開網域。
# ==============================================================================
set -euo pipefail

# 確保 launchd 環境能找到 Homebrew 安裝的 cloudflared
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"

BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${ENV_FILE:-${BASE_DIR}/.env}"
ACTIVE_URL_FILE="${BASE_DIR}/docs/ACTIVE_URL.txt"

# 安全解析 .env 中的指定鍵值（不執行 shell eval，避免注入與洩漏機密）
read_env_value() {
    local key="$1"
    local file="$2"
    if [[ ! -f "${file}" ]]; then
        return 0
    fi
    local line
    line="$(grep -E "^[[:space:]]*${key}=" "${file}" | tail -n 1 || true)"
    if [[ -z "${line}" ]]; then
        return 0
    fi
    local val="${line#*=}"
    # 去除頭尾空白與單雙引號
    val="${val#"${val%%[![:space:]]*}"}"
    val="${val%"${val##*[![:space:]]}"}"
    val="${val%\"}"
    val="${val#\"}"
    val="${val%\'}"
    val="${val#\'}"
    printf '%s' "${val}"
}

CLOUDFLARE_TUNNEL_TOKEN="${CLOUDFLARE_TUNNEL_TOKEN:-$(read_env_value CLOUDFLARE_TUNNEL_TOKEN "${ENV_FILE}")}"
CLOUDFLARE_PUBLIC_URL="${CLOUDFLARE_PUBLIC_URL:-$(read_env_value CLOUDFLARE_PUBLIC_URL "${ENV_FILE}")}"

if [[ -z "${CLOUDFLARE_TUNNEL_TOKEN}" ]]; then
    echo "[ERROR] 未設定 CLOUDFLARE_TUNNEL_TOKEN（請於 ${ENV_FILE} 填入 Named Tunnel Token）" >&2
    exit 1
fi

CLOUDFLARED_BIN="$(command -v cloudflared || true)"
if [[ -z "${CLOUDFLARED_BIN}" && -x "/opt/homebrew/bin/cloudflared" ]]; then
    CLOUDFLARED_BIN="/opt/homebrew/bin/cloudflared"
fi
if [[ -z "${CLOUDFLARED_BIN}" ]]; then
    echo "[ERROR] 找不到 cloudflared 執行檔，請先透過 Homebrew 安裝：brew install cloudflared" >&2
    exit 1
fi

# 同步寫入固定公開網址至 docs/ACTIVE_URL.txt
if [[ -n "${CLOUDFLARE_PUBLIC_URL}" ]]; then
    mkdir -p "$(dirname "${ACTIVE_URL_FILE}")"
    {
        echo "PUBLIC_URL=${CLOUDFLARE_PUBLIC_URL}"
        echo "UPDATED_AT=$(date)"
    } > "${ACTIVE_URL_FILE}"
fi

echo "[$(date '+%Y-%m-%d %H:%M:%S')] 啟動 Cloudflare Named Tunnel (協定: auto [QUIC/HTTP2 自動容錯], 固定網址: ${CLOUDFLARE_PUBLIC_URL:-已配置})..."
exec "${CLOUDFLARED_BIN}" tunnel --no-autoupdate --protocol auto run --token "${CLOUDFLARE_TUNNEL_TOKEN}"
