// FCST — univariate forecasting (worker forecast.py, stdlib ports of the statsmodels / functime / gluonts classical
// models): any SERIES id (SGS:433, FRED:CPIAUCSL, WB:…) or any security close. Terminal layout: a summary line, then
// numbered tabs — 1) chart of the history with the chosen model's forecast and 80/95 % bands beside the forecast
// table, 2) model comparison (rolling-origin back-test errors, AICc, parameters; click a row to show that model),
// 3) residual diagnostics (ACF bars, Ljung–Box) and the stationarity tests behind the ARIMA order.
import "./forecast.css";
import { LineSeries, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { MARKETS, register, withMarket } from "../command";
import { date, num, pct, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, table, type Col } from "../ui";
import { box, boxHead, kvStrip, pageTabs } from "../screen";
import { makeChart } from "./charts";
import { cssVar, onThemeChange } from "../design/theme";

const PICKS = ["AUTO", "ENS", "ETS", "ARIMA", "THETA", "NAIVE", "DRIFT"];
const ALL_MODELS = ["NAIVE", "SNAIVE", "DRIFT", "SES", "HOLT", "HOLTD", "SEAS", "HWA", "HWAD", "HWM", "HWMD", "ARIMA", "THETA", "ENS"];
const YEARS = ["3Y", "5Y", "10Y", "15Y", "20Y", "30Y"];

const pickLabel = (p: string) => ({ AUTO: t("Melhor (back-test)", "Best (back-test)"), ENS: t("Combinação", "Combination"),
  ETS: t("ETS (AICc)", "ETS (AICc)"), ARIMA: "ARIMA", THETA: "Theta", NAIVE: t("Ingênuo", "Naive"), DRIFT: "Drift" } as Record<string, string>)[p] ?? p;
const FREQ: Record<string, [string, string]> = { D: ["diária", "daily"], W: ["semanal", "weekly"], M: ["mensal", "monthly"], Q: ["trimestral", "quarterly"], A: ["anual", "annual"] };

/** Reads the tails: [id, horizon, years, log, model]. The id may span two tokens ("AAPL US"). */
function parseTails(tails: string[]) {
  let id: string | undefined, h: string | undefined, years: string | undefined, log: boolean | undefined, model = "AUTO";
  for (let i = 0; i < tails.length; i++) {
    const x = tails[i];
    if (/^\d+$/.test(x)) h = x;
    else if (YEARS.includes(x) || /^\d+Y$/.test(x)) years = x.slice(0, -1);
    else if (x === "LOG") log = true;
    else if (x === "NOLOG") log = false;
    else if (PICKS.includes(x) || ALL_MODELS.includes(x)) model = x;
    else if (!id && !MARKETS[x]) {
      if (x.includes(":")) id = x;
      else { const [sid, used] = withMarket(x, tails[i + 1]); id = sid; i += used; }
    }
  }
  return { id, h, years, log, model };
}

const fmtV = (x: number | null | undefined) => (x == null ? "—" : num(x, Math.abs(x) >= 1000 ? 0 : Math.abs(x) >= 10 ? 2 : Math.abs(x) >= 1 ? 3 : 4));
const paramText = (p: Record<string, any>) => Object.entries(p ?? {}).map(([k, v]) => `${k}=${typeof v === "number" ? num(v, Math.abs(v) >= 100 ? 1 : 3) : v}`).join(" · ");
const orderText = (o: number[] | null | undefined) => (o ? `(${o[0]},${o[1]},${o[2]})${o[6] ? `(${o[3]},${o[4]},${o[5]})${o[6]}` : ""}` : "");
const modelName = (m: any) => `${t(m.pt, m.en)}${m.order ? ` ${orderText(m.order)}` : ""}`;

register({
  name: "FCST",
  title: ["Previsão de séries", "Time-series forecast"],
  aliases: ["FORECAST", "PREV"],
  tails: [...PICKS, ...ALL_MODELS, ...YEARS, "LOG", "NOLOG"],
  usage: "FCST <SÉRIE|TICKER> [horizonte] [AUTO|ENS|ETS|ARIMA|THETA|NAIVE|DRIFT|SES|HOLT|HWA…] [LOG|NOLOG] [<n>Y]",
  examples: ["FCST SGS:433 12", "FCST PETR4 20", "FCST FRED:CPIAUCSL 24 ARIMA", "FCST SGS:24364 12 ENS"],
  help: [
    "Previsão univariada de qualquer série do SERIES (SGS:, FRED:, WB:, DBN:, …) ou do fechamento de um ativo (ajustado por proventos). Frequência detectada (diária, semanal, mensal, trimestral, anual) define a sazonalidade. Modelos: ingênuo, ingênuo sazonal, drift; suavização exponencial (SES, Holt, Holt amortecido, sazonal, Holt–Winters aditivo/multiplicativo, amortecidos) com parâmetros por mínimos quadrados (Nelder–Mead) e escolha por AICc; ARIMA(p,d,q)(P,D,Q) por soma de quadrados condicional, d por KPSS, D pela força sazonal, ordens por busca stepwise em AICc; método Theta; e a combinação ETS + ARIMA + Theta. Intervalos de 80% e 95% analíticos (ou por bootstrap dos resíduos no Holt–Winters multiplicativo). Back-test com origem móvel (até 5 origens, modelos reestimados): MAE, RMSE, MAPE e MASE — o modelo padrão é o de menor MASE. Diagnóstico: ACF dos resíduos e Ljung–Box, testes ADF e KPSS. LOG ajusta em logaritmo (padrão para preços). Cuidado: preços diários são quase um passeio aleatório — os modelos raramente batem o ingênuo fora da amostra e a faixa importa mais que a linha; previsões usam só o passado da própria série.",
    "Univariate forecast of any SERIES id (SGS:, FRED:, WB:, DBN:, …) or a security's close (dividend-adjusted). The detected frequency (daily, weekly, monthly, quarterly, annual) sets the seasonality. Models: naive, seasonal naive, drift; exponential smoothing (SES, Holt, damped Holt, seasonal, additive/multiplicative Holt–Winters, damped) fitted by least squares (Nelder–Mead) and picked by AICc; ARIMA(p,d,q)(P,D,Q) by conditional sum of squares, d by KPSS, D by seasonal strength, orders by a stepwise AICc search; the Theta method; and the ETS + ARIMA + Theta combination. 80% and 95% intervals are analytic (residual bootstrap for multiplicative Holt–Winters). Rolling-origin back-test (up to 5 origins, models refitted): MAE, RMSE, MAPE and MASE — the default model is the lowest MASE. Diagnostics: residual ACF and Ljung–Box, ADF and KPSS tests. LOG fits in logs (default for prices). Caveat: daily prices are close to a random walk — models rarely beat naive out of sample and the band matters more than the line; forecasts use only the series' own past.",
  ],
  async render(v) {
    const p = parseTails(v.ctx.tails);
    const go = (o: Partial<{ id: string; h: string; years: string; log: boolean | undefined; model: string }>) => {
      const n = { ...p, ...o };
      v.retail([n.id ?? "", ...(n.h ? [n.h] : []), ...(n.model && n.model !== "AUTO" ? [n.model] : []),
                ...(n.log === true ? ["LOG"] : n.log === false ? ["NOLOG"] : []), ...(n.years ? [`${n.years}Y`] : [])].filter(Boolean));
    };
    const idIn = el("input", { class: "field fc-id", value: p.id ?? "", placeholder: t("série ou ativo (SGS:433, PETR4)", "series or security (SGS:433, PETR4)") }) as HTMLInputElement;
    idIn.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      const toks = idIn.value.trim().toUpperCase().split(/\s+/).filter(Boolean);
      const q = parseTails(toks);
      go({ id: q.id ?? toks[0], h: q.h ?? p.h });
    });
    const hIn = el("input", { class: "field num fc-h", value: p.h ?? "", placeholder: "h", title: t("Horizonte (períodos)", "Horizon (periods)") }) as HTMLInputElement;
    hIn.addEventListener("keydown", (e) => { if (e.key === "Enter" && /^\d+$/.test(hIn.value.trim())) go({ h: hIn.value.trim() }); });
    v.tool.replaceChildren(idIn, el("span", { class: "cap fc-lbl" }, "h"), hIn, el("span", { class: "tb-sep" }),
      ...PICKS.map((m) => el("button", { class: `chip ${p.model === m ? "on" : ""}`, onclick: () => go({ model: m }) }, pickLabel(m))),
      el("span", { class: "tb-sep" }),
      el("button", { class: `chip ${p.log === true ? "on" : ""}`, title: t("Ajustar em logaritmo (padrão para preços)", "Fit in logs (default for prices)"),
        onclick: () => go({ log: p.log === true ? false : true }) }, "LOG"),
      ...YEARS.map((y) => el("button", { class: `chip ${p.years === y.slice(0, -1) ? "on" : ""}`, title: t("Janela de histórico", "History window"),
        onclick: () => go({ years: p.years === y.slice(0, -1) ? undefined : y.slice(0, -1) }) }, y)));
    if (!p.id) {
      fill(v.body, el("div", { class: "scr-page" }, el("div", { class: "scr-note" },
        t("Informe uma série ou um ativo: FCST SGS:433 12 (IPCA mensal, 12 meses), FCST PETR4 20 (20 pregões).",
          "Type a series or a security: FCST SGS:433 12 (monthly IPCA, 12 months), FCST PETR4 20 (20 sessions)."))));
      return;
    }
    loading(v, t("histórico e ajuste dos modelos", "history and model fitting"));
    try {
      const d = await api(`/api/fcst?${qs({ id: p.id, h: p.h, years: p.years, log: p.log === undefined ? undefined : p.log ? "1" : "0" })}`, { signal: v.signal });
      renderForecast(v, d, p.model, (m) => go({ model: m }));
    } catch (e) {
      showError(v, e);
    }
  },
});

function renderForecast(v: View, d: any, pick: string, choose: (m: string) => void) {
  const byId: Record<string, any> = Object.fromEntries(d.models.map((m: any) => [m.id, m]));
  const selId = pick === "AUTO" ? d.best : pick === "ETS" ? d.ets_best : byId[pick] ? pick : d.best;
  const sel = byId[selId] ?? d.models[0];
  // Series colours from the tokens (history = --chart-line, forecast and bands = --accent, fitted = --text-muted); read
  // again and re-applied when the theme changes (see the end of this function).
  const inks = () => ({ accent: cssVar("--accent"), line: cssVar("--chart-line", cssVar("--text-primary")), muted: cssVar("--text-muted") });
  const freq = FREQ[d.freq] ?? [d.freq, d.freq];
  const last = d.values[d.values.length - 1];
  const fEnd = sel.forecast[sel.forecast.length - 1];
  const strip = kvStrip([
    [d.label, `${fmtV(last)} ${d.unit && d.kind === "series" ? d.unit : ""}`.trim()],
    [t("Modelo", "Model"), modelName(sel)],
    [`h=${d.h}`, `${fmtV(fEnd)} [${fmtV(sel.lo95[sel.lo95.length - 1])}; ${fmtV(sel.hi95[sel.hi95.length - 1])}]`],
    [t(`MAE ÷ ${sel.backtest.rel_to === "SNAIVE" ? "ingênuo saz." : "ingênuo"}`, `MAE ÷ ${sel.backtest.rel_to === "SNAIVE" ? "s. naive" : "naive"}`),
      sel.backtest.rel_mae == null ? "—" : num(sel.backtest.rel_mae, 2), sel.backtest.rel_mae == null ? "" : sel.backtest.rel_mae < 1 ? "scr-up" : sel.backtest.rel_mae > 1 ? "scr-down" : ""],
    ["MASE", sel.backtest.mase == null ? "—" : num(sel.backtest.mase, 2)],
    [t("Freq.", "Freq."), `${t(...freq)}${d.m > 1 ? ` · m=${d.m}` : ""}`],
    ["n", String(d.n)],
    d.log ? ["LOG", t("sim", "yes")] : null,
  ], t("MAE ÷ ingênuo < 1: o modelo errou menos que o ingênuo no mesmo back-test. MASE (M4): erro fora da amostra ÷ erro do ingênuo de um passo dentro da amostra — cresce com o horizonte",
       "MAE ÷ naive < 1: the model erred less than naive in the same back-test. MASE (M4): out-of-sample error ÷ in-sample one-step naive error — grows with the horizon"));

  // ---- page 1: chart + forecast table
  const chartBox = el("div", { class: "chart-box" });
  const legend = el("div", { class: "chart-legend" },
    el("span", { style: { color: "var(--chart-line)" } }, `■ ${d.label}`), "   ",
    el("span", { style: { color: "var(--accent)" } }, `■ ${modelName(sel)}`), "   ",
    el("span", { class: "muted" }, t("— 80%  ··· 95%", "— 80%  ··· 95%")));
  const fRows = d.future.map((dt: string, i: number) => ({ date: dt, f: sel.forecast[i], lo80: sel.lo80[i], hi80: sel.hi80[i], lo95: sel.lo95[i], hi95: sel.hi95[i] }));
  const fCols: Col<any>[] = [
    { key: "date", label: t("Data", "Date"), fmt: (x) => date(x) },
    { key: "f", label: t("Previsão", "Forecast"), num: true, fmt: fmtV },
    { key: "lo80", label: "80% −", num: true, fmt: fmtV }, { key: "hi80", label: "80% +", num: true, fmt: fmtV },
    { key: "lo95", label: "95% −", num: true, fmt: fmtV }, { key: "hi95", label: "95% +", num: true, fmt: fmtV },
  ];
  const page1 = () => el("div", { class: "scr-split" },
    el("div", { class: "scr-main" }, el("div", { class: "fc-chart" }, el("div", { class: "chart-wrap" }, legend, chartBox))),
    el("div", { class: "scr-side fc-side" },
      box(boxHead(1, t("Previsão", "Forecast")), table(fRows, fCols)),
      el("div", { class: "scr-note" },
        t(`Intervalos: ${sel.interval ?? "—"}. `, `Intervals: ${sel.interval ?? "—"}. `),
        d.log ? t("Ajuste em log: a linha é a mediana (exp da média em log). ", "Fitted in logs: the line is the median (exp of the log mean). ") : "",
        ...(d.notes ?? []).map((n: string) => `${n}. `))));

  // ---- page 2: model comparison
  const mCols: Col<any>[] = [
    { key: "id", label: t("Modelo", "Model"), fmt: (_, r) => el("span", { class: r.id === sel.id ? "fc-sel" : "" }, `${r.id === d.best ? "★ " : ""}${modelName(r)}`), raw: (r) => r.id },
    { key: "family", label: t("Família", "Family") },
    { key: "mase", label: "MASE", num: true, raw: (r) => r.backtest.mase, fmt: (_, r) => (r.backtest.mase == null ? "—" : num(r.backtest.mase, 3)),
      headTitle: t("Erro absoluto médio fora da amostra ÷ erro do ingênuo (sazonal) na amostra de cada origem", "Out-of-sample MAE ÷ in-sample (seasonal) naive MAE at each origin") },
    { key: "rel", label: t("MAE ÷ ingênuo", "MAE ÷ naive"), num: true, raw: (r) => r.backtest.rel_mae,
      fmt: (_, r) => (r.backtest.rel_mae == null ? "—" : num(r.backtest.rel_mae, 3)), cls: (_, r) => (r.backtest.rel_mae == null ? "" : r.backtest.rel_mae < 1 ? "up" : r.backtest.rel_mae > 1 ? "down" : ""),
      headTitle: t("MAE do back-test ÷ MAE do ingênuo (sazonal) no mesmo back-test", "Back-test MAE ÷ the (seasonal) naive's MAE in the same back-test") },
    { key: "mae", label: "MAE", num: true, raw: (r) => r.backtest.mae, fmt: (_, r) => fmtV(r.backtest.mae) },
    { key: "rmse", label: "RMSE", num: true, raw: (r) => r.backtest.rmse, fmt: (_, r) => fmtV(r.backtest.rmse) },
    { key: "mape", label: "MAPE", num: true, raw: (r) => r.backtest.mape, fmt: (_, r) => (r.backtest.mape == null ? "—" : pct(r.backtest.mape, 1)),
      headTitle: t("Instável perto de zero (ex.: IPCA mensal)", "Unstable near zero (e.g. monthly IPCA)") },
    { key: "aicc", label: "AICc", num: true, fmt: (x) => (x == null ? "—" : num(x, 1)),
      headTitle: t("Comparável só dentro da mesma família e transformação (ARIMA é medido na série diferenciada)", "Comparable only within a family and transform (ARIMA is measured on the differenced series)") },
    { key: "sigma", label: "σ", num: true, fmt: fmtV, headTitle: t("Desvio dos resíduos de um passo (na escala do ajuste)", "One-step residual s.d. (fitting scale)") },
    { key: "lb", label: "Ljung–Box p", num: true, raw: (r) => r.ljung_box?.p, fmt: (_, r) => (r.ljung_box ? num(r.ljung_box.p, 3) : "—"),
      cls: (_, r) => (r.ljung_box && r.ljung_box.p < 0.05 ? "down" : "") },
    { key: "fend", label: `h=${d.h}`, num: true, raw: (r) => r.forecast[r.forecast.length - 1], fmt: (_, r) => fmtV(r.forecast[r.forecast.length - 1]) },
    { key: "params", label: t("Parâmetros", "Parameters"), fmt: (_, r) => (r.id === "ENS" ? (r.members ?? []).join(" + ") : paramText(r.params)) },
  ];
  const bt = d.backtest;
  const page2 = () => el("div", { class: "scr-page" },
    table(d.models, mCols, { sortable: true, rowClass: (r) => (r.id === sel.id ? "sel fc-row-sel" : ""), onRow: (r) => choose(r.id) }),
    el("div", { class: "scr-note" },
      t(`Back-test com origem móvel: ${bt.origins.length} origens (${bt.origin_dates.map(date).join(", ")}), horizonte ${bt.horizon}, passo ${bt.step}; modelos reestimados em cada origem; erros na escala original. ★ = menor MASE. Clique numa linha para ver o modelo.`,
        `Rolling-origin back-test: ${bt.origins.length} origins (${bt.origin_dates.map(date).join(", ")}), horizon ${bt.horizon}, step ${bt.step}; models refitted at each origin; errors on the original scale. ★ = lowest MASE. Click a row to show that model.`)));

  // ---- page 3: diagnostics
  const tst = d.tests;
  const tRow = (label: string, x: any) => el("tr", {}, el("td", {}, label),
    el("td", {}, x?.adf ? num(x.adf.stat, 2) : "—"), el("td", {}, x?.adf ? num(x.adf.p, 3) : "—"),
    el("td", {}, x?.kpss ? num(x.kpss.stat, 3) : "—"), el("td", {}, x?.kpss ? (x.kpss.p >= 0.1 ? "≥ 0,10" : x.kpss.p <= 0.01 ? "≤ 0,01" : num(x.kpss.p, 3)) : "—"));
  const lb = sel.ljung_box;
  const page3 = () => el("div", { class: "scr-page fc-diag" },
    box(boxHead(null, t(`Resíduos — ${modelName(sel)}`, `Residuals — ${modelName(sel)}`)),
      el("div", {}, acfSvg(sel.resid_acf, sel.resid_n)),
      el("div", { class: "scr-note" },
        lb ? t(`Ljung–Box: Q = ${num(lb.q, 2)}, ${lb.lags} defasagens, gl = ${lb.df}, p = ${num(lb.p, 3)} ${lb.p < 0.05 ? "(autocorrelação restante: o modelo não captura toda a dinâmica)" : "(sem autocorrelação significativa)"}. `,
               `Ljung–Box: Q = ${num(lb.q, 2)}, ${lb.lags} lags, df = ${lb.df}, p = ${num(lb.p, 3)} ${lb.p < 0.05 ? "(remaining autocorrelation: the model misses some dynamics)" : "(no significant autocorrelation)"}. `) : "",
        t(`Média ${fmtV(sel.resid_mean)}, desvio ${fmtV(sel.resid_sd)}, n = ${sel.resid_n}${d.log ? " (em log)" : ""}. Faixa: ±1,96/√n.`,
          `Mean ${fmtV(sel.resid_mean)}, s.d. ${fmtV(sel.resid_sd)}, n = ${sel.resid_n}${d.log ? " (in logs)" : ""}. Band: ±1.96/√n.`))),
    box(boxHead(null, t("Estacionariedade e sazonalidade", "Stationarity and seasonality")),
      el("table", { class: "scr-tbl" },
        el("thead", {}, el("tr", {}, el("th", {}, ""), el("th", {}, "ADF τ"), el("th", {}, "ADF p"), el("th", {}, "KPSS η"), el("th", {}, "KPSS p"))),
        el("tbody", {}, tRow(t("Nível", "Level"), tst.levels), tRow(t("1ª diferença", "1st difference"), tst.diff1))),
      el("div", { class: "scr-note" },
        t(`ADF: H0 = raiz unitária (rejeita se τ < −2,86 a 5%). KPSS: H0 = estacionária (rejeita se η > 0,463). Diferenças escolhidas para o ARIMA: d = ${tst.d}, D = ${tst.D}`,
          `ADF: H0 = unit root (rejected if τ < −2.86 at 5%). KPSS: H0 = stationary (rejected if η > 0.463). Differences chosen for ARIMA: d = ${tst.d}, D = ${tst.D}`),
        tst.seasonal_strength != null ? t(`; força sazonal F_s = ${num(tst.seasonal_strength, 2)} (D = 1 se > 0,64).`, `; seasonal strength F_s = ${num(tst.seasonal_strength, 2)} (D = 1 if > 0.64).`) : ".")),
    el("div", { class: "scr-note" }, t(
      "Previsões estatísticas a partir do passado da própria série: não incorporam notícias, política monetária nem choques. Em preços diários o ingênuo costuma ser imbatível; use as faixas como ordem de grandeza do risco, não como alvo.",
      "Statistical forecasts from the series' own past: no news, policy or shocks. On daily prices naive is usually unbeatable; read the bands as the size of the risk, not as a target.")));

  const tabs = pageTabs(v, [
    { label: t("Previsão", "Forecast"), build: page1 },
    { label: t("Modelos", "Models"), build: page2 },
    { label: t("Diagnóstico", "Diagnostics"), build: page3 },
  ], { strip, key: "fcst" });
  fill(v.body, tabs.el);

  // chart after the page is in the DOM (page 1 may not be the open tab: draw when first shown is handled by makeChart's autoSize)
  const chart = makeChart(v, chartBox);
  const fmt = { type: "custom" as const, formatter: (x: number) => fmtV(x), minMove: 0.0001 };
  const inked: [ReturnType<typeof chart.addSeries>, "accent" | "line" | "muted"][] = [];
  const add = (ink: "accent" | "line" | "muted", width: number, style = 0, lastValue = false) => {
    const s = chart.addSeries(LineSeries, { color: inks()[ink], lineWidth: width as any, lineStyle: style, priceLineVisible: false, lastValueVisible: lastValue, priceFormat: fmt });
    inked.push([s, ink]);
    return s;
  };
  const hist = d.dates.map((dt: string, i: number) => ({ time: dt as Time, value: d.values[i] }));
  add("line", 2).setData(hist);
  const lastPt = { time: d.dates[d.dates.length - 1] as Time, value: last };
  const fut = (arr: number[]) => [lastPt, ...d.future.map((dt: string, i: number) => ({ time: dt as Time, value: arr[i] }))].filter((x) => x.value != null);
  add("accent", 1, 2).setData(fut(sel.lo95));
  add("accent", 1, 2).setData(fut(sel.hi95));
  add("accent", 1, 0).setData(fut(sel.lo80));
  add("accent", 1, 0).setData(fut(sel.hi80));
  add("accent", 2, 0, true).setData(fut(sel.forecast));
  const fitted = sel.fitted.map((x: number | null, i: number) => (x == null ? null : { time: d.dates[i] as Time, value: x })).filter(Boolean);
  if (fitted.length) add("muted", 1, 1).setData(fitted.slice(-Math.min(fitted.length, 400)));
  chart.timeScale().fitContent();
  // The chart and its series were painted from the tokens of the theme in force: repaint them when it changes.
  const offTheme = onThemeChange(() => {
    const k = inks(), g = cssVar("--chart-grid"), b = cssVar("--border");
    chart.applyOptions({ layout: { background: { color: cssVar("--bg-panel") }, textColor: cssVar("--text-secondary") },
                         grid: { vertLines: { color: g }, horzLines: { color: g } },
                         rightPriceScale: { borderColor: b }, timeScale: { borderColor: b } });
    for (const [s, ink] of inked) s.applyOptions({ color: k[ink] });
  });
  v.onDispose(offTheme);

  v.setExport(() => ({ name: `FCST_${d.id.replace(/[^A-Za-z0-9]+/g, "_")}_${sel.id}`, header: ["date", "kind", "value", "lo80", "hi80", "lo95", "hi95"],
    rows: [...d.dates.map((dt: string, i: number) => [dt, "history", d.values[i], null, null, null, null]),
           ...fRows.map((r: any) => [r.date, sel.id, r.f, r.lo80, r.hi80, r.lo95, r.hi95])] }));
  v.status({ source: `${d.source ?? d.kind} · FCST (${t("modelos clássicos, stdlib", "classical models, stdlib")})`,
             base: t(`${d.n} obs. ${freq[0]} · back-test ${bt.origins.length}×${bt.horizon}`, `${d.n} ${freq[1]} obs. · back-test ${bt.origins.length}×${bt.horizon}`),
             badge: d.stale ? "stale" : "fresh", badgeText: t("calculado", "computed") });
}

/** Residual autocorrelation bars with the ±1.96/√n band. */
function acfSvg(r: number[], n: number): SVGSVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const W = 640, H = 170, L = 34, R = 8, T = 8, B = 20;
  const s = document.createElementNS(ns, "svg");
  s.setAttribute("viewBox", `0 0 ${W} ${H}`);
  s.setAttribute("class", "fc-svg");
  const add = (tag: string, attrs: Record<string, string | number>, text?: string) => {
    const e = document.createElementNS(ns, tag);
    for (const [k, val] of Object.entries(attrs)) e.setAttribute(k, String(val));
    if (text != null) e.textContent = text;
    s.append(e);
    return e;
  };
  const band = 1.96 / Math.sqrt(Math.max(1, n));
  const top = Math.max(0.3, band * 1.3, ...r.map((x) => Math.abs(x)));
  const Y = (x: number) => T + ((top - x) / (2 * top)) * (H - T - B);
  const bw = (W - L - R) / Math.max(1, r.length);
  for (const g of [-top, -top / 2, 0, top / 2, top]) {
    add("line", { x1: L, x2: W - R, y1: Y(g), y2: Y(g), class: g === 0 ? "fc-zero" : "fc-grid" });
    add("text", { x: L - 4, y: Y(g) + 3, "text-anchor": "end", class: "fc-ax" }, num(g, 2));
  }
  add("line", { x1: L, x2: W - R, y1: Y(band), y2: Y(band), class: "fc-band" });
  add("line", { x1: L, x2: W - R, y1: Y(-band), y2: Y(-band), class: "fc-band" });
  r.forEach((x, i) => {
    const x0 = L + i * bw + bw * 0.2;
    add("rect", { x: x0, y: Math.min(Y(x), Y(0)), width: bw * 0.6, height: Math.max(1, Math.abs(Y(x) - Y(0))), class: Math.abs(x) > band ? "fc-bar fc-out" : "fc-bar" })
      .append(Object.assign(document.createElementNS(ns, "title"), { textContent: `lag ${i + 1}: ${num(x, 3)}` }));
    if (r.length <= 24 || (i + 1) % 5 === 0) add("text", { x: x0 + bw * 0.3, y: H - 6, "text-anchor": "middle", class: "fc-ax" }, String(i + 1));
  });
  return s;
}
