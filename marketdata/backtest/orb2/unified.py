"""ORB strategy: breakout and reversal as ONE strategy on ONE opening range.

The opening range is the high / low of `or_min` minutes from bar `or_start` (0 = the session open; MCX can also
use a later range such as 18:30). Times are bar indices of the symbol's session. Every distance is a % of price.

One position at a time. The day is a sequence of trades, each held until its stop, target, management exit or the
square-off; `max_trades` and `last_entry` are shared by both kinds of trade.

Breakout (the range level crossed, `trig` close / wick, + `buf_pct` %)
  A breakout trade (when `brk` = 1) follows the break: immediately, after `confirm` further closes, or after a
  pullback to the level (`entry` 1), with the volume / chase / direction filters. As setup A (breakout.py).

Reversal: the breakout failed (when `rev` = 1). Two hints:
  1. Stop-and-reverse: a BREAKOUT trade is stopped out and the stop bar closes back inside the range
     -> a reversal trade the other way at that close, straight away (no further conditions).
  2. Back inside while flat: after a breakout (traded or not, e.g. filtered out, or its trade already exited at the
     target), a candle closes back inside the range by `fail_buf_pct` %. Conditions:
       price first ran at least `min_move_pct` % beyond the level;
       at least `min_retests` separate retests to within `rt_tol_pct` % of the level before that candle;
       `reject` 1: the candle closes against the breakout, 2: also in its far third;
       `rev_confirm` 1: enter one candle later, only if that candle closes further in the reversal direction.
     A return that fails these conditions does not end the breakout: a later return can still qualify.
  A close back inside while a trade is open is not a hint (the trade is held to its own exit).
  A break of the OTHER side of the range is a new breakout (a breakout trade), not a reversal.
Entries are at the bar's close (wick breakouts: at the level / open). If a breakout and a reversal signal fall on
the same bar, the breakout is taken.
Stop: `sl_pct` % from entry. Target: `tgt_pct` % from entry (0 = none). Exits: engine.Book.
Trades carry `leg` (0 breakout, 1 reversal) and `kind` (0 breakout, 1 reversal on a close back inside,
2 stop-and-reverse).
"""
from __future__ import annotations

import numpy as np

from ..data import Bars
from . import regime as rg
from .engine import STOP, Book, params_array, pick
from .features import Features, opening_range

KEYS = ("or_min", "or_start", "trig", "buf_pct",
        "brk", "confirm", "entry", "pb_tol_pct", "pb_window", "pb_inval_pct", "vol_mult", "max_dist_pct", "direction",
        "rev", "min_move_pct", "min_retests", "rt_tol_pct", "fail_buf_pct", "reject", "rev_confirm",
        "sl_pct", "tgt_pct", "part_pct", "part_frac", "be", "trail_pct", "trail_after_pct", "max_hold",
        "last_entry", "max_trades")
DEFAULTS = {"or_min": 15, "or_start": 0, "trig": 0, "buf_pct": 0.0,
            "brk": 1, "confirm": 0, "entry": 0, "pb_tol_pct": 0.05, "pb_window": 30, "pb_inval_pct": 0.2,
            "vol_mult": 0.0, "max_dist_pct": 0.0, "direction": 0,
            "rev": 1, "min_move_pct": 0.0, "min_retests": 0, "rt_tol_pct": 0.05, "fail_buf_pct": 0.0, "reject": 0,
            "rev_confirm": 0,
            "sl_pct": 0.5, "tgt_pct": 1.0, "part_pct": 0.0, "part_frac": 0.5, "be": 0, "trail_pct": 0.0,
            "trail_after_pct": 0.5, "max_hold": 0, "last_entry": 255, "max_trades": 2}
LEGS = ("breakout", "reversal")
KINDS = ("breakout", "back inside", "stop-and-reverse")


def valid(c: dict) -> bool:
    if not (c["brk"] or c["rev"]):
        return False
    if c["trig"] == 1 and c["confirm"] > 0:
        return False                       # confirmation closes only make sense for close breakouts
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
    orm = P["or_min"][:, 0].astype(int)
    ors = P["or_start"][:, 0].astype(int)
    ore = ors + orm                                  # first bar after the range
    H, L, orvol = opening_range(f, orm, ors)
    SQUARE_OFF = b.session.square_off
    up_lv, dn_lv = H * (1 + P["buf_pct"] / 100), L * (1 - P["buf_pct"] / 100)
    ok_day = f.valid_day[None, :] & np.isfinite(H) & np.isfinite(L) & (H > L)
    book = Book(C, D, P, record, cost_pct)
    reg = rg.classify(f.er, f.volr, **(regime_kw or {})) if record else None
    sh = (C, D)

    brk_on, rev_on = P["brk"] > 0, P["rev"] > 0
    trig_close = P["trig"] == 0
    imm_mode = (P["entry"] == 0) & (P["confirm"] == 0)

    # breakout-trade state (as breakout.py): 0 idle, 1 waiting confirmation closes, 2 waiting pullback
    phase = np.zeros(sh, np.int8)
    sig = np.zeros(sh, np.int8)
    sig_lv = np.full(sh, np.nan)
    cnt = np.zeros(sh, np.int16)
    pb_touch = np.zeros(sh, bool)
    pb_dead = np.zeros(sh, np.int32)
    # the latest breakout of the range (whether traded or not), for the reversal
    ep = np.zeros(sh, np.int8)               # +1 up, -1 down, 0 none / used up
    ep_lv = np.full(sh, np.nan)
    ep_t = np.zeros(sh, np.int32)
    ext = np.full(sh, np.nan)
    moved = np.zeros(sh, bool)
    touches = np.zeros(sh, np.int16)
    in_touch = np.zeros(sh, bool)
    rwait = np.zeros(sh, bool)               # reversal waiting for its follow-through candle
    rw_side = np.zeros(sh, np.int8)
    rw_c = np.full(sh, np.nan)
    rw_lv = np.full(sh, np.nan)
    rw_t = np.zeros(sh, np.int32)
    leg = np.zeros(sh, np.int8)              # open position: 1 breakout, 2 reversal
    lvl_open = np.full(sh, np.nan)           # level of the open breakout trade
    ntr = np.zeros(sh, np.int16)

    for t in range(int(ore.min()), SQUARE_OFF):
        O, Hb, Lb, Cb, V = b.o[:, t], b.h[:, t], b.l[:, t], b.c[:, t], b.v[:, t]
        fin = np.isfinite(Cb)
        was_open = (book.pos != 0) & (book.ent_t < t) & fin
        was_side = book.pos.copy()
        was_leg = leg.copy()
        book.step(t, O, Hb, Lb, Cb, fin)
        if t == SQUARE_OFF - 1:
            book.square_off(t, b.cf[:, t])
            break
        closed = was_open & (book.pos == 0)
        stopped = closed & (book.last_reason == STOP) & (was_leg == 1)   # breakout trade stopped out
        leg = np.where(closed, 0, leg)

        started = ok_day & (t >= ore[:, None]) & fin
        if not started.any():
            continue
        prevC = b.cf[:, t - 1]
        inside = (Cb < up_lv) & (Cb > dn_lv)

        # ---- breakout tracking (every bar after the range, in a trade or not)
        upx = started & np.where(trig_close, Cb > up_lv, Hb > up_lv) & (prevC <= up_lv)
        dnx = started & np.where(trig_close, Cb < dn_lv, Lb < dn_lv) & (prevC >= dn_lv)
        nside = np.where(upx & ~dnx, 1, np.where(dnx & ~upx, -1, 0)).astype(np.int8)
        brk_bar = nside != 0
        fresh = brk_bar & (nside != ep)          # first break, or the other side: a new breakout
        ep = np.where(brk_bar, nside, ep)
        ep_lv = np.where(nside > 0, up_lv, np.where(nside < 0, dn_lv, ep_lv))
        ep_t = np.where(fresh, t, ep_t)
        ext = np.where(fresh, np.where(nside > 0, Hb, Lb), ext)
        moved = np.where(fresh, False, moved)
        touches = np.where(fresh, 0, touches)
        in_touch = np.where(fresh, False, in_touch)
        rwait &= ~brk_bar                        # a new break cancels a pending follow-through
        live = started & (ep != 0)
        ext = np.where(live, np.where(ep > 0, np.fmax(ext, Hb), np.fmin(ext, Lb)), ext)
        moved |= live & ((ext - ep_lv) * ep >= P["min_move_pct"] / 100 * ep_lv)
        tol = ep_lv * P["rt_tol_pct"] / 100
        touch = live & ~brk_bar & moved & np.where(ep > 0, Lb <= ep_lv + tol, Hb >= ep_lv - tol)
        prior = touches.copy()                   # retests must come on bars BEFORE the failure bar
        touches = np.where(touch & ~in_touch, touches + 1, touches)
        in_touch = np.where(live, touch, in_touch)
        fb = ep_lv * P["fail_buf_pct"] / 100
        back_in = live & ~brk_bar & inside & np.where(
            ep > 0, (Cb < ep_lv - fb) & (prevC >= ep_lv - fb), (Cb > ep_lv + fb) & (prevC <= ep_lv + fb))

        window = started & (t < P["last_entry"])
        flat = book.pos == 0

        # ---- breakout trade
        can = window & flat & brk_on & (ntr < P["max_trades"])
        go_b = np.zeros(sh, bool)
        imm = np.zeros(sh, bool)
        lvl = np.full(sh, np.nan)
        bside = np.zeros(sh, np.int8)
        if can.any():
            go_p = np.zeros(sh, bool)
            ph1 = can & (phase == 1)
            if ph1.any():
                beyond = np.where(sig > 0, Cb > sig_lv, Cb < sig_lv)
                cnt = np.where(ph1 & beyond, cnt + 1, cnt)
                phase = np.where(ph1 & ~beyond, 0, phase)
                go_p |= ph1 & beyond & (cnt >= P["confirm"])
            ph2 = can & (phase == 2)
            if ph2.any():
                ptol = sig_lv * P["pb_tol_pct"] / 100
                pb_touch |= ph2 & np.where(sig > 0, Lb <= sig_lv + ptol, Hb >= sig_lv - ptol)
                go2 = ph2 & pb_touch & np.where(sig > 0, Cb > sig_lv, Cb < sig_lv)
                inv = sig_lv * P["pb_inval_pct"] / 100
                dead = ph2 & ~go2 & ((t >= pb_dead) | np.where(sig > 0, Cb < sig_lv - inv, Cb > sig_lv + inv))
                phase = np.where(dead, 0, phase)
                go_p |= go2
            ph0 = can & (phase == 0)
            ns = nside
            vm = P["vol_mult"]
            ns = np.where((vm <= 0) | (V >= vm * orvol), ns, 0)
            dr = P["direction"]
            ns = np.where((dr == 0) | (ns == dr), ns, 0)
            new = ph0 & (ns != 0)
            lvl = np.where(ns > 0, up_lv, dn_lv)
            imm = new & imm_mode
            to_conf = new & (P["confirm"] > 0) & (P["entry"] == 0)
            to_pb = new & (P["entry"] == 1)
            if (to_conf | to_pb).any():
                sig = np.where(to_conf | to_pb, ns, sig)
                sig_lv = np.where(to_conf | to_pb, lvl, sig_lv)
                cnt = np.where(to_conf, 0, cnt)
                pb_touch = np.where(to_pb, False, pb_touch)
                pb_dead = np.where(to_pb, t + P["pb_window"].astype(np.int32), pb_dead)
                phase = np.where(to_conf, 1, np.where(to_pb, 2, phase))
            go_b = imm | go_p
            bside = np.where(imm, ns, sig).astype(np.int8)
            lvl = np.where(imm, lvl, sig_lv)
            if go_b.any():
                wick_fill = np.where(bside > 0, np.fmax(lvl, O), np.fmin(lvl, O))
                fill = np.where(imm & ~trig_close, wick_fill, Cb)
                md = P["max_dist_pct"]
                far = (md > 0) & ((fill - lvl) * bside > md / 100 * lvl)
                go_b &= ~far
                phase = np.where(go_p | (imm & far), 0, phase)
                if go_b.any():
                    stop = fill * (1 - bside * P["sl_pct"] / 100)
                    meta = None
                    if record:
                        meta = {"regime": reg[:, t], "level": lvl, "range_high": H, "range_low": L,
                                "leg": np.zeros(sh), "kind": np.zeros(sh), "breakout_t": ep_t.astype(float)}
                    opened = book.open(go_b, bside, fill, stop, t, meta=meta)
                    ntr += opened
                    leg = np.where(opened, 1, leg)
                    lvl_open = np.where(opened, lvl, lvl_open)
                    wk = opened & imm & ~trig_close & np.where(bside > 0, Lb <= book.stop, Hb >= book.stop)
                    if wk.any():                 # wick entry stopped on its own bar
                        book.stop_now(wk, t)
                        leg = np.where(wk, 0, leg)
                        stopped |= wk
                        was_side = np.where(wk, bside, was_side)
                    go_b = opened & ~wk

        # ---- reversal trade
        can_r = window & (book.pos == 0) & rev_on & (ntr < P["max_trades"]) & ~go_b
        if not can_r.any():
            continue
        rside = np.zeros(sh, np.int8)
        rlv = np.full(sh, np.nan)
        kind = np.zeros(sh)
        # 1. stop-and-reverse: the breakout trade was stopped and the bar closed back inside the range
        sr = can_r & stopped & inside
        rside = np.where(sr, -was_side, rside).astype(np.int8)
        rlv = np.where(sr, lvl_open, rlv)
        kind = np.where(sr, 2, kind)
        # 2a. follow-through candle of an earlier failure
        p2 = can_r & ~sr & rwait
        conf = p2 & np.where(rw_side > 0, Cb > rw_c, Cb < rw_c)
        rwait &= ~p2                              # confirmed or not, the wait is over
        rside = np.where(conf, rw_side, rside).astype(np.int8)
        rlv = np.where(conf, rw_lv, rlv)
        kind = np.where(conf, 1, kind)
        # 2b. close back inside while flat
        rng = Hb - Lb
        rej1 = (Cb - O) * ep < 0
        rej2 = rej1 & np.where(ep > 0, (Cb - Lb) <= rng / 3, (Hb - Cb) <= rng / 3)
        rej_ok = pick(P["reject"], {0: np.ones_like(rej1), 1: rej1, 2: rej2}, True)
        fail = can_r & ~sr & ~p2 & back_in & moved & (prior >= P["min_retests"]) & rej_ok
        now = fail & (P["rev_confirm"] == 0)
        wait = fail & (P["rev_confirm"] > 0)
        if wait.any():
            rwait |= wait
            rw_side = np.where(wait, -ep, rw_side).astype(np.int8)
            rw_c = np.where(wait, Cb, rw_c)
            rw_lv = np.where(wait, ep_lv, rw_lv)
            rw_t = np.where(wait, ep_t, rw_t)
        rside = np.where(now, -ep, rside).astype(np.int8)
        rlv = np.where(now, ep_lv, rlv)
        kind = np.where(now, 1, kind)
        brk_t = np.where(conf, rw_t, ep_t)
        ep = np.where(sr | fail, 0, ep)          # this breakout has been used for a reversal
        go_r = sr | conf | now
        if not go_r.any():
            continue
        fill = np.broadcast_to(Cb, sh)
        stop = fill * (1 - rside * P["sl_pct"] / 100)
        meta = None
        if record:
            meta = {"regime": reg[:, t], "level": rlv, "range_high": H, "range_low": L,
                    "leg": np.ones(sh), "kind": kind, "breakout_t": brk_t.astype(float)}
        opened = book.open(go_r, rside, fill, stop, t, meta=meta)
        ntr += opened
        leg = np.where(opened, 2, leg)
    return book


def label_trades(t: dict) -> dict:
    """Adds 'setup' (breakout / reversal) to a recorded trade table, from the 'leg' column."""
    if t and "leg" in t:
        t["setup"] = np.where(t["leg"] > 0, "reversal", "breakout").astype(object)
    return t
