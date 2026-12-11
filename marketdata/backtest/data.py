"""1-minute bars as day x minute matrices.

Every session of an exchange has a fixed grid of one-minute bars (marketdata/sessions.py): NSE 09:15-15:30 =
375 bars, MCX 09:00-23:55 = 895 bars. A symbol's history becomes arrays of shape (days, bars) with NaN for
minutes without trades. Strategies then work on all days at once with numpy. Matrices are cached in
data/cache/ and rebuilt when the underlying candles change.

Continuous commodity series (MCX:<ROOT>-CONT, see marketdata/commodities.py) also carry, per day, the
contract that was traded and that contract's own previous close (so a roll gap is not counted as a move).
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
from ..sessions import NSE, Session, session_for

# NSE values, kept for ORB v1 (marketdata/backtest/orb.py), which only trades NSE stocks.
SESSION_START_SEC = NSE.start_min * 60       # 09:15 IST
SESSION_BARS = NSE.bars                      # 09:15 .. 15:29 bar starts
IST_OFFSET_SEC = 19800
CACHE_DIR = ROOT / "data" / "cache"
MIN_BARS_PER_DAY = NSE.min_bars              # skip half/special sessions (Muhurat, partial today)
CACHE_VERSION = "2"                          # bump when the cached arrays change


def minute_index(t: str | dtime, session: Session = NSE) -> int:
    """'09:30' -> index of the 1-minute bar starting at that time (0 = session start)."""
    return session.index(t)


def index_time(i: int, session: Session = NSE) -> str:
    return session.time(i)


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
    session: Session = NSE
    pc: np.ndarray | None = None        # (D,) previous close of the same contract (continuous series), NaN = use the day before
    contract: np.ndarray | None = None  # (D,) contract traded that day (continuous series), "" = unknown

    def slice(self, start: date | None, end: date | None) -> "Bars":
        m = np.ones(len(self.days), bool)
        if start:
            m &= self.days >= date_to_ordinal(start)
        if end:
            m &= self.days <= date_to_ordinal(end)
        return Bars(self.symbol, self.days[m], self.o[m], self.h[m], self.l[m], self.c[m], self.v[m], self.cf[m],
                    self.session, None if self.pc is None else self.pc[m],
                    None if self.contract is None else self.contract[m])

    def contract_on(self, i: int) -> str | None:
        return (str(self.contract[i]) or None) if self.contract is not None else None

    @property
    def avg_price(self) -> float:
        return float(np.nanmean(self.c)) if len(self.days) else float("nan")


def _cache_path(symbol: str):
    return CACHE_DIR / (re.sub(r"[^A-Za-z0-9_-]", "_", symbol) + "_1m.npz")


def _rolls_root(symbol: str) -> str | None:
    """'MCX:GOLD-CONT' -> 'GOLD' (continuous commodity series carry roll information)."""
    if symbol.upper().startswith("MCX:") and symbol.upper().endswith("-CONT"):
        return symbol.split(":", 1)[1][:-5]
    return None


def _fingerprint(conn, symbol: str) -> str:
    n, last = conn.execute(
        "SELECT count(*), max(ts) FROM candles WHERE symbol = %s AND resolution = '1'", (symbol,)).fetchone()
    fp = f"v{CACHE_VERSION}|{n}|{last.isoformat() if last else ''}"
    root = _rolls_root(symbol)
    if root:
        r = conn.execute("SELECT count(*), max(updated_at) FROM contract_rolls WHERE root = %s", (root,)).fetchone()
        fp += f"|rolls {r[0]}|{r[1].isoformat() if r[1] else ''}"
    return fp


def _build(symbol: str, raw: np.ndarray, session: Session | None = None) -> Bars:
    session = session or session_for(symbol)
    T = session.bars
    if raw.size == 0:
        empty = np.empty((0, T))
        return Bars(symbol, np.empty(0, np.int64), empty, empty, empty, empty, empty, empty, session)
    t = raw[:, 0].astype(np.int64) + IST_OFFSET_SEC
    day = t // 86400
    m = (t % 86400 - session.start_min * 60) // 60
    ok = (m >= 0) & (m < T)
    day, m, raw = day[ok], m[ok], raw[ok]
    days, inv = np.unique(day, return_inverse=True)
    counts = np.bincount(inv, minlength=len(days))
    shape = (len(days), T)
    mats = []
    for col in range(1, 6):
        a = np.full(shape, np.nan)
        a[inv, m] = raw[:, col]
        mats.append(a)
    o, h, l, c, v = mats
    keep = counts >= session.min_bars
    o, h, l, c, v, days = o[keep], h[keep], l[keep], c[keep], v[keep], days[keep]
    # forward-fill close along the day
    idx = np.where(np.isfinite(c), np.arange(T)[None, :], 0)
    np.maximum.accumulate(idx, axis=1, out=idx)
    cf = np.take_along_axis(c, idx, axis=1)
    return Bars(symbol, days.astype(np.int64), o, h, l, c, v, cf, session)


def _attach_rolls(conn, bars: Bars) -> Bars:
    """Contract and same-contract previous close per day, for continuous commodity series."""
    root = _rolls_root(bars.symbol)
    if not root or not len(bars.days):
        return bars
    rows = conn.execute("SELECT day, contract, prev_close FROM contract_rolls WHERE root = %s", (root,)).fetchall()
    by_day = {date_to_ordinal(d): (k or "", pc) for d, k, pc in rows}
    pc = np.array([by_day.get(int(d), ("", None))[1] for d in bars.days], dtype=float)
    contract = np.array([by_day.get(int(d), ("", None))[0] for d in bars.days], dtype=object).astype(str)
    bars.pc, bars.contract = pc, contract
    return bars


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
                        bars = Bars(symbol, z["days"], z["o"], z["h"], z["l"], z["c"], z["v"], z["cf"],
                                    session_for(symbol), z["pc"] if "pc" in z else None,
                                    z["contract"] if "contract" in z else None)
            except (OSError, ValueError, KeyError):
                bars = None                                         # unreadable cache -> rebuild
        if bars is None:
            rows = conn.execute(
                "SELECT extract(epoch FROM ts)::bigint, open, high, low, close, volume FROM candles"
                " WHERE symbol = %s AND resolution = '1' ORDER BY ts", (symbol,)).fetchall()
            bars = _attach_rolls(conn, _build(symbol, np.asarray(rows, dtype=np.float64).reshape(-1, 6)))
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f"{path.stem}.{os.getpid()}.tmp.npz")   # atomic: parallel workers
            extra = {} if bars.pc is None else {"pc": bars.pc, "contract": bars.contract}
            np.savez(tmp, fp=np.array(fp), days=bars.days, o=bars.o, h=bars.h, l=bars.l, c=bars.c,
                     v=bars.v, cf=bars.cf, **extra)
            try:
                os.replace(tmp, path)
            except PermissionError:          # another worker is reading/replacing it; its copy is as good
                tmp.unlink(missing_ok=True)
    finally:
        if own:
            conn.close()
    return bars.slice(start, end)


def universe(conn) -> list[dict]:
    """Symbols that have 1-minute data, with coverage. The raw near / next-month commodity series that
    continuous series are built from (category 'series') are not tradable symbols and are left out."""
    rows = conn.execute("""
        SELECT c.symbol, i.ticker, i.name, i.category, i.exchange, i.point_value, count(*), min(c.ts), max(c.ts)
          FROM candles c LEFT JOIN instruments i USING (symbol)
         WHERE c.resolution = '1' AND i.category IS DISTINCT FROM 'series'
         GROUP BY 1, 2, 3, 4, 5, 6 ORDER BY (i.category = 'commodity') DESC NULLS LAST, 2 NULLS LAST, 1""").fetchall()
    return [{"symbol": s, "ticker": t or s, "name": n or "", "category": cat,
             "exchange": ex or session_for(s).name, "point_value": pv, "bars": cnt,
             "first": lo.isoformat(), "last": hi.isoformat()} for s, t, n, cat, ex, pv, cnt, lo, hi in rows]
