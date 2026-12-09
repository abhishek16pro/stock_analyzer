"""ORB Lab "Backtest my settings": run the user's own breakout / reversal settings on a stock's history.

No optimisation and no hold-out period: one configuration per setup, simulated over every stored session
(or a chosen date range), with the same engine, fills and statistics as the optimiser. Points and R, no costs.

`schema()` describes every parameter for the UI form (label, help, type, allowed values, default, and when it
applies), `clean()` validates user input against it, and `run()` returns the full result.
"""
from __future__ import annotations

import time
from datetime import date

import numpy as np

from .. import data
from . import breakout as bo
from . import combined, features
from . import metrics as mt
from . import optimize as op
from . import regime as rg
from . import reversal as rv
from .engine import REASONS

SETUPS = {"breakout": bo, "reversal": rv}
LAST_BAR = data.minute_index("15:14")  # last bar on which a new entry can still be opened before 15:15


def _f(key, label, help, kind="float", lo=0.0, hi=None, step=None, options=None, show=None, unit=None):
    return {"key": key, "label": label, "help": help, "kind": kind, "min": lo, "max": hi, "step": step,
            "options": options, "show": show, "unit": unit}


def _opts(d: dict) -> list[dict]:
    return [{"value": k, "label": v} for k, v in d.items()]


# Parameters shared by both setups (management + timing)
def _management() -> list[dict]:
    return [
        _f("part_r", "Book partial profit at (R)", "Book part of the position once the trade is this many R in profit. 0 = off.",
           hi=20, step=0.1, unit="R"),
        _f("part_frac", "Partial size", "Fraction of the position booked at the partial level (0.5 = half).",
           lo=0.05, hi=0.95, step=0.05, show={"part_r": "positive"}),
        _f("be", "Stop to break-even after partial", "After the partial is booked, move the stop to the entry price.",
           kind="choice", options=_opts({0: "no", 1: "yes"}), show={"part_r": "positive"}),
        _f("trail_r", "Trailing stop distance (R)", "Once active, the stop follows this many R behind the best price. 0 = off.",
           hi=20, step=0.1, unit="R"),
        _f("trail_after", "Start trailing after (R)", "The trailing stop starts once the trade is this many R in profit.",
           hi=20, step=0.1, unit="R", show={"trail_r": "positive"}),
        _f("max_hold", "Time exit (minutes)", "Close the trade after this many minutes if neither stop nor target was hit. 0 = off.",
           kind="int", hi=375, step=1, unit="min"),
        _f("last_entry", "No new trades after", "Latest time a new trade can be opened. Open trades are still closed at 15:15.",
           kind="time"),
        _f("max_trades", "Max trades per day", "After a trade closes a new signal is needed for the next one.",
           kind="int", lo=1, hi=20, step=1),
    ]


BREAKOUT_FIELDS = [
    {"group": "Opening range & breakout", "fields": [
        _f("or_min", "Opening range (minutes)", "Minutes after 09:15 that make the range. 15 = high/low of 09:15-09:30.",
           kind="int", lo=1, hi=240, step=1, unit="min"),
        _f("trig", "Breakout trigger", "Close: a 1-minute candle must close beyond the range. Wick: price only has to trade beyond it.",
           kind="choice", options=_opts({0: "candle close", 1: "wick (price touches)"})),
        _f("buf", "Buffer beyond the range (ATR)", "Extra distance beyond the range before it counts as a breakout. 0 = none.",
           hi=2, step=0.01, unit="ATR"),
        _f("confirm", "Extra confirming closes", "Further candle closes beyond the level needed before entering (close trigger, immediate entry).",
           kind="int", hi=10, step=1, show={"trig": [0], "entry": [0]}),
        _f("vol_mult", "Volume filter (x OR average)", "Breakout candle volume must be at least this many times the average opening-range candle. 0 = off.",
           hi=20, step=0.1, unit="x"),
    ]},
    {"group": "Entry", "fields": [
        _f("entry", "Entry", "Immediately on the breakout, or wait for a pullback to the level and enter when price closes beyond it again.",
           kind="choice", options=_opts({0: "immediately", 1: "after a pullback"})),
        _f("pb_tol", "Pullback: how close to the level (ATR)", "Price must come back to within this distance of the level.",
           hi=2, step=0.01, unit="ATR", show={"entry": [1]}),
        _f("pb_window", "Pullback: wait up to (minutes)", "Give up if no pullback happens within this time.",
           kind="int", lo=1, hi=375, step=1, unit="min", show={"entry": [1]}),
        _f("pb_inval", "Pullback: cancel if back inside by (ATR)", "Cancel the setup if price closes this far back inside the range.",
           hi=5, step=0.01, unit="ATR", show={"entry": [1]}),
        _f("max_dist", "Don't chase beyond (ATR)", "Skip the trade if the entry is more than this far beyond the level. 0 = no limit.",
           hi=10, step=0.05, unit="ATR"),
        _f("direction", "Direction", "Which breakouts to trade.",
           kind="choice", options=_opts({0: "long and short", 1: "long only", -1: "short only"})),
    ]},
    {"group": "Stop-loss", "fields": [
        _f("sl_type", "Stop-loss method", "Where the stop is placed.", kind="choice",
           options=_opts({0: "opposite side of the range", 1: "middle of the range", 2: "ATR from entry",
                          3: "% from entry", 4: "points from entry", 5: "low/high of last N candles",
                          6: "pullback low/high (pullback entry only)"})),
        _f("sl_val", "Stop distance", "Distance for the chosen method.", hi=10000, step=0.05,
           show={"sl_type": [2, 3, 4, 5]}, unit={"sl_type": {2: "ATR", 3: "%", 4: "points", 5: "candles"}}),
        _f("max_risk", "Skip if risk is more than (ATR)", "Skip trades whose stop is further than this from the entry. 0 = no limit.",
           hi=10, step=0.05, unit="ATR"),
    ]},
    {"group": "Target & trade management", "fields": [
        _f("tgt_r", "Target (R)", "Profit target as a multiple of the risk. 0 = no target (exit by stop, trailing, time exit or 15:15).",
           hi=50, step=0.1, unit="R"),
        *_management(),
    ]},
]

REVERSAL_FIELDS = [
    {"group": "Opening range & breakout", "fields": [
        _f("or_min", "Opening range (minutes)", "Minutes after 09:15 that make the range.",
           kind="int", lo=1, hi=240, step=1, unit="min"),
        _f("trig", "Breakout trigger", "How the first breakout is detected.",
           kind="choice", options=_opts({0: "candle close", 1: "wick (price touches)"})),
        _f("buf", "Buffer beyond the range (ATR)", "Extra distance beyond the range before it counts as a breakout.",
           hi=2, step=0.01, unit="ATR"),
    ]},
    {"group": "Retest & failure", "fields": [
        _f("min_move", "Minimum run beyond the level (ATR)", "How far price must travel past the level before a reversal counts. 0 = any.",
           hi=5, step=0.01, unit="ATR"),
        _f("rt_tol", "Retest: how close to the level (ATR)", "Price must come back to within this distance of the level to count as a retest.",
           hi=2, step=0.01, unit="ATR"),
        _f("min_retests", "Retests needed", "Separate retests needed before the failure. 0 = none needed.",
           kind="int", hi=10, step=1),
        _f("window", "Whole setup within (minutes)", "Breakout, retest and failure must all happen within this time, else the setup is dropped.",
           kind="int", lo=1, hi=375, step=1, unit="min"),
        _f("fail_buf", "Failure: close back inside by (ATR)", "How far back inside the range the failure candle must close.",
           hi=2, step=0.01, unit="ATR"),
        _f("reject", "Rejection candle", "Extra condition on the failure candle.", kind="choice",
           options=_opts({0: "any close back inside", 1: "candle closes against the breakout",
                          2: "strong rejection (closes in the far third)"})),
        _f("confirm", "Wait for follow-through candle", "Enter one candle later, only if it continues in the reversal direction.",
           kind="choice", options=_opts({0: "no", 1: "yes"})),
        _f("vol_mult", "Volume filter (x OR average)", "Failure candle volume must be at least this many times the average opening-range candle. 0 = off.",
           hi=20, step=0.1, unit="x"),
    ]},
    {"group": "Stop-loss", "fields": [
        _f("sl_type", "Stop-loss method", "Where the stop is placed.", kind="choice",
           options=_opts({0: "beyond the high/low since the breakout", 1: "ATR beyond the breakout level",
                          2: "ATR from entry", 3: "% from entry", 4: "points from entry", 5: "high/low of last N candles"})),
        _f("sl_val", "Stop distance", "Distance for the chosen method.", hi=10000, step=0.05,
           show={"sl_type": [1, 2, 3, 4, 5]}, unit={"sl_type": {1: "ATR", 2: "ATR", 3: "%", 4: "points", 5: "candles"}}),
        _f("max_risk", "Skip if risk is more than (ATR)", "Skip trades whose stop is further than this from the entry. 0 = no limit.",
           hi=10, step=0.05, unit="ATR"),
    ]},
    {"group": "Target & trade management", "fields": [
        _f("tgt_type", "Target", "R multiple of the risk, the opposite side of the opening range, or no target.",
           kind="choice", options=_opts({0: "R multiple", 1: "opposite side of the range", 2: "none"})),
        _f("tgt_r", "Target (R)", "Profit target as a multiple of the risk.", hi=50, step=0.1, unit="R",
           show={"tgt_type": [0]}),
        *_management(),
    ]},
]

FIELDS = {"breakout": BREAKOUT_FIELDS, "reversal": REVERSAL_FIELDS}

# Ready-made starting points, so the form never starts empty.
DEFAULTS = {"breakout": {**bo.DEFAULTS}, "reversal": {**rv.DEFAULTS}}


def _public_value(field: dict, v):
    if field["kind"] == "time":
        return data.index_time(int(v))
    return int(v) if float(v).is_integer() else round(float(v), 4)


def schema() -> dict:
    out = {}
    for setup, groups in FIELDS.items():
        d = DEFAULTS[setup]
        out[setup] = {
            "groups": groups,
            "defaults": {f["key"]: _public_value(f, d[f["key"]]) for g in groups for f in g["fields"]},
        }
    return out


def _applies(field: dict, cfg: dict) -> bool:
    for k, rule in (field.get("show") or {}).items():
        if rule == "positive":
            if not cfg.get(k, 0) > 0:
                return False
        elif cfg.get(k) not in rule:
            return False
    return True


def clean(setup: str, raw: dict | None) -> dict:
    """User input -> full engine configuration. Raises ValueError with readable messages."""
    if setup not in FIELDS:
        raise ValueError(f"unknown setup {setup!r}")
    raw = raw or {}
    cfg = dict(DEFAULTS[setup])
    errors = []
    fields = [f for g in FIELDS[setup] for f in g["fields"]]
    for f in fields:
        if f["key"] not in raw or raw[f["key"]] in (None, ""):
            continue
        v = raw[f["key"]]
        try:
            if f["kind"] == "time":
                idx = data.minute_index(str(v)[:5])
                if not 1 <= idx <= LAST_BAR:
                    raise ValueError
                cfg[f["key"]] = float(idx)
                continue
            if f["kind"] == "choice":
                v = int(float(v))
                if v not in [o["value"] for o in f["options"]]:
                    raise ValueError
                cfg[f["key"]] = float(v)
                continue
            v = float(v)
            if not np.isfinite(v) or (f["kind"] == "int" and not v.is_integer()):
                raise ValueError
            if v < f["min"] or (f["max"] is not None and v > f["max"]):
                errors.append(f"{f['label']}: must be between {f['min']} and {f['max']}")
                continue
            cfg[f["key"]] = v
        except (TypeError, ValueError):
            errors.append(f"{f['label']}: invalid value {raw[f['key']]!r}")
    # cross-field rules
    if cfg["last_entry"] <= cfg["or_min"]:
        errors.append("'No new trades after' must be later than the end of the opening range")
    if setup == "breakout":
        if cfg["sl_type"] == 6 and cfg["entry"] != 1:
            errors.append("The pullback stop-loss needs the 'after a pullback' entry")
        if cfg["trig"] == 1:
            cfg["confirm"] = 0.0  # extra confirming closes only apply to close breakouts
    sl_needs_value = {"breakout": (2, 3, 4, 5), "reversal": (2, 3, 4, 5)}[setup]
    if cfg["sl_type"] in sl_needs_value and cfg["sl_val"] <= 0:
        errors.append("Stop distance must be more than 0 for this stop-loss method")
    if cfg["sl_type"] == 5 and not float(cfg["sl_val"]).is_integer():
        errors.append("Stop distance for 'last N candles' must be a whole number of candles")
    if setup == "reversal" and cfg["tgt_type"] != 0:
        cfg["tgt_r"] = DEFAULTS["reversal"]["tgt_r"]
    if errors:
        raise ValueError("; ".join(errors))
    return cfg


# ------------------------------------------------------------------ run

def _trades_out(t: dict, setup: str) -> list[dict]:
    if not t:
        return []
    reg = t.get("regime")
    out = []
    for i in range(len(t["day"])):
        rv_ = reg[i] if reg is not None else np.nan
        out.append({
            "day": str(data.ordinal_to_date(int(t["date"][i]))),
            "setup": str(t["setup"][i]) if "setup" in t else setup,
            "side": int(t["side"][i]),
            "entry_time": data.index_time(int(t["entry_t"][i])),
            "exit_time": data.index_time(int(t["exit_t"][i]) + 1),
            "entry": round(float(t["entry"][i]), 2),
            "stop": _num(t["stop"][i]), "target": _num(t["target"][i]),
            "exit": round(float(t["exit"][i]), 2),
            "reason": REASONS[int(t["reason"][i])], "partial": bool(t["partial"][i]),
            "pts": round(float(t["pts"][i]), 2), "r": round(float(t["r"][i]), 3),
            "mfe": _num(t["mfe"][i]), "mae": _num(t["mae"][i]),
            "regime": rg.REGIMES[int(rv_)] if np.isfinite(rv_) else None,
        })
    return out


def _num(x):
    x = float(x)
    return round(x, 2) if np.isfinite(x) else None


def _equity(t: dict) -> list[list]:
    if not t:
        return []
    days, inv = np.unique(t["date"], return_inverse=True)
    pts = np.bincount(inv, weights=t["pts"].astype(float))
    n = np.bincount(inv)
    cum = np.cumsum(pts)
    return [[str(data.ordinal_to_date(int(d))), round(float(p), 2), round(float(c), 2), int(k)]
            for d, p, c, k in zip(days, pts, cum, n)]


def _months(t: dict) -> list[dict]:
    if not t:
        return []
    ym = np.array([data.ordinal_to_date(int(d)).strftime("%Y-%m") for d in t["date"]])
    out = []
    for m in np.unique(ym):
        s = mt.summary(t, ym == m)
        out.append({"month": str(m), **{k: s.get(k) for k in ("trades", "win_rate", "net_pts", "net_r", "profit_factor",
                                                              "expectancy_r")}})
    return out


def run(symbol: str, configs: dict[str, dict], risk_amount: float = 1000.0,
        start: date | None = None, end: date | None = None) -> dict:
    """configs: {"breakout": cleaned cfg, "reversal": cleaned cfg} (one or both). Both -> also "combined"."""
    t0 = time.time()
    # Simulate on the full history so ATR / averages for the first days of a date range use the days before it,
    # then keep only the sessions inside [start, end].
    b = data.load(symbol)
    lo = data.date_to_ordinal(start) if start else int(b.days[0])
    hi = data.date_to_ordinal(end) if end else int(b.days[-1])
    in_range = (b.days >= lo) & (b.days <= hi)
    if in_range.sum() < 5:
        raise ValueError(f"only {int(in_range.sum())} sessions of 1-minute data in this period (need at least 5)")
    f = features.compute(b)
    ok_days = f.valid_day & in_range
    atr_med = float(np.nanmedian(f.atr[ok_days])) if ok_days.any() else float("nan")
    rk = op.SETTINGS["regime"]
    store = {}
    for name, cfg in configs.items():
        t = op.run_trades(name, b, f, cfg, rk)
        if t:
            keep = in_range[t["day"]]
            t = {k: v[keep] for k, v in t.items()}
        store[name] = t if t and len(t["day"]) else {}
    if len(store) == 2:
        store["combined"] = combined.merge({k: store[k] for k in ("breakout", "reversal") if store.get(k)})
    results = {}
    for name, t in store.items():
        results[name] = {
            "summary": mt.summary(t or None, None, risk_amount),
            "regimes": mt.by_regime(t or None),
            "months": _months(t),
            "equity": _equity(t),
            "trades": _trades_out(t, name),
        }
        if name in configs:
            results[name]["rules"] = op.describe(name, configs[name], atr_med)
            results[name]["config"] = {fd["key"]: _public_value(fd, configs[name][fd["key"]])
                                       for g in FIELDS[name] for fd in g["fields"]}
    days = b.days[in_range]
    return {
        "symbol": symbol,
        "data": {"first": str(data.ordinal_to_date(int(days[0]))), "last": str(data.ordinal_to_date(int(days[-1]))),
                 "sessions": int(in_range.sum()), "tradable_sessions": int(ok_days.sum()),
                 "available": [str(data.ordinal_to_date(int(b.days[0]))), str(data.ordinal_to_date(int(b.days[-1])))],
                 "median_atr_pts": round(atr_med, 2) if np.isfinite(atr_med) else None,
                 "avg_price": round(float(b.avg_price), 2)},
        "risk_amount": risk_amount,
        "results": results,
        "runtime_sec": round(time.time() - t0, 2),
    }
