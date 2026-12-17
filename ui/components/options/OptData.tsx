"use client";

import { useState } from "react";
import { post } from "@/lib/api";
import { int, num, ymdhm } from "@/lib/format";
import type { OptOverview } from "@/lib/options";
import { useToast } from "@/components/Toast";

export default function OptData({ overview, busy, onJob }: { overview?: OptOverview; busy: boolean; onJob: () => void }) {
  const toast = useToast();
  const [start, setStart] = useState("2020-01-01");
  const run = async (path: string, body: unknown, what: string) => {
    try { await post(path, body); toast(`${what} started`); onJob(); } catch (e) { toast((e as Error).message, "err"); }
  };
  const o = overview?.options;
  const sp = overview?.chain.spreads?.near_money_within_5pct || [];
  const cs = overview?.costs;
  return (
    <>
      <div className="grid">
        <div className="card">
          <h2>Historical option prices</h2>
          <div className="stat">{int(o?.days)}<small>sessions</small></div>
          <div className="sub">{o?.first ? `${o.first} → ${o.last} · ${int(o.rows)} option rows` : "Not downloaded."}
            {o?.missing_days ? ` · ${o.missing_days} day(s) NSE has no file for (retried next run)` : ""}</div>
          <div className="sub">Source: NSE F&O bhavcopy (daily OHLC, contracts, OI of every stock option, expired ones included).
            Kept: the two nearest expiries, strikes within ±25% of the underlying. Fyers serves expired contracts only per contract (Prime Expired F&O API, below).</div>
          <div className="row" style={{ marginTop: 10 }}>
            <label>From <input type="date" value={start} onChange={(e) => setStart(e.target.value)} /></label>
            <button className="primary" disabled={busy} onClick={() => run("/api/options/download", { start }, "Option download")}>Download / update</button>
          </div>
          <div className="sub">Incremental: only missing days are fetched (~1 s per day). The morning symbol sync also adds the previous session.</div>
        </div>
        <div className="card">
          <h2>Live bid/ask (Fyers option chain)</h2>
          <div className="stat">{int(overview?.chain.snapshots)}<small>snapshots</small></div>
          <div className="sub">{overview?.chain.last ? `Last ${ymdhm(overview.chain.last)}` : "None yet."} Every F&O stock, two nearest expiries,
            8 strikes each side. The service takes one at 15:15 on trading days once collection has started.</div>
          <div className="row" style={{ marginTop: 10 }}>
            <button disabled={busy} onClick={() => run("/api/options/chain", {}, "Option chain snapshot")}>Take snapshot now</button>
            <button disabled={busy} onClick={() => run("/api/options/sectors", {}, "Sector sync")}>Refresh sectors ({int(overview?.sectors)})</button>
          </div>
        </div>
        <div className="card">
          <h2>Measured spreads (near the money, ±5%)</h2>
          {sp.length ? <div className="table-wrap"><table>
            <thead><tr><th>Contracts traded</th><th className="num">Quotes</th><th className="num">Median spread</th><th className="num">90th pct</th></tr></thead>
            <tbody>{sp.map((r) => <tr key={r.contracts_traded}><td>{r.contracts_traded}</td><td className="num">{int(r.quotes)}</td>
              <td className="num">{num(r.median_spread_pct)}%</td><td className="num">{num(r.p90_spread_pct)}%</td></tr>)}</tbody>
          </table></div> : <div className="empty">No snapshots yet.</div>}
          <div className="sub">Volume is intraday so far at snapshot time. The backtest&apos;s spread tiers sit near the 75th percentile of these.</div>
        </div>
      </div>
      {cs && <div className="card">
        <h2>Cost model (long option round trip)</h2>
        <div className="table-wrap"><table><tbody>
          <tr><td>Brokerage</td><td>₹{String(cs.defaults.brokerage_rs)} per order (assumption — confirm with your broker)</td></tr>
          <tr><td>STT (sell side, on premium)</td><td>{cs.schedule.stt_sell_pct.map(([d, p]) => `${p}% from ${d}`).join(" · ")}</td></tr>
          <tr><td>NSE transaction charges</td><td>{cs.schedule.exchange_pct.map(([d, p]) => `${p}% from ${d}`).join(" · ")}</td></tr>
          <tr><td>SEBI · stamp (buy) · GST</td><td>{cs.schedule.sebi_pct}% · {cs.schedule.stamp_buy_pct}% · {cs.schedule.gst * 100}% on brokerage + exchange + SEBI</td></tr>
          <tr><td>Spread (full, by contracts traded on signal day)</td><td>{(cs.defaults.spread_tiers as [number, number][]).map(([n, p]) => `≥${n}: ${p}%`).join(" · ")} — half paid per fill,
            plus {String(cs.defaults.impact_pct)}% impact; stop fills +{String(cs.defaults.stop_slip_pct)}%</td></tr>
        </tbody></table></div>
        <div className="sub">Positions are always closed before expiry, so exercise STT and physical settlement never apply.</div>
      </div>}
    </>
  );
}
