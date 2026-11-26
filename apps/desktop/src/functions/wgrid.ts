// W's grid at the terminal's density: column widths, numbers without their leading zero, in-cell bars on a robust scale,
// moves and inserts in a list's columns, and the undo / redo of a list. Pure (tests/wgrid.test.ts); the drawing is in
// launchpad.ts and monitor.css.

/** Column widths in px, from the reference (a 24 px crimson bar); a column grows to its widest value, never to the panel. */
const WIDTHS: Record<string, number> = { d2: 74, spark: 74, last: 78, r1d: 60, zscore: 92, r1d_bar: 92, r1m: 70, chg: 92, rytd: 70, volume: 78, avg_volume20: 78, rvol: 56, ern_next: 66, sanc: 88, date: 72, time: 54, open: 70, high: 70, low: 70, prev: 70, high52: 72, low52: 72, chg_tx: 64, pchg: 100, recommendation: 100, name: 170, sector: 120, subsector: 130 };
export const LEAD = { sig: 25, bell: 25, tag: 18, ticker: 112 };
export const MIN_W = 30, MAX_AUTO_W = 240, FILL_W = 92, /** a header name may widen its column up to this */ HEAD_W = 128;
export const colWidth = (key: string, kind?: string): number => WIDTHS[key] ?? (kind === "text" ? 130 : kind === "money" ? 78 : 66);

/** "+0.31%" → "+.31%", "0.768" → ".768" (either decimal mark). */
export const dropZero = (s: string): string => s.replace(/^([+\-−]?)0(?=[.,]\d)/, "$1");

/** The move that fills half a cell: the largest, unless a few are far beyond the rest (those bars are cut, with a break). */
export function barScale(values: readonly (number | null | undefined)[], floor: number): number {
  const xs = values.filter((x): x is number => typeof x === "number" && Number.isFinite(x)).map(Math.abs).sort((a, b) => a - b);
  if (!xs.length) return floor;
  const max = xs[xs.length - 1];
  if (xs.length < 4) return Math.max(floor, max);
  const p80 = xs[Math.floor((xs.length - 1) * 0.8)];
  return Math.max(floor, max > 2.5 * p80 && p80 > 0 ? p80 * 1.25 : max);
}

/** Half-cell share (0..50 %) of a move and whether its bar is cut. */
export function barShare(x: number, scale: number): { pct: number; cut: boolean } {
  const share = scale > 0 ? Math.abs(x) / scale : 0;
  return { pct: Math.min(1, share) * 50, cut: share > 1.0001 };
}

/** A copy of `keys` with `key` at position `at` (it leaves its old place first). */
export function placeKey(keys: readonly string[], key: string, at: number): string[] {
  const out = keys.filter((k) => k !== key);
  out.splice(Math.max(0, Math.min(at, out.length)), 0, key);
  return out;
}

/** Click on a header: largest first, smallest first, the list's own order. */
export interface WSort { key: string; dir: 1 | -1 }
export const nextWSort = (cur: WSort | null, key: string): WSort | null =>
  cur?.key !== key ? { key, dir: -1 } : cur.dir === -1 ? { key, dir: 1 } : null;

/** Sorted copy; rows without a value stay at the end in both directions. */
export function sortedBy<T>(rows: readonly T[], val: (r: T) => unknown, dir: 1 | -1): T[] {
  const none = (x: unknown) => x === null || x === undefined || x === "" || (typeof x === "number" && Number.isNaN(x));
  return rows.map((r, i) => ({ r, i, x: val(r) as any })).sort((a, b) => {
    if (none(a.x) || none(b.x)) return Number(none(a.x)) - Number(none(b.x)) || a.i - b.i;
    const c = typeof a.x === "string" && typeof b.x === "string" ? a.x.localeCompare(b.x) : a.x > b.x ? 1 : a.x < b.x ? -1 : 0;
    return c * dir || a.i - b.i;
  }).map((x) => x.r);
}

/** Undo / redo of one list: states as strings, the present one last seen. */
export class Undo {
  private past: string[] = [];
  private future: string[] = [];
  private now: string | null = null;
  /** Notes the present state; a change since the last one can be undone. */
  track(state: string) {
    if (this.now === state) return;
    if (this.now !== null) {
      this.past.push(this.now);
      if (this.past.length > 40) this.past.shift();
      this.future = [];
    }
    this.now = state;
  }
  get canUndo() { return this.past.length > 0; }
  get canRedo() { return this.future.length > 0; }
  undo(): string | null { return this.step(this.past, this.future); }
  redo(): string | null { return this.step(this.future, this.past); }
  private step(from: string[], to: string[]): string | null {
    const s = from.pop();
    if (s === undefined) return null;
    if (this.now !== null) to.push(this.now);
    return (this.now = s);
  }
}

const IDX_YF: Record<string, string> = { IBOV: "^BVSP", SPX: "^GSPC", DJI: "^DJI", NDX: "^NDX", CCMP: "^IXIC", VIX: "^VIX", DXY: "DX-Y.NYB" };
const CMD_YF: Record<string, string> = { BRENT: "BZ=F", WTI: "CL=F", GOLD: "GC=F", SILVER: "SI=F", COPPER: "HG=F", NG: "NG=F" };
/** The Yahoo symbol whose 15-minute bars draw a security's two-day graph (free, no key); null = none. */
export function yahooOf(id: string): string | null {
  const m = /^(.+)\.(US|CRYPTO|IDX|CMD|FX|YF)$/.exec(id);
  if (!m) return /^[A-Z][A-Z0-9]{3}\d{1,2}[A-Z]?$/.test(id) ? `${id}.SA` : IDX_YF[id] ?? (/^[A-Z]{1,5}$/.test(id) ? id : null); // letters alone: a US ticker
  const [, base, market] = m;
  switch (market) {
    case "US": return base.replace(/\./g, "-");
    case "CRYPTO": return base;
    case "IDX": return IDX_YF[base] ?? null;
    case "CMD": return CMD_YF[base] ?? null;
    case "FX": return `${base}=X`;
    default: return base.replace(/^IDX_/, "^").replace(/_/g, "=");
  }
}
/** Markets without a daily close: the two-day graph splits them at the UTC day. */
export const allDay = (id: string) => /\.(CRYPTO|FX)$/.test(id) || /(_X\.YF|=X)$/.test(id);

/** Columns of a click (Format → Column Sets). W adds one of its own (licensed consensus, display only: launchpad.ts). */
export const COLUMN_SETS: [id: string, pt: string, en: string, keys: string[]][] = [
  ["watch", "Lista de ativos", "Watch List", ["d2", "spark", "last", "r1d", "zscore", "r1d_bar", "r1m", "chg", "rytd"]],
  ["quote", "Cotação", "Quote", ["d2", "last", "chg_tx", "time", "open", "high", "low", "volume", "pchg"]],
  ["range", "Faixas de preço", "Price Ranges", ["spark", "last", "r1d", "prev", "open", "high", "low", "high52", "low52"]],
  ["volume", "Volume", "Volume", ["d2", "last", "r1d", "volume", "avg_volume20", "rvol", "traded", "market_cap"]],
  ["value", "Múltiplos", "Valuation", ["last", "r1d", "pe", "pvp", "ev_ebitda", "dy", "roe", "net_margin", "net_debt_ebitda", "market_cap"]],
  ["analyst", "Analistas", "Analysts", ["last", "r1d", "recommendation", "target_mean", "target_upside", "n_analysts", "buy_pct", "forward_pe", "eps_rev_30d"]],
];

/** "HH:MM" of a quote made today in `tz`, else its day ("01/02" month first, as on the terminal; day first in Portuguese). */
export function quoteTime(time: string | null | undefined, date: string | null | undefined, tz: string, monthFirst: boolean, now = new Date()): string {
  const at = time ? new Date(time) : null;
  const day = (d: Date) => new Intl.DateTimeFormat("en-CA", { timeZone: tz }).format(d);
  if (at && !Number.isNaN(+at) && day(at) === day(now)) return new Intl.DateTimeFormat("en-GB", { timeZone: tz, hour: "2-digit", minute: "2-digit" }).format(at);
  const [, m, d] = (at && !Number.isNaN(+at) ? day(at) : date ?? "").slice(0, 10).split("-");
  return m && d ? (monthFirst ? `${m}/${d}` : `${d}/${m}`) : "";
}
