#!/usr/bin/env python3
"""
IBM FlashSystem 企業級 AI 技術專家知識庫 (Knowledge_DB)
30 分鐘內部技術分享簡報生成腳本 (產出 19 張全原生可編輯 .pptx 投影片)
"""

import os
from typing import List, Optional

from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.chart import XL_CHART_TYPE
from pptx.chart.data import CategoryChartData


# ==========================================
# 全域視覺設計系統 (Design Tokens)
# ==========================================
SLIDE_WIDTH = Inches(13.333)
SLIDE_HEIGHT = Inches(7.5)
FONT_NAME = "PingFang TC"
TOTAL_PAGES = 19

# 色彩定義
C_DARK_BG = RGBColor(0x0F, 0x17, 0x2A)      # 深海藍（封面/深色卡片）
C_LIGHT_BG = RGBColor(0xF8, 0xFA, 0xFC)     # 極簡淺灰白（內文底色）
C_CARD_BG = RGBColor(0xFF, 0xFF, 0xFF)      # 純白卡片
C_BORDER = RGBColor(0xCB, 0xD5, 0xE1)       # 淺灰邊框

C_IBM_BLUE = RGBColor(0x0F, 0x62, 0xFE)     # IBM 藍（主強調色）
C_CYAN = RGBColor(0x06, 0xB6, 0xD4)         # 科技青（輔強調色）
C_TEXT_MAIN = RGBColor(0x0F, 0x17, 0x2A)    # 主文字深藍黑
C_TEXT_SUB = RGBColor(0x47, 0x55, 0x69)     # 次要說明灰
C_TEXT_WHITE = RGBColor(0xFF, 0xFF, 0xFF)   # 純白文字
C_TEXT_MUTED = RGBColor(0x94, 0xA3, 0xB8)   # 淺灰文字（深底用）

# 語意狀態色
C_RED = RGBColor(0xDC, 0x26, 0x26)          # 錯誤/幻覺
C_RED_BG = RGBColor(0xFE, 0xF2, 0xF2)       # 淡紅底
C_GREEN = RGBColor(0x05, 0x96, 0x69)        # 修復/通過
C_GREEN_BG = RGBColor(0xEC, 0xFD, 0xF5)     # 淡綠底
C_AMBER = RGBColor(0xD9, 0x77, 0x06)        # 警告/歧義
C_AMBER_BG = RGBColor(0xFF, 0xFB, 0xEB)     # 淡黃底
C_BLUE_BG = RGBColor(0xEF, 0xF6, 0xFF)      # 淡藍底
C_PURPLE = RGBColor(0x7C, 0x3A, 0xED)       # AI Agent 強調紫
C_PURPLE_BG = RGBColor(0xF5, 0xF3, 0xFF)    # 淡紫底


# ==========================================
# 共用版面與元件繪製輔助函式
# ==========================================
def set_slide_bg(slide, color: RGBColor) -> None:
    """設定投影片純色背景"""
    bg = slide.background
    fill = bg.fill
    fill.solid()
    fill.fore_color.rgb = color


def add_header(slide, section_tag: str, title: str, subtitle: str, page_num: int, total_pages: int = TOTAL_PAGES) -> None:
    """繪製標準內文頁頁首（分類標籤、主標題、副標題與頁碼）"""
    set_slide_bg(slide, C_LIGHT_BG)

    top_bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0), Inches(0), SLIDE_WIDTH, Inches(0.08))
    top_bar.fill.solid()
    top_bar.fill.fore_color.rgb = C_IBM_BLUE
    top_bar.line.fill.background()

    tag_box = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.6), Inches(0.32), Inches(2.5), Inches(0.32))
    tag_box.fill.solid()
    tag_box.fill.fore_color.rgb = C_BLUE_BG
    tag_box.line.color.rgb = C_IBM_BLUE
    tag_box.line.width = Pt(1)
    tf_tag = tag_box.text_frame
    tf_tag.word_wrap = True
    tf_tag.margin_left = Inches(0.1)
    tf_tag.margin_right = Inches(0.1)
    tf_tag.margin_top = Inches(0.02)
    tf_tag.margin_bottom = Inches(0.02)
    p_tag = tf_tag.paragraphs[0]
    p_tag.text = section_tag
    p_tag.font.name = FONT_NAME
    p_tag.font.size = Pt(11)
    p_tag.font.bold = True
    p_tag.font.color.rgb = C_IBM_BLUE
    p_tag.alignment = PP_ALIGN.CENTER

    page_box = slide.shapes.add_textbox(Inches(11.5), Inches(0.3), Inches(1.2), Inches(0.35))
    tf_p = page_box.text_frame
    p_p = tf_p.paragraphs[0]
    p_p.text = f"{page_num} / {total_pages}"
    p_p.font.name = FONT_NAME
    p_p.font.size = Pt(12)
    p_p.font.color.rgb = C_TEXT_SUB
    p_p.alignment = PP_ALIGN.RIGHT

    title_box = slide.shapes.add_textbox(Inches(0.6), Inches(0.72), Inches(12.1), Inches(0.55))
    tf_t = title_box.text_frame
    tf_t.word_wrap = True
    tf_t.margin_left = 0
    tf_t.margin_top = 0
    p_t = tf_t.paragraphs[0]
    p_t.text = title
    p_t.font.name = FONT_NAME
    p_t.font.size = Pt(25)
    p_t.font.bold = True
    p_t.font.color.rgb = C_TEXT_MAIN

    sub_box = slide.shapes.add_textbox(Inches(0.6), Inches(1.25), Inches(12.1), Inches(0.4))
    tf_s = sub_box.text_frame
    tf_s.word_wrap = True
    tf_s.margin_left = 0
    tf_s.margin_top = 0
    p_s = tf_s.paragraphs[0]
    p_s.text = subtitle
    p_s.font.name = FONT_NAME
    p_s.font.size = Pt(14)
    p_s.font.color.rgb = C_TEXT_SUB

    footer_box = slide.shapes.add_textbox(Inches(0.6), Inches(7.1), Inches(12.1), Inches(0.3))
    tf_f = footer_box.text_frame
    tf_f.margin_left = 0
    p_f = tf_f.paragraphs[0]
    p_f.text = "IBM FlashSystem 企業級 AI 技術專家知識庫 (Knowledge_DB)  |  內部技術分享"
    p_f.font.name = FONT_NAME
    p_f.font.size = Pt(10)
    p_f.font.color.rgb = C_TEXT_MUTED


def add_card(
    slide,
    left: float,
    top: float,
    width: float,
    height: float,
    title: str = "",
    bullets: Optional[List[str]] = None,
    bg_color: RGBColor = C_CARD_BG,
    border_color: RGBColor = C_BORDER,
    title_color: RGBColor = C_IBM_BLUE,
    text_color: RGBColor = C_TEXT_MAIN,
    title_size: int = 16,
    body_size: int = 13,
    accent_top: bool = False,
    accent_color: RGBColor = C_IBM_BLUE,
):
    """繪製標準圓角卡片元件"""
    card = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE, Inches(left), Inches(top), Inches(width), Inches(height)
    )
    card.adjustments[0] = 0.04
    card.fill.solid()
    card.fill.fore_color.rgb = bg_color
    card.line.color.rgb = border_color
    card.line.width = Pt(1.2)

    if accent_top:
        bar = slide.shapes.add_shape(
            MSO_SHAPE.RECTANGLE, Inches(left + 0.02), Inches(top), Inches(width - 0.04), Inches(0.08)
        )
        bar.fill.solid()
        bar.fill.fore_color.rgb = accent_color
        bar.line.fill.background()

    tf = card.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = MSO_ANCHOR.TOP
    tf.margin_left = Inches(0.22)
    tf.margin_right = Inches(0.22)
    tf.margin_top = Inches(0.2)
    tf.margin_bottom = Inches(0.15)

    first = True
    if title:
        p = tf.paragraphs[0]
        p.text = title
        p.font.name = FONT_NAME
        p.font.size = Pt(title_size)
        p.font.bold = True
        p.font.color.rgb = title_color
        p.space_after = Pt(8)
        first = False

    if bullets:
        for item in bullets:
            p = tf.paragraphs[0] if first else tf.add_paragraph()
            first = False
            p.text = item
            p.font.name = FONT_NAME
            p.font.size = Pt(body_size)
            p.font.color.rgb = text_color
            p.space_after = Pt(6)
            p.line_spacing = 1.25

    return card


def add_arrow_right(slide, left: float, top: float, width: float = 0.45, height: float = 0.35, color: RGBColor = C_IBM_BLUE):
    """繪製向右箭頭"""
    arr = slide.shapes.add_shape(MSO_SHAPE.RIGHT_ARROW, Inches(left), Inches(top), Inches(width), Inches(height))
    arr.fill.solid()
    arr.fill.fore_color.rgb = color
    arr.line.fill.background()
    return arr


def add_stat_badge(slide, left: float, top: float, width: float, height: float, number_str: str, label_str: str, color: RGBColor = C_IBM_BLUE):
    """繪製大數字指標卡"""
    card = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(left), Inches(top), Inches(width), Inches(height))
    card.adjustments[0] = 0.06
    card.fill.solid()
    card.fill.fore_color.rgb = C_CARD_BG
    card.line.color.rgb = color
    card.line.width = Pt(1.5)

    tf = card.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    tf.margin_left = Inches(0.15)
    tf.margin_right = Inches(0.15)

    p1 = tf.paragraphs[0]
    p1.text = number_str
    p1.font.name = FONT_NAME
    p1.font.size = Pt(28)
    p1.font.bold = True
    p1.font.color.rgb = color
    p1.alignment = PP_ALIGN.CENTER

    p2 = tf.add_paragraph()
    p2.text = label_str
    p2.font.name = FONT_NAME
    p2.font.size = Pt(12)
    p2.font.color.rgb = C_TEXT_SUB
    p2.alignment = PP_ALIGN.CENTER
    p2.space_before = Pt(4)


# ==========================================
# 各頁投影片建置函式 (P1 - P19)
# ==========================================
def build_slide_01_cover(prs: Presentation) -> None:
    """P1: 封面頁"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    set_slide_bg(slide, C_DARK_BG)

    bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.8), Inches(1.6), Inches(0.12), Inches(3.8))
    bar.fill.solid()
    bar.fill.fore_color.rgb = C_IBM_BLUE
    bar.line.fill.background()

    deco = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(9.5), Inches(1.3), Inches(3.2), Inches(4.7))
    deco.fill.solid()
    deco.fill.fore_color.rgb = RGBColor(0x1E, 0x29, 0x3B)
    deco.line.color.rgb = C_IBM_BLUE
    deco.line.width = Pt(1.5)
    tf_d = deco.text_frame
    tf_d.word_wrap = True
    tf_d.vertical_anchor = MSO_ANCHOR.MIDDLE
    tf_d.margin_left = Inches(0.25)
    tf_d.margin_right = Inches(0.25)
    for idx, (num, desc) in enumerate([
        ("64 萬+", "主知識庫官方切片 (3.70 GB)"),
        ("三層架構", "紅皮書 + Support + 社群"),
        ("8 大工具", "AI Agent 多輪自主查證"),
        ("497 條", "原廠 CLI 白名單防線"),
    ]):
        p = tf_d.paragraphs[0] if idx == 0 else tf_d.add_paragraph()
        p.text = f"{num}  {desc}"
        p.font.name = FONT_NAME
        p.font.size = Pt(13)
        p.font.bold = True
        p.font.color.rgb = C_CYAN if idx % 2 == 0 else C_TEXT_WHITE
        p.space_after = Pt(14)

    t_box = slide.shapes.add_textbox(Inches(1.2), Inches(1.65), Inches(8.0), Inches(0.5))
    p = t_box.text_frame.paragraphs[0]
    p.text = "INTERNAL TECH SHARE  |  30 分鐘技術分享"
    p.font.name = FONT_NAME
    p.font.size = Pt(14)
    p.font.bold = True
    p.font.color.rgb = C_CYAN

    m_box = slide.shapes.add_textbox(Inches(1.2), Inches(2.2), Inches(8.1), Inches(2.0))
    tf_m = m_box.text_frame
    tf_m.word_wrap = True
    p_m = tf_m.paragraphs[0]
    p_m.text = "打造零幻覺的 IBM FlashSystem AI 專家"
    p_m.font.name = FONT_NAME
    p_m.font.size = Pt(38)
    p_m.font.bold = True
    p_m.font.color.rgb = C_TEXT_WHITE

    p_sub = tf_m.add_paragraph()
    p_sub.text = "RAG + AI Agent 三層知識架構、開發踩坑與準確率精進實錄"
    p_sub.font.name = FONT_NAME
    p_sub.font.size = Pt(20)
    p_sub.font.color.rgb = C_TEXT_MUTED
    p_sub.space_before = Pt(16)

    f_box = slide.shapes.add_textbox(Inches(1.2), Inches(5.8), Inches(8.0), Inches(0.8))
    tf_f = f_box.text_frame
    p_f = tf_f.paragraphs[0]
    p_f.text = "FlashSystem 和 SAN Volume Controller"
    p_f.font.name = FONT_NAME
    p_f.font.size = Pt(14)
    p_f.font.color.rgb = C_TEXT_MUTED


def build_slide_02_pain_points(prs: Presentation) -> None:
    """P2: 為什麼通用 LLM 搞不定 IBM FlashSystem？"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_header(
        slide,
        "01 / 問題背景",
        "為什麼不能直接問 ChatGPT 或一般大語言模型？",
        "在企業級儲存維運現場，「聽起來很像對的答案」往往比「不知道」更危險。",
        2,
    )

    add_card(
        slide, 0.6, 1.85, 3.85, 4.9,
        title="1. 機型與版本邊界極為嚴格",
        bullets=[
            "• FlashSystem 橫跨 5000/5200/7300/9500 與 SVC，硬體規格差異大。",
            "• 軟體版本演進快（8.5 → 8.7 → 9.1），舊指令會直接被廢除或改名。",
            "• 最新韌體 Bug (APAR) 與安全通告更不在模型的舊訓練資料裡。",
            "• 通用模型常把不同代機型的答案「混在一起講」。",
        ],
        accent_top=True, accent_color=C_IBM_BLUE
    )

    add_card(
        slide, 4.75, 1.85, 3.85, 4.9,
        title="2. 錯字就出事的 CLI 與代碼",
        bullets=[
            "• 系統擁有 2,732 筆官方 CMMVC 錯誤碼與 497 條專屬指令。",
            "• 模型「憑印象」容易自創不存在的參數（例如不存在的 -suspend）。",
            "• 維運工程師若直接複製貼上執行，輕則報錯卡關，重則影響線上服務。",
            "• 必須要求「無出處，即無效」。",
        ],
        accent_top=True, accent_color=C_RED
    )

    add_card(
        slide, 8.9, 1.85, 3.85, 4.9,
        title="3. 傳統搜尋太慢且搜不到圖",
        bullets=[
            "• 官方 Redbooks 動輒數百頁，現場故障分秒必爭，翻手冊太慢。",
            "• 關鍵的接線圖、RAID 拓撲圖藏在 PDF 圖片裡，純文字搜尋找不到。",
            "• 目標：打造一位 24 小時待命、結合手冊 + 最新公告 + 社群經驗的 AI 專家。",
        ],
        accent_top=True, accent_color=C_GREEN
    )


def build_slide_03_live_comparison(prs: Presentation) -> None:
    """P3: 震撼實測對比 — 裸 LLM vs. Knowledge_DB RAG 系統 (9.1.0 Metro Mirror vs PBR)"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_header(
        slide,
        "01 / 實測對比",
        "眼見為憑：面對版本廢除陷阱，裸 LLM 與本系統的真實回答差異",
        "測試題目（真實測試集）：「在 FlashSystem 9.1.0 環境中，如何建立一組 Metro Mirror 一致性群組來同步兩個儲存系統的 Volume？」",
        3,
    )

    add_card(
        slide, 0.6, 1.8, 5.95, 5.05,
        title="❌ 裸 LLM 直接回答（無 RAG / 憑舊版訓練記憶）",
        bullets=[
            "【實測模型輸出摘要】：",
            "「完整教學：請透過 Remote Copy 建立，步驟如下：",
            "  1. 建立一致性群組：mkrcconsistgrp -name CG_MM_DB01",
            "  2. 建立配對關係：mkrcrelationship -master ... -aux ...",
            "  3. 啟動同步：startrcconsistgrp -primary master ...",
            "  4. 還特別註記：『這不是原則型複寫 (PBR)』...」",
            "",
            "🚨 致命問題分析：",
            "• 完全被過去 8.x 版本的海量舊文章誤導！",
            "• 不知道 9.1.0 已全面廢除傳統 Metro Mirror (Legacy Remote Copy)！",
            "• 寫得越詳細、越像教科書，現場工程師越容易照著過時架構白忙一場。",
        ],
        bg_color=C_RED_BG, border_color=C_RED, title_color=C_RED, body_size=12
    )

    add_card(
        slide, 6.8, 1.8, 5.95, 5.05,
        title="✅ Knowledge_DB RAG 系統回答（真實測試紀錄）",
        bullets=[
            "【本系統輸出摘要】：",
            "「🚨 版本廢除警示：在 Storage Virtualize 9.1.0+ 版本中，",
            "  傳統 Metro Mirror / Global Mirror 已被全面廢除並取代！」",
            "",
            "📋 官方唯一標準做法：改用 Policy-Based Replication (PBR)",
            "  1. 管理儲存分區：lsgridpartition / managegrid 家族",
            "  2. 建立磁區群組：mkvg -name <volume_group_name>",
            "  3. 建立同步原則：mkreplicationpolicy -type sync ... 套用至群組",
            "",
            "📚 原廠出處精確錨定：",
            "• Architecture Lifecycle Guide & 9.1.0 CLI Guide（第 431, 434 頁）",
            "• 第一時間攔截過時架構，直接導向 9.1.0 官方標準做法！",
        ],
        bg_color=C_GREEN_BG, border_color=C_GREEN, title_color=C_GREEN, body_size=12
    )


def build_slide_04_what_is_rag(prs: Presentation) -> None:
    """P4: 什麼是 RAG？它的核心原理是什麼？"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_header(
        slide,
        "01 / RAG 基本原理",
        "什麼是 RAG？白話來說，就是讓 AI 從「閉卷考試」變成「開卷考試」",
        "Retrieval-Augmented Generation（檢索增強生成）：先查證、再回答，把大模型的角色從「背誦者」變成「整理者」。",
        4,
    )

    add_card(
        slide, 0.6, 1.85, 5.95, 1.9,
        title="❌ 沒有 RAG（閉卷憑記憶考試）",
        bullets=[
            "• 同事發問 ➔ 大模型直接靠訓練時的模糊記憶硬答",
            "• 遇到 9.1.0 新版改動、冷門錯誤碼、最新 APAR 就容易「憑感覺編造」",
        ],
        bg_color=C_RED_BG, border_color=C_RED, title_color=C_RED, body_size=12
    )
    add_card(
        slide, 6.8, 1.85, 5.95, 1.9,
        title="✅ 有 RAG（開卷翻書再作答）",
        bullets=[
            "• 同事發問 ➔ 系統先去本地官方資料庫「翻出正確手冊頁碼與段落」",
            "• 再把「問題 + 原廠原文」一起交給 AI 整理，嚴格規定只能照原文回答！",
        ],
        bg_color=C_GREEN_BG, border_color=C_GREEN, title_color=C_GREEN, body_size=12
    )

    add_card(
        slide, 0.6, 4.05, 3.65, 2.75,
        title="步驟 1：檢索找書\n(Retrieval)",
        bullets=[
            "• 把使用者的問題轉成語意特徵與關鍵字。",
            "• 從本地向量資料庫精準撈出最相關的官方原文段落。",
        ],
        accent_top=True, accent_color=C_IBM_BLUE, body_size=12
    )
    add_arrow_right(slide, 4.35, 5.25, 0.35, 0.3)

    add_card(
        slide, 4.8, 4.05, 3.65, 2.75,
        title="步驟 2：增強組裝\n(Augmented)",
        bullets=[
            "• 把「找到的原廠手冊段落 + 頁碼」連同嚴格指令規則，一起塞進 Context。",
            "• 規定 AI：手冊沒寫的不能瞎編！",
        ],
        accent_top=True, accent_color=C_CYAN, body_size=12
    )
    add_arrow_right(slide, 8.55, 5.25, 0.35, 0.3)

    add_card(
        slide, 9.0, 4.05, 3.7, 2.75,
        title="步驟 3：整理生成\n(Generation)",
        bullets=[
            "• AI 根據這些權威依據，整理成繁體中文、步驟清晰且附帶手冊頁碼的解答。",
            "• 最後再經由白名單審計才輸出。",
        ],
        accent_top=True, accent_color=C_GREEN, body_size=12
    )


def build_slide_05_data_preparation(prs: Presentation) -> None:
    """P5: 建立本地端向量資料庫所需要的素材該如何準備？"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_header(
        slide,
        "01 / 素材準備",
        "建立本地端向量資料庫：需要準備哪些素材？又該如何處理？",
        "垃圾進、垃圾出（Garbage In, Garbage Out）：準確率的第一道防線是完整、乾淨且多模態的素材準備。",
        5,
    )

    add_card(
        slide, 0.6, 1.85, 4.5, 4.95,
        title="📦 需要準備的 4 類權威素材",
        bullets=[
            "1. 官方離線手冊包（101 本 PDF）：",
            "   涵蓋 8.7.1 ~ 9.1.3 各版本硬體與 CLI 手冊（經 SHA-256 去重）。",
            "",
            "2. 官方線上動態情報：",
            "   TechNotes、安全通告、Fix Central Release Notes & APAR。",
            "",
            "3. 結構化字典與社群素材：",
            "   • 2,732 條 CMMVC 錯誤碼 + 497 條 CLI 白名單",
            "   • IBM Community 討論區 Q&A 實戰帖",
            "",
            "4. 手冊內的架構圖與接線圖：",
            "   從 PDF 提取的高價值硬體拓撲圖。",
        ],
        bg_color=C_BLUE_BG, border_color=C_IBM_BLUE, title_color=C_IBM_BLUE, body_size=12
    )

    add_card(
        slide, 5.4, 1.85, 7.3, 1.1,
        title="步驟 1：清洗與去噪（TOC Filter）",
        bullets=["剔除 PDF 目錄頁（...... 114）、頁首頁尾與超連結大於 50% 的網頁側邊欄。"],
        accent_top=True, accent_color=C_RED, body_size=12
    )
    add_card(
        slide, 5.4, 3.1, 7.3, 1.25,
        title="步驟 2：本地離線 AI「看圖寫摘要」",
        bullets=["透過本地 Ollama (llama3.2-vision) 將接線圖、RAID 拓撲圖轉成繁中文字摘要。全程純本地離線，機密圖表免上傳雲端！"],
        accent_top=True, accent_color=C_CYAN, body_size=12
    )
    add_card(
        slide, 5.4, 4.5, 7.3, 1.1,
        title="步驟 3：智慧切片與分層隔離",
        bullets=["每段切 800 字、重疊 150 字，貼上檔名與頁碼標籤；動態資料與社群貼文獨立分庫，不污染主向量庫！"],
        accent_top=True, accent_color=C_IBM_BLUE, body_size=12
    )
    add_card(
        slide, 5.4, 5.75, 7.3, 1.05,
        title="步驟 4：轉成 768 維向量存進本地 ChromaDB + SQLite FTS5",
        bullets=["主知識庫達 640,765 筆切片（3.70 GB，梳理去重後），支援 Ollama 與離線 ONNX 雙軌備援。"],
        accent_top=True, accent_color=C_GREEN, body_size=12
    )


def build_slide_06_system_overview(prs: Presentation) -> None:
    """P6: 白話看懂系統全貌 — 一個大腦，三種入口"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_header(
        slide,
        "02 / 系統架構",
        "系統全貌：一個「單一真理大腦」，同時服務三個工作入口",
        "設計原則 (SSOT)：不管同事從哪個介面發問，背後的知識庫與防幻覺標準 100% 一致。",
        6,
    )

    add_card(
        slide, 0.8, 1.9, 3.5, 1.75,
        title="🌐 Web Portal 網頁入口",
        bullets=["• 手機 / 電腦瀏覽器直接開啟", "• 支援 Cloudflare Tunnel 遠端存取", "• 適合現場工程師與售前顧問"],
        accent_top=True, accent_color=C_CYAN, body_size=12
    )
    add_card(
        slide, 4.9, 1.9, 3.5, 1.75,
        title="🤖 AI 助手整合 (MCP)",
        bullets=["• 透過 FastMCP 接入 IDE / Claude", "• 輸入 @mention 直接召喚知識庫", "• 適合開發與寫自動化腳本"],
        accent_top=True, accent_color=C_IBM_BLUE, body_size=12
    )
    add_card(
        slide, 9.0, 1.9, 3.5, 1.75,
        title="💻 CLI / 獨立執行檔",
        bullets=["• 命令列快速查詢與增量同步", "• 支援打包成可攜式離線執行檔", "• 適合自動化測試與批次驗證"],
        accent_top=True, accent_color=C_DARK_BG, body_size=12
    )

    add_card(
        slide, 1.5, 4.1, 10.3, 1.45,
        title="🧠 中央推理核心 (rag_core.py — Single Source of Truth)",
        bullets=[
            "統一協調：意圖理解 ➔ 三層資料庫檢索 ➔ AI Agent 多輪工具查證 ➔ 防幻覺審計 ➔ 產出帶頁碼與連結引用的專家解答",
        ],
        bg_color=C_DARK_BG, border_color=C_IBM_BLUE, title_color=C_CYAN, text_color=C_TEXT_WHITE, title_size=17, body_size=13
    )

    add_card(slide, 1.5, 5.85, 3.2, 1.0, title="📚 三層知識架構", bullets=["主庫 + Support + 社群 Q&A"], body_size=12)
    add_card(slide, 5.05, 5.85, 3.2, 1.0, title="🛡️ 程式碼級防呆閘門", bullets=["497 CLI 白名單 + 參數檢查"], body_size=12)
    add_card(slide, 8.6, 5.85, 3.2, 1.0, title="📝 企業級權限與審計", bullets=["帳號審核 + 全量紀錄資料庫"], body_size=12)


def build_slide_07_three_tier_kb(prs: Presentation) -> None:
    """P7: 最新架構升級 — 三層獨立知識庫架構"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_header(
        slide,
        "02 / 知識庫分層",
        "最新架構升級：為什麼我們把知識庫拆成「獨立三層」？",
        "靜態 Redbooks 跟不上最新的安全漏洞與韌體 Bug，但又不能讓動態爬蟲污染 3.70 GB 官方主庫！",
        7,
    )

    add_card(
        slide, 0.6, 1.9, 3.85, 4.2,
        title="第一層：官方紅皮書主庫",
        bullets=[
            "• 儲存：ChromaDB (3.70 GB / 640,765 筆切片)",
            "• 來源：官方 Redbooks PDF、硬體與 CLI 指南、圖表摘要。",
            "• 定位：最高權威（Immutable Truth），受保護不可隨意寫入。",
        ],
        bg_color=C_BLUE_BG, border_color=C_IBM_BLUE, title_color=C_IBM_BLUE, title_size=15, body_size=12
    )

    add_card(
        slide, 4.75, 1.9, 3.85, 4.2,
        title="第二層：IBM Support 動態庫",
        bullets=[
            "• 儲存：support_kb.sqlite3 (33.5 MB) + 獨立向量庫 (186 MB)",
            "• 來源：TechNotes、安全通告、3 軌 Fix Central Release Notes 與 APAR。",
            "• 特色：結構化區分 fixed（已修復）與 open_known_issue（已知未解問題），每週自動同步！",
        ],
        bg_color=C_GREEN_BG, border_color=C_GREEN, title_color=C_GREEN, title_size=15, body_size=12
    )

    add_card(
        slide, 8.9, 1.9, 3.85, 4.2,
        title="第三層：IBM 社群 Q&A 參考庫",
        bullets=[
            "• 儲存：獨立社群參考資料庫 (community_vector_db, 16.4 MB)",
            "• 來源：IBM Community (Higher Logic) 討論區實戰問答與跨群組案例。",
            "• 定位：補充實戰線索，嚴格標註為「社群參考」，與原廠手冊區隔！",
        ],
        bg_color=C_AMBER_BG, border_color=C_AMBER, title_color=C_AMBER, title_size=15, body_size=12
    )

    add_card(
        slide, 0.6, 6.3, 12.1, 0.65,
        bullets=["💡 分層好處：Web 端回覆會自動附上可點擊的 Support 官方通告連結（support_bulletin），同時確保 3.70 GB 主庫安全無污染！"],
        bg_color=C_DARK_BG, border_color=C_DARK_BG, text_color=C_TEXT_WHITE, body_size=12
    )


def build_slide_08_hybrid_retrieval(prs: Presentation) -> None:
    """P8: 怎麼找得準？多通道融合檢索策略"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_header(
        slide,
        "02 / 檢索策略",
        "怎麼找得準？不能只靠「語意搜尋」，必須多通道融合",
        "比喻：找資料時，我們既需要懂意思的圖書館員，也需要精準的索引目錄、錯誤碼字典與最新通告快報。",
        8,
    )

    add_card(
        slide, 0.6, 1.9, 3.8, 3.7,
        title="1. 語意向量搜尋\n(ChromaDB)",
        bullets=[
            "• 擅長理解「白話描述與概念」",
            "• 例如問「雙活架構怎麼防腦裂？」能找到 Active Quorum Disk 文件。",
            "",
            "⚠️ 弱點：對純數字與專有代碼不敏感（容易把 1059 和 1060 混在一起）。",
        ],
        accent_top=True, accent_color=C_IBM_BLUE, body_size=12
    )

    add_card(
        slide, 4.75, 1.9, 3.8, 3.7,
        title="2. 原文關鍵字搜尋\n(SQLite FTS5)",
        bullets=[
            "• 針對數百萬切片與 Support 公告建立倒排索引",
            "• 擅長「精準字詞、APAR 編號與料號比對」",
            "• 例如精確鎖定 managegrid、01YM315 或 SVAPAR，毫秒級回傳。",
        ],
        accent_top=True, accent_color=C_CYAN, body_size=12
    )

    add_card(
        slide, 8.9, 1.9, 3.8, 3.7,
        title="3. 錯誤碼字典與版本路由",
        bullets=[
            "• 出現 CMMVCxxxx ➔ 走「Channel 0 快車道」0.001 秒精準命中。",
            "• 出現版本號 / APAR / 已知問題 ➔ 自動並聯查詢 Release Notes 結構化資料表。",
        ],
        accent_top=True, accent_color=C_GREEN, body_size=12
    )

    add_card(
        slide, 0.6, 5.85, 12.1, 1.0,
        title="🔄 RRF 動態融合排序 + 雙語術語自動擴展",
        bullets=["多通道結果透過倒數排名融合 (RRF) 整合；中文提問自動擴展成英文官方關鍵字（如 PBR / APAR 雙語召回），解決語言落差！"],
        bg_color=C_BLUE_BG, border_color=C_IBM_BLUE, body_size=12
    )


def build_slide_09_ai_agent(prs: Presentation) -> None:
    """P9: 【新增專頁】什麼是 AI Agent？從單次問答進化到多輪自主研究代理"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_header(
        slide,
        "02 / AI Agent 核心",
        "什麼是 AI Agent？從「只查一次的客服」進化到「資深研究工程師」",
        "一般 RAG 只查一輪就作答；我們的 ResearchAgent 會自己思考「證據夠不夠？」，並主動呼叫 8 大工具反覆查證！",
        9,
    )

    # 左側：ReAct 思考與行動迴圈
    add_card(
        slide, 0.6, 1.85, 4.7, 4.95,
        title="🔄 AI Agent 的 ReAct 自主思考迴圈",
        bullets=[
            "1. 思考 (Reason)：",
            "   收到複雜問題（如 9.1.0 某已知 Bug），先判斷單靠向量搜尋夠不夠。",
            "",
            "2. 行動 (Act — 呼叫專用工具)：",
            "   主動選擇合適的工具去查手冊、翻頁碼、查 Release Notes 或核對 CLI。",
            "",
            "3. 觀察與反思 (Observe)：",
            "   「這段摘要缺了前置步驟！」➔ 主動再呼叫 read_pdf_pages 往前後翻兩頁！",
            "",
            "4. 證據齊全才作答：",
            "   拼齊所有官方佐證後，才交給大模型合成最終解答。",
        ],
        bg_color=C_PURPLE_BG, border_color=C_PURPLE, title_color=C_PURPLE, body_size=12
    )

    # 右側：8 大工具地圖
    add_card(
        slide, 5.6, 1.85, 7.1, 4.95,
        title="🧰 ResearchAgent 具備的 8 大專用工具 (research_agent.py)",
        bullets=[
            "【官方主庫與 PDF 精查】",
            "  1. search_knowledge_base — 檢索主知識庫向量與圖表摘要",
            "  2. inspect_redbook_toc — 查閱紅皮書完整章節目錄架構",
            "  3. read_pdf_pages — 直接翻閱指定 PDF 原始頁碼全文",
            "  4. verify_cli_commands — 即時查證 497 條官方 CLI 語法與旗標",
            "",
            "【最新動態 Support 與社群線索】",
            "  5. search_support_bulletins — 搜尋 IBM Support 技術通告與安全公告",
            "  6. fetch_live_ibm_support — 即時連線補查最新 IBM 線上支援頁面",
            "  7. query_release_note_issues — 查詢各版 Release Notes / APAR 修復狀態",
            "  8. search_community_qa — 檢索 IBM Community 討論區實戰經驗",
        ],
        accent_top=True, accent_color=C_IBM_BLUE, body_size=12
    )


def build_slide_10_guardrails_flow(prs: Presentation) -> None:
    """P10: 怎麼確保不亂講？三道安全把關"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_header(
        slide,
        "02 / 防幻覺設計",
        "怎麼確保不亂講？AI 回答前後的三道「安全守門員」",
        "我們不信任大模型會自己乖乖聽話，而是用程式碼在回答前、中、後層層把關。",
        10,
    )

    add_card(
        slide, 0.6, 2.0, 3.6, 4.2,
        title="第一道：先問「有無歧義？」",
        bullets=[
            "模組：AmbiguityDetector",
            "",
            "• 檢查問題是否跨機型或跨版本（例如在 9.1.0 問傳統 Metro Mirror）。",
            "• 若有衝突或缺少前提，系統會主動警示或拆成「機型分支」，絕不亂猜單一答案。",
        ],
        bg_color=C_AMBER_BG, border_color=C_AMBER, title_color=C_AMBER, title_size=15, body_size=12
    )
    add_arrow_right(slide, 4.3, 3.9, 0.35, 0.3, color=C_IBM_BLUE)

    add_card(
        slide, 4.75, 2.0, 3.6, 4.2,
        title="第二道：Agent 主動補查",
        bullets=[
            "模組：ResearchAgent (8 工具)",
            "",
            "• 第一輪沒找齊資料怎麼辦？",
            "• AI Agent 會主動翻閱 PDF 原頁、查 Release Notes 或核對 CLI 旗標，補齊佐證後再回答。",
        ],
        bg_color=C_PURPLE_BG, border_color=C_PURPLE, title_color=C_PURPLE, title_size=15, body_size=12
    )
    add_arrow_right(slide, 8.45, 3.9, 0.35, 0.3, color=C_GREEN)

    add_card(
        slide, 8.9, 2.0, 3.8, 4.2,
        title="第三道：對照官方白名單",
        bullets=[
            "模組：GroundingAuditor",
            "",
            "• 逐字掃描 AI 寫出的所有 CLI 指令與參數旗標。",
            "• 比對 497 條官方白名單，抓到可疑或自創參數，直接退回給 AI 強制重寫！",
        ],
        bg_color=C_GREEN_BG, border_color=C_GREEN, title_color=C_GREEN, title_size=15, body_size=12
    )

    add_card(
        slide, 0.6, 6.4, 12.1, 0.55,
        bullets=["📌 設計哲學：Prompt 是「道德勸說」，程式碼檢查才是真正的「硬性防護牆」。"],
        bg_color=C_DARK_BG, border_color=C_DARK_BG, text_color=C_TEXT_WHITE, body_size=13
    )


def build_slide_11_web_vs_ide_parity(prs: Presentation) -> None:
    """P11: 雙端對齊故事 — 為什麼網頁版跟 IDE 回答不一樣？我們怎麼拉齊？"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_header(
        slide,
        "02 / 雙端對齊工程",
        "建置過程中的關鍵挑戰：讓「網頁版」達到跟「IDE 專家」一樣的水準",
        "早期問同樣的錯誤碼（如 CMMVC1026E），IDE 專家能給出深度架構解答，網頁版卻曾回「您無需執行任何操作」？",
        11,
    )

    add_card(
        slide, 0.6, 1.85, 5.4, 4.95,
        title="❌ 改造前：為什麼兩邊回答落差很大？",
        bullets=[
            "1. 推理模式不同：",
            "   IDE 具備「多步思考＋工具重查」閉環；舊版 Web Portal 只是「查一次就直出」的開環流水線。",
            "",
            "2. 網頁目錄超連結污染：",
            "   舊網頁切片混入大量側邊欄目錄，把真正解釋錯誤碼的正文擠出 Top-K。",
            "",
            "3. 原廠手冊的「字面陷阱」：",
            "   手冊對分區限制常寫 User response: None（意指架構禁止此操作）。舊版網頁沒提示詞引導，直接照字面回客戶「無需操作」！",
        ],
        bg_color=C_RED_BG, border_color=C_RED, title_color=C_RED, body_size=12
    )

    add_card(
        slide, 6.3, 1.85, 6.4, 4.95,
        title="✅ 我們做了 4 個動作，讓雙端回答趨近一致",
        bullets=[
            "1. 統一大腦 + AI Agent 能力下放（rag_core.py + research_agent.py）：",
            "   讓 Web Portal 共用同一個中央推理核心，同樣支援 8 大工具與多輪查證。",
            "",
            "2. 建立「錯誤碼直通車」與多通道融合：",
            "   將 2,732 筆 CMMVC 存進獨立 SQLite (0.001 秒命中並置頂)，不再靠運氣。",
            "",
            "3. 部署目錄降噪過濾器（is_pure_toc_chunk）：",
            "   自動剔除超連結超過 50% 的目錄頁，確保傳給 AI 的 100% 是技術正文。",
            "",
            "4. 升級專家提示詞（prompts.py）：",
            "   強制規定遇到 User response: None 時，必須拆解架構原因、給出檢查指令與雙向落地方案！",
        ],
        bg_color=C_GREEN_BG, border_color=C_GREEN, title_color=C_GREEN, body_size=12
    )


def build_slide_12_evolution_roadmap(prs: Presentation) -> None:
    """P12: 專案演進五階段 — 從踩坑中長出來的架構"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_header(
        slide,
        "03 / 踩坑與演進",
        "系統不是一天建成的：我們經歷了五個階段的踩坑與進化",
        "接下來分享開發過程中 3 個最具代表性的真實踩坑實錄，看我們如何一步步把準確率拉起來。",
        12,
    )

    stages = [
        ("階段 1", "基礎向量庫", "PDF 解析 + ChromaDB", "遭遇：目錄頁搶佔排名、大文本漂移"),
        ("階段 2", "混合檢索與對齊", "FTS5 + 2,732 錯誤碼字典", "解決：雙端回答落差、字面陷阱"),
        ("階段 3", "防幻覺防護牆", "497 白名單 + 參數檢查", "遭遇：MTU 誤判、髒資料繞過"),
        ("階段 4", "並行加速生產", "非同步生成 + Web Portal", "遭遇：115 秒 Cloudflare 524 逾時"),
        ("階段 5", "三層知識與 Agent", "Support + 社群 + 8 工具代理", "成果：即時掌握 APAR、高準確率上線"),
    ]

    for i, (st, name, feat, issue) in enumerate(stages):
        left = 0.55 + i * 2.48
        color = C_GREEN if i == 4 else C_IBM_BLUE
        add_card(
            slide, left, 2.1, 2.3, 4.4,
            title=f"{st}\n{name}",
            bullets=[
                f"核心能力：\n{feat}",
                "",
                f"關鍵轉折：\n{issue}",
            ],
            accent_top=True, accent_color=color, title_size=14, body_size=12
        )
        if i < 4:
            add_arrow_right(slide, left + 2.32, 4.1, 0.14, 0.25, color=C_TEXT_MUTED)


def build_slide_13_pitfall_1_noise(prs: Presentation) -> None:
    """P13: 踩坑實錄 (1) — 目錄頁污染 & MTU 誤判錯誤碼 (D-01 & D-06)"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_header(
        slide,
        "03 / 踩坑實錄 (一)",
        "檢索層的無聲殺手：AI 讀了一堆目錄頁、還把 MTU 當錯誤碼",
        "真實缺陷 D-01 & D-06：資料沒洗乾淨、正規表達式太天真，再聰明的大模型也會答非所問。",
        13,
    )

    add_card(
        slide, 0.6, 1.85, 5.95, 5.0,
        title="坑 1 (D-01)：PDF 目錄頁搶佔搜尋前三名",
        bullets=[
            "❌ 發生什麼事？",
            "問「Volume Mirroring 步驟」，系統撈回的前三名卻是：",
            "  「5.1 Overview ............... 114」",
            "  「5.2 Configuration Steps .... 118」",
            "AI 只知道在第 118 頁，看不到內容，只好回「請參閱手冊」。",
            "",
            "🔧 我們怎麼修？",
            "• 實作 TOC Chunk Filter：計算點狀符號（...）與頁碼密度，入庫前直接過濾目錄頁與索引頁。",
            "",
            "📈 成效：檢索 Top-5 雜訊大幅降低 87%！",
        ],
        accent_top=True, accent_color=C_RED, body_size=12
    )

    add_card(
        slide, 6.8, 1.85, 5.95, 5.0,
        title="坑 2 (D-06)：網路參數 MTU 9000 被當成錯誤碼",
        bullets=[
            "❌ 發生什麼事？",
            "問「用 chportethernet 設定 MTU 1500 與 9000？」",
            "因為程式用四位數 (\\d{4}) 抓錯誤碼，系統竟回答：",
            "「已偵測到錯誤碼 1500 與 9000，代表...」完全離題！",
            "",
            "🔧 我們怎麼修？",
            "• 建立網路/常見數值排除清單：{1024, 1500, 4096, 8080, 9000, 9200} 不得自動標為錯誤碼。",
            "• 必須符合 CMMVC 前綴或存在於官方 2,732 筆字典才觸發。",
            "",
            "📈 成效：同時問 MTU 9000 與錯誤碼 1059 也能精準拆解！",
        ],
        accent_top=True, accent_color=C_AMBER, body_size=12
    )


def build_slide_14_pitfall_2_poisoning(prs: Presentation) -> None:
    """P14: 踩坑實錄 (2) — D-09 知識庫污染與參數級突破"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_header(
        slide,
        "03 / 踩坑實錄 (二)",
        "魔高一尺的真實案例：髒檔案混進知識庫，還騙過了白名單！",
        "真實缺陷 D-09：為什麼明明有 497 條指令白名單，系統還是吐出了不存在的 chvolumegroup -suspend？",
        14,
    )

    add_card(
        slide, 0.6, 1.85, 3.85, 4.9,
        title="1. 雙重破防的原因 (RCA)",
        bullets=[
            "• 知識庫污染：",
            "  一份未經驗證的第三方 SOP PDF 混入庫中，裡面寫了假參數 chvolumegroup -suspend / -resume。",
            "",
            "• 白名單檢查有盲區：",
            "  舊版檢查器「只看指令第一個字」— 因為 chvolumegroup 是合法指令，後面帶了假參數居然直接被放行！",
        ],
        bg_color=C_RED_BG, border_color=C_RED, title_color=C_RED, body_size=12
    )

    add_card(
        slide, 4.75, 1.85, 3.85, 4.9,
        title="2. 三管齊下的徹底修復",
        bullets=[
            "• 清理並重建權威資料庫：",
            "  從 FTS5 移除污染 SOP，改為索引已核對原廠紅皮書 (REDP-5704) 的官方指南。",
            "",
            "• 審計器升級為「參數級檢查」：",
            "  建立 known_hallucination_map，只要抓到 -suspend / -resume 立刻攔截，強制糾正為官方正確指令 chvolumegroupreplication -mode independent / production。",
        ],
        bg_color=C_BLUE_BG, border_color=C_IBM_BLUE, title_color=C_IBM_BLUE, body_size=12
    )

    add_card(
        slide, 8.9, 1.85, 3.85, 4.9,
        title="3. 用回歸測試鎖死漏洞",
        bullets=[
            "• 寫成自動化測試：",
            "  tests/test_chvolumegroup_suspend_hallucination.py",
            "",
            "• 每次改版自動驗證兩件事：",
            "  1. 資料庫裡假指令命中率為 0",
            "  2. 審計器攔截率達 100%",
            "",
            "💡 教訓：每修好一個真實 Bug，就要變成一個永久的自動化測試！",
        ],
        bg_color=C_GREEN_BG, border_color=C_GREEN, title_color=C_GREEN, body_size=12
    )


def build_slide_15_pitfall_3_performance(prs: Presentation) -> None:
    """P15: 踩坑實錄 (3) — 115 秒 Cloudflare 524 逾時與多輪漂移 (D-05 & D-07)"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_header(
        slide,
        "03 / 踩坑實錄 (三)",
        "準確還不夠，還要快又穩：從 115 秒斷線優化到 30 秒回應",
        "真實缺陷 D-05 & D-07：解決了 Cloudflare 邊緣 100 秒斷線 (HTTP 524)，以及多輪對話「聊著聊著就跑題」的問題。",
        15,
    )

    chart_data = CategoryChartData()
    chart_data.categories = ["改造前 (串行生成)", "改造後 (並行 + FTS5)"]
    chart_data.add_series("平均回應耗時 (秒)", (115, 32))

    chart_frame = slide.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(0.6), Inches(1.9), Inches(5.6), Inches(4.8), chart_data
    )
    chart = chart_frame.chart
    chart.has_legend = False
    chart.has_title = True
    chart.chart_title.text_frame.text = "複雜問題端到端回應耗時對比 (秒)"
    chart.chart_title.text_frame.paragraphs[0].font.name = FONT_NAME
    chart.chart_title.text_frame.paragraphs[0].font.size = Pt(14)

    plot = chart.plots[0]
    plot.has_data_labels = True
    data_labels = plot.data_labels
    data_labels.font.name = FONT_NAME
    data_labels.font.size = Pt(14)
    data_labels.font.bold = True

    add_card(
        slide, 6.5, 1.9, 6.2, 2.3,
        title="⚡ 效能瓶頸 (D-05)：Cloudflare 100 秒 524 逾時",
        bullets=[
            "• 原因：原本「架構分析 → 指令 → 審計」依序排隊生成，加上檢索耗時 110–130 秒，直接撞上 Cloudflare 100 秒斷線牆。",
            "• 解法：改為 asyncio.gather 並行生成 + SQLite FTS5 秒級檢索，耗時降至 28–35 秒！",
        ],
        accent_top=True, accent_color=C_IBM_BLUE, body_size=12
    )

    add_card(
        slide, 6.5, 4.4, 6.2, 2.3,
        title="🎯 多輪漂移 (D-07)：Smart Context Isolation",
        bullets=[
            "• 原因：第一輪問 FS9200 硬體，第二輪改問授權，系統卻被舊對話綁架繼續搜硬體手冊。",
            "• 解法：追問保留脈絡，一旦偵測切換主題就自動隔離舊的檢索包袱，漂移率降至 0%！",
        ],
        accent_top=True, accent_color=C_GREEN, body_size=12
    )


def build_slide_16_case_study_honesty(prs: Presentation) -> None:
    """P16: 實戰案例 (二) — 最高級的準確，是「誠實說官方沒寫」"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_header(
        slide,
        "04 / 實戰成效",
        "另一個實戰案例：最高級的準確，是「誠實說官方沒寫」",
        "來自真實測試報告 (Q1)：客戶想從傳統 GMCV 直接轉換成 PBR (Policy-Based Replication)，怎麼做？",
        16,
    )

    add_card(
        slide, 0.6, 1.9, 4.5, 4.9,
        title="一般 AI 容易掉進的陷阱",
        bullets=[
            "• 客戶問「怎麼從 GMCV 轉換成 PBR？」",
            "• 許多 AI 會假設一定有一個「一鍵升級指令」，開始編造類似 migrate_gmcv_to_pbr 的步驟。",
            "",
            "• 事實上，IBM 官方手冊根本沒有記載從 GMCV 直接原地「無痛轉換」成 PBR 的指令！",
        ],
        bg_color=C_RED_BG, border_color=C_RED, title_color=C_RED, body_size=13
    )

    add_card(
        slide, 5.4, 1.9, 7.3, 4.9,
        title="✅ 本系統的真實回答策略（有幾分證據說幾分話）",
        bullets=[
            "1. 誠實宣告「官方未記載」：",
            "   明確告知工程師：經檢索原廠文件，並無 GMCV 直接轉換為 PBR 的過渡指令，兩者屬於不同複製機制，需重新規劃建立。",
            "",
            "2. 同時給出可執行的替代架構路線（5 步驟）：",
            "   評估 RPO/頻寬 ➔ 維護窗口停止舊 GMCV ➔ 準備目標 Pool ➔ 使用官方指令 mkreplicationpolicy / mkreplicationlink / mkreplicationvolume 重建 PBR ➔ 驗證切換。",
            "",
            "3. 附帶機型硬體真理提醒（避免現場接線踩雷）。",
        ],
        bg_color=C_GREEN_BG, border_color=C_GREEN, title_color=C_GREEN, body_size=12
    )


def build_slide_17_verification_scorecard(prs: Presentation) -> None:
    """P17: 我們怎麼驗證準確率？測試成績單"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_header(
        slide,
        "04 / 量化驗證",
        "不只是感覺變準了：用自動化測試套件交出成績單",
        "每次修改 Prompt、檢索邏輯、或新增 Support / 社群爬蟲後，都必須通過整套自動化回歸測試。",
        17,
    )

    add_stat_badge(slide, 0.6, 1.95, 2.8, 1.85, "80% ➔ 100%", "30 組 CMMVC 錯誤碼\n多跳診斷驗證 (24/30 PASS)", C_IBM_BLUE)
    add_stat_badge(slide, 3.7, 1.95, 2.8, 1.85, "90% PASS", "10 大跨架構矛盾衝突\n消歧辨析測試 (9/10 PASS)", C_GREEN)
    add_stat_badge(slide, 6.8, 1.95, 2.8, 1.85, "100% 攔截", "chvolumegroup -suspend\n偽造參數回歸測試通過", C_CYAN)
    add_stat_badge(slide, 9.9, 1.95, 2.8, 1.85, "87% 降噪", "PDF 目錄與索引雜訊\nTop-5 檢索干擾大幅下降", C_AMBER)

    add_card(
        slide, 0.6, 4.15, 12.1, 2.65,
        title="📋 完整自動化測試護城河（持續擴充中）",
        bullets=[
            "• 核心錯誤碼與架構衝突測試：test_30_error_codes_multihop_verification.md & test_10_architecture_clash_and_ambiguity_report.md。",
            "• Support 與 Release Notes 測試（tests/test_ibm_support_kb.py & test_fix_central_release_notes.py）：驗證巢狀 SVAPAR 表格、1600 字元截斷修復與雙語召回。",
            "• 社群 Q&A 測試（tests/test_community_qa.py）：驗證 Higher Logic 標題解析與跨群組擴展。",
            "• 資安與防幻覺回歸測試（tests/）：確保 JWT 撤銷、BYOK 金鑰遮罩與偽造 CLI 攔截 100% 運作正常。",
        ],
        body_size=12
    )


def build_slide_18_enterprise_security(prs: Presentation) -> None:
    """P18: 企業級安全、自動同步與跨機部署"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    add_header(
        slide,
        "04 / 企業級維運",
        "給團隊安心使用的企業級保障：安全、全量紀錄與自動化維運",
        "不只是技術原型 (POC)，而是具備權限控管、每週自動同步情報與一鍵跨機還原的生產力工具。",
        18,
    )

    add_card(
        slide, 0.6, 1.95, 3.85, 4.75,
        title="🔐 審核制認證與 BYOK",
        bullets=[
            "• auth.py：新帳號預設 pending，須管理員核准；PBKDF2 雜湊、5 次失敗鎖定 15 分鐘、JWT 即時撤銷。",
            "• key_manager.py：支援 BYOK，管理員可動態切換 Gemini / OpenAI API Key，或切換本地 Ollama。",
        ],
        accent_top=True, accent_color=C_IBM_BLUE, body_size=12
    )

    add_card(
        slide, 4.75, 1.95, 3.85, 4.75,
        title="📊 全量審計追蹤 (Audit Trail)",
        bullets=[
            "• audit_logger.py 將每次問答寫入 storage_audit.db。",
            "• 完整紀錄：提問全文、回答 Markdown、引用出處 JSON、Token 用量、估算費用與耗時。",
            "• 方便追蹤高頻問題，持續補足知識庫盲區。",
        ],
        accent_top=True, accent_color=C_CYAN, body_size=12
    )

    add_card(
        slide, 8.9, 1.95, 3.85, 4.75,
        title="🔄 自動排程同步與一鍵搬遷",
        bullets=[
            "• 每週自動排程（launchd）：自動執行 sync-support 與 sync-release-notes，情報永不過時。",
            "• 跨 Mac 一鍵匯出還原（bob_installer.py / Export_DB_For_New_Mac.command）：輕鬆複製整套環境與資料庫！",
        ],
        accent_top=True, accent_color=C_GREEN, body_size=12
    )


def build_slide_19_summary_qa(prs: Presentation) -> None:
    """P19: 總結與核心工程啟示 (Q&A)"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    set_slide_bg(slide, C_DARK_BG)

    t_box = slide.shapes.add_textbox(Inches(0.8), Inches(0.55), Inches(11.7), Inches(0.4))
    p = t_box.text_frame.paragraphs[0]
    p.text = f"04 / 總結與交流  |  {TOTAL_PAGES} / {TOTAL_PAGES}"
    p.font.name = FONT_NAME
    p.font.size = Pt(13)
    p.font.bold = True
    p.font.color.rgb = C_CYAN

    m_box = slide.shapes.add_textbox(Inches(0.8), Inches(1.0), Inches(11.7), Inches(0.7))
    p_m = m_box.text_frame.paragraphs[0]
    p_m.text = "帶得走的 3 個核心工程啟示"
    p_m.font.name = FONT_NAME
    p_m.font.size = Pt(32)
    p_m.font.bold = True
    p_m.font.color.rgb = C_TEXT_WHITE

    takeaways = [
        (
            "1. 資料分層乾淨與雙端一致，比換更大的模型更重要",
            "把目錄頁洗掉、把圖轉成摘要、分層隔離紅皮書主庫與動態 Support / 社群庫，並讓 Web 端共享 AI Agent 查證能力。",
            C_IBM_BLUE,
        ),
        (
            "2. 從「被動 RAG」進化到「AI Agent + 程式碼防線」",
            "AI Agent 主動透過 8 大工具翻原頁、查 APAR；後方再靠 497 條白名單與參數級審計把關，才真正敢用於生產現場。",
            C_CYAN,
        ),
        (
            "3. 把每一次踩坑，變成永久的自動化測試",
            "從 115 秒 524 逾時到 30 秒回應、從 MTU 誤判到攔截假指令，靠的是持續用真實測試案例迭代並鎖住品質。",
            C_GREEN,
        ),
    ]

    for idx, (title, desc, color) in enumerate(takeaways):
        top = 1.95 + idx * 1.35
        add_card(
            slide, 0.8, top, 11.7, 1.15,
            title=title,
            bullets=[desc],
            bg_color=RGBColor(0x1E, 0x29, 0x3B),
            border_color=color,
            title_color=color,
            text_color=C_TEXT_WHITE,
            title_size=16,
            body_size=13,
        )

    qa_box = slide.shapes.add_textbox(Inches(0.8), Inches(6.2), Inches(11.7), Inches(0.8))
    p_qa = qa_box.text_frame.paragraphs[0]
    p_qa.text = "謝謝大家！歡迎提問與交流 (Q & A)"
    p_qa.font.name = FONT_NAME
    p_qa.font.size = Pt(24)
    p_qa.font.bold = True
    p_qa.font.color.rgb = C_TEXT_WHITE
    p_qa.alignment = PP_ALIGN.CENTER


def main() -> None:
    """主程式：組裝並輸出 19 張 PowerPoint 簡報"""
    prs = Presentation()
    prs.slide_width = SLIDE_WIDTH
    prs.slide_height = SLIDE_HEIGHT

    builders = [
        build_slide_01_cover,
        build_slide_02_pain_points,
        build_slide_03_live_comparison,
        build_slide_04_what_is_rag,
        build_slide_05_data_preparation,
        build_slide_06_system_overview,
        build_slide_07_three_tier_kb,
        build_slide_08_hybrid_retrieval,
        build_slide_09_ai_agent,
        build_slide_10_guardrails_flow,
        build_slide_11_web_vs_ide_parity,
        build_slide_12_evolution_roadmap,
        build_slide_13_pitfall_1_noise,
        build_slide_14_pitfall_2_poisoning,
        build_slide_15_pitfall_3_performance,
        build_slide_16_case_study_honesty,
        build_slide_17_verification_scorecard,
        build_slide_18_enterprise_security,
        build_slide_19_summary_qa,
    ]

    for builder in builders:
        builder(prs)

    out_dir = os.path.join("docs", "presentations")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, "IBM_FlashSystem_RAG_Tech_Share.pptx")
    prs.save(out_path)
    print(f"成功產出簡報：{out_path}（共 {len(prs.slides)} 張投影片）")


if __name__ == "__main__":
    main()
