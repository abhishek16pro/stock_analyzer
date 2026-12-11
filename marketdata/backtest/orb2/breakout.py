"""Setup A: ORB breakout continuation.

The opening range is the high / low of `or_min` minutes from bar `or_start` (0 = the session open;
MCX commodities can also use a later range, e.g. 18:30). Times are bar indices of the symbol's session.

Every distance is a percentage of price, never ATR: distances around a level are % of that level's price,
stop / target / partial / trailing are % of the entry (or best) price.

Signal: a bar crosses beyond the opening range (+ `buf_pct` % buffer):
  close mode  the bar closes beyond the level, and the previous close was not beyond it
  wick mode   the bar trades beyond the level (intrabar entry at the level, or at the open on a gap)
Optional confirmations: signal-bar volume >= vol_mult x average opening-range bar volume,
`confirm` further closes beyond the level, allowed direction.
Entry:
  entry 0  immediately (signal-bar close, or the level for wick mode)
  entry 1  pullback: after the signal wait up to `pb_window` minutes for price to come back within
           `pb_tol_pct` % of the level, then enter on the first close back beyond the level
           (the setup is cancelled by a close `pb_inval_pct` % back inside the range)
  Skipped when the entry is more than `max_dist_pct` % beyond the level (chasing).
Stop: `sl_pct` % from the entry price. Target: `tgt_pct` % from entry (0 = none).
Exits come from engine.Book (target, partial, break-even, trailing, time exit, square-off).
Re-entry: after a trade closes the module waits for a NEW crossing; at most `max_trades` per day.
"""
from __future__ import annotations

import numpy as np

from ..data import Bars
from . import regime as rg
from .engine import Book, params_array
from .features import Features, opening_range

KEYS = ("or_min", "or_start", "trig", "buf_pct", "confirm", "entry", "pb_tol_pct", "pb_window", "pb_inval_pct",
        "vol_mult", "max_dist_pct", "direction", "sl_pct", "tgt_pct", "part_pct", "part_frac", "be", "trail_pct",
        "trail_after_pct", "max_hold", "last_entry", "max_trades")
DEFAULTS = {"or_min": 15, "or_start": 0, "trig": 0, "buf_pct": 0.0, "confirm": 0, "entry": 0, "pb_tol_pct": 0.05,
            "pb_window": 30, "pb_inval_pct": 0.2, "vol_mult": 0.0, "max_dist_pct": 0.0, "direction": 0,
            "sl_pct": 0.5, "tgt_pct": 1.0, "part_pct": 0.0, "part_frac": 0.5, "be": 0, "trail_pct": 0.0,
            "trail_after_pct": 0.5, "max_hold": 0, "last_entry": 180, "max_trades": 3}


def valid(c: dict) -> bool:
    if c["trig"] == 1 and c["confirm"] > 0:
        return False                       # confirmation closes only make sense for close breakouts
    if c["sl_pct"] <= 0:
        return False
    if c["last_entry"] <= c.get("or_start", 0) + c["or_min"]:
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

    phase = np.zeros((C, D), np.int8)          # 0 idle, 1 waiting confirmations, 2 waiting pullback
    sig = np.zeros((C, D), np.int8)
    sig_lv = np.full((C, D), np.nan)
    cnt = np.zeros((C, D), np.int16)
    pb_touch = np.zeros((C, D), bool)
    pb_dead = np.zeros((C, D), np.int32)
    ntr = np.zeros((C, D), np.int16)
    trig_close = P["trig"] == 0
    imm_mode = (P["entry"] == 0) & (P["confirm"] == 0)

    for t in range(int(ore.min()), SQUARE_OFF):
        O, Hb, Lb, Cb, V = b.o[:, t], b.h[:, t], b.l[:, t], b.c[:, t], b.v[:, t]
        fin = np.isfinite(Cb)
        book.step(t, O, Hb, Lb, Cb, fin)
        if t == SQUARE_OFF - 1:
            book.square_off(t, b.cf[:, t])
            break
        can = ok_day & (t >= ore[:, None]) & (t < P["last_entry"]) & (ntr < P["max_trades"]) & fin & (book.pos == 0)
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
            tol = sig_lv * P["pb_tol_pct"] / 100
            pb_touch |= ph2 & np.where(sig > 0, Lb <= sig_lv + tol, Hb >= sig_lv - tol)
            go2 = ph2 & pb_touch & np.where(sig > 0, Cb > sig_lv, Cb < sig_lv)
            inv = sig_lv * P["pb_inval_pct"] / 100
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
            pb_dead = np.where(to_pb, t + P["pb_window"].astype(np.int32), pb_dead)
            phase = np.where(to_conf, 1, np.where(to_pb, 2, phase))

        go = imm | go_p
        if not go.any():
            continue
        side = np.where(imm, nside, sig)
        lv = np.where(imm, lvl, sig_lv)
        wick_fill = np.where(side > 0, np.fmax(lv, O), np.fmin(lv, O))
        fill = np.where(imm & ~trig_close, wick_fill, Cb)
        md = P["max_dist_pct"]
        far = (md > 0) & ((fill - lv) * side > md / 100 * lv)
        go &= ~far
        phase = np.where(go_p | (imm & far), 0, phase)
        if not go.any():
            continue

        stop = fill * (1 - side * P["sl_pct"] / 100)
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
