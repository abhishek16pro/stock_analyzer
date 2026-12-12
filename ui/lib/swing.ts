// Types for /api/swing/* (mirror marketdata/service/swing_api.py and marketdata/swing/registry.py)

export interface SwingJob {
  kind: string; target: string; started_at: string;
  ok?: boolean; error?: string; result?: unknown; finished_at?: string; duration_sec?: number;
}

export interface SwingQualitySummary {
  status: "ok" | "warn" | "fail";
  generated_at: string;
  calendar: { first: string; last: string; sessions: number };
  stocks_with_data: number;
  warn_count: number;
  fail: string[];
  bad_ohlc_share_pct: number;
  stocks_by_start_year: Record<string, number>;
}

export interface SwingQuality extends SwingQualitySummary {
  stocks_total: number;
  candles: number;
  survivorship: string;
  adjustment: string;
  stocks: { symbol: string; first?: string; last?: string; rows: number; missing?: number; zero_volume?: number;
            bad_ohlc?: number; jumps?: { day: string; pct: number }[]; status: string; notes: string[] }[];
  indices: { symbol: string; name: string; first: string | null; last: string | null; rows: number }[];
}

export interface CostExample { buy_pct: number; sell_pct: number; carry_10_sessions_pct: number; total_pct: number; notional: number; half_spread_pct: number }

export interface SwingOverview {
  universe: number;
  daily: { stocks: number; first: string | null; last: string | null };
  quality: SwingQualitySummary | null;
  periods: { research_start: string; holdout_start: string };
  criteria: Record<string, number | string[]>;
  templates: { key: string; name: string; hypothesis: string }[];
  costs: Record<"futures" | "cash", CostExample>;
  job: SwingJob | null;
}

export interface SwingSummary {
  trades: number; win_rate: number | null; avg_net_bps: number | null; profit_factor: number | null;
  t_clustered: number | null; cagr_pct: number | null; sharpe: number | null; max_dd_pct: number | null;
  dsr: number | null; verdict: string; criteria_passed: number; criteria_total: number;
  period: { start: string; end: string; sessions: number; holdout: boolean };
}

export interface SwingRow {
  id: string; created_at: string; name: string; hypothesis: string;
  status: "registered" | "running" | "done" | "error";
  summary: SwingSummary | null; error: string | null;
  holdout_at: string | null; holdout_verdict: string | null; ranker: string; vehicle: string;
}

export interface SeriesStats {
  total_return_pct?: number; cagr_pct?: number; vol_pct?: number; sharpe?: number; sortino?: number;
  max_dd_pct?: number; max_dd_sessions?: number; recovery_sessions?: number | null;
  longest_underwater_sessions?: number; max_dd_rs?: number; max_dd_peak?: string; max_dd_trough?: string; days?: number;
}

export interface GroupStats { trades: number; win_rate: number | null; avg_net_bps: number | null; net_rs: number | null }

export interface TradeStats {
  trades: number; wins?: number; losses?: number; win_rate?: number; avg_gross_pct?: number; avg_cost_pct?: number;
  avg_net_pct?: number; avg_net_bps?: number; median_net_pct?: number; profit_factor?: number; avg_hold?: number;
  avg_mfe_pct?: number; avg_mae_pct?: number; avg_r?: number; t_clustered?: number; ci95_net_pct?: [number, number];
  independent_days?: number; net_rs?: number; gross_rs?: number; cost_rs?: number;
  exits?: Record<string, number>; setups?: Record<string, GroupStats>; sides?: Record<string, GroupStats>;
}

export interface KeyRow {
  [key: string]: string | number | null;
  trades: number; win_rate: number | null; avg_net_bps: number | null; gross_rs: number | null; cost_rs: number | null;
  net_rs: number | null; avg_spread_pct: number | null; contribution_pct: number | null;
}

export interface SwingReport {
  period: { start: string; end: string; sessions: number; holdout: boolean };
  trades: TradeStats;
  portfolio: SeriesStats;
  deflated_sharpe: { dsr: number | null; sr_daily: number | null; sr_threshold_daily: number | null; trials: number; skew: number | null; kurtosis: number | null };
  exposure: { avg_gross_pct: number; avg_positions: number; days_invested_pct: number };
  counts: Record<string, number>;
  benchmarks: Record<string, SeriesStats>;
  by_year: ({ year: number; return_pct: number | null; sharpe: number | null; max_dd_pct: number | null; trades: number;
              win_rate: number | null; avg_net_bps: number | null } & Record<string, number | null>)[];
  rolling_3y: { window: string; cagr_pct: number | null; sharpe: number | null; max_dd_pct: number | null }[];
  concentration: { total_net_rs?: number; top1pct_trades_share?: number | null; top10_stocks_share?: number | null;
                   best_day_share?: number | null; profitable_stocks?: number; stocks_traded?: number };
  by_regime: KeyRow[]; by_setup: KeyRow[]; by_stock: KeyRow[];
  cost_sensitivity: { cost_mult: number; trades: number; avg_net_bps: number | null; profit_factor: number | null;
                      cagr_pct: number | null; sharpe: number | null; max_dd_pct: number | null }[];
  cost_example: CostExample;
  lot_feasibility_pct: number | null;
  curves: { days: string[]; strategy: number[]; drawdown: number[] } & Record<string, number[] | string[]>;
  notes: string[];
  criteria: { name: string; pass: boolean; value: number | string | null; need: string }[];
  verdict: string;
  data_quality?: { status: string; generated_at: string };
}

export interface SwingDetail {
  id: string; created_at: string; name: string; hypothesis: string;
  spec: Record<string, unknown> & { periods: { research_start: string; holdout_start: string } };
  spec_hash: string; code_version: string; status: SwingRow["status"]; error: string | null;
  summary: SwingSummary | null; report: SwingReport | null; holdout_report: SwingReport | null; holdout_at: string | null;
}

export interface SwingTrade {
  symbol: string; side: number; setup: string; signal_day: string; entry_day: string; exit_day: string; expiry: string;
  entry: number; exit: number; stop: number; qty: number; reason: string; gross_pct: number; cost_pct: number;
  net_pct: number; net_rs: number; r_mult: number; mfe_pct: number | null; mae_pct: number | null; regime: string | null;
}

export interface SwingSignal {
  symbol: string; side: string; setup: string; score: number | null; close: number; atr14: number;
  stop_if_filled_at_close: number; stop_distance: number; qty: number; lot_size: number | null; lots: number | null;
  expiry: string | null; trend_q90: number; rs_126: number; dist_52wh_pct: number; rel_vol: number;
}

export interface SwingSignals {
  experiment: string; signal_day: string; regime: string; breadth50_pct: number; capital: number;
  max_positions: number; candidates: number; top: SwingSignal[]; universe: number;
}

export const REGIME_LABEL: Record<string, string> = {
  strong_bull: "Strong bull", weak_bull: "Weak bull", sideways: "Sideways", weak_bear: "Weak bear", strong_bear: "Strong bear",
};

export const verdictTone = (v?: string | null) =>
  !v ? "" : v === "PROMISING" || v === "HOLDOUT PASSED" ? "ok" : v === "INSUFFICIENT EVIDENCE" ? "warn" : "fail";
