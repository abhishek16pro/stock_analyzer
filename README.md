# Market data engine (Fyers → Postgres / Redis)

The data layer for the Indian-equities backtesting tool:

| Piece | Source | Stored in |
|---|---|---|
| Historical candles (daily + intraday) | Fyers history API | PostgreSQL / TimescaleDB, table `candles` |
| Realtime ticks + live 1-minute candles | Fyers data websocket | Redis (hashes, streams, pub/sub) |
| Login | Fyers ID + PIN + TOTP, fully automated | `.tokens/fyers_token.json` (today's token) |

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
Copy-Item .env.example .env        # fill in Fyers credentials (or later on the UI's Settings page)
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
- **Settings**: Fyers credentials.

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
| `sync-symbols` | Download the Fyers symbol master into `instruments`. |
| `login [--force]` | Headless login (ID + PIN + TOTP). |
| `init-db` | Create the tables and the TimescaleDB hypertable. |
| `backfill [--symbols ..] [--resolutions D,1] [--start YYYY-MM-DD] [--full]` | Download history. |
| `verify [--spot-check N] [--no-api]` | Data-quality report. Exit code 2 on FAIL. |
| `stream [--stop-at HH:MM\|none]` | Standalone websocket → Redis. Don't run it while `serve` is streaming. |
| `status` | Candle counts in Postgres and streamer health in Redis. |
| `backtest [--universe "NIFTY 50"] [--param key=value ...] [--start] [--end]` | One ORB backtest; stored like UI runs. |
| `sweep [--grid orb-coarse\|file.json] [--split YYYY-MM-DD] [--param ...]` | Parameter optimisation, in-sample / out-of-sample. |
| `orb2 --universe "NIFTY 50" \| --symbols NSE:INFY-EQ [--verify-months 3] [--name ..]` | ORB v2 per-stock study (same as the ORB Lab tab); prints one line per stock. |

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
5. **Reversal.** If the breakout fails (stop hit, or a close back inside the range), trade 2 goes the other way, with its own stop and target.
6. **Square-off.** Everything still open is closed at `square_off`.

Fills are conservative:

- When a stop and a target fall in the same 1-minute bar, the stop counts.
- A gap through the stop fills at the open.
- Costs are `cost_pct_per_side` % of turnover on each side.

The day filters (relative volume, range ÷ average daily range, gap direction, long/short) use only the previous `lookback_days` sessions.

Sweeps write `backtest_sweeps` and `backtest_sweep_results`. Each combination is scored on the in-sample period, before `split`, and reported for out-of-sample and for the whole period. Pick settings that hold up out-of-sample and in their neighbourhood, not just the top row.

## ORB Lab: ORB v2 per-stock optimisation (UI: ORB Lab tab)

ORB v2 lives in `marketdata/backtest/orb2/` and leaves the original ORB (`orb.py`) unchanged; that original is the baseline every report compares against. Each stock is optimised and reported **on its own**: no table or chart adds trades up across stocks. Results are in **price points per share and R** (multiples of the planned risk), with no brokerage.

| File | Role |
|---|---|
| `features.py` | Causal features per minute: ATR14 / ADR20 from earlier days, running high/low, cumulative volume, efficiency ratio, volatility ratio, swing highs/lows. |
| `regime.py` | Regime at each minute, ranked against the same stock at the same minute over the last 60 sessions: high volatility (top 25 % range expansion), trending (top 33 % efficiency), otherwise sideways. |
| `engine.py` | Position book shared by both setups: stop/target/partial/break-even/trailing/time exit, square-off 15:15. Same conservative fills as v1 (stop wins ties, gaps fill at the open, trailing moves from the next bar). |
| `breakout.py` | Breakout continuation: range length, trigger (close / wick / N closes), buffer, entry (immediate, next open, pullback), volume and distance filters, 7 stop types, R targets, management, max trades per day. |
| `reversal.py` | Reversal after a failed breakout: minimum excursion, retests, failure back inside the range, rejection candle, own stops and targets (R, opposite side of the range, none). |
| `combined.py` | Both setups, one position at a time; breakout first on the same bar. |
| `metrics.py` | Statistics (win rate, points, payoff, PF, expectancy R with a 90 % bootstrap range, drawdown, streaks, MFE/MAE, exits, half-Kelly) and the selection score. |
| `optimize.py` | Staged optimisation per stock and setup: (1) entry rules, (2) stop × target × management, (3) filters. Score = t-statistic of daily R minus a drawdown penalty, averaged with neighbouring settings. Builds report sections A–F and the v1 baseline. |
| `study.py` | `StudyManager`: one study at a time, stocks in a process pool; results in `orb2_studies`, `orb2_reports`, `orb2_trades`; every tested combination in `data/orb2/study_<id>/<symbol>.json.gz`. |

Periods:

- **Optimisation**: everything before the last `verify_months` (default 3). All rule choices are made here.
- **Walk-forward**: 3 anchored folds over the second half of the optimisation period. Each fold re-runs the full optimisation on its earlier data and trades the next window blind.
- **Verification**: the last `verify_months`, never used for selection. Judge a stock on this column.

Verdicts (section E): *robust* (verification and walk-forward both positive, and the verification 90 % range above zero); *promising* (both positive, but the range still includes zero); *mixed* (only one of the two positive); *deteriorated* (positive in optimisation only); *inconclusive* (under 10 verification trades); *no edge* (not positive even in optimisation). With 1 year of 1-minute data (Fyers Standard plan), a stock has about 186 optimisation and 61 verification sessions, so verification samples are small; more history (Prime) narrows the ranges without code changes.

Position size does not change points, R or win rate. Reports show ₹ at a fixed ₹1,000 risk per trade and a half-Kelly upper bound (capped at 2 %) as a sizing guide.

**Backtest my settings** (second tab in ORB Lab, `marketdata/backtest/orb2/manual.py`, `POST /api/orb2/manual`): run your own breakout / reversal values on one stock over all stored history or a date range, with no optimisation and no hold-out months. Same engine and statistics as the optimiser (an optimised configuration re-run here reproduces the study's trades exactly). **Use these settings** in an optimiser report copies that stock's chosen values into the form.

Every parameter and report number in plain words: [ORB_LAB_PARAMETERS.md](ORB_LAB_PARAMETERS.md).

Tests: `python -m unittest tests.test_orb2 tests.test_orb2_manual`.

## Fyers Standard plan limits (measured)

| | Daily | 1-minute |
|---|---|---|
| History depth | ~5 years | exactly 365 days (all intraday resolutions) |
| Max range per request | 366 days | 100 days |
| Rate limit | 5 req/s, **50 req/min** | same |

The collector sends one request every 1.3 s (`FYERS_HISTORY_INTERVAL` in `.env`; Prime accounts can lower it) and waits out `-360` rate-limit errors. Start dates in `config/settings.yaml` accept `max` (deepest history Fyers serves; the default, 1-minute only), a date, or a lookback such as `18m`. Ranges older than the plan allows return `-50 Invalid input`; the collector skips them and moves on to newer ones. A first download of one stock (365 days of 1-minute data, about 93k candles) takes 4 requests, about 6 s.

## Verification checks

| Check | Meaning | Severity |
|---|---|---|
| integrity | low ≤ open,close ≤ high; prices > 0; volume ≥ 0; no NaN | FAIL |
| api_match | N random stored days re-downloaded from Fyers and compared bar by bar | FAIL |
| calendar | Trading days missing, compared against the NIFTY 50 daily series, which serves as an NSE holiday calendar | WARN |
| stale | Last candle is older than the latest trading day | WARN |
| session | Intraday bars outside 09:15–15:30 IST or off the resolution grid | WARN |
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