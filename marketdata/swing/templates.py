"""Phase-3 baseline experiments, written BEFORE any result was seen. Each is registered as-is (all unlisted
values take the defaults in strategy / simulate / costs / registry, which the frozen spec then states).

Shared design: F&O stocks, signals at the close, entry at the next open, initial stop 2 ATR, chandelier trailing
stop 3 ATR, forced exit on the session before the monthly expiry (next month's contract when fewer than 5
sessions remain), 1% equity risk per trade, max 10 positions, no leverage, stock-futures costs.
Research period 2010-01-01 .. 2024-12-31; holdout 2025-01-01 onward (scored once, later).
"""
from __future__ import annotations

COMMON_CRITERIA_NOTE = ("Pass: all registry.DEFAULT_CRITERIA (positive net per trade, >= 300 trades, clustered t >= 2, "
                        "DSR >= 0.95, >= 60% profitable years, top-10 stocks <= 50% and best day <= 10% of profit, "
                        "max drawdown <= 30%, Sharpe above the equal-weight universe and the momentum top-10).")

BASELINES = {
    "trend-rule": {
        "name": "Trend baseline: breakout + pullback, trend-score ranking (long, futures)",
        "hypothesis": ("F&O stocks breaking out of a 55-session high on volume in an uptrend, or pulling back to "
                       "the 20-EMA inside a strong uptrend, ranked by trend quality + relative strength + nearness "
                       "to the 52-week high + up/down volume, earn a positive net return held up to the session "
                       "before expiry, in non-bearish market regimes. " + COMMON_CRITERIA_NOTE),
        "strategy": {"setups": ["breakout", "pullback"], "sides": ["long"], "ranker": "trend_score"},
    },
    "trend-random": {
        "name": "Null model: same setups, RANDOM ranking (long, futures)",
        "hypothesis": ("Control for trend-rule. If trend-rule's edge comes from the setups and exits rather than "
                       "from its ranking, this does about as well. trend-rule must beat it for the ranking to count."),
        "strategy": {"setups": ["breakout", "pullback"], "sides": ["long"], "ranker": "random"},
    },
    "trend-momentum": {
        "name": "Same setups ranked by 12-1 month momentum (long, futures)",
        "hypothesis": ("Simple-momentum baseline inside the trend setups: ranking candidates by 12-1 month "
                       "momentum alone is as good as the trend score. " + COMMON_CRITERIA_NOTE),
        "strategy": {"setups": ["breakout", "pullback"], "sides": ["long"], "ranker": "momentum"},
    },
    "trend-longshort": {
        "name": "Trend baseline long + short (futures)",
        "hypothesis": ("Adding mirrored short setups (breakdowns / rallies in downtrends) in weak and strong "
                       "bearish regimes improves risk-adjusted net returns over long-only. " + COMMON_CRITERIA_NOTE),
        "strategy": {"setups": ["breakout", "pullback"], "sides": ["long", "short"], "ranker": "trend_score"},
    },
    "trend-logit": {
        "name": "Logistic regression ranking of the same candidates (long, futures)",
        "hypothesis": ("A walk-forward L2 logistic regression on 24 causal features (trend, momentum, relative "
                       "strength, volume/accumulation proxies, volatility, weekly/monthly trend, market regime, "
                       "breadth, VIX), trained to predict a net-profitable trade, selects better candidates than "
                       "the hand-made trend score. " + COMMON_CRITERIA_NOTE),
        "strategy": {"setups": ["breakout", "pullback"], "sides": ["long"], "ranker": "model"},
        "model": {"type": "logit", "l2": 1.0, "embargo_sessions": 25, "first_test_year": 2010},
    },
    "rotation-momentum": {
        "name": "Momentum rotation, expiry to expiry (long futures, top 10)",
        "hypothesis": ("POST-HOC, disclosed: suggested by the momentum top-10 benchmark seen in SW-0001..0005 "
                       "(research-period CAGR 27.5%, Sharpe 1.17), so the research period cannot validate it; only the "
                       "untouched holdout can. On each monthly expiry day buy the 10 F&O stocks with the best 12-1 "
                       "month momentum that trade above their 200-EMA, as near-month futures at the next open, about "
                       "10% of equity each, a 3-ATR disaster stop, and exit on the session before the next expiry. "
                       "Expected: net positive after futures costs and carry, beating the F&O equal-weight universe. "
                       + COMMON_CRITERIA_NOTE),
        "strategy": {"setups": ["rotation"], "sides": ["long"], "ranker": "momentum", "regime_long": [0, 1, 2, 3, 4]},
        "exits": {"stop_atr": 3.0, "trail_atr": None, "min_sessions_to_expiry": 5},
        "portfolio": {"max_positions": 10, "max_position_pct": 10.0, "risk_pct": 1.5},
    },
    "rotation-momentum-regime": {
        "name": "Momentum rotation with market-regime filter (long futures, top 10)",
        "hypothesis": ("ONE change vs rotation-momentum: new positions only when the market regime is sideways or "
                       "better (NIFTY 50 trend + breadth), cash otherwise. Expected: smaller drawdowns (momentum "
                       "crashes happen in bear markets) at a similar or better Sharpe. POST-HOC like its parent. "
                       + COMMON_CRITERIA_NOTE),
        "strategy": {"setups": ["rotation"], "sides": ["long"], "ranker": "momentum", "regime_long": [2, 3, 4]},
        "exits": {"stop_atr": 3.0, "trail_atr": None, "min_sessions_to_expiry": 5},
        "portfolio": {"max_positions": 10, "max_position_pct": 10.0, "risk_pct": 1.5},
    },
    "rotation-momentum-cash-yield": {
        "name": "Momentum rotation, futures, idle cash earns 6% (accounting fix of SW-0006)",
        "hypothesis": ("ONE change vs rotation-momentum (SW-0006), an accounting fix found after seeing its result: "
                       "futures were charged ~5.5%/yr carry on the notional while the capital not needed as margin "
                       "earned nothing. Here capital not locked as exchange margin (20% of the futures notional) "
                       "earns 6.0%/yr (a liquid fund; below the 6.5% cash benchmark). Expected: CAGR roughly 4-5 points "
                       "higher, same trades. POST-HOC like its parent. " + COMMON_CRITERIA_NOTE),
        "strategy": {"setups": ["rotation"], "sides": ["long"], "ranker": "momentum", "regime_long": [0, 1, 2, 3, 4]},
        "exits": {"stop_atr": 3.0, "trail_atr": None, "min_sessions_to_expiry": 5},
        "portfolio": {"max_positions": 10, "max_position_pct": 10.0, "risk_pct": 1.5,
                      "cash_yield_pct_year": 6.0, "futures_margin_pct": 20.0},
    },
    "rotation-momentum-delivery": {
        "name": "Momentum rotation in delivery, retained names kept, idle cash earns 6%",
        "hypothesis": ("Changes vs rotation-momentum-cash-yield, found after seeing SW-0006: delivery (cash) shares "
                       "instead of futures, so no expiry exit and no carry; on each monthly expiry day only names "
                       "that left the top 10 are sold and only new names bought (retained names cost nothing), as the "
                       "momentum top-10 benchmark does. Same signal, ranking, 3-ATR disaster stop and sizing; delivery "
                       "costs (STT 0.1% both sides, stamp, Rs 16 DP charge per sale). Expected: fewer round trips and "
                       "a result closer to the momentum benchmark. POST-HOC. " + COMMON_CRITERIA_NOTE),
        "strategy": {"setups": ["rotation"], "sides": ["long"], "ranker": "momentum", "regime_long": [0, 1, 2, 3, 4]},
        "exits": {"stop_atr": 3.0, "trail_atr": None, "min_sessions_to_expiry": 5, "rotation_retain": True},
        "portfolio": {"max_positions": 10, "max_position_pct": 10.0, "risk_pct": 1.5, "cash_yield_pct_year": 6.0},
        "costs": {"vehicle": "cash"},
    },
    "rotation-momentum-delivery-pit": {
        "name": "Momentum rotation in delivery, POINT-IN-TIME F&O universe (survivorship check of SW-0010)",
        "hypothesis": ("ONE change vs rotation-momentum-delivery (SW-0010): candidates are only the stocks that were "
                       "in F&O in each expiry cycle (NSE bhavcopies; renames followed; former members with Fyers "
                       "history included), not today's list applied to the past. Ranks, breadth and the benchmarks use "
                       "the same point-in-time list. Expected: lower returns than SW-0010 (survivorship and "
                       "look-ahead inclusion removed). The idea passes this check if it still has a positive net per "
                       "trade with clustered t >= 2 and a Sharpe above the point-in-time equal-weight universe. Its "
                       "holdout period was already seen through SW-0010, so it is not a fresh test. "
                       + COMMON_CRITERIA_NOTE),
        "strategy": {"setups": ["rotation"], "sides": ["long"], "ranker": "momentum", "regime_long": [0, 1, 2, 3, 4],
                     "universe": "pit"},
        "exits": {"stop_atr": 3.0, "trail_atr": None, "min_sessions_to_expiry": 5, "rotation_retain": True},
        "portfolio": {"max_positions": 10, "max_position_pct": 10.0, "risk_pct": 1.5, "cash_yield_pct_year": 6.0},
        "costs": {"vehicle": "cash"},
    },
}
