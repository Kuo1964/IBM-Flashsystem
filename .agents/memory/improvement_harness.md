# Harness² 編排層級遞迴記憶：持久化經驗與改進配置 (Improvement Harness)

本檔案由 **Harness² 編排層級遞迴（Experience Reflector）** 自動維護，記錄從任務層級 Propose–Probe–Compose 實驗中提煉出具備執行證據支持的通用教訓（Evidence-Supported Lessons）。

---

## 迭代紀錄 #1（2026-10-20）：建立 `.agents` 8 大外圍元件基準

### 1. 觀察到的問題與執行證據 (Observed Signals & Evidence)
* **上下文污染風險（Context Bloat Signal）**：工作區根目錄存在 `db_trace.log`（384 MB）、`cloudflared.log`（17 MB）與 20 餘個早期單次除錯腳本（`test_db_*.py`、`patch_*.py`）。若缺乏明確的 `workspace-navigation.md` 規則，代理在執行搜尋時極易觸發 Token 暴增或誤讀過期測試邏輯。
* **領域防護欄隱性化（Implicit Guardrail Signal）**：專案雖然在 `prompts.py` 與 `grounding_auditor.py` 中擁有極為嚴謹的 IBM Storage Virtualize 知識邊界（如禁用 `chnodeip`、`lserrorlog`、限制 Volume Mirror 最多 2 副本、NVMe 機箱無原生 SAS 埠），但過去僅在執行時期對 Web/MCP 生效，未暴露於 `.agents/rules/` 與 `.agents/agents/` 供開發期 IDE Agent 遵循。

### 2. 探針對比與組合結論 (Probe & Compose Decision)
* **候選配置 A（通用不變性修改 Invariant Edits）**：透過 `.agents/rules/workspace-navigation.md` 與 `.agents/scripts/probe_agents_config.py`，達成 100% 大型日誌排除率與核心模組精準映射。
* **候選配置 B（領域特定修改 Domain-Specific Edits）**：透過 `.agents/rules/ibm-storage-guardrails.md`、`.agents/skills/rag-grounding-verification/SKILL.md` 與 `.agents/agents/storage-grounding-reviewer.md`，將 CLI 黑名單與硬體物理限制轉化為宣告式規則與專責審查子代理。
* **最終採用配置（Adopted Harness）**：無衝突組合候選配置 A 與候選配置 B（`COMPOSED_CANDIDATE_A_AND_B`）。

### 3. 可遷移之持久化法則 (Transferable Rules for Future Tasks)
1. **雙層防護同步原則**：凡是在 `prompts.py` 或 `grounding_auditor.py` 新增的硬體架構限制或禁用 CLI 指令，必須同步更新至 `.agents/rules/ibm-storage-guardrails.md`，並納入 `.agents/scripts/probe_agents_config.py` 的決定論探針斷言中。
2. **探針先行驗證原則**：由於專案 `.venv` 保持精簡未預裝 `pytest`，所有新增之單元測試必須相容 Python 標準庫 `unittest`，修改任何 `.agents` 元件後須執行 `.venv/bin/python -m unittest tests/test_agents_harness.py -v` 確保 8 大元件結構與規則覆蓋率維持 100%。
