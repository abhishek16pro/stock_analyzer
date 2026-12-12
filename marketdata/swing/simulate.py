"""Portfolio simulation of swing trades on daily candles.

Timeline of a trading day t (all prices are the day's real candles; a high or low is never assumed as a fill
except where a resting stop / target order would have been executed):
  1. open   positions whose stop was gapped through exit at the OPEN (not at the stop); trend exits signalled at
            the previous close exit at the open; then new entries from signals of day t-1 fill at the open
  2. day    stop orders: low <= stop (long) -> exit at the stop (+ stop slippage); a target (if used) at the
            target; when both are inside the day's range the stop is assumed first (conservative)
  3. close  the session before the contract's monthly expiry: exit at the close (stock F&O is physically
            settled); end of the evaluated period: exit at the close; trend-exit check; trailing stop update
            (it applies from the next day); equity marked to the close

Sizing: qty = floor(equity x risk_pct / stop distance), the stop distance being stop_atr x ATR14 of the signal day;
then capped by max_position_pct of equity, by max_participation_pct of the stock's average traded value, and by
the gross exposure limit (max_gross_leverage x equity). Trades that cannot get >= 1 share are rejected and
counted. Shares, not lots: lot feasibility at today's lot sizes is reported separately.

Idle cash (portfolio.cash_yield_pct_year, default 0 = off): capital not tied up earns a liquid-fund rate, credited
daily on the previous close's state. For futures the tied-up part is the exchange margin (futures_margin_pct of the
notional), for delivery it is the whole notional. Equity-based metrics include it; per-trade returns do not.

Rotation with retained names (exits.rotation_retain, delivery only): on every monthly expiry day s the target set
is the top max_positions rotation candidates by score; at the next open, positions outside it are sold
("rotate_out"), positions inside it are kept (no expiry exit: delivery shares do not expire, no costs), and only
the new names are bought.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from .costs import CostModel, tiered_spread
from .expiry import ExpiryCalendar
from .features import REGIME_NAMES, Features
from .panel import Panel
from .strategy import SETUP_NAMES

EXIT_DEFAULTS = {
    "stop_atr": 2.0,             # initial stop, ATRs from the entry fill
    "trail_atr": 3.0,            # chandelier: highest close since entry - trail_atr x ATR14 (None = off)
    "target_atr": None,          # profit target in ATRs (None = no target)
    "trend_exit": None,          # None | "ema20" | "ema50": close beyond it -> exit at the next open
    "min_sessions_to_expiry": 5, # else the next month's contract is used
    "rotation_retain": False,    # delivery rotation: keep names still in the top set instead of sell + rebuy
}
PORTFOLIO_DEFAULTS = {
    "capital": 1_000_000.0,
    "risk_pct": 1.0,
    "max_positions": 10,
    "max_position_pct": 20.0,
    "max_gross_leverage": 1.0,
    "max_participation_pct": 2.0,
    "corr_cap": None,            # e.g. 0.8: skip a candidate this correlated (60 sessions) with a held stock
    "dd_halt_pct": None,         # e.g. 20: no new entries while equity is this far below its peak
    "cash_yield_pct_year": 0.0,  # interest on capital not tied up (0 = off, the frozen SW-0001..0008 behaviour)
    "futures_margin_pct": 20.0,  # futures: share of the notional locked as margin (earns no interest)
}


@dataclass
class Result:
    trades: list[dict] = field(default_factory=list)
    equity: np.ndarray | None = None          # close-of-day equity over [start, end)
    exposure: np.ndarray | None = None        # gross notional / equity
    positions: np.ndarray | None = None
    start: int = 0
    end: int = 0
    counts: dict = field(default_factory=dict)


def _merged(defaults: dict, d: dict | None) -> dict:
    out = dict(defaults)
    out.update(d or {})
    return out


def run(P: Panel, F: Features, cands: dict, score: dict, exits: dict | None, portfolio: dict | None,
        cost: CostModel, start: int, end: int, cal: ExpiryCalendar | None = None) -> Result:
    """Entries on days [start, end) (signals from start-1 .. end-2); everything still open is closed at end-1."""
    X = _merged(EXIT_DEFAULTS, exits)
    S = _merged(PORTFOLIO_DEFAULTS, portfolio)
    cal = cal or ExpiryCalendar(P.days)
    retain = bool(X["rotation_retain"])
    if retain and cost.vehicle != "cash":
        raise ValueError("rotation_retain needs the cash (delivery) vehicle: futures must exit before expiry")
    rot_days = set(int(i) for i in cal.exp_idx) if retain else set()
    day_rate = float(S["cash_yield_pct_year"] or 0) / 100 / 250
    lock_share = float(S["futures_margin_pct"]) / 100 if cost.vehicle == "futures" else 1.0
    gross_prev = 0.0
    o, h, l, c = P.o, P.h, P.l, P.c
    atr, tv = F["atr14"], F["tv_avg20"]
    spread = spread_array(F, c, cost)
    regime = F["regime"]
    ema_exit = F[X["trend_exit"]] if X["trend_exit"] else None
    logret = np.log(c) - np.log(np.roll(c, 1, axis=0)) if S["corr_cap"] else None

    cash_pnl = 0.0                       # realised net P&L
    open_pos: list[dict] = []
    trades: list[dict] = []
    n = end - start
    eq_arr, expo_arr, npos_arr = np.zeros(n), np.zeros(n), np.zeros(n)
    peak = S["capital"]
    equity_prev = S["capital"]
    counts = {"signals": 0, "rejected_capacity": 0, "rejected_exposure": 0, "rejected_size": 0, "rejected_no_open": 0,
              "rejected_corr": 0, "rejected_dd_halt": 0, "rejected_expiry": 0, "rotated_out": 0, "retained": 0,
              "interest_rs": 0.0}

    def close_pos(p: dict, t: int, px: float, reason: str, stop_fill: bool) -> None:
        nonlocal cash_pnl
        j, side, qty = p["j"], p["side"], p["qty"]
        held = t - p["entry_idx"] + 1
        exit_cost = qty * px * cost.side_pct(side != 1, qty * px, p["hs_exit"], stop_fill) / 100
        carry = (qty * p["entry"] * cost.carry_pct_year / 100 * held / 250 * cost.mult
                 if cost.vehicle == "futures" and side == 1 else 0.0)
        gross = side * qty * (px - p["entry"])
        costs = p["entry_cost"] + exit_cost + carry
        net = gross - costs
        cash_pnl += gross - exit_cost - carry          # entry cost was booked at entry
        notional = qty * p["entry"]
        trades.append({
            "symbol": P.symbols[j], "side": side, "setup": SETUP_NAMES.get(p["setup"], "?"),
            "signal_day": P.days[p["signal_idx"]], "entry_day": P.days[p["entry_idx"]], "exit_day": P.days[t],
            "expiry": p["expiry"], "entry": p["entry"], "exit": px, "stop": p["stop0"], "qty": qty,
            "reason": reason, "held": held,
            "gross_pct": gross / notional * 100, "cost_pct": costs / notional * 100, "net_pct": net / notional * 100,
            "gross_rs": gross, "cost_rs": costs, "net_rs": net, "r_mult": net / p["risk_rs"],
            "mfe_pct": p["mfe"] * 100, "mae_pct": p["mae"] * 100,
            "regime": REGIME_NAMES[int(regime[p["signal_idx"]])], "score": p["score"],
            "spread_pct": p["hs_entry"] * 2, "notional": notional,
        })

    for t in range(start, end):
        s = t - 1
        if day_rate:
            interest = max(equity_prev - lock_share * gross_prev, 0.0) * day_rate
            cash_pnl += interest
            counts["interest_rs"] += interest
        # ---- 1. open: gap-through stops and pending trend exits
        for p in list(open_pos):
            j = p["j"]
            if not np.isfinite(o[t, j]):
                continue
            if p.get("exit_next_open"):
                close_pos(p, t, o[t, j], p["exit_next_open"], False)
                open_pos.remove(p)
            elif (p["side"] == 1 and o[t, j] <= p["stop"]) or (p["side"] == -1 and o[t, j] >= p["stop"]):
                close_pos(p, t, o[t, j], "stop_gap", True)
                open_pos.remove(p)

        # ---- 1b. new entries from day s signals
        if s >= 0 and t < end - 1:
            equity = equity_prev
            halted = S["dd_halt_pct"] is not None and equity < peak * (1 - S["dd_halt_pct"] / 100)
            cand = []
            for side_name, codes in cands.items():
                sg = 1 if side_name == "long" else -1
                js = np.nonzero(codes[s])[0]
                for j in js:
                    cand.append((float(score[side_name][s, j]) if np.isfinite(score[side_name][s, j]) else -1.0,
                                 sg, int(j), int(codes[s, j])))
            counts["signals"] += len(cand)
            cand.sort(key=lambda x: -x[0])
            if retain and s in rot_days:
                target = {j for _, _, j, _ in cand[:int(S["max_positions"])]}
                for p in list(open_pos):
                    if p["j"] in target:
                        counts["retained"] += 1
                    else:
                        counts["rotated_out"] += 1
                        if np.isfinite(o[t, p["j"]]):
                            close_pos(p, t, o[t, p["j"]], "rotate_out", False)
                            open_pos.remove(p)
                        else:
                            p["exit_next_open"] = "rotate_out"     # no open today: sell at the next one
            held = {p["j"] for p in open_pos}
            gross_now = sum(p["qty"] * c[s, p["j"]] if np.isfinite(c[s, p["j"]]) else p["qty"] * p["entry"]
                            for p in open_pos)
            for sc, sg, j, code in cand:
                if j in held:
                    continue
                if halted:
                    counts["rejected_dd_halt"] += 1
                    continue
                if len(open_pos) >= S["max_positions"]:
                    counts["rejected_capacity"] += 1
                    continue
                if not np.isfinite(o[t, j]) or not np.isfinite(atr[s, j]):
                    counts["rejected_no_open"] += 1
                    continue
                ex = cal.expiry_for_entry(t, int(X["min_sessions_to_expiry"]))
                if ex is None:
                    counts["rejected_expiry"] += 1
                    continue
                if S["corr_cap"] is not None and held:
                    w = logret[max(0, s - 59):s + 1]
                    a = w[:, j]
                    too = False
                    for k in held:
                        b = w[:, k]
                        ok = np.isfinite(a) & np.isfinite(b)
                        if ok.sum() >= 40 and np.corrcoef(a[ok], b[ok])[0, 1] > S["corr_cap"]:
                            too = True
                            break
                    if too:
                        counts["rejected_corr"] += 1
                        continue
                dist = X["stop_atr"] * atr[s, j]
                ref = c[s, j]
                qty = math.floor(equity * S["risk_pct"] / 100 / dist)
                qty = min(qty, math.floor(equity * S["max_position_pct"] / 100 / ref))
                if np.isfinite(tv[s, j]):
                    qty = min(qty, math.floor(tv[s, j] * S["max_participation_pct"] / 100 / ref))
                if qty < 1:
                    counts["rejected_size"] += 1          # stop too wide / stock too illiquid for 1 share
                    continue
                room = S["max_gross_leverage"] * equity - gross_now
                qty = min(qty, math.floor(max(room, 0) / ref))
                if qty < 1:
                    counts["rejected_exposure"] += 1      # no capital left under the exposure limit
                    continue
                entry = float(o[t, j])
                hs = float(spread[s, j]) * 100 / 2 if np.isfinite(spread[s, j]) else 0.25
                entry_cost = qty * entry * cost.side_pct(sg == 1, qty * entry, hs) / 100
                cash_pnl -= entry_cost
                expiry, last_hold = ex
                stop = entry - sg * dist
                p = {"j": j, "side": sg, "qty": qty, "entry": entry, "entry_idx": t, "signal_idx": s,
                     "stop": stop, "stop0": stop, "risk_rs": qty * dist, "expiry": expiry,
                     "last_hold": end - 1 if retain else min(last_hold, end - 1), "best_close": entry, "mfe": 0.0, "mae": 0.0,
                     "setup": code, "score": sc, "hs_entry": hs, "hs_exit": hs, "entry_cost": entry_cost,
                     "target": entry + sg * X["target_atr"] * atr[s, j] if X["target_atr"] else None}
                open_pos.append(p)
                held.add(j)
                gross_now += qty * ref

        # ---- 2. intraday stops / targets
        for p in list(open_pos):
            j, sg = p["j"], p["side"]
            if not np.isfinite(h[t, j]):
                continue
            hi, lo = h[t, j], l[t, j]
            fav = (hi / p["entry"] - 1) if sg == 1 else (1 - lo / p["entry"])
            adv = (lo / p["entry"] - 1) if sg == 1 else (1 - hi / p["entry"])
            p["mfe"], p["mae"] = max(p["mfe"], fav), min(p["mae"], adv)
            hit_stop = lo <= p["stop"] if sg == 1 else hi >= p["stop"]
            if hit_stop:
                close_pos(p, t, p["stop"], "stop" if p["stop"] == p["stop0"] else "trail", True)
                open_pos.remove(p)
                continue
            if p["target"] is not None and (hi >= p["target"] if sg == 1 else lo <= p["target"]):
                px = max(p["target"], o[t, j]) if sg == 1 else min(p["target"], o[t, j])
                close_pos(p, t, px if t > p["entry_idx"] else p["target"], "target", False)
                open_pos.remove(p)

        # ---- 3. close: expiry / period end, trend exit, trailing update
        for p in list(open_pos):
            j, sg = p["j"], p["side"]
            if t >= p["last_hold"]:
                px = c[t, j] if np.isfinite(c[t, j]) else _last_close(c, t, j)
                close_pos(p, t, px, "expiry" if t < end - 1 else "period_end", False)
                open_pos.remove(p)
                continue
            if not np.isfinite(c[t, j]):
                continue
            if ema_exit is not None and np.isfinite(ema_exit[t, j]):
                if (sg == 1 and c[t, j] < ema_exit[t, j]) or (sg == -1 and c[t, j] > ema_exit[t, j]):
                    p["exit_next_open"] = "trend_exit"
            if X["trail_atr"] and np.isfinite(atr[t, j]):
                if sg == 1:
                    p["best_close"] = max(p["best_close"], c[t, j])
                    p["stop"] = max(p["stop"], p["best_close"] - X["trail_atr"] * atr[t, j])
                else:
                    p["best_close"] = min(p["best_close"], c[t, j])
                    p["stop"] = min(p["stop"], p["best_close"] + X["trail_atr"] * atr[t, j])
            if np.isfinite(spread[t, j]):
                p["hs_exit"] = float(spread[t, j]) * 100 / 2

        # ---- mark to market
        unreal, gross = 0.0, 0.0
        for p in open_pos:
            px = c[t, p["j"]] if np.isfinite(c[t, p["j"]]) else _last_close(c, t, p["j"])
            unreal += p["side"] * p["qty"] * (px - p["entry"])
            gross += p["qty"] * px
        eq = S["capital"] + cash_pnl + unreal
        k = t - start
        eq_arr[k], expo_arr[k], npos_arr[k] = eq, gross / eq if eq > 0 else 0.0, len(open_pos)
        equity_prev, gross_prev = eq, gross
        peak = max(peak, eq)

    counts["interest_rs"] = round(counts["interest_rs"], 2)
    return Result(trades, eq_arr, expo_arr, npos_arr, start, end, counts)


def spread_array(F, c: np.ndarray, cost: CostModel) -> np.ndarray:
    """(T, N) full spread as a fraction, per the cost model's spread_model."""
    if getattr(cost, "spread_model", "abdi_ranaldo") == "tiered":
        return tiered_spread(F["tv_avg20"], c)
    return F["spread_est"]


def _last_close(c: np.ndarray, t: int, j: int) -> float:
    col = c[:t + 1, j]
    ok = np.nonzero(np.isfinite(col))[0]
    return float(col[ok[-1]]) if len(ok) else float("nan")
