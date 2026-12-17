"""ORB strategy (setup key "orb"): opening range breakout, then a reversal when the breakout fails. One opening range,
one position at a time, at most one breakout trade and one reversal trade a day.

The opening range is the high / low of `or_min` minutes from bar `or_start` (0 = the session open; MCX can also
use a later range such as 18:30). Times are bar indices of the symbol's session. Every distance is a % of price.

Breakout (the day's first break only): a 1-minute candle closes above the range high (long) or below the range low
  (short), having closed at or inside it on the bar before -> a trade at that close. Later breaks are not traded.
Reversal (the breakout stalls in a consolidation, then breaks it the other way): from the breakout candle on, a
  consolidation box is found automatically with the Darvas box rule (CONFIRM = 3 candles, fixed; no setting), anywhere
  on the chart: inside or outside the opening range. Long breakout (a short one is the mirror):
    1 box top          the highest high since the breakout candle (included), confirmed when CONFIRM candles in a
                       row fail to make a higher high. A higher high restarts the count.
    2 box bottom       the lowest low after the top, confirmed when CONFIRM candles in a row fail to make a lower low
                       (counted from that low). A high above the top before the box is complete restarts at step 1.
    3 box break        after the box is complete: a close below the box bottom -> the reversal (short) at that close;
                       a breakout trade still open is closed at the same close (exit reason "reverse"). A close above
                       the box top = the breakout is moving on: a new box starts at step 1 from that candle.
  Short breakout: the box bottom comes first (lows), then the top (highs); a close above the top -> reversal long.
  The breakout trade keeps its own stop and target meanwhile (a stopped breakout can still be reversed). No reversal
  after the breakout trade reached its target (the breakout worked). A reversal needs the breakout to have been traded.
Entry cut-off: `last_entry` > 0 = no new trade (either kind) from that bar on; 0 = none (trades can open until the
  bar before the square-off). The optimiser sets it (optimize.auto_cutoff).
Exits: the stop-loss, the target or the square-off, whichever comes first (engine.Book; no partial booking,
  break-even, trailing stop or time exit). Breakout trades use `sl_pct` / `tgt_pct`, reversal trades
  `rev_sl_pct` / `rev_tgt_pct` (all % from the entry price).
Trades carry `leg` (0 breakout, 1 reversal), `kind` (0 breakout, 1 consolidation break), `breakout_t` (bar of the
day's breakout) and, for reversals, `cons_t` (bar of the box's first extreme), `box_high` / `box_low`.
"""
from __future__ import annotations

import numpy as np

from ..data import Bars
from . import regime as rg
from .engine import TARGET, Book, params_array
from .features import Features, opening_range

KEYS = ("or_min", "or_start", "sl_pct", "tgt_pct", "rev_sl_pct", "rev_tgt_pct", "last_entry")
DEFAULTS = {"or_min": 15, "or_start": 0, "sl_pct": 0.5, "tgt_pct": 1.0, "rev_sl_pct": 0.5, "rev_tgt_pct": 1.0,
            "last_entry": 0}
CONFIRM = 3                                          # Darvas box: candles that confirm the box top / bottom
# The shared exit engine also supports partial booking, break-even, trailing stops and time exits: always off here.
EXITS_OFF = {"part_pct": 0.0, "part_frac": 0.5, "be": 0.0, "trail_pct": 0.0, "trail_after_pct": 0.0, "max_hold": 0.0}
LEGS = ("breakout", "reversal")
KINDS = ("breakout", "consolidation break")

# day state per (combination, day): no breakout trade yet / box top being confirmed / box bottom being confirmed /
# box complete, waiting for its break / finished (reversal taken, or the breakout worked)
NONE, TOP, BOTTOM, BOX, DONE = 0, 1, 2, 3, 4


def valid(c: dict) -> bool:
    if c["sl_pct"] <= 0 or c.get("rev_sl_pct", 1) <= 0:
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
    SQUARE_OFF = b.session.square_off
    ok_day = f.valid_day[None, :] & np.isfinite(H) & np.isfinite(L) & (H > L)
    book = Book(C, D, P, record, cost_pct)
    reg = rg.classify(f.er, f.volr, **(regime_kw or {})) if record else None
    sh = (C, D)
    seen = np.zeros(sh, bool)                        # the day's first break has happened (traded or not)
    state = np.zeros(sh, np.int8)
    bdir = np.zeros(sh, np.int8)                     # direction of the day's breakout trade
    brk_t = np.full(sh, -1, np.int32)
    # Darvas box, in breakout-direction prices (a short breakout's prices are negated, so the same rule works):
    # top = extreme in the breakout direction, bot = extreme the other way
    top = np.full(sh, np.nan)
    bot = np.full(sh, np.nan)
    top_t = np.full(sh, -1, np.int32)                # bar of the box top (chart)
    n_top = np.zeros(sh, np.int32)                   # candles since the top without a new top
    n_bot = np.zeros(sh, np.int32)                   # candles since the lowest low after the top without a lower one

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
        up = bdir > 0
        hp = np.where(up, Hb, -Lb)                   # this candle in breakout-direction prices
        lp = np.where(up, Lb, -Hb)
        cp = np.where(up, Cb, -Cb)

        # ---- the breakout trade reached its target on this bar: it worked, no reversal today
        waiting = (state == TOP) | (state == BOTTOM) | (state == BOX)
        hit = waiting & (prev_pos == bdir) & (book.pos == 0) & (book.last_reason == TARGET)
        state = np.where(hit, DONE, state).astype(np.int8)
        s0 = np.where(started, state, NONE)          # each candle is handled in the state it started in

        # ---- box complete: a close beyond the bottom = the reversal; beyond the top = a new box from here
        rev = (s0 == BOX) & (cp < bot)
        if rev.any():
            go = rev & can
            rside = (-bdir).astype(np.int8)
            book.close_now(go & (book.pos != 0) & (book.pos == bdir), fill, t)    # close the breakout if open
            meta = None
            if record:
                bh, bl = np.where(up, top, -bot), np.where(up, bot, -top)        # back to real prices
                meta = {"regime": reg[:, t], "level": np.where(rside > 0, bh, bl), "range_high": H, "range_low": L,
                        "leg": np.ones(sh), "kind": np.ones(sh), "breakout_t": brk_t.astype(float),
                        "cons_t": top_t.astype(float), "box_high": bh, "box_low": bl}
            stop = fill * (1 - rside * P["rev_sl_pct"] / 100)
            book.open(go, rside, fill, stop, t, meta=meta, tgt_pct=P["rev_tgt_pct"])
            state = np.where(rev, DONE, state).astype(np.int8)
        new_top = ((s0 == BOX) & (cp > top)) | (((s0 == TOP) | (s0 == BOTTOM)) & (hp > top))
        # ---- box top being confirmed: no higher high for CONFIRM candles; track the lowest low after the top
        a = (s0 == TOP) & ~new_top
        lower = a & ~(lp >= bot)                     # also true while bot is still NaN
        bot = np.where(lower, lp, bot)
        n_bot = np.where(lower, 0, np.where(a, n_bot + 1, n_bot))
        n_top = np.where(a, n_top + 1, n_top)
        to_bottom = a & (n_top >= CONFIRM)
        state = np.where(to_bottom, BOTTOM, state).astype(np.int8)
        # ---- box bottom being confirmed: no lower low for CONFIRM candles (counted from that low)
        c_ = ((s0 == BOTTOM) & ~new_top) | to_bottom
        low2 = (s0 == BOTTOM) & ~new_top & (lp < bot)
        bot = np.where(low2, lp, bot)
        n_bot = np.where(low2, 0, np.where((s0 == BOTTOM) & ~new_top, n_bot + 1, n_bot))
        state = np.where(c_ & (n_bot >= CONFIRM), BOX, state).astype(np.int8)
        # ---- a new top (breakout moving on): the box starts again from this candle
        if new_top.any():
            state = np.where(new_top, TOP, state).astype(np.int8)
            top = np.where(new_top, hp, top)
            top_t = np.where(new_top, t, top_t)
            bot = np.where(new_top, np.nan, bot)
            n_top = np.where(new_top, 0, n_top)
            n_bot = np.where(new_top, 0, n_bot)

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
            bdir = np.where(opened, bside, bdir).astype(np.int8)
            brk_t = np.where(opened, t, brk_t)
            state = np.where(opened, TOP, state).astype(np.int8)          # the box top starts at the breakout candle
            top = np.where(opened, np.where(bside > 0, Hb, -Lb), top)
            top_t = np.where(opened, t, top_t)
            bot = np.where(opened, np.nan, bot)
            n_top = np.where(opened, 0, n_top)
            n_bot = np.where(opened, 0, n_bot)
    return book


def label_trades(t: dict) -> dict:
    """Adds 'setup' (breakout / reversal) to a recorded trade table, from the 'leg' column."""
    if t and "leg" in t:
        t["setup"] = np.where(t["leg"] > 0, "reversal", "breakout").astype(object)
    return t
