// HSN / HSP / SGP: the spread variants of HS. HSN rebases both securities to 100 (from a chosen date), HSP draws the
// percentage spread and the log ratio, SGP the statistical pair spread (hedge ratio, bands, z, half-life,
// Engle–Granger). Data and formulas: worker hsx.py, /api/hsx/<a>/<b>.
import { LineSeries, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { cssVar } from "../design/theme";
import { date, num, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge } from "../ui";
import { makeChart } from "./charts";
import { tokenSeries } from "./seriespaint";
import "./hsx.css";

type Mode = "norm" | "pct" | "stat";
const PERIODS = ["1M", "3M", "6M", "YTD", "1Y", "2Y", "3Y", "5Y", "10Y", "MAX"];
const WINDOWS = [20, 60, 120, 250];
const DEFAULT_PERIOD: Record<Mode, string> = { norm: "1Y", pct: "1Y", stat: "2Y" };
const CODE: Record<Mode, string> = { norm: "HSN", pct: "HSP", stat: "SGP" };

interface Opts { a: string; b: string; period: string; window: number; hedge: "ols" | "tls"; start: string }

/** The words after the function: two securities (defaults PETR4 VALE3), a range, W<n>, TLS/OLS and START:<date>. */
export function hsxArgs(words: string[], mode: Mode): Opts {
  const out: Opts = { a: "", b: "", period: DEFAULT_PERIOD[mode], window: 60, hedge: "ols", start: "" };
  const names: string[] = [];
  for (const raw of words) {
    const x = raw.toUpperCase();
    const w = /^W(\d+)$/.exec(x);
    if (PERIODS.includes(x)) out.period = x;
    else if (w) out.window = Number(w[1]);
    else if (x === "TLS" || x === "OLS") out.hedge = x === "TLS" ? "tls" : "ols";
    else if (x.startsWith("START:")) out.start = x.slice(6);
    else if (/^[A-Z0-9^][A-Z0-9._^=\-]*$/.test(x) && !names.includes(x)) names.push(x);
  }
  out.a = names[0] ?? "PETR4";
  out.b = names[1] ?? (out.a === "VALE3" ? "PETR4" : "VALE3");
  return out;
}

function words(o: Opts, mode: Mode): string[] {
  return [o.a, o.b, ...(o.period !== DEFAULT_PERIOD[mode] ? [o.period] : []),
    ...(mode === "stat" && o.window !== 60 ? [`W${o.window}`] : []),
    ...(mode === "stat" && o.hedge === "tls" ? ["TLS"] : []), ...(o.start ? [`START:${o.start}`] : [])];
}

const nf = (x: number | null | undefined, d = 2) => (x == null || !Number.isFinite(x) ? "—" : num(x, d));
const unit = (x: number | null | undefined, u: string, d = 2) => (x == null ? "—" : `${nf(x, d)}${u}`);

function toolbar(v: View, mode: Mode, o: Opts) {
  const go = (patch: Partial<Opts>) => v.retail(words({ ...o, ...patch }, mode));
  const ticker = (value: string, label: string, set: (x: string) => Partial<Opts>) => el("input", {
    class: "field sm hsx-ticker", type: "text", value, "aria-label": label, spellcheck: "false",
    onchange: (e: Event) => { const x = (e.target as HTMLInputElement).value.trim().toUpperCase(); if (x) go(set(x)); },
  });
  v.tool.replaceChildren(
    ticker(o.a, t("Primeiro ativo", "First security"), (x) => ({ a: x })),
    el("button", { type: "button", class: "btn sm", title: t("Inverter os dois", "Swap the two"), "aria-label": t("Inverter os dois", "Swap the two"), onclick: () => go({ a: o.b, b: o.a }) }, "⇄"),
    ticker(o.b, t("Segundo ativo", "Second security"), (x) => ({ b: x })),
    ...PERIODS.map((p) => el("button", { type: "button", class: "chip", "aria-pressed": String(p === o.period && !o.start), onclick: () => go({ period: p, start: "" }) }, p)),
    el("label", {}, t("Início ", "Start "), el("input", { class: "field sm", type: "date", value: o.start,
      title: t("Data inicial (base 100 em HSN); vazio usa o período", "Start date (base 100 in HSN); empty uses the range"),
      onchange: (e: Event) => go({ start: (e.target as HTMLInputElement).value }) })),
    ...(mode === "stat" ? [
      el("label", {}, t("Janela ", "Window "), el("select", { class: "field sm", onchange: (e: Event) => go({ window: Number((e.target as HTMLSelectElement).value) }) },
        ...[...new Set([...WINDOWS, o.window])].sort((x, y) => x - y).map((w) => el("option", { value: w, selected: w === o.window }, String(w))))),
      el("span", { class: "seg", role: "group", "aria-label": t("Razão de hedge", "Hedge ratio") }, ...(["ols", "tls"] as const).map((h) =>
        el("button", { type: "button", class: h === o.hedge ? "on" : "", "aria-pressed": String(h === o.hedge), onclick: () => go({ hedge: h }) }, h.toUpperCase()))),
    ] : []),
  );
}

interface Line { pane: number; label: string; token: string; values: (number | null)[]; dashed?: boolean; legend?: boolean }

/** The lines of each screen; constant arrays are the reference levels. */
function linesOf(mode: Mode, d: any): Line[] {
  const flat = (x: number | null) => (d.dates as string[]).map(() => x);
  if (mode === "norm") return [
    { pane: 0, label: d.a, token: "--series-1", values: d.a_norm },
    { pane: 0, label: d.b, token: "--series-2", values: d.b_norm },
    { pane: 1, label: t("Spread (pontos)", "Spread (points)"), token: "--series-4", values: d.spread },
    { pane: 1, label: "0", token: "--text-muted", values: flat(0), dashed: true, legend: false },
  ];
  if (mode === "pct") return [
    { pane: 0, label: `${d.a} / ${d.b} − 1 (%)`, token: "--series-1", values: d.pct },
    { pane: 0, label: t("Média", "Mean"), token: "--warn", values: flat(d.stats.mean), dashed: true },
    { pane: 1, label: `ln(${d.a} / ${d.b})`, token: "--series-4", values: d.log_ratio },
    { pane: 1, label: t("Média", "Mean"), token: "--warn", values: flat(d.log_stats.mean), dashed: true, legend: false },
  ];
  const band = (k: number) => (d.mean as (number | null)[]).map((m, i) => (m == null || d.roll_sd[i] == null ? null : m + k * d.roll_sd[i]));
  return [
    { pane: 0, label: t("Spread (resíduo)", "Spread (residual)"), token: "--series-1", values: d.spread },
    { pane: 0, label: t("Média móvel", "Rolling mean"), token: "--text-muted", values: d.mean },
    { pane: 0, label: "±1σ", token: "--series-4", values: band(1), dashed: true },
    { pane: 0, label: "±1σ", token: "--series-4", values: band(-1), dashed: true, legend: false },
    { pane: 0, label: "±2σ", token: "--warn", values: band(2), dashed: true },
    { pane: 0, label: "±2σ", token: "--warn", values: band(-2), dashed: true, legend: false },
    { pane: 1, label: "z", token: "--series-2", values: d.z },
    ...[0, 1, -1, 2, -2].map((k) => ({ pane: 1, label: String(k), token: Math.abs(k) === 2 ? "--warn" : "--text-muted", values: flat(k), dashed: true, legend: false })),
    { pane: 2, label: t("Correlação móvel", "Rolling correlation"), token: "--series-3", values: d.roll_corr },
  ];
}

function statsOf(mode: Mode, d: any): [string, string][] {
  const s = d.stats;
  if (mode === "norm") return [
    [d.a, nf(d.a_norm[d.a_norm.length - 1])], [d.b, nf(d.b_norm[d.b_norm.length - 1])],
    ["Spread", nf(s.last)], [t("Média", "Mean"), nf(s.mean)], ["σ", nf(s.sd)], ["z", nf(s.z)],
    [t("Mín", "Min"), nf(s.min)], [t("Máx", "Max"), nf(s.max)],
  ];
  if (mode === "pct") return [
    [t("Spread %", "Spread %"), unit(s.last, "%")], [t("Média", "Mean"), unit(s.mean, "%")], ["σ", unit(s.sd, " pp")], ["z", nf(s.z)],
    [t("Percentil", "Percentile"), nf(s.pctile, 0)], [t("Mín", "Min"), unit(s.min, "%")], [t("Máx", "Max"), unit(s.max, "%")],
    ["ln(A/B)", nf(d.log_stats.last, 4)],
  ];
  const c = d.adf?.crit;
  return [
    [`β ${d.method.toUpperCase()}`, nf(d.beta, 4)], ["α", nf(d.alpha, 4)], ["R²", nf(d.r2, 3)],
    [t(`z (janela ${d.window})`, `z (window ${d.window})`), nf(d.z_now)], [t("z (período)", "z (range)"), nf(d.z_full)],
    [t("Meia-vida", "Half-life"), d.half_life == null ? "—" : `${nf(d.half_life, 1)} ${t("pregões", "sessions")}`],
    ["ADF Engle–Granger", nf(d.adf?.stat)], [t("Críticos 1/5/10%", "Critical 1/5/10%"), c ? `${nf(c["1%"])} / ${nf(c["5%"])} / ${nf(c["10%"])}` : "—"],
    ["p", nf(d.adf?.pvalue, 3)], [t("Correlação", "Correlation"), nf(d.corr)],
  ];
}

function draw(v: View, mode: Mode, d: any) {
  const lines = linesOf(mode, d);
  const seen = new Set<string>();
  const legend = lines.filter((l) => l.legend !== false && !seen.has(`${l.pane}:${l.label}`) && seen.add(`${l.pane}:${l.label}`));
  const chartEl = el("div", { class: "hsx-chart" });
  const note = t(`${d.n} pregões em comum (${date(d.dates[0])} – ${date(d.dates[d.n - 1])}); ${d.dropped.total} datas de um só ativo descartadas. Fechamentos ajustados por proventos.`,
    `${d.n} common sessions (${date(d.dates[0])} – ${date(d.dates[d.n - 1])}); ${d.dropped.total} dates present in only one series dropped. Dividend-adjusted closes.`)
    + (mode === "stat" ? t(" β e α usam o período inteiro (dentro da amostra); o ADF é sempre sobre o resíduo OLS.",
      " β and α use the whole range (in sample); the ADF is always on the OLS residual.") : "");
  fill(v.body, el("div", { class: "hsx" },
    el("div", { class: "scr-strip hsx-strip" }, ...statsOf(mode, d).map(([k, val]) =>
      el("span", { class: "scr-si" }, el("span", { class: "scr-k" }, k), el("span", { class: "scr-v" }, val)))),
    el("div", { class: "hsx-legend" }, ...legend.map((l) => {
      const s = el("span", {}, l.label);
      s.style.setProperty("--hsx-key", `var(${l.token})`);
      return s;
    })),
    chartEl,
    el("div", { class: "hsx-note" }, note)));

  const chart = makeChart(v, chartEl);
  for (const l of lines) {
    const s = tokenSeries(v, chart.addSeries(LineSeries, {
      color: cssVar(l.token), lineWidth: l.pane === 0 && !l.dashed ? 2 : 1, lineStyle: l.dashed ? 2 : 0,
      priceLineVisible: false, lastValueVisible: l.legend !== false, crosshairMarkerVisible: l.legend !== false,
      ...(mode === "stat" && l.pane === 0 ? { priceFormat: { type: "price", precision: 4, minMove: 0.0001 } } : {}),
    }, l.pane), l.token);
    s.setData((d.dates as string[]).map((time, i) => (l.values[i] == null ? { time: time as Time } : { time: time as Time, value: l.values[i] as number })));
  }
  if (mode === "stat") chart.applyOptions({ localization: { priceFormatter: (x: number) => num(x, Math.abs(x) < 1 ? 4 : 2) } });
  chart.panes().forEach((p, i) => p.setStretchFactor(i === 0 ? 3 : i === 1 ? 2 : 1));
  chart.timeScale().fitContent();

  v.setExport(() => {
    const cols = lines.filter((l) => l.legend !== false && !(mode === "pct" && l.token === "--warn"));
    const extra = mode === "stat" ? [["+1σ", lines[2]], ["−1σ", lines[3]], ["+2σ", lines[4]], ["−2σ", lines[5]]] as const : [];
    const all = [...cols.filter((l) => !l.label.startsWith("±")).map((l) => [l.label, l] as const), ...extra];
    return {
      name: `${CODE[mode].toLowerCase()}_${d.a}_${d.b}`,
      header: [t("Data", "Date"), d.a, d.b, ...all.map(([h]) => h)],
      rows: (d.dates as string[]).map((day, i) => [day, d.a_close[i], d.b_close[i], ...all.map(([, l]) => l.values[i])]),
    };
  });
}

function screen(mode: Mode) {
  const seqs = new WeakMap<View, number>();
  return async (v: View) => {
    const o = hsxArgs([...(v.ctx.security ? [v.ctx.security] : []), ...v.ctx.tails], mode);
    toolbar(v, mode, o);
    const seq = (seqs.get(v) ?? 0) + 1;
    seqs.set(v, seq);
    v.subtitle(`${o.a} × ${o.b}`);
    loading(v, `${o.a}, ${o.b}`);
    try {
      const d = await api<any>(`/api/hsx/${encodeURIComponent(o.a)}/${encodeURIComponent(o.b)}?${qs({
        mode, period: o.period, window: mode === "stat" ? o.window : undefined,
        hedge: mode === "stat" ? o.hedge : undefined, start: o.start || undefined,
      })}`, { signal: v.signal });
      if (seqs.get(v) !== seq || v.signal.aborted) return;
      draw(v, mode, d);
      const source = [...new Set((d.sources as string[]).filter(Boolean))].join(" + ");
      v.status({ source, base: t("fechamento ajustado", "adjusted close"), ingested: d.computed_at, ...sourceBadge(source, d.computed_at, 1440) });
    } catch (e) {
      if (seqs.get(v) === seq) showError(v, e);
    }
  };
}

register({
  name: "HSN",
  title: ["Spread normalizado (base 100)", "Normalised spread (base 100)"],
  needsSecurity: false,
  tails: ["1M", "3M", "6M", "YTD", "1Y", "2Y", "3Y", "5Y", "10Y", "MAX", "PETR4", "VALE3", "SPY.US", "IBOV.IDX"],
  usage: "HSN <TICKER1> <TICKER2> [período] [START:AAAA-MM-DD]",
  examples: ["HSN PETR4 VALE3", "HSN AAPL.US MSFT.US 5Y"],
  help: [
    "Compara dois ativos rebaseados em 100 no início do período (ou na data de START:) e mostra o spread das séries rebaseadas, em pontos (A − B), com média, σ e z do período. Usa fechamentos ajustados nas datas em comum e diz quantas foram descartadas.",
    "Compares two securities rebased to 100 at the start of the range (or at the START: date) and shows the spread of the rebased series in points (A − B), with the range mean, σ and z. Uses adjusted closes on common dates and says how many were dropped.",
  ],
  render: screen("norm"),
});

register({
  name: "HSP",
  title: ["Spread percentual e razão log", "Percentage spread and log ratio"],
  needsSecurity: false,
  tails: ["1M", "3M", "6M", "YTD", "1Y", "2Y", "3Y", "5Y", "10Y", "MAX", "PETR4", "PETR3", "VALE3"],
  usage: "HSP <TICKER1> <TICKER2> [período]",
  examples: ["HSP PETR4 PETR3", "HSP GOOGL.US GOOG.US 3Y"],
  help: [
    "Spread percentual (A/B − 1) e razão logarítmica ln(A/B) entre os preços ajustados de dois ativos, com a média do período, σ, z e percentil. Faz mais sentido entre preços na mesma moeda e escala (ex.: duas classes da mesma empresa).",
    "Percentage spread (A/B − 1) and log ratio ln(A/B) of the adjusted prices of two securities, with the range mean, σ, z and percentile. Most meaningful between prices in the same currency and scale (e.g. two share classes of one company).",
  ],
  render: screen("pct"),
});

register({
  name: "SGP",
  title: ["Spread estatístico (par)", "Statistical pair spread"],
  needsSecurity: false,
  tails: ["6M", "1Y", "2Y", "3Y", "5Y", "10Y", "MAX", "W20", "W60", "W120", "W250", "OLS", "TLS", "PETR4", "PETR3", "VALE3"],
  usage: "SGP <TICKER1> <TICKER2> [período] [W60] [TLS]",
  examples: ["SGP PETR4 PETR3", "SGP ITUB4 BBDC4 3Y W120", "SGP KO.US PEP.US TLS"],
  help: [
    "Spread estatístico para pares: razão de hedge por OLS (ou mínimos quadrados totais, TLS) dos preços em log, resíduo com média móvel e bandas ±1σ/±2σ na janela escolhida (W60), z-score, meia-vida por AR(1) (−ln 2 / ln(1 + b); vazio quando não reverte), ADF de Engle–Granger no resíduo OLS com valores críticos de MacKinnon e correlação dos retornos, total e móvel. β é estimado no período inteiro (dentro da amostra). Para back-test fora da amostra use PAIR.",
    "Statistical spread for pairs: hedge ratio by OLS (or total least squares, TLS) of log prices, the residual with rolling mean and ±1σ/±2σ bands over the chosen window (W60), z-score, AR(1) half-life (−ln 2 / ln(1 + b); blank when not mean-reverting), Engle–Granger ADF on the OLS residual with MacKinnon critical values, and return correlation, full and rolling. β is estimated on the whole range (in sample). For an out-of-sample back-test use PAIR.",
  ],
  render: screen("stat"),
});
