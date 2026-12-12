"use client";

import { useEffect, useState } from "react";
import { post, usePoll } from "@/lib/api";
import { int, num, ymdhm } from "@/lib/format";
import { type SwingDetail, type SwingJob, type SwingOverview, type SwingRow, verdictTone } from "@/lib/swing";
import { useToast } from "@/components/Toast";
import SwingData from "@/components/swing/SwingData";
import SwingNewExperiment from "@/components/swing/SwingNewExperiment";
import SwingReport from "@/components/swing/SwingReport";
import SwingSignals from "@/components/swing/SwingSignals";

// Swing Lab: multi-day trend trades in F&O stocks, closed before the monthly expiry. Separate from ORB Lab.
// Every experiment is pre-registered (frozen) before it runs; the holdout is scored once.

const sgn = (v: number | null | undefined, d = 2) => (v === null || v === undefined ? "–" : `${v > 0 ? "+" : ""}${v.toFixed(d)}`);

function JobBar({ job, last }: { job: SwingJob | null; last: SwingJob | null }) {
  if (job) return <span className="badge warn">Running: {job.kind} {job.target} since {job.started_at.slice(11, 19)}</span>;
  if (last && !last.ok) return <span className="badge fail" title={last.error}>Last {last.kind} {last.target} failed</span>;
  if (last) return <span className="badge ok">Last {last.kind} {last.target} done in {num(last.duration_sec)} s</span>;
  return null;
}

function Experiment({ id, busy, onJob }: { id: string; busy: boolean; onJob: () => void }) {
  const toast = useToast();
  const d = usePoll<SwingDetail>(`/api/swing/experiments/${id}`, busy ? 4000 : 30000);
  const [view, setView] = useState<"research" | "holdout">("research");
  const [showSpec, setShowSpec] = useState(false);
  const e = d.data;
  useEffect(() => setView("research"), [id]);
  if (!e) return <div className="card"><div className="empty">{d.error || "Loading…"}</div></div>;
  const run = async () => {
    try { await post(`/api/swing/experiments/${id}/run`); toast(`${id} running`); onJob(); } catch (x) { toast((x as Error).message, "err"); }
  };
  const holdout = async () => {
    if (!window.confirm(`Score the untouched holdout (${e.spec.periods.holdout_start} → today) for ${id}?\n\nThis can be done ONCE. Do it only when the research result is final; nothing about this experiment may change afterwards.`)) return;
    try { await post(`/api/swing/experiments/${id}/holdout`, { confirm: true }); toast(`${id}: scoring holdout`); onJob(); } catch (x) { toast((x as Error).message, "err"); }
  };
  const rep = view === "holdout" ? e.holdout_report : e.report;
  return (
    <>
      <div className="card">
        <h2>{e.id} · {e.name}<span className="right"><span className={`pill ${e.status}`}>{e.status}</span></span></h2>
        <div className="sl-hyp">{e.hypothesis}</div>
        <div className="sub">Registered {ymdhm(e.created_at)} · spec hash <code>{e.spec_hash}</code> · code <code>{e.code_version}</code> ·
          {" "}research {e.spec.periods.research_start} → {e.spec.periods.holdout_start} · file <code>research/swing/{e.id}.json</code></div>
        {e.error && <div className="err-text" style={{ marginTop: 6 }}>{e.error}</div>}
        <div className="row" style={{ marginTop: 10 }}>
          {(e.status === "registered" || e.status === "error") && <button className="primary" disabled={busy} onClick={run}>Run research period</button>}
          {e.status === "done" && (
            <span className="seg">
              <button className={view === "research" ? "on" : ""} onClick={() => setView("research")}>Research period</button>
              <button className={view === "holdout" ? "on" : ""} disabled={!e.holdout_report} onClick={() => setView("holdout")}>
                Holdout{e.holdout_at ? ` (scored ${e.holdout_at.slice(0, 10)})` : ""}</button>
            </span>)}
          {e.status === "done" && !e.holdout_report && <button disabled={busy} onClick={holdout}>Score holdout (once)…</button>}
          <span className="spacer" />
          <button className="link" onClick={() => setShowSpec(!showSpec)}>{showSpec ? "hide" : "show"} frozen spec</button>
        </div>
        {showSpec && <pre className="log" style={{ height: 320, marginTop: 10 }}>{JSON.stringify(e.spec, null, 2)}</pre>}
      </div>
      {rep && <SwingReport key={`${id}-${view}`} expId={id} rep={rep} period={view} />}
    </>
  );
}

export default function SwingLabPage() {
  const [tab, setTab] = useState<"experiments" | "new" | "signals" | "data">("experiments");
  const job = usePoll<{ current: SwingJob | null; last: SwingJob | null }>("/api/swing/job", 3000);
  const busy = !!job.data?.current;
  const overview = usePoll<SwingOverview>("/api/swing/overview", busy ? 10000 : 60000);
  const list = usePoll<{ rows: SwingRow[] }>("/api/swing/experiments", busy ? 4000 : 30000);
  const [sel, setSel] = useState<string | null>(null);
  const rows = list.data?.rows || [];
  const refresh = () => { job.reload(); list.reload(); overview.reload(); };
  const ov = overview.data;
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1 style={{ margin: 0, fontSize: 20 }}>Swing Lab</h1>
          <div className="sub">Multi-day trend trades in NSE F&O stocks, closed before the monthly expiry · signals at the close, entries at the next open, net of costs.</div>
        </div>
        <span className="spacer" />
        <JobBar job={job.data?.current || null} last={job.data?.last || null} />
        {ov?.quality && <span className={`badge ${ov.quality.status}`}>Data {ov.quality.status.toUpperCase()}</span>}
      </div>
      <div className="seg sl-tabs">
        <button className={tab === "experiments" ? "on" : ""} onClick={() => setTab("experiments")}>Experiments</button>
        <button className={tab === "new" ? "on" : ""} onClick={() => setTab("new")}>Register</button>
        <button className={tab === "signals" ? "on" : ""} onClick={() => setTab("signals")}>Next session</button>
        <button className={tab === "data" ? "on" : ""} onClick={() => setTab("data")}>Data</button>
      </div>

      {tab === "experiments" && <>
        <div className="card">
          <h2>Registry <span className="right muted">{rows.length} experiments · every run counts as a trial</span></h2>
          <div className="table-wrap"><table>
            <thead><tr><th>ID</th><th>Name</th><th>Ranking</th><th>Status</th><th className="num">Trades</th><th className="num">Avg net bps</th>
              <th className="num">t</th><th className="num">CAGR</th><th className="num">Sharpe</th><th className="num">Max DD</th><th className="num">DSR</th>
              <th className="num">Criteria</th><th>Research verdict</th><th>Holdout</th></tr></thead>
            <tbody>{rows.map((r) => { const s = r.summary; return (
              <tr key={r.id} className={sel === r.id ? "checked" : ""} style={{ cursor: "pointer" }} onClick={() => setSel(r.id)}>
                <td className="ticker">{r.id}</td><td className="wrap">{r.name}</td><td className="muted">{r.ranker}</td>
                <td><span className={`pill ${r.status}`}>{r.status}</span></td>
                <td className="num">{int(s?.trades)}</td><td className={`num ${(s?.avg_net_bps || 0) > 0 ? "up" : s?.avg_net_bps ? "down" : ""}`}>{sgn(s?.avg_net_bps, 1)}</td>
                <td className="num">{num(s?.t_clustered)}</td><td className="num">{s ? `${sgn(s.cagr_pct)}%` : "–"}</td><td className="num">{num(s?.sharpe)}</td>
                <td className="num">{s ? `${num(s.max_dd_pct)}%` : "–"}</td><td className="num">{num(s?.dsr)}</td>
                <td className="num">{s ? `${s.criteria_passed}/${s.criteria_total}` : "–"}</td>
                <td>{s ? <span className={`pill ${verdictTone(s.verdict)}`}>{s.verdict}</span> : "–"}</td>
                <td>{r.holdout_verdict ? <span className={`pill ${verdictTone(r.holdout_verdict)}`}>{r.holdout_verdict}</span> : <span className="muted">not scored</span>}</td>
              </tr>); })}
              {!rows.length && <tr><td colSpan={14} className="empty">No experiments yet. Register a baseline on the Register tab.</td></tr>}</tbody>
          </table></div>
        </div>
        {sel && <Experiment id={sel} busy={busy} onJob={refresh} />}
      </>}
      {tab === "new" && <SwingNewExperiment overview={ov} onDone={(id) => { list.reload(); setSel(id); setTab("experiments"); }} />}
      {tab === "signals" && <SwingSignals experiments={rows} />}
      {tab === "data" && <SwingData overview={ov} busy={busy} onJob={refresh} />}
    </div>
  );
}
