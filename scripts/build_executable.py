"""
IBM FlashSystem 專家系統 - 可執行檔自動化建置腳本 (Automated Builder)
支援將專案編譯為 macOS 獨立 Portable 目錄，並整合 Web 靜態資源與啟動腳本。
"""

import os
import sys
import shutil
import subprocess
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DIST_ROOT = PROJECT_ROOT / "dist"
OUTPUT_PORTABLE_DIR = DIST_ROOT / "IBM_FlashSystem_KB_Portable"

def check_dependencies():
    """檢查打包所需之依賴工具"""
    try:
        import PyInstaller
        print(f"  [環境] 已偵測到 PyInstaller 版本: {PyInstaller.__version__}")
    except ImportError:
        print("❌ 未安裝 PyInstaller！請在終端執行以下指令進行安裝：")
        print(f"    {sys.executable} -m pip install pyinstaller")
        sys.exit(1)

def run_pyinstaller():
    """調用 PyInstaller 依據 spec 規格進行編譯"""
    print("\n📦 正在啟動 PyInstaller 編譯作業...")
    spec_file = PROJECT_ROOT / "flashsystem_kb.spec"
    if not spec_file.exists():
        print(f"❌ 找不到規格檔: {spec_file}")
        sys.exit(1)

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        str(spec_file),
        "--noconfirm",
        "--clean"
    ]
    res = subprocess.run(cmd, cwd=PROJECT_ROOT)
    if res.returncode != 0:
        print(f"❌ PyInstaller 編譯失敗，代碼: {res.returncode}")
        sys.exit(res.returncode)
    print("✅ PyInstaller 二進位核心編譯完成！")

def assemble_portable_package():
    """組合最終綠色可攜安裝包"""
    print("\n📁 正在組裝獨立發布資料夾...")
    bundle_src = DIST_ROOT / "flashsystem-kb-bundle"
    if not bundle_src.exists():
        print(f"❌ 找不到編譯產出目錄: {bundle_src}")
        sys.exit(1)

    if OUTPUT_PORTABLE_DIR.exists():
        shutil.rmtree(OUTPUT_PORTABLE_DIR)
    OUTPUT_PORTABLE_DIR.mkdir(parents=True, exist_ok=True)

    # 1. 複製核心二進位檔與相依動態庫
    print("  -> 複製二進位引擎至 Portable 目錄...")
    for item in bundle_src.iterdir():
        dest = OUTPUT_PORTABLE_DIR / item.name
        if item.is_dir():
            shutil.copytree(item, dest)
        else:
            shutil.copy2(item, dest)

    # 2. 複製 static 前端資源
    static_src = PROJECT_ROOT / "static"
    if static_src.exists() and not (OUTPUT_PORTABLE_DIR / "static").exists():
        print("  -> 複製 Web 前端資源...")
        shutil.copytree(static_src, OUTPUT_PORTABLE_DIR / "static")

    # 3. 建立一鍵啟動腳本 run.sh
    run_sh = OUTPUT_PORTABLE_DIR / "run.sh"
    with open(run_sh, "w", encoding="utf-8") as f:
        f.write("#!/bin/bash\n")
        f.write("cd \"$(dirname \"$0\")\"\n")
        f.write("echo \"🚀 正在啟動 IBM FlashSystem 專家服務台...\"\n")
        f.write("./flashsystem-kb\n")
    run_sh.chmod(0o755)

    # 4. 建立使用者說明文件
    readme = OUTPUT_PORTABLE_DIR / "使用說明.md"
    with open(readme, "w", encoding="utf-8") as f:
        f.write("# IBM FlashSystem 專家系統 (可攜獨立版)\n\n")
        f.write("## 🚀 快速啟動\n")
        f.write("1. 雙擊執行 `run.sh`（或在終端機執行 `./flashsystem-kb`）。\n")
        f.write("2. 系統將自動為您開啟瀏覽器頁面 (`http://127.0.0.1:8888`)。\n")
        f.write("3. 首次使用時，請點擊畫面右上角的「⚙️ 設定 API Key」，填入您的 Google Gemini 或 OpenAI API Key 即可開始使用！\n\n")
        f.write("## 📂 向量資料庫說明\n")
        f.write("- 本程式預設讀取同目錄下的 `vector_db` 資料夾。\n")
        f.write("- 當您取得更新版資料庫時，只需將新的 `vector_db` 資料夾覆蓋至本程式目錄即可。\n")

    print(f"\n🎉 綠色可攜安裝包組裝完成！\n發布路徑: {OUTPUT_PORTABLE_DIR}")

def main():
    check_dependencies()
    run_pyinstaller()
    assemble_portable_package()

if __name__ == "__main__":
    main()
