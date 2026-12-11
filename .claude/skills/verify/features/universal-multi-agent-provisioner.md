# 跨智能體配置與統一 CLI 驅動驗證 (Universal Multi-Agent Provisioner & CLI)

本功能驗證通用雙軌 RAG 套件之跨 AI Agent（Claude Code, OpenAI Codex, Antigravity, IBM Bob, Cursor/Windsurf）一鍵配置引擎與 `universal-rag` 統一 CLI 命令列介面。

## Sub-features

- `PROV-01`：`universal-rag install --agent all` 於目標專案目錄自動產生所有支援 Agent 之專屬 MCP 設定與規則檔案。
- `PROV-02`：單一 Agent 針對性安裝（如 `--agent claude`、`--agent bob`、`--agent cursor`）。
- `PROV-03`：非破壞性更新與冪等性（已存在之自訂規則不被覆寫，重複執行不會重複追加）。
- `CLI-01`：終端機執行 `cli.py search <query>` 直接呼叫雙軌檢索（輸出 PDF 頁碼與網頁出處）。
- `CLI-02`：終端機執行 `cli.py stats` 與 `cli.py audit`。

## How to get to it (user POV)

- 終端機命令：`.venv/bin/python universal-rag-template/cli.py install --agent <target>`
- 終端機檢索：`.venv/bin/python universal-rag-template/cli.py search "<關鍵詞>"`
- 自動偵測：`.venv/bin/python universal-rag-template/cli.py install --agent auto`

## Driving it with verify_harness.py

### Preconditions:
專案具備 `.venv/bin/python`，且存在臨時測試目標目錄。

### 步驟 1：驅動跨 Agent 一鍵配置並驗證檔案完整度
```bash
TEST_DIR=$(mktemp -d /tmp/verify-prov-XXXXXX)
.venv/bin/python universal-rag-template/cli.py install --dir "$TEST_DIR" --agent all
```
**可觀察結果：**
- `$TEST_DIR/CLAUDE.md` 與 `$TEST_DIR/claude.json` 建立（Claude Code 適配）。
- `$TEST_DIR/.bob/mcp.json` 與 `$TEST_DIR/.bob/rules/` 建立（IBM Bob 適配）。
- `$TEST_DIR/AGENTS.md` 與 `$TEST_DIR/codex.json` 建立（OpenAI Codex 適配）。
- `$TEST_DIR/mcp_config.json` 與 `$TEST_DIR/.agents/` 建立（Antigravity 適配）。
- `$TEST_DIR/.cursor/mcp.json` 與 `$TEST_DIR/.cursorrules` 建立（Cursor 適配）。

### 步驟 2：驅動終端機雙軌檢索驗證
```bash
.venv/bin/python universal-rag-template/cli.py search "叢集 Quorum 與資料遷移"
```
**可觀察結果：**
Exit Code 為 `0`，若知識庫有資料則輸出結構化檢索片段；若為空則輸出提示。

### 步驟 3：清理暫存目錄
```bash
rm -rf "$TEST_DIR"
```

## Gotchas

- 在 macOS 上，`/var` 與 `/tmp` 為 `/private/var` 與 `/private/tmp` 之符號連結，在進行路徑字串絕對相等比對時應使用 `.resolve()`。
- 若目標目錄已有同名 MCP 伺服器鍵名 `universal-rag-kb`，預設為安全合併，若需強制重寫須附加 `--force` 旗標。
