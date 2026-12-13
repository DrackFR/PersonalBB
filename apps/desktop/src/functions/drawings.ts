// Chart drawing tools: trend line, ray, arrow, horizontal/vertical line, rectangle, text, Fibonacci retracement and
// SALT alert lines, picked from a vertical icon sidebar on the left edge of the chart (ProfitChart / MetaTrader style); "⋯"
// holds the rest: channel, regression, measure, ellipse, pitchfork, Fibonacci fan / arcs / time, callout. Width, dash,
// magnet, trend colour and "keep the tool" live in the chart defaults (chartdefaults.ts).
// Drawings live in data space — points are (t = epoch seconds, v = price) — and are projected through
// the chart's own scales on every zoom/scroll/resize, so they stay anchored to the bars. Positions
// between bars are interpolated by bar index, which keeps them right on weekly/monthly charts and
// lets them extend past the last bar. Saved per security in the worker (scope D = date charts, I = intraday;
// a chart of another field or currency has its own scope, "D:PE_RATIO").
// Alert lines are not saved with the drawings: each one IS a SALT above/below rule (POST /api/salt/rules), and the
// enabled above/below rules of this ticker are read back from GET /api/salt, so alerts made in SALT show up here too.
import type { IChartApi, IPriceLine, ISeriesApi, Logical, SeriesType } from "lightweight-charts";
import { api, post } from "../api";
import { num, t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { load, save as saveLocal } from "../state";
import type { View } from "../types";
import { el, toast } from "../ui";
import { cssVar } from "../design/theme";
import { FIB_TIME, measure, pitchfork, regression, toEdge, type P2 } from "./chart-core";
import { chartDefaults, saveChartDefaults } from "./chartdefaults";
import { contrastText, type AxisTags } from "./studies";
import "./charts2.css";

/** Width of the drawing sidebar (px). The chart host reserves this much padding-left so the plot never sits under it. */
export const SIDEBAR_W = 30;

type Tool = "select" | "trend" | "ray" | "arrow" | "hline" | "vline" | "rect" | "text" | "fib" | "alert"
  | "channel" | "regress" | "ellipse" | "measure" | "pitchfork" | "fibfan" | "fibarc" | "fibtime" | "callout";
interface Pt { t: number; v: number }
interface Drawing {
  id: string; type: Exclude<Tool, "select">; p: Pt[]; color: string; text?: string;
  /** line width, dash style (0 solid, 1 dotted, 2 dashed, 3 long dashes, 4 dash-dot), deviations of a regression, shading,
   *  a horizontal line across the whole plot */
  w?: number; dash?: number; sd?: number; fill?: boolean; ext?: boolean;
  /** Text and callout size; a locked drawing neither moves nor is deleted until it is unlocked. Kept on this computer
   *  (pbb.chart.drawmeta: the worker stores only the keys above). */
  fontSize?: "S" | "M" | "L"; locked?: boolean;
  // alert lines only (never persisted with the drawings — SALT is their store)
  ruleId?: number; kind?: "above" | "below"; fired?: boolean;
}

// 16px line icons (viewBox 0 0 16 16, stroked with currentColor so the active tool takes the accent).
const ICON: Record<string, string> = {
  select: `<path d="M4 2.5l8.5 5-3.8 1L6.6 12z" stroke-linejoin="round"/>`,
  trend: `<path d="M3.5 12.5l9-9"/><circle cx="3.5" cy="12.5" r="1.4"/><circle cx="12.5" cy="3.5" r="1.4"/>`,
  ray: `<path d="M3.5 12.5L15 2"/><circle cx="3.5" cy="12.5" r="1.4"/><circle cx="8.5" cy="8" r="1.4"/>`,
  arrow: `<path d="M3 13l9-9M7 4h5v5"/>`,
  hline: `<path d="M1.5 8h13"/><circle cx="8" cy="8" r="1.4"/>`,
  vline: `<path d="M8 1.5v13"/><circle cx="8" cy="8" r="1.4"/>`,
  rect: `<rect x="2.5" y="4" width="11" height="8" rx=".5"/>`,
  text: `<path d="M3.5 3.5h9M8 3.5v9.5M6.2 13h3.6"/>`,
  fib: `<path d="M2 3h12M2 6.5h9M2 9.5h9M2 13h12"/><path d="M13.5 3L4 13" stroke-dasharray="1.5 1.5"/>`,
  alert: `<path d="M8 2.2c-2.1 0-3.4 1.6-3.4 3.7v2.8L3 10.9h10l-1.6-2.2V5.9C11.4 3.8 10.1 2.2 8 2.2z" stroke-linejoin="round"/><path d="M6.6 12.6a1.4 1.4 0 002.8 0"/>`,
  magnet: `<path d="M3.5 2.5h3v5.2a1.5 1.5 0 003 0V2.5h3v5.2a4.5 4.5 0 01-9 0z" stroke-linejoin="round"/><path d="M3.5 5h3M9.5 5h3"/>`,
  erase: `<path d="M9.2 2.8l4 4-6.4 6.4H4.3l-2-2z" stroke-linejoin="round"/><path d="M5.4 6.6l4 4M7 13.2h7"/>`,
  trash: `<path d="M2.5 4h11M6 4V2.5h4V4M4 4l.8 9.5h6.4L12 4M6.8 6.5v4.5M9.2 6.5v4.5"/>`,
  eye: `<path d="M1.5 8s2.4-4.5 6.5-4.5S14.5 8 14.5 8 12.1 12.5 8 12.5 1.5 8 1.5 8z"/><circle cx="8" cy="8" r="2"/>`,
  eyeOff: `<path d="M1.5 8s2.4-4.5 6.5-4.5S14.5 8 14.5 8 12.1 12.5 8 12.5 1.5 8 1.5 8z"/><circle cx="8" cy="8" r="2"/><path d="M2.5 13.5l11-11"/>`,
  channel: `<path d="M2 10l10-7M4 14l10-7"/>`,
  regress: `<path d="M2 12l12-8"/><path d="M2 9l12-8M2 15l12-8" stroke-dasharray="1.5 1.5"/>`,
  ellipse: `<ellipse cx="8" cy="8" rx="6" ry="4"/>`,
  measure: `<path d="M2.5 3v10M13.5 3v10M2.5 8h11M5 6L2.5 8 5 10M11 6l2.5 2L11 10"/>`,
  pitchfork: `<path d="M2 13L14 8M6 4l8-3M6 14.5l8-3M6 4v10.5"/>`,
  fibfan: `<path d="M2 14L14 2M2 14l12-7M2 14l12-3.5"/>`,
  fibarc: `<path d="M3 13a10 10 0 0110-10M6 13a7 7 0 017-7M9 13a4 4 0 014-4"/>`,
  fibtime: `<path d="M2.5 2v12M4.5 2v12M7.5 2v12M13 2v12"/>`,
  callout: `<path d="M2.5 2.5h11v7H8L4.5 13V9.5h-2z" stroke-linejoin="round"/>`,
  more: `<path d="M3 8h.01M8 8h.01M13 8h.01" stroke-width="2.4"/>`,
  style: `<path d="M2 4h12M2 8h12" /><path d="M2 12h12" stroke-dasharray="2 2"/>`,
  off: `<path d="M3 13l1-3.5 7-7 2.5 2.5-7 7zM9.5 4l2.5 2.5"/><path d="M2 2l12 12"/>`,
};
const icon = (k: string) => {
  const s = el("span", { class: "ds-ico" });
  s.innerHTML = `<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round">${ICON[k]}</svg>`;
  return s;
};

const TOOLS: [Tool, string, string][] = [
  ["select", "Selecionar / mover (Esc)", "Select / move (Esc)"],
  ["trend", "Linha de tendência (2 cliques)", "Trend line (2 clicks)"],
  ["ray", "Raio — linha estendida até a borda (2 cliques)", "Ray — line extended to the edge (2 clicks)"],
  ["arrow", "Seta (2 cliques: origem, depois ponta)", "Arrow (2 clicks: tail, then head)"],
  ["hline", "Linha horizontal (1 clique) — preço no eixo", "Horizontal line (1 click) — price on the axis"],
  ["vline", "Linha vertical (1 clique)", "Vertical line (1 click)"],
  ["rect", "Retângulo (2 cliques)", "Rectangle (2 clicks)"],
  ["text", "Texto (1 clique, digite e Enter)", "Text (1 click, type, Enter)"],
  ["fib", "Retração de Fibonacci (2 cliques)", "Fibonacci retracement (2 clicks)"],
  ["alert", "Alerta de preço (1 clique): cria uma regra SALT acima/abaixo do último preço; arraste para mudar, Delete apaga",
            "Price alert (1 click): creates a SALT rule above/below the last price; drag to change it, Delete removes it"],
];
/** Tools behind the "⋯" of the bar. */
const MORE: [Tool, string, string][] = [
  ["channel", "Canal (3 cliques: linha e largura)", "Channel (3 clicks: line, then width)"],
  ["regress", "Regressão com desvios (2 cliques: início e fim)", "Regression with deviations (2 clicks: start and end)"],
  ["measure", "Medir variação e tempo (2 cliques)", "Measure change and time (2 clicks)"],
  ["ellipse", "Elipse (2 cliques)", "Ellipse (2 clicks)"],
  ["pitchfork", "Forquilha de Andrews (3 cliques)", "Andrews' pitchfork (3 clicks)"],
  ["fibfan", "Leque de Fibonacci (2 cliques)", "Fibonacci fan (2 clicks)"],
  ["fibarc", "Arcos de Fibonacci (2 cliques)", "Fibonacci arcs (2 clicks)"],
  ["fibtime", "Projeção de tempo de Fibonacci (2 cliques)", "Fibonacci time projection (2 clicks)"],
  ["callout", "Balão de texto (2 cliques: alvo e texto)", "Callout (2 clicks: target, then text)"],
];
/** Colour swatches: "" = the theme's chart accent (the default, resolved when drawn, so it follows the theme), then design
 *  tokens resolved when picked: the colour a user picks is stored with the drawing as data and kept as is. */
const COLORS = ["", "--chart-line", "--up", "--down", "--series-2", "--series-4"];
const swatchColor = (c: string) => (c ? cssVar(c) : accent());
/** The worker stores a drawing saved without a colour as this one (drawings.py), the default amber of the old design:
 *  read it as the default, i.e. the theme's chart accent. */
const WORKER_DEFAULT = "#ffb000";
const FIB = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1];
const NS = "http://www.w3.org/2000/svg";
const TWO_POINT = new Set(["trend", "ray", "arrow", "rect", "fib", "regress", "ellipse", "measure", "fibfan", "fibarc", "fibtime", "callout"]);
const THREE_POINT = new Set(["channel", "pitchfork"]);
const DASH = ["", "1.5 3", "6 4", "12 4", "8 3 2 3"];
const FIB_FONT: Record<string, number> = { S: 9, M: 11, L: 13 };
/** Font sizes of a text label and of a callout. */
const TEXT_FONT: Record<string, number> = { S: 10, M: 13, L: 17 };
const CALLOUT_FONT: Record<string, number> = { S: 10, M: 12, L: 15 };
/** Kinds with a font size, kinds with a fill toggle (text and callout: off by default; shapes: on). */
const HAS_FONT = new Set(["text", "callout"]);
const HAS_FILL = new Set(["text", "callout", "rect", "ellipse"]);
const fillOn = (d: { type: string; fill?: boolean }) => (d.type === "text" || d.type === "callout" ? d.fill === true : d.fill !== false);
/** Font size and lock of the drawings, per security and scope (the worker keeps the other keys). */
const META_KEY = "pbb.chart.drawmeta";
type Meta = Record<string, Record<string, { fs?: "S" | "M" | "L"; lk?: boolean }>>;
/** A drawing's point as a short date (intraday: date and UTC time). */
const when = (s: number) => { const iso = new Date(s * 1000).toISOString(); return s % 86400 ? `${iso.slice(0, 10)} ${iso.slice(11, 16)}` : iso.slice(0, 10); };
const LOCK_PATH = "M2.5 5.5h7v5h-7z M4 5.5V4a2 2 0 014 0v1.5";
const HORIZ = new Set(["hline", "alert"]);
/** A fired alert line (today) is drawn in the muted text colour. */
const firedGrey = () => cssVar("--text-muted");

// Sidebar preferences: the colour new drawings get ("" = the theme accent), the magnet, line width and dash are chart
// defaults (kept, and synced); "hide all" lasts for the session.
const draw = {
  get color() { return chartDefaults().trendColor; },
  set color(c: string) { saveChartDefaults({ trendColor: c }); },
  get magnet() { return chartDefaults().drawMagnet; },
  set magnet(on: boolean) { saveChartDefaults({ drawMagnet: on }); },
};
let hideAll = false;

const accent = () => cssVar("--chart-accent");
const SAFE_COLOR = /^(#[0-9a-f]{3,8}|rgba?\(\s*\d+\s*,\s*\d+\s*,\s*\d+(?:\s*,\s*[\d.]+)?\s*\))$/i;
/** The colour a drawing is drawn in: its own (validated literal), or the theme accent for the default (empty / the worker's default). */
const colorOf = (c: string | undefined) => {
  const trimmed = typeof c === "string" ? c.trim() : "";
  return !trimmed || trimmed.toLowerCase() === WORKER_DEFAULT || !SAFE_COLOR.test(trimmed) ? accent() : trimmed;
};
/** Dark or light text, whichever reads better on `c` (tokens of the current theme). */
const inkOn = (c: string) => contrastText(c);
/** An alert level as stored: cents for prices ≥ 1, 4 significant digits below. */
const level = (x: number) => (Math.abs(x) >= 1 ? Math.round(x * 100) / 100 : Number(x.toPrecision(4)));
const px = (x: number) => num(x, Math.abs(x) < 1 ? 4 : 2);
/** SALT triggers at most once per Brazil calendar day (UTC−3, no DST). */
const todayBrt = () => new Date(Date.now() - 3 * 3600_000).toISOString().slice(0, 10);

export interface DrawingLayer {
  refresh(): void;
  /** Turn the whole layer (sidebar tools, shapes, axis tags) on or off without rebuilding it — e.g. while a mode
   *  rebases prices (VS) and data-space drawings would be meaningless. */
  setEnabled(on: boolean): void;
  /** Puts back a set of drawings (undo / redo of the chart) and saves it. */
  restore(items: string): void;
  /** The drawings as undo keeps them (alerts are SALT's, not the chart's). */
  snapshot(): string;
  valuesAt(seconds: number): string[];
  /** A horizontal line / a SALT alert at a price (the plot's right-click menu, a click on the axis). */
  addLine(price: number): void;
  addAlert(price: number): void;
  clear(): void;
  /** Drop any half-chosen tool and go back to select (so the chart pans and zooms again). */
  reset(): void;
  /** The user's annotations as readable bullets (text labels, callouts, levels, trend lines, Fibonacci retracements,
   *  alerts), for a slide or a report. */
  annotationsText(): string[];
}

export function attachDrawings(opts: {
  v: View; chart: IChartApi; series: ISeriesApi<SeriesType>; host: HTMLElement; box: HTMLElement;
  times: () => number[]; scope: string; enabled: boolean; disabledNote?: string;
  /** The id the drawings are saved under (default: the panel's security; a macro series uses its own id). */
  id?: string;
  /** Called with the drawings as they were before a change (the chart's undo). */
  onEdit?: (before: string) => void;
  /** Last traded price, to decide whether a new alert is "above" or "below". Defaults to the series' last value. */
  lastPrice?: () => number | null;
  /** false hides the alert tool (e.g. when the series is not the raw price SALT compares against). Default true. */
  alerts?: boolean;
  /** The modern tag layer (null/absent elsewhere): level and alert labels join its de-overlapped stack. */
  tags?: AxisTags | null;
}): DrawingLayer {
  const { v, chart, series, host, box, times, scope } = opts;
  const ticker = opts.id ?? v.ctx.security!;
  const url = `/api/drawings/${encodeURIComponent(ticker)}`;
  const TK = ticker.toUpperCase();
  const defaults = chartDefaults();
  const alertsOn = opts.alerts !== false;
  let enabled = opts.enabled;
  let items: Drawing[] = [];
  let tool: Tool = "select";
  let selected: string | null = null;
  let pending: Pt | null = null;     // first point of a 2- or 3-point tool
  let second: Pt | null = null;      // second point of a 3-point tool
  let hover: Pt | null = null;       // live preview end point
  let drag: { id: string; idx: number | null; start: Pt; orig: Pt[] } | null = null;
  let saveTimer = 0;

  // ---------------------------------------------------------------- projection
  const T = () => times();
  const step = (ts: number[]) => (ts.length > 1 ? (ts[ts.length - 1] - ts[0]) / (ts.length - 1) : 86400);
  const logicalOf = (tv: number): number | null => {
    const ts = T();
    if (!ts.length) return null;
    const n = ts.length;
    if (tv <= ts[0]) return (tv - ts[0]) / step(ts);
    if (tv >= ts[n - 1]) return n - 1 + (tv - ts[n - 1]) / step(ts);
    let lo = 0, hi = n - 1;
    while (hi - lo > 1) {
      const mid = (lo + hi) >> 1;
      if (ts[mid] <= tv) lo = mid; else hi = mid;
    }
    return lo + (tv - ts[lo]) / (ts[hi] - ts[lo] || 1);
  };
  const timeOf = (logical: number): number => {
    const ts = T();
    const n = ts.length;
    if (logical <= 0) return ts[0] + logical * step(ts);
    if (logical >= n - 1) return ts[n - 1] + (logical - (n - 1)) * step(ts);
    const i = Math.floor(logical);
    return ts[i] + (logical - i) * (ts[i + 1] - ts[i]);
  };
  const toX = (tv: number) => {
    const l = logicalOf(tv);
    return l === null ? null : chart.timeScale().logicalToCoordinate(l as Logical);
  };
  const toY = (pv: number) => series.priceToCoordinate(pv);
  const fromXY = (x: number, y: number): Pt | null => {
    const l = chart.timeScale().coordinateToLogical(x);
    const pv = series.coordinateToPrice(y);
    return l === null || pv === null ? null : { t: timeOf(l), v: pv };
  };
  const paneH = () => chart.paneSize(0).height;
  const plotW = () => chart.timeScale().width();
  // Magnet: snap to the nearest of the bar's open/high/low/close (or the line value), at that bar's exact time.
  const snap = (p: Pt, x: number, y: number): Pt => {
    if (!draw.magnet) return p;
    const l = chart.timeScale().coordinateToLogical(x);
    if (l === null) return p;
    const i = Math.round(l);
    const b = series.dataByIndex(i) as unknown as Record<string, unknown> | null;
    const ts = T();
    if (!b || ts[i] === undefined) return p;
    let best = p.v, bd = Infinity;
    for (const k of ["open", "high", "low", "close", "value"]) {
      const val = b[k];
      if (typeof val !== "number" || !Number.isFinite(val)) continue;
      const yy = toY(val);
      if (yy !== null && Math.abs(yy - y) < bd) { bd = Math.abs(yy - y); best = val; }
    }
    return { t: ts[i], v: best };
  };
  const lastPx = (): number | null => {
    const fromOpt = opts.lastPrice?.();
    if (fromOpt !== undefined && fromOpt !== null && Number.isFinite(fromOpt)) return fromOpt;
    const data = series.data() as unknown as readonly Record<string, unknown>[];
    for (let i = data.length - 1; i >= 0; i--) {
      const x = data[i].close ?? data[i].value;
      if (typeof x === "number" && Number.isFinite(x)) return x;
    }
    return null;
  };

  // ---------------------------------------------------------------- DOM
  const svg = document.createElementNS(NS, "svg");
  svg.classList.add("draw-layer");
  host.append(svg);
  const bar = el("div", { class: "draw-side", style: { width: `${SIDEBAR_W}px` } });
  host.append(bar);
  const editor = el("input", { class: "draw-text", hidden: true }) as HTMLInputElement;
  host.append(editor);
  /** The controls of the selected drawing (font size, fill, duplicate, lock, delete), floating over it. */
  const selbar = el("div", { class: "ds-selbar", role: "toolbar", "aria-label": t("Desenho selecionado", "Selected drawing"), hidden: true,
    onmousedown: (e: MouseEvent) => e.stopPropagation() });
  host.append(selbar);
  let pop: HTMLElement | null = null;   // colour popover

  const placeLayer = () => {
    const hb = host.getBoundingClientRect(), bb = box.getBoundingClientRect();
    Object.assign(svg.style, { left: `${bb.left - hb.left}px`, top: `${bb.top - hb.top}px`, width: `${plotW()}px`, height: `${paneH()}px` });
    svg.setAttribute("width", String(plotW()));
    svg.setAttribute("height", String(paneH()));
    svg.style.pointerEvents = tool === "select" ? "none" : "all";
    svg.style.cursor = tool === "select" ? "default" : "crosshair";
    bar.style.top = `${box.offsetTop}px`;   // the column runs beside the plot, under the toolbar line
  };

  const closePop = () => { pop?.remove(); pop = null; };
  const btn = (k: string, title: string, on: boolean, click: () => void, extra = "") =>
    el("button", { class: `ds-b ${on ? "on" : ""} ${extra}`, title, "aria-label": title, "aria-pressed": on ? "true" : undefined,
                   onclick: (e: MouseEvent) => { e.stopPropagation(); click(); } }, icon(k));

  const paintBar = () => {
    closePop();
    if (!enabled) {
      bar.replaceChildren(el("span", { class: "ds-off", title: opts.disabledNote ?? "" }, icon("off")));
      return;
    }
    const swatch = el("button", { class: "ds-b ds-color", title: t("Cor do desenho", "Drawing colour"),
                                  onclick: (e: MouseEvent) => { e.stopPropagation(); pop ? closePop() : openColours(swatch); } },
                      el("i", { style: { background: draw.color || accent() } }));
    const extra = MORE.find(([k]) => k === tool);
    const more: HTMLElement = btn("more", t("Mais ferramentas", "More tools"), false, () => (pop ? closePop() : openMore(more)));
    const styleBtn: HTMLElement = btn("style", t("Espessura e traço (do desenho selecionado ou dos próximos)", "Width and dash (of the selected drawing, or of the next ones)"), false,
      () => (pop ? closePop() : openStyle(styleBtn)));
    bar.replaceChildren(
      ...TOOLS.filter(([k]) => k !== "alert" || alertsOn).map(([k, pt, en]) => btn(k, t(pt, en), tool === k, () => setTool(tool === k ? "select" : k))),
      ...(extra ? [btn(extra[0], t(extra[1], extra[2]), true, () => setTool("select"))] : []),
      more,
      el("span", { class: "ds-sep" }),
      swatch, styleBtn,
      btn("magnet", t("Ímã: encaixa os pontos na abertura/máxima/mínima/fechamento da barra", "Magnet: snap points to the bar's open/high/low/close"),
          draw.magnet, () => { draw.magnet = !draw.magnet; paintBar(); }),
      el("span", { class: "ds-sep" }),
      btn("erase", t("Apagar selecionado (Delete)", "Delete selected (Delete)"), false, () => removeSelected()),
      btn("trash", t("Apagar todos os desenhos deste ativo (alertas ficam: apague-os um a um ou no SALT)",
                     "Delete every drawing on this security (alerts stay: delete them one by one or in SALT)"), false, () => {
        const n = items.filter((d) => d.type !== "alert").length;
        if (n && confirm(t(`Apagar ${n} desenho(s) de ${ticker}?`, `Delete ${n} drawing(s) on ${ticker}?`))) clearAll(); else if (!n) toast(t("Nenhum desenho para apagar", "No drawings to delete"));
      }),
      btn(hideAll ? "eyeOff" : "eye", hideAll ? t("Mostrar desenhos", "Show drawings") : t("Ocultar desenhos", "Hide drawings"),
          hideAll, () => { hideAll = !hideAll; if (hideAll) { selected = null; tool = "select"; pending = null; } paintBar(); render(); }));
  };

  function openColours(anchor: HTMLElement) {
    pop = el("div", { class: "ds-pop", style: { left: `${SIDEBAR_W + 2}px` } },
      ...COLORS.map((tk) => { const c = tk ? cssVar(tk) : ""; return el("button", { class: `ds-sw ${c === draw.color ? "on" : ""}`, title: tk ? c : t("Destaque do tema", "Theme accent"), style: { background: swatchColor(tk) },
        onclick: (e: MouseEvent) => {
          e.stopPropagation();
          draw.color = c;
          const d = cur();
          if (d && d.type !== "alert") { before(); d.color = c; save(); }
          paintBar(); render();
        } }); }));
    host.append(pop);
    pop.style.top = `${bar.offsetTop + anchor.offsetTop - bar.scrollTop}px`;
  }
  /** Flyout of the other tools. */
  function openMore(anchor: HTMLElement) {
    pop = el("div", { class: "ds-pop ds-more", style: { left: `${SIDEBAR_W + 2}px` } }, ...MORE.map(([k, pt, en]) =>
      el("button", { class: `ds-mi ${tool === k ? "on" : ""}`, onclick: (e: MouseEvent) => { e.stopPropagation(); closePop(); setTool(k); } }, icon(k), el("span", {}, t(pt, en)))));
    place(anchor);
  }
  /** Width 1–4 and the five dashes, for the selected drawing or the next ones. */
  function openStyle(anchor: HTMLElement) {
    const d = cur(), defs = chartDefaults();
    const now = { w: d?.w ?? (d ? 1 : defs.drawWidth), dash: d ? d.dash ?? 0 : defs.drawDash };
    const set = (o: { w?: number; dash?: number }) => {
      const x = cur();
      if (x && x.type !== "alert") { before(); Object.assign(x, o); save(); render(); }
      else saveChartDefaults({ ...(o.w ? { drawWidth: o.w } : {}), ...(o.dash !== undefined ? { drawDash: o.dash } : {}) });
      closePop();
    };
    const line = (w: number, dash: number) => {
      const s = el("span", { class: "ds-line" });
      s.innerHTML = `<svg width="44" height="10"><path d="M1 5h42" stroke="currentColor" stroke-width="${w}" stroke-dasharray="${DASH[dash]}"/></svg>`;
      return s;
    };
    pop = el("div", { class: "ds-pop ds-more", style: { left: `${SIDEBAR_W + 2}px` } },
      ...[1, 2, 3, 4].map((w) => el("button", { class: `ds-mi ${now.w === w ? "on" : ""}`, title: `${w} px`, onclick: (e: MouseEvent) => { e.stopPropagation(); set({ w }); } }, line(w, 0))),
      ...DASH.map((_, dash) => el("button", { class: `ds-mi ${now.dash === dash ? "on" : ""}`, title: t("Traço", "Dash"), onclick: (e: MouseEvent) => { e.stopPropagation(); set({ dash }); } }, line(1.5, dash))));
    place(anchor);
  }
  function place(anchor: HTMLElement) {
    host.append(pop!);
    pop!.style.top = `${Math.max(0, Math.min(bar.offsetTop + anchor.offsetTop - bar.scrollTop, host.clientHeight - pop!.offsetHeight - 4))}px`;
  }
  const onDocDown = (e: MouseEvent) => { if (pop && !pop.contains(e.target as Node)) closePop(); };
  document.addEventListener("mousedown", onDocDown);

  const cur = () => items.find((d) => d.id === selected) ?? null;
  const setTool = (k: Tool) => {
    tool = k;
    pending = null;
    second = null;
    hover = null;
    if (k !== "select") { selected = null; if (hideAll) hideAll = false; }
    paintBar();
    placeLayer();
    render();
  };

  // ---------------------------------------------------------------- axis tags (hline price, alert bell)
  // The SVG draws the lines; the series' price lines only put the coloured label on the price axis.
  // With the modern tag layer the label goes there instead, stacked with the last-value and study tags (a DOM tag would
  // otherwise cover the chart's own label); the price line itself then shows nothing.
  const tagLayer = opts.tags ?? null;
  const tagKey = (id: string) => `draw:${id}`;
  const tags = new Map<string, { pl: IPriceLine; key: string; o: ReturnType<typeof tagOf> }>();
  const tagOf = (d: Drawing) => {
    const color = d.type === "alert" ? (d.fired ? firedGrey() : accent()) : colorOf(d.color);
    const title = d.type !== "alert" ? ""
      : `🔔 ${d.fired ? t("disparou", "fired") : d.kind === "above" ? t("acima", "above") : t("abaixo", "below")}`;
    return { price: d.p[0].v, color, lineVisible: false, axisLabelVisible: !tagLayer, title,
             axisLabelColor: color, axisLabelTextColor: inkOn(color) };
  };
  function syncTags() {
    const want = enabled && !hideAll ? items.filter((d) => HORIZ.has(d.type) && (d.type === "alert" || defaults.annotationTag)) : [];
    const keep = new Set(want.map((d) => d.id));
    for (const [id, tg] of tags) {
      if (keep.has(id)) continue;
      try { series.removePriceLine(tg.pl); } catch { /* chart already gone */ }
      tags.delete(id);
      tagLayer?.remove(tagKey(id));
    }
    for (const d of want) {
      const o = tagOf(d);
      const key = `${o.price}|${o.color}|${o.title}`;
      const tg = tags.get(d.id);
      if (!tg) {
        const id = d.id;
        tags.set(id, { pl: series.createPriceLine(o), key, o });
        tagLayer?.add({ key: tagKey(id), series, value: () => {
          const e = tags.get(id);
          return e ? { price: e.o.price, color: e.o.color, title: e.o.title } : null;
        } });
      } else if (tg.key !== key) { tg.pl.applyOptions(o); tg.key = key; tg.o = o; }
    }
    tagLayer?.redraw();
  }

  // ---------------------------------------------------------------- render
  const mk = (tag: string, attrs: Record<string, string | number>, text?: string) => {
    const e = document.createElementNS(NS, tag);
    for (const [k, val] of Object.entries(attrs)) e.setAttribute(k, String(val));
    if (text !== undefined) e.textContent = text;
    return e;
  };

  function shape(d: Drawing, preview = false): SVGGElement | null {
    const g = document.createElementNS(NS, "g") as SVGGElement;
    const sel = d.id === selected;
    const col = colorOf(d.color);
    const w = (d.w ?? 1) + (sel ? 1 : 0.3), dash = DASH[d.dash ?? 0] ?? "";
    const xs = HORIZ.has(d.type) ? [0] : d.p.map((p) => toX(p.t)), ys = d.p.map((p) => toY(p.v));
    if (xs.some((x) => x === null) || ys.some((y) => y === null)) return null;
    const [x0, x1] = [xs[0]!, xs[1] ?? xs[0]!], [y0, y1] = [ys[0]!, ys[1] ?? ys[0]!];
    const W = plotW(), H = paneH();
    const hit = (e: SVGElement) => { e.setAttribute("pointer-events", preview ? "none" : "stroke"); return e; };
    const label = (x: number, y: number, s: string, anchor = "end", size = 11) =>
      mk("text", { x, y, fill: col, "font-size": size, "text-anchor": anchor, "pointer-events": "none" }, s);
    const defs = defaults;
    if (defs.drawTips && !preview) g.append(mk("title", {}, [d.text || d.type, ...d.p.map((p) => px(p.v))].join(" · ")));
    if (defs.ghost && d.type.startsWith("fib") && !sel) g.setAttribute("opacity", "0.38");
    const segment = (xa: number, ya: number, xb: number, yb: number, o: Record<string, string | number> = {}) =>
      hit(mk("line", { x1: xa, y1: ya, x2: xb, y2: yb, stroke: col, "stroke-width": w, "stroke-dasharray": dash, ...o }));
    const [x2, y2] = [xs[2] ?? x1, ys[2] ?? y1];
    /** "−12.3% · 45 d · 20%/y" of a two-point line (chart defaults: annualised change, time span). */
    const changeText = () => {
      const m = measure(d.p[0].t, d.p[0].v, d.p[1].t, d.p[1].v);
      const sg = (x: number) => `${x > 0 ? "+" : ""}${num(x, 2)}%`;
      return [m.pct === null ? num(m.abs) : sg(m.pct), defs.timeSpan || d.type === "measure" ? (m.days >= 1 ? `${num(m.days, 0)} d` : `${num(m.days * 24, 1)} h`) : "",
        defs.annualized && m.annual !== null ? t(`${sg(m.annual)} a.a.`, `${sg(m.annual)}/y`) : ""].filter(Boolean).join(" · ");
    };
    // A wide transparent twin under thin lines, so they are easy to grab.
    const grab = (attrs: Record<string, number>) =>
      preview ? null : hit(mk("line", { ...attrs, stroke: "transparent", "stroke-width": 8 }));
    if (d.type === "trend") {
      g.append(segment(x0, y0, x1, y1));
      if ((sel || preview) && (defs.annualized || defs.timeSpan)) g.append(label(x1 + 6, y1 - 4, changeText(), "start"));
    } else if (d.type === "ray") {
      // From the first point through the second, on to the plot edge.
      const dx = x1 - x0, dy = y1 - y0;
      const tx = dx > 0 ? (W - x0) / dx : dx < 0 ? -x0 / dx : Infinity;
      const ty = dy > 0 ? (H - y0) / dy : dy < 0 ? -y0 / dy : Infinity;
      const k = dx || dy ? Math.max(1, Math.min(tx, ty)) : 1;
      g.append(hit(mk("line", { x1: x0, y1: y0, x2: x0 + dx * k, y2: y0 + dy * k, stroke: col, "stroke-width": w, "stroke-dasharray": dash })));
    } else if (d.type === "arrow") {
      // Shaft stops at the head's base so the line doesn't poke through the tip; head scales with the stroke.
      const len = Math.hypot(x1 - x0, y1 - y0), head = Math.min(9 + w * 2, len * 0.6);
      const ux = len ? (x1 - x0) / len : 1, uy = len ? (y1 - y0) / len : 0;
      const bx = x1 - ux * head, by = y1 - uy * head, hw = head * 0.5;
      g.append(hit(mk("line", { x1: x0, y1: y0, x2: bx, y2: by, stroke: col, "stroke-width": w })),
               mk("polygon", { points: `${x1},${y1} ${bx - uy * hw},${by + ux * hw} ${bx + uy * hw},${by - ux * hw}`,
                               fill: col, stroke: col, "stroke-width": 1, "stroke-linejoin": "round",
                               "pointer-events": preview ? "none" : "visible" }));  // the filled head is grabbable too
    } else if (d.type === "hline") {
      // The price is on the axis tag (syncTags).
      // Extended over the whole plot, or only to the right of where it was put (chart defaults).
      const from = d.ext === false ? Math.max(0, toX(d.p[0].t) ?? 0) : 0;
      const gr = grab({ x1: from, y1: y0, x2: W, y2: y0 });
      if (gr) g.append(gr);
      g.append(segment(from, y0, W, y0, d.dash === undefined ? { "stroke-dasharray": "6 3" } : {}));
    } else if (d.type === "alert") {
      const c = d.fired ? firedGrey() : accent();
      const gr = grab({ x1: 0, y1: y0, x2: W, y2: y0 });
      if (gr) g.append(gr);
      g.append(hit(mk("line", { x1: 0, y1: y0, x2: W, y2: y0, stroke: c, "stroke-width": w, "stroke-dasharray": "4 3",
                                "stroke-opacity": d.ruleId ? 1 : 0.5 })));
      const word = d.kind === "above" ? t("acima de", "above") : t("abaixo de", "below");
      g.append(mk("title", {}, d.ruleId
        ? t(`Alerta SALT #${d.ruleId}: ${ticker} ${word} ${px(d.p[0].v)}${d.fired ? " — disparou hoje" : ""}. Arraste para mudar o nível; Delete apaga a regra.`,
            `SALT alert #${d.ruleId}: ${ticker} ${word} ${px(d.p[0].v)}${d.fired ? " — fired today" : ""}. Drag to change the level; Delete removes the rule.`)
        : t("Criando alerta no SALT…", "Creating the SALT alert…")));
    } else if (d.type === "vline") {
      const gr = grab({ x1: x0, y1: 0, x2: x0, y2: H });
      if (gr) g.append(gr);
      g.append(hit(mk("line", { x1: x0, y1: 0, x2: x0, y2: H, stroke: col, "stroke-width": w, "stroke-dasharray": d.dash === undefined ? "6 3" : dash })));
    } else if (d.type === "channel") {
      // Two parallel lines: the first two points, and the same slope through the third.
      const slope = x1 === x0 ? 0 : (y1 - y0) / (x1 - x0), off = y2 - (y0 + slope * (x2 - x0));
      if (d.fill !== false && defs.fibShade) g.append(mk("polygon", { points: `${x0},${y0} ${x1},${y1} ${x1},${y1 + off} ${x0},${y0 + off}`, fill: col, "fill-opacity": 0.08, "pointer-events": "none" }));
      g.append(segment(x0, y0, x1, y1), segment(x0, y0 + off, x1, y1 + off),
               mk("line", { x1: x0, y1: y0 + off / 2, x2: x1, y2: y1 + off / 2, stroke: col, "stroke-width": 1, "stroke-dasharray": "2 3", "pointer-events": "none" }));
    } else if (d.type === "regress") {
      // Least squares of the closes between the two points, with ± n deviations of the residuals.
      const ts = T(), a = Math.min(d.p[0].t, d.p[1].t), b = Math.max(d.p[0].t, d.p[1].t);
      const i0 = ts.findIndex((x) => x >= a), i1 = ts.length - 1 - [...ts].reverse().findIndex((x) => x <= b);
      const vals: number[] = [];
      for (let i = i0; i >= 0 && i <= i1; i++) {
        const row = series.dataByIndex(i) as unknown as Record<string, unknown> | null;
        const val = row?.close ?? row?.value;
        if (typeof val === "number") vals.push(val);
      }
      const r = regression(vals);
      const ax = r ? toX(ts[i0]) : null, bx = r ? toX(ts[i1]) : null;
      if (!r || ax === null || bx === null) g.append(segment(x0, y0, x1, y1, { "stroke-dasharray": "2 3" }));
      else {
        const nsd = d.sd ?? defs.regN, at = (i: number, k: number) => toY(r.a + r.b * i + k * r.sd);
        for (const k of [0, nsd, -nsd]) {
          const ya = at(0, k), yb = at(vals.length - 1, k);
          if (ya !== null && yb !== null) g.append(segment(ax, ya, bx, yb, k ? { "stroke-width": 1, "stroke-dasharray": "4 3" } : {}));
        }
        const yl = at(vals.length - 1, 0);
        if (yl !== null) g.append(label(bx + 6, yl - 4, `R² ${num(r.r2, 2)} · ±${num(nsd, 1)}σ`, "start"));
      }
    } else if (d.type === "ellipse") {
      const e = mk("ellipse", { cx: (x0 + x1) / 2, cy: (y0 + y1) / 2, rx: Math.abs(x1 - x0) / 2, ry: Math.abs(y1 - y0) / 2, stroke: col, "stroke-width": w, "stroke-dasharray": dash,
                                fill: col, "fill-opacity": d.fill === false ? 0 : 0.1 });
      e.setAttribute("pointer-events", preview ? "none" : "visible");
      g.append(e);
    } else if (d.type === "measure") {
      const up = d.p[1].v >= d.p[0].v, c = up ? cssVar("--up") : cssVar("--down");
      const r = mk("rect", { x: Math.min(x0, x1), y: Math.min(y0, y1), width: Math.abs(x1 - x0), height: Math.abs(y1 - y0), fill: c, "fill-opacity": 0.12, stroke: c, "stroke-width": w, "stroke-dasharray": dash });
      r.setAttribute("pointer-events", preview ? "none" : "visible");
      g.append(r, mk("text", { x: (x0 + x1) / 2, y: up ? Math.min(y0, y1) - 5 : Math.max(y0, y1) + 13, fill: c, "font-size": 11, "text-anchor": "middle", "pointer-events": "none" },
        `${d.p[1].v - d.p[0].v > 0 ? "+" : ""}${num(d.p[1].v - d.p[0].v)} · ${changeText()}`));
    } else if (d.type === "pitchfork") {
      const [a, b, c]: P2[] = [{ x: x0, y: y0 }, { x: x1, y: y1 }, { x: x2, y: y2 }];
      const f = pitchfork(a, b, c);
      for (const [p, main] of [[a, true], [b, false], [c, false]] as const) {
        const k = toEdge(p, f.dx, f.dy, W, H);
        g.append(segment(p.x, p.y, p.x + f.dx * k, p.y + f.dy * k, main ? {} : { "stroke-width": 1 }));
      }
      g.append(segment(b.x, b.y, c.x, c.y, { "stroke-width": 1, "stroke-dasharray": "2 3" }));
    } else if (d.type === "fibfan") {
      for (const L of [0.382, 0.5, 0.618]) {
        const yy = toY(d.p[1].v + (d.p[0].v - d.p[1].v) * L);
        if (yy === null) continue;
        const k = toEdge({ x: x0, y: y0 }, x1 - x0, yy - y0, W, H);
        g.append(segment(x0, y0, x0 + (x1 - x0) * k, y0 + (yy - y0) * k, { "stroke-width": L === 0.5 ? w : 1 }));
        if (defs.fibValues) g.append(label(x1 + 4, yy - 2, `${(L * 100).toFixed(1)}%`, "start", FIB_FONT[defs.fibFont]));
      }
      g.append(segment(x0, y0, x1, y1, { "stroke-dasharray": "2 3" }));
    } else if (d.type === "fibarc") {
      const R = Math.hypot(x1 - x0, y1 - y0), below = y0 >= y1;
      for (const L of [0.382, 0.5, 0.618, 1]) {
        const rr = R * L;
        g.append(hit(mk("path", { d: `M${x1 - rr},${y1} A${rr},${rr} 0 0 ${below ? 0 : 1} ${x1 + rr},${y1}`, fill: "none", stroke: col, "stroke-width": w, "stroke-dasharray": dash })));
        if (defs.fibValues) g.append(label(x1, y1 + (below ? rr - 3 : 12 - rr), `${(L * 100).toFixed(1)}%`, "middle", FIB_FONT[defs.fibFont]));
      }
      if (defs.arcBase) g.append(segment(x0, y0, x1, y1, { "stroke-dasharray": "2 3" }));
    } else if (d.type === "fibtime") {
      const unit = x1 - x0;
      for (const k of (defs.fibAll ? [...FIB_TIME, 34, 55, 89, 144, 233, 377, 610] : FIB_TIME)) {
        const x = x0 + unit * k;
        if (x < 0 || x > W) continue;
        g.append(segment(x, 0, x, H, { "stroke-width": k <= 1 ? w : 1, "stroke-opacity": 0.8 }));
        if (defs.fibValues) g.append(label(x + 3, H - 6, String(k), "start", FIB_FONT[defs.fibFont]));
      }
    } else if (d.type === "callout") {
      const fs = CALLOUT_FONT[d.fontSize ?? "M"], text = d.text || "…", tw = Math.max(40, text.length * fs * 0.54 + 12), th = fs + 8;
      // The box: the panel colour, or tinted with the drawing's colour when it is filled.
      const r = mk("rect", { x: x1, y: y1 - th + 2, width: tw, height: th, fill: fillOn(d) ? col : cssVar("--bg-panel"), "fill-opacity": fillOn(d) ? 0.2 : 1, stroke: col, "stroke-width": 1 });
      r.setAttribute("pointer-events", preview ? "none" : "visible");
      g.append(segment(x0, y0, x1, y1), mk("circle", { cx: x0, cy: y0, r: 2.5, fill: col, "pointer-events": "none" }), r,
               mk("text", { x: x1 + 6, y: y1 - 4, fill: col, "font-size": fs, "pointer-events": "none" }, text));
    } else if (d.type === "rect") {
      const r = mk("rect", { x: Math.min(x0, x1), y: Math.min(y0, y1), width: Math.abs(x1 - x0), height: Math.abs(y1 - y0),
                             stroke: col, "stroke-width": w, "stroke-dasharray": dash, fill: col, "fill-opacity": d.fill === false ? 0 : 0.12 });
      r.setAttribute("pointer-events", preview ? "none" : "visible");
      g.append(r);
    } else if (d.type === "text") {
      const fs = TEXT_FONT[d.fontSize ?? "M"], text = d.text || "…";
      // Filled: a tinted box behind the label (a sticky note on the chart).
      if (fillOn(d)) g.append(mk("rect", { x: x0 - 4, y: y0 - fs - 1, width: text.length * fs * 0.56 + 8, height: fs + 7, rx: 2, fill: col, "fill-opacity": 0.18, stroke: col, "stroke-opacity": 0.5, "stroke-width": 1, "pointer-events": "none" }));
      const tx = mk("text", { x: x0, y: y0, fill: col, "font-size": fs, "font-weight": sel ? 700 : 400 }, text);
      tx.setAttribute("pointer-events", preview ? "none" : "visible");
      g.append(tx);
    } else if (d.type === "fib") {
      const left = Math.min(x0, x1);
      if (defs.fibShade) FIB.slice(0, -1).forEach((L, i) => {
        const at = (l: number) => toY(d.p[0].v + (d.p[1].v - d.p[0].v) * (1 - l));
        const ya = at(L), yb = at(FIB[i + 1]);
        if (ya !== null && yb !== null) g.append(mk("rect", { x: left, y: Math.min(ya, yb), width: Math.max(0, W - left), height: Math.abs(yb - ya), fill: col, "fill-opacity": i % 2 ? 0.03 : 0.07, "pointer-events": "none" }));
      });
      for (const L of FIB) {
        const price = d.p[0].v + (d.p[1].v - d.p[0].v) * (1 - L);
        const y = toY(price);
        if (y === null) continue;
        g.append(hit(mk("line", { x1: left, y1: y, x2: W, y2: y, stroke: col, "stroke-width": L === 0.5 || L === 0.618 ? w : 1, "stroke-opacity": 0.85 })),
                 label(left + 4, y - 2, `${(L * 100).toFixed(1)}%${defs.fibValues ? `  ${num(price)}` : ""}`, "start", FIB_FONT[defs.fibFont]));
      }
      g.append(mk("line", { x1: x0, y1: y0, x2: x1, y2: y1, stroke: col, "stroke-width": 1, "stroke-dasharray": "2 3", "pointer-events": "none" }));
    }
    if (!preview) {
      g.style.cursor = d.locked ? "pointer" : HORIZ.has(d.type) ? "ns-resize" : d.type === "vline" ? "ew-resize" : "move";
      g.addEventListener("mousedown", (e) => startDrag(e, d.id, null));
      g.addEventListener("contextmenu", (e) => drawingMenu(e, d.id));
      if (d.locked) {
        // A small padlock by the drawing's anchor: it neither moves nor is deleted until unlocked.
        const [lx, ly] = HORIZ.has(d.type) ? [W - 16, y0 - 14] : d.type === "vline" ? [x0 + 3, 4] : [x0 + 4, y0 - 16];
        const lock = mk("path", { d: LOCK_PATH, transform: `translate(${Math.round(lx)},${Math.round(ly)})`, fill: "none", stroke: cssVar("--text-muted"), "stroke-width": 1.2, "pointer-events": "none" });
        lock.append(mk("title", {}, t("Travado", "Locked")));
        g.append(lock);
      }
      if (sel && !d.locked && !HORIZ.has(d.type) && d.type !== "vline" && d.type !== "text") {
        const corners: [number, number, number][] = [[0, x0, y0], [1, x1, y1]];
        if (d.type === "rect") corners.push([2, x0, y1], [3, x1, y0]);
        if (THREE_POINT.has(d.type) && d.p[2]) corners.push([4, x2, y2]);
        for (const [corner, hx, hy] of corners) {
          const hnd = mk("rect", { x: hx - 4, y: hy - 4, width: 8, height: 8, fill: cssVar("--chart-bg"), stroke: col, "pointer-events": "all" });
          // Resize cursor follows the corner's diagonal (↖↘ vs ↗↙); line/Fibonacci endpoints use a crosshair.
          const other = corners.find(([c]) => c === [1, 0, 3, 2, 0][corner])!;
          (hnd as SVGElement).style.cursor = d.type !== "rect" ? "crosshair" : (hx - other[1]) * (hy - other[2]) > 0 ? "nwse-resize" : "nesw-resize";
          hnd.addEventListener("mousedown", (e) => startDrag(e as MouseEvent, d.id, corner));
          g.append(hnd);
        }
      }
    }
    return g;
  }

  // ---------------------------------------------------------------- the selected drawing: font, fill, duplicate, lock
  /** What can be done to one drawing, for the floating bar and the right-click menu. */
  const selActions = (d: Drawing) => ({
    font: HAS_FONT.has(d.type), fill: HAS_FILL.has(d.type),
    setFont: (fs: "S" | "M" | "L") => { if (d.locked) return lockedNote(); before(); d.fontSize = fs === "M" ? undefined : fs; save(); render(); },
    toggleFill: () => { if (d.locked) return lockedNote(); before(); d.fill = !fillOn(d); save(); render(); },
    duplicate: () => duplicate(d),
    toggleLock: () => { before(); d.locked = !d.locked || undefined; save(); render(); },
    remove: () => { selected = d.id; removeSelected(); },
  });
  const lockedNote = () => toast(t("Desenho travado: destrave-o primeiro", "Drawing locked: unlock it first"));
  function paintSelbar() {
    const d = cur();
    if (!d || d.type === "alert" || !enabled || hideAll || drag || tool !== "select") { selbar.hidden = true; return; }
    const a = selActions(d), fs = d.fontSize ?? "M";
    const b = (label: string, title: string, run: () => void, on = false, disabled = false) =>
      el("button", { type: "button", class: on ? "on" : "", title, "aria-label": title, "aria-pressed": on ? "true" : undefined, disabled, onclick: (e: MouseEvent) => { e.stopPropagation(); run(); } }, label);
    const sep = () => el("span", { class: "ds-sep" });
    selbar.replaceChildren(
      ...(a.font ? [...(["S", "M", "L"] as const).map((k) => b(k, t(`Fonte ${k === "S" ? "pequena" : k === "M" ? "média" : "grande"}`, `${k === "S" ? "Small" : k === "M" ? "Medium" : "Large"} font`), () => a.setFont(k), fs === k, !!d.locked)), sep()] : []),
      ...(a.fill ? [b("▦", t("Preenchimento", "Fill / shading"), a.toggleFill, fillOn(d), !!d.locked)] : []),
      b("⧉", t("Duplicar", "Duplicate"), a.duplicate),
      b(d.locked ? "🔒" : "🔓", d.locked ? t("Destravar", "Unlock") : t("Travar (não move nem apaga)", "Lock (no move, no delete)"), a.toggleLock, !!d.locked),
      sep(),
      b("✕", t("Apagar (Delete)", "Delete (Delete)"), a.remove, false, !!d.locked));
    // Over the drawing: above its highest point, clamped inside the plot.
    const xs = HORIZ.has(d.type) ? [plotW() - 160] : d.p.map((p) => toX(p.t) ?? 0), ys = d.p.map((p) => toY(p.v) ?? 0);
    const sb = svg.getBoundingClientRect(), hb = host.getBoundingClientRect();
    selbar.hidden = false;
    const w = selbar.offsetWidth || 160;
    const x = Math.max(4, Math.min(Math.min(...xs), plotW() - w - 4)), y = Math.max(4, Math.min(...ys) - 34);
    Object.assign(selbar.style, { left: `${sb.left - hb.left + x}px`, top: `${sb.top - hb.top + y}px` });
  }
  function drawingMenu(e: MouseEvent, id: string) {
    const d = items.find((x) => x.id === id);
    if (!d || tool !== "select" || d.type === "alert") return;
    e.preventDefault();
    e.stopPropagation();
    selected = id;
    render();
    const a = selActions(d), fs = d.fontSize ?? "M";
    const at = el("span", { style: { position: "fixed", left: `${e.clientX}px`, top: `${e.clientY}px`, width: "0", height: "0" } });
    document.body.append(at);
    const items_: MenuItem[] = [
      ...(a.font ? (["S", "M", "L"] as const).map((k, i): MenuItem => ({ label: t(k === "S" ? "Fonte pequena" : k === "M" ? "Fonte média" : "Fonte grande", k === "S" ? "Small font" : k === "M" ? "Medium font" : "Large font"),
        checked: fs === k, disabled: !!d.locked, ...(i ? {} : { head: t("Fonte", "Font") }), run: () => a.setFont(k) })) : []),
      ...(a.fill ? [{ label: t("Preenchimento", "Fill / shading"), checked: fillOn(d), disabled: !!d.locked, sep: a.font, run: a.toggleFill }] : []),
      { label: t("Duplicar", "Duplicate"), sep: a.font || a.fill, run: a.duplicate },
      { label: d.locked ? t("Destravar", "Unlock") : t("Travar", "Lock"), checked: !!d.locked, run: a.toggleLock },
      { label: t("Apagar", "Delete"), disabled: !!d.locked, run: a.remove },
    ];
    openMenu(at, items_, { plain: true, cls: "fa-menu" });
    setTimeout(() => at.remove(), 0);
  }
  /** A copy of `d`, a little to the right and below (12 px), selected; undo takes it back. */
  function duplicate(d: Drawing) {
    before();
    const shift = (p: Pt): Pt => {
      const x = HORIZ.has(d.type) ? null : toX(p.t), y = toY(p.v);
      const q = y === null ? null : fromXY(x === null ? 0 : x + 12, y + 12);
      return q ? { t: HORIZ.has(d.type) ? p.t : q.t, v: q.v } : { ...p };
    };
    const nd: Drawing = { ...d, id: Math.random().toString(36).slice(2, 10), p: d.p.map(shift), locked: undefined };
    items.push(nd);
    selected = nd.id;
    save();
    render();
  }

  function render() {
    paintSelbar();
    if (!enabled || hideAll) { svg.replaceChildren(); syncTags(); placeLayer(); return; }
    placeLayer();
    const nodes: SVGGElement[] = [];
    for (const d of items) { const s = shape(d); if (s) nodes.push(s); }
    if (pending && hover && (TWO_POINT.has(tool) || THREE_POINT.has(tool))) {
      // A three-point tool draws its first leg as a line until the second click.
      const three = THREE_POINT.has(tool);
      const s = shape({ id: "_preview", type: (three && !second ? "trend" : tool) as Drawing["type"], p: three && second ? [pending, second, hover] : [pending, hover], color: draw.color }, true);
      if (s) nodes.push(s);
    }
    svg.replaceChildren(...nodes);
    syncTags();
  }

  // ---------------------------------------------------------------- interaction
  const pointFrom = (e: MouseEvent, magnetic = false): Pt | null => {
    const r = svg.getBoundingClientRect();
    const x = e.clientX - r.left, y = e.clientY - r.top;
    const p = fromXY(x, y);
    return p && magnetic ? snap(p, x, y) : p;
  };

  svg.addEventListener("mousemove", (e) => {
    if (tool === "select" || !pending) return;
    if (defaults.drawPan) {
      const x = e.clientX - svg.getBoundingClientRect().left;
      const delta = x < 12 ? -1 : x > plotW() - 12 ? 1 : 0;
      const ts = chart.timeScale();
      if (delta) ts.scrollToPosition(ts.scrollPosition() + delta, false);
    }
    hover = pointFrom(e, true);
    render();
  });
  svg.addEventListener("mousedown", (e) => {
    if (tool === "select" || e.button !== 0) return;
    e.preventDefault();      // no text selection; the click still reaches the panel, which becomes active
    takeFocus();
    const p = pointFrom(e, true);
    if (!p) return;
    const add = (d: Omit<Drawing, "id" | "color">) => {
      before();
      const nd = fresh(d);
      items.push(nd);
      save();
      // Chart defaults → Annotations → Persist tool: the same tool stays for the next one.
      const keep = chartDefaults().persistTool && d.type !== "text" && d.type !== "callout";
      setTool(keep ? tool : "select");
      selected = keep ? null : nd.id;
      render();
      return nd;
    };
    if (tool === "alert") createAlert(p);
    else if (tool === "hline" || tool === "vline") add({ type: tool, p: [p] });
    else if (tool === "text") editText(add({ type: "text", p: [p], text: "" }));
    else if (!pending) { pending = p; hover = p; render(); }
    else if (THREE_POINT.has(tool) && !second) { second = p; render(); }
    else if (THREE_POINT.has(tool)) add({ type: tool as Drawing["type"], p: [pending, second!, p] });
    else if (tool === "callout") editText(add({ type: "callout", p: [pending, p], text: "" }));
    else add({ type: tool as Drawing["type"], p: [pending, p] });
  });

  function startDrag(e: MouseEvent, id: string, idx: number | null) {
    if (tool !== "select" || e.button !== 0 || (e as any).__pbbDrag) return;
    (e as any).__pbbDrag = true;   // the handle (target) handles this press; the shape (bubbling) must not
    e.preventDefault();
    const d = items.find((x) => x.id === id);
    // Double-click on a text label edits it. Detected on the second press (detail 2), not with a dblclick listener:
    // the first press re-renders the layer, so the node a dblclick would target no longer exists.
    if ((d?.type === "text" || d?.type === "callout") && e.detail >= 2 && !d.locked) { selected = id; editText(d); return; }
    takeFocus();             // so Del / Backspace go to this chart, not to the command line
    const p = pointFrom(e);
    if (!d || !p) return;
    selected = id;
    if (d.locked) { paintBar(); render(); return; }   // selected (to unlock it), never moved
    if (d.type === "alert" && !d.ruleId) { render(); return; }  // still being created in SALT
    drag = { id, idx, start: p, orig: d.p.map((q) => ({ ...q })) };
    dragBefore = d.type === "alert" ? null : snapshot();
    paintBar();
    render();
  }
  const onMove = (e: MouseEvent) => {
    if (!drag) return;
    const d = items.find((x) => x.id === drag!.id);
    const p = pointFrom(e, drag.idx !== null || HORIZ.has(d?.type ?? "trend"));
    if (!d || !p) return;
    if (HORIZ.has(d.type)) {
      // Horizontal levels only move in price (the magnet snaps them to the bar under the cursor).
      d.p = [{ t: d.p[0].t, v: draw.magnet ? p.v : drag.orig[0].v + (p.v - drag.start.v) }];
    } else if (drag.idx === null) {
      // Move the whole shape: shift in bar-index space (keeps shape across gaps) and in price.
      const l0 = logicalOf(drag.start.t)!, l1 = logicalOf(p.t)!;
      d.p = drag.orig.map((q) => ({ t: timeOf(logicalOf(q.t)! + (l1 - l0)), v: q.v + (p.v - drag!.start.v) }));
    } else {
      // Resize: corner 0/1 move a point; rectangle corners 2/3 combine one point's time with the other's price.
      const [a, b, c] = drag.orig;
      if (drag.idx === 0) d.p = [p, ...(b ? [b] : []), ...(c ? [c] : [])];
      else if (drag.idx === 1) d.p = [a, p, ...(c ? [c] : [])];
      else if (drag.idx === 4) d.p = [a, b, p];
      else if (drag.idx === 2) d.p = [{ t: p.t, v: a.v }, { t: b.t, v: p.v }];
      else d.p = [{ t: a.t, v: p.v }, { t: p.t, v: b.v }];
    }
    render();
  };
  const onUp = () => {
    if (!drag) return;
    const d = items.find((x) => x.id === drag!.id);
    const moved = d && d.p.some((q, i) => q.v !== drag!.orig[i]?.v || q.t !== drag!.orig[i]?.t);
    drag = null;
    if (d?.type === "alert") { if (moved) moveAlert(d); }
    else if (moved) { if (dragBefore) opts.onEdit?.(dragBefore); save(); }
    dragBefore = null;
    paintSelbar();
  };
  window.addEventListener("mousemove", onMove);
  window.addEventListener("mouseup", onUp);

  // Click on the empty chart (not on a shape) clears the selection.
  const onChartClick = () => { if (tool === "select" && selected && !drag) { selected = null; render(); } };
  chart.subscribeClick(onChartClick);

  function removeSelected() {
    const d = cur();
    if (!d) return toast(t("Selecione um desenho primeiro", "Select a drawing first"));
    if (d.locked) return lockedNote();
    if (d.type !== "alert") before();
    items = items.filter((x) => x !== d);
    selected = null;
    if (d.type === "alert") deleteAlert(d);
    else save();
    render();
  }
  function takeFocus() {
    (document.activeElement as HTMLElement | null)?.blur();
    v.body.focus({ preventScroll: true });
  }
  const onKey = (e: KeyboardEvent) => {
    if (e.defaultPrevented) return;
    const tgt = e.target as HTMLElement | null;
    // Keys typed into a field belong to it — except an empty command line, where Del means "delete drawing".
    const isEmptyCmd = tgt?.tagName === "INPUT" && tgt.id === "cmd" && (tgt as HTMLInputElement).value === "";
    const inField = !!tgt?.closest?.("input, textarea, select, [contenteditable]") && !isEmptyCmd;
    if (!host.isConnected || inField || tgt === editor || !enabled) return;
    if (!v.body.closest(".panel")?.classList.contains("active")) return;
    if (e.key === "Escape" && (tool !== "select" || selected || pop)) { selected = null; setTool("select"); }
    else if ((e.key === "Delete" || e.key === "Backspace") && selected) { e.preventDefault(); removeSelected(); }
  };
  document.addEventListener("keydown", onKey);

  function editText(d: Drawing) {
    const at = d.p[d.p.length - 1];
    const x = toX(at.t), y = toY(at.v);
    if (x === null || y === null) return;
    const sb = svg.getBoundingClientRect(), hb = host.getBoundingClientRect();
    Object.assign(editor.style, { left: `${sb.left - hb.left + x}px`, top: `${sb.top - hb.top + y - 16}px`, color: colorOf(d.color) });
    editor.value = d.text ?? "";
    editor.hidden = false;
    editor.focus();
    const done = (commit: boolean) => {
      editor.hidden = true;
      editor.onkeydown = null;
      editor.onblur = null;
      if (commit && editor.value.trim()) d.text = editor.value.trim();
      else if (!d.text) items = items.filter((x) => x.id !== d.id);
      save();
      render();
    };
    editor.onkeydown = (e) => { if (e.key === "Enter") done(true); else if (e.key === "Escape") done(false); e.stopPropagation(); };
    editor.onblur = () => done(true);
  }

  // ---------------------------------------------------------------- SALT alert lines
  const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));
  /** Copy a SALT rule (as returned by the worker) onto its line. */
  const applyRule = (d: Drawing, r: any, today: string) => {
    const was = d.id;
    d.ruleId = r.id;
    d.id = `salt-${r.id}`;
    if (selected === was) selected = d.id;
    d.kind = r.kind;
    d.p = [{ t: d.p[0]?.t ?? 0, v: r.value }];
    d.fired = r.fired_day === today && !r.rearm;
  };

  // SALT writes in flight, and a counter bumped by each one: a poll that overlaps or predates a write is dropped
  // (it could re-add a line being created or put a moved line back at its old level); the next poll catches up.
  let alertOps = 0, alertGen = 0;
  const alertWrite = async <R>(f: () => Promise<R>): Promise<R> => {
    alertOps++; alertGen++;
    try { return await f(); } finally { alertOps--; }
  };

  async function createAlert(p: Pt) {
    setTool("select");
    const last = lastPx();
    if (last === null) return toast(t("Sem último preço: não dá para saber se o alerta é acima ou abaixo", "No last price: can't tell whether the alert is above or below"));
    const value = level(p.v);
    if (!(value > 0)) return toast(t("O nível do alerta deve ser positivo", "The alert level must be positive"));
    const kind = value > last ? "above" : "below";
    const d: Drawing = { id: `alert-${Math.random().toString(36).slice(2, 8)}`, type: "alert", p: [{ t: p.t, v: value }], color: accent(), kind };
    items.push(d);
    selected = d.id;
    render();
    try {
      const r = await alertWrite(() => post("/api/salt/rules", { op: "create", rule: { kind, ticker: TK, value, note: "CHART" } }));
      applyRule(d, r.rule, todayBrt());
      // Deleted while SALT was still creating it: delete the new rule now (it has an id at last).
      if (!items.includes(d)) { void deleteAlert(d); return render(); }
      toast(t(`Alerta SALT criado: ${ticker} ${kind === "above" ? "acima de" : "abaixo de"} ${px(value)} (último ${px(last)})`,
              `SALT alert created: ${ticker} ${kind} ${px(value)} (last ${px(last)})`));
    } catch (e) {
      items = items.filter((x) => x !== d);
      if (selected === d.id) selected = null;
      toast(t(`Alerta não criado: ${errText(e)}`, `Alert not created: ${errText(e)}`));
    }
    render();
  }

  async function moveAlert(d: Drawing) {
    const value = level(d.p[0].v);
    d.p = [{ t: d.p[0].t, v: value }];
    if (!(value > 0)) { toast(t("O nível do alerta deve ser positivo", "The alert level must be positive")); return loadAlerts(); }
    // The side follows the new level: dragged across the last price, an "above" alert becomes a "below" one.
    const last = lastPx();
    const kind = last === null ? d.kind : value > last ? "above" : "below";
    render();
    try {
      const r = await alertWrite(() => post("/api/salt/rules", { op: "update", id: d.ruleId, rule: { kind, value } }));
      applyRule(d, r.rule, todayBrt());
      render();
    } catch (e) {
      toast(t(`Alerta não atualizado: ${errText(e)}`, `Alert not updated: ${errText(e)}`));
      loadAlerts();
    }
  }

  async function deleteAlert(d: Drawing) {
    if (!d.ruleId) return;
    try {
      await alertWrite(() => post("/api/salt/rules", { op: "delete", id: d.ruleId }));
      toast(t(`Alerta SALT #${d.ruleId} apagado`, `SALT alert #${d.ruleId} deleted`));
    } catch (e) {
      toast(t(`Alerta não apagado: ${errText(e)}`, `Alert not deleted: ${errText(e)}`));
      loadAlerts();
    }
  }

  /** Redraw the alert lines from SALT: this ticker's enabled above/below rules (fired today → grey). */
  async function loadAlerts() {
    if (!alertsOn || !host.isConnected || alertOps > 0) return;
    const gen = alertGen;
    let d: any;
    try { d = await api("/api/salt?days=1&limit=1"); } catch { return; }  // SALT unavailable: no alert lines, drawings unaffected
    if (drag || !host.isConnected || alertOps > 0 || gen !== alertGen) return;
    const today = d.today ?? todayBrt();
    const ts = T(), anchor = ts.length ? ts[ts.length - 1] : 0;
    const lines: Drawing[] = [];
    for (const r of d.rules ?? []) {
      if (!r.enabled || (r.kind !== "above" && r.kind !== "below") || String(r.ticker ?? "").toUpperCase() !== TK) continue;
      if (typeof r.value !== "number" || !Number.isFinite(r.value)) continue;
      const line: Drawing = { id: "", type: "alert", p: [{ t: anchor, v: r.value }], color: accent() };
      applyRule(line, r, today);
      lines.push(line);
    }
    // Lines still being created (no rule id yet) stay; the rest is replaced by what SALT has now.
    items = [...items.filter((x) => x.type !== "alert" || !x.ruleId), ...lines];
    if (selected && !items.some((x) => x.id === selected)) selected = null;
    render();
  }

  // ---------------------------------------------------------------- edits
  const snapshot = () => JSON.stringify(items.filter((d) => d.type !== "alert"));
  /** The chart's undo keeps the drawings as they were before each change. */
  const before = () => opts.onEdit?.(snapshot());
  let dragBefore: string | null = null;
  function fresh(d: Omit<Drawing, "id" | "color">): Drawing {
    const defs = chartDefaults();
    const colors = [draw.color, "#ffac26", "#44aaff", "#7bdf71", "#da67ff"];
    const color = defs.rotateTrend && d.type === "trend" ? colors[items.filter((x) => x.type === "trend").length % colors.length] : draw.color;
    return { ...d, id: Math.random().toString(36).slice(2, 10), color, ...(defs.drawWidth !== 1 ? { w: defs.drawWidth } : {}),
      ...(defs.drawDash ? { dash: defs.drawDash } : {}), ...(d.type === "regress" ? { sd: defs.regN } : {}), ...(d.type === "hline" && !defs.extHline ? { ext: false } : {}) };
  }
  function clearAll() {
    before();
    // Locked drawings stay (unlock them to clear them too).
    const kept = items.filter((d) => d.type !== "alert" && d.locked).length;
    items = items.filter((d) => d.type === "alert" || d.locked);
    selected = null;
    save();
    render();
    if (kept) toast(t(`${kept} desenho(s) travado(s) ficaram`, `${kept} locked drawing(s) kept`));
  }

  /** The annotations as bullets: what a reader of the slide needs, in the order they were drawn. */
  function annotationsText(): string[] {
    const sg = (x: number | null) => (x === null ? "" : `${x > 0 ? "+" : ""}${num(x, 2)}%`);
    const out: string[] = [];
    for (const d of items) {
      const [a, b] = d.p;
      if (!a) continue;
      if (d.type === "text" && d.text) out.push(t(`Nota: "${d.text}" (${px(a.v)}, ${when(a.t)})`, `Note: "${d.text}" (${px(a.v)}, ${when(a.t)})`));
      else if (d.type === "callout" && d.text) out.push(t(`Destaque: "${d.text}" em ${px(a.v)} (${when(a.t)})`, `Callout: "${d.text}" at ${px(a.v)} (${when(a.t)})`));
      else if (d.type === "hline") out.push(t(`Nível horizontal: ${px(a.v)}`, `Horizontal level: ${px(a.v)}`));
      else if (d.type === "alert" && d.ruleId) out.push(t(`Alerta SALT: ${d.kind === "above" ? "acima de" : "abaixo de"} ${px(a.v)}${d.fired ? " (disparou hoje)" : ""}`,
        `SALT alert: ${d.kind === "above" ? "above" : "below"} ${px(a.v)}${d.fired ? " (fired today)" : ""}`));
      else if ((d.type === "trend" || d.type === "ray" || d.type === "arrow") && b) {
        const m = measure(a.t, a.v, b.t, b.v);
        const name = d.type === "trend" ? t("Linha de tendência", "Trendline") : d.type === "ray" ? t("Raio", "Ray") : t("Seta", "Arrow");
        out.push(`${name}: ${px(a.v)} (${when(a.t)}) → ${px(b.v)} (${when(b.t)})${m.pct === null ? "" : ` · ${sg(m.pct)}`}${m.days >= 1 ? ` · ${num(m.days, 0)} d` : ""}`);
      } else if (d.type === "fib" && b) {
        const lv = [0.382, 0.5, 0.618].map((L) => `${(L * 100).toFixed(1)}% ${px(a.v + (b.v - a.v) * (1 - L))}`).join(" · ");
        out.push(t(`Retração de Fibonacci ${px(a.v)} → ${px(b.v)}: ${lv}`, `Fibonacci retracement ${px(a.v)} → ${px(b.v)}: ${lv}`));
      }
    }
    return out;
  }

  // ---------------------------------------------------------------- persistence
  let dirty = false;
  // Nothing is posted before the saved set has loaded: a POST would replace it on the worker with only the new edits.
  let loaded = false;
  const flush = () => {
    clearTimeout(saveTimer);
    if (!dirty || !loaded) return;
    dirty = false;
    const keep = items.filter((d) => d.type !== "alert").map((d) => ({ ...d, locked: Boolean(d.locked), fontSize: d.fontSize ?? "M" }));   // alert lines live in SALT
    writeMeta(keep);
    post(url, { scope, items: keep }).catch((e) => toast(t(`Desenhos não salvos: ${e.message}`, `Drawings not saved: ${e.message}`)));
  };
  function save() {
    dirty = true;
    clearTimeout(saveTimer);
    saveTimer = window.setTimeout(flush, 400);
  }
  // Font size and lock fill in only when older server records lack them; persisted worker values take precedence.
  const metaScope = `${TK}|${scope}`;
  function writeMeta(list: Drawing[]) {
    const all = load<Meta>(META_KEY, {});
    const mine = Object.fromEntries(list.flatMap((d) => (d.fontSize || d.locked ? [[d.id, { ...(d.fontSize ? { fs: d.fontSize } : {}), ...(d.locked ? { lk: true } : {}) }]] : [])));
    if (Object.keys(mine).length) all[metaScope] = mine; else delete all[metaScope];
    saveLocal(META_KEY, all);
  }
  const withMeta = (list: Drawing[]): Drawing[] => {
    const mine = load<Meta>(META_KEY, {})[metaScope] ?? {};
    return list.map((d) => {
      const m = mine[d.id];
      if (!m) return d;
      const fontSize = d.fontSize ?? (m.fs === "S" || m.fs === "M" || m.fs === "L" ? m.fs : undefined);
      const locked = d.locked !== undefined ? d.locked : m.lk ? true : undefined;
      return { ...d, ...(fontSize ? { fontSize } : {}), ...(locked !== undefined ? { locked } : {}) };
    });
  };
  api(`${url}?scope=${encodeURIComponent(scope)}`).then((d) => {
    const saved: Drawing[] = withMeta((d.items ?? []).filter((x: Drawing) => x.type !== "alert"));
    // Merge: drawings made while the GET was out (and the alert lines) stay, after the saved ones.
    items = [...saved, ...items.filter((x) => x.type === "alert" || !saved.some((s) => s.id === x.id))];
    loaded = true;
    if (dirty) save();
    render();
  }).catch(() => {
    loaded = true;   // a failed load must not block saving forever
    if (dirty) save();
  });
  loadAlerts();
  // Pick up triggers (grey) and rules edited in SALT; the worker evaluates every 60 s.
  const stopAlerts = alertsOn ? v.every(60_000, loadAlerts) : undefined;

  // ---------------------------------------------------------------- lifecycle
  const onRange = () => render();
  chart.timeScale().subscribeVisibleLogicalRangeChange(onRange);
  chart.timeScale().subscribeSizeChange(onRange);
  // A height-only resize (the replay bar opening or closing under the chart) moves the price scale without a time
  // scale event: re-project on the box's own size.
  const ro = new ResizeObserver(() => requestAnimationFrame(render));
  ro.observe(box);
  v.onDispose(() => {
    ro.disconnect();
    stopAlerts?.();

    chart.timeScale().unsubscribeVisibleLogicalRangeChange(onRange);
    chart.timeScale().unsubscribeSizeChange(onRange);
    chart.unsubscribeClick(onChartClick);
    window.removeEventListener("mousemove", onMove);
    window.removeEventListener("mouseup", onUp);
    document.removeEventListener("keydown", onKey);
    document.removeEventListener("mousedown", onDocDown);
    flush();  // never lose an edit made just before the panel changes
  });
  paintBar();
  setTimeout(render, 0);
  return {
    refresh: render,
    setEnabled(on: boolean) {
      if (on === enabled) return;
      enabled = on;
      tool = "select"; pending = null; hover = null; selected = null;
      paintBar();
      render();
    },
    reset() { if (tool !== "select" || pending) setTool("select"); },
    snapshot,
    valuesAt(seconds) {
      if (!enabled || hideAll) return [];
      return items.flatMap((d) => {
        const [a, b] = d.p;
        if (!a) return [];
        let value = a.v;
        if (!HORIZ.has(d.type)) {
          if (!b || b.t === a.t || !["trend", "ray", "arrow", "measure"].includes(d.type)) {
            if (a.t !== seconds) return [];
          } else {
            const fraction = (seconds - a.t) / (b.t - a.t);
            if (fraction < 0 || fraction > 1 && d.type !== "ray") return [];
            value += fraction * (b.v - a.v);
          }
        }
        return [(d.text || d.type) + "  " + px(value)];
      });
    },
    restore(text: string) {
      items = [...(JSON.parse(text) as Drawing[]), ...items.filter((x) => x.type === "alert")];
      selected = null;
      save();
      render();
    },
    addLine(price: number) {
      before();
      const ts = T();
      const nd = fresh({ type: "hline", p: [{ t: ts[ts.length - 1] ?? 0, v: price }] });
      items.push(nd);
      selected = nd.id;
      save();
      render();
    },
    addAlert(price: number) { const ts = T(); if (alertsOn) void createAlert({ t: ts[ts.length - 1] ?? 0, v: price }); },
    clear: clearAll,
    annotationsText,
  };
}
