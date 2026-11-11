// ALT (worker: altdata.py + sources/comexstat.py, ons.py, anp.py, caged.py). Brazilian alternative activity data in
// tabs: foreign trade by product (Comex Stat: FOB, volume, implied price, y/y, 12-month sums, year to date), electric
// load by subsystem (ONS: daily / weekly / monthly means and y/y), retail fuel prices (ANP: weekly averages, national or
// by state, changes over 1/4/52 weeks) and formal employment (CAGED via BCB SGS: monthly balance and 12-month sum).
// Also exports the small chart / card helpers NOWC and TERMP (nowcast.ts) use.
import "./altdata.css";
import { HistogramSeries, LineSeries, type ISeriesApi, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, pct, signClass, t } from "../format";
import type { ExportData, StatusInfo, View } from "../types";
import { el, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { onThemeChange } from "../design/theme";
import { cssVar, makeChart } from "./charts";

/** Series colours as token references (also used by nowcast.ts, auctions.ts, optionsus.ts): CSS takes them as they are,
 *  lineChart resolves them with the current theme whenever it paints. */
export const PALETTE = ["var(--series-2)", "var(--series-1)", "var(--series-3)", "var(--series-5)", "var(--series-4)", "var(--series-6)", "var(--series-8)"];
const rv = (c: string) => (c.startsWith("var(") ? cssVar(c.slice(4, -1)) : c);
const TABS = ["COMEX", "ONS", "ANP", "CAGED"] as const;
type Tab = (typeof TABS)[number];
const TAB_NAMES: Record<Tab, [string, string]> = {
  COMEX: ["Comércio exterior", "Foreign trade"], ONS: ["Carga de energia", "Electric load"],
  ANP: ["Combustíveis", "Fuel prices"], CAGED: ["Emprego formal", "Formal jobs"],
};
const YEARS: Record<Tab, number[]> = { COMEX: [2, 5, 10, 20], ONS: [1, 3, 5, 10], ANP: [1, 2, 5, 10], CAGED: [2, 5, 10, 20] };
const DEFAULT_YEARS: Record<Tab, number> = { COMEX: 5, ONS: 3, ANP: 2, CAGED: 5 };
const FREQS = ["D", "W", "M"];

export interface Line { name: string; color: string; dates: string[]; values: (number | null)[]; dashed?: boolean; bars?: boolean; width?: number }
export interface Block { wrap: HTMLElement; draw: () => void }
interface TabOut { blocks: Block[]; body: (Node | null)[]; export: () => ExportData; status: Partial<StatusInfo> }

/** Monthly keys ("2026-09") become the month's first day: the chart needs whole dates. */
export const day = (k: string) => (k.length === 7 ? `${k}-01` : k);
export const signedPct = (x: number | null | undefined, d = 1) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
export const signedNum = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, d)}`);
export const kpi = (label: string, value: string, sub?: string, cls = "", title?: string) =>
  el("div", { class: "kpi", title }, el("div", { class: "kpi-l" }, label), el("div", { class: `kpi-v ${cls}` }, value),
     sub ? el("div", { class: "kpi-f" }, sub) : null);
export const card = (head: string | Node, ...body: (Node | null)[]) =>
  el("div", { class: "card alt-card" }, el("div", { class: "card-h" }, head), ...body);
export const note = (text: string, cls = "") => el("div", { class: `alt-note ${cls}` }, text);
export const gap = () => el("span", { class: "alt-gap" });
export const chip = (label: string, on: boolean, onclick: () => void, title?: string) =>
  el("button", { class: `chip ${on ? "on" : ""}`, onclick, title }, label);

/** Line / histogram chart card body; `draw` runs once the element is in the panel. `fmt` formats the price axis. */
export function lineChart(v: View, height: number, lines: Line[], fmt: (x: number) => string = (x) => num(x, 2)): Block {
  const box = el("div", { class: "chart-box" });
  const legend = el("div", { class: "chart-legend alt-legend" },
    ...lines.map((s) => el("span", { style: { color: s.color } }, `${s.bars ? "▮" : "■"} ${s.name}`)));
  const wrap = el("div", { class: "alt-chart", style: { height: `${height}px` } }, el("div", { class: "chart-wrap" }, legend, box));
  const priceFormat = { type: "custom" as const, formatter: fmt, minMove: 0.0001 };
  const draw = () => {
    const chart = makeChart(v, box);
    chart.applyOptions({ localization: { priceFormatter: fmt } });  // the axis uses the chart's formatter, not the series'
    const made: { s: Line; series: ISeriesApi<"Line"> | ISeriesApi<"Histogram"> }[] = [];
    for (const s of lines) {
      const data = s.dates.flatMap((d, i) => (s.values[i] == null ? [] : [{ time: day(d) as Time, value: s.values[i]! }]));
      const series = s.bars
        ? chart.addSeries(HistogramSeries, { color: rv(s.color), priceFormat, priceLineVisible: false })
        : chart.addSeries(LineSeries, { color: rv(s.color), lineWidth: (s.width ?? 2) as any, lineStyle: s.dashed ? 2 : 0, priceFormat,
                                        priceLineVisible: false });
      series.setData(data);
      made.push({ s, series });
    }
    chart.timeScale().fitContent();
    v.onDispose(onThemeChange(() => {
      chart.applyOptions({ layout: { background: { color: cssVar("--bg-panel") }, textColor: cssVar("--text-secondary") },
        grid: { vertLines: { color: cssVar("--chart-grid") }, horzLines: { color: cssVar("--chart-grid") } },
        rightPriceScale: { borderColor: cssVar("--border") }, timeScale: { borderColor: cssVar("--border") } });
      for (const m of made) m.series.applyOptions({ color: rv(m.s.color) });
    }));
  };
  return { wrap, draw };
}

/** "Fonte: … · atualizado …" footer, with the FIXTURE flag. */
export function sourceLine(meta: any, fixture: boolean, extra?: string) {
  return el("div", { class: "alt-src" }, fixture ? el("span", { class: "badge fixture" }, "FIXTURE") : null,
    `${t("Fonte", "Source")}: ${meta?.source ?? "—"}`,
    meta?.fetched_at ? ` · ${t("baixado", "fetched")} ${date(meta.fetched_at)}` : "",
    meta?.stale ? ` · ${t("cópia antiga (fonte fora do ar)", "stale copy (source down)")}` : "",
    extra ? ` · ${extra}` : "",
    meta?.url ? [" · ", el("a", { href: meta.url, target: "_blank", rel: "noopener noreferrer" }, t("dados abertos", "open data"))] : "");
}

function parseTails(tails: string[]) {
  const tab = (TABS as readonly string[]).find((x) => tails.includes(x)) as Tab | undefined ?? "COMEX";
  const y = tails.map((x) => /^(\d{1,2})Y$/.exec(x)).find(Boolean);
  const rest = tails.filter((x) => x !== tab && !/^\d{1,2}Y$/.test(x));
  return { tab, years: y ? Number(y[1]) : DEFAULT_YEARS[tab], rest };
}

// ------------------------------------------------------------------ Comex Stat

async function comex(v: View, years: number, rest: string[]): Promise<TabOut> {
  const flow = rest.includes("IMP") ? "import" : "export";
  const product = rest.find((x) => x !== "IMP" && x !== "EXP") ?? "TOTAL";
  const d = await api(`/api/alt/comex?${qs({ product, flow, years })}`, { signal: v.signal });
  const L = d.latest;
  const go = (p: string, f: string) => v.retail(["COMEX", ...(p === "TOTAL" ? [] : [p]), ...(f === "import" ? ["IMP"] : []), `${years}Y`]);
  const select = el("select", { class: "alt-sel", onchange: (e: Event) => go((e.target as HTMLSelectElement).value, flow) },
    ...d.products.map((p: any) => el("option", { value: p.id, selected: p.id === d.product }, t(p.label[0], p.label[1])))) as HTMLSelectElement;
  const flowName = flow === "export" ? t("Exportações", "Exports") : t("Importações", "Imports");
  const fob = lineChart(v, 240, [
    { name: t("FOB mensal (US$)", "Monthly FOB (US$)"), color: PALETTE[1], dates: d.months, values: d.fob, bars: true },
    { name: t("Média móvel 12 meses", "12-month moving average"), color: PALETTE[0], dates: d.months,
      values: d.fob_12m.map((x: number | null) => (x == null ? null : x / 12)) }], (x) => big(x, 1));
  const yoy = lineChart(v, 200, [
    { name: t("FOB a/a", "FOB y/y"), color: PALETTE[0], dates: d.months, values: d.fob_yoy.map((x: number | null) => (x == null ? null : x * 100)) },
    { name: t("Volume (kg) a/a", "Volume (kg) y/y"), color: PALETTE[2], dates: d.months, values: d.kg_yoy.map((x: number | null) => (x == null ? null : x * 100)), dashed: true }],
    (x) => `${num(x, 0)}%`);
  const rows = d.months.map((m: string, i: number) => ({ month: m, fob: d.fob[i], fob_yoy: d.fob_yoy[i], kg: d.kg[i], kg_yoy: d.kg_yoy[i],
                                                         price: d.price[i], fob_12m: d.fob_12m[i] })).reverse().slice(0, 36);
  const cols: Col<any>[] = [
    { key: "month", label: t("Mês", "Month"), fmt: (x) => `${x.slice(5)}/${x.slice(0, 4)}` },
    { key: "fob", label: "FOB US$", num: true, fmt: (x) => big(x, 2) },
    { key: "fob_yoy", label: t("FOB a/a", "FOB y/y"), num: true, heat: true, fmt: (x) => signedPct(x) },
    { key: "kg", label: t("Toneladas", "Tonnes"), num: true, fmt: (x) => big(x / 1000, 1) },
    { key: "kg_yoy", label: t("Volume a/a", "Volume y/y"), num: true, heat: true, fmt: (x) => signedPct(x) },
    { key: "price", label: "US$/t", num: true, fmt: (x) => num(x, 0), headTitle: t("Preço implícito: FOB ÷ peso líquido", "Implied price: FOB ÷ net weight") },
    { key: "fob_12m", label: t("FOB 12 meses", "FOB 12 months"), num: true, fmt: (x) => big(x, 1) },
  ];
  v.tool.append(gap(), select, chip(t("Exportação", "Exports"), flow === "export", () => go(d.product, "export")),
    chip(t("Importação", "Imports"), flow === "import", () => go(d.product, "import")));
  const month = L ? `${L.month.slice(5)}/${L.month.slice(0, 4)}` : "—";
  return {
    blocks: [fob, yoy],
    body: [
      el("div", { class: "kpis sm alt-kpis" },
        kpi(`${flowName} · ${month}`, L ? `US$ ${big(L.fob, 2)}` : "—", `${t("a/a", "y/y")} ${signedPct(L?.fob_yoy)}`, signClass(L?.fob_yoy)),
        kpi(t("Volume", "Volume"), L ? `${big(L.kg / 1000, 1)} t` : "—", `${t("a/a", "y/y")} ${signedPct(L?.kg_yoy)}`, signClass(L?.kg_yoy)),
        kpi(t("Preço implícito", "Implied price"), L?.price != null ? `US$ ${num(L.price, 0)}/t` : "—"),
        kpi(t(`No ano (${L?.ytd_months ?? 0} meses)`, `Year to date (${L?.ytd_months ?? 0} months)`), L ? `US$ ${big(L.ytd_fob, 1)}` : "—",
            `${t("vs. mesmo período", "vs same period")} ${signedPct(L?.ytd_yoy)}`, signClass(L?.ytd_yoy)),
        kpi(t("Últimos 12 meses", "Last 12 months"), L?.fob_12m != null ? `US$ ${big(L.fob_12m, 1)}` : "—")),
      card(`${flowName} · ${t(d.label[0], d.label[1])}`, fob.wrap),
      card(t("Variação anual (mesmo mês do ano anterior)", "Year-on-year change (same month a year earlier)"), yoy.wrap),
      card(t("Últimos 36 meses", "Last 36 months"), table(rows, cols)),
      sourceLine(d.meta, d.fixture, t("FOB em US$ correntes; volume = peso líquido", "FOB in current US$; volume = net weight")),
    ],
    export: () => tableExport(`comex_${d.product}_${flow}`, rows, cols),
    status: { source: d.fixture ? "FIXTURE" : "Comex Stat", event: L?.month, ingested: d.meta.fetched_at,
              ...sourceBadge(d.meta.source, d.meta.fetched_at, 60 * 24, d.meta.stale) },
  };
}

// ------------------------------------------------------------------ ONS

async function onsTab(v: View, years: number, rest: string[]): Promise<TabOut> {
  const freq = rest.find((x) => FREQS.includes(x)) ?? "W";
  const d = await api(`/api/alt/ons?${qs({ freq, years })}`, { signal: v.signal });
  const name = (s: any) => t(s.label[0], s.label[1]);
  v.tool.append(gap(), ...FREQS.map((f) => chip({ D: t("Diária", "Daily"), W: t("Semanal", "Weekly"), M: t("Mensal", "Monthly") }[f]!,
    f === freq, () => v.retail(["ONS", ...(f === "W" ? [] : [f]), `${years}Y`]))));
  const subs = d.subsystems.filter((s: any) => s.id !== "SIN");
  const sin = lineChart(v, 220, [{ name: "SIN", color: PALETTE[0], dates: d.dates, values: d.series.SIN, width: freq === "D" ? 1 : 2 }],
    (x) => big(x, 1));
  const each = lineChart(v, 220, subs.map((s: any, i: number) => ({ name: name(s), color: PALETTE[i + 1], dates: d.dates, values: d.series[s.id],
                                                                   width: freq === "D" ? 1 : 2 })), (x) => big(x, 1));
  const yoy = lineChart(v, 180, [{ name: t("SIN a/a", "SIN y/y"), color: PALETTE[0], dates: d.dates,
    values: d.yoy.SIN.map((x: number | null) => (x == null ? null : x * 100)), bars: true }], (x) => `${num(x, 1)}%`);
  const rows = d.subsystems.map((s: any) => ({ id: s.id, name: name(s), ...d.latest[s.id] }));
  const cols: Col<any>[] = [
    { key: "name", label: t("Subsistema", "Subsystem") },
    { key: "date", label: t("Período", "Period"), fmt: (x) => (x?.length === 7 ? `${x.slice(5)}/${x.slice(0, 4)}` : date(x)) },
    { key: "value", label: "MWmed", num: true, fmt: (x) => num(x, 0) },
    { key: "yoy", label: t("a/a", "y/y"), num: true, heat: true, fmt: (x) => signedPct(x),
      headTitle: t("Mesma semana (52 semanas antes) / mesmo mês do ano anterior / mesmo dia da semana 364 dias antes",
                   "Same week (52 weeks earlier) / same month a year earlier / same weekday 364 days earlier") },
  ];
  const freqName = { D: t("diária", "daily"), W: t("média semanal (seg–dom)", "weekly mean (Mon–Sun)"), M: t("média mensal", "monthly mean") }[freq as "D" | "W" | "M"];
  const L = d.latest.SIN;
  return {
    blocks: [sin, each, yoy],
    body: [
      el("div", { class: "kpis sm alt-kpis" },
        ...rows.map((r: any) => kpi(r.id, r.value != null ? `${num(r.value / 1000, 1)} GWmed` : "—", `${t("a/a", "y/y")} ${signedPct(r.yoy)}`,
                                    signClass(r.yoy), r.name))),
      card(`${t("Carga do SIN", "SIN load")} · ${freqName} (MWmed)`, sin.wrap),
      card(t("Por subsistema", "By subsystem"), each.wrap),
      card(t("SIN — variação anual", "SIN — year-on-year change"), yoy.wrap),
      card(t("Último período completo", "Latest complete period"), table(rows, cols)),
      note(t("Semanas e meses só aparecem completos; a carga diária é a média do dia (MWmed).",
             "Weeks and months are shown complete only; the daily load is the day's average (MWmed).")),
      sourceLine(d.meta, d.fixture),
    ],
    export: () => tableExport(`ons_carga_${freq}`, d.dates.map((k: string, i: number) => ({ date: k, ...Object.fromEntries(Object.keys(d.series).map((s) => [s, d.series[s][i]])) })),
      [{ key: "date", label: t("Data", "Date") }, ...Object.keys(d.series).map((s) => ({ key: s, label: s, num: true }))]),
    status: { source: d.fixture ? "FIXTURE" : "ONS", event: L?.date, ingested: d.meta.fetched_at,
              ...sourceBadge(d.meta.source, d.meta.fetched_at, 60 * 24, d.meta.stale) },
  };
}

// ------------------------------------------------------------------ ANP

async function anpTab(v: View, years: number, rest: string[]): Promise<TabOut> {
  const uf = rest.find((x) => /^[A-Z]{2}$/.test(x)) ?? "BR";
  const d = await api(`/api/alt/anp?${qs({ uf, years })}`, { signal: v.signal });
  const name = (p: any) => t(p.label[0], p.label[1]);
  const select = el("select", { class: "alt-sel", onchange: (e: Event) => {
    const u = (e.target as HTMLSelectElement).value;
    v.retail(["ANP", ...(u === "BR" ? [] : [u]), `${years}Y`]);
  } }, ...d.ufs.map((u: string) => el("option", { value: u, selected: u === d.uf }, u === "BR" ? t("Brasil", "Brazil") : u))) as HTMLSelectElement;
  v.tool.append(gap(), select);
  const chart = lineChart(v, 260, d.products.map((p: any, i: number) => ({ name: name(p), color: PALETTE[i % PALETTE.length], dates: d.weeks, values: d.prices[p.id] })),
    (x) => num(x, 2));
  const rows = d.products.map((p: any) => ({ id: p.id, name: name(p), ...d.latest[p.id] }));
  const cols: Col<any>[] = [
    { key: "name", label: t("Combustível", "Fuel") },
    { key: "week", label: t("Semana de", "Week of"), fmt: (x) => date(x) },
    { key: "price", label: "R$", num: true, fmt: (x, r) => `${num(x, 2)}${r.id === "GNV" ? "/m³" : "/l"}` },
    { key: "chg_1w", label: t("1 sem.", "1 wk"), num: true, heat: true, fmt: (x) => signedPct(x) },
    { key: "chg_4w", label: t("4 sem.", "4 wk"), num: true, heat: true, fmt: (x) => signedPct(x) },
    { key: "chg_52w", label: t("52 sem.", "52 wk"), num: true, heat: true, fmt: (x) => signedPct(x) },
    { key: "n", label: t("Postos", "Stations"), num: true, headTitle: t("Coletas na semana", "Price collections in the week") },
  ];
  const last = rows.map((r: any) => r.week).filter(Boolean).sort().pop();
  return {
    blocks: [chart],
    body: [
      el("div", { class: "kpis sm alt-kpis" }, ...rows.map((r: any) => kpi(r.name, r.price != null ? `R$ ${num(r.price, 2)}` : "—",
        `${t("4 sem.", "4 wk")} ${signedPct(r.chg_4w)} · ${t("52 sem.", "52 wk")} ${signedPct(r.chg_52w)}`, signClass(r.chg_4w)))),
      card(`${t("Preço médio de revenda", "Average retail price")} · ${d.uf === "BR" ? t("Brasil", "Brazil") : d.uf} (R$)`, chart.wrap),
      card(t("Última semana", "Latest week"), table(rows, cols)),
      note(t("Média simples dos postos pesquisados na semana (domingo a sábado). O semestre corrente só entra quando a ANP publica o arquivo; as 4 últimas semanas vêm do arquivo semanal.",
             "Simple average of the stations surveyed in the week (Sunday to Saturday). The running semester enters when ANP publishes its file; the last 4 weeks come from the weekly file.")),
      d.errors?.length ? note(`${t("Arquivos indisponíveis", "Files unavailable")}: ${d.errors.length}`, "alt-err") : null,
      sourceLine(d.meta, d.fixture),
    ],
    export: () => tableExport(`anp_${d.uf}`, rows, cols),
    status: { source: d.fixture ? "FIXTURE" : "ANP", event: last, ingested: d.meta.fetched_at,
              ...sourceBadge(d.meta.source, d.meta.fetched_at, 60 * 24 * 2, d.meta.stale) },
  };
}

// ------------------------------------------------------------------ CAGED

async function cagedTab(v: View, years: number): Promise<TabOut> {
  const d = await api(`/api/alt/caged?${qs({ years })}`, { signal: v.signal });
  const L = d.latest;
  const net = lineChart(v, 240, [
    { name: t("Saldo mensal", "Monthly balance"), color: PALETTE[1], dates: d.months, values: d.net, bars: true },
    { name: t("Saldo 12 meses ÷ 12", "12-month balance ÷ 12"), color: PALETTE[0], dates: d.months,
      values: d.net_12m.map((x: number | null) => (x == null ? null : x / 12)) }], (x) => big(x, 0));
  const stock = lineChart(v, 180, [{ name: t("Estoque de empregos formais", "Formal job stock"), color: PALETTE[2], dates: d.months, values: d.stock }],
    (x) => big(x, 1));
  const rows = d.months.map((m: string, i: number) => ({ month: m, stock: d.stock[i], net: d.net[i], net_12m: d.net_12m[i], yoy: d.yoy[i] }))
    .reverse().slice(0, 24);
  const cols: Col<any>[] = [
    { key: "month", label: t("Mês", "Month"), fmt: (x) => `${x.slice(5)}/${x.slice(0, 4)}` },
    { key: "net", label: t("Saldo", "Balance"), num: true, heat: true, fmt: (x) => signedNum(x, 0) },
    { key: "net_12m", label: t("Saldo 12 meses", "12-month balance"), num: true, fmt: (x) => signedNum(x, 0) },
    { key: "stock", label: t("Estoque", "Stock"), num: true, fmt: (x) => num(x, 0) },
    { key: "yoy", label: t("Estoque a/a", "Stock y/y"), num: true, heat: true, fmt: (x) => signedPct(x, 2) },
  ];
  const month = L ? `${L.month.slice(5)}/${L.month.slice(0, 4)}` : "—";
  return {
    blocks: [net, stock],
    body: [
      el("div", { class: "kpis sm alt-kpis" },
        kpi(`${t("Saldo", "Balance")} · ${month}`, signedNum(L?.net, 0), undefined, signClass(L?.net)),
        kpi(t("Saldo 12 meses", "12-month balance"), signedNum(L?.net_12m, 0), undefined, signClass(L?.net_12m)),
        kpi(t("Estoque", "Stock"), L ? big(L.stock, 2) : "—", `${t("a/a", "y/y")} ${signedPct(L?.yoy, 2)}`, signClass(L?.yoy))),
      card(t(d.label[0], d.label[1]), net.wrap, stock.wrap),
      card(t("Últimos 24 meses", "Last 24 months"), table(rows, cols)),
      note(t(d.note.pt, d.note.en)),
      sourceLine(d.meta, d.fixture, `SGS ${d.code}`),
    ],
    export: () => tableExport("caged", rows, cols),
    status: { source: d.fixture ? "FIXTURE" : `BCB SGS ${d.code}`, event: L?.month, ingested: d.meta.fetched_at,
              ...sourceBadge(d.meta.source, d.meta.fetched_at, 60 * 24 * 7, d.meta.stale) },
  };
}

register({
  name: "ALT",
  aliases: ["ALTD"],
  title: ["Dados alternativos BR", "Brazil alternative data"],
  usage: "ALT [COMEX|ONS|ANP|CAGED] [produto|IMP|D|W|M|UF] [nY]",
  examples: ["ALT", "ALT COMEX MINERIO", "ALT COMEX PETROLEO IMP", "ALT ONS M", "ALT ANP SP", "ALT CAGED 10Y"],
  help: [
    "Dados alternativos de atividade no Brasil, em abas. COMEX: exportações/importações mensais por produto (Comex Stat/MDIC — minério 2601, petróleo 2709, soja 1201, farelo 2304, milho 1005, carnes bovina 0201/0202 e de frango 0207, café 0901, açúcar 1701, celulose 4703 ou o total): FOB em US$, volume (peso líquido), preço implícito US$/t, variação anual, soma de 12 meses e acumulado do ano. ONS: carga de energia por subsistema e do SIN (diária, semanal ou mensal, só períodos completos) com variação anual. ANP: preço médio de revenda semanal de gasolina, etanol, diesel e GNV, Brasil ou por UF, com variação em 1, 4 e 52 semanas. CAGED: saldo mensal de empregos formais (variação do estoque, BCB SGS 28763) e saldo de 12 meses. Períodos: 2Y, 5Y, 10Y…",
    "Brazilian alternative activity data, in tabs. COMEX: monthly exports/imports by product (Comex Stat/MDIC — iron ore 2601, crude oil 2709, soybeans 1201, soybean meal 2304, corn 1005, beef 0201/0202 and poultry 0207, coffee 0901, sugar 1701, wood pulp 4703 or the total): FOB in US$, volume (net weight), implied price US$/t, year-on-year change, 12-month sum and year to date. ONS: electric load by subsystem and for the SIN (daily, weekly or monthly, complete periods only) with the year-on-year change. ANP: weekly average retail price of gasoline, ethanol, diesel and CNG, Brazil or by state, with changes over 1, 4 and 52 weeks. CAGED: monthly formal job balance (change in the stock, BCB SGS 28763) and the 12-month balance. Periods: 2Y, 5Y, 10Y…",
  ],
  async render(v) {
    const o = parseTails(v.ctx.tails);
    v.tool.replaceChildren(
      ...TABS.map((x) => chip(t(...TAB_NAMES[x]), x === o.tab, () => v.retail([x]))),
      gap(),
      ...YEARS[o.tab].map((y) => chip(`${y}A`, y === o.years, () => v.retail([o.tab, ...o.rest, `${y}Y`]), t(`${y} anos`, `${y} years`))));
    loading(v, { COMEX: "Comex Stat", ONS: "ONS", ANP: "ANP", CAGED: "BCB SGS" }[o.tab]);
    let out: TabOut;
    try {
      out = o.tab === "COMEX" ? await comex(v, o.years, o.rest) : o.tab === "ONS" ? await onsTab(v, o.years, o.rest)
        : o.tab === "ANP" ? await anpTab(v, o.years, o.rest) : await cagedTab(v, o.years);
    } catch (e) {
      return showError(v, e);
    }
    fill(v.body, el("div", { class: "alt-root" }, ...out.body));
    out.blocks.forEach((b) => b.draw());
    v.setExport(out.export);
    v.status({ ...out.status, base: `${t(...TAB_NAMES[o.tab])} · ${o.years}A` });
  },
});
