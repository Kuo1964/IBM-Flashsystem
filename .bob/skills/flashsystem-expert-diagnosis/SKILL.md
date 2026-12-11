---
name: flashsystem-expert-diagnosis
description: 在 IBM Bob 中驅動完整 6 步 IBM FlashSystem 原廠專家查證與防幻覺閉環（雙軌檢索 → 紅皮書目錄定位 → PDF 連續精讀 → 9.1.0 CLI 旗標查證 → 四步協議生成 → Grounding 稽核）。當回答複雜架構設計、遷移 SOP、效能瓶頸或 CLI 排錯提問時啟動此技能。
---

# IBM FlashSystem 原廠專家深度診斷工作流 (IBM Bob 原生版)

本技能將原系統 `ResearchAgent` 的多輪自主研究能力無縫轉化為 IBM Bob 原生 MCP 查證閉環，完全免外部 Gemini/OpenAI API Key，直接由 Bob 自身模型執行深度架構推論並受原廠手冊強制錨定。

## 標準 6 步查證閉環

```mermaid
flowchart LR
    Q["技術提問"] --> S1["1. search_flashsystem_kb<br/>雙軌混合初檢"]
    S1 --> S2["2. inspect_redbook_toc<br/>定位紅皮書章節與頁碼"]
    S2 --> S3["3. read_pdf_pages<br/>連續精讀原文與限制表"]
    S3 --> S4["4. verify_cli_commands<br/>核對 9.1.0 CLI 合法旗標"]
    S4 --> S5["5. 依四步儲存工程協議<br/>撰寫帶頁碼出處之解答"]
    S5 --> S6["6. audit_flashsystem_response<br/>確定性防幻覺終審"]
    S6 -->|違反規則| S4
    S6 -->|通過| OUT["交付原廠級技術報告"]
```

### 步驟 1：雙軌混合初檢 (`search_flashsystem_kb`)
* 針對使用者提問拆解中英文關鍵詞，呼叫 `search_flashsystem_kb(query="...", top_k=8)`，同時取得 ChromaDB 語意片段與權威 PDF FTS5 BM25 精確結果。

### 步驟 2：紅皮書目錄定位 (`inspect_redbook_toc`)
* 涉及架構規範、比較表、遷移前提或限制條款時，呼叫 `inspect_redbook_toc(keywords=[...])` 鎖定對應官方紅皮書（`sg24*` / `redp*`）與準確章節頁碼。

### 步驟 3：連續頁碼精讀 (`read_pdf_pages`)
* 呼叫 `read_pdf_pages(pdf_name="...", start_page=..., end_page=...)` 連續翻閱原文（單次最多 8 頁），確保掌握完整前提與限制條款，杜絕切片斷章取義。

### 步驟 4：9.1.0 官方 CLI 與旗標核對 (`verify_cli_commands`)
* 報告中**每一個即將輸出的 Storage Virtualize CLI 指令**，必須先呼叫 `verify_cli_commands(command_names=[...])` 核對官方手冊真實名稱、頁碼與合法 `-flag` 參數清單。

### 步驟 5：依四步儲存工程協議草擬解答
* 嚴格遵循 `.bob/rules/flashsystem-cognitive-protocol.md`（技術定性與世代對照表 ➔ 底層數據路徑機制 ➔ 生產衝擊與空窗評估 ➔ 端到端 SOP 與止血調優方案）與 `.bob/rules/ibm-storage-guardrails.md`。
* 每個關鍵步驟與論點文末標註 `[來源: <檔名.pdf>, 第 <頁碼> 頁]`。

### 步驟 6：確定性防幻覺終審 (`audit_flashsystem_response`)
* 輸出前呼叫 `audit_flashsystem_response(query="...", draft_answer="...")`；若回報禁用指令或非法參數旗標，立即修正後重驗直至通過。
