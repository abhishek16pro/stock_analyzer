"""Report for one period of simulated option trades (Strategy.md sections 11 and 14).

Trade statistics are on the net return per trade (net Rs / premium paid). Portfolio statistics are on the daily
mark-to-market P&L over every session of the period, on the fixed capital of the spec (no compounding).
Uncertainty: the mean net return per trade gets a t-statistic clustered by entry day (trades opened the same day
are not independent) and a 90% bootstrap interval resampling entry days.
"""
from __future__ import annotations

import hashlib
import math
from collections import defaultdict
from datetime import date

import numpy as np

MIN_TRADES = 30                 # fewer: statistics shown, verdicts withheld
BOOT = 1000


def _clustered(trades: list[dict]) -> tuple[float | None, tuple | None]:
    by_day: dict[date, list[float]] = defaultdict(list)
    for t in trades:
        by_day[t["entry_day"]].append(t["ret_pct"])
    if len(by_day) < 5:
        return None, None
    sums = np.array([sum(v) for v in by_day.values()])
    cnts = np.array([len(v) for v in by_day.values()])
    n = cnts.sum()
    mean = sums.sum() / n
    resid = sums - mean * cnts
    se = math.sqrt((resid ** 2).sum()) / n
    t = mean / se if se > 0 else None
    rng = np.random.default_rng(7)
    k = len(sums)
    idx = rng.integers(0, k, size=(BOOT, k))
    boot = sums[idx].sum(axis=1) / cnts[idx].sum(axis=1)
    return (round(float(t), 2) if t is not None else None,
            (round(float(np.percentile(boot, 5)), 2), round(float(np.percentile(boot, 95)), 2)))


def _streak(rets: list[float]) -> int:
    best = cur = 0
    for r in rets:
        cur = cur + 1 if r <= 0 else 0
        best = max(best, cur)
    return best


def trade_stats(trades: list[dict]) -> dict:
    n = len(trades)
    if not n:
        return {"trades": 0}
    rets = [t["ret_pct"] for t in trades]
    net = [t["net_rs"] for t in trades]
    gross = sum(t["gross_rs"] for t in trades)
    wins = [x for x in net if x > 0]
    losses = [x for x in net if x <= 0]
    t_stat, ci = _clustered(trades)
    up_but_lost = [t for t in trades if (t.get("und_ret_pct") or 0) > 0]
    return {
        "trades": n, "wins": len(wins), "losses": len(losses), "win_rate": round(len(wins) / n * 100, 1),
        "gross_rs": round(gross, 0), "costs_rs": round(sum(t["cost_rs"] for t in trades), 0),
        "net_rs": round(sum(net), 0),
        "profit_factor": round(sum(wins) / -sum(losses), 2) if losses and sum(losses) < 0 else None,
        "avg_win_rs": round(np.mean(wins), 0) if wins else None,
        "avg_loss_rs": round(np.mean(losses), 0) if losses else None,
        "payoff": round(np.mean(wins) / -np.mean(losses), 2) if wins and losses and np.mean(losses) < 0 else None,
        "expectancy_rs": round(np.mean(net), 0),
        "avg_ret_pct": round(float(np.mean(rets)), 2), "median_ret_pct": round(float(np.median(rets)), 2),
        "t_clustered": t_stat, "ci90_ret_pct": ci,
        "max_consec_losses": _streak(rets),
        "avg_sessions": round(float(np.mean([t["sessions"] for t in trades])), 2),
        "avg_und_ret_pct": round(float(np.nanmean([t["und_ret_pct"] for t in trades if t["und_ret_pct"] is not None])), 2)
        if any(t["und_ret_pct"] is not None for t in trades) else None,
        "und_up_option_lost_pct": round(sum(1 for t in up_but_lost if t["net_rs"] <= 0) / len(up_but_lost) * 100, 1)
        if up_but_lost else None,
        "avg_iv": round(float(np.mean([t["iv"] for t in trades if t["iv"]])), 1) if any(t["iv"] for t in trades) else None,
        "avg_delta": round(float(np.mean([t["delta"] for t in trades if t["delta"] is not None])), 2)
        if any(t["delta"] is not None for t in trades) else None,
    }


def portfolio_stats(daily: np.ndarray, days: list[date], t0: int, t1: int, capital: float) -> dict:
    pnl = daily[t0:t1 + 1]
    if not len(pnl):
        return {}
    eq = np.cumsum(pnl)
    peak = np.maximum.accumulate(np.concatenate([[0.0], eq]))[1:]
    dd = (eq - peak)
    r = pnl / capital
    years = len(pnl) / 252
    sd = r.std(ddof=1) if len(r) > 1 else 0
    down = r[r < 0]
    ann = r.mean() * 252
    max_dd_pct = float(-dd.min() / capital * 100) if len(dd) else 0.0
    return {
        "sessions": len(pnl), "net_rs": round(float(eq[-1]), 0),
        "return_pct_per_year": round(ann * 100, 2),
        "sharpe": round(float(r.mean() / sd * math.sqrt(252)), 2) if sd > 0 else None,
        "sortino": round(float(r.mean() / down.std(ddof=1) * math.sqrt(252)), 2) if len(down) > 1 and down.std() > 0 else None,
        "max_dd_rs": round(float(-dd.min()), 0), "max_dd_pct": round(max_dd_pct, 2),
        "calmar": round(ann * 100 / max_dd_pct, 2) if max_dd_pct > 0 else None,
        "years": round(years, 2),
    }


def _group(trades: list[dict], key) -> list[dict]:
    g: dict = defaultdict(list)
    for t in trades:
        g[key(t)].append(t)
    out = []
    for k, ts in g.items():
        net = sum(t["net_rs"] for t in ts)
        w = sum(1 for t in ts if t["net_rs"] > 0)
        out.append({"key": str(k), "trades": len(ts), "net_rs": round(net, 0), "win_rate": round(w / len(ts) * 100, 1),
                    "avg_ret_pct": round(float(np.mean([t["ret_pct"] for t in ts])), 2)})
    return out


def _half(sym: str) -> str:
    return "A" if int(hashlib.md5(sym.encode()).hexdigest(), 16) % 2 == 0 else "B"


def report(trades: list[dict], daily: np.ndarray, days: list[date], t0: int, t1: int, capital: float,
           funnel: dict | None = None) -> dict:
    ts = trade_stats(trades)
    ps = portfolio_stats(daily, days, t0, t1, capital)
    monthly = sorted(_group(trades, lambda t: t["exit_day"].strftime("%Y-%m")), key=lambda r: r["key"])
    by_stock = sorted(_group(trades, lambda t: t["symbol"]), key=lambda r: -r["net_rs"])
    total = sum(t["net_rs"] for t in trades)
    pos_profit = sum(r["net_rs"] for r in by_stock if r["net_rs"] > 0)
    top5 = sum(r["net_rs"] for r in by_stock[:5])
    eq = np.cumsum(daily[t0:t1 + 1]) if t1 >= t0 else np.array([])
    step = max(1, len(eq) // 400)
    curve = [[str(days[t0 + i]), round(float(eq[i]), 0)] for i in range(0, len(eq), step)]
    if len(eq) and (len(eq) - 1) % step:
        curve.append([str(days[t1]), round(float(eq[-1]), 0)])
    months_pos = sum(1 for m in monthly if m["net_rs"] > 0)
    return {
        "trades": ts, "portfolio": ps, "funnel": funnel,
        "monthly": monthly,
        "monthly_positive_pct": round(months_pos / len(monthly) * 100, 1) if monthly else None,
        "yearly": sorted(_group(trades, lambda t: t["exit_day"].year), key=lambda r: r["key"]),
        "by_sector": sorted(_group(trades, lambda t: t.get("sector") or "Other"), key=lambda r: -r["net_rs"]),
        "by_regime": sorted(_group(trades, lambda t: t.get("regime")), key=lambda r: r["key"]),
        "by_exit": sorted(_group(trades, lambda t: t["reason"]), key=lambda r: -r["trades"]),
        "by_contract_month": sorted(_group(trades, lambda t: "near" if (t["expiry"] - t["entry_day"]).days <= 35 else "next"),
                                    key=lambda r: r["key"]),
        "stock_halves": sorted(_group(trades, lambda t: _half(t["symbol"])), key=lambda r: r["key"]),
        "stocks": {"count": len(by_stock), "profitable": sum(1 for r in by_stock if r["net_rs"] > 0),
                   "top": by_stock[:10], "bottom": by_stock[-10:][::-1],
                   "top5_share_of_profit_pct": round(top5 / pos_profit * 100, 1) if pos_profit > 0 else None,
                   "net_without_top5_rs": round(total - top5, 0)},
        "equity": curve,
    }


def score(rep: dict | None, min_trades: int = MIN_TRADES) -> float:
    """Selection objective: clustered t-statistic of the mean net return per trade (needs min_trades)."""
    if not rep or (rep.get("trades") or {}).get("trades", 0) < min_trades:
        return -99.0
    t = rep["trades"].get("t_clustered")
    return float(t) if t is not None else -99.0
