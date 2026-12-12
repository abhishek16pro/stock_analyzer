"use client";

import { useMemo, useState } from "react";
import { post, usePoll } from "@/lib/api";
import { int, num, ymdhm } from "@/lib/format";
import type { SwingOverview, SwingQuality } from "@/lib/swing";
import { useToast } from "@/components/Toast";

const tick = (s: string) => s.replace(/^NSE:/, "").replace(/-(EQ|INDEX)$/, "");

export default function SwingData({ overview, busy, onJob }: { overview?: SwingOverview; busy: boolean; onJob: () => void }) {
  const toast = useToast();
  const q = usePoll<SwingQuality>("/api/swing/quality", busy ? 5000 : 60000);
  const [filter, setFilter] = useState<"issues" | "all">("issues");
  const start = async (path: string, what: string) => {
    try { await post(path); toast(`${what} started`); onJob(); } catch (e) { toast((e as Error).message, "err"); }
  };
  const rep = q.data?.status ? q.data : null;
  const stocks = useMemo(() => (rep?.stocks || []).filter((s) => filter === "all" || s.status !== "ok"), [rep, filter]);
  return (
    <>
      <div className="grid">
        <div className="card">
          <h2>Universe</h2>
          <div className="stat">{int(overview?.universe)}<small>F&O stocks</small></div>
          <div className="sub">Today&apos;s NSE stock-futures list (Fyers NSE_FO master, synced daily). Daily candles for {int(overview?.daily.stocks)} of them,
            {" "}{overview?.daily.first} → {overview?.daily.last}.</div>
        </div>
        <div className="card">
          <h2>Data quality <span className="right">{rep && <span className={`pill ${rep.status}`}>{rep.status.toUpperCase()}</span>}</span></h2>
          {rep ? <>
            <div className="sub">Generated {ymdhm(rep.generated_at)} · calendar {rep.calendar.first} → {rep.calendar.last} ({int(rep.calendar.sessions)} sessions) ·
              {" "}{int(rep.candles)} candles · OHLC violations {num(rep.bad_ohlc_share_pct)}% · {rep.warn_count} stocks with warnings</div>
            {rep.fail.length > 0 && <ul className="sl-note err-text">{rep.fail.map((f) => <li key={f}>{f}</li>)}</ul>}
          </> : <div className="sub">No report yet.</div>}
          <div className="row" style={{ marginTop: 10 }}>
            <button disabled={busy} onClick={() => start("/api/swing/quality", "Quality report")}>Rebuild report</button>
            <button disabled={busy} onClick={() => start("/api/swing/topup", "Daily top-up")}>Update daily data</button>
          </div>
        </div>
        <div className="card">
          <h2>Costs (estimate, long round trip ₹5L, 10 sessions)</h2>
          {overview && (["futures", "cash"] as const).map((v) => (
            <div key={v} className="row"><span className="muted" style={{ width: 120 }}>{v === "futures" ? "Stock futures" : "Cash delivery"}</span>
              <b>{num(overview.costs[v].total_pct)}%</b><span className="muted">buy {num(overview.costs[v].buy_pct)}% · sell {num(overview.costs[v].sell_pct)}%{v === "futures" ? ` · carry ${num(overview.costs[v].carry_10_sessions_pct)}%` : ""}</span></div>
          ))}
          <div className="sub">Spreads are estimated per stock from daily candles; brokerage assumes ₹20 or 0.03% per order.</div>
        </div>
      </div>
      {rep && (
        <div className="card">
          <h2>Known limitations</h2>
          <ul className="sl-note"><li>{rep.survivorship}</li><li>{rep.adjustment}</li></ul>
          <div className="sub">Stocks by first daily candle: {Object.entries(rep.stocks_by_start_year).map(([y, n]) => `${y}: ${n}`).join(" · ")}</div>
        </div>
      )}
      {rep && (
        <div className="grid">
          <div className="card">
            <h2>Stocks <span className="right"><span className="seg">
              <button className={filter === "issues" ? "on" : ""} onClick={() => setFilter("issues")}>With notes</button>
              <button className={filter === "all" ? "on" : ""} onClick={() => setFilter("all")}>All</button></span></span></h2>
            <div className="table-wrap" style={{ maxHeight: 480 }}><table>
              <thead><tr><th>Stock</th><th>First</th><th>Last</th><th className="num">Sessions</th><th className="num">Missing</th>
                <th className="num">Zero vol</th><th>Status</th><th>Notes</th></tr></thead>
              <tbody>{stocks.map((s) => (
                <tr key={s.symbol}><td className="ticker">{tick(s.symbol)}</td><td>{s.first}</td><td>{s.last}</td><td className="num">{int(s.rows)}</td>
                  <td className="num">{int(s.missing)}</td><td className="num">{int(s.zero_volume)}</td><td><span className={`pill ${s.status}`}>{s.status}</span></td>
                  <td className="wrap muted" title={(s.jumps || []).map((j) => `${j.day}: ${j.pct}%`).join("\n")}>{s.notes.join("; ")}</td></tr>))}</tbody>
            </table></div>
          </div>
          <div className="card">
            <h2>Indices</h2>
            <div className="table-wrap" style={{ maxHeight: 480 }}><table>
              <thead><tr><th>Index</th><th>First</th><th>Last</th><th className="num">Sessions</th></tr></thead>
              <tbody>{rep.indices.map((i) => (
                <tr key={i.symbol}><td title={tick(i.symbol)}>{i.name}</td><td>{i.first || "–"}</td><td>{i.last || "–"}</td><td className="num">{int(i.rows)}</td></tr>))}</tbody>
            </table></div>
          </div>
        </div>
      )}
    </>
  );
}
