// EST (estimates & surprise): the user's OWN estimates, not market consensus.
// Append-only like LEDGER: revisions and removals are new rows; the surprise table only
// uses an estimate dated before the actual was filed with CVM (point-in-time).
import { api, post, qs } from "../api";
import { register } from "../command";
import { big, date, num, pct, signClass, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, table, tableExport, toast, type Col } from "../ui";

const METRICS: [key: string, pt: string, en: string][] = [
  ["receita", "Receita líquida", "Net revenue"],
  ["ebitda", "EBITDA", "EBITDA"],
  ["ebit", "EBIT", "EBIT"],
  ["lucro_liq", "Lucro líquido", "Net income"],
  ["lpa", "LPA (R$/ação)", "EPS (R$/share)"],
  ["dps", "DPA (R$/ação)", "DPS (R$/share)"],
  ["capex", "Capex", "Capex"],
  ["div_liq", "Dívida líquida", "Net debt"],
];
const PER_SHARE = new Set(["lpa", "dps"]);
/** Metrics where a higher actual than estimated is bad news (colour inverted). */
const LOWER_IS_BETTER = new Set(["div_liq", "capex"]);

const metricLabel = (k: string) => {
  const m = METRICS.find((x) => x[0] === k);
  return m ? t(m[1], m[2]) : k;
};
const money = (v: number | null | undefined, metric: string) =>
  v == null ? "—" : PER_SHARE.has(metric) ? num(v, 2) : big(v, 2);
const today = () => new Date().toISOString().slice(0, 10);
const sect = (s: string) => el("div", { class: "help" }, el("h3", {}, s));

register({
  name: "EST",
  title: ["Estimativas e surpresa", "Estimates & surprise"],
  needsSecurity: true,
  aliases: ["EE"],
  usage: "EST <TICKER>",
  help: [
    "Estimativas PRÓPRIAS do usuário (ou de uma casa/analista que você nomeia) — NÃO é consenso de mercado, que não existe de graça. Registre receita, EBITDA, EBIT, lucro, LPA, DPA, capex ou dívida líquida por ano (2026) ou trimestre (2026Q3), em R$ (não milhares; LPA/DPA por ação). Somente-acréscimo: revisões e remoções viram novas linhas. A surpresa compara o realizado na CVM (DFP/ITR, primeira versão entregue) com a última estimativa datada ANTES da entrega (DT_RECEB) — nunca com uma posterior. EBITDA, DPA e capex não têm realizado calculável a partir da CVM.",
    "The user's OWN estimates (or a broker/analyst you name) — NOT market consensus, which isn't available for free. Record revenue, EBITDA, EBIT, net income, EPS, DPS, capex or net debt per year (2026) or quarter (2026Q3), in R$ (not thousands; EPS/DPS per share). Append-only: revisions and removals are new rows. Surprise compares the CVM actual (DFP/ITR, first version filed) with the latest estimate dated BEFORE the filing (DT_RECEB) — never a later one. EBITDA, DPS and capex have no actual computable from CVM data.",
  ],
  async render(v) {
    const sec = v.ctx.security!;
    v.subtitle(sec);
    loading(v, t("estimativas + CVM", "estimates + CVM"));
    try {
      const d = await api(`/api/estimates/${sec}`, { signal: v.signal });
      const hist = el("div");
      fill(v.body,
        el("div", { class: "note" }, t(
          "Estimativas próprias (suas ou de uma casa nomeada), não consenso de mercado.",
          "Your own estimates (or a named broker's), not market consensus.")),
        entryForm(v, sec),
        sect(t("Estimativas atuais", "Current estimates")),
        currentTable(v, d.current, (r) => showHistory(v, hist, sec, r.metric, r.period)),
        sect(t("Surpresa (ponto no tempo)", "Surprise (point-in-time)")),
        surpriseTable(d.surprise),
        ...(d.errors ?? []).map((e: string) => el("div", { class: "note" }, e)),
        sect(t("Histórico de revisões", "Revision history")),
        hist);
      showHistory(v, hist, sec);
      v.setExport(() => tableExport(`estimativas_${sec}`, d.current, exportCols()));
      const fixture = !!d.fixture;
      v.status({ source: [t("estimativas manuais", "manual estimates"), d.actuals_source].filter(Boolean).join(" + "),
                 base: "BRL", badge: fixture ? "fixture" : "manual", badgeText: fixture ? "FIXTURE" : "Manual" });
    } catch (e) {
      showError(v, e);
    }
  },
});

// ------------------------------------------------------------------ entry form
function entryForm(v: View, sec: string): HTMLElement {
  const metric = el("select", {}, METRICS.map(([k, pt, en]) => el("option", { value: k }, t(pt, en)))) as HTMLSelectElement;
  const f = {
    period: el("input", { placeholder: "2026 / 2026Q3", style: { width: "100px", textTransform: "uppercase" } }) as HTMLInputElement,
    value: el("input", { type: "number", step: "any", style: { width: "140px" },
                         title: t("R$ (não milhares); LPA/DPA em R$ por ação", "R$ (not thousands); EPS/DPS in R$ per share") }) as HTMLInputElement,
    source: el("input", { value: "manual", style: { width: "130px" }, title: t("'manual' ou o nome da casa/analista", "'manual' or the broker/analyst name") }) as HTMLInputElement,
    as_of: el("input", { type: "date", value: today(), max: today() }) as HTMLInputElement,
    note: el("input", { style: { width: "180px" } }) as HTMLInputElement,
  };
  const add = async () => {
    try {
      await post("/api/estimates", { ticker: sec, metric: metric.value, period: f.period.value, value: f.value.value,
                                     source: f.source.value, as_of: f.as_of.value, note: f.note.value });
      toast(t("Estimativa registrada", "Estimate recorded"));
      v.retail(v.ctx.tails);
    } catch (e) {
      toast(String((e as Error).message));
    }
  };
  const form = el("div", { class: "form" },
    el("label", {}, t("Métrica", "Metric"), metric), el("label", {}, t("Período", "Period"), f.period),
    el("label", {}, t("Valor (R$)", "Value (R$)"), f.value), el("label", {}, t("Fonte", "Source"), f.source),
    el("label", {}, t("Data-base", "As of"), f.as_of), el("label", {}, t("Nota", "Note"), f.note),
    el("button", { class: "btn primary", onclick: add }, t("Registrar", "Add")));
  form.addEventListener("keydown", (e) => e.key === "Enter" && add());
  return form;
}

// ------------------------------------------------------------------ current estimates
const exportCols = (): Col<any>[] => [
  { key: "id", label: "#" },
  { key: "period", label: t("Período", "Period") },
  { key: "metric", label: t("Métrica", "Metric") },
  { key: "source", label: t("Fonte", "Source") },
  { key: "value", label: t("Valor", "Value") },
  { key: "as_of", label: t("Data-base", "As of") },
  { key: "note", label: t("Nota", "Note") },
];

function currentTable(v: View, rows: any[], onPick: (r: any) => void): HTMLElement {
  if (!rows.length) {
    return el("div", { class: "empty" }, t("Nenhuma estimativa ainda — use o formulário acima", "No estimates yet — use the form above"));
  }
  const act = async (path: string, body: unknown) => {
    try { await post(path, body); v.retail(v.ctx.tails); } catch (e) { toast(String((e as Error).message)); }
  };
  const revise = (r: any) => {
    const val = prompt(t(`Novo valor para ${metricLabel(r.metric)} ${r.period} (#${r.id}):`, `New value for ${metricLabel(r.metric)} ${r.period} (#${r.id}):`), String(r.value));
    if (val === null || val.trim() === "") return;
    const asOf = prompt(t("Data-base da revisão (AAAA-MM-DD):", "Revision as-of date (YYYY-MM-DD):"), today());
    if (asOf === null) return;
    const note = prompt(t("Nota (opcional):", "Note (optional):"), "") ?? "";
    act(`/api/estimates/${r.id}/revise`, { value: val.replace(",", "."), as_of: asOf, note });
  };
  const remove = (r: any) => {
    if (!confirm(t(`Remover estimativa #${r.id}? (fica registrada no histórico)`, `Remove estimate #${r.id}? (kept in history)`))) return;
    act(`/api/estimates/${r.id}/remove`, {});
  };
  const stop = (fn: () => void) => (e: Event) => { e.stopPropagation(); fn(); };
  const cols: Col<any>[] = [
    { key: "period", label: t("Período", "Period") },
    { key: "metric", label: t("Métrica", "Metric"), fmt: (x) => metricLabel(x) },
    { key: "source", label: t("Fonte", "Source") },
    { key: "value", label: t("Valor", "Value"), num: true, fmt: (x, r) => money(x, r.metric), title: (r) => num(r.value, PER_SHARE.has(r.metric) ? 4 : 0) },
    { key: "prev_value", label: t("Anterior", "Previous"), num: true, fmt: (x, r) => (x == null ? "" : money(x, r.metric)) },
    { key: "chg", label: "Δ%", num: true, raw: (r) => revChange(r),
      fmt: (_, r) => (revChange(r) == null ? "" : pct(revChange(r), 1)), cls: (_, r) => signClass(revChange(r)) },
    { key: "as_of", label: t("Data-base", "As of"), fmt: date },
    { key: "revisions", label: t("Rev.", "Rev."), num: true, fmt: (x) => (x ? String(x) : "") },
    { key: "note", label: t("Nota", "Note") },
    { key: "act", label: "", fmt: (_, r) => el("span", { class: "chips" },
        el("button", { class: "chip", onclick: stop(() => revise(r)) }, t("revisar", "revise")),
        el("button", { class: "chip", onclick: stop(() => remove(r)) }, t("remover", "remove"))) },
  ];
  return table(rows, cols, { sortable: true, onRow: onPick });
}

const revChange = (r: any): number | null =>
  r.prev_value == null || !r.prev_value ? null : (r.value - r.prev_value) / Math.abs(r.prev_value);

// ------------------------------------------------------------------ surprise
function surpriseTable(rows: any[]): HTMLElement {
  if (!rows.length) {
    return el("div", { class: "empty" }, t(
      "Sem realizados para os períodos estimados (ainda não divulgados, métrica não calculável ou dados CVM não carregados).",
      "No actuals for the estimated periods (not yet filed, metric not computable, or CVM data not loaded)."));
  }
  const tone = (x: number | null, r: any) => signClass(x == null ? null : LOWER_IS_BETTER.has(r.metric) ? -x : x);
  const cols: Col<any>[] = [
    { key: "period", label: t("Período", "Period"), fmt: (x, r) => (r.derived ? `${x}*` : x),
      title: (r) => r.derived ? t("Derivado (ex.: 4T = DFP anual − 9M do ITR)", "Derived (e.g. Q4 = DFP annual − ITR 9M)") : undefined },
    { key: "metric", label: t("Métrica", "Metric"), fmt: (x) => metricLabel(x) },
    { key: "source", label: t("Fonte", "Source") },
    { key: "actual", label: t("Realizado", "Actual"), num: true, fmt: (x, r) => money(x, r.metric),
      title: (r) => [`${r.doc} ${r.dt_refer}`, r.restated_value != null ? t(`reapresentado: ${money(r.restated_value, r.metric)}`, `restated: ${money(r.restated_value, r.metric)}`) : ""].filter(Boolean).join(" · ") },
    { key: "available_at", label: t("Divulgado", "Filed"), fmt: date },
    { key: "estimate", label: t("Estimativa", "Estimate"), num: true, fmt: (x, r) => (x == null ? "" : money(x, r.metric)),
      title: (r) => r.reason ?? undefined },
    { key: "estimate_as_of", label: t("Est. de", "Est. as of"), fmt: (x, r) => (x ? date(x) + (r.backfilled ? " ⚠" : "") : ""),
      title: (r) => r.backfilled ? t("Lançada no app após a divulgação: data-base autodeclarada (risco de look-ahead)", "Entered after the filing: self-declared as-of date (look-ahead risk)") : undefined },
    { key: "surprise_abs", label: t("Surpresa", "Surprise"), num: true, fmt: (x, r) => (x == null ? "" : money(x, r.metric)), cls: tone },
    { key: "surprise_pct", label: t("Surpresa %", "Surprise %"), num: true, fmt: (x) => (x == null ? "" : pct(x, 1)), cls: tone },
  ];
  return el("div", {}, table(rows, cols, { sortable: true }),
    el("div", { class: "note" }, t(
      "Realizado = primeira versão entregue à CVM; estimativa = última com data-base anterior à entrega (DT_RECEB). * derivado.",
      "Actual = first version filed with CVM; estimate = latest dated before the filing (DT_RECEB). * derived.")));
}

// ------------------------------------------------------------------ history
async function showHistory(v: View, target: HTMLElement, sec: string, metric?: string, period?: string) {
  try {
    const d = await api(`/api/estimates/${sec}/history?${qs({ metric, period })}`, { signal: v.signal });
    const cols: Col<any>[] = [
      { key: "id", label: "#", num: true },
      { key: "period", label: t("Período", "Period") },
      { key: "metric", label: t("Métrica", "Metric"), fmt: (x) => metricLabel(x) },
      { key: "source", label: t("Fonte", "Source") },
      { key: "value", label: t("Valor", "Value"), num: true, fmt: (x, r) => (r.deleted ? "" : money(x, r.metric)) },
      { key: "as_of", label: t("Data-base", "As of"), fmt: date },
      { key: "created_at", label: t("Lançado", "Entered"), fmt: date },
      { key: "kind", label: "", raw: (r) => r.supersedes_id,
        fmt: (_, r) => r.deleted ? t(`remove #${r.supersedes_id}`, `removes #${r.supersedes_id}`)
          : r.supersedes_id ? t(`revisa #${r.supersedes_id}`, `revises #${r.supersedes_id}`) : t("nova", "new") },
      { key: "note", label: t("Nota", "Note") },
    ];
    const filter = metric ? el("div", { class: "chips", style: { padding: "0 8px" } },
      el("span", { class: "muted" }, `${metricLabel(metric)} ${period} `),
      el("button", { class: "chip", onclick: () => showHistory(v, target, sec) }, t("ver tudo", "show all"))) : null;
    fill(target, filter, d.items.length ? table(d.items.slice().reverse(), cols)
      : el("div", { class: "empty" }, t("Sem histórico", "No history")));
  } catch (e) {
    if ((e as any)?.name !== "AbortError") fill(target, el("div", { class: "note" }, String((e as Error).message)));
  }
}
