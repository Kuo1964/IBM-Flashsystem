# 全域統一儲存工程推論大腦 (TDD 重構計畫)

## 🎯 任務目標
構建全系統通用的儲存工程認知推論大腦（Universal Storage Engineering Reasoning Engine），使系統無論面對何種問題（複製拓撲、資料遷移、故障排查、版本升級等），在 CLI、Web UI 與自動化通道皆產出思考邏輯、技術維度與原廠微碼語法一致的解答。

## 📋 實施階段與進度追蹤
- [x] **階段 1：Git Worktree 與環境隔離**
  - [x] 建立專屬分支 `feature/universal-cognitive-reasoning`
  - [x] 建立獨立工作樹目錄 `worktrees/universal-cognitive-reasoning`
- [x] **階段 2：TDD Red 階段 (測試先行)**
  - [x] 定義測試縫隙（Seams）與行為規格
  - [x] 撰寫 `tests/test_universal_cognitive_reasoning.py`（跨領域問題思維結構檢驗、非法指令阻斷驗證）
  - [x] 執行測試，確認失敗狀態（Red: 3 failures）
- [x] **階段 3：TDD Green 階段 (統一推論核心實作)**
  - [x] 在 `prompts.py` 植入「通用儲存工程四步思維協議 (Universal Storage Engineering Cognitive Protocol)」
  - [x] 強化微碼指令字典與指令防幻覺閉環閘門（補齊 `mkstoragepartition`、消除 `mkpartition` / `mkquorumapp`）
  - [x] 重構 `is_underspecified_query` 支援中英混合架構主題識別，消弭誤偏轉
  - [x] 在 `grounding_auditor.py` 實作自動指令語法清洗 `sanitize_and_correct_commands`
  - [x] 在 `rag_core.py` 輸出端掛載微碼語法與引述審查閘門
- [x] **階段 4：TDD Refactor & 驗證 (測試全綠)**
  - [x] 執行單元測試，驗證 4 項測試案例全部通過（Green: OK）
  - [x] 執行既有測試套件（`test_clarification_flow`, `test_full_command_deprecation_audit`）確認無迴歸
- [x] **階段 5：合併與收尾 (Merge to main)**
  - [x] 切換至 `main` 分支並整合驗證通過之成果（`git merge --no-ff`）
  - [x] 在 `main` 分支驗證 9 項測試全數通過（OK）
  - [x] 移除臨時 Worktree，保持工作目錄乾淨
