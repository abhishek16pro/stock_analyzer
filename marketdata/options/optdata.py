"""In-memory access to stored option prices for the simulator.

All rows of one option type (CE or PE) are loaded once per process into flat numpy arrays (cached on disk in
data/cache/opt_<type>.npz, rebuilt when opt_bhav_log changes) and indexed two ways with sorted int64 keys:
  ladder key  (stock, day, expiry)          -> the strikes listed that day for that expiry (strike selection)
  path key    (stock, expiry, strike), day  -> one contract's bars day by day (the trade)
Lookups are binary searches. Underlying price and lot size per stock and day come from opt_underlying.
"""
from __future__ import annotations

import hashlib
import logging
from bisect import bisect_left
from dataclasses import dataclass
from datetime import date

import numpy as np

from ..config import ROOT
from ..db import postgres as pg

log = logging.getLogger(__name__)

CACHE_DIR = ROOT / "data" / "cache"
CACHE_VERSION = "2"
EXP_BASE = 730000            # date ordinals ~ 737000-741000 for 2020-2030


def _snap_lot(x: float) -> int:
    """Inferred lot sizes (old bhavcopies) come out within ~0.5%: snap to a multiple of 25 when that is within 1.5%."""
    m = round(x / 25) * 25
    return int(m) if m > 0 and abs(m - x) <= 0.015 * x else int(round(x))


@dataclass
class OptionBook:
    opt_type: str
    symbols: list[str]
    sym_code: dict[str, int]
    day: np.ndarray        # date ordinal (int32)
    exp: np.ndarray        # date ordinal (int32)
    strike: np.ndarray     # float32 (prices too: ~60 bytes a row in memory)
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray
    settle: np.ndarray
    n: np.ndarray          # contracts traded (int32)
    k_ladder: np.ndarray   # sorted int64 keys, with int32 order arrays
    i_ladder: np.ndarray
    k_path: np.ndarray
    i_path: np.ndarray

    @staticmethod
    def ladder_key(code, day_ord, exp_ord=0):
        return (np.int64(code) * 10**12) + np.int64(day_ord) * 10**6 + (np.int64(exp_ord) - EXP_BASE if exp_ord else 0)

    @staticmethod
    def path_key(code, exp_ord, strike):
        return (np.int64(code) * 20000 + (np.int64(exp_ord) - EXP_BASE)) * 10**8 + np.int64(round(strike * 100))

    def expiries(self, symbol: str, d: date) -> list[int]:
        """Expiry ordinals listed for `symbol` on day d (ascending)."""
        code = self.sym_code.get(symbol)
        if code is None:
            return []
        lo = self.ladder_key(code, d.toordinal())
        a = np.searchsorted(self.k_ladder, lo, "left")
        b = np.searchsorted(self.k_ladder, lo + 10**6, "left")
        return sorted({int(x) for x in self.exp[self.i_ladder[a:b]]})

    def ladder(self, symbol: str, d: date, exp_ord: int) -> np.ndarray:
        """Row indices of every strike of (symbol, expiry) listed on day d, ascending strike."""
        code = self.sym_code.get(symbol)
        if code is None:
            return np.empty(0, dtype=np.int64)
        k = self.ladder_key(code, d.toordinal(), exp_ord)
        a = np.searchsorted(self.k_ladder, k, "left")
        b = np.searchsorted(self.k_ladder, k, "right")
        rows = self.i_ladder[a:b]
        return rows[np.argsort(self.strike[rows], kind="stable")]

    def path(self, symbol: str, exp_ord: int, strike: float) -> np.ndarray:
        """Row indices of one contract, ascending day."""
        code = self.sym_code[symbol]
        k = self.path_key(code, exp_ord, strike)
        a = np.searchsorted(self.k_path, k, "left")
        b = np.searchsorted(self.k_path, k, "right")
        return self.i_path[a:b]


def _fingerprint(conn) -> str:
    r = conn.execute("SELECT count(*), max(loaded_at)::text, sum(rows) FROM opt_bhav_log WHERE status = 'ok'").fetchone()
    return hashlib.sha1(f"{CACHE_VERSION}|{r[0]}|{r[1]}|{r[2]}".encode()).hexdigest()[:16]


_BOOKS: dict[str, tuple[str, OptionBook]] = {}
_UND: dict = {}


def _query(conn, opt_type: str):
    """All rows of one option type as numeric arrays, streamed stock by stock (COPY + numpy's C parser)."""
    import io
    syms = [r[0] for r in conn.execute("SELECT DISTINCT symbol FROM opt_eod WHERE opt_type = %s ORDER BY 1",
                                       (opt_type,)).fetchall()]
    if not syms:
        return None, []
    cols = {k: [] for k in ("sym", "day", "exp", "strike", "o", "h", "l", "c", "settle", "n")}
    for code, sym in enumerate(syms):
        buf = bytearray()
        with conn.cursor().copy(
                "COPY (SELECT trade_date - DATE '0001-01-01' + 1, expiry - DATE '0001-01-01' + 1, strike, open, high,"
                " low, close, coalesce(settle, 0), contracts FROM opt_eod WHERE opt_type = %s AND symbol = %s)"
                " TO STDOUT", (opt_type, sym)) as cp:
            for chunk in cp:
                buf += chunk
        if not buf:
            continue
        a = np.loadtxt(io.BytesIO(bytes(buf)), delimiter="\t", dtype=np.float64, ndmin=2)
        cols["sym"].append(np.full(len(a), code, dtype=np.int32))
        cols["day"].append(a[:, 0].astype(np.int32))
        cols["exp"].append(a[:, 1].astype(np.int32))
        for k, i in (("strike", 2), ("o", 3), ("h", 4), ("l", 5), ("c", 6), ("settle", 7)):
            cols[k].append(a[:, i].astype(np.float32))
        cols["n"].append(a[:, 8].astype(np.int32))
    return {k: np.concatenate(v) for k, v in cols.items()}, syms


def book(opt_type: str = "CE") -> OptionBook:
    with pg.connect() as conn:
        fp = _fingerprint(conn)
        if opt_type in _BOOKS and _BOOKS[opt_type][0] == fp:
            return _BOOKS[opt_type][1]
        cache = CACHE_DIR / f"opt_{opt_type.lower()}.npz"
        z = None
        if cache.exists():
            z = np.load(cache, allow_pickle=False)
            if str(z["fp"]) != fp:
                z = None
        if z is None:
            log.info("Building option cache %s (one-off after each data change)…", cache.name)
            arrs, syms = _query(conn, opt_type)
            if arrs is None:
                raise RuntimeError("No option prices stored: run `python -m marketdata options download` first")
            data = dict(fp=np.array(fp), symbols=np.array(syms), **arrs)
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            np.savez(cache, **data)
            z = data
    b = from_arrays(opt_type, [str(s) for s in z["symbols"]], z["sym"], z["day"], z["exp"], z["strike"], z["o"], z["h"],
                    z["l"], z["c"], z["settle"], z["n"])
    _BOOKS[opt_type] = (fp, b)
    log.info("Option book %s: %d rows, %d stocks", opt_type, len(b.day), len(b.symbols))
    return b


def from_arrays(opt_type, syms, sym, day, exp, strike, o, h, l, c, settle, n) -> OptionBook:
    """Index flat arrays (one row per contract and day; sym = index into syms, day/exp = date ordinals)."""
    sym = np.asarray(sym)
    day, exp = np.asarray(day).astype(np.int32), np.asarray(exp).astype(np.int32)
    f = lambda a: np.asarray(a, dtype=np.float32)
    strike = f(strike)
    k_ladder = sym.astype(np.int64) * 10**12 + day.astype(np.int64) * 10**6 + (exp.astype(np.int64) - EXP_BASE)
    i_ladder = np.argsort(k_ladder, kind="stable").astype(np.int32)
    k_ladder = k_ladder[i_ladder]
    k_path = ((sym.astype(np.int64) * 20000 + (exp.astype(np.int64) - EXP_BASE)) * 10**8
              + np.round(strike.astype(np.float64) * 100).astype(np.int64))
    i_path = np.lexsort((day, k_path)).astype(np.int32)
    k_path = k_path[i_path]
    return OptionBook(opt_type, list(syms), {s: i for i, s in enumerate(syms)}, day, exp, strike, f(o), f(h), f(l), f(c),
                      f(settle), np.asarray(n).astype(np.int32), k_ladder, i_ladder, k_path, i_path)


@dataclass
class Underlying:
    days: list[date]
    spot: dict[str, np.ndarray]     # symbol -> (T,) unadjusted underlying, NaN where unknown
    lot: dict[str, np.ndarray]      # symbol -> (T,) lot size, 0 where unknown

    def at(self, symbol: str, t: int) -> tuple[float, int]:
        s = self.spot.get(symbol)
        if s is None:
            return float("nan"), 0
        return float(s[t]), int(self.lot[symbol][t])


def underlying(days: list[date]) -> Underlying:
    key = (days[0], days[-1], len(days))
    with pg.connect() as conn:
        fp = _fingerprint(conn)
        if _UND.get("key") == (key, fp):
            return _UND["val"]
        rows = conn.execute("SELECT symbol, trade_date, spot, lot_size, lot_source, fut_expiry FROM opt_underlying"
                            " WHERE trade_date >= %s ORDER BY symbol, trade_date", (days[0],)).fetchall()
    pos = {d: i for i, d in enumerate(days)}
    T = len(days)
    spot: dict[str, np.ndarray] = {}
    lot: dict[str, np.ndarray] = {}
    cycles: dict[tuple, list[int]] = {}
    for sym, d, s, ls, src, fexp in rows:
        t = pos.get(d)
        if t is None:
            continue
        if sym not in spot:
            spot[sym], lot[sym] = np.full(T, np.nan), np.zeros(T, dtype=np.int64)
        spot[sym][t] = s if s else np.nan
        lot[sym][t] = (_snap_lot(ls) if src == "inferred" else ls) if ls else 0
        if src == "inferred" and ls:
            cycles.setdefault((sym, fexp), []).append(t)
    # an inferred lot can wobble day to day: use the most common value within each futures expiry cycle
    for (sym, _), ts in cycles.items():
        vals, cnt = np.unique(lot[sym][ts], return_counts=True)
        lot[sym][ts] = vals[np.argmax(cnt)]
    u = Underlying(days, spot, lot)
    _UND.update(key=(key, fp), val=u)
    return u


def day_index(days: list[date], d: date) -> int:
    return bisect_left(days, d)
