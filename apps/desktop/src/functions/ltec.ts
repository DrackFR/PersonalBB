// LTEC / CTEC — chart pattern search (worker: chartpat.py; GET /api/chartpat/<TICKER>, /api/chartpat/scan,
// /api/chartpat/types). Two modes, both driven by tail tokens so the panel keeps them:
//   LTEC <TICKER> [6M|1Y|2Y|3Y|5Y|10Y|MAX] [5%|ATR2.5] [<pattern codes or groups>…] [AAAA-MM-DD]
//       one security: candles with the swing pivots, the selected pattern's points, lines, breakout and target;
//       the table of patterns (click a row to draw it); the in-sample hit rate per type; the rules.
//   LTEC [IBOV|IBRA|SMLL|…|SPX|SP500|NDX|DJIA|RUT] [10D] [FORMING|CONFIRMED|FAILED|ANY] [<codes>…] [5%|ATR2.5] [<period>]
//       the members of an index (≤ 100, the largest), each with its most recent pattern within N sessions, sorted by
//       quality; the scan runs in the worker's background and this screen polls its progress. A row opens the ticker.
// Pattern codes: HS IHS DT DB TT TB AT DST ST RECT RW FW BF BRF BP BRP CUP; groups: TRIANGLES WEDGES FLAGS PENNANTS
// TOPS BOTTOMS DOUBLE TRIPLE HSALL.
import "./ltec.css";
import { CandlestickSeries, LineSeries, createChart, createSeriesMarkers, type IChartApi, type SeriesMarker, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { chartTheme, cssVar, onThemeChange } from "../design/theme";
import { date, num, pct, t } from "../format";
import type { MenuItem } from "../menus";
import { actBtn, head, kvStrip, menuAct, numberKeys, pageTabs, redBar } from "../screen";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";

// ---------------------------------------------------------------- tails

const PERIODS = ["6M", "1Y", "2Y", "3Y", "5Y", "10Y", "MAX"];
const STATES = ["FORMING", "CONFIRMED", "FAILED", "ANY"];
const CODES = ["HS", "IHS", "DT", "DB", "TT", "TB", "AT", "DST", "ST", "RECT", "RW", "FW", "BF", "BRF", "BP", "BRP", "CUP"];
const GROUPS = ["TRIANGLES", "WEDGES", "FLAGS", "PENNANTS", "TOPS", "BOTTOMS", "DOUBLE", "TRIPLE", "HSALL"];
const B3_INDEXES = ["IBOV", "IBRA", "SMLL", "IBXX", "IBXL", "MLCX", "IDIV", "IVBX", "IGCX", "IGCT", "IGNM", "ITAG", "ICO2", "ISEE",
  "IFNC", "IMAT", "INDX", "ICON", "IEEX", "UTIL", "IMOB", "IFIX", "AGFS", "BDRX"];
const US_INDEXES = ["SPX", "SP500", "NDX", "DJIA", "RUT"];
const MENU_UNIVERSES: [code: string, pt: string, en: string][] = [
  ["IBOV", "Ibovespa", "Ibovespa"], ["IBRA", "IBrA (Brasil Amplo)", "IBrA (Brazil Broad)"], ["IBXX", "IBrX 100", "IBrX 100"],
  ["SMLL", "Small Cap", "Small Cap"], ["IDIV", "Dividendos", "Dividends"], ["SPX", "S&P 500", "S&P 500"],
  ["NDX", "Nasdaq-100", "Nasdaq-100"], ["DJIA", "Dow Jones", "Dow Jones"], ["RUT", "Russell 2000", "Russell 2000"],
];
const B3 = /^[A-Z]{4}\d{1,2}[A-Z]?$/;
const ID = /^[A-Z0-9^][A-Z0-9.^=-]{0,24}\.(US|CRYPTO|SA|L|DE|PA|T|HK|TO|IDX|CMD|FX)$/;
const DAY = /^(\d{4}-\d{2}-\d{2})$/;
const DAYS = /^(\d{1,3})D$/;
const SWING = /^(?:(\d+(?:\.\d+)?)%|ATR(\d+(?:\.\d+)?))$/;

interface Parsed { ticker: string | null; universe: string; period: string | null; swing: string | null; types: string[];
                   days: number; state: string; asof: string | null }

function parseTails(tails: string[], security?: string): Parsed {
  const tk = tails.map((x) => x.toUpperCase());
  const sw = tk.map((x) => SWING.exec(x)).find(Boolean);
  const isIndex = (x: string) => B3_INDEXES.includes(x) || US_INDEXES.includes(x);
  const ticker = security?.toUpperCase() || tk.find((x) => !isIndex(x) && !CODES.includes(x) && (B3.test(x) || ID.test(x))) || null;
  const dd = tk.map((x) => DAYS.exec(x)?.[1]).find(Boolean);
  return {
    ticker,
    universe: tk.find(isIndex) ?? "IBOV",
    period: tk.find((x) => PERIODS.includes(x)) ?? null,
    swing: sw ? (sw[1] ? `pct:${sw[1]}` : `atr:${sw[2]}`) : null,
    types: tk.filter((x) => CODES.includes(x) || GROUPS.includes(x)),
    days: dd ? Math.max(1, Math.min(250, Number(dd))) : 10,
    state: tk.find((x) => STATES.includes(x)) ?? "ANY",
    asof: tk.map((x) => DAY.exec(x)?.[1]).find(Boolean) ?? null,
  };
}

const swingTail = (s: string | null) => (!s ? [] : s.startsWith("pct:") ? [`${s.slice(4)}%`] : [`ATR${s.slice(4)}`]);
const toTails = (p: Parsed) => [
  ...(p.ticker ? [p.ticker] : [p.universe, `${p.days}D`, p.state]),
  ...(p.period ? [p.period] : []), ...swingTail(p.swing), ...p.types, ...(p.asof && p.ticker ? [p.asof] : [])];

// ---------------------------------------------------------------- worker shapes

type N = number | null | undefined;
interface Pt { role?: string; date: string; price: number }
interface PLine { role: string; p1: Pt; p2: Pt; draw: { date: string; value: number }[] }
interface Pattern {
  id: string; type: string; code: string; label: { pt: string; en: string }; bias: "bullish" | "bearish" | "neutral";
  direction: "up" | "down" | null; state: "forming" | "confirmed" | "failed"; reason: string | null; state_date: string;
  start: string; end: string; detected: string; points: Pt[]; lines: PLine[];
  breakout: { date: string; close: number; level: number } | null; target: N; targets: { up: number; down: number } | null;
  target_formula: { pt: string; en: string }; invalidation: N; target_hit: string | null; height: number; quality: number;
  quality_parts: Record<string, N>; distance_to_target: N;
}
interface Stat { code: string; label: { pt: string; en: string }; confirmed: number; hit: number; stop: number; timeout: number;
                 open: number; decided: number; hit_rate: N; horizon_bars: number }
interface Bar { date: string; open: number; high: number; low: number; close: number; volume: N }
interface One {
  ticker: string; name: string | null; period: string; swing: string; bars: Bar[]; n_bars: number; last: string; last_close: number;
  pivots: { date: string; price: number; kind: "H" | "L"; confirmed: string }[]; tentative: { date: string; price: number; kind: string } | null;
  patterns: Pattern[]; stats: Record<string, Stat>; notes: { pt: string; en: string }[]; assumptions: { pt: string; en: string }[];
  rules: Record<string, unknown>; source: string; ingested_at: string | null; stale: boolean;
}
interface ScanRow { ticker: string; name?: string | null; last?: string; last_close?: N; error?: { pt: string; en: string };
                    pattern?: Omit<Pattern, "points" | "lines" | "end" | "height" | "quality_parts" | "target_formula"> | null;
                    hit_rate?: { hit_rate: N; decided: N } }
interface Scan {
  status: "running" | "done" | "error"; phase: string | null; error: { pt: string; en: string } | null;
  universe: { code: string; name?: string; count?: number; requested?: number; truncated?: boolean; portfolio_date?: string | null; source?: string };
  params: { types: string[]; days: number; state: string; swing: string; period: string };
  progress: { done: number; total: number }; counts: { with_pattern: number; errors: number; scanned: number };
  rows: ScanRow[]; started_at: string; finished_at: string | null; assumptions: { pt: string; en: string }[];
}

// ---------------------------------------------------------------- formatting

const L = (x: { pt: string; en: string } | null | undefined) => (x ? t(x.pt, x.en) : "—");
const STATE_TXT: Record<string, [string, string]> = { forming: ["Em formação", "Forming"], confirmed: ["Confirmado", "Confirmed"], failed: ["Falhou", "Failed"] };
const REASON_TXT: Record<string, [string, string]> = {
  target: ["alvo atingido", "target reached"], back_inside: ["voltou para dentro", "back inside"],
  invalidated: ["invalidado", "invalidated"], expired: ["expirou", "expired"],
};
const stateText = (p: { state: string; reason: string | null }) => {
  const s = STATE_TXT[p.state] ?? [p.state, p.state];
  const r = p.reason ? REASON_TXT[p.reason] : null;
  return r ? `${t(...s)} · ${t(...r)}` : t(...s);
};
const stateCls = (p: { state: string; reason: string | null }) =>
  p.state === "failed" ? "scr-down" : p.state === "confirmed" ? (p.reason === "target" ? "scr-up ltec-hit" : "scr-up") : "ltec-forming";
const biasCls = (b: string) => (b === "bullish" ? "scr-up" : b === "bearish" ? "scr-down" : "");
const px = (v: N) => num(v ?? null, 2);
const q = (v: N) => (v == null ? "—" : num(v * 100, 0));
const targetOf = (p: { target: N; targets: { up: number; down: number } | null }) =>
  p.target != null ? px(p.target) : p.targets ? `${px(p.targets.up)} / ${px(p.targets.down)}` : "—";

/** A colour lightweight-charts can parse (#hex / rgb[a]) from the first token that resolves to one. */
const col = (...tokens: string[]) => {
  for (const tk of tokens) {
    const c = cssVar(tk);
    if (/^(#[0-9a-f]{3,8}|rgba?\()/i.test(c)) return c;
  }
  return cssVar("--chart-line") || cssVar("--text-primary");
};

// ---------------------------------------------------------------- one security

function drawChart(host: HTMLElement, d: One, sel: Pattern | null): () => void {
  host.replaceChildren();
  if (!d.bars.length) { host.append(el("div", { class: "empty" }, "—")); return () => {}; }
  const chart: IChartApi = createChart(host, { ...chartTheme(), autoSize: true, crosshair: { mode: 0 } } as any);
  const up = col("--chart-candle-up", "--up"), down = col("--chart-candle-down", "--down");
  const piv = col("--text-muted", "--chart-axis"), accent = col("--accent", "--series-1");
  const tone = sel ? (sel.bias === "bullish" ? up : sel.bias === "bearish" ? down : accent) : accent;
  const candles = chart.addSeries(CandlestickSeries, { upColor: up, downColor: down, borderVisible: false, wickUpColor: up, wickDownColor: down, priceLineVisible: false });
  candles.setData(d.bars.map((b) => ({ time: b.date as Time, open: b.open, high: b.high, low: b.low, close: b.close })));
  const line = (pts: { date: string; value: number }[], color: string, style = 0, width = 1) => {
    const data = pts.filter((x, i) => i === 0 || x.date > pts[i - 1].date).map((x) => ({ time: x.date as Time, value: x.value }));
    if (data.length < 2) return;
    chart.addSeries(LineSeries, { color, lineWidth: width as any, lineStyle: style, priceLineVisible: false, lastValueVisible: false,
                                  crosshairMarkerVisible: false }).setData(data);
  };
  const markers: SeriesMarker<Time>[] = d.pivots.map((p) => ({
    time: p.date as Time, position: p.kind === "H" ? "aboveBar" : "belowBar", shape: "circle", color: piv, size: 0.4,
  } as SeriesMarker<Time>));
  if (sel) {
    for (const ln of sel.lines) line(ln.draw, tone, ln.role === "pole" || ln.role === "rim" ? 2 : 0, ln.role === "pole" ? 1 : 2);
    const outline = sel.points.filter((p) => p.role !== "prior").map((p) => ({ date: p.date, value: p.price }));
    if (sel.type !== "bull_flag" && sel.type !== "bear_flag" && sel.type !== "bull_pennant" && sel.type !== "bear_pennant") line(outline, tone, 1, 1);
    const lastDate = d.bars[d.bars.length - 1].date;
    const from = sel.breakout?.date ?? sel.detected;
    if (sel.target != null && from < lastDate) line([{ date: from, value: sel.target }, { date: lastDate, value: sel.target }], tone, 2, 1);
    if (sel.invalidation != null && from < lastDate) line([{ date: from, value: sel.invalidation }, { date: lastDate, value: sel.invalidation }], piv, 3, 1);
    for (const p of sel.points) {
      if (p.role === "prior") continue;
      markers.push({ time: p.date as Time, position: "inBar", shape: "square", color: tone, size: 0.6, text: p.role } as SeriesMarker<Time>);
    }
    if (sel.breakout) {
      const upDir = sel.direction === "up";
      markers.push({ time: sel.breakout.date as Time, position: upDir ? "belowBar" : "aboveBar", shape: upDir ? "arrowUp" : "arrowDown",
                     color: tone, size: 1, text: t("rompimento", "breakout") } as SeriesMarker<Time>);
    }
    if (sel.target_hit) markers.push({ time: sel.target_hit as Time, position: sel.direction === "up" ? "aboveBar" : "belowBar", shape: "circle",
                                       color: tone, size: 0.8, text: t("alvo", "target") } as SeriesMarker<Time>);
  }
  markers.sort((a, b) => String(a.time).localeCompare(String(b.time)));
  createSeriesMarkers(candles, markers);
  if (sel) chart.timeScale().setVisibleRange({ from: (d.bars[Math.max(0, d.bars.findIndex((b) => b.date >= sel.start) - 20)]?.date ?? d.bars[0].date) as Time,
                                               to: d.bars[d.bars.length - 1].date as Time });
  else chart.timeScale().fitContent();
  return () => chart.remove();
}

function patternCols(): Col<Pattern>[] {
  return [
    { key: "label", label: t("Padrão", "Pattern"), fmt: (x, r) => el("span", { class: biasCls(r.bias) }, `${L(x)} (${r.code})`) },
    { key: "state", label: t("Estado", "State"), fmt: (_x, r) => stateText(r), cls: (_x, r) => stateCls(r) },
    { key: "start", label: t("Início", "Start"), fmt: (x) => date(x) },
    { key: "detected", label: t("Detectado", "Detected"), fmt: (x) => date(x), headTitle: t("Pregão em que o último pivô foi confirmado", "Session the last pivot was confirmed") },
    { key: "breakout", label: t("Rompimento", "Breakout"), fmt: (x) => (x ? date(x.date) : "—") },
    { key: "brk_px", label: t("Preço", "Price"), num: true, fmt: (_x, r) => px(r.breakout?.close), raw: (r) => r.breakout?.close ?? null },
    { key: "target", label: t("Alvo", "Target"), num: true, fmt: (_x, r) => targetOf(r), title: (r) => L(r.target_formula) },
    { key: "invalidation", label: t("Invalidação", "Invalidation"), num: true, fmt: (x) => px(x) },
    { key: "distance_to_target", label: t("Dist. alvo", "To target"), num: true, fmt: (x) => pct(x ?? null, 1) },
    { key: "target_hit", label: t("Alvo atingido", "Target hit"), fmt: (x) => date(x) },
    { key: "quality", label: t("Qualidade", "Quality"), num: true, fmt: (x) => q(x),
      title: (r) => Object.entries(r.quality_parts).map(([k, v]) => `${k} ${q(v)}`).join(" · ") },
  ];
}

function statsPage(d: One): HTMLElement {
  const rows = Object.entries(d.stats).map(([type, s]) => ({ type, ...s })).filter((s) => s.confirmed > 0);
  const tbl = rows.length
    ? table(rows, [
        { key: "label", label: t("Padrão", "Pattern"), fmt: (x, r) => `${L(x)} (${r.code})` },
        { key: "confirmed", label: t("Rompidos", "Broken out"), num: true },
        { key: "hit", label: t("Alvo antes do stop", "Target first"), num: true },
        { key: "stop", label: t("Stop antes", "Stop first"), num: true },
        { key: "timeout", label: t("Nenhum no prazo", "Neither in time"), num: true },
        { key: "open", label: t("Em aberto", "Open"), num: true },
        { key: "hit_rate", label: t("Taxa de acerto", "Hit rate"), num: true, fmt: (x, r) => (x == null ? "—" : `${pct(x, 0)} (${r.hit}/${r.decided})`) },
      ], { sortable: true })
    : el("div", { class: "empty" }, t("Nenhum padrão rompido no período.", "No pattern broke out in the period."));
  return el("div", { class: "ltec-page" },
    el("div", { class: "sect" }, t("Taxa de acerto — dentro da amostra", "Hit rate — in-sample")),
    el("p", { class: "ltec-note" }, t(
      `Neste ativo e período: rompimentos cujo alvo foi tocado antes de um fechamento além do nível de invalidação, em até ${Object.values(d.stats)[0]?.horizon_bars ?? 60} pregões. `
      + "Poucos casos, sem custos e medidos na mesma amostra em que os padrões foram achados: indicativo, não preditivo.",
      `On this security and period: breakouts whose target was touched before a close beyond the invalidation level, within ${Object.values(d.stats)[0]?.horizon_bars ?? 60} sessions. `
      + "Few cases, no costs, measured on the same sample the patterns were found in: indicative, not predictive.")),
    tbl);
}

function rulesPage(rules: Record<string, unknown>, assumptions: { pt: string; en: string }[]): HTMLElement {
  const rows = Object.entries(rules).map(([k, v]) => ({ k, v: typeof v === "object" ? JSON.stringify(v) : String(v) }));
  return el("div", { class: "ltec-page" },
    el("div", { class: "sect" }, t("Premissas", "Assumptions")),
    el("ul", { class: "ltec-list" }, ...assumptions.map((a) => el("li", {}, L(a)))),
    el("div", { class: "sect" }, t("Regras e tolerâncias (docs/chartpat.md)", "Rules and tolerances (docs/chartpat.md)")),
    table(rows, [{ key: "k", label: t("Constante", "Constant") }, { key: "v", label: t("Valor", "Value") }]));
}

async function renderOne(v: View, p: Parsed, go: (q: Partial<Parsed>) => void) {
  let refresh = false;
  let seq = 0;
  let dispose: () => void = () => {};
  let repaintNow: (() => void) | null = null;  // the current result's painter (theme changes repaint it)
  v.onDispose(() => dispose());
  v.onDispose(onThemeChange(() => repaintNow?.()));
  const right = el("span", {}, t(`Padrões gráficos — ${p.ticker}`, `Chart patterns — ${p.ticker}`));
  const periodItems = (): MenuItem[] => PERIODS.map((x) => ({ label: x, checked: (p.period ?? "2Y") === x, run: () => go({ period: x === "2Y" ? null : x }) }));
  const swingItems = (): MenuItem[] => [
    ...["ATR2", "ATR2.5", "ATR3"].map((x, i) => ({ label: `${x.slice(3)} × ATR(14)`, head: i === 0 ? t("Múltiplo do ATR", "ATR multiple") : undefined,
      checked: (p.swing ?? "atr:2.5") === `atr:${x.slice(3)}`, run: () => go({ swing: x === "ATR2.5" ? null : `atr:${x.slice(3)}` }) })),
    ...["3", "5", "8", "12"].map((x, i) => ({ label: `${x}%`, sep: i === 0, head: i === 0 ? t("Percentual", "Percent") : undefined,
      checked: p.swing === `pct:${x}`, run: () => go({ swing: `pct:${x}` }) })),
  ];
  const typeItems = (): MenuItem[] => [
    { label: t("Todos", "All"), checked: !p.types.length, run: () => go({ types: [] }) },
    ...GROUPS.map((g, i) => ({ label: g, sep: i === 0, head: i === 0 ? t("Grupos", "Groups") : undefined, checked: p.types.includes(g),
                               run: () => go({ types: p.types.includes(g) ? p.types.filter((x) => x !== g) : [...p.types, g] }) })),
    ...CODES.map((c, i) => ({ label: c, sep: i === 0, head: i === 0 ? t("Padrões", "Patterns") : undefined, checked: p.types.includes(c),
                              run: () => go({ types: p.types.includes(c) ? p.types.filter((x) => x !== c) : [...p.types, c] }) })),
  ];
  const bPer = menuAct(96, t("Período", "Period"), periodItems);
  const bSw = menuAct(97, t("Pivôs", "Swing"), swingItems);
  const bTy = menuAct(98, t("Padrões", "Patterns"), typeItems);
  const bRef = actBtn(99, t("Atualizar", "Refresh"), () => { refresh = true; void paint(); });
  const bScan = actBtn(null, t("Varrer índice", "Scan an index"), () => go({ ticker: null }));
  v.tool.replaceChildren(head(redBar({ sec: p.ticker!, acts: [bPer, bSw, bTy, bRef, bScan], right: [right] })));
  numberKeys(v, (n) => {
    const b = ({ 96: bPer, 97: bSw, 98: bTy, 99: bRef } as Record<number, HTMLElement>)[n];
    if (b) { b.click(); return true; }
    return false;
  });

  const paint = async () => {
    const my = ++seq;
    const r = refresh;
    refresh = false;
    loading(v, t("preços do CHART", "CHART prices"));
    let d: One;
    try {
      d = await api<One>(`/api/chartpat/${encodeURIComponent(p.ticker!)}?${qs({ period: p.period ?? undefined, swing: p.swing ?? undefined,
        types: p.types.length ? p.types.join(",") : undefined, asof: p.asof ?? undefined, refresh: r ? 1 : undefined })}`, { signal: v.signal, timeoutMs: 120_000 });
    } catch (e) {
      if (my === seq) showError(v, e);
      return;
    }
    if (my !== seq || v.signal.aborted) return;
    if (d.name) right.textContent = t(`Padrões gráficos — ${d.ticker} · ${d.name}`, `Chart patterns — ${d.ticker} · ${d.name}`);
    let sel: Pattern | null = d.patterns[0] ?? null;
    const chartHost = el("div", { class: "ltec-chart" });
    const info = el("div", { class: "ltec-info" });
    const counts = { forming: 0, confirmed: 0, failed: 0 } as Record<string, number>;
    for (const x of d.patterns) counts[x.state] = (counts[x.state] ?? 0) + 1;
    const showInfo = () => fill(info, sel
      ? kvStrip([
          [t("Selecionado", "Selected"), el("span", { class: biasCls(sel.bias) }, `${L(sel.label)} · ${stateText(sel)}`)],
          [t("Alvo", "Target"), targetOf(sel)], [t("Fórmula", "Formula"), L(sel.target_formula)],
          [t("Invalidação", "Invalidation"), px(sel.invalidation)], [t("Qualidade", "Quality"), q(sel.quality)],
        ])
      : el("div", { class: "ltec-note" }, t("Nenhum padrão no período com estes parâmetros.", "No pattern in the period with these parameters.")));
    const repaint = () => { dispose(); dispose = drawChart(chartHost, d, sel); showInfo(); };
    let tblHost: HTMLElement;
    const buildTable = () => table(d.patterns, patternCols(), {
      sortable: true, fit: true,
      rowClass: (r) => (sel && r.id === sel.id ? "ltec-sel" : ""),
      onRow: (r) => { sel = r; repaint(); fill(tblHost, buildTable()); },
    });
    tblHost = el("div", { class: "ltec-tbl" }, d.patterns.length ? buildTable() : el("div", { class: "empty" }, t("Nenhum padrão encontrado.", "No pattern found.")));
    const chartPage = el("div", { class: "ltec-page ltec-main" },
      kvStrip([
        [t("Último", "Last"), px(d.last_close)], [t("Data", "Date"), date(d.last)],
        [t("Padrões", "Patterns"), String(d.patterns.length)],
        [t("Em formação", "Forming"), String(counts.forming ?? 0)],
        [t("Confirmados", "Confirmed"), String(counts.confirmed ?? 0), counts.confirmed ? "scr-up" : ""],
        [t("Falharam", "Failed"), String(counts.failed ?? 0)],
        [t("Pivôs", "Swing"), d.swing], [t("Período", "Period"), d.period],
      ]),
      d.notes.length ? el("div", { class: "ltec-notes" }, ...d.notes.map((n) => el("span", {}, L(n)))) : null,
      info, chartHost, tblHost);
    const tabs = pageTabs(v, [
      { label: t("Gráfico e padrões", "Chart & patterns"), build: () => chartPage },
      { label: t("Taxa de acerto", "Hit rate"), build: () => statsPage(d) },
      { label: t("Regras", "Rules"), build: () => rulesPage(d.rules, d.assumptions) },
    ], { key: "ltec" });
    fill(v.body, tabs.el);
    repaintNow = repaint;
    repaint();
    v.setExport(() => tableExport(`ltec_${d.ticker.toLowerCase()}`, d.patterns, [
      { key: "type", label: "type" }, { key: "state", label: "state" }, { key: "reason", label: "reason" },
      { key: "start", label: "start" }, { key: "end", label: "end" }, { key: "detected", label: "detected" },
      { key: "breakout", label: "breakout_date", raw: (r) => r.breakout?.date ?? null },
      { key: "brk", label: "breakout_close", raw: (r) => r.breakout?.close ?? null },
      { key: "target", label: "target", raw: (r) => r.target ?? null },
      { key: "invalidation", label: "invalidation", raw: (r) => r.invalidation ?? null },
      { key: "target_hit", label: "target_hit" }, { key: "quality", label: "quality" },
    ]));
    v.status({
      source: d.source,
      base: t(`${d.patterns.length} padrão(ões) · pivôs ${d.swing} · ${d.period}`, `${d.patterns.length} pattern(s) · swing ${d.swing} · ${d.period}`),
      event: d.last, ingested: d.ingested_at,
      ...sourceBadge(d.source, d.ingested_at, 15, d.stale),
    });
  };
  await paint();
}

// ---------------------------------------------------------------- universe scan

async function renderScan(v: View, p: Parsed, go: (q: Partial<Parsed>) => void) {
  let refresh = false;
  let seq = 0;
  let timer: ReturnType<typeof setTimeout> | null = null;
  v.onDispose(() => { if (timer) clearTimeout(timer); });
  const right = el("span", {}, t(`Padrões gráficos — ${p.universe}`, `Chart patterns — ${p.universe}`));
  const uniItems = (): MenuItem[] => MENU_UNIVERSES.map(([c, pt, en]) => ({ label: `${c} — ${t(pt, en)}`, checked: p.universe === c, run: () => go({ universe: c }) }));
  const stateItems = (): MenuItem[] => STATES.map((s) => ({ label: s === "ANY" ? t("Qualquer", "Any") : t(...STATE_TXT[s.toLowerCase()]),
                                                            checked: p.state === s, run: () => go({ state: s }) }));
  const dayItems = (): MenuItem[] => [1, 5, 10, 20, 60].map((n) => ({ label: t(`${n} pregões`, `${n} sessions`), checked: p.days === n, run: () => go({ days: n }) }));
  const typeItems = (): MenuItem[] => [
    { label: t("Todos", "All"), checked: !p.types.length, run: () => go({ types: [] }) },
    ...GROUPS.map((g, i) => ({ label: g, sep: i === 0, checked: p.types.includes(g), run: () => go({ types: p.types.includes(g) ? p.types.filter((x) => x !== g) : [...p.types, g] }) })),
    ...CODES.map((c, i) => ({ label: c, sep: i === 0, checked: p.types.includes(c), run: () => go({ types: p.types.includes(c) ? p.types.filter((x) => x !== c) : [...p.types, c] }) })),
  ];
  const bUni = menuAct(95, t("Universo", "Universe"), uniItems);
  const bSt = menuAct(96, t("Estado", "State"), stateItems);
  const bDays = menuAct(97, t("Janela", "Window"), dayItems);
  const bTy = menuAct(98, t("Padrões", "Patterns"), typeItems);
  const bRef = actBtn(99, t("Varrer de novo", "Rescan"), () => { refresh = true; void poll(); });
  v.tool.replaceChildren(head(redBar({ acts: [bUni, bSt, bDays, bTy, bRef], right: [right] })));
  numberKeys(v, (n) => {
    const b = ({ 95: bUni, 96: bSt, 97: bDays, 98: bTy, 99: bRef } as Record<number, HTMLElement>)[n];
    if (b) { b.click(); return true; }
    return false;
  });
  const strip = el("div", { class: "ltec-strip" });
  const res = el("div", { class: "ltec-tbl" });
  let painted = false;

  const cols: Col<ScanRow>[] = [
    { key: "ticker", label: "Ticker", fmt: (x) => el("b", {}, x) },
    { key: "name", label: t("Nome", "Name"), fmt: (x, r) => (r.error ? el("span", { class: "scr-down" }, L(r.error)) : x ?? "—") },
    { key: "pattern", label: t("Padrão", "Pattern"), fmt: (x) => (x ? el("span", { class: biasCls(x.bias) }, `${L(x.label)} (${x.code})`) : "—"),
      raw: (r) => r.pattern?.type ?? null },
    { key: "state", label: t("Estado", "State"), fmt: (_x, r) => (r.pattern ? stateText(r.pattern) : "—"), cls: (_x, r) => (r.pattern ? stateCls(r.pattern) : ""),
      raw: (r) => r.pattern?.state ?? null },
    { key: "date", label: t("Data", "Date"), fmt: (_x, r) => date(r.pattern?.state_date), raw: (r) => r.pattern?.state_date ?? null },
    { key: "brk", label: t("Rompimento", "Breakout"), num: true, fmt: (_x, r) => px(r.pattern?.breakout?.close), raw: (r) => r.pattern?.breakout?.close ?? null },
    { key: "tgt", label: t("Alvo", "Target"), num: true, fmt: (_x, r) => (r.pattern ? targetOf(r.pattern) : "—"), raw: (r) => r.pattern?.target ?? null },
    { key: "dist", label: t("Dist. alvo", "To target"), num: true, fmt: (_x, r) => pct(r.pattern?.distance_to_target ?? null, 1),
      raw: (r) => r.pattern?.distance_to_target ?? null },
    { key: "q", label: t("Qualidade", "Quality"), num: true, fmt: (_x, r) => q(r.pattern?.quality), raw: (r) => r.pattern?.quality ?? null },
    { key: "hr", label: t("Acerto (amostra)", "Hit rate (in-sample)"), num: true,
      headTitle: t("Taxa de acerto do tipo neste ativo, dentro da amostra (casos decididos)", "This type's hit rate on this security, in-sample (decided cases)"),
      fmt: (_x, r) => (r.hit_rate?.hit_rate == null ? "—" : `${pct(r.hit_rate.hit_rate, 0)} (${r.hit_rate.decided})`), raw: (r) => r.hit_rate?.hit_rate ?? null },
  ];

  const poll = async () => {
    const my = ++seq;
    if (timer) { clearTimeout(timer); timer = null; }
    const r = refresh;
    refresh = false;
    if (!painted) loading(v, t("membros do índice e preços do CHART", "index members and CHART prices"));
    let d: Scan;
    try {
      d = await api<Scan>(`/api/chartpat/scan?${qs({ universe: p.universe, days: p.days, state: p.state.toLowerCase(), period: p.period ?? undefined,
        swing: p.swing ?? undefined, types: p.types.length ? p.types.join(",") : undefined, refresh: r ? 1 : undefined })}`, { signal: v.signal, timeoutMs: 60_000 });
    } catch (e) {
      if (my === seq) showError(v, e);
      painted = false;
      return;
    }
    if (my !== seq || v.signal.aborted) return;
    if (!painted) { fill(v.body, el("div", { class: "ltec-page ltec-main" }, strip, res)); painted = true; }
    const u = d.universe;
    if (u.name) right.textContent = t(`Padrões gráficos — ${u.name}`, `Chart patterns — ${u.name}`);
    const running = d.status === "running";
    fill(strip, kvStrip([
      [t("Situação", "Status"), running ? (d.phase === "members" ? t("listando membros…", "listing members…") : t(`varrendo ${d.progress.done}/${d.progress.total}`, `scanning ${d.progress.done}/${d.progress.total}`))
        : d.status === "error" ? t("erro", "error") : t("concluído", "done"), d.status === "error" ? "scr-down" : ""],
      [t("Com padrão", "With a pattern"), String(d.counts.with_pattern), d.counts.with_pattern ? "scr-up" : ""],
      d.counts.errors ? [t("Erros", "Errors"), String(d.counts.errors), "scr-down"] : null,
      [t("Universo", "Universe"), u.count != null ? `${u.count}${u.truncated ? t(` de ${u.requested}`, ` of ${u.requested}`) : ""}` : "—", u.truncated ? "scr-down" : ""],
      [t("Janela", "Window"), t(`${d.params.days} pregões`, `${d.params.days} sessions`)],
      [t("Estado", "State"), d.params.state === "any" ? t("qualquer", "any") : t(...STATE_TXT[d.params.state])],
      [t("Pivôs", "Swing"), d.params.swing], [t("Período", "Period"), d.params.period],
      u.portfolio_date ? [t("Carteira", "Portfolio"), date(u.portfolio_date)] : null,
    ]), running ? el("progress", { class: "ltec-progress", max: Math.max(1, d.progress.total), value: d.progress.done }) : null,
      d.error ? el("div", { class: "ltec-notes scr-down" }, L(d.error)) : null,
      el("div", { class: "ltec-notes" }, t("Taxa de acerto dentro da amostra, no próprio ativo; padrões são leituras mecânicas, não recomendação.",
                                           "Hit rate in-sample, on the security itself; patterns are mechanical readings, not a recommendation.")));
    const rows = d.rows;
    fill(res, rows.length ? table(rows, cols, {
      sortable: true, fit: true, sec: (r) => r.ticker,
      rowClass: (r) => (r.pattern ? "" : "ltec-none"),
      onRow: (r) => { if (!r.error) go({ ticker: r.ticker }); },
    }) : el("div", { class: "empty" }, running ? t("Aguardando os primeiros resultados…", "Waiting for the first results…") : t("Nenhum ativo.", "No security.")));
    v.setExport(() => tableExport(`ltec_scan_${u.code.toLowerCase()}`, rows, [
      { key: "ticker", label: "ticker" }, { key: "name", label: "name" },
      { key: "type", label: "pattern", raw: (r) => r.pattern?.type ?? null },
      { key: "state", label: "state", raw: (r) => r.pattern?.state ?? null },
      { key: "date", label: "state_date", raw: (r) => r.pattern?.state_date ?? null },
      { key: "brk", label: "breakout_close", raw: (r) => r.pattern?.breakout?.close ?? null },
      { key: "tgt", label: "target", raw: (r) => r.pattern?.target ?? null },
      { key: "dist", label: "distance_to_target", raw: (r) => r.pattern?.distance_to_target ?? null },
      { key: "q", label: "quality", raw: (r) => r.pattern?.quality ?? null },
      { key: "hr", label: "hit_rate_in_sample", raw: (r) => r.hit_rate?.hit_rate ?? null },
    ]));
    const src = `${u.source ?? "—"} + ${t("preços do CHART", "CHART prices")}`;
    v.status({
      source: src,
      base: t(`${d.counts.with_pattern}/${d.counts.scanned} com padrão em ${d.params.days} pregões`, `${d.counts.with_pattern}/${d.counts.scanned} with a pattern within ${d.params.days} sessions`),
      event: d.finished_at ?? d.started_at,
      ...(running ? { badge: "stale" as const, badgeText: t("varrendo", "scanning") } : sourceBadge(src, d.finished_at, 15, d.status === "error")),
    });
    if (running) timer = setTimeout(() => { if (my === seq && !v.signal.aborted) void poll(); }, 1500);
  };
  await poll();
}

// ---------------------------------------------------------------- registration

register({
  name: "LTEC",
  aliases: ["CTEC"],
  title: ["Busca de padrões gráficos", "Chart pattern search"],
  tails: [...PERIODS, ...STATES, ...CODES, ...GROUPS, ...B3_INDEXES, ...US_INDEXES],
  usage: "LTEC [<TICKER>] [universo]",
  examples: ["LTEC PETR4", "LTEC VALE3 5Y HS DT", "LTEC IBOV", "LTEC IBOV CONFIRMED 5D", "LTEC SPX TRIANGLES"],
  help: [
    "Busca padrões gráficos clássicos com regras geométricas explícitas: ombro-cabeça-ombro e invertido, topo/fundo duplo e triplo, triângulos "
    + "ascendente, descendente e simétrico, retângulos, cunhas ascendente e descendente, bandeiras e flâmulas (mastro + consolidação) e xícara com alça. "
    + "Com um ticker (LTEC PETR4): gráfico com os pivôs (zigue-zague por % ou múltiplo do ATR), as linhas do padrão selecionado, o rompimento, o alvo e a "
    + "invalidação, e a tabela de padrões com estado (em formação, confirmado por um fechamento além da linha de rompimento, ou falhou: voltou para dentro, "
    + "passou da invalidação ou expirou), alvo pela medida do padrão (fórmula por tipo) e qualidade 0–100 (simetria, toques, ajuste e volume no rompimento). "
    + "Sem ticker (LTEC IBOV, LTEC SPX): varre até 100 membros do índice em segundo plano e lista o padrão mais recente de cada um nos últimos N pregões, por qualidade; "
    + "um clique abre o ativo. Sem olhar o futuro: um pivô só vale a partir do pregão que o confirma e o estado numa data usa só barras até ela. A taxa de acerto "
    + "por tipo é dentro da amostra, no próprio ativo, com poucos casos: indicativa, não preditiva. Padrões são leituras mecânicas, não recomendação de investimento.",
    "Finds classical chart patterns with explicit geometric rules: head and shoulders and inverse, double and triple tops/bottoms, ascending, descending "
    + "and symmetrical triangles, rectangles, rising and falling wedges, flags and pennants (pole + consolidation) and cup and handle. "
    + "With a ticker (LTEC PETR4): a chart with the swing pivots (zigzag by % or an ATR multiple), the selected pattern's lines, breakout, target and "
    + "invalidation, and the table of patterns with their state (forming, confirmed by a close beyond the breakout line, or failed: back inside, beyond the "
    + "invalidation level or expired), the measured-move target (formula per type) and a 0–100 quality (symmetry, touches, fit and breakout volume). "
    + "Without a ticker (LTEC IBOV, LTEC SPX): scans up to 100 index members in the background and lists each one's most recent pattern within the last N "
    + "sessions, by quality; a click opens the security. No look-ahead: a pivot counts only from the session that confirms it and a state on a date uses only "
    + "bars up to it. The hit rate per type is in-sample, on the security itself, with few cases: indicative, not predictive. Patterns are mechanical "
    + "readings, not investment advice.",
  ],
  async render(v) {
    const p = parseTails(v.ctx.tails, v.ctx.security);
    const go = (qq: Partial<Parsed>) => v.retail(toTails({ ...p, ...qq }));
    if (p.ticker) await renderOne(v, p, go);
    else await renderScan(v, p, go);
  },
});
