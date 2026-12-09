"""Causal features for ORB v2.

Every value at (day d, minute t) uses only data up to and including the close of bar t on day d,
and every per-day value uses only previous days. Nothing looks into the future.
"""
from __future__ import annotations

import warnings
from dataclasses import dataclass

import numpy as np

from ..data import SESSION_BARS, Bars

ATR_DAYS = 14
ADR_DAYS = 20
SWING_WINDOWS = (5, 10, 15)


def rolling_prior_mean(x: np.ndarray, n: int) -> np.ndarray:
    """Mean of the previous n values (the current value excluded); NaN until n//2 finite values exist."""
    out = np.full(len(x), np.nan)
    if len(x) <= 1:
        return out
    v = np.nan_to_num(x)
    f = np.isfinite(x).astype(float)
    c = np.concatenate([[0.0], np.cumsum(v)])
    k = np.concatenate([[0.0], np.cumsum(f)])
    idx = np.arange(len(x))
    lo = np.maximum(idx - n, 0)
    s = c[idx] - c[lo]
    cnt = k[idx] - k[lo]
    with np.errstate(invalid="ignore", divide="ignore"):
        out = np.where(cnt >= max(1, n // 2), s / np.where(cnt > 0, cnt, 1), np.nan)
    return out


@dataclass
class Features:
    atr: np.ndarray          # (D,) average true range of the previous ATR_DAYS sessions
    adr: np.ndarray          # (D,) average high-low range of the previous ADR_DAYS sessions
    day_open: np.ndarray     # (D,) first traded price of the day
    prev_close: np.ndarray   # (D,)
    gap_pct: np.ndarray      # (D,)
    cmax: np.ndarray         # (D, 375) running high from 09:15 to the end of bar t
    cmin: np.ndarray         # (D, 375) running low
    cvol: np.ndarray         # (D, 375) cumulative volume
    er: np.ndarray           # (D, 375) efficiency ratio of the move from the open to close of bar t
    volr: np.ndarray         # (D, 375) range so far / (ADR * sqrt(elapsed fraction of the session))
    swing_lo: dict           # N -> (D, 375) lowest low of the N bars BEFORE bar t (bar t excluded)
    swing_hi: dict           # N -> (D, 375) highest high of the N bars before bar t
    valid_day: np.ndarray    # (D,) enough history for ATR / ADR


def compute(b: Bars) -> Features:
    D = len(b.days)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        dh = np.nanmax(b.h, axis=1) if D else np.zeros(0)
        dl = np.nanmin(b.l, axis=1) if D else np.zeros(0)
    first = np.argmax(np.isfinite(b.o), axis=1) if D else np.zeros(0, int)
    day_open = b.o[np.arange(D), first] if D else np.zeros(0)
    prev_close = np.concatenate([[np.nan], b.cf[:-1, -1]]) if D else np.zeros(0)
    tr = np.fmax(dh, prev_close) - np.fmin(dl, prev_close)
    atr = rolling_prior_mean(tr, ATR_DAYS)
    adr = rolling_prior_mean(dh - dl, ADR_DAYS)
    with np.errstate(invalid="ignore", divide="ignore"):
        gap_pct = (day_open / prev_close - 1) * 100

    hh = np.where(np.isfinite(b.h), b.h, -np.inf)
    ll = np.where(np.isfinite(b.l), b.l, np.inf)
    cmax = np.maximum.accumulate(hh, axis=1)
    cmin = np.minimum.accumulate(ll, axis=1)
    cmax[~np.isfinite(cmax)] = np.nan
    cmin[~np.isfinite(cmin)] = np.nan
    cvol = np.cumsum(np.nan_to_num(b.v), axis=1)

    # efficiency ratio: |close_t - open| / path length travelled since the open
    cf = b.cf
    step = np.abs(np.diff(cf, axis=1, prepend=day_open[:, None] if D else np.zeros((0, 1))))
    path = np.cumsum(np.nan_to_num(step), axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        er = np.where(path > 0, np.abs(cf - day_open[:, None]) / path, 0.0)
        frac = np.sqrt((np.arange(SESSION_BARS) + 1) / SESSION_BARS)[None, :]
        volr = (cmax - cmin) / (adr[:, None] * frac)

    swing_lo, swing_hi = {}, {}
    for n in SWING_WINDOWS:
        swing_lo[n] = _prior_window(ll, n, np.minimum)
        swing_hi[n] = _prior_window(hh, n, np.maximum)
    valid = np.isfinite(atr) & np.isfinite(adr) & (atr > 0) & (adr > 0)
    return Features(atr, adr, day_open, prev_close, gap_pct, cmax, cmin, cvol, er, volr, swing_lo, swing_hi, valid)


def _prior_window(x: np.ndarray, n: int, op) -> np.ndarray:
    """op over x[:, t-n : t] (the n bars before t, same day). NaN where fewer than one bar exists."""
    D, T = x.shape
    fill = np.inf if op is np.minimum else -np.inf
    pad = np.concatenate([np.full((D, n), fill), x], axis=1)
    win = np.lib.stride_tricks.sliding_window_view(pad, n, axis=1)[:, :T, :]   # window ends at t-1
    out = op.reduce(win, axis=2)
    out = out.astype(float)
    out[~np.isfinite(out)] = np.nan
    return out


def opening_range(f: Features, minutes: np.ndarray):
    """H, L and average per-bar volume of the opening range, for an array of range lengths.
    `minutes` has shape (C,); results have shape (C, D)."""
    i = np.asarray(minutes, int) - 1
    H = f.cmax[:, i].T
    L = f.cmin[:, i].T
    vol = f.cvol[:, i].T / np.asarray(minutes, float)[:, None]
    return H, L, vol
