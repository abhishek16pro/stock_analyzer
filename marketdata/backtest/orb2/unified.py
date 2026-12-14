"""ORB strategy (setup key "orb"): opening range breakout. Reversal trades are switched out for now; their new
rules will be added to this same strategy (one opening range, one position at a time, shared limits).

The opening range is the high / low of `or_min` minutes from bar `or_start` (0 = the session open; MCX can also
use a later range such as 18:30). Times are bar indices of the symbol's session. Every distance is a % of price.

Breakout: a 1-minute candle closes above the range high (long) or below the range low (short), having closed at or
  inside it on the bar before -> a trade at that close, if no trade is open, fewer than `max_trades` trades were
  taken today and the bar is before `last_entry`. No other conditions. After a trade closes, a new breakout (price
  closing back beyond a level after being at or inside it) is needed for the next one.
Exits: the stop-loss (`sl_pct` % from entry), the target (`tgt_pct` % from entry) or the square-off, whichever comes
  first (engine.Book; no partial booking, break-even, trailing stop or time exit).
Trades carry `leg` and `kind` (0 = breakout) so the reversal leg can be added back without changing the trade table.
"""
from __future__ import annotations

import numpy as np

from ..data import Bars
from . import regime as rg
from .engine import Book, params_array
from .features import Features, opening_range

KEYS = ("or_min", "or_start", "sl_pct", "tgt_pct", "last_entry", "max_trades")
DEFAULTS = {"or_min": 15, "or_start": 0, "sl_pct": 0.5, "tgt_pct": 1.0, "last_entry": 255, "max_trades": 2}
# The shared exit engine also supports partial booking, break-even, trailing stops and time exits: always off here.
EXITS_OFF = {"part_pct": 0.0, "part_frac": 0.5, "be": 0.0, "trail_pct": 0.0, "trail_after_pct": 0.0, "max_hold": 0.0}
LEGS = ("breakout",)
KINDS = ("breakout",)


def valid(c: dict) -> bool:
    if c["sl_pct"] <= 0:
        return False
    if c["last_entry"] <= c.get("or_start", 0) + c["or_min"]:
        return False
    return True


def default_combo(**kw) -> dict:
    c = dict(DEFAULTS)
    c.update(kw)
    return c


def simulate(b: Bars, f: Features, combos: list[dict], record: bool = False, regime_kw: dict | None = None,
             cost_pct: float = 0.0):
    """cost_pct: round-trip trading costs as % of the entry price, taken off every trade (0 = none)."""
    with np.errstate(invalid="ignore"):
        return _simulate(b, f, combos, record, regime_kw, cost_pct)


def _simulate(b, f, combos, record, regime_kw, cost_pct=0.0):
    C, D = len(combos), len(b.days)
    P = params_array(combos, KEYS)
    P.update({k: np.full((C, 1), v) for k, v in EXITS_OFF.items()})
    orm = P["or_min"][:, 0].astype(int)
    ors = P["or_start"][:, 0].astype(int)
    ore = ors + orm                                  # first bar after the range
    H, L, _ = opening_range(f, orm, ors)
    SQUARE_OFF = b.session.square_off
    ok_day = f.valid_day[None, :] & np.isfinite(H) & np.isfinite(L) & (H > L)
    book = Book(C, D, P, record, cost_pct)
    reg = rg.classify(f.er, f.volr, **(regime_kw or {})) if record else None
    sh = (C, D)
    ntr = np.zeros(sh, np.int16)

    for t in range(int(ore.min()), SQUARE_OFF):
        O, Hb, Lb, Cb = b.o[:, t], b.h[:, t], b.l[:, t], b.c[:, t]
        fin = np.isfinite(Cb)
        book.step(t, O, Hb, Lb, Cb, fin)
        if t == SQUARE_OFF - 1:
            book.square_off(t, b.cf[:, t])
            break
        started = ok_day & (t >= ore[:, None]) & fin
        if not started.any():
            continue
        prevC = b.cf[:, t - 1]
        side = np.where(started & (Cb > H) & (prevC <= H), 1,
                        np.where(started & (Cb < L) & (prevC >= L), -1, 0)).astype(np.int8)
        go = (side != 0) & (t < P["last_entry"]) & (book.pos == 0) & (ntr < P["max_trades"])
        if not go.any():
            continue
        fill = np.broadcast_to(Cb, sh)
        stop = fill * (1 - side * P["sl_pct"] / 100)
        meta = None
        if record:
            meta = {"regime": reg[:, t], "level": np.where(side > 0, H, L), "range_high": H, "range_low": L,
                    "leg": np.zeros(sh), "kind": np.zeros(sh), "breakout_t": np.full(sh, float(t))}
        ntr += book.open(go, side, fill, stop, t, meta=meta)
    return book


def label_trades(t: dict) -> dict:
    """Adds 'setup' (breakout / reversal) to a recorded trade table, from the 'leg' column."""
    if t and "leg" in t:
        t["setup"] = np.where(t["leg"] > 0, "reversal", "breakout").astype(object)
    return t
