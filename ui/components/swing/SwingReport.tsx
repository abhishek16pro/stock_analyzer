"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import { int, num } from "@/lib/format";
import { REGIME_LABEL, type KeyRow, type SwingReport as Report, type SwingTrade, verdictTone } from "@/lib/swing";
import { DrawdownChart, GrowthChart } from "./SwingCharts";

const sgn = (v: number | null | undefined, d = 2) =>
  v === null || v === undefined || Number.isNaN(Number(v)) ? "–" : `${Number(v) > 0 ? "+" : ""}${Number(v).toFixed(d)}`;
const tone = (v: number | null | undefined) => (v === null || v === undefined || !v ? "" : v > 0 ? "up" : "down");
const tick = (s: string) => s.replace(/^NSE:/, "").replace(/-EQ$/, "");
const BENCH_LABEL: Record<string, string> = {
  nifty50: "NIFTY 50", nifty500: "NIFTY 500", universe_ew: "F&O equal weight", momentum_top10: "Momentum top 10",
  regime_ew: "Regime-timed equal weight", cash: "Cash 6.5%",
};

function Kpi({ l, v, t, title }: { l: string; v: string; t?: string; title?: string }) {
  return <div className="k" title={title}><div className="l">{l}</div><div className={`v ${t || ""}`}>{v}</div></div>;
}

function KeyTable({ rows, keyName, label, fmt = (k) => String(k), limit }: {
  rows: KeyRow[]; keyName: string; label: string; fmt?: (k: string | number | null) => string; limit?: number;
}) {
  const shown = limit ? rows.slice(0, limit) : rows;
  return (
    <div className="table-wrap"><table>
      <thead><tr><th>{label}</th><th className="num">Trades</th><th className="num">Win %</th><th className="num">Avg net bps</th>
        <th className="num">Gross ₹</th><th className="num">Costs ₹</th><th className="num">Net ₹</th><th className="num">Avg spread %</th><th className="num">Share of net</th></tr></thead>
      <tbody>{shown.map((r) => (
        <tr key={String(r[keyName])}>
          <td className="ticker">{fmt(r[keyName])}</td><td className="num">{int(r.trades)}</td><td className="num">{num(r.win_rate)}</td>
          <td className={`num ${tone(r.avg_net_bps)}`}>{sgn(r.avg_net_bps, 1)}</td><td className="num">{int(r.gross_rs)}</td>
          <td className="num">{int(r.cost_rs)}</td><td className={`num ${tone(r.net_rs)}`}>{int(r.net_rs)}</td>
          <td className="num">{num(r.avg_spread_pct)}</td><td className="num">{num(r.contribution_pct)}%</td>
        </tr>))}</tbody>
    </table></div>
  );
}

export default function SwingReport({ expId, rep, period }: { expId: string; rep: Report; period: "research" | "holdout" }) {
  const [stocksAll, setStocksAll] = useState(false);
  const [trades, setTrades] = useState<SwingTrade[] | null>(null);
  const [loading, setLoading] = useState(false);
  const t = rep.trades, p = rep.portfolio, d = rep.deflated_sharpe;
  const curves = rep.curves;
  const series: Record<string, number[]> = {};
  for (const k of ["strategy", "nifty50", "universe_ew", "momentum_top10", "cash"]) if (Array.isArray(curves[k])) series[k] = curves[k] as number[];
  const loadTrades = async () => {
    setLoading(true);
    try { setTrades((await api<{ rows: SwingTrade[] }>(`/api/swing/experiments/${expId}/trades?period=${period}`)).rows); }
    finally { setLoading(false); }
  };
  const benchKeys = Object.keys(rep.benchmarks);
  return (
    <>
      <div className="card">
        <h2>Verdict · {rep.period.start} → {rep.period.end} ({int(rep.period.sessions)} sessions{rep.period.holdout ? ", holdout" : ""})
          <span className="right"><span className={`pill ${verdictTone(rep.verdict)}`}>{rep.verdict}</span></span></h2>
        <div className="table-wrap"><table className="sl-crit">
          <thead><tr><th>Acceptance criterion</th><th className="num">Value</th><th className="num">Needed</th><th>Result</th></tr></thead>
          <tbody>{rep.criteria.map((c) => (
            <tr key={c.name}><td>{c.name}</td><td className="num">{c.value ?? "–"}</td><td className="num">{c.need}</td>
              <td><span className={`pill ${c.pass ? "ok" : "fail"}`}>{c.pass ? "✓ pass" : "✗ fail"}</span></td></tr>))}</tbody>
        </table></div>
        <ul className="sl-note">{rep.notes.map((n) => <li key={n}>{n}</li>)}</ul>
      </div>

      <div className="card">
        <h2>Headline (net of all costs at 1× estimate)</h2>
        <div className="sl-kpis">
          <Kpi l="Trades" v={int(t.trades)} />
          <Kpi l="Win rate" v={`${num(t.win_rate)}%`} />
          <Kpi l="Avg net / trade" v={`${sgn(t.avg_net_bps, 1)} bps`} t={tone(t.avg_net_bps)} title={`gross ${num(t.avg_gross_pct)}% − costs ${num(t.avg_cost_pct)}%`} />
          <Kpi l="Median net / trade" v={`${sgn(t.median_net_pct)}%`} t={tone(t.median_net_pct)} />
          <Kpi l="Profit factor" v={num(t.profit_factor)} />
          <Kpi l="t (day-clustered)" v={num(t.t_clustered)} title={`95% CI of the mean net %: ${t.ci95_net_pct?.map((x) => num(x)).join(" to ")}`} />
          <Kpi l="CAGR" v={`${sgn(p.cagr_pct)}%`} t={tone(p.cagr_pct)} />
          <Kpi l="Sharpe (all days)" v={num(p.sharpe)} />
          <Kpi l="Sortino" v={num(p.sortino)} />
          <Kpi l="Max drawdown" v={`${num(p.max_dd_pct)}%`} t="down" title={`₹${int(p.max_dd_rs)}; ${p.max_dd_peak} → ${p.max_dd_trough}`} />
          <Kpi l="Deflated Sharpe" v={num(d.dsr)} title={`${d.trials} experiments counted as trials`} />
          <Kpi l="Avg hold" v={`${num(t.avg_hold)} sessions`} />
        </div>
        <div className="sub">
          Avg favourable / adverse excursion {num(t.avg_mfe_pct)}% / {num(t.avg_mae_pct)}% · avg R {num(t.avg_r)} · {int(t.independent_days)} independent entry days ·
          invested {num(rep.exposure.days_invested_pct)}% of days, avg {num(rep.exposure.avg_positions)} positions, gross exposure {num(rep.exposure.avg_gross_pct)}% ·
          max DD lasted {int(p.max_dd_sessions)} sessions, recovered in {p.recovery_sessions ?? "not yet"} · trades big enough for 1 lot today: {num(rep.lot_feasibility_pct)}%
        </div>
      </div>

      <div className="card">
        <h2>Growth of ₹1 (log scale)</h2>
        <GrowthChart days={curves.days} series={series} />
        <h2 style={{ marginTop: 14 }}>Drawdown</h2>
        <DrawdownChart days={curves.days} dd={curves.drawdown} />
      </div>

      <div className="grid">
        <div className="card">
          <h2>Against benchmarks (same days)</h2>
          <div className="table-wrap"><table>
            <thead><tr><th></th><th className="num">CAGR</th><th className="num">Sharpe</th><th className="num">Max DD</th></tr></thead>
            <tbody>
              <tr><td className="ticker">Strategy</td><td className="num">{sgn(p.cagr_pct)}%</td><td className="num">{num(p.sharpe)}</td><td className="num">{num(p.max_dd_pct)}%</td></tr>
              {benchKeys.map((k) => { const b = rep.benchmarks[k]; return (
                <tr key={k}><td>{BENCH_LABEL[k] || k}</td><td className="num">{sgn(b.cagr_pct)}%</td><td className="num">{num(b.sharpe)}</td><td className="num">{num(b.max_dd_pct)}%</td></tr>); })}
            </tbody>
          </table></div>
        </div>
        <div className="card">
          <h2>Cost sensitivity</h2>
          <div className="table-wrap"><table>
            <thead><tr><th>Costs</th><th className="num">Trades</th><th className="num">Avg net bps</th><th className="num">PF</th><th className="num">CAGR</th><th className="num">Sharpe</th></tr></thead>
            <tbody>{rep.cost_sensitivity.map((c) => (
              <tr key={c.cost_mult}><td>{c.cost_mult}×{c.cost_mult === 1 ? " (primary)" : ""}</td><td className="num">{int(c.trades)}</td>
                <td className={`num ${tone(c.avg_net_bps)}`}>{sgn(c.avg_net_bps, 1)}</td><td className="num">{num(c.profit_factor)}</td>
                <td className="num">{sgn(c.cagr_pct)}%</td><td className="num">{num(c.sharpe)}</td></tr>))}</tbody>
          </table></div>
          <div className="sub">Example long round trip (₹5L, 0.03% half-spread, 10 sessions): {num(rep.cost_example.total_pct)}% of notional.</div>
        </div>
        <div className="card">
          <h2>Concentration</h2>
          <div className="sl-kpis">
            <Kpi l="Top 1% trades' share" v={`${num(rep.concentration.top1pct_trades_share)}%`} />
            <Kpi l="Top 10 stocks' share" v={`${num(rep.concentration.top10_stocks_share)}%`} />
            <Kpi l="Best day's share" v={`${num(rep.concentration.best_day_share)}%`} />
            <Kpi l="Profitable stocks" v={`${int(rep.concentration.profitable_stocks)} / ${int(rep.concentration.stocks_traded)}`} />
          </div>
        </div>
      </div>

      <div className="card">
        <h2>By calendar year</h2>
        <div className="table-wrap"><table>
          <thead><tr><th>Year</th><th className="num">Return</th><th className="num">NIFTY 50</th><th className="num">F&O EW</th><th className="num">Sharpe</th>
            <th className="num">Max DD</th><th className="num">Trades</th><th className="num">Win %</th><th className="num">Avg net bps</th></tr></thead>
          <tbody>{rep.by_year.map((y) => (
            <tr key={y.year}><td>{y.year}</td><td className={`num ${tone(y.return_pct)}`}>{sgn(y.return_pct)}%</td>
              <td className="num">{sgn(y.bench_nifty50)}%</td><td className="num">{sgn(y.bench_universe_ew)}%</td><td className="num">{num(y.sharpe)}</td>
              <td className="num">{num(y.max_dd_pct)}%</td><td className="num">{int(y.trades)}</td><td className="num">{num(y.win_rate)}</td>
              <td className={`num ${tone(y.avg_net_bps)}`}>{sgn(y.avg_net_bps, 1)}</td></tr>))}</tbody>
        </table></div>
        {rep.rolling_3y.length > 0 && <div className="sub">3-year windows: {rep.rolling_3y.map((w) => `${w.window}: ${sgn(w.cagr_pct, 1)}% (Sharpe ${num(w.sharpe)})`).join(" · ")}</div>}
      </div>

      <div className="grid">
        <div className="card"><h2>By market regime at signal</h2>
          <KeyTable rows={rep.by_regime} keyName="regime" label="Regime" fmt={(k) => REGIME_LABEL[String(k)] || String(k)} /></div>
        <div className="card"><h2>By setup</h2><KeyTable rows={rep.by_setup} keyName="setup" label="Setup" />
          <div className="sub">Exits: {Object.entries(t.exits || {}).map(([k, v]) => `${k} ${v}`).join(" · ")}</div></div>
      </div>

      <div className="card">
        <h2>By stock <span className="right"><button className="link" onClick={() => setStocksAll(!stocksAll)}>
          {stocksAll ? "show top 25" : `show all ${rep.by_stock.length}`}</button></span></h2>
        <KeyTable rows={rep.by_stock} keyName="symbol" label="Stock" fmt={(k) => tick(String(k))} limit={stocksAll ? undefined : 25} />
      </div>

      <div className="card">
        <h2>Trades <span className="right">{!trades && <button className="small" disabled={loading} onClick={loadTrades}>{loading ? "Loading…" : "Load trades"}</button>}</span></h2>
        {trades && (
          <div className="table-wrap" style={{ maxHeight: 520 }}><table>
            <thead><tr><th>Stock</th><th>Side</th><th>Setup</th><th>Entry day</th><th>Exit day</th><th>Expiry</th><th className="num">Entry</th>
              <th className="num">Exit</th><th className="num">Stop</th><th className="num">Qty</th><th>Exit reason</th><th className="num">Gross %</th>
              <th className="num">Cost %</th><th className="num">Net %</th><th className="num">Net ₹</th><th className="num">R</th><th>Regime</th></tr></thead>
            <tbody>{trades.map((r, i) => (
              <tr key={i}><td className="ticker">{tick(r.symbol)}</td><td>{r.side === 1 ? "long" : "short"}</td><td>{r.setup}</td>
                <td>{r.entry_day}</td><td>{r.exit_day}</td><td className="muted">{r.expiry}</td><td className="num">{num(r.entry)}</td>
                <td className="num">{num(r.exit)}</td><td className="num">{num(r.stop)}</td><td className="num">{int(r.qty)}</td><td>{r.reason}</td>
                <td className="num">{sgn(r.gross_pct)}</td><td className="num">{num(r.cost_pct)}</td><td className={`num ${tone(r.net_pct)}`}>{sgn(r.net_pct)}</td>
                <td className={`num ${tone(r.net_rs)}`}>{int(r.net_rs)}</td><td className="num">{num(r.r_mult)}</td>
                <td className="muted">{REGIME_LABEL[r.regime || ""] || r.regime}</td></tr>))}</tbody>
          </table></div>
        )}
      </div>
    </>
  );
}
