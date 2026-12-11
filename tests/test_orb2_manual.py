"""Input checking for ORB Lab "Backtest my settings" (no database needed)."""
import unittest

from marketdata.backtest import data
from marketdata.backtest.orb2 import breakout as bo
from marketdata.backtest.orb2 import manual
from marketdata.backtest.orb2 import reversal as rv


class SchemaTests(unittest.TestCase):
    def test_every_engine_parameter_is_in_the_form(self):
        for setup, mod in (("breakout", bo), ("reversal", rv)):
            keys = {f["key"] for g in manual.FIELDS[setup] for f in g["fields"]}
            self.assertEqual(keys, set(mod.KEYS), setup)

    def test_defaults_round_trip(self):
        sch = manual.schema()
        for setup, mod in (("breakout", bo), ("reversal", rv)):
            self.assertEqual(manual.clean(setup, sch[setup]["defaults"]), {k: float(v) for k, v in mod.DEFAULTS.items()})

    def test_time_fields_are_clock_times(self):
        self.assertEqual(manual.schema()["breakout"]["defaults"]["last_entry"], data.index_time(bo.DEFAULTS["last_entry"]))


class CleanTests(unittest.TestCase):
    def test_values_are_applied(self):
        c = manual.clean("breakout", {"or_min": 30, "sl_pct": 0.75, "tgt_pct": 1.5, "last_entry": "14:00", "direction": -1})
        self.assertEqual((c["or_min"], c["sl_pct"], c["tgt_pct"], c["direction"]), (30, 0.75, 1.5, -1))
        self.assertEqual(c["last_entry"], data.minute_index("14:00"))

    def test_rejects_out_of_range_and_bad_choices(self):
        for bad in ({"or_min": 0}, {"or_min": 241}, {"or_min": 2.5}, {"trig": 3}, {"tgt_pct": -1},
                    {"sl_pct": 0}, {"sl_pct": 25}, {"last_entry": "15:20"}, {"last_entry": "nonsense"}):
            with self.assertRaises(ValueError, msg=bad):
                manual.clean("breakout", bad)

    def test_no_atr_anywhere_in_the_form(self):
        for setup in ("breakout", "reversal"):
            for g in manual.FIELDS[setup]:
                for f in g["fields"]:
                    self.assertNotIn("ATR", f["label"] + f["help"] + str(f["unit"] or ""), f["key"])

    def test_harmless_inputs_are_normalised(self):
        self.assertEqual(manual.clean("breakout", {"trig": 1, "confirm": 3})["confirm"], 0)

    def test_old_keys_are_ignored(self):
        c = manual.clean("breakout", {"sl_type": 4, "sl_val": 12.5, "tgt_r": 3})
        self.assertNotIn("sl_type", c)
        self.assertEqual(c["sl_pct"], bo.DEFAULTS["sl_pct"])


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
