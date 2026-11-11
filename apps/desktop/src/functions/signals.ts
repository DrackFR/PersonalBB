// RRG (relative rotation), CORM (clustered correlation matrix), ANOM (abnormal moves) and DRAW (drawdown / stress
// signal). Worker: rrg.py, corrmap.py, anomalies.py, drawsignal.py. Layouts after references/nofiting-2026-10-31:
// RRG uses the four-quadrant canvas of "Ciclos Globais" (19, 21: dim quadrant names in the corners, axes crossing at
// the centre), CORM the blue correlation cells of 19, DRAW the "Alerta de Queda" widget of 19 (score over time).
import { LineSeries, type IChartApi, type ISeriesApi, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register, withMarket } from "../command";
import { big, date, num, pct, signClass, t } from "../format";
import { load } from "../state";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sparkline, table, tableExport, type Col } from "../ui";
import { onThemeChange } from "../design/theme";
import { cssVar, makeChart } from "./charts";
import { mainListName, watchListTickers } from "./launchpad";
import "./signals.css";

const NS = "http://www.w3.org/2000/svg";
const svgEl = (tag: string, attrs: Record<string, string | number> = {}, text?: string) => {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
  if (text != null) e.textContent = text;
  return e;
};
const signed = (x: number | null | undefined, d = 1) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const shortId = (s: string) => s.replace(/\.(US|CRYPTO|CR)$/, "").replace(/-USD$/, "");
const gap = () => el("span", { style: { width: "8px" } });
/** Crosshair time back to the ISO date the series were given (business-day objects or strings). */
const isoOf = (tm: Time | undefined): string | undefined => {
  if (tm == null) return undefined;
  if (typeof tm === "string") return tm;
  if (typeof tm === "number") return new Date(tm * 1000).toISOString().slice(0, 10);
  return `${tm.year}-${String(tm.month).padStart(2, "0")}-${String(tm.day).padStart(2, "0")}`;
};

/** Universe from the tails: '@LIST' (a W list), typed tickers, or the main W list. Option tokens are skipped by `isOpt`. */
function universe(tails: string[], isOpt: (x: string) => boolean): { tickers: string[]; label: string; typed: string[] } {
  const rest = tails.filter((x) => !isOpt(x));
  const at = rest.find((x) => x.startsWith("@"));
  if (at) {
    const name = at.slice(1) || mainListName();
    return { tickers: watchListTickers(name), label: `@${name}`, typed: [at] };
  }
  const out: string[] = [];
  for (let i = 0; i < rest.length; i++) {
    const [id, used] = withMarket(rest[i], rest[i + 1]);
    if (!out.includes(id)) out.push(id);
    i += used;
  }
  if (out.length) return { tickers: out, label: out.join(" "), typed: out };
  return { tickers: watchListTickers(mainListName()), label: `@${mainListName()}`, typed: [] };
}
const listNames = () => [mainListName(), ...Object.keys(load<Record<string, string[]>>("pbb.lists", {}))];

/** Source box for the toolbar: tickers or @LIST; Enter re-renders with the option tails kept. */
function sourceInput(v: View, value: string, isOpt: (x: string) => boolean, placeholder: [string, string]) {
  const input = el("input", { class: "wide sg-src", value, placeholder: t(...placeholder),
    title: t("Tickers separados por espaço ou @LISTA do W", "Space-separated tickers or a W @LIST") }) as HTMLInputElement;
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") v.retail([...input.value.trim().toUpperCase().split(/\s+/).filter(Boolean), ...v.ctx.tails.filter(isOpt)]);
  });
  const lists = el("select", { class: "dark-select sg-sel", title: t("Listas do W", "W lists"),
    onchange: (e: Event) => { const x = (e.target as HTMLSelectElement).value; if (x) v.retail([`@${x}`, ...v.ctx.tails.filter(isOpt)]); } },
    el("option", { value: "" }, t("listas W…", "W lists…")), ...listNames().map((n) => el("option", { value: n }, n)));
  return [input, lists];
}
const chips = (v: View, opts: [string, string][], cur: string, group: string[], dflt?: string) =>
  opts.map(([tail, lab]) => el("button", { class: `chip ${tail === cur ? "on" : ""}`,
    onclick: () => v.retail([...v.ctx.tails.filter((x) => !group.includes(x)), ...(tail === dflt ? [] : [tail])]) }, lab));

// ================================================================== RRG
const RRG_TAILS = ["T4", "T8", "T12", "T26"];
// Colours are tokens: quadrant hues from the meaning colours, the securities from --series-1…8 (then the same hues
// mixed toward the text colour). SVG and CSS read the var() themselves, so a theme change needs no repaint.
const Q_COL: Record<string, string> = { leading: "var(--up)", weakening: "var(--warn)", lagging: "var(--down)", improving: "var(--accent)" };
const seriesVar = (i: number) => (i < 8 ? `var(--series-${i + 1})` : `color-mix(in srgb, var(--series-${(i % 8) + 1}) 62%, var(--text-primary))`);
/** Re-renders the screen when the theme changes: its lightweight-charts were built with the old colours. */
const repaintOnTheme = (v: View) => v.onDispose(onThemeChange(() => v.retail(v.ctx.tails)));

register({
  name: "RRG",
  title: ["Gráfico de rotação relativa", "Relative rotation graph"],
  tails: [...RRG_TAILS, "D", "W", "TOP", "VS"],
  usage: "RRG [@LISTA | TICKER …] [TOP] [W|D] [T4|T8|T12|T26] [VS <BENCHMARK>]",
  help: [
    "Rotação relativa contra um benchmark (padrão Ibovespa): eixo x = RS-Ratio (força relativa normalizada, 100 = em linha com o benchmark), eixo y = RS-Momentum (aceleração dessa força). Quadrantes: Líder (forte e acelerando), Enfraquecendo (forte, desacelerando), Atrasado (fraco e desacelerando), Melhorando (fraco, acelerando); a rotação típica é no sentido horário. Cada ativo mostra a cauda das últimas N semanas (T8 padrão). Aproximação aberta (a fórmula JdK é proprietária): RS = 100·preço/benchmark; RS-Ratio = 100 + z-escore do RS em 14 períodos; RS-Momentum = 100 + z-escore da variação do RS-Ratio em 14 períodos. Semanal (W, padrão; última semana pode estar incompleta) ou diário (D). Universo: lista do W (@LISTA), tickers digitados ou TOP (15 ações mais negociadas da B3 hoje). Clique num ponto para abrir o CHART.",
    "Relative rotation against a benchmark (default Ibovespa): x axis = RS-Ratio (normalised relative strength, 100 = in line with the benchmark), y axis = RS-Momentum (its acceleration). Quadrants: Leading (strong, accelerating), Weakening (strong, slowing), Lagging (weak, slowing), Improving (weak, accelerating); rotation is typically clockwise. Each security shows the tail of the last N weeks (T8 default). Open approximation (the JdK formula is proprietary): RS = 100·price/benchmark; RS-Ratio = 100 + z-score of RS over 14 periods; RS-Momentum = 100 + z-score of the RS-Ratio change over 14 periods. Weekly (W, default; the last week may be incomplete) or daily (D). Universe: a W list (@LIST), typed tickers or TOP (today's 15 most traded B3 stocks). Click a point to open CHART.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const vsAt = tails.indexOf("VS");
    const bench = vsAt >= 0 ? tails[vsAt + 1] : undefined;
    const isOpt = (x: string) => RRG_TAILS.includes(x) || x === "D" || x === "W" || x === "TOP" || x === "VS" || (bench != null && x === bench);
    const freq = tails.includes("D") ? "D" : "W";
    const tailTok = tails.find((x) => RRG_TAILS.includes(x)) ?? "T8";
    const top = tails.includes("TOP");
    const u = universe(tails, isOpt);
    const benchInput = el("input", { class: "sg-bench", value: bench ?? "", placeholder: "IBOV",
      title: t("Benchmark (padrão ^BVSP / Ibovespa). Ex.: BOVA11, SMAL11, SPY US", "Benchmark (default ^BVSP / Ibovespa). E.g. BOVA11, SMAL11, SPY US") }) as HTMLInputElement;
    benchInput.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      const base = vsAt >= 0 ? [...tails.slice(0, vsAt), ...tails.slice(vsAt + 2)] : tails;
      const p = benchInput.value.trim().toUpperCase().split(/\s+/);
      v.retail(p[0] ? [...base, "VS", withMarket(p[0], p[1])[0]] : base);
    });
    v.tool.replaceChildren(
      ...sourceInput(v, u.typed.join(" "), isOpt, ["tickers ou @LISTA (vazio = W)", "tickers or @LIST (empty = W)"]),
      el("button", { class: `chip ${top ? "on" : ""}`, title: t("Somar as 15 ações mais negociadas da B3 hoje", "Add today's 15 most traded B3 stocks"),
        onclick: () => v.retail(top ? tails.filter((x) => x !== "TOP") : [...tails, "TOP"]) }, "TOP"), gap(),
      ...chips(v, [["W", "1w"], ["D", "1d"]], freq, ["W", "D"], "W"), gap(),
      ...chips(v, RRG_TAILS.map((x) => [x, `${x.slice(1)}${freq === "W" ? t("s", "w") : "d"}`]), tailTok, RRG_TAILS, "T8"), gap(),
      el("span", { class: "sg-lbl" }, "vs"), benchInput);
    const tickers = top && !u.typed.length ? [] : u.tickers;
    if (!tickers.length && !top) return emptyState(v, "Nenhum ativo — adicione tickers ao W, digite-os ou use TOP", "No securities — add tickers to W, type them or use TOP", ["RRG TOP", "RRG PETR4 VALE3 ITUB4 WEGE3 BBAS3"]);
    loading(v, t("preços dos ativos e do benchmark", "security and benchmark prices"));
    try {
      const d = await api(`/api/rrg?${qs({ tickers: tickers.join(",") || undefined, universe: top ? "top" : undefined, bench: bench ?? undefined, freq, tail: tailTok.slice(1) })}`, { signal: v.signal });
      drawRrg(v, d);
    } catch (e) {
      showError(v, e);
    }
  },
});

function drawRrg(v: View, d: any) {
  const items: any[] = d.items.filter((x: any) => x.quadrant);
  const bad: any[] = d.items.filter((x: any) => !x.quadrant);
  const colOf = new Map(items.map((x, i) => [x.ticker, seriesVar(i)]));
  let focus: string | null = null;
  const W = 640, H = 460, P = { l: 46, r: 14, t: 12, b: 34 };
  let mx = 1.5, my = 1.5;
  for (const it of items) for (const p of it.tail) { mx = Math.max(mx, Math.abs(p[1] - 100)); my = Math.max(my, Math.abs(p[2] - 100)); }
  mx *= 1.12; my *= 1.12;
  const X = (x: number) => P.l + ((x - (100 - mx)) / (2 * mx)) * (W - P.l - P.r);
  const Y = (y: number) => P.t + (1 - (y - (100 - my)) / (2 * my)) * (H - P.t - P.b);
  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, class: "sg-rrg" }) as SVGSVGElement;
  const cx = X(100), cy = Y(100);
  const quad = (x: number, y: number, w: number, h: number, key: string) =>
    svg.append(svgEl("rect", { x, y, width: w, height: h, fill: Q_COL[key], "fill-opacity": 0.07 }));
  quad(cx, P.t, W - P.r - cx, cy - P.t, "leading");
  quad(cx, cy, W - P.r - cx, H - P.b - cy, "weakening");
  quad(P.l, cy, cx - P.l, H - P.b - cy, "lagging");
  quad(P.l, P.t, cx - P.l, cy - P.t, "improving");
  const qn = d.quadrants;
  const qlabel = (x: number, y: number, key: string, anchor: string) =>
    svg.append(svgEl("text", { x, y, class: "sg-qname", fill: Q_COL[key], "text-anchor": anchor }, t(qn[key].pt, qn[key].en).toUpperCase()));
  qlabel(W - P.r - 8, P.t + 16, "leading", "end");
  qlabel(W - P.r - 8, H - P.b - 8, "weakening", "end");
  qlabel(P.l + 8, H - P.b - 8, "lagging", "start");
  qlabel(P.l + 8, P.t + 16, "improving", "start");
  // ticks
  for (let k = -4; k <= 4; k++) {
    const vx = 100 + (k * mx) / 4, vy = 100 + (k * my) / 4;
    svg.append(svgEl("text", { x: X(vx), y: H - P.b + 13, class: "sg-tick", "text-anchor": "middle" }, num(vx, 1)));
    svg.append(svgEl("text", { x: P.l - 5, y: Y(vy) + 3, class: "sg-tick", "text-anchor": "end" }, num(vy, 1)));
  }
  svg.append(svgEl("line", { x1: cx, y1: P.t, x2: cx, y2: H - P.b, class: "sg-axis" }));
  svg.append(svgEl("line", { x1: P.l, y1: cy, x2: W - P.r, y2: cy, class: "sg-axis" }));
  svg.append(svgEl("text", { x: (P.l + W - P.r) / 2, y: H - 4, class: "sg-axlab", "text-anchor": "middle" }, "RS-Ratio"));
  svg.append(svgEl("text", { x: 11, y: (P.t + H - P.b) / 2, class: "sg-axlab", "text-anchor": "middle", transform: `rotate(-90 11 ${(P.t + H - P.b) / 2})` }, "RS-Momentum"));
  const layer = svgEl("g");
  svg.append(layer);
  const paint = () => {
    layer.replaceChildren();
    for (const it of items) {
      const col = colOf.get(it.ticker)!;
      const dim = focus != null && focus !== it.ticker;
      const g = svgEl("g", { opacity: dim ? 0.18 : 1, class: "sg-trail" });
      const pts = it.tail.map((p: any) => `${X(p[1]).toFixed(1)},${Y(p[2]).toFixed(1)}`).join(" ");
      g.append(svgEl("polyline", { points: pts, fill: "none", stroke: col, "stroke-width": focus === it.ticker ? 2.4 : 1.5, "stroke-opacity": 0.8 }));
      it.tail.forEach((p: any, i: number) => {
        const last = i === it.tail.length - 1;
        const c = svgEl("circle", { cx: X(p[1]), cy: Y(p[2]), r: last ? 4.5 : 2.2, fill: col, "fill-opacity": last ? 1 : 0.35 + (0.5 * i) / it.tail.length,
          stroke: last ? "var(--bg-panel)" : "none", "stroke-width": 1 });
        c.append(svgEl("title", {}, `${it.ticker} · ${date(p[0])} · RS-Ratio ${num(p[1], 2)} · RS-Mom ${num(p[2], 2)}`));
        g.append(c);
      });
      const h = it.tail[it.tail.length - 1];
      g.append(svgEl("text", { x: X(h[1]) + 6, y: Y(h[2]) - 5, class: "sg-tlab", fill: col }, shortId(it.ticker)));
      g.addEventListener("mouseenter", () => { if (focus == null) g.setAttribute("stroke-width", "2"); });
      g.addEventListener("click", () => v.run(`${it.ticker} CHART`));
      g.style.cursor = "pointer";
      layer.append(g);
    }
  };
  paint();
  const arrow = (deg: number | null) => (deg == null ? "—" : el("span", { class: "sg-arrow", style: { transform: `rotate(${-deg}deg)` } }, "→"));
  const rows = items.map((x) => ({ ...x, q: t(x.quadrant_pt, x.quadrant_en) }));
  const per = d.freq === "W" ? t("sem.", "wks") : t("preg.", "sess.");
  const cols: Col<any>[] = [
    { key: "ticker", label: "Ticker", fmt: (x) => el("span", {}, el("i", { class: "sg-dot", style: { background: colOf.get(x) } }), shortId(x)) },
    { key: "q", label: t("Quadrante", "Quadrant"), fmt: (x, r) => el("span", { class: "sg-qchip", style: { color: Q_COL[r.quadrant], borderColor: Q_COL[r.quadrant] } }, x) },
    { key: "ratio", label: "RS-Ratio", num: true, fmt: (x) => num(x, 2) },
    { key: "momentum", label: "RS-Mom", num: true, fmt: (x) => num(x, 2) },
    { key: "periods_in_quadrant", label: t(`No quadr. (${per})`, `In quadr. (${per})`), num: true, fmt: (x) => num(x, 0) },
    { key: "heading", label: t("Direção", "Heading"), num: true, fmt: (x) => arrow(x), raw: (r) => r.heading },
    { key: "rel_4w", label: t("Rel. 4s", "Rel. 4w"), num: true, fmt: (x) => signed(x), cls: (x) => signClass(x) },
    { key: "rel_13w", label: t("Rel. 13s", "Rel. 13w"), num: true, fmt: (x) => signed(x), cls: (x) => signClass(x) },
    { key: "rel_52w", label: t("Rel. 52s", "Rel. 52w"), num: true, fmt: (x) => signed(x), cls: (x) => signClass(x) },
  ];
  const tbl = table(rows, cols, { sortable: true, onRow: (r) => { focus = focus === r.ticker ? null : r.ticker; paint(); } });
  fill(v.body, el("div", { class: "sg-root" },
    el("div", { class: "sg-rrg-wrap" }, svg),
    el("div", { class: "sect" }, t(`${items.length} ativos vs ${d.bench_label} — clique na linha para destacar, no ponto para abrir o CHART`,
                                   `${items.length} securities vs ${d.bench_label} — click a row to highlight, a point to open CHART`)),
    tbl,
    bad.length ? el("div", { class: "note" }, `${t("Sem RRG", "No RRG")}: ${bad.map((x) => `${x.ticker} (${x.error})`).join("; ")}`) : null,
    ...d.notes.map((n: string) => el("div", { class: "note" }, n)),
    el("div", { class: "note" }, t(d.rule.pt, d.rule.en))));
  v.subtitle(`vs ${d.bench_label} · ${d.freq === "W" ? t("semanal", "weekly") : t("diário", "daily")}`);
  v.setExport(() => tableExport(`rrg_${d.bench}_${d.freq}`, rows, cols));
  v.status({ source: d.sources.join(" · "), base: `RS ${d.window} · ${t("cauda", "tail")} ${d.tail} · ${d.freq}`, ingested: d.computed_at,
             badge: d.stale ? "stale" : "fresh", badgeText: d.stale ? t("cache antigo", "old cache") : t("calculado", "computed") });
}

// ================================================================== CORM
const C_PERIODS = ["6M", "1Y", "2Y", "3Y", "5Y"];
const C_FREQ: [string, string, string][] = [["D", "Diário", "Daily"], ["W", "Semanal", "Weekly"], ["M", "Mensal", "Monthly"]];
const LINKS: [string, string, string, string][] = [["AVG", "average", "Média", "Average"], ["SINGLE", "single", "Simples", "Single"],
  ["COMPLETE", "complete", "Completa", "Complete"]];
const ROLL_WIN: Record<string, number> = { D: 63, W: 26, M: 12 };
/** Diverging cell colour (reference 13): --heat-up for ρ > 0, --heat-down for ρ < 0, stronger with |ρ|; the diagonal is blank. */
const corrMix = (x: number) => Math.round(18 + 82 * Math.min(1, Math.abs(x)));
const corrFill = (x: number | null) => (x == null ? "var(--bg-hover)"
  : `color-mix(in srgb, var(${x >= 0 ? "--heat-up" : "--heat-down"}) ${corrMix(x)}%, var(--bg-panel))`);
const corrInk = (x: number | null) => (x != null && corrMix(x) >= 62 ? "var(--on-heat)" : "var(--text-primary)");

register({
  name: "CORM",
  title: ["Matriz de correlação (agrupada)", "Correlation matrix (clustered)"],
  tails: [...C_PERIODS, "D", "W", "M", ...LINKS.map((l) => l[0])],
  usage: "CORM [@LISTA | TICKER …] [6M|1Y|2Y|3Y|5Y] [D|W|M] [AVG|SINGLE|COMPLETE]",
  help: [
    "Mapa de calor da correlação de Pearson dos retornos (fechamentos ajustados, datas comuns a cada par) de uma lista — W (@LISTA) ou tickers digitados, até 40 —, no período e frequência escolhidos. Linhas e colunas seguem a ordem de um agrupamento hierárquico (distância √(½(1 − ρ)); ligação média, simples ou completa), com o dendrograma à esquerda: blocos azuis = ativos que andam juntos. Clique numa célula para ver a correlação móvel do par abaixo (a mesma do CORR A B). CORR com 3+ tickers mostra a matriz sem agrupamento.",
    "Heatmap of the Pearson correlation of returns (adjusted closes, common dates per pair) of a list — W (@LIST) or typed tickers, up to 40 — over the chosen period and frequency. Rows and columns follow a hierarchical clustering order (distance √(½(1 − ρ)); average, single or complete linkage), with the dendrogram on the left: blue blocks = securities that move together. Click a cell for the pair's rolling correlation below (the same as CORR A B). CORR with 3+ tickers shows the unclustered matrix.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const isOpt = (x: string) => C_PERIODS.includes(x) || ["D", "W", "M"].includes(x) || LINKS.some((l) => l[0] === x);
    const period = tails.find((x) => C_PERIODS.includes(x)) ?? "1Y";
    const freq = tails.find((x) => ["D", "W", "M"].includes(x)) ?? "D";
    const link = LINKS.find((l) => tails.includes(l[0])) ?? LINKS[0];
    const u = universe(tails, isOpt);
    v.tool.replaceChildren(...sourceInput(v, u.typed.join(" "), isOpt, ["tickers ou @LISTA (vazio = W)", "tickers or @LIST (empty = W)"]),
      ...chips(v, C_PERIODS.map((p) => [p, p]), period, C_PERIODS, "1Y"), gap(), ...chips(v, C_FREQ.map((f) => [f[0], t(f[1], f[2])]), freq, ["D", "W", "M"], "D"), gap(),
      el("span", { class: "sg-lbl" }, t("ligação", "linkage")), ...chips(v, LINKS.map((l) => [l[0], t(l[2], l[3])]), link[0], LINKS.map((l) => l[0]), "AVG"));
    if (u.tickers.length < 2) return emptyState(v, "Informe ao menos 2 ativos (ou uma lista do W com 2+)", "Give at least 2 securities (or a W list with 2+)", ["CORM PETR4 VALE3 ITUB4 BBDC4 WEGE3 BRENT USDBRL"]);
    loading(v, t("preços", "prices"));
    try {
      const d = await api(`/api/corm?${qs({ tickers: u.tickers.join(","), period, freq, method: link[1] })}`, { signal: v.signal });
      drawCorm(v, d, period, freq);
    } catch (e) {
      showError(v, e);
    }
  },
});

function drawCorm(v: View, d: any, period: string, freq: string) {
  const n: number = d.names.length;
  const order: number[] = d.order;
  const lab = (i: number) => shortId(d.labels[i]);
  const cs = Math.max(16, Math.min(42, Math.floor(560 / n)));
  const dendW = 90, labW = 70, top = 64;
  const W = dendW + labW + n * cs + 4, H = top + n * cs + 4;
  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, class: "sg-corm" }) as SVGSVGElement;
  const x0 = dendW + labW;
  // dendrogram (root on the left; leaves at x = dendW)
  const maxH = Math.max(1e-9, ...d.merges.map((m: any) => m[2]));
  const cy = new Map<number, number>();
  const cxm = new Map<number, number>();
  order.forEach((leaf, k) => { cy.set(leaf, top + k * cs + cs / 2); cxm.set(leaf, dendW - 2); });
  const hx = (h: number) => 4 + (dendW - 6) * (1 - h / maxH);
  d.merges.forEach((m: any, k: number) => {
    const [a, b, h] = m;
    const ya = cy.get(a)!, yb = cy.get(b)!, xa = cxm.get(a)!, xb = cxm.get(b)!, x = hx(h);
    svg.append(svgEl("path", { d: `M${xa},${ya}H${x}V${yb}H${xb}`, class: "sg-dend" }));
    cy.set(n + k, (ya + yb) / 2);
    cxm.set(n + k, x);
  });
  // labels and cells
  const ps: PairState = { seq: 0, ctl: null, chart: null, series: [], head: el("div", {}), chartBox: el("div", { class: "sg-pair-chart", style: { display: "none" } }) };
  const sel = el("div", { class: "sg-pair" }, ps.head, ps.chartBox);
  let picked: SVGRectElement | null = null;
  order.forEach((i, r) => {
    svg.append(svgEl("text", { x: x0 - 4, y: top + r * cs + cs / 2 + 3.5, class: "sg-clab", "text-anchor": "end" }, lab(i)));
    const tx = x0 + r * cs + cs / 2;
    svg.append(svgEl("text", { x: tx, y: top - 5, class: "sg-clab", transform: `rotate(-50 ${tx} ${top - 5})` }, lab(i)));
    order.forEach((j, c) => {
      const x = d.matrix[i][j];
      const rect = svgEl("rect", { x: x0 + c * cs, y: top + r * cs, width: cs - 1, height: cs - 1, rx: 2, fill: i === j ? "none" : corrFill(x), class: "sg-cell" }) as SVGRectElement;
      rect.append(svgEl("title", {}, `${lab(i)} × ${lab(j)}: ρ ${x == null ? "—" : num(x, 3)} · ${d.obs[i][j]} ${t("retornos", "returns")}`));
      if (i !== j) rect.addEventListener("click", () => {
        picked?.classList.remove("on");
        rect.classList.add("on");
        picked = rect;
        pair(v, ps, d.names[i], d.names[j], period, freq);
      });
      svg.append(rect);
      if (cs >= 26 && x != null && i !== j) svg.append(svgEl("text", { x: x0 + c * cs + cs / 2, y: top + r * cs + cs / 2 + 3.5, class: "sg-cval", fill: corrInk(x), "text-anchor": "middle" },
        num(x, 2).replace(/^0/, "").replace(/^-0/, "-")));
    });
  });
  const s = d.summary;
  const kv = (k: string, val: string, title?: string) => el("div", { class: "sg-kv", title }, el("span", {}, k), el("b", {}, val));
  const side = el("div", { class: "sg-side" },
    el("div", { class: "sg-card" }, el("div", { class: "sg-h" }, t("RESUMO", "SUMMARY")),
      kv(t("ρ médio (fora da diagonal)", "mean ρ (off-diagonal)"), num(s.mean, 2)),
      kv(t("par mais correlacionado", "most correlated pair"), s.max ? `${shortId(s.max.a)} × ${shortId(s.max.b)} ${num(s.max.corr, 2)}` : "—"),
      kv(t("par menos correlacionado", "least correlated pair"), s.min ? `${shortId(s.min.a)} × ${shortId(s.min.b)} ${num(s.min.corr, 2)}` : "—"),
      kv(t("pares com ρ", "pairs with ρ"), String(s.pairs)),
      kv(t("ligação", "linkage"), d.method)),
    el("div", { class: "sg-legend" }, el("span", {}, "−1"), el("i", { class: "sg-grad" }), el("span", {}, "+1")));
  fill(v.body, el("div", { class: "sg-root" },
    el("div", { class: "sg-corm-top" }, el("div", { class: "sg-corm-wrap" }, svg), side),
    el("div", { class: "sect" }, t("Correlação móvel do par — clique numa célula", "Pair rolling correlation — click a cell")),
    sel,
    Object.keys(d.errors).length ? el("div", { class: "note" }, `${t("Sem dados", "No data")}: ${Object.entries(d.errors).map(([k, e]) => `${k} (${e})`).join("; ")}`) : null,
    el("div", { class: "note" }, t(d.rule.pt, d.rule.en), ` ${t("Desde", "Since")} ${date(d.since)}.`)));
  if (s.max) pair(v, ps, s.max.a, s.max.b, period, freq);
  repaintOnTheme(v);
  v.subtitle(`${n}×${n} · ${period} · ${freq}`);
  v.setExport(() => ({ name: `corm_${period}_${freq}`, header: ["", ...order.map(lab)], rows: order.map((i) => [lab(i), ...order.map((j) => d.matrix[i][j])]) }));
  v.status({ source: d.sources.join(" · "), base: t("retornos simples, fechamento ajustado", "simple returns, adjusted closes"), badge: "fresh", badgeText: `${n}×${n}` });
}

/** CORM's pair view: one chart for the panel's lifetime (series swapped in place) and a request sequence, so a slower
 *  older response never overwrites the pair that was clicked last. */
interface PairState {
  seq: number;
  ctl: AbortController | null;
  chart: IChartApi | null;
  series: ISeriesApi<"Line">[];
  head: HTMLElement;
  chartBox: HTMLElement;
}

async function pair(v: View, st: PairState, a: string, b: string, period: string, freq: string) {
  const my = ++st.seq;
  st.ctl?.abort();
  const ctl = new AbortController();
  st.ctl = ctl;
  v.signal.addEventListener("abort", () => ctl.abort(), { once: true });
  const message = (node: HTMLElement) => { st.head.replaceChildren(node); st.chartBox.style.display = "none"; };
  message(el("div", { class: "sg-muted" }, t(`carregando ${a} × ${b}…`, `loading ${a} × ${b}…`)));
  try {
    const d = await api(`/api/corr/pair?${qs({ a, b, period, freq, window: ROLL_WIN[freq] })}`, { signal: ctl.signal });
    if (my !== st.seq) return;
    if (!d.rolling?.length) {
      message(el("div", { class: "sg-muted" }, (d.notes ?? []).join(" · ") || t("sem correlação móvel", "no rolling correlation")));
      return;
    }
    const ci = d.ci95 ? ` [${num(d.ci95[0], 2)} ; ${num(d.ci95[1], 2)}]` : "";
    st.head.replaceChildren(
      el("div", { class: "sg-pair-h" }, el("b", {}, `${shortId(a)} × ${shortId(b)}`),
        ` · ρ ${num(d.corr, 2)}${ci} · ${t("janela", "window")} ${d.window} · n ${d.n} · `,
        el("button", { class: "chip", onclick: () => v.run(`CORR ${a} ${b} ${period} ${freq}`) }, t("abrir CORR", "open CORR"))));
    st.chartBox.style.display = "";
    const c = st.chart ?? (st.chart = makeChart(v, st.chartBox));
    for (const x of st.series) c.removeSeries(x);
    const line = c.addSeries(LineSeries, { color: cssVar("--chart-accent"), lineWidth: 2, priceLineVisible: false });
    line.setData(d.rolling.filter((p: any) => p.corr != null).map((p: any) => ({ time: p.date as Time, value: p.corr })));
    const zero = c.addSeries(LineSeries, { color: cssVar("--text-muted"), lineWidth: 1, lineStyle: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
    zero.setData([{ time: d.rolling[0].date as Time, value: 0 }, { time: d.rolling[d.rolling.length - 1].date as Time, value: 0 }]);
    st.series = [line, zero];
    c.timeScale().fitContent();
  } catch (e) {
    if (my !== st.seq || (e as any)?.name === "AbortError") return;
    message(el("div", { class: "err" }, String((e as Error).message ?? e)));
  }
}

// ================================================================== ANOM
const TOPS = ["TOP0", "TOP20", "TOP40", "TOP80"];
const THR: [string, string, number, string, string][] = [
  ["Z", "z", 2.5, "|z| ≥", "|z| ≥"], ["RV", "relvol", 2, "vol. rel. ≥", "rel. vol ≥"],
  ["GAP", "gap", 2, "gap % ≥", "gap % ≥"], ["J", "jump", 2, "σ5/σ60 ≥", "σ5/σ60 ≥"]];
const THR_RX = /^(Z|RV|GAP|J)(\d+(?:\.\d+)?)$/;
const FLAG: Record<string, [string, string, string]> = {
  z_up: ["▲ z", "▲ z", "up"], z_down: ["▼ z", "▼ z", "down"], volume: ["volume", "volume", "warn"],
  gap_up: ["gap ▲", "gap ▲", "up"], gap_down: ["gap ▼", "gap ▼", "down"], vol_jump: ["salto vol", "vol jump", "warn"],
};

register({
  name: "ANOM",
  title: ["Movimentos anormais", "Abnormal moves"],
  tails: [...TOPS, "ALL"],
  usage: "ANOM [@LISTA | TICKER …] [TOP0|TOP20|TOP40|TOP80] [Z2.5] [RV2] [GAP2] [J2] [ALL]",
  help: [
    "Varredura do último pregão num universo (lista do W ou tickers digitados + as N ações mais negociadas da B3; padrão: W + 40): z-escore do retorno do dia contra a σ dos 60 pregões anteriores, volume financeiro relativo à média de 20 pregões, gap de abertura (contra o fechamento anterior ajustado a proventos) e salto de volatilidade (σ de 5 dias / σ de 60 dias). Sinaliza o que passa dos limites (Z, RV, GAP em %, J — editáveis na barra) e ordena pelo número de sinais e pela magnitude. Ativos sem negócio no último pregão aparecem à parte. Clique na linha para abrir o CHART. Dados com atraso (brapi ~15 min), não tempo real. ALL mostra também os sem sinal.",
    "Scan of the last session over a universe (a W list or typed tickers + the N most traded B3 stocks; default: W + 40): z-score of the day's return against the σ of the previous 60 sessions, traded value relative to the 20-session average, opening gap (against the dividend-adjusted previous close) and volatility jump (5-day σ / 60-day σ). Flags what crosses the thresholds (Z, RV, GAP in %, J — editable in the toolbar) and ranks by number of flags and magnitude. Securities that did not trade in the last session are listed apart. Click a row to open CHART. Delayed data (brapi ~15 min), not real time. ALL also shows unflagged rows.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const isOpt = (x: string) => TOPS.includes(x) || x === "ALL" || THR_RX.test(x);
    const topTok = tails.find((x) => TOPS.includes(x)) ?? "TOP40";
    const all = tails.includes("ALL");
    const thr: Record<string, number> = {};
    for (const [tok, key, dflt] of THR) {
      const hit = tails.map((x) => THR_RX.exec(x)).find((m) => m && m[1] === tok);
      thr[key] = hit ? Number(hit[2]) : dflt;
    }
    const u = universe(tails, isOpt);
    const typedOrW = u.tickers;
    const inputs = THR.map(([tok, key, dflt, pt, en]) => {
      const inp = el("input", { class: "sg-thr", value: String(thr[key]), title: t(pt, en) }) as HTMLInputElement;
      inp.addEventListener("keydown", (e) => {
        if (e.key !== "Enter") return;
        const x = Number(inp.value.replace(",", "."));
        const rest = tails.filter((y) => !(THR_RX.exec(y)?.[1] === tok));
        v.retail(Number.isFinite(x) && x > 0 && x !== dflt ? [...rest, `${tok}${x}`] : rest);
      });
      return el("label", { class: "sg-thr-l" }, el("span", {}, t(pt, en)), inp);
    });
    v.tool.replaceChildren(...sourceInput(v, u.typed.join(" "), isOpt, ["tickers ou @LISTA (vazio = W)", "tickers or @LIST (empty = W)"]),
      ...chips(v, TOPS.map((x) => [x, x === "TOP0" ? t("só lista", "list only") : `+${x.slice(3)}`]), topTok, TOPS, "TOP40"), gap(),
      ...inputs, gap(),
      el("button", { class: `chip ${all ? "on" : ""}`, onclick: () => v.retail(all ? tails.filter((x) => x !== "ALL") : [...tails, "ALL"]) }, t("todos", "all")),
      el("button", { class: "chip", title: t("Recalcular agora (ignora o cache de 10 min)", "Recompute now (skips the 10-minute cache)"), onclick: () => run(true) }, "↻"));
    const run = async (refresh = false) => {
      if (!typedOrW.length && topTok === "TOP0") return emptyState(v, "Universo vazio — adicione tickers ao W ou use TOP20/40/80", "Empty universe — add tickers to W or use TOP20/40/80", ["ANOM TOP40"]);
      loading(v, t("preços do universo (pode levar ~30 s na primeira vez)", "universe prices (may take ~30 s the first time)"));
      try {
        const d = await api(`/api/anom?${qs({ tickers: typedOrW.join(",") || undefined, top: topTok.slice(3), ...thr, refresh: refresh ? 1 : undefined })}`, { signal: v.signal });
        drawAnom(v, d, all);
      } catch (e) {
        showError(v, e);
      }
    };
    await run();
  },
});

function drawAnom(v: View, d: any, all: boolean) {
  const rows: any[] = all ? d.rows : d.rows.filter((r: any) => r.flags.length);
  const flagChip = (f: string) => el("span", { class: `sg-flag ${FLAG[f]?.[2] ?? ""}` }, t(FLAG[f]?.[0] ?? f, FLAG[f]?.[1] ?? f));
  const hot = (x: number | null | undefined, lim: number, abs = true) => (x != null && (abs ? Math.abs(x) : x) >= lim ? "sg-hot" : "");
  const th = d.thresholds;
  const cols: Col<any>[] = [
    { key: "ticker", label: "Ticker", fmt: (x) => el("b", {}, shortId(x)), width: "80px" },
    { key: "name", label: t("Nome", "Name"), fmt: (x) => x ?? "—" },
    { key: "flags", label: t("Sinais", "Flags"), fmt: (x: string[]) => el("span", { class: "sg-flags" }, ...x.map(flagChip)), raw: (r) => r.score },
    { key: "ret", label: t("Retorno", "Return"), num: true, fmt: (x) => signed(x, 2), cls: (x) => signClass(x) },
    { key: "z", label: "z", num: true, fmt: (x) => num(x, 1), cls: (x) => hot(x, th.z), headTitle: t("retorno log / σ dos 60 pregões anteriores", "log return / σ of the previous 60 sessions") },
    { key: "relvol", label: t("Vol. rel.", "Rel. vol"), num: true,
      fmt: (x, r) => (x == null ? "—" : r.provisional ? `${num(x, 1)}× ${t("parcial", "so far")}` : `${num(x, 1)}×`),
      cls: (x, r) => (r.provisional ? "muted" : hot(x, th.relvol, false)),
      title: (r) => (r.provisional ? t("pregão em andamento: volume até agora / média de 20 pregões cheios — sem sinal de volume até o fechamento",
                                       "session in progress: volume so far / mean of 20 full sessions — no volume flag until the close") : undefined) },
    { key: "gap", label: "Gap", num: true, fmt: (x) => signed(x, 2), cls: (x) => hot(x == null ? null : x * 100, th.gap) },
    { key: "jump", label: "σ5/σ60", num: true, fmt: (x) => (x == null ? "—" : `${num(x, 1)}×`), cls: (x) => hot(x, th.jump, false) },
    { key: "sigma60", label: t("σ60 a.a.", "σ60 ann."), num: true, fmt: (x) => pct(x, 0) },
    { key: "traded", label: t("Financeiro", "Traded"), num: true, fmt: (x) => big(x) },
    { key: "spark", label: "20d", fmt: (x: number[]) => sparkline(x, 64, 16), raw: () => null },
  ];
  const tbl = table(rows, cols, { sortable: true, numbered: true, onRow: (r) => v.run(`${r.ticker} CHART`) });
  const n = d.rows.length;
  fill(v.body, el("div", { class: "sg-root" },
    el("div", { class: "sg-anom-h" },
      el("div", { class: "sg-card sg-mini" }, el("div", { class: "sg-h" }, t("PREGÃO", "SESSION")), el("b", {}, date(d.session))),
      el("div", { class: "sg-card sg-mini" }, el("div", { class: "sg-h" }, t("COM SINAL", "FLAGGED")), el("b", {}, `${d.flagged} / ${n}`)),
      el("div", { class: "sg-card sg-mini" }, el("div", { class: "sg-h" }, t("UNIVERSO", "UNIVERSE")), el("b", {}, String(d.universe))),
      el("div", { class: "sg-card sg-mini" }, el("div", { class: "sg-h" }, t("LIMITES", "THRESHOLDS")),
        el("b", {}, `|z| ${th.z} · ${th.relvol}× · gap ${th.gap}% · σ ${th.jump}×`))),
    rows.length ? tbl : el("div", { class: "empty" }, t("Nenhum ativo passou dos limites no último pregão — use 'todos' ou reduza os limites.",
                                                       "No security crossed the thresholds in the last session — use 'all' or lower them.")),
    d.stale.length ? el("div", { class: "note" }, `${t("Fora do último pregão (sem negócio ou fonte atrasada)", "Not on the last session (no trade or provider behind)")}: `,
      d.stale.map((r: any) => `${shortId(r.ticker)} (${date(r.date)})`).join(", ")) : null,
    d.errors.length ? el("div", { class: "note" }, `${t("Sem dados", "No data")}: ${d.errors.map((r: any) => `${r.ticker} (${r.error})`).join("; ")}`) : null,
    ...d.notes.map((x: any) => el("div", { class: "note" }, t(x.pt, x.en))),
    el("div", { class: "note" }, t(d.rule.pt, d.rule.en))));
  v.subtitle(`${date(d.session)} · ${d.flagged} ${t("com sinal", "flagged")}`);
  v.setExport(() => tableExport(`anom_${d.session}`, d.rows, cols.filter((c) => c.key !== "spark")));
  v.status({ source: d.sources.join(" · "), base: t("último pregão; atraso do provedor", "last session; provider delay"), ingested: d.computed_at,
             badge: d.stale_cache ? "stale" : "fresh", badgeText: d.stale_cache ? t("cache antigo", "old cache") : t("calculado", "computed") });
}

// ================================================================== DRAW
const D_YEARS = ["5Y", "10Y", "20Y"];
const D_H = ["H21", "H63", "H126"];
const D_DD = ["DD5", "DD10", "DD20"];
const LEVEL_COL: Record<string, string> = { low: "var(--up)", moderate: "var(--warn)", elevated: "color-mix(in srgb, var(--warn) 50%, var(--down))", high: "var(--down)" };
const scoreCol = (s: number | null | undefined) => (s == null ? "var(--text-muted)" : s >= 75 ? LEVEL_COL.high : s >= 60 ? LEVEL_COL.elevated : s >= 40 ? LEVEL_COL.moderate : LEVEL_COL.low);

register({
  name: "DRAW",
  title: ["Alerta de queda (sinal de estresse)", "Drawdown alert (stress signal)"],
  tails: [...D_YEARS, ...D_H, ...D_DD],
  usage: "DRAW [TICKER] [5Y|10Y|20Y] [H21|H63|H126] [DD5|DD10|DD20]   (sem ticker: Ibovespa)",
  help: [
    "Sinal composto de estresse 0–100 para o Ibovespa (padrão) ou um ativo, média simples dos componentes disponíveis, cada um transparente: volatilidade GARCH (percentil expansivo), probabilidade filtrada do HMM estar em Baixa ou Crash, momento de 3 meses (percentil do retorno, invertido), spread high-yield dos EUA (FRED BAMLH0A0HYM2, percentil; o FRED só traz ~3 anos) e, para ativos brasileiros, a inclinação da curva DI 5A − 1A (mapa fixo: +50 bp → 0, plano → 50, invertida 50 bp → 100; histórico local curto). Níveis: < 40 baixo, 40–60 moderado, 60–75 elevado, ≥ 75 alto. Abaixo, o histórico do sinal contra as quedas seguintes: queda futura = mínimo dos próximos H pregões (H63 padrão) / preço − 1; evento = queda ≥ DD% (DD10 padrão). Taxa de acerto, lift e cobertura por limiar, por faixa e por episódio. Tudo DENTRO DA AMOSTRA (parâmetros GARCH/HMM com a história inteira; janelas sobrepostas): descreve, não valida uma regra de operação.",
    "Composite 0–100 stress signal for the Ibovespa (default) or a security, a plain average of the available components, each one transparent: GARCH volatility (expanding percentile), filtered HMM probability of the Bear or Crash state, 3-month momentum (percentile of the return, inverted), US high-yield spread (FRED BAMLH0A0HYM2, percentile; FRED only carries ~3 years) and, for Brazilian securities, the DI curve slope 5Y − 1Y (fixed map: +50 bp → 0, flat → 50, inverted 50 bp → 100; short local history). Levels: < 40 low, 40–60 moderate, 60–75 elevated, ≥ 75 high. Below, the signal's history against the following drawdowns: forward drawdown = minimum of the next H sessions (H63 default) / price − 1; event = drop ≥ DD% (DD10 default). Hit rate, lift and coverage by threshold, by bucket and by episode. All IN-SAMPLE (GARCH/HMM parameters see the whole history; overlapping windows): it describes, it does not validate a trading rule.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const isOpt = (x: string) => D_YEARS.includes(x) || D_H.includes(x) || D_DD.includes(x);
    const years = tails.find((x) => D_YEARS.includes(x)) ?? "10Y";
    const h = tails.find((x) => D_H.includes(x)) ?? "H63";
    const dd = tails.find((x) => D_DD.includes(x)) ?? "DD10";
    const rest = tails.filter((x) => !isOpt(x));
    const ticker = rest.length ? withMarket(rest[0], rest[1])[0] : "IBOV";
    const input = el("input", { class: "sg-bench", value: ticker === "IBOV" ? "" : ticker, placeholder: "IBOV",
      title: t("Ativo (vazio = Ibovespa)", "Security (empty = Ibovespa)") }) as HTMLInputElement;
    input.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      const p = input.value.trim().toUpperCase().split(/\s+/);
      v.retail([...(p[0] ? [withMarket(p[0], p[1])[0]] : []), ...tails.filter(isOpt)]);
    });
    v.tool.replaceChildren(input, gap(), ...chips(v, D_YEARS.map((x) => [x, x]), years, D_YEARS, "10Y"), gap(),
      el("span", { class: "sg-lbl" }, t("horizonte", "horizon")), ...chips(v, D_H.map((x) => [x, `${x.slice(1)}d`]), h, D_H, "H63"), gap(),
      el("span", { class: "sg-lbl" }, t("queda", "drop")), ...chips(v, D_DD.map((x) => [x, `${x.slice(2)}%`]), dd, D_DD, "DD10"));
    loading(v, t("preços, GARCH, HMM, FRED e curva DI", "prices, GARCH, HMM, FRED and DI curve"));
    try {
      const d = await api(`/api/draw?${qs({ ticker, years: parseInt(years), h: h.slice(1), dd: dd.slice(2) })}`, { signal: v.signal });
      drawDraw(v, d);
    } catch (e) {
      showError(v, e);
    }
  },
});

function drawDraw(v: View, d: any) {
  const lv = d.level;
  const col = lv ? LEVEL_COL[lv.key] : "var(--text-muted)";
  const unitFmt = (c: any) => {
    if (c.value == null) return "—";
    if (c.key === "vol") return `${num(c.value, 1)}% a.a.`;
    if (c.key === "hmm") return `${num(c.value, 0)}%`;
    if (c.key === "momentum") return `${c.value > 0 ? "+" : ""}${num(c.value, 1)}% 3m`;
    if (c.key === "credit") return `${num(c.value, 2)} pp OAS`;
    if (c.key === "curve") return `${c.value > 0 ? "+" : ""}${num(c.value, 0)} bp`;
    return num(c.value, 2);
  };
  const detail = (c: any) => {
    if (c.key === "vol" && c.detail) return t({ calm: "Calmo", transition: "Transição", stress: "Estresse" }[c.detail.state as string] ?? "", c.detail.state);
    if (c.key === "hmm" && c.detail) return `${t("regime filtrado", "filtered regime")}: ${c.detail.current} ${pct(c.detail.current_prob, 0)}`;
    return "";
  };
  const comp = (c: any) => c.available
    ? el("div", { class: "sg-comp" },
        el("div", { class: "sg-comp-h" }, el("span", {}, t(c.pt, c.en)), el("b", { style: { color: scoreCol(c.score) } }, c.score == null ? "—" : num(c.score, 0))),
        el("div", { class: "sg-bar" }, el("i", { style: { width: `${Math.max(0, Math.min(100, c.score ?? 0))}%`, background: scoreCol(c.score) } })),
        el("div", { class: "sg-comp-s" }, el("span", {}, unitFmt(c)), el("span", {}, `${detail(c)} ${c.as_of ? `· ${date(c.as_of)}` : ""}`)))
    : el("div", { class: "sg-comp off" },
        el("div", { class: "sg-comp-h" }, el("span", {}, t(c.pt, c.en)), el("b", {}, "—")),
        el("div", { class: "sg-comp-s" }, el("span", { title: c.error }, `${t("indisponível", "unavailable")}: ${c.error}`)));
  const card = el("div", { class: "sg-card sg-alert" },
    el("div", { class: "sg-h" }, t("ALERTA DE QUEDA", "DRAWDOWN ALERT"), el("span", { class: "sg-hint" }, ` · ${d.label}`)),
    el("div", { class: "sg-big" },
      el("span", { class: "sg-score", style: { color: col } }, d.score == null ? "—" : num(d.score, 0), el("small", {}, "/100")),
      lv ? el("span", { class: "sg-lvl", style: { color: col, borderColor: col } }, t(lv.pt, lv.en).toUpperCase()) : null),
    el("div", { class: "sg-sub" }, t(`em ${date(d.as_of)} · ${d.used_now.length} componentes`, `on ${date(d.as_of)} · ${d.used_now.length} components`)),
    ...d.components.map(comp));
  // history chart: score (left, 0–100) and price (right)
  const box = el("div", { class: "chart-box" });
  const legend = el("div", { class: "chart-legend" }, t("sinal 0–100 (azul) · preço (cinza) · limiar 70", "signal 0–100 (blue) · price (grey) · threshold 70"));
  const chartWrap = el("div", { class: "sg-draw-chart" }, el("div", { class: "chart-wrap" }, legend, box));
  // evaluation tables
  const ev = d.eval;
  const epBy = new Map((ev.episodes ?? []).map((e: any) => [e.threshold, e]));
  const thRows = (ev.thresholds ?? []).map((x: any) => ({ ...x, ep: epBy.get(x.threshold) }));
  const thCols: Col<any>[] = [
    { key: "threshold", label: t("Sinal ≥", "Signal ≥"), num: true, fmt: (x) => num(x, 0) },
    { key: "signals", label: t("Dias", "Days"), num: true, fmt: (x) => num(x, 0) },
    { key: "hit_rate", label: t("Acerto", "Hit rate"), num: true, fmt: (x) => pct(x, 1), headTitle: t("P(queda ≥ DD nos próximos H pregões | sinal ≥ limiar)", "P(drop ≥ DD within H sessions | signal ≥ threshold)") },
    { key: "lift", label: "Lift", num: true, fmt: (x) => (x == null ? "—" : `${num(x, 2)}×`), cls: (x) => (x == null ? "" : x > 1 ? "up" : "down"), headTitle: t("acerto / taxa base", "hit rate / base rate") },
    { key: "coverage", label: t("Cobertura", "Coverage"), num: true, fmt: (x) => pct(x, 0), headTitle: t("parcela dos dias com evento em que o sinal estava acima do limiar", "share of event days with the signal above the threshold") },
    { key: "ep", label: t("Episódios", "Episodes"), num: true, fmt: (x) => (x ? `${x.hits}/${x.episodes}` : "—"), raw: (r) => r.ep?.episodes,
      headTitle: t(`início de sinal após ${d.horizon} pregões sem sinal; acertos / episódios`, `signal start after ${d.horizon} sessions without one; hits / episodes`) },
  ];
  const bkCols: Col<any>[] = [
    { key: "lo", label: t("Faixa", "Bucket"), fmt: (x, r) => `${x}–${r.hi}` },
    { key: "n", label: t("Dias", "Days"), num: true, fmt: (x) => num(x, 0) },
    { key: "hit_rate", label: t("Acerto", "Hit rate"), num: true, fmt: (x) => pct(x, 1) },
    { key: "mean_fdd", label: t("Queda futura média", "Mean fwd drawdown"), num: true, fmt: (x) => signed(x, 1), cls: (x) => signClass(x) },
  ];
  const evalBox = el("div", { class: "sg-eval" },
    el("div", { class: "sg-card" }, el("div", { class: "sg-h" }, t(`ACERTO POR LIMIAR · queda ≥ ${d.dd}% em ${d.horizon} pregões`, `HIT RATE BY THRESHOLD · drop ≥ ${d.dd}% within ${d.horizon} sessions`)),
      el("div", { class: "sg-sub" }, t(`taxa base ${pct(ev.base_rate, 1)} (${ev.events ?? 0} de ${ev.n} dias)`, `base rate ${pct(ev.base_rate, 1)} (${ev.events ?? 0} of ${ev.n} days)`)),
      table(thRows, thCols)),
    el("div", { class: "sg-card" }, el("div", { class: "sg-h" }, t("POR FAIXA DO SINAL", "BY SIGNAL BUCKET")), table(ev.buckets ?? [], bkCols)));
  fill(v.body, el("div", { class: "sg-root" },
    el("div", { class: "sg-draw-top" }, card, chartWrap),
    el("div", { class: "sect" }, t("Histórico do sinal × quedas seguintes (dentro da amostra)", "Signal history × subsequent drawdowns (in-sample)")),
    evalBox,
    ...d.notes.map((x: any) => el("div", { class: "note" }, t(x.pt, x.en))),
    el("div", { class: "note" }, t(
      `Dentro da amostra: os parâmetros GARCH e HMM usam toda a história; os percentis são expansivos (sem olhar o futuro), mas janelas de ${d.horizon} pregões se sobrepõem e não são independentes. O sinal composto só existe a partir de ${date(d.first_score)}; as taxas de acerto usam só os dias com volatilidade, HMM e momento presentes (desde ${date(d.eval_start ?? d.first_score)}); a composição muda quando um componente começa (crédito ~3 anos, curva DI curta). Não é recomendação nem regra validada.`,
      `In-sample: GARCH and HMM parameters use the whole history; percentiles are expanding (no look-ahead), but ${d.horizon}-session windows overlap and are not independent. The composite exists from ${date(d.first_score)}; hit rates use only days with volatility, HMM and momentum all present (from ${date(d.eval_start ?? d.first_score)}); its make-up changes when a component starts (credit ~3 years, short DI curve). Not advice nor a validated rule.`))));
  const c = makeChart(v, box);
  const hist: any[] = d.history;
  const sc = c.addSeries(LineSeries, { color: cssVar("--chart-accent"), lineWidth: 2, priceScaleId: "left", priceLineVisible: false,
    autoscaleInfoProvider: () => ({ priceRange: { minValue: 0, maxValue: 100 } }) });
  sc.setData(hist.filter((r) => r[1] != null).map((r) => ({ time: r[0] as Time, value: r[1] })));
  sc.createPriceLine({ price: 70, color: cssVar("--down"), lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: "" });
  const px = c.addSeries(LineSeries, { color: cssVar("--text-muted"), lineWidth: 1, priceLineVisible: false });
  px.setData(hist.map((r) => ({ time: r[0] as Time, value: r[2] })));
  c.priceScale("left").applyOptions({ visible: true, borderColor: cssVar("--border") });
  c.timeScale().fitContent();
  const base = legend.textContent ?? "";
  const byDate = new Map(hist.map((r) => [r[0], r]));
  c.subscribeCrosshairMove((p) => {
    const tm = isoOf(p.time);
    const r = tm ? byDate.get(tm) : undefined;
    if (!r) { legend.textContent = base; return; }
    legend.replaceChildren(`${date(r[0])} · ${t("sinal", "signal")} `, el("b", { style: { color: scoreCol(r[1]) } }, r[1] == null ? "—" : num(r[1], 0)),
      ` · ${num(r[2])} · ${t("queda futura", "fwd drawdown")} ${r[3] == null ? "—" : `${num(r[3], 1)}%`} · ${r[4]} ${t("comp.", "comp.")}`);
  });
  repaintOnTheme(v);
  v.subtitle(`${d.label} · ${d.score == null ? "—" : num(d.score, 0)} ${lv ? t(lv.pt, lv.en) : ""}`);
  v.setExport(() => ({ name: `draw_${d.ticker}`, header: ["date", "signal", "close", "fwd_drawdown_pct", "components", ...Object.keys(d.components_history)],
    rows: hist.map((r, i) => [r[0], r[1], r[2], r[3], r[4], ...Object.values(d.components_history).map((xs: any) => xs[i])]) }));
  v.status({ source: [d.source, ...d.components.filter((x: any) => x.available && x.source).map((x: any) => x.source)].join(" · "),
             base: `${d.years}A · H${d.horizon} · DD${d.dd}%`, ingested: d.computed_at,
             badge: d.stale ? "stale" : "fresh", badgeText: d.stale ? t("cache antigo", "old cache") : t("calculado", "computed") });
}
