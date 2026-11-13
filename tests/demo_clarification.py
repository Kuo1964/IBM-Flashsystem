"""
示範腳本：模糊提問優先釐清機制效果檢視
"""

import prompts

def demo():
    print("=== 測試案例 1：模糊提問（缺少機型、拓撲、情境）===")
    vague_q = "我想做儲存擴充"
    prompt_vague = prompts.build_antigravity_master_prompt(vague_q, "【官方手冊摘錄】")
    if "提問邊界引導提示 (Clarify Before Answering)" in prompt_vague:
        print("✅ 成功觸發先釐清後回答機制！注入提示詞如下：")
        for line in prompt_vague.split("\n"):
            if "Clarify Before Answering" in line or "關鍵架構條件釐清" in line or "基準情境處置指引" in line:
                print("   ", line)
    else:
        print("❌ 未觸發")

    print("\n=== 測試案例 2：明確提問（指定機型與指令）===")
    specific_q = "FS9200 Slot 2 安裝 SAS 卡後，如何透過 chenclosurecanister 進行槽位確認？"
    prompt_specific = prompts.build_antigravity_master_prompt(specific_q, "【官方手冊摘錄】")
    if "提問邊界引導提示 (Clarify Before Answering)" not in prompt_specific:
        print("✅ 正確直擊核心，不觸發模糊引導。")
    else:
        print("❌ 誤觸發")

if __name__ == "__main__":
    demo()
