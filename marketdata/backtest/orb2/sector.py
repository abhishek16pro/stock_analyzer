"""Sector studies: optimise ORB on one stock, then test those exact settings on every other stock of the sector.

A sector study is an ordinary ORB Lab study (study.py) over the sector's stocks, with three additions:
  * one common date window for every stock (the dates all of them have 1-minute data for) and one common
    verification start, so every stock is measured over exactly the same days;
  * trading costs (costs.py) charged on every trade, in the optimisation as well as in the validation;
  * cross-stock validation: each stock's frozen configuration (breakout, reversal, combined) is run unchanged on
    every other stock of the sector. Nothing is re-optimised per stock.

Periods, per (configuration, stock):
  optimisation   the months the configuration was tuned on (in-sample for the stock it was tuned on;
                 a different stock but the same dates for the others)
  verification   the last `verify_months`, never used for any choice: out-of-sample in time AND stock
  full           both together
Money view: every trade is sized to the same capital (costs.DEFAULTS["capital"]); return % per trade =
net points / entry price. Net profit = sum of returns x capital (no compounding).

Ranking (`rank`): by consistency across the OTHER stocks first, then risk-adjusted return, never by net profit
on one stock. See RATINGS.
"""
from __future__ import annotations

from datetime import date

import numpy as np

from .. import data
from . import combined, features
from . import optimize as op

SETUPS = ("breakout", "reversal", "combined")
PERIODS = ("full", "optimisation", "verification")
MIN_TRADES = 10                 # a validation stock with fewer trades counts as "not profitable" (no evidence)
MIN_SESSIONS = 120              # common window must hold at least this many sessions
# rating: (name, min share of validation stocks profitable over the full window, min share profitable in the
#          unseen verification months, median return must be > 0)
RATINGS = (("Strong", 0.75, 0.6, True), ("Good", 0.6, 0.5, True), ("Moderate", 0.4, 0.0, False))


# ------------------------------------------------------------------ window

def common_window(conn, symbols: list[str], verify_months: int) -> dict:
    """Dates every stock has 1-minute data for, and the verification start shared by all of them."""
    rows = conn.execute(
        "SELECT symbol, min(ts)::date, max(ts)::date, count(DISTINCT (ts AT TIME ZONE 'Asia/Kolkata')::date)"
        " FROM candles WHERE resolution = '1' AND symbol = ANY(%s) GROUP BY symbol", (symbols,)).fetchall()
    have = {s: (lo, hi, n) for s, lo, hi, n in rows}
    missing = [s for s in symbols if s not in have]
    if missing:
        raise ValueError("no 1-minute data for " + ", ".join(m.split(":")[-1] for m in missing)
                         + ". Download their history on Select stocks first.")
    start = max(v[0] for v in have.values())
    end = min(v[1] for v in have.values())
    if (end - start).days < MIN_SESSIONS * 7 // 5:
        short = min(have, key=lambda s: have[s][1] - have[s][0])
        raise ValueError(f"the stocks share only {start} to {end} of 1-minute data (need about {MIN_SESSIONS} "
                         f"sessions); {short.split(':')[-1]} has the shortest history")
    return {"start": start.isoformat(), "end": end.isoformat(),
            "verify_start": op.verify_start(end, verify_months).isoformat(),
            "per_stock": {s: [v[0].isoformat(), v[1].isoformat()] for s, v in have.items()}}


# ------------------------------------------------------------------ money statistics

def money(t: dict | None, mask: np.ndarray | None, capital: float) -> dict:
    """Trade statistics in % of the traded capital and in Rs (every trade sized to `capital`), after costs."""
    if not t or not len(t.get("pts", [])):
        return {"trades": 0}
    if mask is not None:
        t = {k: v[mask] for k, v in t.items()}
    n = len(t["pts"])
    if not n:
        return {"trades": 0}
    ret = t["pts"].astype(float) / t["entry"].astype(float) * 100          # % per trade, net of costs
    win, loss = ret > 0, ret < 0
    gw, gl = ret[win].sum(), -ret[loss].sum()
    eq = np.concatenate([[0.0], np.cumsum(ret)])
    dd = float(np.max(np.maximum.accumulate(eq) - eq))
    avg_w = float(ret[win].mean()) if win.any() else 0.0
    avg_l = float(ret[loss].mean()) if loss.any() else 0.0
    roi = float(ret.sum())
    return {
        "trades": n, "win_rate": round(float(win.mean()) * 100, 1),
        "roi_pct": round(roi, 2), "net_profit": round(roi / 100 * capital, 0),
        "avg_ret_pct": round(float(ret.mean()), 4), "avg_profit": round(float(ret.mean()) / 100 * capital, 1),
        "profit_factor": round(float(gw / gl), 2) if gl > 0 else (99.0 if gw > 0 else 0.0),
        "max_dd_pct": round(dd, 2), "max_dd_rs": round(dd / 100 * capital, 0),
        "rr": round(avg_w / -avg_l, 2) if avg_l < 0 else None,
        "expectancy_r": round(float(t["r"].astype(float).mean()), 3),
        "ret_dd": round(roi / dd, 2) if dd > 0 else None,
    }


def profitable(m: dict) -> bool:
    return m.get("trades", 0) >= MIN_TRADES and (m.get("roi_pct") or 0) > 0


# ------------------------------------------------------------------ validation (runs in the worker process)

def validate(primary: str, configs: dict, symbols: list[str], s: dict) -> dict:
    """Run `primary`'s frozen configurations unchanged on every stock of the sector (the primary included,
    for the in-sample reference). Returns {setup: {symbol: {period: money stats}}}."""
    win = s["window"]
    s_ord, e_ord = (data.date_to_ordinal(date.fromisoformat(win[k])) for k in ("start", "end"))
    v_ord = data.date_to_ordinal(date.fromisoformat(win["verify_start"]))
    capital, cost, rk = s["costs"]["capital"], s.get("cost_pct", 0.0), s["regime"]
    out: dict = {k: {} for k in SETUPS}
    for sym in symbols:
        try:
            b = data.load(sym)              # full history: the days before the window warm up ATR / regimes
            f = features.compute(b)
        except Exception as exc:  # one bad stock must not lose the whole experiment
            for k in SETUPS:
                out[k][sym] = {"error": f"{type(exc).__name__}: {exc}"}
            continue
        trades = {}
        for k in ("breakout", "reversal"):
            if configs.get(k):
                t = op.run_trades(k, b, f, configs[k], rk, cost)
                if t:
                    keep = (t["date"] >= s_ord) & (t["date"] <= e_ord)     # the common window only
                    t = {kk: v[keep] for kk, v in t.items()}
                trades[k] = t
        if trades:
            trades["combined"] = combined.merge({k: v for k, v in trades.items() if v})
        for k in SETUPS:
            if k not in trades:
                continue
            t = trades[k]
            if not t or not len(t.get("day", [])):
                out[k][sym] = {p: {"trades": 0} for p in PERIODS}
                continue
            ver = t["date"] >= v_ord
            out[k][sym] = {"full": money(t, None, capital), "optimisation": money(t, ~ver, capital),
                           "verification": money(t, ver, capital)}
    return out


# ------------------------------------------------------------------ ranking

def experiment_summary(primary: str, setup: str, results: dict, symbols: list[str]) -> dict | None:
    """Sector-level summary of one configuration over the OTHER stocks (the primary is in-sample)."""
    others = [s for s in symbols if s != primary]
    rows = {s: results.get(s) for s in others if results.get(s) and "error" not in results[s]}
    if not rows:
        return None
    out = {"primary": primary, "setup": setup, "validation_stocks": len(others), "evaluated": len(rows)}
    for p in PERIODS:
        ms = [rows[s][p] for s in rows]
        traded = [m for m in ms if m.get("trades", 0) >= MIN_TRADES]
        rois = np.array([m.get("roi_pct") or 0.0 for m in traded]) if traded else np.array([])
        out[p] = {
            "profitable": sum(profitable(m) for m in ms),
            "unprofitable": sum(m.get("trades", 0) >= MIN_TRADES and (m.get("roi_pct") or 0) <= 0 for m in ms),
            "too_few_trades": sum(m.get("trades", 0) < MIN_TRADES for m in ms),
            "avg_roi_pct": round(float(rois.mean()), 2) if len(rois) else None,
            "median_roi_pct": round(float(np.median(rois)), 2) if len(rois) else None,
            "roi_std_pct": round(float(rois.std()), 2) if len(rois) > 1 else None,
            "avg_win_rate": _avg(traded, "win_rate"), "avg_profit_factor": _avg(traded, "profit_factor"),
            "avg_trades": _avg(ms, "trades", 0),
            "worst_dd_pct": max((m.get("max_dd_pct") or 0 for m in traded), default=None),
            "median_ret_dd": _median([m.get("ret_dd") for m in traded]),
            "total_net_profit": round(sum(m.get("net_profit") or 0 for m in ms), 0),
        }
    own = results.get(primary) or {}
    out["in_sample"] = own.get("optimisation")
    out["own_verification"] = own.get("verification")
    n = len(others)
    f, v = out["full"], out["verification"]
    out["profitable_share"] = round(f["profitable"] / n, 3) if n else 0.0
    out["verification_profitable_share"] = round(v["profitable"] / n, 3) if n else 0.0
    out["rating"] = "Weak"
    for name, share, vshare, need_pos in RATINGS:
        if (out["profitable_share"] >= share and out["verification_profitable_share"] >= vshare
                and (not need_pos or (f["median_roi_pct"] or 0) > 0)):
            out["rating"] = name
            break
    out["score"] = f["median_ret_dd"]
    return out


def rank(experiments: dict[str, dict], symbols: list[str]) -> list[dict]:
    """All (optimisation stock, setup) configurations, most robust first:
    rating, then share of validation stocks profitable, then median return / drawdown, then median return."""
    tier = {name: i for i, (name, *_r) in enumerate(RATINGS)}
    rows = []
    for primary, exp in experiments.items():
        for setup in SETUPS:
            sm = experiment_summary(primary, setup, (exp.get("validation") or {}).get(setup) or {}, symbols)
            if sm:
                rows.append(sm)
    rows.sort(key=lambda r: (tier.get(r["rating"], len(RATINGS)), -r["profitable_share"],
                             -(r["score"] if r["score"] is not None else -1e9),
                             -(r["full"]["median_roi_pct"] if r["full"]["median_roi_pct"] is not None else -1e9)))
    for i, r in enumerate(rows):
        r["rank"] = i + 1
    return rows


def _avg(ms: list[dict], k: str, nd: int = 2):
    v = [m.get(k) for m in ms if m.get(k) is not None]
    return round(float(np.mean(v)), nd) if v else None


def _median(v):
    v = [x for x in v if x is not None]
    return round(float(np.median(v)), 2) if v else None
