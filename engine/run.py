"""讀 cases.json，逐筆跑 SPRT（升等）與 CUSUM（降級），寫出 timeline.json。

用法：python3 -m engine.run --cases data/cases.json --out data/timeline.json [--preset strict|handoff]

規則：
- 只有 severity=severe 算錯誤；minor / none 都算正常觀測；pending 不計入統計。
- inquiry 與 dispute 各自一條獨立的等級線。
- A0、A1 跑 SPRT；過上門檻升一級、Λ 歸零；過下門檻判不合格、留在原等級、Λ 歸零。
- 判不合格後冷卻 50 件（不計入 SPRT）再重考；每個等級最多重考 2 次，第 3 次判不合格就鎖定在該等級，
  SPRT 停止累積，需主管覆核（參數見 config.RetestPolicy）。
- A2 跑 CUSUM（A2 的案件都視為抽查到）；S > h 立即降回 A1，Λ 與 S 歸零。
- 升等需主管核准才生效：引擎先標記，核准流程由 Dashboard 處理。降級立即生效。
- 重大變更（換模型、改 prompt）經主管覆核後重置：該任務線退回 A0，Λ、S、冷卻、重考次數、鎖定全部清除，
  事件類型 reset（由 resets 參數指定，主線劇本不使用，見 engine/demo_reset.py）。
"""
import argparse
import json
import sys
from pathlib import Path

from . import audit_chain, cusum, sprt
from .config import DEFAULT_PRESET, LEVELS, PRESETS, EngineConfig

TASK_LABEL = {"inquiry": "一般詢問", "dispute": "爭議處理"}
VALID_SEVERITY = {"none", "minor", "severe", "pending"}


def normalize_severity(case: dict) -> str:
    """轉小寫、去空白；不認得的值（含缺欄位、null、拼錯）當 pending 並印警告，避免被算成無錯誤。"""
    raw = (case.get("eval") or {}).get("severity")
    sev = raw.strip().lower() if isinstance(raw, str) else ""
    if sev not in VALID_SEVERITY:
        print(f"警告：案件 {case.get('id')} 的 severity={raw!r} 無法辨識，當作 pending 不計入統計",
              file=sys.stderr)
        return "pending"
    return sev


class _Track:
    def __init__(self):
        self.level = "A0"
        self.lam = 0.0
        self.s = 0.0
        self.cooldown = 0                  # 剩幾件冷卻（不計入 SPRT）
        self.rejects = {"A0": 0, "A1": 0}  # 各等級已判不合格幾次
        self.locked = False                # 重考用完，鎖定在目前等級


def process(cases: list[dict], config: EngineConfig, resets: list[dict] | None = None,
            id_prefix: str = "E") -> list[dict]:
    """resets：[{"seq": 162, "task_type": "dispute", "reason": "模型更新 v1 → v2"}]，
    在處理該 seq 的案件之前先重置該任務線（seq 必須是同一任務線的案件）。id_prefix：事件編號前綴。"""
    tracks: dict[str, _Track] = {}
    timeline = []
    event_no = 0
    by_seq = {c["seq"]: c for c in cases}
    pending_resets = {}
    for r in resets or []:
        c = by_seq.get(r["seq"])
        if c is None or c["task_type"] != r["task_type"]:
            raise ValueError(f"reset 指定的 seq {r['seq']} 不是 {r['task_type']} 的案件")
        pending_resets[r["seq"]] = r

    for case in sorted(cases, key=lambda c: c["seq"]):
        task = case["task_type"]
        tr = tracks.setdefault(task, _Track())
        severity = normalize_severity(case)
        level_before = tr.level
        label = TASK_LABEL.get(task, task)
        reset_event = None
        if case["seq"] in pending_resets:
            # 先重置再處理這件；重置後一件案件的 SPRT 增量（最多 ±1.609）不可能過門檻，所以同一列不會有第二個事件
            r = pending_resets[case["seq"]]
            was = f"（原為 {tr.level}{'，已鎖定' if tr.locked else ''}）"
            tracks[task] = tr = _Track()
            event_no += 1
            reset_event = {"id": f"{id_prefix}{event_no:02d}", "type": "reset",
                           "note": (f"{label}：{r.get('reason', '重大變更')}。主管覆核後重置{was}：退回 A0，"
                                    "Λ、S、冷卻與重考次數歸零，重新累積。")}
        lam_out, s_out, status, event = tr.lam, tr.s, "observing", reset_event

        policy = config.retest
        if severity != "pending":
            is_error = severity == "severe"
            if tr.level in ("A0", "A1") and tr.locked:
                status = "locked"
            elif tr.level in ("A0", "A1") and LEVELS.index(tr.level) >= LEVELS.index(config.cap_for(task)):
                status = "capped"  # 已達風險等級允許的最高自主等級，不再累積升等證據
            elif tr.level in ("A0", "A1") and tr.cooldown > 0:
                tr.cooldown -= 1
                status = "cooldown"
            elif tr.level in ("A0", "A1"):
                gate = config.gate_for(tr.level)
                lam_out, status = sprt.step(tr.lam, is_error, gate)
                if status == "promoted":
                    new_level = LEVELS[LEVELS.index(tr.level) + 1]
                    event_no += 1
                    event = {
                        "id": f"{id_prefix}{event_no:02d}",
                        "type": "promotion",
                        "note": (f"{label}：SPRT Λ={lam_out:.3f} ≥ {gate.upper:.3f}，"
                                 f"{tr.level}→{new_level}。需主管核准後生效，並需重新評估 L 等級。"),
                    }
                    tr.level, tr.lam, tr.cooldown = new_level, 0.0, 0
                elif status == "rejected":
                    tr.rejects[tr.level] += 1
                    n_rej = tr.rejects[tr.level]
                    event_no += 1
                    head = f"{label}：SPRT Λ={lam_out:.3f} ≤ {gate.lower:.3f}，第 {n_rej} 次判定不合格，"
                    if policy.max_retakes is not None and n_rej > policy.max_retakes:
                        tr.locked = True
                        status = "locked"
                        event = {"id": f"{id_prefix}{event_no:02d}", "type": "sprt_locked",
                                 "note": head + (f"重考 {policy.max_retakes} 次已用完，鎖定在 {tr.level}。"
                                                 "需主管覆核；重大變更（模型、prompt）後才可重置。")}
                    else:
                        tr.cooldown = policy.cooldown
                        left = "" if policy.max_retakes is None else f"（第 {n_rej}/{policy.max_retakes} 次）"
                        event = {"id": f"{id_prefix}{event_no:02d}", "type": "sprt_rejected",
                                 "note": head + f"留在 {tr.level}，冷卻 {policy.cooldown} 件後重考{left}。"}
                    tr.lam = 0.0
                else:
                    tr.lam = lam_out
            else:  # A2
                s_out, alarm = cusum.step(tr.s, is_error, config.cusum)
                if alarm:
                    event_no += 1
                    event = {
                        "id": f"{id_prefix}{event_no:02d}",
                        "type": "demotion",
                        "note": (f"{label}：CUSUM S={s_out:.3f} > h={config.cusum.h}，"
                                 f"A2→A1，立即生效。"),
                    }
                    tr.level, tr.lam, tr.s, tr.cooldown = "A1", 0.0, 0.0, 0
                else:
                    tr.s = s_out

        timeline.append({
            "seq": case["seq"],
            "case_id": case["id"],
            "task_type": task,
            "level_before": level_before,
            "level_after": tr.level,
            "sprt_lambda": round(lam_out, 4),
            "cusum_s": round(s_out, 4),
            "sprt_status": status,
            "cooldown_left": tr.cooldown,
            "retakes_used": tr.rejects.get(tr.level, 0),
            "event": event,
        })
    return audit_chain.chain(timeline)  # 每個事件加上 prev_hash / hash


def summarize(timeline: list[dict]) -> str:
    lines = []
    for task in dict.fromkeys(r["task_type"] for r in timeline):
        rows = [r for r in timeline if r["task_type"] == task]
        path = rows[0]["level_before"]
        for r in rows:
            if r["level_after"] != r["level_before"]:
                path += f" →(seq {r['seq']}) {r['level_after']}"
        lines.append(f"{task:8s} {path}   （最終 {rows[-1]['level_after']}）")
    lines.append("")
    lines.append("事件：")
    for r in timeline:
        if r["event"]:
            e = r["event"]
            lines.append(f"  {e['id']} seq {r['seq']:>3} {e['type']:<14} {e['note']}")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="示範銀行 AI Agent 升降級統計引擎")
    ap.add_argument("--cases", default="data/cases.json")
    ap.add_argument("--out", default="data/timeline.json")
    ap.add_argument("--preset", default=DEFAULT_PRESET, choices=sorted(PRESETS))
    args = ap.parse_args(argv)

    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    timeline = process(cases, PRESETS[args.preset])
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(timeline, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"preset={args.preset}  cases={len(cases)}  → {out}")
    print(summarize(timeline))


if __name__ == "__main__":
    main()
