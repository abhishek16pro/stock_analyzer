"""Trend setups and candidate ranking (signals on the close of day t, traded at the open of t+1).

Setups (long; shorts mirror them):
  breakout   close above the highest high of the previous `breakout_lookback` sessions, in an uptrend
             (close > ema200, ema50 > ema200), on volume >= `breakout_min_rel_vol` x the 50-session average, not
             stretched (close - ema20 <= `max_ext_atr` ATRs). Optional: a contraction before it (10/60-session
             volatility ratio on the day before <= `contraction_max_vol_ratio`), weekly trend up.
  pullback   an established uptrend (ema50 > ema200, close > ema50, 90-session trend quality >=
             `pullback_min_trend_q`, beating the NIFTY over 126 sessions) that has dipped: close below ema20
             after a down week (5-session return < 0).

Every candidate also needs: price >= min_price, average traded value >= min_tv_cr crore, >= min_history sessions,
and the day's market regime in the allowed set for its side.

Rankers (which candidates get the limited slots):
  trend_score  mean of cross-sectional percentile ranks of trend_q90, rs_126, dist_52wh, updown_vol
  momentum     12-1 month momentum
  random       seeded random order: the null model (selection skill = trend_score minus random)
  model        externally supplied scores (ml.py)
"""
from __future__ import annotations

import warnings

import numpy as np

from .features import Features, shift

DEFAULTS = {
    "setups": ["breakout", "pullback"],
    "sides": ["long"],
    "ranker": "trend_score",
    "regime_long": [2, 3, 4],
    "regime_short": [0, 1],
    "breakout_lookback": 55,
    "breakout_min_rel_vol": 1.5,
    "max_ext_atr": 3.5,
    "require_contraction": False,
    "contraction_max_vol_ratio": 0.8,
    "require_weekly_trend": False,
    "pullback_min_trend_q": 0.25,
    "min_price": 50.0,
    "min_tv_cr": 20.0,
    "min_history": 260,
    "seed": 7,
}
SETUP_CODES = {"breakout": 1, "pullback": 2}
SETUP_NAMES = {v: k for k, v in SETUP_CODES.items()}


def merged(spec: dict | None) -> dict:
    s = dict(DEFAULTS)
    s.update(spec or {})
    return s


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


def eligible(F: Features, c: np.ndarray, s: dict) -> np.ndarray:
    with np.errstate(invalid="ignore"):
        return ((c >= s["min_price"]) & (F["tv_avg20"] >= s["min_tv_cr"] * 1e7) &
                (F["history"] >= s["min_history"]) & np.isfinite(F["atr14"]) & np.isfinite(F["ema200"]))


def candidates(F: Features, c: np.ndarray, spec: dict | None = None) -> dict:
    """Boolean (T, N) masks per side and setup codes, on the SIGNAL day."""
    s = merged(spec)
    with warnings.catch_warnings(), np.errstate(invalid="ignore"):
        warnings.simplefilter("ignore", RuntimeWarning)
        el = eligible(F, c, s)
        e20, e50, e200 = F["ema20"], F["ema50"], F["ema200"]
        lb = int(s["breakout_lookback"])
        hh = F["hh55_prev"] if lb == 55 else F["hh20_prev"] if lb == 20 else None
        ll = F["ll55_prev"] if lb == 55 else F["ll20_prev"] if lb == 20 else None
        if hh is None:
            raise ValueError("breakout_lookback must be 20 or 55")
        contraction = shift(F["vol_ratio"], 1) <= s["contraction_max_vol_ratio"]
        regime = F["regime"][:, None]
        out = {}
        for side in s["sides"]:
            sg = 1 if side == "long" else -1
            allowed = np.isin(regime, s["regime_long"] if sg == 1 else s["regime_short"])
            if sg == 1:
                up = (c > e200) & (e50 > e200)
                bo = up & (c > hh) & (F["rel_vol"] >= s["breakout_min_rel_vol"]) & (F["ext20"] <= s["max_ext_atr"])
                pb = ((e50 > e200) & (c > e50) & (c < e20) & (F["ret_5"] < 0) &
                      (F["trend_q90"] >= s["pullback_min_trend_q"]) & (F["rs_126"] > 0))
                wk = F["wk_trend"] == 1
            else:
                dn = (c < e200) & (e50 < e200)
                bo = dn & (c < ll) & (F["rel_vol"] >= s["breakout_min_rel_vol"]) & (F["ext20"] >= -s["max_ext_atr"])
                pb = ((e50 < e200) & (c < e50) & (c > e20) & (F["ret_5"] > 0) &
                      (F["trend_q90"] <= -s["pullback_min_trend_q"]) & (F["rs_126"] < 0))
                wk = F["wk_trend"] == -1
            if s["require_contraction"]:
                bo &= contraction
            if s["require_weekly_trend"]:
                bo &= wk
                pb &= wk
            code = np.zeros(c.shape, np.int8)
            if "pullback" in s["setups"]:
                code = np.where(pb, SETUP_CODES["pullback"], code)
            if "breakout" in s["setups"]:
                code = np.where(bo, SETUP_CODES["breakout"], code)     # breakout wins when both fire
            code = np.where(el & allowed, code, 0).astype(np.int8)
            out[side] = code
    return out


def scores(F: Features, spec: dict | None = None, model_scores: dict | None = None) -> dict:
    """Higher = better, per side, (T, N)."""
    s = merged(spec)
    if s["ranker"] == "model":
        if not model_scores:
            raise ValueError("ranker 'model' needs model scores")
        return model_scores
    out = {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        if s["ranker"] == "trend_score":
            parts = [pct_rank(F[k]) for k in ("trend_q90", "rs_126", "dist_52wh", "updown_vol")]
            long_s = np.nanmean(np.stack(parts), axis=0)
            out = {"long": long_s, "short": 1 - long_s}
        elif s["ranker"] == "momentum":
            m = pct_rank(F["mom_12_1"])
            out = {"long": m, "short": 1 - m}
        elif s["ranker"] == "random":
            rng = np.random.default_rng(int(s["seed"]))
            r = rng.random(F["ema20"].shape)
            out = {"long": r, "short": r}
        else:
            raise ValueError(f"unknown ranker {s['ranker']}")
    return out
