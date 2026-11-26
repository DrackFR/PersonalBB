// KRNS AI — the family's dashboard (user request 2026-11-06; revamped 2026-11-17 to the design system, plan in
// docs/krns-ai-plan.md). One header line with the views, a strip of signal tiles that is always visible, and five
// views: Overview (map, ports and chokepoints table, policy feed, cycle / headlines), Logistics (the full Pacific map
// with the China → US West Coast lane, port cards, insets, AIS), Policy (tone history against yields, the market
// after a statement, the statement redline, the readings with their evidence and the AI reading), Cycle and News.
// In a tab of its own (FnDef.ownTab); one look in both themes, from the design tokens (map layers read them through
// design/theme.ts and repaint on a theme change).
// Data: worker krns.py (IMF PortWatch port calls / ports / routes / trade nowcast, the listener, topic news, FRED
// trends) and krnsx.py (signal strip, tone history, redline, chokepoints, brief); CYCL (cycles.py) for the macro
// cycle, SHIP (vessels.py, AISStream) for live vessels, WTI from /api/prices. AIS across the ocean has no free
// source: the map shows PortWatch transits per chokepoint instead (nothing is simulated).
import * as L from "leaflet";
import "leaflet/dist/leaflet.css";
import "./krns.css";
import { api, API_BASE, post, qs } from "../api";
import type { PricesV1 } from "../contracts.gen";
import { register } from "../command";
import { date, num, t } from "../format";
import { settings } from "../state";
import { isLight, onThemeChange, tokens } from "../design/theme";
import type { View } from "../types";
import { el, fill, sparkline, toast } from "../ui";

// ------------------------------------------------------------------ constants

type Kind = "containers" | "tankers" | "bulkers" | "others";
const KINDS: Kind[] = ["containers", "tankers", "bulkers", "others"];
const KIND_NAME: Record<Kind, [string, string]> = {
  containers: ["Contêineres", "Containers"], tankers: ["Petroleiros", "Tankers"], bulkers: ["Graneleiros", "Bulkers"], others: ["Outros", "Others"],
};
/** Vessel types on the series palette; the map layers take the token's current value (pal below). */
const KIND_TOKEN: Record<Kind, "series-1" | "series-5" | "series-7" | "series-3"> = { containers: "series-1", tankers: "series-5", bulkers: "series-7", others: "series-3" };
/** Current values of the tokens the map layers paint with (Leaflet needs real colours). */
const palette = () => tokens("series-1", "series-5", "series-7", "series-3", "accent", "warn", "text-muted", "text-primary", "bg-panel");
/** Map tiles: darkened in a dark theme, a quiet grey in a light one. */
const tileFilter = () => (isLight() ? "saturate(.15) contrast(.92) brightness(1.03)" : "invert(1) hue-rotate(180deg) brightness(.62) contrast(1) saturate(.15)");

type Phase = "expansion" | "slowdown" | "recession" | "recovery";
const PHASE_NAME: Record<Phase, [string, string]> = {
  expansion: ["Expansão", "Expansion"], slowdown: ["Desaceleração", "Slowdown"], recession: ["Recessão", "Recession"], recovery: ["Recuperação", "Recovery"],
};
/** Cycle phases as CSS (inline styles of the map labels and chips follow the theme on their own). */
const PHASE_COLOR: Record<Phase, string> = { expansion: "var(--up)", slowdown: "var(--warn)", recession: "var(--down)", recovery: "var(--accent)" };
/** Map anchor of each CYCL country (approximate centroid). */
const CENTROID: Record<string, [number, number]> = {
  USA: [39, -98], BRA: [-10, -52], CHN: [35, 104], DEU: [51, 10], JPN: [36.5, 138.5], GBR: [54, -2], FRA: [46.5, 2.5], ITA: [42.8, 12.5],
  ESP: [40, -4], CAN: [57, -106], AUS: [-25, 134], KOR: [36.5, 127.8], IND: [22, 79], MEX: [23.5, -102], IDN: [-2, 118], TUR: [39, 35], ZAF: [-29, 25],
};
/** Pixel nudges for labels that would overlap at the default zoom (East Asia, Europe). */
const LABEL_SHIFT: Record<string, [number, number]> = { KOR: [44, -16], JPN: [62, 8], CHN: [-30, 0], DEU: [0, -12], FRA: [-30, 8], ITA: [24, 14], ESP: [-34, 20], GBR: [-24, -12] };

// The lane and the inset boxes (south, west, north, east).
const SHANGHAI: [number, number] = [31.2, 121.65];
const LA_LB: [number, number] = [33.74, -118.26];
const CHINA_BOX: [number, number, number, number] = [18, 104, 41.5, 126];
const SHA_BOX: [number, number, number, number] = [30.55, 121.0, 31.75, 122.6];
const VIEW: L.LatLngBoundsExpression = [[-24, 98], [66, 296]];
/** The world is drawn three times side by side (one copy each way): dragging sideways or zooming out never runs
 *  past the data, and worldCopyJump brings the view back to the middle copies while dragging. */
const COPIES = [-360, 0, 360];

const CHINA_GROUPS: [string, [string, string]][] = [
  ["CHN", ["Todos", "All"]], ["SHA", ["Shanghai", "Shanghai"]], ["NGB", ["Ningbo", "Ningbo"]], ["TAO", ["Qingdao", "Qingdao"]],
  ["TSN", ["Tianjin", "Tianjin"]], ["CAN", ["Guangzhou", "Guangzhou"]],
];
const BRAZIL_GROUPS: [string, [string, string]][] = [
  ["BRA", ["Brasil (país)", "Brazil (country)"]], ["BRP", ["Principais portos", "Main ports"]], ["SSZ", ["Santos", "Santos"]],
];
/** Port groups of the Overview table and the Logistics cards (the China card also takes one of CHINA_GROUPS). */
const PORT_ROWS = ["CHN", "USWC", "BRA"];
const TOPICS: { id: string; name: [string, string] }[] = [
  { id: "CHUS", name: ["China ⇄ EUA", "China ⇄ US"] }, { id: "CHINA", name: ["China", "China"] }, { id: "USMCA", name: ["USMCA", "USMCA"] },
  { id: "MFG", name: ["Indústria", "Manufacturing"] }, { id: "OIL", name: ["Petróleo", "Oil"] },
];
type ViewId = "overview" | "logistics" | "policy" | "cycle" | "news";
const VIEWS: [ViewId, [string, string]][] = [
  ["overview", ["Visão geral", "Overview"]], ["logistics", ["Logística", "Logistics"]], ["policy", ["Política monetária", "Policy"]],
  ["cycle", ["Ciclo", "Cycle"]], ["news", ["Notícias", "News"]],
];
const BANKS: [string, string][] = [["FED", "Fed"], ["ECB", "ECB"], ["BCB", "Copom"], ["BOE", "BoE"], ["BOJ", "BoJ"]];
const TONE_DAYS: [number, string][] = [[180, "6M"], [365, "1Y"], [730, "2Y"], [1825, "5Y"]];
const SIGNAL_PARTS: [string, [string, string], number][] = [["policy", ["Bancos centrais", "Central banks"], 3], ["logistics", ["Logística", "Logistics"], 6], ["macro", ["Macro", "Macro"], 5]];
const MFG = new Set(["USA", "CHN", "DEU", "JPN", "KOR", "MEX"]);
const USMCA = new Set(["USA", "MEX", "CAN"]);

// ------------------------------------------------------------------ small helpers

/** Longitude unwrapped for a Pacific-centred view: the Americas move to 180°…360°. */
const SEAM = -25;
const plon = (lon: number) => (lon < SEAM ? lon + 360 : lon);
const sgn = (v: number | null | undefined, d = 1) => (v == null ? "" : `${v > 0 ? "+" : ""}${num(v === 0 ? 0 : v, d)}`);
const dirClass = (v: number | null | undefined) => (v == null || v === 0 ? "" : v > 0 ? "up" : "down");
/** "30/10" from an ISO date; "09/26" (month/year) with month = true. */
const dm = (iso: string | null | undefined, month = false) =>
  !iso ? "" : month ? `${iso.slice(5, 7)}/${iso.slice(2, 4)}` : `${iso.slice(8, 10)}/${iso.slice(5, 7)}`;
/** Text for Leaflet's HTML tooltips (port and vessel names come from the sources). */
const esc = (x: unknown) => String(x ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

function ago(iso: string | null | undefined): string {
  if (!iso) return "";
  const ms = Date.now() - new Date(iso).getTime();
  if (!Number.isFinite(ms)) return "";
  const m = Math.max(0, Math.round(ms / 60000));
  const en = settings.lang === "en";
  if (m < 60) return en ? `${m} min ago` : `há ${m} min`;
  const h = Math.round(m / 60);
  if (h < 24) return en ? `${h} h ago` : `há ${h} h`;
  const d = Math.round(h / 24);
  if (d < 14) return en ? `${d} d ago` : `há ${d} d`;
  const w = Math.round(d / 7);
  return en ? `${w} wk ago` : `há ${w} sem`;
}

const SVGNS = "http://www.w3.org/2000/svg";
function svg(tag: string, attrs: Record<string, string | number>, ...kids: (SVGElement | string)[]): SVGElement {
  const e = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
  e.append(...kids);
  return e;
}

/** Line icons (24-unit grid, stroke = currentColor). */
const ICON: Record<string, string> = {
  menu: "M3 6h18 M3 12h18 M3 18h18",
  swap: "M7 7h12l-3-3 M17 17H5l3 3",
  spark: "M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z M19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z",
  close: "M6 6l12 12 M18 6L6 18",
};
function icon(name: string, size = 16): SVGElement {
  return svg("svg", { width: size, height: size, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": 1.8,
                      "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" }, svg("path", { d: ICON[name] }));
}

/** Sparkline of the logistics cards: faint area, a dotted line at the window mean, the last week red when it fell
 *  (green when it rose). Gaps stay gaps. */
function spark(vals: (number | null)[], avg: number | null, trend: string | null, w = 150, h = 40): SVGElement {
  const pts = vals.map((v, i) => [i, v] as [number, number | null]).filter((p): p is [number, number] => p[1] != null);
  const root = svg("svg", { class: "krns-spark", viewBox: `0 0 ${w} ${h}`, preserveAspectRatio: "none" });
  if (pts.length < 2) return root;
  const ys = pts.map((p) => p[1]).concat(avg != null ? [avg] : []);
  const lo = Math.min(...ys), hi = Math.max(...ys), span = hi - lo || 1;
  const X = (i: number) => (i / Math.max(1, vals.length - 1)) * (w - 2) + 1;
  const Y = (v: number) => h - 3 - ((v - lo) / span) * (h - 8);
  const line = (ps: [number, number][]) => ps.map(([i, v], k) => `${k ? "L" : "M"}${X(i).toFixed(1)},${Y(v).toFixed(1)}`).join("");
  if (avg != null) root.append(svg("line", { x1: 0, x2: w, y1: Y(avg), y2: Y(avg), class: "krns-spark-avg" }));
  const cut = Math.max(0, pts.length - 8);
  root.append(svg("path", { d: line(pts.slice(0, cut + 1)), class: "krns-spark-line" }));
  root.append(svg("path", { d: line(pts.slice(cut)), class: `krns-spark-end ${trend === "down" ? "down" : trend === "up" ? "up" : "flat"}` }));
  return root;
}

/** Tone (left axis, −1…+1) and the reference yield (right axis) over time, with a dot per statement coloured by its
 *  stance. Drawn at the box's real width and redrawn when it resizes. */
function toneChart(hist: [string, number, number][], pts: [string, number][], events: any[], unit: string, h = 220): HTMLElement {
  const box = el("div", { class: "krns-chartbox", style: { height: `${h}px` } });
  let last = 0;
  const draw = (W: number): SVGElement => {
    const Lm = 34, R = 44, T = 8, B = 18;
    const root = svg("svg", { class: "krns-chart", width: W, height: h, viewBox: `0 0 ${W} ${h}`, role: "img" });
    const days = [...hist.map((x) => x[0]), ...pts.map((x) => x[0])].sort();
    if (!days.length) return root;
    const t0 = Date.parse(days[0]), t1 = Math.max(Date.parse(days[days.length - 1]), t0 + 86400000);
    const X = (d: string) => Lm + ((Date.parse(d) - t0) / (t1 - t0)) * (W - Lm - R);
    const YT = (v: number) => T + (1 - (v + 1) / 2) * (h - T - B);
    for (const v of [-1, -0.5, 0, 0.5, 1]) {
      root.append(svg("line", { x1: Lm, x2: W - R, y1: YT(v), y2: YT(v), class: v === 0 ? "zero" : "grid" }));
      root.append(svg("text", { x: Lm - 4, y: YT(v) + 3, "text-anchor": "end", class: "axis tone" }, sgn(v, 1) || "0"));
    }
    for (let k = 0; k < 5; k++) {
      const d = new Date(t0 + ((t1 - t0) * k) / 4).toISOString().slice(0, 10);
      root.append(svg("text", { x: X(d), y: h - 4, "text-anchor": k === 0 ? "start" : k === 4 ? "end" : "middle", class: "axis" }, dm(d, true)));
    }
    if (pts.length > 1) {
      const vs = pts.map((p) => p[1]);
      let lo = Math.min(...vs), hi = Math.max(...vs);
      if (lo === hi) { lo -= 0.5; hi += 0.5; }
      const pad = (hi - lo) * 0.08; lo -= pad; hi += pad;
      const YM = (v: number) => T + (1 - (v - lo) / (hi - lo)) * (h - T - B);
      const step = Math.max(1, Math.ceil(pts.length / 600));
      let d = "";
      for (let i = 0; i < pts.length; i += step) d += `${d ? "L" : "M"}${X(pts[i][0]).toFixed(1)},${YM(pts[i][1]).toFixed(1)}`;
      root.append(svg("path", { d, class: "mkt" }));
      for (let k = 0; k <= 4; k++) {
        const v = lo + ((hi - lo) * k) / 4;
        root.append(svg("text", { x: W - R + 4, y: YM(v) + 3, "text-anchor": "start", class: "axis" }, `${num(v, 2)}${unit}`));
      }
    }
    if (hist.length > 1) {
      // a gap of more than 10 days without a reading in the 45-day window lifts the pen
      let d = "", prev = 0;
      for (const [day, v] of hist) {
        const ts = Date.parse(day);
        d += `${d && ts - prev < 11 * 86400000 ? "L" : "M"}${X(day).toFixed(1)},${YT(v).toFixed(1)}`;
        prev = ts;
      }
      root.append(svg("path", { d, class: "tone" }));
    }
    for (const ev of events) {
      const day = String(ev.published_at ?? "").slice(0, 10);
      if (!day || ev.net == null || Date.parse(day) < t0) continue;
      const c = svg("circle", { cx: X(day).toFixed(1), cy: YT(ev.net).toFixed(1), r: 3, class: `ev ${ev.stance ?? "none"}` });
      c.append(svg("title", {}, `${day} · ${ev.title ?? ""} · ${sgn(ev.net, 2)}`));
      root.append(c);
    }
    return root;
  };
  const paint = () => {
    const w = Math.round(box.clientWidth);
    if (!w || w === last) return;
    last = w;
    box.replaceChildren(draw(w));
  };
  new ResizeObserver(() => { if (box.isConnected) paint(); }).observe(box);
  requestAnimationFrame(paint);
  return box;
}

/** Great-circle points between two [lat, lon] (unwrapped for the Pacific view). */
function greatCircle(a: [number, number], b: [number, number], n = 64): L.LatLngTuple[] {
  const r = Math.PI / 180;
  const v = ([la, lo]: [number, number]) => [Math.cos(la * r) * Math.cos(lo * r), Math.cos(la * r) * Math.sin(lo * r), Math.sin(la * r)];
  const A = v(a), B = v(b);
  const d = Math.acos(Math.min(1, A[0] * B[0] + A[1] * B[1] + A[2] * B[2]));
  const out: L.LatLngTuple[] = [];
  let prev: number | null = null;
  for (let i = 0; i <= n; i++) {
    const f = i / n, s1 = Math.sin((1 - f) * d) / Math.sin(d), s2 = Math.sin(f * d) / Math.sin(d);
    const x = s1 * A[0] + s2 * B[0], y = s1 * A[1] + s2 * B[1], z = s1 * A[2] + s2 * B[2];
    let lon = Math.atan2(y, x) / r;
    const lat = Math.atan2(z, Math.hypot(x, y)) / r;
    if (prev != null) while (lon - prev > 180) lon -= 360;
    if (prev != null) while (prev - lon > 180) lon += 360;
    if (prev == null && lon < 0) lon += 360;
    prev = lon;
    out.push([lat, lon]);
  }
  return out;
}

/** Where each PortWatch chokepoint is (geography, matched on PortWatch's own names). */
const CHOKE_AT: [RegExp, number, number][] = [[/suez/i, 30.6, 32.34], [/panama/i, 9.08, -79.68], [/hormuz/i, 26.57, 56.25], [/mandeb/i, 12.58, 43.33],
  [/malacca/i, 2.5, 101.4], [/good hope/i, -34.9, 18.5], [/bosp/i, 41.12, 29.07], [/gibraltar/i, 35.95, -5.6]];
const chokeAt = (name: string): [number, number] | null => { const x = CHOKE_AT.find(([rx]) => rx.test(name)); return x ? [x[1], x[2]] : null; };

/** OSM base (the same filtered tiles as AIR/SHIP), shared by the main map and the insets. */
function base(map: L.Map) {
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19, updateWhenZooming: false,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>',
  }).addTo(map);
  map.attributionControl?.setPrefix(false);
}

// ------------------------------------------------------------------ the function

register({
  name: "KRNS",
  title: ["AI · Logística global, ciclos macro e policy listener", "AI · Global logistics, macro cycles and policy listener"],
  ownTab: true,
  tails: ["OVERVIEW", "LOGISTICS", "POLICY", "CYCLE", "NEWS"],
  usage: "KRNS [OVERVIEW|LOGISTICS|POLICY|CYCLE|NEWS]",
  examples: ["KRNS", "KRNS POLICY", "KRNS LOGISTICS"],
  help: [
    "KRNS AI — painel para antecipar movimentos de mercado, em cinco visões. Faixa de sinais (sempre visível): tom do Fed, do BCE, do Copom, do BoE e do BoJ; escalas em portos da China, da Costa Oeste dos EUA e do Brasil; trânsito nos três maiores chokepoints; emprego e indústria dos EUA, Treasury de 2 anos, WTI e quantos países estão em fase de melhora do ciclo. (1) Visão geral: mapa, tabela de portos e chokepoints (média de 7 dias vs os 28 anteriores, por tipo de navio), o feed do listener e o ciclo ou as manchetes. (2) Logística: mapa do Pacífico com a rota China → Costa Oeste dos EUA, portos do mundo (IMF PortWatch, AIS) coloridos pelo tipo dominante, rede de rotas, cartões por grupo de portos com o nowcast de comércio do FMI, insets China e Shanghai (AIS ao vivo via SHIP/AISStream quando há chave). O PortWatch publica com ~1 semana de defasagem e tem uma cota de requisições compartilhada: quando ela se esgota o painel mostra o último dado e tenta de novo. (3) Política monetária: histórico do tom de cada banco contra o juro de referência (Treasury 2 anos, zona do euro 2 anos AAA, DI1 1 ano), o que o juro fez 1, 5 e 20 pregões depois de comunicados hawkish e dovish, o redline do último comunicado contra o anterior (frases incluídas, retiradas e reescritas) e as leituras com as frases usadas. O listener lê discursos, comunicados e atas do Fed, do BCE, do Copom, do BoE e do BoJ com um léxico hawkish/dovish (inglês e português, com negação). (4) Ciclo macro por país (CYCL — OECD CLI). (5) Notícias por tema (Bing News/Google News) e petróleo. ✦ Resumo, ✦ Ler com IA e ✦ Explicar usam sua chave Anthropic (sob demanda, dentro do teto diário). Abre numa aba própria. No mapa, os círculos âmbar são os trânsitos por dia de cada chokepoint (PortWatch, média de 7 dias) e as rotas que passam por um deles são mais grossas quanto mais trânsitos ele tem; não há fonte gratuita de posições AIS para o oceano todo, só Shanghai com chave AISStream.",
    "KRNS AI — a dashboard to anticipate market moves, in five views. Signal strip (always visible): the tone of the Fed, the ECB, the Copom, the BoE and the BoJ; port calls in China, the US West Coast and Brazil; transits through the three busiest chokepoints; US jobs and industry, the 2-year Treasury, WTI and how many countries are in an improving cycle phase. (1) Overview: map, ports and chokepoints table (7-day mean against the 28 days before, by vessel type), the listener's feed and the cycle or the headlines. (2) Logistics: a Pacific map with the China → US West Coast lane, the world's ports (IMF PortWatch, AIS) coloured by dominant type, the route network, cards per port group with the IMF trade nowcast, China and Shanghai insets (live AIS via SHIP/AISStream when keyed). PortWatch publishes about a week behind and has a request quota shared by all its users: when it runs out the dashboard shows the last data and tries again. (3) Policy: each bank's tone history against its reference yield (2-year Treasury, euro-area 2-year AAA, DI1 1 year), what the yield did 1, 5 and 20 sessions after hawkish and dovish statements, the redline of the latest statement against the previous one (sentences added, removed and reworded) and the readings with the sentences used. The listener reads Fed, ECB, Copom, BoE and BoJ speeches, statements and minutes with a hawkish/dovish lexicon (English and Portuguese, negation-aware). (4) The macro cycle per country (CYCL — OECD CLI). (5) Topic news (Bing News/Google News) and oil. ✦ Brief, ✦ AI reading and ✦ Explain use your Anthropic key (on demand, within the daily ceiling). Opens in a tab of its own. On the map the amber circles are each chokepoint's transits a day (PortWatch, 7-day mean) and the routes that pass one are thicker the more transits it has; there is no free AIS source for the whole ocean, only Shanghai with an AISStream key.",
  ],
  async render(v: View) {
    v.tool.replaceChildren();
    const sig = v.signal;
    const timers: number[] = [];
    const every = (ms: number, fn: () => void) => timers.push(window.setInterval(() => { if (!sig.aborted && !document.hidden) fn(); }, ms));
    const blobs: string[] = [];
    v.onDispose(() => { timers.forEach(clearInterval); blobs.forEach((u) => URL.revokeObjectURL(u)); });
    const open = (cmd: string) => { const [fn, ...tails] = cmd.split(" "); v.newTab?.({ fn, tails }); };

    // ---------------------------------------------------------------- state
    const tail = (v.ctx.tails[0] ?? "").toLowerCase();
    const st = {
      view: (VIEWS.find(([id]) => id === tail)?.[0] ?? "overview") as ViewId,
      g: {} as Record<string, any>, gErr: {} as Record<string, string>, chinaGroup: "CHN", brazilGroup: "BRA",
      choke: null as any, chokeErr: "", ports: null as any, routes: null as any,
      listener: null as any, listenerErr: "", trends: null as any, cycles: null as any, cyclesErr: "",
      news: {} as Record<string, any>, newsErr: {} as Record<string, string>, topic: "CHUS",
      ais: null as any, aisKey: null as boolean | null, aisErr: "", oil: null as any, oilErr: "",
      ai: {} as Record<string, any>, signals: {} as Record<string, any[]>, sigErr: {} as Record<string, string>,
      bank: "FED", toneDays: 730, tone: {} as Record<string, any>, toneErr: {} as Record<string, string>,
      redline: {} as Record<string, any>, redlineErr: {} as Record<string, string>, redlineAi: {} as Record<string, any>,
      cycleFilter: "all" as "all" | "mfg" | "usmca", side: "cycle" as "cycle" | "news",
      brief: null as any, briefOpen: false, briefBusy: false,
    };
    const subtitle = () => v.subtitle(t(...VIEWS.find(([id]) => id === st.view)![1]));

    let pal = palette();
    // ---------------------------------------------------------------- skeleton
    const mapBox = el("div", { class: "krns-map" });
    const links = svg("svg", { class: "krns-links" }) as SVGSVGElement;
    const insetChina = el("div", { class: "krns-inset" });
    const insetSha = el("div", { class: "krns-inset" });
    const scaleBox = el("div", { class: "krns-scale" });
    const coords = el("div", { class: "krns-coords" });
    const legend = el("div", { class: "krns-legend" });
    const badges = el("div", { class: "krns-badges" });
    const viewSeg = el("div", { class: "seg", role: "tablist" });
    const menuBtn = el("button", { type: "button", class: "ibtn", title: t("Menu do KRNS AI", "KRNS AI menu"), "aria-haspopup": "menu", "aria-expanded": "false" }, icon("menu", 16));
    const briefBtn = el("button", { type: "button", class: "btn sm krns-ai-btn",
      title: t("Resumo do painel pela IA com sua chave Anthropic (custo pequeno, dentro do teto diário; um por dia)", "AI brief of the dashboard with your Anthropic key (small cost, within the daily ceiling; one a day)") },
      t("✦ Resumo", "✦ Brief")) as HTMLButtonElement;
    const top = el("header", { class: "krns-top" }, menuBtn, el("span", { class: "krns-title" }, "KRNS"), el("span", { class: "krns-brand" }, "KRNS AI"),
      viewSeg, el("span", { class: "krns-fill" }), badges, briefBtn);
    const briefBox = el("section", { class: "krns-brief", hidden: true });
    const strip = el("div", { class: "krns-strip" });
    const ovTable = el("section", { class: "krns-card krns-a-tbl" });
    const ovFeed = el("section", { class: "krns-card krns-a-feed" });
    const ovSide = el("section", { class: "krns-card krns-a-side" });
    const logCol = el("div", { class: "krns-a-log" });
    const page = el("div", { class: "krns-a-page" });
    const insets = el("div", { class: "krns-insets" },
      el("div", { class: "krns-inset-w" }, insetChina, el("div", { class: "krns-inset-t" }, "China")),
      el("div", { class: "krns-inset-w" }, insetSha, el("div", { class: "krns-inset-t" }, "Shanghai"), el("div", { class: "krns-inset-note" })));
    const stage = el("div", { class: "krns-stage krns-a-map" }, mapBox, links, insets, el("div", { class: "krns-bl" }, scaleBox, coords), legend);
    const main = el("div", { class: "krns-main" }, stage, ovFeed, ovTable, ovSide, logCol, page);
    const root = el("div", { class: "krns", "data-view": st.view }, top, briefBox, strip, main);
    root.style.setProperty("--krns-tiles", tileFilter());
    v.body.replaceChildren(root);

    // ---------------------------------------------------------------- main map
    const map = L.map(mapBox, { zoomControl: false, minZoom: 1, maxZoom: 12, worldCopyJump: true, zoomSnap: 0.25, attributionControl: true });
    // Never wider than ~1.4 worlds: the three copies then always cover the view.
    const minZoom = () => { const w = mapBox.clientWidth; if (w) map.setMinZoom(Math.max(1, Math.ceil(Math.log2(w / (256 * 1.4)) * 4) / 4)); };
    minZoom();
    base(map);
    map.attributionControl.addAttribution('<a href="https://portwatch.imf.org" target="_blank" rel="noopener">IMF PortWatch</a>');
    const fitView = () => map.fitBounds(VIEW, { padding: [0, 0] });
    fitView();
    // Until the user drags or zooms, a resized panel (maximise, layout or view change) re-frames the Pacific view.
    let moved = false;
    map.on("dragstart", () => { moved = true; });
    mapBox.addEventListener("wheel", () => { moved = true; }, { passive: true });
    mapBox.addEventListener("dblclick", () => { moved = true; });
    const canvas = L.canvas({ padding: 0.3 });
    const routesLayer = L.layerGroup().addTo(map);
    const portsLayer = L.layerGroup().addTo(map);
    const chokeLayer = L.layerGroup().addTo(map);
    const cyclesLayer = L.layerGroup().addTo(map);
    const laneLayer = L.layerGroup().addTo(map);
    const scale = L.control.scale({ metric: true, imperial: true, maxWidth: 170, position: "bottomleft" }).addTo(map);
    scaleBox.append(scale.getContainer()!);
    const boxes = COPIES.map((off) => L.rectangle([[CHINA_BOX[0], CHINA_BOX[1] + off], [CHINA_BOX[2], CHINA_BOX[3] + off]],
      { color: pal.accent, weight: 2, fill: false, dashArray: "6 5", interactive: false }).addTo(map));
    const paintCoords = (ll: L.LatLng | null) => {
      const c = ll ?? map.getCenter();
      const lon = ((((c.lng + 180) % 360) + 360) % 360) - 180;
      fill(coords, el("span", {}, `Lat ${c.lat.toFixed(4)}`), el("span", {}, `Long ${lon.toFixed(4)}`));
    };
    map.on("mousemove", (e: L.LeafletMouseEvent) => paintCoords(e.latlng));
    paintCoords(null);

    // the China → US West Coast lane: halo band, dashed centre line, label (in the accent colour)
    const paintLane = () => {
      laneLayer.clearLayers();
      for (const off of COPIES) {
        const lane = greatCircle(SHANGHAI, LA_LB).map(([la, lo]) => [la, lo + off] as L.LatLngTuple);
        L.polyline(lane, { color: pal.accent, weight: 22, opacity: 0.12, lineCap: "round", interactive: false }).addTo(laneLayer);
        L.polyline(lane, { color: pal.accent, weight: 3, opacity: 0.95, dashArray: "14 10", interactive: false }).addTo(laneLayer);
        L.marker(lane[Math.round(lane.length * 0.5)], { interactive: false, icon: L.divIcon({ className: "krns-lane-label", html: t("China - EUA", "China - US"), iconSize: [0, 0] }) }).addTo(laneLayer);
      }
    };
    paintLane();

    // insets (static views; a click flies the main map there)
    const inset = (box: HTMLElement, b: [number, number, number, number]) => {
      const m = L.map(box, { zoomControl: false, attributionControl: false, dragging: false, scrollWheelZoom: false, doubleClickZoom: false,
                             boxZoom: false, keyboard: false, touchZoom: false, zoomSnap: 0.25 });
      base(m);
      const fit = () => m.fitBounds([[b[0], b[1]], [b[2], b[3]]]);
      fit();
      m.on("click", () => { moved = true; map.flyToBounds([[b[0], b[1]], [b[2], b[3]]], { duration: 0.8 }); });
      return { m, fit, ports: L.layerGroup().addTo(m), ais: L.layerGroup().addTo(m), can: L.canvas({ padding: 0.2 }) };
    };
    const inChina = inset(insetChina, CHINA_BOX);
    const inSha = inset(insetSha, SHA_BOX);

    // connector lines: box corners on the main map → top corners of the insets (Logistics view only)
    const paintLinks = () => {
      const sr = stage.getBoundingClientRect();
      if (!sr.width || insets.offsetParent === null || getComputedStyle(insets).display === "none") { links.replaceChildren(); return; }
      links.setAttribute("viewBox", `0 0 ${sr.width} ${sr.height}`);
      const mr = mapBox.getBoundingClientRect();
      const pt = (lat: number, lon: number) => { const p = map.latLngToContainerPoint([lat, lon]); return [p.x + mr.left - sr.left, p.y + mr.top - sr.top]; };
      const mid = (CHINA_BOX[1] + CHINA_BOX[3]) / 2, cx = mr.width / 2;
      const off = COPIES.reduce((best, o) => (Math.abs(map.latLngToContainerPoint([CHINA_BOX[0], mid + o]).x - cx)
        < Math.abs(map.latLngToContainerPoint([CHINA_BOX[0], mid + best]).x - cx) ? o : best), 0);
      const bl = pt(CHINA_BOX[0], CHINA_BOX[1] + off), br = pt(CHINA_BOX[0], CHINA_BOX[3] + off);
      const a = insetChina.getBoundingClientRect(), b = insetSha.getBoundingClientRect();
      const lines = [[bl, [a.left - sr.left + a.width * 0.5, a.top - sr.top]], [br, [b.left - sr.left + b.width * 0.5, b.top - sr.top]]];
      links.replaceChildren(...lines.map(([p, q]) => svg("line", { x1: p[0], y1: p[1], x2: q[0], y2: q[1], class: "krns-link" })));
    };
    map.on("move zoom resize", paintLinks);
    const ro = new ResizeObserver(() => {
      if (!root.isConnected || !stage.clientWidth) return;
      map.invalidateSize({ debounceMoveend: true });
      minZoom();
      if (!moved) fitView();
      inChina.m.invalidateSize(); inSha.m.invalidateSize();
      inChina.fit(); inSha.fit();
      requestAnimationFrame(paintLinks);
    });
    ro.observe(stage);
    v.onDispose(() => { ro.disconnect(); map.remove(); inChina.m.remove(); inSha.m.remove(); });

    // ---------------------------------------------------------------- map layers
    const paintRoutes = () => {
      routesLayer.clearLayers();
      // A route that passes within 2.5° of a chokepoint is drawn thicker by that chokepoint's transits (PortWatch).
      const choke = ((st.choke?.chokepoints ?? []) as any[]).flatMap((c) => { const at = chokeAt(c.name), n = c.summary.total.last7; return at && n != null ? [{ at, n }] : []; });
      const top = Math.max(1, ...choke.map((c) => c.n));
      for (const line of st.routes?.lines ?? []) {
        const n = Math.max(0, ...choke.filter((c) => (line as [number, number][]).some(([lo, la]) => Math.abs(la - c.at[0]) < 2.5 && Math.abs(lo - c.at[1]) < 2.5)).map((c) => c.n));
        const weight = 0.7 + 2.1 * (n / top);
        let seg: L.LatLngTuple[] = [];
        let prev: number | null = null;
        const flush = () => {
          if (seg.length > 1) for (const off of COPIES) {
            L.polyline(seg.map(([la, lo]) => [la, lo + off] as L.LatLngTuple), { renderer: canvas, color: pal["text-muted"], weight, opacity: weight > 0.7 ? 0.6 : 0.45, interactive: false }).addTo(routesLayer);
          }
          seg = [];
        };
        let pLon = 0, pLat = 0;
        for (const [lon, lat] of line as [number, number][]) {
          const x = plon(lon);
          if (prev != null && Math.abs(x - prev) > 180) {
            const f = (SEAM - pLon) / (lon - pLon || 1), la = pLat + f * (lat - pLat);
            seg.push([la, prev > x ? SEAM + 360 : SEAM]);
            flush();
            seg.push([la, prev > x ? SEAM : SEAM + 360]);
          }
          seg.push([lat, x]);
          prev = x; pLon = lon; pLat = lat;
        }
        flush();
      }
    };
    const dominant = (r: any[]): Kind | null => {
      const vals = [r[6], r[7], r[8], r[9]].map((x) => x ?? -1);
      const best = Math.max(...vals);
      return best > 0 ? KINDS[vals.indexOf(best)] : null;
    };
    const kindColor = (k: Kind | null) => (k ? pal[KIND_TOKEN[k]] : pal["text-muted"]);
    const portTip = (r: any[]) => `<b>${esc(r[1])}</b> · ${esc(r[2])}<br>${KINDS.map((k, i) => `${t(...KIND_NAME[k])}: ${r[6 + i] == null ? "—" : num(r[6 + i], 0)}`).join(" · ")}`
      + `<br><span class="m">${t("navios distintos (PortWatch)", "distinct vessels (PortWatch)")}</span>`;
    const paintPorts = () => {
      portsLayer.clearLayers(); inChina.ports.clearLayers(); inSha.ports.clearLayers();
      for (const r of st.ports?.ports ?? []) {
        const tot = r[5];
        if (tot == null) continue;
        const k = dominant(r);
        const rad = Math.max(1.4, Math.min(7, Math.sqrt(tot) / 9));
        for (const off of COPIES) {
          L.circleMarker([r[3], plon(r[4]) + off], { renderer: canvas, radius: rad, stroke: false, fillColor: kindColor(k), fillOpacity: 0.8 })
            .bindTooltip(portTip(r), { className: "krns-tip", direction: "top" }).addTo(portsLayer);
        }
        if (r[3] >= CHINA_BOX[0] - 2 && r[3] <= CHINA_BOX[2] + 2 && r[4] >= CHINA_BOX[1] - 2 && r[4] <= CHINA_BOX[3] + 2) {
          L.circleMarker([r[3], r[4]], { renderer: inChina.can, radius: Math.max(1.5, rad * 0.8), stroke: false, fillColor: kindColor(k), fillOpacity: 0.9 }).addTo(inChina.ports);
          L.circleMarker([r[3], r[4]], { renderer: inSha.can, radius: Math.max(3, rad), color: pal["bg-panel"], weight: 1, fillColor: kindColor(k), fillOpacity: 0.9 })
            .bindTooltip(portTip(r), { className: "krns-tip" }).addTo(inSha.ports);
        }
      }
    };
    const paintChoke = () => {
      chokeLayer.clearLayers();
      const list = (st.choke?.chokepoints ?? []) as any[];
      const top = Math.max(1, ...list.map((c) => c.summary.total.last7 ?? 0));
      for (const c of list) {
        const at = chokeAt(c.name), n = c.summary.total.last7, chg = c.summary.total.chg_pct;
        if (!at || n == null) continue;
        for (const off of COPIES) {
          L.circleMarker([at[0], plon(at[1]) + off], { renderer: canvas, radius: 4 + 9 * Math.sqrt(n / top), color: pal["accent"], weight: 1.5, fillColor: pal["accent"], fillOpacity: 0.18 })
            .bindTooltip(`<b>${esc(c.name)}</b><br>${num(n, 0)} ${t("trânsitos/dia (média de 7 dias)", "transits a day (7-day mean)")}${chg == null ? "" : ` · ${chg > 0 ? "+" : ""}${num(chg, 1)}% ${t("vs 28 dias", "vs 28 days")}`}`
              + `<br><span class="m">PortWatch · ${date(c.latest)}</span>`, { className: "krns-tip", direction: "top" }).addTo(chokeLayer);
        }
      }
    };
    const paintCyclesLayer = () => {
      cyclesLayer.clearLayers();
      const only = st.view === "cycle" && st.cycleFilter === "usmca" ? USMCA : st.view === "cycle" && st.cycleFilter === "mfg" ? MFG : null;
      for (const c of (st.cycles?.countries ?? []) as any[]) {
        const at = CENTROID[c.code];
        if (!at || !c.phase || (only && !only.has(c.code))) continue;
        const col = PHASE_COLOR[c.phase as Phase];
        const [dx, dy] = LABEL_SHIFT[c.code] ?? [0, 0];
        for (const off of COPIES) {
          L.marker([at[0], plon(at[1]) + off], {
            title: `${settings.lang === "en" ? c.name_en ?? c.name : c.name} · ${t(...PHASE_NAME[c.phase as Phase])} · ${c.months} ${t("meses", "months")} · ${date(c.date)}`,
            icon: L.divIcon({ className: "krns-cyc", iconSize: [0, 0],
              html: `<span style="border-color:${col};transform:translate(calc(-50% + ${dx}px),calc(-50% + ${dy}px))"><i style="background:${col}"></i>${c.code}</span>` }),
          }).on("click", () => setView("cycle")).addTo(cyclesLayer);
        }
      }
    };
    const paintAis = () => {
      inSha.ais.clearLayers();
      const note = insets.querySelector(".krns-inset-note") as HTMLElement;
      if (st.aisKey === false) return fill(note, t("AIS: sem fonte — chave AISSTREAM_API_KEY em SOURCES", "AIS: no source — AISSTREAM_API_KEY in SOURCES"));
      if (st.aisKey === null) return fill(note, st.aisErr ? t(`AIS indisponível: ${st.aisErr}`, `AIS unavailable: ${st.aisErr}`) : t("AIS: conectando…", "AIS: connecting…"));
      const vs: any[] = st.ais?.vessels ?? [];
      const col = (g: string | null) => (g === "tanker" ? pal[KIND_TOKEN.tankers] : g === "cargo" ? pal["text-primary"] : pal["text-muted"]); // AIS has no container/bulk split
      for (const s of vs.slice(0, 1500)) {
        if (s.lat == null || s.lon == null) continue;
        L.circleMarker([s.lat, s.lon], { renderer: inSha.can, radius: 2.2, stroke: false, fillColor: col(s.type_group), fillOpacity: 0.95 })
          .bindTooltip(`${esc(s.name ?? s.mmsi)}${s.sog_kn != null ? ` · ${num(s.sog_kn, 1)} kn` : ""}`, { className: "krns-tip" }).addTo(inSha.ais);
      }
      const on = st.ais?.status?.connected;
      fill(note, !st.ais ? t("AIS: conectando…", "AIS: connecting…")
        : vs.length ? `AIS ${t("ao vivo", "live")} (AISStream): ${vs.length} ${t("navios", "vessels")}${st.ais.subscribed === false ? t(" (cache)", " (cached)") : ""}`
        : on ? t("AIS ao vivo: nenhuma posição recebida aqui ainda — a cobertura terrestre do AISStream na China é limitada",
                 "AIS live: no position received here yet — AISStream's terrestrial coverage in China is limited")
        : t("AIS: desconectado — ", "AIS: disconnected — ") + (st.ais.status?.last_error ?? ""));
    };
    const paintLegend = () => fill(legend,
      ...KINDS.map((k) => el("span", {}, el("i", { style: { background: `var(--${KIND_TOKEN[k]})` } }), t(...KIND_NAME[k]))),
      el("span", { class: "m" }, t("portos: tipo dominante", "ports: dominant type")),
      el("span", { class: "m" }, t("círculo âmbar: trânsitos/dia no chokepoint", "amber circle: transits a day at the chokepoint")));

    // ---------------------------------------------------------------- shared pieces
    const skeleton = (n = 3) => el("div", { class: "krns-skel" }, ...[78, 46, 64, 70, 52].slice(0, n).map((w) => el("i", { style: { width: `${w}%` } })));
    const errLine = (m: string) => el("div", { class: "krns-err", title: m }, m);
    const cardHead = (title: string, ...right: (Node | string | null)[]) => el("div", { class: "krns-card-h" }, el("h3", {}, title), el("span", { class: "krns-fill" }), ...right.filter((x) => x != null) as (Node | string)[]);
    const openBtn = (cmd: string) => el("button", { type: "button", class: "btn ghost sm krns-open", title: t(`Abrir ${cmd} numa nova aba`, `Open ${cmd} in a new tab`), onclick: () => open(cmd) }, el("span", { class: "mn" }, cmd), " ›");
    const stanceTxt = (s: string | null | undefined) => (s === "hawkish" ? "HAWKISH" : s === "dovish" ? "DOVISH" : s === "neutral" ? t("NEUTRO", "NEUTRAL") : t("SEM SINAL", "NO SIGNAL"));
    const stanceChip = (s: string | null | undefined, net?: number | null) => el("span", { class: `krns-stance ${s ?? "none"}` },
      stanceTxt(s), net != null && s ? ` ${sgn(net, 2)}` : "");
    const levelTxt = (l: string) => (l === "high" ? t("ALTO", "HIGH") : l === "medium" ? t("MÉDIO", "MEDIUM") : t("BAIXO", "LOW"));
    const arrowOf = (d: string) => (d === "up" ? "▲" : d === "down" ? "▼" : "◆");
    const bankName = (b: string) => (st.listener?.bank_names?.[b] ? t(st.listener.bank_names[b][0], st.listener.bank_names[b][1]) : BANKS.find(([id]) => id === b)?.[1] ?? b);
    const kindName = (k: string) => (st.listener?.kinds?.[k] ? t(st.listener.kinds[k][0], st.listener.kinds[k][1]) : k);
    const online = (d: any, err: string) => el("span", { class: "krns-online", title: err || "" },
      el("i", { class: `dot ${err && !d ? "bad" : !d ? "" : d.stale || err ? "warn" : "ok"}` }), err && !d ? "Offline" : !d ? t("Carregando", "Loading") : d.stale || err ? t("Cache", "Cached") : "Online");
    /** 7-day mean of all vessel types of a port group (null where a type is missing). */
    const totalMa = (d: any): (number | null)[] => (d?.ma7?.containers ?? []).map((_: any, i: number) =>
      KINDS.some((k) => d.ma7[k][i] == null) ? null : KINDS.reduce((s, k) => s + d.ma7[k][i], 0));

    // ---------------------------------------------------------------- header: views, badges, menu
    const setView = (id: ViewId) => {
      if (st.view === id) return;
      st.view = id;
      root.dataset.view = id;
      subtitle();
      paintViews(); paintPage(); paintCyclesLayer();
      if (id === "policy") { loadTone(); loadRedline(); }
      if (id === "cycle" && !st.trends) loadTrends();
      if (id === "news") { loadOil(); }
      if (id === "logistics") loadAis();
    };
    const paintViews = () => fill(viewSeg, ...VIEWS.map(([id, name]) => el("button", { type: "button", role: "tab", "aria-selected": String(st.view === id), onclick: () => setView(id) }, t(...name))));
    const paintBadges = () => {
      const pw = st.g.CHN;
      const lst = st.listener;
      fill(badges,
        el("span", { class: `badge ${pw ? (pw.stale ? "stale" : "manual") : st.gErr.CHN ? "error" : "manual"}`, title: st.gErr.CHN || t("IMF PortWatch: último dia publicado", "IMF PortWatch: last day published") },
          `PortWatch ${pw?.latest ? dm(pw.latest) : st.gErr.CHN ? "!" : "…"}`),
        el("span", { class: `badge ${st.aisKey === false || st.aisErr ? "warn" : "manual"}`, title: st.aisErr || "" },
          st.aisKey === false ? t("AIS sem fonte", "AIS no source") : st.aisKey === null && st.aisErr ? t("AIS indisponível", "AIS unavailable") : "AIS"),
        el("span", { class: `badge ${lst ? (lst.stale ? "stale" : "manual") : st.listenerErr ? "error" : "manual"}`, title: st.listenerErr || t("Listener: última leitura dos feeds", "Listener: last read of the feeds") },
          `Listener ${lst ? ago(lst.fetched_at) : st.listenerErr ? "!" : "…"}`));
    };
    const hmenu = el("div", { class: "menu krns-hmenu", role: "menu", hidden: true });
    document.body.append(hmenu);   // .menu is position: fixed, and .krns (a size container) would become its containing block
    v.onDispose(() => hmenu.remove());
    const closeH = () => { hmenu.hidden = true; menuBtn.setAttribute("aria-expanded", "false"); menuBtn.classList.remove("open"); };
    const hItem = (label: string, fn: () => void, mn?: string) => el("div", { role: "menuitem", tabindex: "0", onclick: () => { closeH(); fn(); },
      onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); closeH(); fn(); } } },
      mn ? el("span", { class: "mn" }, mn) : null, el("span", { class: "tx" }, label));
    const paintH = () => fill(hmenu,
      el("div", { class: "mhead" }, t("Mapa", "Map")),
      hItem(t("Recentrar no Pacífico", "Re-centre on the Pacific"), () => { moved = false; fitView(); }),
      hItem(t("Rotas marítimas: mostrar/ocultar", "Shipping routes: show/hide"), () => (map.hasLayer(routesLayer) ? routesLayer.remove() : routesLayer.addTo(map))),
      hItem(t("Chokepoints: mostrar/ocultar", "Chokepoints: show/hide"), () => (map.hasLayer(chokeLayer) ? chokeLayer.remove() : chokeLayer.addTo(map))),
      st.aisKey ? hItem(t("Navios ao vivo (SHIP)", "Live vessels (SHIP)"), () => open("SHIP"), "SHIP")
        : hItem(t("AIS ao vivo requer chave AISStream (abrir SOURCES)", "Live AIS needs an AISStream key (open SOURCES)"), () => open("SOURCES"), "SOURCES"),
      el("hr"), el("div", { class: "mhead" }, "KRNS AI"),
      hItem(t("Reia — backtest de hipóteses", "Reia — hypothesis back-tests"), () => open("REIA"), "REIA"),
      hItem(t("Era — portfólios pelo ciclo", "Era — portfolios by the cycle"), () => open("ERA"), "ERA"),
      hItem(t("Atlas — macro → ações", "Atlas — macro → equities"), () => open("ATLAS"), "ATLAS"),
      hItem(t("Pluto — ranking quantamental", "Pluto — quantamental rank"), () => open("PLUTO"), "PLUTO"),
      hItem(t("Themis — contabilidade forense", "Themis — accounting forensics"), () => open("THEMIS"), "THEMIS"),
      hItem(t("Athena — debate de comitê", "Athena — committee debate"), () => open("ATHENA"), "ATHENA"),
      hItem(t("Argos — vigia das teses", "Argos — thesis monitor"), () => open("ARGOS"), "ARGOS"),
      hItem(t("Clio — nota pós-resultado", "Clio — post-result note"), () => open("CLIO"), "CLIO"),
      hItem(t("Pheme — sentimento das notícias", "Pheme — news sentiment"), () => open("PHEME"), "PHEME"),
      hItem(t("Mneme — análogos de eventos", "Mneme — event analogues"), () => open("MNEME"), "MNEME"),
      hItem(t("Delphi — descreva o filtro", "Delphi — describe a screen"), () => open("DELPHI"), "DELPHI"),
      hItem(t("Gaia — raio-x do setor", "Gaia — industry primer"), () => open("GAIA"), "GAIA"),
      hItem(t("Hermes — resumo diário", "Hermes — daily brief"), () => open("HERMES"), "HERMES"),
      el("hr"),
      hItem(t("Fontes e método", "Sources and method"), () => open("HELP KRNS")),
      hItem(t("Atualizar dados", "Refresh data"), () => { loadAll(); toast(t("KRNS: atualizando…", "KRNS: refreshing…")); }));
    menuBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      if (!hmenu.hidden) return closeH();
      paintH();
      const r = menuBtn.getBoundingClientRect();
      hmenu.style.left = `${r.left}px`; hmenu.style.top = `${r.bottom + 4}px`;
      hmenu.hidden = false; menuBtn.setAttribute("aria-expanded", "true"); menuBtn.classList.add("open");
    });
    hmenu.addEventListener("keydown", (e) => { if (e.key === "Escape") { closeH(); menuBtn.focus(); } });
    const outside = (e: MouseEvent) => { if (!hmenu.hidden && !hmenu.contains(e.target as Node) && !menuBtn.contains(e.target as Node)) closeH(); };
    document.addEventListener("mousedown", outside);
    v.onDispose(() => document.removeEventListener("mousedown", outside));

    // ---------------------------------------------------------------- the signal strip
    const tileValue = (x: any): string => {
      const val = x.value as number | null;
      if (val == null) return "—";
      if (x.unit === "tone") return sgn(val, 2);
      if (x.unit === "calls/d" || x.unit === "transits/d") return num(val, val < 100 ? 1 : 0);
      if (x.unit === "k/m") return `${sgn(val, 0)}k`;
      if (x.unit === "% y/y") return `${sgn(val, 1)}%`;
      if (x.unit === "%") return `${num(val, 2)}%`;
      if (x.unit === "US$") return num(val, 2);
      return `${num(val, 0)}${x.note ?? ""}`;
    };
    const tileChange = (x: any): [string, string] => {
      if (x.unit === "tone") return [x.note ? stanceTxt(x.note) : "", x.note === "hawkish" ? "down" : x.note === "dovish" ? "up" : ""];
      if (x.chg == null) return [x.unit === "k/m" && x.note ? x.note : "", ""];
      if (x.chg_unit === "bp 1M") return [`${sgn(x.chg, 0)} bp`, dirClass(-x.chg)];
      return [`${sgn(x.chg, 1)}%`, dirClass(x.chg)];
    };
    const unitName = (x: any) => (x.unit === "calls/d" ? t("escalas/dia", "calls/day") : x.unit === "transits/d" ? t("trânsitos/dia", "transits/day")
      : x.unit === "tone" ? t("tom 45d", "45d tone") : x.unit === "k/m" ? t("vagas/mês", "jobs/month") : x.unit === "% y/y" ? t("% a/a", "% y/y") : x.unit === "US$" ? "US$/bbl" : "");
    const tileOpen = (x: any) => {
      const o = x.open ?? {};
      if (o.fn) return v.newTab?.({ fn: o.fn, tails: o.tails ?? [] });
      if (o.bank) st.bank = o.bank;
      if (o.view) { const was = st.view; setView(o.view); if (was === o.view) { paintPage(); if (o.view === "policy") { loadTone(); loadRedline(); } } }
    };
    const tileEl = (x: any) => {
      const [chg, cls] = tileChange(x);
      const tip = [t(x.label[0], x.label[1]), unitName(x), x.chg_unit && x.chg != null ? `${sgn(x.chg, 2)} ${x.chg_unit}` : "", x.asof ? `${t("até", "to")} ${date(x.asof)}` : "",
                   x.stale ? t("cache (fonte falhou)", "cached (source failed)") : "", x.error ?? ""].filter(Boolean).join(" · ");
      return el("button", { type: "button", class: `krns-tile${x.error ? " off" : ""}`, title: tip, onclick: () => tileOpen(x) },
        el("span", { class: "krns-tile-l" }, x.stale ? el("i", { class: "dot warn" }) : null, t(x.label[0], x.label[1])),
        el("span", { class: "krns-tile-v" }, el("b", {}, x.error && x.value == null ? "—" : tileValue(x)), chg ? el("small", { class: cls }, chg) : null),
        x.spark?.length > 1 ? sparkline(x.spark, 96, 14) : el("span", { class: "krns-tile-n" }, x.error ? t("fonte indisponível", "source unavailable") : unitName(x)));
    };
    const paintStrip = () => fill(strip, ...SIGNAL_PARTS.map(([part, name, n]) => el("div", { class: "krns-sg" },
      el("span", { class: "cap" }, t(...name)),
      el("div", { class: "krns-tiles" }, ...(st.signals[part]
        ? st.signals[part].map(tileEl)
        : st.sigErr[part] ? [el("div", { class: "krns-tile off", title: st.sigErr[part] }, el("span", { class: "krns-tile-l" }, t(...name)), el("span", { class: "krns-tile-v" }, el("b", {}, "—")), el("span", { class: "krns-tile-n" }, t("fonte indisponível", "source unavailable")))]
        : Array.from({ length: n }, () => el("div", { class: "krns-tile wait" }, el("i"), el("i"), el("i"))))))));

    // ---------------------------------------------------------------- brief (HERMES)
    const paintBrief = () => {
      const b = st.brief;
      briefBtn.disabled = st.briefBusy;
      briefBtn.textContent = st.briefBusy ? t("✦ Resumindo…", "✦ Writing…") : t("✦ Resumo", "✦ Brief");
      briefBox.hidden = !b;
      if (!b) return;
      fill(briefBox,
        el("div", { class: "krns-brief-h" }, el("span", { class: "krns-ai-mark" }, "✦"), el("b", {}, b.headline),
          el("span", { class: "krns-fill" }), el("small", { class: "m" }, `${date(b.date)} · ${b.model ?? ""}`),
          el("button", { type: "button", class: "btn ghost sm", onclick: () => { st.briefOpen = !st.briefOpen; paintBrief(); } }, st.briefOpen ? t("Recolher", "Collapse") : t("Detalhes", "Details")),
          el("button", { type: "button", class: "ibtn sm", title: t("Fechar", "Close"), onclick: () => { st.brief = null; paintBrief(); } }, icon("close", 14))),
        st.briefOpen ? el("div", { class: "krns-brief-b" },
          el("ul", { class: "krns-points" }, ...(b.points ?? []).map((p: any) => el("li", {},
            el("span", { class: p.direction === "up" ? "up" : p.direction === "down" ? "down" : "m" }, arrowOf(p.direction)), el("b", {}, p.signal), el("span", {}, p.text)))),
          b.watch?.length ? el("div", { class: "krns-watch" }, el("span", { class: "cap" }, t("Acompanhar", "Watch")), ...b.watch.map((w: string) => el("span", { class: "pill" }, w))) : null,
          el("small", { class: "m" }, [b.note ?? "", b.missing?.length ? t(`sem dado: ${b.missing.join(", ")}`, `no data: ${b.missing.join(", ")}`) : ""].filter(Boolean).join(" · "))) : null);
    };
    const makeBrief = async (force = false) => {
      if (st.briefBusy) return;
      if (st.brief && !force) { st.briefOpen = true; return paintBrief(); }
      st.briefBusy = true; paintBrief();
      try {
        const r = await post("/api/krns/brief", { lang: settings.lang, force }, {}, { signal: sig, timeoutMs: 180_000 });
        if (r.disabled) toast(r.disabled); else { st.brief = r; st.briefOpen = true; }
      } catch (e) {
        if ((e as any)?.name !== "AbortError") toast(e instanceof Error ? e.message : String(e));
      } finally {
        st.briefBusy = false;
      }
      if (!sig.aborted) paintBrief();
    };
    briefBtn.addEventListener("click", (e) => makeBrief((e as MouseEvent).shiftKey));

    // ---------------------------------------------------------------- logistics: cards and tables
    const kindCell = (d: any, k: Kind) => {
      const s = d?.summary?.[k] ?? {};
      return el("div", { class: "krns-cell", title: s.last7 == null ? "" : `${t(...KIND_NAME[k])}: ${num(s.last7, 1)} ${t("escalas/dia (média 7d)", "calls/day (7d mean)")}`
                                                 + ` · ${t("28d anteriores", "prior 28d")} ${num(s.base28, 1)} · ${t("média da janela", "window mean")} ${num(s.avg, 1)}` },
        el("div", { class: "krns-cell-h" }, el("span", {}, t(...KIND_NAME[k])),
          el("small", {}, s.last7 == null ? "" : `${num(s.last7, s.last7 < 10 ? 1 : 0)}/${t("dia", "d")}`),
          el("b", { class: s.trend === "down" ? "down" : s.trend === "up" ? "up" : "" }, s.chg_pct == null ? "" : `${sgn(s.chg_pct)}%`)),
        spark((d?.ma7?.[k] ?? []).slice(-90), s.avg ?? null, s.trend ?? null));
    };
    const cardFoot = (d: any) => d ? el("div", { class: "krns-foot", title: [
        t("IMF PortWatch (AIS): escalas por dia por tipo de navio; valor = média dos últimos 7 dias; % = vs os 28 dias anteriores; linha pontilhada = média da janela.",
          "IMF PortWatch (AIS): port calls per day by vessel type; value = last 7 days' mean; % = vs the 28 days before; dotted line = the window's mean."),
        d.note ? t(d.note[0], d.note[1]) : ""].filter(Boolean).join("\n") },
      el("div", {}, `7d vs 28d · ${t("até", "to")} ${dm(d.latest)}${d.lag_days != null ? ` (${d.lag_days}d ${t("defas.", "lag")})` : ""}`),
      d.trade?.last ? el("div", {}, `${t("Comércio FMI", "IMF trade")} ${dm(d.trade.last.date, true)}: ${t("valor", "value")} `
        + `${num(d.trade.last.value, 1)}${d.trade.value_yoy != null ? ` (${sgn(d.trade.value_yoy)}% a/a)` : ""}`
        + ` · vol. ${num(d.trade.last.volume, 1)}${d.trade.volume_yoy != null ? ` (${sgn(d.trade.volume_yoy)}%)` : ""}`) : null) : null;
    const groupCard = (gid: string, title: Node | string, extra?: Node | null) => {
      const d = st.g[gid], err = st.gErr[gid] ?? "";
      return el("section", { class: "krns-card" },
        el("div", { class: "krns-card-h", title: d?.note ? t(d.note[0], d.note[1]) : "" }, el("h3", {}, title), extra ?? null, el("span", { class: "krns-fill" }), online(d, err)),
        err && !d ? errLine(err) : el("div", { class: "krns-grid" }, ...KINDS.map((k) => kindCell(d, k))), cardFoot(d));
    };
    const chinaSel = () => el("select", { class: "field sm krns-sel", "aria-label": t("Portos", "Ports"),
      onchange: (e: Event) => { st.chinaGroup = (e.target as HTMLSelectElement).value; paintLogCol(); loadGroup(st.chinaGroup); } },
      ...CHINA_GROUPS.map(([id, name]) => el("option", { value: id, selected: id === st.chinaGroup }, t(...name))));
    const brazilSel = () => el("select", { class: "field sm krns-sel", "aria-label": t("Portos", "Ports"),
      onchange: (e: Event) => { st.brazilGroup = (e.target as HTMLSelectElement).value; paintLogCol(); loadGroup(st.brazilGroup); } },
      ...BRAZIL_GROUPS.map(([id, name]) => el("option", { value: id, selected: id === st.brazilGroup }, t(...name))));
    const chgTd = (s: any) => el("td", { class: `n ${s?.trend === "up" ? "up" : s?.trend === "down" ? "down" : ""}` }, s?.chg_pct == null ? "" : `${sgn(s.chg_pct)}%`);
    /** Ports and chokepoints in one table; `mini` (the Logistics column, where the port cards already sit above) keeps
     *  only the chokepoints and drops the sparkline and date columns. */
    const flowTable = (mini: boolean) => {
      const head = el("thead", {}, el("tr", {}, el("th", {}, t("Fluxo", "Flow")), el("th", { class: "n", title: t("média dos últimos 7 dias, navios por dia", "last 7 days' mean, vessels a day") }, "7d"),
        el("th", { class: "n", title: t("vs os 28 dias anteriores", "against the 28 days before") }, "Δ 28d"), mini ? null : el("th", {}, "90d"),
        el("th", { class: "n" }, t("Cont.", "Cont.")), el("th", { class: "n" }, t("Petr.", "Tank.")), el("th", { class: "n" }, t("Gran.", "Bulk")),
        mini ? null : el("th", { class: "n" }, t("Até", "To"))));
      const span = mini ? "6" : "8";
      const sec = (name: string, note: Node | null) => el("tr", { class: "krns-sec" }, el("td", { colspan: span }, name, note));
      const portRow = (gid: string) => {
        const d = st.g[gid], err = st.gErr[gid];
        const name = d ? t(d.label[0], d.label[1]) : gid === "CHN" ? "China" : gid === "USWC" ? t("Costa Oeste dos EUA", "US West Coast") : t("Brasil", "Brazil");
        if (!d) return el("tr", { title: err ?? "" }, el("td", {}, name), el("td", { colspan: "7", class: err ? "krns-warn krns-ellip" : "muted" }, err ? err.replace(/^IMF PortWatch: /, "") : "…"));
        const s = d.summary;
        return el("tr", { tabindex: "0", title: d.note ? t(d.note[0], d.note[1]) : "", onclick: () => setView("logistics") },
          el("td", {}, d.stale ? el("i", { class: "dot warn", title: t("cache", "cached") }) : null, name),
          el("td", { class: "n" }, s.total.last7 == null ? "" : num(s.total.last7, s.total.last7 < 100 ? 1 : 0)), chgTd(s.total),
          el("td", { class: "krns-sp" }, sparkline(totalMa(d).slice(-90), 64, 14)), chgTd(s.containers), chgTd(s.tankers), chgTd(s.bulkers),
          el("td", { class: "n muted" }, dm(d.latest)));
      };
      const chokeRows = () => {
        if (!st.choke) return [el("tr", { title: st.chokeErr }, el("td", { colspan: span, class: st.chokeErr ? "krns-warn krns-wrap" : "muted" }, st.chokeErr || "…"))];
        return (st.choke.chokepoints as any[]).slice(0, mini ? 8 : 6).map((c) => el("tr", {},
          el("td", {}, c.name), el("td", { class: "n" }, c.summary.total.last7 == null ? "" : num(c.summary.total.last7, 0)), chgTd(c.summary.total),
          mini ? null : el("td", { class: "krns-sp" }, sparkline((c.ma7 as (number | null)[]).slice(-90), 64, 14)), chgTd(c.summary.containers), chgTd(c.summary.tankers), chgTd(c.summary.bulkers),
          mini ? null : el("td", { class: "n muted" }, dm(c.latest))));
      };
      return el("table", { class: "grid krns-flow" }, head, el("tbody", {},
        ...(mini ? [] : [sec(t("Portos · escalas por dia", "Ports · calls a day"), null), ...PORT_ROWS.map(portRow)]),
        ...(mini ? [] : [sec(t("Chokepoints · trânsitos por dia", "Chokepoints · transits a day"), st.choke?.stale ? el("i", { class: "dot warn", title: t("cache", "cached") }) : null)]), ...chokeRows()));
    };
    const paintOvTable = () => fill(ovTable,
      cardHead(t("Portos e chokepoints", "Ports and chokepoints"), el("span", { class: "m" }, "IMF PortWatch"),
        el("button", { type: "button", class: "btn ghost sm krns-open", onclick: () => setView("logistics") }, t("Logística ›", "Logistics ›"))),
      el("div", { class: "krns-scroll" }, flowTable(false)));
    const paintLogCol = () => fill(logCol,
      groupCard(st.chinaGroup, "China", chinaSel()),
      groupCard("USWC", el("span", {}, "China ", el("span", { class: "krns-swap" }, icon("swap", 12)), t(" EUA", " US")), el("span", { class: "m" }, t("Costa Oeste", "West Coast"))),
      groupCard(st.brazilGroup, t("Brasil", "Brazil"), brazilSel()),
      el("section", { class: "krns-card" }, cardHead(t("Chokepoints · trânsitos por dia", "Chokepoints · transits a day"), el("span", { class: "m" }, st.choke?.latest ? `${t("até", "to")} ${dm(st.choke.latest)}` : "")),
        el("div", { class: "krns-scroll" }, flowTable(true))));

    // ---------------------------------------------------------------- policy: feed, readings, tone, redline
    const aiBusy = new Set<string>();
    const readAi = async (it: any) => {
      if (aiBusy.has(it.key)) return;
      aiBusy.add(it.key);
      delete st.ai[it.key];
      paintPage();
      try {
        const r = await post("/api/krns/listener/ai", { key: it.key, lang: settings.lang }, {}, { signal: sig, timeoutMs: 120_000 });
        st.ai[it.key] = r.disabled ? { error: r.disabled } : r;
      } catch (e) {
        if ((e as any)?.name === "AbortError") return;
        st.ai[it.key] = { error: e instanceof Error ? e.message : String(e) };
      } finally {
        aiBusy.delete(it.key);
      }
      if (!sig.aborted) paintPage();
    };
    const aiBlock = (r: any) => el("div", { class: "krns-ai" },
      el("div", {}, el("span", { class: "krns-ai-mark" }, "✦ "), stanceChip(r.stance), r.score != null ? ` ${sgn(r.score, 0)}/5` : "", el("small", { class: "m" }, ` · ${r.model}${r.cached ? t(" · cache", " · cached") : ""}`)),
      r.intent ? el("p", {}, el("b", {}, t("Intenção: ", "Intent: ")), r.intent) : null,
      r.summary ? el("p", {}, r.summary) : null,
      r.impacts?.length ? el("div", { class: "krns-assets" }, ...r.impacts.map((x: any) => el("span", { class: x.direction, title: x.why }, `${arrowOf(x.direction)} ${x.asset}`))) : null,
      el("small", { class: "m" }, r.note ?? ""));
    const bankChips = () => el("div", { class: "krns-banks" }, ...BANKS.map(([b]) => {
      const x = st.listener?.banks?.[b];
      return el("button", { type: "button", class: `krns-bank${st.view === "policy" && st.bank === b ? " on" : ""}`, title: x?.n ? `${x.n} ${t("textos em 45 dias", "texts in 45 days")}` : t("sem sinal", "no signal"),
        onclick: () => { st.bank = b; if (st.view === "policy") { paintPage(); loadTone(); loadRedline(); } else setView("policy"); } },   // setView loads both
        el("span", {}, bankName(b)), el("b", { class: x?.stance === "hawkish" ? "down" : x?.stance === "dovish" ? "up" : "" }, x?.score == null ? "—" : sgn(x.score, 2)),
        el("small", {}, x?.stance ? stanceTxt(x.stance) : ""));
    }));
    const paintFeed = () => {
      const d = st.listener;
      const items: any[] = (d?.items ?? []).filter((x: any) => x.stance).slice(0, 14);
      fill(ovFeed, cardHead(t("Policy listener", "Policy listener"), el("span", { class: "m" }, d ? ago(d.fetched_at) : ""), openBtn("CENB")),
        bankChips(),
        !d ? (st.listenerErr ? errLine(st.listenerErr) : skeleton(4))
          : !items.length ? el("div", { class: "krns-none" }, t("nenhuma leitura com sinal nos últimos 60 dias", "no reading with a signal in the last 60 days"))
          : el("ul", { class: "krns-feed krns-scroll" }, ...items.map((it) => el("li", { tabindex: "0", onclick: () => { const was = st.view; st.bank = it.bank; setView("policy"); if (was === "policy") { paintPage(); loadTone(); loadRedline(); } },
              title: (it.evidence?.[0]?.text ?? "") },
              el("div", { class: "krns-feed-h" }, el("b", {}, it.bank === "BCB" ? "Copom" : it.bank), el("span", {}, `${kindName(it.kind)}${it.speaker && it.speaker !== "Copom" && it.speaker !== "FOMC" && it.speaker !== "ECB" ? ` · ${it.speaker}` : ""}`),
                el("span", { class: "krns-fill" }), el("small", {}, ago(it.published_at))),
              el("div", { class: "krns-feed-t" }, el("span", { class: "krns-ellip" }, it.title), stanceChip(it.stance, it.net),
                it.impact.level !== "low" ? el("span", { class: `krns-imp ${it.impact.level}` }, levelTxt(it.impact.level)) : null)))));
    };
    const readingsList = () => {
      const d = st.listener;
      if (!d) return st.listenerErr ? errLine(st.listenerErr) : skeleton(4);
      const items = (d.items as any[]).filter((x) => x.stance && x.bank === st.bank).slice(0, 12);
      if (!items.length) return el("div", { class: "krns-none" }, t("nenhuma leitura com sinal deste banco nos últimos 60 dias", "no reading with a signal from this bank in the last 60 days"));
      return el("ul", { class: "krns-list" }, ...items.map((it) => {
        const a = st.ai[it.key];
        return el("li", {},
          el("div", { class: "krns-ls-h" }, el("b", {}, kindName(it.kind)), it.speaker ? ` · ${it.speaker}` : "", el("small", {}, ` · ${ago(it.published_at)}`)),
          el("a", { href: it.url, target: "_blank", rel: "noopener" }, it.title),
          el("div", { class: "krns-ls-s" }, stanceChip(it.stance, it.net),
            el("span", { class: `krns-imp ${it.impact.level}` }, `${t("impacto", "impact")} ${levelTxt(it.impact.level)}`),
            it.basis === "summary" ? el("small", { class: "m" }, t("só título/resumo", "title/summary only")) : null,
            ...it.impact.assets.map((x: any) => el("span", { class: `krns-asset ${x.dir}` }, `${arrowOf(x.dir)} ${x.asset}`)),
            el("span", { class: "krns-fill" }),
            el("button", { type: "button", class: "btn sm krns-ai-btn", disabled: aiBusy.has(it.key),
              title: t("Leitura pela IA com sua chave Anthropic (custo pequeno, dentro do teto diário)", "AI reading with your Anthropic key (small cost, within the daily ceiling)"),
              onclick: () => readAi(it) }, aiBusy.has(it.key) ? t("✦ Lendo…", "✦ Reading…") : t("✦ Ler com IA", "✦ AI reading"))),
          ...it.evidence.slice(0, 2).map((e: any) => el("blockquote", { class: e.dir }, e.text)),
          a?.error ? errLine(a.error) : a ? aiBlock(a) : null);
      }), el("li", { class: "krns-method" }, t(d.method[0], d.method[1])));
    };
    const toneKey = () => `${st.bank}:${st.toneDays}`;
    const toneCard = () => {
      const d = st.tone[toneKey()], err = st.toneErr[toneKey()];
      const bf = d?.backfill;
      const days = el("div", { class: "seg sm" }, ...TONE_DAYS.map(([n, name]) => el("button", { type: "button", "aria-pressed": String(st.toneDays === n), onclick: () => { st.toneDays = n; paintPage(); loadTone(); } }, name)));
      const note = !d ? null : bf?.state === "running" ? el("span", { class: "badge info", title: t("lendo comunicados antigos, um a um; o histórico cresce a cada atualização", "reading older statements one by one; the history grows on each refresh") }, t("lendo histórico…", "reading history…"))
        : bf?.state === "error" ? el("span", { class: "badge warn", title: bf.error ?? "" }, t("histórico incompleto", "history incomplete")) : null;
      return el("section", { class: "krns-card" },
        cardHead(t("Tom e juro de referência", "Tone and reference yield"), note, days),
        !d ? (err ? errLine(err) : skeleton(4)) : el("div", {},
          el("div", { class: "krns-lg" }, el("span", {}, el("i", { class: "tone" }), t("tom (esq.)", "tone (left)")),
            el("span", {}, el("i", { class: "mkt" }), `${t(d.market.label[0], d.market.label[1])} (${t("dir.", "right")})`),
            el("span", {}, el("i", { class: "ev hawkish" }), el("i", { class: "ev dovish" }), el("i", { class: "ev neutral" }), t("comunicados e atas", "statements and minutes")),
            el("span", { class: "krns-fill" }),
            el("span", { class: "m" }, `${d.counts.readings} ${t("leituras desde", "readings since")} ${date(d.counts.first)}`)),
          d.history.length < 2 && !d.market.points.length ? el("div", { class: "krns-none" }, t("ainda sem histórico: ele começa agora e cresce com o tempo", "no history yet: it starts now and grows over time"))
            : toneChart(d.history, d.market.points, d.readings, d.market.unit),
          d.market.error ? el("div", { class: "krns-foot" }, `${t(d.market.label[0], d.market.label[1])}: ${d.market.error}`) : el("div", { class: "krns-foot" }, d.market.source ?? "")));
    };
    const reactionCard = () => {
      const d = st.tone[toneKey()];
      const r = d?.reaction;
      const row = (stance: string) => {
        const x = r.by_stance[stance];
        const cell = (h: string) => el("td", { class: `n ${dirClass(x.mean[h])}` }, x.mean[h] == null ? "" : `${sgn(x.mean[h], 1)}`);
        return el("tr", {}, el("td", {}, stanceChip(stance)), el("td", { class: "n" }, x.n), cell("1"), cell("5"), cell("20"),
          el("td", { class: "n" }, x.hit["1"] == null ? "" : `${num(x.hit["1"] * 100, 0)}%`), el("td", { class: "n" }, x.hit["5"] == null ? "" : `${num(x.hit["5"] * 100, 0)}%`));
      };
      return el("section", { class: "krns-card" },
        cardHead(t("O juro depois do comunicado", "The yield after a statement"), el("span", { class: "m" }, t("pontos-base", "basis points"))),
        !d ? skeleton(2) : !r || !r.n ? el("div", { class: "krns-none" }, d.market.error ? `${t(d.market.label[0], d.market.label[1])}: ${d.market.error}` : t("comunicados insuficientes no período", "not enough statements in the period"))
          : el("div", {}, el("table", { class: "grid" },
              el("thead", {}, el("tr", {}, el("th", {}, t("Leitura", "Reading")), el("th", { class: "n" }, "n"), el("th", { class: "n" }, "+1"), el("th", { class: "n" }, "+5"), el("th", { class: "n" }, "+20"),
                el("th", { class: "n", title: t("comunicados seguidos de movimento na direção do léxico", "statements followed by a move in the lexicon's direction") }, t("acerto +1", "hit +1")), el("th", { class: "n" }, t("acerto +5", "hit +5")))),
              el("tbody", {}, ...["hawkish", "neutral", "dovish"].map(row))),
            el("div", { class: "krns-foot wrap" }, d.caveats.map((c: [string, string]) => t(c[0], c[1])).join(" "))));
    };
    const rlBusy = new Set<string>();
    const explainRedline = async () => {
      const b = st.bank;
      if (rlBusy.has(b)) return;
      rlBusy.add(b); paintPage();
      try {
        const r = await post("/api/krns/redline/ai", { bank: b, lang: settings.lang }, {}, { signal: sig, timeoutMs: 120_000 });
        st.redlineAi[b] = r.disabled ? { error: r.disabled } : r;
      } catch (e) {
        if ((e as any)?.name === "AbortError") return;
        st.redlineAi[b] = { error: e instanceof Error ? e.message : String(e) };
      } finally {
        rlBusy.delete(b);
      }
      if (!sig.aborted) paintPage();
    };
    const toneMark = (x: string | null) => (x === "hawk" ? el("span", { class: "krns-stance hawkish" }, "H") : x === "dove" ? el("span", { class: "krns-stance dovish" }, "D") : null);
    const redlineCard = () => {
      const d = st.redline[st.bank], err = st.redlineErr[st.bank], a = st.redlineAi[st.bank];
      const change = (c: any) => el("li", { class: c.op },
        el("span", { class: "krns-op", title: c.op === "added" ? t("incluída", "added") : c.op === "removed" ? t("retirada", "removed") : t("reescrita", "reworded") }, c.op === "added" ? "+" : c.op === "removed" ? "−" : "~"),
        el("span", { class: "krns-rl-t" }, ...(c.op === "changed" ? (c.words as [string, string][]).flatMap(([op, tx], i) => [i ? " " : "", op === "=" ? tx : el(op === "+" ? "ins" : "del", {}, tx)])
          : [el(c.op === "added" ? "ins" : "del", {}, c.new ?? c.old)])),
        toneMark(c.op === "removed" ? c.tone_old : c.tone_new));
      return el("section", { class: "krns-card" },
        cardHead(t("Redline do comunicado", "Statement redline"),
          d ? el("span", { class: "m" }, `${date(d.previous.date)} → ${date(d.latest.date)}`) : null,
          d ? el("button", { type: "button", class: "btn sm krns-ai-btn", disabled: rlBusy.has(st.bank),
            title: t("Explicação pela IA com sua chave Anthropic (custo pequeno, dentro do teto diário)", "AI explanation with your Anthropic key (small cost, within the daily ceiling)"),
            onclick: explainRedline }, rlBusy.has(st.bank) ? t("✦ Lendo…", "✦ Reading…") : t("✦ Explicar", "✦ Explain")) : null),
        !d ? (err ? errLine(err) : skeleton(4)) : el("div", {},
          el("div", { class: "krns-rl-h" },
            el("a", { href: d.latest.url, target: "_blank", rel: "noopener" }, d.latest.title), stanceChip(d.latest.stance, d.latest.net),
            el("span", { class: "m" }, t("anterior", "previous")), stanceChip(d.previous.stance, d.previous.net),
            el("span", { class: `krns-shift ${dirClass(-d.shift)}`, title: t("tom do novo − tom do anterior (+ = mais hawkish)", "new tone − previous tone (+ = more hawkish)") }, `Δ ${sgn(d.shift, 2)}`),
            el("span", { class: "krns-fill" }),
            el("span", { class: "m" }, `+${d.stats.added} · −${d.stats.removed} · ~${d.stats.changed} · =${d.stats.same}`)),
          a?.error ? errLine(a.error) : a ? el("div", { class: "krns-ai" },
            el("div", {}, el("span", { class: "krns-ai-mark" }, "✦ "), a.shift ? stanceChip(a.shift) : null, el("small", { class: "m" }, ` · ${a.model ?? ""}${a.cached ? t(" · cache", " · cached") : ""}`)),
            a.identical ? el("p", {}, t("Os dois comunicados são idênticos.", "The two statements are identical.")) : null,
            a.summary ? el("p", {}, a.summary) : null,
            a.changes?.length ? el("ul", { class: "krns-ai-ch" }, ...a.changes.map((x: any) => el("li", {}, el("b", {}, x.what), " — ", x.meaning))) : null,
            a.watch ? el("p", {}, el("b", {}, t("Acompanhar: ", "Watch: ")), a.watch) : null,
            el("small", { class: "m" }, a.note ?? "")) : null,
          !d.changes.length ? el("div", { class: "krns-none" }, t("nenhuma frase mudou", "no sentence changed"))
            : el("ul", { class: "krns-rl" }, ...d.changes.map(change)),
          el("div", { class: "krns-foot wrap" }, t(d.method[0], d.method[1]))));
    };
    const policyPage = () => [
      el("div", { class: "krns-page-h" }, bankChips(), el("span", { class: "krns-fill" }), openBtn("CENB"), openBtn("REIA")),
      el("div", { class: "krns-cols" },
        el("div", { class: "krns-col" }, toneCard(), reactionCard(), redlineCard()),
        el("div", { class: "krns-col" }, el("section", { class: "krns-card krns-grow" }, cardHead(`${t("Leituras", "Readings")} · ${bankName(st.bank)}`), readingsList())))];

    // ---------------------------------------------------------------- cycle
    const phaseChip = (p: Phase | null | undefined) => p ? el("span", { class: "krns-chip", style: { color: PHASE_COLOR[p], borderColor: PHASE_COLOR[p] } }, t(...PHASE_NAME[p])) : el("span", {}, "—");
    /** [short tag, full reading, class]: the tag fits a narrow table; the reading is the row's tooltip. */
    const cycleRead = (c: any): [string, string, string] | null => {
      if (c.phase === "recovery") return [t("Oportunidade", "Opportunity"), t("Abaixo da tendência e melhorando — favorece ativos cíclicos", "Below trend and improving — favours cyclicals"), "up"];
      if (c.phase === "expansion" && c.months <= 6) return [t("Exp. inicial", "Early exp."), t("Expansão inicial — momento favorável", "Early expansion — favourable momentum"), "up"];
      if (c.phase === "slowdown") return [t("Atenção", "Watch"), t("Perdendo fôlego acima da tendência", "Losing steam above trend"), "krns-warn"];
      if (c.phase === "recession") return [t("Risco", "Risk"), t("Abaixo da tendência e piorando", "Below trend and worsening"), "down"];
      return null;
    };
    const cyclesTable = (filter: Set<string> | null, full: boolean) => {
      if (st.cyclesErr && !st.cycles) return errLine(st.cyclesErr);
      if (!st.cycles) return skeleton(4);
      const order: Record<string, number> = { recovery: 0, expansion: 1, slowdown: 2, recession: 3 };
      const rows = (st.cycles.countries as any[]).filter((c) => c.phase && (!filter || filter.has(c.code)))
        .sort((a, b) => order[a.phase] - order[b.phase] || a.months - b.months);
      if (!rows.length) return el("div", { class: "krns-none" }, (st.cycles.notes ?? []).map((n: any) => (typeof n === "string" ? n : t(n.pt ?? "", n.en ?? n.pt ?? ""))).join(" · ") || t("sem dados de ciclo", "no cycle data"));
      return el("table", { class: "grid" },
        el("thead", {}, el("tr", {}, el("th", {}, t("País", "Country")), el("th", {}, t("Fase", "Phase")), el("th", { class: "n" }, t("Meses", "Months")),
          el("th", { class: "n" }, "Δ6m"), el("th", {}, t("Leitura", "Reading")), full ? el("th", {}, t("Série", "Series")) : null, full ? el("th", { class: "n" }, t("Data", "Date")) : null)),
        el("tbody", {}, ...rows.map((c) => {
          const rd = cycleRead(c);
          return el("tr", { onclick: () => open("CYCL"), tabindex: "0", title: `${rd ? `${rd[1]}\n` : ""}${c.series ?? ""} · ${date(c.date)}`,
                            onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") open("CYCL"); } },
            el("td", {}, settings.lang === "en" ? c.name_en ?? c.name : c.name), el("td", {}, phaseChip(c.phase)),
            el("td", { class: "n" }, c.months ?? ""), el("td", { class: `n ${dirClass(c.y)}` }, c.y == null ? "" : sgn(c.y, 2)),
            el("td", { class: rd ? rd[2] : "" }, rd ? (full ? rd[1] : rd[0]) : ""),
            full ? el("td", { class: "muted" }, c.series ?? "") : null, full ? el("td", { class: "n muted" }, dm(c.date, true)) : null);
        })));
    };
    const tileMini = (label: string, val: string, sub: string, cls = "") => el("div", { class: "krns-mini" },
      el("span", {}, label), el("b", { class: cls }, val), el("small", {}, sub));
    const cyclePage = () => {
      const ind = st.trends?.tiles?.find((x: any) => x.id === "industry");
      const jobs = st.trends?.tiles?.find((x: any) => x.id === "jobs");
      const counts = (["recovery", "expansion", "slowdown", "recession"] as Phase[]).map((p) => [p, ((st.cycles?.countries ?? []) as any[]).filter((c) => c.phase === p).length] as [Phase, number]);
      const filter = st.cycleFilter === "mfg" ? MFG : st.cycleFilter === "usmca" ? USMCA : null;
      // The source's own notes (a country without CLI data, a missing key): never a silent short table.
      const notes: string[] = ((st.cycles?.notes ?? []) as any[]).map((n) => (typeof n === "string" ? n : t(n.pt ?? "", n.en ?? n.pt ?? ""))).filter(Boolean);
      const seg = el("div", { class: "seg sm" }, ...([["all", ["Todos", "All"]], ["mfg", ["Grandes fabricantes", "Big manufacturers"]], ["usmca", ["USMCA", "USMCA"]]] as [typeof st.cycleFilter, [string, string]][])
        .map(([id, name]) => el("button", { type: "button", "aria-pressed": String(st.cycleFilter === id), onclick: () => { st.cycleFilter = id; paintPage(); paintCyclesLayer(); } }, t(...name))));
      return [
        el("div", { class: "krns-page-h" }, seg, el("span", { class: "krns-fill" }), openBtn("CYCL"), openBtn("ERA"), openBtn("ATLAS")),
        el("div", { class: "krns-minis" },
          ...counts.map(([p, n]) => el("div", { class: "krns-mini" }, el("span", {}, t(...PHASE_NAME[p])), el("b", { style: { color: PHASE_COLOR[p] } }, st.cycles ? String(n) : "…"), el("small", {}, t("países", "countries")))),
          ind ? tileMini(t("Produção industrial EUA", "US industrial production"), ind.production.value == null ? "" : `${sgn(ind.production.value)}%`, `a/a · ${dm(ind.production.date, true)}`, dirClass(ind.production.value)) : null,
          ind ? tileMini(t("Manufatura EUA", "US manufacturing"), ind.manufacturing.value == null ? "" : `${sgn(ind.manufacturing.value)}%`, `a/a · ${dm(ind.manufacturing.date, true)}`, dirClass(ind.manufacturing.value)) : null,
          jobs ? tileMini(t("Emprego EUA", "US payrolls"), jobs.payrolls.value == null ? "" : `${sgn(jobs.payrolls.value, 0)}k`, `${t("desemprego", "unemployment")} ${num(jobs.unemployment.value, 1)}% · ${dm(jobs.payrolls.date, true)}`, dirClass(jobs.payrolls.value)) : null),
        el("section", { class: "krns-card krns-grow" }, cardHead(t("Ciclo macro por país", "Macro cycle by country"), el("span", { class: "m" }, st.cycles?.asof ? `${t("até", "to")} ${dm(st.cycles.asof, true)}` : "")),
          el("div", { class: "krns-scroll" }, cyclesTable(filter, true)),
          notes.length ? el("div", { class: "krns-foot wrap krns-warn", title: notes.join("\n") },
            notes.length === 1 ? notes[0] : `${t(`${notes.length} países sem dados`, `${notes.length} countries without data`)} — ${notes[0]}`) : null,
          el("div", { class: "krns-foot wrap" }, t("OECD CLI via FRED (≈2 meses de defasagem); leitura automática da fase e do momento. Δ6m = variação do indicador em 6 meses.",
                                                    "OECD CLI via FRED (~2-month lag); automatic reading of phase and momentum. Δ6m = the indicator's change over 6 months.")))];
    };

    // ---------------------------------------------------------------- news
    const imgUrl = new Map<string, Promise<string>>();
    const image = (path: string, box: HTMLElement) => {
      let pr = imgUrl.get(path);
      if (!pr) {
        pr = fetch(`${API_BASE}${path}`, { signal: sig }).then((r) => (r.ok ? r.blob() : Promise.reject(new Error(String(r.status)))))
          .then((b) => { const u = URL.createObjectURL(b); blobs.push(u); return u; });
        pr.catch(() => imgUrl.delete(path));
        imgUrl.set(path, pr);
      }
      pr.then((u) => { box.style.backgroundImage = `url("${u}")`; box.classList.add("has"); }).catch(() => { /* no image: the card keeps its plain header */ });
    };
    const topicSeg = (cls = "") => el("div", { class: `seg sm ${cls}` }, ...TOPICS.map((tp) => {
      const n = st.news[tp.id]?.count_7d;
      return el("button", { type: "button", "aria-pressed": String(st.topic === tp.id), title: t("notícias nos últimos 7 dias", "news in the last 7 days"),
        onclick: () => { st.topic = tp.id; if (st.view === "news") { paintPage(); if (tp.id === "OIL") loadOil(); } else paintSide(); } },
        t(...tp.name), el("small", {}, n == null ? "" : ` ${n}`));
    }));
    const newsList = (topic: string, n: number) => {
      const d = st.news[topic];
      if (!d) return st.newsErr[topic] ? errLine(st.newsErr[topic]) : skeleton(3);
      if (!d.items.length) return el("div", { class: "krns-none" }, t("sem notícias recentes", "no recent news"));
      return el("ul", { class: "krns-list" }, ...d.items.slice(0, n).map((x: any) => el("li", {},
        el("a", { href: x.url, target: "_blank", rel: "noopener" }, x.title), el("small", {}, `${x.source ?? ""} · ${ago(x.published_at)}`))));
    };
    const oilBlock = () => {
      const bars: any[] = st.oil?.bars ?? [];
      const last = bars.length ? bars[bars.length - 1] : null;
      const m1 = bars.length > 22 ? bars[bars.length - 23] : null;
      const chg = last?.close != null && m1?.close ? (last.close / m1.close - 1) * 100 : null;
      const tk = (d: any) => d?.summary?.tankers;
      return el("section", { class: "krns-card" }, cardHead("WTI", openBtn("CHART WTI.CMD")),
        st.oilErr && !st.oil ? errLine(st.oilErr) : !st.oil ? skeleton(2) : el("div", {},
          el("div", { class: "krns-big" }, last?.close == null ? "" : `US$ ${num(last.close, 2)}`, el("small", { class: dirClass(chg) }, chg == null ? "" : ` ${sgn(chg)}% 1M`)),
          spark(bars.map((b) => b.close ?? null).slice(-260), null, chg == null ? null : chg >= 0 ? "up" : "down", 300, 56),
          el("div", { class: "krns-foot" }, `${last?.source ?? ""} · ${date(last?.date)}`)),
        el("div", { class: "krns-minis" },
          tileMini(t("Petroleiros · China", "Tankers · China"), tk(st.g.CHN)?.last7 == null ? "" : `${num(tk(st.g.CHN).last7, 0)}/${t("dia", "day")}`, tk(st.g.CHN)?.chg_pct == null ? "" : `${sgn(tk(st.g.CHN).chg_pct)}% vs 28d`, dirClass(tk(st.g.CHN)?.chg_pct)),
          tileMini(t("Petroleiros · Costa Oeste", "Tankers · West Coast"), tk(st.g.USWC)?.last7 == null ? "" : `${num(tk(st.g.USWC).last7, 1)}/${t("dia", "day")}`, tk(st.g.USWC)?.chg_pct == null ? "" : `${sgn(tk(st.g.USWC).chg_pct)}% vs 28d`, dirClass(tk(st.g.USWC)?.chg_pct))));
    };
    const newsPage = () => {
      const d = st.news[st.topic];
      const items = ((d?.items ?? []) as any[]).slice(0, 12);
      return [
        el("div", { class: "krns-page-h" }, topicSeg(), el("span", { class: "krns-fill" }), el("span", { class: "m" }, d ? `${d.via ?? ""} · ${t("atualizado", "updated")} ${ago(d.fetched_at)}` : ""), openBtn("NEWS")),
        st.topic === "OIL" ? oilBlock() : null,
        !d ? (st.newsErr[st.topic] ? errLine(st.newsErr[st.topic]) : skeleton(4))
          : !items.length ? el("div", { class: "krns-none" }, t("sem notícias recentes", "no recent news"))
          : el("div", { class: "krns-ngrid" }, ...items.map((x) => {
              const img = el("div", { class: "krns-img" }, el("span", {}, x.source ?? ""));
              if (x.image) image(x.image, img);
              return el("a", { class: "krns-ncard", href: x.url, target: "_blank", rel: "noopener", title: x.summary ?? "" }, img,
                el("div", { class: "krns-nbody" }, el("div", { class: "krns-nt" }, x.title), el("div", { class: "krns-ns" }, `${x.source ?? ""} · ${ago(x.published_at)}`)));
            })),
        // The other topics, as headline columns: the page reads as one desk of news, not one feed at a time.
        el("div", { class: "krns-ncols" }, ...TOPICS.filter((tp) => tp.id !== st.topic).map((tp) => el("section", { class: "krns-card" },
          cardHead(t(...tp.name), el("button", { type: "button", class: "btn ghost sm", title: t("Ver este tema em cartões", "Show this topic as cards"),
            onclick: () => { st.topic = tp.id; paintPage(); if (tp.id === "OIL") loadOil(); } }, t("abrir ›", "open ›"))),
          newsList(tp.id, 7))))];
    };
    const paintSide = () => fill(ovSide,
      cardHead(st.side === "cycle" ? t("Ciclo macro", "Macro cycle") : t("Manchetes", "Headlines"),
        el("div", { class: "seg sm" }, el("button", { type: "button", "aria-pressed": String(st.side === "cycle"), onclick: () => { st.side = "cycle"; paintSide(); } }, t("Ciclo", "Cycle")),
          el("button", { type: "button", "aria-pressed": String(st.side === "news"), onclick: () => { st.side = "news"; paintSide(); } }, t("Manchetes", "Headlines")))),
      st.side === "cycle" ? el("div", { class: "krns-scroll" }, cyclesTable(null, false))
        : el("div", { class: "krns-scroll" }, topicSeg("krns-topics"), newsList(st.topic, 8)));

    // ---------------------------------------------------------------- page switch
    const paintPage = () => {
      fill(page, ...(st.view === "policy" ? policyPage() : st.view === "cycle" ? cyclePage() : st.view === "news" ? newsPage() : []));
      if (st.view === "overview") paintFeed();
    };

    // ---------------------------------------------------------------- loading
    const msg = (e: unknown) => (e instanceof Error ? e.message : String(e));
    const guard = async <T>(p: Promise<T>, ok: (x: T) => void, bad: (m: string) => void) => {
      try { const x = await p; if (!sig.aborted) ok(x); } catch (e) { if (!sig.aborted && (e as any)?.name !== "AbortError") bad(msg(e)); }
    };
    const LONG = { signal: sig, timeoutMs: 180_000 };
    // A failed source is asked again after 30 s, 60 s, 120 s… (5 tries): a worker that was restarting, or PortWatch's
    // shared quota running out for a minute, does not leave a card empty until the next scheduled refresh.
    const tries: Record<string, number> = {};
    const retry = (key: string, fn: () => void) => {
      const n = (tries[key] = (tries[key] ?? 0) + 1);
      if (n <= 5) timers.push(window.setTimeout(() => { if (!sig.aborted) fn(); }, 30_000 * 2 ** (n - 1)));
    };
    const fine = (key: string) => { tries[key] = 0; };
    const paintLogistics = () => { paintOvTable(); paintLogCol(); paintBadges(); if (st.view === "news" && st.topic === "OIL") paintPage(); };
    const loadGroup = (gid: string): Promise<void> => {
      if (st.g[gid] && !st.g[gid].stale) return Promise.resolve();
      return guard(api(`/api/krns/logistics?${qs({ group: gid })}`, LONG),
        (d) => { fine(`g:${gid}`); st.g[gid] = d; delete st.gErr[gid]; paintLogistics(); if (gid === "CHN") status(); },
        (m) => { st.gErr[gid] = m; paintLogistics(); retry(`g:${gid}`, () => loadGroup(gid)); });
    };
    const loadChoke = () => guard(api("/api/krns/chokepoints", LONG),
      (d) => { fine("choke"); st.choke = d; st.chokeErr = ""; paintLogistics(); paintRoutes(); paintChoke(); },
      (m) => { st.chokeErr = m; paintLogistics(); retry("choke", loadChoke); });
    const loadSignals = (part: string) => guard(api(`/api/krns/signals?${qs({ part })}`, LONG),
      (d: any) => { fine(`sig:${part}`); st.signals[part] = d.tiles; delete st.sigErr[part]; paintStrip(); },
      (m) => { st.sigErr[part] = m; paintStrip(); retry(`sig:${part}`, () => loadSignals(part)); });
    const loadNews = (topic: string) => guard(api(`/api/krns/news?${qs({ topic })}`, { signal: sig, timeoutMs: 60_000 }),
      (d) => { fine(`news:${topic}`); st.news[topic] = d; delete st.newsErr[topic]; paintSide(); if (st.view === "news") paintPage(); },
      (m) => { st.newsErr[topic] = m; paintSide(); if (st.view === "news") paintPage(); retry(`news:${topic}`, () => loadNews(topic)); });
    const loadListener = () => guard(api("/api/krns/listener", { signal: sig, timeoutMs: 120_000 }),
      (d) => { fine("listener"); st.listener = d; st.listenerErr = ""; paintFeed(); paintBadges(); if (st.view === "policy") paintPage(); },
      (m) => { st.listenerErr = m; paintFeed(); paintBadges(); if (st.view === "policy") paintPage(); retry("listener", loadListener); });
    const loadTrends = () => guard(api("/api/krns/trends", { signal: sig, timeoutMs: 120_000 }),
      (d) => { fine("trends"); st.trends = d; if (st.view === "cycle") paintPage(); }, () => retry("trends", loadTrends));
    const loadCycles = () => guard(api("/api/cycl?trail=24", { signal: sig, timeoutMs: 120_000 }),
      (d) => { fine("cycles"); st.cycles = d; st.cyclesErr = ""; paintSide(); paintCyclesLayer(); if (st.view === "cycle") paintPage(); },
      (m) => { st.cyclesErr = m; paintSide(); if (st.view === "cycle") paintPage(); retry("cycles", loadCycles); });
    const loadOil = () => { if (!st.oil) guard(api<PricesV1>("/api/prices/WTI.CMD?years=1", { signal: sig, timeoutMs: 60_000 }),
      (d: any) => { st.oil = { bars: d?.bars ?? [] }; st.oilErr = ""; if (st.view === "news") paintPage(); },
      (m) => { st.oilErr = m; if (st.view === "news") paintPage(); retry("oil", loadOil); }); };
    const loadTone = (again = false) => {
      const key = toneKey(), bank = st.bank;
      if (st.tone[key] && !again) return;
      guard(api(`/api/krns/tone?${qs({ bank, days: st.toneDays, backfill: 1 })}`, LONG),
        (d: any) => {
          st.tone[key] = d; delete st.toneErr[key];
          if (st.view === "policy") paintPage();
          // older statements are read one by one in the background: look again while that runs
          if (d.backfill?.state === "running") timers.push(window.setTimeout(() => { if (!sig.aborted && st.view === "policy" && toneKey() === key) loadTone(true); }, 20_000));
        },
        (m) => { st.toneErr[key] = m; if (st.view === "policy") paintPage(); });
    };
    const loadRedline = () => {
      const bank = st.bank;
      if (st.redline[bank]) return;
      guard(api(`/api/krns/redline?${qs({ bank })}`, LONG),
        (d) => { st.redline[bank] = d; delete st.redlineErr[bank]; if (st.view === "policy") paintPage(); },
        (m) => { st.redlineErr[bank] = m; if (st.view === "policy") paintPage(); });
    };
    const loadMap = () => {
      const routes = () => guard(api("/api/krns/routes", LONG), (d) => { st.routes = d; paintRoutes(); }, () => retry("routes", routes));
      const ports = () => guard(api("/api/krns/ports", LONG), (d) => { st.ports = d; paintPorts(); }, () => retry("ports", ports));
      routes(); ports();
    };
    const loadAis = async () => {
      if (st.aisKey === null) {  // an error leaves it unknown (asked again next tick), never "no key"
        try { const s = await api("/api/ship/status", { signal: sig }); st.aisKey = !!s.key; st.aisErr = ""; }
        catch (e) { if (sig.aborted) return; st.aisErr = msg(e); }
        paintBadges();
      }
      if (!st.aisKey) return paintAis();
      guard(api(`/api/ship/vessels?${qs({ bbox: SHA_BOX.join(",") })}`, { signal: sig }), (d) => { st.ais = d; paintAis(); }, () => paintAis());
    };
    const loadBrief = () => guard(api(`/api/krns/brief?${qs({ lang: settings.lang })}`, { signal: sig }), (d: any) => { if (d.brief) { st.brief = d.brief; paintBrief(); } }, () => { /* no brief yet */ });
    // PortWatch shares one request quota among all its users: its queries go out one after another, never as a burst.
    const loadPortWatch = async () => {
      for (const gid of PORT_ROWS) { if (sig.aborted) return; await loadGroup(gid); }
      await loadChoke();
      if (!sig.aborted) await loadSignals("logistics");
      if (!sig.aborted) loadMap();
    };
    const loadAll = () => {
      for (const gid of Object.keys(st.g)) if (st.g[gid]) st.g[gid].stale = true;  // "refresh" asks again; the cards keep showing what they have
      loadSignals("policy"); loadSignals("macro"); loadListener(); loadCycles(); loadAis(); loadBrief();
      for (const tp of TOPICS) loadNews(tp.id);
      loadPortWatch();
      if (st.view === "policy") { loadTone(true); loadRedline(); }
      if (st.view === "cycle") loadTrends();
      if (st.view === "news") loadOil();
    };
    const status = () => v.status({ source: "IMF PortWatch · Fed/BCE/BCB/BoE/BoJ · Bing News · FRED · OECD (CYCL)", published: st.g.CHN?.latest ?? null,
                                    ingested: st.g.CHN?.ingested_at ?? null, badge: st.g.CHN?.stale ? "stale" : "fresh",
                                    badgeText: st.g.CHN?.stale ? t("cache", "cached") : t("atual", "fresh") });

    subtitle();
    paintViews(); paintBadges(); paintStrip(); paintBrief(); paintOvTable(); paintLogCol(); paintFeed(); paintSide(); paintPage(); paintLegend();
    // the layers painted with token values follow the theme (labels, cards and charts in CSS do on their own)
    v.onDispose(onThemeChange(() => {
      pal = palette();
      root.style.setProperty("--krns-tiles", tileFilter());
      boxes.forEach((b) => b.setStyle({ color: pal.accent }));
      paintLane(); paintRoutes(); paintPorts(); paintChoke(); paintAis();
    }));
    requestAnimationFrame(paintLinks);
    loadAll();
    every(5 * 60_000, () => { loadListener(); loadSignals("policy"); });
    every(20_000, () => { if (st.view === "logistics") loadAis(); });
    every(15 * 60_000, () => { for (const tp of TOPICS) loadNews(tp.id); });
    every(30 * 60_000, () => loadSignals("macro"));
    every(6 * 3600_000, () => { for (const gid of Object.keys(st.g)) if (st.g[gid]) st.g[gid].stale = true; loadPortWatch(); });
  },
});
