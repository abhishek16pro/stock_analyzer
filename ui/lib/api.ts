"use client";

import { useCallback, useEffect, useRef, useState } from "react";

// ------------------------------------------------------------------ types (mirror marketdata/service/api.py)

export type Category = "equity" | "sme" | "etf" | "index" | "commodity" | "other";
export type BackfillStatus = "none" | "pending" | "running" | "done" | "error";

/** History download state as shown to the user ("none" = subscribed but not downloaded yet). */
export const HISTORY_LABEL: Record<BackfillStatus, string> = {
  none: "not downloaded",
  pending: "queued",
  running: "downloading",
  done: "downloaded",
  error: "download failed",
};

/** Download scope for POST /api/subscriptions/backfill. */
export type BackfillScope = "all" | "downloaded" | "missing";

export interface Status {
  now: string;
  market: { open: boolean };
  login: { logged_in: boolean; name?: string | null; fy_id?: string | null; created_at?: string;
           error?: string; retry_at?: string | null };
  services: { postgres: { ok: boolean; error?: string }; redis: { ok: boolean; error?: string } };
  worker?: {
    current: { kind: string; target: string; started_at: string; detail: Record<string, unknown> } | null;
    queue: Record<BackfillStatus | "active", number>;
    tasks_waiting: string[];
    eta_sec: number;
    error: string | null;
    recent: { kind: string; target: string; ok: boolean; message: string; finished_at: string; duration_sec: number }[];
  };
  stream?: {
    mode: "auto" | "on" | "off";
    running: boolean;
    connected: boolean;
    symbols: number;
    ticks: number;
    candles: number;
    dropped: number;
    last_msg_at: string | null;
    error: string | null;
    auto_window: string;
  };
  error?: string;
}

export interface Instrument {
  symbol: string;
  ticker: string;
  name: string;
  series: string;
  category: Category;
  isin: string | null;
  lot_size: number | null;
  subscribed: boolean;
  backfill_status: BackfillStatus | null;
  backfilled_at: string | null;
}

export interface InstrumentSummary {
  by_category: Record<Category, { total: number; subscribed: number }>;
  total: number;
  last_sync: string | null;
}

export interface Quote {
  ltp: number | null;
  ch: number | null;
  chp: number | null;
  open: number | null;
  high: number | null;
  low: number | null;
  prev_close: number | null;
  volume: number | null;
  ltt: number | null;
  candle: { t: number; o: number; h: number; l: number; c: number; v: number } | null;
  /** Continuous commodity series: the futures contract whose live price is shown. */
  contract?: string | null;
}

export interface Subscription {
  symbol: string;
  ticker: string;
  name: string;
  category: Category;
  added_at: string;
  backfill_status: BackfillStatus;
  backfill_message: string | null;
  backfilled_at: string | null;
  series: { resolution: string; rows: number; first: string; last: string; verify: "ok" | "warn" | "fail" | null }[];
  quote: Quote | null;
}

export interface Report {
  generated: string;
  counts: { ok: number; warn: number; fail: number };
  series: number;
  issues: { symbol: string; resolution: string; check: string; status: "warn" | "fail"; detail: string; samples: unknown[] }[];
}

export interface CredentialField {
  field: string;
  label: string;
  secret: boolean;
  set: boolean;
  value: string;
}

// ------------------------------------------------------------------ ORB v2 / ORB Lab (mirror marketdata/service/orb2_api.py)

/** "orb" = breakout + reversal as one strategy on one opening range; the others only exist in older studies. */
export type Orb2Setup = "orb" | "breakout" | "reversal" | "combined";
export type Orb2Regime = "trending" | "sideways" | "high_vol";
export type Orb2Period = "optimisation" | "verification";

/** One block of trade statistics (marketdata/backtest/orb2/metrics.py summary). Points and R, no costs. */
export interface Orb2Metrics {
  trades: number;
  wins?: number;
  losses?: number;
  win_rate?: number | null;
  net_pts?: number | null;
  avg_pts?: number | null;
  avg_win_pts?: number | null;
  avg_loss_pts?: number | null;
  payoff?: number | null;
  profit_factor?: number | null;
  expectancy_r?: number | null;
  expectancy_r_90?: [number | null, number | null];
  avg_win_r?: number | null;
  avg_loss_r?: number | null;
  net_r?: number | null;
  max_dd_pts?: number | null;
  max_dd_r?: number | null;
  max_win_streak?: number;
  max_loss_streak?: number;
  top3_share?: number | null;
  avg_mfe_pts?: number | null;
  avg_mae_pts?: number | null;
  avg_risk_pts?: number | null;
  exits?: Record<"stop" | "target" | "time" | "eod", number> & { reverse?: number };
  target_rate?: number | null;
  stop_rate?: number | null;
  planned_rr?: number | null;
  net_rupees?: number | null;
  max_dd_rupees?: number | null;
  kelly_half_pct?: number | null;
}

export interface Orb2Progress { done: number; total: number; elapsed_sec?: number; errors?: number; last?: string }

export interface Orb2StudyRow {
  id: number;
  name: string;
  created_at: string;
  finished_at: string | null;
  status: "running" | "done" | "error" | "cancelled";
  stocks: number;
  progress: Orb2Progress | null;
  error: string | null;
  code_version: string;
}

export interface Orb2Brief { trades: number; win_rate: number | null; profit_factor: number | null; expectancy_r: number | null; net_pts: number | null }

export interface Orb2StockRow {
  symbol: string;
  ticker: string;
  name: string;
  status: "done" | "error";
  error?: string | null;
  suitability?: string;
  best_overall?: Orb2Setup | null;
  orb?: { verdict: string | null; opt: Orb2Brief; ver: Orb2Brief; wf_exp_r: number | null };
  breakout?: { verdict: string | null; opt: Orb2Brief; ver: Orb2Brief; wf_exp_r: number | null };
  reversal?: { verdict: string | null; opt: Orb2Brief; ver: Orb2Brief; wf_exp_r: number | null };
  combined?: { verdict: string | null; opt: Orb2Brief; ver: Orb2Brief; wf_exp_r: number | null };
}

export interface Orb2Study extends Omit<Orb2StudyRow, "stocks"> {
  symbols: string[];
  settings: Record<string, unknown>;
  stocks: Orb2StockRow[];
}

/** Trading session of a symbol (marketdata/sessions.py): NSE 09:15-15:30, MCX 09:00-23:30/23:55. */
export interface Orb2Session { name: "NSE" | "MCX"; start: string; bars: number; square_off: string; square_off_index: number; close: string }

export interface Orb2Meta {
  stocks: {
    symbol: string; ticker: string; name: string; first: string | null; last: string | null;
    category?: string | null; exchange?: string | null; point_value?: number | null; // Rs per point, 1 lot (commodities)
  }[];
  universes: Record<string, string[]>;
  settings: { verify_months: number; wf_folds: number; risk_amount: number; min_trades: Record<string, number>; [k: string]: unknown };
  busy: number | null;
}

type PeriodPair = { optimisation: Orb2Metrics; verification: Orb2Metrics };

export interface Orb2SetupReport extends Partial<PeriodPair> {
  status: string; // "ok" or why it is missing
  config?: Record<string, number> | null;
  parameters?: [string, string][];
  tested_combinations?: number;
  stages?: { stage: number; combinations: number; name?: string; top: { config: Record<string, number>; score: number; trades: number; exp_r: number; pf: number; net_pts: number }[] }[];
  regimes?: { optimisation: Partial<Record<Orb2Regime, Orb2Metrics>>; verification: Partial<Record<Orb2Regime, Orb2Metrics>> };
  by_entry_time?: { optimisation: Orb2EntryTimeRow[]; verification: Orb2EntryTimeRow[] };   // ORB studies run after this was added
  trigger_test?: { optimisation: Orb2TriggerTestRow[]; verification: Orb2TriggerTestRow[] };
  /** automatic entry cut-off: entries from `time` on lost money in the optimisation period (null = no cut-off) */
  cutoff?: { time: string; trades: number; r: number; pts: number; of_trades: number; hour_trades?: number; hour_r?: number } | null;
  regime_filter?: PeriodPair & { allowed: Orb2Regime[]; rule: string };
  walk_forward?: { combined_test_windows: Orb2Metrics; folds: (Orb2Metrics & { fold: number; same_as_final?: boolean })[] };
  // breakout vs reversal trades inside the strategy ("orb"; older "combined" too)
  by_setup?: Record<string, PeriodPair>;
  // older "combined" only
  parts?: string[];
  rules?: string;
}

export interface Orb2Robustness {
  verdict: string;
  expectancy_r?: [number | null, number | null];
  profit_factor?: [number | null, number | null];
  win_rate?: [number | null, number | null];
  dd_r_per_trade?: [number | null, number | null];
  expectancy_retained?: number | null;
  profitable_in_verification?: boolean;
  verification_range_above_zero?: boolean;
  verification_trades?: number;
  walk_forward_positive?: boolean | null;
  regime_dependence?: { best_regime: string | null; share_of_profit: number | null };
  regime_filter_helps?: boolean;
}

export interface Orb2Report {
  symbol: string;
  status: "done" | "error";
  error?: string;
  runtime_sec?: number;
  data: {
    first: string; last: string; sessions: number; verify_start: string;
    optimisation_sessions: number; verification_sessions: number;
    folds: { train_end: string; test: [string, string] }[];
    median_atr_pts: number; median_atr_pct?: number | null; avg_price: number;
    session?: Orb2Session; point_value?: number | null;
  };
  settings: Record<string, unknown> & { risk_amount: number };
  setups: Partial<Record<Orb2Setup, Orb2SetupReport>>;
  baseline: { note: string; v1_defaults?: PeriodPair & { params: Record<string, unknown> }; v1_nifty50_best?: PeriodPair & { params: Record<string, unknown> } };
  robustness: Partial<Record<Orb2Setup, Orb2Robustness>>;
  recommendation: Record<string, string | string[] | null>;
}

export interface Orb2Trade {
  day: string;
  period: Orb2Period;
  side: number; // 1 long, -1 short
  entry_time: string;
  exit_time: string;
  entry: number;
  stop: number | null;
  target: number | null;
  exit: number;
  reason: "stop" | "target" | "time" | "eod" | "reverse";
  partial: boolean;
  pts: number;
  r: number;
  mfe: number | null;
  mae: number | null;
  regime: Orb2Regime | null;
  source: string;
  contract?: string | null; // commodities: the futures contract traded that day
}

export interface Orb2Trades {
  total: number;
  rows: Orb2Trade[];
  equity: [string, number, number, number, Orb2Period][]; // day, points that day, cumulative points, trades, period
}

// ORB Lab "Backtest my settings" (marketdata/backtest/orb2/manual.py)

export type Orb2ManualSetup = "orb";
export type Orb2ParamValue = number | string; // numbers, or "HH:MM" for time fields

export interface Orb2ManualField {
  key: string;
  label: string;
  help: string;
  kind: "int" | "float" | "choice" | "time";
  min: number | string | null; // "HH:MM" for time fields
  max: number | string | null;
  step: number | null;
  options: { value: number; label: string }[] | null;
  /** Only applies when every rule holds: {other_key: [allowed values]} or {other_key: "positive"}. */
  show: Record<string, number[] | "positive"> | null;
  /** A unit, or a unit that depends on another field's value: {field: {"value": "unit"}}. */
  unit: string | Record<string, Record<string, string>> | null;
}

export type Orb2ManualSchema = Record<Orb2ManualSetup, {
  groups: { group: string; fields: Orb2ManualField[] }[];
  defaults: Record<string, Orb2ParamValue>;
}> & { session: Orb2Session };

/** setup: "breakout" or "reversal" (which kind of trade inside the strategy); kind: "breakout" / "consolidation break" (older runs: the old reversal triggers). */
type Orb2Slice = { trades: number; win_rate?: number | null; profit_factor?: number | null; expectancy_r?: number | null; net_pts?: number | null };
export type Orb2TradeKind = "all" | "breakout" | "reversal";
export interface Orb2EntryTimeRow extends Orb2Slice { from: string; to: string; reversals: number; by_type?: Record<"breakout" | "reversal", Orb2Slice> }
/** One entry-time row for a trade-kind filter ("all" = the row itself). */
export const entryRowFor = (r: Orb2EntryTimeRow | undefined, kind: Orb2TradeKind): Orb2Slice | undefined =>
  !r ? undefined : kind === "all" ? r : r.by_type?.[kind];
/** The same settings with each consolidation length; `trigger` = candles in the consolidation box. */
export interface Orb2TriggerTestRow { trigger: number; label: string; yours: boolean; reversal: Orb2Slice; all: Orb2Slice }
export interface Orb2ManualTrade extends Omit<Orb2Trade, "period" | "source"> {
  setup: string; kind?: string | null;
  break_time?: string | null;   // reversal trades: the breakout they reverse (chart)
  cons_time?: string | null;    // reversal trades: first candle of the consolidation box
  box_high?: number | null;
  box_low?: number | null;
}

export interface Orb2ManualResult {
  symbol: string;
  data: {
    first: string; last: string; sessions: number; tradable_sessions: number; available: [string, string];
    median_atr_pts: number | null; median_atr_pct?: number | null; avg_price: number;
    session?: Orb2Session; point_value?: number | null;
  };
  risk_amount: number;
  runtime_sec: number;
  results: Partial<Record<Orb2Setup, {
    summary: Orb2Metrics;
    regimes: Partial<Record<Orb2Regime, Orb2Metrics>>;
    months: { month: string; trades: number; win_rate: number | null; net_pts: number | null; net_r: number | null; profit_factor: number | null; expectancy_r: number | null }[];
    equity: [string, number, number, number][]; // day, points that day, cumulative points, trades
    trades: Orb2ManualTrade[];
    rules?: [string, string][];
    config?: Record<string, Orb2ParamValue>;
    money?: Partial<Record<SectorPeriod, SectorMoney>>; // sector studies: return %, Rs, after costs
    by_setup?: Record<string, Orb2Metrics>;              // breakout vs reversal trades inside the strategy
    by_entry_time?: Orb2EntryTimeRow[];                  // trades by clock hour of entry
    trigger_test?: Orb2TriggerTestRow[];                 // the same settings with each consolidation length
  }>>;
  cost_pct?: number;                     // round-trip costs taken off every trade (sector studies)
  capital?: number | null;               // Rs per trade (sector studies)
  verify_start?: string;
  primary?: string;
}

// ------------------------------------------------------------------ sector studies (ORB Lab "Sector lab")

export interface Sector { id: number; name: string; symbols: string[]; created_at: string; updated_at: string }
export interface CostSettings { capital: number; brokerage_per_order: number; brokerage_pct: number; slippage_pct: number }
export interface CostBreakdown { exchange: string; items: Record<string, number>; round_trip_pct: number; round_trip_rs: number; capital: number }
export interface CostPreview { settings: CostSettings; NSE: CostBreakdown; MCX: CostBreakdown; defaults: CostSettings }
export type SectorPeriod = "full" | "optimisation" | "verification";
/** One stock run with one configuration, every trade sized to the same capital, after costs. */
export interface SectorMoney {
  trades: number; win_rate?: number; roi_pct?: number; net_profit?: number; avg_ret_pct?: number; avg_profit?: number;
  profit_factor?: number; max_dd_pct?: number; max_dd_rs?: number; rr?: number | null; expectancy_r?: number; ret_dd?: number | null;
}
export interface SectorPeriodSummary {
  profitable: number; unprofitable: number; too_few_trades: number;
  avg_roi_pct: number | null; median_roi_pct: number | null; roi_std_pct: number | null;
  avg_win_rate: number | null; avg_profit_factor: number | null; avg_trades: number | null;
  worst_dd_pct: number | null; median_ret_dd: number | null; total_net_profit: number;
}
export interface SectorRankRow extends Record<SectorPeriod, SectorPeriodSummary> {
  rank: number; primary: string; setup: Orb2Setup; validation_stocks: number; evaluated: number;
  in_sample: SectorMoney | null; own_verification: SectorMoney | null;
  profitable_share: number; verification_profitable_share: number; rating: "Strong" | "Good" | "Moderate" | "Weak"; score: number | null;
}
export interface SectorDates { start: string; end: string; verify_start: string; per_stock?: Record<string, [string, string]> }
export interface SectorStudyRow {
  id: number; sector: string; sector_id: number | null; created_at: string; finished_at: string | null; status: string;
  symbols: string[]; progress: Orb2Progress; error: string | null; dates: SectorDates; cost_pct: number | null; ranked: boolean;
}
export type SectorCell = Partial<Record<SectorPeriod, SectorMoney>> & { error?: string };
export interface SectorStudy extends Omit<SectorStudyRow, "cost_pct" | "ranked"> {
  costs: CostSettings & { breakdown: CostBreakdown };
  ranking: SectorRankRow[] | null; ranking_partial?: boolean;
  tickers: Record<string, string>;
  results: Record<string, { configs: Record<string, Record<string, number>>; validation: Partial<Record<Orb2Setup, Record<string, SectorCell>>> }>;
  primaries: Record<string, { status: string; error: string | null; parameters: Record<string, [string, string][] | null> }>;
  rules: { min_trades: number; ratings: { name: string; profitable_share: number; verification_share: number; median_positive: boolean }[] };
  settings: { verify_months?: number };
  code_version: string | null;
}

// ------------------------------------------------------------------ fetch

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(path, {
    ...init,
    cache: "no-store",
    headers: { "Content-Type": "application/json", "X-Requested-With": "marketdata-ui", ...(init.headers || {}) },
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.error || `${res.status} ${res.statusText}`);
  return body as T;
}

export const post = <T,>(path: string, body: unknown = {}) => api<T>(path, { method: "POST", body: JSON.stringify(body) });
export const put = <T,>(path: string, body: unknown = {}) => api<T>(path, { method: "PUT", body: JSON.stringify(body) });
export const del = <T,>(path: string) => api<T>(path, { method: "DELETE" });

/** Poll a GET endpoint. Pauses while the tab is hidden. Pass null to disable. */
export function usePoll<T>(path: string | null, intervalMs: number) {
  const [data, setData] = useState<T>();
  const [error, setError] = useState<string>();
  const seq = useRef(0);

  const load = useCallback(async () => {
    if (!path) return;
    const id = ++seq.current;
    try {
      const d = await api<T>(path);
      if (id === seq.current) {
        setData(d);
        setError(undefined);
      }
    } catch (e) {
      if (id === seq.current) setError((e as Error).message);
    }
  }, [path]);

  useEffect(() => {
    if (!path) return;
    load();
    const t = setInterval(() => {
      if (document.visibilityState === "visible") load();
    }, intervalMs);
    return () => clearInterval(t);
  }, [path, intervalMs, load]);

  return { data, error, reload: load };
}
