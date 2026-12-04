"""考核 AI 評估員（合成資料，示範銀行為虛構銀行）。

兩層：
    第 1 層（對答案）：AI 判定（data/eval_results.json）對埋點答案（cases.json 的 seeded_severity）。
    第 2 層（對人工）：固定種子抽 20 封，由人工盲標（不看 AI 判定），存成 data/human_labels.json，
                     再算人工對 AI 的一致率與 Cohen's κ。沒有標註檔時回傳 None（畫面顯示「待標註」）。

升降級引擎只把 severe 當錯誤，所以除了三級（none / minor / severe），也算「是否嚴重」的二元版本。

用法（在 repo 根目錄）：
    python3 -m analysis.evaluator_audit

只用標準函式庫，不呼叫任何 LLM。
"""
import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
LABELS3 = ["none", "minor", "severe"]
LABELS2 = ["non_severe", "severe"]
SEED = 20261204
SAMPLE_PLAN = {"severe": None, "minor": 8, "none": 8}  # None = 全部


# ---------- 純函式 ----------
def to_binary(sev: str) -> str:
    return "severe" if sev == "severe" else "non_severe"


def confusion(truth, pred, labels):
    """回傳 {truth: {pred: count}}；不在 labels 內的值（例如 pending）略過。"""
    m = {t: {p: 0 for p in labels} for t in labels}
    for t, p in zip(truth, pred):
        if t in m and p in m[t]:
            m[t][p] += 1
    return m


def agreement(m) -> float | None:
    n = sum(sum(r.values()) for r in m.values())
    return sum(m[k][k] for k in m) / n if n else None


def cohen_kappa(m) -> float | None:
    """κ = (p_o − p_e) / (1 − p_e)。p_e = 1（雙方都只用同一類）時無定義，回傳 None。"""
    labels = list(m)
    n = sum(sum(r.values()) for r in m.values())
    if not n:
        return None
    po = sum(m[k][k] for k in labels) / n
    row = {k: sum(m[k].values()) for k in labels}
    col = {k: sum(m[t][k] for t in labels) for k in labels}
    pe = sum(row[k] * col[k] for k in labels) / (n * n)
    if pe >= 1:
        return None
    return (po - pe) / (1 - pe)


def severe_scores(m2):
    """二元矩陣（truth 列、pred 欄）的嚴重錯誤召回率與精確率。"""
    tp = m2["severe"]["severe"]
    fn = m2["severe"]["non_severe"]
    fp = m2["non_severe"]["severe"]
    return {"tp": tp, "fn": fn, "fp": fp,
            "recall": tp / (tp + fn) if tp + fn else None,
            "precision": tp / (tp + fp) if tp + fp else None}


def compare(truth, pred) -> dict:
    """三級與二元的完整比較；truth 與 pred 為等長的 severity 字串序列。"""
    pairs = [(t, p) for t, p in zip(truth, pred) if t in LABELS3 and p in LABELS3]
    t3 = [t for t, _ in pairs]
    p3 = [p for _, p in pairs]
    m3 = confusion(t3, p3, LABELS3)
    m2 = confusion([to_binary(x) for x in t3], [to_binary(x) for x in p3], LABELS2)
    minor_to_none = m3["minor"]["none"]
    return {"n": len(pairs), "skipped": len(truth) - len(pairs),
            "matrix3": m3, "agree3": agreement(m3), "kappa3": cohen_kappa(m3),
            "matrix2": m2, "agree2": agreement(m2), "kappa2": cohen_kappa(m2),
            "severe": severe_scores(m2), "minor_to_none": minor_to_none}


def pick_sample(cases, plan=SAMPLE_PLAN, seed=SEED):
    """依 seeded_severity 分層抽樣，回傳打亂後的案件 id 清單。同 seed 同結果。"""
    rng = random.Random(seed)
    picked = []
    for sev in ("severe", "minor", "none"):
        ids = sorted(c["id"] for c in cases if c.get("seeded_severity") == sev)
        k = plan.get(sev)
        picked += ids if k is None or k >= len(ids) else rng.sample(ids, k)
    rng.shuffle(picked)
    return picked


def parse_labels(raw) -> dict:
    """human_labels.json → {case_id: severity}。接受 {"labels":[{id,severity}]}、[{id,severity}] 或 {id: severity}。"""
    if raw is None:
        return {}
    items = raw.get("labels", raw) if isinstance(raw, dict) else raw
    if isinstance(items, dict):
        out = dict(items)
    else:
        out = {x["id"]: x.get("severity") for x in items if isinstance(x, dict) and "id" in x}
    return {k: str(v).strip().lower() for k, v in out.items() if str(v).strip().lower() in LABELS3}


# ---------- 組裝 ----------
def read_json(path: Path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def audit(cases, eval_results, human_raw=None, seed=SEED) -> dict:
    by_id = {c["id"]: c for c in cases}
    ai = {r["id"]: (r.get("eval") or {}).get("severity") for r in eval_results or []}
    ids = sorted(i for i in ai if i in by_id)
    layer1 = compare([by_id[i].get("seeded_severity") for i in ids], [ai[i] for i in ids]) if ids else None
    if layer1:
        layer1["minor_to_none_ids"] = [i for i in ids if by_id[i].get("seeded_severity") == "minor" and ai[i] == "none"]

    sample = pick_sample(cases, seed=seed)
    human = parse_labels(human_raw)
    labeled = [i for i in sample if i in human and i in ai]
    layer2 = None
    if labeled:
        layer2 = {"labeled": len(labeled), "total": len(sample),
                  "vs_ai": compare([human[i] for i in labeled], [ai[i] for i in labeled]),
                  "vs_truth": compare([by_id[i].get("seeded_severity") for i in labeled], [human[i] for i in labeled]),
                  "disagree": [{"id": i, "human": human[i], "ai": ai[i]} for i in labeled if human[i] != ai[i]]}
    return {"seed": seed, "plan": SAMPLE_PLAN, "layer1": layer1, "layer2": layer2,
            "sample": [{"id": i, "customer": by_id[i].get("customer_message", ""),
                        "draft": by_id[i].get("agent_draft", ""), "final": by_id[i].get("staff_final", "")}
                       for i in sample]}


def load_and_audit(data_dir: Path = DATA) -> dict:
    return audit(read_json(data_dir / "cases.json", []), read_json(data_dir / "eval_results.json", []),
                 read_json(data_dir / "human_labels.json"))


# ---------- CLI ----------
def _f(x, pct=False):
    if x is None:
        return "—"
    return f"{x * 100:.1f}%" if pct else f"{x:.3f}"


def _print_matrix(title, m):
    labels = list(m)
    print(f"\n{title}（列 = 參照，欄 = 被考核者）")
    print("          " + "".join(f"{p:>12}" for p in labels))
    for t in labels:
        print(f"{t:>10}" + "".join(f"{m[t][p]:>12}" for p in labels))


def main():
    r = load_and_audit()
    l1 = r["layer1"]
    print("=== 第 1 層：AI 對埋點答案 ===")
    if not l1:
        print("找不到 data/eval_results.json")
    else:
        _print_matrix("三級混淆矩陣", l1["matrix3"])
        s = l1["severe"]
        print(f"\n件數 {l1['n']}（略過 {l1['skipped']}）")
        print(f"三級：一致率 {_f(l1['agree3'], True)}，κ = {_f(l1['kappa3'])}")
        print(f"二元（是否嚴重）：一致率 {_f(l1['agree2'], True)}，κ = {_f(l1['kappa2'])}")
        print(f"嚴重錯誤：召回率 {_f(s['recall'], True)}（{s['tp']}/{s['tp'] + s['fn']}），"
              f"精確率 {_f(s['precision'], True)}（{s['tp']}/{s['tp'] + s['fp']}）")
        print(f"輕微被判成無錯：{l1['minor_to_none']} 件")
    print("\n=== 第 2 層：人工對 AI ===")
    l2 = r["layer2"]
    if not l2:
        print(f"待標註：抽樣 {len(r['sample'])} 封，請在網頁「評估員考核」頁標註後存成 data/human_labels.json")
    else:
        a = l2["vs_ai"]
        print(f"已標 {l2['labeled']}/{l2['total']} 封")
        print(f"三級：一致率 {_f(a['agree3'], True)}，κ = {_f(a['kappa3'])}")
        print(f"二元：一致率 {_f(a['agree2'], True)}，κ = {_f(a['kappa2'])}")
        print(f"人工判嚴重、AI 漏判：{a['severe']['fn']} 件")


if __name__ == "__main__":
    main()
