"""Benchmarks every experiment is compared with, on the same days.

  nifty50 / nifty500   price indices (no dividends: the strategy's stock prices exclude dividends too)
  universe_ew          equal weight of every eligible F&O stock, rebalanced daily, no costs. It inherits the same
                       survivorship bias as the strategy, so BEATING IT is the cleaner sign of skill
  momentum_top10       at each monthly expiry: buy the 10 eligible stocks with the best 12-1 month momentum, equal
                       weight, hold to the next expiry; delivery costs on turnover (the "simple momentum" baseline)
  regime_ew            universe_ew only while the previous day's regime is weak/strong bull, else cash; costs on
                       switches (the "regime / volatility-only" baseline)
  cash                 6.5% a year
"""
from __future__ import annotations

import warnings

import numpy as np

from .costs import CostModel
from .expiry import ExpiryCalendar
from .features import Features
from .panel import Panel
from .strategy import eligible, merged

CASH_RATE = 6.5


def _ret(x: np.ndarray) -> np.ndarray:
    r = np.full(len(x), np.nan)
    r[1:] = x[1:] / x[:-1] - 1
    return r


def all_benchmarks(P: Panel, F: Features, start: int, end: int, spec: dict | None = None) -> dict[str, np.ndarray]:
    s = merged(spec)
    with warnings.catch_warnings(), np.errstate(invalid="ignore"):
        warnings.simplefilter("ignore", RuntimeWarning)
        out = {}
        for key, sym in (("nifty50", "NSE:NIFTY50-INDEX"), ("nifty500", "NSE:NIFTY500-INDEX")):
            if sym in P.index:
                out[key] = np.nan_to_num(_ret(P.index[sym])[start:end])
        el = eligible(F, P.c, s)
        r = P.c / np.vstack([np.full((1, P.c.shape[1]), np.nan), P.c[:-1]]) - 1
        prev_el = np.vstack([np.zeros((1, el.shape[1]), bool), el[:-1]])
        rr = np.where(prev_el & np.isfinite(r), r, np.nan)
        ew = np.nan_to_num(np.nanmean(rr, axis=1))
        out["universe_ew"] = ew[start:end]
        out["momentum_top10"] = _momentum(P, F, el, start, end)
        bull = np.concatenate([[False], F["regime"][:-1] >= 3])
        sw = np.abs(np.diff(bull.astype(int), prepend=0)) > 0
        cost = CostModel(vehicle="cash")
        switch_cost = cost.side_pct(True, 1e6, 0.05) / 100
        out["regime_ew"] = (np.where(bull, ew, 0.0) - np.where(sw, switch_cost, 0.0))[start:end]
        out["cash"] = np.full(end - start, (1 + CASH_RATE / 100) ** (1 / 250) - 1)
    return out


def _momentum(P: Panel, F: Features, el: np.ndarray, start: int, end: int, k: int = 10) -> np.ndarray:
    cal = ExpiryCalendar(P.days)
    rebal = set(int(i) for i in cal.exp_idx if start <= i < end) | {start}
    cost = CostModel(vehicle="cash")
    mom = F["mom_12_1"]
    hold: set[int] = set()
    out = np.zeros(end - start)
    for t in range(start, end):
        if hold:
            rs = [P.c[t, j] / P.c[t - 1, j] - 1 for j in hold if np.isfinite(P.c[t, j]) and np.isfinite(P.c[t - 1, j])]
            out[t - start] = float(np.mean(rs)) if rs else 0.0
        if t in rebal:                       # decided on the close of t with data up to t, held from t+1
            m = np.where(el[t] & np.isfinite(mom[t]), mom[t], -np.inf)
            new = set(int(j) for j in np.argsort(-m)[:k] if np.isfinite(m[j]))
            fills = len(new ^ hold) / max(k, 1)              # each name sold or bought = one fill of 1/k of the book
            out[t - start] -= fills * cost.side_pct(True, 1e5, 0.05) / 100
            hold = new
    return out
