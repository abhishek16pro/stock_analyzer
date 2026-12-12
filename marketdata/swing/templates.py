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
}
