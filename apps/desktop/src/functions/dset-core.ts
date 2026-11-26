// DSET: pure logic of the pivot view (tree rows, sorting by a column, filter text, CSV, chart series). No DOM, no imports.

export type Label = [string, string];
export interface PivotRow { key: string; label: Label; depth: number; group?: boolean; parent?: string | null; values: (number | null)[]; sum?: number | null; mean?: number | null; link?: string }
export interface PivotCol { key: string; label: string | Label; partial: boolean; forecast: boolean }

/** Rows in display order: total first, groups with their members, sorted inside their level by column `col` (newest period by
 *  default), by label, or in the worker's order; members of a closed group are hidden. Missing values sort last. */
export function treeRows(rows: PivotRow[], total: PivotRow | null, o: { col: number | "label" | null; dir: 1 | -1; closed: Set<string>; text: (l: Label) => string; query?: string }): PivotRow[] {
  const q = (o.query ?? "").trim().toLocaleLowerCase();
  const cmp = (a: PivotRow, b: PivotRow) => {
    if (o.col === null) return 0;
    if (o.col === "label") return o.text(a.label).localeCompare(o.text(b.label)) * o.dir;
    const x = a.values[o.col] ?? null, y = b.values[o.col] ?? null;
    if (x === null || y === null) return x === y ? 0 : x === null ? 1 : -1;
    return (x - y) * o.dir;
  };
  const hit = (r: PivotRow) => !q || o.text(r.label).toLocaleLowerCase().includes(q) || r.key.toLocaleLowerCase().includes(q);
  const kids = new Map<string, PivotRow[]>();
  for (const r of rows) if (r.parent) kids.set(r.parent, [...(kids.get(r.parent) ?? []), r]);
  const out: PivotRow[] = total ? [total] : [];
  if (total && o.closed.has("total")) return out;
  for (const r of rows.filter((x) => !x.parent).sort(cmp)) {
    const own = (kids.get(r.key) ?? []).filter((k) => hit(k) || (r.group && hit(r) && !!q)).sort(cmp);
    if (r.group ? own.length || hit(r) : hit(r)) out.push(r);
    else continue;
    if (!o.closed.has(r.key)) out.push(...own);
  }
  return out;
}

/** Column order on screen: newest first (as the reference) or oldest first; returns indices into the worker's columns. */
export const colOrder = (n: number, newestFirst: boolean): number[] => {
  const ix = Array.from({ length: n }, (_, i) => i);
  return newestFirst ? ix.reverse() : ix;
};

/** "2026-08" → "8/2026", "2026-Q3" → "Q3/2026", "2026" and days unchanged (the reference's month headers). */
export function periodLabel(p: string): string {
  let m = /^(\d{4})-(\d{2})$/.exec(p);
  if (m) return `${Number(m[2])}/${m[1]}`;
  m = /^(\d{4})-Q(\d)$/.exec(p);
  if (m) return `Q${m[2]}/${m[1]}`;
  return p;
}

/** The worker's filter text: f=dim:key|key;dim:key. Empty selections are left out. */
export function filterText(sel: Record<string, string[]>): string {
  return Object.entries(sel).filter(([, v]) => v.length).map(([k, v]) => `${k}:${v.join("|")}`).join(";");
}

export function parseFilter(text: string): Record<string, string[]> {
  const out: Record<string, string[]> = {};
  for (const part of text.split(";")) {
    const i = part.indexOf(":");
    if (i > 0 && part.length > i + 1) out[part.slice(0, i)] = part.slice(i + 1).split("|").filter(Boolean);
  }
  return out;
}

/** CSV of what is on screen: label, one column per shown period, and the row total when it has a meaning. */
export function csvRows(rows: PivotRow[], order: number[], text: (l: Label) => string): (string | number | null)[][] {
  const withSum = rows.some((r) => r.sum != null);
  return rows.map((r) => [`${"  ".repeat(Math.max(0, r.depth))}${text(r.label)}`, ...order.map((i) => r.values[i] ?? null), ...(withSum ? [r.sum ?? null] : [])]);
}

/** The series the chart draws: the picked rows, else the largest `max` members by the newest value. */
export function chartRows(rows: PivotRow[], picked: Set<string>, max = 8): PivotRow[] {
  const leaf = rows.filter((r) => r.key !== "total");
  if (picked.size) return leaf.filter((r) => picked.has(r.key));
  const pool = leaf.some((r) => !r.group) ? leaf.filter((r) => !r.group) : leaf;
  const size = (r: PivotRow) => Math.max(0, ...r.values.slice(-3).map((v) => Math.abs(v ?? 0)));
  return [...pool].sort((a, b) => size(b) - size(a)).slice(0, max);
}

/** Stacked bars: cumulative tops per column, missing = 0 height (positive values only; a negative value breaks stacking). */
export function stack(rows: PivotRow[], cols: number[]): { tops: number[][]; ok: boolean; max: number } {
  const acc = cols.map(() => 0);
  let ok = true;
  const tops = rows.map((r) => cols.map((c, i) => {
    const v = r.values[c] ?? 0;
    if (v < 0) ok = false;
    acc[i] += Math.max(0, v);
    return acc[i];
  }));
  return { tops, ok, max: Math.max(0, ...acc) };
}

/** Change of a row between two neighbouring columns, as a share; null when it has no meaning. */
export const pctChange = (now: number | null | undefined, before: number | null | undefined): number | null =>
  now == null || before == null || before === 0 || before < 0 !== now < 0 ? null : now / before - 1;

export interface SavedView { name: string; id: string; tab: string; measure: string; rows: string; cols: string; freq: string; start: string; end: string; f: string; args: Record<string, string>; chart: boolean }
/** Tails of a saved view or copied link: "DSET LNGJ TAB=export ROWS=country M=t". */
export function viewTails(s: Omit<SavedView, "name">): string[] {
  const out = [s.id];
  const put = (k: string, v: string | undefined) => { if (v) out.push(`${k}=${v.replace(/\s+/g, "_")}`); };
  put("TAB", s.tab); put("M", s.measure); put("ROWS", s.rows); put("COLS", s.cols === "period" ? "" : s.cols); put("FREQ", s.freq); put("FROM", s.start); put("TO", s.end); put("F", s.f);
  for (const [k, v] of Object.entries(s.args)) put(`A.${k}`, v);
  if (s.chart) out.push("CHART");
  return out;
}

export function parseTails(tails: string[]): Partial<SavedView> & { args: Record<string, string> } {
  const out: any = { args: {} };
  if (tails[0] && !tails[0].includes("=")) out.id = tails[0].toUpperCase();
  for (const x of tails.slice(out.id ? 1 : 0)) {
    if (x.toUpperCase() === "CHART") { out.chart = true; continue; }
    const i = x.indexOf("=");
    if (i < 1) continue;
    const k = x.slice(0, i).toUpperCase(), v = x.slice(i + 1);
    if (k === "TAB") out.tab = v.toLowerCase();
    else if (k === "M") out.measure = v;
    else if (k === "ROWS") out.rows = v;
    else if (k === "COLS") out.cols = v;
    else if (k === "FREQ") out.freq = v.toUpperCase();
    else if (k === "FROM") out.start = v;
    else if (k === "TO") out.end = v;
    else if (k === "F") out.f = v;
    else if (k.startsWith("A.")) out.args[x.slice(2, i).toLowerCase()] = v;
  }
  return out;
}
