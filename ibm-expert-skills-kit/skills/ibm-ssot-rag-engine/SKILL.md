---
name: ibm-ssot-rag-engine
description: SSOT 中央推理與領域防幻覺引擎技能：自動從新產品手冊萃取 CLI 白名單、錯誤碼規則與歧義規則，建立單一真理來源 rag_core 引擎與多輪自主深度研究代理 (research_agent)，並對接 CLI 與 MCP Server，確保本地與 Web 回答完全一致。
---

# SSOT 中央推理、多輪研究代理與領域防幻覺引擎 (`ibm-ssot-rag-engine`)

本技能的核心目標是建立**單一真理來源（Single Source of Truth, SSOT）**：無論使用者透過本地 CLI、MCP（Antigravity / Bob / Claude / Cursor）或共用多產品 Web Portal 發問，所有入口都必須呼叫同一個 `rag_core.ask_expert()` 函式，杜絕多端答案分歧。

## 執行步驟

### 步驟 1：從已入庫手冊自動萃取領域防幻覺資產
檢索已建立的知識庫與官方文件，為目標產品產出 4 項關鍵防護資產：
1. **`CONTEXT.md`**：整理產品架構術語、機型／版本邊界與命名規範。
2. **`config/cli_allowlist.json`**：萃取官方手冊中出現的真實 CLI 指令與核心參數白名單，並整理常見幻覺指令對照寫入 `product_profile.yaml` 的 `grounding.cli_blocklist`。
3. **`config/ambiguity_rules.yaml`**：定義該產品的跨世代或跨架構衝突規則（例如舊版架構 vs. 新版政策式架構、不同版本不支援的功能邊界）。
4. **錯誤代碼與同義詞規則**：將產品專屬錯誤碼正則填入 `grounding.error_code_patterns`，縮寫與別名對照填入 `grounding.synonyms`。

### 步驟 2：佈建 SSOT 中央推理、多輪研究代理與防幻覺模組
依據範本建立並客製化以下模組：
- [templates/ambiguity_detector.py.tmpl](templates/ambiguity_detector.py.tmpl) → `universal_ambiguity_detector.py`（動態偵測跨架構歧義，必要時先釐清再回答）
- [templates/grounding_auditor.py.tmpl](templates/grounding_auditor.py.tmpl) → `grounding_auditor.py`（核對 CLI 白名單、攔截禁用指令、強制驗證原廠引述標籤）
- [templates/research_agent.py.tmpl](templates/research_agent.py.tmpl) → `research_agent.py`（多輪自主深度研究代理 `ProductResearchAgent`：支援 Gemini / OpenAI Function Calling 自主多角度檢索、官方 PDF 目錄掃描、PDF 原文連續翻閱、CLI 白名單核對與防幻覺強制重寫迴圈；由 `RESEARCH_AGENT_ENABLED` / `RESEARCH_MAX_ROUNDS` 控制開關）
- [templates/rag_core.py.tmpl](templates/rag_core.py.tmpl) → `rag_core.py`（同義詞擴展 + 主庫／Support／Community 分層檢索 + 可選多輪研究代理 + Grounding 強制審計 + `status_callback` SSE 進度回報）

### 步驟 3：建立本地雙入口與本機小模型備援策略
- [templates/cli.py.tmpl](templates/cli.py.tmpl) → `cli.py`（支援 `query`、`ingest`、`stats` 子命令）
- [templates/mcp_server.py.tmpl](templates/mcp_server.py.tmpl) → `mcp_server.py`（FastMCP 工具：`ask_expert`、`search_kb`、`get_kb_stats`）
- **本機輕量模型防漏標籤守則**：實戰發現 3B 等級本機模型（如 Ollama `llama3.2`）偶發漏附 `[來源: ...]` 標籤，必須由 `grounding_auditor.py` 在所有入口強制稽核告警，並於 Web 後台 BYOK 或 `SHARED_ENV_PATH` 支援動態切換 Gemini / OpenAI 雲端大模型以兼顧完全離線可用與高精準引用。
- **架構紅線**：`cli.py`、`mcp_server.py` 與 `web_app.py` 嚴禁各自拼裝 System Prompt 或繞過 `grounding_auditor.py`。

### 步驟 4：驗收（完成條件）
- `CONTEXT.md`、`config/cli_allowlist.json`、`config/ambiguity_rules.yaml` 皆已建立且非空。
- 執行 `python cli.py query "<產品代表性問題>"` 可回傳繁體中文專業解答，內含合法 `[來源: ...]` 標籤且通過 `grounding_auditor` 稽核。
- `mcp_server.py` 與 `cli.py` 呼叫同一問題時，檢索來源與核心技術結論一致。
