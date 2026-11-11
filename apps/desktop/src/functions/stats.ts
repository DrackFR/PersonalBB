// HP (historical price table), BETA (regression vs benchmark), CORR (correlation matrix).
import { api, qs } from "../api";
import type { PricesV1 } from "../contracts.gen";
import { register, withMarket } from "../command";
import { big, date, num, pct, signClass, t } from "../format";
import { secLabel } from "../panels";
import { load } from "../state";
import type { View } from "../types";
import { downloadCsv, el, emptyState, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { LineSeries, type ISeriesApi, type Time } from "lightweight-charts";
import "./stats.css";
import { onThemeChange } from "../design/theme";
import { PERIODS, cssVar, cutoff, makeChart, resample } from "./charts";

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
  add("rect", { x: 0, y: 0, width: w, height: h, fill: "var(--chart-bg)" });
  add("line", { x1: X(-lx), y1: Y(0), x2: X(lx), y2: Y(0), stroke: "var(--chart-grid)" });
  add("line", { x1: X(0), y1: Y(-ly), x2: X(0), y2: Y(ly), stroke: "var(--chart-grid)" });
  for (const p of points) add("circle", { cx: X(p.x), cy: Y(p.y), r: 2.2, fill: "var(--series-2)", "fill-opacity": 0.75 });
  if (alpha != null && beta != null)
    add("line", { x1: X(-lx), y1: Y(alpha - beta * lx), x2: X(lx), y2: Y(alpha + beta * lx), stroke: "var(--chart-line)", "stroke-width": 1.5 });
  add("text", { x: w - 8, y: Y(0) - 4, fill: "var(--text-muted)", "font-size": 10, "text-anchor": "end" }, labels[0]);
  add("text", { x: X(0) + 4, y: 18, fill: "var(--text-muted)", "font-size": 10 }, labels[1]);
  return svg;
}

// BETA: the "Historical Beta" screen (reference 28): toolbar of fields, the Y / X line, the scatter with the regression
// line, its confidence band and the marginal histograms, a right rail of figures, and a rolling beta / cumulative return
// chart below. Everything is computed from the returns the worker sends (points) and its own statistics.
interface BPt { date: string; x: number; y: number }
interface Fit { n: number; mx: number; my: number; sxx: number; beta: number; alpha: number; s: number; seAlpha: number }
function olsFit(pts: BPt[]): Fit | null {
  const n = pts.length;
  if (n < 3) return null;
  const mx = pts.reduce((a, p) => a + p.x, 0) / n, my = pts.reduce((a, p) => a + p.y, 0) / n;
  let sxx = 0, sxy = 0;
  for (const p of pts) { sxx += (p.x - mx) ** 2; sxy += (p.x - mx) * (p.y - my); }
  if (sxx <= 1e-18) return null;
  const beta = sxy / sxx, alpha = my - beta * mx;
  const sse = pts.reduce((a, p) => a + (p.y - alpha - beta * p.x) ** 2, 0);
  const s = n > 2 ? Math.sqrt(sse / (n - 2)) : 0;
  return { n, mx, my, sxx, beta, alpha, s, seAlpha: s * Math.sqrt(1 / n + (mx * mx) / sxx) };
}
const fPct = (x: number | null | undefined, d = 1) => (x == null || !Number.isFinite(x) ? "—" : `${num(x * 100, d)}%`);
const B_UNIT: Record<string, [string, string]> = { D: ["diário", "daily"], W: ["semanal", "weekly"], M: ["mensal", "monthly"] };

function drawBetaScatter(box: HTMLElement, pts: BPt[], f: Fit, labels: { x: string; y: string; latest: string }) {
  const W = box.clientWidth, H = box.clientHeight;
  box.querySelector("svg")?.remove();
  if (W < 160 || H < 120) return;
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("width", String(W)); svg.setAttribute("height", String(H));
  const add = (tag: string, attrs: Record<string, string | number>, text?: string) => {
    const e = document.createElementNS(ns, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
    if (text != null) e.textContent = text;
    svg.append(e);
    return e;
  };
  const m = { l: 52, r: 62, t: 58, b: 38 };
  const pw = W - m.l - m.r, ph = H - m.t - m.b;
  const ext = (a: number[]) => { const lo = Math.min(0, ...a), hi = Math.max(0, ...a), pad = (hi - lo) * 0.06 || 0.01; return [lo - pad, hi + pad]; };
  const [x0, x1] = ext(pts.map((p) => p.x)), [y0, y1] = ext(pts.map((p) => p.y));
  const X = (x: number) => m.l + ((x - x0) / (x1 - x0)) * pw, Y = (y: number) => m.t + ((y1 - y) / (y1 - y0)) * ph;
  const ticks = (lo: number, hi: number) => {
    const step = [0.0025, 0.005, 0.01, 0.02, 0.025, 0.05, 0.1, 0.2, 0.25, 0.5].find((s) => (hi - lo) / s <= 7) ?? 1;
    const out: number[] = [];
    for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-12; v += step) out.push(Math.abs(v) < 1e-12 ? 0 : v);
    return out;
  };
  for (const v of ticks(x0, x1)) {
    add("line", { x1: X(v), y1: m.t, x2: X(v), y2: m.t + ph, stroke: "var(--chart-grid)", "stroke-dasharray": "2 3" });
    add("text", { x: X(v), y: m.t + ph + 15, fill: "var(--chart-axis)", "font-size": 10.5, "text-anchor": "middle" }, `${num(v * 100, 1).replace(/\.0$/, "")}%`);
  }
  for (const v of ticks(y0, y1)) {
    add("line", { x1: m.l, y1: Y(v), x2: m.l + pw, y2: Y(v), stroke: "var(--chart-grid)", "stroke-dasharray": "2 3" });
    add("text", { x: m.l - 6, y: Y(v) + 3.5, fill: "var(--chart-axis)", "font-size": 10.5, "text-anchor": "end" }, `${num(v * 100, 1).replace(/\.0$/, "")}%`);
  }
  add("line", { x1: X(0), y1: m.t, x2: X(0), y2: m.t + ph, stroke: "var(--text-muted)", "stroke-dasharray": "4 3" });
  add("line", { x1: m.l, y1: Y(0), x2: m.l + pw, y2: Y(0), stroke: "var(--text-muted)", "stroke-dasharray": "4 3" });
  add("text", { x: m.l + pw / 2, y: H - 6, fill: "var(--text-muted)", "font-size": 11, "text-anchor": "middle" }, labels.x);
  add("text", { x: 12, y: m.t + ph / 2, fill: "var(--text-muted)", "font-size": 11, "text-anchor": "middle", transform: `rotate(-90 12 ${m.t + ph / 2})` }, labels.y);
  // 95% band of the fitted mean: ŷ ± 1.96 s √(1/n + (x − x̄)² / Sxx)
  const xs = Array.from({ length: 41 }, (_, i) => x0 + ((x1 - x0) * i) / 40);
  const yh = (x: number) => f.alpha + f.beta * x;
  const hw = (x: number) => 1.96 * f.s * Math.sqrt(1 / f.n + (x - f.mx) ** 2 / f.sxx);
  const clip = (y: number) => Math.max(y0, Math.min(y1, y));
  add("polygon", { points: [...xs.map((x) => `${X(x)},${Y(clip(yh(x) + hw(x)))}`), ...xs.slice().reverse().map((x) => `${X(x)},${Y(clip(yh(x) - hw(x)))}`)].join(" "),
                   fill: "var(--text-muted)", "fill-opacity": 0.2 });
  // marginal histograms (top: x, right: y), 22 bins
  const hist = (vals: number[], lo: number, hi: number) => {
    const bins = new Array(22).fill(0);
    for (const v of vals) bins[Math.min(21, Math.max(0, Math.floor(((v - lo) / (hi - lo)) * 22)))]++;
    return bins;
  };
  const hx = hist(pts.map((p) => p.x), x0, x1), hy = hist(pts.map((p) => p.y), y0, y1);
  const hmax = Math.max(...hx, ...hy, 1);
  hx.forEach((c, i) => { if (c) add("rect", { x: X(x0 + ((x1 - x0) * i) / 22) + 0.5, y: m.t - 4 - (c / hmax) * 46, width: pw / 22 - 1, height: (c / hmax) * 46, fill: "color-mix(in srgb, var(--up) 45%, var(--bg-panel))" }); });
  hy.forEach((c, i) => { if (c) add("rect", { x: m.l + pw + 4, y: Y(y0 + ((y1 - y0) * (i + 1)) / 22) + 0.5, width: (c / hmax) * (m.r - 10), height: ph / 22 - 1, fill: "color-mix(in srgb, var(--up) 45%, var(--bg-panel))" }); });
  for (const p of pts) add("circle", { cx: X(p.x), cy: Y(p.y), r: 3, fill: "var(--up)", "fill-opacity": 0.85 });
  add("line", { x1: X(x0), y1: Y(yh(x0)), x2: X(x1), y2: Y(yh(x1)), stroke: "var(--chart-line)", "stroke-width": 1.6 });
  const last = pts[pts.length - 1];
  add("circle", { cx: X(last.x), cy: Y(last.y), r: 8, fill: "none", stroke: "var(--warn)", "stroke-width": 1.4 });
  add("circle", { cx: X(last.x), cy: Y(last.y), r: 3.6, fill: "var(--warn)" });
  const lx = X(last.x) > m.l + pw - 150 ? X(last.x) - 14 : X(last.x) + 14;
  add("text", { x: lx, y: Y(last.y) + 4, fill: "var(--warn)", "font-size": 11, "text-anchor": lx < X(last.x) ? "end" : "start" }, labels.latest);
  box.prepend(svg);
}

register({
  name: "BETA",
  title: ["Beta histórico", "Historical beta"],
  needsSecurity: true,
  tails: [...B_PERIODS, "D", "W", "M", "VS"],
  usage: "<TICKER> BETA [6M|1Y|2Y|3Y|5Y] [D|W|M] [VS <BENCHMARK>]",
  help: [
    "Regressão dos retornos do ativo contra um benchmark (padrão: Ibovespa para B3, SPY para EUA, BTC para cripto): beta bruto e ajustado (Blume: 0,67β + 0,33), alfa anualizado, R², correlação, erro-padrão do beta, volatilidades e o gráfico de dispersão com a reta, a banda de confiança de 95% e os histogramas marginais; o último ponto aparece destacado. À direita, as medidas de regressão, precisão (IC 95% do beta, erro-padrão do alfa e do resíduo, estatística t), assimetria (beta nas altas e nas baixas do benchmark), risco e amostra. Embaixo, o beta móvel (janela editável) ou o retorno acumulado do ativo e do benchmark. Retornos simples sobre fechamentos ajustados, só datas em que os dois negociaram.",
    "Regression of the security's returns on a benchmark (default: Ibovespa for B3, SPY for US, BTC for crypto): raw and adjusted beta (Blume: 0.67β + 0.33), annualised alpha, R², correlation, standard error of beta, volatilities and the scatter plot with the fitted line, its 95% confidence band and the marginal histograms; the latest point is highlighted. At the right: the regression figures, precision (95% CI of beta, standard errors of alpha and of the residual, t-stat), asymmetry (beta in the benchmark's up and down periods), risk and sample. Below: the rolling beta (editable window) or the cumulative return of the security and the benchmark. Simple returns on adjusted closes, common trading dates only.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const period = tails.find((x) => B_PERIODS.includes(x)) ?? "2Y";
    const freq = tails.find((x) => ["D", "W", "M"].includes(x)) ?? "W";
    const vsAt = tails.indexOf("VS");
    const bench = vsAt >= 0 ? tails[vsAt + 1] : undefined;
    const benchInput = el("input", { class: "field sb-bench", placeholder: t("benchmark (padrão)", "benchmark (default)"), value: bench ?? "",
                                     title: t("Ex.: ^BVSP, IVVB11, SPY US, BTC CRYPTO", "E.g. ^BVSP, IVVB11, SPY US, BTC CRYPTO") }) as HTMLInputElement;
    benchInput.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      const base = vsAt >= 0 ? [...tails.slice(0, vsAt), ...tails.slice(vsAt + 2)] : tails;
      const parts = benchInput.value.trim().toUpperCase().split(/\s+/);
      v.retail(parts[0] ? [...base, "VS", withMarket(parts[0], parts[1])[0]] : base);
    });
    const choose = (opts: [string, string][], cur: string, group: string[], title: string) =>
      el("select", { class: "field", title, onchange: (e: Event) => v.retail([...tails.filter((x) => !group.includes(x)), (e.target as HTMLSelectElement).value]) },
        ...opts.map(([k, lab]) => el("option", { value: k, selected: k === cur ? true : undefined }, lab)));
    const dl = el("button", { class: "ibtn sb-dl", title: t("Exportar CSV", "Export CSV"), "aria-label": t("Exportar CSV", "Export CSV") });
    dl.innerHTML = '<svg width="14" height="14" viewBox="0 0 14 14" fill="none" stroke="currentColor" stroke-width="1.4"><path d="M7 1.5v8M3.5 6.5 7 10l3.5-3.5M2 12.5h10"/></svg>';
    v.tool.replaceChildren(el("span", { class: "sb-vs" }, "vs"), benchInput,
      choose(B_FREQ.map(([k, l]) => [k, l] as [string, string]), freq, ["D", "W", "M"], t("Frequência dos retornos", "Return frequency")),
      choose(B_PERIODS.map((p) => [p, p] as [string, string]), period, B_PERIODS, t("Período", "Period")),
      el("span", { class: "tb-spacer" }), dl);
    loading(v, t("preços do ativo e do benchmark", "security and benchmark prices"));
    try {
      const d = await api(`/api/beta/${v.ctx.security}?${qs({ period, freq, bench })}`, { signal: v.signal });
      const pts: BPt[] = d.points;
      const f = olsFit(pts);
      const sec = secLabel(v.ctx.security!);
      const unit = t(...(B_UNIT[freq] ?? [freq, freq]));
      const kvt = (k: string, val: string, cls = "") => el("div", { class: "kvt" }, el("span", {}, k), el("span", { class: cls }, val));
      const rail = el("aside", { class: "sb-rail" });
      if (f) {
        const ci = [d.beta_raw - 1.96 * d.se_beta, d.beta_raw + 1.96 * d.se_beta];
        const up = olsFit(pts.filter((p) => p.x > 0)), dn = olsFit(pts.filter((p) => p.x < 0));
        const last = pts[pts.length - 1];
        const resid = f.s > 0 ? (last.y - f.alpha - f.beta * last.x) / f.s : null;
        const sect = (title: string, ...rows: HTMLElement[]) => el("section", {}, el("div", { class: "sect" }, title), ...rows);
        rail.append(
          el("div", { class: "sb-hero" },
            el("div", {}, el("div", { class: "cap" }, t("BETA BRUTO", "RAW BETA")), el("div", { class: "sb-big" }, num(d.beta_raw, 2))),
            el("div", { class: "sb-hero-r" }, el("span", {}, `${t("Ajust.", "Adj")} ${num(d.beta_adj, 2)}`), el("span", {}, `R² ${num(d.r2, 2)}`), el("span", {}, `n ${d.n}`))),
          sect(t("REGRESSÃO", "REGRESSION"), kvt(t("Beta bruto", "Raw beta"), num(d.beta_raw, 3)), kvt(t("Beta ajustado", "Adjusted beta"), num(d.beta_adj, 3)),
            kvt(t("Alfa (por período)", "Alpha (per period)"), `${f.alpha > 0 ? "+" : ""}${num(f.alpha * 100, 3)}%`),
            kvt(t("Alfa (anualizado)", "Alpha (annualized)"), pctSigned(d.alpha_ann), signClass(d.alpha_ann)),
            kvt(t("Correlação (R)", "Correlation (R)"), num(d.corr, 3)), kvt("R²", num(d.r2, 3))),
          sect(t("PRECISÃO", "PRECISION"), kvt(t("Erro-padrão do beta", "Std error of beta"), num(d.se_beta, 3)),
            kvt(t("IC 95% do beta", "95% CI for beta"), `${num(ci[0], 2)} ${t("a", "to")} ${num(ci[1], 2)}`),
            kvt(t("Erro-padrão do alfa", "Std error of alpha"), fPct(f.seAlpha, 3)), kvt(t("Desvio-padrão do erro", "Std dev of error"), fPct(f.s, 2)),
            kvt(t("Estatística t (beta)", "t-stat (beta)"), d.se_beta > 0 ? num(d.beta_raw / d.se_beta, 2) : "—")),
          sect(t("ASSIMETRIA", "ASYMMETRY"), kvt(`${t("Beta nas altas", "Up beta")} (n=${pts.filter((p) => p.x > 0).length})`, up ? num(up.beta, 3) : "—"),
            kvt(`${t("Beta nas baixas", "Down beta")} (n=${pts.filter((p) => p.x < 0).length})`, dn ? num(dn.beta, 3) : "—")),
          sect(t("RISCO (ANUALIZADO)", "RISK (ANNUALIZED)"), kvt(`${t("Volatilidade", "Volatility")} ${secLabel(v.ctx.security!).split(" ")[0]}`, pct(d.vol_sec, 1)),
            kvt(`${t("Volatilidade", "Volatility")} ${d.bench_label}`, pct(d.vol_bench, 1)),
            kvt(t("Vol. idiossincrática", "Idiosyncratic vol"), d.vol_sec != null && d.r2 != null ? pct(d.vol_sec * Math.sqrt(Math.max(0, 1 - d.r2)), 1) : "—"),
            kvt(t("Parcela sistemática", "Systematic share"), d.r2 != null ? pct(d.r2, 1) : "—")),
          sect(t("AMOSTRA", "SAMPLE"), kvt(t("Observações", "Observations"), String(d.n)),
            kvt(t("Período", "Range"), `${date(pts[0].date)} – ${date(last.date)}`),
            kvt(t("Último resíduo", "Latest residual"), resid == null ? "—" : `${resid > 0 ? "+" : ""}${num(resid, 2)}σ`)));
      }
      const plot = el("div", { class: "sb-plot" });
      const eq = el("div", { class: "sb-eq" }, f ? `y = ${num(f.beta, 3)}x ${f.alpha >= 0 ? "+" : "−"} ${num(Math.abs(f.alpha) * 100, 3)}% · R² ${num(d.r2, 3)} · n ${d.n}` : "");
      const lower = el("div", { class: "sb-low" });
      const rollBox = el("div", { class: "sb-roll" });
      let mode: "roll" | "cum" = "roll";
      let win = freq === "D" ? 63 : freq === "W" ? 52 : 12;
      const winInput = el("input", { class: "field sm sb-win", value: String(win), inputmode: "numeric", title: t("Janela do beta móvel (períodos)", "Rolling beta window (periods)") }) as HTMLInputElement;
      const wl = el("span", { class: "sb-wl" }, t("Janela", "Window"), winInput, el("span", {}, t("períodos", "periods")));
      const segBtn = (m: "roll" | "cum", label: string) => el("button", { class: m === mode ? "on" : "", "aria-pressed": String(m === mode), "data-m": m,
        onclick: () => { mode = m; syncSeg(); setSeries(); } }, label);
      const seg = el("div", { class: "seg sm", role: "group" }, segBtn("roll", t("β móvel", "Rolling β")), segBtn("cum", t("Retorno acumulado", "Cumulative return")));
      const syncSeg = () => { for (const b of seg.children) { const on = (b as HTMLElement).dataset.m === mode; b.classList.toggle("on", on); b.setAttribute("aria-pressed", String(on)); } wl.hidden = mode !== "roll"; };
      const hide = el("button", { class: "btn sm ghost sb-hide", onclick: () => { const h = lower.classList.toggle("collapsed"); hide.textContent = h ? t("Mostrar ▾", "Show ▾") : t("Ocultar ▴", "Hide ▴"); } }, t("Ocultar ▴", "Hide ▴"));
      lower.append(el("div", { class: "sb-lowbar" }, seg, wl, el("span", { class: "tb-spacer" }), hide), rollBox);
      fill(v.body, el("div", { class: "sb-root" },
        el("div", { class: "sb-info" },
          el("span", {}, "Y = ", el("b", { class: "sb-y" }, sec.split(" ")[0]), ` ${v.ctx.security}`, "   X = ", el("b", {}, String(d.bench_label))),
          el("span", { class: "sb-n" }, `${d.n} ${unit} ${t("observações", "observations")} · ${pts.length ? `${date(pts[0].date)} – ${date(pts[pts.length - 1].date)}` : ""}`)),
        el("div", { class: "sb-main" }, el("div", { class: "sb-left" }, el("div", { class: "sb-scatter" }, plot, eq), lower), rail)));
      if (!f) plot.append(el("div", { class: "note" }, t("Sem dispersão: retornos sem variação significativa.", "No scatter: returns barely vary.")));
      const paint = () => { if (f && plot.isConnected) drawBetaScatter(plot, pts, f, { x: `${d.bench_label} · ${t("retorno", "return")} ${unit}`, y: `${sec.split(" ")[0]} · ${t("retorno", "return")} ${unit}`,
        latest: `${t("Último", "Latest")} · ${date(pts[pts.length - 1].date)}` }); };
      const ro = new ResizeObserver(() => requestAnimationFrame(paint));
      ro.observe(plot);
      v.onDispose(() => ro.disconnect());
      // rolling beta / cumulative return: one chart, series swapped in place
      const chart = makeChart(v, rollBox);
      let series: ISeriesApi<"Line">[] = [];
      const setSeries = () => {
        for (const s of series) chart.removeSeries(s);
        series = [];
        const line = (color: string, data: { time: Time; value: number }[], o: object = {}) => {
          const s = chart.addSeries(LineSeries, { color, lineWidth: 2, priceLineVisible: false, lastValueVisible: true, ...o });
          s.setData(data);
          series.push(s);
          return s;
        };
        if (mode === "roll") {
          const w = Math.max(5, Math.min(pts.length, Math.round(Number(winInput.value) || win)));
          const out: { time: Time; value: number }[] = [];
          for (let i = w - 1; i < pts.length; i++) { const r = olsFit(pts.slice(i - w + 1, i + 1)); if (r) out.push({ time: pts[i].date as Time, value: r.beta }); }
          const s = line(cssVar("--up"), out, { priceFormat: { type: "custom", formatter: (x: number) => num(x, 2), minMove: 0.01 } });
          s.createPriceLine({ price: d.beta_raw, color: cssVar("--text-muted"), lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: "" });
        } else {
          let a = 1, b = 1;
          const ya = pts.map((p) => ({ time: p.date as Time, value: ((a *= 1 + p.y) - 1) * 100 }));
          const xb = pts.map((p) => ({ time: p.date as Time, value: ((b *= 1 + p.x) - 1) * 100 }));
          const fmt = { priceFormat: { type: "custom", formatter: (x: number) => `${num(x, 1)}%`, minMove: 0.01 } };
          line(cssVar("--text-muted"), xb, { lineWidth: 1, ...fmt });
          line(cssVar("--up"), ya, fmt);
        }
        chart.timeScale().fitContent();
      };
      winInput.addEventListener("keydown", (e) => { if (e.key === "Enter") { win = Number(winInput.value) || win; setSeries(); } });
      syncSeg();
      setSeries();
      v.onDispose(onThemeChange(() => v.retail(v.ctx.tails)));
      v.subtitle(`${sec} vs ${d.bench_label}`);
      v.setExport(() => ({ name: `${v.ctx.security}_beta`, header: ["date", "bench_return", "security_return"], rows: d.points.map((p: any) => [p.date, p.x, p.y]) }));
      dl.onclick = () => downloadCsv({ name: `${v.ctx.security}_beta`, header: ["date", "bench_return", "security_return"], rows: d.points.map((p: any) => [p.date, p.x, p.y]) });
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
// Series colours as tokens: var() for DOM swatches, cssVar() for the chart canvases (read when the chart is built).
const SER = { a: "--series-2", b: "--series-1", rel: "--text-muted" };
const tok = (n: string) => `var(${n})`;
const r2 = (x: number | null | undefined, d = 2) => (x == null ? "—" : num(x, d));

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
      el("div", { class: "chart-legend" }, sw(tok(SER.a), A), sw(tok(SER.b), B), showRel ? sw(tok(SER.rel), `${A} ÷ ${B}`, true) : null,
        `${t("base 100 em", "base 100 on")} ${date(d.start)}`), cBox));
    const rBox = el("div", { class: "chart-box" });
    const rolling = d.rolling.length
      ? el("div", { style: { position: "relative", height: "220px" } }, el("div", { class: "chart-wrap" },
          el("div", { class: "chart-legend" }, sw(tok("--accent"), `ρ ${t("móvel", "rolling")} ${d.window}${P_UNIT[d.freq]}`)), rBox))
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
    if (showRel) line(cssVar(SER.rel), "rel", { lineStyle: 2, lastValueVisible: false });
    line(cssVar(SER.b), "b");
    line(cssVar(SER.a), "a", { lineWidth: 2 });
    ch.timeScale().fitContent();
    if (d.rolling.length) {
      const rc = makeChart(v, rBox);
      const s = rc.addSeries(LineSeries, { color: cssVar("--accent"), lineWidth: 1, priceLineVisible: false,
        priceFormat: { type: "custom", formatter: (x: number) => num(x, 2), minMove: 0.01 },
        autoscaleInfoProvider: () => ({ priceRange: { minValue: -1, maxValue: 1 } }) });
      s.setData(d.rolling.map((p: any) => (p.corr == null ? { time: p.date as Time } : { time: p.date as Time, value: p.corr })));
      s.createPriceLine({ price: 0, color: cssVar("--border-strong"), lineWidth: 1, lineStyle: 0, axisLabelVisible: false });
      if (d.corr != null) s.createPriceLine({ price: d.corr, color: cssVar(SER.a), lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: "ρ" });
      rc.timeScale().fitContent();
    }
    v.onDispose(onThemeChange(() => v.retail(v.ctx.tails)));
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
        // filled cells as in reference 13: --heat-up / --heat-down mixed into the panel by |ρ|; text follows the fill
        const m = Math.round(18 + 82 * Math.min(1, Math.abs(x)));
        const bg = `color-mix(in srgb, var(${x >= 0 ? "--heat-up" : "--heat-down"}) ${m}%, var(--bg-panel))`;
        return el("td", { class: "n", style: { background: bg, color: m >= 62 ? "var(--on-heat)" : "var(--text-primary)" }, title: `${n} obs` }, num(x, 2));
      };
      const tbl = el("table", { class: "grid" },
        el("thead", {}, el("tr", {}, el("th", {}, ""), ...d.labels.map((l: string) => el("th", { class: "n" }, l.replace(/\.(US|CRYPTO)$/, ""))))),
        el("tbody", {}, ...d.names.map((_: string, i: number) => el("tr", {},
          el("td", { class: "lbl" }, d.labels[i].replace(/\.(US|CRYPTO)$/, "")), ...d.matrix[i].map((x: number | null, j: number) => (i === j ? el("td", { class: "n", title: `${d.obs[i][j]} obs` }) : cell(x, d.obs[i][j])))))));
      fill(v.body, tbl,
        Object.keys(d.errors).length ? el("div", { class: "note" }, `${t("Sem dados", "No data")}: ${Object.entries(d.errors).map(([k, e]) => `${k} (${e})`).join("; ")}`) : null);
      v.setExport(() => ({ name: "correlacao", header: ["", ...d.labels], rows: d.matrix.map((r: any[], i: number) => [d.labels[i], ...r]) }));
      v.status({ source: t("retornos simples, fechamento ajustado", "simple returns, adjusted closes"), base: `${period} · ${freq}`, badge: "fresh", badgeText: `${d.names.length}×${d.names.length}` });
    } catch (e) {
      showError(v, e);
    }
  },
});
