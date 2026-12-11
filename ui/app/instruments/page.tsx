"use client";

import { useEffect, useMemo, useState } from "react";
import {
  api,
  HISTORY_LABEL,
  post,
  usePoll,
  type BackfillScope,
  type BackfillStatus,
  type Category,
  type Instrument,
  type InstrumentSummary,
  type Subscription,
} from "@/lib/api";
import { duration, int, ymd, ymdhm } from "@/lib/format";
import { useToast } from "@/components/Toast";
import { useStatus } from "@/components/StatusProvider";

const CATEGORY_LABEL: Record<Category, string> = {
  equity: "Equity",
  sme: "SME",
  etf: "ETF",
  index: "Index",
  commodity: "Commodity (MCX)",
  other: "Bonds & other",
};
const PAGE_SIZE = 100;
// A new stock needs 4 history requests (365 days of 1-minute, 100 days per request) at 1.3 s each.
const SEC_PER_NEW_STOCK = 6;

type Pending = Map<string, "add" | "remove">;
/** What we know about a stock picked in the top table, so the Selected table can show it before Apply. */
type Info = { symbol: string; ticker: string; name: string; category: Category | null };

/** A row from POST /api/instruments/match ("select all matching" / one-click index selection). */
type Matched = { symbol: string; subscribed: boolean; ticker: string; name: string; category: Category };
const withInfo = (s: Matched) => ({ symbol: s.symbol, subscribed: s.subscribed, info: { symbol: s.symbol, ticker: s.ticker, name: s.name, category: s.category } });

/** "NSE:RELIANCE-EQ" -> "RELIANCE" (for stocks added via "select all matching", whose details we don't hold). */
const tickerOf = (symbol: string) => symbol.replace(/^[^:]*:/, "").replace(/-[A-Z0-9]+$/, "");

export default function InstrumentsPage() {
  const toast = useToast();
  const { status, reload: reloadStatus } = useStatus();
  const [cats, setCats] = useState<Category[]>(["equity", "commodity"]);   // commodities: only gold / silver rows
  const [query, setQuery] = useState("");
  const [q, setQ] = useState("");
  const [subscribed, setSubscribed] = useState<"all" | "yes" | "no">("no");
  const [index, setIndex] = useState(""); // "" = any stock, else an index name ("NIFTY 50")
  const [page, setPage] = useState(0);
  const [pending, setPending] = useState<Pending>(new Map());
  const [addInfo, setAddInfo] = useState<Map<string, Info>>(new Map());
  const [busy, setBusy] = useState(false);

  // debounce the search box
  useEffect(() => {
    const t = setTimeout(() => {
      setQ(query.trim());
      setPage(0);
    }, 250);
    return () => clearTimeout(t);
  }, [query]);

  const summary = usePoll<InstrumentSummary>("/api/instruments/summary", 5000);
  const listPath = useMemo(() => {
    const p = new URLSearchParams({ q, category: cats.join(","), subscribed, index, limit: String(PAGE_SIZE), offset: String(page * PAGE_SIZE) });
    return `/api/instruments?${p}`;
  }, [q, cats, subscribed, index, page]);
  const indices = usePoll<{ rows: { name: string; total: number; subscribed: number }[] }>("/api/instruments/indices", 30000);
  const list = usePoll<{ total: number; rows: Instrument[] }>(listPath, 5000);
  const subs = usePoll<{ rows: Subscription[] }>("/api/subscriptions", 5000);

  const rows = list.data?.rows ?? [];
  const total = list.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  // ---------------------------------------------------------------- pending changes (shared by both tables)

  const isChecked = (symbol: string, isSubscribed: boolean) => {
    const p = pending.get(symbol);
    return p === "add" ? true : p === "remove" ? false : isSubscribed;
  };

  function setMany(items: { symbol: string; subscribed: boolean; info?: Info }[], next: boolean) {
    setPending((prev) => {
      const m = new Map(prev);
      for (const it of items) {
        if (next === it.subscribed) m.delete(it.symbol);
        else m.set(it.symbol, next ? "add" : "remove");
      }
      return m;
    });
    if (next) {
      setAddInfo((prev) => {
        const m = new Map(prev);
        for (const it of items) if (it.info && !it.subscribed) m.set(it.symbol, it.info);
        return m;
      });
    }
  }

  const infoOf = (r: Instrument): Info => ({ symbol: r.symbol, ticker: r.ticker, name: r.name, category: r.category });
  const toggle = (r: Instrument, next: boolean) => setMany([{ symbol: r.symbol, subscribed: r.subscribed, info: infoOf(r) }], next);

  const pageAllChecked = rows.length > 0 && rows.every((r) => isChecked(r.symbol, r.subscribed));
  function togglePage() {
    setMany(rows.map((r) => ({ symbol: r.symbol, subscribed: r.subscribed, info: infoOf(r) })), !pageAllChecked);
  }

  async function selectAllMatching() {
    if (total > 300 && !confirm(`Select all ${int(total)} matching instruments?`)) return;
    try {
      const { symbols } = await post<{ symbols: Matched[] }>("/api/instruments/match", { q, category: cats, index });
      const fresh = symbols.filter((s) => !s.subscribed).length;
      setMany(symbols.map(withInfo), true);
      toast(`${int(fresh)} new instruments selected (${int(symbols.length - fresh)} already subscribed). Review, then Apply.`);
    } catch (e) {
      toast((e as Error).message, "err");
    }
  }

  /** One click: tick every member of an index (e.g. NIFTY 50) and show that index in the table. */
  async function selectIndex(name: string) {
    try {
      const { symbols } = await post<{ symbols: Matched[] }>("/api/instruments/match", { q: "", category: [], index: name });
      const fresh = symbols.filter((s) => !isChecked(s.symbol, s.subscribed)).length;
      setMany(symbols.map(withInfo), true);
      setIndex(name);
      setCats(["equity"]); // index members are regular equities
      setQuery("");
      setSubscribed("all");
      setPage(0);
      toast(fresh ? `${int(fresh)} ${name} stocks ticked. Press Apply to add them, then Download history.` : `All ${name} stocks are already selected.`);
    } catch (e) {
      toast((e as Error).message, "err");
    }
  }

  const adds = [...pending].filter(([, v]) => v === "add").map(([k]) => k);
  const removes = [...pending].filter(([, v]) => v === "remove").map(([k]) => k);

  async function apply() {
    setBusy(true);
    try {
      const res = await post<{ added: string[]; removed: number; unknown: string[] }>("/api/subscriptions", { add: adds, remove: removes });
      setPending(new Map());
      setAddInfo(new Map());
      toast(
        `Subscribed ${res.added.length}, unsubscribed ${res.removed}.` +
          (res.added.length ? " Click Download to fetch their history; live data follows automatically." : "") +
          (res.unknown.length ? ` Unknown: ${res.unknown.slice(0, 3).join(", ")}` : ""),
      );
      list.reload();
      subs.reload();
      summary.reload();
      reloadStatus();
    } catch (e) {
      toast((e as Error).message, "err");
    } finally {
      setBusy(false);
    }
  }

  // ---------------------------------------------------------------- history downloads

  async function download(symbols: string[] | null, scope: BackfillScope, label: string) {
    try {
      const { queued } = await post<{ queued: number }>("/api/subscriptions/backfill", symbols ? { symbols, scope } : { scope });
      toast(queued ? `${label}: ${int(queued)} queued for download` : `${label}: nothing to download`);
      subs.reload();
      reloadStatus();
    } catch (e) {
      toast((e as Error).message, "err");
    }
  }

  const qc = status?.worker?.queue;
  const notDownloaded = (qc?.none ?? 0) + (qc?.error ?? 0);
  const downloading = (qc?.pending ?? 0) + (qc?.running ?? 0);
  const current = status?.worker?.current;

  function downloadMissing() {
    if (!notDownloaded) return;
    if (!confirm(`Download history for ${int(notDownloaded)} stocks? This takes about ${duration(notDownloaded * SEC_PER_NEW_STOCK)} (Fyers rate limit).`)) return;
    download(null, "missing", "Download history");
  }

  async function syncMaster() {
    await api("/api/instruments/sync", { method: "POST" });
    toast("Symbol master refresh queued");
  }

  const sum = summary.data;
  const subscribedTotal = sum ? Object.values(sum.by_category).reduce((a, c) => a + c.subscribed, 0) : 0;

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Select stocks</h1>
          <p>
            {sum ? (
              <>
                {int(sum.total)} NSE instruments from the Fyers symbol master · <b>{int(subscribedTotal)} selected</b> · synced{" "}
                {ymdhm(sum.last_sync)}
              </>
            ) : (
              "Loading…"
            )}
          </p>
        </div>
        <div className="actions">
          <button onClick={syncMaster}>Refresh symbol list</button>
        </div>
      </div>

      <div className="card">
        <h2>
          {subscribed === "no" ? "Available stocks" : subscribed === "yes" ? "Selected stocks (search)" : "All stocks"}
          <span className="right muted">Tick stocks to add them to the Selected list, then Apply</span>
        </h2>
        {!!indices.data?.rows.length && (
          <div className="row" style={{ marginBottom: 10, flexWrap: "wrap" }}>
            <span className="muted" style={{ fontSize: 13 }}>Quick select:</span>
            {indices.data.rows.map((ix) => (
              <button key={ix.name} className="small" onClick={() => selectIndex(ix.name)}
                title={`Tick all ${ix.total} ${ix.name} stocks (${ix.subscribed} already selected), then press Apply`}>
                {ix.name} <span className="muted">({ix.subscribed ? `${ix.subscribed}/${ix.total} selected` : ix.total})</span>
              </button>
            ))}
          </div>
        )}
        <div className="row" style={{ marginBottom: 12 }}>
          <div className="chips">
            {(Object.keys(CATEGORY_LABEL) as Category[]).map((c) => (
              <button
                key={c}
                className={`chip ${cats.includes(c) ? "on" : ""}`}
                onClick={() => {
                  setCats((prev) => (prev.includes(c) ? prev.filter((x) => x !== c) : [...prev, c]));
                  setPage(0);
                }}
              >
                {CATEGORY_LABEL[c]}
                <span className="n">
                  {sum ? `${int(sum.by_category[c].total)}${sum.by_category[c].subscribed ? ` · ${sum.by_category[c].subscribed}✓` : ""}` : ""}
                </span>
              </button>
            ))}
          </div>
          <span className="spacer" />
          <input
            type="search"
            placeholder="Search ticker, name or symbol…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            style={{ width: 280 }}
            autoFocus
          />
          <select
            value={index}
            onChange={(e) => {
              setIndex(e.target.value);
              setPage(0);
            }}
            title="Show only the stocks of an index"
          >
            <option value="">Any stock</option>
            {(indices.data?.rows || []).map((ix) => (
              <option key={ix.name} value={ix.name}>
                {ix.name} ({ix.total})
              </option>
            ))}
          </select>
          <select
            value={subscribed}
            onChange={(e) => {
              setSubscribed(e.target.value as typeof subscribed);
              setPage(0);
            }}
          >
            <option value="no">Not selected</option>
            <option value="yes">Selected</option>
            <option value="all">All</option>
          </select>
        </div>

        <div className="row muted" style={{ marginBottom: 6, fontSize: 13 }}>
          {list.error ? <span className="err-text">{list.error}</span> : <span>{int(total)} matching</span>}
          {total > 0 && (
            <button className="link" onClick={selectAllMatching}>
              Select all {int(total)} matching
            </button>
          )}
        </div>

        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th style={{ width: 32 }}>
                  <input type="checkbox" checked={pageAllChecked} onChange={togglePage} title="Select this page" />
                </th>
                <th>Ticker</th>
                <th>Name</th>
                <th>Series</th>
                <th>Category</th>
                <th>ISIN</th>
                <th className="num">Lot</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const checked = isChecked(r.symbol, r.subscribed);
                const p = pending.get(r.symbol);
                return (
                  <tr key={r.symbol} className={checked ? "checked" : ""} onClick={() => toggle(r, !checked)} style={{ cursor: "pointer" }}>
                    <td onClick={(e) => e.stopPropagation()}>
                      <input type="checkbox" checked={checked} onChange={(e) => toggle(r, e.target.checked)} aria-label={`Select ${r.ticker}`} />
                    </td>
                    <td className="ticker">{r.ticker}</td>
                    <td className="name" title={r.name}>
                      {r.name}
                    </td>
                    <td className="muted">{r.series}</td>
                    <td className="muted">{CATEGORY_LABEL[r.category]}</td>
                    <td className="muted">{r.isin ?? "–"}</td>
                    <td className="num muted">{r.lot_size ?? "–"}</td>
                    <td>
                      <StatusPill p={p} subscribed={r.subscribed} />
                    </td>
                  </tr>
                );
              })}
              {!rows.length && (
                <tr>
                  <td colSpan={8} className="empty">
                    {list.data ? "No instruments match." : "Loading…"}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>

        <div className="pager">
          <span>
            Page {page + 1} of {pages}
          </span>
          <button disabled={page === 0} onClick={() => setPage((p) => p - 1)}>
            ‹ Prev
          </button>
          <button disabled={page + 1 >= pages} onClick={() => setPage((p) => p + 1)}>
            Next ›
          </button>
        </div>
      </div>

      <SelectedTable
        subs={subs.data?.rows}
        error={subs.error}
        pending={pending}
        addInfo={addInfo}
        isChecked={isChecked}
        setMany={setMany}
        notDownloaded={notDownloaded}
        downloading={downloading}
        progress={
          downloading > 0
            ? `Downloading history: ${int(downloading)} left` +
              (current?.kind === "backfill" && current.target ? ` · now ${current.target}` : "") +
              (status?.worker?.eta_sec ? ` · ~${duration(status.worker.eta_sec)} remaining` : "")
            : null
        }
        onDownload={download}
        onDownloadMissing={downloadMissing}
      />

      {pending.size > 0 && (
        <div className="applybar">
          <span>
            {adds.length > 0 && <b>+{int(adds.length)} to subscribe</b>}
            {adds.length > 0 && removes.length > 0 && " · "}
            {removes.length > 0 && <b>−{int(removes.length)} to unsubscribe</b>}
            {adds.length > 0 && <span className="muted"> · history is downloaded only when you click Download</span>}
          </span>
          <button
            onClick={() => {
              setPending(new Map());
              setAddInfo(new Map());
            }}
            disabled={busy}
          >
            Discard
          </button>
          <button className="primary" onClick={apply} disabled={busy}>
            {busy ? "Applying…" : "Apply"}
          </button>
        </div>
      )}
    </>
  );
}

// ------------------------------------------------------------------ selected stocks table

type SelRow = {
  symbol: string;
  ticker: string;
  name: string;
  category: Category | null;
  subscribed: boolean;
  backfill_status: BackfillStatus | null;
  backfill_message: string | null;
  backfilled_at: string | null;
  series: Subscription["series"];
};

function SelectedTable(props: {
  subs: Subscription[] | undefined;
  error: string | undefined;
  pending: Pending;
  addInfo: Map<string, Info>;
  isChecked: (symbol: string, subscribed: boolean) => boolean;
  setMany: (items: { symbol: string; subscribed: boolean }[], next: boolean) => void;
  notDownloaded: number;
  downloading: number;
  progress: string | null;
  onDownload: (symbols: string[] | null, scope: BackfillScope, label: string) => void;
  onDownloadMissing: () => void;
}) {
  const { subs, pending, addInfo, isChecked, setMany } = props;
  const [filter, setFilter] = useState("");
  const [page, setPage] = useState(0);

  // Subscribed stocks plus stocks ticked above but not applied yet (shown first).
  const all = useMemo<SelRow[]>(() => {
    const have = new Set((subs ?? []).map((s) => s.symbol));
    const pendingAdds: SelRow[] = [...pending]
      .filter(([sym, v]) => v === "add" && !have.has(sym))
      .map(([sym]) => {
        const info = addInfo.get(sym);
        return {
          symbol: sym,
          ticker: info?.ticker ?? tickerOf(sym),
          name: info?.name ?? sym,
          category: info?.category ?? null,
          subscribed: false,
          backfill_status: null,
          backfill_message: null,
          backfilled_at: null,
          series: [],
        };
      })
      .sort((a, b) => a.ticker.localeCompare(b.ticker));
    const current: SelRow[] = (subs ?? []).map((s) => ({ ...s, subscribed: true }));
    return [...pendingAdds, ...current];
  }, [subs, pending, addInfo]);

  const rows = useMemo(() => {
    const f = filter.trim().toUpperCase();
    return f ? all.filter((r) => r.ticker.toUpperCase().includes(f) || r.name.toUpperCase().includes(f) || r.symbol.includes(f)) : all;
  }, [all, filter]);

  const pages = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
  const pg = Math.min(page, pages - 1);
  const view = rows.slice(pg * PAGE_SIZE, (pg + 1) * PAGE_SIZE);
  const subscribedCount = subs?.length ?? 0;

  const pageAllChecked = view.length > 0 && view.every((r) => isChecked(r.symbol, r.subscribed));
  const allMarkedForRemoval = subscribedCount > 0 && (subs ?? []).every((s) => pending.get(s.symbol) === "remove");

  function unsubscribeAll() {
    // mark every subscribed stock for removal and cancel stocks ticked but not applied yet
    setMany(all.map((r) => ({ symbol: r.symbol, subscribed: r.subscribed })), false);
  }

  return (
    <div className="card">
      <h2>
        Selected stocks · {int(subscribedCount)}
        <span className="right row">
          <input
            type="search"
            placeholder="Filter selected…"
            value={filter}
            onChange={(e) => {
              setFilter(e.target.value);
              setPage(0);
            }}
            style={{ width: 180 }}
          />
          <button className="primary" disabled={!props.notDownloaded} onClick={props.onDownloadMissing} title="Download history for every selected stock that has none yet">
            Download history{props.notDownloaded ? ` (${int(props.notDownloaded)})` : ""}
          </button>
          <button className="danger" disabled={!all.length || allMarkedForRemoval} onClick={unsubscribeAll} title="Mark every selected stock for removal (then Apply)">
            Unsubscribe all
          </button>
        </span>
      </h2>

      {(props.progress || props.notDownloaded > 0) && (
        <div className="note" style={{ marginBottom: 10 }}>
          {props.progress ?? (
            <>
              {int(props.notDownloaded)} selected stock{props.notDownloaded === 1 ? " has" : "s have"} no history yet. Selecting a stock only adds it to
              the dashboard and the live stream; history is downloaded when you click <b>Download</b>.
            </>
          )}
        </div>
      )}

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th style={{ width: 32 }}>
                <input
                  type="checkbox"
                  checked={pageAllChecked}
                  onChange={() => setMany(view.map((r) => ({ symbol: r.symbol, subscribed: r.subscribed })), !pageAllChecked)}
                  title="Keep / remove this page"
                />
              </th>
              <th>Ticker</th>
              <th>Name</th>
              <th>Category</th>
              <th>Status</th>
              <th>History</th>
              <th className="num">Daily candles</th>
              <th className="num">1-min candles</th>
            </tr>
          </thead>
          <tbody>
            {view.map((r) => {
              const checked = isChecked(r.symbol, r.subscribed);
              const p = pending.get(r.symbol);
              const d = r.series.find((s) => s.resolution === "D");
              const m1 = r.series.find((s) => s.resolution === "1");
              const toggleRow = (next: boolean) => setMany([{ symbol: r.symbol, subscribed: r.subscribed }], next);
              return (
                <tr key={r.symbol} className={checked ? "checked" : ""} onClick={() => toggleRow(!checked)} style={{ cursor: "pointer" }}>
                  <td onClick={(e) => e.stopPropagation()}>
                    <input type="checkbox" checked={checked} onChange={(e) => toggleRow(e.target.checked)} aria-label={`Keep ${r.ticker}`} />
                  </td>
                  <td className="ticker">{r.ticker}</td>
                  <td className="name" title={r.name}>
                    {r.name}
                  </td>
                  <td className="muted">{r.category ? CATEGORY_LABEL[r.category] : "–"}</td>
                  <td>
                    <StatusPill p={p} subscribed={r.subscribed} />
                  </td>
                  <td onClick={(e) => e.stopPropagation()} style={{ cursor: "default" }}>
                    {r.subscribed && p !== "remove" ? (
                      <HistoryCell r={r} onDownload={(scope) => props.onDownload([r.symbol], scope, r.ticker)} />
                    ) : (
                      <span className="muted">{r.subscribed ? "–" : "after Apply"}</span>
                    )}
                  </td>
                  <td className="num muted" title={d ? `${ymd(d.first)} → ${ymd(d.last)}` : undefined}>
                    {d ? int(d.rows) : "–"}
                  </td>
                  <td className="num muted" title={m1 ? `${ymd(m1.first)} → ${ymd(m1.last)}` : undefined}>
                    {m1 ? int(m1.rows) : "–"}
                  </td>
                </tr>
              );
            })}
            {!view.length && (
              <tr>
                <td colSpan={8} className="empty">
                  {subs ? (all.length ? "No selected stocks match the filter." : "No stocks selected yet. Tick stocks in the table above, then Apply.") : (props.error ?? "Loading…")}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      {pages > 1 && (
        <div className="pager">
          <span>
            Page {pg + 1} of {pages}
          </span>
          <button disabled={pg === 0} onClick={() => setPage(pg - 1)}>
            ‹ Prev
          </button>
          <button disabled={pg + 1 >= pages} onClick={() => setPage(pg + 1)}>
            Next ›
          </button>
        </div>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ cells

function StatusPill({ p, subscribed }: { p: "add" | "remove" | undefined; subscribed: boolean }) {
  if (p === "add") return <span className="pill add">will subscribe</span>;
  if (p === "remove") return <span className="pill fail">will unsubscribe</span>;
  if (subscribed) return <span className="pill ok">selected</span>;
  return null;
}

function HistoryCell({
  r,
  onDownload,
}: {
  r: { backfill_status: BackfillStatus | null; backfilled_at: string | null; backfill_message?: string | null };
  onDownload: (scope: BackfillScope) => void;
}) {
  const st = r.backfill_status ?? "none";
  const busy = st === "pending" || st === "running";
  const title = st === "done" && r.backfilled_at ? `last download ${ymdhm(r.backfilled_at)}` : st === "error" ? (r.backfill_message ?? undefined) : undefined;
  return (
    <span className="row" style={{ gap: 6, flexWrap: "nowrap" }}>
      <span className={`pill ${st}`} title={title}>
        {HISTORY_LABEL[st]}
        {st === "done" && r.backfilled_at ? ` ${ymd(r.backfilled_at)}` : ""}
      </span>
      {!busy && (
        <button
          className="small"
          title={st === "done" ? "Fetch candles added since the last download" : "Download historical candles"}
          onClick={() => onDownload("all")}
        >
          {st === "done" ? "Update" : st === "error" ? "Retry" : "Download"}
        </button>
      )}
    </span>
  );
}
