// Pure logic of SDRV (sdrv.ts): the query of a screen state, the series behind Historical Volumes (period, Daily /
// Cumulative, Norm), what a load would cost, axis ticks. No DOM; tests/sdrv.test.ts.

export type Asset = "credit" | "rates" | "fx";
export type Period = "TD" | "PD" | "1W" | "1M" | "3M" | "CUSTOM";
export type Tri = "all" | "only" | "no";

export const ASSETS: Asset[] = ["credit", "rates", "fx"];
export const SUBS: Record<Asset, readonly string[]> = {
  credit: ["swaps", "mortgage", "single", "options", "other"],
  rates: ["swaps", "ois", "inflation", "basis", "options", "fra", "other"],
  fx: ["forwards", "options", "swaps"],
};

export interface Settings {
  unit: "usd" | "local";
  cleared: Tri; block: Tri; package: Tri; pb: Tri;
  late: boolean; events: boolean;
  /** Sessions in the AVAT average. */
  n: number;
  /** Load by itself when the panel opens: nothing, new end-of-day files, or those plus today's slices. */
  auto: "off" | "eod" | "intraday";
}
export const DEFAULT_SETTINGS: Settings = { unit: "usd", cleared: "all", block: "all", package: "all", pb: "all", late: false, events: false, n: 20, auto: "off" };

export interface Filters { tenor: string; ccy: string; name: string; kind: string; venue: string; onrun: boolean }
export const NO_FILTERS: Filters = { tenor: "", ccy: "", name: "", kind: "", venue: "all", onrun: false };

const tri = (x: Tri) => (x === "all" ? undefined : x);

/** The query string parameters of a screen state (undefined = left out). */
export function query(asset: Asset, sub: string, day: string, f: Filters, s: Settings): Record<string, string | number | undefined> {
  return {
    asset, sub, day: day || undefined, n: s.n,
    tenor: f.tenor || undefined, ccy: f.ccy || undefined, name: f.name || undefined, kind: f.kind || undefined,
    venue: f.venue === "all" ? undefined : f.venue, onrun: f.onrun ? "only" : undefined,
    cleared: tri(s.cleared), block: tri(s.block), package: tri(s.package), pb: tri(s.pb), late: s.late ? "1" : undefined, events: s.events ? "1" : undefined,
  };
}

/** Tails of the command ("SDRV RATES OIS", "SDRV FX TAPE") -> asset, sub-tab and view. */
export function fromTails(tails: readonly string[]): { asset: Asset | null; sub: string | null; tape: boolean } {
  let asset: Asset | null = null, sub: string | null = null, tape = false;
  for (const raw of tails) {
    const x = raw.toLowerCase();
    if ((ASSETS as string[]).includes(x)) asset = x as Asset;
    else if (x === "tape") tape = true;
    else if (Object.values(SUBS).some((l) => l.includes(x))) sub = x;
  }
  if (sub && asset && !SUBS[asset].includes(sub)) sub = null;
  if (sub && !asset) asset = ASSETS.find((a) => SUBS[a].includes(sub!)) ?? null;
  return { asset, sub, tape };
}

export interface Obs { day: string; partial?: boolean; usd: number; trades: number; capped_usd?: number; sef?: number; off?: number; other?: number; local?: number | null }
export interface Pt { label: string; x: string; value: number | null; raw: number; trades: number; capped: number; partial?: boolean }

/** Trailing mean of the n observations before i (not i itself); null with none. */
export function priorMean(xs: number[], i: number, n: number): number | null {
  const s = xs.slice(Math.max(0, i - n), i);
  return s.length ? s.reduce((a, b) => a + b, 0) / s.length : null;
}

/** The stored sessions a period shows: the last 5 / 21 / 63, or those between two dates. */
export function slicePeriod(obs: Obs[], period: Period, from = "", to = ""): Obs[] {
  if (period === "1W") return obs.slice(-5);
  if (period === "1M") return obs.slice(-21);
  if (period === "3M") return obs.slice(-63);
  return obs.filter((o) => (!from || o.day >= from) && (!to || o.day <= to));
}

/** The line of Historical Volumes. Norm = each session as % of the mean of the (up to) 20 stored sessions before it;
 *  Cumulative = running sum over the period. Both: the running sum as % of the period's mean session. */
export function dailySeries(all: Obs[], shown: Obs[], o: { norm: boolean; cumul: boolean; pick?: (x: Obs) => number }): Pt[] {
  const val = o.pick ?? ((x: Obs) => x.usd);
  const xs = all.map(val);
  const at = new Map(all.map((x, i) => [x.day, i]));
  const mean = shown.length ? shown.reduce((s, x) => s + val(x), 0) / shown.length : 0;
  let run = 0;
  return shown.map((x) => {
    const raw = val(x);
    run += raw;
    let value: number | null = raw;
    if (o.cumul) value = o.norm ? (mean > 0 ? (100 * run) / mean : null) : run;
    else if (o.norm) {
      const m = priorMean(xs, at.get(x.day) ?? 0, 20);
      value = m && m > 0 ? (100 * raw) / m : null;
    }
    return { label: x.day.slice(8), x: x.day, value, raw, trades: x.trades, capped: x.capped_usd ?? 0, partial: x.partial };
  });
}

export interface Slot { slot: number; time: string; sef: number; off: number; other: number; trades: number; avg: number | null }
export const slotTotal = (s: Slot) => s.sef + s.off + s.other;

/** Half-hour slots -> the intraday line (TD / PD): the running sum, or each half hour; Norm = % of the average session's
 *  volume to the same time (cumulative) or of the same half hour. Stops after the last half hour with a trade when the
 *  session is still open. */
export function slotSeries(slots: Slot[], o: { norm: boolean; cumul: boolean; partial: boolean }): Pt[] {
  let end = slots.length;
  if (o.partial) { while (end > 0 && !slots[end - 1].trades) end--; }
  let run = 0, avg = 0;
  return slots.slice(0, end).map((s) => {
    const raw = slotTotal(s);
    run += raw;
    avg += s.avg ?? 0;
    const base = o.cumul ? run : raw, ref = o.cumul ? avg : s.avg ?? 0;
    return { label: s.time, x: s.time, value: o.norm ? (ref > 0 ? (100 * base) / ref : null) : base, raw, trades: s.trades, capped: 0 };
  });
}

/** Half-hour slots -> hours (AVAT by hour). */
export function hours(slots: Slot[]): Slot[] {
  const out: Slot[] = [];
  for (let i = 0; i + 1 < slots.length; i += 2) {
    const a = slots[i], b = slots[i + 1];
    out.push({ slot: i / 2, time: a.time, sef: a.sef + b.sef, off: a.off + b.off, other: a.other + b.other, trades: a.trades + b.trades,
               avg: a.avg == null && b.avg == null ? null : (a.avg ?? 0) + (b.avg ?? 0) });
  }
  return out;
}

/** Round tick values from 0 (or lo) to at least hi. */
export function ticks(hi: number, n = 4): number[] {
  if (!(hi > 0) || !Number.isFinite(hi)) return [0, 1];
  const raw = hi / n, mag = 10 ** Math.floor(Math.log10(raw));
  const step = ([1, 2, 2.5, 5, 10].find((k) => k * mag >= raw) ?? 10) * mag;
  const out: number[] = [];
  for (let v = 0; v < hi + step * 0.999; v += step) out.push(Number(v.toPrecision(12)));
  return out;
}

/** Weekdays up to `last` (newest first) that are not stored yet, among the last n: what "Load n sessions" downloads. */
export function missingSessions(stored: string[], last: string, n: number): string[] {
  const have = new Set(stored), out: string[] = [];
  const d = new Date(`${last}T12:00:00Z`);
  for (let k = 0; k < n && !Number.isNaN(d.getTime());) {
    const wd = d.getUTCDay();
    if (wd !== 0 && wd !== 6) {
      const iso = d.toISOString().slice(0, 10);
      if (!have.has(iso)) out.push(iso);
      k++;
    }
    d.setUTCDate(d.getUTCDate() - 1);
  }
  return out;
}

/** Megabytes of a load, for its label ("~0.4 MB", "~33 MB"); at least 0.1. */
export function megabytes(bytes: number): string {
  const mb = Math.max(0.1, bytes / 1e6);
  return mb < 10 ? mb.toFixed(1) : String(Math.round(mb));
}

export interface SortKey { key: string; dir: 1 | -1 }
/** Rows by a numeric or text field; missing values last. */
export function sortRows<T extends Record<string, any>>(rows: T[], s: SortKey): T[] {
  return rows.slice().sort((a, b) => {
    const x = a[s.key], y = b[s.key];
    if (x == null || y == null) return x == null && y == null ? 0 : x == null ? 1 : -1;
    return (typeof x === "string" ? x.localeCompare(String(y)) : x - y) * s.dir;
  });
}

/** A zoom range over n points after dragging from a to b (indices, any order); null = the drag was a click. */
export function zoomRange(a: number, b: number, n: number): [number, number] | null {
  const lo = Math.max(0, Math.min(Math.round(a), Math.round(b))), hi = Math.min(n - 1, Math.max(Math.round(a), Math.round(b)));
  return hi - lo >= 1 ? [lo, hi] : null;
}
