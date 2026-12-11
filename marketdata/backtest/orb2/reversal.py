"""Setup B: ORB reversal after a failed retest.

The opening range is the high / low of `or_min` minutes from bar `or_start` (0 = the session open;
MCX commodities can also use a later range, e.g. 18:30). Times are bar indices of the symbol's session.

Every distance is a percentage of price, never ATR: distances around the level are % of the level's price,
stop / target / partial / trailing are % of the entry (or best) price.

Sequence, for an upside breakout (mirror for the downside):
  1. Breakout: a bar crosses above the range high (+ `buf_pct` %), close or wick mode, as in setup A.
  2. Extension: price travels at least `min_move_pct` % beyond the level (0 = any).
  3. Retest: price comes back to within `rt_tol_pct` % of the level; each separate touch counts.
     At least `min_retests` touches are required, on bars BEFORE the failure bar (a bar that slices
     straight through the level is a failure without a retest).
  4. Failure: the first bar that closes back inside the range by `fail_buf_pct` % below the level
     (previous close still outside), with an optional
     rejection candle (reject 1: bearish candle, reject 2: also closes in the bottom third of its range)
     and optional volume (failure-bar volume >= vol_mult x average opening-range bar volume).
  5. Confirmation (confirm 1): the next bar closes below the failure bar's close.
  6. Entry short at that close. The whole setup must complete within `window` minutes of the breakout,
     else it expires; a breakout of the opposite side restarts the logic.
Stop: `sl_pct` % from the entry price. Target: `tgt_pct` % from entry (0 = none: exit by stop/trail/time/EOD).
Re-arm: after a trade closes (or a setup expires) a NEW breakout starts a new setup; max `max_trades`/day.
"""
from __future__ import annotations

import numpy as np

from ..data import Bars
from . import regime as rg
from .engine import Book, params_array, pick
from .features import Features, opening_range

KEYS = ("or_min", "or_start", "trig", "buf_pct", "min_move_pct", "rt_tol_pct", "window", "min_retests", "fail_buf_pct",
        "reject", "confirm", "vol_mult", "sl_pct", "tgt_pct", "part_pct", "part_frac", "be", "trail_pct",
        "trail_after_pct", "max_hold", "last_entry", "max_trades")
DEFAULTS = {"or_min": 15, "or_start": 0, "trig": 0, "buf_pct": 0.0, "min_move_pct": 0.2, "rt_tol_pct": 0.05,
            "window": 60, "min_retests": 1, "fail_buf_pct": 0.0, "reject": 0, "confirm": 0, "vol_mult": 0.0,
            "sl_pct": 0.5, "tgt_pct": 1.0, "part_pct": 0.0, "part_frac": 0.5, "be": 0, "trail_pct": 0.0,
            "trail_after_pct": 0.5, "max_hold": 0, "last_entry": 255, "max_trades": 3}


def valid(c: dict) -> bool:
    if c["last_entry"] <= c.get("or_start", 0) + c["or_min"]:
        return False
    if c["sl_pct"] <= 0:
        return False
    return True


def simulate(b: Bars, f: Features, combos: list[dict], record: bool = False, regime_kw: dict | None = None,
             cost_pct: float = 0.0):
    """cost_pct: round-trip trading costs as % of the entry price, taken off every trade (0 = none)."""
    with np.errstate(invalid="ignore"):
        return _simulate(b, f, combos, record, regime_kw, cost_pct)


def _simulate(b, f, combos, record, regime_kw, cost_pct=0.0):
    C, D = len(combos), len(b.days)
    P = params_array(combos, KEYS)
    orm = P["or_min"][:, 0].astype(int)
    ors = P["or_start"][:, 0].astype(int)            # bar the opening range starts at (0 = session open)
    ore = ors + orm                                  # first bar after the range
    H, L, orvol = opening_range(f, orm, ors)
    SQUARE_OFF = b.session.square_off
    up_lv, dn_lv = H * (1 + P["buf_pct"] / 100), L * (1 - P["buf_pct"] / 100)
    ok_day = f.valid_day[None, :] & np.isfinite(H) & np.isfinite(L) & (H > L)
    book = Book(C, D, P, record, cost_pct)
    reg = rg.classify(f.er, f.volr, **(regime_kw or {})) if record else None

    phase = np.zeros((C, D), np.int8)          # 0 watching, 1 broken out (waiting retest + failure), 2 confirm
    s = np.zeros((C, D), np.int8)              # breakout direction
    lv = np.full((C, D), np.nan)
    ext = np.full((C, D), np.nan)              # extreme in the breakout direction since the breakout
    moved = np.zeros((C, D), bool)
    touches = np.zeros((C, D), np.int16)
    in_touch = np.zeros((C, D), bool)
    t0 = np.zeros((C, D), np.int32)
    fail_c = np.full((C, D), np.nan)
    ntr = np.zeros((C, D), np.int16)
    trig_close = P["trig"] == 0

    for t in range(int(ore.min()), SQUARE_OFF):
        O, Hb, Lb, Cb, V = b.o[:, t], b.h[:, t], b.l[:, t], b.c[:, t], b.v[:, t]
        fin = np.isfinite(Cb)
        book.step(t, O, Hb, Lb, Cb, fin)
        if t == SQUARE_OFF - 1:
            book.square_off(t, b.cf[:, t])
            break
        active = ok_day & (t >= ore[:, None]) & fin & (book.pos == 0)
        if not active.any():
            continue
        prevC = b.cf[:, t - 1]
        go = np.zeros((C, D), bool)

        # phase 2: waiting for the confirmation bar
        p2 = active & (phase == 2)
        if p2.any():
            conf = np.where(s > 0, Cb < fail_c, Cb > fail_c)
            go |= p2 & conf
            phase = np.where(p2 & ~conf, 0, phase)      # no follow-through: setup over

        # phase 1: broken out, track extension / retests / failure
        p1 = active & (phase == 1)
        if p1.any():
            ext = np.where(p1, np.where(s > 0, np.fmax(ext, Hb), np.fmin(ext, Lb)), ext)
            moved |= p1 & ((ext - lv) * s >= P["min_move_pct"] / 100 * lv)
            tol = lv * P["rt_tol_pct"] / 100
            touch = p1 & moved & np.where(s > 0, Lb <= lv + tol, Hb >= lv - tol)
            prior_touches = touches.copy()          # the failure must follow a retest on an EARLIER bar
            touches = np.where(touch & ~in_touch, touches + 1, touches)
            in_touch = np.where(p1, touch, in_touch)
            fb = lv * P["fail_buf_pct"] / 100
            # the failure is the first close back inside after holding outside (a crossing, not a state)
            back_in = np.where(s > 0, (Cb < lv - fb) & (prevC >= lv - fb), (Cb > lv + fb) & (prevC <= lv + fb))
            rng = Hb - Lb
            rej1 = (Cb - O) * s < 0
            rej2 = rej1 & np.where(s > 0, (Cb - Lb) <= rng / 3, (Hb - Cb) <= rng / 3)
            rej_ok = pick(P["reject"], {0: np.ones_like(rej1), 1: rej1, 2: rej2}, True)
            vm = P["vol_mult"]
            vol_ok = (vm <= 0) | (V >= vm * orvol)
            fail = p1 & (prior_touches >= P["min_retests"]) & back_in & rej_ok & vol_ok & (t < P["last_entry"])
            now = fail & (P["confirm"] == 0)
            go |= now
            to2 = fail & (P["confirm"] > 0)
            fail_c = np.where(to2, Cb, fail_c)
            phase = np.where(to2, 2, phase)
            # expiry, or a break of the other side of the range ends the setup
            other = np.where(s > 0, Cb < dn_lv, Cb > up_lv)
            expire = p1 & ~fail & ((t - t0 > P["window"]) | other | (t >= P["last_entry"]))
            phase = np.where(expire, 0, phase)

        # phase 0: new breakouts start a setup
        p0 = active & (phase == 0) & (t < P["last_entry"]) & (ntr < P["max_trades"])
        if p0.any():
            upx = np.where(trig_close, Cb > up_lv, Hb > up_lv) & (prevC <= up_lv)
            dnx = np.where(trig_close, Cb < dn_lv, Lb < dn_lv) & (prevC >= dn_lv)
            ns = np.where(upx & ~dnx, 1, np.where(dnx & ~upx, -1, 0)).astype(np.int8)
            new = p0 & (ns != 0)
            if new.any():
                s = np.where(new, ns, s)
                lv = np.where(new, np.where(ns > 0, up_lv, dn_lv), lv)
                ext = np.where(new, np.where(ns > 0, Hb, Lb), ext)
                moved = np.where(new, (ext - lv) * s >= P["min_move_pct"] / 100 * lv, moved)
                touches = np.where(new, 0, touches)
                in_touch = np.where(new, False, in_touch)
                t0 = np.where(new, t, t0)
                phase = np.where(new, 1, phase)

        go &= (ntr < P["max_trades"]) & (t < P["last_entry"])
        if not go.any():
            continue
        side = -s
        fill = np.broadcast_to(Cb, go.shape)
        stop = fill * (1 - side * P["sl_pct"] / 100)
        meta = None
        if record:
            meta = {"regime": reg[:, t], "level": lv, "range_high": H, "range_low": L,
                    "breakout_t": t0.astype(float), "retests": touches.astype(float)}
        opened = book.open(go, side, fill, stop, t, meta=meta)
        ntr += opened
        phase = np.where(go, 0, phase)
    return book


def default_combo(**kw) -> dict:
    c = dict(DEFAULTS)
    c.update(kw)
    return c
