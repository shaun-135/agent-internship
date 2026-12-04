"""把 AI 評估結果（data/eval_results.json）合併進 cases.json 的 eval，讓引擎使用 AI 判定。

用法（在 repo 根目錄）：
    python3 -m engine.merge_eval            # 只預覽：列出會改哪些案件，不寫檔
    python3 -m engine.merge_eval --write    # 寫回 data/cases.json

規則（對齊 docs/contract.md：只加欄位、不改名）：
- eval 換成 AI 的 {severity, category, reason}；seeded_severity（埋點答案）保留不動。
- 新增 eval_source（"ai" 或 "seeded"）與 eval_model（AI 用的模型，沒有就不加）。
- eval_results.json 沒有這件案件 → 保留原本的 eval，eval_source = "seeded"，並印警告。
- AI 判 pending 照樣寫入，引擎不計入統計。
- 不呼叫任何 LLM，不修改 evaluator/ 與 eval_results.json。重複執行結果相同。
全部為合成資料，「示範銀行」為虛構銀行。
"""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
EVAL_KEYS = ("severity", "category", "reason")


def merge(cases: list[dict], results: list[dict]) -> tuple[list[dict], dict]:
    """回傳 (合併後的新 cases, 摘要)。不修改輸入。"""
    by_id = {r["id"]: r for r in results if isinstance(r, dict) and "id" in r}
    out, changes, missing = [], Counter(), []
    for c in cases:
        c = dict(c)
        r = by_id.get(c["id"])
        old = (c.get("eval") or {}).get("severity")
        if r is None or not isinstance(r.get("eval"), dict):
            missing.append(c["id"])
            c.setdefault("eval_source", "seeded")
        else:
            c["eval"] = {k: r["eval"].get(k, "") for k in EVAL_KEYS}
            c["eval_source"] = "ai"
            if r.get("model"):
                c["eval_model"] = r["model"]
            new = c["eval"]["severity"]
            if new != old:
                changes[(old, new)] += 1
        out.append(c)
    extra = sorted(set(by_id) - {c["id"] for c in cases})
    return out, {"total": len(cases), "merged": len(cases) - len(missing), "missing": missing,
                 "changes": dict(changes), "extra": extra}


def main(argv=None):
    ap = argparse.ArgumentParser(description="把 eval_results.json 合併進 cases.json")
    ap.add_argument("--cases", default=str(DATA / "cases.json"))
    ap.add_argument("--results", default=str(DATA / "eval_results.json"))
    ap.add_argument("--out", default=None, help="輸出路徑，預設寫回 --cases")
    ap.add_argument("--write", action="store_true", help="真的寫檔；沒加只預覽")
    args = ap.parse_args(argv)

    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    results = json.loads(Path(args.results).read_text(encoding="utf-8"))
    merged, s = merge(cases, results)

    print(f"案件 {s['total']} 件，合併 AI 判定 {s['merged']} 件")
    for (old, new), n in sorted(s["changes"].items(), key=lambda kv: -kv[1]):
        print(f"  severity {old} → {new}：{n} 件")
    if not s["changes"]:
        print("  severity 沒有變動")
    if s["missing"]:
        print(f"警告：{len(s['missing'])} 件在 eval_results.json 找不到，保留原本的 eval："
              f"{', '.join(s['missing'][:10])}", file=sys.stderr)
    if s["extra"]:
        print(f"警告：eval_results.json 有 {len(s['extra'])} 件不在 cases.json，已略過", file=sys.stderr)

    if not args.write:
        print("（預覽模式，沒有寫檔。加 --write 才會寫入）")
        return
    out = Path(args.out or args.cases)
    out.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已寫入 {out}")


if __name__ == "__main__":
    main()
