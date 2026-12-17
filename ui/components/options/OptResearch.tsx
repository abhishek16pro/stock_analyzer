"use client";

import { useState } from "react";
import { post, usePoll } from "@/lib/api";
import { int, num, ymdhm } from "@/lib/format";
import { type BoardRow, type ExpRow, type OptOverview, type Summary, STRATEGY_LETTER, decisionTone, fmtVal, sgn, verdictTone } from "@/lib/options";
import { useToast } from "@/components/Toast";
import OptExperiment from "./OptExperiment";

const tone = (v: number | null | undefined) => (v === null || v === undefined || !v ? "" : v > 0 ? "up" : "down");

function Cell({ s }: { s?: Summary | null }) {
  if (!s || !s.trades) return <td className="muted">–</td>;
  return (
    <td className="num" title={`win ${num(s.win_rate)}% · PF ${num(s.profit_factor)} · net ₹${int(s.net_rs)} · max DD ${num(s.max_dd_pct)}%`}>
      <span className={tone(s.avg_ret_pct)}>{sgn(s.avg_ret_pct)}%</span> <span className="muted">t {num(s.t_clustered)} · {int(s.trades)}</span>
    </td>
  );
}

function Leaderboard({ rows, onPick }: { rows: BoardRow[]; onPick: (id: string) => void }) {
  return (
    <div className="table-wrap"><table>
      <thead><tr><th>Strategy</th><th>Current best</th><th className="num">Trials</th><th>Verdict</th>
        <th className="num" title="mean net return per trade, clustered t, trades">Train 2020–23</th><th className="num">Validation 2024</th>
        <th className="num">Test 2025</th><th className="num">Walk-forward OOS</th><th className="num">Holdout 2026</th><th>Rules</th></tr></thead>
      <tbody>{rows.map((r) => (
        <tr key={r.strategy} style={{ cursor: r.best ? "pointer" : undefined }} onClick={() => r.best && onPick(r.best)}>
          <td><b>{r.name}</b></td>
          <td className="ticker">{r.best || <span className="muted">not run</span>}</td>
          <td className="num" title={`t needed after ${r.trials} trials: ${r.t_needed ?? "–"}`}>{int(r.trials)}</td>
          <td>{r.verdict ? <span className={`pill ${verdictTone(r.verdict)}`}>{r.verdict}</span> : "–"}</td>
          <Cell s={r.train} /><Cell s={r.validation} />
          {r.test ? <Cell s={r.test} /> : <td className="muted">not scored</td>}
          {r.walkforward ? <td className="num"><span className={tone(r.walkforward.oos_avg_ret_pct)}>{sgn(r.walkforward.oos_avg_ret_pct)}%</span>
            <span className="muted"> t {num(r.walkforward.oos_t)} · {r.walkforward.positive_windows}/{r.walkforward.n_windows} win.</span></td> : <td className="muted">–</td>}
          {r.holdout ? <Cell s={r.holdout} /> : <td className="muted">untouched</td>}
          <td className="wrap muted" style={{ maxWidth: 360 }}>
            {r.entry && Object.entries(r.entry).map(([k, v]) => `${k} ${fmtVal(v)}`).join(", ")}
            {r.exit && <> · {Object.entries(r.exit).map(([k, v]) => `${k} ${fmtVal(v)}`).join(", ")}</>}</td>
        </tr>))}</tbody>
    </table></div>
  );
}

export default function OptResearch({ overview, busy, onJob }: { overview?: OptOverview; busy: boolean; onJob: () => void }) {
  const toast = useToast();
  const [strategy, setStrategy] = useState("all");
  const [budget, setBudget] = useState(60);
  const [filter, setFilter] = useState("");
  const [sel, setSel] = useState<string | null>(null);
  const list = usePoll<{ rows: ExpRow[] }>(`/api/options/experiments${filter ? `?strategy=${filter}` : ""}`, busy ? 5000 : 30000);
  const rows = list.data?.rows || [];
  const start = async (path: string, body: unknown, what: string) => {
    try { await post(path, body); toast(`${what} started`); onJob(); } catch (e) { toast((e as Error).message, "err"); }
  };
  const noData = overview && !overview.options.days;
  return (
    <>
      <div className="card">
        <h2>Strategy leaderboard <span className="right muted">one row per hypothesis · current best = last accepted change</span></h2>
        {noData ? <div className="empty">No option prices yet: download them on the Data tab first.</div>
          : <Leaderboard rows={overview?.leaderboard || []} onPick={setSel} />}
        <div className="sub" style={{ marginTop: 8 }}>
          Cells: mean net return per trade (on premium paid, after all costs) · clustered t-statistic · trades. A strategy is a
          <b> CANDIDATE</b> only if train and validation are both positive, train t clears the bar for the number of trials, and validation t ≥ {overview?.rules.t_min ?? 2}.
          The 2025 test and the 2026 holdout are each scored once, by hand, on the experiment page.
        </div>
      </div>

      <div className="card">
        <h2>Run research</h2>
        <div className="row" style={{ flexWrap: "wrap", gap: 10 }}>
          <label>Strategy <select value={strategy} onChange={(e) => setStrategy(e.target.value)}>
            <option value="all">All five</option>
            {overview?.strategies.map((s) => <option key={s.key} value={s.key}>{s.name}</option>)}
          </select></label>
          <label>Budget <input type="number" min={1} max={400} value={budget} onChange={(e) => setBudget(Number(e.target.value))} style={{ width: 70 }} /> experiments / strategy</label>
          <button disabled={busy || !!noData} onClick={() => start("/api/options/research", { strategy, phase: "baseline" }, "Baselines")}>Phase 1: baseline</button>
          <button className="primary" disabled={busy || !!noData} onClick={() => start("/api/options/research", { strategy, phase: "search", budget }, "Search")}>Phases 2–5: search loop</button>
          <button disabled={busy || !!noData} onClick={() => start("/api/options/walkforward", { strategy }, "Walk-forward")}>Walk-forward</button>
        </div>
        <ul className="sl-note">
          <li>Search: from the strategy&apos;s current best, each component (setup parameters, contract, exits, filters) is changed alone; a change is
            kept only if train t rises by ≥ {overview?.rules.min_gain ?? 0.15} <b>and</b> validation does not get worse, with ≥ {overview?.rules.min_trades ?? 30} trades. Every try is stored.</li>
          <li>Periods by signal day: {overview && Object.entries(overview.periods).map(([k, [a, b]]) => `${k} ${a} → ${b || "latest"}`).join(" · ")}.</li>
        </ul>
      </div>

      <div className="card">
        <h2>Experiment history <span className="right">
          <select value={filter} onChange={(e) => setFilter(e.target.value)}>
            <option value="">All strategies</option>
            {overview?.strategies.map((s) => <option key={s.key} value={s.key}>{s.name}</option>)}
          </select> <span className="muted">{rows.length} shown</span></span></h2>
        <div className="table-wrap" style={{ maxHeight: 460 }}><table>
          <thead><tr><th>ID</th><th>When</th><th>Str.</th><th>Kind</th><th>Change vs parent</th><th>Decision</th>
            <th className="num">Train t</th><th className="num">Val t</th><th className="num">Train avg</th><th className="num">Val avg</th>
            <th className="num">Trades</th><th>Reason</th></tr></thead>
          <tbody>{rows.map((r) => (
            <tr key={r.id} className={sel === r.id ? "checked" : ""} style={{ cursor: "pointer" }} onClick={() => setSel(r.id)}>
              <td className="ticker">{r.id}</td><td className="muted">{ymdhm(r.created_at)}</td>
              <td title={r.strategy}>{STRATEGY_LETTER[r.strategy]}</td><td className="muted">{r.kind}</td>
              <td className="wrap">{r.change || (r.parent_id ? "" : "—")}{r.parent_id && <span className="muted"> ← {r.parent_id}</span>}</td>
              <td>{r.status !== "done" ? <span className={`pill ${r.status}`}>{r.status}</span> : r.decision ? <span className={`pill ${decisionTone(r.decision)}`}>{r.decision}</span> : "–"}</td>
              <td className="num">{r.score ? num(r.score.train) : "–"}</td><td className="num">{r.score ? num(r.score.validation) : "–"}</td>
              <td className={`num ${tone(r.train.avg_ret_pct)}`}>{sgn(r.train.avg_ret_pct)}%</td>
              <td className={`num ${tone(r.validation.avg_ret_pct)}`}>{sgn(r.validation.avg_ret_pct)}%</td>
              <td className="num">{int(r.train.trades)} / {int(r.validation.trades)}</td>
              <td className="wrap muted" style={{ maxWidth: 380 }} title={r.reason || r.error || ""}>{(r.reason || r.error || "").slice(0, 140)}</td>
            </tr>))}
            {!rows.length && <tr><td colSpan={12} className="empty">No experiments yet. Run the baselines above.</td></tr>}</tbody>
        </table></div>
      </div>
      {sel && <OptExperiment id={sel} busy={busy} onJob={onJob} onPick={setSel} />}
    </>
  );
}
