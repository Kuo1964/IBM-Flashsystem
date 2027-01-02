---
name: ibm-expert-verify-deploy
description: 跨端一致性驗收、對外發布與跨 Agent 掛載技能：執行 CLI / MCP / Web 三端回答一致性、每 100 筆斷點入庫、多產品共用 Portal 路由與防幻覺／認證安全回歸測試，配置 Cloudflare Tunnel 對外發布，並一鍵為 Antigravity、Claude Code、IBM Bob、Cursor 註冊 MCP 與跨機匯出打包。
---

# 跨端一致性驗收、發布與跨 Agent 掛載 (`ibm-expert-verify-deploy`)

本技能為工廠流水線的最後一道品質閘門，確保新產出的專家系統經過自動化驗證、可無縫掛載至共用多產品 Web Portal，並能讓各種 AI Agent 開箱即用。

## 執行步驟

### 步驟 1：佈建並執行自動化回歸測試
1. 依據範本建立測試套件：
   - [templates/test_consistency_and_grounding.py.tmpl](templates/test_consistency_and_grounding.py.tmpl) → `tests/test_consistency_and_grounding.py`（驗證 CLI / MCP / Web 共用 SSOT、禁用幻覺指令攔截、原廠引用標籤、跨版本正規化去重與每 100 筆原子斷點續傳）
   - [templates/test_auth_security.py.tmpl](templates/test_auth_security.py.tmpl) → `tests/test_auth_security.py`（驗證審核制 `pending` 擋關、連續失敗鎖定、停權撤銷舊 JWT）
   - [templates/test_multi_product_portal.py.tmpl](templates/test_multi_product_portal.py.tmpl) → `tests/test_multi_product_portal.py`（驗證共用 `portal_registry.yaml` 動態註冊、多產品路由解析與按產品隔離之歷史會話）
2. 執行測試並確認全部綠燈：
   ```bash
   .venv/bin/python -m unittest discover -s tests -v
   ```

### 步驟 2：跨 Agent 一鍵掛載（Multi-Agent Provisioner）
- 複製 [templates/provision_agents.py.tmpl](templates/provision_agents.py.tmpl) → `scripts/provision_agents.py` 並執行：
  ```bash
  .venv/bin/python scripts/provision_agents.py --agent all
  ```
- 自動為 `product_profile.yaml` 指定的目標 Agent 產生標準設定：
  - **Antigravity**：`mcp_config.json`、`AGENTS.md`
  - **Claude Code**：`.claude/mcp.json`、`CLAUDE.md`
  - **IBM Bob**：`.bob/mcp.json`
  - **Cursor**：`.cursor/mcp.json`

### 步驟 3：對外發布與跨機匯出（依設定選配）
- 若 `sync_and_deploy.cloudflare_tunnel_enabled: true`，佈建 [templates/run_cloudflared_service.sh.tmpl](templates/run_cloudflared_service.sh.tmpl) → `scripts/run_cloudflared_service.sh`。
- 佈建跨 Mac 資料庫匯出腳本 [templates/Export_DB_For_New_Mac.command.tmpl](templates/Export_DB_For_New_Mac.command.tmpl) → `Export_DB_For_New_Mac.command`，方便將三層向量庫打包遷移至另一台電腦。

## 驗收（完成條件）

- `tests/` 下所有自動化回歸測試 100% 通過。
- 目標 Agent 設定檔皆已生成且 JSON 語法合法，無硬編碼他人帳號路徑。
- 專案根目錄 `README.md` 已生成，完整列出啟動／掛載 Web Portal、查詢 CLI、核准帳號與排程管理指令。
