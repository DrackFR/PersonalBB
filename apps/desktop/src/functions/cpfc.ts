// CPFC: commodity price forecasts (World Bank CMO and EIA STEO; worker cpfc.py, docs/cpfc.md).
import { api } from "../api";
import { register } from "../command";
import { bilingual, num, signClass, t } from "../format";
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

register({
  name: "CPFC",
  title: ["Projeções de preços de commodities", "Commodity price forecasts"],
  examples: ["CPFC"],
  usage: "CPFC",
  help: [
    "Projeções anuais de preços de commodities: Commodity Markets Outlook do Banco Mundial (abril e outubro; com a rodada anterior e o último preço mensal da Pink Sheet) e o Short-Term Energy Outlook da EIA (médias anuais calculadas aqui a partir dos meses; anos com meses projetados são marcados com p). São projeções de duas instituições, não preços de mercado nem consenso.",
    "Annual commodity price forecasts: the World Bank Commodity Markets Outlook (April and October; with the previous round and the latest monthly Pink Sheet price) and the EIA Short-Term Energy Outlook (annual averages computed here from the months; years with forecast months are marked f). Forecasts of two institutions, not market prices or a consensus.",
  ],
  async render(v) {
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
