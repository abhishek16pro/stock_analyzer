"use client";

import { useState } from "react";
import { post, usePoll, type Report } from "@/lib/api";
import { ymdhm } from "@/lib/format";
import { useStatus } from "@/components/StatusProvider";
import { useToast } from "@/components/Toast";

const CHECKS: [string, string][] = [
  ["integrity", "low ≤ open, close ≤ high; prices > 0; no NaN (FAIL)"],
  ["api_match", "random stored days re-downloaded from Fyers and compared bar by bar (FAIL)"],
  ["calendar", "trading days missing vs. the NIFTY 50 trading calendar"],
  ["stale", "last candle older than the latest trading day"],
  ["session", "intraday bars outside 09:15–15:30 IST or off the resolution grid"],
  ["thin_days", "sessions with far fewer bars than expected (illiquid, partial, Muhurat)"],
  ["jumps", "close-to-close moves above 20% (splits, bonus, bad prints)"],
];

export default function VerifyPage() {
  const toast = useToast();
  const { status } = useStatus();
  const { data, reload } = usePoll<{ report: Report | null }>("/api/report", 5000);
  const [spot, setSpot] = useState(2);
  const [noApi, setNoApi] = useState(false);
  const running = status?.worker?.current?.kind === "verify" || status?.worker?.tasks_waiting.includes("verify");
  const r = data?.report;

  async function run() {
    try {
      await post("/api/verify", { spot_check: spot, no_api: noApi });
      toast("Verification queued (runs after any backfill in progress)");
      reload();
    } catch (e) {
      toast((e as Error).message, "err");
    }
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Verify historical data</h1>
          <p>Quality checks on every subscribed stock&apos;s stored candles. Also runs automatically after the daily 15:45 refresh.</p>
        </div>
      </div>

      <div className="grid">
        <div className="card">
          <h2>Run</h2>
          <div className="row">
            <label className="chk">
              spot-check days per series
              <input type="number" min={0} max={20} value={spot} onChange={(e) => setSpot(Number(e.target.value))} style={{ width: 64 }} />
            </label>
            <label className="chk">
              <input type="checkbox" checked={noApi} onChange={(e) => setNoApi(e.target.checked)} /> skip Fyers comparison
            </label>
            <button className="primary" onClick={run} disabled={running}>
              {running ? "Running…" : "Run verify"}
            </button>
          </div>
          <ul className="sub" style={{ paddingLeft: 18, marginBottom: 0 }}>
            {CHECKS.map(([k, v]) => (
              <li key={k}>
                <code>{k}</code> {v}
              </li>
            ))}
          </ul>
        </div>
        <div className="card">
          <h2>Latest result</h2>
          {r ? (
            <>
              <div className="row" style={{ gap: 18 }}>
                <div className="stat up">{r.counts.ok}<small>ok</small></div>
                <div className="stat" style={{ color: "var(--warn)" }}>{r.counts.warn}<small>warn</small></div>
                <div className="stat down">{r.counts.fail}<small>fail</small></div>
              </div>
              <div className="sub">
                {r.series} series · {ymdhm(r.generated)}
              </div>
            </>
          ) : (
            <div className="muted">No verification run yet.</div>
          )}
        </div>
      </div>

      <div className="card">
        <h2>Issues</h2>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Status</th>
                <th>Symbol</th>
                <th>Res</th>
                <th>Check</th>
                <th>Detail</th>
                <th>Examples</th>
              </tr>
            </thead>
            <tbody>
              {r?.issues.map((i, n) => (
                <tr key={n}>
                  <td>
                    <span className={`pill ${i.status}`}>{i.status}</span>
                  </td>
                  <td className="ticker">{i.symbol}</td>
                  <td>{i.resolution}</td>
                  <td>{i.check}</td>
                  <td className="wrap">{i.detail}</td>
                  <td className="wrap muted" style={{ fontFamily: "var(--mono)", fontSize: 12 }}>
                    {i.samples.map((s) => (Array.isArray(s) ? s.join(" ") : String(s))).join(" · ")}
                  </td>
                </tr>
              ))}
              {r && !r.issues.length && (
                <tr>
                  <td colSpan={6} className="empty">
                    All checks passed.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}
