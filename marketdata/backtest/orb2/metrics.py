"""Statistics for ORB v2, in price points (per share) and R (multiples of the initial risk).

`summary(trades)` works on a trade table (dict of arrays with at least pts, r, reason, mfe, mae).
`score(agg, day_mask)` works on per-(combination, day) aggregates during optimisation.
"""
from __future__ import annotations

import numpy as np

from . import regime as rg
from .engine import REASONS

BOOTSTRAP = 2000


def _streaks(win: np.ndarray) -> tuple[int, int]:
    best_w = best_l = cur_w = cur_l = 0
    for w in win:
        if w:
            cur_w, cur_l = cur_w + 1, 0
        else:
            cur_l, cur_w = cur_l + 1, 0
        best_w, best_l = max(best_w, cur_w), max(best_l, cur_l)
    return best_w, best_l


def _nanmean(x) -> float | None:
    x = np.asarray(x, float)
    return round(float(np.nanmean(x)), 3) if np.isfinite(x).any() else None


def _dd(x: np.ndarray) -> float:
    if not len(x):
        return 0.0
    eq = np.cumsum(x)
    return float(np.max(np.maximum.accumulate(np.concatenate([[0.0], eq]))[1:] - eq))


def summary(t: dict | None, mask: np.ndarray | None = None, risk_amount: float = 0.0,
            seed: int = 7) -> dict:
    """Trade statistics. `mask` selects trades. `risk_amount` (Rs per trade) adds a rupee view."""
    if not t or not len(t.get("pts", [])):
        return {"trades": 0}
    if mask is not None:
        t = {k: v[mask] for k, v in t.items()}
    n = len(t["pts"])
    if n == 0:
        return {"trades": 0}
    pts, r = t["pts"].astype(float), t["r"].astype(float)
    win = pts > 0
    gw, gl = pts[win].sum(), -pts[pts < 0].sum()
    avg_w = float(pts[win].mean()) if win.any() else 0.0
    avg_l = float(pts[pts < 0].mean()) if (pts < 0).any() else 0.0
    wr = float(win.mean())
    sw, sl = _streaks(win)
    top = np.sort(pts)[::-1][:3]
    rng = np.random.default_rng(seed)
    if n >= 5:
        boot = r[rng.integers(0, n, size=(BOOTSTRAP, n))].mean(axis=1)
        lo, hi = np.percentile(boot, [5, 95])
    else:
        lo = hi = float("nan")
    reasons = {REASONS[k]: int((t["reason"] == k).sum()) for k in range(len(REASONS))}
    out = {
        "trades": n, "wins": int(win.sum()), "losses": int((pts < 0).sum()), "win_rate": round(wr * 100, 1),
        "net_pts": round(float(pts.sum()), 2), "avg_pts": round(float(pts.mean()), 3),
        "avg_win_pts": round(avg_w, 3), "avg_loss_pts": round(avg_l, 3),
        "payoff": round(avg_w / -avg_l, 2) if avg_l < 0 else None,
        "profit_factor": round(float(gw / gl), 2) if gl > 0 else (99.0 if gw > 0 else 0.0),
        "expectancy_r": round(float(r.mean()), 3), "expectancy_r_90": [round(float(lo), 3), round(float(hi), 3)],
        "avg_win_r": round(float(r[win].mean()), 2) if win.any() else 0.0,
        "avg_loss_r": round(float(r[pts < 0].mean()), 2) if (pts < 0).any() else 0.0,
        "net_r": round(float(r.sum()), 2),
        "max_dd_pts": round(_dd(pts), 2), "max_dd_r": round(_dd(r), 2),
        "max_win_streak": sw, "max_loss_streak": sl,
        "top3_share": round(float(top.sum() / pts.sum()), 2) if pts.sum() > 0 else None,
        "avg_mfe_pts": _nanmean(t["mfe"]), "avg_mae_pts": _nanmean(t["mae"]),
        "avg_risk_pts": round(float(np.nanmean(t["risk"])), 3),
        "exits": reasons,
        "target_rate": round(reasons["target"] / n * 100, 1), "stop_rate": round(reasons["stop"] / n * 100, 1),
    }
    if "target" in t:
        planned = np.abs(t["target"] - t["entry"]) / np.where(t["risk"] > 0, t["risk"], np.nan)
        planned = planned[np.isfinite(planned)]
        out["planned_rr"] = round(float(np.median(planned)), 2) if len(planned) else None
    if risk_amount > 0:
        out["net_rupees"] = round(float(r.sum() * risk_amount))
        out["max_dd_rupees"] = round(_dd(r) * risk_amount)
    # sizing hint: half-Kelly on R outcomes, capped (informational, never used for selection)
    if avg_l < 0 and win.any():
        b = float(r[win].mean() / -r[pts < 0].mean())
        k = wr - (1 - wr) / b
        out["kelly_half_pct"] = round(max(0.0, min(k / 2, 0.02)) * 100, 2)
    return out


def by_regime(t: dict | None, mask: np.ndarray | None = None) -> dict:
    out = {}
    for code, name in enumerate(rg.REGIMES):
        if not t or "regime" not in t:
            out[name] = {"trades": 0}
            continue
        m = t["regime"] == code
        out[name] = summary(t, m if mask is None else (m & mask))
    return out


# ------------------------------------------------------------------ optimisation scoring

def window_stats(agg: np.ndarray, day_mask: np.ndarray) -> dict[str, np.ndarray]:
    """agg: (6, C, D) from engine.Book.agg. Returns per-combination arrays over the selected days."""
    a = agg[:, :, day_mask]
    n, wins, pts, gw, gl, r = (a[i].sum(axis=1) for i in range(6))
    daily_r = a[5]
    active = a[0] > 0
    k = active.sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        mean = np.where(k > 0, daily_r.sum(axis=1) / np.maximum(k, 1), 0.0)
        var = np.where(active, (daily_r - mean[:, None]) ** 2, 0.0).sum(axis=1) / np.maximum(k - 1, 1)
        tstat = np.where((k > 2) & (var > 0), mean / np.sqrt(var) * np.sqrt(k), 0.0)
        pf = np.where(gl > 0, gw / gl, np.where(gw > 0, 99.0, 0.0))
        exp_r = np.where(n > 0, r / np.maximum(n, 1), 0.0)
    eq = np.cumsum(a[5], axis=1)
    dd = (np.maximum.accumulate(np.concatenate([np.zeros((eq.shape[0], 1)), eq], axis=1), axis=1)[:, 1:] - eq).max(axis=1) \
        if eq.shape[1] else np.zeros(eq.shape[0])
    return {"n": n, "wins": wins, "pts": pts, "pf": pf, "exp_r": exp_r, "net_r": r, "tstat": tstat, "dd_r": dd}


def score(agg: np.ndarray, day_mask: np.ndarray, min_trades: int) -> tuple[np.ndarray, dict]:
    """Robustness score per combination (higher is better).
    t-statistic of daily R (rewards consistent positive days and a larger sample), minus a drawdown
    penalty, and -inf below `min_trades`."""
    st = window_stats(agg, day_mask)
    with np.errstate(invalid="ignore", divide="ignore"):
        dd_pen = 0.5 * st["dd_r"] / np.sqrt(np.maximum(st["n"], 1))
    sc = st["tstat"] - dd_pen
    sc = np.where(st["n"] >= min_trades, sc, -np.inf)
    return sc, st
