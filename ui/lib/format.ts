const inr = (d: number) => new Intl.NumberFormat("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d });
const fmt2 = inr(2);
const fmt0 = inr(0);

const missing = (v: unknown) => v === null || v === undefined || Number.isNaN(Number(v));

export const num = (v: number | null | undefined) => (missing(v) ? "–" : fmt2.format(Number(v)));
export const int = (v: number | null | undefined) => (missing(v) ? "–" : fmt0.format(Math.round(Number(v))));
export const pct = (v: number | null | undefined) => (missing(v) ? "–" : `${Number(v) > 0 ? "+" : ""}${fmt2.format(Number(v))}%`);

/** HH:MM:SS from an ISO timestamp that already carries the IST offset. */
export const hms = (iso?: string | null) => (iso ? iso.slice(11, 19) : "–");
export const ymd = (iso?: string | null) => (iso ? iso.slice(0, 10) : "–");
export const ymdhm = (iso?: string | null) => (iso ? iso.slice(0, 16).replace("T", " ") : "–");

export const epochTime = (epoch?: number | null) =>
  epoch ? new Date(epoch * 1000).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour12: false }) : "–";

export function duration(sec: number) {
  if (sec < 60) return `${Math.round(sec)}s`;
  if (sec < 3600) return `${Math.floor(sec / 60)}m ${Math.round(sec % 60)}s`;
  return `${Math.floor(sec / 3600)}h ${Math.floor((sec % 3600) / 60)}m`;
}

export const tone = (v: number | null | undefined) => (missing(v) || Number(v) === 0 ? "" : Number(v) > 0 ? "up" : "down");
