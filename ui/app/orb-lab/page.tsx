"use client";

import { useEffect, useMemo, useState } from "react";
import {
  api, del, post, usePoll,
  type Orb2Meta, type Orb2Metrics, type Orb2Report, type Orb2Robustness, type Orb2Setup, type Orb2SetupReport,
  type Orb2StockRow, type Orb2Study, type Orb2StudyRow, type Orb2Trades,
} from "@/lib/api";
import { duration, int, num, ymdhm } from "@/lib/format";
import { useToast } from "@/components/Toast";
import { EquityChart } from "@/components/Charts";

// Every stock is optimised and reported on its own; nothing on this page adds trades up across stocks.

const SETUPS: Orb2Setup[] = ["breakout", "reversal", "combined"];
const SETUP_LABEL: Record<Orb2Setup, string> = { breakout: "Breakout", reversal: "Reversal", combined: "Combined" };
const REGIME_LABEL: Record<string, string> = { trending: "Trending", sideways: "Sideways", high_vol: "High volatility" };

const missing = (v: unknown) => v === null || v === undefined || Number.isNaN(Number(v));
const signed = (v: number | null | undefined, d = 2) =>
  missing(v) ? "–" : `${Number(v) > 0 ? "+" : ""}${new Intl.NumberFormat("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d }).format(Number(v))}`;
const toneOf = (v: number | null | undefined) => (missing(v) || !v ? "" : Number(v) > 0 ? "up" : "down");
const pf = (v: number | null | undefined) => (!missing(v) && Number(v) >= 99 ? "∞" : num(v)); // 99 = no losing trades
const pctv = (v: number | null | undefined) => (missing(v) ? "–" : `${num(v)}%`);
const share = (v: number | null | undefined) => (missing(v) ? "–" : `${Math.round(Number(v) * 100)}%`);
const yesNo = (v: boolean | null | undefined) => (v === null || v === undefined ? "–" : v ? "yes" : "no");
const shortTicker = (s: string) => s.replace(/^NSE:/, "").replace(/-EQ$/, "");

function verdictTone(v?: string | null) {
  if (!v || v === "not available") return "";
  if (v.startsWith("robust") || v.startsWith("promising")) return "ok";
  if (v.startsWith("mixed") || v.startsWith("inconclusive")) return "warn";
  return "fail";
}

function Verdict({ v }: { v?: string | null }) {
  if (!v) return <span className="muted">–</span>;
  return <span className={`pill ${verdictTone(v)}`} title={v}>{v.split(" (")[0]}</span>;
}

// ------------------------------------------------------------------ page

export default function OrbLabPage() {
  const toast = useToast();
  const meta = usePoll<Orb2Meta>("/api/orb2/meta", 15000);
  const studies = usePoll<{ rows: Orb2StudyRow[] }>("/api/orb2/studies", meta.data?.busy ? 3000 : 20000);
  const [studyId, setStudyId] = useState<number | null>(null);
  const [mode, setMode] = useState<"single" | "universe">("single");
  const [universe, setUniverse] = useState("NIFTY 50");
  const [symbol, setSymbol] = useState("");
  const [filter, setFilter] = useState("");
  const [months, setMonths] = useState(3);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);

  const [linkStock, setLinkStock] = useState<string | null>(null);
  const m = meta.data;
  const rows = studies.data?.rows || [];
  useEffect(() => { // deep link: /orb-lab?study=3&stock=NSE:INFY-EQ
    const q = new URLSearchParams(window.location.search);
    const sid = Number(q.get("study"));
    if (sid) setStudyId(sid);
    setLinkStock(q.get("stock"));
  }, []);
  useEffect(() => { // open the newest study by default
    if (studyId === null && rows.length) setStudyId(rows[0].id);
  }, [rows, studyId]);
  useEffect(() => { if (m) setMonths(m.settings.verify_months); }, [m?.settings.verify_months]); // eslint-disable-line react-hooks/exhaustive-deps

  const shown = useMemo(() => {
    const q = filter.trim().toLowerCase();
    return (m?.stocks || []).filter((s) => !q || s.ticker.toLowerCase().includes(q) || s.name.toLowerCase().includes(q));
  }, [m, filter]);

  async function start(symbols?: string[]) {
    setBusy(true);
    try {
      const body = symbols ? { symbols, verify_months: months, name: name || undefined }
        : mode === "single" ? { symbols: [symbol], verify_months: months, name: name || undefined }
          : { universe, verify_months: months, name: name || undefined };
      const r = await post<{ id: number; symbols: number }>("/api/orb2/studies", body);
      toast(`Study #${r.id} started · ${r.symbols} stock${r.symbols === 1 ? "" : "s"}`);
      setStudyId(r.id);
      setName("");
      meta.reload();
      studies.reload();
    } catch (e) {
      toast((e as Error).message, "err");
    } finally {
      setBusy(false);
    }
  }

  if (!m) return <div className="empty">{meta.error ? `Service offline: ${meta.error}` : "Loading…"}</div>;
  const uniCount = m.universes[universe]?.length ?? 0;
  const canRun = !busy && !m.busy && (mode === "single" ? !!symbol : uniCount > 0);

  return (
    <>
      <div className="page-head">
        <div>
          <h1>ORB Lab · per-stock optimisation</h1>
          <p>
            Finds the best opening-range breakout and failed-breakout reversal rules for each stock on its own, checks them with
            walk-forward tests, then measures them on the last months that the optimiser never saw. Results are in price points and R, with no brokerage.
          </p>
        </div>
      </div>

      <div className="bt">
        <aside className="card bt-form">
          <h2>Optimise</h2>
          <div className="seg" style={{ marginBottom: 8 }}>
            <button className={mode === "single" ? "on" : ""} onClick={() => setMode("single")}>One stock</button>
            <button className={mode === "universe" ? "on" : ""} onClick={() => setMode("universe")}>Index</button>
          </div>
          {mode === "single" ? (
            <div>
              <input type="search" placeholder="Search stock" value={filter} onChange={(e) => setFilter(e.target.value)} style={{ width: "100%" }} />
              <div style={{ maxHeight: 260, overflow: "auto", margin: "6px 0" }}>
                {shown.map((s) => (
                  <label key={s.symbol} className="chk" style={{ display: "flex", padding: "2px 0" }}>
                    <input type="radio" name="orb2-stock" checked={symbol === s.symbol} onChange={() => setSymbol(s.symbol)} />
                    <span className="ticker">{s.ticker}</span> <span className="name">{s.name}</span>
                  </label>
                ))}
                {!shown.length && <div className="sub">No stock with 1-minute data matches. Download history on Select stocks first.</div>}
              </div>
            </div>
          ) : (
            <label className="field">
              <span>Index</span>
              <select value={universe} onChange={(e) => setUniverse(e.target.value)}>
                {Object.entries(m.universes).map(([k, v]) => <option key={k} value={k}>{k} ({v.length})</option>)}
              </select>
            </label>
          )}
          <fieldset>
            <label className="field">
              <span>Verification months<small>last months kept out of optimisation</small></span>
              <input type="number" min={1} max={12} value={months} onChange={(e) => setMonths(Math.max(1, Math.min(12, Number(e.target.value) || 3)))} />
            </label>
            <label className="field"><span>Study name</span><input type="text" value={name} placeholder="optional" onChange={(e) => setName(e.target.value)} /></label>
            <div className="row">
              <button className="primary" disabled={!canRun} onClick={() => start()}>
                {mode === "single" ? `Optimise ${symbol ? shortTicker(symbol) : "stock"}` : `Optimise ${uniCount} stocks`}
              </button>
            </div>
            {m.busy && <div className="sub">Study #{m.busy} is running. One study runs at a time.</div>}
            <div className="sub">
              About 1–2 minutes per stock. Each stock in an index study is optimised separately; nothing is pooled across stocks.
            </div>
          </fieldset>
          <fieldset>
            <legend>How it is tested</legend>
            <div className="sub" style={{ lineHeight: 1.5 }}>
              The data is split into an optimisation period and the last {months} month{months === 1 ? "" : "s"} for verification.
              Rules are chosen in three stages (entry, then stop/target/management, then filters) on the optimisation period only,
              scored on consistency, not on the single best profit. Walk-forward: {m.settings.wf_folds} folds, each re-optimised on
              earlier data and tested on the next window. A stock needs at least {m.settings.min_trades.breakout} breakout or{" "}
              {m.settings.min_trades.reversal} reversal trades for a rule to count.
            </div>
          </fieldset>
        </aside>

        <section style={{ minWidth: 0 }}>
          <StudiesCard loaded={!!studies.data} rows={rows} studyId={studyId} onPick={(sid) => { setLinkStock(null); setStudyId(sid); }} onChanged={() => { meta.reload(); studies.reload(); }}
            onDeleted={(id) => { if (id === studyId) setStudyId(null); }} />
          {studyId !== null && (
            <StudyView key={studyId} id={studyId} running={rows.find((r) => r.id === studyId)?.status === "running"} initialOpen={linkStock}
              riskAmount={m.settings.risk_amount} onReoptimise={(s) => start([s])} canRun={!busy && !m.busy} />
          )}
        </section>
      </div>
    </>
  );
}

// ------------------------------------------------------------------ studies

function Progress({ p, status }: { p: Orb2StudyRow["progress"]; status: string }) {
  if (!p) return <span className="muted">–</span>;
  const eta = status === "running" && p.done > 0 && p.elapsed_sec ? (p.elapsed_sec / p.done) * (p.total - p.done) : null;
  return (
    <span>
      {p.done} / {p.total}
      {p.errors ? <span className="down"> · {p.errors} failed</span> : null}
      {eta !== null && <span className="muted"> · ~{duration(eta)} left</span>}
      {status === "running" && p.done === 0 && <span className="muted"> · first stocks finish after a few minutes</span>}
    </span>
  );
}

function StudiesCard({ loaded, rows, studyId, onPick, onChanged, onDeleted }: {
  loaded: boolean; rows: Orb2StudyRow[]; studyId: number | null; onPick: (id: number) => void; onChanged: () => void; onDeleted: (id: number) => void;
}) {
  const toast = useToast();
  if (!loaded) return <div className="card empty">Loading studies…</div>;
  if (!rows.length) return <div className="card empty">No studies yet. Pick a stock on the left and press Optimise.</div>;
  return (
    <div className="card" style={{ marginTop: 0 }}>
      <h2>Studies <span className="right muted">{rows.length}</span></h2>
      <div className="table-wrap" style={{ maxHeight: 240 }}>
        <table>
          <thead><tr><th>#</th><th>Name</th><th className="num">Stocks</th><th>Status</th><th>Progress</th><th>Started</th><th></th></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id} className={r.id === studyId ? "sel" : ""} onClick={() => onPick(r.id)} style={{ cursor: "pointer" }}>
                <td>{r.id}</td>
                <td>{r.name}</td>
                <td className="num">{r.stocks}</td>
                <td><span className={`pill ${r.status === "done" ? "ok" : r.status === "running" ? "running" : r.status === "error" ? "fail" : ""}`}>{r.status}</span>
                  {r.error && <div className="sub err-text">{r.error}</div>}</td>
                <td><Progress p={r.progress} status={r.status} /></td>
                <td className="muted">{ymdhm(r.created_at)}</td>
                <td onClick={(e) => e.stopPropagation()}>
                  {r.status === "running" ? (
                    <button className="small" onClick={async () => {
                      try { await post(`/api/orb2/studies/${r.id}/cancel`); toast(`Cancelling study #${r.id}`); onChanged(); } catch (e) { toast((e as Error).message, "err"); }
                    }}>Cancel</button>
                  ) : (
                    <button className="small danger" onClick={async () => {
                      if (!window.confirm(`Delete study #${r.id} "${r.name}" and all its trades?`)) return;
                      try { await del(`/api/orb2/studies/${r.id}`); onDeleted(r.id); onChanged(); } catch (e) { toast((e as Error).message, "err"); }
                    }}>Delete</button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ one study: per-stock table

type SortKey = "ticker" | "ver_exp" | "opt_exp" | "wf" | "ver_pts";

function StudyView({ id, running, initialOpen, riskAmount, onReoptimise, canRun }: {
  id: number; running: boolean; initialOpen: string | null; riskAmount: number; onReoptimise: (symbol: string) => void; canRun: boolean;
}) {
  const st = usePoll<Orb2Study>(`/api/orb2/studies/${id}`, running ? 5000 : 600000);
  const [setup, setSetup] = useState<Orb2Setup>("breakout");
  const [sort, setSort] = useState<SortKey>("ver_exp");
  const [onlyGood, setOnlyGood] = useState(false);
  const [open, setOpen] = useState<string | null>(initialOpen);
  useEffect(() => { if (initialOpen) setOpen(initialOpen); }, [initialOpen]);
  useEffect(() => { // keep the address bar in step, so a report can be bookmarked
    const u = new URL(window.location.href);
    u.searchParams.set("study", String(id));
    if (open) u.searchParams.set("stock", open); else u.searchParams.delete("stock");
    window.history.replaceState(null, "", u);
  }, [id, open]);
  useEffect(() => { if (!running) st.reload(); }, [running]); // eslint-disable-line react-hooks/exhaustive-deps

  const s = st.data;
  const stocks = useMemo(() => {
    const list = (s?.stocks || []).filter((r) => !onlyGood || ["ok"].includes(verdictTone(r[setup]?.verdict)));
    const key = (r: Orb2StockRow) => {
      const e = r[setup];
      switch (sort) {
        case "ticker": return 0;
        case "ver_exp": return e?.ver.expectancy_r ?? -99;
        case "opt_exp": return e?.opt.expectancy_r ?? -99;
        case "wf": return e?.wf_exp_r ?? -99;
        case "ver_pts": return e?.ver.net_pts ?? -1e9;
      }
    };
    return [...list].sort((a, b) => (sort === "ticker" ? a.ticker.localeCompare(b.ticker) : key(b) - key(a)));
  }, [s, setup, sort, onlyGood]);

  useEffect(() => { // single-stock study: open its report straight away
    if (s && s.symbols.length === 1 && s.stocks.length === 1 && open === null) setOpen(s.stocks[0].symbol);
  }, [s, open]);

  if (!s) return <div className="card empty">{st.error ? st.error : "Loading study…"}</div>;
  const verifyMonths = Number(s.settings?.verify_months ?? 3);

  return (
    <>
      <div className="card">
        <h2>
          Study #{s.id} · {s.name}
          <span className="right row">
            <span className="muted">{s.symbols.length} stock{s.symbols.length === 1 ? "" : "s"} · verification = last {verifyMonths} month{verifyMonths === 1 ? "" : "s"} · code {s.code_version}</span>
          </span>
        </h2>
        {s.status === "running" && <div className="sub">Running: {s.progress?.done ?? 0} of {s.progress?.total ?? s.symbols.length} stocks done. Finished stocks appear below as they complete.</div>}
        {s.error && <div className="err-text">{s.error}</div>}
        <div className="row" style={{ margin: "8px 0", flexWrap: "wrap" }}>
          <div className="seg">
            {SETUPS.map((k) => <button key={k} className={setup === k ? "on" : ""} onClick={() => setSetup(k)}>{SETUP_LABEL[k]}</button>)}
          </div>
          <label className="row">Sort <select value={sort} onChange={(e) => setSort(e.target.value as SortKey)}>
            <option value="ver_exp">Verification expectancy</option>
            <option value="opt_exp">Optimisation expectancy</option>
            <option value="wf">Walk-forward expectancy</option>
            <option value="ver_pts">Verification points</option>
            <option value="ticker">Stock name</option>
          </select></label>
          <label className="chk"><input type="checkbox" checked={onlyGood} onChange={(e) => setOnlyGood(e.target.checked)} /> only robust / promising</label>
        </div>
        <div className="table-wrap" style={{ maxHeight: 520 }}>
          <table>
            <thead>
              <tr>
                <th rowSpan={2}>Stock</th>
                <th rowSpan={2}>{SETUP_LABEL[setup]} verdict</th>
                <th colSpan={2} className="num">Trades</th>
                <th colSpan={2} className="num">Win %</th>
                <th colSpan={2} className="num">Profit factor</th>
                <th colSpan={2} className="num">Expectancy R</th>
                <th rowSpan={2} className="num" title="Expectancy on the walk-forward test windows (each picked on earlier data only)">Walk-fwd R</th>
                <th colSpan={2} className="num">Net points</th>
                <th rowSpan={2}>Suitable for</th>
              </tr>
              <tr>
                {[0, 1, 2, 3, 4].flatMap((i) => [<th key={`o${i}`} className="num muted">opt</th>, <th key={`v${i}`} className="num">verify</th>])}
              </tr>
            </thead>
            <tbody>
              {stocks.map((r) => {
                const e = r[setup];
                if (r.status !== "done" || !e) {
                  return (
                    <tr key={r.symbol}>
                      <td><b>{r.ticker}</b></td>
                      <td colSpan={13} className="muted">{r.status === "error" ? <span className="err-text">{r.error}</span> : "no result for this setup"}</td>
                    </tr>
                  );
                }
                return (
                  <tr key={r.symbol} className={open === r.symbol ? "sel" : ""} onClick={() => setOpen(open === r.symbol ? null : r.symbol)} style={{ cursor: "pointer" }}>
                    <td><b>{r.ticker}</b>{r.best_overall === setup && <span className="muted" title="Best of breakout / reversal / combined in verification"> ★</span>}</td>
                    <td><Verdict v={e.verdict} /></td>
                    <td className="num muted">{int(e.opt.trades)}</td><td className="num">{int(e.ver.trades)}</td>
                    <td className="num muted">{num(e.opt.win_rate)}</td><td className="num">{num(e.ver.win_rate)}</td>
                    <td className="num muted">{pf(e.opt.profit_factor)}</td><td className="num">{pf(e.ver.profit_factor)}</td>
                    <td className={`num muted`}>{signed(e.opt.expectancy_r)}</td><td className={`num ${toneOf(e.ver.expectancy_r)}`}>{signed(e.ver.expectancy_r)}</td>
                    <td className={`num ${toneOf(e.wf_exp_r)}`}>{signed(e.wf_exp_r)}</td>
                    <td className="num muted">{signed(e.opt.net_pts, 1)}</td><td className={`num ${toneOf(e.ver.net_pts)}`}>{signed(e.ver.net_pts, 1)}</td>
                    <td className="muted" title={r.suitability}>{(r.suitability || "–").replace(" for ORB trading on current evidence", "").replace(" trading", "")}</td>
                  </tr>
                );
              })}
              {!stocks.length && <tr><td colSpan={14} className="muted">{s.status === "running" ? "Waiting for the first stocks to finish…" : "No stocks match."}</td></tr>}
            </tbody>
          </table>
        </div>
        <div className="sub">
          Click a stock for its full report. “opt” = optimisation period (rules were chosen here, so it flatters); “verify” = the last {verifyMonths} months the
          optimiser never saw. Expectancy R = average result per trade in units of the planned risk. ★ = best setup for that stock in verification.
        </div>
      </div>
      {open && (
        <StockReport key={`${id}-${open}`} studyId={id} symbol={open} riskAmount={riskAmount} initialSetup={setup}
          onClose={() => setOpen(null)} onReoptimise={() => onReoptimise(open)} canRun={canRun} />
      )}
    </>
  );
}

// ------------------------------------------------------------------ one stock: report A–F

function StockReport({ studyId, symbol, riskAmount, initialSetup, onClose, onReoptimise, canRun }: {
  studyId: number; symbol: string; riskAmount: number; initialSetup: Orb2Setup; onClose: () => void; onReoptimise: () => void; canRun: boolean;
}) {
  const [rep, setRep] = useState<Orb2Report | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [setup, setSetup] = useState<Orb2Setup>(initialSetup);

  useEffect(() => {
    api<Orb2Report>(`/api/orb2/studies/${studyId}/report/${encodeURIComponent(symbol)}`).then(setRep, (e) => setErr((e as Error).message));
  }, [studyId, symbol]);

  if (err) return <div className="card err-text">{err}</div>;
  if (!rep) return <div className="card empty">Loading report…</div>;
  if (rep.status !== "done") return <div className="card err-text">{rep.error || "This stock failed."}</div>;

  const d = rep.data;
  const e = rep.setups[setup];
  const rb = rep.robustness[setup];
  const risk = Number(rep.settings?.risk_amount ?? riskAmount);

  return (
    <>
      <div className="card">
        <h2>
          {shortTicker(symbol)} · ORB v2 report
          <span className="right row">
            <span className="muted">{d.first} → {d.last} · {d.optimisation_sessions} optimisation + {d.verification_sessions} verification sessions{rep.runtime_sec ? ` · ${rep.runtime_sec}s` : ""}</span>
            <button className="small" disabled={!canRun} onClick={onReoptimise} title="Run a new single-stock study with the latest data">Re-optimise</button>
            <button className="small" onClick={onClose}>Close</button>
          </span>
        </h2>
        <Recommendation rep={rep} />
      </div>

      <div className="card">
        <h2>
          Setup
          <span className="right">
            <div className="seg">
              {SETUPS.map((k) => (
                <button key={k} className={setup === k ? "on" : ""} onClick={() => setSetup(k)}>
                  {SETUP_LABEL[k]} {rep.robustness[k] ? <span className={`dot-${verdictTone(rep.robustness[k]!.verdict)}`} /> : null}
                </button>
              ))}
            </div>
          </span>
        </h2>
        {!e ? <div className="muted">No result for this setup.</div> : e.status !== "ok" ? (
          <div className="muted">{e.status}{e.tested_combinations ? ` · ${int(e.tested_combinations)} combinations tested` : ""}</div>
        ) : (
          <SetupSection setup={setup} e={e} rb={rb} rep={rep} risk={risk} studyId={studyId} symbol={symbol} />
        )}
      </div>

      <Baseline rep={rep} />
    </>
  );
}

function Recommendation({ rep }: { rep: Orb2Report }) {
  const rc = rep.recommendation;
  const good = (rc.robust_setups as string[] | undefined) || [];
  return (
    <>
      <h3 className="sect">F · Recommendation</h3>
      <div className="kpis">
        <div className="kpi"><div className="l">Suitable for</div><div className="v" style={{ fontSize: 16 }}>{(rc.suitability as string) || "–"}</div>
          <div className="s">{good.length ? `robust / promising: ${good.join(", ")}` : "no setup held up out of sample"}</div></div>
        <div className="kpi"><div className="l">Best in verification</div><div className="v" style={{ fontSize: 16 }}>{rc.best_overall ? SETUP_LABEL[rc.best_overall as Orb2Setup] : "–"}</div>
          <div className="s">highest verification expectancy among setups with some edge</div></div>
        <div className="kpi"><div className="l">Median ATR</div><div className="v" style={{ fontSize: 16 }}>{num(rep.data.median_atr_pts)} pts</div>
          <div className="s">avg price ₹{num(rep.data.avg_price)}</div></div>
      </div>
      <div className="table-wrap" style={{ marginTop: 10 }}>
        <table>
          <thead><tr><th></th><th>Breakout</th><th>Reversal</th></tr></thead>
          <tbody>
            <tr><td>Best regime</td><td>{REGIME_LABEL[rc.best_regime_breakout as string] ?? "–"}</td><td>{REGIME_LABEL[rc.best_regime_reversal as string] ?? "–"}</td></tr>
            <tr><td>Stop-loss</td><td>{(rc.stop_breakout as string) ?? "–"}</td><td>{(rc.stop_reversal as string) ?? "–"}</td></tr>
            <tr><td>Target</td><td>{(rc.target_breakout as string) ?? "–"}</td><td>{(rc.target_reversal as string) ?? "–"}</td></tr>
            <tr><td>Trade management</td><td>{(rc.management_breakout as string) ?? "–"}</td><td>{(rc.management_reversal as string) ?? "–"}</td></tr>
          </tbody>
        </table>
      </div>
    </>
  );
}

// metric rows for the optimisation / verification comparison
const ROWS: [string, (m: Orb2Metrics, risk: number) => string, ((m: Orb2Metrics) => number | null | undefined)?][] = [
  ["Trades", (m) => int(m.trades)],
  ["Win rate", (m) => pctv(m.win_rate)],
  ["Net points", (m) => signed(m.net_pts), (m) => m.net_pts],
  ["Average points / trade", (m) => signed(m.avg_pts, 3), (m) => m.avg_pts],
  ["Average win / loss (pts)", (m) => `${signed(m.avg_win_pts)} / ${signed(m.avg_loss_pts)}`],
  ["Payoff (avg win ÷ avg loss)", (m) => num(m.payoff)],
  ["Profit factor", (m) => pf(m.profit_factor)],
  ["Expectancy (R / trade)", (m) => signed(m.expectancy_r, 3), (m) => m.expectancy_r],
  ["Expectancy 90% range", (m) => (m.expectancy_r_90 && !missing(m.expectancy_r_90[0]) ? `${signed(m.expectancy_r_90[0])} … ${signed(m.expectancy_r_90[1])}` : "–")],
  ["Net R", (m) => signed(m.net_r), (m) => m.net_r],
  ["Max drawdown", (m) => `${num(m.max_dd_pts)} pts · ${num(m.max_dd_r)} R`],
  ["Longest win / loss streak", (m) => `${m.max_win_streak ?? "–"} / ${m.max_loss_streak ?? "–"}`],
  ["Target hit / stopped out", (m) => `${pctv(m.target_rate)} / ${pctv(m.stop_rate)}`],
  ["Exits stop · target · time · close", (m) => (m.exits ? `${m.exits.stop} · ${m.exits.target} · ${m.exits.time} · ${m.exits.eod}` : "–")],
  ["Avg favourable / adverse move", (m) => `${signed(m.avg_mfe_pts)} / ${signed(m.avg_mae_pts)}`],
  ["Average risk (entry→stop)", (m) => (missing(m.avg_risk_pts) ? "–" : `${num(m.avg_risk_pts)} pts`)],
  ["Top 3 trades share of profit", (m) => share(m.top3_share)],
  ["₹ at fixed risk per trade", (m, risk) => (missing(m.net_r) ? "–" : `${signed(Number(m.net_r) * risk, 0)} ₹`), (m) => m.net_r],
  ["Half-Kelly risk per trade", (m) => (missing(m.kelly_half_pct) ? "–" : `${num(m.kelly_half_pct)}% of capital`)],
];

function MetricsTable({ cols, risk }: { cols: { label: string; m?: Orb2Metrics; muted?: boolean }[]; risk: number }) {
  return (
    <div className="table-wrap">
      <table>
        <thead><tr><th></th>{cols.map((c) => <th key={c.label} className={`num ${c.muted ? "muted" : ""}`}>{c.label}</th>)}</tr></thead>
        <tbody>
          {ROWS.map(([label, f, tone]) => (
            <tr key={label}>
              <td>{label}</td>
              {cols.map((c) => (
                <td key={c.label} className={`num ${c.muted ? "muted" : ""} ${c.m && tone && c.m.trades ? toneOf(tone(c.m)) : ""}`}>
                  {c.m && c.m.trades ? f(c.m, risk) : label === "Trades" ? "0" : "–"}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function SetupSection({ setup, e, rb, rep, risk, studyId, symbol }: {
  setup: Orb2Setup; e: Orb2SetupReport; rb?: Orb2Robustness; rep: Orb2Report; risk: number; studyId: number; symbol: string;
}) {
  const wf = e.walk_forward;
  const rf = e.regime_filter;
  const filterAll = rf ? rf.allowed.length === 3 : true;
  const cols = [
    { label: "Optimisation", m: e.optimisation, muted: true },
    { label: "Verification", m: e.verification },
    ...(wf ? [{ label: "Walk-forward tests", m: wf.combined_test_windows }] : []),
    ...(rf && !filterAll ? [{ label: "Verification, regime filter", m: rf.verification }] : []),
  ];

  return (
    <>
      <h3 className="sect">A · Parameters</h3>
      {setup === "combined" ? (
        <div className="sub" style={{ fontSize: 13 }}>
          The optimised breakout and reversal rules above, traded together: {e.rules}. Parts: {(e.parts || []).join(" + ")}.
        </div>
      ) : (
        <>
          <div className="table-wrap">
            <table>
              <tbody>{(e.parameters || []).map(([k, v]) => <tr key={k}><td style={{ width: 260 }}>{k}</td><td>{v}</td></tr>)}</tbody>
            </table>
          </div>
          <div className="sub">
            {int(e.tested_combinations)} combinations tested in 3 stages, on the optimisation period only. Picks are scored on consistency
            (t-statistic of daily R, minus a drawdown penalty), averaged with their neighbours so a lone lucky setting doesn’t win.
          </div>
        </>
      )}

      <h3 className="sect">B · C · Optimisation vs verification</h3>
      <MetricsTable cols={cols} risk={risk} />
      <div className="sub">
        Points are the price moved per share, before brokerage. ₹ assumes ₹{int(risk)} risked per trade (position size = ₹{int(risk)} ÷ stop distance);
        changing the size scales the ₹ figures but not the points, R or win rate. Half-Kelly is an upper bound for risk per trade, capped at 2%.
      </div>

      {setup === "combined" && e.by_setup && (
        <div className="table-wrap" style={{ marginTop: 10 }}>
          <table>
            <thead><tr><th>Inside combined</th><th className="num muted">Opt trades</th><th className="num muted">Opt R</th><th className="num">Verify trades</th><th className="num">Verify R</th><th className="num">Verify pts</th></tr></thead>
            <tbody>
              {Object.entries(e.by_setup).map(([k, v]) => (
                <tr key={k}>
                  <td>{SETUP_LABEL[k as Orb2Setup] ?? k}</td>
                  <td className="num muted">{int(v.optimisation.trades)}</td><td className="num muted">{signed(v.optimisation.expectancy_r, 3)}</td>
                  <td className="num">{int(v.verification.trades)}</td><td className={`num ${toneOf(v.verification.expectancy_r)}`}>{signed(v.verification.expectancy_r, 3)}</td>
                  <td className={`num ${toneOf(v.verification.net_pts)}`}>{signed(v.verification.net_pts)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <EquityAndTrades studyId={studyId} symbol={symbol} setup={setup} verifyStart={rep.data.verify_start} />

      {wf && (
        <>
          <h3 className="sect">Walk-forward</h3>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Fold</th><th>Optimised on</th><th>Tested on</th><th className="num">Trades</th><th className="num">Win %</th><th className="num">PF</th><th className="num">R / trade</th><th className="num">Points</th><th>Same rules as final</th></tr></thead>
              <tbody>
                {wf.folds.map((f, i) => {
                  const w = rep.data.folds[i];
                  return (
                    <tr key={f.fold}>
                      <td>{f.fold}</td>
                      <td className="muted">{rep.data.first} → {w?.train_end ?? "–"}</td>
                      <td>{w ? `${w.test[0]} → ${w.test[1]}` : "–"}</td>
                      <td className="num">{int(f.trades)}</td>
                      <td className="num">{f.trades ? num(f.win_rate) : "–"}</td>
                      <td className="num">{f.trades ? pf(f.profit_factor) : "–"}</td>
                      <td className={`num ${toneOf(f.expectancy_r)}`}>{f.trades ? signed(f.expectancy_r, 3) : "–"}</td>
                      <td className={`num ${toneOf(f.net_pts)}`}>{f.trades ? signed(f.net_pts) : "–"}</td>
                      <td className="muted">{yesNo(f.same_as_final)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <div className="sub">Each fold re-runs the whole optimisation on its own earlier data, then trades the next window blind. Different rules per fold mean the best setting drifts.</div>
        </>
      )}

      {e.regimes && <RegimeTable e={e} />}
      {rb && <RobustnessTable rb={rb} />}

      {e.stages && e.stages.length > 0 && (
        <details style={{ marginTop: 14 }}>
          <summary className="muted" style={{ cursor: "pointer" }}>Optimisation stages: best candidates per stage</summary>
          {e.stages.map((sg) => (
            <div key={sg.stage} style={{ marginTop: 8 }}>
              <div className="sub">Stage {sg.stage} · {int(sg.combinations)} combinations{sg.stage === 1 ? " (entry rules)" : sg.stage === 2 ? " (stops, targets, management)" : " (filters, timing)"}</div>
              <div className="table-wrap">
                <table>
                  <thead><tr><th className="num">Score</th><th className="num">Trades</th><th className="num">PF</th><th className="num">R / trade</th><th className="num">Points</th><th>Changed from defaults</th></tr></thead>
                  <tbody>
                    {sg.top.map((t, i) => (
                      <tr key={i}>
                        <td className="num">{num(t.score)}</td><td className="num">{int(t.trades)}</td><td className="num">{pf(t.pf)}</td>
                        <td className={`num ${toneOf(t.exp_r)}`}>{signed(t.exp_r, 3)}</td><td className={`num ${toneOf(t.net_pts)}`}>{signed(t.net_pts)}</td>
                        <td className="muted" style={{ fontSize: 12 }}>{configDiff(t.config, e.config || {})}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ))}
        </details>
      )}
    </>
  );
}

/** Compact "key=value" list of where a candidate differs from the final pick. */
function configDiff(c: Record<string, number>, final: Record<string, number>) {
  const diff = Object.keys(c).filter((k) => c[k] !== final[k]).map((k) => `${k}=${c[k]}`);
  return diff.length ? `differs from final: ${diff.join(", ")}` : "= final pick";
}

function RegimeTable({ e }: { e: Orb2SetupReport }) {
  const regs = ["trending", "sideways", "high_vol"] as const;
  const allowed = new Set(e.regime_filter?.allowed || regs);
  return (
    <>
      <h3 className="sect">D · Market regime</h3>
      <div className="table-wrap">
        <table>
          <thead>
            <tr><th rowSpan={2}>Regime at entry</th><th colSpan={4} className="num muted">Optimisation</th><th colSpan={4} className="num">Verification</th><th rowSpan={2}>Filter</th></tr>
            <tr>{["Trades", "Win %", "PF", "R / trade"].map((h) => <th key={`o${h}`} className="num muted">{h}</th>)}
              {["Trades", "Win %", "PF", "R / trade"].map((h) => <th key={`v${h}`} className="num">{h}</th>)}</tr>
          </thead>
          <tbody>
            {regs.map((r) => {
              const o = e.regimes!.optimisation[r] || { trades: 0 };
              const v = e.regimes!.verification[r] || { trades: 0 };
              return (
                <tr key={r}>
                  <td>{REGIME_LABEL[r]}</td>
                  <td className="num muted">{int(o.trades)}</td><td className="num muted">{o.trades ? num(o.win_rate) : "–"}</td>
                  <td className="num muted">{o.trades ? pf(o.profit_factor) : "–"}</td><td className="num muted">{o.trades ? signed(o.expectancy_r, 3) : "–"}</td>
                  <td className="num">{int(v.trades)}</td><td className="num">{v.trades ? num(v.win_rate) : "–"}</td>
                  <td className="num">{v.trades ? pf(v.profit_factor) : "–"}</td><td className={`num ${toneOf(v.expectancy_r)}`}>{v.trades ? signed(v.expectancy_r, 3) : "–"}</td>
                  <td>{allowed.has(r) ? <span className="muted">trade</span> : <span className="pill fail">skip</span>}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <div className="sub">
        Regime is measured at the entry minute against the same stock’s last 60 sessions: high volatility = range expansion in the top quarter;
        trending = directional efficiency in the top third; otherwise sideways. Filter rule: {e.regime_filter?.rule ?? "–"}.
      </div>
    </>
  );
}

function RobustnessTable({ rb }: { rb: Orb2Robustness }) {
  const pair = (p?: [number | null, number | null], f: (v: number | null | undefined) => string = num) => (p ? `${f(p[0])} → ${f(p[1])}` : "–");
  return (
    <>
      <h3 className="sect">E · Robustness <span style={{ marginLeft: 8 }}><Verdict v={rb.verdict} /></span></h3>
      <div className="table-wrap">
        <table>
          <tbody>
            <tr><td style={{ width: 300 }}>Verdict</td><td>{rb.verdict}</td></tr>
            <tr><td>Expectancy R (optimisation → verification)</td><td>{pair(rb.expectancy_r, (v) => signed(v, 3))} · {share(rb.expectancy_retained)} retained</td></tr>
            <tr><td>Profit factor</td><td>{pair(rb.profit_factor, pf)}</td></tr>
            <tr><td>Win rate</td><td>{pair(rb.win_rate, pctv)}</td></tr>
            <tr><td>Drawdown per trade (R)</td><td>{pair(rb.dd_r_per_trade, (v) => (missing(v) ? "–" : Number(v).toFixed(3)))}</td></tr>
            <tr><td>Profitable in verification</td><td>{yesNo(rb.profitable_in_verification)} · {rb.verification_trades ?? "–"} trades</td></tr>
            <tr><td>Whole 90% range above zero</td><td>{yesNo(rb.verification_range_above_zero)}</td></tr>
            <tr><td>Walk-forward tests positive</td><td>{yesNo(rb.walk_forward_positive)}</td></tr>
            {rb.regime_dependence && (
              <tr><td>Profit from best regime</td><td>{REGIME_LABEL[rb.regime_dependence.best_regime ?? ""] ?? "–"} · {share(rb.regime_dependence.share_of_profit)} of profit</td></tr>
            )}
            {rb.regime_filter_helps !== undefined && <tr><td>Regime filter improves verification</td><td>{yesNo(rb.regime_filter_helps)}</td></tr>}
          </tbody>
        </table>
      </div>
      <div className="sub">
        With about {rb.verification_trades ?? "a few dozen"} verification trades the uncertainty is wide. “Robust” = verification and walk-forward both positive and the whole
        verification 90% range above zero; “promising” = both positive but the range still includes zero; “mixed” = only one of the two is positive.
      </div>
    </>
  );
}

// ------------------------------------------------------------------ equity curve + trades

function EquityAndTrades({ studyId, symbol, setup, verifyStart }: { studyId: number; symbol: string; setup: Orb2Setup; verifyStart: string }) {
  const [period, setPeriod] = useState<"" | "optimisation" | "verification">("");
  const [page, setPage] = useState(0);
  const per = 50;
  useEffect(() => setPage(0), [setup, period]);
  const q = `/api/orb2/studies/${studyId}/trades?symbol=${encodeURIComponent(symbol)}&setup=${setup}&limit=${per}&offset=${page * per}${period ? `&period=${period}` : ""}`;
  const t = usePoll<Orb2Trades>(q, 600000);
  const equity = useMemo(() => (t.data?.equity || []).map(([d, p, c, n]) => [d, p, c, n] as [string, number, number, number]), [t.data]);
  const pages = Math.max(1, Math.ceil((t.data?.total || 0) / per));

  return (
    <>
      <h3 className="sect">Cumulative points <span className="muted" style={{ fontWeight: 400 }}>· per share, one position at a time</span></h3>
      <EquityChart data={equity} unit="pts" marker={{ date: verifyStart, label: "verification →" }} />

      <h3 className="sect">
        Trades
        <span style={{ marginLeft: 12 }} className="seg">
          {(["", "optimisation", "verification"] as const).map((p) => (
            <button key={p || "all"} className={period === p ? "on" : ""} onClick={() => setPeriod(p)}>{p ? p[0].toUpperCase() + p.slice(1) : "All"}</button>
          ))}
        </span>
      </h3>
      <div className="table-wrap" style={{ maxHeight: 420 }}>
        <table>
          <thead>
            <tr><th>Day</th><th>Period</th>{setup === "combined" && <th>Setup</th>}<th>Side</th><th>In</th><th>Out</th>
              <th className="num">Entry</th><th className="num">Stop</th><th className="num">Target</th><th className="num">Exit</th><th>Reason</th>
              <th className="num">Points</th><th className="num">R</th><th className="num">MFE</th><th className="num">MAE</th><th>Regime</th></tr>
          </thead>
          <tbody>
            {(t.data?.rows || []).map((r, i) => (
              <tr key={`${r.day}-${r.entry_time}-${i}`}>
                <td>{r.day}</td>
                <td className={r.period === "verification" ? "" : "muted"}>{r.period === "verification" ? "verify" : "opt"}</td>
                {setup === "combined" && <td className="muted">{r.source}</td>}
                <td className={r.side > 0 ? "up" : "down"}>{r.side > 0 ? "long" : "short"}</td>
                <td>{r.entry_time}</td><td>{r.exit_time}</td>
                <td className="num">{num(r.entry)}</td><td className="num muted">{num(r.stop)}</td><td className="num muted">{num(r.target)}</td>
                <td className="num">{num(r.exit)}</td>
                <td className="muted">{r.reason === "eod" ? "15:15 close" : r.reason}{r.partial ? " · partial" : ""}</td>
                <td className={`num ${toneOf(r.pts)}`}>{signed(r.pts)}</td>
                <td className={`num ${toneOf(r.r)}`}>{signed(r.r)}</td>
                <td className="num muted">{num(r.mfe)}</td><td className="num muted">{num(r.mae)}</td>
                <td className="muted">{r.regime ? REGIME_LABEL[r.regime] : "–"}</td>
              </tr>
            ))}
            {t.data && !t.data.rows.length && <tr><td colSpan={16} className="muted">No trades.</td></tr>}
          </tbody>
        </table>
      </div>
      <div className="pager">
        <span>{int(t.data?.total)} trades · times are 1-minute bar starts (IST); exit time is the end of the exit bar</span>
        <button className="small" disabled={page === 0} onClick={() => setPage(page - 1)}>Prev</button>
        <span>{page + 1} / {pages}</span>
        <button className="small" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>Next</button>
      </div>
    </>
  );
}

// ------------------------------------------------------------------ baseline (original ORB v1)

function Baseline({ rep }: { rep: Orb2Report }) {
  const b = rep.baseline;
  const lines: { label: string; o?: Orb2Metrics; v?: Orb2Metrics; muted?: boolean }[] = [
    { label: "ORB v1 · default settings", o: b.v1_defaults?.optimisation, v: b.v1_defaults?.verification, muted: true },
    { label: "ORB v1 · best NIFTY 50 settings", o: b.v1_nifty50_best?.optimisation, v: b.v1_nifty50_best?.verification, muted: true },
    ...SETUPS.filter((k) => rep.setups[k]?.status === "ok").map((k) => ({
      label: `ORB v2 · ${SETUP_LABEL[k]} (optimised for ${shortTicker(rep.symbol)})`, o: rep.setups[k]!.optimisation, v: rep.setups[k]!.verification,
    })),
  ];
  const cell = (m: Orb2Metrics | undefined, f: (m: Orb2Metrics) => string) => (m && m.trades ? f(m) : "–");
  return (
    <div className="card">
      <h2>Compared with the original strategy</h2>
      <div className="table-wrap">
        <table>
          <thead>
            <tr><th rowSpan={2}></th><th colSpan={4} className="num muted">Optimisation period</th><th colSpan={5} className="num">Verification period</th></tr>
            <tr>
              {["Trades", "Win %", "PF", "R / trade"].map((h) => <th key={`o${h}`} className="num muted">{h}</th>)}
              {["Trades", "Win %", "PF", "R / trade", "Points"].map((h) => <th key={`v${h}`} className="num">{h}</th>)}
            </tr>
          </thead>
          <tbody>
            {lines.map((l) => (
              <tr key={l.label}>
                <td className={l.muted ? "muted" : ""}>{l.label}</td>
                <td className="num muted">{int(l.o?.trades ?? 0)}</td><td className="num muted">{cell(l.o, (m) => num(m.win_rate))}</td>
                <td className="num muted">{cell(l.o, (m) => pf(m.profit_factor))}</td><td className="num muted">{cell(l.o, (m) => signed(m.expectancy_r, 3))}</td>
                <td className="num">{int(l.v?.trades ?? 0)}</td><td className="num">{cell(l.v, (m) => num(m.win_rate))}</td>
                <td className="num">{cell(l.v, (m) => pf(m.profit_factor))}</td>
                <td className={`num ${toneOf(l.v?.expectancy_r)}`}>{cell(l.v, (m) => signed(m.expectancy_r, 3))}</td>
                <td className={`num ${toneOf(l.v?.net_pts)}`}>{cell(l.v, (m) => signed(m.net_pts))}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="sub">{b.note} The v1 settings were not tuned to this stock, so its optimisation-period numbers are a fair comparison; v2’s are not (they were picked there). Compare the verification columns.</div>
    </div>
  );
}
