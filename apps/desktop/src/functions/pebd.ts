// PEBD — valuation bands (worker pebd.py, GET /api/pebd/{ticker}): price against lines of constant P/E, P/B,
// EV/EBITDA or P/S (the window's mean and ±1/±2 standard deviations), each fundamental used only from the day it was
// filed. PEBD PETR4 [PE|PB|EVEBITDA|PS] [3Y|5Y|10Y]
import "./pebd.css";
import { LineSeries, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, pct, signClass, t } from "../format";
import { kvStrip } from "../screen";
import { el, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { cssVar } from "../design/theme";
import { makeChart } from "./charts";
import { themedChart, tokenSeries } from "./seriespaint";

const METRICS = ["PE", "PB", "EVEBITDA", "PS"];
const LABEL: Record<string, string> = { PE: "P/E", PB: "P/B", EVEBITDA: "EV/EBITDA", PS: "P/S" };
const SPANS = ["3Y", "5Y", "10Y"];
// Band key, legend label, colour token, dashed.
const BANDS: [string, string, string, boolean][] = [
  ["p2", "+2σ", "--series-5", true], ["p1", "+1σ", "--series-8", true], ["mean", "μ", "--series-4", false],
  ["m1", "−1σ", "--series-6", true], ["m2", "−2σ", "--series-3", true],
];
const REASONS: Record<string, [string, string]> = {
  not_filed_yet: ["nada entregue ainda", "nothing filed yet"],
  negative: ["denominador zero ou negativo", "zero or negative denominator"],
  negative_ev: ["EV negativo", "negative EV"],
  stale: ["balanço velho demais", "statements too old"],
  missing: ["conta ausente", "account missing"],
  missing_da: ["sem depreciação e amortização", "no depreciation and amortisation"],
  missing_net_debt: ["sem dívida líquida", "no net debt"],
  financial: ["instituição financeira: não se aplica", "financial institution: not applicable"],
  no_shares: ["sem quantidade de ações", "no share count"],
};
const BASIS: Record<string, [string, string]> = {
  composicao_capital: ["composição do capital (CVM)", "CVM capital table"],
  implied_eps: ["implícitas em lucro ÷ LPA", "implied by net income ÷ EPS"],
  dei_cover: ["capa do documento (SEC)", "SEC cover page"],
  weighted_average: ["média ponderada diluída", "diluted weighted average"],
  fixture: ["sintéticas (fixture)", "synthetic (fixture)"],
};

const reason = (r: string) => (REASONS[r] ? t(...REASONS[r]) : r);
const x = (v: number | null | undefined) => (v == null ? "—" : `${num(v, 2)}x`);

register({
  name: "PEBD",
  title: ["Bandas de valuation", "Valuation bands"],
  needsSecurity: true,
  tails: [...METRICS, ...SPANS],
  usage: "PEBD <TICKER> [PE|PB|EVEBITDA|PS] [3Y|5Y|10Y]",
  examples: ["PEBD PETR4", "PEBD WEGE3 EVEBITDA 10Y", "PEBD AAPL.US PS 5Y"],
  help: [
    "Bandas de P/L, P/VP, EV/EBITDA e P/Receita de uma ação da B3 ou dos EUA: preço contra as linhas de múltiplo constante (média, ±1 e ±2 desvios-padrão da janela) aplicadas ao fundamento de 12 meses de cada dia. Cada balanço só entra a partir do dia em que foi entregue (CVM DT_RECEB; SEC filed). Preço e ações na base acionária de hoje. Denominador zero ou negativo não gera múltiplo. A tabela mostra o preço implícito hoje em cada banda.",
    "P/E, P/B, EV/EBITDA and price-to-sales bands of a B3 or US stock: price against the lines of constant multiple (mean, ±1 and ±2 standard deviations of the window) applied to the trailing-12-month fundamental of each day. A statement is used only from the day it was filed (CVM DT_RECEB; SEC filed). Price and shares on today's share basis. A zero or negative denominator gives no multiple. The table shows today's implied price at each band.",
  ],
  async render(v) {
    const ticker = v.ctx.security!;
    const metric = METRICS.find((m) => v.ctx.tails.includes(m)) ?? "PE";
    const span = SPANS.find((s) => v.ctx.tails.includes(s)) ?? "5Y";
    const chip = (label: string, active: boolean, onclick: () => void) =>
      el("button", { type: "button", class: `chip ${active ? "on" : ""}`, onclick, "aria-pressed": String(active) }, label);
    v.tool.replaceChildren(
      ...METRICS.map((m) => chip(LABEL[m], m === metric, () => v.retail([m, span]))),
      ...SPANS.map((s) => chip(s, s === span, () => v.retail([metric, s]))));
    loading(v, "CVM / SEC");
    let d: any;
    try {
      d = await api(`/api/pebd/${encodeURIComponent(ticker)}?${qs({ metric, years: span })}`, { signal: v.signal, timeoutMs: 180_000 });
    } catch (e) {
      showError(v, e);
      return;
    }
    const s = d.stats, cur = d.current;
    v.subtitle(`${d.ticker} · ${LABEL[metric]} · ${span}`);

    const rows = BANDS.map(([key, label]) => ({ key, label, ...d.today[key] }));
    rows.splice(3, 0, { key: "median", label: t("mediana", "median"), ...d.today.median });
    rows.unshift({ key: "max", label: t("máximo", "max"), ...d.today.max });
    rows.push({ key: "min", label: t("mínimo", "min"), ...d.today.min });
    const cols: Col<any>[] = [
      { key: "label", label: t("Banda", "Band") },
      { key: "level", label: t("Múltiplo", "Multiple"), num: true, fmt: (y) => x(y) },
      { key: "price", label: t(`Preço implícito (${d.currency})`, `Implied price (${d.currency})`), num: true,
        fmt: (y) => (y == null ? "—" : num(y, 2)) },
      { key: "upside", label: t("vs preço atual", "vs current price"), num: true, cls: (y) => signClass(y), fmt: (y) => (y == null ? "—" : pct(y, 1)) },
    ];

    const chartBox = el("div", { class: "pebd-chart" });
    const lines: [string, string, boolean, number, (number | null)[]][] = [
      [t("Preço", "Price"), "--chart-line", false, 2, d.series.map((r: any) => r.price)],
      ...BANDS.map(([key, label, token, dashed]): [string, string, boolean, number, (number | null)[]] =>
        [`${label} ${x(d.levels[key])}`, token, dashed, 1, d.lines[key]]),
    ];
    const current = cur.multiple == null ? `— (${reason(cur.reason)})` : x(cur.multiple);
    fill(v.body, el("div", { class: "pebd-page" },
      kvStrip([
        [t("Atual", "Current"), current],
        [t("Média", "Mean"), x(s.mean)],
        [t("Mediana", "Median"), x(s.median)],
        [t("Desvio", "Std dev"), s.std == null ? "—" : num(s.std, 2)],
        [t("Mín / Máx", "Min / Max"), s.n ? `${x(s.min)} / ${x(s.max)}` : "—"],
        [t("Percentil", "Percentile"), s.percentile == null ? "—" : `${num(s.percentile, 0)}%`],
        ["vs μ", s.sigmas == null ? "—" : `${s.sigmas > 0 ? "+" : ""}${num(s.sigmas, 2)}σ`],
        [t("Preço", "Price"), `${num(cur.price, 2)} (${date(cur.date)})`],
        [t("Base/ação 12m", "TTM per share"), cur.value == null ? "—" : num(cur.value, 2)],
        [t("Período", "Period"), cur.period_end ? date(cur.period_end) : "—"],
        [cur.basis === "assumed" ? t("Entrega (assumida)", "Filed (assumed)") : t("Entregue", "Filed"), cur.available ? date(cur.available) : "—"],
        [t("Ações", "Shares"), d.shares_basis && BASIS[d.shares_basis] ? t(...BASIS[d.shares_basis]) : "—"],
      ]),
      el("div", { class: "sect" }, t(`Preço e bandas de ${LABEL[metric]} constante`, `Price and constant ${LABEL[metric]} bands`)),
      el("div", { class: "chips" }, ...lines.map(([name, token]) => el("span", { class: "chip" },
        el("span", { style: { color: `var(${token})` } }, "●"), " ", name))),
      chartBox,
      el("div", { class: "sect" }, t("Preço implícito hoje em cada banda", "Today's implied price at each band")),
      table(rows, cols, {}),
      ...(d.warnings as [string, string][]).map((w) => el("div", { class: "note pebd-warn" }, t(...w))),
      Object.keys(d.null_days).length
        ? el("div", { class: "note" }, t("Dias sem múltiplo: ", "Days with no multiple: ")
          + Object.entries(d.null_days as Record<string, number>).map(([k, n]) => `${reason(k)} (${n})`).join(" · "))
        : null));

    const chart = themedChart(v, makeChart(v, chartBox));
    for (const [name, token, dashed, width, values] of lines) {
      const s2 = tokenSeries(v, chart.addSeries(LineSeries, { color: cssVar(token), title: "", lineWidth: width as 1 | 2,
        lineStyle: dashed ? 2 : 0, priceLineVisible: false, lastValueVisible: name === lines[0][0], crosshairMarkerVisible: false }), token);
      s2.setData(d.series.map((r: any, i: number) => (values[i] == null ? { time: r.date as Time } : { time: r.date as Time, value: values[i]! })));
    }
    chart.timeScale().fitContent();

    v.status({ source: [...d.sources, ...d.price_sources].join(" · "), event: cur.date, base: d.currency,
      badge: String(d.sources[0]).startsWith("FIXTURE") ? "fixture" : "fresh" });
    const seriesCols: Col<any>[] = [
      { key: "date", label: t("Data", "Date") }, { key: "price", label: t("Preço", "Price"), num: true },
      { key: "multiple", label: LABEL[metric], num: true }, { key: "value", label: t("Base/ação 12m", "TTM per share"), num: true },
      { key: "period_end", label: t("Fim do período", "Period end") }, { key: "available", label: t("Entregue em", "Filed on") },
      { key: "reason", label: t("Sem múltiplo porque", "No multiple because") },
    ];
    v.setExport(() => tableExport(`pebd_${d.ticker}_${metric}_${span}`, d.series, seriesCols));
  },
});
