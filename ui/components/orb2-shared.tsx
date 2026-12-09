"use client";

// Shared by the ORB Lab page and its "Backtest my settings" panel: labels, number formats and the metrics table.

import { num, int } from "@/lib/format";
import type { Orb2Metrics, Orb2Setup } from "@/lib/api";

export const SETUPS: Orb2Setup[] = ["breakout", "reversal", "combined"];
export const SETUP_LABEL: Record<Orb2Setup, string> = { breakout: "Breakout", reversal: "Reversal", combined: "Combined" };
export const REGIME_LABEL: Record<string, string> = { trending: "Trending", sideways: "Sideways", high_vol: "High volatility" };

export const missing = (v: unknown) => v === null || v === undefined || Number.isNaN(Number(v));
export const signed = (v: number | null | undefined, d = 2) =>
  missing(v) ? "–" : `${Number(v) > 0 ? "+" : ""}${new Intl.NumberFormat("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d }).format(Number(v))}`;
export const toneOf = (v: number | null | undefined) => (missing(v) || !v ? "" : Number(v) > 0 ? "up" : "down");
export const pf = (v: number | null | undefined) => (!missing(v) && Number(v) >= 99 ? "∞" : num(v)); // 99 = no losing trades
export const pctv = (v: number | null | undefined) => (missing(v) ? "–" : `${num(v)}%`);
export const share = (v: number | null | undefined) => (missing(v) ? "–" : `${Math.round(Number(v) * 100)}%`);
export const yesNo = (v: boolean | null | undefined) => (v === null || v === undefined ? "–" : v ? "yes" : "no");
export const shortTicker = (s: string) => s.replace(/^NSE:/, "").replace(/-EQ$/, "");

/** Bar index (0 = 09:15) -> HH:MM. */
export const barTime = (i: number) => {
  const m = 9 * 60 + 15 + Math.round(i);
  return `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
};

// metric rows for the optimisation / verification comparison
export const ROWS: [string, (m: Orb2Metrics, risk: number) => string, ((m: Orb2Metrics) => number | null | undefined)?][] = [
  ["Trades", (m) => int(m.trades)],
  ["Win rate", (m) => pctv(m.win_rate)],
  ["Net points", (m) => signed(m.net_pts), (m) => m.net_pts],
  ["Average points / trade", (m) => signed(m.avg_pts, 3), (m) => m.avg_pts],
  ["Average win / loss (pts)", (m) => `${signed(m.avg_win_pts)} / ${signed(m.avg_loss_pts)}`],
  ["Payoff (avg win ÷ avg loss)", (m) => num(m.payoff)],
  ["Profit factor", (m) => pf(m.profit_factor)],
  ["Expectancy (R / trade)", (m) => signed(m.expectancy_r, 3), (m) => m.expectancy_r],
  ["Expectancy 90% range", (m) => (m.expectancy_r_90 && !missing(m.expectancy_r_90[0]) ? `${signed(m.expectancy_r_90[0])} … ${signed(m.expectancy_r_90[1])}` : "–")],
  ["Net R", (m) => signed(m.net_r), (m) => m.net_r],
  ["Max drawdown", (m) => `${num(m.max_dd_pts)} pts · ${num(m.max_dd_r)} R`],
  ["Longest win / loss streak", (m) => `${m.max_win_streak ?? "–"} / ${m.max_loss_streak ?? "–"}`],
  ["Target hit / stopped out", (m) => `${pctv(m.target_rate)} / ${pctv(m.stop_rate)}`],
  ["Exits stop · target · time · close", (m) => (m.exits ? `${m.exits.stop} · ${m.exits.target} · ${m.exits.time} · ${m.exits.eod}` : "–")],
  ["Avg favourable / adverse move", (m) => `${signed(m.avg_mfe_pts)} / ${signed(m.avg_mae_pts)}`],
  ["Average risk (entry→stop)", (m) => (missing(m.avg_risk_pts) ? "–" : `${num(m.avg_risk_pts)} pts`)],
  ["Top 3 trades share of profit", (m) => share(m.top3_share)],
  ["₹ at fixed risk per trade", (m, risk) => (missing(m.net_r) ? "–" : `${signed(Number(m.net_r) * risk, 0)} ₹`), (m) => m.net_r],
  ["Half-Kelly risk per trade", (m) => (missing(m.kelly_half_pct) ? "–" : `${num(m.kelly_half_pct)}% of capital`)],
];

export function MetricsTable({ cols, risk }: { cols: { label: string; m?: Orb2Metrics; muted?: boolean }[]; risk: number }) {
  return (
    <div className="table-wrap">
      <table>
        <thead><tr><th></th>{cols.map((c) => <th key={c.label} className={`num ${c.muted ? "muted" : ""}`}>{c.label}</th>)}</tr></thead>
        <tbody>
          {ROWS.map(([label, f, tone]) => (
            <tr key={label}>
              <td>{label}</td>
              {cols.map((c) => (
                <td key={c.label} className={`num ${c.muted ? "muted" : ""} ${c.m && tone && c.m.trades ? toneOf(tone(c.m)) : ""}`}>
                  {c.m && c.m.trades ? f(c.m, risk) : label === "Trades" ? "0" : "–"}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

