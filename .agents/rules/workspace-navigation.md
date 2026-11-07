---
description: IBM FlashSystem Knowledge_DB 工作區導航、精準檢索與工具呼叫規範（Harness² Invariant Edits）
globs: "**/*"
alwaysApply: true
---

# 工作區精準檢索與工具介面規範 (Workspace Navigation & Tool Guidance)

本規則由 **Harness² 任務層級遞迴（通用不變性修改 Invariant Edits）** 生成，旨在保護上下文視窗（Context Budget）並規範工具呼叫邊界。

## 1. 精準檢索與大型檔案隔離 (Scoped Search Guardrails)
* **禁止全目錄無差別掃描**：嚴禁在專案根目錄直接對 `*` 執行未過濾的 `grep` 或 `find`。
* **強制排除大型日誌與二進位資產**：檢索或讀取檔案時，必須明確略過以下高消耗路徑：
  * `db_trace.log`（約 384 MB，ChromaDB 追蹤日誌）
  * `cloudflared.log`（約 17 MB，通道連線日誌）
  * `trace.log`、`web_app.log`、`chroma_server.log`
  * `vector_db/`、`raw_data/`、`extracted_images/`、`backups/`、`worktrees/`
* **忽略根目錄歷史單次測試檔**：根目錄下的 `test_db*.py`、`test_parse*.py`、`patch_*.py` 為早期單次除錯腳本；正式自動化測試統一存放於 `tests/` 目錄下。

## 2. 核心模組職責映射 (Core Module Map)
進行功能修改或除錯時，請直接鎖定以下核心檔案：
* **中央提示詞與領域規則**：`prompts.py`（定義 `ANTIGRAVITY_MASTER_SYSTEM_PROMPT` 與意圖路由提示詞）
* **RAG 雙軌檢索與 ReAct 核心**：`rag_core.py`、`vector_store.py`
* **幻覺攔截與引述稽核**：`grounding_auditor.py`
* **跨架構意圖消歧中介層**：`universal_ambiguity_detector.py`
* **MCP 伺服器介面**：`mcp_server.py`（搭配 `mcp_config.json`）
* **Web 服務與稽核紀錄**：`web_app.py`、`auth.py`、`audit_logger.py`

## 3. 工具呼叫與測試規範 (Tool Interface & Verification)
* **虛擬環境一致性**：執行 Python 腳本或測試時，優先使用專案虛擬環境 `/Users/johnkuo/IBM_Flashsystem/Knowledge_DB/.venv/bin/python` 或對應之 `pytest`。
* **品質門檻**：任何修改皆須包含明確的 Python Type Hints 與繁體中文註解，並通過 `tests/` 目錄下的單元測試驗證。
