"use client";

import { post, usePoll } from "@/lib/api";
import { int, num, pct, tone, ymdhm } from "@/lib/format";
import { useToast } from "@/components/Toast";

/* eslint-disable @typescript-eslint/no-explicit-any */
type Checks = { crosscheck: Record<string, any> | null; execution: Record<string, any> | null };

const VARIANTS: [string, string][] = [
  ["bhav_daily", "Bhavcopy open/close (backtest)"],
  ["fyers_daily", "Fyers, same rules"],
  ["first15_avg", "First / last 15-min avg"],
  ["enter_0930", "Fill at 09:30"],
];
const PERIODS = ["train", "validation", "test"];

export default function OptFyers({ busy, onJob }: { busy: boolean; onJob: () => void }) {
  const toast = useToast();
  const q = usePoll<Checks>("/api/options/fyers-checks", busy ? 8000 : 60000);
  const cc = q.data?.crosscheck;
  const ex = q.data?.execution;
  const run = async (kind: string) => {
    try { await post("/api/options/fyers-checks", { kind }); toast(`Fyers ${kind} started`); onJob(); } catch (e) { toast((e as Error).message, "err"); }
  };
  return (
    <div className="card">
      <h2>Fyers expired-contract data (Prime Expired F&O API)
        <span className="right">
          <button disabled={busy} onClick={() => run("crosscheck")}>Cross-check vs bhavcopy</button>{" "}
          <button disabled={busy} onClick={() => run("execution")}>Re-price final trades (15-min)</button>
        </span></h2>
      <div className="sub">Fyers&apos; ordinary history API refuses expired contracts; the Prime Expired F&O Data API serves them (NSE from Oct 2018,
        daily to 5-second bars, with OI, IV and Greeks), one request per contract. The backtest prices come from the NSE bhavcopy; these checks
        compare the two and re-price every trade of the final experiments from Fyers 15-minute bars.</div>
      {cc ? <>
        <h3>Daily bars: Fyers vs bhavcopy <span className="muted">({ymdhm(cc.created_at)})</span></h3>
        <div className="sub">{int(cc.contracts)} random contracts ({int(cc.contracts_with_fyers_data)} found on Fyers), {int(cc.days_in_both)} contract-days in both:
          {" "}all of O/H/L/C equal on {num(cc.ohlc_match_pct)}% · contracts {num(cc.contracts_match_pct)}% · OI {num(cc.oi_match_pct)}% · IV present {num(cc.iv_present_pct)}%.
          {" "}Open, high and low agree almost everywhere; the close differs before Jul 2024, where the old bhavcopy reports NSE&apos;s closing price
          (volume-weighted last 30 minutes) and Fyers the last trade.</div>
      </> : <div className="empty">No cross-check yet.</div>}
      {ex ? <>
        <h3>Final trades re-priced from 15-minute bars <span className="muted">({ymdhm(ex.created_at)})</span></h3>
        <div className="sub">{int(ex.trades)} trades, {int(ex.priced_from_fyers)} priced from Fyers ({int(ex.no_fyers_bars)} without Fyers bars kept unchanged).
          {" "}Entry open equal to the bhavcopy open: {num(ex.entry_open_match_pct)}%. On average the 09:15–09:30 typical price is {pct(ex.avg_first15_vs_open_pct)} and the
          {" "}09:30 price {pct(ex.avg_0930_vs_open_pct)} from the opening print. Mean net return per trade on premium (clustered t).</div>
        <div className="table-wrap"><table>
          <thead><tr><th>Experiment</th><th>Period</th><th className="num">Trades</th>
            {VARIANTS.map(([k, label]) => <th key={k} className="num">{label}</th>)}</tr></thead>
          <tbody>{Object.entries(ex.results || {}).flatMap(([eid, per]: [string, any]) => PERIODS.filter((p) => per[p]).map((p) => (
            <tr key={eid + p}><td>{eid}</td><td>{p}</td><td className="num">{int(per[p].bhav_daily.trades)}</td>
              {VARIANTS.map(([k]) => <td key={k} className={`num ${tone(per[p][k].avg_ret_pct)}`}>{pct(per[p][k].avg_ret_pct)} <span className="muted">({num(per[p][k].t_clustered)})</span></td>)}
            </tr>)))}</tbody>
        </table></div>
      </> : <div className="empty">No execution check yet.</div>}
    </div>
  );
}
