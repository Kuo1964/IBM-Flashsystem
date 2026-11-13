# 全域統一儲存工程推論大腦導入計畫 (Implementation Plan)

## 1. 任務背景與問題陳述
目前系統在 CLI 與 Web UI（`web_app.py` ➔ `rag_core.py`）面對使用者諮詢時，存在思考邏輯與輸出深度的雙軌分裂。以 3-Site 複製為例，CLI 給出了包含 7 階段 SOP 與 6 大衝擊的白皮書級分析，而 Web UI 卻因提示詞粗暴分流而偏向退縮建議（勸退第三站點），且輸出了非原廠標準指令（如 `mkpartition`、`mkquorumapp`）。

此現象不僅存在於複製問題，亦存在於跨模組、跨版本與資料遷移等各類問題中。本計畫旨在透過 TDD（測試驅動開發）建立跨所有問題通用的儲存工程四步思維協議，並在獨立 Git Worktree 中完成重構、驗證與合併。

---

## 2. 測試縫隙 (Test Seams) 與可驗證規格

依據 TDD 規範，測試將建立在以下三個公共縫隙（Public Seams）上：

1. **思維結構縫隙 (Cognitive Structure Seam)**：
   - 介面：`prompts.build_antigravity_master_prompt(query, context, intent)` 與 `rag_core.RAGEngine.process_query(query)`
   - 驗證規格：面對任何領域的技術問題（複製、遷移、快照、升級、故障），產出的 Prompt 與思維鏈必須強制具備「通用的儲存工程四步推導結構」：
     1. 技術定性與微碼世代邊界 (Paradigm & Code Level)
     2. 底層機制與數據路徑推論 (Data Path & Mechanics)
     3. 生產衝擊與高可用空窗評估 (Blast Radius & Risks)
     4. 端到端實施與微碼指令合成 (Full SOP & Verification)
2. **微碼語法防偽縫隙 (CLI Syntax Integrity Seam)**：
   - 介面：`grounding_auditor.py` 與 `prompts.py`
   - 驗證規格：嚴格攔截非法指令（如 `mkpartition`、`mkquorumapp`、`lserrorlog`），強制校驗為合法官方指令（如 `mkstoragepartition`、IP Quorum 部署規範）。
3. **意圖不偏轉縫隙 (Intent Non-deflection Seam)**：
   - 介面：`prompts.is_underspecified_query`
   - 驗證規格：當問題具備明確架構技術主題（例如提及 3-site replication、volume mobility、safeguarded copy 等），系統不得因未提供硬體型號而誤判為模糊提問，不得隨意拆出逃避式的雙情境。

---

## 3. TDD 迭代執行計畫

### 階段 1：建立獨立 Git Worktree
- 建立分支：`feature/universal-cognitive-reasoning`
- 建立路徑：`worktrees/universal-cognitive-reasoning`

### 階段 2：Red 階段 (撰寫並執行失敗測試)
- 撰寫測試檔案：`tests/test_universal_cognitive_reasoning.py`
- 涵蓋多領域測試案例：
  - Case 1: 3-Site 複製與線路壅塞問題（驗證四步思維結構與拒絕自創指令）
  - Case 2: 跨系統資料遷移與 Volume Mobility 問題（驗證無中斷遷移因果分析）
  - Case 3: 模糊提問邊界判定（驗證不發生誤偏轉）
- 執行測試確認紅燈（Red）。

### 階段 3：Green 階段 (最小實作)
- 重構 `prompts.py`：注入通用的「儲存工程四步思維協議」，修訂微碼合法指令清單。
- 升級 `rag_core.py`：調整意圖分流與上下文合成，確保所有領域皆走通用的深思推導。
- 執行測試確認全綠（Green）。

### 階段 4：Refactor & 合併回 main
- 執行全量迴歸測試。
- 切換至主幹分支進行安全合併（Merge）。
- 清理 Worktree 與暫存環境。
