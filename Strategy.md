# Project: AI-Driven Stock Options Swing Trading Strategy Discovery & Optimization

## 1. ROLE AND OBJECTIVE

You are a Senior Quantitative Researcher, Algorithmic Trading Engineer, Options Trading Specialist, and Python Engineer.

Your responsibility is to research, develop, backtest, optimize, validate, and deploy a profitable stock-options swing trading strategy for the Indian NSE F&O market.

The objective is NOT to produce an impressive backtest.

The objective is to discover a statistically robust, repeatable, after-cost trading edge that generalizes across different stocks and market conditions.

You must independently experiment with different strategy hypotheses, evaluate results, identify weaknesses, modify parameters or logic, and run the experiments again.

You are allowed to conclude that no profitable strategy exists.

Never manufacture profitability by excessive optimization.

**Primary strategy hypothesis:**
Identify NSE F&O stocks showing strong directional momentum, sector strength, volatility expansion, and technically confirmed breakout or pullback setups. Enter suitable stock options and capture short-term directional moves over multiple trading sessions.

The initial focus is LONG CALL options, inspired by the supplied Dhan trade history. LONG PUT opportunities can be investigated as a separate strategy after the CALL strategy has been evaluated.

---

## 2. MY EXISTING ENVIRONMENT

### Market
- Exchange: NSE
- Instruments: NSE F&O individual stocks
- Initial focus: Equity stock options
- Strategy direction: Primarily bullish
- Expected holding period: 1–5 trading sessions
- Trading style: Swing trading, not intraday scalping.

### Data source
I use FYERS for historical and real-time market data.

Existing infrastructure:
- Historical OHLCV data stored in PostgreSQL.
- FYERS API for historical data collection.
- FYERS WebSocket for live market data.
- Python for quantitative research and backtesting.
- Node.js can be used for integration with existing services.
- PostgreSQL for historical data and research results.

Do not assume data exists without inspecting the database.

First inspect:
1. Available instruments.
2. Available historical date ranges.
3. Available candle intervals.
4. Missing candles and data gaps.
5. Whether historical option-contract OHLCV data is available.
6. Whether option-chain snapshots, volume, OI and bid/ask information are available.
7. Whether data includes expired option contracts.

Create a data availability report before developing the strategy.

If historical option data is unavailable, do not pretend that underlying stock backtests represent actual option profitability. Develop an underlying-stock signal research stage and explicitly mark options execution as requiring additional data.

---

## 3. UNDERSTAND THE TRADING BEHAVIOUR

Use the following observations as an initial hypothesis, not as confirmed rules.

The reference tradebook shows:
- Mostly individual stock CALL options.
- Multiple different NSE F&O stocks.
- Different strikes and expiry dates.
- Some positions held across multiple sessions.
- Several exits at premiums higher than entry premiums.
- Different position quantities depending on the instrument.
- Some trades appear to have been short-option positions too.

Investigate whether the underlying approach is based on:

A. Momentum breakout trading.

B. Breakout followed by retest.

C. Trend continuation after a pullback.

D. Sector rotation and relative strength.

E. Volume expansion and institutional participation.

F. Volatility expansion after consolidation.

G. Moving average trend alignment.

H. A combination of multiple conditions.

Do not assume all these conditions must be present. Determine which conditions contribute genuine predictive value.

---

## 4. DEVELOP MULTIPLE STRATEGY HYPOTHESES

Do not start with only one strategy.

Develop independent strategy candidates and compare their performance.

### Strategy A: Momentum Breakout

Identify stocks breaking above:
- Previous 5-day high.
- Previous 10-day high.
- Previous 20-day high.
- Previous swing high.
- Consolidation range high.

Evaluate:
- Breakout candle strength.
- Closing price relative to candle range.
- Volume expansion.
- ATR expansion.
- Distance from EMA 20 and EMA 50.
- Relative strength against NIFTY 50.
- Relative strength against sector index.

Test whether breakout confirmation at candle close produces better results than intraday breakout entries.

### Strategy B: Breakout Retest

Identify:
1. Stock breaks an established resistance level.
2. Price retraces towards the breakout level.
3. Previous resistance acts as support.
4. Price produces bullish confirmation.
5. Volume or momentum supports continuation.

Investigate whether retest entries provide better risk/reward than buying the initial breakout.

### Strategy C: EMA Trend Continuation

Test combinations of:
- EMA 10
- EMA 20
- EMA 30
- EMA 50
- EMA 100
- EMA 200

Evaluate:
- EMA alignment.
- EMA slope.
- Price above/below moving averages.
- Pullback to EMA 10 or 20.
- Bullish candle confirmation.
- Higher-timeframe trend confirmation.

Test different combinations without assuming a particular combination is optimal.

### Strategy D: Relative Strength and Sector Momentum

Identify stocks outperforming:
- NIFTY 50.
- Their respective sector indices.
- Other stocks in the same sector.

Calculate:
- 5-day relative strength.
- 10-day relative strength.
- 20-day relative strength.
- Relative volume.
- Sector momentum.
- Stock momentum relative to sector momentum.

Test whether selecting the strongest stocks within strong sectors improves performance.

### Strategy E: Volatility Contraction and Expansion

Investigate:
- Bollinger Band width contraction.
- ATR contraction.
- Historical volatility contraction.
- Consolidation duration.
- Volume accumulation.
- Subsequent volatility expansion.

Test whether these conditions identify stocks preparing for significant directional moves.

---

## 5. FEATURE ENGINEERING

Build reusable features for each stock and timeframe.

### Trend indicators
- EMA 10, 20, 30, 50, 100, 200.
- EMA slope.
- ADX.
- Supertrend.
- MACD.

### Momentum indicators
- RSI 7, 14, 21.
- Rate of Change.
- Relative strength.
- Momentum over 3, 5, 10 and 20 sessions.

### Volume indicators
- Relative Volume.
- Volume / 20-day average volume.
- OBV.
- Volume expansion.
- Delivery volume if reliable historical data exists.

### Volatility indicators
- ATR 14.
- ATR percentage.
- Bollinger Band width.
- Historical volatility.
- Gap percentage.

### Price-action features
- Distance from previous day high/low.
- Distance from 5/10/20-day high.
- Consolidation range.
- Breakout strength.
- Candle body percentage.
- Upper/lower wick percentage.
- Distance from recent swing high.

### Market context
- NIFTY trend.
- Sector index trend.
- Market breadth.
- India VIX if available.
- Sector-relative strength.

All features must be calculated using information available at the decision timestamp.

---

## 6. MULTI-TIMEFRAME ANALYSIS

Test the following combinations:

| Higher timeframe | Execution timeframe |
|---|---|
| Daily | 15-minute |
| Daily | 30-minute |
| 60-minute | 15-minute |
| 60-minute | 30-minute |
| Weekly | Daily |

The higher timeframe determines the broader trend.

The lower timeframe determines the entry.

Test whether higher-timeframe confirmation improves:
- Win rate.
- Profit factor.
- Maximum drawdown.
- Average trade return.
- Trade frequency.

Avoid look-ahead bias when combining candles of different timeframes.

---

## 7. STOCK UNIVERSE AND FILTERING

Start with the historically valid NSE F&O stock universe.

Do not use today's F&O constituents for the entire historical backtest.

Use point-in-time instrument membership wherever historical records permit.

Apply configurable filters:

- Minimum average traded value.
- Minimum underlying liquidity.
- Minimum price.
- Minimum ATR percentage.
- Minimum relative volume.
- Minimum market capitalization if reliable historical data is available.
- Minimum option liquidity.
- Maximum bid/ask spread.

Avoid stocks with insufficient liquidity or unreliable price data.

Do not silently remove losing stocks or failed trades from the universe.

---

## 8. OPTIONS CONTRACT SELECTION

This is a critical component.

A profitable stock-direction prediction does not automatically produce a profitable options trade.

For each underlying stock signal, investigate available option contracts.

### Initial CALL selection rules to test

- ATM CALL.
- One strike ITM.
- One strike OTM.
- Delta-based selection, if Greeks are available.
- Expiry with sufficient remaining trading sessions.
- Adequate traded volume.
- Adequate open interest.
- Acceptable bid/ask spread.

Evaluate:
- Premium.
- Delta.
- Gamma.
- Theta.
- Implied volatility.
- IV percentile if historical data exists.
- Days to expiry.
- Bid/ask spread.
- Contract volume and OI.

Compare different contract-selection approaches.

Do not automatically select the cheapest option.

Avoid contracts with extremely low liquidity or excessive theta decay.

### Execution assumptions

Use actual historical option prices wherever available.

Model:
- Entry slippage.
- Exit slippage.
- Brokerage.
- STT.
- Exchange transaction charges.
- GST.
- SEBI charges.
- Stamp duty.
- Applicable statutory charges.

Use the correct historical charge structure when possible.

If actual historical option bid/ask data is unavailable, use conservative documented slippage assumptions and report the limitations.

Never use the underlying stock return as a substitute for option P&L.

---

## 9. ENTRY LOGIC

Test several entry models independently.

### Entry Model 1: Breakout Confirmation

Enter after the underlying stock closes above a defined resistance level with volume confirmation.

### Entry Model 2: Breakout Retest

Enter after the stock retests the breakout level and produces bullish confirmation.

### Entry Model 3: EMA Pullback

Enter when the stock is in an established higher-timeframe uptrend and produces a bullish continuation signal near EMA 10 or EMA 20.

### Entry Model 4: Momentum Expansion

Enter when:
- Relative strength is strong.
- Momentum is expanding.
- Volume is above normal.
- Price breaks a recent consolidation range.

### Entry Model 5: Composite Signal

Combine only those conditions that demonstrate measurable out-of-sample improvement.

Do not combine indicators simply to increase the apparent win rate.

---

## 10. EXIT AND RISK MANAGEMENT

Test different exit mechanisms independently.

### Stop loss
- Underlying swing-low-based stop.
- ATR-based stop.
- Percentage-based option premium stop.
- Technical invalidation of breakout.

### Profit taking
- Fixed risk/reward.
- 1.5R.
- 2R.
- 3R.
- Trailing ATR stop.
- EMA 10/20 breakdown.
- Momentum reversal.

### Time-based exit
Test:
- 1 trading session.
- 2 trading sessions.
- 3 trading sessions.
- 5 trading sessions.
- 7 trading sessions.

Also test expiry-based forced exits.

Never hold an option until expiry without explicitly modelling settlement, exercise and related costs.

Compare partial profit booking against full-position exits.

---

## 11. BACKTESTING AND ITERATIVE OPTIMIZATION ENGINE

This is the most important requirement.

I do not want a one-time backtest.

I want an autonomous research loop that continuously improves the strategy through controlled experimentation.

Implement the following process:

### Phase 1: Baseline

Develop a simple baseline strategy.

Record:
- Total trades.
- Winning trades.
- Losing trades.
- Win rate.
- Gross P&L.
- Net P&L.
- Profit factor.
- Average win.
- Average loss.
- Maximum drawdown.
- Sharpe ratio.
- Expectancy.
- Average holding period.
- Monthly performance.

### Phase 2: Parameter experimentation

Experiment with:
- EMA periods.
- RSI thresholds.
- ADX thresholds.
- Relative volume thresholds.
- ATR thresholds.
- Breakout lookback periods.
- Retest tolerance.
- Stop-loss methods.
- Profit targets.
- Holding periods.
- Higher-timeframe combinations.
- Options contract selection.

Use grid search, randomized search, Bayesian optimization or other appropriate optimization methods.

Keep the parameter search bounded and record every experiment.

### Phase 3: Automated diagnosis

After each experiment, analyze:

1. Why did the strategy make money?
2. Why did it lose money?
3. Which market conditions produced losses?
4. Which stocks contributed most to returns?
5. Which parameters improved performance?
6. Did the improvement generalize across stocks?
7. Did the improvement survive transaction costs?
8. Did the improvement increase drawdown?
9. Did the improvement reduce trade frequency excessively?
10. Did the strategy become overfit?

### Phase 4: Modify and retest

Based on the diagnosis:

- Modify one logical component at a time.
- Test new parameter combinations.
- Compare against the previous baseline.
- Record the reason for each modification.
- Keep improvements only when they pass validation.
- Reject changes that improve training results but degrade out-of-sample results.

### Phase 5: Repeat

Continue the research loop until:
- A robust strategy is identified.
- A predefined research budget is exhausted.
- No meaningful improvements occur over several iterations.
- Or evidence indicates that no reliable edge exists.

Do not endlessly optimize until a profitable result appears.

Use experiment versioning so every strategy can be reproduced.

---

## 12. WALK-FORWARD VALIDATION

Use chronological data splits.

Example:

- Training: 2020–2023.
- Validation: 2024.
- Out-of-sample test: 2025.
- Latest unseen evaluation: 2026.

Adjust these ranges based on actual data availability.

Additionally implement rolling walk-forward validation.

For example:
1. Train using the previous 2–3 years.
2. Validate on the next 3 months.
3. Advance the window.
4. Repeat.
5. Aggregate performance across all test windows.

Keep the final holdout untouched until strategy development is complete.

Prevent:
- Look-ahead bias.
- Survivorship bias.
- Data leakage.
- Future constituent leakage.
- Same-bar execution assumptions.
- Overlapping train/test leakage.
- Unrealistic fills.
- Repeated optimization against the final test period.

Use realistic capital allocation and position sizing.

---

## 13. GENERALIZATION TESTING

A strategy should not work only on one stock.

Perform sector-wise testing:

- Pharma.
- Banking.
- IT.
- Auto.
- Metals.
- Energy.
- FMCG.
- Capital goods.
- Other available F&O sectors.

For each sector:

1. Train/optimize on a subset of stocks.
2. Validate on different stocks in the same sector.
3. Test on unseen stocks.
4. Evaluate the performance of common parameters.
5. Compare with stock-specific optimization.

Also perform leave-one-stock-out validation.

The goal is to discover a strategy that works across multiple stocks without requiring completely different settings for every instrument.

---

## 14. STRATEGY EVALUATION CRITERIA

Do not rank strategies only by net profit or win rate.

Use a multi-objective evaluation.

Important metrics:

- Net return after all costs.
- Profit factor.
- Expectancy per trade.
- Maximum drawdown.
- Sharpe ratio.
- Sortino ratio.
- Calmar ratio.
- Number of trades.
- Win rate.
- Average winner / average loser.
- Consecutive losing trades.
- Monthly consistency.
- Performance across different stocks.
- Performance across different market regimes.
- Walk-forward stability.

A strategy with a 45% win rate and strong positive expectancy can be preferable to a strategy with a 75% win rate and poor risk/reward.

Define minimum sample sizes and statistical confidence requirements before selecting a winner.

Report uncertainty, not just point estimates.

---

## 15. REAL-TIME STOCK OPPORTUNITY SCANNER

After a strategy passes validation, implement a real-time stock scanner using FYERS WebSocket and historical market data.

The scanner should evaluate the complete eligible F&O universe.

For every stock calculate:

### Trend score
- Daily trend alignment.
- EMA slope.
- Price relative to EMA 20 and EMA 50.
- Higher-timeframe confirmation.

### Momentum score
- Relative strength.
- RSI.
- ROC.
- Sector-relative strength.

### Volume score
- Relative volume.
- Volume expansion.
- Breakout volume.

### Breakout score
- Distance to resistance.
- Breakout confirmation.
- Retest confirmation.
- ATR expansion.

### Market context score
- NIFTY trend.
- Sector trend.
- Market breadth.
- Volatility regime.

Build a weighted score using weights learned and validated during research.

Do not arbitrarily assign weights and call the resulting score a probability.

### Scanner output

Generate a ranked list of potential swing opportunities.

Example:

| Stock | Signal | Setup | Score | Status |
|---|---|---|---:|---|
| STOCK A | Bullish | Breakout | 87 | Confirmed |
| STOCK B | Bullish | EMA Pullback | 81 | Developing |
| STOCK C | Bullish | Retest | 76 | Watchlist |
| STOCK D | Neutral | Consolidation | 48 | Ignore |

These are illustrative values, not actual market signals.

For each stock display:

- Symbol.
- Current price.
- Signal timestamp.
- Strategy name.
- Setup type.
- Entry trigger.
- Suggested invalidation level.
- Underlying stop loss.
- Target levels.
- ATR.
- Relative volume.
- Relative strength.
- Sector strength.
- Holding period estimate.
- Suitable option contract, if data permits.
- Option liquidity.
- Option premium.
- Delta and IV, if available.
- Reason for inclusion.
- Conditions that invalidate the signal.

### Scanner signal states

Use:
- WATCHLIST: Potential setup developing.
- APPROACHING: Price approaching the trigger.
- CONFIRMED: Entry conditions satisfied.
- ACTIVE: Position already entered.
- INVALIDATED: Setup no longer valid.

Never generate a CONFIRMED signal using incomplete candles if the strategy requires candle-close confirmation.

---

## 16. REAL-TIME OPTIONS FILTER

Once an underlying stock passes the swing scanner:

1. Retrieve available option contracts.
2. Filter based on expiry.
3. Filter based on strike selection.
4. Check option liquidity.
5. Check spread.
6. Evaluate premium and Greeks.
7. Calculate estimated entry risk.
8. Rank contracts according to the validated selection model.

The scanner should distinguish between:

- Strong underlying stock setup.
- Suitable option contract.
- Actual executable trade.

A stock can have a strong bullish signal but no suitable option contract. In that situation, do not generate a trade recommendation.

---

## 17. MACHINE LEARNING EXPERIMENTS

After establishing rule-based baselines, investigate machine learning.

Potential models:
- Logistic Regression.
- Random Forest.
- XGBoost.
- LightGBM.
- Gradient Boosting.

Possible prediction targets:

A. Probability of reaching +1R before -1R.

B. Expected underlying return over the next 1–5 sessions.

C. Probability of a breakout continuing.

D. Expected option return after transaction costs.

Use chronological training and validation.

Avoid random train/test splitting for time-series trading data.

Compare every ML model against the rule-based baseline.

Use feature importance and explainability analysis to identify meaningful signals.

Do not deploy ML simply because it produces a higher in-sample accuracy.

---

## 18. RESEARCH DASHBOARD

Build a research interface that provides:

### Strategy leaderboard
- Strategy version.
- Entry logic.
- Exit logic.
- Parameters.
- Number of trades.
- Net P&L.
- Profit factor.
- Drawdown.
- Walk-forward performance.
- Out-of-sample performance.

### Experiment history
- Experiment ID.
- Parameter changes.
- Previous results.
- New results.
- Improvement or degradation.
- Reason for acceptance/rejection.

### Stock-level analytics
- Stock-wise profitability.
- Sector-wise profitability.
- Monthly performance.
- Market regime performance.

### Live scanner
- Ranked stock opportunities.
- Setup type.
- Confirmation status.
- Risk/reward.
- Option contract details.
- Signal history.

---

## 19. PROJECT DEVELOPMENT PHASES

Work incrementally.

### P0: Data audit
Inspect PostgreSQL, available FYERS instruments, historical data quality and option-data availability.

### P1: Underlying stock research
Build indicators, features, stock universe and the five initial strategy candidates.

### P2: Backtesting engine
Implement realistic entries, exits, risk management, charges and performance reporting.

### P3: Automated optimization
Build experiment management, parameter optimization, diagnostics and walk-forward validation.

### P4: Options backtesting
Add historical option-contract selection, Greeks where available, actual premium-based P&L and execution costs.

### P5: Real-time scanner
Integrate FYERS WebSocket, stock ranking, signal generation and option filtering.

### P6: Paper trading
Run signals without real orders and compare live theoretical execution against backtest assumptions.

### P7: Production evaluation
Only consider deployment after adequate out-of-sample and paper-trading evidence.

---

## 20. IMPORTANT RULES

1. Never fabricate historical data.
2. Never use future information in a trading decision.
3. Never assume a stock breakout guarantees option profitability.
4. Never ignore brokerage, STT, GST and slippage.
5. Never optimize against the final holdout.
6. Never select a strategy using win rate alone.
7. Never discard losing experiments.
8. Never change multiple unrelated components without recording the experiment.
9. Never use current F&O membership to simulate historical membership.
10. Never claim statistical significance without adequate evidence.
11. Never silently exclude losing trades or illiquid instruments.
12. Never automatically trade real capital.
13. Prefer simple, robust rules over complicated, overfit models.

---

## 21. FINAL EXPECTED DELIVERABLES

At completion, provide:

1. Data availability and quality report.
2. Strategy research documentation.
3. Five independently evaluated strategy candidates.
4. Backtesting engine.
5. Experiment and optimization engine.
6. Walk-forward validation reports.
7. Sector and stock generalization reports.
8. Options contract selection engine.
9. Real-time stock scanner.
10. Real-time options filter.
11. Research dashboard.
12. Reproducible experiment results.
13. Recommended strategy with its limitations.

For the final strategy, clearly explain:

- Why it works, if evidence supports that conclusion.
- Which market conditions suit it.
- Which stocks and sectors it works on.
- Which conditions cause losses.
- Its expected trade frequency.
- Its average holding period.
- Its net expectancy.
- Its maximum observed drawdown.
- Its out-of-sample performance.
- Whether the evidence is strong enough for paper trading.

If no strategy demonstrates a reliable after-cost edge, explicitly report NO EDGE.

## 22. YOUR FIRST TASK

Do not immediately start coding a trading strategy.

First:

1. Inspect my existing project structure.
2. Inspect the PostgreSQL historical data schema.
3. Inspect available FYERS historical and real-time data.
4. Identify the NSE F&O universe and historical membership limitations.
5. Verify whether historical stock option candles and expired contracts are accessible.
6. Identify missing datasets and propose how to collect them.
7. Propose a modular architecture.
8. Create a detailed implementation plan.

Then implement P0 and wait for data-audit results before moving into strategy development.

**Remember: Your goal is not to find a strategy that looks profitable. Your goal is to find a strategy that survives rigorous testing and can potentially make money in real market conditions.**