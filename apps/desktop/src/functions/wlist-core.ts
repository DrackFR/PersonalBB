// W lists outside W: the text of a shared worksheet and reading one back (file, clipboard), the log of a list's earlier
// versions, and the library's record of each list (number by creation, created / opened dates, where it came from).
// Pure (tests/wlist.test.ts): what is stored, and where, is launchpad.ts's and wlib.ts's.

// ------------------------------------------------------------------ sharing

export const SHARE_KIND = "personalbb-worksheet";
export const MAX_TICKERS = 500;
export const MAX_SHARE_COLS = 14;

export interface SharedGroups { groups: { id: string; name: string }[]; of: Record<string, string> }
export interface SharedSheet {
  name: string;
  tickers: string[];
  /** column keys in order; null = the default columns */
  cols: string[] | null;
  group?: { on: boolean; n: number; by?: string; avg?: boolean } | null;
  groups?: SharedGroups | null;
}
export interface SharedFile { kind: typeof SHARE_KIND; v: 1; at: string; sheets: SharedSheet[] }

const TICKER = /^[A-Z0-9^][A-Z0-9^=.&_-]{0,31}$/;
const COL = /^[a-z][a-z0-9_]{0,31}$/;
/** Formula columns are the sender's own (their text is in the sender's worker): they do not travel. */
const isFx = (k: string) => /^f_[0-9a-f]{16}$/.test(k);

export const tickersOf = (xs: unknown): string[] =>
  [...new Set((Array.isArray(xs) ? xs : []).map((x) => String(x ?? "").trim().toUpperCase()).filter((x) => TICKER.test(x)))].slice(0, MAX_TICKERS);

function cleanSheet(x: any): SharedSheet | null {
  if (!x || typeof x !== "object") return null;
  const name = String(x.name ?? "").trim().slice(0, 40);
  const tickers = tickersOf(x.tickers);
  if (!name || !tickers.length) return null;
  const cols = Array.isArray(x.cols) ? [...new Set<string>(x.cols.map(String))].filter((k) => COL.test(k) && !isFx(k)).slice(0, MAX_SHARE_COLS) : null;
  const out: SharedSheet = { name, tickers, cols: cols?.length ? cols : null };
  const g = x.groups;
  if (g && Array.isArray(g.groups) && g.of && typeof g.of === "object") {
    const groups = g.groups.filter((y: any) => y && /^[\w-]{1,24}$/.test(String(y.id)) && String(y.name ?? "").trim()).slice(0, 60)
      .map((y: any) => ({ id: String(y.id), name: String(y.name).trim().slice(0, 40) }));
    const ids = new Set(groups.map((y: { id: string }) => y.id));
    const of: Record<string, string> = {};
    for (const tk of tickers) if (ids.has(g.of[tk])) of[tk] = g.of[tk];
    if (groups.length) out.groups = { groups, of };
  }
  if (x.group && typeof x.group === "object" && typeof x.group.on === "boolean") {
    const by = ["rank", "sector", "custom"].includes(x.group.by) ? x.group.by : "rank";
    out.group = { on: x.group.on && (by !== "custom" || !!out.groups), n: [5, 10, 20].includes(x.group.n) ? x.group.n : 10, by, avg: !!x.group.avg };
  }
  return out;
}

export function shareText(sheets: SharedSheet[], at: string): string {
  const file: SharedFile = { kind: SHARE_KIND, v: 1, at, sheets: sheets.map((s) => ({ ...s, cols: s.cols?.filter((k) => !isFx(k)) ?? null })) };
  return JSON.stringify(file, null, 1);
}

/** A message anybody can read (and that Import takes back): the name, the securities, the columns. */
export function plainText(s: SharedSheet): string {
  return `W @${s.name} ${s.tickers.join(" ")}${s.cols?.length ? `\n# ${s.cols.filter((k) => !isFx(k)).join(" ")}` : ""}`;
}

/** Reads a shared worksheet back: the JSON of Share, "W @NAME T1 T2…" (one per line, "# columns" under it), or a plain
 *  list of securities (`fallback` names it). [] when nothing in the text is a worksheet. */
export function readShared(text: string, fallback = "IMPORT"): SharedSheet[] {
  const raw = text.replace(/^﻿/, "").trim();
  if (!raw) return [];
  if (/^[[{]/.test(raw)) {
    let o: any;
    try { o = JSON.parse(raw); } catch { return []; }
    const xs = Array.isArray(o) ? (o.every((x) => typeof x === "string") ? [{ name: fallback, tickers: o }] : o) : Array.isArray(o.sheets) ? o.sheets : [o];
    return xs.map(cleanSheet).filter((x: SharedSheet | null): x is SharedSheet => !!x).slice(0, 100);
  }
  const out: SharedSheet[] = [], loose: string[] = [];
  for (const line of raw.split(/\r?\n/)) {
    const w = /^\s*W\s+@(\S+)\s+(.+)$/i.exec(line);
    if (w) {
      const s = cleanSheet({ name: w[1], tickers: w[2].split(/[\s,;]+/) });
      if (s) out.push(s);
    } else if (/^\s*#/.test(line)) {
      if (out.length) out[out.length - 1] = cleanSheet({ ...out[out.length - 1], cols: line.replace(/^\s*#/, "").trim().split(/\s+/) }) ?? out[out.length - 1];
    } else loose.push(...line.split(/[\s,;"]+/));
  }
  if (!out.length) {
    const s = cleanSheet({ name: fallback, tickers: loose.filter((x) => !/^(ticker|symbol|name|nome|ativo)$/i.test(x)) });
    if (s) out.push(s);
  }
  return out;
}

/** "NAME", "NAME_2", … the first one `taken` refuses no longer (names are 20 characters at most). */
export function freeName(name: string, taken: (n: string) => boolean): string {
  if (!taken(name)) return name;
  for (let i = 2; i < 500; i++) {
    const n = `${name.slice(0, 20 - String(i).length - 1)}_${i}`;
    if (!taken(n)) return n;
  }
  return name;
}

// ------------------------------------------------------------------ earlier versions

export interface Version<S> { at: string; s: S }
export const MAX_VERSIONS = 20;
/** Edits closer than this belong to one version (typing five tickers is one change, not five). */
export const SAME_EDIT_MS = 90_000;

/** The log with the present state noted, oldest first; the same array when nothing changed. */
export function noteVersion<S>(log: readonly Version<S>[], s: S, at: string): Version<S>[] {
  const last = log[log.length - 1];
  if (last && JSON.stringify(last.s) === JSON.stringify(s)) return log as Version<S>[];
  const out = log.slice();
  if (last && out.length > 1 && Date.parse(at) - Date.parse(last.at) < SAME_EDIT_MS) out[out.length - 1] = { at, s };
  else out.push({ at, s });
  return out.slice(-MAX_VERSIONS);
}

/** What changed from one version to the next: securities in and out, whether the columns or groups did. */
export function versionDiff(a: { list: string[]; cols: string[] | null } | null, b: { list: string[]; cols: string[] | null }): { added: string[]; removed: string[]; cols: boolean } {
  const A = new Set(a?.list ?? []), B = new Set(b.list);
  return { added: b.list.filter((x) => !A.has(x)), removed: (a?.list ?? []).filter((x) => !B.has(x)), cols: !!a && JSON.stringify(a.cols) !== JSON.stringify(b.cols) };
}

// ------------------------------------------------------------------ the library's record

export interface SheetMeta { no: number; created?: string; opened?: string; from?: "import" | "template"; origin?: string; shared?: string }
export type MetaMap = Record<string, SheetMeta>;

/** Every list with a number of its own, in creation order (existing lists take theirs in the order they are stored). */
export function withNumbers(meta: MetaMap, ids: readonly string[]): MetaMap {
  let top = Object.values(meta).reduce((m, x) => Math.max(m, x.no || 0), 0);
  const out: MetaMap = { ...meta };
  for (const id of ids) if (!out[id]?.no) out[id] = { ...out[id], no: ++top };
  return out;
}

/** "11/25/26" (month first in English), "—" when not known. */
export function shortDate(iso: string | null | undefined, monthFirst: boolean): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso ?? "");
  return m ? (monthFirst ? `${m[2]}/${m[3]}/${m[1].slice(2)}` : `${m[3]}/${m[2]}/${m[1].slice(2)}`) : "—";
}
