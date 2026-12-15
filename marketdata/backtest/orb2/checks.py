"""Extra checks shown under ORB results (Optimise report and "Backtest my settings"):

by_entry_time  trades grouped by the clock hour of their entry: do late entries still pay? (ORB has no entry deadline.)
trigger_test   the same settings re-run with each consolidation length (optimize.CONS_BARS, plus the chosen one):
               how many reversal trades each gives and what they, and the whole strategy, make.
"""
from __future__ import annotations

import numpy as np

from ...sessions import Session
from . import metrics as mt
from . import unified as un

COLS = ("trades", "win_rate", "profit_factor", "expectancy_r", "net_pts")
CONS_TEST = (3, 5, 10, 15, 20)                  # consolidation lengths compared (= optimize.CONS_BARS)


def by_entry_time(t: dict, session: Session, first_bar: int = 0, mask: np.ndarray | None = None) -> list[dict]:
    """Rows per clock hour of entry (the first row starts at bar `first_bar`, the range end; the last ends at the
    square-off). `mask` selects trades (e.g. one period)."""
    if not t or not len(t["day"]):
        return []
    sel = np.ones(len(t["day"]), bool) if mask is None else mask
    start = int(session.start[:2]) * 60 + int(session.start[3:5])
    clock = start + t["entry_t"].astype(int)                 # minutes after midnight
    hour = clock // 60
    rev = (t["setup"] == "reversal") if "setup" in t else np.zeros(len(clock), bool)
    out = []
    for h in np.unique(hour[sel]):
        m = sel & (hour == h)
        lo = max(int(h) * 60, start + first_bar)
        hi = min((int(h) + 1) * 60, start + session.square_off)
        s = mt.summary(t, m)
        kinds = {}
        for name, km in (("breakout", m & ~rev), ("reversal", m & rev)):    # the same hour, one kind of trade
            ks = mt.summary(t, km) if km.any() else {"trades": 0}
            kinds[name] = {k: ks.get(k) for k in COLS}
        out.append({"from": f"{lo // 60:02d}:{lo % 60:02d}", "to": f"{hi // 60:02d}:{hi % 60:02d}",
                    "reversals": int((m & rev).sum()), **{k: s.get(k) for k in COLS}, "by_type": kinds})
    return out


def trigger_test(b, f, cfg: dict, masks: dict[str, np.ndarray], regime_kw: dict | None = None,
                 cost_pct: float = 0.0) -> dict[str, list[dict]]:
    """For each day mask (name -> bool per day): one row per consolidation length, everything else as in cfg."""
    mine = int(cfg.get("cons_bars", un.DEFAULTS["cons_bars"]))
    trigs = sorted({*CONS_TEST, mine})
    t = un.simulate(b, f, [{**cfg, "cons_bars": k} for k in trigs], record=True, regime_kw=regime_kw,
                    cost_pct=cost_pct).trade_table()
    if t:
        un.label_trades(t)
    out = {}
    for name, days in masks.items():
        rows = []
        for ci, k in enumerate(trigs):
            if t and len(t["day"]):
                c = (t["combo"] == ci) & days[t["day"]]
                rv, al = mt.summary(t, c & (t["setup"] == "reversal")), mt.summary(t, c)
            else:
                rv = al = {"trades": 0}
            rows.append({"trigger": k, "label": f"{k}-candle consolidation", "yours": k == mine,
                         "reversal": {x: rv.get(x) for x in COLS},
                         "all": {x: al.get(x) for x in ("trades", "expectancy_r", "net_pts")}})
        out[name] = rows
    return out
