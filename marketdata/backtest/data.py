"""1-minute bars as day x minute matrices.

Every NSE session is 09:15-15:30 = 375 one-minute bars, so a symbol's history becomes
arrays of shape (days, 375) with NaN for minutes without trades. Strategies then work on
all days at once with numpy. Matrices are cached in data/cache/ and rebuilt when the
underlying candles change.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from datetime import time as dtime

import numpy as np

from ..config import ROOT
from ..db import postgres as pg

SESSION_START_SEC = 9 * 3600 + 15 * 60       # 09:15 IST
SESSION_BARS = 375                           # 09:15 .. 15:29 bar starts
IST_OFFSET_SEC = 19800
CACHE_DIR = ROOT / "data" / "cache"
MIN_BARS_PER_DAY = 300                       # skip half/special sessions (Muhurat, partial today)


def minute_index(t: str | dtime) -> int:
    """'09:30' -> index of the 1-minute bar starting at that time (0 = 09:15)."""
    if isinstance(t, str):
        t = dtime.fromisoformat(t)
    return (t.hour * 3600 + t.minute * 60 - SESSION_START_SEC) // 60


def index_time(i: int) -> str:
    s = SESSION_START_SEC + int(i) * 60
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}"


def ordinal_to_date(o: int) -> date:
    return date(1970, 1, 1) + timedelta(days=int(o))


def date_to_ordinal(d: date) -> int:
    return (d - date(1970, 1, 1)).days


@dataclass
class Bars:
    symbol: str
    days: np.ndarray      # int day ordinals (days since 1970-01-01, IST), shape (D,)
    o: np.ndarray         # (D, 375)
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray
    v: np.ndarray
    cf: np.ndarray        # close forward-filled within each day (for exits at a fixed time)

    def slice(self, start: date | None, end: date | None) -> "Bars":
        m = np.ones(len(self.days), bool)
        if start:
            m &= self.days >= date_to_ordinal(start)
        if end:
            m &= self.days <= date_to_ordinal(end)
        return Bars(self.symbol, self.days[m], self.o[m], self.h[m], self.l[m], self.c[m], self.v[m], self.cf[m])

    @property
    def avg_price(self) -> float:
        return float(np.nanmean(self.c)) if len(self.days) else float("nan")


def _cache_path(symbol: str):
    return CACHE_DIR / (re.sub(r"[^A-Za-z0-9_-]", "_", symbol) + "_1m.npz")


def _fingerprint(conn, symbol: str) -> str:
    n, last = conn.execute(
        "SELECT count(*), max(ts) FROM candles WHERE symbol = %s AND resolution = '1'", (symbol,)).fetchone()
    return f"{n}|{last.isoformat() if last else ''}"


def _build(symbol: str, raw: np.ndarray) -> Bars:
    if raw.size == 0:
        empty = np.empty((0, SESSION_BARS))
        return Bars(symbol, np.empty(0, np.int64), empty, empty, empty, empty, empty, empty)
    t = raw[:, 0].astype(np.int64) + IST_OFFSET_SEC
    day = t // 86400
    m = (t % 86400 - SESSION_START_SEC) // 60
    ok = (m >= 0) & (m < SESSION_BARS)
    day, m, raw = day[ok], m[ok], raw[ok]
    days, inv = np.unique(day, return_inverse=True)
    counts = np.bincount(inv, minlength=len(days))
    shape = (len(days), SESSION_BARS)
    mats = []
    for col in range(1, 6):
        a = np.full(shape, np.nan)
        a[inv, m] = raw[:, col]
        mats.append(a)
    o, h, l, c, v = mats
    keep = counts >= MIN_BARS_PER_DAY
    o, h, l, c, v, days = o[keep], h[keep], l[keep], c[keep], v[keep], days[keep]
    # forward-fill close along the day
    idx = np.where(np.isfinite(c), np.arange(SESSION_BARS)[None, :], 0)
    np.maximum.accumulate(idx, axis=1, out=idx)
    cf = np.take_along_axis(c, idx, axis=1)
    return Bars(symbol, days.astype(np.int64), o, h, l, c, v, cf)


def load(symbol: str, start: date | None = None, end: date | None = None, conn=None) -> Bars:
    """Load (cached) 1-minute matrices for a symbol, optionally restricted to [start, end]."""
    own = conn is None
    conn = conn or pg.connect()
    try:
        fp = _fingerprint(conn, symbol)
        path = _cache_path(symbol)
        bars = None
        if path.exists():
            try:
                with np.load(path, allow_pickle=False) as z:      # closes the file (Windows locks open files)
                    if str(z["fp"]) == fp:
                        bars = Bars(symbol, z["days"], z["o"], z["h"], z["l"], z["c"], z["v"], z["cf"])
            except (OSError, ValueError, KeyError):
                bars = None                                         # unreadable cache -> rebuild
        if bars is None:
            rows = conn.execute(
                "SELECT extract(epoch FROM ts)::bigint, open, high, low, close, volume FROM candles"
                " WHERE symbol = %s AND resolution = '1' ORDER BY ts", (symbol,)).fetchall()
            bars = _build(symbol, np.asarray(rows, dtype=np.float64).reshape(-1, 6))
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f"{path.stem}.{os.getpid()}.tmp.npz")   # atomic: parallel workers
            np.savez(tmp, fp=np.array(fp), days=bars.days, o=bars.o, h=bars.h, l=bars.l, c=bars.c,
                     v=bars.v, cf=bars.cf)
            try:
                os.replace(tmp, path)
            except PermissionError:          # another worker is reading/replacing it; its copy is as good
                tmp.unlink(missing_ok=True)
    finally:
        if own:
            conn.close()
    return bars.slice(start, end)


def universe(conn) -> list[dict]:
    """Symbols that have 1-minute data, with coverage."""
    rows = conn.execute("""
        SELECT c.symbol, i.ticker, i.name, i.category, count(*), min(c.ts), max(c.ts)
          FROM candles c LEFT JOIN instruments i USING (symbol)
         WHERE c.resolution = '1' GROUP BY 1, 2, 3, 4 ORDER BY 2 NULLS LAST, 1""").fetchall()
    return [{"symbol": s, "ticker": t or s, "name": n or "", "category": cat, "bars": cnt,
             "first": lo.isoformat(), "last": hi.isoformat()} for s, t, n, cat, cnt, lo, hi in rows]
