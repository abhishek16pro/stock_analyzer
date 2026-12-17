"""Options Lab research loop (Strategy.md sections 11-14): experiments, controlled search, diagnosis, validation.

Periods (by signal day; option prices start 2020-01-01):
  train       2020-01-01 .. 2023-12-31   every choice is scored here first
  validation  2024-01-01 .. 2024-12-31   a change is kept only if it does not make validation worse
  test        2025-01-01 .. 2025-12-31   out-of-sample: scored ONCE per experiment, on request (finalists)
  holdout     2026-01-01 .. latest       final unseen period: scored ONCE, only after the test, on request

Loop (`search`), for one strategy, starting from its current best (the baseline at first):
  for each component in a fixed order (setup parameters, then contract, exits, filters), try every alternative value
  of that ONE component, all else equal; each try is an experiment, stored with its parent and the change. The best
  try by the train objective is ACCEPTED only if it beats the parent's train objective by MIN_GAIN, does not lower
  the validation objective, and keeps at least MIN_TRADES trades in both periods. Everything else is REJECTED with
  the reason. Repeat passes until a full pass accepts nothing or the experiment budget is spent.
Objective (metrics.score): clustered t-statistic of the mean net return per trade, after all costs. A strategy is a
CANDIDATE when, at its best, train and validation both show a positive mean with t >= T_MIN; with many tries some
pass by luck, so `trials` (experiments run for the strategy) is reported next to the t-statistic needed for that
many tries (Bonferroni-style, two-sided 5%).
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import math
import time
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

import numpy as np

from ..config import IST
from ..db import postgres as pg
from . import chain, metrics, optdata, signals
from .costs import OptionCosts, schedule
from .simulate import SimSpec, run as simulate

log = logging.getLogger(__name__)

PERIODS = {"train": ("2020-01-01", "2023-12-31"), "validation": ("2024-01-01", "2024-12-31"),
           "test": ("2025-01-01", "2025-12-31"), "holdout": ("2026-01-01", None)}
MIN_GAIN = 0.15
MIN_TRADES = 30
T_MIN = 2.0
WF_TRAIN_MONTHS, WF_TEST_MONTHS = 24, 3

SEARCH = {
    "breakout": {"params.lookback": [5, 10, 20, 55], "params.min_clv": [0.5, 0.6, 0.7],
                 "params.min_rel_vol": [1.0, 1.5, 2.0], "params.trend_ema": [0, 20, 50], "params.max_ext": [0, 2.0, 3.0]},
    "retest": {"params.lookback": [10, 20, 55], "params.window": [4, 6, 8], "params.tol_atr": [0.25, 0.5, 1.0],
               "params.trend_ema": [0, 50]},
    "ema_pullback": {"params.emas": [[10, 20, 50], [10, 30, 100], [20, 50, 200]], "params.touch": ["ema10", "ema20"],
                     "params.tol_pct": [0.5, 1.0, 2.0], "params.weekly": [True, False]},
    "rel_strength": {"params.rs_window": [5, 10, 20], "params.min_rs_rank": [0.7, 0.8, 0.9],
                     "params.min_sector_rank": [0.0, 0.5, 0.7], "params.min_rel_vol": [1.0, 1.2, 1.5],
                     "params.breakout_days": [5, 10]},
    "squeeze": {"params.max_bbw_pct": [0.1, 0.2, 0.3], "params.squeeze_days": [3, 5, 10],
                "params.breakout_days": [10, 20], "params.min_tr_atr": [1.2, 1.5, 2.0], "params.trend_ema": [0, 50]},
}
COMMON_SEARCH = {
    "sim.contract": ["atm", "itm1", "otm1"],
    "sim.max_hold": [1, 2, 3, 5, 7],
    "sim.prem_stop_pct": [None, 30.0, 50.0],
    "sim.prem_target_pct": [None, 50.0, 100.0],
    "common.stop_atr": [1.0, 1.5, 2.0],
    "sim.und_stop": [True, False],
    "sim.und_target_r": [None, 1.5, 2.0, 3.0],
    "sim.ema_exit": [None, "ema10", "ema20"],
    "sim.min_sessions": [3, 5, 8],
    "common.market": ["none", "nifty_ema50", "not_bear"],
    "sim.min_contracts": [50, 200],
}


# ------------------------------------------------------------------ specs

def baseline_spec(strategy: str) -> dict:
    if strategy not in signals.STRATEGIES:
        raise ValueError(f"strategy must be one of {signals.STRATEGIES}")
    return {"strategy": strategy, "params": copy.deepcopy(signals.DEFAULT_PARAMS[strategy]),
            "common": copy.deepcopy(signals.DEFAULT_PARAMS["common"]), "sim": SimSpec().as_dict(),
            "costs": OptionCosts().as_dict(), "periods": PERIODS, "universe": "pit (F&O members per expiry cycle)"}


def spec_hash(spec: dict) -> str:
    return hashlib.sha1(json.dumps(spec, sort_keys=True, default=str).encode()).hexdigest()[:12]


def code_version() -> str:
    h = hashlib.sha1()
    for f in sorted(Path(__file__).parent.glob("*.py")):
        h.update(f.read_bytes())
    return h.hexdigest()[:10]


def _get(spec: dict, path: str):
    a, b = path.split(".")
    return spec[a].get(b)


def _set(spec: dict, path: str, value) -> dict:
    s = copy.deepcopy(spec)
    a, b = path.split(".")
    s[a][b] = value
    return s


def _fmt(v) -> str:
    return "off" if v is None or v is False or v == 0 and not isinstance(v, bool) else str(v)


# ------------------------------------------------------------------ evaluation

class Context:
    """Data shared by every experiment of a job (loaded once)."""

    def __init__(self):
        with pg.connect() as conn:
            secs = chain.sectors(conn)
        self.data = signals.load(secs)
        self.book = optdata.book("CE")
        self.und = optdata.underlying(self.data.panel.days)
        self._masks: dict = {}

    def signals(self, spec: dict):
        key = json.dumps([spec["strategy"], spec["params"], spec["common"]], sort_keys=True)
        if key not in self._masks:
            if len(self._masks) > 24:
                self._masks.clear()
            self._masks[key] = signals.signals(self.data, spec["strategy"], spec["params"], spec["common"])
        return self._masks[key]

    def run(self, spec: dict, start: str, end: str | None, slippage_mult: float | None = None):
        mask, score, stop = self.signals(spec)
        costs = OptionCosts.from_dict(spec["costs"])
        if slippage_mult is not None:
            costs = OptionCosts.from_dict({**costs.as_dict(), "slippage_mult": slippage_mult})
        sim = SimSpec.from_dict(spec["sim"])
        days = self.data.panel.days
        e = date.fromisoformat(end) if end else days[-1]
        return simulate(self.data, self.book, self.und, mask, score, stop, sim, costs, date.fromisoformat(start), e)

    def report(self, spec: dict, period: str, slippage_mult: float | None = None):
        a, b = spec["periods"][period]
        res = self.run(spec, a, b, slippage_mult)
        rep = metrics.report(res.trades, res.daily, self.data.panel.days, res.start, res.end,
                             spec["sim"]["capital"], res.funnel)
        rep["period"] = {"name": period, "start": a, "end": b or str(self.data.panel.days[-1])}
        return rep, res.trades


def _sensitivity(ctx: Context, spec: dict) -> dict:
    out = {}
    for m in (0.5, 2.0):
        r, _ = ctx.report(spec, "train", m)
        v, _ = ctx.report(spec, "validation", m)
        out[f"{m}x"] = {"train_avg_ret_pct": r["trades"].get("avg_ret_pct"), "train_net_rs": r["trades"].get("net_rs"),
                        "validation_avg_ret_pct": v["trades"].get("avg_ret_pct"),
                        "validation_net_rs": v["trades"].get("net_rs")}
    return out


# ------------------------------------------------------------------ registry

def _next_id(conn) -> str:
    r = conn.execute("SELECT max(substring(id from 5)::int) FROM opt_experiments").fetchone()[0]
    return f"OPT-{(r or 0) + 1:04d}"


TRADE_COLS = ("symbol", "signal_day", "entry_day", "exit_day", "expiry", "strike", "opt_type", "lots", "lot_size",
              "entry_px", "exit_px", "gross_rs", "cost_rs", "net_rs", "ret_pct", "und_ret_pct", "sessions", "reason",
              "regime", "sector")


def _store_trades(conn, exp_id: str, period: str, trades: list[dict]) -> None:
    conn.execute("DELETE FROM opt_trades WHERE exp_id = %s AND period = %s", (exp_id, period))
    with conn.cursor().copy("COPY opt_trades (exp_id, period, seq, " + ", ".join(TRADE_COLS) + ") FROM STDIN") as cp:
        for i, t in enumerate(trades):
            cp.write_row((exp_id, period, i) + tuple(t[k] for k in TRADE_COLS))


def run_experiment(ctx: Context, spec: dict, kind: str, parent_id: str | None = None, change: str | None = None,
                   sensitivity: bool = False) -> dict:
    """Run train + validation, store everything, return {id, train, validation}."""
    with pg.connect() as conn:
        exp_id = _next_id(conn)
        conn.execute("INSERT INTO opt_experiments (id, strategy, kind, parent_id, change, spec, spec_hash, code_version)"
                     " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                     (exp_id, spec["strategy"], kind, parent_id, change, json.dumps(spec, default=str), spec_hash(spec),
                      code_version()))
        conn.commit()
    try:
        tr, tr_trades = ctx.report(spec, "train")
        va, va_trades = ctx.report(spec, "validation")
        results = {"train": tr, "validation": va, "score": {"train": metrics.score(tr), "validation": metrics.score(va)}}
        if sensitivity:
            results["slippage_sensitivity"] = _sensitivity(ctx, spec)
        with pg.connect() as conn:
            _store_trades(conn, exp_id, "train", tr_trades)
            _store_trades(conn, exp_id, "validation", va_trades)
            conn.execute("UPDATE opt_experiments SET status = 'done', results = %s WHERE id = %s",
                         (json.dumps(results, default=str), exp_id))
            conn.commit()
        return {"id": exp_id, **results}
    except Exception as exc:
        with pg.connect() as conn:
            conn.execute("UPDATE opt_experiments SET status = 'error', error = %s WHERE id = %s", (str(exc)[:2000], exp_id))
            conn.commit()
        raise


def _decide(conn, exp_id: str, decision: str, reason: str) -> None:
    conn.execute("UPDATE opt_experiments SET decision = %s, reason = %s WHERE id = %s", (decision, reason, exp_id))


def current_best(conn, strategy: str) -> dict | None:
    r = conn.execute("SELECT id, spec, results FROM opt_experiments WHERE strategy = %s AND status = 'done'"
                     " AND decision IN ('baseline', 'accepted', 'final') ORDER BY created_at DESC, id DESC LIMIT 1",
                     (strategy,)).fetchone()
    return {"id": r[0], "spec": r[1], "results": r[2]} if r else None


# ------------------------------------------------------------------ diagnosis (phase 3)

def diagnose(res: dict, parent: dict | None = None) -> list[str]:
    out = []
    tr, va = res.get("train") or {}, res.get("validation") or {}
    tt, vt = tr.get("trades") or {}, va.get("trades") or {}
    if not tt.get("trades"):
        return ["No trades in the train period: the setup never fired with tradable options."]
    yrs = tr.get("portfolio", {}).get("years") or 1
    out.append(f"Frequency: {tt['trades']} train trades ({tt['trades'] / yrs:.0f}/year), {vt.get('trades', 0)} validation.")
    out.append(f"Train: mean {tt['avg_ret_pct']:+.2f}% net per trade (90% CI {tt.get('ci90_ret_pct')}), t {tt.get('t_clustered')}, "
               f"win rate {tt['win_rate']}%, payoff {tt.get('payoff')}, PF {tt.get('profit_factor')}.")
    if vt.get("trades"):
        out.append(f"Validation: mean {vt['avg_ret_pct']:+.2f}% (CI {vt.get('ci90_ret_pct')}), t {vt.get('t_clustered')}, "
                   f"win rate {vt['win_rate']}%.")
        if tt["avg_ret_pct"] > 0 and vt["avg_ret_pct"] < tt["avg_ret_pct"] / 2:
            out.append("Degradation: validation keeps less than half the train edge per trade (possible overfit or regime change).")
    ex = sorted(tr.get("by_exit") or [], key=lambda r: r["net_rs"])
    if ex:
        out.append("Exits: " + "; ".join(f"{r['key']} {r['trades']} trades, ₹{r['net_rs']:,.0f}" for r in ex) + ".")
    if tt.get("und_up_option_lost_pct") is not None:
        out.append(f"Option vs stock: the stock moved {tt.get('avg_und_ret_pct'):+.2f}% on average; in "
                   f"{tt['und_up_option_lost_pct']}% of trades where the stock rose, the option still lost (spread, theta, IV).")
    if tt.get("gross_rs") is not None:
        out.append(f"Costs: ₹{tt['costs_rs']:,.0f} of costs on ₹{tt['gross_rs']:,.0f} gross (spread + charges).")
    reg = sorted(tr.get("by_regime") or [], key=lambda r: r["avg_ret_pct"])
    if len(reg) > 1:
        out.append(f"Regimes: worst {reg[0]['key']} ({reg[0]['avg_ret_pct']:+.2f}%/trade, {reg[0]['trades']} trades), "
                   f"best {reg[-1]['key']} ({reg[-1]['avg_ret_pct']:+.2f}%, {reg[-1]['trades']}).")
    yr = tr.get("yearly") or []
    if yr:
        out.append("Years: " + ", ".join(f"{r['key']} {r['avg_ret_pct']:+.2f}%" for r in yr) + ".")
    st = tr.get("stocks") or {}
    if st.get("count"):
        out.append(f"Stocks: {st['profitable']}/{st['count']} profitable; top 5 = {st.get('top5_share_of_profit_pct')}% of "
                   f"winning stocks' profit; without them net ₹{st.get('net_without_top5_rs'):,.0f}.")
    halves = tr.get("stock_halves") or []
    if len(halves) == 2:
        signs = {h["key"]: h["avg_ret_pct"] for h in halves}
        same = (signs["A"] > 0) == (signs["B"] > 0)
        out.append(f"Generalisation across stocks: half A {signs['A']:+.2f}%, half B {signs['B']:+.2f}% per trade "
                   f"({'same sign' if same else 'DIFFERENT signs: not general'}).")
    sec = tr.get("by_sector") or []
    if sec:
        pos = sum(1 for s in sec if s["net_rs"] > 0)
        out.append(f"Sectors: {pos}/{len(sec)} positive.")
    sens = res.get("slippage_sensitivity")
    if sens:
        out.append(f"Slippage 2x: train {sens['2.0x']['train_avg_ret_pct']}%, validation {sens['2.0x']['validation_avg_ret_pct']}% "
                   f"per trade; 0.5x: {sens['0.5x']['train_avg_ret_pct']}% / {sens['0.5x']['validation_avg_ret_pct']}%.")
    if parent:
        pt, pv = parent.get("score", {}), res.get("score", {})
        out.append(f"vs parent: train t {pt.get('train')} → {pv.get('train')}, validation t {pt.get('validation')} → "
                   f"{pv.get('validation')}; max DD {parent['train']['portfolio'].get('max_dd_pct')}% → "
                   f"{tr['portfolio'].get('max_dd_pct')}%; trades {parent['train']['trades'].get('trades')} → {tt['trades']}.")
    return out


# ------------------------------------------------------------------ phases

def baseline(ctx: Context, strategy: str) -> dict:
    res = run_experiment(ctx, baseline_spec(strategy), "baseline", sensitivity=True)
    with pg.connect() as conn:
        _decide(conn, res["id"], "baseline", "Phase 1 baseline: default rules, ATM call. " + " ".join(diagnose(res)))
        conn.commit()
    return res


def search(ctx: Context, strategy: str, budget: int = 60, progress=None) -> dict:
    """Phase 2-5 loop for one strategy (see module doc). Returns a summary."""
    with pg.connect() as conn:
        best = current_best(conn, strategy)
    if best is None:
        res = baseline(ctx, strategy)
        best = {"id": res["id"], "spec": baseline_spec(strategy), "results": res}
    components = list(SEARCH[strategy].items()) + list(COMMON_SEARCH.items())
    used, accepted, passes = 0, [], 0
    tried: set[str] = set()
    while used < budget:
        passes += 1
        changed = False
        for path, values in components:
            if used >= budget:
                break
            cur_val = _get(best["spec"], path)
            tries = []
            for v in values:
                if v == cur_val or used >= budget:
                    continue
                spec = _set(best["spec"], path, v)
                h = spec_hash(spec)
                if h in tried:
                    continue
                tried.add(h)
                change = f"{path} {_fmt(cur_val)} → {_fmt(v)}"
                try:
                    res = run_experiment(ctx, spec, "search", best["id"], change)
                except Exception as exc:
                    log.error("experiment failed (%s): %s", change, exc)
                    used += 1
                    continue
                used += 1
                tries.append((res, spec, change))
                if progress:
                    progress(used, budget, f"{strategy}: {change}")
            if not tries:
                continue
            bs = best["results"]["score"]
            ranked = sorted(tries, key=lambda x: -x[0]["score"]["train"])
            winner = None
            for res, spec, change in ranked:
                s = res["score"]
                if s["train"] < bs["train"] + MIN_GAIN:
                    break
                if s["validation"] >= bs["validation"] and s["validation"] > -99:
                    winner = (res, spec, change)
                    break
            with pg.connect() as conn:
                for res, spec, change in tries:
                    s = res["score"]
                    if winner and res["id"] == winner[0]["id"]:
                        continue
                    if s["train"] < bs["train"] + MIN_GAIN:
                        why = f"train t {s['train']} does not beat {bs['train']} + {MIN_GAIN}"
                    elif s["validation"] < bs["validation"] or s["validation"] <= -99:
                        why = f"train improved ({s['train']}) but validation got worse ({s['validation']} < {bs['validation']})"
                    else:
                        why = "another value of this component scored higher on train"
                    _decide(conn, res["id"], "rejected", why)
                if winner:
                    res, spec, change = winner
                    _decide(conn, res["id"], "accepted",
                            f"{change}: train t {bs['train']} → {res['score']['train']}, validation t {bs['validation']} → "
                            f"{res['score']['validation']}. " + " ".join(diagnose(res, best["results"])))
                conn.commit()
            if winner:
                res, spec, change = winner
                best = {"id": res["id"], "spec": spec, "results": res}
                accepted.append(change)
                changed = True
        if not changed:
            break
    # cost sensitivity and diagnosis for the final candidate
    final = run_experiment(ctx, best["spec"], "manual", best["id"], "final check (same spec, with slippage sensitivity)",
                           sensitivity=True) if accepted else None
    if final:
        with pg.connect() as conn:
            _decide(conn, final["id"], "final", " ".join(diagnose(final)))
            conn.commit()
    return {"strategy": strategy, "experiments": used, "passes": passes, "accepted": accepted,
            "best": best["id"], "final_check": final["id"] if final else None}


def _assert_not_scored(conn, exp_id: str, col: str):
    r = conn.execute(f"SELECT spec, {col} FROM opt_experiments WHERE id = %s AND status = 'done'", (exp_id,)).fetchone()
    if not r:
        raise KeyError(exp_id)
    if r[1] is not None:
        raise RuntimeError(f"{exp_id}: the {col.split('_')[0]} period was already scored (once only)")
    return r[0]


def score_period(ctx: Context, exp_id: str, period: str) -> dict:
    """Score the test (2025) or holdout (2026) period of one experiment, once."""
    col = {"test": "test_report", "holdout": "holdout_report"}[period]
    with pg.connect() as conn:
        spec = _assert_not_scored(conn, exp_id, col)
        if period == "holdout":
            t = conn.execute("SELECT test_report FROM opt_experiments WHERE id = %s", (exp_id,)).fetchone()[0]
            if t is None:
                raise RuntimeError("score the test period first; the holdout is the last step")
    rep, trades = ctx.report(spec, period)
    with pg.connect() as conn:
        _store_trades(conn, exp_id, period, trades)
        conn.execute(f"UPDATE opt_experiments SET {col} = %s, {period}_at = now() WHERE id = %s",
                     (json.dumps(rep, default=str), exp_id))
        conn.commit()
    return {"id": exp_id, "period": period, "trades": rep["trades"]}


def _months_add(d: date, m: int) -> date:
    y, mm = divmod(d.month - 1 + m, 12)
    return date(d.year + y, mm + 1, 1)


def walk_forward(strategy: str, k: int = 8) -> dict:
    """Rolling walk-forward over train + validation (2020-2024): in each window the candidate with the best clustered
    t on the previous 24 months is traded blind for the next 3 months. Candidates: the strategy's top-k experiments by
    train score (their trades are re-used, nothing is re-simulated). The pool itself was chosen with the validation
    year, so windows inside 2024 are not fully clean: the test period (2025) is the clean check."""
    with pg.connect() as conn:
        rows = conn.execute("SELECT id, results->'score'->>'train' FROM opt_experiments WHERE strategy = %s"
                            " AND status = 'done' AND results IS NOT NULL", (strategy,)).fetchall()
        cands = [r[0] for r in sorted(rows, key=lambda r: -float(r[1] or -99))[:k]]
        if not cands:
            raise RuntimeError(f"no experiments for {strategy}")
        trades = defaultdict(list)
        for eid, sd, ret, net in conn.execute(
                "SELECT exp_id, signal_day, ret_pct, net_rs FROM opt_trades WHERE exp_id = ANY(%s)"
                " AND period IN ('train', 'validation')", (cands,)).fetchall():
            trades[eid].append({"entry_day": sd, "signal_day": sd, "ret_pct": ret, "net_rs": net})
        best = current_best(conn, strategy)
    start, end = date(2020, 1, 1), date(2025, 1, 1)
    windows, oos = [], []
    w = start
    while _months_add(w, WF_TRAIN_MONTHS + WF_TEST_MONTHS) <= end:
        ts, te = _months_add(w, WF_TRAIN_MONTHS), _months_add(w, WF_TRAIN_MONTHS + WF_TEST_MONTHS)
        scored = []
        for eid in cands:
            ins = [t for t in trades[eid] if w <= t["signal_day"] < ts]
            tstat, _ = metrics._clustered(ins) if len(ins) >= MIN_TRADES else (None, None)
            scored.append((tstat if tstat is not None else -99, eid))
        scored.sort(reverse=True)
        pick = scored[0][1]
        out = [t for t in trades[pick] if ts <= t["signal_day"] < te]
        oos += out
        windows.append({"train": f"{w} .. {ts}", "test": f"{ts} .. {te}", "chosen": pick, "train_t": scored[0][0],
                        "oos_trades": len(out), "oos_net_rs": round(sum(t["net_rs"] for t in out), 0),
                        "oos_avg_ret_pct": round(float(np.mean([t["ret_pct"] for t in out])), 2) if out else None})
        w = _months_add(w, WF_TEST_MONTHS)
    t_oos, ci = metrics._clustered(oos) if oos else (None, None)
    res = {"strategy": strategy, "candidates": cands, "windows": windows, "oos_trades": len(oos),
           "oos_net_rs": round(sum(t["net_rs"] for t in oos), 0),
           "oos_avg_ret_pct": round(float(np.mean([t["ret_pct"] for t in oos])), 2) if oos else None,
           "oos_t": t_oos, "oos_ci90": ci,
           "positive_windows": sum(1 for x in windows if (x["oos_net_rs"] or 0) > 0), "n_windows": len(windows),
           "distinct_choices": len({x["chosen"] for x in windows}),
           "computed_at": datetime.now(IST).isoformat(timespec="seconds")}
    if best:
        with pg.connect() as conn:
            conn.execute("UPDATE opt_experiments SET walkforward = %s WHERE id = %s", (json.dumps(res, default=str), best["id"]))
            conn.commit()
    return res


# ------------------------------------------------------------------ views

def t_needed(trials: int) -> float:
    """Two-sided 5% critical value after a Bonferroni correction for `trials` tries (normal approximation)."""
    from statistics import NormalDist
    return round(NormalDist().inv_cdf(1 - 0.025 / max(trials, 1)), 2)


def verdict(res: dict | None, trials: int) -> str:
    if not res:
        return "—"
    tr, va = res.get("train", {}).get("trades", {}), res.get("validation", {}).get("trades", {})
    if tr.get("trades", 0) < MIN_TRADES or va.get("trades", 0) < MIN_TRADES // 2:
        return "INSUFFICIENT EVIDENCE"
    if tr.get("avg_ret_pct", 0) <= 0 or va.get("avg_ret_pct", 0) <= 0:
        return "NO EDGE"
    tt, vt = tr.get("t_clustered") or 0, va.get("t_clustered") or 0
    if tt >= t_needed(trials) and vt >= T_MIN:
        return "CANDIDATE"
    if tt >= T_MIN and vt > 0:
        return "WEAK (not significant after trials)"
    return "NO EDGE"


def _summary(r: dict | None) -> dict | None:
    if not r:
        return None
    t, p = r.get("trades") or {}, r.get("portfolio") or {}
    return {k: t.get(k) for k in ("trades", "win_rate", "avg_ret_pct", "t_clustered", "profit_factor", "net_rs",
                                  "expectancy_rs", "avg_sessions")} | {k: p.get(k) for k in ("max_dd_pct", "sharpe",
                                                                                              "return_pct_per_year")}


def leaderboard(conn) -> list[dict]:
    out = []
    trials = dict(conn.execute("SELECT strategy, count(*) FROM opt_experiments GROUP BY 1").fetchall())
    for s in signals.STRATEGIES:
        best = current_best(conn, s)
        if not best:
            out.append({"strategy": s, "name": signals.STRATEGY_NAMES[s], "best": None, "trials": trials.get(s, 0)})
            continue
        r = conn.execute("SELECT test_report, holdout_report, walkforward, spec FROM opt_experiments WHERE id = %s",
                         (best["id"],)).fetchone()
        res = best["results"]
        out.append({"strategy": s, "name": signals.STRATEGY_NAMES[s], "best": best["id"], "trials": trials.get(s, 0),
                    "t_needed": t_needed(trials.get(s, 1)), "verdict": verdict(res, trials.get(s, 1)),
                    "train": _summary(res.get("train")), "validation": _summary(res.get("validation")),
                    "test": _summary(r[0]), "holdout": _summary(r[1]),
                    "walkforward": {k: (r[2] or {}).get(k) for k in ("oos_trades", "oos_avg_ret_pct", "oos_t",
                                                                      "positive_windows", "n_windows")} if r[2] else None,
                    "entry": {k: v for k, v in r[3]["params"].items()},
                    "exit": {k: r[3]["sim"].get(k) for k in ("contract", "max_hold", "prem_stop_pct", "prem_target_pct",
                                                             "und_stop", "und_target_r", "ema_exit")}})
    return out


def listing(conn, strategy: str | None = None, limit: int = 500) -> list[dict]:
    q = ("SELECT id, created_at, strategy, kind, parent_id, change, decision, reason, status, results->'score',"
         " results->'train'->'trades', results->'validation'->'trades', test_report IS NOT NULL,"
         " holdout_report IS NOT NULL, error FROM opt_experiments")
    args: tuple = ()
    if strategy:
        q += " WHERE strategy = %s"
        args = (strategy,)
    q += " ORDER BY created_at DESC, id DESC LIMIT %s"
    rows = conn.execute(q, args + (limit,)).fetchall()
    keys = ("trades", "win_rate", "avg_ret_pct", "t_clustered", "net_rs", "profit_factor")
    return [{"id": r[0], "created_at": r[1].isoformat(), "strategy": r[2], "kind": r[3], "parent_id": r[4],
             "change": r[5], "decision": r[6], "reason": r[7], "status": r[8], "score": r[9],
             "train": {k: (r[10] or {}).get(k) for k in keys}, "validation": {k: (r[11] or {}).get(k) for k in keys},
             "test_scored": r[12], "holdout_scored": r[13], "error": r[14]} for r in rows]


def detail(conn, exp_id: str) -> dict:
    r = conn.execute("SELECT id, created_at, strategy, kind, parent_id, change, spec, spec_hash, code_version, status,"
                     " error, results, decision, reason, test_report, test_at, holdout_report, holdout_at, walkforward"
                     " FROM opt_experiments WHERE id = %s", (exp_id,)).fetchone()
    if not r:
        raise KeyError(exp_id)
    keys = ("id", "created_at", "strategy", "kind", "parent_id", "change", "spec", "spec_hash", "code_version", "status",
            "error", "results", "decision", "reason", "test_report", "test_at", "holdout_report", "holdout_at",
            "walkforward")
    d = dict(zip(keys, r))
    for k in ("created_at", "test_at", "holdout_at"):
        d[k] = d[k].isoformat() if d[k] else None
    d["diagnosis"] = diagnose(d["results"]) if d["results"] else []
    trials = conn.execute("SELECT count(*) FROM opt_experiments WHERE strategy = %s", (d["strategy"],)).fetchone()[0]
    d["trials"], d["t_needed"], d["verdict"] = trials, t_needed(trials), verdict(d["results"], trials)
    d["costs_schedule"] = schedule()
    return d


def trades(conn, exp_id: str, period: str) -> list[dict]:
    rows = conn.execute("SELECT " + ", ".join(TRADE_COLS) + " FROM opt_trades WHERE exp_id = %s AND period = %s"
                        " ORDER BY seq", (exp_id, period)).fetchall()
    return [{k: (str(v) if isinstance(v, date) else v) for k, v in zip(TRADE_COLS, r)} for r in rows]
