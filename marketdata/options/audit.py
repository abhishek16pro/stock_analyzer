"""P0 data audit (Strategy.md section 2 and 22): what exists, what is missing, what each gap means for research.

Checks the database (instruments, candle ranges per resolution, gaps against the NIFTY 50 calendar, point-in-time
F&O membership, stored option prices and their liquidity by year, chain snapshots, sectors) and probes Fyers live:
an active option contract's daily and 1-minute history, an expired contract (ordinary history API, which refuses it,
and the Prime Expired F&O Data API, which serves it), and the option chain's fields.
The report is stored in opt_audits; the latest one is shown on the Options Lab's Data audit tab.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timedelta

from ..config import IST
from ..db import postgres as pg
from ..swing import membership, universe
from . import bhav, chain

log = logging.getLogger(__name__)

GAP_FROM = date(2016, 1, 1)


def _stock_data(conn) -> dict:
    res = [{"resolution": r[0], "symbols": r[1], "rows": r[2], "first": str(r[3]), "last": str(r[4])}
           for r in conn.execute("SELECT resolution, count(DISTINCT symbol), count(*), min(ts)::date, max(ts)::date"
                                 " FROM candles GROUP BY 1 ORDER BY 1").fetchall()]
    fo = universe.stocks(conn)
    cal = [d for d in membership._trading_days(conn) if d >= GAP_FROM]
    rows = conn.execute(
        "SELECT symbol, min((ts AT TIME ZONE 'Asia/Kolkata')::date), max((ts AT TIME ZONE 'Asia/Kolkata')::date),"
        " count(*) FILTER (WHERE ts >= %s) FROM candles WHERE resolution = 'D' AND symbol = ANY(%s) GROUP BY 1",
        (GAP_FROM, fo)).fetchall()
    gaps, starts = [], {}
    for sym, first, last, n in rows:
        a = max(first, GAP_FROM)
        exp = sum(1 for d in cal if a <= d <= last)
        miss = exp - n
        starts[first.year] = starts.get(first.year, 0) + 1
        if miss > 0:
            gaps.append({"symbol": sym, "missing_sessions": miss, "expected": exp, "first": str(first), "last": str(last)})
    gaps.sort(key=lambda g: -g["missing_sessions"])
    stale = [r[0] for r in rows if r[2] < cal[-1] - timedelta(days=7)] if cal else []
    minute = conn.execute("SELECT count(DISTINCT symbol) FROM candles WHERE resolution = '1' AND symbol = ANY(%s)",
                          (fo,)).fetchone()[0]
    idx = [{"symbol": s, "name": nm, "first": str(a) if a else None, "last": str(b) if b else None}
           for s, nm in universe.INDICES.items()
           for a, b in [conn.execute("SELECT min(ts)::date, max(ts)::date FROM candles WHERE resolution = 'D'"
                                     " AND symbol = %s", (s,)).fetchone()]]
    return {"by_resolution": res, "fo_stocks": len(fo), "fo_with_daily": len(rows), "fo_with_1min": minute,
            "daily_first_year_histogram": dict(sorted(starts.items())),
            "gaps_since": str(GAP_FROM), "stocks_with_gaps": len(gaps), "worst_gaps": gaps[:15],
            "missing_session_total": sum(g["missing_sessions"] for g in gaps), "stale_stocks": stale,
            "calendar_sessions_since_2016": len(cal), "indices": idx}


def _membership(conn) -> dict:
    r = conn.execute("SELECT count(DISTINCT cycle_start), count(DISTINCT symbol), min(cycle_start), max(cycle_start)"
                     " FROM fo_membership").fetchone()
    ex = membership.ex_members(conn)
    return {"cycles": r[0], "distinct_members": r[1], "first_cycle": str(r[2]) if r[2] else None,
            "last_cycle": str(r[3]) if r[3] else None, "former_members_priced": len(ex["listed"]),
            "former_members_unpriced": len(ex["unlisted"]),
            "unpriced_examples": sorted(ex["unlisted"])[:12]}


def _options(conn) -> dict:
    cov = bhav.coverage(conn)
    if not cov["days"]:
        return {"coverage": cov}
    per_year = [{"year": int(r[0]), "days": r[1], "option_rows": r[2], "stocks_per_day": round(float(r[3]), 1),
                 "traded_rows_pct": round(float(r[4]) * 100, 1)}
                for r in conn.execute(
                    "SELECT extract(year FROM trade_date) y, count(DISTINCT trade_date), count(*),"
                    " count(DISTINCT (symbol, trade_date))::float / count(DISTINCT trade_date),"
                    " avg((contracts > 0)::int) FROM opt_eod GROUP BY 1 ORDER BY 1").fetchall()]
    # liquidity of the call a simple rule would buy: nearest expiry, strike nearest the underlying
    atm = [{"year": int(r[0]), "stock_days": r[1], "median_contracts": r[2], "pct_ge_50": round(float(r[3]) * 100, 1),
            "pct_ge_200": round(float(r[4]) * 100, 1), "pct_ge_1000": round(float(r[5]) * 100, 1),
            "median_premium_pct_of_spot": round(float(r[6]), 2)}
           for r in conn.execute("""
        WITH near AS (
            SELECT e.symbol, e.trade_date, min(e.expiry) AS expiry FROM opt_eod e
            WHERE e.opt_type = 'CE' AND e.expiry > e.trade_date GROUP BY 1, 2),
        atm AS (
            SELECT DISTINCT ON (e.symbol, e.trade_date) e.symbol, e.trade_date, e.contracts, e.close, u.spot
            FROM opt_eod e JOIN near n USING (symbol, trade_date, expiry)
            JOIN opt_underlying u ON u.symbol = e.symbol AND u.trade_date = e.trade_date
            WHERE e.opt_type = 'CE' AND u.spot > 0
            ORDER BY e.symbol, e.trade_date, abs(e.strike - u.spot))
        SELECT extract(year FROM trade_date), count(*), percentile_cont(0.5) WITHIN GROUP (ORDER BY contracts),
               avg((contracts >= 50)::int), avg((contracts >= 200)::int), avg((contracts >= 1000)::int),
               percentile_cont(0.5) WITHIN GROUP (ORDER BY close / spot * 100)
        FROM atm GROUP BY 1 ORDER BY 1""").fetchall()]
    src = dict(conn.execute("SELECT lot_source || '/' || spot_source, count(*) FROM opt_underlying GROUP BY 1").fetchall())
    missing = [str(r[0]) for r in conn.execute("SELECT trade_date FROM opt_bhav_log WHERE status = 'missing'"
                                               " ORDER BY 1").fetchall()]
    return {"coverage": cov, "per_year": per_year, "atm_call_liquidity": atm, "lot_and_spot_sources": src,
            "missing_days": missing[:50],
            "kept": f"two nearest expiries, strikes within ±{int(bhav.OPTION_BAND * 100)}% of the underlying, rows with "
                    "contracts traded or open interest"}


def probe_fyers() -> dict:
    """Live check of what Fyers serves for options (a few API calls)."""
    from ..auth import get_fyers
    out: dict = {"checked_at": datetime.now(IST).isoformat(timespec="seconds")}
    try:
        f = get_fyers()
        q = f.quotes(data={"symbols": "NSE:RELIANCE-EQ"})
        spot = q["d"][0]["v"]["lp"]
        oc = f.optionchain(data={"symbol": "NSE:RELIANCE-EQ", "strikecount": 1, "timestamp": ""})
        data = oc.get("data") or {}
        opts = [c for c in data.get("optionsChain") or [] if c.get("option_type") == "CE"]
        out["option_chain"] = {"ok": oc.get("s") == "ok", "fields": sorted(opts[0].keys()) if opts else [],
                               "expiries": [e["date"] for e in data.get("expiryData") or []],
                               "greeks": any("delta" in c or "iv" in c for c in opts), "india_vix": bool(data.get("indiavixData"))}
        sym = opts[0]["symbol"] if opts else None
        today = datetime.now(IST).date()
        if sym:
            def h(s, res, a, b):
                r = f.history(data={"symbol": s, "resolution": res, "date_format": "1", "range_from": str(a),
                                    "range_to": str(b), "cont_flag": "1", "oi_flag": "1"})
                c = r.get("candles") or []
                return {"status": r.get("s"), "code": r.get("code"), "candles": len(c),
                        "first": datetime.fromtimestamp(c[0][0], IST).date().isoformat() if c else None,
                        "has_oi": bool(c and len(c[0]) > 6)}
            out["active_contract"] = {"symbol": sym, "daily": h(sym, "D", today - timedelta(days=200), today),
                                      "minute_1": h(sym, "1", today - timedelta(days=10), today)}
            months = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()
            m = re.search(r"(\d{2})(" + "|".join(months) + ")", sym[4:])
            exp_sym = sym
            if m:
                yy, mi = int(m.group(1)), months.index(m.group(2))
                yy, mi = (yy - 1, 11) if mi == 0 else (yy, mi - 1)
                exp_sym = sym[:4] + sym[4:].replace(m.group(0), f"{yy:02d}{months[mi]}", 1)
            out["expired_contract"] = {"symbol": exp_sym, "daily": h(exp_sym, "D", today - timedelta(days=120), today)}
            try:                                      # Prime: Expired F&O Data API (fyers-apiv3 >= 3.3)
                r = f.fno_historical_data(data={"symbol": exp_sym, "resolution": "1D", "date_format": "1",
                                                "range_from": str(today - timedelta(days=75)), "range_to": str(today),
                                                "include_oi": "1", "include_greeks": "1"})
                c = r.get("candles") or []
                out["expired_api"] = {"symbol": exp_sym, "status": r.get("s"), "code": r.get("code"), "candles": len(c),
                                      "columns": r.get("columns") or [], "message": str(r.get("message") or "")[:120]}
            except Exception as exc:
                out["expired_api"] = {"symbol": exp_sym, "status": "error", "message": f"{type(exc).__name__}: {exc}"}
        out["spot"] = spot
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def gaps_and_proposals(rep: dict) -> list[dict]:
    o = rep["options"].get("coverage", {})
    snaps = rep["chain"].get("snapshots", 0)
    return [
        {"dataset": "Historical stock option OHLC / volume / OI (incl. expired contracts)",
         "status": "available" if o.get("days") else "missing",
         "source": "NSE F&O bhavcopy (daily, from 2020; can go back to 2000 with --start)",
         "note": "The backtest's price source. Fyers' Expired F&O Data API (Prime) serves the same contracts; "
                 "`options fyers-check` compares the two (identical OHLC except the close definition before Jul 2024)."},
        {"dataset": "Historical option bid/ask", "status": "not available",
         "source": "Fyers option chain snapshots, collected from now on" + (f" ({snaps} snapshots so far)" if snaps else ""),
         "note": "Backtests use a liquidity-tiered spread model calibrated on the snapshots; reports show 0.5x / 2x slippage."},
        {"dataset": "Intraday option candles for expired contracts", "status": "available (Fyers Prime, on demand)",
         "source": "Fyers Expired F&O Data API: 5 s to 240 min bars with OI, IV, Greeks, NSE from Oct 2018",
         "note": "Fetched per contract (rate-limited) into opt_fyers_bars; `options fyers-exec` re-prices every trade "
                 "of the final experiments from 15-minute bars. Not bulk-downloaded: ~1M contracts would exceed quotas."},
        {"dataset": "Greeks / implied volatility", "status": "computed",
         "source": "Black-Scholes from option close, underlying, days to expiry (r = 6.5%)",
         "note": "Fyers' live chain carries no Greeks; its expired-data API returns IV / Greeks per bar. The backtest "
                 "computes its own from the stored closes."},
        {"dataset": "Underlying (unadjusted) price per day", "status": "available",
         "source": "UndrlygPric in UDiFF bhavcopies (from Jul 2024); before: near futures close discounted for carry",
         "note": "Strike selection uses unadjusted prices; signals use split-adjusted Fyers candles."},
        {"dataset": "Lot sizes", "status": "available (inferred before Jul 2024)",
         "source": "UDiFF NewBrdLotQty; older: futures traded value / (contracts x price), snapped",
         "note": "Within ~0.5% of the true lot; affects Rs sizing only, not % returns."},
        {"dataset": "Point-in-time F&O membership", "status": "available",
         "source": "NSE bhavcopy per expiry cycle since 2008 (Swing Lab)",
         "note": f"{rep['membership'].get('former_members_unpriced')} former members have no prices on Fyers (delisted / merged)."},
        {"dataset": "Sector classification", "status": "available (today's)",
         "source": "NIFTY 500 industry list", "note": "Not point in time; sector changes are rare but exist."},
        {"dataset": "Delivery volume", "status": "missing",
         "source": "NSE CM bhavcopy (sec_bhavdata_full, DELIV_QTY), daily since 2020",
         "note": "Not yet collected; proposal: same downloader pattern as bhav.py."},
        {"dataset": "Market capitalisation history", "status": "missing", "source": "no reliable free source",
         "note": "Liquidity (traded value) filters are used instead."},
        {"dataset": "Intraday stock candles for all F&O stocks", "status": "partial",
         "source": f"Fyers 1-minute (Prime: from 2020); {rep['stocks']['fo_with_1min']} of {rep['stocks']['fo_stocks']} stored",
         "note": "Needed for intraday entry models (option side: Fyers expired-data API)."},
    ]


def run(probe: bool = True) -> dict:
    with pg.connect() as conn:
        rep = {"generated_at": datetime.now(IST).isoformat(timespec="seconds")}
        inst = dict(conn.execute("SELECT category, count(*) FROM instruments WHERE listed GROUP BY 1").fetchall())
        rep["instruments"] = inst
        rep["stocks"] = _stock_data(conn)
        rep["membership"] = _membership(conn)
        rep["options"] = _options(conn)
        sn = conn.execute("SELECT count(DISTINCT snap_ts), count(*), min(snap_ts)::text, max(snap_ts)::text"
                          " FROM opt_chain_snapshots").fetchone()
        rep["chain"] = {"snapshots": sn[0], "rows": sn[1], "first": sn[2], "last": sn[3],
                        "spreads": chain.spread_stats(conn)}
        sec = conn.execute("SELECT count(*) FROM opt_sectors").fetchone()[0]
        fo_sec = conn.execute("SELECT count(*) FROM fo_universe f JOIN opt_sectors s USING (symbol)"
                              " WHERE f.active").fetchone()[0]
        rep["sectors"] = {"classified": sec, "fo_classified": fo_sec}
    rep["fyers_probe"] = probe_fyers() if probe else None
    rep["gaps"] = gaps_and_proposals(rep)
    o = rep["options"].get("coverage", {})
    rep["conclusion"] = [
        f"Stock daily candles: {rep['stocks']['fo_with_daily']}/{rep['stocks']['fo_stocks']} F&O stocks, from 1998; "
        f"{rep['stocks']['stocks_with_gaps']} stocks have missing sessions since {GAP_FROM} "
        f"({rep['stocks']['missing_session_total']} in total).",
        f"Option prices: {o.get('days', 0)} sessions ({o.get('first')} → {o.get('last')}), {o.get('rows', 0):,} rows: "
        "option P&L can be backtested on DAILY bars with real premiums.",
        "Not available: historical bid/ask, delivery-volume features. Intraday option bars come from Fyers' Expired "
        "F&O Data API per contract (used to check execution, not for the search).",
        "Strategy research runs signal at the close → entry at the next open, priced on the actual option.",
    ]
    with pg.connect() as conn:
        conn.execute("INSERT INTO opt_audits (report) VALUES (%s)", (json.dumps(rep, default=str),))
        conn.commit()
    return rep


def latest(conn) -> dict | None:
    r = conn.execute("SELECT report FROM opt_audits ORDER BY id DESC LIMIT 1").fetchone()
    return r[0] if r else None
