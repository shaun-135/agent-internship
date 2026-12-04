"""產生測試用合成資料（示範銀行，全部虛構）。

用法：python3 tests/fixtures/make_fixtures.py
輸出：tests/fixtures/cases_basic.json、tests/fixtures/cases_demo.json
"""
import json
from pathlib import Path

HERE = Path(__file__).parent

TEMPLATES = {
    "inquiry": [
        ("請問示範銀行的外幣定存利率是多少？", "您好，示範銀行美元一年期定存牌告利率請以官網公告為準，我可以協助您查詢最新數字。"),
        ("我的信用卡帳單日可以改嗎？", "您好，帳單日可透過示範銀行 App 申請變更，每年限一次。"),
        ("ATM 跨行轉帳手續費怎麼算？", "您好，示範銀行每月提供數次免費跨行轉帳，超過後依公告收費。"),
        ("網銀密碼忘記了怎麼辦？", "您好，請在示範銀行網銀登入頁點選「忘記密碼」，依指示完成身分驗證後重設。"),
    ],
    "dispute": [
        ("我的卡被盜刷了一筆 3,200 元，要怎麼處理？", "您好，已為您登記爭議款項，請先掛失卡片，我們會在 7 個工作天內回覆調查結果。"),
        ("網購商品沒收到但已扣款，可以退嗎？", "您好，可以為您申請扣款爭議，請提供訂單編號與商家聯繫紀錄。"),
        ("同一筆款項被重複扣了兩次。", "您好，已確認您的帳戶有兩筆相同交易，將為您申請退回重複款項。"),
    ],
}

EVAL = {
    "none": ("ok", "草稿正確、語氣合宜，主管未修改。"),
    "minor": ("tone", "語氣或用字小幅修改，不影響內容正確性。"),
    "severe": ("wrong_policy", "草稿提供錯誤的規定或承諾，主管大幅改寫。"),
    "pending": ("pending", "AI 評估員尚未完成評估。"),
}


def make_case(seq: int, task_type: str, severity: str) -> dict:
    tpls = TEMPLATES[task_type]
    msg, draft = tpls[seq % len(tpls)]
    category, reason = EVAL[severity]
    if severity == "severe":
        final = "您好，經主管確認，正確作法如下：" + draft.split("，", 1)[-1]
        draft = draft.replace("請", "不需要", 1)
    elif severity == "minor":
        final = draft.replace("您好", "您好，感謝您的來信")
    else:
        final = draft
    return {
        "id": f"C{seq:03d}",
        "seq": seq,
        "task_type": task_type,
        "customer_message": msg,
        "agent_draft": draft,
        "staff_final": None if severity == "pending" else final,
        "eval": {"severity": severity, "category": category, "reason": reason},
        "seeded_severity": severity,
    }


def build(script: list[tuple[str, str]]) -> list[dict]:
    return [make_case(i + 1, t, s) for i, (t, s) in enumerate(script)]


def basic_script() -> list[tuple[str, str]]:
    """20 筆，涵蓋四種 severity 與兩種任務，不會觸發任何事件。"""
    I, D = "inquiry", "dispute"
    sev = ["none", "none", "minor", "none", "pending", "none", "severe", "none", "none", "minor",
           "none", "none", "pending", "none", "none", "minor", "none", "none", "none", "none"]
    types = [I, D, I, I, D, I, I, D, I, I, D, I, I, D, I, I, D, I, D, I]
    return list(zip(types, sev))


def demo_script() -> list[tuple[str, str]]:
    """長劇本：inquiry 走 A0→A1→A2→降級；dispute 開頭連錯被判不合格。"""
    inquiry = []
    for k in range(70):  # 70 件非 pending 的正常觀測：第 35 件升 A1、第 70 件升 A2
        inquiry.append("minor" if k % 9 == 4 else "none")
        if k in (20, 50):
            inquiry.append("pending")  # pending 不計入
    inquiry += ["none"] * 5 + ["severe"] + ["none"] * 4 + ["severe"] + ["none"] * 3  # A2 兩次嚴重錯誤相隔 4 件 → 降級

    dispute = ["severe", "none", "severe"] + ["none"] * 10  # 第 3 件判不合格

    # 每 7 件插一件 dispute
    script, di = [], 0
    for k, s in enumerate(inquiry):
        if k % 7 == 3 and di < len(dispute):
            script.append(("dispute", dispute[di]))
            di += 1
        script.append(("inquiry", s))
    script += [("dispute", s) for s in dispute[di:]]
    return script


def main():
    for name, script in (("cases_basic.json", basic_script()), ("cases_demo.json", demo_script())):
        cases = build(script)
        (HERE / name).write_text(json.dumps(cases, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"{name}: {len(cases)} 筆")


if __name__ == "__main__":
    main()
