// DLIB (worker: dlib.py). Conventions library of the main interest-rate swaps, rate futures and government bonds: day
// counts, frequencies, index and fixing, spot and payment lags, calendar, business-day rule, contract terms and quotation,
// each with the public document it comes from. Static data; search by text and filter by family. The PRICE tab (IRDD,
// DRVD) prices one trade's own terms — schedule, accruals, PV, par rate, DV01 — on the day's DTCC swap curve (irdd.py).
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, t } from "../format";
import type { View } from "../types";
import { el, loading, showError, sourceBadge, table, type Col } from "../ui";
import { card, kpi } from "./altdata";
import { calc, n, pc, signCls, source, tabs, tr, tradeQuery } from "./ratesxkit";

const FAMS = [["ALL", "Todos", "All"], ["OIS", "OIS", "OIS"], ["IRS", "Swaps", "Swaps"], ["INFL", "Inflação", "Inflation"], ["OPT", "Opções", "Options"],
  ["FUT", "Futuros", "Futures"], ["BOND", "Títulos", "Bonds"], ["PRICE", "Precificar operação", "Price a trade"]] as const;
const PRODUCTS = ["USD-SOFR-OIS", "USD-FF-OIS", "EUR-ESTR-OIS", "EUR-EURIBOR6M-IRS", "GBP-SONIA-OIS", "JPY-TONA-OIS", "CHF-SARON-OIS", "BRL-DIxPRE"];
const DCS = ["ACT/360", "ACT/365F", "30/360", "ACT/ACT", "BUS/252"];
type Fam = (typeof FAMS)[number][0];

function entry(e: any, fields: Record<string, [string, string]>) {
  const items = Object.entries(e.fields as Record<string, string>).flatMap(([k, val]) => [el("dt", {}, tr(fields[k] ?? [k, k])), el("dd", {}, val)]);
  return el("div", { class: "rx-entry" },
    el("h4", {}, `${e.id} · ${tr(e.name)}`, el("span", { class: "rx-tag" }, e.currency)),
    el("dl", { class: "rx-dl" }, ...items),
    el("div", { class: "alt-src" }, `${t("Fonte", "Source")}: `, el("a", { href: e.source, target: "_blank", rel: "noopener noreferrer" }, new URL(e.source).hostname),
      e.checked ? ` · ${t("conferido em", "checked on")} ${e.checked}`
        : el("span", { class: "rx-muted", title: t("Especificação padrão de mercado; confira na página oficial.", "Market-standard specification; check the official page.") }, ` · ${t("a conferir", "to be checked")}`)));
}

const money = (x: number | null | undefined) => (x == null ? "—" : num(x, 0));

async function renderPrice(v: View) {
  const q = tradeQuery(v.ctx.tails, PRODUCTS.map((x) => x.toUpperCase()));
  if (q.product) q.product = PRODUCTS.find((x) => x.toUpperCase() === q.product) ?? q.product;
  const field = (name: string, label: string, value: string | undefined, ph: string, w = "7em") =>
    el("label", { class: "rx-field" }, label, el("input", { class: "field sm", name, value: value ?? "", placeholder: ph, style: { width: w } }));
  const select = (name: string, label: string, opts: string[], cur: string | undefined, blank?: string) =>
    el("label", { class: "rx-field" }, label, el("select", { class: "field sm", name },
      ...(blank ? [el("option", { value: "" }, blank)] : []), ...opts.map((o) => el("option", { value: o, selected: o === cur ? "" : undefined }, o))));
  const form = el("form", { class: "rx-form" },
    select("product", t("Produto", "Product"), PRODUCTS, q.product ?? "USD-SOFR-OIS"),
    select("side", t("Fixo", "Fixed"), ["pay", "receive"], q.side ?? "pay"),
    field("tenor", t("Prazo", "Tenor"), q.tenor, "5Y", "5em"),
    field("start", t("Início", "Start"), q.start, "spot", "8em"),
    field("end", t("Fim", "End"), q.end, t("pelo prazo", "from tenor"), "8em"),
    field("notional", t("Nocional", "Notional"), q.notional, "10000000", "9em"),
    field("rate", t("Taxa fixa %", "Fixed rate %"), q.rate, "par", "6em"),
    select("fixed_months", t("Freq. fixa (meses)", "Fixed freq. (months)"), ["1", "3", "6", "12"], q.fixed_months, t("padrão", "standard")),
    select("fixed_dc", t("Base fixa", "Fixed day count"), DCS, q.fixed_dc, t("padrão", "standard")),
    el("button", { class: "btn sm", type: "submit" }, t("Calcular", "Price")));
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const f = new FormData(form as HTMLFormElement);
    const g = (k: string) => String(f.get(k) ?? "").trim();
    const tails = ["PRICE", g("product"), ...(g("tenor") && !g("end") ? [g("tenor")] : []), g("side") === "receive" ? "RECEIVE" : "PAY"];
    for (const [k, key] of [["K", "rate"], ["N", "notional"], ["START", "start"], ["END", "end"], ["FREQ", "fixed_months"], ["DC", "fixed_dc"]])
      if (g(key)) tails.push(k, g(key));
    v.retail(tails);
  });
  const out = el("div");
  v.body.replaceChildren(el("div", { class: "alt-root" }, card(t("Termos da operação", "Trade terms"), form), out));
  loading(v, "DTCC SDR");
  let d: any;
  try { d = await api(`/api/dlib/price?${qs(q)}`, { signal: v.signal, timeoutMs: 180_000 }); } catch (e) { return showError(v, e); }
  const legCols = (fl: boolean): Col<any>[] => [
    { key: "start", label: t("Início", "Start"), fmt: (x) => date(x) },
    { key: "end", label: t("Fim", "End"), fmt: (x) => date(x) },
    { key: "pay", label: t("Pagamento", "Payment"), fmt: (x) => date(x) },
    { key: "tau", label: t("Fração", "Accrual"), num: true, fmt: (x) => n(x, 6) },
    ...(fl ? [{ key: "rate", label: t("Taxa projetada", "Projected rate"), num: true, fmt: (x: number) => calc(pc(x, 4), t("forward da curva", "curve forward")) } as Col<any>] : []),
    { key: "amount", label: t("Fluxo", "Cash flow"), num: true, fmt: (x) => calc(money(x)) },
    { key: "df", label: "DF", num: true, fmt: (x) => calc(n(x, 6)) },
    { key: "pv", label: "PV", num: true, fmt: (x) => calc(money(x)) },
  ];
  const tm = d.terms;
  const termsLine = `${d.product} · ${t("fixo", "fixed")} ${tm.fixed_months ? `${tm.fixed_months}M` : t("zero cupom", "zero coupon")} ${tm.fixed_dc} · `
    + `${t("flutuante", "float")} ${tm.float_months ? `${tm.float_months}M` : t("zero cupom", "zero coupon")} ${tm.float_dc} · ${t("defasagem", "lag")} ${tm.lag} · `
    + `${tr(d.bdc_names[tm.bdc])} · ${t("calendário", "calendar")} ${tm.cal}`;
  out.replaceChildren(
    el("div", { class: "alt-kpis" },
      kpi(`NPV (${d.side === "pay" ? t("paga fixo", "pay fixed") : t("recebe fixo", "receive fixed")})`, money(d.npv), d.curve_name ? tr(d.curve_name) : d.curve, `rx-calc ${signCls(d.npv)}`),
      kpi(t("Taxa par", "Par rate"), pc(d.par_rate, 4), `${t("fixo", "fixed")} ${pc(d.fixed_rate, 4)}`, "rx-calc"),
      kpi("DV01", money(d.dv01), t("curva zero +1 bp", "zero curve +1 bp"), `rx-calc ${signCls(d.dv01)}`),
      kpi("PV01", money(d.pv01), t("anuidade × 1 bp", "annuity × 1 bp"), "rx-calc")),
    card(`${date(d.start)} → ${date(d.end)} · ${t("nocional", "notional")} ${money(d.notional)}`,
      el("div", { class: "alt-note" }, termsLine, Object.keys(d.overrides).length ? ` · ${t("alterado", "overridden")}: ${Object.keys(d.overrides).join(", ")}` : ""),
      el("div", { class: "alt-grid2" },
        el("div", {}, el("h4", {}, `${t("Perna fixa", "Fixed leg")} · PV ${money(d.pv_fixed)}`), table(d.fixed, legCols(false), { kit: false })),
        el("div", {}, el("h4", {}, `${t("Perna flutuante", "Floating leg")} · PV ${money(d.pv_float)}`), table(d.float, legCols(true), { kit: false }))),
      source({ ...d, ingested_at: null })),
    el("div", { class: "alt-note" }, tr([d.method.pt, d.method.en])));
  v.status({ source: d.source, event: d.curve_date, ...sourceBadge("IRDD", d.fetched_at, 360, !!d.fixture) });
}

const HELP: [string, string] = [
  "Biblioteca de convenções: swaps OIS (SOFR, Fed funds, €STR, SONIA, TONA, SARON, CORRA, AONIA, SORA, MIBOR, THOR, Cámara, IBR), swaps IBOR e pré (EURIBOR, BBSW, BKBM, STIBOR, NIBOR, CIBOR, WIBOR, PRIBOR, BUBOR, JIBAR, TIIE, HIBOR, CD, FR007, B3 DI × pré e DI × IPCA), swaps de inflação (CPI-U, HICPxT, CPI França, RPI), opções (swaptions, caps, IDI e Copom da B3), futuros (DI1, DAP, SOFR 1M/3M, Fed funds, T-Notes 2/5/10A, Ultra, T-Bond, Bund, Schatz, Bobl, Buxl, OAT, BTP, Long Gilt, EURIBOR, SONIA, JGB, CGB) e títulos públicos, com o documento oficial de cada um. Aba Precificar (IRDD, DRVD): os termos de uma operação — produto, início, prazo ou fim, nocional, taxa, lado e, se quiser, frequência e base da perna fixa — dão o cronograma com datas ajustadas pelo calendário, frações, fluxos, PV, taxa par, DV01 e PV01 na curva do dia (negócios DTCC).",
  "Conventions library: OIS swaps (SOFR, Fed funds, €STR, SONIA, TONA, SARON, CORRA, AONIA, SORA, MIBOR, THOR, Cámara, IBR), IBOR and fixed-rate swaps (EURIBOR, BBSW, BKBM, STIBOR, NIBOR, CIBOR, WIBOR, PRIBOR, BUBOR, JIBAR, TIIE, HIBOR, CD, FR007, B3 DI × fixed and DI × IPCA), inflation swaps (CPI-U, HICPxT, French CPI, RPI), options (swaptions, caps, B3 IDI and Copom), futures (DI1, DAP, SOFR 1M/3M, Fed funds, 2/5/10Y T-Notes, Ultra, T-Bond, Bund, Schatz, Bobl, Buxl, OAT, BTP, Long Gilt, EURIBOR, SONIA, JGB, CGB) and government bonds, with each one's official document. Price tab (IRDD, DRVD): a trade's terms — product, start, tenor or end, notional, rate, side and optionally the fixed leg's frequency and day count — give the schedule with calendar-adjusted dates, accruals, cash flows, PV, par rate, DV01 and PV01 on the day's curve (DTCC prints).",
];

function render(dflt: Fam) {
  return async (v: View) => {
    const up = v.ctx.tails.map((x) => x.toUpperCase());
    const fam: Fam = (FAMS.map((x) => x[0]) as readonly string[]).find((f) => f !== "ALL" && up.includes(f)) as Fam ?? dflt;
    const go = (f: Fam) => v.retail(f !== "ALL" ? [f] : []);
    if (fam === "PRICE") {
      v.tool.replaceChildren(tabs(FAMS, fam, go));
      return renderPrice(v);
    }
    const q = v.ctx.tails.filter((x) => !FAMS.some((f) => f[0] === x.toUpperCase())).join(" ");
    const input = el("input", { class: "field sm", type: "search", value: q, placeholder: t("buscar (moeda, índice, código)", "search (currency, index, code)") }) as HTMLInputElement;
    input.addEventListener("change", () => v.retail([...(fam !== "ALL" ? [fam] : []), ...input.value.split(/\s+/).filter(Boolean)]));
    v.tool.replaceChildren(tabs(FAMS, fam, (f) => v.retail([...(f !== "ALL" ? [f] : []), ...(q && f !== "PRICE" ? q.split(/\s+/) : [])])), input);
    loading(v, "DLIB");
    let d: any;
    try { d = await api(`/api/dlib?${qs({ family: fam === "ALL" ? "" : fam, q })}`, { signal: v.signal }); } catch (e) { return showError(v, e); }
    v.body.replaceChildren(el("div", { class: "alt-root" },
      el("div", { class: "alt-note" }, `${d.rows.length} ${t("produtos", "products")} · ${tr([d.note.pt, d.note.en])}`),
      d.rows.length ? el("div", { class: "rx-entries" }, ...d.rows.map((e: any) => entry(e, d.fields))) : el("div", { class: "alt-note" }, t("Nada encontrado.", "Nothing found."))));
    v.status({ source: t("documentos oficiais", "official documents"), event: d.checked });
  };
}

const TAILS = [...FAMS.map((x) => x[0]), ...PRODUCTS, "PAY", "RECEIVE", "K", "N", "START", "END", "FREQ", "DC"];

register({
  name: "DLIB",
  title: ["Convenções de swaps, futuros e títulos", "Swap, futures and bond conventions"],
  usage: "DLIB [OIS|IRS|INFL|OPT|FUT|BOND|PRICE] [texto]",
  tails: TAILS,
  examples: ["DLIB", "DLIB OIS", "DLIB BRL", "DLIB FUT DI1", "DLIB PRICE EUR-ESTR-OIS 10Y RECEIVE K 2.5"],
  aliases: ["SWDF", "IRDL"],
  help: HELP,
  render: render("ALL"),
});

register({
  name: "IRDD",
  title: ["Termos e precificação de um swap", "Swap terms and pricing"],
  usage: "IRDD [produto] [prazo] [PAY|RECEIVE] [K taxa] [N nocional] [START data] [END data] [FREQ meses] [DC base]",
  tails: TAILS,
  examples: ["IRDD", "IRDD USD-SOFR-OIS 5Y PAY K 4.3", "IRDD EUR-EURIBOR6M-IRS 10Y RECEIVE N 25000000", "IRDD BRL-DIxPRE 2Y"],
  aliases: ["DRVD"],
  help: HELP,
  render: render("PRICE"),
});
