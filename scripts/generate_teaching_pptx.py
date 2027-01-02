#!/usr/bin/env python3
"""
IBM FlashSystem 企業級 AI 技術專家知識庫 (Knowledge_DB)
生動教學版簡報生成腳本 (產出含課堂互動與隨堂測驗之 .pptx)
"""

import os
import sys
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.enum.text import PP_ALIGN
from pptx.enum.shapes import MSO_SHAPE

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import generate_presentation as base


def build_quiz_question_slide(prs: Presentation, page_num: int, total_pages: int) -> None:
    """新增教學互動頁：課堂隨堂測驗（出題頁，讓同事舉手搶答）"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    base.add_header(
        slide,
        "05 / 課堂互動測驗",
        "隨堂挑戰：看看你今天吸收了多少？（請先不要翻下一頁！）",
        "講師引導：請同事針對以下 5 個真實情境選出發言或舉手搶答，下一頁將公布解答與原理。",
        page_num,
        total_pages,
    )

    questions = [
        "Q1. 9.1.0 環境被問「如何建 Metro Mirror 一致性群組」，裸 LLM 為什麼會答錯？",
        "Q2. 為什麼把 IBM Support 與社群 Q&A 獨立建庫，不直接塞進 16 GB 主向量庫？",
        "Q3. AI Agent (ResearchAgent) 跟傳統「只查一次的 RAG」最大的差別是什麼？",
        "Q4. 早期為何網頁版曾針對 CMMVC1026E 回覆「您無需執行任何操作」？",
        "Q5. 為什麼 chvolumegroup -suspend 曾經成功繞過 497 條官方指令白名單？",
    ]

    base.add_card(
        slide, 0.6, 1.85, 12.1, 4.9,
        title="🎯 五大實戰考題（思考時間：2 分鐘）",
        bullets=questions,
        bg_color=base.C_BLUE_BG,
        border_color=base.C_IBM_BLUE,
        title_color=base.C_IBM_BLUE,
        title_size=17,
        body_size=14,
    )


def build_quiz_answer_slide(prs: Presentation, page_num: int, total_pages: int) -> None:
    """新增教學互動頁：隨堂測驗解答與白話解析"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    base.add_header(
        slide,
        "05 / 測驗解答公布",
        "隨堂測驗解答與核心觀念回顧",
        "把這 5 個答案記起來，代表你已經完全掌握這套 RAG + AI Agent 系統的精髓！",
        page_num,
        total_pages,
    )

    answers = [
        "✅ A1：9.1.0+ 已廢除傳統 Metro Mirror 並改由 PBR 取代；裸 LLM 受 8.x 海量舊文章誤導。",
        "✅ A2：分層隔離能保護 16 GB 官方紅皮書主庫不被動態爬蟲或社群留言污染，並區分權威層級。",
        "✅ A3：AI Agent 具備 ReAct 思考迴圈，證據不足時會主動呼叫 8 大工具翻 PDF 原頁或查 APAR。",
        "✅ A4：原廠手冊寫了 User response: None，舊網頁版缺少目錄降噪與專家提示詞而照字面直譯。",
        "✅ A5：舊版白名單只檢查指令第一個字 (chvolumegroup 合法)，升級為「參數級檢查」後已 100% 攔截。",
    ]

    base.add_card(
        slide, 0.6, 1.85, 12.1, 4.9,
        title="💡 正確解答與白話解析",
        bullets=answers,
        bg_color=base.C_GREEN_BG,
        border_color=base.C_GREEN,
        title_color=base.C_GREEN,
        title_size=17,
        body_size=13,
    )


def build_agent_demo_walkthrough_slide(prs: Presentation, page_num: int, total_pages: int) -> None:
    """新增教學互動頁：AI Agent 實戰推演劇本（四步看懂 ReAct 思考鏈）"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    base.add_header(
        slide,
        "02 / AI Agent 實戰演練",
        "帶你看一次現場推演：AI Agent 接到難題時大腦怎麼轉？",
        "情境：「FS9500 升級 9.1.x 後遇到某已知 APAR 問題，該怎麼排查並確認修復指令？」",
        page_num,
        total_pages,
    )

    steps = [
        ("Round 1：思考 (Reason)", "判斷這是「特定版本 + 已知 Bug」問題，不能只靠紅皮書，需要查最新動態與修復狀態。", base.C_IBM_BLUE),
        ("Round 2：行動 (Act)", "主動呼叫 query_release_note_issues 與 search_support_bulletins，查出該 APAR 是 open 還是已在 9.1.2 fixed。", base.C_PURPLE),
        ("Round 3：觀察與補查", "發現步驟缺前置檢查，再呼叫 read_pdf_pages 翻閱 9.1.0 手冊原頁，並用 verify_cli_commands 核對白名單。", base.C_AMBER),
        ("Round 4：合成交卷", "證據齊全！產出附帶原廠頁碼、Support 可點擊官方連結、以及 100% 合規 CLI 的解答。", base.C_GREEN),
    ]

    for idx, (st_title, st_desc, color) in enumerate(steps):
        left = 0.6 + idx * 3.08
        base.add_card(
            slide, left, 2.0, 2.9, 4.65,
            title=st_title,
            bullets=[st_desc],
            accent_top=True,
            accent_color=color,
            title_size=15,
            body_size=13,
        )
        if idx < 3:
            base.add_arrow_right(slide, left + 2.92, 4.1, 0.14, 0.25, color=base.C_TEXT_MUTED)


def main() -> None:
    """組裝並產出 22 頁生動教學版 PowerPoint 簡報"""
    total_pages = 22
    base.TOTAL_PAGES = total_pages

    prs = Presentation()
    prs.slide_width = base.SLIDE_WIDTH
    prs.slide_height = base.SLIDE_HEIGHT

    orig_add_header = base.add_header
    page_offset = 0

    def teaching_header(slide, section_tag, title, subtitle, page_num, total_pages_arg=19):
        return orig_add_header(slide, section_tag, title, subtitle, page_num + page_offset, total_pages)

    base.add_header = teaching_header
    try:
        # 1-9 頁：基礎核心架構與 AI Agent 專頁
        base.build_slide_01_cover(prs)
        base.build_slide_02_pain_points(prs)
        base.build_slide_03_live_comparison(prs)
        base.build_slide_04_what_is_rag(prs)
        base.build_slide_05_data_preparation(prs)
        base.build_slide_06_system_overview(prs)
        base.build_slide_07_three_tier_kb(prs)
        base.build_slide_08_hybrid_retrieval(prs)
        base.build_slide_09_ai_agent(prs)

        # 10 頁：新增 AI Agent 實戰推演劇本
        build_agent_demo_walkthrough_slide(prs, 10, total_pages)

        # 11-19 頁：防護牆、雙端對齊、三大踩坑與成果（重編頁碼至 total_pages=22）
        page_offset = 1
        base.build_slide_10_guardrails_flow(prs)
        base.build_slide_11_web_vs_ide_parity(prs)
        base.build_slide_12_evolution_roadmap(prs)
        base.build_slide_13_pitfall_1_noise(prs)
        base.build_slide_14_pitfall_2_poisoning(prs)
        base.build_slide_15_pitfall_3_performance(prs)
        base.build_slide_16_case_study_honesty(prs)
        base.build_slide_17_verification_scorecard(prs)
        base.build_slide_18_enterprise_security(prs)
    finally:
        base.add_header = orig_add_header

    # 20-21 頁：課堂隨堂互動測驗（出題 + 解答）
    build_quiz_question_slide(prs, 20, total_pages)
    build_quiz_answer_slide(prs, 21, total_pages)

    # 22 頁：總結與 Q&A
    base.build_slide_19_summary_qa(prs)

    out_dir = os.path.join("docs", "presentations")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, "IBM_FlashSystem_RAG_Interactive_Course.pptx")
    prs.save(out_path)
    print(f"成功產出生動教學版簡報：{out_path}（共 {len(prs.slides)} 張投影片）")


if __name__ == "__main__":
    main()
