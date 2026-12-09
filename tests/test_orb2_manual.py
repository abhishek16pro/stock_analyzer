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
        c = manual.clean("breakout", {"or_min": 30, "sl_type": 4, "sl_val": 12.5, "last_entry": "14:00", "direction": -1})
        self.assertEqual((c["or_min"], c["sl_type"], c["sl_val"], c["direction"]), (30, 4, 12.5, -1))
        self.assertEqual(c["last_entry"], data.minute_index("14:00"))

    def test_rejects_out_of_range_and_bad_choices(self):
        for bad in ({"or_min": 0}, {"or_min": 241}, {"or_min": 2.5}, {"trig": 3}, {"tgt_r": -1},
                    {"last_entry": "15:20"}, {"last_entry": "nonsense"}):
            with self.assertRaises(ValueError, msg=bad):
                manual.clean("breakout", bad)

    def test_cross_field_rules(self):
        with self.assertRaises(ValueError):
            manual.clean("breakout", {"sl_type": 6, "entry": 0})          # pullback stop needs pullback entry
        with self.assertRaises(ValueError):
            manual.clean("breakout", {"or_min": 60, "last_entry": "10:00"})  # entry window ends inside the range
        with self.assertRaises(ValueError):
            manual.clean("reversal", {"sl_type": 3, "sl_val": 0})
        with self.assertRaises(ValueError):
            manual.clean("breakout", {"sl_type": 5, "sl_val": 2.5})        # candles must be whole
        self.assertEqual(manual.clean("breakout", {"sl_type": 6, "entry": 1})["sl_type"], 6)

    def test_harmless_inputs_are_normalised(self):
        self.assertEqual(manual.clean("breakout", {"trig": 1, "confirm": 2})["confirm"], 0)   # confirm only for closes
        self.assertEqual(manual.clean("reversal", {"tgt_type": 1, "tgt_r": 7})["tgt_r"], rv.DEFAULTS["tgt_r"])


if __name__ == "__main__":
    unittest.main()
