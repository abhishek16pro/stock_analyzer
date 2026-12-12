"""Daily candles -> aligned (date x stock) matrices on the NIFTY 50 trading calendar.

A stock's cells before its first candle, and on days it did not trade (suspension), are NaN. Candles that break
OHLC rules (low > min(open, close), high < max(open, close), price <= 0) are set to NaN here and counted in the
quality report: they are excluded, never repaired.

Cached in data/cache/swing_panel.npz, rebuilt whenever the daily candles change (row count / last ingest).
"""
from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np

from ..config import ROOT
from ..db import postgres as pg
from . import universe

log = logging.getLogger(__name__)

CACHE = ROOT / "data" / "cache" / "swing_panel.npz"
CACHE_VERSION = "1"
EPOCH = date(1970, 1, 1)


@dataclass
class Panel:
    days: list[date]              # trading calendar (NIFTY 50 sessions)
    symbols: list[str]            # stocks
    o: np.ndarray                 # (T, N)
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray
    v: np.ndarray
    index: dict[str, np.ndarray]  # index symbol -> (T,) close
    index_ohlc: dict[str, tuple]  # index symbol -> (o, h, l, c)
    bad_bars: dict[str, int]      # stock -> candles dropped for OHLC violations

    @property
    def T(self) -> int:
        return len(self.days)

    def day_index(self, d: date, side: str = "left") -> int:
        return int(np.searchsorted(np.array([x.toordinal() for x in self.days]), d.toordinal(), side=side))


def _fingerprint(conn, symbols: list[str]) -> str:
    row = conn.execute("SELECT count(*), max(ingested_at)::text FROM candles WHERE resolution = 'D'"
                       " AND symbol = ANY(%s)", (symbols,)).fetchone()
    return hashlib.sha1(f"{CACHE_VERSION}|{row[0]}|{row[1]}|{','.join(symbols)}".encode()).hexdigest()[:16]


def _load_rows(conn, symbols: list[str]):
    return conn.execute(
        "SELECT symbol, (ts AT TIME ZONE 'Asia/Kolkata')::date, open, high, low, close, volume FROM candles"
        " WHERE resolution = 'D' AND symbol = ANY(%s) ORDER BY symbol, ts", (symbols,)).fetchall()


def build(conn, stocks: list[str], indices: list[str]) -> Panel:
    rows = _load_rows(conn, stocks + indices)
    ref = [r for r in rows if r[0] == universe.BENCHMARK]
    if not ref:
        raise RuntimeError(f"No daily candles for the calendar reference {universe.BENCHMARK}")
    days = sorted({r[1] for r in ref})
    pos = {d: i for i, d in enumerate(days)}
    T, N = len(days), len(stocks)
    col = {s: j for j, s in enumerate(stocks)}
    o, h, l, c, v = (np.full((T, N), np.nan) for _ in range(5))
    idx_ohlc = {s: tuple(np.full(T, np.nan) for _ in range(4)) for s in indices}
    bad: dict[str, int] = {}
    for sym, d, op, hi, lo, cl, vol in rows:
        t = pos.get(d)
        if t is None:
            continue           # a day the NIFTY 50 did not trade: off-calendar, counted by quality.py
        if sym in col:
            j = col[sym]
            if min(op, hi, lo, cl) <= 0 or lo > min(op, cl) + 1e-9 or hi < max(op, cl) - 1e-9:
                bad[sym] = bad.get(sym, 0) + 1
                continue
            o[t, j], h[t, j], l[t, j], c[t, j], v[t, j] = op, hi, lo, cl, vol
        elif sym in idx_ohlc:
            for arr, val in zip(idx_ohlc[sym], (op, hi, lo, cl)):
                arr[t] = val
    return Panel(days, stocks, o, h, l, c, v, {s: idx_ohlc[s][3] for s in indices}, idx_ohlc, bad)


def load(use_cache: bool = True) -> Panel:
    with pg.connect() as conn:
        stocks = universe.stocks(conn)
        indices = list(universe.INDICES)
        fp = _fingerprint(conn, stocks + indices)
        if use_cache and CACHE.exists():
            z = np.load(CACHE, allow_pickle=False)
            if str(z["fp"]) == fp:
                return _from_npz(z)
        p = build(conn, stocks, indices)
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        CACHE, fp=np.array(fp), days=np.array([d.toordinal() for d in p.days]), symbols=np.array(p.symbols),
        o=p.o, h=p.h, l=p.l, c=p.c, v=p.v, idx_names=np.array(list(p.index_ohlc)),
        idx=np.stack([np.stack(p.index_ohlc[s]) for s in p.index_ohlc]),
        bad_names=np.array(list(p.bad_bars) or [""]), bad_counts=np.array(list(p.bad_bars.values()) or [0]))
    return p


def _from_npz(z) -> Panel:
    days = [date.fromordinal(int(x)) for x in z["days"]]
    names = [str(s) for s in z["idx_names"]]
    ohlc = {s: tuple(z["idx"][k]) for k, s in enumerate(names)}
    bad = {str(n): int(k) for n, k in zip(z["bad_names"], z["bad_counts"]) if str(n)}
    return Panel(days, [str(s) for s in z["symbols"]], z["o"], z["h"], z["l"], z["c"], z["v"],
                 {s: ohlc[s][3] for s in names}, ohlc, bad)
