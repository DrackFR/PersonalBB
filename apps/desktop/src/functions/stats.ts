// HP (historical price table), BETA (regression vs benchmark), CORR (correlation matrix).
import { api, qs } from "../api";
import type { PricesV1 } from "../contracts.gen";
import { register, withMarket } from "../command";
import { big, date, num, pct, signClass, t } from "../format";
import { secLabel } from "../panels";
import { load } from "../state";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { LineSeries, type Time } from "lightweight-charts";
import { PERIODS, cssVar, cutoff, lightInk, makeChart, resample } from "./charts";

const pctSigned = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const chipRow = (v: View, options: [string, string][], current: string, group: string[]) =>
  options.map(([tail, label]) => el("button", { class: `chip ${tail === current ? "on" : ""}`,
    onclick: () => v.retail([...v.ctx.tails.filter((x) => !group.includes(x)), tail]) }, label));

// ------------------------------------------------------------------ HP
const HP_FREQ: [string, string][] = [["DAILY", "D"], ["WEEKLY", "W"], ["MONTHLY", "M"]];

register({
  name: "HP",
  title: ["Histórico de preços", "Historical prices"],
  needsSecurity: true,
  tails: [...PERIODS, ...HP_FREQ.map((f) => f[0])],
  usage: "<TICKER> HP [1M…MAX] [DAILY|WEEKLY|MONTHLY]",
  help: [
    "Tabela de preços: abertura, máxima, mínima, fechamento, variação, volume, fechamento ajustado por proventos e fonte de cada barra; diária, semanal ou mensal. Resumo do período no topo. Exportável (Ctrl+Shift+E).",
    "Price table: open, high, low, close, change, volume, dividend-adjusted close and source of each bar; daily, weekly or monthly. Period summary on top. Exportable (Ctrl+Shift+E).",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const period = tails.find((x) => PERIODS.includes(x)) ?? "3M";
    const freq = tails.find((x) => HP_FREQ.some((f) => f[0] === x)) ?? "DAILY";
    v.tool.replaceChildren(...chipRow(v, PERIODS.map((p) => [p, p]), period, PERIODS), el("span", { style: { width: "6px" } }),
      ...chipRow(v, HP_FREQ, freq, HP_FREQ.map((f) => f[0])));
    loading(v, "brapi / COTAHIST");
    try {
      const d = await api<PricesV1>(`/api/prices/${v.ctx.security}`, { signal: v.signal });
      const daily = d.bars.filter((b: any) => b.date >= cutoff(period) && b.close != null);
      const bars = freq === "DAILY" ? daily : resample(daily, freq as "WEEKLY" | "MONTHLY");
      if (!bars.length) return emptyState(v, "Sem preços no período", "No prices in this period", ["IMPORT"]);
      const rows = bars.map((b: any, i: number) => ({ ...b, chg: i ? b.close / bars[i - 1].close - 1 : null })).reverse();
      const first = bars[0], last = bars[bars.length - 1];
      const vols = bars.map((b: any) => b.volume).filter((x: any) => x != null);
      const cols: Col<any>[] = [
        { key: "date", label: t("Data", "Date"), fmt: date },
        { key: "open", label: t("Abertura", "Open"), num: true, fmt: (x) => num(x) },
        { key: "high", label: t("Máxima", "High"), num: true, fmt: (x) => num(x) },
        { key: "low", label: t("Mínima", "Low"), num: true, fmt: (x) => num(x) },
        { key: "close", label: t("Fechamento", "Close"), num: true, fmt: (x) => num(x) },
        { key: "chg", label: "Var %", num: true, fmt: (x) => pctSigned(x), heat: true },
        { key: "volume", label: "Volume", num: true, fmt: (x) => (x == null ? "—" : num(x, 0)) },
        { key: "adj_close", label: t("Ajustado", "Adjusted"), num: true, fmt: (x) => num(x) },
        { key: "source", label: t("Fonte", "Source"), cls: () => "muted" },
      ];
      fill(v.body,
        el("div", { class: "chips", style: { padding: "4px 6px" } },
          el("span", { class: `covchip ${signClass(last.close - first.close)}` }, `${t("Retorno", "Return")} ${pctSigned(last.close / first.close - 1)}`),
          el("span", { class: "covchip" }, `${t("Máx", "High")} ${num(Math.max(...bars.map((b: any) => b.high ?? b.close)))}`),
          el("span", { class: "covchip" }, `${t("Mín", "Low")} ${num(Math.min(...bars.map((b: any) => b.low ?? b.close)))}`),
          vols.length ? el("span", { class: "covchip" }, `${t("Vol. médio", "Avg vol")} ${big(vols.reduce((a: number, x: number) => a + x, 0) / vols.length)}`) : null,
          el("span", { class: "covchip" }, `${bars.length} ${t("barras", "bars")}`)),
        table(rows, cols, { sortable: true }));
      v.setExport(() => tableExport(`${v.ctx.security}_HP_${period}`, rows, cols), { manifests: [d.manifest] });
      v.status({ source: d.sources.join(" + "), event: last.date, ingested: d.ingested_at, base: `${d.security?.currency ?? "BRL"} · ${freq}`,
                 badge: "fresh", badgeText: t("histórico", "history") });
    } catch (e) {
      showError(v, e);
    }
  },
});

// ------------------------------------------------------------------ BETA
const B_PERIODS = ["6M", "1Y", "2Y", "3Y", "5Y"];
const B_FREQ: [string, string][] = [["D", t("Diário", "Daily")], ["W", t("Semanal", "Weekly")], ["M", t("Mensal", "Monthly")]];

function scatter(points: { x: number; y: number }[], alpha: number | null, beta: number | null, w = 360, h = 300,
                 labels: [string, string] = ["benchmark →", "↑ ativo"]): SVGSVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("width", String(w));
  svg.setAttribute("height", String(h));
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
  const xs = points.map((p) => p.x), ys = points.map((p) => p.y);
  const lim = (a: number[]) => Math.max(Math.abs(Math.min(...a)), Math.abs(Math.max(...a)), 1e-6) * 1.08;
  const lx = lim(xs), ly = lim(ys);
  const pad = 28;
  const X = (x: number) => pad + ((x + lx) / (2 * lx)) * (w - pad - 8);
  const Y = (y: number) => 8 + ((ly - y) / (2 * ly)) * (h - pad - 8);
  const add = (tag: string, attrs: Record<string, string | number>, text?: string) => {
    const e = document.createElementNS(ns, tag);
    for (const [k, val] of Object.entries(attrs)) e.setAttribute(k, String(val));
    if (text) e.textContent = text;
    svg.append(e);
  };
  add("rect", { x: 0, y: 0, width: w, height: h, fill: "#000" });
  add("line", { x1: X(-lx), y1: Y(0), x2: X(lx), y2: Y(0), stroke: "#333" });
  add("line", { x1: X(0), y1: Y(-ly), x2: X(0), y2: Y(ly), stroke: "#333" });
  for (const p of points) add("circle", { cx: X(p.x), cy: Y(p.y), r: 2.2, fill: "#ffa028", "fill-opacity": 0.75 });
  if (alpha != null && beta != null)
    add("line", { x1: X(-lx), y1: Y(alpha - beta * lx), x2: X(lx), y2: Y(alpha + beta * lx), stroke: lightInk("#fff"), "stroke-width": 1.5 });
  add("text", { x: w - 8, y: Y(0) - 4, fill: "#8c8c8c", "font-size": 10, "text-anchor": "end" }, labels[0]);
  add("text", { x: X(0) + 4, y: 18, fill: "#8c8c8c", "font-size": 10 }, labels[1]);
  return svg;
}

register({
  name: "BETA",
  title: ["Beta histórico", "Historical beta"],
  needsSecurity: true,
  tails: [...B_PERIODS, "D", "W", "M", "VS"],
  usage: "<TICKER> BETA [6M|1Y|2Y|3Y|5Y] [D|W|M] [VS <BENCHMARK>]",
  help: [
    "Regressão dos retornos do ativo contra um benchmark (padrão: Ibovespa para B3, SPY para EUA, BTC para cripto): beta bruto e ajustado (Blume: 0,67β + 0,33), alfa anualizado, R², correlação, erro-padrão do beta, volatilidades e o gráfico de dispersão com a reta. Retornos simples sobre fechamentos ajustados, só datas em que os dois negociaram.",
    "Regression of the security's returns on a benchmark (default: Ibovespa for B3, SPY for US, BTC for crypto): raw and adjusted beta (Blume: 0.67β + 0.33), annualised alpha, R², correlation, standard error of beta, volatilities and the scatter plot with the fitted line. Simple returns on adjusted closes, common trading dates only.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const period = tails.find((x) => B_PERIODS.includes(x)) ?? "2Y";
    const freq = tails.find((x) => ["D", "W", "M"].includes(x)) ?? "W";
    const vsAt = tails.indexOf("VS");
    const bench = vsAt >= 0 ? tails[vsAt + 1] : undefined;
    const benchInput = el("input", { placeholder: t("benchmark (padrão)", "benchmark (default)"), value: bench ?? "", style: { width: "120px", textTransform: "uppercase" },
                                     title: t("Ex.: ^BVSP, IVVB11, SPY US, BTC CRYPTO", "E.g. ^BVSP, IVVB11, SPY US, BTC CRYPTO") }) as HTMLInputElement;
    benchInput.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      const base = vsAt >= 0 ? [...tails.slice(0, vsAt), ...tails.slice(vsAt + 2)] : tails;
      const parts = benchInput.value.trim().toUpperCase().split(/\s+/);
      v.retail(parts[0] ? [...base, "VS", withMarket(parts[0], parts[1])[0]] : base);
    });
    v.tool.replaceChildren(...chipRow(v, B_PERIODS.map((p) => [p, p]), period, B_PERIODS), el("span", { style: { width: "6px" } }),
      ...chipRow(v, B_FREQ, freq, ["D", "W", "M"]), el("span", { style: { width: "6px" } }), benchInput);
    loading(v, t("preços do ativo e do benchmark", "security and benchmark prices"));
    try {
      const d = await api(`/api/beta/${v.ctx.security}?${qs({ period, freq, bench })}`, { signal: v.signal });
      const kv = (k: string, val: string, cls = "") => [el("dt", {}, k), el("dd", { class: cls }, val)];
      fill(v.body,
        el("div", { class: "sect" }, `${secLabel(v.ctx.security!)} vs ${d.bench_label} · ${period} · ${B_FREQ.find((f) => f[0] === freq)![1]}`),
        el("div", { style: { display: "flex", gap: "16px", padding: "8px", flexWrap: "wrap", alignItems: "flex-start" } },
          scatter(d.points, d.alpha, d.beta_raw),
          el("dl", { class: "kv", style: { fontSize: "14px" } },
            ...kv(t("Beta bruto", "Raw beta"), num(d.beta_raw, 3)),
            ...kv(t("Beta ajustado", "Adjusted beta"), num(d.beta_adj, 3)),
            ...kv(t("Alfa (anual.)", "Alpha (ann.)"), pctSigned(d.alpha_ann), signClass(d.alpha_ann)),
            ...kv("R²", num(d.r2, 3)),
            ...kv(t("Correlação", "Correlation"), num(d.corr, 3)),
            ...kv(t("Erro-padrão β", "Std error β"), num(d.se_beta, 3)),
            ...kv(t("Vol. anual ativo", "Security vol (ann.)"), pct(d.vol_sec, 1)),
            ...kv(t("Vol. anual bench.", "Benchmark vol (ann.)"), pct(d.vol_bench, 1)),
            ...kv(t("Observações", "Observations"), String(d.n)))));
      v.setExport(() => ({ name: `${v.ctx.security}_beta`, header: ["date", "bench_return", "security_return"], rows: d.points.map((p: any) => [p.date, p.x, p.y]) }));
      v.status({ source: d.sources.join(" · "), base: t("retornos simples, fechamento ajustado", "simple returns, adjusted closes"), badge: "fresh", badgeText: t("calculado", "computed") });
    } catch (e) {
      showError(v, e);
    }
  },
});

// ------------------------------------------------------------------ CORR (pair view: exactly two securities)
const P_PERIODS = [...B_PERIODS, "10Y"];
const P_WINDOWS: Record<string, number[]> = { D: [21, 63, 126, 252], W: [13, 26, 52], M: [6, 12, 24] };
const P_UNIT: Record<string, string> = { D: "d", W: "s", M: "m" };
const WIN = /^R(\d+)$/;
// Yellow-key style qualifiers for the macro ids, in case the shared parser has not folded them: "BRENT CMDTY" -> BRENT.CMD
const PAIR_Q: Record<string, string> = { INDEX: "IDX", IDX: "IDX", CMDTY: "CMD", COMDTY: "CMD", CMD: "CMD", CURNCY: "FX", FX: "FX" };
const COL_A = "#ffa028", COL_B = "#6fb7ff", COL_REL = "#9a9a9a";
const r2 = (x: number | null | undefined, d = 2) => (x == null ? "—" : num(x, d));
const cssVarOr = (name: string, fallback: string) => cssVar(name) || fallback;

async function renderPair(v: View, a: string, b: string) {
  const tails = v.ctx.tails;
  const period = tails.find((x) => P_PERIODS.includes(x)) ?? "2Y";
  const freq = tails.find((x) => ["D", "W", "M"].includes(x)) ?? "D";
  const winTok = tails.find((x) => WIN.test(x));
  const isOpt = (x: string) => P_PERIODS.includes(x) || ["D", "W", "M"].includes(x) || WIN.test(x) || x === "MATRIX";
  const input = el("input", { class: "wide", value: `${a} ${b}`, title: t("Dois ativos = par; três ou mais = matriz", "Two securities = pair; three or more = matrix") }) as HTMLInputElement;
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") v.retail([...input.value.trim().toUpperCase().split(/\s+/).filter(Boolean), ...tails.filter(isOpt)]);
  });
  const toolbar = (f: string, w?: number) => v.tool.replaceChildren(
    ...chipRow(v, P_PERIODS.map((p) => [p, p]), period, P_PERIODS), el("span", { style: { width: "6px" } }),
    ...B_FREQ.map(([k, label]) => el("button", { class: `chip ${k === f ? "on" : ""}`,
      onclick: () => v.retail([...tails.filter((x) => !["D", "W", "M"].includes(x) && !WIN.test(x)), k]) }, label)),
    el("span", { style: { width: "6px" } }),
    ...P_WINDOWS[f].map((n) => el("button", { class: `chip ${n === w ? "on" : ""}`, title: t(`Janela móvel de ${n} períodos`, `Rolling window of ${n} periods`),
      onclick: () => v.retail([...tails.filter((x) => !WIN.test(x)), `R${n}`]) }, `${n}${P_UNIT[f]}`)),
    input);
  toolbar(freq, winTok ? Number(WIN.exec(winTok)![1]) : P_WINDOWS[freq][1]);  // [1] = worker default (63d / 26s / 12m)
  loading(v, t(`preços de ${a} e ${b}`, `${a} and ${b} prices`));
  try {
    const d = await api(`/api/corr/pair?${qs({ a, b, period, freq, window: winTok ? WIN.exec(winTok)![1] : undefined })}`, { signal: v.signal });
    toolbar(d.freq, d.window);
    const A = d.a.id, B = d.b.id;
    const fLabel = B_FREQ.find((f) => f[0] === d.freq)![1];
    const chip = (text: string, title?: string, cls = "") => el("span", { class: `covchip ${cls}`, title: title ?? "" }, text);
    const ci = d.ci95 ? `[${num(d.ci95[0], 2)} ; ${num(d.ci95[1], 2)}]` : "—";
    const head = el("div", { class: "chips", style: { padding: "4px 6px" } },
      chip(`ρ ${t("retornos", "returns")} ${r2(d.corr)}`, t("Correlação de Pearson dos retornos logarítmicos", "Pearson correlation of log returns"), d.corr == null ? "muted" : signClass(d.corr)),
      chip(`IC 95% ${ci}`, t("Intervalo de confiança de 95% (transformação z de Fisher)", "95% confidence interval (Fisher z)")),
      chip(`β ${r2(d.beta)}${d.t_beta != null ? ` (t ${num(d.t_beta, 1)})` : ""}`, t(`Beta de ${A} sobre ${B} (MQO), estatística t`, `Beta of ${A} on ${B} (OLS), t-stat`)),
      chip(`α ${t("a.a.", "p.a.")} ${pctSigned(d.alpha_ann)}`, t("Alfa anualizado da regressão", "Annualised regression alpha"), signClass(d.alpha_ann)),
      chip(`R² ${r2(d.r2)}`),
      chip(`n ${d.n}`, `${date(d.start)} → ${date(d.end)}`),
      chip(`⚠ ρ ${t("níveis", "levels")} ${r2(d.level_corr)}`, d.level_warning, "muted"),
      chip(`${A} ${pctSigned(d.ret_a)}`, t("Retorno no período", "Return over the period"), signClass(d.ret_a)),
      chip(`${B} ${pctSigned(d.ret_b)}`, t("Retorno no período", "Return over the period"), signClass(d.ret_b)),
      chip(`${t("Relativo", "Relative")} ${pctSigned(d.rel)}`, t(`(1 + ${A}) ÷ (1 + ${B}) − 1`, `(1 + ${A}) ÷ (1 + ${B}) − 1`), signClass(d.rel)),
      chip(`vol ${pct(d.vol_a, 1)} / ${pct(d.vol_b, 1)}`, t("Volatilidade anualizada dos retornos (A / B)", "Annualised volatility of returns (A / B)")));
    const showRel = d.rate_like.some(Boolean);
    const sw = (c: string, txt: string, dash = false) => el("span", { style: { marginRight: "10px" } },
      el("span", { style: { color: c } }, dash ? "┄ " : "━ "), txt);
    const cBox = el("div", { class: "chart-box" });
    const curves = el("div", { style: { position: "relative", height: "260px" } }, el("div", { class: "chart-wrap" },
      el("div", { class: "chart-legend" }, sw(COL_A, A), sw(COL_B, B), showRel ? sw(COL_REL, `${A} ÷ ${B}`, true) : null,
        `${t("base 100 em", "base 100 on")} ${date(d.start)}`), cBox));
    const rBox = el("div", { class: "chart-box" });
    const rolling = d.rolling.length
      ? el("div", { style: { position: "relative", height: "220px" } }, el("div", { class: "chart-wrap" },
          el("div", { class: "chart-legend" }, sw(cssVarOr("--accent", COL_B), `ρ ${t("móvel", "rolling")} ${d.window}${P_UNIT[d.freq]}`)), rBox))
      : el("div", { class: "note" }, t("Sem correlação móvel (ver notas).", "No rolling correlation (see notes)."));
    const sc = d.scatter.length
      ? scatter(d.scatter, d.alpha, d.beta, 320, 220, [`${B} →`, `↑ ${A}`])
      : el("div", { class: "note", style: { width: "300px" } }, t("Sem dispersão: retornos sem variação significativa.", "No scatter: returns barely vary."));
    fill(v.body,
      el("div", { class: "sect" }, `${A} × ${B} · ${period} · ${fLabel} · ${t("retornos log", "log returns")} · ${date(d.start)} → ${date(d.end)}`),
      head, curves,
      el("div", { style: { display: "flex", gap: "8px", flexWrap: "wrap", alignItems: "flex-start" } },
        el("div", { style: { flex: "1 1 320px", minWidth: "260px" } },
          el("div", { class: "sect" }, `${t("Correlação móvel", "Rolling correlation")} (${d.window} ${t("períodos", "periods")})`), rolling),
        el("div", { style: { flex: "0 0 auto" } },
          el("div", { class: "sect" }, `${t("Dispersão dos retornos", "Return scatter")} · ${B} (x) × ${A} (y)`), sc)),
      d.notes.length ? el("div", { class: "note" }, d.notes.join(" · ")) : null,
      el("div", { class: "note" }, `${A}: ${d.a.source} · ${B}: ${d.b.source}`));

    const pxFmt = { type: "custom" as const, formatter: (x: number) => num(x, 1), minMove: 0.01 };
    const ch = makeChart(v, cBox);
    const line = (c: string, key: string, extra = {}) => ch.addSeries(LineSeries, { color: c, lineWidth: 1, priceLineVisible: false, priceFormat: pxFmt, ...extra })
      .setData(d.curves.map((p: any) => ({ time: p.date as Time, value: p[key] })));
    if (showRel) line(COL_REL, "rel", { lineStyle: 2, lastValueVisible: false });
    line(COL_B, "b");
    line(COL_A, "a", { lineWidth: 2 });
    ch.timeScale().fitContent();
    if (d.rolling.length) {
      const rc = makeChart(v, rBox);
      const s = rc.addSeries(LineSeries, { color: cssVarOr("--accent", COL_B), lineWidth: 1, priceLineVisible: false,
        priceFormat: { type: "custom", formatter: (x: number) => num(x, 2), minMove: 0.01 },
        autoscaleInfoProvider: () => ({ priceRange: { minValue: -1, maxValue: 1 } }) });
      s.setData(d.rolling.map((p: any) => (p.corr == null ? { time: p.date as Time } : { time: p.date as Time, value: p.corr })));
      s.createPriceLine({ price: 0, color: "#666", lineWidth: 1, lineStyle: 0, axisLabelVisible: false });
      if (d.corr != null) s.createPriceLine({ price: d.corr, color: COL_A, lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: "ρ" });
      rc.timeScale().fitContent();
    }
    v.subtitle(`${d.a.name ?? A} × ${d.b.name ?? B}`);
    const roll = new Map(d.rolling.map((p: any) => [p.date, p.corr]));
    const ret = new Map(d.scatter.map((p: any) => [p.date, p]));
    v.setExport(() => ({ name: `corr_${A}_${B}_${period}`, header: ["date", `${A}_base100`, `${B}_base100`, `${A}_logret`, `${B}_logret`, "rolling_corr"],
      rows: d.curves.map((p: any) => [p.date, p.a, p.b, (ret.get(p.date) as any)?.y ?? null, (ret.get(p.date) as any)?.x ?? null, roll.get(p.date) ?? null]) }));
    v.status({ source: d.sources.join(" · "), base: `${t("retornos log", "log returns")} · ${period} · ${d.freq}${d.freq_forced ? "*" : ""}`,
               badge: "fresh", badgeText: t("calculado", "computed") });
  } catch (e) {
    showError(v, e);
  }
}

register({
  name: "CORR",
  title: ["Correlação", "Correlation"],
  tails: [...P_PERIODS, "D", "W", "M", "MATRIX", ...Object.values(P_WINDOWS).flat().map((n) => `R${n}`)],
  usage: "<A> CORR <B> | CORR <A> <B> [6M…10Y] [D|W|M] [R<janela>]   ·   CORR [TICKER …] [6M…5Y] [D|W|M] [MATRIX]   (sem tickers: monitor W + Ibovespa)",
  help: [
    "Dois ativos (PETR4 CORR BRENT, CORR PETR4 IBOV): curvas rebaseadas a 100, correlação dos retornos logarítmicos com IC 95% (Fisher), beta de A sobre B com alfa, R² e estatística t, correlação móvel (janela R21/R63/R126/R252 no diário) e dispersão dos retornos com a reta. A correlação de níveis aparece com aviso: séries com tendência correlacionam por construção. Contra CDI/Selic (taxa quase constante) não há ρ/β com significado: mostra as curvas e o retorno relativo. Séries mensais (IPCA) forçam frequência mensal. Só datas em que os dois têm preço. Três ou mais ativos (ou MATRIX): matriz colorida (verde = positiva, vermelho = negativa), até 20; sem tickers, lista do monitor W + Ibovespa. Aceita 'AAPL US', 'BTC CRYPTO', '^BVSP', CDI, BRENT, USDBRL.",
    "Two securities (PETR4 CORR BRENT, CORR PETR4 IBOV): curves rebased to 100, correlation of log returns with a 95% CI (Fisher), beta of A on B with alpha, R² and t-stat, rolling correlation (R21/R63/R126/R252 window on daily) and the return scatter with the fitted line. The correlation of levels is shown with a warning: trending series correlate by construction. Against CDI/Selic (a nearly constant rate) ρ/β are meaningless: it shows the curves and the relative return. Monthly series (IPCA) force monthly frequency. Common dates only. Three or more securities (or MATRIX): heat-cell matrix (green = positive, red = negative), up to 20; without tickers, the W monitor list plus the Ibovespa. Accepts 'AAPL US', 'BTC CRYPTO', '^BVSP', CDI, BRENT, USDBRL.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const raw = tails.filter((x) => !P_PERIODS.includes(x) && !["D", "W", "M", "MATRIX"].includes(x) && !WIN.test(x));
    const list: string[] = [];
    for (let i = 0; i < raw.length; i++) {
      let [id, used] = withMarket(raw[i], raw[i + 1]);
      if (!used && raw[i + 1] && PAIR_Q[raw[i + 1]] && !id.includes(".")) [id, used] = [`${id}.${PAIR_Q[raw[i + 1]]}`, 1];
      list.push(id);
      i += used;
    }
    if (list.length === 2 && !tails.includes("MATRIX")) return renderPair(v, list[0], list[1]);
    const period = tails.find((x) => B_PERIODS.includes(x)) ?? "1Y";
    const freq = tails.find((x) => ["D", "W", "M"].includes(x)) ?? "D";
    const tickers = list.length ? list : [...load<string[]>("pbb.watch", ["PETR4", "VALE3", "ITUB4", "MGLU3"]), "^BVSP"];
    const input = el("input", { class: "wide", value: list.join(" "), placeholder: t("tickers separados por espaço (vazio = monitor W)", "space-separated tickers (empty = W monitor)") }) as HTMLInputElement;
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") v.retail([...input.value.trim().toUpperCase().split(/\s+/).filter(Boolean), period, freq]);
    });
    v.tool.replaceChildren(...chipRow(v, B_PERIODS.map((p) => [p, p]), period, B_PERIODS), el("span", { style: { width: "6px" } }),
      ...chipRow(v, B_FREQ, freq, ["D", "W", "M"]), input);
    loading(v, t("preços", "prices"));
    try {
      const d = await api(`/api/corr?${qs({ tickers: tickers.join(","), period, freq })}`, { signal: v.signal });
      const cell = (x: number | null, n: number) => {
        if (x == null) return el("td", { class: "n missing", title: `${n} obs` }, "—");
        const a = Math.min(1, Math.abs(x));
        const bg = x >= 0 ? `rgba(30, 125, 36, ${0.15 + 0.85 * a})` : `rgba(160, 28, 28, ${0.15 + 0.85 * a})`;
        // corr-lo: a pale tint (modern-light repaints its white figure dark, shell.css); the inline colours stay as they are.
        return el("td", { class: a < 0.6 ? "n corr-lo" : "n", style: { background: bg, color: "#fff" }, title: `${n} obs` }, num(x, 2));
      };
      const tbl = el("table", { class: "grid" },
        el("thead", {}, el("tr", {}, el("th", {}, ""), ...d.labels.map((l: string) => el("th", { class: "n" }, l.replace(/\.(US|CRYPTO)$/, ""))))),
        el("tbody", {}, ...d.names.map((_: string, i: number) => el("tr", {},
          el("td", { class: "lbl" }, d.labels[i].replace(/\.(US|CRYPTO)$/, "")), ...d.matrix[i].map((x: number | null, j: number) => cell(x, d.obs[i][j]))))));
      fill(v.body, tbl,
        Object.keys(d.errors).length ? el("div", { class: "note" }, `${t("Sem dados", "No data")}: ${Object.entries(d.errors).map(([k, e]) => `${k} (${e})`).join("; ")}`) : null);
      v.setExport(() => ({ name: "correlacao", header: ["", ...d.labels], rows: d.matrix.map((r: any[], i: number) => [d.labels[i], ...r]) }));
      v.status({ source: t("retornos simples, fechamento ajustado", "simple returns, adjusted closes"), base: `${period} · ${freq}`, badge: "fresh", badgeText: `${d.names.length}×${d.names.length}` });
    } catch (e) {
      showError(v, e);
    }
  },
});
