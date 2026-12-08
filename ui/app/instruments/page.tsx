"use client";

import { useEffect, useMemo, useState } from "react";
import { api, post, usePoll, type Category, type Instrument, type InstrumentSummary } from "@/lib/api";
import { duration, int, ymdhm } from "@/lib/format";
import { useToast } from "@/components/Toast";
import { useStatus } from "@/components/StatusProvider";

const CATEGORY_LABEL: Record<Category, string> = {
  equity: "Equity",
  sme: "SME",
  etf: "ETF",
  index: "Index",
  other: "Bonds & other",
};
const PAGE_SIZE = 100;
// A new stock needs ~9 history requests (5y daily + 1y 1-minute); Fyers Standard allows 50/min.
const SEC_PER_NEW_STOCK = 12;

type Pending = Map<string, "add" | "remove">;

export default function InstrumentsPage() {
  const toast = useToast();
  const { reload: reloadStatus } = useStatus();
  const [cats, setCats] = useState<Category[]>(["equity"]);
  const [query, setQuery] = useState("");
  const [q, setQ] = useState("");
  const [subscribed, setSubscribed] = useState<"all" | "yes" | "no">("all");
  const [page, setPage] = useState(0);
  const [pending, setPending] = useState<Pending>(new Map());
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
    const p = new URLSearchParams({ q, category: cats.join(","), subscribed, limit: String(PAGE_SIZE), offset: String(page * PAGE_SIZE) });
    return `/api/instruments?${p}`;
  }, [q, cats, subscribed, page]);
  const list = usePoll<{ total: number; rows: Instrument[] }>(listPath, 5000);

  const rows = list.data?.rows ?? [];
  const total = list.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  const isChecked = (r: Instrument) => {
    const p = pending.get(r.symbol);
    return p === "add" ? true : p === "remove" ? false : r.subscribed;
  };

  function toggle(r: Instrument, next: boolean) {
    setPending((prev) => {
      const m = new Map(prev);
      if (next === r.subscribed) m.delete(r.symbol);
      else m.set(r.symbol, next ? "add" : "remove");
      return m;
    });
  }

  const pageAllChecked = rows.length > 0 && rows.every(isChecked);
  function togglePage() {
    const next = !pageAllChecked;
    rows.forEach((r) => toggle(r, next));
  }

  async function selectAllMatching() {
    if (total > 300 && !confirm(`Select all ${int(total)} matching instruments? Backfilling them takes about ${duration(total * SEC_PER_NEW_STOCK)}.`)) return;
    try {
      const { symbols } = await post<{ symbols: { symbol: string; subscribed: boolean }[] }>("/api/instruments/match", { q, category: cats });
      const fresh = symbols.filter((s) => !s.subscribed).length;
      setPending((prev) => {
        const m = new Map(prev);
        symbols.forEach(({ symbol, subscribed }) => {
          if (subscribed) m.delete(symbol); // keep (cancels a pending removal)
          else m.set(symbol, "add");
        });
        return m;
      });
      toast(`${int(fresh)} new instruments selected (${int(symbols.length - fresh)} already subscribed). Review, then Apply.`);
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
      toast(
        `Subscribed ${res.added.length}, unsubscribed ${res.removed}.` +
          (res.added.length ? " Historical download started; live data follows automatically." : "") +
          (res.unknown.length ? ` Unknown: ${res.unknown.slice(0, 3).join(", ")}` : ""),
      );
      list.reload();
      summary.reload();
      reloadStatus();
    } catch (e) {
      toast((e as Error).message, "err");
    } finally {
      setBusy(false);
    }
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
                {int(sum.total)} NSE instruments from the Fyers symbol master · <b>{int(subscribedTotal)} subscribed</b> · synced{" "}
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
            value={subscribed}
            onChange={(e) => {
              setSubscribed(e.target.value as typeof subscribed);
              setPage(0);
            }}
          >
            <option value="all">All</option>
            <option value="yes">Subscribed</option>
            <option value="no">Not subscribed</option>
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
                const checked = isChecked(r);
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
                      {p === "add" ? (
                        <span className="pill add">will subscribe</span>
                      ) : p === "remove" ? (
                        <span className="pill fail">will unsubscribe</span>
                      ) : r.subscribed ? (
                        <span className={`pill ${r.backfill_status ?? ""}`}>
                          {r.backfill_status === "done" ? "subscribed" : `subscribed · ${r.backfill_status}`}
                        </span>
                      ) : null}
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

      {pending.size > 0 && (
        <div className="applybar">
          <span>
            {adds.length > 0 && <b>+{int(adds.length)} to subscribe</b>}
            {adds.length > 0 && removes.length > 0 && " · "}
            {removes.length > 0 && <b>−{int(removes.length)} to unsubscribe</b>}
            {adds.length > 0 && <span className="muted"> · history download ≈ {duration(adds.length * SEC_PER_NEW_STOCK)}</span>}
          </span>
          <button onClick={() => setPending(new Map())} disabled={busy}>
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
