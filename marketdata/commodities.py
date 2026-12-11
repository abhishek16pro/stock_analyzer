"""MCX commodities (gold, silver): continuous futures series for backtesting.

MCX has no spot symbol, only futures that expire, and Fyers serves no expired contracts. Its history API with
cont_flag=1 does return continuous data (probed 2026-12-10):
  * asking for the nearest listed contract gives the NEAR-month series: always the contract closest to expiry,
    switching to the next one after expiry. In its last days the expiring contract barely trades (tender /
    delivery period: a few hundred lots instead of thousands) and the price jumps at the switch.
  * asking for the second contract gives the NEXT-month series.
Both are stored as raw series, MCX:<ROOT>-C1 and MCX:<ROOT>-C2 (category 'series', never traded).

The series users subscribe to and backtest, MCX:<ROOT>-CONT (category 'commodity'), copies one of them per day:
  1. start on C1 (near month);
  2. roll to C2 once C2 traded more volume than C1 in the PREVIOUS session (decided before the day starts), so
     the illiquid last days of the expiring contract are skipped;
  3. at expiry the labels shift (the old C2 becomes C1). That is detected from the volumes: the dominant series
     flips by at least 2x overnight, inside the root's expiry window. Whether we had rolled or not, the
     contract traded from then on is the new C1.
Prices are NOT adjusted (charts show real traded prices; points per trade are unaffected because a trade never
spans two days). contract_rolls keeps, per day, the copied series, the contract name and that contract's own
previous close, so the ATR does not count the gap between two contracts as a move.
"""
from __future__ import annotations

import calendar
import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from .config import IST
from .db import postgres as pg

log = logging.getLogger(__name__)

MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")
LABELS = ("C1", "C2")
FLIP = 2.0          # volume dominance factor that marks an expiry switch


@dataclass(frozen=True)
class Commodity:
    root: str
    name: str
    months: tuple[int, ...]      # expiry months
    expiry_day: int | None       # day of month the contract expires (None = last day of the month)
    point_value: float           # Rs per 1-point move for 1 lot
    quote: str                   # what the price is quoted per
    lot: str


# Expiry cycles and lot sizes from the Fyers MCX symbol master (Dec 2026).
COMMODITIES = {
    "GOLD": Commodity("GOLD", "Gold", (2, 4, 6, 8, 10, 12), 5, 100.0, "Rs per 10 g", "1 kg"),
    "GOLDM": Commodity("GOLDM", "Gold Mini", tuple(range(1, 13)), 5, 10.0, "Rs per 10 g", "100 g"),
    "SILVER": Commodity("SILVER", "Silver", (3, 5, 7, 9, 12), 5, 30.0, "Rs per kg", "30 kg"),
    "SILVERM": Commodity("SILVERM", "Silver Mini", (2, 4, 6, 8, 11), None, 5.0, "Rs per kg", "5 kg"),
}


def point_value(root: str | None) -> float | None:
    c = COMMODITIES.get((root or "").upper())
    return c.point_value if c else None


def cont_symbol(root: str) -> str:
    return f"MCX:{root}-CONT"


def series_symbol(root: str, label: str) -> str:
    return f"MCX:{root}-{label}"


def root_of(symbol: str) -> str | None:
    """'MCX:GOLD-CONT' -> 'GOLD' for the continuous symbols this module manages, else None."""
    if symbol.upper().startswith("MCX:") and symbol.upper().endswith("-CONT"):
        root = symbol.split(":", 1)[1][:-5].upper()
        return root if root in COMMODITIES else None
    return None


def is_virtual(symbol: str) -> bool:
    """Symbols that exist only in this app (not at Fyers): continuous and raw series."""
    s = symbol.upper()
    return s.startswith("MCX:") and (s.endswith("-CONT") or s.endswith("-C1") or s.endswith("-C2"))


# ------------------------------------------------------------------ instruments

def ensure_symbols(conn) -> int:
    """Create / refresh the virtual instrument rows for every supported commodity."""
    rows = []
    for c in COMMODITIES.values():
        rows.append((cont_symbol(c.root), c.root, f"{c.name} (continuous futures)", "CONT", "commodity", c.root,
                     c.point_value))
        for label, what in (("C1", "near-month"), ("C2", "next-month")):
            rows.append((series_symbol(c.root, label), f"{c.root}-{label}", f"{c.name} {what} series (raw)", label,
                         "series", c.root, c.point_value))
    with conn.cursor() as cur:
        cur.executemany("""
            INSERT INTO instruments (symbol, ticker, name, series, category, exchange, root, point_value, lot_size,
                                     fytoken, virtual, listed, updated_at)
            VALUES (%s, %s, %s, %s, %s, 'MCX', %s, %s, 1, '', TRUE, TRUE, now())
            ON CONFLICT (symbol) DO UPDATE SET ticker = EXCLUDED.ticker, name = EXCLUDED.name,
                series = EXCLUDED.series, category = EXCLUDED.category, root = EXCLUDED.root,
                point_value = EXCLUDED.point_value, virtual = TRUE, listed = TRUE, updated_at = now()""", rows)
    conn.commit()
    return len(rows)


def front_contracts(conn, root: str, today: date) -> list[str]:
    """The listed contracts of a root, nearest expiry first (the first two feed C1 and C2)."""
    return [r[0] for r in conn.execute(
        "SELECT symbol FROM instruments WHERE root = %s AND category = 'future' AND listed AND expiry >= %s"
        " ORDER BY expiry, symbol", (root, today)).fetchall()]


def live_contract(conn, root: str, today: date) -> str | None:
    """The real contract MCX:<ROOT>-CONT follows right now, for live prices (Fyers streams only real contracts).
    Same rule as the continuous series: the contract of the last built day while it is still listed, else the
    nearest listed one; moved to the next contract once that traded more volume in the last stored session."""
    fronts = front_contracts(conn, root, today)
    if len(fronts) < 2:
        return fronts[0] if fronts else None
    last = conn.execute("SELECT day, contract FROM contract_rolls WHERE root = %s ORDER BY day DESC LIMIT 1",
                        (root,)).fetchone()
    if not last:
        return fronts[0]
    day, contract = last
    cur = contract if contract in fronts[:2] else fronts[0]
    if day < today and contract == fronts[0]:             # today's series not built yet: apply the roll rule
        # (skipped when the last contract has expired since: yesterday's volumes describe other contracts)
        lo, hi = _bounds(day, day)
        vol = dict(conn.execute(
            "SELECT symbol, sum(volume) FROM candles WHERE symbol = ANY(%s) AND resolution = '1'"
            " AND ts >= %s AND ts < %s GROUP BY symbol",
            ([series_symbol(root, k) for k in LABELS], lo, hi)).fetchall())
        if (vol.get(series_symbol(root, "C2")) or 0) > (vol.get(series_symbol(root, "C1")) or 0):
            cur = fronts[1]
    return cur


# ------------------------------------------------------------------ expiry calendar

def nominal_expiry(c: Commodity, year: int, month: int) -> date:
    return date(year, month, c.expiry_day or calendar.monthrange(year, month)[1])


def contract_name(root: str, year: int, month: int) -> str:
    return f"MCX:{root}{year % 100:02d}{MONTHS[month - 1]}FUT"


def _cycle(c: Commodity, around: date, span_years: int = 2) -> list[tuple[int, int]]:
    return [(y, m) for y in range(around.year - span_years, around.year + span_years + 1) for m in c.months]


def contract_after(c: Commodity, ym: tuple[int, int]) -> tuple[int, int]:
    cyc = _cycle(c, date(ym[0], ym[1], 1))
    return cyc[cyc.index(ym) + 1]


def contract_expiring_near(c: Commodity, d: date) -> tuple[int, int]:
    """The contract whose nominal expiry is closest to d (d = last session of a near-month segment)."""
    return min(_cycle(c, d), key=lambda ym: abs((nominal_expiry(c, *ym) - d).days))


def contract_live_on(c: Commodity, d: date) -> tuple[int, int]:
    """The nearest contract not yet expired on d."""
    return next(ym for ym in _cycle(c, d) if nominal_expiry(c, *ym) >= d)


def in_expiry_window(c: Commodity, d: date) -> bool:
    """Could the near-month contract switch on session d? (a week either side of the nominal expiry)"""
    for ym in ((d.year, d.month), (d.year - (d.month == 1), 12 if d.month == 1 else d.month - 1)):
        if ym[1] in c.months and abs((d - nominal_expiry(c, *ym)).days) <= 7:
            return True
    return False


# ------------------------------------------------------------------ roll plan (pure)

def plan_rolls(c: Commodity, days: list[date], s1: dict[date, tuple[float, float]],
               s2: dict[date, tuple[float, float]], front: str | None = None) -> list[dict]:
    """Which raw series to copy each day. s1 / s2: day -> (volume, close) of the near / next-month series.
    `front` = today's nearest listed contract (names the open segment; optional).
    Returns [{day, label, contract, prev_close, event}] for every day in `days` (sorted)."""
    out: list[dict] = []
    cur = "C1"
    for k, d in enumerate(days):
        event, prev_close = None, None
        if k:
            p = days[k - 1]
            a1, a2 = s1.get(p, (0.0, None))[0], s2.get(p, (0.0, None))[0]
            b1, b2 = s1.get(d, (0.0, None))[0], s2.get(d, (0.0, None))[0]
            if a2 >= FLIP * max(a1, 1.0) and b1 >= FLIP * max(b2, 1.0) and in_expiry_window(c, d):
                cur, event = "C1", "expiry"                 # the contract that was C2 yesterday is C1 today
                prev_close = s2.get(p, (0.0, None))[1]
            elif cur == "C1" and d in s2 and a2 > a1:
                cur, event = "C2", "roll"
                prev_close = s2.get(p, (0.0, None))[1]
            else:
                prev_close = (s1 if cur == "C1" else s2).get(p, (0.0, None))[1]
        label = cur if (s1 if cur == "C1" else s2).get(d) is not None else ("C2" if cur == "C1" else "C1")
        out.append({"day": d, "label": label, "contract": None, "prev_close": prev_close, "event": event})
    _name_contracts(c, out, front)
    return out


def _name_contracts(c: Commodity, plan: list[dict], front: str | None) -> None:
    """Contract names from the expiry calendar. Segments of the near-month series end at each expiry event."""
    if not plan:
        return
    cuts = [i for i, r in enumerate(plan) if r["event"] == "expiry"]
    starts, ends = [0] + cuts, [i - 1 for i in cuts] + [len(plan) - 1]
    for si, (a, z) in enumerate(zip(starts, ends)):
        closed = si < len(cuts)
        if closed:
            ym = contract_expiring_near(c, plan[z]["day"])
        elif front and front.startswith(f"MCX:{c.root}") and front.endswith("FUT"):
            body = front[len(f"MCX:{c.root}"):-3]          # e.g. 27FEB
            ym = (2000 + int(body[:2]), MONTHS.index(body[2:]) + 1)
            if nominal_expiry(c, *ym) < plan[z]["day"]:     # master newer than the data: one contract earlier
                ym = contract_live_on(c, plan[z]["day"])
        else:
            ym = contract_live_on(c, plan[z]["day"])
        nxt = contract_after(c, ym)
        for r in plan[a:z + 1]:
            r["contract"] = contract_name(c.root, *(ym if r["label"] == "C1" else nxt))


# ------------------------------------------------------------------ build MCX:<ROOT>-CONT

def _daily(conn, symbol: str) -> dict[date, tuple[float, float]]:
    """day -> (volume, close): from 1-minute candles, plus daily candles for days without minutes."""
    out = {d: (float(v), float(c)) for d, v, c in conn.execute("""
        SELECT (ts AT TIME ZONE 'Asia/Kolkata')::date, sum(volume), (array_agg(close ORDER BY ts DESC))[1]
          FROM candles WHERE symbol = %s AND resolution = '1' GROUP BY 1""", (symbol,)).fetchall()}
    for d, v, c in conn.execute("""
            SELECT (ts AT TIME ZONE 'Asia/Kolkata')::date, volume, close FROM candles
             WHERE symbol = %s AND resolution = 'D'""", (symbol,)).fetchall():
        out.setdefault(d, (float(v), float(c)))
    return out


def _bounds(d_from: date, d_to: date) -> tuple[datetime, datetime]:
    return datetime.combine(d_from, time(0), IST), datetime.combine(d_to + timedelta(days=1), time(0), IST)


def build(conn, root: str, resolutions: list[str], full: bool = False) -> dict:
    """(Re)build MCX:<ROOT>-CONT from the stored C1 / C2 series. Only days whose source changed (and the last
    stored days, which may have been completed since) are rewritten unless `full`."""
    c = COMMODITIES[root]
    cont = cont_symbol(root)
    s1, s2 = _daily(conn, series_symbol(root, "C1")), _daily(conn, series_symbol(root, "C2"))
    days = sorted(set(s1) | set(s2))       # a day with only one of the two series still gets a source
    if not days:
        return {"days": 0, "rewritten": 0, "rolls": 0, "expiries": 0}
    fronts = front_contracts(conn, root, datetime.now(IST).date())
    plan = plan_rolls(c, days, s1, s2, fronts[0] if fronts else None)
    old = {d: lbl for d, lbl in conn.execute("SELECT day, label FROM contract_rolls WHERE root = %s", (root,))}
    tail = sorted(old)[-2:] if old else []
    todo = [r for r in plan if full or old.get(r["day"]) != r["label"] or (tail and r["day"] >= tail[0])]
    # consecutive days (in session order) with the same source -> one range
    index = {r["day"]: i for i, r in enumerate(plan)}
    ranges: list[list] = []
    for r in todo:
        if ranges and ranges[-1][0] == r["label"] and index[r["day"]] == index[ranges[-1][2]] + 1:
            ranges[-1][2] = r["day"]
        else:
            ranges.append([r["label"], r["day"], r["day"]])
    for res in resolutions:
        for label, d_from, d_to in ranges:
            lo, hi = _bounds(d_from, d_to)
            conn.execute("DELETE FROM candles WHERE symbol = %s AND resolution = %s AND ts >= %s AND ts < %s",
                         (cont, res, lo, hi))
            conn.execute("""
                INSERT INTO candles (symbol, resolution, ts, open, high, low, close, volume)
                SELECT %s, resolution, ts, open, high, low, close, volume FROM candles
                 WHERE symbol = %s AND resolution = %s AND ts >= %s AND ts < %s""",
                         (cont, series_symbol(root, label), res, lo, hi))
    with conn.cursor() as cur:
        cur.executemany("""
            INSERT INTO contract_rolls (root, day, label, contract, prev_close, event, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, now())
            ON CONFLICT (root, day) DO UPDATE SET label = EXCLUDED.label, contract = EXCLUDED.contract,
                prev_close = EXCLUDED.prev_close, event = EXCLUDED.event, updated_at = now()
             WHERE (contract_rolls.label, contract_rolls.contract, contract_rolls.prev_close, contract_rolls.event)
                   IS DISTINCT FROM (EXCLUDED.label, EXCLUDED.contract, EXCLUDED.prev_close, EXCLUDED.event)""",
                        [(root, r["day"], r["label"], r["contract"], r["prev_close"], r["event"]) for r in plan])
    if todo:   # a fetch_log entry, so caches keyed on downloads (ORB Lab stock list) see the new data
        pg.log_fetch(conn, cont, ",".join(resolutions), todo[0]["day"], todo[-1]["day"], len(todo), "ok",
                     "built from near / next-month series")
    conn.commit()
    info = {"days": len(plan), "rewritten": len(todo), "rolls": sum(r["event"] == "roll" for r in plan),
            "expiries": sum(r["event"] == "expiry" for r in plan)}
    log.info("%s continuous series: %s", root, info)
    return info


def backfill(conn, fetcher, root: str, resolutions: dict[str, date], end: date, full: bool = False) -> str:
    """Download / top up the near and next-month series of a commodity, then rebuild its continuous series."""
    from .historical import backfill_series
    fronts = front_contracts(conn, root, end)
    if not fronts:
        raise RuntimeError(f"no listed {root} futures in the MCX symbol master; run a symbol sync first")
    parts = []
    for label, contract in zip(LABELS, fronts):
        for res, start in resolutions.items():
            n = backfill_series(conn, fetcher, series_symbol(root, label), res, start, end, full, source=contract)
            parts.append(f"{label} {res}: +{n}")
    info = build(conn, root, list(resolutions), full)
    return (", ".join(parts) + f"; continuous: {info['days']} sessions, {info['rolls']} rolls, "
            f"{info['expiries']} expiries")
