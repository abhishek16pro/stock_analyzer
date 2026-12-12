"""Statistics for swing experiments.

Portfolio numbers use EVERY trading day of the period (days without positions contribute 0 P&L). Trade
significance is clustered by entry day (trades entered together are not independent). The deflated Sharpe ratio
(Bailey & Lopez de Prado 2014) deflates by the number of experiments ever run in the registry.
"""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import date

import numpy as np

ANN = 250


def _norm_cdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _norm_ppf(p: float) -> float:
    # Acklam's rational approximation (|error| < 1.2e-9), avoids scipy (blocked native binaries here)
    a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02, 1.383577518672690e+02,
         -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02, 6.680131188771972e+01,
         -1.328068155288572e+01]
    cc = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00, -2.549732539343734e+00,
          4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00, 3.754408661907416e+00]
    if p <= 0 or p >= 1:
        return float("nan")
    if p < 0.02425:
        q = math.sqrt(-2 * math.log(p))
        return (((((cc[0] * q + cc[1]) * q + cc[2]) * q + cc[3]) * q + cc[4]) * q + cc[5]) / \
               ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    if p > 1 - 0.02425:
        return -_norm_ppf(1 - p)
    q = p - 0.5
    r = q * q
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / \
           (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)


def _r(x, k=4):
    return None if x is None or not np.isfinite(x) else round(float(x), k)


# ------------------------------------------------------------------ trades
def trade_stats(trades: list[dict]) -> dict:
    n = len(trades)
    if not n:
        return {"trades": 0}
    net = np.array([t["net_pct"] for t in trades])
    gross = np.array([t["gross_pct"] for t in trades])
    cost = np.array([t["cost_pct"] for t in trades])
    net_rs = np.array([t["net_rs"] for t in trades])
    wins = net > 0
    pos, neg = net_rs[net_rs > 0].sum(), -net_rs[net_rs < 0].sum()
    t_stat, se = clustered_t(net, [t["entry_day"] for t in trades])
    lo, hi = bootstrap_ci(net, [t["entry_day"] for t in trades])
    return {
        "trades": n, "wins": int(wins.sum()), "losses": int((net <= 0).sum()), "win_rate": _r(wins.mean() * 100, 2),
        "avg_gross_pct": _r(gross.mean()), "avg_cost_pct": _r(cost.mean()), "avg_net_pct": _r(net.mean()),
        "avg_net_bps": _r(net.mean() * 100, 1), "median_net_pct": _r(np.median(net)),
        "profit_factor": _r(pos / neg if neg > 0 else float("inf"), 3),
        "avg_hold": _r(np.mean([t["held"] for t in trades]), 2),
        "avg_mfe_pct": _r(np.mean([t["mfe_pct"] for t in trades])), "avg_mae_pct": _r(np.mean([t["mae_pct"] for t in trades])),
        "avg_r": _r(np.mean([t["r_mult"] for t in trades]), 3),
        "t_clustered": _r(t_stat, 3), "ci95_net_pct": [_r(lo), _r(hi)],
        "independent_days": len({t["entry_day"] for t in trades}),
        "net_rs": _r(net_rs.sum(), 0), "gross_rs": _r(sum(t["gross_rs"] for t in trades), 0),
        "cost_rs": _r(sum(t["cost_rs"] for t in trades), 0),
        "exits": dict(sorted(_count(t["reason"] for t in trades).items())),
        "setups": {k: _subset(trades, "setup", k) for k in sorted({t["setup"] for t in trades})},
        "sides": {("long" if k == 1 else "short"): _subset(trades, "side", k) for k in sorted({t["side"] for t in trades})},
    }


def _count(it) -> dict:
    d: dict = defaultdict(int)
    for x in it:
        d[x] += 1
    return dict(d)


def _subset(trades, key, val) -> dict:
    sub = [t for t in trades if t[key] == val]
    net = np.array([t["net_pct"] for t in sub])
    return {"trades": len(sub), "win_rate": _r((net > 0).mean() * 100, 2), "avg_net_bps": _r(net.mean() * 100, 1),
            "net_rs": _r(sum(t["net_rs"] for t in sub), 0)}


def clustered_t(x: np.ndarray, clusters: list) -> tuple[float, float]:
    """t-statistic of the mean with standard errors clustered by `clusters` (entry day)."""
    n = len(x)
    if n < 3:
        return float("nan"), float("nan")
    m = x.mean()
    sums: dict = defaultdict(float)
    for v, g in zip(x - m, clusters):
        sums[g] += v
    G = len(sums)
    if G < 2:
        return float("nan"), float("nan")
    se = math.sqrt(sum(s * s for s in sums.values()) * G / (G - 1)) / n
    return (m / se if se > 0 else float("nan")), se


def bootstrap_ci(x: np.ndarray, clusters: list, reps: int = 1000, seed: int = 11) -> tuple[float, float]:
    """95% CI of the mean, resampling whole entry days."""
    groups: dict = defaultdict(list)
    for v, g in zip(x, clusters):
        groups[g].append(v)
    arr = [np.array(v) for v in groups.values()]
    if len(arr) < 5:
        return float("nan"), float("nan")
    sums = np.array([a.sum() for a in arr])
    cnts = np.array([len(a) for a in arr])
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(arr), size=(reps, len(arr)))
    means = sums[idx].sum(axis=1) / cnts[idx].sum(axis=1)
    return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


# ------------------------------------------------------------------ daily returns
def series_stats(ret: np.ndarray, equity_rs: np.ndarray | None = None, days: list[date] | None = None) -> dict:
    """ret: simple daily returns over all trading days."""
    ret = np.nan_to_num(ret)
    if len(ret) < 2:
        return {}
    curve = np.cumprod(1 + ret)
    years = len(ret) / ANN
    cagr = curve[-1] ** (1 / years) - 1 if curve[-1] > 0 else -1.0
    sd = ret.std(ddof=1)
    dn = ret[ret < 0]
    sortino_den = math.sqrt((dn ** 2).sum() / len(ret)) if len(dn) else float("nan")
    peak = np.maximum.accumulate(curve)
    dd = curve / peak - 1
    i_trough = int(np.argmin(dd))
    i_peak = int(np.argmax(curve[:i_trough + 1])) if i_trough > 0 else 0
    rec = np.nonzero(curve[i_trough:] >= curve[i_peak])[0]
    # longest time under water
    longest, cur = 0, 0
    for x in dd:
        cur = cur + 1 if x < 0 else 0
        longest = max(longest, cur)
    out = {
        "total_return_pct": _r((curve[-1] - 1) * 100, 2), "cagr_pct": _r(cagr * 100, 2),
        "vol_pct": _r(sd * math.sqrt(ANN) * 100, 2),
        "sharpe": _r(ret.mean() / sd * math.sqrt(ANN) if sd > 0 else float("nan"), 3),
        "sortino": _r(ret.mean() / sortino_den * math.sqrt(ANN) if sortino_den and sortino_den > 0 else float("nan"), 3),
        "max_dd_pct": _r(dd.min() * 100, 2), "max_dd_sessions": int(i_trough - i_peak),
        "recovery_sessions": int(rec[0]) if len(rec) else None, "longest_underwater_sessions": longest,
        "days": len(ret),
    }
    if days is not None:
        out["max_dd_peak"] = str(days[i_peak])
        out["max_dd_trough"] = str(days[i_trough])
    if equity_rs is not None:
        pk = np.maximum.accumulate(equity_rs)
        out["max_dd_rs"] = _r((equity_rs - pk).min(), 0)
    return out


def moments(ret: np.ndarray) -> tuple[float, float, float]:
    r = np.nan_to_num(ret)
    sd = r.std(ddof=1)
    if sd == 0:
        return 0.0, 0.0, 3.0
    z = (r - r.mean()) / sd
    return r.mean() / sd, float((z ** 3).mean()), float((z ** 4).mean())


def deflated_sharpe(ret: np.ndarray, trial_sharpes: list[float]) -> dict:
    """DSR with daily (non-annualised) Sharpe ratios. trial_sharpes: daily SRs of every experiment run so far
    (including this one). With a single trial this is the probabilistic Sharpe ratio vs 0."""
    sr, skew, kurt = moments(ret)
    T = len(ret)
    N = max(len(trial_sharpes), 1)
    if N > 1:
        v = float(np.var(trial_sharpes, ddof=1))
        g = 0.5772156649
        sr0 = math.sqrt(max(v, 0)) * ((1 - g) * _norm_ppf(1 - 1 / N) + g * _norm_ppf(1 - 1 / (N * math.e)))
    else:
        sr0 = 0.0
    den = math.sqrt(max(1 - skew * sr + (kurt - 1) / 4 * sr * sr, 1e-12))
    z = (sr - sr0) * math.sqrt(T - 1) / den
    return {"dsr": _r(_norm_cdf(z), 4), "sr_daily": _r(sr, 5), "sr_threshold_daily": _r(sr0, 5),
            "trials": N, "skew": _r(skew, 3), "kurtosis": _r(kurt, 3)}


# ------------------------------------------------------------------ breakdowns
def by_year(days: list[date], ret: np.ndarray, trades: list[dict], bench: dict[str, np.ndarray]) -> list[dict]:
    years = sorted({d.year for d in days})
    out = []
    yarr = np.array([d.year for d in days])
    for y in years:
        m = yarr == y
        r = np.nan_to_num(ret[m])
        tr = [t for t in trades if t["entry_day"].year == y]
        net = np.array([t["net_pct"] for t in tr]) if tr else np.array([])
        row = {"year": y, "return_pct": _r((np.prod(1 + r) - 1) * 100, 2),
               "sharpe": _r(r.mean() / r.std(ddof=1) * math.sqrt(ANN) if r.std(ddof=1) > 0 else float("nan"), 2),
               "max_dd_pct": _r((np.cumprod(1 + r) / np.maximum.accumulate(np.cumprod(1 + r)) - 1).min() * 100, 2),
               "trades": len(tr), "win_rate": _r((net > 0).mean() * 100, 1) if len(net) else None,
               "avg_net_bps": _r(net.mean() * 100, 1) if len(net) else None}
        for k, b in bench.items():
            row[f"bench_{k}"] = _r((np.prod(1 + np.nan_to_num(b[m])) - 1) * 100, 2)
        out.append(row)
    return out


def rolling_windows(days: list[date], ret: np.ndarray, years: int = 3) -> list[dict]:
    ys = sorted({d.year for d in days})
    yarr = np.array([d.year for d in days])
    out = []
    for i in range(len(ys) - years + 1):
        m = (yarr >= ys[i]) & (yarr < ys[i] + years)
        s = series_stats(ret[m])
        out.append({"window": f"{ys[i]}-{ys[i] + years - 1}", "cagr_pct": s.get("cagr_pct"),
                    "sharpe": s.get("sharpe"), "max_dd_pct": s.get("max_dd_pct")})
    return out


def concentration(trades: list[dict], daily_pnl: np.ndarray) -> dict:
    if not trades:
        return {}
    net = np.array([t["net_rs"] for t in trades])
    total = net.sum()
    k = max(1, int(math.ceil(len(net) * 0.01)))
    top = np.sort(net)[::-1][:k].sum()
    by_stock: dict = defaultdict(float)
    for t in trades:
        by_stock[t["symbol"]] += t["net_rs"]
    srt = sorted(by_stock.values(), reverse=True)
    best_day = float(np.nanmax(daily_pnl)) if len(daily_pnl) else 0.0
    return {
        "total_net_rs": _r(total, 0),
        "top1pct_trades_share": _r(top / total * 100, 1) if total > 0 else None,
        "top10_stocks_share": _r(sum(srt[:10]) / total * 100, 1) if total > 0 else None,
        "best_day_share": _r(best_day / total * 100, 1) if total > 0 else None,
        "profitable_stocks": sum(1 for v in by_stock.values() if v > 0), "stocks_traded": len(by_stock),
    }


def by_key(trades: list[dict], key: str) -> list[dict]:
    groups: dict = defaultdict(list)
    for t in trades:
        groups[t[key]].append(t)
    total = sum(t["net_rs"] for t in trades) or 1.0
    rows = []
    for k, ts in groups.items():
        net = np.array([t["net_pct"] for t in ts])
        rows.append({key: k, "trades": len(ts), "win_rate": _r((net > 0).mean() * 100, 1),
                     "avg_net_bps": _r(net.mean() * 100, 1),
                     "gross_rs": _r(sum(t["gross_rs"] for t in ts), 0), "cost_rs": _r(sum(t["cost_rs"] for t in ts), 0),
                     "net_rs": _r(sum(t["net_rs"] for t in ts), 0),
                     "avg_spread_pct": _r(np.mean([t["spread_pct"] for t in ts]), 3),
                     "contribution_pct": _r(sum(t["net_rs"] for t in ts) / total * 100, 1)})
    return sorted(rows, key=lambda r: -(r["net_rs"] or 0))
