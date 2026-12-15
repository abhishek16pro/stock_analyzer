"use client";

// One trade drawn on its day's 1-minute candles: the opening range box (high / low), entry, stop-loss, target and
// exit, plus the other trades of that day. Reversal trades also mark the breakout they reverse and the consolidation box
// whose break opened them (when known). Shown under the ORB Lab trades tables; click a row to change it.

import { useEffect, useMemo, useState } from "react";
import { api, type Orb2Session } from "@/lib/api";
import { int, num } from "@/lib/format";
import { ticks, useWidth } from "@/components/Charts";

export interface ChartTrade {
  day: string;
  side: number;               // 1 long, -1 short
  entry_time: string;         // start of the entry bar
  exit_time: string;          // end of the exit bar
  entry: number;
  stop: number | null;        // initial stop
  target: number | null;
  exit: number;
  reason: string;
  partial: boolean;
  pts: number;
  r: number;
  setup?: string | null;
  break_time?: string | null;    // reversal: the day's breakout it reverses
  kind?: string | null;          // "breakout" / "consolidation break"
  cons_time?: string | null;     // reversal: first candle of the consolidation box
  box_high?: number | null;
  box_low?: number | null;
}

/** The setup's settings (engine keys); only or_start, or_min, buf_pct, part_pct, trail_pct, trail_after_pct are used.
 *  Times may be bar indices (optimiser reports) or "HH:MM" (Backtest my settings). */
export type ChartConfig = Record<string, number | string> | null | undefined;

interface DayData {
  symbol: string; day: string; atr: number | null; prev_close: number | null;
  session?: Orb2Session; contract?: string | null;
  bars: { i: number[]; o: number[]; h: number[]; l: number[]; c: number[]; v: number[] };
}

const NSE_SESSION: Orb2Session = { name: "NSE", start: "09:15", bars: 375, square_off: "15:15", square_off_index: 360, close: "15:30" };
const cache = new Map<string, Promise<DayData>>();   // symbol|day -> candles (prev / next stays instant)

function loadDay(symbol: string, day: string) {
  const k = `${symbol}|${day}`;
  if (!cache.has(k)) {
    const p = api<DayData>(`/api/orb2/day?symbol=${encodeURIComponent(symbol)}&day=${day}`);
    p.catch(() => cache.delete(k));
    cache.set(k, p);
  }
  return cache.get(k)!;
}

const mins = (hhmm: string) => Number(hhmm.slice(0, 2)) * 60 + Number(hhmm.slice(3, 5));
const hhmm = (m: number) => `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
const n = (v: unknown) => (v === null || v === undefined || v === "" ? NaN : Number(v));
const sgn = (v: number, d = 2) => `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(d)}`;

const PAD = { l: 64, r: 128, t: 14, b: 26 };

export function TradeChart({ symbol, trade, sameDay, config, title, onPrev, onNext, position }: {
  symbol: string;
  trade: ChartTrade;
  sameDay: ChartTrade[];          // every trade of that day in the current list (the selected one included)
  config: ChartConfig;            // settings of the selected trade's setup
  title?: string;
  onPrev?: () => void;
  onNext?: () => void;
  position?: string;              // e.g. "12 / 181"
}) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [data, setData] = useState<DayData | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [hover, setHover] = useState<number | null>(null);

  useEffect(() => {
    let live = true;
    setErr(null);
    loadDay(symbol, trade.day).then((d) => live && setData(d)).catch((e) => live && setErr(String(e?.message || e)));
    return () => { live = false; };
  }, [symbol, trade.day]);

  const d = data && data.symbol === symbol && data.day === trade.day ? data : null;
  const ses = d?.session ?? NSE_SESSION;
  const open = mins(ses.start);
  const BARS = ses.bars, SQUARE_OFF = ses.square_off_index;
  const barOf = (t: string) => mins(t) - open;
  const timeOf = (i: number) => hhmm(open + i);
  const REASON: Record<string, string> = { stop: "stop-loss hit", target: "target hit", time: "time exit", eod: `closed at ${ses.square_off}`,
    reverse: "closed by the opposite reversal trade at the same close" };
  const rawStart = config?.or_start;
  const orStart = typeof rawStart === "string" && rawStart.includes(":") ? barOf(rawStart) : Math.max(0, Math.round(n(rawStart)) || 0);
  const orMin = Math.max(1, Math.round(n(config?.or_min)) || 15);
  const buf = n(config?.buf_pct) || 0;                // every distance is % of price
  const partPct = n(config?.part_pct) || 0;
  const trailPct = n(config?.trail_pct) || 0;
  const trailAfter = n(config?.trail_after_pct) || 0;
  const pctOf = (a: number, base: number) => `${((Math.abs(a) / base) * 100).toFixed(2)}%`;

  const height = 400;
  const W = Math.max(width, 360);
  const iw = W - PAD.l - PAD.r;
  const ih = height - PAD.t - PAD.b;

  const geo = useMemo(() => {
    if (!d || !d.bars.i.length) return null;
    const b = d.bars;
    let H = -Infinity, L = Infinity;
    b.i.forEach((i, k) => { if (i >= orStart && i < orStart + orMin) { H = Math.max(H, b.h[k]); L = Math.min(L, b.l[k]); } });
    const hasOR = Number.isFinite(H) && Number.isFinite(L);
    const trigUp = buf > 0 && hasOR ? H * (1 + buf / 100) : NaN;
    const trigDn = buf > 0 && hasOR ? L * (1 - buf / 100) : NaN;
    const risk = trade.stop !== null ? Math.abs(trade.entry - trade.stop) : NaN;
    const partPx = trade.partial && partPct > 0 ? trade.entry * (1 + (trade.side * partPct) / 100) : NaN;
    const vals = [...b.h, ...b.l, trade.entry, trade.exit, trade.stop, trade.target, trigUp, trigDn, partPx, trade.box_high, trade.box_low]
      .filter((v): v is number => v !== null && v !== undefined && Number.isFinite(v));
    const lo = Math.min(...vals), hi = Math.max(...vals);
    const padY = (hi - lo) * 0.04 || 1;
    const yt = ticks(lo - padY, hi + padY, 6);
    const y0 = yt[0], y1 = yt[yt.length - 1];
    const step = iw / BARS;
    const x0 = (i: number) => PAD.l + i * step;               // left edge of bar i
    const xc = (i: number) => PAD.l + (i + 0.5) * step;       // centre of bar i
    const y = (v: number) => PAD.t + ih - ((v - y0) / (y1 - y0 || 1)) * ih;
    const tickDigits = yt.length > 1 && yt[1] - yt[0] < 1 ? 2 : 0;
    // time axis: the open, then whole hours, then the latest close; thinned so labels never touch
    const cand = [0, ...Array.from({ length: 24 }, (_, h) => h * 60 - open).filter((i) => i > 0 && i < BARS), BARS];
    const xTicks: number[] = [];
    for (const i of cand) if (!xTicks.length || x0(i) - x0(xTicks[xTicks.length - 1]) >= 46) xTicks.push(i);
    return { b, H, L, hasOR, trigUp, trigDn, risk, partPx, yt, x0, xc, y, step, tickDigits, xTicks };
  }, [d, orStart, orMin, buf, partPct, trade, iw, ih, open, BARS]);

  // reversal trades: mark the breakout candle they reverse (at its close)
  const marks = useMemo(() => {
    if (!geo || trade.setup !== "reversal" || !trade.break_time) return [];
    const k = geo.b.i.indexOf(barOf(trade.break_time));
    return k < 0 ? [] : [{ i: geo.b.i[k], v: geo.b.c[k], text: "breakout", below: trade.side > 0 }];
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [geo, trade]);

  const ei = barOf(trade.entry_time);
  const xi = Math.max(ei, barOf(trade.exit_time) - 1);         // exit_time is the end of the exit bar
  const long = trade.side > 0;
  // reversal trades: the consolidation box (from its first candle to the candle before the break = the entry)
  const box = trade.setup === "reversal" && trade.cons_time && trade.box_high != null && trade.box_low != null
    ? { a: barOf(trade.cons_time), z: ei, hi: trade.box_high, lo: trade.box_low } : null;

  // right-hand price labels, nudged apart so they never overlap
  const labels = useMemo(() => {
    if (!geo) return [];
    const L: { key: string; v: number; text: string; cls: string }[] = [];
    if (geo.hasOR) {
      L.push({ key: "orh", v: geo.H, text: `ORB high ${num(geo.H)}`, cls: "tc-or" });
      L.push({ key: "orl", v: geo.L, text: `ORB low ${num(geo.L)}`, cls: "tc-or" });
    }
    if (Number.isFinite(geo.trigUp)) L.push({ key: "tu", v: geo.trigUp, text: `trigger ${num(geo.trigUp)}`, cls: "tc-trig" });
    if (Number.isFinite(geo.trigDn)) L.push({ key: "td", v: geo.trigDn, text: `trigger ${num(geo.trigDn)}`, cls: "tc-trig" });
    if (trade.target !== null) L.push({ key: "tg", v: trade.target, text: `Target ${num(trade.target)}`, cls: "tc-tgt" });
    if (trade.stop !== null) L.push({ key: "sl", v: trade.stop, text: `SL ${num(trade.stop)}`, cls: "tc-sl" });
    L.push({ key: "en", v: trade.entry, text: `Entry ${num(trade.entry)}`, cls: "tc-entry" });
    if (Number.isFinite(geo.partPx)) L.push({ key: "pt", v: geo.partPx, text: `Partial ${num(geo.partPx)}`, cls: "tc-part" });
    const placed = L.map((l) => ({ ...l, ly: geo.y(l.v) })).sort((a, b) => a.ly - b.ly);
    const gap = 13;
    for (let k = 1; k < placed.length; k++) if (placed[k].ly - placed[k - 1].ly < gap) placed[k].ly = placed[k - 1].ly + gap;
    const over = placed.length ? placed[placed.length - 1].ly - (PAD.t + ih) : 0;   // pushed off the bottom: shift up
    if (over > 0) placed.forEach((p) => { p.ly -= over; });
    return placed;
  }, [geo, trade, ih]);

  function move(e: React.PointerEvent<SVGRectElement>) {
    if (!geo) return;
    const box = (e.target as SVGRectElement).getBoundingClientRect();
    const i = Math.floor(((e.clientX - box.left) / box.width) * BARS);
    const k = geo.b.i.indexOf(Math.max(0, Math.min(BARS - 1, i)));
    setHover(k >= 0 ? k : null);
  }

  const words = useMemo(() => {
    if (!geo) return null;
    const out: string[] = [];
    if (d?.contract) out.push(`Contract traded that day: ${d.contract.replace(/^MCX:/, "")} (continuous series).`);
    if (geo.hasOR) out.push(`Opening range ${timeOf(orStart)}–${timeOf(orStart + orMin)} (${orMin} min): high ${num(geo.H)}, low ${num(geo.L)}, ${num(geo.H - geo.L)} pts wide.`);
    if (buf > 0 && Number.isFinite(geo.trigUp)) out.push(`Buffer ${buf}% beyond the range puts the breakout triggers at ${num(geo.trigUp)} / ${num(geo.trigDn)}.`);
    if (trade.setup === "reversal" && trade.break_time)
      out.push(box
        ? `Reversal of the ${trade.side < 0 ? "upside" : "downside"} breakout at ${trade.break_time}, which failed: price closed back inside the range at ${trade.cons_time}, consolidated between ${num(box.lo)} and ${num(box.hi)}, then closed ${long ? "above" : "below"} that box at ${trade.entry_time}.`
        : `Reversal of the ${trade.side < 0 ? "upside" : "downside"} breakout at ${trade.break_time}, which failed${trade.kind ? ` (${trade.kind})` : ""}.`);
    out.push(`${trade.setup ? trade.setup[0].toUpperCase() + trade.setup.slice(1) + ": " : ""}${long ? "bought (long)" : "sold short"} at ${num(trade.entry)} on the ${trade.entry_time} candle.`);
    if (trade.stop !== null) out.push(`Stop-loss ${num(trade.stop)}: ${pctOf(geo.risk, trade.entry)} ${long ? "below" : "above"} entry (${num(geo.risk)} pts = 1R).`);
    if (trade.target !== null && Number.isFinite(geo.risk) && geo.risk > 0)
      out.push(`Target ${num(trade.target)}: ${pctOf(trade.target - trade.entry, trade.entry)} from entry (${num(Math.abs(trade.target - trade.entry))} pts = ${(Math.abs(trade.target - trade.entry) / geo.risk).toFixed(1)}R).`);
    else out.push(`No target: exit by stop, trailing stop, time exit or ${ses.square_off}.`);
    if (Number.isFinite(geo.partPx)) out.push(`Part of the position was booked at ${num(geo.partPx)} (+${partPct}%).`);
    if (trailPct > 0) out.push(`Trailing stop ${trailPct}% behind the best price once +${trailAfter}% in profit, so a "stop" exit can be above the first stop.`);
    out.push(`Exit ${num(trade.exit)} at ${trade.exit_time}: ${REASON[trade.reason] ?? trade.reason}. Result ${sgn(trade.pts)} pts (${sgn(trade.r)} R).`);
    return out;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [geo, trade, orStart, orMin, buf, long, partPct, trailPct, trailAfter, d, box]);

  const others = sameDay.filter((t) => !(t.entry_time === trade.entry_time && t.entry === trade.entry && (t.setup ?? "") === (trade.setup ?? "")));
  const h = geo && hover !== null ? hover : null;

  return (
    <div className="trade-chart">
      <div className="tc-head">
        <div>
          <b>{trade.day}</b> · {title ? `${title} · ` : ""}{d?.contract ? `${d.contract.replace(/^MCX:/, "").replace(/FUT$/, "")} · ` : ""}<span className={long ? "up" : "down"}>{long ? "long" : "short"}</span> · {trade.entry_time} → {trade.exit_time}
          {" · "}<span className={trade.pts > 0 ? "up" : trade.pts < 0 ? "down" : ""}>{sgn(trade.pts)} pts ({sgn(trade.r)} R)</span>
          {others.length > 0 && <span className="muted"> · {others.length} other trade{others.length > 1 ? "s" : ""} that day (faded)</span>}
        </div>
        <div className="row">
          {position && <span className="muted">{position}</span>}
          <button className="small" disabled={!onPrev} onClick={onPrev}>‹ Prev trade</button>
          <button className="small" disabled={!onNext} onClick={onNext}>Next trade ›</button>
        </div>
      </div>
      <div className="legend" style={{ margin: "6px 0 4px", flexWrap: "wrap" }}>
        <span><i className="lg-or" />Opening range</span>
        <span><i className="lg-entry" />Entry</span>
        <span><i className="lg-sl" />Stop-loss (risk zone)</span>
        <span><i className="lg-tgt" />Target (reward zone)</span>
        <span><i className="lg-exit" />Exit</span>
        {Number.isFinite(geo?.trigUp ?? NaN) && <span><i className="lg-trig" />Breakout trigger (with buffer)</span>}
        {box && <span><i className="lg-cons" />Consolidation box</span>}
      </div>
      <div ref={ref} className="chart">
        {err ? <div className="empty">Could not load the candles for {trade.day}: {err}</div> : !geo ? <div className="empty" style={{ height }}>Loading {trade.day}…</div> : (
          <svg width={W} height={height} role="img"
            aria-label={`${trade.day}: opening range ${num(geo.H)} to ${num(geo.L)}, ${long ? "long" : "short"} entry ${num(trade.entry)}, stop ${num(trade.stop)}, target ${num(trade.target)}, exit ${num(trade.exit)}`}>
            {/* grid + axes */}
            {geo.yt.map((t) => (
              <g key={t}>
                <line x1={PAD.l} x2={PAD.l + iw} y1={geo.y(t)} y2={geo.y(t)} className="grid" />
                <text x={PAD.l - 8} y={geo.y(t)} className="tick" textAnchor="end" dominantBaseline="middle">
                  {t.toLocaleString("en-IN", { minimumFractionDigits: geo.tickDigits, maximumFractionDigits: geo.tickDigits })}
                </text>
              </g>
            ))}
            {geo.xTicks.map((i) => <text key={i} x={geo.x0(i)} y={height - 8} className="tick" textAnchor="middle">{timeOf(i)}</text>)}
            <line x1={geo.x0(SQUARE_OFF)} x2={geo.x0(SQUARE_OFF)} y1={PAD.t} y2={PAD.t + ih} className="tc-sq" />
            <text x={geo.x0(SQUARE_OFF) - 4} y={PAD.t + 10} className="tick" textAnchor="end">{ses.square_off} square-off</text>

            {/* opening range: box over its minutes, lines across the rest of the day */}
            {geo.hasOR && (
              <g>
                <rect x={geo.x0(orStart)} y={geo.y(geo.H)} width={Math.max(2, geo.x0(orStart + orMin) - geo.x0(orStart))} height={Math.max(1, geo.y(geo.L) - geo.y(geo.H))} className="tc-orbox" />
                <line x1={geo.x0(orStart + orMin)} x2={PAD.l + iw} y1={geo.y(geo.H)} y2={geo.y(geo.H)} className="tc-orline" />
                <line x1={geo.x0(orStart + orMin)} x2={PAD.l + iw} y1={geo.y(geo.L)} y2={geo.y(geo.L)} className="tc-orline" />
              </g>
            )}
            {Number.isFinite(geo.trigUp) && <line x1={geo.x0(orStart + orMin)} x2={PAD.l + iw} y1={geo.y(geo.trigUp)} y2={geo.y(geo.trigUp)} className="tc-trigline" />}
            {Number.isFinite(geo.trigDn) && <line x1={geo.x0(orStart + orMin)} x2={PAD.l + iw} y1={geo.y(geo.trigDn)} y2={geo.y(geo.trigDn)} className="tc-trigline" />}

            {/* reversal: the consolidation box whose break opened the trade */}
            {box && (
              <rect x={geo.x0(box.a)} y={geo.y(box.hi)} width={Math.max(2, geo.x0(box.z) - geo.x0(box.a))}
                height={Math.max(1, geo.y(box.lo) - geo.y(box.hi))} className="tc-consbox" />
            )}

            {/* risk / reward zones for the selected trade, from entry to exit */}
            {trade.target !== null && (
              <rect x={geo.xc(ei)} width={Math.max(2, geo.xc(xi) - geo.xc(ei))} y={geo.y(Math.max(trade.entry, trade.target))}
                height={Math.abs(geo.y(trade.entry) - geo.y(trade.target))} className="tc-reward" />
            )}
            {trade.stop !== null && (
              <rect x={geo.xc(ei)} width={Math.max(2, geo.xc(xi) - geo.xc(ei))} y={geo.y(Math.max(trade.entry, trade.stop))}
                height={Math.abs(geo.y(trade.entry) - geo.y(trade.stop))} className="tc-risk" />
            )}

            {/* candles */}
            {geo.b.i.map((i, k) => {
              const o = geo.b.o[k], c = geo.b.c[k];
              const up = c >= o;
              const bw = Math.max(1, geo.step * 0.7);
              const top = geo.y(Math.max(o, c));
              return (
                <g key={i} className={up ? "tc-up" : "tc-down"} opacity={hover !== null && h === k ? 1 : 0.9}>
                  <line x1={geo.xc(i)} x2={geo.xc(i)} y1={geo.y(geo.b.h[k])} y2={geo.y(geo.b.l[k])} />
                  <rect x={geo.xc(i) - bw / 2} y={top} width={bw} height={Math.max(1, geo.y(Math.min(o, c)) - top)} />
                </g>
              );
            })}

            {/* level lines (from entry to the right edge, so the labels connect) */}
            {trade.target !== null && <line x1={geo.xc(ei)} x2={PAD.l + iw} y1={geo.y(trade.target)} y2={geo.y(trade.target)} className="tc-tgtline" />}
            {trade.stop !== null && <line x1={geo.xc(ei)} x2={PAD.l + iw} y1={geo.y(trade.stop)} y2={geo.y(trade.stop)} className="tc-slline" />}
            <line x1={geo.xc(ei)} x2={PAD.l + iw} y1={geo.y(trade.entry)} y2={geo.y(trade.entry)} className="tc-entryline" />
            {Number.isFinite(geo.partPx) && <line x1={geo.xc(ei)} x2={geo.xc(xi)} y1={geo.y(geo.partPx)} y2={geo.y(geo.partPx)} className="tc-partline" />}

            {/* other trades that day, faded */}
            {others.map((t, k) => {
              const a = barOf(t.entry_time), z = Math.max(a, barOf(t.exit_time) - 1);
              return (
                <g key={k} opacity={0.45}>
                  <line x1={geo.xc(a)} y1={geo.y(t.entry)} x2={geo.xc(z)} y2={geo.y(t.exit)} className="tc-path" />
                  <Arrow x={geo.xc(a)} y={geo.y(t.entry)} up={t.side > 0} size={6} />
                  <circle cx={geo.xc(z)} cy={geo.y(t.exit)} r={4} className={t.pts >= 0 ? "tc-exit-win" : "tc-exit-loss"} />
                </g>
              );
            })}

            {/* reversal: the breakout it reverses */}
            {marks.map((m) => (
              <g key={m.text} className="tc-mark">
                <circle cx={geo.xc(m.i)} cy={geo.y(m.v)} r={4} />
                <text x={geo.xc(m.i)} y={geo.y(m.v) + (m.below ? 15 : -9)} textAnchor="middle">{m.text}</text>
              </g>
            ))}

            {/* the selected trade */}
            <line x1={geo.xc(ei)} y1={geo.y(trade.entry)} x2={geo.xc(xi)} y2={geo.y(trade.exit)} className="tc-path" />
            <Arrow x={geo.xc(ei)} y={geo.y(trade.entry)} up={long} size={9} />
            <circle cx={geo.xc(xi)} cy={geo.y(trade.exit)} r={6} className={trade.pts >= 0 ? "tc-exit-win" : "tc-exit-loss"} />

            {/* right-hand labels */}
            {labels.map((l) => (
              <g key={l.key}>
                <line x1={PAD.l + iw} x2={PAD.l + iw + 6} y1={geo.y(l.v)} y2={l.ly} className={`tc-lead ${l.cls}`} />
                <text x={PAD.l + iw + 9} y={l.ly} dominantBaseline="middle" className={`tc-label ${l.cls}`}>{l.text}</text>
              </g>
            ))}

            {h !== null && <line x1={geo.xc(geo.b.i[h])} x2={geo.xc(geo.b.i[h])} y1={PAD.t} y2={PAD.t + ih} className="cross" pointerEvents="none" />}
            <rect x={PAD.l} y={PAD.t} width={iw} height={ih} fill="transparent" onPointerMove={move} onPointerLeave={() => setHover(null)} />
          </svg>
        )}
        {geo && h !== null && (
          <div className="tip" style={{ left: Math.min(geo.xc(geo.b.i[h]) + 12, W - 190), top: 8 }}>
            <div className="tip-h">{trade.day} · {timeOf(geo.b.i[h])}</div>
            <div>O {num(geo.b.o[h])} · H {num(geo.b.h[h])}</div>
            <div>L {num(geo.b.l[h])} · C <b>{num(geo.b.c[h])}</b></div>
            <div className="muted">volume {int(geo.b.v[h])}</div>
          </div>
        )}
      </div>
      {words && <ul className="tc-words">{words.map((w) => <li key={w}>{w}</li>)}</ul>}
    </div>
  );
}

/** Entry marker: a triangle pointing in the trade's direction, tip on the entry price. */
function Arrow({ x, y, up, size }: { x: number; y: number; up: boolean; size: number }) {
  const s = size, d = up ? 1 : -1;
  return <path d={`M${x},${y} L${x - s * 0.8},${y + d * s * 1.4} L${x + s * 0.8},${y + d * s * 1.4} Z`} className="tc-arrow" />;
}
