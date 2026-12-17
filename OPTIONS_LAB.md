# Options Lab: stock-option swing strategies, priced on real option prices

Options Lab (`marketdata/options/`, UI tab **Options Lab**, CLI `python -m marketdata options …`) implements the
research plan in [Strategy.md](Strategy.md): find out whether buying CALL options on NSE F&O stocks for 1–7 sessions
has an after-cost edge that survives validation. "No edge" is an acceptable answer. It shares the data layer and the
point-in-time F&O universe with Swing Lab, and is otherwise separate.

## 1. Data audit (P0): what exists and what it means

Run it with `python -m marketdata options audit` or the **Data audit** tab. The latest report is stored in `opt_audits`.

| Dataset | Status | Source |
|---|---|---|
| Daily stock candles | 412 symbols from 1998 (split/bonus-adjusted) | Fyers (existing collector) |
| 1-minute stock candles | 57 symbols from Dec 2021 | Fyers |
| Point-in-time F&O membership | 2008 → today, per expiry cycle | NSE bhavcopy (Swing Lab) |
| **Historical option OHLC / contracts / OI, including expired contracts** | **2020 → today, daily** | **NSE F&O bhavcopy** (`opt_eod`) |
| Underlying price and lot size per day | 2020 → today | bhavcopy: exact from Jul 2024, estimated before (see below) |
| Live bid/ask, OI, volume | from 16 Dec 2026 onward | Fyers option chain snapshots (`opt_chain_snapshots`) |
| Greeks / IV | computed (Fyers also serves them per bar for expired contracts) | Black-Scholes from option close, underlying, days to expiry |
| Sector | today's classification | NIFTY 500 list (`opt_sectors`) |
| Historical bid/ask | **not available** | no free source; modelled (§4) |
| **Intraday option candles for expired contracts** | **Oct 2018 → today, 5 s to 240 min, with OI / IV / Greeks; fetched per contract** | **Fyers Prime Expired F&O Data API** (`opt_fyers_bars`) |
| Delivery volume, market cap history | not collected | proposals in the audit |

**Two sources for expired contracts.** Probed on 16 Dec 2026 (Prime account):
- Fyers' ordinary history API serves only contracts listed today; every expired option or future is rejected
  ("Invalid symbol" / -300 / -50).
- Fyers Prime's separate **Expired F&O Data API** (fyers-apiv3 ≥ 3.3: `expiry_dates` → `history_underlying_symbols`
  → `fno_historical_data`) serves every expired NSE contract from Oct 2018. Bars run from 1 day down to 5 seconds,
  each with OI, IV and Greeks. Volume is in shares. It takes one request per contract, within 10/s and 500/min, and a
  third per-minute breach in a day blocks the account. `marketdata/options/fyers_fno.py` paces itself at 5/s and
  240/min and caches every range in `opt_fyers_bars` / `opt_fyers_log`.
- The NSE bhavcopy lists every contract of the day in one file, so it stays the bulk source for the search
  (21M rows from about 1,700 requests; Fyers would need about a million).

**Cross-check** (`options fyers-check`, 140 random contracts, 3,165 contract-days):
- Open, high and low are equal on ~100% of days, and contracts and OI agree within lot rounding.
- 5 contracts were missing on Fyers: 2 still live, and sporadic old contracts of `-` / `&` tickers (BAJAJ-AUTO,
  L&TFH).
- **The close differs before Jul 2024** (all-OHLC match 68%). The old bhavcopy format reports NSE's *closing price*,
  the volume-weighted average of the last 30 minutes, while Fyers reports the last trade. Checked on 1-minute bars:
  LT20JUL960PE on 23 Jun 2020 had bhav 48.95, Fyers 49.50, a last-30-min VWAP of 48.91 and a last trade of 49.50.
  UDiFF bhavcopies (Jul 2024 on) report the last trade too.
- So time exits before Jul 2024 are filled at a 30-minute average, which is more achievable than one last print.

What this allows:
- The search runs on **daily bars** with real premiums: signal at the close, buy at the next open.
- Fills can be checked on intraday bars: `options fyers-exec` re-prices every trade of the final experiments from
  Fyers 15-minute bars (§7).
- Intraday *signals* (Strategy.md §6's daily / 15-minute combinations) would also need intraday stock candles for
  every F&O stock, and per-contract option downloads for every candidate. Not built.

**Storage.** Per stock and day, the loader keeps the two nearest expiries and strikes within ±25% of the underlying.
It keeps only rows with contracts traded or open interest, about 8–19k rows a day. A row with 0 contracts is not a
tradable bar: NSE repeats a stale close for it.

**Unadjusted vs adjusted prices.** Strikes are compared with the unadjusted underlying from the bhavcopy:
`UndrlygPric` from Jul 2024; before that, the near-month futures close discounted for carry at 6.5%/yr. Signals use
the split-adjusted Fyers candles. Lot sizes before Jul 2024 are inferred as futures traded value ÷ (contracts × close),
snapped to a multiple of 25 and smoothed per expiry cycle; the error is within ~0.5%, and it affects ₹ sizing only.

## 2. Strategies (Strategy.md §4): five independent hypotheses

All signals are confirmed at the candle close and computed from data up to that close only. A test changes future
candles and checks that no earlier signal moves.

| | Setup | Default rule |
|---|---|---|
| A | `breakout` | Close above the prior 20-session high (fresh), close in the top 40% of the day's range, volume ≥ 1.5× its 50-day average, above EMA 50, ≤ 3 ATR above EMA 20 |
| B | `retest` | A breakout in the last 2–6 sessions; price came back within 0.5 ATR of the level and held; today a bullish candle closing above yesterday's high |
| C | `ema_pullback` | EMA 10 > 20 > 50 and EMA 20 rising, weekly uptrend; low touched EMA 20 (±1%) in the last 2 sessions; bullish close above EMA 10; RSI 40–70 |
| D | `rel_strength` | 20-session RS vs NIFTY in the top 20% of F&O members; sector momentum in the top half; beating its sector; fresh 5-day high on ≥ 1.2× volume |
| E | `squeeze` | Bollinger width in the bottom 20% of its own 120-session range within the last 5 sessions; then a close above the 20-session high with range ≥ 1.5 ATR or volume ≥ 1.5× |

Common filters for every setup:
- the stock was in F&O in that expiry cycle;
- price ≥ ₹50, 20-day traded value ≥ ₹10 cr, not in the bottom 25% of F&O stocks by liquidity;
- ≥ 260 sessions of history;
- optional market filter (NIFTY above EMA 50, or regime not bearish).

## 3. Option trade simulation (`simulate.py`)

1. **Contract**, chosen with day-t data only:
   - expiry: the nearest one leaving ≥ `min_sessions` sessions to hold;
   - strike: ATM, ITM1 or OTM1 relative to that day's unadjusted underlying, or by target delta;
   - liquidity: the contract must have traded ≥ `min_contracts` and closed ≥ ₹2 on day t. Otherwise the signal is
     skipped. A different strike is never substituted.
2. **Entry** at the option's **open on t+1**, plus half the spread and impact. No trade that day counts as a "no fill".
3. **Exits**, the first that applies:
   - **premium stop/target:** filled from the option's own daily low/high; a gap fills at the open; the stop wins
     when both fall inside one bar;
   - **underlying stop (ATR), R-target, EMA break:** checked at the close, filled at the next open;
   - **time exit:** after `max_hold` sessions, at the close;
   - **forced exit:** at the close of the session **before expiry**. Positions are never exercised or physically
     settled.
4. **Sizing:**
   - whole lots for about 3% of ₹10 L capital in premium; one lot is allowed up to 10%;
   - at most 10 positions and one per stock; the highest score fills the free slots;
   - fixed capital (no compounding); daily P&L marked to market at the option close.
5. **Funnel:** every signal that could not be traded is counted with its reason (no slot, illiquid, no fill, …).

## 4. Costs (`costs.py`)

| | Rate |
|---|---|
| Brokerage | ₹20 per order (assumption) |
| STT, sell side, on premium | 0.0625% until Sep 2024 · 0.1% from 1 Oct 2024 · 0.15% from 1 Apr 2026 (verify against your contract notes) |
| NSE transaction | 0.05% until Sep 2024 · 0.03503% from 1 Oct 2024 |
| SEBI · stamp (buy) · GST | 0.0001% · 0.003% · 18% on brokerage + transaction + SEBI |
| **Spread (estimated)** | Full spread by contracts traded on the signal day: ≥ 1000: 1.6% · ≥ 200: 2.4% · ≥ 50: 4% · < 50: 20%. Half is paid per fill, + 0.25% impact; stop fills +1% |

The spread tiers sit near the 75th percentile of measured Fyers chain spreads for near-the-money strikes (16 Dec 2026).
Medians were 1.2% (≥ 1000 contracts), 1.7% (200–999), 2.7% (50–199) and 17% (< 50). Each strategy's final report
reruns at 0.5× and 2× slippage. The 15:15 chain snapshots keep extending this calibration.

## 5. Research loop and validation (`research.py`)

Periods are assigned by signal day:

| Period | Dates | Role |
|---|---|---|
| train | 2020-01-01 → 2023-12-31 | Every choice is scored here first |
| validation | 2024 | A change is kept only if validation does not get worse |
| test | 2025 | Out-of-sample; scored once per experiment, by hand, for finalists |
| holdout | 2026 → latest | Scored once, after the test; the last step |

1. **Phase 1, baseline:** the default rules, ATM call, for each strategy.
2. **Phases 2–5, search:** from the current best, change one component at a time: setup parameters, contract, holding
   period, premium stop/target, ATR stop, R-target, EMA exit, minimum sessions to expiry, market filter, minimum
   contracts. Every value tried is an experiment, stored with its parent, the change and the decision.
   - The best try is **accepted** only if train t rises by ≥ 0.15, validation t doesn't fall, and both periods have
     ≥ 30 trades.
   - Everything else is **rejected**, with the reason.
   - Passes repeat until one accepts nothing or the budget runs out.
3. **Objective:** the day-clustered t-statistic of the mean net return per trade (net ₹ ÷ premium paid). It is not net
   profit and not win rate.
4. **Automated diagnosis** for every experiment:
   - frequency, exits, regimes, years, costs vs gross;
   - how often the stock rose but the option lost;
   - concentration in the top-5 stocks, sectors, two fixed halves of the stock universe, slippage sensitivity;
   - comparison with the parent experiment.
5. **Walk-forward:** rolling 24 months of training, then 3 blind months, over 2020–2024. In each window, the
   strategy's top experiments by train score compete on the window's training data. The candidate pool was chosen
   with 2024 data, so windows in 2024 aren't fully clean.
6. **Verdict:**
   - *CANDIDATE:* train and validation positive, train t above the Bonferroni bar for the number of trials, and
     validation t ≥ 2;
   - *WEAK:* t ≥ 2 but not after the trials correction;
   - otherwise *NO EDGE* or *INSUFFICIENT EVIDENCE*.

Each experiment's spec is stored with a hash and the code version, so results can be reproduced.

## 6. Commands

```powershell
python -m marketdata options sectors                 # industry map (NIFTY 500 list)
python -m marketdata options download                # option bhavcopies from 2020 (~30 min first time, then incremental)
python -m marketdata options chain                   # one bid/ask snapshot of every F&O stock (run in market hours)
python -m marketdata options audit                   # P0 data audit
python -m marketdata options baseline --strategy all
python -m marketdata options search --strategy all --budget 60
python -m marketdata options walkforward --strategy all
python -m marketdata options leaderboard
python -m marketdata options fyers-check --n 140     # Fyers expired-contract daily bars vs bhavcopy (Prime)
python -m marketdata options fyers-exec              # re-price the finals' trades from Fyers 15-minute bars (~1 h first time)
python -m marketdata options test OPT-0042           # 2025 test, once
python -m marketdata options holdout OPT-0042 --confirm
```

The service (`python -m marketdata serve`) loads new bhavcopies in the morning symbol sync. Once collection has started,
it also takes a chain snapshot at 15:15 on trading days.

## 7. Findings: first research round (16 Dec 2026)

300 experiments in total: a baseline plus a 60-experiment search for each strategy, 18 changes accepted. The 2025 test
was scored afterwards, on request (below). The 2026 holdout is **still unscored**.

Numbers are the mean net return per trade, on premium paid, with the clustered t-statistic in brackets.
Walk-forward is out of sample over 12 quarterly windows, 2022–2024.

| Strategy | Final | Train 2020–23 | Validation 2024 | Walk-forward | Verdict |
|---|---|---:|---:|---:|---|
| A Momentum breakout | OPT-0063 | +1.15% (t 0.48) | −4.46% (t −1.12) | −3.80% (t −1.45) | NO EDGE |
| B Breakout retest | OPT-0124 | +0.68% (t 0.33) | +0.83% (t 0.23) | −3.28% (t −2.28) | NO EDGE |
| C EMA trend pullback | OPT-0181 | −1.05% (t −0.62) | +0.17% (t 0.05) | −0.35% (t −0.15) | NO EDGE |
| D Relative strength + sector | OPT-0239 | +0.89% (t 0.34) | −1.50% (t −0.41) | −3.55% (t −1.69) | NO EDGE |
| E Volatility squeeze | OPT-0300 | +2.03% (t 0.77) | −6.48% (t −1.26) | −4.05% (t −1.35) | NO EDGE |

After about 60 tries per strategy, a train t of about 3.3 would be needed. The best reached 0.77.

**2025 test (out of sample, scored once per final):**

| Strategy | Trades | Mean net / trade | t | Win rate | Net ₹ (₹10 L capital) | Profit factor |
|---|---:|---:|---:|---:|---:|---:|
| A breakout (OPT-0063) | 362 | −3.72% | −0.93 | 31.5% | −1.60 L | 0.93 |
| B retest (OPT-0124) | 374 | −9.88% | **−3.00** | 30.5% | −8.00 L | 0.71 |
| C EMA pullback (OPT-0181) | 546 | −7.13% | **−2.09** | 29.1% | −8.29 L | 0.78 |
| D rel. strength (OPT-0239) | 421 | −2.50% | −0.74 | 29.9% | +0.14 L | 1.00 |
| E squeeze (OPT-0300) | 306 | −2.98% | −0.71 | 32.4% | −1.39 L | 0.93 |

All five lose on the mean trade. B and C are significantly negative. D's small ₹ gain comes from a few large winners;
its mean trade is negative.

**Execution re-check on Fyers 15-minute bars** (`options fyers-exec`, Fyers Prime Expired F&O Data API):
- Scope: 10,885 trades of the five finals (train, validation and test); 10,585 were priced from Fyers. 281 had no
  Fyers bars and are kept unchanged; 19 had no bhavcopy reference.
- The stored P&L recomputes exactly (0 mismatches), and the entry open equals the bhavcopy open on 99.9% of trades.
- The variants change only the fill prices (see `fyers_fno.py`): mean net return per trade, with t in brackets.

| Final | Period | Bhavcopy (backtest) | Fyers, same rules | 15-min avg fills | Fill at 09:30 |
|---|---|---:|---:|---:|---:|
| A OPT-0063 | train | +1.18% (0.49) | +0.83% (0.35) | −1.30% (−0.64) | −0.75% (−0.37) |
| | validation | −4.37% (−1.10) | −4.67% (−1.17) | −3.75% (−1.02) | −1.42% (−0.38) |
| | test | −4.04% (−1.01) | −3.95% (−0.98) | −3.81% (−1.00) | −2.94% (−0.78) |
| B OPT-0124 | train | +0.72% (0.35) | +0.76% (0.37) | −0.56% (−0.28) | −0.50% (−0.25) |
| | validation | +0.83% (0.23) | +0.93% (0.26) | +0.34% (0.10) | +1.09% (0.32) |
| | test | −9.80% (−2.96) | −9.80% (−2.96) | −10.58% (−3.16) | −10.09% (−2.95) |
| C OPT-0181 | train | −1.06% (−0.62) | −1.00% (−0.59) | −2.20% (−1.37) | −1.85% (−1.15) |
| | validation | +0.25% (0.07) | +0.38% (0.11) | −0.11% (−0.03) | +0.50% (0.16) |
| | test | −7.07% (−2.07) | −7.26% (−2.13) | −6.90% (−2.03) | −6.08% (−1.75) |
| D OPT-0239 | train | +0.93% (0.35) | +0.85% (0.32) | −2.53% (−1.16) | −2.30% (−1.05) |
| | validation | −1.50% (−0.41) | −1.65% (−0.45) | −2.36% (−0.66) | −1.65% (−0.46) |
| | test | −2.76% (−0.81) | −2.73% (−0.80) | −1.86% (−0.59) | −0.37% (−0.12) |
| E OPT-0300 | train | +1.85% (0.70) | +1.84% (0.70) | +0.80% (0.32) | +1.24% (0.49) |
| | validation | −6.48% (−1.26) | −6.31% (−1.22) | −5.08% (−0.98) | −3.16% (−0.59) |
| | test | −2.85% (−0.68) | −2.75% (−0.65) | −2.56% (−0.62) | +0.06% (0.01) |

What the re-check shows:
- **Fyers prices give the same verdict.** The small train differences come from the pre-Jul-2024 close definition (§1).
- **Fill timing doesn't create an edge.** Across all trades the 09:15–09:30 typical price is +0.65% above the opening
  print, and the 09:30 price +0.80%. Waiting costs money in 2020–2023 (train worsens for every final). It helps in
  2024–2025, but no variant comes anywhere near significance. Choosing the fill rule from these numbers would itself
  be another fitted choice.

**Why there is no edge (from the automated diagnoses):**
- **The stock barely moves after these setups.** The underlying returned +0.0% to +0.4% on average over the ~4-session
  hold, for every strategy. That is far too little to pay for a long option's spread and time decay.
- **The cost of buying options is large relative to the moves.**
  - Spread plus charges equal 35–60% of gross profit.
  - In 22–29% of trades the stock went up but the call still lost money.
  - The 40% premium stop ends about half the trades. Removing it or moving it to 30% or 50% didn't help (rejected
    by the search).
- **The "improvements" don't generalise.**
  - Validation keeps less than half of the train edge (A, D, E).
  - In 4 of 5 finals, the two fixed halves of the stock universe have opposite signs.
  - Results swing by year: 2022 is negative for every strategy's final version.
- **Lower costs wouldn't rescue it.** At half the assumed slippage, validation is still negative for A, D and E. B and
  C turn slightly positive (+1.7% to +2.3% per trade). That is still within noise, given their 1× t of 0.05–0.23.
- **Liquidity limits the universe.** The ATM call traded ≥ 50 contracts on 66% of F&O stock-days in 2020 and 97% in
  2025. 5–19% of signals were skipped as illiquid.

**Conclusion: NO EDGE** for long-call swing trades on these five daily setups, after realistic costs. Per Strategy.md
§15 and §20, no scanner, options filter or paper trading was built on top of them.

**The 2026 holdout is still unscored.** No strategy qualified on validation or test, so scoring it would not change
any decision. It stays available, once per experiment, from the experiment page.

**Directions with better odds, judged from this evidence:**
1. Selling premium or using spreads (debit or credit) instead of buying naked calls. The diagnoses show the buyer
   pays the spread and theta while the stock drifts.
2. Requiring a much larger expected move before buying an option, e.g. event or earnings breakouts, and testing that
   on the stock first.
3. Cheaper options relative to realised volatility. IV at entry averaged 35–41%; an IV-percentile filter needs
   the per-stock IV history the stored closes allow.

Each would be a new pre-declared hypothesis, run through the same loop.

## 8. Not built yet

- **Real-time scanner and options filter** (Strategy.md §15–16) and **paper trading** (P6). The spec puts these after a
  strategy passes validation; see the findings.
- **ML models** (§17): need a rule-based candidate to beat first.
- **LONG PUT** strategies: the data (`opt_type = 'PE'`) is stored and the simulator handles puts, but no bearish setups
  are defined yet.
