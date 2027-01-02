---
name: ibm-kb-auto-sync
description: 知識庫自動化更新與維運技能：建立每週 IBM Support JSON API / Release Notes / Community 增量同步（防重入鎖與低優先權背景執行）、季度主知識庫安全更新流程，以及 macOS launchd（附 Linux cron/systemd 對照）排程安裝。
---

# 知識庫自動化更新與維運 (`ibm-kb-auto-sync`)

本技能負責讓專家系統在建置完成後持續保持最新狀態，同時嚴格守護第一層大型主向量庫不被背景爬蟲損壞。

## 核心更新策略

1. **每週動態增量同步（自動背景執行）**：
   - 透過 [templates/sync_support.py.tmpl](templates/sync_support.py.tmpl) 自動呼叫 `scripts/support_crawler.py` 直連 IBM Search JSON API 同步近 5 年 Security Bulletins / Flashes / Release Notes / APAR。
   - 僅更新第二層 `support_kb.sqlite3` / `support_vector_db` 與第三層 `community_qa.sqlite3` / `community_vector_db`。
   - 必須使用檔案鎖（`fcntl.flock`）防止重複執行，並透過 `nice -n 15` 降低系統負載。
2. **季度主知識庫更新（受控掃描 + 備份套用）**：
   - 掃描官方新版 Redbooks / Docs TOC 差異，先備份舊庫與 `manifest.json`，再透過 `Apply_Quarterly_KB_Update.command` 安全套用每 100 筆斷點增量切片。
3. **跨平台排程支援**：
   - **macOS 優先**：透過 [templates/install_launchd.sh.tmpl](templates/install_launchd.sh.tmpl) 安裝 `~/Library/LaunchAgents/com.ibm.<product_id>.support-sync.plist`。
   - **Linux 環境**：參照 [references/linux_cron_systemd.md](references/linux_cron_systemd.md) 設定 `systemd` timer 或 `crontab`。

## 執行步驟

1. 複製並適配腳本範本至目標專案：
   - [templates/sync_support.py.tmpl](templates/sync_support.py.tmpl) → `scripts/sync_ibm_support.py`
   - [templates/install_launchd.sh.tmpl](templates/install_launchd.sh.tmpl) → `scripts/install_support_sync_launchd.sh`（並將 `<PRODUCT_ID>` 替換為 `product_profile.yaml` 中的 `product.id`）
   - [templates/Apply_Quarterly_KB_Update.command.tmpl](templates/Apply_Quarterly_KB_Update.command.tmpl) → `Apply_Quarterly_KB_Update.command`（賦予執行權限 `chmod +x`）
2. 執行一次乾跑測試：`python scripts/sync_ibm_support.py --dry-run`，確認鎖檔機制、IBM Search 查詢設定與日誌路徑正常。
3. 依據 `product_profile.yaml` 中的 `sync_and_deploy.os_target`，向使用者提供或安裝排程設定。

## 驗收（完成條件）

- `scripts/sync_ibm_support.py --dry-run` 正常退出（exit code 0）且正確建立／釋放鎖檔。
- macOS 排程腳本 `install_support_sync_launchd.sh` 支援安裝與 `--uninstall` 乾淨移除。
- 確認任何自動同步腳本均未直接覆寫第一層主向量庫。
