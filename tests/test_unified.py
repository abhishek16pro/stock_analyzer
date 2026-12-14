"""ORB strategy (unified.py): opening range breakout, on hand-built candles. Reversal trades are out for now.
Run:  python -m unittest tests.test_unified -v

Opening range (first 15 bars of the test day): 99.5 - 100.5. A close above 100.5 is an upside breakout; the
breakout trade enters at that close (E = 100.8).
"""
import unittest

from marketdata.backtest.orb2 import unified as un
from tests.test_orb2 import BREAK, E, run

UP_TARGET = (100.8, 101.4, 100.7, 101.2)        # long target +0.5% = 101.304 hit
STOP_INSIDE = (100.8, 100.85, 100.3, 100.4)     # long stop 0.25% = 100.548 hit, closes back inside the range
BASE = dict(or_min=15, sl_pct=0.25, tgt_pct=0.5, max_trades=3)


class Breakout(unittest.TestCase):
    def test_breakout_target_then_nothing(self):
        t = run(un, [BREAK, UP_TARGET], **BASE)
        self.assertEqual(len(t["pts"]), 1)
        self.assertEqual((int(t["leg"][0]), int(t["side"][0])), (0, 1))
        self.assertAlmostEqual(t["entry"][0], E)
        self.assertAlmostEqual(t["exit"][0], E * 1.005)

    def test_wick_or_close_at_the_level_is_not_a_breakout(self):
        self.assertEqual(run(un, [(100.4, 100.9, 100.3, 100.5)], **BASE), {})   # high beyond, close AT the high

    def test_exits_only_stop_target_or_square_off(self):
        t = run(un, [BREAK] + [(100.9, 101.0, 100.85, 100.95)] * 200, **{**BASE, "tgt_pct": 5.0, "sl_pct": 5.0})
        self.assertEqual(len(t["pts"]), 1)
        self.assertEqual(int(t["reason"][0]), 3)                      # held to the square-off (no time exit)
        self.assertFalse(bool(t["partial"][0]))


class NoReversal(unittest.TestCase):
    def test_stop_back_inside_gives_no_second_trade(self):
        t = run(un, [BREAK, STOP_INSIDE, (100.4, 100.45, 100.2, 100.25)], **BASE)
        self.assertEqual(len(t["pts"]), 1)
        self.assertEqual(int(t["reason"][0]), 0)                      # stopped, nothing else

    def test_close_back_inside_after_target_is_not_traded(self):
        t = run(un, [BREAK, UP_TARGET, (101.2, 101.3, 100.3, 100.4)], **BASE)
        self.assertEqual(len(t["pts"]), 1)


class Limits(unittest.TestCase):
    def test_new_breakout_after_coming_back_inside(self):
        t = run(un, [BREAK, STOP_INSIDE, (100.4, 100.9, 100.35, 100.8)], **BASE)   # closes above the high again
        self.assertEqual(len(t["pts"]), 2)
        self.assertEqual((int(t["side"][1]), float(t["entry"][1])), (1, 100.8))

    def test_trade_limit(self):
        t = run(un, [BREAK, STOP_INSIDE, (100.4, 100.9, 100.35, 100.8)], **{**BASE, "max_trades": 1})
        self.assertEqual(len(t["pts"]), 1)

    def test_entry_deadline(self):
        t = run(un, [BREAK, STOP_INSIDE, (100.4, 100.9, 100.35, 100.8)], **{**BASE, "last_entry": 17})
        self.assertEqual(len(t["pts"]), 1)                            # the second breakout (bar 17) is too late

    def test_stop_through_other_side_is_a_short_breakout(self):
        t = run(un, [BREAK, (100.8, 100.8, 99.2, 99.3)], **BASE)          # closes below the range low
        self.assertEqual(len(t["pts"]), 2)
        self.assertEqual((int(t["leg"][1]), int(t["side"][1])), (0, -1))
        self.assertAlmostEqual(t["entry"][1], 99.3)


class Valid(unittest.TestCase):
    def test_needs_a_stop(self):
        self.assertFalse(un.valid(un.default_combo(sl_pct=0)))
        self.assertTrue(un.valid(un.default_combo()))


if __name__ == "__main__":
    unittest.main()
