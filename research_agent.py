import json
import re
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import httpx
import pymupdf as fitz

import community_store
import config
import grounding_auditor
import prompts
import support_crawler
import support_store
import vector_store


# 單次翻閱 PDF 頁面數上限，避免單輪回傳過大塞爆上下文
_MAX_PAGES_PER_READ = 8
# 單頁抽取文字最大字元數
_MAX_CHARS_PER_PAGE = 2400
# 工具搜尋單筆摘錄最大字元數
_MAX_SNIPPET_CHARS = 950
# 模組級 PDF 元資料快取 (避免每次請求重掃 200+ 本 PDF)
_PDF_CATALOG_CACHE: Optional[List[Dict[str, Any]]] = None


def _normalize_source_key(source_name: str, page: Any = None) -> Tuple[str, str]:
    """
    正規化來源識別鍵（忽略 .pdf 後綴差異與路徑前綴），供多工具來源去重使用。
    """
    base = Path(str(source_name or "未知來源")).name.strip()
    stem = base[:-4] if base.lower().endswith(".pdf") else base
    return stem.lower(), str(page or 1)


def _get_pdf_catalog() -> List[Dict[str, Any]]:
    """
    掃描 RAW_PDF_DIR 建立輕量級官方 PDF 目錄索引（含檔名、標題、頁數與前 3 頁簡介）。
    此快取僅建立一次，後續查詢皆以 O(N) 記憶體比對瞬時完成。
    """
    global _PDF_CATALOG_CACHE
    if _PDF_CATALOG_CACHE is not None:
        return _PDF_CATALOG_CACHE

    catalog: List[Dict[str, Any]] = []
    pdf_dir = Path(config.RAW_PDF_DIR)
    if not pdf_dir.exists():
        _PDF_CATALOG_CACHE = catalog
        return catalog

    for pdf_path in sorted(pdf_dir.glob("*.pdf")):
        title = ""
        front_excerpt = ""
        page_count = 0
        try:
            with fitz.open(str(pdf_path)) as doc:
                page_count = len(doc)
                meta = doc.metadata or {}
                title = (meta.get("title") or "").strip()
                snippets: List[str] = []
                for p_idx in range(min(3, page_count)):
                    txt = (doc[p_idx].get_text("text") or "").strip()
                    if txt:
                        # 壓縮多餘空白方便關鍵字檢索
                        clean_txt = re.sub(r"\s+", " ", txt)[:450]
                        snippets.append(clean_txt)
                front_excerpt = " | ".join(snippets)[:900]
        except Exception as err:
            print(f"[ResearchAgent] ⚠️ 略過無法索引之 PDF {pdf_path.name}: {err}")
            continue

        catalog.append({
            "filename": pdf_path.name,
            "stem": pdf_path.stem,
            "path": pdf_path,
            "page_count": page_count,
            "title": title,
            "front_excerpt": front_excerpt,
            "search_blob": f"{pdf_path.name} {title} {front_excerpt}".lower(),
        })

    _PDF_CATALOG_CACHE = catalog
    return _PDF_CATALOG_CACHE


def _resolve_pdf_entry(pdf_name: str) -> Optional[Dict[str, Any]]:
    """
    依據完整檔名、無副檔名代號或部分名稱精準匹配 RAW_PDF_DIR 中的官方 PDF。
    """
    catalog = _get_pdf_catalog()
    target = (pdf_name or "").strip().lower()
    if not target:
        return None
    target_stem = target[:-4] if target.endswith(".pdf") else target

    # 1. 完全匹配檔名或去後綴檔名
    for entry in catalog:
        if entry["filename"].lower() == target or entry["stem"].lower() == target_stem:
            return entry

    # 2. 前綴或子字串包含匹配 (優先較短檔名避免誤匹配)
    matches = [
        entry for entry in catalog
        if target_stem in entry["filename"].lower() or target in entry["title"].lower()
    ]
    if matches:
        matches.sort(key=lambda e: len(e["filename"]))
        return matches[0]
    return None


def _build_gemini_tool_declarations() -> List[Dict[str, Any]]:
    """
    定義供 Gemini 原生 Function Calling 使用的 4 個官方研究與查證工具 Schema。
    """
    return [
        {
            "functionDeclarations": [
                {
                    "name": "search_knowledge_base",
                    "description": (
                        "在 227 萬筆 IBM FlashSystem/Storage Virtualize 官方知識庫中執行混合語意與關鍵字檢索。"
                        "適合跨多本手冊與官方網頁搜尋特定概念、錯誤碼、技術限制或關鍵名詞。"
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "queries": {
                                "type": "ARRAY",
                                "items": {"type": "STRING"},
                                "description": "1 至 3 個精準中英文技術查詢字串（例如 ['Policy-Based Replication 3-site', 'HyperSwap I/O group limit']）。"
                            }
                        },
                        "required": ["queries"]
                    }
                },
                {
                    "name": "inspect_redbook_toc",
                    "description": (
                        "依關鍵字搜尋官方紅皮書（sg24*/redp*）與原廠指南之標題與書內目錄（Table of Contents）。"
                        "當需要全面掌握某架構規範、限制條款、遷移前提或比較表在哪一章節時，應優先調用此工具找出正確書籍與頁碼。"
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "keywords": {
                                "type": "ARRAY",
                                "items": {"type": "STRING"},
                                "description": "篩選書籍與章節目錄的關鍵字列表（例如 ['HyperSwap', 'PBHA', '3-Site', 'partition', 'backpressure']）。"
                            }
                        },
                        "required": ["keywords"]
                    }
                },
                {
                    "name": "read_pdf_pages",
                    "description": (
                        "直接連續翻閱指定官方 PDF 手冊的連續頁面全文（每次最多 8 頁），或在手冊內進行全文關鍵字頁面定位。"
                        "用於精讀紅皮書連續流程、表格對照、步驟與前提限制，避免斷章取義。"
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "pdf_name": {
                                "type": "STRING",
                                "description": "官方 PDF 檔名或代號（例如 'sg248569.pdf'、'sg248504.pdf'、'9.1.0_svc_bkmap_cliguidebk.pdf'）。"
                            },
                            "start_page": {
                                "type": "INTEGER",
                                "description": "起始頁碼（1-based；若僅要依 keyword_filter 全文檢索該手冊可傳 1）。"
                            },
                            "end_page": {
                                "type": "INTEGER",
                                "description": "結束頁碼（1-based，單次最多讀取 8 頁；若只需依關鍵字定位可傳 1）。"
                            },
                            "keyword_filter": {
                                "type": "STRING",
                                "description": "選填。若填寫且起訖範圍跨越過大（或 start_page<=1 且 end_page<=1），將自動在整本 PDF 內定位包含此關鍵字的頁碼與摘錄。"
                            }
                        },
                        "required": ["pdf_name", "start_page", "end_page"]
                    }
                },
                {
                    "name": "verify_cli_commands",
                    "description": (
                        "強制核對 IBM Storage Virtualize 9.1.0 / 8.5.x 官方 CLI 指令手冊之真實指令名稱、頁碼、完整可用 -flag 參數清單與語法原文。"
                        "在最終報告撰寫任何 CLI 指令前必須調用此工具查證。"
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "command_names": {
                                "type": "ARRAY",
                                "items": {"type": "STRING"},
                                "description": "欲查證的 CLI 指令名稱列表（例如 ['mkpartition', 'mkreplicationpolicy', 'stop3sitercconsistgrp']）。"
                            }
                        },
                        "required": ["command_names"]
                    }
                },
                {
                    "name": "search_support_bulletins",
                    "description": (
                        "檢索本地獨立的 IBM Support 知識庫，涵蓋現役 SVC 與 FlashSystem 全系列之 Flashes、Alerts、"
                        "Security Bulletins、Support Information 推薦微碼、Release Notes 與相容性矩陣。"
                        "適合排查已知問題、查詢 APAR/CVE、確認受影響/修復微碼版本與升級相容性。"
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "queries": {
                                "type": "ARRAY",
                                "items": {"type": "STRING"},
                                "description": "1 至 3 個查詢詞（例如 ['HU02510', 'FlashSystem 9500 recommended code level']）。"
                            },
                            "product_codes": {
                                "type": "ARRAY",
                                "items": {"type": "STRING"},
                                "description": "選填。IBM 產品代碼過濾（如 ['STPVGU', 'STSLR9']）。"
                            },
                            "doc_types": {
                                "type": "ARRAY",
                                "items": {"type": "STRING"},
                                "description": "選填。文件類型過濾（flash / security_bulletin / alert / support_home / release_notes / compatibility_matrix）。"
                            }
                        },
                        "required": ["queries"]
                    }
                },
                {
                    "name": "fetch_live_ibm_support",
                    "description": (
                        "僅在本地 search_support_bulletins 查無結果、且使用者詢問剛發布的 APAR/CVE 或最新通告時使用。"
                        "即時向 IBM Support 補查最新通告並自動寫入本地快取。每次對話最多呼叫 1 次。"
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "query_or_id": {
                                "type": "STRING",
                                "description": "精準的 APAR 編號、CVE 編號或最新通告關鍵字（例如 'CVE-2025-12345' 或 'HU02600'）。"
                            }
                        },
                        "required": ["query_or_id"]
                    }
                },
                {
                    "name": "query_release_note_issues",
                    "description": (
                        "精準查詢結構化的 Storage Virtualize 各版本 Release Notes 與 APAR 問題表，"
                        "可明確區分每一版本「已修正問題 (fixed)」與「尚未修正已知問題 (open_known_issue) / 限制條款 (restriction)」。"
                        "當使用者詢問某版本修了什麼、還有哪些未修正問題、或特定 APAR 在哪一版修正時應優先調用。"
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "version": {
                                "type": "STRING",
                                "description": "選填。精準 PTF 版本（如 '9.1.3.4'）或主版本流（如 '9.1.3'、'8.7.0'）。"
                            },
                            "status": {
                                "type": "STRING",
                                "description": "選填。過濾狀態：'fixed'（已修正）、'open_known_issue'（尚未修正）或 'restriction'（限制條款）。"
                            },
                            "apar_id": {
                                "type": "STRING",
                                "description": "選填。精準 APAR 或 CVE 編號（如 'HU02510'、'CVE-2026-12345'）。"
                            },
                            "keyword": {
                                "type": "STRING",
                                "description": "選填。現象或子系統關鍵字（如 'replication'、'reboot'、'compression'）。"
                            }
                        }
                    }
                },
                {
                    "name": "search_community_qa",
                    "description": (
                        "檢索獨立第三層的 IBM FlashSystem Community 非官方社群 Q&A 參考庫（僅作現場實務經驗參考，"
                        "絕不可取代官方手冊或正式 Release Notes）。適合排查作業系統整合（如 Windows/VMware UNMAP）或邊緣現場案例。"
                    ),
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "queries": {
                                "type": "ARRAY",
                                "items": {"type": "STRING"},
                                "description": "1 至 2 個查詢關鍵字（例如 ['Windows Server 2025 UNMAP FS5600', 'PBHA pool']）。"
                            }
                        },
                        "required": ["queries"]
                    }
                }
            ]
        }
    ]


class ResearchAgent:
    """
    自主多輪技術研究代理：
    透過 Gemini 原生 Function Calling（預設最多 10 輪）主動查閱知識庫、翻找紅皮書目錄、
    連續精讀 PDF 專章與核對官方 CLI 手冊旗標，確保 Web UI 深度分析與語法零幻覺。
    """

    def __init__(
        self,
        progress_callback: Optional[Callable[[str], None]] = None,
        auditor: Optional[grounding_auditor.GroundingAuditor] = None,
    ) -> None:
        self.progress_callback = progress_callback
        self.auditor = auditor or grounding_auditor.GroundingAuditor()
        self.sources_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self.collected_evidence: List[str] = []
        self.tool_trace: List[Dict[str, Any]] = []
        self._dedup_calls: Dict[Tuple[str, str], int] = {}
        self._live_support_calls: int = 0

    def _emit_progress(self, message: str) -> None:
        """安全發送進度事件給呼叫端（例如 Web UI SSE 串流）。"""
        if self.progress_callback:
            try:
                self.progress_callback(message)
            except Exception as err:
                print(f"[ResearchAgent] 進度回呼例外略過: {err}")

    def _record_source(
        self,
        source_name: str,
        page: Any = 1,
        score: float = 0.90,
        item_type: str = "text",
        url: Optional[str] = None,
        image_path: Optional[str] = None,
    ) -> None:
        """記錄並去重工具查閱過之官方參考來源。"""
        clean_name = Path(str(source_name or "技術文檔")).name.strip() or "技術文檔"
        key = _normalize_source_key(clean_name, page)
        if key not in self.sources_map:
            self.sources_map[key] = {
                "id": len(self.sources_map) + 1,
                "source": clean_name,
                "page": page if page is not None else 1,
                "score": round(float(score or 0.90), 4),
                "type": item_type or "text",
                "image_path": image_path,
                "url": url,
            }

    def _seed_initial_sources(self, initial_chunks: List[Dict[str, Any]]) -> None:
        """將初始檢索結果納入已追蹤來源表。"""
        for item in initial_chunks or []:
            meta = item.get("metadata", {})
            self._record_source(
                source_name=meta.get("source", "技術文檔"),
                page=meta.get("page", 1),
                score=item.get("similarity_score", 0.85),
                item_type=meta.get("type", "text"),
                url=meta.get("url"),
                image_path=meta.get("image_path"),
            )

    def _tool_search_knowledge_base(self, args: Dict[str, Any]) -> str:
        """實作工具 1：混合知識庫檢索。"""
        raw_queries = args.get("queries") or []
        if isinstance(raw_queries, str):
            raw_queries = [raw_queries]
        queries = [str(q).strip() for q in raw_queries if str(q).strip()][:3]
        if not queries:
            return "錯誤：請提供至少 1 個有效的查詢字串。"

        seen_snippet_keys: Set[Tuple[str, str, str]] = set()
        output_blocks: List[str] = []
        total_items = 0

        for q in queries:
            terms = [t for t in re.findall(r"[A-Za-z0-9_\-\.]+", q) if len(t) >= 2]
            hits = vector_store.query_kb(q, top_k=10, expanded_terms=terms or None)
            q_lines: List[str] = [f"### 檢索關鍵字: `{q}` (命中 {len(hits)} 筆)"]
            for h in hits:
                if total_items >= 18:
                    break
                meta = h.get("metadata", {})
                src = meta.get("source", "未知來源")
                page = meta.get("page", 1)
                url = meta.get("url", "")
                content = re.sub(r"\s+", " ", (h.get("content") or "")).strip()
                sig = (src, str(page), content[:100])
                if sig in seen_snippet_keys:
                    continue
                seen_snippet_keys.add(sig)

                self._record_source(
                    source_name=src,
                    page=page,
                    score=h.get("similarity_score", 0.85),
                    item_type=meta.get("type", "text"),
                    url=url or None,
                    image_path=meta.get("image_path"),
                )
                snippet = content[:_MAX_SNIPPET_CHARS]
                if len(content) > _MAX_SNIPPET_CHARS:
                    snippet += "..."
                loc = f"{src} (第 {page} 頁)" + (f" [URL: {url}]" if url else "")
                q_lines.append(f"- **{loc}**: {snippet}")
                total_items += 1
            output_blocks.append("\n".join(q_lines))

        result_text = "\n\n".join(output_blocks)
        self.collected_evidence.append(result_text[:3000])
        return result_text

    def _tool_inspect_redbook_toc(self, args: Dict[str, Any]) -> str:
        """實作工具 2：官方紅皮書與指引目錄查詢。"""
        raw_kw = args.get("keywords") or []
        if isinstance(raw_kw, str):
            raw_kw = [raw_kw]
        keywords = [str(k).strip().lower() for k in raw_kw if str(k).strip()]
        catalog = _get_pdf_catalog()
        if not catalog:
            return f"找不到官方 PDF 目錄（{config.RAW_PDF_DIR} 為空或不存在）。"

        scored: List[Tuple[int, Dict[str, Any]]] = []
        for entry in catalog:
            blob = entry["search_blob"]
            fname_low = entry["filename"].lower()
            score = 0
            for kw in keywords:
                is_version_kw = bool(re.match(r'^v?\d+\.\d+(?:\.\d+)?$', kw))
                norm_kw = kw.lstrip("v") if is_version_kw else kw
                if norm_kw in fname_low or norm_kw in entry["title"].lower():
                    score += 10 if is_version_kw else 5
                elif norm_kw in blob:
                    score += 2
            # 紅皮書與官方參考指南微幅加分（純文件類型權重，非特定題目硬編碼）
            if score > 0:
                if fname_low.startswith(("sg24", "redp")):
                    score += 3
                elif "guide" in fname_low or "concept" in fname_low or "cliguide" in fname_low:
                    score += 2
                scored.append((score, entry))

        if not scored:
            # 若無關鍵字直接命中，退回優先列出紅皮書與新版官方手冊清單讓代理自行挑選
            fallback_entries = [
                e for e in catalog
                if e["filename"].lower().startswith(
                    ("sg24", "redp", "9.1.0_", "ssgdkbf_9.2.0_", "ssf747r_9.2.0_", "stpvgu_9.2.0_")
                )
            ][:10]
            lines = ["未找到直接匹配關鍵字的 PDF，以下列出核心紅皮書與 9.1.0 / 9.2.0 手冊供參考："]
            for e in fallback_entries:
                lines.append(f"- `{e['filename']}` ({e['page_count']} 頁): {e['title'] or e['front_excerpt'][:120]}")
            return "\n".join(lines)

        scored.sort(key=lambda x: (-x[0], x[1]["filename"]))
        top_books = [item[1] for item in scored[:6]]

        sections: List[str] = []
        for entry in top_books:
            self._record_source(entry["filename"], page=1, score=0.88, item_type="text")
            header = f"### 📘 {entry['filename']} (總頁數: {entry['page_count']} | 標題: {entry['title'] or '未標記'})"
            toc_lines: List[str] = []
            try:
                with fitz.open(str(entry["path"])) as doc:
                    toc = doc.get_toc(simple=True) or []
                    if toc:
                        matched_indices: Set[int] = set()
                        for i, row in enumerate(toc):
                            level, title_txt, page_no = row[0], str(row[1]).strip(), row[2]
                            t_low = title_txt.lower()
                            if level <= 2 or any(kw in t_low for kw in keywords):
                                matched_indices.add(i)
                                # 若章節命中關鍵字，納入其下一級緊鄰條目方便精確跳頁
                                if any(kw in t_low for kw in keywords) and i + 1 < len(toc):
                                    matched_indices.add(i + 1)

                        for i in sorted(matched_indices)[:45]:
                            level, title_txt, page_no = toc[i][0], str(toc[i][1]).strip(), toc[i][2]
                            indent = "  " * max(0, level - 1)
                            toc_lines.append(f"{indent}- p.{page_no}: {title_txt}")
                    else:
                        # 無書籤 TOC 時提供前 5 頁中可能為目錄的摘要行
                        toc_lines.append("（此手冊未內嵌 PDF 書籤 TOC，以下為首幾頁摘要）：")
                        for p_i in range(min(5, len(doc))):
                            txt = re.sub(r"\s+", " ", doc[p_i].get_text("text") or "").strip()[:320]
                            if txt:
                                toc_lines.append(f"  - p.{p_i + 1}: {txt}")
            except Exception as err:
                toc_lines.append(f"讀取目錄失敗: {err}")

            sections.append(header + "\n" + "\n".join(toc_lines))

        return "\n\n".join(sections)

    def _tool_read_pdf_pages(self, args: Dict[str, Any]) -> str:
        """實作工具 3：連續翻閱 PDF 頁面或手冊內全域關鍵字跳頁定位。"""
        pdf_name = str(args.get("pdf_name") or "").strip()
        entry = _resolve_pdf_entry(pdf_name)
        if not entry:
            return f"找不到名為 `{pdf_name}` 的官方 PDF。建議先呼叫 `inspect_redbook_toc` 確認正確檔名。"

        try:
            start_page = int(args.get("start_page") or 1)
            end_page = int(args.get("end_page") or start_page)
        except (TypeError, ValueError):
            start_page, end_page = 1, 1

        keyword_filter = str(args.get("keyword_filter") or "").strip()
        total_pages = entry["page_count"]
        fname = entry["filename"]

        try:
            with fitz.open(str(entry["path"])) as doc:
                # 若指定 keyword_filter 且範圍跨度極大或僅傳 (1,1)，先全文掃描定位命中頁碼
                span = abs(end_page - start_page) + 1
                if keyword_filter and (span > 25 or (start_page <= 1 and end_page <= 1)):
                    kw_low = keyword_filter.lower()
                    matched_pages: List[str] = []
                    for idx in range(len(doc)):
                        page_txt = doc[idx].get_text("text") or ""
                        if kw_low in page_txt.lower():
                            pos = page_txt.lower().find(kw_low)
                            ctx_start = max(0, pos - 180)
                            ctx_end = min(len(page_txt), pos + 420)
                            excerpt = re.sub(r"\s+", " ", page_txt[ctx_start:ctx_end]).strip()
                            matched_pages.append(f"- **p.{idx + 1}**: ...{excerpt}...")
                            self._record_source(fname, page=idx + 1, score=0.92, item_type="text")
                            if len(matched_pages) >= 12:
                                break
                    if not matched_pages:
                        return f"在 `{fname}`（共 {total_pages} 頁）全文未找到關鍵字 `{keyword_filter}`。"
                    res = (
                        f"### 🔍 `{fname}` 關鍵字 `{keyword_filter}` 頁碼定位（前 {len(matched_pages)} 個命中頁）：\n"
                        + "\n".join(matched_pages)
                        + "\n💡 提示：請針對感興趣的頁碼呼叫 `read_pdf_pages` 連續閱讀完整前後文。"
                    )
                    self.collected_evidence.append(res[:3000])
                    return res

                # 連續頁碼精讀模式
                safe_start = max(1, min(start_page, total_pages))
                safe_end = max(safe_start, min(end_page, total_pages))
                truncated_note = ""
                if safe_end - safe_start + 1 > _MAX_PAGES_PER_READ:
                    safe_end = safe_start + _MAX_PAGES_PER_READ - 1
                    truncated_note = f"（註：單次閱讀上限為 {_MAX_PAGES_PER_READ} 頁，本次顯示第 {safe_start}~{safe_end} 頁）"

                page_blocks: List[str] = [f"### 📖 `{fname}` 第 {safe_start}~{safe_end} 頁正文 {truncated_note}"]
                for p_no in range(safe_start, safe_end + 1):
                    raw_txt = (doc[p_no - 1].get_text("text") or "").strip()
                    clean_txt = re.sub(r"\n{3,}", "\n\n", raw_txt)
                    if len(clean_txt) > _MAX_CHARS_PER_PAGE:
                        clean_txt = clean_txt[:_MAX_CHARS_PER_PAGE] + "\n...[本頁剩餘內容略]"
                    page_blocks.append(f"#### [{fname} - 第 {p_no} 頁]\n{clean_txt or '(此頁無純文字或為圖片頁)'}")
                    self._record_source(fname, page=p_no, score=0.95, item_type="text")

                res = "\n\n".join(page_blocks)
                self.collected_evidence.append(res[:4000])
                return res
        except Exception as err:
            return f"讀取 `{fname}` 頁面發生錯誤: {err}"

    def _tool_verify_cli_commands(self, args: Dict[str, Any]) -> str:
        """實作工具 4：核對官方 9.1.0 / 8.5.x CLI 手冊實際指令語法與參數清單。"""
        raw_cmds = args.get("command_names") or []
        if isinstance(raw_cmds, str):
            raw_cmds = [raw_cmds]
        cmd_names = [str(c).strip().lower() for c in raw_cmds if str(c).strip()][:12]
        if not cmd_names:
            return "錯誤：請提供至少 1 個 CLI 指令名稱。"

        reports: List[str] = []
        for cmd in cmd_names:
            # 檢查是否命中官方白名單、內建特許指令，或屬於已知幻覺/廢棄指令映射表
            hallucination_info = self.auditor.known_hallucination_map.get(cmd)
            is_valid = (
                (cmd in self.auditor.cli_whitelist or cmd in self.auditor.builtin_utils)
                and not hallucination_info
            )
            spec = self.auditor.get_command_spec(cmd) if not hallucination_info else {}

            if hallucination_info:
                suggested_syntax = hallucination_info.get("real_command", "")
                primary_alt = re.split(r"[\s/]+", suggested_syntax.strip())[0].lower() if suggested_syntax else ""
                alt_spec = self.auditor.get_command_spec(primary_alt) if primary_alt else {}
                alt_hint = ""
                if alt_spec and alt_spec.get("source"):
                    self._record_source(alt_spec["source"], page=alt_spec.get("page", 1), score=0.96, item_type="text")
                    alt_flags = ", ".join(alt_spec.get("flags", [])[:35])
                    alt_hint = f"\n- **推薦指令 `{primary_alt}` 出處**: `{alt_spec['source']}` (第 {alt_spec['page']} 頁) | 允許旗標: `{alt_flags}`"
                reports.append(
                    f"### `{cmd}` [❌ 禁止使用 / 廢棄或幻覺指令]\n"
                    f"- **官方規範說明**: {hallucination_info.get('reason', '')}（參考: {hallucination_info.get('pdf_ref', '')}）\n"
                    f"- **官方正確用法**: `{suggested_syntax}`{alt_hint}"
                )
            elif spec and spec.get("source"):
                self._record_source(spec["source"], page=spec.get("page", 1), score=0.98, item_type="text")
                flags_str = ", ".join(spec.get("flags", [])[:45]) or "(未偵測到獨立 -flag 旗標)"
                syntax_str = spec.get("syntax", "") or "(見原文分段)"
                raw_seg = (spec.get("raw_segment") or "")[:900]
                status_tag = "✅ 官方手冊收錄指令" if is_valid else "⚠️ 留意：非現代推薦指令"
                block = (
                    f"### `{cmd}` [{status_tag}]\n"
                    f"- **出處**: `{spec['source']}` (第 {spec['page']} 頁)\n"
                    f"- **允許旗標 (-flags)**: `{flags_str}`\n"
                    f"- **語法摘要**: `{syntax_str}`\n"
                    f"- **手冊原文節錄**:\n```text\n{raw_seg}\n```"
                )
                reports.append(block)
            elif is_valid:
                reports.append(
                    f"### `{cmd}` [ℹ️ 白名單內建工具指令]\n"
                    f"- 屬於合法服務或內建輔助指令，惟本次 CLI 手冊索引未收錄獨立 Syntax 段落。"
                )
            else:
                reports.append(
                    f"### `{cmd}` [❌ 未於官方 CLI 手冊與白名單內查獲]\n"
                    f"- 請勿猜測或編造此指令！建議呼叫 `inspect_redbook_toc` 或 `read_pdf_pages` 於 `9.1.0_svc_bkmap_cliguidebk.pdf` 搜尋正確指令名稱。"
                )

        res = "\n\n".join(reports)
        self.collected_evidence.append(res[:3000])
        return res

    def _tool_search_support_bulletins(self, args: Dict[str, Any]) -> str:
        """實作工具 5：檢索本地獨立 IBM Support 知識庫（Flashes / Bulletins / Release Notes / 相容性矩陣）。"""
        raw_queries = args.get("queries") or []
        if isinstance(raw_queries, str):
            raw_queries = [raw_queries]
        queries = [str(q).strip() for q in raw_queries if str(q).strip()][:3]
        if not queries:
            return "錯誤：請提供至少 1 個查詢關鍵字或 APAR/CVE 編號。"

        product_codes = args.get("product_codes") or None
        doc_types = args.get("doc_types") or None
        store = support_store.get_support_store()

        blocks: List[str] = []
        seen_ids: Set[str] = set()
        for q in queries:
            hits = store.search_support(q, product_codes=product_codes, doc_types=doc_types, top_k=5)
            for item in hits:
                meta = item.get("metadata") or {}
                did = str(meta.get("doc_id") or "")
                if did and did in seen_ids:
                    continue
                if did:
                    seen_ids.add(did)
                self._record_source(
                    source_name=meta.get("source", "IBM Support"),
                    page=meta.get("modified_date") or meta.get("published_date") or "Latest",
                    score=float(item.get("similarity_score", 0.85)),
                    item_type="support_bulletin",
                    url=meta.get("url"),
                )
                meta_line = support_store.format_support_metadata_line(meta)
                snippet = str(item.get("content") or "")[:_MAX_SNIPPET_CHARS]
                blocks.append(
                    f"### {meta.get('title', 'IBM Support 通告')} [{meta.get('doc_type', 'flash')}]\n"
                    f"- {meta_line}\n"
                    f"{snippet}"
                )

        if not blocks:
            return (
                "本地 IBM Support 知識庫查無符合條件之通告。"
                "若使用者詢問最新發布之特定 APAR/CVE，可呼叫 `fetch_live_ibm_support` 即時補查 1 次。"
            )
        res = "\n\n".join(blocks)
        self.collected_evidence.append(res[:3000])
        return res

    def _tool_fetch_live_ibm_support(self, args: Dict[str, Any]) -> str:
        """實作工具 6：本地查無最新 APAR/CVE 時即時向 IBM Support 補查並非同步寫回本地快取（每次對話限 1 次）。"""
        if not config.SUPPORT_LIVE_FETCH_ENABLED:
            return "目前系統設定為離線模式（SUPPORT_LIVE_FETCH_ENABLED=false），未執行即時外部補查。"
        if self._live_support_calls >= 1:
            return "[即時補查次數上限] 本次對話已執行過 1 次 IBM Support 即時補查，請依據現有證據整理回覆。"

        query_or_id = str(args.get("query_or_id") or "").strip()
        if not query_or_id:
            return "錯誤：請提供要即時補查的 APAR/CVE 編號或關鍵字。"

        self._live_support_calls += 1
        self._emit_progress(f"🌐 正在向 IBM Support 即時補查最新通告：{query_or_id} ...")
        docs = support_crawler.live_search_ibm_support(query_or_id, max_results=3, timeout_seconds=8.0)
        if not docs:
            return f"向 IBM Support 即時查詢 `{query_or_id}` 未取得結果或連線逾時，請誠實告知使用者並建議至 IBM Support 官網確認。"

        store = support_store.get_support_store()

        def _persist_live_cache() -> None:
            run_id = store.start_sync_run(trigger_source="live_cache")
            counts = {"added": 0, "updated": 0, "skipped": 0}
            try:
                for d in docs:
                    counts[store.upsert_document(d)] += 1
                store.finish_sync_run(
                    run_id=run_id,
                    status="success",
                    added_count=counts["added"],
                    updated_count=counts["updated"],
                    skipped_count=counts["skipped"],
                )
            except Exception as cache_err:
                store.finish_sync_run(run_id=run_id, status="failed", error_message=str(cache_err)[:300])

        import threading
        threading.Thread(target=_persist_live_cache, name="ibm-support-live-cache", daemon=True).start()

        blocks: List[str] = []
        for doc in docs:
            self._record_source(
                source_name=f"IBM Support ({doc.doc_type}): {doc.title}",
                page=doc.modified_date or doc.published_date or "Live",
                score=0.92,
                item_type="support_bulletin",
                url=doc.url,
            )
            meta_line = support_store.format_support_metadata_line(
                {
                    "modified_date": doc.modified_date,
                    "published_date": doc.published_date,
                    "affected_versions": doc.affected_versions,
                    "fixed_versions": doc.fixed_versions,
                    "apar_cve_ids": doc.apar_cve_ids,
                    "url": doc.url,
                }
            )
            blocks.append(
                f"### [即時補查] {doc.title}\n"
                f"- {meta_line}\n"
                f"{doc.markdown_body[:_MAX_SNIPPET_CHARS]}"
            )

        res = "\n\n".join(blocks)
        self.collected_evidence.append(res[:3000])
        return res

    def _tool_query_release_note_issues(self, args: Dict[str, Any]) -> str:
        """實作工具 7：查詢結構化 Release Notes / APAR 問題表（精準區分已修正與尚未修正）。"""
        version = args.get("version") or None
        status = args.get("status") or None
        apar_id = args.get("apar_id") or None
        keyword = args.get("keyword") or None

        store = support_store.get_support_store()
        items = store.query_release_note_issues(
            version=version,
            status=status,
            apar_id=apar_id,
            keyword=keyword,
            limit=30,
        )
        if not items:
            return "本地 Release Note / APAR 結構化問題表查無符合條件之條目，可改用 `search_support_bulletins` 進一步檢索。"

        fixed_lines: List[str] = []
        open_lines: List[str] = []
        for it in items:
            self._record_source(
                source_name=f"IBM Release Note / APAR ({it['ptf_version']})",
                page=it["status"],
                score=0.94,
                item_type="support_bulletin",
                url=it["source_url"],
            )
            tag = f"[{it['ptf_version']} | {it['apar_id'] or it['component']}]"
            line = f"- {tag} {it['summary'][:320]} ({it['source_url']})"
            if it["status"] == "fixed":
                fixed_lines.append(line)
            else:
                open_lines.append(line)

        sections: List[str] = []
        if fixed_lines:
            sections.append(f"### ✅ 已修正問題 (Fixed, 共 {len(fixed_lines)} 筆)\n" + "\n".join(fixed_lines[:20]))
        if open_lines:
            sections.append(f"### ⚠️ 尚未修正已知問題 / 限制 (Open Known Issues, 共 {len(open_lines)} 筆)\n" + "\n".join(open_lines[:15]))

        res = "\n\n".join(sections)
        self.collected_evidence.append(res[:3000])
        return res

    def _tool_search_community_qa(self, args: Dict[str, Any]) -> str:
        """實作工具 8：檢索獨立第三層 IBM Community 非官方社群 Q&A 參考庫。"""
        if not config.COMMUNITY_QA_ENABLED:
            return "目前未啟用社群參考庫（COMMUNITY_QA_ENABLED=false）。"
        raw_queries = args.get("queries") or []
        if isinstance(raw_queries, str):
            raw_queries = [raw_queries]
        queries = [str(q).strip() for q in raw_queries if str(q).strip()][:2]
        if not queries:
            return "錯誤：請提供至少 1 個社群檢索關鍵字。"

        store = community_store.get_community_store()
        blocks: List[str] = []
        seen: Set[str] = set()
        for q in queries:
            for item in store.search_community(q, require_replies=True, top_k=3):
                meta = item.get("metadata") or {}
                tid = str(meta.get("thread_id") or "")
                if tid and tid in seen:
                    continue
                if tid:
                    seen.add(tid)
                self._record_source(
                    source_name=meta.get("source", "IBM Community 參考"),
                    page=meta.get("posted_date") or "Community",
                    score=float(item.get("similarity_score", 0.78)),
                    item_type="community_reference",
                    url=meta.get("url"),
                )
                blocks.append(
                    f"### [非官方社群參考] {meta.get('title', 'IBM Community Discussion')}\n"
                    f"- **日期**: {meta.get('posted_date') or '未知'} | **回覆數**: {meta.get('reply_count', 0)}"
                    f" | **最佳解答**: {'是' if meta.get('has_best_answer') else '否'} | **原文連結**: {meta.get('url', '')}\n"
                    f"{str(item.get('content') or '')[:_MAX_SNIPPET_CHARS]}"
                )

        if not blocks:
            return "獨立社群參考庫查無具回覆之相關討論串。"
        res = "\n\n".join(blocks)
        self.collected_evidence.append(res[:2500])
        return res

    def _dispatch_tool(self, tool_name: str, args: Dict[str, Any]) -> str:
        """統一分派工具呼叫，並內建防重複呼叫保護。"""
        try:
            canon_args = json.dumps(args or {}, sort_keys=True, ensure_ascii=False)
        except TypeError:
            canon_args = str(args)

        call_key = (tool_name, canon_args)
        self._dedup_calls[call_key] = self._dedup_calls.get(call_key, 0) + 1
        if self._dedup_calls[call_key] >= 2:
            return (
                f"[防重複呼叫提醒] 你已經以完全相同的參數呼叫過 `{tool_name}` 並取得結果。"
                f"請勿重複查詢相同內容；請更換關鍵字、翻閱下一組連續頁碼，或依據現有證據進行下一階段查證。"
            )

        handlers: Dict[str, Callable[[Dict[str, Any]], str]] = {
            "search_knowledge_base": self._tool_search_knowledge_base,
            "inspect_redbook_toc": self._tool_inspect_redbook_toc,
            "read_pdf_pages": self._tool_read_pdf_pages,
            "verify_cli_commands": self._tool_verify_cli_commands,
            "search_support_bulletins": self._tool_search_support_bulletins,
            "fetch_live_ibm_support": self._tool_fetch_live_ibm_support,
            "query_release_note_issues": self._tool_query_release_note_issues,
            "search_community_qa": self._tool_search_community_qa,
        }
        handler = handlers.get(tool_name)
        if not handler:
            return f"錯誤：未知的工具 `{tool_name}`。"
        return handler(args or {})

    def _call_gemini_raw(
        self,
        contents: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        max_tokens: int = 8192,
    ) -> Optional[Dict[str, Any]]:
        """執行單次 Gemini HTTP generateContent 請求，附帶 1 次網路逾時重試。"""
        if not config.GEMINI_API_KEY:
            return None

        url = f"https://generativelanguage.googleapis.com/v1beta/models/{config.GEMINI_MODEL}:generateContent?key={config.GEMINI_API_KEY}"
        payload: Dict[str, Any] = {
            "contents": contents,
            "generationConfig": {
                "temperature": 0.0,
                "maxOutputTokens": max_tokens,
                "thinkingConfig": {"thinkingBudget": 1024},
            },
        }
        if tools:
            payload["tools"] = tools

        for attempt in range(2):
            try:
                with httpx.Client(timeout=45.0) as client:
                    resp = client.post(url, json=payload)
                if resp.status_code == 200:
                    return resp.json()
                print(f"[ResearchAgent] ⚠️ Gemini API 回傳 HTTP {resp.status_code}: {resp.text[:300]}")
                return None
            except (httpx.TimeoutException, httpx.NetworkError) as err:
                if attempt == 0:
                    print(f"[ResearchAgent] ⚠️ Gemini 連線逾時，進行第 2 次快速重試: {err}")
                    time.sleep(0.5)
                    continue
                print(f"[ResearchAgent] ❌ Gemini 連續連線失敗: {err}")
                return None
            except Exception as err:
                print(f"[ResearchAgent] ❌ Gemini 請求發生預期外錯誤: {err}")
                return None
        return None

    @staticmethod
    def _extract_parts(data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], str, List[Dict[str, Any]], str]:
        """從 Gemini 回應擷取完整 candidate content（含 thoughtSignature）、文字與 functionCalls。"""
        candidates = data.get("candidates") or []
        if not candidates:
            return None, "", [], ""
        cand = candidates[0]
        finish_reason = cand.get("finishReason", "")
        model_content = cand.get("content") or {}
        parts = model_content.get("parts") or []
        texts: List[str] = []
        calls: List[Dict[str, Any]] = []
        for p in parts:
            if "text" in p and p["text"]:
                texts.append(p["text"])
            if "functionCall" in p and isinstance(p["functionCall"], dict):
                calls.append(p["functionCall"])
        return model_content, "".join(texts).strip(), calls, finish_reason

    @staticmethod
    def _build_agent_prompt(
        query_text: str,
        initial_chunks: List[Dict[str, Any]],
        intent: str,
        clash_block: str = "",
        max_rounds: int = 10,
    ) -> str:
        """組裝包含初始 RAG 上下文與自主研究工具協議之主系統提示詞。"""
        ctx_parts: List[str] = []
        if clash_block:
            ctx_parts.append(clash_block)
        for idx, item in enumerate(initial_chunks or [], 1):
            meta = item.get("metadata", {})
            src = meta.get("source", "未知來源")
            page = meta.get("page", 1)
            url = meta.get("url", "")
            tag = f" [官方網頁: {url}]" if url else ""
            ctx_parts.append(f"[{idx}] 來源: {src} (第 {page} 頁){tag}\n{item.get('content', '')}")

        base_prompt = prompts.build_antigravity_master_prompt(
            query_text,
            "\n\n".join(ctx_parts),
            intent=intent,
        )
        agent_addendum = f"""

【自主深度研究代理（Research Agent）工具調用與實證協議（上限 {max_rounds} 輪）】
你目前處於具備原廠紅皮書即時翻閱與 CLI 語法核實能力的深度專家模式，擁有以下 4 個查證工具：
1. `inspect_redbook_toc`：依關鍵字掃描官方紅皮書與參考指南之目錄（Table of Contents）找出確切專書與章節頁碼。
2. `read_pdf_pages`：直接連續翻閱指定 PDF 的連續頁碼原文（每次最多 8 頁），或使用 `keyword_filter` 在手冊內全域跳頁定位。
3. `search_knowledge_base`：跨知識庫混合檢索補強漏網段落。
4. `verify_cli_commands`：核對 `9.1.0_svc_bkmap_cliguidebk.pdf` / `8.5.x` 官方 CLI 指令名稱、可用 `-flag` 參數清單與語法原文。

【高標準研究執行準則】：
• 初始提供的片段僅為起點。若初始 Context 中已包含官方線上網頁（`[官方網頁: https://...]`，例如 `guide-whats-new-in-920` 等最新版本指南），應優先整合官方網頁與對應版本手冊之實證，並以 `[來源: web_xxxx, 第 1 頁]` 或手冊頁碼精確引用。
• 遇到架構比較、遷移前提、演進方案、限制條件、多元件聯動風險或客戶混合情境時，**務必先用 `inspect_redbook_toc` 找到對應紅皮書目錄，再用 `read_pdf_pages` 連續精讀關鍵章節原文**，確保所有技術機制、限制條件（如既有拓撲/輔助物件處理前提、對上層主機與連線數量的影響、短中長期取捨方案）皆無遺漏。
• 只要最終回答中包含任何 CLI 指令或 `-flag` 參數（含範例），**撰寫前必須先呼叫 `verify_cli_commands`** 查證確切參數名稱與允許值；禁止憑記憶杜撰指令或參數（例如不存在的 `-rpo`、`-topology async`、`-action` 等）。
• 若知識庫與手冊中查無某項操作之官方實證，請誠實標註不確定性與需原廠確認處，絕不編造規格。
• 當你已完成充分翻書查證與 CLI 語法核實後，請直接輸出繁體中文（保留官方英文專有名詞與指令）之完整專業技術報告，每個關鍵結論均須標註官方手冊檔名與確切頁碼。
"""
        return base_prompt + agent_addendum

    def _describe_round_progress(self, round_idx: int, max_rounds: int, calls: List[Dict[str, Any]]) -> str:
        """根據當輪工具名稱與參數產生簡潔的繁體中文進度訊息。"""
        names = [c.get("name", "") for c in calls]
        if "read_pdf_pages" in names:
            c = next(x for x in calls if x.get("name") == "read_pdf_pages")
            a = c.get("args") or {}
            pdf_n = a.get("pdf_name", "官方手冊")
            kw = a.get("keyword_filter")
            if kw and abs(int(a.get("end_page") or 1) - int(a.get("start_page") or 1)) + 1 > 25:
                return f"📖 [第 {round_idx}/{max_rounds} 輪] 正在《{pdf_n}》搜尋 `{kw}` 並定位頁碼..."
            return f"📖 [第 {round_idx}/{max_rounds} 輪] 正在精讀《{pdf_n}》第 {a.get('start_page', 1)}~{a.get('end_page', 1)} 頁原文..."
        if "inspect_redbook_toc" in names:
            return f"🗂️ [第 {round_idx}/{max_rounds} 輪] 正在掃描官方紅皮書與參考指南目錄結構..."
        if "verify_cli_commands" in names:
            c = next(x for x in calls if x.get("name") == "verify_cli_commands")
            cmds = ", ".join(str(x) for x in ((c.get("args") or {}).get("command_names") or [])[:5])
            return f"🛡️ [第 {round_idx}/{max_rounds} 輪] 正在比對官方 CLI 手冊旗標與語法 ({cmds})..."
        return f"🔎 [第 {round_idx}/{max_rounds} 輪] 正在深度檢索官方技術知識庫..."

    def run(
        self,
        query_text: str,
        chat_history: Optional[List[Dict[str, str]]] = None,
        initial_chunks: Optional[List[Dict[str, Any]]] = None,
        intent: str = "general",
        clash_block: str = "",
        max_rounds: int = 10,
    ) -> Dict[str, Any]:
        """
        執行最多 max_rounds 輪自主工具研究，並在輸出後強制經過 CLI 指令與旗標硬體稽核。
        """
        self._seed_initial_sources(initial_chunks or [])
        tools = _build_gemini_tool_declarations()

        contents: List[Dict[str, Any]] = []
        if chat_history:
            for msg in chat_history[-4:]:
                role = "user" if msg.get("role") in ["user", "human"] else "model"
                txt = (msg.get("content") or "").strip()
                if txt:
                    contents.append({"role": role, "parts": [{"text": txt}]})

        prompt_text = self._build_agent_prompt(
            query_text=query_text,
            initial_chunks=initial_chunks or [],
            intent=intent,
            clash_block=clash_block,
            max_rounds=max_rounds,
        )
        contents.append({"role": "user", "parts": [{"text": prompt_text}]})

        draft_answer = ""
        used_rounds = 0

        for round_idx in range(1, max_rounds + 1):
            used_rounds = round_idx
            is_last_round = round_idx == max_rounds
            if is_last_round:
                # 第 max_rounds 輪不再開放新工具呼叫，強制彙整現有證據產出最終答案
                self._emit_progress(f"✍️ [第 {round_idx}/{max_rounds} 輪] 已達查證深度上限，正在彙整手冊實證撰寫最終報告...")
                contents.append({
                    "role": "user",
                    "parts": [{"text": "所有工具查證額度已達上限，請立刻依據目前已經查閱之全部手冊原文、頁碼與 CLI 核對結果，產出完整最終報告。"}]
                })
                raw_resp = self._call_gemini_raw(contents, tools=None)
            else:
                if round_idx == 1:
                    self._emit_progress(f"🧠 [第 1/{max_rounds} 輪] 自主研究代理啟動，正在研判手冊缺口與查證策略...")
                raw_resp = self._call_gemini_raw(contents, tools=tools)

            if not raw_resp:
                break

            model_content, text_out, calls, finish_reason = self._extract_parts(raw_resp)
            if not model_content:
                break

            # 完整保留 model_content（包含 thought 與 thoughtSignature）
            contents.append(model_content)

            if calls and not is_last_round:
                self._emit_progress(self._describe_round_progress(round_idx, max_rounds, calls))
                resp_parts: List[Dict[str, Any]] = []
                for call in calls:
                    c_name = call.get("name", "")
                    c_args = call.get("args") or {}
                    c_id = call.get("id")
                    tool_output = self._dispatch_tool(c_name, c_args)
                    self.tool_trace.append({
                        "round": round_idx,
                        "tool": c_name,
                        "args": c_args,
                        "output_chars": len(tool_output),
                    })
                    fn_resp: Dict[str, Any] = {
                        "name": c_name,
                        "response": {"result": tool_output},
                    }
                    if c_id:
                        fn_resp["id"] = c_id
                    resp_parts.append({"functionResponse": fn_resp})
                contents.append({"role": "user", "parts": resp_parts})
                continue

            if text_out:
                draft_answer = text_out
                break

        # 若無產出有效文字但已蒐集工具證據，由呼叫端進行備援合成
        if not draft_answer:
            return {
                "answer": "",
                "sources": list(self.sources_map.values()),
                "tool_trace": self.tool_trace,
                "collected_evidence": "\n\n".join(self.collected_evidence),
                "rounds_used": used_rounds,
                "audit_passed": False,
                "provider": f"Google Gemini ({config.GEMINI_MODEL}) [ResearchAgent Failed]",
            }

        # 🛡️ 硬性 CLI 指令與 -flag 參數合規檢查與強制重寫迴圈（最多 2 輪）
        final_answer = self.auditor.sanitize_and_correct_commands(draft_answer)
        audit_res = self.auditor.audit_response(query_text, final_answer)

        for fix_round in range(1, 3):
            if audit_res.get("passed", True):
                break
            self._emit_progress(f"⚖️ 偵測到 CLI 指令或參數偏差，正在執行第 {fix_round} 輪官方語法強制修正...")
            violations = "\n".join(f"- {v}" for v in audit_res.get("corrections", []))
            fix_prompt = (
                f"【系統硬體語法稽核閘門駁回報告】\n"
                f"你剛才產出的報告中含有未經 9.1.0 / 8.5.x 官方 CLI 手冊驗證的指令或無效 `-flag` 參數：\n"
                f"{violations}\n\n"
                f"請務必透過 `verify_cli_commands` 確認合法旗標清單後（或依據手冊原文修正），"
                f"**完整重寫整份技術報告**，保留所有正確架構分析、紅皮書頁碼引述與技術步驟，同時 100% 消除上述違規指令或參數。"
            )
            contents.append({"role": "user", "parts": [{"text": fix_prompt}]})

            # 允許修正期間代理再呼叫 1 次 verify_cli_commands 核對正確參數
            raw_fix = self._call_gemini_raw(contents, tools=tools)
            if not raw_fix:
                break
            fix_content, fix_text, fix_calls, _ = self._extract_parts(raw_fix)
            if fix_content:
                contents.append(fix_content)

            if fix_calls:
                fix_resp_parts: List[Dict[str, Any]] = []
                for call in fix_calls:
                    c_name = call.get("name", "")
                    c_args = call.get("args") or {}
                    c_id = call.get("id")
                    tool_output = self._dispatch_tool(c_name, c_args)
                    self.tool_trace.append({
                        "round": f"fix-{fix_round}",
                        "tool": c_name,
                        "args": c_args,
                        "output_chars": len(tool_output),
                    })
                    fn_resp = {"name": c_name, "response": {"result": tool_output}}
                    if c_id:
                        fn_resp["id"] = c_id
                    fix_resp_parts.append({"functionResponse": fn_resp})
                contents.append({"role": "user", "parts": fix_resp_parts})
                raw_fix_final = self._call_gemini_raw(contents, tools=None)
                if raw_fix_final:
                    fc2, ft2, _, _ = self._extract_parts(raw_fix_final)
                    if fc2:
                        contents.append(fc2)
                    if ft2:
                        fix_text = ft2

            if fix_text and len(fix_text) > 80:
                final_answer = self.auditor.sanitize_and_correct_commands(fix_text)
                audit_res = self.auditor.audit_response(query_text, final_answer)

        return {
            "answer": final_answer,
            "sources": list(self.sources_map.values()),
            "tool_trace": self.tool_trace,
            "collected_evidence": "\n\n".join(self.collected_evidence),
            "rounds_used": used_rounds,
            "audit_passed": audit_res.get("passed", True),
            "audit_result": audit_res,
            "provider": f"Google Gemini ({config.GEMINI_MODEL}) [自主深度研究代理 · {used_rounds} 輪實證]",
        }
