"""ORB v2 (ORB Lab) endpoints (/api/orb2/*). Studies run in the StudyManager (process pool).

Every stock is optimised and reported separately; no endpoint aggregates results across stocks.
"""
from __future__ import annotations

import threading
import time
from datetime import date, datetime

from flask import Blueprint, abort, jsonify, request

from ..backtest import data
from ..backtest.orb2 import manual
from ..backtest.orb2 import optimize as op
from ..backtest.orb2.study import StudyManager
from ..backtest.orb2.study import clean as op_clean
from ..backtest.runner import resolve_symbols
from ..config import IST
from ..db import postgres as pg
from ..sessions import session_for

bp = Blueprint("orb2", __name__, url_prefix="/api/orb2")
manager: StudyManager | None = None

# The stock list scans every 1-minute candle, so it is cached. It is rebuilt as soon as any download writes to
# fetch_log (UI or CLI), and at least every _META_TTL seconds otherwise (e.g. after candles were deleted).
_META_TTL = 300
_meta_cache: dict = {"at": 0.0, "stamp": None, "value": None}
_meta_lock = threading.Lock()


def _iso(v):
    if isinstance(v, datetime):
        return v.astimezone(IST).isoformat(timespec="seconds")
    if isinstance(v, date):
        return v.isoformat()
    return v


def _mgr() -> StudyManager:
    if manager is None:
        abort(503, description="ORB Lab engine not running")
    return manager


def _stock_lists(fresh: bool = False) -> dict:
    with _meta_lock, pg.connect() as conn:
        stamp = conn.execute("SELECT max(id) FROM fetch_log").fetchone()[0]
        if (fresh or _meta_cache["value"] is None or stamp != _meta_cache["stamp"]
                or time.time() - _meta_cache["at"] > _META_TTL):
            stocks = data.universe(conn)
            members = {}
            for idx, sym in conn.execute("SELECT index_name, symbol FROM index_members ORDER BY 1, 2").fetchall():
                members.setdefault(idx, []).append(sym)
            have = {s["symbol"] for s in stocks}
            unis = {k: [s for s in v if s in have] for k, v in members.items()}
            comm = [s["symbol"] for s in stocks if s.get("category") == "commodity"]
            if comm:
                unis["MCX commodities"] = comm
            _meta_cache["value"] = {
                "stocks": [{k: s.get(k) for k in ("symbol", "ticker", "name", "first", "last", "category", "exchange",
                                                  "point_value")} for s in stocks],
                "universes": unis,
            }
            _meta_cache["at"], _meta_cache["stamp"] = time.time(), stamp
        return _meta_cache["value"]


@bp.get("/meta")
def meta():
    return jsonify(
        **_stock_lists(request.args.get("fresh") == "1"),
        settings={k: v for k, v in op.SETTINGS.items() if k != "batch"},
        busy=manager.active if manager else None,
    )


@bp.get("/manual/schema")
def manual_schema():
    """Every parameter of both setups for the "Backtest my settings" form, for the session of ?symbol=
    (NSE stocks 09:15-15:30, MCX commodities 09:00-23:30/23:55)."""
    return jsonify(manual.schema(session_for(request.args.get("symbol") or "")))


@bp.post("/manual")
def manual_run():
    """Run the user's own settings on one stock over all its stored 1-minute data (or a date range).
    Body: {symbol, breakout?: {...}, reversal?: {...}, start?: "YYYY-MM-DD", end?: "YYYY-MM-DD", risk_amount?}."""
    b = request.get_json(silent=True) or {}
    symbol = b.get("symbol")
    if not isinstance(symbol, str) or not symbol:
        abort(400, description="pick a stock")
    configs = {}
    try:
        for setup in ("breakout", "reversal"):
            if isinstance(b.get(setup), dict):
                configs[setup] = manual.clean(setup, b[setup], session_for(symbol))
        if not configs:
            raise ValueError("choose breakout, reversal or both")
        start = date.fromisoformat(b["start"]) if b.get("start") else None
        end = date.fromisoformat(b["end"]) if b.get("end") else None
        if start and end and start > end:
            raise ValueError("'From' is after 'To'")
        risk = float(b.get("risk_amount") or op.SETTINGS["risk_amount"])
        if not 0 < risk <= 1e9:
            raise ValueError("risk per trade must be more than 0")
    except ValueError as exc:
        abort(400, description=str(exc))
    with pg.connect() as conn:
        if not conn.execute("SELECT 1 FROM candles WHERE symbol = %s AND resolution = '1' LIMIT 1", (symbol,)).fetchone():
            abort(400, description="This stock has no 1-minute data. Download its history on Select stocks first.")
    try:
        return jsonify(op_clean(manual.run(symbol, configs, risk, start, end)))
    except ValueError as exc:
        abort(400, description=str(exc))


@bp.get("/day")
def day_chart():
    """One session's 1-minute candles + that day's ATR, for the trade chart under the trades tables."""
    symbol = request.args.get("symbol") or abort(400, description="symbol is required")
    try:
        day = date.fromisoformat(request.args.get("day", ""))
    except ValueError:
        abort(400, description="day must be YYYY-MM-DD")
    try:
        return jsonify(op_clean(manual.day_chart(symbol, day)))
    except LookupError as exc:
        abort(404, description=str(exc))


@bp.post("/studies")
def create_study():
    b = request.get_json(silent=True) or {}
    syms = b.get("symbols")
    if syms is not None and (not isinstance(syms, list) or not all(isinstance(s, str) for s in syms)):
        abort(400, description="symbols must be a list of strings")
    try:
        verify_months = int(b.get("verify_months") or op.SETTINGS["verify_months"])
    except (TypeError, ValueError):
        abort(400, description="verify_months must be a number")
    if not 1 <= verify_months <= 12:
        abort(400, description="verify_months must be between 1 and 12")
    with pg.connect() as conn:
        try:
            symbols = resolve_symbols(conn, syms or None, None if syms else (b.get("universe") or "NIFTY 50"))
        except ValueError as exc:
            abort(400, description=str(exc))
    if not symbols:
        abort(400, description="None of these stocks has 1-minute data. Download their history first.")
    mgr = _mgr()
    if mgr.active is not None:
        abort(409, description=f"Study #{mgr.active} is still running; wait for it or cancel it.")
    name = (str(b.get("name") or "").strip()[:120] or
            (symbols[0].split(":")[-1].replace("-EQ", "") if len(symbols) == 1 else b.get("universe") or f"{len(symbols)} stocks"))
    sid = mgr.submit(symbols, name=name, settings={"verify_months": verify_months})
    return jsonify(id=sid, symbols=len(symbols))


@bp.get("/studies")
def list_studies():
    with pg.connect() as conn:
        rows = conn.execute(
            "SELECT id, name, created_at, finished_at, status, array_length(symbols, 1), progress, error, code_version"
            " FROM orb2_studies ORDER BY id DESC LIMIT 100").fetchall()
    keys = ("id", "name", "created_at", "finished_at", "status", "stocks", "progress", "error", "code_version")
    return jsonify(rows=[{k: _iso(v) for k, v in zip(keys, r)} for r in rows])


@bp.get("/studies/<int:sid>")
def get_study(sid: int):
    with pg.connect() as conn:
        row = conn.execute("SELECT id, name, created_at, finished_at, status, symbols, settings, progress, error,"
                           " code_version FROM orb2_studies WHERE id = %s", (sid,)).fetchone()
        if not row:
            abort(404, description="study not found")
        reports = conn.execute(
            "SELECT r.symbol, i.ticker, i.name, r.status, r.summary FROM orb2_reports r"
            " LEFT JOIN instruments i USING (symbol) WHERE r.study_id = %s ORDER BY i.ticker NULLS LAST, r.symbol",
            (sid,)).fetchall()
    keys = ("id", "name", "created_at", "finished_at", "status", "symbols", "settings", "progress", "error",
            "code_version")
    study = {k: _iso(v) for k, v in zip(keys, row)}
    study["stocks"] = [{"symbol": s, "ticker": t or s, "name": n or "", "status": st, **(summ or {})}
                       for s, t, n, st, summ in reports]
    return jsonify(study)


@bp.get("/studies/<int:sid>/report/<path:symbol>")
def get_report(sid: int, symbol: str):
    with pg.connect() as conn:
        row = conn.execute("SELECT report FROM orb2_reports WHERE study_id = %s AND symbol = %s",
                           (sid, symbol)).fetchone()
    if not row:
        abort(404, description="no report for this stock in this study")
    return jsonify(row[0])


@bp.get("/studies/<int:sid>/trades")
def get_trades(sid: int):
    symbol = request.args.get("symbol") or abort(400, description="symbol is required")
    setup = request.args.get("setup", "breakout")
    period = request.args.get("period")
    limit = max(1, min(1000, int(request.args.get("limit", 200))))
    offset = max(0, int(request.args.get("offset", 0)))
    where, params = ["study_id = %s", "symbol = %s", "setup = %s"], [sid, symbol, setup]
    if period in ("optimisation", "verification"):
        where.append("period = %s")
        params.append(period)
    clause = " AND ".join(where)
    with pg.connect() as conn:
        total = conn.execute(f"SELECT count(*) FROM orb2_trades WHERE {clause}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT day, period, side, entry_time, exit_time, entry, stop, target, exit, reason, partial, pts, r,"
            f" mfe, mae, regime, source, contract FROM orb2_trades WHERE {clause} ORDER BY day, entry_time"
            f" LIMIT %s OFFSET %s",
            [*params, limit, offset]).fetchall()
        curve = conn.execute(
            f"SELECT day, period, sum(pts), count(*) FROM orb2_trades WHERE study_id = %s AND symbol = %s AND setup = %s"
            f" GROUP BY 1, 2 ORDER BY 1", [sid, symbol, setup]).fetchall()
    keys = ("day", "period", "side", "entry_time", "exit_time", "entry", "stop", "target", "exit", "reason", "partial",
            "pts", "r", "mfe", "mae", "regime", "source", "contract")
    cum, eq = 0.0, []
    for d, per, pts, n in curve:
        cum += float(pts)
        eq.append([d.isoformat(), round(float(pts), 2), round(cum, 2), int(n), per])
    return jsonify(total=total, rows=[{k: _iso(v) for k, v in zip(keys, r)} for r in rows], equity=eq)


@bp.post("/studies/<int:sid>/cancel")
def cancel_study(sid: int):
    _mgr().cancel(sid)
    return jsonify(ok=True)


@bp.delete("/studies/<int:sid>")
def delete_study(sid: int):
    if manager and manager.active == sid:
        abort(409, description="cancel the study before deleting it")
    with pg.connect() as conn:
        n = conn.execute("DELETE FROM orb2_studies WHERE id = %s", (sid,)).rowcount
        conn.commit()
    import shutil
    from ..backtest.orb2.study import RECORD_DIR
    shutil.rmtree(RECORD_DIR / f"study_{sid}", ignore_errors=True)
    return jsonify(deleted=n)
