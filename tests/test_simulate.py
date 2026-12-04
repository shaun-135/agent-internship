import unittest

from analysis import simulate as sim
from engine.config import PRESETS, CUSUMParams, RetestPolicy, SPRTParams


class TestSimulate(unittest.TestCase):
    def test_old_rule_analytic(self):
        # 常被引用的 8.9% 是真實錯誤率 1% 的值；2% 時是 26.4%
        self.assertAlmostEqual(sim.old_rule_window_prob(0.01), 0.0894, places=4)
        self.assertAlmostEqual(sim.old_rule_window_prob(0.02), 0.2642, places=4)

    def test_old_rule_mc_matches_analytic(self):
        # 滑動視窗在前 50 件內觸發 ⇔ 前 50 件至少 2 次錯誤，所以 MC 應貼近解析值
        rng = sim.make_rng("test-old")
        n = 4000
        hits = sum(sim.old_rule_run_length(rng, 0.02) <= 50 for _ in range(n))
        self.assertAlmostEqual(hits / n, sim.old_rule_window_prob(0.02), delta=0.03)

    def test_same_seed_same_result(self):
        a = sim.simulate(runs=200, sweep_runs=50, oc_runs=50, log=lambda *_: None)
        b = sim.simulate(runs=200, sweep_runs=50, oc_runs=50, log=lambda *_: None)
        for r in (a, b):
            r["meta"].pop("seconds")
        self.assertEqual(a, b)

    def test_sprt_error_rates_near_design(self):
        # strict 設計 α=β=5%：合格者被判不合格、不合格者被誤升等都應約 5%（Wald 近似值偏保守）
        rng = sim.make_rng("test-sprt")
        g = SPRTParams()
        n = 3000
        bad_promoted = sum(sim.sprt_once(rng, 0.10, g)[0] == "promoted" for _ in range(n)) / n
        good_rejected = sum(sim.sprt_once(rng, 0.02, g)[0] == "rejected" for _ in range(n)) / n
        self.assertLess(bad_promoted, 0.08)
        self.assertLess(good_rejected, 0.08)

    def test_cusum_h_below_one_error_alarms_on_first_error(self):
        # h=1.5 < ln(10%/2%)=1.609：一次嚴重錯誤就觸發，所以 ARL0 ≈ 1/0.02 = 50
        p = CUSUMParams(h=1.5)
        rng = sim.make_rng("test-cusum")
        rls = [sim.cusum_run_length(rng, 0.02, p) for _ in range(4000)]
        self.assertAlmostEqual(sum(rls) / len(rls), 50, delta=4)


    def test_retest_policy_halves_bad_promotion(self):
        # 定案規則（冷卻 50、最多重考 2 次）vs 舊規則（不限重考）：不合格 agent 200 件內升等約 10% vs 21%
        g, n = SPRTParams(), 3000
        pol = PRESETS["strict"].retest
        rng = sim.make_rng("test-retest")
        new = [sim.sprt_outcome_within(rng, 0.10, g, pol) for _ in range(n)]
        rng = sim.make_rng("test-retest-old")
        old = sum(sim.sprt_promoted_within(rng, 0.10, g) for _ in range(n)) / n
        self.assertLess(new.count("promoted") / n, old - 0.05)
        self.assertGreater(new.count("locked") / n, 0.3)

    def test_unlimited_policy_never_locks(self):
        rng = sim.make_rng("test-unlimited")
        pol = RetestPolicy(cooldown=0, max_retakes=None)
        outs = {sim.sprt_outcome_within(rng, 0.30, SPRTParams(), pol) for _ in range(500)}
        self.assertNotIn("locked", outs)

    def test_good_agent_rarely_locked(self):
        rng = sim.make_rng("test-good-lock")
        pol = PRESETS["strict"].retest
        outs = [sim.sprt_outcome_within(rng, 0.02, SPRTParams(), pol) for _ in range(3000)]
        self.assertGreater(outs.count("promoted") / 3000, 0.97)
        self.assertLess(outs.count("locked") / 3000, 0.005)


if __name__ == "__main__":
    unittest.main()
