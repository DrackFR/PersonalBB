// SURV: what forecasters expect for the US, the euro area and Brazil (worker survfc.py, docs/survfc.md).
import { api } from "../api";
import { register } from "../command";
import { date, num, t } from "../format";
import { el, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { spread, surveyColumns, type SurveyLine } from "./macrosurv-core";
import { seg, sect, sourceList, statusOf } from "./macrosurv";

const AREAS = ["US", "XM", "BR"];
const WORDS: Record<string, string> = { EU: "XM", EA: "XM", EUR: "XM", USA: "US", BRA: "BR" };

register({
  name: "SURV",
  title: ["Projeções de juro, inflação e PIB", "Rate, inflation and GDP forecasts"],
  examples: ["SURV", "SURV XM", "SURV BR"],
  usage: "SURV [US|XM|BR]",
  help: [
    "O que os previsores esperam para os EUA, a zona do euro e o Brasil, lado a lado por ano: SPF do Fed da Filadélfia e projeções do FOMC; SPF e projeções do BCE; Focus do BCB; e o WEO do FMI como referência (é projeção, não sondagem). As definições diferem entre fontes e aparecem em cada linha; o que foi calculado aqui fica em itálico.",
    "What forecasters expect for the US, the euro area and Brazil, side by side by year: Philadelphia Fed SPF and FOMC projections; ECB SPF and staff projections; BCB Focus; and the IMF WEO as a reference (a projection, not a survey). Definitions differ between sources and are shown on each line; what is computed here is in italics.",
  ],
  tails: [...AREAS, "EU", "EA", "EUR", "USA", "BRA"],
  async render(v) {
    const area = v.ctx.tails.map((x) => WORDS[x] ?? x).find((x) => AREAS.includes(x)) ?? "US";
    v.tool.replaceChildren(seg([["US", t("EUA", "US")], ["XM", t("Zona do euro", "Euro area")], ["BR", t("Brasil", "Brazil")]]
      .map(([k, label]) => ({ label, on: k === area, run: () => v.retail([k]) }))));
    loading(v, "SPF, ECB, Focus, IMF");
    try {
      const d = await api("/api/surv", { signal: v.signal, timeoutMs: 180_000 });
      const found = d.areas.find((a: any) => a.code === area);
      v.subtitle(t(found.name_pt, found.name_en));
      const lt = t("Longo prazo", "Longer run");
      const blocks: HTMLElement[] = [];
      const exported: any[] = [];
      for (const variable of found.variables) {
        const lines: SurveyLine[] = variable.rows;
        const columns = surveyColumns(lines, d.years, d.long_run);
        if (!columns.length) continue;
        const rows = lines.map((l) => ({ source: l.source, definition: t(l.def_pt, l.def_en), round: l.round, computed: l.computed, ...l.values }) as Record<string, any>);
        const cols: Col<any>[] = [
          { key: "source", label: t("Fonte", "Source") },
          { key: "definition", label: t("Definição", "Definition") },
          { key: "round", label: t("Rodada", "Round"), fmt: (x) => (x && /^\d{4}-\d{2}-\d{2}/.test(x) ? date(x) : x) },
          ...columns.map((y): Col<any> => ({ key: y, label: y === d.long_run ? lt : y, num: true,
            fmt: (x, r) => (x === undefined || x === null ? null : el("span", { class: r.computed.includes(y) ? "ms-calc" : "" }, num(x, 2))) })),
        ];
        const gaps = columns.map((y) => [y, spread(lines, y)] as const).filter(([, s]) => s !== null);
        blocks.push(sect(t(variable.pt, variable.en), gaps.length ? el("span", { class: "ms-m", title: t("Maior menos menor entre as fontes; as definições diferem", "Highest less lowest across sources; definitions differ") },
          `${t("amplitude", "range")}: ${gaps.map(([y, s]) => `${y === d.long_run ? lt : y} ${num(s, 1)}`).join(" · ")}`) : null),
        el("div", { class: "ms-scroll" }, table(rows, cols, { sortable: false, kit: false })));
        exported.push(...rows.map((r) => ({ variable: t(variable.pt, variable.en), ...r })));
      }
      fill(v.body, el("div", { class: "ms" }, blocks, sourceList(d.sources)));
      const cols: Col<any>[] = [{ key: "variable", label: t("Variável", "Variable") }, { key: "source", label: t("Fonte", "Source") }, { key: "definition", label: t("Definição", "Definition") },
        { key: "round", label: t("Rodada", "Round") }, ...[...d.years, d.long_run].map((y: string) => ({ key: y, label: y === d.long_run ? lt : y }))];
      v.setExport(() => tableExport(`projecoes_${area}`, exported, cols));
      statusOf(v, "SPF · ECB · Focus · IMF", d.sources, d.fixture, 7 * 24 * 60);
    } catch (e) {
      showError(v, e);
    }
  },
});
