"""ORB breakout + reversal as one strategy (unified.py), on hand-built candles.
Run:  python -m unittest tests.test_unified -v

Opening range (first 15 bars of the test day): 99.5 - 100.5. A close above 100.5 is an upside breakout.
"""
import unittest

from marketdata.backtest.orb2 import unified as un
from tests.test_orb2 import BREAK, E, run

UP_TARGET = (100.8, 101.4, 100.7, 101.2)        # long target +0.5% = 101.304 hit
STOP_INSIDE = (100.8, 100.85, 100.3, 100.4)     # long stop 0.25% = 100.548 hit, closes back inside the range
INSIDE = (100.8, 100.9, 100.3, 100.4)           # closes back inside, no stop with a wide stop
BASE = dict(or_min=15, sl_pct=0.25, tgt_pct=0.5, max_trades=3)


class Breakout(unittest.TestCase):
    def test_breakout_target_then_nothing(self):
        t = run(un, [BREAK, UP_TARGET], **BASE)
        self.assertEqual(len(t["pts"]), 1)
        self.assertEqual((int(t["leg"][0]), int(t["side"][0])), (0, 1))
        self.assertAlmostEqual(t["entry"][0], E)
        self.assertAlmostEqual(t["exit"][0], E * 1.005)


class StopAndReverse(unittest.TestCase):
    def test_stop_inside_range_reverses_at_close(self):
        t = run(un, [BREAK, STOP_INSIDE], **BASE)
        self.assertEqual(len(t["pts"]), 2)
        self.assertEqual(int(t["reason"][0]), 0)                      # breakout stopped
        self.assertEqual((int(t["leg"][1]), int(t["kind"][1]), int(t["side"][1])), (1, 2, -1))
        self.assertAlmostEqual(t["entry"][1], 100.4)
        self.assertAlmostEqual(t["stop"][1], 100.4 * 1.0025)

    def test_reversal_off_no_second_trade(self):
        t = run(un, [BREAK, STOP_INSIDE], **{**BASE, "rev": 0})
        self.assertEqual(len(t["pts"]), 1)

    def test_shared_trade_limit(self):
        t = run(un, [BREAK, STOP_INSIDE], **{**BASE, "max_trades": 1})
        self.assertEqual(len(t["pts"]), 1)

    def test_shared_entry_deadline(self):
        t = run(un, [BREAK, STOP_INSIDE], **{**BASE, "last_entry": 16})   # bar 16 (the stop bar) is too late
        self.assertEqual(len(t["pts"]), 1)

    def test_stop_through_other_side_is_a_breakout(self):
        t = run(un, [BREAK, (100.8, 100.8, 99.2, 99.3)], **BASE)          # closes below the range low
        self.assertEqual(len(t["pts"]), 2)
        self.assertEqual((int(t["leg"][1]), int(t["side"][1])), (0, -1))
        self.assertAlmostEqual(t["entry"][1], 99.3)


class BackInside(unittest.TestCase):
    def test_after_target_close_back_inside_reverses(self):
        t = run(un, [BREAK, UP_TARGET, (101.2, 101.3, 100.3, 100.4)], **BASE)
        self.assertEqual(len(t["pts"]), 2)
        self.assertEqual((int(t["leg"][1]), int(t["kind"][1]), int(t["side"][1])), (1, 1, -1))
        self.assertAlmostEqual(t["entry"][1], 100.4)

    def test_filtered_breakout_can_still_reverse(self):
        t = run(un, [BREAK, INSIDE], **{**BASE, "vol_mult": 5.0})          # breakout trade filtered by volume
        self.assertEqual(len(t["pts"]), 1)
        self.assertEqual((int(t["leg"][0]), int(t["side"][0])), (1, -1))

    def test_close_inside_during_trade_is_not_a_hint(self):
        t = run(un, [BREAK, INSIDE], **{**BASE, "sl_pct": 1.0})            # stop 99.79 not hit
        self.assertEqual(len(t["pts"]), 1)
        self.assertEqual(int(t["leg"][0]), 0)

    def test_breakout_off_reversal_only(self):
        t = run(un, [BREAK, INSIDE], **{**BASE, "brk": 0})
        self.assertEqual(len(t["pts"]), 1)
        self.assertEqual((int(t["leg"][0]), int(t["side"][0])), (1, -1))

    def test_retest_needed(self):
        kw = {**BASE, "brk": 0, "min_retests": 1}
        self.assertEqual(run(un, [BREAK, INSIDE], **kw), {})              # straight back inside: no retest yet
        t = run(un, [BREAK, (100.8, 100.9, 100.52, 100.7), (100.7, 100.75, 100.3, 100.4)], **kw)
        self.assertEqual(len(t["pts"]), 1)
        self.assertAlmostEqual(t["entry"][0], 100.4)

    def test_minimum_run_beyond_level(self):
        kw = {**BASE, "brk": 0, "min_move_pct": 0.5}                       # needs 101.0025 first
        self.assertEqual(run(un, [BREAK, INSIDE], **kw), {})
        t = run(un, [BREAK, (100.8, 101.1, 100.7, 101.0), INSIDE], **kw)
        self.assertEqual(len(t["pts"]), 1)

    def test_follow_through_candle(self):
        kw = {**BASE, "brk": 0, "rev_confirm": 1}
        self.assertEqual(run(un, [BREAK, INSIDE, (100.4, 100.45, 100.35, 100.42)], **kw), {})   # no lower close
        t = run(un, [BREAK, INSIDE, (100.4, 100.42, 100.2, 100.25)], **kw)
        self.assertEqual(len(t["pts"]), 1)
        self.assertAlmostEqual(t["entry"][0], 100.25)


class Valid(unittest.TestCase):
    def test_needs_one_kind_of_trade(self):
        self.assertFalse(un.valid(un.default_combo(brk=0, rev=0)))
        self.assertTrue(un.valid(un.default_combo()))


if __name__ == "__main__":
    unittest.main()
