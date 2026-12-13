// STORM: active hurricanes (with their forecast positions) and natural events near large energy assets.
// GCAS: power plants, US emitting facilities or one company's assets, placed against the same hazards.
// Worker stormwatch.py: GET /api/storm, /api/gcas, /api/gcas/<ticker>.
//   STORM [EVENTOS|ATIVOS]    [ticker] GCAS [INDUSTRIA] [ISO3|ALL]
import { qs } from "../api";
import { register } from "../command";
import { t } from "../format";
import type { View } from "../types";
import { el, table } from "../ui";
import { n, notes, page, scroll, section, stat, stats, status, tabBar, tabFromTails, wrap, type Prov, type Tab } from "./energykit";

interface Near { name_pt: string; name_en: string; kind: string; km: number }
interface Storm { id: string; name: string; class: string | null; kt: number | null; hpa: number | null; lat: number; lon: number; moving_deg: number | null; moving_kt: number | null; updated: string | null; near: Near[] }
interface Event { id: string; title: string; kind: string; lat: number; lon: number; date: string; magnitude: number | null; unit: string | null; near: Near[] }
interface Threat { storm: string; km: number; tau: number | null }
interface Asset { name_pt: string; name_en: string; kind: string; lat: number; lon: number; events: { title: string; kind: string; km: number }[]; forecast: Threat[] }
interface Forecast { storm: string; type: string | null; advisory: string | null; points: { tau: number | null; lat: number; lon: number; kt: number | null; valid: string | null }[] }
interface Data { storms: Storm[]; nhc_ok: boolean; events: Event[]; counts: Record<string, number>; assets: Asset[]; forecast: Forecast[] }
interface Site { name: string; country: string | null; type: string | null; lat: number; lon: number; mw?: number; co2e_t?: number | null; owner?: string | null;
  from?: string; events: { title: string; kind: string; km: number }[]; forecast: Threat[] }
interface Gcas { layer?: string; country?: string; fuel?: string | null; countries?: string[]; types?: string[]; ticker?: string; name?: string | null;
  weight: "mw" | "co2e_t"; unit: string; summary: { sites: number; exposed: number; total: number; exposed_total: number;
    by_type: { type: string; sites: number; exposed: number; total: number; exposed_total: number }[] }; rows: Site[]; forecast: Forecast[] }

const TABS: Tab[] = [
  { id: "events", tails: ["EVENTOS", "EVENTS"], pt: "Tempestades e eventos", en: "Storms and events" },
  { id: "assets", tails: ["ATIVOS", "ASSETS"], pt: "Ativos expostos", en: "Exposed assets" },
];
const KINDS: Record<string, [string, string]> = {
  hurricane: ["ciclone", "cyclone"], severeStorms: ["tempestade", "storm"], wildfires: ["incêndio", "wildfire"], volcanoes: ["vulcão", "volcano"],
  floods: ["enchente", "flood"], earthquakes: ["terremoto", "earthquake"], drought: ["seca", "drought"], landslides: ["deslizamento", "landslide"],
  snow: ["neve", "snow"], tempExtremes: ["temperatura extrema", "extreme temperature"], dustHaze: ["poeira", "dust"], manmade: ["humano", "man-made"],
  waterColor: ["cor da água", "water colour"],
};
const ASSET_KINDS: Record<string, [string, string]> = { oil: ["petróleo", "oil"], gas: ["gás", "gas"], lng: ["GNL", "LNG"], refinery: ["refino", "refining"],
  power: ["energia elétrica", "power"], chokepoint: ["passagem marítima", "chokepoint"] };
const kind = (map: Record<string, [string, string]>, k: string) => (map[k] ? t(...map[k]) : k);
const threatText = (rows: Threat[]) => rows.map((x) => `${x.storm} ${x.km} km${x.tau == null ? "" : ` (+${x.tau} h)`}`).join(" · ") || "—";
const nearText = (near: Near[]) => near.map((a) => `${t(a.name_pt, a.name_en)} (${a.km} km)`).join(" · ") || "—";

async function screen(v: View, start: string) {
  const tab = tabFromTails(TABS, v.ctx.tails, start);
  tabBar(v, TABS, tab);
  await page<Data & Prov>(v, "NHC · EONET", "/api/storm", (d) => {
    const exposed = d.assets.filter((a) => a.events.length);
    const head = stats(
      stat(t("Ciclones ativos (NHC)", "Active cyclones (NHC)"), d.nhc_ok ? String(d.storms.length) : "—", t("Atlântico e Pacífico", "Atlantic and Pacific")),
      stat(t("Ativos com evento perto", "Assets with an event nearby"), `${exposed.length} / ${d.assets.length}`),
      ...Object.entries(d.counts).map(([k, c]) => stat(`${kind(KINDS, k)} (${t("abertos", "open")})`, n(c, 0))));
    if (tab === "events") {
      wrap(v, head,
        section(t("Ciclones ativos", "Active cyclones"),
          d.storms.length ? scroll(table<Storm>(d.storms, [
            { key: "name", label: t("Nome", "Name") }, { key: "class", label: t("Tipo", "Type") },
            { key: "kt", label: t("Vento (nós)", "Wind (kt)"), num: true, fmt: (x) => n(x, 0) },
            { key: "hpa", label: "hPa", num: true, fmt: (x) => n(x, 0) },
            { key: "lat", label: "Lat", num: true, fmt: (x) => n(x, 1) }, { key: "lon", label: "Lon", num: true, fmt: (x) => n(x, 1) },
            { key: "near", label: t("Ativos perto", "Assets nearby"), fmt: (_, r) => el("span", { class: "nrg-calc" }, nearText(r.near)), raw: (r) => r.near.length },
            { key: "updated", label: t("Atualizado", "Updated") },
          ])) : el("div", { class: "empty" }, d.nhc_ok ? t("Nenhum ciclone ativo no Atlântico ou no Pacífico agora.", "No active Atlantic or Pacific cyclone now.") : t("O NHC não respondeu.", "The NHC did not answer."))),
        d.forecast.length ? section(t("Posições previstas (NHC)", "Forecast positions (NHC)"),
          scroll(table(d.forecast.flatMap((f) => f.points.map((p) => ({ storm: f.storm, ...p }))), [
            { key: "storm", label: t("Ciclone", "Cyclone") }, { key: "tau", label: t("Horas à frente", "Hours ahead"), num: true },
            { key: "valid", label: t("Válido em", "Valid at") }, { key: "lat", label: "Lat", num: true, fmt: (x: number) => n(x, 1) },
            { key: "lon", label: "Lon", num: true, fmt: (x: number) => n(x, 1) }, { key: "kt", label: t("Vento (nós)", "Wind (kt)"), num: true, fmt: (x: number | null) => n(x, 0) },
          ]), "tall")) : null,
        section(t("Eventos perto de ativos e tempestades severas (NASA EONET)", "Events near assets and severe storms (NASA EONET)"),
          scroll(table<Event>(d.events, [
            { key: "date", label: t("Data", "Date") },
            { key: "kind", label: t("Tipo", "Type"), fmt: (x) => kind(KINDS, x) },
            { key: "title", label: t("Evento", "Event") },
            { key: "magnitude", label: t("Magnitude", "Magnitude"), num: true, fmt: (x, r) => (x == null ? "—" : `${n(x, 0)} ${r.unit ?? ""}`) },
            { key: "near", label: t("Ativos perto", "Assets nearby"), fmt: (_, r) => el("span", { class: "nrg-calc" }, nearText(r.near)), raw: (r) => r.near.length },
          ]), "tall")),
        notes(d, t("Distância ao último ponto informado e, para ciclones, às posições previstas (não ao cone): diz o que está perto, não o que foi danificado",
          "Distance to the last reported position and, for cyclones, to the forecast positions (not the cone): it says what is near, not what was damaged")));
    } else {
      wrap(v, head,
        section(t("Grandes ativos de energia e os eventos ao redor", "Large energy assets and the events around them"),
          scroll(table<Asset>(d.assets, [
            { key: "name", label: t("Ativo", "Asset"), fmt: (_, r) => t(r.name_pt, r.name_en), raw: (r) => t(r.name_pt, r.name_en) },
            { key: "kind", label: t("Tipo", "Type"), fmt: (x) => kind(ASSET_KINDS, x) },
            { key: "lat", label: "Lat", num: true, fmt: (x) => n(x, 1) }, { key: "lon", label: "Lon", num: true, fmt: (x) => n(x, 1) },
            { key: "events", label: t("Eventos perto", "Events nearby"), raw: (r) => r.events.length,
              fmt: (_, r) => el("span", { class: "nrg-calc" }, r.events.slice(0, 4).map((e) => `${e.title} (${e.km} km)`).join(" · ") || "—") },
            { key: "forecast", label: t("Ciclone previsto", "Forecast cyclone"), raw: (r) => r.forecast.length,
              fmt: (_, r) => el("span", { class: "nrg-calc" }, threatText(r.forecast)) },
          ]))),
        notes(d, t("Lista fixa e pequena, com coordenadas aproximadas (bacias são um ponto). Ativos por empresa: <ticker> CO2 e MAP", "A small static list with approximate coordinates (basins are one point). Assets by company: <ticker> CO2 and MAP")));
    }
    status(v, d, 30, t("ciclones (NHC) e eventos naturais (EONET)", "cyclones (NHC) and natural events (EONET)"));
    v.setExport(() => ({ name: "ativos_expostos", header: ["asset", "type", "lat", "lon", "events"],
      rows: d.assets.map((a) => [t(a.name_pt, a.name_en), a.kind, a.lat, a.lon, a.events.map((e) => `${e.title} (${e.km} km)`).join("; ")]) }));
  });
}

async function gcas(v: View) {
  const words = v.ctx.tails.map((x) => x.toUpperCase());
  const layer = words.includes("INDUSTRIA") || words.includes("INDUSTRY") ? "industry" : "power";
  const country = words.find((x) => x === "ALL" || /^[A-Z]{3}$/.test(x)) ?? "";
  // "PETR4 GCAS" reaches a function without a security as its first word
  const sec = v.ctx.security ?? (v.ctx.tails[1] === "US" ? `${v.ctx.tails[0]}.US` : v.ctx.tails.find((x) => /^([A-Z]{4}\d{1,2}|[A-Z0-9]+\.US)$/.test(x)));
  const path = sec ? `/api/gcas/${encodeURIComponent(sec)}` : `/api/gcas?${qs({ layer, country })}`;
  const go = (nextLayer: string, nextCountry: string) => v.retail([nextLayer === "industry" ? "INDUSTRIA" : "USINAS", nextCountry].filter(Boolean));
  await page<Gcas & Prov>(v, sec ? "Climate TRACE · EPA · NHC" : "WRI · EPA · NHC · EONET", path, (d) => {
    const s = d.summary, mw = d.weight === "mw";
    const size = (x: number) => (mw ? `${n(x / 1000, 1)} GW` : `${n(x / 1e6, 1)} Mt`);
    const select = !sec && d.countries && d.countries.length > 1 ? el("select", { class: "field", "aria-label": t("País", "Country"),
      onchange: () => go(layer, (select as unknown as HTMLSelectElement).value) },
      el("option", { value: "ALL", selected: d.country === "ALL" }, t("Todos", "All")), ...d.countries.map((c) => el("option", { value: c, selected: c === d.country }, c))) : null;
    wrap(v,
      sec ? null : el("div", { class: "nrg-conv" },
        el("div", { class: "seg", role: "group" }, ...([["power", t("Usinas", "Power plants")], ["industry", t("Instalações emissoras (EUA)", "Emitting facilities (US)")]] as const).map(([id, label]) =>
          el("button", { type: "button", class: id === layer ? "on" : "", "aria-pressed": String(id === layer), onclick: () => go(id, id === "power" ? country : "") }, label))),
        select ? el("label", {}, t("País", "Country"), select) : null),
      stats(stat(sec ? `${d.name ?? d.ticker}` : t("Locais", "Sites"), n(s.sites, 0), mw ? size(s.total) : `${size(s.total)} CO2e`),
        stat(t("Com evento ou ciclone perto", "With an event or cyclone nearby"), n(s.exposed, 0), size(s.exposed_total))),
      s.by_type.length ? section(t("Exposição por tipo", "Exposure by type"), scroll(table(s.by_type, [
        { key: "type", label: t("Tipo", "Type") }, { key: "sites", label: t("Locais", "Sites"), num: true, fmt: (x: number) => n(x, 0) },
        { key: "exposed", label: t("Expostos", "Exposed"), num: true, fmt: (x: number) => n(x, 0) },
        { key: "total", label: d.unit, num: true, fmt: (x: number) => n(x, 0) },
        { key: "exposed_total", label: `${d.unit} ${t("expostos", "exposed")}`, num: true, fmt: (x: number) => el("span", { class: "nrg-calc" }, n(x, 0)) },
      ]), "tall")) : null,
      d.rows.length ? section(sec ? t("Ativos da empresa", "The company's assets") : t("Locais (expostos primeiro, depois os maiores)", "Sites (exposed first, then the largest)"),
        scroll(table<Site>(d.rows, [
          { key: "name", label: t("Nome", "Name") }, { key: "country", label: t("País", "Country") }, { key: "type", label: t("Tipo", "Type") },
          { key: d.weight, label: d.unit, num: true, fmt: (x: number | null) => n(x ?? null, 0) },
          { key: "lat", label: "Lat", num: true, fmt: (x) => n(x, 2) }, { key: "lon", label: "Lon", num: true, fmt: (x) => n(x, 2) },
          { key: "events", label: t("Eventos perto", "Events nearby"), raw: (r) => r.events.length,
            fmt: (_, r) => el("span", { class: "nrg-calc" }, r.events.map((e) => `${e.title} (${e.km} km)`).join(" · ") || "—") },
          { key: "forecast", label: t("Ciclone previsto", "Forecast cyclone"), raw: (r) => r.forecast.length,
            fmt: (_, r) => el("span", { class: "nrg-calc" }, threatText(r.forecast)) },
        ], { fit: true }), "tall"))
        : el("div", { class: "empty" }, t("Nenhum ativo com coordenadas ligado a esta empresa nas fontes gratuitas. Ver CO2 e MAP.", "No asset with coordinates is linked to this company in the free sources. See CO2 and MAP.")),
      notes(d, t("Perto = raio por tipo de evento (ciclone 600 km, incêndio 100 km…); previsão = posições do NHC a até 300 km. Usinas: base WRI de 2021, só ≥ 300 MW. Calculado aqui; não é avaliação de dano",
        "Near = a radius by event kind (cyclone 600 km, wildfire 100 km…); forecast = NHC positions within 300 km. Plants: WRI's 2021 database, ≥ 300 MW only. Computed here; not a damage assessment")));
    status(v, d, 60, t("ativos e riscos naturais", "assets and natural hazards"));
    v.setExport(() => ({ name: sec ? `ativos_${d.ticker}` : `ativos_${layer}`, header: ["name", "country", "type", d.weight, "lat", "lon", "events", "forecast"],
      rows: d.rows.map((r) => [r.name, r.country, r.type, (r.mw ?? r.co2e_t) as number | null, r.lat, r.lon, r.events.map((e) => `${e.title} (${e.km} km)`).join("; "), threatText(r.forecast)]) }));
  });
}

register({
  name: "STORM",
  title: ["Tempestades e ativos de energia", "Storms and energy assets"],
  aliases: ["STRM"],
  tails: ["EVENTOS", "EVENTS", "ATIVOS", "ASSETS"],
  usage: "STORM [EVENTOS | ATIVOS]",
  examples: ["STORM", "STORM ATIVOS"],
  help: [
    "Ciclones ativos (NOAA NHC) e eventos naturais abertos (NASA EONET) perto de grandes ativos de petróleo, gás, refino, GNL e energia elétrica. As distâncias são calculadas aqui até o último ponto informado; a lista de ativos é fixa e aproximada.",
    "Active cyclones (NOAA NHC) and open natural events (NASA EONET) near large oil, gas, refining, LNG and power assets. Distances are computed here to the last reported position; the asset list is static and approximate.",
  ],
  render: (v) => screen(v, "events"),
});

register({
  name: "GCAS",
  title: ["Ativos físicos e exposição a riscos naturais", "Physical assets and natural-hazard exposure"],
  usage: "[<TICKER>] GCAS [USINAS | INDUSTRIA] [ISO3 | ALL]",
  examples: ["GCAS", "GCAS INDUSTRIA", "PETR4 GCAS"],
  help: [
    "Ativos com coordenadas (usinas de 300 MW ou mais por país, instalações emissoras dos EUA ou os ativos de uma empresa) contra os ciclones e suas posições previstas, incêndios, vulcões e enchentes abertos, com a capacidade ou as emissões expostas.",
    "Assets with coordinates (power plants of 300 MW or more by country, US emitting facilities or one company's assets) against cyclones and their forecast positions, open wildfires, volcanoes and floods, with the capacity or emissions exposed.",
  ],
  render: (v) => gcas(v),
});
