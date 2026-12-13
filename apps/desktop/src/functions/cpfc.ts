// CPFC: commodity price forecasts (World Bank CMO and EIA STEO) and, under CPFC CONSENSO (CPF), the comparison with the
// ECB survey of forecasters, the Dallas Fed survey and the futures strips (worker cpfc.py, docs/cpfc.md).
//   CPFC [CONSENSO]    CPF
import { api } from "../api";
import { register } from "../command";
import { bilingual, num, signClass, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { byGroup, signed } from "./macrosurv-core";
import { sect, sourceList, statusOf } from "./macrosurv";

const GROUPS: Record<string, [string, string]> = {
  Energy: ["Energia", "Energy"], Beverages: ["Bebidas", "Beverages"], "Oils and meals": ["Óleos e farelos", "Oils and meals"],
  Grains: ["Grãos", "Grains"], "Other food": ["Outros alimentos", "Other food"], Timber: ["Madeira", "Timber"],
  "Other raw materials": ["Outras matérias-primas", "Other raw materials"], Fertilizers: ["Fertilizantes", "Fertilizers"],
  "Metals and minerals": ["Metais e minerais", "Metals and minerals"], "Precious metals": ["Metais preciosos", "Precious metals"],
  "Indexes (2010 = 100)": ["Índices (2010 = 100)", "Indexes (2010 = 100)"],
};
const price = (x: number | null | undefined) => (x === null || x === undefined ? null : num(x, Math.abs(x) >= 1000 ? 0 : Math.abs(x) >= 100 ? 1 : 2));

interface Cell { wb: number | null; steo: number | null; spf: { n: number; mean: number; median: number; low: number; high: number } | null;
  dallas: number | null; futures: { avg: number; months: number } | null; consensus: { mean: number; n: number; low: number; high: number } | null }
interface ConsensusRow { id: string; name_pt: string; name_en: string; unit: string; root: string | null; years: Record<string, Cell> }

const bar = (v: View, consensusOn: boolean) => v.tool.replaceChildren(el("div", { class: "seg", role: "tablist" },
  ...([[false, "Projeções", "Forecasts"], [true, "Consenso", "Consensus"]] as [boolean, string, string][]).map(([on, pt, en]) =>
    el("button", { type: "button", role: "tab", class: on === consensusOn ? "on" : "", "aria-selected": String(on === consensusOn),
      onclick: () => v.retail(on ? ["CONSENSO"] : []) }, t(pt, en)))));

/** One table per year: every source side by side, their mean, the futures strip and how far the futures are from it. */
async function consensusScreen(v: View) {
  loading(v, "World Bank, EIA, ECB, Dallas Fed");
  try {
    const d = await api("/api/cpfc/consensus", { signal: v.signal, timeoutMs: 180_000 });
    v.subtitle(t("Consenso de preços de commodities", "Commodity price consensus"));
    const rows: ConsensusRow[] = d.rows;
    const calc = (x: number | null | undefined) => (x === null || x === undefined ? null : el("span", { class: "ms-calc" }, price(x) ?? "—"));
    const blocks = (d.years as string[]).map((year) => {
      const flat = rows.map((r) => {
        const c = r.years[year];
        const mean = c.consensus?.mean ?? null;
        const futures = c.futures?.avg ?? null;
        return { name: t(r.name_pt, r.name_en), unit: r.unit, wb: c.wb, steo: c.steo, spf: c.spf?.median ?? null, spf_n: c.spf?.n ?? null,
          dallas: c.dallas, mean, n: c.consensus?.n ?? 0, low: c.consensus?.low ?? null, high: c.consensus?.high ?? null, futures,
          months: c.futures?.months ?? null, gap: futures !== null && mean ? (futures / mean - 1) * 100 : null };
      }).filter((r) => r.mean !== null || r.futures !== null);
      const cols: Col<any>[] = [
        { key: "name", label: t("Commodity", "Commodity") },
        { key: "unit", label: t("Unidade", "Unit") },
        { key: "wb", label: t("Banco Mundial", "World Bank"), num: true, fmt: (x) => price(x) },
        { key: "steo", label: "EIA", num: true, fmt: (x) => calc(x) },
        { key: "spf", label: t("BCE (bancos)", "ECB SPF"), num: true, fmt: (x) => price(x), title: (r) => (r.spf_n ? `${t("mediana de", "median of")} ${r.spf_n}` : undefined) },
        { key: "mean", label: t("Consenso", "Consensus"), num: true, fmt: (x) => calc(x), title: (r) => (r.n ? `${r.n} ${t("fontes", "sources")}: ${price(r.low)} – ${price(r.high)}` : undefined) },
        { key: "n", label: t("Fontes", "Sources"), num: true },
        { key: "dallas", label: t("Dallas Fed (fim)", "Dallas Fed (end)"), num: true, fmt: (x) => price(x) },
        { key: "futures", label: t("Futuros", "Futures"), num: true, fmt: (x) => calc(x), title: (r) => (r.months ? `${t("média de", "mean of")} ${r.months} ${t("vencimentos", "months")}` : undefined) },
        { key: "gap", label: t("Futuros vs consenso %", "Futures vs consensus %"), num: true, fmt: (x) => signed(x, 1), cls: (x) => signClass(x) },
      ];
      return { year, flat, cols };
    });
    fill(v.body, el("div", { class: "ms" },
      blocks.flatMap((b) => [sect(t(`Média de ${b.year}`, `${b.year} average`)), el("div", { class: "ms-scroll" }, table(b.flat, b.cols, { kit: false }))]),
      el("div", { class: "note" }, t("Consenso = média simples do Banco Mundial, do STEO da EIA e da mediana da pesquisa de previsores do BCE (só petróleo Brent). Dallas Fed é a expectativa para o fim do ano, mostrada à parte. Futuros = média dos vencimentos listados no ano. Consenso pago de bancos (Bloomberg, Consensus Economics) não entra.",
        "Consensus = simple mean of the World Bank, the EIA STEO and the median of the ECB survey of professional forecasters (Brent only). Dallas Fed is the year-end expectation, shown apart. Futures = mean of the contract months listed in the year. Paid bank consensus (Bloomberg, Consensus Economics) is not included.")),
      sourceList(d.sources)));
    v.setExport(() => ({ name: "commodity_consensus", header: ["year", "commodity", "unit", "world_bank", "eia", "ecb_spf", "consensus", "sources", "dallas", "futures"],
      rows: blocks.flatMap((b) => b.flat.map((r) => [b.year, r.name, r.unit, r.wb, r.steo, r.spf, r.mean, r.n, r.dallas, r.futures])) }));
    statusOf(v, "World Bank · EIA · ECB · Dallas Fed", d.sources, d.fixture, 7 * 24 * 60);
  } catch (e) {
    showError(v, e);
  }
}

register({
  name: "CPFC",
  title: ["Projeções de preços de commodities", "Commodity price forecasts"],
  examples: ["CPFC", "CPFC CONSENSO"],
  tails: ["CONSENSO", "CONSENSUS"],
  usage: "CPFC [CONSENSO]",
  help: [
    "Projeções anuais de preços de commodities: Commodity Markets Outlook do Banco Mundial (abril e outubro; com a rodada anterior e o último preço mensal da Pink Sheet) e o Short-Term Energy Outlook da EIA (médias anuais calculadas aqui a partir dos meses; anos com meses projetados são marcados com p). São projeções de duas instituições, não preços de mercado nem consenso.",
    "Annual commodity price forecasts: the World Bank Commodity Markets Outlook (April and October; with the previous round and the latest monthly Pink Sheet price) and the EIA Short-Term Energy Outlook (annual averages computed here from the months; years with forecast months are marked f). Forecasts of two institutions, not market prices or a consensus.",
  ],
  async render(v) {
    const consensusOn = v.ctx.tails.some((x) => /^CONSENS/i.test(x));
    bar(v, consensusOn);
    if (consensusOn) return consensusScreen(v);
    loading(v, "World Bank, EIA");
    try {
      const d = await api("/api/cpfc", { signal: v.signal, timeoutMs: 120_000 });
      v.subtitle(t("Projeções de commodities", "Commodity forecasts"));
      const blocks: HTMLElement[] = [];
      const steo = d.steo;
      if (steo?.rows.length) {
        const years = [...new Set<string>(steo.rows.flatMap((r: any) => Object.keys(r.values)))].sort();
        const rows = steo.rows.map((r: any) => ({ name: t(r.pt, r.en), unit: r.unit, forecast: r.forecast, ...r.values }));
        const cols: Col<any>[] = [{ key: "name", label: "EIA STEO" }, { key: "unit", label: t("Unidade", "Unit") },
          ...years.map((y): Col<any> => ({ key: y, label: steo.rows.some((r: any) => r.forecast.includes(y)) ? `${y}${t("p", "f")}` : y, num: true, fmt: (x) => (x === undefined ? null : el("span", { class: "ms-calc" }, price(x) ?? "—")) }))];
        blocks.push(sect(t(`EIA — energia, média anual (edição ${steo.issue ?? "—"})`, `EIA — energy, annual average (issue ${steo.issue ?? "—"})`)),
          el("div", { class: "ms-scroll" }, table(rows, cols, { sortable: false, kit: false })));
      }
      const wb = d.wb;
      let exportRows: any[] = [], exportCols: Col<any>[] = [];
      if (wb) {
        const actual = (y: string) => !wb.forecast_years.includes(y);
        const flat = (r: any) => ({ name: r.name, unit: r.unit, group: r.group, last: r.last?.value ?? null, last_month: r.last?.month ?? null,
          ...Object.fromEntries(wb.years.map((y: string) => [y, r.values[y]])),
          ...Object.fromEntries(wb.prev_years.map((y: string) => [`prev_${y}`, r.prev[y]])),
          revision: r.values[wb.prev_years[0]] !== null && r.prev[wb.prev_years[0]] ? (r.values[wb.prev_years[0]] / r.prev[wb.prev_years[0]] - 1) * 100 : null });
        const cols: Col<any>[] = [
          { key: "name", label: t("Commodity", "Commodity") },
          { key: "unit", label: t("Unidade", "Unit"), fmt: (x) => x ?? null },
          { key: "last", label: t("Último mês", "Latest month"), num: true, fmt: (x) => price(x), title: (r) => r.last_month ?? undefined },
          ...wb.years.map((y: string): Col<any> => ({ key: y, label: actual(y) ? y : `${y}${t("p", "f")}`, num: true, fmt: (x) => price(x) })),
          ...wb.prev_years.map((y: string): Col<any> => ({ key: `prev_${y}`, label: `${y}${t(" ant.", " prev.")}`, num: true, headTitle: wb.previous ?? undefined, fmt: (x) => price(x), cls: () => "ms-m" })),
          { key: "revision", label: t(`Revisão ${wb.prev_years[0]} %`, `Revision ${wb.prev_years[0]} %`), num: true, fmt: (x) => signed(x, 1), cls: (x) => signClass(x) },
        ];
        blocks.push(sect(t(`Banco Mundial — ${wb.release}`, `World Bank — ${wb.release}`),
          wb.url ? el("a", { href: wb.url, target: "_blank", rel: "noreferrer" }, "PDF") : null));
        for (const [group, members] of byGroup<any>(wb.rows)) {
          blocks.push(sect(GROUPS[group] ? t(...GROUPS[group]) : group), el("div", { class: "ms-scroll" }, table(members.map(flat), cols, { kit: false })));
        }
        exportRows = wb.rows.map(flat);
        exportCols = [{ key: "group", label: t("Grupo", "Group") }, ...cols];
      }
      fill(v.body, el("div", { class: "ms" }, blocks, el("div", { class: "note" }, bilingual(d.note)), sourceList(d.sources)));
      v.setExport(() => tableExport("commodity_forecasts", exportRows, exportCols));
      statusOf(v, "World Bank · EIA", d.sources, d.fixture, 7 * 24 * 60);
    } catch (e) {
      showError(v, e);
    }
  },
});

register({
  name: "CPF",
  title: ["Consenso de preços de commodities", "Commodity price consensus"],
  usage: "CPF",
  examples: ["CPF"],
  help: [
    "Para cada ano: a projeção do Banco Mundial, da EIA e da pesquisa de previsores do BCE, o consenso (média calculada aqui), a expectativa do Dallas Fed, o preço dos futuros do mesmo ano e a distância entre futuros e consenso.",
    "For each year: the World Bank, EIA and ECB forecaster-survey figures, their consensus (mean computed here), the Dallas Fed expectation, the futures strip of the same year and the gap between futures and consensus.",
  ],
  render: (v) => { bar(v, true); return consensusScreen(v); },
});
