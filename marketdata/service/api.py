"""JSON API consumed by the Next.js UI (proxied from :3000/api/* to here). Binds to 127.0.0.1."""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import datetime, time as dtime

import psycopg
import redis
from flask import Flask, abort, jsonify, request

from .. import instruments as instr
from .. import redis_keys as K
from .. import subscriptions as subs
from ..auth import token_info
from ..config import IST, LOG_DIR, POSTGRES_DSN, REDIS_URL, REPORT_DIR
from ..db import postgres as pg
from .. import credentials
from . import options_api, orb2_api, swing_api
from .engine import Engine

log = logging.getLogger(__name__)

UI_HEADER = "X-Requested-With"
UI_HEADER_VALUE = "marketdata-ui"
_SYMBOL_RE = re.compile(r"^[A-Z]+:[A-Za-z0-9&_\-.]+$")

app = Flask(__name__)
app.register_blueprint(orb2_api.bp)
app.register_blueprint(swing_api.bp)
app.register_blueprint(options_api.bp)
engine: Engine | None = None
_cache: dict[str, tuple[float, object]] = {}
_cache_lock = threading.Lock()


def _cached(key: str, ttl: float, fn):
    with _cache_lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
    value = fn()
    with _cache_lock:
        _cache[key] = (time.time(), value)
    return value


def _invalidate(*keys: str) -> None:
    with _cache_lock:
        for k in keys:
            _cache.pop(k, None)


def _redis() -> redis.Redis:
    return redis.Redis.from_url(REDIS_URL, decode_responses=True, socket_connect_timeout=2, socket_timeout=3)


def _body() -> dict:
    return request.get_json(silent=True) or {}


def _symbols(value) -> list[str]:
    if not isinstance(value, list):
        return []
    out = [str(s).strip() for s in value if str(s).strip()]
    bad = [s for s in out if not _SYMBOL_RE.fullmatch(s)]
    if bad:
        abort(400, description=f"Invalid symbols: {bad[:5]}")
    return out


def _iso(v):
    return v.astimezone(IST).isoformat(timespec="seconds") if isinstance(v, datetime) else v


# --------------------------------------------------------------- guards

@app.before_request
def _guard():
    host = (request.host or "").rsplit(":", 1)[0].strip("[]")
    if host not in ("127.0.0.1", "localhost", "::1"):
        abort(403)   # DNS-rebinding protection: only reachable as localhost
    if request.method not in ("GET", "HEAD") and request.headers.get(UI_HEADER) != UI_HEADER_VALUE:
        abort(403)   # cross-site form posts cannot set custom headers


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(409)
@app.errorhandler(503)
def _http_error(exc):
    return jsonify(error=getattr(exc, "description", str(exc))), exc.code


@app.errorhandler(psycopg.OperationalError)
def _db_down(exc):
    return jsonify(error=f"Postgres unavailable: {str(exc).strip().splitlines()[0][:200]}"), 503


# --------------------------------------------------------------- status

def _services() -> dict:
    out = {}
    try:
        with psycopg.connect(POSTGRES_DSN, connect_timeout=3) as conn:
            conn.execute("SELECT 1")
        out["postgres"] = {"ok": True}
    except Exception as exc:
        out["postgres"] = {"ok": False, "error": str(exc).strip().splitlines()[0][:200]}
    try:
        _redis().ping()
        out["redis"] = {"ok": True}
    except Exception as exc:
        out["redis"] = {"ok": False, "error": str(exc)[:200]}
    return out


@app.get("/api/status")
def status():
    now = datetime.now(IST)
    services = _cached("services", 5, _services)
    eng = {}
    if services["postgres"]["ok"]:
        try:
            eng = engine.status()
        except Exception as exc:
            eng = {"error": str(exc)[:200]}
    return jsonify(
        now=now.isoformat(timespec="seconds"),
        market={"open": now.weekday() < 5 and dtime(9, 15) <= now.time() < dtime(15, 30)},
        login=token_info(),
        services=services,
        **eng,
    )


# --------------------------------------------------------------- instruments

@app.get("/api/instruments/summary")
def instruments_summary():
    with pg.connect() as conn:
        return jsonify(_cached("instr_summary", 10, lambda: instr.summary(conn)))


@app.get("/api/instruments")
def instruments_list():
    q = (request.args.get("q") or "").strip()[:50]
    cats = [c for c in (request.args.get("category") or "").split(",") if c in instr.CATEGORIES]
    subscribed = request.args.get("subscribed", "all")
    index = (request.args.get("index") or "").strip()[:50] or None
    limit = max(1, min(500, int(request.args.get("limit", 100))))
    offset = max(0, int(request.args.get("offset", 0)))
    with pg.connect() as conn:
        total, rows = instr.search(conn, q, cats or None, subscribed, limit, offset, index)
    return jsonify(total=total, rows=rows)


@app.get("/api/instruments/indices")
def instruments_indices():
    """Index lists (NIFTY 50, ...) for one-click selection on the Select stocks page."""
    with pg.connect() as conn:
        return jsonify(rows=instr.index_counts(conn))


@app.post("/api/instruments/match")
def instruments_match():
    """All symbols for the current filter, used by 'select all N matching'."""
    b = _body()
    cats = [c for c in (b.get("category") or []) if c in instr.CATEGORIES]
    index = str(b.get("index") or "").strip()[:50] or None
    with pg.connect() as conn:
        symbols = instr.matching_symbols(conn, str(b.get("q") or "")[:50], cats or None, index=index)
    return jsonify(symbols=symbols)


@app.post("/api/instruments/sync")
def instruments_sync():
    engine.enqueue("sync")
    _invalidate("instr_summary")
    return jsonify(ok=True)


# --------------------------------------------------------------- subscriptions

@app.get("/api/subscriptions")
def subscriptions_list():
    def load():
        with pg.connect() as conn:
            rows = subs.details(conn)
        for r in rows:
            for k in ("added_at", "backfilled_at"):
                r[k] = _iso(r[k])
        return rows
    rows = _cached("subs", 3, load)
    quotes = _quotes([r["symbol"] for r in rows])
    return jsonify(rows=[{**r, "quote": quotes.get(r["symbol"])} for r in rows])


@app.post("/api/subscriptions")
def subscriptions_change():
    b = _body()
    add, remove = _symbols(b.get("add", [])), _symbols(b.get("remove", []))
    if not add and not remove:
        abort(400, description="Nothing to change")
    if len(add) > 5000:
        abort(400, description="At most 5000 symbols per request")
    res = engine.change_subscriptions(add, remove)
    _invalidate("subs", "instr_summary")
    return jsonify(res)


@app.post("/api/subscriptions/backfill")
def subscriptions_backfill():
    b = _body()
    symbols = _symbols(b["symbols"]) if b.get("symbols") else None
    scope = b.get("scope") or "all"
    if scope not in subs.BACKFILL_SCOPES:
        abort(400, description=f"scope must be one of {subs.BACKFILL_SCOPES}")
    n = engine.request_backfill(symbols, bool(b.get("full")), scope)
    _invalidate("subs")
    return jsonify(queued=n)


# --------------------------------------------------------------- stream / market

def _quotes(symbols: list[str]) -> dict[str, dict]:
    if not symbols:
        return {}
    try:
        r = _redis()
        aliases = r.hgetall(K.ALIASES)        # continuous commodity series: ticks come from the contract it follows
        pipe = r.pipeline(transaction=False)
        for s in symbols:
            pipe.hgetall(K.last_tick(aliases.get(s, s)))
            pipe.hgetall(K.candle_current(aliases.get(s, s)))
        res = pipe.execute()
    except redis.RedisError:
        return {}
    out = {}
    for i, s in enumerate(symbols):
        t, c = res[2 * i], res[2 * i + 1]
        if t:
            out[s] = {
                "contract": aliases.get(s),
                "ltp": _num(t.get("ltp")), "ch": _num(t.get("ch")), "chp": _num(t.get("chp")),
                "open": _num(t.get("open_price")), "high": _num(t.get("high_price")),
                "low": _num(t.get("low_price")), "prev_close": _num(t.get("prev_close_price")),
                "volume": _num(t.get("vol_traded_today")),
                "ltt": _num(t.get("last_traded_time") or t.get("exch_feed_time")),
                "candle": {k: _num(v) for k, v in c.items()} if c else None,
            }
    return out


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


@app.put("/api/stream/mode")
def stream_mode():
    try:
        engine.set_stream_mode(str(_body().get("mode", "")))
    except ValueError as exc:
        abort(400, description=str(exc))
    return jsonify(ok=True)


# --------------------------------------------------------------- tasks

@app.post("/api/login")
def login():
    engine.enqueue("login", force=bool(_body().get("force")))
    return jsonify(ok=True)


@app.post("/api/verify")
def run_verify():
    b = _body()
    engine.enqueue("verify", spot_check=max(0, min(20, int(b.get("spot_check", 2)))), no_api=bool(b.get("no_api")))
    return jsonify(ok=True)


@app.get("/api/report")
def report():
    files = sorted(REPORT_DIR.glob("verify_*.json"))
    if not files:
        return jsonify(report=None)
    data = json.loads(files[-1].read_text(encoding="utf-8"))
    return jsonify(report={
        "generated": datetime.fromtimestamp(files[-1].stat().st_mtime, IST).isoformat(timespec="seconds"),
        "counts": {s: sum(1 for r in data if r["status"] == s) for s in ("ok", "warn", "fail")},
        "series": len(data),
        "issues": [
            {"symbol": r["symbol"], "resolution": r["resolution"], "check": c["name"],
             "status": c["status"], "detail": c["detail"], "samples": c["samples"][:5]}
            for r in data for c in r["checks"] if c["status"] != "ok"
        ],
    })


@app.get("/api/logs")
def logs():
    lines = max(10, min(2000, int(request.args.get("lines", 300))))
    path = LOG_DIR / "service.log"
    if not path.exists():
        return jsonify(log="")
    with open(path, "rb") as f:
        f.seek(0, 2)
        f.seek(max(0, f.tell() - 300_000))
        text = f.read().decode("utf-8", errors="replace")
    return jsonify(log="\n".join(text.splitlines()[-lines:]))


# --------------------------------------------------------------- settings

@app.get("/api/config/credentials")
def get_credentials():
    return jsonify(fields=credentials.read_masked())


@app.put("/api/config/credentials")
def put_credentials():
    updates = {k: str(v).strip() for k, v in _body().items() if str(v or "").strip()}
    if not updates:
        abort(400, description="Nothing to update")
    if errors := credentials.validate(updates):
        return jsonify(error="; ".join(errors)), 400
    credentials.save(updates)
    return jsonify(ok=True, fields=credentials.read_masked())


# --------------------------------------------------------------- server

def serve(host: str = "127.0.0.1", port: int = 8000) -> None:
    global engine
    from waitress import serve as waitress_serve

    from ..backtest.orb2.study import StudyManager

    engine = Engine()
    engine.start()
    StudyManager.recover()
    orb2_api.manager = StudyManager()
    log.info("API listening on http://%s:%d (UI: http://localhost:3000)", host, port)
    try:
        waitress_serve(app, host=host, port=port, threads=8, ident="marketdata")
    finally:
        orb2_api.manager.shutdown()
        engine.shutdown()
