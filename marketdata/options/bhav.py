"""Historical stock-option prices from NSE's daily F&O bhavcopy -> `opt_eod` + `opt_underlying`.

Why the bhavcopy: one file per day lists every contract (about 1,700 requests for 2020 onward), while Fyers serves
expired contracts only through its Prime Expired F&O Data API, one request per contract (fyers_fno.py; about a
million contracts). Its ordinary history API refuses expired symbols ("Invalid symbol"). fyers_fno.crosscheck found
the two sources identical in open / high / low; the CLOSE differs before Jul 2024, where the old bhavcopy format
reports NSE's closing price (volume-weighted last 30 minutes) and Fyers the last trade; UDiFF files (Jul 2024 on)
report the last trade too. No bid/ask in either (see chain.py for live spreads).

Per trading day (the NIFTY 50 calendar) one zip from nsearchives.nseindia.com (old format until 5 Jul 2024, UDiFF
after: membership.bhav_url). Kept from it:
  - stock options (OPTSTK / STO) of the two nearest expiries per stock, strikes within OPTION_BAND of the
    underlying, rows with contracts traded or open interest;
  - one row per stock in opt_underlying: near-month futures close, the underlying price (UDiFF: UndrlygPric;
    older files: futures close discounted for carry at CARRY_RATE, error well under one strike interval), lot size
    (UDiFF: NewBrdLotQty; older files inferred as futures traded value / (contracts x close)).
Prices are unadjusted (as traded): strikes are compared with the unadjusted underlying, never with the
split-adjusted daily candles.
"""
from __future__ import annotations

import csv
import io
import logging
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime

import requests

from ..db import postgres as pg
from ..swing import membership

log = logging.getLogger(__name__)

DEFAULT_START = date(2020, 1, 1)
OPTION_BAND = 0.25          # strikes within +-25% of the underlying
N_EXPIRIES = 2              # nearest two expiries per stock
CARRY_RATE = 0.065          # futures -> spot discount for files without UndrlygPric
WORKERS = 3                 # parallel downloads from the NSE archive (each still paced by membership.PAUSE_SEC)

OLD_COLS = ("INSTRUMENT", "SYMBOL", "EXPIRY_DT", "STRIKE_PR", "OPTION_TYP", "OPEN", "HIGH", "LOW", "CLOSE",
            "SETTLE_PR", "CONTRACTS", "VAL_INLAKH", "OPEN_INT")
NEW_COLS = ("FinInstrmTp", "TckrSymb", "XpryDt", "StrkPric", "OptnTp", "OpnPric", "HghPric", "LwPric", "ClsPric",
            "SttlmPric", "TtlTradgVol", "TtlTrfVal", "OpnIntrst", "UndrlygPric", "NewBrdLotQty")


def _f(s: str) -> float:
    try:
        return float(s) if s and s.strip() else 0.0
    except ValueError:
        return 0.0


def parse(raw: bytes, day: date) -> tuple[list[tuple], list[tuple]]:
    """(option rows, underlying rows) with NSE tickers (not yet mapped to today's symbols).

    option row:     (nse_symbol, expiry, strike, type, open, high, low, close, settle, contracts, oi)
    underlying row: (nse_symbol, fut_expiry, fut_close, spot, spot_source, lot_size, lot_source)
    """
    z = zipfile.ZipFile(io.BytesIO(raw))
    rows = csv.reader(io.TextIOWrapper(z.open(z.namelist()[0]), encoding="utf-8", errors="replace"))
    head = [h.strip() for h in next(rows)]
    udiff = "FinInstrmTp" in head
    cols = NEW_COLS if udiff else OLD_COLS
    ix = {k: head.index(k) for k in cols}
    width = max(ix.values())
    opt_kind, fut_kind = ("STO", "STF") if udiff else ("OPTSTK", "FUTSTK")
    if udiff:
        g = lambda r, k: r[ix[k]]
        names = dict(typ="FinInstrmTp", sym="TckrSymb", exp="XpryDt", strike="StrkPric", ot="OptnTp", o="OpnPric",
                     h="HghPric", l="LwPric", c="ClsPric", s="SttlmPric", n="TtlTradgVol", oi="OpnIntrst")
        parse_exp = lambda s: date.fromisoformat(s.strip())
    else:
        g = lambda r, k: r[ix[k]]
        names = dict(typ="INSTRUMENT", sym="SYMBOL", exp="EXPIRY_DT", strike="STRIKE_PR", ot="OPTION_TYP", o="OPEN",
                     h="HIGH", l="LOW", c="CLOSE", s="SETTLE_PR", n="CONTRACTS", oi="OPEN_INT")
        parse_exp = lambda s: datetime.strptime(s.strip(), "%d-%b-%Y").date()

    futs: dict[str, tuple] = {}            # sym -> (expiry, close, spot, lot, lot_source)
    opts: dict[str, list] = {}
    for r in rows:
        if len(r) <= width:
            continue
        typ = r[ix[names["typ"]]].strip()
        if typ not in (opt_kind, fut_kind):
            continue
        sym = r[ix[names["sym"]]].strip()
        try:
            exp = parse_exp(r[ix[names["exp"]]])
        except ValueError:
            continue
        if typ == fut_kind:
            close = _f(g(r, names["c"])) or _f(g(r, names["s"]))
            if udiff:
                spot = _f(g(r, "UndrlygPric")) or None
                lot = int(_f(g(r, "NewBrdLotQty"))) or None
                lot_src = "bhav"
            else:
                spot, n, val = None, _f(g(r, "CONTRACTS")), _f(g(r, "VAL_INLAKH")) * 1e5
                lot = int(round(val / (n * close))) if n > 0 and close > 0 else None
                lot_src = "inferred"
            if sym not in futs or exp < futs[sym][0]:
                futs[sym] = (exp, close, spot, lot, lot_src)
            continue
        ot = r[ix[names["ot"]]].strip()
        if ot not in ("CE", "PE"):
            continue
        contracts = int(_f(g(r, names["n"])))
        oi = int(_f(g(r, names["oi"])))
        if contracts <= 0 and oi <= 0:
            continue
        opts.setdefault(sym, []).append((exp, _f(g(r, names["strike"])), ot, _f(g(r, names["o"])), _f(g(r, names["h"])),
                                         _f(g(r, names["l"])), _f(g(r, names["c"])), _f(g(r, names["s"])), contracts, oi))

    out_opt, out_und = [], []
    for sym, (fexp, fclose, spot, lot, lot_src) in futs.items():
        src = "bhav"
        if not spot and fclose > 0:
            dte = max((fexp - day).days, 0)
            spot, src = fclose / (1 + CARRY_RATE * dte / 365), "fut_carry"
        out_und.append((sym, fexp, fclose, spot, src, lot, lot_src if lot else None))
        rows_s = opts.get(sym, [])
        if not spot or not rows_s:
            continue
        expiries = sorted({x[0] for x in rows_s if x[0] >= day})[:N_EXPIRIES]
        lo, hi = spot * (1 - OPTION_BAND), spot * (1 + OPTION_BAND)
        for x in rows_s:
            if x[0] in expiries and lo <= x[1] <= hi:
                out_opt.append((sym,) + x)
    return out_opt, out_und


def trading_days(conn, start: date, end: date | None = None) -> list[date]:
    return [d for d in membership._trading_days(conn) if d >= start and (end is None or d <= end)]


def _fetch(session: requests.Session, d: date) -> bytes | None:
    raw = membership._get(session, membership.bhav_url(d))
    time.sleep(membership.PAUSE_SEC)
    return raw


def load_day(conn, d: date, raw: bytes, changes) -> int:
    opt, und = parse(raw, d)
    mapped = {s: f"NSE:{membership.current_symbol(s, d, changes)}-EQ" for s in {r[0] for r in und} | {r[0] for r in opt}}
    conn.execute("DELETE FROM opt_eod WHERE trade_date = %s", (d,))
    conn.execute("DELETE FROM opt_underlying WHERE trade_date = %s", (d,))
    with conn.cursor() as cur:
        with cur.copy("COPY opt_eod (trade_date, symbol, expiry, strike, opt_type, open, high, low, close, settle,"
                      " contracts, oi) FROM STDIN") as cp:
            for r in opt:
                cp.write_row((d, mapped[r[0]]) + r[1:])
        with cur.copy("COPY opt_underlying (trade_date, symbol, nse_symbol, fut_expiry, fut_close, spot, spot_source,"
                      " lot_size, lot_source) FROM STDIN") as cp:
            for r in und:
                cp.write_row((d, mapped[r[0]], r[0]) + r[1:])
    conn.execute("INSERT INTO opt_bhav_log (trade_date, status, rows) VALUES (%s, 'ok', %s) ON CONFLICT (trade_date)"
                 " DO UPDATE SET status = 'ok', rows = EXCLUDED.rows, loaded_at = now()", (d, len(opt)))
    conn.commit()
    return len(opt)


def download(start: date = DEFAULT_START, end: date | None = None, redo: bool = False, progress=None) -> dict:
    """Load every trading day in [start, end] not loaded yet (idempotent). Days whose file NSE does not have
    (holidays missing from the calendar, rare gaps) are logged as 'missing' and retried on the next run."""
    session = requests.Session()
    changes = membership.parse_symbol_changes(membership._get(session, membership.SYMBOL_CHANGES).decode("latin-1"))
    with pg.connect(retries=5) as conn:
        days = trading_days(conn, start, end)
        if not redo:
            have = {r[0] for r in conn.execute("SELECT trade_date FROM opt_bhav_log WHERE status = 'ok'").fetchall()}
            days = [d for d in days if d not in have]
        loaded, rows, missing = 0, 0, []
        t0 = time.time()
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            sessions = [requests.Session() for _ in range(WORKERS)]
            futures = [pool.submit(_fetch, sessions[i % WORKERS], d) for i, d in enumerate(days)]
            for n, (d, fut) in enumerate(zip(days, futures), 1):
                try:
                    raw = fut.result()
                except RuntimeError as exc:
                    log.warning("%s: %s", d, exc)
                    raw = None
                if not raw:
                    missing.append(str(d))
                    conn.execute("INSERT INTO opt_bhav_log (trade_date, status) VALUES (%s, 'missing')"
                                 " ON CONFLICT (trade_date) DO UPDATE SET status = 'missing', loaded_at = now()", (d,))
                    conn.commit()
                    continue
                rows += load_day(conn, d, raw, changes)
                loaded += 1
                if n % 25 == 0 or n == len(days):
                    log.info("options bhavcopy %d/%d (%s), %d option rows, %.0fs", n, len(days), d, rows, time.time() - t0)
                if progress:
                    progress(n, len(days), str(d))
    return {"days_loaded": loaded, "option_rows": rows, "missing": missing}


def coverage(conn) -> dict:
    r = conn.execute("SELECT count(*) FILTER (WHERE status = 'ok'), count(*) FILTER (WHERE status = 'missing'),"
                     " min(trade_date) FILTER (WHERE status = 'ok'), max(trade_date) FILTER (WHERE status = 'ok'),"
                     " sum(rows) FROM opt_bhav_log").fetchone()
    return {"days": r[0], "missing_days": r[1], "first": str(r[2]) if r[2] else None,
            "last": str(r[3]) if r[3] else None, "rows": int(r[4] or 0)}
