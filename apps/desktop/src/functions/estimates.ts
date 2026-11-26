// EST (estimates & surprise): the user's OWN estimates, not market consensus.
// Append-only like LEDGER: revisions and removals are new rows; the surprise table only
// uses an estimate dated before the actual was filed with CVM (point-in-time).
import { api, post, qs } from "../api";
import { register } from "../command";
import { big, date, num, pct, signClass, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, table, tableExport, toast, type Col } from "../ui";
import { openMenu } from "../menus";
import { withBar } from "./actbar";
import { fsConfigured, fsConsensus, fsNotice, fsSupported } from "./factsetkit";
import "./factset.css";

/** FactSet consensus by "metric|period" (display only: never saved or exported). */
type Cons = Map<string, { value: number; kind: string; fiscal_end: string }>;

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
const sect = (s: string) => el("div", { class: "sect" }, s);

register({
  name: "EST",
  title: ["Estimativas e surpresa", "Estimates & surprise"],
  needsSecurity: true,
  aliases: [],  // "EE" is the Earnings & Estimates screen (ee.ts) since 2026-11-16
  usage: "EST <TICKER>",
  help: [
    "Estimativas PRÓPRIAS do usuário (ou de uma casa/analista que você nomeia) — NÃO é consenso de mercado, que não existe de graça. Registre receita, EBITDA, EBIT, lucro, LPA, DPA, capex ou dívida líquida por ano (2026) ou trimestre (2026Q3), em R$ (não milhares; LPA/DPA por ação). Somente-acréscimo: revisões e remoções viram novas linhas. A surpresa compara o realizado na CVM (DFP/ITR, primeira versão entregue) com a última estimativa datada ANTES da entrega (DT_RECEB) — nunca com uma posterior. EBITDA, DPA e capex não têm realizado calculável a partir da CVM.",
    "The user's OWN estimates (or a broker/analyst you name) — NOT market consensus, which isn't available for free. Record revenue, EBITDA, EBIT, net income, EPS, DPS, capex or net debt per year (2026) or quarter (2026Q3), in R$ (not thousands; EPS/DPS per share). Append-only: revisions and removals are new rows. Surprise compares the CVM actual (DFP/ITR, first version filed) with the latest estimate dated BEFORE the filing (DT_RECEB) — never a later one. EBITDA, DPS and capex have no actual computable from CVM data.",
  ],
  async render(v) {
    const sec = v.ctx.security!;
    v.subtitle(sec);
    v.tool.replaceChildren(withBar(v, { sec, title: t("Estimativas e surpresa", "Estimates & Surprise"), fns: [["MODL", t("Modelo de estimativas", "Estimates model")],
      ["EE", t("Resultados e estimativas", "Earnings & estimates")], ["ANR", t("Recomendações de analistas", "Analyst recommendations")], ["ERN", t("Calendário de resultados", "Earnings calendar")]] }));
    loading(v, t("estimativas + CVM", "estimates + CVM"));
    try {
      const d = await api(`/api/estimates/${sec}`, { signal: v.signal });
      const hist = el("div");
      const pick = (r: any) => showHistory(v, hist, sec, r.metric, r.period);
      const cur = el("div", {}, currentTable(v, d.current, pick));
      const consBox = el("div");
      fill(v.body,
        el("div", { class: "note" }, t(
          "Estimativas próprias (suas ou de uma casa nomeada), não consenso de mercado.",
          "Your own estimates (or a named broker's), not market consensus.")),
        entryForm(v, sec),
        sect(t("Estimativas atuais", "Current estimates")),
        cur,
        consBox,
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
      // FactSet consensus beside your own numbers (when a key is saved); the export above stays your data only.
      if (!fixture && fsSupported(sec) && await fsConfigured()) {
        try {
          const c = await fsConsensus(sec, v.signal);
          const cons: Cons = new Map(c.items.map((i) => [`${i.metric}|${i.period}`, i]));
          fill(cur, currentTable(v, d.current, pick, cons));
          fill(consBox, sect(t("Consenso FactSet (maioria dos analistas)", "FactSet consensus (broker majority)")),
            c.no_coverage || !c.items.length ? el("div", { class: "empty" }, c.message ?? t("Sem consenso FactSet para este ativo", "No FactSet consensus for this security"))
              : consensusTable(c.items, c.currency),
            el("div", { class: "note fs-cons" }, `${fsNotice()} · ${t("valores em", "values in")} ${c.currency ?? "?"} ${t("(não milhares; LPA/DPA por ação)", "(not thousands; EPS/DPS per share)")}`));
        } catch (e) {
          if ((e as any)?.name !== "AbortError") fill(consBox, el("div", { class: "note" }, `FactSet: ${(e as Error).message}`));
        }
      }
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

/** Consensus matrix: one row per metric, one column per fiscal year (actuals greyed, estimates highlighted). */
function consensusTable(items: { metric: string; period: string; fiscal_end: string; kind: string; value: number }[], currency: string | null): HTMLElement {
  const periods = [...new Map(items.map((i) => [i.period, i])).values()].sort((a, b) => a.period.localeCompare(b.period));
  const rows = METRICS.filter(([k]) => items.some((i) => i.metric === k)).map(([k]) => {
    const r: any = { metric: k };
    for (const i of items) if (i.metric === k) r[i.period] = i.value;
    return r;
  });
  const cols: Col<any>[] = [
    { key: "metric", label: t("Métrica", "Metric"), fmt: (x) => metricLabel(x) },
    ...periods.map((p): Col<any> => ({
      key: p.period, num: true, label: `${p.period}${p.kind === "estimate" ? "E" : ""}`,
      cls: () => (p.kind === "estimate" ? "fs-fwd" : "muted"),
      fmt: (x, r) => (x == null ? "" : money(x, r.metric)),
      title: () => `${p.fiscal_end} · ${p.kind === "estimate" ? t("consenso", "consensus") : t("realizado FactSet", "FactSet actual")} · ${currency ?? ""}`,
    })),
  ];
  return table(rows, cols);
}

function currentTable(v: View, rows: any[], onPick: (r: any) => void, cons?: Cons): HTMLElement {
  if (!rows.length) {
    return el("div", { class: "empty" }, t("Nenhuma estimativa ainda — use o formulário acima", "No estimates yet — use the form above"));
  }
  const act = async (path: string, body: unknown) => {
    try { await post(path, body); v.retail(v.ctx.tails); } catch (e) { toast(String((e as Error).message)); }
  };
  // Inline editor: a row of fields under the estimate (Enter saves, Escape closes); one open at a time.
  const revise = (r: any, at: HTMLElement) => {
    const row = at.closest("tr"), body = row?.parentElement;
    if (!row || !body) return;
    const open = body.querySelector(".est-edit") as HTMLElement | null;
    const same = open?.dataset.id === String(r.id);
    open?.remove();
    if (same) return;
    const val = el("input", { class: "field sm num", value: String(r.value), inputmode: "decimal", "aria-label": t("Novo valor", "New value"), style: { width: "130px" } }) as HTMLInputElement;
    const asOf = el("input", { class: "field sm", type: "date", value: today(), max: today(), "aria-label": t("Data-base da revisão", "Revision as-of date") }) as HTMLInputElement;
    const note = el("input", { class: "field sm", placeholder: t("nota (opcional)", "note (optional)"), "aria-label": t("Nota", "Note"), style: { width: "180px" } }) as HTMLInputElement;
    const err = el("span", { class: "muted down" });
    const save = () => {
      const text = val.value.trim().replace(/\s/g, "").replace(/,(?=\d*$)/, ".");
      if (!text || !Number.isFinite(Number(text))) { err.textContent = t("valor inválido", "invalid value"); val.focus(); return; }
      if (!asOf.value) { err.textContent = t("informe a data-base", "enter the as-of date"); asOf.focus(); return; }
      act(`/api/estimates/${r.id}/revise`, { value: text, as_of: asOf.value, note: note.value });
    };
    const ed = el("tr", { class: "est-edit", "data-id": r.id }, el("td", { colspan: String(row.children.length) },
      el("span", { class: "chips est-pad" }, el("span", { class: "muted" }, `${t("Revisar", "Revise")} ${metricLabel(r.metric)} ${r.period} (#${r.id})`), val, asOf, note,
        el("button", { class: "btn sm primary", onclick: save }, t("Salvar", "Save")), el("button", { class: "btn sm", onclick: () => ed.remove() }, t("Cancelar", "Cancel")), err)));
    ed.addEventListener("click", (e) => e.stopPropagation());
    ed.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); save(); } else if (e.key === "Escape") { e.preventDefault(); ed.remove(); }
      e.stopPropagation();
    });
    row.after(ed);
    val.focus();
    val.select();
  };
  const remove = (r: any, at: HTMLElement) => openMenu(at, [
    { label: t(`Remover estimativa #${r.id}`, `Remove estimate #${r.id}`), head: t("Fica registrada no histórico", "Kept in history"), run: () => void act(`/api/estimates/${r.id}/remove`, {}) },
    { label: t("Cancelar", "Cancel"), run: () => {} },
  ], { plain: true });
  const stop = (fn: (at: HTMLElement) => void) => (e: Event) => { e.stopPropagation(); fn(e.currentTarget as HTMLElement); };
  const cols: Col<any>[] = [
    { key: "period", label: t("Período", "Period") },
    { key: "metric", label: t("Métrica", "Metric"), fmt: (x) => metricLabel(x) },
    { key: "source", label: t("Fonte", "Source") },
    { key: "value", label: t("Valor", "Value"), num: true, fmt: (x, r) => money(x, r.metric), title: (r) => num(r.value, PER_SHARE.has(r.metric) ? 4 : 0) },
    { key: "prev_value", label: t("Anterior", "Previous"), num: true, fmt: (x, r) => (x == null ? "" : money(x, r.metric)) },
    { key: "chg", label: "Δ%", num: true, raw: (r) => revChange(r),
      fmt: (_, r) => (revChange(r) == null ? "" : pct(revChange(r), 1)), cls: (_, r) => signClass(revChange(r)) },
    ...(cons ? [
      { key: "fs_cons", label: t("Consensoᶠ", "Consensusᶠ"), num: true, raw: (r: any) => cons.get(`${r.metric}|${r.period}`)?.value ?? null,
        cls: () => "fs-fwd", fmt: (_: any, r: any) => { const c = cons.get(`${r.metric}|${r.period}`); return c ? money(c.value, r.metric) : ""; },
        title: (r: any) => cons.get(`${r.metric}|${r.period}`)?.fiscal_end },
      { key: "fs_vs", label: t("Sua vs cons.ᶠ", "Yours vs cons.ᶠ"), num: true, raw: (r: any) => vsCons(r, cons),
        fmt: (_: any, r: any) => (vsCons(r, cons) == null ? "" : `${vsCons(r, cons)! > 0 ? "+" : ""}${pct(vsCons(r, cons), 1)}`),
        cls: (_: any, r: any) => signClass(vsCons(r, cons)) },
    ] as Col<any>[] : []),
    { key: "as_of", label: t("Data-base", "As of"), fmt: date },
    { key: "revisions", label: t("Rev.", "Rev."), num: true, fmt: (x) => (x ? String(x) : "") },
    { key: "note", label: t("Nota", "Note") },
    { key: "act", label: "", fmt: (_, r) => el("span", { class: "chips" },
        el("button", { class: "btn sm", onclick: stop((at) => revise(r, at)) }, t("revisar", "revise")),
        el("button", { class: "btn sm", onclick: stop((at) => remove(r, at)) }, t("remover", "remove"))) },
  ];
  return table(rows, cols, { sortable: true, onRow: onPick });
}

/** Your estimate vs the FactSet consensus for the same metric and fiscal year (annual periods only). */
function vsCons(r: any, cons: Cons): number | null {
  const c = cons.get(`${r.metric}|${r.period}`);
  return c && c.value ? (r.value - c.value) / Math.abs(c.value) : null;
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
    const filter = metric ? el("div", { class: "chips est-pad" },
      el("span", { class: "muted" }, `${metricLabel(metric)} ${period} `),
      el("button", { class: "btn sm", onclick: () => showHistory(v, target, sec) }, t("ver tudo", "show all"))) : null;
    fill(target, filter, d.items.length ? table(d.items.slice().reverse(), cols)
      : el("div", { class: "empty" }, t("Sem histórico", "No history")));
  } catch (e) {
    if ((e as any)?.name !== "AbortError") fill(target, el("div", { class: "note" }, String((e as Error).message)));
  }
}
