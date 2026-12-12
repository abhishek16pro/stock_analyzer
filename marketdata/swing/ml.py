"""Walk-forward logistic-regression ranking of trend candidates (numpy only: scikit-learn is not installed and
native ML wheels may be blocked by Application Control on this machine).

Label: the NET R-multiple of the trade the rules would take on that candidate (same entry, stop, trailing, expiry
exit and costs as the portfolio simulation, see `outcome`), as a class: net R > 0.
Walk-forward: for each test year Y, train on candidates whose trade had EXITED before Y's first session minus an
embargo (purging overlapping labels), standardise with the training sample's statistics only, fit an L2-penalised
logistic regression per side, and score Y's candidates. The holdout is scored by a model trained on everything
before it (minus the embargo). Scores are probabilities; the portfolio takes the highest first.
"""
from __future__ import annotations

import logging
import math
from datetime import date

import numpy as np

from .costs import from_dict as cost_from_dict
from .expiry import ExpiryCalendar
from .features import Features
from .panel import Panel
from .simulate import EXIT_DEFAULTS

log = logging.getLogger(__name__)

FEATURES = ["trend_q90", "rs_63", "rs_126", "mom_12_1", "dist_52wh", "updown_vol", "cmf20", "rel_vol", "vol_ratio",
            "range20_atr", "ext20", "ema50_slope", "adx14", "atr_pct", "ret_5", "ret_21", "wk_trend", "mo_trend"]
MARKET = ["regime", "breadth50", "breadth200", "vix"]
MODEL_DEFAULTS = {"type": "logit", "l2": 1.0, "embargo_sessions": 25, "first_test_year": 2010, "min_train": 800}


def outcome(P: Panel, F: Features, s: int, j: int, side: int, X: dict, cost, cal: ExpiryCalendar,
            notional: float = 500000.0, sp: np.ndarray | None = None) -> tuple[int, float, float] | None:
    """(exit index, net R, net %) of one trade signalled on day s, alone (no portfolio). Same rules as simulate."""
    o, h, l, c = P.o, P.h, P.l, P.c
    t = s + 1
    if t >= P.T or not np.isfinite(o[t, j]) or not np.isfinite(F["atr14"][s, j]):
        return None
    ex = cal.expiry_for_entry(t, int(X["min_sessions_to_expiry"]))
    if ex is None:
        return None
    last_hold = min(ex[1], P.T - 1)
    dist = X["stop_atr"] * F["atr14"][s, j]
    entry = float(o[t, j])
    stop = entry - side * dist
    best = entry
    target = entry + side * X["target_atr"] * F["atr14"][s, j] if X["target_atr"] else None
    ema_exit = F[X["trend_exit"]] if X["trend_exit"] else None
    if sp is None:
        from .simulate import spread_array
        sp = spread_array(F, c, cost)
    hs_in = float(sp[s, j]) * 50 if np.isfinite(sp[s, j]) else 0.25
    hs_out, pending, k = hs_in, False, t
    px, stop_fill = None, False
    while k <= last_hold:
        if k > t and np.isfinite(o[k, j]):
            if pending:
                px = o[k, j]
                break
            if (side == 1 and o[k, j] <= stop) or (side == -1 and o[k, j] >= stop):
                px, stop_fill = o[k, j], True
                break
        if np.isfinite(h[k, j]):
            if (side == 1 and l[k, j] <= stop) or (side == -1 and h[k, j] >= stop):
                px, stop_fill = stop, True
                break
            if target is not None and (h[k, j] >= target if side == 1 else l[k, j] <= target):
                px = (max(target, o[k, j]) if side == 1 else min(target, o[k, j])) if k > t else target
                break
        if k >= last_hold:
            px = c[k, j] if np.isfinite(c[k, j]) else None
            break
        if np.isfinite(c[k, j]):
            if ema_exit is not None and np.isfinite(ema_exit[k, j]):
                pending = (side == 1 and c[k, j] < ema_exit[k, j]) or (side == -1 and c[k, j] > ema_exit[k, j])
            if X["trail_atr"] and np.isfinite(F["atr14"][k, j]):
                if side == 1:
                    best = max(best, c[k, j])
                    stop = max(stop, best - X["trail_atr"] * F["atr14"][k, j])
                else:
                    best = min(best, c[k, j])
                    stop = min(stop, best + X["trail_atr"] * F["atr14"][k, j])
            if np.isfinite(sp[k, j]):
                hs_out = float(sp[k, j]) * 50
        k += 1
    if px is None or not np.isfinite(px):
        return None
    qty = notional / entry
    held = k - t + 1
    gross = side * qty * (px - entry)
    cst = (qty * entry * cost.side_pct(side == 1, notional, hs_in) / 100 +
           qty * px * cost.side_pct(side != 1, qty * px, hs_out, stop_fill) / 100)
    if cost.vehicle == "futures" and side == 1:
        cst += notional * cost.carry_pct_year / 100 * held / 250 * cost.mult
    net = gross - cst
    return k, net / (qty * dist), net / notional * 100


def design(F: Features, rows: np.ndarray, cols: np.ndarray, setup: np.ndarray) -> np.ndarray:
    parts = [F[k][rows, cols] for k in FEATURES]
    parts += [F.m[k][rows] for k in MARKET]
    parts += [(setup == 1).astype(float), (setup == 2).astype(float)]
    return np.column_stack(parts)


def fit_logit(X: np.ndarray, y: np.ndarray, l2: float, iters: int = 50) -> np.ndarray:
    """L2-penalised logistic regression by Newton-Raphson (IRLS). X already standardised; intercept added here
    and not penalised."""
    Xb = np.column_stack([np.ones(len(X)), X])
    w = np.zeros(Xb.shape[1])
    pen = np.full(Xb.shape[1], l2)
    pen[0] = 0.0
    for _ in range(iters):
        z = np.clip(Xb @ w, -30, 30)
        p = 1 / (1 + np.exp(-z))
        g = Xb.T @ (p - y) + pen * w
        Hm = (Xb * (p * (1 - p))[:, None]).T @ Xb + np.diag(pen)
        step = np.linalg.solve(Hm, g)
        w -= step
        if np.max(np.abs(step)) < 1e-7:
            break
    return w


def predict(w: np.ndarray, X: np.ndarray) -> np.ndarray:
    z = np.clip(w[0] + X @ w[1:], -30, 30)
    return 1 / (1 + np.exp(-z))


class Scaler:
    def __init__(self, X: np.ndarray):
        self.lo = np.nanpercentile(X, 1, axis=0)
        self.hi = np.nanpercentile(X, 99, axis=0)
        Xc = np.clip(X, self.lo, self.hi)
        self.mu = np.nanmean(Xc, axis=0)
        sd = np.nanstd(Xc, axis=0)
        self.sd = np.where(sd > 0, sd, 1.0)

    def __call__(self, X: np.ndarray) -> np.ndarray:
        Z = (np.clip(X, self.lo, self.hi) - self.mu) / self.sd
        return np.where(np.isfinite(Z), Z, 0.0)       # missing -> training mean


def samples(P: Panel, F: Features, cands: dict, spec: dict, cal: ExpiryCalendar) -> dict:
    X = {**EXIT_DEFAULTS, **spec["exits"]}
    cost = cost_from_dict(spec["costs"])
    from .simulate import spread_array
    sp = spread_array(F, P.c, cost)
    out = {}
    for side_name, codes in cands.items():
        sg = 1 if side_name == "long" else -1
        rows, cols = np.nonzero(codes)
        keep, exit_idx, net_r = [], [], []
        for i, (s, j) in enumerate(zip(rows, cols)):
            r = outcome(P, F, int(s), int(j), sg, X, cost, cal, sp=sp)
            if r is None:
                continue
            keep.append(i)
            exit_idx.append(r[0])
            net_r.append(r[1])
        keep = np.array(keep, dtype=int)
        rows, cols = rows[keep], cols[keep]
        out[side_name] = {"rows": rows, "cols": cols, "setup": codes[rows, cols], "exit": np.array(exit_idx),
                          "net_r": np.array(net_r), "X": design(F, rows, cols, codes[rows, cols])}
        log.info("%s: %d labelled candidates", side_name, len(rows))
    return out


def walk_forward_scores(P: Panel, F: Features, cands: dict, spec: dict, cal: ExpiryCalendar,
                        holdout: bool = False, window: tuple[int, int] | None = None) -> dict:
    """Scores for candidates whose ENTRY day falls in the research years (one model per year), in the holdout, or
    in an explicit [a, b) window of entry-day indices (next-session signals: (T, T + 1))."""
    m = {**MODEL_DEFAULTS, **(spec.get("model") or {})}
    hs = P.day_index(date.fromisoformat(spec["periods"]["holdout_start"]))
    S = samples(P, F, cands, spec, cal)
    years = sorted({d.year for d in P.days})
    if window:
        windows = [window]
    elif holdout:
        windows = [(hs, P.T)]
    else:
        starts = [P.day_index(date(y, 1, 1)) for y in years if m["first_test_year"] <= y]
        windows = [(a, min(b, hs)) for a, b in zip(starts, starts[1:] + [hs]) if a < hs]
    scores = {}
    fits = []
    for side_name, d in S.items():
        sc = np.full(P.c.shape, np.nan)
        for a, b in windows:
            train = d["exit"] < a - m["embargo_sessions"]           # label known before the embargo
            test = (d["rows"] >= a - 1) & (d["rows"] < b - 1)       # signals whose entry falls in [a, b)
            if train.sum() < m["min_train"] or not test.any():
                continue
            scaler = Scaler(d["X"][train])
            y = (d["net_r"][train] > 0).astype(float)
            w = fit_logit(scaler(d["X"][train]), y, float(m["l2"]))
            sc[d["rows"][test], d["cols"][test]] = predict(w, scaler(d["X"][test]))
            fits.append({"side": side_name, "test_start": str(P.days[a]), "train_n": int(train.sum()),
                         "base_rate": round(float(y.mean()), 4)})
        scores[side_name] = sc
    log.info("logit walk-forward: %d fits", len(fits))
    return scores
