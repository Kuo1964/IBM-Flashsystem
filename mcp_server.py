"""
IBM FlashSystem 專家系統 - MCP (Model Context Protocol) 伺服器（IBM Bob 原生深度整合版）
提供給 IBM Bob、Antigravity、Claude Desktop 等 AI 智能體調用的 9 項原廠專家工具：
- 雙軌混合檢索 (`search_flashsystem_kb`)
- 官方紅皮書目錄章節定位 (`inspect_redbook_toc`)
- 官方 PDF 連續翻頁與全文關鍵字定位 (`read_pdf_pages`)
- 9.1.0 官方 CLI 指令與旗標查證 (`verify_cli_commands`)
- 確定性防幻覺與原廠引述稽核 (`audit_flashsystem_response`)
- 跨架構意圖矛盾檢測 (`check_query_ambiguity`)
- 專家知識庫狀態查詢 (`get_kb_stats`)
- 增量入庫更新 (`trigger_kb_ingestion`)
- 原生 RAG 中央推理引擎 (`ask_flashsystem_expert`，雙軌相容保留)
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

try:
    from mcp.server.fastmcp import FastMCP
except ModuleNotFoundError:
    from mcp.server.mcpserver import MCPServer as FastMCP

import config
import grounding_auditor
import ingest
import research_agent
import universal_ambiguity_detector
import vector_store

# 初始化 MCP 伺服器
mcp = FastMCP("IBM-FlashSystem-Expert-KB")

# 延遲初始化之單例審計器與研究代理（避免重複載入 1,216 頁 CLI 手冊索引）
_SHARED_AUDITOR: Optional[grounding_auditor.GroundingAuditor] = None
_SHARED_RESEARCH_AGENT: Optional[research_agent.ResearchAgent] = None


def _get_auditor() -> grounding_auditor.GroundingAuditor:
    """取得或初始化單例 GroundingAuditor"""
    global _SHARED_AUDITOR
    if _SHARED_AUDITOR is None:
        _SHARED_AUDITOR = grounding_auditor.GroundingAuditor()
    return _SHARED_AUDITOR


def _get_research_agent() -> research_agent.ResearchAgent:
    """取得或初始化單例 ResearchAgent 以複用 4 大原廠查證工具"""
    global _SHARED_RESEARCH_AGENT
    if _SHARED_RESEARCH_AGENT is None:
        _SHARED_RESEARCH_AGENT = research_agent.ResearchAgent(auditor=_get_auditor())
    return _SHARED_RESEARCH_AGENT


@mcp.tool()
def search_flashsystem_kb(query: str, top_k: int = 8) -> str:
    """
    在 IBM FlashSystem / Storage Virtualize 官方知識庫中執行雙軌混合檢索（ChromaDB 語意向量 + 權威 PDF FTS5 BM25）。
    免外部 LLM API Key，直接回傳附帶 PDF 頁碼或官方網址之權威片段供 IBM Bob 深度推理。

    Args:
        query: 查詢問題或關鍵字（例如: "PBHA mkreplicationpolicy 3-site" 或 "FS7300 PCIe SAS HBA"）
        top_k: 返回的最相關結果筆數（預設 8）
    """
    results: List[Dict[str, Any]] = vector_store.query_kb(query_text=query, top_k=top_k)
    if not results:
        return "未找到與此查詢相關的 IBM FlashSystem 技術資料。"

    output_lines: List[str] = []
    for idx, item in enumerate(results, 1):
        meta = item.get("metadata") or {}
        score = float(item.get("similarity_score", 0.0))
        content = str(item.get("content", ""))
        source = str(meta.get("source", "未知來源"))
        page = meta.get("page", 1)
        item_type = str(meta.get("type", "text"))

        entry_header = f"### [檢索結果 {idx}] (相關度分數: {score:.2f}) | 來源: {source}"
        if item_type == "image_summary":
            img_path = meta.get("image_path", "")
            entry_header += f" (第 {page} 頁)\n🖼️ **[技術圖表摘要]** (本地圖片檔: {img_path})"
        elif item_type == "web" or "url" in meta:
            web_url = meta.get("url", source)
            entry_header += f"\n🌐 **[官方線上網頁文檔]** (原始連結: {web_url})"
        else:
            entry_header += f" (第 {page} 頁)"

        output_lines.append(f"{entry_header}\n{content}\n")

    return "\n" + ("=" * 40) + "\n" + "\n---\n".join(output_lines)


@mcp.tool()
def inspect_redbook_toc(keywords: List[str]) -> str:
    """
    依關鍵字搜尋 200+ 本 IBM 官方紅皮書（sg24*/redp*）與原廠指南之書名與章節目錄（Table of Contents）。
    免外部 LLM API Key，適合在架構評估或遷移規劃前先精準定位對應書籍與頁碼。

    Args:
        keywords: 篩選書籍與章節目錄的關鍵字列表（例如 ["HyperSwap", "PBHA", "3-Site", "partition"]）
    """
    agent = _get_research_agent()
    return agent._tool_inspect_redbook_toc({"keywords": keywords})


@mcp.tool()
def read_pdf_pages(
    pdf_name: str,
    start_page: int = 1,
    end_page: int = 5,
    keyword_filter: str = "",
) -> str:
    """
    直接連續翻閱指定 IBM 官方 PDF 手冊的頁面全文（單次最多 8 頁），或於整本手冊內以 keyword_filter 精準定位頁碼。
    免外部 LLM API Key，避免檢索切片斷章取義，適合精讀架構對照表與限制條款。

    Args:
        pdf_name: 官方 PDF 檔名或代號（例如 "sg248542.pdf"、"sg248569.pdf"、"9.1.0_svc_bkmap_cliguidebk.pdf"）
        start_page: 起始頁碼（1-based）
        end_page: 結束頁碼（1-based，單次最多讀取 8 頁）
        keyword_filter: 選填；若指定且頁碼範圍過大或皆為 1，將全文掃描該 PDF 並定位包含此關鍵字的頁碼
    """
    agent = _get_research_agent()
    return agent._tool_read_pdf_pages(
        {
            "pdf_name": pdf_name,
            "start_page": start_page,
            "end_page": end_page,
            "keyword_filter": keyword_filter,
        }
    )


@mcp.tool()
def verify_cli_commands(command_names: List[str]) -> str:
    """
    強制核對 IBM Storage Virtualize 9.1.0 / 8.5.x 官方 CLI 手冊之真實指令名稱、頁碼、完整合法 -flag 參數清單與語法原文。
    免外部 LLM API Key，在 IBM Bob 輸出任何 CLI 指令前強烈建議調用此工具核對。

    Args:
        command_names: 欲查證的 CLI 指令名稱列表（例如 ["mkreplicationpolicy", "chportethernet", "mkpartition"]）
    """
    agent = _get_research_agent()
    return agent._tool_verify_cli_commands({"command_names": command_names})


@mcp.tool()
def audit_flashsystem_response(query: str, draft_answer: str) -> str:
    """
    對草擬的技術回答執行確定性防幻覺與原廠引述稽核（Grounding Audit）。
    免外部 LLM API Key，自動比對官方 497 筆 CLI 白名單、攔截廢棄/幻覺指令（如 chnodeip、chvolumegroup -suspend）與非法旗標。

    Args:
        query: 原始客戶或工程師技術提問
        draft_answer: IBM Bob 草擬完成的技術解答全文
    """
    auditor = _get_auditor()
    report: Dict[str, Any] = auditor.audit_response(query=query, draft_answer=draft_answer)
    return json.dumps(report, ensure_ascii=False, indent=2)


@mcp.tool()
def check_query_ambiguity(query: str) -> str:
    """
    檢測使用者技術提問是否存在跨世代版本矛盾、硬體物理邊界衝突或操作維度混淆。
    若環境未設定外部 GEMINI_API_KEY 則安全回傳 {"has_clash": false}。

    Args:
        query: 客戶或工程師原始技術提問
    """
    clash_info: Dict[str, Any] = universal_ambiguity_detector.UniversalAmbiguityDetector.evaluate_clash(query)
    return json.dumps(clash_info, ensure_ascii=False, indent=2)


@mcp.tool()
def ask_flashsystem_expert(query: str, top_k: int = 25) -> str:
    """
    （雙軌相容保留）調用 IBM FlashSystem 專家系統中央 RAG 推理引擎 (rag_core.py)。
    注意：此工具需於 .env 配置 GEMINI_API_KEY 或 OPENAI_API_KEY；若希望直接由 IBM Bob 自身模型推理，請改用 search_flashsystem_kb + verify_cli_commands + audit_flashsystem_response。

    Args:
        query: 客戶或工程師技術提問
        top_k: 檢索最相關之官方技術文檔 Chunks 數量（預設 25）
    """
    import rag_core

    result = rag_core.process_query(query_text=query, top_k=top_k)
    return str(result.get("answer", "無法取得專家解答。"))


@mcp.tool()
def trigger_kb_ingestion() -> str:
    """
    觸發 IBM FlashSystem 知識庫的檔案掃描與增量更新。
    讀取 raw_data/pdfs/ 內的新 PDF 檔案與 web_urls.txt，執行增量向量化更新。
    """
    try:
        ingest.run_ingestion()
        return "✅ IBM FlashSystem 專家知識庫增量更新已成功完成！"
    except Exception as exc:
        return f"❌ 執行增量更新時發生錯誤: {exc}"


@mcp.tool()
def get_kb_stats() -> str:
    """取得當前 IBM FlashSystem 知識庫的統計資訊（含隔離路徑、PDF 數量與向量庫狀態）"""
    pdf_files = list(config.RAW_PDF_DIR.glob("*.pdf")) if config.RAW_PDF_DIR.exists() else []
    fts_exists = (config.RAW_DATA_DIR / "authoritative_pdfs_fts.sqlite3").exists()
    vector_sqlite_exists = (config.VECTOR_DB_DIR / "chroma.sqlite3").exists()

    manifest: Dict[str, Any] = {}
    if config.MANIFEST_FILE.exists():
        try:
            manifest = json.loads(config.MANIFEST_FILE.read_text(encoding="utf-8"))
        except Exception:
            manifest = {}

    url_count = sum(1 for v in manifest.values() if isinstance(v, dict) and v.get("type") in ("url", "web"))

    return (
        "📊 **IBM FlashSystem 專家知識庫狀態報告（IBM Bob 獨立隔離版）**\n"
        f"- 專案根目錄: `{config.BASE_DIR}`\n"
        f"- 向量庫儲存路徑: `{config.VECTOR_DB_DIR}` (chroma.sqlite3 存在: {vector_sqlite_exists})\n"
        f"- 原始資料路徑: `{config.RAW_DATA_DIR}`\n"
        f"- 本機官方 PDF 手冊數: {len(pdf_files)} 本\n"
        f"- 權威 FTS5 索引庫就緒: {fts_exists}\n"
        f"- Manifest 已索引網頁連結 (URL): {url_count} 個\n"
        f"- 使用的 Embedding 模型: `{config.EMBEDDING_MODEL}`\n"
        f"- 使用的 Vision 圖表解析模型: `{config.VISION_MODEL}`\n"
    )


if __name__ == "__main__":
    mcp.run()
