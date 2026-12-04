"""Monte Carlo 驗證：SPRT 升等與 CUSUM 降級的誤判率（示範銀行，合成資料）。

直接呼叫 engine.sprt.step / engine.cusum.step，驗證的就是引擎實際在跑的規則。
只用標準函式庫；固定亂數種子，同樣的參數每次結果相同。

用法（在 repo 根目錄）：
    python3 -m analysis.simulate                 # 正式版，約 40 秒
    python3 -m analysis.simulate --quick         # 快速版，幾秒鐘，數字較粗
    python3 -m analysis.plots                    # 讀 results.json 畫圖

輸出：analysis/results.json，並在終端機印摘要表。
"""
import argparse
import dataclasses
import json
import math
import random
import time
from collections import deque
from math import comb
from pathlib import Path

from engine import cusum, sprt
from engine.config import PRESETS, RISK_TIERS, CUSUMParams, RetestPolicy, SPRTParams

SEED = 20261204
P_GOOD = 0.02          # 合格 agent 的真實錯誤率
P_BAD = 0.10           # 不合格 agent 的真實錯誤率
OLD_WINDOW, OLD_K = 50, 2   # 舊規則：最近 50 件出現 2 次嚴重錯誤就降級
HORIZON = 200          # 「含重考」的升等機率看前 200 件
H_GRID = [1.5, 1.75, 2.0, 2.25, 2.5, 2.75, 3.0, 3.25, 3.5, 3.75, 4.0]
P_GRID = [0.005, 0.01, 0.02, 0.03, 0.04, 0.05, 0.07, 0.10, 0.13, 0.16, 0.20, 0.25, 0.30]
RL_CAP = 200_000       # run length 上限（實際上碰不到）

DEFAULT_PATH = Path(__file__).resolve().parent / "results.json"


def make_rng(label: str) -> random.Random:
    """每個實驗用自己的亂數流：新增實驗不會改到其他實驗的數字。"""
    return random.Random(f"{SEED}-{label}")


# ---------- 單次模擬 ----------

def sprt_once(rng, p, gate: SPRTParams, cap=RL_CAP):
    """跑到 SPRT 第一次做出判定。回傳 (status, 用了幾件)。"""
    lam = 0.0
    for n in range(1, cap + 1):
        lam, status = sprt.step(lam, rng.random() < p, gate)
        if status != "observing":
            return status, n
    return "observing", cap


def sprt_promoted_within(rng, p, gate: SPRTParams, horizon=HORIZON) -> bool:
    """舊規則（不限重考、無冷卻）：判不合格就 Λ 歸零重新觀察。回傳前 horizon 件內是否升等。只供對照。"""
    return sprt_outcome_within(rng, p, gate, RetestPolicy(cooldown=0, max_retakes=None), horizon) == "promoted"


def sprt_outcome_within(rng, p, gate: SPRTParams, policy: RetestPolicy, horizon=HORIZON) -> str:
    """照引擎規則（engine.run）：判不合格後冷卻 policy.cooldown 件再重考，最多重考 policy.max_retakes 次，
    用完就鎖定。回傳前 horizon 件內的結果：promoted / locked / none。"""
    lam, cooldown, rejects = 0.0, 0, 0
    for _ in range(horizon):
        is_error = rng.random() < p
        if cooldown > 0:
            cooldown -= 1
            continue
        lam, status = sprt.step(lam, is_error, gate)
        if status == "promoted":
            return "promoted"
        if status == "rejected":
            rejects += 1
            if policy.max_retakes is not None and rejects > policy.max_retakes:
                return "locked"
            lam, cooldown = 0.0, policy.cooldown
    return "none"


def cusum_run_length(rng, p, params: CUSUMParams, cap=RL_CAP) -> int:
    """在 A2 從 S=0 開始，第幾件觸發降級。"""
    s = 0.0
    for n in range(1, cap + 1):
        s, alarm = cusum.step(s, rng.random() < p, params)
        if alarm:
            return n
    return cap


def old_rule_run_length(rng, p, window=OLD_WINDOW, k=OLD_K, cap=RL_CAP) -> int:
    """舊規則（滑動視窗）：最近 window 件內嚴重錯誤達 k 次，第幾件觸發。"""
    recent = deque()
    count = 0
    for n in range(1, cap + 1):
        err = rng.random() < p
        recent.append(err)
        count += err
        if len(recent) > window:
            count -= recent.popleft()
        if count >= k:
            return n
    return cap


def old_rule_window_prob(p, n=OLD_WINDOW, k=OLD_K) -> float:
    """解析解：n 件內至少 k 次錯誤的機率（二項分配）。"""
    return 1 - sum(comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(k))


# ---------- 統計摘要 ----------

def prop(hits, n):
    """比例與 95% 信賴區間半寬。"""
    q = hits / n
    return {"value": q, "ci95": 1.96 * math.sqrt(q * (1 - q) / n)}


def mean_ci(xs):
    n = len(xs)
    m = sum(xs) / n
    var = sum((x - m) ** 2 for x in xs) / (n - 1)
    return {"value": m, "ci95": 1.96 * math.sqrt(var / n)}


def sprt_stats(label, p, gate, runs, policy: RetestPolicy = RetestPolicy()):
    rng = make_rng(f"sprt-{label}-{p}")
    res = [sprt_once(rng, p, gate) for _ in range(runs)]
    rng_h = make_rng(f"sprt-horizon-{label}-{p}")
    within_old = sum(sprt_promoted_within(rng_h, p, gate) for _ in range(runs))
    rng_r = make_rng(f"sprt-retest-{label}-{p}")
    outcomes = [sprt_outcome_within(rng_r, p, gate, policy) for _ in range(runs)]
    return {
        "true_p": p,
        "promote": prop(sum(s == "promoted" for s, _ in res), runs),
        "reject": prop(sum(s == "rejected" for s, _ in res), runs),
        "asn": mean_ci([n for _, n in res]),
        # 定案規則：冷卻 + 重考上限
        f"promote_within_{HORIZON}": prop(outcomes.count("promoted"), runs),
        f"locked_within_{HORIZON}": prop(outcomes.count("locked"), runs),
        # 舊規則：不限重考（12/3 之前的數字，留作對照）
        f"promote_within_{HORIZON}_unlimited": prop(within_old, runs),
    }


def run_length_stats(rls):
    return {
        "arl": mean_ci(rls),
        f"alarm_within_{OLD_WINDOW}": prop(sum(r <= OLD_WINDOW for r in rls), len(rls)),
        "median": sorted(rls)[len(rls) // 2],
    }


def gate_desc(g: SPRTParams):
    return {"p1": g.p1, "p0": g.p0, "alpha": g.alpha, "beta": g.beta,
            "upper": g.upper, "lower": g.lower}


# ---------- 主流程 ----------

def simulate(runs=20_000, sweep_runs=10_000, oc_runs=4_000, log=print):
    t0 = time.time()
    out = {"meta": {"seed": SEED, "runs": runs, "sweep_runs": sweep_runs, "oc_runs": oc_runs,
                    "p_good": P_GOOD, "p_bad": P_BAD, "horizon": HORIZON,
                    "retest": dataclasses.asdict(PRESETS["strict"].retest),
                    "old_rule": {"window": OLD_WINDOW, "k": OLD_K}}}

    # 1. SPRT：每個 preset 的兩道關卡
    out["sprt"] = {}
    for name, cfg in PRESETS.items():
        for gate_name, gate in (("A0->A1", cfg.gate_a0_a1), ("A1->A2", cfg.gate_a1_a2)):
            key = f"{name} {gate_name}"
            log(f"  SPRT {key} ...")
            out["sprt"][key] = {
                "gate": gate_desc(gate),
                "good": sprt_stats(key, P_GOOD, gate, runs, cfg.retest),
                "bad": sprt_stats(key, P_BAD, gate, runs, cfg.retest),
            }

    # 2. CUSUM（兩組 preset 的 CUSUM 相同，只跑一次）
    cp = PRESETS["strict"].cusum
    log("  CUSUM ARL0 / ARL1 ...")
    out["cusum"] = {
        "params": dataclasses.asdict(cp),
        "good": run_length_stats(_rls(cusum_run_length, "cusum-good", P_GOOD, cp, runs)),
        "bad": run_length_stats(_rls(cusum_run_length, "cusum-bad", P_BAD, cp, runs)),
    }

    # 3. 舊規則對照
    log("  舊規則對照 ...")
    out["old_rule"] = {
        "analytic_alarm_within_50": {str(p): old_rule_window_prob(p) for p in (0.01, P_GOOD)},
        "good": run_length_stats(_rls(old_rule_run_length, "old-good", P_GOOD, None, runs)),
        "bad": run_length_stats(_rls(old_rule_run_length, "old-bad", P_BAD, None, runs)),
        "p01": run_length_stats(_rls(old_rule_run_length, "old-p01", 0.01, None, runs)),
    }

    # 4. h 掃描（誤報 vs 偵測延遲）
    out["h_sweep"] = []
    for h in H_GRID:
        log(f"  h={h} ...")
        ph = dataclasses.replace(cp, h=h)
        good = run_length_stats(_rls(cusum_run_length, f"sweep-good-{h}", P_GOOD, ph, sweep_runs))
        bad = run_length_stats(_rls(cusum_run_length, f"sweep-bad-{h}", P_BAD, ph, sweep_runs))
        out["h_sweep"].append({"h": h, "arl0": good["arl"], "arl1": bad["arl"],
                               "false_alarm_within_50": good[f"alarm_within_{OLD_WINDOW}"]})

    # 5. OC curve：真實錯誤率 → 單次判定升等機率
    oc_gates = {"strict (2%/10%)": PRESETS["strict"].gate_a0_a1,
                "handoff A0->A1 (5%/25%)": PRESETS["handoff"].gate_a0_a1}
    out["oc"] = {}
    for label, gate in oc_gates.items():
        log(f"  OC {label} ...")
        pts = []
        for p in P_GRID:
            rng = make_rng(f"oc-{label}-{p}")
            res = [sprt_once(rng, p, gate) for _ in range(oc_runs)]
            pts.append({"p": p,
                        "promote": sum(s == "promoted" for s, _ in res) / oc_runs,
                        "asn": sum(n for _, n in res) / oc_runs})
        out["oc"][label] = {"gate": gate_desc(gate), "points": pts}

    # 6. 風險分級（示範假設）：各級 SPRT 參數的單次判定誤差與件數
    out["risk_tiers"] = {}
    for name, tier in RISK_TIERS.items():
        log(f"  風險分級 {name} ...")
        g = tier.gate
        row = {"gate": gate_desc(g), "max_level": tier.max_level,
               "clean_to_promote": math.ceil(g.upper / g.llr(False))}
        for who, p in (("good", P_GOOD), ("bad", P_BAD)):
            rng = make_rng(f"tier-{name}-{p}")
            res = [sprt_once(rng, p, g) for _ in range(runs)]
            row[who] = {"promote": prop(sum(st == "promoted" for st, _ in res), runs),
                        "asn": mean_ci([n for _, n in res])}
        out["risk_tiers"][name] = row

    out["meta"]["seconds"] = round(time.time() - t0, 1)
    return out


def _rls(fn, label, p, params, n):
    rng = make_rng(label)
    if params is None:
        return [fn(rng, p) for _ in range(n)]
    return [fn(rng, p, params) for _ in range(n)]


# ---------- 輸出 ----------

def pct(d):
    return f"{d['value'] * 100:5.1f}% ±{d['ci95'] * 100:.1f}"


def num(d):
    return f"{d['value']:7.1f} ±{d['ci95']:.1f}"


def summary(r) -> str:
    m = r["meta"]
    L = [f"示範銀行 AI Agent 升降級規則 Monte Carlo 驗證  seed={m['seed']}  runs={m['runs']}",
         f"合格 agent 真實錯誤率 {P_GOOD:.0%}，不合格 {P_BAD:.0%}；± 為 95% 信賴區間半寬", ""]

    rt = m["retest"]
    L.append(f"【1】SPRT 升等（單次判定；{HORIZON} 件內欄位含重考：冷卻 {rt['cooldown']} 件、最多重考 {rt['max_retakes']} 次）")
    L.append(f"{'關卡':<22}{'合格→升等':>16}{'合格 ASN':>14}{'不合格→誤升等':>18}"
             f"{'不合格 ASN':>14}{f'不合格 {HORIZON} 件內升等':>22}{'（舊：不限重考）':>18}{'不合格被鎖定':>16}")
    for key, v in r["sprt"].items():
        b = v["bad"]
        L.append(f"{key:<22}{pct(v['good']['promote']):>16}{num(v['good']['asn']):>14}"
                 f"{pct(b['promote']):>18}{num(b['asn']):>14}"
                 f"{pct(b[f'promote_within_{HORIZON}']):>22}{pct(b[f'promote_within_{HORIZON}_unlimited']):>18}"
                 f"{pct(b[f'locked_within_{HORIZON}']):>16}")
    L.append("")

    c, o = r["cusum"], r["old_rule"]
    L.append(f"【2】A2 降級：CUSUM（h={c['params']['h']}）vs 舊規則（最近 {OLD_WINDOW} 件 {OLD_K} 次）")
    L.append(f"{'指標':<34}{'CUSUM':>18}{'舊規則':>18}")
    L.append(f"{'ARL0：合格 agent 平均幾件誤降級':<34}{num(c['good']['arl']):>18}{num(o['good']['arl']):>18}")
    L.append(f"{'合格 agent 前 50 件內誤降級':<34}{pct(c['good']['alarm_within_50']):>18}"
             f"{pct(o['good']['alarm_within_50']):>18}")
    L.append(f"{'ARL1：不合格 agent 平均幾件被抓到':<34}{num(c['bad']['arl']):>18}{num(o['bad']['arl']):>18}")
    L.append(f"{'不合格 agent 前 50 件內被抓到':<34}{pct(c['bad']['alarm_within_50']):>18}"
             f"{pct(o['bad']['alarm_within_50']):>18}")
    a = o["analytic_alarm_within_50"]
    L.append(f"註：舊規則前 50 件誤報的解析值：真實錯誤率 1% 時 {a['0.01']:.1%}（即常被引用的數字），"
             f"2% 時 {a[str(P_GOOD)]:.1%}。")
    L.append(f"    真實錯誤率 1% 時舊規則 ARL0 = {o['p01']['arl']['value']:.0f} 件。")
    L.append("")

    L.append("【3】h 掃描（CUSUM 誤報 vs 偵測延遲）")
    L.append(f"{'h':>6}{'ARL0（合格）':>16}{'50 件內誤報':>16}{'ARL1（不合格）':>18}")
    for row in r["h_sweep"]:
        mark = "  ← 目前" if abs(row["h"] - c["params"]["h"]) < 1e-9 else ""
        L.append(f"{row['h']:>6}{row['arl0']['value']:>16.0f}"
                 f"{row['false_alarm_within_50']['value'] * 100:>15.1f}%"
                 f"{row['arl1']['value']:>18.1f}{mark}")
    L.append("")
    L.append(f"耗時 {m.get('seconds', '?')} 秒")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--runs", type=int, default=20_000, help="主要實驗的模擬次數")
    ap.add_argument("--sweep-runs", type=int, default=10_000, help="h 掃描每個點的模擬次數")
    ap.add_argument("--oc-runs", type=int, default=4_000, help="OC curve 每個點的模擬次數")
    ap.add_argument("--quick", action="store_true", help="各 1,000 次，用來快速檢查")
    ap.add_argument("--out", default=str(DEFAULT_PATH))
    args = ap.parse_args(argv)
    if args.quick:
        args.runs = args.sweep_runs = args.oc_runs = 1_000

    r = simulate(args.runs, args.sweep_runs, args.oc_runs)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(r, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print()
    print(summary(r))
    print(f"\n→ {out}")


if __name__ == "__main__":
    main()
