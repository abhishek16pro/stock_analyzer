"""MCX commodities: roll plan, contract names, MCX trading day, master parsing, manual form (no database needed)."""
import unittest
from datetime import date, datetime, timedelta, timezone

import numpy as np

from marketdata import commodities as cm
from marketdata.backtest import data
from marketdata.backtest.orb2 import manual
from marketdata.instruments import parse_master
from marketdata.sessions import MCX, NSE, session_for

GOLD = cm.COMMODITIES["GOLD"]


def weekdays(a: date, z: date) -> list[date]:
    out, d = [], a
    while d <= z:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


class SessionTests(unittest.TestCase):
    def test_session_for(self):
        self.assertIs(session_for("MCX:GOLD-CONT"), MCX)
        self.assertIs(session_for("NSE:INFY-EQ"), NSE)

    def test_mcx_times(self):
        self.assertEqual(MCX.index("09:00"), 0)
        self.assertEqual(MCX.time(MCX.square_off), "23:15")
        self.assertEqual(MCX.index("18:30"), 570)
        self.assertEqual(NSE.time(NSE.square_off), "15:15")


class RollPlanTests(unittest.TestCase):
    """GOLD around the 5 Feb 2026 expiry: FEB is near-month (C1), APR next (C2).
    Volume moves to APR from 29 Jan, so the series rolls to C2 on 30 Jan. After FEB expires, Fyers' near-month
    series (C1) becomes APR and C2 becomes JUN: the plan must go back to C1 on 6 Feb without a second roll."""

    def setUp(self):
        self.days = weekdays(date(2026, 1, 26), date(2026, 2, 11))
        s1, s2 = {}, {}
        for d in self.days:
            if d <= date(2026, 2, 5):                      # C1 = FEB, C2 = APR
                feb_vol = 9000 if d < date(2026, 1, 29) else 400
                s1[d] = (feb_vol, 100.0 + d.day)
                s2[d] = (1000 if d < date(2026, 1, 29) else 8000, 110.0 + d.day)
            else:                                          # C1 = APR, C2 = JUN
                s1[d] = (8000, 110.0 + d.day)
                s2[d] = (300, 120.0 + d.day)
        self.s1, self.s2 = s1, s2
        self.plan = {r["day"]: r for r in cm.plan_rolls(GOLD, self.days, s1, s2)}

    def test_roll_then_expiry(self):
        events = {d: r["event"] for d, r in self.plan.items() if r["event"]}
        self.assertEqual(events, {date(2026, 1, 30): "roll", date(2026, 2, 6): "expiry"})
        self.assertEqual(self.plan[date(2026, 1, 29)]["label"], "C1")
        self.assertEqual(self.plan[date(2026, 2, 3)]["label"], "C2")
        self.assertEqual(self.plan[date(2026, 2, 9)]["label"], "C1")

    def test_contract_names_follow_the_calendar(self):
        self.assertEqual(self.plan[date(2026, 1, 27)]["contract"], "MCX:GOLD26FEBFUT")
        self.assertEqual(self.plan[date(2026, 2, 2)]["contract"], "MCX:GOLD26APRFUT")
        self.assertEqual(self.plan[date(2026, 2, 10)]["contract"], "MCX:GOLD26APRFUT")   # same contract after expiry

    def test_prev_close_is_same_contract(self):
        roll = self.plan[date(2026, 1, 30)]
        self.assertEqual(roll["prev_close"], self.s2[date(2026, 1, 29)][1])            # APR's own close
        exp = self.plan[date(2026, 2, 6)]
        self.assertEqual(exp["prev_close"], self.s2[date(2026, 2, 5)][1])              # APR was C2 yesterday
        self.assertIsNone(self.plan[self.days[0]]["prev_close"])

    def test_no_switch_outside_expiry_window(self):
        days = weekdays(date(2026, 3, 9), date(2026, 3, 20))                           # nowhere near an expiry
        s1 = {d: (8000 if d.day % 2 else 100, 1.0) for d in days}
        s2 = {d: (100 if d.day % 2 else 8000, 2.0) for d in days}
        plan = cm.plan_rolls(GOLD, days, s1, s2)
        self.assertFalse([r for r in plan if r["event"] == "expiry"])

    def test_missing_c1_day_uses_c2(self):
        days = self.days
        s1 = {d: v for d, v in self.s1.items() if d != date(2026, 1, 27)}
        plan = {r["day"]: r for r in cm.plan_rolls(GOLD, days, s1, self.s2)}
        self.assertEqual(plan[date(2026, 1, 27)]["label"], "C2")
        self.assertEqual(plan[date(2026, 1, 27)]["contract"], "MCX:GOLD26APRFUT")


class CalendarTests(unittest.TestCase):
    def test_expiry_days(self):
        self.assertEqual(cm.nominal_expiry(GOLD, 2026, 4), date(2026, 4, 5))
        self.assertEqual(cm.nominal_expiry(cm.COMMODITIES["SILVERM"], 2026, 2), date(2026, 2, 28))

    def test_contract_after(self):
        self.assertEqual(cm.contract_after(GOLD, (2026, 12)), (2027, 2))
        self.assertEqual(cm.contract_name("GOLD", 2027, 2), "MCX:GOLD27FEBFUT")

    def test_symbols(self):
        self.assertEqual(cm.cont_symbol("GOLD"), "MCX:GOLD-CONT")
        self.assertEqual(cm.root_of("MCX:SILVER-CONT"), "SILVER")
        self.assertIsNone(cm.root_of("NSE:INFY-EQ"))
        self.assertTrue(cm.is_virtual("MCX:GOLD-C1"))
        self.assertFalse(cm.is_virtual("MCX:GOLD26APRFUT"))
        self.assertEqual(cm.point_value("GOLDM"), 10.0)


class BuildTests(unittest.TestCase):
    @staticmethod
    def _raw(day: date, start: str, n: int) -> np.ndarray:
        h, m = map(int, start.split(":"))
        t0 = int(datetime(day.year, day.month, day.day, h, m, tzinfo=timezone(timedelta(hours=5, minutes=30))).timestamp())
        t = t0 + 60 * np.arange(n)
        px = 100 + np.arange(n) * 0.01
        return np.column_stack([t, px, px + 0.5, px - 0.5, px, np.full(n, 10.0)])

    def test_mcx_day_is_895_bars(self):
        raw = np.vstack([self._raw(date(2026, 3, 2), "09:00", 895), self._raw(date(2026, 3, 3), "09:00", 600)])
        b = data._build("MCX:GOLD-CONT", raw)
        self.assertIs(b.session, MCX)
        self.assertEqual(b.c.shape, (1, 895))                       # the 600-bar day is too short
        self.assertTrue(np.isfinite(b.c[0, 870]))                   # 23:30 bar kept

    def test_nse_day_unchanged(self):
        b = data._build("NSE:INFY-EQ", self._raw(date(2026, 3, 2), "09:15", 375))
        self.assertEqual(b.c.shape, (1, 375))


class MasterTests(unittest.TestCase):
    def test_mcx_keeps_only_futures(self):
        expiry = int(datetime(2026, 4, 5, 23, 59, tzinfo=timezone(timedelta(hours=5, minutes=30))).timestamp())
        def row(sym, itype, name):
            return ",".join(["1120260405123", name, str(itype), "1", "1.0", "", "0900-2355|", "2026-01-01",
                             str(expiry), sym, "12", "20", "123", "GOLD", "x", "y"])
        text = "\n".join([row("MCX:GOLD26APRFUT", 30, "GOLD 26 APR FUT"),
                          row("MCX:GOLD26APR150000CE", 31, "GOLD 26 APR 150000 CE")])
        rows = parse_master(text, "MCX")
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r[0], r[4], r[10], r[11], r[12], r[13]),
                         ("MCX:GOLD26APRFUT", "future", "MCX", date(2026, 4, 5), "GOLD", 100.0))


class ManualMcxTests(unittest.TestCase):
    def test_schema_uses_mcx_day(self):
        sch = manual.schema(MCX)
        self.assertEqual(sch["session"]["square_off"], "23:15")
        d = sch["breakout"]["defaults"]
        self.assertEqual((d["or_start"], d["last_entry"]), ("09:00", "21:00"))
        le = next(f for g in sch["breakout"]["groups"] for f in g["fields"] if f["key"] == "last_entry")
        self.assertEqual(le["max"], "23:14")

    def test_evening_range(self):
        c = manual.clean("breakout", {"or_start": "18:30", "or_min": 15, "last_entry": "22:00"}, MCX)
        self.assertEqual((c["or_start"], c["last_entry"]), (570, MCX.index("22:00")))

    def test_mcx_time_errors(self):
        for bad in ({"last_entry": "23:20"}, {"or_start": "23:10", "or_min": 15},
                    {"or_start": "21:00", "or_min": 15, "last_entry": "21:00"}):
            with self.assertRaises(ValueError, msg=bad):
                manual.clean("breakout", bad, MCX)

    def test_evening_times_rejected_on_nse(self):
        with self.assertRaises(ValueError):
            manual.clean("breakout", {"last_entry": "22:00"}, NSE)


if __name__ == "__main__":
    unittest.main()
