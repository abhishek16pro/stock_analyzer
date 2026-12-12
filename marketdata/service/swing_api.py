"""Swing Lab endpoints (/api/swing/*). Long jobs (quality report, data top-up, experiment runs, holdout scoring)
run one at a time in a background thread; the UI polls /api/swing/job.
"""
from __future__ import annotations

import logging
import threading
import time
import traceback
from datetime import datetime

from flask import Blueprint, jsonify, request

from ..config import IST
from ..db import postgres as pg

log = logging.getLogger(__name__)
bp = Blueprint("swing", __name__, url_prefix="/api/swing")


class Jobs:
    def __init__(self):
        self.lock = threading.Lock()
        self.current: dict | None = None
        self.last: dict | None = None

    def start(self, kind: str, target: str, fn) -> dict:
        with self.lock:
            if self.current:
                raise RuntimeError(f"busy: {self.current['kind']} {self.current['target']}".strip())
            self.current = {"kind": kind, "target": target, "started_at": datetime.now(IST).isoformat(timespec="seconds")}
        threading.Thread(target=self._run, args=(fn,), daemon=True, name=f"swing-{kind}").start()
        return self.current

    def _run(self, fn) -> None:
        t0 = time.time()
        job = self.current
        try:
            result = fn()
            job.update(ok=True, result=result)
        except Exception as exc:
            log.error("Swing job %s failed: %s", job["kind"], traceback.format_exc())
            job.update(ok=False, error=f"{type(exc).__name__}: {exc}")
        job.update(finished_at=datetime.now(IST).isoformat(timespec="seconds"), duration_sec=round(time.time() - t0, 1))
        with self.lock:
            self.last, self.current = job, None


jobs = Jobs()


def _err(msg: str, code: int = 400):
    return jsonify(error=msg), code


def _start(kind: str, target: str, fn):
    try:
        return jsonify(job=jobs.start(kind, target, fn))
    except RuntimeError as exc:
        return _err(str(exc), 409)


@bp.get("/job")
def job():
    return jsonify(current=jobs.current, last=jobs.last)


@bp.get("/overview")
def overview():
    from ..swing import costs, quality, registry, templates, universe
    with pg.connect() as conn:
        n = len(universe.stocks(conn))
        cov = conn.execute("SELECT count(DISTINCT symbol), min(ts)::date, max(ts)::date FROM candles"
                           " WHERE resolution = 'D' AND symbol IN (SELECT symbol FROM fo_universe WHERE active)"
                           ).fetchone()
    q = quality.latest()
    return jsonify(
        universe=n, daily={"stocks": cov[0], "first": str(cov[1]) if cov[1] else None, "last": str(cov[2]) if cov[2] else None},
        quality={k: q[k] for k in ("status", "generated_at", "calendar", "stocks_with_data", "warn_count", "fail",
                                   "bad_ohlc_share_pct", "stocks_by_start_year")} if q else None,
        periods=registry.DEFAULT_PERIODS, criteria=registry.DEFAULT_CRITERIA,
        templates=[{"key": k, "name": v["name"], "hypothesis": v["hypothesis"]} for k, v in templates.BASELINES.items()],
        costs={v: costs.CostModel(vehicle=v).round_trip_pct() for v in ("futures", "cash")},
        job=jobs.current)


@bp.get("/quality")
def quality_report():
    from ..swing import quality
    q = quality.latest()
    return jsonify(q or {"status": None})


@bp.post("/quality")
def quality_run():
    def fn():
        from ..swing import panel, quality
        rep = quality.report(panel.load())
        quality.save(rep)
        return {"status": rep["status"]}
    return _start("quality", "", fn)


@bp.post("/topup")
def topup():
    def fn():
        from ..swing import download
        r = download.topup()
        return {"symbols": r["symbols"], "readjusted": r["readjusted"], "errors": len(r["errors"])}
    return _start("topup", "", fn)


@bp.get("/experiments")
def experiments():
    from ..swing import registry
    return jsonify(rows=registry.listing())


@bp.post("/experiments")
def register():
    from ..swing import registry, templates
    body = request.get_json(silent=True) or {}
    if body.get("template"):
        spec = templates.BASELINES.get(body["template"])
        if not spec:
            return _err("unknown template")
    else:
        spec = body.get("spec")
        if not isinstance(spec, dict):
            return _err("send {template} or {spec}")
    try:
        return jsonify(registry.register(spec))
    except (ValueError, RuntimeError) as exc:
        return _err(str(exc))


@bp.get("/experiments/<exp_id>")
def experiment(exp_id: str):
    from ..swing import registry
    try:
        return jsonify(registry.detail(exp_id))
    except KeyError:
        return _err("unknown experiment", 404)


@bp.get("/experiments/<exp_id>/trades")
def experiment_trades(exp_id: str):
    from ..swing import registry
    period = request.args.get("period", "research")
    if period not in ("research", "holdout"):
        return _err("period must be research or holdout")
    rows = registry.trades(exp_id, period)
    for r in rows:
        for k in ("signal_day", "entry_day", "exit_day", "expiry"):
            r[k] = str(r[k])
    return jsonify(rows=rows)


@bp.post("/experiments/<exp_id>/run")
def experiment_run(exp_id: str):
    from ..swing import registry
    return _start("run", exp_id, lambda: registry.run(exp_id))


@bp.post("/experiments/<exp_id>/holdout")
def experiment_holdout(exp_id: str):
    from ..swing import registry
    if not (request.get_json(silent=True) or {}).get("confirm"):
        return _err("the holdout is scored once per experiment: send {confirm: true}")
    return _start("holdout", exp_id, lambda: registry.score_holdout(exp_id))


@bp.get("/experiments/<exp_id>/signals")
def experiment_signals(exp_id: str):
    from ..swing import signals
    capital = request.args.get("capital", type=float)
    try:
        return jsonify(signals.next_session(exp_id, capital))
    except KeyError:
        return _err("unknown experiment", 404)
