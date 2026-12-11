"""ORB Lab "Backtest my settings": run the user's own breakout / reversal settings on a stock's history.

No optimisation and no hold-out period: one configuration per setup, simulated over every stored session
(or a chosen date range), with the same engine, fills and statistics as the optimiser. Points and R, no costs.

`schema(session)` describes every parameter for the UI form (label, help, type, allowed values, default, and when
it applies), `clean()` validates user input against it, and `run()` returns the full result. Times (opening range
start, entry deadline) are entered as HH:MM and stored as bar indices of the symbol's session (NSE 09:15-15:30,
MCX 09:00-23:30/23:55; marketdata/sessions.py).
"""
from __future__ import annotations

import copy
import time
import warnings
from datetime import date

import numpy as np

from ...sessions import NSE, Session, session_for
from .. import data
from . import breakout as bo
from . import combined, features
from . import metrics as mt
from . import optimize as op
from . import regime as rg
from . import reversal as rv
from .engine import REASONS

SETUPS = {"breakout": bo, "reversal": rv}
TIME_LO = {"or_start": 0, "last_entry": 1}       # earliest bar for each time field


def last_bar(session: Session) -> int:
    """Last bar on which a new entry can still be opened before the square-off."""
    return session.square_off - 1


def _f(key, label, help, kind="float", lo=0.0, hi=None, step=None, options=None, show=None, unit=None):
    return {"key": key, "label": label, "help": help, "kind": kind, "min": lo, "max": hi, "step": step,
            "options": options, "show": show, "unit": unit}


def _opts(d: dict) -> list[dict]:
    return [{"value": k, "label": v} for k, v in d.items()]


# Every distance is a percentage of price (no ATR). Around a level: % of the level's price; stop, target,
# partial and trailing: % of the entry (or best) price.

def _stop_target() -> list[dict]:
    return [
        {"group": "Stop-loss & target", "fields": [
            _f("sl_pct", "Stop-loss (% from entry)", "The stop is this % away from the entry price. Example: entry 1,000 and "
               "0.5% = stop at 995 for a long, 1,005 for a short.", lo=0.01, hi=20, step=0.05, unit="%"),
            _f("tgt_pct", "Target (% from entry)", "Profit target this % away from the entry price. 0 = no target "
               "(exit by stop, trailing, time exit or {sq}).", hi=50, step=0.05, unit="%"),
        ]},
    ]


# Parameters shared by both setups (management + timing)
def _management() -> list[dict]:
    return [
        _f("part_pct", "Book partial profit at (%)", "Book part of the position once the trade is this % in profit. 0 = off.",
           hi=50, step=0.05, unit="%"),
        _f("part_frac", "Partial size", "Fraction of the position booked at the partial level (0.5 = half).",
           lo=0.05, hi=0.95, step=0.05, show={"part_pct": "positive"}),
        _f("be", "Stop to break-even after partial", "After the partial is booked, move the stop to the entry price.",
           kind="choice", options=_opts({0: "no", 1: "yes"}), show={"part_pct": "positive"}),
        _f("trail_pct", "Trailing stop (% behind best price)", "Once active, the stop follows this % behind the best price "
           "reached. 0 = off.", hi=20, step=0.05, unit="%"),
        _f("trail_after_pct", "Start trailing after (% profit)", "The trailing stop starts once the trade is this % in profit.",
           hi=50, step=0.05, unit="%", show={"trail_pct": "positive"}),
        _f("max_hold", "Time exit (minutes)", "Close the trade after this many minutes if neither stop nor target was hit. 0 = off.",
           kind="int", hi=375, step=1, unit="min"),
        _f("last_entry", "No new trades after", "Latest time a new trade can be opened. Open trades are still closed at {sq}.",
           kind="time"),
        _f("max_trades", "Max trades per day", "After a trade closes a new signal is needed for the next one.",
           kind="int", lo=1, hi=20, step=1),
    ]


BREAKOUT_FIELDS = [
    {"group": "Opening range & breakout", "fields": [
        _f("or_start", "Opening range starts at", "Start of the opening range. {start} = the market open; on MCX a later "
           "range such as 18:30 (US session) is also possible.", kind="time"),
        _f("or_min", "Opening range (minutes)", "Minutes from the range start that make the range. 15 = high/low of {start}-{start15}.",
           kind="int", lo=1, hi=240, step=1, unit="min"),
        _f("trig", "Breakout trigger", "Close: a 1-minute candle must close beyond the range. Wick: price only has to trade beyond it.",
           kind="choice", options=_opts({0: "candle close", 1: "wick (price touches)"})),
        _f("buf_pct", "Buffer beyond the range (%)", "Extra distance beyond the range high/low, in % of that price, before it "
           "counts as a breakout. 0 = none.", hi=5, step=0.01, unit="%"),
        _f("confirm", "Extra confirming closes", "Further candle closes beyond the level needed before entering (close trigger, immediate entry).",
           kind="int", hi=10, step=1, show={"trig": [0], "entry": [0]}),
        _f("vol_mult", "Volume filter (x OR average)", "Breakout candle volume must be at least this many times the average opening-range candle. 0 = off.",
           hi=20, step=0.1, unit="x"),
    ]},
    {"group": "Entry", "fields": [
        _f("entry", "Entry", "Immediately on the breakout, or wait for a pullback to the level and enter when price closes beyond it again.",
           kind="choice", options=_opts({0: "immediately", 1: "after a pullback"})),
        _f("pb_tol_pct", "Pullback: how close to the level (%)", "Price must come back to within this % of the level.",
           hi=5, step=0.01, unit="%", show={"entry": [1]}),
        _f("pb_window", "Pullback: wait up to (minutes)", "Give up if no pullback happens within this time.",
           kind="int", lo=1, hi=375, step=1, unit="min", show={"entry": [1]}),
        _f("pb_inval_pct", "Pullback: cancel if back inside by (%)", "Cancel the setup if price closes this % back inside the range.",
           hi=10, step=0.01, unit="%", show={"entry": [1]}),
        _f("max_dist_pct", "Don't chase beyond (%)", "Skip the trade if the entry is more than this % beyond the level. 0 = no limit.",
           hi=20, step=0.05, unit="%"),
        _f("direction", "Direction", "Which breakouts to trade.",
           kind="choice", options=_opts({0: "long and short", 1: "long only", -1: "short only"})),
    ]},
    *_stop_target(),
    {"group": "Trade management", "fields": _management()},
]

REVERSAL_FIELDS = [
    {"group": "Opening range & breakout", "fields": [
        _f("or_start", "Opening range starts at", "Start of the opening range. {start} = the market open; on MCX a later "
           "range such as 18:30 (US session) is also possible.", kind="time"),
        _f("or_min", "Opening range (minutes)", "Minutes from the range start that make the range.",
           kind="int", lo=1, hi=240, step=1, unit="min"),
        _f("trig", "Breakout trigger", "How the first breakout is detected.",
           kind="choice", options=_opts({0: "candle close", 1: "wick (price touches)"})),
        _f("buf_pct", "Buffer beyond the range (%)", "Extra distance beyond the range high/low, in % of that price, before it "
           "counts as a breakout.", hi=5, step=0.01, unit="%"),
    ]},
    {"group": "Retest & failure", "fields": [
        _f("min_move_pct", "Minimum run beyond the level (%)", "How far price must travel past the level, in %, before a "
           "reversal counts. 0 = any.", hi=10, step=0.01, unit="%"),
        _f("rt_tol_pct", "Retest: how close to the level (%)", "Price must come back to within this % of the level to count as a retest.",
           hi=5, step=0.01, unit="%"),
        _f("min_retests", "Retests needed", "Separate retests needed before the failure. 0 = none needed.",
           kind="int", hi=10, step=1),
        _f("window", "Whole setup within (minutes)", "Breakout, retest and failure must all happen within this time, else the setup is dropped.",
           kind="int", lo=1, hi=375, step=1, unit="min"),
        _f("fail_buf_pct", "Failure: close back inside by (%)", "How far back inside the range, in %, the failure candle must close.",
           hi=5, step=0.01, unit="%"),
        _f("reject", "Rejection candle", "Extra condition on the failure candle.", kind="choice",
           options=_opts({0: "any close back inside", 1: "candle closes against the breakout",
                          2: "strong rejection (closes in the far third)"})),
        _f("confirm", "Wait for follow-through candle", "Enter one candle later, only if it continues in the reversal direction.",
           kind="choice", options=_opts({0: "no", 1: "yes"})),
        _f("vol_mult", "Volume filter (x OR average)", "Failure candle volume must be at least this many times the average opening-range candle. 0 = off.",
           hi=20, step=0.1, unit="x"),
    ]},
    *_stop_target(),
    {"group": "Trade management", "fields": _management()},
]

FIELDS = {"breakout": BREAKOUT_FIELDS, "reversal": REVERSAL_FIELDS}
MINUTE_LIMITS = ("max_hold", "pb_window", "window")      # at most one session long

# Ready-made starting points, so the form never starts empty (NSE; see defaults_for).
DEFAULTS = {"breakout": {**bo.DEFAULTS}, "reversal": {**rv.DEFAULTS}}


def defaults_for(setup: str, session: Session = NSE) -> dict:
    d = dict(DEFAULTS[setup])
    d["or_start"] = 0.0
    d["last_entry"] = float(session.index(op.DEFAULT_LAST_ENTRY[session.name][setup]))
    return d


def fields_for(setup: str, session: Session = NSE) -> list[dict]:
    """The form groups with this session's times and limits filled in."""
    groups = copy.deepcopy(FIELDS[setup])
    sub = {"{sq}": session.time(session.square_off), "{start}": session.start, "{start15}": session.time(15)}
    for g in groups:
        for f in g["fields"]:
            for k, v in sub.items():
                f["help"] = f["help"].replace(k, v)
            if f["key"] in MINUTE_LIMITS:
                f["max"] = session.bars
            if f["kind"] == "time":
                f["min"], f["max"] = session.time(TIME_LO[f["key"]]), session.time(last_bar(session))
    return groups


def _public_value(field: dict, v, session: Session = NSE):
    if field["kind"] == "time":
        return session.time(int(v))
    return int(v) if float(v).is_integer() else round(float(v), 4)


def schema(session: Session = NSE) -> dict:
    out = {"session": session.public()}
    for setup in FIELDS:
        groups = fields_for(setup, session)
        d = defaults_for(setup, session)
        out[setup] = {
            "groups": groups,
            "defaults": {f["key"]: _public_value(f, d[f["key"]], session) for g in groups for f in g["fields"]},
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


def clean(setup: str, raw: dict | None, session: Session = NSE) -> dict:
    """User input -> full engine configuration. Raises ValueError with readable messages."""
    if setup not in FIELDS:
        raise ValueError(f"unknown setup {setup!r}")
    raw = raw or {}
    cfg = defaults_for(setup, session)
    errors = []
    fields = fields_for(setup, session)
    fields = [f for g in fields for f in g["fields"]]
    for f in fields:
        if f["key"] not in raw or raw[f["key"]] in (None, ""):
            continue
        v = raw[f["key"]]
        try:
            if f["kind"] == "time":
                idx = session.index(str(v)[:5])
                if not TIME_LO[f["key"]] <= idx <= last_bar(session):
                    errors.append(f"{f['label']}: must be between {f['min']} and {f['max']}")
                    continue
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
    if cfg["or_start"] + cfg["or_min"] >= session.square_off:
        errors.append(f"The opening range must end before the {session.time(session.square_off)} square-off")
    elif cfg["last_entry"] <= cfg["or_start"] + cfg["or_min"]:
        errors.append("'No new trades after' must be later than the end of the opening range "
                      f"({session.time(int(cfg['or_start'] + cfg['or_min']))})")
    if setup == "breakout" and cfg["trig"] == 1:
        cfg["confirm"] = 0.0  # extra confirming closes only apply to close breakouts
    if errors:
        raise ValueError("; ".join(errors))
    return cfg


# ------------------------------------------------------------------ run

def _trades_out(t: dict, setup: str, session: Session = NSE) -> list[dict]:
    if not t:
        return []
    reg = t.get("regime")
    out = []
    for i in range(len(t["day"])):
        rv_ = reg[i] if reg is not None else np.nan
        out.append({
            "day": str(data.ordinal_to_date(int(t["date"][i]))),
            "setup": str(t["setup"][i]) if "setup" in t else setup,
            "contract": (str(t["contract"][i]) or None) if "contract" in t else None,
            "side": int(t["side"][i]),
            "entry_time": session.time(int(t["entry_t"][i])),
            "exit_time": session.time(int(t["exit_t"][i]) + 1),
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


def day_chart(symbol: str, day: date) -> dict:
    """One session's 1-minute candles plus that day's ATR (previous 14 sessions, as the engine uses it),
    for drawing a trade with its opening range, stop-loss and target."""
    b = data.load(symbol)
    want = data.date_to_ordinal(day)
    hit = np.nonzero(b.days == want)[0]
    if not len(hit):
        raise LookupError(f"no 1-minute data for {symbol} on {day}")
    d = int(hit[0])
    ses = b.session
    lo = max(0, d - features.ATR_DAYS - 1)                        # only the days the ATR needs
    sub = b.slice(data.ordinal_to_date(int(b.days[lo])), day)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)      # all-NaN rows
        dh, dl = np.nanmax(sub.h, axis=1), np.nanmin(sub.l, axis=1)
    prev_close = np.concatenate([[np.nan], sub.cf[:-1, -1]])
    if sub.pc is not None:        # continuous commodity: the same contract's previous close (as features.compute)
        prev_close = np.where(np.isfinite(sub.pc), sub.pc, prev_close)
    tr = np.fmax(dh, prev_close) - np.fmin(dl, prev_close)
    atr = features.rolling_prior_mean(tr, features.ATR_DAYS)[-1]
    ok = np.isfinite(b.o[d]) & np.isfinite(b.h[d]) & np.isfinite(b.l[d]) & np.isfinite(b.c[d])
    idx = np.nonzero(ok)[0]
    r2 = lambda a: [round(float(x), 2) for x in a]  # noqa: E731
    return {
        "symbol": symbol, "day": str(day), "session": ses.public(), "contract": b.contract_on(d),
        "atr": round(float(atr), 4) if np.isfinite(atr) else None,
        "prev_close": _num(prev_close[-1]),
        "bars": {"i": idx.tolist(), "o": r2(b.o[d, idx]), "h": r2(b.h[d, idx]), "l": r2(b.l[d, idx]),
                 "c": r2(b.c[d, idx]), "v": [int(x) if np.isfinite(x) else 0 for x in b.v[d, idx]]},
    }


def run(symbol: str, configs: dict[str, dict], risk_amount: float = 1000.0,
        start: date | None = None, end: date | None = None, cost_pct: float = 0.0,
        capital: float | None = None, split: date | None = None) -> dict:
    """configs: {"breakout": cleaned cfg, "reversal": cleaned cfg} (one or both; cleaned with the symbol's session).
    Both -> also "combined". cost_pct: round-trip costs taken off every trade (sector studies); capital adds the
    money view (return %, Rs, after costs) per setup: {"full"}, plus {"optimisation", "verification"} before / from
    `split` when given."""
    t0 = time.time()
    # Simulate on the full history so ATR / averages for the first days of a date range use the days before it,
    # then keep only the sessions inside [start, end].
    b = data.load(symbol)
    ses = b.session
    if not len(b.days):
        raise ValueError("no complete sessions of 1-minute data for this symbol yet")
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
        t = op.run_trades(name, b, f, cfg, rk, cost_pct)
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
            "trades": _trades_out(t, name, ses),
        }
        if capital:
            from .sector import money
            m = {"full": money(t or None, None, capital)}
            if split is not None and t:
                ver = t["date"] >= data.date_to_ordinal(split)
                m["optimisation"], m["verification"] = money(t, ~ver, capital), money(t, ver, capital)
            results[name]["money"] = m
        if name in configs:
            results[name]["rules"] = op.describe(name, configs[name], ses, float(b.avg_price))
            results[name]["config"] = {fd["key"]: _public_value(fd, configs[name][fd["key"]], ses)
                                       for g in FIELDS[name] for fd in g["fields"]}
    days = b.days[in_range]
    return {
        "symbol": symbol,
        "data": {"first": str(data.ordinal_to_date(int(days[0]))), "last": str(data.ordinal_to_date(int(days[-1]))),
                 "sessions": int(in_range.sum()), "tradable_sessions": int(ok_days.sum()),
                 "available": [str(data.ordinal_to_date(int(b.days[0]))), str(data.ordinal_to_date(int(b.days[-1])))],
                 "median_atr_pts": round(atr_med, 2) if np.isfinite(atr_med) else None,
                 "median_atr_pct": round(atr_med / b.avg_price * 100, 2) if np.isfinite(atr_med) and b.avg_price else None,
                 "avg_price": round(float(b.avg_price), 2), "session": ses.public(),
                 "point_value": op._point_value(symbol)},
        "risk_amount": risk_amount,
        "cost_pct": cost_pct, "capital": capital,
        "results": results,
        "runtime_sec": round(time.time() - t0, 2),
    }
