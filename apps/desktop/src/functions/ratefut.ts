// WBF / HG (worker: ratefut.py). Rate futures across exchanges — CME/CBOT (Treasury futures, SOFR 3M and Fed funds
// strips), ICE (gilts, EURIBOR 3M, SONIA 3M), Eurex (Schatz, Bobl, Bund, Buxl, BTP, OAT), OSE (JGB futures, TONA 3M) — with implied rates, the bond futures' implied
// yield and DV01 per contract, and the DV01 hedge of a position (typed DV01, a bond or a swap) with futures and swaps.
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, t } from "../format";
import type { View } from "../types";
import { el, loading, showError, sourceBadge, table, type Col } from "../ui";
import { card, kpi } from "./altdata";
import { bp, calc, errorsNote, n, pc, pick, signCls, tabs, tailValue, tr } from "./ratesxkit";

const TABS = [["FUT", "Futuros", "Futures"], ["HEDGE", "Hedge de DV01", "DV01 hedge"]] as const;
type Tab = (typeof TABS)[number][0];
const CCYS = ["USD", "EUR", "GBP", "JPY", "CHF", "BRL"];
const KINDS = [["bond", "Título", "Bond"], ["swap", "Swap", "Swap"], ["dv01", "DV01 direto", "DV01 typed"]] as const;
const signed = (x: number | null | undefined) => el("span", { class: signCls(x) }, bp(x));
const money = (x: number | null | undefined) => (x == null ? "—" : num(x, 0));

async function renderFut(v: View, root: HTMLElement) {
  loading(v, "CME · ICE · Eurex · JPX");
  let d: any;
  try { d = await api(`/api/ratefut`, { signal: v.signal, timeoutMs: 180_000 }); } catch (e) { return showError(v, e); }
  const bondCols: Col<any>[] = [
    { key: "name", label: t("Contrato", "Contract"), fmt: (x, r) => `${r.id} · ${tr(x)}` },
    { key: "exchange", label: t("Bolsa", "Exchange") },
    { key: "month", label: t("Vencimento", "Month"), fmt: (x) => x ?? "—" },
    { key: "last", label: t("Preço", "Price"), num: true, fmt: (x) => n(x, 3) },
    { key: "chg", label: "Δ", num: true, fmt: (x) => el("span", { class: signCls(x) }, n(x, 3)) },
    { key: "implied_yield", label: t("Taxa implícita", "Implied yield"), num: true,
      fmt: (x, r) => (x == null ? "—" : calc(pc(x, 3), t(`Título nocional ${r.coupon}% de ${r.ctd_years} anos ao preço do futuro (aprox. do CTD)`, `Notional ${r.coupon}% bond of ${r.ctd_years} years at the futures price (CTD proxy)`))) },
    { key: "dv01", label: t("DV01 / contrato", "DV01 / contract"), num: true, fmt: (x, r) => (x == null ? "—" : calc(`${money(x)} ${r.currency}`, t("Variação por −1 bp do título nocional × tamanho", "Change for −1 bp of the notional bond × size"))) },
    { key: "oi", label: t("Contratos em aberto", "Open interest"), num: true, fmt: (x) => money(x) },
    { key: "date", label: t("Data", "Date"), fmt: (x, r) => `${date(x)} · ${r.source}` },
  ];
  const stirCards = (d.stirs as any[]).filter((s) => s.strip.length).map((s) => {
    const cols: Col<any>[] = [
      { key: "month", label: t("Vencimento", "Month") },
      { key: "last", label: t("Preço", "Price"), num: true, fmt: (x) => n(x, 4) },
      { key: "implied", label: t("Taxa implícita", "Implied rate"), num: true, fmt: (x) => calc(pc(x, 3), "100 − " + t("preço", "price")) },
      { key: "chg_bp", label: "Δ (bp)", num: true, fmt: signed },
    ];
    return card(`${s.id} · ${tr(s.name)} · ${s.exchange} (${s.source}) · ${money(s.bp_value)} ${s.currency}/bp`, table(s.strip.slice(0, 12), cols, { kit: false }));
  });
  root.replaceChildren(
    card(t("Futuros de títulos", "Bond futures"), table(d.bonds, bondCols, { kit: false })),
    el("div", { class: "alt-grid2" }, ...stirCards),
    d.pending?.length ? el("div", { class: "alt-note" }, `${t("Eurex: ainda chegando (um pedido a cada 30 s; abra de novo em alguns instantes)", "Eurex: still arriving (one request every 30 s; reopen in a moment)")}: ${d.pending.join(", ")}`) : "",
    el("div", { class: "alt-note" }, `${t("Sem fonte aberta", "No open source")}: ${d.unavailable.map((u: any) => u.name).join(", ")}`),
    errorsNote(d.errors) ?? "", el("div", { class: "alt-note" }, tr([d.note.pt, d.note.en])));
  v.status({ source: d.source, event: d.jpx_date ? `JPX ${date(d.jpx_date)}` : null, ...sourceBadge("WBF", d.fetched_at, 30, !!d.fixture) });
}

/** The hedge query from the tails: CCY, kind (BOND|SWAP|DV01) and KEY value pairs. */
function hedgeQuery(tails: string[]): Record<string, string> {
  const up = tails.map((x) => x.toUpperCase());
  const q: Record<string, string> = { ccy: up.find((x) => CCYS.includes(x)) ?? "USD" };
  q.kind = up.includes("SWAP") ? "swap" : up.includes("DV01") ? "dv01" : "bond";
  for (const [k, key] of [["DV01", "dv01"], ["FACE", "face"], ["CPN", "coupon"], ["MAT", "maturity"], ["YLD", "yield"], ["TENOR", "tenor"], ["N", "notional"]]) {
    const x = tailValue(tails, k);
    if (x) q[key] = x;
  }
  if (up.includes("PAY")) q.side = "pay";
  if (up.includes("RECEIVE")) q.side = "receive";
  return q;
}

async function renderHedge(v: View, root: HTMLElement) {
  const q = hedgeQuery(v.ctx.tails);
  const field = (name: string, label: string, value: string | undefined, ph: string, w = "7em") =>
    el("label", { class: "rx-field" }, label, el("input", { class: "field sm", name, value: value ?? "", placeholder: ph, style: { width: w } }));
  const select = (name: string, label: string, opts: readonly (readonly [string, string, string])[] | string[], cur: string) =>
    el("label", { class: "rx-field" }, label, el("select", { class: "field sm", name },
      ...opts.map((o) => { const [val, lab] = typeof o === "string" ? [o, o] : [o[0], t(o[1], o[2])]; return el("option", { value: val, selected: val === cur ? "" : undefined }, lab); })));
  const form = el("form", { class: "rx-form" },
    select("ccy", t("Moeda", "Currency"), CCYS, q.ccy), select("kind", t("Posição", "Position"), KINDS, q.kind),
    field("dv01", "DV01", q.dv01, t("ganho por −1 bp", "gain per −1 bp")),
    field("face", t("Face", "Face"), q.face, "1000000", "8em"), field("coupon", t("Cupom %", "Coupon %"), q.coupon, "4", "4em"),
    field("maturity", t("Vencimento", "Maturity"), q.maturity, "2036-11-15", "8em"), field("yield", t("Taxa %", "Yield %"), q.yield, "4.4", "4em"),
    field("tenor", t("Prazo swap", "Swap tenor"), q.tenor, "10Y", "4em"), field("notional", t("Nocional", "Notional"), q.notional, "10000000", "8em"),
    select("side", t("Swap: fixo", "Swap: fixed"), [["receive", "recebe", "receive"], ["pay", "paga", "pay"]] as const, q.side ?? "receive"),
    el("button", { class: "btn sm", type: "submit" }, t("Calcular", "Compute")));
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const f = new FormData(form as HTMLFormElement);
    const g = (k: string) => String(f.get(k) ?? "").trim();
    const kind = g("kind");
    const tails = ["HEDGE", g("ccy"), kind.toUpperCase()];
    const keys: [string, string][] = kind === "dv01" ? [["DV01", "dv01"]] : kind === "bond" ? [["FACE", "face"], ["CPN", "coupon"], ["MAT", "maturity"], ["YLD", "yield"]]
      : [["TENOR", "tenor"], ["N", "notional"]];
    for (const [k, key] of keys) if (g(key)) tails.push(k, g(key));
    if (kind === "swap") tails.push(g("side") === "pay" ? "PAY" : "RECEIVE");
    v.retail(tails);
  });
  const out = el("div");
  root.replaceChildren(card(t("Posição a proteger", "Position to hedge"), form), out);
  if (q.kind === "bond" && !q.yield) {
    out.replaceChildren(el("div", { class: "alt-note" }, t("Informe a taxa do título (ou escolha DV01 direto ou swap) e calcule.", "Give the bond's yield (or pick DV01 typed or swap) and compute.")));
    return;
  }
  loading(v, "CME · ICE · Eurex · JPX · DTCC");
  let d: any;
  try { d = await api(`/api/ratefut/hedge?${qs(q)}`, { signal: v.signal, timeoutMs: 180_000 }); } catch (e) { return showError(v, e); }
  const cols: Col<any>[] = [
    { key: "instrument", label: t("Instrumento", "Instrument"), fmt: (x, r) => `${x} · ${tr(r.name)}` },
    { key: "exchange", label: t("Bolsa", "Exchange") },
    { key: "per_contract", label: t("DV01 / contrato", "DV01 / contract"), num: true, fmt: (x) => calc(money(x)) },
    { key: "contracts", label: t("Contratos", "Contracts"), num: true, fmt: (x) => el("b", { class: signCls(x) }, x == null ? "—" : num(x, 1)) },
    { key: "implied_yield", label: t("Taxa implícita", "Implied yield"), num: true, fmt: (x) => (x == null ? "—" : calc(pc(x, 3))) },
  ];
  const swapCols: Col<any>[] = [
    { key: "tenor", label: t("Prazo", "Tenor") },
    { key: "par", label: t("Taxa par", "Par rate"), num: true, fmt: (x) => calc(pc(x, 3)) },
    { key: "pv01_per_mm", label: t("PV01 por 1 mi", "PV01 per 1 mn"), num: true, fmt: (x) => calc(money(x)) },
    { key: "side", label: t("Fixo", "Fixed"), fmt: (x) => (x === "pay" ? t("pagar", "pay") : t("receber", "receive")) },
    { key: "notional", label: t("Nocional", "Notional"), num: true, fmt: (x) => el("b", {}, money(x)) },
  ];
  out.replaceChildren(
    el("div", { class: "alt-kpis" }, kpi(`DV01 (${d.currency})`, money(d.dv01), t("ganho por −1 bp", "gain per −1 bp"), `rx-calc ${signCls(d.dv01)}`)),
    card(t("Hedge com futuros", "Futures hedge"), d.futures.length ? table(d.futures, cols, { kit: false }) : el("div", { class: "alt-note" }, t("Sem futuro com preço nesta moeda.", "No priced future in this currency."))),
    d.swaps ? card(`${t("Hedge com swap", "Swap hedge")} · ${d.swap_curve}`, table(d.swaps, swapCols, { kit: false })) : "",
    errorsNote(d.errors) ?? "", el("div", { class: "alt-note" }, tr([d.method.pt, d.method.en])));
  v.status({ source: "CME · ICE · Eurex · JPX · DTCC", ...sourceBadge("HG", d.fetched_at, 30, !!d.fixture) });
}

function render(dflt: Tab) {
  return async (v: View) => {
    const tab = pick(v.ctx.tails, TABS.map((x) => x[0]), dflt);
    v.tool.replaceChildren(tabs(TABS, tab, (x) => v.retail([x])));
    const root = el("div", { class: "alt-root" });
    v.body.replaceChildren(root);
    return tab === "HEDGE" ? renderHedge(v, root) : renderFut(v, root);
  };
}

const HELP: [string, string] = [
  "Futuros de juros de várias bolsas, sem chave: CME/CBOT (Treasuries 2, 5, 10 anos, Ultra 10, T-Bond, Ultra Bond; strips de SOFR 3M e Fed funds), ICE (Long, Medium e Short Gilt; strips de EURIBOR 3M e SONIA 3M), Eurex (Schatz, Bobl, Bund, Buxl, OAT, BTP curto e longo; ajuste do último pregão) e OSE (JGB 5, 10 e 20 anos; strip de TONA 3M), com taxa implícita, rendimento implícito e DV01 por contrato dos futuros de títulos (título nocional como aproximação do mais barato para entregar). Aba Hedge (HG): o DV01 de uma posição — digitado, de um título (face, cupom, vencimento, taxa) ou de um swap (prazo, nocional, lado) — e quantos contratos de cada futuro, ou que nocional de swap, o anulam.",
  "Rate futures across exchanges, keyless: CME/CBOT (2, 5, 10-year Treasuries, Ultra 10, T-Bond, Ultra Bond; 3M SOFR and Fed funds strips), ICE (Long, Medium and Short Gilt; 3M EURIBOR and 3M SONIA strips), Eurex (Schatz, Bobl, Bund, Buxl, OAT, short and long BTP; last day's settlement) and OSE (5, 10 and 20-year JGB; 3M TONA strip), with implied rates, and the bond futures' implied yield and DV01 per contract (a notional bond as cheapest-to-deliver proxy). Hedge tab (HG): a position's DV01 — typed, from a bond (face, coupon, maturity, yield) or from a swap (tenor, notional, side) — and how many contracts of each future, or what swap notional, offset it.",
];
const TAILS = [...TABS.map((x) => x[0]), ...CCYS, "BOND", "SWAP", "DV01", "FACE", "CPN", "MAT", "YLD", "TENOR", "N", "PAY", "RECEIVE"];

register({
  name: "WBF",
  title: ["Futuros de juros (CME, ICE, Eurex, OSE)", "Rate futures (CME, ICE, Eurex, OSE)"],
  usage: "WBF [FUT|HEDGE]",
  tails: TAILS,
  examples: ["WBF", "WBF HEDGE USD DV01 10000"],
  help: HELP,
  render: render("FUT"),
});

register({
  name: "HG",
  title: ["Hedge de DV01 com futuros e swaps", "DV01 hedge with futures and swaps"],
  usage: "HG [USD|EUR|GBP|JPY|CHF|BRL] [BOND FACE n CPN c MAT data YLD y | SWAP TENOR 10Y N n PAY|RECEIVE | DV01 n]",
  tails: TAILS,
  aliases: ["FIHG", "FIGH"],
  examples: ["HG USD BOND FACE 10000000 CPN 4.25 MAT 2035-11-15 YLD 4.4", "HG GBP DV01 5000", "HG EUR SWAP TENOR 10Y N 25000000 RECEIVE"],
  help: HELP,
  render: render("HEDGE"),
});
