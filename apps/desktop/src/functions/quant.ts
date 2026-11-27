// PORTOPT: portfolio optimisation (min variance, max Sharpe, risk parity, equal weight) with the efficient frontier.
// BTST: back-test of a periodically rebalanced portfolio (fixed, optimised or screened weights) with costs.
// FACT: monthly long–short factor returns (MOM, LOWVOL, SMB, VALUE, EP) on B3 stocks — today's liquid list or a
//       point-in-time universe with delisted names (CVM cadastro + FCA; prices from brapi and imported COTAHIST).
import { LineSeries, type Time } from "lightweight-charts";
import { api, post, qs } from "../api";
import { MARKETS, register, withMarket } from "../command";
import { big, date, num, pct, signClass, t } from "../format";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { pageTabs } from "../screen";
import { makeChart } from "./charts";
import { renderConstrained } from "./portopt-cvx";
import { card, kpiCard, swatch as sw, themeChart } from "./portfolio";
import "./portopt.css";
// Layout of reference 3: KPI cards, chart cards and table cards (portfolio.ts helpers, portopt.css); every colour is a
// token — CSS var() strings in the DOM and SVG, resolved by themeChart for the charts (repainted on theme change).

const signed = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
/** A KPI card (was a summary chip): label, value coloured by `cls`, the same tooltip. */
const chip = (label: string, val: string, cls = "", title?: string) => kpiCard(label, val, null, cls, title);
const gap = () => el("span", { class: "tb-gap" });
const lbl = (text: string) => el("span", { class: "cap" }, text);
/** A table (or any content) in a card with a caps title. */
const sec = (title: string, ...body: (HTMLElement | null)[]) => card(title, null, ...body);
/** Method colour tokens, in method order. */
const COLORS = ["--series-2", "--series-1", "--series-4", "--series-3", "--series-5", "--series-6", "--series-8"];
const pctFmt = { type: "custom" as const, formatter: (x: number) => `${num(x, 1)}%`, minMove: 0.01 };
const methodName = (id: string) => ({
  MINVAR: t("Mín. variância", "Min variance"), MAXSHARPE: t("Máx. Sharpe", "Max Sharpe"), RP: t("Paridade de risco", "Risk parity"),
  EW: t("Pesos iguais", "Equal weight"), CURRENT: t("Carteira atual", "Current portfolio"), USER: t("Pesos informados", "Typed weights"),
  DY: t("Tela DY 12m", "DY 12m screen"), MOM: t("Tela momento 12-1", "Momentum 12-1 screen"),
  VALUE: t("Tela valor (B/P)", "Value screen (B/P)"), EP: t("Tela lucro/preço (E/P)", "Earnings-yield screen (E/P)"),
} as Record<string, string>)[id] ?? id;

/** Point-in-time coverage: members per CVM on each date, how many have prices, and the COTAHIST years to import. */
function coverageBlock(v: View, cov: any[], cot: { years: Record<string, number>; suggest: number[] } | null | undefined, dateKey = "date") {
  if (!cov?.length) return [];
  const cols: Col<any>[] = [
    { key: dateKey, label: t("Data", "Date"), fmt: (x) => date(x) },
    { key: "members", label: t("Listadas (CVM)", "Listed (CVM)"), num: true,
      headTitle: t("Empresas registradas na CVM com ações listadas na data (cadastro + FCA), inclusive as que saíram depois",
                   "Companies registered at CVM with shares listed on the date (cadastro + FCA), including those that left later") },
    { key: "priced", label: t("Com preço", "Priced"), num: true, headTitle: t("Um fechamento nos 10 dias até a data (brapi ou COTAHIST)", "A close in the 10 days to the date (brapi or COTAHIST)") },
    { key: "cover", label: t("Cobertura", "Coverage"), num: true, raw: (r) => (r.members ? (r.priced - (r.orphans ?? 0)) / r.members : null),
      fmt: (_, r) => (r.members ? pct(Math.max(0, r.priced - (r.orphans ?? 0)) / r.members, 0) : "—"),
      headTitle: t("Listadas com preço ÷ listadas (sem as órfãs do COTAHIST)", "Listed with a price ÷ listed (COTAHIST orphans excluded)") },
    { key: "orphans", label: t("Só COTAHIST", "COTAHIST only"), num: true, headTitle: t("Tickers do COTAHIST sem empresa CVM identificada (prefixo do ISIN desconhecido)", "COTAHIST tickers with no CVM company matched (unknown ISIN prefix)") },
    { key: "universe", label: t("No universo", "In universe"), num: true },
    { key: "missing", label: t("Sem preço", "No price"), num: true },
  ];
  const last = cov.find((c) => c.missing_sample?.length);   // rows come newest first
  const sug = cot?.suggest ?? [];
  const have = Object.keys(cot?.years ?? {}).sort();
  return [
    sec(t("Cobertura ponto-no-tempo (empresas listadas × com preço)", "Point-in-time coverage (listed companies × priced)"), table(cov, cols)),
    el("div", { class: "note" },
      sug.length
        ? t(`Para cobrir empresas que saíram da bolsa, importe o COTAHIST anual da B3 (download manual: COTAHIST_A${sug[0]}.ZIP …) dos anos ${sug.join(", ")} com IMPORT. `,
            `To cover companies that left the exchange, import B3's yearly COTAHIST (manual download: COTAHIST_A${sug[0]}.ZIP …) for ${sug.join(", ")} with IMPORT. `)
        : t("COTAHIST importado cobre o período. ", "Imported COTAHIST covers the period. "),
      have.length ? t(`Anos de COTAHIST já importados: ${have.join(", ")}. `, `COTAHIST years already imported: ${have.join(", ")}. `) : "",
      last ? t(`Sem preço em ${date(last[dateKey])}: ${last.missing_sample.join(", ")}${last.missing > last.missing_sample.length ? " …" : ""}.`,
               `No price on ${date(last[dateKey])}: ${last.missing_sample.join(", ")}${last.missing > last.missing_sample.length ? " …" : ""}.`) : "",
      " ", el("button", { class: "chip", onclick: () => v.run("IMPORT") }, t("Importar COTAHIST…", "Import COTAHIST…"))),
  ];
}

// The panel-local rules (.quant-svg, .quant-num, .quant-best, .quant-legend) live in portopt.css.
function ensureStyle() { /* kept for the callers; styles come from portopt.css */ }

/** Security ids among tails (market tokens folded in: "AAPL US" → AAPL.US), skipping the function's own tokens. */
function tickersIn(tails: string[], isOption: (x: string) => boolean): string[] {
  const out: string[] = [];
  for (let i = 0; i < tails.length; i++) {
    const x = tails[i];
    if (isOption(x) || MARKETS[x] || !/^\^?[A-Z0-9][A-Z0-9.\-]*$/.test(x)) continue;
    const [id, used] = withMarket(x, tails[i + 1]);
    i += used;
    if (!out.includes(id)) out.push(id);
  }
  return out;
}

const numTail = (tails: string[], prefix: string) => {
  const m = tails.map((x) => x.match(new RegExp(`^${prefix}(\\d+(?:[.,]\\d+)?)$`))).find(Boolean);
  return m ? m[1].replace(",", ".") : undefined;
};

function numInput(value: string | undefined, placeholder: string, title: string, onEnter: (x: string) => void) {
  const inp = el("input", { class: "field num quant-num", value: value ?? "", placeholder, title }) as HTMLInputElement;
  inp.addEventListener("keydown", (e) => { if (e.key === "Enter") onEnter(inp.value.trim().replace(",", ".")); });
  return inp;
}

/** A line-chart card: `title` and the legend in its header; `color` is a token name ("--series-1"). */
function lineChart(v: View, title: string, height: number, series: { name: string; color: string; dates: string[]; values: (number | null)[]; width?: number; style?: number }[]) {
  const box = el("div", { class: "chart-box" });
  const legend = el("span", { class: "pf-legend" }, ...series.map((s) => el("span", {}, sw(s.color), s.name)));
  const area = card(title, legend, el("div", { class: "pf-chart", style: { height: `${height}px` } }, el("div", { class: "chart-wrap" }, box)));
  const draw = () => {
    const chart = makeChart(v, box);
    const painted: [any, string][] = [];
    for (const s of series) {
      const x = chart.addSeries(LineSeries, { lineWidth: (s.width ?? 2) as any, lineStyle: s.style ?? 0, priceLineVisible: false, priceFormat: pctFmt });
      x.setData(s.dates.flatMap((d, i) => (s.values[i] == null ? [] : [{ time: d as Time, value: s.values[i]! * 100 }])));
      painted.push([x, s.color]);
    }
    themeChart(v, chart, painted);
    chart.timeScale().fitContent();
  };
  return { area, draw };
}

// ------------------------------------------------------------------ PORTOPT

const WINDOWS = ["1Y", "2Y", "3Y", "5Y"];

/** Risk (x) × return (y) chart: frontier, assets, methods and the capital market line from the CDI. */
function frontierChart(d: any, colorOf: (id: string) => string): SVGSVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const W = 640, H = 300, L = 52, R = 12, T = 12, B = 34;
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("class", "quant-svg");
  const add = (tag: string, attrs: Record<string, string | number>, text?: string) => {
    const e = document.createElementNS(ns, tag);
    for (const [k, val] of Object.entries(attrs)) e.setAttribute(k, String(val));
    if (text != null) e.textContent = text;
    svg.append(e);
    return e;
  };
  const pts = [...d.frontier.map((p: any) => [p.vol, p.ret]), ...d.assets.map((a: any) => [a.vol, a.mu]),
               ...d.methods.map((m: any) => [m.vol, m.ret]), [0, d.rf]];
  const xs = pts.map((p: number[]) => p[0]), ys = pts.map((p: number[]) => p[1]);
  const x0 = 0, x1 = Math.max(...xs) * 1.08 || 1;
  const y0 = Math.min(0, ...ys) - 0.02, y1 = Math.max(...ys) + 0.03;
  const X = (x: number) => L + ((x - x0) / (x1 - x0)) * (W - L - R);
  const Y = (y: number) => T + ((y1 - y) / (y1 - y0)) * (H - T - B);
  // colours as CSS (style), so the chart follows the theme without a repaint
  const grid = "stroke: var(--chart-grid)", muted = "var(--text-muted)", line = "var(--chart-line)";
  const step = (span: number) => [0.02, 0.05, 0.1, 0.2, 0.25, 0.5].find((s) => span / s <= 8) ?? 1;
  const sy = step(y1 - y0), sx = step(x1 - x0);
  for (let k = Math.ceil(y0 / sy); k * sy <= y1; k++) {  // integer multiples: no "-0%" from float drift
    const y = k * sy;
    add("line", { x1: L, x2: W - R, y1: Y(y), y2: Y(y), style: grid });
    add("text", { x: L - 4, y: Y(y) + 3, class: "ax", "text-anchor": "end" }, pct(k === 0 ? 0 : y, 0));
  }
  for (let k = 0; k * sx <= x1; k++) {
    const x = k * sx;
    add("line", { x1: X(x), x2: X(x), y1: T, y2: H - B, style: grid });
    add("text", { x: X(x), y: H - B + 13, class: "ax", "text-anchor": "middle" }, pct(x, 0));
  }
  add("text", { x: (L + W - R) / 2, y: H - 4, class: "ax", "text-anchor": "middle" }, t("volatilidade anual →", "annual volatility →"));
  add("text", { x: 10, y: T + 8, class: "ax" }, t("retorno a.a.", "return p.a."));
  const ms = d.methods.find((m: any) => m.id === "MAXSHARPE");
  if (ms && ms.vol > 0) {  // capital market line: CDI → tangency, extended
    const slope = (ms.ret - d.rf) / ms.vol;
    add("line", { x1: X(0), y1: Y(d.rf), x2: X(x1), y2: Y(d.rf + slope * x1), style: `stroke: ${muted}`, "stroke-dasharray": "4 3", "stroke-width": 1 });
  }
  add("circle", { cx: X(0), cy: Y(d.rf), r: 3, style: "fill: var(--series-2)" });
  add("text", { x: X(0) + 5, y: Y(d.rf) - 4, class: "ax", style: "fill: var(--series-2)" }, "CDI");
  add("polyline", { points: d.frontier.map((p: any) => `${X(p.vol)},${Y(p.ret)}`).join(" "), fill: "none", style: `stroke: ${line}`, "stroke-width": 2 });
  for (const a of d.assets) {
    add("circle", { cx: X(a.vol), cy: Y(a.mu), r: 2.5, style: `fill: ${muted}` });
    add("text", { x: X(a.vol) + 4, y: Y(a.mu) + 3, class: "ax" }, a.ticker.replace(/\.(US|CRYPTO)$/, ""));
  }
  for (const m of d.methods) {
    add("rect", { x: X(m.vol) - 4, y: Y(m.ret) - 4, width: 8, height: 8, style: `fill: ${colorOf(m.id)}; stroke: var(--bg-panel)`, "stroke-width": 0.5 })
      .append(Object.assign(document.createElementNS(ns, "title"), { textContent: `${poName(m.id)}: ${pct(m.ret, 1)} · ${pct(m.vol, 1)}` }));
  }
  return svg;
}

// PORTOPT additions (worker optimiser.py): HRP, Black–Litterman with a views editor, minimum semivariance / CVaR /
// CDaR and the discrete allocation in lots. Options live in the tails so a command reproduces the screen:
// WARD (linkage), BLMCAP (prior), V:<view> (one per view), CASH<n>, FRAC, M:<method> (allocation's method).
const PO_FLAGS = ["WARD", "SINGLE", "BLMCAP", "BLEQ", "FRAC"];
const PO_MORE_COLORS = ["--series-7", "--accent", "--warn", "--mnemonic", "--text-secondary", "--text-muted"];
const BTST_OK = ["MINVAR", "MAXSHARPE", "RP", "EW", "CURRENT"];
const PO_NAMES: Record<string, [string, string]> = {
  HRP: ["Paridade hierárquica (HRP)", "Hierarchical risk parity"], BL: ["Black–Litterman", "Black–Litterman"],
  SEMIV: ["Mín. semivariância", "Min semivariance"], CVAR: ["Mín. CVaR 95%", "Min CVaR 95%"], CDAR: ["Mín. CDaR 95%", "Min CDaR 95%"],
};
const poName = (id: string) => (PO_NAMES[id] ? t(...PO_NAMES[id]) : methodName(id));

interface PoOpts { linkage: "SINGLE" | "WARD"; prior: "EQ" | "MCAP"; views: string[]; cash?: string; frac: boolean; focus?: string }
interface PoView { kind: "abs" | "rel"; a: string; b: string; q: string; conf: string }

function poOptions(tails: string[]): PoOpts {
  return {
    linkage: tails.includes("WARD") ? "WARD" : "SINGLE",
    prior: tails.includes("BLMCAP") ? "MCAP" : "EQ",
    views: tails.filter((x) => x.startsWith("V:")).map((x) => x.slice(2)),
    cash: tails.map((x) => /^CASH(\d+(?:[.,]\d+)?)$/.exec(x)?.[1]).find(Boolean)?.replace(",", "."),
    frac: tails.includes("FRAC"),
    focus: tails.find((x) => x.startsWith("M:"))?.slice(2),
  };
}

function poTails(o: PoOpts): string[] {
  return [...(o.linkage === "WARD" ? ["WARD"] : []), ...(o.prior === "MCAP" ? ["BLMCAP"] : []), ...o.views.map((x) => `V:${x}`),
          ...(o.cash ? [`CASH${o.cash}`] : []), ...(o.frac ? ["FRAC"] : []), ...(o.focus ? [`M:${o.focus}`] : [])];
}

const parseView = (s: string): PoView => {
  const m = /^([^=]+)=([-\d.]+)(?:@([\d.]+))?$/.exec(s) ?? [];
  const lhs = m[1] ?? "";
  const rel = /[<>]/.exec(lhs);
  const [a, b] = rel ? lhs.split(rel[0]) : [lhs, ""];
  return rel && rel[0] === "<" ? { kind: "rel", a: b, b: a, q: m[2] ?? "", conf: m[3] ?? "50" }
    : { kind: rel ? "rel" : "abs", a, b, q: m[2] ?? "", conf: m[3] ?? "50" };
};
const viewToken = (v: PoView) => `${v.a}${v.kind === "rel" ? `>${v.b}` : ""}=${v.q}@${v.conf}`;

/** Views editor: one line per view (absolute / relative, assets, return % p.a., confidence %), applied to the tails. */
function viewsEditor(tickers: string[], views: string[], apply: (tokens: string[]) => void): HTMLElement {
  const rows: PoView[] = views.map(parseView);
  const host = el("div", { class: "po-views" });
  const sel = (opts: [string, string][], val: string, on: (x: string) => void) => {
    const s = el("select", { class: "field sm po-sel", onchange: (e: Event) => on((e.target as HTMLSelectElement).value) },
      ...opts.map(([k, label]) => el("option", { value: k, selected: k === val }, label))) as HTMLSelectElement;
    return s;
  };
  const inp = (val: string, ph: string, on: (x: string) => void, title: string) => {
    const i = el("input", { class: "field sm num po-in", value: val, placeholder: ph, title }) as HTMLInputElement;
    i.addEventListener("input", () => on(i.value.trim().replace(",", ".")));
    return i;
  };
  const assets = tickers.map((x): [string, string] => [x, x.replace(/\.(US|CRYPTO)$/, "")]);
  const draw = () => {
    host.replaceChildren(
      ...rows.map((r, i) => el("div", { class: "po-view" },
        sel([["abs", t("absoluta", "absolute")], ["rel", t("relativa", "relative")]], r.kind, (x) => { r.kind = x as PoView["kind"]; if (r.kind === "rel" && !r.b) r.b = tickers.find((k) => k !== r.a) ?? ""; draw(); }),
        sel(assets, r.a, (x) => { r.a = x; }),
        r.kind === "rel" ? el("span", { class: "po-lbl" }, t("supera", "beats")) : el("span", { class: "po-lbl" }, t("rende", "returns")),
        r.kind === "rel" ? sel(assets, r.b, (x) => { r.b = x; }) : null,
        r.kind === "rel" ? el("span", { class: "po-lbl" }, t("por", "by")) : null,
        inp(r.q, "%", (x) => { r.q = x; }, t("Retorno anual (%)", "Annual return (%)")), el("span", { class: "po-lbl" }, t("% a.a., confiança", "% p.a., confidence")),
        inp(r.conf, "50", (x) => { r.conf = x; }, t("Confiança (1–100%)", "Confidence (1–100%)")), el("span", { class: "po-lbl" }, "%"),
        el("button", { class: "chip", title: t("Remover", "Remove"), onclick: () => { rows.splice(i, 1); draw(); } }, "✕"))),
      el("div", { class: "po-view" },
        el("button", { class: "chip", onclick: () => { rows.push({ kind: "abs", a: tickers[0], b: "", q: "", conf: "50" }); draw(); } }, t("+ visão", "+ view")),
        el("button", { class: "chip on", onclick: () => apply(rows.filter((r) => r.a && r.q !== "" && !isNaN(Number(r.q)) && (r.kind === "abs" || (r.b && r.b !== r.a))).map(viewToken)) },
          t("Aplicar visões", "Apply views"))));
  };
  draw();
  return host;
}

function portoptExtras(d: any, po: PoOpts, colorOf: (id: string) => string, go: (o: Partial<PoOpts>) => void): HTMLElement[] {
  const swatch = (id: string) => el("span", {}, el("span", { class: "pf-sw", style: { color: colorOf(id) } }, "■"), poName(id));
  const dn = d.downside;
  // ---- tail risk of every method
  const tCols: Col<any>[] = [
    { key: "id", label: t("Método", "Method"), fmt: (x) => swatch(x), raw: (r) => r.id },
    { key: "cvar", label: `CVaR ${pct(dn.beta, 0)} ${t("diário", "daily")}`, num: true, fmt: (x) => pct(x, 2),
      headTitle: t("Perda média nos piores (1−β) dias da janela", "Mean loss on the worst (1−β) days of the window") },
    { key: "cdar", label: `CDaR ${pct(dn.beta, 0)}`, num: true, fmt: (x) => pct(x, 1),
      headTitle: t("Média das maiores (1−β) quedas desde o pico (retorno acumulado simples)", "Mean of the largest (1−β) drawdowns from peak (simple cumulative return)") },
    { key: "mdd", label: t("Queda máx.", "Max DD"), num: true, fmt: (x) => pct(x, 1) },
    { key: "semidev", label: t("Semidesvio a.a.", "Semidev p.a."), num: true, fmt: (x) => pct(x, 1), headTitle: t("√(média de min(r, 0)²) × √252", "√(mean min(r, 0)²) × √252") },
    { key: "vol", label: t("Vol. a.a.", "Vol p.a."), num: true, fmt: (x) => pct(x, 1) },
  ];
  // ---- Black–Litterman
  const bl = d.bl;
  const blRows = d.tickers.map((tk: string) => ({ ticker: tk, prior_w: bl.prior_w[tk], hist: d.assets.find((a: any) => a.ticker === tk)?.mu,
    pi: bl.pi[tk], post: bl.post[tk], w: d.methods.find((m: any) => m.id === "BL")?.weights[tk] }));
  const blCols: Col<any>[] = [
    { key: "ticker", label: "Ticker" },
    { key: "prior_w", label: t("Peso prior", "Prior weight"), num: true, fmt: (x) => pct(x, 1) },
    { key: "hist", label: t("Histórico a.a.", "Historical p.a."), num: true, fmt: (x) => pct(x, 1), cls: (x) => signClass(x) },
    { key: "pi", label: t("Implícito (prior)", "Implied (prior)"), num: true, fmt: (x) => pct(x, 1), headTitle: "rf + δΣw" },
    { key: "post", label: t("A posteriori", "Posterior"), num: true, fmt: (x) => pct(x, 1), cls: (x) => signClass(x) },
    { key: "w", label: t("Peso BL", "BL weight"), num: true, fmt: (x) => (x == null ? "—" : x < 0.0005 ? "·" : pct(x, 1)) },
  ];
  const vCols: Col<any>[] = [
    { key: "text", label: t("Visão", "View") },
    { key: "conf", label: t("Confiança", "Confidence"), num: true, fmt: (x) => pct(x, 0) },
    { key: "q", label: t("Visão a.a.", "View p.a."), num: true, fmt: (x) => pct(x, 1) },
    { key: "implied_prior", label: t("Prior", "Prior"), num: true, fmt: (x) => pct(x, 1) },
    { key: "posterior", label: t("A posteriori", "Posterior"), num: true, fmt: (x) => pct(x, 1) },
  ];
  // ---- discrete allocation
  const focus = d.allocation[po.focus ?? ""] ? po.focus! : (d.allocation.MAXSHARPE ? "MAXSHARPE" : Object.keys(d.allocation)[0]);
  const al = d.allocation[focus];
  const aCols: Col<any>[] = [
    { key: "ticker", label: "Ticker" },
    { key: "target", label: t("Alvo", "Target"), num: true, fmt: (x) => pct(x, 1) },
    { key: "price", label: t("Preço R$", "Price R$"), num: true, fmt: (x) => num(x, 2), title: (r) => d.price_dates?.[r.ticker] },
    { key: "lot", label: t("Lote", "Lot"), num: true, fmt: (x) => num(x, x < 1 ? 4 : 0) },
    { key: "lots", label: t("Lotes", "Lots"), num: true, fmt: (x) => num(x, 0) },
    { key: "shares", label: t("Quantidade", "Quantity"), num: true, fmt: (x) => num(x, x % 1 ? 4 : 0) },
    { key: "value", label: t("Valor R$", "Value R$"), num: true, fmt: (x) => num(x, 2) },
    { key: "weight", label: t("Peso obtido", "Weight achieved"), num: true, fmt: (x) => pct(x, 1) },
    { key: "diff", label: t("Dif. (p.p.)", "Diff (pp)"), num: true, raw: (r) => r.weight - r.target,
      fmt: (_, r) => `${r.weight - r.target > 0 ? "+" : ""}${num((r.weight - r.target) * 100, 2)}`, cls: (_, r) => signClass(r.weight - r.target) },
  ];
  const gapTxt = (x: any) => `${pct(x.value, 3)} (${t("folga", "gap")} ${x.gap.toExponential(1)}, ${x.iterations} ${t("cortes", "cuts")})`;
  return [
    sec(t("Risco de cauda por método (cenários diários históricos)", "Tail risk by method (historical daily scenarios)"), table(d.methods, tCols, { sortable: true })),
    el("div", { class: "note" }, t(
      `Ótimos: CVaR ${gapTxt(dn.cvar)}; CDaR ${gapTxt(dn.cdar)}; semivariância ${dn.semivariance_converged ? "exata (ponto fixo de Estrada)" : "melhor iterado (ciclo)"}. A folga é o valor ótimo menos o limite inferior do LP de cortes: a precisão do resultado.`,
      `Optima: CVaR ${gapTxt(dn.cvar)}; CDaR ${gapTxt(dn.cdar)}; semivariance ${dn.semivariance_converged ? "exact (Estrada fixed point)" : "best iterate (cycle)"}. The gap is the optimum minus the cutting-plane LP lower bound: the result's accuracy.`)),
    sec(t(`Black–Litterman (prior ${bl.prior === "MCAP" ? "valor de mercado" : "pesos iguais"}, δ = ${num(bl.delta, 1)}, τ = ${num(bl.tau, 2)})`,
          `Black–Litterman (${bl.prior === "MCAP" ? "market-cap" : "equal-weight"} prior, δ = ${num(bl.delta, 1)}, τ = ${num(bl.tau, 2)})`),
      viewsEditor(d.tickers, po.views, (views) => go({ views })),
      bl.views.length ? table(bl.views, vCols) : el("div", { class: "note" }, t("Sem visões: a posteriori = retornos implícitos do prior.", "No views: posterior = the prior's implied returns.")),
      d.view_errors?.length ? el("div", { class: "note" }, `${t("Ignoradas", "Ignored")}: ${d.view_errors.join("; ")}`) : null,
      table(blRows, blCols)),
    sec(t(`HRP — ordem quase-diagonal (ligação ${d.hrp.linkage === "ward" ? "Ward" : "simples"})`, `HRP — quasi-diagonal order (${d.hrp.linkage} linkage)`),
      el("div", { class: "po-order" }, ...d.hrp.order.map((x: string, i: number) => el("span", {}, `${i ? "→ " : ""}${x.replace(/\.(US|CRYPTO)$/, "")}`)))),
    sec(t(`Alocação discreta — R$ ${num(d.cash, 0)}${d.frac ? " (fracionário)" : ""}`, `Discrete allocation — R$ ${num(d.cash, 0)}${d.frac ? " (fractional)" : ""}`),
      el("div", { class: "chips po-focus" },
        ...Object.keys(d.allocation).map((id) => el("button", { class: `chip ${id === focus ? "on" : ""}`, onclick: () => go({ focus: id }) }, poName(id)))),
      table(al.rows.filter((r: any) => r.target > 0.0005 || r.lots > 0), aCols, { sortable: true })),
    el("div", { class: "note" }, t(
      `Investido R$ ${num(al.invested, 2)}, sobra R$ ${num(al.leftover, 2)}, erro de peso (RMSE) ${num((al.rmse ?? 0) * 100, 2)} p.p. Lotes: 100 na B3 (FRAC = 1), 1 nos EUA; preço = último fechamento (USD pela PTAX). Guloso: piso de cada alvo e depois um lote por vez no ativo mais abaixo do alvo que caiba no caixa.`,
      `Invested R$ ${num(al.invested, 2)}, left R$ ${num(al.leftover, 2)}, weight error (RMSE) ${num((al.rmse ?? 0) * 100, 2)} pp. Lots: 100 on B3 (FRAC = 1), 1 in the US; price = last close (USD at PTAX). Greedy: floor of each target, then one lot at a time of the asset furthest below target that the cash affords.`)),
  ].filter(Boolean) as HTMLElement[];
}

register({
  name: "PORTOPT",
  aliases: ["OPTM"],
  title: ["Otimização de carteira", "Portfolio optimisation"],
  tails: [...WINDOWS, "LW", "SAMPLE", "CVX"],
  usage: "PORTOPT [TICKER …] [1Y|2Y|3Y|5Y] [CVX] [LW] [MAX<teto%>] [MIN<piso%>] [WARD] [BLMCAP] [V:<visão>…] [CASH<n>] [FRAC] [M:<método>]   (sem tickers: posições do LEDGER)",
  help: [
    "Otimização de carteira só compra (long-only) sobre uma lista de ativos — sem tickers, as posições atuais do LEDGER (com a carteira atual para comparação). Usa retornos diários de retorno total (proventos reinvestidos; ativos em USD convertidos pela PTAX) nas datas em que todos negociaram dentro da janela. Métodos: mínima variância, máximo Sharpe (taxa livre de risco = CDI médio da janela, SGS 12), paridade de risco (contribuições de risco iguais) e pesos iguais. Restrições: teto por ativo (padrão 30%, MAX<n>; elevado para 1/n se necessário) e piso opcional (MIN<n>). Covariância amostral ou com encolhimento de Ledoit–Wolf (LW, forma fechada; intensidade δ mostrada). Mostra pesos, retorno e volatilidade esperados, Sharpe, contribuições de risco (Euler) e a fronteira eficiente (20 pontos) com a linha do CDI ao portfólio de máximo Sharpe. Retorno esperado = média histórica: estimativa ruidosa — o máximo Sharpe é muito sensível a ela. Clique num método para fazer o back-test (BTST). Também: paridade de risco hierárquica (HRP, López de Prado: distância √(½(1−ρ)), ligação simples ou Ward — WARD —, ordem quase-diagonal e bissecção recursiva), Black–Litterman (prior de pesos iguais ou por valor de mercado — BLMCAP —, δ = 2,5, τ = 0,05; visões absolutas V:PETR4=15@60 = PETR4 rende 15% a.a. com 60% de confiança, ou relativas V:VALE3>ITUB4=3@50; confiança à la Idzorek; carteira = máximo Sharpe com os retornos a posteriori), mínima semivariância (exata: ponto fixo de Estrada), mínimo CVaR 95% e mínimo CDaR 95% (planos de corte de Kelley com simplex dual; a folga de otimalidade é mostrada) e a alocação discreta em lotes de 100 (FRAC: fracionário, 1 ação; EUA: 1) para um valor em caixa (CASH<n>, padrão R$ 100 mil) — escolha o método da alocação (M:<método>).",
    "Long-only portfolio optimisation over a list of securities — without tickers, the current LEDGER holdings (with the current portfolio for comparison). Uses daily total returns (proceeds reinvested; USD assets converted at PTAX) on the dates every asset traded inside the window. Methods: minimum variance, maximum Sharpe (risk-free = the window's average CDI, SGS 12), risk parity (equal risk contributions) and equal weight. Constraints: cap per asset (default 30%, MAX<n>; raised to 1/n when needed) and an optional floor (MIN<n>). Sample covariance or Ledoit–Wolf shrinkage (LW, closed form; intensity δ shown). Shows weights, expected return and volatility, Sharpe, risk contributions (Euler) and the efficient frontier (20 points) with the line from the CDI to the maximum-Sharpe portfolio. Expected return = historical mean: a noisy estimate — maximum Sharpe is very sensitive to it. Click a method to back-test it (BTST). Also: hierarchical risk parity (HRP, López de Prado: distance √(½(1−ρ)), single or Ward linkage — WARD —, quasi-diagonal order and recursive bisection), Black–Litterman (equal-weight or market-cap prior — BLMCAP —, δ = 2.5, τ = 0.05; absolute views V:PETR4=15@60 = PETR4 returns 15% p.a. with 60% confidence, or relative V:VALE3>ITUB4=3@50; Idzorek-style confidence; portfolio = maximum Sharpe on the posterior returns), minimum semivariance (exact: Estrada's fixed point), minimum CVaR 95% and minimum CDaR 95% (Kelley cutting planes with a dual simplex; the optimality gap is shown) and the discrete allocation in lots of 100 (FRAC: fractional, 1 share; US: 1) for a cash amount (CASH<n>, default R$ 100k) — pick the allocation's method (M:<method>).",
  ],
  async render(v) {
    ensureStyle();
    const tails = v.ctx.tails;
    const cvx = tails.includes("CVX");
    const isOpt = (x: string) => WINDOWS.includes(x) || x === "CVX" || x === "LW" || x === "SAMPLE" || /^(MAX|MIN)\d/.test(x) || PO_FLAGS.includes(x)
      || /^(CASH\d|V:|M:)/.test(x);
    const tickers = tickersIn(tails, isOpt);
    const window = tails.find((x) => WINDOWS.includes(x)) ?? "3Y";
    const cov = tails.includes("LW") ? "LW" : "SAMPLE";
    const maxW = numTail(tails, "MAX"), minW = numTail(tails, "MIN");
    const po = poOptions(tails);
    const go = (o: { tickers?: string[]; window?: string; cov?: string; max?: string; min?: string; cvx?: boolean } & Partial<PoOpts>) => {
      const mx = o.max ?? maxW, mn = o.min ?? minW;
      v.retail([...(o.tickers ?? tickers), o.window ?? window, ...((o.cov ?? cov) === "LW" ? ["LW"] : []),
                ...(mx ? [`MAX${mx}`] : []), ...(mn && mn !== "0" ? [`MIN${mn}`] : []), ...poTails({ ...po, ...o }),
                ...((o.cvx ?? cvx) ? ["CVX"] : [])]);
    };
    const input = el("input", { class: "wide", value: tickers.join(" "), placeholder: t("tickers (vazio = posições do LEDGER)", "tickers (empty = LEDGER holdings)") }) as HTMLInputElement;
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") go({ tickers: tickersIn(input.value.trim().toUpperCase().split(/[\s,;]+/).filter(Boolean), isOpt) });
    });
    v.tool.replaceChildren(
      ...WINDOWS.map((w) => el("button", { class: `chip ${w === window ? "on" : ""}`, onclick: () => go({ window: w }), title: t("Janela de retornos", "Return window") }, w)),
      gap(),
      el("button", { class: `chip ${cov === "SAMPLE" ? "on" : ""}`, onclick: () => go({ cov: "SAMPLE" }) }, t("Cov. amostral", "Sample cov.")),
      el("button", { class: `chip ${cov === "LW" ? "on" : ""}`, onclick: () => go({ cov: "LW" }), title: "Ledoit–Wolf (2004)" }, "Ledoit–Wolf"),
      gap(), lbl(t("teto %", "cap %")), numInput(maxW, cvx ? "100" : "30", t("Peso máximo por ativo (%)", "Maximum weight per asset (%)"), (x) => go({ max: x })),
      lbl(t("piso %", "floor %")), numInput(minW, "0", t("Peso mínimo por ativo (%)", "Minimum weight per asset (%)"), (x) => go({ min: x })),
      input,
      el("button", { class: "btn sm", onclick: () => v.run(`BTST MINVAR ${tickers.join(" ")}`.trim()) }, "BTST"),
      el("button", { class: "btn sm", onclick: () => v.run("RISK") }, "RISK"),
      el("button", { class: `chip ${cvx ? "on" : ""}`, onclick: () => go({ cvx: !cvx }),
        "aria-pressed": String(cvx) }, t("Restrições · CVXPY", "Constraints · CVXPY")),
      ...(cvx ? [] : [gap(), el("span", { class: "po-lbl" }, "HRP"),
      ...(["SINGLE", "WARD"] as const).map((k) => el("button", { class: `chip ${po.linkage === k ? "on" : ""}`, onclick: () => go({ linkage: k }),
        title: t("Ligação do agrupamento hierárquico", "Hierarchical clustering linkage") }, k === "SINGLE" ? t("simples", "single") : "Ward")),
      el("span", { class: "po-lbl" }, "BL"),
      el("button", { class: `chip ${po.prior === "EQ" ? "on" : ""}`, onclick: () => go({ prior: "EQ" }), title: t("Prior: pesos iguais", "Prior: equal weights") }, t("prior igual", "equal prior")),
      el("button", { class: `chip ${po.prior === "MCAP" ? "on" : ""}`, onclick: () => go({ prior: "MCAP" }), title: t("Prior: valor de mercado (lista B3)", "Prior: market cap (B3 list)") }, t("valor de mercado", "market cap")),
      el("span", { class: "po-lbl" }, t("caixa R$", "cash R$")),
      numInput(po.cash, "100000", t("Caixa para a alocação em lotes", "Cash for the lot allocation"), (x) => go({ cash: x })),
      el("button", { class: `chip ${po.frac ? "on" : ""}`, onclick: () => go({ frac: !po.frac }), title: t("Mercado fracionário (lote 1)", "Fractional market (lot 1)") }, "FRAC")]));
    if (cvx) return renderConstrained(v, { tickers: tickers.join(","), window, cov, max: maxW, min: minW });
    loading(v, t("históricos de retorno total, CDI e PTAX", "total-return histories, CDI and PTAX"));
    try {
      const d = await api(`/api/portopt?${qs({ tickers: tickers.join(","), window, cov, max: maxW, min: minW, linkage: po.linkage.toLowerCase(),
                                               prior: po.prior, views: po.views.join(";") || undefined, cash: po.cash, frac: po.frac ? "1" : undefined })}`, { signal: v.signal });
      if (d.empty) return emptyState(v, "Sem posições — informe tickers ou registre operações em LEDGER", "No holdings — type tickers or record trades in LEDGER", ["PORTOPT PETR4 VALE3 ITUB4 WEGE3 BOVA11", "LEDGER"]);
      const ids: string[] = d.methods.map((m: any) => m.id);
      const colorOf = (id: string) => `var(${id === "CURRENT" ? "--chart-line" : [...COLORS, ...PO_MORE_COLORS][ids.indexOf(id)] ?? "--text-muted"})`;
      const best = d.methods.reduce((a: any, m: any) => (m.id !== "CURRENT" && (m.sharpe ?? -1e9) > (a?.sharpe ?? -1e9) ? m : a), null);
      const sumCols: Col<any>[] = [
        { key: "id", label: t("Método", "Method"), fmt: (x) => el("span", {}, el("span", { class: "pf-sw", style: { color: colorOf(x) } }, "■"), poName(x)), raw: (r) => r.id },
        { key: "ret", label: t("Retorno a.a.", "Return p.a."), num: true, fmt: (x) => pct(x, 1), cls: (x) => signClass(x),
          headTitle: t("Média histórica dos retornos diários × 252 (aritmética)", "Historical mean daily return × 252 (arithmetic)") },
        { key: "vol", label: t("Vol. a.a.", "Vol p.a."), num: true, fmt: (x) => pct(x, 1) },
        { key: "sharpe", label: "Sharpe", num: true, fmt: (x) => num(x, 2), headTitle: t("(retorno − CDI) ÷ volatilidade", "(return − CDI) ÷ volatility") },
        { key: "top", label: t("Maior peso", "Largest weight"), raw: (r) => Math.max(...Object.values(r.weights as Record<string, number>)),
          fmt: (_, r) => { const [k, w] = Object.entries(r.weights as Record<string, number>).sort((a, b) => b[1] - a[1])[0]; return `${k} ${pct(w, 1)}`; } },
        { key: "n", label: t("Nº ativos", "# assets"), num: true, raw: (r) => Object.values(r.weights as Record<string, number>).filter((w) => w > 0.005).length,
          fmt: (_, r) => String(Object.values(r.weights as Record<string, number>).filter((w) => w > 0.005).length), headTitle: t("Com peso acima de 0,5%", "With weight above 0.5%") },
      ];
      const wRows = d.assets.map((a: any) => ({ ticker: a.ticker, mu: a.mu, vol: a.vol, sharpe: a.sharpe,
        ...Object.fromEntries(d.methods.map((m: any) => [m.id, m.weights[a.ticker]])),
        ...Object.fromEntries(d.methods.map((m: any) => [`rc_${m.id}`, m.rc[a.ticker]])) }));
      const wCols: Col<any>[] = [
        { key: "ticker", label: "Ticker" },
        ...d.methods.map((m: any): Col<any> => ({ key: m.id, label: poName(m.id), num: true, fmt: (x) => (x == null ? "—" : x < 0.0005 ? "·" : pct(x, 1)) })),
        { key: "mu", label: t("Retorno a.a.", "Return p.a."), num: true, fmt: (x) => pct(x, 1), cls: (x) => signClass(x) },
        { key: "vol", label: t("Vol. a.a.", "Vol p.a."), num: true, fmt: (x) => pct(x, 1) },
        { key: "sharpe", label: "Sharpe", num: true, fmt: (x) => num(x, 2) },
      ];
      const rcCols: Col<any>[] = [
        { key: "ticker", label: "Ticker" },
        ...d.methods.map((m: any): Col<any> => ({ key: `rc_${m.id}`, label: poName(m.id), num: true, fmt: (x) => (x == null ? "—" : Math.abs(x) < 0.0005 ? "·" : pct(x, 1)) })),
      ];
      const corrRows = d.tickers.map((tk: string, i: number) => ({ ticker: tk, ...Object.fromEntries(d.tickers.map((u: string, j: number) => [u, d.corr[i][j]])) }));
      const corrCols: Col<any>[] = [{ key: "ticker", label: "" },
        ...d.tickers.map((u: string): Col<any> => ({ key: u, label: u.replace(/\.(US|CRYPTO)$/, ""), num: true, fmt: (x) => num(x, 2), heat: true }))];
      const excluded = Object.entries(d.excluded ?? {});
      const notes = [
        t(`Janela ${date(d.since)} → ${date(d.until)}, ${d.n_obs} retornos diários em comum. ${d.basis}.`,
          `Window ${date(d.since)} → ${date(d.until)}, ${d.n_obs} common daily returns. Daily total returns (proceeds reinvested; USD in BRL at PTAX), arithmetic mean × 252.`),
        t(`Livre de risco: ${d.rf_source} = ${pct(d.rf, 2)}.`, `Risk-free: CDI (BCB SGS 12), window average daily rate × 252 = ${pct(d.rf, 2)}.`),
        d.cov === "LW" ? t(`Covariância Ledoit–Wolf: δ = ${num(d.shrinkage, 3)} em direção a μ·I.`, `Ledoit–Wolf covariance: δ = ${num(d.shrinkage, 3)} toward μ·I.`)
          : t("Covariância amostral (n − 1).", "Sample covariance (n − 1)."),
        ...d.notes,
        excluded.length ? t(`Fora: ${excluded.map(([k, e]) => `${k} (${e})`).join("; ")}.`, `Excluded: ${excluded.map(([k, e]) => `${k} (${e})`).join("; ")}.`) : "",
        t("Pesos ótimos dependem de estimativas do passado (retorno médio sobretudo): sem custos, impostos nem garantia de repetição. Paridade de risco ignora o teto por ativo.",
          "Optimal weights rest on past estimates (above all the mean return): no costs, taxes or guarantee of repetition. Risk parity ignores the cap per asset."),
      ].filter(Boolean).join(" ");
      const legend = el("div", { class: "pf-legend quant-legend" },
        el("span", {}, sw("--chart-line", "━ "), t("fronteira eficiente", "efficient frontier")),
        el("span", {}, "╌ ", t("CDI → máx. Sharpe", "CDI → max Sharpe")),
        el("span", {}, "● ", t("ativos", "assets")),
        ...d.methods.map((m: any) => el("span", {}, el("span", { class: "pf-sw", style: { color: colorOf(m.id) } }, "■"), poName(m.id))));
      fill(v.body, el("div", { class: "pf-page" },
        el("div", { class: "kpis sm" },
          chip(t("Ativos", "Assets"), String(d.tickers.length), "", d.source === "ledger" ? t("Posições do LEDGER", "LEDGER holdings") : undefined),
          chip(t("Janela", "Window"), `${d.window} · ${d.n_obs}d`),
          chip("CDI", pct(d.rf, 2)),
          chip(t("Teto", "Cap"), pct(d.max_weight_effective, 0)), d.min_weight ? chip(t("Piso", "Floor"), pct(d.min_weight, 0)) : null,
          chip(t("Cov.", "Cov."), d.cov === "LW" ? `LW δ=${num(d.shrinkage, 2)}` : t("amostral", "sample")),
          best ? chip(t("Melhor Sharpe", "Best Sharpe"), `${poName(best.id)} ${num(best.sharpe, 2)}`) : null),
        sec(t("Métodos — clique para o back-test (BTST)", "Methods — click for the back-test (BTST)"),
          table(d.methods, sumCols, { rowClass: (r) => (r.id === best?.id ? "quant-best" : ""),
                                     onRow: (r) => (BTST_OK.includes(r.id)
                                       ? v.run(`BTST ${r.id === "CURRENT" ? "CURRENT" : r.id} ${d.source === "ledger" ? "" : d.tickers.join(" ")}`.trim())
                                       : go({ focus: r.id })) })),
        card(t("Fronteira eficiente (risco × retorno anual)", "Efficient frontier (annual risk × return)"), null, legend, frontierChart(d, colorOf)),
        sec(t("Pesos por método", "Weights by method"), table(wRows, wCols, { sortable: true })),
        sec(t("Contribuição para o risco (Euler, soma 100%)", "Risk contribution (Euler, sums to 100%)"), table(wRows, rcCols, { sortable: true })),
        sec(t("Correlações dos retornos diários", "Daily return correlations"), table(corrRows, corrCols)),
        ...(d.allocation ? portoptExtras(d, po, colorOf, (o) => go(o)) : []),
        el("div", { class: "note" }, notes)));
      v.setExport(() => tableExport(`portopt_${d.window}`, wRows, wCols));
      v.status({ source: t("retorno total (TRA) · CDI: BCB SGS 12 · PTAX", "total return (TRA) · CDI: BCB SGS 12 · PTAX"),
                 base: `${d.window} · ${d.cov === "LW" ? "Ledoit–Wolf" : t("amostral", "sample")} · ${t("teto", "cap")} ${pct(d.max_weight_effective, 0)}`,
                 badge: "fresh", badgeText: t("calculado", "computed") });
    } catch (e) {
      showError(v, e);
    }
  },
});

// ------------------------------------------------------------------ BTST

const METHODS = ["EW", "USER", "CURRENT", "MINVAR", "MAXSHARPE", "RP", "DY", "MOM", "VALUE", "EP"];
const SCREEN_METHODS = ["DY", "MOM", "VALUE", "EP"];
const REBALS = ["M", "Q", "A"];
const B_PERIODS = ["3Y", "5Y", "10Y", "15Y", "MAX"];
const LOOKBACKS = ["LB6M", "LB1Y", "LB2Y", "LB3Y"];

/** BTST's luck check (worker overfit.py): probabilistic Sharpe and minimum track record of the portfolio's daily
 *  excess return over the CDI. One configuration is on screen, so there is no grid to deflate for — said in the tile. */
function btstValidation(v: View, d: any) {
  const port: number[] = d.port ?? [], cdi: number[] = d.cdi ?? [];
  const rets: number[] = [];
  for (let i = 1; i < port.length; i++) {
    if (!port[i - 1]) continue;
    const r = port[i] / port[i - 1] - 1;
    rets.push(cdi[i - 1] ? r - (cdi[i] / cdi[i - 1] - 1) : r);
  }
  const kpis = v.body.querySelector(".pf-page > .kpis");
  if (!kpis || rets.length < 60) return;
  const first = Date.parse(d.dates?.[0]), last = Date.parse(d.dates?.[d.dates.length - 1]);
  const perYear = Number.isFinite(first) && Number.isFinite(last) && last > first ? Math.round(rets.length / ((last - first) / 31_557_600_000)) : 252;
  const ppy = perYear > 150 ? 252 : perYear > 30 ? 52 : 12;
  post<any>("/api/overfit", { returns: rets, periods_per_year: ppy, n_trials: 1, benchmark_sr: 0 }, {}, { signal: v.signal }).then((r) => {
    if (v.signal.aborted || !kpis.isConnected) return;
    const psr = r.psr ?? {}, mt = r.min_track_record ?? {};
    const cls = (vd: string | null | undefined) => (vd === "pass" ? "up" : vd === "fail" ? "down" : "");
    const has = r.n_obs == null ? null : r.n_obs / (r.periods_per_year || ppy);
    kpis.append(
      chip("PSR", psr.value == null ? "—" : pct(psr.value, 0), cls(psr.verdict),
        t("Sharpe probabilístico: probabilidade de o Sharpe verdadeiro (sobre o CDI) ser maior que zero, dado o tamanho, a assimetria e a curtose da amostra. Vale para UMA configuração: variações testadas à mão não entram na conta.",
          "Probabilistic Sharpe: the probability that the true Sharpe (over the CDI) is above zero, given the sample's length, skewness and kurtosis. It holds for ONE configuration: variants tried by hand are not counted.")),
      chip(t("Histórico mínimo", "Min. track record"), mt.value == null ? "—" : `${num(mt.years, 1)} ${t("anos", "yrs")}`, cls(mt.verdict),
        t(`Tempo necessário para 95% de confiança de Sharpe > 0 com os momentos desta amostra; o teste tem ${has == null ? "—" : num(has, 1)} anos.`,
          `Time needed for 95% confidence that Sharpe > 0 with this sample's moments; the test has ${has == null ? "—" : num(has, 1)} years.`)));
  }).catch(() => { /* a worker without the route, or too few points: the screen stays as it was */ });
}

register({
  name: "BTST",
  aliases: ["BACKTEST"],
  title: ["Back-test de carteira", "Portfolio back-test"],
  tails: [...METHODS, ...REBALS, ...B_PERIODS, ...LOOKBACKS, "CDI", "LOCAL", "LW", "PIT"],
  usage: "BTST [TICKER … | TICKER:peso …] [EW|USER|CURRENT|MINVAR|MAXSHARPE|RP|DY|MOM|VALUE|EP] [M|Q|A] [3Y|5Y|10Y|15Y|MAX] [CDI] [COST<bps>] [LB1Y] [TOP<n>] [UNI<n>] [PIT] [LOCAL]",
  help: [
    "Back-test de uma carteira só compra rebalanceada (M = mensal, Q = trimestral, A = anual) contra o Ibovespa ou o CDI. Pesos: EW (iguais), USER (TICKER:peso), CURRENT (pesos de hoje do LEDGER — retrospectiva), ou recalculados a cada rebalanceamento pelos métodos do PORTOPT (MINVAR, MAXSHARPE, RP) com a janela LB (padrão 1 ano) que termina no pregão anterior — sem olhar o futuro. Telas ponto-no-tempo (padrão anual): DY = proventos com data ex nos últimos 12 meses ÷ preço; MOM = retorno de 12 meses até 1 mês atrás; VALUE = patrimônio líquido dos controladores ÷ valor de mercado (B/P); EP = lucro dos controladores em 12 meses ÷ valor de mercado (E/P) — balanços das DFP/ITR da CVM só a partir da data de recebimento (DT_RECEB), valor de mercado = ações em circulação por classe (composição do capital da CVM; antes de 2020, Formulário de Referência) × preço da classe; PL negativo e prejuízo ficam fora. TOP<n> melhores, pesos iguais. Universo: as UNI<n> (padrão 60) ações mais líquidas de hoje, ou PIT = em cada data as empresas listadas segundo a CVM (inclusive as que saíram depois), ranqueadas pelo volume dos 92 dias anteriores; preços da brapi e do COTAHIST importado (a tabela de cobertura diz quantas têm preço e quais anos importar). Simulação diária com retorno total (proventos reinvestidos), negociação no fechamento do dia do rebalanceamento, custo COST<bps> (padrão 5 bps ≈ 3 bps de emolumentos + liquidação da B3 + spread) sobre compras e vendas, inclusive a compra inicial. Ativos em USD convertidos pela PTAX (LOCAL = sem conversão). Mostra curva de patrimônio, drawdown, CAGR, volatilidade, Sharpe (excesso sobre o CDI), queda máxima, giro anual, custos pagos e retornos por ano. Viés de sobrevivência: com a lista de hoje só existem dados de empresas listadas hoje — o resultado tende a ser otimista; PIT reduz o viés na medida do COTAHIST importado. Sem impostos.",
    "Back-test of a rebalanced long-only portfolio (M = monthly, Q = quarterly, A = annual) against the Ibovespa or the CDI. Weights: EW (equal), USER (TICKER:weight), CURRENT (today's LEDGER weights — hindsight), or recomputed at every rebalance by the PORTOPT methods (MINVAR, MAXSHARPE, RP) from the LB window (default 1 year) ending on the previous session — no look-ahead. Point-in-time screens (annual by default): DY = proceeds with ex date in the last 12 months ÷ price; MOM = return from 12 months to 1 month ago; VALUE = book equity attributable to the parent ÷ market cap (B/P); EP = trailing-twelve-month parent net income ÷ market cap (E/P) — CVM DFP/ITR figures only from their receipt date (DT_RECEB), market cap = outstanding shares by class (CVM composição do capital; before 2020 the Formulário de Referência) × the class price; negative book and losses left out. TOP<n> best, equal weight. Universe: today's UNI<n> (default 60) most liquid stocks, or PIT = on each date the companies listed per CVM (including those that left later), ranked by traded value over the previous 92 days; prices from brapi and imported COTAHIST (the coverage table says how many have prices and which years to import). Daily simulation on total return (proceeds reinvested), trading at the rebalance-day close, cost COST<bps> (default 5 bps ≈ 3 bps B3 fees + spread) on buys and sells, the initial purchase included. USD assets converted at PTAX (LOCAL = no conversion). Shows the equity curve, drawdown, CAGR, volatility, Sharpe (excess over CDI), max drawdown, annual turnover, costs paid and yearly returns. Survivorship bias: with today's list only companies listed today have data — results tend to be optimistic; PIT reduces it as far as COTAHIST is imported. No taxes.",
  ],
  async render(v) {
    ensureStyle();
    const tails = v.ctx.tails;
    const isOpt = (x: string) => METHODS.includes(x) || REBALS.includes(x) || B_PERIODS.includes(x) || LOOKBACKS.includes(x)
      || ["CDI", "LOCAL", "LW", "PIT"].includes(x) || /^(COST|TOP|UNI|MAX|MIN)\d/.test(x) || x.includes(":");
    const weights = tails.filter((x) => /^[A-Z0-9.^\-]+:\d+(?:[.,]\d+)?%?$/.test(x));
    const tickers = tickersIn(tails, isOpt);
    const method = tails.find((x) => METHODS.includes(x)) ?? (weights.length ? "USER" : "EW");
    const screen = SCREEN_METHODS.includes(method);
    const pit = tails.includes("PIT");
    const optimised = ["MINVAR", "MAXSHARPE", "RP"].includes(method);
    const rebal = tails.find((x) => REBALS.includes(x)) ?? (screen ? "A" : "M");
    const period = tails.find((x) => B_PERIODS.includes(x)) ?? (screen ? "10Y" : "5Y");
    const lb = (tails.find((x) => LOOKBACKS.includes(x)) ?? "LB1Y").slice(2);
    const bench = tails.includes("CDI") ? "CDI" : "^BVSP";
    const cost = numTail(tails, "COST"), top = numTail(tails, "TOP"), uni = numTail(tails, "UNI"), maxW = numTail(tails, "MAX");
    const keep = tails.filter((x) => !METHODS.includes(x) && !REBALS.includes(x) && !B_PERIODS.includes(x) && !LOOKBACKS.includes(x) && x !== "CDI" && x !== "PIT" && !/^(COST|TOP)\d/.test(x));
    const go = (o: { method?: string; rebal?: string; period?: string; lb?: string; bench?: string; cost?: string; top?: string; list?: string[]; pit?: boolean }) => {
      const m = o.method ?? method, isScreen = SCREEN_METHODS.includes(m);
      const rb = o.rebal ?? (o.method && isScreen !== screen ? (isScreen ? "A" : "M") : rebal);
      const c = o.cost ?? cost, n = o.top ?? top;
      v.retail([...(o.list ?? keep), m, rb, o.period ?? period, ...((o.lb ?? lb) !== "1Y" ? [`LB${o.lb ?? lb}`] : []),
                ...((o.bench ?? bench) === "CDI" ? ["CDI"] : []), ...(c ? [`COST${c}`] : []), ...(n && isScreen ? [`TOP${n}`] : []),
                ...((o.pit ?? pit) && isScreen ? ["PIT"] : [])]);
    };
    const input = el("input", { class: "wide", value: [...tickers, ...weights].join(" "),
      placeholder: t("tickers ou TICKER:peso (vazio = LEDGER)", "tickers or TICKER:weight (empty = LEDGER)") }) as HTMLInputElement;
    input.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      const toks = input.value.trim().toUpperCase().split(/[\s,;]+/).filter(Boolean);
      const w = toks.filter((x) => x.includes(":"));
      const opts = keep.filter((x) => isOpt(x) && !x.includes(":"));
      go({ list: [...opts, ...tickersIn(toks, (x) => x.includes(":")), ...w], method: w.length && method === "EW" ? "USER" : method });
    });
    const toolItems: (Node | string | null)[] = [
      ...METHODS.map((m) => el("button", { class: `chip ${m === method ? "on" : ""}`, onclick: () => go({ method: m }), title: methodName(m) }, m)),
      gap(),
      ...REBALS.map((r) => el("button", { class: `chip ${r === rebal ? "on" : ""}`, onclick: () => go({ rebal: r }) },
        ({ M: t("Mensal", "Monthly"), Q: t("Trimestral", "Quarterly"), A: t("Anual", "Annual") } as Record<string, string>)[r])),
      gap(),
      ...B_PERIODS.map((p) => el("button", { class: `chip ${p === period ? "on" : ""}`, onclick: () => go({ period: p }) }, p)),
      gap(),
      el("button", { class: `chip ${bench === "^BVSP" ? "on" : ""}`, onclick: () => go({ bench: "^BVSP" }) }, "Ibovespa"),
      el("button", { class: `chip ${bench === "CDI" ? "on" : ""}`, onclick: () => go({ bench: "CDI" }) }, "CDI"),
      gap(), lbl("bps"), numInput(cost, "5", t("Custo por operação, em bps do valor negociado", "Cost per trade, in bps of traded value"), (x) => go({ cost: x })),
      optimised ? gap() : null,
      ...(optimised ? ["6M", "1Y", "2Y", "3Y"].map((x) => el("button", { class: `chip ${x === lb ? "on" : ""}`, onclick: () => go({ lb: x }),
        title: t("Janela de estimação", "Estimation window") }, `LB ${x}`)) : []),
      screen ? gap() : null, screen ? lbl("TOP") : null,
      screen ? numInput(top, "10", t("Quantidade de ações escolhidas", "Number of stocks picked"), (x) => go({ top: x })) : null,
      screen ? gap() : null,
      screen ? el("button", { class: `chip ${pit ? "" : "on"}`, onclick: () => go({ pit: false }),
                              title: t("Ações mais líquidas de hoje (viés de sobrevivência)", "Today's most liquid stocks (survivorship bias)") }, t("Lista de hoje", "Today's list")) : null,
      screen ? el("button", { class: `chip ${pit ? "on" : ""}`, onclick: () => go({ pit: true }),
                              title: t("Universo ponto-no-tempo: empresas listadas em cada data segundo a CVM, inclusive as que saíram depois",
                                       "Point-in-time universe: companies listed on each date per CVM, including those that left later") }, "PIT") : null,
      screen ? null : input];
    v.tool.replaceChildren(...toolItems.filter((x): x is Node | string => x !== null));
    loading(v, screen && pit ? t("universo ponto-no-tempo: arquivos da CVM e históricos de até 300 ações (primeira vez: vários minutos)",
                                 "point-in-time universe: CVM files and up to 300 stock histories (first time: several minutes)")
               : screen ? t("históricos das ações líquidas da B3 (primeira vez ~30 s; VALUE/EP baixam também os arquivos da CVM)",
                            "liquid B3 stock histories (first time ~30 s; VALUE/EP also download the CVM files)")
               : t("históricos de retorno total, CDI e benchmark", "total-return histories, CDI and benchmark"));
    try {
      const d = await api(`/api/btst?${qs({ tickers: tickers.join(","), weights: weights.join(","), method, rebal, period, bench, cost,
                                             lookback: lb, n: top, universe: uni, max: maxW, fx: tails.includes("LOCAL") ? "LOCAL" : undefined,
                                             cov: tails.includes("LW") ? "LW" : undefined, umode: pit && screen ? "PIT" : undefined })}`, { signal: v.signal });
      if (d.empty) return emptyState(v, "Sem posições — informe tickers ou registre operações em LEDGER", "No holdings — type tickers or record trades in LEDGER", ["BTST PETR4 VALE3 ITUB4 BOVA11", "BTST DY", "LEDGER"]);
      const m = d.metrics, bm = d.bench_metrics, cm = d.cdi_metrics;
      const benchName = d.bench_label ?? d.bench_id;
      const eq = lineChart(v, t("Patrimônio (retorno acumulado)", "Equity (cumulative return)"), 280, [
        { name: `${methodName(d.method)} ${signed(m.total)}`, color: "--chart-line", dates: d.dates, values: d.port.map((x: number) => x - 1) },
        ...(d.bench && d.bench_id !== "CDI" ? [{ name: `${benchName} ${signed(bm?.total)}`, color: "--series-1", dates: d.dates, values: d.bench.map((x: number) => x - 1), width: 1 }] : []),
        { name: `CDI ${signed(cm.total)}`, color: "--series-2", dates: d.dates, values: d.cdi.map((x: number) => x - 1), width: 1, style: 2 },
      ]);
      const ddc = lineChart(v, t("Drawdown", "Drawdown"), 130, [{ name: t("Drawdown (queda desde o pico)", "Drawdown (fall from peak)"), color: "--down", dates: d.dates, values: d.drawdown, width: 1 }]);
      const yrCols: Col<any>[] = [
        { key: "year", label: t("Ano", "Year"), fmt: (x, r) => `${x}${r.partial ? "*" : ""}` },
        { key: "port", label: t("Carteira", "Portfolio"), num: true, heat: true, fmt: (x) => signed(x) },
        ...(d.bench && d.bench_id !== "CDI" ? [{ key: "bench", label: benchName, num: true, fmt: (x: any) => signed(x) } as Col<any>] : []),
        { key: "cdi", label: "CDI", num: true, fmt: (x) => signed(x) },
        { key: "excess", label: t(`vs ${d.bench_id === "CDI" ? "CDI" : benchName} (p.p.)`, `vs ${d.bench_id === "CDI" ? "CDI" : benchName} (pp)`), num: true,
          raw: (r) => { const b = d.bench_id === "CDI" ? r.cdi : r.bench; return r.port != null && b != null ? r.port - b : null; },
          fmt: (_, r) => { const b = d.bench_id === "CDI" ? r.cdi : r.bench; return r.port != null && b != null ? signed(r.port - b) : "—"; },
          cls: (_, r) => { const b = d.bench_id === "CDI" ? r.cdi : r.bench; return signClass(r.port != null && b != null ? r.port - b : null); } },
      ];
      const years = [...d.yearly].reverse();
      const rbCols: Col<any>[] = [
        { key: "date", label: t("Data", "Date"), fmt: (x) => date(x) },
        ...(d.lookback ? [{
          key: "fallback", label: t("Otim.", "Opt."), cls: (x: any) => (x ? "down" : ""),
          headTitle: t("Pesos iguais quando o otimizador não teve resposta; −TICKER = fora da otimização (variância ≈ 0 na janela)",
                       "Equal weights when the optimiser had no answer; −TICKER = left out of the optimisation (variance ≈ 0 in the window)"),
          fmt: (x: any, r: any) => [x ? t("sem otim.", "no opt.") : "", ...(r.dropped ?? []).map((k: string) => `−${k}`)].filter(Boolean).join(" ") || "—",
          title: (r: any) => [r.fallback, r.dropped?.length ? t(`fora da otimização (variância ≈ 0): ${r.dropped.join(", ")}`,
                                                                `left out (variance ≈ 0): ${r.dropped.join(", ")}`) : ""].filter(Boolean).join(" · ") || undefined,
        } as Col<any>] : []),
        { key: "n", label: t("Ativos", "Assets"), num: true },
        { key: "turnover", label: t("Giro", "Turnover"), num: true, fmt: (x) => pct(x, 1), headTitle: t("½ Σ|Δpeso|, caixa incluído", "½ Σ|Δweight|, cash included") },
        { key: "cost", label: t("Custo (R$)", "Cost (R$)"), num: true, fmt: (x) => num(x, 2) },
        { key: "top", label: t("Pesos-alvo", "Target weights") },
      ];
      const rebals = [...d.rebalances].reverse();
      const aCols: Col<any>[] = [
        { key: "ticker", label: "Ticker", title: (r) => r.name ?? undefined },
        { key: "avg_weight", label: t("Peso médio", "Avg weight"), num: true, fmt: (x) => pct(x, 1) },
        { key: "last_target", label: t("Último alvo", "Last target"), num: true, fmt: (x) => (x == null ? "—" : pct(x, 1)) },
        { key: "final_weight", label: t("Peso final", "Final weight"), num: true, fmt: (x) => (x == null ? "—" : pct(x, 1)) },
        { key: "tr", label: t("Retorno total no período", "Total return over period"), num: true, fmt: (x) => signed(x, 1), cls: (x) => signClass(x) },
        { key: "first_date", label: t("Histórico desde", "History since"), fmt: (x) => date(x) },
      ];
      const pickCols: Col<any>[] = [
        { key: "ticker", label: "Ticker" },
        { key: "score", label: ({ DY: "DY 12m", VALUE: "B/P", EP: "E/P" } as Record<string, string>)[d.method] ?? t("Retorno 12-1", "12-1 return"), num: true,
          fmt: (x) => (d.method === "VALUE" ? num(x, 2) : pct(x, 1)) },
      ];
      const notes = [
        ...d.biases,
        `${d.cost_note}.`, t(`Execução: ${d.timing}.`, "Timing: signals and estimates use data up to the previous session; trades at the rebalance-day close."),
        d.lookback ? t(`Estimação: ${d.lookback} de retornos diários antes de cada rebalanceamento${d.cov === "LW" ? ", covariância Ledoit–Wolf" : ""}; teto ${pct(d.max_weight, 0)}.`,
                       `Estimation: ${d.lookback} of daily returns before each rebalance${d.cov === "LW" ? ", Ledoit–Wolf covariance" : ""}; cap ${pct(d.max_weight, 0)}.`) : "",
        ...d.notes,
        Object.keys(d.errors).length ? t(`Sem dados: ${Object.entries(d.errors).map(([k, e]) => `${k} (${e})`).join("; ")}.`,
                                          `No data: ${Object.entries(d.errors).map(([k, e]) => `${k} (${e})`).join("; ")}.`) : "",
      ].filter(Boolean).join(" ");
      fill(v.body, el("div", { class: "pf-page" },
        el("div", { class: "kpis sm" },
          chip("CAGR", signed(m.cagr), signClass(m.cagr), t(`Total ${signed(m.total)}`, `Total ${signed(m.total)}`)),
          bm && d.bench_id !== "CDI" ? chip(benchName, signed(bm.cagr), signClass(bm.cagr), t("CAGR do benchmark", "Benchmark CAGR")) : null,
          chip("CDI", signed(cm.cagr), "", t("CAGR do CDI", "CDI CAGR")),
          chip(t("Vol. anual", "Ann. vol"), pct(m.vol, 1)), chip("Sharpe", num(m.sharpe, 2), "", t("Excesso médio sobre o CDI ÷ vol.", "Mean excess over CDI ÷ vol")),
          chip(t("Queda máx.", "Max DD"), pct(m.max_drawdown, 1), "down"),
          chip(t("Giro a.a.", "Turnover p.a."), pct(m.turnover_ann, 0), "", t("Giro de mão única por ano, sem a compra inicial", "One-way turnover per year, initial purchase excluded")),
          chip(t("Custos", "Costs"), `R$ ${big(m.costs)} · ${pct(m.costs_pct, 2)}`, "", t(`Arrasto ≈ ${pct(m.cost_drag, 2)} a.a.`, `Drag ≈ ${pct(m.cost_drag, 2)} p.a.`)),
          chip(t("Final", "Final"), `R$ ${big(m.final_value)}`, "", t(`Capital inicial R$ ${big(d.capital)}`, `Initial capital R$ ${big(d.capital)}`)),
          chip(t("Rebal.", "Rebal."), `${m.n_rebalances} · ${num(m.avg_holdings, 1)} ${t("ativos", "assets")}`),
          m.fallback_share != null ? chip(t("Sem otim.", "Fallback"), pct(m.fallback_share, 0), m.fallback_share > 0.25 ? "down" : "",
            t("Parcela dos rebalanceamentos em que o otimizador não teve resposta (pesos iguais) — ver a coluna Otim. e as notas",
              "Share of rebalances where the optimiser had no answer (equal weights) — see the Opt. column and the notes")) : null),
        eq.area, ddc.area,
        sec(t("Retornos por ano (* = parcial)", "Returns by year (* = partial)"), table(years, yrCols)),
        d.picks ? sec(t(`Escolhas do último rebalanceamento (${date(d.rebalances[d.rebalances.length - 1].date)})`,
                        `Last rebalance picks (${date(d.rebalances[d.rebalances.length - 1].date)})`), table(d.picks, pickCols)) : null,
        sec(t("Ativos", "Assets"), table(d.assets, aCols, { sortable: true })),
        sec(t("Rebalanceamentos", "Rebalances"), table(rebals, rbCols)),
        ...coverageBlock(v, [...(d.coverage ?? [])].reverse(), d.cotahist),
        el("div", { class: "note" }, notes)));
      eq.draw();
      ddc.draw();
      const rows = d.dates.map((dt: string, i: number) => ({ date: dt, port: d.port[i], bench: d.bench?.[i], cdi: d.cdi[i], drawdown: d.drawdown[i] }));
      const exCols: Col<any>[] = [{ key: "date", label: "date" }, { key: "port", label: "port" }, { key: "bench", label: d.bench_id }, { key: "cdi", label: "cdi" }, { key: "drawdown", label: "drawdown" }];
      v.setExport(() => tableExport(`btst_${d.method}_${d.rebal}_${d.period}`, rows, exCols));
      btstValidation(v, d);
      v.status({ source: screen && d.umode === "PIT" ? t("retorno total (TRA) · universo CVM ponto-no-tempo · brapi + COTAHIST · CDI: BCB SGS 12", "total return (TRA) · point-in-time CVM universe · brapi + COTAHIST · CDI: BCB SGS 12")
                       : screen ? t("retorno total (TRA) · universo brapi (lista de hoje) · CDI: BCB SGS 12", "total return (TRA) · brapi universe (today's list) · CDI: BCB SGS 12")
                                : t("retorno total (TRA) · CDI: BCB SGS 12 · PTAX", "total return (TRA) · CDI: BCB SGS 12 · PTAX"),
                 base: `${methodName(d.method)} · ${({ M: t("mensal", "monthly"), Q: t("trimestral", "quarterly"), A: t("anual", "annual") } as Record<string, string>)[d.rebal]} · ${d.cost_bps} bps · ${date(d.dates[0])} →`,
                 badge: "fresh", badgeText: t("calculado", "computed") });
    } catch (e) {
      showError(v, e);
    }
  },
});

// ------------------------------------------------------------------ FACT

const F_WINDOWS = ["5Y", "10Y", "15Y", "MAX"];
const F_SIZES = ["N50", "N100", "N150"];
/** Factor colour tokens. */
const F_COLORS: Record<string, string> = { MKT: "--series-2", MOM: "--series-1", LOWVOL: "--series-4", SMB: "--series-3", VALUE: "--series-5", EP: "--series-6" };

register({
  name: "FACT",
  title: ["Pesquisa de fatores (B3)", "Factor research (B3)"],
  tails: [...F_WINDOWS, ...F_SIZES, "PIT"],
  usage: "FACT [5Y|10Y|15Y|MAX] [N50|N100|N150] [PIT]",
  help: [
    "Retornos mensais de fatores long–short em ações da B3: momento 12-1 (vencedores − perdedores), baixa volatilidade (baixa − alta, vol. diária de 12 meses), tamanho (pequenas − grandes), valor B/P (baratas − caras: patrimônio dos controladores ÷ valor de mercado), lucro/preço E/P (lucro dos controladores em 12 meses ÷ valor de mercado) e mercado (Ibovespa − CDI). Valor de mercado ponto-no-tempo = ações em circulação por classe (composição do capital das ITR/DFP da CVM; antes de 2020, Formulário de Referência) × preço da classe; balanços só a partir da data de recebimento na CVM (DT_RECEB); PL negativo e prejuízo ficam fora. Universo: lista de hoje (N mais negociadas hoje, uma classe por empresa; padrão 100 — viés de sobrevivência) ou PIT = em cada fim de mês as empresas listadas segundo o cadastro e o FCA da CVM, inclusive as que saíram depois, ranqueadas pelo volume dos 92 dias anteriores; preços da brapi (listadas hoje) e do COTAHIST importado (as demais). A tabela de cobertura mostra quantas empresas listadas têm preço em cada ano e quais anos de COTAHIST importar. Cada mês ordena as ações com sinal válido e compra o terço superior contra o inferior (30%/30%, pesos iguais, retorno total do mês seguinte). Mostra retorno anualizado, volatilidade, Sharpe, estatística t, % de meses positivos, correlações e a exposição da carteira atual do LEDGER (regressão do excesso sobre o CDI em MKT, SMB, VALUE, MOM e LOWVOL; alfa anualizado). Primeira execução baixa os históricos e os arquivos da CVM (minutos no modo PIT); depois vem do cache.",
    "Monthly long–short factor returns on B3 stocks: momentum 12-1 (winners − losers), low volatility (low − high, 12-month daily vol), size (small − big), value B/P (cheap − expensive: parent book equity ÷ market cap), earnings yield E/P (trailing-twelve-month parent net income ÷ market cap) and market (Ibovespa − CDI). Point-in-time market cap = outstanding shares by class (CVM ITR/DFP composição do capital; before 2020, the Formulário de Referência) × the class price; statements only from their CVM receipt date (DT_RECEB); negative book and losses left out. Universe: today's list (top N by today's traded value, one class per company; default 100 — survivorship bias) or PIT = at each month-end the companies listed per CVM cadastro and FCA, including those that left later, ranked by traded value over the previous 92 days; prices from brapi (listed today) and imported COTAHIST (the rest). The coverage table shows how many listed companies have prices each year and which COTAHIST years to import. Each month ranks the stocks with a valid signal and buys the top third against the bottom third (30%/30%, equal weight, next month's total return). Shows annualised return, volatility, Sharpe, t-statistic, % positive months, correlations and the exposure of the current LEDGER portfolio (regression of its excess return over CDI on MKT, SMB, VALUE, MOM and LOWVOL; annualised alpha). The first run downloads the histories and the CVM files (minutes in PIT mode); later runs come from the cache.",
  ],
  async render(v) {
    ensureStyle();
    const tails = v.ctx.tails;
    const window = tails.find((x) => F_WINDOWS.includes(x)) ?? "10Y";
    const size = tails.find((x) => F_SIZES.includes(x)) ?? "N100";
    const pit = tails.includes("PIT");
    const go = (w: string, s: string, p: boolean) => v.retail([w, s, ...(p ? ["PIT"] : [])]);
    v.tool.replaceChildren(
      ...F_WINDOWS.map((w) => el("button", { class: `chip ${w === window ? "on" : ""}`, onclick: () => go(w, size, pit) }, w)),
      gap(),
      ...F_SIZES.map((s) => el("button", { class: `chip ${s === size ? "on" : ""}`, onclick: () => go(window, s, pit),
                                           title: t("Tamanho do universo (ações mais negociadas)", "Universe size (most traded stocks)") }, `${s.slice(1)} ${t("ações", "stocks")}`)),
      gap(),
      el("button", { class: `chip ${pit ? "" : "on"}`, onclick: () => go(window, size, false),
                     title: t("Ações mais negociadas hoje (viés de sobrevivência)", "Most traded stocks today (survivorship bias)") }, t("Lista de hoje", "Today's list")),
      el("button", { class: `chip ${pit ? "on" : ""}`, onclick: () => go(window, size, true),
                     title: t("Universo ponto-no-tempo: empresas listadas em cada data segundo a CVM, inclusive as que saíram depois",
                              "Point-in-time universe: companies listed on each date per CVM, including those that left later") }, "PIT"),
      gap(),
      el("button", { class: "chip", onclick: () => v.run(`BTST VALUE${pit ? " PIT" : ""}`) }, "BTST VALUE"),
      el("button", { class: "chip", onclick: () => v.run(`BTST MOM${pit ? " PIT" : ""}`) }, "BTST MOM"),
      el("button", { class: "chip", onclick: () => v.run("PORTOPT") }, "PORTOPT"),
      el("button", { class: "chip", onclick: () => v.run("NEFIN") }, "NEFIN"),
      el("button", { class: "chip", onclick: () => v.run("FAMA") }, "FAMA"));
    loading(v, pit ? t("universo ponto-no-tempo: arquivos da CVM e históricos de até 300 ações (primeira vez: vários minutos)",
                       "point-in-time universe: CVM files and up to 300 stock histories (first time: several minutes)")
                   : t("históricos das ações líquidas da B3 e arquivos da CVM (primeira vez: 1–3 min)", "liquid B3 stock histories and CVM files (first time: 1–3 min)"));
    try {
      const d = await api(`/api/fact?${qs({ window, n: size.slice(1), mode: pit ? "PIT" : undefined })}`, { signal: v.signal });
      const name = (id: string) => { const s = d.stats.find((x: any) => x.id === id); return s ? t(s.pt, s.en) : id; };
      const chart = lineChart(v, t("Retorno acumulado dos fatores", "Cumulative factor returns"), 280, d.factors.map((f: string) => ({
        name: `${f} ${signed(d.stats.find((s: any) => s.id === f)?.cum, 0)}`, color: F_COLORS[f], dates: d.dates,
        values: d.cum[f].map((x: number) => x - 1), width: f === "MKT" ? 1 : 2, style: f === "MKT" ? 2 : 0 })));
      const stCols: Col<any>[] = [
        { key: "id", label: t("Fator", "Factor"), fmt: (x) => el("span", {}, sw(F_COLORS[x] ?? "--text-muted"), name(x)), raw: (r) => r.id },
        { key: "ann", label: t("Média a.a.", "Mean p.a."), num: true, heat: true, fmt: (x) => signed(x, 1), headTitle: t("Média mensal × 12", "Monthly mean × 12") },
        { key: "vol", label: t("Vol. a.a.", "Vol p.a."), num: true, fmt: (x) => pct(x, 1) },
        { key: "sharpe", label: "Sharpe", num: true, fmt: (x) => num(x, 2) },
        { key: "t", label: "t", num: true, fmt: (x) => num(x, 2), cls: (x) => (x != null && Math.abs(x) >= 2 ? "up" : ""),
          headTitle: t("Média ÷ erro-padrão; |t| ≥ 2 ≈ significativo a 5%", "Mean ÷ standard error; |t| ≥ 2 ≈ significant at 5%") },
        { key: "hit", label: t("Meses > 0", "Months > 0"), num: true, fmt: (x) => pct(x, 0) },
        { key: "cum", label: t("Acumulado", "Cumulative"), num: true, fmt: (x) => signed(x, 0), cls: (x) => signClass(x) },
        { key: "max_dd", label: t("Queda máx.", "Max DD"), num: true, fmt: (x) => pct(x, 0), cls: () => "down" },
        { key: "avg_stocks", label: t("Ações/mês", "Stocks/month"), num: true, fmt: (x) => (x == null ? "—" : num(x, 0)), headTitle: t("Ações ranqueadas por mês (média)", "Ranked stocks per month (average)") },
        { key: "n", label: t("Meses", "Months"), num: true },
      ];
      const corrRows = d.factors.map((f: string, i: number) => ({ id: f, ...Object.fromEntries(d.factors.map((g: string, j: number) => [g, d.corr[i][j]])) }));
      const corrCols: Col<any>[] = [{ key: "id", label: "" }, ...d.factors.map((g: string): Col<any> => ({ key: g, label: g, num: true, heat: true, fmt: (x) => num(x, 2) }))];
      const ex = d.exposures ?? {};
      const exCols: Col<any>[] = [
        { key: "factor", label: t("Fator", "Factor"), fmt: (x) => (x === "ALPHA" ? t("Alfa (a.a.)", "Alpha (p.a.)") : name(x)), raw: (r) => r.factor },
        { key: "beta", label: t("Exposição (beta)", "Exposure (beta)"), num: true, fmt: (x, r) => (r.factor === "ALPHA" ? signed(x, 1) : num(x, 2)), cls: (x) => signClass(x) },
        { key: "t", label: "t", num: true, fmt: (x) => num(x, 2), cls: (x) => (x != null && Math.abs(x) >= 2 ? "up" : "") },
        { key: "se", label: t("Erro-padrão", "Std. error"), num: true, fmt: (x, r) => (r.factor === "ALPHA" ? pct(x, 1) : num(x, 2)) },
      ];
      const mCols: Col<any>[] = [
        { key: "month", label: t("Mês", "Month") },
        ...d.factors.map((f: string): Col<any> => ({ key: f, label: f, num: true, heat: true, fmt: (x) => signed(x, 1) })),
        { key: "n_MOM", label: t("Ações (MOM)", "Stocks (MOM)"), num: true },
        { key: "n_LOWVOL", label: t("Ações (VOL)", "Stocks (VOL)"), num: true },
        { key: "n_VALUE", label: t("Ações (B/P)", "Stocks (B/P)"), num: true },
        { key: "n_SMB_pit", label: t("Valor de mercado CVM", "CVM market cap"), num: true,
          headTitle: t("Ações com valor de mercado ponto-no-tempo (ações da CVM × preço); as demais usam a aproximação de hoje (modo lista de hoje)",
                       "Stocks with a point-in-time market cap (CVM shares × price); the rest use today's approximation (today's-list mode)") },
      ];
      const months = [...d.rows].reverse();
      const uCols: Col<any>[] = [
        { key: "ticker", label: "Ticker", title: (r) => r.name ?? undefined },
        { key: "sector", label: t("Setor", "Sector") },
        { key: "market_cap", label: t("Valor de mercado", "Market cap"), num: true, fmt: (x) => big(x) },
        { key: "traded", label: t("Volume (R$, dia)", "Traded (R$, day)"), num: true, fmt: (x) => big(x) },
        { key: "since", label: t("Histórico desde", "History since"), fmt: (x) => date(x) },
        ...(d.mode === "PIT" ? [{ key: "source", label: t("Preços", "Prices") } as Col<any>] : []),
      ];
      const exNote = ex.empty ? t("Sem posições no LEDGER: exposição não calculada.", "No LEDGER holdings: exposure not computed.")
        : ex.error ? t(`Exposição indisponível: ${ex.error}.`, `Exposure unavailable: ${ex.error}.`)
        : ex.reason ? t(`Exposição indisponível: ${ex.reason}.`, `Exposure unavailable: ${ex.reason}.`)
        : t(`Regressão em ${(ex.regressors ?? []).join(", ")}. Carteira = posições atuais do LEDGER com os pesos de hoje (${Object.entries(ex.weights).map(([k, w]) => `${k} ${pct(w as number, 0)}`).join(", ")}), rebalanceada todo mês; ${ex.n_months} meses (${ex.since} → ${ex.until}); R² ${num(ex.r2, 2)}, ajustado ${num(ex.r2_adj, 2)}; vol. residual ${pct(ex.resid_vol, 1)} a.a.`,
            `Regression on ${(ex.regressors ?? []).join(", ")}. Portfolio = current LEDGER holdings at today's weights (${Object.entries(ex.weights).map(([k, w]) => `${k} ${pct(w as number, 0)}`).join(", ")}), rebalanced monthly; ${ex.n_months} months (${ex.since} → ${ex.until}); R² ${num(ex.r2, 2)}, adjusted ${num(ex.r2_adj, 2)}; residual vol ${pct(ex.resid_vol, 1)} p.a.`);
      const notes = [
        ...d.biases, d.value_note,
        t(`Painel calculado em ${d.seconds} s (cache de 6 h; históricos em cache por 12 h).`, `Panel computed in ${d.seconds} s (6 h cache; histories cached for 12 h).`),
        d.mode === "PIT" ? t(`Candidatas com preço brapi: ${d.pool} ações listadas hoje; ${d.local} tickers só do COTAHIST.`,
                             `Candidates priced by brapi: ${d.pool} stocks listed today; ${d.local} COTAHIST-only tickers.`) : "",
        ...d.notes,
        Object.keys(d.errors).length ? t(`Sem histórico: ${Object.keys(d.errors).join(", ")}.`, `No history: ${Object.keys(d.errors).join(", ")}.`) : "",
      ].filter(Boolean).join(" ");
      // Terminal layout: the summary chips stay on top, the screen's sections go in numbered tabs (it was 6–7 panel
      // heights of scroll): 1) factors (chart + statistics), 2) portfolio exposure and correlations, 3) monthly
      // returns, 4) universe, coverage and notes.
      const strip = el("div", { class: "kpis sm qf-kpis" },
        chip(t("Universo", "Universe"), d.mode === "PIT" ? `PIT · ${d.universe.length} ${t("ações no último mês", "stocks last month")}` : `${d.universe.length} ${t("ações", "stocks")}`,
             "", d.mode === "PIT" ? t("Empresas listadas em cada data (CVM), com preço", "Companies listed on each date (CVM), with prices") : t("Lista de hoje", "Today's list")),
        chip(t("Período", "Period"), `${d.since} → ${d.until}`), chip(t("Meses", "Months"), String(d.months)),
        ...d.stats.filter((s: any) => s.id !== "MKT").map((s: any) => chip(s.id, signed(s.ann, 1), signClass(s.ann), t("Média anualizada", "Annualised mean"))));
      const pg = (...kids: (HTMLElement | null)[]) => el("div", { class: "pf-page" }, ...kids);
      const tabs = pageTabs(v, [
        { label: t("Fatores", "Factors"), build: () => pg(chart.area,
            sec(t("Fatores (long–short mensal, terços)", "Factors (monthly long–short, terciles)"), table(d.stats, stCols))) },
        { label: t("Exposição e correlações", "Exposure and correlations"), build: () => pg(
            sec(t("Exposição da carteira atual (regressão mensal)", "Current portfolio exposure (monthly regression)"),
              ex.coef ? table(ex.coef, exCols) : null, el("div", { class: "note" }, exNote)),
            sec(t("Correlações entre fatores", "Factor correlations"), table(corrRows, corrCols))) },
        { label: t("Retornos mensais", "Monthly returns"), build: () => pg(sec(t("Retornos mensais", "Monthly returns"), table(months, mCols))) },
        { label: t("Universo e cobertura", "Universe and coverage"), build: () => pg(
            sec(d.mode === "PIT" ? t("Universo (último mês, ponto-no-tempo)", "Universe (last month, point in time)") : t("Universo (lista de hoje)", "Universe (today's list)"),
              table(d.universe, uCols, { sortable: true })),
            ...coverageBlock(v, [...(d.coverage ?? [])].reverse(), d.cotahist),
            el("div", { class: "note" }, notes)) },
      ], { strip, start: 0 });
      fill(v.body, tabs.el);
      chart.draw();
      v.setExport(() => tableExport(`fatores_${window}_${size}${d.mode === "PIT" ? "_pit" : ""}`, months, mCols));
      v.status({ source: d.mode === "PIT" ? t("CVM (cadastro, FCA, ITR/DFP, FRE) · brapi + COTAHIST · retorno total · CDI: BCB SGS 12", "CVM (cadastro, FCA, ITR/DFP, FRE) · brapi + COTAHIST · total return · CDI: BCB SGS 12")
                                          : t("brapi (lista e preços) · CVM (ações, balanços) · retorno total · CDI: BCB SGS 12", "brapi (list and prices) · CVM (shares, statements) · total return · CDI: BCB SGS 12"),
                 base: `${d.mode === "PIT" ? "PIT · " : ""}${size.slice(1)} ${t("ações", "stocks")} · ${window} · ${t("terços", "terciles")}`, badge: "fresh", badgeText: t("calculado", "computed") });
    } catch (e) {
      showError(v, e);
    }
  },
});
