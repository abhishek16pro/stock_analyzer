"""Opening Range Breakout with retest and reversal.

Per stock, per day (all days at once, vectorised):

1. Opening range: high H and low L of the bars from `or_start` for `or_minutes`.
   Days whose range width (% of L) is outside [min_range_pct, max_range_pct] are skipped.
   Optional day filters, computed from the previous `lookback_days` sessions only (no look-ahead):
   relative volume of the opening range, range width vs the average daily range, gap direction,
   and an allowed breakout direction.
2. Breakout: the first bar after the range (before `last_entry`) that closes above H
   (`breakout_on="close"`) or trades above H (`"wick"`), plus an optional buffer; same for L.
3. Trade 1 (the breakout trade), in the breakout direction:
   - entry_mode "breakout": enter immediately (close of the breakout bar, or the level for "wick").
   - entry_mode "retest": wait for price to come back to the level (within `retest_tolerance_pct`)
     and enter on the first close back beyond the level (continuation after the retest).
   Stop: "range" = other side of the opening range, "mid" = range midpoint, "pct" / "points" from entry.
   Target: "rr" = multiple of the risk, "pct", "points", or "none" (hold to square-off).
4. Retest: if price retraces to the breakout level and then continues, the trade is simply held
   (it is flagged `retested` for analysis).
5. Reversal: if the breakout fails, trade 1 is closed and trade 2 is opened in the opposite direction.
   `reversal_trigger` "stop" = trade 1's stop is hit (stop-and-reverse);
   "inside" = a bar closes back inside the range by `reversal_buffer_pct` (exits trade 1 at that close).
   Trade 2 has its own stop ("extreme" = the high/low made since the breakout, "pct", "points")
   and target. At most one reversal per day. No new entries after `last_entry`.
6. Everything open is closed at `square_off`.

Fill rules (conservative): a stop and a target inside the same 1-minute bar count as the stop;
stops fill at the stop price or worse when the bar opens beyond it; exits are checked from the bar
after the entry bar. Costs are charged per side as a % of turnover (brokerage + taxes + slippage).
"""
from __future__ import annotations

import warnings
from dataclasses import asdict, dataclass, fields
from math import floor

import numpy as np

from .data import SESSION_BARS, Bars, minute_index

BIG = 10**6

REASONS = ("target", "stop", "reversal", "eod")      # trade exit reasons (index = code)
KINDS = ("breakout", "reversal")
OPTIONS = {
    "gap_filter": ("any", "with", "against"),
    "direction": ("both", "long", "short"),
    "breakout_on": ("close", "wick"),
    "entry_mode": ("breakout", "retest"),
    "sl_type": ("range", "mid", "pct", "points"),
    "target_type": ("rr", "pct", "points", "none"),
    "reversal_trigger": ("stop", "inside"),
    "rev_sl_type": ("extreme", "pct", "points"),
    "rev_target_type": ("rr", "pct", "points", "none"),
}


@dataclass
class ORBParams:
    # opening range
    or_start: str = "09:15"
    or_minutes: int = 15
    min_range_pct: float = 0.0
    max_range_pct: float = 100.0
    # day filters (use prior days only; 0 = off)
    lookback_days: int = 14              # history for the relative filters below
    min_rel_volume: float = 0.0          # opening-range volume / its average over lookback_days
    min_range_adr: float = 0.0           # opening-range width / average daily range (high-low) of lookback_days
    max_range_adr: float = 0.0
    gap_filter: str = "any"              # any | with | against : first breakout vs the opening gap direction
    min_gap_pct: float = 0.0             # |gap| needed when gap_filter is with/against
    direction: str = "both"              # both | long | short : allowed first-breakout direction
    # breakout + entry
    breakout_on: str = "close"           # close | wick
    breakout_buffer_pct: float = 0.0
    entry_mode: str = "breakout"         # breakout | retest
    retest_tolerance_pct: float = 0.05
    # trade 1 exits
    sl_type: str = "range"               # range | mid | pct | points
    sl_value: float = 0.0
    target_type: str = "rr"              # rr | pct | points | none
    target_value: float = 2.0
    # reversal (trade 2)
    reversal: bool = True
    reversal_trigger: str = "stop"       # stop | inside
    reversal_buffer_pct: float = 0.0
    rev_sl_type: str = "extreme"         # extreme | pct | points
    rev_sl_value: float = 0.0
    rev_target_type: str = "rr"          # rr | pct | points | none
    rev_target_value: float = 2.0
    # session
    last_entry: str = "14:30"
    square_off: str = "15:15"
    # sizing + costs
    capital_per_trade: float = 100_000.0
    cost_pct_per_side: float = 0.05      # brokerage + STT + exchange + GST + stamp + slippage, % of turnover

    @classmethod
    def from_dict(cls, d: dict | None) -> "ORBParams":
        d = dict(d or {})
        names = {f.name: f for f in fields(cls)}
        unknown = set(d) - set(names)
        if unknown:
            raise ValueError(f"Unknown parameters: {sorted(unknown)}")
        kw = {}
        for k, v in d.items():
            t = type(getattr(cls, k)) if hasattr(cls, k) else str
            if t is bool:
                kw[k] = v if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes", "on")
            elif t is int:
                kw[k] = int(float(v))
            else:
                kw[k] = t(v)
        p = cls(**kw)
        p.validate()
        return p

    def to_dict(self) -> dict:
        return asdict(self)

    def validate(self) -> None:
        for name, opts in OPTIONS.items():
            if getattr(self, name) not in opts:
                raise ValueError(f"{name} must be one of {opts}")
        a = minute_index(self.or_start)
        if not 0 <= a < SESSION_BARS:
            raise ValueError("or_start must be within 09:15-15:29")
        if self.or_minutes < 1 or a + self.or_minutes >= minute_index(self.last_entry):
            raise ValueError("opening range must end before last_entry")
        if minute_index(self.last_entry) >= minute_index(self.square_off):
            raise ValueError("last_entry must be before square_off")
        if minute_index(self.square_off) > SESSION_BARS:
            raise ValueError("square_off must be at or before 15:30")
        if self.sl_type in ("pct", "points") and self.sl_value <= 0:
            raise ValueError("sl_value must be > 0 for pct/points stops")
        if self.rev_sl_type in ("pct", "points") and self.rev_sl_value <= 0:
            raise ValueError("rev_sl_value must be > 0 for pct/points stops")
        if self.target_type != "none" and self.target_value <= 0:
            raise ValueError("target_value must be > 0")
        if self.lookback_days < 1:
            raise ValueError("lookback_days must be >= 1")
        if self.capital_per_trade <= 0:
            raise ValueError("capital_per_trade must be > 0")


# ------------------------------------------------------------------ vector helpers

def _first_true(mask: np.ndarray, start: np.ndarray, stop) -> np.ndarray:
    """Per row, first column index in [start, stop) where mask is True, else BIG."""
    cols = np.arange(mask.shape[1])[None, :]
    stop = np.asarray(stop)
    m = mask & (cols >= start[:, None]) & (cols < (stop[:, None] if stop.ndim else stop))
    idx = m.argmax(axis=1)
    hit = m[np.arange(len(idx)), idx]
    return np.where(hit, idx, BIG)


def _take(a: np.ndarray, idx: np.ndarray) -> np.ndarray:
    """a[row, idx[row]] with BIG-safe indexing (NaN where idx is BIG)."""
    safe = np.clip(idx, 0, a.shape[1] - 1)
    out = a[np.arange(len(idx)), safe]
    return np.where(idx < BIG, out, np.nan)


def _rolling_prior_mean(x: np.ndarray, n: int) -> np.ndarray:
    """Mean of the previous n values (excluding the current one), NaN until n are available."""
    out = np.full(len(x), np.nan)
    if len(x) <= n:
        return out
    c = np.concatenate([[0.0], np.cumsum(np.nan_to_num(x))])
    cnt = np.concatenate([[0], np.cumsum(np.isfinite(x))])
    s = c[n:-1] - c[:-n - 1]
    k = cnt[n:-1] - cnt[:-n - 1]
    with np.errstate(invalid="ignore", divide="ignore"):
        out[n:] = np.where(k >= max(1, n // 2), s / k, np.nan)
    return out


def _day_features(b: Bars, a: int, k: int, n: int) -> dict[str, np.ndarray]:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        day_range = np.nanmax(b.h, axis=1) - np.nanmin(b.l, axis=1)
        or_vol = np.nansum(b.v[:, a:k], axis=1)
    prev_close = np.concatenate([[np.nan], b.cf[:-1, -1]])
    first_open = b.o[np.arange(len(b.days)), np.argmax(np.isfinite(b.o), axis=1)] if len(b.days) else np.zeros(0)
    with np.errstate(invalid="ignore", divide="ignore"):
        return {
            "adr": _rolling_prior_mean(day_range, n),
            "rel_vol": or_vol / _rolling_prior_mean(or_vol, n),
            "gap_pct": (first_open / prev_close - 1) * 100,
        }


def _stop_level(kind: str, value: float, side, entry, H, L):
    if kind == "range":
        return np.where(side > 0, L, H)
    if kind == "mid":
        return (H + L) / 2
    if kind == "pct":
        return entry * (1 - side * value / 100)
    return entry - side * value            # points


def _target_level(kind: str, value: float, side, entry, stop):
    if kind == "none":
        return np.where(side > 0, np.inf, -np.inf)
    if kind == "rr":
        return entry + side * value * np.abs(entry - stop)
    if kind == "pct":
        return entry * (1 + side * value / 100)
    return entry + side * value            # points


def _exit_scan(b: Bars, side, entry_i, stop, target, sq_i, inside_mask=None):
    """Find the exit of an open position. Returns (exit_i, exit_px, reason_code)."""
    s = side[:, None]
    stop_hit = ((s > 0) & (b.l <= stop[:, None])) | ((s < 0) & (b.h >= stop[:, None]))
    tgt_hit = ((s > 0) & (b.h >= target[:, None])) | ((s < 0) & (b.l <= target[:, None]))
    start = np.where(entry_i < BIG, entry_i + 1, BIG)
    i_sl = _first_true(stop_hit, start, sq_i)
    i_tp = _first_true(tgt_hit, start, sq_i)
    i_in = _first_true(inside_mask, start, sq_i) if inside_mask is not None else np.full(len(side), BIG)
    x = np.minimum(np.minimum(i_sl, i_tp), i_in)

    reason = np.full(len(side), 3)                       # eod
    reason = np.where((x < BIG) & (i_in == x), 2, reason)
    reason = np.where((x < BIG) & (i_tp == x), 0, reason)
    reason = np.where((x < BIG) & (i_sl == x), 1, reason)  # stop wins ties (conservative)

    o_x = _take(b.o, x)
    stop_px = np.where(side > 0, np.fmin(stop, o_x), np.fmax(stop, o_x))   # gap through the stop
    px = np.where(reason == 1, stop_px, np.nan)
    px = np.where(reason == 0, target, px)
    px = np.where(reason == 2, _take(b.c, x), px)
    eod_i = np.full(len(side), sq_i - 1)
    px = np.where(reason == 3, b.cf[np.arange(len(side)), eod_i], px)
    x = np.where(reason == 3, eod_i, x)
    return x, px, reason


# ------------------------------------------------------------------ simulation

def simulate(b: Bars, p: ORBParams) -> dict[str, np.ndarray]:
    """Run the strategy on every day of `b`. Returns column arrays, one row per trade."""
    if b.session.name != "NSE":
        raise ValueError(f"ORB v1 trades the NSE session only ({b.symbol} is {b.session.name}); use ORB Lab")
    D = len(b.days)
    if D == 0:
        return _empty()
    rows = np.arange(D)
    a = minute_index(p.or_start)
    k = a + p.or_minutes
    le_i = minute_index(p.last_entry)
    sq_i = minute_index(p.square_off)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        H = np.nanmax(b.h[:, a:k], axis=1)
        L = np.nanmin(b.l[:, a:k], axis=1)
    valid = np.isfinite(H) & np.isfinite(L) & (L > 0)
    width = np.where(valid, (H - L) / np.where(L > 0, L, 1) * 100, np.nan)
    valid &= (width >= p.min_range_pct) & (width <= p.max_range_pct) & (H > L)
    gap = None
    if p.min_rel_volume > 0 or p.min_range_adr > 0 or p.max_range_adr > 0 or p.gap_filter != "any":
        f = _day_features(b, a, k, p.lookback_days)
        with np.errstate(invalid="ignore"):
            if p.min_rel_volume > 0:
                valid &= f["rel_vol"] >= p.min_rel_volume
            if p.min_range_adr > 0:
                valid &= (H - L) / f["adr"] >= p.min_range_adr
            if p.max_range_adr > 0:
                valid &= (H - L) / f["adr"] <= p.max_range_adr
            gap = f["gap_pct"]
            if p.gap_filter != "any":
                valid &= np.abs(gap) >= max(p.min_gap_pct, 1e-9)

    buf = p.breakout_buffer_pct / 100
    up_lv, dn_lv = H * (1 + buf), L * (1 - buf)
    if p.breakout_on == "close":
        up, dn = b.c > up_lv[:, None], b.c < dn_lv[:, None]
    else:
        up, dn = b.h > up_lv[:, None], b.l < dn_lv[:, None]
    start = np.where(valid, k, BIG)
    iu, idn = _first_true(up, start, le_i), _first_true(dn, start, le_i)
    side = np.where(iu < idn, 1, np.where(idn < iu, -1, 0))   # same-bar double break -> skip
    if p.direction != "both":
        side = np.where(side == (1 if p.direction == "long" else -1), side, 0)
    if p.gap_filter != "any":
        want = np.sign(gap) * (1 if p.gap_filter == "with" else -1)
        side = np.where(side == want, side, 0)
    kb = np.where(side != 0, np.minimum(iu, idn), BIG)
    lv = np.where(side > 0, up_lv, dn_lv)

    if p.breakout_on == "close":
        fill_b = _take(b.c, kb)
    else:
        o_k = _take(b.o, kb)
        fill_b = np.where(side > 0, np.fmax(lv, o_k), np.fmin(lv, o_k))

    s2 = side[:, None]
    rb = p.reversal_buffer_pct / 100
    inside = ((s2 > 0) & (b.c < (H * (1 - rb))[:, None])) | ((s2 < 0) & (b.c > (L * (1 + rb))[:, None]))
    use_inside = p.reversal and p.reversal_trigger == "inside"

    # ---- trade 1 entry
    rev_i = np.full(D, BIG)            # reversal entry index (when trade 1 never starts, retest mode)
    rev_px = np.full(D, np.nan)
    if p.entry_mode == "breakout":
        e1, P1 = kb, fill_b
    else:
        tol = p.retest_tolerance_pct / 100
        touch = ((s2 > 0) & (b.l <= (lv * (1 + tol))[:, None])) | ((s2 < 0) & (b.h >= (lv * (1 - tol))[:, None]))
        after_b = np.where(kb < BIG, kb + 1, BIG)
        r_i = _first_true(touch, after_b, le_i)
        cont = ((s2 > 0) & (b.c > lv[:, None])) | ((s2 < 0) & (b.c < lv[:, None]))
        e_i = _first_true(cont, r_i, le_i)
        # the setup fails before a continuation entry -> no trade 1 (maybe a reversal)
        v_stop = _stop_level(p.sl_type, p.sl_value, side, lv, H, L)
        v_hit = ((s2 > 0) & (b.l <= v_stop[:, None])) | ((s2 < 0) & (b.h >= v_stop[:, None]))
        fail_mask = inside if use_inside else v_hit
        f_i = _first_true(fail_mask, after_b, np.minimum(e_i, le_i))
        failed = f_i < BIG
        e1 = np.where(failed, BIG, e_i)
        P1 = _take(b.c, e1)
        if p.reversal:
            o_f = _take(b.o, f_i)
            v_fill = np.where(side > 0, np.fmin(v_stop, o_f), np.fmax(v_stop, o_f))
            rev_i = np.where(failed, f_i, BIG)
            rev_px = np.where(failed, v_fill if not use_inside else _take(b.c, f_i), np.nan)

    has1 = (e1 < BIG) & np.isfinite(P1)
    e1 = np.where(has1, e1, BIG)
    SL1 = _stop_level(p.sl_type, p.sl_value, side, P1, H, L)
    # a stop on the wrong side of the entry (e.g. range stop after a big gap) is not tradeable
    has1 &= np.where(side > 0, SL1 < P1, SL1 > P1)
    e1 = np.where(has1, e1, BIG)
    TP1 = _target_level(p.target_type, p.target_value, side, P1, SL1)
    x1, X1, R1 = _exit_scan(b, np.where(has1, side, 1), e1, SL1, TP1, sq_i, inside if use_inside else None)

    tol = p.retest_tolerance_pct / 100
    touch1 = ((s2 > 0) & (b.l <= (lv * (1 + tol))[:, None])) | ((s2 < 0) & (b.h >= (lv * (1 - tol))[:, None]))
    retested1 = (_first_true(touch1, np.where(has1, e1 + 1, BIG), x1 + 1) < BIG) | (p.entry_mode == "retest")

    # ---- reversal (trade 2)
    if p.reversal:
        trig = 2 if use_inside else 1
        from_t1 = has1 & (R1 == trig) & (x1 < le_i)
        rev_i = np.where(from_t1, x1, rev_i)
        rev_px = np.where(from_t1, X1, rev_px)
    has2 = (rev_i < BIG) & (rev_i < le_i) & np.isfinite(rev_px)
    side2 = -side
    cols = np.arange(SESSION_BARS)[None, :]
    span = (cols >= kb[:, None]) & (cols <= rev_i[:, None])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        ext_hi = np.nanmax(np.where(span, b.h, np.nan), axis=1)
        ext_lo = np.nanmin(np.where(span, b.l, np.nan), axis=1)
    if p.rev_sl_type == "extreme":
        SL2 = np.where(side2 < 0, ext_hi * (1 + p.rev_sl_value / 100), ext_lo * (1 - p.rev_sl_value / 100))
    else:
        SL2 = _stop_level(p.rev_sl_type, p.rev_sl_value, side2, rev_px, H, L)
    has2 &= np.where(side2 > 0, SL2 < rev_px, SL2 > rev_px)
    e2 = np.where(has2, rev_i, BIG)
    TP2 = _target_level(p.rev_target_type, p.rev_target_value, side2, rev_px, SL2)
    x2, X2, R2 = _exit_scan(b, np.where(has2, side2, 1), e2, SL2, TP2, sq_i)

    # ---- assemble trades
    t1 = _trades(b, p, rows[has1], 0, side[has1], e1[has1], P1[has1], SL1[has1], TP1[has1],
                 x1[has1], X1[has1], R1[has1], retested1[has1], H[has1], L[has1])
    t2 = _trades(b, p, rows[has2], 1, side2[has2], e2[has2], rev_px[has2], SL2[has2], TP2[has2],
                 x2[has2], X2[has2], R2[has2], np.zeros(has2.sum(), bool), H[has2], L[has2])
    out = {key: np.concatenate([t1[key], t2[key]]) for key in t1}
    order = np.lexsort((out["entry_i"], out["day"]))
    return {key: v[order] for key, v in out.items()}


def _trades(b, p, rows, kind, side, ei, entry, stop, target, xi, exit_px, reason, retested, H, L):
    qty = np.maximum(1, np.floor(p.capital_per_trade / entry)).astype(np.int64) if len(entry) else np.zeros(0, np.int64)
    gross = (exit_px - entry) * side * qty
    costs = p.cost_pct_per_side / 100 * qty * (entry + exit_px)
    pnl = gross - costs
    risk = np.abs(entry - stop)
    return {
        "day": b.days[rows], "kind": np.full(len(rows), kind), "side": side.astype(np.int64),
        "entry_i": ei.astype(np.int64), "entry": entry, "stop": stop,
        "target": np.where(np.isfinite(target), target, np.nan),
        "exit_i": xi.astype(np.int64), "exit": exit_px, "reason": reason.astype(np.int64),
        "retested": retested.astype(bool), "qty": qty, "pnl": pnl,
        "pnl_pct": pnl / (qty * entry) * 100,
        "r": np.where(risk > 0, (exit_px - entry) * side / np.where(risk > 0, risk, 1), 0.0),
        "range_high": H, "range_low": L,
    }


def _empty() -> dict[str, np.ndarray]:
    f, i = np.zeros(0), np.zeros(0, np.int64)
    return {"day": i, "kind": i, "side": i, "entry_i": i, "entry": f, "stop": f, "target": f, "exit_i": i,
            "exit": f, "reason": i, "retested": np.zeros(0, bool), "qty": i, "pnl": f, "pnl_pct": f, "r": f,
            "range_high": f, "range_low": f}
