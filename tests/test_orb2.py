"""Hand-built candle tests for ORB v2 fill rules and setups.   Run:  python -m unittest tests.test_orb2 -v

Every test day is preceded by 24 quiet warm-up days (range 1.0 around 100, so ATR = ADR = 1.0).
On the test day the opening range (first 15 bars) is 99.5 - 100.5.
"""
import unittest

import numpy as np

from marketdata.backtest.data import SESSION_BARS, Bars
from marketdata.backtest.orb2 import breakout as bo
from marketdata.backtest.orb2 import combined, features
from marketdata.backtest.orb2 import reversal as rv

WARM = 24


def make_bars(path: list[tuple[float, float, float, float]]) -> Bars:
    """path: (o, h, l, c) for bars 15.. of the test day; later bars stay flat at the last close."""
    D = WARM + 1
    o = np.full((D, SESSION_BARS), 100.0)
    h = np.full((D, SESSION_BARS), 100.5)
    l = np.full((D, SESSION_BARS), 99.5)
    c = np.full((D, SESSION_BARS), 100.0)
    last = 100.0
    for i, (oo, hh, ll, cc) in enumerate(path):
        t = 15 + i
        o[-1, t], h[-1, t], l[-1, t], c[-1, t] = oo, hh, ll, cc
        last = cc
    t_end = 15 + len(path)
    o[-1, t_end:] = h[-1, t_end:] = l[-1, t_end:] = c[-1, t_end:] = last
    v = np.full((D, SESSION_BARS), 1000.0)
    days = np.arange(20000, 20000 + D)
    return Bars("TEST", days, o, h, l, c, v, c.copy())


def run(setup, path, **kw):
    b = make_bars(path)
    f = features.compute(b)
    book = setup.simulate(b, f, [setup.default_combo(**kw)], record=True)
    t = book.trade_table()
    if not t:
        return {}
    m = t["day"] == WARM                      # the test day only
    return {k: v[m] for k, v in t.items()}


BREAK = (100.2, 101.0, 100.1, 100.8)          # closes above 100.5 -> long at 100.8; 0.25% stop -> 100.548
E = 100.8
RISK = E * 0.0025                              # 0.252


class Breakout(unittest.TestCase):
    base = dict(or_min=15, sl_pct=0.25, tgt_pct=0.5, max_trades=1)

    def test_atr_is_one(self):
        f = features.compute(make_bars([]))
        self.assertAlmostEqual(f.atr[-1], 1.0)

    def test_target_hit(self):
        t = run(bo, [BREAK, (100.8, 101.4, 100.7, 101.2)], **self.base)
        self.assertEqual(len(t["pts"]), 1)
        self.assertAlmostEqual(t["entry"][0], E)
        self.assertAlmostEqual(t["stop"][0], E * (1 - 0.0025))
        self.assertAlmostEqual(t["target"][0], E * 1.005)
        self.assertAlmostEqual(t["exit"][0], E * 1.005)
        self.assertAlmostEqual(t["r"][0], 2.0)

    def test_stop_and_target_same_bar_counts_as_stop(self):
        t = run(bo, [BREAK, (100.8, 101.4, 100.5, 101.0)], **self.base)
        self.assertAlmostEqual(t["exit"][0], E - RISK)
        self.assertAlmostEqual(t["r"][0], -1.0)

    def test_gap_through_stop_fills_at_open(self):
        t = run(bo, [BREAK, (100.3, 100.4, 100.2, 100.3)], **self.base)
        self.assertAlmostEqual(t["exit"][0], 100.3)
        self.assertAlmostEqual(t["r"][0], -0.5 / RISK)

    def test_short_side_percentages(self):
        t = run(bo, [(99.8, 99.9, 99.0, 99.2), (99.2, 99.3, 98.6, 98.7)], **self.base)
        self.assertEqual(t["side"][0], -1)
        self.assertAlmostEqual(t["stop"][0], 99.2 * 1.0025)
        self.assertAlmostEqual(t["exit"][0], 99.2 * 0.995)            # target 0.5% below

    def test_stop_does_not_depend_on_atr(self):
        b = make_bars([BREAK])
        b.h[:-1] += 2.0                                               # much wider warm-up days: ATR 3 instead of 1
        b.l[:-1] -= 2.0
        f = features.compute(b)
        self.assertGreater(f.atr[-1], 2.5)
        t = bo.simulate(b, f, [bo.default_combo(**self.base)], record=True).trade_table()
        self.assertAlmostEqual(t["stop"][0], E * (1 - 0.0025))

    def test_wick_entry_and_same_bar_stop(self):
        ok = run(bo, [(100.4, 100.9, 100.3, 100.6)], **{**self.base, "trig": 1, "tgt_pct": 0})
        self.assertAlmostEqual(ok["entry"][0], 100.5)
        self.assertEqual(ok["reason"][0], 3)                         # held to square-off
        bad = run(bo, [(100.4, 100.9, 100.2, 100.6)], **{**self.base, "trig": 1})
        self.assertEqual(bad["reason"][0], 0)
        self.assertAlmostEqual(bad["r"][0], -1.0)

    def test_square_off(self):
        t = run(bo, [BREAK], **{**self.base, "tgt_pct": 0})
        self.assertEqual(t["reason"][0], 3)
        self.assertEqual(t["exit_t"][0], 359)                         # close of the 15:14 bar
        self.assertAlmostEqual(t["pts"][0], 0.0)

    def test_trailing_stop(self):
        path = [BREAK, (100.8, 101.3, 100.8, 101.2), (101.2, 101.2, 101.0, 101.1)]
        t = run(bo, path, **{**self.base, "tgt_pct": 0, "trail_pct": 0.25, "trail_after_pct": 0.25})
        self.assertAlmostEqual(t["exit"][0], 101.3 * (1 - 0.0025))   # 0.25% behind the best price

    def test_partial_then_breakeven(self):
        path = [BREAK, (100.8, 101.1, 100.9, 101.0), (100.9, 100.95, 100.7, 100.75)]
        t = run(bo, path, **{**self.base, "part_pct": 0.25, "part_frac": 0.5, "be": 1})
        self.assertTrue(t["partial"][0])
        self.assertAlmostEqual(t["exit"][0], E)                      # break-even stop
        self.assertAlmostEqual(t["pts"][0], 0.5 * E * 0.0025)        # half booked at +0.25%

    def test_confirmation_close(self):
        t = run(bo, [BREAK, (100.8, 100.9, 100.6, 100.7)], **{**self.base, "confirm": 1, "tgt_pct": 0})
        self.assertAlmostEqual(t["entry"][0], 100.7)                  # entered on the 2nd close above

    def test_pullback_entry(self):
        path = [BREAK, (100.8, 100.85, 100.52, 100.6), (100.6, 100.9, 100.58, 100.85)]
        t = run(bo, path, **{**self.base, "entry": 1, "tgt_pct": 0})
        self.assertAlmostEqual(t["entry"][0], 100.6)                  # touch bar closes back above
        self.assertAlmostEqual(t["stop"][0], 100.6 * (1 - 0.0025))

    def test_max_distance_skips_chasing(self):
        far = (100.2, 101.4, 100.1, 101.3)                            # 0.8% beyond the level
        self.assertEqual(run(bo, [far], **{**self.base, "max_dist_pct": 0.3}), {})
        self.assertEqual(len(run(bo, [far], **{**self.base, "max_dist_pct": 1.0})["pts"]), 1)

    def test_buffer_in_percent(self):
        self.assertEqual(run(bo, [BREAK], **{**self.base, "buf_pct": 0.5}), {})   # needs a close above 101.0025
        self.assertEqual(len(run(bo, [BREAK], **{**self.base, "buf_pct": 0.2})["pts"]), 1)

    def test_no_lookahead_in_features(self):
        b = make_bars([BREAK])
        f1 = features.compute(b)
        b.h[-1, 200:] = 150.0
        b.l[-1, 200:] = 50.0
        f2 = features.compute(b)
        np.testing.assert_array_equal(f1.cmax[:, :200], f2.cmax[:, :200])
        np.testing.assert_array_equal(f1.swing_lo[10][:, :201], f2.swing_lo[10][:, :201])
        self.assertEqual(f1.atr[-1], f2.atr[-1])                     # today's range never feeds today's ATR


REV = [BREAK, (100.8, 100.85, 100.52, 100.6), (100.6, 100.62, 100.3, 100.35)]


class Reversal(unittest.TestCase):
    base = dict(or_min=15, min_move_pct=0.1, rt_tol_pct=0.05, sl_pct=0.5, tgt_pct=1.0, max_trades=1)

    def test_failed_retest_goes_short(self):
        t = run(rv, REV + [(100.35, 100.4, 99.0, 99.1)], **self.base)
        self.assertEqual(t["side"][0], -1)
        self.assertAlmostEqual(t["entry"][0], 100.35)
        self.assertAlmostEqual(t["stop"][0], 100.35 * 1.005)
        self.assertAlmostEqual(t["exit"][0], 100.35 * 0.99)
        self.assertAlmostEqual(t["r"][0], 2.0)

    def test_rejection_candle_rules(self):
        self.assertEqual(len(run(rv, REV, **{**self.base, "reject": 2})["pts"]), 1)
        bullish_fail = REV[:2] + [(100.3, 100.62, 100.28, 100.4)]   # closes inside but up candle
        self.assertEqual(run(rv, bullish_fail, **{**self.base, "reject": 1}), {})

    def test_needs_retest_before_failure(self):
        # no retest: price stays well above the level, then one bar slices straight back inside
        no_touch = [BREAK, (100.8, 100.9, 100.7, 100.8), (100.8, 100.8, 100.3, 100.35)]
        self.assertEqual(run(rv, no_touch, **{**self.base, "rt_tol_pct": 0.0, "min_retests": 1}), {})

    def test_minimum_run_in_percent(self):
        self.assertEqual(run(rv, REV, **{**self.base, "min_move_pct": 0.6}), {})  # ran only 0.5% past 100.5

    def test_two_retests_required(self):
        self.assertEqual(run(rv, REV, **{**self.base, "min_retests": 2}), {})
        two = [BREAK, (100.8, 100.85, 100.52, 100.6), (100.6, 100.8, 100.6, 100.75),
               (100.75, 100.76, 100.53, 100.6), (100.6, 100.62, 100.3, 100.35)]
        self.assertEqual(len(run(rv, two, **{**self.base, "min_retests": 2})["pts"]), 1)

    def test_no_target_held_to_square_off(self):
        t = run(rv, REV, **{**self.base, "tgt_pct": 0})
        self.assertEqual(t["reason"][0], 3)

    def test_confirmation_bar(self):
        t = run(rv, REV + [(100.35, 100.36, 100.2, 100.25)], **{**self.base, "confirm": 1, "tgt_pct": 0})
        self.assertAlmostEqual(t["entry"][0], 100.25)


class Combined(unittest.TestCase):
    def test_one_position_at_a_time(self):
        bt = run(bo, REV, or_min=15, sl_pct=1.0, tgt_pct=0, max_trades=1)           # stop 99.79, held to EOD
        rt = run(rv, REV, or_min=15, min_move_pct=0.1, sl_pct=0.5, tgt_pct=0, max_trades=1)
        m = combined.merge({"breakout": bt, "reversal": rt})
        self.assertEqual(list(m["setup"]), ["breakout"])                   # reversal fired while long was open

        bt2 = run(bo, REV, or_min=15, sl_pct=0.25, tgt_pct=0, max_trades=1)         # stopped on the retest bar
        m2 = combined.merge({"breakout": bt2, "reversal": rt})
        self.assertEqual(list(m2["setup"]), ["breakout", "reversal"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
