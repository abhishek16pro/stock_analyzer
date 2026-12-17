# Market data engine (Fyers → Postgres / Redis)

The data layer for the Indian-equities backtesting tool:

| Piece | Source | Stored in |
|---|---|---|
| Historical candles (daily + intraday) | Fyers history API | PostgreSQL / TimescaleDB, table `candles` |
| Realtime ticks + live 1-minute candles | Fyers data websocket | Redis (hashes, streams, pub/sub) |
| Login | Fyers ID + PIN + TOTP, fully automated | credentials: Postgres `app_settings` (entered on Settings); today's token: `.tokens/fyers_token.json` |

## How it fits together

```
 Next.js UI (ui/, :3000) ──/api/* proxy──▶ Python service (python -m marketdata serve, :8000)
                                             ├─ worker:   downloads history on request ─▶ Postgres `candles`
                                             ├─ streamer: Fyers websocket ─────────────▶ Redis ticks / 1m candles
                                             └─ schedule: symbol list 08:30, stream 09:00–15:35, top-up of downloaded stocks + verify 15:45
```

- **Stocks are chosen in the UI** and stored in Postgres (`subscriptions`). There is no watchlist in any file.
- **Ticking a stock and clicking Apply** subscribes it: it appears on the Dashboard and joins the live websocket immediately, with no restart. **History is not downloaded automatically.** Click **Download** on the stock's row (or **Download history** for all stocks without history) to fetch every 1-minute candle Fyers serves (the last 365 days), about 6 s per stock. After that, the 15:45 job keeps downloaded stocks topped up. Unticking removes a stock from the stream; stored candles are kept.
- **The full NSE symbol master** (about 10,265 instruments from Fyers) is synced into `instruments` every weekday. The picker groups it as Equity (2,647), SME (584), ETF (368), Index (130), and Bonds & other.
- **Stream mode** is one of: *Auto* (weekdays 09:00–15:35 IST), *Always on*, or *Off*.

## Setup (once)

Needs Python 3.11 or 3.12, Node 20+, and Docker Desktop.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -e .
Copy-Item .env.example .env        # database/Redis addresses only; Fyers keys go on the UI's Settings page
docker compose up -d --wait        # Postgres on host port 5434, Redis on 6380
cd ui; npm install; npm run build; cd ..
```

## Run

Use two terminals from the project folder:

```powershell
# 1. collector service + API (creates tables and syncs the symbol list on first start)
docker compose up -d --wait
.\.venv\Scripts\python -m marketdata serve

# 2. UI
cd ui; npm start                   # http://localhost:3000   (npm run dev for development)
```

Then open <http://localhost:3000>:
- **Select stocks**: search and filter, tick the stocks you want, click **Apply**, then **Download** their history. **Quick select** (NIFTY 50, NIFTY NEXT 50, NIFTY BANK) ticks a whole index in one click; the index dropdown shows only that index's stocks. Index lists come from niftyindices.com and refresh with **Refresh symbol list**.
- **Dashboard**: only your subscribed stocks, with download progress, live prices, candle coverage, and the stream mode.
- **Verify**: data-quality checks and their latest results.
- **Logs**: the service log.
- **Settings**: Fyers credentials, saved in Postgres (`app_settings`), not in `.env`.
- **Options Lab**: stock-option (CALL) swing strategies backtested on real historical option prices, with a data audit, an experiment loop and walk-forward validation. See [OPTIONS_LAB.md](OPTIONS_LAB.md).

Both servers listen on 127.0.0.1 only. The API also rejects non-localhost `Host` headers and any change that lacks the UI's custom header, which blocks cross-site requests.

### Notes for this machine

- **Corporate Application Control** blocks unsigned native binaries. Because of that:
  - Python commands run as `python -m marketdata`.
  - psycopg uses the signed `libpq.dll` from the local PostgreSQL install (detected automatically; set `LIBPQ_DIR` to override).
  - Next.js runs on its WebAssembly compiler: `npm install` copies `@next/swc-wasm-nodejs` into place via `postinstall`, and the scripts use `--webpack` because Turbopack needs the native binary.
  - The UI uses plain CSS, because Tailwind v4 needs a native binary.
- **Ports**: 5432 is the local PostgreSQL 18 service, and 5433/6379 belong to other containers.
- **Fyers app**: use the App ID including its suffix (e.g. `XXXX-200`). The TOTP secret is the text key from *External 2FA TOTP* on myaccount.fyers.in.

## Deploying to a server

Step-by-step (Python venv + npm, both kept running by PM2, UI on port 9000): see [DEPLOY.md](DEPLOY.md).

## CLI (optional)

`python -m marketdata <command>`. Commands act on the subscribed stocks; pass `--symbols` to override for one run.

| Command | What it does |
|---|---|
| `serve [--port 8000]` | The always-on service and API used by the UI. |
| `sync-symbols` | Download the Fyers symbol masters (NSE, plus MCX futures for commodities) into `instruments`. |
| `login [--force]` | Headless login (ID + PIN + TOTP). |
| `init-db` | Create the tables and the TimescaleDB hypertable. |
| `backfill [--symbols ..] [--resolutions D,1] [--start YYYY-MM-DD] [--full]` | Download history. |
| `verify [--spot-check N] [--no-api]` | Data-quality report. Exit code 2 on FAIL. |
| `stream [--stop-at HH:MM\|none]` | Standalone websocket → Redis. Don't run it while `serve` is streaming. |
| `status` | Candle counts in Postgres and streamer health in Redis. |
| `backtest [--universe "NIFTY 50"] [--param key=value ...] [--start] [--end]` | One ORB backtest; stored like UI runs. |
| `sweep [--grid orb-coarse\|file.json] [--split YYYY-MM-DD] [--param ...]` | Parameter optimisation, in-sample / out-of-sample. |
| `orb2 --universe "NIFTY 50" \| --symbols NSE:INFY-EQ [--verify-months 3] [--name ..]` | ORB v2 per-stock study (same as the ORB Lab tab); prints one line per stock. |
| `swing <action>` | Swing Lab (see [SWING_LAB.md](SWING_LAB.md)). |
| `options <action>` | Options Lab: option data audit + download (NSE bhavcopy, Fyers chain snapshots), long-call swing research (see [OPTIONS_LAB.md](OPTIONS_LAB.md)). |

History depth, resolutions and Redis caps are in `config/settings.yaml`.

## Backtesting: original ORB v1 (CLI only)

The UI tab for this was removed: every ORB Lab report already shows v1 (default settings and the best NIFTY 50 settings) as its baseline. Run v1 directly with `python -m marketdata backtest` / `sweep`; earlier runs stay in `backtest_runs` / `backtest_sweeps`.

`marketdata/backtest/`:

| File | Role |
|---|---|
| `data.py` | 1-minute candles → day × minute matrices (375 bars, 09:15–15:29) cached in `data/cache/*.npz`, rebuilt when the candles change. Sessions with fewer than 300 bars (Muhurat) are skipped. |
| `orb.py` | Opening Range Breakout with retest and reversal, vectorised over all days. `ORBParams` lists every parameter. |
| `metrics.py` | Per-day aggregates → net, win rate, profit factor, drawdown, daily Sharpe; breakdowns by stock, trade kind, side, exit reason, retest and month. |
| `runner.py` | Jobs: one run, or a sweep over a parameter grid; stocks run in parallel in a process pool. Preset grids live in `PRESET_GRIDS`. |

ORB rules:

1. **Range.** The high and low from `or_start` for `or_minutes`.
2. **Breakout.** The first close (or wick) beyond the range.
3. **Trade 1.** Enter at once, or after a retest (`entry_mode`).
4. **Retest.** If price retests the level and continues, the trade is kept.
5. **Reversal.** After the breakout, a consolidation box is found automatically (Darvas rule), inside or outside the range; a close beyond that box on the side opposite the breakout opens trade 2 the other way, with its own stop and target.
6. **Square-off.** Everything still open is closed at `square_off`.

Fills are conservative:

- When a stop and a target fall in the same 1-minute bar, the stop counts.
- A gap through the stop fills at the open.
- Costs are `cost_pct_per_side` % of turnover on each side.

The day filters (relative volume, range ÷ average daily range, gap direction, long/short) use only the previous `lookback_days` sessions.

Sweeps write `backtest_sweeps` and `backtest_sweep_results`. Each combination is scored on the in-sample period, before `split`, and reported for out-of-sample and for the whole period. Pick settings that hold up out-of-sample and in their neighbourhood, not just the top row.

## ORB Lab: ORB v2 per-stock optimisation (UI: ORB Lab tab)

ORB v2 lives in `marketdata/backtest/orb2/`. It is **one strategy** (`unified.py`, setup key `orb`): **opening range breakout + reversal**. Breakout: the day's first 1-minute close beyond the range high / low is entered at that close (no buffer, volume, pullback, confirmation, chase or direction filters). Reversal: from the breakout candle on, a consolidation box is found automatically with the Darvas box rule (top = highest high, confirmed by 3 candles without a higher high; bottom = lowest low after it, confirmed by 3 candles without a lower low; the mirror after a sell breakout), wherever it forms, inside or outside the opening range; the first close beyond the box on the side opposite the breakout opens the opposite trade at that close, closing the breakout if still open (a close beyond the box on the breakout side starts a new box). At most one breakout and one reversal a day, one position at a time, and an entry cut-off (`last_entry`) set by the optimiser at the first entry hour that lost money in the optimisation period (`optimize.auto_cutoff`; otherwise new trades until the square-off). Every trade exits at its stop-loss, its target or the square-off (no partial booking, break-even, trailing stop or time exit). Breakout and reversal trades have their own stop and target %. **Every distance in its rules is a % of price** (stop and target % from entry): no ATR, points or candle-based stops. It leaves the original ORB (`orb.py`) unchanged; that original is the baseline every report compares against. Each stock is optimised and reported **on its own**: no table or chart adds trades up across stocks. Results are in **price points per share and R** (multiples of the planned risk), with no brokerage.

| File | Role |
|---|---|
| `features.py` | Causal features per minute: ATR14 / ADR20 from earlier days (warm-up and the report's typical day range only; no rule uses ATR), running high/low, cumulative volume, efficiency ratio, volatility ratio, swing highs/lows. |
| `regime.py` | Regime at each minute, ranked against the same stock at the same minute over the last 60 sessions: high volatility (top 25 % range expansion), trending (top 33 % efficiency), otherwise sideways. |
| `unified.py` | **The strategy**: opening range breakout (first close beyond the range) + reversal when it fails (automatic Darvas consolidation box after the breakout, close beyond it opposite the breakout), one trade at a time, optional entry cut-off (0 = none); exits at stop, target or square-off. Trades carry `leg` (0 breakout, 1 reversal), `kind` (0 breakout, 1 consolidation break), `breakout_t`, `cons_t`, `box_high` / `box_low`. |
| `engine.py` | Position book shared by all setups: stop/target/partial/break-even/trailing/time exit (all %), square-off 15:15. Same conservative fills as v1 (stop wins ties, gaps fill at the open, trailing moves from the next bar). |
| `breakout.py` | (older studies) Breakout continuation alone: range length, trigger (close / wick / N closes), buffer, entry (immediate, pullback), volume and distance filters, stop and target in % from entry, management, max trades per day. |
| `reversal.py` | (older studies) Reversal after a failed breakout alone: minimum excursion, retests, failure back inside the range, rejection candle, stop and target in % from entry. |
| `combined.py` | (older studies) Merge of the two separate setups. |
| `metrics.py` | Statistics (win rate, points, payoff, PF, expectancy R with a 90 % bootstrap range, drawdown, streaks, MFE/MAE, exits, half-Kelly) and the selection score. |
| `checks.py` | Extra checks under ORB results (Optimise report and Backtest my settings): trades by entry hour. |
| `optimize.py` | Staged optimisation per stock: ORB = (1) opening range, (2) breakout stop × target, (3) reversal stop × target, then the automatic entry cut-off (`auto_cutoff`, on the optimisation / fold training days only); the older setups have their own stages. Score = t-statistic of daily R minus a drawdown penalty, averaged with neighbouring settings. Builds report sections A–F and the v1 baseline. |
| `study.py` | `StudyManager`: one study at a time, stocks in a process pool; results in `orb2_studies`, `orb2_reports`, `orb2_trades`; every tested combination in `data/orb2/study_<id>/<symbol>.json.gz`. |

Periods:

- **Optimisation**: everything before the last `verify_months` (default 3). All rule choices are made here.
- **Walk-forward**: 3 anchored folds over the second half of the optimisation period. Each fold re-runs the full optimisation on its earlier data and trades the next window blind.
- **Verification**: the last `verify_months`, never used for selection. Judge a stock on this column.

Verdicts (section E): *robust* (verification and walk-forward both positive, and the verification 90 % range above zero); *promising* (both positive, but the range still includes zero); *mixed* (only one of the two positive); *deteriorated* (positive in optimisation only); *inconclusive* (under 10 verification trades); *no edge* (not positive even in optimisation). With 1 year of 1-minute data (Fyers Standard plan), a stock has about 186 optimisation and 61 verification sessions, so verification samples are small; more history (Prime) narrows the ranges without code changes.

Position size does not change points, R or win rate. Reports show ₹ at a fixed ₹1,000 risk per trade and a half-Kelly upper bound (capped at 2 %) as a sizing guide.

Studies run before this change (separate breakout / reversal / combined) still open in the UI, but their settings cannot be loaded into the form; re-optimise the stock.

**Backtest my settings** (second tab in ORB Lab, `marketdata/backtest/orb2/manual.py`, `POST /api/orb2/manual` with `{symbol, orb: {...}}`): run your own strategy values on one stock over all stored history or a date range, with no optimisation and no hold-out months. Same engine and statistics as the optimiser (an optimised configuration re-run here reproduces the study's trades exactly). **Use these settings** in an optimiser report copies that stock's chosen values into the form.

**Sector lab** (third tab, `sector.py`, `costs.py`): you define sectors (named groups of stocks, table `sectors`). A sector study optimises every stock of the sector exactly like a normal study, then runs each stock's frozen strategy configuration unchanged on every other stock of the sector, with nothing re-optimised. Differences from a normal study:

- **One common window.** The dates every stock has 1-minute data for, with one shared start for the unseen months, so all stocks are measured over the same days.
- **Costs on every trade.** Brokerage (lower of ₹ cap and % per order), statutory STT/CTT, exchange, SEBI and stamp charges, GST, and slippage are charged in the optimisation as well as in the validation.
- **Money view.** Every trade is sized to the same capital; return % = net points / entry.
- **Ranking by consistency.** The rank is based on the share of the *other* stocks that are profitable (at least 10 trades), over the whole window and in the unseen months, then on median return / drawdown. It is never based on net profit. Ratings run Strong / Good / Moderate / Weak.

API: `GET/POST /api/orb2/sectors`, `PUT/DELETE /api/orb2/sectors/<id>`, `POST /api/orb2/costs` (preview), `POST/GET /api/orb2/sector-studies`, `GET /api/orb2/sector-studies/<id>`, `POST /api/orb2/sector-studies/<id>/backtest` (one stock with another stock's settings, every trade). Tables `orb2_sector_studies` and `orb2_sector_results`. Normal per-stock studies stay cost-free, as before.

Every parameter and report number in plain words: [ORB_LAB_PARAMETERS.md](ORB_LAB_PARAMETERS.md).

Tests: `python -m unittest discover -s tests`.

## Commodities: MCX gold and silver (`marketdata/commodities.py`, `marketdata/sessions.py`)

Supported: **GOLD, GOLDM, SILVER, SILVERM**. Subscribe on **Select stocks** (category *Commodity (MCX)*, e.g. "Gold (continuous futures)") and press Download; ORB Lab then lists them with an MCX tag.

MCX has no spot price, only futures that expire after about two months, and Fyers serves no expired contracts. Fyers' history API with `cont_flag=1` does return continuous data, though (probed 2026-12-10): asked for the nearest contract it gives the near-month series back to the 365-day limit (switching to the next contract after each expiry), and asked for the second contract it gives the next-month series. Three kinds of symbol are stored in `candles`, all with real (unadjusted) prices:

| Symbol | Category | What it is |
|---|---|---|
| `MCX:GOLD-C1`, `MCX:GOLD-C2` | `series` (hidden) | Raw near-month and next-month series as Fyers serves them. Downloaded through today's 1st and 2nd listed contract. |
| `MCX:GOLD-CONT` | `commodity` | The tradable series: per day a copy of C1 or C2. This is what you subscribe to and backtest. |
| `MCX:GOLD26APRFUT`, … | `future` (hidden) | Real contracts from the MCX symbol master (expiry, lot). Not offered for selection. |

`-C1/-C2/-CONT` rows are `virtual` in `instruments` (they don't exist at Fyers; the live stream skips them).

**Which series each day** (`plan_rolls`, stored in `contract_rolls`):

1. Start on C1.
2. Roll to C2 once C2 traded more volume than C1 in the previous session (known before the day starts). This skips the illiquid last days of the expiring contract, typically 5 trading days before expiry.
3. At expiry Fyers' labels shift (yesterday's C2 is today's C1). It is detected when the volume leader flips at least 2x overnight within a week of the root's expiry date; the series goes back to C1.

`contract_rolls(root, day, label, contract, prev_close, event)` keeps, per day, the copied series, the contract name (from the expiry calendar: GOLD 5th of Feb/Apr/Jun/Aug/Oct/Dec, GOLDM 5th of every month, SILVER 5th of Mar/May/Jul/Sep/Dec, SILVERM last day of Feb/Apr/Jun/Aug/Nov), that contract's own previous close (so ATR ignores the gap between contracts) and the event (`roll` / `expiry`). Trades never span two days, so unadjusted prices don't affect points; each ORB trade records its contract.

**Trading day** (`sessions.py`): NSE 09:15–15:30 (375 bars, square-off 15:15). MCX 09:00–23:30, or 23:55 in the Indian winter (895 bars, square-off **23:15**; days with fewer than 700 bars are skipped). ORB Lab can also start the opening range later (`or_start`, e.g. 18:30 for the US open); the MCX optimiser tries 09:00 and 18:30. ORB v1 (`orb.py`) stays NSE-only.

**Live price** (Dashboard): Fyers streams only real contracts, so the service streams the contract `-CONT` follows today (`live_contract`: same roll rule) and publishes the mapping in Redis `md:stream:aliases`; the Dashboard shows that contract under the price. With an MCX subscription the *auto* stream window runs 09:00–23:59 instead of 09:00–15:35.

**Point values** (₹ per point for one lot): GOLD 100, GOLDM 10, SILVER 30, SILVERM 5.

**Updates**: the service syncs the MCX master at start (if no MCX rows exist) and every morning. MCX trades until 23:30/23:55, so the full evening session is downloaded the next morning (~08:30) together with the daily top-up. A first download (C1 + C2, 365 days of 1-minute data) takes about 1 minute per commodity; an ORB Lab optimisation takes about 10 minutes (14½-hour day).

## Fyers Standard plan limits (measured)

| | Daily | 1-minute |
|---|---|---|
| History depth | ~5 years | exactly 365 days (all intraday resolutions) |
| Max range per request | 366 days | 100 days |
| Rate limit | 5 req/s, **50 req/min** | same |

The collector sends one request every 1.3 s (`FYERS_HISTORY_INTERVAL` in `.env`; Prime accounts can lower it) and waits out `-360` rate-limit errors. Start dates in `config/settings.yaml` accept `max` (deepest history Fyers serves; the default, 1-minute only), a date, or a lookback such as `18m`. Ranges older than the plan allows return `-50 Invalid input`; the collector skips them and moves on to newer ones. Intraday depth is `FYERS_INTRADAY_HISTORY_DAYS` (default 1826 = 5 years; Fyers Prime serves 1-minute data back to 2018, Standard only the last 365 days, so set it to 365 there). A first download of one stock (5 years of 1-minute data, about 460k candles) takes 19 requests, about 25 s. Stocks downloaded before the depth was raised only get the older years with a **full** re-download (an incremental one resumes from the newest candle).

## Verification checks

| Check | Meaning | Severity |
|---|---|---|
| integrity | low ≤ open,close ≤ high; prices > 0; volume ≥ 0; no NaN | FAIL |
| api_match | N random stored days re-downloaded from Fyers and compared bar by bar (skipped for the app-built commodity series) | FAIL |
| calendar | Trading days missing, compared against the NIFTY 50 daily series, which serves as an NSE holiday calendar | WARN |
| stale | Last candle is older than the latest trading day | WARN |
| session | Intraday bars outside the trading day (NSE 09:15–15:30, MCX 09:00–23:55 IST) or off the resolution grid | WARN |
| thin_days | Intraday sessions with < 80 % of the expected bars (illiquid stock, partial download, or the Diwali Muhurat session) | WARN |
| jumps | Close-to-close moves above 20 % (splits, bonus issues, bad prints) | WARN |

Results are printed, saved to `reports/verify_*.json`, and appended to the `verification_runs` table.

## Postgres schema

```sql
candles(symbol, resolution, ts timestamptz, open, high, low, close, volume, ingested_at)
  PRIMARY KEY (symbol, resolution, ts)      -- ts = candle start; daily = 00:00 IST
fetch_log(...)                             -- one row per API request (audit trail)
verification_runs(...)                     -- history of verify results
instruments, subscriptions, app_settings    -- symbol master, selected stocks, UI settings
index_members(index_name, symbol)           -- NIFTY 50 / NEXT 50 / BANK constituents
backtest_runs, backtest_trades              -- single backtests and every simulated trade
backtest_sweeps, backtest_sweep_results     -- optimisation grids and per-combination IS/OOS metrics
orb2_studies, orb2_reports, orb2_trades     -- ORB Lab studies, per-stock reports and the trades of the final picks
sectors, orb2_sector_studies, orb2_sector_results  -- Sector lab: stock groups, sector study window/costs/ranking, cross-stock results
contract_rolls(root, day, label, contract, prev_close, event)  -- MCX continuous series: source contract per day
```

Example:

```sql
SELECT ts AT TIME ZONE 'Asia/Kolkata' AS t, open, high, low, close, volume
FROM candles WHERE symbol = 'NSE:SBIN-EQ' AND resolution = '1'
  AND ts >= '2025-01-01' ORDER BY ts;
```

Store `1`-minute and `D` data, and resample to 5m, 15m, 1h and other timeframes in the backtester.

## Redis layout (`marketdata/redis_keys.py`)

| Key | Type | Content |
|---|---|---|
| `md:tick:last:{symbol}` | HASH | Latest full quote (ltp, volume, bid/ask, OHLC, …) |
| `md:tick:stream:{symbol}` | STREAM | Raw ticks, capped at ~50k per symbol |
| `md:candle:1m:{symbol}` | STREAM | Closed 1-minute candles (t,o,h,l,c,v,p). Entry id = candle start in epoch ms, so `XRANGE` works by time. `p=1` marks a partial candle: the first after a (re)start or the last before shutdown. |
| `md:candle:1m:current:{symbol}` | HASH | The forming candle |
| `md:ticks`, `md:candles:1m` | PUB/SUB | Live JSON feed for strategies |
| `md:stream:status` | HASH | Streamer state, last message time, counters |

Example consumer:

```python
import redis, json
r = redis.Redis(decode_responses=True)
p = r.pubsub(); p.subscribe("md:candles:1m")
for m in p.listen():
    if m["type"] == "message":
        print(json.loads(m["data"]))
```

## Notes

- If the token is rejected partway through a backfill, the collector logs in again once and continues.
- Candles are built from the exchange trade time. A candle closes when the next minute's tick arrives, or 3 s after its minute ends.
- To use your local PostgreSQL 18 instead of Docker, point `POSTGRES_DSN` in `.env` at it. TimescaleDB is optional; without it `candles` is a plain table.


Terminal 1: backend (collector service and API on port 8000)
docker compose up -d --wait
.\.venv\Scripts\python -m marketdata serve

Terminal 2: frontend (Next.js on port 3000)
cd ui
npm start


pm2 start /home/admin/workspace/stock_analyzer/.venv/bin/python \
  --name backend-stock \
  -- -m marketdata serve