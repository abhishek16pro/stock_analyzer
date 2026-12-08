"use client";

import { useEffect, useMemo, useState } from "react";
import {
  api, del, post, usePoll,
  type BacktestMeta, type BreakdownRow, type Metrics, type Params, type RunDetail, type RunSummary,
  type SweepDetail, type SweepSummary, type Trade,
} from "@/lib/api";
import { int, num, ymdhm } from "@/lib/format";
import { useToast } from "@/components/Toast";
import { EquityChart, SignedColumns } from "@/components/Charts";
import { ParamChips, ParamForm } from "@/components/ParamForm";

const ALL = "__all";
const CUSTOM = "__custom";
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

const signed = (v: number | null | undefined, d = 0) =>
  v === null || v === undefined ? "–" : `${v > 0 ? "+" : ""}${d ? num(v) : int(v)}`;
const toneOf = (v: number | null | undefined) => (!v ? "" : v > 0 ? "up" : "down");
const pf = (v: number | null | undefined) => (v !== null && v !== undefined && v >= 99 ? "∞" : num(v)); // 99 = no losing trades
const ticker = (s: string) => s.replace(/^NSE:/, "").replace(/-EQ$/, "");

export default function BacktestPage() {
  const toast = useToast();
  const meta = usePoll<BacktestMeta>("/api/backtest/meta", 60000);
  const m = meta.data;
  const [tab, setTab] = useState<"run" | "optimise">("run");
  const [params, setParams] = useState<Params | null>(null);
  const [universe, setUniverse] = useState("NIFTY 50");
  const [custom, setCustom] = useState<Set<string>>(new Set());
  const [filter, setFilter] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [name, setName] = useState("");
  const [runId, setRunId] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => { // deep link: /backtest?tab=optimise
    if (new URLSearchParams(window.location.search).get("tab") === "optimise") setTab("optimise");
  }, []);

  useEffect(() => {
    if (m && !params) {
      setParams({ ...m.defaults });
      setStart(m.coverage.first?.slice(0, 10) || "");
      setEnd(m.coverage.last?.slice(0, 10) || "");
    }
  }, [m, params]);

  const runs = usePoll<RunSummary[]>("/api/backtest/runs", 3000);
  useEffect(() => {
    if (runId === null && runs.data?.length) setRunId(runs.data[0].id);
  }, [runs.data, runId]);

  const universeBody = () => {
    if (universe === ALL) return { symbols: m!.symbols.map((s) => s.symbol) };
    if (universe === CUSTOM) return { symbols: [...custom] };
    return { universe };
  };
  const stockCount = !m ? 0 : universe === ALL ? m.symbols.length : universe === CUSTOM ? custom.size : (m.universes[universe] || []).length;

  async function run() {
    if (!params) return;
    setBusy(true);
    try {
      const r = await post<{ id: number }>("/api/backtest/runs", { params, start, end, name, ...universeBody() });
      setRunId(r.id);
      setTab("run");
      runs.reload();
      toast(`Backtest #${r.id} started on ${stockCount} stocks`);
    } catch (e) {
      toast((e as Error).message, "err");
    } finally {
      setBusy(false);
    }
  }

  function load(p: Params) {
    setParams({ ...m!.defaults, ...p });
    setTab("run");
    toast("Parameters loaded into the form: press Run backtest");
  }

  if (!m || !params) return <div className="empty">{meta.error ? `Service offline: ${meta.error}` : "Loading…"}</div>;

  const symbolsShown = m.symbols.filter((s) => !filter || s.ticker.toLowerCase().includes(filter.toLowerCase()) || s.name.toLowerCase().includes(filter.toLowerCase()));

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Backtest · Opening Range Breakout</h1>
          <p>Mark the high/low of the first minutes, trade the breakout, hold through a retest, reverse when it fails. 1-minute data, costs included.</p>
        </div>
        <div className="actions">
          <div className="seg">
            <button className={tab === "run" ? "on" : ""} onClick={() => setTab("run")}>Run & results</button>
            <button className={tab === "optimise" ? "on" : ""} onClick={() => setTab("optimise")}>Optimise</button>
          </div>
        </div>
      </div>

      <div className="bt">
        <aside className="card bt-form">
          <h2>Stocks & period</h2>
          <label className="field">
            <span>Universe</span>
            <select value={universe} onChange={(e) => setUniverse(e.target.value)}>
              {Object.entries(m.universes).map(([k, v]) => <option key={k} value={k}>{k} ({v.length})</option>)}
              <option value={ALL}>All with 1-min data ({m.symbols.length})</option>
              <option value={CUSTOM}>Pick stocks…</option>
            </select>
          </label>
          {universe === CUSTOM && (
            <div>
              <input type="search" placeholder="Filter" value={filter} onChange={(e) => setFilter(e.target.value)} style={{ width: "100%" }} />
              <div style={{ maxHeight: 180, overflow: "auto", margin: "6px 0" }}>
                {symbolsShown.map((s) => (
                  <label key={s.symbol} className="chk" style={{ display: "flex", padding: "2px 0" }}>
                    <input type="checkbox" checked={custom.has(s.symbol)} onChange={(e) => {
                      const n = new Set(custom);
                      if (e.target.checked) n.add(s.symbol); else n.delete(s.symbol);
                      setCustom(n);
                    }} />
                    <span className="ticker">{s.ticker}</span> <span className="name">{s.name}</span>
                  </label>
                ))}
              </div>
            </div>
          )}
          <label className="field"><span>From</span><input type="text" value={start} placeholder="YYYY-MM-DD" onChange={(e) => setStart(e.target.value)} /></label>
          <label className="field"><span>To</span><input type="text" value={end} placeholder="YYYY-MM-DD" onChange={(e) => setEnd(e.target.value)} /></label>
          <div className="sub">1-minute data available {m.coverage.first?.slice(0, 10)} → {m.coverage.last?.slice(0, 10)}</div>

          <ParamForm value={params} defaults={m.defaults} options={m.options} onChange={setParams} />

          <fieldset>
            <label className="field"><span>Run name</span><input type="text" value={name} placeholder="optional" onChange={(e) => setName(e.target.value)} /></label>
            <div className="row">
              <button className="primary" disabled={busy || !stockCount} onClick={run}>Run backtest · {stockCount} stocks</button>
              <button onClick={() => setParams({ ...m.defaults })}>Reset</button>
            </div>
          </fieldset>
        </aside>

        <section style={{ minWidth: 0 }}>
          {tab === "run" ? (
            <RunsPanel runs={runs.data || []} runId={runId} setRunId={setRunId} defaults={m.defaults} onLoad={load} onDeleted={() => { setRunId(null); runs.reload(); }} />
          ) : (
            <OptimisePanel meta={m} params={params} start={start} end={end} universeBody={universeBody} stockCount={stockCount} onLoad={load} />
          )}
        </section>
      </div>
    </>
  );
}

// ------------------------------------------------------------------ runs

function RunsPanel({ runs, runId, setRunId, defaults, onLoad, onDeleted }: {
  runs: RunSummary[]; runId: number | null; setRunId: (id: number) => void; defaults: Params;
  onLoad: (p: Params) => void; onDeleted: () => void;
}) {
  const current = runs.find((r) => r.id === runId);
  const detail = usePoll<RunDetail>(runId ? `/api/backtest/runs/${runId}` : null, current?.status === "running" ? 1000 : 600000);
  useEffect(() => { if (current?.status === "done") detail.reload(); }, [current?.status]); // eslint-disable-line react-hooks/exhaustive-deps
  const toast = useToast();

  return (
    <>
      {runs.length === 0 && <div className="card empty">No backtests yet. Set the parameters on the left and press Run backtest.</div>}
      {detail.data && detail.data.id === runId && (
        <RunView run={detail.data} defaults={defaults} onLoad={onLoad} onDelete={async () => {
          try { await del(`/api/backtest/runs/${runId}`); onDeleted(); } catch (e) { toast((e as Error).message, "err"); }
        }} />
      )}
      {runs.length > 0 && (
        <div className="card">
          <h2>History <span className="right muted">{runs.length} runs</span></h2>
          <div className="table-wrap" style={{ maxHeight: 320 }}>
            <table>
              <thead><tr><th>#</th><th>Run</th><th>Stocks</th><th>Period</th><th className="num">Trades</th><th className="num">Win %</th><th className="num">PF</th><th className="num">Net ₹</th><th className="num">Max DD ₹</th><th>Changed parameters</th></tr></thead>
              <tbody>
                {runs.map((r) => (
                  <tr key={r.id} className={r.id === runId ? "sel" : ""} onClick={() => setRunId(r.id)} style={{ cursor: "pointer" }}>
                    <td>{r.id}</td>
                    <td>{r.name || <span className="muted">{ymdhm(r.created_at)}</span>} {r.status !== "done" && <span className={`pill ${r.status}`}>{r.status}</span>}</td>
                    <td>{r.symbols}</td>
                    <td className="muted">{r.start} → {r.end}</td>
                    <td className="num">{int(r.metrics?.trades)}</td>
                    <td className="num">{num(r.metrics?.win_rate)}</td>
                    <td className="num">{pf(r.metrics?.profit_factor)}</td>
                    <td className={`num ${toneOf(r.metrics?.net_pnl)}`}>{signed(r.metrics?.net_pnl)}</td>
                    <td className="num">{int(r.metrics?.max_dd)}</td>
                    <td className="wrap"><ParamChips params={r.params} defaults={defaults} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </>
  );
}

function Kpis({ mt }: { mt: Metrics }) {
  const tiles: [string, React.ReactNode, string][] = [
    ["Net P&L ₹", <span key="n" className={toneOf(mt.net_pnl)}>{signed(mt.net_pnl)}</span>, `${signed(mt.return_pct, 2)}% of capital × stocks`],
    ["Trades", int(mt.trades), `${num(mt.trades_per_day)} per day`],
    ["Win rate", `${num(mt.win_rate)}%`, `avg ${signed(mt.avg_pnl)} ₹ / trade`],
    ["Profit factor", pf(mt.profit_factor), `avg ${num(mt.avg_r)} R`],
    ["Avg per trade", `${num((mt.avg_pnl_pct ?? 0) as number)}%`, "after costs"],
    ["Max drawdown ₹", int(mt.max_dd), `${num(mt.max_dd_pct)}% · return/DD ${num(mt.ret_dd)}`],
    ["Sharpe (daily)", num(mt.sharpe), `${mt.days ?? "–"} sessions`],
  ];
  return (
    <div className="kpis">
      {tiles.map(([l, v, s]) => (
        <div key={l} className="kpi"><div className="l">{l}</div><div className="v">{v}</div><div className="s">{s}</div></div>
      ))}
    </div>
  );
}

function RunView({ run, defaults, onLoad, onDelete }: { run: RunDetail; defaults: Params; onLoad: (p: Params) => void; onDelete: () => void }) {
  const mt = run.metrics;
  const b = run.breakdown;
  const months = useMemo(() => (b?.month || []).map((r) => ({
    key: `${MONTHS[Number(r.key.slice(5, 7)) - 1]} ${r.key.slice(2, 4)}`,
    value: r.net_pnl || 0,
    sub: `${r.trades} trades · win ${num(r.win_rate)}% · PF ${pf(r.profit_factor)}`,
  })), [b]);

  return (
    <>
      <div className="card">
        <h2>
          Run #{run.id}{run.name ? ` · ${run.name}` : ""}
          <span className="right row">
            <span className="muted">{run.symbols.length} stocks · {run.start} → {run.end}{mt?.seconds ? ` · ${mt.seconds}s` : ""}</span>
            <button className="small" onClick={() => onLoad(run.params)}>Load into form</button>
            {run.status !== "running" && <button className="small danger" onClick={onDelete}>Delete</button>}
          </span>
        </h2>
        <ParamChips params={run.params} defaults={defaults} />
        {run.status === "running" && <div className="sub">Running… (first run on new data builds the minute-matrix cache)</div>}
        {run.status === "error" && <div className="err-text">{run.error}</div>}
      </div>
      {mt && run.status === "done" && (
        <>
          <div style={{ marginTop: 14 }}><Kpis mt={mt} /></div>
          {mt.net_pnl !== null && mt.net_pnl < 0 && mt.trades > 0 && (
            <div className="note">
              Gross edge before costs: {num(((mt.avg_pnl_pct ?? 0) + 2 * Number(run.params.cost_pct_per_side)))}% per trade against
              a round-trip cost of {num(2 * Number(run.params.cost_pct_per_side))}%. Try the day filters (relative volume, gap) or the Optimise tab.
            </div>
          )}
          <div className="card">
            <h2>Cumulative P&L ₹ <span className="right muted">all stocks, ₹{int(Number(run.params.capital_per_trade))} per trade</span></h2>
            <EquityChart data={run.equity || []} />
          </div>
          <div className="card">
            <h2>P&L per month ₹ <span className="right legend"><span><i style={{ background: "var(--series-1)" }} />profit</span><span><i style={{ background: "var(--neg)" }} />loss</span></span></h2>
            <SignedColumns data={months} />
          </div>
          {b && (
            <div className="mini-tables" style={{ marginTop: 14 }}>
              <Breakdown title="Breakout vs reversal" rows={b.kind} />
              <Breakdown title="Long vs short" rows={b.side} />
              <Breakdown title="Exit reason" rows={b.reason} />
              <Breakdown title="Breakout trades: retest" rows={b.retested} />
            </div>
          )}
          {b && <SymbolTable rows={b.symbol} run={run} />}
          <TradesTable runId={run.id} symbols={run.symbols} />
          {b && <Breakdown title="By month" rows={b.month} />}
        </>
      )}
    </>
  );
}

function Breakdown({ title, rows }: { title: string; rows: BreakdownRow[] }) {
  return (
    <div className="card" style={{ marginTop: 0 }}>
      <h2>{title}</h2>
      <div className="table-wrap">
        <table>
          <thead><tr><th></th><th className="num">Trades</th><th className="num">Win %</th><th className="num">PF</th><th className="num">Avg %</th><th className="num">Net ₹</th></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.key}>
                <td>{r.key}</td>
                <td className="num">{int(r.trades)}</td>
                <td className="num">{num(r.win_rate)}</td>
                <td className="num">{pf(r.profit_factor)}</td>
                <td className="num">{r.avg_pnl_pct === null ? "–" : r.avg_pnl_pct.toFixed(3)}</td>
                <td className={`num ${toneOf(r.net_pnl)}`}>{signed(r.net_pnl)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function SymbolTable({ rows, run }: { rows: BreakdownRow[]; run: RunDetail }) {
  const p = run.params;
  // translate % settings into ₹ points at each stock's typical price
  const pts = (pctv: number, px?: number | null) => (px ? num((pctv / 100) * px) : "–");
  const slPct = p.sl_type === "pct" ? Number(p.sl_value) : null;
  const tpPct = p.target_type === "pct" ? Number(p.target_value) : null;
  return (
    <div className="card">
      <h2>By stock <span className="right muted">{rows.length} stocks with trades{slPct || tpPct ? " · % settings shown as ₹ points at the average entry" : ""}</span></h2>
      <div className="table-wrap" style={{ maxHeight: 420 }}>
        <table>
          <thead><tr><th>Stock</th><th className="num">Avg entry ₹</th>{slPct !== null && <th className="num">SL pts</th>}{tpPct !== null && <th className="num">Target pts</th>}
            <th className="num">Trades</th><th className="num">Win %</th><th className="num">PF</th><th className="num">Avg R</th><th className="num">Max DD ₹</th><th className="num">Net ₹</th></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.key}>
                <td className="ticker">{ticker(r.key)}</td>
                <td className="num">{num(r.avg_entry)}</td>
                {slPct !== null && <td className="num">{pts(slPct, r.avg_entry)}</td>}
                {tpPct !== null && <td className="num">{pts(tpPct, r.avg_entry)}</td>}
                <td className="num">{int(r.trades)}</td>
                <td className="num">{num(r.win_rate)}</td>
                <td className="num">{pf(r.profit_factor)}</td>
                <td className="num">{num(r.avg_r)}</td>
                <td className="num">{int(r.max_dd)}</td>
                <td className={`num ${toneOf(r.net_pnl)}`}>{signed(r.net_pnl)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function TradesTable({ runId, symbols }: { runId: number; symbols: string[] }) {
  const [sym, setSym] = useState("");
  const [kind, setKind] = useState("");
  const [page, setPage] = useState(0);
  const size = 100;
  useEffect(() => setPage(0), [sym, kind, runId]);
  const q = new URLSearchParams({ limit: String(size), offset: String(page * size) });
  if (sym) q.set("symbol", sym);
  if (kind) q.set("kind", kind);
  const t = usePoll<{ total: number; rows: Trade[] }>(`/api/backtest/runs/${runId}/trades?${q}`, 600000);
  const pages = Math.max(1, Math.ceil((t.data?.total || 0) / size));
  return (
    <div className="card">
      <h2>
        Trades
        <span className="right row">
          <select value={sym} onChange={(e) => setSym(e.target.value)}>
            <option value="">All stocks</option>
            {symbols.map((s) => <option key={s} value={s}>{ticker(s)}</option>)}
          </select>
          <select value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="">Breakout + reversal</option>
            <option value="breakout">Breakout only</option>
            <option value="reversal">Reversal only</option>
          </select>
        </span>
      </h2>
      <div className="table-wrap" style={{ maxHeight: 520 }}>
        <table>
          <thead><tr><th>Day</th><th>Stock</th><th>Trade</th><th>Side</th><th className="num">Range H / L</th><th>In</th><th className="num">Entry</th><th className="num">Stop</th><th className="num">Target</th>
            <th>Out</th><th className="num">Exit</th><th>Reason</th><th className="num">Qty</th><th className="num">R</th><th className="num">P&L ₹</th></tr></thead>
          <tbody>
            {(t.data?.rows || []).map((r) => (
              <tr key={r.seq}>
                <td>{r.day}</td>
                <td className="ticker">{ticker(r.symbol)}</td>
                <td>{r.kind}{r.retested ? <span className="pill" style={{ marginLeft: 4 }}>retest</span> : null}</td>
                <td className={r.side > 0 ? "up" : "down"}>{r.side > 0 ? "long" : "short"}</td>
                <td className="num muted">{num(r.range_high)} / {num(r.range_low)}</td>
                <td>{r.entry_ts.slice(11, 16)}</td>
                <td className="num">{num(r.entry)}</td>
                <td className="num">{num(r.stop)}</td>
                <td className="num">{num(r.target)}</td>
                <td>{r.exit_ts.slice(11, 16)}</td>
                <td className="num">{num(r.exit)}</td>
                <td>{r.reason}</td>
                <td className="num">{int(r.qty)}</td>
                <td className="num">{num(r.r_multiple)}</td>
                <td className={`num ${toneOf(r.pnl)}`}>{signed(r.pnl)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="pager">
        <span>{int(t.data?.total)} trades · times are 1-minute bar starts (IST)</span>
        <button className="small" disabled={page === 0} onClick={() => setPage(page - 1)}>Prev</button>
        <span>{page + 1} / {pages}</span>
        <button className="small" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>Next</button>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ optimise

const SORT_LABEL: Record<string, string> = {
  score: "In-sample Sharpe (score)", oos_sharpe: "Out-of-sample Sharpe", oos_net: "Out-of-sample net", oos_pf: "Out-of-sample PF",
  all_sharpe: "Full-period Sharpe", all_net: "Full-period net", is_net: "In-sample net",
};

function OptimisePanel({ meta, params, start, end, universeBody, stockCount, onLoad }: {
  meta: BacktestMeta; params: Params; start: string; end: string; universeBody: () => object; stockCount: number; onLoad: (p: Params) => void;
}) {
  const toast = useToast();
  const presetName = Object.keys(meta.presets)[0];
  const [grid, setGrid] = useState(() => JSON.stringify(meta.presets[presetName], null, 1));
  const [split, setSplit] = useState(() => {
    const a = Date.parse(start), b = Date.parse(end);
    return a && b ? new Date(a + (b - a) * 0.65).toISOString().slice(0, 10) : "";
  });
  const [combos, setCombos] = useState<number | null>(null);
  const [name, setName] = useState("");
  const sweeps = usePoll<SweepSummary[]>("/api/backtest/sweeps", 2000);
  const [sid, setSid] = useState<number | null>(null);
  const [sort, setSort] = useState("score");
  const [minTrades, setMinTrades] = useState(30);
  useEffect(() => { if (sid === null && sweeps.data?.length) setSid(sweeps.data[0].id); }, [sweeps.data, sid]);
  const cur = sweeps.data?.find((s) => s.id === sid);
  const detail = usePoll<SweepDetail>(sid ? `/api/backtest/sweeps/${sid}?sort=${sort}&limit=200&min_trades=${minTrades}` : null,
    cur?.status === "running" ? 3000 : 600000);
  useEffect(() => { if (cur?.status === "done") detail.reload(); }, [cur?.status]); // eslint-disable-line react-hooks/exhaustive-deps

  const parsed = (): Record<string, unknown[]> | null => {
    try { return JSON.parse(grid); } catch { toast("Grid is not valid JSON", "err"); return null; }
  };
  async function preview() {
    const g = parsed();
    if (!g) return;
    try { setCombos((await post<{ combos: number }>("/api/backtest/sweeps/preview", { base: params, grid: g })).combos); }
    catch (e) { toast((e as Error).message, "err"); }
  }
  async function startSweep() {
    const g = parsed();
    if (!g) return;
    try {
      const r = await post<{ id: number }>("/api/backtest/sweeps", { base: params, grid: g, start, end, split, name, ...universeBody() });
      setSid(r.id);
      sweeps.reload();
      toast(`Sweep #${r.id} started`);
    } catch (e) { toast((e as Error).message, "err"); }
  }

  const d = detail.data && detail.data.id === sid ? detail.data : null;
  return (
    <>
      <div className="card">
        <h2>Parameter grid</h2>
        <p className="sub" style={{ marginTop: 0 }}>
          Every combination below is tested on {stockCount} stocks, with the form on the left as the base. Each key is a parameter with a list of values,
          or a group name with a list of parameter sets (e.g. a stop type with its value). Combinations are ranked on the in-sample period
          (before the split date) and checked on the out-of-sample period after it — trust settings that hold up in both.
        </p>
        <div className="row" style={{ marginBottom: 8 }}>
          {Object.keys(meta.presets).map((k) => <button key={k} className="small" onClick={() => setGrid(JSON.stringify(meta.presets[k], null, 1))}>Preset: {k}</button>)}
        </div>
        <textarea className="code" value={grid} onChange={(e) => { setGrid(e.target.value); setCombos(null); }} spellCheck={false} />
        <div className="row" style={{ marginTop: 8 }}>
          <label className="row">Out-of-sample from <input type="text" value={split} onChange={(e) => setSplit(e.target.value)} placeholder="YYYY-MM-DD" style={{ width: 120 }} /></label>
          <input type="text" value={name} onChange={(e) => setName(e.target.value)} placeholder="sweep name (optional)" />
          <button onClick={preview}>Count combinations</button>
          {combos !== null && <span className="muted">{int(combos)} combinations × {stockCount} stocks</span>}
          <span className="spacer" />
          <button className="primary" disabled={!!meta.busy.sweep || cur?.status === "running"} onClick={startSweep}>Start sweep</button>
        </div>
      </div>

      {sweeps.data && sweeps.data.length > 0 && (
        <div className="card">
          <h2>Sweeps</h2>
          <div className="table-wrap" style={{ maxHeight: 220 }}>
            <table>
              <thead><tr><th>#</th><th>Name</th><th>Status</th><th>Stocks</th><th>Period</th><th>Out-of-sample from</th><th className="num">Combos</th><th></th></tr></thead>
              <tbody>
                {sweeps.data.map((s) => (
                  <tr key={s.id} className={s.id === sid ? "sel" : ""} onClick={() => setSid(s.id)} style={{ cursor: "pointer" }}>
                    <td>{s.id}</td>
                    <td>{s.name || <span className="muted">{ymdhm(s.created_at)}</span>}</td>
                    <td>
                      <span className={`pill ${s.status}`}>{s.status === "running" ? `${s.done}/${s.total} stocks` : s.status}</span>
                      {s.status === "error" && <span className="muted name" title={s.error || ""} style={{ display: "inline-block", maxWidth: 260, verticalAlign: "bottom" }}> {s.error}</span>}
                    </td>
                    <td>{s.symbols}</td>
                    <td className="muted">{s.start} → {s.end}</td>
                    <td>{s.split || "–"}</td>
                    <td className="num">{int(s.combos)}</td>
                    <td>
                      {s.status === "running"
                        ? <button className="small" onClick={(e) => { e.stopPropagation(); post(`/api/backtest/sweeps/${s.id}/cancel`); }}>Cancel</button>
                        : <button className="small danger" onClick={async (e) => { e.stopPropagation(); await del(`/api/backtest/sweeps/${s.id}`).catch((er) => toast(er.message, "err")); setSid(null); sweeps.reload(); }}>Delete</button>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {cur?.status === "running" && <div className="progress"><div style={{ width: `${(cur.done / Math.max(1, cur.total)) * 100}%` }} /></div>}
        </div>
      )}

      {d && d.status === "done" && (
        <div className="card">
          <h2>
            Results · sweep #{d.id}
            <span className="right row">
              <label className="row">Sort <select value={sort} onChange={(e) => setSort(e.target.value)}>
                {Object.entries(SORT_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
              </select></label>
              <label className="row">Min trades <input type="number" value={minTrades} onChange={(e) => setMinTrades(Number(e.target.value) || 0)} style={{ width: 80 }} /></label>
            </span>
          </h2>
          <div className="sub" style={{ marginTop: 0, marginBottom: 8 }}>In-sample {d.start} → {d.split} · out-of-sample {d.split} → {d.end} · {d.symbols.length} stocks · top {d.results.length}</div>
          <div className="table-wrap" style={{ maxHeight: 640 }}>
            <table>
              <thead>
                <tr><th></th><th>Swept parameters</th>
                  <th className="num">IS trades</th><th className="num">IS PF</th><th className="num">IS net ₹</th><th className="num">IS Sharpe</th>
                  <th className="num">OOS trades</th><th className="num">OOS PF</th><th className="num">OOS net ₹</th><th className="num">OOS Sharpe</th>
                  <th className="num">Stocks +</th><th className="num">Max DD ₹</th><th></th></tr>
              </thead>
              <tbody>
                {d.results.map((r, i) => {
                  const o = r.oos as Metrics;
                  return (
                    <tr key={r.combo}>
                      <td className="muted">{i + 1}</td>
                      <td className="wrap"><ParamChips params={r.params} /></td>
                      <td className="num">{int(r.is.trades)}</td>
                      <td className="num">{pf(r.is.profit_factor)}</td>
                      <td className={`num ${toneOf(r.is.net_pnl)}`}>{signed(r.is.net_pnl)}</td>
                      <td className="num">{num(r.is.sharpe)}</td>
                      <td className="num">{int(o?.trades)}</td>
                      <td className="num">{pf(o?.profit_factor)}</td>
                      <td className={`num ${toneOf(o?.net_pnl)}`}>{signed(o?.net_pnl)}</td>
                      <td className="num">{num(o?.sharpe)}</td>
                      <td className="num">{r.all.stocks_profitable ?? "–"}/{r.all.stocks ?? "–"}</td>
                      <td className="num">{int(r.all.max_dd)}</td>
                      <td><button className="small" onClick={() => onLoad({ ...d.base, ...r.params })}>Load</button></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </>
  );
}
