"""ORB strategy (unified.py): opening range breakout, then a reversal when the breakout fails, on hand-built candles.
Run:  python -m unittest tests.test_unified -v

Opening range (first 15 bars of the test day): 99.5 - 100.5. BREAK (bar 15) closes above 100.5 = the day's first
break -> breakout long at 100.8, stop 0.25% = 100.548. Reversal stop 0.3%, target 0.6%.
Reversal: from the breakout candle a Darvas box is found (top = highest high, confirmed by 3 candles without a higher
high; bottom = lowest low after it, confirmed by 3 candles without a lower low); a close below the box -> short.
"""
import unittest

from marketdata.backtest.orb2 import unified as un
from marketdata.backtest.orb2.engine import EOD, REVERSE, STOP, TARGET
from tests.test_orb2 import BREAK, E, run

UP_TARGET = (100.8, 101.4, 100.7, 101.2)        # long target +0.5% = 101.304 hit
STOP_INSIDE = (100.8, 100.85, 100.3, 100.4)     # long stop 100.548 hit, closes back inside the range (below 100.5)
STOP_PX = 100.8 * (1 - 0.0025)                  # 100.548
BASE = dict(or_min=15, sl_pct=0.25, tgt_pct=0.5, rev_sl_pct=0.3, rev_tgt_pct=0.6)
WIDE = dict(BASE, sl_pct=2.0)                   # the breakout stop (98.784) is never hit
# bars 16-19, all ABOVE the range: top 101.0 (the breakout candle) holds for 16-18, bottom 100.7 (bar 16) holds for
# 17-19 -> box 100.7 - 101.0 complete after bar 19
BOX = [(100.8, 100.95, 100.7, 100.9), (100.9, 100.95, 100.75, 100.8), (100.8, 100.9, 100.72, 100.85),
       (100.85, 100.9, 100.75, 100.8)]
BOX_BREAK = (100.8, 100.82, 100.55, 100.6)      # closes below the box (100.7), still above the range high 100.5
NEW_HIGH = (100.8, 101.1, 100.78, 101.05)       # closes above the box top 101.0


def kinds(t):
    return [(int(k), int(s)) for k, s in zip(t["kind"], t["side"])] if t else []


class Breakout(unittest.TestCase):
    def test_breakout_target_then_nothing(self):
        t = run(un, [BREAK, UP_TARGET] + BOX + [BOX_BREAK] * 3, **BASE)
        self.assertEqual(kinds(t), [(0, 1)])                          # the breakout worked: no reversal
        self.assertEqual(int(t["reason"][0]), TARGET)
        self.assertAlmostEqual(t["exit"][0], E * 1.005)

    def test_wick_or_close_at_the_level_is_not_a_breakout(self):
        self.assertEqual(run(un, [(100.4, 100.9, 100.3, 100.5)], **BASE), {})   # high beyond, close AT the high

    def test_exits_only_stop_target_or_square_off(self):
        t = run(un, [BREAK] + [(100.9, 101.0, 100.85, 100.95)] * 200, **{**BASE, "tgt_pct": 5.0, "sl_pct": 5.0})
        self.assertEqual(len(t["pts"]), 1)
        self.assertEqual(int(t["reason"][0]), EOD)
        self.assertFalse(bool(t["partial"][0]))

    def test_only_the_first_break_of_the_day_is_a_breakout_trade(self):
        t = run(un, [BREAK, UP_TARGET, (101.2, 101.3, 100.2, 100.3), (100.3, 100.9, 100.2, 100.8)], **BASE)
        self.assertEqual(kinds(t), [(0, 1)])

    def test_first_break_down_is_a_short(self):
        t = run(un, [(99.8, 99.9, 99.1, 99.2)], **BASE)
        self.assertEqual(kinds(t), [(0, -1)])


class DarvasBox(unittest.TestCase):
    def test_box_break_outside_the_range_reverses(self):
        t = run(un, [BREAK] + BOX + [BOX_BREAK], **WIDE)
        self.assertEqual(kinds(t), [(0, 1), (1, -1)])
        self.assertEqual(int(t["reason"][0]), REVERSE)                # the open breakout is closed at the same close
        self.assertAlmostEqual(t["exit"][0], 100.6)
        self.assertAlmostEqual(t["entry"][1], 100.6)                  # above the range high: no need to come back in
        self.assertAlmostEqual(t["stop"][1], 100.6 * 1.003)
        self.assertAlmostEqual(t["target"][1], 100.6 * (1 - 0.006))
        self.assertEqual((int(t["entry_t"][1]), int(t["breakout_t"][1]), int(t["cons_t"][1])), (20, 15, 15))
        self.assertEqual((t["box_high"][1], t["box_low"][1]), (101.0, 100.7))

    def test_no_reversal_before_the_box_is_complete(self):
        t = run(un, [BREAK] + BOX[:3] + [BOX_BREAK], **WIDE)          # bottom not yet confirmed: it just moves lower
        self.assertEqual(kinds(t), [(0, 1)])

    def test_a_higher_high_restarts_the_box(self):
        t = run(un, [BREAK] + BOX[:2] + [NEW_HIGH, BOX_BREAK], **WIDE)
        self.assertEqual(kinds(t), [(0, 1)])

    def test_close_above_the_box_starts_a_new_box(self):
        t = run(un, [BREAK] + BOX + [NEW_HIGH, BOX_BREAK], **WIDE)    # new top 101.1 at bar 20: not complete yet
        self.assertEqual(kinds(t), [(0, 1)])
        box2 = [(101.0, 101.05, 100.9, 101.0), (101.0, 101.05, 100.92, 101.0), (101.0, 101.02, 100.95, 101.0),
                (101.0, 101.0, 100.95, 100.98)]                       # top 101.1 holds; bottom 100.9 holds
        t = run(un, [BREAK] + BOX + [NEW_HIGH] + box2 + [(100.98, 101.0, 100.8, 100.85)], **WIDE)
        self.assertEqual(kinds(t), [(0, 1), (1, -1)])
        self.assertEqual((int(t["cons_t"][1]), t["box_high"][1], t["box_low"][1]), (20, 101.1, 100.9))

    def test_stopped_breakout_still_reverses(self):
        calm = (100.4, 100.5, 100.35, 100.45)                          # lows stay above 100.3
        t = run(un, [BREAK, STOP_INSIDE, calm, calm, calm, (100.4, 100.45, 100.1, 100.2)], **BASE)
        self.assertEqual(kinds(t), [(0, 1), (1, -1)])
        self.assertEqual(int(t["reason"][0]), STOP)
        self.assertAlmostEqual(t["exit"][0], STOP_PX)
        self.assertEqual((int(t["entry_t"][1]), t["box_low"][1]), (20, 100.3))

    def test_short_breakout_reverses_to_a_long(self):
        down = (99.8, 99.9, 99.1, 99.2)                                # short at 99.2; box bottom 99.1
        box = [(99.2, 99.35, 99.15, 99.3), (99.3, 99.4, 99.2, 99.25), (99.25, 99.38, 99.18, 99.3),
               (99.3, 99.35, 99.2, 99.3), (99.3, 99.36, 99.22, 99.3)]   # box top 99.4 (bar 17), held to bar 20
        t = run(un, [down] + box + [(99.3, 99.6, 99.28, 99.5)], **{**BASE, "sl_pct": 2.0})
        self.assertEqual(kinds(t), [(0, -1), (1, 1)])
        self.assertAlmostEqual(t["entry"][1], 99.5)
        self.assertEqual((t["box_high"][1], t["box_low"][1]), (99.4, 99.1))


class Limits(unittest.TestCase):
    def test_one_reversal_a_day(self):
        t = run(un, [BREAK] + BOX + [BOX_BREAK] + BOX + [BOX_BREAK], **{**WIDE, "rev_sl_pct": 5.0, "rev_tgt_pct": 5.0})
        self.assertEqual(kinds(t), [(0, 1), (1, -1)])

    def test_entry_cut_off(self):
        t = run(un, [BREAK] + BOX + [BOX_BREAK], **WIDE, last_entry=20)
        self.assertEqual(kinds(t), [(0, 1)])                            # the reversal (bar 20) is too late
        t = run(un, [BREAK] + BOX + [BOX_BREAK], **WIDE, last_entry=0)
        self.assertEqual(kinds(t), [(0, 1), (1, -1)])                  # 0 = no cut-off


class Valid(unittest.TestCase):
    def test_rules(self):
        self.assertFalse(un.valid(un.default_combo(sl_pct=0)))
        self.assertFalse(un.valid(un.default_combo(rev_sl_pct=0)))
        self.assertFalse(un.valid(un.default_combo(or_min=15, last_entry=10)))   # cut-off inside the range
        self.assertTrue(un.valid(un.default_combo()))


if __name__ == "__main__":
    unittest.main()
