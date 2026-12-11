# IBM FlashSystem 專家系統 — IBM Bob 獨立 Worktree 使用指南

本目錄 (`worktrees/ibm-bob`，分支 `feature/ibm-bob-migration`) 為 **IBM FlashSystem & Storage Virtualize 專家系統** 的 **IBM Bob 原生深度移植版**，與主工作樹達成 100% 物理隔離（獨立 `.venv`、獨立 16 GB ChromaDB、獨立 5.6 GB 官方 PDF、獨立 24 MB FTS5 索引與獨立 `.env`）。

---

## 一、 如何在 IBM Bob 中開啟與啟用

1. 啟動 **IBM Bob**，選擇 **Open Folder / Workspace** 並開啟此目錄：
   ```text
   <專案根目錄>/worktrees/ibm-bob
   ```
2. IBM Bob 會自動掃描並載入專案根目錄下的 `.bob/` 配置：
   * `.bob/mcp.json`：透過 `./scripts/run_bob_mcp.sh` 自動啟動獨立虛擬環境中的 `mcp_server.py`。
   * `.bob/rules/`：自動載入四步儲存工程思維協議、NVMe/SAS 硬體物理邊界與零容忍 CLI 禁用清單。
   * `.bob/skills/`：自動註冊 `flashsystem-expert-diagnosis` 與 `rag-grounding-verification` 兩項專家技能。

---

## 二、 IBM Bob 可用之 9 項原廠專家 MCP 工具

| MCP 工具名稱 | 免外部 API Key | 用途說明 |
| :--- | :---: | :--- |
| `search_flashsystem_kb` | ✅ | ChromaDB 語意向量 + 權威 PDF FTS5 BM25 雙軌混合檢索 |
| `inspect_redbook_toc` | ✅ | 搜尋 200+ 本 IBM 紅皮書書名與章節目錄，精準定位頁碼 |
| `read_pdf_pages` | ✅ | 直接連續翻閱指定官方 PDF 頁碼全文（最多 8 頁）或關鍵字定位 |
| `verify_cli_commands` | ✅ | 核對 9.1.0 官方 CLI 手冊真實指令名稱、頁碼與合法 `-flag` 旗標 |
| `audit_flashsystem_response` | ✅ | 對草稿回覆執行確定性防幻覺、廢棄指令與來源引述終審 |
| `check_query_ambiguity` | ✅（選配增強） | 檢測提問是否存在跨世代或硬體邊界衝突 |
| `get_kb_stats` | ✅ | 回報當前隔離向量庫路徑、PDF 數量與 FTS5 索引狀態 |
| `trigger_kb_ingestion` | ✅ | 掃描 `raw_data/pdfs/` 與 `web_urls.txt` 執行增量建庫 |
| `ask_flashsystem_expert` | 需 Gemini/OpenAI Key | 雙軌相容保留：調用原本 `rag_core.py` 獨立推理引擎 |

> **💡 推薦用法**：在 IBM Bob 中直接讓 Bob 依循 `flashsystem-expert-diagnosis` 技能，由 Bob 自己的大模型驅動前 7 項工具完成多輪自主研究與終審，**完全無需消耗額外的 Gemini/OpenAI API 額度**。

---

## 三、 建議測試提問範例

在 IBM Bob 開啟本工作區後，可直接輸入以下高難度架構題驗證完整 6 步閉環：
> 請使用 `flashsystem-expert-diagnosis` 技能，比較傳統 3-Site HyperSwap 與新世代 PBHA + PBR 的架構差異、轉換期間的 HA 空窗風險，並提供經過官方 9.1.0 手冊驗證的 `mkreplicationpolicy` 合法指令與頁碼出處。

---

## 四、 隔離環境維護與測試

```bash
# 驗證獨立隔離環境、9 項 MCP 工具與防幻覺審計
.venv/bin/python -m unittest tests/test_bob_migration.py -v

# 驗證 MCP 啟動腳本無異常
./scripts/run_bob_mcp.sh < /dev/null
```
