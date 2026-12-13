// OAS1 / AOAS / OASD / FIBC (worker: oas.py). Option-adjusted spread of callable and putable bonds on the app's own
// curves (US Treasury zero bootstrap, B3 DI1) with a Hull-White trinomial tree (stdlib): OAS, Z-spread, option value,
// OAD / OAC, OAS by volatility, price by OAS, and yield to each call date / yield-to-worst (FIBC).
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, pct, t } from "../format";
import type { View } from "../types";
import { el, fill, table, tableExport, type Col } from "../ui";
import { card, kpi } from "./altdata";
import { comp, form, kv, provenance, query, signed, type Field } from "./bondkit";

const FIELDS: Field[] = [
  { key: "market", label: ["Mercado", "Market"], kind: "select", options: [["US", "EUA (Treasury)"], ["BR", "Brasil (DI1)"]], def: "US" },
  { key: "maturity", label: ["Vencimento", "Maturity"], kind: "date", title: ["Vazio = exemplo de 10 anos", "Empty = 10-year example"] },
  { key: "coupon", label: ["Cupom % a.a.", "Coupon % p.a."], kind: "num", def: "5" },
  { key: "freq", label: ["Cupons/ano", "Coupons/yr"], kind: "select", options: [["2", "2"], ["1", "1"], ["4", "4"], ["12", "12"]], def: "2" },
  { key: "calls", label: ["Calls (data:preço,…)", "Calls (date:price,…)"], kind: "text", width: "230px",
    title: ["Ex.: 2029-06-15:101,2030-06-15:100", "E.g. 2029-06-15:101,2030-06-15:100"] },
  { key: "puts", label: ["Puts (data:preço,…)", "Puts (date:price,…)"], kind: "text", width: "160px" },
  { key: "style", label: ["Exercício", "Exercise"], kind: "select", options: [["american", "Americano (contínuo)"], ["bermudan", "Bermudano (datas)"]], def: "american" },
  { key: "price", label: ["Preço limpo", "Clean price"], kind: "num", title: ["Vazio: preço no OAS informado", "Empty: price at the given OAS"] },
  { key: "oas", label: ["ou OAS (bp)", "or OAS (bp)"], kind: "num" },
  { key: "sigma", label: ["σ normal %", "Normal σ %"], kind: "num", title: ["Vazio: volatilidade realizada da taxa de 2 anos", "Empty: 2-year yield realized vol"] },
  { key: "a", label: ["Reversão a %", "Mean rev. a %"], kind: "num", def: "3" },
];

function render(defTab: "OAS" | "YTW") {
  return async (v: View) => {
    const out = el("div", { class: "alt-root" });
    const tailMarket = v.ctx.tails.map((x) => x.toUpperCase()).find((x) => x === "BR" || x === "US");
    const f = form(`oas:form`, FIELDS, (vals) => run(vals));
    if (tailMarket) f.vals.market = tailMarket;
    v.tool.replaceChildren();
    v.body.replaceChildren(f.box, out);

    async function run(vals: Record<string, string>) {
      fill(out, el("div", { class: "skeleton" }, el("div"), el("div")));
      try {
        const r: any = await api(`/api/oas?${qs(query(vals))}`, { signal: v.signal, timeoutMs: 180_000 });
        show(r);
        v.status({ source: r.source, event: r.curve?.date, badge: "manual", badgeText: t("cálculo", "calc") });
      } catch (e) {
        fill(out, el("div", { class: "alt-note rx-err" }, String((e as Error).message ?? e)));
      }
    }

    function show(r: any) {
      const ytwCols: Col<any>[] = [
        { key: "to", label: t("Até", "To"), fmt: (x) => (x === "call" ? "Call" : t("Vencimento", "Maturity")) },
        { key: "date", label: t("Data", "Date"), fmt: (x) => date(x) },
        { key: "price", label: t("Preço de resgate", "Redemption price"), num: true, fmt: (x) => num(x, 2) },
        { key: "years", label: t("Anos", "Years"), num: true, fmt: (x) => num(x, 2) },
        { key: "yield", label: t("Taxa", "Yield"), num: true, fmt: (x, row) => comp(pct(x, 3, false), row.worst ? t("pior taxa (yield-to-worst)", "yield-to-worst") : undefined) },
      ];
      const volCols: Col<any>[] = [
        { key: "sigma", label: "σ %", num: true, fmt: (x) => num(x, 2) },
        { key: "oas_bp", label: "OAS (bp)", num: true, fmt: (x) => signed(x, 1) },
        { key: "option_value", label: t("Valor da opção", "Option value"), num: true, fmt: (x) => comp(num(x, 3)) },
      ];
      const pxCols: Col<any>[] = [
        { key: "oas_bp", label: "OAS (bp)", num: true, fmt: (x) => num(x, 0) },
        { key: "clean", label: t("Preço (com opções)", "Price (with options)"), num: true, fmt: (x) => comp(num(x, 3)) },
        { key: "straight", label: t("Preço (sem opções)", "Price (straight)"), num: true, fmt: (x) => comp(num(x, 3)) },
      ];
      const w = r.yield_to_worst;
      const kpis = el("div", { class: "alt-kpis" },
        kpi("OAS", `${num(r.oas_bp, 1)} bp`, t("spread na taxa curta", "short-rate spread"), "", t("calculado", "computed")),
        kpi("Z-spread", r.z_spread_bp == null ? "—" : `${num(r.z_spread_bp, 1)} bp`, t("fluxos até o vencimento", "flows to maturity")),
        kpi(t("Valor da opção", "Option value"), num(r.option_value, 3), t("sem opções − com opções", "straight − with options")),
        kpi("OAD", num(r.oad, 2), `${t("sem opções", "straight")} ${num(r.straight_duration, 2)}`),
        kpi("OAC", num(r.oac, 1)),
        kpi(t("Preço limpo", "Clean price"), num(r.clean, 3), `${t("sujo", "dirty")} ${num(r.dirty, 3)} · ${t("corrido", "accrued")} ${num(r.accrued, 3)}`),
        kpi("Yield-to-worst", w ? pct(w.yield, 3, false) : "—", w ? `${w.to === "call" ? "call" : t("venc.", "mat.")} ${date(w.date)}` : ""),
        kpi("Vega", num(r.vega_10bp, 3), t("Δ preço por +10 bp de σ", "Δ price per +10 bp of σ")));
      const model = kv([
        [t("Modelo", "Model"), r.model?.name],
        ["a / σ", `${num(r.model?.a, 2)}% / ${num(r.model?.sigma, 3)}%`],
        [t("Origem do σ", "σ from"), r.model?.sigma_from === "user" ? t("informado", "user") : r.model?.sigma_from],
        [t("Árvore", "Tree"), `${r.steps} ${t("passos", "steps")} · dt ${num(r.dt, 4)} · jmax ${r.jmax}`],
        [t("Calls", "Calls"), (r.calls ?? []).map((c: any) => `${date(c.date)} @ ${num(c.price, 2)}`).join(", ") || "—"],
        [t("Puts", "Puts"), (r.puts ?? []).map((c: any) => `${date(c.date)} @ ${num(c.price, 2)}`).join(", ") || "—"],
        [t("Exercício", "Exercise"), r.style],
      ]);
      const ytw = card(t("Taxa até cada call e yield-to-worst (FIBC)", "Yield to each call and yield-to-worst (FIBC)"),
        table(r.ytw, ytwCols, { kit: false, rowClass: (x: any) => (x.worst ? "bk-worst" : "") }));
      const grids = el("div", { class: "bk-grid" },
        card(t("OAS por volatilidade", "OAS by volatility"), table(r.oas_by_vol ?? [], volCols, { kit: false })),
        card(t("Preço por OAS", "Price by OAS"), table(r.price_by_oas ?? [], pxCols, { kit: false })));
      fill(out, kpis, ...(defTab === "YTW" ? [ytw, card(t("Modelo", "Model"), model), grids] : [card(t("Modelo", "Model"), model), grids, ytw]),
        provenance(r));
      v.setExport(() => tableExport("oas_ytw", r.ytw, ytwCols));
    }
    f.go();
  };
}

const HELP: [string, string] = [
  "Spread ajustado por opcionalidade (OAS) de títulos com call ou put, nas curvas do app: zero do Treasury (EUA) ou DI1 da B3 (Brasil). Modelo Hull-White de 1 fator em árvore trinomial ajustada à curva; σ estimado pela volatilidade realizada da taxa de 2 anos (sem superfície de swaptions gratuita) ou informado. Mostra OAS, Z-spread, valor da opção, duration e convexidade efetivas com OAS fixo (OAD/OAC), OAS por volatilidade, preço por OAS e a taxa até cada call com o yield-to-worst. Vazio = exemplo de 10 anos com call a 100 a partir do 3º ano. Valores de modelo, não cotações.",
  "Option-adjusted spread (OAS) of callable and putable bonds on the app's curves: Treasury zero (US) or B3 DI1 (Brazil). Hull-White one-factor trinomial tree fitted to the curve; σ estimated from the 2-year yield's realized vol (no free swaption surface) or given. Shows OAS, Z-spread, option value, effective duration and convexity at a fixed OAS (OAD/OAC), OAS by volatility, price by OAS and the yield to each call with the yield-to-worst. Empty = a 10-year example callable at 100 from year 3. Model values, not quotes.",
];

register({ name: "OAS1", title: ["Spread ajustado por opção (OAS)", "Option-adjusted spread (OAS)"], usage: "OAS1 [US|BR]",
  tails: ["US", "BR"], examples: ["OAS1", "OAS1 BR", "AOAS"], aliases: ["AOAS", "OASD"], help: HELP, render: (v) => render("OAS")(v) });
register({ name: "FIBC", title: ["Preço, taxa e resgate antecipado", "Price, yield and call analysis"], usage: "FIBC [US|BR]",
  tails: ["US", "BR"], examples: ["FIBC", "FIBC BR"], help: HELP, render: (v) => render("YTW")(v) });
