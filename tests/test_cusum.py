import unittest

from engine import cusum
from engine.config import CUSUMParams


def alarms(seq):
    s, out = 0.0, []
    for i, err in enumerate(seq, 1):
        s, alarm = cusum.step(s, err, CUSUMParams())
        if alarm:
            out.append(i)
    return out


class TestCUSUM(unittest.TestCase):
    def test_single_severe_no_alarm(self):
        self.assertEqual(alarms([True] + [False] * 20), [])

    def test_two_severe_within_8_alarm(self):
        for gap in range(0, 9):
            with self.subTest(gap=gap):
                self.assertEqual(alarms([True] + [False] * gap + [True]), [gap + 2])

    def test_two_severe_gap_9_no_alarm(self):
        self.assertEqual(alarms([True] + [False] * 9 + [True]), [])

    def test_floor_at_zero(self):
        s, _ = cusum.step(0.0, False, CUSUMParams())
        self.assertEqual(s, 0.0)


if __name__ == "__main__":
    unittest.main()
