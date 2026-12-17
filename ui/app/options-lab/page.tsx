"use client";

import { useState } from "react";
import { usePoll } from "@/lib/api";
import { num } from "@/lib/format";
import type { OptJob, OptOverview } from "@/lib/options";
import OptAudit from "@/components/options/OptAudit";
import OptData from "@/components/options/OptData";
import OptFyers from "@/components/options/OptFyers";
import OptResearch from "@/components/options/OptResearch";

// Options Lab: long stock-option (CALL) swing strategies on NSE F&O stocks, priced with actual historical option
// prices (NSE bhavcopy). Research loop: baseline -> one change at a time -> validation gate -> test once -> holdout once.

function JobBar({ job, last }: { job: OptJob | null; last: OptJob | null }) {
  if (job) {
    const p = job.progress;
    return <span className="badge warn" title={p?.msg}>Running: {job.kind} {job.target}{p ? ` · ${p.n}/${p.total}` : ""} since {job.started_at.slice(11, 19)}</span>;
  }
  if (last && !last.ok) return <span className="badge fail" title={last.error}>Last {last.kind} {last.target} failed: {last.error?.slice(0, 80)}</span>;
  if (last) return <span className="badge ok">Last {last.kind} {last.target} done in {num(last.duration_sec)} s</span>;
  return null;
}

export default function OptionsLabPage() {
  const [tab, setTab] = useState<"research" | "audit" | "data">("research");
  const job = usePoll<{ current: OptJob | null; last: OptJob | null }>("/api/options/job", 3000);
  const busy = !!job.data?.current;
  const overview = usePoll<OptOverview>("/api/options/overview", busy ? 8000 : 60000);
  const refresh = () => { job.reload(); overview.reload(); };
  const ov = overview.data;
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1 style={{ margin: 0, fontSize: 20 }}>Options Lab</h1>
          <div className="sub">Long CALL swing trades on NSE F&O stocks (1–7 sessions) · signal at the close, option bought at the next open ·
            priced with actual option prices (NSE bhavcopy), net of charges and spread.</div>
        </div>
        <span className="spacer" />
        <JobBar job={job.data?.current || null} last={job.data?.last || null} />
        {ov && <span className={`badge ${ov.options.days ? "ok" : "warn"}`}>Option data {ov.options.days ? `${ov.options.first} → ${ov.options.last}` : "not downloaded"}</span>}
      </div>
      <div className="seg sl-tabs">
        <button className={tab === "research" ? "on" : ""} onClick={() => setTab("research")}>Research</button>
        <button className={tab === "audit" ? "on" : ""} onClick={() => setTab("audit")}>Data audit</button>
        <button className={tab === "data" ? "on" : ""} onClick={() => setTab("data")}>Data</button>
      </div>
      {overview.error && !ov && <div className="card"><div className="empty err-text">{overview.error}</div></div>}
      {tab === "research" && <OptResearch overview={ov} busy={busy} onJob={refresh} />}
      {tab === "audit" && <OptAudit busy={busy} onJob={refresh} />}
      {tab === "data" && <OptData overview={ov} busy={busy} onJob={refresh} />}
      {tab === "data" && <OptFyers busy={busy} onJob={refresh} />}
    </div>
  );
}
