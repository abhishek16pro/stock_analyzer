from __future__ import annotations

import logging
import time
from datetime import date, datetime
from pathlib import Path
from typing import Iterable

import psycopg

from ..config import POSTGRES_DSN

log = logging.getLogger(__name__)

SCHEMA_FILE = Path(__file__).with_name("schema.sql")

CandleRow = tuple[str, str, datetime, float, float, float, float, int]


def connect(retries: int = 1, delay: float = 2.0) -> psycopg.Connection:
    for attempt in range(1, retries + 1):
        try:
            # IST session: timestamps rendered as text (JSON, ::text) come out in Indian time
            return psycopg.connect(POSTGRES_DSN, options="-c TimeZone=Asia/Kolkata")
        except psycopg.OperationalError as exc:
            if attempt == retries:
                raise
            log.info("Postgres not reachable yet (%s); retry %d/%d", str(exc).strip().splitlines()[0], attempt, retries)
            time.sleep(delay)
    raise AssertionError("unreachable")


def init_schema() -> None:
    with connect(retries=15) as conn:
        conn.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
        conn.commit()
        try:
            with conn.transaction():
                conn.execute("CREATE EXTENSION IF NOT EXISTS timescaledb")
                conn.execute(
                    "SELECT create_hypertable('candles', 'ts', chunk_time_interval => INTERVAL '30 days',"
                    " if_not_exists => TRUE, migrate_data => TRUE)"
                )
            conn.commit()
            log.info("TimescaleDB enabled: candles is a hypertable")
        except psycopg.Error as exc:
            conn.rollback()
            log.info("TimescaleDB not available (%s); using a plain Postgres table", str(exc).strip().splitlines()[0])
    log.info("Schema ready")


def last_ts(conn: psycopg.Connection, symbol: str, resolution: str) -> datetime | None:
    row = conn.execute(
        "SELECT max(ts) FROM candles WHERE symbol = %s AND resolution = %s", (symbol, resolution)
    ).fetchone()
    return row[0] if row else None


_STAGE_DDL = """
CREATE TEMP TABLE IF NOT EXISTS candles_stage (
    symbol TEXT, resolution TEXT, ts TIMESTAMPTZ,
    open DOUBLE PRECISION, high DOUBLE PRECISION, low DOUBLE PRECISION, close DOUBLE PRECISION,
    volume BIGINT
) ON COMMIT DELETE ROWS
"""

_MERGE = """
INSERT INTO candles AS c (symbol, resolution, ts, open, high, low, close, volume)
SELECT symbol, resolution, ts, open, high, low, close, volume FROM candles_stage
ON CONFLICT (symbol, resolution, ts) DO UPDATE
   SET open = EXCLUDED.open, high = EXCLUDED.high, low = EXCLUDED.low,
       close = EXCLUDED.close, volume = EXCLUDED.volume, ingested_at = now()
 WHERE (c.open, c.high, c.low, c.close, c.volume)
       IS DISTINCT FROM (EXCLUDED.open, EXCLUDED.high, EXCLUDED.low, EXCLUDED.close, EXCLUDED.volume)
"""


def upsert_candles(conn: psycopg.Connection, rows: Iterable[CandleRow]) -> int:
    """COPY rows into a staging table and merge. Returns inserted+changed row count. Caller commits."""
    rows = list(rows)
    if not rows:
        return 0
    with conn.cursor() as cur:
        cur.execute(_STAGE_DDL)
        with cur.copy(
            "COPY candles_stage (symbol, resolution, ts, open, high, low, close, volume) FROM STDIN"
        ) as copy:
            for row in rows:
                copy.write_row(row)
        cur.execute(_MERGE)
        return cur.rowcount


def log_fetch(conn: psycopg.Connection, symbol: str, resolution: str, start: date, end: date,
              rows: int, status: str, message: str | None = None) -> None:
    conn.execute(
        "INSERT INTO fetch_log (symbol, resolution, range_from, range_to, rows, status, message)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (symbol, resolution, start, end, rows, status, message),
    )
