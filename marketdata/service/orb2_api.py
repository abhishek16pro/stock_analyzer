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
from ..backtest.orb2 import costs as cst
from ..backtest.orb2 import optimize as op
from ..backtest.orb2 import sector as sec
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
    Body: {symbol, orb: {...settings}, start?: "YYYY-MM-DD", end?: "YYYY-MM-DD", risk_amount?}."""
    b = request.get_json(silent=True) or {}
    symbol = b.get("symbol")
    if not isinstance(symbol, str) or not symbol:
        abort(400, description="pick a stock")
    configs = {}
    try:
        for setup in manual.FIELDS:
            if isinstance(b.get(setup), dict):
                configs[setup] = manual.clean(setup, b[setup], session_for(symbol))
        if not configs:
            raise ValueError("no settings given")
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
    setup = request.args.get("setup", "orb")
    period = request.args.get("period")
    limit = max(1, min(1000, int(request.args.get("limit", 200))))
    offset = max(0, int(request.args.get("offset", 0)))
    where, params = ["study_id = %s", "symbol = %s", "setup = %s"], [sid, symbol, setup]
    if period in ("optimisation", "verification"):
        where.append("period = %s")
        params.append(period)
    kind = request.args.get("kind")                  # breakout / reversal trades only (ORB strategy)
    curve_where, curve_params = ["study_id = %s", "symbol = %s", "setup = %s"], [sid, symbol, setup]
    if kind in ("breakout", "reversal"):
        where.append("source = %s")
        params.append(kind)
        curve_where.append("source = %s")
        curve_params.append(kind)
    clause = " AND ".join(where)
    with pg.connect() as conn:
        total = conn.execute(f"SELECT count(*) FROM orb2_trades WHERE {clause}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT day, period, side, entry_time, exit_time, entry, stop, target, exit, reason, partial, pts, r,"
            f" mfe, mae, regime, source, contract FROM orb2_trades WHERE {clause} ORDER BY day, entry_time"
            f" LIMIT %s OFFSET %s",
            [*params, limit, offset]).fetchall()
        curve = conn.execute(
            f"SELECT day, period, sum(pts), count(*) FROM orb2_trades WHERE {' AND '.join(curve_where)}"
            f" GROUP BY 1, 2 ORDER BY 1", curve_params).fetchall()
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


# ------------------------------------------------------------------ sectors (user-defined stock groups)

def _sector_row(r) -> dict:
    return {"id": r[0], "name": r[1], "symbols": list(r[2] or []), "created_at": _iso(r[3]), "updated_at": _iso(r[4])}


def _sector_input(b: dict, conn) -> tuple[str, list[str]]:
    name = str(b.get("name") or "").strip()[:80]
    if not name:
        raise ValueError("give the sector a name")
    syms = b.get("symbols")
    if not isinstance(syms, list) or not all(isinstance(x, str) for x in syms):
        raise ValueError("symbols must be a list")
    syms = list(dict.fromkeys(x.strip() for x in syms if x.strip()))
    if len(syms) > 60:
        raise ValueError("at most 60 stocks per sector")
    if syms:
        known = {r[0]: r[1] for r in conn.execute(
            "SELECT symbol, exchange FROM instruments WHERE symbol = ANY(%s)", (syms,)).fetchall()}
        unknown = [x for x in syms if x not in known]
        if unknown:
            raise ValueError("unknown symbols: " + ", ".join(unknown))
        if len({known[x] or session_for(x).name for x in syms}) > 1:
            raise ValueError("a sector cannot mix NSE stocks and MCX commodities (different trading hours)")
    return name, syms


@bp.get("/sectors")
def list_sectors():
    with pg.connect() as conn:
        rows = conn.execute("SELECT id, name, symbols, created_at, updated_at FROM sectors ORDER BY name").fetchall()
    return jsonify(rows=[_sector_row(r) for r in rows])


@bp.post("/sectors")
def create_sector():
    b = request.get_json(silent=True) or {}
    with pg.connect() as conn:
        try:
            name, syms = _sector_input(b, conn)
        except ValueError as exc:
            abort(400, description=str(exc))
        if conn.execute("SELECT 1 FROM sectors WHERE lower(name) = lower(%s)", (name,)).fetchone():
            abort(409, description=f"a sector named {name!r} already exists")
        r = conn.execute("INSERT INTO sectors (name, symbols) VALUES (%s, %s)"
                         " RETURNING id, name, symbols, created_at, updated_at", (name, syms)).fetchone()
        conn.commit()
    return jsonify(_sector_row(r))


@bp.put("/sectors/<int:sector_id>")
def update_sector(sector_id: int):
    b = request.get_json(silent=True) or {}
    with pg.connect() as conn:
        try:
            name, syms = _sector_input(b, conn)
        except ValueError as exc:
            abort(400, description=str(exc))
        if conn.execute("SELECT 1 FROM sectors WHERE lower(name) = lower(%s) AND id <> %s", (name, sector_id)).fetchone():
            abort(409, description=f"a sector named {name!r} already exists")
        r = conn.execute("UPDATE sectors SET name = %s, symbols = %s, updated_at = now() WHERE id = %s"
                         " RETURNING id, name, symbols, created_at, updated_at", (name, syms, sector_id)).fetchone()
        conn.commit()
    if not r:
        abort(404, description="sector not found")
    return jsonify(_sector_row(r))


@bp.delete("/sectors/<int:sector_id>")
def delete_sector(sector_id: int):
    """Deletes the sector only; its finished studies stay (they keep the sector's name)."""
    with pg.connect() as conn:
        n = conn.execute("DELETE FROM sectors WHERE id = %s", (sector_id,)).rowcount
        conn.commit()
    return jsonify(deleted=n)


@bp.post("/costs")
def cost_preview():
    """Round-trip cost of one trade for the given cost settings. Body: {exchange?, capital?, brokerage_per_order?,
    brokerage_pct?, slippage_pct?}."""
    b = request.get_json(silent=True) or {}
    try:
        c = cst.clean(b)
    except ValueError as exc:
        abort(400, description=str(exc))
    return jsonify(settings=c, NSE=cst.breakdown(c, "NSE"), MCX=cst.breakdown(c, "MCX"), defaults=cst.DEFAULTS)


# ------------------------------------------------------------------ sector studies

@bp.post("/sector-studies")
def create_sector_study():
    """Optimise every stock of a sector and test each stock's settings on all the others.
    Body: {sector_id, verify_months?, costs?: {capital, brokerage_per_order, brokerage_pct, slippage_pct}}."""
    b = request.get_json(silent=True) or {}
    try:
        verify_months = int(b.get("verify_months") or op.SETTINGS["verify_months"])
        if not 1 <= verify_months <= 12:
            raise ValueError("verify_months must be between 1 and 12")
        c = cst.clean(b.get("costs") or {})
    except (TypeError, ValueError) as exc:
        abort(400, description=str(exc))
    with pg.connect() as conn:
        row = conn.execute("SELECT id, name, symbols FROM sectors WHERE id = %s", (b.get("sector_id"),)).fetchone()
        if not row:
            abort(404, description="sector not found")
        sector_id, name, symbols = row[0], row[1], list(row[2] or [])
        if len(symbols) < 2:
            abort(400, description="add at least 2 stocks to the sector")
        try:
            dates = sec.common_window(conn, symbols, verify_months)
        except ValueError as exc:
            abort(400, description=str(exc))
    mgr = _mgr()
    if mgr.active is not None:
        abort(409, description=f"Study #{mgr.active} is still running; wait for it or cancel it.")
    exchange = session_for(symbols[0]).name
    breakdown = cst.breakdown(c, exchange)
    settings = {"verify_months": verify_months, "cost_pct": breakdown["round_trip_pct"],
                "window": {k: dates[k] for k in ("start", "end", "verify_start")},
                "costs": c, "sector": {"id": sector_id, "name": name, "symbols": symbols}}
    sid = mgr.submit(symbols, name=f"Sector: {name}", settings=settings,
                     sector={"id": sector_id, "name": name, "dates": dates, "costs": {**c, "breakdown": breakdown}})
    return jsonify(id=sid, symbols=len(symbols), dates=dates, cost=breakdown)


@bp.get("/sector-studies")
def list_sector_studies():
    with pg.connect() as conn:
        rows = conn.execute(
            "SELECT s.id, x.sector_name, x.sector_id, s.created_at, s.finished_at, s.status, s.symbols, s.progress,"
            " s.error, x.dates, x.costs->'breakdown'->'round_trip_pct', x.ranking IS NOT NULL"
            " FROM orb2_sector_studies x JOIN orb2_studies s ON s.id = x.study_id ORDER BY s.id DESC LIMIT 100").fetchall()
    keys = ("id", "sector", "sector_id", "created_at", "finished_at", "status", "symbols", "progress", "error",
            "dates", "cost_pct", "ranked")
    return jsonify(rows=[{k: _iso(v) for k, v in zip(keys, r)} for r in rows])


@bp.get("/sector-studies/<int:sid>")
def get_sector_study(sid: int):
    """Everything the sector report needs: ranking, the stock x stock results of every configuration, each
    configuration in words and each stock's own optimisation summary."""
    with pg.connect() as conn:
        row = conn.execute(
            "SELECT s.id, x.sector_name, x.sector_id, s.created_at, s.finished_at, s.status, s.symbols, s.progress,"
            " s.error, x.dates, x.costs, x.ranking, s.settings, s.code_version"
            " FROM orb2_sector_studies x JOIN orb2_studies s ON s.id = x.study_id WHERE s.id = %s", (sid,)).fetchone()
        if not row:
            abort(404, description="sector study not found")
        results = conn.execute("SELECT primary_symbol, configs, validation FROM orb2_sector_results"
                               " WHERE study_id = %s", (sid,)).fetchall()
        reps = conn.execute(
            "SELECT r.symbol, r.status, (SELECT jsonb_object_agg(k, v->'parameters')"
            " FROM jsonb_each(r.report->'setups') AS e(k, v)), r.summary, r.report->>'error'"
            " FROM orb2_reports r WHERE r.study_id = %s", (sid,)).fetchall()
        names = dict(conn.execute("SELECT symbol, ticker FROM instruments WHERE symbol = ANY(%s)", (row[6],)).fetchall())
    keys = ("id", "sector", "sector_id", "created_at", "finished_at", "status", "symbols", "progress", "error",
            "dates", "costs", "ranking", "settings", "code_version")
    out = {k: _iso(v) for k, v in zip(keys, row)}
    out["settings"] = {k: v for k, v in (out["settings"] or {}).items() if k in ("verify_months", "wf_folds", "min_trades")}
    out["tickers"] = {s: names.get(s) or s.split(":")[-1] for s in out["symbols"]}
    out["results"] = {p: {"configs": c, "validation": v} for p, c, v in results}
    out["primaries"] = {s: {"status": st, "parameters": pm or {}, "summary": sm, "error": err}
                        for s, st, pm, sm, err in reps}
    if out["ranking"] is None and out["results"]:      # still running / cancelled: rank what is there
        out["ranking"] = op_clean(sec.rank({p: {"validation": r["validation"]} for p, r in out["results"].items()},
                                           out["symbols"]))
        out["ranking_partial"] = True
    out["rules"] = {"min_trades": sec.MIN_TRADES,
                    "ratings": [{"name": n, "profitable_share": a, "verification_share": v, "median_positive": m}
                                for n, a, v, m in sec.RATINGS]}
    return jsonify(out)


@bp.post("/sector-studies/<int:sid>/backtest")
def sector_backtest(sid: int):
    """One stock run with one stock's frozen configuration of a sector study, in full detail (trades, months,
    equity), over the study's common window and with its costs. Body: {primary, symbol}."""
    b = request.get_json(silent=True) or {}
    with pg.connect() as conn:
        row = conn.execute("SELECT x.dates, x.costs FROM orb2_sector_studies x WHERE x.study_id = %s",
                           (sid,)).fetchone()
        if not row:
            abort(404, description="sector study not found")
        res = conn.execute("SELECT configs FROM orb2_sector_results WHERE study_id = %s AND primary_symbol = %s",
                           (sid, b.get("primary"))).fetchone()
    if not res or not res[0]:
        abort(404, description="no optimised settings for this stock in this study")
    dates, costs = row
    symbol = b.get("symbol")
    if not isinstance(symbol, str) or not symbol:
        abort(400, description="symbol is required")
    try:
        out = manual.run(symbol, res[0], op.SETTINGS["risk_amount"], date.fromisoformat(dates["start"]),
                         date.fromisoformat(dates["end"]), cost_pct=costs["breakdown"]["round_trip_pct"],
                         capital=costs["capital"], split=date.fromisoformat(dates["verify_start"]))
    except ValueError as exc:
        abort(400, description=str(exc))
    out["verify_start"] = dates["verify_start"]
    out["primary"] = b.get("primary")
    return jsonify(op_clean(out))

