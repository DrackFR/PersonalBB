// ILBE (worker: ilbe.py). Inflation breakevens: US Treasury nominal vs TIPS par curves (by tenor, 5y5y forward, history),
// Brazil B3 swaps DI × pré vs DI × IPCA (by tenor, history of pré, real and implied inflation) and Tesouro IPCA+ titles vs
// the pré swap curve; the euro area has no free real curve and the panel says so.
import { api, qs } from "../api";
import { register } from "../command";
import { date, t } from "../format";
import type { View } from "../types";
import { el, loading, showError, sourceBadge, table, type Col } from "../ui";
import { card, kpi, lineChart } from "./altdata";
import { bp, calc, dcLabel, errorsNote, n, pc, pick, signCls, source, tabs, tr } from "./ratesxkit";

const TABS = [["US", "EUA", "US"], ["BR", "Brasil", "Brazil"], ["EU", "Zona do euro", "Euro area"]] as const;
type Tab = (typeof TABS)[number][0];
const COLORS = ["var(--series-2)", "var(--series-6)", "var(--series-1)", "var(--series-3)", "var(--series-5)"];
const signed = (x: number | null | undefined) => el("span", { class: signCls(x) }, bp(x));

async function renderUS(v: View, root: HTMLElement, years: string) {
  loading(v, "US Treasury");
  let d: any;
  try { d = await api(`/api/ilbe?${qs({ region: "US", years })}`, { signal: v.signal, timeoutMs: 120_000 }); } catch (e) { return showError(v, e); }
  const cols: Col<any>[] = [
    { key: "years", label: t("Prazo", "Tenor"), fmt: (x) => `${x}${t("A", "Y")}` },
    { key: "nominal", label: t("Nominal", "Nominal"), num: true, fmt: (x) => pc(x) },
    { key: "real", label: t("Real (TIPS)", "Real (TIPS)"), num: true, fmt: (x) => pc(x) },
    { key: "bei", label: "Breakeven", num: true, fmt: (x) => calc(pc(x), t("nominal − real", "nominal − real")) },
    { key: "bei_fisher", label: "Fisher", num: true, fmt: (x) => calc(pc(x, 3), "(1+n)/(1+r) − 1") },
    { key: "d1M", label: "Δ 1M (bp)", num: true, fmt: signed },
    { key: "d1Y", label: "Δ 1A (bp)", num: true, fmt: signed },
  ];
  const ten = d.rows.find((r: any) => r.years === 10);
  const hist = Object.entries(d.history as Record<string, any[]>);
  const dates = hist[0]?.[1].map((p: any) => p.date) ?? [];
  const b = lineChart(v, 240, hist.map(([k, pts], i) => ({ name: `${k}${t("A", "Y")}`, color: COLORS[i], dates, values: pts.map((p: any) => p.value) })), (x) => pc(x));
  root.replaceChildren(
    el("div", { class: "alt-kpis" }, kpi(t("Breakeven 10A", "10Y breakeven"), pc(ten?.bei), date(d.date)),
      kpi(t("5A5A forward (aprox.)", "5y5y forward (approx.)"), pc(d.fwd5y5y), t("das curvas par", "from the par curves"))),
    card(`${t("Breakevens por prazo", "Breakevens by tenor")} · ${date(d.date)}`, table(d.rows, cols, { kit: false })),
    card(`${t("Histórico", "History")} · ${years}${t(" anos", "y")}`,
      el("div", { class: "rx-chips" }, ...["1", "2", "5", "10"].map((y) => el("button", { class: `chip${y === years ? " on" : ""}`, onclick: () => v.retail(["US", "Y", y]) }, `${y}${t("a", "y")}`))),
      b.wrap),
    el("div", { class: "alt-note" }, tr([d.note.pt, d.note.en])), source(d));
  requestAnimationFrame(b.draw);
  v.status({ source: d.source, event: d.date, ...sourceBadge(d.source, d.fetched_at, 360, false) });
}

async function renderBR(v: View, root: HTMLElement, step: string) {
  loading(v, "B3 · Tesouro Transparente");
  let d: any;
  try { d = await api(`/api/ilbe?${qs({ region: "BR", step })}`, { signal: v.signal, timeoutMs: 180_000 }); } catch (e) { return showError(v, e); }
  const parts: (Node | null)[] = [];
  const sw = d.swaps;
  if (sw) {
    const cols: Col<any>[] = [
      { key: "tenor", label: t("Prazo", "Tenor"), fmt: (x, r) => (r.interp ? calc(t(x, r.tenor_en), t("interpolado", "interpolated")) : t(x, r.tenor_en)) },
      { key: "du", label: "DU", num: true },
      { key: "pre", label: t("DI × pré", "DI × fixed"), num: true, fmt: (x) => pc(x, 3) },
      { key: "real", label: t("DI × IPCA (real)", "DI × IPCA (real)"), num: true, fmt: (x) => pc(x, 3) },
      { key: "bei", label: t("Inflação implícita", "Implied inflation"), num: true, fmt: (x) => calc(pc(x, 3), "(1+pré)/(1+real) − 1") },
    ];
    const keys = Object.keys(sw.history);
    const ds = sw.history[keys[0]]?.map((p: any) => p.date) ?? [];
    const chartBei = lineChart(v, 220, keys.map((k, i) => ({ name: dcLabel(Number(k)), color: COLORS[i % COLORS.length], dates: ds,
      values: sw.history[k].map((p: any) => p.value) })), (x) => pc(x));
    const chartPre = lineChart(v, 220, keys.map((k, i) => ({ name: `${t("pré", "fixed")} ${dcLabel(Number(k))}`, color: COLORS[i % COLORS.length], dates: ds,
      values: sw.history[k].map((p: any) => p.pre) })), (x) => pc(x));
    parts.push(card(`${t("Swaps B3: inflação implícita por prazo", "B3 swaps: implied inflation by tenor")} · ${date(sw.date)}`, table(sw.rows, cols, { kit: false }),
      el("div", { class: "alt-note" }, t("Prazos curtos refletem o IPCA já acumulado no mês (sazonalidade), não só expectativa.",
        "Short tenors reflect the IPCA already accrued in the month (seasonality), not only expectations.")), source(sw)));
    parts.push(card(`${t("Histórico", "History")} (${step === "W" ? t("semanal", "weekly") : t("mensal", "monthly")})`,
      el("div", { class: "rx-chips" }, el("button", { class: `chip${step === "W" ? " on" : ""}`, onclick: () => v.retail(["BR", "W"]) }, t("semanal", "weekly")),
        el("button", { class: `chip${step === "M" ? " on" : ""}`, onclick: () => v.retail(["BR", "M"]) }, t("mensal", "monthly"))),
      el("div", { class: "alt-grid2" }, chartBei.wrap, chartPre.wrap),
      sw.pending ? el("div", { class: "alt-note" }, t(`${sw.pending} pregões ainda não baixados — abra de novo para completar (até 8 arquivos por vez).`,
        `${sw.pending} sessions not downloaded yet — open again to complete (up to 8 files per call).`)) : null));
    requestAnimationFrame(() => { chartBei.draw(); chartPre.draw(); });
  }
  const tt = d.titles;
  if (tt) {
    const cols: Col<any>[] = [
      { key: "name", label: t("Título", "Title") },
      { key: "maturity", label: t("Vencimento", "Maturity"), fmt: (x) => date(x) },
      { key: "du", label: "DU", num: true },
      { key: "real", label: t("Taxa real", "Real yield"), num: true, fmt: (x) => pc(x, 2) },
      { key: "pre", label: t("Pré (swap)", "Fixed (swap)"), num: true, fmt: (x) => calc(pc(x, 3), t("swap DI × pré no vencimento", "DI × fixed swap at maturity")) },
      { key: "bei", label: t("Inflação implícita", "Implied inflation"), num: true, fmt: (x) => calc(pc(x, 3)) },
      { key: "macaulay", label: "Duration", num: true, fmt: (x) => calc(n(x, 2)) },
      { key: "modified", label: t("Dur. modificada", "Mod. duration"), num: true, fmt: (x) => calc(n(x, 2)) },
    ];
    parts.push(card(`${t("Tesouro IPCA+ vs swap pré", "Tesouro IPCA+ vs fixed swap")} · ${date(tt.date)}`, table(tt.rows, cols), source(tt)));
  }
  parts.push(errorsNote(d.errors), el("div", { class: "alt-note" }, tr([d.note.pt, d.note.en])));
  root.replaceChildren(...parts.filter(Boolean) as Node[]);
  v.status({ source: "B3 · Tesouro Transparente", ...sourceBadge("ILBE", d.fetched_at, 360, false) });
}

async function renderEU(v: View, root: HTMLElement) {
  try {
    const d: any = await api(`/api/ilbe?${qs({ region: "EU" })}`, { signal: v.signal });
    root.replaceChildren(card(t("Zona do euro", "Euro area"), el("div", { class: "alt-note" }, tr([d.note.pt, d.note.en]))));
  } catch (e) { showError(v, e); }
}

register({
  name: "ILBE",
  title: ["Inflação implícita (breakevens)", "Inflation breakevens"],
  usage: "ILBE [US|BR|EU] [Y 1|2|5|10] [W|M]",
  tails: ["US", "BR", "EU", "Y", "1", "2", "5", "10", "W", "M"],
  examples: ["ILBE", "ILBE BR", "ILBE US Y 5"],
  aliases: ["ILBI", "SWIL"],
  help: [
    "Inflação implícita. EUA: curvas par nominal e real (TIPS) do Treasury, breakeven por prazo (diferença e Fisher), 5A5A forward aproximado e histórico de 5, 10 e 30 anos. Brasil: swaps B3 DI × pré e DI × IPCA por prazo (inflação implícita e histórico semanal ou mensal, também da taxa pré) e títulos Tesouro IPCA+ (Tesouro Transparente) contra o swap pré no vencimento, com duration. Zona do euro: sem curva real gratuita.",
    "Implied inflation. US: Treasury nominal and real (TIPS) par curves, breakeven by tenor (difference and Fisher), approximate 5y5y forward and 5/10/30-year history. Brazil: B3 DI × fixed and DI × IPCA swaps by tenor (implied inflation and weekly or monthly history, the fixed rate too) and Tesouro IPCA+ titles (Tesouro Transparente) against the fixed swap at maturity, with duration. Euro area: no free real curve.",
  ],
  async render(v) {
    const tab = pick(v.ctx.tails, TABS.map((x) => x[0]), "US" as Tab);
    const yi = v.ctx.tails.findIndex((x) => x.toUpperCase() === "Y");
    const years = yi >= 0 && ["1", "2", "5", "10"].includes(v.ctx.tails[yi + 1]) ? v.ctx.tails[yi + 1] : "2";
    const step = v.ctx.tails.some((x) => x.toUpperCase() === "M") ? "M" : "W";
    v.tool.replaceChildren(tabs(TABS, tab, (x) => v.retail([x])));
    const root = el("div", { class: "alt-root" });
    v.body.replaceChildren(root);
    if (tab === "US") return renderUS(v, root, years);
    if (tab === "BR") return renderBR(v, root, step);
    return renderEU(v, root);
  },
});
