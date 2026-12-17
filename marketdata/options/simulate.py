"""Option trades from underlying signals, priced with actual stored option prices (daily bars, opt_eod).

For a signal at the close of day t on stock j:
  1. Contract (chosen with day-t data only): the nearest expiry that leaves `min_sessions` sessions to hold (entry
     day to the session before expiry), strike by `contract` relative to that day's underlying (atm, itm1, otm1,
     itm2, otm2), or by `target_delta` (Black-Scholes delta from that day's close, if set). It must have traded
     `min_contracts` and closed at >= `min_premium` on day t; otherwise the signal is skipped ("illiquid"), never
     swapped for another strike.
  2. Entry at the OPEN of t+1, plus half the spread and impact (costs.py). No trade in the contract that day =
     "no_fill" (counted, not hidden).
  3. Exits, first that applies:
       premium stop / target (`prem_stop_pct`, `prem_target_pct` of the entry premium): from the option's own
         daily low / high; a gap through fills at the open; stop before target when both are inside one bar;
       underlying rules at the CLOSE (`und_stop`: the signal's ATR stop; `und_target_r`: entry + k x risk;
         `ema_exit`: close below EMA 10 / 20) -> filled at the next session's option open;
       time: after `max_hold` sessions, at that session's option close;
       expiry: at the close of the session BEFORE expiry. Nothing is held to expiry, so exercise / physical
         settlement never occur.
     A day without trades in the contract cannot fill an exit: the exit moves to the next traded bar; if none comes
     before the last session, the contract is closed at its settlement price less 10% ("illiquid_exit").
  4. Size: whole lots for about `alloc_pct` of `capital` in premium (one lot allowed up to `max_lot_pct`), at most
     `max_positions` at a time and one per stock; when more signals than free slots, the highest score goes first.
     Capital is fixed (no compounding), so every period is measured on the same base.
Daily P&L is marked to market at the option's close (stale on days without trades).
"""
from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from dataclasses import asdict, dataclass, field
from datetime import date

import numpy as np

from ..swing.features import REGIME_NAMES
from .costs import OptionCosts
from .optdata import OptionBook, Underlying
from .signals import Data

RISK_FREE = 0.065
CONTRACTS = ("atm", "itm1", "otm1", "itm2", "otm2")
OUTCOMES = ("signals", "same_stock_open", "no_slot", "no_option_data", "no_expiry", "no_strike", "illiquid",
            "no_fill", "too_expensive", "traded")


@dataclass(frozen=True)
class SimSpec:
    opt_type: str = "CE"
    contract: str = "atm"
    target_delta: float | None = None     # e.g. 0.6: overrides `contract`
    min_sessions: int = 5
    min_contracts: int = 50
    min_premium: float = 2.0
    max_hold: int = 5
    prem_stop_pct: float | None = 40.0
    prem_target_pct: float | None = None
    und_stop: bool = True
    und_target_r: float | None = 2.0
    ema_exit: str | None = None           # ema10 | ema20
    capital: float = 1_000_000.0
    alloc_pct: float = 3.0
    max_lot_pct: float = 10.0
    max_positions: int = 10

    @classmethod
    def from_dict(cls, d: dict | None) -> "SimSpec":
        return cls(**{k: v for k, v in (d or {}).items() if k in cls.__dataclass_fields__})

    def as_dict(self) -> dict:
        return asdict(self)


# ------------------------------------------------------------------ Black-Scholes (European; NSE stock options)

def _ncdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs_price(s, k, t, vol, call=True, r=RISK_FREE):
    if t <= 0 or vol <= 0:
        return max(0.0, (s - k) if call else (k - s))
    d1 = (math.log(s / k) + (r + vol * vol / 2) * t) / (vol * math.sqrt(t))
    d2 = d1 - vol * math.sqrt(t)
    if call:
        return s * _ncdf(d1) - k * math.exp(-r * t) * _ncdf(d2)
    return k * math.exp(-r * t) * _ncdf(-d2) - s * _ncdf(-d1)


def implied_vol(price, s, k, t, call=True) -> float | None:
    if not (price > 0 and s > 0 and k > 0 and t > 0):
        return None
    intrinsic = max(0.0, (s - k) if call else (k - s))
    if price <= intrinsic * 1.0001:
        return None
    lo, hi = 0.01, 4.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if bs_price(s, k, t, mid, call) > price:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def bs_delta(s, k, t, vol, call=True, r=RISK_FREE) -> float:
    d1 = (math.log(s / k) + (r + vol * vol / 2) * t) / (vol * math.sqrt(t))
    return _ncdf(d1) if call else _ncdf(d1) - 1


# ------------------------------------------------------------------ simulation

@dataclass
class SimResult:
    trades: list[dict]
    daily: np.ndarray                 # (T,) Rs P&L marked to market
    funnel: dict
    start: int
    end: int                          # inclusive panel indices of signal days covered


def _pick(book: OptionBook, rows: np.ndarray, spot: float, spec: SimSpec, t_years: float) -> int | None:
    if not len(rows):
        return None
    strikes = book.strike[rows]
    call = spec.opt_type == "CE"
    if spec.target_delta:
        best, best_gap = None, 9.0
        for r in rows:
            if book.n[r] <= 0:
                continue
            iv = implied_vol(book.c[r], spot, book.strike[r], t_years, call)
            if iv is None:
                continue
            gap = abs(abs(bs_delta(spot, book.strike[r], t_years, iv, call)) - spec.target_delta)
            if gap < best_gap:
                best, best_gap = int(r), gap
        return best
    a = int(np.argmin(np.abs(strikes - spot)))
    off = {"atm": 0, "itm1": -1, "otm1": 1, "itm2": -2, "otm2": 2}[spec.contract]
    if not call:
        off = -off
    k = a + off
    return int(rows[k]) if 0 <= k < len(rows) else None


def run(d: Data, book: OptionBook, und: Underlying, mask: np.ndarray, score: np.ndarray, stop: np.ndarray,
        spec: SimSpec, costs: OptionCosts, start: date, end: date) -> SimResult:
    p, f = d.panel, d.F.f
    days = p.days
    T = len(days)
    dord = np.array([x.toordinal() for x in days])
    t0, t1 = bisect_left(days, start), bisect_right(days, end) - 1
    funnel = {k: 0 for k in OUTCOMES}
    trades: list[dict] = []
    daily = np.zeros(T)
    busy_until = {}                                   # stock -> last held index
    open_exits: list[int] = []                        # exit index of every open position
    call = spec.opt_type == "CE"
    ema = f.get(spec.ema_exit) if spec.ema_exit else None
    regime = d.F.m["regime"]
    for t in range(t0, min(t1, T - 2) + 1):
        js = np.nonzero(mask[t])[0]
        if not len(js):
            continue
        js = js[np.argsort(-score[t, js], kind="stable")]
        e = t + 1
        open_exits = [x for x in open_exits if x >= e]
        for j in js:
            funnel["signals"] += 1
            sym = p.symbols[j]
            if busy_until.get(sym, -1) >= e:
                funnel["same_stock_open"] += 1
                continue
            if len(open_exits) >= spec.max_positions:
                funnel["no_slot"] += 1
                continue
            spot, lot = und.at(sym, t)
            if not (spot > 0) or lot <= 0:
                funnel["no_option_data"] += 1
                continue
            # expiry with enough sessions left
            chosen = None
            for x in book.expiries(sym, days[t]):
                xi = bisect_left(dord, x)                 # expiry's calendar index (T.. if beyond the data)
                last_hold = xi - 1
                if last_hold - e + 1 >= spec.min_sessions:
                    chosen = (x, min(last_hold, T - 1), last_hold)
                    break
            if chosen is None:
                funnel["no_expiry"] += 1
                continue
            exp_ord, last_idx, last_hold = chosen
            rows = book.ladder(sym, days[t], exp_ord)
            t_years = max((exp_ord - dord[t]) / 365.0, 1 / 365)
            r = _pick(book, rows, spot, spec, t_years)
            if r is None:
                funnel["no_strike"] += 1
                continue
            n_t = int(book.n[r])
            if n_t < spec.min_contracts or book.c[r] < spec.min_premium:
                funnel["illiquid"] += 1
                continue
            strike = float(book.strike[r])
            path = book.path(sym, exp_ord, strike)
            pdays = book.day[path]
            k = int(np.searchsorted(pdays, dord[e]))
            if k >= len(path) or pdays[k] != dord[e] or book.n[path[k]] <= 0 or book.o[path[k]] <= 0:
                funnel["no_fill"] += 1
                continue
            entry_open = float(book.o[path[k]])
            fill_in = entry_open * (1 + costs.fill_slip(n_t))
            lots = int((spec.capital * spec.alloc_pct / 100) // (fill_in * lot))
            if lots < 1:
                if fill_in * lot <= spec.capital * spec.max_lot_pct / 100:
                    lots = 1
                else:
                    funnel["too_expensive"] += 1
                    continue
            qty = lots * lot
            iv = implied_vol(float(book.c[r]), spot, strike, t_years, call)
            delta = bs_delta(spot, strike, t_years, iv, call) if iv else None
            tr = _exit(d, book, path, pdays, dord, j, t, e, last_idx, last_hold, entry_open, fill_in, n_t, qty, stop,
                       ema, spec, costs)
            x_idx, px, reason, mtm = tr
            gross = (px - entry_open) * qty
            charges = costs.charges(fill_in * qty, px * qty, days[e], days[x_idx])
            net = (px - fill_in) * qty - charges
            for xi, v in mtm:
                daily[xi] += v
            daily[x_idx] -= charges
            und_in = p.o[e, j]
            und_out = p.o[x_idx, j] if reason.endswith("@open") else p.c[x_idx, j]
            busy_until[sym] = x_idx
            open_exits.append(x_idx)
            funnel["traded"] += 1
            trades.append(dict(
                symbol=sym, sector=d.sector[j], signal_day=days[t], entry_day=days[e], exit_day=days[x_idx],
                expiry=date.fromordinal(exp_ord), strike=strike, opt_type=spec.opt_type, lots=lots, lot_size=lot,
                entry_px=round(fill_in, 4), exit_px=round(px, 4), gross_rs=round(gross, 2),
                cost_rs=round(gross - net, 2), net_rs=round(net, 2), ret_pct=round(net / (fill_in * qty) * 100, 3),
                und_ret_pct=round((und_out / und_in - 1) * 100, 3) if und_in > 0 and und_out > 0 else None,
                sessions=x_idx - e + 1, reason=reason, regime=REGIME_NAMES[int(regime[t])],
                iv=round(iv * 100, 1) if iv else None, delta=round(delta, 3) if delta is not None else None,
                moneyness=round((strike / spot - 1) * 100, 2), premium_pct=round(float(book.c[r]) / spot * 100, 2),
                contracts_t=n_t, score=round(float(score[t, j]), 4), t=t, x=x_idx))
    return SimResult(trades, daily, funnel, t0, t1)


def _exit(d, book, path, pdays, dord, j, t, e, last_idx, last_hold, entry_open, fill_in, n_t, qty, stop, ema, spec, costs):
    """-> (exit index, exit price, reason, [(index, mark-to-market P&L)])."""
    p = d.panel
    stop_px = entry_open * (1 - spec.prem_stop_pct / 100) if spec.prem_stop_pct else None
    tgt_px = entry_open * (1 + spec.prem_target_pct / 100) if spec.prem_target_pct else None
    und_in = p.o[e, j]
    und_stop = stop[t, j] if spec.und_stop and np.isfinite(stop[t, j]) else None
    risk = und_in - und_stop if und_stop is not None else None
    und_tgt = und_in + spec.und_target_r * risk if (spec.und_target_r and risk and risk > 0) else None
    slip = costs.fill_slip(n_t)
    slip_stop = costs.fill_slip(n_t, stop=True)
    prev = fill_in * qty
    mtm: list[tuple[int, float]] = []
    pending = None
    last_mark = entry_open
    k = int(np.searchsorted(pdays, dord[e]))
    for x in range(e, last_idx + 1):
        while k < len(path) and pdays[k] < dord[x]:
            k += 1
        row = path[k] if k < len(path) and pdays[k] == dord[x] else None
        traded = row is not None and book.n[row] > 0 and book.o[row] > 0
        if traded:
            o, h, l, c = float(book.o[row]), float(book.h[row]), float(book.l[row]), float(book.c[row])
            if x == e:
                o = entry_open
            if pending:
                px = o * (1 - slip)
                mtm.append((x, px * qty - prev))
                return x, px, f"{pending}@open", mtm
            if stop_px is not None and l <= stop_px:
                px = min(o, stop_px) * (1 - slip_stop)
                mtm.append((x, px * qty - prev))
                return x, px, "premium_stop", mtm
            if tgt_px is not None and h >= tgt_px:
                px = max(o, tgt_px) * (1 - slip)
                mtm.append((x, px * qty - prev))
                return x, px, "premium_target", mtm
            last_mark = c
        held = x - e + 1
        if x == last_idx < last_hold and held < spec.max_hold:      # data ends before the planned exit
            px = last_mark * (1 - slip)
            mtm.append((x, px * qty - prev))
            return x, px, "open_at_data_end", mtm
        if x == last_idx or held >= spec.max_hold:
            why = "expiry_exit" if x == last_idx and held < spec.max_hold else "time"
            if traded:
                px = last_mark * (1 - slip)
                mtm.append((x, px * qty - prev))
                return x, px, why, mtm
            if x == last_idx:
                ref = float(book.settle[row]) if row is not None and book.settle[row] > 0 else last_mark
                px = ref * 0.9
                mtm.append((x, px * qty - prev))
                return x, px, "illiquid_exit", mtm
            pending = pending or why
        mark = last_mark * qty
        mtm.append((x, mark - prev))
        prev = mark
        if pending:
            continue
        uc = p.c[x, j]
        if und_stop is not None and uc <= und_stop:
            pending = "und_stop"
        elif und_tgt is not None and uc >= und_tgt:
            pending = "und_target"
        elif ema is not None and np.isfinite(ema[x, j]) and uc < ema[x, j]:
            pending = "ema_exit"
    # data ends before the planned exit (latest sessions): close at the last mark
    x = last_idx
    px = last_mark * (1 - slip)
    mtm.append((x, px * qty - prev))
    return x, px, "open_at_data_end", mtm
