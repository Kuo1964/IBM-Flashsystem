# 跨電腦與跨 AI 智能體導入可行性研析及落地計畫 (Implementation Plan)

## 📌 1. 核心結論 (Executive Summary)

**結論：不能直接開箱即用 (Cannot run directly out-of-the-box)。**

若直接將目前 GitHub 上的 repo `git clone` 至全新電腦，並嘗試直接在其他 AI 智能體（如 Claude Desktop、Cursor、Dify、自建 Agent）中導入，**必然會立即拋出錯誤並中斷**。

主要原因並非程式邏輯問題，而是存在**「資料庫未進 Git」、「絕對路徑寫死」、「環境金鑰遺失」以及「Embedding 向量維度綁定」**四大阻斷點。只要依據本計畫實施最小化改造（預計約 10~15 分鐘），即可實現跨平台流暢導入。

---

## 🚫 2. 四大阻斷點深度剖析 (Why it fails out-of-the-box)

| 阻斷點 | 具體原因 | 影響後果 |
| :--- | :--- | :--- |
| **1. 向量庫與資料未納管** | `.gitignore` 明確排除了 `vector_db/`、`raw_data/pdfs/`、`raw_data/extracted_images/`、`*.sqlite3`。 | 新電腦 clone 後是一個**沒有任何技術文檔向量與原始資料的「空殼」**。檢索時必定回傳「未找到資料」或查無 Collection。 |
| **2. 硬編碼絕對路徑** | 1. `mcp_config.json` 寫死 `/Users/johnkuo/Library/CloudStorage/.../.venv/bin/python`<br>2. `vector_db` 是一個指向 `/Users/johnkuo/.ibm_flashsystem_kb/vector_db` 的軟連結。 | 新電腦上使用者名稱或路徑不同，AI 智能體呼叫 MCP 時直接報錯 `No such file or directory`；軟連結斷裂導致找不到向量庫。 |
| **3. Embedding 向量維度相容性** | 專案預設使用 `nomic-embed-text`（768 維度）。若使用者所指的「新的 RAG 資料庫」是別的模型生成的（例如 OpenAI `text-embedding-3-small` 的 1536 維度，或 BGE-M3 的 1024 維度）。 | ChromaDB 會直接拋出 `Dimensionality mismatch: collection expect 768, query has XXX` 致命錯誤。 |
| **4. 外部運行環境與金鑰缺失** | 1. `.env` 未納管，缺少 `GEMINI_API_KEY` 或 `OPENAI_API_KEY`<br>2. 新電腦可能未安裝 Ollama，或缺少 Python 虛擬環境與必要套件。 | `rag_core.py` 無法向大模型發起提問重構與回答生成；若未安裝依賴套件則程式無法啟動。 |

---

## 🏗️ 3. 「在別的 AI 智能體內導入」架構模式

根據外部 AI 智能體的運作型態，有兩種標準導入方式：

### 模式 A：標準 MCP 協定外掛模式（最推薦、零代碼侵入）
* **適用對象：** Claude Desktop, Cursor, Antigravity, OpenCode, Cline, Windsurf, Any MCP-compliant Agent.
* **原理：** 專案已內建 `mcp_server.py`，提供 `ask_flashsystem_expert`、`search_flashsystem_kb` 等標準工具。
* **接入方式：**
  在外部 Agent 的 MCP 設定檔（例如 `claude_desktop_config.json`）中設定啟動指令，直接將本專案作為「儲存架構專家大腦/工具」給外部 Agent 調用。

### 模式 B：Python 核心模組直接呼叫模式
* **適用對象：** LangChain, LlamaIndex, CrewAI, AutoGen, 自建 FastAPI 智能體。
* **原理：** 直接在外部程式碼中 `from rag_core import process_query`。
* **注意事項：** 外部系統必須能存取到本專案的虛擬環境與 `config.py`，且環境變數必須完整載入。

---

## 🗄️ 4. 「搭配新的 RAG 資料庫」研析

使用者的提問提到「搭配新的 RAG 資料庫」，實務上有以下兩種情境：

### 情境 1：在新電腦上重新對現有或新文檔進行 Ingest（同架構新建庫）
* **如果新電腦是要把新 PDF / 網頁加入知識庫：**
  * 必須在新電腦安裝 Ollama 並下載 `nomic-embed-text`（向量模型）與 `llama3.2-vision`（圖片架構圖解析），或在 `.env` 中設定使用 fastembed。
  * 執行 `python ingest.py`，系統會自動在本地生成全新的 ChromaDB 向量庫。

### 情境 2：要換成完全不同的外部向量庫（異構資料庫，例如 Qdrant, Milvus, pgvector 或不同主題）
* **如果新資料庫是不同 Schema 或不同維度：**
  * `vector_store.py` 內高度客製了針對 IBM FlashSystem 的檢索邏輯（包含 FTS 全文檢索雙軌融合、消歧過濾器、官方出處引用權重排序）。
  * 若要搭配完全不同結構的新 RAG 資料庫，必須同步修改 `vector_store.py` 中的 `query_kb()` 與 `rag_core.py` 的 Metadata 映射。

---

## 📋 5. 跨電腦一鍵可攜性改造步驟 (Migration SOP)

為了讓這套 repo 未來在任何新電腦、任何 AI 智能體都能「快速啟用」，建議執行以下改造：

### 第一步：建立 `.env.example` 模板
在 repo 根目錄提供標準環境變數設定範例：
```bash
GEMINI_API_KEY=your_gemini_api_key_here
OPENAI_API_KEY=your_openai_api_key_here
LLM_PROVIDER=gemini
OLLAMA_HOST=http://localhost:11434
```

### 第二步：解耦 `mcp_config.json` 中的硬編碼路徑
將寫死的絕對路徑改為相對路徑或環境變數引導，例如：
```json
{
  "mcpServers": {
    "ibm-flashsystem-kb": {
      "command": "python3",
      "args": ["-m", "mcp_server"],
      "env": {
        "PYTHONPATH": "."
      }
    }
  }
}
```

### 第三步：在新電腦上建立環境與安裝依賴
```bash
git clone <repo_url>
cd Knowledge_DB
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # 填入 API Key
```

### 第四步：準備 RAG 資料庫（二選一）
* **選項 A（推薦，保留既有知識庫）：**
  將原電腦 `~/.ibm_flashsystem_kb/vector_db` 打包成壓縮檔，複製到新電腦並放置於專案根目錄的 `vector_db/`，`config.py` 會自動識別。
* **選項 B（全新產生）：**
  將欲建立知識庫的 PDF 放至 `raw_data/pdfs/`，執行 `python ingest.py` 重新向量化。

### 第五步：在別的 AI 智能體中註冊 MCP
將更新後的 MCP 配置填入目標 AI 智能體設定檔中，即可完成無縫對接。
