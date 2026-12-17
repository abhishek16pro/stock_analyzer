"""Expired stock-option candles from Fyers' Expired F&O Data API (Prime), and two checks built on them.

Fyers' ordinary history API refuses expired contracts ("Invalid symbol"), but Prime adds a separate API for them
(fyers-apiv3 >= 3.3: expiry_dates -> history_underlying_symbols -> fno_historical_data). It serves every expired
NSE contract from Oct 2018: daily bars and intraday bars down to 1 minute (and 5 s), each with OI, IV and Greeks.
Contract symbols use the ticker of that time and the expiry month: NSE:RELIANCE25DEC1560CE, NSE:ASHOKLEY20MAR72.5CE.
`volume` is in shares (contracts x lot).

  crosscheck   a random sample of contracts in opt_eod (NSE bhavcopy), re-fetched as Fyers daily bars and compared
               day by day (OHLC, contracts, OI): are the two sources the same prices?
  execution    every trade of the given experiments re-priced from Fyers 15-minute bars: the daily simulation buys
               at the option's opening print and exits "@open" at the next opening print; one print in a thin
               option can be far from where size could trade. Variants keep each trade's dates, contract, lots,
               exit reason and spread/impact slippage, and change only the fill prices:
                 bhav_daily    the stored trade, recomputed (must equal the stored P&L: checks the arithmetic)
                 fyers_daily   the same rules on Fyers prices (first 15-min open / last 15-min close)
                 first15_avg   opening fills at the 09:15-09:30 bar's typical price (H+L+C)/3, closing fills at the
                               15:15-15:30 bar's typical price
                 enter_0930    opening fills at the close of the first 15-minute bar (wait 15 minutes)
               Premium-stop / target, illiquid and data-end exits keep their stored price (their level depends on
               the entry print; a second-order effect).

Rate limits (Prime): 10/s, 500/min, 500k/day; a third per-minute breach in one day blocks the account until the
next day, so requests are paced well below (PER_SEC, PER_MIN) and the run stops after a second 429.
Every request is logged in opt_fyers_log; a range already fetched (ok or no_data) is never requested again.
"""
from __future__ import annotations

import logging
import random
import re
import time
from collections import defaultdict, deque
from datetime import date, datetime, time as dtime, timedelta

import requests

from ..config import IST
from ..db import postgres as pg
from ..swing import membership
from .costs import OptionCosts
from .metrics import _clustered

log = logging.getLogger(__name__)

PER_SEC, PER_MIN = 5, 240
EXEC_RES = "15"
MON = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")
FIELDS = ("open", "high", "low", "close", "volume", "open_interest", "implied_volatility", "delta", "gamma",
          "theta", "vega")
CONTRACT_RE = re.compile(r"^NSE:(.+?)(\d{2})([A-Z]{3})([\d.]+)(CE|PE)$")
VARIANTS = ("bhav_daily", "fyers_daily", "first15_avg", "enter_0930")


# ------------------------------------------------------------------ client

class Limiter:
    def __init__(self, per_sec: int = PER_SEC, per_min: int = PER_MIN):
        self.per_sec, self.per_min = per_sec, per_min
        self.sec: deque[float] = deque()
        self.min: deque[float] = deque()

    def wait(self) -> None:
        while True:
            now = time.monotonic()
            while self.min and now - self.min[0] >= 60:
                self.min.popleft()
            while self.sec and now - self.sec[0] >= 1:
                self.sec.popleft()
            if len(self.min) < self.per_min and len(self.sec) < self.per_sec:
                self.min.append(now)
                self.sec.append(now)
                return
            pause = (1 - (now - self.sec[0])) if len(self.sec) >= self.per_sec else (60 - (now - self.min[0]))
            time.sleep(max(pause, 0.01))


class Client:
    def __init__(self, fyers=None):
        if fyers is None:
            from ..auth import get_fyers
            fyers = get_fyers()
        self.f = fyers
        self.lim = Limiter()
        self.calls = 0
        self.throttled = 0
        self._contracts: dict[tuple[str, date], dict] = {}

    def _call(self, fn, data: dict) -> dict:
        for attempt in range(4):
            self.lim.wait()
            self.calls += 1
            try:
                r = fn(data=data)
            except Exception as exc:                      # network / SDK error: retry
                log.warning("fyers %s: %s (retrying)", data.get("symbol"), exc)
                time.sleep(2 + 3 * attempt)
                continue
            if not isinstance(r, dict):
                return {"s": "error", "message": str(r)[:200]}
            if r.get("code") in (429, -429):
                self.throttled += 1
                if self.throttled >= 2:
                    raise RuntimeError("Fyers per-minute limit hit twice today: stopped (a third breach blocks the "
                                       "account until tomorrow). Resume later; fetched ranges are kept.")
                log.warning("fyers rate limit: pausing 65 s")
                time.sleep(65)
                continue
            return r
        return {"s": "error", "message": "no response after retries"}

    def bars(self, fy: str, res: str, a: date, b: date) -> tuple[str, list[tuple], str]:
        """(status ok|no_data|error, [(epoch, open, high, low, close, volume, oi, iv, delta, gamma, theta, vega)])."""
        p = {"symbol": fy, "resolution": res, "date_format": "1", "range_from": a.isoformat(),
             "range_to": b.isoformat(), "include_oi": "1"}
        if fy.endswith(("CE", "PE")):
            p["include_greeks"] = "1"
        r = self._call(self.f.fno_historical_data, p)
        if r.get("s") != "ok":
            return ("no_data" if r.get("s") == "no_data" else "error"), [], str(r.get("message") or r.get("code"))
        ix = {c: i for i, c in enumerate(r.get("columns") or ("timestamp",) + FIELDS)}
        out = []
        for c in r.get("candles") or []:
            out.append((int(c[0]),) + tuple(c[ix[k]] if k in ix and ix[k] < len(c) else None for k in FIELDS))
        return ("ok" if out else "no_data"), out, ""

    def contracts(self, ticker: str, expiry: date) -> dict:
        """{(strike, type): symbol} of one expiry, from history_underlying_symbols (cached)."""
        key = (ticker, expiry)
        if key not in self._contracts:
            r = self._call(self.f.history_underlying_symbols,
                           {"symbol": f"NSE:{ticker}-EQ", "expiry_date": expiry.isoformat()})
            out = {}
            for s in ((r.get("data") or {}).get("contracts") or {}).get("options") or []:
                m = CONTRACT_RE.match(s)
                if m:
                    out[(round(float(m.group(4)), 2), m.group(5))] = s
            self._contracts[key] = out
        return self._contracts[key]


# ------------------------------------------------------------------ symbols

class Tickers:
    """NSE ticker of a stock on a past day (opt_eod / panel symbols carry today's name)."""

    def __init__(self, changes: list[tuple[date, str, str]] | None = None):
        if changes is None:
            raw = membership._get(requests.Session(), membership.SYMBOL_CHANGES)
            changes = membership.parse_symbol_changes(raw.decode("latin-1")) if raw else []
        self.changes = sorted(changes)

    def on(self, symbol: str, day: date) -> str:
        m = re.match(r"^NSE:(.*)-EQ$", symbol)
        sym = m.group(1) if m else symbol
        for d, old, new in reversed(self.changes):
            if d > day and new == sym:
                sym = old
        return sym


def fy_symbol(ticker: str, expiry: date, strike: float, opt_type: str) -> str:
    k = f"{float(strike):.2f}".rstrip("0").rstrip(".")
    return f"NSE:{ticker}{expiry:%y}{MON[expiry.month - 1]}{k}{opt_type}"


# ------------------------------------------------------------------ cached fetch

def _ist(d: date) -> datetime:
    return datetime.combine(d, dtime(0, 0), IST)


def fetch(conn, client: Client, fy: str, res: str, a: date, b: date) -> list[tuple]:
    """Bars of [a, b] (IST days), from the database when the range was fetched before."""
    hit = conn.execute("SELECT 1 FROM opt_fyers_log WHERE fy_symbol = %s AND resolution = %s AND range_from <= %s"
                       " AND range_to >= %s AND status IN ('ok', 'no_data') LIMIT 1", (fy, res, a, b)).fetchone()
    if hit is None:
        status, rows, msg = client.bars(fy, res, a, b)
        if rows:
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO opt_fyers_bars (fy_symbol, resolution, ts, open, high, low, close, volume, oi, iv,"
                    " delta, gamma, theta, vega) VALUES (%s, %s, to_timestamp(%s), %s, %s, %s, %s, %s, %s, %s, %s, %s,"
                    " %s, %s) ON CONFLICT DO NOTHING", [(fy, res) + r for r in rows])
        conn.execute("INSERT INTO opt_fyers_log (fy_symbol, resolution, range_from, range_to, status, bars, message)"
                     " VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (fy_symbol, resolution, range_from, range_to)"
                     " DO UPDATE SET status = EXCLUDED.status, bars = EXCLUDED.bars, message = EXCLUDED.message,"
                     " fetched_at = now()", (fy, res, a, b, status, len(rows), msg or None))
        conn.commit()
        if status == "error":
            log.warning("fyers %s %s %s..%s: %s", fy, res, a, b, msg)
    return conn.execute("SELECT ts, open, high, low, close, volume, oi, iv FROM opt_fyers_bars WHERE fy_symbol = %s"
                        " AND resolution = %s AND ts >= %s AND ts < %s ORDER BY ts",
                        (fy, res, _ist(a), _ist(b + timedelta(days=1)))).fetchall()


def fetch_contract(conn, client: Client, tickers: Tickers, symbol: str, expiry: date, strike: float, opt_type: str,
                   res: str, a: date, b: date) -> tuple[str, list[tuple]]:
    """Bars of one contract; when the constructed symbol returns nothing, Fyers' own contract list is consulted."""
    tk = tickers.on(symbol, a)
    fy = fy_symbol(tk, expiry, strike, opt_type)
    rows = fetch(conn, client, fy, res, a, b)
    if not rows:
        alt = client.contracts(tk, expiry).get((round(float(strike), 2), opt_type))
        if alt and alt != fy:
            fy, rows = alt, fetch(conn, client, alt, res, a, b)
    now = tickers.on(symbol, date.max)
    if not rows and now != tk:                   # renamed stock: Fyers may file old contracts under today's ticker
        alt = fy_symbol(now, expiry, strike, opt_type)
        alt_rows = fetch(conn, client, alt, res, a, b)
        if alt_rows:
            fy, rows = alt, alt_rows
    return fy, rows


def _by_day(rows: list[tuple]) -> dict[date, list[tuple]]:
    out: dict[date, list[tuple]] = defaultdict(list)
    for r in rows:
        out[r[0].astimezone(IST).date()].append(r)
    return out


def _store(kind: str, report: dict) -> int:
    import json
    with pg.connect() as conn:
        rid = conn.execute("INSERT INTO opt_fyers_checks (kind, report) VALUES (%s, %s) RETURNING id",
                           (kind, json.dumps(report, default=str))).fetchone()[0]
        conn.commit()
    return rid


def latest(kind: str) -> dict | None:
    with pg.connect() as conn:
        r = conn.execute("SELECT id, created_at, report FROM opt_fyers_checks WHERE kind = %s ORDER BY id DESC LIMIT 1",
                         (kind,)).fetchone()
    return {"id": r[0], "created_at": r[1], **r[2]} if r else None


# ------------------------------------------------------------------ 1. crosscheck

def _close(a, b, tol_pct: float = 0.1) -> bool:
    return a is not None and b is not None and abs(a - b) <= max(0.05, abs(b) * tol_pct / 100)


def crosscheck(n: int = 140, seed: int = 11, progress=None) -> dict:
    """Random contracts of opt_eod (n/7 per year 2020-2026, traded >= 50 contracts in their life) vs Fyers 1D."""
    client, tickers = Client(), Tickers()
    rng = random.Random(seed)
    per_year = max(1, n // 7)
    picks = []
    with pg.connect() as conn:
        for y in range(2020, 2027):
            cands = conn.execute(
                "SELECT symbol, expiry, strike, opt_type FROM opt_eod WHERE trade_date >= %s AND trade_date < %s"
                " AND contracts >= 50 GROUP BY 1, 2, 3, 4", (date(y, 1, 1), date(y + 1, 1, 1))).fetchall()
            picks += rng.sample(cands, min(per_year, len(cands)))
        totals = defaultdict(int)
        worst, contracts_out = [], []
        for i, (sym, exp, strike, typ) in enumerate(picks):
            bhav = conn.execute(
                "SELECT e.trade_date, e.open, e.high, e.low, e.close, e.contracts, e.oi, u.lot_size FROM opt_eod e"
                " LEFT JOIN opt_underlying u ON u.symbol = e.symbol AND u.trade_date = e.trade_date"
                " WHERE e.symbol = %s AND e.expiry = %s AND e.strike = %s AND e.opt_type = %s ORDER BY 1",
                (sym, exp, strike, typ)).fetchall()
            first = bhav[0][0]
            fy, rows = fetch_contract(conn, client, tickers, sym, exp, strike, typ, "1D", first, exp)
            fyd = {d: v[0] for d, v in _by_day(rows).items()}
            c = defaultdict(int)
            for d, o, h, l, cl, k, oi, lot in bhav:
                if k <= 0:
                    continue
                c["bhav_days"] += 1
                r = fyd.get(d)
                if r is None:
                    c["missing_in_fyers"] += 1
                    continue
                c["both"] += 1
                ok = all(_close(x, y) for x, y in zip(r[1:5], (o, h, l, cl)))
                c["ohlc_match"] += ok
                if not ok and len(worst) < 15:
                    worst.append({"contract": fy, "day": d, "bhav": [o, h, l, cl], "fyers": list(r[1:5])})
                if lot:
                    c["contracts_checked"] += 1
                    c["contracts_match"] += r[5] is not None and abs(r[5] / lot - k) <= max(1, 0.01 * k)
                c["oi_checked"] += r[6] is not None
                c["oi_match"] += r[6] is not None and abs(r[6] - oi) <= max(1, 0.001 * oi)
                c["iv_present"] += r[7] is not None
            bdays = {b[0] for b in bhav}
            c["fyers_only_days"] = sum(1 for d, r in fyd.items() if d not in bdays and (r[5] or 0) > 0)
            for k2, v in c.items():
                totals[k2] += v
            contracts_out.append({"contract": fy, "symbol": sym, "expiry": exp, "bhav_days": c["bhav_days"],
                                  "fyers_bars": len(fyd), "ohlc_match": c["ohlc_match"], "both": c["both"]})
            if progress and (i + 1) % 10 == 0:
                progress(i + 1, len(picks), f"{fy}: {c['ohlc_match']}/{c['both']} days match")
    t = dict(totals)
    pct = lambda a, b: round(100 * t.get(a, 0) / t[b], 2) if t.get(b) else None
    report = {
        "contracts": len(picks), "contracts_with_fyers_data": sum(1 for x in contracts_out if x["fyers_bars"]),
        "bhav_days": t.get("bhav_days", 0), "days_in_both": t.get("both", 0),
        "missing_in_fyers": t.get("missing_in_fyers", 0), "fyers_only_days": t.get("fyers_only_days", 0),
        "ohlc_match_pct": pct("ohlc_match", "both"), "contracts_match_pct": pct("contracts_match", "contracts_checked"),
        "oi_match_pct": pct("oi_match", "oi_checked"), "iv_present_pct": pct("iv_present", "both"),
        "mismatches": worst, "per_contract": contracts_out, "requests": client.calls,
        "note": "fyers_only_days: days the contract traded but opt_eod does not keep it (third expiry or outside "
                "the +-25% strike band), not errors."}
    report["id"] = _store("crosscheck", report)
    return report


# ------------------------------------------------------------------ 2. execution check

def _typ(bar) -> float:
    return (bar[2] + bar[3] + bar[4]) / 3


def _summary(trades: list[dict]) -> dict:
    if not trades:
        return {"trades": 0}
    rets = [t["ret_pct"] for t in trades]
    t_stat, ci = _clustered(trades)
    return {"trades": len(trades), "avg_ret_pct": round(sum(rets) / len(rets), 2), "t_clustered": t_stat,
            "ci90_ret_pct": ci, "win_rate": round(100 * sum(r > 0 for r in rets) / len(rets), 1),
            "net_rs": round(sum(t["net_rs"] for t in trades), 0)}


def execution_check(exp_ids: list[str], periods: tuple[str, ...] = ("train", "validation", "test"),
                    res: str = EXEC_RES, progress=None) -> dict:
    client, tickers, costs = Client(), Tickers(), OptionCosts()
    with pg.connect() as conn:
        trades = conn.execute(
            "SELECT exp_id, period, seq, symbol, entry_day, exit_day, expiry, strike, opt_type, lots, lot_size,"
            " entry_px, exit_px, net_rs, reason FROM opt_trades WHERE exp_id = ANY(%s) AND period = ANY(%s)"
            " ORDER BY entry_day, exp_id, seq", (list(exp_ids), list(periods))).fetchall()
        if not trades:
            raise RuntimeError("no stored trades for those experiments / periods")
        out = defaultdict(lambda: defaultdict(list))   # (exp, period) -> variant -> trades
        stats = defaultdict(int)
        open_gap, arith_err = [], []
        for i, (eid, per, seq, sym, d_in, d_out, exp, strike, typ, lots, lot, px_in, px_out, net0, reason) \
                in enumerate(trades):
            qty = lots * lot

            def bhav(d, col):
                r = conn.execute(f"SELECT {col} FROM opt_eod WHERE symbol = %s AND trade_date = %s AND expiry = %s"
                                 " AND strike = %s AND opt_type = %s", (sym, d, exp, strike, typ)).fetchone()
                return float(r[0]) if r and r[0] else None

            kind = "open" if reason.endswith("@open") else "close" if reason in ("time", "expiry_exit") else "fixed"
            raw_in = bhav(d_in, "open")
            raw_out = bhav(d_out, kind) if kind != "fixed" else None
            if raw_in is None or (kind != "fixed" and raw_out is None):
                stats["no_bhav_reference"] += 1
                continue
            s_in = px_in / raw_in - 1
            s_out = 1 - px_out / raw_out if raw_out else 0.0

            def priced(r_in, r_out):
                buy = r_in * (1 + s_in)
                sell = r_out * (1 - s_out) if kind != "fixed" else px_out
                net = (sell - buy) * qty - costs.charges(buy * qty, sell * qty, d_in, d_out)
                return {"entry_day": d_in, "net_rs": net, "ret_pct": net / (buy * qty) * 100}

            base = priced(raw_in, raw_out)
            if abs(base["net_rs"] - net0) > max(2.0, abs(net0) * 0.002):
                stats["arithmetic_mismatch"] += 1
                if len(arith_err) < 10:
                    arith_err.append({"exp": eid, "seq": seq, "stored": net0, "recomputed": round(base["net_rs"], 2)})
            fy, rows = fetch_contract(conn, client, tickers, sym, exp, strike, typ, res, d_in, d_out)
            days = _by_day(rows)
            b_in, b_out = days.get(d_in), days.get(d_out)
            row = {"bhav_daily": base}
            if not b_in or (kind != "fixed" and not b_out):
                stats["no_fyers_bars"] += 1
                for v in VARIANTS[1:]:
                    row[v] = base                       # keep the trade, unchanged, so totals stay comparable
            else:
                stats["priced"] += 1
                f_open = b_in[0][1]
                if _close(f_open, raw_in):
                    stats["entry_open_match"] += 1
                elif len(open_gap) < 15:
                    open_gap.append({"contract": fy, "day": d_in, "bhav_open": raw_in, "fyers_open": f_open})
                stats["sum_first15_vs_open_pct"] += (_typ(b_in[0]) / raw_in - 1) * 100
                stats["sum_0930_vs_open_pct"] += (b_in[0][4] / raw_in - 1) * 100

                def leg(bars, how):
                    if kind == "fixed":
                        return None
                    if kind == "close":
                        return _typ(bars[-1]) if how == "avg" else bars[-1][4]
                    return {"open": bars[0][1], "avg": _typ(bars[0]), "0930": bars[0][4]}[how]

                row["fyers_daily"] = priced(f_open, leg(b_out, "open") if kind == "open" else
                                            (b_out[-1][4] if kind == "close" else None))
                row["first15_avg"] = priced(_typ(b_in[0]), leg(b_out, "avg"))
                row["enter_0930"] = priced(b_in[0][4], leg(b_out, "0930") if kind == "open" else
                                           (b_out[-1][4] if kind == "close" else None))
            for v in VARIANTS:
                out[(eid, per)][v].append(row[v])
            if progress and (i + 1) % 100 == 0:
                progress(i + 1, len(trades), f"{client.calls} requests")
    priced_n = stats.get("priced", 0)
    res_tab = {}
    for (eid, per), vs in sorted(out.items()):
        res_tab.setdefault(eid, {})[per] = {v: _summary(vs[v]) for v in VARIANTS}
    report = {
        "experiments": list(exp_ids), "periods": list(periods), "resolution": res, "trades": len(trades),
        "priced_from_fyers": priced_n, "no_fyers_bars": stats.get("no_fyers_bars", 0),
        "no_bhav_reference": stats.get("no_bhav_reference", 0),
        "arithmetic_mismatch": stats.get("arithmetic_mismatch", 0), "arithmetic_examples": arith_err,
        "entry_open_match_pct": round(100 * stats.get("entry_open_match", 0) / priced_n, 2) if priced_n else None,
        "avg_first15_vs_open_pct": round(stats["sum_first15_vs_open_pct"] / priced_n, 3) if priced_n else None,
        "avg_0930_vs_open_pct": round(stats["sum_0930_vs_open_pct"] / priced_n, 3) if priced_n else None,
        "open_mismatches": open_gap, "results": res_tab, "requests": client.calls}
    report["id"] = _store("execution", report)
    return report
