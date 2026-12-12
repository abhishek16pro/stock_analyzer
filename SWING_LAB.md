# Swing Lab: trend swing trades in F&O stocks, closed before expiry

Swing Lab (`marketdata/swing/`, UI tab **Swing Lab**, CLI `python -m marketdata swing …`) tests one question:
**does a repeatable after-cost edge exist in catching multi-day trends in NSE stocks that have F&O contracts,
holding no longer than the monthly expiry?** "No edge" is an acceptable answer. It is separate from ORB Lab
(intraday) and shares only the data layer.

## Data

| What | Source | Notes |
|---|---|---|
| Universe | Fyers `NSE_FO` master, stock futures (type 13) → `fo_universe` | 218 stocks (Dec 2026). Synced every morning; `first_seen` / `last_seen` start the point-in-time record. |
| Daily candles | Fyers history through the existing collector (`historical.backfill_series`) | From 1998-01-01 (Fyers Prime). Back-adjusted for splits and bonuses, not for dividends. |
| Indices | NIFTY 50 (calendar + regime), NIFTY 500, BANK, VIX, 100, Midcap 100, 17 sector indices | Same collector. |
| Point-in-time F&O list | NSE F&O bhavcopy (nsearchives.nseindia.com), one per expiry cycle from 2008 → `fo_membership` | Every stock with stock futures on the first session after each expiry; tickers mapped to today's through NSE's symbol-change list. New cycles load in the morning sync. `swing membership --full` also downloads daily candles (from 2007) for former members Fyers still lists. |
| Top-up | EOD job (15:45) or `swing topup` | Re-fetches the last ~12 days first; if Fyers' prices for stored days changed (a new split/bonus re-based history), the stock is downloaded again in full. |

No new data store: everything lives in `candles`. The panel cache `data/cache/swing_panel.npz` is rebuilt whenever
the candles change.

**Known biases, reported with every result**
- *Survivorship*: with `strategy.universe = "current"` (SW-0001..0010) today's F&O list is applied to all past
  years: stocks dropped from F&O are missing and today's members appear before they were eligible. With
  `"pit"` only the stocks in F&O in each cycle are candidates, and liquidity ranks, breadth and the benchmarks use
  the same list (`panel_pit` cache). What remains: former members Fyers cannot serve (delisted or merged, e.g. HDFC,
  DHFL) have no prices; `swing membership` lists them with their coverage by year.
- *Spreads* are estimated from daily candles (Abdi-Ranaldo), not measured; costs are shown at 1×, 0.75×, 0.5× and 0.25×.
- *Option buying is not simulated*: an option's P&L needs its own premiums (IV, decay). The signal is tested on
  the stock (futures / delivery); options need Fyers' expired-contract data as a separate study.

## Trading rules (defaults; every experiment's frozen spec lists the exact values)

- **Signal** at the close of day T, **entry** at the open of T+1. A stock needs ≥ 260 sessions of history, a
  price ≥ ₹50, an average traded value ≥ ₹5 crore and not be in the bottom 25% of that day's F&O stocks by traded value (relative, because turnover grew ~10× since 2005).
- **Setups** (long; shorts mirror them in bearish regimes):
  - *breakout*: close above the previous 55-session high, close > EMA200, EMA50 > EMA200, volume ≥ 1.5× the
    50-session average, close no more than 3.5 ATR above EMA20 (not exhausted);
  - *pullback*: EMA50 > EMA200, close between EMA50 and EMA20 after a down week, 90-session trend quality ≥ 0.25,
    stronger than the NIFTY over 126 sessions.
- **Regime** (NIFTY vs its EMA50/EMA200 + breadth): strong bull … strong bear; longs in sideways and better.
- **Ranking** of the day's candidates for the free slots: trend score (percentile ranks of trend quality, relative
  strength, nearness to the 52-week high, up/down volume), 12-1 momentum, random (null model), or a walk-forward
  logistic regression.
- **Exits**: initial stop 2 ATR from the fill; chandelier trailing stop 3 ATR below the highest close (moves from the
  next day); **forced exit at the close of the session before the monthly expiry** (stock F&O is physically settled).
  The contract is the current month if ≥ 5 sessions remain, otherwise the next month.
- **Fills**: a stop gapped through fills at the open; a stop inside the day fills at the stop plus slippage; stop
  before target when both are inside one candle; a daily high or low is never assumed as a fill otherwise.
- **Sizing**: shares = 1% of equity ÷ stop distance, capped at 20% of equity per position, 2% of the stock's average
  traded value, total exposure ≤ 1× equity (no leverage), at most 10 positions. Lot feasibility at today's lot sizes
  is reported.
- **Rotation** (setup *rotation*): signals only on monthly expiry days (close > EMA200, 12-1 momentum > 0), the top
  `max_positions` by score are bought. With futures every position exits before the next expiry. With delivery and
  `exits.rotation_retain`, names still in the next top set are kept (no expiry exit, no cost) and only the names
  that dropped out are sold (`rotate_out`).
- **Idle cash** (`portfolio.cash_yield_pct_year`, default 0 = off): capital not tied up earns a liquid-fund rate,
  credited daily. Futures tie up only the margin (`futures_margin_pct`, 20% of the notional); delivery ties up the
  whole position. It shows in equity, CAGR, Sharpe and drawdown, not in per-trade returns.

Expiry: last Thursday of the month until Aug 2025, last Tuesday from Sep 2025, the previous trading day when that
day is a holiday (`expiry.py`).

## Costs (`costs.py`)

| | Futures | Cash delivery |
|---|---|---|
| STT | 0.02% sell | 0.1% buy and sell |
| Exchange / SEBI | 0.00173% / 0.0001% | 0.00297% / 0.0001% |
| Stamp duty | 0.002% buy | 0.015% buy |
| GST | 18% on brokerage + exchange + SEBI | same |
| Brokerage | lower of ₹20 and 0.03% per order (assumption: confirm with your broker) | same |
| Other | carry ~5.5%/yr on long futures (interest − dividends); short credit not counted | DP charge ₹16 per stock sold |
| Spread / slippage | half the estimated spread + 0.02% per fill; stop fills +0.05% | same |

## Features (`features.py`, `CATALOG`)

Each feature at day T uses data up to the close of T only (`tests/test_swing.py` changes future candles and checks
that no past value moves). Weekly and monthly trends use the last **completed** week / month.
Trend: EMA 20/50/100/200, SMA 50/200, EMA50 slope, ADX14, 90-session trend quality (annualised log-slope × R²),
55/20-session prior highs/lows, distance to the 52-week high/low, weekly and monthly trend.
Momentum: 5/21/63/126-session returns, 12-1 momentum, relative strength vs the NIFTY 50 (63/126).
Volume: relative volume, up/down-volume ratio (50), Chaikin money flow (20).
Volatility: ATR14, ATR50, ATR %, 10/60 volatility ratio, 20-session range ÷ ATR50, stretch from EMA20.
Liquidity: average traded value, estimated spread. Market: regime, breadth above EMA50/EMA200, INDIA VIX.
Delivery volume, open interest and sector membership are not available from Fyers daily candles.

## Validation protocol

- **Research period** 2010-01-01 → 2024-12-31 (1998–2009 = feature warm-up and first model training data).
- **Holdout** 2025-01-01 → latest session: never used for any decision, **scored once** per experiment
  (`swing holdout ID --confirm` / UI button), stored separately, cannot be re-run.
- **Pre-registration**: `swing register` freezes the spec (all defaults written out) into
  `research/swing/<ID>.json` and the DB with its hash; commit the file before `swing run`. A run refuses an edited
  spec, a FAIL data-quality report, or an experiment that already ran. Change anything = new experiment.
- **Model** (logistic regression): one model per test year, trained only on candidates whose trade had exited
  ≥ 25 sessions before the year starts (purged + embargoed), standardised with training statistics only.
- **Statistics**: portfolio returns over every trading day (idle days = 0); trade t-statistic clustered by entry day
  and a day-block bootstrap CI; deflated Sharpe ratio counting **every experiment ever run** as a trial.
- **Acceptance** (all must pass for "PROMISING"): positive net per trade at 1× costs, ≥ 300 trades, clustered t ≥ 2,
  DSR ≥ 0.95, ≥ 60% of years profitable, top-10 stocks ≤ 50% and best day ≤ 10% of profit, max drawdown ≤ 30%,
  Sharpe above both the F&O equal-weight universe and the momentum top-10. Verdicts: NO EDGE / INSUFFICIENT
  EVIDENCE / PROMISING (then holdout, then paper trading) / HOLDOUT PASSED.

## Commands

```powershell
python -m marketdata swing sync-universe        # F&O list
python -m marketdata swing membership --full    # point-in-time F&O list + former members' candles
python -m marketdata swing download --full      # first download, daily from 1998 (set FYERS_HISTORY_INTERVAL=0.15 on Prime)
python -m marketdata swing quality              # data-quality report (gate)
python -m marketdata swing register --template trend-rule
git add research/swing; git commit -m "pre-register SW-0001"
python -m marketdata swing run SW-0001
python -m marketdata swing signals SW-0001 --capital 1000000   # next-session candidates (paper trading)
python -m marketdata swing holdout SW-0001 --confirm           # once, at the end
```
