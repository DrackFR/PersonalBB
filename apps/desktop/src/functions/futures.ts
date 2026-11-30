// FUT: B3 futures from brapi Pro — contracts table, DI curve (rate vs DU + forwards), contract history.
import { portfolioToggle } from "./futoptions";
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, pct, signClass, t } from "../format";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { seg } from "./macrokit";

// Fallback chips before the first response (the worker sends its own list in `roots`).
const ROOTS = ["DI1", "DAP", "DDI", "DOL", "WDO", "IND", "WIN", "BGI", "CCM", "ICF", "SJC"];
const GENERICS = ["C1", "C2", "C3"];
const isSymbol = (s: string) => /^[A-Z0-9]{3}[FGHJKMNQUVXZ]\d{2}$/.test(s);
const isRoot = (s: string) => /^[A-Z0-9]{3}$/.test(s);
const sect = (s: string) => el("div", { class: "sect" }, s);
const rate = (x: any) => (x == null ? null : pct(x, 3));

// ------------------------------------------------------------------ SVG helpers
const NS = "http://www.w3.org/2000/svg";
function s(tag: string, attrs: Record<string, any> = {}, ...children: (Node | string | null | false | undefined)[]): SVGElement {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v !== undefined && v !== null && v !== false) e.setAttribute(k, String(v));
  for (const c of children) if (c !== null && c !== undefined && c !== false) e.append(c instanceof Node ? c : document.createTextNode(c));
  return e;
}

/** Round axis ticks covering [lo, hi]. */
function ticks(lo: number, hi: number, n = 5): number[] {
  const span = hi - lo || Math.abs(hi) || 1;
  const raw = span / n;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((x) => x >= raw) ?? raw;
  const out: number[] = [];
  for (let x = Math.ceil(lo / step) * step; x <= hi + step * 1e-9; x += step) out.push(+x.toFixed(10));
  return out;
}

const W = 860, H = 250, PAD = { l: 58, r: 14, t: 14, b: 26 };
function frame(xs: [number, number], ys: [number, number]) {
  const sx = (x: number) => PAD.l + ((x - xs[0]) / (xs[1] - xs[0] || 1)) * (W - PAD.l - PAD.r);
  const sy = (y: number) => H - PAD.b - ((y - ys[0]) / (ys[1] - ys[0] || 1)) * (H - PAD.t - PAD.b);
  return { sx, sy };
}

function svgRoot(label: string): SVGElement {
  return s("svg", { viewBox: `0 0 ${W} ${H}`, width: "100%", role: "img", "aria-label": label,
                    style: "display:block;max-height:280px;font-size:10.5px;font-family:var(--mono)" });
}

function yAxis(svg: SVGElement, yt: number[], sy: (y: number) => number, fmt: (y: number) => string) {
  for (const y of yt) {
    svg.append(s("line", { x1: PAD.l, x2: W - PAD.r, y1: sy(y), y2: sy(y), stroke: "var(--chart-grid)" }),
      s("text", { x: PAD.l - 6, y: sy(y) + 3.5, "text-anchor": "end", fill: "var(--text-muted)" }, fmt(y)));
  }
}

// ------------------------------------------------------------------ DI curve chart
function curveChart(curve: any, onPick: (sym: string) => void): SVGElement {
  const vs: any[] = curve.vertices;
  const grid: any[] = curve.grid;
  const ys = [...vs.map((v) => v.rate), ...vs.map((v) => v.forward)].filter((x) => x != null) as number[];
  const lo = Math.min(...ys), hi = Math.max(...ys), pad = (hi - lo) * 0.08 || 0.002;
  const maxDu = vs[vs.length - 1].du;
  const { sx, sy } = frame([0, maxDu], [lo - pad, hi + pad]);
  const svg = svgRoot(t("Curva DI: taxa por DU e taxas a termo", "DI curve: rate by business days and forward rates"));
  yAxis(svg, ticks(lo - pad, hi + pad), sy, (y) => num(y * 100, 2) + "%");
  // x axis: one tick per 252 DU (≈ 1 year), plus 63 DU marks on the short end
  const xt = maxDu > 600 ? Array.from({ length: Math.floor(maxDu / 252) }, (_, i) => (i + 1) * 252)
    : Array.from({ length: Math.floor(maxDu / 63) }, (_, i) => (i + 1) * 63);
  for (const x of xt) {
    svg.append(s("line", { x1: sx(x), x2: sx(x), y1: PAD.t, y2: H - PAD.b, stroke: "var(--chart-grid)" }),
      s("text", { x: sx(x), y: H - PAD.b + 13, "text-anchor": "middle", fill: "var(--text-muted)" },
        maxDu > 600 ? `${x / 252}a · ${x}` : `${x}`));
  }
  svg.append(s("text", { x: W - PAD.r, y: H - 2, "text-anchor": "end", fill: "var(--text-muted)" }, t("DU (dias úteis)", "DU (business days)")));
  // forwards: constant between consecutive vertices (flat-forward), drawn as steps
  let step = "";
  for (const v of vs) step += `M${sx(v.forward_from_du).toFixed(1)},${sy(v.forward).toFixed(1)}H${sx(v.du).toFixed(1)}`;
  svg.append(s("path", { d: step, stroke: "var(--series-2)", "stroke-width": 2, fill: "none", opacity: 0.85 }));
  // spot curve: flat-forward grid + vertices
  const line = grid.filter((g) => g.rate != null).map((g, i) => `${i ? "L" : "M"}${sx(g.du).toFixed(1)},${sy(g.rate).toFixed(1)}`).join("");
  svg.append(s("path", { d: line, stroke: "var(--accent)", "stroke-width": 1.6, fill: "none" }));
  for (const v of vs) {
    const dot = s("circle", { cx: sx(v.du), cy: sy(v.rate), r: 3, fill: "var(--accent)", style: "cursor:pointer" },
      s("title", {}, `${v.symbol} · ${date(v.expiry)} · ${v.du} DU\n${t("taxa", "rate")} ${pct(v.rate, 3)} · ${t("a termo", "forward")} ${pct(v.forward, 3)}`));
    dot.addEventListener("click", () => onPick(v.symbol));
    svg.append(dot);
  }
  // legend
  svg.append(s("rect", { x: PAD.l + 8, y: PAD.t + 2, width: 10, height: 3, fill: "var(--accent)" }),
    s("text", { x: PAD.l + 22, y: PAD.t + 7, fill: "var(--text-primary)" }, t("taxa de ajuste (interp. flat-forward)", "settlement rate (flat-forward interp.)")),
    s("rect", { x: PAD.l + 8, y: PAD.t + 14, width: 10, height: 3, fill: "var(--series-2)" }),
    s("text", { x: PAD.l + 22, y: PAD.t + 19, fill: "var(--text-primary)" }, t("taxa a termo entre vencimentos", "forward rate between maturities")));
  return svg;
}

// ------------------------------------------------------------------ history chart
function historyChart(h: any, isRate: boolean): SVGElement {
  const bars: any[] = h.bars.filter((b: any) => (isRate ? (b.settle_rate ?? b.close) : (b.settle ?? b.close)) != null);
  const val = (b: any) => (isRate ? (b.settle_rate ?? b.close) : (b.settle ?? b.close)) as number;
  const vals = bars.map(val);
  const lo = Math.min(...vals), hi = Math.max(...vals), pad = (hi - lo) * 0.06 || Math.abs(hi) * 0.01 || 1;
  const { sx, sy } = frame([0, Math.max(1, bars.length - 1)], [lo - pad, hi + pad]);
  const svg = svgRoot(t(`Histórico de ${h.symbol}`, `${h.symbol} history`));
  yAxis(svg, ticks(lo - pad, hi + pad), sy, (y) => (isRate ? num(y * 100, 2) + "%" : num(y, y >= 1000 ? 0 : 2)));
  // volume (bottom 18 %)
  const vmax = Math.max(1, ...bars.map((b) => b.volume ?? 0));
  const bw = Math.max(1, (W - PAD.l - PAD.r) / bars.length - 0.5);
  const base = H - PAD.b;
  bars.forEach((b, i) => {
    if (!b.volume) return;
    const hgt = (b.volume / vmax) * (H - PAD.t - PAD.b) * 0.18;
    svg.append(s("rect", { x: sx(i) - bw / 2, y: base - hgt, width: bw, height: hgt, fill: "var(--chart-volume)" }));
  });
  // x labels: ~6 dates
  const every = Math.max(1, Math.ceil(bars.length / 6));
  bars.forEach((b, i) => {
    if (i % every && i !== bars.length - 1) return;
    svg.append(s("text", { x: sx(i), y: H - PAD.b + 13, "text-anchor": i === bars.length - 1 ? "end" : "middle", fill: "var(--text-muted)" }, date(b.date)));
  });
  // roll marks for generic series
  for (const seg of h.segments ?? []) {
    const i = bars.findIndex((b) => b.date >= seg.from);
    if (i <= 0) continue;
    svg.append(s("line", { x1: sx(i), x2: sx(i), y1: PAD.t, y2: base, stroke: "var(--text-muted)", "stroke-dasharray": "3 3" }),
      s("text", { x: sx(i) + 3, y: PAD.t + 9, fill: "var(--text-muted)" }, seg.symbol));
  }
  const d = bars.map((b, i) => `${i ? "L" : "M"}${sx(i).toFixed(1)},${sy(val(b)).toFixed(1)}`).join("");
  svg.append(s("path", { d, stroke: "var(--chart-line)", "stroke-width": 1.3, fill: "none" }));
  // hover readout: invisible columns with native tooltips
  bars.forEach((b, i) => {
    const tip = [`${date(b.date)}${b.contract ? ` · ${b.contract}` : ""}`,
      isRate ? `${t("taxa ajuste", "settle rate")} ${pct(b.settle_rate, 3)} · PU ${num(b.pu ?? b.settle, 2)}${b.du != null ? ` · ${b.du} DU` : ""}`
        : `${t("ajuste", "settle")} ${num(b.settle, 2)} · ${t("último", "last")} ${num(b.close, 2)}`,
      `${t("contratos", "contracts")} ${big(b.volume)} · ${t("negócios", "trades")} ${big(b.trades)}`].join("\n");
    svg.append(s("rect", { x: sx(i) - bw / 2, y: PAD.t, width: Math.max(bw, 2), height: base - PAD.t, fill: "transparent" }, s("title", {}, tip)));
  });
  return svg;
}

// ------------------------------------------------------------------ table
function columns(isRate: boolean): Col<any>[] {
  const common: Col<any>[] = [
    { key: "symbol", label: t("Contrato", "Contract"), title: (r) => r.description ?? undefined },
    { key: "expiry", label: t("Vencimento", "Expiry"), fmt: (x) => date(x),
      title: (r) => r.expiry_rule_ok === false ? t(`Regra local indica ${date(r.expiry_rule)}`, `Local rule says ${date(r.expiry_rule)}`) : undefined,
      cls: (_, r) => (r.expiry_rule_ok === false ? "down" : "") },
    { key: "du", label: "DU", num: true, fmt: (x) => num(x, 0), headTitle: t("Dias úteis da sessão até o vencimento", "Business days from the session to expiry") },
  ];
  const tail: Col<any>[] = [
    { key: "volume", label: t("Contratos", "Contracts"), num: true, fmt: (x) => big(x) },
    { key: "trades", label: t("Negócios", "Trades"), num: true, fmt: (x) => big(x, 0) },
    { key: "financial_volume", label: t("Vol. fin.", "Fin. vol."), num: true, fmt: (x) => big(x) },
    { key: "open_interest", label: t("Em aberto", "Open int."), num: true, fmt: (x) => big(x),
      headTitle: t("Não fornecido pela brapi", "Not provided by brapi") },
  ];
  if (isRate) {
    return [...common,
      { key: "rate", label: t("Taxa ajuste", "Settle rate"), num: true, fmt: rate },
      { key: "close", label: t("Último", "Last"), num: true, fmt: rate },
      { key: "chg_bp", label: "Δ bp", num: true, fmt: (x) => (x == null ? null : `${x > 0 ? "+" : ""}${num(x, 1)}`), cls: (x) => signClass(x),
        headTitle: t("Taxa de ajuste vs. sessão anterior guardada localmente", "Settle rate vs. previous session stored locally") },
      { key: "change_pct", label: t("Var. % (brapi)", "Chg % (brapi)"), num: true, fmt: (x) => (x == null ? null : num(x, 2)), cls: (x) => signClass(x),
        headTitle: t("Oscilação informada pela brapi; unidade não documentada para taxa", "brapi oscillation; unit undocumented for rates") },
      { key: "pu", label: "PU", num: true, fmt: (x) => num(x, 2), headTitle: "100.000 / (1+i)^(DU/252)" },
      { key: "dv01", label: "DV01 R$", num: true, fmt: (x) => num(x, 2), headTitle: t("R$ por contrato por 1 bp", "R$ per contract per 1 bp") },
      ...tail];
  }
  return [...common,
    { key: "close", label: t("Último", "Last"), num: true, fmt: (x) => num(x, 2) },
    { key: "settle", label: t("Ajuste", "Settle"), num: true, fmt: (x) => num(x, 2) },
    { key: "chg", label: t("Var. ajuste", "Settle chg"), num: true, fmt: (x) => (x == null ? null : `${x > 0 ? "+" : ""}${num(x, 2)}`), cls: (x) => signClass(x),
      headTitle: t("vs. sessão anterior guardada localmente", "vs. previous session stored locally") },
    { key: "change_pct", label: t("Var. %", "Chg %"), num: true, fmt: (x) => (x == null ? null : `${x > 0 ? "+" : ""}${num(x, 2)}%`), cls: (x) => signClass(x) },
    { key: "multiplier", label: t("Mult.", "Mult."), num: true, fmt: (x) => num(x, x < 1 ? 2 : 0), headTitle: t("R$ por ponto", "R$ per point") },
    { key: "notional", label: t("Nocional R$", "Notional R$"), num: true, fmt: (x) => big(x) },
    ...tail];
}

// ------------------------------------------------------------------ FUT
register({
  name: "FUT",
  title: ["Futuros B3", "B3 futures"],
  tails: [...ROOTS, ...GENERICS],
  usage: "FUT <DI1|DOL|WDO|WIN|IND|…> [contrato|C1|C2]",
  help: [
    "Futuros da B3 via brapi Pro (requer BRAPI_TOKEN; sem token só WIN e WDO): todos os vencimentos de uma raiz com ajuste, último, volume, negócios e DU até o vencimento. DI1: taxa de ajuste, PU = 100.000/(1+i)^(DU/252), DV01 (R$ por contrato por bp) e a curva DI (estrutura a termo) com interpolação flat-forward e taxas a termo entre vencimentos. Vencimentos conferidos com regras locais (DI1/DOL: 1º dia útil; WIN/IND: quarta-feira mais próxima do dia 15 dos meses pares). C1/C2 = genérico (1º/2º vencimento) costurado sem ajuste, rolando N pregões antes do último negócio (convenção; roll=). Clique num contrato (linha ou ponto da curva) para ver o histórico. Dados de fim de dia, histórico de ~1 ano; contratos em aberto não são fornecidos.",
    "B3 futures from brapi Pro (needs BRAPI_TOKEN; without one only WIN and WDO): every maturity of a root with settlement, last, volume, trades and business days (DU) to expiry. DI1: settlement rate, PU = 100,000/(1+i)^(DU/252), DV01 (R$ per contract per bp) and the DI curve (term structure) with flat-forward interpolation and forward rates between maturities. Expiries are checked against local rules (DI1/DOL: first business day; WIN/IND: Wednesday closest to the 15th of even months). C1/C2 = generic (1st/2nd maturity) stitched without adjustment, rolling N sessions before the last trading day (convention; roll=). Click a contract (row or curve point) for its history. End-of-day data, ~1 year of history; open interest is not provided.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const first = tails.find((x) => isRoot(x) || isSymbol(x));
    if (!first) {
      return emptyState(v, "Informe a raiz do futuro, ex.: FUT DI1", "Give a futures root, e.g. FUT DI1",
        ["FUT DI1", "FUT DOL", "FUT WIN", "FUT IND"]);
    }
    const root = first.slice(0, 3);
    const pick = tails.find((x) => isSymbol(x) || GENERICS.includes(x));
    const load = async (refresh = false) => {
      toolbar(v, root, load);
      loading(v, "brapi Pro");
      try {
        const d = await api(`/api/fut/${root}?${qs({ refresh: refresh ? 1 : undefined })}`, { signal: v.signal });
        toolbar(v, root, load, d.roots);
        renderBoard(v, d, pick);
      } catch (e) {
        showError(v, e);
      }
    };
    await load();
  },
});

function toolbar(v: View, root: string, load: (refresh?: boolean) => void, roots?: any[]) {
  const list: { root: string; pt?: string; en?: string }[] = roots ?? ROOTS.map((r) => ({ root: r }));
  v.tool.replaceChildren(
    seg(list.map((r) => ({ label: r.root, on: r.root === root, title: r.pt ? t(r.pt, r.en ?? r.pt) : undefined, run: () => v.retail([r.root]) }))),
    el("span", { class: "tb-gap" }),
    portfolioToggle(v, () => void load()),
    el("button", { class: "btn", onclick: () => v.run(`FUTOPT ${root}`) }, "Opções"),
    el("button", { class: "btn", onclick: () => load(true), title: t("Ignorar cache e consultar a brapi", "Bypass cache and query brapi") },
      t("Atualizar", "Refresh")));
}

function renderBoard(v: View, d: any, pick?: string) {
  const rows: any[] = d.rows ?? [];
  if (!rows.length) return emptyState(v, `Sem contratos para ${d.root}`, `No contracts for ${d.root}`, ["FUT DI1", "FUT WIN"]);
  const isRate = rows.some((r) => r.quotation_type === "rate");
  const live = rows.filter((r) => !r.expired);
  const cols = columns(isRate);
  const histBox = el("div", {});
  const quoteBox = el("div");
  void showQuotes(v, quoteBox, live.slice(0, 20).map((r) => r.symbol), isRate);
  const showHist = (sym: string) => loadHistory(v, histBox, d.root, sym, isRate);
  const grid = table(live, cols, { sortable: true, numbered: true, onRow: (r) => showHist(r.symbol) });
  const g = d.generic ?? {};
  const rule = d.rule;
  const mismatches = rows.filter((r) => r.expiry_rule_ok === false).map((r) => r.symbol);
  fill(v.body,
    el("div", { class: "chips", style: { padding: "6px 8px" } },
      el("span", { class: "covchip" }, `${t("Sessão", "Session")} ${date(d.session)} · ${live.length} ${t("vencimentos", "maturities")}`),
      g.c1 ? el("span", { class: "covchip", title: t(`Rolagem ${g.roll_days} pregão(ões) antes do último negócio (convenção)`, `Roll ${g.roll_days} session(s) before the last trading day (convention)`) },
        `C1 ${g.c1.symbol}${g.c2 ? ` · C2 ${g.c2.symbol}` : ""} · ${t("rola em", "rolls on")} ${date(g.c1.roll_date)}`) : null,
      rule ? el("span", { class: "covchip", title: rule.verified ? t("Regra conferida com os vencimentos da brapi", "Rule checked against brapi expiries") : t("Regra inferida", "Inferred rule") },
        `${t("Vencimento", "Expiry")}: ${t(rule.pt, rule.en)}${rule.verified ? "" : ` (${t("inferida", "inferred")})`}`)
        : el("span", { class: "covchip" }, t("Sem regra local de vencimento: datas da brapi", "No local expiry rule: brapi dates")),
      mismatches.length ? el("span", { class: "covchip down" }, `${t("Vencimento difere da regra", "Expiry differs from rule")}: ${mismatches.join(", ")}`) : null,
      ...(d.errors ?? []).map((e: string) => el("span", { class: "covchip down" }, e))),
    d.fixture ? el("div", { class: "note" }, t("Dados FICTÍCIOS (modo fixtures) — apenas para testar a interface.", "FICTIONAL data (fixtures mode) — UI testing only.")) : null,
    d.curve?.vertices?.length ? sect(t("Curva DI (estrutura a termo)", "DI curve (term structure)")) : null,
    d.curve?.vertices?.length ? el("div", { style: { padding: "0 6px" } }, curveChart(d.curve, showHist)) : null,
    sect(t(`Contratos ${d.root}`, `${d.root} contracts`)),
    grid,
    quoteBox,
    histBox,
    el("div", { class: "note" }, ...(d.limits ?? []).map((l: any) => el("div", {}, t(l.pt, l.en)))));
  const first = rows[0];
  v.subtitle(`${d.root}${first?.description ? ` · ${first.description}` : ""}`);
  v.setExport(() => tableExport(`fut_${d.root}_${d.session}`, live, cols));
  v.status({ source: d.source, event: d.session, ingested: d.ingested_at,
             base: isRate ? t("taxa % a.a. (DU/252); PU em R$", "rate % p.a. (DU/252); PU in R$") : t("preço de ajuste", "settlement price"),
             ...sourceBadge(d.source, d.ingested_at, 60 * 18, d.stale) });
  const start = pick ?? d.focus ?? (g.c1 ? "C1" : live[0]?.symbol);
  if (start) showHist(start);
}

async function loadHistory(v: View, box: HTMLElement, root: string, contract: string, isRate: boolean) {
  const chips = el("div", { class: "chips", style: { padding: "6px 8px 2px" } },
    seg(GENERICS.map((c) => ({ label: c, on: c === contract, run: () => loadHistory(v, box, root, c, isRate),
                               title: t("Genérico costurado (sem ajuste)", "Stitched generic (unadjusted)") }))));
  fill(box, sect(`${t("Histórico", "History")} · ${contract}`), chips, el("div", { class: "muted", style: { padding: "6px 8px" } }, t("Carregando…", "Loading…")));
  try {
    const h = await api(`/api/fut/${root}/history?${qs({ contract })}`, { signal: v.signal });
    const bars = h.bars ?? [];
    if (!bars.length) {
      fill(box, sect(`${t("Histórico", "History")} · ${contract}`), chips, el("div", { class: "empty" }, t("Sem histórico na fonte", "No history from the source")));
      return;
    }
    const last = bars[bars.length - 1];
    const firstBar = bars[0];
    const chg = isRate ? (last.settle_rate != null && firstBar.settle_rate != null ? (last.settle_rate - firstBar.settle_rate) * 1e4 : null)
      : (last.settle != null && firstBar.settle ? last.settle / firstBar.settle - 1 : null);
    const legend = el("div", { class: "muted", style: { padding: "2px 8px" } },
      `${h.symbol} · ${date(firstBar.date)} → ${date(last.date)} · ${bars.length} ${t("sessões", "sessions")} · `,
      isRate ? `${t("taxa ajuste", "settle rate")} ${pct(last.settle_rate, 3)} · PU ${num(last.pu ?? last.settle, 2)}${last.dv01 != null ? ` · DV01 R$ ${num(last.dv01, 2)}` : ""} · `
        : `${t("ajuste", "settle")} ${num(last.settle, 2)} · `,
      el("span", { class: signClass(chg) }, chg == null ? "" : isRate ? `${chg > 0 ? "+" : ""}${num(chg, 0)} bp` : `${chg > 0 ? "+" : ""}${num(chg * 100, 2)}%`),
      ` · ${h.source}`, h.generic ? ` · ${t("sem ajuste nas rolagens", "not back-adjusted at rolls")}` : "",
      h.stale ? ` · ${t("desatualizado", "stale")}` : "");
    fill(box, sect(`${t("Histórico", "History")} · ${h.symbol}`), chips, legend,
      el("div", { style: { padding: "0 6px" } }, historyChart(h, isRate)),
      ...(h.errors ?? []).map((e: string) => el("div", { class: "note" }, e)));
  } catch (e) {
    if ((e as any)?.name === "AbortError") return;
    fill(box, sect(`${t("Histórico", "History")} · ${contract}`), chips,
      el("div", { class: "err", role: "alert" }, e instanceof Error ? e.message : String(e)));
  }
}


async function showQuotes(v: View, box: HTMLElement, symbols: string[], isRate: boolean) {
  if (!symbols.length) return;
  try {
    const d = await api(`/api/fut-quotes?${qs({ symbols: symbols.join(",") })}`, { signal: v.signal });
    fill(box, sect(t("Últimas cotações da sess?o", "Latest session quotes")),
      el("span", { class: "covchip", title: d.brapi_error }, d.source),
      table(d.quotes, [
        { key: "symbol", label: t("Contrato", "Contract") },
        { key: "date", label: t("Sessão", "Session"), fmt: date },
        { key: "close", label: t("Último", "Last"), fmt: (x) => isRate ? rate(x) : num(x, 2) },
        { key: "settle", label: t("Ajuste", "Settlement"), fmt: (x) => num(x, 2) },
        { key: "volume", label: t("Contratos", "Contracts"), fmt: (x) => big(x, 0) },
      ], { sortable: true }));
  } catch (error) {
    fill(box, el("div", { class: "note" }, String(error)));
  }
}
