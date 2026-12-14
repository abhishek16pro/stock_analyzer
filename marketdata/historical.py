"""Historical candle collector: Fyers history API -> Postgres `candles` table.

Incremental by default: for each (symbol, resolution) it resumes from the last
stored candle's trading day (re-fetching that day so partial days get completed).
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Iterator

from .auth import get_fyers
from .config import INTRADAY_HISTORY_DAYS, IST
from .db import postgres as pg

log = logging.getLogger(__name__)

# Fyers limits (verified on a Standard plan, Dec 2026): 366 days/request for daily,
# 100 days/request for minute resolutions; 5 req/s and 50 req/min. History depth on
# Standard: ~5 years daily, exactly 365 days intraday; Prime: intraday back to 2018+ (probed 2026-12-14).
# Older ranges return code -50 "Invalid input".
DAILY_CHUNK_DAYS = 365
INTRADAY_CHUNK_DAYS = 100
SECONDS_CHUNK_DAYS = 25
# Seconds between requests. 1.3s keeps under the Standard plan's 50/min; Prime users can lower it.
MIN_REQUEST_INTERVAL = float(os.getenv("FYERS_HISTORY_INTERVAL", "1.3"))

_AUTH_ERROR_CODES = {-8, -15, -16, -17}   # token expired / invalid / could not authenticate
_RATE_LIMIT_CODES = {429, -360}
_OUT_OF_RANGE_CODE = -50                  # "Invalid input": range older than the plan's history depth


class FyersApiError(RuntimeError):
    def __init__(self, message: str, code=None):
        super().__init__(message)
        self.code = code


def is_daily(resolution: str) -> bool:
    return resolution.upper() in ("D", "1D")


def chunk_days(resolution: str) -> int:
    if is_daily(resolution):
        return DAILY_CHUNK_DAYS
    if resolution.upper().endswith("S"):
        return SECONDS_CHUNK_DAYS
    return INTRADAY_CHUNK_DAYS


def date_chunks(start: date, end: date, days: int) -> Iterator[tuple[date, date]]:
    cur = start
    while cur <= end:
        stop = min(cur + timedelta(days=days - 1), end)
        yield cur, stop
        cur = stop + timedelta(days=1)


def _is_auth_error(code, message: str) -> bool:
    msg = message.lower()
    return code in _AUTH_ERROR_CODES or "token" in msg or "authenticate" in msg


class HistoryFetcher:
    """Rate-limited, retrying wrapper around `FyersModel.history`."""

    def __init__(self, fyers=None, min_interval: float = MIN_REQUEST_INTERVAL):
        self.fyers = fyers or get_fyers()
        self.min_interval = min_interval
        self._last_call = 0.0
        self._relogged = False

    def _throttle(self) -> None:
        wait = self._last_call + self.min_interval - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.monotonic()

    def fetch(self, symbol: str, resolution: str, start: date, end: date) -> list[list]:
        """Return raw candles [[epoch, o, h, l, c, v], ...] for the inclusive date range."""
        payload = {
            "symbol": symbol,
            "resolution": resolution,
            "date_format": "1",
            "range_from": start.isoformat(),
            "range_to": end.isoformat(),
            "cont_flag": "1",
        }
        backoff = 2.0
        last_error = ""
        for attempt in range(1, 7):
            self._throttle()
            try:
                resp = self.fyers.history(data=payload)
            except Exception as exc:  # network / JSON errors inside the SDK
                last_error = f"{type(exc).__name__}: {exc}"
                log.warning("history %s %s %s..%s raised %s (attempt %d)", symbol, resolution, start, end, last_error, attempt)
                time.sleep(backoff)
                backoff = min(backoff * 2, 60)
                continue

            if not isinstance(resp, dict):
                last_error = f"unexpected response {resp!r}"
                time.sleep(backoff)
                continue

            status = resp.get("s")
            if status == "ok":
                return resp.get("candles") or []
            if status == "no_data":
                return []

            code = resp.get("code")
            message = str(resp.get("message", ""))
            last_error = f"code={code} message={message}"

            if code in _RATE_LIMIT_CODES or "limit" in message.lower():
                wait = 61.0 if "minute" in message.lower() else max(backoff, 2.0)
                log.warning("Rate limited by Fyers (%s); sleeping %.0fs", message[:80], wait)
                time.sleep(wait)
                backoff = min(backoff * 2, 120)
                continue
            if _is_auth_error(code, message) and not self._relogged:
                log.warning("Token rejected (%s); logging in again", message)
                self.fyers = get_fyers(force_login=True)
                self._relogged = True
                continue
            if isinstance(code, int) and code >= 500:
                time.sleep(backoff)
                backoff = min(backoff * 2, 60)
                continue
            raise FyersApiError(f"{symbol} {resolution} {start}..{end}: {last_error}", code)
        raise FyersApiError(f"{symbol} {resolution} {start}..{end}: gave up after retries ({last_error})")


def to_rows(symbol: str, resolution: str, candles: list[list]) -> list[pg.CandleRow]:
    by_ts: dict[int, pg.CandleRow] = {}
    for c in candles:
        if len(c) < 6:
            continue
        epoch = int(c[0])
        by_ts[epoch] = (
            symbol, resolution, datetime.fromtimestamp(epoch, tz=timezone.utc),
            float(c[1]), float(c[2]), float(c[3]), float(c[4]), int(c[5] or 0),
        )
    return [by_ts[k] for k in sorted(by_ts)]


@dataclass
class BackfillResult:
    written: dict[tuple[str, str], int] = field(default_factory=dict)
    errors: dict[tuple[str, str], str] = field(default_factory=dict)


def backfill_series(conn, fetcher: HistoryFetcher, symbol: str, resolution: str,
                    default_start: date, end: date, full: bool = False, source: str | None = None) -> int:
    """Download candles for `symbol`. `source` = the Fyers symbol to request when it differs from the stored
    symbol (commodity series: MCX:GOLD-C1 is fetched as the nearest GOLD contract with cont_flag=1)."""
    last = None if full else pg.last_ts(conn, symbol, resolution)
    start = last.astimezone(IST).date() if last else default_start
    if not is_daily(resolution):
        # Intraday depth is a rolling window (INTRADAY_HISTORY_DAYS). Clamp here (not only when settings are loaded), so a
        # service running for days never asks for a range that has just fallen out of the window.
        start = max(start, datetime.now(IST).date() - timedelta(days=INTRADAY_HISTORY_DAYS))
    if start > end:
        return 0

    total = 0
    got_data = last is not None
    chunks = list(date_chunks(start, end, chunk_days(resolution)))
    log.info("%s [%s] fetching %s -> %s (%d request%s)%s%s", symbol, resolution, start, end,
             len(chunks), "" if len(chunks) == 1 else "s", "" if last is None else " [incremental]",
             f" via {source}" if source else "")
    nudges = 0   # at the depth boundary, retry the oldest chunk a day later instead of losing all of it
    for chunk_start, chunk_end in chunks:
        candles = None
        while candles is None:
            try:
                candles = fetcher.fetch(source or symbol, resolution, chunk_start, chunk_end)
            except FyersApiError as exc:
                conn.rollback()
                pg.log_fetch(conn, symbol, resolution, chunk_start, chunk_end, 0, "error", str(exc))
                conn.commit()
                if exc.code != _OUT_OF_RANGE_CODE or got_data:
                    raise
                if nudges < 3 and chunk_start < chunk_end:
                    nudges += 1
                    chunk_start += timedelta(days=1)
                    continue
                # Range is older than the plan's history depth: skip ahead to newer chunks.
                log.warning("%s [%s] %s..%s not available (beyond history depth); skipping",
                            symbol, resolution, chunk_start, chunk_end)
                break
        if candles is None:
            continue
        got_data = got_data or bool(candles)
        rows = to_rows(symbol, resolution, candles)
        changed = pg.upsert_candles(conn, rows)
        pg.log_fetch(conn, symbol, resolution, chunk_start, chunk_end, len(rows), "ok" if rows else "no_data")
        conn.commit()
        total += changed
        log.debug("%s [%s] %s..%s: %d candles, %d new/changed", symbol, resolution, chunk_start, chunk_end, len(rows), changed)
    log.info("%s [%s] done: %d new/changed candles", symbol, resolution, total)
    return total


def backfill(symbols: list[str], resolutions: dict[str, date], full: bool = False,
             end: date | None = None) -> BackfillResult:
    end = end or datetime.now(IST).date()
    result = BackfillResult()
    fetcher = HistoryFetcher()
    from . import commodities
    with pg.connect(retries=5) as conn:
        for symbol in symbols:
            root = commodities.root_of(symbol)
            if root:     # continuous commodity series: near / next-month series + rebuild
                try:
                    msg = commodities.backfill(conn, fetcher, root, resolutions, end, full)
                    result.written[(symbol, "+".join(resolutions))] = 0
                    log.info("%s: %s", symbol, msg)
                except (FyersApiError, RuntimeError) as exc:
                    result.errors[(symbol, "+".join(resolutions))] = str(exc)
                    log.error("%s FAILED: %s", symbol, exc)
                continue
            for resolution, default_start in resolutions.items():
                key = (symbol, resolution)
                try:
                    result.written[key] = backfill_series(conn, fetcher, symbol, resolution, default_start, end, full)
                except FyersApiError as exc:
                    result.errors[key] = str(exc)
                    log.error("%s [%s] FAILED: %s", symbol, resolution, exc)
    return result
