---
name: rag-grounding-verification
description: 執行 IBM FlashSystem 知識庫之雙軌檢索、跨架構意圖消歧（Ambiguity Detection）與原廠引述合規稽核（Grounding Audit）標準流程。當需要測試 RAG 回答品質、驗證新入庫 PDF 手冊或除錯幻覺問題時啟動此技能。
---

# IBM FlashSystem RAG 檢索與原廠引述稽核技能指南

本技能封裝了本專案的核心知識庫驗證管線，將 **Middleware（意圖消歧）**、**Tool Interface（向量與關鍵字檢索）** 與 **Guardrails（Grounding 稽核）** 串聯為標準化工作流。

## 一、 標準執行流程 (Verification Pipeline)

```mermaid
flowchart LR
    Q["輸入技術查詢"] --> AD["1. 意圖消歧檢測<br/>(universal_ambiguity_detector.py)"]
    AD --> RET["2. 雙軌混合檢索<br/>(vector_store.py / rag_core.py)"]
    RET --> GEN["3. 專家推理生成<br/>(prompts.py)"]
    GEN --> AUD["4. 原廠引述與禁用詞稽核<br/>(grounding_auditor.py)"]
```

### 步驟 1：跨架構意圖消歧檢測 (Middleware Hook)
* 檢查查詢是否涉及跨機型或跨世代架構衝突（例如同時詢問 NVMe 機箱與原生 SAS 擴充、或混淆 PBR 與傳統 Metro Mirror）。
* 對應模組：`universal_ambiguity_detector.py`。

### 步驟 2：雙軌檢索與智慧上下文隔離 (Memory & Retrieval)
* 透過 `vector_store.py` 結合 ChromaDB 語意檢索與精確料號/錯誤碼匹配。
* 確保啟用 **Smart Context Isolation**，在主題切換時清除前次厚重的 PDF 手冊上下文，防止跨主題污染。

### 步驟 3：原廠引述與 CLI 防幻覺稽核 (Guardrail Verification)
* 呼叫 `grounding_auditor.py` 檢查生成結果：
  1. 是否包含禁用指令（如 `chnodeip`、`lserrorlog`、`lsdate`）。
  2. 是否違反硬體物理限制（如建議第 3 個 Volume Mirror 副本或宣稱 FS7300 內建原生 SAS 埠）。
  3. 是否包含合法的 `[來源: xxx.pdf, 第 N 頁]` 標籤。

## 二、 常用驗證指令

### 1. 執行 `.agents` Harness 配置與防護欄探針檢查
```bash
/Users/johnkuo/IBM_Flashsystem/Knowledge_DB/.venv/bin/python \
  /Users/johnkuo/IBM_Flashsystem/Knowledge_DB/.agents/scripts/probe_agents_config.py
```

### 2. 執行單元測試套件
```bash
/Users/johnkuo/IBM_Flashsystem/Knowledge_DB/.venv/bin/python -m unittest \
  /Users/johnkuo/IBM_Flashsystem/Knowledge_DB/tests/test_agents_harness.py -v
```
