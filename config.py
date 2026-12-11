"""
IBM FlashSystem 專家系統 - 系統設定檔
包含 Ollama 模型設定、檔案路徑、切片參數與 Web Portal 服務 Port。
支援 100% 相對路徑解析與 Worktree 實體隔離（.env 優先載入，絕不誤連主系統向量庫）。
"""

import os
import sys
from pathlib import Path
from typing import Optional

# 判斷是否處於 PyInstaller 打包環境
IS_FROZEN: bool = getattr(sys, "frozen", False)
if IS_FROZEN:
    # 打包執行時，APP_DIR 為執行檔所在資料夾
    APP_DIR: Path = Path(sys.executable).resolve().parent
    BUNDLE_DIR: Path = Path(getattr(sys, "_MEIPASS", APP_DIR))
else:
    APP_DIR = Path(__file__).resolve().parent
    BUNDLE_DIR = APP_DIR

# 專案根目錄
BASE_DIR: Path = APP_DIR

# 本機使用者快取與預設目錄
LOCAL_DATA_DIR: Path = Path.home() / ".ibm_flashsystem_kb"


def _load_dotenv_files(env_files: list[Path]) -> None:
    """依序解析 .env 檔案並將尚未設定的鍵值載入 os.environ"""
    for env_file in env_files:
        if not env_file.exists():
            continue
        try:
            with open(env_file, "r", encoding="utf-8") as f:
                for line in f:
                    stripped = line.strip()
                    if stripped and not stripped.startswith("#") and "=" in stripped:
                        k, v = stripped.split("=", 1)
                        k, v = k.strip(), v.strip().strip("\"'")
                        if k and k not in os.environ:
                            os.environ[k] = v
        except Exception:
            pass


def _resolve_configured_path(raw_value: Optional[str], fallback: Path) -> Path:
    """解析環境變數路徑（支援相對於 BASE_DIR 之相對路徑與 ~ 展開）"""
    if not raw_value or not raw_value.strip():
        return fallback
    candidate = Path(raw_value.strip()).expanduser()
    if not candidate.is_absolute():
        return (BASE_DIR / candidate).resolve()
    return candidate.resolve()


# 必須在定位 VECTOR_DB_DIR 與 RAW_DATA_DIR 之前優先載入 .env（專案根目錄優先於家目錄）
_load_dotenv_files([BASE_DIR / ".env", LOCAL_DATA_DIR / ".env"])

# 資料夾與檔案路徑定義（支援環境變數 RAW_DATA_DIR 覆寫）
RAW_DATA_DIR: Path = _resolve_configured_path(os.getenv("RAW_DATA_DIR"), BASE_DIR / "raw_data")
RAW_PDF_DIR: Path = RAW_DATA_DIR / "pdfs"
RAW_URLS_FILE: Path = RAW_DATA_DIR / "web_urls.txt"
MANIFEST_FILE: Path = BASE_DIR / "manifest.json"
GLOBAL_VISITED_URLS_FILE: Path = RAW_DATA_DIR / "global_visited_urls.json"
GLOBAL_CONTENT_HASHES_FILE: Path = RAW_DATA_DIR / "global_content_hashes.json"

EXTRACTED_IMAGES_DIR: Path = LOCAL_DATA_DIR / "extracted_images"

# 智慧定位 VECTOR_DB_DIR
# 優先權：環境變數 VECTOR_DB_PATH > 專案/Worktree 同目錄下之獨立 vector_db > 家目錄下的向量庫
_env_vector_db = os.getenv("VECTOR_DB_PATH")
if _env_vector_db and _env_vector_db.strip():
    VECTOR_DB_DIR: Path = _resolve_configured_path(_env_vector_db, BASE_DIR / "vector_db")
elif (APP_DIR / "vector_db").exists() and (APP_DIR / "vector_db" / "chroma.sqlite3").exists():
    VECTOR_DB_DIR = (APP_DIR / "vector_db").resolve()
elif (LOCAL_DATA_DIR / "vector_db").exists() and (LOCAL_DATA_DIR / "vector_db" / "chroma.sqlite3").exists():
    VECTOR_DB_DIR = (LOCAL_DATA_DIR / "vector_db").resolve()
else:
    VECTOR_DB_DIR = (APP_DIR / "vector_db").resolve()

# 靜態資源目錄
STATIC_DIR: Path = BUNDLE_DIR / "static" if (BUNDLE_DIR / "static").exists() else APP_DIR / "static"

# 自動建立所需目錄
for directory in [RAW_DATA_DIR, RAW_PDF_DIR, LOCAL_DATA_DIR, EXTRACTED_IMAGES_DIR, VECTOR_DB_DIR]:
    directory.mkdir(parents=True, exist_ok=True)

# Ollama API 服務設定
OLLAMA_HOST: str = os.getenv("OLLAMA_HOST", "http://localhost:11434")

# Google Gemini 專家模型設定 (方案 A - Agentic Mode)
GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

# OpenAI 模型設定
OPENAI_API_KEY: str = os.getenv("OPENAI_API_KEY", "")
OPENAI_MODEL: str = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
OPENAI_BASE_URL: str = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")

LLM_PROVIDER: str = os.getenv("LLM_PROVIDER", "gemini")  # 可選: "gemini", "openai", "ollama"

# 本地模型名稱設定
EMBEDDING_MODEL: str = "nomic-embed-text"     # 文字向量化模型
LLM_MODEL: str = "llama3.2:latest"            # 本地備用推理模型
VISION_MODEL: str = "llama3.2-vision"         # 本地多模態技術圖表解析模型

# 雲端入口 Web Portal 伺服器設定
PORTAL_PORT: int = int(os.getenv("PORTAL_PORT", "8888"))
SERVER_HOST: str = os.getenv("SERVER_HOST", "0.0.0.0")

# 文本切片參數 (Chunking Configuration)
CHUNK_SIZE: int = 800         # 每個 Chunk 的字元數
CHUNK_OVERLAP: int = 150      # 重疊字元數以保持前後語意銜接

# 圖片過濾與解析設定
MIN_IMAGE_WIDTH: int = 150    # 過濾過小的圖解或圖標
MIN_IMAGE_HEIGHT: int = 150
