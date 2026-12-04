"""Dashboard 的資料層：讀檔、對齊 cases 與 timeline、算成績單。

不依賴 streamlit，可以直接單元測試。所有資料都是合成資料（示範銀行）。
"""
import difflib
import html
import io
import json
from contextlib import redirect_stderr
from pathlib import Path

import pandas as pd

from engine.config import DEFAULT_PRESET, PRESETS
from engine.run import TASK_LABEL, normalize_severity, process

REPO = Path(__file__).resolve().parents[1]
DATA_DIR = REPO / "data"
CASES_PATH = DATA_DIR / "cases.json"
TIMELINE_PATH = DATA_DIR / "timeline.json"
REPORTS_PATH = DATA_DIR / "reports.json"
RESULTS_PATH = REPO / "analysis" / "results.json"
FIG_DIR = REPO / "analysis" / "figures"

LEVEL_NUM = {"A0": 0, "A1": 1, "A2": 2}
LEVEL_DESC = {"A0": "見習（只產草稿，行員改寫）", "A1": "逐筆覆核（行員核准後送出）",
              "A2": "抽查（自動送出，事後抽查）"}
EVENT_LABEL = {"promotion": "升等", "demotion": "降級", "sprt_rejected": "判定不合格", "sprt_locked": "重考用完・鎖定",
               "reset": "重大變更・重置"}
REPORT_PLACEHOLDER = "稽核報告尚未產生。以下先顯示引擎的判定說明。"


# ---------- 讀檔 ----------

def list_sources() -> dict[str, Path]:
    """可選的案件資料來源：正式資料 + 測試用 fixtures。"""
    cands = {
        "data/cases.json（正式）": CASES_PATH,
        "tests/fixtures/cases_demo.json": REPO / "tests/fixtures/cases_demo.json",
        "tests/fixtures/cases_basic.json": REPO / "tests/fixtures/cases_basic.json",
    }
    return {k: v for k, v in cands.items() if v.exists()}


def read_json(path: Path, default=None):
    path = Path(path)
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def timeline_matches(cases: list[dict], timeline: list[dict]) -> bool:
    """timeline 是否就是這份 cases 跑出來的（逐件比對 seq、id、task_type）。"""
    a = sorted((c["seq"], c["id"], c["task_type"]) for c in cases)
    b = sorted((t["seq"], t["case_id"], t["task_type"]) for t in timeline)
    return a == b


def build_timeline(cases: list[dict], preset: str, timeline_path: Path | None = None):
    """回傳 (timeline, 說明文字)。

    只有在用預設 preset、timeline 檔存在且與 cases 對得上時才讀檔；
    否則直接呼叫引擎現場重算（結果與 python3 -m engine.run 完全相同）。
    """
    if preset == DEFAULT_PRESET and timeline_path is not None:
        tl = read_json(timeline_path)
        if tl is not None and timeline_matches(cases, tl):
            return tl, f"讀取 {Path(timeline_path).relative_to(REPO)}"
        reason = "找不到 timeline.json" if tl is None else "timeline.json 與 cases 對不上"
    elif preset != DEFAULT_PRESET:
        reason = f"preset={preset}"
    else:
        reason = "此資料來源沒有 timeline 檔"
    with redirect_stderr(io.StringIO()):  # severity 警告在資料表另外標示
        tl = process(cases, PRESETS[preset])
    return tl, f"{reason}，已用引擎現場重算"


def merge(cases: list[dict], timeline: list[dict]) -> pd.DataFrame:
    """每件案件一列：案件內容 + 引擎狀態。"""
    by_id = {c["id"]: c for c in cases}
    rows = []
    for t in timeline:
        c = by_id.get(t["case_id"], {})
        ev = c.get("eval") or {}
        ev_t = t.get("event") or {}
        with redirect_stderr(io.StringIO()):
            sev = normalize_severity(c) if c else "pending"
        rows.append({
            "seq": t["seq"], "case_id": t["case_id"], "task_type": t["task_type"],
            "task_label": TASK_LABEL.get(t["task_type"], t["task_type"]),
            "level_before": t["level_before"], "level_after": t["level_after"],
            "sprt_lambda": t["sprt_lambda"], "cusum_s": t["cusum_s"],
            "sprt_status": t["sprt_status"],
            "event_id": ev_t.get("id"), "event_type": ev_t.get("type"),
            "event_note": ev_t.get("note"),
            "severity": sev, "raw_severity": ev.get("severity"),
            "category": ev.get("category") or "", "reason": ev.get("reason") or "",
            "seeded_severity": c.get("seeded_severity"),
            "customer_message": c.get("customer_message", ""),
            "agent_draft": c.get("agent_draft", ""), "staff_final": c.get("staff_final", ""),
        })
    return pd.DataFrame(rows).sort_values("seq").reset_index(drop=True)


# ---------- 成績單與事件 ----------

def scorecard(df: pd.DataFrame, upto_seq: int | None = None) -> dict[str, dict]:
    """各任務類型的成績單（只算到 upto_seq 為止）。"""
    if upto_seq is not None:
        df = df[df["seq"] <= upto_seq]
    out = {}
    for task, g in df.groupby("task_type", sort=False):
        scored = g[g["severity"] != "pending"]
        n = len(scored)
        counts = scored["severity"].value_counts()
        seeded = scored[scored["seeded_severity"].notna()]
        agree = (seeded["severity"] == seeded["seeded_severity"]).mean() if len(seeded) else None
        last = g.iloc[-1]
        out[task] = {
            "task_label": last["task_label"],
            "level": last["level_after"],
            "cases": len(g),
            "scored": n,
            "pending": int((g["severity"] == "pending").sum()),
            "severe": int(counts.get("severe", 0)),
            "minor": int(counts.get("minor", 0)),
            "none": int(counts.get("none", 0)),
            "severe_rate": counts.get("severe", 0) / n if n else 0.0,
            "minor_rate": counts.get("minor", 0) / n if n else 0.0,
            "lam": float(last["sprt_lambda"]) if last["level_after"] != "A2" else None,
            "s": float(last["cusum_s"]) if last["level_after"] == "A2" else None,
            "agreement": agree,
            "events": g[g["event_id"].notna()]["event_id"].tolist(),
        }
    return out


def events(df: pd.DataFrame, upto_seq: int | None = None) -> list[dict]:
    if upto_seq is not None:
        df = df[df["seq"] <= upto_seq]
    ev = df[df["event_id"].notna()]
    return ev[["event_id", "event_type", "event_note", "seq", "case_id", "task_type",
               "task_label", "level_before", "level_after"]].to_dict("records")


def latest_promotions(evts: list[dict]) -> set[str]:
    """每條任務線「最近一次等級變化是升等」的事件 id，也就是目前可能在等主管核准的升等。
    之後已經又升等或降級的舊升等不再算待核准。"""
    last = {}
    for e in evts:
        if e["event_type"] in ("promotion", "demotion"):
            last[e["task_type"]] = e
    return {e["event_id"] for e in last.values() if e["event_type"] == "promotion"}


def report_for(event_id: str, note: str, reports: dict | None) -> tuple[str, bool]:
    """回傳 (報告文字, 是否為佔位)。找不到就用引擎 note 當備案。"""
    if reports and reports.get(event_id):
        return reports[event_id], False
    return f"{REPORT_PLACEHOLDER}\n\n{note}", True


# ---------- 並排比對 ----------

def diff_html(draft: str, final: str) -> tuple[str, str]:
    """逐字比對，回傳 (草稿 HTML, 行員版 HTML)：刪掉的字標紅、新增的字標綠。"""
    sm = difflib.SequenceMatcher(a=draft, b=final, autojunk=False)
    a_out, b_out = [], []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        a_seg, b_seg = html.escape(draft[i1:i2]), html.escape(final[j1:j2])
        if op == "equal":
            a_out.append(a_seg)
            b_out.append(b_seg)
        else:
            if a_seg:
                a_out.append(f'<span class="diff-del">{a_seg}</span>')
            if b_seg:
                b_out.append(f'<span class="diff-ins">{b_seg}</span>')
    return "".join(a_out).replace("\n", "<br>"), "".join(b_out).replace("\n", "<br>")


# ---------- 模擬摘要 ----------

def sim_tables(results: dict) -> dict[str, pd.DataFrame]:
    """把 analysis/results.json 整理成方法頁要顯示的表格。"""
    pct = lambda d: f"{d['value']:.1%}"
    hz = results["meta"]["horizon"]
    sprt_rows = []
    for key, v in results["sprt"].items():
        g = v["gate"]
        sprt_rows.append({
            "關卡": key, "設計 (p1 / p0)": f"{g['p1']:.0%} / {g['p0']:.0%}",
            "合格者升等": pct(v["good"]["promote"]),
            "合格者平均件數": f"{v['good']['asn']['value']:.0f}",
            "不合格者誤升等": pct(v["bad"]["promote"]),
            f"不合格者 {hz} 件內升等（冷卻＋重考上限）": pct(v["bad"][f"promote_within_{hz}"]),
            "（舊：不限重考）": pct(v["bad"][f"promote_within_{hz}_unlimited"])
            if f"promote_within_{hz}_unlimited" in v["bad"] else "—",
            "不合格者被鎖定": pct(v["bad"][f"locked_within_{hz}"]) if f"locked_within_{hz}" in v["bad"] else "—",
        })
    c, o = results["cusum"], results["old_rule"]
    demo_rows = [
        {"指標": "合格者平均幾件誤降級（ARL0）",
         "CUSUM": f"{c['good']['arl']['value']:.0f}", "舊規則": f"{o['good']['arl']['value']:.0f}"},
        {"指標": "合格者前 50 件內誤降級",
         "CUSUM": pct(c["good"]["alarm_within_50"]), "舊規則": pct(o["good"]["alarm_within_50"])},
        {"指標": "不合格者平均幾件被抓到（ARL1）",
         "CUSUM": f"{c['bad']['arl']['value']:.1f}", "舊規則": f"{o['bad']['arl']['value']:.1f}"},
        {"指標": "不合格者前 50 件內被抓到",
         "CUSUM": pct(c["bad"]["alarm_within_50"]), "舊規則": pct(o["bad"]["alarm_within_50"])},
    ]
    sweep_rows = [{"h": r["h"], "ARL0（合格）": round(r["arl0"]["value"]),
                   "50 件內誤報": pct(r["false_alarm_within_50"]),
                   "ARL1（不合格）": round(r["arl1"]["value"], 1)} for r in results["h_sweep"]]
    return {"sprt": pd.DataFrame(sprt_rows), "demotion": pd.DataFrame(demo_rows),
            "sweep": pd.DataFrame(sweep_rows)}
