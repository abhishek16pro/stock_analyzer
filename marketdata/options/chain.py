"""Fyers live data for the Options Lab: option-chain snapshots and the sector map.

Option-chain snapshots (`opt_chain_snapshots`): bid, ask, LTP, volume and OI of the strikes around the money, for
every active F&O stock, nearest two expiries. History has no bid/ask (the bhavcopy is end-of-day trades only), so
the backtest's spread model is an assumption; these snapshots, collected from now on, are what it is checked
against (audit.py reports the measured spreads by liquidity bucket). Run it near the close on trading days
(`python -m marketdata options chain`, or the Data tab).

Sectors (`opt_sectors`): the NIFTY 500 list's industry for each stock (niftyindices.com). It is TODAY's
classification applied to all history; F&O stocks outside the NIFTY 500 get "Other".
"""
from __future__ import annotations

import csv
import io
import logging
import time
from datetime import date, datetime

import requests

from ..auth import get_fyers
from ..config import IST
from ..db import postgres as pg
from ..swing import universe

log = logging.getLogger(__name__)

STRIKES_EACH_SIDE = 8
PAUSE_SEC = 0.25                 # Fyers Prime allows 10 requests/s; stay well below
NIFTY500_URL = "https://www.niftyindices.com/IndexConstituent/ind_nifty500list.csv"


def _rows(resp: dict, symbol: str, expiry: date, ts: datetime) -> list[tuple]:
    chain = (resp.get("data") or {}).get("optionsChain") or []
    spot = next((c.get("ltp") for c in chain if not c.get("option_type")), None)
    out = []
    for c in chain:
        ot = c.get("option_type")
        if ot not in ("CE", "PE"):
            continue
        out.append((ts, symbol, c["symbol"], expiry, float(c.get("strike_price") or 0), ot, spot, c.get("ltp"),
                    c.get("bid"), c.get("ask"), c.get("volume"), c.get("oi")))
    return out


def snapshot(symbols: list[str] | None = None, progress=None) -> dict:
    """One snapshot of every active F&O stock's chain (nearest two expiries). Returns counts."""
    fyers = get_fyers()
    ts = datetime.now(IST).replace(microsecond=0)
    with pg.connect() as conn:
        symbols = symbols or universe.stocks(conn)
    stored, failed = 0, []
    for n, sym in enumerate(symbols, 1):
        try:
            first = fyers.optionchain(data={"symbol": sym, "strikecount": STRIKES_EACH_SIDE, "timestamp": ""})
            time.sleep(PAUSE_SEC)
            exps = ((first.get("data") or {}).get("expiryData") or [])[:2]
            if first.get("s") != "ok" or not exps:
                failed.append(sym)
                continue
            rows = _rows(first, sym, datetime.strptime(exps[0]["date"], "%d-%m-%Y").date(), ts)
            if len(exps) > 1:
                nxt = fyers.optionchain(data={"symbol": sym, "strikecount": STRIKES_EACH_SIDE,
                                              "timestamp": exps[1]["expiry"]})
                time.sleep(PAUSE_SEC)
                if nxt.get("s") == "ok":
                    rows += _rows(nxt, sym, datetime.strptime(exps[1]["date"], "%d-%m-%Y").date(), ts)
        except Exception as exc:          # one stock failing must not stop the snapshot
            log.warning("option chain %s: %s", sym, exc)
            failed.append(sym)
            continue
        with pg.connect() as conn:
            conn.cursor().executemany(
                "INSERT INTO opt_chain_snapshots (snap_ts, symbol, option, expiry, strike, opt_type, spot, ltp, bid,"
                " ask, volume, oi) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING", rows)
            conn.commit()
        stored += len(rows)
        if progress:
            progress(n, len(symbols), sym)
    log.info("option chain snapshot %s: %d rows, %d stocks failed", ts, stored, len(failed))
    return {"snap_ts": ts.isoformat(), "rows": stored, "stocks": len(symbols) - len(failed), "failed": failed}


def spread_stats(conn) -> dict | None:
    """Measured bid/ask spreads (% of mid) from the snapshots, by contracts traded (volume / lot) and moneyness."""
    rows = conn.execute("""
        WITH s AS (
            SELECT c.symbol, c.opt_type, c.bid, c.ask, c.volume, abs(c.strike / nullif(c.spot, 0) - 1) AS mny,
                   f.lot_size, c.snap_ts
            FROM opt_chain_snapshots c LEFT JOIN fo_universe f ON f.symbol = c.symbol
            WHERE c.bid > 0 AND c.ask > c.bid)
        SELECT CASE WHEN volume / greatest(lot_size, 1) >= 1000 THEN '>=1000'
                    WHEN volume / greatest(lot_size, 1) >= 200 THEN '200-999'
                    WHEN volume / greatest(lot_size, 1) >= 50 THEN '50-199' ELSE '<50' END AS bucket,
               count(*), percentile_cont(0.5) WITHIN GROUP (ORDER BY (ask - bid) / ((ask + bid) / 2)) * 100,
               percentile_cont(0.9) WITHIN GROUP (ORDER BY (ask - bid) / ((ask + bid) / 2)) * 100,
               count(DISTINCT snap_ts)
        FROM s WHERE mny <= 0.05 GROUP BY 1 ORDER BY 1""").fetchall()
    if not rows:
        return None
    return {"near_money_within_5pct": [{"contracts_traded": r[0], "quotes": r[1], "median_spread_pct": round(r[2], 2),
                                        "p90_spread_pct": round(r[3], 2), "snapshots": r[4]} for r in rows]}


def sync_sectors() -> dict:
    resp = requests.get(NIFTY500_URL, timeout=30, headers={"User-Agent": "Mozilla/5.0"})
    resp.raise_for_status()
    rows = [(f"NSE:{r['Symbol'].strip()}-EQ", r["Industry"].strip()) for r in csv.DictReader(io.StringIO(resp.text))
            if r.get("Symbol") and r.get("Industry")]
    if len(rows) < 400:
        raise RuntimeError(f"NIFTY 500 list looks truncated ({len(rows)} rows)")
    with pg.connect() as conn:
        conn.cursor().executemany(
            "INSERT INTO opt_sectors (symbol, industry) VALUES (%s, %s) ON CONFLICT (symbol) DO UPDATE SET"
            " industry = EXCLUDED.industry, updated_at = now()", rows)
        conn.commit()
        fo = set(universe.stocks(conn))
    covered = len(fo & {r[0] for r in rows})
    return {"stocks": len(rows), "fo_covered": covered, "fo_total": len(fo)}


def sectors(conn) -> dict[str, str]:
    return dict(conn.execute("SELECT symbol, industry FROM opt_sectors").fetchall())
