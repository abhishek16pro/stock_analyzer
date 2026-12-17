"""Extra checks shown under ORB results (Optimise report and "Backtest my settings"):

by_entry_time  trades grouped by the clock hour of their entry: do late entries still pay? (ORB has no entry deadline.)
"""
from __future__ import annotations

import numpy as np

from ...sessions import Session
from . import metrics as mt

COLS = ("trades", "win_rate", "profit_factor", "expectancy_r", "net_pts")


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

