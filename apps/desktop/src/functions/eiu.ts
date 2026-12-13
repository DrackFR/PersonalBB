// EIU: country report in the shape of an Economist Intelligence Unit summary, from free official and open data.
// Worker countryreport.py: GET /api/eiu/<country>.
//   EIU BR · EIU CHN · EIU EMU
import { register } from "../command";
import { num, t } from "../format";
import type { View } from "../types";
import { el, emptyState, table, type Col } from "../ui";
import { notes, page, scroll, section, status, wrap, type Prov } from "./energykit";

interface Cell { year: string; kind: string; value: number | null; values: Record<string, number> }
interface Forecast { id: string; label: string; unit: string; digits: number; cells: Cell[] }
interface Look { id: string; pt: string; en: string; unit: string; values: (number | null)[] }
interface Item { pt: string; en: string; value: number | string; unit: string; date: string | null; source: string; url: string | null;
  computed: boolean; note: string | null }
interface Data extends Prov {
  country: { iso2: string; iso3: string; name_pt: string; name_en: string };
  forecasts: { years: string[]; rows: Forecast[]; contributors: Record<string, string> };
  outlook: { years: number[]; forecast_from: number; rows: Look[]; source: string; url: string };
  risk: { id: string; pt: string; en: string; items: Item[] }[];
  narrative: [string, string][];
  links: { name: string; url: string }[];
}

const PICKS = ["BR", "US", "CN", "EMU", "IN", "MX"];
const link = (text: string, url: string) => el("a", { href: url, target: "_blank", rel: "noreferrer noopener" }, text);
/** Italic (nrg-calc) for anything computed or forecast here; "—" when missing. */
const figure = (v: number | null | undefined, digits: number, computed: boolean) =>
  el("span", { class: computed ? "nrg-calc" : "" }, num(v ?? null, digits));

interface Side { key: string; indicator: string; who: string; median: boolean; cells: (Cell | null)[]; digits: number; who_id: string }

/** One median row per indicator, then one row per forecaster: the same years side by side. */
function sides(d: Data): Side[] {
  const out: Side[] = [];
  for (const r of d.forecasts.rows) {
    const indicator = `${r.label}${r.unit ? ` (${r.unit})` : ""}`;
    out.push({ key: r.id, indicator, who: t("Mediana", "Median"), median: true, cells: r.cells, digits: r.digits, who_id: "" });
    for (const id of Object.keys(d.forecasts.contributors)) {
      if (r.cells.every((c) => c.values[id] === undefined)) continue;
      out.push({ key: `${r.id}:${id}`, indicator, who: d.forecasts.contributors[id], median: false, cells: r.cells, digits: r.digits, who_id: id });
    }
  }
  return out;
}

const sideValue = (r: Side, i: number) => (r.median ? r.cells[i]?.value : r.cells[i]?.values[r.who_id]) ?? null;

function forecastSection(d: Data) {
  if (!d.forecasts.rows.length) return section(t("Previsões lado a lado", "Forecasts side by side"),
    el("div", { class: "empty" }, t("Nenhum previsor gratuito respondeu para este país.", "No free forecaster answered for this country.")));
  const cols: Col<Side>[] = [
    { key: "indicator", label: t("Indicador", "Indicator"), fmt: (_, r) => (r.median ? el("b", {}, r.indicator) : ""), raw: (r) => r.indicator },
    { key: "who", label: t("Previsor", "Forecaster"), fmt: (_, r) => (r.median ? el("b", {}, r.who) : r.who), raw: (r) => r.who },
    ...d.forecasts.years.map((y, i): Col<Side> => ({ key: `y${y}`, label: y, num: true, raw: (r) => sideValue(r, i),
      fmt: (_, r) => figure(sideValue(r, i), r.digits, r.median && r.cells[i]?.kind !== "actual") })),
  ];
  return section(t("Previsões lado a lado", "Forecasts side by side"),
    scroll(table<Side>(sides(d), cols, { sortable: false, kit: false }), "tall"),
    el("div", { class: "nrg-note" }, t("Mediana em itálico = calculada aqui sobre os previsores da coluna; ano já encerrado mostra o dado observado.",
      "An italic median is computed here over the column's forecasters; a finished year shows the observed figure.")));
}

function outlookSection(d: Data) {
  const o = d.outlook;
  if (!o.rows.length) return null;
  const cols: Col<Look>[] = [
    { key: "name", label: t("Indicador", "Indicator"), fmt: (_, r) => t(r.pt, r.en), raw: (r) => t(r.pt, r.en) },
    { key: "unit", label: t("Unidade", "Unit") },
    ...o.years.map((y, i): Col<Look> => ({ key: `y${y}`, label: y >= o.forecast_from ? `${y}p` : String(y), num: true,
      raw: (r) => r.values[i], fmt: (_, r) => figure(r.values[i], 1, false),
      headTitle: y >= o.forecast_from ? t("projeção", "forecast") : undefined })),
  ];
  return section(t("Perspectiva de médio prazo (FMI, WEO)", "Medium-term outlook (IMF, WEO)"),
    scroll(table<Look>(o.rows, cols, { sortable: false, kit: false })),
    el("div", { class: "nrg-note" }, link(o.source, o.url), t(" · p = projeção", " · p = forecast")));
}

function riskSection(area: Data["risk"][number]) {
  const cols: Col<Item>[] = [
    { key: "name", label: t("Indicador", "Indicator"), fmt: (_, r) => t(r.pt, r.en), raw: (r) => t(r.pt, r.en) },
    { key: "value", label: t("Valor", "Value"), num: true, raw: (r) => r.value,
      fmt: (_, r) => (typeof r.value === "number" ? figure(r.value, 2, r.computed) : r.value) },
    { key: "unit", label: t("Unidade", "Unit") },
    { key: "date", label: t("Período", "Period") },
    { key: "source", label: t("Fonte", "Source"), fmt: (_, r) => (r.url ? link(r.source, r.url) : r.source), raw: (r) => r.source },
    { key: "note", label: t("Nota", "Note") },
  ];
  return section(t(area.pt, area.en), area.items.length
    ? scroll(table<Item>(area.items, cols, { sortable: false, kit: false }))
    : el("div", { class: "empty" }, t("Sem dado gratuito para este país.", "No free data for this country.")));
}

function exportRows(d: Data) {
  const rows: (string | number | null)[][] = [];
  for (const r of sides(d)) d.forecasts.years.forEach((y, i) => rows.push(["forecast", r.indicator, r.who, y, sideValue(r, i)]));
  for (const r of d.outlook.rows) d.outlook.years.forEach((y, i) => rows.push(["weo", `${t(r.pt, r.en)} (${r.unit})`, "IMF", String(y), r.values[i]]));
  for (const a of d.risk) for (const x of a.items) rows.push([a.id, `${t(x.pt, x.en)} (${x.unit})`, x.source, x.date, x.value]);
  return { name: `eiu_${d.country.iso3}`, header: ["block", "indicator", "source", "period", "value"], rows };
}

async function screen(v: View) {
  const word = v.ctx.tails.join(" ").trim();
  if (!word) return emptyState(v, "Escolha um país.", "Pick a country.", PICKS.map((c) => `EIU ${c}`));
  await page<Data>(v, "IMF · OECD · European Commission · World Bank · BIS · V-Dem", `/api/eiu/${encodeURIComponent(word)}`, (d) => {
    v.subtitle(t(d.country.name_pt, d.country.name_en));
    wrap(v,
      d.narrative.length
        ? section(t("Resumo (frases montadas com os números abaixo)", "Summary (sentences built from the numbers below)"),
          el("ul", {}, ...d.narrative.map((s) => el("li", {}, t(s[0], s[1])))))
        : null,
      forecastSection(d),
      outlookSection(d),
      ...d.risk.map(riskSection),
      el("div", { class: "nrg-note" },
        t("Não há texto de analista nem nota composta própria. As avaliações privadas de risco-país (Coface, Allianz Trade) e a classificação da OCDE para crédito à exportação não são lidas: os termos proíbem a extração ou o site recusa acesso automático. ",
          "There is no analyst text and no composite score of our own. Private country-risk assessments (Coface, Allianz Trade) and the OECD export-credit classification are not read: their terms forbid extraction or the site refuses automated access. "),
        ...d.links.flatMap((l, i) => [i ? " · " : "", link(l.name, l.url)])),
      notes(d));
    status(v, d, 8 * 24 * 60, t("relatório de país", "country report"));
    v.setExport(() => exportRows(d));
  });
}

register({
  name: "EIU",
  title: ["Relatório de país: previsões e riscos", "Country report: forecasts and risks"],
  usage: "EIU <país>   ex.: EIU BR, EIU CHN, EIU EMU",
  examples: ["EIU BR", "EIU CHN", "EIU EMU"],
  help: [
    "Um país no formato de relatório da Economist Intelligence Unit, com dados oficiais e abertos: previsões lado a lado (FMI, OCDE, Comissão Europeia, BCE, Fed, SPF, Focus, Banco Mundial) com a mediana calculada, perspectiva do FMI até quatro anos à frente, indicadores de risco soberano, cambial, bancário, político e de estrutura econômica, e um resumo curto montado só com os números da tela. Sem texto de analista nem nota composta.",
    "One country as an Economist Intelligence Unit style report, from official and open data: forecasts side by side (IMF, OECD, European Commission, ECB, Fed, SPF, Focus, World Bank) with a computed median, the IMF outlook to four years ahead, sovereign, currency, banking, political and economic-structure risk indicators, and a short summary built only from the numbers on screen. No analyst text and no composite score.",
  ],
  render: (v) => screen(v),
});
