// EQRP: equity risk premiums by country and the implied S&P 500 premium (Damodaran; worker eqrp.py, docs/eqrp.md).
import { api } from "../api";
import { register } from "../command";
import { bilingual, num, t } from "../format";
import { el, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { chart, sect, sourceList, statusOf, tile } from "./macrosurv";

const pc = (x: number | null | undefined, d = 2) => (x === null || x === undefined ? null : `${num(x, d)}%`);

register({
  name: "EQRP",
  title: ["Prêmio de risco de ações por país", "Equity risk premium by country"],
  examples: ["EQRP"],
  usage: "EQRP",
  help: [
    "Prêmio de risco de ações por país (prêmio maduro + prêmio de risco-país), spread de default e rating, e o histórico do prêmio implícito do S&P 500 no fim de cada ano desde 1960, com média e percentil calculados aqui. Fonte: Aswath Damodaran (NYU Stern), atualizada uma ou duas vezes por ano: são estimativas, não cotações.",
    "Equity risk premium by country (mature premium + country risk premium), default spread and rating, and the history of the implied S&P 500 premium at each year end since 1960, with mean and percentile computed here. Source: Aswath Damodaran (NYU Stern), updated once or twice a year: estimates, not market quotes.",
  ],
  async render(v) {
    loading(v, "Damodaran (NYU Stern)");
    try {
      const d = await api("/api/eqrp", { signal: v.signal, timeoutMs: 90_000 });
      v.subtitle(t("Prêmio de risco de ações", "Equity risk premium"));
      const s = d.summary;
      const cols: Col<any>[] = [
        { key: "country", label: t("País", "Country") },
        { key: "region", label: t("Região", "Region") },
        { key: "rating", label: t("Rating", "Rating") },
        { key: "erp", label: "ERP %", num: true, fmt: (x) => pc(x) },
        { key: "crp", label: "CRP %", num: true, fmt: (x) => pc(x), headTitle: t("prêmio de risco-país", "country risk premium") },
        { key: "default_spread", label: t("Spread de default %", "Default spread %"), num: true, fmt: (x) => pc(x) },
        { key: "cds", label: "CDS %", num: true, fmt: (x) => pc(x) },
      ];
      const rows = d.countries ?? [];
      fill(v.body, el("div", { class: "ms" },
        el("div", { class: "kpis sm" },
          tile(t("Implícito S&P 500", "Implied S&P 500"), pc(s.erp), s.year ? t(`fim de ${s.year}`, `end of ${s.year}`) : null),
          tile(t("Média histórica", "Historical mean"), pc(s.mean), s.since ? `${t("desde", "since")} ${s.since}` : null, { calc: true }),
          tile(t("Percentil", "Percentile"), s.percentile === null ? null : num(s.percentile, 0), null, { calc: true }),
          tile(t("Mercado maduro", "Mature market"), pc(d.mature_erp), t("base dos países", "base of the countries")),
          tile(t("EUA (tabela por país)", "US (country table)"), pc(d.us_erp), null)),
        el("div", { class: "ms-charts" }, chart(t("Prêmio implícito do S&P 500, fim de ano", "Implied S&P 500 premium, year end"),
          (d.implied ?? []).map((r: any) => [`${r.year}-12-31`, r.erp]), (x) => `${num(x, 1)}%`)),
        sect(t("Por país", "By country")),
        el("div", { class: "ms-scroll" }, table(rows, cols, { onRow: (r) => { if (r.iso2) v.run(`COUN ${r.iso2}`); } })),
        el("div", { class: "note" }, bilingual(d.note)),
        sourceList(d.sources)));
      v.setExport(() => tableExport("erp_paises", rows, cols));
      statusOf(v, "Damodaran", d.sources, d.fixture, 30 * 24 * 60);
    } catch (e) {
      showError(v, e);
    }
  },
});
