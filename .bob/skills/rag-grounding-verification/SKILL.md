---
name: rag-grounding-verification
description: 執行 IBM FlashSystem 知識庫之雙軌檢索、跨架構意圖消歧與原廠引述合規稽核標準流程。當需要測試 RAG 回答品質、驗證新入庫 PDF 手冊或除錯幻覺問題時啟動此技能。
---

# IBM FlashSystem RAG 檢索與原廠引述稽核技能指南

## 一、 標準驗證流程
1. **狀態確認**：呼叫 `get_kb_stats()` 確認隔離向量庫、PDF 手冊與 FTS5 索引皆已就緒。
2. **意圖消歧檢測**：呼叫 `check_query_ambiguity(query="...")` 檢查提問是否存在跨世代或硬體邊界衝突。
3. **雙軌檢索與原文核對**：搭配 `search_flashsystem_kb`、`read_pdf_pages` 與 `verify_cli_commands` 驗證檢索召回與指令正確性。
4. **原廠引述稽核**：呼叫 `audit_flashsystem_response(query="...", draft_answer="...")` 確認零禁用詞、零虛構旗標且具備完整頁碼來源。

## 二、 常用本機自動化測試指令
```bash
# 1. 執行 IBM Bob 移植與 9 項 MCP 工具整合測試
.venv/bin/python -m unittest tests/test_bob_migration.py -v

# 2. 執行 CLI 幻覺與廢棄指令回歸測試
.venv/bin/python -m unittest tests/test_chvolumegroup_suspend_hallucination.py tests/test_full_command_deprecation_audit.py -v
```
