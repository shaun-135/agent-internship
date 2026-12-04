"""示範線：鎖定 → 主管覆核 → 模型更新 → 重置回 A0 → 重新升等（合成資料）。

主線（data/cases.json → data/timeline.json，事件 E01–E05）完全不受影響；這條示範線用獨立的合成序列，
事件編號用 D01、D02…，不會和主線或 data/reports.json 的 key 衝突。

劇本（爭議處理，共 196 件，只有 severity，沒有信件內容）：
    第 1–35 件無錯                       → D01 升 A1
    A1 開頭連錯 2 次                      → D02 第 1 次判不合格，冷卻 50 件
    冷卻後重考又連錯 2 次                 → D03 第 2 次判不合格，冷卻 50 件
    再重考又連錯 2 次                     → D04 重考用完，鎖定在 A1
    鎖定期間 20 件（不計入）
    第 162 件前：主管覆核 + 模型更新 v1 → v2 → D05 重置回 A0
    之後 35 件無錯                        → D06 重新升 A1

用法（在 repo 根目錄）：
    python3 -m engine.demo_reset          # 寫出 data/demo_reset_timeline.json
"""
import argparse
import json
from pathlib import Path

from . import audit_chain
from .config import DEFAULT_PRESET, PRESETS
from .run import process, summarize

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "demo_reset_timeline.json"
TASK = "dispute"
REASON = "模型更新 v1 → v2（修正爭議款處理期限的 prompt 與知識庫）"


def build_cases() -> list[dict]:
    rej, cool = ["severe", "severe"], ["none"] * 50
    sevs = ["none"] * 35 + rej + cool + rej + cool + rej + ["none"] * 20 + ["none"] * 35
    return [{"id": f"R{i:03d}", "seq": i, "task_type": TASK, "eval": {"severity": s}, "synthetic": True}
            for i, s in enumerate(sevs, start=1)]


def build_resets(cases) -> list[dict]:
    seq = 35 + 2 + 50 + 2 + 50 + 2 + 20 + 1  # 鎖定期間 20 件之後的第一件
    assert cases[seq - 1]["seq"] == seq
    return [{"seq": seq, "task_type": TASK, "reason": REASON}]


def run(preset: str = DEFAULT_PRESET) -> dict:
    cases = build_cases()
    resets = build_resets(cases)
    timeline = process(cases, PRESETS[preset], resets=resets, id_prefix="D")
    return {
        "meta": {"bank": "示範銀行", "synthetic": True, "preset": preset, "task_type": TASK,
                 "cases": len(cases), "resets": resets,
                 "note": "示範線：獨立合成序列，不影響主線 timeline.json；事件編號前綴 D。"},
        "timeline": timeline,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="產生鎖定 → 重置示範線")
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--preset", default=DEFAULT_PRESET, choices=sorted(PRESETS))
    args = ap.parse_args(argv)
    data = run(args.preset)
    out = Path(args.out)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    v = audit_chain.verify(data["timeline"])
    print(f"示範線 {data['meta']['cases']} 件 → {out}（hash chain {'完整' if v['ok'] else '失敗'}）")
    print(summarize(data["timeline"]))


if __name__ == "__main__":
    main()
