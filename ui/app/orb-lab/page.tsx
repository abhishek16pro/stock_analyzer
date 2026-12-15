"use client";

import { useEffect, useMemo, useState } from "react";
import {
  api, del, post, usePoll,
  type Orb2Meta, type Orb2Metrics, type Orb2Report, type Orb2Robustness, type Orb2Setup, type Orb2SetupReport,
  type Orb2StockRow, type Orb2Study, type Orb2StudyRow, type Orb2Trades,
  type Orb2EntryTimeRow, type Orb2TriggerTestRow, type Orb2TradeKind, entryRowFor,
} from "@/lib/api";
import { duration, int, num, ymdhm } from "@/lib/format";
import { useToast } from "@/components/Toast";
import { EquityChart } from "@/components/Charts";
import { TradeChart } from "@/components/TradeChart";
import {
  LEG_LABEL, MetricsTable, REGIME_LABEL, SETUP_LABEL, SETUPS, barTime, missing, pointNote, sessionStart, pctv, pf, share, shortTicker, signed, toneOf, yesNo, KindFilter,
} from "@/components/orb2-shared";
import OrbManual, { type ManualPreset } from "@/components/OrbManual";
import SectorLab from "@/components/SectorLab";

/** Hand an optimised configuration to the "Backtest my settings" tab. */
type UseSettings = (symbol: string, setup: Orb2Setup, config: Record<string, number>, source: string) => void;

// Every stock is optimised and reported on its own; nothing on this page adds trades up across stocks.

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
  const [tab, setTab] = useState<"optimise" | "manual" | "sector">("optimise");
  const [preset, setPreset] = useState<ManualPreset | null>(null);
  const loadSettings: UseSettings = (sym, setup, config, source) => {
    if (setup !== "orb") { // studies from before breakout + reversal became one strategy
      toast(`${source} optimised breakout and reversal separately; that no longer exists. Re-optimise ${shortTicker(sym)} for the ORB strategy.`);
      return;
    }
    const values: Record<string, number | string> = { ...config };
    const start = sessionStart(sym);   // time settings are bar indices of the stock's session
    for (const k of ["last_entry", "or_start"]) if (typeof config[k] === "number") values[k] = barTime(Number(config[k]), start);
    if (!config.last_entry) values.last_entry = "";   // 0 = no entry cut-off
    setPreset({ symbol: sym, setup: "orb", values, source, nonce: Date.now() });
    setTab("manual");
    window.scrollTo({ top: 0 });
  };
  const m = meta.data;
  const rows = studies.data?.rows || [];
  useEffect(() => { // deep link: /orb-lab?study=3&stock=NSE:INFY-EQ
    const q = new URLSearchParams(window.location.search);
    const sid = Number(q.get("study"));
    if (sid) setStudyId(sid);
    setLinkStock(q.get("stock"));
    if (q.get("tab") === "manual") setTab("manual");
    if (q.get("tab") === "sector") setTab("sector");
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
          <h1>ORB Lab · {tab === "optimise" ? "per-stock optimisation" : tab === "manual" ? "backtest my settings" : "sector lab"}</h1>
          <p>
            {tab === "optimise"
              ? "Finds the best rules of the ORB strategy (opening range breakout + reversal) for each stock on its own, checks them with walk-forward tests, then measures them on the last months that the optimiser never saw."
              : tab === "manual" ? "Run your own ORB strategy settings on one stock over all its stored history (or a period you choose). No optimisation, no hold-out months."
                : "Optimise every stock of a sector, then run each stock's settings unchanged on all the other stocks to find settings that hold up across the sector."}
            {tab === "sector" ? " Results are after brokerage, taxes and slippage." : " Results are in price points and R, with no brokerage."}
          </p>
        </div>
        <div className="actions">
          <div className="seg">
            <button className={tab === "optimise" ? "on" : ""} onClick={() => setTab("optimise")}>Optimise</button>
            <button className={tab === "manual" ? "on" : ""} onClick={() => setTab("manual")}>Backtest my settings</button>
            <button className={tab === "sector" ? "on" : ""} onClick={() => setTab("sector")}>Sector lab</button>
          </div>
        </div>
      </div>

      <div style={tab === "manual" ? undefined : { display: "none" }}>
        <OrbManual stocks={m.stocks} preset={preset} defaultRisk={m.settings.risk_amount} />
      </div>

      {tab === "sector" && (
        <SectorLab stocks={m.stocks} busy={m.busy} defaultVerifyMonths={m.settings.verify_months}
          onChanged={() => { meta.reload(); studies.reload(); }}
          onOpenReport={(sid, sym) => { setStudyId(sid); setLinkStock(sym); setTab("optimise"); window.scrollTo({ top: 0 }); }} />
      )}

      <div className="bt" style={tab !== "optimise" ? { display: "none" } : undefined}>
        <aside className="card bt-form">
          <h2>Optimise</h2>
          <div className="seg" style={{ marginBottom: 8 }}>
            <button className={mode === "single" ? "on" : ""} onClick={() => setMode("single")}>One stock</button>
            <button className={mode === "universe" ? "on" : ""} onClick={() => setMode("universe")}>Index / group</button>
          </div>
          {mode === "single" ? (
            <div>
              <input type="search" placeholder="Search stock" value={filter} onChange={(e) => setFilter(e.target.value)} style={{ width: "100%" }} />
              <div style={{ maxHeight: 260, overflow: "auto", margin: "6px 0" }}>
                {shown.map((s) => (
                  <label key={s.symbol} className="chk" style={{ display: "flex", padding: "2px 0" }}>
                    <input type="radio" name="orb2-stock" checked={symbol === s.symbol} onChange={() => setSymbol(s.symbol)} />
                    <span className="ticker">{s.ticker}</span> <span className="name">{s.name}</span>
                    {s.exchange === "MCX" && <span className="mcx-tag" title="MCX commodity futures, 09:00–23:30/23:55">MCX</span>}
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
              About 1½ minutes per stock for 5 years of data, longer for a commodity (its day is 14½ hours). Each stock in an index study is
              optimised separately; nothing is pooled across stocks.
            </div>
          </fieldset>
          <fieldset>
            <legend>How it is tested</legend>
            <div className="sub" style={{ lineHeight: 1.5 }}>
              The data is split into an optimisation period and the last {months} month{months === 1 ? "" : "s"} for verification.
              Opening range breakout + reversal, one trade at a time. Breakout: the day&apos;s first 1-minute close beyond the range,
              entered at that close. Reversal: the breakout fails (a candle closes back inside the range), price consolidates for a few
              candles (the length is picked per stock), and the first close beyond that box on the side opposite the breakout opens the
              opposite trade. At most one breakout and one reversal a day. Every trade exits at its
              stop-loss, its target or the square-off. Rules are chosen in four stages (opening range, breakout stop-loss and target,
              consolidation length, reversal stop-loss and target), then an entry cut-off at the first hour that lost money, on the optimisation
              period only, scored on consistency, not on the single best profit. Walk-forward: {m.settings.wf_folds} folds, each
              re-optimised on earlier data and tested on the next window. A setting needs at least {m.settings.min_trades.orb ?? 30} trades
              to count.
            </div>
          </fieldset>
        </aside>

        <section style={{ minWidth: 0 }}>
          <StudiesCard loaded={!!studies.data} rows={rows} studyId={studyId} onPick={(sid) => { setLinkStock(null); setStudyId(sid); }} onChanged={() => { meta.reload(); studies.reload(); }}
            onDeleted={(id) => { if (id === studyId) setStudyId(null); }} />
          {studyId !== null && (
            <StudyView key={studyId} id={studyId} running={rows.find((r) => r.id === studyId)?.status === "running"} initialOpen={linkStock}
              riskAmount={m.settings.risk_amount} onReoptimise={(s) => start([s])} canRun={!busy && !m.busy} onUseSettings={loadSettings} />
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

function StudyView({ id, running, initialOpen, riskAmount, onReoptimise, canRun, onUseSettings }: {
  id: number; running: boolean; initialOpen: string | null; riskAmount: number; onReoptimise: (symbol: string) => void; canRun: boolean;
  onUseSettings: UseSettings;
}) {
  const st = usePoll<Orb2Study>(`/api/orb2/studies/${id}`, running ? 5000 : 600000);
  const [setup, setSetup] = useState<Orb2Setup>("orb");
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
  const avail = useMemo(() => {   // new studies: "orb" only; older studies: breakout / reversal / combined
    const have = SETUPS.filter((k) => (s?.stocks || []).some((r) => r[k]));
    return have.length ? have : (["orb"] as Orb2Setup[]);
  }, [s]);
  useEffect(() => { if (!avail.includes(setup)) setSetup(avail[0]); }, [avail, setup]);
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
          {avail.length > 1 && <div className="seg">
            {avail.map((k) => <button key={k} className={setup === k ? "on" : ""} onClick={() => setSetup(k)}>{SETUP_LABEL[k]}</button>)}
          </div>}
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
                <th rowSpan={2}>{setup === "orb" ? "Verdict" : `${SETUP_LABEL[setup]} verdict`}</th>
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
                    <td><b>{r.ticker}</b>{avail.length > 1 && r.best_overall === setup && <span className="muted" title="Best of breakout / reversal / combined in verification"> ★</span>}</td>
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
          optimiser never saw. Expectancy R = average result per trade in units of the planned risk.{avail.length > 1 ? " ★ = best setup for that stock in verification." : ""}
        </div>
      </div>
      {open && (
        <StockReport key={`${id}-${open}`} studyId={id} symbol={open} riskAmount={riskAmount} initialSetup={setup}
          onClose={() => setOpen(null)} onReoptimise={() => onReoptimise(open)} canRun={canRun} onUseSettings={onUseSettings} />
      )}
    </>
  );
}

// ------------------------------------------------------------------ one stock: report A–F

function StockReport({ studyId, symbol, riskAmount, initialSetup, onClose, onReoptimise, canRun, onUseSettings }: {
  studyId: number; symbol: string; riskAmount: number; initialSetup: Orb2Setup; onClose: () => void; onReoptimise: () => void; canRun: boolean;
  onUseSettings: UseSettings;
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
  const avail = SETUPS.filter((k) => rep.setups[k]);
  const e = rep.setups[setup] ?? rep.setups[avail[0]];
  const shown = rep.setups[setup] ? setup : avail[0];
  const rb = rep.robustness[shown];
  const risk = Number(rep.settings?.risk_amount ?? riskAmount);

  return (
    <>
      <div className="card">
        <h2>
          {shortTicker(symbol)} · ORB v2 report
          <span className="right row">
            <span className="muted">
              {d.first} → {d.last} · {d.optimisation_sessions} optimisation + {d.verification_sessions} verification sessions
              {d.session && d.session.name !== "NSE" ? ` · ${d.session.name} ${d.session.start}–${d.session.close}, square-off ${d.session.square_off}` : ""}
              {pointNote(d.point_value) ? ` · ${pointNote(d.point_value)}` : ""}
              {rep.runtime_sec ? ` · ${rep.runtime_sec}s` : ""}
            </span>
            <button className="small" disabled={!canRun} onClick={onReoptimise} title="Run a new single-stock study with the latest data">Re-optimise</button>
            <button className="small" onClick={onClose}>Close</button>
          </span>
        </h2>
        <Recommendation rep={rep} />
      </div>

      <div className="card">
        <h2>
          {avail.length > 1 ? "Setup" : SETUP_LABEL[shown]}
          <span className="right">
            {avail.length > 1 && <div className="seg">
              {avail.map((k) => (
                <button key={k} className={setup === k ? "on" : ""} onClick={() => setSetup(k)}>
                  {SETUP_LABEL[k]} {rep.robustness[k] ? <span className={`dot-${verdictTone(rep.robustness[k]!.verdict)}`} /> : null}
                </button>
              ))}
            </div>}
          </span>
        </h2>
        {!e ? <div className="muted">No result for this setup.</div> : e.status !== "ok" ? (
          <div className="muted">{e.status}{e.tested_combinations ? ` · ${int(e.tested_combinations)} combinations tested` : ""}</div>
        ) : (
          <SetupSection setup={shown} e={e} rb={rb} rep={rep} risk={risk} studyId={studyId} symbol={symbol}
            onUse={shown === "orb" && e.config ? () => onUseSettings(symbol, shown, e.config!, `study #${studyId}`) : undefined} />
        )}
      </div>

      <Baseline rep={rep} />
    </>
  );
}

function Recommendation({ rep }: { rep: Orb2Report }) {
  const rc = rep.recommendation;
  const good = ((rc.robust_setups as string[] | undefined) || []).map((k) => SETUP_LABEL[k as Orb2Setup] ?? k);
  const cols = SETUPS.filter((k) => k !== "combined" && rep.setups[k]?.status === "ok");
  return (
    <>
      <h3 className="sect">F · Recommendation</h3>
      <div className="kpis">
        <div className="kpi"><div className="l">Suitable for</div><div className="v" style={{ fontSize: 16 }}>{(rc.suitability as string) || "–"}</div>
          <div className="s">{good.length ? `robust / promising: ${good.join(", ")}` : "no setup held up out of sample"}</div></div>
        <div className="kpi"><div className="l">Best in verification</div><div className="v" style={{ fontSize: 16 }}>{rc.best_overall ? SETUP_LABEL[rc.best_overall as Orb2Setup] : "–"}</div>
          <div className="s">highest verification expectancy among setups with some edge</div></div>
        <div className="kpi"><div className="l">Typical day range</div><div className="v" style={{ fontSize: 16 }}>{rep.data.median_atr_pct != null ? `${num(rep.data.median_atr_pct)}%` : `${num(rep.data.median_atr_pts)} pts`}</div>
          <div className="s">avg price ₹{num(rep.data.avg_price)}</div></div>
      </div>
      <div className="table-wrap" style={{ marginTop: 10 }}>
        <table>
          <thead><tr><th></th>{cols.map((k) => <th key={k}>{SETUP_LABEL[k]}</th>)}</tr></thead>
          <tbody>
            <tr><td>Best regime</td>{cols.map((k) => <td key={k}>{REGIME_LABEL[rc[`best_regime_${k}`] as string] ?? "–"}</td>)}</tr>
            <tr><td>Stop-loss</td>{cols.map((k) => <td key={k}>{(rc[`stop_${k}`] as string) ?? "–"}</td>)}</tr>
            <tr><td>Target</td>{cols.map((k) => <td key={k}>{(rc[`target_${k}`] as string) ?? "–"}</td>)}</tr>
            <tr><td>Exit</td>{cols.map((k) => <td key={k}>{(rc[`management_${k}`] as string) ?? "–"}</td>)}</tr>
          </tbody>
        </table>
      </div>
    </>
  );
}

function SetupSection({ setup, e, rb, rep, risk, studyId, symbol, onUse }: {
  setup: Orb2Setup; e: Orb2SetupReport; rb?: Orb2Robustness; rep: Orb2Report; risk: number; studyId: number; symbol: string;
  onUse?: () => void;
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
      <h3 className="sect">
        A · Parameters
        {onUse && <button className="small" style={{ marginLeft: "auto" }} onClick={onUse} title="Open these settings in “Backtest my settings” to change and re-run them">Use these settings</button>}
      </h3>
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
            {int(e.tested_combinations)} combinations tested in {e.stages?.length || 3} stages, on the optimisation period only. Picks are scored on consistency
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

      {e.by_setup && (
        <div className="table-wrap" style={{ marginTop: 10 }}>
          <table>
            <thead><tr><th>{setup === "combined" ? "Inside combined" : "Inside the strategy"}</th><th className="num muted">Opt trades</th><th className="num muted">Opt R</th><th className="num">Verify trades</th><th className="num">Verify R</th><th className="num">Verify pts</th></tr></thead>
            <tbody>
              {Object.entries(e.by_setup).map(([k, v]) => (
                <tr key={k}>
                  <td>{setup === "combined" ? SETUP_LABEL[k as Orb2Setup] ?? k : `${LEG_LABEL[k] ?? k} trades`}</td>
                  <td className="num muted">{int(v.optimisation.trades)}</td><td className="num muted">{signed(v.optimisation.expectancy_r, 3)}</td>
                  <td className="num">{int(v.verification.trades)}</td><td className={`num ${toneOf(v.verification.expectancy_r)}`}>{signed(v.verification.expectancy_r, 3)}</td>
                  <td className={`num ${toneOf(v.verification.net_pts)}`}>{signed(v.verification.net_pts)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <EquityAndTrades studyId={studyId} symbol={symbol} setup={setup} verifyStart={rep.data.verify_start}
        configs={Object.fromEntries(Object.entries(rep.setups).map(([k, x]) => [k, x?.config]))} />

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
      {e.by_entry_time && <EntryTimeTable rows={e.by_entry_time} cutoff={e.cutoff?.time ?? null} />}
      {e.by_entry_time && (
        <div className="sub">
          {e.cutoff
            ? <>Entry cut-off: <b>no new trades from {e.cutoff.time}</b>. {e.cutoff.hour_r !== undefined
                ? <>In the optimisation period {e.cutoff.time} was the first hour to lose money ({int(e.cutoff.hour_trades)} trades, {signed(e.cutoff.hour_r, 2)} R), so every trade from then on is left out: {int(e.cutoff.trades)} of {int(e.cutoff.of_trades)} trades, which made {signed(e.cutoff.r, 2)} R ({signed(e.cutoff.pts)} pts) together.</>
                : <>In the optimisation period the {int(e.cutoff.trades)} of {int(e.cutoff.of_trades)} trades entered from then on made {signed(e.cutoff.r, 2)} R ({signed(e.cutoff.pts)} pts), so they are left out.</>}
              {" "}The verification columns show what those hours did on unseen days. The other numbers in this report use the cut-off.</>
            : <>No entry cut-off: no hour after the first one lost money in the optimisation period, so trades can open until the square-off.</>}
        </div>
      )}
      {e.trigger_test && <TriggerTestTable rows={e.trigger_test} />}
      {rb && <RobustnessTable rb={rb} />}

      {e.stages && e.stages.length > 0 && (
        <details style={{ marginTop: 14 }}>
          <summary className="muted" style={{ cursor: "pointer" }}>Optimisation stages: best candidates per stage</summary>
          {e.stages.map((sg) => (
            <div key={sg.stage} style={{ marginTop: 8 }}>
              <div className="sub">Stage {sg.stage} · {int(sg.combinations)} combinations ({sg.name ?? (sg.stage === 1 ? "entry rules" : sg.stage === 2 ? "stops, targets, management" : "filters, timing")})</div>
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
  // last_entry is set after the search (automatic cut-off), so it is not a difference between candidates
  const diff = Object.keys(c).filter((k) => k !== "last_entry" && c[k] !== final[k]).map((k) => `${k}=${c[k]}`);
  return diff.length ? `differs from final: ${diff.join(", ")}` : "= final pick";
}

/** Optimisation / verification cells: trades, then R per trade and points (muted for optimisation). */
function PeriodCells({ g, extra, muted }: { g?: { trades: number; expectancy_r?: number | null; net_pts?: number | null }; extra?: React.ReactNode; muted?: boolean }) {
  const m = muted ? " muted" : "";
  if (!g || !g.trades) return <><td className={`num${m}`}>0</td>{extra !== undefined && <td className={`num${m}`}>–</td>}<td className={`num${m}`}>–</td><td className={`num${m}`}>–</td></>;
  return (
    <>
      <td className={`num${m}`}>{int(g.trades)}</td>
      {extra !== undefined && <td className={`num${m}`}>{extra}</td>}
      <td className={`num ${muted ? "muted" : toneOf(g.expectancy_r)}`}>{signed(g.expectancy_r, 3)}</td>
      <td className={`num ${muted ? "muted" : toneOf(g.net_pts)}`}>{signed(g.net_pts)}</td>
    </>
  );
}

function EntryTimeTable({ rows, cutoff }: { rows: { optimisation: Orb2EntryTimeRow[]; verification: Orb2EntryTimeRow[] }; cutoff: string | null }) {
  const [kind, setKind] = useState<Orb2TradeKind>("all");
  const keys = Array.from(new Set([...rows.optimisation, ...rows.verification].map((r) => `${r.from}–${r.to}`))).sort();
  const find = (list: Orb2EntryTimeRow[], k: string) => list.find((r) => `${r.from}–${r.to}` === k);
  const all = kind === "all";
  const head = all ? ["Trades", "Reversals", "R / trade", "Points"] : ["Trades", "R / trade", "Points"];
  const hasTypes = rows.optimisation.some((r) => r.by_type);
  return (
    <>
      <h3 className="sect">Results by entry time{hasTypes && <KindFilter kind={kind} setKind={setKind} />}</h3>
      <div className="table-wrap">
        <table>
          <thead>
            <tr><th rowSpan={2}>Entered</th><th colSpan={head.length} className="num muted">Optimisation</th><th colSpan={head.length} className="num">Verification</th></tr>
            <tr>{head.map((h) => <th key={`o${h}`} className="num muted">{h}</th>)}{head.map((h) => <th key={`v${h}`} className="num">{h}</th>)}</tr>
          </thead>
          <tbody>
            {keys.map((k) => {
              const ro = find(rows.optimisation, k), rv = find(rows.verification, k);
              const o = entryRowFor(ro, kind), v = entryRowFor(rv, kind);
              return (
                <tr key={k} style={cutoff && k.slice(0, 5) >= cutoff ? { opacity: 0.55 } : undefined}>
                  <td>{k}{cutoff && k.slice(0, 5) >= cutoff && <span className="pill fail" style={{ marginLeft: 6 }}>cut</span>}</td>
                  <PeriodCells g={o} extra={all ? (ro ? int(ro.reversals) : "–") : undefined} muted />
                  <PeriodCells g={v} extra={all ? (rv ? int(rv.reversals) : "–") : undefined} />
                </tr>
              );
            })}
            {!keys.length && <tr><td colSpan={9} className="muted">No trades.</td></tr>}
          </tbody>
        </table>
      </div>
      <div className="sub">The chosen settings&apos; trades by the hour they were opened, before any entry cut-off. Hours marked &quot;cut&quot; are left out by the cut-off below.</div>
    </>
  );
}

function TriggerTestTable({ rows }: { rows: { optimisation: Orb2TriggerTestRow[]; verification: Orb2TriggerTestRow[] } }) {
  const head = ["Reversals", "Win %", "R / trade", "Points", "Strategy R / trade"];
  const cells = (z: Orb2TriggerTestRow | undefined, muted: boolean) => {
    const m = muted ? "muted" : "";
    const r = z?.reversal;
    return (
      <>
        <td className={`num ${m}`}>{int(r?.trades ?? 0)}</td>
        <td className={`num ${m}`}>{r?.trades ? num(r.win_rate) : "–"}</td>
        <td className={`num ${muted ? m : toneOf(r?.expectancy_r)}`}>{r?.trades ? signed(r.expectancy_r, 3) : "–"}</td>
        <td className={`num ${muted ? m : toneOf(r?.net_pts)}`}>{r?.trades ? signed(r.net_pts) : "–"}</td>
        <td className={`num ${muted ? m : toneOf(z?.all.expectancy_r)}`}>{z?.all.trades ? signed(z.all.expectancy_r, 3) : "–"}</td>
      </>
    );
  };
  return (
    <>
      <h3 className="sect">Consolidation length test</h3>
      <div className="table-wrap">
        <table>
          <thead>
            <tr><th rowSpan={2}>Consolidation</th><th colSpan={5} className="num muted">Optimisation</th><th colSpan={5} className="num">Verification</th></tr>
            <tr>{head.map((h) => <th key={`o${h}`} className="num muted">{h}</th>)}{head.map((h) => <th key={`v${h}`} className="num">{h}</th>)}</tr>
          </thead>
          <tbody>
            {rows.optimisation.map((z, i) => (
              <tr key={z.trigger} style={z.yours ? { fontWeight: 600 } : undefined}>
                <td>{z.label}{z.yours && <span className="muted"> (chosen)</span>}</td>
                {cells(z, true)}
                {cells(rows.verification[i], false)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="sub">
        The chosen settings re-run with only the consolidation length changed. Under ~30 reversal trades is too few to judge a length.
        Judge them on the optimisation columns: choosing from the verification columns would make the verification no longer blind.
      </div>
    </>
  );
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

function EquityAndTrades({ studyId, symbol, setup, verifyStart, configs }: {
  studyId: number; symbol: string; setup: Orb2Setup; verifyStart: string;
  configs: Record<string, Record<string, number> | null | undefined>;
}) {
  const [period, setPeriod] = useState<"" | "optimisation" | "verification">("");
  const [kind, setKind] = useState<Orb2TradeKind>("all");
  const [page, setPage] = useState(0);
  const [sel, setSel] = useState(0);              // row on this page drawn below the table; -1 = last row (after "Prev" across pages)
  const per = 50;
  useEffect(() => { setPage(0); setSel(0); }, [setup, period, kind, symbol, studyId]);
  const q = `/api/orb2/studies/${studyId}/trades?symbol=${encodeURIComponent(symbol)}&setup=${setup}&limit=${per}&offset=${page * per}${period ? `&period=${period}` : ""}${kind !== "all" ? `&kind=${kind}` : ""}`;
  const t = usePoll<Orb2Trades>(q, 600000);
  const equity = useMemo(() => (t.data?.equity || []).map(([d, p, c, n]) => [d, p, c, n] as [string, number, number, number]), [t.data]);
  const pages = Math.max(1, Math.ceil((t.data?.total || 0) / per));
  const rows = t.data?.rows || [];
  const hasContract = rows.some((r) => r.contract);
  const at = sel < 0 ? rows.length - 1 : Math.min(sel, rows.length - 1);
  const picked = rows[at];
  const src = picked?.source || setup;
  const showLeg = setup === "combined" || rows.some((r) => r.source === "reversal");   // older studies had reversal trades
  const gotoPage = (p: number, s: number) => { setPage(p); setSel(s); };

  return (
    <>
      <h3 className="sect">Cumulative points <span className="muted" style={{ fontWeight: 400 }}>· per share, one position at a time{kind !== "all" ? ` · ${kind} trades only` : ""}</span></h3>
      <EquityChart data={equity} unit="pts" marker={{ date: verifyStart, label: "verification →" }} />

      <h3 className="sect">
        Trades
        <span style={{ marginLeft: 12 }} className="seg">
          {(["", "optimisation", "verification"] as const).map((p) => (
            <button key={p || "all"} className={period === p ? "on" : ""} onClick={() => setPeriod(p)}>{p ? p[0].toUpperCase() + p.slice(1) : "All"}</button>
          ))}
        </span>
        {setup === "orb" && <KindFilter kind={kind} setKind={setKind} />}
      </h3>
      <div className="table-wrap" style={{ maxHeight: 420 }}>
        <table>
          <thead>
            <tr><th>Day</th><th>Period</th>{showLeg && <th>Trade</th>}{hasContract && <th>Contract</th>}<th>Side</th><th>In</th><th>Out</th>
              <th className="num">Entry</th><th className="num">Stop</th><th className="num">Target</th><th className="num">Exit</th><th>Reason</th>
              <th className="num">Points</th><th className="num">R</th><th className="num">MFE</th><th className="num">MAE</th><th>Regime</th></tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={`${r.day}-${r.entry_time}-${i}`} className={`pick ${i === at ? "sel" : ""}`} onClick={() => setSel(i)}
                title="Show this trade on the chart below">
                <td>{r.day}</td>
                <td className={r.period === "verification" ? "" : "muted"}>{r.period === "verification" ? "verify" : "opt"}</td>
                {showLeg && <td className="muted">{LEG_LABEL[r.source ?? ""] ?? r.source}</td>}
                {hasContract && <td className="muted">{r.contract ? shortTicker(r.contract) : "–"}</td>}
                <td className={r.side > 0 ? "up" : "down"}>{r.side > 0 ? "long" : "short"}</td>
                <td>{r.entry_time}</td><td>{r.exit_time}</td>
                <td className="num">{num(r.entry)}</td><td className="num muted">{num(r.stop)}</td><td className="num muted">{num(r.target)}</td>
                <td className="num">{num(r.exit)}</td>
                <td className="muted">{r.reason === "eod" ? `${symbol.startsWith("MCX:") ? "23:15" : "15:15"} close` : r.reason === "reverse" ? "reversed" : r.reason}{r.partial ? " · partial" : ""}</td>
                <td className={`num ${toneOf(r.pts)}`}>{signed(r.pts)}</td>
                <td className={`num ${toneOf(r.r)}`}>{signed(r.r)}</td>
                <td className="num muted">{num(r.mfe)}</td><td className="num muted">{num(r.mae)}</td>
                <td className="muted">{r.regime ? REGIME_LABEL[r.regime] : "–"}</td>
              </tr>
            ))}
            {t.data && !t.data.rows.length && <tr><td colSpan={17} className="muted">No trades.</td></tr>}
          </tbody>
        </table>
      </div>
      <div className="pager">
        <span>{int(t.data?.total)} trades · click a row to see it on the chart below · times are 1-minute bar starts (IST); exit time is the end of the exit bar</span>
        <button className="small" disabled={page === 0} onClick={() => gotoPage(page - 1, 0)}>Prev</button>
        <span>{page + 1} / {pages}</span>
        <button className="small" disabled={page + 1 >= pages} onClick={() => gotoPage(page + 1, 0)}>Next</button>
      </div>
      {picked && (
        <TradeChart
          symbol={symbol}
          trade={{ ...picked, setup: picked.source || setup }}
          sameDay={rows.filter((r) => r.day === picked.day).map((r) => ({ ...r, setup: r.source || setup }))}
          config={configs[src] ?? configs[setup]}
          title={`${LEG_LABEL[src] ?? src} · ${picked.period === "verification" ? "verification" : "optimisation"} period`}
          position={`trade ${int(page * per + at + 1)} of ${int(t.data?.total)}`}
          onPrev={at > 0 ? () => setSel(at - 1) : page > 0 ? () => gotoPage(page - 1, -1) : undefined}
          onNext={at + 1 < rows.length ? () => setSel(at + 1) : page + 1 < pages ? () => gotoPage(page + 1, 0) : undefined}
        />
      )}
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
