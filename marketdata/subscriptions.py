"""Subscriptions (the user's selected stocks) and service settings, stored in Postgres."""
from __future__ import annotations

from psycopg.types.json import Jsonb


def active_symbols(conn, streamable: bool = False) -> list[str]:
    """Active subscriptions. streamable=True leaves out the app's own virtual symbols (continuous commodity
    series), which Fyers' websocket does not know."""
    sql = "SELECT s.symbol FROM subscriptions s JOIN instruments i USING (symbol) WHERE s.active"
    if streamable:
        sql += " AND NOT i.virtual"
    return [r[0] for r in conn.execute(sql + " ORDER BY s.symbol").fetchall()]


def stream_targets(conn, today) -> tuple[list[str], dict[str, str]]:
    """What the websocket should subscribe: the real symbols, plus for each continuous commodity series the
    contract it follows today. Returns (symbols, {continuous symbol: contract})."""
    from .commodities import live_contract, root_of
    symbols = active_symbols(conn, streamable=True)
    aliases = {}
    for (s,) in conn.execute("SELECT s.symbol FROM subscriptions s JOIN instruments i USING (symbol)"
                             " WHERE s.active AND i.category = 'commodity'").fetchall():
        root = root_of(s)
        k = live_contract(conn, root, today) if root else None
        if k:
            aliases[s] = k
    return sorted(set(symbols) | set(aliases.values())), aliases


def commodity_symbols(conn) -> list[str]:
    """Active, already downloaded continuous commodity subscriptions (topped up each morning)."""
    return [r[0] for r in conn.execute(
        "SELECT s.symbol FROM subscriptions s JOIN instruments i USING (symbol)"
        " WHERE s.active AND s.backfilled_at IS NOT NULL AND i.category = 'commodity'").fetchall()]


def downloaded_symbols(conn) -> list[str]:
    """Active subscriptions whose history has been downloaded at least once."""
    return [r[0] for r in conn.execute(
        "SELECT symbol FROM subscriptions WHERE active AND backfilled_at IS NOT NULL ORDER BY symbol").fetchall()]


def add(conn, symbols: list[str]) -> dict:
    """Subscribe symbols (realtime + listed on the dashboard). History is NOT downloaded here:
    the user starts that with the Download button. Unknown symbols are rejected."""
    symbols = sorted(set(symbols))
    known = {r[0] for r in conn.execute(
        "SELECT symbol FROM instruments WHERE symbol = ANY(%s)", (symbols,)).fetchall()}
    unknown = [s for s in symbols if s not in known]
    valid = [s for s in symbols if s in known]
    if valid:
        conn.execute("""
            INSERT INTO subscriptions (symbol, active, backfill_status)
            SELECT unnest(%s::text[]), TRUE, 'none'
            ON CONFLICT (symbol) DO UPDATE SET
                active = TRUE, updated_at = now(),
                backfill_status = CASE WHEN subscriptions.active THEN subscriptions.backfill_status
                                       WHEN subscriptions.backfilled_at IS NOT NULL THEN 'done'
                                       ELSE 'none' END
        """, (valid,))
    conn.commit()
    return {"added": valid, "unknown": unknown}


def remove(conn, symbols: list[str]) -> int:
    """Unsubscribe (stored candles are kept)."""
    cur = conn.execute(
        "UPDATE subscriptions SET active = FALSE, updated_at = now() WHERE symbol = ANY(%s) AND active",
        (list(set(symbols)),))
    conn.commit()
    return cur.rowcount


BACKFILL_SCOPES = ("all", "downloaded", "missing")


def queue_backfill(conn, symbols: list[str] | None = None, full: bool = False, scope: str = "all") -> int:
    """Mark active subscriptions for (re)download. symbols=None means all active ones.
    scope: 'downloaded' = only stocks downloaded before (incremental top-up),
           'missing'    = only stocks never downloaded."""
    if scope not in BACKFILL_SCOPES:
        raise ValueError(f"scope must be one of {BACKFILL_SCOPES}")
    sql = ("UPDATE subscriptions SET backfill_status = 'pending', backfill_full = %s, updated_at = now()"
           " WHERE active AND backfill_status <> 'running'")
    params: list = [full]
    if scope == "downloaded":
        sql += " AND backfilled_at IS NOT NULL"
    elif scope == "missing":
        sql += " AND backfilled_at IS NULL AND backfill_status <> 'pending'"
    if symbols is not None:
        sql += " AND symbol = ANY(%s)"
        params.append(list(set(symbols)))
    cur = conn.execute(sql, params)
    conn.commit()
    return cur.rowcount


def next_pending(conn) -> tuple[str, bool] | None:
    """Claim the oldest pending subscription (newly added stocks first, then EOD refreshes)."""
    row = conn.execute("""
        UPDATE subscriptions SET backfill_status = 'running', backfill_message = NULL, updated_at = now()
         WHERE symbol = (SELECT symbol FROM subscriptions WHERE active AND backfill_status = 'pending'
                          ORDER BY backfilled_at NULLS FIRST, updated_at LIMIT 1 FOR UPDATE SKIP LOCKED)
        RETURNING symbol, backfill_full""").fetchone()
    conn.commit()
    return (row[0], row[1]) if row else None


def finish(conn, symbol: str, ok: bool, message: str | None) -> None:
    conn.execute("""
        UPDATE subscriptions SET backfill_status = %s, backfill_message = %s, backfill_full = FALSE,
               backfilled_at = CASE WHEN %s THEN now() ELSE backfilled_at END, updated_at = now()
         WHERE symbol = %s""", ("done" if ok else "error", message, ok, symbol))
    conn.commit()


def reset_running(conn) -> None:
    """After a restart, anything left 'running' is re-queued."""
    conn.execute("UPDATE subscriptions SET backfill_status = 'pending' WHERE backfill_status = 'running'")
    conn.commit()


def queue_counts(conn) -> dict:
    rows = conn.execute(
        "SELECT backfill_status, count(*) FROM subscriptions WHERE active GROUP BY 1").fetchall()
    out = {"none": 0, "pending": 0, "running": 0, "done": 0, "error": 0}
    out.update(dict(rows))
    out["active"] = sum(out[k] for k in ("none", "pending", "running", "done", "error"))
    return out


def details(conn) -> list[dict]:
    """Active subscriptions with candle coverage per resolution and the latest verify status."""
    rows = conn.execute("""
        WITH subs AS (
            SELECT s.*, i.ticker, i.name, i.category FROM subscriptions s JOIN instruments i USING (symbol)
             WHERE s.active),
        cov AS (
            SELECT c.symbol, c.resolution, count(*) AS n, min(c.ts) AS first, max(c.ts) AS last
              FROM candles c JOIN subs USING (symbol) GROUP BY 1, 2),
        ver AS (
            SELECT DISTINCT ON (symbol, resolution) symbol, resolution, status
              FROM verification_runs WHERE symbol IN (SELECT symbol FROM subs)
             ORDER BY symbol, resolution, run_at DESC)
        SELECT s.symbol, s.ticker, s.name, s.category, s.added_at, s.backfill_status, s.backfill_message,
               s.backfilled_at,
               COALESCE(json_agg(json_build_object(
                   'resolution', cov.resolution, 'rows', cov.n, 'first', cov.first, 'last', cov.last,
                   'verify', ver.status) ORDER BY cov.resolution) FILTER (WHERE cov.symbol IS NOT NULL), '[]')
          FROM subs s
          LEFT JOIN cov ON cov.symbol = s.symbol
          LEFT JOIN ver ON ver.symbol = cov.symbol AND ver.resolution = cov.resolution
         GROUP BY s.symbol, s.ticker, s.name, s.category, s.added_at, s.backfill_status, s.backfill_message,
                  s.backfilled_at
         ORDER BY s.ticker""").fetchall()
    keys = ("symbol", "ticker", "name", "category", "added_at", "backfill_status", "backfill_message",
            "backfilled_at", "series")
    return [dict(zip(keys, r)) for r in rows]


# ------------------------------------------------------------------ settings

def get_setting(conn, key: str, default=None):
    row = conn.execute("SELECT value FROM app_settings WHERE key = %s", (key,)).fetchone()
    return row[0] if row else default


def set_setting(conn, key: str, value) -> None:
    conn.execute("""INSERT INTO app_settings (key, value, updated_at) VALUES (%s, %s, now())
                    ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()""",
                 (key, Jsonb(value)))
    conn.commit()
