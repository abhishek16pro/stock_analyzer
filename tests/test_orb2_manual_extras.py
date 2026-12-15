""""Backtest my settings" / Optimise report extras: results by entry time, the consolidation length test and the automatic
entry cut-off, on hand-built candles (range 99.5-100.5, breakout long at 100.8 on bar 15 = 09:30).
Run:  python -m unittest tests.test_orb2_manual_extras -v
"""
import unittest

import numpy as np

from marketdata.backtest.orb2 import features, manual, optimize as op, unified as un
from marketdata.sessions import NSE
from tests.test_orb2 import BREAK, make_bars, run
from tests.test_unified import BASE, BOX, BOX_BREAK, HOLD, INSIDE, WIDE


class Extras(unittest.TestCase):
    def test_by_entry_time(self):
        b = make_bars([BREAK] + BOX + [BOX_BREAK])                    # 3-candle box broken at 09:34: reversal
        f = features.compute(b)
        t = op.run_trades("orb", b, f, un.default_combo(**WIDE, cons_bars=3), op.SETTINGS["regime"])
        rows = manual._by_entry_time(t, NSE, first_bar=15)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["from"], rows[0]["to"], rows[0]["trades"], rows[0]["reversals"]),
                         ("09:30", "10:00", 2, 1))
        self.assertEqual((rows[0]["by_type"]["breakout"]["trades"], rows[0]["by_type"]["reversal"]["trades"]), (1, 1))

    def test_consolidation_test_changes_only_the_box_length(self):
        b = make_bars([BREAK] + BOX + [BOX_BREAK])                    # broken on the 4th candle after the box start
        f = features.compute(b)
        cfg = un.default_combo(**WIDE, cons_bars=2)
        rows = manual._trigger_test(b, f, cfg, np.ones(len(b.days), bool), op.SETTINGS["regime"], 0.0)
        self.assertEqual([r["trigger"] for r in rows], [2, 3, 5, 10, 15, 20])   # the tested lengths + yours
        self.assertEqual([r["yours"] for r in rows], [True] + [False] * 5)
        self.assertEqual([r["reversal"]["trades"] for r in rows], [1, 1, 0, 0, 0, 0])   # boxes of 2-3 are broken
        self.assertEqual([r["all"]["trades"] for r in rows], [2, 2, 1, 1, 1, 1])


class AutoCutoff(unittest.TestCase):
    """Breakout at 09:30 (first hour: never cut) with a wide stop; it stays above the range until a close back inside
    at 14:15 = a 1-candle box, broken at 14:16 -> reversal short at 100.1 that loses (-1R) or wins (+2R). One test
    day, so the minimum
    trades per hour is lowered to 1."""
    QUIET = [(100.7, 100.75, 100.6, 100.7)] * 283                     # bars 17-299, above the range
    REV_STOP = (100.1, 100.45, 100.05, 100.4)                          # reversal stop 100.4003 hit: -1R
    REV_TARGET = (100.1, 100.15, 99.4, 99.5)                           # reversal target 99.4994 hit: +2R
    CFG = dict(BASE, sl_pct=2.0, cons_bars=1)

    def setUp(self):
        self.old, op.CUTOFF_MIN_TRADES = op.CUTOFF_MIN_TRADES, 1

    def tearDown(self):
        op.CUTOFF_MIN_TRADES = self.old

    def path(self, last):
        return [BREAK, HOLD] + self.QUIET + [INSIDE, BOX_BREAK, last]

    def cut(self, last, days_off=False):
        b = make_bars(self.path(last))
        f = features.compute(b)
        days = np.ones(len(b.days), bool)
        days[-1] = not days_off
        return op.auto_cutoff("orb", b, f, un.default_combo(**self.CFG), days, op.SETTINGS["regime"])

    def test_first_losing_hour_becomes_the_cut_off(self):
        cfg, info, uncut = self.cut(self.REV_STOP)
        self.assertEqual(info["time"], "14:00")
        self.assertEqual((cfg["last_entry"], info["hour_trades"], info["hour_r"], info["trades"], info["r"]),
                         (NSE.index("14:00"), 1, -1.0, 1, -1.0))
        self.assertEqual(len(uncut["day"]), 2)                         # trades without the cut-off, for the report

    def test_no_losing_hour_no_cut_off(self):
        cfg, info, _ = self.cut(self.REV_TARGET)
        self.assertIsNone(info)
        self.assertEqual(cfg["last_entry"], 0)

    def test_only_the_given_days_count(self):
        _, info, _ = self.cut(self.REV_STOP, days_off=True)            # the losing day is not an optimisation day
        self.assertIsNone(info)

    def test_cut_off_removes_later_trades(self):
        self.assertEqual(len(run(un, self.path(self.REV_STOP), **self.CFG)["pts"]), 2)
        self.assertEqual(len(run(un, self.path(self.REV_STOP), **self.CFG, last_entry=NSE.index("14:00"))["pts"]), 1)


if __name__ == "__main__":
    unittest.main()
