"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import { int, num } from "@/lib/format";
import { REGIME_LABEL, type SwingRow, type SwingSignals as Signals } from "@/lib/swing";

const tick = (s: string) => s.replace(/^NSE:/, "").replace(/-EQ$/, "");

export default function SwingSignals({ experiments }: { experiments: SwingRow[] }) {
  const done = experiments.filter((e) => e.status === "done");
  const [id, setId] = useState("");
  const [capital, setCapital] = useState("1000000");
  const [data, setData] = useState<Signals | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = async () => {
    const exp = id || done[0]?.id;
    if (!exp) return;
    setBusy(true); setErr(null);
    try { setData(await api<Signals>(`/api/swing/experiments/${exp}/signals?capital=${Number(capital) || 1000000}`)); }
    catch (e) { setErr((e as Error).message); }
    finally { setBusy(false); }
  };
  return (
    <div className="card">
      <h2>Next-session candidates (paper trading)</h2>
      <div className="row">
        <select value={id || done[0]?.id || ""} onChange={(e) => setId(e.target.value)}>
          {done.map((e) => <option key={e.id} value={e.id}>{e.id} · {e.name}</option>)}
        </select>
        <label className="muted">Capital ₹ <input style={{ width: 120 }} value={capital} onChange={(e) => setCapital(e.target.value)} /></label>
        <button className="primary" disabled={busy || !done.length} onClick={load}>{busy ? "Computing…" : "Show candidates"}</button>
      </div>
      <div className="sub">Rules of the chosen experiment applied to the last stored close. Enter at the next open; stop = fill − stop ATRs; close by the session
        before the expiry shown. Only experiments that ran are listed. A candidate list is not a recommendation: use it to paper trade and record real fills.</div>
      {err && <div className="err-text" style={{ marginTop: 8 }}>{err}</div>}
      {data && <>
        <div className="sub" style={{ marginTop: 10 }}>Signal day <b>{data.signal_day}</b> · regime <b>{REGIME_LABEL[data.regime] || data.regime}</b> · breadth (above 50-EMA) {num(data.breadth50_pct)}% ·
          {" "}{data.candidates} candidates · the experiment holds at most {data.max_positions} positions</div>
        <div className="table-wrap" style={{ marginTop: 8 }}><table>
          <thead><tr><th>#</th><th>Stock</th><th>Side</th><th>Setup</th><th className="num">Score</th><th className="num">Close</th><th className="num">ATR14</th>
            <th className="num">Stop (if filled at close)</th><th className="num">Qty</th><th className="num">Lot</th><th className="num">Lots</th><th>Exit by expiry</th>
            <th className="num">Trend q</th><th className="num">RS 126d</th><th className="num">From 52w high</th><th className="num">Rel vol</th></tr></thead>
          <tbody>{data.top.map((r, i) => (
            <tr key={r.symbol + r.side}><td className="muted">{i + 1}</td><td className="ticker">{tick(r.symbol)}</td><td>{r.side}</td><td>{r.setup}</td>
              <td className="num">{num(r.score)}</td><td className="num">{num(r.close)}</td><td className="num">{num(r.atr14)}</td>
              <td className="num">{num(r.stop_if_filled_at_close)}</td><td className="num">{int(r.qty)}</td><td className="num">{int(r.lot_size)}</td>
              <td className="num">{num(r.lots)}</td><td>{r.expiry}</td><td className="num">{num(r.trend_q90)}</td><td className="num">{num(r.rs_126)}</td>
              <td className="num">{num(r.dist_52wh_pct)}%</td><td className="num">{num(r.rel_vol)}</td></tr>))}
            {!data.top.length && <tr><td colSpan={16} className="empty">No candidates on {data.signal_day}.</td></tr>}</tbody>
        </table></div>
      </>}
    </div>
  );
}
