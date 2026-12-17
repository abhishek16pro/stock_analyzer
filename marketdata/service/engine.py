"""Collector engine: the long-running brain behind the UI.

Threads
  worker     downloads history for stocks the user asked for (DB-driven queue: backfill_status = 'pending';
             subscribing alone never downloads; EOD/catch-up only top up already-downloaded stocks)
             and runs one-off tasks (login, symbol-master sync, verify). Everything that calls the
             Fyers REST API runs here, so the 50 req/min limit is respected by construction.
  streamer   keeps the websocket in line with the active subscriptions and the stream mode;
             also runs the daily schedule (symbol sync before the open, EOD refresh + verify after).
"""
from __future__ import annotations

import logging
import queue
import threading
import time
import traceback
from collections import deque
from datetime import date, datetime
from datetime import time as dtime

from .. import commodities
from .. import instruments as instr
from .. import subscriptions as subs
from .. import verify
from ..auth import FyersLoginError, get_access_token
from ..config import IST, load_settings
from ..db import postgres as pg
from ..historical import (MIN_REQUEST_INTERVAL, FyersApiError, HistoryFetcher, backfill_series, chunk_days,
                          date_chunks)
from .. import redis_keys as K
from ..realtime import MarketStream, redis_client

log = logging.getLogger(__name__)

STREAM_MODES = ("auto", "on", "off")
AUTO_STREAM_WINDOW = (dtime(9, 0), dtime(15, 35))   # IST, weekdays
MCX_STREAM_END = dtime(23, 59)                      # with an MCX subscription: MCX closes 23:30 / 23:55
SYNC_AFTER = dtime(8, 30)                           # refresh symbol master each weekday after this (+ MCX top-up:
                                                    # MCX trades until 23:30/23:55, so its full day arrives next morning)
OPTIONS_CHAIN_WINDOW = (dtime(15, 15), dtime(15, 28))   # Options Lab bid/ask snapshot, market still open
EOD_AFTER = dtime(15, 45)                           # incremental backfill of everything + verify
RECONNECT_AFTER_SEC = 90
SCHEDULE_RETRY_SEC = 15 * 60                        # cooldown before re-trying a failed scheduled task


def now_ist() -> datetime:
    return datetime.now(IST)


def in_auto_window(t: datetime | None = None, mcx: bool = False) -> bool:
    t = t or now_ist()
    end = MCX_STREAM_END if mcx else AUTO_STREAM_WINDOW[1]
    return t.weekday() < 5 and AUTO_STREAM_WINDOW[0] <= t.time() < end


class Engine:
    def __init__(self):
        self.settings = load_settings()
        self.tasks: queue.Queue[tuple[str, dict]] = queue.Queue()
        self.wake = threading.Event()          # new work for the worker
        self.stream_dirty = threading.Event()  # subscriptions or mode changed
        self.stopping = threading.Event()
        self.current: dict | None = None
        self.recent: deque[dict] = deque(maxlen=30)
        self.worker_error: str | None = None
        self.stream_mode = "auto"
        self._stream_mcx = False                 # an MCX symbol is streamed: auto window runs until 23:59
        self._aliases: dict[str, str] | None = None
        self.stream: MarketStream | None = None
        self.stream_error: str | None = None
        self._stream_retry_at = 0.0
        self._disconnected_since: float | None = None
        self._fetcher: HistoryFetcher | None = None
        self._fetcher_day: date | None = None
        self._verify_after_drain = False
        self._threads: list[threading.Thread] = []
        self._sched_attempt: dict[str, float] = {}
        self.started_at = now_ist()

    # ------------------------------------------------------------ lifecycle

    def start(self) -> None:
        pg.init_schema()
        with pg.connect(retries=10) as conn:
            subs.reset_running(conn)
            self.stream_mode = subs.get_setting(conn, "stream_mode", "auto")
            have_instruments = conn.execute("SELECT count(*) FROM instruments").fetchone()[0]
            last_eod = subs.get_setting(conn, "last_eod")
            have_mcx = conn.execute("SELECT count(*) FROM instruments WHERE exchange = 'MCX' AND NOT virtual"
                                    ).fetchone()[0]
            commodities.ensure_symbols(conn)
        if not have_instruments or not have_mcx:
            self.enqueue("sync")
        if last_eod != now_ist().date().isoformat():
            self.enqueue("catchup")   # bring every subscription up to date after downtime
        for target, name in ((self._worker_loop, "worker"), (self._stream_loop, "streamer")):
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            self._threads.append(t)
        log.info("Engine started (stream mode: %s)", self.stream_mode)

    def shutdown(self) -> None:
        log.info("Engine shutting down")
        self.stopping.set()
        self.wake.set()
        self.stream_dirty.set()
        if self.stream:
            self.stream.stop()
        for t in self._threads:
            t.join(timeout=10)

    # ------------------------------------------------------------ API-facing actions

    def enqueue(self, kind: str, **params) -> None:
        self.tasks.put((kind, params))
        self.wake.set()

    def change_subscriptions(self, add: list[str], remove: list[str]) -> dict:
        with pg.connect() as conn:
            res = subs.add(conn, add) if add else {"added": [], "unknown": []}
            removed = subs.remove(conn, remove) if remove else 0
        self.wake.set()
        self.stream_dirty.set()
        log.info("Subscriptions: +%d -%d (unknown: %s)", len(res["added"]), removed, res["unknown"][:5])
        return {**res, "removed": removed}

    def request_backfill(self, symbols: list[str] | None, full: bool, scope: str = "all") -> int:
        with pg.connect() as conn:
            n = subs.queue_backfill(conn, symbols, full, scope)
        self.wake.set()
        return n

    def set_stream_mode(self, mode: str) -> None:
        if mode not in STREAM_MODES:
            raise ValueError(f"mode must be one of {STREAM_MODES}")
        with pg.connect() as conn:
            subs.set_setting(conn, "stream_mode", mode)
        self.stream_mode = mode
        self._stream_retry_at = 0
        self.stream_dirty.set()
        log.info("Stream mode set to %s", mode)

    # ------------------------------------------------------------ status

    def status(self) -> dict:
        with pg.connect() as conn:
            counts = subs.queue_counts(conn)
            new_pending = conn.execute(
                "SELECT count(*) FROM subscriptions WHERE active AND backfill_status = 'pending'"
                " AND backfilled_at IS NULL").fetchone()[0]
        per_new = sum(len(list(date_chunks(start, now_ist().date(), chunk_days(res))))
                      for res, start in self.settings.historical_resolutions.items())
        per_refresh = len(self.settings.historical_resolutions)
        eta = int((new_pending * per_new + (counts["pending"] - new_pending) * per_refresh) * MIN_REQUEST_INTERVAL)
        waiting = [k for k, _ in list(self.tasks.queue)]
        s = self.stream
        stream = {
            "mode": self.stream_mode,
            "running": bool(s and s.running),
            "connected": bool(s and s.connected()),
            "symbols": len(s.symbols) if s and s.running else 0,
            "ticks": s.writer.ticks if s and s.writer else 0,
            "candles": s.writer.candles if s and s.writer else 0,
            "dropped": s.writer.dropped if s and s.writer else 0,
            "last_msg_at": (datetime.fromtimestamp(s.writer.last_msg_at, IST).isoformat(timespec="seconds")
                            if s and s.writer and s.writer.last_msg_at else None),
            "error": self.stream_error,
            "auto_window": (f"{AUTO_STREAM_WINDOW[0]:%H:%M}-"
                            f"{(MCX_STREAM_END if self._stream_mcx else AUTO_STREAM_WINDOW[1]):%H:%M} IST weekdays"
                            + (" (MCX subscribed)" if self._stream_mcx else "")),
        }
        return {
            "worker": {"current": self.current, "queue": counts, "tasks_waiting": waiting,
                       "eta_sec": eta, "error": self.worker_error, "recent": list(self.recent)[::-1][:15]},
            "stream": stream,
            "started_at": self.started_at.isoformat(timespec="seconds"),
        }

    # ------------------------------------------------------------ worker

    def _fetcher_for_today(self) -> HistoryFetcher:
        today = now_ist().date()
        if self._fetcher is None or self._fetcher_day != today:
            self._fetcher = HistoryFetcher()     # logs in (or reuses today's token)
            self._fetcher_day = today
        return self._fetcher

    def _record(self, kind: str, target: str, ok: bool, message: str, started: float) -> None:
        self.recent.append({"kind": kind, "target": target, "ok": ok, "message": message[:300],
                            "finished_at": now_ist().isoformat(timespec="seconds"),
                            "duration_sec": round(time.time() - started, 1)})

    def _worker_loop(self) -> None:
        while not self.stopping.is_set():
            try:
                kind, params = self.tasks.get_nowait()
            except queue.Empty:
                kind, params = None, None
            try:
                if kind:
                    self._run_task(kind, params)
                    continue
                if self._backfill_next():
                    continue
                if self._verify_after_drain:
                    self._verify_after_drain = False
                    self.enqueue("verify", spot_check=1)
                    continue
                self.wake.wait(5)
                self.wake.clear()
            except Exception as exc:  # keep the worker alive no matter what
                self.worker_error = f"{type(exc).__name__}: {exc}"
                log.error("Worker error: %s\n%s", exc, traceback.format_exc())
                self.current = None
                self.stopping.wait(30)

    def _run_task(self, kind: str, params: dict) -> None:
        started = time.time()
        self.current = {"kind": kind, "target": "", "started_at": now_ist().isoformat(timespec="seconds"),
                        "detail": params}
        try:
            if kind == "login":
                get_access_token(force=bool(params.get("force")), manual=True)
                self._fetcher = None   # pick up the new token
                msg = "logged in"
            elif kind == "sync":
                res = instr.sync_all()
                instr.sync_index_members()
                with pg.connect() as conn:
                    subs.set_setting(conn, "last_sync", now_ist().date().isoformat())
                    n = subs.queue_backfill(conn, subs.commodity_symbols(conn), False, "downloaded")
                msg = (f"{res['instruments']} NSE instruments, "
                       + (f"{res['mcx']} MCX futures" if "mcx" in res else f"MCX failed: {res.get('mcx_error')}")
                       + (f"; {n} commodities queued for top-up" if n else ""))
                msg += self._swing_sync()
                msg += self._options_sync()
            elif kind == "options_chain":
                from ..options import chain as opt_chain
                with pg.connect() as conn:
                    subs.set_setting(conn, "last_options_chain", now_ist().date().isoformat())
                r = opt_chain.snapshot()
                msg = f"option chain snapshot: {r['rows']} quotes, {r['stocks']} stocks"
            elif kind == "catchup":
                with pg.connect() as conn:
                    n = subs.queue_backfill(conn, None, False, "downloaded")
                self._backfill_reference()
                msg = f"queued {n} downloaded stocks for incremental refresh"
            elif kind == "eod":
                with pg.connect() as conn:
                    n = subs.queue_backfill(conn, None, False, "downloaded")
                    subs.set_setting(conn, "last_eod", now_ist().date().isoformat())
                self._backfill_reference()
                self._verify_after_drain = True
                msg = f"queued {n} downloaded stocks; verify runs when done" + self._swing_topup()
            elif kind == "verify":
                msg = self._verify(int(params.get("spot_check", 2)), not params.get("no_api"))
            else:
                msg = f"unknown task {kind}"
            self.worker_error = None
            self._record(kind, "", True, msg, started)
            log.info("Task %s done: %s", kind, msg)
        except Exception as exc:
            self._record(kind, "", False, f"{type(exc).__name__}: {exc}", started)
            log.error("Task %s failed: %s", kind, exc)
        finally:
            self.current = None

    def _swing_sync(self) -> str:
        """Swing Lab F&O list (best effort: must not fail the symbol sync)."""
        try:
            from ..swing import universe as swing_universe
            with pg.connect() as conn:
                if not swing_universe.stocks(conn, active_only=False):
                    return ""
            r = swing_universe.sync()
            msg = f"; F&O universe {r['stocks']} stocks"
            from ..swing import membership
            with pg.connect() as conn:
                started = conn.execute("SELECT count(*) FROM fo_membership").fetchone()[0] > 0
            if started:                                   # new expiry cycles only (one NSE file a month)
                m = membership.sync()
                if m["cycles_loaded"]:
                    msg += f"; F&O membership +{m['cycles_loaded']} cycle(s)"
            return msg
        except Exception as exc:
            log.warning("Swing Lab universe sync failed: %s", exc)
            return f"; F&O universe sync failed: {exc}"

    def _options_sync(self) -> str:
        """Options Lab: load the bhavcopies published since the last run (only once its data was downloaded)."""
        try:
            from ..options import bhav
            with pg.connect() as conn:
                if not conn.execute("SELECT 1 FROM opt_bhav_log LIMIT 1").fetchone():
                    return ""
            r = bhav.download()
            return f"; Options Lab bhavcopy +{r['days_loaded']} day(s)" if r["days_loaded"] else ""
        except Exception as exc:
            log.warning("Options Lab bhavcopy top-up failed: %s", exc)
            return f"; Options Lab bhavcopy top-up failed: {exc}"

    def _swing_topup(self) -> str:
        """Swing Lab daily candles (only once the Swing Lab data was downloaded)."""
        try:
            from ..swing import download as swing_download
            from ..swing import universe as swing_universe
            with pg.connect() as conn:
                if not swing_universe.stocks(conn):
                    return ""
            r = swing_download.topup(fetcher=self._fetcher_for_today())
            extra = f", re-downloaded after split/bonus: {', '.join(r['readjusted'])}" if r["readjusted"] else ""
            return f"; Swing Lab daily top-up: {r['symbols']} symbols, {len(r['errors'])} errors{extra}"
        except Exception as exc:
            log.warning("Swing Lab top-up failed: %s", exc)
            return f"; Swing Lab top-up failed: {exc}"

    def _backfill_reference(self) -> None:
        """Keep the calendar reference symbol's daily series current (used by verify)."""
        ref = self.settings.reference_symbol
        start = self.settings.historical_resolutions.get("D") or next(iter(self.settings.historical_resolutions.values()))
        with pg.connect() as conn:
            backfill_series(conn, self._fetcher_for_today(), ref, "D", start, now_ist().date())

    def _backfill_next(self) -> bool:
        with pg.connect() as conn:
            claimed = subs.next_pending(conn)
        if not claimed:
            return False
        symbol, full = claimed
        try:
            self._fetcher_for_today()
        except FyersLoginError as exc:
            # No login means no download can succeed: put the stock back and pause the queue,
            # instead of failing every queued stock (each with its own login attempt).
            with pg.connect() as conn:
                subs.reset_running(conn)
            self.worker_error = f"Downloads paused, Fyers login failed: {exc}"
            self.wake.wait(60)      # a Login again click (enqueue) wakes this early
            self.wake.clear()
            return True
        if self.worker_error and self.worker_error.startswith("Downloads paused"):
            self.worker_error = None
        started = time.time()
        self.current = {"kind": "backfill", "target": symbol, "started_at": now_ist().isoformat(timespec="seconds"),
                        "detail": {"full": full}}
        parts, ok, err = [], True, None
        try:
            fetcher = self._fetcher_for_today()
            root = commodities.root_of(symbol)
            with pg.connect() as conn:
                if root:       # continuous commodity: near / next-month series, then rebuild
                    self.current["detail"] = {"full": full, "commodity": root}
                    parts.append(commodities.backfill(conn, fetcher, root, self.settings.historical_resolutions,
                                                      now_ist().date(), full))
                for res, start in ({} if root else self.settings.historical_resolutions).items():
                    self.current["detail"] = {"full": full, "resolution": res}
                    n = backfill_series(conn, fetcher, symbol, res, start, now_ist().date(), full)
                    parts.append(f"{res}: +{n}")
        except (FyersApiError, RuntimeError) as exc:
            ok, err = False, str(exc)
        except Exception as exc:
            ok, err = False, f"{type(exc).__name__}: {exc}"
            log.error("Backfill %s crashed: %s", symbol, traceback.format_exc())
        msg = ", ".join(parts) if ok else err
        with pg.connect() as conn:
            subs.finish(conn, symbol, ok, msg)
        self._record("backfill", symbol, ok, msg, started)
        self.current = None
        return True

    def _verify(self, spot_check: int, use_api: bool) -> str:
        with pg.connect() as conn:
            symbols = subs.downloaded_symbols(conn)
        if not symbols:
            return "no downloaded stocks to verify"
        reports = verify.run(self.settings, symbols, list(self.settings.historical_resolutions),
                             spot_days=spot_check, use_api=use_api,
                             fetcher=self._fetcher_for_today() if use_api and spot_check else None)
        verify.save_report(reports)
        counts = {s: sum(r.status == s for r in reports) for s in ("ok", "warn", "fail")}
        return f"{len(reports)} series: {counts['ok']} ok, {counts['warn']} warn, {counts['fail']} fail"

    # ------------------------------------------------------------ streamer + schedule

    def _stream_loop(self) -> None:
        last_symbols_check = 0.0
        symbols: list[str] = []
        while not self.stopping.is_set():
            try:
                self._schedule()
                if self.stream_dirty.is_set() or time.time() - last_symbols_check > 30:
                    self.stream_dirty.clear()
                    with pg.connect() as conn:
                        symbols, aliases = subs.stream_targets(conn, now_ist().date())
                    self._stream_mcx = any(s.startswith("MCX:") for s in symbols)
                    self._publish_aliases(aliases)
                    last_symbols_check = time.time()
                self._reconcile_stream(symbols)
            except Exception as exc:
                self.stream_error = f"{type(exc).__name__}: {exc}"
                log.error("Stream manager error: %s", exc)
            self.stream_dirty.wait(2)

    def _publish_aliases(self, aliases: dict[str, str]) -> None:
        """Continuous commodity series -> the contract streamed for them; the API reads live prices through it."""
        if aliases == self._aliases:
            return
        try:
            r = redis_client()
            pipe = r.pipeline()
            pipe.delete(K.ALIASES)
            if aliases:
                pipe.hset(K.ALIASES, mapping=aliases)
            pipe.execute()
            self._aliases = dict(aliases)
            log.info("Live contracts for continuous series: %s", aliases or "none")
        except Exception as exc:                       # live prices only; never stops the stream manager
            log.warning("Could not publish stream aliases: %s", exc)

    def _reconcile_stream(self, symbols: list[str]) -> None:
        window = in_auto_window(mcx=self._stream_mcx)
        want = bool(symbols) and (self.stream_mode == "on" or (self.stream_mode == "auto" and window))
        running = bool(self.stream and self.stream.running)

        if not want:
            if running:
                log.info("Stopping stream (mode=%s, symbols=%d, in window=%s)",
                         self.stream_mode, len(symbols), window)
                self.stream.stop()
            self._disconnected_since = None
            return

        if not running:
            if time.time() < self._stream_retry_at:
                return
            try:
                self.stream = self.stream or MarketStream(self.settings.tick_stream_maxlen,
                                                          self.settings.candle_stream_maxlen)
                self.stream.start(symbols)
                self.stream_error = None
            except Exception as exc:
                self.stream_error = f"{type(exc).__name__}: {exc}"
                self._stream_retry_at = time.time() + 60
                log.error("Stream start failed (retry in 60s): %s", exc)
                if self.stream and self.stream.running:
                    self.stream.stop()
            return

        self.stream.update_symbols(symbols)
        if self.stream.connected():
            self._disconnected_since = None
        else:
            self._disconnected_since = self._disconnected_since or time.time()
            if time.time() - self._disconnected_since > RECONNECT_AFTER_SEC:
                log.warning("Websocket down for %ds; restarting it", RECONNECT_AFTER_SEC)
                self.stream.stop()
                self._disconnected_since = None

    def _schedule(self) -> None:
        now = now_ist()
        if now.weekday() >= 5:
            return
        today = now.date().isoformat()
        with pg.connect() as conn:
            last_sync = subs.get_setting(conn, "last_sync")
            last_eod = subs.get_setting(conn, "last_eod")
            last_chain = subs.get_setting(conn, "last_options_chain")
            collecting = conn.execute("SELECT 1 FROM opt_chain_snapshots LIMIT 1").fetchone() is not None
        due = {"sync": now.time() >= SYNC_AFTER and last_sync != today,
               "eod": now.time() >= EOD_AFTER and last_eod != today,
               "options_chain": collecting and last_chain != today
                                and OPTIONS_CHAIN_WINDOW[0] <= now.time() <= OPTIONS_CHAIN_WINDOW[1]}
        for kind, is_due in due.items():
            if is_due and time.time() - self._sched_attempt.get(kind, 0) > SCHEDULE_RETRY_SEC:
                self._sched_attempt[kind] = time.time()
                self.enqueue(kind)
