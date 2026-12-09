"""Setup B: ORB reversal after a failed retest.

Sequence, for an upside breakout (mirror for the downside):
  1. Breakout: a bar crosses above the range high (+ buffer), close or wick mode, as in setup A.
  2. Extension: price travels at least `min_move` ATR beyond the level (0 = any).
  3. Retest: price comes back to within `rt_tol` ATR of the level; each separate touch counts.
     At least `min_retests` touches are required, on bars BEFORE the failure bar (a bar that slices
     straight through the level is a failure without a retest).
  4. Failure: the first bar that closes back inside the range by `fail_buf` ATR below the level
     (previous close still outside), with an optional
     rejection candle (reject 1: bearish candle, reject 2: also closes in the bottom third of its range)
     and optional volume (failure-bar volume >= vol_mult x average opening-range bar volume).
  5. Confirmation (confirm 1): the next bar closes below the failure bar's close.
  6. Entry short at that close. The whole setup must complete within `window` minutes of the breakout,
     else it expires; a breakout of the opposite side restarts the logic.
Stop (sl_type): 0 extreme made since the breakout (+ 0.02 ATR), 1 sl_val ATR beyond the breakout level,
  2 sl_val x ATR from entry, 3 sl_val %, 4 sl_val points, 5 swing of the sl_val bars before entry.
Target (tgt_type): 0 tgt_r x risk, 1 opposite side of the opening range, 2 none (exit by stop/trail/time/EOD).
Re-arm: after a trade closes (or a setup expires) a NEW breakout starts a new setup; max `max_trades`/day.
"""
from __future__ import annotations

import numpy as np

from ..data import Bars
from . import regime as rg
from .engine import SQUARE_OFF, Book, params_array, pick
from .features import Features, opening_range

KEYS = ("or_min", "trig", "buf", "min_move", "rt_tol", "window", "min_retests", "fail_buf", "reject", "confirm",
        "vol_mult", "sl_type", "sl_val", "max_risk", "tgt_type", "tgt_r", "part_r", "part_frac", "be", "trail_r",
        "trail_after", "max_hold", "last_entry", "max_trades")
DEFAULTS = {"or_min": 15, "trig": 0, "buf": 0.0, "min_move": 0.1, "rt_tol": 0.05, "window": 60, "min_retests": 1,
            "fail_buf": 0.0, "reject": 0, "confirm": 0, "vol_mult": 0.0, "sl_type": 0, "sl_val": 0.0,
            "max_risk": 0.0, "tgt_type": 0, "tgt_r": 2.0, "part_r": 0.0, "part_frac": 0.5, "be": 0,
            "trail_r": 0.0, "trail_after": 1.0, "max_hold": 0, "last_entry": 255, "max_trades": 3}
SL_NAMES = {0: "extreme since breakout", 1: "ATR beyond breakout level", 2: "ATR", 3: "percent", 4: "points",
            5: "swing (bars)"}
TGT_NAMES = {0: "R multiple", 1: "opposite side of range", 2: "none (stop/trail/time/EOD)"}


def valid(c: dict) -> bool:
    if c["last_entry"] <= c["or_min"]:
        return False
    if c["tgt_type"] != 0 and c["tgt_r"] != DEFAULTS["tgt_r"]:
        return False                       # tgt_r only matters for R targets
    return True


def simulate(b: Bars, f: Features, combos: list[dict], record: bool = False, regime_kw: dict | None = None):
    with np.errstate(invalid="ignore"):
        return _simulate(b, f, combos, record, regime_kw)


def _simulate(b, f, combos, record, regime_kw):
    C, D = len(combos), len(b.days)
    P = params_array(combos, KEYS)
    orm = P["or_min"][:, 0].astype(int)
    H, L, orvol = opening_range(f, orm)
    atr = f.atr[None, :]
    up_lv, dn_lv = H + P["buf"] * atr, L - P["buf"] * atr
    ok_day = f.valid_day[None, :] & np.isfinite(H) & np.isfinite(L) & (H > L)
    book = Book(C, D, P, atr, record)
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

    for t in range(int(orm.min()), SQUARE_OFF):
        O, Hb, Lb, Cb, V = b.o[:, t], b.h[:, t], b.l[:, t], b.c[:, t], b.v[:, t]
        fin = np.isfinite(Cb)
        book.step(t, O, Hb, Lb, Cb, fin)
        if t == SQUARE_OFF - 1:
            book.square_off(t, b.cf[:, t])
            break
        active = ok_day & (t >= orm[:, None]) & fin & (book.pos == 0)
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
            moved |= p1 & ((ext - lv) * s >= P["min_move"] * atr)
            tol = P["rt_tol"] * atr
            touch = p1 & moved & np.where(s > 0, Lb <= lv + tol, Hb >= lv - tol)
            prior_touches = touches.copy()          # the failure must follow a retest on an EARLIER bar
            touches = np.where(touch & ~in_touch, touches + 1, touches)
            in_touch = np.where(p1, touch, in_touch)
            fb = P["fail_buf"] * atr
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
                moved = np.where(new, (ext - lv) * s >= P["min_move"] * atr, moved)
                touches = np.where(new, 0, touches)
                in_touch = np.where(new, False, in_touch)
                t0 = np.where(new, t, t0)
                phase = np.where(new, 1, phase)

        go &= (ntr < P["max_trades"]) & (t < P["last_entry"])
        if not go.any():
            continue
        side = -s
        fill = np.broadcast_to(Cb, go.shape)
        v = P["sl_val"]
        swing_lo = pick(v, {n: f.swing_lo[n][:, t] for n in f.swing_lo}, f.swing_lo[10][:, t])
        swing_hi = pick(v, {n: f.swing_hi[n][:, t] for n in f.swing_hi}, f.swing_hi[10][:, t])
        stop = pick(P["sl_type"], {
            0: ext + s * 0.02 * atr,
            1: lv + s * v * atr,
            2: fill - side * v * atr,
            3: fill * (1 - side * v / 100),
            4: fill - side * v,
            5: np.where(side > 0, swing_lo, swing_hi),
        }, np.nan)
        tt = P["tgt_type"]
        risk = (fill - stop) * side
        target = pick(tt, {0: fill + side * P["tgt_r"] * risk, 1: np.where(side > 0, H, L)}, side * np.inf)
        meta = None
        if record:
            meta = {"regime": reg[:, t], "level": lv, "range_high": H, "range_low": L,
                    "breakout_t": t0.astype(float), "retests": touches.astype(float)}
        opened = book.open(go, side, fill, stop, t, target=target, meta=meta)
        ntr += opened
        phase = np.where(go, 0, phase)
    return book


def default_combo(**kw) -> dict:
    c = dict(DEFAULTS)
    c.update(kw)
    return c
