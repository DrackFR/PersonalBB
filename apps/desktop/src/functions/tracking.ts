// AIR (aircraft: adsb.lol, opt-in OpenSky) and SHIP (AIS vessels: AISStream) on a Leaflet map with
// OpenStreetMap tiles. Positions are observations from volunteer receivers: coverage gaps stay visible.
import * as L from "leaflet";
import "leaflet/dist/leaflet.css";
import { api, post, qs } from "../api";
import { isLight, onThemeChange } from "../design/theme";
import { register } from "../command";
import { dateTime, num, t } from "../format";
import type { StatusInfo, View } from "../types";
import { el, emptyState, fill, table, tableExport, toast, type Col } from "../ui";

type BBox = [number, number, number, number]; // south, west, north, east

// ------------------------------------------------------------------ shared map plumbing

// Panel-local styles, all from design tokens (one rule set for both themes). The only tile style is OpenStreetMap's
// standard one: on the dark theme it is inverted and dimmed by a CSS filter (class `dk` on the map, set from isLight()
// and kept current by onThemeChange()); on the light theme the tiles are shown as they are. The map sits in a framed box.
function ensureStyle() {
  if (document.getElementById("trk-style")) return;
  const glass = "color-mix(in srgb, var(--bg-panel) 86%, transparent)";
  document.head.append(el("style", { id: "trk-style" },
    ".trk-wrap{position:absolute;inset:0;display:flex;flex-direction:column;padding:var(--pad);background:var(--bg-base)}" +
    ".trk-map{flex:1;min-height:0;border:1px solid var(--border-strong);border-radius:var(--r-md);overflow:hidden}" +
    ".trk-map.leaflet-container{background:var(--bg-sunken);font:inherit}" +
    ".trk-map.dk .leaflet-tile-pane{filter:invert(1) hue-rotate(180deg) brightness(.78) contrast(.92) saturate(.45)}" +
    `.trk-map .leaflet-control-attribution{background:${glass};color:var(--text-muted);font-size:var(--fs-xs)}` +
    ".trk-map .leaflet-control-attribution a{color:var(--text-secondary)}" +
    ".trk-map .leaflet-bar{border:1px solid var(--border-strong);border-radius:var(--r-sm);box-shadow:none}" +
    ".trk-map .leaflet-bar a{background:var(--btn);color:var(--btn-text);border-bottom-color:var(--border)}" +
    ".trk-map .leaflet-bar a:hover{background:var(--btn-hover)}" +
    ".trk-map .leaflet-popup-content-wrapper,.trk-map .leaflet-popup-tip{background:var(--bg-raised);color:var(--text-primary);box-shadow:var(--shadow-pop)}" +
    ".trk-map .leaflet-tooltip{background:var(--bg-raised);color:var(--text-primary);border:1px solid var(--border-strong);border-radius:var(--r-xs);" +
    "font-size:var(--fs-sm);padding:1px 5px;box-shadow:var(--shadow-pop)}" +
    ".trk-map .leaflet-tooltip:before{display:none}" +
    ".trk-ic{background:none;border:none}.trk-ic svg{display:block;overflow:visible}" +
    ".trk-banner{position:absolute;left:calc(var(--pad) + 46px);top:calc(var(--pad) + 8px);z-index:1001;max-width:calc(100% - 340px);min-width:180px;" +
    `font-size:var(--fs-sm);background:${glass};border:1px solid var(--border);border-radius:var(--r-sm);padding:3px 8px;color:var(--text-primary);pointer-events:none}` +
    ".trk-banner .warn{color:var(--warn)}.trk-banner .muted{color:var(--text-muted)}" +
    ".trk-side{position:absolute;right:calc(var(--pad) + 8px);top:calc(var(--pad) + 8px);z-index:1002;width:280px;max-height:calc(100% - 2 * var(--pad) - 36px);overflow:auto;" +
    "background:var(--bg-raised);border:1px solid var(--border);border-radius:var(--r-md);box-shadow:var(--shadow-pop);font-size:var(--fs)}" +
    ".trk-side .hd{display:flex;align-items:center;gap:6px;background:var(--hdr);color:var(--hdr-text);padding:3px 8px;font-weight:600}" +
    ".trk-side .hd span{flex:1}.trk-side .hd button{background:none;border:none;color:var(--text-secondary);cursor:pointer;font:inherit}" +
    ".trk-side dl{display:grid;grid-template-columns:auto 1fr;gap:1px 8px;margin:4px 8px}" +
    ".trk-side dt{color:var(--text-muted);white-space:nowrap}.trk-side dd{margin:0;color:var(--text-primary);word-break:break-word}" +
    ".trk-side .acts{display:flex;gap:4px;flex-wrap:wrap;margin:4px 8px 6px}.trk-side .small{margin:2px 8px 6px;color:var(--text-muted);font-size:var(--fs-sm)}" +
    ".trk-table{position:absolute;inset:var(--pad);z-index:1100;overflow:auto;background:var(--bg-panel);border:1px solid var(--border-strong);border-radius:var(--r-md)}" +
    ".trk-legend{position:absolute;left:calc(var(--pad) + 8px);bottom:calc(var(--pad) + 22px);z-index:1001;max-width:calc(100% - 300px);display:flex;gap:2px 8px;flex-wrap:wrap;" +
    `font-size:var(--fs-sm);color:var(--text-secondary);background:${glass};border:1px solid var(--border);border-radius:var(--r-sm);padding:2px 8px;pointer-events:none}` +
    ".trk-legend i{display:inline-block;width:8px;height:8px;margin-right:4px;border-radius:50%}"));
}

interface MapHost {
  map: L.Map;
  banner: HTMLElement;
  legend: HTMLElement;
  side: HTMLElement;
  tableBox: HTMLElement;
  trail: L.LayerGroup;
  /** Visible box clamped to valid coordinates (Leaflet can report wrapped longitudes). */
  bbox(): BBox | null;
  setTable(on: boolean): void;
}

function makeMap(v: View, start: BBox, attribution: string): MapHost {
  ensureStyle();
  const box = el("div", { class: "trk-map" });
  const tint = () => box.classList.toggle("dk", !isLight());
  tint();
  v.onDispose(onThemeChange(tint));
  const banner = el("div", { class: "trk-banner" });
  const legend = el("div", { class: "trk-legend" });
  const side = el("div", { class: "trk-side", style: { display: "none" } });
  const tableBox = el("div", { class: "trk-table", style: { display: "none" } });
  v.body.replaceChildren(el("div", { class: "trk-wrap" }, box, banner, legend, side, tableBox));
  const map = L.map(box, { minZoom: 3, maxZoom: 18, worldCopyJump: false, zoomSnap: 0.5 });
  // Standard OSM tile URL + attribution (tile usage policy); tiles load on demand only, never prefetched.
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19, updateWhenZooming: false,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>',
  }).addTo(map);
  map.attributionControl.setPrefix(false);
  map.attributionControl.addAttribution(attribution);
  const fit = () => map.fitBounds([[start[0], start[1]], [start[2], start[3]]]);
  fit();
  // Panels resize by drag, layout switches and maximise: keep Leaflet's idea of the size current.
  let sized = box.clientWidth > 0 && box.clientHeight > 0;
  const ro = new ResizeObserver(() => {
    if (!box.isConnected) return;
    map.invalidateSize({ debounceMoveend: true });
    if (!sized && box.clientWidth > 0 && box.clientHeight > 0) {
      sized = true;
      fit();
    }
  });
  ro.observe(box);
  const trail = L.layerGroup().addTo(map);
  v.onDispose(() => { ro.disconnect(); map.remove(); });
  return {
    map, banner, legend, side, tableBox, trail,
    bbox() {
      const b = map.getBounds();
      const s = Math.max(-89.9, b.getSouth()), n = Math.min(89.9, b.getNorth());
      const w = Math.max(-180, b.getWest()), e = Math.min(180, b.getEast());
      return s < n && w < e ? [+s.toFixed(4), +w.toFixed(4), +n.toFixed(4), +e.toFixed(4)] : null;
    },
    setTable(on: boolean) {
      tableBox.style.display = on ? "" : "none";
      if (!on) map.invalidateSize();
    },
  };
}

/** Diff-updates divIcon markers: icons are rebuilt only when their look changes. */
function markerLayer(map: L.Map, onClick: (id: string) => void) {
  const group = L.layerGroup().addTo(map);
  const items = new Map<string, { m: L.Marker; look: string }>();
  return {
    update(rows: { id: string; lat: number; lon: number; look: string; html: string; tip: string; opacity: number; z: number }[]) {
      const seen = new Set<string>();
      for (const r of rows) {
        seen.add(r.id);
        const cur = items.get(r.id);
        const icon = () => L.divIcon({ className: "trk-ic", html: r.html, iconSize: [18, 18], iconAnchor: [9, 9] });
        if (cur) {
          cur.m.setLatLng([r.lat, r.lon]);
          if (cur.look !== r.look) { cur.m.setIcon(icon()); cur.look = r.look; }
          cur.m.setOpacity(r.opacity);
          cur.m.setZIndexOffset(r.z);
          cur.m.setTooltipContent(r.tip);
        } else {
          const m = L.marker([r.lat, r.lon], { icon: icon(), opacity: r.opacity, zIndexOffset: r.z, keyboard: false })
            .bindTooltip(r.tip, { direction: "top", offset: [0, -8] })
            .on("click", () => onClick(r.id))
            .addTo(group);
          items.set(r.id, { m, look: r.look });
        }
      }
      for (const [id, it] of items) if (!seen.has(id)) { group.removeLayer(it.m); items.delete(id); }
    },
  };
}

function drawTrail(host: MapHost, segments: [number, number][][], color: string) {
  host.trail.clearLayers();
  for (const seg of segments) {
    if (seg.length > 1) L.polyline(seg, { color, weight: 2, opacity: 0.9, interactive: false }).addTo(host.trail);
    if (seg.length) L.circleMarker(seg[0], { radius: 2, color, weight: 1, fillOpacity: 1, interactive: false }).addTo(host.trail);
  }
}

const fmtAge = (s: number | null | undefined) => {
  if (s == null || Number.isNaN(s)) return "—";
  const x = Math.max(0, Math.round(s));
  return x < 90 ? `${x} s` : x < 5400 ? `${Math.round(x / 60)} min` : `${num(x / 3600, 1)} h`;
};
const deg = (x: number | null | undefined) => (x == null ? "—" : `${num(x, 0)}°`);
const pad = (x: number | null | undefined) => (x == null ? "--" : String(x).padStart(2, "0"));
const chip = (on: boolean, label: string, click: () => void, title?: string) =>
  el("button", { class: `chip ${on ? "on" : ""}`, title, onclick: click }, label);
const dl = (rows: [string, string | Node | null | undefined][]) =>
  el("dl", {}, rows.flatMap(([k, val]) => [el("dt", {}, k), el("dd", {}, val ?? "—")]));

/** False when the same box was requested moments ago (initial fit, resize and moveend fire together). */
function dedupe(ms = 4000) {
  let key = "", at = 0;
  return (bbox: BBox) => {
    const k = bbox.join(",");
    if (k === key && Date.now() - at < ms) return false;
    key = k;
    at = Date.now();
    return true;
  };
}

/** Poll while the panel lives: every `ms`, on map moves (debounced) and when the window becomes visible again. */
function poller(v: View, host: MapHost, ms: number, fn: () => void) {
  let deb = 0;
  const onMove = () => { clearTimeout(deb); deb = window.setTimeout(fn, 700); };
  host.map.on("moveend", onMove);
  const timer = window.setInterval(() => { if (!document.hidden) fn(); }, ms);
  const vis = () => { if (!document.hidden) fn(); };
  document.addEventListener("visibilitychange", vis);
  v.onDispose(() => { clearInterval(timer); clearTimeout(deb); document.removeEventListener("visibilitychange", vis); });
}

// ------------------------------------------------------------------ AIR

const AIR_REGIONS: Record<string, { pt: string; en: string; bbox: BBox }> = {
  SP: { pt: "São Paulo (GRU · CGH · VCP)", en: "São Paulo (GRU · CGH · VCP)", bbox: [-24.0, -47.25, -23.0, -46.0] },
  RJ: { pt: "Rio de Janeiro (GIG · SDU)", en: "Rio de Janeiro (GIG · SDU)", bbox: [-23.1, -43.6, -22.6, -42.95] },
  BSB: { pt: "Brasília (BSB)", en: "Brasília (BSB)", bbox: [-16.1, -48.3, -15.5, -47.6] },
  CNF: { pt: "Belo Horizonte (CNF · PLU)", en: "Belo Horizonte (CNF · PLU)", bbox: [-20.2, -44.3, -19.4, -43.6] },
  POA: { pt: "Porto Alegre (POA)", en: "Porto Alegre (POA)", bbox: [-30.3, -51.5, -29.7, -50.9] },
  REC: { pt: "Recife (REC)", en: "Recife (REC)", bbox: [-8.4, -35.2, -7.9, -34.7] },
};
const AIR_MIN_ZOOM = 6;
const FT = 0.3048, KT = 0.514444, FPM = 0.00508;
const ftOf = (m: number | null | undefined) => (m == null ? null : m / FT);
const altTxt = (m: number | null | undefined) => (m == null ? "—" : `${num(m / FT, 0)} ft · ${num(m, 0)} m`);
const spdTxt = (ms: number | null | undefined) => (ms == null ? "—" : `${num(ms / KT, 0)} kt · ${num(ms * 3.6, 0)} km/h`);
const CATS: Record<string, [string, string]> = {
  A1: ["leve (< 7 t)", "light (< 7 t)"], A2: ["pequeno (7–34 t)", "small (7–34 t)"], A3: ["grande (34–136 t)", "large (34–136 t)"],
  A4: ["grande, esteira forte (B757)", "high-vortex large (B757)"], A5: ["pesado (> 136 t)", "heavy (> 136 t)"],
  A6: ["alto desempenho", "high performance"], A7: ["helicóptero", "rotorcraft"], B1: ["planador", "glider"],
  B2: ["balão / dirigível", "lighter-than-air"], B3: ["paraquedista", "parachutist"], B4: ["ultraleve", "ultralight"],
  B6: ["drone", "UAV"], B7: ["veículo espacial", "space vehicle"], C1: ["veículo de emergência", "emergency vehicle"],
  C2: ["veículo de serviço", "service vehicle"],
};
const catTxt = (c: string | null | undefined) => (c ? (CATS[c] ? `${c} · ${t(...CATS[c])}` : c) : "—");
const PLANE = "M12 1.5 13.6 8.5 22 13v2l-8.4-2.2-.6 5.6 2.8 2.1v1.5L12 21l-3.8 1v-1.5l2.8-2.1-.6-5.6L2 15v-2l8.4-4.5Z";
const HELI = "M12 3a3 3 0 0 1 3 3v6a3 3 0 0 1-2 2.8V21h-2v-6.2A3 3 0 0 1 9 12V6a3 3 0 0 1 3-3ZM3 5h18v1.4H3Z";

register({
  name: "AIR",
  title: ["Aeronaves: mapa e vigilância", "Aircraft map and watchlist"],
  tails: [...Object.keys(AIR_REGIONS), "OPENSKY", "ADSBLOL", "TABLE"],
  usage: "AIR [SP|RJ|BSB|CNF|POA|REC] [OPENSKY] [TABLE] [<ICAO24>]",
  help: [
    "Aeronaves na área visível do mapa (padrão: São Paulo), com detalhes ao clicar (indicativo, ICAO24, matrícula, tipo, país do bloco ICAO, altitude, velocidade, rumo, último contato), tabela ordenável e lista de vigilância (indicativo ou ICAO24). Fonte padrão: adsb.lol (gratuita, licença ODbL; orçamento de 500 consultas/dia por IP). A cobertura depende de receptores ADS-B/MLAT voluntários: aeronaves fora de alcance não aparecem. O worker faz uma consulta por vez, guarda cada retrato por ≥ 15 s e espaça as chamadas para o orçamento diário durar (o intervalo aparece no mapa). Trilhas recentes só existem para aeronaves vigiadas e vêm do nosso próprio histórico (um ponto a cada ≥ 20 s, guardado 24 h no estado local; lacunas > 10 min não são ligadas). Com a lista não vazia, um monitor em segundo plano consulta as vigiadas usando até 30% do orçamento. OPENSKY usa a OpenSky Network, cujos termos exigem acordo prévio por escrito para uso operacional da API: só funciona após registrar a permissão em OPENSKY_PERMISSION (anônimo: 400 créditos/dia, limitado; credenciais OAuth2 opcionais). Digite um ICAO24 (ex.: AIR E49EC9) para focar a aeronave. Mapa © colaboradores do OpenStreetMap.",
    "Aircraft in the visible map area (default: São Paulo), with details on click (callsign, ICAO24, registration, type, ICAO-block country, altitude, speed, track, last contact), a sortable table and a watchlist (callsign or ICAO24). Default source: adsb.lol (free, ODbL licence; budget of 500 requests/day per IP). Coverage depends on volunteer ADS-B/MLAT receivers: aircraft out of range do not appear. The worker makes one request at a time, keeps each snapshot ≥ 15 s and spaces calls so the daily budget lasts (the interval is shown on the map). Recent trails exist only for watched aircraft and come from our own polling history (one point every ≥ 20 s, kept 24 h in local state; gaps > 10 min are not joined). With a non-empty watchlist a background poller checks watched aircraft using up to 30% of the budget. OPENSKY uses the OpenSky Network, whose terms require a prior written agreement for operational API use: it only runs after you record that permission in OPENSKY_PERMISSION (anonymous: 400 credits/day, limited; optional OAuth2 credentials). Type an ICAO24 (e.g. AIR E49EC9) to focus that aircraft. Map © OpenStreetMap contributors.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const regionKey = Object.keys(AIR_REGIONS).find((k) => tails.includes(k)) ?? "SP";
    const region = AIR_REGIONS[regionKey];
    const src = tails.includes("OPENSKY") ? "opensky" : "adsblol";
    let focus = tails.find((x) => /^[0-9A-F]{6}$/.test(x))?.toLowerCase() ?? null;
    let tableOn = tails.includes("TABLE");
    v.subtitle(t(region.pt, region.en));
    const keep = (drop: string[]) => tails.filter((x) => !drop.includes(x) && !/^[0-9A-F]{6}$/.test(x));

    const host = makeMap(v, region.bbox, src === "opensky"
      ? '<a href="https://opensky-network.org" target="_blank" rel="noopener">OpenSky Network</a>'
      : 'Aeronaves: <a href="https://adsb.lol" target="_blank" rel="noopener">adsb.lol</a> (ODbL)');
    const { map } = host;
    let data: any = null;
    let gotAt = 0; // local time (ms) the shown snapshot was taken, so its age keeps counting between replies
    const snapAge = () => (data ? (Date.now() - gotAt) / 1000 : 0);
    let watch: any = { items: [] };
    let selected: string | null = null;
    let busy = false;
    let lastErr = "";
    let zoomNote = false;
    let blocked = false; // OpenSky permission notice is showing instead of the map
    const fresh = dedupe();

    const watchIn = el("input", { placeholder: t("vigiar: indicativo ou ICAO24", "watch: callsign or ICAO24"), style: { width: "170px" },
                                  title: t("Ex.: TAM3695, GLO1329, E49EC9 (CS:… força indicativo)", "E.g. TAM3695, GLO1329, E49EC9 (CS:… forces callsign)") }) as HTMLInputElement;
    watchIn.addEventListener("keydown", async (e) => {
      if (e.key !== "Enter" || !watchIn.value.trim()) return;
      try {
        watch = await post("/api/air/watch", { ident: watchIn.value.trim() });
        watchIn.value = "";
        toast(t("Adicionado à vigilância", "Added to watchlist"));
        repaint();
      } catch (err) { toast((err as Error).message); }
    });
    const paintTool = () => v.tool.replaceChildren(
      ...Object.keys(AIR_REGIONS).map((k) => chip(k === regionKey, k, () => v.retail([...keep(Object.keys(AIR_REGIONS)), k]), t(AIR_REGIONS[k].pt, AIR_REGIONS[k].en))),
      el("span", { style: { width: "6px" } }),
      chip(src === "adsblol", "adsb.lol", () => v.retail(keep(["OPENSKY", "ADSBLOL"])), t("Padrão: gratuita, ODbL", "Default: free, ODbL")),
      chip(src === "opensky", "OpenSky", () => v.retail([...keep(["OPENSKY", "ADSBLOL"]), "OPENSKY"]), t("Exige permissão registrada (termos OpenSky)", "Needs recorded permission (OpenSky terms)")),
      el("span", { style: { width: "6px" } }),
      chip(!tableOn, t("Mapa", "Map"), () => { tableOn = false; host.setTable(false); paintTool(); }),
      chip(tableOn, t(`Tabela · vigiadas (${watch.items.length})`, `Table · watched (${watch.items.length})`), () => { tableOn = true; host.setTable(true); paintTool(); paintTable(); }),
      el("span", { style: { width: "6px" } }), watchIn);

    const watchedIdx = () => new Set(watch.items.map((w: any) => w.ident));
    const isWatched = (a: any) => a.watched || watchedIdx().has(a.icao24) || (a.callsign && watchedIdx().has(a.callsign));
    const posAge = (a: any) => (a.pos_age_s == null ? null : a.pos_age_s + snapAge());
    const color = (a: any) => (a.emergency || ["7500", "7600", "7700"].includes(a.squawk) ? "var(--down)" : isWatched(a) ? "var(--series-6)" : a.on_ground ? "var(--text-muted)" : "var(--series-2)");
    const markers = markerLayer(map, (id) => select(id, false));

    function paintMarkers() {
      const ac: any[] = (data?.aircraft ?? []).slice(0, 2500);
      markers.update(ac.map((a) => {
        const sel = a.icao24 === selected;
        const c = color(a);
        const rot = Math.round(a.track ?? 0);
        const path = a.category === "A7" ? HELI : PLANE;
        const look = `${c}|${rot}|${sel}|${path.length}`;
        const age = posAge(a) ?? 0;
        return {
          id: a.icao24, lat: a.lat, lon: a.lon, look, z: sel ? 1000 : isWatched(a) ? 500 : 0,
          opacity: age > 300 ? 0.35 : age > 60 ? 0.65 : 1,
          tip: `${a.callsign ?? a.icao24.toUpperCase()}${a.type ? ` · ${a.type}` : ""}${a.on_ground ? ` · ${t("solo", "ground")}` : a.alt_baro_m != null ? ` · ${num(ftOf(a.alt_baro_m)!, 0)} ft` : ""}`,
          html: `<svg width="18" height="18" viewBox="0 0 24 24" style="transform:rotate(${rot}deg)"><path d="${path}" style="fill:${c};stroke:${sel ? "var(--text-primary)" : "var(--bg-base)"}" stroke-width="${sel ? 1.6 : 0.8}"/></svg>`,
        };
      }));
    }

    function paintBanner() {
      if (!data) return fill(host.banner, el("span", { class: "muted" }, t("Consultando…", "Loading…")));
      if (data.offline) return fill(host.banner, el("div", { class: "warn" }, t("Worker em modo fixtures (offline): sem consultas de aeronaves.", "Worker in fixtures (offline) mode: no aircraft requests.")));
      const b = data.budget ?? {};
      const lines: (Node | null)[] = [
        el("div", {}, el("b", {}, `${data.count}`), ` ${t("aeronaves na área", "aircraft in view")}`,
          data.no_position ? el("span", { class: "muted" }, ` · ${data.no_position} ${t("sem posição", "without position")}`) : null,
          data.fetched_at ? el("span", { class: "muted" }, ` · ${t("retrato de", "snapshot")} ${fmtAge(snapAge())}`) : null),
        el("div", { class: "muted" }, `${t("próxima consulta em", "next request in")} ~${fmtAge(data.next_in)} · ${t("orçamento", "budget")} ${b.remaining ?? "?"}/${b.limit ?? "?"} ${t("hoje (UTC)", "today (UTC)")}${b.reserve ? ` · ${b.reserve} ${t("reservadas p/ vigilância", "kept for watchlist")}` : ""}`),
        data.pending ? el("div", { class: "warn" }, t("Aguardando o intervalo do orçamento para consultar esta área.", "Waiting for the budget interval before querying this area.")) : null,
        data.truncated ? el("div", { class: "warn" }, t("Área maior que 250 NM de raio: só o círculo central foi consultado.", "Area wider than a 250 NM radius: only the central circle was queried.")) : null,
        data.error ? el("div", { class: "warn" }, `${data.error} — ${t("mostrando o último retrato", "showing the last snapshot")}`) : null,
        lastErr ? el("div", { class: "warn" }, lastErr) : null,
        zoomNote ? el("div", { class: "warn" }, t(`Aproxime o mapa (zoom ≥ ${AIR_MIN_ZOOM}) para consultar.`, `Zoom in (≥ ${AIR_MIN_ZOOM}) to query.`)) : null,
      ];
      fill(host.banner, ...lines);
      fill(host.legend, el("span", {}, el("i", { style: { background: "var(--series-2)" } }), t("em voo", "airborne")),
        el("span", {}, el("i", { style: { background: "var(--text-muted)" } }), t("no solo", "on ground")),
        el("span", {}, el("i", { style: { background: "var(--series-6)" } }), t("vigiada", "watched")),
        el("span", {}, el("i", { style: { background: "var(--down)" } }), t("emergência", "emergency")),
        el("span", {}, t("esmaecida: posição > 60 s", "faded: position > 60 s")));
    }

    function status() {
      if (!data) return;
      const auth = data.provider === "opensky"
        ? (data.auth === "oauth2" ? t("OAuth2: 4000 créditos/dia", "OAuth2: 4000 credits/day") : t("anônimo: limitado", "anonymous: limited"))
        : t(`público: ${data.budget?.limit ?? 500}/dia`, `public: ${data.budget?.limit ?? 500}/day`);
      const st: StatusInfo = {
        source: `${data.source} · ${data.licence}`, ingested: data.fetched_at,
        base: t(`${data.count} aeronaves · cobertura = receptores voluntários`, `${data.count} aircraft · coverage = volunteer receivers`),
        badge: data.error || snapAge() > 300 ? "stale" : "fresh", badgeText: auth,
      };
      v.status(st);
    }

    async function showTrail(icao: string, fitTo = false) {
      try {
        const tr = await api(`/api/air/trail/${icao}`, { signal: v.signal });
        drawTrail(host, tr.segments, "var(--series-6)");
        if (fitTo && tr.points.length) {
          map.fitBounds(L.latLngBounds(tr.points.map((p: any) => [p.lat, p.lon] as [number, number])).pad(0.3), { maxZoom: 11 });
        }
        return tr;
      } catch { return null; }
    }

    async function select(icao: string | null, pan: boolean) {
      selected = icao;
      host.trail.clearLayers();
      paintMarkers();
      if (!icao) { host.side.style.display = "none"; return; }
      const a = (data?.aircraft ?? []).find((x: any) => x.icao24 === icao);
      if (!a) { host.side.style.display = "none"; return; }
      if (pan) map.panTo([a.lat, a.lon]);
      const watched = isWatched(a);
      const contact = a.contact_age_s == null ? null : a.contact_age_s + snapAge();
      const toggle = el("button", { class: "chip", onclick: async () => {
        try {
          watch = await post("/api/air/watch", watched ? { ident: watchedIdx().has(a.icao24) ? a.icao24 : a.callsign, remove: true }
                                                        : { ident: a.icao24, kind: "icao24", label: a.callsign ?? "" });
          for (const x of data.aircraft) x.watched = false;
          paintTool();
          select(icao, false);
        } catch (err) { toast((err as Error).message); }
      } }, watched ? t("Deixar de vigiar", "Unwatch") : t("Vigiar (ICAO24)", "Watch (ICAO24)"));
      const trailNote = el("div", { class: "small" });
      fill(host.side,
        el("div", { class: "hd" }, el("span", {}, a.callsign ?? a.icao24.toUpperCase()), el("button", { title: t("Fechar", "Close"), onclick: () => select(null, false) }, "✕")),
        dl([
          [t("Indicativo", "Callsign"), a.callsign],
          ["ICAO24", `${a.icao24.toUpperCase()}${a.id_kind === "non-icao" ? t(" (não ICAO)", " (non-ICAO)") : ""}`],
          [t("Matrícula", "Registration"), a.registration],
          [t("Tipo", "Type"), [a.type, a.desc].filter(Boolean).join(" · ") || null],
          [t("Operador", "Operator"), a.operator],
          [t("Categoria", "Category"), catTxt(a.category)],
          [t("País (bloco ICAO)", "Country (ICAO block)"), a.origin_country],
          [t("Altitude baro.", "Baro altitude"), a.on_ground ? t("no solo", "on ground") : altTxt(a.alt_baro_m)],
          [t("Altitude geom.", "Geom. altitude"), altTxt(a.alt_geom_m)],
          [t("Velocidade solo", "Ground speed"), spdTxt(a.gs_ms)],
          [t("Rumo", "Track"), deg(a.track)],
          [t("Razão vertical", "Vertical rate"), a.vrate_ms == null ? null : `${num(a.vrate_ms / FPM, 0)} ft/min`],
          ["Squawk", a.squawk ? `${a.squawk}${a.emergency ? ` · ${a.emergency}` : ""}` : null],
          [t("Fonte da posição", "Position source"), a.position_source],
          [t("Idade da posição", "Position age"), fmtAge(posAge(a))],
          [t("Último contato", "Last contact"), a.last_contact ? `${t("há", "")} ${fmtAge(contact)}${t("", " ago")} · ${dateTime(new Date(a.last_contact * 1000).toISOString())}` : null],
          [t("Provedor", "Provider"), data.source],
        ]),
        el("div", { class: "acts" }, toggle),
        trailNote,
        el("div", { class: "small" }, t("Posição observada; cobertura depende de receptores. Indicativo não identifica um voo (repete-se em outros dias).",
                                        "Observed position; coverage depends on receivers. A callsign is not a flight instance (it recurs on other days).")));
      host.side.style.display = "";
      if (watched) {
        const tr = await showTrail(a.icao24);
        if (tr && selected === icao) {
          trailNote.textContent = tr.points.length
            ? t(`Trilha: ${tr.points.length} pontos nas últimas ${num(tr.hours, 0)} h (lacunas > 10 min não são ligadas).`,
                `Trail: ${tr.points.length} points over the last ${num(tr.hours, 0)} h (gaps > 10 min are not joined).`)
            : t("Trilha: ainda sem pontos gravados.", "Trail: no recorded points yet.");
        }
      } else {
        trailNote.textContent = t("Trilha só para aeronaves vigiadas (histórico próprio).", "Trails only for watched aircraft (own history).");
      }
    }

    const cols: Col<any>[] = [
      { key: "callsign", label: t("Indicativo", "Callsign"), fmt: (x, r) => `${isWatched(r) ? "★ " : ""}${x ?? "—"}` },
      { key: "icao24", label: "ICAO24", fmt: (x) => x.toUpperCase() },
      { key: "registration", label: t("Matrícula", "Reg.") },
      { key: "type", label: t("Tipo", "Type") },
      { key: "origin_country", label: t("País", "Country") },
      { key: "alt_baro_m", label: "Alt (ft)", num: true, raw: (r) => (r.on_ground ? 0 : ftOf(r.alt_baro_m)), fmt: (x, r) => (r.on_ground ? t("solo", "gnd") : x == null ? "—" : num(ftOf(x)!, 0)) },
      { key: "gs_ms", label: "GS (kt)", num: true, raw: (r) => (r.gs_ms == null ? null : r.gs_ms / KT), fmt: (x) => (x == null ? "—" : num(x / KT, 0)) },
      { key: "track", label: t("Rumo", "Track"), num: true, fmt: (x) => deg(x) },
      { key: "vrate_ms", label: "V/S (ft/min)", num: true, raw: (r) => (r.vrate_ms == null ? null : r.vrate_ms / FPM), fmt: (x) => (x == null ? "—" : num(x / FPM, 0)) },
      { key: "squawk", label: "Squawk" },
      { key: "pos_age_s", label: t("Idade", "Age"), num: true, raw: (r) => posAge(r), fmt: (_, r) => fmtAge(posAge(r)) },
    ];
    const watchCols: Col<any>[] = [
      { key: "ident", label: t("Identificação", "Identity"), fmt: (x, r) => (r.kind === "icao24" ? x.toUpperCase() : x) },
      { key: "kind", label: t("Tipo", "Kind"), fmt: (x) => (x === "icao24" ? "ICAO24" : t("indicativo", "callsign")) },
      { key: "label", label: t("Rótulo", "Label") },
      { key: "last_seen", label: t("Visto por último", "Last seen"), fmt: (x) => (x ? dateTime(x) : t("ainda não", "not yet")) },
      { key: "points", label: t("Pontos", "Points"), num: true },
      { key: "act", label: "", raw: () => null, fmt: (_, r) => el("span", {},
        r.last ? el("button", { class: "chip", onclick: (e: Event) => { e.stopPropagation(); openTrail(r.last.icao24); } }, t("trilha", "trail")) : null,
        el("button", { class: "chip", title: t("Remover", "Remove"), onclick: async (e: Event) => {
          e.stopPropagation();
          try { watch = await post("/api/air/watch", { ident: r.ident, kind: r.kind, remove: true }); if (data) for (const x of data.aircraft) x.watched = false; repaint(); }
          catch (err) { toast((err as Error).message); }
        } }, "✕")) },
    ];

    async function openTrail(icao: string) {
      tableOn = false;
      host.setTable(false);
      paintTool();
      const inView = (data?.aircraft ?? []).some((x: any) => x.icao24 === icao);
      if (inView) select(icao, true);
      else { select(null, false); await showTrail(icao, true); }
    }

    function paintTable() {
      if (!tableOn) return;
      const p = watch.poller ?? {};
      fill(host.tableBox,
        el("div", { class: "sect" }, t(`Lista de vigilância (${watch.items.length}/${watch.max ?? 100})`, `Watchlist (${watch.items.length}/${watch.max ?? 100})`)),
        watch.items.length ? table(watch.items, watchCols, { onRow: (r) => r.last && openTrail(r.last.icao24) })
          : el("div", { class: "empty" }, t("Vazia — digite um indicativo ou ICAO24 no campo 'vigiar', ou clique numa aeronave e 'Vigiar'.",
                                             "Empty — type a callsign or ICAO24 in the 'watch' box, or click an aircraft and 'Watch'.")),
        el("div", { class: "note" }, t(`Trilhas: ${num(watch.trail_hours ?? 24, 0)} h no estado local, só das vigiadas. Monitor em segundo plano (adsb.lol, até 30% do orçamento): `,
                                       `Trails: ${num(watch.trail_hours ?? 24, 0)} h in local state, watched only. Background poller (adsb.lol, up to 30% of the budget): `),
          p.running ? (p.interval_s ? t(`a cada ~${fmtAge(p.interval_s)}`, `every ~${fmtAge(p.interval_s)}`) : t("ocioso", "idle")) : t("desligado neste worker", "not running in this worker"),
          p.last_error ? ` · ${p.last_error}` : ""),
        el("div", { class: "sect" }, t(`Aeronaves na área (${data?.count ?? 0})`, `Aircraft in view (${data?.count ?? 0})`)),
        data?.aircraft?.length ? table(data.aircraft, cols, { sortable: true, onRow: (r) => openTrailOrSelect(r) })
          : el("div", { class: "empty" }, t("Nenhuma aeronave com posição na área (ou cobertura ausente).", "No aircraft with a position in view (or no coverage).")));
    }
    const openTrailOrSelect = (r: any) => { tableOn = false; host.setTable(false); paintTool(); select(r.icao24, true); };

    function repaint() {
      paintTool();
      paintMarkers();
      paintBanner();
      paintTable();
      status();
      if (selected) select(selected, false);
    }

    function showPermission(d: any) {
      fill(v.body, el("div", { class: "empty" },
        t("OpenSky desativada: os termos da OpenSky Network exigem acordo prévio por escrito para uso operacional da API REST (inclusive sistemas automatizados internos). Depois de obter a permissão, registre a referência (quem concedeu e quando) em OPENSKY_PERMISSION — por exemplo setx OPENSKY_PERMISSION \"e-mail OpenSky 2026-11-02\" — e, opcionalmente, OPENSKY_CLIENT_ID/OPENSKY_CLIENT_SECRET (OAuth2). Sem credenciais o acesso é anônimo e limitado (400 créditos/dia).",
          "OpenSky disabled: the OpenSky Network terms require a prior written agreement for operational REST API use (including internal automated systems). Once you have permission, record the reference (who granted it and when) in OPENSKY_PERMISSION — e.g. setx OPENSKY_PERMISSION \"OpenSky e-mail 2026-11-02\" — and optionally OPENSKY_CLIENT_ID/OPENSKY_CLIENT_SECRET (OAuth2). Without credentials access is anonymous and limited (400 credits/day)."),
        el("div", { class: "ex" }, el("button", { class: "chip", onclick: () => v.retail(keep(["OPENSKY", "ADSBLOL"])) }, t("Usar adsb.lol", "Use adsb.lol")),
          el("a", { class: "chip", href: d.terms_url, target: "_blank", rel: "noopener" }, t("Termos OpenSky", "OpenSky terms")))));
      v.status({ source: "OpenSky", badge: "manual", badgeText: t("permissão necessária", "permission required") });
    }

    async function load() {
      if (busy || !v.body.isConnected) return;
      const bbox = host.bbox();
      zoomNote = map.getZoom() < AIR_MIN_ZOOM;
      if (!bbox || zoomNote) return paintBanner();
      if (!fresh(bbox)) return;
      busy = true;
      try {
        const d = await api(`/api/air/aircraft?${qs({ bbox: bbox.join(","), src })}`, { signal: v.signal });
        if (d.permission_required) {
          if (!blocked) showPermission(d);
          blocked = true;
          return;
        }
        if (blocked) return v.retail(tails); // permission recorded meanwhile: rebuild the map
        // A paced reply without a snapshot for this area keeps the markers we already have.
        if (d.pending && data) data = { ...d, aircraft: data.aircraft, count: data.count, no_position: data.no_position, fetched_at: data.fetched_at };
        else {
          data = d;
          gotAt = Date.now() - (d.age_s ?? 0) * 1000;
        }
        // Local call: keeps last-seen times and trail counts current (the poller may also have recorded points).
        watch = await api("/api/air/watch", { signal: v.signal }).catch(() => watch);
        lastErr = "";
        if (focus) {
          const f = data.aircraft.find((x: any) => x.icao24 === focus);
          if (f) { focus = null; select(f.icao24, true); }
        }
        repaint();
      } catch (e) {
        if ((e as any)?.name === "AbortError") return;
        lastErr = (e as Error).message;
        paintBanner();
        if (!data) v.status({ badge: "error", badgeText: t("erro", "error") });
      } finally {
        busy = false;
      }
    }

    paintTool();
    paintBanner();
    if (tableOn) host.setTable(true);
    try { watch = await api("/api/air/watch", { signal: v.signal }); } catch { /* worker without AIR routes yet: shown by load() */ }
    v.setExport(() => tableExport("aeronaves", data?.aircraft ?? [], cols));
    await load();
    if (focus) toast(t(`${focus.toUpperCase()} não está na área visível`, `${focus.toUpperCase()} is not in view`));
    poller(v, host, 15_000, load);
  },
});

// ------------------------------------------------------------------ SHIP

const SHIP_PORTS = ["SANTOS", "PARANAGUA", "SEPETIBA", "TUBARAO"];
const SHIP_BOXES: Record<string, BBox> = {
  SANTOS: [-24.20, -46.55, -23.85, -46.05], PARANAGUA: [-25.70, -48.70, -25.35, -48.10],
  SEPETIBA: [-23.15, -44.20, -22.85, -43.70], TUBARAO: [-20.45, -40.40, -20.10, -39.95],
};
const PORT_NAMES: Record<string, string> = { SANTOS: "Santos", PARANAGUA: "Paranaguá", SEPETIBA: "Itaguaí / Sepetiba", TUBARAO: "Tubarão / Vitória" };
const GROUPS: Record<string, [string, string, string]> = {
  cargo: ["Carga", "Cargo", "var(--series-3)"], tanker: ["Tanque", "Tanker", "var(--series-5)"], passenger: ["Passageiros", "Passenger", "var(--series-1)"],
  tug: ["Rebocador", "Tug / towing", "var(--series-2)"], service: ["Serviço (prático, SAR, autoridade)", "Service (pilot, SAR, authority)", "var(--series-7)"],
  fishing: ["Pesca", "Fishing", "var(--warn)"], pleasure: ["Recreio / vela", "Pleasure / sailing", "var(--series-8)"],
  hsc: ["Alta velocidade", "High-speed craft", "var(--series-6)"], dredging: ["Dragagem", "Dredging", "var(--series-4)"],
  military: ["Militar", "Military", "var(--text-secondary)"], wig: ["WIG", "WIG", "var(--text-secondary)"], other: ["Outro", "Other", "var(--text-secondary)"],
};
const groupTxt = (g: string | null | undefined) => (g && GROUPS[g] ? t(GROUPS[g][0], GROUPS[g][1]) : t("Desconhecido", "Unknown"));
const groupColor = (g: string | null | undefined) => (g && GROUPS[g] ? GROUPS[g][2] : "var(--text-muted)");
const NAV: Record<number, [string, string]> = {
  0: ["Em movimento (motor)", "Under way (engine)"], 1: ["Fundeado", "At anchor"], 2: ["Sem governo", "Not under command"],
  3: ["Manobra restrita", "Restricted manoeuvrability"], 4: ["Restrito pelo calado", "Constrained by draught"], 5: ["Atracado", "Moored"],
  6: ["Encalhado", "Aground"], 7: ["Pescando", "Engaged in fishing"], 8: ["Em movimento (vela)", "Under way (sail)"],
  11: ["Rebocando (popa)", "Towing astern"], 12: ["Empurrando / a contrabordo", "Pushing ahead / alongside"], 14: ["AIS-SART ativo", "AIS-SART active"],
};
const navTxt = (n: number | null | undefined) => (n == null ? null : NAV[n] ? t(...NAV[n]) : String(n));
const HULL = "M12 1 19 22 12 17.5 5 22Z";

register({
  name: "SHIP",
  title: ["Navios: mapa AIS dos portos", "Vessel map (AIS)"],
  tails: [...SHIP_PORTS, "TABLE"],
  usage: "SHIP [SANTOS|PARANAGUA|SEPETIBA|TUBARAO] [TABLE] [<MMSI>]",
  help: [
    "Navios nos portos de Santos, Paranaguá, Itaguaí/Sepetiba e Tubarão/Vitória (ou na área do mapa, se aproximada até ~6°), com posições AIS ao vivo da AISStream: nome, MMSI, IMO, bandeira (pelo MMSI), tipo, situação de navegação, velocidade, rumo, dimensões, calado, destino e ETA informados pela tripulação, e trilha recente. Requer chave gratuita da AISStream (aisstream.io, login GitHub) em AISSTREAM_API_KEY. O worker mantém uma única conexão WebSocket enquanto algum painel SHIP está aberto e a fecha após 5 min sem uso; o painel atualiza a cada 10 s. Só posições observadas: a cobertura vem de receptores terrestres voluntários e cai ao largo; navios fundeados transmitem a cada ~3 min. Não há carga, manifesto nem atracação. Trilhas ficam só na memória do worker (somem ao reiniciar). Digite um MMSI (SHIP 710000000) para focar. Mapa © colaboradores do OpenStreetMap.",
    "Vessels at the ports of Santos, Paranaguá, Itaguaí/Sepetiba and Tubarão/Vitória (or the map area when zoomed in to ~6°), with live AIS positions from AISStream: name, MMSI, IMO, flag (from the MMSI), type, navigational status, speed, course, dimensions, draught, crew-reported destination and ETA, and a recent trail. Needs a free AISStream key (aisstream.io, GitHub login) in AISSTREAM_API_KEY. The worker keeps a single WebSocket connection while any SHIP panel is open and closes it after 5 min unused; the panel refreshes every 10 s. Observed positions only: coverage comes from volunteer terrestrial receivers and drops offshore; anchored ships report every ~3 min. No cargo, manifest or berth data. Trails live only in worker memory (gone on restart). Type an MMSI (SHIP 710000000) to focus it. Map © OpenStreetMap contributors.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const port = SHIP_PORTS.find((p) => tails.includes(p)) ?? "SANTOS";
    let focus = tails.find((x) => /^\d{9}$/.test(x)) ?? null;
    let tableOn = tails.includes("TABLE");
    v.subtitle(PORT_NAMES[port]);
    const host = makeMap(v, SHIP_BOXES[port], 'AIS: <a href="https://aisstream.io" target="_blank" rel="noopener">AISStream</a>');
    const { map } = host;
    let data: any = null;
    let selected: string | null = null;
    let busy = false;
    let lastErr = "";
    let blocked = false; // key-required notice is showing instead of the map
    const fresh = dedupe();
    const keep = () => tails.filter((x) => !SHIP_PORTS.includes(x) && !/^\d{9}$/.test(x));

    const paintTool = () => v.tool.replaceChildren(
      ...SHIP_PORTS.map((p) => chip(p === port, PORT_NAMES[p], () => v.retail([...keep(), p]))),
      el("span", { style: { width: "6px" } }),
      chip(!tableOn, t("Mapa", "Map"), () => { tableOn = false; host.setTable(false); paintTool(); }),
      chip(tableOn, t("Tabela", "Table"), () => { tableOn = true; host.setTable(true); paintTool(); paintTable(); }));

    const markers = markerLayer(map, (id) => select(id, false));
    const age = (s: any) => (s.age_s == null ? null : s.age_s);

    function paintMarkers() {
      const rows: any[] = (data?.vessels ?? []).slice(0, 3000);
      markers.update(rows.map((s) => {
        const id = String(s.mmsi);
        const sel = id === selected;
        const c = groupColor(s.type_group);
        const dir = s.heading ?? s.cog;
        const moving = (s.sog_kn ?? 0) >= 0.5 && dir != null;
        const rot = Math.round(dir ?? 0);
        const a = age(s) ?? 0;
        const stroke = sel ? "var(--text-primary)" : "var(--bg-base)";
        return {
          id, lat: s.lat, lon: s.lon, look: `${c}|${moving ? rot : "x"}|${sel}`, z: sel ? 1000 : 0,
          opacity: a > 900 ? 0.35 : a > 120 ? 0.65 : 1,
          tip: `${s.name ?? s.mmsi}${s.type_group ? ` · ${groupTxt(s.type_group)}` : ""}${s.sog_kn != null ? ` · ${num(s.sog_kn, 1)} kn` : ""}`,
          html: moving
            ? `<svg width="18" height="18" viewBox="0 0 24 24" style="transform:rotate(${rot}deg)"><path d="${HULL}" style="fill:${c};stroke:${stroke}" stroke-width="${sel ? 1.6 : 0.8}"/></svg>`
            : `<svg width="18" height="18" viewBox="0 0 24 24"><circle cx="12" cy="12" r="5" style="fill:${c};stroke:${stroke}" stroke-width="${sel ? 1.6 : 0.8}"/></svg>`,
        };
      }));
    }

    function paintBanner() {
      if (!data) return fill(host.banner, el("span", { class: "muted" }, t("Consultando…", "Loading…")));
      const st = data.status ?? {};
      const conn = st.connected
        ? t(`AISStream conectado${st.compressed ? " (comprimido)" : ""} · ${st.messages} mensagens · última há ${fmtAge(st.last_msg_age_s)}`,
            `AISStream connected${st.compressed ? " (compressed)" : ""} · ${st.messages} messages · last ${fmtAge(st.last_msg_age_s)} ago`)
        : st.next_retry ? t(`Desconectado — nova tentativa às ${dateTime(st.next_retry)}`, `Disconnected — retrying at ${dateTime(st.next_retry)}`)
          : t("Conectando ao AISStream…", "Connecting to AISStream…");
      fill(host.banner,
        el("div", {}, el("b", {}, `${data.count}`), ` ${t("navios com posição na área", "vessels with a position in view")}`,
          data.no_position ? el("span", { class: "muted" }, ` · ${data.no_position} ${t("só com dados estáticos", "static data only")}`) : null),
        el("div", { class: st.connected ? "muted" : "warn" }, conn),
        st.connected && !st.messages ? el("div", { class: "warn" }, t("Aguardando mensagens — navios fundeados transmitem a cada ~3 min; a cobertura pode ser nula em alguns trechos.",
                                                                       "Waiting for messages — anchored ships report every ~3 min; coverage may be absent in places.")) : null,
        !data.subscribed ? el("div", { class: "warn" }, t("Área fora das inscrições (aproxime até ~6° para inscrevê-la); mostrando só o que já está em cache.",
                                                           "Area not subscribed (zoom in to ~6° to subscribe it); showing cached vessels only.")) : null,
        st.key_problem || (!st.connected && st.last_error) ? el("div", { class: "warn" }, st.last_error) : null,
        st.reconnects ? el("div", { class: "muted" }, t(`${st.reconnects} reconexões · eventos perdidos não são repostos`, `${st.reconnects} reconnects · missed events are not replayed`)) : null,
        lastErr ? el("div", { class: "warn" }, lastErr) : null);
      fill(host.legend, ...["cargo", "tanker", "passenger", "tug", "service", "pleasure"].map((g) =>
        el("span", {}, el("i", { style: { background: groupColor(g) } }), groupTxt(g))),
        el("span", {}, el("i", { style: { background: "var(--text-muted)" } }), t("sem tipo", "no type")),
        el("span", {}, t("● parado · ▲ em movimento · esmaecido: > 2 min", "● stopped · ▲ moving · faded: > 2 min")));
    }

    function status() {
      if (!data) return;
      const st = data.status ?? {};
      v.status({ source: t("AISStream · AIS terrestre (voluntários)", "AISStream · terrestrial AIS (volunteers)"), ingested: data.fetched_at,
                 base: t(`${data.count} navios · posições observadas, sem carga/manifesto`, `${data.count} vessels · observed positions, no cargo/manifest`),
                 badge: st.connected ? "fresh" : "stale", badgeText: st.connected ? t("ao vivo", "live") : t("desconectado", "disconnected") });
    }

    async function select(id: string | null, pan: boolean) {
      selected = id;
      host.trail.clearLayers();
      paintMarkers();
      if (!id) { host.side.style.display = "none"; return; }
      const s = (data?.vessels ?? []).find((x: any) => String(x.mmsi) === id);
      if (!s) { host.side.style.display = "none"; return; }
      if (pan) map.panTo([s.lat, s.lon]);
      const trailNote = el("div", { class: "small" });
      const eta = s.eta ? `${pad(s.eta.day)}/${pad(s.eta.month)} ${pad(s.eta.hour)}:${pad(s.eta.minute)} UTC` : null;
      fill(host.side,
        el("div", { class: "hd" }, el("span", {}, s.name ?? `MMSI ${s.mmsi}`), el("button", { title: t("Fechar", "Close"), onclick: () => select(null, false) }, "✕")),
        dl([
          [t("Nome", "Name"), s.name], ["MMSI", String(s.mmsi)], ["IMO", s.imo ? String(s.imo) : null],
          [t("Indicativo", "Call sign"), s.callsign], [t("Bandeira (MMSI)", "Flag (MMSI)"), s.flag],
          [t("Tipo", "Type"), s.type ? `${groupTxt(s.type_group)} (${s.type})` : null], [t("Classe AIS", "AIS class"), s.class],
          [t("Situação", "Status"), navTxt(s.nav_status)],
          [t("Velocidade", "Speed"), s.sog_kn == null ? null : `${num(s.sog_kn, 1)} kn`], [t("Rumo (COG)", "Course (COG)"), deg(s.cog)],
          [t("Proa", "Heading"), deg(s.heading)],
          [t("Dimensões", "Dimensions"), s.length ? `${num(s.length, 0)} × ${s.beam ? num(s.beam, 0) : "?"} m` : null],
          [t("Calado", "Draught"), s.draught ? `${num(s.draught, 1)} m` : null],
          [t("Destino (informado)", "Destination (reported)"), s.destination], [t("ETA (informado)", "ETA (reported)"), eta],
          [t("Observado", "Observed"), s.observed_at ? `${dateTime(s.observed_at)} · ${t("há", "")} ${fmtAge(age(s))}${t("", " ago")}` : null],
          [t("Hora de", "Time from"), s.t_source === "feed" ? t("mensagem AIS", "AIS message") : t("recebimento", "receipt")],
        ]),
        trailNote,
        el("div", { class: "small" }, t("Dados informados pelo próprio navio via AIS; destino/ETA são texto livre da tripulação. Sem carga nem manifesto.",
                                        "Data self-reported by the vessel over AIS; destination/ETA are free text from the crew. No cargo or manifest.")));
      host.side.style.display = "";
      try {
        const d = await api(`/api/ship/vessel/${id}`, { signal: v.signal });
        if (selected !== id) return;
        drawTrail(host, d.segments, "var(--series-6)");
        trailNote.textContent = t(`Trilha: ${d.trail.length} pontos desde ${dateTime(d.first_seen)} (só enquanto o coletor está ligado; lacunas > 30 min não são ligadas).`,
                                  `Trail: ${d.trail.length} points since ${dateTime(d.first_seen)} (only while the collector runs; gaps > 30 min are not joined).`);
      } catch { trailNote.textContent = t("Trilha indisponível.", "Trail unavailable."); }
    }

    const cols: Col<any>[] = [
      { key: "name", label: t("Nome", "Name"), fmt: (x, r) => x ?? `MMSI ${r.mmsi}` },
      { key: "mmsi", label: "MMSI" },
      { key: "type_group", label: t("Tipo", "Type"), fmt: (x) => groupTxt(x) },
      { key: "flag", label: t("Bandeira", "Flag") },
      { key: "nav_status", label: t("Situação", "Status"), fmt: (x) => navTxt(x) },
      { key: "sog_kn", label: "SOG (kn)", num: true, fmt: (x) => (x == null ? "—" : num(x, 1)) },
      { key: "cog", label: "COG", num: true, fmt: (x) => deg(x) },
      { key: "length", label: t("Compr. (m)", "Length (m)"), num: true, fmt: (x) => (x == null ? "—" : num(x, 0)) },
      { key: "draught", label: t("Calado", "Draught"), num: true, fmt: (x) => (x == null ? "—" : num(x, 1)) },
      { key: "destination", label: t("Destino (inf.)", "Dest. (rep.)") },
      { key: "age_s", label: t("Idade", "Age"), num: true, fmt: (x) => fmtAge(x) },
    ];

    function paintTable() {
      if (!tableOn) return;
      fill(host.tableBox,
        el("div", { class: "sect" }, t(`Navios na área (${data?.count ?? 0})`, `Vessels in view (${data?.count ?? 0})`)),
        data?.vessels?.length ? table(data.vessels, cols, { sortable: true, onRow: (r) => { tableOn = false; host.setTable(false); paintTool(); select(String(r.mmsi), true); } })
          : el("div", { class: "empty" }, t("Nenhum navio com posição na área ainda.", "No vessel with a position in view yet.")),
        el("div", { class: "note" }, data?.note ?? ""));
    }

    function repaint() {
      paintTool();
      paintMarkers();
      paintBanner();
      paintTable();
      status();
      if (selected && !(data?.vessels ?? []).some((x: any) => String(x.mmsi) === selected)) select(null, false);
    }

    function showKeyRequired(d: any) {
      emptyState(v,
        `A AISStream exige uma chave gratuita: crie em ${d.signup} (login GitHub), salve-a como ${d.secret} em SOURCES ou com setx ${d.secret} "<chave>" e reabra SHIP. A chave fica no worker (Gerenciador de Credenciais ou variável de ambiente) e nunca vai para o navegador.`,
        `AISStream needs a free key: create one at ${d.signup} (GitHub login), save it as ${d.secret} in SOURCES or with setx ${d.secret} "<key>" and reopen SHIP. The key stays in the worker (Credential Manager or environment variable) and never reaches the browser.`,
        ["SOURCES"]);
      v.status({ source: "AISStream", badge: "manual", badgeText: t("chave necessária", "key required") });
    }

    async function load() {
      if (busy || !v.body.isConnected) return;
      const bbox = host.bbox();
      if (!bbox || !fresh(bbox)) return;
      busy = true;
      try {
        const d = await api(`/api/ship/vessels?${qs({ bbox: bbox.join(",") })}`, { signal: v.signal });
        if (d.key_required) {
          if (!blocked) showKeyRequired(d);
          blocked = true;
          return;
        }
        if (blocked) return v.retail(tails); // key saved meanwhile: rebuild the map
        if (d.offline) {
          blocked = true;
          emptyState(v, "Worker em modo fixtures (offline): SHIP precisa da conexão ao vivo com a AISStream.",
                     "Worker in fixtures (offline) mode: SHIP needs the live AISStream connection.");
          return;
        }
        data = d;
        lastErr = "";
        if (focus) {
          const f = d.vessels.find((x: any) => String(x.mmsi) === focus);
          if (f) { focus = null; select(String(f.mmsi), true); }
        }
        repaint();
        if (selected) select(selected, false);
      } catch (e) {
        if ((e as any)?.name === "AbortError") return;
        lastErr = (e as Error).message;
        paintBanner();
        if (!data) v.status({ badge: "error", badgeText: t("erro", "error") });
      } finally {
        busy = false;
      }
    }

    paintTool();
    paintBanner();
    if (tableOn) host.setTable(true);
    v.setExport(() => tableExport("navios", data?.vessels ?? [], cols));
    await load();
    poller(v, host, 10_000, load);
  },
});
