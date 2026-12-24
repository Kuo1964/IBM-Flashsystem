"""
IBM FlashSystem 專家系統 - 系統設定檔
包含 Ollama 模型設定、檔案路徑、切片參數與 Web Portal 服務 Port
"""

import os
import sys
from pathlib import Path

# 判斷是否處於 PyInstaller 打包環境
IS_FROZEN = getattr(sys, "frozen", False)
if IS_FROZEN:
    # 打包執行時，APP_DIR 為執行檔所在資料夾
    APP_DIR = Path(sys.executable).resolve().parent
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
else:
    APP_DIR = Path(__file__).resolve().parent
    BUNDLE_DIR = APP_DIR

# 專案根目錄
BASE_DIR = APP_DIR

# 資料夾與檔案路徑定義
RAW_DATA_DIR = BASE_DIR / "raw_data"
RAW_PDF_DIR = RAW_DATA_DIR / "pdfs"
RAW_URLS_FILE = RAW_DATA_DIR / "web_urls.txt"
MANIFEST_FILE = BASE_DIR / "manifest.json"
GLOBAL_VISITED_URLS_FILE = RAW_DATA_DIR / "global_visited_urls.json"
GLOBAL_CONTENT_HASHES_FILE = RAW_DATA_DIR / "global_content_hashes.json"

# 本機使用者快取與預設目錄
LOCAL_DATA_DIR = Path.home() / ".ibm_flashsystem_kb"
EXTRACTED_IMAGES_DIR = LOCAL_DATA_DIR / "extracted_images"

# 智慧定位 VECTOR_DB_DIR (優先權：環境變數 VECTOR_DB_PATH > 家目錄下的生產向量庫 > 執行檔同目錄下的 vector_db)
if os.getenv("VECTOR_DB_PATH"):
    VECTOR_DB_DIR = Path(os.getenv("VECTOR_DB_PATH")).resolve()
elif (LOCAL_DATA_DIR / "vector_db").exists() and (LOCAL_DATA_DIR / "vector_db" / "chroma.sqlite3").exists():
    VECTOR_DB_DIR = LOCAL_DATA_DIR / "vector_db"
elif (APP_DIR / "vector_db").exists() and (APP_DIR / "vector_db" / "chroma.sqlite3").exists():
    VECTOR_DB_DIR = APP_DIR / "vector_db"
else:
    VECTOR_DB_DIR = LOCAL_DATA_DIR / "vector_db"

# 靜態資源目錄
STATIC_DIR = BUNDLE_DIR / "static" if (BUNDLE_DIR / "static").exists() else APP_DIR / "static"

# 自動建立所需目錄
SUPPORT_SOURCES_FILE = RAW_DATA_DIR / "support_sources.json"
SUPPORT_SQLITE_PATH = Path(
    os.getenv("SUPPORT_SQLITE_PATH", str(LOCAL_DATA_DIR / "support_kb.sqlite3"))
).resolve()
SUPPORT_VECTOR_DB_DIR = Path(
    os.getenv("SUPPORT_VECTOR_DB_DIR", str(LOCAL_DATA_DIR / "support_vector_db"))
).resolve()
SUPPORT_SYNC_LOCK_FILE = LOCAL_DATA_DIR / "support_sync.lock"
SUPPORT_LOOKBACK_YEARS = int(os.getenv("SUPPORT_LOOKBACK_YEARS", "3"))
SUPPORT_MIN_VERSION = os.getenv("SUPPORT_MIN_VERSION", "8.4")
SUPPORT_LIVE_FETCH_ENABLED = os.getenv("SUPPORT_LIVE_FETCH_ENABLED", "true").lower() == "true"

# 第三層：獨立 IBM Community 社群 Q&A 參考庫（僅作非官方參考，與前兩層物理隔離）
COMMUNITY_SQLITE_PATH = Path(
    os.getenv("COMMUNITY_SQLITE_PATH", str(LOCAL_DATA_DIR / "community_qa.sqlite3"))
).resolve()
COMMUNITY_VECTOR_DB_DIR = Path(
    os.getenv("COMMUNITY_VECTOR_DB_DIR", str(LOCAL_DATA_DIR / "community_vector_db"))
).resolve()
COMMUNITY_SYNC_LOCK_FILE = LOCAL_DATA_DIR / "community_sync.lock"
COMMUNITY_QA_ENABLED = os.getenv("COMMUNITY_QA_ENABLED", "true").lower() == "true"

for directory in [
    RAW_DATA_DIR,
    RAW_PDF_DIR,
    LOCAL_DATA_DIR,
    EXTRACTED_IMAGES_DIR,
    VECTOR_DB_DIR,
    SUPPORT_VECTOR_DB_DIR,
    COMMUNITY_VECTOR_DB_DIR,
]:
    directory.mkdir(parents=True, exist_ok=True)

# 自動解析 .env 檔案 (支援專案根目錄與 ~/.ibm_flashsystem_kb/.env)
for env_file in [BASE_DIR / ".env", LOCAL_DATA_DIR / ".env"]:
    if env_file.exists():
        try:
            with open(env_file, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        k, v = line.split("=", 1)
                        k, v = k.strip(), v.strip().strip("\"'")
                        if k not in os.environ:
                            os.environ[k] = v
        except Exception:
            pass

# Ollama API 服務設定
OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://localhost:11434")

# Google Gemini 專家模型設定 (方案 A - Agentic Mode)
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

# OpenAI 模型設定
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")

LLM_PROVIDER = os.getenv("LLM_PROVIDER", "gemini")  # 可選: "gemini", "openai", "ollama"

# 本地模型名稱設定
EMBEDDING_MODEL = "nomic-embed-text"     # 文字向量化模型
LLM_MODEL = "llama3.2:latest"            # 本地備用推理模型
VISION_MODEL = "llama3.2-vision"         # 本地多模態技術圖表解析模型

# 雲端入口 Web Portal 伺服器設定
PORTAL_PORT = int(os.getenv("PORTAL_PORT", "8888"))
SERVER_HOST = os.getenv("SERVER_HOST", "0.0.0.0")









# 文本切片參數 (Chunking Configuration)
CHUNK_SIZE = 800         # 每個 Chunk 的字元數
CHUNK_OVERLAP = 150      # 重疊字元數以保持前後語意銜接

# 圖片過濾與解析設定
MIN_IMAGE_WIDTH = 150    # 過濾過小的圖解或圖標
MIN_IMAGE_HEIGHT = 150
