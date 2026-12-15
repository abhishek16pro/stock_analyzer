"""Per-stock optimisation for ORB v2. Every stock is optimised and reported on its own.

Periods (per stock, counted back from its latest session, so they grow with more history):
  verification  the last `verify_months` calendar months. NEVER used for any choice.
  optimisation  everything before that, with anchored walk-forward inside it:
                fold i trains on all optimisation days before test window i (3 windows covering the
                second half of the optimisation period).

Strategy: ORB breakout + reversal on one opening range (unified.py, setup key "orb"); the older
single-setup modules (breakout.py, reversal.py) remain for the manual-backtest tests and old studies only.
Search in stages to limit the number of combinations:
  1. opening range (start, minutes)                                                   -> top K
  2. breakout stop % x target %                                                       -> top K
  3. reversal consolidation length (candles in the box after the close back inside)   -> top K
  4. reversal stop % x reversal target %                                              -> best
  then the entry cut-off (auto_cutoff: the first hour that lost money, optimisation days only).
(ORB: breakout = the day's first candle close beyond the range; reversal = the opposite trade when the breakout
fails: price closes back inside the range, consolidates for `cons_bars` candles and closes beyond that box on
the side opposite the breakout; exits = stop, target or square-off only. The older setups
also search more rules in more stages.)
All distances are % of price (no ATR), so the same grid fits every stock and commodity.
Each stage ranks by a robustness score (metrics.score: t-statistic of daily R, minus a drawdown
penalty, ineligible below a minimum trade count) blended 50/50 with the mean score of its neighbours in
the grid (same setting, one step away on one axis) so isolated lucky settings lose to stable regions.
The same pipeline is run for every walk-forward fold (selection on that fold's training days only,
measured on its test window) and once on the full optimisation period (the frozen configuration).
"""
from __future__ import annotations

import itertools
import time
from datetime import date

import numpy as np

from ...sessions import MCX, NSE, Session
from .. import data
from . import breakout as bo
from . import checks
from . import features
from . import metrics as mt
from . import regime as rg
from . import reversal as rv
from . import unified as un
from .engine import AGG

STRATEGIES = ("orb",)                    # what optimise_stock optimises (one strategy: breakout + reversal)

SETTINGS = {
    "verify_months": 3,
    "wf_folds": 3,
    "top_k": 3,
    "batch": 400,
    "min_trades": {"orb": 30, "breakout": 30, "reversal": 15},
    "risk_amount": 1000.0,                 # Rs risked per trade, for the rupee view only
    "regime": dict(rg.DEFAULTS),
    "regime_filter_min_trades": 8,
    "cost_pct": 0.0,                       # round-trip costs, % of entry (sector studies set it; orb2/costs.py)
}


# ------------------------------------------------------------------ grids

# Session-specific axes. NSE: the opening range starts at 09:15; entry deadlines 11:15 / 12:15 / 14:30 (breakout)
# and 12:15 / 13:30 / 14:30 (reversal). MCX (09:00-23:30/23:55): the range starts at the 09:00 open or at
# 18:30 (US data / COMEX open, when gold and silver move most); entry deadlines from midday to 23:00.
SESSION_AXES = {
    "NSE": {"or_start": [0],
            "last_entry": {"breakout": [NSE.index("11:15"), NSE.index("12:15"), NSE.index("14:30")],
                           "reversal": [NSE.index("12:15"), NSE.index("13:30"), NSE.index("14:30")],
                           "orb": [NSE.index(x) for x in ("11:15", "12:15", "13:30", "14:30")]}},
    "MCX": {"or_start": [MCX.index("09:00"), MCX.index("18:30")],
            "last_entry": {k: [MCX.index(t) for t in ("12:00", "15:00", "18:00", "21:00", "23:00")]
                           for k in ("breakout", "reversal", "orb")}},
}
# Default entry deadline when the user's own settings start from the defaults (manual backtest).
DEFAULT_LAST_ENTRY = {"NSE": {"breakout": "12:15", "reversal": "13:30", "orb": "13:30"},
                      "MCX": {"breakout": "21:00", "reversal": "21:00", "orb": "21:00"}}
STAGE_NAMES = {"orb": ["opening range", "breakout stop-loss & target", "reversal consolidation", "reversal stop-loss & target"],
               "breakout": ["entry rules", "stops, targets, management", "filters, timing"],
               "reversal": ["entry rules", "stops, targets, management", "filters, timing"]}


# Stop and target, % from the entry price (target 0 = none: held to stop / trail / time / square-off).
SL_PCT = [0.25, 0.4, 0.6, 0.8, 1.0, 1.5]
TGT_PCT = [0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 0.0]
CONS_BARS = list(checks.CONS_TEST)          # ORB reversal: candles in the consolidation box


def grids(setup: str, session: Session = NSE) -> list[dict]:
    """Stage axes. Each axis is a list of options; an option is a value or a dict of several params."""
    ax = SESSION_AXES[session.name]
    off = {"part_pct": 0.0, "be": 0, "trail_pct": 0.0, "trail_after_pct": 0.5, "max_hold": 0}
    mgmt = [dict(off),
            {**off, "part_pct": 0.5, "be": 1},
            {**off, "part_pct": 1.0, "be": 1},
            {**off, "trail_pct": 0.5, "trail_after_pct": 0.5},
            {**off, "trail_pct": 1.0, "trail_after_pct": 1.0},
            {**off, "max_hold": 60}]
    if setup == "orb":
        # Breakout (the day's first close beyond the range) + reversal when it fails; exits are stop, target or
        # square-off only. Searched: the range, the breakout stop/target, the reversal consolidation length and stop/target.
        tgt = [x for x in TGT_PCT if x > 0]
        return [
            {"or_start": ax["or_start"], "or_min": [5, 10, 15, 20, 30, 45, 60]},
            {"sl_pct": SL_PCT, "tgt_pct": tgt},
            {"cons_bars": CONS_BARS},
            {"rev_sl_pct": SL_PCT, "rev_tgt_pct": tgt},
        ]
    if setup == "breakout":
        entry_opts = [{"trig": 0, "confirm": 0, "entry": 0}, {"trig": 0, "confirm": 1, "entry": 0},
                      {"trig": 1, "confirm": 0, "entry": 0}, {"trig": 0, "confirm": 0, "entry": 1},
                      {"trig": 1, "confirm": 0, "entry": 1}]
        return [
            {"or_start": ax["or_start"], "or_min": [5, 10, 15, 20, 30, 45, 60], "entry_rule": entry_opts,
             "buf_pct": [0.0, 0.05], "vol_mult": [0.0, 1.5]},
            {"sl_pct": SL_PCT, "tgt_pct": TGT_PCT, "mgmt": mgmt},
            {"max_dist_pct": [0.0, 0.2, 0.4], "last_entry": ax["last_entry"]["breakout"],
             "max_trades": [1, 2, 3], "direction": [0, 1, -1]},
        ]
    return [
        {"or_start": ax["or_start"], "or_min": [5, 10, 15, 30, 60], "trig": [0, 1], "min_move_pct": [0.0, 0.2],
         "rt_tol_pct": [0.05, 0.15], "window": [30, 90], "min_retests": [1, 2], "reject": [0, 1, 2], "confirm": [0, 1]},
        {"sl_pct": SL_PCT, "tgt_pct": TGT_PCT, "mgmt": mgmt},
        {"vol_mult": [0.0, 1.5], "fail_buf_pct": [0.0, 0.05],
         "last_entry": ax["last_entry"]["reversal"], "max_trades": [1, 2, 3]},
    ]


def expand(bases: list[dict], axes: dict, valid) -> tuple[list[dict], list[tuple]]:
    names = list(axes)
    combos, coords = [], []
    for bi, base in enumerate(bases):
        for idx in itertools.product(*[range(len(axes[n])) for n in names]):
            c = dict(base)
            for n, i in zip(names, idx):
                opt = axes[n][i]
                c.update(opt if isinstance(opt, dict) else {n: opt})
            if valid(c):
                combos.append(c)
                coords.append((bi, *idx))
    return combos, coords


def neighbour_lists(coords: list[tuple]) -> list[list[int]]:
    where = {c: i for i, c in enumerate(coords)}
    out = []
    for c in coords:
        nb = []
        for ax in range(1, len(c)):
            for d in (-1, 1):
                k = list(c)
                k[ax] += d
                j = where.get(tuple(k))
                if j is not None:
                    nb.append(j)
        out.append(nb)
    return out


def stable_score(raw: np.ndarray, nbs: list[list[int]]) -> np.ndarray:
    capped = np.where(np.isfinite(raw), raw, -1.0)          # ineligible neighbours count as a penalty
    nb_mean = np.array([capped[n].mean() if n else 0.0 for n in nbs])
    return np.where(np.isfinite(raw), 0.5 * raw + 0.5 * nb_mean, -np.inf)


# ------------------------------------------------------------------ simulation helpers

SETUPS = {"orb": un, "breakout": bo, "reversal": rv}


def run_aggs(setup: str, b, f, combos: list[dict], batch: int, cost_pct: float = 0.0) -> np.ndarray:
    mod = SETUPS[setup]
    out = np.zeros((len(AGG), len(combos), len(b.days)))
    for i in range(0, len(combos), batch):
        book = mod.simulate(b, f, combos[i:i + batch], cost_pct=cost_pct)
        out[:, i:i + batch] = book.agg
    return out


def run_trades(setup: str, b, f, combo: dict, regime_kw: dict, cost_pct: float = 0.0) -> dict:
    book = SETUPS[setup].simulate(b, f, [combo], record=True, regime_kw=regime_kw, cost_pct=cost_pct)
    t = book.trade_table()
    if t:
        un.label_trades(t)
        t["date"] = b.days[t["day"]]
        if b.contract is not None:                      # continuous commodity: futures contract traded
            t["contract"] = b.contract[t["day"]]
    return t


CUTOFF_MIN_TRADES = 5      # an hour with fewer optimisation trades than this is too thin to judge


def auto_cutoff(setup: str, b, f, cfg: dict | None, days: np.ndarray, regime_kw: dict, cost_pct: float = 0.0):
    """ORB entry cut-off from the data. The chosen settings are run with no cut-off; on `days` only (the
    optimisation / fold training days) the trades are grouped by the clock hour of entry. The FIRST hour whose
    total R is negative (with at least CUTOFF_MIN_TRADES trades) becomes `last_entry`: no new trades from the start
    of that hour, for the rest of the day. The first hour after the opening range is never cut (it is where the
    strategy trades most). No losing hour = no cut-off (last_entry 0).
    Returns (config, info or None, trades without the cut-off)."""
    if setup != "orb" or not cfg:
        return cfg, None, {}
    base = {**cfg, "last_entry": 0}
    t = run_trades(setup, b, f, base, regime_kw, cost_pct)
    if not t:
        return base, None, t
    m = days[t["day"]]
    et, r, pts = t["entry_t"][m], t["r"][m], t["pts"][m]
    ses = b.session
    start = int(ses.start[:2]) * 60 + int(ses.start[3:5])
    hour = (start + et) // 60
    for h in np.unique(hour)[1:]:                     # skip the first hour after the range
        in_h = hour == h
        if in_h.sum() < CUTOFF_MIN_TRADES or r[in_h].sum() >= 0:
            continue
        c = int(h) * 60 - start                       # bar where that hour starts
        tail = et >= c
        info = {"time": ses.time(c), "hour_trades": int(in_h.sum()), "hour_r": round(float(r[in_h].sum()), 2),
                "trades": int(tail.sum()), "r": round(float(r[tail].sum()), 2),
                "pts": round(float(pts[tail].sum()), 2), "of_trades": int(len(et))}
        return {**base, "last_entry": float(c)}, info, t
    return base, None, t


# ------------------------------------------------------------------ periods

def verify_start(last: date, verify_months: int) -> date:
    y, m = divmod(last.year * 12 + last.month - 1 - verify_months, 12)
    return date(y, m + 1, min(last.day, 28))


def periods(b, verify_months: int, folds: int, vstart: date | None = None):
    """Optimisation / verification masks. `vstart` fixes the verification start (sector studies: the same date
    for every stock); default = `verify_months` before the stock's last session."""
    vstart = vstart or verify_start(data.ordinal_to_date(int(b.days[-1])), verify_months)
    v_ord = data.date_to_ordinal(vstart)
    opt = b.days < v_ord
    ver = b.days >= v_ord
    opt_idx = np.nonzero(opt)[0]
    n = len(opt_idx)
    fold_masks = []
    edges = [n // 2 + (n - n // 2) * i // folds for i in range(folds + 1)]
    for i in range(folds):
        tr = np.zeros(len(b.days), bool)
        te = np.zeros(len(b.days), bool)
        tr[opt_idx[:edges[i]]] = True
        te[opt_idx[edges[i]:edges[i + 1]]] = True
        fold_masks.append((tr, te))
    return opt, ver, fold_masks, vstart


# ------------------------------------------------------------------ pipeline

def optimise_setup(setup: str, b, f, opt, fold_masks, s: dict, log) -> dict:
    mod = SETUPS[setup]
    stages = grids(setup, b.session)
    min_full = s["min_trades"][setup]
    opt_days = opt.sum()
    windows = [("final", opt)] + [(f"fold{i + 1}", tr) for i, (tr, _) in enumerate(fold_masks)]
    min_tr = {name: max(8, int(round(min_full * m.sum() / max(opt_days, 1)))) for name, m in windows}

    # ORB searches without a cut-off (auto_cutoff sets one afterwards); the older setups start from a default deadline
    first = {} if setup == "orb" else {"last_entry": b.session.index(DEFAULT_LAST_ENTRY[b.session.name][setup])}
    bases = [mod.default_combo(**first)]
    allowed = {name: None for name, _ in windows}         # None = every combination of the stage
    tested = 0
    stage_tables = []
    done_stages, last_combos, last_picks = 0, [], {}
    records: list[dict] = []          # every tested combination (final window stats), for reproducibility
    for si, axes in enumerate(stages):
        if not bases:
            break
        combos, coords = expand(bases, axes, mod.valid)
        t0 = time.time()
        agg = run_aggs(setup, b, f, combos, s["batch"], s.get("cost_pct", 0.0))
        tested += len(combos)
        nbs = neighbour_lists(coords)
        base_of = np.array([c[0] for c in coords])
        k = 1 if si == len(stages) - 1 else s["top_k"]
        picks = {}
        for name, mask in windows:
            raw, _ = mt.score(agg, mask, min_tr[name])
            sc = stable_score(raw, nbs)
            if allowed[name] is not None:
                sc = np.where(np.isin(base_of, allowed[name]), sc, -np.inf)
            order = [int(i) for i in np.argsort(-sc) if np.isfinite(sc[i])][:k]
            picks[name] = order
            if name == "final":
                st = mt.window_stats(agg, mask)
                records.append({"stage": si + 1, "params": [_public(c) for c in combos],
                                "trades": st["n"].astype(int).tolist(), "pf": np.round(st["pf"], 3).tolist(),
                                "exp_r": np.round(st["exp_r"], 4).tolist(), "net_pts": np.round(st["pts"], 2).tolist(),
                                "score": [round(float(x), 4) if np.isfinite(x) else None for x in sc]})
                stage_tables.append({
                    "stage": si + 1, "combinations": len(combos), "name": STAGE_NAMES[setup][si],
                    "top": [{"config": _public(combos[i]), "score": round(float(sc[i]), 3),
                             "trades": int(st["n"][i]), "pf": round(float(st["pf"][i]), 2),
                             "exp_r": round(float(st["exp_r"][i]), 3), "net_pts": round(float(st["pts"][i]), 2)}
                            for i in [int(j) for j in np.argsort(-sc)[:10] if np.isfinite(sc[j])]],
                })
        log(f"{setup} stage {si + 1}: {len(combos)} combinations in {time.time() - t0:.1f}s")
        union = sorted({i for p in picks.values() for i in p})
        remap = {old: new for new, old in enumerate(union)}
        bases = [combos[i] for i in union]
        allowed = {name: [remap[i] for i in p] for name, p in picks.items()}
        done_stages, last_combos, last_picks = si + 1, combos, picks
    if done_stages == len(stages):
        final = {name: (last_combos[p[0]] if p else None) for name, p in last_picks.items()}
    else:
        final = {name: None for name, _ in windows}
    return {"final": final, "tested": tested, "stages": stage_tables, "records": records}


def _public(c: dict) -> dict:
    return {k: (int(v) if float(v).is_integer() else round(float(v), 4)) for k, v in c.items()}


# ------------------------------------------------------------------ readable configuration

def _pct(v) -> str:
    return f"{float(v):g}%"


def describe(setup: str, c: dict | None, session: Session = NSE, price: float | None = None) -> list[list[str]]:
    """The configuration as plain rules. `price` (a typical price) adds rupee examples for the % distances."""
    if not c:
        return []
    if setup == "orb":
        return _describe_orb(c, session, price)
    t = lambda i: session.time(int(i))  # noqa: E731
    sq = session.time(session.square_off)
    ors = int(c.get("or_start", 0))
    ex = (lambda v: f" (~{float(v) * price / 100:,.2f} pts at {price:,.0f})") if price else (lambda v: "")
    trig = "candle close beyond the level" if c["trig"] == 0 else "price trades beyond the level (wick)"
    buf = f" + {_pct(c['buf_pct'])} buffer" if c.get("buf_pct") else ""
    vol = f"bar volume >= {c['vol_mult']} x opening-range average" if c.get("vol_mult") else "none"
    mg = []
    if c.get("part_pct"):
        mg.append(f"book {int(c['part_frac'] * 100)}% of the position at +{_pct(c['part_pct'])}"
                  + (", then stop to break-even" if c.get("be") else ""))
    if c.get("trail_pct"):
        mg.append(f"trailing stop {_pct(c['trail_pct'])} behind the best price, once +{_pct(c['trail_after_pct'])} in profit")
    if c.get("max_hold"):
        mg.append(f"exit after {int(c['max_hold'])} min")
    stop = f"{_pct(c['sl_pct'])} from entry{ex(c['sl_pct'])}"
    tgt = f"{_pct(c['tgt_pct'])} from entry{ex(c['tgt_pct'])}" if c.get("tgt_pct") else f"none (held to stop / trail / time / {sq})"
    rows = [["Opening range duration", f"{int(c['or_min'])} min ({t(ors)}-{t(ors + c['or_min'])})"],
            ["Breakout confirmation", trig + buf + (f", then {int(c['confirm'])} more close(s) beyond" if c.get("confirm") else "")],
            ["Volume filter", vol]]
    if setup == "breakout":
        entry = "immediately on the breakout" if c["entry"] == 0 else \
            (f"after a pullback to within {_pct(c['pb_tol_pct'])} of the level (max {int(c['pb_window'])} min), "
             f"on the close back beyond it; cancelled by a close {_pct(c['pb_inval_pct'])} back inside")
        if c.get("max_dist_pct"):
            entry += f"; skip if more than {_pct(c['max_dist_pct'])} beyond the level"
        dirn = {0: "long and short", 1: "long only", -1: "short only"}[int(c["direction"])]
        rows += [["Entry condition", entry], ["Direction", dirn],
                 ["Stop-loss", stop], ["Target", tgt], ["Trade management", "; ".join(mg) or "none"],
                 ["Retest condition", "pullback entry (see entry)" if c["entry"] == 1 else "not used"],
                 ["Reversal confirmation", "n/a (continuation setup)"]]
    else:
        rows += [["Retest condition",
                  f"run >= {_pct(c['min_move_pct'])} beyond the level, then {int(c['min_retests'])} retest(s) within "
                  f"{_pct(c['rt_tol_pct'])} of the level, all within {int(c['window'])} min of the breakout"],
                 ["Reversal confirmation",
                  {0: "close back inside the range", 1: "close back inside with a rejection candle",
                   2: "close back inside with a strong rejection candle (bottom/top third)"}[int(c["reject"])]
                  + (f" by {_pct(c['fail_buf_pct'])}" if c.get("fail_buf_pct") else "")
                  + (", then a follow-through close" if c.get("confirm") else "")],
                 ["Entry condition", "against the breakout at the close of the " + ("confirmation" if c.get("confirm") else "failure") + " bar"],
                 ["Stop-loss", stop], ["Target", tgt], ["Trade management", "; ".join(mg) or "none"]]
    rows += [["Entry window", f"until {t(c['last_entry'])}, max {int(c['max_trades'])} trade(s)/day; square-off {sq}"]]
    return rows


def _management_text(c: dict) -> str:
    mg = []
    if c.get("part_pct"):
        mg.append(f"book {int(c['part_frac'] * 100)}% of the position at +{_pct(c['part_pct'])}"
                  + (", then stop to break-even" if c.get("be") else ""))
    if c.get("trail_pct"):
        mg.append(f"trailing stop {_pct(c['trail_pct'])} behind the best price, once +{_pct(c['trail_after_pct'])} in profit")
    if c.get("max_hold"):
        mg.append(f"exit after {int(c['max_hold'])} min")
    return "; ".join(mg) or "none"


def _describe_orb(c: dict, session: Session, price: float | None) -> list[list[str]]:
    t = lambda i: session.time(int(i))  # noqa: E731
    sq = session.time(session.square_off)
    ors = int(c.get("or_start", 0))
    ex = (lambda v: f" (~{float(v) * price / 100:,.2f} pts at {price:,.0f})") if price else (lambda v: "")
    rows = [["Opening range duration", f"{int(c['or_min'])} min ({t(ors)}-{t(ors + c['or_min'])})"],
            ["Breakout trades", "the day's first 1-minute candle close above the range high (buy) or below the "
                                "range low (sell): enter at that close"],
            ["Reversal trades", f"the breakout fails: a candle closes back inside the range, the next "
                                f"{int(c.get('cons_bars', 5))} candles (that one included) form a consolidation box, "
                                "then a candle closes beyond the box on the side opposite the breakout: enter the "
                                "opposite trade at that close (an open breakout trade is closed there); a close back "
                                "beyond the range on the breakout side cancels the box; none if the breakout reached "
                                "its target"]]
    tg = lambda v: f"{_pct(v)} from entry{ex(v)}" if v else f"none (held to stop or {sq})"  # noqa: E731
    rows += [["Stop-loss", f"{_pct(c['sl_pct'])} from entry{ex(c['sl_pct'])}"],
             ["Target", tg(c.get("tgt_pct"))],
             ["Reversal stop-loss", f"{_pct(c.get('rev_sl_pct', c['sl_pct']))} from entry"
                                    f"{ex(c.get('rev_sl_pct', c['sl_pct']))}"],
             ["Reversal target", tg(c.get("rev_tgt_pct", c.get("tgt_pct")))],
             ["Exit", f"stop-loss, target or the {sq} square-off, whichever comes first"],
             ["Trades per day", "one breakout and at most one reversal, one at a time; "
              + (f"no new trades from {t(c['last_entry'])} (the first hour that lost money in the optimisation period)"
                 if c.get("last_entry") else f"new trades until the {sq} square-off")]]
    return rows


# ------------------------------------------------------------------ one stock

def optimise_stock(symbol: str, settings: dict | None = None, log=None) -> tuple[dict, dict]:
    """Full study for one stock. Returns (report, trades by name for storage)."""
    s = {**SETTINGS, **(settings or {})}
    log = log or (lambda msg: None)
    t_start = time.time()
    # sector studies fix a common window and verification start for every stock (ISO dates in the settings)
    win = s.get("window") or {}
    d = lambda k: date.fromisoformat(win[k]) if win.get(k) else None  # noqa: E731
    b = data.load(symbol, d("start"), d("end"))
    if len(b.days) < 60:
        return {"symbol": symbol, "status": "error", "error": f"only {len(b.days)} sessions of 1-minute data"}, {}
    f = features.compute(b)
    cost = s.get("cost_pct", 0.0)
    opt, ver, fold_masks, vstart = periods(b, s["verify_months"], s["wf_folds"], d("verify_start"))
    atr_med = float(np.nanmedian(f.atr[opt & f.valid_day]))
    rk = s["regime"]
    report = {
        "symbol": symbol, "status": "done",
        "data": {"first": str(data.ordinal_to_date(b.days[0])), "last": str(data.ordinal_to_date(b.days[-1])),
                 "sessions": int(len(b.days)), "verify_start": str(vstart),
                 "optimisation_sessions": int(opt.sum()), "verification_sessions": int(ver.sum()),
                 "folds": [{"train_end": str(data.ordinal_to_date(b.days[np.nonzero(tr)[0][-1]])),
                            "test": [str(data.ordinal_to_date(b.days[np.nonzero(te)[0][0]])),
                                     str(data.ordinal_to_date(b.days[np.nonzero(te)[0][-1]]))]}
                           for tr, te in fold_masks if te.any()],
                 "median_atr_pts": round(atr_med, 2), "avg_price": round(b.avg_price, 2),
                 "median_atr_pct": round(atr_med / b.avg_price * 100, 2) if b.avg_price else None,
                 "session": b.session.public(), "point_value": _point_value(symbol),
                 "cost_pct": cost},
        "settings": {k: v for k, v in s.items() if k != "batch"},
        "setups": {},
    }
    store: dict[str, dict] = {"_records": {}}
    for setup in STRATEGIES:
        res = optimise_setup(setup, b, f, opt, fold_masks, s, log)
        store["_records"][setup] = {"walk_forward_picks": {k: (_public(v) if v else None) for k, v in res["final"].items()},
                                    "stages": res["records"]}
        cfg, cutoff, uncut = auto_cutoff(setup, b, f, res["final"]["final"], opt, rk, cost)
        entry = {"tested_combinations": res["tested"], "stages": res["stages"], "config": _public(cfg) if cfg else None,
                 "parameters": describe(setup, cfg, b.session, b.avg_price)}
        if not cfg:
            entry["status"] = "no configuration met the minimum trade count"
            report["setups"][setup] = entry
            continue
        tr = run_trades(setup, b, f, cfg, rk, cost)
        store[setup] = tr
        entry.update(_period_block(tr, opt, ver, s))
        # walk-forward: each fold's own pick measured on its test window
        wf_parts, wf_folds = [], []
        for i, (trn, te) in enumerate(fold_masks):
            fc, _, _ = auto_cutoff(setup, b, f, res["final"].get(f"fold{i + 1}"), trn, rk, cost)
            if not fc or not te.any():
                wf_folds.append({"fold": i + 1, "trades": 0})
                continue
            ft = run_trades(setup, b, f, fc, rk, cost)
            m = te[ft["day"]] if ft else None
            if ft and m.any():
                wf_parts.append({k: v[m] for k, v in ft.items()})
            wf_folds.append({"fold": i + 1, "same_as_final": fc == cfg, **mt.summary(ft, m)})
        wf_all = {k: np.concatenate([p[k] for p in wf_parts]) for k in wf_parts[0]} if wf_parts else {}
        entry["walk_forward"] = {"combined_test_windows": mt.summary(wf_all), "folds": wf_folds}
        entry["regime_filter"] = _regime_filter(tr, opt, ver, s) if tr else {}
        if tr and "setup" in tr and len(un.LEGS) > 1:   # breakout vs reversal trades inside the one strategy
            mo, mv = opt[tr["day"]], ver[tr["day"]]
            entry["by_setup"] = {name: {"optimisation": mt.summary(tr, mo & (tr["setup"] == name)),
                                        "verification": mt.summary(tr, mv & (tr["setup"] == name))}
                                 for name in un.LEGS}
        if setup == "orb":                               # extra checks on the frozen configuration
            first = int(cfg.get("or_start", 0) + cfg["or_min"])
            entry["cutoff"] = cutoff                     # None = no hour lost money: trades until the square-off
            # by entry time WITHOUT the cut-off, so the hours it removed are visible
            entry["by_entry_time"] = {p: checks.by_entry_time(uncut, b.session, first, mk[uncut["day"]] if uncut else None)
                                      for p, mk in (("optimisation", opt), ("verification", ver))}
            entry["trigger_test"] = checks.trigger_test(b, f, cfg, {"optimisation": opt, "verification": ver}, rk, cost)
        entry["status"] = "ok"
        report["setups"][setup] = entry

    report["baseline"] = _baseline(b, opt, ver, s)
    report["robustness"] = _robustness(report)
    report["recommendation"] = _recommend(report)
    report["runtime_sec"] = round(time.time() - t_start, 1)
    return report, store


def _period_block(t: dict, opt, ver, s) -> dict:
    if not t:
        return {"optimisation": {"trades": 0}, "verification": {"trades": 0}}
    mo, mv = opt[t["day"]], ver[t["day"]]
    ra = s["risk_amount"]
    return {"optimisation": mt.summary(t, mo, ra), "verification": mt.summary(t, mv, ra),
            "regimes": {"optimisation": mt.by_regime(t, mo), "verification": mt.by_regime(t, mv)}}


def _regime_filter(t: dict, opt, ver, s) -> dict:
    mo, mv = opt[t["day"]], ver[t["day"]]
    allowed = []
    for code, name in enumerate(rg.REGIMES):
        m = mo & (t["regime"] == code)
        if m.sum() >= s["regime_filter_min_trades"] and t["r"][m].mean() > 0:
            allowed.append(code)
    keep = np.isin(t["regime"], allowed)
    return {"allowed": [rg.REGIMES[c] for c in allowed],
            "rule": f"trade only in regimes with positive expectancy and >= {s['regime_filter_min_trades']} "
                    "trades in the optimisation period",
            "optimisation": mt.summary(t, mo & keep, s["risk_amount"]),
            "verification": mt.summary(t, mv & keep, s["risk_amount"])}


# ------------------------------------------------------------------ baseline (ORB v1, unchanged)

def _point_value(symbol: str) -> float | None:
    """Rs per 1-point move for 1 lot (commodities), for showing results per lot."""
    from ...commodities import point_value, root_of
    return point_value(root_of(symbol))


def _baseline(b, opt, ver, s) -> dict:
    if b.session.name != "NSE":
        return {"note": "ORB v1 only trades the NSE session, so there is no v1 baseline for this symbol."}
    from .. import orb as v1
    out = {}
    variants = {"v1_defaults": {}, "v1_nifty50_best": dict(
        or_minutes=60, breakout_on="wick", entry_mode="breakout", gap_filter="against", min_gap_pct=0.5,
        min_rel_volume=2.5, sl_type="range", target_type="rr", target_value=2.0, reversal=True)}
    for name, p in variants.items():
        tr = v1.simulate(b, v1.ORBParams.from_dict(p))
        if not len(tr["day"]):
            out[name] = {"params": p, "optimisation": {"trades": 0}, "verification": {"trades": 0}}
            continue
        di = np.searchsorted(b.days, tr["day"])
        risk = np.abs(tr["entry"] - tr["stop"])
        pts = (tr["exit"] - tr["entry"]) * tr["side"]
        # v1 reasons: target, stop, reversal, eod  ->  v2: stop, target, time, eod (a reversal exit is a stop-type loss exit)
        reason = np.select([tr["reason"] == 0, tr["reason"] == 3], [1, 3], 0)
        t = {"pts": pts, "r": np.where(risk > 0, pts / np.where(risk > 0, risk, 1), 0.0), "reason": reason,
             "mfe": np.full(len(pts), np.nan), "mae": np.full(len(pts), np.nan), "risk": risk, "day": di}
        out[name] = {"params": p, "optimisation": mt.summary(t, opt[di]), "verification": mt.summary(t, ver[di])}
    out["note"] = ("ORB v1 exactly as before (marketdata/backtest/orb.py), measured in points with no costs. "
                   "Its exits are reported as stop (stop or stop-and-reverse), target and EOD.")
    return out


# ------------------------------------------------------------------ assessment

def _ok(m: dict, min_n: int) -> bool:
    return m.get("trades", 0) >= min_n and m.get("expectancy_r", 0) > 0 and m.get("profit_factor", 0) > 1


def _robustness(rep: dict) -> dict:
    out = {}
    for name in rep["setups"]:
        e = rep["setups"].get(name)
        if not e or e.get("status") != "ok":
            out[name] = {"verdict": "not available"}
            continue
        o, v = e["optimisation"], e["verification"]
        wf = e.get("walk_forward", {}).get("combined_test_windows", {"trades": 0})
        r = {
            "profitable_in_verification": _ok(v, 5),
            "walk_forward_positive": _ok(wf, 5) if name != "combined" else None,
            "expectancy_r": [o.get("expectancy_r"), v.get("expectancy_r")],
            "win_rate": [o.get("win_rate"), v.get("win_rate")],
            "profit_factor": [o.get("profit_factor"), v.get("profit_factor")],
            "dd_r_per_trade": [_per(o, "max_dd_r"), _per(v, "max_dd_r")],
            "verification_trades": v.get("trades", 0),
        }
        ve, oe = v.get("expectancy_r") or 0, o.get("expectancy_r") or 0
        r["expectancy_retained"] = round(ve / oe, 2) if oe > 0 else None
        lo = (v.get("expectancy_r_90") or [None])[0]
        r["verification_range_above_zero"] = bool(lo is not None and lo == lo and lo > 0)
        regs = e.get("regimes", {}).get("optimisation", {})
        tot = sum(max(0.0, x.get("net_r", 0) or 0) for x in regs.values()) or 0
        if tot > 0:
            best = max(regs, key=lambda k: regs[k].get("net_r", 0) or 0)
            r["regime_dependence"] = {"best_regime": best,
                                      "share_of_profit": round((regs[best].get("net_r", 0) or 0) / tot, 2)}
        if name != "combined":
            rf = e.get("regime_filter", {})
            r["regime_filter_helps"] = (rf.get("verification", {}).get("expectancy_r", -9) or -9) > ve \
                if rf.get("allowed") else None
        ver_ok, wf_ok = r["profitable_in_verification"], r["walk_forward_positive"]
        if not _ok(o, 10):
            verdict = "no edge"
        elif v.get("trades", 0) < 10:
            verdict = "inconclusive (too few verification trades)"
        elif ver_ok and wf_ok in (True, None):
            verdict = "robust" if r["verification_range_above_zero"] else "promising (positive, wide uncertainty)"
        elif ver_ok or wf_ok:
            verdict = "mixed (" + ("verification positive, walk-forward not" if ver_ok
                                   else "walk-forward positive, verification not") + ")"
        else:
            verdict = "deteriorated (worked in optimisation only)"
        r["verdict"] = verdict
        out[name] = r
    return out


def _per(m: dict, k: str):
    n = m.get("trades", 0)
    return round(m.get(k, 0) / n, 3) if n else None


def _recommend(rep: dict) -> dict:
    rb = rep["robustness"]
    names = list(rep["setups"])
    good = [k for k in names if rb.get(k, {}).get("verdict", "").startswith(("robust", "promising"))]
    trades = []
    for k in good:
        cfg = rep["setups"][k].get("config") or {}
        trades += [x for x in un.LEGS if cfg.get({"breakout": "brk", "reversal": "rev"}[x], 1)]
    suit = (f"ORB trading ({' + '.join(dict.fromkeys(trades))})" if good
            else "not suitable for ORB trading on current evidence")
    best_overall = None
    cands = [k for k in names if rep["setups"].get(k, {}).get("status") == "ok"]
    if cands:
        best_overall = max(cands, key=lambda k: (rep["setups"][k]["verification"].get("expectancy_r") or -9)
                           if rb[k]["verdict"] not in ("no edge", "not available") else -99)
    rec = {"suitability": suit, "robust_setups": good, "best_overall": best_overall}
    for k in names:
        e = rep["setups"].get(k, {})
        if e.get("status") == "ok":
            regs = e["regimes"]["optimisation"]
            rec[f"best_regime_{k}"] = max(regs, key=lambda r: regs[r].get("expectancy_r", -9)
                                          if regs[r].get("trades", 0) >= 8 else -9)
            rec[f"stop_{k}"] = next((v for p, v in e["parameters"] if p == "Stop-loss"), None)
            rec[f"target_{k}"] = next((v for p, v in e["parameters"] if p == "Target"), None)
            rec[f"management_{k}"] = next((v for p, v in e["parameters"] if p in ("Exit", "Trade management")), None)
    return rec
