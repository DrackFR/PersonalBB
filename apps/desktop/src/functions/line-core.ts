// LINE: pure logic of the flow diagrams (layout, arrow geometry, hub balances, seasonal alignment). No DOM, no imports.

export type Label = [string, string];
export interface FlowNode { id: string; label: Label; x: number; y: number; side?: "L" | "R" | "C"; value?: number | null; sub?: string[]; edge?: string; legs?: any[]; codes?: string[]; [k: string]: any }
export interface FlowEdge {
  id: string; from: string; to: string; value: number | null; prev: number | null; chg: number | null; avg: number | null; changed: boolean; partial: boolean;
  missing: string[]; silent?: string[]; legs: any[]; note: Label | null; spark: (number | null)[]; sec: string | null; date?: string; usd?: number | null; name?: string | null; series?: string;
}
export interface Box { id: string; x: number; y: number; w: number; h: number }

/** Boxes of a "graph" page: node coordinates are grid units of the reference diagram. */
export function graphBoxes(nodes: FlowNode[], o = { w: 74, h: 50, dx: 168, dy: 112, pad: 14 }): { boxes: Map<string, Box>; width: number; height: number } {
  const boxes = new Map<string, Box>();
  for (const n of nodes) boxes.set(n.id, { id: n.id, x: o.pad + n.x * o.dx, y: o.pad + n.y * o.dy, w: o.w, h: o.h });
  const all = [...boxes.values()];
  return { boxes, width: Math.max(0, ...all.map((b) => b.x + b.w)) + o.pad, height: Math.max(0, ...all.map((b) => b.y + b.h)) + o.pad };
}

/** Boxes of a "pairs" page: left, centre and right columns, each spread over the height of the tallest. */
export function pairBoxes(nodes: FlowNode[], o = { w: 176, h: 18, gap: 4, width: 860, pad: 8 }): { boxes: Map<string, Box>; width: number; height: number } {
  const cols: Record<string, FlowNode[]> = { L: [], C: [], R: [] };
  for (const n of nodes) cols[n.side ?? (n.x ? "R" : "L")].push(n);
  for (const c of Object.values(cols)) c.sort((a, b) => a.y - b.y);
  const tall = Math.max(1, ...Object.values(cols).map((c) => c.length));
  const height = tall * (o.h + o.gap) + o.pad * 2;
  const xs: Record<string, number> = { L: o.pad, C: (o.width - o.w) / 2, R: o.width - o.w - o.pad };
  const boxes = new Map<string, Box>();
  for (const [side, list] of Object.entries(cols)) {
    const step = list.length ? (height - o.pad * 2) / list.length : 0;
    list.forEach((n, i) => boxes.set(n.id, { id: n.id, x: xs[side], y: o.pad + step * (i + 0.5) - o.h / 2, w: o.w, h: o.h }));
  }
  return { boxes, width: o.width, height };
}

/** Boxes of a "grid" page. */
export function gridBoxes(nodes: FlowNode[], o = { w: 150, h: 62, dx: 164, dy: 78, pad: 12 }): { boxes: Map<string, Box>; width: number; height: number } {
  return graphBoxes(nodes, o);
}

/** Where the segment from the centre of `b` towards (tx, ty) leaves the box. */
export function exitPoint(b: Box, tx: number, ty: number): [number, number] {
  const cx = b.x + b.w / 2, cy = b.y + b.h / 2;
  const dx = tx - cx, dy = ty - cy;
  if (!dx && !dy) return [cx, cy];
  const k = Math.min(dx ? b.w / 2 / Math.abs(dx) : Infinity, dy ? b.h / 2 / Math.abs(dy) : Infinity);
  return [cx + dx * k, cy + dy * k];
}

/** The drawn segment of an edge, box border to box border, in the direction gas actually flows (a negative net value
 *  points from the second node to the first). `lane` shifts parallel opposite edges apart. */
export function segment(a: Box, b: Box, value: number | null, lane = 0): { x1: number; y1: number; x2: number; y2: number; reversed: boolean } {
  const reversed = value != null && value < 0;
  const [s, e] = reversed ? [b, a] : [a, b];
  const [sx, sy] = exitPoint(s, e.x + e.w / 2, e.y + e.h / 2);
  const [ex, ey] = exitPoint(e, s.x + s.w / 2, s.y + s.h / 2);
  const len = Math.hypot(ex - sx, ey - sy) || 1;
  const ox = (-(ey - sy) / len) * lane, oy = ((ex - sx) / len) * lane;
  return { x1: sx + ox, y1: sy + oy, x2: ex + ox, y2: ey + oy, reversed };
}

/** Pairs of nodes joined by two edges (A to B and B to A) get lanes +/-7, so their arrows do not overlap. */
export function lanes(edges: FlowEdge[]): Map<string, number> {
  const count = new Map<string, number>();
  for (const e of edges) count.set([e.from, e.to].sort().join("\u0000"), (count.get([e.from, e.to].sort().join("\u0000")) ?? 0) + 1);
  return new Map(edges.map((e) => [e.id, (count.get([e.from, e.to].sort().join("\u0000")) ?? 1) > 1 ? 7 : 0]));
}

export interface HubRow { edge: FlowEdge; other: string; inflow: number | null }
/** Flows of one hub: positive = into the hub. The net is null when any flow is missing. */
export function hubRows(node: string, edges: FlowEdge[]): { rows: HubRow[]; net: number | null; inflow: number; outflow: number; missing: number } {
  const rows: HubRow[] = edges.filter((e) => e.from === node || e.to === node)
    .map((e) => ({ edge: e, other: e.from === node ? e.to : e.from, inflow: e.value == null ? null : e.to === node ? e.value : 0 - e.value }));
  rows.sort((a, b) => Math.abs(b.inflow ?? 0) - Math.abs(a.inflow ?? 0));
  const missing = rows.filter((r) => r.inflow == null).length;
  const inflow = rows.reduce((s, r) => s + Math.max(0, r.inflow ?? 0), 0), outflow = rows.reduce((s, r) => s + Math.max(0, -(r.inflow ?? 0)), 0);
  return { rows, net: missing || !rows.length ? null : inflow - outflow, inflow, outflow, missing };
}

/** "273.4 MCM/d", "0 MCM/d", "n/a" — the text on an arrow (always the size; the arrow gives the direction). */
export function flowText(value: number | null, unit: string, fmt: (v: number, d: number) => string, partial = false): string {
  if (value == null) return "n/a";
  const v = Math.abs(value);
  const s = v === 0 ? "0" : fmt(v, v >= 1000 ? 0 : v >= 100 ? 1 : v >= 1 ? 2 : 3);
  return `${s}${partial ? "*" : ""}${unit ? ` ${unit}` : ""}`;
}

/** Stroke width of an arrow on a "pairs" page. */
export const strokeOf = (value: number | null, max: number) => (value == null || !max ? 1 : 1 + 7 * Math.sqrt(Math.abs(value) / max));

/** One line per year on a common January to December axis: x = day of year (leap day merged into 28 Feb) or month index. */
export function seasonal(dates: string[], values: (number | null)[], years: number): { year: number; points: [number, number][] }[] {
  const by = new Map<number, [number, number][]>();
  dates.forEach((d, i) => {
    const v = values[i];
    if (v == null || d.length < 10) return;
    const y = Number(d.slice(0, 4)), m = Number(d.slice(5, 7)), day = Number(d.slice(8, 10));
    const base = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334][m - 1];
    const x = base + Math.min(day, m === 2 ? 28 : 31);
    if (!by.has(y)) by.set(y, []);
    const list = by.get(y)!;
    if (!list.length || list[list.length - 1][0] < x) list.push([x, v]);
  });
  return [...by.entries()].sort((a, b) => a[0] - b[0]).slice(-years).map(([year, points]) => ({ year, points }));
}

/** High / low / mean band per x of every year but the last. */
export function band(lines: { year: number; points: [number, number][] }[]): { x: number; hi: number; lo: number; avg: number }[] {
  const acc = new Map<number, number[]>();
  for (const l of lines.slice(0, -1)) for (const [x, v] of l.points) acc.set(x, [...(acc.get(x) ?? []), v]);
  return [...acc.entries()].sort((a, b) => a[0] - b[0]).map(([x, vs]) => ({ x, hi: Math.max(...vs), lo: Math.min(...vs), avg: vs.reduce((s, v) => s + v, 0) / vs.length }));
}

/** Date input of a page by frequency: the control's type and the text sent to the worker. */
export const dateKind = (freq: string): "date" | "month" | "number" => (freq === "M" ? "month" : freq === "A" ? "number" : "date");
