-- OHLCV candles for every symbol/resolution. ts is the candle START time (UTC-aware).
-- Daily candles from Fyers are stamped at 00:00 IST of the trading day.
CREATE TABLE IF NOT EXISTS candles (
    symbol      TEXT             NOT NULL,
    resolution  TEXT             NOT NULL,   -- 'D', '1', '5', '15', '60', ...
    ts          TIMESTAMPTZ      NOT NULL,
    open        DOUBLE PRECISION NOT NULL,
    high        DOUBLE PRECISION NOT NULL,
    low         DOUBLE PRECISION NOT NULL,
    close       DOUBLE PRECISION NOT NULL,
    volume      BIGINT           NOT NULL DEFAULT 0,
    ingested_at TIMESTAMPTZ      NOT NULL DEFAULT now(),
    PRIMARY KEY (symbol, resolution, ts)
);

-- One row per API request made by the collector (audit trail / debugging gaps).
CREATE TABLE IF NOT EXISTS fetch_log (
    id          BIGSERIAL   PRIMARY KEY,
    symbol      TEXT        NOT NULL,
    resolution  TEXT        NOT NULL,
    range_from  DATE        NOT NULL,
    range_to    DATE        NOT NULL,
    rows        INTEGER     NOT NULL DEFAULT 0,
    status      TEXT        NOT NULL,          -- ok | no_data | error
    message     TEXT,
    fetched_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS fetch_log_series_idx ON fetch_log (symbol, resolution, fetched_at DESC);

-- Results of `verify` runs, so data quality can be tracked over time.
CREATE TABLE IF NOT EXISTS verification_runs (
    id          BIGSERIAL   PRIMARY KEY,
    run_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    symbol      TEXT        NOT NULL,
    resolution  TEXT        NOT NULL,
    rows        BIGINT      NOT NULL,
    first_ts    TIMESTAMPTZ,
    last_ts     TIMESTAMPTZ,
    status      TEXT        NOT NULL,          -- ok | warn | fail
    details     JSONB       NOT NULL
);

-- Fyers symbol master (NSE cash market), refreshed daily by the service.
CREATE TABLE IF NOT EXISTS instruments (
    symbol          TEXT PRIMARY KEY,               -- NSE:SBIN-EQ
    ticker          TEXT NOT NULL,                  -- SBIN
    name            TEXT NOT NULL,
    series          TEXT,                           -- EQ, BE, SM, INDEX, ...
    category        TEXT NOT NULL,                  -- equity | sme | etf | index | other
    instrument_type SMALLINT,
    isin            TEXT,
    fytoken         TEXT,
    lot_size        INTEGER,
    tick_size       DOUBLE PRECISION,
    exchange        TEXT NOT NULL DEFAULT 'NSE',
    listed          BOOLEAN NOT NULL DEFAULT TRUE,  -- false once it disappears from the master
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS instruments_category_idx ON instruments (category, ticker);
-- MCX commodities (marketdata/commodities.py). Real futures contracts come from the MCX symbol master
-- (category 'future'); per commodity root the app adds its own virtual symbols:
--   MCX:<ROOT>-CONT  continuous series to subscribe to and backtest (category 'commodity')
--   MCX:<ROOT>-C1/C2 Fyers' near-month / next-month continuous series it is built from (category 'series')
ALTER TABLE instruments ADD COLUMN IF NOT EXISTS expiry DATE;                         -- futures
ALTER TABLE instruments ADD COLUMN IF NOT EXISTS root TEXT;                           -- GOLD, SILVER, ...
ALTER TABLE instruments ADD COLUMN IF NOT EXISTS point_value DOUBLE PRECISION;        -- Rs per 1-point move, 1 lot
ALTER TABLE instruments ADD COLUMN IF NOT EXISTS virtual BOOLEAN NOT NULL DEFAULT FALSE; -- not a Fyers symbol

-- The user's selected stocks. This is the single source of truth for what gets
-- backfilled and streamed (no watchlist in config files).
CREATE TABLE IF NOT EXISTS subscriptions (
    symbol           TEXT PRIMARY KEY REFERENCES instruments (symbol),
    active           BOOLEAN     NOT NULL DEFAULT TRUE,
    added_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    backfill_status  TEXT        NOT NULL DEFAULT 'none',      -- none (not downloaded) | pending | running | done | error
    backfill_message TEXT,
    backfill_full    BOOLEAN     NOT NULL DEFAULT FALSE,       -- next backfill ignores existing data
    backfilled_at    TIMESTAMPTZ
);
-- History is downloaded only when the user asks (Download button), never on subscribe.
ALTER TABLE subscriptions ALTER COLUMN backfill_status SET DEFAULT 'none';
CREATE INDEX IF NOT EXISTS subscriptions_queue_idx ON subscriptions (backfill_status, updated_at) WHERE active;

-- Small key/value store for service settings and bookkeeping (stream mode, last EOD run, ...).
CREATE TABLE IF NOT EXISTS app_settings (
    key        TEXT PRIMARY KEY,
    value      JSONB       NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Index constituents (e.g. NIFTY 50) from niftyindices.com, used as backtest universes.
CREATE TABLE IF NOT EXISTS index_members (
    index_name TEXT        NOT NULL,
    symbol     TEXT        NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (index_name, symbol)
);

-- Backtests ------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS backtest_runs (
    id          BIGSERIAL   PRIMARY KEY,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    strategy    TEXT        NOT NULL,
    name        TEXT,
    params      JSONB       NOT NULL,
    symbols     TEXT[]      NOT NULL,
    start_date  DATE,
    end_date    DATE,
    status      TEXT        NOT NULL DEFAULT 'running',   -- running | done | error
    error       TEXT,
    metrics     JSONB,          -- headline stats
    breakdown   JSONB,          -- per symbol / per trade kind / monthly
    equity      JSONB           -- [[date, daily_pnl, cumulative], ...]
);

CREATE TABLE IF NOT EXISTS backtest_trades (
    run_id      BIGINT      NOT NULL REFERENCES backtest_runs (id) ON DELETE CASCADE,
    seq         INTEGER     NOT NULL,
    symbol      TEXT        NOT NULL,
    day         DATE        NOT NULL,
    kind        TEXT        NOT NULL,      -- breakout | reversal
    side        SMALLINT    NOT NULL,      -- 1 long, -1 short
    entry_ts    TIMESTAMPTZ NOT NULL,
    entry       DOUBLE PRECISION NOT NULL,
    stop        DOUBLE PRECISION NOT NULL,
    target      DOUBLE PRECISION,
    exit_ts     TIMESTAMPTZ NOT NULL,
    exit        DOUBLE PRECISION NOT NULL,
    reason      TEXT        NOT NULL,      -- target | stop | reversal | eod
    retested    BOOLEAN     NOT NULL,
    qty         INTEGER     NOT NULL,
    pnl         DOUBLE PRECISION NOT NULL, -- rupees after costs
    pnl_pct     DOUBLE PRECISION NOT NULL, -- % of entry value after costs
    r_multiple  DOUBLE PRECISION NOT NULL,
    range_high  DOUBLE PRECISION NOT NULL,
    range_low   DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE IF NOT EXISTS backtest_sweeps (
    id          BIGSERIAL   PRIMARY KEY,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    strategy    TEXT        NOT NULL,
    name        TEXT,
    base_params JSONB       NOT NULL,
    grid        JSONB       NOT NULL,      -- param -> list of values
    symbols     TEXT[]      NOT NULL,
    start_date  DATE,
    end_date    DATE,
    split_date  DATE,                      -- in-sample < split <= out-of-sample
    status      TEXT        NOT NULL DEFAULT 'running',
    error       TEXT,
    total       INTEGER     NOT NULL DEFAULT 0,
    done        INTEGER     NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS backtest_sweep_results (
    sweep_id    BIGINT  NOT NULL REFERENCES backtest_sweeps (id) ON DELETE CASCADE,
    combo       INTEGER NOT NULL,
    params      JSONB   NOT NULL,          -- only the swept keys
    is_metrics  JSONB   NOT NULL,          -- in-sample
    oos_metrics JSONB   NOT NULL,          -- out-of-sample
    all_metrics JSONB   NOT NULL,
    score       DOUBLE PRECISION,
    PRIMARY KEY (sweep_id, combo)
);

-- ORB v2 studies: stock-by-stock optimisation, walk-forward, frozen verification (marketdata/backtest/orb2).
CREATE TABLE IF NOT EXISTS orb2_studies (
    id           BIGSERIAL   PRIMARY KEY,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at  TIMESTAMPTZ,
    name         TEXT,
    status       TEXT        NOT NULL DEFAULT 'queued',   -- queued | running | done | error | cancelled
    symbols      TEXT[]      NOT NULL,
    settings     JSONB       NOT NULL,
    code_version TEXT,                                    -- hash of the strategy code, for reproducibility
    progress     JSONB       NOT NULL DEFAULT '{}',
    error        TEXT
);
CREATE TABLE IF NOT EXISTS orb2_reports (
    study_id   BIGINT NOT NULL REFERENCES orb2_studies (id) ON DELETE CASCADE,
    symbol     TEXT   NOT NULL,
    status     TEXT   NOT NULL,
    summary    JSONB  NOT NULL,        -- compact row for the study table
    report     JSONB  NOT NULL,        -- full per-stock report
    PRIMARY KEY (study_id, symbol)
);
CREATE TABLE IF NOT EXISTS orb2_trades (
    study_id   BIGINT  NOT NULL REFERENCES orb2_studies (id) ON DELETE CASCADE,
    symbol     TEXT    NOT NULL,
    setup      TEXT    NOT NULL,       -- breakout | reversal | combined
    period     TEXT    NOT NULL,       -- optimisation | verification
    day        DATE    NOT NULL,
    side       SMALLINT NOT NULL,
    entry_time TEXT    NOT NULL,
    exit_time  TEXT    NOT NULL,
    entry      DOUBLE PRECISION NOT NULL,
    stop       DOUBLE PRECISION,
    target     DOUBLE PRECISION,
    exit       DOUBLE PRECISION NOT NULL,
    reason     TEXT    NOT NULL,
    partial    BOOLEAN NOT NULL DEFAULT FALSE,
    pts        DOUBLE PRECISION NOT NULL,
    r          DOUBLE PRECISION NOT NULL,
    mfe        DOUBLE PRECISION,
    mae        DOUBLE PRECISION,
    regime     TEXT,
    source     TEXT                    -- for combined trades: which setup produced it
);
CREATE INDEX IF NOT EXISTS orb2_trades_idx ON orb2_trades (study_id, symbol, setup, day);
ALTER TABLE orb2_trades ADD COLUMN IF NOT EXISTS contract TEXT;   -- commodities: futures contract traded

-- Which contract each day of a continuous commodity series (MCX:<ROOT>-CONT) comes from.
CREATE TABLE IF NOT EXISTS contract_rolls (
    root       TEXT    NOT NULL,       -- GOLD
    day        DATE    NOT NULL,
    label      TEXT    NOT NULL,       -- C1 (near month) | C2 (next month): the raw series copied that day
    contract   TEXT,                   -- MCX:GOLD27FEBFUT (from the MCX expiry calendar)
    prev_close DOUBLE PRECISION,       -- that contract's own close the session before (ATR ignores roll gaps)
    event      TEXT,                   -- roll (moved to the next month on volume) | expiry (contract changed)
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (root, day)
);

-- Sectors (user-defined groups of stocks) and ORB Lab sector studies: each stock's optimised configuration
-- tested unchanged on every other stock of the sector (marketdata/backtest/orb2/sector.py).
CREATE TABLE IF NOT EXISTS sectors (
    id         BIGSERIAL   PRIMARY KEY,
    name       TEXT        NOT NULL UNIQUE,
    symbols    TEXT[]      NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS orb2_sector_studies (
    study_id    BIGINT PRIMARY KEY REFERENCES orb2_studies (id) ON DELETE CASCADE,   -- the per-stock optimisations
    sector_id   BIGINT REFERENCES sectors (id) ON DELETE SET NULL,
    sector_name TEXT   NOT NULL,                  -- as it was when the study ran
    dates       JSONB  NOT NULL,                  -- common window + verification start for every stock
    costs       JSONB  NOT NULL,                  -- cost settings and round-trip breakdown
    ranking     JSONB                             -- configurations, most robust first (when finished)
);
CREATE TABLE IF NOT EXISTS orb2_sector_results (
    study_id       BIGINT NOT NULL REFERENCES orb2_studies (id) ON DELETE CASCADE,
    primary_symbol TEXT   NOT NULL,               -- the stock the configuration was optimised on
    configs        JSONB  NOT NULL,               -- frozen breakout / reversal configurations
    validation     JSONB  NOT NULL,               -- {setup: {symbol: {full|optimisation|verification: stats}}}
    PRIMARY KEY (study_id, primary_symbol)
);

-- Swing Lab (marketdata/swing): F&O stock universe and pre-registered swing experiments.
-- Underlyings of NSE stock futures, from the Fyers NSE_FO master. first_seen / last_seen build a point-in-time
-- membership history from the first sync onward (Fyers serves only today's list).
CREATE TABLE IF NOT EXISTS fo_universe (
    symbol     TEXT    PRIMARY KEY,           -- NSE:SBIN-EQ
    root       TEXT    NOT NULL,              -- SBIN
    lot_size   INTEGER,
    first_seen DATE    NOT NULL,
    last_seen  DATE    NOT NULL,
    active     BOOLEAN NOT NULL DEFAULT TRUE
);
-- Point-in-time F&O list: every stock with stock futures at the start of each monthly expiry cycle (NSE bhavcopy).
CREATE TABLE IF NOT EXISTS fo_membership (
    cycle_start  DATE   NOT NULL,          -- first session after the previous expiry
    cycle_expiry DATE   NOT NULL,
    bhav_date    DATE   NOT NULL,          -- bhavcopy actually read (cycle_start, or 1-2 sessions later)
    nse_symbol   TEXT   NOT NULL,          -- ticker on that day
    symbol       TEXT   NOT NULL,          -- today's ticker, NSE:XYZ-EQ (renames followed)
    fut_close    DOUBLE PRECISION,         -- near-month futures close that day (unadjusted)
    fut_value    DOUBLE PRECISION,         -- near-month futures traded value that day, Rs
    PRIMARY KEY (cycle_start, nse_symbol)
);
CREATE INDEX IF NOT EXISTS fo_membership_symbol ON fo_membership (symbol);
-- Experiments are insert-only: the spec is frozen when registered (before it runs); results are written once.
CREATE TABLE IF NOT EXISTS swing_experiments (
    id             TEXT        PRIMARY KEY,   -- SW-0001
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    name           TEXT        NOT NULL,
    hypothesis     TEXT        NOT NULL,
    spec           JSONB       NOT NULL,      -- full pre-registration (strategy, costs, periods, pass/fail)
    spec_hash      TEXT        NOT NULL,
    code_version   TEXT,
    status         TEXT        NOT NULL DEFAULT 'registered',   -- registered | running | done | error
    started_at     TIMESTAMPTZ,
    finished_at    TIMESTAMPTZ,
    error          TEXT,
    summary        JSONB,                     -- headline numbers (research period)
    report         JSONB,                     -- full report (research period)
    holdout_report JSONB,                     -- written once, only by an explicit holdout scoring
    holdout_at     TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS swing_trades (
    exp_id     TEXT    NOT NULL REFERENCES swing_experiments (id) ON DELETE CASCADE,
    period     TEXT    NOT NULL,              -- research | holdout
    seq        INTEGER NOT NULL,
    symbol     TEXT    NOT NULL,
    side       SMALLINT NOT NULL,
    setup      TEXT    NOT NULL,
    signal_day DATE    NOT NULL,
    entry_day  DATE    NOT NULL,
    exit_day   DATE    NOT NULL,
    expiry     DATE    NOT NULL,              -- the monthly expiry the trade had to finish before
    entry      DOUBLE PRECISION NOT NULL,
    exit       DOUBLE PRECISION NOT NULL,
    stop       DOUBLE PRECISION NOT NULL,
    qty        INTEGER NOT NULL,
    reason     TEXT    NOT NULL,
    gross_pct  DOUBLE PRECISION NOT NULL,
    cost_pct   DOUBLE PRECISION NOT NULL,
    net_pct    DOUBLE PRECISION NOT NULL,
    net_rs     DOUBLE PRECISION NOT NULL,
    r_mult     DOUBLE PRECISION NOT NULL,
    mfe_pct    DOUBLE PRECISION,
    mae_pct    DOUBLE PRECISION,
    regime     TEXT,
    score      DOUBLE PRECISION,
    PRIMARY KEY (exp_id, period, seq)
);

-- Options Lab (marketdata/options) --------------------------------------------------------------------------
-- Daily OHLC / contracts / OI of NSE stock options from the official F&O bhavcopy (Fyers serves no expired
-- contracts). Kept: the two nearest expiries per stock, strikes within OPTION_BAND of the underlying, and only rows
-- with contracts traded or open interest. A row with contracts = 0 is NOT a tradable bar (its close is stale).
CREATE TABLE IF NOT EXISTS opt_eod (
    trade_date DATE     NOT NULL,
    symbol     TEXT     NOT NULL,          -- today's ticker, NSE:XYZ-EQ (renames followed)
    expiry     DATE     NOT NULL,
    strike     REAL     NOT NULL,
    opt_type   CHAR(2)  NOT NULL,          -- CE | PE
    open       REAL     NOT NULL,          -- 0 when nothing traded
    high       REAL     NOT NULL,
    low        REAL     NOT NULL,
    close      REAL     NOT NULL,          -- NSE closing price (stale when contracts = 0)
    settle     REAL,
    contracts  INTEGER  NOT NULL,          -- number of contracts (lots) traded
    oi         BIGINT   NOT NULL,          -- open interest, shares
    PRIMARY KEY (symbol, trade_date, expiry, strike, opt_type)
);
CREATE INDEX IF NOT EXISTS opt_eod_day ON opt_eod (trade_date);
-- Per stock and day: near-month futures close, the underlying (spot) price used to pick strikes, and the lot size.
CREATE TABLE IF NOT EXISTS opt_underlying (
    trade_date  DATE   NOT NULL,
    symbol      TEXT   NOT NULL,
    nse_symbol  TEXT   NOT NULL,
    fut_expiry  DATE,
    fut_close   REAL,
    spot        REAL,                       -- UndrlygPric (UDiFF) or futures close discounted for carry (older files)
    spot_source TEXT,                       -- bhav | fut_carry
    lot_size    INTEGER,
    lot_source  TEXT,                       -- bhav | inferred (old files: futures value / (contracts x price))
    PRIMARY KEY (symbol, trade_date)
);
CREATE TABLE IF NOT EXISTS opt_bhav_log (
    trade_date DATE PRIMARY KEY,
    status     TEXT NOT NULL,               -- ok | missing
    rows       INTEGER NOT NULL DEFAULT 0,
    loaded_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- Live option-chain snapshots from Fyers (bid/ask exist only from the day collection starts).
CREATE TABLE IF NOT EXISTS opt_chain_snapshots (
    snap_ts    TIMESTAMPTZ NOT NULL,
    symbol     TEXT     NOT NULL,           -- underlying NSE:XYZ-EQ
    option     TEXT     NOT NULL,           -- NSE:XYZ26DEC1250CE
    expiry     DATE     NOT NULL,
    strike     REAL     NOT NULL,
    opt_type   CHAR(2)  NOT NULL,
    spot       REAL,
    ltp        REAL,
    bid        REAL,
    ask        REAL,
    volume     BIGINT,
    oi         BIGINT,
    PRIMARY KEY (snap_ts, option)
);
CREATE INDEX IF NOT EXISTS opt_chain_symbol ON opt_chain_snapshots (symbol, snap_ts);
-- Industry of each stock (NIFTY 500 list from niftyindices.com: today's classification, not point in time).
CREATE TABLE IF NOT EXISTS opt_sectors (
    symbol     TEXT PRIMARY KEY,
    industry   TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS opt_audits (
    id         BIGSERIAL   PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    report     JSONB       NOT NULL
);
-- Every experiment is kept (accepted or rejected). Test (2025) and holdout periods are scored at most once.
CREATE TABLE IF NOT EXISTS opt_experiments (
    id           TEXT        PRIMARY KEY,   -- OPT-0001
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    strategy     TEXT        NOT NULL,
    kind         TEXT        NOT NULL,      -- baseline | search | manual
    parent_id    TEXT,
    change       TEXT,                      -- the one component changed vs the parent
    spec         JSONB       NOT NULL,
    spec_hash    TEXT        NOT NULL,
    code_version TEXT,
    status       TEXT        NOT NULL DEFAULT 'running',   -- running | done | error
    error        TEXT,
    results      JSONB,                     -- train + validation reports
    decision     TEXT,                      -- accepted | rejected | baseline
    reason       TEXT,
    test_report  JSONB,                     -- out-of-sample test period, written once
    test_at      TIMESTAMPTZ,
    holdout_report JSONB,                   -- latest unseen period, written once
    holdout_at   TIMESTAMPTZ,
    walkforward  JSONB
);
CREATE TABLE IF NOT EXISTS opt_trades (
    exp_id      TEXT     NOT NULL REFERENCES opt_experiments (id) ON DELETE CASCADE,
    period      TEXT     NOT NULL,          -- train | validation | test | holdout
    seq         INTEGER  NOT NULL,
    symbol      TEXT     NOT NULL,
    signal_day  DATE     NOT NULL,
    entry_day   DATE     NOT NULL,
    exit_day    DATE     NOT NULL,
    expiry      DATE     NOT NULL,
    strike      REAL     NOT NULL,
    opt_type    CHAR(2)  NOT NULL,
    lots        INTEGER  NOT NULL,
    lot_size    INTEGER  NOT NULL,
    entry_px    REAL     NOT NULL,
    exit_px     REAL     NOT NULL,
    gross_rs    REAL     NOT NULL,
    cost_rs     REAL     NOT NULL,
    net_rs      REAL     NOT NULL,
    ret_pct     REAL     NOT NULL,          -- net / premium paid
    und_ret_pct REAL,                       -- the stock over the same holding period
    sessions    INTEGER  NOT NULL,
    reason      TEXT     NOT NULL,
    regime      TEXT,
    sector      TEXT,
    PRIMARY KEY (exp_id, period, seq)
);
-- Expired (and live) F&O candles from Fyers' Expired F&O Data API (fno_historical_data; NSE from Oct 2018).
-- volume is in SHARES (contracts x lot), unlike opt_eod.contracts. Greeks are null on some bars.
CREATE TABLE IF NOT EXISTS opt_fyers_bars (
    fy_symbol  TEXT        NOT NULL,        -- NSE:RELIANCE25DEC1560CE (the ticker as it was then)
    resolution TEXT        NOT NULL,        -- 1D | 60 | 15 | 5 | 1 ...
    ts         TIMESTAMPTZ NOT NULL,        -- bar start
    open REAL, high REAL, low REAL, close REAL,
    volume     BIGINT,
    oi         BIGINT,
    iv REAL, delta REAL, gamma REAL, theta REAL, vega REAL,
    PRIMARY KEY (fy_symbol, resolution, ts)
);
CREATE TABLE IF NOT EXISTS opt_fyers_log (
    fy_symbol  TEXT        NOT NULL,
    resolution TEXT        NOT NULL,
    range_from DATE        NOT NULL,
    range_to   DATE        NOT NULL,
    status     TEXT        NOT NULL,        -- ok | no_data | error
    bars       INTEGER     NOT NULL DEFAULT 0,
    message    TEXT,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (fy_symbol, resolution, range_from, range_to)
);
CREATE TABLE IF NOT EXISTS opt_fyers_checks (
    id         BIGSERIAL   PRIMARY KEY,
    kind       TEXT        NOT NULL,        -- crosscheck | execution
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    report     JSONB       NOT NULL
);
