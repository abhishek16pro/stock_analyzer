"""Pre-registered, insert-only swing experiments.

  register(spec)   freezes the spec: writes research/swing/<id>.json (commit it before running) and a DB row
                   with the spec's hash. There is no way to edit a registered spec: change = new experiment.
  run(id)          research period only (research_start .. holdout_start). Refuses when the data-quality report
                   is FAIL, when the spec file no longer matches its hash, or when the experiment already ran.
  score_holdout    the untouched period (holdout_start .. last session), ONCE per experiment, never re-run.

Every experiment that ran counts as a trial for the deflated Sharpe ratio, whatever its result.
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import traceback
from datetime import date, datetime
from pathlib import Path

import numpy as np

from ..config import IST, ROOT
from ..db import postgres as pg
from . import benchmarks, features, metrics, panel, quality, simulate, strategy, universe
from .costs import from_dict as cost_from_dict
from .expiry import ExpiryCalendar

log = logging.getLogger(__name__)

PREREG_DIR = ROOT / "research" / "swing"
DEFAULT_PERIODS = {"research_start": "2010-01-01", "holdout_start": "2025-01-01"}
DEFAULT_CRITERIA = {
    "min_trades": 300,
    "min_t_clustered": 2.0,
    "min_dsr": 0.95,
    "min_profitable_years_share": 0.6,     # of years with >= 10 trades
    "max_top10_stocks_share": 50.0,
    "max_best_day_share": 10.0,
    "max_drawdown_pct": 30.0,
    "beat_benchmarks": ["universe_ew", "momentum_top10"],   # higher Sharpe than these
}
COST_MULTS = (1.0, 0.75, 0.5, 0.25)


def canonical(spec: dict) -> str:
    return json.dumps(spec, sort_keys=True, separators=(",", ":"), default=str)


def spec_hash(spec: dict) -> str:
    return hashlib.sha256(canonical(spec).encode()).hexdigest()[:16]


def code_version() -> str:
    h = hashlib.sha256()
    for f in sorted(Path(__file__).parent.glob("*.py")):
        h.update(f.read_bytes())
    return h.hexdigest()[:12]


def normalise(spec: dict) -> dict:
    """Fill every default in, so the frozen spec states each assumption explicitly."""
    s = copy.deepcopy(spec)
    if not s.get("name") or not s.get("hypothesis"):
        raise ValueError("an experiment needs a name and a hypothesis")
    s["strategy"] = strategy.merged(s.get("strategy"))
    s["exits"] = {**simulate.EXIT_DEFAULTS, **(s.get("exits") or {})}
    s["portfolio"] = {**simulate.PORTFOLIO_DEFAULTS, **(s.get("portfolio") or {})}
    s["costs"] = cost_from_dict({"spread_model": "tiered", **(s.get("costs") or {})}).to_dict()
    s["periods"] = {**DEFAULT_PERIODS, **(s.get("periods") or {})}
    s["pass_criteria"] = {**DEFAULT_CRITERIA, **(s.get("pass_criteria") or {})}
    s.setdefault("model", None)
    if s["strategy"]["universe"] not in panel.UNIVERSES:
        raise ValueError(f"strategy.universe must be one of {panel.UNIVERSES}")
    if s["exits"].get("rotation_retain") and s["costs"]["vehicle"] != "cash":
        raise ValueError("exits.rotation_retain needs costs.vehicle 'cash' (futures must exit before expiry)")
    if s["strategy"]["ranker"] == "model" and not s["model"]:
        raise ValueError("ranker 'model' needs a model section")
    return s


def register(spec: dict) -> dict:
    s = normalise(spec)
    h = spec_hash(s)
    with pg.connect() as conn:
        n = conn.execute("SELECT count(*) FROM swing_experiments").fetchone()[0]
        exp_id = f"SW-{n + 1:04d}"
        PREREG_DIR.mkdir(parents=True, exist_ok=True)
        path = PREREG_DIR / f"{exp_id}.json"
        if path.exists():
            raise RuntimeError(f"{path} already exists: registry and files are out of step")
        doc = {"id": exp_id, "registered_at": datetime.now(IST).isoformat(timespec="seconds"),
               "spec_hash": h, "code_version": code_version(), "spec": s}
        path.write_text(json.dumps(doc, indent=2, default=str) + "\n", encoding="utf-8")
        conn.execute("INSERT INTO swing_experiments (id, name, hypothesis, spec, spec_hash, code_version)"
                     " VALUES (%s, %s, %s, %s, %s, %s)",
                     (exp_id, s["name"], s["hypothesis"], json.dumps(s, default=str), h, code_version()))
        conn.commit()
    log.info("Registered %s (%s): %s", exp_id, h, path)
    return {"id": exp_id, "spec_hash": h, "file": str(path.relative_to(ROOT))}


def _load(exp_id: str) -> dict:
    with pg.connect() as conn:
        row = conn.execute("SELECT id, spec, spec_hash, status, holdout_report IS NOT NULL FROM swing_experiments"
                           " WHERE id = %s", (exp_id,)).fetchone()
    if not row:
        raise KeyError(f"unknown experiment {exp_id}")
    return {"id": row[0], "spec": row[1], "spec_hash": row[2], "status": row[3], "holdout_done": row[4]}


def _check_frozen(e: dict) -> None:
    if spec_hash(e["spec"]) != e["spec_hash"]:
        raise RuntimeError(f"{e['id']}: stored spec does not match its registered hash")
    path = PREREG_DIR / f"{e['id']}.json"
    if path.exists():
        doc = json.loads(path.read_text(encoding="utf-8"))
        if doc.get("spec_hash") != e["spec_hash"] or spec_hash(doc["spec"]) != e["spec_hash"]:
            raise RuntimeError(f"{path} was edited after registration")


# ------------------------------------------------------------------ data cache (per process)
_CACHE: dict = {}


def data(universe_kind: str = "current"):
    P = panel.load(universe_kind=universe_kind)
    key = (len(P.days), P.days[-1], len(P.symbols), float(np.nansum(P.c[-1])))
    hit = _CACHE.get(universe_kind)
    if not hit or hit["key"] != key:
        hit = _CACHE[universe_kind] = {"key": key, "P": P, "F": features.compute(P), "cal": ExpiryCalendar(P.days)}
    return hit["P"], hit["F"], hit["cal"]


def _span(P, periods: dict, holdout: bool) -> tuple[int, int]:
    rs = date.fromisoformat(periods["research_start"])
    hs = date.fromisoformat(periods["holdout_start"])
    if holdout:
        return P.day_index(hs), P.T
    return P.day_index(rs), P.day_index(hs)


def evaluate(spec: dict, holdout: bool = False, trial_sharpes: list[float] | None = None) -> tuple[dict, list[dict]]:
    """Run one normalised spec on the research period (or the holdout) and build its report."""
    P, F, cal = data(spec["strategy"].get("universe", "current"))
    start, end = _span(P, spec["periods"], holdout)
    if end - start < 60:
        raise RuntimeError("evaluation period shorter than 60 sessions")
    st = spec["strategy"]
    cands = strategy.candidates(F, P.c, st, cal)
    if st["ranker"] == "model":
        from . import ml
        sc = ml.walk_forward_scores(P, F, cands, spec, cal, holdout=holdout)
    else:
        sc = strategy.scores(F, st)
    cost = cost_from_dict(spec["costs"])
    res = simulate.run(P, F, cands, sc, spec["exits"], spec["portfolio"], cost, start, end, cal)
    cap = spec["portfolio"]["capital"]
    eq = res.equity
    ret = np.diff(np.concatenate([[cap], eq])) / np.concatenate([[cap], eq[:-1]])
    days = P.days[start:end]
    bench = benchmarks.all_benchmarks(P, F, start, end, st)
    sens = []
    for m in COST_MULTS:
        if m == 1.0:
            r2, rr = res, ret
        else:
            r2 = simulate.run(P, F, cands, sc, spec["exits"], spec["portfolio"],
                              cost_from_dict({**spec["costs"], "mult": m}), start, end, cal)
            rr = np.diff(np.concatenate([[cap], r2.equity])) / np.concatenate([[cap], r2.equity[:-1]])
        ts = metrics.trade_stats(r2.trades)
        ss = metrics.series_stats(rr)
        sens.append({"cost_mult": m, "trades": ts.get("trades", 0), "avg_net_bps": ts.get("avg_net_bps"),
                     "profit_factor": ts.get("profit_factor"), "cagr_pct": ss.get("cagr_pct"),
                     "sharpe": ss.get("sharpe"), "max_dd_pct": ss.get("max_dd_pct")})
    trades = res.trades
    ts = metrics.trade_stats(trades)
    ss = metrics.series_stats(ret, eq, days)
    sr_daily = metrics.moments(ret)[0]
    dsr = metrics.deflated_sharpe(ret, (trial_sharpes or []) + [sr_daily])
    daily_pnl = np.diff(np.concatenate([[cap], eq]))
    bstats = {k: metrics.series_stats(v) for k, v in bench.items()}
    years = metrics.by_year(days, ret, trades, {k: bench[k] for k in ("nifty50", "universe_ew") if k in bench})
    lots = universe_lots()
    feasible = [t for t in trades if lots.get(t["symbol"]) and t["qty"] >= lots[t["symbol"]]]
    rep = {
        "period": {"start": str(days[0]), "end": str(days[-1]), "sessions": len(days), "holdout": holdout},
        "trades": ts, "portfolio": ss, "deflated_sharpe": dsr,
        "exposure": {"avg_gross_pct": round(float(np.mean(res.exposure)) * 100, 1),
                     "avg_positions": round(float(np.mean(res.positions)), 2),
                     "days_invested_pct": round(float(np.mean(res.positions > 0)) * 100, 1)},
        "counts": res.counts, "benchmarks": bstats, "by_year": years,
        "rolling_3y": metrics.rolling_windows(days, ret, 3),
        "concentration": metrics.concentration(trades, daily_pnl),
        "by_regime": metrics.by_key(trades, "regime"), "by_setup": metrics.by_key(trades, "setup"),
        "by_stock": metrics.by_key(trades, "symbol"), "cost_sensitivity": sens,
        "cost_example": cost.round_trip_pct(),
        "lot_feasibility_pct": round(len(feasible) / len(trades) * 100, 1) if trades else None,
        "curves": _curves(days, ret, bench),
        "notes": [
            ("Universe = F&O stocks as they were in each expiry cycle (NSE bhavcopies); members Fyers cannot "
             "serve (delisted / merged) are missing." if spec["strategy"].get("universe") == "pit" else
             "Universe = today's F&O stocks (survivorship bias, see the data-quality report)."),
            "Spreads are estimates (Abdi-Ranaldo from daily candles), not measured quotes.",
            "Sized in shares; F&O trades in whole lots (lot_feasibility_pct = trades big enough for 1 lot today).",
            "Option buying is not simulated: it needs real option premiums.",
        ],
    }
    rep["criteria"] = criteria(rep, spec["pass_criteria"])
    rep["verdict"] = verdict(rep)
    return rep, trades


def _curves(days, ret, bench, step: int = 5) -> dict:
    idx = list(range(0, len(days), step)) + ([len(days) - 1] if (len(days) - 1) % step else [])
    def curve(r):
        c = np.cumprod(1 + np.nan_to_num(r))
        return [round(float(c[i]), 4) for i in idx]
    eq = np.cumprod(1 + np.nan_to_num(ret))
    dd = eq / np.maximum.accumulate(eq) - 1
    return {"days": [str(days[i]) for i in idx], "strategy": curve(ret),
            "drawdown": [round(float(dd[i]) * 100, 2) for i in idx],
            **{k: curve(v) for k, v in bench.items() if k in ("nifty50", "nifty500", "universe_ew",
                                                                "momentum_top10", "cash")}}


def universe_lots() -> dict:
    with pg.connect() as conn:
        return universe.lot_sizes(conn)


def criteria(rep: dict, c: dict) -> list[dict]:
    ts, ss, conc = rep["trades"], rep["portfolio"], rep["concentration"]
    yrs = [y for y in rep["by_year"] if y["trades"] >= 10]
    prof = sum(1 for y in yrs if (y["return_pct"] or 0) > 0) / len(yrs) if yrs else 0.0
    out = [
        ("Positive average net return per trade (1x costs)", (ts.get("avg_net_pct") or -1) > 0, ts.get("avg_net_bps"), "> 0 bps"),
        (f"At least {c['min_trades']} trades", ts.get("trades", 0) >= c["min_trades"], ts.get("trades", 0), f">= {c['min_trades']}"),
        ("Day-clustered t-statistic", (ts.get("t_clustered") or 0) >= c["min_t_clustered"], ts.get("t_clustered"), f">= {c['min_t_clustered']}"),
        ("Deflated Sharpe ratio", (rep["deflated_sharpe"]["dsr"] or 0) >= c["min_dsr"], rep["deflated_sharpe"]["dsr"], f">= {c['min_dsr']}"),
        ("Profitable years (>= 10 trades)", prof >= c["min_profitable_years_share"], round(prof * 100, 1), f">= {c['min_profitable_years_share'] * 100:.0f}%"),
        ("Top-10 stocks share of net profit", conc.get("top10_stocks_share") is not None and conc["top10_stocks_share"] <= c["max_top10_stocks_share"], conc.get("top10_stocks_share"), f"<= {c['max_top10_stocks_share']}%"),
        ("Best day share of net profit", conc.get("best_day_share") is not None and conc["best_day_share"] <= c["max_best_day_share"], conc.get("best_day_share"), f"<= {c['max_best_day_share']}%"),
        ("Maximum drawdown", (ss.get("max_dd_pct") or -100) >= -c["max_drawdown_pct"], ss.get("max_dd_pct"), f">= -{c['max_drawdown_pct']}%"),
    ]
    for b in c["beat_benchmarks"]:
        bs = rep["benchmarks"].get(b, {}).get("sharpe")
        out.append((f"Sharpe above {b}", bs is not None and (ss.get("sharpe") or -9) > bs, ss.get("sharpe"), f"> {bs}"))
    return [{"name": n, "pass": bool(p), "value": v, "need": need} for n, p, v, need in out]


def verdict(rep: dict) -> str:
    ts = rep["trades"]
    if not ts.get("trades") or (ts.get("avg_net_pct") or 0) <= 0 or (ts.get("t_clustered") or 0) < 1.0:
        return "NO EDGE"
    if all(c["pass"] for c in rep["criteria"]):
        return "PROMISING" if not rep["period"]["holdout"] else "HOLDOUT PASSED"
    return "INSUFFICIENT EVIDENCE"


def trial_sharpes(exclude: str | None = None) -> list[float]:
    with pg.connect() as conn:
        rows = conn.execute("SELECT id, report->'deflated_sharpe'->>'sr_daily' FROM swing_experiments"
                            " WHERE status = 'done'").fetchall()
    return [float(r[1]) for r in rows if r[1] is not None and r[0] != exclude]


def _summary(rep: dict) -> dict:
    ts, ss = rep["trades"], rep["portfolio"]
    return {"trades": ts.get("trades", 0), "win_rate": ts.get("win_rate"), "avg_net_bps": ts.get("avg_net_bps"),
            "profit_factor": ts.get("profit_factor"), "t_clustered": ts.get("t_clustered"),
            "cagr_pct": ss.get("cagr_pct"), "sharpe": ss.get("sharpe"), "max_dd_pct": ss.get("max_dd_pct"),
            "dsr": rep["deflated_sharpe"]["dsr"], "verdict": rep["verdict"],
            "criteria_passed": sum(c["pass"] for c in rep["criteria"]), "criteria_total": len(rep["criteria"]),
            "period": rep["period"]}


def _store_trades(conn, exp_id: str, period: str, trades: list[dict]) -> None:
    with conn.cursor() as cur:
        with cur.copy("COPY swing_trades (exp_id, period, seq, symbol, side, setup, signal_day, entry_day, exit_day,"
                      " expiry, entry, exit, stop, qty, reason, gross_pct, cost_pct, net_pct, net_rs, r_mult,"
                      " mfe_pct, mae_pct, regime, score) FROM STDIN") as cp:
            for i, t in enumerate(trades):
                cp.write_row((exp_id, period, i, t["symbol"], t["side"], t["setup"], t["signal_day"], t["entry_day"],
                              t["exit_day"], t["expiry"], t["entry"], t["exit"], t["stop"], t["qty"], t["reason"],
                              t["gross_pct"], t["cost_pct"], t["net_pct"], t["net_rs"], t["r_mult"], t["mfe_pct"],
                              t["mae_pct"], t["regime"], t["score"]))


def run(exp_id: str) -> dict:
    e = _load(exp_id)
    if e["status"] in ("done", "running"):
        raise RuntimeError(f"{exp_id} is {e['status']}: results are immutable; register a new experiment")
    _check_frozen(e)
    q = quality.latest()
    if not q:
        raise RuntimeError("no data-quality report yet: run `swing quality` first")
    if q["status"] == "fail":
        raise RuntimeError("data-quality report is FAIL: " + "; ".join(q["fail"]))
    with pg.connect() as conn:
        conn.execute("UPDATE swing_experiments SET status = 'running', started_at = now() WHERE id = %s", (exp_id,))
        conn.commit()
    try:
        rep, trades = evaluate(e["spec"], holdout=False, trial_sharpes=trial_sharpes(exp_id))
        rep["data_quality"] = {"status": q["status"], "generated_at": q["generated_at"]}
        with pg.connect() as conn:
            _store_trades(conn, exp_id, "research", trades)
            conn.execute("UPDATE swing_experiments SET status = 'done', finished_at = now(), summary = %s, report = %s"
                         " WHERE id = %s AND status = 'running'",
                         (json.dumps(_summary(rep), default=str), json.dumps(rep, default=str), exp_id))
            conn.commit()
        return _summary(rep)
    except Exception as exc:
        with pg.connect() as conn:
            conn.execute("UPDATE swing_experiments SET status = 'error', finished_at = now(), error = %s WHERE id = %s",
                         (f"{type(exc).__name__}: {exc}", exp_id))
            conn.commit()
        log.error("%s failed: %s", exp_id, traceback.format_exc())
        raise


def score_holdout(exp_id: str) -> dict:
    e = _load(exp_id)
    if e["status"] != "done":
        raise RuntimeError(f"{exp_id} must finish its research run first")
    if e["holdout_done"]:
        raise RuntimeError(f"{exp_id}: the holdout was already scored (once only)")
    _check_frozen(e)
    rep, trades = evaluate(e["spec"], holdout=True, trial_sharpes=trial_sharpes(exp_id))
    with pg.connect() as conn:
        n = conn.execute("UPDATE swing_experiments SET holdout_report = %s, holdout_at = now()"
                         " WHERE id = %s AND holdout_report IS NULL",
                         (json.dumps(rep, default=str), exp_id)).rowcount
        if n != 1:
            conn.rollback()
            raise RuntimeError("holdout already scored")
        _store_trades(conn, exp_id, "holdout", trades)
        conn.commit()
    return _summary(rep)


def listing() -> list[dict]:
    with pg.connect() as conn:
        rows = conn.execute("SELECT id, created_at, name, hypothesis, status, summary, error, holdout_at,"
                            " holdout_report->>'verdict', spec->'strategy'->>'ranker', spec->'costs'->>'vehicle'"
                            " FROM swing_experiments ORDER BY id").fetchall()
    return [{"id": r[0], "created_at": r[1].isoformat(timespec="seconds"), "name": r[2], "hypothesis": r[3],
             "status": r[4], "summary": r[5], "error": r[6],
             "holdout_at": r[7].isoformat(timespec="seconds") if r[7] else None, "holdout_verdict": r[8],
             "ranker": r[9], "vehicle": r[10]} for r in rows]


def detail(exp_id: str) -> dict:
    with pg.connect() as conn:
        row = conn.execute("SELECT id, created_at, name, hypothesis, spec, spec_hash, code_version, status, error,"
                           " summary, report, holdout_report, holdout_at FROM swing_experiments WHERE id = %s",
                           (exp_id,)).fetchone()
    if not row:
        raise KeyError(exp_id)
    keys = ("id", "created_at", "name", "hypothesis", "spec", "spec_hash", "code_version", "status", "error",
            "summary", "report", "holdout_report", "holdout_at")
    d = dict(zip(keys, row))
    d["created_at"] = d["created_at"].isoformat(timespec="seconds")
    d["holdout_at"] = d["holdout_at"].isoformat(timespec="seconds") if d["holdout_at"] else None
    return d


def trades(exp_id: str, period: str = "research", limit: int = 5000) -> list[dict]:
    with pg.connect() as conn:
        cur = conn.execute("SELECT symbol, side, setup, signal_day, entry_day, exit_day, expiry, entry, exit, stop,"
                           " qty, reason, gross_pct, cost_pct, net_pct, net_rs, r_mult, mfe_pct, mae_pct, regime"
                           " FROM swing_trades WHERE exp_id = %s AND period = %s ORDER BY seq LIMIT %s",
                           (exp_id, period, limit))
        cols = [d.name for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]
