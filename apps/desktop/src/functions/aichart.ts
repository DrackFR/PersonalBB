// Structured output of ASK (OB-5.3) and screen awareness helpers (OB-5.5):
//  * chart and table cards for the rows the worker validated (ai.py clean_chart / clean_table), shown inline in the
//    answer or, in a wide ASK panel, in the outputs canvas (CardOpts.fill: the card fills the pane). Time series go through
//    the terminal's own lightweight-charts setup (charts.ts makeChart, loaded on first use); categories and scatter
//    through a small SVG drawn with the catchart.css classes; tables through ui.ts table() with CSV export. Model text
//    is always written with el() (text nodes), never as markup;
//  * "Abrir como painel": the function command the worker mapped the source route to (e.g. PETR4 CHART 1Y), else the
//    ASKV data panel below, which re-fetches the same route through the UI's API. A personal route opens only with
//    the portfolio opt-in on;
//  * the list of open panels ASK sends with each question (panels.ts answers the window event), with the panels that
//    show the user's own data reduced to "hidden" unless the opt-in is on.
import "./ai.css";
import "./catchart.css";
import { api } from "../api";
import { register } from "../command";
import { num, t } from "../format";
import { load, save } from "../state";
import type { ExportData, View } from "../types";
import { type Col, downloadCsv, el, emptyState, table, tableExport, toast } from "../ui";
import { tokenColor } from "./catchart";
import { cssVar, onThemeChange, tokens } from "../design/theme";

// ------------------------------------------------------------------ shapes (as the worker sends them)

export interface OutSource { n?: number; route: string; command?: string | null; personal?: boolean; label?: string | null }
export interface ChartSpec {
  id?: string;
  chart_type: "line" | "bar" | "scatter" | "area";
  title: string;
  units?: string;
  x_key: string;
  y_keys: string[];
  data: Record<string, string | number | null>[];
  source?: OutSource;
}
export interface TableColumn { key: string; label: string; type: "text" | "number" | "percent" | "date"; decimals?: number; unit?: string }
export interface TableSpec { id?: string; title: string; columns: TableColumn[]; rows: Record<string, string | number | null>[]; source?: OutSource }
export type OutSpec = ({ kind: "chart" } & ChartSpec) | ({ kind: "table" } & TableSpec);

// The categorical series tokens: SVG reads them as CSS (re-themed by the browser); lightweight-charts gets their
// current values and repaints on a theme change (drawTime).
const PALETTE = Array.from({ length: 8 }, (_, i) => `var(--series-${i + 1})`);
const DATE = /^\d{4}-\d{2}(-\d{2})?/;

/** "YYYY-MM-DD" of an x value, or null (YYYY-MM becomes the 1st of the month). */
function dayKey(x: unknown): string | null {
  if (typeof x !== "string" || !DATE.test(x)) return null;
  return x.length >= 10 ? x.slice(0, 10) : `${x.slice(0, 7)}-01`;
}

/** The rows as a time series when every x is a date and no date repeats; else null (category or numeric axis). */
function asTimeSeries(spec: ChartSpec): { time: string; row: Record<string, any> }[] | null {
  if (spec.chart_type === "scatter") return null;
  const out: { time: string; row: Record<string, any> }[] = [];
  for (const row of spec.data) {
    const d = dayKey(row[spec.x_key]);
    if (!d) return null;
    out.push({ time: d, row });
  }
  out.sort((a, b) => (a.time < b.time ? -1 : a.time > b.time ? 1 : 0));
  for (let i = 1; i < out.length; i++) if (out[i].time === out[i - 1].time) return null;
  return out.length >= 2 ? out : null;
}

const fmtY = (units?: string) => (v: number) => {
  const a = Math.abs(v);
  const s = num(v, a >= 1000 ? 0 : a >= 10 ? 1 : 2);
  return units === "%" ? `${s}%` : s;
};

// ------------------------------------------------------------------ chart card

function legend(spec: ChartSpec): HTMLElement {
  return el("div", { class: "cc-legend" }, ...spec.y_keys.map((k, i) =>
    el("span", {}, el("i", { class: spec.chart_type === "bar" ? "bar" : "", style: { background: PALETTE[i % PALETTE.length] } }), k)),
    spec.units ? el("span", { class: "aio-units" }, spec.units) : null);
}

/** "#rrggbb" + alpha hex; other colour forms are kept as they are. */
const alpha = (c: string, a: string) => (/^#[0-9a-f]{6}$/i.test(c) ? `${c}${a}` : c);

async function drawTime(v: View, box: HTMLElement, spec: ChartSpec, pts: { time: string; row: Record<string, any> }[]) {
  const [{ makeChart }, lw] = await Promise.all([import("./charts"), import("lightweight-charts")]);
  if (!box.isConnected || v.signal.aborted) return;
  const chart = makeChart(v, box);
  const colorsOf = (i: number) => {
    const color = tokenColor(PALETTE[i % PALETTE.length]);
    return spec.chart_type === "bar" ? { color } : spec.chart_type === "area" ? { lineColor: color, topColor: alpha(color, "55"), bottomColor: alpha(color, "08") } : { color };
  };
  const all = spec.y_keys.map((k, i) => {
    const series = spec.chart_type === "bar" ? chart.addSeries(lw.HistogramSeries, { ...colorsOf(i), priceLineVisible: false })
      : spec.chart_type === "area" ? chart.addSeries(lw.AreaSeries, { ...colorsOf(i), lineWidth: 2, priceLineVisible: false })
      : chart.addSeries(lw.LineSeries, { ...colorsOf(i), lineWidth: 2, priceLineVisible: false });
    series.setData(pts.map((p) => (typeof p.row[k] === "number" ? { time: p.time, value: p.row[k] } : { time: p.time })) as any);
    return series;
  });
  chart.timeScale().fitContent();
  // series colours follow the theme (the chart's own background, grid and text are charts.ts makeChart's)
  const stop = onThemeChange(() => {
    all.forEach((s, i) => s.applyOptions(colorsOf(i) as any));
    const c = tokens("chart-grid", "border");
    chart.applyOptions({ layout: { background: { color: cssVar("--bg-panel") }, textColor: cssVar("--text-secondary") },
                         grid: { vertLines: { color: c["chart-grid"] }, horzLines: { color: c["chart-grid"] } },
                         rightPriceScale: { borderColor: c.border }, timeScale: { borderColor: c.border } } as any);
  });
  v.onDispose(stop);
}

const SVGNS = "http://www.w3.org/2000/svg";
function s(tag: string, attrs: Record<string, string | number>, text?: string): SVGElement {
  const e = document.createElementNS(SVGNS, tag);
  for (const [k, val] of Object.entries(attrs)) e.setAttribute(k, String(val));
  if (text != null) e.textContent = text;
  return e;
}

/** Categories (bars grouped, negatives from zero; lines; areas) or a numeric x (scatter, numeric lines), in SVG. */
function drawSvg(spec: ChartSpec, W: number, H: number): SVGElement {
  const L = 54, R = 10, T = 8, B = 22;
  const root = s("svg", { class: "cc-svg", width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img" });
  const rows = spec.data;
  const numericX = spec.chart_type === "scatter" || (spec.chart_type !== "bar" && rows.every((r) => typeof r[spec.x_key] === "number"));
  const xs = rows.map((r) => r[spec.x_key]);
  const ys = rows.flatMap((r) => spec.y_keys.map((k) => r[k])).filter((y): y is number => typeof y === "number");
  if (!ys.length) return root;
  let lo = Math.min(...ys), hi = Math.max(...ys);
  if (spec.chart_type === "bar" || spec.chart_type === "area") { lo = Math.min(0, lo); hi = Math.max(0, hi); }
  if (lo === hi) { lo -= 1; hi += 1; }
  const pad = (hi - lo) * 0.06;
  hi += pad; if (lo < 0 || spec.chart_type !== "bar") lo -= pad;
  const Y = (y: number) => T + (1 - (y - lo) / (hi - lo)) * (H - T - B);
  const fy = fmtY(spec.units);
  for (let k = 0; k <= 4; k++) {
    const y = lo + ((hi - lo) * k) / 4;
    root.append(s("line", { x1: L, x2: W - R, y1: Y(y), y2: Y(y), class: "grid" }));
    root.append(s("text", { x: L - 4, y: Y(y) + 3, "text-anchor": "end", class: "axis" }, fy(y)));
  }
  let X: (i: number) => number;
  if (numericX) {
    const nx = xs.filter((x): x is number => typeof x === "number");
    let x0 = Math.min(...nx), x1 = Math.max(...nx);
    if (x0 === x1) { x0 -= 1; x1 += 1; }
    X = (i: number) => L + ((Number(xs[i]) - x0) / (x1 - x0)) * (W - L - R);
    for (let k = 0; k <= 4; k++) {
      const x = x0 + ((x1 - x0) * k) / 4;
      root.append(s("text", { x: L + (k / 4) * (W - L - R), y: H - 6, "text-anchor": "middle", class: "axis" }, num(x, Math.abs(x) >= 100 ? 0 : 2)));
    }
  } else {
    const slot = (W - L - R) / rows.length;
    X = (i: number) => L + slot * (i + 0.5);
    const every = Math.max(1, Math.ceil(rows.length / Math.max(1, Math.floor((W - L - R) / 56))));
    xs.forEach((x, i) => { if (i % every === 0) root.append(s("text", { x: X(i), y: H - 6, "text-anchor": "middle", class: "axis" }, String(x).slice(0, 12))); });
  }
  if (lo < 0 && hi > 0) root.append(s("line", { x1: L, x2: W - R, y1: Y(0), y2: Y(0), class: "zero" }));
  const label = (i: number, k: string, y: number) => `${xs[i]} · ${k}: ${fy(y)}`;
  if (spec.chart_type === "bar") {
    const slot = (W - L - R) / rows.length;
    const bw = Math.max(1, Math.min(24, (slot * 0.8) / spec.y_keys.length));
    spec.y_keys.forEach((k, j) => {
      const color = PALETTE[j % PALETTE.length];
      rows.forEach((r, i) => {
        const y = r[k];
        if (typeof y !== "number") return;
        const x = X(i) - (bw * spec.y_keys.length) / 2 + j * bw;
        const top = Math.min(Y(y), Y(Math.max(lo, 0))), h = Math.max(0.5, Math.abs(Y(y) - Y(Math.max(lo, 0))));
        const rect = s("rect", { x, y: top, width: bw, height: h, style: `fill:${color}` });
        rect.append(s("title", {}, label(i, k, y)));
        root.append(rect);
      });
    });
    return root;
  }
  const order = numericX && spec.chart_type !== "scatter" ? rows.map((_, i) => i).sort((a, b) => Number(xs[a]) - Number(xs[b])) : rows.map((_, i) => i);
  spec.y_keys.forEach((k, j) => {
    const color = PALETTE[j % PALETTE.length];
    if (spec.chart_type === "scatter") {
      rows.forEach((r, i) => {
        const y = r[k];
        if (typeof y !== "number") return;
        const c = s("circle", { cx: X(i), cy: Y(y), r: 3, style: `fill:${color}` });
        c.append(s("title", {}, label(i, k, y)));
        root.append(c);
      });
      return;
    }
    let d = "", pen = false, first = -1, last = -1;
    for (const i of order) {
      const y = rows[i][k];
      if (typeof y !== "number") { pen = false; continue; }
      d += `${pen ? "L" : "M"}${X(i).toFixed(1)},${Y(y).toFixed(1)}`;
      pen = true;
      if (first < 0) first = i;
      last = i;
      if (rows.length <= 40) {
        const c = s("circle", { cx: X(i), cy: Y(y), r: 2, style: `fill:${color}` });
        c.append(s("title", {}, label(i, k, y)));
        root.append(c);
      }
    }
    if (spec.chart_type === "area" && first >= 0) {
      root.append(s("path", { d: `${d}L${X(last).toFixed(1)},${Y(Math.max(lo, 0)).toFixed(1)}L${X(first).toFixed(1)},${Y(Math.max(lo, 0)).toFixed(1)}Z`,
                              style: `fill:${color}`, "fill-opacity": 0.18 }));
    }
    root.append(s("path", { d, fill: "none", style: `stroke:${color}`, "stroke-width": 1.6 }));
  });
  return root;
}

/** The drawing. Its height comes from the CSS: 220 px in the answer; fill = the rest of the card or panel (.aio-fill). */
export function chartBody(v: View, spec: ChartSpec, fill = false): HTMLElement {
  const box = el("div", { class: `cc-box aio-cbox${fill ? " aio-fill" : ""}` });
  const pts = asTimeSeries(spec);
  if (pts) {
    drawTime(v, box, spec, pts).catch((e) => box.replaceChildren(el("div", { class: "down" }, String(e?.message ?? e))));
  } else {
    let last = "";
    const paint = () => {
      const w = Math.round(box.clientWidth), h = Math.round(box.clientHeight) || 220;
      if (!w || `${w}x${h}` === last) return;
      last = `${w}x${h}`;
      box.replaceChildren(drawSvg(spec, w, h));
    };
    const ro = new ResizeObserver(() => { if (box.isConnected) paint(); });
    ro.observe(box);
    v.onDispose(() => ro.disconnect());
    requestAnimationFrame(paint);
  }
  return el("div", { class: "cc-wrap" }, legend(spec), box);
}

const fileName = (title: string) => title.replace(/[^\p{L}\p{N}]+/gu, "_").replace(/^_|_$/g, "").slice(0, 60) || "ask";

/** A text cell made inert for spreadsheets: the figures come from the model (which may have read prompt-injected
 *  text such as headlines), and a cell starting with = + - @ TAB or CR runs as a formula in Excel/LibreOffice. */
type Cell = string | number | null | undefined;
export const inertCell = (val: Cell): Cell => (typeof val === "string" && /^[=+\-@\t\r]/.test(val) ? `'${val}` : val);

/** An ASK export (CSV, TSV copy) with every text cell and header made inert. */
export function inertExport(d: ExportData): ExportData {
  return { ...d, header: d.header.map((h) => String(inertCell(h))), rows: d.rows.map((r) => r.map(inertCell)) };
}

export function chartExport(spec: ChartSpec): ExportData {
  return inertExport({ name: fileName(spec.title), header: [spec.x_key, ...spec.y_keys], rows: spec.data.map((r) => [r[spec.x_key], ...spec.y_keys.map((k) => r[k])]) });
}

export const tableExportOf = (spec: TableSpec): ExportData => inertExport(tableExport(fileName(spec.title), spec.rows, tableCols(spec)));

function tableCols(spec: TableSpec): Col<Record<string, any>>[] {
  return spec.columns.map((c) => ({
    key: c.key,
    label: c.unit ? `${c.label} (${c.unit})` : c.label,
    num: c.type === "number" || c.type === "percent",
    fmt: (val: any) => (val == null || val === "" ? "—" : c.type === "number" ? num(val, c.decimals ?? 2)
                        : c.type === "percent" ? `${num(val, c.decimals ?? 2)}%` : String(val)),
    raw: (r: Record<string, any>) => r[c.key],
    cls: (val: any) => (c.type === "percent" && typeof val === "number" ? (val > 0 ? "up" : val < 0 ? "down" : "") : ""),
  }));
}

export function tableBody(spec: TableSpec): HTMLElement {
  return el("div", { class: "aio-tbl" }, table(spec.rows, tableCols(spec), { sortable: true, kit: false })); // kit: false — ASK tables have their own Export CSV (inert cells) and "Open as panel"
}

/** Whether "Abrir como painel" may open this source now; the reason when not. */
export function openBlocked(src: OutSource | undefined, allowPortfolio: boolean): string | null {
  if (!src?.route) return t("sem fonte de dados conhecida: os números ficam só nesta conversa", "no known data source: the figures stay in this thread");
  if (src.personal && !allowPortfolio) return t("dados pessoais: permita em ASK → Ajustes (Permitir acesso à carteira)", "personal data: allow it in ASK → Settings (Allow portfolio access)");
  return null;
}

export interface CardOpts {
  /** Opens a command in a new panel beside ASK. */
  open: (cmd: string) => void;
  allowPortfolio: () => boolean;
  /** Citation chip click: focus the call in the answer's step list. */
  onSource?: (n: number) => void;
  /** The card fills its container (ASK's outputs canvas): the chart or table takes the height left. */
  fill?: boolean;
}

/** A chart or table of an answer: title, source tag, the drawing, then Export CSV and "Abrir como painel". */
export function outputCard(v: View, o: OutSpec, opts: CardOpts): HTMLElement {
  const isChart = o.kind === "chart";
  const body = isChart ? chartBody(v, o as ChartSpec, !!opts.fill) : tableBody(o as TableSpec);
  const src = o.source;
  const openBtn = el("button", { class: "ai-act-b" }, t("Abrir como painel", "Open as panel")) as HTMLButtonElement;
  const why = openBlocked(src, opts.allowPortfolio());
  openBtn.disabled = !!why;
  openBtn.title = why ?? (src?.command ? `${t("Abre", "Opens")} ${src.command}` : `${t("Abre os dados de", "Opens the data of")} ${src?.route}`);
  openBtn.onclick = () => {
    const now = openBlocked(src, opts.allowPortfolio());
    if (now) return toast(now);
    if (src!.command) return opts.open(src!.command);
    opts.open(`ASKV ${rememberAskv(o)}`);
  };
  const csv = el("button", { class: "ai-act-b", onclick: () => downloadCsv(isChart ? chartExport(o as ChartSpec) : tableExportOf(o as TableSpec),
                                                                          src?.route ? [`${t("fonte", "source")}: ${src.route}`] : []) },
                 t("Exportar CSV", "Export CSV"));
  const n = isChart ? (o as ChartSpec).data.length : (o as TableSpec).rows.length;
  // the source's citation number as the same numbered chip the answer text uses (ai.css .ai-sc)
  const cite = src?.n != null ? el("span", { class: "ai-sc", role: "button", tabindex: "0", title: `${t("fonte", "source")} ${src.n}: ${src.route}`,
                                             onclick: () => opts.onSource?.(src.n!), onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") opts.onSource?.(src.n!); } }, String(src.n)) : null;
  return el("div", { class: `aio-card aio-${o.kind}${opts.fill ? " aio-fill" : ""}` },
    el("div", { class: "aio-h" },
      el("b", { title: o.title }, o.title), cite,
      el("span", { class: "aio-n" }, `${n} ${isChart ? t("pontos", "points") : t("linhas", "rows")}`),
      el("span", { class: "tb-spacer" }), csv, openBtn),
    body);
}

/** Follow-up chips: each sends its question. */
export function followupChips(questions: string[], send: (q: string) => void): HTMLElement {
  return el("div", { class: "aio-fups" }, ...questions.map((q) =>
    el("button", { class: "aio-fup", title: t("Perguntar", "Ask"), onclick: () => send(q) }, q)));
}

// ------------------------------------------------------------------ ASKV: generic data panel

const ASKV_KEY = "pbb.askv";
const ASKV_MAX = 12;
const SNAPSHOT_MAX = 120_000;  // characters of rows kept as the offline snapshot

interface AskvEntry { at: number; spec: OutSpec }

/** Keeps the output for an ASKV panel and returns its id (V + 7 hex digits). */
function rememberAskv(o: OutSpec): string {
  const all = load<Record<string, AskvEntry>>(ASKV_KEY, {});
  const id = `v${Math.random().toString(16).slice(2, 9).padEnd(7, "0")}`;  // starts with a letter: never read as a number
  const spec: any = { ...o };
  const rows = o.kind === "chart" ? "data" : "rows";
  if (JSON.stringify(spec[rows]).length > SNAPSHOT_MAX) spec[rows] = [];
  all[id] = { at: Date.now(), spec };
  const keep = Object.entries(all).sort((a, b) => b[1].at - a[1].at).slice(0, ASKV_MAX);
  save(ASKV_KEY, Object.fromEntries(keep));
  return id.toUpperCase();
}

/** The first list of objects in a route's JSON (depth ≤ 3) whose rows carry all `keys`. */
export function findRows(x: unknown, keys: string[], depth = 0): Record<string, any>[] | null {
  if (Array.isArray(x)) {
    if (x.length && x.every((r) => r && typeof r === "object" && !Array.isArray(r)) && keys.every((k) => k in (x[0] as object))) return x as Record<string, any>[];
    return null;
  }
  if (!x || typeof x !== "object" || depth > 3) return null;
  for (const val of Object.values(x as Record<string, unknown>)) {
    const hit = findRows(val, keys, depth + 1);
    if (hit) return hit;
  }
  return null;
}

register({
  name: "ASKV",
  title: ["Dados de uma resposta do ASK", "ASK answer data"],
  usage: "(interno) ASKV <id> — aberto por Abrir como painel no ASK",
  help: [
    "Painel com o gráfico ou a tabela de uma resposta do ASK. Abre pelo botão Abrir como painel quando nenhuma função do terminal mostra aquela rota: relê a mesma rota da API local e redesenha os dados atuais; sem a rota (ou sem a permissão da carteira, para dados pessoais) mostra o instantâneo da conversa.",
    "Panel with the chart or table of an ASK answer. Opened by the Open as panel button when no terminal function shows that route: it re-reads the same local API route and redraws the current data; without the route (or without portfolio permission, for personal data) it shows the snapshot from the thread.",
  ],
  async render(v) {
    const id = String(v.ctx.tails[0] ?? v.ctx.security ?? "").toLowerCase();
    const entry = load<Record<string, AskvEntry>>(ASKV_KEY, {})[id];
    if (!entry) return emptyState(v, "Estes dados do ASK não estão mais guardados neste computador.", "This ASK data is no longer kept on this computer.");
    const spec: any = { ...entry.spec };
    const isChart = spec.kind === "chart";
    const keys: string[] = isChart ? [spec.x_key, ...spec.y_keys] : spec.columns.map((c: TableColumn) => c.key);
    let note = t("instantâneo da conversa", "snapshot from the thread");
    let allow = false;
    try { allow = !!(await api("/api/ai/status", { signal: v.signal })).settings?.allow_portfolio; } catch { /* treat as not allowed */ }
    if (spec.source?.route && !openBlocked(spec.source, allow)) {
      try {
        const d = await api(spec.source.route, { signal: v.signal });
        const rows = findRows(d, isChart ? keys : keys.slice(0, Math.max(1, Math.ceil(keys.length / 2))));
        if (rows?.length) {
          const cut = rows.slice(-(isChart ? 2000 : 500));
          spec[isChart ? "data" : "rows"] = isChart ? cut.map((r) => Object.fromEntries(keys.map((k) => [k, typeof r[k] === "number" || k === spec.x_key ? r[k] : null])))
                                                    : cut.map((r) => Object.fromEntries(keys.map((k) => [k, r[k] ?? null])));
          note = `${t("dados atuais de", "current data from")} ${spec.source.route}`;
        }
      } catch (e) {
        if ((e as Error).name === "AbortError") return;
        note = `${t("instantâneo da conversa (rota falhou", "snapshot from the thread (route failed")}: ${String((e as Error).message).slice(0, 120)})`;
      }
    }
    if (!(spec[isChart ? "data" : "rows"] ?? []).length) return emptyState(v, "Sem dados para mostrar (o instantâneo era grande demais para guardar e a rota não respondeu).", "No data to show (the snapshot was too large to keep and the route did not answer).");
    v.subtitle(spec.title);
    v.status({ source: spec.source?.route ?? "ASK", base: note, badge: note.startsWith(t("dados atuais", "current data")) ? "fresh" : "stale" });
    v.setExport(() => (isChart ? chartExport(spec) : tableExportOf(spec)));
    v.body.replaceChildren(el("div", { class: "aio-panel" }, el("div", { class: "aio-h" }, el("b", {}, spec.title), el("span", { class: "aio-n" }, note)),
      isChart ? chartBody(v, spec, true) : tableBody(spec)));
  },
});

// ------------------------------------------------------------------ open panels (screen awareness)

/** Window event answered by panels.ts: fills `panels` with the open panels of this window. */
export const ASK_PANELS_EVENT = "pbb:ask-panels";
export interface PanelInfo { slot: number; fn: string; security?: string; tails?: string[]; active?: boolean; detached?: boolean }

// Functions that show the user's own data (ledger, portfolio, lists, saved cases…) or a universe that defaults to the
// W list. Without the opt-in they are sent only as {slot, hidden}. Kept in step with ai.py PERSONAL_FNS (the worker
// checks again).
export const PERSONAL_FNS = new Set([
  "LEDGER", "PORT", "PERF", "RISK", "ATTR", "EXPO", "SCEN", "LIQ", "VTGT", "TESE", "DECI", "SALT", "ALRT", "W",
  "FAV", "ALGO", "DCF", "PLAN", "CIX", "SNAP", "DVDCAL", "NEFIN", "NSIG", "FFLD", "BTST", "FACT", "OBT", "HIVG",
  "PORTOPT", "GEQS", "ANOM", "RRG", "ERA", "RMAP", "CORM", "CGRID", "IMPORT", "HOME", "AIP",
]);
// Panels sent by name only, whatever the opt-in (the worker's SYSTEM_FNS drops the rest).
export const SYSTEM_FNS = new Set(["RTN", "ROUTINES", "ROTINAS"]);  // RTN and its aliases
const CIX = /\.CIX\b|\bCIX:/i;
const W_LIST = /(^|\s)@/;

/** The open panels as ASK sends them: own panel and other ASK panels left out, personal ones hidden without the
 *  opt-in. Never the panels' rendered data — only what their command line says. */
export function screenPanels(selfId: number, allowPortfolio: boolean): ({ slot: number; hidden: true } | PanelInfo)[] {
  const d: { panels: PanelInfo[] } = { panels: [] };
  window.dispatchEvent(new CustomEvent(ASK_PANELS_EVENT, { detail: d }));
  return d.panels
    .filter((p) => p.slot !== selfId && !["ASK", "IA", "AI"].includes(p.fn) && !p.detached)
    .slice(0, 12)
    .map((p) => {
      // RTN (the user's routines) is never described, not even with the opt-in: only its name goes, so the worker
      // reports it as a hidden system panel (ai.py SYSTEM_FNS); routine names and run arguments stay here.
      if (SYSTEM_FNS.has(p.fn)) return { slot: p.slot, fn: p.fn };
      const words = [p.security ?? "", ...(p.tails ?? [])].join(" ");
      // '@NAME' is one of the user's W lists (BRDTH/ERN/TSCR/PAIR SCAN @LISTA…): personal like the functions above.
      if (!allowPortfolio && (PERSONAL_FNS.has(p.fn) || CIX.test(words) || W_LIST.test(words))) return { slot: p.slot, hidden: true as const };
      return { slot: p.slot, fn: p.fn, security: p.security, tails: (p.tails ?? []).slice(0, 8), active: p.active };
    });
}
