// Types for the Options Lab (mirror marketdata/service/options_api.py and marketdata/options/*.py).

export interface OptJob {
  kind: string; target: string; started_at: string; finished_at?: string; duration_sec?: number;
  ok?: boolean; error?: string; result?: unknown; progress?: { n: number; total: number; msg: string };
}

export interface Summary {
  trades: number | null; win_rate: number | null; avg_ret_pct: number | null; t_clustered: number | null;
  profit_factor: number | null; net_rs: number | null; expectancy_rs?: number | null; avg_sessions?: number | null;
  max_dd_pct?: number | null; sharpe?: number | null; return_pct_per_year?: number | null;
}

export interface BoardRow {
  strategy: string; name: string; best: string | null; trials: number; t_needed?: number; verdict?: string;
  train?: Summary | null; validation?: Summary | null; test?: Summary | null; holdout?: Summary | null;
  walkforward?: { oos_trades: number; oos_avg_ret_pct: number | null; oos_t: number | null; positive_windows: number; n_windows: number } | null;
  entry?: Record<string, unknown>; exit?: Record<string, unknown>;
}

export interface OptOverview {
  options: { days: number; missing_days: number; first: string | null; last: string | null; rows: number };
  chain: { snapshots: number; last: string | null; spreads: { near_money_within_5pct: SpreadRow[] } | null };
  sectors: number; audit_at: string | null; experiments: number;
  periods: Record<string, [string, string | null]>;
  strategies: { key: string; name: string; defaults: Record<string, unknown>; search: Record<string, unknown[]> }[];
  common_search: Record<string, unknown[]>; common_defaults: Record<string, unknown>; sim_defaults: Record<string, unknown>;
  costs: { defaults: Record<string, unknown>; schedule: { stt_sell_pct: [string, number][]; exchange_pct: [string, number][]; sebi_pct: number; stamp_buy_pct: number; gst: number } };
  rules: { min_gain: number; min_trades: number; t_min: number };
  leaderboard: BoardRow[]; job: OptJob | null;
}

export interface SpreadRow { contracts_traded: string; quotes: number; median_spread_pct: number; p90_spread_pct: number; snapshots: number }

export interface Group { key: string; trades: number; net_rs: number; win_rate: number; avg_ret_pct: number }

export interface TradeStats {
  trades: number; wins?: number; losses?: number; win_rate?: number; gross_rs?: number; costs_rs?: number; net_rs?: number;
  profit_factor?: number | null; avg_win_rs?: number | null; avg_loss_rs?: number | null; payoff?: number | null;
  expectancy_rs?: number; avg_ret_pct?: number; median_ret_pct?: number; t_clustered?: number | null;
  ci90_ret_pct?: [number, number] | null; max_consec_losses?: number; avg_sessions?: number; avg_und_ret_pct?: number | null;
  und_up_option_lost_pct?: number | null; avg_iv?: number | null; avg_delta?: number | null;
}

export interface PeriodReport {
  period: { name: string; start: string; end: string };
  trades: TradeStats;
  portfolio: { sessions?: number; net_rs?: number; return_pct_per_year?: number; sharpe?: number | null; sortino?: number | null;
               max_dd_rs?: number; max_dd_pct?: number; calmar?: number | null; years?: number };
  funnel: Record<string, number> | null;
  monthly: Group[]; monthly_positive_pct: number | null; yearly: Group[]; by_sector: Group[]; by_regime: Group[];
  by_exit: Group[]; by_contract_month: Group[]; stock_halves: Group[];
  stocks: { count: number; profitable: number; top: Group[]; bottom: Group[]; top5_share_of_profit_pct: number | null; net_without_top5_rs: number };
  equity: [string, number][];
}

export interface ExpRow {
  id: string; created_at: string; strategy: string; kind: string; parent_id: string | null; change: string | null;
  decision: string | null; reason: string | null; status: string; score: { train: number; validation: number } | null;
  train: Partial<TradeStats>; validation: Partial<TradeStats>; test_scored: boolean; holdout_scored: boolean; error: string | null;
}

export interface ExpDetail {
  id: string; created_at: string; strategy: string; kind: string; parent_id: string | null; change: string | null;
  spec: { strategy: string; params: Record<string, unknown>; common: Record<string, unknown>; sim: Record<string, unknown>;
          costs: Record<string, unknown>; periods: Record<string, [string, string | null]> };
  spec_hash: string; code_version: string; status: string; error: string | null; decision: string | null; reason: string | null;
  results: { train: PeriodReport; validation: PeriodReport; score: { train: number; validation: number };
             slippage_sensitivity?: Record<string, Record<string, number | null>> } | null;
  test_report: PeriodReport | null; test_at: string | null; holdout_report: PeriodReport | null; holdout_at: string | null;
  walkforward: WalkForward | null; diagnosis: string[]; trials: number; t_needed: number; verdict: string;
}

export interface WalkForward {
  windows: { train: string; test: string; chosen: string; train_t: number; oos_trades: number; oos_net_rs: number; oos_avg_ret_pct: number | null }[];
  oos_trades: number; oos_net_rs: number; oos_avg_ret_pct: number | null; oos_t: number | null; oos_ci90: [number, number] | null;
  positive_windows: number; n_windows: number; distinct_choices: number; candidates: string[]; computed_at: string;
}

export interface OptTrade {
  symbol: string; signal_day: string; entry_day: string; exit_day: string; expiry: string; strike: number; opt_type: string;
  lots: number; lot_size: number; entry_px: number; exit_px: number; gross_rs: number; cost_rs: number; net_rs: number;
  ret_pct: number; und_ret_pct: number | null; sessions: number; reason: string; regime: string | null; sector: string | null;
}

export const STRATEGY_LETTER: Record<string, string> = { breakout: "A", retest: "B", ema_pullback: "C", rel_strength: "D", squeeze: "E" };

export const verdictTone = (v?: string | null) =>
  !v ? "" : v.startsWith("CANDIDATE") ? "ok" : v.startsWith("WEAK") || v.startsWith("INSUFF") ? "warn" : v === "—" ? "" : "fail";

export const decisionTone = (d?: string | null) =>
  d === "accepted" || d === "final" ? "ok" : d === "baseline" ? "add" : d === "rejected" ? "" : "";

export const sgn = (v: number | null | undefined, d = 2) =>
  v === null || v === undefined || Number.isNaN(Number(v)) ? "–" : `${Number(v) > 0 ? "+" : ""}${Number(v).toFixed(d)}`;

export const tick = (s: string) => s.replace(/^NSE:/, "").replace(/-(EQ|INDEX)$/, "");

export const fmtVal = (v: unknown) =>
  v === null || v === undefined || v === false ? "off" : v === true ? "on" : Array.isArray(v) ? v.join("/") : String(v);
