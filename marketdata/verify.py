"""Verification of stored historical candles.

Per (symbol, resolution) series:
  coverage     rows / first / last
  integrity    OHLC sanity: low <= open,close <= high, prices > 0, volume >= 0      -> FAIL
  calendar     trading days missing vs the reference symbol's calendar               -> WARN
  stale        last candle older than the latest trading day                          -> WARN
  session      intraday bars outside 09:15-15:30 IST or misaligned to the resolution  -> WARN
  thin_days    intraday sessions with far fewer bars than expected                    -> WARN
  jumps        daily close-to-close moves above the threshold (splits/bonus/bad data) -> WARN
  api_match    random stored days re-downloaded from Fyers and compared bar by bar    -> FAIL
"""
from __future__ import annotations

import json
import logging
import math
import random
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta

from psycopg.types.json import Jsonb

from .config import IST, REPORT_DIR, Settings
from .db import postgres as pg
from .commodities import is_virtual
from .historical import FyersApiError, HistoryFetcher, is_daily, to_rows
from .sessions import session_for

log = logging.getLogger(__name__)

_RANK = {"ok": 0, "warn": 1, "fail": 2}
SESSION_MINUTES = 375          # 09:15 -> 15:30 (NSE; MCX symbols use marketdata.sessions.MCX)
MCX_SHORT_DAY_MINUTES = 870    # 09:00 -> 23:30 during US daylight saving (the shorter MCX day)
PRICE_TOL = 0.011              # tolerance (in rupees) when comparing to the API


@dataclass
class Check:
    name: str
    status: str
    detail: str
    samples: list = field(default_factory=list)


@dataclass
class SeriesReport:
    symbol: str
    resolution: str
    rows: int
    first: str | None
    last: str | None
    checks: list[Check] = field(default_factory=list)

    @property
    def status(self) -> str:
        return max((c.status for c in self.checks), key=_RANK.__getitem__, default="ok")


def _minutes(resolution: str) -> int | None:
    return int(resolution) if resolution.isdigit() else None


def _ist_date(col: str = "ts") -> str:
    return f"({col} AT TIME ZONE 'Asia/Kolkata')::date"


def load_calendar(conn, reference_symbol: str) -> list[date]:
    rows = conn.execute(
        f"SELECT DISTINCT {_ist_date()} FROM candles WHERE symbol = %s AND resolution IN ('D', '1D') ORDER BY 1",
        (reference_symbol,),
    ).fetchall()
    return [r[0] for r in rows]


def _weekdays(start: date, end: date) -> list[date]:
    out, d = [], start
    while d <= end:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def verify_series(conn, symbol: str, resolution: str, calendar: list[date], cfg: Settings,
                  fetcher: HistoryFetcher | None, spot_days: int, today: date) -> SeriesReport:
    rows, first, last = conn.execute(
        "SELECT count(*), min(ts), max(ts) FROM candles WHERE symbol = %s AND resolution = %s",
        (symbol, resolution),
    ).fetchone()
    rep = SeriesReport(symbol, resolution, rows,
                       first.astimezone(IST).isoformat() if first else None,
                       last.astimezone(IST).isoformat() if last else None)
    if rows == 0:
        rep.checks.append(Check("coverage", "fail", "no data stored"))
        return rep
    rep.checks.append(Check("coverage", "ok", f"{rows:,} candles"))
    args = (symbol, resolution)

    # --- integrity
    bad = conn.execute(
        """SELECT ts, open, high, low, close, volume FROM candles
            WHERE symbol = %s AND resolution = %s
              AND (high < GREATEST(open, close) OR low > LEAST(open, close) OR high < low
                   OR low <= 0 OR volume < 0
                   OR open = 'NaN' OR high = 'NaN' OR low = 'NaN' OR close = 'NaN')
            ORDER BY ts""",
        args,
    ).fetchall()
    rep.checks.append(Check(
        "integrity", "fail" if bad else "ok",
        f"{len(bad)} candles violate OHLC rules" if bad else "OHLC consistent",
        [[r[0].astimezone(IST).isoformat(), *r[1:]] for r in bad[:10]],
    ))

    # --- calendar coverage + staleness
    days = [r[0] for r in conn.execute(
        f"SELECT DISTINCT {_ist_date()} FROM candles WHERE symbol = %s AND resolution = %s ORDER BY 1", args
    ).fetchall()]
    first_day, last_day = days[0], days[-1]
    approx = not calendar
    cal = calendar or _weekdays(first_day, today)
    window = [d for d in cal if first_day <= d <= last_day]
    have = set(days)
    missing = [d for d in window if d not in have]
    cal_set = set(cal)
    extra = [d for d in days if cal[0] <= d <= cal[-1] and d not in cal_set] if not approx else []
    detail = f"{len(missing)} of {len(window)} trading days missing"
    if approx:
        detail += " (calendar approximated by weekdays; backfill the reference symbol's daily data)"
    if extra:
        detail += f"; {len(extra)} days not in reference calendar"
    rep.checks.append(Check("calendar", "warn" if (missing or extra) else "ok", detail,
                            [d.isoformat() for d in (missing[:15] + extra[:5])]))

    expected_last = max((d for d in cal if d <= today), default=None)
    if expected_last and last_day < expected_last:
        rep.checks.append(Check("stale", "warn", f"last day {last_day}, expected {expected_last}"))
    else:
        rep.checks.append(Check("stale", "ok", f"up to date ({last_day})"))

    # --- intraday structure
    mins = _minutes(resolution)
    if mins:
        ses = session_for(symbol)
        open_t, close_t = ses.start, ses.time(ses.bars)
        off = conn.execute(
            """SELECT count(*) FILTER (WHERE t < %s::time OR t >= %s::time),
                      count(*) FILTER (WHERE (EXTRACT(EPOCH FROM t - %s::time)::int / 60) %% %s <> 0)
                 FROM (SELECT (ts AT TIME ZONE 'Asia/Kolkata')::time AS t FROM candles
                        WHERE symbol = %s AND resolution = %s) x""",
            (open_t, close_t, open_t, mins, symbol, resolution),
        ).fetchone()
        outside, misaligned = off
        rep.checks.append(Check(
            "session", "warn" if (outside or misaligned) else "ok",
            f"{outside} bars outside {open_t}-{close_t}, {misaligned} misaligned to {mins}m grid",
        ))

        expected = math.ceil((SESSION_MINUTES if ses.name == "NSE" else MCX_SHORT_DAY_MINUTES) / mins)
        per_day = conn.execute(
            f"""SELECT {_ist_date()} AS d, count(*) FROM candles WHERE symbol = %s AND resolution = %s
                 GROUP BY 1 HAVING count(*) < %s ORDER BY 1""",
            (symbol, resolution, int(expected * cfg.thin_day_ratio)),
        ).fetchall()
        per_day = [(d, n) for d, n in per_day if d != today]   # today may still be in progress
        rep.checks.append(Check(
            "thin_days", "warn" if per_day else "ok",
            f"{len(per_day)} sessions with < {cfg.thin_day_ratio:.0%} of {expected} expected bars",
            [[d.isoformat(), n] for d, n in per_day[:15]],
        ))

    # --- jumps
    threshold = cfg.daily_jump_pct if is_daily(resolution) else cfg.daily_jump_pct / 2
    jumps = conn.execute(
        """SELECT ts, prev, close FROM (
               SELECT ts, close, lag(close) OVER (ORDER BY ts) AS prev
                 FROM candles WHERE symbol = %s AND resolution = %s) x
            WHERE prev > 0 AND abs(close / prev - 1) * 100 > %s ORDER BY ts""",
        (symbol, resolution, threshold),
    ).fetchall()
    rep.checks.append(Check(
        "jumps", "warn" if jumps else "ok",
        f"{len(jumps)} bar-to-bar moves > {threshold:g}% (corporate actions or bad ticks)",
        [[r[0].astimezone(IST).isoformat(), r[1], r[2]] for r in jumps[:10]],
    ))

    # --- compare against the source
    if fetcher and spot_days > 0 and is_virtual(symbol):
        rep.checks.append(Check("api_match", "ok", "skipped: continuous series built by the app from Fyers' "
                                                   "near / next-month data (not a Fyers symbol)"))
    elif fetcher and spot_days > 0:
        rep.checks.append(_api_match(conn, fetcher, symbol, resolution, [d for d in days if d < today], spot_days))
    return rep


def _api_match(conn, fetcher: HistoryFetcher, symbol: str, resolution: str,
               days: list[date], n: int) -> Check:
    if not days:
        return Check("api_match", "ok", "no completed days to compare")
    sample = sorted(random.sample(days, min(n, len(days))))
    if is_daily(resolution):
        # One request covering the sampled span, compare only the sampled days
        ranges = [(sample[0], sample[-1])] if (sample[-1] - sample[0]).days < 360 else [(d, d) for d in sample]
    else:
        ranges = [(d, d) for d in sample]

    sampled = set(sample)
    mismatches, compared = [], 0
    for start, end in ranges:
        try:
            api_rows = to_rows(symbol, resolution, fetcher.fetch(symbol, resolution, start, end))
        except FyersApiError as exc:
            return Check("api_match", "warn", f"could not fetch from API: {exc}")
        api = {r[2]: r for r in api_rows if r[2].astimezone(IST).date() in sampled}
        db = {r[0]: r for r in conn.execute(
            f"""SELECT ts, open, high, low, close, volume FROM candles
                 WHERE symbol = %s AND resolution = %s AND {_ist_date()} BETWEEN %s AND %s""",
            (symbol, resolution, start, end),
        ).fetchall() if r[0].astimezone(IST).date() in sampled}

        for ts in sorted(set(api) | set(db)):
            compared += 1
            a, b = api.get(ts), db.get(ts)
            when = ts.astimezone(IST).isoformat()
            if a is None:
                mismatches.append([when, "only in DB"])
            elif b is None:
                mismatches.append([when, "missing in DB"])
            else:
                a_vals, b_vals = a[3:8], b[1:6]
                if any(abs(x - y) > PRICE_TOL for x, y in zip(a_vals[:4], b_vals[:4])) or a_vals[4] != b_vals[4]:
                    mismatches.append([when, "api", list(a_vals), "db", list(b_vals)])

    days_txt = ", ".join(d.isoformat() for d in sample)
    if mismatches:
        return Check("api_match", "fail", f"{len(mismatches)}/{compared} bars differ from Fyers on {days_txt}",
                     mismatches[:10])
    return Check("api_match", "ok", f"{compared} bars match Fyers on {days_txt}")


def run(cfg: Settings, symbols: list[str], resolutions: list[str], spot_days: int = 2,
        use_api: bool = True, fetcher: HistoryFetcher | None = None) -> list[SeriesReport]:
    today = datetime.now(IST).date()
    if use_api and spot_days > 0:
        fetcher = fetcher or HistoryFetcher()
    else:
        fetcher = None
    reports: list[SeriesReport] = []
    with pg.connect(retries=5) as conn:
        calendar = load_calendar(conn, cfg.reference_symbol)
        if not calendar:
            log.warning("No daily data for reference symbol %s; using weekdays as calendar", cfg.reference_symbol)
        for symbol in symbols:
            for res in resolutions:
                rep = verify_series(conn, symbol, res, calendar, cfg, fetcher, spot_days, today)
                reports.append(rep)
                conn.execute(
                    "INSERT INTO verification_runs (symbol, resolution, rows, first_ts, last_ts, status, details)"
                    " VALUES (%s, %s, %s, %s::timestamptz, %s::timestamptz, %s, %s)",
                    (rep.symbol, rep.resolution, rep.rows, rep.first, rep.last, rep.status,
                     Jsonb([asdict(c) for c in rep.checks], dumps=lambda o: json.dumps(o, default=str))),
                )
                conn.commit()
    return reports


def print_report(reports: list[SeriesReport]) -> str:
    """Print a summary table + details of non-OK checks; save JSON. Returns report path."""
    print()
    print(f"{'SYMBOL':<24} {'RES':<4} {'ROWS':>10}  {'FIRST':<10}  {'LAST':<10}  STATUS")
    print("-" * 76)
    for r in reports:
        print(f"{r.symbol:<24} {r.resolution:<4} {r.rows:>10,}  {(r.first or '-')[:10]:<10}  "
              f"{(r.last or '-')[:10]:<10}  {r.status.upper()}")
    issues = [(r, c) for r in reports for c in r.checks if c.status != "ok"]
    if issues:
        print("\nIssues:")
        for r, c in issues:
            print(f"  [{c.status.upper():4}] {r.symbol} [{r.resolution}] {c.name}: {c.detail}")
            for s in c.samples[:5]:
                print(f"           {s}")
    counts = {s: sum(r.status == s for r in reports) for s in ("ok", "warn", "fail")}
    print(f"\n{len(reports)} series: {counts['ok']} ok, {counts['warn']} warn, {counts['fail']} fail")

    path = save_report(reports)
    print(f"Full report: {path}")
    return path


def save_report(reports: list[SeriesReport]) -> str:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    path = REPORT_DIR / f"verify_{datetime.now(IST):%Y%m%d_%H%M%S}.json"
    path.write_text(json.dumps([{**asdict(r), "status": r.status} for r in reports], indent=2, default=str),
                    encoding="utf-8")
    return str(path)
