# 任務清單：跨主流 AI Agent 通用工具架構實作 (/architect Phase D)

- [x] 1. 【Ground】探索與接地各平台擴充機制與核心需求 <!-- id: 200 -->
    - [x] 1.1 盤點目標平台 (Claude Code, OpenAI Codex, Antigravity, IBM Bob, Cursor) 的 MCP 與規則標準 <!-- id: 201 -->
    - [x] 1.2 定義通用工具的核心邊界（RAG 檢索、動態 Profile、出處稽核、跨 Agent 技能注入） <!-- id: 202 -->
- [x] 2. 【Sketch】設計兩種結構截然不同的候選架構 (Exhaust Design Space) <!-- id: 203 -->
    - [x] 2.1 候選方案 A：獨立 PyPI / CLI + 一鍵式跨 Agent 註冊引擎 (`uvx / pipx universal-rag`) <!-- id: 204 -->
    - [x] 2.2 候選方案 B：專案級多型態適配器 (Polyglot Multi-Agent Adapter & Unified Spec) <!-- id: 205 -->
    - [x] 2.3 定義型別、公開介面與模組職責邊界 <!-- id: 206 -->
- [x] 3. 【Agree】綜合對比、介面深度評估與使用者決策確認 <!-- id: 207 -->
    - [x] 3.1 評估各平台開箱即用體驗、維護成本與擴充彈性 <!-- id: 208 -->
    - [x] 3.2 交付繁體中文架構規格書並獲得使用者 1.yes 2.yes 確認 <!-- id: 209 -->
- [x] 4. 【Implement】在 universal-rag-template 實作 Provisioner 與統一 CLI <!-- id: 210 -->
    - [x] 4.1 實作 `provisioner/` 核心抽象基底與 5 大適配器（Bob, Claude, Codex, Antigravity, Cursor） <!-- id: 211 -->
    - [x] 4.2 實作統一命令列入口 `cli.py`（支援 `install`, `mcp`, `ingest`, `search`, `stats`） <!-- id: 212 -->
    - [x] 4.3 建立標準打包規格 `pyproject.toml`（支援 `pip install` 與 `uvx` 入口） <!-- id: 213 -->
    - [x] 4.4 撰寫自動化測試 `tests/test_provisioner.py` 驗證所有 Agent 平台的檔案生成與規則正確性 <!-- id: 214 -->
    - [x] 4.5 執行驗證測試（全數 9 項測試通過）並提交更新至 GitHub Repo <!-- id: 215 -->
