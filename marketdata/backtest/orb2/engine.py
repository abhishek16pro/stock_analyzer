"""Position engine shared by the ORB setups (breakout + reversal strategy, and the older single-setup modules).

The simulators step through the session one minute at a time, for an array of shape
(C combinations, D days) at once. This module holds the open positions and applies the exit rules.

Fill rules (conservative, because 1-minute OHLC cannot tell the order of events inside a bar):
  * Exits are checked from the bar after the entry bar. Exception: an intrabar ("wick") entry whose
    own bar also reaches the stop is counted as stopped out on that bar.
  * If a bar reaches both the stop and the target (or the partial level), the stop wins.
  * A bar that opens beyond the stop fills at the open (slippage through the stop).
  * Targets and partial levels fill exactly at the level.
  * Trailing stops and break-even moves are computed from a bar's high/low/close and apply from the
    next bar.
  * Everything still open is closed at the close of the bar before the session's square-off
    (NSE 15:15, MCX 23:15; marketdata/sessions.py).
  * Bars with no trades (NaN) are skipped: nothing happens on them.
Every distance is a percentage of price (no ATR): target `tgt_pct` and partial level `part_pct` from the
entry price; the trailing stop sits `trail_pct` % behind the best price once the trade is `trail_after_pct` %
in profit. The stop itself comes from the setup (sl_pct % from entry).
Results are in price points per share and in R (multiples of the initial risk = entry-to-stop distance).
Costs: `cost_pct` (round-trip brokerage + taxes + slippage, % of the entry price; orb2/costs.py) is taken off
every trade's points when set (sector studies). 0 = no costs (per-stock studies, "Backtest my settings").
"""
from __future__ import annotations

import numpy as np

from ...sessions import NSE

SQUARE_OFF = NSE.square_off          # NSE value; the simulators use their Bars' session (b.session.square_off)
REASONS = ("stop", "target", "time", "eod", "reverse")
STOP, TARGET, TIME, EOD, REVERSE = 0, 1, 2, 3, 4      # reverse: closed by the opposite (ORB reversal) entry
AGG = ("n", "wins", "pts", "gross_win", "gross_loss", "r")   # per (combination, day) aggregates


class Book:
    def __init__(self, C: int, D: int, P: dict, record: bool = False, cost_pct: float = 0.0):
        sh = (C, D)
        self.P = P
        self.cost_pct = float(cost_pct or 0.0)
        self.pos = np.zeros(sh, np.int8)
        self.ent = np.full(sh, np.nan)
        self.stop = np.full(sh, np.nan)
        self.stop0 = np.full(sh, np.nan)
        self.tgt = np.full(sh, np.nan)
        self.risk = np.full(sh, np.nan)
        self.part_lvl = np.full(sh, np.nan)
        self.part_px = np.full(sh, np.nan)
        self.part_done = np.zeros(sh, bool)
        self.best = np.full(sh, np.nan)
        self.worst = np.full(sh, np.nan)
        self.ent_t = np.full(sh, -1, np.int32)
        self.last_reason = np.full(sh, -1, np.int8)      # why each slot's latest position closed (REASONS index)
        self.last_exit = np.full(sh, np.nan)              # ... and at what price
        self.agg = np.zeros((len(AGG), C, D))
        self.record = record
        self.meta: dict[str, np.ndarray] = {}
        self.trades: list[dict] = []

    # ------------------------------------------------------------ entries

    def open(self, m, side, px, stop, t, meta: dict | None = None, tgt_pct=None):
        """Open positions where m is True. Returns the mask of positions actually opened
        (the stop must be on the losing side of the entry). tgt_pct overrides P["tgt_pct"] for these entries."""
        P = self.P
        side = np.broadcast_to(side, m.shape)
        risk = (px - stop) * side
        ok = m & np.isfinite(px) & np.isfinite(stop) & (risk > 0)
        if not ok.any():
            return ok
        tp = P["tgt_pct"] if tgt_pct is None else tgt_pct
        target = np.where(tp > 0, px * (1 + side * tp / 100), side * np.inf)
        pp = P["part_pct"]
        part = np.where(pp > 0, px * (1 + side * pp / 100), np.nan)
        # a partial level at or beyond the target is meaningless
        part = np.where(np.isfinite(target) & ((part - target) * side >= 0), np.nan, part)
        for name, val in (("pos", side), ("ent", px), ("stop", stop), ("stop0", stop), ("tgt", target),
                          ("risk", risk), ("part_lvl", part), ("best", px), ("worst", px)):
            arr = getattr(self, name)
            arr[ok] = np.broadcast_to(val, ok.shape)[ok]
        self.part_done[ok] = False
        self.part_px[ok] = np.nan
        self.ent_t[ok] = t
        if self.record and meta:
            for k, v in meta.items():
                arr = self.meta.setdefault(k, np.full(ok.shape, np.nan))
                arr[ok] = np.broadcast_to(v, ok.shape)[ok]
        return ok

    # ------------------------------------------------------------ exits

    def step(self, t, O, H, L, C, fin):
        """Apply exit rules for bar t to positions opened before t."""
        live = (self.pos != 0) & (self.ent_t < t) & fin
        if not live.any():
            return
        s, P = self.pos, self.P
        # excursions (for MFE / MAE statistics)
        self.best = np.where(live, np.where(s > 0, np.fmax(self.best, H), np.fmin(self.best, L)), self.best)
        self.worst = np.where(live, np.where(s > 0, np.fmin(self.worst, L), np.fmax(self.worst, H)), self.worst)

        stop_hit = live & np.where(s > 0, L <= self.stop, H >= self.stop)
        tgt_hit = live & ~stop_hit & np.where(s > 0, H >= self.tgt, L <= self.tgt)
        part_hit = (live & ~stop_hit & ~self.part_done & np.isfinite(self.part_lvl)
                    & np.where(s > 0, H >= self.part_lvl, L <= self.part_lvl))
        if part_hit.any():
            self.part_done |= part_hit
            self.part_px = np.where(part_hit, self.part_lvl, self.part_px)
        if stop_hit.any():
            gap_px = np.where(s > 0, np.fmin(self.stop, O), np.fmax(self.stop, O))
            self._close(stop_hit, np.where(np.isfinite(gap_px), gap_px, self.stop), STOP, t)
        if tgt_hit.any():
            self._close(tgt_hit, self.tgt, TARGET, t)
        be = part_hit & ~tgt_hit & (P["be"] > 0)
        if be.any():
            self.stop = np.where(be, np.where(s > 0, np.fmax(self.stop, self.ent), np.fmin(self.stop, self.ent)),
                                 self.stop)
        still = (self.pos != 0) & (self.ent_t < t) & fin
        mh = P["max_hold"]
        tx = still & (mh > 0) & (t - self.ent_t >= mh)
        if tx.any():
            self._close(tx, np.broadcast_to(C, tx.shape), TIME, t)
            still &= ~tx
        tp = P["trail_pct"]
        act = still & (tp > 0) & ((self.best - self.ent) * s >= P["trail_after_pct"] / 100 * self.ent)
        if act.any():
            new = self.best * (1 - s * tp / 100)
            self.stop = np.where(act, np.where(s > 0, np.fmax(self.stop, new), np.fmin(self.stop, new)), self.stop)

    def stop_now(self, m, t):
        """Close positions in m at their stop on the entry bar (wick entry whose bar also hit the stop)."""
        if m.any():
            self.best = np.where(m, self.ent, self.best)
            self.worst = np.where(m, self.stop, self.worst)
            self._close(m, self.stop, STOP, t)

    def close_now(self, m, px, t, reason=REVERSE):
        """Close the open positions in m at px on bar t (e.g. at the close of a bar that opens the opposite trade)."""
        m = m & (self.pos != 0)
        if m.any():
            px = np.broadcast_to(px, m.shape)
            self.best = np.where(m, np.where(self.pos > 0, np.fmax(self.best, px), np.fmin(self.best, px)), self.best)
            self.worst = np.where(m, np.where(self.pos > 0, np.fmin(self.worst, px), np.fmax(self.worst, px)), self.worst)
            self._close(m, px, reason, t)

    def square_off(self, t, CF):
        m = self.pos != 0
        if m.any():
            px = np.broadcast_to(CF, m.shape)
            self._close(m, np.where(np.isfinite(px), px, self.ent), EOD, t)

    def _close(self, m, px, reason, t):
        s = self.pos
        f = self.P["part_frac"]
        px = np.broadcast_to(px, m.shape)
        full = (px - self.ent) * s
        pts = np.where(self.part_done, f * (self.part_px - self.ent) * s + (1 - f) * full, full)
        if self.cost_pct:
            pts = pts - self.ent * self.cost_pct / 100
        pts = np.where(m, pts, 0.0)
        r = np.where(m, pts / np.where(m, self.risk, 1.0), 0.0)
        a = self.agg
        a[0] += m
        a[1] += m & (pts > 0)
        a[2] += pts
        a[3] += np.where(pts > 0, pts, 0.0)
        a[4] += np.where(pts < 0, -pts, 0.0)
        a[5] += r
        if self.record:
            ci, di = np.nonzero(m)
            rec = {"combo": ci, "day": di, "side": s[ci, di].astype(int), "entry_t": self.ent_t[ci, di].copy(),
                   "exit_t": np.full(len(ci), t), "entry": self.ent[ci, di], "stop": self.stop0[ci, di],
                   "target": self.tgt[ci, di], "exit": px[ci, di], "reason": np.full(len(ci), reason),
                   "partial": self.part_done[ci, di].copy(), "pts": pts[ci, di], "r": r[ci, di],
                   "risk": self.risk[ci, di],
                   "mfe": (self.best[ci, di] - self.ent[ci, di]) * s[ci, di],
                   "mae": (self.worst[ci, di] - self.ent[ci, di]) * s[ci, di]}
            for k, v in self.meta.items():
                rec[k] = v[ci, di].copy()
            self.trades.append(rec)
        self.pos[m] = 0
        self.ent_t[m] = -1
        self.last_reason[m] = reason
        self.last_exit[m] = px[m]

    # ------------------------------------------------------------ output

    def trade_table(self) -> dict[str, np.ndarray]:
        if not self.trades:
            return {}
        keys = self.trades[0].keys()
        out = {k: np.concatenate([tr[k] for tr in self.trades]) for k in keys}
        order = np.lexsort((out["entry_t"], out["day"], out["combo"]))
        return {k: v[order] for k, v in out.items()}


def params_array(combos: list[dict], keys) -> dict[str, np.ndarray]:
    return {k: np.array([float(c[k]) for c in combos])[:, None] for k in keys}


def pick(code: np.ndarray, options: dict, default):
    """Select per row among arrays: options = {code_value: array}."""
    out = default
    for k, v in options.items():
        out = np.where(code == k, v, out)
    return out
