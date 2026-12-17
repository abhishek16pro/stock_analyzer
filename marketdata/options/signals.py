"""Features and the five candidate setups of the Options Lab (Strategy.md section 4), on daily candles.

Built on the Swing Lab's point-in-time panel (stocks that were in F&O in each expiry cycle, split-adjusted daily
candles) and its causal features. Added here: EMA 10/30, RSI 7/14/21, Bollinger width and its percentile over the
stock's own last 120 sessions, prior 5/10-day highs, close location and body of the day's candle, ATR expansion,
relative strength vs the NIFTY 50 over 5/10/20 sessions, and sector momentum (industry from the NIFTY 500 list).

Every value at row t uses candles up to the CLOSE of day t only; a signal on day t is acted on at the next session's
open (simulate.py). Candle-close confirmation throughout: no intraday triggers.

Setups (long CALL hypotheses; each returns the signal mask, a ranking score and an underlying stop level):
  A breakout      close above the prior L-session high (fresh: yesterday's close was not), strong close, volume
  B retest        a breakout in the last W sessions, price came back to the breakout level and held, bullish
                  confirmation candle today
  C ema_pullback  EMA fast > mid > slow and rising (optionally weekly uptrend), a dip to the fast/mid EMA in the
                  last 2 sessions, bullish close back above the fast EMA
  D rel_strength  top relative strength vs the NIFTY 50, in a sector that leads the market, beating its sector,
                  making a fresh 5-day high on above-normal volume
  E squeeze       Bollinger width in the bottom of its own 120-session range (contraction), then an expansion day
                  closing above the prior 20-session high with a wide range or high volume
"""
from __future__ import annotations

import logging
import warnings
from dataclasses import dataclass
from datetime import date

import numpy as np

from ..swing import features as sf
from ..swing import panel as sp
from ..swing import universe

log = logging.getLogger(__name__)

FEATURE_START = date(2016, 1, 1)      # panel rows kept (options data starts 2020; 4 years of warm-up)
STRATEGIES = ("breakout", "retest", "ema_pullback", "rel_strength", "squeeze")
STRATEGY_NAMES = {"breakout": "A · Momentum breakout", "retest": "B · Breakout retest",
                  "ema_pullback": "C · EMA trend pullback", "rel_strength": "D · Relative strength & sector",
                  "squeeze": "E · Volatility contraction → expansion"}

EXTRA_CATALOG = {
    "ema10 / ema30": "EMA of the close (10, 30)",
    "rsi7 / rsi14 / rsi21": "Wilder RSI",
    "bbw20": "Bollinger width: 4 x stdev(C, 20) / SMA(C, 20)",
    "bbw_pct": "percentile of bbw20 within the stock's last 120 sessions (0 = tightest)",
    "hh5_prev / hh10_prev": "highest high of the 5 / 10 sessions before t",
    "clv": "(C - L) / (H - L): where the day closed in its range",
    "body": "|C - O| / (H - L)",
    "atr_exp": "atr14 / atr50",
    "tr_atr": "today's true range / yesterday's atr14",
    "rs5 / rs10 / rs20": "stock log return minus NIFTY 50 log return over 5 / 10 / 20 sessions",
    "sector_mom": "median 20-session return of the sector's F&O stocks minus the NIFTY 50's",
    "sector_rank": "percentile rank of sector_mom among sectors that day",
    "vs_sector": "stock 20-session return minus its sector median",
}


@dataclass
class Data:
    panel: sp.Panel
    F: sf.Features
    sector: list[str]          # per stock


def _rsi(c: np.ndarray, n: int) -> np.ndarray:
    d = c - sf.shift(c, 1)
    up = sf.ema(np.where(np.isfinite(d), np.maximum(d, 0), np.nan), n, wilder=True)
    dn = sf.ema(np.where(np.isfinite(d), np.maximum(-d, 0), np.nan), n, wilder=True)
    return 100 - 100 / (1 + up / np.where(dn > 0, dn, np.nan))


def _rolling_pct(x: np.ndarray, n: int) -> np.ndarray:
    """Percentile of x[t] among x[t-n+1..t] per column (NaN until n finite values)."""
    from numpy.lib.stride_tricks import sliding_window_view
    T, N = x.shape
    out = np.full(x.shape, np.nan)
    if T < n:
        return out
    for j in range(N):
        w = sliding_window_view(x[:, j], n)                     # (T-n+1, n)
        cur = w[:, -1:]
        ok = np.isfinite(w).sum(axis=1)
        pct = (w < cur).sum(axis=1) / np.maximum(ok - 1, 1)
        pct = np.where((ok == n) & np.isfinite(cur[:, 0]), pct, np.nan)
        out[n - 1:, j] = pct
    return out


def _slice(p: sp.Panel, start: date) -> sp.Panel:
    t0 = p.day_index(start)
    sl = slice(t0, None)
    return sp.Panel(p.days[sl], p.symbols, p.o[sl], p.h[sl], p.l[sl], p.c[sl], p.v[sl],
                    {k: v[sl] for k, v in p.index.items()}, {k: tuple(a[sl] for a in v) for k, v in p.index_ohlc.items()},
                    p.bad_bars, p.breaks, p.member[sl] if p.member is not None else None)


_DATA: dict = {}


def load(sectors: dict[str, str] | None = None) -> Data:
    """Point-in-time panel + features (cached per process; the panel itself is cached on disk by the Swing Lab)."""
    p = sp.load(universe_kind="pit")
    key = (len(p.days), p.days[-1], len(p.symbols), float(np.nansum(p.c[-1])))
    if _DATA.get("key") == key:
        return _DATA["val"]
    d = build(_slice(p, FEATURE_START), sectors)
    _DATA.update(key=key, val=d)
    log.info("Options Lab features: %d sessions x %d stocks", d.panel.T, len(d.panel.symbols))
    return d


def build(p: sp.Panel, sectors: dict[str, str] | None = None) -> Data:
    """Features for a panel (pure: no database)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        F = sf.compute(p)
        f = F.f
        c, h, l, o = p.c, p.h, p.l, p.o
        f["ema10"], f["ema30"] = sf.ema(c, 10), sf.ema(c, 30)
        for n in (7, 14, 21):
            f[f"rsi{n}"] = _rsi(c, n)
        sma20, sd20 = sf.roll_mean(c, 20), sf.roll_std(c, 20)
        f["bbw20"] = 4 * sd20 / sma20
        f["bb_up"] = sma20 + 2 * sd20
        f["bbw_pct"] = _rolling_pct(f["bbw20"], 120)
        f["hh5_prev"], f["hh10_prev"] = sf.shift(sf.roll_max(h, 5), 1), sf.shift(sf.roll_max(h, 10), 1)
        f["ll5_prev"] = sf.shift(sf.roll_min(l, 5), 1)
        rng = h - l
        f["clv"] = np.where(rng > 0, (c - l) / rng, 0.5)
        f["body"] = np.where(rng > 0, np.abs(c - o) / rng, 0.0)
        f["atr_exp"] = f["atr14"] / f["atr50"]
        tr = np.fmax(h - l, np.fmax(np.abs(h - sf.shift(c, 1)), np.abs(l - sf.shift(c, 1))))
        f["tr_atr"] = tr / sf.shift(f["atr14"], 1)
        logc = np.log(c)
        nlog = np.log(p.index[universe.BENCHMARK])
        for k in (5, 10, 20):
            f[f"ret{k}"] = logc - sf.shift(logc, k)
            f[f"rs{k}"] = f[f"ret{k}"] - (nlog - sf.shift(nlog, k))[:, None]
        # sector momentum among that day's F&O members
        sectors = sectors or {}
        sec = [sectors.get(s, "Other") for s in p.symbols]
        names = sorted(set(sec))
        member = f.get("member", np.isfinite(c))
        r20 = np.where(member, f["ret20"], np.nan)
        med = np.full((p.T, len(names)), np.nan)
        for k, nm in enumerate(names):
            cols = [j for j, s in enumerate(sec) if s == nm]
            if len(cols) >= 3 and nm != "Other":
                med[:, k] = np.nanmedian(r20[:, cols], axis=1)
        nifty20 = nlog - sf.shift(nlog, 20)
        smom = med - nifty20[:, None]
        srank = sf.pct_rank(smom)
        col_of = {nm: k for k, nm in enumerate(names)}
        idx = np.array([col_of[s] for s in sec])
        f["sector_mom"] = smom[:, idx]
        f["sector_rank"] = srank[:, idx]
        f["vs_sector"] = f["ret20"] - med[:, idx]
        f["rs20_rank"] = sf.pct_rank(np.where(member, f["rs20"], np.nan))
        f["rs63_rank"] = sf.pct_rank(np.where(member, f["rs_63"], np.nan))
    return Data(p, F, sec)


# ------------------------------------------------------------------ setups

DEFAULT_PARAMS = {
    "common": {"min_price": 50.0, "min_tv_cr": 10.0, "min_liq_rank": 0.25, "market": "none",
               "stop_atr": 1.5, "rank_by": "rs63_rank"},
    "breakout": {"lookback": 20, "min_clv": 0.6, "min_rel_vol": 1.5, "trend_ema": 50, "max_ext": 3.0},
    "retest": {"lookback": 20, "window": 6, "tol_atr": 0.5, "min_rel_vol": 0.0, "trend_ema": 50},
    "ema_pullback": {"emas": [10, 20, 50], "touch": "ema20", "tol_pct": 1.0, "weekly": True, "min_rsi": 40.0,
                     "max_rsi": 70.0},
    "rel_strength": {"rs_window": 20, "min_rs_rank": 0.8, "min_sector_rank": 0.5, "min_rel_vol": 1.2,
                     "breakout_days": 5},
    "squeeze": {"max_bbw_pct": 0.2, "squeeze_days": 5, "breakout_days": 20, "min_tr_atr": 1.5, "min_rel_vol": 1.5,
                "trend_ema": 50},
}


def _ema_of(f, n: int) -> np.ndarray:
    return f[f"ema{n}"]


def eligible(d: Data, common: dict) -> np.ndarray:
    f, c = d.F.f, d.panel.c
    ok = np.isfinite(c) & (c >= common["min_price"]) & (f["history"] >= 260)
    ok &= np.nan_to_num(f["tv_avg20"]) >= common["min_tv_cr"] * 1e7
    ok &= np.nan_to_num(f["liq_rank"], nan=-1) >= common["min_liq_rank"]
    if "member" in f:
        ok &= f["member"].astype(bool)
    m = common.get("market", "none")
    if m == "nifty_ema50":
        ok &= (d.F.m["nifty"] > d.F.m["nifty_ema50"])[:, None]
    elif m == "regime_bull":
        ok &= (d.F.m["regime"] >= 3)[:, None]
    elif m == "not_bear":
        ok &= (d.F.m["regime"] >= 2)[:, None]
    return ok


def _gt(a, b):
    with np.errstate(invalid="ignore"):
        return np.nan_to_num(a, nan=-np.inf) > np.nan_to_num(b, nan=np.inf)


def setup_mask(d: Data, strategy: str, params: dict) -> np.ndarray:
    f, p = d.F.f, d.panel
    c, o, h, l = p.c, p.o, p.h, p.l
    q = params
    with np.errstate(invalid="ignore"):
        if strategy == "breakout":
            L = int(q["lookback"])
            hh = f[f"hh{L}_prev"] if f"hh{L}_prev" in f else sf.shift(sf.roll_max(h, L), 1)
            fresh = ~_gt(sf.shift(c, 1), sf.shift(hh, 1))
            m = _gt(c, hh) & fresh & (f["clv"] >= q["min_clv"]) & (np.nan_to_num(f["rel_vol"]) >= q["min_rel_vol"])
            if q.get("trend_ema"):
                m &= _gt(c, _ema_of(f, int(q["trend_ema"])))
            if q.get("max_ext"):
                m &= np.nan_to_num(f["ext20"], nan=99) <= q["max_ext"]
            return m
        if strategy == "retest":
            L, W, tol = int(q["lookback"]), int(q["window"]), float(q["tol_atr"])
            hh = f[f"hh{L}_prev"] if f"hh{L}_prev" in f else sf.shift(sf.roll_max(h, L), 1)
            brk = _gt(c, hh) & ~_gt(sf.shift(c, 1), sf.shift(hh, 1))
            if q.get("min_rel_vol"):
                brk &= np.nan_to_num(f["rel_vol"]) >= q["min_rel_vol"]
            atr = f["atr14"]
            bull = _gt(c, o) & _gt(c, sf.shift(h, 1))
            m = np.zeros(c.shape, dtype=bool)
            for w in range(2, W + 1):          # breakout w sessions ago, then a retest that held, confirmation today
                lvl = sf.shift(hh, w)
                b = sf.shift(brk.astype(float), w) > 0
                touched = np.zeros(c.shape, dtype=bool)
                held = np.ones(c.shape, dtype=bool)
                for k in range(0, w):          # sessions after the breakout up to today
                    lk, ck = sf.shift(l, k), sf.shift(c, k)
                    touched |= np.nan_to_num(lk, nan=np.inf) <= lvl + tol * atr
                    held &= np.nan_to_num(ck, nan=-np.inf) >= lvl - 0.5 * atr
                m |= b & touched & held & bull & _gt(c, lvl)
            if q.get("trend_ema"):
                m &= _gt(c, _ema_of(f, int(q["trend_ema"])))
            # only the first confirmation after each breakout
            m &= ~(sf.shift(m.astype(float), 1) > 0)
            return m
        if strategy == "ema_pullback":
            a, b, s = (int(x) for x in q["emas"])
            ea, eb, es = _ema_of(f, a), _ema_of(f, b), _ema_of(f, s)
            m = _gt(ea, eb) & _gt(eb, es) & _gt(eb, sf.shift(eb, 5))
            if q.get("weekly"):
                m &= f["wk_trend"] > 0
            touch = f[q["touch"]]
            dip = np.fmin(np.nan_to_num(l, nan=np.inf), np.nan_to_num(sf.shift(l, 1), nan=np.inf))
            m &= dip <= touch * (1 + q["tol_pct"] / 100)
            m &= _gt(c, ea) & _gt(c, o) & _gt(c, sf.shift(c, 1))
            rsi = np.nan_to_num(f["rsi14"], nan=-1)
            m &= (rsi >= q["min_rsi"]) & (rsi <= q["max_rsi"])
            return m
        if strategy == "rel_strength":
            k = int(q["rs_window"])
            rs = f[f"rs{k}"] if f"rs{k}" in f else f["rs_63"]
            member = f.get("member", np.isfinite(c))
            rank = sf.pct_rank(np.where(member, rs, np.nan))
            m = (np.nan_to_num(rank) >= q["min_rs_rank"]) & (np.nan_to_num(f["sector_rank"]) >= q["min_sector_rank"])
            m &= np.nan_to_num(f["vs_sector"]) > 0
            B = int(q["breakout_days"])
            hh = f[f"hh{B}_prev"] if f"hh{B}_prev" in f else sf.shift(sf.roll_max(h, B), 1)
            m &= _gt(c, hh) & (np.nan_to_num(f["rel_vol"]) >= q["min_rel_vol"])
            return m
        if strategy == "squeeze":
            S = int(q["squeeze_days"])
            tight = sf.roll_min(sf.shift(f["bbw_pct"], 1), S)
            m = np.nan_to_num(tight, nan=9) <= q["max_bbw_pct"]
            B = int(q["breakout_days"])
            hh = f[f"hh{B}_prev"] if f"hh{B}_prev" in f else sf.shift(sf.roll_max(h, B), 1)
            m &= _gt(c, hh)
            m &= (np.nan_to_num(f["tr_atr"]) >= q["min_tr_atr"]) | (np.nan_to_num(f["rel_vol"]) >= q["min_rel_vol"])
            if q.get("trend_ema"):
                m &= _gt(c, _ema_of(f, int(q["trend_ema"])))
            return m
    raise ValueError(f"unknown strategy {strategy}")


def signals(d: Data, strategy: str, params: dict, common: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(mask, score, underlying stop) on the panel grid."""
    m = setup_mask(d, strategy, params) & eligible(d, common)
    f = d.F.f
    score = np.nan_to_num(f.get(common.get("rank_by", "rs63_rank"), f["rs63_rank"]), nan=0.0)
    stop = d.panel.c - common["stop_atr"] * f["atr14"] if common.get("stop_atr") else np.full(m.shape, np.nan)
    return m, score, stop
