// COC / HZ1 / ASW / PDH1 / YLDH (worker: coc.py; math in ratesmath.py). Bond analytics for Tesouro Nacional titles
// (Tesouro Transparente) priced off the B3 DI1 curve, and US Treasury par bonds off the Treasury curve: price, durations,
// convexity, DV01, carry and roll-down over a horizon with financing, horizon-return scenarios, z / I / asset-swap
// spreads, DI1 (BR) or 10Y (US) hedge ratios, and the yield history of one title.
import { api, qs } from "../api";
import { register } from "../command";
import { date, t } from "../format";
import type { View } from "../types";
import { el, loading, showError, sourceBadge, table, type Col } from "../ui";
import { card, lineChart } from "./altdata";
import { calc, heatGrid, n, pc, pick, signCls, source, tabs, tr } from "./ratesxkit";

const TABS = [["RISK", "Risco e carry", "Risk and carry"], ["HZ", "Cenários (HZ1)", "Scenarios (HZ1)"], ["ASW", "Spreads", "Spreads"],
  ["HEDGE", "Hedge", "Hedge"], ["HIST", "Histórico", "History"]] as const;
type Tab = (typeof TABS)[number][0];
const MARKETS = [["BR", "Brasil (Tesouro)", "Brazil (Tesouro)"], ["US", "EUA (Treasury par)", "US (Treasury par)"]] as const;
type Market = (typeof MARKETS)[number][0];
const HORIZONS = ["1", "3", "6", "12"] as const;
const SC_LABEL: Record<string, [string, string]> = {
  STEEP: ["Inclinação +", "Steepener"], FLAT: ["Achatamento", "Flattener"], BEARSTEEP: ["+25 e inclina", "+25 steepener"], BULLFLAT: ["−25 e achata", "−25 flattener"],
};
const scLabel = (id: string) => (SC_LABEL[id] ? tr(SC_LABEL[id]) : id.replace("P", "").replace(/^0$/, "0") + " bp");

const signedC = (x: number | null | undefined, d = 2, title?: string) => el("span", { class: `rx-calc ${signCls(x)}`, title: title ?? t("calculado", "computed") },
  x == null || !Number.isFinite(x) ? "—" : `${x > 0 ? "+" : ""}${n(x, d)}`);
const titleCol = (): Col<any> => ({ key: "name", label: t("Título", "Bond"), fmt: (x, r) => el("span", { title: r.symbol }, x) });
const matCol = (market: Market): Col<any> => (market === "BR"
  ? { key: "maturity", label: t("Vencimento", "Maturity"), fmt: (x) => date(x) }
  : { key: "years", label: t("Prazo", "Tenor"), fmt: (x) => `${x}${t("A", "Y")}` });

function riskCols(market: Market): Col<any>[] {
  return [
    titleCol(), matCol(market),
    { key: "rate", label: t("Taxa", "Yield"), num: true, fmt: (x) => pc(x, 3) },
    { key: "price", label: t("Preço", "Price"), num: true, fmt: (x, r) => el("span", { class: "rx-calc", title: r.unit }, n(x, market === "BR" && r.face === 1000 ? 2 : 4)) },
    { key: "macaulay", label: "Duration", num: true, fmt: (x) => calc(n(x, 2), t("Macaulay, anos", "Macaulay, years")) },
    { key: "modified", label: t("Dur. mod.", "Mod. dur."), num: true, fmt: (x) => calc(n(x, 2)) },
    { key: "convexity", label: t("Convexidade", "Convexity"), num: true, fmt: (x) => calc(n(x, 1)) },
    { key: "dv01", label: "DV01", num: true, fmt: (x, r) => calc(n(x, 4), `${t("variação do preço por 1 bp", "price change per 1 bp")} (${r.unit})`) },
    { key: "carry", label: "Carry", num: true, fmt: (x) => signedC(x, 3, t("Cupom + acréscimo pela taxa − financiamento, no horizonte (preço)", "Coupon + accretion at the yield − financing, over the horizon (price)")) },
    { key: "roll", label: "Roll", num: true, fmt: (x) => signedC(x, 3, t("Ganho por rolar a curva: taxa cai para a do prazo restante", "Gain from rolling down the curve to the remaining tenor's yield")) },
    { key: "carry_bp", label: t("Carry (bp)", "Carry (bp)"), num: true, fmt: (x) => signedC(x, 1, t("Carry em bp de taxa (carry / DV01): quanto a taxa pode subir até zerar o carry", "Carry in yield bp (carry / DV01): how far the yield can rise before carry is lost")) },
    { key: "roll_bp", label: t("Roll (bp)", "Roll (bp)"), num: true, fmt: (x) => signedC(x, 1) },
    { key: "total_pct", label: t("Retorno %", "Return %"), num: true, fmt: (x) => signedC(x, 2, t("Retorno no horizonte com taxa rolada, sobre o preço de hoje, menos financiamento", "Horizon return at the rolled yield, on today's price, less financing")) },
  ];
}

function scenarioGrid(d: any) {
  const ids: string[] = d.scenarios.map((s: any) => s.id);
  const rows = d.rows.filter((r: any) => r.scenarios);
  return heatGrid(rows.map((r: any) => r.name), ids.map(scLabel), rows.map((r: any) => ids.map((i) => r.scenarios[i] ?? null)),
    (x) => (x == null ? "—" : `${x > 0 ? "+" : ""}${n(x, 2)}`), { corner: t("título \\ choque", "bond \\ shock"),
      title: (i, j) => `${rows[i].name} · ${scLabel(ids[j])}: ${n(rows[i].scenarios[ids[j]], 3)}%` });
}

function spreadCols(market: Market): Col<any>[] {
  return [
    titleCol(), matCol(market),
    { key: "rate", label: t("Taxa", "Yield"), num: true, fmt: (x) => pc(x, 3) },
    ...(market === "BR" ? [{ key: "di_at_maturity", label: t("DI no vencimento", "DI at maturity"), num: true, fmt: (x: number) => calc(pc(x, 3), t("zero DI1 interpolada (flat-forward)", "DI1 zero, flat-forward interpolated")) } as Col<any>] : []),
    { key: "i_spread_bp", label: "I-spread (bp)", num: true, fmt: (x) => signedC(x, 1, t("taxa do título − taxa zero da curva no vencimento", "bond yield − curve zero rate at maturity")) },
    { key: "z_spread_bp", label: "Z-spread (bp)", num: true, fmt: (x) => signedC(x, 1, t("spread constante sobre a curva zero que reproduz o preço", "constant spread over the zero curve that reprices the bond")) },
    { key: "asw_bp", label: t("ASW par-par (bp)", "Par-par ASW (bp)"), num: true, fmt: (x) => signedC(x, 1, t("(preço pela curva − preço) / anuidade da perna flutuante", "(curve price − price) / annuity of the floating leg")) },
  ];
}

function hedgeCols(market: Market): Col<any>[] {
  if (market === "US") return [
    titleCol(), matCol(market),
    { key: "dv01", label: "DV01 / 100", num: true, fmt: (x) => calc(n(x, 4)) },
    { key: "hedge", label: t("Razão vs 10A", "Ratio vs 10Y"), num: true, fmt: (x) => calc(n(x?.ratio, 3), t("DV01 do título / DV01 do 10A: face do 10A por 1 de face", "bond DV01 / 10Y DV01: 10Y face per 1 of face")) },
  ];
  return [
    titleCol(), matCol(market),
    { key: "dv01", label: t("DV01 (R$ por título)", "DV01 (R$ per bond)"), num: true, fmt: (x) => calc(n(x, 4)) },
    { key: "hedge", label: t("DI1 de hedge", "DI1 hedge"), fmt: (x) => x?.contract ?? (x ? `${x.du} DU` : "—") },
    { key: "hedge", label: t("Taxa DI1", "DI1 rate"), num: true, fmt: (x) => pc(x?.di_rate, 3) },
    { key: "hedge", label: t("DV01 do contrato (R$)", "Contract DV01 (R$)"), num: true, fmt: (x) => calc(n(x?.dv01_contract, 2), "PU·(DU/252)/(1+r)·1bp") },
    { key: "hedge", label: t("Contratos / 1000 títulos", "Contracts / 1000 bonds"), num: true, fmt: (x) => calc(n(x?.contracts_per_1000, 1), t("1000 × DV01 do título / DV01 do contrato (vender DI1 = tomar taxa)", "1000 × bond DV01 / contract DV01 (sell DI1 = pay the rate)")) },
  ];
}

async function renderHist(v: View, root: HTMLElement, market: Market, d: any) {
  const syms: { sym: string; label: string; tenor?: number }[] = market === "BR"
    ? d.rows.map((r: any) => ({ sym: r.symbol, label: r.name }))
    : d.rows.map((r: any) => ({ sym: r.symbol, label: r.name, tenor: r.years }));
  const want = v.ctx.tails.find((x) => syms.some((s) => s.sym.toUpperCase() === x.toUpperCase()));
  const cur = syms.find((s) => s.sym.toUpperCase() === want?.toUpperCase()) ?? syms[market === "BR" ? 0 : syms.findIndex((s) => s.tenor === 10)] ?? syms[0];
  const pickers = el("div", { class: "rx-chips" }, ...syms.map((s) => el("button", { class: `chip${s === cur ? " on" : ""}`, onclick: () => v.retail(["HIST", market, s.sym]) }, s.label)));
  const box = el("div");
  root.replaceChildren(card(t("Histórico de taxa", "Yield history"), pickers, box));
  if (!cur) return;
  try {
    const h: any = await api(`/api/coc/history?${qs(market === "BR" ? { market, symbol: cur.sym, years: 5 } : { market, tenor: cur.tenor, years: 5 })}`,
      { signal: v.signal, timeoutMs: 120_000 });
    const b = lineChart(v, 260, [{ name: h.name, color: "var(--series-2)", dates: h.points.map((p: any) => p.date), values: h.points.map((p: any) => p.value) }], (x) => pc(x, 2));
    box.replaceChildren(el("div", { class: "alt-note" }, `${h.name}${h.maturity ? ` · ${t("venc.", "mat.")} ${date(h.maturity)}` : ""} · ${h.points.length} ${t("pontos", "points")}`), b.wrap, source(h));
    requestAnimationFrame(b.draw);
  } catch (e) {
    box.replaceChildren(el("div", { class: "alt-note rx-err" }, String((e as Error).message ?? e)));
  }
}

function render(dflt: Tab) {
  return async (v: View) => {
    const tails = v.ctx.tails;
    const tab = pick(tails, TABS.map((x) => x[0]), dflt);
    const market = pick(tails, MARKETS.map((x) => x[0]), "BR" as Market);
    const hz = pick(tails, HORIZONS, "3");
    const go = (tb: Tab, m: Market, h: string) => v.retail([tb, m, ...(h !== "3" ? [h] : [])]);
    v.tool.replaceChildren(tabs(TABS, tab, (x) => go(x, market, hz)), tabs(MARKETS, market, (m) => go(tab, m, hz)),
      ...(tab === "HIST" ? [] : [tabs(HORIZONS.map((h) => [h, `${h}M`, `${h}M`] as const), hz, (h) => go(tab, market, h))]));
    const root = el("div", { class: "alt-root" });
    loading(v, market === "BR" ? "Tesouro Transparente · B3 DI1" : "US Treasury · SOFR");
    let d: any;
    try { d = await api(`/api/coc?${qs({ market, months: hz })}`, { signal: v.signal, timeoutMs: 180_000 }); } catch (e) { return showError(v, e); }
    v.body.replaceChildren(root);
    v.status({ source: d.source, event: d.date, ...sourceBadge(d.source ?? "COC", d.fetched_at, 360, false) });
    const meta = el("div", { class: "alt-note" },
      `${t("Data", "Date")}: ${date(d.date)} · ${t("Curva", "Curve")}: ${d.curve?.source ?? "—"} ${d.curve?.date ? `(${date(d.curve.date)})` : ""} · `
      + `${t("Horizonte", "Horizon")}: ${d.horizon_months}M${d.horizon_du ? ` (${d.horizon_du} DU)` : ""} · `
      + `${t("Financiamento", "Financing")}: ${pc(d.financing?.rate, 3)} — ${d.financing?.label ?? ""}`);
    const nominal = market === "US" ? d.rows : d.rows.filter((r: any) => r.kind === "LTN" || r.kind === "NTN-F");
    const real = market === "US" ? [] : d.rows.filter((r: any) => r.kind !== "LTN" && r.kind !== "NTN-F");
    if (tab === "HIST") return renderHist(v, root, market, d);
    if (tab === "RISK") {
      root.replaceChildren(
        card(market === "BR" ? t("Prefixados (LTN, NTN-F): risco, carry e roll sobre o DI1", "Fixed-rate (LTN, NTN-F): risk, carry and roll off DI1")
          : t("Treasuries par: risco, carry e roll", "Par Treasuries: risk, carry and roll"), table(nominal, riskCols(market), { kit: false }), meta,
          el("div", { class: "alt-note" }, t("Carry = cupom recebido (reinvestido ao financiamento) + acréscimo do preço à própria taxa − custo de financiar o preço. Roll = efeito de a taxa passar à do prazo restante na curva de hoje (curva parada).",
            "Carry = coupon received (reinvested at the financing rate) + price accretion at the bond's yield − cost of financing the price. Roll = the yield moving to the remaining tenor's yield on today's curve (unchanged curve)."))),
        real.length ? card(t("Tesouro IPCA+ (NTN-B): risco em taxa real", "Tesouro IPCA+ (NTN-B): real-yield risk"), table(real, riskCols(market).slice(0, 8), { kit: false }),
          el("div", { class: "alt-note" }, t("Preço em % do VNA; sem carry (a curva real gratuita não tem vértices curtos confiáveis).", "Price in % of the indexed notional; no carry (the free real curve has no reliable short nodes)."))) : el("span"),
        source(d));
    } else if (tab === "HZ") {
      root.replaceChildren(card(`${t("Retorno no horizonte por cenário (%)", "Horizon return by scenario (%)")} · ${d.horizon_months}M`, scenarioGrid(d), meta,
        el("div", { class: "alt-note" }, t("Choque aplicado à taxa rolada no fim do horizonte. Paralelos em bp; inclinação/achatamento: ±25 bp até 2A, ∓25 bp a partir de 10A, linear entre. Retorno líquido de financiamento.",
          "Shock applied to the rolled yield at the horizon. Parallel in bp; steepener/flattener: ∓25 bp up to 2Y, ±25 bp from 10Y, linear between. Return net of financing.")), source(d)));
    } else if (tab === "ASW") {
      root.replaceChildren(card(t("Spreads sobre a curva", "Spreads over the curve"), table(nominal, spreadCols(market), { kit: false }), meta,
        el("div", { class: "alt-note" }, market === "BR" ? t("Curva de referência: DI1 (swap DI × pré). Perna flutuante anual (CDI composto). Spreads negativos = título mais caro que o DI.",
          "Reference curve: DI1 (DI × fixed swap). Annual floating leg (compounded CDI). Negative spreads = bond richer than DI.")
          : t("Curva de referência: zero bootstrap da própria curva par do Treasury, então os spreads ficam perto de zero; sem curva SOFR OIS gratuita.",
            "Reference curve: the zero bootstrap of the Treasury par curve itself, so spreads sit near zero; no free SOFR OIS curve.")), source(d)));
    } else {
      root.replaceChildren(card(market === "BR" ? t("Hedge com DI1 (vértice mais próximo do vencimento)", "DI1 hedge (vertex nearest to maturity)") : t("Hedge com o Treasury 10A", "Hedge with the 10Y Treasury"),
        table(nominal, hedgeCols(market), { kit: false }), meta, source(d)));
    }
  };
}

const HELP: [string, string] = [
  "Análise de títulos públicos. Brasil: LTN, NTN-F e NTN-B do Tesouro (taxas do Tesouro Transparente) contra a curva DI1 da B3; EUA: Treasuries par de 1 a 30 anos da curva do Treasury. Abas: risco e carry (preço, duration, convexidade, DV01, carry e roll no horizonte de 1, 3, 6 ou 12 meses com financiamento pelo DI implícito ou pela SOFR), cenários de choque (HZ1), spreads I, Z e asset swap par-par (ASW), hedge com DI1 ou com o 10A (PDH1) e o histórico de taxa de cada título. Valores calculados em itálico.",
  "Government bond analytics. Brazil: Tesouro LTN, NTN-F and NTN-B (Tesouro Transparente yields) against the B3 DI1 curve; US: par Treasuries from 1 to 30 years off the Treasury curve. Tabs: risk and carry (price, duration, convexity, DV01, carry and roll over a 1, 3, 6 or 12-month horizon financed at the implied DI or SOFR), shock scenarios (HZ1), I, Z and par-par asset-swap spreads (ASW), DI1 or 10Y hedge (PDH1) and the yield history of each bond. Computed values in italics.",
];
const TAILS = [...TABS.map((x) => x[0]), "BR", "US", ...HORIZONS];

register({ name: "COC", title: ["Carry, roll e risco de títulos", "Bond carry, roll and risk"], usage: "COC [RISK|HZ|ASW|HEDGE|HIST] [BR|US] [1|3|6|12]",
  tails: TAILS, examples: ["COC", "COC US 6", "COC HZ BR 12"], aliases: ["DURA", "CVXA", "PXAM"], help: HELP, render: render("RISK") });
register({ name: "HZ1", title: ["Retorno no horizonte por cenário", "Horizon return by scenario"], usage: "HZ1 [BR|US] [1|3|6|12]",
  tails: TAILS, examples: ["HZ1", "HZ1 US 12"], help: HELP, render: render("HZ") });
register({ name: "ASW", title: ["Spreads I, Z e asset swap", "I, Z and asset-swap spreads"], usage: "ASW [BR|US]",
  tails: TAILS, examples: ["ASW", "ASW US"], aliases: ["TED", "BLRV", "FIRV", "SS", "MSM"], help: HELP, render: render("ASW") });
register({ name: "PDH1", title: ["Hedge de títulos com DI1 / Treasury", "Bond hedge with DI1 / Treasury"], usage: "PDH1 [BR|US]",
  tails: TAILS, examples: ["PDH1", "PDH1 US"], aliases: ["FIHG", "FIGH"], help: HELP, render: render("HEDGE") });
register({ name: "YLDH", title: ["Histórico de taxa de título", "Bond yield history"], usage: "YLDH [BR|US] [título]",
  tails: TAILS, examples: ["YLDH", "YLDH US"], aliases: ["GY"], help: HELP, render: render("HIST") });
