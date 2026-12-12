"""Causal daily features on the (date x stock) panel.

Every value at row t uses only candles up to and including the CLOSE of day t (signals are acted on at the next
session's open). Weekly / monthly features use only the last COMPLETED week / month before day t's week /
month, so they never see an unfinished bar. Each feature is listed in CATALOG with formula and lookback;
tests/test_swing.py checks that changing future data never changes past feature values.
"""
from __future__ import annotations

import warnings
from dataclasses import dataclass, field

import numpy as np

from . import universe
from .panel import Panel

CATALOG = {
    # name: (formula, lookback sessions)
    "ret_5": ("log(C_t / C_t-5)", 5),
    "ret_21": ("log(C_t / C_t-21)", 21),
    "ret_63": ("log(C_t / C_t-63)", 63),
    "ret_126": ("log(C_t / C_t-126)", 126),
    "mom_12_1": ("log(C_t-21 / C_t-252): 12-month momentum skipping the last month", 252),
    "rs_63": ("ret_63 - NIFTY 50 ret_63", 63),
    "rs_126": ("ret_126 - NIFTY 50 ret_126", 126),
    "ema20/50/100/200": ("exponential moving average of C, alpha = 2/(n+1), valid after n sessions", 200),
    "atr14": ("Wilder average of true range max(H-L, |H-C_t-1|, |L-C_t-1|)", 14),
    "atr50": ("simple mean of true range", 50),
    "hh55_prev / ll55_prev": ("highest high / lowest low of the 55 sessions BEFORE t", 55),
    "hh20_prev / ll20_prev": ("highest high / lowest low of the 20 sessions before t", 20),
    "dist_52wh": ("C_t / max(H over 252 sessions incl. t) - 1", 252),
    "dist_52wl": ("C_t / min(L over 252 sessions incl. t) - 1", 252),
    "trend_q90": ("annualised slope of OLS log(C) on time over 90 sessions x R^2 of that fit", 90),
    "rel_vol": ("V_t / mean(V over the 50 sessions before t)", 50),
    "updown_vol": ("log(sum V on up-close days / sum V on down-close days), 50 sessions", 50),
    "cmf20": ("Chaikin money flow: sum(((C-L)-(H-C))/(H-L) * V) / sum(V), 20 sessions", 20),
    "vol_ratio": ("stdev of daily log returns, 10 sessions / 60 sessions", 60),
    "range20_atr": ("(max H - min L over 20 sessions) / atr50", 50),
    "ext20": ("(C - ema20) / atr14: how stretched price is from its short trend", 20),
    "ema50_slope": ("ema50_t / ema50_t-10 - 1", 60),
    "adx14": ("Wilder ADX(14)", 28),
    "tv_avg20": ("geometric mean of traded value C*V over 20 sessions (Rs)", 20),
    "liq_rank": ("percentile rank of tv_avg20 among the F&O stocks with data that day (0 = least liquid)", 20),
    "spread_est": ("Abdi-Ranaldo (2017) bid-ask estimate from C/H/L, 60 sessions, clipped 0.02%-1%", 60),
    "wk_trend": ("last completed week's close > 30-week SMA of weekly closes (+1 / -1)", 150),
    "mo_trend": ("last completed month's close > 10-month SMA of monthly closes (+1 / -1)", 210),
    "history": ("number of sessions with a close up to t", 0),
}
MARKET_CATALOG = {
    "nifty_ema50 / nifty_ema200": "EMAs of the NIFTY 50 close",
    "breadth50 / breadth200": "share of F&O stocks with C > ema50 / ema200 (stocks with a valid EMA only)",
    "regime": "0..4 = (N > ema50) + (N > ema200) + (ema50 > ema200) + (breadth50 > 0.5); "
              "4 strong bull, 3 weak bull, 2 sideways, 1 weak bear, 0 strong bear",
    "vix": "INDIA VIX close",
}
REGIME_NAMES = ("strong_bear", "weak_bear", "sideways", "weak_bull", "strong_bull")


def pct_rank(x: np.ndarray) -> np.ndarray:
    """Per-row percentile rank in [0, 1] of the finite values; NaN stays NaN."""
    out = np.full(x.shape, np.nan)
    for t in range(x.shape[0]):
        row = x[t]
        ok = np.isfinite(row)
        n = ok.sum()
        if n < 2:
            continue
        r = np.empty(n)
        r[np.argsort(row[ok], kind="stable")] = np.arange(n)
        out[t, ok] = r / (n - 1)
    return out


def shift(x: np.ndarray, k: int) -> np.ndarray:
    out = np.full_like(x, np.nan, dtype=float)
    if k == 0:
        return x.astype(float).copy()
    if k < len(x):
        out[k:] = x[:-k]
    return out


def _cum(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    ok = np.isfinite(x)
    z = np.zeros((1,) + x.shape[1:])
    return (np.concatenate([z, np.cumsum(np.where(ok, x, 0.0), axis=0)]),
            np.concatenate([z, np.cumsum(ok, axis=0)]))


def roll_sum(x: np.ndarray, n: int, min_count: int | None = None) -> np.ndarray:
    s, k = _cum(x)
    tot = s[n:] - s[:-n]
    cnt = k[n:] - k[:-n]
    out = np.full(x.shape, np.nan)
    out[n - 1:] = np.where(cnt >= (min_count or n), tot, np.nan)
    return out


def roll_mean(x: np.ndarray, n: int, min_count: int | None = None) -> np.ndarray:
    s, k = _cum(x)
    tot = s[n:] - s[:-n]
    cnt = k[n:] - k[:-n]
    out = np.full(x.shape, np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        out[n - 1:] = np.where(cnt >= (min_count or n), tot / np.maximum(cnt, 1), np.nan)
    return out


def roll_std(x: np.ndarray, n: int) -> np.ndarray:
    m = roll_mean(x, n)
    m2 = roll_mean(x * x, n)
    with np.errstate(invalid="ignore"):
        return np.sqrt(np.maximum(m2 - m * m, 0.0) * n / (n - 1))


def roll_max(x: np.ndarray, n: int) -> np.ndarray:
    out = x.astype(float).copy()
    for k in range(1, n):
        out = np.fmax(out, shift(x, k))
    _, cnt = _cum(x)
    valid = np.full(x.shape, False)
    valid[n - 1:] = (cnt[n:] - cnt[:-n]) >= n * 0.9
    return np.where(valid, out, np.nan)


def roll_min(x: np.ndarray, n: int) -> np.ndarray:
    return -roll_max(-x, n)


def ema(x: np.ndarray, n: int, wilder: bool = False) -> np.ndarray:
    """EMA that starts at a stock's first value, carries through NaN days, valid after n observations."""
    a = 1.0 / n if wilder else 2.0 / (n + 1)
    x2 = x if x.ndim == 2 else x[:, None]
    out = np.full(x2.shape, np.nan)
    cur = np.full(x2.shape[1], np.nan)
    cnt = np.zeros(x2.shape[1])
    for t in range(x2.shape[0]):
        v = x2[t]
        ok = np.isfinite(v)
        cur = np.where(ok & np.isnan(cur), v, cur)
        cur = np.where(ok, cur + a * (v - cur), cur)
        cnt += ok
        out[t] = np.where(cnt >= n, cur, np.nan)
    return out if x.ndim == 2 else out[:, 0]


def _trend_quality(logc: np.ndarray, n: int = 90) -> np.ndarray:
    """slope (per session) * 252 * R^2 of log close regressed on time over n sessions."""
    T = logc.shape[0]
    t = np.arange(T, dtype=float)[:, None] * np.ones((1, logc.shape[1]))
    t = np.where(np.isfinite(logc), t, np.nan)
    sy, sty, syy, st, stt = (roll_sum(a, n) for a in (logc, t * logc, logc * logc, t, t * t))
    with np.errstate(invalid="ignore", divide="ignore"):
        sxx = stt - st * st / n
        sxy = sty - st * sy / n
        syy_c = syy - sy * sy / n
        slope = sxy / sxx
        r2 = (sxy * sxy) / (sxx * syy_c)
    return slope * 252 * np.clip(r2, 0, 1)


def _abdi_ranaldo(h, l, c, n: int = 60) -> np.ndarray:
    eta = (np.log(h) + np.log(l)) / 2
    lc = np.log(c)
    # s^2 = 4 E[(c_t - eta_t)(c_t - eta_t+1)], estimated with pairs (t-1, t) so row t only uses data <= t
    prod = (shift(lc, 1) - shift(eta, 1)) * (shift(lc, 1) - eta)
    m = roll_mean(prod, n, min_count=n // 2)
    with np.errstate(invalid="ignore"):
        s = np.sqrt(np.maximum(4 * m, 0.0))
    return np.clip(np.where(np.isfinite(s), s, np.nan), 0.0002, 0.01)


def _adx(h, l, c, n: int = 14) -> np.ndarray:
    up = h - shift(h, 1)
    dn = shift(l, 1) - l
    pdm = np.where((up > dn) & (up > 0), up, 0.0)
    mdm = np.where((dn > up) & (dn > 0), dn, 0.0)
    tr = np.fmax(h - l, np.fmax(np.abs(h - shift(c, 1)), np.abs(l - shift(c, 1))))
    nan = ~np.isfinite(tr)
    pdm[nan] = np.nan
    mdm[nan] = np.nan
    atr = ema(tr, n, wilder=True)
    with np.errstate(invalid="ignore", divide="ignore"):
        pdi = 100 * ema(pdm, n, wilder=True) / atr
        mdi = 100 * ema(mdm, n, wilder=True) / atr
        dx = 100 * np.abs(pdi - mdi) / (pdi + mdi)
    return ema(dx, n, wilder=True)


def _period_trend(days, c: np.ndarray, key, sma_n: int) -> np.ndarray:
    """+1/-1: last COMPLETED period's close vs the SMA of the last sma_n period closes (NaN while warming up)."""
    keys = [key(d) for d in days]
    T = len(days)
    last_of = {}
    for t, k in enumerate(keys):
        last_of[k] = t                               # last session of each period
    order = sorted(last_of)
    pc = np.stack([c[last_of[k]] for k in order])     # (P, N) period closes
    sma = roll_mean(pc, sma_n)
    with np.errstate(invalid="ignore"):
        sig = np.where(np.isfinite(sma) & np.isfinite(pc), np.where(pc > sma, 1.0, -1.0), np.nan)
    pidx = {k: i for i, k in enumerate(order)}
    out = np.full(c.shape, np.nan)
    for t in range(T):
        p = pidx[keys[t]] - 1                         # previous (completed) period
        if p >= 0:
            out[t] = sig[p]
    return out


@dataclass
class Features:
    f: dict[str, np.ndarray] = field(default_factory=dict)       # (T, N)
    m: dict[str, np.ndarray] = field(default_factory=dict)       # (T,) market

    def __getitem__(self, k):
        return self.f[k] if k in self.f else self.m[k]


def compute(p: Panel) -> Features:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return _compute(p)


def _compute(p: Panel) -> Features:
    o, h, l, c, v = p.o, p.h, p.l, p.c, p.v
    F = Features()
    f = F.f
    logc = np.log(c)
    for k in (5, 21, 63, 126):
        f[f"ret_{k}"] = logc - shift(logc, k)
    f["mom_12_1"] = shift(logc, 21) - shift(logc, 252)
    n50 = p.index[universe.BENCHMARK]
    nlog = np.log(n50)
    for k in (63, 126):
        f[f"rs_{k}"] = f[f"ret_{k}"] - (nlog - shift(nlog, k))[:, None]
    for n in (20, 50, 100, 200):
        f[f"ema{n}"] = ema(c, n)
    f["sma50"], f["sma200"] = roll_mean(c, 50), roll_mean(c, 200)
    tr = np.fmax(h - l, np.fmax(np.abs(h - shift(c, 1)), np.abs(l - shift(c, 1))))
    f["atr14"] = ema(tr, 14, wilder=True)
    f["atr50"] = roll_mean(tr, 50, min_count=40)
    f["atr_pct"] = f["atr14"] / c
    hh55, ll55 = roll_max(h, 55), roll_min(l, 55)
    f["hh55_prev"], f["ll55_prev"] = shift(hh55, 1), shift(ll55, 1)
    hh20, ll20 = roll_max(h, 20), roll_min(l, 20)
    f["hh20_prev"], f["ll20_prev"] = shift(hh20, 1), shift(ll20, 1)
    f["dist_52wh"] = c / roll_max(h, 252) - 1
    f["dist_52wl"] = c / roll_min(l, 252) - 1
    f["trend_q90"] = _trend_quality(logc, 90)
    f["rel_vol"] = v / shift(roll_mean(v, 50, min_count=40), 1)
    dc = c - shift(c, 1)
    upv = roll_sum(np.where(dc > 0, v, np.where(np.isfinite(dc), 0.0, np.nan)), 50, 40)
    dnv = roll_sum(np.where(dc < 0, v, np.where(np.isfinite(dc), 0.0, np.nan)), 50, 40)
    f["updown_vol"] = np.log((upv + 1) / (dnv + 1))
    mfm = np.where(h > l, ((c - l) - (h - c)) / (h - l), 0.0)
    f["cmf20"] = roll_sum(mfm * v, 20, 16) / roll_sum(v, 20, 16)
    r1 = logc - shift(logc, 1)
    f["vol_ratio"] = roll_std(r1, 10) / roll_std(r1, 60)
    f["range20_atr"] = (hh20 - ll20) / f["atr50"]
    f["ext20"] = (c - f["ema20"]) / f["atr14"]
    f["ema50_slope"] = f["ema50"] / shift(f["ema50"], 10) - 1
    f["adx14"] = _adx(h, l, c, 14)
    f["tv_avg20"] = np.exp(roll_mean(np.log(np.where(v > 0, c * v, np.nan)), 20, 15))
    member = p.member
    if member is not None:
        # point-in-time universe: a stock is a candidate on signal day s only if it is in F&O in the cycle of the
        # entry day s+1 (announced weeks ahead by NSE); ranks and breadth are taken among members only
        f["member"] = np.vstack([member[1:], member[-1:]])
        f["liq_rank"] = pct_rank(np.where(f["member"], f["tv_avg20"], np.nan))
    else:
        f["liq_rank"] = pct_rank(f["tv_avg20"])
    f["spread_est"] = _abdi_ranaldo(h, l, c, 60)
    f["wk_trend"] = _period_trend(p.days, c, lambda d: d.isocalendar()[:2], 30)
    f["mo_trend"] = _period_trend(p.days, c, lambda d: (d.year, d.month), 10)
    f["history"] = np.cumsum(np.isfinite(c), axis=0).astype(float)

    m = F.m
    m["nifty"] = n50
    m["nifty_ema50"], m["nifty_ema200"] = ema(n50, 50), ema(n50, 200)
    valid50, valid200 = np.isfinite(f["ema50"]), np.isfinite(f["ema200"])
    if member is not None:
        valid50, valid200 = valid50 & member, valid200 & member
    m["breadth50"] = np.sum((c > f["ema50"]) & valid50, axis=1) / np.maximum(valid50.sum(axis=1), 1)
    m["breadth200"] = np.sum((c > f["ema200"]) & valid200, axis=1) / np.maximum(valid200.sum(axis=1), 1)
    score = ((n50 > m["nifty_ema50"]).astype(int) + (n50 > m["nifty_ema200"]) +
             (m["nifty_ema50"] > m["nifty_ema200"]) + (m["breadth50"] > 0.5))
    m["regime"] = np.where(np.isfinite(m["nifty_ema200"]), score, 2).astype(float)
    m["vix"] = p.index.get("NSE:INDIAVIX-INDEX", np.full(p.T, np.nan))
    return F
