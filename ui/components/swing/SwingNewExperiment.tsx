"use client";

import { useState } from "react";
import { post } from "@/lib/api";
import type { SwingOverview } from "@/lib/swing";
import { useToast } from "@/components/Toast";

// One controlled change per experiment: start from a baseline, change one knob, write down why BEFORE running.
const REGIMES = [["4", "Strong bull"], ["3", "Weak bull"], ["2", "Sideways"], ["1", "Weak bear"], ["0", "Strong bear"]] as const;

export default function SwingNewExperiment({ overview, onDone }: { overview?: SwingOverview; onDone: (id: string) => void }) {
  const toast = useToast();
  const [name, setName] = useState("");
  const [hyp, setHyp] = useState("");
  const [setups, setSetups] = useState<string[]>(["breakout", "pullback"]);
  const [sides, setSides] = useState<string[]>(["long"]);
  const [ranker, setRanker] = useState("trend_score");
  const [vehicle, setVehicle] = useState("futures");
  const [regLong, setRegLong] = useState<string[]>(["2", "3", "4"]);
  const [n, setN] = useState({ stop_atr: "2", trail_atr: "3", max_positions: "10", risk_pct: "1", capital: "1000000",
                               breakout_min_rel_vol: "1.5", min_sessions_to_expiry: "5", cash_yield_pct_year: "0" });
  const [retain, setRetain] = useState(false);
  const [contraction, setContraction] = useState(false);
  const [weekly, setWeekly] = useState(false);
  const [trendExit, setTrendExit] = useState("");
  const [busy, setBusy] = useState(false);
  const toggle = (list: string[], set: (v: string[]) => void, v: string) => set(list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);
  const fromTemplate = async (key: string) => {
    setBusy(true);
    try {
      const r = await post<{ id: string }>("/api/swing/experiments", { template: key });
      toast(`Registered ${r.id}. Commit research/swing/${r.id}.json, then run it.`);
      onDone(r.id);
    } catch (e) { toast((e as Error).message, "err"); } finally { setBusy(false); }
  };
  const canRetain = vehicle === "cash" && setups.includes("rotation");
  const submit = async () => {
    const spec = {
      name, hypothesis: hyp,
      strategy: { setups, sides, ranker, regime_long: regLong.map(Number), breakout_min_rel_vol: Number(n.breakout_min_rel_vol),
                  require_contraction: contraction, require_weekly_trend: weekly },
      exits: { stop_atr: Number(n.stop_atr), trail_atr: Number(n.trail_atr) || null, trend_exit: trendExit || null,
               min_sessions_to_expiry: Number(n.min_sessions_to_expiry), rotation_retain: canRetain && retain },
      portfolio: { max_positions: Number(n.max_positions), risk_pct: Number(n.risk_pct), capital: Number(n.capital),
                   cash_yield_pct_year: Number(n.cash_yield_pct_year) || 0 },
      costs: { vehicle },
      ...(ranker === "model" ? { model: { type: "logit", l2: 1.0, embargo_sessions: 25, first_test_year: 2010 } } : {}),
    };
    if (vehicle === "cash" && sides.includes("short")) { toast("Cash delivery cannot be shorted overnight: use futures for shorts.", "err"); return; }
    setBusy(true);
    try {
      const r = await post<{ id: string }>("/api/swing/experiments", { spec });
      toast(`Registered ${r.id} (frozen). Commit research/swing/${r.id}.json, then run it.`);
      onDone(r.id);
    } catch (e) { toast((e as Error).message, "err"); } finally { setBusy(false); }
  };
  const field = (k: keyof typeof n, label: string) => (
    <label className="muted" key={k}>{label} <input style={{ width: 90 }} value={n[k]} onChange={(e) => setN({ ...n, [k]: e.target.value })} /></label>
  );
  return (
    <>
      <div className="card">
        <h2>Register a baseline</h2>
        <div className="table-wrap"><table>
          <tbody>{(overview?.templates || []).map((t) => (
            <tr key={t.key}><td className="ticker">{t.name}<div className="sl-hyp">{t.hypothesis}</div></td>
              <td className="num"><button className="small" disabled={busy} onClick={() => fromTemplate(t.key)}>Register</button></td></tr>))}</tbody>
        </table></div>
      </div>
      <div className="card">
        <h2>Register your own variant</h2>
        <div className="sub" style={{ marginBottom: 10 }}>Change ONE thing against a baseline and state the expected effect before running. The spec is frozen on
          registration and every run counts as a trial in the deflated Sharpe ratio, so trying many variants raises the bar for all of them.</div>
        <div className="row" style={{ marginBottom: 8 }}>
          <input placeholder="Name" style={{ flex: 1 }} value={name} onChange={(e) => setName(e.target.value)} />
        </div>
        <textarea placeholder="Hypothesis: what you expect and why (required)" rows={3} style={{ width: "100%", boxSizing: "border-box" }}
                  value={hyp} onChange={(e) => setHyp(e.target.value)} />
        <div className="row" style={{ marginTop: 10 }}>
          <span className="muted">Setups</span>
          {["breakout", "pullback", "rotation"].map((s) => <label className="chk" key={s}><input type="checkbox" checked={setups.includes(s)} onChange={() => toggle(setups, setSetups, s)} />{s}</label>)}
          <span className="muted" style={{ marginLeft: 12 }}>Sides</span>
          {["long", "short"].map((s) => <label className="chk" key={s}><input type="checkbox" checked={sides.includes(s)} onChange={() => toggle(sides, setSides, s)} />{s}</label>)}
          <span className="muted" style={{ marginLeft: 12 }}>Ranking</span>
          <select value={ranker} onChange={(e) => setRanker(e.target.value)}>
            <option value="trend_score">Trend score</option><option value="momentum">12-1 momentum</option>
            <option value="random">Random (null model)</option><option value="model">Logistic regression</option>
          </select>
          <span className="muted" style={{ marginLeft: 12 }}>Vehicle</span>
          <select value={vehicle} onChange={(e) => setVehicle(e.target.value)}><option value="futures">Stock futures</option><option value="cash">Cash delivery</option></select>
        </div>
        <div className="row" style={{ marginTop: 10 }}>
          <span className="muted">Longs allowed in</span>
          {REGIMES.map(([v, l]) => <label className="chk" key={v}><input type="checkbox" checked={regLong.includes(v)} onChange={() => toggle(regLong, setRegLong, v)} />{l}</label>)}
        </div>
        <div className="row" style={{ marginTop: 10 }}>
          {field("stop_atr", "Stop ATRs")}{field("trail_atr", "Trailing ATRs (0 = off)")}{field("breakout_min_rel_vol", "Breakout volume ×")}
          {field("min_sessions_to_expiry", "Min sessions to expiry")}
        </div>
        <div className="row" style={{ marginTop: 10 }}>
          {field("max_positions", "Max positions")}{field("risk_pct", "Risk % / trade")}{field("capital", "Capital ₹")}
          {field("cash_yield_pct_year", "Idle cash earns % / yr")}
          {canRetain && <label className="chk"><input type="checkbox" checked={retain} onChange={(e) => setRetain(e.target.checked)} />Keep names still in the top set (no expiry exit)</label>}
          <label className="chk"><input type="checkbox" checked={contraction} onChange={(e) => setContraction(e.target.checked)} />Breakout needs a volatility contraction</label>
          <label className="chk"><input type="checkbox" checked={weekly} onChange={(e) => setWeekly(e.target.checked)} />Weekly trend must agree</label>
          <label className="muted">Trend exit <select value={trendExit} onChange={(e) => setTrendExit(e.target.value)}>
            <option value="">none</option><option value="ema20">close beyond EMA 20</option><option value="ema50">close beyond EMA 50</option></select></label>
        </div>
        <div className="row" style={{ marginTop: 12 }}>
          <span className="sub">Research {overview?.periods.research_start} → {overview?.periods.holdout_start} (holdout after, scored once).</span>
          <span className="spacer" />
          <button className="primary" disabled={busy || !name.trim() || hyp.trim().length < 20 || !setups.length || !sides.length} onClick={submit}>Register (freeze)</button>
        </div>
      </div>
    </>
  );
}
