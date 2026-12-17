"""Options Lab endpoints (/api/options/*). Long jobs (audit, downloads, research) run one at a time in a background
thread; the UI polls /api/options/job (with progress)."""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from ..db import postgres as pg
from .swing_api import Jobs

bp = Blueprint("options", __name__, url_prefix="/api/options")
jobs = Jobs()


def _err(msg: str, code: int = 400):
    return jsonify(error=msg), code


def _progress(n: int, total: int, msg: str) -> None:
    job = jobs.current
    if job is not None:
        job["progress"] = {"n": n, "total": total, "msg": msg}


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
    from ..options import audit, bhav, chain, costs, research, signals
    from ..options.simulate import SimSpec
    with pg.connect() as conn:
        cov = bhav.coverage(conn)
        sn = conn.execute("SELECT count(DISTINCT snap_ts), max(snap_ts)::text FROM opt_chain_snapshots").fetchone()
        sec = conn.execute("SELECT count(*) FROM opt_sectors").fetchone()[0]
        a = audit.latest(conn)
        board = research.leaderboard(conn) if cov["days"] else []
        n_exp = conn.execute("SELECT count(*) FROM opt_experiments").fetchone()[0]
        spreads = chain.spread_stats(conn)
    return jsonify(
        options=cov, chain={"snapshots": sn[0], "last": sn[1], "spreads": spreads}, sectors=sec,
        audit_at=a["generated_at"] if a else None, periods=research.PERIODS, experiments=n_exp,
        strategies=[{"key": k, "name": signals.STRATEGY_NAMES[k], "defaults": signals.DEFAULT_PARAMS[k],
                     "search": research.SEARCH[k]} for k in signals.STRATEGIES],
        common_search=research.COMMON_SEARCH, common_defaults=signals.DEFAULT_PARAMS["common"],
        sim_defaults=SimSpec().as_dict(),
        costs={"defaults": costs.OptionCosts().as_dict(), "schedule": costs.schedule()},
        rules={"min_gain": research.MIN_GAIN, "min_trades": research.MIN_TRADES, "t_min": research.T_MIN},
        leaderboard=board, job=jobs.current)


@bp.get("/audit")
def audit_latest():
    from ..options import audit
    with pg.connect() as conn:
        return jsonify(audit.latest(conn) or {})


@bp.post("/audit")
def audit_run():
    probe = (request.get_json(silent=True) or {}).get("probe", True)

    def fn():
        from ..options import audit
        rep = audit.run(probe=bool(probe))
        return {"generated_at": rep["generated_at"]}
    return _start("audit", "", fn)


@bp.post("/download")
def download():
    from datetime import date
    body = request.get_json(silent=True) or {}
    try:
        start = date.fromisoformat(body["start"]) if body.get("start") else None
    except ValueError:
        return _err("start must be YYYY-MM-DD")

    def fn():
        from ..options import bhav
        return bhav.download(start or bhav.DEFAULT_START, progress=_progress)
    return _start("download", str(start or "2020-01-01"), fn)


@bp.get("/fyers-checks")
def fyers_checks():
    from ..options import fyers_fno
    cc = fyers_fno.latest("crosscheck")
    if cc:
        cc = {k: v for k, v in cc.items() if k != "per_contract"}
    return jsonify(crosscheck=cc, execution=fyers_fno.latest("execution"))


@bp.post("/fyers-checks")
def fyers_checks_run():
    """{"kind": "crosscheck", "n": 140} or {"kind": "execution", "ids": [...]} (default: the final experiments)."""
    body = request.get_json(silent=True) or {}
    kind = body.get("kind")
    if kind not in ("crosscheck", "execution"):
        return _err("kind must be crosscheck or execution")

    def fn():
        from ..options import fyers_fno
        if kind == "crosscheck":
            r = fyers_fno.crosscheck(int(body.get("n") or 140), progress=_progress)
            return {"id": r["id"], "ohlc_match_pct": r["ohlc_match_pct"]}
        ids = body.get("ids")
        if not ids:
            with pg.connect() as conn:
                ids = [x[0] for x in conn.execute(
                    "SELECT id FROM opt_experiments WHERE decision = 'final' ORDER BY id").fetchall()]
        r = fyers_fno.execution_check(list(ids), progress=_progress)
        return {"id": r["id"], "trades": r["trades"], "priced": r["priced_from_fyers"]}
    return _start(f"fyers_{kind}", kind, fn)


@bp.post("/chain")
def chain_snapshot():
    def fn():
        from ..options import chain
        r = chain.snapshot(progress=_progress)
        return {k: v for k, v in r.items() if k != "failed"} | {"failed": len(r["failed"])}
    return _start("chain", "", fn)


@bp.post("/sectors")
def sectors():
    def fn():
        from ..options import chain
        return chain.sync_sectors()
    return _start("sectors", "", fn)


@bp.post("/research")
def research_run():
    from ..options import signals
    body = request.get_json(silent=True) or {}
    strategy = body.get("strategy", "all")
    phase = body.get("phase", "search")
    budget = int(body.get("budget", 60))
    if strategy != "all" and strategy not in signals.STRATEGIES:
        return _err("unknown strategy")
    if phase not in ("baseline", "search"):
        return _err("phase must be baseline or search")
    if not 1 <= budget <= 400:
        return _err("budget must be 1..400")
    names = list(signals.STRATEGIES) if strategy == "all" else [strategy]

    def fn():
        from ..options import research
        ctx = research.Context()
        out = {}
        for s in names:
            if phase == "baseline":
                out[s] = research.baseline(ctx, s)["id"]
            else:
                out[s] = research.search(ctx, s, budget, _progress)
        return out
    return _start(phase, strategy, fn)


@bp.post("/walkforward")
def walkforward():
    from ..options import signals
    strategy = (request.get_json(silent=True) or {}).get("strategy", "all")
    names = list(signals.STRATEGIES) if strategy == "all" else [strategy]

    def fn():
        from ..options import research
        out = {}
        for s in names:
            try:
                r = research.walk_forward(s)
                out[s] = {k: r[k] for k in ("oos_trades", "oos_avg_ret_pct", "oos_t", "positive_windows", "n_windows")}
            except RuntimeError as exc:
                out[s] = str(exc)
        return out
    return _start("walkforward", strategy, fn)


@bp.get("/leaderboard")
def leaderboard():
    from ..options import research
    with pg.connect() as conn:
        return jsonify(rows=research.leaderboard(conn))


@bp.get("/experiments")
def experiments():
    from ..options import research
    with pg.connect() as conn:
        return jsonify(rows=research.listing(conn, request.args.get("strategy") or None))


@bp.get("/experiments/<exp_id>")
def experiment(exp_id: str):
    from ..options import research
    with pg.connect() as conn:
        try:
            return jsonify(research.detail(conn, exp_id))
        except KeyError:
            return _err("unknown experiment", 404)


@bp.get("/experiments/<exp_id>/trades")
def experiment_trades(exp_id: str):
    from ..options import research
    period = request.args.get("period", "train")
    if period not in ("train", "validation", "test", "holdout"):
        return _err("unknown period")
    with pg.connect() as conn:
        return jsonify(rows=research.trades(conn, exp_id, period))


@bp.post("/experiments/<exp_id>/score")
def experiment_score(exp_id: str):
    body = request.get_json(silent=True) or {}
    period = body.get("period")
    if period not in ("test", "holdout"):
        return _err("period must be test or holdout")
    if not body.get("confirm"):
        return _err(f"the {period} period is scored once per experiment: send confirm: true")

    def fn():
        from ..options import research
        return research.score_period(research.Context(), exp_id, period)
    return _start(f"score {period}", exp_id, fn)
