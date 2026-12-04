"""風險分級（示範假設）：參數單調、主線不變、等級上限有效。全部為合成資料。"""
import dataclasses
import json
import unittest
from pathlib import Path

from engine.config import PRESETS, RISK_TIERS, TASK_RISK, config_with_tier
from engine.run import process
from tests.helpers import cases_from

ROOT = Path(__file__).resolve().parents[1]
CFG = PRESETS["strict"]
ORDER = ["L1", "L2", "L3", "L4"]
LV = ["A0", "A1", "A2"]


class TestRiskTiers(unittest.TestCase):
    def test_higher_risk_is_stricter(self):
        for a, b in zip(ORDER, ORDER[1:]):
            ga, gb = RISK_TIERS[a].gate, RISK_TIERS[b].gate
            self.assertGreater(ga.alpha, gb.alpha)
            self.assertGreater(ga.p0, gb.p0)
            self.assertGreater(gb.upper, ga.upper)
            self.assertGreaterEqual(LV.index(RISK_TIERS[a].max_level), LV.index(RISK_TIERS[b].max_level))
        self.assertEqual(RISK_TIERS["L4"].max_level, "A0")

    def test_main_lines_map_to_l2_which_is_strict(self):
        self.assertEqual(set(TASK_RISK.values()), {"L2"})
        self.assertEqual(RISK_TIERS["L2"].gate, CFG.gate_a0_a1)
        self.assertEqual(RISK_TIERS["L2"].gate, CFG.gate_a1_a2)

    def test_cap_stops_promotion(self):
        cfg = dataclasses.replace(CFG, max_level=(("inquiry", "A1"),))
        tl = process(cases_from(["none"] * 80), cfg)
        self.assertEqual(tl[-1]["level_after"], "A1")
        self.assertEqual(tl[-1]["sprt_status"], "capped")
        self.assertEqual(len([r for r in tl if r["event"]]), 1)

    def test_cap_a0_never_promotes(self):
        cfg = config_with_tier("inquiry", "L4")
        tl = process(cases_from(["none"] * 300), cfg)
        self.assertEqual(tl[-1]["level_after"], "A0")
        self.assertTrue(all(r["event"] is None for r in tl))

    def test_l3_needs_58_clean(self):
        tl = process(cases_from(["none"] * 58), config_with_tier("inquiry", "L3"))
        self.assertEqual((tl[56]["level_after"], tl[57]["level_after"]), ("A0", "A1"))

    def test_main_story_unchanged_with_default_caps(self):
        cases = json.loads((ROOT / "data" / "cases.json").read_text(encoding="utf-8"))
        evs = [(r["seq"], r["event"]["id"]) for r in process(cases, CFG) if r["event"]]
        self.assertEqual(evs, [(53, "E01"), (100, "E02"), (107, "E03"), (112, "E04"), (162, "E05")])

    def test_what_if_dispute_l3_stays_a0(self):
        cases = [c for c in json.loads((ROOT / "data" / "cases.json").read_text(encoding="utf-8"))
                 if c["task_type"] == "dispute"]
        tl = process(cases, config_with_tier("dispute", "L3"))
        self.assertEqual(tl[-1]["level_after"], "A0")


if __name__ == "__main__":
    unittest.main()
