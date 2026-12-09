"""Fyers symbol master -> `instruments` table, plus search for the UI."""
from __future__ import annotations

import csv
import io
import logging

import requests

from .db import postgres as pg

log = logging.getLogger(__name__)

MASTER_URLS = {"NSE": "https://public.fyers.in/sym_details/NSE_CM.csv"}

# Fyers instrument types in the CM segment (column 3 of the master)
_TYPE_ETF = 9
_TYPE_INDEX = 10
_EQUITY_SERIES = {"EQ", "BE", "BZ", "E1"}
_SME_SERIES = {"SM", "ST", "SZ"}

CATEGORIES = ("equity", "sme", "etf", "index", "other")


def categorize(instrument_type: int, series: str) -> str:
    if instrument_type == _TYPE_INDEX:
        return "index"
    if instrument_type == _TYPE_ETF:
        return "etf"
    if instrument_type == 0 and series in _EQUITY_SERIES:
        return "equity"
    if instrument_type == 0 and series in _SME_SERIES:
        return "sme"
    return "other"


def parse_master(text: str, exchange: str = "NSE") -> list[tuple]:
    """Parse the headerless Fyers CSV into instrument rows."""
    rows: dict[str, tuple] = {}
    for rec in csv.reader(io.StringIO(text)):
        if len(rec) < 14 or ":" not in rec[9]:
            continue
        symbol = rec[9].strip()
        series = symbol.rsplit("-", 1)[1] if "-" in symbol else ""
        try:
            itype = int(rec[2])
        except ValueError:
            itype = -1
        ticker = rec[13].strip() or symbol.split(":", 1)[1].rsplit("-", 1)[0]
        rows[symbol] = (
            symbol, ticker, rec[1].strip(), series, categorize(itype, series), itype,
            rec[5].strip() or None, rec[0].strip(), _int(rec[3]), _float(rec[4]), exchange,
        )
    return list(rows.values())


def _int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


_MERGE = """
INSERT INTO instruments AS i (symbol, ticker, name, series, category, instrument_type, isin, fytoken,
                              lot_size, tick_size, exchange, listed, updated_at)
SELECT symbol, ticker, name, series, category, instrument_type, isin, fytoken, lot_size, tick_size,
       exchange, TRUE, now() FROM instruments_stage
ON CONFLICT (symbol) DO UPDATE SET
    ticker = EXCLUDED.ticker, name = EXCLUDED.name, series = EXCLUDED.series, category = EXCLUDED.category,
    instrument_type = EXCLUDED.instrument_type, isin = EXCLUDED.isin, fytoken = EXCLUDED.fytoken,
    lot_size = EXCLUDED.lot_size, tick_size = EXCLUDED.tick_size, listed = TRUE, updated_at = now()
"""


def sync(exchange: str = "NSE") -> dict:
    """Download the symbol master and upsert it. Instruments missing from it are marked unlisted."""
    url = MASTER_URLS[exchange]
    log.info("Downloading symbol master %s", url)
    resp = requests.get(url, timeout=60)
    resp.raise_for_status()
    rows = parse_master(resp.content.decode("utf-8", errors="replace"), exchange)
    if len(rows) < 1000:
        raise RuntimeError(f"Symbol master looks truncated ({len(rows)} rows); not applying")

    with pg.connect(retries=5) as conn, conn.cursor() as cur:
        cur.execute("""CREATE TEMP TABLE IF NOT EXISTS instruments_stage (
            symbol TEXT, ticker TEXT, name TEXT, series TEXT, category TEXT, instrument_type SMALLINT,
            isin TEXT, fytoken TEXT, lot_size INTEGER, tick_size DOUBLE PRECISION, exchange TEXT
        ) ON COMMIT DROP""")
        with cur.copy("COPY instruments_stage FROM STDIN") as copy:
            for row in rows:
                copy.write_row(row)
        cur.execute(_MERGE)
        cur.execute(
            "UPDATE instruments SET listed = FALSE, updated_at = now() WHERE exchange = %s AND listed"
            " AND symbol NOT IN (SELECT symbol FROM instruments_stage)", (exchange,))
        delisted = cur.rowcount
        cur.execute("SELECT category, count(*) FROM instruments WHERE listed GROUP BY 1")
        counts = dict(cur.fetchall())
        conn.commit()
    log.info("Symbol master synced: %d instruments (%s), %d marked unlisted", len(rows), counts, delisted)
    return {"instruments": len(rows), "by_category": counts, "unlisted": delisted}


def summary(conn) -> dict:
    rows = conn.execute("""
        SELECT i.category, count(*) AS total, count(s.symbol) FILTER (WHERE s.active) AS subscribed
          FROM instruments i LEFT JOIN subscriptions s USING (symbol)
         WHERE i.listed GROUP BY 1""").fetchall()
    last = conn.execute("SELECT max(updated_at) FROM instruments").fetchone()[0]
    by_cat = {c: {"total": 0, "subscribed": 0} for c in CATEGORIES}
    for cat, total, sub in rows:
        by_cat[cat] = {"total": total, "subscribed": sub}
    return {"by_category": by_cat, "total": sum(v["total"] for v in by_cat.values()),
            "last_sync": last.isoformat() if last else None}


def search(conn, q: str = "", categories: list[str] | None = None, subscribed: str = "all",
           limit: int = 100, offset: int = 0, index: str | None = None) -> tuple[int, list[dict]]:
    where = ["i.listed"]
    params: list = []
    if index:
        where.append("i.symbol IN (SELECT symbol FROM index_members WHERE index_name = %s)")
        params.append(index)
    if q:
        where.append("(i.ticker ILIKE %s OR i.name ILIKE %s OR i.symbol ILIKE %s)")
        like = f"%{q.strip()}%"
        params += [like, like, like]
    if categories:
        where.append("i.category = ANY(%s)")
        params.append(categories)
    if subscribed == "yes":
        where.append("s.active")
    elif subscribed == "no":
        where.append("(s.symbol IS NULL OR NOT s.active)")
    clause = " AND ".join(where)
    total = conn.execute(
        f"SELECT count(*) FROM instruments i LEFT JOIN subscriptions s USING (symbol) WHERE {clause}", params
    ).fetchone()[0]
    # Exact ticker matches first, then alphabetical
    order_q = q.strip().upper() if q else ""
    rows = conn.execute(f"""
        SELECT i.symbol, i.ticker, i.name, i.series, i.category, i.isin, i.lot_size,
               COALESCE(s.active, FALSE), s.backfill_status, s.backfilled_at
          FROM instruments i LEFT JOIN subscriptions s USING (symbol)
         WHERE {clause}
         ORDER BY (i.ticker = %s) DESC, (i.ticker LIKE %s) DESC, i.ticker
         LIMIT %s OFFSET %s""", [*params, order_q, f"{order_q}%", limit, offset]).fetchall()
    keys = ("symbol", "ticker", "name", "series", "category", "isin", "lot_size", "subscribed", "backfill_status",
            "backfilled_at")
    out = [dict(zip(keys, r)) for r in rows]
    for r in out:
        r["backfilled_at"] = r["backfilled_at"].isoformat(timespec="seconds") if r["backfilled_at"] else None
    return total, out


def matching_symbols(conn, q: str = "", categories: list[str] | None = None, cap: int = 5000,
                     index: str | None = None) -> list[dict]:
    """All symbols matching a filter with their subscription state (for 'select all matching')."""
    _, rows = search(conn, q, categories, "all", limit=cap, offset=0, index=index)
    return [{k: r[k] for k in ("symbol", "subscribed", "ticker", "name", "category")} for r in rows]


# ------------------------------------------------------------------ index constituents

INDEX_URLS = {
    "NIFTY 50": "https://www.niftyindices.com/IndexConstituent/ind_nifty50list.csv",
    "NIFTY NEXT 50": "https://www.niftyindices.com/IndexConstituent/ind_niftynext50list.csv",
    "NIFTY BANK": "https://www.niftyindices.com/IndexConstituent/ind_niftybanklist.csv",
}


def sync_index_members() -> dict[str, int]:
    """Refresh index constituents (used as backtest universes). Failures are logged, not raised."""
    out: dict[str, int] = {}
    for index_name, url in INDEX_URLS.items():
        try:
            resp = requests.get(url, timeout=30, headers={"User-Agent": "Mozilla/5.0"})
            resp.raise_for_status()
            rows = list(csv.DictReader(io.StringIO(resp.text)))
            symbols = [f"NSE:{r['Symbol'].strip()}-{(r.get('Series') or 'EQ').strip()}" for r in rows if r.get("Symbol")]
            if len(symbols) < 5:
                raise RuntimeError(f"only {len(symbols)} rows")
            with pg.connect() as conn:
                conn.execute("DELETE FROM index_members WHERE index_name = %s", (index_name,))
                with conn.cursor() as cur:
                    cur.executemany("INSERT INTO index_members (index_name, symbol) VALUES (%s, %s)",
                                    [(index_name, s) for s in symbols])
                conn.commit()
            out[index_name] = len(symbols)
        except Exception as exc:
            log.warning("Index constituents for %s not updated: %s", index_name, exc)
    if out:
        log.info("Index constituents synced: %s", out)
    return out


def index_counts(conn) -> list[dict]:
    """Indices with how many of their members are listed and how many are already subscribed."""
    rows = conn.execute("""
        SELECT m.index_name, count(*), count(*) FILTER (WHERE s.active)
          FROM index_members m JOIN instruments i ON i.symbol = m.symbol AND i.listed
          LEFT JOIN subscriptions s ON s.symbol = m.symbol
         GROUP BY 1 ORDER BY 1""").fetchall()
    return [{"name": n, "total": t, "subscribed": sub} for n, t, sub in rows]


def index_members(conn) -> dict[str, list[str]]:
    rows = conn.execute("SELECT index_name, symbol FROM index_members ORDER BY 1, 2").fetchall()
    out: dict[str, list[str]] = {}
    for name, sym in rows:
        out.setdefault(name, []).append(sym)
    return out
