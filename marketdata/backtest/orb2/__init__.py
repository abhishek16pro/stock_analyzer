"""ORB v2: stock-specific ORB research system.

The original strategy (marketdata/backtest/orb.py, "ORB v1") is untouched and serves as the baseline.

Modules
  features   causal per-day / per-minute features (ATR, ADR, running range, efficiency ratio, swings)
  regime     market regime at the moment of entry (trending / sideways / high volatility)
  engine     minute-by-minute simulator shared by both setups (positions, stops, targets, partials,
             trailing, time exit, square-off) vectorised over (combination x day)
  setups     breakout continuation and reversal-after-retest signal logic
  combined   merges a stock's frozen breakout and reversal configurations, one position at a time
  metrics    per-trade statistics in points and R (expectancy, PF, drawdown, streaks, bootstrap ranges)
  optimize   per-stock staged grid search with anchored walk-forward, stability scoring, frozen
             verification on the most recent months
  study      runs a study over a universe in worker processes and stores reports
"""
