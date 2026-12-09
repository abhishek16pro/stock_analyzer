# ORB Lab: parameters in simple terms

ORB Lab tests two ways to trade the **opening range** (the high and low of the first minutes after 09:15) and picks the best settings for **each stock on its own**:

- **Breakout**: price breaks out of the range, and you trade in the same direction.
- **Reversal**: price breaks out, comes back to test the level, fails, and you trade the other way.
- **Combined**: both setups together, one position at a time. If both signal on the same bar, the breakout is taken.

All results are in **price points per share** and **R**, with no brokerage.

ORB Lab has two tabs:

- **Optimise**: finds the best values below for a stock, and checks them on the last months it never saw.
- **Backtest my settings**: you type the values below yourself and run them on all stored history, or a date range you pick. A blue label means you changed that value from its default. Hover a setting for its explanation. Every box on that form is explained in [section 8](#8-backtest-my-settings-tab).

## Two words you will see everywhere

| Word | Meaning |
|---|---|
| **ATR** | Average True Range: how much the stock normally moves in a day (average of the last 14 days). Many settings are written as "x ATR" so they scale with each stock. Example: ATR = 100 points, so 0.25 ATR = 25 points. |
| **R** | Your risk on one trade = the distance from entry to stop-loss. A 2R target means the profit target is twice that distance. "+0.25 R per trade" means you make, on average, a quarter of what you risk. |

Times: the market opens at 09:15; "minutes" means minutes after 09:15. Every trade still open at **15:15** is closed.

---

## 1. Breakout parameters

| Parameter | Simple meaning | Values the optimiser tries |
|---|---|---|
| `or_min`: Opening range duration | How many minutes after 09:15 make up the range. 15 means the high and low of 09:15–09:30. | 5, 10, 15, 20, 30, 45, 60 min |
| `trig`: Breakout confirmation | **0 = close**: a 1-minute candle must *close* beyond the range. **1 = wick**: price only has to *touch* beyond it. | close, wick |
| `confirm`: Extra closes | Number of further candle closes beyond the level needed before entering (close mode only). | 0, 1 |
| `buf`: Buffer | Extra distance beyond the range, in ATR, before it counts as a breakout. Filters tiny pokes. | 0, 0.05 ATR |
| `entry`: Entry condition | **0 = immediately** when the breakout happens. **1 = pullback**: wait for price to come back near the level and enter when it closes beyond it again. | immediate, pullback |
| `pb_tol`: Pullback distance | For pullback entries: how close to the level price must come back. | fixed 0.05 ATR |
| `pb_window`: Pullback wait | For pullback entries: how long to wait for the pullback before giving up. | fixed 30 min |
| `pb_inval`: Pullback cancel | For pullback entries: cancel the setup if price closes this far back inside the range. | fixed 0.15 ATR |
| `vol_mult`: Volume filter | The breakout candle's volume must be at least this many times the average candle volume of the opening range. 0 = no filter. | 0 (off), 1.5x |
| `max_dist`: No chasing | Skip the trade if entry would be more than this far beyond the level. 0 = no limit. | 0 (off), 0.2, 0.4 ATR |
| `direction`: Direction | **0** = long and short, **1** = long only, **-1** = short only. | both, long, short |
| `sl_type` + `sl_val`: Stop-loss | Where the stop goes (table below). | 12 options |
| `max_risk`: Maximum risk | Skip trades whose stop is further than this from entry. 0 = no limit. | 0 (off), 0.5 ATR |
| `tgt_r`: Target | Profit target as a multiple of risk. 0 = no target (exit by stop, trailing stop, time exit or 15:15). | 1, 1.5, 2, 2.5, 3 R, none |
| Trade management | What to do while the trade is open (table below). | 4 options |
| `last_entry`: Entry window | No new trades after this time. | 11:15, 12:15, 14:30 |
| `max_trades`: Trades per day | Maximum trades per day for this setup. After a trade closes, a *new* breakout is needed. | 1, 2, 3 |

**Breakout stop-loss options**

| `sl_type` | Stop placed at | `sl_val` tried |
|---|---|---|
| 0 | Opposite side of the opening range (widest) | – |
| 1 | Middle of the opening range | – |
| 2 | A distance in ATR from entry | 0.15, 0.25, 0.4 ATR |
| 3 | A percentage of price from entry | 0.3 %, 0.6 % |
| 4 | Fixed points from entry | 0.2 and 0.35 x the stock's usual ATR, in points |
| 5 | Lowest low (long) or highest high (short) of the last N candles | last 5, last 10 candles |
| 6 | Low/high of the pullback (pullback entries only) | – |

---

## 2. Reversal parameters

The sequence, for a breakout above the range (mirror it for a breakdown):

1. Price breaks above the range high.
2. It moves at least `min_move` further up.
3. It comes back to retest the level at least `min_retests` times.
4. It **fails**: a candle closes back inside the range.
5. You **sell** (go short) at that candle's close, or one candle later if `confirm` = 1.

| Parameter | Simple meaning | Values the optimiser tries |
|---|---|---|
| `or_min`: Opening range duration | As in breakout. | 5, 10, 15, 30, 60 min |
| `trig`: Breakout type | As in breakout: close or wick. | close, wick |
| `buf`: Buffer | As in breakout. | fixed 0 |
| `min_move`: Minimum extension | How far price must run beyond the level before a reversal counts. 0 = any distance. | 0, 0.15 ATR |
| `rt_tol`: Retest distance | How close to the level price must come back to count as a retest. | 0.05, 0.15 ATR |
| `min_retests`: Retests needed | How many separate retests are needed before the failure. | 1, 2 |
| `window`: Time limit | The whole setup must happen within this many minutes of the breakout, otherwise it is dropped. | 30, 90 min |
| `fail_buf`: Failure depth | How far back inside the range the failure candle must close. | 0, 0.05 ATR |
| `reject`: Rejection candle | **0** = any close back inside. **1** = the failure candle must close against the breakout (a red candle after an upside breakout). **2** = it must also close in the bottom third of its own range (top third after a downside breakout), a strong rejection. | 0, 1, 2 |
| `confirm`: Follow-through | **1** = wait for the next candle to continue in the reversal direction before entering. | 0, 1 |
| `vol_mult`: Volume filter | The failure candle's volume must be at least this many times the opening-range average. | 0 (off), 1.5x |
| `sl_type` + `sl_val`: Stop-loss | Table below. | 11 options |
| `max_risk`: Maximum risk | As in breakout. | 0 (off), 0.5 ATR |
| `tgt_type` + `tgt_r`: Target | **0** = R multiple, **1** = the opposite side of the opening range, **2** = no target. | 1, 1.5, 2, 2.5, 3 R, opposite side, none |
| Trade management | As in breakout (table below). | 4 options |
| `last_entry`: Entry window | No new trades after this time. | 12:15, 13:30, 14:30 |
| `max_trades`: Trades per day | As in breakout. | 1, 2, 3 |

**Reversal stop-loss options**

| `sl_type` | Stop placed at | `sl_val` tried |
|---|---|---|
| 0 | Just beyond the highest/lowest price reached since the breakout | – |
| 1 | A distance in ATR beyond the breakout level | 0.05, 0.15 ATR |
| 2 | A distance in ATR from entry | 0.15, 0.25, 0.4 ATR |
| 3 | A percentage of price from entry | 0.3 % |
| 4 | Fixed points from entry | 0.2 and 0.35 x the stock's usual ATR, in points |
| 5 | High/low of the last N candles | last 5, last 10 candles |

---

## 3. Trade management (both setups)

One of these four is chosen:

| Option | What it does |
|---|---|
| None | Hold until stop, target or 15:15. |
| Partial + break-even | At +1R, book 50 % of the position (`part_r` = 1, `part_frac` = 0.5) and move the stop to the entry price (`be` = 1), so the rest can't lose. |
| Trailing stop | Once the trade is +1R in profit (`trail_after` = 1), the stop follows 1R behind the best price reached (`trail_r` = 1). |
| Time exit | Close the trade after 60 minutes (`max_hold` = 60) if neither stop nor target was hit. |

---

## 4. Study settings (left panel)

| Setting | Meaning | Default |
|---|---|---|
| Verification months | The last N months are kept hidden from the optimiser and used only to check the chosen settings. | 3 |
| Walk-forward folds | The optimisation is repeated 3 times on earlier data, each time trading the next stretch "blind". | 3 |
| Minimum trades | A setting must produce at least this many trades in the optimisation period to be considered. | 30 breakout, 15 reversal |
| Risk per trade (₹) | Only used to show results in rupees: every trade risks this amount. Points and R don't change. | ₹1,000 |

---

## 5. How the optimiser searches

It works in 3 steps instead of trying every possible mix, which would take far too long:

1. **Entry rules**: range length, breakout type, entry, buffer, volume filter.
2. **Stop, target and management**, on the best entry rules from step 1.
3. **Filters and timing**: no-chasing, maximum risk, entry window, trades per day, direction.

Settings are ranked on **steady daily profit with low drawdown**, not on the single biggest profit. Each score is also averaged with neighbouring settings, so a lone lucky setting doesn't win.

---

## 6. Market regime (section D of the report)

Each trade is labelled by the market's state at entry, compared with the same stock over its last 60 sessions:

| Regime | Meaning |
|---|---|
| High volatility | Moving much more than usual (top 25 %). |
| Trending | Moving steadily in one direction (top 33 % for "straightness" of the move). |
| Sideways | Everything else. |

The **regime filter** keeps only the regimes that were profitable in the optimisation period with at least 8 trades.

---

## 7. Report numbers

| Number | Meaning |
|---|---|
| Win rate | % of trades that made money. |
| Net points | Total points made per share over all trades. |
| Profit factor (PF) | Total profit ÷ total loss. Above 1 = profitable; 1.5+ is good. ∞ = no losing trades. |
| Expectancy (R / trade) | Average result per trade in R. Above 0 = profitable. |
| 90 % range | Likely range of the true expectancy. If the whole range is above 0, the edge is more believable. |
| Payoff | Average win ÷ average loss. |
| Max drawdown | Largest drop from a peak of the running total, in points and in R. |
| MFE / MAE | Average best and worst price move during a trade. |
| Top 3 trades share | How much of the total profit came from the 3 best trades. A high share means a few lucky trades did the work. |
| Half-Kelly | Upper limit for how much of your capital to risk per trade, from win rate and payoff (capped at 2 %). |

**Verdicts (section E)**

| Verdict | Meaning |
|---|---|
| Robust | Profitable in the hidden months **and** in walk-forward, and the whole 90 % range is above 0. |
| Promising | Profitable in both, but the range still includes 0 (could be luck). |
| Mixed | Profitable in only one of the two. |
| Deteriorated | Only worked in the optimisation period. |
| Inconclusive | Fewer than 10 trades in the hidden months. |
| No edge | Not profitable even in the optimisation period. |

> With 1 year of data a stock has only about 10–100 verification trades (30–35 typical), so treat "promising" as "worth watching", not "proven".

---

## 8. "Backtest my settings" tab

Here **you** choose the values, and ORB Lab simply runs them. There is no search and no hidden months. It uses the same engine as the optimiser, so the same settings give exactly the same trades. A run takes under a second.

### 8.1 Top of the form

| Box | Meaning |
|---|---|
| Stock | The stock to test. Only stocks with downloaded 1-minute history are listed. |
| Breakout / Reversal tick boxes | Which setups to run. Tick both to also get **Combined** (one position at a time; breakout wins if both signal on the same bar). |
| From / To | Optional date range. Leave both empty to use **all** stored history. The days before *From* are still used to work out ATR, so the first days of your range trade normally. At least 5 sessions are needed. |
| Risk per trade (₹) | Only for showing ₹ amounts: each trade risks this much. Points and R don't change. |
| Reset … to defaults | Puts every value of that setup back to the default shown below. |
| Use these settings (in an Optimise report) | Copies that stock's optimised values into this form, so you can change a few and run again. |

Some boxes are hidden until they matter. For example, the pullback boxes appear only when *Entry* is "after a pullback", and *Stop distance* appears only for stop methods that need a distance.

### 8.2 Breakout settings

| Box on the form | What it means | Default | Allowed |
|---|---|---|---|
| **Opening range & breakout** | | | |
| Opening range (minutes) | Minutes after 09:15 that make the range. 15 = high/low of 09:15–09:30. | 15 | 1–240 |
| Breakout trigger | **candle close**: a 1-minute candle must close beyond the range. **wick**: price only has to touch beyond it. | candle close | close / wick |
| Buffer beyond the range (ATR) | Extra distance past the range before it counts. 0 = none. Example: ATR 100, buffer 0.05 = 5 points. | 0 | 0–2 |
| Extra confirming closes | Further closes beyond the level needed before entering. Shown only for *candle close* + *immediately*. | 0 | 0–10 |
| Volume filter (x OR average) | Breakout candle volume must be at least this many times the average opening-range candle. 0 = off. | 0 | 0–20 |
| **Entry** | | | |
| Entry | **immediately** on the breakout, or **after a pullback**: wait for price to come back near the level, then enter when it closes beyond it again. | immediately | – |
| Pullback: how close to the level (ATR) | How near the level price must come back. | 0.05 | 0–2 |
| Pullback: wait up to (minutes) | Give up if no pullback comes in this time. | 30 | 1–375 |
| Pullback: cancel if back inside by (ATR) | Cancel if price closes this far back inside the range. | 0.15 | 0–5 |
| Don't chase beyond (ATR) | Skip the trade if the entry is more than this far past the level. 0 = no limit. | 0 | 0–10 |
| Direction | long and short / long only / short only. | long and short | – |
| **Stop-loss** | | | |
| Stop-loss method | Where the stop goes (see the breakout stop table in section 1). | ATR from entry | 7 methods |
| Stop distance | The distance for the method: **ATR** (method "ATR from entry"), **%** ("% from entry"), **points** ("points from entry") or **candles** ("low/high of last N candles", whole number). Must be more than 0. | 0.25 | – |
| Skip if risk is more than (ATR) | Skip trades whose stop is further than this from entry. 0 = no limit. | 0 | 0–10 |
| **Target & trade management** | | | |
| Target (R) | Profit target as a multiple of risk. 0 = no target. | 2 | 0–50 |
| *Management boxes* | See 8.4. | | |

### 8.3 Reversal settings

| Box on the form | What it means | Default | Allowed |
|---|---|---|---|
| **Opening range & breakout** | | | |
| Opening range (minutes) | As in breakout. | 15 | 1–240 |
| Breakout trigger | How the first breakout is spotted: candle close or wick. | candle close | – |
| Buffer beyond the range (ATR) | As in breakout. | 0 | 0–2 |
| **Retest & failure** | | | |
| Minimum run beyond the level (ATR) | How far price must run past the level before a reversal counts. 0 = any. | 0.1 | 0–5 |
| Retest: how close to the level (ATR) | How near the level price must come back to count as a retest. | 0.05 | 0–2 |
| Retests needed | Separate retests needed before the failure. 0 = none. | 1 | 0–10 |
| Whole setup within (minutes) | Breakout, retest and failure must all happen within this time after the breakout. | 60 | 1–375 |
| Failure: close back inside by (ATR) | How far back inside the range the failure candle must close. | 0 | 0–2 |
| Rejection candle | **any close back inside** / **candle closes against the breakout** (red after an upside breakout) / **strong rejection** (also closes in the far third of its own range). | any close back inside | – |
| Wait for follow-through candle | **yes** = enter one candle later, only if it keeps moving in the reversal direction. | no | – |
| Volume filter (x OR average) | Failure candle volume must be at least this many times the opening-range average. 0 = off. | 0 | 0–20 |
| **Stop-loss** | | | |
| Stop-loss method | Where the stop goes (see the reversal stop table in section 2). | beyond the high/low since the breakout | 6 methods |
| Stop distance | **ATR** (methods "ATR beyond the breakout level" and "ATR from entry"), **%**, **points** or **candles** (whole number). Must be more than 0 for "from entry" and "last N candles" methods. | – | – |
| Skip if risk is more than (ATR) | As in breakout. | 0 | 0–10 |
| **Target & trade management** | | | |
| Target | **R multiple**, **opposite side of the range**, or **none**. | R multiple | – |
| Target (R) | Only for "R multiple". | 2 | 0–50 |
| *Management boxes* | See 8.4. | | |

### 8.4 Management and timing (both setups)

You can mix these freely. For example, a partial at 1R **and** a trailing stop.

| Box on the form | What it means | Default | Allowed |
|---|---|---|---|
| Book partial profit at (R) | Book part of the position once the trade is this many R in profit. 0 = off. | 0 (off) | 0–20 |
| Partial size | Share of the position booked there (0.5 = half). Shown when the partial is on. | 0.5 | 0.05–0.95 |
| Stop to break-even after partial | **yes** = after the partial, move the stop to the entry price. | no | – |
| Trailing stop distance (R) | Once active, the stop follows this many R behind the best price. 0 = off. | 0 (off) | 0–20 |
| Start trailing after (R) | The trailing stop starts once the trade is this many R in profit. Shown when trailing is on. | 1 | 0–20 |
| Time exit (minutes) | Close the trade after this many minutes if stop or target wasn't hit. 0 = off. | 0 (off) | 0–375 |
| No new trades after | Latest time a trade can be opened. Must be after the opening range ends, and no later than 15:14. Open trades still close at 15:15. | 12:15 breakout, 13:30 reversal | 09:16–15:14 |
| Max trades per day | Most trades per day for this setup. A new signal is needed after each trade. | 3 | 1–20 |

### 8.5 When the form refuses to run

| Message | Fix |
|---|---|
| "… must be between x and y" | The value is outside the allowed range in the tables above. |
| "'No new trades after' must be later than the end of the opening range" | Example: a 60-minute range ends at 10:15, so the entry cut-off must be after 10:15. |
| "The pullback stop-loss needs the 'after a pullback' entry" | Change *Entry* to "after a pullback", or pick another stop method. |
| "Stop distance must be more than 0 …" | Enter a distance for the chosen stop method. |
| "… whole number of candles" | For "last N candles", use 3, 5, 10 and so on, not 2.5. |
| "only N sessions of 1-minute data in this period" | Widen the date range, or download more history for the stock. |

Two quiet adjustments: with a **wick** trigger, *Extra confirming closes* is set to 0, and for a reversal with a non-R target, *Target (R)* is ignored.

### 8.6 Reading the results

| Part | Meaning |
|---|---|
| Header line | Dates used, number of sessions, the stock's typical ATR in points, and how long the run took. |
| Breakout / Reversal / Combined buttons | Switch between setups. With both ticked, the result opens on Combined. |
| Six tiles | Trades, win rate, net points, profit factor, expectancy (R per trade, with the 90 % range), and max drawdown. These are explained in section 7. |
| Rules in words | Your settings written as plain trading rules, with ATR values turned into points. Check this to be sure the engine did what you meant. |
| Statistics table | The full numbers from section 7, with each setup side by side. |
| Equity chart | Running total of points per share, day by day. A steady climb is better than one big jump. |
| By month | Each month's result. Many losing months mean the edge is not steady. |
| By regime | The result in high-volatility, trending and sideways days (section 6). |
| Trades | Every trade: day, side, entry and exit time, entry, stop, target and exit prices, **reason** (stop, target, time = time exit, eod = closed at 15:15), points, R, MFE/MAE, and regime. |

> **Careful:** if you picked your settings by looking at this same history (or copied them from Optimise), these results include the days the settings were tuned on, so they will look better than live trading. To test fairly, choose settings using an older date range, then run them with **From** set to the days after it.
