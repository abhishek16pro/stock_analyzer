"use client";

import { useEffect, useState } from "react";
import { api, post, usePoll } from "@/lib/api";
import { int, num, ymdhm } from "@/lib/format";
import { type ExpDetail, type Group, type OptTrade, type PeriodReport, decisionTone, fmtVal, sgn, tick, verdictTone } from "@/lib/options";
import { EquityChart } from "@/components/Charts";
import { useToast } from "@/components/Toast";

type Period = "train" | "validation" | "test" | "holdout";
const tone = (v: number | null | undefined) => (v === null || v === undefined || !v ? "" : v > 0 ? "up" : "down");

function Kpi({ l, v, t, title }: { l: string; v: string; t?: string; title?: string }) {
  return <div className="k" title={title}><div className="l">{l}</div><div className={`v ${t || ""}`}>{v}</div></div>;
}

function GroupTable({ rows, label, fmt = (k) => k, limit }: { rows: Group[]; label: string; fmt?: (k: string) => string; limit?: number }) {
  return (
    <div className="table-wrap"><table>
      <thead><tr><th>{label}</th><th className="num">Trades</th><th className="num">Win %</th><th className="num">Avg net %</th><th className="num">Net ₹</th></tr></thead>
      <tbody>{(limit ? rows.slice(0, limit) : rows).map((r) => (
        <tr key={r.key}><td className="ticker">{fmt(r.key)}</td><td className="num">{int(r.trades)}</td><td className="num">{num(r.win_rate)}</td>
          <td className={`num ${tone(r.avg_ret_pct)}`}>{sgn(r.avg_ret_pct)}</td><td className={`num ${tone(r.net_rs)}`}>{int(r.net_rs)}</td></tr>))}
        {!rows.length && <tr><td colSpan={5} className="empty">–</td></tr>}</tbody>
    </table></div>
  );
}

const FUNNEL_LABEL: Record<string, string> = {
  signals: "Signals", same_stock_open: "Stock already held", no_slot: "No free slot", no_option_data: "No option data",
  no_expiry: "No expiry with enough sessions", no_strike: "Strike not listed", illiquid: "Contract illiquid on signal day",
  no_fill: "No trade at next open", too_expensive: "One lot too expensive", traded: "Traded",
};

function Report({ rep, expId, period }: { rep: PeriodReport; expId: string; period: Period }) {
  const t = rep.trades, p = rep.portfolio;
  const [trades, setTrades] = useState<OptTrade[] | null>(null);
  useEffect(() => setTrades(null), [expId, period]);
  const load = async () => setTrades((await api<{ rows: OptTrade[] }>(`/api/options/experiments/${expId}/trades?period=${period}`)).rows);
  if (!t.trades) return <div className="card"><div className="empty">No trades in this period.</div></div>;
  return (
    <>
      <div className="card">
        <h2>{rep.period.name} · {rep.period.start} → {rep.period.end} <span className="right muted">net of charges and the spread model</span></h2>
        <div className="sl-kpis">
          <Kpi l="Trades" v={int(t.trades)} title={`${t.wins} wins / ${t.losses} losses`} />
          <Kpi l="Win rate" v={`${num(t.win_rate)}%`} />
          <Kpi l="Avg net / trade" v={`${sgn(t.avg_ret_pct)}%`} t={tone(t.avg_ret_pct)} title={`90% CI ${t.ci90_ret_pct?.join(" to ") ?? "–"} · median ${sgn(t.median_ret_pct)}%`} />
          <Kpi l="t (day-clustered)" v={num(t.t_clustered)} />
          <Kpi l="Profit factor" v={num(t.profit_factor)} />
          <Kpi l="Payoff (avg win / loss)" v={num(t.payoff)} title={`avg win ₹${int(t.avg_win_rs)} · avg loss ₹${int(t.avg_loss_rs)}`} />
          <Kpi l="Expectancy" v={`₹${int(t.expectancy_rs)}`} t={tone(t.expectancy_rs)} />
          <Kpi l="Net P&L" v={`₹${int(t.net_rs)}`} t={tone(t.net_rs)} title={`gross ₹${int(t.gross_rs)} · costs ₹${int(t.costs_rs)}`} />
          <Kpi l="Max drawdown" v={`${num(p.max_dd_pct)}%`} title={`₹${int(p.max_dd_rs)} on fixed capital`} />
          <Kpi l="Sharpe / Sortino" v={`${num(p.sharpe)} / ${num(p.sortino)}`} />
          <Kpi l="Calmar" v={num(p.calmar)} />
          <Kpi l="Return / year" v={`${sgn(p.return_pct_per_year)}%`} t={tone(p.return_pct_per_year)} />
          <Kpi l="Avg holding" v={`${num(t.avg_sessions)} sessions`} />
          <Kpi l="Max losing streak" v={int(t.max_consec_losses)} />
          <Kpi l="Stock move (avg)" v={`${sgn(t.avg_und_ret_pct)}%`} title="the underlying over the same holding period" />
          <Kpi l="Stock up, option lost" v={`${num(t.und_up_option_lost_pct)}%`} title="of the trades where the stock rose" />
          <Kpi l="IV / delta at entry" v={`${num(t.avg_iv)}% / ${num(t.avg_delta)}`} />
          <Kpi l="Months positive" v={`${num(rep.monthly_positive_pct)}%`} />
        </div>
        {rep.equity.length > 1 && <div style={{ marginTop: 12 }}>
          <EquityChart data={rep.equity.map(([d, v]) => [d, 0, v, 0] as [string, number, number, number])} height={240} />
        </div>}
      </div>
      <div className="grid">
        <div className="card"><h2>Exits</h2><GroupTable rows={rep.by_exit} label="Reason" /></div>
        <div className="card"><h2>Years</h2><GroupTable rows={rep.yearly} label="Year" /></div>
        <div className="card"><h2>Market regime at signal</h2><GroupTable rows={rep.by_regime} label="Regime" fmt={(k) => k.replace("_", " ")} /></div>
      </div>
      <div className="grid">
        <div className="card"><h2>Sectors</h2><GroupTable rows={rep.by_sector} label="Sector" /></div>
        <div className="card">
          <h2>Generalisation</h2>
          <GroupTable rows={rep.stock_halves} label="Stock half (fixed hash)" />
          <div style={{ height: 8 }} />
          <GroupTable rows={rep.by_contract_month} label="Contract" />
          <div className="sub">{rep.stocks.profitable}/{rep.stocks.count} stocks profitable · top 5 stocks = {num(rep.stocks.top5_share_of_profit_pct)}% of winners&apos; profit ·
            net without them ₹{int(rep.stocks.net_without_top5_rs)}</div>
        </div>
        {rep.funnel && <div className="card">
          <h2>Signal funnel</h2>
          <div className="table-wrap"><table><tbody>{Object.entries(rep.funnel).map(([k, v]) => (
            <tr key={k}><td>{FUNNEL_LABEL[k] || k}</td><td className="num">{int(v)}</td></tr>))}</tbody></table></div>
          <div className="sub">Signals that could not be traded are counted here, never silently dropped.</div>
        </div>}
      </div>
      <div className="grid">
        <div className="card"><h2>Best stocks</h2><GroupTable rows={rep.stocks.top} label="Stock" fmt={tick} /></div>
        <div className="card"><h2>Worst stocks</h2><GroupTable rows={rep.stocks.bottom} label="Stock" fmt={tick} /></div>
        <div className="card"><h2>Months</h2><div style={{ maxHeight: 300, overflow: "auto" }}><GroupTable rows={[...rep.monthly].reverse()} label="Month" /></div></div>
      </div>
      <div className="card">
        <h2>Trades <span className="right">{!trades && <button onClick={load}>Load trades</button>}</span></h2>
        {trades && <div className="table-wrap" style={{ maxHeight: 420 }}><table>
          <thead><tr><th>Stock</th><th>Signal</th><th>Entry</th><th>Exit</th><th>Contract</th><th className="num">Lots × size</th>
            <th className="num">Entry ₹</th><th className="num">Exit ₹</th><th className="num">Net ₹</th><th className="num">Net %</th>
            <th className="num">Stock %</th><th className="num">Sess.</th><th>Exit reason</th><th>Regime</th></tr></thead>
          <tbody>{trades.map((x, i) => (
            <tr key={i}><td className="ticker">{tick(x.symbol)}</td><td>{x.signal_day}</td><td>{x.entry_day}</td><td>{x.exit_day}</td>
              <td className="muted">{x.strike} {x.opt_type} {x.expiry.slice(2)}</td><td className="num">{x.lots} × {x.lot_size}</td>
              <td className="num">{num(x.entry_px)}</td><td className="num">{num(x.exit_px)}</td>
              <td className={`num ${tone(x.net_rs)}`}>{int(x.net_rs)}</td><td className={`num ${tone(x.ret_pct)}`}>{sgn(x.ret_pct, 1)}</td>
              <td className={`num ${tone(x.und_ret_pct)}`}>{sgn(x.und_ret_pct)}</td><td className="num">{x.sessions}</td>
              <td className="muted">{x.reason}</td><td className="muted">{x.regime}</td></tr>))}</tbody>
        </table></div>}
      </div>
    </>
  );
}

export default function OptExperiment({ id, busy, onJob, onPick }: { id: string; busy: boolean; onJob: () => void; onPick: (id: string) => void }) {
  const toast = useToast();
  const d = usePoll<ExpDetail>(`/api/options/experiments/${id}`, busy ? 5000 : 30000);
  const [period, setPeriod] = useState<Period>("train");
  const [showSpec, setShowSpec] = useState(false);
  useEffect(() => setPeriod("train"), [id]);
  const e = d.data;
  if (!e) return <div className="card"><div className="empty">{d.error || "Loading…"}</div></div>;
  const score = async (p: "test" | "holdout") => {
    const msg = p === "test"
      ? `Score the 2025 TEST period for ${id}?\n\nOnce per experiment. Use it for a finalist whose research is complete; looking at the test and then changing the strategy turns it into training data.`
      : `Score the untouched HOLDOUT (2026 → latest) for ${id}?\n\nThis is the last step and can be done once. Nothing about this strategy may change afterwards.`;
    if (!window.confirm(msg)) return;
    try { await post(`/api/options/experiments/${id}/score`, { period: p, confirm: true }); toast(`${id}: scoring ${p}`); onJob(); }
    catch (x) { toast((x as Error).message, "err"); }
  };
  const rep: PeriodReport | null | undefined = period === "test" ? e.test_report : period === "holdout" ? e.holdout_report : e.results?.[period];
  const sens = e.results?.slippage_sensitivity;
  const wf = e.walkforward;
  return (
    <>
      <div className="card">
        <h2>{e.id} · {e.strategy}{e.change ? ` · ${e.change}` : ""}
          <span className="right">{e.decision && <span className={`pill ${decisionTone(e.decision)}`}>{e.decision}</span>}{" "}
            <span className={`pill ${verdictTone(e.verdict)}`} title={`after ${e.trials} trials the train t must reach ${e.t_needed}`}>{e.verdict}</span></span></h2>
        <div className="sub">Created {ymdhm(e.created_at)} · spec <code>{e.spec_hash}</code> · code <code>{e.code_version}</code> · {e.kind}
          {e.parent_id && <> · parent <button className="link" onClick={() => onPick(e.parent_id!)}>{e.parent_id}</button></>}
          {" "}· {e.trials} experiments for this strategy → t needed {num(e.t_needed)}</div>
        {e.error && <div className="err-text" style={{ marginTop: 6 }}>{e.error}</div>}
        {e.reason && <div className="sub" style={{ marginTop: 6 }}><b>Decision:</b> {e.reason.split(". ")[0]}.</div>}
        <div className="row" style={{ marginTop: 10, flexWrap: "wrap" }}>
          <span className="seg">
            {(["train", "validation", "test", "holdout"] as Period[]).map((p) => (
              <button key={p} className={period === p ? "on" : ""} disabled={(p === "test" && !e.test_report) || (p === "holdout" && !e.holdout_report)}
                onClick={() => setPeriod(p)}>{p}{p === "test" && e.test_at ? ` (${e.test_at.slice(0, 10)})` : ""}{p === "holdout" && e.holdout_at ? ` (${e.holdout_at.slice(0, 10)})` : ""}</button>))}
          </span>
          {e.status === "done" && !e.test_report && <button disabled={busy} onClick={() => score("test")}>Score 2025 test (once)…</button>}
          {e.status === "done" && e.test_report && !e.holdout_report && <button disabled={busy} onClick={() => score("holdout")}>Score holdout (once)…</button>}
          <span className="spacer" />
          <button className="link" onClick={() => setShowSpec(!showSpec)}>{showSpec ? "hide" : "show"} spec</button>
        </div>
        {showSpec && <div className="grid" style={{ marginTop: 10 }}>
          {(["params", "common", "sim", "costs"] as const).map((k) => (
            <div key={k}><b>{k === "params" ? "Entry setup" : k === "common" ? "Universe / stop / ranking" : k === "sim" ? "Contract, exits, sizing" : "Costs"}</b>
              <table><tbody>{Object.entries(e.spec[k]).map(([a, v]) => <tr key={a}><td className="muted">{a}</td><td>{fmtVal(v)}</td></tr>)}</tbody></table></div>))}
        </div>}
      </div>

      {e.diagnosis.length > 0 && <div className="card">
        <h2>Automated diagnosis (train period)</h2>
        <ul className="sl-note">{e.diagnosis.map((x, i) => <li key={i}>{x}</li>)}</ul>
        {sens && <div className="sub">Slippage sensitivity — avg net per trade at 0.5× / 1× / 2× the spread model: train {sgn(sens["0.5x"].train_avg_ret_pct)}% /
          {" "}{sgn(e.results?.train.trades.avg_ret_pct)}% / {sgn(sens["2.0x"].train_avg_ret_pct)}% · validation {sgn(sens["0.5x"].validation_avg_ret_pct)}% /
          {" "}{sgn(e.results?.validation.trades.avg_ret_pct)}% / {sgn(sens["2.0x"].validation_avg_ret_pct)}%</div>}
      </div>}

      {wf && <div className="card">
        <h2>Rolling walk-forward (24 months train → 3 months blind) <span className="right muted">computed {ymdhm(wf.computed_at)}</span></h2>
        <div className="sub">Out-of-sample: {int(wf.oos_trades)} trades, avg {sgn(wf.oos_avg_ret_pct)}% (90% CI {wf.oos_ci90?.join(" to ") ?? "–"}), t {num(wf.oos_t)},
          {" "}{wf.positive_windows}/{wf.n_windows} windows positive, {wf.distinct_choices} different specs chosen. Candidate pool picked with the 2024 validation year,
          so windows in 2024 are not fully clean.</div>
        <div className="table-wrap" style={{ marginTop: 8 }}><table>
          <thead><tr><th>Train window</th><th>Blind window</th><th>Chosen</th><th className="num">Train t</th><th className="num">OOS trades</th><th className="num">OOS avg %</th><th className="num">OOS net ₹</th></tr></thead>
          <tbody>{wf.windows.map((w) => (
            <tr key={w.test}><td className="muted">{w.train}</td><td>{w.test}</td><td className="ticker">{w.chosen}</td><td className="num">{num(w.train_t)}</td>
              <td className="num">{int(w.oos_trades)}</td><td className={`num ${tone(w.oos_avg_ret_pct)}`}>{sgn(w.oos_avg_ret_pct)}</td>
              <td className={`num ${tone(w.oos_net_rs)}`}>{int(w.oos_net_rs)}</td></tr>))}</tbody>
        </table></div>
      </div>}

      {rep ? <Report rep={rep} expId={id} period={period} /> : <div className="card"><div className="empty">Not scored.</div></div>}
    </>
  );
}
