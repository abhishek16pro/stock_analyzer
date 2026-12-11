"use client";

// ORB Lab "Sector lab": user-defined groups of stocks. Every stock of a sector is optimised on its own (with
// brokerage, taxes and slippage), then its frozen settings are run unchanged on every other stock of the sector.
// The ranking favours settings that make money on most of the OTHER stocks, not the biggest profit on one.

import { useEffect, useMemo, useState } from "react";
import {
  del, post, put, usePoll,
  type CostPreview, type CostSettings, type Orb2ManualResult, type Orb2Meta, type Orb2Setup, type Sector,
  type SectorMoney, type SectorPeriod, type SectorRankRow, type SectorStudy, type SectorStudyRow,
} from "@/lib/api";
import { int, num, ymdhm } from "@/lib/format";
import { useToast } from "@/components/Toast";
import { SETUP_LABEL, SETUPS, pf, share, shortTicker, signed, toneOf } from "@/components/orb2-shared";
import { ManualResults } from "@/components/OrbManual";

type Stock = Orb2Meta["stocks"][number];
type Pick = { primary: string; setup: Orb2Setup };

const PERIODS: SectorPeriod[] = ["full", "optimisation", "verification"];
const PERIOD_LABEL: Record<SectorPeriod, string> = { full: "Whole window", optimisation: "Tuning months", verification: "Unseen months" };
const PERIOD_NOTE: Record<SectorPeriod, string> = {
  full: "Tuning and unseen months together.",
  optimisation: "The months the settings were tuned on: in-sample for the stock they were tuned on, the same dates on a different stock for the others.",
  verification: "The last months, never used for any choice: out-of-sample in time and (off the diagonal) in stock too.",
};
const RATING_TONE: Record<string, string> = { Strong: "ok", Good: "ok", Moderate: "warn", Weak: "fail" };
const COST_FIELDS: [keyof CostSettings, string, string, number][] = [
  ["capital", "Capital per trade", "₹", 1000],
  ["brokerage_per_order", "Brokerage per order (cap)", "₹", 1],
  ["brokerage_pct", "Brokerage per order", "%", 0.01],
  ["slippage_pct", "Slippage per side", "%", 0.01],
];
const COST_ITEM: Record<string, string> = {
  brokerage: "Brokerage", stt: "STT / CTT", exchange: "Exchange fees", sebi: "SEBI fee", stamp: "Stamp duty", gst: "GST", slippage: "Slippage",
};
const exchangeOf = (symbols: string[]) => (symbols[0]?.startsWith("MCX:") ? "MCX" : "NSE");
const pctTxt = (v: number | null | undefined, d = 2) => (v === null || v === undefined ? "–" : `${signed(v, d)}%`);

// ------------------------------------------------------------------ main

export default function SectorLab({ stocks, busy, defaultVerifyMonths, onChanged, onOpenReport }: {
  stocks: Stock[]; busy: number | null; defaultVerifyMonths: number;
  onChanged: () => void; onOpenReport: (studyId: number, symbol: string) => void;
}) {
  const toast = useToast();
  const sectors = usePoll<{ rows: Sector[] }>("/api/orb2/sectors", 60000);
  const studies = usePoll<{ rows: SectorStudyRow[] }>("/api/orb2/sector-studies", busy ? 3000 : 20000);
  const [sectorId, setSectorId] = useState<number | null>(null);
  const [editing, setEditing] = useState<Sector | "new" | null>(null);
  const [months, setMonths] = useState(defaultVerifyMonths);
  const [costs, setCosts] = useState<CostSettings | null>(null);
  const [preview, setPreview] = useState<CostPreview | null>(null);
  const [costErr, setCostErr] = useState<string | null>(null);
  const [studyId, setStudyId] = useState<number | null>(null);
  const [running, setRunning] = useState(false);

  const list = sectors.data?.rows || [];
  const sector = list.find((s) => s.id === sectorId) || null;
  const rows = studies.data?.rows || [];

  useEffect(() => { if (sectorId === null && list.length) setSectorId(list[0].id); }, [list, sectorId]);
  useEffect(() => { if (studyId === null && rows.length) setStudyId(rows[0].id); }, [rows, studyId]);
  useEffect(() => { // cost preview (debounced); the first call fills in the defaults
    const t = setTimeout(async () => {
      try {
        const r = await post<CostPreview>("/api/orb2/costs", costs || {});
        setPreview(r);
        setCostErr(null);
        if (!costs) setCosts(r.settings);
      } catch (e) {
        setCostErr((e as Error).message);
      }
    }, costs ? 300 : 0);
    return () => clearTimeout(t);
  }, [costs]);

  async function run() {
    if (!sector || !costs) return;
    setRunning(true);
    try {
      const r = await post<{ id: number; symbols: number }>("/api/orb2/sector-studies", { sector_id: sector.id, verify_months: months, costs });
      toast(`Sector study #${r.id} started · ${r.symbols} stocks`);
      setStudyId(r.id);
      studies.reload();
      onChanged();
    } catch (e) {
      toast((e as Error).message, "err");
    } finally {
      setRunning(false);
    }
  }

  const ex = sector ? exchangeOf(sector.symbols) : "NSE";
  const bd = preview?.[ex as "NSE" | "MCX"];
  const canRun = !!sector && sector.symbols.length >= 2 && !!costs && !costErr && !running && !busy;

  return (
    <div className="bt">
      <div className="bt-form">
        <div className="card" style={{ marginTop: 0 }}>
          <h2>Sectors <span className="right"><button onClick={() => setEditing("new")}>New sector</button></span></h2>
          {!sectors.data && <div className="sub">Loading…</div>}
          {sectors.data && !list.length && <div className="sub">No sectors yet. Create one and add the stocks that belong together (e.g. Pharma, Banks).</div>}
          <div className="sector-list">
            {list.map((s) => (
              <div key={s.id} className={`sector-item ${s.id === sectorId ? "on" : ""}`} onClick={() => setSectorId(s.id)}>
                <div>
                  <div className="ticker">{s.name}</div>
                  <div className="sub" style={{ marginTop: 0 }}>{s.symbols.length} stock{s.symbols.length === 1 ? "" : "s"}
                    {s.symbols.length ? ` · ${s.symbols.slice(0, 4).map(shortTicker).join(", ")}${s.symbols.length > 4 ? "…" : ""}` : ""}</div>
                </div>
                <button className="link" onClick={(e) => { e.stopPropagation(); setEditing(s); }}>Edit</button>
              </div>
            ))}
          </div>
        </div>

        {editing && (
          <SectorEditor key={editing === "new" ? "new" : editing.id} sector={editing === "new" ? null : editing} stocks={stocks}
            onClose={() => setEditing(null)}
            onSaved={(s) => { setEditing(null); setSectorId(s.id); sectors.reload(); }}
            onDeleted={(id) => { setEditing(null); if (id === sectorId) setSectorId(null); sectors.reload(); }} />
        )}

        <div className="card">
          <h2>Run a sector study</h2>
          {sector ? (
            <div className="sub" style={{ marginTop: 0, marginBottom: 8 }}>
              <b>{sector.name}</b>: optimise each of its {sector.symbols.length} stocks, then test each stock&apos;s settings unchanged on all the others.
            </div>
          ) : <div className="sub">Pick or create a sector first.</div>}
          <div className="field">
            <label>Unseen months at the end</label>
            <select value={months} onChange={(e) => setMonths(Number(e.target.value))}>
              {[1, 2, 3, 4, 6].map((n) => <option key={n} value={n}>{n}</option>)}
            </select>
          </div>
          <h3 className="sect">Trading costs</h3>
          {costs && COST_FIELDS.map(([k, label, unit, step]) => (
            <div className="field" key={k}>
              <label>{label} <span className="muted">{unit}</span></label>
              <input type="number" step={step} min={0} value={costs[k]}
                onChange={(e) => setCosts({ ...costs, [k]: e.target.value === "" ? 0 : Number(e.target.value) })} />
            </div>
          ))}
          {costErr && <div className="sub err-text">{costErr}</div>}
          {bd && !costErr && (
            <div className="cost-box">
              <div className="row"><b>Round trip ({ex})</b><span className="spacer" />
                <b>{num(bd.round_trip_pct)}%</b><span className="muted">≈ ₹{num(bd.round_trip_rs)}</span></div>
              {Object.entries(bd.items).map(([k, v]) => (
                <div className="row" key={k}><span className="muted">{COST_ITEM[k] || k}</span><span className="spacer" /><span>{v.toFixed(4)}%</span></div>
              ))}
              <div className="sub">Brokerage is the lower of the ₹ cap and the % per order, buy and sell. Taxes are the statutory intraday rates, GST on brokerage + exchange fees. Taken off every trade, in the optimisation too.</div>
            </div>
          )}
          <div className="row" style={{ marginTop: 10 }}>
            <button className="primary" disabled={!canRun} onClick={run}>
              {running ? "Starting…" : sector ? `Run ${sector.name}` : "Run"}
            </button>
          </div>
          {busy ? <div className="sub">Study #{busy} is running. One study runs at a time.</div> : null}
          {sector && sector.symbols.length < 2 && <div className="sub">Add at least 2 stocks to the sector.</div>}
          <div className="sub">
            All stocks are measured over the same dates (the period every one of them has 1-minute data for).
            Each stock takes about as long as a normal optimisation, plus a few seconds per other stock.
          </div>
        </div>
      </div>

      <div style={{ minWidth: 0 }}>
        <StudiesList rows={rows} loaded={!!studies.data} studyId={studyId} onPick={setStudyId}
          onChanged={() => { studies.reload(); onChanged(); }} onDeleted={(id) => { if (id === studyId) setStudyId(null); }} />
        {studyId !== null && <StudyView key={studyId} id={studyId} onOpenReport={onOpenReport} />}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ sector editor

function SectorEditor({ sector, stocks, onClose, onSaved, onDeleted }: {
  sector: Sector | null; stocks: Stock[]; onClose: () => void; onSaved: (s: Sector) => void; onDeleted: (id: number) => void;
}) {
  const toast = useToast();
  const [name, setName] = useState(sector?.name || "");
  const [picked, setPicked] = useState<string[]>(sector?.symbols || []);
  const [q, setQ] = useState("");
  const [saving, setSaving] = useState(false);
  const byKey = useMemo(() => Object.fromEntries(stocks.map((s) => [s.symbol, s])), [stocks]);
  const ex = picked.length ? exchangeOf(picked) : null;
  const shown = useMemo(() => {
    const t = q.trim().toLowerCase();
    return stocks.filter((s) => !t || s.ticker.toLowerCase().includes(t) || s.name.toLowerCase().includes(t)).slice(0, 200);
  }, [stocks, q]);

  const toggle = (sym: string) => setPicked((p) => (p.includes(sym) ? p.filter((x) => x !== sym) : [...p, sym]));

  async function save() {
    setSaving(true);
    try {
      const body = { name, symbols: picked };
      const s = sector ? await put<Sector>(`/api/orb2/sectors/${sector.id}`, body) : await post<Sector>("/api/orb2/sectors", body);
      toast(`Saved ${s.name} · ${s.symbols.length} stocks`);
      onSaved(s);
    } catch (e) {
      toast((e as Error).message, "err");
    } finally {
      setSaving(false);
    }
  }

  async function remove() {
    if (!sector || !window.confirm(`Delete the sector "${sector.name}"? Its finished studies are kept.`)) return;
    try {
      await del(`/api/orb2/sectors/${sector.id}`);
      toast(`Deleted ${sector.name}`);
      onDeleted(sector.id);
    } catch (e) {
      toast((e as Error).message, "err");
    }
  }

  return (
    <div className="card">
      <h2>{sector ? `Edit ${sector.name}` : "New sector"}</h2>
      <div className="field wide">
        <label>Name</label>
        <input type="text" value={name} maxLength={80} placeholder="e.g. Pharma" onChange={(e) => setName(e.target.value)} />
      </div>
      <div className="field wide">
        <label>Stocks in this sector ({picked.length})</label>
        <div className="chips">
          {picked.map((s) => (
            <span key={s} className="chip on" title="Remove" onClick={() => toggle(s)}>{shortTicker(s)} ×</span>
          ))}
          {!picked.length && <span className="muted">None yet. Tick stocks below.</span>}
        </div>
      </div>
      <div className="field wide">
        <label>Add stocks <span className="muted">(only stocks with 1-minute data are listed)</span></label>
        <input type="search" value={q} placeholder="Search ticker or name" onChange={(e) => setQ(e.target.value)} />
      </div>
      <div className="sector-pick">
        {shown.map((s) => {
          const other = ex !== null && exchangeOf([s.symbol]) !== ex;
          return (
            <label key={s.symbol} className={other ? "muted" : ""} title={other ? "A sector cannot mix NSE stocks and MCX commodities" : s.name}>
              <input type="checkbox" checked={picked.includes(s.symbol)} disabled={other && !picked.includes(s.symbol)} onChange={() => toggle(s.symbol)} />
              <span className="ticker">{shortTicker(s.symbol)}</span> <span className="name">{s.name}</span>
              {s.first && <span className="muted" style={{ marginLeft: "auto", fontSize: 11 }}>{s.first.slice(0, 7)}</span>}
            </label>
          );
        })}
        {!shown.length && <div className="sub">No stock matches.</div>}
      </div>
      {picked.some((s) => !byKey[s]) && <div className="sub">Some stocks of this sector have no 1-minute data any more; untick them or download their history.</div>}
      <div className="row" style={{ marginTop: 10 }}>
        <button className="primary" disabled={saving || !name.trim()} onClick={save}>{saving ? "Saving…" : "Save"}</button>
        <button onClick={onClose}>Cancel</button>
        <span className="spacer" />
        {sector && <button className="danger" onClick={remove}>Delete sector</button>}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ studies list

function StudiesList({ rows, loaded, studyId, onPick, onChanged, onDeleted }: {
  rows: SectorStudyRow[]; loaded: boolean; studyId: number | null; onPick: (id: number) => void;
  onChanged: () => void; onDeleted: (id: number) => void;
}) {
  const toast = useToast();
  async function act(r: SectorStudyRow) {
    try {
      if (r.status === "running" || r.status === "queued") {
        await post(`/api/orb2/studies/${r.id}/cancel`);
        toast(`Cancelling study #${r.id}`);
      } else {
        if (!window.confirm(`Delete sector study #${r.id} (${r.sector})?`)) return;
        await del(`/api/orb2/studies/${r.id}`);
        toast(`Deleted study #${r.id}`);
        onDeleted(r.id);
      }
      onChanged();
    } catch (e) {
      toast((e as Error).message, "err");
    }
  }
  return (
    <div className="card" style={{ marginTop: 0 }}>
      <h2>Sector studies</h2>
      <div className="table-wrap" style={{ maxHeight: 220 }}>
        <table>
          <thead><tr><th>#</th><th>Sector</th><th>Started</th><th>Status</th><th className="num">Stocks</th><th>Window</th><th className="num">Costs</th><th /></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id} className={`pick ${r.id === studyId ? "sel" : ""}`} onClick={() => onPick(r.id)}>
                <td>{r.id}</td><td className="ticker">{r.sector}</td><td className="muted">{ymdhm(r.created_at)}</td>
                <td>{r.status === "running" ? `running ${r.progress?.done ?? 0}/${r.progress?.total ?? r.symbols.length}` : r.status}</td>
                <td className="num">{r.symbols.length}</td>
                <td className="muted">{r.dates ? `${r.dates.start} → ${r.dates.end}` : "–"}</td>
                <td className="num">{r.cost_pct !== null ? `${num(r.cost_pct)}%` : "–"}</td>
                <td><button className="link" onClick={(e) => { e.stopPropagation(); act(r); }}>
                  {r.status === "running" || r.status === "queued" ? "Cancel" : "Delete"}</button></td>
              </tr>
            ))}
            {loaded && !rows.length && <tr><td colSpan={8} className="muted">No sector studies yet.</td></tr>}
          </tbody>
        </table>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ one sector study

function StudyView({ id, onOpenReport }: { id: number; onOpenReport: (studyId: number, symbol: string) => void }) {
  const toast = useToast();
  const [fast, setFast] = useState(true);
  const q = usePoll<SectorStudy>(`/api/orb2/sector-studies/${id}`, fast ? 4000 : 60000);
  const s = q.data;
  const [period, setPeriod] = useState<SectorPeriod>("full");
  const [pick, setPick] = useState<Pick | null>(null);
  const [detail, setDetail] = useState<{ primary: string; symbol: string; res: Orb2ManualResult | null; err?: string } | null>(null);
  const [view, setView] = useState<Orb2Setup>("orb");

  useEffect(() => { if (s) setFast(s.status === "running" || s.status === "queued"); }, [s?.status]); // eslint-disable-line react-hooks/exhaustive-deps
  const ranking = useMemo(() => s?.ranking || [], [s]);
  useEffect(() => { if (!pick && ranking.length) setPick({ primary: ranking[0].primary, setup: ranking[0].setup }); }, [ranking, pick]);

  async function openDetail(primary: string, symbol: string, setup: Orb2Setup) {
    setDetail({ primary, symbol, res: null });
    setView(setup);
    try {
      const res = await post<Orb2ManualResult>(`/api/orb2/sector-studies/${id}/backtest`, { primary, symbol });
      setDetail({ primary, symbol, res });
      setTimeout(() => document.getElementById("sector-detail")?.scrollIntoView({ behavior: "smooth", block: "start" }), 50);
    } catch (e) {
      setDetail({ primary, symbol, res: null, err: (e as Error).message });
      toast((e as Error).message, "err");
    }
  }

  if (!s) return <div className="card">{q.error ? <span className="err-text">{q.error}</span> : "Loading…"}</div>;
  const t = (sym: string) => s.tickers[sym] || shortTicker(sym);
  const bd = s.costs?.breakdown;
  const sel = pick ? ranking.find((r) => r.primary === pick.primary && r.setup === pick.setup) || null : null;
  const done = Object.keys(s.results).length;

  return (
    <>
      <div className="card">
        <h2>
          {s.sector} · study #{s.id}
          <span className="right row">
            <span className="muted">{s.status}{s.status === "running" ? ` · ${s.progress?.done ?? 0} of ${s.progress?.total ?? s.symbols.length} stocks` : ""}</span>
            <div className="seg">
              {PERIODS.map((p) => <button key={p} className={period === p ? "on" : ""} onClick={() => setPeriod(p)}>{PERIOD_LABEL[p]}</button>)}
            </div>
          </span>
        </h2>
        <div className="kpis">
          <div className="kpi"><div className="l">Common window</div><div className="v" style={{ fontSize: 15 }}>{s.dates.start} → {s.dates.end}</div><div className="s">same dates for every stock</div></div>
          <div className="kpi"><div className="l">Unseen months from</div><div className="v" style={{ fontSize: 15 }}>{s.dates.verify_start}</div><div className="s">{s.settings.verify_months ?? "–"} months never used for tuning</div></div>
          <div className="kpi"><div className="l">Costs per round trip</div><div className="v">{bd ? `${num(bd.round_trip_pct)}%` : "–"}</div><div className="s">{bd ? `≈ ₹${num(bd.round_trip_rs)} on ₹${int(bd.capital)}` : ""}</div></div>
          <div className="kpi"><div className="l">Configurations</div><div className="v">{ranking.length}</div><div className="s">{done} of {s.symbols.length} stocks optimised, one configuration each</div></div>
        </div>
        {s.error && <div className="note">{s.error}</div>}
        {s.ranking_partial && <div className="note">Ranking of the stocks finished so far; it is final when the study completes.</div>}
        <div className="sub">
          {PERIOD_NOTE[period]} Returns are after brokerage, taxes and slippage, every trade sized to ₹{int(s.costs?.capital)}.
          The stocks are the sector&apos;s members today, so stocks that dropped out of the sector earlier are not tested (survivorship).
        </div>
      </div>

      <RankingTable s={s} ranking={ranking} period={period} pick={pick} t={t} onPick={setPick} />
      <Matrix s={s} period={period} setup={pick?.setup || ranking[0]?.setup || "orb"} t={t}
        onSetup={(k) => setPick((p) => ({ primary: p?.primary || s.symbols[0], setup: k }))}
        onCell={(primary, symbol, setup) => { setPick({ primary, setup }); openDetail(primary, symbol, setup); }} />
      {pick && <Experiment s={s} pick={pick} row={sel} period={period} t={t} onDetail={(sym) => openDetail(pick.primary, sym, pick.setup)} onOpenReport={onOpenReport} />}

      {detail && (
        <div id="sector-detail" style={{ marginTop: 14 }}>
          {detail.res ? (
            <ManualResults res={detail.res} view={view} setView={setView}
              title={`${t(detail.symbol)} with ${t(detail.primary)}'s settings`}
              note={`${detail.symbol === detail.primary ? "In-sample: these settings were tuned on this stock (except the unseen months)." : `Settings tuned on ${t(detail.primary)}, run unchanged on ${t(detail.symbol)}.`} Common window ${s.dates.start} → ${s.dates.end}, unseen months from ${s.dates.verify_start}. Points and R below are after costs.`} />
          ) : (
            <div className="card">{detail.err ? <span className="err-text">{detail.err}</span> : `Backtesting ${t(detail.symbol)} with ${t(detail.primary)}'s settings…`}</div>
          )}
        </div>
      )}
    </>
  );
}

// ------------------------------------------------------------------ ranking

function RankingTable({ s, ranking, period, pick, t, onPick }: {
  s: SectorStudy; ranking: SectorRankRow[]; period: SectorPeriod; pick: Pick | null; t: (s: string) => string; onPick: (p: Pick) => void;
}) {
  const [all, setAll] = useState(false);
  const rows = all ? ranking : ranking.slice(0, 15);
  const multi = new Set(ranking.map((r) => r.setup)).size > 1;   // older studies: breakout / reversal / combined
  return (
    <div className="card">
      <h2>Most robust settings <span className="right muted">ranked by consistency across the other stocks, not by profit</span></h2>
      <div className="table-wrap" style={{ maxHeight: 520 }}>
        <table>
          <thead>
            <tr>
              <th>#</th><th>Tuned on</th>{multi && <th>Setup</th>}<th>Rating</th>
              <th className="num" title={`Other stocks with at least ${s.rules.min_trades} trades and a positive return`}>Profitable on</th>
              <th className="num">Median return</th><th className="num">Avg return</th><th className="num" title="Standard deviation of the return across the other stocks">Spread</th>
              <th className="num">Avg win %</th><th className="num">Avg PF</th><th className="num">Worst DD</th>
              <th className="num" title="Median of return / max drawdown across the other stocks">Return / DD</th>
              <th className="num" title="All other stocks together, ₹ per trade as set">Net ₹ (others)</th>
              <th className="num" title="Return on the stock it was tuned on, tuning months (in-sample)">In-sample</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const p = r[period];
              const on = pick?.primary === r.primary && pick.setup === r.setup;
              return (
                <tr key={`${r.primary}-${r.setup}`} className={`pick ${on ? "sel" : ""}`} onClick={() => onPick({ primary: r.primary, setup: r.setup })}>
                  <td>{r.rank}</td><td className="ticker">{t(r.primary)}</td>{multi && <td>{SETUP_LABEL[r.setup]}</td>}
                  <td><span className={`pill ${RATING_TONE[r.rating]}`}>{r.rating}</span></td>
                  <td className="num">{p.profitable}/{r.validation_stocks}{p.too_few_trades ? <span className="muted"> · {p.too_few_trades} thin</span> : null}</td>
                  <td className={`num ${toneOf(p.median_roi_pct)}`}>{pctTxt(p.median_roi_pct)}</td>
                  <td className={`num ${toneOf(p.avg_roi_pct)}`}>{pctTxt(p.avg_roi_pct)}</td>
                  <td className="num muted">{p.roi_std_pct !== null ? `${num(p.roi_std_pct)}%` : "–"}</td>
                  <td className="num">{num(p.avg_win_rate)}</td><td className="num">{pf(p.avg_profit_factor)}</td>
                  <td className="num">{p.worst_dd_pct !== null ? `${num(p.worst_dd_pct)}%` : "–"}</td>
                  <td className={`num ${toneOf(p.median_ret_dd)}`}>{num(p.median_ret_dd)}</td>
                  <td className={`num ${toneOf(p.total_net_profit)}`}>₹{int(p.total_net_profit)}</td>
                  <td className={`num muted`}>{r.in_sample?.trades ? pctTxt(r.in_sample.roi_pct) : "–"}</td>
                </tr>
              );
            })}
            {!ranking.length && <tr><td colSpan={multi ? 14 : 13} className="muted">{s.status === "running" ? "The first stock's settings appear here when its optimisation finishes…" : "No results."}</td></tr>}
          </tbody>
        </table>
      </div>
      {ranking.length > 15 && <button className="link" onClick={() => setAll(!all)}>{all ? "Show top 15" : `Show all ${ranking.length}`}</button>}
      <div className="sub">
        {s.rules.ratings.map((x) => `${x.name}: profitable on ≥ ${share(x.profitable_share)} of the other stocks${x.verification_share ? ` and ≥ ${share(x.verification_share)} in the unseen months` : ""}${x.median_positive ? ", median return > 0" : ""}`).join(" · ")} · otherwise Weak.
        {" "}Rating always uses the whole window and the unseen months; the columns follow the period you pick. A stock with fewer than {s.rules.min_trades} trades counts as not profitable.
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ stock x stock matrix

function Matrix({ s, period, setup, t, onSetup, onCell }: {
  s: SectorStudy; period: SectorPeriod; setup: Orb2Setup; t: (s: string) => string;
  onSetup: (k: Orb2Setup) => void; onCell: (primary: string, symbol: string, setup: Orb2Setup) => void;
}) {
  const primaries = s.symbols.filter((p) => s.results[p]);
  const avail = SETUPS.filter((k) => primaries.some((p) => s.results[p]?.validation?.[k]));
  const cell = (p: string, sym: string): SectorMoney | undefined => s.results[p]?.validation?.[setup]?.[sym]?.[period];
  const maxAbs = Math.max(0.5, ...primaries.flatMap((p) => s.symbols.map((x) => Math.abs(cell(p, x)?.roi_pct ?? 0))));
  const bg = (v: number | null | undefined, thin: boolean) => {
    if (v === null || v === undefined || thin) return undefined;
    const a = Math.round(Math.min(1, Math.abs(v) / maxAbs) * 45 + 6);
    return `color-mix(in srgb, var(${v >= 0 ? "--up" : "--down"}) ${a}%, transparent)`;
  };
  return (
    <div className="card">
      <h2>
        Every stock&apos;s settings on every stock · return %
        <span className="right">
          {avail.length > 1 && <div className="seg">{avail.map((k) => <button key={k} className={setup === k ? "on" : ""} onClick={() => onSetup(k)}>{SETUP_LABEL[k]}</button>)}</div>}
        </span>
      </h2>
      {!primaries.length ? <div className="sub">No stock finished yet.</div> : (
        <div className="table-wrap">
          <table className="mx">
            <thead>
              <tr><th>Tuned on ↓ · tested on →</th>{s.symbols.map((x) => <th key={x} className="num">{t(x)}</th>)}<th className="num">Profitable</th></tr>
            </thead>
            <tbody>
              {primaries.map((p) => {
                let wins = 0;
                return (
                  <tr key={p}>
                    <td className="ticker">{t(p)}</td>
                    {s.symbols.map((x) => {
                      const c = cell(p, x);
                      const err = s.results[p]?.validation?.[setup]?.[x]?.error;
                      const thin = !!c && (c.trades || 0) < s.rules.min_trades;
                      if (x !== p && c && !thin && (c.roi_pct || 0) > 0) wins++;
                      const diag = x === p;
                      const tip = err ? err : !c ? "no result" :
                        `${t(p)} settings on ${t(x)}${diag ? (period === "verification" ? " (own unseen months)" : period === "optimisation" ? " (in-sample)" : " (own stock)") : ""}: ${c.trades} trades, win ${num(c.win_rate)}%, return ${pctTxt(c.roi_pct)}, PF ${pf(c.profit_factor)}, max DD ${num(c.max_dd_pct)}%, net ₹${int(c.net_profit)}${thin ? ` · fewer than ${s.rules.min_trades} trades` : ""}. Click for every trade.`;
                      return (
                        <td key={x} className={`num cell ${diag ? "diag" : ""} ${thin ? "thin" : ""}`} style={{ background: bg(c?.roi_pct, thin) }}
                          title={tip} onClick={() => onCell(p, x, setup)}>
                          {err ? "err" : !c ? "–" : c.trades ? pctTxt(c.roi_pct, 1) : "0 trades"}
                          {c && c.trades ? <div className="mx-sub">{c.trades} tr</div> : null}
                        </td>
                      );
                    })}
                    <td className="num">{wins}/{s.symbols.length - 1}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <div className="sub">
        Rows: the stock the settings were tuned on. Columns: the stock they were run on, unchanged. The outlined diagonal is the stock&apos;s own result
        ({period === "verification" ? "its unseen months: out-of-sample in time only" : period === "optimisation" ? "in-sample" : "its tuning months are in-sample"}). Green = profit, red = loss after costs, stronger = bigger;
        grey italics = fewer than {s.rules.min_trades} trades. Click a cell to see every trade.
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ one configuration across the sector

function Experiment({ s, pick, row, period, t, onDetail, onOpenReport }: {
  s: SectorStudy; pick: Pick; row: SectorRankRow | null; period: SectorPeriod; t: (s: string) => string;
  onDetail: (symbol: string) => void; onOpenReport: (studyId: number, symbol: string) => void;
}) {
  const res = s.results[pick.primary];
  const params = s.primaries[pick.primary]?.parameters;
  const parts: [string, [string, string][] | null | undefined][] =
    pick.setup === "combined" ? [["breakout", params?.breakout], ["reversal", params?.reversal]] : [[pick.setup, params?.[pick.setup]]];
  const ps = row?.[period];
  const order = [pick.primary, ...s.symbols.filter((x) => x !== pick.primary)];
  return (
    <div className="card">
      <h2>
        {t(pick.primary)}{pick.setup === "orb" ? "'s" : ` · ${SETUP_LABEL[pick.setup]}`} settings across {s.sector}
        <span className="right row">
          {row && <span className={`pill ${RATING_TONE[row.rating]}`}>{row.rating} · #{row.rank}</span>}
          <button className="link" onClick={() => onOpenReport(s.id, pick.primary)}>Full optimisation report of {t(pick.primary)}</button>
        </span>
      </h2>
      {ps && (
        <div className="kpis">
          <div className="kpi"><div className="l">Profitable on</div><div className="v">{ps.profitable}/{row!.validation_stocks}</div><div className="s">other stocks · {PERIOD_LABEL[period].toLowerCase()}</div></div>
          <div className="kpi"><div className="l">Median return</div><div className={`v ${toneOf(ps.median_roi_pct)}`}>{pctTxt(ps.median_roi_pct)}</div><div className="s">spread {ps.roi_std_pct !== null ? `${num(ps.roi_std_pct)}%` : "–"}</div></div>
          <div className="kpi"><div className="l">Avg win rate</div><div className="v">{ps.avg_win_rate !== null ? `${num(ps.avg_win_rate)}%` : "–"}</div><div className="s">avg PF {pf(ps.avg_profit_factor)}</div></div>
          <div className="kpi"><div className="l">Worst drawdown</div><div className="v">{ps.worst_dd_pct !== null ? `${num(ps.worst_dd_pct)}%` : "–"}</div><div className="s">median return / DD {num(ps.median_ret_dd)}</div></div>
          <div className="kpi"><div className="l">Net (other stocks)</div><div className={`v ${toneOf(ps.total_net_profit)}`}>₹{int(ps.total_net_profit)}</div><div className="s">{int(ps.avg_trades)} trades per stock</div></div>
          <div className="kpi"><div className="l">In-sample on {t(pick.primary)}</div><div className={`v ${toneOf(row?.in_sample?.roi_pct)}`}>{row?.in_sample?.trades ? pctTxt(row.in_sample.roi_pct) : "–"}</div>
            <div className="s">own unseen months {row?.own_verification?.trades ? pctTxt(row.own_verification.roi_pct) : "–"}</div></div>
        </div>
      )}

      {parts.map(([k, rules]) => (
        <div key={k} style={{ marginBottom: 10 }}>
          <div className="sub" style={{ marginTop: 0 }}><b>{SETUP_LABEL[k as Orb2Setup] ?? k} rules</b> (frozen, identical on every stock)</div>
          {rules && rules.length ? (
            <div className="table-wrap">
              <table><tbody>{rules.map(([a, b]) => <tr key={a}><td style={{ width: 240 }}>{a}</td><td>{b}</td></tr>)}</tbody></table>
            </div>
          ) : <div className="sub">{res?.configs?.[k] ? "Rules not available." : `No settings were found for ${t(pick.primary)} (no configuration met the minimum trades).`}</div>}
        </div>
      ))}

      <div className="table-wrap">
        <table>
          <thead>
            <tr><th>Tested on</th>
              {PERIODS.map((p) => <th key={p} className="num">{PERIOD_LABEL[p]}</th>)}
              <th className="num">Trades</th><th className="num">Win %</th><th className="num">PF</th><th className="num">Avg / trade</th>
              <th className="num">Max DD</th><th className="num">Return / DD</th><th className="num">Net ₹</th><th /></tr>
          </thead>
          <tbody>
            {order.map((x) => {
              const v = res?.validation?.[pick.setup]?.[x];
              const m = v?.[period];
              const thin = !!m && (m.trades || 0) < s.rules.min_trades;
              return (
                <tr key={x}>
                  <td><span className="ticker">{t(x)}</span>{x === pick.primary && <span className="pill" style={{ marginLeft: 6 }}>tuned on</span>}</td>
                  {PERIODS.map((p) => {
                    const c = v?.[p];
                    return <td key={p} className={`num ${toneOf(c?.roi_pct)} ${p === period ? "" : "muted"}`}>{c?.trades ? pctTxt(c.roi_pct) : c ? "0 tr" : "–"}</td>;
                  })}
                  <td className={`num ${thin ? "muted" : ""}`}>{v?.error ? <span className="err-text" title={v.error}>error</span> : int(m?.trades)}</td>
                  <td className="num">{m?.trades ? num(m.win_rate) : "–"}</td>
                  <td className="num">{m?.trades ? pf(m.profit_factor) : "–"}</td>
                  <td className={`num ${toneOf(m?.avg_ret_pct)}`}>{m?.trades ? pctTxt(m.avg_ret_pct, 3) : "–"}</td>
                  <td className="num">{m?.trades ? `${num(m.max_dd_pct)}%` : "–"}</td>
                  <td className={`num ${toneOf(m?.ret_dd)}`}>{m?.trades ? num(m.ret_dd) : "–"}</td>
                  <td className={`num ${toneOf(m?.net_profit)}`}>{m?.trades ? `₹${int(m.net_profit)}` : "–"}</td>
                  <td><button className="link" onClick={() => onDetail(x)}>Trades</button></td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <div className="sub">Return = sum of per-trade returns after costs on ₹{int(s.costs?.capital)} per trade. The highlighted columns follow the period picked above.</div>
    </div>
  );
}
