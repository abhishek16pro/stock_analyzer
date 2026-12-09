"""Market regime of a session AT THE MOMENT OF ENTRY (no future data).

Two causal measures at (day d, minute t):
  efficiency ratio  |close_t - open| / path length since the open   (how directional the move is)
  volatility ratio  (running high - running low) / ADR20            (how much ground was covered)
Both depend strongly on the time of day (at 09:45 the median ER is ~0.2, by 13:15 ~0.07), so each is
ranked against THE SAME STOCK AT THE SAME MINUTE over its previous `lookback` sessions:
  high_vol  volatility rank >= hv_pct          (checked first)
  trending  efficiency rank >= trend_pct
  sideways  everything else
Sessions with fewer than `min_history` previous sessions are labelled sideways.
"""
from __future__ import annotations

import numpy as np

REGIMES = ("trending", "sideways", "high_vol")
TREND, SIDEWAYS, HIGH_VOL = 0, 1, 2
DEFAULTS = {"trend_pct": 0.67, "hv_pct": 0.75, "lookback": 60, "min_history": 10}


def prior_rank(x: np.ndarray, lookback: int, min_history: int) -> np.ndarray:
    """Fraction of the previous `lookback` days (same column) with a value below x[d, t]. NaN if too few."""
    D = x.shape[0]
    out = np.full(x.shape, np.nan)
    for d in range(min_history, D):
        prev = x[max(0, d - lookback):d]
        ok = np.isfinite(prev)
        cnt = ok.sum(axis=0)
        below = (np.where(ok, prev, np.inf) < x[d][None, :]).sum(axis=0)
        out[d] = np.where(cnt >= min_history, below / np.maximum(cnt, 1), np.nan)
    return out


def classify(er: np.ndarray, volr: np.ndarray, trend_pct: float = DEFAULTS["trend_pct"],
             hv_pct: float = DEFAULTS["hv_pct"], lookback: int = DEFAULTS["lookback"],
             min_history: int = DEFAULTS["min_history"]) -> np.ndarray:
    er_r = prior_rank(er, lookback, min_history)
    vo_r = prior_rank(volr, lookback, min_history)
    out = np.where(np.nan_to_num(er_r) >= trend_pct, TREND, SIDEWAYS)
    out = np.where(np.nan_to_num(vo_r) >= hv_pct, HIGH_VOL, out)
    return out.astype(np.int8)
