"""Backtest endpoints (/api/backtest/*). Jobs run in the BacktestManager (process pool)."""
from __future__ import annotations

from datetime import date, datetime

from flask import Blueprint, abort, jsonify, request

from .. import instruments as instr
from ..backtest import data
from ..backtest.orb import OPTIONS, ORBParams
from ..backtest.runner import PRESET_GRIDS, BacktestManager, expand_grid, resolve_symbols
from ..config import IST
from ..db import postgres as pg

bp = Blueprint("backtest", __name__, url_prefix="/api/backtest")
manager: BacktestManager | None = None

SORTS = {"score", "is_net", "oos_net", "all_net", "is_pf", "oos_pf", "oos_sharpe", "all_sharpe"}


def _body() -> dict:
    return request.get_json(silent=True) or {}


def _date(v) -> date | None:
    if not v:
        return None
    try:
        return date.fromisoformat(str(v))
    except ValueError:
        abort(400, description=f"Invalid date: {v}")


def _iso(v):
    if isinstance(v, datetime):
        return v.astimezone(IST).isoformat(timespec="seconds")
    if isinstance(v, date):
        return v.isoformat()
    return v


def _mgr() -> BacktestManager:
    if manager is None:
        abort(503, description="backtest engine not running")
    return manager


def _universe(conn, b: dict) -> list[str]:
    syms = b.get("symbols")
    if syms is not None and not isinstance(syms, list):
        abort(400, description="symbols must be a list")
    try:
        return resolve_symbols(conn, [str(s) for s in syms] if syms else None,
                               None if syms else (b.get("universe") or "NIFTY 50"))
    except ValueError as exc:
        abort(400, description=str(exc))


@bp.get("/meta")
def meta():
    with pg.connect() as conn:
        uni = data.universe(conn)
        members = instr.index_members(conn)
    have = {u["symbol"] for u in uni}
    return jsonify(
        defaults=ORBParams().to_dict(),
        options={k: list(v) for k, v in OPTIONS.items()},
        presets=PRESET_GRIDS,
        symbols=uni,
        universes={k: [s for s in v if s in have] for k, v in members.items()},
        coverage={"first": min((u["first"] for u in uni), default=None),
                  "last": max((u["last"] for u in uni), default=None)},
        busy=manager.busy() if manager else {},
    )


# --------------------------------------------------------------- runs

@bp.post("/runs")
def create_run():
    b = _body()
    with pg.connect() as conn:
        syms = _universe(conn, b)
    try:
        rid = _mgr().submit_run(b.get("params") or {}, syms, _date(b.get("start")), _date(b.get("end")),
                                name=(b.get("name") or None))
    except ValueError as exc:
        abort(400, description=str(exc))
    return jsonify(id=rid), 202


@bp.get("/runs")
def list_runs():
    with pg.connect() as conn:
        rows = conn.execute(
            "SELECT id, created_at, finished_at, name, status, error, params, cardinality(symbols), start_date,"
            " end_date, metrics FROM backtest_runs ORDER BY id DESC LIMIT 200").fetchall()
    return jsonify([{"id": r[0], "created_at": _iso(r[1]), "finished_at": _iso(r[2]), "name": r[3],
                     "status": r[4], "error": r[5], "params": r[6], "symbols": r[7], "start": _iso(r[8]),
                     "end": _iso(r[9]), "metrics": r[10]} for r in rows])


@bp.get("/runs/<int:rid>")
def get_run(rid: int):
    with pg.connect() as conn:
        r = conn.execute(
            "SELECT id, created_at, finished_at, name, status, error, params, symbols, start_date, end_date,"
            " metrics, breakdown, equity FROM backtest_runs WHERE id = %s", (rid,)).fetchone()
    if not r:
        abort(404, description="run not found")
    keys = ("id", "created_at", "finished_at", "name", "status", "error", "params", "symbols", "start", "end",
            "metrics", "breakdown", "equity")
    return jsonify({k: _iso(v) for k, v in zip(keys, r)})


@bp.get("/runs/<int:rid>/trades")
def run_trades(rid: int):
    where, args = ["run_id = %s"], [rid]
    for key in ("symbol", "kind", "reason"):
        if request.args.get(key):
            where.append(f"{key} = %s")
            args.append(request.args[key])
    limit = min(max(int(request.args.get("limit", 200)), 1), 2000)
    offset = max(int(request.args.get("offset", 0)), 0)
    cols = ("seq, symbol, day, kind, side, entry_ts, entry, stop, target, exit_ts, exit, reason, retested,"
            " qty, pnl, pnl_pct, r_multiple, range_high, range_low")
    with pg.connect() as conn:
        total = conn.execute(f"SELECT count(*) FROM backtest_trades WHERE {' AND '.join(where)}",
                             args).fetchone()[0]
        rows = conn.execute(f"SELECT {cols} FROM backtest_trades WHERE {' AND '.join(where)}"
                            f" ORDER BY day, entry_ts, symbol LIMIT %s OFFSET %s", [*args, limit, offset]).fetchall()
    names = [c.strip() for c in cols.split(",")]
    return jsonify(total=total, rows=[{k: _iso(v) for k, v in zip(names, r)} for r in rows])


@bp.delete("/runs/<int:rid>")
def delete_run(rid: int):
    with pg.connect() as conn:
        status = conn.execute("SELECT status FROM backtest_runs WHERE id = %s", (rid,)).fetchone()
        if not status:
            abort(404, description="run not found")
        if status[0] == "running":
            abort(409, description="run is still running")
        conn.execute("DELETE FROM backtest_runs WHERE id = %s", (rid,))
    return jsonify(ok=True)


# --------------------------------------------------------------- sweeps

@bp.post("/sweeps/preview")
def preview_sweep():
    b = _body()
    try:
        full, _ = expand_grid(b.get("base") or {}, b.get("grid") or {})
    except ValueError as exc:
        abort(400, description=str(exc))
    return jsonify(combos=len(full))


@bp.post("/sweeps")
def create_sweep():
    b = _body()
    grid = b.get("grid") or PRESET_GRIDS.get(b.get("preset") or "")
    if not isinstance(grid, dict) or not grid:
        abort(400, description="grid (axis -> list of values) or a preset name is required")
    with pg.connect() as conn:
        syms = _universe(conn, b)
    try:
        sid = _mgr().submit_sweep(b.get("base") or {}, grid, syms, _date(b.get("start")), _date(b.get("end")),
                                  _date(b.get("split")), name=(b.get("name") or None))
    except ValueError as exc:
        abort(400, description=str(exc))
    return jsonify(id=sid), 202


@bp.get("/sweeps")
def list_sweeps():
    with pg.connect() as conn:
        rows = conn.execute(
            "SELECT id, created_at, finished_at, name, status, error, cardinality(symbols), start_date, end_date,"
            " split_date, total, done, (SELECT count(*) FROM backtest_sweep_results r WHERE r.sweep_id = s.id)"
            " FROM backtest_sweeps s ORDER BY id DESC LIMIT 100").fetchall()
    keys = ("id", "created_at", "finished_at", "name", "status", "error", "symbols", "start", "end", "split",
            "total", "done", "combos")
    return jsonify([{k: _iso(v) for k, v in zip(keys, r)} for r in rows])


@bp.get("/sweeps/<int:sid>")
def get_sweep(sid: int):
    sort = request.args.get("sort", "score")
    if sort not in SORTS:
        abort(400, description=f"sort must be one of {sorted(SORTS)}")
    limit = min(max(int(request.args.get("limit", 100)), 1), 5000)
    min_trades = max(int(request.args.get("min_trades", 0)), 0)
    expr = {
        "score": "score",
        "is_net": "(is_metrics->>'net_pnl')::float", "oos_net": "(oos_metrics->>'net_pnl')::float",
        "all_net": "(all_metrics->>'net_pnl')::float",
        "is_pf": "(is_metrics->>'profit_factor')::float", "oos_pf": "(oos_metrics->>'profit_factor')::float",
        "oos_sharpe": "(oos_metrics->>'sharpe')::float", "all_sharpe": "(all_metrics->>'sharpe')::float",
    }[sort]
    with pg.connect() as conn:
        s = conn.execute(
            "SELECT id, created_at, finished_at, name, status, error, base_params, grid, symbols, start_date,"
            " end_date, split_date, total, done FROM backtest_sweeps WHERE id = %s", (sid,)).fetchone()
        if not s:
            abort(404, description="sweep not found")
        rows = conn.execute(
            f"SELECT combo, params, is_metrics, oos_metrics, all_metrics, score FROM backtest_sweep_results"
            f" WHERE sweep_id = %s AND coalesce((all_metrics->>'trades')::int, 0) >= %s"
            f" ORDER BY {expr} DESC NULLS LAST LIMIT %s", (sid, min_trades, limit)).fetchall()
    keys = ("id", "created_at", "finished_at", "name", "status", "error", "base", "grid", "symbols", "start",
            "end", "split", "total", "done")
    out = {k: _iso(v) for k, v in zip(keys, s)}
    out["results"] = [{"combo": r[0], "params": r[1], "is": r[2], "oos": r[3], "all": r[4], "score": r[5]}
                      for r in rows]
    return jsonify(out)


@bp.post("/sweeps/<int:sid>/cancel")
def cancel_sweep(sid: int):
    _mgr().cancel(sid)
    return jsonify(ok=True)


@bp.delete("/sweeps/<int:sid>")
def delete_sweep(sid: int):
    with pg.connect() as conn:
        st = conn.execute("SELECT status FROM backtest_sweeps WHERE id = %s", (sid,)).fetchone()
        if not st:
            abort(404, description="sweep not found")
        if st[0] == "running":
            abort(409, description="sweep is still running")
        conn.execute("DELETE FROM backtest_sweeps WHERE id = %s", (sid,))
    return jsonify(ok=True)
