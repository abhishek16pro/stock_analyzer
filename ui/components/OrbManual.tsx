"use client";

// ORB Lab "Backtest my settings": the user's own settings of the ORB strategy (opening range breakout + reversal)
// on one stock, over all stored 1-minute data (or a date range). No optimisation and no hold-out period.
// Points and R, no brokerage.

import { useEffect, useMemo, useRef, useState } from "react";
import {
  api, post,
  type Orb2ManualField, type Orb2ManualResult, type Orb2ManualSchema, type Orb2ManualSetup, type Orb2Metrics,
  type Orb2ParamValue, type Orb2Setup, type Orb2TradeKind, type SectorMoney, type SectorPeriod, entryRowFor,
} from "@/lib/api";
import { int, num } from "@/lib/format";
import { useToast } from "@/components/Toast";
import { EquityChart } from "@/components/Charts";
import { TradeChart } from "@/components/TradeChart";
import { KindFilter, LEG_LABEL, MetricsTable, REGIME_LABEL, SETUP_LABEL, SETUPS, pctv, pf, pointNote, shortTicker, signed, toneOf } from "@/components/orb2-shared";

/** Settings handed over from an optimiser report ("Use these settings"). `nonce` makes repeated clicks count. */
export type ManualPreset = { symbol: string; setup: Orb2ManualSetup; values: Record<string, Orb2ParamValue>; source: string; nonce: number };

type Values = Record<Orb2ManualSetup, Record<string, Orb2ParamValue>>;
const STRATEGY: Orb2ManualSetup = "orb";
/** Settings depend on the trading day (NSE 09:15–15:15 square-off, MCX 09:00–23:15), so schema and values are kept per session. */
const sessionKey = (symbol: string) => (symbol.startsWith("MCX:") ? "MCX" : "NSE");
const defaultsOf = (s: Orb2ManualSchema): Values => ({ orb: { ...s.orb.defaults } });
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function applies(f: Orb2ManualField, v: Record<string, Orb2ParamValue>) {
  for (const [k, rule] of Object.entries(f.show || {})) {
    if (rule === "positive" ? !(Number(v[k]) > 0) : !rule.includes(Number(v[k]))) return false;
  }
  return true;
}

function unitOf(f: Orb2ManualField, v: Record<string, Orb2ParamValue>) {
  if (!f.unit) return "";
  if (typeof f.unit === "string") return f.unit;
  const [k, map] = Object.entries(f.unit)[0];
  return map[String(Number(v[k]))] ?? "";
}

export default function OrbManual({ stocks, preset, defaultRisk }: {
  stocks: { symbol: string; ticker: string; name: string; first: string | null; last: string | null; exchange?: string | null; point_value?: number | null }[];
  preset: ManualPreset | null;
  defaultRisk: number;
}) {
  const toast = useToast();
  const [schemas, setSchemas] = useState<Record<string, Orb2ManualSchema>>({});
  const [schemaErr, setSchemaErr] = useState<string | null>(null);
  const [valuesBy, setValuesBy] = useState<Record<string, Values>>({});
  const [symbol, setSymbol] = useState("");
  const sk = sessionKey(symbol);
  const schema = schemas[sk] ?? null;
  const values = valuesBy[sk] ?? (schema ? defaultsOf(schema) : null);
  const setValues = (v: Values) => setValuesBy((m) => ({ ...m, [sk]: v }));
  const appliedPreset = useRef<number | null>(null);
  const [filter, setFilter] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [risk, setRisk] = useState(String(defaultRisk));
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [res, setRes] = useState<Orb2ManualResult | null>(null);
  const [view, setView] = useState<Orb2Setup>("orb");

  useEffect(() => { // one schema per session, fetched the first time a stock of that session is picked
    if (schemas[sk]) return;
    api<Orb2ManualSchema>(`/api/orb2/manual/schema${symbol ? `?symbol=${encodeURIComponent(symbol)}` : ""}`).then(
      (s) => setSchemas((m) => ({ ...m, [sk]: s })), (e) => setSchemaErr((e as Error).message));
  }, [sk]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { // settings handed over from an optimiser report; waits for that stock's session schema
    if (!preset || appliedPreset.current === preset.nonce) return;
    setSymbol(preset.symbol);
    const pk = sessionKey(preset.symbol);
    const sc = schemas[pk];
    if (!sc) return;
    appliedPreset.current = preset.nonce;
    setValuesBy((m) => {
      const base = m[pk] ?? defaultsOf(sc);
      return { ...m, [pk]: { ...base, [preset.setup]: { ...sc[preset.setup].defaults, ...preset.values } } };
    });
    setErr(null);
    toast(`Loaded the optimised settings for ${shortTicker(preset.symbol)} (${preset.source}). Change anything, then Run.`);
  }, [preset?.nonce, schemas]); // eslint-disable-line react-hooks/exhaustive-deps

  const shown = useMemo(() => {
    const q = filter.trim().toLowerCase();
    return stocks.filter((s) => !q || s.ticker.toLowerCase().includes(q) || s.name.toLowerCase().includes(q));
  }, [stocks, filter]);
  const stock = stocks.find((s) => s.symbol === symbol);

  if (schemaErr) return <div className="card err-text">{schemaErr}</div>;
  if (!Object.keys(schemas).length) return <div className="card empty">Loading settings…</div>;

  function setVal(setup: Orb2ManualSetup, key: string, v: Orb2ParamValue) {
    setValuesBy((m) => {
      const cur = m[sk] ?? defaultsOf(schema!);
      return { ...m, [sk]: { ...cur, [setup]: { ...cur[setup], [key]: v } } };
    });
  }

  async function run() {
    if (!symbol) return;
    setBusy(true);
    setErr(null);
    try {
      const body: Record<string, unknown> = { symbol, risk_amount: Number(risk) || defaultRisk };
      if (start) body.start = start;
      if (end) body.end = end;
      body[STRATEGY] = values![STRATEGY];
      const r = await post<Orb2ManualResult>("/api/orb2/manual", body);
      setRes(r);
      setView(STRATEGY);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const v = values?.[STRATEGY];
  const canRun = !!symbol && !!v && !busy;

  return (
    <div className="bt">
      <aside className="card bt-form">
        <h2>Backtest my settings</h2>
        <input type="search" placeholder="Search stock" value={filter} onChange={(e) => setFilter(e.target.value)} style={{ width: "100%" }} />
        <div style={{ maxHeight: 170, overflow: "auto", margin: "6px 0" }}>
          {shown.map((s) => (
            <label key={s.symbol} className="chk" style={{ display: "flex", padding: "2px 0" }}>
              <input type="radio" name="orb2-manual-stock" checked={symbol === s.symbol} onChange={() => setSymbol(s.symbol)} />
              <span className="ticker">{s.ticker}</span>
              {s.exchange === "MCX" && <span className="mcx-tag" title="MCX commodity futures, continuous series">MCX</span>}
              <span className="name">{s.name}</span>
            </label>
          ))}
          {!shown.length && <div className="sub">No stock with 1-minute data matches. Download history on Select stocks first.</div>}
        </div>

        <fieldset>
          <legend>Period &amp; size</legend>
          <label className="field"><span>From<small>empty = first stored day</small></span><input type="date" value={start} onChange={(e) => setStart(e.target.value)} /></label>
          <label className="field"><span>To<small>empty = last stored day</small></span><input type="date" value={end} onChange={(e) => setEnd(e.target.value)} /></label>
          <label className="field"><span>Risk per trade (₹)<small>only for the ₹ figures</small></span><input type="number" min={1} value={risk} onChange={(e) => setRisk(e.target.value)} /></label>
          {stock && <div className="sub">{stock.ticker}: 1-minute data {stock.first?.slice(0, 10)} → {stock.last?.slice(0, 10)}</div>}
          {stock && schema && schema.session.name !== "NSE" && (
            <div className="sub">
              {schema.session.name} day {schema.session.start}–{schema.session.close}; open trades close at {schema.session.square_off}.
              {pointNote(stock.point_value) ? ` ${pointNote(stock.point_value)}.` : ""}
            </div>
          )}
        </fieldset>

        {(!schema || !values) && <fieldset><div className="sub">Loading {sk} settings…</div></fieldset>}
        {schema && values && (
          <fieldset>
            <legend>ORB strategy: opening range breakout + reversal</legend>
            <div className="sub">Breakout: the day&apos;s first 1-minute close above the range high buys, below the range low sells, at
              that close. Reversal: the breakout fails (a close back inside the range), price consolidates for &quot;Consolidation&quot; candles, and a
              close beyond that box on the side opposite the breakout opens the opposite trade. At most one breakout and one
              reversal a day; each trade is held to its stop, target or the square-off.</div>
            {schema[STRATEGY].groups.map((g) => (
              <div key={g.group}>
                <div className="sub" style={{ fontWeight: 600, margin: "10px 0 2px" }}>{g.group}</div>
                {g.fields.filter((f) => applies(f, values[STRATEGY])).map((f) => (
                  <ParamField key={f.key} f={f} value={values[STRATEGY][f.key]} unit={unitOf(f, values[STRATEGY])}
                    changed={String(values[STRATEGY][f.key]) !== String(schema[STRATEGY].defaults[f.key])}
                    onChange={(x) => setVal(STRATEGY, f.key, x)} />
                ))}
              </div>
            ))}
            <button className="small" style={{ marginTop: 6 }}
              onClick={() => setValues({ ...values, [STRATEGY]: { ...schema[STRATEGY].defaults } })}>Reset to defaults</button>
          </fieldset>
        )}

        <fieldset>
          <div className="row">
            <button className="primary" disabled={!canRun} onClick={run}>
              {busy ? "Running…" : `Run backtest${symbol ? ` · ${shortTicker(symbol)}` : ""}`}
            </button>
          </div>
          {err && <div className="err-text" style={{ marginTop: 6 }}>{err}</div>}
          <div className="sub">Settings shown in blue differ from the defaults. Hover a setting for its explanation; full guide in ORB_LAB_PARAMETERS.md.</div>
        </fieldset>
      </aside>

      <section style={{ minWidth: 0 }}>
        {!res ? (
          <div className="card empty">
            Pick a stock, set your values and press Run backtest. It runs on all stored history
            (or the period you set), with no optimisation and no hold-out months. Tip: in an optimiser report, “Use these settings” loads them here.
          </div>
        ) : (
          <ManualResults res={res} view={view} setView={setView} />
        )}
      </section>
    </div>
  );
}

function ParamField({ f, value, unit, changed, onChange }: {
  f: Orb2ManualField; value: Orb2ParamValue; unit: string; changed: boolean; onChange: (v: Orb2ParamValue) => void;
}) {
  const label = (
    <span title={f.help}>
      {f.label}
      <small>{unit ? `${unit} · ` : ""}{f.help}</small>
    </span>
  );
  if (f.kind === "choice") {
    return (
      <label className={`field wide ${changed ? "changed" : ""}`}>
        {label}
        <select value={String(Number(value))} onChange={(e) => onChange(Number(e.target.value))}>
          {(f.options || []).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
        </select>
      </label>
    );
  }
  if (f.kind === "time") {
    return (
      <label className={`field ${changed ? "changed" : ""}`}>
        {label}
        <input type="time" step={60} min={f.min != null ? String(f.min) : undefined} max={f.max != null ? String(f.max) : undefined}
          value={String(value)} onChange={(e) => onChange(e.target.value)} />
      </label>
    );
  }
  return (
    <label className={`field ${changed ? "changed" : ""}`}>
      {label}
      <input type="number" value={String(value)} min={f.min ?? undefined} max={f.max ?? undefined} step={f.step ?? "any"}
        onChange={(e) => onChange(e.target.value)} />
    </label>
  );
}

// ------------------------------------------------------------------ results

const PERIOD_LABEL: Record<SectorPeriod, string> = { full: "Whole window", optimisation: "Tuning months", verification: "Unseen months" };

/** Sector lab: every trade sized to the same capital, after brokerage, taxes and slippage. */
function MoneyTiles({ m, capital, cost }: { m: Partial<Record<SectorPeriod, SectorMoney>>; capital?: number | null; cost?: number }) {
  const periods = (["full", "optimisation", "verification"] as SectorPeriod[]).filter((k) => m[k]);
  return (
    <div style={{ marginTop: 12 }}>
      <div className="table-wrap">
        <table>
          <thead>
            <tr><th>After costs</th><th className="num">Trades</th><th className="num">Win %</th><th className="num">Return</th><th className="num">Net ₹</th>
              <th className="num">Avg / trade</th><th className="num">PF</th><th className="num">Max DD</th><th className="num">Return / DD</th></tr>
          </thead>
          <tbody>
            {periods.map((k) => {
              const x = m[k]!;
              return (
                <tr key={k}>
                  <td>{PERIOD_LABEL[k]}</td><td className="num">{int(x.trades)}</td>
                  <td className="num">{x.trades ? num(x.win_rate) : "–"}</td>
                  <td className={`num ${toneOf(x.roi_pct)}`}>{x.trades ? `${signed(x.roi_pct)}%` : "–"}</td>
                  <td className={`num ${toneOf(x.net_profit)}`}>{x.trades ? `₹${int(x.net_profit)}` : "–"}</td>
                  <td className={`num ${toneOf(x.avg_ret_pct)}`}>{x.trades ? `${signed(x.avg_ret_pct, 3)}%` : "–"}</td>
                  <td className="num">{x.trades ? pf(x.profit_factor) : "–"}</td>
                  <td className="num">{x.trades ? `${num(x.max_dd_pct)}%` : "–"}</td>
                  <td className={`num ${toneOf(x.ret_dd)}`}>{x.trades ? num(x.ret_dd) : "–"}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <div className="sub">
        Every trade sized to ₹{int(capital)}; {num(cost)}% round-trip brokerage, taxes and slippage taken off each trade.
        Return = sum of per-trade returns on that capital (no compounding).
      </div>
    </div>
  );
}

/** Results of one run (also used by the Sector lab for one stock with another stock's settings). */
export function ManualResults({ res, view, setView, title, note }: {
  res: Orb2ManualResult; view: Orb2Setup; setView: (s: Orb2Setup) => void; title?: string; note?: string;
}) {
  const avail = SETUPS.filter((k) => res.results[k]);
  const r = res.results[view] ?? res.results[avail[0]]!;
  const s = r.summary;
  const d = res.data;
  const sq = d.session?.square_off ?? "15:15";
  const hasContract = r.trades.some((t) => t.contract);
  const showLeg = view === "combined" || r.trades.some((t) => t.setup === "reversal");  // breakout / reversal trades inside one run
  const cols = 15 + (showLeg ? 1 : 0) + (hasContract ? 1 : 0);
  const [page, setPage] = useState(0);
  const [sel, setSel] = useState(0);                  // index into list of the trade drawn below the table
  const [kind, setKind] = useState<Orb2TradeKind>("all");   // breakout / reversal filter (trades table, entry-time table)
  useEffect(() => { setPage(0); setSel(0); }, [view, res, kind]);
  const list = useMemo(() => (kind === "all" ? r.trades : r.trades.filter((t) => t.setup === kind)), [r.trades, kind]);
  const per = 50;
  const pages = Math.max(1, Math.ceil(list.length / per));
  const rows = list.slice(page * per, (page + 1) * per);
  const picked = list[Math.min(sel, list.length - 1)];
  const pick = (k: number) => { setSel(k); setPage(Math.floor(k / per)); };
  const tiles: [string, string, string][] = [
    ["Trades", int(s.trades), `${d.tradable_sessions} tradable sessions`],
    ["Win rate", pctv(s.win_rate), `${s.wins ?? 0} won · ${s.losses ?? 0} lost`],
    ["Net points", signed(s.net_pts), `avg ${signed(s.avg_pts, 2)} / trade`],
    ["Profit factor", pf(s.profit_factor), `payoff ${num(s.payoff)}`],
    ["Expectancy", `${signed(s.expectancy_r, 3)} R`, s.expectancy_r_90 && s.expectancy_r_90[0] !== null ? `90%: ${signed(s.expectancy_r_90[0])} … ${signed(s.expectancy_r_90[1])}` : "per trade"],
    ["Max drawdown", `${num(s.max_dd_pts)} pts`, `${num(s.max_dd_r)} R`],
  ];

  return (
    <>
      <div className="card" style={{ marginTop: 0 }}>
        <h2>
          {title ?? `${shortTicker(res.symbol)} · my settings`}
          <span className="right row">
            <span className="muted">
              {d.first} → {d.last} · {d.sessions} sessions · typical day range ~{d.median_atr_pct != null ? `${num(d.median_atr_pct)}%` : "–"}
              {d.session && d.session.name !== "NSE" ? ` · ${d.session.name} ${d.session.start}–${d.session.square_off}` : ""}
              {pointNote(d.point_value) ? ` · ${pointNote(d.point_value)}` : ""} · {res.runtime_sec}s
            </span>
            {avail.length > 1 && <div className="seg">
              {avail.map((k) => <button key={k} className={view === k ? "on" : ""} onClick={() => setView(k)}>{SETUP_LABEL[k]}</button>)}
            </div>}
          </span>
        </h2>
        {s.trades === 0 ? <div className="note">No trades with these settings in this period. Check the opening range and the entry cut-off, and run again.</div> : (
          <div className="kpis">
            {tiles.map(([l, v, sub]) => <div key={l} className="kpi"><div className="l">{l}</div><div className="v">{v}</div><div className="s">{sub}</div></div>)}
          </div>
        )}
        {note ? <div className="sub">{note}</div> : <div className="sub">
          Whole period, no hold-out: these numbers are in-sample if you tuned the settings on this same data. Points are {d.point_value ? "price points (× the ₹ per point for one lot)" : "per share"}, before brokerage.
        </div>}
        {r.money && <MoneyTiles m={r.money} capital={res.capital} cost={res.cost_pct} />}
      </div>

      {r.rules && (
        <div className="card">
          <h2>{SETUP_LABEL[view]} rules in words</h2>
          <div className="table-wrap">
            <table><tbody>{r.rules.map(([k, v]) => <tr key={k}><td style={{ width: 240 }}>{k}</td><td>{v}</td></tr>)}</tbody></table>
          </div>
        </div>
      )}

      <div className="card">
        <h2>Statistics {r.by_setup && <span className="right muted">whole strategy, then its breakout and reversal trades separately</span>}</h2>
        <MetricsTable cols={[
          ...avail.map((k) => ({ label: SETUP_LABEL[k], m: res.results[k]!.summary, muted: k !== view })),
          ...Object.entries(r.by_setup || {}).map(([k, m]) => ({ label: `${LEG_LABEL[k] ?? k} trades`, m, muted: true })),
        ]} risk={res.risk_amount} />
        <div className="sub">₹ assumes ₹{int(res.risk_amount)} risked per trade; size changes ₹ only, not points, R or win rate.</div>
      </div>

      <div className="card">
        <h2>Cumulative points · {SETUP_LABEL[view]}</h2>
        <EquityChart data={r.equity} unit="pts" />
      </div>

      <div className="mini-tables" style={{ marginTop: 14 }}>
        <div className="card" style={{ marginTop: 0 }}>
          <h2>By month</h2>
          <div className="table-wrap" style={{ maxHeight: 480 }}>
            <table>
              <thead><tr><th>Month</th><th className="num">Trades</th><th className="num">Win %</th><th className="num">PF</th><th className="num">R / trade</th><th className="num">Points</th></tr></thead>
              <tbody>
                {r.months.map((mo) => (
                  <tr key={mo.month}>
                    <td>{MONTHS[Number(mo.month.slice(5, 7)) - 1]} {mo.month.slice(0, 4)}</td>
                    <td className="num">{int(mo.trades)}</td><td className="num">{num(mo.win_rate)}</td><td className="num">{pf(mo.profit_factor)}</td>
                    <td className={`num ${toneOf(mo.expectancy_r)}`}>{signed(mo.expectancy_r, 3)}</td>
                    <td className={`num ${toneOf(mo.net_pts)}`}>{signed(mo.net_pts)}</td>
                  </tr>
                ))}
                {!r.months.length && <tr><td colSpan={6} className="muted">No trades.</td></tr>}
              </tbody>
            </table>
          </div>
        </div>
        <div className="card" style={{ marginTop: 0 }}>
          <h2>By market regime at entry</h2>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Regime</th><th className="num">Trades</th><th className="num">Win %</th><th className="num">PF</th><th className="num">R / trade</th><th className="num">Points</th></tr></thead>
              <tbody>
                {(["trending", "sideways", "high_vol"] as const).map((k) => {
                  const g: Orb2Metrics = r.regimes[k] || { trades: 0 };
                  return (
                    <tr key={k}>
                      <td>{REGIME_LABEL[k]}</td><td className="num">{int(g.trades)}</td>
                      <td className="num">{g.trades ? num(g.win_rate) : "–"}</td><td className="num">{g.trades ? pf(g.profit_factor) : "–"}</td>
                      <td className={`num ${toneOf(g.expectancy_r)}`}>{g.trades ? signed(g.expectancy_r, 3) : "–"}</td>
                      <td className={`num ${toneOf(g.net_pts)}`}>{g.trades ? signed(g.net_pts) : "–"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <div className="sub">Compared with the same stock over its last 60 sessions: high volatility = top 25% range expansion, trending = top 33% directional move, else sideways.</div>
        </div>
      </div>

      {(r.by_entry_time || r.trigger_test) && (
        <div className="mini-tables" style={{ marginTop: 14 }}>
          {r.by_entry_time && (
            <div className="card" style={{ marginTop: 0 }}>
              <h2>By entry time{showLeg && <KindFilter kind={kind} setKind={setKind} />}</h2>
              <div className="table-wrap">
                <table>
                  <thead><tr><th>Entered</th><th className="num">Trades</th><th className="num">of which reversal</th><th className="num">Win %</th><th className="num">PF</th><th className="num">R / trade</th><th className="num">Points</th></tr></thead>
                  <tbody>
                    {r.by_entry_time.map((row) => ({ row, g: entryRowFor(row, kind) ?? { trades: 0 } })).map(({ row, g }) => (
                      <tr key={row.from}>
                        <td>{row.from}–{row.to}</td><td className="num">{int(g.trades)}</td><td className="num muted">{kind === "breakout" ? 0 : kind === "reversal" ? int(g.trades) : int(row.reversals)}</td>
                        <td className="num">{num(g.win_rate)}</td><td className="num">{pf(g.profit_factor)}</td>
                        <td className={`num ${toneOf(g.expectancy_r)}`}>{signed(g.expectancy_r, 3)}</td>
                        <td className={`num ${toneOf(g.net_pts)}`}>{signed(g.net_pts)}</td>
                      </tr>
                    ))}
                    {!r.by_entry_time.length && <tr><td colSpan={7} className="muted">No trades.</td></tr>}
                  </tbody>
                </table>
              </div>
              <div className="sub">Grouped by the hour the trade was opened. If late hours lose, trades taken late in the day are hurting the result.</div>
            </div>
          )}
          {r.trigger_test && (
            <div className="card" style={{ marginTop: 0 }}>
              <h2>Consolidation length test</h2>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr><th rowSpan={2}>Consolidation</th><th colSpan={4} className="num">Reversal trades</th><th colSpan={2} className="num">Whole strategy</th></tr>
                    <tr><th className="num">Trades</th><th className="num">Win %</th><th className="num">R / trade</th><th className="num">Points</th><th className="num">R / trade</th><th className="num">Points</th></tr>
                  </thead>
                  <tbody>
                    {r.trigger_test.map((z) => (
                      <tr key={z.trigger} style={z.yours ? { fontWeight: 600 } : undefined}>
                        <td>{z.label}{z.yours && <span className="muted"> (yours)</span>}</td>
                        <td className="num">{int(z.reversal.trades)}</td>
                        <td className="num">{z.reversal.trades ? num(z.reversal.win_rate) : "–"}</td>
                        <td className={`num ${toneOf(z.reversal.expectancy_r)}`}>{z.reversal.trades ? signed(z.reversal.expectancy_r, 3) : "–"}</td>
                        <td className={`num ${toneOf(z.reversal.net_pts)}`}>{z.reversal.trades ? signed(z.reversal.net_pts) : "–"}</td>
                        <td className={`num ${toneOf(z.all.expectancy_r)}`}>{signed(z.all.expectancy_r, 3)}</td>
                        <td className={`num ${toneOf(z.all.net_pts)}`}>{signed(z.all.net_pts)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="sub">Your settings with only the consolidation length changed. Few reversal trades (under ~30) is not enough to judge a length.</div>
            </div>
          )}
        </div>
      )}

      <div className="card">
        <h2>Trades · {SETUP_LABEL[view]}{showLeg && <KindFilter kind={kind} setKind={setKind} />}</h2>
        <div className="table-wrap" style={{ maxHeight: 460 }}>
          <table>
            <thead>
              <tr><th>Day</th>{showLeg && <th>Trade</th>}{hasContract && <th>Contract</th>}<th>Side</th><th>In</th><th>Out</th>
                <th className="num">Entry</th><th className="num">Stop</th><th className="num">Target</th><th className="num">Exit</th><th>Reason</th>
                <th className="num">Points</th><th className="num">R</th><th className="num">MFE</th><th className="num">MAE</th><th>Regime</th></tr>
            </thead>
            <tbody>
              {rows.map((t, i) => (
                <tr key={`${t.day}-${t.entry_time}-${i}`} className={`pick ${page * per + i === sel ? "sel" : ""}`}
                  onClick={() => setSel(page * per + i)} title="Show this trade on the chart below">
                  <td>{t.day}</td>
                  {showLeg && <td className="muted">{LEG_LABEL[t.setup] ?? t.setup}{t.setup === "reversal" && t.kind ? ` · ${t.kind}` : ""}</td>}
                  {hasContract && <td className="muted">{t.contract ? shortTicker(t.contract) : "–"}</td>}
                  <td className={t.side > 0 ? "up" : "down"}>{t.side > 0 ? "long" : "short"}</td>
                  <td>{t.entry_time}</td><td>{t.exit_time}</td>
                  <td className="num">{num(t.entry)}</td><td className="num muted">{num(t.stop)}</td><td className="num muted">{num(t.target)}</td>
                  <td className="num">{num(t.exit)}</td>
                  <td className="muted">{t.reason === "eod" ? `${sq} close` : t.reason === "reverse" ? "reversed" : t.reason}{t.partial ? " · partial" : ""}</td>
                  <td className={`num ${toneOf(t.pts)}`}>{signed(t.pts)}</td>
                  <td className={`num ${toneOf(t.r)}`}>{signed(t.r)}</td>
                  <td className="num muted">{num(t.mfe)}</td><td className="num muted">{num(t.mae)}</td>
                  <td className="muted">{t.regime ? REGIME_LABEL[t.regime] : "–"}</td>
                </tr>
              ))}
              {!rows.length && <tr><td colSpan={cols} className="muted">No trades.</td></tr>}
            </tbody>
          </table>
        </div>
        <div className="pager">
          <span>{int(list.length)}{kind !== "all" ? ` ${kind}` : ""} trades · click a row to see it on the chart below · times are 1-minute bar starts (IST); exit time is the end of the exit bar</span>
          <button className="small" disabled={page === 0} onClick={() => setPage(page - 1)}>Prev</button>
          <span>{page + 1} / {pages}</span>
          <button className="small" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>Next</button>
        </div>
        {picked && (
          <TradeChart
            symbol={res.symbol}
            trade={picked}
            sameDay={r.trades.filter((t) => t.day === picked.day)}
            config={res.results[(picked.setup in res.results ? picked.setup : view) as Orb2Setup]?.config ?? r.config}
            title={`${LEG_LABEL[picked.setup] ?? picked.setup}${picked.setup === "reversal" && picked.kind ? ` (${picked.kind})` : ""}`}
            position={`trade ${int(Math.min(sel, list.length - 1) + 1)} of ${int(list.length)}`}
            onPrev={sel > 0 ? () => pick(sel - 1) : undefined}
            onNext={sel + 1 < list.length ? () => pick(sel + 1) : undefined}
          />
        )}
      </div>
    </>
  );
}
