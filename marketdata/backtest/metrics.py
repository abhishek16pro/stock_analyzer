"""Performance statistics.

Trades are reduced to per-day aggregates (one column per calendar day). The aggregates are additive,
so stocks, parameter combos and date splits combine by summing, and every metric is derived from them.
"""
from __future__ import annotations

import math

import numpy as np

from .data import ordinal_to_date

# rows of an aggregate matrix (7, D)
N, WINS, GROSS_WIN, GROSS_LOSS, PNL, PNL_PCT, R = range(7)
AGG_ROWS = 7


def day_aggregates(t: dict[str, np.ndarray], cal: np.ndarray, mask: np.ndarray | None = None) -> np.ndarray:
    """Trades -> (7, len(cal)) per-day sums. `cal` = sorted day ordinals that contain every trade day."""
    agg = np.zeros((AGG_ROWS, len(cal)))
    if mask is not None:
        t = {k: v[mask] for k, v in t.items()}
    if len(t["pnl"]) == 0:
        return agg
    j = np.searchsorted(cal, t["day"])
    pnl = t["pnl"]
    for row, val in ((N, 1.0), (WINS, (pnl > 0).astype(float)), (GROSS_WIN, np.where(pnl > 0, pnl, 0.0)),
                     (GROSS_LOSS, np.where(pnl < 0, -pnl, 0.0)), (PNL, pnl), (PNL_PCT, t["pnl_pct"]),
                     (R, t["r"])):
        np.add.at(agg[row], j, val)
    return agg


def _f(x, nd=2):
    if x is None or not math.isfinite(x):
        return None
    return round(float(x), nd)


def summarize(agg: np.ndarray, capital: float, n_symbols: int = 1) -> dict:
    """Headline metrics from a (7, D) aggregate. Drawdown and Sharpe use the daily P&L of the portfolio."""
    n = int(agg[N].sum())
    days = agg.shape[1]
    daily = agg[PNL]
    net = float(daily.sum())
    gw, gl = float(agg[GROSS_WIN].sum()), float(agg[GROSS_LOSS].sum())
    eq = np.cumsum(daily)
    peak = np.maximum.accumulate(np.concatenate([[0.0], eq]))[1:]
    dd = float((peak - eq).max()) if days else 0.0
    sd = float(daily.std(ddof=1)) if days > 1 else 0.0
    sharpe = float(daily.mean() / sd * math.sqrt(252)) if sd > 0 else None
    base = capital * max(1, n_symbols)        # capital if every stock had its own allocation
    return {
        "trades": n,
        "days": days,
        "active_days": int((agg[N] > 0).sum()),
        "win_rate": _f(agg[WINS].sum() / n * 100) if n else None,
        "net_pnl": _f(net, 0),
        "gross_win": _f(gw, 0),
        "gross_loss": _f(gl, 0),
        "profit_factor": _f(gw / gl) if gl > 0 else (None if gw == 0 else 99.0),
        "avg_pnl": _f(net / n) if n else None,
        "avg_pnl_pct": _f(agg[PNL_PCT].sum() / n, 4) if n else None,
        "sum_pnl_pct": _f(agg[PNL_PCT].sum(), 2),
        "avg_r": _f(agg[R].sum() / n, 3) if n else None,
        "max_dd": _f(dd, 0),
        "return_pct": _f(net / base * 100),
        "max_dd_pct": _f(dd / base * 100),
        "ret_dd": _f(net / dd) if dd > 0 else None,
        "sharpe": _f(sharpe),
        "trades_per_day": _f(n / days) if days else None,
    }


def equity(agg: np.ndarray, cal: np.ndarray) -> list[list]:
    daily = agg[PNL]
    cum = np.cumsum(daily)
    return [[ordinal_to_date(d).isoformat(), round(float(p), 2), round(float(c), 2), int(k)]
            for d, p, c, k in zip(cal, daily, cum, agg[N])]


def breakdown(trades: dict[str, np.ndarray], symbols: list[str], cal: np.ndarray, capital: float) -> dict:
    """Stats grouped by stock, trade kind, side, exit reason, retest flag and month."""
    from .orb import KINDS, REASONS

    def group(keys, labels, only=None):
        out = []
        for key in np.unique(keys if only is None else keys[only]):
            m = (keys == key) if only is None else (keys == key) & only
            s = summarize(day_aggregates(trades, cal, m), capital)
            s.pop("days"), s.pop("active_days"), s.pop("trades_per_day")
            out.append({"key": labels(key), **s})
        return out

    sym = trades["sym"]
    months = np.array([ordinal_to_date(d).strftime("%Y-%m") for d in trades["day"]]) if len(sym) else np.array([])
    return {
        "symbol": sorted(group(sym, lambda i: symbols[int(i)]), key=lambda r: -(r["net_pnl"] or 0)),
        "kind": group(trades["kind"], lambda i: KINDS[int(i)]),
        "side": group(trades["side"], lambda i: "long" if i > 0 else "short"),
        "reason": group(trades["reason"], lambda i: REASONS[int(i)]),
        # breakout trades only: did price come back to the breakout level while the trade was open?
        "retested": group(trades["retested"].astype(int), lambda i: "retested" if i else "no retest",
                          trades["kind"] == 0),
        "month": group(months, str),
    }
