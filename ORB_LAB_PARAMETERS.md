# ORB Lab: parameters in simple terms

ORB Lab tests **one strategy** on the **opening range** (the high and low of the first minutes after 09:15) and picks the best settings for **each stock on its own**: the **opening range breakout**. When price breaks out of the range, you trade in the same direction.

**Reversal trades are off for now.** Their new rules will be added to this same strategy later, on the same opening range.

During a day the strategy holds **one trade at a time**. Each trade is held until its stop-loss, target or the square-off. After it closes, a new breakout can trade, as long as the **daily trade limit** and the **entry deadline** allow it. Section 1 shows how a day plays out.

All results are in **price points per share** and **R**, with no brokerage. ORB Lab also runs on **MCX gold and silver** futures: see [section 9](#9-commodities-mcx-gold-and-silver) for what changes there.

ORB Lab has two tabs:

- **Optimise**: finds the best values below for a stock, and checks them on the last months it never saw.
- **Backtest my settings**: you type the values below yourself and run them on all stored history, or a date range you pick. A blue label means you changed that value from its default. Hover a setting for its explanation. Every box on that form is explained in [section 8](#8-backtest-my-settings-tab).
- **Sector lab**: optimises every stock of a group and tests each stock's settings on all the others ([section 10](#10-sector-lab)).

## Two words you will see everywhere

| Word | Meaning |
|---|---|
| **%** | **Every distance in ORB Lab is a percentage of price**: the stop-loss and the target are % of the **entry price**. There is no ATR or points anywhere in the rules. Example: entry 1,000 with a 0.5% stop = stop at 995 (long) or 1,005 (short). |
| **R** | Your risk on one trade = the distance from entry to stop-loss. It is used only to **report** results: "+0.25 R per trade" means you make, on average, a quarter of what you risk. With a 0.5% stop and a 1% target, a target hit is +2R. |

Times: the NSE market opens at 09:15; "minutes" means minutes after 09:15. Every trade still open at **15:15** is closed. On MCX the day runs 09:00–23:30 and trades close at **23:15** (section 9).

---

## 1. How a day works

For a range of 99.5–100.5 (mirror everything for a break below the range):

1. **Breakout.** A 1-minute candle closes above 100.5, so the strategy **buys** at that close (a breakout trade). There are no other conditions. A wick above 100.5 that closes at or below it is not a breakout. Below the low: **sell**. A breakout is not traded only when a trade is already open, the day's trade limit is used up, or it is past the entry deadline.
2. The trade is held until its **stop-loss, target or 15:15**, whichever comes first. A close back inside the range while the trade is open changes nothing.
3. **Next trade.** After the trade closes, a new trade needs a new breakout: a candle closing above the high (or below the low) after having closed at or inside it. A close back inside the range is **not** traded (no reversal trades for now).
4. **Other side.** If price closes below the range **low**, that is a short breakout trade.
5. **Limits.** **Max trades per day** and **no new trades after** apply to every trade.

Entries are at the candle's close. There is no partial booking, break-even stop, trailing stop or time exit.

---

## 2. Parameters

### 2.1 Opening range

| Parameter | Simple meaning | Values the optimiser tries |
|---|---|---|
| `or_min`: Opening range duration | How many minutes after 09:15 make up the range. 15 means the high and low of 09:15–09:30. | 5, 10, 15, 20, 30, 45, 60 min |

### 2.2 Breakout trades

No settings. A breakout trade is taken when a 1-minute candle **closes** beyond the range high (buy) or low (sell), at that close, in either direction. There is no buffer, volume filter, pullback entry, extra confirming closes, no-chasing limit or direction filter.

### 2.3 Stop, target, limits

| Parameter | Simple meaning | Values the optimiser tries |
|---|---|---|
| `sl_pct`: Stop-loss | Stop this % from the entry price. | 0.25, 0.4, 0.6, 0.8, 1, 1.5 % |
| `tgt_pct`: Target | Profit target this % from the entry price. | 0.5, 0.75, 1, 1.5, 2, 3 % |
| `last_entry`: Entry window | No new trades after this time. | 11:15, 12:15, 13:30, 14:30 |
| `max_trades`: Trades per day | One trade at a time; a new breakout is needed after each trade. | 1, 2, 3 |

---

## 3. Exits (every trade)

A trade is closed at the **first** of: its stop-loss, its target, or the square-off (15:15 NSE, 23:15 MCX). Nothing else closes it: no partial profit booking, no break-even stop, no trailing stop and no time exit.

---

## 4. Study settings (left panel)

| Setting | Meaning | Default |
|---|---|---|
| Verification months | The last N months are kept hidden from the optimiser and used only to check the chosen settings. | 3 |
| Walk-forward folds | The optimisation is repeated 3 times on earlier data, each time trading the next stretch "blind". | 3 |
| Minimum trades | A setting must produce at least this many trades in the optimisation period to be considered. | 30 |
| Risk per trade (₹) | Only used to show results in rupees: every trade risks this amount. Points and R don't change. | ₹1,000 |

---

## 5. How the optimiser searches

It works in 3 steps instead of trying every possible mix:

1. **Opening range**: range length (and on MCX the range start).
2. **Stop % × target %**, on the best picks so far.
3. **Timing**: entry window and trades per day.

A stock takes under a minute to optimise (about 25 seconds for 5 years of NSE data).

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

> With 1 year of data a stock has only about 10–100 verification trades (30–35 typical), so treat "promising" as "worth watching", not "proven". With a Fyers Prime plan the collector downloads 5 years of 1-minute data (see README), which gives the optimiser far more days to learn from.

---

## 8. "Backtest my settings" tab

Here **you** choose the values, and ORB Lab simply runs them. There is no search and no hidden months. It uses the same engine as the optimiser, so the same settings give exactly the same trades. A run takes under a second.

### 8.1 Top of the form

| Box | Meaning |
|---|---|
| Stock | The stock to test. Only stocks with downloaded 1-minute history are listed. |
| From / To | Optional date range. Leave both empty to use **all** stored history. The days before *From* are still used as warm-up (a stock needs 14 earlier sessions before it trades), so the first days of your range trade normally. At least 5 sessions are needed. |
| Risk per trade (₹) | Only for showing ₹ amounts: each trade risks this much. Points and R don't change. |
| Reset to defaults | Puts every value back to the default shown below. |
| Use these settings (in an Optimise report) | Copies that stock's optimised values into this form, so you can change a few and run again. |

### 8.2 Strategy settings

| Box on the form | What it means | Default | Allowed |
|---|---|---|---|
| **Opening range** | | | |
| Opening range starts at | When the range begins. Leave it at the market open (09:15 NSE, 09:00 MCX). On MCX you can start a later range, e.g. 18:30 when US markets open. | market open | open … square-off − 1 min |
| Opening range (minutes) | Minutes from the range start that make the range. 15 = high/low of 09:15–09:30. A breakout is a 1-minute candle closing beyond this range (no settings). | 15 | 1–240 |
| **Stop-loss & target** | | | |
| Stop-loss (% from entry) | Entry 1,000 and 0.5% = stop 995 (long) / 1,005 (short). | 0.5 | 0.01–20 |
| Target (% from entry) | Entry 1,000 and 1% = target 1,010 (long) / 990 (short). | 1 | 0.01–50 |
| **Entry window** | | | |
| No new trades after | Latest time a trade can be opened. Must be after the opening range ends, and no later than 15:14 (MCX 23:14). Open trades still close at 15:15 (MCX 23:15). | NSE: 13:30 · MCX: 21:00 | NSE 09:16–15:14 · MCX 09:01–23:14 |
| Max trades per day | One trade at a time. A new breakout is needed after each trade. | 2 | 1–20 |

Every trade exits at its stop-loss, its target or the square-off (section 3).

### 8.5 When the form refuses to run

| Message | Fix |
|---|---|
| "… must be between x and y" | The value is outside the allowed range in the tables above. |
| "'No new trades after' must be later than the end of the opening range" | Example: a 60-minute range ends at 10:15, so the entry cut-off must be after 10:15. |
| "The opening range must end before the … square-off" | The range start plus its length runs past 15:15 (MCX 23:15). Start earlier or use a shorter range. |
| "only N sessions of 1-minute data in this period" | Widen the date range, or download more history for the stock. |



### 8.6 Reading the results

| Part | Meaning |
|---|---|
| Header line | Dates used, number of sessions, the stock's typical day range in %, and how long the run took. For commodities also the MCX day and the ₹ value of 1 point for one lot. |
| Six tiles | Trades, win rate, net points, profit factor, expectancy (R per trade, with the 90 % range), and max drawdown. These are explained in section 7. |
| Rules in words | Your settings written as plain trading rules, with each % also shown in points at the stock's average price. Check this to be sure the engine did what you meant. |
| Statistics table | The full numbers from section 7. (Older runs with reversal trades also show breakout and reversal trades separately.) |
| Equity chart | Running total of points per share, day by day. A steady climb is better than one big jump. |
| By month | Each month's result. Many losing months mean the edge is not steady. |
| By regime | The result in high-volatility, trending and sideways days (section 6). |
| Trades | Every trade: day, the futures **contract** (commodities only), side, entry and exit time, entry, stop, target and exit prices, **reason** (stop, target, eod = closed at 15:15, or 23:15 on MCX), points, R, MFE/MAE, and regime. |
| Trade chart (under the trades) | Click any trade row (in either tab) to draw that day's 1-minute candles with the **opening range box** (ORB high / low), **entry** (triangle), **stop-loss** (red line, risk zone), **target** (green line, reward zone) and **exit** (dot, green = profit, red = loss). Other trades of that day are faded. The bullet list under the chart spells out the same numbers. *Prev / Next trade* steps through the list. |

> **Careful:** if you picked your settings by looking at this same history (or copied them from Optimise), these results include the days the settings were tuned on, so they will look better than live trading. To test fairly, choose settings using an older date range, then run them with **From** set to the days after it.

---

## 9. Commodities (MCX gold and silver)

Gold, Gold Mini, Silver and Silver Mini can be selected on **Select stocks** (category *Commodity (MCX)*) and then tested in both ORB Lab tabs, just like a stock. They show an **MCX** tag in the lists.

### 9.1 What you are testing

A futures contract lives only about two months, so one contract never has a year of history. ORB Lab tests a **continuous series** (`MCX:GOLD-CONT`): for each day it uses the contract most traders were in.

- It uses the nearest contract until the next one has more volume, then switches to the next one (usually about 5 trading days before expiry). No day mixes two contracts.
- Prices are **not adjusted**. A trade always opens and closes on the same day and in the same contract, so a price jump between contracts never enters a trade.
- The day range (and the 14-session warm-up) uses that day's contract's own previous close, so the jump on a switch day is not counted as a move.
- The **Contract** column in the trades table (and the trade chart header) shows which contract the trade was in, e.g. GOLD26APR.

### 9.2 What is different from NSE stocks

| | NSE stocks | MCX commodities |
|---|---|---|
| Trading day | 09:15–15:30 | 09:00–23:30 (23:55 in the Indian winter, when the US is off daylight saving) |
| Open trades closed at | 15:15 | **23:15** |
| Opening range starts at | 09:15 | 09:00, or a later range such as **18:30** (US session open) |
| Default "No new trades after" | 13:30 | 21:00 |
| Points | per share | per price unit: ₹ per 10 g for gold, ₹ per kg for silver |
| ORB v1 baseline in reports | yes | no (v1 only trades the NSE day) |

**Points to rupees** for one lot: Gold 1 point = ₹100, Gold Mini ₹10, Silver ₹30, Silver Mini ₹5. Example: +500 points on Gold = ₹50,000 per lot, before brokerage.

### 9.3 What the optimiser tries on MCX

Everything in sections 1–3 is the same, except:

| Setting | Values tried on MCX |
|---|---|
| Opening range starts at | 09:00 and 18:30 (step 1) |
| No new trades after | 12:00, 15:00, 18:00, 21:00, 23:00 |

The day is almost 15 hours long, so an optimisation takes a few times longer per commodity than per stock.

### 9.4 Things to keep in mind

- Volume in the evening (US hours) is usually much higher than in the morning. The morning range and the 18:30 range can behave very differently, so test both.
- Gold and silver move a lot in rupees: a 0.5 % stop on gold at 1,40,000 is 700 points = ₹70,000 per lot. Check the ₹ per lot before judging a result.
- Data arrives once a day: after the 23:30/23:55 close, the full evening is downloaded the next morning (around 08:30).

## 10. Sector lab

**What it answers:** "Do the settings that worked on one stock also work on similar stocks?" If they do, the edge is more likely to be real than a lucky fit to one chart.

### 10.1 Steps

1. **Create a sector.** Give it a name and tick its stocks (only stocks with 1-minute data are listed). NSE stocks and MCX commodities cannot be mixed, because their trading hours differ.
2. **Set the costs** and press **Run**. For each stock, the lab:
   - optimises that stock on its own, exactly as the Optimise tab does, but with costs;
   - takes the chosen strategy settings and **freezes** them;
   - runs those frozen settings on every other stock of the sector, without changing anything.
3. **Read the ranking.** Each stock's optimised strategy is one configuration. With 10 stocks there are 10 configurations, each tested on 9 other stocks.

### 10.2 Periods

All stocks use the **same dates**: the period every one of them has 1-minute data for. The last few months (default 3) are the **unseen months**. They are never used to choose settings.

| Period | On the stock it was tuned on | On the other stocks |
|---|---|---|
| Tuning months | in-sample (the optimiser saw these days) | same dates, different stock |
| Unseen months | out-of-sample in time | out-of-sample in time and in stock: the hardest test |
| Whole window | both | both |

### 10.3 Costs

Each trade pays a round trip: one buy and one sell.

| Item | Default | Notes |
|---|---|---|
| Brokerage | lower of ₹20 and 0.03% per order | ×2 orders |
| STT (NSE intraday) / CTT (MCX) | 0.025% / 0.01% | sell side |
| Exchange charges | 0.00297% (NSE) / 0.0021% (MCX) | per side |
| SEBI fee | 0.0001% | per side |
| Stamp duty | 0.003% (NSE) / 0.002% (MCX) | buy side |
| GST | 18% | on brokerage + exchange + SEBI |
| Slippage | 0.02% | per side; your estimate of a worse fill |

With the defaults and ₹1,00,000 per trade, NSE costs are about **0.12% per round trip (~₹122)**. A setup that makes 0.1% per trade before costs loses money after them. The same cost is taken off every trade during the optimisation too, so the optimiser does not pick settings that only work for free.

### 10.4 Numbers in the sector report

| Number | Meaning |
|---|---|
| Return | Sum of each trade's return after costs, as a % of the capital per trade (no compounding). |
| Net ₹ | Return × capital per trade. |
| Profitable on | Number of *other* stocks where the configuration made money, counting only stocks with at least 10 trades. The stock it was tuned on is never counted. |
| Median / avg return | Median and average across the other stocks. The median is not moved by one lucky stock. |
| Spread | How much the return differs from stock to stock (standard deviation). Small is better. |
| Worst DD | Largest drawdown on any one of the other stocks. |
| Return / DD | Return divided by maximum drawdown, median across the other stocks. |
| In-sample | Result on the stock it was tuned on, in the tuning months. Expect this to look better than the rest. |

### 10.5 Ratings and order

| Rating | Profitable on the other stocks (whole window) | Profitable in the unseen months | Median return |
|---|---|---|---|
| Strong | ≥ 75% | ≥ 60% | > 0 |
| Good | ≥ 60% | ≥ 50% | > 0 |
| Moderate | ≥ 40% | any | any |
| Weak | below that | | |

Within a rating, configurations are ordered by:

1. share of the other stocks that are profitable;
2. median return / drawdown;
3. median return.

Net profit is never used: one stock with a huge win should not outrank settings that make a little on most stocks.

### 10.6 The matrix

- **Rows** are the stock the settings were tuned on; **columns** are the stock they were run on.
- **Colour:** green is profit after costs and red is loss; a stronger colour means a bigger result. Every cell also shows its number.
- **Outline:** the dashed diagonal is each stock's own result.
- **Grey italics:** fewer than 10 trades.
- **Click a cell** to see every trade of that run, with the trade chart.

### 10.7 Things to keep in mind

- **Survivorship.** A sector holds the stocks you put in it *today*. Stocks that left the sector or were delisted are not tested, which flatters results a little.
- **Small samples.** With one year of data, the unseen months hold about 60 sessions and often only 10–30 trades per stock. Treat a single Strong rating as a candidate to watch, not a proof.
- **Optimisation still happens per stock.** Only the validation is frozen. To trade a sector with one setting, pick a high-ranked configuration and check its matrix row. Mostly green, including the unseen months, is what you want.
- **Normal studies are unchanged.** The Optimise and Backtest my settings tabs still report points and R with no brokerage.

