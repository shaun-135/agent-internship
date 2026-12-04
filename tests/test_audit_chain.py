"""稽核紀錄 hash chain（engine/audit_chain.py 與 web/sha256.js）。全部為合成資料。"""
import copy
import hashlib
import json
import shutil
import subprocess
import unittest
from pathlib import Path

from engine import audit_chain as AC
from engine.config import PRESETS
from engine.run import process
from tests.helpers import cases_from

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
# 升 A1（第 35 件）→ 升 A2（第 70 件）→ 兩次嚴重錯誤降級：3 個事件
SEVS = ["none"] * 70 + ["severe", "none", "severe"]


def timeline():
    return process(cases_from(SEVS), PRESETS["strict"])


def events(tl):
    return [r for r in tl if r["event"]]


class TestChain(unittest.TestCase):
    def test_engine_adds_hashes_and_links(self):
        evs = events(timeline())
        self.assertEqual(len(evs), 3)
        self.assertEqual(evs[0]["event"]["prev_hash"], AC.GENESIS)
        for a, b in zip(evs, evs[1:]):
            self.assertEqual(b["event"]["prev_hash"], a["event"]["hash"])
        self.assertTrue(all(len(r["event"]["hash"]) == 64 for r in evs))
        self.assertTrue(AC.verify(timeline())["ok"])

    def test_hash_definition(self):
        r = events(timeline())[0]
        rec = AC.record(r, AC.GENESIS)
        text = json.dumps(rec, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        self.assertEqual(r["event"]["hash"], hashlib.sha256(text.encode("utf-8")).hexdigest())

    def test_deterministic(self):
        self.assertEqual(timeline(), timeline())

    def test_tamper_any_field_detected(self):
        for field, value in (("note", "改過的說明"), ("type", "demotion"), ("level_after", "A0")):
            tl = timeline()
            row = events(tl)[1]
            if field in ("note", "type"):
                row["event"][field] = value
            else:
                row[field] = value
            r = AC.verify(tl)
            self.assertFalse(r["ok"], field)
            self.assertEqual(r["broken_at"], row["event"]["id"])

    def test_deleting_an_event_breaks_chain(self):
        tl = timeline()
        mid = events(tl)[1]
        mid["event"] = None
        r = AC.verify(tl)
        self.assertFalse(r["ok"])
        self.assertIn("prev_hash", r["reason"])

    def test_recomputing_one_hash_still_breaks_next(self):
        # 竄改者重算被改那筆的 hash，下一筆的 prev_hash 仍對不上
        tl = timeline()
        evs = events(tl)
        evs[1]["event"]["note"] = "改過"
        evs[1]["event"]["hash"] = AC.hash_record(AC.record(evs[1], evs[1]["event"]["prev_hash"]))
        r = AC.verify(tl)
        self.assertEqual((r["ok"], r["broken_at"]), (False, evs[2]["event"]["id"]))

    def test_real_timeline_file_verifies(self):
        tl = json.loads((ROOT / "data" / "timeline.json").read_text(encoding="utf-8"))
        self.assertTrue(AC.verify(tl)["ok"])


@unittest.skipUnless(NODE, "需要 node 才能測 web/sha256.js")
class TestJsMatchesPython(unittest.TestCase):
    def run_js(self, body):
        code = f"const A = require({json.dumps(str(ROOT / 'web' / 'sha256.js'))}); {body}"
        return subprocess.run([NODE, "-e", code], capture_output=True, text=True, check=True).stdout.strip()

    def test_sha256_known_vectors(self):
        out = self.run_js('console.log(JSON.stringify([A.sha256(""), A.sha256("abc"), A.sha256("示範銀行".repeat(40))]))')
        got = json.loads(out)
        want = [hashlib.sha256(s.encode()).hexdigest() for s in ("", "abc", "示範銀行" * 40)]
        self.assertEqual(got, want)

    def web_events(self, tl):
        return [{"id": r["event"]["id"], "seq": r["seq"], "caseId": r["case_id"], "task": r["task_type"],
                 "type": r["event"]["type"], "from": r["level_before"], "to": r["level_after"],
                 "note": r["event"]["note"], "prevHash": r["event"]["prev_hash"], "hash": r["event"]["hash"]}
                for r in events(tl)]

    def test_browser_verify_matches_engine(self):
        evs = self.web_events(timeline())
        ok = json.loads(self.run_js(f"console.log(JSON.stringify(A.verify({json.dumps(evs, ensure_ascii=False)})))"))
        self.assertTrue(ok["ok"])
        self.assertEqual([r["computed"] for r in ok["rows"]], [e["hash"] for e in evs])
        bad = copy.deepcopy(evs)
        bad[1]["note"] += "【此筆紀錄已被竄改】"
        r = json.loads(self.run_js(f"console.log(JSON.stringify(A.verify({json.dumps(bad, ensure_ascii=False)})))"))
        self.assertFalse(r["ok"])
        self.assertEqual(r["brokenAt"], bad[1]["id"])
        self.assertEqual([x["ok"] for x in r["rows"]], [True, False, False])


if __name__ == "__main__":
    unittest.main()
