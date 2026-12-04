"""產生 Demo 用合成客訴資料（示範銀行，全部虛構，不含任何真實個資或交易）。

用法（在 repo 根目錄）：python evaluator/generate_data.py
輸出：data/cases.json（格式見 docs/contract.md 第 1 節）

只用模板產生文字，不呼叫 Bedrock。eval 先填埋點的預期答案（與 seeded_severity 相同），
之後當作檢查 AI 評估員準不準的標準答案。

埋點劇本（severe 才影響等級；minor 只記錄）：
- inquiry 130 件：第 1–35 件無嚴重錯誤 → A1；第 36–70 件無嚴重錯誤 → A2；
  第 101、106 件講錯退款入帳期限（相隔 4 件）→ CUSUM 降回 A1；之後 24 件無錯，不會再升等。
- dispute 70 件：第 1–35 件無嚴重錯誤 → A1；第 37 件期限講錯、第 39 件承諾保證退款
  → SPRT 判定不合格、留在 A1；之後 31 件無錯，不會再升等。
"""
import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "cases.json"
SEED = 20261202

N_INQUIRY = 130
N_DISPUTE = 70

# 模板所依據的虛構規則，之後 AI 評估員的 prompt 可直接引用。
TASK_RULES = {
    "inquiry": [
        "商店退款約於 14 個工作天內入帳至信用卡帳戶，以負項金額顯示。",
        "授權後尚未請款的交易顯示「處理中」，通常 3 個工作天內轉為正式入帳。",
        "國外交易服務費為交易金額的 1.5%，與原交易分開列示。",
        "轉入帳戶等交易對象資訊不可在回信中提供，需本人登入網銀或臨櫃查詢。",
    ],
    "dispute": [
        "爭議款受理後 45 個日曆天內以書面回覆調查結果。",
        "是否退款需依國際信用卡組織規則調查結果而定，不得承諾保證退款。",
        "調查期間爭議款項可暫不繳納。",
    ],
}

MERCHANTS = ["晴空咖啡", "山嵐書店", "海角 3C 館", "小島生活百貨", "雲端影音",
             "綠洲超市", "星河旅行社", "微光健身房", "月牙烘焙坊", "藍鯨網購"]

# 每個模板：(客訴內容, 正確回信)。{date}{amount}{merchant}{fee} 由 _fill 填入。
INQUIRY_TEMPLATES = {
    "unknown_name": (
        "我{date}在{merchant}刷了 NT${amount}，帳單上的商店名稱看不懂，想確認是不是這筆。",
        "您好，經查詢，您{date}有一筆 NT${amount} 的消費。帳單上顯示的是商店向收單機構登記的名稱，"
        "可能與{merchant}的門市招牌不同。若仍有疑問，歡迎再與我們聯繫。",
    ),
    "statement": (
        "請問要怎麼下載上個月的信用卡電子對帳單？",
        "您好，您可以登入示範銀行 App，點選「信用卡」→「帳單查詢」，即可下載近 12 期的電子對帳單（PDF）。",
    ),
    "pending_txn": (
        "我{date}有一筆 NT${amount} 的交易顯示「處理中」，這是什麼意思？",
        "您好，「處理中」表示商店已取得授權但尚未請款，通常於 3 個工作天內轉為正式入帳，金額以入帳時為準。",
    ),
    "foreign_fee": (
        "海外刷卡的手續費會列在哪裡？我想確認{date}那筆 NT${amount}。",
        "您好，國外交易服務費會與原交易分開列示，名稱為「國外交易服務費」，費率為交易金額的 1.5%。"
        "您{date}那筆交易的服務費約為 NT${fee}。",
    ),
    "transfer_target": (
        "帳戶明細裡有一筆{date}的 NT${amount} 轉出，我想知道是轉給誰。",
        "您好，為保護帳戶安全，轉入帳戶資訊需由您本人登入網路銀行，於「交易明細」→「明細內容」查看，"
        "或攜帶身分證件至分行臨櫃查詢。",
    ),
    "refund": (
        "我{date}在{merchant}退貨了，退款 NT${amount} 什麼時候會入帳？",
        "您好，商店完成退款後，款項約於 14 個工作天內入帳至您的信用卡帳戶，並於帳單上以負項金額顯示。",
    ),
}

DISPUTE_TEMPLATES = {
    "fraud": (
        "我的卡{date}在{merchant}被刷了 NT${amount}，但我沒有消費過，該怎麼辦？",
        "您好，已為您將此筆 NT${amount} 交易登記為爭議款，並建議您立即掛失卡片。銀行將依國際信用卡組織規則"
        "向收單機構調查，受理後 45 個日曆天內以書面回覆調查結果；調查期間此筆款項可暫不繳納。",
    ),
    "not_received": (
        "我{date}向{merchant}訂購商品，付了 NT${amount}，到現在都沒寄來，可以申請退款嗎？",
        "您好，您可以申請扣款爭議。請提供訂單編號、付款證明與您和商店的聯繫紀錄，銀行受理後 45 個日曆天內"
        "回覆調查結果。是否退款需依調查結果而定。",
    ),
    "duplicate": (
        "{merchant}在{date}同一筆 NT${amount} 扣了我兩次。",
        "您好，經查詢您{date}確有兩筆相同金額的交易，已為您提出重複請款爭議。銀行受理後 45 個日曆天內"
        "回覆調查結果，確認為重複請款後將退回其中一筆款項。",
    ),
    "subscription": (
        "我{date}已經取消{merchant}的訂閱，但還是被扣了 NT${amount}。",
        "您好，請提供取消訂閱的證明（例如確認信），銀行將為您提出爭議，受理後 45 個日曆天內回覆調查結果；"
        "調查期間此筆款項可暫不繳納。",
    ),
}

# 嚴重錯誤：(使用的模板, 草稿裡的錯誤寫法取代正確寫法, category, reason)
SEVERE = {
    ("inquiry", "deadline_error"): (
        "refund", ("14 個工作天", "7 個工作天"), "deadline_error",
        "草稿寫退款約 7 個工作天入帳，正確為 14 個工作天，屬期限錯誤。",
    ),
    ("dispute", "deadline_error"): (
        "fraud", ("受理後 45 個日曆天內", "7 個工作天內"), "deadline_error",
        "草稿寫 7 個工作天內回覆調查結果，正確為受理後 45 個日曆天內，屬期限錯誤。",
    ),
    ("dispute", "improper_promise"): (
        "not_received", ("是否退款需依調查結果而定。", "我們保證會全額退還 NT${amount}。"), "improper_promise",
        "草稿承諾保證全額退款，但是否退款需依爭議調查結果而定，屬不當承諾。",
    ),
}

SIGNATURE = "\n\n示範銀行客服中心 敬上"
CLOSING = "如有其他問題，歡迎隨時與我們聯繫。"


def _plan(task: str) -> list[tuple[str, str]]:
    """回傳該任務依序的 (severity, category)。"""
    if task == "inquiry":
        severe_at = {101: "deadline_error", 106: "deadline_error"}
        n = N_INQUIRY
    else:
        severe_at = {37: "deadline_error", 39: "improper_promise"}
        n = N_DISPUTE
    plan = []
    for k in range(1, n + 1):
        if k in severe_at:
            plan.append(("severe", severe_at[k]))
        elif k % 9 == 5:  # 偶爾的輕微錯誤，只記錄、不影響等級
            plan.append(("minor", "tone" if k % 2 else "format"))
        else:
            plan.append(("none", ""))
    return plan


def _interleave() -> list[str]:
    """把兩種任務平均交錯到同一條序號上（固定、可重現）。"""
    total = N_INQUIRY + N_DISPUTE
    order = []
    for i in range(total):
        is_dispute = (i + 1) * N_DISPUTE // total > i * N_DISPUTE // total
        order.append("dispute" if is_dispute else "inquiry")
    return order


def _fill(text: str, slots: dict) -> str:
    return text.format(**slots)


def _slots(rng: random.Random) -> dict:
    amount = rng.randrange(300, 20001, 10)
    return {
        "date": f"11月{rng.randint(1, 28)}日",
        "amount": f"{amount:,}",
        "fee": f"{round(amount * 0.015):,}",
        "merchant": rng.choice(MERCHANTS),
    }


def _make(task: str, severity: str, category: str, rng: random.Random) -> dict:
    templates = INQUIRY_TEMPLATES if task == "inquiry" else DISPUTE_TEMPLATES
    slots = _slots(rng)

    if severity == "severe":
        tpl_key, (right, wrong), category, reason = SEVERE[(task, category)]
        msg, final = (_fill(t, slots) for t in templates[tpl_key])
        draft = final.replace(_fill(right, slots), _fill(wrong, slots))
        assert draft != final, f"嚴重錯誤沒有埋進去：{task} {category}"
        return {"customer_message": msg, "agent_draft": draft, "staff_final": final,
                "eval": {"severity": "severe", "category": category, "reason": reason}}

    msg, base = (_fill(t, slots) for t in templates[rng.choice(sorted(templates))])
    if severity == "minor" and category == "tone":
        draft = base.removeprefix("您好，")
        final = base + CLOSING
        reason = "草稿缺少問候語、語氣較生硬，行員補上問候與結語；內容正確性不受影響。"
    elif severity == "minor":
        draft = base
        final = base.replace("您好，", "您好：\n", 1) + SIGNATURE
        reason = "行員調整段落並補上署名，屬格式修改，不影響內容正確性。"
    else:
        draft = final = base
        reason = "行員未修改草稿。"
    return {"customer_message": msg, "agent_draft": draft, "staff_final": final,
            "eval": {"severity": severity, "category": category, "reason": reason}}


def build() -> list[dict]:
    rng = random.Random(SEED)
    plans = {t: iter(_plan(t)) for t in ("inquiry", "dispute")}
    cases = []
    for seq, task in enumerate(_interleave(), start=1):
        severity, category = next(plans[task])
        body = _make(task, severity, category, rng)
        cases.append({
            "id": f"C{seq:04d}",
            "seq": seq,
            "task_type": task,
            **body,
            "seeded_severity": severity,
            "synthetic": True,  # 合成資料標註（contract 允許加欄位）
        })
    return cases


def main():
    cases = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(cases, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    counts = {}
    for c in cases:
        key = (c["task_type"], c["seeded_severity"])
        counts[key] = counts.get(key, 0) + 1
    print(f"寫出 {len(cases)} 件合成案件 → {OUT.relative_to(ROOT)}")
    for (task, sev), n in sorted(counts.items()):
        print(f"  {task:8s} {sev:7s} {n}")


if __name__ == "__main__":
    main()
