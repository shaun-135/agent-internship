"""web/roi.js 效益試算：用 node 跑 JS，驗算已知值。沒有 node 時跳過。全部為假設值與合成資料。"""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


def run_js(expr: str):
    code = f"const R = require({json.dumps(str(ROOT / 'web' / 'roi.js'))}); console.log(JSON.stringify({expr}));"
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


@unittest.skipUnless(NODE, "需要 node 才能測 web/roi.js")
class TestRoi(unittest.TestCase):
    P = {"monthlyCases": 1200, "writeMin": 8, "reviewMin": 3, "sampleRate": 0.1, "hoursPerFte": 160}

    def compute(self, levels, counts=None, params=None):
        counts = counts or {"inquiry": 130, "dispute": 70}
        return run_js(f"R.compute({json.dumps(levels)}, {json.dumps(counts)}, {json.dumps(params or self.P)})")

    def test_all_a0_saves_nothing(self):
        r = self.compute({"inquiry": "A0", "dispute": "A0"})
        self.assertAlmostEqual(r["savedHours"], 0)
        self.assertAlmostEqual(r["baselineHours"], 1200 * 8 / 60)  # 160 小時

    def test_mixed_levels_known_value(self):
        # 一般詢問 65%（780 件）在 A2：每封 0.3 分鐘；爭議處理 35%（420 件）在 A1：每封 3 分鐘
        r = self.compute({"inquiry": "A2", "dispute": "A1"})
        saved = (780 * (8 - 0.3) + 420 * (8 - 3)) / 60
        self.assertAlmostEqual(r["savedHours"], saved)
        self.assertAlmostEqual(r["fte"], saved / 160)
        self.assertAlmostEqual(r["savedPct"], saved / 160)
        self.assertAlmostEqual(r["allA2SavedHours"], 1200 * 7.7 / 60)

    def test_minutes_per_level(self):
        m = run_js('["A0","A1","A2","X"].map((l) => R.minutesPerCase(l, R.normalize({})))')
        self.assertEqual(m[:2], [8, 3])
        self.assertAlmostEqual(m[2], 0.3)
        self.assertEqual(m[3], 8)  # 不認得的等級當作沒有省時

    def test_normalize_rejects_bad_input(self):
        p = run_js('R.normalize({monthlyCases: -5, writeMin: "abc", sampleRate: 3, hoursPerFte: 0})')
        self.assertEqual(p["monthlyCases"], 1000)
        self.assertEqual(p["writeMin"], 8)
        self.assertEqual(p["sampleRate"], 1)
        self.assertEqual(p["hoursPerFte"], 160)

    def test_empty_counts(self):
        r = self.compute({}, counts={"inquiry": 0})
        self.assertEqual((r["rows"], r["savedHours"], r["savedPct"]), ([], 0, 0))


if __name__ == "__main__":
    unittest.main()
