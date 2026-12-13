// ILBE (worker: ilbe.py). Inflation breakevens: US Treasury nominal vs TIPS par curves (by tenor, 5y5y forward, history),
// Brazil B3 swaps DI × pré vs DI × IPCA (by tenor, history of pré, real and implied inflation) and Tesouro IPCA+ titles vs
// the pré swap curve; euro area from the HICPx / French CPI inflation swaps on DTCC's public repository (with a synthetic
// real curve), UK from the BoE gilt / index-linked zero curves plus RPI swaps, every inflation swap curve side by side
// (SWIL), and the ANBIMA IMA linker indices (ILBI).
import { api, qs } from "../api";
import { register } from "../command";
import { date, t } from "../format";
import type { View } from "../types";
import { el, loading, showError, sourceBadge, table, type Col } from "../ui";
import { card, kpi, lineChart } from "./altdata";
import { bp, calc, dcLabel, errorsNote, n, pc, pick, signCls, source, tabs, tr } from "./ratesxkit";

const TABS = [["US", "EUA", "US"], ["BR", "Brasil", "Brazil"], ["EU", "Zona do euro", "Euro area"], ["UK", "Reino Unido", "UK"],
  ["SWAPS", "Swaps de inflação", "Inflation swaps"], ["IDX", "Índices de linkers", "Linker indices"]] as const;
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
    { key: "swap", label: t("Swap CPI", "CPI swap"), num: true, fmt: (x) => (x == null ? "—" : calc(pc(x, 3), t("Swap de inflação zero cupom, negócios DTCC", "Zero-coupon inflation swap, DTCC prints"))) },
    { key: "swap_basis_bp", label: t("Swap − TIPS (bp)", "Swap − TIPS (bp)"), num: true, fmt: signed },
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
    el("div", { class: "alt-note" }, tr([d.note.pt, d.note.en])), source(d),
    ...(d.swaps ? swapCards(v, d.swaps) : []), errorsNote(d.errors) ?? "");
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

/** Inflation-swap table (tenors × curves, Δ 1D, 5y5y) and, when the answer carries it, the history chart per curve. */
function swapCards(v: View, sw: any): HTMLElement[] {
  const tenors: string[] = sw.tenors;
  const cols: Col<any>[] = [
    { key: "name", label: t("Swap", "Swap"), fmt: (x) => tr(x) },
    ...tenors.map((k, i): Col<any> => ({ key: `t${i}`, label: k, num: true, fmt: (_: unknown, r: any) => {
      const x = r.rates[i];
      if (x == null) return "—";
      const c = r.chg?.["1D"]?.[i];
      return calc(pc(x, 3), `${t("Mediana dos últimos negócios", "Median of the last prints")} (${r.n[i]})${c != null ? ` · Δ 1D ${bp(c)}` : ""}`);
    } })),
    { key: "fwd5y5y", label: "5A5A", num: true, fmt: (x) => (x == null ? "—" : calc(pc(x, 3), t("Forward entre 5 e 10 anos", "Forward between 5 and 10 years"))) },
  ];
  const out: HTMLElement[] = [card(`${t("Swaps de inflação zero cupom", "Zero-coupon inflation swaps")} · ${date(sw.date)}`, table(sw.rows, cols, { kit: false }), source(sw))];
  const draws: (() => void)[] = [];
  for (const [cid, h] of Object.entries((sw.history ?? {}) as Record<string, Record<string, any[]>>)) {
    const series = Object.entries(h).filter(([, pts]) => pts.length > 1);
    if (!series.length) continue;
    const b = lineChart(v, 200, series.map(([k, pts], i) => ({ name: k === "5y5y" ? t("5A5A", "5y5y") : k, color: COLORS[i % COLORS.length],
      dates: pts.map((p) => p.date), values: pts.map((p) => p.value) })), (x) => pc(x));
    out.push(card(`${cid} · ${t("histórico das sessões guardadas", "history of the stored sessions")}`, b.wrap,
      sw.pending ? el("div", { class: "alt-note" }, t(`${sw.pending} sessões ainda não baixadas — o histórico cresce a cada abertura.`,
        `${sw.pending} sessions not downloaded yet — the history grows each time the panel opens.`)) : null));
    draws.push(b.draw);
  }
  requestAnimationFrame(() => draws.forEach((f) => f()));
  return out;
}

async function renderEU(v: View, root: HTMLElement) {
  loading(v, "DTCC SDR · ECB");
  let d: any;
  try { d = await api(`/api/ilbe?${qs({ region: "EU" })}`, { signal: v.signal, timeoutMs: 180_000 }); } catch (e) { return showError(v, e); }
  const cols: Col<any>[] = [
    { key: "years", label: t("Prazo", "Tenor"), fmt: (x) => `${x}${t("A", "Y")}` },
    { key: "nominal", label: t("Nominal AAA (BCE)", "Nominal AAA (ECB)"), num: true, fmt: (x) => pc(x, 3) },
    { key: "swap_bei", label: t("Swap HICPx", "HICPx swap"), num: true, fmt: (x) => (x == null ? "—" : calc(pc(x, 3), "DTCC")) },
    { key: "real", label: t("Real sintética", "Synthetic real"), num: true, fmt: (x) => (x == null ? "—" : calc(pc(x, 3), "(1+n)/(1+swap) − 1")) },
  ];
  root.replaceChildren(...swapCards(v, d.swaps),
    ...(d.real ? [card(t("Taxa real sintética do euro", "Synthetic euro real rate"), table(d.real, cols, { kit: false }))] : []),
    errorsNote(d.errors) ?? "", el("div", { class: "alt-note" }, tr([d.note.pt, d.note.en])));
  v.status({ source: d.swaps.source, event: d.swaps.date, ...sourceBadge("ILBE", d.fetched_at, 360, !!d.fixture) });
}

async function renderUK(v: View, root: HTMLElement, years: string) {
  loading(v, "Bank of England · DTCC SDR");
  let d: any;
  try { d = await api(`/api/ilbe?${qs({ region: "UK", years })}`, { signal: v.signal, timeoutMs: 180_000 }); } catch (e) { return showError(v, e); }
  const parts: (HTMLElement | null)[] = [];
  const g = d.gilts;
  if (g) {
    const cols: Col<any>[] = [
      { key: "years", label: t("Prazo", "Tenor"), fmt: (x) => `${x}${t("A", "Y")}` },
      { key: "nominal", label: t("Nominal (gilts)", "Nominal (gilts)"), num: true, fmt: (x) => pc(x, 3) },
      { key: "real", label: t("Real (index-linked)", "Real (index-linked)"), num: true, fmt: (x) => pc(x, 3) },
      { key: "implied", label: t("Inflação implícita RPI", "Implied RPI inflation"), num: true, fmt: (x) => pc(x, 3) },
      { key: "d1M", label: "Δ 1M (bp)", num: true, fmt: signed },
      { key: "d1Y", label: "Δ 1A (bp)", num: true, fmt: signed },
    ];
    const hist = Object.entries(g.history as Record<string, any[]>);
    const b = lineChart(v, 220, hist.map(([k, pts], i) => ({ name: `${k}${t("A", "Y")}`, color: COLORS[i], dates: pts.map((p) => p.date), values: pts.map((p) => p.value) })), (x) => pc(x));
    parts.push(el("div", { class: "alt-kpis" }, kpi(t("RPI implícito 10A", "10Y implied RPI"), pc(g.rows.find((r: any) => r.years === 10)?.implied), date(g.date)),
        kpi(t("5A5A forward", "5y5y forward"), pc(g.fwd5y5y), t("calculado", "computed"))),
      card(`${t("Curvas zero do BoE", "BoE zero curves")} · ${date(g.date)}`, table(g.rows, cols, { kit: false }), source(g)),
      card(`${t("RPI implícito — histórico", "Implied RPI — history")} · ${years}${t(" anos", "y")}`,
        el("div", { class: "rx-chips" }, ...["1", "2", "5", "10"].map((y) => el("button", { class: `chip${y === years ? " on" : ""}`, onclick: () => v.retail(["UK", "Y", y]) }, `${y}${t("a", "y")}`))),
        b.wrap));
    requestAnimationFrame(b.draw);
  }
  if (d.swaps) parts.push(...swapCards(v, d.swaps));
  parts.push(errorsNote(d.errors), el("div", { class: "alt-note" }, tr([d.note.pt, d.note.en])));
  root.replaceChildren(...parts.filter(Boolean) as HTMLElement[]);
  v.status({ source: "Bank of England · DTCC SDR", ...sourceBadge("ILBE", d.fetched_at, 360, !!d.fixture) });
}

async function renderSwaps(v: View, root: HTMLElement) {
  loading(v, "DTCC SDR");
  let d: any;
  try { d = await api(`/api/swpc/inflation`, { signal: v.signal, timeoutMs: 180_000 }); } catch (e) { return showError(v, e); }
  root.replaceChildren(...swapCards(v, d), el("div", { class: "alt-note" }, tr([d.method.pt, d.method.en])));
  v.status({ source: d.source, event: d.date, ...sourceBadge("SWIL", d.fetched_at, 360, !!d.fixture) });
}

async function renderIdx(v: View, root: HTMLElement) {
  loading(v, "ANBIMA");
  let d: any;
  try { d = await api(`/api/ilbe/indices`, { signal: v.signal, timeoutMs: 120_000 }); } catch (e) { return showError(v, e); }
  const ret = (x: number | null) => (x == null ? "—" : el("span", { class: signCls(x) }, pc(x, 2)));
  const cols: Col<any>[] = [
    { key: "name", label: t("Índice", "Index"), fmt: (x, r) => (r.linker ? el("b", {}, x) : x) },
    { key: "level", label: t("Número-índice", "Level"), num: true, fmt: (x) => n(x, 2) },
    { key: "d1", label: t("Dia", "Day"), num: true, fmt: ret },
    { key: "mtd", label: t("Mês", "MTD"), num: true, fmt: ret },
    { key: "ytd", label: t("Ano", "YTD"), num: true, fmt: ret },
    { key: "m12", label: "12M", num: true, fmt: ret },
    { key: "duration_years", label: t("Duration (anos)", "Duration (years)"), num: true, fmt: (x) => calc(n(x, 2), t("DU / 252", "BD / 252")) },
    { key: "yield", label: "Yield", num: true, fmt: (x) => pc(x, 2) },
    { key: "weight", label: t("Peso", "Weight"), num: true, fmt: (x) => pc(x, 1) },
  ];
  const parts: HTMLElement[] = [card(`${t("Índices ANBIMA (IMA)", "ANBIMA indices (IMA)")} · ${date(d.date)}`, table(d.rows, cols, { kit: false }), source(d))];
  const hist = Object.entries(d.history as Record<string, any[]>).filter(([, pts]) => pts.length > 1);
  if (hist.length) {
    const b = lineChart(v, 220, hist.map(([k, pts], i) => ({ name: k, color: COLORS[i % COLORS.length], dates: pts.map((p) => p.date), values: pts.map((p) => p.yield) })), (x) => pc(x));
    parts.push(card(t("Yield real — dias lidos pelo app", "Real yield — days read by the app"), b.wrap));
    requestAnimationFrame(b.draw);
  }
  parts.push(el("div", { class: "alt-note" }, tr([d.note.pt, d.note.en])));
  root.replaceChildren(...parts);
  v.status({ source: d.source, event: d.date, ...sourceBadge("ILBI", d.fetched_at, 360, !!d.fixture) });
}

const HELP: [string, string] = [
  "Inflação implícita. EUA: curvas par nominal e real (TIPS) do Treasury, breakeven por prazo (diferença e Fisher), 5A5A forward aproximado, histórico de 5, 10 e 30 anos e o swap CPI-U (negócios DTCC) com a base swap − TIPS. Brasil: swaps B3 DI × pré e DI × IPCA por prazo (inflação implícita e histórico semanal ou mensal, também da taxa pré) e títulos Tesouro IPCA+ contra o swap pré no vencimento, com duration. Zona do euro: swaps de inflação HICPx e CPI França do repositório DTCC, 5A5A, histórico e taxa real sintética (curva AAA do BCE deflacionada). Reino Unido: curvas zero do BoE (gilts, index-linked, RPI implícito) e swaps RPI. Swaps: todas as curvas de swap de inflação lado a lado (SWIL). Índices: família IMA da ANBIMA (IMA-B, IMA-B 5, IMA-B 5+…) (ILBI).",
  "Implied inflation. US: Treasury nominal and real (TIPS) par curves, breakeven by tenor (difference and Fisher), approximate 5y5y forward, 5/10/30-year history and the CPI-U swap (DTCC prints) with the swap − TIPS basis. Brazil: B3 DI × fixed and DI × IPCA swaps by tenor (implied inflation and weekly or monthly history, the fixed rate too) and Tesouro IPCA+ titles against the fixed swap at maturity, with duration. Euro area: HICPx and French CPI inflation swaps from DTCC's repository, 5y5y, history and a synthetic real rate (ECB AAA curve deflated). UK: BoE zero curves (gilts, index-linked, implied RPI) and RPI swaps. Swaps: every inflation swap curve side by side (SWIL). Indices: ANBIMA's IMA family (IMA-B, IMA-B 5, IMA-B 5+…) (ILBI).",
];

function render(dflt: Tab) {
  return async (v: View) => {
    const tab = pick(v.ctx.tails, TABS.map((x) => x[0]), dflt);
    const yi = v.ctx.tails.findIndex((x) => x.toUpperCase() === "Y");
    const years = yi >= 0 && ["1", "2", "5", "10"].includes(v.ctx.tails[yi + 1]) ? v.ctx.tails[yi + 1] : "2";
    const step = v.ctx.tails.some((x) => x.toUpperCase() === "M") ? "M" : "W";
    v.tool.replaceChildren(tabs(TABS, tab, (x) => v.retail([x])));
    const root = el("div", { class: "alt-root" });
    v.body.replaceChildren(root);
    if (tab === "US") return renderUS(v, root, years);
    if (tab === "BR") return renderBR(v, root, step);
    if (tab === "UK") return renderUK(v, root, years);
    if (tab === "SWAPS") return renderSwaps(v, root);
    if (tab === "IDX") return renderIdx(v, root);
    return renderEU(v, root);
  };
}

const TAILS = [...TABS.map((x) => x[0]), "Y", "1", "2", "5", "10", "W", "M"];

register({
  name: "ILBE",
  title: ["Inflação implícita (breakevens)", "Inflation breakevens"],
  usage: "ILBE [US|BR|EU|UK|SWAPS|IDX] [Y 1|2|5|10] [W|M]",
  tails: TAILS,
  examples: ["ILBE", "ILBE BR", "ILBE US Y 5", "ILBE EU", "ILBE UK"],
  help: HELP,
  render: render("US"),
});

register({
  name: "SWIL",
  title: ["Swaps de inflação (EUA, euro, França, Reino Unido)", "Inflation swaps (US, euro, France, UK)"],
  usage: "SWIL",
  tails: TAILS,
  examples: ["SWIL"],
  help: HELP,
  render: render("SWAPS"),
});

register({
  name: "ILBI",
  title: ["Índices de títulos indexados à inflação (IMA)", "Inflation-linked bond indices (IMA)"],
  usage: "ILBI",
  tails: TAILS,
  examples: ["ILBI"],
  help: HELP,
  render: render("IDX"),
});
