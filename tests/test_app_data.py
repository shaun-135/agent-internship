import json
import tempfile
import unittest
from pathlib import Path

from app import data as D
from engine.config import PRESETS
from engine.run import process
from tests.helpers import cases_from

# 35 件無錯 → 第 35 件升 A1；再 35 件無錯 → 第 70 件升 A2；之後兩次嚴重錯誤 → 降級
SEVS = ["none"] * 70 + ["none", "severe", "severe"] + ["minor", "pending"]


def make():
    cases = cases_from(SEVS)
    for c in cases:
        c["seeded_severity"] = c["eval"]["severity"]
    return cases, process(cases, PRESETS["strict"])


class TestAppData(unittest.TestCase):
    def test_scorecard_counts(self):
        cases, tl = make()
        card = D.scorecard(D.merge(cases, tl))["inquiry"]
        self.assertEqual(card["cases"], 75)
        self.assertEqual(card["pending"], 1)
        self.assertEqual(card["scored"], 74)
        self.assertEqual((card["severe"], card["minor"]), (2, 1))
        self.assertAlmostEqual(card["severe_rate"], 2 / 74)
        self.assertEqual(card["level"], "A1")
        self.assertEqual(card["agreement"], 1.0)

    def test_scorecard_upto(self):
        cases, tl = make()
        card = D.scorecard(D.merge(cases, tl), upto_seq=35)["inquiry"]
        self.assertEqual((card["cases"], card["level"]), (35, "A1"))

    def test_latest_promotions(self):
        cases, tl = make()
        df = D.merge(cases, tl)
        types = [e["event_type"] for e in D.events(df)]
        self.assertEqual(types, ["promotion", "promotion", "demotion"])
        self.assertEqual(D.latest_promotions(D.events(df)), set())           # 已被降級取代
        self.assertEqual(D.latest_promotions(D.events(df, upto_seq=70)), {"E02"})

    def test_build_timeline_uses_file_only_when_matching(self):
        cases, tl = make()
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "timeline.json"
            p.write_text(json.dumps(tl), encoding="utf-8")
            D.REPO, old_repo = Path(d), D.REPO  # 讓說明文字的相對路徑可算
            try:
                got, note = D.build_timeline(cases, "strict", p)
                self.assertEqual(got, tl)
                self.assertIn("讀取", note)
                got, note = D.build_timeline(cases[:-1], "strict", p)  # 對不上 → 重算
                self.assertIn("重算", note)
                self.assertEqual(len(got), len(cases) - 1)
                _, note = D.build_timeline(cases, "handoff", p)
                self.assertIn("重算", note)
            finally:
                D.REPO = old_repo

    def test_report_fallback(self):
        text, ph = D.report_for("E01", "引擎說明", {})
        self.assertTrue(ph)
        self.assertIn("引擎說明", text)
        text, ph = D.report_for("E01", "引擎說明", {"E01": "【升等報告】"})
        self.assertEqual((text, ph), ("【升等報告】", False))

    def test_diff_html(self):
        a, b = D.diff_html("退款 7 個工作天<b>", "退款 14 個工作天<b>")
        self.assertIn('class="diff-del">7<', a)
        self.assertIn('class="diff-ins">14<', b)
        self.assertIn("&lt;b&gt;", a)  # 內容有跳脫，不會被當成 HTML


if __name__ == "__main__":
    unittest.main()
