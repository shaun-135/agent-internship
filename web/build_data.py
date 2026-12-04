"""把 cases / timeline / reports / 模擬結果 / 評估員考核打包成 web/data.js，並複製圖檔。

用法（在 repo 根目錄）：
    python3 web/build_data.py                 # 預設 preset=strict
    python3 web/build_data.py --preset handoff

產出：
    web/data.js        window.DEMO_DATA = {...}；用 script 標籤載入，file:// 也能開
    web/figures/*.png  從 analysis/figures 複製

timeline.json 與 cases.json 對不上（或指定非預設 preset）時，直接呼叫引擎重算。
只用標準函式庫。全部為合成資料，「示範銀行」為虛構銀行。
"""
import argparse
import difflib
import io
import json
import shutil
import sys
from contextlib import redirect_stderr
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.config import (DEFAULT_PRESET, PRESETS, RISK_TIERS, TASK_RISK, WHAT_IF_TIER,  # noqa: E402
                           config_with_tier)
from engine.run import TASK_LABEL, normalize_severity, process  # noqa: E402
from analysis.evaluator_audit import audit as evaluator_audit  # noqa: E402

WEB = ROOT / "web"
DATA = ROOT / "data"
FIGURES = ["sprt_oc_curve.png", "cusum_h_tradeoff.png"]


def read_json(path: Path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def timeline_matches(cases, timeline) -> bool:
    a = sorted((c["seq"], c["id"], c["task_type"]) for c in cases)
    b = sorted((t["seq"], t["case_id"], t["task_type"]) for t in timeline)
    return a == b


def get_timeline(cases, preset, timeline_path):
    if preset == DEFAULT_PRESET:
        tl = read_json(timeline_path)
        if tl is not None and timeline_matches(cases, tl):
            return tl, f"讀取 {timeline_path.relative_to(ROOT)}"
        why = "找不到 timeline.json" if tl is None else "timeline.json 與 cases 對不上"
    else:
        why = f"preset={preset}"
    with redirect_stderr(io.StringIO()):
        tl = process(cases, PRESETS[preset])
    return tl, f"{why}，已用引擎重算"


def diff_segments(a: str, b: str):
    """逐字比對。回傳 (草稿片段, 行員版片段)，每段為 [類型, 文字]，類型 = eq / del / ins。"""
    sm = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    da, db = [], []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            da.append(["eq", a[i1:i2]])
            db.append(["eq", b[j1:j2]])
        else:
            if i2 > i1:
                da.append(["del", a[i1:i2]])
            if j2 > j1:
                db.append(["ins", b[j1:j2]])
    return da, db


def gate_dict(g):
    return {"p1": g.p1, "p0": g.p0, "alpha": g.alpha, "beta": g.beta,
            "upper": round(g.upper, 4), "lower": round(g.lower, 4)}


def risk_info(cases, timeline):
    """風險分級（示範假設）：各級參數、主線對應，以及「某條線改列較高等級」的 what-if。"""
    tiers = {k: {"label": t.label, "gate": gate_dict(t.gate), "maxLevel": t.max_level, "example": t.example}
             for k, t in RISK_TIERS.items()}

    def story(tl):
        evs = [{"seq": r["seq"], "type": r["event"]["type"], "to": r["level_after"]} for r in tl if r["event"]]
        return {"events": evs, "final": tl[-1]["level_after"] if tl else "A0"}

    what_if = []
    for task in TASK_RISK:
        tier = WHAT_IF_TIER[1] if task == WHAT_IF_TIER[0] else "L3"
        sub = [c for c in cases if c["task_type"] == task]
        if not sub:
            continue
        with redirect_stderr(io.StringIO()):
            alt = process(sub, config_with_tier(task, tier))
        base = [t for t in timeline if t["task_type"] == task]
        what_if.append({"task": task, "tier": tier, "now": story(base), "alt": story(alt)})
    return {"tiers": tiers, "taskRisk": TASK_RISK, "whatIf": what_if}


def reset_demo(path: Path):
    """data/demo_reset_timeline.json（engine/demo_reset.py 產生）→ 網頁用格式；沒有檔案回傳 None。"""
    raw = read_json(path)
    if not raw:
        return None
    rows, events = [], []
    for t in raw["timeline"]:
        e = t.get("event")
        rows.append({"seq": t["seq"], "from": t["level_before"], "to": t["level_after"],
                     "lam": t["sprt_lambda"], "status": t["sprt_status"], "event": e["id"] if e else None})
        if e:
            events.append({"id": e["id"], "type": e["type"], "note": e["note"], "seq": t["seq"],
                           "caseId": t["case_id"], "task": t["task_type"],
                           "from": t["level_before"], "to": t["level_after"],
                           "prevHash": e.get("prev_hash"), "hash": e.get("hash")})
    return {"meta": raw.get("meta", {}), "rows": rows, "events": events}


def build(cases_path: Path, preset: str, timeline_path: Path, reports_path: Path,
          results_path: Path, eval_path: Path | None = None, labels_path: Path | None = None,
          reset_path: Path | None = None) -> dict:
    cases = read_json(cases_path, [])
    eval_path = eval_path or cases_path.parent / "eval_results.json"
    labels_path = labels_path or cases_path.parent / "human_labels.json"
    timeline, note = get_timeline(cases, preset, timeline_path)
    by_id = {c["id"]: c for c in cases}
    cfg = PRESETS[preset]

    rows, events = [], []
    for t in sorted(timeline, key=lambda r: r["seq"]):
        c = by_id[t["case_id"]]
        ev = c.get("eval") or {}
        with redirect_stderr(io.StringIO()):
            sev = normalize_severity(c)
        draft, final = c.get("agent_draft", ""), c.get("staff_final", "")
        d_draft, d_final = diff_segments(draft, final)
        e = t.get("event")
        rows.append({
            "seq": t["seq"], "id": t["case_id"], "task": t["task_type"],
            "from": t["level_before"], "to": t["level_after"],
            "lam": t["sprt_lambda"], "s": t["cusum_s"], "status": t["sprt_status"],
            "cool": t.get("cooldown_left", 0), "retakes": t.get("retakes_used", 0),
            "event": e["id"] if e else None,
            "sev": sev, "rawSev": ev.get("severity"), "cat": ev.get("category") or "",
            "reason": ev.get("reason") or "", "seeded": c.get("seeded_severity"),
            "customer": c.get("customer_message", ""),
            "changed": draft != final, "draftDiff": d_draft, "finalDiff": d_final,
        })
        if e:
            events.append({"id": e["id"], "type": e["type"], "note": e["note"], "seq": t["seq"],
                           "caseId": t["case_id"], "task": t["task_type"],
                           "from": t["level_before"], "to": t["level_after"],
                           "prevHash": e.get("prev_hash"), "hash": e.get("hash")})

    reports = read_json(reports_path, {}) if preset == DEFAULT_PRESET else {}
    sim = read_json(results_path)
    if sim:
        sim = {k: sim[k] for k in ("meta", "sprt", "cusum", "old_rule", "h_sweep", "risk_tiers") if k in sim}

    return {
        "meta": {"bank": "示範銀行", "source": str(cases_path.relative_to(ROOT)),
                 "preset": preset, "timelineNote": note, "synthetic": True},
        "tasks": TASK_LABEL,
        "config": {"gates": {"A0": gate_dict(cfg.gate_a0_a1), "A1": gate_dict(cfg.gate_a1_a2)},
                   "cusum": {"p_normal": cfg.cusum.p_normal, "p_bad": cfg.cusum.p_bad,
                             "h": cfg.cusum.h},
                   "retest": {"cooldown": cfg.retest.cooldown, "max_retakes": cfg.retest.max_retakes}},
        "cases": rows, "events": events, "reports": reports or {}, "sim": sim,
        # 評估員考核：抽樣案件只帶來信、草稿、行員版，不帶 AI 判定（盲標）
        "audit": evaluator_audit(cases, read_json(eval_path, []), read_json(labels_path)),
        # 鎖定 → 重置示範線（獨立合成序列，事件編號 D 開頭）
        "risk": risk_info(cases, timeline),
        "resetDemo": reset_demo(reset_path or cases_path.parent / "demo_reset_timeline.json"),
    }


def write(data: dict, out_dir: Path = WEB):
    out_dir.mkdir(parents=True, exist_ok=True)
    js = ("// 由 web/build_data.py 產生，請勿手動編輯。全部為合成資料（示範銀行為虛構銀行）。\n"
          "window.DEMO_DATA = " + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + ";\n")
    (out_dir / "data.js").write_text(js, encoding="utf-8")
    fig_out = out_dir / "figures"
    fig_out.mkdir(exist_ok=True)
    copied = []
    for name in FIGURES:
        src = ROOT / "analysis" / "figures" / name
        if src.exists():
            shutil.copy2(src, fig_out / name)
            copied.append(name)
    return copied


def main(argv=None):
    ap = argparse.ArgumentParser(description="產生 web/data.js")
    ap.add_argument("--cases", default=str(DATA / "cases.json"))
    ap.add_argument("--preset", default=DEFAULT_PRESET, choices=sorted(PRESETS))
    args = ap.parse_args(argv)
    data = build(Path(args.cases).resolve(), args.preset, DATA / "timeline.json",
                 DATA / "reports.json", ROOT / "analysis" / "results.json")
    copied = write(data)
    print(f"{data['meta']['timelineNote']}；{len(data['cases'])} 件、{len(data['events'])} 個事件、"
          f"{len(data['reports'])} 份報告 → web/data.js")
    a = data["audit"]
    l2 = a["layer2"]
    print(f"評估員考核：抽樣 {len(a['sample'])} 封，"
          + (f"人工已標 {l2['labeled']} 封" if l2 else "待標註（data/human_labels.json 不存在）"))
    print(f"圖檔：{', '.join(copied) if copied else '（找不到 analysis/figures，請先跑 analysis.plots）'}")


if __name__ == "__main__":
    main()
