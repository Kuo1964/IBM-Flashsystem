# IBM 產品專家系統製造工廠 (`ibm-expert-skills-kit`)

> 如果您不熟悉 AI 代理或想看白話範例，請直接閱讀 **[白話新手使用說明書 (`USER_GUIDE.md`)](USER_GUIDE.md)**！

本套件將企業級 IBM 技術專家系統的完整建置流程封裝為 **6 個自包含、可攜式、且附帶泛化程式範本的 Skills**。

## 套件內含的 6 大技能

| 順序 | 技能名稱 | 職責 |
| :--- | :--- | :--- |
| 0 | `ibm-expert-factory` | **總指揮**：接收產品名稱、產生 `product_profile.yaml` 並依序串聯全流程（支援斷點續傳） |
| 1 | `ibm-kb-builder` | **公開資源探索與多層建庫**：自動找 IBM Docs、Redbooks PDF、Support/APAR 與 Community 並建立三層隔離庫 |
| 2 | `ibm-ssot-rag-engine` | **SSOT 中央推理與防幻覺**：自動萃取 CLI 白名單／錯誤碼／歧義規則，確保 CLI、MCP 與 Web 答案一致 |
| 3 | `ibm-portal-auth-admin` | **Web Portal 與企業治理**：FastAPI 串流網站、審核制註冊、JWT 即時撤銷、全量審計與 BYOK 金鑰管理 |
| 4 | `ibm-kb-auto-sync` | **知識庫自動更新**：每週 Support/Community 增量同步、季度主庫更新與 macOS `launchd`（附 Linux `cron`/`systemd`） |
| 5 | `ibm-expert-verify-deploy` | **驗收、發布與掛載**：三端一致性與安全回歸測試、Cloudflare Tunnel 發布、跨 Agent 一鍵設定與跨機匯出 |

## 快速安裝與驗證

```bash
# 1. 驗證套件完整性
python3 verify_skills_kit.py

# 2. 安裝到本機 Antigravity 全域（預設）
bash install_skills.sh

# 3. 檢查安裝狀態
bash install_skills.sh --check
```

若要安裝到其他工具或專案：
- Claude Code 全域：`bash install_skills.sh --target claude`
- 指定新專案資料夾：`bash install_skills.sh --target project --dir /path/to/new_project`
- IBM Bob 專案：`bash install_skills.sh --target bob --dir /path/to/new_project`
