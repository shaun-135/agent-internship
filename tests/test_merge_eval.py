"""engine/merge_eval.py：把 eval_results.json 合併進 cases.json。全部為合成資料。"""
import json
import tempfile
import unittest
from pathlib import Path

from engine import merge_eval as M
from engine.config import PRESETS
from engine.run import process
from tests.helpers import cases_from


def cases():
    cs = cases_from(["none", "minor", "severe", "none"])
    for c in cs:
        c["seeded_severity"] = c["eval"]["severity"]
        c["eval"] = {"severity": c["seeded_severity"], "category": "", "reason": "埋點"}
    return cs


RESULTS = [
    {"id": "T001", "model": "m1", "eval": {"severity": "none", "category": "", "reason": "AI"}},
    {"id": "T002", "model": "m1", "eval": {"severity": "none", "category": "", "reason": "AI 判無錯"}},
    {"id": "T003", "eval": {"severity": "severe", "category": "deadline_error", "reason": "期限錯"}},
    {"id": "X999", "eval": {"severity": "none"}},
]


class TestMerge(unittest.TestCase):
    def test_merge_fields_and_summary(self):
        src = cases()
        out, s = M.merge(src, RESULTS)
        self.assertEqual(src[1]["eval"]["severity"], "minor")  # 不修改輸入
        self.assertEqual(out[1]["eval"], {"severity": "none", "category": "", "reason": "AI 判無錯"})
        self.assertEqual(out[1]["seeded_severity"], "minor")  # 埋點答案保留
        self.assertEqual((out[1]["eval_source"], out[1]["eval_model"]), ("ai", "m1"))
        self.assertNotIn("eval_model", out[2])
        self.assertEqual(out[3]["eval_source"], "seeded")  # 找不到 AI 結果就保留原本的
        self.assertEqual(out[3]["eval"]["reason"], "埋點")
        self.assertEqual(s["changes"], {("minor", "none"): 1})
        self.assertEqual((s["merged"], s["missing"], s["extra"]), (3, ["T004"], ["X999"]))

    def test_only_adds_fields(self):
        out, _ = M.merge(cases(), RESULTS)
        for before, after in zip(cases(), out):
            self.assertTrue(set(before) <= set(after))
            self.assertTrue(set(after) - set(before) <= {"eval_source", "eval_model"})

    def test_idempotent(self):
        once, _ = M.merge(cases(), RESULTS)
        twice, s = M.merge(once, RESULTS)
        self.assertEqual(once, twice)
        self.assertEqual(s["changes"], {})

    def test_engine_reads_merged(self):
        out, _ = M.merge(cases(), RESULTS)
        tl = process(out, PRESETS["strict"])
        self.assertEqual(len(tl), 4)

    def test_cli_preview_does_not_write_then_write(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            cp, rp = d / "cases.json", d / "eval_results.json"
            cp.write_text(json.dumps(cases(), ensure_ascii=False), encoding="utf-8")
            rp.write_text(json.dumps(RESULTS, ensure_ascii=False), encoding="utf-8")
            before = cp.read_text(encoding="utf-8")
            M.main(["--cases", str(cp), "--results", str(rp)])
            self.assertEqual(cp.read_text(encoding="utf-8"), before)
            M.main(["--cases", str(cp), "--results", str(rp), "--write"])
            merged = json.loads(cp.read_text(encoding="utf-8"))
            self.assertEqual(merged[1]["eval_source"], "ai")


if __name__ == "__main__":
    unittest.main()
