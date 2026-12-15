"""Input checking for ORB Lab "Backtest my settings" (no database needed)."""
import unittest

from marketdata.backtest import data
from marketdata.backtest.orb2 import manual
from marketdata.backtest.orb2 import unified as un


class SchemaTests(unittest.TestCase):
    def test_every_engine_parameter_is_in_the_form(self):
        keys = {f["key"] for g in manual.FIELDS["orb"] for f in g["fields"]}
        self.assertEqual(keys, set(un.KEYS))

    def test_defaults_round_trip(self):
        sch = manual.schema()
        self.assertEqual(manual.clean("orb", sch["orb"]["defaults"]), {k: float(v) for k, v in un.DEFAULTS.items()})

    def test_time_fields_are_clock_times(self):
        self.assertEqual(manual.schema()["orb"]["defaults"]["or_start"], data.index_time(un.DEFAULTS["or_start"]))


class CleanTests(unittest.TestCase):
    def test_values_are_applied(self):
        c = manual.clean("orb", {"or_min": 30, "sl_pct": 0.75, "tgt_pct": 1.5, "cons_bars": 10, "last_entry": "14:00"})
        self.assertEqual((c["or_min"], c["sl_pct"], c["tgt_pct"], c["cons_bars"]), (30, 0.75, 1.5, 10))
        self.assertEqual(c["last_entry"], data.minute_index("14:00"))
        self.assertEqual(manual.clean("orb", {"last_entry": ""})["last_entry"], 0)      # blank = no cut-off

    def test_rejects_out_of_range_and_bad_choices(self):
        for bad in ({"or_min": 0}, {"or_min": 241}, {"or_min": 2.5}, {"cons_bars": 0}, {"cons_bars": 2.5}, {"tgt_pct": 0},
                    {"sl_pct": 0}, {"sl_pct": 25}, {"rev_sl_pct": 0}, {"last_entry": "09:20"}, {"or_start": "15:20"}, {"or_start": "nonsense"}):
            with self.assertRaises(ValueError, msg=bad):
                manual.clean("orb", bad)

    def test_no_atr_anywhere_in_the_form(self):
        for setup in manual.FIELDS:
            for g in manual.FIELDS[setup]:
                for f in g["fields"]:
                    self.assertNotIn("ATR", f["label"] + f["help"] + str(f["unit"] or ""), f["key"])

    def test_removed_breakout_and_exit_settings_are_ignored(self):
        removed = {"brk": 0, "rev": 0, "trig": 1, "buf_pct": 0.1, "vol_mult": 2, "entry": 1, "confirm": 2,
                   "max_dist_pct": 0.2, "direction": -1, "part_pct": 1, "be": 1, "trail_pct": 0.5, "max_hold": 60,
                   "min_retests": 1, "min_move_pct": 0.2, "reject": 1, "rev_confirm": 1,
                   "zone_pct": 10, "max_trades": 3, "rev_trigger": 2}
        c = manual.clean("orb", removed)                         # old saved settings
        self.assertFalse(set(removed) & set(c))
        keys = {f["key"] for g in manual.fields_for("orb") for f in g["fields"]}
        self.assertFalse(set(removed) & keys)

    def test_old_keys_are_ignored(self):
        c = manual.clean("orb", {"sl_type": 4, "sl_val": 12.5, "tgt_r": 3})
        self.assertNotIn("sl_type", c)
        self.assertEqual(c["sl_pct"], un.DEFAULTS["sl_pct"])


class DayChartTests(unittest.TestCase):
    """The trade chart's candles and ATR must match what the engine used for that day."""

    def setUp(self):
        import numpy as np
        from marketdata.backtest.orb2 import features
        rng = np.random.default_rng(7)
        D = 30
        c = 1000 + np.cumsum(rng.normal(0, 1, (D, data.SESSION_BARS)), axis=1)
        o = np.concatenate([c[:, :1], c[:, :-1]], axis=1)
        h, l = np.maximum(o, c) + 0.5, np.minimum(o, c) - 0.5
        c[5, 100] = o[5, 100] = h[5, 100] = l[5, 100] = np.nan          # a minute without trades
        days = np.arange(20000, 20000 + D)
        self.bars = data.Bars("TEST", days, o, h, l, c, np.full_like(c, 100.0), c)
        self.features = features.compute(self.bars)
        self._load = data.load
        data.load = lambda symbol, start=None, end=None, conn=None: self.bars.slice(start, end)

    def tearDown(self):
        data.load = self._load

    def test_atr_and_bars_match_the_engine(self):
        for d in (5, 16, 29):
            out = manual.day_chart("TEST", data.ordinal_to_date(int(self.bars.days[d])))
            want = self.features.atr[d]
            if want == want:   # not NaN
                self.assertAlmostEqual(out["atr"], round(float(want), 4), places=4)
            else:
                self.assertIsNone(out["atr"])
            self.assertEqual(len(out["bars"]["i"]), data.SESSION_BARS - (1 if d == 5 else 0))

    def test_missing_day(self):
        with self.assertRaises(LookupError):
            manual.day_chart("TEST", data.ordinal_to_date(19000))
