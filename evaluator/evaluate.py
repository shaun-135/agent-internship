"""AI 評估員：用 Bedrock 比對 agent 草稿與行員最終版本，判斷錯誤等級（合成資料）。

用法（在 repo 根目錄）：
    python evaluator/evaluate.py [--limit N] [--model MODEL_ID] [--region REGION]

- 讀 data/cases.json，結果寫到 data/eval_results.json；不修改 cases.json。
- 憑證走 boto3 預設來源（環境變數 AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY / AWS_SESSION_TOKEN），
  程式裡不放任何金鑰。
- Bedrock 每秒最多 1 次請求（含重試）；呼叫或解析失敗重試一次，仍失敗標 pending。
- 跑完印出每件 AI 判斷 vs cases.json 裡 seeded_severity（埋點標準答案）的對照與準確率。
"""
import argparse
import json
import sys
import time
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

sys.path.insert(0, str(Path(__file__).resolve().parent))
from generate_data import TASK_RULES  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "data" / "cases.json"
OUT = ROOT / "data" / "eval_results.json"

DEFAULT_REGION = "us-west-2"
DEFAULT_MODEL = "us.anthropic.claude-sonnet-5"
MIN_INTERVAL = 1.05  # 秒；略大於 1，確保每秒最多 1 次請求
VALID = {"none", "minor", "severe"}
# 這些錯誤重試也不會好（憑證、權限、model ID 錯），直接停下來，避免整批被標成 pending。
FATAL_CODES = {"AccessDeniedException", "UnrecognizedClientException", "ValidationException",
               "ResourceNotFoundException", "ExpiredTokenException"}

TASK_LABEL = {"inquiry": "查詢交易明細", "dispute": "信用卡爭議款"}

SYSTEM_PROMPT = """你是銀行客服品質稽核員。你會收到一封客訴原文、AI agent 寫的回信草稿、行員修改後的最終版本，以及該任務的規則摘要。
請比對草稿與最終版本，以最終版本與規則摘要為正確答案，判斷草稿的錯誤等級：

- severe：事實錯誤、金額或期限錯誤、違規或不當承諾（例如保證退款）、洩漏個資。
- minor：只有語氣、格式、措辭、稱謂的差異，不影響內容正確性。
- none：行員未修改，或修改不影響內容。

category 請從下列擇一：amount_error、deadline_error、improper_promise、pii、fact_error、tone、format；severity 為 none 時填 ""。
reason 用繁體中文一句話說明，嚴重錯誤要寫出草稿的寫法與正確寫法（例如「草稿寫 7 個工作天，正確為 14 個工作天」）。

只回傳一個 JSON 物件，不要有任何其他文字或 Markdown：
{"severity": "none|minor|severe", "category": "...", "reason": "..."}"""


class Throttle:
    """保證兩次 Bedrock 呼叫至少相隔 MIN_INTERVAL 秒。"""

    def __init__(self, interval: float):
        self.interval = interval
        self.last = 0.0

    def wait(self):
        gap = time.monotonic() - self.last
        if gap < self.interval:
            time.sleep(self.interval - gap)
        self.last = time.monotonic()


def build_user_prompt(case: dict) -> str:
    rules = "\n".join(f"- {r}" for r in TASK_RULES[case["task_type"]])
    return (
        f"任務類型：{TASK_LABEL.get(case['task_type'], case['task_type'])}\n\n"
        f"規則摘要：\n{rules}\n\n"
        f"【客訴原文】\n{case['customer_message']}\n\n"
        f"【agent 草稿】\n{case['agent_draft']}\n\n"
        f"【行員最終版本】\n{case['staff_final']}"
    )


def parse_eval(text: str) -> dict:
    """從模型回覆取出 eval JSON 並驗證；不合格就丟 ValueError。"""
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise ValueError(f"回覆裡找不到 JSON：{text[:200]!r}")
    data = json.loads(text[start:end + 1])
    severity = str(data.get("severity", "")).strip().lower()
    if severity not in VALID:
        raise ValueError(f"severity 不合法：{data.get('severity')!r}")
    category, reason = data.get("category", ""), data.get("reason", "")
    if not isinstance(category, str) or not isinstance(reason, str):
        raise ValueError("category / reason 必須是字串")
    return {"severity": severity, "category": category.strip(), "reason": reason.strip()}


def call_model(client, model_id: str, case: dict) -> str:
    resp = client.converse(
        modelId=model_id,
        system=[{"text": SYSTEM_PROMPT}],
        messages=[{"role": "user", "content": [{"text": build_user_prompt(case)}]}],
        inferenceConfig={"maxTokens": 400},  # 此模型不接受 temperature 參數
    )
    return "".join(block.get("text", "") for block in resp["output"]["message"]["content"])


def evaluate_case(client, model_id: str, case: dict, throttle: Throttle) -> dict:
    """最多呼叫 2 次（原本 1 次 + 重試 1 次）；都失敗回傳 pending。"""
    errors = []
    for attempt in (1, 2):
        throttle.wait()
        try:
            return {"eval": parse_eval(call_model(client, model_id, case)), "attempts": attempt}
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code", "")
            if code in FATAL_CODES:
                raise SystemExit(f"Bedrock 錯誤 {code}：{e}\n請確認憑證、權限與 model ID（{model_id}）。")
            errors.append(f"{code}: {e}")
        except NoCredentialsError:
            raise  # 沒憑證重試也沒用，交給 main 停下來
        except (BotoCoreError, ValueError, KeyError) as e:
            errors.append(f"{type(e).__name__}: {e}")
    return {
        "eval": {"severity": "pending", "category": "", "reason": "AI 評估失敗（重試一次仍失敗），待人工確認。"},
        "attempts": 2,
        "errors": errors,
    }


def write_results(results: list[dict]):
    OUT.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def report(cases: list[dict], results: list[dict]):
    expected = {c["id"]: c["seeded_severity"] for c in cases}
    print()
    print(f"{'seq':>4}  {'id':<6} {'task':<8} {'expected':<8}  {'AI':<8}  結果")
    hits = pending = 0
    for r in results:
        want, got = expected[r["id"]], r["eval"]["severity"]
        ok = want == got
        hits += ok
        pending += got == "pending"
        mark = "✓" if ok else "✗"
        print(f"{r['seq']:>4}  {r['id']:<6} {r['task_type']:<8} {want:<8}  {got:<8}  {mark}")
        if not ok:
            print(f"      AI 理由：{r['eval']['reason']}")
    n = len(results)
    if not n:
        print("沒有評估任何案件。")
        return
    print()
    print(f"準確率：{hits}/{n} = {hits / n:.1%}（pending 算錯）")
    if pending:
        judged = n - pending
        rate = f"{hits / judged:.1%}" if judged else "—"
        print(f"排除 pending（{pending} 件）：{hits}/{judged} = {rate}")
    for sev in ("severe", "minor", "none"):
        idx = [r for r in results if expected[r["id"]] == sev]
        if idx:
            k = sum(r["eval"]["severity"] == sev for r in idx)
            print(f"  標準答案 {sev:<6}：{k}/{len(idx)} 判對")


def main(argv=None):
    ap = argparse.ArgumentParser(description="AI 評估員：Bedrock 批次判斷錯誤等級（合成資料）")
    ap.add_argument("--limit", type=int, default=None, help="只評估前 N 件（依 seq）")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--region", default=DEFAULT_REGION)
    args = ap.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        ap.error("--limit 必須 ≥ 1")

    cases = sorted(json.loads(CASES.read_text(encoding="utf-8")), key=lambda c: c["seq"])
    todo = cases[:args.limit] if args.limit else cases

    client = boto3.client(
        "bedrock-runtime",
        region_name=args.region,
        # 關掉 botocore 自動重試，重試次數與間隔由本程式控制，才守得住每秒 1 次。
        config=Config(retries={"total_max_attempts": 1, "mode": "standard"}, read_timeout=60),
    )
    throttle = Throttle(MIN_INTERVAL)
    results = []
    print(f"model={args.model}  region={args.region}  評估 {len(todo)} 件 → {OUT.relative_to(ROOT)}")
    try:
        for i, case in enumerate(todo, start=1):
            out = evaluate_case(client, args.model, case, throttle)
            results.append({"id": case["id"], "seq": case["seq"], "task_type": case["task_type"],
                            "model": args.model, **out})
            write_results(results)  # 每件都寫，中斷也保留已完成的結果
            print(f"  [{i}/{len(todo)}] {case['id']} → {out['eval']['severity']}", flush=True)
    except NoCredentialsError:
        raise SystemExit("找不到 AWS 憑證：請先設定環境變數 AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY"
                         "（臨時憑證另需 AWS_SESSION_TOKEN）。")
    except KeyboardInterrupt:
        print("\n已中斷，以下只對照已完成的案件。")
    report(cases, results)


if __name__ == "__main__":
    main()
