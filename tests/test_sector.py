"""Sector studies: trading costs, money statistics, cost deduction in the simulator, ratings and ranking.
Run:  python -m unittest tests.test_sector -v
"""
import unittest

import numpy as np

from marketdata.backtest.orb2 import breakout as bo
from marketdata.backtest.orb2 import costs as cst
from marketdata.backtest.orb2 import features
from marketdata.backtest.orb2 import sector as sec
from tests.test_orb2 import BREAK, E, WARM, make_bars


class Costs(unittest.TestCase):
    def test_defaults_nse(self):
        b = cst.breakdown(cst.clean({}), "NSE")
        it = b["items"]
        self.assertAlmostEqual(it["brokerage"], 0.04)          # min(Rs 20, 0.03% of 1 lakh = Rs 30) x 2 orders
        self.assertAlmostEqual(it["slippage"], 0.04)           # 0.02% per side
        self.assertAlmostEqual(it["gst"], 0.18 * (0.04 + 2 * 0.00297 + 2 * 0.0001), places=5)
        self.assertAlmostEqual(b["round_trip_pct"], sum(it.values()), places=4)
        self.assertAlmostEqual(b["round_trip_rs"], b["round_trip_pct"] / 100 * 100000, places=1)

    def test_percentage_brokerage_below_cap(self):
        c = cst.clean({"capital": 20000})                      # 0.03% of 20k = Rs 6 < Rs 20 cap
        self.assertAlmostEqual(cst.breakdown(c)["items"]["brokerage"], 2 * 6 / 20000 * 100)

    def test_mcx_rates_differ(self):
        c = cst.clean({})
        self.assertNotAlmostEqual(cst.round_trip_pct(c, "NSE"), cst.round_trip_pct(c, "MCX"))

    def test_clean_rejects_out_of_range(self):
        with self.assertRaises(ValueError):
            cst.clean({"slippage_pct": 5})
        with self.assertRaises(ValueError):
            cst.clean({"capital": "lots"})


class CostInSimulator(unittest.TestCase):
    def test_cost_taken_off_every_trade(self):
        b = make_bars([BREAK, (100.8, 101.4, 100.7, 101.2)])  # long at 100.8, target +0.5% hit
        f = features.compute(b)
        combo = bo.default_combo(or_min=15, sl_pct=0.25, tgt_pct=0.5, max_trades=1)
        gross = bo.simulate(b, f, [combo], record=True).trade_table()
        net = bo.simulate(b, f, [combo], record=True, cost_pct=0.1).trade_table()
        g, n = gross["pts"][gross["day"] == WARM][0], net["pts"][net["day"] == WARM][0]
        self.assertAlmostEqual(g, E * 0.005)
        self.assertAlmostEqual(n, g - E * 0.001)


def trades(rets, entry=100.0, start_day=0):
    """Trade table with the given % returns per trade."""
    r = np.array(rets, float)
    return {"pts": r / 100 * entry, "entry": np.full(len(r), entry), "r": r / 0.5,
            "day": np.arange(start_day, start_day + len(r)), "date": np.arange(start_day, start_day + len(r))}


class Money(unittest.TestCase):
    def test_stats(self):
        m = sec.money(trades([1, -0.5, 1, -1]), None, 100000)
        self.assertEqual(m["trades"], 4)
        self.assertAlmostEqual(m["roi_pct"], 0.5)
        self.assertAlmostEqual(m["net_profit"], 500)
        self.assertAlmostEqual(m["win_rate"], 50.0)
        self.assertAlmostEqual(m["profit_factor"], 2 / 1.5, places=2)
        self.assertAlmostEqual(m["max_dd_pct"], 1.0)           # peak 1.5 after trade 3 -> 0.5 after trade 4
        self.assertAlmostEqual(m["ret_dd"], 0.5)

    def test_mask_and_empty(self):
        t = trades([1, 2, -3])
        self.assertEqual(sec.money(t, np.array([True, False, False]), 1000)["roi_pct"], 1.0)
        self.assertEqual(sec.money(None, None, 1000), {"trades": 0})
        self.assertEqual(sec.money(t, np.zeros(3, bool), 1000), {"trades": 0})


def cell(roi, n=20):
    m = {"trades": n, "roi_pct": roi, "win_rate": 50.0, "profit_factor": 1.2, "max_dd_pct": 2.0,
         "ret_dd": roi / 2.0, "net_profit": roi * 1000}
    return {"full": m, "optimisation": m, "verification": m}


class Ranking(unittest.TestCase):
    syms = ["A", "B", "C", "D", "E"]

    def test_rating_counts_only_other_stocks(self):
        res = {"A": cell(-50), "B": cell(1), "C": cell(1), "D": cell(1), "E": cell(-1)}   # own result ignored
        sm = sec.experiment_summary("A", "breakout", res, self.syms)
        self.assertEqual(sm["full"]["profitable"], 3)
        self.assertAlmostEqual(sm["profitable_share"], 0.75)
        self.assertEqual(sm["rating"], "Strong")
        self.assertEqual(sm["in_sample"]["roi_pct"], -50)

    def test_thin_stocks_are_not_profitable(self):
        res = {s: cell(5, n=sec.MIN_TRADES - 1) for s in self.syms}
        sm = sec.experiment_summary("A", "breakout", res, self.syms)
        self.assertEqual(sm["full"]["profitable"], 0)
        self.assertEqual(sm["full"]["too_few_trades"], 4)
        self.assertEqual(sm["rating"], "Weak")

    def test_consistency_beats_one_big_winner(self):
        steady = {s: cell(0.5) for s in self.syms}
        lucky = {"A": cell(80), "B": cell(1), "C": cell(-1), "D": cell(-1), "E": cell(-1)}
        rows = sec.rank({"A": {"validation": {"breakout": steady}}, "B": {"validation": {"breakout": lucky}}}, self.syms)
        self.assertEqual((rows[0]["primary"], rows[0]["rank"]), ("A", 1))
        self.assertGreater(rows[1]["full"]["total_net_profit"], rows[0]["full"]["total_net_profit"])


if __name__ == "__main__":
    unittest.main()
