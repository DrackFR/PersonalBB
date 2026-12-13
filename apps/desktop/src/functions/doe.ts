// DOE: EIA weekly petroleum report and gas storage against the five-year range, rotary rigs, refining and the release
// calendar; weekly releases with consensus, LNG cargoes, gas burn and world statistics are in energyfund.ts.
// Worker energystats.py: GET /api/doe/petroleum|series|gas|rigs|refining|calendar (+ releases|lng|burn|world).
//   DOE [PETROLEO|GAS|SONDAS|REFINO|CALENDARIO|BOLETINS|LNG|QUEIMA|MUNDO]
//   REFO  NRGZ  ECO10  APIS  LNG  BURN  ENST  FDM  RIG
import { api, qs } from "../api";
import { register } from "../command";
import { t } from "../format";
import type { View } from "../types";
import { el, fill, sparkline, table } from "../ui";
import {
  align, chart, COLORS, n, notes, page, scroll, section, signed, stat, stats, status, tabBar, tabFromTails, wrap, type Prov, type Tab,
} from "./energykit";
import { burnTab, lngTab, outagesTab, releasesPanel, releasesTab, worldTab } from "./energyfund";

interface Weekly { id: string; group?: string; unit: string; name_pt: string; name_en: string; date: string | null; last: number | null;
  chg_w: number | null; chg_y: number | null; avg5: number | null; min5: number | null; max5: number | null; vs_avg: number | null;
  vs_avg_pct: number | null; chg_w_avg5: number | null; spark: number[] }
interface Balance { id: string; name_pt: string; name_en: string; unit: string; period: string; last: number; y_pct: number | null; points: [string, number][] }
interface Rig { id: string; name_pt: string; name_en: string; month: string | null; last: number | null; chg_m: number | null; chg_y: number | null; y_pct: number | null; points: [string, number][] }
interface Refinery { name: string; uf: string; month: string; m3: number; kbd: number; y_pct: number | null; avg12_kbd: number; spark: number[] }
interface Refining {
  us: { weekly?: [string, number, number | null, number | null, number | null][]; monthly?: [string, number][]; capacity_kbd?: number | null; input_kbd?: number | null };
  br: { refineries: Refinery[]; total: [string, number][]; feed: Record<string, [string, number][]>; url: string | null } | null;
}
interface Release { date: string; time: string; name: string; rule: string; tab: string; days: number }

const TABS: Tab[] = [
  { id: "petroleum", tails: ["PETROLEO", "OIL", "WPSR"], pt: "Petróleo (semanal)", en: "Petroleum (weekly)" },
  { id: "gas", tails: ["GAS"], pt: "Gás natural", en: "Natural gas" },
  { id: "rigs", tails: ["SONDAS", "RIGS"], pt: "Sondas", en: "Rigs" },
  { id: "refining", tails: ["REFINO", "REFINERIAS"], pt: "Refino", en: "Refining" },
  { id: "outages", tails: ["PARADAS", "OUTAGES"], pt: "Incidentes em refinarias", en: "Refinery incidents" },
  { id: "calendar", tails: ["CALENDARIO", "CALENDAR"], pt: "Calendário", en: "Calendar" },
  { id: "releases", tails: ["BOLETINS", "API", "RELEASES"], pt: "Boletins e consenso", en: "Releases and consensus" },
  { id: "lng", tails: ["LNG", "GNL"], pt: "Cargas de GNL", en: "LNG cargoes" },
  { id: "burn", tails: ["QUEIMA", "BURN"], pt: "Queima de gás", en: "Gas burn" },
  { id: "world", tails: ["MUNDO", "WORLD"], pt: "Mundo", en: "World" },
];
const GROUPS: [string, string, string][] = [["stocks", "Estoques", "Stocks"], ["supply", "Oferta e comércio", "Supply and trade"],
  ["refining", "Refino", "Refining"], ["demand", "Demanda implícita (produtos fornecidos)", "Implied demand (products supplied)"]];
const SOURCE = "EIA";
const name = (r: { name_pt: string; name_en: string }) => t(r.name_pt, r.name_en);
/** Where each publisher puts its own report; the ones this app cannot read are linked, not copied. */
const REPORTS: [string, string][] = [
  ["EIA WPSR", "https://www.eia.gov/petroleum/supply/weekly/"], ["EIA gas storage", "https://ir.eia.gov/ngs/ngs.html"],
  ["EIA STEO", "https://www.eia.gov/outlooks/steo/"], ["API WSB", "https://www.api.org/products-and-services/statistics"],
  ["Baker Hughes", "https://rigcount.bakerhughes.com/"], ["OPEC MOMR", "https://publications.opec.org/momr"],
  ["IEA OMR", "https://www.iea.org/topics/oil-market-report"], ["JODI", "https://www.jodidata.org/"],
  ["ANP", "https://www.gov.br/anp/pt-br/centrais-de-conteudo/dados-estatisticos"],
  ["Dallas Fed", "https://www.dallasfed.org/research/surveys/des"],
];
const link = (label: string, href: string) => el("a", { class: "chip", href, target: "_blank", rel: "noreferrer noopener" }, label);
/** Thousand-barrel stocks read better in millions. */
const scale = (r: Weekly) => (r.unit === "mil bbl" || r.unit === "mil b/d" ? 1000 : 1);
const unit = (r: Weekly) => (r.unit === "mil bbl" ? t("milhões bbl", "million bbl") : r.unit === "mil b/d" ? "mb/d" : r.unit);
const digits = (r: Weekly) => (r.unit === "Bcf" ? 0 : r.unit === "%" ? 1 : 2);

function weeklyTable(rows: Weekly[], pick: (id: string) => void) {
  const v2 = (x: number | null, r: Weekly) => (x == null ? null : x / scale(r));
  return scroll(table<Weekly>(rows, [
    { key: "name", label: t("Série", "Series"), fmt: (_, r) => name(r), raw: (r) => name(r) },
    { key: "last", label: t("Última", "Last"), num: true, fmt: (x, r) => n(v2(x, r), digits(r)) },
    { key: "unit", label: t("Unidade", "Unit"), fmt: (_, r) => unit(r) },
    { key: "chg_w", label: t("Δ semana", "Δ week"), num: true, fmt: (x, r) => signed(v2(x, r), digits(r)) },
    { key: "chg_w_avg5", label: t("Δ típico", "Typical Δ"), num: true, headTitle: t("Variação média desta semana nos 5 anos anteriores", "Average change of this week in the five previous years"),
      fmt: (x, r) => el("span", { class: "nrg-calc" }, n(v2(x, r), digits(r))) },
    { key: "chg_y", label: t("Δ 12M", "Δ 12M"), num: true, fmt: (x, r) => signed(v2(x, r), digits(r)) },
    { key: "vs_avg_pct", label: t("vs média 5a", "vs 5y avg"), num: true, fmt: (x) => signed(x, 1, "%") },
    { key: "min5", label: t("Faixa 5a", "5y range"), num: true, fmt: (x, r) => (x == null ? "—" : `${n(v2(x, r), digits(r))} – ${n(v2(r.max5, r), digits(r))}`) },
    { key: "spark", label: t("52 semanas", "52 weeks"), fmt: (_, r) => sparkline(r.spark, 90, 18), raw: () => null },
  ], { onRow: (r) => pick(r.id) }));
}

/** The chart of one weekly series with its five-year band, loaded on demand into `host`. */
async function bandChart(v: View, host: HTMLElement, id: string) {
  fill(host, el("div", { class: "nrg-note" }, t("carregando…", "loading…")));
  host.dataset.id = id;
  try {
    const d = await api<{ name_pt: string; name_en: string; unit: string; rows: [string, number, number | null, number | null, number | null][] }>(
      `/api/doe/series?${qs({ id })}`, { signal: v.signal, timeoutMs: 120_000 });
    if (host.dataset.id !== id) return;
    const k = d.unit === "mil bbl" || d.unit === "mil b/d" ? 1000 : 1;
    const col = (i: 1 | 2 | 3 | 4) => d.rows.map((r) => (r[i] == null ? null : (r[i] as number) / k));
    fill(host, section(`${name(d)} — ${t("contra a faixa de 5 anos", "against the five-year range")}`,
      chart({ labels: d.rows.map((r) => r[0]), lines: [{ name: name(d), color: COLORS[0], values: col(1) },
        { name: t("média 5a", "5y average"), color: COLORS[3], values: col(2), dash: "5 4" }],
        band: { name: t("mín–máx 5a", "5y min–max"), lo: col(3), hi: col(4) }, digits: d.unit === "Bcf" ? 0 : 1 })));
  } catch (e) {
    if (!v.signal.aborted && host.dataset.id === id) fill(host, el("div", { class: "empty" }, String((e as Error).message ?? e)));
  }
}

const exportWeekly = (v: View, rows: Weekly[], file: string) => v.setExport(() => ({ name: file,
  header: ["id", "name", "unit", "date", "last", "chg_w", "chg_w_avg5", "chg_y", "avg5", "min5", "max5"],
  rows: rows.map((r) => [r.id, name(r), r.unit, r.date, r.last, r.chg_w, r.chg_w_avg5, r.chg_y, r.avg5, r.min5, r.max5]) }));

async function petroleumTab(v: View) {
  await page<{ rows: Weekly[]; week: string | null } & Prov>(v, SOURCE, "/api/doe/petroleum", (d) => {
    const host = el("div", {});
    const pick = (id: string) => void bandChart(v, host, id);
    wrap(v,
      el("div", { class: "nrg-note" }, `${t("Semana encerrada em", "Week ending")} ${d.week ?? "—"}. ${t("Cada número é comparado com a mesma semana dos 5 anos anteriores; consenso e surpresa estão na aba Boletins (APIS). Clique numa linha para o gráfico.", "Each number is compared with the same week of the five previous years; consensus and surprise are in the Releases tab (APIS). Click a row to chart it.")}`),
      host,
      ...GROUPS.map(([g, pt, en]) => section(t(pt, en), weeklyTable(d.rows.filter((r) => r.group === g), pick))),
      notes(d));
    pick("WCESTUS1");
    status(v, d, 7 * 24 * 60, t("relatório semanal de petróleo", "weekly petroleum report"));
    exportWeekly(v, d.rows, "doe_petroleo");
  });
}

async function gasTab(v: View) {
  await page<{ rows: Weekly[]; week: string | null; balance: Balance[] } & Prov>(v, SOURCE, "/api/doe/gas", (d) => {
    const host = el("div", {});
    const pick = (id: string) => void bandChart(v, host, id);
    const lines = (ids: string[]) => {
      const g = d.balance.filter((b) => ids.includes(b.id));
      const a = align(g.map((b) => b.points));
      return chart({ labels: a.labels, digits: 0, lines: g.map((b, i) => ({ name: `${name(b)} (Bcf)`, color: COLORS[i], values: a.values[i].map((x) => (x == null ? null : x / 1000)) })) });
    };
    wrap(v,
      el("div", { class: "nrg-note" }, `${t("Gás em estocagem na semana encerrada em", "Working gas in storage, week ending")} ${d.week ?? "—"}.`),
      host,
      section(t("Estocagem por região", "Storage by region"), weeklyTable(d.rows, pick)),
      d.balance.length ? section(t("Balanço mensal dos EUA", "US monthly balance"),
        stats(...d.balance.map((b) => stat(`${name(b)} · ${b.period}`, `${n(b.last / 1000, 0)} Bcf`, signed(b.y_pct, 1, "% 12M")))),
        el("div", { class: "nrg-two" }, lines(["dry_production", "consumption"]), lines(["lng_exports", "pipe_exports", "imports"]))) : null,
      notes(d, t("Fluxos de GNL e gasodutos por destino: GFLOW; estocagem e GNL na Europa: GFLOW EU", "LNG and pipeline flows by destination: GFLOW; European storage and LNG: GFLOW EU")));
    pick("NW2_EPG0_SWO_R48_BCF");
    status(v, d, 7 * 24 * 60, t("estocagem semanal e balanço mensal", "weekly storage and monthly balance"));
    exportWeekly(v, d.rows, "doe_gas");
  });
}

async function rigsTab(v: View) {
  await page<{ rows: Rig[] } & Prov>(v, SOURCE, "/api/doe/rigs", (d) => {
    const lines = (ids: string[]) => {
      const g = d.rows.filter((r) => ids.includes(r.id));
      const a = align(g.map((r) => r.points));
      return chart({ labels: a.labels, digits: 0, lines: g.map((r, i) => ({ name: name(r), color: COLORS[i], values: a.values[i] })) });
    };
    wrap(v,
      stats(...d.rows.map((r) => stat(`${name(r)} · ${r.month ?? "—"}`, n(r.last, 0), signed(r.chg_m, 0, t(" no mês", " m/m"))))),
      scroll(table<Rig>(d.rows, [
        { key: "name", label: t("Sondas em operação", "Rigs in operation"), fmt: (_, r) => name(r), raw: (r) => name(r) },
        { key: "last", label: t("Último", "Last"), num: true, fmt: (x) => n(x, 0) },
        { key: "chg_m", label: t("Δ mês", "Δ month"), num: true, fmt: (x) => signed(x, 0) },
        { key: "chg_y", label: "Δ 12M", num: true, fmt: (x) => signed(x, 0) },
        { key: "y_pct", label: "12M %", num: true, fmt: (x) => signed(x, 1) },
        { key: "month", label: t("Mês", "Month") },
      ])),
      el("div", { class: "nrg-two" }, lines(["total", "oil", "gas"]), lines(["offshore"])),
      releasesPanel(v, ["rigs"]),
      notes(d, t("Acima, médias mensais da Baker Hughes republicadas pela EIA; a contagem semanal (petróleo e gás) vem do calendário econômico", "Above, monthly Baker Hughes averages as republished by the EIA; the weekly count (oil and gas) comes from the economic calendar")));
    status(v, d, 31 * 24 * 60, t("contagem mensal de sondas", "monthly rig count"));
    v.setExport(() => ({ name: "doe_sondas", header: ["month", ...d.rows.map((r) => r.id)],
      rows: align(d.rows.map((r) => r.points)).labels.map((m) => [m, ...d.rows.map((r) => r.points.find((p) => p[0] === m)?.[1] ?? null)]) }));
  });
}

async function refiningTab(v: View) {
  await page<Refining & Prov>(v, "EIA · ANP", "/api/doe/refining", (d) => {
    const us = d.us.weekly ?? [];
    const br = d.br;
    const month = br?.refineries.reduce((a, r) => (r.month > a ? r.month : a), "") ?? "";
    wrap(v,
      stats(
        stat(t("Utilização EUA (semana)", "US utilisation (week)"), us.length ? `${n(us[us.length - 1][1], 1)}%` : "—", us.length ? us[us.length - 1][0] : null),
        stat(t("Capacidade EUA", "US capacity"), d.us.capacity_kbd ? `${n(d.us.capacity_kbd / 1000, 2)} mb/d` : "—"),
        stat(t("Carga bruta EUA", "US gross inputs"), d.us.input_kbd ? `${n(d.us.input_kbd / 1000, 2)} mb/d` : "—"),
        stat(t("Processado no Brasil", "Processed in Brazil"), br?.total.length ? `${n(br.total[br.total.length - 1][1], 0)} ${t("mil b/d", "kb/d")}` : "—", month || null)),
      us.length ? section(t("Utilização das refinarias dos EUA contra a faixa de 5 anos", "US refinery utilisation against the five-year range"),
        chart({ labels: us.map((r) => r[0]), digits: 1, lines: [{ name: t("utilização %", "utilisation %"), color: COLORS[0], values: us.map((r) => r[1]) },
          { name: t("média 5a", "5y average"), color: COLORS[3], values: us.map((r) => r[2]), dash: "5 4" }],
          band: { name: t("mín–máx 5a", "5y min–max"), lo: us.map((r) => r[3]), hi: us.map((r) => r[4]) } })) : null,
      br ? section(t("Petróleo processado no Brasil (mil b/d)", "Crude processed in Brazil (kb/d)"),
        (() => {
          const a = align([br.total, ...Object.values(br.feed)]);
          return chart({ labels: a.labels, digits: 0, lines: ["Total", ...Object.keys(br.feed)].map((k, i) => ({ name: k, color: COLORS[i], values: a.values[i] })) });
        })(),
        scroll(table<Refinery>(br.refineries, [
          { key: "name", label: t("Refinaria", "Refinery") }, { key: "uf", label: t("Estado", "State") },
          { key: "kbd", label: t("mil b/d", "kb/d"), num: true, fmt: (x) => el("span", { class: "nrg-calc" }, n(x, 1)) },
          { key: "avg12_kbd", label: t("média 12M", "12M average"), num: true, fmt: (x) => el("span", { class: "nrg-calc" }, n(x, 1)) },
          { key: "y_pct", label: "12M %", num: true, fmt: (x) => signed(x, 1) },
          { key: "spark", label: t("36 meses", "36 months"), fmt: (_, r) => sparkline(r.spark, 90, 18), raw: () => null },
          { key: "month", label: t("Mês", "Month") },
        ]))) : null,
      el("div", { class: "nrg-note" }, t("Incidentes por refinaria e unidade: aba Incidentes (REFO). A base de eventos de emissão do Texas (TCEQ) tem mais detalhe, mas o app não consegue lê-la (certificado inválido); o link abre no navegador. ",
        "Incidents by refinery and unit: the Refinery incidents tab (REFO). The Texas (TCEQ) emission-event database has more detail, but the app cannot read it (invalid certificate); the link opens in the browser. "),
        link("TCEQ", "https://www2.tceq.texas.gov/oce/eer/index.cfm")),
      notes(d, t("Serviços de paradas por unidade (IIR, Genscape) são pagos; a queda de utilização é o sinal calculado aqui", "Unit-level outage services (IIR, Genscape) are paid data; the drop in utilisation is the signal computed here")));
    status(v, d, 24 * 60, t("utilização (EIA) e processamento (ANP)", "utilisation (EIA) and crude runs (ANP)"));
    if (br) v.setExport(() => ({ name: "refino_brasil", header: ["refinery", "state", "month", "m3", "kbd", "avg12_kbd", "y_pct"],
      rows: br.refineries.map((r) => [r.name, r.uf, r.month, r.m3, r.kbd, r.avg12_kbd, r.y_pct]) }));
  });
}

async function calendarTab(v: View) {
  await page<{ rows: Release[] } & Prov>(v, SOURCE, "/api/doe/calendar", (d) => {
    wrap(v,
      scroll(table<Release>(d.rows, [
        { key: "date", label: t("Próxima data", "Next date"), fmt: (x) => el("span", { class: "nrg-calc" }, x) },
        { key: "days", label: t("Em (dias)", "In (days)"), num: true },
        { key: "time", label: t("Hora", "Time") },
        { key: "name", label: t("Publicação", "Release") },
        { key: "rule", label: t("Regra", "Rule"), fmt: (x: string) => { const [pt, en] = x.split(" / "); return t(pt, en ?? pt); } },
      ], { onRow: (r) => v.run(r.tab === "opec" ? "OPEC" : `DOE ${TABS.find((x) => x.id === r.tab)!.tails[0]}`) })),
      releasesPanel(v, ["api", "eia", "rigs"]),
      section(t("Relatórios na fonte", "Reports at the source"), el("div", { class: "chips" }, ...REPORTS.map(([label, href]) => link(label, href)))),
      notes(d, t("Datas pela regra usual de cada órgão; feriados nos EUA podem adiar um dia. Consenso e divulgado abaixo da tabela", "Dates by each publisher's usual rule; US holidays can push them a day. Consensus and actual below the table")));
    status(v, d, 24 * 60, t("datas calculadas", "computed dates"));
    v.setExport(() => ({ name: "doe_calendario", header: ["date", "time", "name"], rows: d.rows.map((r) => [r.date, r.time, r.name]) }));
  });
}

const SCREENS: Record<string, (v: View) => Promise<void>> = { petroleum: petroleumTab, gas: gasTab, rigs: rigsTab, refining: refiningTab, calendar: calendarTab,
  releases: releasesTab, lng: lngTab, burn: burnTab, world: worldTab, outages: outagesTab };

async function screen(v: View, start: string) {
  const tab = tabFromTails(TABS, v.ctx.tails, start);
  tabBar(v, TABS, tab);
  await SCREENS[tab](v);
}

register({
  name: "DOE",
  aliases: ["BOIL"],
  title: ["Estatísticas de energia (EIA)", "Energy statistics (EIA)"],
  tails: ["PETROLEO", "OIL", "WPSR", "GAS", "SONDAS", "RIGS", "REFINO", "PARADAS", "CALENDARIO", "BOLETINS", "API", "LNG", "GNL", "QUEIMA", "MUNDO"],
  usage: "DOE [PETROLEO | GAS | SONDAS | REFINO | PARADAS | CALENDARIO | BOLETINS | LNG | QUEIMA | MUNDO]",
  examples: ["DOE", "DOE GAS", "DOE SONDAS"],
  help: [
    "Painel das estatísticas de energia dos EUA: relatório semanal de petróleo (estoques, produção, comércio, refino, demanda implícita) e estocagem de gás, cada número contra a mesma semana dos 5 anos anteriores (média e faixa), balanço mensal de gás, sondas em operação, refino (EUA e Brasil), calendário, boletins do API e da EIA com consenso e surpresa, cargas de GNL, queima de gás e estatísticas mundiais. BOIL US é o ativo; BOIL sozinho é esta função.",
    "US energy statistics panel: the weekly petroleum report (stocks, production, trade, refining, implied demand) and gas storage, each number against the same week of the five previous years (average and range), the monthly gas balance, rigs in operation, refining (US and Brazil), the calendar, the API and EIA releases with consensus and surprise, LNG cargoes, gas burn and world statistics. BOIL US is the security; BOIL alone is this function.",
  ],
  render: (v) => screen(v, "petroleum"),
});

register({
  name: "REFO",
  title: ["Refino: paradas, utilização e processamento", "Refining: outages, utilisation and runs"],
  tails: ["PARADAS", "OUTAGES", "REFINO", "REFINERIAS"],
  usage: "REFO [PARADAS | REFINO]",
  examples: ["REFO", "REFO REFINO"],
  help: [
    "Incidentes em refinarias dos EUA por refinaria e unidade (relatos ao National Response Center): volume fora estimado pela capacidade nominal da EIA, retorno por relatos de partida e manchetes, e paradas programadas dos 8-K das refinadoras (pede o contato SEC). REFO REFINO: utilização contra a faixa de 5 anos e processamento por refinaria no Brasil (ANP). Volume medido por unidade só em serviços pagos.",
    "US refinery incidents by refinery and unit (National Response Center reports): offline volume estimated from EIA nameplate capacity, return from start-up reports and headlines, and planned turnarounds from refiners' 8-Ks (needs the SEC contact). REFO REFINO: utilisation against the five-year range and crude runs by refinery in Brazil (ANP). Metered volume per unit is only sold.",
  ],
  render: (v) => screen(v, "outages"),
});

register({
  name: "NRGZ",
  aliases: ["BGAS"],
  title: ["Fundamentos de gás natural", "Natural gas fundamentals"],
  usage: "NRGZ",
  examples: ["NRGZ"],
  help: [
    "Fundamentos físicos de gás: estocagem semanal dos EUA por região contra a faixa de 5 anos e balanço mensal (produção, consumo, exportação de GNL e por duto, importação). Abre a aba de gás do DOE.",
    "Physical gas fundamentals: weekly US storage by region against the five-year range and the monthly balance (production, consumption, LNG and pipeline exports, imports). Opens the gas tab of DOE.",
  ],
  render: (v) => screen(v, "gas"),
});

register({
  name: "ECO10",
  title: ["Calendário de estatísticas de energia", "Energy statistics calendar"],
  usage: "ECO10",
  examples: ["ECO10"],
  help: [
    "Próximas publicações de estatísticas de energia (EIA semanal de petróleo e de gás, contagem de sondas, STEO, OPEP, JODI), pela regra usual de cada órgão, com o consenso, o divulgado e a surpresa dos boletins do API, da EIA e das sondas, e links para os relatórios. Abre a aba de calendário do DOE.",
    "Next energy statistics releases (EIA weekly petroleum and gas, rig count, STEO, OPEC, JODI), by each publisher's usual rule, with consensus, actual and surprise of the API, EIA and rig releases and links to the reports. Opens the calendar tab of DOE.",
  ],
  render: (v) => screen(v, "calendar"),
});

register({
  name: "APIS",
  title: ["Boletim do API e consenso", "API bulletin and consensus"],
  usage: "APIS",
  examples: ["APIS"],
  help: [
    "Boletim semanal do API (petróleo, Cushing, gasolina, destilados, importações e refino), relatórios da EIA e sondas Baker Hughes, cada um com divulgado, consenso, surpresa, anterior, próxima data e histórico. Abre a aba de boletins do DOE.",
    "The API weekly bulletin (crude, Cushing, gasoline, distillates, imports and runs), the EIA reports and Baker Hughes rigs, each with actual, consensus, surprise, previous, next date and history. Opens the releases tab of DOE.",
  ],
  render: (v) => screen(v, "releases"),
});

register({
  name: "LNG",
  title: ["Cargas de GNL dos EUA", "US LNG cargoes"],
  usage: "LNG",
  examples: ["LNG"],
  help: [
    "Exportações de GNL dos EUA carregamento a carregamento (navio, terminal, destino, exportador e volume), totais por mês, país e terminal, pelos relatórios do DOE. LNG US é a ação (Cheniere); LNG sozinho é esta função.",
    "US LNG exports cargo by cargo (tanker, terminal, destination, exporter and volume), totals by month, country and terminal, from the DOE reports. LNG US is the stock (Cheniere); LNG alone is this function.",
  ],
  render: (v) => screen(v, "lng"),
});

register({
  name: "BURN",
  title: ["Queima de gás e combustíveis", "Gas burn and burning fuels"],
  usage: "BURN",
  examples: ["BURN"],
  help: [
    "Quanto gás os EUA queimam (usinas, residências, indústria, exportação), com a previsão da EIA, e quanto custa hoje cada combustível de queima por MMBtu (gás físico por praça, carvão, óleo de aquecimento, propano). Abre a aba de queima do DOE.",
    "How much gas the US burns (power plants, homes, industry, exports), with the EIA forecast, and what each burning fuel costs today per MMBtu (physical gas, coal, heating oil, propane). Opens the burn tab of DOE.",
  ],
  render: (v) => screen(v, "burn"),
});

register({
  name: "ENST",
  title: ["Estatísticas mundiais de energia", "World energy statistics"],
  usage: "ENST",
  examples: ["ENST"],
  help: [
    "Estatísticas mundiais: balanço de líquidos da EIA (oferta, demanda, estoques) e, por país, produção, comércio, refino e estoques de petróleo e gás declarados à JODI. EUA em detalhe semanal: DOE.",
    "World statistics: the EIA liquids balance (supply, demand, stocks) and, by country, oil and gas production, trade, refining and stocks as reported to JODI. US weekly detail: DOE.",
  ],
  render: (v) => screen(v, "world"),
});

register({
  name: "FDM",
  title: ["Fundamentos físicos de petróleo e gás", "Physical oil and gas fundamentals"],
  usage: "FDM",
  examples: ["FDM"],
  help: [
    "Fundamentos físicos mundiais de petróleo e gás (balanço EIA e dados JODI por país). Semanal dos EUA: DOE; agricultura: AGRI. Abre a aba Mundo do DOE.",
    "World physical oil and gas fundamentals (EIA balance and JODI data by country). US weekly: DOE; agriculture: AGRI. Opens the world tab of DOE.",
  ],
  render: (v) => screen(v, "world"),
});

register({
  name: "RIG",
  title: ["Sondas em operação", "Rigs in operation"],
  usage: "RIG",
  examples: ["RIG"],
  help: [
    "Sondas em operação: contagem semanal de petróleo e gás dos EUA com consenso e a série mensal da Baker Hughes (petróleo, gás, offshore, exterior). RIG US é a ação (Transocean); RIG sozinho é esta função.",
    "Rigs in operation: the weekly US oil and gas count with consensus and the monthly Baker Hughes series (oil, gas, offshore, international). RIG US is the stock (Transocean); RIG alone is this function.",
  ],
  render: (v) => screen(v, "rigs"),
});
