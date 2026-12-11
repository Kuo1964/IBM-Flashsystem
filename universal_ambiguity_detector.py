# -*- coding: utf-8 -*-
"""
Universal Ambiguity & Architecture Clash Evaluator
通用架構矛盾與需求歧義動態評估器 (無需人工規則表，全自動動態辨析任意儲存架構衝突)
"""

import json
import re
import httpx
from typing import Dict, Any, List, Optional
import config

class UniversalAmbiguityDetector:
    CLASH_SYSTEM_PROMPT = """你是一位極度嚴謹的 IBM Storage Virtualize & FlashSystem 原廠首席架構師審查官。
請審查使用者的【技術提問】，並結合目前官方知識庫已收錄之最新 **IBM Storage Virtualize 9.2.0 / 9.1.x / 8.x** 官方網頁與手冊中的架構真理，動態判斷該提問是否存在以下 4 類架構矛盾或嚴重概念衝突：

【版本基準宣告】：
- 官方知識庫已收錄至最新 **IBM Storage Virtualize 9.2.0 / 9.1.x / 8.x** 官方網頁與手冊。`V9.2.0` 為已正式發布並收錄於知識庫之合法版本，**嚴禁將詢問 9.2.0 新功能、特性或規格誤判為 VERSION_LIFECYCLE 矛盾**！
- 只有在提問明確將兩個互斥概念混用（例如要求在 9.1.0/9.2.0 使用已廢除的傳統 Metro Mirror 指令 `mkrcrelationship`，或在 3 顆硬碟建 DRAID 6）時，才可回傳 `has_clash: true`。

1. 【版本生命週期矛盾 (VERSION_LIFECYCLE_CLASH)】：
   - 在已廢除該功能的版本中請求使用（例如：在 9.1.0/9.2.0 要求設定 Metro Mirror / Global Mirror `mkrcrelationship`，手冊記載 9.1.0+ 已由 PBR 全面取代）。
   - 在尚未引入該功能的舊版本中請求使用（例如：在 8.4 請求使用 FlashSystem Grid）。
2. 【硬體與物理邊界矛盾 (HARDWARE_BOUNDARY_CLASH)】：
   - 請求的配置超出該機型硬體規格（例如：在 FS5200 建立 4 節點叢集，原廠規定 1U 僅支援單機箱 2 節點；在 3 顆硬碟上建立 DRAID 6 陣列，DRAID 6 至少需 6 顆）。
   - 請求連接未配備介面卡的硬體（例如：在未插 SAS HBA 的 NVMe 機箱直連 SAS 擴充櫃）。
3. 【操作維度與機制混淆 (OPERATION_DIMENSION_CLASH)】：
   - 混合了兩個不同維度的操作（例如：將 NDVM/Volume Mobility「跨 I/O Group 控制器搬移」與「從 Pool0 搬到 Pool1 儲存池 Extent 搬移」混為一談）。
   - 誤將本機防勒索快照 Safeguarded Copy 當成跨站點遠端複製 (mkreplicationpolicy)。
4. 【關鍵前置條件衝突/缺失 (MISSING_PREREQUISITE_CLASH)】：
   - 跨站點複製未設定 IP/FC Portset 就直接建立 Partnership；未啟用 NPIV 虛擬化就指派虛擬 WWPN。

請以嚴格 JSON 格式輸出：
{
  "has_clash": true,
  "clash_type": "VERSION_LIFECYCLE | HARDWARE_BOUNDARY | OPERATION_DIMENSION | MISSING_PREREQUISITE | NONE",
  "clash_summary": "一句話總結矛盾焦點",
  "detailed_explanation": "精確指出提問中哪兩個概念或參數在 IBM 原廠規範中互相排斥",
  "official_sources": ["引用手冊名稱或章節，如 SG24-8542 Section 7.5, REDP-5654 等"],
  "branch_a": {
    "intent_desc": "情境 A：若使用者的真實目標為 X",
    "official_approach": "官方標準架構與核心指令"
  },
  "branch_b": {
    "intent_desc": "情境 B：若使用者的真實目標為 Y",
    "official_approach": "官方標準架構與核心指令"
  }
}
若提問毫無矛盾、僅單純詢問特定版本的新功能/規格，或需求非常明確，請輸出 {"has_clash": false}。
只輸出純 JSON，不要任何 Markdown 代碼塊標籤或額外文字。
"""

    @staticmethod
    def _is_pure_version_feature_inquiry(query_text: str) -> bool:
        """判斷提問是否僅為單純的版本新功能、規格或概覽查詢（不含互斥舊指令操作意圖）"""
        q_low = (query_text or "").lower()
        has_ver = bool(re.search(r'v?\d+\.\d+(?:\.\d+)?', q_low))
        has_feature_intent = any(
            kw in q_low
            for kw in ("新功能", "有哪些", "有什麼", "特性", "規格", "介紹", "whats new", "what's new", "new feature", "release note")
        )
        legacy_conflict_terms = ("mkrcrelationship", "metro mirror", "global mirror", "hyperswap", "chnodeip", "3-site orchestrator")
        has_legacy_conflict = any(term in q_low for term in legacy_conflict_terms)
        return has_ver and has_feature_intent and not has_legacy_conflict

    @classmethod
    def evaluate_clash(
        cls,
        query_text: str,
        retrieved_chunks: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """動態評估使用者提問是否存在架構矛盾或概念衝突（結合檢索證據與版本存在性防護）"""
        # 硬性防呆 1：單純詢問某版本有哪些新功能/規格時，絕不存在架構矛盾
        if cls._is_pure_version_feature_inquiry(query_text):
            return {"has_clash": False}

        if not config.GEMINI_API_KEY:
            return {"has_clash": False}

        # 彙整前 5 筆檢索到的來源名稱與 URL 摘要供模型參照實證
        evidence_lines: List[str] = []
        retrieved_versions: List[str] = []
        for idx, item in enumerate((retrieved_chunks or [])[:5], 1):
            meta = item.get("metadata", {}) if isinstance(item, dict) else {}
            src = str(meta.get("source", "未知來源"))
            url = str(meta.get("url") or "")
            line = f"[{idx}] {src}" + (f" (URL: {url})" if url else "")
            evidence_lines.append(line)
            for ver_m in re.findall(r'\b(\d+\.\d+\.\d+)\b', f"{src} {url}"):
                if ver_m not in retrieved_versions:
                    retrieved_versions.append(ver_m)

        evidence_block = ""
        if evidence_lines:
            evidence_block = (
                "\n\n【本次知識庫實證檢索來源（前 5 筆，代表這些版本與手冊已真實收錄於系統）】：\n"
                + "\n".join(evidence_lines)
            )

        try:
            gemini_url = f"https://generativelanguage.googleapis.com/v1beta/models/{config.GEMINI_MODEL}:generateContent?key={config.GEMINI_API_KEY}"
            prompt = f"{cls.CLASH_SYSTEM_PROMPT}{evidence_block}\n\n【使用者提問】：{query_text}"

            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {
                    "temperature": 0.0,
                    "maxOutputTokens": 1024,
                    "responseMimeType": "application/json"
                }
            }

            with httpx.Client(timeout=15.0) as client:
                resp = client.post(gemini_url, json=payload)
                if resp.status_code == 200:
                    data = resp.json()
                    candidates = data.get("candidates", [])
                    if candidates:
                        parts = candidates[0].get("content", {}).get("parts", [])
                        txt = "".join(p.get("text", "") for p in parts if "text" in p).strip()
                        clash_info = json.loads(txt)

                        # 硬性防呆 2：若 LLM 誤判為 VERSION_LIFECYCLE 並宣稱知識庫已收錄版本（如 9.2）尚未釋出，強制攔截
                        if clash_info.get("has_clash") and clash_info.get("clash_type") == "VERSION_LIFECYCLE":
                            summary_blob = f"{clash_info.get('clash_summary', '')} {clash_info.get('detailed_explanation', '')}".lower()
                            claims_unreleased = any(
                                marker in summary_blob
                                for marker in ("尚未正式釋出", "尚未釋出", "尚未發布", "未釋出", "not yet released", "unreleased", "不存在")
                            )
                            has_known_ver = ("9.2" in summary_blob) or any(v[:3] in summary_blob for v in retrieved_versions)
                            if claims_unreleased and has_known_ver:
                                return {"has_clash": False}

                        return clash_info
        except Exception as e:
            print(f"[警告] 動態矛盾評估異常: {e}")

        return {"has_clash": False}
