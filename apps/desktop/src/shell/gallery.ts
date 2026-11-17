// Function gallery ("Menu de Funções"): a full-window sheet with a thumbnail card for every registered function,
// grouped by category chips and filtered as you type. Click runs in the active panel, Shift/Ctrl/middle click or the
// "+" corner button opens a new panel. Thumbnails are inline SVG pictograms of the function's output, generated
// deterministically from the function name (no images, no randomness), painted with the design tokens (var(--…) in
// the SVG attributes), so they follow the theme without being redrawn.
// Recipes (panels.ts RECIPES: ready workspaces of linked panels for a common task) lead the browsing view when the host
// can open workspaces, and follow the function matches when filtering.
import { hasFullHelp, loadHelp, registry } from "../command";
import { t } from "../format";
import { RECIPES, type Recipe } from "../panels";
import type { FnDef } from "../types";
import { el } from "../ui";
import { TEMPLATES, templateFns, type Template } from "../wstemplates";
import { isInternal } from "./internalfn";
import "./gallery.css";

export interface GalleryHost {
  run(cmd: string, opts?: { newPanel?: boolean }): void;
  activeSecurity(): string | undefined;
  /** Open a workspace by name (the recipe cards); without it the gallery shows functions only. */
  openWorkspace?(name: string): void;
  /** Open a workspace template by key (wstemplates.ts; the "by task" cards): it builds a new workspace, asking for a ticker when it needs one. */
  openTemplate?(key: string): void;
}

// ---------------------------------------------------------------- categories

type Cat = "market" | "charts" | "company" | "quant" | "risk" | "macro" | "news" | "tools";
const CATS: [Cat, string, string][] = [
  ["market", "Mercado", "Markets"],
  ["charts", "Gráficos", "Charts"],
  ["company", "Empresa", "Company"],
  ["quant", "Quant", "Quant"],
  ["risk", "Risco e Carteira", "Risk & Portfolio"],
  ["macro", "Juros e Macro", "Rates & Macro"],
  ["news", "Notícias e IA", "News & AI"],
  ["tools", "Ferramentas", "Tools"],
];

/** Pictogram kinds a thumbnail can draw. */
type Pic = "line" | "area" | "candles" | "bars" | "table" | "heat" | "scatter" | "curve" | "big" | "donut" | "news"
  | "chat" | "map" | "clock" | "calendar" | "grid" | "code" | "doc" | "tree" | "hist" | "matrix" | "gauge" | "list"
  | "people" | "waterfall" | "bands" | "volhist" | "phase" | "regime" | "quotes" | "quadrant" | "cone" | "lanes";

/** name -> [category, pictogram]. Anything registered but missing here falls into Ferramentas with a table thumbnail
 *  (unmappedFunctions() lists those, so a new function shows up as a gap rather than silently). */
const MAP: Record<string, [Cat, Pic]> = {
  // Mercado: monitors, movers, listed instruments
  W: ["market", "table"], MOST: ["market", "bars"], WEI: ["market", "table"], MMAP: ["market", "tree"],
  GMM: ["market", "heat"], CRYPTO: ["market", "list"], CROSS: ["market", "matrix"], GLCO: ["market", "heat"],
  FUT: ["market", "curve"], OPT: ["market", "table"], FII: ["market", "big"], FIIS: ["market", "list"],
  FUND: ["market", "big"], FUNDS: ["market", "list"], MEMB: ["market", "donut"], HP: ["market", "table"],
  COT: ["market", "quotes"],
  // Gráficos
  CHART: ["charts", "candles"], SERIES: ["charts", "line"], CGRID: ["charts", "grid"], GD: ["charts", "area"],
  SEAS: ["charts", "bars"], TRA: ["charts", "line"],
  // Empresa: fundamentals, filings, holders, valuation
  DESC: ["company", "doc"], FIN: ["company", "table"], DIV: ["company", "bars"], DOCS: ["company", "doc"],
  COMP: ["company", "table"], EST: ["company", "bars"], ERN: ["company", "calendar"], INS: ["company", "list"],
  HDS: ["company", "donut"], WACC: ["company", "big"], DCF: ["company", "waterfall"], RELS: ["company", "tree"],
  SI: ["company", "area"], SCREEN: ["company", "table"], DVDCAL: ["company", "calendar"], RATG: ["company", "list"],
  // Quant: statistics, factor research, back-tests
  BETA: ["quant", "scatter"], CORR: ["quant", "matrix"], FACT: ["quant", "line"], BTST: ["quant", "area"],
  PORTOPT: ["quant", "scatter"], EVTS: ["quant", "bands"], OBT: ["quant", "hist"], HIVG: ["quant", "bands"],
  NB: ["quant", "code"], GARCH: ["quant", "volhist"], VOLS: ["quant", "phase"], REGM: ["quant", "regime"],
  VCON: ["quant", "cone"], RMAP: ["quant", "lanes"], RRG: ["quant", "quadrant"], CORM: ["quant", "matrix"],
  ANOM: ["quant", "table"], DRAW: ["quant", "gauge"],
  PAIR: ["quant", "bands"], HYPO: ["quant", "hist"], RBT: ["quant", "area"], IVS: ["quant", "heat"],
  FCTR: ["quant", "line"],
  // Risco e Carteira
  PORT: ["risk", "donut"], LEDGER: ["risk", "list"], PERF: ["risk", "area"], RISK: ["risk", "gauge"],
  ATTR: ["risk", "waterfall"], EXPO: ["risk", "bars"], SCEN: ["risk", "waterfall"],
  VTGT: ["risk", "bars"], TESE: ["risk", "doc"], DECI: ["risk", "list"],
  // Juros e Macro
  MACRO: ["macro", "line"], CURVE: ["macro", "curve"], YIELDS: ["macro", "bars"], FOCUS: ["macro", "line"],
  ECON: ["macro", "table"], CAL: ["macro", "calendar"], CALC: ["macro", "code"], WIRP: ["macro", "bars"],
  SWAP: ["macro", "curve"], CENB: ["macro", "big"], VINT: ["macro", "bands"], BOND: ["macro", "curve"],
  TD: ["macro", "curve"], DEB: ["macro", "table"], CYCL: ["macro", "quadrant"], INFL: ["macro", "heat"],
  CRED: ["macro", "bars"], USD: ["macro", "line"], LIQ: ["macro", "area"], FLOW: ["macro", "bars"],
  // Notícias e IA (and alternative data)
  NEWS: ["news", "news"], CN: ["news", "news"], ASK: ["news", "chat"], ALRT: ["news", "news"], SALT: ["news", "gauge"],
  NSE: ["news", "doc"], TRNS: ["news", "doc"], AIR: ["news", "map"], SHIP: ["news", "map"], KRNS: ["news", "map"], REIA: ["quant", "bands"], ERA: ["risk", "donut"],
  // Ferramentas / Sistema
  HELP: ["tools", "doc"], LAST: ["tools", "list"], IMPORT: ["tools", "code"], FONTS: ["tools", "doc"],
  STATUS: ["tools", "gauge"], SOURCES: ["tools", "list"], USERS: ["tools", "people"], FLDS: ["tools", "table"],
  XL: ["tools", "grid"], QL: ["tools", "code"], SNAP: ["tools", "doc"], APIDOC: ["tools", "code"],
  CLOCK: ["tools", "clock"],
};

export { isInternal }; // defined in internalfn.ts (the command search imports it without loading this chunk)

/** One entry per user-facing function, sorted by name. */
function functions(): FnDef[] {
  return [...new Map([...registry.values()].map((d) => [d.name, d])).values()]
    .filter((d) => !isInternal(d))
    .sort((a, b) => a.name.localeCompare(b.name));
}

/** Registered user-facing functions with no category mapping (they land in Ferramentas). */
export function unmappedFunctions(): string[] {
  return functions().filter((d) => !MAP[d.name]).map((d) => d.name);
}

const catOf = (d: FnDef): Cat => MAP[d.name]?.[0] ?? "tools";
const picOf = (d: FnDef): Pic => MAP[d.name]?.[1] ?? "table";

// ---------------------------------------------------------------- thumbnails

const W = 150, H = 80;
const C = { up: "var(--up)", down: "var(--down)", acc: "var(--series-2)", vio: "var(--series-4)", blue: "var(--series-1)", amber: "var(--series-7)",
  grid: "var(--chart-grid)", ink: "var(--border-strong)", text: "var(--text-faint)", hi: "var(--text-secondary)",
  well: "var(--bg-active)", tint: "var(--warn-soft)", box: "var(--bg-panel)", vol: "var(--chart-volume)", mark: "color-mix(in srgb, var(--on-heat) 60%, transparent)" };

/** FNV-1a hash of the name, so each thumbnail differs but is the same on every open. */
function hash(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619);
  return h >>> 0;
}
/** Deterministic PRNG (mulberry32) seeded by the name hash. */
function rng(seed: number) {
  let a = seed || 1;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let r = Math.imul(a ^ (a >>> 15), 1 | a);
    r = (r + Math.imul(r ^ (r >>> 7), 61 | r)) ^ r;
    return ((r ^ (r >>> 14)) >>> 0) / 4294967296;
  };
}
const f1 = (n: number) => (Math.round(n * 10) / 10).toString();
/** Random walk of n points scaled into [top, bottom]. */
function walk(r: () => number, n: number, top: number, bottom: number, drift = 0): number[] {
  const v: number[] = [0];
  for (let i = 1; i < n; i++) v.push(v[i - 1] + (r() - 0.5 + drift));
  const lo = Math.min(...v), hi = Math.max(...v), span = hi - lo || 1;
  return v.map((x) => bottom - ((x - lo) / span) * (bottom - top));
}
const pts = (ys: number[], x0 = 8, x1 = W - 8) => ys.map((y, i) => `${f1(x0 + (i * (x1 - x0)) / (ys.length - 1))},${f1(y)}`).join(" ");
const rect = (x: number, y: number, w: number, h: number, fill: string, extra = "") =>
  `<rect x="${f1(x)}" y="${f1(y)}" width="${f1(Math.max(w, 0.5))}" height="${f1(Math.max(h, 0.5))}" fill="${fill}"${extra}/>`;
const line = (x1: number, y1: number, x2: number, y2: number, stroke: string, w = 1) =>
  `<line x1="${f1(x1)}" y1="${f1(y1)}" x2="${f1(x2)}" y2="${f1(y2)}" stroke="${stroke}" stroke-width="${w}"/>`;
/** Faint horizontal grid lines, as on every chart panel. */
const hgrid = (n = 3) => Array.from({ length: n }, (_, i) => line(6, 14 + (i * (H - 22)) / (n - 1), W - 6, 14 + (i * (H - 22)) / (n - 1), C.grid)).join("");
/** Little header strip like a panel title: a short label bar plus a coloured value. */
const header = (r: () => number, color = C.acc) => rect(8, 5, 22 + r() * 18, 3, C.ink, ` rx="1"`) + rect(W - 30, 5, 22, 3, color, ` rx="1"`);
/** A text line placeholder. */
const bar = (x: number, y: number, w: number, color = C.ink) => rect(x, y, w, 2.6, color, ` rx="1.3"`);
const pick = <T,>(r: () => number, xs: T[]) => xs[Math.floor(r() * xs.length) % xs.length];

function draw(pic: Pic, r: () => number): string {
  const accent = pick(r, [C.acc, C.up, C.vio, C.blue]);
  switch (pic) {
    case "line": {
      const a = walk(r, 32, 16, H - 10, 0.05), b = walk(r, 32, 22, H - 8, -0.02);
      return hgrid() + `<polyline points="${pts(b)}" fill="none" stroke="${C.blue}" stroke-width="1" opacity=".7"/>`
        + `<polyline points="${pts(a)}" fill="none" stroke="${accent === C.blue ? C.acc : accent}" stroke-width="1.4"/>`;
    }
    case "area": {
      const a = walk(r, 40, 14, H - 12, 0.08);
      const up = a[a.length - 1] < a[0];
      const col = up ? C.up : C.down;
      return hgrid() + `<polygon points="8,${H - 6} ${pts(a)} ${W - 8},${H - 6}" fill="${col}" opacity=".18"/>`
        + `<polyline points="${pts(a)}" fill="none" stroke="${col}" stroke-width="1.3"/>`;
    }
    case "candles": {
      const n = 22, ys = walk(r, n + 1, 18, H - 14, 0.06);
      let s = hgrid();
      for (let i = 0; i < n; i++) {
        const x = 10 + i * ((W - 20) / n), o = ys[i], c = ys[i + 1], up = c < o, col = up ? C.up : C.down;
        const top = Math.min(o, c) - 2 - r() * 4, bot = Math.max(o, c) + 2 + r() * 4;
        s += line(x + 2, top, x + 2, bot, col) + rect(x, Math.min(o, c), 4, Math.abs(o - c) + 0.8, col);
      }
      for (let i = 0; i < n; i++) s += rect(10 + i * ((W - 20) / n), H - 6 - r() * 7, 4, 7, C.vol);
      return s;
    }
    case "bars": {
      const n = 14 + Math.floor(r() * 6), bw = (W - 16) / n;
      let s = line(6, H / 2 + 6, W - 6, H / 2 + 6, C.ink);
      for (let i = 0; i < n; i++) {
        const v = (r() - 0.35) * 2, h = Math.abs(v) * 24, col = v >= 0 ? C.up : C.down;
        s += rect(8 + i * bw + 1, v >= 0 ? H / 2 + 6 - h : H / 2 + 6, bw - 2, h, col, ` opacity=".85"`);
      }
      return header(r) + s;
    }
    case "table": {
      let s = header(r) + rect(6, 12, W - 12, 6, C.well);
      for (let i = 0; i < 7; i++) {
        const y = 21 + i * 8;
        s += bar(10, y, 22 + r() * 12, C.acc) + bar(52, y, 18 + r() * 8, C.hi);
        const v = r() - 0.45;
        s += bar(92, y, 16, v >= 0 ? C.up : C.down) + bar(118, y, 20, v >= 0 ? C.up : C.down);
      }
      return s;
    }
    case "list": {
      let s = header(r);
      for (let i = 0; i < 7; i++) {
        const y = 15 + i * 9;
        s += `<circle cx="11" cy="${y + 1.3}" r="1.8" fill="${pick(r, [C.up, C.down, C.acc])}"/>` + bar(17, y, 28 + r() * 16, C.hi) + bar(78, y, 18 + r() * 20);
        s += `<polyline points="${pts(walk(r, 8, y - 2, y + 4), 122, 144)}" fill="none" stroke="${C.blue}" stroke-width=".9"/>`;
      }
      return s;
    }
    case "heat": {
      let s = header(r);
      const cols = 6, rows = 4, cw = (W - 14) / cols, rh = (H - 18) / rows;
      for (let j = 0; j < rows; j++) for (let i = 0; i < cols; i++) {
        const v = r() - 0.5, col = v >= 0 ? C.up : C.down;
        s += rect(7 + i * cw, 13 + j * rh, cw - 2, rh - 2, col, ` opacity="${f1(0.25 + Math.abs(v) * 1.3)}" rx="1.5"`);
        s += bar(10 + i * cw, 16 + j * rh, cw * 0.5, C.mark);
      }
      return s;
    }
    case "tree": {
      // Squarified-ish treemap: split the box recursively by deterministic ratios.
      let s = "";
      const box = (x: number, y: number, w: number, h: number, d: number) => {
        if (d === 0 || w < 14 || h < 10) {
          const v = r() - 0.5;
          s += rect(x + 0.5, y + 0.5, w - 1, h - 1, v >= 0 ? C.up : C.down, ` opacity="${f1(0.3 + Math.abs(v) * 1.2)}" rx="1"`);
          if (w > 22 && h > 12) s += bar(x + 3, y + 3, Math.min(w - 6, 16), C.mark);
          return;
        }
        const k = 0.35 + r() * 0.3;
        if (w >= h) { box(x, y, w * k, h, d - 1); box(x + w * k, y, w * (1 - k), h, d - 1); }
        else { box(x, y, w, h * k, d - 1); box(x, y + h * k, w, h * (1 - k), d - 1); }
      };
      box(5, 5, W - 10, H - 10, 4);
      return s;
    }
    case "scatter": {
      let s = hgrid() + line(10, 8, 10, H - 6, C.ink) + line(10, H - 6, W - 6, H - 6, C.ink);
      const slope = 0.3 + r() * 0.4;
      for (let i = 0; i < 46; i++) {
        const x = 14 + r() * (W - 26), y = H - 10 - (x - 14) * slope - (r() - 0.5) * 26;
        s += `<circle cx="${f1(x)}" cy="${f1(Math.max(10, Math.min(H - 9, y)))}" r="1.4" fill="${C.vio}" opacity=".8"/>`;
      }
      return s + line(14, H - 10, W - 10, H - 10 - (W - 24) * slope, C.acc, 1.2);
    }
    case "curve": {
      // Concave yield curve with vertex dots, plus a fainter earlier curve.
      const n = 9, mk = (lift: number) => Array.from({ length: n }, (_, i) => H - 14 - Math.log1p(i * (1 + r() * 0.4)) * (16 + lift));
      const a = mk(6), b = mk(0).map((y) => y + 5);
      let s = hgrid() + `<polyline points="${pts(b, 12, W - 10)}" fill="none" stroke="${C.text}" stroke-width="1" stroke-dasharray="2 2"/>`;
      s += `<polyline points="${pts(a, 12, W - 10)}" fill="none" stroke="${C.acc}" stroke-width="1.5"/>`;
      a.forEach((y, i) => { s += `<circle cx="${f1(12 + (i * (W - 22)) / (n - 1))}" cy="${f1(y)}" r="1.8" fill="${C.acc}"/>`; });
      return s;
    }
    case "big": {
      const up = r() > 0.35, col = up ? C.up : C.down;
      return bar(10, 10, 34) + rect(10, 22, 70, 18, C.hi, ` rx="2" opacity=".9"`) + rect(86, 26, 30, 10, col, ` rx="2"`)
        + `<polyline points="${pts(walk(r, 24, 50, H - 8, up ? 0.1 : -0.1), 10, W - 10)}" fill="none" stroke="${col}" stroke-width="1.2"/>`
        + bar(W - 40, 10, 30, accent);
    }
    case "gauge": {
      const v = 0.15 + r() * 0.7, cx = W / 2, cy = H - 14, rad = 34;
      const arc = (a0: number, a1: number, col: string) => {
        const p = (a: number) => `${f1(cx + rad * Math.cos(Math.PI * (1 - a)))},${f1(cy - rad * Math.sin(Math.PI * (1 - a)))}`;
        return `<path d="M${p(a0)} A${rad},${rad} 0 0 1 ${p(a1)}" fill="none" stroke="${col}" stroke-width="7"/>`;
      };
      const a = Math.PI * (1 - v);
      return arc(0, 0.33, C.up) + arc(0.34, 0.66, C.amber) + arc(0.67, 1, C.down)
        + line(cx, cy, cx + (rad - 10) * Math.cos(a), cy - (rad - 10) * Math.sin(a), C.hi, 1.6)
        + `<circle cx="${cx}" cy="${cy}" r="2.5" fill="${C.hi}"/>` + bar(cx - 14, H - 8, 28, C.hi);
    }
    case "donut": {
      const cx = 42, cy = H / 2, R = 26, k = 2 * Math.PI * 18;
      const parts = Array.from({ length: 5 }, () => 0.3 + r());
      const sum = parts.reduce((a, b) => a + b, 0);
      const cols = [C.acc, C.blue, C.vio, C.up, C.amber];
      let off = 0, s = "";
      parts.forEach((p, i) => {
        const len = (p / sum) * k;
        s += `<circle cx="${cx}" cy="${cy}" r="18" fill="none" stroke="${cols[i]}" stroke-width="${R - 18 + 6}" stroke-dasharray="${f1(len - 1)} ${f1(k - len + 1)}" stroke-dashoffset="${f1(-off)}" transform="rotate(-90 ${cx} ${cy})"/>`;
        off += len;
      });
      parts.forEach((_, i) => { s += rect(82, 16 + i * 11, 5, 5, cols[i], ` rx="1"`) + bar(91, 17 + i * 11, 22 + r() * 22, C.hi); });
      return s;
    }
    case "news": {
      let s = "";
      for (let i = 0; i < 8; i++) {
        const y = 7 + i * 9;
        s += bar(8, y, 70 + r() * 40, i % 3 === 0 ? C.acc : C.hi) + bar(W - 26, y, 18, C.text);
      }
      return s;
    }
    case "doc": {
      let s = rect(8, 7, 50, 4, C.acc, ` rx="1"`);
      for (let i = 0; i < 7; i++) s += bar(8, 17 + i * 8, i === 6 ? 50 : 100 + r() * 34);
      return s + rect(W - 30, 6, 22, 28, C.well, ` rx="2"`) + bar(W - 26, 12, 14, C.text) + bar(W - 26, 18, 10, C.text);
    }
    case "chat": {
      // Question bubble on the right, answer bubble with cited lines on the left.
      return rect(W - 70, 7, 62, 14, C.tint, ` rx="5"`) + bar(W - 64, 12.5, 48, C.acc)
        + rect(8, 27, 104, 44, C.well, ` rx="5"`) + bar(14, 33, 84, C.hi) + bar(14, 40, 72, C.hi) + bar(14, 47, 88, C.hi)
        + bar(14, 54, 46, C.hi) + rect(14, 61, 16, 5, C.vio, ` rx="2"`) + rect(33, 61, 16, 5, C.vio, ` rx="2"`)
        + `<circle cx="${W - 14}" cy="${H - 12}" r="5" fill="${C.acc}"/>`;
    }
    case "map": {
      // Coastline-ish blobs plus a route of dots.
      let s = `<path d="M10,${30 + r() * 10} Q40,${10 + r() * 10} 70,${24 + r() * 8} T${W - 10},${18 + r() * 10} L${W - 10},${H - 6} L10,${H - 6} Z" fill="color-mix(in srgb, var(--up) 14%, transparent)"/>`;
      s += `<path d="M10,${30} Q40,${14} 70,${26} T${W - 10},${22}" fill="none" stroke="color-mix(in srgb, var(--up) 35%, transparent)" stroke-width="1"/>`;
      for (let i = 0; i < 14; i++) s += `<circle cx="${f1(14 + r() * (W - 28))}" cy="${f1(8 + r() * (H - 16))}" r="1.6" fill="${C.amber}"/>`;
      const ys = walk(r, 10, 14, H - 14);
      return s + `<polyline points="${pts(ys, 16, W - 16)}" fill="none" stroke="${C.acc}" stroke-width="1" stroke-dasharray="3 2"/>`;
    }
    case "clock": {
      let s = "";
      for (let i = 0; i < 4; i++) {
        const x = 6 + i * 35.5;
        s += rect(x, 10, 32, 3, C.acc) + rect(x + 3, 22, 26, 13, C.hi, ` rx="2" opacity=".85"`) + bar(x + 3, 42, 18, C.text)
          + rect(x + 3, 56, 7, 7, pick(r, [C.amber, C.text, C.blue]), ` rx="3.5"`) + bar(x + 13, 59, 14, C.text);
      }
      return s;
    }
    case "calendar": {
      let s = header(r);
      for (let j = 0; j < 4; j++) for (let i = 0; i < 7; i++) {
        const hit = r() > 0.72;
        s += rect(8 + i * 19.5, 14 + j * 15.5, 17, 13, hit ? C.tint : C.well, ` rx="1.5"`);
        if (hit) s += bar(10 + i * 19.5, 18 + j * 15.5, 10, C.acc);
      }
      return s;
    }
    case "grid": {
      let s = "";
      for (let j = 0; j < 2; j++) for (let i = 0; i < 3; i++) {
        const x = 5 + i * 47, y = 5 + j * 37;
        s += rect(x, y, 44, 34, C.box, ` stroke="${C.grid}"`);
        const ys = walk(r, 14, y + 6, y + 30, 0.08);
        s += `<polygon points="${x + 2},${y + 32} ${pts(ys, x + 2, x + 42)} ${x + 42},${y + 32}" fill="${C.blue}" opacity=".25"/>`
          + `<polyline points="${pts(ys, x + 2, x + 42)}" fill="none" stroke="${C.blue}" stroke-width="1"/>`;
      }
      return s;
    }
    case "code": {
      let s = rect(6, 6, W - 12, H - 12, C.box, ` stroke="${C.grid}" rx="3"`);
      for (let i = 0; i < 6; i++) {
        const ind = (i % 3) * 8;
        s += bar(12, 12 + i * 9, 6, C.text) + bar(22 + ind, 12 + i * 9, 20 + r() * 30, pick(r, [C.vio, C.acc, C.up, C.hi]))
          + bar(48 + ind + r() * 20, 12 + i * 9, 18 + r() * 26, C.ink);
      }
      return s;
    }
    case "hist": {
      let s = line(6, H - 8, W - 6, H - 8, C.ink);
      const n = 24;
      for (let i = 0; i < n; i++) {
        const z = (i - n / 2) / (n / 5), h = 54 * Math.exp(-z * z / 2) * (0.75 + r() * 0.35);
        s += rect(8 + i * ((W - 16) / n), H - 8 - h, (W - 16) / n - 1, h, C.vio, ` opacity=".75"`);
      }
      return s + line(8 + (0.3 + r() * 0.5) * (W - 16), 10, 8 + (0.3 + r() * 0.5) * (W - 16), H - 8, C.acc, 1.3);
    }
    case "matrix": {
      let s = "";
      const n = 5, cw = 22, x0 = (W - n * cw) / 2;
      for (let j = 0; j < n; j++) for (let i = 0; i < n; i++) {
        const v = i === j ? 1 : (r() - 0.3), col = v >= 0 ? C.up : C.down;
        s += rect(x0 + i * cw, 6 + j * 14, cw - 2, 12, col, ` opacity="${f1(0.15 + Math.abs(v) * 0.8)}" rx="1.5"`);
      }
      return s;
    }
    case "waterfall": {
      let s = line(6, H - 8, W - 6, H - 8, C.ink), lvl = H - 8;
      const n = 8, bw = (W - 16) / n;
      for (let i = 0; i < n; i++) {
        const last = i === n - 1, d = i === 0 ? -(24 + r() * 14) : (r() - 0.4) * 22;
        const y0 = last ? H - 8 : lvl, y1 = last ? lvl : lvl + d;
        const col = i === 0 || last ? C.blue : d < 0 ? C.up : C.down;
        s += rect(9 + i * bw, Math.min(y0, y1), bw - 4, Math.abs(y1 - y0) + 0.5, col, ` opacity=".85"`);
        if (!last) lvl = Math.max(10, Math.min(H - 10, y1));
      }
      return s;
    }
    case "bands": {
      const m = walk(r, 36, 22, H - 22, 0.03), w = Array.from({ length: 36 }, () => 6 + r() * 6);
      const upper = m.map((y, i) => y - w[i]), lower = m.map((y, i) => y + w[i]);
      return hgrid() + `<polygon points="${pts(upper)} ${pts(lower.slice().reverse(), W - 8, 8)}" fill="${C.vio}" opacity=".22"/>`
        + `<polyline points="${pts(m)}" fill="none" stroke="${C.vio}" stroke-width="1.3"/>`
        + `<polyline points="${pts(walk(r, 36, 18, H - 18))}" fill="none" stroke="${C.acc}" stroke-width="1" opacity=".85"/>`;
    }
    case "volhist": {
      // GARCH: conditional vol line with the realised vol behind it, and the vol histogram on the right edge.
      const v = walk(r, 30, 14, H - 10), rv = v.map((y) => Math.max(10, Math.min(H - 8, y + (r() - 0.5) * 10)));
      let s = hgrid() + `<polyline points="${pts(rv, 8, 108)}" fill="none" stroke="${C.text}" stroke-width=".9"/>`
        + `<polyline points="${pts(v, 8, 108)}" fill="none" stroke="${C.vio}" stroke-width="1.4"/>`
        + line(8, v[v.length - 1], 112, v[v.length - 1], C.acc, 0.8) + line(114, 8, 114, H - 6, C.ink);
      for (let i = 0; i < 12; i++) {
        const z = (i - 5) / 2.6, w = 30 * Math.exp(-z * z / 2) * (0.7 + r() * 0.4);
        s += rect(116, 10 + i * 5.4, w, 4.4, C.vio, ` opacity=".7"`);
      }
      return s;
    }
    case "phase": {
      // VOLS: σ_t × σ_t+1 phase space coloured by state (calm / transition / stress) around the diagonal.
      let s = line(10, 8, 10, H - 6, C.ink) + line(10, H - 6, W - 6, H - 6, C.ink) + line(12, H - 8, W - 8, 8, C.grid);
      for (let i = 0; i < 70; i++) {
        const u = Math.pow(r(), 1.4), x = 14 + u * (W - 26), y = H - 10 - u * (H - 20) + (r() - 0.5) * 9;
        const col = u < 0.45 ? C.up : u < 0.75 ? C.amber : C.down;
        s += `<circle cx="${f1(x)}" cy="${f1(Math.max(9, Math.min(H - 8, y)))}" r="1.5" fill="${col}" opacity=".8"/>`;
      }
      return s;
    }
    case "regime": {
      // REGM: price line over coloured regime bands (Alta / Lateral / Baixa / Crash).
      const cols = [C.up, C.text, C.acc, C.down];
      let s = "", x = 8;
      while (x < W - 8) {
        const w = Math.min(W - 8 - x, 8 + r() * 26), k = r(), col = cols[k < 0.45 ? 0 : k < 0.75 ? 1 : k < 0.93 ? 2 : 3];
        s += rect(x, 8, w, H - 14, col, ` opacity=".2"`);
        x += w;
      }
      return s + `<polyline points="${pts(walk(r, 40, 14, H - 12, 0.06))}" fill="none" stroke="${C.hi}" stroke-width="1.2"/>`;
    }
    case "quotes": {
      // COT: compact quote table in sections (FX / ETFs / Commodities …), coloured change columns only.
      let s = "", y = 5;
      for (let g = 0; g < 3; g++) {
        s += bar(8, y, 26, C.acc);
        y += 5;
        for (let i = 0; i < 3; i++, y += 6) {
          const v = r() - 0.45, col = v >= 0 ? C.up : C.down;
          s += bar(10, y, 20 + r() * 8, C.hi) + bar(58, y, 18, C.hi) + bar(88, y, 12, col) + bar(106, y, 14, col) + bar(126, y, 16, C.text);
        }
        y += 1;
      }
      return s;
    }
    case "quadrant": {
      // CYCL / RRG: four tinted quadrants around a centre cross, scattered dots and one trail ending in an arrow.
      const cx = W / 2, cy = H / 2 + 2, cols = [C.up, C.amber, C.down, C.blue];
      let s = rect(8, 8, cx - 8, cy - 8, cols[3], ` opacity=".1"`) + rect(cx, 8, W - 8 - cx, cy - 8, cols[0], ` opacity=".1"`)
        + rect(cx, cy, W - 8 - cx, H - 6 - cy, cols[1], ` opacity=".1"`) + rect(8, cy, cx - 8, H - 6 - cy, cols[2], ` opacity=".1"`)
        + line(cx, 8, cx, H - 6, C.ink) + line(8, cy, W - 8, cy, C.ink);
      for (let i = 0; i < 12; i++) {
        const x = 14 + r() * (W - 28), y = 12 + r() * (H - 24), col = x >= cx ? (y < cy ? cols[0] : cols[1]) : (y < cy ? cols[3] : cols[2]);
        s += `<circle cx="${f1(x)}" cy="${f1(y)}" r="2" fill="${col}" opacity=".85"/>`;
      }
      const tr = Array.from({ length: 7 }, (_, i) => [cx - 34 + i * 10 + (r() - 0.5) * 6, cy + 18 - Math.sin(i / 2) * 22]);
      s += `<polyline points="${tr.map(([x, y]) => `${f1(x)},${f1(y)}`).join(" ")}" fill="none" stroke="${C.acc}" stroke-width="1.2"/>`;
      const [ex, ey] = tr[tr.length - 1];
      return s + `<circle cx="${f1(ex)}" cy="${f1(ey)}" r="2.6" fill="${C.acc}"/>`;
    }
    case "cone": {
      // VCON: realised-vol cone (nested percentile bands narrowing with the window) and today's term structure.
      const n = 8, x0 = 12, x1 = W - 10, mid = H / 2 + 2;
      const xs = Array.from({ length: n }, (_, i) => x0 + (i * (x1 - x0)) / (n - 1));
      const half = (k: number) => xs.map((_, i) => (30 - i * 2.6) * k);
      let s = hgrid();
      for (const [k, op] of [[1, ".14"], [0.62, ".22"], [0.3, ".32"]] as [number, string][]) {
        const h = half(k);
        s += `<polygon points="${xs.map((x, i) => `${f1(x)},${f1(mid - h[i])}`).join(" ")} ${xs.slice().reverse().map((x, j) => `${f1(x)},${f1(mid + h[n - 1 - j])}`).join(" ")}" fill="${C.vio}" opacity="${op}"/>`;
      }
      s += `<polyline points="${xs.map((x) => `${f1(x)},${f1(mid)}`).join(" ")}" fill="none" stroke="${C.vio}" stroke-width="1"/>`;
      const today = xs.map((x, i) => `${f1(x)},${f1(mid - (22 - i * 2.2) * (0.3 + r() * 0.5))}`).join(" ");
      return s + `<polyline points="${today}" fill="none" stroke="${C.acc}" stroke-width="1.4"/>`;
    }
    case "lanes": {
      // RMAP: one horizontal lane per asset, coloured by regime (Alta / Lateral / Baixa / Crash).
      const cols = [C.up, C.text, C.acc, C.down];
      let s = "";
      for (let l = 0; l < 6; l++) {
        const y = 8 + l * 11.5;
        s += bar(6, y + 3, 16, C.hi);
        let x = 26;
        while (x < W - 6) {
          const w = Math.min(W - 6 - x, 6 + r() * 30), k = r(), col = cols[k < 0.45 ? 0 : k < 0.75 ? 1 : k < 0.93 ? 2 : 3];
          s += rect(x, y, w, 8, col, ` opacity=".55"`);
          x += w;
        }
      }
      return s;
    }
    case "people": {
      let s = header(r);
      for (let i = 0; i < 5; i++) {
        const y = 16 + i * 12;
        s += `<circle cx="14" cy="${y + 3}" r="4" fill="${pick(r, [C.acc, C.blue, C.vio])}"/>` + bar(24, y + 2, 40 + r() * 20, C.hi)
          + rect(W - 36, y, 26, 7, i === 0 ? C.tint : C.well, ` rx="2"`);
      }
      return s;
    }
  }
}

const cache = new Map<string, string>();
/** Inline SVG markup for a function's thumbnail (cached; same output for the same name). */
export function thumbnail(d: FnDef): string {
  let s = cache.get(d.name);
  if (!s) {
    const body = draw(picOf(d), rng(hash(d.name)));
    s = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet" aria-hidden="true" shape-rendering="geometricPrecision">`
      + `<rect width="${W}" height="${H}" fill="var(--bg-sunken)"/>${body}</svg>`;
    cache.set(d.name, s);
  }
  return s;
}

// ---------------------------------------------------------------- overlay

let open: { root: HTMLElement; off: () => void; restore: Element | null } | null = null;
let lastCat: Cat | "all" = "all";

const fold = (s: string) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
/** First sentence of the help text, for the card tooltip. */
const firstSentence = (s: string) => (s.match(/^.*?[.!?](\s|$)/)?.[0] ?? s).trim().slice(0, 240);

export function closeGallery(restoreFocus = false) {
  if (!open) return;
  const { root, off, restore } = open;
  open = null;
  off();
  root.remove();
  if (restoreFocus && restore instanceof HTMLElement) restore.focus();
}

export function openGallery(host: GalleryHost): void {
  if (open) { closeGallery(); }
  const defs = functions();
  const sec = host.activeSecurity();
  let cat: Cat | "all" = lastCat;

  const input = el("input", {
    class: "gal-filter field", type: "search", spellcheck: "false", autocomplete: "off",
    placeholder: t("Filtrar funções (ex.: gráfico, dividendos, FIN)", "Filter functions (e.g. chart, dividends, FIN)"),
  }) as HTMLInputElement;
  const chips = el("div", { class: "gal-chips", role: "tablist" });
  const body = el("div", { class: "gal-body" });
  const count = el("span", { class: "gal-count" });
  const closeBtn = el("button", { class: "ibtn gal-x", title: t("Fechar (Esc)", "Close (Esc)"), "aria-label": t("Fechar", "Close"),
    onclick: () => closeGallery(true) }, "×");
  const sheet = el("div", { class: "gal-sheet", role: "dialog", "aria-modal": "true", "aria-label": t("Menu de Funções", "Function Menu") },
    el("div", { class: "gal-head" },
      el("span", { class: "gal-title" }, t("Menu de Funções", "Function Menu")),
      el("div", { class: "gal-search" }, input),
      count, closeBtn),
    chips,
    body,
    el("div", { class: "gal-foot" },
      sec ? el("span", {}, t("Ativo do painel: ", "Panel security: "), el("b", {}, sec)) : el("span", {}, t("Nenhum ativo no painel ativo", "No security in the active panel")),
      el("span", { class: "gal-keys" },
        el("kbd", {}, "Enter"), t(" abre no painel  ", " opens in panel  "),
        el("kbd", {}, "Shift"), t("+clique novo painel  ", "+click new panel  "),
        el("kbd", {}, "←↑→↓"), t(" navega  ", " move  "),
        el("kbd", {}, "Esc"), t(" fecha", " close"))));
  const root = el("div", { class: "gal-overlay" }, sheet);

  const run = (d: FnDef, newPanel: boolean) => {
    const cmd = d.needsSecurity && sec ? `${d.name} ${sec}` : d.name;
    closeGallery();
    host.run(cmd, { newPanel });
  };

  const card = (d: FnDef, i: number) => {
    const thumb = el("div", { class: "gal-thumb" });
    thumb.innerHTML = thumbnail(d);
    const plus = el("button", {
      class: "gal-plus", tabindex: "-1", title: t("Abrir em novo painel", "Open in a new panel"),
      onclick: (e: MouseEvent) => { e.stopPropagation(); run(d, true); },
    }, "+");
    const c = el("div", {
      class: "gal-card", role: "button", tabindex: "0", "data-fn": d.name,
      title: `${d.name} — ${t(...d.title)}\n${firstSentence(t(...d.help))}`,
      style: { animationDelay: `${Math.min(i, 40) * 8}ms` },
      onclick: (e: MouseEvent) => run(d, e.shiftKey || e.ctrlKey || e.metaKey),
      onauxclick: (e: MouseEvent) => { if (e.button === 1) { e.preventDefault(); run(d, true); } },
      onmousedown: (e: MouseEvent) => { if (e.button === 1) e.preventDefault(); },
      onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); run(d, e.shiftKey || e.ctrlKey || e.metaKey); } },
    }, thumb, plus,
      el("div", { class: "gal-meta" },
        el("span", { class: "gal-fn" }, d.name),
        d.needsSecurity ? el("span", { class: "gal-sec", title: t("Usa o ativo do painel", "Uses the panel's security") }, t("ativo", "sec")) : null),
      el("div", { class: "gal-name" }, t(...d.title)));
    return c;
  };

  /** A recipe card: opens its workspace (the gallery closes first, as for a function). */
  const recipeCard = (r: Recipe) => {
    const fns = r.panels.map(([fn]) => fn);
    return el("div", {
      class: "gal-card gal-recipe", role: "button", tabindex: "0", title: `${t(...r.label)}\n${t(...r.blurb)}`,
      onclick: () => { closeGallery(); host.openWorkspace?.(r.key); },
      onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); closeGallery(); host.openWorkspace?.(r.key); } },
    }, el("span", { class: "gal-rname" }, t(...r.label)), el("span", { class: "gal-rfns" }, fns.join(" · ")),
      el("span", { class: "gal-name" }, t(...r.blurb)));
  };
  const recipeBlock = (list: Recipe[]) => (host.openWorkspace && list.length
    ? el("section", { class: "gal-sec-block" },
        el("h3", {}, t("Receitas — workspaces prontos", "Recipes — ready workspaces"), el("span", {}, String(list.length))),
        el("div", { class: "gal-grid gal-rgrid" }, list.map(recipeCard)))
    : null);
  /** A template card ("by task"): same look as a recipe; the host builds the workspace (and prompts for the ticker). */
  const templateCard = (tp: Template) => {
    const go = () => { closeGallery(); host.openTemplate?.(tp.key); };
    return el("div", {
      class: "gal-card gal-recipe", role: "button", tabindex: "0", title: `${t(...tp.label)}
${t(...tp.blurb)}`,
      onclick: go,
      onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(); } },
    }, el("span", { class: "gal-rname" }, t(...tp.label)), el("span", { class: "gal-rfns" }, templateFns(tp).join(" · ")),
      el("span", { class: "gal-name" }, t(...tp.blurb)));
  };
  const templateBlock = (list: Template[]) => (host.openTemplate && list.length
    ? el("section", { class: "gal-sec-block" },
        el("h3", {}, t("Modelos por tarefa — novo workspace", "Templates by task — new workspace"), el("span", {}, String(list.length))),
        el("div", { class: "gal-grid gal-rgrid" }, list.map(templateCard)))
    : null);
  const templateHits = (q: string) => TEMPLATES.filter((tp) => fold(`${tp.label.join(" ")} ${tp.blurb.join(" ")} ${tp.key} ${tp.aliases.join(" ")} ${templateFns(tp).join(" ")}`).includes(q));
  const recipeHits = (q: string) => RECIPES.filter((r) => fold(`${r.label.join(" ")} ${r.blurb.join(" ")} ${r.panels.map(([fn]) => fn).join(" ")}`).includes(q));

  const matches = (d: FnDef, q: string) =>
    !q || fold(`${d.name} ${d.title[0]} ${d.title[1]} ${(d.aliases ?? []).join(" ")} ${d.help[0]} ${d.help[1]}`).includes(q);
  /** Name/title hits first, help-only hits after, so "div" finds DIV before every function that mentions dividends. */
  const rank = (d: FnDef, q: string) => (!q ? 0 : fold(d.name).startsWith(q) ? 0 : fold(`${d.name} ${d.title[0]} ${d.title[1]} ${(d.aliases ?? []).join(" ")}`).includes(q) ? 1 : 2);

  const paint = () => {
    const q = fold(input.value.trim());
    const hits = defs.filter((d) => matches(d, q));
    // Chips show per-category counts for the current filter.
    chips.replaceChildren(...([["all", "Todas", "All"], ...CATS] as [Cat | "all", string, string][]).map(([k, pt, en]) => {
      const n = k === "all" ? hits.length : hits.filter((d) => catOf(d) === k).length;
      return el("button", {
        class: `gal-chip${k === cat ? " on" : ""}${n ? "" : " empty"}`, role: "tab", "aria-selected": String(k === cat), tabindex: "-1",
        onclick: () => { cat = lastCat = k; paint(); input.focus(); },
      }, t(pt, en), el("span", {}, String(n)));
    }));
    const shown = hits.filter((d) => cat === "all" || catOf(d) === cat);
    count.textContent = t(`${shown.length} funções`, `${shown.length} functions`);
    const blocks = [templateBlock(q ? templateHits(q) : cat === "all" ? TEMPLATES : []), recipeBlock(q ? recipeHits(q) : cat === "all" ? RECIPES : [])].filter((x): x is HTMLElement => !!x);
    const recipes = blocks.length ? el("div", { style: { display: "contents" } }, ...blocks) : null;
    if (!shown.length) {
      body.replaceChildren(el("div", { class: "gal-none" }, t("Nenhuma função encontrada.", "No function found.")), ...(recipes ? [recipes] : []));
      return;
    }
    if (q) {
      // Filtering: one flat grid, best matches first (Enter opens the first function), matching recipes after it.
      shown.sort((a, b) => rank(a, q) - rank(b, q) || a.name.localeCompare(b.name));
      body.replaceChildren(el("div", { class: "gal-grid" }, shown.map(card)), ...(recipes ? [recipes] : []));
      return;
    }
    // Browsing: the recipes, then a section per category (or just the chosen one).
    let i = 0;
    body.replaceChildren(...(recipes ? [recipes] : []), ...CATS.filter(([k]) => cat === "all" || k === cat).map(([k, pt, en]) => {
      const items = shown.filter((d) => catOf(d) === k);
      if (!items.length) return null;
      return el("section", { class: "gal-sec-block" },
        cat === "all" ? el("h3", {}, t(pt, en), el("span", {}, String(items.length))) : null,
        el("div", { class: "gal-grid" }, items.map((d) => card(d, i++))));
    }).filter((x): x is HTMLElement => !!x));
  };

  const cards = () => [...body.querySelectorAll<HTMLElement>(".gal-card")];
  /** Arrow-key focus move in the visual grid: left/right step, up/down pick the card nearest in x on the next row. */
  const move = (from: HTMLElement | null, key: string) => {
    const all = cards();
    if (!all.length) return;
    if (!from) { all[0].focus(); return; }
    const i = all.indexOf(from);
    if (key === "ArrowRight") return all[Math.min(i + 1, all.length - 1)].focus();
    if (key === "ArrowLeft") return i === 0 ? input.focus() : all[i - 1].focus();
    const r0 = from.getBoundingClientRect(), cx = r0.left + r0.width / 2;
    const down = key === "ArrowDown";
    const rows = all.map((c) => c.getBoundingClientRect());
    const cand = all.map((c, j) => ({ c, r: rows[j] })).filter(({ r }) => (down ? r.top > r0.top + 4 : r.top < r0.top - 4));
    if (!cand.length) { if (!down) input.focus(); return; }
    const rowTop = down ? Math.min(...cand.map(({ r }) => r.top)) : Math.max(...cand.map(({ r }) => r.top));
    const row = cand.filter(({ r }) => Math.abs(r.top - rowTop) < 4);
    row.sort((a, b) => Math.abs(a.r.left + a.r.width / 2 - cx) - Math.abs(b.r.left + b.r.width / 2 - cx));
    row[0].c.focus();
    row[0].c.scrollIntoView({ block: "nearest" });
  };

  input.addEventListener("input", paint);
  input.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown") { e.preventDefault(); move(null, e.key); }
    else if (e.key === "Enter") {
      const first = cards().find((c) => !c.classList.contains("gal-recipe"));
      if (first) { e.preventDefault(); first.click(); }
    }
  });
  sheet.addEventListener("keydown", (e) => {
    // Keep keys inside the gallery: the shell's global "type anywhere" and shortcuts must not see them.
    e.stopPropagation();
    const tgt = e.target as HTMLElement;
    if (e.key === "Escape") { e.preventDefault(); closeGallery(true); return; }
    if (tgt.classList.contains("gal-card") && e.key.startsWith("Arrow")) { e.preventDefault(); move(tgt, e.key); return; }
    if (e.key === "Tab" && !e.shiftKey && tgt === input) {
      // Tab cycles the category chips from the filter box.
      e.preventDefault();
      const keys: (Cat | "all")[] = ["all", ...CATS.map(([k]) => k)];
      cat = lastCat = keys[(keys.indexOf(cat) + 1) % keys.length];
      paint();
      return;
    }
    // Typing on a focused card goes to the filter.
    if (tgt !== input && e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) { input.focus(); }
  });
  root.addEventListener("mousedown", (e) => { if (e.target === root) closeGallery(true); });
  const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); closeGallery(true); } };
  document.addEventListener("keydown", onKey, true);

  open = { root, restore: document.activeElement, off: () => document.removeEventListener("keydown", onKey, true) };
  document.body.append(root);
  paint();
  input.focus();
  // The filter also searches the help texts: the full ones once loaded (the boot registry has only first sentences).
  if (!hasFullHelp()) loadHelp().then(() => { if (open?.root === root && input.value.trim()) paint(); }, () => {});
}
