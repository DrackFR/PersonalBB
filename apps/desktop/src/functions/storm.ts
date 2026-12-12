// STORM: active hurricanes and natural events near large energy assets. Worker stormwatch.py: GET /api/storm.
//   STORM [EVENTOS|ATIVOS]    GCAS
import { register } from "../command";
import { t } from "../format";
import type { View } from "../types";
import { el, table } from "../ui";
import { n, notes, page, scroll, section, stat, stats, status, tabBar, tabFromTails, wrap, type Prov, type Tab } from "./energykit";

interface Near { name_pt: string; name_en: string; kind: string; km: number }
interface Storm { id: string; name: string; class: string | null; kt: number | null; hpa: number | null; lat: number; lon: number; moving_deg: number | null; moving_kt: number | null; updated: string | null; near: Near[] }
interface Event { id: string; title: string; kind: string; lat: number; lon: number; date: string; magnitude: number | null; unit: string | null; near: Near[] }
interface Asset { name_pt: string; name_en: string; kind: string; lat: number; lon: number; events: { title: string; kind: string; km: number }[] }
interface Data { storms: Storm[]; nhc_ok: boolean; events: Event[]; counts: Record<string, number>; assets: Asset[] }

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
        section(t("Eventos perto de ativos e tempestades severas (NASA EONET)", "Events near assets and severe storms (NASA EONET)"),
          scroll(table<Event>(d.events, [
            { key: "date", label: t("Data", "Date") },
            { key: "kind", label: t("Tipo", "Type"), fmt: (x) => kind(KINDS, x) },
            { key: "title", label: t("Evento", "Event") },
            { key: "magnitude", label: t("Magnitude", "Magnitude"), num: true, fmt: (x, r) => (x == null ? "—" : `${n(x, 0)} ${r.unit ?? ""}`) },
            { key: "near", label: t("Ativos perto", "Assets nearby"), fmt: (_, r) => el("span", { class: "nrg-calc" }, nearText(r.near)), raw: (r) => r.near.length },
          ]), "tall")),
        notes(d, t("Distância ao último ponto informado: diz o que está perto, não o que foi danificado; não usa a trajetória prevista", "Distance to the last reported position: it says what is near, not what was damaged; no forecast track is used")));
    } else {
      wrap(v, head,
        section(t("Grandes ativos de energia e os eventos ao redor", "Large energy assets and the events around them"),
          scroll(table<Asset>(d.assets, [
            { key: "name", label: t("Ativo", "Asset"), fmt: (_, r) => t(r.name_pt, r.name_en), raw: (r) => t(r.name_pt, r.name_en) },
            { key: "kind", label: t("Tipo", "Type"), fmt: (x) => kind(ASSET_KINDS, x) },
            { key: "lat", label: "Lat", num: true, fmt: (x) => n(x, 1) }, { key: "lon", label: "Lon", num: true, fmt: (x) => n(x, 1) },
            { key: "events", label: t("Eventos perto", "Events nearby"), raw: (r) => r.events.length,
              fmt: (_, r) => el("span", { class: "nrg-calc" }, r.events.slice(0, 4).map((e) => `${e.title} (${e.km} km)`).join(" · ") || "—") },
          ]))),
        notes(d, t("Lista fixa e pequena, com coordenadas aproximadas (bacias são um ponto). Ativos por empresa: <ticker> CO2 e MAP", "A small static list with approximate coordinates (basins are one point). Assets by company: <ticker> CO2 and MAP")));
    }
    status(v, d, 30, t("ciclones (NHC) e eventos naturais (EONET)", "cyclones (NHC) and natural events (EONET)"));
    v.setExport(() => ({ name: "ativos_expostos", header: ["asset", "type", "lat", "lon", "events"],
      rows: d.assets.map((a) => [t(a.name_pt, a.name_en), a.kind, a.lat, a.lon, a.events.map((e) => `${e.title} (${e.km} km)`).join("; ")]) }));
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
  title: ["Ativos de energia e exposição ambiental", "Energy assets and environmental exposure"],
  usage: "GCAS",
  examples: ["GCAS"],
  help: [
    "Grandes ativos físicos de energia e os ciclones, incêndios, vulcões e enchentes abertos ao redor de cada um. Abre a aba de ativos do STORM.",
    "Large physical energy assets and the open cyclones, wildfires, volcanoes and floods around each. Opens the assets tab of STORM.",
  ],
  render: (v) => screen(v, "assets"),
});
