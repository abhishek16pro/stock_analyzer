"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { int } from "@/lib/format";

// Chart colors are CSS variables (globals.css): --series-1 (blue), --neg (red), validated light + dark.

function useWidth<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const [w, setW] = useState(0);
  useEffect(() => {
    if (!ref.current) return;
    const ro = new ResizeObserver(([e]) => setW(Math.floor(e.contentRect.width)));
    ro.observe(ref.current);
    return () => ro.disconnect();
  }, []);
  return [ref, w] as const;
}

/** Clean axis ticks covering [lo, hi]. */
function ticks(lo: number, hi: number, n = 5): number[] {
  if (lo === hi) {
    lo -= 1;
    hi += 1;
  }
  const raw = (hi - lo) / n;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? raw;
  const out: number[] = [];
  const top = Math.ceil(hi / step - 1e-9) * step; // last tick at or above the max, so marks never overshoot the axis
  for (let v = Math.floor(lo / step + 1e-9) * step; v <= top + step * 0.001; v += step) out.push(Math.round(v * 1e6) / 1e6);
  return out;
}

/** ₹ amounts on an axis: full under 10,000, compact above (one style per axis). */
function axisFmt(values: number[]) {
  const big = Math.max(...values.map(Math.abs)) >= 10000;
  return (v: number) => {
    if (!big) return int(v);
    const a = Math.abs(v);
    const s = a >= 1e7 ? `${+(a / 1e7).toFixed(2)}Cr` : a >= 1e5 ? `${+(a / 1e5).toFixed(2)}L` : `${+(a / 1e3).toFixed(1)}K`;
    return (v < 0 ? "−" : "") + s;
  };
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const PAD = { l: 56, r: 64, t: 12, b: 26 };

// ------------------------------------------------------------------ equity curve

export function EquityChart({ data, height = 260, marker }: {
  data: [string, number, number, number][];   // date, day P&L, cumulative, trades
  height?: number;
  marker?: { date: string; label: string };   // e.g. the out-of-sample start
}) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const W = Math.max(width, 200);
  const iw = W - PAD.l - PAD.r;
  const ih = height - PAD.t - PAD.b;

  const geo = useMemo(() => {
    const ys = data.map((d) => d[2]);
    const yt = ticks(Math.min(0, ...ys), Math.max(0, ...ys));
    const y0 = yt[0], y1 = yt[yt.length - 1];
    const x = (i: number) => PAD.l + (data.length > 1 ? (i / (data.length - 1)) * iw : iw / 2);
    const y = (v: number) => PAD.t + ih - ((v - y0) / (y1 - y0 || 1)) * ih;
    const line = data.map((d, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(d[2]).toFixed(1)}`).join("");
    const area = data.length ? `${line}L${x(data.length - 1).toFixed(1)},${y(0)}L${x(0).toFixed(1)},${y(0)}Z` : "";
    // month ticks: first trading day of each month, thinned to fit
    const months: { i: number; label: string }[] = [];
    data.forEach((d, i) => {
      if (i === 0 || d[0].slice(0, 7) !== data[i - 1][0].slice(0, 7)) {
        const m = Number(d[0].slice(5, 7)) - 1;
        months.push({ i, label: m === 0 || i === 0 ? `${MONTHS[m]} ${d[0].slice(2, 4)}` : MONTHS[m] });
      }
    });
    const every = Math.max(1, Math.ceil(months.length / Math.max(1, Math.floor(iw / 56))));
    return { yt, x, y, line, area, months: months.filter((_, k) => k % every === 0), fmt: axisFmt(yt) };
  }, [data, iw, ih]);

  if (!data.length) return <div className="empty">No trades in this period.</div>;

  const last = data[data.length - 1];
  const mi = marker ? data.findIndex((d) => d[0] >= marker.date) : -1;

  function move(e: React.PointerEvent<SVGRectElement>) {
    const box = (e.target as SVGRectElement).getBoundingClientRect();
    const fx = (e.clientX - box.left) / box.width;
    setHover(Math.max(0, Math.min(data.length - 1, Math.round(fx * (data.length - 1)))));
  }

  const h = hover !== null ? data[hover] : null;
  return (
    <div ref={ref} className="chart">
      <svg width={W} height={height} role="img" aria-label={`Cumulative P&L, ending at ${int(last[2])} rupees`}>
        {geo.yt.map((t) => (
          <g key={t}>
            <line x1={PAD.l} x2={PAD.l + iw} y1={geo.y(t)} y2={geo.y(t)} className={t === 0 ? "axis0" : "grid"} />
            <text x={PAD.l - 8} y={geo.y(t)} className="tick" textAnchor="end" dominantBaseline="middle">{geo.fmt(t)}</text>
          </g>
        ))}
        {geo.months.map((m) => (
          <text key={m.i} x={geo.x(m.i)} y={height - 8} className="tick" textAnchor="middle">{m.label}</text>
        ))}
        {mi > 0 && (
          <g>
            <line x1={geo.x(mi)} x2={geo.x(mi)} y1={PAD.t} y2={PAD.t + ih} className="marker" />
            <text x={geo.x(mi) + 6} y={PAD.t + 10} className="tick">{marker!.label}</text>
          </g>
        )}
        <path d={geo.area} className="area" />
        <path d={geo.line} className="line" />
        <circle cx={geo.x(data.length - 1)} cy={geo.y(last[2])} r={4} className="dot" />
        <text x={geo.x(data.length - 1) + 8} y={geo.y(last[2])} className="endlabel" dominantBaseline="middle">{geo.fmt(last[2])}</text>
        {h && (
          <g pointerEvents="none">
            <line x1={geo.x(hover!)} x2={geo.x(hover!)} y1={PAD.t} y2={PAD.t + ih} className="cross" />
            <circle cx={geo.x(hover!)} cy={geo.y(h[2])} r={4} className="dot" />
          </g>
        )}
        <rect x={PAD.l} y={PAD.t} width={iw} height={ih} fill="transparent" onPointerMove={move} onPointerLeave={() => setHover(null)} />
      </svg>
      {h && (
        <div className="tip" style={{ left: Math.min(geo.x(hover!) + 12, W - 180), top: 8 }}>
          <div className="tip-h">{h[0]}</div>
          <div><b>{int(h[2])}</b> <span className="muted">cumulative</span></div>
          <div><b className={h[1] > 0 ? "up" : h[1] < 0 ? "down" : ""}>{h[1] > 0 ? "+" : ""}{int(h[1])}</b> <span className="muted">that day · {h[3]} trades</span></div>
        </div>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ signed columns (monthly P&L)

export function SignedColumns({ data, height = 200 }: { data: { key: string; value: number; sub?: string }[]; height?: number }) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const W = Math.max(width, 200);
  const pad = { ...PAD, r: 12 };
  const iw = W - pad.l - pad.r;
  const ih = height - pad.t - pad.b;
  const vals = data.map((d) => d.value);
  const yt = ticks(Math.min(0, ...vals), Math.max(0, ...vals), 4);
  const y0 = yt[0], y1 = yt[yt.length - 1];
  const y = (v: number) => pad.t + ih - ((v - y0) / (y1 - y0 || 1)) * ih;
  const fmt = axisFmt(yt);
  const band = iw / Math.max(1, data.length);
  const bw = Math.min(24, band * 0.7);

  function bar(i: number, v: number) {
    const x = pad.l + i * band + (band - bw) / 2;
    const yb = y(0), yv = y(v);
    const hgt = Math.abs(yb - yv);
    if (hgt < 0.5) return "";
    const r = Math.min(4, hgt, bw / 2);
    if (v > 0) // rounded top, square at the baseline
      return `M${x},${yb}V${yv + r}Q${x},${yv} ${x + r},${yv}H${x + bw - r}Q${x + bw},${yv} ${x + bw},${yv + r}V${yb}Z`;
    return `M${x},${yb}V${yv - r}Q${x},${yv} ${x + r},${yv}H${x + bw - r}Q${x + bw},${yv} ${x + bw},${yv - r}V${yb}Z`;
  }

  if (!data.length) return <div className="empty">No data.</div>;
  const hd = hover !== null ? data[hover] : null;
  return (
    <div ref={ref} className="chart">
      <svg width={W} height={height} role="img" aria-label="P&L per month">
        {yt.map((t) => (
          <g key={t}>
            <line x1={pad.l} x2={pad.l + iw} y1={y(t)} y2={y(t)} className={t === 0 ? "axis0" : "grid"} />
            <text x={pad.l - 8} y={y(t)} className="tick" textAnchor="end" dominantBaseline="middle">{fmt(t)}</text>
          </g>
        ))}
        {data.map((d, i) => (
          <g key={d.key} onPointerEnter={() => setHover(i)} onPointerLeave={() => setHover(null)}>
            <rect x={pad.l + i * band} y={pad.t} width={band} height={ih} fill="transparent" />
            <path d={bar(i, d.value)} className={`col ${d.value >= 0 ? "pos" : "neg"} ${hover === i ? "hl" : ""}`} />
            <text x={pad.l + i * band + band / 2} y={height - 8} className="tick" textAnchor="middle">
              {band >= 34 || i % Math.ceil(34 / band) === 0 ? d.key : ""}
            </text>
          </g>
        ))}
      </svg>
      {hd && (
        <div className="tip" style={{ left: Math.min(pad.l + hover! * band + band, W - 170), top: 8 }}>
          <div className="tip-h">{hd.key}</div>
          <div><b>{hd.value > 0 ? "+" : ""}{int(hd.value)}</b> <span className="muted">net P&L</span></div>
          {hd.sub && <div className="muted">{hd.sub}</div>}
        </div>
      )}
    </div>
  );
}
