"""
IBM FlashSystem 專家系統 - 金鑰管理器 (Key Manager)
支援 Google Gemini 與 OpenAI 雙模型 API Key 讀取、遮罩、驗證與本地持久化儲存 (BYOK)
"""

import os
from pathlib import Path
from typing import Dict, Optional

class KeyManager:
    """管理使用者個人 API Key 與當前使用之 LLM 提供者"""

    def __init__(self, config_path: Optional[Path] = None, use_os_env: bool = True):
        self.use_os_env = use_os_env
        if config_path is not None:
            self.config_path = Path(config_path)
        else:
            # 預設儲存於使用者家目錄之設定檔中
            local_dir = Path.home() / ".ibm_flashsystem_kb"
            local_dir.mkdir(parents=True, exist_ok=True)
            self.config_path = local_dir / ".env"
        
        self._ensure_config_exists()

    def _ensure_config_exists(self) -> None:
        """確保設定檔與所屬目錄存在"""
        if not self.config_path.parent.exists():
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.config_path.exists():
            self.config_path.touch()

    def mask_key(self, key: str) -> str:
        """對 API Key 進行遮罩顯示，保障資安安全"""
        if not key:
            return ""
        k = key.strip()
        if len(k) <= 8:
            return "*" * len(k)
        if k.startswith("AIzaSy"):
            return f"AIzaSy...{k[-4:]}"
        if k.startswith("sk-"):
            parts = k.split("-")
            prefix = parts[0] + "-" + parts[1] if len(parts) > 1 and parts[1] == "proj" else "sk"
            return f"{prefix}-...{k[-4:]}"
        return f"{k[:4]}...{k[-4:]}"

    def get_keys(self) -> Dict[str, str]:
        """讀取目前所有儲存的金鑰與 Active Provider"""
        env_vars: Dict[str, str] = {
            "gemini_api_key": "",
            "openai_api_key": "",
            "active_provider": "gemini"
        }

        if self.config_path.exists():
            try:
                with open(self.config_path, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if line and not line.startswith("#") and "=" in line:
                            k, v = line.split("=", 1)
                            k, v = k.strip(), v.strip().strip("\"'")
                            if k == "GEMINI_API_KEY":
                                env_vars["gemini_api_key"] = v
                            elif k == "OPENAI_API_KEY":
                                env_vars["openai_api_key"] = v
                            elif k == "LLM_PROVIDER":
                                env_vars["active_provider"] = v.lower()
            except Exception:
                pass

        # 若啟用環境變數且有值，以環境變數為準
        if self.use_os_env:
            if os.getenv("GEMINI_API_KEY"):
                env_vars["gemini_api_key"] = os.getenv("GEMINI_API_KEY", "")
            if os.getenv("OPENAI_API_KEY"):
                env_vars["openai_api_key"] = os.getenv("OPENAI_API_KEY", "")
            if os.getenv("LLM_PROVIDER"):
                env_vars["active_provider"] = os.getenv("LLM_PROVIDER", "").lower()

        return env_vars

    def get_active_provider(self) -> str:
        """取得當前啟用的 LLM 提供者 ('gemini' 或 'openai')"""
        return self.get_keys()["active_provider"]

    def set_active_provider(self, provider: str) -> None:
        """設定當前啟用的 LLM 提供者"""
        p = provider.strip().lower()
        if p not in ["gemini", "openai"]:
            p = "gemini"
        self._write_config_key("LLM_PROVIDER", p)
        if self.use_os_env:
            os.environ["LLM_PROVIDER"] = p

    def save_key(self, provider: str, key: str) -> None:
        """儲存指定提供者之 API Key 並同步至環境變數"""
        p = provider.strip().lower()
        k = key.strip()
        env_key_name = "GEMINI_API_KEY" if p == "gemini" else "OPENAI_API_KEY"
        self._write_config_key(env_key_name, k)
        if self.use_os_env:
            os.environ[env_key_name] = k

    def _write_config_key(self, key_name: str, value: str) -> None:
        """寫入單一環境變數鍵值至 .env 設定檔"""
        lines = []
        found = False

        if self.config_path.exists():
            with open(self.config_path, "r", encoding="utf-8") as f:
                for line in f:
                    stripped = line.strip()
                    if stripped and not stripped.startswith("#") and "=" in stripped:
                        k, _ = stripped.split("=", 1)
                        if k.strip() == key_name:
                            lines.append(f"{key_name}={value}\n")
                            found = True
                            continue
                    lines.append(line)

        if not found:
            lines.append(f"{key_name}={value}\n")

        with open(self.config_path, "w", encoding="utf-8") as f:
            f.writelines(lines)

    def get_masked_status(self) -> Dict[str, str]:
        """返回已遮罩之金鑰狀態字典，便於前端安全展示"""
        keys = self.get_keys()
        return {
            "gemini_masked": self.mask_key(keys["gemini_api_key"]),
            "openai_masked": self.mask_key(keys["openai_api_key"]),
            "active_provider": keys["active_provider"]
        }
