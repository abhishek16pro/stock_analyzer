"""Command line entry point:  python -m marketdata <command> [options]

  login      automated Fyers login (TOTP), caches today's token
  init-db    create tables (and TimescaleDB hypertable if available)
  backfill   download historical candles into Postgres (incremental)
  verify     data-quality checks on stored candles (+ spot-check vs Fyers API)
  stream     realtime websocket ticks -> Redis
  status     show stored data summary and streamer health
  sync-symbols  download the Fyers symbol master into the instruments table
  serve      always-on collector service + JSON API for the Next.js UI (port 8000)
  backtest   run one ORB backtest on a universe (default NIFTY 50)
  sweep      optimise ORB parameters over a grid, in-sample / out-of-sample
  orb2       ORB v2 study: optimise every stock separately (walk-forward + last-3-month verification)
  swing      Swing Lab: F&O universe, daily data, quality report, pre-registered experiments
  options    Options Lab: option data audit + download, stock-option swing strategy research

The stocks to collect are the active rows of the `subscriptions` table (chosen in the UI).
--symbols overrides that for one-off CLI runs.
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, datetime
from datetime import time as dtime

from .config import IST, ConfigError, load_settings
from .logging_setup import setup_logging

log = logging.getLogger("marketdata")


def pg_connect():
    from .db import postgres as pg
    return pg.connect()


def _csv(value: str | None) -> list[str] | None:
    return [v.strip() for v in value.split(",") if v.strip()] if value else None


def cmd_login(args) -> int:
    from .auth import profile
    p = profile(force_login=args.force)
    data = p.get("data") or {}
    print(f"Logged in as {data.get('name', '?')} ({data.get('fy_id', '?')}). Token cached for today.")
    return 0


def _subscribed(override: str | None) -> list[str]:
    if override:
        return _csv(override)
    from . import subscriptions as subs
    from .db import postgres as pg
    with pg.connect() as conn:
        symbols = subs.active_symbols(conn)
    if not symbols:
        raise ConfigError("No subscribed stocks. Select stocks in the UI (or pass --symbols).")
    return symbols


def cmd_init_db(args) -> int:
    from .db.postgres import init_schema
    init_schema()
    return 0


def cmd_backfill(args) -> int:
    from .historical import backfill
    cfg = load_settings()
    symbols = _subscribed(args.symbols)
    resolutions = dict(cfg.historical_resolutions)
    if args.resolutions:
        resolutions = {r: resolutions.get(r, date(2017, 7, 3)) for r in _csv(args.resolutions)}
    if args.start:
        resolutions = {r: date.fromisoformat(args.start) for r in resolutions}
    result = backfill(symbols, resolutions, full=args.full)
    total = sum(result.written.values())
    print(f"\nBackfill complete: {total:,} new/changed candles across {len(result.written)} series.")
    if result.errors:
        print(f"{len(result.errors)} series failed:")
        for (sym, res), err in result.errors.items():
            print(f"  {sym} [{res}]: {err}")
        return 1
    return 0


def cmd_verify(args) -> int:
    from . import verify
    cfg = load_settings()
    symbols = _subscribed(args.symbols)
    resolutions = _csv(args.resolutions) or list(cfg.historical_resolutions)
    reports = verify.run(cfg, symbols, resolutions, spot_days=args.spot_check, use_api=not args.no_api)
    verify.print_report(reports)
    return 2 if any(r.status == "fail" for r in reports) else 0


def cmd_stream(args) -> int:
    from .realtime import MarketStream
    cfg = load_settings()
    from .commodities import is_virtual, live_contract, root_of
    from .db import postgres as pg
    from datetime import datetime
    symbols = set()
    with pg.connect() as conn:
        for s in _subscribed(args.symbols):
            if not is_virtual(s):
                symbols.add(s)
            elif root_of(s) and (k := live_contract(conn, root_of(s), datetime.now(IST).date())):
                symbols.add(k)                     # continuous series: stream the contract it follows today
    symbols = sorted(symbols)
    stop_at = None if args.stop_at.lower() == "none" else dtime.fromisoformat(args.stop_at)
    MarketStream(cfg.tick_stream_maxlen, cfg.candle_stream_maxlen).run(symbols, stop_at=stop_at)
    return 0


def cmd_status(args) -> int:
    from . import redis_keys as K
    from .db import postgres as pg
    from .realtime import redis_client

    print("== Postgres ==")
    try:
        with pg.connect() as conn:
            rows = conn.execute(
                "SELECT symbol, resolution, count(*), min(ts), max(ts) FROM candles"
                " GROUP BY 1, 2 ORDER BY 1, 2"
            ).fetchall()
        for sym, res, n, lo, hi in rows:
            print(f"  {sym:<24} {res:<4} {n:>10,}  {lo.astimezone(IST):%Y-%m-%d} -> {hi.astimezone(IST):%Y-%m-%d %H:%M}")
        if not rows:
            print("  (no candles yet - run backfill)")
    except Exception as exc:
        print(f"  unavailable: {exc}")

    print("\n== Redis ==")
    try:
        r = redis_client()
        status = r.hgetall(K.STATUS)
        print("  streamer:", status or "(never run)")
        for sym in sorted(r.smembers(K.SYMBOLS))[: args.limit]:
            t = r.hgetall(K.last_tick(sym))
            if t:
                ltt = datetime.fromtimestamp(int(float(t.get("last_traded_time") or t.get("exch_feed_time") or 0)), IST)
                print(f"  {sym:<24} ltp={t.get('ltp'):<10} vol={t.get('vol_traded_today', '-'):<12} at {ltt:%Y-%m-%d %H:%M:%S}")
    except Exception as exc:
        print(f"  unavailable: {exc}")
    return 0


def cmd_sync_symbols(args) -> int:
    from .instruments import sync_all
    res = sync_all()
    print(f"{res['instruments']:,} NSE instruments synced: {res['by_category']}")
    print(f"{res['mcx']:,} MCX futures synced (+ continuous Gold / Silver symbols)" if "mcx" in res
          else f"MCX master not synced: {res.get('mcx_error')}")
    return 0


def cmd_serve(args) -> int:
    from .service.api import serve
    serve(port=args.port)
    return 0


def _bt_common(args):
    from datetime import date
    from .backtest.runner import resolve_symbols
    with pg_connect() as conn:
        syms = resolve_symbols(conn, args.symbols.split(",") if args.symbols else None,
                               None if args.symbols else args.universe)
    d = lambda v: date.fromisoformat(v) if v else None
    params = {}
    for kv in args.param or []:
        k, _, v = kv.partition("=")
        params[k.strip()] = v.strip()
    return syms, d(args.start), d(args.end), params, d


def cmd_backtest(args) -> int:
    import json
    from .backtest.runner import BacktestManager
    syms, start, end, params, _ = _bt_common(args)
    mgr = BacktestManager()
    try:
        run_id = mgr.submit_run(params, syms, start, end, name=args.name, wait=True)
    finally:
        mgr.shutdown()
    with pg_connect() as conn:
        status, err, m = conn.execute("SELECT status, error, metrics FROM backtest_runs WHERE id = %s",
                                      (run_id,)).fetchone()
    if status != "done":
        log.error("run %d failed: %s", run_id, err)
        return 1
    print(f"run {run_id} ({len(syms)} stocks)")
    print(json.dumps(m, indent=1))
    return 0


def cmd_sweep(args) -> int:
    import json
    from pathlib import Path
    from .backtest.runner import PRESET_GRIDS, BacktestManager
    syms, start, end, params, d = _bt_common(args)
    if args.grid in PRESET_GRIDS:
        grid = PRESET_GRIDS[args.grid]
    else:
        grid = json.loads(Path(args.grid).read_text(encoding="utf-8"))
    mgr = BacktestManager()
    try:
        sid = mgr.submit_sweep(params, grid, syms, start, end, d(args.split), name=args.name, wait=True)
    finally:
        mgr.shutdown()
    with pg_connect() as conn:
        status, err = conn.execute("SELECT status, error FROM backtest_sweeps WHERE id = %s", (sid,)).fetchone()
        if status != "done":
            log.error("sweep %d failed: %s", sid, err)
            return 1
        rows = conn.execute("SELECT params, is_metrics, oos_metrics, score FROM backtest_sweep_results"
                            " WHERE sweep_id = %s AND score IS NOT NULL ORDER BY score DESC LIMIT %s",
                            (sid, args.top)).fetchall()
    print(f"sweep {sid}: top {len(rows)} by in-sample Sharpe")
    for prm, ism, oos, score in rows:
        print(f"{score:6.2f}  IS net {ism['net_pnl']:>10} pf {ism['profit_factor']}  |  OOS net "
              f"{oos.get('net_pnl')} pf {oos.get('profit_factor')} sharpe {oos.get('sharpe')}  {json.dumps(prm)}")
    return 0


def cmd_orb2(args) -> int:
    from .backtest.orb2.study import StudyManager
    from .backtest.runner import resolve_symbols
    with pg_connect() as conn:
        syms = resolve_symbols(conn, args.symbols.split(",") if args.symbols else None,
                               None if args.symbols else args.universe)
    settings = {"verify_months": args.verify_months}

    def echo(sym, rep):
        if rep.get("status") != "done":
            print(f"{sym:24s} ERROR {rep.get('error')}")
            return
        rb = rep["robustness"]
        parts = []
        for k in rep["setups"]:
            e = rep["setups"].get(k, {})
            o, v = e.get("optimisation", {}), e.get("verification", {})
            parts.append(f"{k[:4]} {o.get('expectancy_r')}R/{o.get('trades')} -> {v.get('expectancy_r')}R/{v.get('trades')}"
                         f" [{rb.get(k, {}).get('verdict', '-')}]")
        print(f"{sym:24s} " + " | ".join(parts), flush=True)

    mgr = StudyManager()
    try:
        sid = mgr.submit(syms, name=args.name, settings=settings, wait_done=True, echo=echo)
    finally:
        mgr.shutdown()
    with pg_connect() as conn:
        status, err = conn.execute("SELECT status, error FROM orb2_studies WHERE id = %s", (sid,)).fetchone()
    print(f"study {sid}: {status}{' - ' + err if err else ''}  (open the ORB Lab tab for the per-stock reports)")
    return 0 if status == "done" else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="marketdata", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("login", help="automated Fyers login")
    s.add_argument("--force", action="store_true", help="ignore cached token")
    s.set_defaults(func=cmd_login)

    s = sub.add_parser("init-db", help="create database schema")
    s.set_defaults(func=cmd_init_db)

    s = sub.add_parser("backfill", help="download historical candles")
    s.add_argument("--symbols", help="comma list, default: config/symbols.yaml")
    s.add_argument("--resolutions", help="comma list e.g. D,1,5 (default: config)")
    s.add_argument("--start", help="YYYY-MM-DD start date for series with no data (overrides config)")
    s.add_argument("--full", action="store_true", help="re-download from start date even if data exists")
    s.set_defaults(func=cmd_backfill)

    s = sub.add_parser("verify", help="verify stored historical data")
    s.add_argument("--symbols")
    s.add_argument("--resolutions")
    s.add_argument("--spot-check", type=int, default=2, metavar="N",
                   help="random days per series to re-download and compare (default 2)")
    s.add_argument("--no-api", action="store_true", help="skip the comparison against the Fyers API")
    s.set_defaults(func=cmd_verify)

    s = sub.add_parser("stream", help="realtime ticks -> Redis")
    s.add_argument("--symbols")
    s.add_argument("--stop-at", default="15:35", help="IST time to stop (HH:MM) or 'none' (default 15:35)")
    s.set_defaults(func=cmd_stream)

    s = sub.add_parser("status", help="summary of stored data")
    s.add_argument("--limit", type=int, default=50)
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("sync-symbols", help="download the Fyers symbol master")
    s.set_defaults(func=cmd_sync_symbols)

    s = sub.add_parser("serve", help="collector service + API for the UI")
    s.add_argument("--port", type=int, default=8000)
    s.set_defaults(func=cmd_serve)

    for name, fn, hlp in (("backtest", cmd_backtest, "run one backtest (ORB)"),
                          ("sweep", cmd_sweep, "optimise ORB parameters over a grid")):
        s = sub.add_parser(name, help=hlp)
        s.add_argument("--universe", default="NIFTY 50", help="index universe (default NIFTY 50)")
        s.add_argument("--symbols", help="comma list instead of a universe")
        s.add_argument("--start", help="YYYY-MM-DD")
        s.add_argument("--end", help="YYYY-MM-DD")
        s.add_argument("--param", action="append", metavar="KEY=VALUE", help="strategy parameter (repeatable)")
        s.add_argument("--name")
        if name == "sweep":
            s.add_argument("--grid", default="orb-coarse", help="preset name or JSON file: axis -> values")
            s.add_argument("--split", help="YYYY-MM-DD: in-sample before, out-of-sample from this date")
            s.add_argument("--top", type=int, default=20)
        s.set_defaults(func=fn)

    s = sub.add_parser("orb2", help="ORB v2: optimise every stock separately, verify on the last months")
    s.add_argument("--universe", default="NIFTY 50", help="index universe (default NIFTY 50)")
    s.add_argument("--symbols", help="comma list instead of a universe (e.g. one stock)")
    s.add_argument("--verify-months", type=int, default=3, help="held-out verification months (default 3)")
    s.add_argument("--name")
    s.set_defaults(func=cmd_orb2)

    from .swing import cli as swing_cli
    s = sub.add_parser("swing", help="Swing Lab (F&O stocks, multi-day trend trades before expiry)")
    swing_cli.add_arguments(s)
    s.set_defaults(func=cmd_swing)

    from .options import cli as options_cli
    s = sub.add_parser("options", help="Options Lab (option data audit/download, long-call swing research)")
    options_cli.add_arguments(s)
    s.set_defaults(func=cmd_options)
    return p


def cmd_options(args) -> int:
    from .options import cli
    return cli.run(args)


def cmd_swing(args) -> int:
    from .swing import cli
    return cli.run(args)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    setup_logging(args.verbose, logfile="service.log" if args.command == "serve" else f"{args.command}.log")
    try:
        return args.func(args)
    except ConfigError as exc:
        log.error("%s", exc)
        return 3
    except KeyboardInterrupt:
        return 130
    except Exception:
        log.exception("%s failed", args.command)
        return 1


if __name__ == "__main__":
    sys.exit(main())
