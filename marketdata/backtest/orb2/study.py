"""ORB v2 studies: run optimise_stock for each stock in worker processes and store the results.

A study is one optimisation run over a list of stocks (a universe or a single stock). Every stock is
optimised, verified and reported on its own; nothing is aggregated across stocks.

Stored per study:
  orb2_studies   settings, symbol list, code version (hash of the strategy source), progress
  orb2_reports   one full report per stock (+ a compact summary row)
  orb2_trades    the trades of each stock's frozen configurations (breakout, reversal, combined)
  data/orb2/study_<id>/<symbol>.json.gz   every tested combination with its optimisation-period stats
                                          and each walk-forward fold's pick (reproducibility)

Sector studies (sector.py) are studies with settings["sector"]: after a stock is optimised, its frozen
configurations are run unchanged on every other stock of the sector (orb2_sector_results), and when all stocks
are done the configurations are ranked by cross-stock consistency (orb2_sector_studies.ranking).
"""
from __future__ import annotations

import gzip
import hashlib
import json
import logging
import os
import threading
import time
from datetime import date
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, ThreadPoolExecutor, wait
from pathlib import Path

import numpy as np

from ...config import ROOT
from ...db import postgres as pg
from ...sessions import session_for
from .. import data
from . import optimize as op
from . import regime as rg
from . import sector as sec
from .engine import REASONS

log = logging.getLogger(__name__)
RECORD_DIR = ROOT / "data" / "orb2"
_SRC = Path(__file__).parent


def code_version() -> str:
    h = hashlib.sha1()
    for p in sorted(_SRC.glob("*.py")) + [_SRC.parent / "data.py", _SRC.parent / "orb.py",
                                           _SRC.parent.parent / "sessions.py"]:
        h.update(p.read_bytes().replace(b"\r\n", b"\n"))      # same hash on Windows (CRLF) and Linux checkouts
    return h.hexdigest()[:12]


def _worker(symbol: str, settings: dict, study_id: int):
    """Runs in a worker process. Returns (symbol, report, trade rows, sector validation or None)."""
    try:
        report, store = op.optimise_stock(symbol, settings)
    except Exception as exc:  # report the failure for this stock, keep the study going
        import traceback
        return symbol, {"symbol": symbol, "status": "error", "error": f"{type(exc).__name__}: {exc}",
                        "trace": traceback.format_exc()[-2000:]}, [], None
    rec = store.pop("_records", None)
    if rec:
        d = RECORD_DIR / f"study_{study_id}"
        d.mkdir(parents=True, exist_ok=True)
        with gzip.open(d / f"{symbol.replace(':', '_')}.json.gz", "wt", encoding="utf-8") as fh:
            json.dump({"symbol": symbol, "settings": settings, "setups": rec}, fh)
    vstart = report.get("data", {}).get("verify_start")
    validation = None
    if settings.get("sector") and report.get("status") == "done":
        configs = {k: report["setups"][k]["config"] for k in ("breakout", "reversal")
                   if report["setups"].get(k, {}).get("config")}
        try:
            validation = {"configs": configs,
                          "validation": sec.validate(symbol, configs, settings["sector"]["symbols"], settings)
                          if configs else {}}
        except Exception as exc:
            validation = {"configs": configs, "validation": {}, "error": f"{type(exc).__name__}: {exc}"}
    return symbol, report, _trade_rows(symbol, store, vstart), validation


def _trade_rows(symbol: str, store: dict, vstart: str | None) -> list[tuple]:
    rows = []
    ses = session_for(symbol)
    v_ord = data.date_to_ordinal(date.fromisoformat(vstart)) if vstart else None
    for setup, t in store.items():
        if not t or not len(t.get("day", [])):
            continue
        for i in range(len(t["day"])):
            d = int(t["date"][i]) if "date" in t else None
            if d is None:
                continue
            reg = t.get("regime")
            rows.append((
                symbol, setup, "verification" if v_ord is not None and d >= v_ord else "optimisation",
                data.ordinal_to_date(d), int(t["side"][i]), ses.time(int(t["entry_t"][i])),
                ses.time(int(t["exit_t"][i]) + 1), float(t["entry"][i]), _f(t["stop"][i]), _f(t["target"][i]),
                float(t["exit"][i]), REASONS[int(t["reason"][i])], bool(t["partial"][i]), float(t["pts"][i]),
                float(t["r"][i]), _f(t["mfe"][i]), _f(t["mae"][i]),
                rg.REGIMES[int(reg[i])] if reg is not None and np.isfinite(reg[i]) else None,
                str(t["setup"][i]) if "setup" in t else setup,
                (str(t["contract"][i]) or None) if "contract" in t else None))
    return rows


def _f(x):
    x = float(x)
    return x if np.isfinite(x) else None


def summary_row(rep: dict) -> dict:
    """Compact per-stock row for the study table (no cross-stock totals anywhere)."""
    out = {"status": rep.get("status"), "error": rep.get("error")}
    if rep.get("status") != "done":
        return out
    rb, st = rep.get("robustness", {}), rep.get("setups", {})
    for k in ("breakout", "reversal", "combined"):
        e = st.get(k, {})
        o, v = e.get("optimisation", {}), e.get("verification", {})
        out[k] = {"verdict": rb.get(k, {}).get("verdict"),
                  "opt": {x: o.get(x) for x in ("trades", "win_rate", "profit_factor", "expectancy_r", "net_pts")},
                  "ver": {x: v.get(x) for x in ("trades", "win_rate", "profit_factor", "expectancy_r", "net_pts")},
                  "wf_exp_r": e.get("walk_forward", {}).get("combined_test_windows", {}).get("expectancy_r")}
    out["suitability"] = rep.get("recommendation", {}).get("suitability")
    out["best_overall"] = rep.get("recommendation", {}).get("best_overall")
    return out


class StudyManager:
    """One study at a time in a background thread; stocks spread over a process pool."""

    def __init__(self, workers: int | None = None):
        self.workers = workers or max(1, min(10, (os.cpu_count() or 2) - 2))
        self._jobs = ThreadPoolExecutor(max_workers=1, thread_name_prefix="orb2")
        self._cancel: set[int] = set()
        self.active: int | None = None

    @staticmethod
    def recover() -> None:
        with pg.connect() as conn:
            conn.execute("UPDATE orb2_studies SET status = 'error', error = 'interrupted (service restarted)',"
                         " finished_at = now() WHERE status IN ('running', 'queued')")
            conn.commit()

    def submit(self, symbols: list[str], name: str | None = None, settings: dict | None = None,
               wait_done: bool = False, echo=None, sector: dict | None = None) -> int:
        """sector: {id, name, dates, costs} makes it a sector study (settings carry window, costs and symbols)."""
        s = {**op.SETTINGS, **(settings or {})}
        with pg.connect() as conn:
            sid = conn.execute(
                "INSERT INTO orb2_studies (name, symbols, settings, code_version, progress)"
                " VALUES (%s, %s, %s, %s, %s) RETURNING id",
                (name, symbols, json.dumps(s), code_version(),
                 json.dumps({"done": 0, "total": len(symbols)}))).fetchone()[0]
            if sector:
                conn.execute("INSERT INTO orb2_sector_studies (study_id, sector_id, sector_name, dates, costs)"
                             " VALUES (%s, %s, %s, %s, %s)",
                             (sid, sector.get("id"), sector["name"], json.dumps(sector["dates"]),
                              json.dumps(sector["costs"])))
            conn.commit()
        fut = self._jobs.submit(self._run, sid, symbols, s, echo)
        if wait_done:
            fut.result()
        return sid

    def cancel(self, sid: int) -> None:
        self._cancel.add(sid)

    def shutdown(self) -> None:
        self._jobs.shutdown(wait=False, cancel_futures=True)

    def _run(self, sid: int, symbols: list[str], s: dict, echo=None) -> None:
        self.active = sid
        t0 = time.monotonic()
        done, errors = 0, 0
        try:
            with pg.connect() as conn:
                conn.execute("UPDATE orb2_studies SET status = 'running' WHERE id = %s", (sid,))
                conn.commit()
            with ProcessPoolExecutor(max_workers=min(self.workers, len(symbols))) as pool:
                pending = {pool.submit(_worker, sym, s, sid) for sym in symbols}
                while pending:
                    finished, pending = wait(pending, timeout=2, return_when=FIRST_COMPLETED)
                    if sid in self._cancel:
                        for fu in pending:
                            fu.cancel()
                        raise InterruptedError
                    for fu in finished:
                        sym, rep, rows, validation = fu.result()
                        done += 1
                        errors += rep.get("status") != "done"
                        self._store(sid, sym, rep, rows, validation)
                        with pg.connect() as conn:
                            conn.execute("UPDATE orb2_studies SET progress = %s WHERE id = %s",
                                         (json.dumps({"done": done, "total": len(symbols), "errors": errors,
                                                      "last": sym, "elapsed_sec": round(time.monotonic() - t0)}), sid))
                            conn.commit()
                        if echo:
                            echo(sym, rep)
            if s.get("sector"):
                self._rank(sid, symbols)
            status, err = "done", None
        except InterruptedError:
            status, err = "cancelled", None
        except Exception as exc:
            log.exception("ORB v2 study %s failed", sid)
            status, err = "error", f"{type(exc).__name__}: {exc}"
        finally:
            self._cancel.discard(sid)
            self.active = None
        with pg.connect() as conn:
            conn.execute("UPDATE orb2_studies SET status = %s, error = %s, finished_at = now() WHERE id = %s",
                         (status, err, sid))
            conn.commit()
        log.info("ORB v2 study %s %s: %d stocks in %.0fs", sid, status, done, time.monotonic() - t0)

    @staticmethod
    def _rank(sid: int, symbols: list[str]) -> None:
        with pg.connect() as conn:
            exps = {p: {"validation": v} for p, v in conn.execute(
                "SELECT primary_symbol, validation FROM orb2_sector_results WHERE study_id = %s", (sid,)).fetchall()}
            conn.execute("UPDATE orb2_sector_studies SET ranking = %s WHERE study_id = %s",
                         (json.dumps(clean(sec.rank(exps, symbols))), sid))
            conn.commit()

    @staticmethod
    def _store(sid: int, sym: str, rep: dict, rows: list[tuple], validation: dict | None = None) -> None:
        with pg.connect() as conn:
            if validation is not None:
                conn.execute("DELETE FROM orb2_sector_results WHERE study_id = %s AND primary_symbol = %s", (sid, sym))
                conn.execute("INSERT INTO orb2_sector_results (study_id, primary_symbol, configs, validation)"
                             " VALUES (%s, %s, %s, %s)",
                             (sid, sym, json.dumps(clean(validation["configs"])),
                              json.dumps(clean(validation["validation"]))))
            conn.execute("DELETE FROM orb2_reports WHERE study_id = %s AND symbol = %s", (sid, sym))
            conn.execute("INSERT INTO orb2_reports (study_id, symbol, status, summary, report) VALUES (%s,%s,%s,%s,%s)",
                         (sid, sym, rep.get("status", "error"), json.dumps(clean(summary_row(rep))),
                          json.dumps(clean(rep))))
            if rows:
                with conn.cursor() as cur:
                    with cur.copy("COPY orb2_trades (study_id, symbol, setup, period, day, side, entry_time, exit_time,"
                                  " entry, stop, target, exit, reason, partial, pts, r, mfe, mae, regime, source,"
                                  " contract)"
                                  " FROM STDIN") as cp:
                        for r in rows:
                            cp.write_row((sid, *r))
            conn.commit()


def clean(o):
    """JSON-safe copy: numpy scalars/arrays to Python, NaN/inf to None (Postgres JSONB rejects NaN)."""
    if isinstance(o, dict):
        return {str(k): clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    if isinstance(o, np.ndarray):
        return clean(o.tolist())
    if isinstance(o, (np.integer, np.bool_)):
        return o.item()
    if isinstance(o, (float, np.floating)):
        return float(o) if np.isfinite(o) else None
    return o
