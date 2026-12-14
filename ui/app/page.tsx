"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { HISTORY_LABEL, post, put, usePoll, type Subscription } from "@/lib/api";
import { duration, epochTime, hms, int, num, pct, tone, ymd } from "@/lib/format";
import { useStatus } from "@/components/StatusProvider";
import { useToast } from "@/components/Toast";

const MODES = [
  { id: "auto", label: "Auto", hint: "connect on weekdays 09:00–15:35 IST" },
  { id: "on", label: "Always on", hint: "connect now, regardless of time" },
  { id: "off", label: "Off", hint: "no realtime data" },
] as const;

export default function Dashboard() {
  const { status, reload } = useStatus();
  const toast = useToast();
  const subs = usePoll<{ rows: Subscription[] }>("/api/subscriptions", status?.stream?.connected ? 2000 : 5000);
  const [filter, setFilter] = useState("");

  const rows = useMemo(() => {
    const f = filter.trim().toUpperCase();
    const all = subs.data?.rows ?? [];
    return f ? all.filter((r) => r.ticker.includes(f) || r.name.toUpperCase().includes(f)) : all;
  }, [subs.data, filter]);

  const w = status?.worker;
  const st = status?.stream;
  const q = w?.queue;
  const doneFraction = q && q.active ? q.done / q.active : 0;

  async function act(fn: () => Promise<unknown>, ok: string) {
    try {
      await fn();
      toast(ok);
      reload();
      subs.reload();
    } catch (e) {
      toast((e as Error).message, "err");
    }
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Dashboard</h1>
          <p>Historical candles go to Postgres; realtime ticks and 1-minute candles go to Redis.</p>
        </div>
        <div className="actions">
          <Link href="/instruments">
            <button className="primary">+ Select stocks</button>
          </Link>
        </div>
      </div>

      <div className="grid">
        <div className="card">
          <h2>Subscribed stocks</h2>
          <div className="stat">{int(q?.active)}</div>
          <div className="sub">The stocks you selected; stored in the database.</div>
        </div>

        <div className="card">
          <h2>
            Historical data
            <span className="right">{w?.current ? <span className="pill running">working</span> : <span className="pill ok">idle</span>}</span>
          </h2>
          <div className="stat">
            {int(q?.done)}
            <small>/ {int(q?.active)} downloaded</small>
          </div>
          <div className="progress">
            <div style={{ width: `${Math.round(doneFraction * 100)}%` }} />
          </div>
          <div className="sub">
            {w?.current
              ? `${w.current.kind}${w.current.target ? ` · ${w.current.target}` : ""}${
                  (w.current.detail as { resolution?: string })?.resolution ? ` [${(w.current.detail as { resolution?: string }).resolution}]` : ""
                }`
              : "Idle · downloads only when you click Download"}
            {q && q.pending > 0 && ` · ${q.pending} queued · ~${duration(w?.eta_sec ?? 0)} left`}
            {q && q.error > 0 && <span className="err-text"> · {q.error} failed</span>}
            {q && q.none > 0 && (
              <>
                {" · "}
                <Link href="/instruments">{q.none} not downloaded</Link>
              </>
            )}
          </div>
        </div>

        <div className="card">
          <h2>
            Realtime stream
            <span className="right">
              {st?.connected ? <span className="pill ok">live</span> : st?.running ? <span className="pill warn">connecting</span> : <span className="pill">off</span>}
            </span>
          </h2>
          <div className="stat">
            {int(st?.ticks)}
            <small>ticks · {int(st?.symbols)} symbols</small>
          </div>
          <div className="row" style={{ marginTop: 8 }}>
            <div className="seg">
              {MODES.map((m) => (
                <button
                  key={m.id}
                  title={m.hint}
                  className={st?.mode === m.id ? "on" : ""}
                  onClick={() => act(() => put("/api/stream/mode", { mode: m.id }), `Stream mode: ${m.label}`)}
                >
                  {m.label}
                </button>
              ))}
            </div>
          </div>
          <div className="sub">
            {st?.error ? <span className="err-text">{st.error}</span> : st?.last_msg_at ? `last tick ${hms(st.last_msg_at)}` : MODES.find((m) => m.id === st?.mode)?.hint}
          </div>
        </div>

        <div className="card">
          <h2>Fyers session</h2>
          <div className="stat" style={{ fontSize: 18 }}>
            {status?.login.logged_in ? status.login.name || status.login.fy_id || "Logged in" : "Not logged in"}
          </div>
          <div className="sub">
            {status?.login.error && !status.login.logged_in ? (
              <span className="err-text">
                {status.login.error}
                {status.login.retry_at ? ` Next automatic try ${hms(status.login.retry_at)}.` : ""}
              </span>
            ) : status?.login.created_at ? `token from ${hms(status.login.created_at)} today` : "Logs in automatically with TOTP when needed"}
          </div>
          <div className="row" style={{ marginTop: 8 }}>
            <button onClick={() => act(() => post("/api/login", { force: true }), "Login queued")}>Login again</button>
          </div>
        </div>
      </div>

      <div className="card">
        <h2>
          Subscribed stocks
          <span className="right row">
            <input type="search" placeholder="Filter…" value={filter} onChange={(e) => setFilter(e.target.value)} style={{ width: 180 }} />
            <button
              disabled={!q?.done}
              title="Fetch new candles for every stock that has been downloaded before"
              onClick={() => act(() => post("/api/subscriptions/backfill", { scope: "downloaded" }), "Update queued for downloaded stocks")}
            >
              Update downloaded history
            </button>
          </span>
        </h2>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Stock</th>
                <th className="num">LTP</th>
                <th className="num">Chg %</th>
                <th className="num">Volume</th>
                <th>Last trade</th>
                <th className="num">1m candle O / H / L / C</th>
                <th>History</th>
                <th>Daily candles</th>
                <th>1-min candles</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const qt = r.quote;
                const d = r.series.find((s) => s.resolution === "D");
                const m1 = r.series.find((s) => s.resolution === "1");
                return (
                  <tr key={r.symbol}>
                    <td>
                      <div className="ticker">{r.ticker}</div>
                      <div className="name" title={r.name}>
                        {r.name}
                      </div>
                    </td>
                    <td className={`num ${tone(qt?.chp)}`}>
                      <b>{num(qt?.ltp)}</b>
                      {qt?.contract && (
                        <div className="sub" title="Live price of the futures contract this continuous series follows today">
                          {qt.contract.replace(/^MCX:/, "").replace(/FUT$/, "")}
                        </div>
                      )}
                    </td>
                    <td className={`num ${tone(qt?.chp)}`}>{pct(qt?.chp)}</td>
                    <td className="num">{int(qt?.volume)}</td>
                    <td className="muted">{epochTime(qt?.ltt)}</td>
                    <td className="num muted">{qt?.candle ? `${num(qt.candle.o)} / ${num(qt.candle.h)} / ${num(qt.candle.l)} / ${num(qt.candle.c)}` : "–"}</td>
                    <td>
                      <span className={`pill ${r.backfill_status}`} title={r.backfill_message ?? ""}>
                        {HISTORY_LABEL[r.backfill_status]}
                      </span>
                      {r.backfill_status === "error" && (
                        <div className="err-text" style={{ fontSize: 12, maxWidth: 260, whiteSpace: "normal" }}>
                          {r.backfill_message}
                        </div>
                      )}
                    </td>
                    <SeriesCell s={d} />
                    <SeriesCell s={m1} />
                    <td>
                      <button
                        className="small"
                        title={r.backfill_status === "none" ? "Download history" : "Fetch new candles since the last download"}
                        disabled={r.backfill_status === "pending" || r.backfill_status === "running"}
                        onClick={() => act(() => post("/api/subscriptions/backfill", { symbols: [r.symbol] }), `${r.ticker}: download queued`)}
                      >
                        ↻
                      </button>{" "}
                      <button
                        className="small danger"
                        title="Unsubscribe (stored candles are kept)"
                        onClick={() =>
                          confirm(`Unsubscribe ${r.ticker}? Stored candles are kept.`) &&
                          act(() => post("/api/subscriptions", { remove: [r.symbol] }), `${r.ticker} unsubscribed`)
                        }
                      >
                        ✕
                      </button>
                    </td>
                  </tr>
                );
              })}
              {!rows.length && (
                <tr>
                  <td colSpan={10} className="empty">
                    {subs.data ? (
                      <>
                        No stocks yet. <Link href="/instruments">Select stocks</Link> to start collecting.
                      </>
                    ) : (
                      subs.error ?? "Loading…"
                    )}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card">
        <h2>Recent activity</h2>
        <ul className="activity">
          {(w?.recent ?? []).map((a, i) => (
            <li key={i}>
              <span className="t">{hms(a.finished_at)}</span>
              <span className={`pill ${a.ok ? "ok" : "fail"}`}>{a.kind}</span>
              <b>{a.target}</b>
              <span className="msg" title={a.message}>
                {a.message}
              </span>
              <span className="t" style={{ marginLeft: "auto" }}>
                {a.duration_sec}s
              </span>
            </li>
          ))}
          {!w?.recent?.length && <li className="muted">Nothing yet.</li>}
        </ul>
      </div>
    </>
  );
}

function SeriesCell({ s }: { s?: Subscription["series"][number] }) {
  if (!s) return <td className="muted">–</td>;
  return (
    <td>
      {int(s.rows)} {s.verify && <span className={`pill ${s.verify}`}>{s.verify}</span>}
      <div className="name">
        {ymd(s.first)} → {ymd(s.last)}
      </div>
    </td>
  );
}
