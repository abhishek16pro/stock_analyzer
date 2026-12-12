"""Daily-data quality report for the Swing Lab. Experiments refuse to run while it says FAIL.

Checks per stock: coverage (first / last session), sessions missing inside its trading life (suspensions or
gaps), zero-volume sessions, candles dropped for OHLC violations, candles on days the NIFTY 50 did not trade,
staleness, and abnormal close-to-close moves (> JUMP_PCT: real crashes, or a corporate action Fyers did not
adjust; listed for review, never removed). Nothing is repaired or dropped silently.
"""
from __future__ import annotations

import json
from datetime import datetime

import numpy as np

from ..config import IST
from ..db import postgres as pg
from . import universe
from .panel import Panel

JUMP_PCT = 25.0
MAX_BAD_SHARE = 0.005          # FAIL above 0.5% OHLC-violating candles overall
MIN_CALENDAR_DAYS = 2000


def report(P: Panel) -> dict:
    T, N = P.c.shape
    last_day = P.days[-1]
    stocks, issues = [], {"fail": [], "warn": []}
    with pg.connect() as conn:
        off_cal = dict(conn.execute(
            "SELECT c.symbol, count(*) FROM candles c WHERE c.resolution = 'D' AND c.symbol = ANY(%s)"
            " AND NOT EXISTS (SELECT 1 FROM candles r WHERE r.symbol = %s AND r.resolution = 'D' AND r.ts = c.ts)"
            " GROUP BY 1", (P.symbols + list(P.index), universe.BENCHMARK)).fetchall())
    total_rows, total_bad = 0, 0
    for j, sym in enumerate(P.symbols):
        col = P.c[:, j]
        ok = np.nonzero(np.isfinite(col))[0]
        bad = P.bad_bars.get(sym, 0)
        if not len(ok):
            stocks.append({"symbol": sym, "rows": 0, "status": "fail", "notes": ["no daily candles"]})
            issues["fail"].append(f"{sym}: no daily candles")
            continue
        first, last = int(ok[0]), int(ok[-1])
        life = last - first + 1
        missing = life - len(ok) - bad
        zero_vol = int(np.sum(P.v[first:last + 1, j] == 0))
        r = col[ok[1:]] / col[ok[:-1]] - 1
        jumps = [{"day": str(P.days[int(ok[k + 1])]), "pct": round(float(r[k]) * 100, 1)}
                 for k in np.nonzero(np.abs(r) * 100 > JUMP_PCT)[0]]
        notes, status = [], "ok"
        if missing > max(5, 0.01 * life):
            notes.append(f"{missing} sessions missing inside its trading life")
            status = "warn"
        if jumps:
            notes.append(f"{len(jumps)} close-to-close moves > {JUMP_PCT:.0f}%")
            status = "warn"
        if bad:
            notes.append(f"{bad} candles violate OHLC rules (excluded)")
            status = "warn"
        if (P.breaks or {}).get(sym):
            br = P.breaks[sym]
            notes.append(f"history restarts {P.days[first]} after {len(br)} data break(s): "
                         + ", ".join(f"{d} {pct:+.0f}% ({why})" for d, pct, why in br[-3:]))
            status = "warn"
        if off_cal.get(sym):
            notes.append(f"{off_cal[sym]} candles on non-NIFTY days (ignored)")
        if last < T - 1:
            notes.append(f"stale: last candle {P.days[last]}")
            status = "warn"
        total_rows += len(ok) + bad
        total_bad += bad
        stocks.append({"symbol": sym, "first": str(P.days[first]), "last": str(P.days[last]), "rows": len(ok),
                       "missing": int(missing), "zero_volume": zero_vol, "bad_ohlc": bad, "jumps": jumps[:20],
                       "status": status, "notes": notes})
        if status == "warn":
            issues["warn"].append(f"{sym}: " + "; ".join(notes))
    indices = []
    for sym, name in universe.INDICES.items():
        col = P.index.get(sym)
        ok = np.nonzero(np.isfinite(col))[0] if col is not None else []
        indices.append({"symbol": sym, "name": name, "first": str(P.days[int(ok[0])]) if len(ok) else None,
                        "last": str(P.days[int(ok[-1])]) if len(ok) else None, "rows": int(len(ok))})
    if T < MIN_CALENDAR_DAYS:
        issues["fail"].append(f"calendar has only {T} sessions (NIFTY 50 daily history incomplete)")
    bad_share = total_bad / max(total_rows, 1)
    if bad_share > MAX_BAD_SHARE:
        issues["fail"].append(f"{bad_share:.2%} of candles violate OHLC rules")
    status = "fail" if issues["fail"] else ("warn" if issues["warn"] else "ok")
    starts = sorted(s["first"] for s in stocks if s.get("first"))
    return {
        "generated_at": datetime.now(IST).isoformat(timespec="seconds"), "status": status,
        "calendar": {"first": str(P.days[0]), "last": str(last_day), "sessions": T},
        "stocks_total": N, "stocks_with_data": sum(1 for s in stocks if s["rows"]),
        "candles": total_rows, "bad_ohlc_share_pct": round(bad_share * 100, 4),
        "stocks_by_start_year": _by_year(starts),
        "fail": issues["fail"], "warn_count": len(issues["warn"]),
        "breaks": {"rule": "one-day move >= +100% or <= -75%, or >= 20 sessions without candles: history restarts "
                           "after the last break (no feature, signal or trade spans one)",
                   "stocks": len(P.breaks or {}),
                   "list": {k: v for k, v in sorted((P.breaks or {}).items())}},
        "survivorship": ("Universe = TODAY's F&O list applied to all past years: stocks that were dropped from F&O "
                         "or delisted are missing, and stocks that joined later are included before they were "
                         "F&O-eligible. This flatters long trend strategies, most in early years. Compare results "
                         "with the equal-weight universe benchmark (same bias) and with recent years."),
        "adjustment": ("Fyers daily candles are back-adjusted for splits and bonuses (verified on RELIANCE and "
                       "MCX); dividends are not adjusted (price returns). Top-ups re-download a stock whose "
                       "history Fyers has re-adjusted."),
        "stocks": stocks, "indices": indices,
    }


def _by_year(starts: list[str]) -> dict:
    out: dict = {}
    for s in starts:
        out[s[:4]] = out.get(s[:4], 0) + 1
    return out


def save(rep: dict) -> None:
    with pg.connect() as conn:
        conn.execute("INSERT INTO app_settings (key, value, updated_at) VALUES ('swing_quality', %s, now())"
                     " ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()",
                     (json.dumps(rep, default=str),))
        conn.commit()


def latest() -> dict | None:
    with pg.connect() as conn:
        row = conn.execute("SELECT value FROM app_settings WHERE key = 'swing_quality'").fetchone()
    return row[0] if row else None
