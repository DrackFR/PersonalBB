// ECTR core (no DOM): the screen state and its command-line tails, the worker queries of the five tabs, the N-column
// Sankey layout of "Value Added – Flows" (node stacking per column with gaps, one value scale for every column, links
// stacked at each node in the order of the node at their other end so they cross as little as possible, constant-width
// ribbons), label spreading, the ISIC code behind a node (click to filter), the industry picker tree, small chart
// arithmetic (nice ticks, HHI scale) and the equivalent pql / HTTP request of the </> dialog.
// Pure functions, so tests/ectr-core.test.ts runs them under node.
import { ribbon } from "./splc-core";

// ------------------------------------------------------------------ state and tails

export type Tab = "LATEST" | "HIST" | "CONC" | "VA" | "SECTORS";
/** The tab strip's order (the reference screen's). */
export const TABS: Tab[] = ["LATEST", "HIST", "CONC", "VA", "SECTORS"];
/** Command-line tokens that open a tab (the first one of each is what the tail writes). */
export const TAB_TOKENS: Record<string, Tab> = {
  VA: "VA", FLOWS: "VA", VAFLOWS: "VA", SANKEY: "VA",
  SECTORS: "SECTORS", VAS: "SECTORS", VASECTORS: "SECTORS",
  LATEST: "LATEST", LAST: "LATEST",
  HIST: "HIST", HISTORY: "HIST", HISTORICAL: "HIST",
  CONC: "CONC", CONCENTRATION: "CONC", HHI: "CONC",
};

/** The Sankey columns in the worker's fixed order. */
export const COLS = ["va", "vasec", "vaind", "exp", "ind", "expsec", "imp"] as const;
export type ColKey = typeof COLS[number];
export const DEFAULT_COLS: ColKey[] = ["va", "exp", "ind", "imp"];

export interface St {
  tab: Tab;
  /** Importer (VA, SECTORS) or reporter (LATEST, HIST, CONC). */
  a: string;
  /** Value-added country (VA, SECTORS) or partner (HIST). */
  b: string;
  /** Year of the open tab: a TiVA year (VA, SECTORS) or a BIMTS / IMF year (CONC); null = latest. */
  year: number | null;
  exp: string; ind: string; vas: string; top: number; cols: ColKey[];
  flow: "X" | "M" | "B"; freq: "A" | "Q" | "M";
  cflow: "X" | "M"; by: "partner" | "product"; src: "auto" | "bimts" | "imf"; ctop: number;
  ptop: number;
}

export const DEFAULTS: St = {
  tab: "VA", a: "USA", b: "CHN", year: null, exp: "ALL", ind: "GOODS", vas: "ALL", top: 5, cols: [...DEFAULT_COLS],
  flow: "X", freq: "A", cflow: "M", by: "partner", src: "auto", ctop: 25, ptop: 15,
};

const clampInt = (s: string, lo: number, hi: number, dflt: number) => {
  const n = Number.parseInt(s, 10);
  return Number.isFinite(n) ? Math.min(hi, Math.max(lo, n)) : dflt;
};

/** Tails → state. Grammar: [VA|SECTORS|LATEST|HIST|CONC] <importer|country> <va country|partner> [<year>] plus optional
 *  KEY:VALUE tokens (EXP, IND, VAS, TOP, COLS=va+exp+…, FLOW=X|M|B, FREQ=A|Q|M, CFLOW=X|M, BY=PARTNER|PRODUCT,
 *  SRC=AUTO|BIMTS|IMF, CTOP, PTOP). Unknown tokens are ignored. */
export function parseTails(tails: string[]): St {
  const st: St = { ...DEFAULTS, cols: [...DEFAULTS.cols] };
  const pos: string[] = [];
  for (const raw of tails) {
    const tok = String(raw).trim().toUpperCase();
    if (!tok) continue;
    const kv = /^([A-Z]+)[:=](.+)$/.exec(tok);
    if (kv) {
      const [, k, val] = kv;
      if (k === "EXP") st.exp = val;
      else if (k === "IND") st.ind = val;
      else if (k === "VAS") st.vas = val;
      else if (k === "TOP") st.top = clampInt(val, 1, 15, DEFAULTS.top);
      else if (k === "COLS") {
        const want = val.toLowerCase().split(/[+,.]/);
        const cols = COLS.filter((c) => want.includes(c));
        if (cols.length >= 2) st.cols = cols;
      } else if (k === "FLOW" && /^[XMB]$/.test(val)) st.flow = val as St["flow"];
      else if (k === "FREQ" && /^[AQM]$/.test(val)) st.freq = val as St["freq"];
      else if (k === "CFLOW" && /^[XM]$/.test(val)) st.cflow = val as St["cflow"];
      else if (k === "BY" && /^(PARTNER|PRODUCT)$/.test(val)) st.by = val.toLowerCase() as St["by"];
      else if (k === "SRC" && /^(AUTO|BIMTS|IMF)$/.test(val)) st.src = val.toLowerCase() as St["src"];
      else if (k === "CTOP") st.ctop = clampInt(val, 3, 250, DEFAULTS.ctop);
      else if (k === "PTOP") st.ptop = clampInt(val, 1, 60, DEFAULTS.ptop);
      continue;
    }
    if (TAB_TOKENS[tok]) { st.tab = TAB_TOKENS[tok]; continue; }
    if (/^\d{4}$/.test(tok)) { st.year = Number(tok); continue; }
    if (/^[A-Z0-9_]{1,12}$/.test(tok)) pos.push(tok);
  }
  if (pos[0]) st.a = pos[0];
  if (pos[1]) st.b = pos[1];
  return st;
}

/** State → tails: the tab, the two countries, the year, then only the KEY:VALUE tokens that differ from the defaults. */
export function toTails(st: St): string[] {
  const out: string[] = [st.tab, st.a, st.b];
  if (st.year != null) out.push(String(st.year));
  const d = DEFAULTS;
  if (st.exp !== d.exp) out.push(`EXP:${st.exp}`);
  if (st.ind !== d.ind) out.push(`IND:${st.ind}`);
  if (st.vas !== d.vas) out.push(`VAS:${st.vas}`);
  if (st.top !== d.top) out.push(`TOP:${st.top}`);
  if (st.cols.join("+") !== d.cols.join("+")) out.push(`COLS:${st.cols.join("+").toUpperCase()}`);
  if (st.flow !== d.flow) out.push(`FLOW:${st.flow}`);
  if (st.freq !== d.freq) out.push(`FREQ:${st.freq}`);
  if (st.cflow !== d.cflow) out.push(`CFLOW:${st.cflow}`);
  if (st.by !== d.by) out.push(`BY:${st.by.toUpperCase()}`);
  if (st.src !== d.src) out.push(`SRC:${st.src.toUpperCase()}`);
  if (st.ctop !== d.ctop) out.push(`CTOP:${st.ctop}`);
  if (st.ptop !== d.ptop) out.push(`PTOP:${st.ptop}`);
  return out;
}

/** The state after a tab change: the year only carries over between the two TiVA tabs. */
export function switchTab(st: St, tab: Tab): St {
  const tiva = (x: Tab) => x === "VA" || x === "SECTORS";
  return { ...st, tab, year: tiva(st.tab) && tiva(tab) ? st.year : null };
}

/** A reporting country for the customs tabs: an ISO3 code, else the default (aggregates and ALL have no customs data). */
export const reporterOf = (code: string, dflt = "USA") => (/^[A-Z]{3}$/.test(code) && code !== "ALL" ? code : dflt);
/** A partner for HIST: ISO3, EU or ALL. */
export const partnerOf = (code: string) => (code === "EU27_2020" || code === "EU27" ? "EU" : /^([A-Z]{3}|EU|ALL)$/.test(code) ? code : "CHN");

/** The state change of a click on a Sankey node's filter: a second click on the active filter resets it, except the
 *  exporter while the value-added country is "All" (the worker needs one of the two fixed); a value-added country
 *  chosen from "All" frees the exporter. null = nothing to do. */
export function clickPatch(st: St, f: { field: "a" | "b" | "exp" | "ind" | "vas"; value: string }): Partial<St> | null {
  if ((st as any)[f.field] === f.value) {
    if (f.field === "exp") return st.b === "ALL" ? null : { exp: "ALL" };
    if (f.field === "ind") return { ind: "GOODS" };
    if (f.field === "vas") return { vas: "ALL" };
    return null;
  }
  if (f.field === "b" && f.value !== "ALL" && st.b === "ALL") return { b: f.value, exp: "ALL" };
  return { [f.field]: f.value } as Partial<St>;
}

/** The state change of the Value Added Country picker: "All" with no exporter chosen keeps the current country as the
 *  exporter (the worker refuses both "All"). */
export function vaCountryPatch(st: St, x: string): Partial<St> {
  if (x === "ALL" && st.exp === "ALL") return { b: x, exp: st.b === "ALL" ? "CHN" : st.b };
  return { b: x };
}

/** The state change of the Exporter picker: "All" while the value-added country is "All" keeps the current exporter as
 *  the value-added country (the worker refuses both "All"). */
export function exporterPatch(st: St, x: string): Partial<St> {
  if (x === "ALL" && st.b === "ALL") return { exp: x, b: st.exp !== "ALL" ? st.exp : "CHN" };
  return { exp: x };
}

// ------------------------------------------------------------------ queries

export type Params = Record<string, string>;
export interface Query { path: string; params: Params }

export const qstr = (p: Params) => Object.entries(p).filter(([, v]) => v !== "" && v != null)
  .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`).join("&");
export const urlOf = (q: Query) => (qstr(q.params) ? `${q.path}?${qstr(q.params)}` : q.path);

/** The worker request of a tab. */
export function queryOf(st: St): Query {
  const year = st.year != null ? String(st.year) : "";
  switch (st.tab) {
    case "VA":
      return { path: "/api/econ/trade/va", params: { importer: st.a, va: st.b, exporter: st.exp, industry: st.ind, va_sector: st.vas,
                                                     top: String(st.top), year, cols: st.cols.join(",") } };
    case "SECTORS":
      return { path: "/api/econ/trade/vasectors", params: { importer: st.a, va: st.b === "ALL" ? "CHN" : st.b, exporter: st.exp, industry: st.ind,
                                                            va_sector: st.vas, top: String(Math.min(10, st.top)), year } };
    case "LATEST":
      return { path: "/api/econ/trade/latest", params: { country: reporterOf(st.a), top: String(st.ptop) } };
    case "HIST":
      return { path: "/api/econ/trade/history", params: { reporter: reporterOf(st.a), partner: partnerOf(st.b), flow: st.flow, freq: st.freq, rank: "10" } };
    case "CONC":
      return { path: "/api/econ/trade/concentration", params: { country: reporterOf(st.a), flow: st.cflow, year, by: st.by, source: st.src, top: String(st.ctop) } };
  }
}

/** The same request for a notebook: pql's worker transport (PBQuant Desktop) and plain HTTP. */
export function requestText(q: Query, base = "http://127.0.0.1:18100"): { url: string; pql: string; curl: string } {
  const p = Object.fromEntries(Object.entries(q.params).filter(([, v]) => v !== "" && v != null));
  const dict = Object.entries(p).map(([k, v]) => `\n    "${k}": "${v}",`).join("");
  const url = `${base}${urlOf(q)}`;
  return {
    url,
    pql: `import pql\npq = pql.Service()\nd = pq.transport.get("${q.path}", {${dict}${dict ? "\n" : ""}})\n# d["status"] == "loading": ask again after d["retry_ms"] ms`,
    curl: `curl "${url}"`,
  };
}

// ------------------------------------------------------------------ Sankey layout

export interface SkNode {
  id: string; col: string; code: string; label: string; label_pt?: string; value: number | null; share?: number | null;
  rank?: number | null; other?: boolean; members?: string[] | null; leaves?: string[] | null;
  /** "EU27 (other members)": the EU27 node without a chosen member; no area code stands for it, so no click. */
  rest?: boolean;
}
export interface SkLink { source: string; target: string; value: number | null }

export interface PNode extends SkNode {
  /** Column index in the layout, its x (left edge of the bar), bar width, top y and height. */
  ci: number; x: number; w: number; y: number; h: number;
  /** Centre of the node's label (after spreading) and its side of the bar. */
  ly: number; side: "right" | "left";
}
export interface PLink {
  source: PNode; target: PNode; value: number;
  /** Thickness and the centre y of the band at each end. */
  w: number; y0: number; y1: number; x0: number; x1: number; d: string;
}
export interface SankeyLayout { nodes: PNode[]; links: PLink[]; cols: { key: string; x: number; w: number }[]; k: number; top: number; bottom: number }

export interface SankeyOpts {
  width: number; height: number;
  /** Bar width (px); default ~1.7% of the width within 8-28 px. */
  nodeW?: number;
  /** Vertical gap between the nodes of one column; default ~4.5% of the height within 10-28 px. */
  gap?: number;
  /** Smallest bar height, so a tiny node stays visible (its links keep their true thickness). */
  minH?: number;
  /** Margins of the drawing (headers above, nothing below by default). */
  top?: number; bottom?: number;
  /** Label line height, for label spreading. */
  lineH?: number;
}

const pos = (v: number | null | undefined) => (typeof v === "number" && Number.isFinite(v) && v > 0 ? v : 0);

/** The column of each node, in the order given (unknown columns of the nodes follow the known ones). */
function columnsOf(nodes: SkNode[], colKeys: readonly string[]): string[] {
  const present = new Set(nodes.map((n) => n.col));
  const keys = colKeys.filter((k) => present.has(k));
  for (const n of nodes) if (!keys.includes(n.col)) keys.push(n.col);
  return keys;
}

/** Order inside a column: the worker's rank (by value, "Other" where its value puts it), else value descending. */
export function columnOrder(a: SkNode, b: SkNode): number {
  const ra = a.rank ?? null, rb = b.rank ?? null;
  if (ra != null && rb != null && ra !== rb) return ra - rb;
  return pos(b.value) - pos(a.value) || a.label.localeCompare(b.label);
}

/** N-column Sankey: one value scale `k` (px per unit) shared by every column, each column's block of bars centred
 *  vertically, links between columns stacked at both ends in the order of the node at the other end. */
export function layoutSankey(nodesIn: SkNode[], linksIn: SkLink[], colKeys: readonly string[], o: SankeyOpts): SankeyLayout {
  const W = Math.max(40, o.width), H = Math.max(40, o.height);
  const top = o.top ?? 0, bottom = o.bottom ?? 0;
  const avail = Math.max(10, H - top - bottom);
  const keys = columnsOf(nodesIn, colKeys);
  const nodeW = o.nodeW ?? Math.round(Math.min(28, Math.max(8, W * 0.017)));
  const byCol = keys.map((k) => nodesIn.filter((n) => n.col === k).sort(columnOrder));
  const most = Math.max(1, ...byCol.map((c) => c.length));
  let gap = o.gap ?? Math.min(28, Math.max(10, H * 0.045));
  if (most > 1) gap = Math.min(gap, (avail * 0.45) / (most - 1));
  const minH = o.minH ?? 2;
  const n = keys.length;
  const colX = keys.map((_, i) => (n > 1 ? (i * (W - nodeW)) / (n - 1) : 0));
  // scale: the fullest column fills the height
  const room = (c: SkNode[]) => Math.max(1, avail - gap * Math.max(0, c.length - 1));
  let k = Math.min(...byCol.map((c) => { const s = c.reduce((a, x) => a + pos(x.value), 0); return s > 0 ? room(c) / s : Infinity; }));
  if (!Number.isFinite(k) || k <= 0) k = 0;
  // bars lifted to minH take room from the others: shrink k until every column fits
  for (let it = 0; it < 12 && k > 0; it++) {
    let worst = 1;
    for (const c of byCol) {
      const big = c.filter((x) => pos(x.value) * k >= minH);
      const used = big.reduce((a, x) => a + pos(x.value) * k, 0) + (c.length - big.length) * minH;
      const free = room(c) - (c.length - big.length) * minH;
      if (used > room(c) + 0.01 && free > 0) worst = Math.min(worst, free / big.reduce((a, x) => a + pos(x.value) * k, 0));
    }
    if (worst >= 0.999) break;
    k *= worst;
  }
  const nodes: PNode[] = [];
  const byId = new Map<string, PNode>();
  byCol.forEach((c, ci) => {
    const hs = c.map((x) => Math.max(minH, pos(x.value) * k));
    const colH = hs.reduce((a, b) => a + b, 0) + gap * Math.max(0, c.length - 1);
    let y = top + Math.max(0, (avail - colH) / 2);
    c.forEach((x, i) => {
      const p: PNode = { ...x, ci, x: colX[ci], w: nodeW, y, h: hs[i], ly: y + hs[i] / 2, side: ci === n - 1 && n > 1 ? "left" : "right" };
      nodes.push(p);
      byId.set(p.id, p);
      y += hs[i] + gap;
    });
  });
  // links: forward only (left to right), positive values
  const links: PLink[] = [];
  for (const l of linksIn) {
    const s = byId.get(l.source), t = byId.get(l.target);
    const v = pos(l.value);
    if (!s || !t || !v || t.ci <= s.ci) continue;
    links.push({ source: s, target: t, value: v, w: v * k, y0: 0, y1: 0, x0: s.x + s.w, x1: t.x, d: "" });
  }
  const mid = (p: PNode) => p.y + p.h / 2;
  for (const p of nodes) {
    const out = links.filter((l) => l.source === p).sort((a, b) => mid(a.target) - mid(b.target) || a.target.ci - b.target.ci);
    const inn = links.filter((l) => l.target === p).sort((a, b) => mid(a.source) - mid(b.source) || a.source.ci - b.source.ci);
    const stack = (ls: PLink[], set: (l: PLink, y: number) => void) => {
      const sum = ls.reduce((a, l) => a + l.w, 0);
      let y = p.y + Math.max(0, (p.h - sum) / 2);
      for (const l of ls) { set(l, y + l.w / 2); y += l.w; }
    };
    stack(out, (l, y) => { l.y0 = y; });
    stack(inn, (l, y) => { l.y1 = y; });
  }
  for (const l of links) l.d = ribbon(l.x0, l.y0, l.x1, l.y1, Math.max(0.5, l.w));
  // labels: spread per column so they never overlap
  const lineH = o.lineH ?? 16;
  byCol.forEach((_, ci) => {
    const col = nodes.filter((p) => p.ci === ci);
    const ys = spreadLabels(col.map((p) => p.y + p.h / 2), lineH, top + lineH / 2, H - bottom - lineH / 2);
    col.forEach((p, i) => { p.ly = ys[i]; });
  });
  return { nodes, links, cols: keys.map((key, i) => ({ key, x: colX[i], w: nodeW })), k, top, bottom };
}

/** Label centres for wanted positions `ys` (any order) at least `gap` apart, kept within [lo, hi] when they fit:
 *  pushed down in order, then back up from the bottom. Returns them in the input order. */
export function spreadLabels(ys: number[], gap: number, lo: number, hi: number): number[] {
  const idx = ys.map((y, i) => [y, i] as const).sort((a, b) => a[0] - b[0]);
  const out = idx.map(([y]) => y);
  for (let i = 0; i < out.length; i++) out[i] = Math.max(out[i], i ? out[i - 1] + gap : lo);
  if (out.length && out[out.length - 1] > hi) {
    out[out.length - 1] = hi;
    for (let i = out.length - 2; i >= 0; i--) out[i] = Math.min(out[i], out[i + 1] - gap);
  }
  const res = new Array<number>(ys.length);
  idx.forEach(([, i], j) => { res[i] = out[j]; });
  return res;
}

/** The node ids linked to `id`, directly or through the chain of columns on each side (the node's flows): walking
 *  left from its sources and right from its targets. */
export function connected(id: string, links: { source: { id: string }; target: { id: string } }[]): Set<string> {
  const seen = new Set<string>([id]);
  const walk = (from: string, dir: "L" | "R") => {
    for (const l of links) {
      const [a, b] = dir === "R" ? [l.source.id, l.target.id] : [l.target.id, l.source.id];
      if (a === from && !seen.has(b)) { seen.add(b); walk(b, dir); }
    }
  };
  walk(id, "L");
  walk(id, "R");
  return seen;
}

// ------------------------------------------------------------------ TiVA codes

export interface Industry { code: string; label: string; label_pt: string; is_leaf: boolean; parent: string | null; group?: string | null;
                            broad?: string | null; leaves: string[] | null }

/** The TiVA activity code that covers exactly these leaves: the leaf itself, an aggregate of the codelist, GOODS or ALL;
 *  null when no single code does (then the node cannot become a filter). */
export function isicFor(leaves: string[] | null | undefined, inds: Industry[]): string | null {
  if (!leaves?.length) return null;
  // one code: only a code of the codelist (a display group such as ELEC is not one); unchecked before the list loads
  if (leaves.length === 1) return !inds.length || inds.some((i) => i.code === leaves[0]) ? leaves[0] : null;
  const key = [...leaves].sort().join(",");
  const all = inds.filter((i) => i.is_leaf).map((i) => i.code).sort();
  if (all.length && key === all.join(",")) return "ALL";
  const goods = all.filter((c) => /^[ABC]/.test(c));
  if (goods.length && key === goods.join(",")) return "GOODS";
  const skip = new Set(["_T", "BTE", "GTT", "INFO"]);
  for (const i of inds) if (!i.is_leaf && !skip.has(i.code) && i.leaves && [...i.leaves].sort().join(",") === key) return i.code;
  for (const i of inds) if (!i.is_leaf && i.code !== "_T" && i.leaves && [...i.leaves].sort().join(",") === key) return i.code;
  return null;
}

/** The leaves of a broad sector (AGR, MIN, MAN, UTL, CON, SRV) from the industries list. */
export const broadLeaves = (code: string, inds: Industry[]) => inds.filter((i) => i.is_leaf && i.broad === code).map((i) => i.code);

/** The ISIC filter behind a Sankey node: a country column gives the area, an industry column the TiVA code.
 *  Returns the state field to set and its value, or null ("Other", "EU27 (other members)", World, or no single code). */
export function filterOf(node: SkNode, inds: Industry[]): { field: "a" | "b" | "exp" | "ind" | "vas"; value: string } | null {
  if (node.other || node.code === "OTHER" || node.rest) return null;
  switch (node.col) {
    case "va": return { field: "b", value: node.code };
    case "exp": return { field: "exp", value: node.code };
    case "imp": return node.code === "W" ? { field: "a", value: "ALL" } : { field: "a", value: node.code };
    case "ind": { const c = isicFor(node.leaves ?? [node.code], inds); return c ? { field: "ind", value: c } : null; }
    case "vaind": { const c = isicFor(node.leaves ?? [node.code], inds); return c ? { field: "vas", value: c } : null; }
    case "expsec": { const c = isicFor(broadLeaves(node.code, inds), inds); return c ? { field: "ind", value: c } : null; }
    case "vasec": { const c = isicFor(broadLeaves(node.code, inds), inds); return c ? { field: "vas", value: c } : null; }
  }
  return null;
}

/** The industry pickers' list: the codelist tree under "_T" in its own order, with each entry's depth; the
 *  cross-cutting aggregates (industry ex. construction, services ex. extra-territorial, information industries) are left
 *  out, and so is the duplicate "Services" total (the picker has its own Services choice). */
export function industryTree(inds: Industry[]): { code: string; depth: number; label: string; label_pt: string; leaf: boolean }[] {
  const skip = new Set(["_T", "BTE", "FTT", "GTT", "INFO"]);
  const byCode = new Map(inds.map((i) => [i.code, i]));
  const depth = (i: Industry) => {
    let d = 0, p = i.parent;
    while (p && p !== "_T" && d < 6) { d++; p = byCode.get(p)?.parent ?? null; }
    return d;
  };
  return inds.filter((i) => !skip.has(i.code)).map((i) => ({ code: i.code, depth: depth(i), label: i.label, label_pt: i.label_pt, leaf: i.is_leaf }));
}

/** A long codelist label cut at a word boundary. */
export function shortLabel(s: string, max = 46): string {
  if (s.length <= max) return s;
  const cut = s.slice(0, max - 1);
  const sp = cut.lastIndexOf(" ");
  return `${(sp > max * 0.6 ? cut.slice(0, sp) : cut).replace(/[;,]$/, "")}…`;
}

// ------------------------------------------------------------------ texts

/** One half of a worker text "pt / en". Both halves may hold " / " themselves (a formula), so the separator is the
 *  middle one when their count is odd (else the first); the half comes back with a capital first letter. */
export function pickLang(msg: string | null | undefined, lang: "pt" | "en"): string {
  const s = String(msg ?? "");
  const at: number[] = [];
  for (let i = s.indexOf(" / "); i >= 0; i = s.indexOf(" / ", i + 3)) at.push(i);
  if (!at.length) return s;
  const i = at.length % 2 ? at[(at.length - 1) / 2] : at[0];
  const half = (lang === "en" ? s.slice(i + 3) : s.slice(0, i)).trim();
  return half ? half[0].toUpperCase() + half.slice(1) : s;
}

// ------------------------------------------------------------------ small chart arithmetic

/** The previous / next year of a list (sorted ascending); stays put at the ends; null (latest) counts as the last. */
export function stepYear(years: number[], cur: number | null, dir: -1 | 1): number | null {
  if (!years.length) return cur;
  const ys = [...years].sort((a, b) => a - b);
  const at = cur == null ? ys.length - 1 : ys.indexOf(cur) >= 0 ? ys.indexOf(cur) : ys.findIndex((y) => y > cur) - (dir > 0 ? 1 : 0);
  const i = Math.min(ys.length - 1, Math.max(0, (at < 0 ? ys.length - 1 : at) + dir));
  return ys[i];
}

/** Round axis ticks covering [lo, hi] (about `n` of them). */
export function niceTicks(lo: number, hi: number, n = 5): number[] {
  if (!Number.isFinite(lo) || !Number.isFinite(hi)) return [];
  if (lo === hi) { const d = Math.abs(lo) || 1; lo -= d / 2; hi += d / 2; }
  const span = hi - lo;
  const raw = span / Math.max(1, n);
  const p = 10 ** Math.floor(Math.log10(raw));
  const want = Math.max(1, n);
  const step = [1, 2, 2.5, 5, 10].map((m) => m * p).reduce((a, s) => (Math.abs(span / s - want) < Math.abs(span / a - want) ? s : a));
  const out: number[] = [];
  for (let v = Math.floor(lo / step) * step; v <= hi + step * 1e-9; v += step) out.push(Number(v.toPrecision(12)));
  if (out[out.length - 1] < hi) out.push(Number((out[out.length - 1] + step).toPrecision(12)));
  return out;
}

/** HHI bands (DOJ/FTC 2023 thresholds) and where a value sits on a 0-`max` strip, as a fraction. */
export const HHI_CUTS = [1000, 1800] as const;
export function hhiPos(h: number | null | undefined, max = 3000): number | null {
  if (h == null || !Number.isFinite(h)) return null;
  return Math.min(1, Math.max(0, h / max));
}
export function hhiBand(h: number | null | undefined): "unconcentrated" | "moderate" | "high" | null {
  if (h == null || !Number.isFinite(h)) return null;
  return h < HHI_CUTS[0] ? "unconcentrated" : h <= HHI_CUTS[1] ? "moderate" : "high";
}

/** Value in USD million → [number, unit] in mn / bn / tn (unit picked by size), for text like "325.6 bn". */
export function usdScale(vMn: number | null | undefined): [number, "mn" | "bn" | "tn"] | null {
  if (vMn == null || !Number.isFinite(vMn)) return null;
  const a = Math.abs(vMn);
  return a >= 1e6 ? [vMn / 1e6, "tn"] : a >= 1e3 ? [vMn / 1e3, "bn"] : [vMn, "mn"];
}

/** Period text for a chart axis: "2024", "2024-Q3", "2024-07" → a time the line chart accepts (first day). */
export function periodDate(p: string): string | null {
  let m = /^(\d{4})$/.exec(p);
  if (m) return `${m[1]}-01-01`;
  m = /^(\d{4})-?Q([1-4])$/.exec(p);
  if (m) return `${m[1]}-${String((Number(m[2]) - 1) * 3 + 1).padStart(2, "0")}-01`;
  m = /^(\d{4})-?M?(\d{2})$/.exec(p);
  if (m) return `${m[1]}-${m[2]}-01`;
  return null;
}

/** Fallback country list for the customs tabs while the reference list (meta) is unavailable. */
export const FALLBACK_COUNTRIES: { iso3: string; label: string; label_pt: string }[] = [
  ["ARG", "Argentina", "Argentina"], ["AUS", "Australia", "Austrália"], ["BRA", "Brazil", "Brasil"], ["CAN", "Canada", "Canadá"],
  ["CHL", "Chile", "Chile"], ["CHN", "China", "China"], ["DEU", "Germany", "Alemanha"], ["ESP", "Spain", "Espanha"],
  ["FRA", "France", "França"], ["GBR", "United Kingdom", "Reino Unido"], ["IND", "India", "Índia"], ["IDN", "Indonesia", "Indonésia"],
  ["ITA", "Italy", "Itália"], ["JPN", "Japan", "Japão"], ["KOR", "Korea", "Coreia do Sul"], ["MEX", "Mexico", "México"],
  ["NLD", "Netherlands", "Países Baixos"], ["RUS", "Russia", "Rússia"], ["SAU", "Saudi Arabia", "Arábia Saudita"],
  ["SGP", "Singapore", "Singapura"], ["CHE", "Switzerland", "Suíça"], ["TUR", "Türkiye", "Turquia"], ["TWN", "Chinese Taipei", "Taipé Chinesa"],
  ["USA", "US", "EUA"], ["VNM", "Vietnam", "Vietnã"], ["ZAF", "South Africa", "África do Sul"],
].map(([iso3, label, label_pt]) => ({ iso3, label, label_pt }));
