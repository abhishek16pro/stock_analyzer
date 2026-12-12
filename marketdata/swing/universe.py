"""Swing Lab universe: NSE stocks with F&O contracts, plus the indices used as benchmarks and regime inputs.

Fyers publishes only today's F&O list. `fo_universe` keeps first_seen / last_seen per stock from the first sync
onward, so point-in-time membership exists from then on. Back-tests over earlier years use today's list, which
is survivorship-biased (stocks that were dropped from F&O or delisted are missing); reports say so.
"""
from __future__ import annotations

import csv
import io
import logging
from datetime import date

import requests

from ..db import postgres as pg

log = logging.getLogger(__name__)

FO_MASTER_URL = "https://public.fyers.in/sym_details/NSE_FO.csv"
_STOCK_FUTURE_TYPE = 13          # Fyers NSE_FO instrument type of stock futures (11 = index futures)
MIN_UNDERLYINGS = 100            # fewer = truncated download, not applied

BENCHMARK = "NSE:NIFTY50-INDEX"
INDICES = {
    # benchmarks and regime
    "NSE:NIFTY50-INDEX": "NIFTY 50", "NSE:NIFTY500-INDEX": "NIFTY 500", "NSE:NIFTYBANK-INDEX": "NIFTY BANK",
    "NSE:INDIAVIX-INDEX": "INDIA VIX", "NSE:NIFTY100-INDEX": "NIFTY 100", "NSE:NIFTYMIDCAP100-INDEX": "NIFTY MIDCAP 100",
    # sectors
    "NSE:NIFTYIT-INDEX": "IT", "NSE:NIFTYAUTO-INDEX": "Auto", "NSE:NIFTYPHARMA-INDEX": "Pharma",
    "NSE:NIFTYFMCG-INDEX": "FMCG", "NSE:NIFTYMETAL-INDEX": "Metal", "NSE:NIFTYENERGY-INDEX": "Energy",
    "NSE:NIFTYREALTY-INDEX": "Realty", "NSE:NIFTYPSUBANK-INDEX": "PSU Bank", "NSE:NIFTYPVTBANK-INDEX": "Private Bank",
    "NSE:FINNIFTY-INDEX": "Financial Services", "NSE:NIFTYMEDIA-INDEX": "Media", "NSE:NIFTYINFRA-INDEX": "Infra",
    "NSE:NIFTYHEALTHCARE-INDEX": "Healthcare", "NSE:NIFTYOILANDGAS-INDEX": "Oil & Gas",
    "NSE:NIFTYCONSRDURBL-INDEX": "Consumer Durables", "NSE:NIFTYCOMMODITIES-INDEX": "Commodities",
    "NSE:NIFTYCPSE-INDEX": "CPSE",
}


def parse_fo_master(text: str) -> dict[str, int | None]:
    """root -> lot size of its stock futures (nearest listed contract)."""
    out: dict[str, tuple[int, int | None]] = {}
    for rec in csv.reader(io.StringIO(text)):
        if len(rec) < 14 or not rec[9].endswith("FUT"):
            continue
        try:
            if int(rec[2]) != _STOCK_FUTURE_TYPE:
                continue
            expiry = int(float(rec[8]))
        except ValueError:
            continue
        root = rec[13].strip()
        try:
            lot = int(float(rec[3]))
        except ValueError:
            lot = None
        if root and (root not in out or expiry < out[root][0]):
            out[root] = (expiry, lot)
    return {r: v[1] for r, v in out.items()}


def sync(today: date | None = None) -> dict:
    """Download the F&O master and update `fo_universe` (new stocks added, dropped stocks marked inactive)."""
    today = today or date.today()
    resp = requests.get(FO_MASTER_URL, timeout=60)
    resp.raise_for_status()
    lots = parse_fo_master(resp.content.decode("utf-8", errors="replace"))
    if len(lots) < MIN_UNDERLYINGS:
        raise RuntimeError(f"F&O master looks truncated ({len(lots)} underlyings); not applying")
    with pg.connect() as conn:
        known = {r[0] for r in conn.execute("SELECT symbol FROM instruments WHERE listed").fetchall()}
        rows = [(f"NSE:{root}-EQ", root, lot) for root, lot in sorted(lots.items()) if f"NSE:{root}-EQ" in known]
        missing = sorted(set(lots) - {r[1] for r in rows})
        for sym, root, lot in rows:
            conn.execute(
                "INSERT INTO fo_universe (symbol, root, lot_size, first_seen, last_seen, active)"
                " VALUES (%s, %s, %s, %s, %s, TRUE) ON CONFLICT (symbol) DO UPDATE SET"
                " lot_size = EXCLUDED.lot_size, last_seen = EXCLUDED.last_seen, active = TRUE",
                (sym, root, lot, today, today))
        dropped = conn.execute(
            "UPDATE fo_universe SET active = FALSE WHERE active AND NOT (symbol = ANY(%s))",
            ([r[0] for r in rows],)).rowcount
        conn.commit()
    if missing:
        log.warning("F&O underlyings without an NSE equity symbol: %s", ", ".join(missing))
    log.info("F&O universe: %d stocks (%d dropped since last sync)", len(rows), dropped)
    return {"stocks": len(rows), "dropped": dropped, "unmapped": missing}


def stocks(conn, active_only: bool = True) -> list[str]:
    q = "SELECT symbol FROM fo_universe" + (" WHERE active" if active_only else "") + " ORDER BY symbol"
    return [r[0] for r in conn.execute(q).fetchall()]


def lot_sizes(conn) -> dict[str, int | None]:
    return dict(conn.execute("SELECT symbol, lot_size FROM fo_universe").fetchall())


def research_symbols(conn) -> list[str]:
    """Everything the Swing Lab needs daily candles for."""
    return stocks(conn) + list(INDICES)
