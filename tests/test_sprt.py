import unittest

from engine import sprt
from engine.config import PRESETS, SPRTParams


def run(seq, p):
    lam = 0.0
    for i, err in enumerate(seq, 1):
        lam, status = sprt.step(lam, err, p)
        if status != "observing":
            return i, status
    return None, "observing"


class TestSPRT(unittest.TestCase):
    def test_thresholds(self):
        p = SPRTParams()
        self.assertAlmostEqual(p.upper, 2.944, places=3)
        self.assertAlmostEqual(p.lower, -2.944, places=3)

    def test_35_clean_promotes(self):
        self.assertEqual(run([False] * 34, SPRTParams()), (None, "observing"))
        self.assertEqual(run([False] * 35, SPRTParams()), (35, "promoted"))

    def test_two_errors_at_start_rejected(self):
        self.assertEqual(run([True, True], SPRTParams()), (2, "rejected"))

    def test_single_error_not_rejected(self):
        self.assertEqual(run([True], SPRTParams()), (None, "observing"))

    def test_handoff_preset_13_clean(self):
        p = PRESETS["handoff"].gate_a0_a1
        self.assertEqual(run([False] * 13, p), (13, "promoted"))
        self.assertEqual(run([False] * 12, p), (None, "observing"))


if __name__ == "__main__":
    unittest.main()
