"""ORB strategy (setup key "orb"): opening range breakout, then a reversal when the breakout fails. One opening range,
one position at a time, at most one breakout trade and one reversal trade a day.

The opening range is the high / low of `or_min` minutes from bar `or_start` (0 = the session open; MCX can also
use a later range such as 18:30). Times are bar indices of the symbol's session. Every distance is a % of price.

Breakout (the day's first break only): a 1-minute candle closes above the range high (long) or below the range low
  (short), having closed at or inside it on the bar before -> a trade at that close. Later breaks are not traded.
Reversal (a failed breakout that consolidates, then breaks the other way):
    1 back inside      after the breakout candle, a candle closes back inside the range (long breakout: below the
                       range high; short: above the range low). The breakout has failed.
    2 consolidation    that candle and the next `cons_bars` - 1 candles form the consolidation box (their highest
                       high and lowest low). A close back beyond the range on the breakout side while the box forms,
                       or after it formed, cancels it (the breakout is working again): wait for the next close inside.
    3 box break        the first candle after the box that closes beyond the box on the side OPPOSITE the breakout
                       (long breakout: below the box low; short: above the box high) -> the opposite trade at that
                       close. A breakout trade still open is closed at the same close (exit reason "reverse").
                       A break of the box on the breakout side is not traded.
  The breakout trade keeps its own stop and target meanwhile. No reversal after the breakout trade reached its
  target (the breakout worked). A reversal needs the breakout to have been traded.
Entry cut-off: `last_entry` > 0 = no new trade (either kind) from that bar on; 0 = none (trades can open until the
  bar before the square-off). The optimiser sets it (optimize.auto_cutoff).
Exits: the stop-loss, the target or the square-off, whichever comes first (engine.Book; no partial booking,
  break-even, trailing stop or time exit). Breakout trades use `sl_pct` / `tgt_pct`, reversal trades
  `rev_sl_pct` / `rev_tgt_pct` (all % from the entry price).
Trades carry `leg` (0 breakout, 1 reversal), `kind` (0 breakout, 1 consolidation break), `breakout_t` (bar of the
day's breakout) and, for reversals, `cons_t` (first bar of the consolidation), `box_high` / `box_low`.
"""
from __future__ import annotations

import numpy as np

from ..data import Bars
from . import regime as rg
from .engine import TARGET, Book, params_array
from .features import Features, opening_range

KEYS = ("or_min", "or_start", "sl_pct", "tgt_pct", "cons_bars", "rev_sl_pct", "rev_tgt_pct", "last_entry")
DEFAULTS = {"or_min": 15, "or_start": 0, "sl_pct": 0.5, "tgt_pct": 1.0, "cons_bars": 5, "rev_sl_pct": 0.5,
            "rev_tgt_pct": 1.0, "last_entry": 0}
CONS_MAX = 120                                       # longest consolidation (candles) the form accepts
# The shared exit engine also supports partial booking, break-even, trailing stops and time exits: always off here.
EXITS_OFF = {"part_pct": 0.0, "part_frac": 0.5, "be": 0.0, "trail_pct": 0.0, "trail_after_pct": 0.0, "max_hold": 0.0}
LEGS = ("breakout", "reversal")
KINDS = ("breakout", "consolidation break")

# day state per (combination, day): no breakout trade yet / breakout traded, waiting for a close back inside /
# consolidation box forming / box formed, waiting for its break / finished (reversal taken, or the breakout worked)
NONE, LIVE, CONS, READY, DONE = 0, 1, 2, 3, 4


def valid(c: dict) -> bool:
    if c["sl_pct"] <= 0 or c.get("rev_sl_pct", 1) <= 0 or not 1 <= int(c.get("cons_bars", 5)) <= CONS_MAX:
        return False
    if c.get("last_entry", 0) and c["last_entry"] <= c.get("or_start", 0) + c["or_min"]:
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
    nbox = P["cons_bars"].astype(int)
    SQUARE_OFF = b.session.square_off
    ok_day = f.valid_day[None, :] & np.isfinite(H) & np.isfinite(L) & (H > L)
    book = Book(C, D, P, record, cost_pct)
    reg = rg.classify(f.er, f.volr, **(regime_kw or {})) if record else None
    sh = (C, D)
    seen = np.zeros(sh, bool)                        # the day's first break has happened (traded or not)
    state = np.zeros(sh, np.int8)
    bdir = np.zeros(sh, np.int8)                     # direction of the day's breakout trade
    brk_t = np.full(sh, -1, np.int32)
    cons_t = np.full(sh, -1, np.int32)               # first bar of the consolidation
    ncons = np.zeros(sh, np.int32)                   # candles in the box so far
    box_hi = np.full(sh, np.nan)
    box_lo = np.full(sh, np.nan)

    for t in range(int(ore.min()), SQUARE_OFF):
        O, Hb, Lb, Cb = b.o[:, t], b.h[:, t], b.l[:, t], b.c[:, t]
        fin = np.isfinite(Cb)
        prev_pos = book.pos.copy()
        book.step(t, O, Hb, Lb, Cb, fin)
        if t == SQUARE_OFF - 1:
            book.square_off(t, b.cf[:, t])
            break
        started = ok_day & (t >= ore[:, None]) & fin
        if not started.any():
            continue
        can = (P["last_entry"] <= 0) | (t < P["last_entry"])
        fill = np.broadcast_to(Cb, sh)
        Hc, Lc = np.broadcast_to(Hb, sh), np.broadcast_to(Lb, sh)

        # ---- the breakout trade reached its target on this bar: it worked, no reversal today
        waiting = (state == LIVE) | (state == CONS) | (state == READY)
        hit = waiting & (prev_pos == bdir) & (book.pos == 0) & (book.last_reason == TARGET)
        state = np.where(hit, DONE, state).astype(np.int8)

        # ---- reversal: a close beyond the formed box, on the side opposite the breakout
        rev = started & (state == READY) & np.where(bdir > 0, Cb < box_lo, Cb > box_hi)
        if rev.any():
            go = rev & can
            rside = (-bdir).astype(np.int8)
            book.close_now(go & (book.pos != 0) & (book.pos == bdir), fill, t)    # close the breakout if open
            meta = None
            if record:
                meta = {"regime": reg[:, t], "level": np.where(rside > 0, box_hi, box_lo), "range_high": H,
                        "range_low": L, "leg": np.ones(sh), "kind": np.ones(sh), "breakout_t": brk_t.astype(float),
                        "cons_t": cons_t.astype(float), "box_high": box_hi.copy(), "box_low": box_lo.copy()}
            stop = fill * (1 - rside * P["rev_sl_pct"] / 100)
            book.open(go, rside, fill, stop, t, meta=meta, tgt_pct=P["rev_tgt_pct"])
            state = np.where(rev, DONE, state).astype(np.int8)

        # ---- the consolidation: cancelled by a close back beyond the range on the breakout side
        out = started & np.where(bdir > 0, Cb > H, Cb < L)
        state = np.where(((state == CONS) | (state == READY)) & out, LIVE, state).astype(np.int8)
        grow = started & (state == CONS)                                     # one more candle in the box
        box_hi = np.where(grow, np.fmax(box_hi, Hc), box_hi)
        box_lo = np.where(grow, np.fmin(box_lo, Lc), box_lo)
        ncons = np.where(grow, ncons + 1, ncons)
        inside = started & (state == LIVE) & (t > brk_t) & np.where(bdir > 0, Cb < H, Cb > L)
        if inside.any():                                                     # back inside: the box starts
            state = np.where(inside, CONS, state).astype(np.int8)
            cons_t = np.where(inside, t, cons_t)
            box_hi = np.where(inside, Hc, box_hi)
            box_lo = np.where(inside, Lc, box_lo)
            ncons = np.where(inside, 1, ncons)
        state = np.where((state == CONS) & (ncons >= nbox), READY, state).astype(np.int8)

        # ---- the day's first break: the breakout trade
        prevC = b.cf[:, t - 1]
        first = started & ~seen
        bside = np.where(first & (Cb > H) & (prevC <= H), 1,
                         np.where(first & (Cb < L) & (prevC >= L), -1, 0)).astype(np.int8)
        seen |= bside != 0
        go_b = (bside != 0) & can & (book.pos == 0)
        if go_b.any():
            meta = None
            if record:
                nan = np.full(sh, np.nan)
                meta = {"regime": reg[:, t], "level": np.where(bside > 0, H, L), "range_high": H, "range_low": L,
                        "leg": np.zeros(sh), "kind": np.zeros(sh), "breakout_t": np.full(sh, float(t)),
                        "cons_t": nan, "box_high": nan, "box_low": nan}
            stop = fill * (1 - bside * P["sl_pct"] / 100)
            opened = book.open(go_b, bside, fill, stop, t, meta=meta)
            state = np.where(opened, LIVE, state).astype(np.int8)
            bdir = np.where(opened, bside, bdir).astype(np.int8)
            brk_t = np.where(opened, t, brk_t)
    return book


def label_trades(t: dict) -> dict:
    """Adds 'setup' (breakout / reversal) to a recorded trade table, from the 'leg' column."""
    if t and "leg" in t:
        t["setup"] = np.where(t["leg"] > 0, "reversal", "breakout").astype(object)
    return t
