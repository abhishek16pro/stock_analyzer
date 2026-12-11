"""Causal features for ORB v2.

Every value at (day d, minute t) uses only data up to and including the close of bar t on day d,
and every per-day value uses only previous days. Nothing looks into the future.
"""
from __future__ import annotations

import warnings
from dataclasses import dataclass, field

import numpy as np

from ..data import Bars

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
    cmax: np.ndarray         # (D, T) running high from the session open to the end of bar t (T = bars per session)
    cmin: np.ndarray         # (D, T) running low
    cvol: np.ndarray         # (D, T) cumulative volume
    er: np.ndarray           # (D, T) efficiency ratio of the move from the open to close of bar t
    volr: np.ndarray         # (D, T) range so far / (ADR * sqrt(elapsed fraction of the session))
    swing_lo: dict           # N -> (D, T) lowest low of the N bars BEFORE bar t (bar t excluded)
    swing_hi: dict           # N -> (D, T) highest high of the N bars before bar t
    valid_day: np.ndarray    # (D,) enough history for ATR / ADR
    bars: Bars | None = None                               # the matrices (opening ranges that start later)
    _or: dict = field(default_factory=dict, repr=False)    # (start, minutes) -> (H, L, avg volume) cache


def compute(b: Bars) -> Features:
    D = len(b.days)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        dh = np.nanmax(b.h, axis=1) if D else np.zeros(0)
        dl = np.nanmin(b.l, axis=1) if D else np.zeros(0)
    first = np.argmax(np.isfinite(b.o), axis=1) if D else np.zeros(0, int)
    day_open = b.o[np.arange(D), first] if D else np.zeros(0)
    prev_close = np.concatenate([[np.nan], b.cf[:-1, -1]]) if D else np.zeros(0)
    if b.pc is not None and D:      # continuous commodity series: the same contract's close (no roll gap)
        prev_close = np.where(np.isfinite(b.pc), b.pc, prev_close)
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
        T = b.o.shape[1]
        frac = np.sqrt((np.arange(T) + 1) / T)[None, :]
        volr = (cmax - cmin) / (adr[:, None] * frac)

    swing_lo, swing_hi = {}, {}
    for n in SWING_WINDOWS:
        swing_lo[n] = _prior_window(ll, n, np.minimum)
        swing_hi[n] = _prior_window(hh, n, np.maximum)
    valid = np.isfinite(atr) & np.isfinite(adr) & (atr > 0) & (adr > 0)
    return Features(atr, adr, day_open, prev_close, gap_pct, cmax, cmin, cvol, er, volr, swing_lo, swing_hi, valid, b)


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


def opening_range(f: Features, minutes: np.ndarray, starts: np.ndarray | None = None):
    """H, L and average per-bar volume of the opening range, for arrays of range lengths and start bars
    (0 = the session open; MCX can also start a range later, e.g. 18:30). Shapes (C,) -> (C, D)."""
    minutes = np.asarray(minutes, int)
    starts = np.zeros_like(minutes) if starts is None else np.asarray(starts, int)
    if not starts.any():
        i = minutes - 1
        return f.cmax[:, i].T, f.cmin[:, i].T, f.cvol[:, i].T / minutes.astype(float)[:, None]
    D = f.cmax.shape[0]
    H, L, vol = np.empty((len(minutes), D)), np.empty((len(minutes), D)), np.empty((len(minutes), D))
    for k, (s0, m) in enumerate(zip(starts, minutes)):
        key = (int(s0), int(m))
        if key not in f._or:
            if s0 == 0:
                f._or[key] = (f.cmax[:, m - 1], f.cmin[:, m - 1], f.cvol[:, m - 1] / m)
            else:
                b = f.bars
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", RuntimeWarning)       # minutes without trades
                    f._or[key] = (np.nanmax(b.h[:, s0:s0 + m], axis=1), np.nanmin(b.l[:, s0:s0 + m], axis=1),
                                  np.nansum(b.v[:, s0:s0 + m], axis=1) / m)
        H[k], L[k], vol[k] = f._or[key]
    return H, L, vol
