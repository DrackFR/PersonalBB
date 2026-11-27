// CDSW, SWPM, YASQ and OVMX (worker: pricing.py → qlcds / qlswaps / qlbonds / qlopts, pack "pricing" — QuantLib).
// Calculators: the user types the trade, the worker prices it on the app's own curves (DI1, Treasury, SOFR proxy, or a
// flat rate) and every answer lists its inputs, the curve (name, date, day count, interpolation) and the assumptions.
// Theoretical values: not dealer quotes and not BVAL.
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, pct, t } from "../format";
import { load, save } from "../state";
import type { View } from "../types";
import { el, fill, table, tableExport, type Col } from "../ui";

type Txt = { pt: string; en: string };
interface CurveInfo { name?: string; date?: string; source?: string; day_count?: string; interpolation?: string; points?: number;
  approximation?: string; rate?: number; note?: string; stale?: boolean }
interface Field { key: string; label: [string, string]; kind?: "num" | "date" | "text" | "select"; options?: [string, string][];
  def?: string; show?: (v: Record<string, string>) => boolean; width?: string; title?: [string, string] }

/** A form of fields whose values persist per screen; `run(values)` on Enter or the button. */
function form(key: string, fields: Field[], run: (vals: Record<string, string>) => void) {
  const saved = load<Record<string, string>>(key, {});
  const vals: Record<string, string> = Object.fromEntries(fields.map((f) => [f.key, saved[f.key] ?? f.def ?? ""]));
  const labels: [Field, HTMLElement][] = [];
  const refreshShow = () => labels.forEach(([f, lab]) => { lab.style.display = !f.show || f.show(vals) ? "" : "none"; });
  const go = () => { save(key, vals); run({ ...vals }); };
  const box = el("div", { class: "form" });
  for (const f of fields) {
    let input: HTMLInputElement | HTMLSelectElement;
    if (f.kind === "select") {
      input = el("select", { class: "field" }, (f.options ?? []).map(([val, lab]) => el("option", { value: val, selected: vals[f.key] === val }, lab))) as HTMLSelectElement;
    } else {
      input = el("input", { class: `field${f.kind === "num" ? " num" : ""}`, type: f.kind === "date" ? "date" : f.kind === "num" ? "number" : "text",
                            step: "any", value: vals[f.key], style: { width: f.width ?? (f.kind === "date" ? "140px" : f.kind === "text" ? "200px" : "100px") } }) as HTMLInputElement;
    }
    input.addEventListener("change", () => { vals[f.key] = input.value; refreshShow(); if (f.kind === "select") go(); });
    input.addEventListener("input", () => { vals[f.key] = input.value; });
    const lab = el("label", { title: f.title ? t(...f.title) : undefined }, t(...f.label), input);
    labels.push([f, lab]);
    box.append(lab);
  }
  box.append(el("button", { class: "btn primary", onclick: go }, t("Calcular", "Price")));
  box.addEventListener("keydown", (e) => (e as KeyboardEvent).key === "Enter" && go());
  refreshShow();
  return { box, go };
}

const query = (vals: Record<string, string>) => Object.fromEntries(Object.entries(vals).filter(([, x]) => x !== "" && x != null));
const kv = (pairs: [string, string | Node | null | undefined][]) =>
  el("dl", { class: "kv" }, ...pairs.flatMap(([k, x]) => [el("dt", {}, k), el("dd", {}, x == null || x === "" ? "—" : x)]));

/** Curve, inputs and assumptions: shown under every result. */
function provenance(r: { curve?: CurveInfo | null; assumptions?: Txt[]; inputs?: Record<string, unknown>; label?: Txt }) {
  const c = r.curve;
  return el("div", { class: "ql-prov" },
    r.label ? el("div", { class: "rt-label", role: "note" }, t(r.label.pt, r.label.en)) : null,
    c ? el("div", { class: "note" }, el("b", {}, t("Curva: ", "Curve: ")),
      [c.name, c.date ? date(c.date) : null, c.source, c.day_count, c.interpolation, c.points ? `${c.points} ${t("vértices", "points")}` : null,
       c.rate != null ? pct(c.rate, 3) : null, c.approximation, c.note, c.stale ? t("dados antigos", "stale data") : null].filter(Boolean).join(" · ")) : null,
    r.inputs ? el("div", { class: "note" }, el("b", {}, t("Entradas: ", "Inputs: ")),
      Object.entries(r.inputs).filter(([, x]) => x != null && x !== "").map(([k, x]) => `${k}=${typeof x === "number" ? num(x, Math.abs(x) < 1 ? 6 : 2) : String(x)}`).join(" · ")) : null,
    r.assumptions?.length ? el("ul", { class: "note" }, ...r.assumptions.map((a) => el("li", {}, t(a.pt, a.en)))) : null);
}

function status(v: View, r: { curve?: CurveInfo | null }) {
  v.status({ source: "QuantLib", event: r.curve?.date, base: r.curve?.name ? `${t("curva", "curve")} ${r.curve.name}` : undefined,
             badge: "manual", badgeText: t("cálculo", "calc") });
}

async function calc(v: View, out: HTMLElement, path: string, q: Record<string, string>, show: (r: any) => void) {
  fill(out, el("div", { class: "skeleton" }, el("div"), el("div")));
  try {
    const r = await api(`${path}?${qs(query(q))}`, { signal: v.signal });
    show(r);
    status(v, r);
  } catch (e) {
    fill(out, el("div", { class: "err" }, (e as Error).message));
  }
}

const CURVE_US: [string, string][] = [["ust", "UST (Treasury)"], ["sofr", "SOFR (proxy flat)"], ["flat", "Flat"]];
const CURVE_BR: [string, string][] = [["di", "DI1 (B3)"], ["flat", "Flat"]];
const money = (x: number | null | undefined) => (x == null ? "—" : num(x, 2));

// ------------------------------------------------------------------ CDSW

register({
  name: "CDSW",
  title: ["CDS — modelo padrão ISDA", "CDS — ISDA standard model"],
  needs: ["pricing"],
  usage: "CDSW",
  help: [
    "Calculadora de CDS no modelo padrão ISDA (QuantLib IsdaCdsEngine; ponto médio como opção): spread cotado ↔ upfront ↔ taxa de risco (hazard) plana, preço limpo (100 − pontos), accrued, spread par, probabilidades de sobrevivência e default por ano, PV01 de risco (perna de prêmio por 1 bp), CS01 (+1 bp no spread), IR01 (+1 bp na curva) e jump-to-default. Contrato padrão: cupom 100 ou 500 bp, datas IMM trimestrais (regra CDS2015), Act/360, step-in T+1, liquidação T+3, recuperação 40 % (sênior/soberano) ou outra. Curva de desconto: Treasury (bootstrap das par yields CMT), SOFR plana (proxy) ou uma taxa digitada — o modelo ISDA usa a curva de swaps, sem fonte gratuita: aproximação declarada. Spread digitado ou proxy (EMBI, spreads soberanos): não é cotação de dealer. Precisa do pacote 'pricing'.",
    "CDS calculator on the ISDA standard model (QuantLib IsdaCdsEngine; mid-point as an option): quoted spread ↔ upfront ↔ flat hazard rate, clean price (100 − points), accrued, par spread, survival and default probabilities by year, risky PV01 (premium leg per 1 bp), CS01 (+1 bp spread), IR01 (+1 bp curve) and jump-to-default. Standard contract: 100 or 500 bp coupon, quarterly IMM dates (CDS2015 rule), Act/360, step-in T+1, cash settle T+3, 40% recovery (senior/sovereign) or another. Discount curve: Treasury (CMT par-yield bootstrap), flat SOFR (proxy) or a typed rate — the ISDA model uses the swap curve, which has no free source: a stated approximation. Typed or proxy spread (EMBI, sovereign spreads): not a dealer quote. Needs the 'pricing' pack.",
  ],
  render(v) {
    const out = el("div");
    const fields: Field[] = [
      { key: "mode", label: ["Entrada", "Input"], kind: "select", options: [["spread", t("Spread (bp)", "Spread (bp)")], ["upfront", t("Upfront (%)", "Upfront (%)")]], def: "spread" },
      { key: "spread_bp", label: ["Spread bp", "Spread bp"], kind: "num", def: "150", show: (x) => x.mode !== "upfront" },
      { key: "upfront_pct", label: ["Upfront %", "Upfront %"], kind: "num", def: "2", show: (x) => x.mode === "upfront" },
      { key: "coupon_bp", label: ["Cupom bp", "Coupon bp"], kind: "select", options: [["100", "100"], ["500", "500"], ["25", "25"], ["1000", "1000"]], def: "100" },
      { key: "recovery", label: ["Recuperação", "Recovery"], kind: "num", def: "0.40" },
      { key: "tenor", label: ["Prazo (anos)", "Tenor (yrs)"], kind: "num", def: "5" },
      { key: "notional", label: ["Nocional", "Notional"], kind: "num", def: "10000000", width: "120px" },
      { key: "side", label: ["Lado", "Side"], kind: "select", options: [["buy", t("Compra proteção", "Buy protection")], ["sell", t("Vende proteção", "Sell protection")]], def: "buy" },
      { key: "model", label: ["Modelo", "Model"], kind: "select", options: [["isda", "ISDA"], ["midpoint", t("Ponto médio", "Mid-point")]], def: "isda" },
      { key: "curve", label: ["Curva", "Curve"], kind: "select", options: CURVE_US, def: "ust" },
      { key: "rate", label: ["Taxa flat %", "Flat rate %"], kind: "num", def: "4", show: (x) => x.curve !== "ust" },
    ];
    const f = form("pbb.cdsw", fields, (q) => {
      const { mode, ...rest } = q;
      if (mode === "upfront") delete rest.spread_bp; else delete rest.upfront_pct;
      void calc(v, out, "/api/cdsw", rest, (r) => paint(r));
    });
    function paint(r: any) {
      const yrs: Col<any>[] = [
        { key: "year", label: t("Ano", "Year"), num: true }, { key: "date", label: t("Data", "Date"), fmt: date },
        { key: "survival", label: t("Sobrevivência", "Survival"), num: true, fmt: (x) => pct(x, 2) },
        { key: "default_cum", label: t("Default acumulado", "Cumulative default"), num: true, fmt: (x) => pct(x, 2) },
        { key: "default_marginal", label: t("Default no ano", "Default in year"), num: true, fmt: (x) => pct(x, 2) },
        { key: "df", label: "DF", num: true, fmt: (x) => num(x, 6) }];
      fill(out,
        el("div", { class: "cols" },
          kv([[t("Upfront", "Upfront"), `${num(r.upfront_pct, 4)}% · ${money(r.upfront_amount)}`], [t("Preço limpo", "Clean price"), num(r.clean_price, 4)],
              [t("Accrued", "Accrued"), `${r.accrued_days} ${t("dias", "days")} · ${money(r.accrued_amount)}`],
              [t("Liquidação (upfront − accrued)", "Cash settlement (upfront − accrued)"), money(r.cash_settlement)],
              [t("Spread cotado", "Quoted spread"), `${num(r.quoted_spread_bp, 2)} bp`], [t("Spread par", "Par spread"), `${num(r.par_spread_bp, 2)} bp`],
              [t("Vencimento", "Maturity"), date(r.maturity)]]),
          kv([[t("Hazard (plana)", "Hazard (flat)"), `${pct(r.hazard_rate, 3)} · ${t("triângulo", "triangle")} ${pct(r.credit_triangle, 3)}`],
              [t("P(default) no vencimento", "P(default) at maturity"), pct(r.default_prob_maturity, 2)],
              ["RPV01", money(r.rpv01)], ["CS01", money(r.cs01)], ["IR01", money(r.ir01)],
              [t("Jump-to-default", "Jump-to-default"), money(r.jump_to_default)], [t("Modelo", "Model"), r.model]])),
        table(r.years, yrs, { kit: false }),
        provenance(r));
      v.setExport(() => tableExport("cdsw_probabilidades", r.years, yrs));
    }
    fill(v.body, el("div", { class: "scr-page" }, f.box, out));
    f.go();
  },
});

// ------------------------------------------------------------------ SWPM

register({
  name: "SWPM",
  title: ["Swaps — valor, DV01 e fluxos", "Swaps — value, DV01 and cash flows"],
  needs: ["pricing"],
  usage: "SWPM",
  help: [
    "Valoração de swaps com QuantLib: DI × pré (convenção B3: troca única no vencimento, DU/252, DI projetado pela curva DI1) e SOFR × fixo (OIS, MakeOIS: SOFR composto, pagamentos anuais Act/360). Mostra valor presente pelo lado escolhido (paga ou recebe fixo), taxa par, DV01, fluxos das duas pernas e conferências: no DI × pré, a taxa da curva de swaps da B3 (a mesma do SWAP) no mesmo prazo; no SOFR, a taxa par analítica (1 − DF)/Σ τ·DF e a par yield do Treasury mais próxima (spread de swap). Não há curva OIS SOFR gratuita: a curva usada (Treasury, SOFR plana ou digitada) é declarada. Taxa fixa em branco = taxa par. Precisa do pacote 'pricing'.",
    "Swap valuation with QuantLib: DI × pré (B3 convention: single exchange at maturity, DU/252, DI projected by the DI1 curve) and SOFR × fixed (OIS, MakeOIS: compounded SOFR, annual Act/360 payments). Shows the present value for the chosen side (pay or receive fixed), par rate, DV01, both legs' cash flows and cross-checks: for DI × pré the B3 swap-curve rate (the SWAP screen's) at the same tenor; for SOFR the analytic par rate (1 − DF)/Σ τ·DF and the nearest Treasury par yield (swap spread). There is no free SOFR OIS curve: the curve used (Treasury, flat SOFR or typed) is stated. Blank fixed rate = par rate. Needs the 'pricing' pack.",
  ],
  render(v) {
    const out = el("div");
    const y1 = new Date(); y1.setFullYear(y1.getFullYear() + 2);
    const fields: Field[] = [
      { key: "type", label: ["Swap", "Swap"], kind: "select", options: [["dipre", "DI × pré"], ["sofr", "SOFR OIS"]], def: "dipre" },
      { key: "notional", label: ["Nocional", "Notional"], kind: "num", def: "10000000", width: "120px" },
      { key: "maturity", label: ["Vencimento", "Maturity"], kind: "date", def: y1.toISOString().slice(0, 10), show: (x) => x.type !== "sofr" },
      { key: "tenor", label: ["Prazo (anos)", "Tenor (yrs)"], kind: "num", def: "5", show: (x) => x.type === "sofr" },
      { key: "fixed", label: ["Fixa % (vazio = par)", "Fixed % (blank = par)"], kind: "num", def: "" },
      { key: "side", label: ["Lado", "Side"], kind: "select", options: [["pay", t("Paga fixo", "Pay fixed")], ["receive", t("Recebe fixo", "Receive fixed")]], def: "pay" },
      { key: "curve", label: ["Curva", "Curve"], kind: "select", options: [...CURVE_BR, ...CURVE_US.filter(([k]) => k !== "flat")], def: "di",
        title: ["DI1 e Flat para DI × pré; UST, SOFR e Flat para SOFR", "DI1 and Flat for DI × pré; UST, SOFR and Flat for SOFR"] },
      { key: "rate", label: ["Taxa flat %", "Flat rate %"], kind: "num", def: "", show: (x) => x.curve === "flat" || x.curve === "sofr" },
    ];
    const f = form("pbb.swpm", fields, (q) => {
      if (q.type === "sofr" && q.curve === "di") q.curve = "ust";
      if (q.type === "dipre" && (q.curve === "ust" || q.curve === "sofr")) q.curve = "di";
      if (q.type === "sofr") delete q.maturity; else delete q.tenor;
      void calc(v, out, "/api/swpm", q, (r) => paint(r));
    });
    function paint(r: any) {
      const cf: Col<any>[] = [
        { key: "date", label: t("Data", "Date"), fmt: date }, { key: "leg", label: t("Perna", "Leg") },
        { key: "rate", label: t("Taxa", "Rate"), num: true, fmt: (x) => pct(x, 4) },
        { key: "amount", label: t("Valor", "Amount"), num: true, fmt: money }, { key: "df", label: "DF", num: true, fmt: (x) => num(x, 6) },
        { key: "pv", label: t("Valor presente", "Present value"), num: true, fmt: money }];
      const ck = r.check;
      fill(out,
        el("div", { class: "cols" },
          kv([[t("Tipo", "Type"), r.type], [t("Lado", "Side"), r.side === "pay" ? t("paga fixo", "pay fixed") : t("recebe fixo", "receive fixed")],
              [t("Valor presente", "Present value"), money(r.pv)], [t("Taxa fixa", "Fixed rate"), pct(r.fixed_rate, 4)], [t("Taxa par", "Par rate"), pct(r.par_rate, 4)],
              ["DV01", money(r.dv01)]]),
          kv([[t("Início", "Start"), date(r.start)], [t("Vencimento", "Maturity"), date(r.maturity)], ...(r.du != null ? [["DU", String(r.du)] as [string, string]] : []),
              [t("Conferência", "Cross-check"), ck == null ? null
                : ck.rate != null ? `B3 ${pct(ck.rate, 4)} (${date(ck.date)}${ck.interpolated ? ", interp." : ""}) · Δ ${num(ck.diff_bp, 1)} bp`
                : ck.analytic_par_rate != null ? `${t("par analítica", "analytic par")} ${pct(ck.analytic_par_rate, 4)} · Δ ${num(ck.diff_bp, 3)} bp${ck.ust_par ? ` · UST ${ck.ust_par.years}Y ${pct(ck.ust_par.yield, 3)} · ${t("spread", "spread")} ${num(ck.ust_par.swap_spread_bp, 1)} bp` : ""}` : null]])),
        table(r.cashflows, cf, { kit: false }),
        provenance(r));
      v.setExport(() => tableExport(`swpm_${r.type}_fluxos`, r.cashflows, cf));
    }
    fill(v.body, el("div", { class: "scr-page" }, f.box, out));
    f.go();
  },
});

// ------------------------------------------------------------------ YASQ

const brKinds = (): [string, string][] => [["LTN", "LTN"], ["NTN-F", "NTN-F"], ["NTN-B", "NTN-B"], ["NTN-B-P", "NTN-B Principal"], ["LFT", "LFT"],
  ["DI+", t("Debênture DI+", "Debenture DI+")], ["%CDI", t("Debênture %CDI", "Debenture %CDI")], ["IPCA+", t("Debênture IPCA+", "Debenture IPCA+")]];
const isDeb = (k: string) => k === "DI+" || k === "%CDI" || k === "IPCA+";

export function renderQlBond(v: View, out: HTMLElement, r: any) {
  const flows: Col<any>[] = r.flows?.length && "interest" in r.flows[0]
    ? [{ key: "date", label: t("Data", "Date"), fmt: date }, { key: "du", label: "DU", num: true },
       { key: "interest", label: t("Juros", "Interest"), num: true, fmt: (x) => num(x, 6) }, { key: "amortisation", label: t("Amortização", "Amortisation"), num: true, fmt: (x) => num(x, 4) },
       { key: "flow", label: t("Fluxo", "Flow"), num: true, fmt: (x) => num(x, 6) }, { key: "pv", label: t("Valor presente", "Present value"), num: true, fmt: (x) => num(x, 6) }]
    : [{ key: "date", label: t("Data", "Date"), fmt: date }, { key: "amount", label: t("Fluxo", "Flow"), num: true, fmt: (x) => num(x, 6) },
       { key: "df", label: "DF", num: true, fmt: (x) => num(x, 6) }, { key: "pv", label: t("Valor presente", "Present value"), num: true, fmt: (x) => num(x, 6) }];
  const rows: [string, string | null][] = r.ytm != null
    ? [[t("Preço limpo", "Clean price"), num(r.clean_price, 4)], [t("Preço sujo", "Dirty price"), num(r.dirty_price, 4)], ["Accrued", num(r.accrued, 4)],
       ["YTM", pct(r.ytm, 4)], [t("Preço teórico (curva)", "Theoretical price (curve)"), num(r.theoretical_clean, 4)], [t("YTM teórica", "Theoretical YTM"), pct(r.theoretical_ytm, 4)],
       ["Z-spread", `${num(r.z_spread_bp, 2)} bp`], ...(r.callable ? [["OAS", `${num(r.oas_bp, 2)} bp`] as [string, string], [t("Valor da opção de compra", "Call option value"), num(r.option_value, 4)] as [string, string]] : []),
       [t("Duration modificada", "Modified duration"), num(r.modified_duration, 4)], [t("Convexidade", "Convexity"), num(r.convexity, 4)], ["DV01", num(r.dv01, 6)]]
    : r.price_pct != null
    ? [[t("PU (% do VNA)", "PU (% of VNA)"), num(r.price_pct, 6)], [t("Spread de crédito", "Credit spread"), r.spread_bp != null ? `${num(r.spread_bp, 2)} bp` : null],
       [t("Duration efetiva", "Effective duration"), num(r.eff_duration, 4)], ["DV01", num(r.dv01, 6)], [t("Convexidade", "Convexity"), num(r.convexity, 4)]]
    : [[t("PU teórico", "Theoretical PU"), r.theoretical_pu != null ? `R$ ${num(r.theoretical_pu, 6)}` : null],
       ...(r.theoretical_quote != null ? [[t("Cotação teórica %", "Theoretical quote %"), num(r.theoretical_quote, 4)] as [string, string]] : []),
       [t("Taxa da curva", "Curve rate"), r.curve_rate != null ? pct(r.curve_rate, 4) : null], [t("PU de mercado", "Market PU"), r.market_pu != null ? num(r.market_pu, 6) : null],
       [t("Taxa de mercado", "Market rate"), r.market_rate != null ? pct(r.market_rate, 4) : null],
       [t("Z-spread sobre DI1", "Z-spread over DI1"), r.z_spread_bp != null ? `${num(r.z_spread_bp, 2)} bp` : r.spread_bp != null ? `${num(r.spread_bp, 2)} bp` : null],
       [t("Duration efetiva", "Effective duration"), num(r.eff_duration, 4)], ["DV01", num(r.dv01, 6)], ["DU", r.du != null ? String(r.du) : null]];
  fill(out, kv(rows), r.flows?.length ? table(r.flows, flows, { kit: false }) : null, provenance(r));
  if (r.flows?.length) v.setExport(() => tableExport(`valor_teorico_${r.kind ?? "bond"}_${r.maturity}`, r.flows, flows));
}

register({
  name: "YASQ",
  title: ["Valor teórico de títulos (QuantLib)", "Bond theoretical value (QuantLib)"],
  aliases: ["BONDQ"],
  needs: ["pricing"],
  usage: "YASQ",
  help: [
    "Valor teórico de títulos sobre uma curva, com QuantLib — rotulado 'valor teórico', não é BVAL (sem cotações de dealers). Brasil (calendário ANBIMA, DU/252): LTN/NTN-F descontadas na curva DI1 (PU teórico, taxa da curva e Z-spread sobre o DI1 dado uma taxa ou PU de mercado); NTN-B/NTN-B Principal sobre uma taxa real plana; debêntures DI+ (CDI + spread), %CDI e IPCA+ com cupons periódicos e amortização bullet ou linear: juros projetados pelos forwards do DI1, desconto DI1 × (1 + spread), PU em % do VNA, spread a partir do preço ou preço a partir do spread. EUA: título prefixado (Treasury ou corporativo): preço limpo/sujo, YTM, Z-spread sobre a curva do Tesouro, duration, convexidade, DV01; com cronograma de call, OAS por Hull-White de um fator (árvore). Precisa do pacote 'pricing'.",
    "Theoretical bond value off a curve, with QuantLib — labelled 'theoretical value', not BVAL (no dealer quotes). Brazil (ANBIMA calendar, DU/252): LTN/NTN-F discounted on the DI1 curve (theoretical PU, curve rate and Z-spread over DI1 given a market rate or PU); NTN-B/NTN-B Principal on a flat real rate; DI+ (CDI + spread), %CDI and IPCA+ debentures with periodic coupons and bullet or linear amortisation: interest projected from the DI1 forwards, discount DI1 × (1 + spread), PU as % of VNA, spread from price or price from spread. US: fixed-rate bond (Treasury or corporate): clean/dirty price, YTM, Z-spread over the Treasury curve, duration, convexity, DV01; with a call schedule, OAS by one-factor Hull-White (tree). Needs the 'pricing' pack.",
  ],
  render(v) {
    const out = el("div");
    const y5 = `${new Date().getFullYear() + 5}-01-01`;
    const br = (x: Record<string, string>) => x.market !== "us";
    const deb = (x: Record<string, string>) => br(x) && isDeb(x.kind);
    const fields: Field[] = [
      { key: "market", label: ["Mercado", "Market"], kind: "select", options: [["br", "Brasil"], ["us", "US"]], def: "br" },
      { key: "kind", label: ["Título", "Bond"], kind: "select", options: brKinds(), def: "LTN", show: br },
      { key: "maturity", label: ["Vencimento", "Maturity"], kind: "date", def: y5 },
      { key: "settle", label: ["Liquidação", "Settlement"], kind: "date", def: "", title: ["Padrão: data da curva", "Default: the curve date"] },
      { key: "rate", label: ["Taxa de mercado %", "Market rate %"], kind: "num", def: "", show: (x) => br(x) && !isDeb(x.kind) },
      { key: "pu", label: ["ou PU", "or PU"], kind: "num", def: "", show: (x) => br(x) && (x.kind === "LTN" || x.kind === "NTN-F") },
      { key: "vna", label: ["VNA", "VNA"], kind: "num", def: "", show: (x) => br(x) && ["NTN-B", "NTN-B-P", "LFT"].includes(x.kind) },
      { key: "real_rate", label: ["Taxa real % (IPCA+)", "Real rate % (IPCA+)"], kind: "num", def: "", show: (x) => br(x) && ["NTN-B", "NTN-B-P", "IPCA+"].includes(x.kind) },
      { key: "issue_spread", label: ["Spread de emissão %", "Issue spread %"], kind: "num", def: "1.5", show: (x) => deb(x) && x.kind === "DI+" },
      { key: "pct_cdi", label: ["% do CDI", "% of CDI"], kind: "num", def: "110", show: (x) => deb(x) && x.kind === "%CDI" },
      { key: "coupon_real", label: ["Cupom real %", "Real coupon %"], kind: "num", def: "6.5", show: (x) => deb(x) && x.kind === "IPCA+" },
      { key: "months", label: ["Meses entre cupons", "Months between coupons"], kind: "num", def: "6", show: deb },
      { key: "amort", label: ["Amortização", "Amortisation"], kind: "select", options: [["bullet", "bullet"], ["linear", t("linear", "straight-line")]], def: "bullet", show: deb },
      { key: "accrual_start", label: ["Início do período", "Period start"], kind: "date", def: "", show: deb },
      { key: "spread", label: ["Spread de mercado %", "Market spread %"], kind: "num", def: "", show: deb },
      { key: "price", label: ["ou preço (% VNA / limpo)", "or price (% VNA / clean)"], kind: "num", def: "", show: (x) => deb(x) || x.market === "us" },
      { key: "coupon", label: ["Cupom % a.a.", "Coupon % p.a."], kind: "num", def: "4.5", show: (x) => x.market === "us" },
      { key: "ytm", label: ["ou YTM %", "or YTM %"], kind: "num", def: "", show: (x) => x.market === "us" },
      { key: "freq", label: ["Cupons/ano", "Coupons/yr"], kind: "select", options: [["2", "2"], ["1", "1"], ["4", "4"], ["12", "12"]], def: "2", show: (x) => x.market === "us" },
      { key: "calls", label: ["Calls (AAAA-MM-DD:preço,…)", "Calls (YYYY-MM-DD:price,…)"], kind: "text", def: "", show: (x) => x.market === "us" },
      { key: "hw_sigma", label: ["σ Hull-White", "Hull-White σ"], kind: "num", def: "0.01", show: (x) => x.market === "us" && !!x.calls },
      { key: "hw_a", label: ["a Hull-White", "Hull-White a"], kind: "num", def: "0.03", show: (x) => x.market === "us" && !!x.calls },
      { key: "curve", label: ["Curva", "Curve"], kind: "select", options: [...CURVE_BR, ...CURVE_US.filter(([k]) => k !== "flat")], def: "di" },
      { key: "curve_rate", label: ["Taxa flat %", "Flat rate %"], kind: "num", def: "", show: (x) => x.curve === "flat" || x.curve === "sofr" },
    ];
    const f = form("pbb.yasq", fields, (q) => {
      if (q.market === "us" && q.curve === "di") q.curve = "ust";
      if (q.market !== "us" && (q.curve === "ust" || q.curve === "sofr")) q.curve = "di";
      void calc(v, out, "/api/qlbond", q, (r) => renderQlBond(v, out, r));
    });
    fill(v.body, el("div", { class: "scr-page" }, f.box, out,
      el("div", { class: "note" }, t("Títulos do Tesouro com o motor interno da STN: BOND. Debêntures negociadas: DEB.", "Treasury bonds with the in-house STN engine: BOND. Traded debentures: DEB."))));
    f.go();
  },
});

// ------------------------------------------------------------------ OVMX

register({
  name: "OVMX",
  title: ["Opções exóticas e americanas (QuantLib)", "Exotic and American options (QuantLib)"],
  needs: ["pricing"],
  usage: "OVMX",
  help: [
    "Extensão do OVML com QuantLib para ações e câmbio: europeia (Black-Scholes / Garman-Kohlhagen), americana (diferenças finitas Crank-Nicolson, com Barone-Adesi-Whaley e a europeia ao lado), barreiras simples (knock-in/out, alta/baixa, rebate; analíticas, monitoramento contínuo), digitais cash-or-nothing e asset-or-nothing, asiáticas geométrica contínua (analítica) e aritmética discreta (Turnbull-Wakeman). Gregas do motor ou por choque (marcadas). Volatilidade digitada (use a do OVML, VOL ou HIVG e diga a fonte); taxas planas contínuas; para câmbio q = taxa da moeda base. Valor teórico, não cotação. Precisa do pacote 'pricing'.",
    "OVML extension with QuantLib for equities and FX: European (Black-Scholes / Garman-Kohlhagen), American (Crank-Nicolson finite differences, with Barone-Adesi-Whaley and the European beside it), single barriers (knock-in/out, up/down, rebate; analytic, continuous monitoring), cash-or-nothing and asset-or-nothing digitals, Asians — continuous geometric (analytic) and discrete arithmetic (Turnbull-Wakeman). Greeks from the engine or by bumping (flagged). Typed volatility (use OVML's, VOL's or HIVG's and name the source); flat continuous rates; for FX q = the base currency's rate. A theoretical value, not a quote. Needs the 'pricing' pack.",
  ],
  render(v) {
    const out = el("div");
    const st = (k: string) => (x: Record<string, string>) => x.style === k;
    const fields: Field[] = [
      { key: "style", label: ["Tipo", "Style"], kind: "select", def: "barrier",
        options: [["european", t("Europeia", "European")], ["american", t("Americana", "American")], ["barrier", t("Barreira", "Barrier")], ["digital", "Digital"], ["asian", t("Asiática", "Asian")]] },
      { key: "type", label: ["Call/Put", "Call/Put"], kind: "select", options: [["call", "Call"], ["put", "Put"]], def: "call" },
      { key: "underlying", label: ["Ativo", "Underlying"], kind: "select", options: [["equity", t("Ação/índice", "Equity/index")], ["fx", t("Câmbio", "FX")]], def: "equity" },
      { key: "spot", label: ["Spot", "Spot"], kind: "num", def: "100" },
      { key: "strike", label: ["Strike", "Strike"], kind: "num", def: "100" },
      { key: "years", label: ["Prazo (anos)", "Tenor (yrs)"], kind: "num", def: "0.5" },
      { key: "r", label: ["r % (doméstica)", "r % (domestic)"], kind: "num", def: "10.5" },
      { key: "q", label: ["q % (div. / estrangeira)", "q % (div. / foreign)"], kind: "num", def: "0" },
      { key: "vol", label: ["Vol %", "Vol %"], kind: "num", def: "25" },
      { key: "vol_source", label: ["Fonte da vol", "Vol source"], kind: "text", def: "", width: "140px" },
      { key: "barrier_type", label: ["Barreira", "Barrier"], kind: "select", show: st("barrier"), def: "downout",
        options: [["downout", "down-and-out"], ["downin", "down-and-in"], ["upout", "up-and-out"], ["upin", "up-and-in"]] },
      { key: "barrier", label: ["Nível", "Level"], kind: "num", def: "90", show: st("barrier") },
      { key: "rebate", label: ["Rebate", "Rebate"], kind: "num", def: "0", show: st("barrier") },
      { key: "digital", label: ["Pagamento", "Payoff"], kind: "select", options: [["cash", "cash-or-nothing"], ["asset", "asset-or-nothing"]], def: "cash", show: st("digital") },
      { key: "cash", label: ["Valor pago", "Cash amount"], kind: "num", def: "10", show: (x) => x.style === "digital" && x.digital !== "asset" },
      { key: "average", label: ["Média", "Average"], kind: "select", options: [["arithmetic", t("aritmética discreta", "arithmetic discrete")], ["geometric", t("geométrica contínua", "geometric continuous")]], def: "arithmetic", show: st("asian") },
      { key: "fixings", label: ["Fixações", "Fixings"], kind: "num", def: "12", show: (x) => x.style === "asian" && x.average !== "geometric" },
    ];
    const f = form("pbb.ovmx", fields, (q) => void calc(v, out, "/api/ovx", q, (r) => paint(r)));
    function paint(r: any) {
      const g = r.greeks ?? {};
      const mark = (k: string) => (r.greeks_bumped?.includes(k) ? ` (${t("choque", "bump")})` : "");
      fill(out,
        el("div", { class: "cols" },
          kv([[t("Prêmio", "Premium"), num(r.npv, 6)], [t("% do spot", "% of spot"), `${num(r.pct_spot, 4)}%`], [t("Método", "Method"), r.method],
              [t("Vencimento", "Expiry"), `${date(r.expiry)} · ${num(r.years, 4)} ${t("anos", "yrs")} (${r.day_count})`],
              ...(r.compare ? Object.entries(r.compare).map(([k, x]) => [k === "european" ? t("Europeia equivalente", "Equivalent European") : k === "baw" ? "Barone-Adesi-Whaley" : t("Prêmio de exercício antecipado", "Early-exercise premium"), num(x as number, 6)] as [string, string]) : [])]),
          kv([["Delta" + mark("delta"), num(g.delta, 6)], ["Gamma" + mark("gamma"), num(g.gamma, 6)], ["Vega" + mark("vega"), `${num(g.vega, 4)} · ${num(g.vega != null ? g.vega / 100 : null, 4)} ${t("por ponto", "per point")}`],
              ["Theta" + mark("theta"), `${num(g.theta, 4)} · ${num(g.theta != null ? g.theta / 365 : null, 5)} ${t("por dia", "per day")}`], ["Rho" + mark("rho"), `${num(g.rho, 4)} · ${num(g.rho != null ? g.rho / 1e4 : null, 6)} ${t("por bp", "per bp")}`]])),
        provenance(r));
    }
    fill(v.body, el("div", { class: "scr-page" }, f.box, out,
      el("div", { class: "note" }, t("Opções de câmbio europeias com spot, termo e smile ao vivo: OVML.", "European FX options with live spot, forward and smile: OVML."))));
    f.go();
  },
});

