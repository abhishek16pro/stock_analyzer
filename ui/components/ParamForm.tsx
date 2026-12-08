"use client";

import type { ParamValue, Params } from "@/lib/api";

type Field = {
  key: string;
  label: string;
  help?: string;
  kind: "number" | "time" | "select" | "bool";
  step?: number;
  show?: (p: Params) => boolean;
  labelFor?: (p: Params) => string;
};

const unit = (t: ParamValue) => (t === "pct" ? "%" : t === "points" ? "₹ points" : t === "rr" ? "× risk" : "");
const on = (p: Params) => p.reversal === true || p.reversal === "true";

export const GROUPS: { title: string; fields: Field[] }[] = [
  {
    title: "Opening range",
    fields: [
      { key: "or_start", label: "Range starts", kind: "time" },
      { key: "or_minutes", label: "Range length", help: "minutes of high/low", kind: "number", step: 1 },
      { key: "min_range_pct", label: "Min width %", help: "of the range low", kind: "number", step: 0.05 },
      { key: "max_range_pct", label: "Max width %", kind: "number", step: 0.05 },
    ],
  },
  {
    title: "Day filters",
    fields: [
      { key: "min_rel_volume", label: "Min relative volume", help: "range volume ÷ its average; 0 = off", kind: "number", step: 0.1 },
      { key: "min_range_adr", label: "Min range ÷ avg day range", help: "0 = off", kind: "number", step: 0.05 },
      { key: "max_range_adr", label: "Max range ÷ avg day range", help: "0 = off", kind: "number", step: 0.05 },
      { key: "lookback_days", label: "Lookback days", help: "for the two averages above", kind: "number", step: 1 },
      { key: "gap_filter", label: "Breakout vs opening gap", help: "with = same direction as the gap", kind: "select" },
      { key: "min_gap_pct", label: "Min gap %", kind: "number", step: 0.05, show: (p) => p.gap_filter !== "any" },
      { key: "direction", label: "Breakout direction", kind: "select" },
    ],
  },
  {
    title: "Breakout & entry",
    fields: [
      { key: "breakout_on", label: "Breakout on", help: "close of a bar, or a wick through the level", kind: "select" },
      { key: "breakout_buffer_pct", label: "Breakout buffer %", kind: "number", step: 0.01 },
      { key: "entry_mode", label: "Entry", help: "retest = wait for a pullback to the level", kind: "select" },
      { key: "retest_tolerance_pct", label: "Retest tolerance %", kind: "number", step: 0.01 },
    ],
  },
  {
    title: "Breakout trade exits",
    fields: [
      { key: "sl_type", label: "Stop loss", help: "range = other side, mid = middle of the range", kind: "select" },
      { key: "sl_value", label: "Stop", kind: "number", step: 0.05, show: (p) => p.sl_type === "pct" || p.sl_type === "points",
        labelFor: (p) => `Stop (${unit(p.sl_type)})` },
      { key: "target_type", label: "Target", kind: "select" },
      { key: "target_value", label: "Target", kind: "number", step: 0.1, show: (p) => p.target_type !== "none",
        labelFor: (p) => `Target (${unit(p.target_type)})` },
    ],
  },
  {
    title: "Reversal trade",
    fields: [
      { key: "reversal", label: "Reverse on failure", help: "trade the other way when the breakout fails", kind: "bool" },
      { key: "reversal_trigger", label: "Failure =", help: "stop hit, or a close back inside the range", kind: "select", show: on },
      { key: "reversal_buffer_pct", label: "Inside buffer %", kind: "number", step: 0.01, show: (p) => on(p) && p.reversal_trigger === "inside" },
      { key: "rev_sl_type", label: "Reversal stop", help: "extreme = high/low since the breakout", kind: "select", show: on },
      { key: "rev_sl_value", label: "Stop", kind: "number", step: 0.05, show: on,
        labelFor: (p) => (p.rev_sl_type === "extreme" ? "Extra buffer (%)" : `Stop (${unit(p.rev_sl_type)})`) },
      { key: "rev_target_type", label: "Reversal target", kind: "select", show: on },
      { key: "rev_target_value", label: "Target", kind: "number", step: 0.1, show: (p) => on(p) && p.rev_target_type !== "none",
        labelFor: (p) => `Target (${unit(p.rev_target_type)})` },
    ],
  },
  {
    title: "Session",
    fields: [
      { key: "last_entry", label: "No new entries after", kind: "time" },
      { key: "square_off", label: "Square off at", kind: "time" },
    ],
  },
  {
    title: "Sizing & costs",
    fields: [
      { key: "capital_per_trade", label: "Capital per trade ₹", kind: "number", step: 1000 },
      { key: "cost_pct_per_side", label: "Cost % per side", help: "brokerage, taxes, slippage", kind: "number", step: 0.005 },
    ],
  },
];

const OPTION_LABEL: Record<string, string> = {
  close: "Candle close", wick: "Wick (stop order)", breakout: "On breakout", retest: "After retest",
  range: "Range other side", mid: "Range middle", pct: "Percent", points: "Points (₹)", rr: "Risk multiple", none: "None (hold)",
  stop: "Stop hit", inside: "Close inside range", extreme: "Swing extreme", any: "Any", with: "With gap", against: "Against gap",
  both: "Both", long: "Long only", short: "Short only",
};

export function ParamForm({ value, defaults, options, onChange }: {
  value: Params;
  defaults: Params;
  options: Record<string, string[]>;
  onChange: (p: Params) => void;
}) {
  const set = (k: string, v: ParamValue) => onChange({ ...value, [k]: v });
  return (
    <>
      {GROUPS.map((g) => (
        <fieldset key={g.title}>
          <legend>{g.title}</legend>
          {g.fields.filter((f) => !f.show || f.show(value)).map((f) => {
            const v = value[f.key];
            const changed = String(v) !== String(defaults[f.key]);
            return (
              <label key={f.key} className={`field ${changed ? "changed" : ""}`} title={changed ? `default: ${defaults[f.key]}` : ""}>
                <span>
                  {f.labelFor ? f.labelFor(value) : f.label}
                  {f.help && <small>{f.help}</small>}
                </span>
                {f.kind === "select" ? (
                  <select value={String(v)} onChange={(e) => set(f.key, e.target.value)}>
                    {(options[f.key] || []).map((o) => <option key={o} value={o}>{OPTION_LABEL[o] || o}</option>)}
                  </select>
                ) : f.kind === "bool" ? (
                  <input type="checkbox" checked={v === true || v === "true"} onChange={(e) => set(f.key, e.target.checked)} />
                ) : f.kind === "time" ? (
                  <input type="text" value={String(v)} pattern="\d\d:\d\d" placeholder="HH:MM" onChange={(e) => set(f.key, e.target.value)} />
                ) : (
                  <input type="number" value={String(v)} step={f.step} onChange={(e) => set(f.key, e.target.value === "" ? "" : Number(e.target.value))} />
                )}
              </label>
            );
          })}
        </fieldset>
      ))}
    </>
  );
}

/** Compact "key=value" chips for the parameters that differ from the defaults. */
export function ParamChips({ params, defaults }: { params: Params; defaults?: Params }) {
  const entries = Object.entries(params).filter(([k, v]) => !defaults || String(defaults[k]) !== String(v));
  return (
    <div className="params-chips">
      {entries.length ? entries.map(([k, v]) => <span key={k}>{k}={String(v)}</span>) : <span>defaults</span>}
    </div>
  );
}
