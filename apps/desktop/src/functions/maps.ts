// MAPS — Global Perspectives (worker geomap.py, /api/maps/*): a dark vector map of pipelines, maritime trade flows,
// chokepoints, manufacturing facilities, climate hazards, geopolitical events and live traffic, with a dataset browser,
// a search that flies to a place or loads a company's facilities and supply chain, drawing tools (polygon, circle, box,
// distance ruler, pin notes) whose zone is scored locally (maps-core.ts) and by the worker (POST /api/maps/spatial), and
// Table / Chart / News views that can be scoped to the zone. Saved custom maps go to the worker and to localStorage
// "pbb.maps.saved" (read by G <GO>). Map © OpenStreetMap contributors; tiles load on demand only.
import * as L from "leaflet";
import "leaflet/dist/leaflet.css";
import "./maps.css";
import { createChart, LineSeries, type IChartApi, type ISeriesApi, type Time } from "lightweight-charts";
import { api, post, qs } from "../api";
import { register } from "../command";
import { chartTheme, cssVar, isLight, onThemeChange } from "../design/theme";
import { dateTime, num, t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { actBtn, head, menuAct, numberKeys, pickField, redBar, tabsRow } from "../screen";
import type { ExportData, View } from "../types";
import { downloadCsv, el, fill, table, tableExport, toast, type Col } from "../ui";
import * as M from "./maps-core";
import type { SlideCaptureInput } from "./present";

register({
  name: "MAPS",
  aliases: ["MAP", "GMAP"],
  title: ["Perspectivas globais (mapa)", "Global perspectives map"],
  tails: ["GLOBAL", "EUROPE", "AMERICAS", "ASIA", "MIDEAST", "BRAZIL", "MAP", "TABLE", "CHART", "NEWS", "ENERGY", "TRADE", "SUPPLY", "CLIMATE", "GEO", "ALL"],
  usage: "MAPS [GLOBAL|EUROPE|AMERICAS|ASIA|MIDEAST|BRAZIL] [MAP|TABLE|CHART|NEWS] [ENERGY|TRADE|SUPPLY|CLIMATE|GEO|ALL] [<TICKER>]",
  examples: ["MAPS", "MAPS EUROPE ENERGY", "MAPS MIDEAST TRADE", "MAPS VALE3", "MAPS ASIA SUPPLY TABLE"],
  help: [
    "Perspectivas globais: mapa vetorial escuro com gasodutos e oleodutos (por diâmetro e situação: 36\" ou mais, 24\" a 36\", menos de 24\", planejados, fora de operação), fluxos de comércio marítimo, pontos de estrangulamento, instalações industriais, zonas de risco climático, eventos geopolíticos e tráfego ao vivo (navios e aeronaves). Browse Datasets abre o catálogo por categoria com predefinições de um clique; a busca voa até um país, porto, duto ou estreito, ou carrega as instalações e a cadeia de suprimentos de um ticker. Draw desenha um polígono, círculo ou retângulo: a zona é avaliada na hora (elementos atingidos por camada, tickers expostos, área e uma nota de risco 0–100) e pelo worker, e pode restringir a Tabela e as Notícias; há também régua de distância (km e milhas náuticas) e notas fixadas. Clique num elemento para ver os dados, a série histórica e atalhos (<TICKER> CHART, SPLC, LINE, notícias). Vistas: Mapa, Tabela (busca, ordenação, CSV/XLSX), Gráfico (série do estreito, duto, fluxo ou risco climático) e Notícias (por região, país, ticker ou zona, com o tom). Ações: salvar o mapa (também visto em G), exportar apresentação, adicionar slide ao deck, PNG, GeoJSON, tabela e regiões. Mapa © colaboradores do OpenStreetMap.",
    "Global perspectives: a dark vector map of gas and oil pipelines (by diameter and status: 36\" and over, 24\" to 36\", under 24\", planned, not operational), maritime trade flows, chokepoints, manufacturing facilities, climate risk zones, geopolitical events and live traffic (vessels and aircraft). Browse Datasets opens the catalogue by category with one-click presets; the search flies to a country, port, pipeline or chokepoint, or loads a ticker's facilities and supply chain. Draw sketches a polygon, circle or box: the zone is scored at once (features hit by layer, exposed tickers, area and a 0–100 risk score) and by the worker, and can scope the Table and News; there is also a distance ruler (km and nautical miles) and pinned notes. Click a feature for its data, its history and shortcuts (<TICKER> CHART, SPLC, LINE, news). Views: Map, Table (search, sort, CSV/XLSX), Chart (the series of a chokepoint, pipeline, flow or climate metric) and News (by region, country, ticker or zone, with tone). Actions: save the map (also listed in G), export a presentation, add a slide to the deck, PNG, GeoJSON, table and region presets. Map © OpenStreetMap contributors.",
  ],
  render: (v: View) => renderMaps(v),
});

type LayerKey = M.LayerKey;
type DrawMode = "polygon" | "circle" | "bbox" | "measure" | "pin" | null;

const PREFS_KEY = "pbb.maps.prefs", PINS_KEY = "pbb.maps.pins";
const PANE_Z: Record<LayerKey, number> = { climate_risk: 404, geopolitics: 408, pipelines: 420, trade_flows: 430, facilities: 612, chokepoints: 620, live_vessels: 624, live_aircraft: 628 };
const PIPE_W: Record<M.PipeClass, number> = { big: 3.4, mid: 2.5, small: 1.7, planned: 2.2, down: 2.2 };
const LAYER_SW: Record<LayerKey, string> = {
  pipelines: "var(--mp-big)", trade_flows: "var(--mp-flow)", chokepoints: "var(--mp-choke)", facilities: "var(--mp-fac)", climate_risk: "var(--mp-sev3)",
  geopolitics: "var(--mp-geo)", live_vessels: "var(--series-6)", live_aircraft: "var(--series-2)",
};
const VIEW_NAMES: Record<M.MapsView, [string, string]> = { MAP: ["Mapa", "Map"], TABLE: ["Tabela", "Table"], CHART: ["Gráfico", "Chart"], NEWS: ["Notícias", "News"] };
const lname = (k: LayerKey) => t(...M.LAYER_NAMES[k]);
const L2 = (x: [string, string]) => t(x[0], x[1]);

interface Prefs { layers: LayerKey[]; opacity: Partial<Record<LayerKey, number>>; filters: M.FeatureFilter; drawer: boolean; legendMin: boolean }

function loadJson<T>(key: string, fallback: T): T {
  try { const s = localStorage.getItem(key); return s ? (JSON.parse(s) as T) : fallback; } catch { return fallback; }
}
function saveJson(key: string, value: unknown) {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* storage off */ }
}
function download(blob: Blob, name: string) {
  const a = el("a", { href: URL.createObjectURL(blob), download: name });
  document.body.append(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
}
const fileStamp = () => new Date().toISOString().slice(0, 16).replace(/[:T]/g, "-");
const fmtNum = (x: number | null | undefined, d = 0) => (x == null || !Number.isFinite(x) ? "—" : num(x, d));
const fmtKm = (km: number) => `${num(km, km < 10 ? 2 : km < 100 ? 1 : 0)} km · ${num(M.kmToNm(km), km < 10 ? 2 : km < 100 ? 1 : 0)} nm`;

async function renderMaps(v: View) {
  const words = M.parseMapsTails(v.ctx.tails, v.ctx.security ?? null);
  const prefs = loadJson<Partial<Prefs>>(PREFS_KEY, {});
  const st = {
    view: (words.view ?? "MAP") as M.MapsView,
    region: words.region ?? "GLOBAL",
    layers: new Set<LayerKey>(words.layers ?? (Array.isArray(prefs.layers) ? prefs.layers.filter(M.isLayerKey) : M.DEFAULT_LAYERS)),
    opacity: { ...(prefs.opacity ?? {}) } as Partial<Record<LayerKey, number>>,
    filters: { ...(prefs.filters ?? {}) } as M.FeatureFilter,
    drawer: prefs.drawer !== false,
    legendMin: prefs.legendMin === true,
    zone: null as M.Zone | null,
    zoneScope: true,
    impact: null as M.Impact | null,
    selected: null as string | null,
    seriesId: null as string | null,
    tableQ: "",
    newsQ: "",
  };
  const savePrefs = () => saveJson(PREFS_KEY, { layers: [...st.layers], opacity: st.opacity, filters: st.filters, drawer: st.drawer, legendMin: st.legendMin } satisfies Prefs);

  let catalog: M.Catalog = M.parseCatalog(null);
  let features: M.MapFeature[] = [];
  let meta: any = null;
  let company: any = null;
  let companyFeatures: M.MapFeature[] = [];
  let saved: M.SavedMapRec[] = M.parseSavedList(loadJson<unknown>(M.SAVED_KEY, []));
  let pins: M.Pin[] = M.parseSaved({ id: "pins", center: [0, 0], pins: loadJson<unknown>(PINS_KEY, []) })?.pins ?? [];
  let loadErr = "";
  let seq = 0;

  // ------------------------------------------------------------------ layout
  const mapBox = el("div", { class: "mp-map" });
  const banner = el("div", { class: "mp-box mp-banner" });
  const hint = el("div", { class: "mp-box mp-hint" });
  hint.hidden = true;
  const legend = el("div", { class: "mp-box mp-legend" });
  const insp = el("div", { class: "mp-card mp-insp" });
  insp.hidden = true;
  const impactCard = el("div", { class: "mp-card mp-impact" });
  impactCard.hidden = true;
  const viewPane = el("div", { class: "mp-view" });
  viewPane.hidden = true;
  const stage = el("div", { class: "mp-stage" }, mapBox, banner, hint, legend, insp, impactCard, viewPane);
  const drawer = el("div", { class: "mp-drawer" });
  drawer.hidden = !st.drawer;
  const modal = el("div", { class: "mp-modal" });
  modal.hidden = true;
  const root = el("div", { class: "mp" }, el("div", { class: "mp-main" }, stage, drawer), modal);
  fill(v.body, root);

  // ------------------------------------------------------------------ map
  const tint = () => mapBox.classList.toggle("dk", !isLight());
  tint();
  const map = L.map(mapBox, { minZoom: 2, maxZoom: 16, worldCopyJump: true, zoomSnap: 0.25, preferCanvas: false });
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19, updateWhenZooming: false, crossOrigin: "anonymous",
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>',
  }).addTo(map);
  map.attributionControl.setPrefix(false);
  const panes = {} as Record<LayerKey, HTMLElement>;
  for (const k of M.LAYER_KEYS) {
    panes[k] = map.createPane(`mp-${k}`);
    panes[k].style.zIndex = String(PANE_Z[k]);
  }
  map.createPane("mp-company").style.zIndex = "634";
  map.createPane("mp-draw").style.zIndex = "640";
  const applyOpacity = () => { for (const k of M.LAYER_KEYS) panes[k].style.opacity = String(st.opacity[k] ?? 1); };
  applyOpacity();
  const groups = {} as Record<LayerKey, L.LayerGroup>;
  for (const k of M.LAYER_KEYS) groups[k] = L.layerGroup().addTo(map);
  const companyGroup = L.layerGroup().addTo(map);
  const companyFacGroup = L.layerGroup().addTo(map);
  const zoneGroup = L.layerGroup().addTo(map);
  const measureGroup = L.layerGroup().addTo(map);
  const pinGroup = L.layerGroup().addTo(map);
  const tempGroup = L.layerGroup().addTo(map);
  const byFeature = new Map<string, L.Layer[]>();

  const fitBox = (b: M.BBox, fly = false) => {
    const bounds = L.latLngBounds([b[0], b[1]], [b[2], b[3]]);
    if (fly) map.flyToBounds(bounds, { duration: 0.8, padding: [12, 12] });
    else map.fitBounds(bounds, { padding: [8, 8] });
  };
  const startBox = (): M.BBox => M.REGIONS[st.region]?.bbox ?? M.REGIONS.GLOBAL.bbox;
  fitBox(startBox());
  let sized = mapBox.clientWidth > 0 && mapBox.clientHeight > 0;
  const ro = new ResizeObserver(() => {
    if (!mapBox.isConnected) return;
    map.invalidateSize({ debounceMoveend: true });
    if (!sized && mapBox.clientWidth > 0 && mapBox.clientHeight > 0) { sized = true; fitBox(startBox()); }
  });
  ro.observe(mapBox);

  let chart: IChartApi | null = null;
  const dropChart = () => { if (chart) { try { chart.remove(); } catch { /* already gone */ } chart = null; } };
  v.onDispose(onThemeChange(() => { tint(); if (st.view === "CHART") paintView(); }));
  v.onDispose(() => { ro.disconnect(); dropChart(); map.remove(); sugg.remove(); });

  // ------------------------------------------------------------------ features on the map
  const visible = (): M.MapFeature[] => M.applyFilter([...features.filter((f) => st.layers.has(f.layer)), ...companyFeatures], st.filters);
  const scoped = (): M.MapFeature[] => (st.zone && st.zoneScope ? M.filterFeaturesByGeometry(visible(), st.zone) : visible());
  const findFeature = (id: string) => features.find((f) => f.id === id) ?? companyFeatures.find((f) => f.id === id) ?? null;

  const icon = (html: string, size = 15) => L.divIcon({ className: "mp-ic", html, iconSize: [size, size], iconAnchor: [size / 2, size / 2] });
  const esc = (s: string) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

  function drawFeature(f: M.MapFeature, target: L.LayerGroup, pane: string): L.Layer[] {
    const out: L.Layer[] = [];
    const tip = `${f.name}${M.categoryOf(f) ? ` · ${M.categoryOf(f)}` : ""}`;
    const click = (e: L.LeafletMouseEvent) => { if (mode) return; L.DomEvent.stopPropagation(e); select(f.id, false); };
    const bind = (l: L.Path | L.Marker) => { l.bindTooltip(el("span", {}, tip), { sticky: true, direction: "top" }); l.on("click", click as L.LeafletEventHandlerFn); };
    const sev = M.severityOf(f.props);
    if (f.shape === "line") {
      for (const path of f.lines ?? []) {
        if (f.layer === "pipelines") {
          const cls = M.pipelineClass(f.props);
          out.push(L.polyline(path, { pane, className: `mp-pipe mp-pipe-${cls}`, weight: PIPE_W[cls], interactive: false }));
        } else if (f.layer === "trade_flows") {
          out.push(L.polyline(path, { pane, className: "mp-flow-glow", weight: 7, interactive: false }));
          out.push(L.polyline(path, { pane, className: "mp-flow", weight: 1.8, interactive: false }));
        } else {
          out.push(L.polyline(path, { pane, className: f.layer === "geopolitics" ? "mp-geo-area" : "mp-pipe mp-pipe-mid", weight: 2, interactive: false }));
        }
        const hit = L.polyline(path, { pane, className: "mp-hit", weight: 12, opacity: 0 });
        bind(hit);
        out.push(hit);
      }
    } else if (f.shape === "polygon") {
      const cls = f.layer === "climate_risk" ? `mp-clim mp-sev-${sev}` : f.layer === "geopolitics" ? "mp-geo-area" : "mp-zone-temp";
      for (const ring of f.rings ?? []) {
        const p = L.polygon(ring, { pane, className: cls, weight: 1, fillOpacity: f.layer === "climate_risk" ? 0.1 + sev * 0.06 : 0.14, opacity: 0.8 });
        bind(p);
        out.push(p);
      }
    } else if (f.point) {
      let m: L.Marker | L.CircleMarker;
      if (f.layer === "chokepoints") m = L.marker(f.point, { pane, icon: icon(`<span class="mp-dia mp-sev-${sev}"></span>`), keyboard: false });
      else if (f.layer === "facilities") m = L.marker(f.point, { pane, icon: icon(`<span class="mp-fac${target === companyFacGroup ? " co" : ""}"></span>`), keyboard: false });
      else if (f.layer === "geopolitics") m = L.marker(f.point, { pane, icon: icon('<span class="mp-geo">!</span>'), keyboard: false });
      else if (f.layer === "climate_risk") m = L.circleMarker(f.point, { pane, radius: 7, className: `mp-clim mp-sev-${sev}`, fillOpacity: 0.35, weight: 1 });
      else m = L.circleMarker(f.point, { pane, radius: 3, className: f.layer === "live_aircraft" ? "mp-live-air" : "mp-live-ship", fillOpacity: 0.95, weight: 1 });
      bind(m);
      out.push(m);
    }
    out.forEach((l) => l.addTo(target));
    return out;
  }

  function paintFeatures() {
    for (const k of M.LAYER_KEYS) groups[k].clearLayers();
    companyFacGroup.clearLayers();
    byFeature.clear();
    const fs = M.applyFilter(features.filter((f) => st.layers.has(f.layer)), st.filters);
    for (const f of fs) byFeature.set(f.id, drawFeature(f, groups[f.layer], `mp-${f.layer}`));
    for (const f of companyFeatures) byFeature.set(f.id, drawFeature(f, companyFacGroup, "mp-company"));
    markSelected();
  }

  function markSelected() {
    mapBox.querySelectorAll(".mp-sel").forEach((n) => n.classList.remove("mp-sel"));
    if (!st.selected) return;
    for (const l of byFeature.get(st.selected) ?? []) {
      const node = (l as any).getElement?.() as Element | undefined;
      if (node && !node.classList.contains("mp-flow-glow")) node.classList.add("mp-sel");
    }
  }

  // ------------------------------------------------------------------ banner, legend
  function paintBanner() {
    const n = visible().length;
    const lines: (Node | null)[] = [
      el("div", {}, el("b", {}, `${n}`), ` ${t("elementos visíveis", "features shown")}`,
        el("span", { class: "muted" }, ` · ${[...st.layers].length} ${t("camadas", "layers")}${meta?.ingested_at ? ` · ${dateTime(meta.ingested_at)}` : ""}`)),
      meta?.fixture ? el("div", { class: "warn" }, t("Dados de demonstração (fixture)", "Demo data (fixture)")) : null,
      loadErr ? el("div", { class: "warn" }, loadErr) : null,
      !meta && !loadErr && st.layers.size ? el("div", { class: "muted" }, t("Carregando camadas…", "Loading layers…")) : null,
    ];
    fill(banner, ...lines);
  }

  const lineSw = (cls: string, w = 2.5) => {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 26 10");
    const p = document.createElementNS(ns, "path");
    p.setAttribute("d", "M1 5H25");
    p.setAttribute("class", cls);
    p.setAttribute("stroke-width", String(w));
    svg.append(p);
    return svg;
  };
  const li = (sw: Node, label: string) => el("div", { class: "li" }, sw, label);
  const box = (bg: string, round = false, rot = false) => el("span", { class: "sw", style: { background: bg, borderRadius: round ? "50%" : "0", transform: rot ? "rotate(45deg) scale(.8)" : "" } });

  function paintLegend() {
    const parts: (Node | null)[] = [el("button", { class: "toggle", title: t("Recolher / expandir", "Collapse / expand"),
      onclick: () => { st.legendMin = !st.legendMin; savePrefs(); paintLegend(); } }, st.legendMin ? "▸" : "▾")];
    if (st.layers.has("pipelines")) {
      parts.push(el("div", { class: "lh" }, t("Gasodutos e oleodutos", "Natural Gas Pipelines")),
        ...M.PIPE_CLASSES.map((c) => li(lineSw(`mp-pipe mp-pipe-${c}`, PIPE_W[c]), L2(M.PIPE_NAMES[c]))));
    }
    if (st.layers.has("trade_flows")) parts.push(el("div", { class: "lh" }, t("Fluxos de comércio", "Trade Flows")), li(lineSw("mp-flow", 2), t("Rota marítima (sentido animado)", "Maritime route (animated direction)")));
    if (st.layers.has("chokepoints")) {
      parts.push(el("div", { class: "lh" }, t("Pontos de estrangulamento", "Chokepoints")), li(box("var(--mp-choke)", false, true), t("Estreito / canal", "Strait / canal")),
        li(box("var(--mp-sev3)", false, true), t("Risco alto", "High risk")));
    }
    if (st.layers.has("facilities") || companyFeatures.length) parts.push(el("div", { class: "lh" }, t("Instalações", "Facilities")), li(box("var(--mp-fac)"), t("Planta / mina / fábrica", "Plant / mine / fab")),
      companyFeatures.length ? li(box("var(--series-4)"), `${company?.name ?? company?.ticker ?? ""}`) : null);
    if (st.layers.has("climate_risk")) {
      parts.push(el("div", { class: "lh" }, t("Risco climático", "Climate Risk")),
        ...([[0, "Baixo", "Low"], [1, "Moderado", "Moderate"], [2, "Alto", "High"], [3, "Extremo", "Extreme"]] as const).map(([s, pt, en]) => li(box(`var(--mp-sev${s})`), t(pt, en))));
    }
    if (st.layers.has("geopolitics")) parts.push(el("div", { class: "lh" }, t("Geopolítica", "Geopolitics")), li(box("var(--mp-geo)", true), t("Evento / conflito", "Event / conflict")));
    if (st.layers.has("live_vessels") || st.layers.has("live_aircraft")) {
      parts.push(el("div", { class: "lh" }, t("Tráfego ao vivo", "Live Traffic")),
        st.layers.has("live_vessels") ? li(box("var(--series-6)", true), t("Navio (AIS)", "Vessel (AIS)")) : null,
        st.layers.has("live_aircraft") ? li(box("var(--series-2)", true), t("Aeronave (ADS-B)", "Aircraft (ADS-B)")) : null);
    }
    if (parts.length === 1) parts.push(el("div", { class: "lh" }, t("Nenhuma camada ativa", "No active layer")));
    legend.classList.toggle("min", st.legendMin);
    fill(legend, ...parts);
  }

  // ------------------------------------------------------------------ inspector
  const dl = (rows: [string, string | Node | null | undefined][]) =>
    el("dl", {}, rows.filter(([, x]) => x != null && x !== "").flatMap(([k, x]) => [el("dt", {}, k), el("dd", {}, x!)]));
  const HIDDEN = new Set(["id", "name", "title", "label", "tickers", "ticker", "lat", "lon", "latitude", "longitude", "lng", "radius_km", "companies"]);
  const prettyKey = (k: string) => k.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
  const prettyVal = (x: unknown): string | null => {
    if (x == null || x === "") return null;
    if (typeof x === "number") return num(x, Math.abs(x) >= 100 ? 0 : 2);
    if (typeof x === "boolean") return x ? t("sim", "yes") : t("não", "no");
    if (Array.isArray(x)) return x.map((y) => (typeof y === "object" ? JSON.stringify(y) : String(y))).join(", ").slice(0, 300);
    if (typeof x === "object") return JSON.stringify(x).slice(0, 300);
    return String(x).slice(0, 300);
  };

  function select(id: string | null, pan: boolean) {
    st.selected = id;
    markSelected();
    const f = id ? findFeature(id) : null;
    if (!f) { insp.hidden = true; return; }
    if (pan) {
      const vs = M.featureVertices(f);
      if (vs.length > 1) map.flyToBounds(L.latLngBounds(vs).pad(0.3), { maxZoom: 7, duration: 0.7 });
      else if (vs.length) map.flyTo(vs[0], Math.max(map.getZoom(), 6), { duration: 0.7 });
    }
    const p = f.props;
    const len = f.shape === "line" ? (f.lines ?? []).reduce((s, l) => s + M.pathKm(l), 0) : 0;
    const extra = Object.entries(p).filter(([k]) => !HIDDEN.has(k)).map(([k, x]) => [prettyKey(k), prettyVal(x)] as [string, string | null]);
    const kind = M.seriesKind(f.layer);
    const acts: HTMLElement[] = [];
    if (kind) acts.push(el("button", { class: "btn sm", onclick: () => { st.seriesId = f.id; setView("CHART"); } }, t("Série histórica", "History chart")));
    for (const tk of f.tickers.slice(0, 4)) {
      acts.push(el("button", { class: "btn sm ghost", title: t("Gráfico de preço", "Price chart"), onclick: () => v.run(`${tk} CHART`) }, `${tk} CHART`),
        el("button", { class: "btn sm ghost", title: t("Cadeia de suprimentos", "Supply chain"), onclick: () => v.run(`${tk} SPLC`) }, `${tk} SPLC`));
    }
    if (f.layer === "trade_flows" || f.layer === "pipelines" || f.layer === "chokepoints") acts.push(el("button", { class: "btn sm ghost", title: t("Fluxos de commodities", "Commodity flows"), onclick: () => v.run("LINE") }, "LINE"));
    acts.push(el("button", { class: "btn sm ghost", onclick: () => { st.newsQ = f.name; setView("NEWS"); } }, t("Notícias", "News")));
    if (f.tickers.length) acts.push(el("button", { class: "btn sm ghost", onclick: () => void loadCompany(f.tickers[0]) }, t("Sobrepor empresa", "Overlay company")));
    fill(insp,
      el("div", { class: "hd" }, el("span", { title: f.name }, f.name), el("button", { title: t("Fechar", "Close"), onclick: () => select(null, false) }, "✕")),
      el("span", { class: "tag" }, lname(f.layer)),
      f.layer === "pipelines" ? el("span", { class: "tag" }, L2(M.PIPE_NAMES[M.pipelineClass(p)])) : null,
      dl([
        [t("Categoria", "Category"), M.categoryOf(f) || null],
        [t("País", "Country"), M.countryOf(f) || null],
        [t("Comprimento", "Length"), len ? fmtKm(len) : null],
        [t("Tickers", "Tickers"), f.tickers.join(", ") || null],
        ...extra.slice(0, 18),
      ]),
      el("div", { class: "acts" }, ...acts),
      p.source ? el("div", { class: "small" }, `${t("Fonte", "Source")}: ${p.source}`) : null);
    insp.hidden = false;
  }

  // ------------------------------------------------------------------ data
  async function loadLayers() {
    const keys = [...st.layers];
    const my = ++seq;
    if (!keys.length) { features = []; meta = null; loadErr = ""; repaint(); return; }
    const live = keys.some((k) => k.startsWith("live_"));
    const b = map.getBounds();
    const live_bbox = live ? [b.getSouth(), b.getWest(), b.getNorth(), b.getEast()].map((x) => Math.max(-180, Math.min(180, +x.toFixed(3)))).join(",") : undefined;
    paintBanner();
    try {
      const d = await api(`/api/maps/layers?${qs({ layers: keys.join(","), include_live: live ? "1" : undefined, live_bbox })}`, { signal: v.signal, timeoutMs: 60_000 });
      if (my !== seq) return;
      meta = d;
      loadErr = "";
      features = M.normalizeLayers(d?.layers);
      v.status({ source: String(d?.source ?? "PersonalBB geomap"), ingested: d?.ingested_at ?? null, base: t(`${features.length} elementos`, `${features.length} features`),
                 badge: d?.fixture ? "fixture" : "fresh", badgeText: d?.fixture ? "FIXTURE" : t("camadas", "layers") });
    } catch (e) {
      if ((e as any)?.name === "AbortError" || my !== seq) return;
      loadErr = (e as Error).message;
      v.status({ badge: "error", badgeText: t("erro", "error") });
    }
    repaint();
    if (st.zone) void runImpact();
  }

  async function loadCatalog() {
    try { catalog = M.parseCatalog(await api("/api/maps/catalog", { signal: v.signal })); } catch { /* defaults stay */ }
  }

  async function loadSaved() {
    try {
      const d = await api("/api/maps/saved", { signal: v.signal });
      saved = M.mergeSavedLists(saved, M.parseSavedList(d));
      saveJson(M.SAVED_KEY, saved);
    } catch { /* worker without the route: the local list stays */ }
  }

  async function loadCompany(ticker: string) {
    const tk = ticker.trim().toUpperCase();
    if (!tk) return;
    toast(t(`Carregando ${tk}…`, `Loading ${tk}…`), 1500);
    try {
      const d = await api(`/api/maps/company/${encodeURIComponent(tk)}`, { signal: v.signal, timeoutMs: 60_000 });
      company = d;
      companyFeatures = M.normalizeLayer("facilities", d?.facilities).map((f) => ({ ...f, id: `co:${f.id}`, tickers: f.tickers.length ? f.tickers : [String(d?.ticker ?? tk)] }));
      paintCompany();
      paintFeatures();
      const pts = [...companyFeatures.flatMap(M.featureVertices), ...hqPoint(), ...scPoints()];
      if (pts.length > 1) map.flyToBounds(L.latLngBounds(pts).pad(0.25), { duration: 0.8, maxZoom: 6 });
      else if (pts.length) map.flyTo(pts[0], 5, { duration: 0.8 });
      v.subtitle(`${d?.name ?? tk}`);
      repaint();
    } catch (e) {
      if ((e as any)?.name === "AbortError") return;
      toast(t(`${tk}: sem mapa da empresa (${(e as Error).message})`, `${tk}: no company map (${(e as Error).message})`), 5000);
    }
  }
  const hqPoint = (): M.LatLon[] => {
    const h = company?.hq;
    const lat = Number(h?.lat ?? h?.latitude), lon = Number(h?.lon ?? h?.lng ?? h?.longitude);
    return h && Number.isFinite(lat) && Number.isFinite(lon) ? [[lat, lon]] : [];
  };
  const scRows = (): any[] => (Array.isArray(company?.supply_chain) ? company.supply_chain : Array.isArray(company?.supply_chain?.items) ? company.supply_chain.items : []);
  const scPoints = (): M.LatLon[] => scRows().map((r) => [Number(r.lat ?? r.latitude), Number(r.lon ?? r.lng ?? r.longitude)] as M.LatLon).filter((p) => Number.isFinite(p[0]) && Number.isFinite(p[1]));

  function paintCompany() {
    companyGroup.clearLayers();
    if (!company) return;
    const hq = hqPoint()[0];
    if (hq) {
      L.marker(hq, { pane: "mp-company", icon: icon('<span class="mp-hq">★</span>', 17), keyboard: false })
        .bindTooltip(el("span", {}, `${company.name ?? company.ticker} · HQ${company.hq?.city ? ` · ${company.hq.city}` : ""}`), { direction: "top" }).addTo(companyGroup);
      for (const r of scRows()) {
        const p: M.LatLon = [Number(r.lat ?? r.latitude), Number(r.lon ?? r.lng ?? r.longitude)];
        if (!Number.isFinite(p[0]) || !Number.isFinite(p[1])) continue;
        const role = String(r.role ?? r.kind ?? "").toLowerCase();
        const cls = /supp|fornec/.test(role) ? "supplier" : /cust|client/.test(role) ? "customer" : "other";
        L.polyline(M.greatCircle(p, hq, 24), { pane: "mp-company", className: `mp-sc mp-sc-${cls}`, weight: 1.6, interactive: false }).addTo(companyGroup);
        const tk = typeof r.ticker === "string" ? r.ticker : null;
        L.circleMarker(p, { pane: "mp-company", radius: 4, className: `mp-sc mp-sc-${cls}`, fillOpacity: 0.9, weight: 1 })
          .bindTooltip(el("span", {}, `${r.name ?? tk ?? "—"}${role ? ` · ${role}` : ""}${r.value_usd ? ` · US$ ${num(Number(r.value_usd) / 1e6, 0)} mi` : ""}`), { direction: "top" })
          .on("click", () => { if (tk) v.run(`${tk} SPLC`); })
          .addTo(companyGroup);
      }
    }
  }

  // ------------------------------------------------------------------ drawing
  let mode: DrawMode = null;
  let pts: L.LatLng[] = [];
  let anchor: L.LatLng | null = null;
  let downPx: L.Point | null = null;
  let secondDown = false;
  let measurePts: L.LatLng[] = [];

  const HINTS: Record<Exclude<DrawMode, null>, [string, string]> = {
    polygon: ["Clique os vértices; duplo clique ou Enter fecha · Esc cancela", "Click vertices; double-click or Enter closes · Esc cancels"],
    circle: ["Clique o centro e arraste (ou clique de novo) para o raio · Esc cancela", "Click the centre and drag (or click again) for the radius · Esc cancels"],
    bbox: ["Arraste de um canto ao outro (ou clique os dois cantos) · Esc cancela", "Drag from corner to corner (or click both corners) · Esc cancels"],
    measure: ["Clique os pontos da rota; duplo clique ou Enter termina · Esc limpa", "Click the route's points; double-click or Enter ends · Esc clears"],
    pin: ["Clique onde fixar a nota · Esc cancela", "Click where to pin the note · Esc cancels"],
  };

  function startDraw(m: Exclude<DrawMode, null>) {
    endDraw();
    if (st.view !== "MAP") setView("MAP");
    mode = m;
    pts = []; anchor = null; downPx = null; secondDown = false;
    if (m === "measure") { measurePts = []; measureGroup.clearLayers(); }
    map.doubleClickZoom.disable();
    if (m === "circle" || m === "bbox") map.dragging.disable();
    mapBox.classList.add("drawing");
    hint.textContent = L2(HINTS[m]);
    hint.hidden = false;
    paintSub();
  }
  function endDraw() {
    mode = null;
    tempGroup.clearLayers();
    map.doubleClickZoom.enable();
    map.dragging.enable();
    mapBox.classList.remove("drawing");
    hint.hidden = true;
    paintSub();
  }

  const dedupe = (a: L.LatLng[]) => a.filter((p, i) => i === 0 || p.distanceTo(a[i - 1]) > 1);
  const toLL = (p: L.LatLng): M.LatLon => [p.lat, p.lng];

  function preview(cur: L.LatLng | null) {
    tempGroup.clearLayers();
    const o = { pane: "mp-draw", interactive: false } as const;
    if (mode === "polygon" && pts.length) {
      const line = cur ? [...pts, cur] : pts;
      if (line.length >= 3) L.polygon(line, { ...o, className: "mp-zone-temp", weight: 1.5, fillOpacity: 0.08 }).addTo(tempGroup);
      else L.polyline(line, { ...o, className: "mp-zone-temp", weight: 1.5 }).addTo(tempGroup);
      for (const p of pts) L.circleMarker(p, { ...o, radius: 3, className: "mp-zone-shape", fillOpacity: 1, weight: 1 }).addTo(tempGroup);
    } else if (mode === "circle" && anchor && cur) {
      const km = M.haversineKm(toLL(anchor), toLL(cur));
      L.circle(anchor, { ...o, radius: km * 1000, className: "mp-zone-temp", weight: 1.5, fillOpacity: 0.08 }).addTo(tempGroup);
      L.polyline([anchor, cur], { ...o, className: "mp-measure", weight: 1 }).bindTooltip(fmtKm(km), { permanent: true, className: "mp-mlabel", direction: "right" }).addTo(tempGroup);
    } else if (mode === "bbox" && anchor && cur) {
      L.rectangle(L.latLngBounds(anchor, cur), { ...o, className: "mp-zone-temp", weight: 1.5, fillOpacity: 0.08 }).addTo(tempGroup);
    } else if (mode === "measure" && measurePts.length) {
      const line = cur ? [...measurePts, cur] : measurePts;
      const km = M.pathKm(line.map(toLL));
      L.polyline(line, { ...o, className: "mp-measure", weight: 2 }).addTo(tempGroup);
      if (line.length > 1) L.circleMarker(line[line.length - 1], { ...o, radius: 2, className: "mp-measure", weight: 1 })
        .bindTooltip(fmtKm(km), { permanent: true, className: "mp-mlabel", direction: "right", offset: [6, 0] }).addTo(tempGroup);
    }
  }

  function finishPolygon() {
    const p = dedupe(pts);
    if (p.length < 3) { toast(t("O polígono precisa de 3 vértices", "A polygon needs 3 vertices")); return; }
    endDraw();
    setZone({ type: "polygon", points: p.map(toLL) });
  }
  function finishShape(cur: L.LatLng) {
    if (!anchor) return;
    const a = anchor;
    const m = mode;
    endDraw();
    if (m === "circle") {
      const km = M.haversineKm(toLL(a), toLL(cur));
      if (km < 0.5) return;
      setZone({ type: "circle", center: toLL(a), radiusKm: km });
    } else {
      const b = L.latLngBounds(a, cur);
      if (b.getNorth() - b.getSouth() < 1e-4 || b.getEast() - b.getWest() < 1e-4) return;
      setZone({ type: "bbox", bbox: [b.getSouth(), b.getWest(), b.getNorth(), b.getEast()] });
    }
  }
  function finishMeasure() {
    const line = dedupe(measurePts);
    endDraw();
    if (line.length < 2) return;
    const km = M.pathKm(line.map(toLL));
    L.polyline(line, { pane: "mp-draw", className: "mp-measure", weight: 2, interactive: false }).addTo(measureGroup);
    for (const p of line) L.circleMarker(p, { pane: "mp-draw", radius: 2.5, className: "mp-measure", weight: 1, interactive: false }).addTo(measureGroup);
    L.marker(line[line.length - 1], { pane: "mp-draw", opacity: 0, interactive: false, icon: icon("", 1) })
      .bindTooltip(fmtKm(km), { permanent: true, className: "mp-mlabel", direction: "right", offset: [8, 0] }).addTo(measureGroup);
    toast(`${t("Distância", "Distance")}: ${fmtKm(km)}`, 5000);
  }

  function askPin(at: L.LatLng) {
    endDraw();
    const input = el("input", { class: "field sm", placeholder: t("Texto da nota", "Note text"), maxlength: "120" }) as HTMLInputElement;
    const ok = () => {
      const text = input.value.trim();
      map.closePopup();
      if (!text) return;
      pins.push({ lat: +at.lat.toFixed(5), lon: +at.lng.toFixed(5), text });
      saveJson(PINS_KEY, pins);
      paintPins();
    };
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") ok(); if (e.key === "Escape") map.closePopup(); e.stopPropagation(); });
    const form = el("div", { class: "mp-pinform" }, input, el("button", { class: "btn sm", onclick: ok }, "OK"));
    L.popup({ closeButton: true, autoClose: true }).setLatLng(at).setContent(form).openOn(map);
    setTimeout(() => input.focus(), 50);
  }

  function paintPins() {
    pinGroup.clearLayers();
    pins.forEach((p, i) => {
      const del = el("button", { class: "btn sm ghost", onclick: () => { pins.splice(i, 1); saveJson(PINS_KEY, pins); map.closePopup(); paintPins(); paintDrawer(); } }, t("Apagar nota", "Delete note"));
      L.marker([p.lat, p.lon], { pane: "mp-draw", icon: icon('<span class="mp-pin"></span>', 16), keyboard: false })
        .bindTooltip(esc(p.text), { permanent: true, direction: "right", className: "mp-pinlabel", offset: [8, 0] })
        .bindPopup(el("div", {}, el("div", {}, p.text), el("div", { class: "muted" }, `${num(p.lat, 3)}, ${num(p.lon, 3)}`), del))
        .addTo(pinGroup);
    });
    if (!drawer.hidden) paintDrawer();
  }

  map.on("click", (e: L.LeafletMouseEvent) => {
    if (mode === "polygon") { pts.push(e.latlng); preview(e.latlng); }
    else if (mode === "measure") { measurePts.push(e.latlng); preview(e.latlng); }
    else if (mode === "pin") askPin(e.latlng);
    else if (!mode && st.selected) select(null, false);
  });
  map.on("dblclick", (e: L.LeafletMouseEvent) => {
    if (mode === "polygon") { L.DomEvent.stop(e as any); finishPolygon(); }
    else if (mode === "measure") { L.DomEvent.stop(e as any); finishMeasure(); }
  });
  map.on("mousedown", (e: L.LeafletMouseEvent) => {
    if (mode !== "circle" && mode !== "bbox") return;
    if (!anchor) { anchor = e.latlng; downPx = e.containerPoint; } else secondDown = true;
  });
  map.on("mouseup", (e: L.LeafletMouseEvent) => {
    if ((mode !== "circle" && mode !== "bbox") || !anchor) return;
    const far = downPx ? e.containerPoint.distanceTo(downPx) > 8 : false;
    if (far || secondDown) finishShape(e.latlng);
  });
  map.on("mousemove", (e: L.LeafletMouseEvent) => { if (mode) preview(e.latlng); });

  const onKey = (e: KeyboardEvent) => {
    if (!root.isConnected || (!v.body.closest(".panel.active") && !root.contains(document.activeElement))) return;
    if (e.key === "Escape") {
      if (!sugg.hidden) { sugg.hidden = true; return; }
      if (!modal.hidden) { closeModal(); e.preventDefault(); return; }
      if (mode === "measure") { measurePts = []; measureGroup.clearLayers(); }
      if (mode) { endDraw(); e.preventDefault(); return; }
      if (!insp.hidden) { select(null, false); e.preventDefault(); }
    } else if (e.key === "Enter" && mode && document.activeElement?.tagName !== "INPUT") {
      if (mode === "polygon") { finishPolygon(); e.preventDefault(); }
      else if (mode === "measure") { finishMeasure(); e.preventDefault(); }
    }
  };
  window.addEventListener("keydown", onKey);
  v.onDispose(() => window.removeEventListener("keydown", onKey));

  function clearDrawings() {
    endDraw();
    st.zone = null;
    st.impact = null;
    zoneGroup.clearLayers();
    measureGroup.clearLayers();
    measurePts = [];
    impactCard.hidden = true;
    pins = [];
    saveJson(PINS_KEY, pins);
    paintPins();
    repaint();
  }

  // ------------------------------------------------------------------ zone and impact
  function paintZone() {
    zoneGroup.clearLayers();
    if (!st.zone) return;
    const z = st.zone;
    const o = { pane: "mp-draw", className: "mp-zone-shape", weight: 2, fillOpacity: 0.06, interactive: false } as const;
    if (z.type === "circle") L.circle(z.center, { ...o, radius: z.radiusKm * 1000 }).addTo(zoneGroup);
    else if (z.type === "bbox") L.rectangle([[z.bbox[0], z.bbox[1]], [z.bbox[2], z.bbox[3]]], o).addTo(zoneGroup);
    else L.polygon(z.points, o).addTo(zoneGroup);
  }

  function setZone(z: M.Zone) {
    st.zone = z;
    st.zoneScope = true;
    paintZone();
    void runImpact();
    paintSub();
  }

  let impactSeq = 0;
  async function runImpact() {
    const z = st.zone;
    if (!z) return;
    const my = ++impactSeq;
    const hits = M.filterFeaturesByGeometry(visible(), z);
    st.impact = M.localImpact(z, hits);
    paintImpact();
    paintSub();
    if (st.view !== "MAP") paintView();
    if (!st.layers.size || companyFeatures.length || Object.values(st.filters).some(Boolean)) return;
    try {
      const d = await post("/api/maps/spatial", { geometry: M.zoneToGeoJson(z), layers: [...st.layers] }, {}, { signal: v.signal, timeoutMs: 45_000 });
      if (my !== impactSeq || st.zone !== z) return;
      st.impact = M.mergeImpact(st.impact, d);
      paintImpact();
      paintSub();
    } catch { /* the local reading stays, marked as local */ }
  }

  function paintImpact() {
    const im = st.impact;
    if (!im || !st.zone) { impactCard.hidden = true; return; }
    const by = Object.entries(im.by_layer) as [LayerKey, number][];
    const max = Math.max(1, ...by.map(([, n]) => n));
    const rCls = im.risk_score >= 75 ? "r3" : im.risk_score >= 50 ? "r2" : im.risk_score >= 25 ? "r1" : "";
    fill(impactCard,
      el("div", { class: "hd" }, el("span", {}, t("Impacto e proximidade", "Impact & Proximity")),
        el("button", { title: t("Fechar (a zona fica)", "Close (the zone stays)"), onclick: () => { impactCard.hidden = true; } }, "✕")),
      el("div", { class: "mp-kpis" },
        el("div", {}, el("b", {}, fmtNum(im.area_km2)), el("span", {}, "km²")),
        el("div", {}, el("b", {}, fmtNum(im.total_hits)), el("span", {}, t("elementos", "hits"))),
        el("div", {}, el("b", {}, fmtNum(im.risk_score)), el("span", {}, t("risco 0–100", "risk 0–100")))),
      el("div", { class: `mp-risk ${rCls}`, title: t("Nota de risco", "Risk score") }, el("i", { style: { width: `${Math.max(0, Math.min(100, im.risk_score))}%` } })),
      by.length ? el("div", { class: "mp-bars" }, ...by.sort((a, b) => b[1] - a[1]).map(([k, n]) =>
        el("div", { class: "br" }, el("span", {}, lname(k)), el("span", {}, el("i", { style: { width: `${(n / max) * 100}%`, background: LAYER_SW[k] } })), el("b", {}, String(n))))) : null,
      im.exposed_tickers.length ? el("div", { class: "small" }, t("Tickers expostos (clique: SPLC)", "Exposed tickers (click: SPLC)")) : null,
      im.exposed_tickers.length ? el("div", { class: "mp-chips" }, ...im.exposed_tickers.slice(0, 30).map((tk) =>
        el("button", { title: `${tk} SPLC`, onclick: () => v.run(`${tk} SPLC`) }, tk))) : null,
      el("div", { class: "small" }, t(im.summary_pt ?? "", im.summary_en ?? ""), im.local ? el("span", {}, t(" · cálculo local", " · local estimate")) : null),
      el("div", { class: "acts" },
        el("button", { class: `btn sm${st.zoneScope ? "" : " ghost"}`, onclick: () => { st.zoneScope = !st.zoneScope; paintImpact(); paintSub(); } },
          st.zoneScope ? t("✓ Tabela/Notícias na zona", "✓ Table/News scoped") : t("Restringir Tabela/Notícias", "Scope Table/News")),
        el("button", { class: "btn sm ghost", onclick: () => setView("TABLE") }, t("Ver tabela", "Open table")),
        el("button", { class: "btn sm ghost", onclick: () => { const b = M.zoneBBox(st.zone!); fitBox(b, true); } }, t("Enquadrar", "Zoom to")),
        el("button", { class: "btn sm ghost", onclick: () => clearZone() }, t("Limpar zona", "Clear zone"))));
    impactCard.hidden = false;
  }

  function clearZone() {
    st.zone = null;
    st.impact = null;
    impactSeq++;
    zoneGroup.clearLayers();
    impactCard.hidden = true;
    paintSub();
    if (st.view !== "MAP") paintView();
  }

  // ------------------------------------------------------------------ search
  const qInput = el("input", { class: "field sm mp-q", type: "search", spellcheck: "false", autocomplete: "off",
                               placeholder: t("Buscar país, porto, duto, estreito ou ticker…", "Search country, port, pipeline, chokepoint or ticker…") }) as HTMLInputElement;
  const sugg = el("div", { class: "mp-sugg", role: "listbox" });
  sugg.hidden = true;
  document.body.append(sugg);
  let suggestions: M.Suggestion[] = [];
  let suggOn = 0;
  const KIND: Record<M.Suggestion["kind"], [string, string]> = { feature: ["camada", "layer"], place: ["lugar", "place"], region: ["região", "region"], ticker: ["empresa", "company"] };

  function paintSugg() {
    if (!suggestions.length || document.activeElement !== qInput) { sugg.hidden = true; return; }
    const r = qInput.getBoundingClientRect();
    Object.assign(sugg.style, { left: `${r.left}px`, top: `${r.bottom + 2}px`, width: `${Math.max(300, r.width)}px` });
    fill(sugg, ...suggestions.map((s, i) => el("button", { type: "button", class: i === suggOn ? "on" : "", role: "option",
      onmousedown: (e: Event) => { e.preventDefault(); pick(s); } },
      el("span", { class: "k" }, L2(KIND[s.kind])), el("span", {}, s.kind === "ticker" ? t(`Carregar ${s.label} (instalações e cadeia)`, `Load ${s.label} (facilities & supply chain)`) : s.label),
      el("span", { class: "d" }, s.kind === "feature" && M.isLayerKey(s.detail) ? lname(s.detail) : s.kind === "region" ? "" : s.detail))));
    sugg.hidden = false;
  }
  function pick(s: M.Suggestion) {
    sugg.hidden = true;
    qInput.value = s.kind === "ticker" ? s.label : s.label;
    if (s.kind === "region" && s.region) { st.region = s.region; fitBox(M.REGIONS[s.region].bbox, true); paintSub(); }
    else if (s.kind === "place" && s.place) {
      if (s.place.bbox) fitBox(s.place.bbox, true);
      else if (s.place.point) map.flyTo(s.place.point, 6, { duration: 0.8 });
    } else if (s.kind === "feature" && s.featureId) { if (st.view !== "MAP") setView("MAP"); select(s.featureId, true); }
    else if (s.kind === "ticker" && s.ticker) void loadCompany(s.ticker);
  }
  qInput.addEventListener("input", () => {
    suggestions = M.suggest(qInput.value, [...features, ...companyFeatures], catalog.places, 10);
    suggOn = 0;
    paintSugg();
  });
  qInput.addEventListener("focus", () => { if (qInput.value) { suggestions = M.suggest(qInput.value, [...features, ...companyFeatures], catalog.places, 10); paintSugg(); } });
  qInput.addEventListener("blur", () => setTimeout(() => { sugg.hidden = true; }, 120));
  qInput.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      if (!suggestions.length) return;
      suggOn = (suggOn + (e.key === "ArrowDown" ? 1 : -1) + suggestions.length) % suggestions.length;
      paintSugg();
      e.preventDefault();
    } else if (e.key === "Enter") {
      e.preventDefault();
      e.stopPropagation();
      const q = qInput.value.trim();
      if (!q) return;
      if (suggestions[suggOn]) pick(suggestions[suggOn]);
      else if (M.tickerLike(q)) void loadCompany(q);
      else void serverSearch(q);
    } else if (e.key === "Escape") { sugg.hidden = true; }
    e.stopPropagation(); // the panel's command line keys stay out of the search box
  });

  async function serverSearch(q: string) {
    try {
      const d = await api(`/api/maps/layers?${qs({ layers: M.LAYER_KEYS.filter((k) => !k.startsWith("live_")).join(","), q })}`, { signal: v.signal, timeoutMs: 45_000 });
      const found = M.normalizeLayers(d?.layers);
      if (!found.length) { toast(t(`Nada encontrado para "${q}"`, `Nothing found for "${q}"`)); return; }
      const f = found[0];
      for (const x of found) if (!features.some((y) => y.id === x.id)) features.push(x);
      st.layers.add(f.layer);
      savePrefs();
      repaint();
      select(f.id, true);
    } catch (e) {
      if ((e as any)?.name !== "AbortError") toast((e as Error).message);
    }
  }

  // ------------------------------------------------------------------ header
  const tabsHost = el("span", {});
  const subRight = el("span", { class: "mp-tool" });
  const pillsHost = el("span", { class: "mp-pills" });
  const zoneHost = el("span", {});

  const drawItems = (): MenuItem[] => [
    { label: t("Polígono", "Polygon"), checked: mode === "polygon", run: () => startDraw("polygon") },
    { label: t("Círculo / raio", "Circle / Radius"), checked: mode === "circle", run: () => startDraw("circle") },
    { label: t("Retângulo", "Bounding Box"), checked: mode === "bbox", run: () => startDraw("bbox") },
    { label: t("Medir distância", "Measure Distance"), checked: mode === "measure", sep: true, run: () => startDraw("measure") },
    { label: t("Fixar nota", "Pin Note"), checked: mode === "pin", run: () => startDraw("pin") },
    { label: t("Limpar desenhos", "Clear Drawings"), sep: true, disabled: !st.zone && !pins.length && !measureGroup.getLayers().length, run: () => clearDrawings() },
  ];

  const regionItems = (): MenuItem[] => [
    ...M.REGION_KEYS.map((k, i) => ({ label: L2(M.REGIONS[k].label), checked: st.region === k, head: i ? undefined : t("REGIÕES", "REGIONS"),
                                      run: () => { st.region = k; fitBox(M.REGIONS[k].bbox, true); paintSub(); } })),
    ...catalog.places.filter((p) => p.kind === "region" && p.bbox).slice(0, 20).map((p, i) => ({ label: p.name, sep: i === 0, run: () => fitBox(p.bbox!, true) })),
  ];

  const actionItems = (): MenuItem[] => [
    { label: t("Salvar mapa personalizado…", "Save Custom Map…"), run: () => openSaveDialog() },
    { label: t("Exportar apresentação (.pptx)", "Export Presentation (.pptx)"), sep: true, run: () => void exportDeck() },
    { label: t("Adicionar slide do mapa ao deck", "Add Map Slide to Deck"), run: () => void addSlide() },
    { label: t("Salvar PNG", "Save PNG"), run: () => void savePng() },
    { label: t("Exportar GeoJSON", "Export GeoJSON"), sep: true, run: () => exportGeoJson() },
    { label: t("Exportar tabela CSV", "Export Table CSV"), run: () => downloadCsv(exportData(), [`MAPS · ${dateTime(new Date().toISOString())}`]) },
    { label: t("Exportar tabela XLSX", "Export Table XLSX"), run: () => void exportXlsx() },
    ...regionItems().map((x, i) => ({ ...x, sep: i === 0 ? true : x.sep, head: i === 0 ? t("PREDEFINIÇÕES DE REGIÃO", "REGION PRESETS") : undefined })),
    { label: t("Restaurar vista", "Reset View"), sep: true, run: () => resetView() },
  ];

  function paintSub() {
    fill(tabsHost, tabsRow(M.VIEWS.map((k, i) => ({ label: L2(VIEW_NAMES[k]), on: st.view === k, n: i + 1, run: () => setView(k) }))));
    fill(pillsHost, ...M.REGION_KEYS.map((k) => el("button", { type: "button", class: `mp-pill${st.region === k ? " on" : ""}`,
      onclick: () => { st.region = k; fitBox(M.REGIONS[k].bbox, true); paintSub(); if (st.view === "NEWS") paintView(); } }, L2(M.REGIONS[k].label))));
    fill(zoneHost, st.zone ? el("span", { class: "mp-zbadge", title: st.zoneScope ? t("Tabela e Notícias restritas à zona", "Table and News scoped to the zone") : "" },
      `${t("Zona", "Zone")}: ${st.impact?.total_hits ?? 0} ${t("elementos", "hits")}${st.zoneScope ? " ◉" : ""}`,
      el("button", { type: "button", onclick: () => { if (st.impact) paintImpact(); } }, t("ver", "view")),
      el("button", { type: "button", onclick: () => clearZone() }, t("limpar", "clear"))) : null);
    fill(subRight,
      actBtn(null, `▲ ${t("Desenhar", "Draw")}`, (a) => openMenu(a, drawItems(), { plain: true, cls: "fa-menu" }), { arrow: true, title: mode ? L2(HINTS[mode]) : undefined }),
      el("button", { type: "button", class: `btn sm ghost${st.drawer ? " on" : ""}`, title: t("Conteúdo do mapa", "Map content"),
                     onclick: () => { st.drawer = !st.drawer; drawer.hidden = !st.drawer; savePrefs(); if (st.drawer) paintDrawer(); paintSub(); setTimeout(() => map.invalidateSize(), 0); } },
        `${st.drawer ? "»" : "«"} ${t("Conteúdo do mapa", "Map Content")}`));
  }

  v.tool.replaceChildren(head(
    redBar({ box: el("span", { class: "mp-search" }, qInput), acts: [
      actBtn(95, t("Catálogo de dados", "Browse Datasets"), () => openBrowser()),
      menuAct(96, t("Ações", "Actions"), actionItems),
    ], right: [t("Mapa personalizado", "Custom Map")] }),
    el("div", { class: "fa-line mp-sub" }, tabsHost, pillsHost, zoneHost, el("span", { class: "tb-spacer" }), subRight)));

  numberKeys(v, (n) => {
    if (n >= 1 && n <= M.VIEWS.length) { setView(M.VIEWS[n - 1]); return true; }
    const b = n === 95 || n === 96 ? v.tool.querySelector<HTMLElement>(`.fa-bar [data-n="${n}"]`) : null;
    if (!b) return false;
    setTimeout(() => b.click());
    return true;
  });

  // ------------------------------------------------------------------ drawer
  const countOf = (k: LayerKey) => features.filter((f) => f.layer === k).length;
  function paintDrawer() {
    if (drawer.hidden) return;
    const layerRows = M.LAYER_KEYS.map((k) => {
      const on = st.layers.has(k);
      const cb = el("input", { type: "checkbox", checked: on, onchange: () => toggleLayer(k) });
      const range = on ? el("input", { type: "range", min: "10", max: "100", step: "5", value: String(Math.round((st.opacity[k] ?? 1) * 100)), title: t("Opacidade", "Opacity"),
        oninput: (e: Event) => { st.opacity[k] = Number((e.target as HTMLInputElement).value) / 100; applyOpacity(); },
        onchange: () => savePrefs() }) : null;
      return el("div", { class: "mp-lyr" }, el("label", {}, cb, el("span", {}, el("i", { class: "sw", style: { background: LAYER_SW[k] } }), lname(k))),
        el("span", { class: "n" }, on && meta ? String(countOf(k)) : ""), range);
    });
    const pickF = (key: keyof M.FeatureFilter, layers: LayerKey[], label: string) => {
      if (!layers.some((l) => st.layers.has(l))) return null;
      const cats = M.categoriesIn(features, layers);
      const cur = st.filters[key];
      return [el("span", {}, label), pickField(cur ?? t("Todos", "All"), () => [
        { label: t("Todos", "All"), checked: !cur, run: () => { delete st.filters[key]; afterFilter(); } },
        ...cats.map((c, i) => ({ label: c, checked: cur === c, sep: i === 0, run: () => { st.filters[key] = c; afterFilter(); } })),
      ])];
    };
    const filters = [pickF("commodity", ["pipelines", "trade_flows"], t("Commodity", "Commodity")), pickF("hazard", ["climate_risk"], t("Risco", "Hazard")),
                     pickF("facility", ["facilities"], t("Instalação", "Facility"))].filter(Boolean).flat() as HTMLElement[];
    const co = company ? el("div", { class: "mp-co" },
      el("div", { class: "nm" }, `${company.name ?? company.ticker}`),
      el("div", { class: "muted" }, [company.ticker, company.hq?.city, company.hq?.country].filter(Boolean).join(" · ")),
      el("div", { class: "muted" }, t(`${companyFeatures.length} instalações · ${scRows().length} elos na cadeia`, `${companyFeatures.length} facilities · ${scRows().length} supply-chain links`)),
      Array.isArray(company.notes) && company.notes.length ? el("div", { class: "muted" }, company.notes.map((x: any) => (Array.isArray(x) ? t(x[0], x[1] ?? x[0]) : String(x))).join(" · ")) : null,
      el("div", { class: "acts", style: { display: "flex", gap: "4px", marginTop: "4px", flexWrap: "wrap" } },
        el("button", { class: "btn sm", onclick: () => v.run(`${company.ticker} SPLC`) }, "SPLC"),
        el("button", { class: "btn sm", onclick: () => v.run(`${company.ticker} CHART`) }, "CHART"),
        el("button", { class: "btn sm ghost", onclick: () => { st.newsQ = ""; setView("NEWS"); } }, t("Notícias", "News")),
        el("button", { class: "btn sm ghost", onclick: () => { company = null; companyFeatures = []; companyGroup.clearLayers(); v.subtitle(""); repaint(); } }, t("Remover", "Remove")))) : null;
    fill(drawer,
      el("div", { class: "sect" }, t("Camadas", "Layers")), ...layerRows,
      filters.length ? el("div", { class: "sect" }, t("Filtros", "Filters")) : null,
      filters.length ? el("div", { class: "mp-flt" }, ...filters) : null,
      co ? el("div", { class: "sect" }, t("Empresa", "Company")) : null, co,
      el("div", { class: "sect" }, t(`Mapas salvos (${saved.length})`, `Saved maps (${saved.length})`)),
      ...(saved.length ? saved.map((r) => el("div", { class: "mp-item" },
        el("button", { class: "lnk grow", title: r.cmd, onclick: () => applySaved(r) }, r.name),
        el("span", { class: "muted" }, r.saved_at ? dateTime(r.saved_at) : ""),
        el("button", { title: t("Apagar", "Delete"), onclick: () => void deleteSaved(r) }, "✕")))
        : [el("div", { class: "empty-s" }, t("Nenhum ainda — Ações → Salvar mapa personalizado.", "None yet — Actions → Save Custom Map."))]),
      pins.length ? el("div", { class: "sect" }, t(`Notas fixadas (${pins.length})`, `Pinned notes (${pins.length})`)) : null,
      ...pins.map((p) => el("div", { class: "mp-item" }, el("button", { class: "lnk grow", onclick: () => map.flyTo([p.lat, p.lon], Math.max(map.getZoom(), 6)) }, p.text))),
      Array.isArray(meta?.notes) && meta.notes.length ? el("div", { class: "sect" }, t("Notas das fontes", "Source notes")) : null,
      ...(Array.isArray(meta?.notes) ? meta.notes : []).map((x: any) => el("div", { class: "empty-s" }, Array.isArray(x) ? t(x[0], x[1] ?? x[0]) : String(x))));
  }
  function afterFilter() { savePrefs(); repaint(); if (st.zone) void runImpact(); }
  function toggleLayer(k: LayerKey, on = !st.layers.has(k)) {
    if (on) st.layers.add(k); else st.layers.delete(k);
    savePrefs();
    void loadLayers();
  }

  // ------------------------------------------------------------------ dataset browser and dialogs
  let catOn = 0;
  function closeModal() { modal.hidden = true; modal.replaceChildren(); }
  function dialog(title: string, body: Node, foot: Node[] = [], small = false) {
    fill(modal, el("div", { class: `mp-dlg${small ? " sm" : ""}`, role: "dialog", "aria-label": title, onclick: (e: Event) => e.stopPropagation() },
      el("div", { class: "dh" }, el("span", {}, title), el("button", { title: t("Fechar", "Close"), onclick: () => closeModal() }, "✕")),
      el("div", { class: "db" }, body), foot.length ? el("div", { class: "df" }, ...foot) : null));
    modal.onclick = () => closeModal();
    modal.hidden = false;
  }

  function openBrowser() {
    const pending = new Set(st.layers);
    const body = el("div", {});
    const paint = () => {
      const cats = catalog.categories;
      const cat = cats[Math.min(catOn, cats.length - 1)];
      fill(body,
        el("div", { class: "mp-presets" }, el("span", { class: "muted", style: { alignSelf: "center", marginRight: "4px" } }, t("Predefinições:", "Presets:")),
          ...Object.values(M.PRESETS).map((p) => el("button", { type: "button", title: p.layers.map(lname).join(", "),
            onclick: () => { pending.clear(); p.layers.forEach((x) => pending.add(x)); apply(); } }, L2(p.label)))),
        el("div", { class: "mp-browse" },
          el("div", { class: "mp-cats" }, ...cats.map((c, i) => el("button", { type: "button", class: i === catOn ? "on" : "", onclick: () => { catOn = i; paint(); } },
            el("span", {}, L2(c.label)), el("span", { class: "n" }, `${c.layers.filter((l) => pending.has(l.key)).length}/${c.layers.length}`)))),
          el("div", { class: "mp-sets" }, ...(cat?.layers ?? []).map((l) => {
            const n = l.count ?? (meta ? countOf(l.key) || null : null);
            const desc = l.description ? (Array.isArray(l.description) ? L2(l.description) : l.description) : "";
            return el("div", { class: "mp-set" },
              el("label", {}, el("input", { type: "checkbox", checked: pending.has(l.key), onchange: (e: Event) => { if ((e.target as HTMLInputElement).checked) pending.add(l.key); else pending.delete(l.key); paint(); } }),
                el("span", { class: "nm" }, L2(l.label))),
              el("span", { class: "n" }, n != null ? fmtNum(n) : ""),
              desc ? el("span", { class: "ds" }, desc) : null,
              el("span", { class: "src" }, `${t("Fonte", "Source")}: ${l.source ?? meta?.source ?? "PersonalBB geomap"}`));
          }))));
    };
    const apply = () => {
      st.layers = new Set([...pending].filter(M.isLayerKey));
      savePrefs();
      closeModal();
      void loadLayers();
    };
    paint();
    dialog(t("Catálogo de dados", "Browse Datasets"), body, [
      el("button", { class: "btn sm ghost", onclick: () => { pending.clear(); paint(); } }, t("Limpar", "Clear all")),
      el("button", { class: "btn sm ghost", onclick: () => closeModal() }, t("Cancelar", "Cancel")),
      el("button", { class: "btn sm", onclick: apply }, t("Aplicar", "Apply")),
    ]);
  }

  // ------------------------------------------------------------------ saved maps
  function currentRec(name: string, id?: string): M.SavedMapRec {
    const c = map.getCenter();
    return M.makeSavedMap({ id, name, center: [c.lat, c.lng], zoom: map.getZoom(), region: st.region, view: st.view, layers: [...st.layers], opacity: { ...st.opacity },
                            filters: { ...st.filters }, zone: st.zone, pins: pins.map((p) => ({ ...p })), ticker: company?.ticker ?? null }, new Date(), saved.map((r) => r.id));
  }

  function openSaveDialog() {
    const input = el("input", { class: "field sm", placeholder: t("Nome do mapa", "Map name"), maxlength: "80",
                                value: company?.name ? `${company.name} — ${L2(M.REGIONS[st.region].label)}` : `${L2(M.REGIONS[st.region].label)} · ${[...st.layers].map(lname).slice(0, 2).join(", ")}` }) as HTMLInputElement;
    const existing = () => saved.find((r) => r.name.toLowerCase() === input.value.trim().toLowerCase());
    const ok = async () => {
      const name = input.value.trim();
      if (!name) return;
      const rec = currentRec(name, existing()?.id);
      saved = M.upsertSaved(saved, rec);
      saveJson(M.SAVED_KEY, saved);
      closeModal();
      paintDrawer();
      try {
        const d = await post("/api/maps/saved", rec, {}, { signal: v.signal });
        const list = M.parseSavedList(d);
        if (list.length) { saved = M.mergeSavedLists(saved, list); saveJson(M.SAVED_KEY, saved); paintDrawer(); }
        toast(t(`Mapa salvo: ${rec.name} (${rec.cmd})`, `Map saved: ${rec.name} (${rec.cmd})`), 4000);
      } catch {
        toast(t(`Mapa salvo neste computador: ${rec.name} (o worker não respondeu)`, `Map saved on this computer: ${rec.name} (the worker did not answer)`), 5000);
      }
    };
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") void ok(); e.stopPropagation(); });
    dialog(t("Salvar mapa personalizado", "Save Custom Map"),
      el("div", { class: "row" }, el("span", { class: "muted" }, t("Camadas, filtros, zona, notas e enquadramento são guardados; G <GO> também lista o mapa.",
                                                                   "Layers, filters, zone, notes and view are kept; G <GO> lists the map too.")), input),
      [el("button", { class: "btn sm ghost", onclick: () => closeModal() }, t("Cancelar", "Cancel")), el("button", { class: "btn sm", onclick: () => void ok() }, t("Salvar", "Save"))], true);
    setTimeout(() => { input.focus(); input.select(); }, 30);
  }

  async function deleteSaved(r: M.SavedMapRec) {
    try {
      await post("/api/maps/saved", { action: "delete", id: r.id }, {}, { signal: v.signal });
    } catch (e) {
      if ((e as any)?.name !== "AbortError") toast(t(`Não foi possível excluir: ${(e as Error).message}`, `Could not delete: ${(e as Error).message}`), 4000);
      return;
    }
    saved = saved.filter((x) => x.id !== r.id);
    saveJson(M.SAVED_KEY, saved);
    paintDrawer();
  }

  function applySaved(r: M.SavedMapRec) {
    st.layers = new Set(r.layers);
    st.opacity = { ...r.opacity };
    st.filters = { ...r.filters };
    if (r.region) st.region = r.region;
    pins = r.pins.map((p) => ({ ...p }));
    saveJson(PINS_KEY, pins);
    applyOpacity();
    savePrefs();
    map.setView(r.center, r.zoom);
    paintPins();
    if (r.zone) setZone(r.zone); else clearZone();
    if (r.ticker && r.ticker !== company?.ticker) void loadCompany(r.ticker);
    setView(r.view);
    void loadLayers();
    toast(t(`Mapa aberto: ${r.name}`, `Map opened: ${r.name}`));
  }

  function resetView() {
    endDraw();
    st.region = "GLOBAL";
    st.layers = new Set(M.DEFAULT_LAYERS);
    st.opacity = {};
    st.filters = {};
    applyOpacity();
    clearZone();
    select(null, false);
    company = null;
    companyFeatures = [];
    companyGroup.clearLayers();
    companyFacGroup.clearLayers();
    v.subtitle("");
    savePrefs();
    fitBox(M.REGIONS.GLOBAL.bbox, true);
    setView("MAP");
    void loadLayers();
  }

  // ------------------------------------------------------------------ exports
  const tableCols: Col<M.FeatureRow>[] = [
    { key: "layer", label: t("Camada", "Layer"), fmt: (x) => lname(x) },
    { key: "name", label: t("Nome", "Name") },
    { key: "category", label: t("Categoria", "Category") },
    { key: "country", label: t("País", "Country") },
    { key: "status", label: t("Situação / risco", "Status / risk") },
    { key: "value", label: t("Valor", "Value"), num: true, fmt: (x, r) => (x == null ? "—" : `${num(x, Math.abs(x) >= 100 ? 0 : 2)}${r.unit ? ` ${r.unit}` : ""}`) },
    { key: "length_km", label: "km", num: true, fmt: (x) => fmtNum(x) },
    { key: "tickers", label: "Tickers" },
    { key: "lat", label: "Lat", num: true, fmt: (x) => fmtNum(x, 3) },
    { key: "lon", label: "Lon", num: true, fmt: (x) => fmtNum(x, 3) },
  ];
  const currentRows = () => M.searchRows(M.featureRows(scoped()), st.tableQ);
  const exportData = (): ExportData => {
    const rows = currentRows();
    const d = tableExport(`MAPS ${st.zone && st.zoneScope ? "zone" : st.region}`, rows, tableCols);
    return { ...d, rows: d.rows.map((r, i) => r.map((c, j) => (j === 0 ? lname(rows[i].layer) : c))) };
  };
  v.setExport(exportData);

  async function exportXlsx() {
    const d = exportData();
    const { workbook } = await import("../shell/xlsx");
    const bytes = workbook([{ name: "MAPS", meta: [`MAPS · ${dateTime(new Date().toISOString())}`, String(meta?.source ?? "")], header: d.header, rows: d.rows }]);
    download(new Blob([bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) as ArrayBuffer], { type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" }),
             `MAPS-${fileStamp()}.xlsx`);
  }

  function exportGeoJson() {
    const gj = M.toGeoJson(scoped(), { zone: st.zone, pins });
    download(new Blob([JSON.stringify(gj)], { type: "application/geo+json" }), `MAPS-${fileStamp()}.geojson`);
    toast(t(`GeoJSON: ${gj.features.length} elementos`, `GeoJSON: ${gj.features.length} features`));
  }

  const panelRoot = () => (v.body.closest(".panel") as HTMLElement | null) ?? root;
  async function savePng() {
    const { savePanelPng } = await import("../panelimage");
    await savePanelPng(panelRoot(), v.ctx);
  }

  function slideOf(): SlideCaptureInput {
    const im = st.impact;
    const d = exportData();
    const annotations = [
      im ? t(im.summary_pt ?? "", im.summary_en ?? "") : "",
      ...pins.map((p) => (p.text ? `Pin: ${p.text}` : "")),
    ].filter(Boolean);
    return {
      root: stage,
      title: company?.name ? `${company.name} — ${t("mapa global", "global map")}` : `${t("Perspectivas globais", "Global Perspectives")} · ${L2(M.REGIONS[st.region].label)}`,
      subtitle: [...st.layers].map(lname).join(" · "),
      badge: "MAPS",
      source: [meta?.source ? String(meta.source) : "", "Map © OpenStreetMap contributors"].filter(Boolean).join(" · "),
      annotations,
      table: {
        headers: d.header.map(String),
        rows: d.rows.slice(0, 20).map((r) => r.map((c) => (c == null ? "" : String(c)))),
      },
    };
  }
  async function exportDeck() {
    try {
      const { openPresentationExport } = await import("./present");
      await openPresentationExport(v, slideOf());
    } catch (e) { toast((e as Error).message, 5000); }
  }
  async function addSlide() {
    try {
      const { addSlideToDeck } = await import("./present");
      const n = await addSlideToDeck(slideOf());
      toast(t(`Slide do mapa adicionado ao deck (${n})`, `Map slide added to the deck (${n})`));
    } catch (e) { toast((e as Error).message, 5000); }
  }

  // ------------------------------------------------------------------ views
  function setView(k: M.MapsView) {
    if (k !== "MAP" && mode) endDraw();
    st.view = k;
    paintSub();
    paintView();
  }

  function paintView() {
    dropChart();
    if (st.view === "MAP") {
      viewPane.hidden = true;
      viewPane.replaceChildren();
      legend.hidden = false;
      setTimeout(() => map.invalidateSize(), 0);
      return;
    }
    viewPane.hidden = false;
    if (st.view === "TABLE") paintTable();
    else if (st.view === "CHART") void paintChart();
    else void paintNews();
  }

  const scopeChip = () => (st.zone ? el("button", { class: `btn sm${st.zoneScope ? "" : " ghost"}`, onclick: () => { st.zoneScope = !st.zoneScope; paintSub(); paintView(); } },
    st.zoneScope ? t("◉ Só a zona", "◉ Zone only") : t("○ Só a zona", "○ Zone only")) : null);

  function paintTable() {
    const q = el("input", { class: "field sm", type: "search", placeholder: t("Filtrar a tabela…", "Filter the table…"), value: st.tableQ, style: { width: "220px" } }) as HTMLInputElement;
    const count = el("span", { class: "count" });
    const bodyEl = el("div", { class: "mp-vbody" });
    const draw = () => {
      const rows = currentRows();
      count.textContent = t(`${rows.length} linhas`, `${rows.length} rows`);
      fill(bodyEl, rows.length ? table(rows, tableCols, { sortable: true, kit: false, onRow: (r) => { setView("MAP"); select(r.id, true); } })
        : el("div", { class: "empty" }, st.layers.size ? t("Nenhum elemento com estes filtros.", "No feature with these filters.") : t("Nenhuma camada ativa: Browse Datasets.", "No active layer: Browse Datasets.")));
    };
    let deb = 0;
    q.addEventListener("input", () => { clearTimeout(deb); deb = window.setTimeout(() => { st.tableQ = q.value; draw(); }, 150); });
    q.addEventListener("keydown", (e) => e.stopPropagation());
    fill(viewPane, el("div", { class: "mp-vbar" }, q, count, scopeChip(), el("span", { class: "tb-spacer" }),
      el("button", { class: "btn sm ghost", onclick: () => downloadCsv(exportData(), [`MAPS · ${dateTime(new Date().toISOString())}`]) }, "CSV"),
      el("button", { class: "btn sm ghost", onclick: () => void exportXlsx() }, "XLSX"),
      el("button", { class: "btn sm ghost", onclick: () => exportGeoJson() }, "GeoJSON")), bodyEl);
    draw();
  }

  async function paintChart() {
    const chartable = [...features, ...companyFeatures].filter((f) => M.seriesKind(f.layer) && st.layers.has(f.layer));
    if (!st.seriesId || !chartable.some((f) => f.id === st.seriesId)) st.seriesId = chartable.find((f) => f.layer === "chokepoints")?.id ?? chartable[0]?.id ?? null;
    const sel = st.seriesId ? findFeature(st.seriesId) : null;
    const items = (): MenuItem[] => {
      const out: MenuItem[] = [];
      let last: LayerKey | null = null;
      for (const f of chartable.slice(0, 200)) {
        out.push({ label: f.name, checked: f.id === st.seriesId, head: f.layer !== last ? lname(f.layer).toUpperCase() : undefined, sep: f.layer !== last && last !== null,
                   run: () => { st.seriesId = f.id; paintView(); } });
        last = f.layer;
      }
      return out;
    };
    const legendEl = el("div", { class: "mp-clegend" });
    const boxEl = el("div", { class: "mp-chartbox" });
    const foot = el("div", { class: "mp-cfoot" });
    fill(viewPane, el("div", { class: "mp-vbar" }, el("span", { class: "muted" }, t("Série:", "Series:")),
      chartable.length ? pickField(sel?.name ?? "—", items) : el("span", { class: "count" }, t("Ative estreitos, dutos, fluxos ou risco climático para ver séries.", "Turn on chokepoints, pipelines, flows or climate risk to see series.")),
      sel ? el("span", { class: "count" }, lname(sel.layer)) : null),
      legendEl, el("div", { class: "mp-vbody" }, boxEl), foot);
    if (!sel) return;
    const kind = M.seriesKind(sel.layer)!;
    fill(legendEl, el("span", { class: "muted" }, t("Carregando…", "Loading…")));
    let s: M.Series;
    try {
      s = M.parseSeries(await api(`/api/maps/series?${qs({ kind, id: sel.id.replace(/^co:/, "") })}`, { signal: v.signal, timeoutMs: 45_000 }));
    } catch (e) {
      if ((e as any)?.name === "AbortError") return;
      fill(legendEl, el("span", { class: "muted" }, `${t("Sem série", "No series")}: ${(e as Error).message}`));
      return;
    }
    if (st.view !== "CHART" || st.seriesId !== sel.id || !boxEl.isConnected) return;
    if (!s.dates.length) { fill(legendEl, el("span", { class: "muted" }, t("A fonte não tem histórico deste elemento.", "The source has no history for this feature."))); return; }
    dropChart();
    const th = chartTheme();
    const c = createChart(boxEl, {
      autoSize: true, layout: { ...th.layout, attributionLogo: false }, grid: th.grid, rightPriceScale: th.rightPriceScale, timeScale: th.timeScale,
      crosshair: { mode: 0 }, localization: { priceFormatter: (p: number) => num(p, Math.abs(p) >= 100 ? 0 : 2) },
    });
    chart = c;
    const amber = cssVar("--bb-amber", cssVar("--chart-accent"));
    const series: ISeriesApi<"Line"> = c.addSeries(LineSeries, { color: amber, lineWidth: 2, priceLineVisible: false, lastValueVisible: true, title: s.unit });
    series.setData(s.dates.map((d, i) => ({ time: d as Time, value: s.values[i] as number })));
    if (s.avg != null) series.createPriceLine({ price: s.avg, color: cssVar("--text-muted"), lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: t("média", "avg") });
    c.timeScale().fitContent();
    const last = s.values[s.values.length - 1] as number;
    const showLegend = (date: string, value: number | null) => fill(legendEl,
      el("span", { class: "t" }, s.title || sel.name),
      el("span", {}, el("i", { class: "sw" }), `${date} `, el("b", {}, value == null ? "—" : num(value, Math.abs(value) >= 100 ? 0 : 2)), s.unit ? ` ${s.unit}` : ""),
      s.avg != null ? el("span", {}, el("i", { class: "sw avg" }), `${t("média", "avg")} `, el("b", {}, num(s.avg, Math.abs(s.avg) >= 100 ? 0 : 2))) : null,
      s.avg != null && value != null && s.avg !== 0 ? el("span", {}, t("vs média ", "vs avg "), el("b", { class: value >= s.avg ? "up" : "down" }, `${value >= s.avg ? "+" : ""}${num(((value - s.avg) / Math.abs(s.avg)) * 100, 1)}%`)) : null);
    showLegend(s.dates[s.dates.length - 1], last);
    c.subscribeCrosshairMove((p) => {
      const d = p.time != null ? (p.seriesData.get(series) as { value?: number } | undefined) : undefined;
      if (!d || d.value == null) showLegend(s.dates[s.dates.length - 1], last);
      else showLegend(String(p.time), d.value);
    });
    fill(foot, [s.source ? `${t("Fonte", "Source")}: ${s.source}` : "", s.note].filter(Boolean).join(" · "));
  }

  async function paintNews() {
    const zoneHits = st.zone && st.zoneScope ? M.filterFeaturesByGeometry(visible(), st.zone) : null;
    const country = zoneHits ? M.topCountry(zoneHits) : null;
    const q = el("input", { class: "field sm", type: "search", placeholder: t("Palavra-chave…", "Keyword…"), value: st.newsQ, style: { width: "200px" } }) as HTMLInputElement;
    q.addEventListener("keydown", (e) => { if (e.key === "Enter") { st.newsQ = q.value.trim(); void paintNews(); } e.stopPropagation(); });
    const list = el("div", { class: "mp-vbody" }, el("div", { class: "empty" }, t("Carregando notícias…", "Loading news…")));
    const scopeText = [zoneHits ? `${t("zona", "zone")}${country ? ` · ${country}` : ""}` : L2(M.REGIONS[st.region].label), company?.ticker, st.newsQ ? `"${st.newsQ}"` : null].filter(Boolean).join(" · ");
    fill(viewPane, el("div", { class: "mp-vbar" }, q, el("button", { class: "btn sm", onclick: () => { st.newsQ = q.value.trim(); void paintNews(); } }, t("Buscar", "Search")),
      scopeChip(), el("span", { class: "count" }, scopeText)), list);
    const zoneWords = zoneHits && !country ? zoneHits.slice(0, 3).map((f) => f.name).join(" ") : "";
    try {
      const d = await api(`/api/maps/news?${qs({ region: zoneHits ? undefined : st.region, country: country ?? undefined, q: [st.newsQ, zoneWords].filter(Boolean).join(" ") || undefined,
                                                   ticker: company?.ticker ?? undefined })}`, { signal: v.signal, timeoutMs: 45_000 });
      if (st.view !== "NEWS" || !list.isConnected) return;
      const items: any[] = Array.isArray(d?.items) ? d.items : [];
      if (!items.length) { fill(list, el("div", { class: "empty" }, t("Sem notícias para este recorte.", "No news for this selection."))); return; }
      const TONE: Record<string, [string, string]> = { pos: ["pos.", "pos."], neg: ["neg.", "neg."], neu: ["neutro", "neutral"] };
      fill(list, el("ul", { class: "mp-news" }, ...items.slice(0, 200).map((it) => {
        const tone = M.toneOf(it.tone ?? it.sentiment);
        const url = typeof it.url === "string" ? it.url : typeof it.link === "string" ? it.link : null;
        const safe = url && /^https?:\/\//i.test(url) ? url : null;
        const when = it.published ?? it.date ?? it.time ?? it.seendate;
        return el("li", {},
          el("span", { class: `mp-tone ${tone}`, title: it.tone != null ? `${t("Tom", "Tone")}: ${it.tone}` : "" }, L2(TONE[tone])),
          safe ? el("a", { href: safe, target: "_blank", rel: "noopener noreferrer" }, String(it.title ?? safe)) : el("span", {}, String(it.title ?? "—")),
          el("span", { class: "meta" }, [it.source ?? it.domain, when ? dateTime(String(when)) : null, it.country, it.region].filter(Boolean).join(" · ")),
          it.summary || it.snippet ? el("span", { class: "sum" }, String(it.summary ?? it.snippet).slice(0, 280)) : null);
      })), d?.source ? el("div", { class: "mp-cfoot" }, `${t("Fonte", "Source")}: ${d.source}`) : null);
    } catch (e) {
      if ((e as any)?.name === "AbortError") return;
      fill(list, el("div", { class: "empty" }, `${t("Notícias indisponíveis", "News unavailable")}: ${(e as Error).message}`));
    }
  }

  // ------------------------------------------------------------------ repaint and start
  function repaint() {
    paintFeatures();
    paintCompany();
    paintBanner();
    paintLegend();
    paintDrawer();
    paintSub();
    if (st.selected && !findFeature(st.selected)) select(null, false);
    if (st.view === "TABLE") paintTable();
    else if (st.view === "CHART") void paintChart();
  }

  // live layers: refresh while the panel is visible, and after the map moves
  let moveDeb = 0;
  const onMove = () => { if (![...st.layers].some((k) => k.startsWith("live_"))) return; clearTimeout(moveDeb); moveDeb = window.setTimeout(() => void loadLayers(), 900); };
  map.on("moveend", onMove);
  v.onDispose(() => { clearTimeout(moveDeb); map.off("moveend", onMove); });
  v.every(60_000, () => loadLayers(), { when: () => [...st.layers].some((k) => k.startsWith("live_")) });

  paintSub();
  paintLegend();
  paintBanner();
  paintPins();
  paintDrawer();
  if (st.view !== "MAP") paintView();
  await Promise.all([loadCatalog(), loadSaved()]);
  if (words.saved) {
    const r = saved.find((x) => x.id === words.saved || x.id.toLowerCase() === words.saved!.toLowerCase());
    if (r) { applySaved(r); return; }
    toast(t(`Mapa salvo não encontrado: ${words.saved}`, `Saved map not found: ${words.saved}`));
  }
  await loadLayers();
  if (words.ticker) await loadCompany(words.ticker);
}
