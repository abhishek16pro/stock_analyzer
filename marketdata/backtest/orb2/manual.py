"""ORB Lab "Backtest my settings": run the user's own settings of the ORB strategy (opening range breakout +
reversal, unified.py) on a stock's history.

No optimisation and no hold-out period: one configuration, simulated over every stored session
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
from . import checks
from . import features
from . import metrics as mt
from . import optimize as op
from . import regime as rg
from . import unified as un
from .engine import REASONS

SETUPS = {"orb": un}
TIME_LO = {"or_start": 0, "last_entry": 1}       # earliest bar for each time field
OPTIONAL_TIME = ("last_entry",)                   # blank = off (stored as 0)


def last_bar(session: Session) -> int:
    """Last bar on which a new entry can still be opened before the square-off."""
    return session.square_off - 1


def _f(key, label, help, kind="float", lo=0.0, hi=None, step=None, options=None, show=None, unit=None):
    return {"key": key, "label": label, "help": help, "kind": kind, "min": lo, "max": hi, "step": step,
            "options": options, "show": show, "unit": unit}


def _opts(d: dict) -> list[dict]:
    return [{"value": k, "label": v} for k, v in d.items()]


# Every distance is a percentage of price (no ATR). Around a level: % of the level's price; stop and target: % of
# the entry price.

def _stop_target() -> list[dict]:
    return [
        {"group": "Breakout stop-loss & target", "fields": [
            _f("sl_pct", "Stop-loss (% from entry)", "Breakout trades: the stop is this % away from the entry price. Example: entry 1,000 and "
               "0.5% = stop at 995 for a long, 1,005 for a short.", lo=0.01, hi=20, step=0.05, unit="%"),
            _f("tgt_pct", "Target (% from entry)", "Breakout trades: profit target this % away from the entry price. A trade exits at "
               "the stop-loss, the target or {sq}, whichever comes first.", lo=0.01, hi=50, step=0.05, unit="%"),
        ]},
    ]


# Exits are only stop-loss, target or the square-off (no partial booking, break-even, trailing stop or time exit).
# Optional entry cut-off: blank = new trades until the square-off (the optimiser fills it in when later hours lost).
def _timing() -> list[dict]:
    return [
        _f("last_entry", "No new trades after (optional)", "Leave blank to allow new trades until {sq}. The optimiser "
           "fills this in when trades entered from that hour on lost money in its optimisation period. Open trades "
           "still close at {sq}.", kind="time"),
    ]


ORB_FIELDS = [
    {"group": "Opening range", "fields": [
        _f("or_start", "Opening range starts at", "Start of the opening range. {start} = the market open; on MCX a later "
           "range such as 18:30 (US session) is also possible.", kind="time"),
        _f("or_min", "Opening range (minutes)", "Minutes from the range start that make the range. "
           "15 = high/low of {start}-{start15}. A breakout = a 1-minute candle closing above "
           "the range high (buy) or below the range low (sell).", kind="int", lo=1, hi=240, step=1, unit="min"),
    ]},
    *_stop_target(),
    {"group": "Reversal trades", "fields": [
        _f("cons_bars", "Consolidation (candles)", "The breakout fails when a candle closes back inside the "
           "range. That candle and the next ones, this many in all, form the consolidation box (highest high, lowest "
           "low). The first close beyond the box on the side opposite the breakout opens the reversal trade at that "
           "close (an open breakout trade is closed there). A close back beyond the range on the breakout side cancels "
           "the box. No reversal if the breakout reached its target. The optimiser tries 3, 5, 10, 15 and 20.",
           kind="int", lo=1, hi=un.CONS_MAX, step=1, unit="candles"),
        _f("rev_sl_pct", "Reversal stop-loss (% from entry)", "Reversal trades: the stop is this % away from the entry "
           "price.", lo=0.01, hi=20, step=0.05, unit="%"),
        _f("rev_tgt_pct", "Reversal target (% from entry)", "Reversal trades: profit target this % away from the entry "
           "price. Exits at the stop-loss, the target or {sq}, whichever comes first.", lo=0.01, hi=50, step=0.05,
           unit="%"),
    ]},
    {"group": "Entry cut-off", "fields": _timing()},
]

FIELDS = {"orb": ORB_FIELDS}
MINUTE_LIMITS = ("max_hold", "pb_window", "window")      # at most one session long

# Ready-made starting points, so the form never starts empty (NSE; see defaults_for).
DEFAULTS = {"orb": {**un.DEFAULTS}}


def defaults_for(setup: str, session: Session = NSE) -> dict:
    d = dict(DEFAULTS[setup])
    d["or_start"] = 0.0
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
    if field["key"] in OPTIONAL_TIME and not v:
        return ""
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
    elif cfg.get("last_entry") and cfg["last_entry"] <= cfg["or_start"] + cfg["or_min"]:
        errors.append("'No new trades after' must be later than the end of the opening range "
                      f"({session.time(int(cfg['or_start'] + cfg['or_min']))})")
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
            "kind": un.KINDS[int(t["kind"][i])] if "kind" in t and np.isfinite(t["kind"][i]) else None,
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
            "break_time": _bar_time(t, "breakout_t", i, session),
            "cons_time": _bar_time(t, "cons_t", i, session),     # reversals: the consolidation box (chart)
            "box_high": _num(t["box_high"][i]) if "box_high" in t else None,
            "box_low": _num(t["box_low"][i]) if "box_low" in t else None,
        })
    return out


def _bar_time(t: dict, col: str, i: int, session: Session):
    """For reversal trades: the time of the day's breakout they reverse (chart); None for breakout trades."""
    if col not in t or "setup" not in t or t["setup"][i] != "reversal":
        return None
    v = float(t[col][i])
    return session.time(int(v)) if np.isfinite(v) and v >= 0 else None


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


def _by_entry_time(t: dict, session: Session, first_bar: int = 0) -> list[dict]:
    return checks.by_entry_time(t, session, first_bar)


def _trigger_test(b, f, cfg: dict, in_range: np.ndarray, regime_kw: dict, cost_pct: float) -> list[dict]:
    return checks.trigger_test(b, f, cfg, {"all": in_range}, regime_kw, cost_pct)["all"]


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
    """configs: {"orb": cleaned cfg} (cleaned with the symbol's session). cost_pct: round-trip costs taken off every trade (sector studies); capital adds the
    money view (return %, Rs, after costs) per setup: {"full"}, plus {"optimisation", "verification"} before / from
    `split` when given."""
    t0 = time.time()
    # settings saved before a key existed (e.g. older sector studies) run with that key's default
    configs = {k: ({**SETUPS[k].DEFAULTS, **v} if k in SETUPS else v) for k, v in configs.items()}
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
        store[name] = un.label_trades(t) if t and len(t["day"]) else {}
    results = {}
    for name, t in store.items():
        results[name] = {
            "summary": mt.summary(t or None, None, risk_amount),
            "regimes": mt.by_regime(t or None),
            "months": _months(t),
            "by_entry_time": _by_entry_time(t, ses, int(configs[name]["or_start"] + configs[name]["or_min"])
                                            if name in configs else 0),
            "equity": _equity(t),
            "trades": _trades_out(t, name, ses),
        }
        if t and "setup" in t and len(un.LEGS) > 1:     # breakout vs reversal trades inside the strategy
            results[name]["by_setup"] = {leg: mt.summary(t, t["setup"] == leg, risk_amount) for leg in un.LEGS}
        if capital:
            from .sector import money
            m = {"full": money(t or None, None, capital)}
            if split is not None and t:
                ver = t["date"] >= data.date_to_ordinal(split)
                m["optimisation"], m["verification"] = money(t, ~ver, capital), money(t, ver, capital)
            results[name]["money"] = m
        if name == "orb" and name in configs:
            results[name]["trigger_test"] = _trigger_test(b, f, configs[name], in_range, rk, cost_pct)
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
