"""Swing Lab: expiry calendar, feature leakage, execution rules, costs, statistics, registry, model."""
from __future__ import annotations

import unittest
from datetime import date, timedelta

import numpy as np

from marketdata.swing import costs, expiry, features, metrics, ml, registry, simulate, strategy, universe
from marketdata.swing.download import basis_changed
from marketdata.swing.panel import Panel


def weekdays(start: date, n: int) -> list[date]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def synthetic(T: int = 700, N: int = 6, seed: int = 1) -> Panel:
    rng = np.random.default_rng(seed)
    days = weekdays(date(2015, 1, 1), T)
    drift = np.linspace(-0.0005, 0.0015, N)
    r = rng.normal(drift, 0.018, size=(T, N))
    c = 100 * np.exp(np.cumsum(r, axis=0))
    o = c * np.exp(rng.normal(0, 0.004, size=(T, N)))
    h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.008, size=(T, N))))
    l = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.008, size=(T, N))))
    v = rng.integers(2_000_000, 6_000_000, size=(T, N)).astype(float)
    nifty = 10000 * np.exp(np.cumsum(rng.normal(0.0004, 0.01, size=T)))
    idx = {universe.BENCHMARK: (nifty, nifty, nifty, nifty)}
    return Panel(days, [f"NSE:S{j}-EQ" for j in range(N)], o, h, l, c, v, {universe.BENCHMARK: nifty}, idx, {}, {})


class ExpiryTest(unittest.TestCase):
    def test_nominal_weekday_rule(self):
        self.assertEqual(expiry.nominal_expiry(2024, 3), date(2024, 3, 28))     # last Thursday
        self.assertEqual(expiry.nominal_expiry(2025, 8), date(2025, 8, 28))     # still Thursday
        self.assertEqual(expiry.nominal_expiry(2025, 9), date(2025, 9, 30))     # last Tuesday from Sep 2025
        self.assertEqual(expiry.nominal_expiry(2027, 1), date(2027, 1, 26))

    def test_holiday_moves_to_previous_session(self):
        days = [d for d in weekdays(date(2027, 1, 1), 40) if d != date(2027, 1, 26)]   # Republic Day
        self.assertIn(date(2027, 1, 25), expiry.monthly_expiries(days))

    def test_entry_uses_next_month_when_too_close(self):
        days = weekdays(date(2024, 1, 1), 80)
        cal = expiry.ExpiryCalendar(days)
        jan = days.index(date(2024, 1, 25))
        e, last = cal.expiry_for_entry(jan - 2, min_sessions=5)
        self.assertEqual(e, date(2024, 2, 29))
        self.assertEqual(days[last], date(2024, 2, 28))     # held until the session before expiry
        e, last = cal.expiry_for_entry(jan - 10, min_sessions=5)
        self.assertEqual(e, date(2024, 1, 25))


class LeakageTest(unittest.TestCase):
    def test_future_data_never_changes_past_features(self):
        P = synthetic()
        F1 = features.compute(P)
        k = 450
        P2 = synthetic()
        rng = np.random.default_rng(99)
        for a in (P2.o, P2.h, P2.l, P2.c, P2.v):
            a[k + 1:] *= rng.uniform(0.5, 1.5, size=a[k + 1:].shape)
        P2.index[universe.BENCHMARK][k + 1:] *= 1.3
        F2 = features.compute(P2)
        for name in list(F1.f) + list(F1.m):
            a, b = F1[name][:k + 1], F2[name][:k + 1]
            self.assertTrue(np.allclose(a, b, equal_nan=True), f"{name} uses future data")

    def test_candidates_and_scores_are_causal(self):
        P = synthetic()
        k = 500
        P2 = synthetic()
        P2.c[k + 1:] *= 1.4
        P2.h[k + 1:] *= 1.4
        for spec in ({"ranker": "trend_score"}, {"ranker": "momentum"}):
            F1, F2 = features.compute(P), features.compute(P2)
            c1 = strategy.candidates(F1, P.c, {**spec, "min_tv_cr": 0, "min_history": 100})["long"][:k + 1]
            c2 = strategy.candidates(F2, P2.c, {**spec, "min_tv_cr": 0, "min_history": 100})["long"][:k + 1]
            self.assertTrue((c1 == c2).all())
            s1, s2 = strategy.scores(F1, spec)["long"][:k + 1], strategy.scores(F2, spec)["long"][:k + 1]
            self.assertTrue(np.allclose(s1, s2, equal_nan=True))

    def test_weekly_trend_uses_completed_weeks_only(self):
        P = synthetic(T=400, N=2)
        F = features.compute(P)
        wk = F["wk_trend"]
        # the value is constant within a calendar week (it only reads the previous, finished week)
        keys = [d.isocalendar()[:2] for d in P.days]
        for t in range(1, len(keys)):
            if keys[t] == keys[t - 1]:
                self.assertTrue(np.array_equal(wk[t], wk[t - 1], equal_nan=True))


def one_stock(o, h, l, c, start=date(2024, 1, 1)) -> Panel:
    T = len(c)
    days = weekdays(start, T)
    arr = lambda x: np.array(x, float)[:, None]
    n = np.linspace(100, 110, T)
    return Panel(days, ["NSE:X-EQ"], arr(o), arr(h), arr(l), arr(c), np.full((T, 1), 1e6),
                 {universe.BENCHMARK: n}, {universe.BENCHMARK: (n, n, n, n)}, {})


class FakeF:
    """Just what simulate / outcome read."""
    def __init__(self, T, atr=2.0, N=1):
        self.f = {"atr14": np.full((T, N), atr), "spread_est": np.full((T, N), 0.001),
                  "tv_avg20": np.full((T, N), 1e10), "regime": None}
        self.m = {"regime": np.full(T, 4.0)}

    def __getitem__(self, k):
        return self.f[k] if k in self.f and self.f[k] is not None else self.m[k]


class ExecutionTest(unittest.TestCase):
    def run_one(self, o, h, l, c, signal_day=0, **exits):
        P = one_stock(o, h, l, c)
        F = FakeF(len(c))
        cands = {"long": np.zeros((len(c), 1), np.int8)}
        cands["long"][signal_day, 0] = 1
        sc = {"long": np.ones((len(c), 1))}
        ex = {"trail_atr": None, **exits}
        res = simulate.run(P, F, cands, sc, ex, {"capital": 1e6}, costs.CostModel(), 1, len(c))
        return P, F, res

    def test_gap_through_stop_fills_at_open(self):
        # entry at 100 (open of day 1), stop 96 (2 ATR); day 2 opens at 90 -> exit at 90, not 96
        o = [100, 100, 90, 90, 90, 90, 90, 90]
        h = [101, 102, 91, 91, 91, 91, 91, 91]
        l = [99, 99, 89, 89, 89, 89, 89, 89]
        c = [100, 101, 90, 90, 90, 90, 90, 90]
        _, _, res = self.run_one(o, h, l, c)
        t = res.trades[0]
        self.assertEqual(t["reason"], "stop_gap")
        self.assertEqual(t["exit"], 90)
        self.assertEqual(t["qty"], int(t["qty"]))

    def test_intraday_stop_fills_at_stop_and_costs_are_charged(self):
        o = [100, 100, 99, 99, 99, 99]
        h = [101, 101, 100, 100, 100, 100]
        l = [99, 98, 95, 95, 95, 95]
        c = [100, 99, 97, 97, 97, 97]
        _, _, res = self.run_one(o, h, l, c)
        t = res.trades[0]
        self.assertEqual((t["reason"], t["exit"]), ("stop", 96.0))
        self.assertGreater(t["cost_rs"], 0)
        self.assertLess(t["net_rs"], t["gross_rs"])

    def test_expiry_exit_on_session_before_expiry(self):
        # Jan 2024 expiry = Thu 25th: a trade entered on 2 Jan must be out at the close of 24 Jan
        T = 30
        o = [100.0] * T
        h = [100.5] * T
        l = [99.5] * T
        c = [100.0] * T
        P, _, res = self.run_one(o, h, l, c)
        t = res.trades[0]
        self.assertEqual(t["reason"], "expiry")
        self.assertEqual(t["exit_day"], date(2024, 1, 24))
        self.assertEqual(t["expiry"], date(2024, 1, 25))

    def test_outcome_matches_portfolio_simulation(self):
        rng = np.random.default_rng(5)
        T = 40
        c = 100 * np.exp(np.cumsum(rng.normal(0.003, 0.015, T)))
        o = c * (1 + rng.normal(0, 0.003, T))
        h = np.maximum(o, c) * 1.006
        l = np.minimum(o, c) * 0.994
        P, F, res = self.run_one(o, h, l, c, trail_atr=1.5)
        t = res.trades[0]
        cal = expiry.ExpiryCalendar(P.days)
        X = {**simulate.EXIT_DEFAULTS, "trail_atr": 1.5}
        k, net_r, net_pct = ml.outcome(P, F, 0, 0, 1, X, costs.CostModel(), cal, notional=t["notional"])
        self.assertEqual(P.days[k], t["exit_day"])
        self.assertAlmostEqual(net_pct, t["net_pct"], places=2)


class CostTest(unittest.TestCase):
    def test_futures_vs_delivery(self):
        fut, cash = costs.CostModel("futures"), costs.CostModel("cash")
        self.assertGreater(cash.side_pct(True, 5e5, 0), fut.side_pct(True, 5e5, 0) + 0.09)   # STT 0.1% on buys
        self.assertGreater(fut.side_pct(False, 5e5, 0), fut.side_pct(True, 5e5, 0))          # STT on the sell side
        self.assertAlmostEqual(fut.side_pct(True, 5e5, 0.1, stop=True) - fut.side_pct(True, 5e5, 0.1), 0.05)
        half = costs.CostModel("futures", mult=0.5)
        self.assertAlmostEqual(half.side_pct(True, 5e5, 0.03), fut.side_pct(True, 5e5, 0.03) / 2)

    def test_long_futures_pay_carry(self):
        fut = costs.CostModel("futures")
        long_ = fut.trade_cost_rs(1, 100, 1000, 1000, 20, 0.03, 0.03, False)
        short = fut.trade_cost_rs(-1, 100, 1000, 1000, 20, 0.03, 0.03, False)
        self.assertGreater(long_, short)


class MetricsTest(unittest.TestCase):
    def test_clustered_t(self):
        x = np.array([1.0, 1.2, 0.8, 1.1, 0.9, 1.0])
        t, _ = metrics.clustered_t(x, [1, 1, 2, 2, 3, 3])
        self.assertGreater(t, 5)
        t2, _ = metrics.clustered_t(np.array([1.0, -1.0, 1.0, -1.0]), [1, 2, 3, 4])
        self.assertAlmostEqual(t2, 0.0)

    def test_dsr_penalises_many_trials(self):
        rng = np.random.default_rng(3)
        ret = rng.normal(0.0006, 0.01, 2500)
        one = metrics.deflated_sharpe(ret, [])
        many = metrics.deflated_sharpe(ret, list(rng.normal(0, 0.02, 50)))
        self.assertGreater(one["dsr"], many["dsr"])

    def test_series_stats_counts_idle_days(self):
        r = np.zeros(500)
        r[10] = 0.01
        s = metrics.series_stats(r)
        self.assertEqual(s["days"], 500)
        self.assertAlmostEqual(s["total_return_pct"], 1.0, places=6)


class RegistryTest(unittest.TestCase):
    def test_normalise_states_every_assumption_and_hash_is_stable(self):
        spec = {"name": "x", "hypothesis": "y", "strategy": {"ranker": "random"}}
        a, b = registry.normalise(spec), registry.normalise(dict(spec))
        self.assertEqual(registry.spec_hash(a), registry.spec_hash(b))
        for k in ("strategy", "exits", "portfolio", "costs", "periods", "pass_criteria"):
            self.assertIn(k, a)
        self.assertEqual(a["periods"]["holdout_start"], "2025-01-01")
        with self.assertRaises(ValueError):
            registry.normalise({"name": "no hypothesis"})


class DataTest(unittest.TestCase):
    def test_readjustment_detected(self):
        stored = {date(2026, 1, 5): 200.0, date(2026, 1, 6): 202.0}
        epoch = lambda d: int((d - date(1970, 1, 1)).total_seconds()) - 19800
        same = [[epoch(date(2026, 1, 6)), 0, 0, 0, 202.0, 0]]
        split = [[epoch(date(2026, 1, 6)), 0, 0, 0, 101.0, 0]]
        self.assertFalse(basis_changed(stored, same))
        self.assertTrue(basis_changed(stored, split))

    def test_fo_master_parse(self):
        line = ("101126122958872,SBIN 29 Dec 26 FUT,13,750,0.05,,0915-1530|1815-1915:,2026-12-11,1798539300,"
                "NSE:SBIN26DECFUT,10,11,58872,SBIN,3045,-1.0,XX,1,None,0,0.0\n"
                "101127012554746,SBIN 25 Jan 27 FUT,13,700,0.05,,0915-1530|1815-1915:,2026-12-11,1800872100,"
                "NSE:SBIN27JANFUT,10,11,54746,SBIN,3045,-1.0,XX,1,None,0,0.0\n"
                "1,NIFTY FUT,11,65,0.05,,,2026-12-11,1798539300,NSE:NIFTY26DECFUT,10,11,1,NIFTY,1,-1,XX,1,None,0,0\n")
        self.assertEqual(universe.parse_fo_master(line), {"SBIN": 750})


class ModelTest(unittest.TestCase):
    def test_logit_learns_direction(self):
        rng = np.random.default_rng(0)
        X = rng.normal(size=(3000, 3))
        y = (X[:, 0] - 0.5 * X[:, 1] + rng.normal(0, 0.5, 3000) > 0).astype(float)
        w = ml.fit_logit(X, y, l2=1.0)
        self.assertGreater(w[1], 0)
        self.assertLess(w[2], 0)
        self.assertLess(abs(w[3]), 0.3)


if __name__ == "__main__":
    unittest.main()


class BreakTest(unittest.TestCase):
    def test_history_restarts_after_a_data_break(self):
        from marketdata.swing import panel as pn
        c = np.array([[100.0], [101.0], [5100.0], [5150.0], [5200.0]])
        o, h, l, v = c.copy(), c * 1.01, c * 0.99, np.ones_like(c)
        br = pn.apply_breaks(weekdays(date(2020, 1, 1), 5), ["NSE:X-EQ"], o, h, l, c, v)
        self.assertEqual(len(br["NSE:X-EQ"]), 1)
        self.assertTrue(np.isnan(c[:2, 0]).all() and np.isfinite(c[2:, 0]).all())

    def test_genuine_crash_and_gap_rules(self):
        from marketdata.swing import panel as pn
        crash = np.array([100.0, 44.0, 45.0])                 # -56% (YES BANK 2020) is kept
        self.assertEqual(pn.find_breaks(crash), [])
        gap = np.array([100.0] + [np.nan] * 25 + [100.0])     # 25 sessions without candles
        self.assertEqual(len(pn.find_breaks(gap)), 1)


class RotationTest(unittest.TestCase):
    def test_rotation_signals_only_on_expiry_days_and_holds_to_next_expiry(self):
        P = synthetic(T=900, N=6, seed=4)
        F = features.compute(P)
        cal = expiry.ExpiryCalendar(P.days)
        spec = {"setups": ["rotation"], "ranker": "momentum", "min_tv_cr": 0, "min_liq_rank": 0, "min_history": 260}
        codes = strategy.candidates(F, P.c, spec, cal)["long"]
        sig_days = set(np.nonzero(codes.any(axis=1))[0].tolist())
        self.assertTrue(sig_days)
        self.assertTrue(sig_days <= set(cal.exp_idx.tolist()))
        sc = strategy.scores(F, spec)
        res = simulate.run(P, F, {"long": codes}, sc, {"stop_atr": 50, "trail_atr": None}, {"capital": 1e7}, costs.CostModel(),
                           300, P.T, cal)
        for t in res.trades[:20]:
            if t["reason"] == "expiry":
                self.assertEqual(P.days.index(t["exit_day"]) + 1, P.days.index(t["expiry"]))   # out the session before

    def test_tiered_spread(self):
        sp = costs.tiered_spread(np.array([600e7, 150e7, 30e7, 1e7]), np.array([1000.0, 1000.0, 1000.0, 20.0]))
        self.assertTrue(np.allclose(sp * 100, [0.03, 0.05, 0.10, 0.25]))   # last: tick 0.05 on Rs 20 = 0.25%


def flat_panel(T: int, N: int, start=date(2024, 1, 1)) -> Panel:
    days = weekdays(start, T)
    x = np.full((T, N), 100.0)
    n = np.linspace(100, 110, T)
    return Panel(days, [f"NSE:S{k}-EQ" for k in range(N)], x, x + 0.5, x - 0.5, x.copy(), np.full((T, N), 1e6),
                 {universe.BENCHMARK: n}, {universe.BENCHMARK: (n, n, n, n)}, {})


class CashAndRetainTest(unittest.TestCase):
    def test_idle_cash_interest_compounds_daily(self):
        T = 60
        P, F = flat_panel(T, 1), FakeF(T)
        none = {"long": np.zeros((T, 1), np.int8)}
        res = simulate.run(P, F, none, {"long": np.ones((T, 1))}, {}, {"capital": 1e6, "cash_yield_pct_year": 6.5},
                           costs.CostModel(), 1, T)
        self.assertAlmostEqual(res.equity[-1], 1e6 * (1 + 0.065 / 250) ** (T - 1), places=4)
        off = simulate.run(P, F, none, {"long": np.ones((T, 1))}, {}, {"capital": 1e6}, costs.CostModel(), 1, T)
        self.assertEqual(off.equity[-1], 1e6)                       # default: off, frozen specs unchanged

    def test_futures_margin_is_not_credited(self):
        T = 15
        P, F = flat_panel(T, 1), FakeF(T)
        cands = {"long": np.zeros((T, 1), np.int8)}
        cands["long"][0, 0] = 1
        pf = {"capital": 1e6, "risk_pct": 100, "max_position_pct": 100, "cash_yield_pct_year": 10.0}
        res = simulate.run(P, F, cands, {"long": np.ones((T, 1))}, {"trail_atr": None}, pf, costs.CostModel(), 1, T)
        # day 1: nothing held at the previous close -> full credit; later days: ~100% notional, 20% of it is margin
        first = 1e6 * 0.10 / 250
        self.assertAlmostEqual(res.counts["interest_rs"] / (T - 1), first * (1 + 0.8 * (T - 2)) / (T - 1), delta=first * 0.05)

    def test_retained_names_are_kept_and_dropped_names_sold(self):
        T = 70                                                   # 1 Jan .. early Apr 2024
        P, F = flat_panel(T, 2), FakeF(T, N=2)
        cal = expiry.ExpiryCalendar(P.days)
        jan, feb = P.days.index(date(2024, 1, 25)), P.days.index(date(2024, 2, 29))
        codes = np.zeros((T, 2), np.int8)
        codes[jan, :] = 3                                        # both names in January's top set
        codes[feb, 0] = 3                                        # only S0 in February's and March's
        codes[P.days.index(date(2024, 3, 28)), 0] = 3
        ex = {"stop_atr": 3.0, "trail_atr": None, "rotation_retain": True}
        res = simulate.run(P, F, {"long": codes}, {"long": np.ones((T, 2))}, ex, {"capital": 1e6},
                           costs.CostModel("cash"), 1, T, cal)
        by = {t["symbol"]: t for t in res.trades}
        self.assertEqual(len(res.trades), 2)
        self.assertEqual((by["NSE:S1-EQ"]["reason"], by["NSE:S1-EQ"]["exit_day"]), ("rotate_out", P.days[feb + 1]))
        self.assertEqual((by["NSE:S0-EQ"]["reason"], by["NSE:S0-EQ"]["exit_day"]), ("period_end", P.days[T - 1]))
        self.assertEqual((res.counts["retained"], res.counts["rotated_out"]), (2, 1))
        with self.assertRaises(ValueError):
            simulate.run(P, F, {"long": codes}, {"long": np.ones((T, 2))}, ex, {"capital": 1e6},
                         costs.CostModel("futures"), 1, T, cal)


def _zip(name: str, text: str) -> bytes:
    import io as _io
    import zipfile as _zf
    buf = _io.BytesIO()
    with _zf.ZipFile(buf, "w") as z:
        z.writestr(name, text)
    return buf.getvalue()


class MembershipTest(unittest.TestCase):
    def test_parse_old_and_udiff_bhavcopies_keep_near_month_stock_futures(self):
        from marketdata.swing import membership as mb
        old = ("INSTRUMENT,SYMBOL,EXPIRY_DT,STRIKE_PR,OPTION_TYP,OPEN,HIGH,LOW,CLOSE,SETTLE_PR,CONTRACTS,VAL_INLAKH,"
               "OPEN_INT,CHG_IN_OI,TIMESTAMP,\n"
               "FUTIDX,NIFTY,25-Jan-2012,0,XX,1,1,1,4700,1,1,10,1,1,02-JAN-2012,\n"
               "FUTSTK,ACC,23-Feb-2012,0,XX,1,1,1,1100,1,1,5,1,1,02-JAN-2012,\n"
               "FUTSTK,ACC,25-Jan-2012,0,XX,1,1,1,1090,1,1,50,1,1,02-JAN-2012,\n"
               "OPTSTK,SBIN,25-Jan-2012,1800,CE,1,1,1,20,1,1,5,1,1,02-JAN-2012,\n")
        got = mb.parse_bhav(_zip("fo02JAN2012bhav.csv", old))
        self.assertEqual(got, {"ACC": (1090.0, 50e5)})                  # near month; index futures, options out
        new = ("TradDt,BizDt,Sgmt,Src,FinInstrmTp,FinInstrmId,ISIN,TckrSymb,SctySrs,XpryDt,FininstrmActlXpryDt,"
               "StrkPric,OptnTp,FinInstrmNm,OpnPric,HghPric,LwPric,ClsPric,LastPric,PrvsClsgPric,UndrlygPric,"
               "SttlmPric,OpnIntrst,ChngInOpnIntrst,TtlTradgVol,TtlTrfVal,TtlNbOfTxsExctd,SsnId,NewBrdLotQty,Rmks,"
               "Rsvd1,Rsvd2,Rsvd3,Rsvd4\n"
               "2025-01-03,2025-01-03,FO,NSE,STF,1,,LICHSGFIN,,2025-02-27,2025-02-27,,,X,1,1,1,616.7,1,1,1,1,1,1,1,"
               "1000,1,F1,1000,,,,,\n"
               "2025-01-03,2025-01-03,FO,NSE,STF,2,,LICHSGFIN,,2025-01-30,2025-01-30,,,X,1,1,1,612.0,1,1,1,1,1,1,1,"
               "5000,1,F1,1000,,,,,\n"
               "2025-01-03,2025-01-03,FO,NSE,IDF,3,,NIFTY,,2025-01-30,2025-01-30,,,X,1,1,1,24000,1,1,1,1,1,1,1,"
               "9,1,F1,75,,,,,\n")
        self.assertEqual(mb.parse_bhav(_zip("x.csv", new)), {"LICHSGFIN": (612.0, 5000.0)})

    def test_renames_are_followed_only_after_the_day_seen(self):
        from marketdata.swing import membership as mb
        ch = [(date(2020, 1, 1), "A", "B"), (date(2022, 1, 1), "B", "C")]
        self.assertEqual(mb.current_symbol("A", date(2019, 6, 1), ch), "C")
        self.assertEqual(mb.current_symbol("B", date(2021, 6, 1), ch), "C")
        self.assertEqual(mb.current_symbol("C", date(2023, 6, 1), ch), "C")
        self.assertEqual(mb.current_symbol("A", date(2021, 6, 1), ch), "A")   # an old ticker reused later stays

    def test_cycles_start_the_session_after_each_expiry(self):
        from marketdata.swing import membership as mb
        days = weekdays(date(2024, 1, 1), 70)
        cyc = mb.cycles(days, date(2024, 1, 1))
        self.assertEqual(cyc[0], (date(2024, 1, 26), date(2024, 2, 29)))
        self.assertEqual(cyc[1], (date(2024, 3, 1), date(2024, 3, 28)))

    def test_member_mask_limits_candidates_ranks_and_breadth(self):
        P = synthetic(T=700, N=6, seed=3)
        F0 = features.compute(P)
        P.member = np.ones((P.T, 6), bool)
        P.member[:, 5] = False                                   # stock 5 never in F&O
        P.member[400:, 4] = False                                # stock 4 dropped on day 400
        F = features.compute(P)
        spec = {"min_tv_cr": 0, "min_liq_rank": 0, "min_history": 100}
        el = strategy.eligible(F, P.c, strategy.merged(spec))
        self.assertFalse(el[:, 5].any())
        self.assertFalse(el[399:, 4].any())                      # signal on 399 enters on 400: not allowed
        self.assertTrue(np.isnan(F["liq_rank"][:, 5]).all())
        self.assertNotIn("member", F0.f)                         # "current" panels are unchanged
