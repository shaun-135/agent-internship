"""評估員考核（analysis/evaluator_audit.py）的測試。全部為合成資料。"""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from analysis import evaluator_audit as EA

ROOT = Path(__file__).resolve().parents[1]


def make_cases(seeded):
    return [{"id": f"C{i + 1:04d}", "seq": i + 1, "task_type": "inquiry", "seeded_severity": s,
             "customer_message": f"來信{i}", "agent_draft": f"草稿{i}", "staff_final": f"定稿{i}",
             "eval": {"severity": s, "category": "x", "reason": "不應出現在抽樣"}}
            for i, s in enumerate(seeded)]


def make_eval(cases, ai):
    return [{"id": c["id"], "eval": {"severity": s}} for c, s in zip(cases, ai)]


SEEDED = ["severe"] * 4 + ["minor"] * 22 + ["none"] * 174
AI = ["severe"] * 4 + ["none"] * 21 + ["minor"] + ["none"] * 174


class TestKappa(unittest.TestCase):
    def test_textbook_value(self):
        # p_o = 0.7、p_e = 0.5 → κ = 0.4
        m = {"a": {"a": 20, "b": 5}, "b": {"a": 10, "b": 15}}
        self.assertAlmostEqual(EA.agreement(m), 0.7)
        self.assertAlmostEqual(EA.cohen_kappa(m), 0.4)

    def test_perfect_and_undefined(self):
        self.assertAlmostEqual(EA.cohen_kappa({"a": {"a": 3, "b": 0}, "b": {"a": 0, "b": 7}}), 1.0)
        self.assertIsNone(EA.cohen_kappa({"a": {"a": 10, "b": 0}, "b": {"a": 0, "b": 0}}))
        self.assertIsNone(EA.cohen_kappa({"a": {"a": 0, "b": 0}, "b": {"a": 0, "b": 0}}))

    def test_chance_level_is_zero(self):
        m = {"a": {"a": 25, "b": 25}, "b": {"a": 25, "b": 25}}
        self.assertAlmostEqual(EA.cohen_kappa(m), 0.0)


class TestLayer1(unittest.TestCase):
    def setUp(self):
        self.cases = make_cases(SEEDED)
        self.r = EA.audit(self.cases, make_eval(self.cases, AI))

    def test_matrix_and_minor_to_none(self):
        l1 = self.r["layer1"]
        self.assertEqual(l1["n"], 200)
        self.assertEqual(l1["matrix3"]["minor"]["none"], 21)
        self.assertEqual(l1["minor_to_none"], 21)
        self.assertEqual(len(l1["minor_to_none_ids"]), 21)
        self.assertAlmostEqual(l1["agree3"], 179 / 200)

    def test_three_class_kappa_low_binary_perfect(self):
        l1 = self.r["layer1"]
        # p_e = (174·195 + 22·1 + 4·4) / 200²
        pe = (174 * 195 + 22 * 1 + 4 * 4) / 200 ** 2
        self.assertAlmostEqual(l1["kappa3"], (179 / 200 - pe) / (1 - pe))
        self.assertLess(l1["kappa3"], 0.4)
        self.assertAlmostEqual(l1["kappa2"], 1.0)
        self.assertEqual(l1["severe"], {"tp": 4, "fn": 0, "fp": 0, "recall": 1.0, "precision": 1.0})

    def test_missed_severe_lowers_recall(self):
        ai = list(AI)
        ai[0] = "minor"   # 漏判一件嚴重
        ai[100] = "severe"  # 誤判一件無錯
        l1 = EA.audit(self.cases, make_eval(self.cases, ai))["layer1"]
        self.assertAlmostEqual(l1["severe"]["recall"], 3 / 4)
        self.assertAlmostEqual(l1["severe"]["precision"], 3 / 4)

    def test_pending_is_skipped(self):
        ai = list(AI)
        ai[50] = "pending"
        l1 = EA.audit(self.cases, make_eval(self.cases, ai))["layer1"]
        self.assertEqual((l1["n"], l1["skipped"]), (199, 1))

    def test_no_eval_results(self):
        self.assertIsNone(EA.audit(self.cases, [])["layer1"])


class TestSample(unittest.TestCase):
    def setUp(self):
        self.cases = make_cases(SEEDED)

    def test_deterministic_and_stratified(self):
        a = EA.pick_sample(self.cases)
        self.assertEqual(a, EA.pick_sample(self.cases))
        self.assertEqual(len(a), 20)
        sev = {c["id"]: c["seeded_severity"] for c in self.cases}
        got = [sev[i] for i in a]
        self.assertEqual((got.count("severe"), got.count("minor"), got.count("none")), (4, 8, 8))
        self.assertNotEqual(EA.pick_sample(self.cases, seed=1), a)

    def test_includes_all_severe_and_is_shuffled(self):
        a = EA.pick_sample(self.cases)
        self.assertTrue({"C0001", "C0002", "C0003", "C0004"} <= set(a))
        self.assertNotEqual(a[:4], ["C0001", "C0002", "C0003", "C0004"])

    def test_sample_hides_ai_verdict(self):
        r = EA.audit(self.cases, make_eval(self.cases, AI))
        for x in r["sample"]:
            self.assertEqual(set(x), {"id", "customer", "draft", "final"})
        self.assertNotIn("不應出現在抽樣", json.dumps(r["sample"], ensure_ascii=False))


class TestLayer2(unittest.TestCase):
    def setUp(self):
        self.cases = make_cases(SEEDED)
        self.ev = make_eval(self.cases, AI)
        self.sample = EA.pick_sample(self.cases)
        self.ai = {c["id"]: s for c, s in zip(self.cases, AI)}

    def test_pending_when_no_labels(self):
        self.assertIsNone(EA.audit(self.cases, self.ev, None)["layer2"])
        self.assertIsNone(EA.audit(self.cases, self.ev, {"labels": []})["layer2"])

    def test_human_matches_ai(self):
        raw = {"labels": [{"id": i, "severity": self.ai[i]} for i in self.sample]}
        l2 = EA.audit(self.cases, self.ev, raw)["layer2"]
        self.assertEqual((l2["labeled"], l2["total"]), (20, 20))
        self.assertAlmostEqual(l2["vs_ai"]["agree3"], 1.0)
        self.assertEqual(l2["disagree"], [])

    def test_disagreement_and_partial(self):
        labels = {i: self.ai[i] for i in self.sample[:10]}
        sev_id = next(i for i in self.sample[:10] if self.ai[i] != "severe")
        labels[sev_id] = "severe"  # 人工認為嚴重、AI 沒判嚴重
        l2 = EA.audit(self.cases, self.ev, labels)["layer2"]  # 也接受 {id: severity}
        self.assertEqual(l2["labeled"], 10)
        self.assertEqual(l2["disagree"], [{"id": sev_id, "human": "severe", "ai": self.ai[sev_id]}])
        self.assertEqual(l2["vs_ai"]["severe"]["fn"], 1)

    def test_labels_outside_sample_or_invalid_ignored(self):
        outside = next(c["id"] for c in self.cases if c["id"] not in self.sample)
        raw = [{"id": outside, "severity": "none"}, {"id": self.sample[0], "severity": "很嚴重"}]
        self.assertIsNone(EA.audit(self.cases, self.ev, raw)["layer2"])

    def test_parse_labels_normalizes(self):
        self.assertEqual(EA.parse_labels([{"id": "C1", "severity": " Severe "}]), {"C1": "severe"})


class TestWebBuildAudit(unittest.TestCase):
    def test_build_includes_audit(self):
        spec = importlib.util.spec_from_file_location("build_data_audit", ROOT / "web" / "build_data.py")
        B = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(B)
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            cases = make_cases(SEEDED)
            (d / "cases.json").write_text(json.dumps(cases, ensure_ascii=False), encoding="utf-8")
            (d / "eval_results.json").write_text(json.dumps(make_eval(cases, AI)), encoding="utf-8")
            old, B.ROOT = B.ROOT, d
            try:
                data = B.build(d / "cases.json", "strict", d / "timeline.json", d / "reports.json", d / "results.json")
                self.assertEqual(data["audit"]["layer1"]["minor_to_none"], 21)
                self.assertIsNone(data["audit"]["layer2"])
                labels = {"labels": [{"id": x["id"], "severity": "none"} for x in data["audit"]["sample"]]}
                (d / "human_labels.json").write_text(json.dumps(labels), encoding="utf-8")
                data = B.build(d / "cases.json", "strict", d / "timeline.json", d / "reports.json", d / "results.json")
                self.assertEqual(data["audit"]["layer2"]["labeled"], 20)
            finally:
                B.ROOT = old


if __name__ == "__main__":
    unittest.main()
