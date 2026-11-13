# 全域統一儲存工程推論大腦 (TDD 重構計畫)

## 🎯 任務目標
構建全系統通用的儲存工程認知推論大腦（Universal Storage Engineering Reasoning Engine），使系統無論面對何種問題（複製拓撲、資料遷移、故障排查、版本升級等），在 CLI、Web UI 與自動化通道皆產出思考邏輯、技術維度與原廠微碼語法一致的解答。

## 📋 實施階段與進度追蹤
- [ ] **階段 1：Git Worktree 與環境隔離**
  - [ ] 建立專屬分支 `feature/universal-cognitive-reasoning`
  - [ ] 建立獨立工作樹目錄 `worktrees/universal-cognitive-reasoning`
- [ ] **階段 2：TDD Red 階段 (測試先行)**
  - [ ] 定義測試縫隙（Seams）與行為規格
  - [ ] 撰寫 `tests/test_universal_cognitive_reasoning.py`（跨領域問題思維結構檢驗、非法指令阻斷驗證）
  - [ ] 執行測試，確認失敗狀態（Red）
- [ ] **階段 3：TDD Green 階段 (統一推論核心實作)**
  - [ ] 在 `prompts.py` 植入「通用儲存工程四步思維協議 (Universal Storage Engineering Cognitive Protocol)」
  - [ ] 強化微碼指令字典與指令防幻覺閉環閘門（補齊 `mkstoragepartition`、消除 `mkpartition` / `mkquorumapp`）
  - [ ] 重構 `rag_core.py` 消除粗暴的分流退縮與斷層檢索，確保統一經過消歧與架構深度推導
- [ ] **階段 4：TDD Refactor & 驗證 (測試全綠)**
  - [ ] 執行 pytest 驗證所有測試案例轉為綠燈（Green）
  - [ ] 驗證多領域問題（3-Site 複製、Volume 線上遷移、Safeguarded 快照、錯誤代碼）思維邏輯一致性
- [ ] **階段 5：合併與收尾 (Merge to main)**
  - [ ] 切換至 `main` 分支並整合驗證通過之成果
  - [ ] 移除臨時 Worktree，保持工作目錄乾淨
