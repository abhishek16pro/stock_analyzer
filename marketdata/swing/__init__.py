"""Swing Lab: multi-day trend trades in NSE stocks that have F&O contracts, closed before the monthly expiry.

  universe.py   F&O underlyings (Fyers NSE_FO master) + the benchmark / sector indices
  download.py   daily candles through the existing collector; split/bonus re-adjustment check on top-up
  expiry.py     NSE monthly stock-derivative expiry calendar
  panel.py      daily candles -> aligned date x stock matrices
  quality.py    data-quality report (gate before any research run)
  features.py   causal daily features (completed bars only)
  strategy.py   regime, setups, candidate scores
  costs.py      Indian F&O / delivery cost model + per-stock spread estimate
  simulate.py   portfolio simulation (next-open entries, gaps through stops, expiry exits, limits)
  metrics.py    trade, portfolio and multiple-testing statistics
  ml.py         walk-forward logistic regression ranking (numpy)
  registry.py   pre-registered, insert-only experiments
"""
