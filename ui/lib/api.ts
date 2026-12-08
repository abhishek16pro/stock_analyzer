"use client";

import { useCallback, useEffect, useRef, useState } from "react";

// ------------------------------------------------------------------ types (mirror marketdata/service/api.py)

export type Category = "equity" | "sme" | "etf" | "index" | "other";
export type BackfillStatus = "pending" | "running" | "done" | "error";

export interface Status {
  now: string;
  market: { open: boolean };
  login: { logged_in: boolean; name?: string | null; fy_id?: string | null; created_at?: string };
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

// ------------------------------------------------------------------ backtest (mirror marketdata/service/backtest_api.py)

export type ParamValue = string | number | boolean;
export type Params = Record<string, ParamValue>;

export interface Metrics {
  trades: number;
  days?: number;
  active_days?: number;
  win_rate: number | null;
  net_pnl: number | null;
  gross_win?: number | null;
  gross_loss?: number | null;
  profit_factor: number | null;
  avg_pnl: number | null;
  avg_pnl_pct: number | null;
  sum_pnl_pct?: number | null;
  avg_r: number | null;
  max_dd: number | null;
  return_pct: number | null;
  max_dd_pct: number | null;
  ret_dd: number | null;
  sharpe: number | null;
  trades_per_day?: number | null;
  symbols?: number;
  seconds?: number;
  stocks_profitable?: number;
  stocks?: number;
}

export interface BreakdownRow extends Metrics {
  key: string;
  avg_entry?: number | null;
}

export interface BacktestMeta {
  defaults: Params;
  options: Record<string, string[]>;
  presets: Record<string, Record<string, unknown[]>>;
  symbols: { symbol: string; ticker: string; name: string; bars: number; first: string; last: string }[];
  universes: Record<string, string[]>;
  coverage: { first: string | null; last: string | null };
  busy: { run?: number | null; sweep?: number | null };
}

export interface RunSummary {
  id: number;
  created_at: string;
  finished_at: string | null;
  name: string | null;
  status: "running" | "done" | "error";
  error: string | null;
  params: Params;
  symbols: number;
  start: string;
  end: string;
  metrics: Metrics | null;
}

export interface RunDetail extends Omit<RunSummary, "symbols"> {
  symbols: string[];
  breakdown: Record<"symbol" | "kind" | "side" | "reason" | "retested" | "month", BreakdownRow[]> | null;
  equity: [string, number, number, number][] | null; // date, day P&L, cumulative, trades
}

export interface Trade {
  seq: number;
  symbol: string;
  day: string;
  kind: "breakout" | "reversal";
  side: number;
  entry_ts: string;
  entry: number;
  stop: number;
  target: number | null;
  exit_ts: string;
  exit: number;
  reason: "target" | "stop" | "reversal" | "eod";
  retested: boolean;
  qty: number;
  pnl: number;
  pnl_pct: number;
  r_multiple: number;
  range_high: number;
  range_low: number;
}

export interface SweepSummary {
  id: number;
  created_at: string;
  finished_at: string | null;
  name: string | null;
  status: "running" | "done" | "error";
  error: string | null;
  symbols: number;
  start: string;
  end: string;
  split: string | null;
  total: number;
  done: number;
  combos: number;
}

export interface SweepResult {
  combo: number;
  params: Params;
  is: Metrics;
  oos: Metrics | Record<string, never>;
  all: Metrics;
  score: number | null;
}

export interface SweepDetail extends Omit<SweepSummary, "symbols" | "combos"> {
  base: Params;
  grid: Record<string, unknown[]>;
  symbols: string[];
  results: SweepResult[];
}

export const del = <T,>(path: string) => api<T>(path, { method: "DELETE" });
