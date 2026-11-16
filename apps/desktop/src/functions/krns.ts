// KRNS AI — add-on dashboard (user request 2026-11-06), laid out after the user's "Logistic" reference: a Pacific-centred
// world map with the China → US West Coast lane, China / China ⇄ EUA cards of port calls by vessel type, a detail card,
// the policy-maker listener ("Recognizing Data…"), a vertical menu (News, Manufacturing, USOIL, Models, USMCA), two inset
// maps (China, Shanghai) linked to a box on the main map, scale bar and cursor lat/long; on the right, topic cards with
// news counts, news cards with image and the Trends tiles. In a tab of its own (FnDef.ownTab); one look in both themes,
// from the design tokens (canvas and map layers read them through design/theme.ts and repaint on a theme change).
// Data (worker krns.py unless noted): IMF PortWatch (port calls by type, ports, shipping routes, trade nowcast), the
// listener (Fed/ECB/Copom texts read by a lexicon; AI reading on demand), Bing/Google News, FRED trends, CYCL (cycles.py)
// for the macro cycle per country, SHIP (vessels.py, AISStream) for live vessels, WTI from /api/prices. AIS vessels
// across the ocean have no free source: the optional demo layer is labelled FICTÍCIO.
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
import { el, fill, toast } from "../ui";

// ------------------------------------------------------------------ constants

type Kind = "containers" | "tankers" | "bulkers" | "others";
const KINDS: Kind[] = ["containers", "tankers", "bulkers", "others"];
const KIND_NAME: Record<Kind, [string, string]> = {
  containers: ["Contêineres", "Containers"], tankers: ["Petroleiros", "Tankers"], bulkers: ["Graneleiros", "Bulkers"], others: ["Outros", "Others"],
};
/** Vessel types on the series palette; the map layers take the token's current value (pal below). */
const KIND_TOKEN: Record<Kind, "series-1" | "series-5" | "series-7" | "series-3"> = { containers: "series-1", tankers: "series-5", bulkers: "series-7", others: "series-3" };
/** Current values of the tokens the map and canvas layers paint with (Leaflet and canvas need real colours). */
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
const TOPICS: { id: string; name: [string, string]; sub: [string, string]; arrows?: boolean }[] = [
  { id: "CHINA", name: ["China", "China"], sub: ["Tráfego", "Traffic"] },
  { id: "CHUS", name: ["China", "China"], sub: ["Tráfego", "Traffic"], arrows: true },
  { id: "USMCA", name: ["USMCA", "USMCA"], sub: ["", ""] },
];
type MenuId = "news" | "mfg" | "oil" | "models" | "usmca" | "listener";

// ------------------------------------------------------------------ small helpers

/** Longitude unwrapped for a Pacific-centred view: the Americas move to 180°…360°. */
const SEAM = -25;
const plon = (lon: number) => (lon < SEAM ? lon + 360 : lon);
const sgn = (v: number | null | undefined, d = 1) => (v == null ? "" : `${v > 0 ? "+" : ""}${num(v === 0 ? 0 : v, d)}`);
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
  if (m < 60) return en ? `${m} min ago` : `Há ${m} min`;
  const h = Math.round(m / 60);
  if (h < 24) return en ? `${h} h ago` : `Há ${h} h`;
  const d = Math.round(h / 24);
  if (d < 14) return en ? `${d} day${d > 1 ? "s" : ""} ago` : `Há ${d} dia${d > 1 ? "s" : ""}`;
  const w = Math.round(d / 7);
  return en ? `${w} weeks ago` : `Há ${w} semanas`;
}

const SVGNS = "http://www.w3.org/2000/svg";
function svg(tag: string, attrs: Record<string, string | number>, ...kids: SVGElement[]): SVGElement {
  const e = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
  e.append(...kids);
  return e;
}

/** Line icons for the menu (24-unit grid, stroke = currentColor). */
const ICON: Record<string, string> = {
  news: "M5 3h11l3 3v15H5z M8 9h8 M8 13h8 M8 17h5",
  mfg: "M3 17l5-6 4 3 6-8 3 3 M15 6h4v4",
  oil: "M3 16l4-5 3 4 4-7 3 5 4-3 M3 20h18",
  usmca: "M12 4a8 8 0 1 1-7.4 5 M4 4v5h5 M12 8v4l3 2",
  menu: "M3 6h18 M3 12h18 M3 18h18",
  plus: "M12 6v12 M6 12h12",
  swap: "M7 7h12l-3-3 M17 17H5l3 3",
  home: "M3 11l9-7 9 7v9H3z",
  bot: "M12 2.5v3 M6.5 5.5h11a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-11a2 2 0 0 1-2-2v-9a2 2 0 0 1 2-2z M9.2 10.5v1.5 M14.8 10.5v1.5 M9 15h6 M2.5 10.5v3 M21.5 10.5v3",
};
function icon(name: string, size = 16): SVGElement {
  return svg("svg", { width: size, height: size, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": 1.8,
                      "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" }, svg("path", { d: ICON[name] }));
}

/** Reference-style sparkline (neutral line like every app sparkline): faint area under the 7-day mean, a dotted line at the window mean, the last week red when it
 *  fell (green when it rose). Gaps stay gaps. */
function spark(vals: (number | null)[], avg: number | null, trend: string | null, w = 150, h = 40): SVGElement {
  const pts = vals.map((v, i) => [i, v] as [number, number | null]).filter((p): p is [number, number] => p[1] != null);
  const root = svg("svg", { class: "krns-spark", viewBox: `0 0 ${w} ${h}`, preserveAspectRatio: "none" });
  if (pts.length < 2) return root;
  const ys = pts.map((p) => p[1]).concat(avg != null ? [avg] : []);
  const lo = Math.min(...ys), hi = Math.max(...ys), span = hi - lo || 1;
  const X = (i: number) => (i / Math.max(1, vals.length - 1)) * (w - 2) + 1;
  const Y = (v: number) => h - 3 - ((v - lo) / span) * (h - 8);
  const line = (ps: [number, number][]) => ps.map(([i, v], k) => `${k ? "L" : "M"}${X(i).toFixed(1)},${Y(v).toFixed(1)}`).join("");
  const gid = `kg${Math.random().toString(36).slice(2, 8)}`;
  root.append(svg("defs", {}, svg("linearGradient", { id: gid, x1: 0, y1: 0, x2: 0, y2: 1 },
    svg("stop", { offset: "0%", style: "stop-color: var(--chart-line)", "stop-opacity": 0.14 }), svg("stop", { offset: "100%", style: "stop-color: var(--chart-line)", "stop-opacity": 0 }))));
  const first = pts[0], last = pts[pts.length - 1];
  root.append(svg("path", { d: `${line(pts)}L${X(last[0]).toFixed(1)},${h}L${X(first[0]).toFixed(1)},${h}Z`, fill: `url(#${gid})` }));
  if (avg != null) root.append(svg("line", { x1: 0, x2: w, y1: Y(avg), y2: Y(avg), class: "krns-spark-avg" }));
  const cut = Math.max(0, pts.length - 8);
  root.append(svg("path", { d: line(pts.slice(0, cut + 1)), class: "krns-spark-line" }));
  root.append(svg("path", { d: line(pts.slice(cut)), class: `krns-spark-end ${trend === "down" ? "down" : trend === "up" ? "up" : "flat"}` }));
  return root;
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

/** Deterministic PRNG (mulberry32) for the FICTÍCIO demo layer. */
function rng(seed: number) {
  let a = seed || 1;
  return () => {
    a |= 0; a = (a + 0x6d2b79f5) | 0;
    let x = Math.imul(a ^ (a >>> 15), 1 | a);
    x = (x + Math.imul(x ^ (x >>> 7), 61 | x)) ^ x;
    return ((x ^ (x >>> 14)) >>> 0) / 4294967296;
  };
}

/** Dark OSM base (the same inverted tiles as AIR/SHIP), shared by the main map and the insets. */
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
  usage: "KRNS",
  examples: ["KRNS"],
  help: [
    "KRNS AI — add-on para antecipar movimentos de mercado: (1) logística global — mapa do Pacífico com a rota China → Costa Oeste dos EUA, portos do mundo (IMF PortWatch, AIS) coloridos pelo tipo de navio dominante, rede de rotas marítimas, e cartões China e China ⇄ EUA com escalas diárias por tipo (contêineres, petroleiros, graneleiros, outros; média de 7 dias, última semana vs 4 anteriores; o PortWatch publica com ~1 semana de defasagem) e o nowcast mensal de comércio do FMI; insets China e Shanghai (navios AIS ao vivo em Shanghai via SHIP/AISStream quando há chave); (2) ciclo macro por país (Models: CYCL — OECD CLI, fases expansão/desaceleração/recessão/recuperação, com oportunidades e riscos destacados) e indústria (Manufacturing: produção industrial EUA); (3) listener de policy makers — lê os últimos discursos, comunicados e atas do Fed, BCE e Copom, mede a intenção hawkish/dovish por léxico (inglês e português, com negação), mostra as frases usadas e o impacto provável por ativo; ✦ Ler com IA usa sua chave Anthropic (sob demanda, dentro do teto diário). Notícias por tema (Bing News/Google News) com contagem, USOIL (WTI) e Trends (Emprego EUA, Atividade Industrial, FED Hawkish; FRED). Abre numa aba própria. A camada 'Demo AIS' é FICTÍCIA (não há fonte gratuita de AIS para o oceano todo) e vem desligada.",
    "KRNS AI — an add-on to anticipate market moves: (1) global logistics — a Pacific map with the China → US West Coast lane, the world's ports (IMF PortWatch, AIS) coloured by dominant vessel type, the shipping-route network, and China and China ⇄ US cards with daily port calls by type (containers, tankers, bulkers, others; 7-day mean, last week vs the 4 before; PortWatch publishes ~1 week behind) and the IMF monthly trade nowcast; China and Shanghai insets (live AIS vessels at Shanghai via SHIP/AISStream when keyed); (2) the macro cycle per country (Models: CYCL — OECD CLI, expansion/slowdown/recession/recovery, with opportunities and risks flagged) and industry (Manufacturing: US industrial production); (3) the policy-maker listener — reads the latest Fed, ECB and Copom speeches, statements and minutes, measures hawkish/dovish intent with a lexicon (English and Portuguese, negation-aware), shows the sentences used and the likely impact per asset; ✦ AI reading uses your Anthropic key (on demand, within the daily ceiling). Topic news (Bing News/Google News) with counts, USOIL (WTI) and Trends (US jobs, industrial activity, Fed hawkish; FRED). Opens in a tab of its own. The 'AIS demo' layer is FICTITIOUS (there is no free AIS source for the whole ocean) and starts off.",
  ],
  async render(v: View) {
    v.subtitle(t("Logística", "Logistic"));
    v.tool.replaceChildren();
    const sig = v.signal;
    const timers: number[] = [];
    const every = (ms: number, fn: () => void) => timers.push(window.setInterval(() => { if (!sig.aborted) fn(); }, ms));
    const blobs: string[] = [];
    v.onDispose(() => { timers.forEach(clearInterval); blobs.forEach((u) => URL.revokeObjectURL(u)); });

    // ---------------------------------------------------------------- state
    const st = {
      china: null as any, chus: null as any, chinaErr: "", chusErr: "", chinaGroup: "CHN",
      ports: null as any, routes: null as any, listener: null as any, listenerErr: "", trends: null as any,
      cycles: null as any, cyclesErr: "", news: {} as Record<string, any>, newsErr: {} as Record<string, string>,
      topic: "CHUS", menu: "models" as MenuId, ais: null as any, aisKey: null as boolean | null, aisErr: "", demo: false, oil: null as any, oilErr: "",
      ai: {} as Record<string, any>,
    };

    let pal = palette();
    // ---------------------------------------------------------------- skeleton
    const mapBox = el("div", { class: "krns-map" });
    const links = svg("svg", { class: "krns-links" }) as SVGSVGElement;
    const chinaCard = el("section", { class: "krns-card" });
    const chusCard = el("section", { class: "krns-card" });
    const detail = el("section", { class: "krns-card krns-detail" });
    const listen = el("section", { class: "krns-listen" });
    const menu = el("nav", { class: "krns-menu", "aria-label": "KRNS" });
    const right = el("aside", { class: "krns-right" });
    const topicsBox = el("div", { class: "krns-topics" });
    const newsBox = el("div", { class: "krns-news" });
    const trendsBox = el("div", { class: "krns-trends" });
    const insetChina = el("div", { class: "krns-inset" });
    const insetSha = el("div", { class: "krns-inset" });
    const scaleBox = el("div", { class: "krns-scale" });
    const coords = el("div", { class: "krns-coords" });
    const legend = el("div", { class: "krns-legend" });
    const statusPills = el("div", { class: "krns-pills" });
    const hamburger = el("button", { type: "button", class: "krns-ib", title: t("Menu do KRNS AI", "KRNS AI menu") }, icon("menu", 20));
    const top = el("header", { class: "krns-top" }, hamburger,
      el("div", { class: "krns-title" }, t("Logística", "Logistic")), el("span", { class: "krns-brand" }, "KRNS AI"),
      el("span", { class: "krns-fill" }), statusPills,
      el("div", { class: "krns-bot", title: "KRNS AI" }, icon("bot", 22)));
    right.append(topicsBox, newsBox, el("div", { class: "krns-trends-h" }, el("i"), "Trends"), trendsBox);
    const left = el("div", { class: "krns-left" }, chinaCard, chusCard, detail, listen);
    const insets = el("div", { class: "krns-insets" },
      el("div", { class: "krns-inset-w" }, insetChina, el("div", { class: "krns-inset-t" }, "China")),
      el("div", { class: "krns-inset-w" }, insetSha, el("div", { class: "krns-inset-t" }, "Shanghai"), el("div", { class: "krns-inset-note" })));
    const stage = el("div", { class: "krns-stage" }, mapBox, links, left, menu, right, insets,
      el("div", { class: "krns-bl" }, scaleBox, coords), legend);
    const fictTag = el("div", { class: "krns-fict-tag", hidden: true },
      t("Pontos de navios: DEMO FICTÍCIO — não são posições reais", "Vessel dots: FICTITIOUS DEMO — not real positions"));
    stage.append(fictTag);
    const root = el("div", { class: "krns" }, top, stage);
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
    // Until the user drags or zooms, a resized panel (maximise, layout change) re-frames the Pacific view.
    let moved = false;
    map.on("dragstart", () => { moved = true; });
    mapBox.addEventListener("wheel", () => { moved = true; }, { passive: true });
    mapBox.addEventListener("dblclick", () => { moved = true; });
    const canvas = L.canvas({ padding: 0.3 });
    const routesLayer = L.layerGroup().addTo(map);
    const portsLayer = L.layerGroup().addTo(map);
    const demoLayer = L.layerGroup();
    const cyclesLayer = L.layerGroup().addTo(map);
    const laneLayer = L.layerGroup().addTo(map);
    const scale = L.control.scale({ metric: true, imperial: true, maxWidth: 170, position: "bottomleft" }).addTo(map);
    scaleBox.append(scale.getContainer()!);
    const boxes = COPIES.map((off) => L.rectangle([[CHINA_BOX[0], CHINA_BOX[1] + off], [CHINA_BOX[2], CHINA_BOX[3] + off]],
      { color: pal.accent, weight: 2, fill: false, dashArray: "6 5", interactive: false }).addTo(map));
    const paintCoords = (ll: L.LatLng | null) => {
      const c = ll ?? map.getCenter();
      const lon = ((((c.lng + 180) % 360) + 360) % 360) - 180;
      fill(coords, el("span", {}, `Lat: ${c.lat.toFixed(5)}`), el("span", {}, `Long: ${lon.toFixed(6)}`));
    };
    map.on("mousemove", (e: L.LeafletMouseEvent) => paintCoords(e.latlng));
    paintCoords(null);

    // the China → US West Coast lane: halo band, dashed centre line, label (in the accent colour)
    const paintLane = () => {
      laneLayer.clearLayers();
      for (const off of COPIES) {
        const lane = greatCircle(SHANGHAI, LA_LB).map(([la, lo]) => [la, lo + off] as L.LatLngTuple);
        L.polyline(lane, { color: pal.accent, weight: 30, opacity: 0.14, lineCap: "round", interactive: false }).addTo(laneLayer);
        L.polyline(lane, { color: pal.accent, weight: 1.2, opacity: 0.9, interactive: false }).addTo(laneLayer);
        L.polyline(lane, { color: pal.accent, weight: 5, opacity: 0.95, dashArray: "20 16", interactive: false }).addTo(laneLayer);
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
      m.on("click", () => map.flyToBounds([[b[0], b[1]], [b[2], b[3]]], { duration: 0.8 }));
      return { m, fit, ports: L.layerGroup().addTo(m), ais: L.layerGroup().addTo(m), can: L.canvas({ padding: 0.2 }) };
    };
    const inChina = inset(insetChina, CHINA_BOX);
    const inSha = inset(insetSha, SHA_BOX);

    // connector lines: box corners on the main map → top corners of the insets
    const paintLinks = () => {
      const sr = stage.getBoundingClientRect();
      if (!sr.width || insets.offsetParent === null || getComputedStyle(insets).display === "none") { links.replaceChildren(); return; }
      links.setAttribute("viewBox", `0 0 ${sr.width} ${sr.height}`);
      const mr = mapBox.getBoundingClientRect();
      const pt = (lat: number, lon: number) => { const p = map.latLngToContainerPoint([lat, lon]); return [p.x + mr.left - sr.left, p.y + mr.top - sr.top]; };
      // the copy of the box nearest the middle of the view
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
      if (!root.isConnected) return;
      map.invalidateSize({ debounceMoveend: true });
      minZoom();
      if (!moved) fitView();
      inChina.m.invalidateSize(); inSha.m.invalidateSize();
      inChina.fit(); inSha.fit();
      requestAnimationFrame(paintLinks);
    });
    ro.observe(stage);
    v.onDispose(() => { ro.disconnect(); map.remove(); inChina.m.remove(); inSha.m.remove(); });
    let fitted = mapBox.clientWidth > 0;
    if (!fitted) {
      const once = new ResizeObserver(() => { if (mapBox.clientWidth > 0 && !fitted) { fitted = true; fitView(); once.disconnect(); } });
      once.observe(mapBox);
      v.onDispose(() => once.disconnect());
    }

    // ---------------------------------------------------------------- map layers
    const paintRoutes = () => {
      routesLayer.clearLayers();
      for (const line of st.routes?.lines ?? []) {
        let seg: L.LatLngTuple[] = [];
        let prev: number | null = null;
        const flush = () => {
          if (seg.length > 1) for (const off of COPIES) {
            L.polyline(seg.map(([la, lo]) => [la, lo + off] as L.LatLngTuple), { renderer: canvas, color: pal["text-muted"], weight: 0.7, opacity: 0.45, interactive: false }).addTo(routesLayer);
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
      const top = Math.max(...vals);
      return top > 0 ? KINDS[vals.indexOf(top)] : null;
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
    const paintDemo = () => {
      demoLayer.clearLayers();
      if (!st.demo || !st.routes) return;
      const rnd = rng(20261106);
      const kinds: Kind[] = ["containers", "containers", "bulkers", "tankers", "others"];
      let n = 0;
      for (const line of st.routes.lines as [number, number][][]) {
        for (const [lon, lat] of line) {
          if (rnd() > 0.32 || n > 2600) continue;
          n++;
          const la = lat + (rnd() - 0.5) * 0.8, lo = plon(lon + (rnd() - 0.5) * 0.8), color = pal[KIND_TOKEN[kinds[Math.floor(rnd() * kinds.length)]]];
          for (const off of COPIES) {
            L.circleMarker([la, lo + off], { renderer: canvas, radius: 1.6, stroke: false, fillColor: color, fillOpacity: 0.85, interactive: false }).addTo(demoLayer);
          }
        }
      }
    };
    const paintCyclesLayer = () => {
      cyclesLayer.clearLayers();
      const rows: any[] = st.cycles?.countries ?? [];
      const only = st.menu === "usmca" ? new Set(["USA", "MEX", "CAN"]) : st.menu === "mfg" ? new Set(["USA", "CHN", "DEU", "JPN", "KOR", "MEX"]) : null;
      if (!(st.menu === "models" || only)) return;
      for (const c of rows) {
        const at = CENTROID[c.code];
        if (!at || !c.phase || (only && !only.has(c.code))) continue;
        const col = PHASE_COLOR[c.phase as Phase];
        const [dx, dy] = LABEL_SHIFT[c.code] ?? [0, 0];
        for (const off of COPIES) {
          L.marker([at[0], plon(at[1]) + off], {
            title: `${settings.lang === "en" ? c.name_en ?? c.name : c.name} · ${t(...PHASE_NAME[c.phase as Phase])} · ${c.months} ${t("meses", "months")} · ${date(c.date)}`,
            icon: L.divIcon({ className: "krns-cyc", iconSize: [0, 0],
              html: `<span style="border-color:${col};transform:translate(calc(-50% + ${dx}px),calc(-50% + ${dy}px))"><i style="background:${col}"></i>${c.code} · ${t(...PHASE_NAME[c.phase as Phase])}</span>` }),
          }).on("click", () => v.newTab?.({ fn: "CYCL", tails: [] })).addTo(cyclesLayer);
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
      el("span", { class: "m" }, t("portos: tipo dominante (PortWatch)", "ports: dominant type (PortWatch)")),
      st.demo ? el("span", { class: "krns-fict" }, t("DEMO AIS · FICTÍCIO", "AIS DEMO · FICTITIOUS")) : null);

    // ---------------------------------------------------------------- left: logistics cards
    const kindCell = (d: any, k: Kind) => {
      const s = d?.summary?.[k] ?? {};
      return el("div", { class: "krns-cell", title: s.last7 == null ? "" : `${t(...KIND_NAME[k])}: ${num(s.last7, 1)} ${t("escalas/dia (média 7d)", "calls/day (7d mean)")}`
                                                 + ` · ${t("28d anteriores", "prior 28d")} ${num(s.base28, 1)} · ${t("média da janela", "window mean")} ${num(s.avg, 1)}` },
        el("div", { class: "krns-cell-h" }, el("span", {}, t(...KIND_NAME[k])),
          el("small", {}, s.last7 == null ? "" : `${num(s.last7, s.last7 < 10 ? 1 : 0)}/${t("dia", "d")}`),
          el("b", { class: s.trend === "down" ? "down" : s.trend === "up" ? "up" : "" }, s.chg_pct == null ? "" : `${sgn(s.chg_pct)}%`)),
        spark((d?.ma7?.[k] ?? []).slice(-90), s.avg ?? null, s.trend ?? null));
    };
    // One line each: what the numbers are (the full method in the tooltip), then the IMF trade nowcast.
    const cardFoot = (d: any) => d ? el("div", { class: "krns-foot", title: [
        t("IMF PortWatch (AIS): escalas por dia por tipo de navio; valor = média dos últimos 7 dias; % = vs os 28 dias anteriores; linha pontilhada = média da janela.",
          "IMF PortWatch (AIS): port calls per day by vessel type; value = last 7 days' mean; % = vs the 28 days before; dotted line = the window's mean."),
        d.note ? t(d.note[0], d.note[1]) : ""].filter(Boolean).join("\n") },
      el("div", {}, `PortWatch · 7d vs 28d · ${t("até", "to")} ${dm(d.latest)}${d.lag_days != null ? ` (${d.lag_days}d ${t("defas.", "lag")})` : ""}`),
      d.trade?.last ? el("div", {}, `${t("Comércio FMI", "IMF trade")} ${d.trade.last.date?.slice(5, 7)}/${d.trade.last.date?.slice(2, 4)}: ${t("valor", "value")} `
        + `${num(d.trade.last.value, 1)}${d.trade.value_yoy != null ? ` (${sgn(d.trade.value_yoy)}% a/a)` : ""}`
        + ` · vol. ${num(d.trade.last.volume, 1)}${d.trade.volume_yoy != null ? ` (${sgn(d.trade.volume_yoy)}%)` : ""}`) : null) : null;
    const online = (d: any, err: string) => el("span", { class: `krns-online ${err ? "off" : !d ? "wait" : d.stale ? "stale" : "on"}` },
      el("i"), err ? "Offline" : !d ? t("Carregando", "Loading") : d.stale ? t("Cache", "Cached") : "Online");
    const cardBody = (d: any, err: string) => err && !d
      ? el("div", { class: "krns-err" }, err)
      : el("div", { class: "krns-grid" }, ...KINDS.map((k) => kindCell(d, k)));
    const paintChina = () => {
      const sel = el("select", { class: "field krns-sel", "aria-label": t("Portos", "Ports"),
        onchange: (e: Event) => { st.chinaGroup = (e.target as HTMLSelectElement).value; st.china = null; st.chinaErr = ""; paintChina(); loadChina(); } },
        ...CHINA_GROUPS.map(([id, name]) => el("option", { value: id, selected: id === st.chinaGroup }, t(...name))));
      fill(chinaCard, el("div", { class: "krns-card-h" }, el("h3", {}, "China"), sel, online(st.china, st.chinaErr)),
        cardBody(st.china, st.chinaErr), cardFoot(st.china));
    };
    const paintChus = () => fill(chusCard,
      el("div", { class: "krns-card-h", title: st.chus?.note ? t(st.chus.note[0], st.chus.note[1]) : "" },
        el("h3", {}, "China ", el("span", { class: "krns-swap" }, icon("swap", 14)), t(" EUA", " US")),
        el("span", { class: "krns-proxy" }, t("Costa Oeste", "West Coast")), online(st.chus, st.chusErr)),
      cardBody(st.chus, st.chusErr), cardFoot(st.chus));

    // ---------------------------------------------------------------- detail card (menu selection)
    const skeleton = () => el("div", { class: "krns-skel" }, el("i", { style: { width: "78%" } }), el("i", { style: { width: "46%" } }), el("i", { style: { width: "64%" } }));
    const head = (title: string, cmd?: string) => el("div", { class: "krns-card-h" }, el("h3", {}, title),
      cmd ? el("button", { type: "button", class: "krns-link-btn", title: t(`Abrir ${cmd} numa nova aba`, `Open ${cmd} in a new tab`),
                           onclick: () => { const [fn, ...tails] = cmd.split(" "); v.newTab?.({ fn, tails }); } }, `${cmd} ›`) : null);
    const phaseChip = (p: Phase | null | undefined) => p ? el("span", { class: "krns-chip", style: { color: PHASE_COLOR[p], borderColor: PHASE_COLOR[p] } }, t(...PHASE_NAME[p])) : el("span", {}, "—");
    /** [short tag, full reading, class]: the tag fits the narrow table; the reading is the row's tooltip. */
    const cycleRead = (c: any): [string, string, string] | null => {
      if (c.phase === "recovery") return [t("Oportunidade", "Opportunity"), t("Abaixo da tendência e melhorando — favorece ativos cíclicos", "Below trend and improving — favours cyclicals"), "up"];
      if (c.phase === "expansion" && c.months <= 6) return [t("Exp. inicial", "Early exp."), t("Expansão inicial — momento favorável", "Early expansion — favourable momentum"), "up"];
      if (c.phase === "slowdown") return [t("Atenção", "Watch"), t("Perdendo fôlego acima da tendência", "Losing steam above trend"), "warn"];
      if (c.phase === "recession") return [t("Risco", "Risk"), t("Abaixo da tendência e piorando", "Below trend and worsening"), "down"];
      return null;
    };
    const cyclesTable = (filter?: Set<string>) => {
      if (st.cyclesErr && !st.cycles) return el("div", { class: "krns-err" }, st.cyclesErr);
      if (!st.cycles) return skeleton();
      const order: Record<string, number> = { recovery: 0, expansion: 1, slowdown: 2, recession: 3 };
      const rows = (st.cycles.countries as any[]).filter((c) => c.phase && (!filter || filter.has(c.code)))
        .sort((a, b) => order[a.phase] - order[b.phase] || a.months - b.months);
      if (!rows.length) return el("div", { class: "krns-err" }, (st.cycles.notes ?? []).map((n: any) => (typeof n === "string" ? n : t(n.pt ?? "", n.en ?? n.pt ?? ""))).join(" · ") || t("sem dados de ciclo", "no cycle data"));
      return el("table", { class: "krns-tbl" },
        el("thead", {}, el("tr", {}, el("th", {}, t("País", "Country")), el("th", {}, t("Fase", "Phase")), el("th", { class: "n" }, t("Meses", "Months")),
          el("th", { class: "n" }, "Δ6m"), el("th", {}, t("Leitura", "Reading")))),
        el("tbody", {}, ...rows.map((c) => {
          const rd = cycleRead(c);
          return el("tr", { onclick: () => v.newTab?.({ fn: "CYCL", tails: [] }), tabindex: "0", title: `${rd ? `${rd[1]}
` : ""}${c.series ?? ""} · ${date(c.date)}`,
                            onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") v.newTab?.({ fn: "CYCL", tails: [] }); } },
            el("td", {}, settings.lang === "en" ? c.name_en ?? c.name : c.name), el("td", {}, phaseChip(c.phase)),
            el("td", { class: "n" }, c.months ?? ""), el("td", { class: `n ${c.y > 0 ? "up" : c.y < 0 ? "down" : ""}` }, c.y == null ? "" : sgn(c.y, 2)),
            el("td", { class: rd ? rd[2] : "" }, rd ? rd[0] : ""));
        })));
    };
    const tileMini = (label: string, val: string, sub: string, cls = "") => el("div", { class: "krns-mini" },
      el("span", {}, label), el("b", { class: cls }, val), el("small", {}, sub));
    const newsList = (topic: string, n = 4) => {
      const d = st.news[topic];
      if (!d) return st.newsErr[topic] ? el("div", { class: "krns-err" }, st.newsErr[topic]) : skeleton();
      if (!d.items.length) return el("div", { class: "krns-err" }, t("sem notícias recentes", "no recent news"));
      return el("ul", { class: "krns-list" }, ...d.items.slice(0, n).map((x: any) => el("li", {},
        el("a", { href: x.url, target: "_blank", rel: "noopener" }, x.title), el("small", {}, `${x.source ?? ""} · ${ago(x.published_at)}`))));
    };
    const detailFor: Record<MenuId, () => HTMLElement[]> = {
      news: () => [head(t("Notícias por tema", "News by topic")),
        ...TOPICS.map((tp) => el("div", { class: "krns-sub" }, el("h4", {}, `${t(...tp.name)}${tp.arrows ? t(" ⇄ EUA", " ⇄ US") : ""} ${t(...tp.sub)}`), newsList(tp.id, 2)))],
      mfg: () => {
        const ind = st.trends?.tiles?.find((x: any) => x.id === "industry");
        return [head("Manufacturing", "SERIES FRED:IPMAN"),
          ind ? el("div", { class: "krns-minis" },
            tileMini(t("Produção industrial EUA", "US industrial production"), ind.production.value == null ? "" : `${sgn(ind.production.value)}%`, `a/a · ${date(ind.production.date)}`, ind.production.value > 0 ? "up" : "down"),
            tileMini(t("Manufatura EUA", "US manufacturing"), ind.manufacturing.value == null ? "" : `${sgn(ind.manufacturing.value)}%`, `a/a · ${date(ind.manufacturing.date)}`, ind.manufacturing.value > 0 ? "up" : "down")) : skeleton(),
          el("h4", { class: "krns-h4" }, t("Ciclo dos grandes fabricantes (CYCL)", "Big manufacturers' cycle (CYCL)")),
          cyclesTable(new Set(["USA", "CHN", "DEU", "JPN", "KOR", "MEX"]))];
      },
      oil: () => {
        const bars: any[] = st.oil?.bars ?? [];
        const closes = bars.map((b) => b.close ?? null);
        const last = bars.length ? bars[bars.length - 1] : null;
        const m1 = bars.length > 22 ? bars[bars.length - 23] : null;
        const chg = last?.close != null && m1?.close ? (last.close / m1.close - 1) * 100 : null;
        const tk = (d: any) => d?.summary?.tankers;
        return [head("USOIL · WTI", "CHART WTI.CMD"),
          st.oilErr && !st.oil ? el("div", { class: "krns-err" }, st.oilErr) : !st.oil ? skeleton() : el("div", {},
            el("div", { class: "krns-big" }, last?.close == null ? "" : `US$ ${num(last.close, 2)}`,
              el("small", { class: chg == null ? "" : chg >= 0 ? "up" : "down" }, chg == null ? "" : ` ${sgn(chg)}% 1M`)),
            spark(closes.slice(-260), null, chg == null ? null : chg >= 0 ? "up" : "down", 300, 60),
            el("div", { class: "krns-foot" }, `${last?.source ?? ""} · ${date(last?.date)}`)),
          el("div", { class: "krns-minis" },
            tileMini(`${t("Petroleiros", "Tankers")} · ${st.china ? t(st.china.label[0], st.china.label[1]) : "China"}`, tk(st.china)?.last7 == null ? "" : `${num(tk(st.china).last7, 0)}/${t("dia", "day")}`, tk(st.china)?.chg_pct == null ? "" : `${sgn(tk(st.china).chg_pct)}% vs 28d`, tk(st.china)?.chg_pct > 0 ? "up" : "down"),
            tileMini(t("Petroleiros · Costa Oeste", "Tankers · West Coast"), tk(st.chus)?.last7 == null ? "" : `${num(tk(st.chus).last7, 1)}/${t("dia", "day")}`, tk(st.chus)?.chg_pct == null ? "" : `${sgn(tk(st.chus).chg_pct)}% vs 28d`, tk(st.chus)?.chg_pct > 0 ? "up" : "down")),
          el("h4", { class: "krns-h4" }, t("Notícias", "News")), newsList("OIL", 3)];
      },
      models: () => [head(t("Models · ciclo macro por país", "Models · macro cycle by country"), "CYCL"), cyclesTable(),
        el("div", { class: "krns-foot m" }, t("OECD CLI via FRED (≈2 meses de defasagem); leitura automática da fase e do momento.", "OECD CLI via FRED (~2-month lag); automatic reading of phase and momentum."))],
      usmca: () => [head("USMCA"), el("h4", { class: "krns-h4" }, t("Ciclo EUA · México · Canadá", "Cycle US · Mexico · Canada")),
        cyclesTable(new Set(["USA", "MEX", "CAN"])), el("h4", { class: "krns-h4" }, t("Notícias", "News")), newsList("USMCA", 3)],
      listener: () => [head(t("Policy listener · Fed · BCE · Copom", "Policy listener · Fed · ECB · Copom"), "CENB"), listenerList()],
    };
    const paintDetail = () => {
      fill(detail, ...detailFor[st.menu]());
      paintCyclesLayer();
    };

    // ---------------------------------------------------------------- listener
    const stanceTxt = (s: string | null | undefined) => (s === "hawkish" ? "HAWKISH" : s === "dovish" ? "DOVISH" : s === "neutral" ? t("NEUTRO", "NEUTRAL") : t("SEM SINAL", "NO SIGNAL"));
    const stanceChip = (s: string | null | undefined, net?: number | null) => el("span", { class: `krns-stance ${s ?? "none"}` },
      stanceTxt(s), net != null && s ? ` ${sgn(net, 2)}` : "");
    const levelTxt = (l: string) => (l === "high" ? t("ALTO", "HIGH") : l === "medium" ? t("MÉDIO", "MEDIUM") : t("BAIXO", "LOW"));
    const arrowOf = (d: string) => (d === "up" ? "▲" : d === "down" ? "▼" : "◆");
    const bankName = (b: string) => (st.listener?.bank_names?.[b] ? t(st.listener.bank_names[b][0], st.listener.bank_names[b][1]) : b);
    const kindName = (k: string) => (st.listener?.kinds?.[k] ? t(st.listener.kinds[k][0], st.listener.kinds[k][1]) : k);
    const aiBusy = new Set<string>();
    const readAi = async (it: any) => {
      if (aiBusy.has(it.key)) return;
      aiBusy.add(it.key);
      delete st.ai[it.key];
      if (st.menu === "listener") paintDetail();
      try {
        const r = await post("/api/krns/listener/ai", { key: it.key, lang: settings.lang }, {}, { signal: sig, timeoutMs: 120_000 });
        st.ai[it.key] = r.disabled ? { error: r.disabled } : r;
      } catch (e) {
        if ((e as any)?.name === "AbortError") return;
        st.ai[it.key] = { error: e instanceof Error ? e.message : String(e) };
      } finally {
        aiBusy.delete(it.key);
      }
      if (!sig.aborted && st.menu === "listener") paintDetail();
    };
    const aiBlock = (r: any) => el("div", { class: "krns-ai" },
      el("div", {}, el("b", {}, t("✦ IA ", "✦ AI ")), stanceChip(r.stance), r.score != null ? ` ${sgn(r.score, 0)}/5` : "", el("small", {}, ` · ${r.model}${r.cached ? t(" · cache", " · cached") : ""}`)),
      r.intent ? el("p", {}, el("b", {}, t("Intenção: ", "Intent: ")), r.intent) : null,
      r.summary ? el("p", {}, r.summary) : null,
      r.impacts?.length ? el("div", { class: "krns-assets" }, ...r.impacts.map((x: any) => el("span", { class: x.direction, title: x.why }, `${arrowOf(x.direction)} ${x.asset}`))) : null,
      el("small", { class: "m" }, r.note ?? ""));
    const listenerList = () => {
      const d = st.listener;
      if (!d) return st.listenerErr ? el("div", { class: "krns-err" }, st.listenerErr) : skeleton();
      const banks = el("div", { class: "krns-minis" }, ...Object.keys(d.banks).map((b) => {
        const x = d.banks[b];
        return tileMini(bankName(b), x.score == null ? "" : sgn(x.score, 2), x.stance ? `${stanceTxt(x.stance)} · ${x.n} ${t("textos/45d", "texts/45d")}` : t("sem sinal", "no signal"),
          x.stance === "hawkish" ? "down" : x.stance === "dovish" ? "up" : "");
      }));
      const items = (d.items as any[]).filter((x) => x.stance).slice(0, 12);
      return el("div", {}, banks,
        el("ul", { class: "krns-list krns-ls" }, ...items.map((it) => {
          const a = st.ai[it.key];
          const aiOut = el("div", {}, aiBusy.has(it.key) ? el("span", { class: "m" }, t("Lendo com IA…", "Reading with AI…"))
            : a?.error ? el("span", { class: "krns-err" }, a.error) : a ? aiBlock(a) : null);
          return el("li", {},
            el("div", { class: "krns-ls-h" }, el("b", {}, it.bank), ` ${kindName(it.kind)}${it.speaker ? ` · ${it.speaker}` : ""}`, el("small", {}, ` · ${ago(it.published_at)}`)),
            el("a", { href: it.url, target: "_blank", rel: "noopener" }, it.title),
            el("div", { class: "krns-ls-s" }, stanceChip(it.stance, it.net),
              el("span", { class: `krns-imp ${it.impact.level}` }, `${t("impacto", "impact")} ${levelTxt(it.impact.level)}`),
              it.basis === "summary" ? el("small", { class: "m" }, t(" · só título/resumo", " · title/summary only")) : null),
            it.impact.assets.length ? el("div", { class: "krns-assets" }, ...it.impact.assets.map((a: any) => el("span", { class: a.dir }, `${arrowOf(a.dir)} ${a.asset}`))) : null,
            ...it.evidence.slice(0, 2).map((e: any) => el("blockquote", { class: e.dir }, e.text)),
            el("button", { type: "button", class: "krns-ai-btn", disabled: aiBusy.has(it.key),
              title: t("Leitura pela IA com sua chave Anthropic (custo pequeno, dentro do teto diário)", "AI reading with your Anthropic key (small cost, within the daily ceiling)"),
              onclick: () => readAi(it) }, t("✦ Ler com IA", "✦ AI reading")), aiOut);
        })),
        el("div", { class: "krns-foot m" }, t(d.method[0], d.method[1])));
    };

    // the "Recognizing Data…" widget: waveform + the latest reading
    const wave = el("canvas", { class: "krns-wave", width: 360, height: 48, "aria-hidden": "true" }) as HTMLCanvasElement;
    const listenTxt = el("div", { class: "krns-listen-t" });
    listen.append(wave, listenTxt);
    const openListener = () => { st.menu = "listener"; paintMenu(); paintDetail(); };
    listen.setAttribute("role", "button");
    listen.setAttribute("tabindex", "0");
    listen.setAttribute("aria-label", t("Abrir o policy listener", "Open the policy listener"));
    listen.addEventListener("click", openListener);
    listen.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openListener(); } });
    let rot = 0;
    const paintListen = () => {
      const d = st.listener;
      const items: any[] = (d?.items ?? []).filter((x: any) => x.stance && x.stance !== "neutral").slice(0, 6);
      const it = items.length ? items[rot % items.length] : null;
      fill(listenTxt,
        el("div", { class: "krns-rec" }, t("Reconhecendo dados", "Recognizing Data"), el("span", { class: "krns-dots" }, "…")),
        it ? el("div", { class: "krns-listen-i" },
          el("div", {}, el("b", {}, it.bank), ` · ${kindName(it.kind)}${it.speaker ? ` · ${it.speaker}` : ""} · ${ago(it.published_at)}`),
          el("div", {}, stanceChip(it.stance, it.net), " ", el("span", { class: `krns-imp ${it.impact.level}` }, `${t("impacto", "impact")} ${levelTxt(it.impact.level)}`),
            it.impact.assets.length ? ` ${it.impact.assets.slice(0, 3).map((a: any) => `${arrowOf(a.dir)}${a.asset}`).join(" ")}` : ""))
          : st.listenerErr ? el("div", { class: "krns-err" }, st.listenerErr) : null);
    };
    every(9000, () => { rot++; paintListen(); });
    let raf = 0;
    const drawWave = (ts: number) => {
      if (!wave.isConnected) return;
      const c = wave.getContext("2d");
      if (c) {
        const W = wave.width, H = wave.height;
        c.clearRect(0, 0, W, H);
        const alphas = [0.95, 0.45, 0.25];
        c.strokeStyle = pal.accent;
        for (let k = 0; k < alphas.length; k++) {
          c.globalAlpha = alphas[k];
          c.beginPath();
          for (let x = 0; x <= W; x += 3) {
            const env = Math.sin((x / W) * Math.PI) ** 2;
            const y = H / 2 + env * (H * 0.36) * Math.sin(x / (16 + k * 5) + ts / (260 + k * 90) + k) * Math.cos(ts / (900 + k * 200));
            x ? c.lineTo(x, y) : c.moveTo(x, y);
          }
          c.lineWidth = k ? 1 : 1.4;
          c.stroke();
        }
        c.globalAlpha = 1;
      }
      raf = requestAnimationFrame(drawWave);
    };
    raf = requestAnimationFrame(drawWave);
    v.onDispose(() => cancelAnimationFrame(raf));

    // ---------------------------------------------------------------- menu
    const MENU: [MenuId, string, [string, string]][] = [
      ["news", "news", ["News", "News"]], ["mfg", "mfg", ["Manufacturing", "Manufacturing"]], ["oil", "oil", ["USOIL", "USOIL"]],
    ];
    const MENU2: [MenuId, string, [string, string]][] = [["models", "", ["Models", "Models"]], ["usmca", "usmca", ["USMCA", "USMCA"]]];
    const menuBtn = ([id, ic, name]: [MenuId, string, [string, string]]) => el("button", { type: "button", class: `krns-mi${st.menu === id ? " on" : ""}`,
      "aria-label": t(...name), "aria-pressed": String(st.menu === id),
      onclick: () => { st.menu = id; paintMenu(); paintDetail(); if (id === "oil") loadOil(); } },
      ic ? icon(ic, 14) : el("span", { class: "krns-x2" }, "X", el("sup", {}, "2")), el("span", {}, t(...name)));
    const paintMenu = () => fill(menu, el("div", { class: "krns-mg" }, ...MENU.map(menuBtn)), el("div", { class: "krns-mg" }, ...MENU2.map(menuBtn)));

    // ---------------------------------------------------------------- right column
    const paintTopics = () => fill(topicsBox, ...TOPICS.map((tp) => {
      const d = st.news[tp.id];
      const n = d?.count_7d;
      return el("button", { type: "button", class: `krns-topic${st.topic === tp.id ? " on" : ""}`, onclick: () => { st.topic = tp.id; paintTopics(); paintNews(); } },
        el("b", {}, t(...tp.name), tp.arrows ? el("span", { class: "krns-swap" }, icon("swap", 13)) : null, tp.arrows ? t(" EUA", " US") : ""),
        el("span", { class: "m" }, t(...tp.sub)), el("span", { class: "krns-fill" }),
        el("span", { class: "krns-badge", title: t("notícias nos últimos 7 dias", "news in the last 7 days") },
          n == null ? (st.newsErr[tp.id] ? "—" : "…") : `${n} News`));
    }));
    const imgUrl = new Map<string, Promise<string>>();
    const image = (path: string, box: HTMLElement) => {
      let pr = imgUrl.get(path);
      if (!pr) {
        pr = fetch(`${API_BASE}${path}`, { signal: sig }).then((r) => (r.ok ? r.blob() : Promise.reject(new Error(String(r.status)))))
          .then((b) => { const u = URL.createObjectURL(b); blobs.push(u); return u; });
        pr.catch(() => imgUrl.delete(path));
        imgUrl.set(path, pr);
      }
      pr.then((u) => {
        box.style.backgroundImage = `url("${u}")`;
        box.classList.add("has");
      }).catch(() => { /* no image: the card keeps its plain header */ });
    };
    const paintNews = () => {
      const d = st.news[st.topic];
      if (!d) return fill(newsBox, st.newsErr[st.topic] ? el("div", { class: "krns-card krns-err" }, st.newsErr[st.topic]) : el("div", { class: "krns-card" }, skeleton()));
      const items = (d.items as any[]).slice(0, 2);
      if (!items.length) return fill(newsBox, el("div", { class: "krns-card krns-err" }, t("sem notícias recentes", "no recent news")));
      fill(newsBox, ...items.map((x) => {
        const img = el("div", { class: "krns-img" }, el("span", {}, x.source ?? ""));
        if (x.image) image(x.image, img);
        return el("a", { class: "krns-ncard", href: x.url, target: "_blank", rel: "noopener" }, img,
          el("div", { class: "krns-nbody" }, el("div", { class: "krns-nt" }, x.title),
            el("div", { class: "krns-ns" }, x.source ?? ""), el("div", { class: "krns-na" }, ago(x.published_at))));
      }), el("div", { class: "krns-via" }, `${d.via ?? ""} · ${t("atualizado", "updated")} ${ago(d.fetched_at)}`));
    };
    const paintTrends = () => {
      const d = st.trends;
      const tile = (id: string, open: () => void) => {
        const x = d?.tiles?.find((y: any) => y.id === id);
        let val = "", sub = "", cls = "";
        if (x && id === "jobs") {
          val = x.payrolls.value == null ? "" : `${sgn(x.payrolls.value, 0)} ${t("mil", "k")}`;
          sub = x.unemployment.value == null ? "" : `${t("desemprego", "unemployment")} ${num(x.unemployment.value, 1)}% · ${dm(x.payrolls.date, true)}`;
          cls = x.payrolls.value > 0 ? "up" : "down";
        } else if (x && id === "industry") {
          val = x.production.value == null ? "" : `${sgn(x.production.value)}% a/a`;
          sub = x.manufacturing.value == null ? "" : `${t("manufatura", "manufacturing")} ${sgn(x.manufacturing.value)}% · ${dm(x.production.date, true)}`;
          cls = x.production.value > 0 ? "up" : "down";
        } else if (x && id === "fed") {
          val = x.tone.score == null ? "" : `${sgn(x.tone.score, 2)} ${stanceTxt(x.tone.stance)}`;
          sub = x.ust2y.chg == null ? "" : `UST 2A ${num(x.ust2y.value, 2)}% · ${sgn(x.ust2y.chg * 100, 0)} bp 1M`;
          cls = x.tone.stance === "hawkish" ? "down" : x.tone.stance === "dovish" ? "up" : "";
        }
        const label = x ? t(x.label[0], x.label[1]) : id === "jobs" ? t("Emprego EUA", "US jobs") : id === "industry" ? t("Atividade Industrial", "Industrial activity") : "FED Hawkish";
        return el("div", { class: "krns-trend" }, el("div", { class: "krns-trend-l" }, label),
          el("div", { class: `krns-trend-v ${cls}` }, val), el("div", { class: "krns-trend-s" }, sub),
          el("button", { type: "button", class: "krns-plus", title: t("Abrir detalhes numa nova aba", "Open details in a new tab"), onclick: open }, icon("plus", 14)));
      };
      fill(trendsBox,
        tile("jobs", () => v.newTab?.({ fn: "SERIES", tails: ["FRED:PAYEMS"] })),
        tile("industry", () => v.newTab?.({ fn: "SERIES", tails: ["FRED:INDPRO"] })),
        tile("fed", () => { st.menu = "listener"; paintMenu(); paintDetail(); }));
    };

    // ---------------------------------------------------------------- top bar: status pills and menu
    const paintPills = () => fill(statusPills,
      st.demo ? el("span", { class: "krns-pill fict" }, t("DEMO AIS FICTÍCIO", "FICTITIOUS AIS DEMO")) : null,
      el("span", { class: "krns-pill" }, `PortWatch ${st.china?.latest ? `${t("até", "to")} ${dm(st.china.latest)}` : "…"}`),
      el("span", { class: `krns-pill ${st.aisKey === false || st.aisErr ? "off" : ""}` },
        st.aisKey === false ? t("AIS sem fonte", "AIS no source") : st.aisKey === null && st.aisErr ? t("AIS indisponível", "AIS unavailable") : "AIS"),
      el("span", { class: "krns-pill" }, `Listener ${st.listener ? ago(st.listener.fetched_at) : "…"}`));
    const hmenu = el("div", { class: "krns-hmenu", hidden: true });
    root.append(hmenu);
    const closeH = () => { hmenu.hidden = true; hamburger.setAttribute("aria-expanded", "false"); };
    const hItem = (label: string, fn: () => void) => el("button", { type: "button", onclick: () => { closeH(); fn(); } }, label);
    const paintH = () => fill(hmenu,
      hItem(t("Logística (recentrar mapa)", "Logistics (re-centre map)"), () => { moved = false; fitView(); }),
      hItem(t("Ciclos macro (Models)", "Macro cycles (Models)"), () => { st.menu = "models"; paintMenu(); paintDetail(); }),
      hItem(t("Policy listener", "Policy listener"), () => { st.menu = "listener"; paintMenu(); paintDetail(); }),
      hItem(st.demo ? t("Desligar demo AIS (FICTÍCIO)", "Turn off AIS demo (FICTITIOUS)") : t("Ligar demo AIS (FICTÍCIO)", "Turn on AIS demo (FICTITIOUS)"), () => {
        st.demo = !st.demo;
        if (st.demo) demoLayer.addTo(map); else demoLayer.remove();
        fictTag.hidden = !st.demo;
        paintDemo(); paintLegend(); paintPills();
      }),
      hItem(t("Rotas marítimas: mostrar/ocultar", "Shipping routes: show/hide"), () => (map.hasLayer(routesLayer) ? routesLayer.remove() : routesLayer.addTo(map))),
      hItem(t("Outras IAs: Reia — backtest de hipóteses", "Other AIs: Reia — hypothesis back-tests"), () => v.newTab?.({ fn: "REIA", tails: [] })),
      hItem(t("Outras IAs: Era — portfólios pelo ciclo", "Other AIs: Era — portfolios by the cycle"), () => v.newTab?.({ fn: "ERA", tails: [] })),
      hItem(t("Fontes e método (HELP KRNS)", "Sources and method (HELP KRNS)"), () => v.newTab?.({ fn: "HELP", tails: ["KRNS"] })),
      hItem(t("Atualizar dados", "Refresh data"), () => { loadAll(); toast(t("KRNS: atualizando…", "KRNS: refreshing…")); }));
    hamburger.setAttribute("aria-expanded", "false");
    hamburger.addEventListener("click", (e) => { e.stopPropagation(); paintH(); hmenu.hidden = !hmenu.hidden; hamburger.setAttribute("aria-expanded", String(!hmenu.hidden)); });
    hmenu.addEventListener("keydown", (e) => { if (e.key === "Escape") { closeH(); hamburger.focus(); } });
    const outside = (e: MouseEvent) => { if (!hmenu.hidden && !hmenu.contains(e.target as Node) && !hamburger.contains(e.target as Node)) closeH(); };
    document.addEventListener("mousedown", outside);
    v.onDispose(() => document.removeEventListener("mousedown", outside));

    // ---------------------------------------------------------------- loading
    const msg = (e: unknown) => (e instanceof Error ? e.message : String(e));
    const guard = async <T>(p: Promise<T>, ok: (x: T) => void, bad: (m: string) => void) => {
      try { const x = await p; if (!sig.aborted) ok(x); } catch (e) { if (!sig.aborted && (e as any)?.name !== "AbortError") bad(msg(e)); }
    };
    const LONG = { signal: sig, timeoutMs: 180_000 };
    // A failed source is asked again after 20 s, 40 s, 80 s… (5 tries): a worker that was restarting or a source that
    // timed out once does not leave a card offline until the next scheduled refresh.
    const tries: Record<string, number> = {};
    const retry = (key: string, fn: () => void) => {
      const n = (tries[key] = (tries[key] ?? 0) + 1);
      if (n <= 5) timers.push(window.setTimeout(() => { if (!sig.aborted) fn(); }, 20_000 * 2 ** (n - 1)));
    };
    const fine = (key: string) => { tries[key] = 0; };
    const loadChina = () => {
      const group = st.chinaGroup; // a slower answer for a group the select has left must not overwrite the new one
      return guard(api(`/api/krns/logistics?${qs({ group })}`, LONG),
        (d) => { if (group !== st.chinaGroup) return; fine("china"); st.china = d; st.chinaErr = ""; paintChina(); paintPills(); if (st.menu === "oil") paintDetail(); status(); },
        (m) => { if (group !== st.chinaGroup) return; st.chinaErr = m; paintChina(); retry("china", loadChina); });
    };
    const loadChus = () => guard(api(`/api/krns/logistics?${qs({ group: "USWC" })}`, LONG),
      (d) => { fine("chus"); st.chus = d; st.chusErr = ""; paintChus(); if (st.menu === "oil") paintDetail(); },
      (m) => { st.chusErr = m; paintChus(); retry("chus", loadChus); });
    const loadNews = (topic: string) => guard(api(`/api/krns/news?${qs({ topic })}`, { signal: sig, timeoutMs: 60_000 }),
      (d) => { fine(`news:${topic}`); st.news[topic] = d; delete st.newsErr[topic]; paintTopics(); if (topic === st.topic) paintNews(); if (["news", "usmca", "oil"].includes(st.menu)) paintDetail(); },
      (m) => { st.newsErr[topic] = m; paintTopics(); if (topic === st.topic) paintNews(); retry(`news:${topic}`, () => loadNews(topic)); });
    const loadListener = () => guard(api("/api/krns/listener", { signal: sig, timeoutMs: 120_000 }),
      (d) => { fine("listener"); st.listener = d; st.listenerErr = ""; paintListen(); paintPills(); if (st.menu === "listener") paintDetail(); },
      (m) => { st.listenerErr = m; paintListen(); if (st.menu === "listener") paintDetail(); retry("listener", loadListener); });
    const loadTrends = () => guard(api("/api/krns/trends", { signal: sig, timeoutMs: 120_000 }),
      (d) => { fine("trends"); st.trends = d; paintTrends(); if (st.menu === "mfg") paintDetail(); }, () => { paintTrends(); retry("trends", loadTrends); });
    const loadCycles = () => guard(api("/api/cycl?trail=24", { signal: sig, timeoutMs: 120_000 }),
      (d) => { fine("cycles"); st.cycles = d; st.cyclesErr = ""; paintDetail(); },
      (m) => { st.cyclesErr = m; paintDetail(); retry("cycles", loadCycles); });
    const loadOil = () => { if (!st.oil) guard(api<PricesV1>("/api/prices/WTI.CMD?years=1", { signal: sig, timeoutMs: 60_000 }),
      (d: any) => { st.oil = { bars: d?.bars ?? [] }; st.oilErr = ""; if (st.menu === "oil") paintDetail(); },
      (m) => { st.oilErr = m; if (st.menu === "oil") paintDetail(); retry("oil", loadOil); }); };
    const loadMap = () => {
      const routes = () => guard(api("/api/krns/routes", LONG), (d) => { st.routes = d; paintRoutes(); paintDemo(); }, () => retry("routes", routes));
      const ports = () => guard(api("/api/krns/ports", LONG), (d) => { st.ports = d; paintPorts(); }, () => retry("ports", ports));
      routes(); ports();
    };
    const loadAis = async () => {
      if (st.aisKey === null) {  // an error leaves it unknown (asked again next tick), never "no key"
        try { const s = await api("/api/ship/status", { signal: sig }); st.aisKey = !!s.key; st.aisErr = ""; }
        catch (e) { if (sig.aborted) return; st.aisErr = msg(e); }
        paintPills();
      }
      if (!st.aisKey) return paintAis();
      guard(api(`/api/ship/vessels?${qs({ bbox: SHA_BOX.join(",") })}`, { signal: sig }), (d) => { st.ais = d; paintAis(); }, () => paintAis());
    };
    const loadAll = () => {
      loadChina(); loadChus(); loadMap(); loadListener(); loadTrends(); loadCycles(); loadAis();
      for (const tp of [...TOPICS.map((x) => x.id), "OIL"]) loadNews(tp);
    };
    const status = () => v.status({ source: "IMF PortWatch · Fed/BCE/BCB · Bing News · FRED · OECD (CYCL)", published: st.china?.latest ?? null,
                                    ingested: st.china?.ingested_at ?? null, badge: st.china?.stale ? "stale" : "fresh",
                                    badgeText: st.china?.stale ? t("cache", "cached") : t("atual", "fresh") });

    paintMenu(); paintChina(); paintChus(); paintDetail(); paintListen(); paintTopics(); paintNews(); paintTrends(); paintPills(); paintLegend();
    // the layers painted with token values follow the theme (labels, cards and charts in CSS do on their own)
    v.onDispose(onThemeChange(() => {
      pal = palette();
      root.style.setProperty("--krns-tiles", tileFilter());
      boxes.forEach((b) => b.setStyle({ color: pal.accent }));
      paintLane(); paintRoutes(); paintPorts(); paintDemo(); paintAis();
    }));
    requestAnimationFrame(paintLinks);
    loadAll();
    every(120_000, loadListener);
    every(15_000, loadAis);
    every(15 * 60_000, () => { for (const tp of [...TOPICS.map((x) => x.id), "OIL"]) loadNews(tp); });
    every(30 * 60_000, loadTrends);
    every(6 * 3600_000, () => { loadChina(); loadChus(); });
  },
});
