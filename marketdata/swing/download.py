"""Daily candles for the Swing Lab, through the existing collector (historical.backfill_series): no new pipeline.

Fyers serves history back-adjusted for splits and bonuses, and re-adjusts ALL past candles when a new corporate
action happens. Appending new candles to stored ones would then splice two price bases into one series (a fake
crash or jump). `topup` therefore re-fetches the last stored sessions first and compares them with what is
stored; if they no longer match, the stock's whole daily history is downloaded again.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

from ..config import IST
from ..db import postgres as pg
from ..historical import FyersApiError, HistoryFetcher, backfill_series, to_rows
from . import universe

log = logging.getLogger(__name__)

HISTORY_START = date(1998, 1, 1)      # deepest daily history on Fyers Prime (probed 2026-12-12)
CHECK_DAYS = 12                       # calendar days re-fetched to detect a re-adjustment
ADJUST_TOLERANCE = 0.002              # relative close difference treated as a new adjustment basis


def _today() -> date:
    return datetime.now(IST).date()


def stored_closes(conn, symbol: str, since: date) -> dict[date, float]:
    rows = conn.execute(
        "SELECT (ts AT TIME ZONE 'Asia/Kolkata')::date, close FROM candles"
        " WHERE symbol = %s AND resolution = 'D' AND ts >= %s ORDER BY ts", (symbol, since)).fetchall()
    return {d: c for d, c in rows}


def basis_changed(stored: dict[date, float], fresh: list[list], tol: float = ADJUST_TOLERANCE) -> bool:
    """True when Fyers' candles for days we already hold differ from ours (history was re-adjusted)."""
    for c in fresh:
        d = datetime.fromtimestamp(int(c[0]), IST).date()
        old = stored.get(d)
        if old and abs(float(c[4]) / old - 1) > tol:
            return True
    return False


def download(symbols: list[str] | None = None, full: bool = False, start: date = HISTORY_START,
             fetcher: HistoryFetcher | None = None, progress=None) -> dict:
    """Daily candles from `start` for the F&O stocks + indices. `full` ignores what is stored (first download)."""
    fetcher = fetcher or HistoryFetcher()
    with pg.connect(retries=5) as conn:
        symbols = symbols or universe.research_symbols(conn)
        done, errors = 0, {}
        for i, sym in enumerate(symbols, 1):
            try:
                n = backfill_series(conn, fetcher, sym, "D", start, _today(), full=full)
                done += 1
                log.info("[%d/%d] %s: +%d daily candles", i, len(symbols), sym, n)
            except FyersApiError as exc:
                conn.rollback()
                errors[sym] = str(exc)
                log.error("[%d/%d] %s FAILED: %s", i, len(symbols), sym, exc)
            if progress:
                progress(i, len(symbols), sym)
    return {"symbols": len(symbols), "ok": done, "errors": errors}


def topup(symbols: list[str] | None = None, fetcher: HistoryFetcher | None = None) -> dict:
    """Daily incremental update with a re-adjustment check (see module doc)."""
    fetcher = fetcher or HistoryFetcher()
    today = _today()
    readjusted, errors, added = [], {}, 0
    with pg.connect(retries=5) as conn:
        symbols = symbols or universe.research_symbols(conn)
        for sym in symbols:
            try:
                last = pg.last_ts(conn, sym, "D")
                if last is None:
                    added += backfill_series(conn, fetcher, sym, "D", HISTORY_START, today, full=True)
                    continue
                since = last.astimezone(IST).date() - timedelta(days=CHECK_DAYS)
                fresh = fetcher.fetch(sym, "D", since, today)
                if basis_changed(stored_closes(conn, sym, since), fresh):
                    log.warning("%s: Fyers re-adjusted its history (split/bonus): downloading it again", sym)
                    readjusted.append(sym)
                    added += backfill_series(conn, fetcher, sym, "D", HISTORY_START, today, full=True)
                    continue
                added += pg.upsert_candles(conn, to_rows(sym, "D", fresh))
                pg.log_fetch(conn, sym, "D", since, today, len(fresh), "ok" if fresh else "no_data")
                conn.commit()
            except FyersApiError as exc:
                conn.rollback()
                errors[sym] = str(exc)
                log.error("%s top-up failed: %s", sym, exc)
    return {"symbols": len(symbols), "new_or_changed": added, "readjusted": readjusted, "errors": errors}
