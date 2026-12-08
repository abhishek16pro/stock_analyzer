"""Backtest jobs: single runs and parameter sweeps, stock-parallel in a process pool.

Single run  -> backtest_runs (metrics, breakdown, equity) + backtest_trades.
Sweep       -> every combination of a parameter grid, evaluated in-sample (before `split`),
               out-of-sample (from `split`) and over the whole period -> backtest_sweep_results.
"""
from __future__ import annotations

import itertools
import json
import logging
import os
import threading
import time
from concurrent.futures import Future, ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from datetime import date, datetime, timedelta

import numpy as np

from ..config import IST
from ..db import postgres as pg
from . import data
from . import metrics as M
from .orb import KINDS, REASONS, ORBParams, simulate

log = logging.getLogger(__name__)

STRATEGIES = {"orb": ORBParams}

# Coarse grid used for the first optimisation pass (also offered in the UI).
PRESET_GRIDS: dict[str, dict] = {
    "orb-coarse": {
        "or_minutes": [5, 15, 30, 45, 60],
        "breakout_on": ["close", "wick"],
        "entry_mode": ["breakout", "retest"],
        "stop": [{"sl_type": "range"}, {"sl_type": "mid"},
                 {"sl_type": "pct", "sl_value": 0.5}, {"sl_type": "pct", "sl_value": 1.0}],
        "target": [{"target_type": "rr", "target_value": 1}, {"target_type": "rr", "target_value": 1.5},
                   {"target_type": "rr", "target_value": 2}, {"target_type": "rr", "target_value": 3},
                   {"target_type": "none"}],
        "reversal": [{"reversal": False},
                     {"reversal": True, "reversal_trigger": "stop", "rev_sl_type": "extreme"},
                     {"reversal": True, "reversal_trigger": "inside", "rev_sl_type": "extreme"}],
    },
}
MAX_COMBOS = 5000


# ------------------------------------------------------------------ helpers

def expand_grid(base: dict, grid: dict) -> tuple[list[dict], list[dict]]:
    """grid: axis -> list of values. A scalar sets the param named like the axis; a dict sets several.
    Returns (full param dicts, swept-part dicts), invalid and duplicate combinations dropped."""
    axes = []
    for name, values in grid.items():
        if not isinstance(values, list) or not values:
            raise ValueError(f"grid axis {name!r} must be a non-empty list")
        axes.append([v if isinstance(v, dict) else {name: v} for v in values])
    full, swept, seen = [], [], set()
    for combo in itertools.product(*axes):
        part = {}
        for d in combo:
            part.update(d)
        try:
            p = ORBParams.from_dict({**base, **part})
        except ValueError:
            continue
        key = json.dumps(p.to_dict(), sort_keys=True)
        if key in seen:
            continue
        seen.add(key)
        full.append(p.to_dict())
        swept.append(part)
    if not full:
        raise ValueError("the grid produced no valid parameter combinations")
    if len(full) > MAX_COMBOS:
        raise ValueError(f"{len(full)} combinations; the limit is {MAX_COMBOS}")
    return full, swept


def resolve_symbols(conn, symbols: list[str] | None = None, universe: str | None = None) -> list[str]:
    """Explicit symbols, or an index universe ('NIFTY 50'), restricted to symbols that have 1-minute data."""
    have = {r[0] for r in conn.execute("SELECT DISTINCT symbol FROM candles WHERE resolution = '1'")}
    if universe:
        rows = conn.execute("SELECT symbol FROM index_members WHERE index_name = %s ORDER BY symbol",
                            (universe,)).fetchall()
        if not rows:
            raise ValueError(f"unknown universe {universe!r}")
        symbols = [r[0] for r in rows]
    symbols = [s for s in dict.fromkeys(symbols or []) if s in have]
    if not symbols:
        raise ValueError("none of the selected stocks have 1-minute data")
    return symbols


def _coverage(conn, symbols: list[str]) -> tuple[date, date]:
    lo, hi = conn.execute("SELECT min(ts), max(ts) FROM candles WHERE resolution = '1' AND symbol = ANY(%s)",
                          (symbols,)).fetchone()
    return lo.astimezone(IST).date(), hi.astimezone(IST).date()


def _weekdays(start: date, end: date) -> np.ndarray:
    o = np.arange(data.date_to_ordinal(start), data.date_to_ordinal(end) + 1)
    return o[(o + 3) % 7 < 5]                # 1970-01-01 was a Thursday


def _bar_ts(day_ord: int, i: int) -> datetime:
    d = data.ordinal_to_date(day_ord)
    return datetime(d.year, d.month, d.day, 9, 15, tzinfo=IST) + timedelta(minutes=int(i))


# ------------------------------------------------------------------ worker functions (run in processes)

def _run_symbol(symbol: str, params: dict, start: date, end: date):
    bars = data.load(symbol, start, end)
    t = simulate(bars, ORBParams.from_dict(params))
    return symbol, t, bars.days


def _sweep_symbol(symbol: str, combos: list[dict], start: date, end: date, cal: np.ndarray):
    """Per-day aggregates for every combo on one stock: (C, 7, len(cal))."""
    bars = data.load(symbol, start, end)
    out = np.zeros((len(combos), M.AGG_ROWS, len(cal)))
    for ci, c in enumerate(combos):
        out[ci] = M.day_aggregates(simulate(bars, ORBParams(**c)), cal)
    return symbol, out, bars.days


# ------------------------------------------------------------------ job manager

class BacktestManager:
    """Runs one job at a time in a background thread; stocks are spread over a process pool."""

    def __init__(self, workers: int | None = None):
        self.workers = workers or max(1, min(10, (os.cpu_count() or 2) - 2))
        self._jobs = ThreadPoolExecutor(max_workers=1, thread_name_prefix="backtest")
        self._pool: ProcessPoolExecutor | None = None
        self._lock = threading.Lock()
        self._cancel: set[int] = set()
        self._active: dict[str, int | None] = {"run": None, "sweep": None}

    def _get_pool(self) -> ProcessPoolExecutor:
        with self._lock:
            if self._pool is None:
                self._pool = ProcessPoolExecutor(max_workers=self.workers)
            return self._pool

    def _reset_pool(self) -> None:
        with self._lock:
            if self._pool:
                self._pool.shutdown(wait=False, cancel_futures=True)
            self._pool = None

    def shutdown(self) -> None:
        self._jobs.shutdown(wait=False, cancel_futures=True)
        self._reset_pool()

    @staticmethod
    def recover() -> None:
        """Mark jobs left 'running' by a previous process as interrupted."""
        with pg.connect() as conn:
            for table in ("backtest_runs", "backtest_sweeps"):
                conn.execute(f"UPDATE {table} SET status = 'error', error = 'interrupted (service restarted)',"
                             f" finished_at = now() WHERE status = 'running'")

    def busy(self) -> dict:
        return dict(self._active)

    # ---------------------------------------------------------- single run
    def submit_run(self, params: dict, symbols: list[str], start: date | None, end: date | None,
                   name: str | None = None, strategy: str = "orb", wait: bool = False) -> int:
        p = STRATEGIES[strategy].from_dict(params)
        with pg.connect() as conn:
            if start is None or end is None:
                lo, hi = _coverage(conn, symbols)
                start, end = start or lo, end or hi
            run_id = conn.execute(
                "INSERT INTO backtest_runs (strategy, name, params, symbols, start_date, end_date)"
                " VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
                (strategy, name, json.dumps(p.to_dict()), symbols, start, end)).fetchone()[0]
        fut = self._jobs.submit(self._do_run, run_id, p, symbols, start, end)
        if wait:
            fut.result()
        return run_id

    def _do_run(self, run_id: int, p: ORBParams, symbols: list[str], start: date, end: date) -> None:
        self._active["run"] = run_id
        t0 = time.monotonic()
        try:
            results = self._map(_run_symbol, [(s, p.to_dict(), start, end) for s in symbols])
            order = {s: i for i, s in enumerate(symbols)}
            results.sort(key=lambda r: order[r[0]])
            cal = np.unique(np.concatenate([r[2] for r in results])) if results else np.zeros(0, np.int64)
            parts = []
            for i, (sym, t, _) in enumerate(results):
                t["sym"] = np.full(len(t["pnl"]), i)
                parts.append(t)
            trades = {k: np.concatenate([t[k] for t in parts]) for k in parts[0]} if parts else {}
            syms = [r[0] for r in results]
            agg = M.day_aggregates(trades, cal)
            summary = M.summarize(agg, p.capital_per_trade, len(syms))
            summary["symbols"] = len(syms)
            summary["seconds"] = round(time.monotonic() - t0, 2)
            brk = M.breakdown(trades, syms, cal, p.capital_per_trade)
            avg_px = {}
            for i, s in enumerate(syms):                     # typical price, to translate % into points
                m = trades["sym"] == i
                avg_px[s] = round(float(np.mean(trades["entry"][m])), 2) if m.any() else None
            for row in brk["symbol"]:
                row["avg_entry"] = avg_px.get(row["key"])
            with pg.connect() as conn:
                self._store_trades(conn, run_id, trades, syms)
                conn.execute(
                    "UPDATE backtest_runs SET status = 'done', finished_at = now(), metrics = %s,"
                    " breakdown = %s, equity = %s WHERE id = %s",
                    (json.dumps(summary), json.dumps(brk), json.dumps(M.equity(agg, cal)), run_id))
            log.info("backtest run %d: %d trades on %d stocks, net %s (%.1fs)", run_id, summary["trades"],
                     len(syms), summary["net_pnl"], summary["seconds"])
        except Exception as exc:
            log.exception("backtest run %d failed", run_id)
            with pg.connect() as conn:
                conn.execute("UPDATE backtest_runs SET status = 'error', error = %s, finished_at = now()"
                             " WHERE id = %s", (str(exc)[:500], run_id))
        finally:
            self._active["run"] = None

    @staticmethod
    def _store_trades(conn, run_id: int, t: dict, syms: list[str]) -> None:
        if not t or len(t["pnl"]) == 0:
            return
        cols = ("run_id, seq, symbol, day, kind, side, entry_ts, entry, stop, target, exit_ts, exit, reason,"
                " retested, qty, pnl, pnl_pct, r_multiple, range_high, range_low")
        with conn.cursor() as cur, cur.copy(f"COPY backtest_trades ({cols}) FROM STDIN") as cp:
            for j in range(len(t["pnl"])):
                d = int(t["day"][j])
                tgt = float(t["target"][j])
                cp.write_row((
                    run_id, j + 1, syms[int(t["sym"][j])], data.ordinal_to_date(d), KINDS[int(t["kind"][j])],
                    int(t["side"][j]), _bar_ts(d, t["entry_i"][j]), float(t["entry"][j]), float(t["stop"][j]),
                    tgt if np.isfinite(tgt) else None, _bar_ts(d, t["exit_i"][j]), float(t["exit"][j]),
                    REASONS[int(t["reason"][j])], bool(t["retested"][j]), int(t["qty"][j]),
                    round(float(t["pnl"][j]), 2), round(float(t["pnl_pct"][j]), 4), round(float(t["r"][j]), 4),
                    float(t["range_high"][j]), float(t["range_low"][j])))

    # ---------------------------------------------------------- sweep
    def submit_sweep(self, base: dict, grid: dict, symbols: list[str], start: date | None, end: date | None,
                     split: date | None, name: str | None = None, strategy: str = "orb",
                     wait: bool = False) -> int:
        full, swept = expand_grid(base, grid)
        with pg.connect() as conn:
            if start is None or end is None:
                lo, hi = _coverage(conn, symbols)
                start, end = start or lo, end or hi
            if split and not start < split <= end:
                raise ValueError("split date must be inside the backtest period")
            sid = conn.execute(
                "INSERT INTO backtest_sweeps (strategy, name, base_params, grid, symbols, start_date, end_date,"
                " split_date, total) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (strategy, name, json.dumps(base), json.dumps(grid), symbols, start, end, split,
                 len(symbols))).fetchone()[0]
        fut = self._jobs.submit(self._do_sweep, sid, full, swept, symbols, start, end, split)
        if wait:
            fut.result()
        return sid

    def cancel(self, sweep_id: int) -> None:
        self._cancel.add(sweep_id)

    def _do_sweep(self, sid, full, swept, symbols, start, end, split) -> None:
        self._active["sweep"] = sid
        t0 = time.monotonic()
        try:
            cal = _weekdays(start, end)
            total = np.zeros((len(full), M.AGG_ROWS, len(cal)))
            seen_days = np.zeros(len(cal), bool)
            split_o = data.date_to_ordinal(split) if split else None
            is_m = cal < split_o if split_o else np.ones(len(cal), bool)
            sym_net = {"is": [], "oos": [], "all": []}       # per combo x stock net P&L (robustness)
            done = 0
            pool = self._get_pool()
            futs = [pool.submit(_sweep_symbol, s, full, start, end, cal) for s in symbols]
            try:
                for f in as_completed(futs):
                    if sid in self._cancel:
                        raise RuntimeError("cancelled")
                    sym, agg, days = f.result()
                    total += agg
                    seen_days[np.isin(cal, days)] = True
                    pnl = agg[:, M.PNL, :]
                    sym_net["is"].append(pnl[:, is_m].sum(1))
                    sym_net["oos"].append(pnl[:, ~is_m].sum(1))
                    sym_net["all"].append(pnl.sum(1))
                    done += 1
                    with pg.connect() as conn:
                        conn.execute("UPDATE backtest_sweeps SET done = %s WHERE id = %s", (done, sid))
            except BaseException:
                for f in futs:
                    f.cancel()
                raise
            total = total[:, :, seen_days]                   # drop holidays
            is_m = is_m[seen_days]
            n_sym = len(symbols)
            nets = {k: np.stack(v, 1) for k, v in sym_net.items()}   # (C, S)
            rows = []
            for ci, (p, part) in enumerate(zip(full, swept)):
                cap = p["capital_per_trade"]
                res = {}
                for key, mask in (("is", is_m), ("oos", ~is_m), ("all", np.ones_like(is_m))):
                    s = M.summarize(total[ci][:, mask], cap, n_sym) if mask.any() else {}
                    if s:
                        s["stocks_profitable"] = int((nets[key][ci] > 0).sum())
                        s["stocks"] = n_sym
                    res[key] = s
                ref = res["is"]
                score = ref.get("sharpe") if ref and ref["trades"] >= max(30, 2 * n_sym) else None
                rows.append((sid, ci, json.dumps(part), json.dumps(res["is"]), json.dumps(res["oos"]),
                             json.dumps(res["all"]), score))
            with pg.connect() as conn:
                with conn.cursor() as cur, cur.copy(
                        "COPY backtest_sweep_results (sweep_id, combo, params, is_metrics, oos_metrics,"
                        " all_metrics, score) FROM STDIN") as cp:
                    for r in rows:
                        cp.write_row(r)
                conn.execute("UPDATE backtest_sweeps SET status = 'done', finished_at = now() WHERE id = %s",
                             (sid,))
            log.info("sweep %d: %d combos x %d stocks in %.0fs", sid, len(full), n_sym, time.monotonic() - t0)
        except Exception as exc:
            if isinstance(exc, BrokenProcessPool):
                self._reset_pool()
            log.exception("sweep %d failed", sid)
            with pg.connect() as conn:
                conn.execute("UPDATE backtest_sweeps SET status = 'error', error = %s, finished_at = now()"
                             " WHERE id = %s", (str(exc)[:500], sid))
        finally:
            self._cancel.discard(sid)
            self._active["sweep"] = None

    # ---------------------------------------------------------- shared
    def _map(self, fn, arglist: list[tuple]) -> list:
        try:
            pool = self._get_pool()
            futs: list[Future] = [pool.submit(fn, *a) for a in arglist]
            return [f.result() for f in futs]
        except BrokenProcessPool:
            self._reset_pool()
            raise
