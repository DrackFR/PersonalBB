// Linked charts, pure half: timestamps, nearest-bar lookup, range clamping, the pub/sub hub with echo suppression and
// the per-panel on/off preference. No DOM and no chart library, so node can unit-test it (tests/chartlink.test.ts).
// The DOM half (marker line, listeners, the Link button) is chartlink.ts.
//
// Time axis: every chart reports "wall-clock seconds" — a daily bar is its date at 12:00 UTC (DAY_MID: midday, so an
// intraday bar of that day, 00:00-23:59, is always nearer to its own day's daily bar than to a neighbour's), an
// intraday bar is its UTC timestamp already shifted into settings.tz (charts.ts does that for the axis). Two charts in
// one link group are therefore comparable by day even when one is daily and the other intraday.

/** A daily bar sits at midday of its date on the shared axis. */
export const DAY_MID = 43200;

/** Seconds of a chart `Time`: a number is taken as is; "YYYY-MM-DD" and {year, month, day} are midday UTC (DAY_MID). */
export function toSec(time: unknown): number | null {
  if (typeof time === "number") return Number.isFinite(time) ? time : null;
  if (typeof time === "string") {
    const day = /^\d{4}-\d{2}-\d{2}$/.test(time);
    const ms = Date.parse(day ? `${time}T00:00:00Z` : time);
    return Number.isFinite(ms) ? ms / 1000 + (day ? DAY_MID : 0) : null;
  }
  if (time && typeof time === "object") {
    const { year, month, day } = time as { year?: number; month?: number; day?: number };
    if (typeof year === "number" && typeof month === "number" && typeof day === "number") return Date.UTC(year, month - 1, day) / 1000 + DAY_MID;
  }
  return null;
}

/** The midday of the UTC day `sec` falls on: what a daily chart snaps an incoming timestamp to (a 00:00 bar of a 24 h
 *  market belongs to its own date, not to the previous one). */
export const dayMid = (sec: number): number => Math.floor(sec / 86400) * 86400 + DAY_MID;

/** The chart `Time` for `sec` on a chart whose bars are dates ("date": the date `sec` falls on) or timestamps ("ts"). */
export function fromSec(sec: number, kind: "date" | "ts"): string | number {
  return kind === "ts" ? sec : new Date(sec * 1000).toISOString().slice(0, 10);
}

/** Index of the bar nearest to `sec` in the ascending `times` (ties go to the earlier bar); -1 when there are no bars. */
export function nearestIndex(times: ArrayLike<number>, sec: number): number {
  const n = times.length;
  if (!n || !Number.isFinite(sec)) return -1;
  let lo = 0, hi = n - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (times[mid] < sec) lo = mid + 1;
    else hi = mid;
  }
  // lo = first bar at or after sec
  if (lo > 0 && sec - times[lo - 1] <= times[lo] - sec) return lo - 1;
  return lo;
}

/** Like nearestIndex, but -1 when `sec` lies beyond the data: outside [first, last] by more than half the edge bar's own
 *  spacing (so the cursor of a longer chart never pins to the end of a shorter one). */
export function nearestWithin(times: ArrayLike<number>, sec: number): number {
  const n = times.length;
  if (!n) return -1;
  const first = times[0], last = times[n - 1];
  const headGap = n > 1 ? times[1] - first : 0, tailGap = n > 1 ? last - times[n - 2] : 0;
  if (sec < first - headGap / 2 - 1e-6 || sec > last + tailGap / 2 + 1e-6) return -1;
  return nearestIndex(times, sec);
}

export interface SecRange { from: number; to: number }

/** A visible time range expressed on this chart's own bars: clamped to [first, last] and snapped to the nearest bars.
 *  null when the range does not overlap the data or would show fewer than two bars. */
export function clampRange(times: ArrayLike<number>, r: SecRange): { range: SecRange; i0: number; i1: number } | null {
  const n = times.length;
  if (n < 2 || !Number.isFinite(r.from) || !Number.isFinite(r.to)) return null;
  const a = Math.min(r.from, r.to), b = Math.max(r.from, r.to);
  const first = times[0], last = times[n - 1];
  if (b < first || a > last) return null;
  const i0 = nearestIndex(times, Math.max(a, first)), i1 = nearestIndex(times, Math.min(b, last));
  if (i0 < 0 || i1 - i0 < 1) return null;
  return { range: { from: times[i0], to: times[i1] }, i0, i1 };
}

/** The full extent of the bars as a range (what "fit content" shows); null with fewer than two bars. */
export function extent(times: ArrayLike<number>): SecRange | null {
  return times.length >= 2 ? { from: times[0], to: times[times.length - 1] } : null;
}

/** Two ranges are the same within `tol` seconds at both ends (a chart snaps what it is asked to its own bars). */
export function sameRange(a: SecRange | null | undefined, b: SecRange | null | undefined, tol: number): boolean {
  if (!a || !b) return a === b;
  return Math.abs(a.from - b.from) <= tol && Math.abs(a.to - b.to) <= tol;
}

/** Tolerance for sameRange on a chart: one bar of its median spacing, at least a minute. */
export function barTolerance(times: ArrayLike<number>): number {
  const n = times.length;
  if (n < 2) return 60;
  const step = (times[n - 1] - times[0]) / (n - 1);
  return Math.max(60, step);
}

/** What a freshly mounted chart does with the link: the user just picked another period or interval on this panel
 *  ("publish": the others follow), otherwise it joins the group's current view when there is one ("apply"). */
export function mountAction(prevKey: string | undefined, key: string, groupRange: SecRange | null): "publish" | "apply" | "none" {
  if (prevKey !== undefined && prevKey !== key) return "publish";
  return groupRange ? "apply" : "none";
}

// ---------------------------------------------------------------- hub

export interface LinkMember {
  /** The panel's link group now (read on every message, so changing the group in the panel menu takes effect at once);
   *  null = ungrouped, pinned or detached: never linked. */
  group(): string | null;
  /** The per-panel Link toggle. */
  enabled(): boolean;
  /** The group's crosshair is at `sec` (null = left every chart of the group). */
  onCrosshair(sec: number | null): void;
  /** The group's visible range changed. */
  onRange(range: SecRange): void;
}

export interface LinkHub {
  join(m: LinkMember): () => void;
  /** Members currently in `group` (enabled or not). */
  size(group: string): number;
  crosshair(from: LinkMember, sec: number | null): void;
  range(from: LinkMember, range: SecRange): void;
  /** The last range published in the group (what a chart mounting later joins), or null. */
  lastRange(group: string): SecRange | null;
}

/** Pub/sub keyed by link group. Echo suppression: a message is never delivered to its sender; while one is being
 *  delivered any publish from a receiver is dropped (a handler that reacts by publishing cannot start a loop); an
 *  ungrouped sender or receiver never takes part; a disabled member neither sends nor receives. */
export function createHub(): LinkHub {
  const members = new Set<LinkMember>();
  const last = new Map<string, SecRange>();
  let delivering = false;
  const peers = (from: LinkMember) => {
    const g = from.group();
    if (g === null || !from.enabled()) return null;
    return { g, to: [...members].filter((m) => m !== from && m.group() === g && m.enabled()) };
  };
  return {
    join(m) {
      members.add(m);
      return () => { members.delete(m); };
    },
    size: (group) => [...members].filter((m) => m.group() === group).length,
    crosshair(from, sec) {
      if (delivering) return;
      const p = peers(from);
      if (!p) return;
      delivering = true;
      try { for (const m of p.to) m.onCrosshair(sec); } finally { delivering = false; }
    },
    range(from, range) {
      if (delivering) return;
      const p = peers(from);
      if (!p) return;
      last.set(p.g, { from: range.from, to: range.to });
      delivering = true;
      try { for (const m of p.to) m.onRange(range); } finally { delivering = false; }
    },
    lastRange: (group) => last.get(group) ?? null,
  };
}

// ---------------------------------------------------------------- per-panel preference

/** Persisted as { "<panelId>": false } — only panels that turned the link off are stored; the default is on. */
export type LinkPrefs = Record<string, boolean>;

export const linkOn = (p: LinkPrefs, panelId: number): boolean => p[String(panelId)] !== false;

export function withLink(p: LinkPrefs, panelId: number, on: boolean): LinkPrefs {
  const next = { ...p };
  if (on) delete next[String(panelId)];
  else next[String(panelId)] = false;
  return next;
}
