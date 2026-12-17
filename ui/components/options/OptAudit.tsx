"use client";

import { post, usePoll } from "@/lib/api";
import { int, num, ymdhm } from "@/lib/format";
import { tick } from "@/lib/options";
import { useToast } from "@/components/Toast";

/* eslint-disable @typescript-eslint/no-explicit-any */
type Audit = Record<string, any>;

const tone = (s: string) => (s.startsWith("available") || s === "computed" ? "ok" : s === "partial" || s.includes("(") ? "warn" : "fail");

export default function OptAudit({ busy, onJob }: { busy: boolean; onJob: () => void }) {
  const toast = useToast();
  const a = usePoll<Audit>("/api/options/audit", busy ? 6000 : 60000);
  const r = a.data && a.data.generated_at ? a.data : null;
  const run = async () => {
    try { await post("/api/options/audit", { probe: true }); toast("Data audit started"); onJob(); } catch (e) { toast((e as Error).message, "err"); }
  };
  const fp = r?.fyers_probe;
  return (
    <>
      <div className="card">
        <h2>P0 data audit <span className="right">{r && <span className="muted">generated {ymdhm(r.generated_at)}</span>}{" "}
          <button disabled={busy} onClick={run}>Run audit</button></span></h2>
        {r ? <ul className="sl-note">{(r.conclusion as string[]).map((c) => <li key={c}>{c}</li>)}</ul>
          : <div className="empty">No audit yet. Run it (about a minute; it also probes Fyers live).</div>}
      </div>
      {r && <>
        <div className="card">
          <h2>Datasets: available, missing, proposed</h2>
          <div className="table-wrap"><table>
            <thead><tr><th>Dataset</th><th>Status</th><th>Source</th><th>Consequence / note</th></tr></thead>
            <tbody>{(r.gaps as any[]).map((g) => (
              <tr key={g.dataset}><td>{g.dataset}</td><td><span className={`pill ${tone(g.status)}`}>{g.status}</span></td>
                <td className="wrap">{g.source}</td><td className="wrap muted">{g.note}</td></tr>))}</tbody>
          </table></div>
        </div>
        <div className="grid">
          <div className="card">
            <h2>Fyers probe (live)</h2>
            {fp?.error ? <div className="err-text">{fp.error}</div> : fp ? <div className="table-wrap"><table><tbody>
              <tr><td>Active contract</td><td className="ticker">{tick(fp.active_contract?.symbol || "–")}</td></tr>
              <tr><td>· daily history</td><td>{fp.active_contract?.daily.status} · {fp.active_contract?.daily.candles} candles from {fp.active_contract?.daily.first} · OI {fp.active_contract?.daily.has_oi ? "yes" : "no"}</td></tr>
              <tr><td>· 1-minute history</td><td>{fp.active_contract?.minute_1.status} · {int(fp.active_contract?.minute_1.candles)} candles from {fp.active_contract?.minute_1.first}</td></tr>
              <tr><td>Expired contract</td><td className="ticker">{tick(fp.expired_contract?.symbol || "–")}</td></tr>
              <tr><td>· history API</td><td className={fp.expired_contract?.daily.status === "ok" ? "" : "muted"}>{fp.expired_contract?.daily.status} (code {String(fp.expired_contract?.daily.code)}): the ordinary API serves listed contracts only</td></tr>
              {fp.expired_api && <tr><td>· Expired F&O API (Prime)</td><td className={fp.expired_api.status === "ok" ? "" : "err-text"}>{fp.expired_api.status} · {int(fp.expired_api.candles)} daily candles{fp.expired_api.columns?.length ? ` · ${fp.expired_api.columns.slice(5).join(", ")}` : ""}{fp.expired_api.message ? ` · ${fp.expired_api.message}` : ""}</td></tr>}
              <tr><td>Option chain</td><td>{fp.option_chain?.ok ? "ok" : "failed"} · Greeks {fp.option_chain?.greeks ? "yes" : "no"} · VIX {fp.option_chain?.india_vix ? "yes" : "no"}</td></tr>
              <tr><td>· fields</td><td className="wrap muted">{(fp.option_chain?.fields || []).join(", ")}</td></tr>
              <tr><td>· expiries</td><td>{(fp.option_chain?.expiries || []).join(", ")}</td></tr>
            </tbody></table></div> : <div className="empty">Not probed.</div>}
            <div className="sub">Checked {ymdhm(fp?.checked_at)}</div>
          </div>
          <div className="card">
            <h2>Stock candles</h2>
            <div className="table-wrap"><table>
              <thead><tr><th>Resolution</th><th className="num">Symbols</th><th className="num">Rows</th><th>First</th><th>Last</th></tr></thead>
              <tbody>{(r.stocks.by_resolution as any[]).map((x) => (
                <tr key={x.resolution}><td>{x.resolution === "D" ? "Daily" : `${x.resolution}-minute`}</td><td className="num">{int(x.symbols)}</td>
                  <td className="num">{int(x.rows)}</td><td>{x.first}</td><td>{x.last}</td></tr>))}</tbody>
            </table></div>
            <div className="sub">F&O stocks: {r.stocks.fo_stocks} today · daily for {r.stocks.fo_with_daily} · 1-minute for {r.stocks.fo_with_1min}.
              {" "}Missing sessions since {r.stocks.gaps_since}: {r.stocks.stocks_with_gaps} stocks, {int(r.stocks.missing_session_total)} in total.
              {r.stocks.stale_stocks?.length ? ` Stale (no candle in the last week): ${r.stocks.stale_stocks.map(tick).join(", ")}.` : ""}</div>
            <div className="sub">Point-in-time F&O membership: {r.membership.cycles} expiry cycles ({r.membership.first_cycle} → {r.membership.last_cycle}),
              {" "}{r.membership.distinct_members} stocks ever in F&O; {r.membership.former_members_unpriced} former members have no prices (e.g. {(r.membership.unpriced_examples || []).slice(0, 6).join(", ")}).</div>
            <div className="sub">Sectors: {r.sectors.fo_classified} of today&apos;s F&O stocks classified.</div>
          </div>
          <div className="card">
            <h2>Worst gaps (daily, since {r.stocks.gaps_since})</h2>
            <div className="table-wrap" style={{ maxHeight: 300 }}><table>
              <thead><tr><th>Stock</th><th className="num">Missing</th><th className="num">Expected</th><th>First</th></tr></thead>
              <tbody>{(r.stocks.worst_gaps as any[]).map((g) => (
                <tr key={g.symbol}><td className="ticker">{tick(g.symbol)}</td><td className="num">{int(g.missing_sessions)}</td>
                  <td className="num">{int(g.expected)}</td><td>{g.first}</td></tr>))}</tbody>
            </table></div>
          </div>
        </div>
        {r.options?.per_year && <div className="grid">
          <div className="card">
            <h2>Option data by year</h2>
            <div className="table-wrap"><table>
              <thead><tr><th>Year</th><th className="num">Sessions</th><th className="num">Rows</th><th className="num">Stocks / day</th><th className="num">Rows traded</th></tr></thead>
              <tbody>{(r.options.per_year as any[]).map((y) => (
                <tr key={y.year}><td>{y.year}</td><td className="num">{int(y.days)}</td><td className="num">{int(y.option_rows)}</td>
                  <td className="num">{num(y.stocks_per_day)}</td><td className="num">{num(y.traded_rows_pct)}%</td></tr>))}</tbody>
            </table></div>
            <div className="sub">Lot / underlying sources: {Object.entries(r.options.lot_and_spot_sources || {}).map(([k, v]) => `${k} ${int(v as number)}`).join(" · ")}</div>
          </div>
          <div className="card">
            <h2>Liquidity of the ATM call (nearest expiry)</h2>
            <div className="table-wrap"><table>
              <thead><tr><th>Year</th><th className="num">Stock-days</th><th className="num">Median contracts</th><th className="num">≥ 50</th><th className="num">≥ 200</th>
                <th className="num">≥ 1000</th><th className="num">Premium % spot</th></tr></thead>
              <tbody>{(r.options.atm_call_liquidity as any[]).map((y) => (
                <tr key={y.year}><td>{y.year}</td><td className="num">{int(y.stock_days)}</td><td className="num">{int(y.median_contracts)}</td>
                  <td className="num">{num(y.pct_ge_50)}%</td><td className="num">{num(y.pct_ge_200)}%</td><td className="num">{num(y.pct_ge_1000)}%</td>
                  <td className="num">{num(y.median_premium_pct_of_spot)}%</td></tr>))}</tbody>
            </table></div>
            <div className="sub">Share of F&O stock-days on which the at-the-money call traded at least that many contracts: the tradable universe for option buying is much smaller than the stock universe.</div>
          </div>
        </div>}
      </>}
    </>
  );
}
