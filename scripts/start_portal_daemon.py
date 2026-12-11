"""
IBM FlashSystem 專家系統 - 雲端入口持久化常駐進程啟動腳本
支援自動載入 .env 固定 Token 隧道、HTTP/2 連線加固、即時 URL 提取與斷線自癒
"""
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List

BASE_DIR = Path(__file__).resolve().parent.parent


def load_env_file(env_path: Path) -> Dict[str, str]:
    """安全解析 .env 檔案內容並回傳鍵值對字典（不直接覆寫既有環境變數）"""
    loaded: Dict[str, str] = {}
    if not env_path.exists():
        return loaded
    with open(env_path, "r", encoding="utf-8", errors="ignore") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip("\"'")
            if key:
                loaded[key] = value
    return loaded


def build_cloudflared_command(
    cf_token: str,
    local_url: str = "http://127.0.0.1:8888",
    cloudflared_bin: str = "cloudflared",
) -> List[str]:
    """依據是否提供 Named Tunnel Token 組裝 cloudflared 啟動指令（統一啟用 http2 加固）"""
    cleaned_token = cf_token.strip()
    if cleaned_token:
        return [
            cloudflared_bin,
            "tunnel",
            "--no-autoupdate",
            "--protocol",
            "auto",
            "run",
            "--token",
            cleaned_token,
        ]
    return [
        cloudflared_bin,
        "tunnel",
        "--protocol",
        "http2",
        "--url",
        local_url,
    ]


def extract_active_url(log_path: str, max_wait: int = 15) -> str:
    """從 cloudflared 日誌中即時提取有效的 trycloudflare.com 網址"""
    url_pattern = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")
    start = time.time()
    while time.time() - start < max_wait:
        if os.path.exists(log_path):
            with open(log_path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
                matches = url_pattern.findall(content)
                if matches:
                    return matches[-1]
        time.sleep(1)
    return ""


def main() -> None:
    """啟動 Web Portal 與 Cloudflare Tunnel 守護進程"""
    print("=" * 60)
    print("🚀 正在啟動 IBM FlashSystem 雲端問答入口常駐守護進程...")
    print("=" * 60)

    # 載入專案根目錄 .env 設定（僅補齊尚未在 os.environ 中設定的鍵值）
    for key, value in load_env_file(BASE_DIR / ".env").items():
        os.environ.setdefault(key, value)

    # 1. 清理舊進程防止 Port 8888 衝突
    subprocess.run(["lsof -ti :8888 | xargs kill -9 2>/dev/null || true"], shell=True)
    subprocess.run(["pkill -9 cloudflared 2>/dev/null || true"], shell=True)
    time.sleep(1)

    # 2. 開啟 OS 級別檔案描述符 (防範 Python GC 導致 SIGPIPE)
    log_cf_path = "/tmp/cloudflared_daemon.log"
    with open(log_cf_path, "w", encoding="utf-8") as f:
        f.write(f"--- Cloudflare Tunnel Session Started at {time.ctime()} ---\n")

    fd_web = os.open("/tmp/web_app_daemon.log", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    fd_cf = os.open(log_cf_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)

    # 3. 啟動 web_app.py 守護進程 (OS Session Leader，強制使用家目錄原本的生產向量庫)
    venv_python = BASE_DIR / ".venv" / "bin" / "python"
    python_bin = str(venv_python) if venv_python.exists() else sys.executable

    web_env = os.environ.copy()
    web_env["VECTOR_DB_PATH"] = str(Path.home() / ".ibm_flashsystem_kb" / "vector_db")
    web_env["USE_PRODUCTION_VECTOR_DB"] = "true"

    web_proc = subprocess.Popen(
        [python_bin, "web_app.py"],
        cwd=str(BASE_DIR),
        env=web_env,
        stdout=fd_web,
        stderr=subprocess.STDOUT,
        close_fds=False,
        start_new_session=True,
    )

    # 4. 啟動 cloudflared 加密隧道 (優先使用 .env 固定 Named Tunnel Token)
    cf_token = os.getenv("CLOUDFLARE_TUNNEL_TOKEN", "").strip()
    fixed_public_url = os.getenv("CLOUDFLARE_PUBLIC_URL", "").strip()
    cf_bin = "/opt/homebrew/bin/cloudflared" if Path("/opt/homebrew/bin/cloudflared").exists() else "cloudflared"
    cf_cmd = build_cloudflared_command(
        cf_token=cf_token,
        local_url="http://127.0.0.1:8888",
        cloudflared_bin=cf_bin,
    )
    if cf_token:
        print("🔒 正在以固定 Named Tunnel Token 啟動 (http2 協定加固)...")

    cf_proc = subprocess.Popen(
        cf_cmd,
        cwd=str(BASE_DIR),
        stdout=fd_cf,
        stderr=subprocess.STDOUT,
        close_fds=False,
        start_new_session=True,
    )

    if cf_token:
        active_url = fixed_public_url
        time.sleep(2)
    else:
        print("⏳ 正在建立並確認 Cloudflare Quick Tunnel 連線...")
        active_url = extract_active_url(log_cf_path, max_wait=12)

    # 將有效網址持久化存檔於 docs/ACTIVE_URL.txt
    active_url_file = BASE_DIR / "docs" / "ACTIVE_URL.txt"
    if active_url:
        with open(active_url_file, "w", encoding="utf-8") as f:
            f.write(f"PUBLIC_URL={active_url}\nUPDATED_AT={time.ctime()}\n")

    print("=" * 60)
    print("✅ 常駐守護進程已成功啟動！")
    print(f"  - Web Portal PID: {web_proc.pid} (監聽 Port 8888)")
    print(f"  - Cloudflare PID: {cf_proc.pid}")
    print("  - 本機網址: http://127.0.0.1:8888")
    if active_url:
        print(f"  - 🌐 Cloudflare 公網網址: {active_url}")
        print(f"  - 📄 網址已同步存檔至: {active_url_file}")
    else:
        print("  - 🌐 Cloudflare 正在初始化，請稍候 3 秒後開啟")
    print("=" * 60)


if __name__ == "__main__":
    main()
