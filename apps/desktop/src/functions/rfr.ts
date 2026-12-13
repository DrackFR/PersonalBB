// RFR / BTMM (worker: rfr.py; sources/rfr_feeds.py). Global overnight / risk-free reference rates (SOFR, EFFR, OBFR,
// €STR, SONIA, TONA, SARON, CORRA, CDI, Selic; AONIA unavailable) with changes, policy spread and compounded averages
// computed here (SOFR checked against the NY Fed's published averages), a history chart per rate, and the money-market
// panel per country (policy, overnight, 3M / 2Y / 10Y government rates; OIS where no free government rate exists), term
// rates (BBAM: compounded averages, term OIS, EURIBOR monthly, bills), US Treasury bills (BBTI) and emerging-market
// policy rates against their swap curves (EMMR).
import { api, qs } from "../api";
import { register } from "../command";
import { date, t } from "../format";
import type { View } from "../types";
import { el, loading, showError, sourceBadge, table, type Col } from "../ui";
import { card, lineChart } from "./altdata";
import { bp, calc, errorsNote, pc, pick, signCls, source, tabs, tr } from "./ratesxkit";

const TABS = [["RATES", "Taxas overnight", "Overnight rates"], ["MM", "Mercado monetário", "Money markets"], ["TERM", "Taxas a termo", "Term rates"],
  ["BILLS", "T-bills", "T-bills"], ["EM", "Emergentes", "Emerging markets"]] as const;
type Tab = (typeof TABS)[number][0];
const IDS = ["SOFR", "EFFR", "OBFR", "ESTR", "SONIA", "TONA", "SARON", "CORRA", "CDI", "SELIC"] as const;
const YEARS = ["1", "2", "5", "10"];

const signed = (x: number | null | undefined) => el("span", { class: signCls(x) }, bp(x));

function rateCols(open: (id: string) => void): Col<any>[] {
  return [
    { key: "id", label: t("Taxa", "Rate"), fmt: (x, r) => el("a", { href: "#", title: tr(r.name), onclick: (e: Event) => { e.preventDefault(); open(x); } }, x) },
    { key: "country", label: t("País", "Country"), fmt: (_, r) => tr(r.country_name) },
    { key: "date", label: t("Data", "Date"), fmt: (x) => date(x) },
    { key: "last", label: "% a.a.", num: true, fmt: (x) => pc(x, 3) },
    { key: "d1D", label: "Δ 1D", num: true, fmt: signed, headTitle: t("Variação vs o fixing anterior, bp", "Change vs the previous fixing, bp") },
    { key: "d1W", label: "Δ 1S", num: true, fmt: signed },
    { key: "d1M", label: "Δ 1M", num: true, fmt: signed },
    { key: "d1Y", label: "Δ 1A", num: true, fmt: signed },
    { key: "policy", label: t("Política", "Policy"), num: true, fmt: (x, r) => el("span", { title: tr(r.policy_name) }, pc(x, 2)) },
    { key: "spread_bp", label: t("vs política", "vs policy"), num: true, fmt: signed,
      headTitle: t("Taxa − juro de política (EUA: teto da meta), bp", "Rate − policy rate (US: top of the target range), bp") },
    ...(["1M", "3M", "6M"] as const).map((k): Col<any> => ({ key: `avg${k}`, label: `${t("Média", "Avg")} ${k}`, num: true,
      fmt: (x) => (x == null ? "—" : calc(pc(x, 4), t("Média composta in arrears, calculada aqui", "Compounded in arrears, computed here"))) })),
    { key: "basis", label: t("Base", "Basis") },
    { key: "admin", label: t("Administrador", "Administrator"), fmt: (x, r) => r.available === false ? el("span", { class: "rx-muted", title: r.error ?? tr(r.note) }, `${x} — ${t("indisponível", "unavailable")}`) : x },
  ];
}

async function renderRates(v: View, root: HTMLElement, focus: string | null, years: string) {
  loading(v, "NY Fed · ECB · BoE · BoJ · SNB · BoC · BCB");
  let d: any;
  try { d = await api(`/api/rfr`, { signal: v.signal, timeoutMs: 120_000 }); } catch (e) { return showError(v, e); }
  const open = (id: string) => v.retail(["RATES", id, ...(years !== "2" ? ["Y", years] : [])]);
  const sofr = d.rows.find((r: any) => r.id === "SOFR");
  const pub = sofr?.published;
  const check = pub ? el("div", { class: "alt-note" },
    `${t("Conferência SOFR", "SOFR check")} — ${t("calculado", "computed")} 1M/3M/6M: ${pc(sofr.avg1M, 4)} / ${pc(sofr.avg3M, 4)} / ${pc(sofr.avg6M, 4)} · `
    + `${t("NY Fed publicado", "NY Fed published")} (${date(pub.date)}): ${pc(pub.avg1M, 4)} / ${pc(pub.avg3M, 4)} / ${pc(pub.avg6M, 4)}`) : null;
  const unavailable = d.rows.filter((r: any) => r.available === false && r.note).map((r: any) => el("div", { class: "alt-note" }, `${r.id}: ${tr(r.note)}`));
  const chart = el("div");
  root.replaceChildren(
    card(t("Taxas de referência overnight", "Overnight reference rates"), table(d.rows, rateCols(open), { kit: false }), check, ...unavailable, errorsNote(d.errors),
      el("div", { class: "alt-note" }, tr([d.method.pt, d.method.en]))),
    chart);
  v.status({ source: "NY Fed · ECB · BoE · BoJ · SNB · BoC · BCB", ...sourceBadge("RFR", d.fetched_at, 180, false) });
  const id = focus ?? "SOFR";
  try {
    const h: any = await api(`/api/rfr/history?${qs({ id, years })}`, { signal: v.signal, timeoutMs: 120_000 });
    const dates = h.points.map((p: any) => p.date);
    const lines = [{ name: id, color: "var(--series-2)", dates, values: h.points.map((p: any) => p.value) }];
    if (h.policy.some((p: any) => p.value != null)) lines.push({ name: t("política", "policy"), color: "var(--text-muted)", dates: h.policy.map((p: any) => p.date), values: h.policy.map((p: any) => p.value) });
    const b = lineChart(v, 240, lines, (x) => pc(x, 2));
    const pickers = el("div", { class: "rx-chips" }, ...IDS.map((x) => el("button", { class: `chip${x === id ? " on" : ""}`, onclick: () => open(x) }, x)),
      ...YEARS.map((y) => el("button", { class: `chip${y === years ? " on" : ""}`, onclick: () => v.retail(["RATES", id, "Y", y]) }, `${y}${t("a", "y")}`)));
    chart.replaceChildren(card(`${tr(h.name)} · ${h.years}${t(" anos", "y")}`, pickers, b.wrap, source(h)));
    requestAnimationFrame(b.draw);
  } catch (e) {
    chart.replaceChildren(el("div", { class: "alt-note rx-err" }, String((e as Error).message ?? e)));
  }
}

async function renderMM(v: View, root: HTMLElement) {
  loading(v, t("curvas soberanas e taxas overnight", "sovereign curves and overnight rates"));
  let d: any;
  try { d = await api(`/api/rfr/mm`, { signal: v.signal, timeoutMs: 180_000 }); } catch (e) { return showError(v, e); }
  const cols: Col<any>[] = [
    { key: "country", label: t("País", "Country"), fmt: (_, r) => tr(r.country_name) },
    { key: "policy", label: t("Política", "Policy"), num: true, fmt: (x, r) => el("span", { title: tr(r.policy_name) }, pc(x, 2)) },
    { key: "overnight", label: "Overnight", num: true, fmt: (x, r) => el("span", { title: `${r.overnight_id} · ${date(r.overnight_date)}` }, pc(x, 3)) },
    { key: "on_vs_policy_bp", label: t("O/N − política", "O/N − policy"), num: true, fmt: signed },
    { key: "m3", label: "3M", num: true, fmt: (x, r) => srcMark(x, r.m3_src) },
    { key: "y2", label: "2A", num: true, fmt: (x, r) => srcMark(x, r.y2_src) },
    { key: "y10", label: "10A", num: true, fmt: (x) => pc(x, 3) },
    { key: "slope_2s10s_bp", label: "2s10s (bp)", num: true, fmt: signed },
    { key: "curve", label: t("Curva", "Curve"), fmt: (x, r) => x ? `${x} · ${date(r.curve_date)}` : "—" },
  ];
  root.replaceChildren(card(t("Mercado monetário por país", "Money markets by country"), table(d.rows, cols, { kit: false }),
    el("div", { class: "alt-note" }, tr([d.note.pt, d.note.en])), errorsNote(d.errors)));
  v.status({ source: "RFR + CURVE", ...sourceBadge("BTMM", d.fetched_at, 180, false) });
}

/** A value that came from another source than the row's government curve: italic (calc) with the source as tooltip. */
const srcMark = (x: number | null | undefined, src?: string) => (src && x != null ? calc(pc(x, 3), src) : pc(x, 3));

async function renderTerm(v: View, root: HTMLElement) {
  loading(v, "NY Fed · ECB · BoE · BoJ · SNB · BoC · BCB · DTCC · US Treasury");
  let d: any;
  try { d = await api(`/api/rfr/term`, { signal: v.signal, timeoutMs: 180_000 }); } catch (e) { return showError(v, e); }
  const computed = (r: any) => r.kind === "backward_computed" || r.kind === "forward_ois";
  const cols: Col<any>[] = [
    { key: "ccy", label: t("Moeda", "Ccy") },
    { key: "index", label: t("Índice", "Index") },
    { key: "kind", label: t("Tipo", "Kind"), fmt: (x) => tr(d.kinds[x] ?? [x, x]) },
    { key: "date", label: t("Data", "Date"), fmt: (x) => (String(x).length === 7 ? x : date(x)) },
    ...(d.tenors as string[]).map((k): Col<any> => ({ key: k, label: k, num: true,
      fmt: (_: unknown, r: any) => {
        const x = r.rates?.[k];
        if (x == null) return "—";
        const n = r.n?.[k];
        return computed(r) ? calc(pc(x, 3), r.kind === "forward_ois" ? t(`Mediana dos últimos negócios OIS${n ? ` (${n})` : ""}`, `Median of the last OIS prints${n ? ` (${n})` : ""}`) : t("Média composta calculada aqui", "Compounded average computed here")) : pc(x, 3);
      } })),
    { key: "source", label: t("Fonte", "Source"), fmt: (x, r) => (r.url ? el("a", { href: r.url, target: "_blank", rel: "noopener" }, x) : x) },
  ];
  root.replaceChildren(card(t("Taxas a termo por moeda", "Term rates by currency"), table(d.rows, cols, { kit: false }),
    el("div", { class: "alt-note" }, tr([d.note.pt, d.note.en])), errorsNote(d.errors)));
  v.status({ source: "NY Fed · ECB · DTCC · US Treasury", ...sourceBadge("BBAM", d.fetched_at, 180, !!d.fixture) });
}

async function renderBills(v: View, root: HTMLElement, years: string) {
  loading(v, "US Treasury");
  let d: any;
  try { d = await api(`/api/rfr/bills?${qs({ years })}`, { signal: v.signal, timeoutMs: 120_000 }); } catch (e) { return showError(v, e); }
  const cols: Col<any>[] = [
    { key: "weeks", label: t("Prazo", "Term"), fmt: (x) => `${x} ${t("sem.", "wk")}` },
    { key: "discount", label: t("Desconto", "Discount"), num: true, fmt: (x) => pc(x, 2), headTitle: t("Desconto bancário, ACT/360", "Bank discount, ACT/360") },
    { key: "coupon_eq", label: t("Rend. equiv.", "Coupon eq."), num: true, fmt: (x) => pc(x, 2), headTitle: t("Rendimento equivalente (base de cupom)", "Coupon-equivalent yield") },
    { key: "d1D", label: "Δ 1D", num: true, fmt: signed },
    { key: "d1W", label: "Δ 1S", num: true, fmt: signed },
    { key: "d1M", label: "Δ 1M", num: true, fmt: signed },
    { key: "d1Y", label: "Δ 1A", num: true, fmt: signed },
  ];
  const colors = ["var(--series-1)", "var(--series-2)", "var(--series-3)", "var(--series-4)"];
  const lines = Object.entries(d.history as Record<string, any[]>).map(([w, pts], i) => ({ name: `${w} ${t("sem.", "wk")}`, color: colors[i % 4],
    dates: pts.map((p) => p.date), values: pts.map((p) => p.value) }));
  const b = lineChart(v, 240, lines, (x) => pc(x, 2));
  const pickers = el("div", { class: "rx-chips" }, ...["1", "2", "5"].map((y) => el("button", { class: `chip${y === String(d.years) ? " on" : ""}`, onclick: () => v.retail(["BILLS", "Y", y]) }, `${y}${t("a", "y")}`)));
  root.replaceChildren(card(`${t("T-bills dos EUA", "US Treasury bills")} · ${date(d.date)}`, table(d.rows, cols, { kit: false }),
    el("div", { class: "alt-note" }, tr([d.note.pt, d.note.en])), source(d)),
    card(t("Rendimento equivalente — histórico", "Coupon-equivalent yield — history"), pickers, b.wrap));
  requestAnimationFrame(b.draw);
  v.status({ source: d.source, ...sourceBadge("BBTI", d.fetched_at, 180, !!d.fixture) });
}

async function renderEM(v: View, root: HTMLElement) {
  loading(v, "BIS · DTCC SDR");
  let d: any;
  try { d = await api(`/api/rfr/em`, { signal: v.signal, timeoutMs: 180_000 }); } catch (e) { return showError(v, e); }
  const swap = (k: string) => (x: number | null, r: any) => (x == null ? "—" : calc(pc(x, 3), t(`${r.curve} · mediana dos últimos negócios (${r.n?.[k] ?? "?"})`, `${r.curve} · median of the last prints (${r.n?.[k] ?? "?"})`)));
  const cols: Col<any>[] = [
    { key: "name", label: t("País", "Country"), fmt: (x) => tr(x) },
    { key: "policy", label: t("Política", "Policy"), num: true, fmt: (x, r) => el("span", { title: `BIS · ${date(r.policy_date)}` }, pc(x, 2)) },
    { key: "policy_chg_1y_bp", label: "Δ 12M", num: true, fmt: signed, headTitle: t("Variação do juro de política em 12 meses, bp", "Policy-rate change over 12 months, bp") },
    { key: "curve", label: t("Curva de swap", "Swap curve"), fmt: (x) => x ?? t("sem swap no DTCC", "no DTCC swap") },
    { key: "m3", label: "3M", num: true, fmt: swap("m3") },
    { key: "y1", label: "1A", num: true, fmt: swap("y1") },
    { key: "y2", label: "2A", num: true, fmt: swap("y2") },
    { key: "y1_vs_policy_bp", label: t("1A − política", "1Y − policy"), num: true, fmt: signed, headTitle: t("Altas (+) ou cortes (−) precificados em 12 meses, bp", "Hikes (+) or cuts (−) priced over 12 months, bp") },
    { key: "slope_2y_3m_bp", label: "2A − 3M", num: true, fmt: signed },
  ];
  root.replaceChildren(card(`${t("Juros de emergentes", "Emerging-market rates")}${d.swap_date ? ` · swaps ${date(d.swap_date)}` : ""}`, table(d.rows, cols, { kit: false }),
    el("div", { class: "alt-note" }, tr([d.note.pt, d.note.en])), errorsNote(d.errors)));
  v.status({ source: d.source, ...sourceBadge("EMMR", d.fetched_at, 180, !!d.fixture) });
}

function render(dflt: Tab) {
  return async (v: View) => {
    const tab = pick(v.ctx.tails, TABS.map((x) => x[0]), dflt);
    const focus = v.ctx.tails.map((x) => x.toUpperCase()).find((x) => (IDS as readonly string[]).includes(x)) ?? null;
    const yi = v.ctx.tails.findIndex((x) => x.toUpperCase() === "Y");
    const years = yi >= 0 && YEARS.includes(v.ctx.tails[yi + 1]) ? v.ctx.tails[yi + 1] : tab === "BILLS" ? "1" : "2";
    v.tool.replaceChildren(tabs(TABS, tab, (x) => v.retail([x])));
    const root = el("div", { class: "alt-root" });
    v.body.replaceChildren(root);
    if (tab === "MM") return renderMM(v, root);
    if (tab === "TERM") return renderTerm(v, root);
    if (tab === "BILLS") return renderBills(v, root, years);
    if (tab === "EM") return renderEM(v, root);
    return renderRates(v, root, focus, years);
  };
}

const HELP: [string, string] = [
  "Taxas overnight de referência de cada administrador, sem chave: SOFR, EFFR e OBFR (NY Fed), €STR (BCE), SONIA (BoE), TONA (BoJ), SARON (SNB), CORRA (BoC), CDI e Selic over (BCB). Último fixing, variações em bp, juro de política e spread, médias compostas in arrears de 1, 3 e 6 meses calculadas aqui (a SOFR é conferida com as médias publicadas pelo NY Fed) e o histórico com a política. AONIA (Austrália) fica indisponível: o RBA recusa clientes automáticos. Aba Mercado monetário: política, overnight, 3M, 2A e 10A por país (sem taxa soberana gratuita, o 3M/2A vem do OIS negociado no DTCC, em itálico). Aba Termo (BBAM): médias compostas publicadas ou calculadas, OIS a termo de 1S a 12M dos negócios DTCC, EURIBOR mensal (BCE) e T-bills. Aba T-bills (BBTI): taxas diárias do Tesouro dos EUA de 4 a 52 semanas. Aba Emergentes (EMMR): juro de política (BIS) de 19 emergentes contra os swaps da moeda.",
  "Overnight reference rates from each administrator, keyless: SOFR, EFFR and OBFR (NY Fed), €STR (ECB), SONIA (BoE), TONA (BoJ), SARON (SNB), CORRA (BoC), CDI and Selic over (BCB). Latest fixing, changes in bp, policy rate and spread, 1/3/6-month compounded-in-arrears averages computed here (SOFR is checked against the NY Fed's published averages) and the history with the policy rate. AONIA (Australia) is unavailable: the RBA refuses automated clients. Money markets tab: policy, overnight, 3M, 2Y and 10Y per country (without a free sovereign rate the 3M/2Y comes from the OIS traded on DTCC, in italics). Term tab (BBAM): published or computed compounded averages, 1W–12M term OIS from the DTCC prints, EURIBOR monthly (ECB) and T-bills. T-bills tab (BBTI): daily US Treasury rates from 4 to 52 weeks. Emerging tab (EMMR): policy rate (BIS) of 19 emerging economies against their currency's swaps.",
];

register({
  name: "RFR",
  title: ["Taxas overnight de referência (RFR)", "Overnight risk-free rates (RFR)"],
  usage: "RFR [RATES|MM|TERM|BILLS|EM] [SOFR|ESTR|SONIA|TONA|SARON|CORRA|CDI|…] [Y 1|2|5|10]",
  tails: [...TABS.map((x) => x[0]), ...IDS, "Y", ...YEARS],
  examples: ["RFR", "RFR RATES ESTR", "RFR MM", "RFR TERM", "RFR BILLS Y 2", "RFR EM"],
  aliases: ["FEDL", "MMR", "OLR", "GTMM"],
  help: HELP,
  render: render("RATES"),
});

register({
  name: "BTMM",
  title: ["Mercado monetário por país", "Money markets by country"],
  usage: "BTMM",
  tails: TABS.map((x) => x[0]),
  examples: ["BTMM"],
  help: HELP,
  render: render("MM"),
});

register({
  name: "BBAM",
  title: ["Taxas a termo (médias compostas, OIS, EURIBOR, bills)", "Term rates (compounded averages, OIS, EURIBOR, bills)"],
  usage: "BBAM",
  tails: TABS.map((x) => x[0]),
  examples: ["BBAM"],
  help: HELP,
  render: render("TERM"),
});

register({
  name: "BBTI",
  title: ["T-bills dos EUA", "US Treasury bills"],
  usage: "BBTI [Y 1|2|5]",
  tails: [...TABS.map((x) => x[0]), "Y", "1", "2", "5"],
  examples: ["BBTI", "BBTI Y 5"],
  help: HELP,
  render: render("BILLS"),
});

register({
  name: "EMMR",
  title: ["Juros de emergentes: política e swaps", "Emerging-market rates: policy and swaps"],
  usage: "EMMR",
  tails: TABS.map((x) => x[0]),
  examples: ["EMMR"],
  help: HELP,
  render: render("EM"),
});
