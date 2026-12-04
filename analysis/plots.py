"""讀 analysis/results.json，畫兩張 PNG（給 dashboard 與一頁簡報用）。

用法（在 repo 根目錄，先跑過 python3 -m analysis.simulate）：
    python3 -m analysis.plots

輸出：
    analysis/figures/cusum_h_tradeoff.png   h 從 1.5 到 4：誤報 vs 偵測延遲，標出 h=2.5 與舊規則
    analysis/figures/sprt_oc_curve.png      真實錯誤率 → 升等機率（strict vs handoff A0→A1）

需要 matplotlib；沒有安裝時印出提示並結束，不影響模擬本身。
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results.json"
FIG_DIR = HERE / "figures"

# 配色：兩個類別色 + 中性文字色（淺色背景）
BLUE, ORANGE = "#257de0", "#f47230"
TEXT, MUTED, GRID = "#191919", "#666666", "#e5e5e5"
CJK_FONTS = ["PingFang TC", "Heiti TC", "Noto Sans CJK TC", "Microsoft JhengHei",
             "Arial Unicode MS", "sans-serif"]


def setup(plt):
    plt.rcParams.update({
        "font.sans-serif": CJK_FONTS, "font.family": "sans-serif",
        "axes.unicode_minus": False, "axes.edgecolor": MUTED, "axes.labelcolor": TEXT,
        "xtick.color": MUTED, "ytick.color": MUTED, "axes.titlecolor": TEXT,
        "axes.spines.top": False, "axes.spines.right": False,
        "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8,
        "lines.linewidth": 2, "figure.dpi": 100, "savefig.dpi": 200,
    })


def plot_tradeoff(plt, r, path):
    rows = r["h_sweep"]
    h_now = r["cusum"]["params"]["h"]
    old = r["old_rule"]
    x = [row["arl1"]["value"] for row in rows]

    fig, axes = plt.subplots(1, 2, figsize=(11, 4.4))
    panels = [
        (axes[0], [row["arl0"]["value"] for row in rows], old["good"]["arl"]["value"],
         "ARL0：合格 agent 平均幾件誤降級（越大越好）", True),
        (axes[1], [row["false_alarm_within_50"]["value"] * 100 for row in rows],
         old["good"]["alarm_within_50"]["value"] * 100,
         "合格 agent 前 50 件內被誤降級（%，越小越好）", False),
    ]
    for ax, y, old_y, ylabel, log in panels:
        ax.plot(x, y, color=BLUE, marker="o", markersize=6, zorder=2, label="CUSUM（掃描 h）")
        for row, xi, yi in zip(rows, x, y):
            if row["h"] in (1.5, 2.0, 3.0, 3.5, 4.0):
                ax.annotate(f"h={row['h']:g}", (xi, yi), textcoords="offset points",
                            xytext=(6, 6) if not log else ((8, 2) if row["h"] == 1.5 else (6, -14)), fontsize=8, color=MUTED)
        i = next(k for k, row in enumerate(rows) if abs(row["h"] - h_now) < 1e-9)
        ax.scatter([x[i]], [y[i]], s=140, color=BLUE, edgecolor="white", linewidth=2, zorder=3)
        ax.annotate(f"h={h_now:g}（目前）\nARL1={x[i]:.0f} 件", (x[i], y[i]),
                    textcoords="offset points", xytext=(-95, 12) if log else (10, 22),
                    fontsize=9, color=TEXT, fontweight="bold",
                    arrowprops={"arrowstyle": "-", "color": MUTED, "lw": 0.8})
        old_x = old["bad"]["arl"]["value"]
        ax.scatter([old_x], [old_y], s=90, marker="D", color=ORANGE, edgecolor="white",
                   linewidth=2, zorder=3, label="舊規則（50 件 2 次）")
        ax.annotate("舊規則", (old_x, old_y), textcoords="offset points", xytext=(8, -4),
                    fontsize=9, color=TEXT)
        if log:
            ax.set_yscale("log")
        ax.set_xlabel("ARL1：不合格 agent 平均幾件被抓到（越小越好）")
        ax.set_ylabel(ylabel)
        ax.legend(frameon=False, fontsize=8, loc="upper left" if log else "upper right")

    m = r["meta"]
    fig.suptitle(f"CUSUM 門檻 h 的取捨：誤報 vs 偵測延遲（合格 {m['p_good']:.0%}、"
                 f"不合格 {m['p_bad']:.0%}，每點 {m['sweep_runs']:,} 次模擬）",
                 fontsize=12, color=TEXT)
    fig.text(0.01, 0.01, "示範銀行｜合成資料 Monte Carlo", fontsize=7, color=MUTED)
    fig.tight_layout(rect=(0, 0.03, 1, 0.95))
    fig.savefig(path, facecolor="white")
    plt.close(fig)


def plot_oc(plt, r, path):
    m = r["meta"]
    fig, ax = plt.subplots(figsize=(7.5, 4.6))
    colors = [BLUE, ORANGE]
    for (label, d), color in zip(r["oc"].items(), colors):
        xs = [pt["p"] * 100 for pt in d["points"]]
        ys = [pt["promote"] * 100 for pt in d["points"]]
        ax.plot(xs, ys, color=color, marker="o", markersize=5, label=label)
        # 直接標出不合格（10%）那一點
        bad = next(pt for pt in d["points"] if abs(pt["p"] - m["p_bad"]) < 1e-9)
        ax.annotate(f"{bad['promote']:.0%}", (bad["p"] * 100, bad["promote"] * 100),
                    textcoords="offset points", xytext=(8, 4), fontsize=10,
                    color=TEXT, fontweight="bold")
    for p, txt in ((m["p_good"], "合格 2%"), (m["p_bad"], "不合格 10%")):
        ax.axvline(p * 100, color=MUTED, linestyle="--", linewidth=1, zorder=0)
        ax.text(p * 100, 103, txt, ha="center", fontsize=8, color=MUTED)
    ax.set_xlim(0, 31)
    ax.set_ylim(0, 108)
    ax.set_xlabel("agent 的真實嚴重錯誤率（%）")
    ax.set_ylabel("SPRT 判定升等的機率（%）")
    ax.set_title(f"SPRT 升等 OC 曲線（單次判定，每點 {m['oc_runs']:,} 次模擬）",
                 fontsize=12, pad=18)
    ax.legend(frameon=False, fontsize=9, loc="upper right")
    fig.text(0.01, 0.01, "示範銀行｜合成資料 Monte Carlo", fontsize=7, color=MUTED)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(path, facecolor="white")
    plt.close(fig)


def main():
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("找不到 matplotlib，跳過畫圖。安裝：pip install matplotlib", file=sys.stderr)
        return 1
    if not RESULTS.exists():
        print(f"找不到 {RESULTS}，請先執行 python3 -m analysis.simulate", file=sys.stderr)
        return 1
    r = json.loads(RESULTS.read_text(encoding="utf-8"))
    setup(plt)
    FIG_DIR.mkdir(exist_ok=True)
    for fn, name in ((plot_tradeoff, "cusum_h_tradeoff.png"), (plot_oc, "sprt_oc_curve.png")):
        fn(plt, r, FIG_DIR / name)
        print(f"→ {FIG_DIR / name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
