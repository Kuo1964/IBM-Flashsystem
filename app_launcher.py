"""
IBM FlashSystem 專家系統 - 可執行檔獨立啟動器 (Application Launcher)
專門作為打包二進位檔之主入口：支援自帶資料庫掛載、自動開啟瀏覽器與 Web API 服務。
"""

import os
import sys
import time
import argparse
import threading
import webbrowser
import uvicorn

import config
from key_manager import KeyManager
from web_app import app

def open_browser_delayed(url: str, delay: float = 1.2) -> None:
    """延遲開啟預設瀏覽器，確保 uvicorn 服務已就緒"""
    time.sleep(delay)
    try:
        webbrowser.open(url)
    except Exception as e:
        print(f"  [提示] 無法自動開啟瀏覽器，請手動前往: {url} ({e})")

def main():
    parser = argparse.ArgumentParser(description="IBM FlashSystem 專家知識庫系統 (Portable Web Edition)")
    parser.add_argument("--host", type=str, default="127.0.0.1", help="監聽主機位址 (預設 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8888, help="Web 服務連接埠 (預設 8888)")
    parser.add_argument("--no-browser", action="store_true", help="啟動後不自動開啟瀏覽器")
    args = parser.parse_args()

    km = KeyManager()
    status = km.get_masked_status()
    active_p = status["active_provider"]
    has_key = bool(status["gemini_masked"] if active_p == "gemini" else status["openai_masked"])

    print("=" * 65)
    print("🚀 IBM FlashSystem 企業級 AI 技術專家服務台 啟動中...")
    print(f"📂 向量資料庫路徑: {config.VECTOR_DB_DIR}")
    print(f"🌐 服務網址: http://{args.host}:{args.port}")
    print(f"🤖 當前主模型引擎: {active_p.upper()}")
    if has_key:
        active_key = status["gemini_masked"] if active_p == "gemini" else status["openai_masked"]
        print(f"🔑 當前已配置 API Key: {active_key}")
    else:
        print("⚠️  尚未配置 API Key！請在開啟的網頁右上角點擊「⚙️ 設定 API Key」輸入您的金鑰。")
    print("=" * 65)

    if not args.no_browser:
        t = threading.Thread(target=open_browser_delayed, args=(f"http://{args.host}:{args.port}",), daemon=True)
        t.start()

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")

if __name__ == "__main__":
    main()
