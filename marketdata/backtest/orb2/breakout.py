"""Setup A: ORB breakout continuation.

Signal: a bar crosses beyond the opening range (+ buffer in ATR):
  close mode  the bar closes beyond the level, and the previous close was not beyond it
  wick mode   the bar trades beyond the level (intrabar entry at the level, or at the open on a gap)
Optional confirmations: signal-bar volume >= vol_mult x average opening-range bar volume,
`confirm` further closes beyond the level, allowed direction.
Entry:
  entry 0  immediately (signal-bar close, or the level for wick mode)
  entry 1  pullback: after the signal wait up to `pb_window` minutes for price to come back within
           `pb_tol` ATR of the level, then enter on the first close back beyond the level
           (the setup is cancelled by a close `pb_inval` ATR back inside the range)
  Skipped when the entry is more than `max_dist` ATR beyond the level (chasing).
Stop (sl_type): 0 opposite side of the range, 1 range midpoint, 2 sl_val x ATR, 3 sl_val %,
  4 sl_val points, 5 lowest low / highest high of the sl_val bars before entry,
  6 pullback structure (extreme of the pullback; entry 1 only).
Exits come from engine.Book (target in R, partial, break-even, trailing, time exit, square-off).
Re-entry: after a trade closes the module waits for a NEW crossing; at most `max_trades` per day.
"""
from __future__ import annotations

import numpy as np

from ..data import Bars
from . import regime as rg
from .engine import SQUARE_OFF, Book, params_array, pick
from .features import Features, opening_range

KEYS = ("or_min", "trig", "buf", "confirm", "entry", "pb_tol", "pb_window", "pb_inval", "vol_mult", "max_dist",
        "direction", "sl_type", "sl_val", "max_risk", "tgt_r", "part_r", "part_frac", "be", "trail_r",
        "trail_after", "max_hold", "last_entry", "max_trades")
DEFAULTS = {"or_min": 15, "trig": 0, "buf": 0.0, "confirm": 0, "entry": 0, "pb_tol": 0.05, "pb_window": 30,
            "pb_inval": 0.15, "vol_mult": 0.0, "max_dist": 0.0, "direction": 0, "sl_type": 2, "sl_val": 0.25,
            "max_risk": 0.0, "tgt_r": 2.0, "part_r": 0.0, "part_frac": 0.5, "be": 0, "trail_r": 0.0,
            "trail_after": 1.0, "max_hold": 0, "last_entry": 180, "max_trades": 3}
SL_NAMES = {0: "opposite side of range", 1: "range midpoint", 2: "ATR", 3: "percent", 4: "points",
            5: "swing (bars)", 6: "pullback structure"}


def valid(c: dict) -> bool:
    if c["trig"] == 1 and c["confirm"] > 0:
        return False                       # confirmation closes only make sense for close breakouts
    if c["sl_type"] == 6 and c["entry"] != 1:
        return False
    if c["last_entry"] <= c["or_min"]:
        return False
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

    phase = np.zeros((C, D), np.int8)          # 0 idle, 1 waiting confirmations, 2 waiting pullback
    sig = np.zeros((C, D), np.int8)
    sig_lv = np.full((C, D), np.nan)
    cnt = np.zeros((C, D), np.int16)
    pb_touch = np.zeros((C, D), bool)
    pb_ext = np.full((C, D), np.nan)
    pb_dead = np.zeros((C, D), np.int32)
    ntr = np.zeros((C, D), np.int16)
    trig_close = P["trig"] == 0
    imm_mode = (P["entry"] == 0) & (P["confirm"] == 0)

    for t in range(int(orm.min()), SQUARE_OFF):
        O, Hb, Lb, Cb, V = b.o[:, t], b.h[:, t], b.l[:, t], b.c[:, t], b.v[:, t]
        fin = np.isfinite(Cb)
        book.step(t, O, Hb, Lb, Cb, fin)
        if t == SQUARE_OFF - 1:
            book.square_off(t, b.cf[:, t])
            break
        can = ok_day & (t >= orm[:, None]) & (t < P["last_entry"]) & (ntr < P["max_trades"]) & fin & (book.pos == 0)
        if not can.any():
            continue
        prevC = b.cf[:, t - 1]
        go_p = np.zeros((C, D), bool)

        # waiting for confirmation closes
        ph1 = can & (phase == 1)
        if ph1.any():
            beyond = np.where(sig > 0, Cb > sig_lv, Cb < sig_lv)
            cnt = np.where(ph1 & beyond, cnt + 1, cnt)
            phase = np.where(ph1 & ~beyond, 0, phase)
            go_p |= ph1 & beyond & (cnt >= P["confirm"])
        # waiting for a pullback to the level
        ph2 = can & (phase == 2)
        if ph2.any():
            pb_ext = np.where(ph2, np.where(sig > 0, np.fmin(pb_ext, Lb), np.fmax(pb_ext, Hb)), pb_ext)
            tol = P["pb_tol"] * atr
            pb_touch |= ph2 & np.where(sig > 0, Lb <= sig_lv + tol, Hb >= sig_lv - tol)
            go2 = ph2 & pb_touch & np.where(sig > 0, Cb > sig_lv, Cb < sig_lv)
            inv = P["pb_inval"] * atr
            dead = ph2 & ~go2 & ((t >= pb_dead) | np.where(sig > 0, Cb < sig_lv - inv, Cb > sig_lv + inv))
            phase = np.where(dead, 0, phase)
            go_p |= go2

        # new crossings
        ph0 = can & (phase == 0)
        upx = np.where(trig_close, Cb > up_lv, Hb > up_lv) & (prevC <= up_lv)
        dnx = np.where(trig_close, Cb < dn_lv, Lb < dn_lv) & (prevC >= dn_lv)
        nside = np.where(upx & ~dnx, 1, np.where(dnx & ~upx, -1, 0)).astype(np.int8)
        vm = P["vol_mult"]
        nside = np.where((vm <= 0) | (V >= vm * orvol), nside, 0)
        dr = P["direction"]
        nside = np.where((dr == 0) | (nside == dr), nside, 0)
        new = ph0 & (nside != 0)
        lvl = np.where(nside > 0, up_lv, dn_lv)
        imm = new & imm_mode
        to_conf = new & (P["confirm"] > 0) & (P["entry"] == 0)
        to_pb = new & (P["entry"] == 1)
        if (to_conf | to_pb).any():
            sig = np.where(to_conf | to_pb, nside, sig)
            sig_lv = np.where(to_conf | to_pb, lvl, sig_lv)
            cnt = np.where(to_conf, 0, cnt)
            pb_touch = np.where(to_pb, False, pb_touch)
            pb_ext = np.where(to_pb, np.nan, pb_ext)
            pb_dead = np.where(to_pb, t + P["pb_window"].astype(np.int32), pb_dead)
            phase = np.where(to_conf, 1, np.where(to_pb, 2, phase))

        go = imm | go_p
        if not go.any():
            continue
        side = np.where(imm, nside, sig)
        lv = np.where(imm, lvl, sig_lv)
        wick_fill = np.where(side > 0, np.fmax(lv, O), np.fmin(lv, O))
        fill = np.where(imm & ~trig_close, wick_fill, Cb)
        md = P["max_dist"]
        far = (md > 0) & ((fill - lv) * side > md * atr)
        go &= ~far
        phase = np.where(go_p | (imm & far), 0, phase)
        if not go.any():
            continue

        v = P["sl_val"]
        swing_lo = pick(v, {n: f.swing_lo[n][:, t] for n in f.swing_lo}, f.swing_lo[10][:, t])
        swing_hi = pick(v, {n: f.swing_hi[n][:, t] for n in f.swing_hi}, f.swing_hi[10][:, t])
        stop = pick(P["sl_type"], {
            0: np.where(side > 0, L, H),
            1: (H + L) / 2,
            2: fill - side * v * atr,
            3: fill * (1 - side * v / 100),
            4: fill - side * v,
            5: np.where(side > 0, swing_lo, swing_hi),
            6: pb_ext - side * 0.02 * atr,
        }, np.nan)
        meta = None
        if record:
            meta = {"regime": reg[:, t], "level": lv, "range_high": H, "range_low": L}
        opened = book.open(go, side, fill, stop, t, meta=meta)
        ntr += opened
        wk = opened & imm & ~trig_close & np.where(side > 0, Lb <= book.stop, Hb >= book.stop)
        book.stop_now(wk, t)
    return book


def default_combo(**kw) -> dict:
    c = dict(DEFAULTS)
    c.update(kw)
    return c
