import json
import unittest
from pathlib import Path

import dataclasses

from engine.config import PRESETS, RetestPolicy
from engine.run import process
from tests.helpers import cases_from

CFG = PRESETS["strict"]
FIXTURES = Path(__file__).parent / "fixtures"


def events(tl, etype=None):
    return [r for r in tl if r["event"] and (etype is None or r["event"]["type"] == etype)]


class TestEngine(unittest.TestCase):
    def test_35_clean_promotes_to_a1(self):
        tl = process(cases_from(["none"] * 35), CFG)
        last = tl[-1]
        self.assertEqual((last["level_before"], last["level_after"]), ("A0", "A1"))
        self.assertEqual(last["sprt_status"], "promoted")
        self.assertEqual(last["event"]["id"], "E01")
        self.assertIn("L 等級", last["event"]["note"])
        self.assertEqual(tl[33]["level_after"], "A0")

    def test_minor_counts_as_clean(self):
        tl = process(cases_from(["minor"] * 35), CFG)
        self.assertEqual(tl[-1]["level_after"], "A1")

    def test_two_errors_at_start_rejected(self):
        tl = process(cases_from(["severe", "severe"]), CFG)
        self.assertEqual(tl[1]["sprt_status"], "rejected")
        self.assertEqual(tl[1]["level_after"], "A0")
        self.assertEqual(tl[1]["event"]["type"], "sprt_rejected")

    def test_pending_not_counted(self):
        sev = ["none"] * 20 + ["pending"] * 5 + ["none"] * 15
        tl = process(cases_from(sev), CFG)
        self.assertEqual(tl[24]["level_after"], "A0")
        self.assertEqual(tl[19]["sprt_lambda"], tl[24]["sprt_lambda"])
        self.assertEqual(tl[-1]["level_after"], "A1")

    def test_severity_case_insensitive(self):
        tl = process(cases_from(["Severe", " SEVERE "]), CFG)
        self.assertEqual(tl[1]["sprt_status"], "rejected")

    def test_unknown_severity_treated_as_pending(self):
        cases = cases_from(["unknown", None, "none"])
        del cases[2]["eval"]
        tl = process(cases, CFG)
        for r in tl:
            self.assertEqual(r["sprt_lambda"], 0.0)
            self.assertEqual(r["level_after"], "A0")

    def _at_a2(self, tail):
        tl = process(cases_from(["none"] * 70 + tail), CFG)
        self.assertEqual(tl[69]["level_after"], "A2")
        return tl

    def test_two_severe_within_8_demotes(self):
        tl = self._at_a2(["severe"] + ["none"] * 8 + ["severe"])
        self.assertEqual((tl[-1]["level_before"], tl[-1]["level_after"]), ("A2", "A1"))
        self.assertEqual(tl[-1]["event"]["type"], "demotion")

    def test_single_severe_no_demotion(self):
        tl = self._at_a2(["severe"] + ["none"] * 20)
        self.assertEqual(tl[-1]["level_after"], "A2")
        self.assertEqual(events(tl, "demotion"), [])

    def test_two_severe_gap_9_no_demotion(self):
        tl = self._at_a2(["severe"] + ["none"] * 9 + ["severe"])
        self.assertEqual(tl[-1]["level_after"], "A2")

    def test_task_types_independent(self):
        cases = cases_from(["severe", "severe"], task_type="dispute") + \
                cases_from(["none"] * 35, task_type="inquiry", start_seq=3)
        tl = process(cases, CFG)
        self.assertEqual(tl[1]["level_after"], "A0")
        self.assertEqual(tl[-1]["level_after"], "A1")

    def test_timeline_schema(self):
        tl = process(cases_from(["none", "pending", "severe"]), CFG)
        keys = {"seq", "case_id", "task_type", "level_before", "level_after",
                "sprt_lambda", "cusum_s", "sprt_status", "cooldown_left", "retakes_used", "event"}
        for r in tl:
            self.assertEqual(set(r), keys)

    def test_demo_fixture_full_story(self):
        cases = json.loads((FIXTURES / "cases_demo.json").read_text(encoding="utf-8"))
        tl = process(cases, CFG)
        path = [(r["level_before"], r["level_after"]) for r in tl
                if r["task_type"] == "inquiry" and r["level_before"] != r["level_after"]]
        self.assertEqual(path, [("A0", "A1"), ("A1", "A2"), ("A2", "A1")])
        self.assertEqual(len(events(tl, "sprt_rejected")), 1)

    def test_basic_fixture_format(self):
        cases = json.loads((FIXTURES / "cases_basic.json").read_text(encoding="utf-8"))
        self.assertEqual(len(cases), 20)
        keys = {"id", "seq", "task_type", "customer_message", "agent_draft",
                "staff_final", "eval", "seeded_severity"}
        for c in cases:
            self.assertEqual(set(c), keys)
            self.assertIn(c["eval"]["severity"], {"none", "minor", "severe", "pending"})
        self.assertEqual(events(process(cases, CFG)), [])



REJECT = ["severe", "severe"]  # 開頭連錯 2 次：Λ = −3.22 ≤ −2.944，判不合格


class TestRetest(unittest.TestCase):
    """判不合格後冷卻 50 件、最多重考 2 次、用完鎖定（12/3 定案）。"""

    def test_defaults(self):
        self.assertEqual(CFG.retest, RetestPolicy(cooldown=50, max_retakes=2))

    def test_cooldown_50_not_counted(self):
        tl = process(cases_from(REJECT + ["severe"] * 50 + ["none"] * 35), CFG)
        r = tl[1]
        self.assertEqual((r["sprt_status"], r["cooldown_left"], r["retakes_used"]), ("rejected", 50, 1))
        self.assertIn("冷卻 50 件後重考（第 1/2 次）", r["event"]["note"])
        cool = tl[2:52]
        self.assertTrue(all(x["sprt_status"] == "cooldown" and x["sprt_lambda"] == 0.0 for x in cool))
        self.assertEqual(cool[-1]["cooldown_left"], 0)
        self.assertEqual(len(events(tl)), 2)  # 冷卻期的嚴重錯誤不產生事件；之後 35 件無錯升等
        self.assertEqual(tl[52]["sprt_status"], "observing")
        self.assertEqual((tl[-1]["sprt_status"], tl[-1]["level_after"]), ("promoted", "A1"))

    def test_pending_does_not_consume_cooldown(self):
        tl = process(cases_from(REJECT + ["pending"] * 10 + ["none"] * 50), CFG)
        self.assertEqual(tl[11]["cooldown_left"], 50)
        self.assertEqual(tl[-1]["cooldown_left"], 0)
        self.assertEqual(tl[-1]["sprt_status"], "cooldown")

    def _three_rejections(self):
        gap = ["none"] * 50
        return REJECT + gap + REJECT + gap + REJECT

    def test_third_rejection_locks(self):
        tl = process(cases_from(self._three_rejections() + ["none"] * 100), CFG)
        evs = events(tl)
        self.assertEqual([e["event"]["type"] for e in evs], ["sprt_rejected", "sprt_rejected", "sprt_locked"])
        self.assertEqual([e["event"]["id"] for e in evs], ["E01", "E02", "E03"])  # 鎖定事件沿用同一個流水號
        lock = evs[-1]
        self.assertEqual((lock["sprt_status"], lock["retakes_used"], lock["level_after"]), ("locked", 3, "A0"))
        self.assertIn("需主管覆核", lock["event"]["note"])
        after = tl[tl.index(lock) + 1:]
        self.assertTrue(all(x["sprt_status"] == "locked" and x["level_after"] == "A0" for x in after))

    def test_retakes_counted_per_level(self):
        # A0 判不合格一次、冷卻後升 A1；A1 的重考次數從 0 開始
        tl = process(cases_from(REJECT + ["none"] * 50 + ["none"] * 35 + REJECT), CFG)
        self.assertEqual(tl[86]["level_after"], "A1")
        self.assertEqual(tl[-1]["retakes_used"], 1)
        self.assertEqual(tl[-1]["event"]["type"], "sprt_rejected")

    def test_unlimited_policy_is_old_rule(self):
        old = dataclasses.replace(CFG, retest=RetestPolicy(cooldown=0, max_retakes=None))
        tl = process(cases_from(REJECT * 6 + ["none"] * 35), old)
        self.assertEqual(len(events(tl, "sprt_locked")), 0)
        self.assertEqual(len(events(tl, "sprt_rejected")), 6)
        self.assertEqual(tl[-1]["level_after"], "A1")

    def test_demo_fixture_events_unchanged(self):
        cases = json.loads((FIXTURES / "cases_demo.json").read_text(encoding="utf-8"))
        tl = process(cases, CFG)
        self.assertEqual(events(tl, "sprt_locked"), [])



class TestReset(unittest.TestCase):
    """重大變更（換模型、改 prompt）經主管覆核後重置回 A0（12/3）。"""

    def test_reset_clears_everything_and_unlocks(self):
        gap = ["none"] * 50
        sevs = REJECT + gap + REJECT + gap + REJECT + ["none"] * 10 + ["none"] * 35
        cases = cases_from(sevs)
        reset_seq = len(sevs) - 35 + 1
        tl = process(cases, CFG, resets=[{"seq": reset_seq, "task_type": "inquiry", "reason": "模型更新 v1 → v2"}])
        row = tl[reset_seq - 1]
        self.assertEqual(row["event"]["type"], "reset")
        self.assertEqual((row["level_before"], row["level_after"]), ("A0", "A0"))
        self.assertEqual((row["sprt_status"], row["cooldown_left"], row["retakes_used"]), ("observing", 0, 0))
        self.assertIn("模型更新 v1 → v2", row["event"]["note"])
        self.assertIn("已鎖定", row["event"]["note"])
        self.assertEqual(tl[reset_seq - 2]["sprt_status"], "locked")
        self.assertEqual((tl[-1]["sprt_status"], tl[-1]["level_after"]), ("promoted", "A1"))  # 重置後 35 件無錯升等

    def test_reset_from_a2_goes_to_a0(self):
        tl = process(cases_from(["none"] * 75), CFG, resets=[{"seq": 72, "task_type": "inquiry"}])
        self.assertEqual((tl[71]["level_before"], tl[71]["level_after"]), ("A2", "A0"))
        self.assertEqual(tl[71]["cusum_s"], 0.0)

    def test_reset_only_affects_its_task(self):
        cases = cases_from(["none"] * 35, task_type="dispute") + \
                cases_from(["none"] * 36, task_type="inquiry", start_seq=36)
        tl = process(cases, CFG, resets=[{"seq": 71, "task_type": "inquiry"}])
        self.assertEqual(tl[34]["level_after"], "A1")  # dispute 不受影響
        self.assertEqual(tl[70]["level_after"], "A0")

    def test_invalid_reset_seq_raises(self):
        with self.assertRaises(ValueError):
            process(cases_from(["none"] * 5), CFG, resets=[{"seq": 3, "task_type": "dispute"}])

    def test_id_prefix(self):
        tl = process(cases_from(["none"] * 35), CFG, id_prefix="D")
        self.assertEqual(tl[-1]["event"]["id"], "D01")

    def test_demo_reset_script(self):
        from engine import audit_chain, demo_reset
        data = demo_reset.run()
        evs = [r["event"] for r in data["timeline"] if r["event"]]
        self.assertEqual([e["id"] for e in evs], ["D01", "D02", "D03", "D04", "D05", "D06"])
        self.assertEqual([e["type"] for e in evs],
                         ["promotion", "sprt_rejected", "sprt_rejected", "sprt_locked", "reset", "promotion"])
        self.assertTrue(audit_chain.verify(data["timeline"])["ok"])
        self.assertTrue(data["meta"]["synthetic"])

    def test_main_story_unchanged(self):
        cases = json.loads((Path(__file__).resolve().parents[1] / "data" / "cases.json").read_text(encoding="utf-8"))
        evs = [r["event"] for r in process(cases, CFG) if r["event"]]
        self.assertEqual([(e["id"], e["type"]) for e in evs],
                         [("E01", "promotion"), ("E02", "promotion"), ("E03", "promotion"),
                          ("E04", "sprt_rejected"), ("E05", "demotion")])


if __name__ == "__main__":
    unittest.main()
