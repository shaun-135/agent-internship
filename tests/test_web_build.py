import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("build_data", ROOT / "web" / "build_data.py")
B = importlib.util.module_from_spec(spec)
spec.loader.exec_module(B)

from engine.config import PRESETS  # noqa: E402
from engine.run import process  # noqa: E402
from tests.helpers import cases_from  # noqa: E402

SEVS = ["none"] * 70 + ["none", "severe", "severe"]


def write_cases(d: Path):
    cases = cases_from(SEVS)
    for c in cases:
        c.update({"customer_message": "問題", "agent_draft": "退款 7 個工作天", "staff_final": "退款 14 個工作天"})
    (d / "cases.json").write_text(json.dumps(cases, ensure_ascii=False), encoding="utf-8")
    return cases


def load_js(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    body = text.split("window.DEMO_DATA = ", 1)[1].rstrip().rstrip(";")
    return json.loads(body)


class TestWebBuild(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self._root = B.ROOT
        B.ROOT = self.d  # 讓 relative_to 能算
        self.cases = write_cases(self.d)

    def tearDown(self):
        B.ROOT = self._root
        self.tmp.cleanup()

    def build(self, preset="strict", timeline=None, reports=None):
        tl_path = self.d / "timeline.json"
        if timeline is not None:
            tl_path.write_text(json.dumps(timeline), encoding="utf-8")
        rp = self.d / "reports.json"
        if reports is not None:
            rp.write_text(json.dumps(reports, ensure_ascii=False), encoding="utf-8")
        return B.build(self.d / "cases.json", preset, tl_path, rp, self.d / "results.json")

    def test_retest_config_and_row_fields(self):
        data = self.build()
        self.assertEqual(data["config"]["retest"], {"cooldown": 50, "max_retakes": 2})
        for k in ("cool", "retakes"):
            self.assertIn(k, data["cases"][0])
        self.assertIsNone(data["resetDemo"])  # 暫存資料夾沒有示範檔

    def test_risk_info(self):
        r = self.build()["risk"]
        self.assertEqual(sorted(r["tiers"]), ["L1", "L2", "L3", "L4"])
        self.assertEqual(r["taskRisk"]["inquiry"], "L2")
        self.assertTrue(r["whatIf"])
        self.assertIn("alt", r["whatIf"][0])

    def test_reset_demo_loaded(self):
        from engine import demo_reset
        (self.d / "demo_reset_timeline.json").write_text(
            json.dumps(demo_reset.run(), ensure_ascii=False), encoding="utf-8")
        rd = self.build()["resetDemo"]
        self.assertEqual([e["id"] for e in rd["events"]][-2:], ["D05", "D06"])
        self.assertEqual(len(rd["rows"]), 196)
        self.assertTrue(all(e["hash"] for e in rd["events"]))

    def test_events_and_fields(self):
        data = self.build()
        self.assertIn("重算", data["meta"]["timelineNote"])
        self.assertEqual([e["type"] for e in data["events"]], ["promotion", "promotion", "demotion"])
        row = data["cases"][0]
        for k in ("seq", "id", "task", "from", "to", "lam", "s", "sev", "draftDiff", "finalDiff"):
            self.assertIn(k, row)
        self.assertEqual(data["config"]["gates"]["A0"]["upper"], round(PRESETS["strict"].gate_a0_a1.upper, 4))
        self.assertIsNone(data["sim"])  # 沒有 results.json 也能產生

    def test_uses_timeline_file_when_matching(self):
        tl = process(self.cases, PRESETS["strict"])
        data = self.build(timeline=tl, reports={"E03": "【降級報告】"})
        self.assertIn("讀取", data["meta"]["timelineNote"])
        self.assertEqual(data["reports"], {"E03": "【降級報告】"})
        # 非預設 preset 不帶報告（事件編號可能不同）
        self.assertEqual(self.build(preset="handoff")["reports"], {})

    def test_diff_segments(self):
        a, b = B.diff_segments("退款 7 個工作天", "退款 14 個工作天")
        self.assertIn(["del", "7"], a)
        self.assertIn(["ins", "14"], b)
        self.assertEqual("".join(t for _, t in a), "退款 7 個工作天")

    def test_write_produces_parseable_js(self):
        data = self.build()
        out = self.d / "web"
        B.write(data, out)
        self.assertEqual(load_js(out / "data.js")["meta"]["bank"], "示範銀行")


class TestCommittedDataJs(unittest.TestCase):
    def test_repo_data_js_parses(self):
        p = ROOT / "web" / "data.js"
        if not p.exists():
            self.skipTest("尚未產生 web/data.js")
        data = load_js(p)
        self.assertTrue(data["meta"]["synthetic"])
        self.assertEqual(len(data["cases"]), len({c["seq"] for c in data["cases"]}))


if __name__ == "__main__":
    unittest.main()
