"""reports.generate_reports 的離線測試（不呼叫 Bedrock、不需要憑證）。

用法（在 repo 根目錄）：python -m unittest reports.test_generate_reports

原則：不寫死真實資料的事件 id、序號、件數或統計量。行為測試在暫存資料夾自己組合成資料，
timeline 用 engine.run.process 產生；期望值都在測試當下從資料重新計算。全部為合成資料。
"""
import contextlib
import dataclasses
import io
import json
import math
import tempfile
import unittest
from pathlib import Path

from botocore.exceptions import ClientError, NoCredentialsError

import engine.config as ec
from engine.config import DEFAULT_PRESET, PRESETS, RetestPolicy
from engine.run import process
from reports import generate_reports as g

ROOT = Path(__file__).resolve().parents[1]
STRICT = PRESETS[DEFAULT_PRESET]


# ---------------------------------------------------------------- 合成資料

def make_case(seq, task, sev, source="ai", seeded=None):
    if sev == "severe":
        draft, final, cat, reason = ("商店退款約於 7 個工作天內入帳。", "商店退款約於 14 個工作天內入帳。",
                                     "deadline_error", "草稿寫 7 個工作天，正確為 14 個工作天")
    elif sev == "minor":
        draft, final, cat, reason = ("退款約於 14 個工作天內入帳。", "您好，退款約於 14 個工作天內入帳。",
                                     "tone", "補上問候語")
    else:
        draft = final = "退款約於 14 個工作天內入帳。"
        cat, reason = "", "未修改"
    return {"id": f"T{seq:04d}", "seq": seq, "task_type": task, "customer_message": "合成客訴",
            "agent_draft": draft, "staff_final": final,
            "eval": {"severity": sev, "category": cat, "reason": reason},
            "seeded_severity": seeded or (sev if sev != "pending" else "none"),
            "eval_source": source, "synthetic": True}


def build_cases(script, source="ai"):
    """script：[(task, severity)]，依序編號。"""
    return [make_case(i + 1, t, s, source=source) for i, (t, s) in enumerate(script)]


def script_main():
    """inquiry 升 A1、升 A2、降級；dispute 升 A1 後判不合格並進入冷卻。夾雜 minor 與 pending。"""
    inq = (["none"] * 20 + ["minor"] + ["pending"] + ["none"] * 20 + ["minor"] + ["none"] * 30
           + ["none"] * 3 + ["severe"] + ["none"] * 2 + ["severe"] + ["none"] * 2)
    dis = ["none"] * 17 + ["pending"] + ["none"] * 18 + ["severe", "none", "severe"] + ["none"] * 8
    out, di = [], 0
    for k, s in enumerate(inq):
        out.append(("inquiry", s))
        if k % 2 == 1 and di < len(dis):
            out.append(("dispute", dis[di]))
            di += 1
    out += [("dispute", s) for s in dis[di:]]
    return out


def script_lock():
    """A0 開頭連錯判不合格 → 冷卻 → 重考又連錯 → 重考上限 1 次用完 → 鎖定。"""
    return [("dispute", s) for s in ["severe", "severe", "none", "none", "none", "severe", "severe", "none"]]


LOCK_CFG = dataclasses.replace(STRICT, retest=RetestPolicy(cooldown=3, max_retakes=1))


class Fixture:
    def __init__(self, tmp: Path, script, cfg=STRICT, source="ai", mutate=None):
        self.cases = build_cases(script, source=source)
        self.timeline = process(self.cases, cfg)
        if mutate:
            mutate(self.timeline)
        self.data = tmp / "data"
        self.data.mkdir(parents=True, exist_ok=True)
        self.meta = tmp / "reports_meta.json"
        self.write()

    def write(self):
        (self.data / "cases.json").write_text(json.dumps(self.cases, ensure_ascii=False), encoding="utf-8")
        (self.data / "timeline.json").write_text(json.dumps(self.timeline, ensure_ascii=False),
                                                 encoding="utf-8")

    def events(self):
        return [r for r in self.timeline if r["event"]]

    def supported(self):
        return [r for r in self.events() if r["event"]["type"] in g.SUPPORTED_EVENT_TYPES]

    def reports(self):
        p = self.data / "reports.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None

    def meta_data(self):
        return json.loads(self.meta.read_text(encoding="utf-8")) if self.meta.exists() else None


def inputs_for(fx, preset=DEFAULT_PRESET, cfg=None):
    inp = g.load_inputs(fx.data, preset)
    if cfg is not None:  # 測試用自訂參數（例如短冷卻）
        inp = dataclasses.replace(inp, thresholds=g.thresholds_for(cfg), retest=g.retest_view(cfg))
    return inp


class MockReporter:
    def __init__(self, behaviour):
        self.behaviour, self.calls = behaviour, []

    def write_report(self, fs):
        self.calls.append(fs.event_id)
        return self.behaviour(fs)


def run_quiet(fx, argv=(), factory=None):
    buf = io.StringIO()
    code = g.run(g.parse_args(list(argv)), data_dir=fx.data, meta_path=fx.meta,
                 reporter_factory=factory, out=lambda s: buf.write(str(s) + "\n"))
    return code, buf.getvalue()


class TmpCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()


# ---------------------------------------------------------------- 2.x 事實計算

def sprt_sum(window, cases_by_id, gate):
    return sum(gate.llr(g.effective_severity(cases_by_id[r["case_id"]]) == "severe")
               for r in window if g.is_counted(r, cases_by_id))


def cusum_rec(window, cases_by_id, cus):
    s = 0.0
    for r in window:
        if g.is_counted(r, cases_by_id):
            s = max(0.0, s + cus.llr(g.effective_severity(cases_by_id[r["case_id"]]) == "severe"))
    return s


class TestCoreFacts(TmpCase):
    def fixtures(self):
        a = Fixture(self.tmp / "a", script_main())
        b = Fixture(self.tmp / "b", script_lock(), cfg=LOCK_CFG)
        return [(a, STRICT), (b, LOCK_CFG)]

    def test_fixture_covers_all_event_types(self):
        types = {r["event"]["type"] for fx, _ in self.fixtures() for r in fx.events()}
        self.assertTrue(set(g.SUPPORTED_EVENT_TYPES) <= types, types)

    def test_fact_sheet_values_and_threshold(self):
        for fx, cfg in self.fixtures():
            inp = inputs_for(fx, cfg=cfg)
            for row in fx.supported():
                fs = g.build_fact_sheet(row, inp)
                et = row["event"]["type"]
                self.assertEqual((fs.seq, fs.case_id, fs.level_before, fs.level_after, fs.event_id),
                                 (row["seq"], row["case_id"], row["level_before"], row["level_after"],
                                  row["event"]["id"]))
                gate = cfg.gate_for(row["level_before"]) if et != "demotion" else None
                want_stat = row["cusum_s"] if et == "demotion" else row["sprt_lambda"]
                want_th = (cfg.cusum.h if et == "demotion"
                           else gate.upper if et == "promotion" else gate.lower)
                self.assertEqual(fs.statistic_value, want_stat)
                self.assertAlmostEqual(fs.threshold, want_th, places=9)

    def test_lambda_equals_sum_over_counted_window(self):  # Property 6
        checked = 0
        for fx, cfg in self.fixtures():
            inp = inputs_for(fx, cfg=cfg)
            for row in fx.supported():
                if row["event"]["type"] in g.SPRT_EVENT_TYPES:
                    w = g.select_window(row, fx.timeline)
                    got = sprt_sum(w, inp.cases_by_id, cfg.gate_for(row["level_before"]))
                    self.assertAlmostEqual(got, row["sprt_lambda"], delta=1e-4, msg=row["event"]["id"])
                    checked += 1
        self.assertGreater(checked, 0)

    def test_s_equals_cusum_recursion(self):  # Property 7
        fx, cfg = self.fixtures()[0]
        inp = inputs_for(fx)
        demos = [r for r in fx.supported() if r["event"]["type"] == "demotion"]
        self.assertTrue(demos)
        for row in demos:
            w = g.select_window(row, fx.timeline)
            self.assertTrue(all(r["level_before"] == "A2" for r in w))
            self.assertAlmostEqual(cusum_rec(w, inp.cases_by_id, cfg.cusum), row["cusum_s"], delta=1e-4)

    def test_real_data_cross_checks(self):
        """真實 data/：期望值全部在執行當下算出。"""
        inp = g.load_inputs(ROOT / "data", DEFAULT_PRESET)
        cfg = PRESETS[DEFAULT_PRESET]
        for row in inp.timeline:
            cls = g.classify_event(row)
            if not cls or cls[0] != "supported":
                continue
            w = g.select_window(row, inp.timeline)
            if row["event"]["type"] == "demotion":
                self.assertAlmostEqual(cusum_rec(w, inp.cases_by_id, cfg.cusum), row["cusum_s"], delta=1e-4)
            else:
                self.assertAlmostEqual(sprt_sum(w, inp.cases_by_id, cfg.gate_for(row["level_before"])),
                                       row["sprt_lambda"], delta=1e-4)
            fs = g.build_fact_sheet(row, inp)
            self.assertEqual(g.fact_check(g.render_template(fs), fs), [])

    def test_window_partition_cooldown_and_pending(self):  # Property 5
        for fx, cfg in self.fixtures():
            inp = inputs_for(fx, cfg=cfg)
            for row in fx.supported():
                w = g.select_window(row, fx.timeline)
                c = g.window_counts(w, inp.cases_by_id)
                self.assertEqual(c.cooldown, sum(r["sprt_status"] == "cooldown" for r in w))
                self.assertEqual(c.counted + c.cooldown + c.capped + c.pending, c.total)
                self.assertEqual(sum(c.by_severity.values()), c.counted)
                text = g.render_template(g.build_fact_sheet(row, inp))
                if c.cooldown:
                    self.assertIn(f"冷卻中案件 {c.cooldown} 件，未計入統計量", text)
                if c.pending:
                    self.assertIn(f"評估失敗待人工確認的案件 {c.pending} 件，未計入統計量", text)
        lock_fx, _ = self.fixtures()[1]
        lock_row = [r for r in lock_fx.events() if r["event"]["type"] == "sprt_locked"][0]
        self.assertGreater(g.window_counts(g.select_window(lock_row, lock_fx.timeline),
                                           g.load_inputs(lock_fx.data, DEFAULT_PRESET).cases_by_id).cooldown, 0)

    def test_capped_rows_excluded(self):
        cfg = dataclasses.replace(STRICT, max_level=(("inquiry", "A1"),))
        fx = Fixture(self.tmp / "c", [("inquiry", "none")] * 45, cfg=cfg)
        capped = [r for r in fx.timeline if r["sprt_status"] == "capped"]
        self.assertTrue(capped)
        end = dict(capped[-1], event={"id": "X", "type": "promotion", "note": ""})
        timeline = [end if r is capped[-1] else r for r in fx.timeline]
        w = g.select_window(end, timeline)
        c = g.window_counts(w, g.load_inputs(fx.data, DEFAULT_PRESET).cases_by_id)
        self.assertEqual(c.capped, sum(r["sprt_status"] == "capped" for r in w))
        self.assertEqual(c.counted, c.total - c.capped - c.cooldown - c.pending)

    def test_reliability_against_answer_key(self):  # Property 10
        fx = Fixture(self.tmp / "r", script_main())
        fx.cases[3]["seeded_severity"] = "minor"   # AI 判 none、答案 minor
        fx.cases[5]["eval_source"] = "seeded"      # 不是 AI 評估的不算
        fx.write()
        inp = g.load_inputs(fx.data, DEFAULT_PRESET)
        rel = g.evaluator_reliability(inp.cases_sorted, "inquiry")
        ai = [c for c in inp.cases_sorted if c["eval_source"] == "ai"]
        judged = [c for c in ai if g.effective_severity(c) != "pending"]
        s = rel.scope_counts["all"]
        self.assertEqual(s.n, len(judged))
        self.assertEqual(s.excluded_pending, len(ai) - len(judged))
        self.assertAlmostEqual(s.agreement, sum(c["seeded_severity"] == c["eval"]["severity"]
                                                for c in judged) / len(judged))
        self.assertEqual(s.minor_as_none, sum(c["seeded_severity"] == "minor" and c["eval"]["severity"] == "none"
                                              for c in judged))

    def test_reliability_ignores_cases_after_trigger(self):
        fx = Fixture(self.tmp / "s", script_main())
        inp = g.load_inputs(fx.data, DEFAULT_PRESET)
        row = fx.supported()[0]
        seq = row["seq"]
        self.assertTrue(any(c["seq"] > seq for c in inp.cases_sorted))
        # 觸發案件之後的 AI 判定全部改成 severe，可信度不應改變
        changed = [dict(c, eval=dict(c["eval"], severity="severe")) if c["seq"] > seq else c
                   for c in inp.cases_sorted]
        for task in ("inquiry", "dispute"):
            self.assertEqual(g.evaluator_reliability(inp.cases_sorted, task, max_seq=seq),
                             g.evaluator_reliability(changed, task, max_seq=seq))
        fs = g.build_fact_sheet(row, inp)
        s = fs.reliability.scope_counts["all"]
        n_all = sum(c["eval_source"] == "ai" and c["seq"] <= seq for c in inp.cases_sorted)
        self.assertEqual(s.n + s.excluded_pending, n_all)
        self.assertEqual(fs.reliability.max_seq, seq)

    def test_kappa_definition(self):  # Property 11
        conf = {"a": {"a": 20, "b": 5}, "b": {"a": 10, "b": 15}}
        n = 50
        po = 35 / n
        pe = (25 * 30 + 25 * 20) / n ** 2
        self.assertAlmostEqual(g.cohen_kappa(conf), (po - pe) / (1 - pe))
        self.assertEqual(g.cohen_kappa({"a": {"a": 3}}), g.UNAVAILABLE)
        self.assertEqual(g.cohen_kappa({}), g.UNAVAILABLE)

    def test_classify_event(self):
        self.assertIsNone(g.classify_event({"event": None}))
        for t in g.SUPPORTED_EVENT_TYPES:
            self.assertEqual(g.classify_event({"event": {"id": "E1", "type": t}})[0], "supported")
        for t in ("reset", "whatever", None, 3):
            self.assertEqual(g.classify_event({"event": {"id": "E1", "type": t}})[0], "unsupported")

    def test_risk_tier_from_engine_config(self):
        fx = Fixture(self.tmp / "t", script_main())
        inp = g.load_inputs(fx.data, DEFAULT_PRESET)
        raw = getattr(ec, "TASK_RISK", None) or {}
        for row in fx.supported():
            self.assertEqual(g.build_fact_sheet(row, inp).risk_tier, raw.get(row["task_type"]))

    def test_hash_fields_never_reach_facts(self):  # Property 14
        fx = Fixture(self.tmp / "h", script_main())
        inp = g.load_inputs(fx.data, DEFAULT_PRESET)
        for row in fx.supported():
            fs = g.build_fact_sheet(row, inp)
            blob = json.dumps(g.fact_sheet_to_dict(fs), ensure_ascii=False) + g.render_template(fs)
            self.assertNotIn(row["event"]["hash"], blob)
            self.assertNotIn(row["event"]["prev_hash"], g.user_prompt(fs) if row["event"]["prev_hash"].strip("0") else "")
            self.assertNotIn("hash", g.fact_sheet_to_dict(fs))


# ---------------------------------------------------------------- 3.x 模板與事實檢查

class TestTemplate(TmpCase):
    def all_sheets(self):
        out = []
        for name, script, cfg, src in (("a", script_main(), STRICT, "ai"), ("b", script_lock(), LOCK_CFG, "ai"),
                                       ("n", script_main(), STRICT, "seeded")):
            fx = Fixture(self.tmp / name, script, cfg=cfg, source=src)
            inp = inputs_for(fx, cfg=cfg)
            out += [g.build_fact_sheet(r, inp) for r in fx.supported()]
        return out

    def test_every_template_passes_fact_check(self):  # Property 17
        sheets = self.all_sheets()
        self.assertTrue(sheets)
        for fs in sheets:
            text = g.render_template(fs)
            self.assertEqual(g.fact_check(text, fs), [], fs.event_id)
            lines = text.split("\n")
            self.assertTrue(lines[0].startswith(g.TITLE[fs.event_type]))
            self.assertEqual([ln for ln in lines if ln in g.headings_for(fs.event_type)], list(g.headings_for(fs.event_type)))
            self.assertEqual(lines[-1], g.SYNTH_NOTICE)
            self.assertIsNone(g.CODE_RE.search(text), f"{fs.event_id} 含英文代碼")
            self.assertNotIn("\r", text)
            for h in g.headings_for(fs.event_type):
                self.assertFalse(h.endswith(("。", ".")))

    def test_type_specific_sections(self):
        for fs in self.all_sheets():
            text = g.render_template(fs)
            if fs.event_type == "promotion":
                self.assertIn("L 等級需重新評估", text)
            if fs.event_type == "sprt_rejected":
                self.assertIn(f"接下來 {fs.retake.cooldown} 件", text)
            if fs.event_type == "sprt_locked":
                self.assertIn("【鎖定報告】", text)
                self.assertIn("需主管覆核", text)
                self.assertIn("□ 主管覆核", text)
            if fs.event_type == "demotion":
                self.assertIn(f"自動送出的 {fs.counts.a2_count} 件回信", text)
                self.assertIn(g.REVIEW_HEADING, text.split("\n"))
                self.assertNotIn("主管核准檢查清單", text)
            else:
                self.assertIn("四、主管核准檢查清單", text.split("\n"))
            for s in fs.severe_cases:
                self.assertIn(g.cat_label(s["category"]), text)

    def test_labels_shared_with_prompt(self):
        for code, label in {**g.CATEGORY_LABEL, **g.SEVERITY_LABEL}.items():
            self.assertIn(f"{code}→{label}", g.SYSTEM_PROMPT)
        self.assertEqual(g.cat_label("deadline_error"), "期限錯誤")
        self.assertEqual(g.cat_label("improper_promise"), "不當承諾")
        self.assertEqual(g.sev_label("minor"), "輕微")

    def test_reliability_unavailable_without_ai_cases(self):
        fx = Fixture(self.tmp / "n", script_main(), source="seeded")
        inp = g.load_inputs(fx.data, DEFAULT_PRESET)
        fs = g.build_fact_sheet(fx.supported()[0], inp)
        self.assertFalse(fs.reliability.available)
        self.assertIn("評估員可信度資料不可用", g.render_template(fs))

    def test_fact_check_rejects_bad_output(self):  # Property 18
        fs = self.all_sheets()[0]
        good = g.render_template(fs)
        other = next(lv for lv in ("A0", "A1", "A2", "A3") if lv not in (fs.level_before, fs.level_after))
        bad = {
            "markdown": good.replace(g.headings_for(fs.event_type)[1], "## " + g.headings_for(fs.event_type)[1]),
            "bold": good + "\n**重點**",
            "emoji": good + "\n\U0001F600",
            "number": good + "\n另有 98765 件",
            "level": good + f"\n建議升到 {other}",
            "heading": good.replace(g.headings_for(fs.event_type)[2] + "\n", ""),
            "heading_stop": good.replace(g.headings_for(fs.event_type)[0], g.headings_for(fs.event_type)[0] + "。"),
            "statistic": good.replace(g.fmt3(fs.statistic_value), "（略）"),
            "raw_code": good + "\n類別 deadline_error",
        }
        for name, text in bad.items():
            self.assertTrue(g.fact_check(text, fs), name)

    def test_unicode_minus_accepted(self):
        for fs in self.all_sheets():
            if fs.statistic_value < 0:
                text = g.render_template(fs).replace(g.fmt3(fs.statistic_value),
                                                     "\u2212" + g.fmt3(-fs.statistic_value))
                self.assertEqual(g.fact_check(text, fs), [])
                return
        self.fail("fixture 沒有負的 Λ")


# ---------------------------------------------------------------- 3.4 主流程（mock reporter）

def echo_template(fs):
    return g.render_template(fs).replace("\n", "\r\n")  # 模型回傳 CRLF 也要接受


class TestOrchestrator(TmpCase):
    def test_model_reports_written_as_strings(self):
        fx = Fixture(self.tmp, script_main())
        rep = MockReporter(echo_template)
        code, out = run_quiet(fx, factory=lambda: rep)
        self.assertEqual(code, 0)
        reports, meta = fx.reports(), fx.meta_data()
        ids = [r["event"]["id"] for r in fx.supported()]
        self.assertEqual(sorted(reports), sorted(ids))
        for eid in ids:
            self.assertIsInstance(reports[eid], str)
            self.assertIn("\n", reports[eid])
            self.assertNotIn("\r", reports[eid])
            self.assertEqual(meta[eid]["source"], "model")
            self.assertEqual(meta[eid]["source_label"], "模型產生")
            self.assertEqual(meta[eid]["model_id"], g.DEFAULT_MODEL)
        self.assertIn(f"模型產生 {len(ids)} 份、模板備案 0 份", out)

    def test_fact_check_failure_falls_back_to_template(self):
        fx = Fixture(self.tmp, script_main())
        code, out = run_quiet(fx, factory=lambda: MockReporter(lambda fs: "## 報告\n全部正常 😀"))
        self.assertEqual(code, 0)
        reports, meta = fx.reports(), fx.meta_data()
        for row in fx.supported():
            eid = row["event"]["id"]
            self.assertEqual(meta[eid]["source"], "template")
            self.assertEqual(meta[eid]["source_label"], "模板備案")
            self.assertIn("事實檢查未通過", meta[eid]["fallback_reason"])
            self.assertTrue(meta[eid]["fact_check_failed"])
            self.assertEqual(reports[eid], g.render_template(
                g.build_fact_sheet(row, g.load_inputs(fx.data, DEFAULT_PRESET))))
            self.assertIn(f"模板備案 {eid}：", out)

    def test_bedrock_failure_falls_back(self):
        fx = Fixture(self.tmp, script_main())

        def boom(fs):
            raise g.BedrockFailed("ThrottlingException", "slow down")
        run_quiet(fx, factory=lambda: MockReporter(boom))
        meta = fx.meta_data()
        self.assertTrue(all("ThrottlingException" in m["fallback_reason"] for m in meta.values()))

    def test_fatal_error_stops_and_keeps_written_reports(self):
        fx = Fixture(self.tmp, script_main())
        ids = [r["event"]["id"] for r in fx.supported()]

        def first_ok(fs):
            if fs.event_id != ids[0]:
                raise g.FatalBedrockError("ExpiredTokenException", "expired")
            return g.render_template(fs)
        code, out = run_quiet(fx, factory=lambda: MockReporter(first_ok))
        self.assertNotEqual(code, 0)
        self.assertEqual(list(fx.reports()), [ids[0]])
        self.assertIn("ExpiredTokenException", out)
        self.assertIn("執行摘要", out)

    def test_dry_run_writes_nothing_and_creates_no_client(self):
        fx = Fixture(self.tmp, script_main())

        def factory():
            raise AssertionError("dry-run 不應建立 client")
        code, out = run_quiet(fx, ["--dry-run"], factory=factory)
        self.assertEqual(code, 0)
        self.assertIsNone(fx.reports())
        self.assertIsNone(fx.meta_data())
        self.assertIn(f"共 {len(fx.supported())} 份模板報告", out)
        for row in fx.supported():
            self.assertIn(g.TITLE[row["event"]["type"]], out)

    def test_unsupported_events_skipped_and_printed(self):
        def mutate(tl):
            free = [r for r in tl if r["event"] is None]
            free[0]["event"] = {"id": "Z01", "type": "reset", "note": "重置", "prev_hash": "0", "hash": "1"}
            free[1]["event"] = {"id": "Z02", "type": "mystery", "note": "?", "prev_hash": "1", "hash": "2"}
        fx = Fixture(self.tmp, script_main(), mutate=mutate)
        code, out = run_quiet(fx, factory=lambda: MockReporter(echo_template))
        self.assertEqual(code, 0)
        self.assertIn("略過不支援的事件：Z01（type='reset'）", out)
        self.assertIn("略過不支援的事件：Z02（type='mystery'）", out)
        self.assertNotIn("Z01", fx.reports())
        self.assertIn("略過不支援的事件 2 個", out)

    def test_demo_reset_timeline_is_never_read(self):
        fx = Fixture(self.tmp, script_main())
        (fx.data / "demo_reset_timeline.json").write_text("{這不是 JSON", encoding="utf-8")
        code, _ = run_quiet(fx, factory=lambda: MockReporter(echo_template))
        self.assertEqual(code, 0)

    def test_web_build_reads_reports(self):
        from web import build_data
        fx = Fixture(self.tmp, script_main())
        run_quiet(fx, factory=lambda: MockReporter(echo_template))
        data = build_data.build(ROOT / "data" / "cases.json", DEFAULT_PRESET, ROOT / "data" / "timeline.json",
                                fx.data / "reports.json", ROOT / "analysis" / "results.json")
        self.assertEqual(data["reports"], fx.reports())


# ---------------------------------------------------------------- 5.x Bedrock（mock client + 虛擬時鐘）

class Clock:
    def __init__(self):
        self.t = 0.0

    def monotonic(self):
        return self.t

    def sleep(self, d):
        self.t += d


class MockClient:
    def __init__(self, clock, script):
        self.clock, self.script, self.calls = clock, list(script), []

    def converse(self, **kw):
        self.calls.append((self.clock.t, kw))
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, dict):
            return item
        return {"output": {"message": {"content": [{"text": item}]}}}


def client_error(code):
    return ClientError({"Error": {"Code": code, "Message": "x"}}, "Converse")


class TestBedrock(TmpCase):
    def sheet(self):
        fx = Fixture(self.tmp, script_main())
        return g.build_fact_sheet(fx.supported()[0], g.load_inputs(fx.data, DEFAULT_PRESET))

    def reporter(self, script):
        clock = Clock()
        client = MockClient(clock, script)
        return g.BedrockReporter(client, g.DEFAULT_MODEL,
                                 g.Throttle(g.MIN_INTERVAL, monotonic=clock.monotonic, sleep=clock.sleep)), client

    def test_request_shape_has_no_temperature(self):
        rep, client = self.reporter(["ok"])
        self.assertEqual(rep.write_report(self.sheet()), "ok")
        kw = client.calls[0][1]
        self.assertEqual(kw["modelId"], "us.anthropic.claude-sonnet-5")
        self.assertEqual(set(kw["inferenceConfig"]), {"maxTokens"})
        self.assertNotIn("temperature", json.dumps(kw, ensure_ascii=False))

    def test_retry_once_then_fail_with_spacing(self):
        rep, client = self.reporter([client_error("ThrottlingException"), client_error("ThrottlingException")])
        fs = self.sheet()
        with self.assertRaises(g.BedrockFailed):
            rep.write_report(fs)
        self.assertEqual(len(client.calls), 2)
        rep.client.script = ["ok"]
        rep.write_report(fs)
        times = [t for t, _ in client.calls]
        self.assertTrue(all(b - a >= g.MIN_INTERVAL - 1e-9 for a, b in zip(times, times[1:])), times)

    def test_fatal_errors_stop_without_retry(self):
        for err in (client_error("AccessDeniedException"), NoCredentialsError()):
            rep, client = self.reporter([err, "ok"])
            with self.assertRaises(g.FatalBedrockError):
                rep.write_report(self.sheet())
            self.assertEqual(len(client.calls), 1)

    def test_max_tokens_is_retried_then_fails(self):
        resp = {"output": {"message": {"content": [{"reasoningContent": {}}, {"text": "【升等"}]}},
                "stopReason": "max_tokens", "usage": {"outputTokens": g.MAX_TOKENS}}
        rep, client = self.reporter([resp, resp])
        with self.assertRaises(g.BedrockFailed) as cm:
            rep.write_report(self.sheet())
        self.assertEqual(cm.exception.code, "max_tokens")
        self.assertEqual(len(client.calls), 2)

    def test_max_tokens_then_success(self):
        cut = {"output": {"message": {"content": [{"reasoningContent": {}}]}},
               "stopReason": "max_tokens", "usage": {"outputTokens": g.MAX_TOKENS}}
        rep, client = self.reporter([cut, "完整本文"])
        self.assertEqual(rep.write_report(self.sheet()), "完整本文")
        self.assertEqual(len(client.calls), 2)

    def test_reasoning_block_is_ignored(self):
        resp = {"output": {"message": {"content": [{"reasoningContent": {"reasoningText": {"text": ""}}},
                                                    {"text": "本文"}]}},
                "stopReason": "end_turn", "usage": {"outputTokens": 10}}
        rep, _ = self.reporter([resp])
        self.assertEqual(rep.write_report(self.sheet()), "本文")
        self.assertEqual(rep.last_info["block_types"], ["reasoningContent", "text"])


# ---------------------------------------------------------------- 6.x 指紋、跳過、過期、摘要

class TestFingerprint(TmpCase):
    def test_hash_only_change_is_skipped(self):  # Property 20
        fx = Fixture(self.tmp, script_main())
        run_quiet(fx, factory=lambda: MockReporter(echo_template))
        before = fx.reports()
        for r in fx.events():
            r["event"]["hash"] = "f" * 64
            r["event"]["prev_hash"] = "e" * 64
        fx.write()
        rep = MockReporter(echo_template)
        code, out = run_quiet(fx, factory=lambda: rep)
        self.assertEqual(code, 0)
        self.assertEqual(rep.calls, [])
        self.assertEqual(fx.reports(), before)
        self.assertIn(f"指紋相同跳過 {len(fx.supported())} 份", out)

    def test_changed_note_regenerates_only_that_event(self):
        fx = Fixture(self.tmp, script_main())
        run_quiet(fx, factory=lambda: MockReporter(echo_template))
        target = fx.supported()[-1]
        target["event"]["note"] += "（改）"
        fx.write()
        rep = MockReporter(echo_template)
        run_quiet(fx, factory=lambda: rep)
        self.assertEqual(rep.calls, [target["event"]["id"]])

    def test_force_regenerates_all(self):
        fx = Fixture(self.tmp, script_main())
        run_quiet(fx, factory=lambda: MockReporter(echo_template))
        rep = MockReporter(echo_template)
        run_quiet(fx, ["--force"], factory=lambda: rep)
        self.assertEqual(len(rep.calls), len(fx.supported()))

    def test_stale_ids_removed(self):  # Property 21
        fx = Fixture(self.tmp, script_main())
        run_quiet(fx, factory=lambda: MockReporter(echo_template))
        reports, meta = fx.reports(), fx.meta_data()
        reports["OLD1"] = "舊報告"
        meta["OLD1"] = {"source": "template"}
        (fx.data / "reports.json").write_text(json.dumps(reports, ensure_ascii=False), encoding="utf-8")
        fx.meta.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        code, out = run_quiet(fx, factory=lambda: MockReporter(echo_template))
        self.assertNotIn("OLD1", fx.reports())
        self.assertNotIn("OLD1", fx.meta_data())
        self.assertIn("移除過期報告：OLD1", out)

    def test_summary_counts_include_skipped(self):  # Property 22
        fx = Fixture(self.tmp, script_main())
        ids = [r["event"]["id"] for r in fx.supported()]
        flaky = MockReporter(lambda fs: echo_template(fs) if fs.event_id == ids[0] else "壞掉")
        run_quiet(fx, factory=lambda: flaky)
        code, out = run_quiet(fx, factory=lambda: MockReporter(echo_template))  # 全部跳過
        meta = fx.meta_data()
        n_model = sum(m["source"] == "model" for m in meta.values())
        n_tmpl = sum(m["source"] == "template" for m in meta.values())
        self.assertEqual((n_model, n_tmpl), (1, len(ids) - 1))
        self.assertIn(f"共 {len(ids)} 份：模型產生 {n_model} 份、模板備案 {n_tmpl} 份", out)
        self.assertEqual(out.count("  模板備案 "), n_tmpl)

    def test_atomic_write_roundtrip(self):  # Property 23
        p = self.tmp / "x" / "a.json"
        obj = {"E01": "第一行\n第二行", "中文": [1, 2.5, None]}
        g.atomic_write_json(p, obj)
        self.assertEqual(json.loads(p.read_text(encoding="utf-8")), obj)
        self.assertEqual(list(p.parent.iterdir()), [p])


class TestDebugAndOnly(TmpCase):
    def test_debug_event_prints_and_writes_nothing(self):
        fx = Fixture(self.tmp, script_main())
        eid = fx.supported()[0]["event"]["id"]

        class Client:
            def converse(self, **kw):
                return {"output": {"message": {"content": [{"text": "部分輸出"}]}},
                        "stopReason": "max_tokens", "usage": {"inputTokens": 10, "outputTokens": 20}}
        buf = []
        code = g.debug_event(g.parse_args(["--debug-event", eid]), data_dir=fx.data,
                             client=Client(), out=buf.append)
        out = "\n".join(buf)
        self.assertEqual(code, 0)
        self.assertIn("stopReason：max_tokens", out)
        self.assertIn("輸出 20", out)
        self.assertIn("部分輸出", out)
        self.assertIn("事實檢查：未通過", out)
        self.assertIsNone(fx.reports())
        self.assertIsNone(fx.meta_data())

    def test_only_regenerates_listed_ids(self):
        fx = Fixture(self.tmp, script_main())
        run_quiet(fx, factory=lambda: MockReporter(lambda fs: "壞掉"))
        before, meta_before = fx.reports(), fx.meta_data()
        ids = [r["event"]["id"] for r in fx.supported()]
        pick = ids[-1]
        rep = MockReporter(echo_template)
        code, out = run_quiet(fx, ["--only", pick], factory=lambda: rep)
        self.assertEqual(code, 0)
        self.assertEqual(rep.calls, [pick])
        after, meta_after = fx.reports(), fx.meta_data()
        for eid in ids:
            if eid != pick:
                self.assertEqual(after[eid], before[eid])
                self.assertEqual(meta_after[eid], meta_before[eid])
        self.assertEqual(meta_after[pick]["source"], "model")
        self.assertIn(f"未選取維持不動 {len(ids) - 1} 份", out)

    def test_fallback_reason_includes_stop_reason(self):
        fx = Fixture(self.tmp, script_main())
        clock = Clock()

        class Client:
            def converse(self, **kw):
                return {"output": {"message": {"content": []}}, "stopReason": "end_turn",
                        "usage": {"inputTokens": 5, "outputTokens": 7}}
        rep = g.BedrockReporter(Client(), g.DEFAULT_MODEL,
                                g.Throttle(0, monotonic=clock.monotonic, sleep=clock.sleep))
        run_quiet(fx, factory=lambda: rep)
        for m in fx.meta_data().values():
            self.assertEqual(m["source"], "template")
            self.assertIn("stopReason=end_turn", m["fallback_reason"])
            self.assertEqual(m["bedrock"]["output_tokens"], 7)


if __name__ == "__main__":
    unittest.main()