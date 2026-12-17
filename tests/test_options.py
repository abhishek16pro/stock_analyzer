"""Options Lab: bhavcopy parsing, costs, option fills on daily bars, causality of the setups."""
from __future__ import annotations

import io
import unittest
import zipfile
from datetime import date

import numpy as np

from marketdata.options import bhav, fyers_fno, metrics, optdata, signals
from marketdata.options.costs import OptionCosts
from marketdata.options.simulate import SimSpec, bs_delta, bs_price, implied_vol, run
from marketdata.swing import features as sf
from marketdata.swing.panel import Panel
from tests.test_swing import synthetic, weekdays


def _zip(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("bhav.csv", text)
    return buf.getvalue()


OLD = """INSTRUMENT,SYMBOL,EXPIRY_DT,STRIKE_PR,OPTION_TYP,OPEN,HIGH,LOW,CLOSE,SETTLE_PR,CONTRACTS,VAL_INLAKH,OPEN_INT,CHG_IN_OI,TIMESTAMP,
FUTSTK,ACC,26-Mar-2020,0,XX,1300,1310,1290,1300,1300,100,650,0,0,03-MAR-2020,
FUTSTK,ACC,30-Apr-2020,0,XX,1305,1315,1295,1305,1305,10,65,0,0,03-MAR-2020,
OPTSTK,ACC,26-Mar-2020,1300,CE,40,45,35,42,41,20,0,1000,0,03-MAR-2020,
OPTSTK,ACC,26-Mar-2020,1320,CE,0,0,0,30,31,0,0,500,0,03-MAR-2020,
OPTSTK,ACC,26-Mar-2020,1340,CE,0,0,0,20,21,0,0,0,0,03-MAR-2020,
OPTSTK,ACC,26-Mar-2020,2000,CE,1,1,1,1,1,5,0,10,0,03-MAR-2020,
OPTSTK,ACC,28-May-2020,1300,CE,80,80,80,80,80,1,0,10,0,03-MAR-2020,
OPTIDX,NIFTY,26-Mar-2020,11000,CE,10,10,10,10,10,9,0,9,0,03-MAR-2020,
"""

NEW_HEAD = ("TradDt,BizDt,Sgmt,Src,FinInstrmTp,FinInstrmId,ISIN,TckrSymb,SctySrs,XpryDt,FininstrmActlXpryDt,StrkPric,OptnTp,"
            "FinInstrmNm,OpnPric,HghPric,LwPric,ClsPric,LastPric,PrvsClsgPric,UndrlygPric,SttlmPric,OpnIntrst,"
            "ChngInOpnIntrst,TtlTradgVol,TtlTrfVal,TtlNbOfTxsExctd,SsnId,NewBrdLotQty,Rmks,Rsvd1,Rsvd2,Rsvd3,Rsvd4\n")


def _new_row(tp, sym, exp, strike, ot, o, h, l, c, und, oi, vol, lot):
    return (f"2026-12-15,2026-12-15,FO,NSE,{tp},1,,{sym},,{exp},{exp},{strike},{ot},X,{o},{h},{l},{c},{c},{c},{und},{c},"
            f"{oi},0,{vol},0,0,F1,{lot},,,,,\n")


class BhavParseTest(unittest.TestCase):
    def test_old_format(self):
        opt, und = bhav.parse(_zip(OLD), date(2020, 3, 3))
        self.assertEqual(len(und), 1)
        sym, fexp, fclose, spot, src, lot, lot_src = und[0]
        self.assertEqual((sym, fexp, fclose, src, lot_src), ("ACC", date(2020, 3, 26), 1300.0, "fut_carry", "inferred"))
        self.assertAlmostEqual(lot, 500)                         # 650 lakh / (100 contracts x 1300)
        self.assertLess(spot, fclose)                            # carry removed
        strikes = sorted((r[1], r[2]) for r in opt)
        # 1340 has neither trades nor OI, 2000 is outside the band; the far (3rd) expiry is kept only within 2 nearest
        self.assertEqual(strikes, [(date(2020, 3, 26), 1300.0), (date(2020, 3, 26), 1320.0), (date(2020, 5, 28), 1300.0)])
        row = next(r for r in opt if r[2] == 1300.0 and r[1] == date(2020, 3, 26))
        self.assertEqual(row[9], 20)                             # contracts
        self.assertEqual(row[10], 1000)                          # OI

    def test_udiff_format_uses_underlying_and_lot(self):
        text = NEW_HEAD + _new_row("STF", "ABC", "2026-12-29", "", "", 100, 101, 99, 100.5, 100.0, 0, 50, 1200)
        text += _new_row("STO", "ABC", "2026-12-29", "100.00", "CE", 3, 4, 2, 3.5, 100.0, 5000, 7, 1200)
        text += _new_row("STO", "ABC", "2027-01-25", "100.00", "PE", 0, 0, 0, 4, 100.0, 0, 0, 1200)
        text += _new_row("STO", "ABC", "2027-02-23", "100.00", "CE", 5, 5, 5, 5, 100.0, 10, 1, 1200)
        opt, und = bhav.parse(_zip(text), date(2026, 12, 15))
        self.assertEqual(und[0][3:7], (100.0, "bhav", 1200, "bhav"))
        self.assertEqual([(r[1], r[3]) for r in opt], [(date(2026, 12, 29), "CE"), (date(2027, 2, 23), "CE")])
        self.assertEqual(opt[0][9], 7)


class CostsTest(unittest.TestCase):
    def test_charges_follow_the_rate_schedule(self):
        c = OptionCosts()
        old = c.charges(100_000, 110_000, date(2023, 5, 2), date(2023, 5, 5))
        new = c.charges(100_000, 110_000, date(2025, 5, 2), date(2025, 5, 5))
        # 2023: STT 0.0625% of sell, exchange 0.05%; 2025: STT 0.1%, exchange 0.03503%
        exch_old, exch_new = 210_000 * 0.0005, 210_000 * 0.0003503
        exp_old = 40 + exch_old + 0.21 + 110_000 * 0.000625 + 3 + 0.18 * (40 + exch_old + 0.21)
        exp_new = 40 + exch_new + 0.21 + 110_000 * 0.001 + 3 + 0.18 * (40 + exch_new + 0.21)
        self.assertAlmostEqual(old, exp_old, places=6)
        self.assertAlmostEqual(new, exp_new, places=6)

    def test_slippage_tiers(self):
        c = OptionCosts()
        self.assertLess(c.fill_slip(5000), c.fill_slip(100))
        self.assertAlmostEqual(c.fill_slip(5000), (1.6 / 2 + 0.25) / 100)
        self.assertAlmostEqual(OptionCosts(slippage_mult=2).fill_slip(5000), 2 * c.fill_slip(5000))


class BlackScholesTest(unittest.TestCase):
    def test_iv_round_trip_and_parity(self):
        s, k, t, v = 100.0, 105.0, 20 / 365, 0.35
        c, p = bs_price(s, k, t, v, True), bs_price(s, k, t, v, False)
        self.assertAlmostEqual(implied_vol(c, s, k, t, True), v, places=3)
        self.assertAlmostEqual(c - p, s - k * np.exp(-0.065 * t), places=6)
        self.assertTrue(0 < bs_delta(s, k, t, v) < 0.5)


class SimTest(unittest.TestCase):
    """One stock, three strikes of one expiry; the 100 CE path is set per test."""

    T = 20

    def make(self, bars, und_close=None, ncontracts=500, spot=100.0):
        days = weekdays(date(2024, 1, 1), self.T)
        expiry = days[15]
        c = np.full((self.T, 1), 100.0) if und_close is None else np.array(und_close, float).reshape(-1, 1)
        p = Panel(days, ["NSE:X-EQ"], c.copy(), c * 1.01, c * 0.99, c, np.full((self.T, 1), 1e6), {}, {}, {}, {})
        F = sf.Features(f={}, m={"regime": np.full(self.T, 2.0)})
        d = signals.Data(p, F, ["Test"])
        rows = []
        for t, dy in enumerate(days[:16]):
            for k in (95.0, 105.0):
                rows.append((dy, k, 5.0, 5.0, 5.0, 5.0, 100))
            o, h, l, cl, n = bars.get(t, (5.0, 5.2, 4.8, 5.0, ncontracts))
            rows.append((dy, 100.0, o, h, l, cl, n))
        book = optdata.from_arrays("CE", ["NSE:X-EQ"], [0] * len(rows), [r[0].toordinal() for r in rows],
                                   [expiry.toordinal()] * len(rows), [r[1] for r in rows], [r[2] for r in rows],
                                   [r[3] for r in rows], [r[4] for r in rows], [r[5] for r in rows],
                                   [r[5] for r in rows], [r[6] for r in rows])
        und = optdata.Underlying(days, {"NSE:X-EQ": np.full(self.T, spot)}, {"NSE:X-EQ": np.full(self.T, 100)})
        mask = np.zeros((self.T, 1), bool)
        mask[0, 0] = True
        stop = p.c - 3.0
        return d, book, und, mask, np.zeros((self.T, 1)), stop, days

    def sim(self, bars, und_close=None, costs=OptionCosts(slippage_mult=0), **spec):
        d, book, und, mask, score, stop, days = self.make(bars, und_close)
        base = dict(prem_stop_pct=None, prem_target_pct=None, und_stop=False, und_target_r=None, max_hold=50,
                    capital=1e6, alloc_pct=5)
        res = run(d, book, und, mask, score, stop, SimSpec(**{**base, **spec}), costs, days[0], days[-1])
        return res, days

    def test_stop_before_target_in_one_bar(self):
        res, days = self.sim({1: (5.0, 8.0, 2.0, 6.0, 500)}, prem_stop_pct=40, prem_target_pct=50)
        t = res.trades[0]
        self.assertEqual(t["reason"], "premium_stop")
        self.assertAlmostEqual(t["exit_px"], 3.0)
        self.assertEqual(t["entry_day"], days[1])

    def test_gap_through_stop_fills_at_open(self):
        res, days = self.sim({1: (5.0, 5.0, 5.0, 5.0, 500), 2: (2.0, 2.5, 1.8, 2.2, 500)}, prem_stop_pct=40)
        t = res.trades[0]
        self.assertEqual((t["reason"], t["exit_day"]), ("premium_stop", days[2]))
        self.assertAlmostEqual(t["exit_px"], 2.0)

    def test_time_exit_at_close(self):
        res, days = self.sim({1: (5.0, 5.0, 5.0, 5.0, 500), 3: (6.0, 7.0, 6.0, 6.5, 500)}, max_hold=3)
        t = res.trades[0]
        self.assertEqual((t["reason"], t["exit_day"], t["sessions"]), ("time", days[3], 3))
        self.assertAlmostEqual(t["exit_px"], 6.5)

    def test_forced_exit_the_session_before_expiry(self):
        res, days = self.sim({})
        t = res.trades[0]
        self.assertEqual((t["reason"], t["exit_day"]), ("expiry_exit", days[14]))   # expiry is days[15]

    def test_no_trade_at_next_open_is_counted(self):
        res, _ = self.sim({1: (0.0, 0.0, 0.0, 5.0, 0)})
        self.assertEqual((res.funnel["no_fill"], res.funnel["traded"]), (1, 0))

    def test_illiquid_signal_day_is_skipped(self):
        res, _ = self.sim({0: (5.0, 5.0, 5.0, 5.0, 10)})
        self.assertEqual((res.funnel["illiquid"], res.funnel["traded"]), (1, 0))

    def test_underlying_stop_exits_next_open(self):
        close = [100.0] * self.T
        close[2] = 95.0                                       # stop = 100 - 3 at signal day
        res, days = self.sim({3: (4.0, 4.5, 3.5, 4.2, 500)}, und_close=close, und_stop=True)
        t = res.trades[0]
        self.assertEqual((t["reason"], t["exit_day"]), ("und_stop@open", days[3]))
        self.assertAlmostEqual(t["exit_px"], 4.0)

    def test_net_and_daily_marks_agree(self):
        res, _ = self.sim({1: (5.0, 5.5, 4.9, 5.3, 500), 2: (5.3, 6.0, 5.2, 5.8, 500)}, max_hold=2, costs=OptionCosts())
        t = res.trades[0]
        self.assertAlmostEqual(res.daily.sum(), t["net_rs"], places=2)
        self.assertLess(t["net_rs"], (5.8 - 5.0) * t["lots"] * t["lot_size"])   # spread + charges paid

    def test_atm_and_offsets(self):
        for contract, strike in (("atm", 100.0), ("otm1", 105.0), ("itm1", 95.0)):
            res, _ = self.sim({}, contract=contract)
            self.assertEqual(res.trades[0]["strike"], strike, contract)
        res, _ = self.sim({}, contract="otm2")
        self.assertEqual(res.funnel["no_strike"], 1)


class CausalityTest(unittest.TestCase):
    def test_future_data_never_changes_past_signals(self):
        p = synthetic(T=700, N=8, seed=3)
        k = 600
        q = synthetic(T=700, N=8, seed=3)
        rng = np.random.default_rng(9)
        for a in (q.o, q.h, q.l, q.c, q.v):
            a[k:] *= rng.uniform(0.7, 1.3, size=a[k:].shape)
        q.h[k:] = np.maximum.reduce([q.o[k:], q.c[k:], q.h[k:]])
        q.l[k:] = np.minimum.reduce([q.o[k:], q.c[k:], q.l[k:]])
        sec = {s: ("A" if i % 2 else "B") for i, s in enumerate(p.symbols)}
        dp, dq = signals.build(p, sec), signals.build(q, sec)
        common = dict(signals.DEFAULT_PARAMS["common"], min_tv_cr=0.0, min_liq_rank=0.0)
        fired = 0
        for s in signals.STRATEGIES:
            params = dict(signals.DEFAULT_PARAMS[s])
            if s == "rel_strength":
                params.update(min_sector_rank=0.0, min_rs_rank=0.5)
            mp, sp_, stp = signals.signals(dp, s, params, common)
            mq, sq, stq = signals.signals(dq, s, params, common)
            np.testing.assert_array_equal(mp[:k], mq[:k], err_msg=s)
            np.testing.assert_allclose(sp_[:k], sq[:k], err_msg=s)
            np.testing.assert_allclose(stp[:k], stq[:k], err_msg=s, equal_nan=True)
            fired += int(mp[:k].sum())
        self.assertGreater(fired, 0)


class MetricsTest(unittest.TestCase):
    def test_clustered_t_and_score_need_enough_trades(self):
        tr = [{"entry_day": date(2024, 1, 1 + i % 20), "ret_pct": 1.0 + (i % 3), "net_rs": 1.0, "gross_rs": 1.0,
               "cost_rs": 0.0, "sessions": 2, "und_ret_pct": 0.5, "iv": None, "delta": None} for i in range(40)]
        t, ci = metrics._clustered(tr)
        self.assertGreater(t, 2)
        self.assertLess(ci[0], ci[1])
        self.assertEqual(metrics.score({"trades": {"trades": 10, "t_clustered": 5}}), -99.0)


class _FakeFyers:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def fno_historical_data(self, data):
        self.calls.append(data)
        return self.responses.pop(0)

    def history_underlying_symbols(self, data):
        self.calls.append(data)
        return {"s": "ok", "data": {"contracts": {"options": ["NSE:ASHOKLEY20MAR72.5CE", "NSE:ASHOKLEY20MAR75PE"]}}}


class FyersExpiredTest(unittest.TestCase):
    def test_symbol_format(self):
        self.assertEqual(fyers_fno.fy_symbol("RELIANCE", date(2025, 12, 30), 1560.0, "CE"), "NSE:RELIANCE25DEC1560CE")
        self.assertEqual(fyers_fno.fy_symbol("ASHOKLEY", date(2020, 3, 26), 72.5, "PE"), "NSE:ASHOKLEY20MAR72.5PE")
        self.assertEqual(fyers_fno.fy_symbol("M&M", date(2020, 3, 26), 500, "CE"), "NSE:M&M20MAR500CE")

    def test_ticker_of_the_day_follows_renames_backwards(self):
        tk = fyers_fno.Tickers([(date(2023, 6, 1), "L&TFH", "LTF"), (date(2024, 1, 1), "OLD", "MID"),
                                (date(2025, 1, 1), "MID", "NEW")])
        self.assertEqual(tk.on("NSE:LTF-EQ", date(2021, 10, 1)), "L&TFH")
        self.assertEqual(tk.on("NSE:LTF-EQ", date(2023, 7, 1)), "LTF")
        self.assertEqual(tk.on("NSE:NEW-EQ", date(2023, 1, 1)), "OLD")
        self.assertEqual(tk.on("NSE:NEW-EQ", date(2024, 6, 1)), "MID")

    def test_bars_read_columns_by_name_and_handle_no_data(self):
        f = _FakeFyers([
            {"s": "ok", "columns": ["timestamp", "open", "high", "low", "close", "volume", "open_interest"],
             "candles": [[1700000000, 1, 2, 0.5, 1.5, 100, 7]]},
            {"s": "no_data", "candles": []},
            {"s": "ok", "candles": []},
        ])
        c = fyers_fno.Client(f)
        st, rows, _ = c.bars("NSE:X25DEC100CE", "1D", date(2025, 12, 1), date(2025, 12, 5))
        self.assertEqual(st, "ok")
        self.assertEqual(rows[0][:7], (1700000000, 1, 2, 0.5, 1.5, 100, 7))
        self.assertIsNone(rows[0][7])                       # no IV column -> None
        self.assertEqual(f.calls[0]["include_greeks"], "1")
        self.assertEqual(c.bars("NSE:X25DEC100CE", "1D", date(2025, 12, 1), date(2025, 12, 5))[0], "no_data")
        self.assertEqual(c.bars("NSE:X25DECFUT", "1D", date(2025, 12, 1), date(2025, 12, 5))[0], "no_data")
        self.assertNotIn("include_greeks", f.calls[2])      # futures: no Greeks requested

    def test_contract_list_parsed_by_strike(self):
        c = fyers_fno.Client(_FakeFyers([]))
        m = c.contracts("ASHOKLEY", date(2020, 3, 26))
        self.assertEqual(m[(72.5, "CE")], "NSE:ASHOKLEY20MAR72.5CE")
        self.assertEqual(m[(75.0, "PE")], "NSE:ASHOKLEY20MAR75PE")

    def test_second_rate_limit_error_stops(self):
        import unittest.mock as um
        c = fyers_fno.Client(_FakeFyers([{"s": "error", "code": 429}] * 3))
        with um.patch.object(fyers_fno.time, "sleep"), self.assertRaises(RuntimeError):
            c.bars("NSE:X25DEC100CE", "1D", date(2025, 12, 1), date(2025, 12, 5))


if __name__ == "__main__":
    unittest.main()
