// GARCH and VOLS — volatility from the worker's GARCH(1,1) fit (garch.py: Gaussian QMLE on daily log returns of the
// dividend-adjusted closes, the CHART price path).
// GARCH (reference 19, "GARCH GLDI11" widget): big σ now with its percentile and the mean, conditional × realised vol
// (21 d) with σ∞ dashed, a histogram of the vol history beside the chart on the same vertical scale ("where today's vol
// falls"), the 1–30 session forecast, the parameters and the purple ridgeline of the yearly vol densities (gallery 22).
// VOLS (reference 14, "Vol State"): phase space σ_t × σ_{t+1} coloured Calmo / Transição / Estresse, "ESTADO · GARCH"
// column (big number, state chip, ΔD-1, σ∞, α+β, half-life, P(R_{t+1}|R_t)) and the coloured timeline; click or drag
// the timeline to replay a date (number, state and phase-space highlight follow it); Esc returns to now.
import "./vol.css";
import { LineSeries, type ISeriesApi, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge } from "../ui";
import { makeChart } from "./charts";
import { cssVar, onThemeChange, withAlpha } from "../design/theme";
import { box as boxGrid, boxHead, kvRow, kvStrip, pageTabs } from "../screen";

/** Canvas ink: the primary text colour of the current theme (canvases read tokens at paint time). */
const ink = () => cssVar("--text-primary");
const canvasFont = () => `10px ${cssVar("--mono")}`;

const YEARS: [string, string][] = [["3Y", "3A"], ["5Y", "5A"], ["10Y", "10A"], ["20Y", "20A"]];
const yearsOf = (tails: string[]) => Number((tails.find((x) => YEARS.some((y) => y[0] === x)) ?? "10Y").slice(0, -1));
const yearChips = (v: View, current: number) =>
  YEARS.map(([tail, pt]) => el("button", { class: `chip ${tail === `${current}Y` ? "on" : ""}`, title: t(`Janela de ${tail.slice(0, -1)} anos`, `${tail.slice(0, -1)}-year window`),
    onclick: () => v.retail([...v.ctx.tails.filter((x) => !YEARS.some((y) => y[0] === x)), tail]) }, t(pt, tail)));

// The GARCH line, histogram and ridgeline: one series token (purple), resolved when painted; realised vol in the grey
// chart token. States: Calm --up, Transition --warn, Stress --down.
const VIOLET = "var(--series-4)";
const violet = () => cssVar("--series-4");
const GREY = "var(--chart-ma50)";
const STATE_TOKENS = ["--up", "--warn", "--down"];
const stateColor = (i: number) => cssVar(STATE_TOKENS[i]);
const stateVar = (i: number) => `var(${STATE_TOKENS[i]})`;
const STATE_NAMES: [string, string][] = [["Calmo", "Calm"], ["Transição", "Transition"], ["Estresse", "Stress"]];
const stateName = (i: number) => t(...STATE_NAMES[i]);
const pp = (x: number | null | undefined) => (x == null ? "—" : `${x > 0 ? "+" : x < 0 ? "−" : ""}${num(Math.abs(x), 2)}pp`);
const days = (x: number | null | undefined) => (x == null ? "∞" : `${num(x, x < 10 ? 1 : 0)} ${t("d", "d")}`);

/** A canvas that fills its CSS box and repaints on resize and on a theme change (device-pixel sharp). */
function canvasBox(v: View, cls: string, draw: (ctx: CanvasRenderingContext2D, w: number, h: number) => void) {
  const cv = el("canvas", { class: cls }) as HTMLCanvasElement;
  let frame = 0;
  const paint = () => {
    frame = 0;
    const r = cv.getBoundingClientRect();
    if (!r.width || !r.height) return;
    const dpr = window.devicePixelRatio || 1;
    cv.width = Math.round(r.width * dpr);
    cv.height = Math.round(r.height * dpr);
    const ctx = cv.getContext("2d");
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, r.width, r.height);
    draw(ctx, r.width, r.height);
  };
  const redraw = () => { if (!frame) frame = requestAnimationFrame(paint); };
  const ro = new ResizeObserver(redraw);
  ro.observe(cv);
  const offTheme = onThemeChange(redraw);
  v.onDispose(() => { cancelAnimationFrame(frame); ro.disconnect(); offTheme(); });
  return { cv, redraw };
}

const NS = "http://www.w3.org/2000/svg";
function svg(w: number, h: number, cls: string) {
  const s = document.createElementNS(NS, "svg");
  s.setAttribute("viewBox", `0 0 ${w} ${h}`);
  s.setAttribute("class", cls);
  const add = (tag: string, attrs: Record<string, string | number>, text?: string) => {
    const e = document.createElementNS(NS, tag);
    for (const [k, val] of Object.entries(attrs)) e.setAttribute(k, String(val));
    if (text != null) e.textContent = text;
    s.append(e);
    return e;
  };
  return { s, add };
}

const kpi = (label: string, value: string, sub?: string, title?: string) =>
  el("div", { class: "kpi sm", title }, el("div", { class: "kpi-l" }, label), el("div", { class: "kpi-v" }, value), sub ? el("div", { class: "kpi-f" }, sub) : null);

const helpParams = () => t(
  "GARCH(1,1) por quase-máxima verossimilhança gaussiana sobre retornos log diários (fechamentos ajustados por proventos), demeaned. σ anualizado por √252. σ∞ = √(ω/(1−α−β)); meia-vida = ln 0,5 / ln(α+β) pregões.",
  "GARCH(1,1) by Gaussian quasi-maximum likelihood on demeaned daily log returns (dividend-adjusted closes). σ annualised by √252. σ∞ = √(ω/(1−α−β)); half-life = ln 0.5 / ln(α+β) sessions.");

// ------------------------------------------------------------------ GARCH

register({
  name: "GARCH",
  title: ["Volatilidade GARCH", "GARCH volatility"],
  needsSecurity: true,
  tails: YEARS.map((y) => y[0]),
  usage: "<TICKER> GARCH [3Y|5Y|10Y|20Y]",
  examples: ["PETR4 GARCH", "IBOV.IDX GARCH", "BTC GARCH 5Y"],
  help: [
    "Volatilidade condicional GARCH(1,1) (quase-máxima verossimilhança gaussiana, retornos log diários dos fechamentos ajustados): vol de hoje (σ do próximo pregão) com percentil e média histórica, gráfico vol condicional × realizada 21 d com σ∞ tracejada, histograma da vol ao lado (onde a vol de hoje cai), previsão 1–30 pregões (por dia e média até o horizonte), parâmetros (ω, α, β, α+β, σ∞, meia-vida, log-verossimilhança) e a densidade da vol por ano (ridgeline). Janela de 10 anos por padrão. Também como camada do CHART: CHART GARCH.",
    "GARCH(1,1) conditional volatility (Gaussian quasi-maximum likelihood, daily log returns of adjusted closes): today's vol (σ of the next session) with its percentile and historical mean, conditional × 21-day realised vol chart with σ∞ dashed, a histogram of the vol history beside it (where today's vol falls), 1–30 session forecast (per day and average to horizon), parameters (ω, α, β, α+β, σ∞, half-life, log-likelihood) and the vol density by year (ridgeline). 10-year window by default. Also a CHART layer: CHART GARCH.",
  ],
  async render(v) {
    const years = yearsOf(v.ctx.tails);
    v.tool.replaceChildren(...yearChips(v, years));
    loading(v, "brapi / COTAHIST / Tiingo");
    try {
      const g = await api(`/api/garch/${encodeURIComponent(v.ctx.security!)}?${qs({ years })}`, { signal: v.signal });
      renderGarch(v, g);
    } catch (e) {
      showError(v, e);
    }
  },
});

function renderGarch(v: View, g: any) {
  const p = g.params;
  const d1 = g.prev == null ? null : g.now - g.prev;
  // Terminal layout: one summary line, then numbered tabs — 1) the chart with the histogram and a column of boxes
  // (forecast, parameters), 2) the forecast curve, 3) the yearly densities. Nothing scrolls at a normal panel size.
  const strip = kvStrip([
    [`GARCH(1,1) ${g.ticker}`, `${num(g.now, 2)}%`],
    [t("Média", "Mean"), `${num(g.mean, 1)}%`],
    [t("Percentil", "Percentile"), `p${num(g.percentile, 0)}`],
    ["ΔD-1", pp(d1), d1 == null ? "" : d1 > 0 ? "scr-up" : d1 < 0 ? "scr-down" : ""],
    ["σ∞", `${num(p.sigma_inf, 1)}%`],
    ["α+β", num(p.persistence, 3)],
    [t("Meia-vida", "Half-life"), days(p.half_life)],
  ], t("Percentil: parcela dos dias da janela com vol ≤ a de hoje", "Percentile: share of days in the window with vol ≤ today's"));

  // Chart: conditional vol (violet) × realised 21 d (grey), σ∞ dashed; the histogram canvas shares its vertical scale.
  const legend = el("div", { class: "chart-legend" },
    el("span", { style: { color: VIOLET } }, `■ ${t("Vol condicional GARCH", "GARCH conditional vol")}`), "   ",
    el("span", { style: { color: GREY } }, `■ ${t("Realizada 21 d", "Realised 21 d")}`), "   ",
    el("span", { class: "muted" }, `- - σ∞ ${num(p.sigma_inf, 1)}%`));
  const box = el("div", { class: "chart-box" });
  const chartWrap = el("div", { class: "vol-chart" }, el("div", { class: "chart-wrap" }, legend, box));
  let series: ISeriesApi<"Line"> | null = null;
  let paneH = 0;
  const hist = canvasBox(v, "vol-hist", (ctx, w, h) => drawHist(ctx, w, Math.min(h, paneH || h), g, series));
  const main = el("div", { class: "vol-main" }, chartWrap, el("div", { class: "vol-hist-wrap" }, el("div", { class: "vol-cap cap" }, t("Distribuição", "Distribution")), hist.cv));

  const fc = g.forecast as { k: number; vol: number; avg: number }[];
  const fcHead = boxHead(1, t("Previsão (σ a.a.)", "Forecast (σ p.a.)"));
  fcHead.classList.add("vol-nocaps");   // σ must not become Σ
  const fcBox = boxGrid(fcHead, forecastTable(g));
  const parBox = boxGrid(boxHead(2, t("Parâmetros", "Parameters"), { label: t("todos", "all"), run: () => tabs.show(2) }),
    kvRow("ω", p.omega.toExponential(3)), kvRow("α", num(p.alpha, 4), t("choque", "shock")), kvRow("β", num(p.beta, 4), t("memória", "memory")),
    kvRow("α+β", num(p.persistence, 4)), kvRow("σ∞", `${num(p.sigma_inf, 2)}%`), kvRow(t("Meia-vida", "Half-life"), days(p.half_life)),
    kvRow("n", num(p.n, 0), `${date(g.first)} →`));
  const page1 = () => el("div", { class: "scr-split" }, el("div", { class: "scr-main" }, main), el("div", { class: "scr-side" }, fcBox, parBox));
  const page2 = () => el("div", { class: "scr-page vol-pg" },
    boxGrid(boxHead(null, t("Previsão 1–30 pregões", "Forecast 1–30 sessions")), el("div", {}, forecastSvg(g, 720, 260)),
      el("table", { class: "scr-tbl" },
        el("thead", {}, el("tr", {}, el("th", {}, t("Pregões", "Sessions")), ...fc.filter((x) => [1, 2, 3, 5, 10, 15, 21, 30].includes(x.k)).map((x) => el("th", {}, `${x.k}`)))),
        el("tbody", {},
          el("tr", {}, el("td", {}, t("σ no dia", "σ on day")), ...fc.filter((x) => [1, 2, 3, 5, 10, 15, 21, 30].includes(x.k)).map((x) => el("td", {}, `${num(x.vol, 2)}%`))),
          el("tr", {}, el("td", {}, t("σ médio até k", "avg σ to k")), ...fc.filter((x) => [1, 2, 3, 5, 10, 15, 21, 30].includes(x.k)).map((x) => el("td", {}, `${num(x.avg, 2)}%`))))),
      el("div", { class: "scr-note" }, t("σ médio até k: vol para precificar um prazo de k pregões. ", "avg σ to k: the vol to price a k-session term. "), helpParams())));
  const page3 = () => el("div", { class: "scr-page vol-pg vol-pg-2" },
    boxGrid(boxHead(null, t("Parâmetros", "Parameters")), paramsTable(g)),
    boxGrid(boxHead(null, t("Densidade da vol por ano", "Vol density by year")), el("div", {}, ridgeline(g))));
  const tabs = pageTabs(v, [
    { label: t("Volatilidade", "Volatility"), build: page1 },
    { label: t("Previsão", "Forecast"), build: page2 },
    { label: t("Parâmetros e densidade", "Parameters and density"), build: page3 },
  ], { strip, start: 0 });

  fill(v.body, tabs.el);

  const chart = makeChart(v, box);
  chart.applyOptions({ localization: { locale: "pt-BR", priceFormatter: (x: number) => `${num(x, 1)}%` } });
  series = chart.addSeries(LineSeries, { color: violet(), lineWidth: 2, priceLineVisible: false, title: "σ" });
  series.setData(g.dates.map((d: string, i: number) => ({ time: d as Time, value: g.vol[i] })));
  const rv = chart.addSeries(LineSeries, { color: cssVar("--chart-ma50"), lineWidth: 1, priceLineVisible: false, lastValueVisible: true, title: "RV21" });
  rv.setData(g.dates.flatMap((d: string, i: number) => (g.rv[i] == null ? [] : [{ time: d as Time, value: g.rv[i] }])));
  const infLine = p.sigma_inf != null
    ? series.createPriceLine({ price: p.sigma_inf, color: cssVar("--chart-axis"), lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: "σ∞" }) : null;
  // makeChart repaints the frame on a theme change; the series colours are ours
  const offTheme = onThemeChange(() => {
    try {
      series?.applyOptions({ color: violet() });
      rv.applyOptions({ color: cssVar("--chart-ma50") });
      infLine?.applyOptions({ color: cssVar("--chart-axis") });
    } catch { /* chart already removed */ }
  });
  v.onDispose(offTheme);
  chart.timeScale().fitContent();
  // The histogram reads the chart's price scale: redraw after the chart repaints (scroll/zoom autoscale, resize).
  let frame = 0;
  const sync = () => {
    if (frame) return;
    frame = requestAnimationFrame(() => { frame = requestAnimationFrame(() => { frame = 0; paneH = chart.panes()[0]?.getHeight() ?? 0; hist.redraw(); }); });
  };
  chart.timeScale().subscribeVisibleLogicalRangeChange(sync);
  chart.timeScale().subscribeSizeChange(sync);
  v.onDispose(() => cancelAnimationFrame(frame));
  sync();

  v.setExport(() => ({ name: `${g.ticker}_GARCH`, header: ["date", "garch_vol_pct", "realised_21d_pct", "log_return_pct"],
    rows: g.dates.map((d: string, i: number) => [d, g.vol[i], g.rv[i], g.returns[i]]) }));
  v.status({ source: `${g.source} · GARCH(1,1) QMLE`, event: g.as_of, base: t(`janela ${g.years} anos desde ${date(g.first)}`, `${g.years}-year window from ${date(g.first)}`),
             ...sourceBadge(g.source, g.computed_at, 60 * 24) });
}

/** Horizontal histogram of the vol history on the chart's vertical scale; today's bin in the accent with a marker. */
function drawHist(ctx: CanvasRenderingContext2D, w: number, h: number, g: any, s: ISeriesApi<"Line"> | null) {
  const { edges, counts } = g.hist as { edges: number[]; counts: number[] };
  const max = Math.max(...counts, 1);
  const y = (x: number) => (s ? s.priceToCoordinate(x) : null) ?? h - ((x - edges[0]) / (edges[edges.length - 1] - edges[0] || 1)) * h;
  const accent = cssVar("--chart-accent");
  const nowBin = Math.min(counts.length - 1, Math.max(0, edges.findIndex((e, i) => i > 0 && g.now <= e) - 1));
  const W = w - 4;
  ctx.save();
  ctx.beginPath(); ctx.rect(0, 0, w, h); ctx.clip();
  counts.forEach((c, i) => {
    const y1 = y(edges[i + 1]), y2 = y(edges[i]);
    const top = Math.min(y1, y2), bh = Math.max(1, Math.abs(y2 - y1) - 1);
    const bw = (c / max) * W;
    ctx.fillStyle = i === nowBin ? accent : withAlpha(violet(), 0.55);
    ctx.fillRect(0, top, bw, bh);
  });
  const yn = y(g.now), ym = y(g.mean);
  ctx.setLineDash([3, 3]);
  ctx.strokeStyle = cssVar("--chart-axis");
  ctx.beginPath(); ctx.moveTo(0, ym); ctx.lineTo(w, ym); ctx.stroke();
  ctx.setLineDash([]);
  ctx.strokeStyle = accent;
  ctx.beginPath(); ctx.moveTo(0, yn); ctx.lineTo(w, yn); ctx.stroke();
  ctx.font = canvasFont();
  ctx.textAlign = "right";
  ctx.fillStyle = accent;
  ctx.fillText(`${t("hoje", "today")} p${num(g.percentile, 0)}`, w - 2, yn - 3);
  ctx.fillStyle = cssVar("--chart-axis");
  ctx.fillText(t("média", "mean"), w - 2, ym + (ym > yn ? 11 : -3));
  ctx.restore();
}

function forecastSvg(g: any, W = 320, H = 120): SVGSVGElement {
  const f = g.forecast as { k: number; vol: number; avg: number }[];
  const L = 34, R = 8, T = 8, B = 18;
  const { s, add } = svg(W, H, "vol-svg");
  const fv = [...f.map((x) => x.vol), ...f.map((x) => x.avg)];
  const si = g.params.sigma_inf as number | null;   // near-integrated fits: a far-off σ∞ must not flatten the curves
  const vals = si != null && si <= 5 * Math.max(...fv) ? [...fv, si] : fv;
  let lo = Math.min(...vals), hi = Math.max(...vals);
  if (hi - lo < 0.5) { lo -= 0.5; hi += 0.5; }
  const X = (k: number) => L + ((k - 1) / 29) * (W - L - R), Y = (x: number) => T + (1 - (x - lo) / (hi - lo)) * (H - T - B);
  for (const x of [lo, (lo + hi) / 2, hi]) {
    add("line", { x1: L, x2: W - R, y1: Y(x), y2: Y(x), class: "vol-grid" });
    add("text", { x: L - 4, y: Y(x) + 3, "text-anchor": "end", class: "vol-ax" }, `${num(x, 1)}`);
  }
  for (const k of [1, 5, 10, 21, 30]) add("text", { x: X(k), y: H - 5, "text-anchor": "middle", class: "vol-ax" }, `${k}`);
  if (si != null && vals.includes(si)) add("line", { x1: L, x2: W - R, y1: Y(si), y2: Y(si), class: "vol-inf" });
  add("polyline", { points: f.map((x) => `${X(x.k)},${Y(x.avg)}`).join(" "), fill: "none", stroke: VIOLET, "stroke-opacity": 0.5, "stroke-width": 1.5, "stroke-dasharray": "4 2" });
  add("polyline", { points: f.map((x) => `${X(x.k)},${Y(x.vol)}`).join(" "), fill: "none", stroke: VIOLET, "stroke-width": 2 });
  return s;
}

function forecastTable(g: any): HTMLElement {
  const f = g.forecast as { k: number; vol: number; avg: number }[];
  return el("table", { class: "grid vol-tbl" },
    el("thead", {}, el("tr", {}, el("th", {}, t("Pregões", "Sessions")), el("th", { class: "n", title: t("σ anualizado do dia k", "annualised σ of day k") }, t("σ no dia", "σ on day")),
      el("th", { class: "n", title: t("σ médio de hoje até k (para precificar k dias)", "average σ from now to k (to price k days)") }, t("σ médio", "avg σ")))),
    el("tbody", {}, ...[1, 5, 10, 21, 30].map((k) => {
      const x = f[k - 1];
      return el("tr", {}, el("td", {}, `${k}`), el("td", { class: "n" }, `${num(x.vol, 2)}%`), el("td", { class: "n" }, `${num(x.avg, 2)}%`));
    })),
    el("caption", { class: "vol-note" }, el("span", { style: { color: VIOLET } }, "━ "), t("σ do dia", "σ of the day"), "   ",
      el("span", { style: { color: VIOLET, opacity: "0.6" } }, "╍ "), t("média até o horizonte", "average to horizon"), "   - - σ∞"));
}

function paramsTable(g: any): HTMLElement {
  const p = g.params;
  const rows: [string, string, string?][] = [
    ["ω", p.omega.toExponential(3), t("variância diária (decimal²)", "daily variance (decimal²)")],
    ["α", num(p.alpha, 4), t("reação ao choque", "shock reaction")],
    ["β", num(p.beta, 4), t("memória da variância", "variance memory")],
    ["α+β", num(p.persistence, 4), t("persistência", "persistence")],
    ["σ∞", `${num(p.sigma_inf, 2)}%`, t("vol de longo prazo", "long-run vol")],
    [t("Meia-vida", "Half-life"), days(p.half_life), t("pregões", "sessions")],
    ["μ", `${num(p.mu_ann, 1)}%`, t("retorno log médio a.a.", "mean log return p.a.")],
    ["log L", num(p.loglik, 1)],
    ["AIC / BIC", `${num(p.aic, 0)} / ${num(p.bic, 0)}`],
    ["n", num(p.n, 0), `${date(g.first)} → ${date(g.as_of)}`],
    [t("Método", "Method"), p.method === "qmle" ? t("QMLE (Nelder–Mead)", "QMLE (Nelder–Mead)") : t("alvo de variância (otimizador falhou)", "variance targeting (optimiser failed)")],
  ];
  return el("div", {},
    el("table", { class: "grid vol-tbl vol-params" }, el("tbody", {}, ...rows.map(([k, val, note]) =>
      el("tr", {}, el("td", { class: "lbl" }, k), el("td", { class: "n" }, val), el("td", { class: "muted" }, note ?? ""))))),
    el("div", { class: "vol-note" }, helpParams()));
}

/** Purple ridgeline: one density per calendar year on common bins (oldest on top), today's vol marked. */
function ridgeline(g: any): SVGSVGElement {
  const edges = g.ridge.edges as number[];
  const ys = g.ridge.years as { year: string; n: number; mean: number; density: number[] }[];
  const rh = 15, amp = rh * 2.4, L = 40, R = 10, T = amp + 4, B = 20;
  const W = 560, H = T + rh * (ys.length - 1) + B + 4;
  const { s, add } = svg(W, H, "vol-svg vol-ridge");
  const lo = edges[0], hi = edges[edges.length - 1];
  const X = (x: number) => L + ((x - lo) / (hi - lo || 1)) * (W - L - R);
  const dmax = Math.max(...ys.flatMap((y) => y.density), 1e-9);
  const mids = edges.slice(0, -1).map((e, i) => (e + edges[i + 1]) / 2);
  ys.forEach((y, i) => {
    const base = T + i * rh;
    const pts = mids.map((m, j) => `${X(m).toFixed(1)},${(base - (y.density[j] / dmax) * amp).toFixed(1)}`);
    add("path", { d: `M${X(lo)},${base} L${pts.join(" L")} L${X(hi)},${base} Z`, fill: VIOLET, "fill-opacity": 0.38, stroke: VIOLET, "stroke-width": 0.9, "stroke-linejoin": "round" });
    add("text", { x: L - 6, y: base - 1, "text-anchor": "end", class: "vol-ax" }, y.year);
    add("circle", { cx: X(y.mean), cy: base, r: 1.8, fill: "var(--text-primary)" }).append(Object.assign(document.createElementNS(NS, "title"),
      { textContent: `${y.year}: ${t("média", "mean")} ${num(y.mean, 1)}% · n=${y.n}` }));
  });
  const yb = T + rh * (ys.length - 1);
  add("line", { x1: X(g.now), x2: X(g.now), y1: 2, y2: yb, stroke: "var(--chart-accent)", "stroke-width": 1, "stroke-dasharray": "3 3" });
  add("text", { x: X(g.now) + 3, y: 10, class: "vol-ax", fill: "var(--chart-accent)" }, `${t("hoje", "today")} ${num(g.now, 1)}%`);
  const step = (hi - lo) / 5;
  for (let i = 0; i <= 5; i++) add("text", { x: X(lo + i * step), y: H - 4, "text-anchor": "middle", class: "vol-ax" }, `${num(lo + i * step, 0)}%`);
  return s;
}

// ------------------------------------------------------------------ VOLS

register({
  name: "VOLS",
  title: ["Estado de volatilidade", "Vol State"],
  needsSecurity: true,
  tails: YEARS.map((y) => y[0]),
  usage: "<TICKER> VOLS [3Y|5Y|10Y|20Y]",
  examples: ["PRIO3 VOLS", "IBOV.IDX VOLS", "BTC VOLS"],
  help: [
    "Estado de volatilidade a partir do GARCH(1,1): Calmo (σ abaixo do percentil 50 da própria história), Transição (p50–p85) e Estresse (acima de p85), limiares de toda a janela. Espaço de fase σ_t × σ_{t+1} colorido pelo estado, número grande com ΔD-1, σ∞, α+β e meia-vida, matriz de transição empírica P(R_{t+1}|R_t) com duração esperada, e a linha do tempo colorida: clique ou arraste para rever uma data (replay); Esc volta para hoje.",
    "Volatility state from GARCH(1,1): Calm (σ below the 50th percentile of its own history), Transition (p50–p85) and Stress (above p85), thresholds over the whole window. Phase space σ_t × σ_{t+1} coloured by state, big number with ΔD-1, σ∞, α+β and half-life, empirical transition matrix P(R_{t+1}|R_t) with expected duration, and the coloured timeline: click or drag to replay a date; Esc returns to now.",
  ],
  async render(v) {
    const years = yearsOf(v.ctx.tails);
    v.tool.replaceChildren(...yearChips(v, years));
    loading(v, "brapi / COTAHIST / Tiingo");
    try {
      const d = await api(`/api/vols/${encodeURIComponent(v.ctx.security!)}?${qs({ years })}`, { signal: v.signal });
      renderVols(v, d);
    } catch (e) {
      showError(v, e);
    }
  },
});

function renderVols(v: View, d: any) {
  const n = d.vol.length as number;
  const vol = d.vol as number[], st = d.state as number[], dates = d.dates as string[];
  const p = d.params;
  let at: number | null = null;          // replay index; null = now (last)
  const cur = () => at ?? n - 1;

  // ---- right column
  const live = el("span", { class: "vols-live" });
  const big = el("span", { class: "vol-big" });
  const chip = el("span", { class: "vols-chip" });
  const delta = el("div", { class: "vols-delta" });
  const matrix = el("div", { class: "vols-matrix" });
  const side = el("div", { class: "vols-side" },
    el("div", { class: "vols-row" }, el("span", { class: "cap" }, t("ESTADO · GARCH", "STATE · GARCH")), live),
    el("div", { class: "vols-bigrow" }, big, chip),
    delta,
    el("div", { class: "vols-trio" },
      kpi("σ∞", `${num(p.sigma_inf, 1)}%`, "uncond.", t("Vol incondicional (longo prazo)", "Unconditional (long-run) vol")),
      kpi("α+β", num(p.persistence, 3), "persist.", t("Persistência da variância", "Variance persistence")),
      kpi("HALF", days(p.half_life), t("meia-vida", "half-life"), t("Pregões para um choque na variância cair à metade", "Sessions for a variance shock to halve"))),
    el("div", { class: "cap keep", style: { marginTop: "10px" } }, "P(R", el("sub", {}, "t+1"), " | R", el("sub", {}, "t"), ")"),
    matrix,
    durTable(d),
    el("div", { class: "vol-note" }, t(d.rule.pt, d.rule.en)));

  // ---- phase space
  const lo = Math.min(...vol), hi = Math.max(...vol);
  const pad = (hi - lo) * 0.04 || 1;
  const a0 = lo - pad, a1 = hi + pad;
  const phase = canvasBox(v, "vols-canvas", (ctx, w, h) => {
    const L = 34, B = 18, T = 6, R = 8;
    const S = Math.min(w - L - R, h - T - B);
    const X = (x: number) => L + ((x - a0) / (a1 - a0)) * S, Y = (y: number) => T + S - ((y - a0) / (a1 - a0)) * S;
    ctx.strokeStyle = cssVar("--border-strong");
    ctx.strokeRect(L, T, S, S);
    ctx.font = canvasFont();
    ctx.fillStyle = cssVar("--chart-axis");
    for (let i = 0; i <= 4; i++) {
      const x = a0 + ((a1 - a0) * i) / 4;
      ctx.textAlign = "center"; ctx.fillText(num(x, 0), X(x), T + S + 12);
      ctx.textAlign = "right"; ctx.fillText(num(x, 0), L - 4, Y(x) + 3);
    }
    ctx.setLineDash([3, 3]);
    ctx.strokeStyle = cssVar("--chart-axis");
    ctx.beginPath(); ctx.moveTo(X(a0), Y(a0)); ctx.lineTo(X(a1), Y(a1)); ctx.stroke();
    for (const q of [d.thresholds.p50, d.thresholds.p85]) {
      ctx.beginPath(); ctx.moveTo(X(q), T); ctx.lineTo(X(q), T + S); ctx.moveTo(L, Y(q)); ctx.lineTo(L + S, Y(q)); ctx.stroke();
    }
    ctx.setLineDash([]);
    const cols = [0, 1, 2].map((i) => withAlpha(stateColor(i), 0.6));
    for (const [x, y, s] of d.phase as [number, number, number][]) {
      ctx.fillStyle = cols[s];
      ctx.fillRect(X(x) - 1.2, Y(y) - 1.2, 2.4, 2.4);
    }
    // Trail of the last 20 sessions up to the chosen date, and the point itself.
    const i = cur();
    if (i >= 1) {
      ctx.strokeStyle = withAlpha(ink(), 0.55);
      ctx.lineWidth = 1;
      ctx.beginPath();
      for (let k = Math.max(1, i - 20); k <= i; k++) {
        const px = X(vol[k - 1]), py = Y(vol[k]);
        if (k === Math.max(1, i - 20)) ctx.moveTo(px, py); else ctx.lineTo(px, py);
      }
      ctx.stroke();
      ctx.fillStyle = stateColor(st[i]);
      ctx.beginPath(); ctx.arc(X(vol[i - 1]), Y(vol[i]), 4.5, 0, Math.PI * 2); ctx.fill();
      ctx.strokeStyle = ink(); ctx.lineWidth = 1.5; ctx.stroke();
    }
    ctx.fillStyle = cssVar("--chart-axis");
    ctx.textAlign = "left";
    ctx.fillText("σ_t →", L + S - 34, T + S - 4);
    ctx.save(); ctx.translate(L + 10, T + 30); ctx.rotate(-Math.PI / 2); ctx.fillText("σ_t+1 →", 0, 0); ctx.restore();
  });
  const legendItems = [0, 1, 2].map((i) => el("span", {}, el("i", { style: { background: stateVar(i) } }), stateName(i)));
  const phaseBox = el("div", { class: "vols-phase" },
    el("div", { class: "cap keep" }, t("ESPAÇO DE FASE · σ", "PHASE SPACE · σ"), el("sub", {}, "t"), " × σ", el("sub", {}, "t+1")),
    phase.cv, el("div", { class: "vols-legend" }, ...legendItems));

  // ---- timeline
  const tlDate = el("span", { class: "vols-tl-date" });
  const tl = canvasBox(v, "vols-tl-canvas", (ctx, w, h) => {
    const strip = 12, top = strip + 4, bottom = 14;
    const bw = w / n;
    for (let i = 0; i < n; i++) { ctx.fillStyle = stateColor(st[i]); ctx.fillRect(i * bw, 0, Math.ceil(bw), strip); }
    const Y = (x: number) => top + (1 - (x - lo) / (hi - lo || 1)) * (h - top - bottom);
    ctx.strokeStyle = violet();
    ctx.lineWidth = 1;
    ctx.beginPath();
    vol.forEach((x, i) => (i ? ctx.lineTo((i + 0.5) * bw, Y(x)) : ctx.moveTo(0.5 * bw, Y(x))));
    ctx.stroke();
    ctx.font = canvasFont();
    ctx.fillStyle = cssVar("--chart-axis");
    ctx.textAlign = "center";
    let lastYear = "";
    const minGap = 40;
    let lastX = -minGap;
    dates.forEach((dt, i) => {
      const y = dt.slice(0, 4);
      if (y !== lastYear) {
        lastYear = y;
        const x = i * bw;
        if (x - lastX >= minGap && x > 12) { ctx.fillText(y, x, h - 2); lastX = x; }
      }
    });
    const x = (cur() + 0.5) * bw;
    ctx.strokeStyle = at == null ? withAlpha(ink(), 0.35) : ink();
    ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, h - bottom); ctx.stroke();
  });
  tl.cv.style.cursor = "crosshair";
  const idxAt = (e: PointerEvent) => {
    const r = tl.cv.getBoundingClientRect();
    return Math.max(0, Math.min(n - 1, Math.floor(((e.clientX - r.left) / r.width) * n)));
  };
  let dragging = false;
  tl.cv.addEventListener("pointerdown", (e) => { dragging = true; tl.cv.setPointerCapture(e.pointerId); root.focus({ preventScroll: true }); go(idxAt(e)); });
  tl.cv.addEventListener("pointermove", (e) => { if (dragging) go(idxAt(e)); });
  tl.cv.addEventListener("pointerup", () => { dragging = false; });
  tl.cv.addEventListener("pointercancel", () => { dragging = false; });
  const timeline = el("div", { class: "vols-tl" },
    el("div", { class: "vols-row" }, el("span", { class: "cap" }, t("TIMELINE · CLIQUE/ARRASTE = REPLAY", "TIMELINE · CLICK/DRAG = REPLAY")), tlDate),
    tl.cv);

  // Esc (focus is in the panel after a timeline click) leaves the replay; other keys go on to the shell.
  const root = el("div", { class: "vols-root", tabindex: "-1" }, phaseBox, side, timeline);
  root.addEventListener("keydown", (e) => { if (e.key === "Escape" && at != null) { e.preventDefault(); e.stopPropagation(); go(null); } });
  fill(v.body, root);

  function paintSide() {
    const i = cur();
    big.replaceChildren(num(vol[i], 2), el("span", { class: "vol-unit" }, "%"));
    chip.textContent = stateName(st[i]);
    chip.style.background = stateVar(st[i]);
    big.style.color = stateVar(st[i]);
    live.replaceChildren(at == null
      ? el("span", { class: "vols-dot", title: t("Estado no último fechamento disponível (dados diários, não em tempo real)", "State at the latest available close (daily data, not real time)") }, "● ", t("ÚLTIMO FECHAMENTO", "LATEST CLOSE"))
      : el("button", { class: "chip", title: "Esc", onclick: () => go(null) }, `REPLAY ${date(dates[i])} · Esc`));
    delta.replaceChildren(el("span", { class: "muted" }, at == null ? t("agora ", "now ") : `${date(dates[i])} `),
      "ΔD-1 ", el("span", { class: i && vol[i] - vol[i - 1] > 0 ? "down" : "up" }, i ? pp(vol[i] - vol[i - 1]) : "—"),
      el("span", { class: "muted" }, `  · p50 ${num(d.thresholds.p50, 1)}% · p85 ${num(d.thresholds.p85, 1)}%`));
    tlDate.textContent = date(dates[i]);
    const ini = [0, 1, 2].map((k) => stateName(k)[0]);   // C/T/E (pt) · C/T/S (en)
    fill(matrix, el("span"), ...ini.map((h, j) => el("span", { class: "vols-mh", style: { color: stateVar(j) } }, h)),
      ...[0, 1, 2].flatMap((r) => [
        el("span", { class: "vols-mh", style: { color: stateVar(r) } }, ini[r]),
        ...[0, 1, 2].map((c) => {
          const pr = d.probs[r][c] as number | null;
          // cell fill: the target state's colour, stronger with the probability; text on --on-heat once the fill is dense
          return el("span", { class: `vols-cell${r === st[i] ? " cur" : ""}${pr != null && pr >= 0.5 ? " dense" : ""}`,
            style: { background: pr == null ? "transparent" : withAlpha(stateVar(c), 0.12 + 0.75 * pr) },
            title: t(`${stateName(r)} → ${stateName(c)}: ${d.counts[r][c]} transições`, `${stateName(r)} → ${stateName(c)}: ${d.counts[r][c]} transitions`) },
            pr == null ? "—" : num(pr * 100, 0), el("small", {}, "%"));
        }),
      ]));
  }
  function go(i: number | null) {
    at = i == null || i >= n - 1 ? null : i;
    paintSide();
    phase.redraw();
    tl.redraw();
  }
  go(null);

  v.setExport(() => ({ name: `${d.ticker}_VOLS`, header: ["date", "garch_vol_pct", "state"],
    rows: dates.map((dt, i) => [dt, vol[i], STATE_NAMES[st[i]][0]]) }));
  v.status({ source: `${d.source} · GARCH(1,1)`, event: d.as_of, base: t(`janela ${d.years} anos desde ${date(d.first)}`, `${d.years}-year window from ${date(d.first)}`),
             ...sourceBadge(d.source, d.computed_at, 60 * 24) });
}

function durTable(d: any): HTMLElement {
  return el("table", { class: "grid vol-tbl vols-dur" },
    el("thead", {}, el("tr", {}, el("th", {}, t("Estado", "State")), el("th", { class: "n" }, t("Tempo", "Time")),
      el("th", { class: "n", title: t("1 / (1 − p_ii)", "1 / (1 − p_ii)") }, t("Dur. esperada", "Exp. duration")),
      el("th", { class: "n", title: t("Média das sequências observadas", "Mean observed spell") }, t("Média obs.", "Mean obs.")))),
    el("tbody", {}, ...d.states.map((s: any, i: number) => el("tr", {},
      el("td", {}, el("i", { class: "vols-sw", style: { background: stateVar(i) } }), stateName(i)),
      el("td", { class: "n" }, `${num(s.share, 0)}%`),
      el("td", { class: "n" }, days(s.expected_duration)),
      el("td", { class: "n" }, days(s.mean_spell))))),
    el("caption", { class: "vol-note" }, t(`sequência atual: ${d.current_spell} pregões em ${stateName(d.current)}`, `current spell: ${d.current_spell} sessions in ${stateName(d.current)}`)));
}
