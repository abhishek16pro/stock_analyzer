"""ORB strategy (unified.py): opening range breakout, then a reversal when the breakout fails, on hand-built candles.
Run:  python -m unittest tests.test_unified -v

Opening range (first 15 bars of the test day): 99.5 - 100.5. BREAK (bar 15) closes above 100.5 = the day's first
break -> breakout long at 100.8, stop 0.25% = 100.548. Reversal stop 0.3%, target 0.6%.
Reversal: a close back inside the range starts a consolidation box of `cons_bars` candles; the first close below the
box (long breakout) after it formed -> short at that close.
"""
import unittest

from marketdata.backtest.orb2 import unified as un
from marketdata.backtest.orb2.engine import EOD, REVERSE, STOP, TARGET
from tests.test_orb2 import BREAK, E, run

UP_TARGET = (100.8, 101.4, 100.7, 101.2)        # long target +0.5% = 101.304 hit
STOP_INSIDE = (100.8, 100.85, 100.3, 100.4)     # long stop 100.548 hit, closes back inside the range (below 100.5)
STOP_OUTSIDE = (100.8, 100.85, 100.5, 100.6)    # long stop hit, but closes above the range high
HOLD = (100.8, 100.85, 100.6, 100.7)            # no stop, stays above the range
INSIDE = (100.6, 100.65, 100.3, 100.4)          # closes back inside the range
STOP_PX = 100.8 * (1 - 0.0025)                  # 100.548
BASE = dict(or_min=15, sl_pct=0.25, tgt_pct=0.5, rev_sl_pct=0.3, rev_tgt_pct=0.6)
WIDE = dict(BASE, sl_pct=2.0)                   # the breakout stop (98.784) is never hit
BOX = [INSIDE, (100.4, 100.45, 100.2, 100.3), (100.3, 100.4, 100.25, 100.35)]   # bars 16-18: box 100.2 - 100.65
BOX_BREAK = (100.3, 100.35, 100.0, 100.1)       # closes below the box low 100.2
OUT_AGAIN = (100.4, 100.9, 100.35, 100.8)       # closes back above the range high


def kinds(t):
    return [(int(k), int(s)) for k, s in zip(t["kind"], t["side"])] if t else []


class Breakout(unittest.TestCase):
    def test_breakout_target_then_nothing(self):
        t = run(un, [BREAK, UP_TARGET] + BOX + [BOX_BREAK], **BASE, cons_bars=3)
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


class Consolidation(unittest.TestCase):
    def test_box_break_closes_the_breakout_and_reverses(self):
        t = run(un, [BREAK] + BOX + [BOX_BREAK], **WIDE, cons_bars=3)
        self.assertEqual(kinds(t), [(0, 1), (1, -1)])
        self.assertEqual(int(t["reason"][0]), REVERSE)
        self.assertAlmostEqual(t["exit"][0], 100.1)
        self.assertAlmostEqual(t["entry"][1], 100.1)
        self.assertAlmostEqual(t["stop"][1], 100.1 * 1.003)
        self.assertAlmostEqual(t["target"][1], 100.1 * (1 - 0.006))
        self.assertEqual((int(t["entry_t"][1]), int(t["breakout_t"][1]), int(t["cons_t"][1])), (19, 15, 16))
        self.assertEqual((t["box_high"][1], t["box_low"][1]), (100.65, 100.2))

    def test_no_reversal_while_the_box_is_forming(self):
        t = run(un, [BREAK] + BOX + [BOX_BREAK], **WIDE, cons_bars=4)   # bar 19 is the box's 4th candle
        self.assertEqual(kinds(t), [(0, 1)])
        t = run(un, [BREAK] + BOX + [BOX_BREAK, (100.1, 100.15, 99.9, 99.95)], **WIDE, cons_bars=4)
        self.assertEqual(kinds(t), [(0, 1), (1, -1)])                 # box low now 100.0: 99.95 breaks it
        self.assertEqual(int(t["entry_t"][1]), 20)

    def test_candles_inside_the_box_wait(self):
        calm = (100.3, 100.5, 100.25, 100.45)                          # inside the box: no break either way
        t = run(un, [BREAK] + BOX + [calm] * 5, **WIDE, cons_bars=3)
        self.assertEqual(kinds(t), [(0, 1)])
        t = run(un, [BREAK] + BOX + [calm] * 5 + [BOX_BREAK], **WIDE, cons_bars=3)
        self.assertEqual(kinds(t), [(0, 1), (1, -1)])                 # the box stays 100.2 - 100.65
        self.assertEqual(int(t["entry_t"][1]), 24)

    def test_close_back_beyond_the_range_cancels_the_box(self):
        new_box = [INSIDE, (100.4, 100.45, 100.25, 100.3), (100.3, 100.4, 100.25, 100.35)]   # box 100.25 - 100.65
        t = run(un, [BREAK] + BOX + [OUT_AGAIN, (100.8, 100.85, 100.15, 100.18)], **WIDE, cons_bars=3)
        self.assertEqual(kinds(t), [(0, 1)])          # 100.18 is below the old box, but the box was cancelled
        t = run(un, [BREAK] + BOX + [OUT_AGAIN] + new_box + [(100.3, 100.32, 100.15, 100.2)], **WIDE, cons_bars=3)
        self.assertEqual(kinds(t), [(0, 1), (1, -1)])                 # a new box from the next close inside
        self.assertEqual((int(t["cons_t"][1]), t["box_low"][1]), (20, 100.25))

    def test_stopped_breakout_still_reverses_on_the_box_break(self):
        t = run(un, [BREAK, STOP_INSIDE, (100.4, 100.45, 100.3, 100.35), (100.35, 100.4, 100.3, 100.38),
                     (100.38, 100.4, 100.1, 100.2)], **BASE, cons_bars=3)
        self.assertEqual(kinds(t), [(0, 1), (1, -1)])
        self.assertEqual(int(t["reason"][0]), STOP)
        self.assertAlmostEqual(t["exit"][0], STOP_PX)
        self.assertEqual(int(t["entry_t"][1]), 19)

    def test_short_breakout_reverses_to_a_long(self):
        down = (99.8, 99.9, 99.1, 99.2)                                # short at 99.2
        box = [(99.3, 99.6, 99.25, 99.55), (99.55, 99.7, 99.5, 99.6), (99.6, 99.65, 99.5, 99.55)]   # 99.25 - 99.7
        t = run(un, [down] + box + [(99.55, 99.8, 99.5, 99.75)], **{**BASE, "sl_pct": 2.0}, cons_bars=3)
        self.assertEqual(kinds(t), [(0, -1), (1, 1)])
        self.assertAlmostEqual(t["entry"][1], 99.75)


class Limits(unittest.TestCase):
    def test_one_reversal_a_day(self):
        again = [OUT_AGAIN] + BOX + [BOX_BREAK]
        t = run(un, [BREAK] + BOX + [BOX_BREAK] + again * 2, **{**WIDE, "rev_sl_pct": 5.0, "rev_tgt_pct": 5.0},
                cons_bars=3)
        self.assertEqual(kinds(t), [(0, 1), (1, -1)])

    def test_entry_cut_off(self):
        t = run(un, [BREAK] + BOX + [BOX_BREAK], **WIDE, cons_bars=3, last_entry=19)
        self.assertEqual(kinds(t), [(0, 1)])                            # the reversal (bar 19) is too late
        t = run(un, [BREAK] + BOX + [BOX_BREAK], **WIDE, cons_bars=3, last_entry=0)
        self.assertEqual(kinds(t), [(0, 1), (1, -1)])                  # 0 = no cut-off


class Valid(unittest.TestCase):
    def test_rules(self):
        self.assertFalse(un.valid(un.default_combo(sl_pct=0)))
        self.assertFalse(un.valid(un.default_combo(rev_sl_pct=0)))
        self.assertFalse(un.valid(un.default_combo(cons_bars=0)))
        self.assertFalse(un.valid(un.default_combo(or_min=15, last_entry=10)))   # cut-off inside the range
        self.assertTrue(un.valid(un.default_combo()))


if __name__ == "__main__":
    unittest.main()
