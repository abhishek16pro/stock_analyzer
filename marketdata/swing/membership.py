"""Point-in-time F&O membership: which stocks had stock futures in each monthly expiry cycle.

Today's F&O list applied to the past is biased twice: stocks that were dropped (often after collapsing) are
missing, and stocks that joined later (often after rising) are included before they were tradable in F&O.
This module rebuilds the list as it was, from NSE's own F&O bhavcopies:

  - one bhavcopy per expiry cycle, from the first session after the previous expiry (the cycle start): every
    stock with a stock-futures contract (FUTSTK / STF) that day was tradable in F&O during the cycle. Additions
    and exclusions are announced by NSE circulars weeks ahead, so using the cycle's list on its signal days
    is not look-ahead.
  - symbols are mapped to today's ticker through NSE's symbol-change list (e.g. ZOMATO -> ETERNAL).
  - former members that Fyers still lists get their daily candles through the existing collector; members
    Fyers cannot serve (delisted, merged) are reported as the remaining gap.

Files come from nsearchives.nseindia.com (about 230 small zips, no Fyers API calls).
"""
from __future__ import annotations

import csv
import io
import logging
import time
import warnings
import zipfile
from datetime import date, datetime

import numpy as np
import requests

from ..config import IST
from ..db import postgres as pg
from . import universe
from .expiry import ExpiryCalendar

log = logging.getLogger(__name__)

FIRST_CYCLE = date(2008, 1, 1)
BHAV_OLD = "https://nsearchives.nseindia.com/content/historical/DERIVATIVES/{y}/{mon}/fo{d:02d}{mon}{y}bhav.csv.zip"
BHAV_NEW = "https://nsearchives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_{ymd}_F_0000.csv.zip"
UDIFF_FROM = date(2024, 7, 8)          # NSE switched the F&O bhavcopy to the UDiFF format on this day
SYMBOL_CHANGES = "https://nsearchives.nseindia.com/content/equities/symbolchange.csv"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/124.0 Safari/537.36", "Accept": "*/*"}
PAUSE_SEC = 0.4                        # between NSE requests
EX_MEMBER_START = date(2007, 1, 1)     # daily history for former members: 3 years before the research start


def bhav_url(d: date) -> str:
    if d >= UDIFF_FROM:
        return BHAV_NEW.format(ymd=d.strftime("%Y%m%d"))
    return BHAV_OLD.format(y=d.year, mon=d.strftime("%b").upper(), d=d.day)


def _get(session: requests.Session, url: str) -> bytes | None:
    for attempt in range(3):
        try:
            r = session.get(url, headers=HEADERS, timeout=60)
        except requests.RequestException as exc:
            log.warning("%s: %s (retrying)", url, exc)
            time.sleep(2 + attempt * 3)
            continue
        if r.status_code == 404:
            return None
        if r.status_code == 200:
            return r.content
        log.warning("%s: HTTP %s (retrying)", url, r.status_code)
        time.sleep(2 + attempt * 3)
    raise RuntimeError(f"NSE archive unavailable: {url}")


def parse_bhav(raw: bytes) -> dict[str, tuple[float, float]]:
    """NSE symbol -> (near-month futures close, near-month traded value in Rs) for every stock future."""
    z = zipfile.ZipFile(io.BytesIO(raw))
    rows = list(csv.reader(io.TextIOWrapper(z.open(z.namelist()[0]), encoding="utf-8", errors="replace")))
    head = [h.strip() for h in rows[0]]
    if "INSTRUMENT" in head:              # old format
        ix = {k: head.index(k) for k in ("INSTRUMENT", "SYMBOL", "EXPIRY_DT", "CLOSE", "VAL_INLAKH")}
        typ, sym, exp, cls, val, kind, mult = (ix["INSTRUMENT"], ix["SYMBOL"], ix["EXPIRY_DT"], ix["CLOSE"],
                                               ix["VAL_INLAKH"], "FUTSTK", 1e5)
        parse_exp = lambda s: datetime.strptime(s.strip(), "%d-%b-%Y").date()
    else:                                 # UDiFF
        ix = {k: head.index(k) for k in ("FinInstrmTp", "TckrSymb", "XpryDt", "ClsPric", "TtlTrfVal")}
        typ, sym, exp, cls, val, kind, mult = (ix["FinInstrmTp"], ix["TckrSymb"], ix["XpryDt"], ix["ClsPric"],
                                               ix["TtlTrfVal"], "STF", 1.0)
        parse_exp = lambda s: date.fromisoformat(s.strip())
    best: dict[str, tuple[date, float, float]] = {}
    for r in rows[1:]:
        if len(r) <= max(ix.values()) or r[typ].strip() != kind:
            continue
        s = r[sym].strip()
        try:
            e = parse_exp(r[exp])
            c = float(r[cls])
            v = float(r[val] or 0) * mult
        except ValueError:
            continue
        if s not in best or e < best[s][0]:
            best[s] = (e, c, v)
    return {s: (c, v) for s, (_, c, v) in best.items()}


def parse_symbol_changes(text: str) -> list[tuple[date, str, str]]:
    out = []
    for r in csv.reader(io.StringIO(text)):
        if len(r) < 4:
            continue
        try:
            d = datetime.strptime(r[3].strip(), "%d-%b-%Y").date()
        except ValueError:
            continue
        old, new = r[1].strip(), r[2].strip()
        if old and new and old != new:
            out.append((d, old, new))
    return sorted(out)


def current_symbol(sym: str, seen: date, changes: list[tuple[date, str, str]]) -> str:
    """Follow every rename that happened after `seen` (A -> B -> C)."""
    for d, old, new in changes:
        if d > seen and old == sym:
            sym = new
    return sym


def _trading_days(conn) -> list[date]:
    rows = conn.execute("SELECT DISTINCT (ts AT TIME ZONE 'Asia/Kolkata')::date FROM candles"
                        " WHERE symbol = %s AND resolution = 'D' ORDER BY 1", (universe.BENCHMARK,)).fetchall()
    return [r[0] for r in rows]


def cycles(days: list[date], since: date = FIRST_CYCLE) -> list[tuple[date, date]]:
    """(cycle start, cycle expiry) for every cycle that has started: start = the session after the previous
    expiry."""
    cal = ExpiryCalendar(days)
    out = []
    for k in range(1, len(cal.expiries)):
        i = int(cal.exp_idx[k - 1]) + 1
        if i < len(days) and days[i] >= since:
            out.append((days[i], cal.expiries[k]))
    return out


def sync(since: date = FIRST_CYCLE, progress=None) -> dict:
    """Load every cycle not yet stored. Idempotent; the current cycle is loaded once it has started."""
    session = requests.Session()
    changes = parse_symbol_changes(_get(session, SYMBOL_CHANGES).decode("latin-1"))
    with pg.connect(retries=5) as conn:
        days = _trading_days(conn)
        have = {r[0] for r in conn.execute("SELECT DISTINCT cycle_start FROM fo_membership").fetchall()}
        todo = [(s, e) for s, e in cycles(days, since) if s not in have]
        loaded, missing = 0, []
        for n, (start, expiry_day) in enumerate(todo, 1):
            i = days.index(start)
            got = None
            for d in days[i:i + 3]:                      # the file can be missing for a day: try the next ones
                raw = _get(session, bhav_url(d))
                time.sleep(PAUSE_SEC)
                if raw:
                    got = (d, parse_bhav(raw))
                    break
            if not got or len(got[1]) < 50:
                missing.append(str(start))
                log.warning("cycle %s: no usable F&O bhavcopy", start)
                continue
            d, fut = got
            conn.cursor().executemany(
                "INSERT INTO fo_membership (cycle_start, cycle_expiry, bhav_date, nse_symbol, symbol, fut_close,"
                " fut_value) VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                [(start, expiry_day, d, s, f"NSE:{current_symbol(s, d, changes)}-EQ", c, v)
                 for s, (c, v) in sorted(fut.items())])
            conn.commit()
            loaded += 1
            log.info("[%d/%d] cycle %s (expiry %s): %d stocks", n, len(todo), start, expiry_day, len(fut))
            if progress:
                progress(n, len(todo), str(start))
    return {"cycles_loaded": loaded, "cycles_missing": missing, "symbol_changes": len(changes)}


def ex_members(conn) -> dict:
    """Former members (not in today's list), split by whether Fyers still lists them."""
    current = set(universe.stocks(conn, active_only=False))
    rows = conn.execute("SELECT symbol, min(cycle_start), max(cycle_start), count(*) FROM fo_membership"
                        " GROUP BY symbol").fetchall()
    listed = {r[0] for r in conn.execute("SELECT symbol FROM instruments WHERE listed").fetchall()}
    former = {r[0]: (r[1], r[2], r[3]) for r in rows if r[0] not in current}
    return {"listed": sorted(s for s in former if s in listed),
            "unlisted": {s: former[s] for s in sorted(former) if s not in listed}}


def download_ex_members(fetcher=None, progress=None) -> dict:
    from .download import download
    with pg.connect() as conn:
        ex = ex_members(conn)
    res = download(ex["listed"], start=EX_MEMBER_START, fetcher=fetcher, progress=progress) if ex["listed"] else {}
    return {"downloaded": res, "not_on_fyers": len(ex["unlisted"])}


def panel_symbols(conn) -> list[str]:
    """Stocks of the point-in-time panel: today's list + former members that have daily candles."""
    with_data = {r[0] for r in conn.execute(
        "SELECT DISTINCT symbol FROM fo_membership m WHERE EXISTS (SELECT 1 FROM candles c"
        " WHERE c.symbol = m.symbol AND c.resolution = 'D')").fetchall()}
    return sorted(set(universe.stocks(conn)) | with_data)


def fingerprint(conn) -> str:
    r = conn.execute("SELECT count(*), max(cycle_start) FROM fo_membership").fetchone()
    return f"{r[0]}|{r[1]}"


def mask(conn, days: list[date], symbols: list[str]) -> np.ndarray:
    """(T, N) bool: stock j was in F&O in the cycle that contains day t. Days before the first stored cycle
    use the first cycle's list."""
    rows = conn.execute("SELECT cycle_start, symbol FROM fo_membership").fetchall()
    col = {s: j for j, s in enumerate(symbols)}
    starts = sorted({r[0] for r in rows})
    if not starts:
        raise RuntimeError("no F&O membership stored: run `python -m marketdata swing membership` first")
    by_cycle: dict[date, list[int]] = {}
    for s, sym in rows:
        if sym in col:
            by_cycle.setdefault(s, []).append(col[sym])
    out = np.zeros((len(days), len(symbols)), bool)
    k = 0
    for t, d in enumerate(days):
        while k + 1 < len(starts) and starts[k + 1] <= d:
            k += 1
        out[t, by_cycle.get(starts[k], [])] = True
    return out


def coverage(conn) -> dict:
    """How much of each cycle's F&O list has price data, by year."""
    rows = conn.execute(
        "SELECT extract(year FROM cycle_start)::int, count(*),"
        " count(*) FILTER (WHERE EXISTS (SELECT 1 FROM candles c WHERE c.symbol = m.symbol AND c.resolution = 'D'"
        "   AND c.ts >= m.cycle_start - interval '400 days' AND c.ts < m.cycle_start + interval '5 days'))"
        " FROM fo_membership m GROUP BY 1 ORDER BY 1").fetchall()
    return {y: {"member_cycles": n, "with_prices": k, "pct": round(k / n * 100, 1)} for y, n, k in rows}


def unpriced_check(conn, top: int = 10, start: date = date(2010, 1, 1), end: date | None = None) -> dict:
    """How much can the members we have no daily prices for matter to a monthly momentum rotation?

    Uses only the stored cycle-start near-month futures closes (every member, priced or not): each cycle, rank
    the members with 13 monthly closes by 12-1 month momentum, take the top `top` above their 10-cycle average
    (a rough 200-day trend filter), and hold them to the next cycle start. Futures closes are NOT adjusted for
    splits / bonuses: a cycle-to-cycle ratio below 0.45 or above 2.2 is treated as a corporate action and
    dropped (this can also drop a genuine crash, so the loss of the unpriced picks is a lower bound)."""
    rows = conn.execute("SELECT cycle_start, symbol, fut_close FROM fo_membership WHERE fut_close > 0"
                        " ORDER BY cycle_start").fetchall()
    with_data = {r[0] for r in conn.execute(
        "SELECT DISTINCT symbol FROM fo_membership m WHERE EXISTS (SELECT 1 FROM candles c"
        " WHERE c.symbol = m.symbol AND c.resolution = 'D')").fetchall()}
    cyc = sorted({r[0] for r in rows})
    syms = sorted({r[1] for r in rows})
    ci, si = {d: k for k, d in enumerate(cyc)}, {s: j for j, s in enumerate(syms)}
    px = np.full((len(cyc), len(syms)), np.nan)
    for d, s, c in rows:
        px[ci[d], si[s]] = c
    ratio = px[1:] / px[:-1]
    bad = (ratio < 0.45) | (ratio > 2.2)
    lr = np.where(bad, np.nan, np.log(ratio))              # (K-1, N): return from cycle k to k+1
    priced = np.array([s in with_data for s in syms])
    picks, flagged = [], 0
    for k in range(13, len(cyc) - 1):
        if cyc[k] < start or (end and cyc[k] >= end):
            continue
        win = lr[k - 12:k - 1]                               # months k-12 .. k-2 (skip the last one)
        ok = np.isfinite(win).sum(axis=0) >= 10
        mom = np.where(ok, np.nansum(win, axis=0), np.nan)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            trend = px[k] > np.nanmean(px[k - 10:k], axis=0)
        cand = np.isfinite(mom) & np.isfinite(px[k]) & trend & (mom > 0)
        order = [j for j in np.argsort(-np.where(cand, mom, -np.inf)) if cand[j]][:top]
        for j in order:
            nxt = lr[k, j]
            if not np.isfinite(nxt):
                flagged += 1
                continue
            picks.append((cyc[k], syms[j], bool(priced[j]), float(np.expm1(nxt))))
    pr = [p[3] for p in picks if p[2]]
    un = [p for p in picks if not p[2]]
    return {
        "rotations": len({p[0] for p in picks}),
        "picks": len(picks), "unpriced_picks": len(un),
        "unpriced_share_pct": round(len(un) / max(len(picks), 1) * 100, 1),
        "avg_next_month_priced_pct": round(float(np.mean(pr)) * 100, 2) if pr else None,
        "avg_next_month_unpriced_pct": round(float(np.mean([p[3] for p in un])) * 100, 2) if un else None,
        "dropped_as_corporate_action": flagged,
        "unpriced": [(str(d), s.split(":")[1][:-3], round(r * 100, 1)) for d, s, _, r in un],
    }
