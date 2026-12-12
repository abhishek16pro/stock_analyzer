"use client";

import { useMemo, useState } from "react";
import { ticks, useWidth } from "@/components/Charts";
import { num } from "@/lib/format";

// Categorical slots in fixed order (globals.css --series-1..4, validated light + dark); cash is a muted reference.
export const GROWTH_SERIES: { key: string; label: string; color?: string; ref?: boolean }[] = [
  { key: "strategy", label: "Strategy", color: "var(--series-1)" },
  { key: "nifty50", label: "NIFTY 50", color: "var(--series-2)" },
  { key: "universe_ew", label: "F&O equal weight", color: "var(--series-3)" },
  { key: "momentum_top10", label: "Momentum top 10", color: "var(--series-4)" },
  { key: "cash", label: "Cash 6.5%", ref: true },
];

const PAD = { l: 52, r: 16, t: 10, b: 24 };

function yearTicks(days: string[]) {
  const out: { i: number; label: string }[] = [];
  days.forEach((d, i) => { if (i === 0 || d.slice(0, 4) !== days[i - 1].slice(0, 4)) out.push({ i, label: d.slice(0, 4) }); });
  const step = Math.ceil(out.length / 12);
  return out.filter((_, k) => k % step === 0);
}

/** Growth of 1 rupee, log scale (one axis: every series is indexed to 1 at the start). */
export function GrowthChart({ days, series, height = 300 }: { days: string[]; series: Record<string, number[]>; height?: number }) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const shown = GROWTH_SERIES.filter((s) => series[s.key]?.length === days.length);
  const W = Math.max(width, 240), iw = W - PAD.l - PAD.r, ih = height - PAD.t - PAD.b;
  const geo = useMemo(() => {
    const all = shown.flatMap((s) => series[s.key]).filter((v) => v > 0);
    const lo = Math.log10(Math.min(1, ...all)), hi = Math.log10(Math.max(1, ...all));
    const yt = ticks(lo, hi, 5);
    const y0 = yt[0], y1 = yt[yt.length - 1];
    const x = (i: number) => PAD.l + (days.length > 1 ? (i / (days.length - 1)) * iw : 0);
    const y = (v: number) => PAD.t + ih - ((Math.log10(Math.max(v, 1e-6)) - y0) / (y1 - y0 || 1)) * ih;
    const paths = shown.map((s) => ({ ...s, d: series[s.key].map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join("") }));
    return { yt, x, y, paths };
  }, [days, series, shown, iw, ih]);
  const onMove = (e: React.MouseEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const i = Math.round(((e.clientX - r.left - PAD.l) / iw) * (days.length - 1));
    setHover(i >= 0 && i < days.length ? i : null);
  };
  return (
    <div>
      <div className="legend" style={{ marginBottom: 6 }}>
        {shown.map((s) => (
          <span key={s.key}><span className={`sl-key${s.ref ? " ref" : ""}`} style={s.color ? { borderColor: s.color } : undefined} />{s.label}</span>
        ))}
      </div>
      <div className="chart" ref={ref}>
        <svg width={W} height={height} onMouseMove={onMove} onMouseLeave={() => setHover(null)} role="img"
             aria-label="Growth of 1 rupee: strategy and benchmarks, log scale">
          {geo.yt.map((t) => (
            <g key={t}>
              <line className="grid" x1={PAD.l} x2={W - PAD.r} y1={geo.y(10 ** t)} y2={geo.y(10 ** t)} />
              <text className="tick" x={PAD.l - 6} y={geo.y(10 ** t) + 4} textAnchor="end">{num(10 ** t)}×</text>
            </g>
          ))}
          {yearTicks(days).map((m) => <text key={m.i} className="tick" x={geo.x(m.i)} y={height - 6} textAnchor="middle">{m.label}</text>)}
          {geo.paths.map((p) => p.ref
            ? <path key={p.key} className="sl-ref" d={p.d} />
            : <path key={p.key} className="sl-line" d={p.d} style={{ stroke: p.color }} />)}
          {hover !== null && <line className="cross" x1={geo.x(hover)} x2={geo.x(hover)} y1={PAD.t} y2={PAD.t + ih} />}
          {hover !== null && geo.paths.filter((p) => !p.ref).map((p) => (
            <circle key={p.key} cx={geo.x(hover)} cy={geo.y(series[p.key][hover])} r={4} style={{ fill: p.color, stroke: "var(--card)", strokeWidth: 2 }} />
          ))}
        </svg>
        {hover !== null && (
          <div className="tip" style={{ left: Math.min(geo.x(hover) + 12, W - 190), top: 8 }}>
            <div className="tip-h">{days[hover]}</div>
            {shown.map((s) => (
              <div key={s.key} className="row" style={{ gap: 6 }}>
                <span className={`sl-key${s.ref ? " ref" : ""}`} style={s.color ? { borderColor: s.color } : undefined} />
                <span className="muted">{s.label}</span><span className="spacer" /><b>{num(series[s.key][hover])}×</b>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

/** Drawdown of the strategy, % below its running peak. */
export function DrawdownChart({ days, dd, height = 140 }: { days: string[]; dd: number[]; height?: number }) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const W = Math.max(width, 240), iw = W - PAD.l - PAD.r, ih = height - PAD.t - PAD.b;
  const geo = useMemo(() => {
    const yt = ticks(Math.min(...dd, -1), 0, 4);
    const y0 = yt[0];
    const x = (i: number) => PAD.l + (days.length > 1 ? (i / (days.length - 1)) * iw : 0);
    const y = (v: number) => PAD.t + (v / y0) * ih;
    const line = dd.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join("");
    return { yt, x, y, line, area: `${line}L${x(dd.length - 1)},${y(0)}L${x(0)},${y(0)}Z` };
  }, [days, dd, iw, ih]);
  return (
    <div className="chart" ref={ref}>
      <svg width={W} height={height} role="img" aria-label="Strategy drawdown"
           onMouseMove={(e) => { const r = e.currentTarget.getBoundingClientRect(); const i = Math.round(((e.clientX - r.left - PAD.l) / iw) * (days.length - 1)); setHover(i >= 0 && i < days.length ? i : null); }}
           onMouseLeave={() => setHover(null)}>
        {geo.yt.map((t) => (
          <g key={t}>
            <line className={t === 0 ? "axis0" : "grid"} x1={PAD.l} x2={W - PAD.r} y1={geo.y(t)} y2={geo.y(t)} />
            <text className="tick" x={PAD.l - 6} y={geo.y(t) + 4} textAnchor="end">{t}%</text>
          </g>
        ))}
        {yearTicks(days).map((m) => <text key={m.i} className="tick" x={geo.x(m.i)} y={height - 6} textAnchor="middle">{m.label}</text>)}
        <path className="sl-dd" d={geo.area} />
        <path className="sl-ddline" d={geo.line} />
        {hover !== null && <line className="cross" x1={geo.x(hover)} x2={geo.x(hover)} y1={PAD.t} y2={PAD.t + ih} />}
      </svg>
      {hover !== null && (
        <div className="tip" style={{ left: Math.min(geo.x(hover) + 12, W - 170), top: 8 }}>
          <div className="tip-h">{days[hover]}</div><b>{num(dd[hover])}%</b> below the peak
        </div>
      )}
    </div>
  );
}
