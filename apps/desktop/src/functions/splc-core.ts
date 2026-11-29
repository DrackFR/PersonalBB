// SPLC core (no DOM): the payload of GET /api/splc/<id> (worker splc.py), the filters of the screen, and the layout
// arithmetic of its views — top-N per role with a "+N more" rest, Sankey bands, chord arcs, the role mix of each sector
// and country. Pure functions, so tests/splc.test.ts runs them under node.

export type Role = "customer" | "supplier" | "partner" | "competitor" | "investor" | "investee";
export const ROLES: Role[] = ["customer", "supplier", "partner", "competitor", "investor", "investee"];
/** Sankey / tree sides: what flows into the company on the left, what it feeds or faces on the right. */
export const LEFT: Role[] = ["supplier", "investor"];
export const RIGHT: Role[] = ["customer", "partner", "competitor", "investee"];
/** Ownership roles: their values are stakes (a stock), not a year's flow, and get their own band scale. */
export const STAKE: Role[] = ["investor", "investee"];
/** Each role's colour: a categorical series token of design/tokens.css (both themes). */
export const ROLE_TOKEN: Record<Role, string> = {
  customer: "series-3", supplier: "series-6", partner: "series-7", competitor: "series-5", investor: "series-2", investee: "series-8",
};
export const ROLE_LABEL: Record<Role, [string, string, string, string]> = {  // pt one, pt many, en one, en many
  customer: ["Cliente", "Clientes", "Customer", "Customers"],
  supplier: ["Fornecedor", "Fornecedores", "Supplier", "Suppliers"],
  partner: ["Parceiro", "Parceiros", "Partner", "Partners"],
  competitor: ["Concorrente", "Concorrentes", "Competitor", "Competitors"],
  investor: ["Investidor", "Investidores", "Investor", "Investors"],
  investee: ["Investida", "Investidas", "Investee", "Investees"],
};
export const BASIS_LABEL: Record<string, [string, string]> = {
  xbrl: ["10-K/20-F (XBRL)", "10-K/20-F (XBRL)"], reverse: ["XBRL da contraparte", "Counterparty XBRL"], "13f": ["13F", "13F"],
  "13dg": ["13D/13G", "13D/13G"], fre: ["CVM FRE", "CVM FRE"], peer: ["Par de indústria", "Industry peer"], ai: ["IA · relatório", "AI · filing"],
  fixture: ["fixture", "fixture"],
};

export interface Evidence { kind: string; label?: string | null; url?: string | null; date?: string | null; quote?: string | null; detail?: string | null; note?: string | null; source?: string | null }
export interface Link {
  node: string; role: Role; basis: string; bases?: string[]; value_usd: number | null; value: number | null; ccy: string | null;
  pct: number | null; pct_of: string | null; scope: string | null; period: string | null; anonymous: boolean; what: string | null; evidence: Evidence[];
}
export interface Node {
  id: string; name: string | null; ticker: string | null; sector: string | null; industry: string | null; country: string | null;
  iso2: string | null; mcap_usd: number | null; revenue_usd: number | null; cik: number | null; anonymous: boolean;
}
export interface Target {
  ticker: string; market: string; name: string; display?: string | null; short?: string; sector?: string | null; industry?: string | null;
  country?: string | null; iso2?: string | null; mcap_usd?: number | null; revenue_usd?: number | null;
  filing?: { form?: string; url?: string; filed?: string; adsh?: string } | null;
}
export interface AiState { state: "ready" | "missing" | "disabled" | "running" | "error"; reason?: string; error?: string; model?: string | null; cost?: number | null; at?: string | null; kept?: number; dropped?: number; sources?: number; note?: string | string[] | null }
export interface Payload {
  ticker: string; state: "ready" | "building"; target?: Target; nodes?: Node[]; links?: Link[]; counts?: Record<Role, number>; total?: number;
  valued?: number; notes?: [string, string][]; errors?: string[]; ai?: AiState; built_at?: string; stale?: boolean; fixture?: boolean;
  building?: { step?: string; done?: number; total?: number; started?: number } | null; build_error?: string;
}

/** A link joined with its counterparty. */
export interface Row extends Link { n: Node }

export function rowsOf(p: Payload): Row[] {
  const byId = new Map((p.nodes ?? []).map((n) => [n.id, n]));
  return (p.links ?? []).filter((l) => ROLES.includes(l.role)).map((l) => ({
    ...l, n: byId.get(l.node) ?? { id: l.node, name: l.node, ticker: null, sector: null, industry: null, country: null, iso2: null,
                                   mcap_usd: null, revenue_usd: null, cik: null, anonymous: l.anonymous },
  }));
}

export interface Filter { perRole: number; minValue: number; roles: Role[]; unnamed: boolean; peers: boolean }
export const PER_ROLE = [5, 10, 20, 0];         // 0 = all
export const MIN_VALUES = [0, 1e8, 1e9, 1e10];  // US$; 0 = every link, valued or not
export const DEFAULT_FILTER: Filter = { perRole: 5, minValue: 0, roles: [...ROLES], unnamed: true, peers: true };

/** Links that pass the screen's filter (roles, unnamed counterparties, industry peers, minimum value). */
export function applyFilter(rows: Row[], f: Filter): Row[] {
  return rows.filter((r) => f.roles.includes(r.role) && (f.unnamed || !r.anonymous) && (f.peers || (r.bases ?? [r.basis]).some((b) => b !== "peer"))
    && (f.minValue <= 0 || (r.value_usd ?? 0) >= f.minValue));
}

/** Largest first: disclosed value, then market cap, then name. */
export function byWeight(a: Row, b: Row): number {
  return (b.value_usd ?? -1) - (a.value_usd ?? -1) || (b.n.mcap_usd ?? -1) - (a.n.mcap_usd ?? -1) || String(a.n.name).localeCompare(String(b.n.name));
}

export interface Group { role: Role; shown: Row[]; rest: Row[]; restValue: number; total: number }

/** Per role (in `order`): the `perRole` largest links (all when 0) and the rest, summed. Empty roles are left out. */
export function groupsOf(rows: Row[], perRole: number, order: Role[] = ROLES): Group[] {
  const out: Group[] = [];
  for (const role of order) {
    const xs = rows.filter((r) => r.role === role).sort(byWeight);
    if (!xs.length) continue;
    const k = perRole > 0 ? perRole : xs.length;
    const rest = xs.slice(k);
    out.push({ role, shown: xs.slice(0, k), rest, restValue: rest.reduce((s, r) => s + (r.value_usd ?? 0), 0), total: xs.length });
  }
  return out;
}

/** Band widths for values on one side: linear in value, unvalued and tiny links at `minW`, the sum within `avail`. */
export function bandWidths(values: (number | null)[], avail: number, minW = 2, maxW = Infinity): number[] {
  const n = values.length;
  if (!n) return [];
  const free = Math.max(0, avail - n * minW);
  const sum = values.reduce<number>((s, v) => s + (v && v > 0 ? v : 0), 0);
  const k = sum > 0 ? free / sum : 0;
  return values.map((v) => Math.min(maxW, minW + (v && v > 0 ? v * k : 0)));
}

export interface SNode { key: string; row: Row | null; group: Group; label: string; x: number; y: number; h: number; band: number; side: "L" | "R"; rest: boolean }
export interface SBand { node: SNode; x1: number; y1: number; x2: number; y2: number; w: number }
export interface SankeyLayout { nodes: SNode[]; bands: SBand[]; center: { x: number; y: number; w: number; h: number } }

/** Sankey: left / right columns of nodes (shown links, then a "+N more" node per role), bands to a centre bar where they
 *  stack in node order. Coordinates in a w × h box. */
export function sankeyLayout(groups: Group[], w: number, h: number, o: { pad?: number; colL?: number; colR?: number; maxBand?: number } = {}): SankeyLayout {
  const pad = o.pad ?? 18;
  const colL = o.colL ?? Math.round(w * 0.25), colR = o.colR ?? Math.round(w * 0.75), cx = Math.round(w / 2);
  const sides: Record<"L" | "R", { key: string; row: Row | null; group: Group; rest: boolean; value: number | null; label: string }[]> = { L: [], R: [] };
  for (const g of groups) {
    const side = LEFT.includes(g.role) ? "L" : "R";
    for (const r of g.shown) sides[side].push({ key: `${r.role}|${r.node}`, row: r, group: g, rest: false, value: r.value_usd, label: r.n.name ?? r.node });
    if (g.rest.length) sides[side].push({ key: `${g.role}|+`, row: null, group: g, rest: true, value: g.restValue || null, label: `+${g.rest.length}` });
  }
  const maxBand = o.maxBand ?? Math.max(4, h * 0.35);
  const avail = Math.max(40, h * 0.62);
  const nodes: SNode[] = [];
  const bands: SBand[] = [];
  const widths = { L: [] as number[], R: [] as number[] };
  // Flows (a year of sales or purchases) share one scale on both sides, so a dollar is as thick on the left as on the
  // right; stakes (investors, investees: a stock of value, often far larger) get a scale of their own whose largest
  // band is no thicker than the largest flow.
  const stake = (x: { group: Group }) => STAKE.includes(x.group.role);
  const val = (x: { value: number | null }) => (x.value && x.value > 0 ? x.value : 0);
  const kFlow = Math.min(...(["L", "R"] as const).map((s) => {
    const sum = sides[s].filter((x) => !stake(x)).reduce((a, x) => a + val(x), 0);
    return sum > 0 ? Math.max(0, avail - sides[s].length * 2) / sum : Infinity;
  }));
  const kf = Number.isFinite(kFlow) ? kFlow : 0;
  const flowW = (x: { value: number | null }) => Math.min(maxBand, 2 + val(x) * kf);
  const maxFlow = Math.max(0, ...[...sides.L, ...sides.R].filter((x) => !stake(x) && val(x) > 0).map(flowW));
  const maxStake = Math.max(0, ...[...sides.L, ...sides.R].filter(stake).map(val));
  let ks = maxStake > 0 ? ((maxFlow || maxBand * 0.5) - 2) / maxStake : 0;
  for (const s of ["L", "R"] as const) {
    const used = sides[s].filter((x) => !stake(x)).reduce((a, x) => a + flowW(x), 0) + sides[s].filter(stake).length * 2;
    const sum = sides[s].filter(stake).reduce((a, x) => a + val(x), 0);
    if (sum > 0) ks = Math.min(ks, Math.max(0, avail - used) / sum);
  }
  for (const s of ["L", "R"] as const) widths[s] = sides[s].map((x) => (stake(x) ? Math.min(maxBand, 2 + val(x) * ks) : flowW(x)));
  const bar = Math.max(widths.L.reduce((a, b) => a + b, 0), widths.R.reduce((a, b) => a + b, 0), 24);
  const top = (h - bar) / 2;
  for (const s of ["L", "R"] as const) {
    const xs = sides[s];
    const n = xs.length;
    const step = n > 1 ? (h - 2 * pad) / (n - 1) : 0;
    const used = widths[s].reduce((a, b) => a + b, 0);
    let stack = top + (bar - used) / 2;
    xs.forEach((x, i) => {
      const y = n > 1 ? pad + i * step : h / 2;
      const node: SNode = { key: x.key, row: x.row, group: x.group, label: x.label, x: s === "L" ? colL : colR, y, h: Math.max(4, widths[s][i]),
                            band: widths[s][i], side: s, rest: x.rest };
      nodes.push(node);
      const wdt = widths[s][i];
      bands.push({ node, x1: node.x, y1: y, x2: cx + (s === "L" ? -5 : 5), y2: stack + wdt / 2, w: wdt });
      stack += wdt;
    });
  }
  return { nodes, bands, center: { x: cx - 5, y: top, w: 10, h: bar } };
}

/** A band of constant width `w` from (x1, y1) to (x2, y2): two cubic Béziers closed into a ribbon. */
export function ribbon(x1: number, y1: number, x2: number, y2: number, w: number): string {
  const f = (n: number) => n.toFixed(1);
  const mx = (x1 + x2) / 2, a = w / 2;
  return `M${f(x1)},${f(y1 - a)} C${f(mx)},${f(y1 - a)} ${f(mx)},${f(y2 - a)} ${f(x2)},${f(y2 - a)} `
    + `L${f(x2)},${f(y2 + a)} C${f(mx)},${f(y2 + a)} ${f(mx)},${f(y1 + a)} ${f(x1)},${f(y1 + a)} Z`;
}

export interface CArc { key: string; row: Row | null; group: Group; label: string; a0: number; a1: number; rest: boolean }
export interface ChordLayout { target: { a0: number; a1: number }; arcs: CArc[]; ribbons: { arc: CArc; t0: number; t1: number }[] }

/** Chord: the company's arc (a share of the circle, centred at 3 o'clock) and one arc per shown link (and "+N more" per
 *  role), sized by value with a floor so unvalued links stay visible; each ribbon joins its slice of the company's arc to
 *  its counterparty's arc. Angles in radians, clockwise from 12 o'clock. */
export function chordLayout(groups: Group[], o: { targetShare?: number; gap?: number; floor?: number } = {}): ChordLayout {
  const TAU = Math.PI * 2;
  const share = o.targetShare ?? 0.3, gap = o.gap ?? 0.012;
  const items: { key: string; row: Row | null; group: Group; label: string; v: number | null; rest: boolean }[] = [];
  for (const g of groups) {
    for (const r of g.shown) items.push({ key: `${r.role}|${r.node}`, row: r, group: g, label: r.n.name ?? r.node, v: r.value_usd, rest: false });
    if (g.rest.length) items.push({ key: `${g.role}|+`, row: null, group: g, label: `+${g.rest.length}`, v: g.restValue || null, rest: true });
  }
  const tSpan = TAU * share;
  const t0 = Math.PI / 2 - tSpan / 2, t1 = Math.PI / 2 + tSpan / 2;
  const span = TAU - tSpan - gap * (items.length + 1);
  // stakes on their own scale (as in the Sankey): the largest one counts as much as the largest flow
  const isStake = (x: { group: Group }) => STAKE.includes(x.group.role);
  const raw = items.map((x) => (x.v && x.v > 0 ? x.v : 0));
  const maxFlow = Math.max(0, ...raw.filter((_, i) => !isStake(items[i])));
  const maxStake = Math.max(0, ...raw.filter((_, i) => isStake(items[i])));
  const ks = maxStake > 0 && maxFlow > 0 && maxStake > maxFlow ? maxFlow / maxStake : 1;
  const vals = raw.map((v, i) => (isStake(items[i]) ? v * ks : v));
  const total = vals.reduce((a, b) => a + b, 0);
  const floorW = o.floor ?? (items.length ? Math.min(0.5, (span / items.length) * 0.35) : 0);
  const freeSpan = Math.max(0, span - floorW * items.length);
  const arcs: CArc[] = [];
  let a = t1 + gap;
  items.forEach((x, i) => {
    const w = floorW + (total > 0 ? (vals[i] / total) * freeSpan : freeSpan / Math.max(1, items.length));
    arcs.push({ key: x.key, row: x.row, group: x.group, label: x.label, a0: a, a1: a + w, rest: x.rest });
    a += w + gap;
  });
  // the company's arc is split in the same proportions, in reverse so ribbons do not cross more than needed
  const sizes = arcs.map((c) => c.a1 - c.a0);
  const sum = sizes.reduce((s, x) => s + x, 0) || 1;
  const ribbons: ChordLayout["ribbons"] = [];
  let b = t1;
  arcs.forEach((c, i) => {
    const w = (sizes[i] / sum) * (t1 - t0);
    ribbons.push({ arc: c, t0: b - w, t1: b });
    b -= w;
  });
  return { target: { a0: t0, a1: t1 }, arcs, ribbons };
}

/** Point at angle a (clockwise from 12 o'clock) on radius r around (cx, cy). */
export const polar = (cx: number, cy: number, r: number, a: number): [number, number] => [cx + r * Math.sin(a), cy - r * Math.cos(a)];

export function arcPath(cx: number, cy: number, r0: number, r1: number, a0: number, a1: number): string {
  const f = (n: number) => n.toFixed(2);
  const large = a1 - a0 > Math.PI ? 1 : 0;
  const [x0, y0] = polar(cx, cy, r1, a0), [x1, y1] = polar(cx, cy, r1, a1), [x2, y2] = polar(cx, cy, r0, a1), [x3, y3] = polar(cx, cy, r0, a0);
  return `M${f(x0)},${f(y0)} A${f(r1)},${f(r1)} 0 ${large} 1 ${f(x1)},${f(y1)} L${f(x2)},${f(y2)} A${f(r0)},${f(r0)} 0 ${large} 0 ${f(x3)},${f(y3)} Z`;
}

/** Chord ribbon between [s0, s1] and [d0, d1] on radius r, through the centre. */
export function chordPath(cx: number, cy: number, r: number, s0: number, s1: number, d0: number, d1: number): string {
  const f = (n: number) => n.toFixed(2);
  const [ax, ay] = polar(cx, cy, r, s0), [bx, by] = polar(cx, cy, r, s1), [qx, qy] = polar(cx, cy, r, d0), [px, py] = polar(cx, cy, r, d1);
  const ls = s1 - s0 > Math.PI ? 1 : 0, ld = d1 - d0 > Math.PI ? 1 : 0;
  return `M${f(ax)},${f(ay)} A${f(r)},${f(r)} 0 ${ls} 1 ${f(bx)},${f(by)} Q${f(cx)},${f(cy)} ${f(qx)},${f(qy)} `
    + `A${f(r)},${f(r)} 0 ${ld} 1 ${f(px)},${f(py)} Q${f(cx)},${f(cy)} ${f(ax)},${f(ay)} Z`;
}

export interface Mix { key: string; label: string; n: number; value: number; roles: Record<Role, number>; rows: Row[] }

function mixBy(rows: Row[], keyOf: (r: Row) => [string, string] | null): Mix[] {
  const m = new Map<string, Mix>();
  for (const r of rows) {
    const k = keyOf(r);
    if (!k) continue;
    const cur = m.get(k[0]) ?? { key: k[0], label: k[1], n: 0, value: 0, roles: Object.fromEntries(ROLES.map((x) => [x, 0])) as Record<Role, number>, rows: [] };
    cur.n += 1;
    cur.value += r.value_usd ?? 0;
    cur.roles[r.role] += 1;
    cur.rows.push(r);
    m.set(k[0], cur);
  }
  return [...m.values()].sort((a, b) => b.n - a.n || b.value - a.value || a.label.localeCompare(b.label));
}

/** Links by counterparty sector ("Unclassified" when unknown), most links first. */
export const sectorMix = (rows: Row[], unknown = "Unclassified") => mixBy(rows, (r) => [r.n.sector || "~", r.n.sector || unknown]);
/** Links by counterparty HQ country (iso2); links without one are left out (count them with `rows.length`). */
export const countryMix = (rows: Row[]) => mixBy(rows, (r) => (r.n.iso2 ? [r.n.iso2, r.n.country || r.n.iso2] : null));

/** Role shares of a mix, largest first, for striped fills: [[role, share]]. */
export function roleShares(m: Mix): [Role, number][] {
  return ROLES.filter((r) => m.roles[r] > 0).map((r) => [r, m.roles[r] / m.n] as [Role, number]).sort((a, b) => b[1] - a[1]);
}

/** "$60.0B", "$812M", "$4.1T", "—". */
export function usd(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return "—";
  const a = Math.abs(v);
  const [d, s] = a >= 1e12 ? [1e12, "T"] : a >= 1e9 ? [1e9, "B"] : a >= 1e6 ? [1e6, "M"] : a >= 1e3 ? [1e3, "K"] : [1, ""];
  const x = v / d;
  return `$${x.toFixed(Math.abs(x) >= 100 || !s ? 0 : 1)}${s}`;
}

/** The UI security id of a worker id: B3 and .US stay, any other listing goes through Yahoo ("2330.TW" → "2330.TW.YF"). */
export function uiSec(id: string | null | undefined): string | null {
  if (!id) return null;
  if (/^[A-Z]{4}\d{1,2}[A-Z]?$/.test(id) || id.endsWith(".US")) return id;
  return /^[A-Z0-9^][A-Z0-9.\-]*\.[A-Z]{1,3}$/.test(id) ? `${id.replace(/^\^/, "IDX_").replace(/=/g, "_")}.YF` : null;
}

/** Equirectangular projection of the map (lon, lat in tenths of a degree) into a w × h box cropped to lat −58…84. */
export function project(lon10: number, lat10: number, w: number, h: number): [number, number] {
  const top = 84, bottom = -58;
  return [((lon10 / 10 + 180) / 360) * w, ((top - lat10 / 10) / (top - bottom)) * h];
}

/** SVG path of a country's rings (flat [x0, y0, x1, y1…] lists in tenths of a degree). Rings crossing the antimeridian
 *  are split where a step jumps more than half the map. */
export function ringsPath(rings: number[][], w: number, h: number): string {
  let d = "";
  for (const r of rings) {
    let prev: number | null = null;
    for (let i = 0; i < r.length; i += 2) {
      const [x, y] = project(r[i], r[i + 1], w, h);
      const jump = prev !== null && Math.abs(x - prev) > w / 2;
      d += `${i === 0 || jump ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
      prev = x;
    }
    d += "Z";
  }
  return d;
}

/** Bounding box of a country's rings in map coordinates (for striped fills and zoom). */
export function ringsBox(rings: number[][], w: number, h: number): { x: number; y: number; w: number; h: number } {
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const r of rings) {
    for (let i = 0; i < r.length; i += 2) {
      const [x, y] = project(r[i], r[i + 1], w, h);
      x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y);
    }
  }
  return { x: x0, y: y0, w: Math.max(0, x1 - x0), h: Math.max(0, y1 - y0) };
}

/** 3D force layout (no DOM): node 0 is the company, pinned at the origin; springs along links, repulsion between all
 *  nodes, a mild pull to the centre. Returns positions [x, y, z] per node. Deterministic for a given `seed`. */
export function forceLayout(n: number, edges: [number, number, number][], iters = 260, seed = 7): [number, number, number][] {
  let s = seed;
  const rand = () => ((s = (s * 16807) % 2147483647) / 2147483647) - 0.5;
  const p: [number, number, number][] = Array.from({ length: n }, (_, i) => (i === 0 ? [0, 0, 0] : [rand() * 200, rand() * 200, rand() * 200]));
  const v = p.map(() => [0, 0, 0]);
  for (let it = 0; it < iters; it++) {
    const cool = 1 - it / iters;
    const f = p.map(() => [0, 0, 0]);
    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        const dx = p[i][0] - p[j][0], dy = p[i][1] - p[j][1], dz = p[i][2] - p[j][2];
        const d2 = dx * dx + dy * dy + dz * dz + 1;
        const k = 2400 / d2;
        const d = Math.sqrt(d2);
        f[i][0] += (dx / d) * k; f[i][1] += (dy / d) * k; f[i][2] += (dz / d) * k;
        f[j][0] -= (dx / d) * k; f[j][1] -= (dy / d) * k; f[j][2] -= (dz / d) * k;
      }
    }
    for (const [a, b, len] of edges) {
      const dx = p[b][0] - p[a][0], dy = p[b][1] - p[a][1], dz = p[b][2] - p[a][2];
      const d = Math.sqrt(dx * dx + dy * dy + dz * dz) || 1;
      const k = (d - len) * 0.04;
      f[a][0] += (dx / d) * k; f[a][1] += (dy / d) * k; f[a][2] += (dz / d) * k;
      f[b][0] -= (dx / d) * k; f[b][1] -= (dy / d) * k; f[b][2] -= (dz / d) * k;
    }
    for (let i = 1; i < n; i++) {
      for (let c = 0; c < 3; c++) {
        f[i][c] -= p[i][c] * 0.002;
        v[i][c] = (v[i][c] + f[i][c]) * 0.6;
        p[i][c] += Math.max(-12, Math.min(12, v[i][c])) * (0.3 + cool);
      }
    }
  }
  return p;
}
