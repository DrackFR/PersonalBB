// Fundamental tabs of DOE: weekly releases with consensus (API, EIA, Baker Hughes: APIS/ECO10), US LNG cargoes (LNG),
// gas burn and balance (BURN) and world oil and gas statistics (ENST/FDM). Worker energystats.py:
// GET /api/doe/releases|lng|burn|world. Registers no function (doe.ts does).
import { api } from "../api";
import { t } from "../format";
import type { View } from "../types";
import { el, fill, sparkline, table } from "../ui";
import { align, chart, COLORS, n, notes, page, scroll, section, signed, stat, stats, status, wrap, type Prov } from "./energykit";

interface Release { date: string; actual: number | null; consensus: number | null; previous: number | null; surprise?: number | null }
interface ReleaseRow { id: string; name_pt: string; name_en: string; unit: string; last: Release | null;
  next: { date: string; consensus: number | null; previous: number | null } | null; points: [string, number | null, number | null][] }
export interface Releases extends Prov { groups: { id: string; name_pt: string; name_en: string; rows: ReleaseRow[] }[] }
interface Cargo { date: string; terminal: string; country: string; tanker: string | null; mode: string; company: string; bcf: number }
interface Ranked { name: string; bcf: number; cargoes: number; share: number }
interface Lng extends Prov { months: [string, number, number][]; countries: Ranked[]; terminals: Ranked[]; cargoes: Cargo[]; last_month: string | null }
interface Balance { id: string; name_pt: string; name_en: string; unit: string; month: string; last: number; y_chg: number | null;
  next_year: number | null; points: [string, number][] }
interface OilRow { area: string; month: string; production?: number; exports?: number; imports?: number; refinery_intake?: number; stocks?: number;
  prod_y_pct: number | null }
interface GasRow { area: string; month: string; production?: number; demand?: number; lng_exports?: number; lng_imports?: number;
  pipe_exports?: number; pipe_imports?: number; prod_y_pct: number | null }

const name = (r: { name_pt: string; name_en: string }) => t(r.name_pt, r.name_en);

// ------------------------------------------------------------------ weekly releases

const digits = (unit: string) => (unit === "bcf" || unit === "sondas" ? 0 : 2);
const unitName = (unit: string) => (unit === "sondas" ? t("sondas", "rigs") : unit === "mi bbl" ? t("mi bbl", "M bbl") : unit);

/** The table of one group of releases; `pick` draws a series. */
function releaseTable(rows: ReleaseRow[], pick: (r: ReleaseRow) => void) {
  return scroll(table<ReleaseRow>(rows, [
    { key: "name", label: t("Número", "Figure"), fmt: (_, r) => name(r), raw: (r) => name(r) },
    { key: "unit", label: t("Unidade", "Unit"), fmt: (x) => unitName(x) },
    { key: "date", label: t("Publicado", "Released"), fmt: (_, r) => r.last?.date ?? "—", raw: (r) => r.last?.date ?? null },
    { key: "actual", label: t("Divulgado", "Actual"), num: true, fmt: (_, r) => n(r.last?.actual, digits(r.unit)), raw: (r) => r.last?.actual ?? null },
    { key: "consensus", label: t("Consenso", "Consensus"), num: true, fmt: (_, r) => n(r.last?.consensus, digits(r.unit)), raw: (r) => r.last?.consensus ?? null },
    { key: "surprise", label: t("Surpresa", "Surprise"), num: true, headTitle: t("Divulgado menos consenso (calculado aqui)", "Actual minus consensus (computed here)"),
      fmt: (_, r) => el("span", { class: "nrg-calc" }, signed(r.last?.surprise, digits(r.unit))), raw: (r) => r.last?.surprise ?? null },
    { key: "previous", label: t("Anterior", "Previous"), num: true, fmt: (_, r) => n(r.last?.previous, digits(r.unit)), raw: (r) => r.last?.previous ?? null },
    { key: "next", label: t("Próximo", "Next"), fmt: (_, r) => r.next?.date ?? "—", raw: (r) => r.next?.date ?? null },
    { key: "next_cons", label: t("Consenso próximo", "Next consensus"), num: true, fmt: (_, r) => n(r.next?.consensus, digits(r.unit)), raw: (r) => r.next?.consensus ?? null },
    { key: "points", label: t("52 semanas", "52 weeks"), fmt: (_, r) => sparkline(r.points.slice(-52).map((p) => p[1]).filter((x): x is number => x != null), 90, 18), raw: () => null },
  ], { onRow: pick }));
}

function releaseChart(r: ReleaseRow) {
  return section(`${name(r)} (${unitName(r.unit)}) — ${t("divulgado contra consenso", "actual against consensus")}`,
    chart({ labels: r.points.map((p) => p[0]), digits: digits(r.unit), lines: [
      { name: t("divulgado", "actual"), color: COLORS[0], values: r.points.map((p) => p[1]) },
      { name: t("consenso", "consensus"), color: COLORS[3], values: r.points.map((p) => p[2]), dash: "5 4" }] }));
}

/** Releases of the chosen groups with their chart host; loads itself (used under the calendar and the rig screens). */
export function releasesPanel(v: View, groups: string[]): HTMLElement {
  const box = el("div", { class: "nrg-sec" }, el("div", { class: "nrg-note" }, t("carregando os boletins semanais…", "loading the weekly releases…")));
  void api<Releases>("/api/doe/releases", { signal: v.signal, timeoutMs: 180_000 }).then((d) => {
    const host = el("div", {});
    fill(box, ...d.groups.filter((g) => groups.includes(g.id)).map((g) => section(name(g), releaseTable(g.rows, (r) => fill(host, releaseChart(r))))),
      host, notes(d, t(`Consenso e divulgado: calendário do TradingView`, `Consensus and actual: TradingView calendar`)));
  }).catch((e) => { if (!v.signal.aborted) fill(box, el("div", { class: "empty" }, String((e as Error).message ?? e))); });
  return box;
}

export async function releasesTab(v: View) {
  await page<Releases>(v, "API · EIA · Baker Hughes", "/api/doe/releases", (d) => {
    const host = el("div", {});
    const pick = (r: ReleaseRow) => fill(host, releaseChart(r));
    wrap(v,
      el("div", { class: "nrg-note" }, t("Boletim do API (terça), relatórios da EIA (quarta e quinta) e sondas Baker Hughes (sexta): divulgado, consenso e anterior. Clique numa linha para o gráfico.",
        "The API bulletin (Tuesday), the EIA reports (Wednesday and Thursday) and Baker Hughes rigs (Friday): actual, consensus and previous. Click a row to chart it.")),
      host,
      ...d.groups.map((g) => section(name(g), releaseTable(g.rows, pick))),
      notes(d, t("Números e consenso como o calendário econômico do TradingView publica; o boletim completo do API é pago",
        "Figures and consensus as TradingView's economic calendar publishes them; the full API bulletin is paid")));
    const first = d.groups.flatMap((g) => g.rows).find((r) => r.id === "api_crude" || r.id === "eia_crude");
    if (first) pick(first);
    status(v, d, 24 * 60, t("boletins semanais e consenso", "weekly releases and consensus"));
    v.setExport(() => ({ name: "boletins_energia", header: ["id", "name", "date", "actual", "consensus", "surprise", "previous", "next", "next_consensus"],
      rows: d.groups.flatMap((g) => g.rows).map((r) => [r.id, name(r), r.last?.date, r.last?.actual, r.last?.consensus, r.last?.surprise, r.last?.previous,
        r.next?.date, r.next?.consensus]) }));
  });
}

// ------------------------------------------------------------------ LNG cargoes

export async function lngTab(v: View) {
  await page<Lng>(v, "DOE", "/api/doe/lng", (d) => {
    const last = d.months[d.months.length - 1];
    const ranked = (rows: Ranked[], label: string) => scroll(table<Ranked>(rows, [
      { key: "name", label },
      { key: "bcf", label: "Bcf", num: true, fmt: (x) => n(x, 1) },
      { key: "cargoes", label: t("Cargas", "Cargoes"), num: true },
      { key: "share", label: "%", num: true, fmt: (x) => el("span", { class: "nrg-calc" }, n(x, 1)) },
    ]), "tall");
    wrap(v,
      stats(
        stat(t("Último mês publicado", "Latest month published"), d.last_month ?? "—"),
        last ? stat(t("Exportado no mês", "Exported in the month"), `${n(last[1], 1)} Bcf`) : null,
        last ? stat(t("Carregamentos por navio", "Cargoes by vessel"), n(last[2], 0)) : null),
      d.months.length ? section(t("Exportações de GNL dos EUA por mês", "US LNG exports by month"),
        el("div", { class: "nrg-two" },
          chart({ labels: d.months.map((m) => m[0]), digits: 0, lines: [{ name: "Bcf", color: COLORS[0], values: d.months.map((m) => m[1]) }] }),
          chart({ labels: d.months.map((m) => m[0]), digits: 0, lines: [{ name: t("cargas", "cargoes"), color: COLORS[1], values: d.months.map((m) => m[2]) }] }))) : null,
      el("div", { class: "nrg-two" },
        section(t("Destinos (12 meses)", "Destinations (12 months)"), ranked(d.countries, t("País", "Country"))),
        section(t("Terminais (12 meses)", "Terminals (12 months)"), ranked(d.terminals, "Terminal"))),
      section(t("Carregamentos (mais recentes)", "Cargoes (most recent)"),
        scroll(table<Cargo>(d.cargoes, [
          { key: "date", label: t("Partida", "Departure") },
          { key: "tanker", label: t("Navio", "Tanker"), fmt: (x) => x ?? "—" },
          { key: "terminal", label: "Terminal" },
          { key: "country", label: t("Destino", "Destination") },
          { key: "company", label: t("Exportador", "Exporter") },
          { key: "bcf", label: "Bcf", num: true, fmt: (x) => n(x, 2) },
        ]), "tall")),
      notes(d, t("Carregamentos informados ao DOE, publicados com cerca de três meses de defasagem; posição de navios em tempo real é dado pago. Preço asiático: JKM em NATG",
        "Cargoes reported to the DOE, published about three months late; live tanker positions are paid data. Asian price: JKM in NATG")));
    status(v, d, 31 * 24 * 60, t("carregamentos de GNL", "LNG cargoes"));
    v.setExport(() => ({ name: "lng_cargoes", header: ["date", "tanker", "terminal", "country", "company", "bcf"],
      rows: d.cargoes.map((c) => [c.date, c.tanker, c.terminal, c.country, c.company, c.bcf]) }));
  });
}

// ------------------------------------------------------------------ gas burn and balance

const balanceTable = (rows: Balance[], pick: (r: Balance) => void) => scroll(table<Balance>(rows, [
  { key: "name", label: t("Série", "Series"), fmt: (_, r) => name(r), raw: (r) => name(r) },
  { key: "last", label: t("Último", "Last"), num: true, fmt: (x) => el("span", { class: "nrg-calc" }, n(x, 2)) },
  { key: "unit", label: t("Unidade", "Unit") },
  { key: "month", label: t("Mês", "Month") },
  { key: "y_chg", label: "Δ 12M", num: true, fmt: (x) => signed(x, 2) },
  { key: "next_year", label: t("Um ano à frente (prev.)", "A year ahead (fcst)"), num: true, fmt: (x) => el("span", { class: "nrg-calc" }, n(x, 2)) },
  { key: "points", label: t("Histórico e previsão", "History and forecast"), fmt: (_, r) => sparkline(r.points.map((p) => p[1]), 90, 18), raw: () => null },
], { onRow: pick }));

/** One series: history solid, forecast dashed. */
function balanceChart(r: Balance, from: string | null) {
  const cut = from ?? "9999-99";
  return section(`${name(r)} (${r.unit})`, chart({ labels: r.points.map((p) => p[0]), digits: 1, lines: [
    { name: name(r), color: COLORS[0], values: r.points.map((p) => (p[0] < cut ? p[1] : null)) },
    { name: t("previsão EIA", "EIA forecast"), color: COLORS[0], dash: "5 4", values: r.points.map((p) => (p[0] >= cut ? p[1] : null)) }] }));
}

interface Fuel { id: string; group: string; name_pt: string; name_en: string; price: number; unit: string; usd_mmbtu: number; date: string; source: string }

/** Today's physical price of the fuels that get burned, per MMBtu; loads itself. */
function fuelPanel(v: View): HTMLElement {
  const box = el("div", { class: "nrg-sec" }, el("div", { class: "nrg-note" }, t("carregando preços dos combustíveis…", "loading fuel prices…")));
  void api<{ rows: Fuel[] } & Prov>("/api/nrgp/btu", { signal: v.signal, timeoutMs: 180_000 }).then((d) => {
    const burned = d.rows.filter((r) => r.group === "gas" || r.group === "coal" || r.id === "HO_NY" || r.id === "PROPANE");
    fill(box, section(t("Combustíveis de queima: preço físico por MMBtu (futuros marcados no nome)", "Burning fuels: physical price per MMBtu (futures are named as such)"),
      scroll(table<Fuel>(burned, [
        { key: "name", label: t("Combustível", "Fuel"), fmt: (_, r) => name(r), raw: (r) => name(r) },
        { key: "usd_mmbtu", label: "US$/MMBtu", num: true, fmt: (x) => el("span", { class: "nrg-calc" }, n(x, 2)) },
        { key: "price", label: t("Preço", "Price"), num: true, fmt: (x) => n(x, 2) },
        { key: "unit", label: t("Unidade", "Unit") },
        { key: "date", label: t("Data", "Date") },
        { key: "source", label: t("Fonte", "Source") },
      ]))), el("div", { class: "nrg-note" }, t("Gás físico por praça: NATG · todos os combustíveis: BTU · carvão: COAL", "Physical gas by hub: NATG · every fuel: BTU · coal: COAL")));
  }).catch((e) => { if (!v.signal.aborted) fill(box, el("div", { class: "empty" }, String((e as Error).message ?? e))); });
  return box;
}

export async function burnTab(v: View) {
  await page<{ rows: Balance[]; issue: string | null; forecast_from: string | null } & Prov>(v, "EIA STEO", "/api/doe/burn", (d) => {
    const host = el("div", {});
    const pick = (r: Balance) => fill(host, balanceChart(r, d.forecast_from));
    const tiles = ["ngepcon", "ngtcpus", "ngexpus_lng", "ngprpus"].map((id) => d.rows.find((r) => r.id === id)).filter((r): r is Balance => !!r);
    wrap(v,
      stats(...tiles.map((r) => stat(`${name(r)} · ${r.month}`, el("span", { class: "nrg-calc" }, `${n(r.last, 1)} ${r.unit}`), signed(r.y_chg, 1, " 12M")))),
      host,
      section(t("Consumo de gás dos EUA por setor e exportações (queima em usinas primeiro)", "US gas consumption by sector and exports (power burn first)"), balanceTable(d.rows, pick)),
      fuelPanel(v),
      notes(d, t("Médias mensais do Short-Term Energy Outlook: os últimos meses são estimativa, os futuros são previsão da EIA. Medição horária da queima por usina é paga",
        "Monthly averages of the Short-Term Energy Outlook: the latest months are estimates, later ones are EIA forecasts. Hourly plant-level burn is paid data")));
    if (tiles[0]) pick(tiles[0]);
    status(v, d, 31 * 24 * 60, `${t("STEO de", "STEO of")} ${d.issue ?? "—"}`);
    v.setExport(() => {
      const a = align(d.rows.map((r) => r.points));
      return { name: "gas_burn", header: ["month", ...d.rows.map((r) => r.id)], rows: a.labels.map((m, i) => [m, ...a.values.map((s) => s[i])]) };
    });
  });
}

// ------------------------------------------------------------------ world statistics

const COUNTRY = typeof Intl !== "undefined" && "DisplayNames" in Intl ? Intl.DisplayNames : null;
function country(code: string): string {
  try {
    return (COUNTRY && new COUNTRY([t("pt-BR", "en")], { type: "region" }).of(code)) || code;
  } catch {
    return code;
  }
}

export async function worldTab(v: View) {
  await page<{ oil: OilRow[]; gas: GasRow[]; gas_month: string | null; balance: Balance[]; forecast_from: string | null } & Prov>(
    v, "JODI · EIA STEO", "/api/doe/world", (d) => {
      const host = el("div", {});
      const pick = (r: Balance) => fill(host, balanceChart(r, d.forecast_from));
      const num0 = (x: number | undefined) => n(x, 0);
      wrap(v,
        d.balance.length ? section(t("Balanço mundial de petróleo e líquidos (EIA STEO)", "World oil and liquids balance (EIA STEO)"), balanceTable(d.balance, pick), host) : null,
        d.oil.length ? section(t("Petróleo bruto por país (JODI, declarado pelos governos; mil b/d, estoques em mi bbl)", "Crude oil by country (JODI, reported by governments; kb/d, stocks in M bbl)"),
          scroll(table<OilRow>(d.oil, [
            { key: "area", label: t("País", "Country"), fmt: (x) => country(x) },
            { key: "month", label: t("Mês", "Month") },
            { key: "production", label: t("Produção", "Production"), num: true, fmt: num0 },
            { key: "prod_y_pct", label: "12M %", num: true, fmt: (x) => signed(x, 1) },
            { key: "exports", label: t("Exportação", "Exports"), num: true, fmt: num0 },
            { key: "imports", label: t("Importação", "Imports"), num: true, fmt: num0 },
            { key: "refinery_intake", label: t("Refino", "Refinery intake"), num: true, fmt: num0 },
            { key: "stocks", label: t("Estoques", "Stocks"), num: true, fmt: num0 },
          ]), "tall")) : null,
        d.gas.length ? section(`${t("Gás natural por país (JODI, milhões m³ no mês)", "Natural gas by country (JODI, million m³ a month)")} · ${d.gas_month ?? "—"}`,
          scroll(table<GasRow>(d.gas, [
            { key: "area", label: t("País", "Country"), fmt: (x) => country(x) },
            { key: "month", label: t("Mês", "Month") },
            { key: "production", label: t("Produção", "Production"), num: true, fmt: num0 },
            { key: "prod_y_pct", label: "12M %", num: true, fmt: (x) => signed(x, 1) },
            { key: "demand", label: t("Demanda", "Demand"), num: true, fmt: num0 },
            { key: "lng_exports", label: t("GNL exp.", "LNG exp."), num: true, fmt: num0 },
            { key: "lng_imports", label: t("GNL imp.", "LNG imp."), num: true, fmt: num0 },
            { key: "pipe_exports", label: t("Duto exp.", "Pipe exp."), num: true, fmt: num0 },
            { key: "pipe_imports", label: t("Duto imp.", "Pipe imp."), num: true, fmt: num0 },
          ]), "tall")) : null,
        notes(d, t("Cada país declara no próprio ritmo: veja o mês de cada linha. Fundamentos agrícolas: AGRI; fluxos de gás: GFLOW",
          "Each country reports at its own pace: check the month of each row. Agricultural fundamentals: AGRI; gas flows: GFLOW")));
      status(v, d, 31 * 24 * 60, t("estatísticas mundiais de energia", "world energy statistics"));
      v.setExport(() => ({ name: "energia_mundo", header: ["country", "month", "production_kbd", "exports", "imports", "refinery_intake", "stocks"],
        rows: d.oil.map((r) => [country(r.area), r.month, r.production, r.exports, r.imports, r.refinery_intake, r.stocks]) }));
    });
}

// ------------------------------------------------------------------ refinery incidents (REFO)

interface Incident { id: string; date: string | null; time: string | null; company: string | null; city: string | null; state: string | null;
  refinery: string | null; unit: string | null; kind: string; cause: string | null; unit_cap: number | null; unit_measure: string | null;
  description: string }
interface Plant { refinery: string; state: string; crude_bpd: number | null; n: number; fires: number; units: string[]; last: string | null; last_kind: string }
interface Offline { refinery: string; state: string | null; unit: string; kind: string; start: string; reports: number; status: string;
  offline_bpd: number | null; capacity: number | null; measure: string | null; return_date: string | null; return_source: string | null;
  expected: string | null; expected_days: number | null; days_out: number | null; lost_barrels: number | null; url: string | null }
interface Turnaround { company: string; ticker: string; refinery: string | null; units: string[]; status: string; window: string; start: string;
  end: string; days: number | null; capacity_bpd: number | null; crude_bpd: number | null; text: string; filed: string; url: string | null }
interface Outages extends Prov { days: number; rows: Incident[]; unmatched: Incident[]; refineries: Plant[]; capacity_year: number | null;
  incidents: Offline[]; offline: { crude_bpd: number; secondary_bpd: number; units: number; by_padd: Record<string, number> };
  turnarounds: Turnaround[]; turnaround_filings: number | null; turnaround_now_bpd: number;
  headlines: { date: string | null; title: string; url: string | null; domain: string | null }[]; notes: { pt: string; en: string } }

const UNIT_NAMES: Record<string, [string, string]> = {
  fcc: ["Craqueamento (FCC)", "Cat cracker (FCC)"], coker: ["Coqueamento", "Coker"], hydrocracker: ["Hidrocraqueamento", "Hydrocracker"],
  hydrotreater: ["Hidrotratamento", "Hydrotreater"], reformer: ["Reforma", "Reformer"], alky: ["Alquilação", "Alkylation"],
  vacuum: ["Destilação a vácuo", "Vacuum distillation"], crude: ["Destilação atmosférica", "Crude unit"], sru: ["Recuperação de enxofre", "Sulfur recovery"],
  hydrogen: ["Hidrogênio", "Hydrogen"], boiler: ["Caldeira / energia", "Boiler / power"], tank: ["Tanque", "Tank"], flare: ["Tocha (flare)", "Flare"],
};
const KIND_NAMES: Record<string, [string, string]> = {
  fire: ["incêndio", "fire"], shutdown: ["parada", "shutdown"], upset: ["falha / queima", "upset / flaring"],
  maintenance: ["manutenção / partida", "maintenance / start-up"], release: ["vazamento", "release"],
};
const OFFLINE_STATUS: Record<string, [string, string]> = {
  open: ["sem retorno relatado", "no return reported"], expected: ["retorno previsto", "return expected"],
  back: ["voltou", "back"], unknown: ["sem informação", "unknown"],
};
const PLAN_STATUS: Record<string, [string, string]> = {
  planned: ["programada", "planned"], moved: ["remarcada", "moved"], completed: ["concluída", "completed"],
};
const unitLabel = (id: string | null) => (id && UNIT_NAMES[id] ? t(...UNIT_NAMES[id]) : "—");
const kbd = (x: number | null) => (x == null ? "—" : el("span", { class: "nrg-calc" }, n(x / 1000, 0)));
const kindLabel = (id: string) => (KIND_NAMES[id] ? t(...KIND_NAMES[id]) : id);
const titled = (s: string | null) => (s ? s.toLowerCase().replace(/(^|[\s-])\p{L}/gu, (c) => c.toUpperCase()) : "");

let outageDays = 90;

export async function outagesTab(v: View) {
  await page<Outages>(v, "US Coast Guard NRC · EIA", `/api/doe/outages?days=${outageDays}`, (d) => {
    const place = (r: Incident) => r.refinery ?? `${r.company ?? "—"} — ${titled(r.city)} ${r.state ?? ""}`;
    const events = (rows: Incident[]) => scroll(table<Incident>(rows, [
      { key: "date", label: t("Data", "Date"), fmt: (x) => x ?? "—" },
      { key: "refinery", label: t("Refinaria", "Refinery"), fmt: (_, r) => place(r), raw: (r) => place(r) },
      { key: "kind", label: t("Evento", "Event"), fmt: (x) => el("span", { class: x === "fire" || x === "shutdown" ? "nrg-down" : "" }, kindLabel(x)), raw: (r) => kindLabel(r.kind) },
      { key: "unit", label: t("Unidade", "Unit"), fmt: (x) => unitLabel(x), raw: (r) => unitLabel(r.unit) },
      { key: "unit_cap", label: t("Capacidade da unidade", "Unit capacity"), num: true,
        headTitle: t("Capacidade nominal (EIA) da unidade citada no relato, não o volume parado", "Nameplate capacity (EIA) of the unit named, not the volume offline"),
        fmt: (x, r) => (x == null ? "—" : el("span", { class: "nrg-calc" }, `${n(x, 0)} ${r.unit_measure ?? ""}`)) },
      { key: "description", label: t("Relato (inglês, como registrado)", "Report (as filed)"),
        fmt: (x: string, r) => el("span", { title: `NRC ${r.id}${r.time ? " · " + r.time : ""}\n${x}` }, x.length > 110 ? `${x.slice(0, 110)}…` : x) },
    ]), "tall");
    const fires = d.rows.filter((r) => r.kind === "fire").length;
    const stops = d.rows.filter((r) => r.kind === "shutdown" || r.kind === "upset").length;
    const down = d.incidents.filter((r) => r.kind !== "upset" || r.return_date || r.expected);
    const offline = () => scroll(table<Offline>(down, [
      { key: "start", label: t("Início", "Start") },
      { key: "refinery", label: t("Refinaria", "Refinery") },
      { key: "unit", label: t("Unidade", "Unit"), fmt: (x) => unitLabel(x), raw: (r) => unitLabel(r.unit) },
      { key: "kind", label: t("Evento", "Event"), fmt: (x) => kindLabel(x), raw: (r) => kindLabel(r.kind) },
      { key: "offline_bpd", label: t("Fora agora (mil b/d, est.)", "Offline now (kb/d, est.)"), num: true,
        headTitle: t("Capacidade nominal (EIA) da unidade após incêndio ou parada: teto estimado, não medido", "EIA nameplate of the unit after a fire or shutdown: an estimated upper bound, not measured"),
        fmt: (x) => kbd(x) },
      { key: "status", label: t("Situação", "Status"), fmt: (x: string) => (OFFLINE_STATUS[x] ? t(...OFFLINE_STATUS[x]) : x), raw: (r) => r.status },
      { key: "return_date", label: t("Retorno", "Return"), raw: (r) => r.return_date ?? r.expected ?? "",
        fmt: (x, r) => {
          if (x) return el("span", { title: r.return_source ?? "" }, `${x} · ${r.days_out} ${t("dias", "days")}`);
          if (!r.expected) return "—";
          const said = r.expected.length > 80 ? `${r.expected.slice(0, 80)}…` : r.expected;
          return r.url ? el("a", { href: r.url, target: "_blank", rel: "noreferrer noopener", title: r.expected }, said) : el("span", { title: r.expected }, said);
        } },
      { key: "lost_barrels", label: t("Perda (mil bbl, teto)", "Lost (k bbl, max)"), num: true, fmt: (x) => kbd(x) },
    ]), "tall");
    const turnarounds = () => scroll(table<Turnaround>(d.turnarounds, [
      { key: "window", label: t("Quando", "When"), raw: (r) => r.start },
      { key: "refinery", label: t("Refinaria", "Refinery"), fmt: (x, r) => x ?? `${r.ticker} · ${t("sem refinaria citada", "no refinery named")}`, raw: (r) => r.refinery ?? r.ticker },
      { key: "units", label: t("Unidades", "Units"), fmt: (x: string[]) => x.map((u) => unitLabel(u)).join(", ") || "—", raw: (r) => r.units.join(" ") },
      { key: "status", label: t("Situação", "Status"), fmt: (x: string) => (PLAN_STATUS[x] ? t(...PLAN_STATUS[x]) : x), raw: (r) => r.status },
      { key: "days", label: t("Dias", "Days"), num: true, fmt: (x) => x ?? "—" },
      { key: "capacity_bpd", label: t("Capacidade (mil b/d)", "Capacity (kb/d)"), num: true,
        headTitle: t("Capacidade nominal (EIA) das unidades citadas nesta refinaria", "EIA nameplate of the units named at this refinery"), fmt: (x) => kbd(x) },
      { key: "text", label: t("O que a empresa escreveu", "What the company wrote"),
        fmt: (x: string, r) => {
          const said = x.length > 120 ? `${x.slice(0, 120)}…` : x;
          return r.url ? el("a", { href: r.url, target: "_blank", rel: "noreferrer noopener", title: x }, said) : el("span", { title: x }, said);
        } },
      { key: "filed", label: "8-K", fmt: (x, r) => `${r.ticker} ${x}` },
    ]), "tall");
    wrap(v,
      el("div", { class: "nrg-bar" }, el("div", { class: "seg" }, ...[30, 90, 365].map((days) =>
        el("button", { type: "button", class: days === outageDays ? "on" : "", onclick: () => { outageDays = days; void outagesTab(v); } },
          days === 365 ? t("12 meses", "12 months") : t(`${days} dias`, `${days} days`))))),
      stats(
        stat(t("Relatos em refinarias", "Refinery reports"), n(d.rows.length, 0), t(`últimos ${d.days} dias`, `last ${d.days} days`)),
        stat(t("Refinarias com relato", "Refineries with reports"), n(d.refineries.length, 0)),
        stat(t("Incêndios", "Fires"), n(fires, 0)),
        stat(t("Falhas e paradas", "Upsets and shutdowns"), n(stops, 0)),
        stat(t("Destilação fora (est.)", "Crude units offline (est.)"), el("span", { class: "nrg-calc" }, `${n(d.offline.crude_bpd / 1000, 0)} ${t("mil b/d", "kb/d")}`)),
        stat(t("Outras unidades fora (est.)", "Other units offline (est.)"), el("span", { class: "nrg-calc" }, `${n(d.offline.secondary_bpd / 1000, 0)} ${t("mil b/d", "kb/d")}`),
          t(`${d.offline.units} unidades`, `${d.offline.units} units`))),
      down.length ? section(t("Volume fora e retorno (estimativa)", "Offline volume and return (estimate)"), offline()) : null,
      d.turnarounds.length ? section(t(`Paradas programadas anunciadas pelas refinadoras (${d.turnaround_filings ?? 0} 8-K lidos)`,
        `Planned turnarounds announced by refiners (${d.turnaround_filings ?? 0} 8-Ks read)`), turnarounds()) : null,
      d.refineries.length ? section(`${t("Por refinaria", "By refinery")} · ${t("capacidade EIA", "EIA capacity")} ${d.capacity_year ?? "—"}`,
        scroll(table<Plant>(d.refineries, [
          { key: "refinery", label: t("Refinaria", "Refinery") },
          { key: "state", label: t("Estado", "State") },
          { key: "crude_bpd", label: t("Destilação (mil b/d)", "Crude capacity (kb/d)"), num: true, fmt: (x) => n(x == null ? null : x / 1000, 0) },
          { key: "n", label: t("Relatos", "Reports"), num: true },
          { key: "fires", label: t("Incêndios", "Fires"), num: true },
          { key: "units", label: t("Unidades citadas", "Units named"), fmt: (x: string[]) => x.map((u) => unitLabel(u)).join(", ") || "—", raw: (r) => r.units.join(" ") },
          { key: "last", label: t("Último", "Latest"), fmt: (x, r) => `${x ?? "—"} · ${kindLabel(r.last_kind)}` },
        ]))) : null,
      section(t("Relatos por data", "Reports by date"), d.rows.length ? events(d.rows)
        : el("div", { class: "nrg-note" }, t("Nenhum relato de refinaria no período.", "No refinery report in the period."))),
      d.headlines.length ? section(t("Manchetes sobre paradas e manutenção (GDELT, EUA, 1 mês)", "Outage and maintenance headlines (GDELT, US, 1 month)"),
        scroll(table<Outages["headlines"][number]>(d.headlines, [
          { key: "date", label: t("Data", "Date"), fmt: (x) => x ?? "—" },
          { key: "title", label: t("Manchete", "Headline"), fmt: (x: string, r) => (r.url ? el("a", { href: r.url, target: "_blank", rel: "noreferrer noopener" }, x) : x) },
          { key: "domain", label: t("Fonte", "Source"), fmt: (x) => x ?? "—" },
        ]))) : null,
      d.unmatched.length ? section(`${t("Sem refinaria identificada na lista da EIA", "Not matched to a refinery on the EIA list")} (${d.unmatched.length})`, events(d.unmatched)) : null,
      el("div", { class: "nrg-note" }, t(d.notes.pt, d.notes.en)),
      notes(d, t("Fonte: relatos ao National Response Center (arquivo semanal) e EIA Refinery Capacity Report", "Source: National Response Center reports (weekly file) and the EIA Refinery Capacity Report")));
    status(v, d, 7 * 24 * 60, t("incidentes em refinarias dos EUA", "US refinery incidents"));
    v.setExport(() => ({ name: "refinarias_incidentes", header: ["id", "date", "time", "refinery", "company", "city", "state", "kind", "unit", "unit_capacity", "cause", "description"],
      rows: [...d.rows, ...d.unmatched].map((r) => [r.id, r.date, r.time, r.refinery, r.company, r.city, r.state, r.kind, r.unit, r.unit_cap, r.cause, r.description]) }));
  });
}
