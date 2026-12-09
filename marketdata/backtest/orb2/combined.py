"""Setup C: combined ORB = a stock's frozen breakout configuration + its frozen reversal configuration.

Rules
  * One position at a time per stock.
  * Trades are taken in time order. A signal that fires while the other setup's position is open is
    skipped (no pyramiding, no opposite positions).
  * If both setups signal on the same bar, the breakout wins (priority setting).
  * A new entry is allowed on the same bar an earlier trade exits: exits happen intrabar or at the
    bar's close, and entries at the close.
  * Each setup keeps its own entry and exit rules; there is no shared risk budget beyond one
    position at a time.
Approximation (documented): each setup's own trade sequence comes from its standalone run, so a
skipped signal does not re-arm that setup earlier than it would have re-armed on its own.
"""
from __future__ import annotations

import numpy as np

PRIORITY = ("breakout", "reversal")


def merge(trades: dict[str, dict[str, np.ndarray]], priority=PRIORITY) -> dict[str, np.ndarray]:
    parts = []
    for rank, name in enumerate(priority):
        t = trades.get(name) or {}
        if not t or not len(t.get("day", [])):
            continue
        n = len(t["day"])
        parts.append({**t, "setup": np.full(n, name, dtype=object), "_rank": np.full(n, rank)})
    if not parts:
        return {}
    keys = set(parts[0])
    for p in parts[1:]:
        keys &= set(p)
    allt = {k: np.concatenate([p[k] for p in parts]) for k in keys}
    order = np.lexsort((allt["_rank"], allt["entry_t"], allt["day"]))
    allt = {k: v[order] for k, v in allt.items()}
    keep = np.zeros(len(allt["day"]), bool)
    busy_day, busy_until = None, -1
    for i in range(len(keep)):
        d, et, xt = allt["day"][i], allt["entry_t"][i], allt["exit_t"][i]
        if d != busy_day:
            busy_day, busy_until = d, -1
        if et >= busy_until:
            keep[i] = True
            busy_until = xt
    out = {k: v[keep] for k, v in allt.items() if k != "_rank"}
    return out
