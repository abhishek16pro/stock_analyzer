"""Next-session candidates for an experiment's rules, from the latest stored daily candles (paper trading).

Signals are computed on the close of the last stored session and are meant for the NEXT session's open. Shows
the stop distance, a share quantity for the given capital, today's lot size and how many lots that is, and the
monthly expiry the trade must be closed before. Model-ranked experiments are scored by a model trained on all
labels known before the embargo.
"""
from __future__ import annotations

import math

import numpy as np

from . import registry, strategy, universe
from .features import REGIME_NAMES
from .simulate import EXIT_DEFAULTS, PORTFOLIO_DEFAULTS


def next_session(exp_id: str, capital: float | None = None, top: int = 20) -> dict:
    e = registry.detail(exp_id)
    spec = e["spec"]
    P, F, cal = registry.data(spec["strategy"].get("universe", "current"))
    s = P.T - 1
    st = spec["strategy"]
    cands = strategy.candidates(F, P.c, st, cal)
    if st["ranker"] == "model":
        from . import ml
        sc = ml.walk_forward_scores(P, F, cands, spec, cal, window=(s + 1, s + 2))
    else:
        sc = strategy.scores(F, st)
    X = {**EXIT_DEFAULTS, **spec["exits"]}
    S = {**PORTFOLIO_DEFAULTS, **spec["portfolio"]}
    capital = capital or S["capital"]
    lots = registry.universe_lots()
    rows = []
    for side_name, codes in cands.items():
        sg = 1 if side_name == "long" else -1
        for j in np.nonzero(codes[s])[0]:
            j = int(j)
            close, atr = float(P.c[s, j]), float(F["atr14"][s, j])
            dist = X["stop_atr"] * atr
            qty = min(math.floor(capital * S["risk_pct"] / 100 / dist),
                      math.floor(capital * S["max_position_pct"] / 100 / close))
            lot = lots.get(P.symbols[j])
            exp = cal.expiry_for_entry(s + 1, int(X["min_sessions_to_expiry"]))
            rows.append({
                "symbol": P.symbols[j], "side": side_name, "setup": strategy.SETUP_NAMES[int(codes[s, j])],
                "score": round(float(sc[side_name][s, j]), 4) if np.isfinite(sc[side_name][s, j]) else None,
                "close": round(close, 2), "atr14": round(atr, 2),
                "stop_if_filled_at_close": round(close - sg * dist, 2), "stop_distance": round(dist, 2),
                "qty": qty, "lot_size": lot, "lots": round(qty / lot, 2) if lot else None,
                "expiry": str(exp[0]) if exp else None,
                "trend_q90": round(float(F["trend_q90"][s, j]), 3), "rs_126": round(float(F["rs_126"][s, j]), 3),
                "dist_52wh_pct": round(float(F["dist_52wh"][s, j]) * 100, 2),
                "rel_vol": round(float(F["rel_vol"][s, j]), 2),
            })
    rows.sort(key=lambda r: -(r["score"] if r["score"] is not None else -1))
    return {"experiment": exp_id, "signal_day": str(P.days[s]), "regime": REGIME_NAMES[int(F["regime"][s])],
            "breadth50_pct": round(float(F.m["breadth50"][s]) * 100, 1), "capital": capital,
            "max_positions": S["max_positions"], "candidates": len(rows), "top": rows[:top],
            "universe": len(P.symbols),
            "next_expiry": str(cal.expiries[int(np.searchsorted(cal.exp_idx, s, side="left"))])
            if np.searchsorted(cal.exp_idx, s, side="left") < len(cal.expiries) else None,
            "rotation_note": ("rotation experiments only signal on an expiry day; the next one is next_expiry"
                              if "rotation" in st["setups"] else None)}
