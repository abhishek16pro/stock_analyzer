"""Subscriptions (the user's selected stocks) and service settings, stored in Postgres."""
from __future__ import annotations

from psycopg.types.json import Jsonb


def active_symbols(conn) -> list[str]:
    return [r[0] for r in conn.execute(
        "SELECT symbol FROM subscriptions WHERE active ORDER BY symbol").fetchall()]


def add(conn, symbols: list[str]) -> dict:
    """Subscribe symbols: (re)activate and queue a backfill. Unknown symbols are rejected."""
    symbols = sorted(set(symbols))
    known = {r[0] for r in conn.execute(
        "SELECT symbol FROM instruments WHERE symbol = ANY(%s)", (symbols,)).fetchall()}
    unknown = [s for s in symbols if s not in known]
    valid = [s for s in symbols if s in known]
    if valid:
        conn.execute("""
            INSERT INTO subscriptions (symbol, active, backfill_status)
            SELECT unnest(%s::text[]), TRUE, 'pending'
            ON CONFLICT (symbol) DO UPDATE SET
                active = TRUE, updated_at = now(),
                backfill_status = CASE WHEN subscriptions.active AND subscriptions.backfill_status IN ('running', 'done')
                                       THEN subscriptions.backfill_status ELSE 'pending' END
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


def queue_backfill(conn, symbols: list[str] | None = None, full: bool = False) -> int:
    """Mark subscriptions for (re)backfill. None = all active."""
    sql = ("UPDATE subscriptions SET backfill_status = 'pending', backfill_full = %s, updated_at = now()"
           " WHERE active AND backfill_status <> 'running'")
    params: list = [full]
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
    out = {"pending": 0, "running": 0, "done": 0, "error": 0}
    out.update(dict(rows))
    out["active"] = sum(out[k] for k in ("pending", "running", "done", "error"))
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
