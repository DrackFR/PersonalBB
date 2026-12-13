// SND / YASN (worker: strnotes.py). Structured-note pricer: capital-protected participation (PPN), reverse convertible
// (with optional knock-in), digital and autocallable notes (Monte Carlo) on the app's zero curves, with the issuer's
// margin against the issue price, delta / vega and the payoff at maturity.
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, t } from "../format";
import type { View } from "../types";
import { el, fill, table, tableExport, type Col } from "../ui";
import { card, kpi, PALETTE } from "./altdata";
import { form, provenance, query, type Field } from "./bondkit";
import { catChart } from "./catchart";

const ST = (v: Record<string, string>) => v.structure;
const FIELDS: Field[] = [
  { key: "structure", label: ["Estrutura", "Structure"], kind: "select", def: "PPN", options: [["PPN", "Capital protegido (PPN)"],
    ["RC", "Reverse convertible"], ["DIGITAL", "Digital"], ["AUTOCALL", "Autocall"]] },
  { key: "market", label: ["Curva", "Curve"], kind: "select", def: "BR", options: [["BR", "Brasil (DI1)"], ["US", "EUA (Treasury)"]] },
  { key: "ticker", label: ["Ativo (vol realizada)", "Underlying (realized vol)"], kind: "text", width: "110px", title: ["Ex.: PETR4, BOVA11, SPY", "E.g. PETR4, BOVA11, SPY"] },
  { key: "vol", label: ["Vol % a.a.", "Vol % p.a."], kind: "num", title: ["Vazio: realizada do ativo (ou 25%)", "Empty: the underlying's realized vol (or 25%)"] },
  { key: "years", label: ["Prazo (anos)", "Tenor (years)"], kind: "num", def: "3" },
  { key: "strike", label: ["Strike %", "Strike %"], kind: "num", def: "100" },
  { key: "participation", label: ["Participação %", "Participation %"], kind: "num", def: "100", show: (v) => ST(v) === "PPN" },
  { key: "protection", label: ["Proteção %", "Protection %"], kind: "num", def: "100", show: (v) => ST(v) === "PPN" || ST(v) === "DIGITAL" },
  { key: "cap", label: ["Teto de alta %", "Cap %"], kind: "num", show: (v) => ST(v) === "PPN" },
  { key: "coupon", label: ["Cupom % a.a.", "Coupon % p.a."], kind: "num", show: (v) => ST(v) !== "PPN" },
  { key: "ki", label: ["Knock-in %", "Knock-in %"], kind: "num", show: (v) => ST(v) === "RC" || ST(v) === "AUTOCALL" },
  { key: "autocall", label: ["Gatilho autocall %", "Autocall trigger %"], kind: "num", def: "100", show: (v) => ST(v) === "AUTOCALL" },
  { key: "coupon_barrier", label: ["Barreira do cupom %", "Coupon barrier %"], kind: "num", def: "70", show: (v) => ST(v) === "AUTOCALL" },
  { key: "freq", label: ["Observações/ano", "Observations/yr"], kind: "select", def: "2", options: [["1", "1"], ["2", "2"], ["4", "4"], ["12", "12"]], show: (v) => ST(v) === "AUTOCALL" },
  { key: "memory", label: ["Memória de cupom", "Coupon memory"], kind: "select", def: "", options: [["", "Não / No"], ["1", "Sim / Yes"]], show: (v) => ST(v) === "AUTOCALL" },
  { key: "q", label: ["Dividendos % a.a.", "Dividend % p.a."], kind: "num", def: "0" },
  { key: "credit_bp", label: ["Spread de crédito (bp)", "Credit spread (bp)"], kind: "num", def: "0" },
  { key: "fee", label: ["Taxa embutida %", "Embedded fee %"], kind: "num", def: "2", title: ["Preço de emissão = 100 − taxa", "Issue price = 100 − fee"] },
];

async function render(v: View) {
  const out = el("div", { class: "alt-root" });
  const f = form("strnotes:form", FIELDS, (vals) => run(vals));
  v.tool.replaceChildren();
  v.body.replaceChildren(f.box, out);

  async function run(vals: Record<string, string>) {
    fill(out, el("div", { class: "skeleton" }, el("div"), el("div")));
    try {
      const r: any = await api(`/api/strnotes?${qs(query(vals))}`, { signal: v.signal, timeoutMs: 180_000 });
      show(r);
      v.status({ source: r.source, event: r.curve?.date ?? null, badge: r.fixture ? "fixture" : "manual", badgeText: t("cálculo", "calc") });
    } catch (e) {
      fill(out, el("div", { class: "alt-note rx-err" }, String((e as Error).message ?? e)));
    }
  }

  function show(r: any) {
    const volSub = r.vol_from === "realized" && r.realized
      ? `${t("realizada", "realized")} ${r.ticker} ${date(r.realized.from)}–${date(r.realized.to)}`
      : r.vol_from === "user" ? t("informada", "user") : t("padrão", "default");
    const kp = [
      kpi(t("Valor teórico", "Theoretical value"), num(r.value, 2), t("% do nominal", "% of notional"), "rx-calc", t("calculado", "computed")),
      kpi(t("Preço de emissão", "Issue price"), num(r.issue_price, 2)),
      kpi(t("Margem do emissor", "Issuer margin"), num(r.margin, 2), t("emissão − valor teórico", "issue − theoretical"), r.margin > 0 ? "rx-down" : "rx-up"),
      kpi(t("Piso (renda fixa)", "Bond floor"), num(r.floor, 2)),
      kpi(t("Opção embutida", "Embedded option"), num(r.option, 2)),
      kpi("Delta (1%)", num(r.delta_1pct, 3), t("Δ valor por +1% no ativo", "Δ value per +1% in the underlying")),
      kpi("Vega (1 pt)", num(r.vega_1pt, 3), t("Δ valor por +1 pt de vol", "Δ value per +1 vol point")),
      kpi("Vol", `${num(r.vol, 1)}%`, volSub),
      kpi(t("Taxa da curva", "Curve rate"), `${num(r.rate, 2)}%`, t("zero contínua + crédito", "continuous zero + credit")),
    ];
    if (r.fair_participation != null) kp.push(kpi(t("Participação justa", "Fair participation"), `${num(r.fair_participation, 1)}%`,
      t("que zera a margem", "that zeroes the margin"), "rx-calc"));
    if (r.probability != null) kp.push(kpi(t("Prob. do cupom", "Coupon prob."), `${num(r.probability * 100, 1)}%`, t("neutra a risco", "risk-neutral"), "rx-calc"));
    if (r.expected_life != null) kp.push(kpi(t("Vida esperada", "Expected life"), `${num(r.expected_life, 2)} ${t("anos", "yrs")}`, `MC ${r.paths} ${t("caminhos", "paths")} · ± ${num(r.stderr, 3)}`, "rx-calc"));
    const labels = (r.payoff ?? []).map((x: any) => `${num(x.ratio * 100, 0)}%`);
    const chart = catChart(labels, [
      { name: t("Pagamento no vencimento (% do nominal)", "Payout at maturity (% of notional)"), color: PALETTE[0], kind: "line", values: r.payoff.map((x: any) => x.payoff) },
      { name: t("Nominal", "Notional"), color: PALETTE[2], kind: "line", dash: "4 3", values: r.payoff.map(() => 100) },
    ], (x) => num(x, 0), { height: 220 });
    const callCols: Col<any>[] = [
      { key: "years", label: t("Observação (anos)", "Observation (yrs)"), num: true, fmt: (x) => num(x, 2) },
      { key: "prob", label: t("Prob. de chamada %", "Call prob. %"), num: true, fmt: (x) => num(x * 100, 1) },
    ];
    const calls = (r.dates ?? []).map((d: number, i: number) => ({ years: d, prob: r.call_prob?.[i] ?? null }));
    fill(out, el("div", { class: "alt-kpis" }, ...kp),
      card(t("Pagamento no vencimento × ativo / inicial (sem chamada antecipada)", "Payout at maturity × underlying / initial (no early call)"), chart),
      calls.length ? card(t("Probabilidade de autocall por observação", "Autocall probability by observation"), table(calls, callCols, { kit: false })) : null,
      provenance(r));
    v.setExport(() => tableExport("strnotes_payoff", r.payoff, [
      { key: "ratio", label: "S_T/S0", fmt: (x) => num(x, 2) }, { key: "payoff", label: "payoff", fmt: (x) => num(x, 4) }]));
  }
  f.go();
}

register({
  name: "SND", title: ["Notas estruturadas (precificação)", "Structured notes (pricing)"], usage: "SND", examples: ["SND", "YASN"], aliases: ["YASN"],
  help: [
    "Precificação de notas estruturadas (COE no Brasil): capital protegido com participação (PPN), reverse convertible (com knock-in opcional), digital e autocall (Monte Carlo com caminhos antitéticos). Desconta na curva zero do app (DI1 ou Treasury) mais o spread de crédito do emissor; volatilidade realizada do ativo informado ou digitada. Mostra o valor teórico, o piso de renda fixa, a opção embutida, a margem do emissor contra o preço de emissão, delta, vega, a participação justa e o pagamento no vencimento. Black-Scholes com vol constante, sem smile; valor de modelo, não cotação.",
    "Structured note pricing (COE in Brazil): capital-protected participation (PPN), reverse convertible (optional knock-in), digital and autocallable (Monte Carlo with antithetic paths). Discounts on the app's zero curve (DI1 or Treasury) plus the issuer's credit spread; volatility from the given underlying's realized vol or typed in. Shows the theoretical value, bond floor, embedded option, issuer margin against the issue price, delta, vega, fair participation and the payout at maturity. Black-Scholes with flat vol, no smile; a model value, not a quote.",
  ],
  render: (v) => render(v),
});
