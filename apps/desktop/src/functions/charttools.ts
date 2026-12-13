// Chart controls shared by daily and intraday CHART, in the terminal's GP layout (charts.ts chartBar builds the head):
//   - the date range of the field line and the ⚙ (defaults, price scale, drawing bar, legend, link, import: everything the
//     terminal keeps off the chart);
//   - the small Track · Annotate · News · Zoom strip over the plot, and the legend box at the top left (last, high with date,
//     average, low with date over what is on screen; the crosshair readout under it while Track is on);
//   - the plot's right-click menu, a line from a click on the price axis, the histogram of returns, the table view.
// What a panel has switched on (Track, News, Key Events, the drawing bar, the folded legend, the scale) lasts for the
// session, per panel; a new chart starts from the chart defaults. Drawing tools live in the left sidebar (drawings.ts).
import { PriceScaleMode, type IChartApi, type ISeriesApi, type Time } from "lightweight-charts";
import { cssVar } from "../design/theme";
import { date, num, t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { load, save, settings } from "../state";
import type { View } from "../types";
import { downloadCsv, el, toast } from "../ui";
import { returnBins } from "./chart-core";
import { chartDefaults, type ChartDefaults } from "./chartdefaults";
import type { ChartEvent } from "./chartevents";

/** Read series colors when the caller builds the chart. */
export const MOUNTAIN = {
  get topColor() { return cssVar("--chart-area-top", "rgba(8, 60, 114, 0.5)"); },
  get bottomColor() { return cssVar("--chart-area-bottom", "rgba(8, 60, 114, 0.5)"); },
};

type Pt = { time: Time; value: number };
const timeKey = (x: Time) => typeof x === "object" ? `${x.year}-${String(x.month).padStart(2, "0")}-${String(x.day).padStart(2, "0")}` : x;
export interface PanelPrefs { track: boolean; events: boolean; news: boolean; side: boolean; fold: boolean; scale: "N" | "PCT" | "LOG" }
const panels = new Map<number, PanelPrefs>();
/** What this panel has switched on; the first chart of a panel takes it from the defaults (and from a saved graph's tails). */
export function panelPrefs(v: View): PanelPrefs {
  let p = panels.get(v.panelId);
  if (!p) {
    const d = chartDefaults();
    p = { track: d.track, events: d.events, news: d.news, side: d.drawings, fold: d.foldLegend, scale: d.scale as PanelPrefs["scale"] };
    panels.set(v.panelId, p);
  }
  if (v.ctx.tails.includes("EVENTS")) p.events = true;
  return p;
}

/** Any CSS colour as "#rrggbb" (what a colour field takes). */
export function toHex(c: string): string {
  const ctx = document.createElement("canvas").getContext("2d");
  if (!ctx || !c) return cssHex(0, 0, 0);
  ctx.fillStyle = c;
  const out = String(ctx.fillStyle);
  if (out.startsWith("#")) return out;
  const [r, g, b] = (out.match(/[\d.]+/g) ?? []).map(Number);
  return cssHex(r || 0, g || 0, b || 0);
}
const cssHex = (r: number, g: number, b: number) => `#${[r, g, b].map((x) => Math.round(x).toString(16).padStart(2, "0")).join("")}`;

/** Slots of CHART's toolbar and bottom row that chartTools fills (charts.ts chartBar builds them). */
export interface BarSlots {
  /** After Indicators: the Events toggle. */
  events: HTMLElement;
  /** The compare field and the Chart Content button. */
  cmp: HTMLElement;
  /** The ⚙ at the right end of the toolbar. */
  right: HTMLElement;
  /** Bottom row (charts without the terminal head): table, clock, %, log, auto. */
  foot: HTMLElement | null;
  params?: HTMLElement;
  table?: HTMLElement;
  /** The date range at the left of the field line. */
  dates?: HTMLElement;
}

export interface ToolOpts {
  v: View; chart: IChartApi; series: ISeriesApi<any>; wrap: HTMLElement; box: HTMLElement; legend: HTMLElement;
  /** Closes on the chart's own time axis (for stats, tracking and snapping news to bars). */
  points: () => Pt[];
  fmtTime: (t: Time) => string;
  /** Daily charts: the date range shown in the pickers and how to apply a new one. */
  range?: { from: string; to: string; apply: (from: string, to: string) => void };
  /** Value label of the last row in the legend box when the chart is not in price ("Índice (100)" when rebased). */
  valueLabel?: string;
  /** Where the pieces go; without it they are appended to the panel toolbar. */
  bar?: BarSlots;
  /** Everything plotted as a table (the Table key): one column per series. */
  table?: () => { header: string[]; rows: (string | number | null | undefined)[][] };
  /** Linked charts (chartlink.ts): the Link toggle goes in the right-hand icons, after Zoom. */
  link?: { button: HTMLElement };
  defaults: ChartDefaults;
  intraday?: "single" | "multi";
  annotationsAt?: (time: Time) => string[];
  onDefaults?: () => void;
  /** Events on a bar (the tracking readout lists them). */
  eventsAt?: (time: Time) => ChartEvent[];
  eventText?: (e: ChartEvent) => string;
  onNews?: (on: boolean) => void;
  /** The whole window again ("Fit all", double-click): what the chart opened on. */
  fit: () => void;
  /** Entries of the plot's right-click menu at a price; `addLine`: a click on the price axis. */
  plotMenu?: (price: number | null) => MenuItem[];
  addLine?: (price: number) => void;
  /** Closes on screen, for the histogram of returns. */
  closes?: () => { time: Time; value: number }[];
}

export type IconName = "track" | "annotate" | "news" | "zoom" | "cog" | "content" | "calendar" | "studies" | "replay" | "mtf" | "paper"
  | "line" | "mountain" | "candle" | "bars" | "ha" | "hist" | "table" | "pencil" | "events" | "chev" | "fold" | "unfold" | "more" | "undo" | "redo";
const PATHS: Record<IconName, string> = {
  track: "M7 1.5h2V7h5.5v2H9v5.5H7V9H1.5V7H7z",
  annotate: "M3 13L13 3M3 13h4",
  news: "M2 2h12v12H2zM4 4.5V6h8V4.5zM4 7.5V9h8V7.5zM4 10.5V12h5v-1.5z",
  zoom: "M7 2.5a4.5 4.5 0 1 0 0 9 4.5 4.5 0 0 0 0-9zM10.3 10.3l3.7 3.7M5 7h4M7 5v4",
  cog: "M6.8 0h2.4l.35 2.1 1.5.6 1.75-1.25 1.7 1.7-1.25 1.75.6 1.5 2.1.35v2.4l-2.1.35-.6 1.5 1.25 1.75-1.7 1.7-1.75-1.25-1.5.6L9.2 16H6.8l-.35-2.1-1.5-.6-1.75 1.25-1.7-1.7 1.25-1.75-.6-1.5L0 9.25v-2.4l2.1-.35.6-1.5L1.45 3.15l1.7-1.7L4.9 2.7l1.55-.6zM8 5.2a2.8 2.8 0 1 0 0 5.6 2.8 2.8 0 1 0 0-5.6z",
  content: "M3.5 4l4 4-4 4M8.5 4l4 4-4 4",
  calendar: "M2.5 3.5h11v10h-11zM2.5 6.5h11M5.5 2v3M10.5 2v3M5 9h1.5M9.5 9H11M5 11.5h1.5",
  studies: "M5.5 13.5c1.5 0 1.8-1.2 2-3l.6-5.5c.2-1.6.6-2.5 2.1-2.5M5 6.5h5M10 10.5l3.5 3.5M13.5 10.5L10 14",
  replay: "M3 3v10M6 3.5l7 4.5-7 4.5z",
  mtf: "M1.5 3.5h3.5v9h-3.5zM6.25 3.5h3.5v9h-3.5zM11 3.5h3.5v9h-3.5z",
  paper: "M8 1.5v13M11 4H6.5a2 2 0 0 0 0 4h3a2 2 0 0 1 0 4H5",
  line: "M1.2 2v12h14.4M3.4 10.2l4.5-4.5 3.4 3.4 4.3-4.3",
  mountain: "M1.5 13.5V11l4-5 3 3 6-6v10.5zM1.5 13.5h13",
  candle: "M4.5 1.5v3M4.5 11.5v3M3 4.5h3v7H3zM11.5 2.5v2.5M11.5 10v3.5M10 5h3v5h-3z",
  bars: "M4 .5v15M12 .5v15M.6 4H4M4 11.4h3.4M12 5h3.4M8.6 12.8H12",
  hist: "M1 8h14M3 8V3M6 8V5M9 8v4M12 8v6",
  ha: "M4.5 2.5v11M3 5h3v6H3zM11.5 2.5v11M10 4h3v5h-3zM7 8h2",
  table: "M2 2.5h12v11H2zM2 6h12M2 9.5h12M6 6v7.5",
  pencil: "M12.2.3l3 3-8.4 8.6-3.2-2.9zM2.7 10.2l3.2 2.9L.4 15.6z",
  events: "M8 2.5a5.5 5.5 0 1 0 0 11 5.5 5.5 0 0 0 0-11z",
  chev: "M4.5 6.5L8 10l3.5-3.5",
  fold: "M3.5 8h9",
  unfold: "M3.5 8h9M8 3.5v9",
  undo: "M6 3L2.5 6.5 6 10M3 6.5h6.5a3.5 3.5 0 0 1 0 7H7",
  redo: "M10 3l3.5 3.5L10 10M13 6.5H6.5a3.5 3.5 0 0 0 0 7H9",
  more: "M3 8a1 1 0 1 0 2 0 1 1 0 1 0-2 0M7 8a1 1 0 1 0 2 0 1 1 0 1 0-2 0M11 8a1 1 0 1 0 2 0 1 1 0 1 0-2 0",
};

/** "12/14/23" (en) / "14/12/23" (pt) for a daily bar, as in the terminal's legend; an intraday one as the chart writes it. */
const shortDay = (x: Time, fmt: (x: Time) => string) => {
  const [y, m, d] = typeof x === "number" ? [] : String(timeKey(x)).slice(0, 10).split("-");
  return y && m && d ? t(`${d}/${m}/${y.slice(2)}`, `${m}/${d}/${y.slice(2)}`) : fmt(x);
};

/** The marks the terminal draws filled. */
const SOLID = new Set<IconName>(["track", "news", "cog", "pencil"]);

/** 15-px icon in the text colour. */
export function icon(name: IconName): SVGSVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("width", "15");
  svg.setAttribute("height", "15");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", PATHS[name]);
  const solid = SOLID.has(name);
  path.setAttribute("fill", solid ? "currentColor" : "none");
  path.setAttribute("fill-rule", "evenodd");
  path.setAttribute("stroke", solid ? "none" : "currentColor");
  path.setAttribute("stroke-width", "1.4");
  path.setAttribute("stroke-linecap", "round");
  path.setAttribute("stroke-linejoin", "round");
  svg.append(path);
  return svg;
}

/** Labelled toolbar button ("Indicadores (3)", "Replay", "MTF", "Paper"): icon + text, blue when on. */
export function toolBtn(o: { icon?: IconName; label: string; title: string; on?: boolean; badge?: string }): HTMLButtonElement {
  return el("button", { class: `ct-content ct-btn ${o.on ? "on" : ""}`, title: o.title, "aria-label": o.title },
    o.icon ? icon(o.icon) : null, el("span", {}, o.label), o.badge ? el("span", { class: "ct-badge" }, o.badge) : null);
}

/** A window of CHART (grey frame, title bar, content, buttons). Digits typed outside a field and Enter press the button or
 *  section with that number ("2) Restore Defaults"), as "<n> <GO>" does on a screen. */
export function chartDialog(v: View, title: string, content: HTMLElement, actions: HTMLElement[] = [], onClose?: () => void, closeLabel = t("Fechar", "Close")) {
  closePopover();
  let typed = "";
  const dialog: HTMLDialogElement = el("dialog", { class: "gp-dialog bb-modal", "aria-label": title, onkeydown: (e: KeyboardEvent) => {
    if (e.key !== "Escape") e.stopPropagation();
    const f = e.target as HTMLElement;
    if (f.closest("input:not([type=checkbox]):not([type=radio]), select, textarea")) return;
    if (/^\d$/.test(e.key)) typed = (typed + e.key).slice(-2);
    else if (e.key === "Enter" && typed) {
      const hit = dialog.querySelector<HTMLElement>(`[data-n="${Number(typed)}"]`);
      typed = "";
      if (hit) { e.preventDefault(); hit.click(); }
    } else if (e.key !== "Enter") typed = "";
  } });
  const close = () => { if (dialog.open) dialog.close(); dialog.remove(); };
  dialog.append(el("header", { class: "bb-modal-bar" }, el("span", {}, title)), content,
    el("footer", { class: "bb-modal-foot" }, ...actions, el("button", { type: "button", onclick: close }, closeLabel)));
  document.body.append(dialog);
  dialog.addEventListener("close", () => { v.signal.removeEventListener("abort", close); dialog.remove(); onClose?.(); }, { once: true });
  v.signal.addEventListener("abort", close, { once: true });
  dialog.showModal();
  return close;
}

let openPop: { body: HTMLElement; close: () => void } | null = null;
/** Close the open toolbar popover (before a re-render takes its button away). */
export const closePopover = () => openPop?.close();
/** Small panel under a toolbar button (above it when the button sits low, as in the bottom row); a second click,
 *  Escape or a click outside closes it. */
export function popover(anchor: HTMLElement, body: HTMLElement) {
  const wasOpen = openPop?.body === body;
  openPop?.close();
  if (wasOpen) return;
  const r = anchor.getBoundingClientRect();
  const box = el("div", { class: "ct-pop" }, body);
  document.body.append(box);
  const left = Math.max(4, Math.min(r.left, window.innerWidth - box.offsetWidth - 4));
  const below = r.bottom + 3 + box.offsetHeight <= window.innerHeight - 4 || r.top < box.offsetHeight + 8;
  Object.assign(box.style, { top: `${below ? r.bottom + 3 : r.top - box.offsetHeight - 3}px`, left: `${left}px` });
  anchor.classList.add("open");
  const outside = (e: MouseEvent) => { if (!box.contains(e.target as Node) && !anchor.contains(e.target as Node)) close(); };
  const esc = (e: KeyboardEvent) => { if (e.key === "Escape") close(); };
  const close = () => {
    box.remove();
    anchor.classList.remove("open");
    document.removeEventListener("mousedown", outside, true);
    document.removeEventListener("keydown", esc, true);
    if (openPop?.body === body) openPop = null;
  };
  document.addEventListener("mousedown", outside, true);
  document.addEventListener("keydown", esc, true);
  openPop = { body, close };
}

export function chartTools(o: ToolOpts) {
  const { v, chart, series, wrap, box, legend, defaults } = o;
  const prefs = panelPrefs(v);
  // Price scale: percent and log are exclusive modes; auto = autoscale (dragging the axis turns it off).
  const side = defaults.axisSide === "left" ? "left" : "right";
  const ps = () => chart.priceScale(side);
  const autoScaled = () => { try { return ps().options().autoScale !== false; } catch { return true; /* chart gone */ } };
  let paintScale = () => {};
  const applyScale = () => {
    ps().applyOptions({ mode: prefs.scale === "PCT" ? PriceScaleMode.Percentage : prefs.scale === "LOG" ? PriceScaleMode.Logarithmic : PriceScaleMode.Normal });
    paintScale();
  };
  const slots: BarSlots = o.bar ?? { events: v.tool, cmp: v.tool, right: v.tool, foot: null };

  // ---------------------------------------------------------------- legend box (top left)
  // [−] ■ NAME  last  ±chg%            (legend, painted by the chart)
  //     ┬ High on <date>      value
  //     ┄ Average             value
  //     ┴ Low on <date>       value
  //     cursor readout (Track)
  wrap.classList.add("has-sub");
  const graph = v.ctx.tails.find((x) => x.startsWith("GRAPH:"));
  const lp = document.body.classList.contains("lpwin");
  const pos = !o.intraday ? defaults.legendPos : o.intraday === "multi" ? defaults.multiPos : defaults.intraPos;
  const info = el("div", { class: `chart-info ${prefs.fold ? "fold" : ""}`, "data-pos": pos || "TL" });
  info.style.setProperty("--gp-legend-size", defaults.legendFont === "S" ? "9px" : defaults.legendFont === "L" ? "14px" : "10px");
  if (defaults.hideLegend) info.style.display = "none";
  info.classList.toggle("gp-auto", defaults.autoLegend && (!!graph || lp));
  info.classList.toggle("gp-decimals", defaults.alignDecimals);
  legend.replaceWith(info);
  const stats = el("div", { class: "chart-stats" });
  const cursor = el("div", { class: "chart-cursor" });
  const foldBtn = el("button", { class: "ct-fold", title: t("Recolher / mostrar máxima, média e mínima", "Collapse / show high, average and low"),
                                 "aria-label": t("Recolher legenda", "Collapse legend") }, icon(prefs.fold ? "unfold" : "fold"));
  foldBtn.addEventListener("click", () => {
    prefs.fold = !prefs.fold;
    info.classList.toggle("fold", prefs.fold);
    foldBtn.replaceChildren(icon(prefs.fold ? "unfold" : "fold"));
  });
  info.append(el("div", { class: "chart-head" }, foldBtn, legend), stats, cursor);

  // ---------------------------------------------------------------- toolbar pieces
  const btn = (name: IconName, title: string, on: () => boolean, click: () => void, label = title) => {
    const b = el("button", { class: `ct-icon ${on() ? "on" : ""}`, title, "aria-label": title, "data-k": name, "data-label": label,
                             onclick: () => { click(); b.classList.toggle("on", on()); } }, icon(name));
    return b;
  };
  const dateIn = (value: string) => el("input", { type: "date", class: "field date-in", value }) as HTMLInputElement;
  let fromIn: HTMLInputElement | null = null, toIn: HTMLInputElement | null = null;
  if (o.range) {
    fromIn = dateIn(o.range.from);
    toIn = dateIn(o.range.to);
    fromIn.setAttribute("aria-label", t("Data inicial", "Start date"));
    toIn.setAttribute("aria-label", t("Data final", "End date"));
    // The native date field fires "change" on every keystroke and arrow step (2001, 2002, …); redrawing then
    // resets the field mid-edit. Apply only a complete, settled date: on Enter, on leaving the field, or once
    // it has stopped changing for a moment (covers the calendar popup).
    const initial = `${o.range.from}|${o.range.to}`;
    let timer = 0;
    const ok = (d: string) => /^(19|20)\d{2}-\d{2}-\d{2}$/.test(d);
    const go = () => {
      clearTimeout(timer);
      const a = fromIn!.value, b = toIn!.value;
      const valid = ok(a) && ok(b) && a <= b;
      fromIn!.classList.toggle("bad", !valid);
      toIn!.classList.toggle("bad", !valid);
      if (valid && `${a}|${b}` !== initial) o.range!.apply(a, b);
    };
    const later = () => { clearTimeout(timer); timer = window.setTimeout(go, 1200); };
    for (const inp of [fromIn, toIn]) {
      inp.addEventListener("change", later);
      inp.addEventListener("keydown", (e) => { if (e.key === "Enter") go(); else later(); e.stopPropagation(); });
      inp.addEventListener("blur", go);
    }
    v.onDispose(() => clearTimeout(timer));
  }
  let zooming = false;
  const zoomBtn = btn("zoom", t("Zoom: arraste sobre o gráfico para ampliar um período; duplo clique volta ao período todo",
                                "Zoom: drag across the chart to zoom into a period; double-click shows the whole period"),
                      () => zooming, () => { zooming = !zooming; overlay.style.display = zooming ? "block" : "none"; }, "Zoom");
  const right: (HTMLElement | null)[] = [];
  // Calendar (daily charts): the custom date range, in a popover.
  if (o.range && slots.dates) {
    slots.dates.replaceChildren(fromIn!, " - ", toIn!);
  } else if (o.range) {
    const calBody = el("div", { class: "ct-pop-body" },
      el("div", { class: "ct-row" }, el("span", { class: "ct-lbl" }, t("Período", "Range")), fromIn, "–", toIn),
      el("div", { class: "ct-hint" }, t("Enter ou sair do campo aplica", "Enter or leaving the field applies")));
    const cal = el("button", { class: "ct-icon", title: t(`Período: ${o.range.from} – ${o.range.to}`, `Range: ${o.range.from} – ${o.range.to}`),
                               "aria-label": t("Período", "Date range"), "data-k": "cal", "data-label": t("Período", "Date range") }, icon("calendar"));
    cal.addEventListener("click", () => popover(cal, calBody));
    right.push(cal);
  }
  // ⚙: what the terminal keeps off the chart — defaults, price scale, drawing bar, legend, import.
  const cogItems = (): MenuItem[] => {
    return [
      ...(o.onDefaults ? [{ label: t("Padrões do gráfico…", "Chart defaults…"), run: o.onDefaults }] : []),
      { label: t("Período inteiro", "Fit all"), run: o.fit },
      ...scaleItems(true),
      ...(sideBtn ? [{ label: t("Barra de desenho", "Drawing bar"), checked: prefs.side, head: t("Mostrar", "Show"), sep: true, run: () => sideBtn.click() }] : []),
      { label: t("Máxima, média e mínima", "High, average and low"), checked: !prefs.fold, sep: !sideBtn, run: () => foldBtn.click() },
      { label: t("Marcar máxima e mínima no gráfico", "Mark high and low on the plot"), checked: v.ctx.tails.includes("HILO"),
        run: () => v.retail(v.ctx.tails.includes("HILO") ? v.ctx.tails.filter((x) => x !== "HILO") : [...v.ctx.tails, "HILO"]) },
      ...(o.link ? [{ label: t("Vincular ao grupo do painel", "Link to the panel's group"), checked: o.link.button.classList.contains("on"), run: () => o.link!.button.click() }] : []),
      { label: t("Importar COTAHIST…", "Import COTAHIST…"), sep: true, run: () => v.run("IMPORT") },
    ];
  };
  /** Linear / % / log and auto scale (⚙, and a right-click on the price axis). */
  const scaleItems = (head = false): MenuItem[] => {
    const scaled = (k: PanelPrefs["scale"], label: string, extra: Partial<MenuItem> = {}): MenuItem =>
      ({ ...extra, label, checked: prefs.scale === k, run: () => { prefs.scale = k; applyScale(); } });
    return [
      scaled("N", t("Escala normal", "Normal scale"), head ? { head: t("Eixo de preço", "Price axis"), sep: true } : {}),
      scaled("PCT", t("Percentual", "Percent")),
      scaled("LOG", t("Logarítmica", "Logarithmic")),
      { label: t("Escala automática", "Auto scale"), checked: autoScaled(), run: () => { ps().applyOptions({ autoScale: !autoScaled() }); paintScale(); } },
    ];
  };
  const cog = el("button", { class: "ct-icon gp-cog", type: "button", title: t("Configurações do gráfico", "Chart settings"), "aria-label": t("Configurações do gráfico", "Chart settings"),
                             "aria-haspopup": "menu", "data-k": "cog" }, icon("cog"));
  cog.addEventListener("click", () => openMenu(cog, cogItems(), { plain: true, alignRight: true, cls: "fa-menu" }));
  const newsBtn = o.onNews ? btn("news", t("Notícias: marcadores por dia; passe o mouse para as manchetes, clique para abrir", "News: markers by day; hover for the headlines, click to open"),
    () => prefs.news, () => { prefs.news = !prefs.news; o.onNews!(prefs.news); }, "News") : null;
  // Drawing bar on/off (only where the chart has one).
  const sideBtn = wrap.classList.contains("has-side")
    ? btn("pencil", t("Barra de desenho: mostrar / ocultar", "Drawing bar: show / hide"), () => prefs.side,
          () => { prefs.side = !prefs.side; wrap.classList.toggle("side-off", !prefs.side); }, t("Barra de desenho", "Drawing bar"))
    : null;
  wrap.classList.toggle("side-off", !!sideBtn && !prefs.side);
  const trackBtn = btn("track", t("Track: cruz e leitura do valor sob o cursor", "Track: crosshair and value readout under the cursor"),
    () => prefs.track, () => { prefs.track = !prefs.track; applyTrack(); }, "Track");
  if (slots.params && !defaults.plotTools) right.push(cog);
  else if (slots.params) {
    const float = el("div", { class: "gp-plot-tools", role: "toolbar", "aria-label": t("Ferramentas do gráfico", "Plot tools") },
      defaults.showTrack ? trackBtn : null, sideBtn, defaults.showNews ? newsBtn : null, defaults.showZoom ? zoomBtn : null);
    float.style.setProperty("--gp-tool-size", defaults.toolbarFont === "S" ? "8px" : defaults.toolbarFont === "L" ? "12px" : "9px");
    float.classList.toggle("gp-auto", lp ? defaults.autoToolbarLP : defaults.autoToolbar);
    for (const [control, label] of [[trackBtn, "Track"], [sideBtn, "Annotate"], [newsBtn, "News"], [zoomBtn, "Zoom"]] as const) {
      control?.append(el("span", {}, label));
    }
    wrap.append(float);
    right.push(cog);
  } else right.push(trackBtn, zoomBtn, o.link?.button ?? null, sideBtn, cog);
  if (o.bar) {
    slots.right.replaceChildren(...right.filter((x): x is HTMLElement => !!x));
  } else v.tool.append(el("span", { class: "ct-spacer" }), el("span", { class: "ct-right" }, ...right));
  v.onDispose(closePopover);

  // ---------------------------------------------------------------- stats over the visible range (legend box)
  const paintStats = () => {
    const pts = o.points();
    const vr = chart.timeScale().getVisibleRange();
    const vis = vr ? pts.filter((p) => timeKey(p.time) >= timeKey(vr.from) && timeKey(p.time) <= timeKey(vr.to)) : pts;
    paintHist(vis);
    if (!vis.length) return stats.replaceChildren();
    let hi = vis[0], lo = vis[0], sum = 0;
    for (const p of vis) {
      if (p.value > hi.value) hi = p;
      if (p.value < lo.value) lo = p;
      sum += p.value;
    }
    const when = (x: Time) => (defaults.showDate ? ` ${t("em", "on")} ${shortDay(x, o.fmtTime)}` : "");
    const first = vis[0].value, last = vis[vis.length - 1].value, chg = first ? (last / first - 1) * 100 : null;
    const row = (g: string, k: string, val: string) => el("div", { "data-g": g }, el("span", { class: "g" }, g), el("span", { class: "k" }, k), el("span", { class: "n" }, val));
    stats.replaceChildren(...[
      // The legend line carries the last price; the last visible value gets its own row when the chart is not in price.
      o.valueLabel ? row("·", o.valueLabel, num(vis[vis.length - 1].value)) : null,
      ...(defaults.showStats ? [row("┬", `${t("Máx.", "High")}${when(hi.time)}`, num(hi.value)),
        row("┄", t("Média", "Average"), num(sum / vis.length, defaults.alignDecimals ? 2 : 3)),
        row("┴", `${t("Mín.", "Low")}${when(lo.time)}`, num(lo.value))] : []),
      defaults.showChange && chg !== null ? row("Δ", t("Variação", "Change"), `${chg > 0 ? "+" : ""}${num(chg, 2)}%`) : null,
    ].filter((x): x is HTMLDivElement => !!x));
  };
  // ---- histogram of the returns on screen (chart defaults → Distribution)
  const histBox = defaults.retHist ? el("div", { class: "chart-hist", "aria-label": t("Distribuição dos retornos", "Distribution of returns") }) : null;
  if (histBox) wrap.append(histBox);
  function paintHist(vis: Pt[]) {
    if (!histBox) return;
    const h = returnBins(vis.map((p) => p.value), defaults.retBins);
    if (!h) return histBox.replaceChildren();
    const W = 150, H = 62, top = Math.max(...h.bins.map((b) => b.n));
    const bw = W / h.bins.length;
    const bars = h.bins.map((b, i) => `<rect class="${(b.lo + b.hi) / 2 >= 0 ? "up" : "dn"}" x="${(i * bw).toFixed(1)}" y="${(H - (b.n / top) * H).toFixed(1)}" width="${Math.max(1, bw - 1).toFixed(1)}" height="${((b.n / top) * H).toFixed(1)}"/>`).join("");
    const span = el("span", {}, t(`Retornos (${h.count}): μ ${num(h.mean, 2)}% · σ ${num(h.sd, 2)}%`, `Returns (${h.count}): μ ${num(h.mean, 2)}% · σ ${num(h.sd, 2)}%`));
    const svg = el("div");
    svg.innerHTML = `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}">${bars}</svg>`;
    histBox.replaceChildren(span, svg, el("span", { class: "r" }, el("i", {}, `${num(h.bins[0].lo, 1)}%`), el("i", {}, `${num(h.bins[h.bins.length - 1].hi, 1)}%`)));
  }
  chart.timeScale().subscribeVisibleTimeRangeChange(paintStats);
  v.onDispose(() => chart.timeScale().unsubscribeVisibleTimeRangeChange(paintStats));

  // ---------------------------------------------------------------- Track
  const applyTrack = () => chart.applyOptions({ crosshair: { mode: prefs.track ? defaults.magnet || defaults.crosshair === "magnet" ? 1 : 0 : 2 } });
  const onMove = (p: any) => {
    if (!prefs.track || !defaults.tooltips || p.time === undefined) return cursor.replaceChildren();
    const pt = o.points().find((x) => timeKey(x.time) === timeKey(p.time));
    const evs = defaults.trackEvents ? o.eventsAt?.(p.time) ?? [] : [];
    const annotations = defaults.annotationValues ? o.annotationsAt?.(p.time) ?? [] : [];
    cursor.replaceChildren(
      el("div", {}, el("span", { class: "k" }, o.fmtTime(typeof p.time === "object" ? timeKey(p.time) as Time : p.time)), el("span", { class: "n" }, pt ? num(pt.value) : "—")),
      ...annotations.slice(0, 5).map((text) => el("div", {}, text)),
      ...evs.slice(0, 3).map((e) => el("div", { class: "doc" }, `▤ ${o.eventText?.(e) ?? ""}`)));
  };
  chart.subscribeCrosshairMove(onMove);
  v.onDispose(() => chart.unsubscribeCrosshairMove(onMove));

  // ---------------------------------------------------------------- Zoom (drag a box over a period)
  box.style.position = "relative";
  const overlay = el("div", { class: "zoom-layer" });
  const rect = el("div", { class: "zoom-rect" });
  overlay.append(rect);
  box.append(overlay);
  let x0: number | null = null;
  overlay.addEventListener("mousedown", (e) => { x0 = e.offsetX; Object.assign(rect.style, { left: `${x0}px`, width: "0px", display: "block" }); });
  overlay.addEventListener("mousemove", (e) => {
    if (x0 === null) return;
    Object.assign(rect.style, { left: `${Math.min(x0, e.offsetX)}px`, width: `${Math.abs(e.offsetX - x0)}px` });
  });
  overlay.addEventListener("mouseup", (e) => {
    if (x0 === null) return;
    const a = chart.timeScale().coordinateToLogical(Math.min(x0, e.offsetX));
    const b = chart.timeScale().coordinateToLogical(Math.max(x0, e.offsetX));
    x0 = null;
    rect.style.display = "none";
    if (a !== null && b !== null && b - a >= 2) chart.timeScale().setVisibleLogicalRange({ from: a, to: b });
    zooming = false;
    overlay.style.display = "none";
    zoomBtn.classList.remove("on");
  });
  // Double-click: the plot goes back to the whole window (the price axis keeps the library's own: auto scale).
  const overPlot = (e: MouseEvent) => {
    const r = box.getBoundingClientRect();
    let left = 0;
    try { left = chart.priceScale("left").width(); } catch { /* no left axis */ }
    const x = e.clientX - r.left - left;
    return x >= 0 && x <= chart.timeScale().width();
  };
  box.addEventListener("dblclick", (e) => { if (overPlot(e)) setTimeout(o.fit); });

  // ---------------------------------------------------------------- right-click, and a click on the price axis
  const at = el("span", { style: { position: "fixed", width: "0", height: "0", pointerEvents: "none" } });
  document.body.append(at);
  v.onDispose(() => at.remove());
  const priceAt = (e: MouseEvent): number | null => {
    const r = box.getBoundingClientRect();
    const y = e.clientY - r.top;
    if (y < 0 || y > chart.paneSize(0).height) return null;
    const x = series.coordinateToPrice(y);
    return x === null ? null : Number(x);
  };
  box.addEventListener("contextmenu", (e) => {
    e.preventDefault();
    Object.assign(at.style, { left: `${e.clientX}px`, top: `${e.clientY}px` });
    openMenu(at, overPlot(e) ? o.plotMenu?.(priceAt(e)) ?? cogItems() : scaleItems(), { plain: true, cls: "fa-menu" });
  });
  let down: { x: number; y: number } | null = null;
  box.addEventListener("pointerdown", (e) => { down = { x: e.clientX, y: e.clientY }; });
  box.addEventListener("click", (e) => {
    const still = down && Math.hypot(e.clientX - down.x, e.clientY - down.y) < 3;
    if (!defaults.axisLine || !o.addLine || !still || overPlot(e)) return;
    const price = priceAt(e);
    if (price !== null) o.addLine(price);
  });

  // ---------------------------------------------------------------- bottom row: table, clock, % / log / auto
  let paintTable = () => {};
  let toggleTable = () => {};
  if (slots.foot) {
    const foot = slots.foot;
    // Table view: the bars shown as rows (newest first) over the plot, until toggled off.
    let tableOn = false;
    const tableKey = graph && defaults.persistTable ? "pbb.chart.table." + graph : "";
    let sortCol = 0, asc = false;
    const tbl = el("div", { class: "ct-table", hidden: true });
    (wrap.parentElement ?? wrap).append(tbl);
    paintTable = () => {
      if (!tableOn || !o.table) return;
      const { header, rows } = o.table();
      const cmp = (a: unknown, b: unknown) => (a == null ? 1 : b == null ? -1 : typeof a === "number" && typeof b === "number" ? a - b : String(a).localeCompare(String(b)));
      const sorted = [...rows].sort((a, b) => (asc ? 1 : -1) * cmp(a[sortCol], b[sortCol]));
      const text = (x: unknown) => (x == null ? "" : typeof x === "number" ? num(x, Number.isInteger(x) && Math.abs(x) >= 1000 ? 0 : 2) : String(x));
      const csv = () => ({ name: `${(v.ctx.security ?? v.ctx.tails[0] ?? "chart").replace(/[^\w.-]/g, "_")}_table`, header, rows: sorted });
      tbl.replaceChildren(
        el("div", { class: "ct-table-bar" }, el("span", {}, t(`${rows.length} linhas`, `${rows.length} rows`)),
          el("button", { type: "button", class: "gp-mini", onclick: () => void navigator.clipboard?.writeText([header, ...sorted].map((r) => r.map((x) => (x == null ? "" : String(x))).join("\t")).join("\n"))
            .then(() => toast(t("Tabela copiada", "Table copied")), () => toast(t("Não foi possível copiar", "Could not copy"))) }, t("Copiar", "Copy")),
          el("button", { type: "button", class: "gp-mini", onclick: () => downloadCsv(csv()) }, "CSV"),
          el("button", { type: "button", class: "gp-mini", onclick: () => toggleTable() }, t("Voltar ao gráfico", "Back to the chart"))),
        el("table", { class: "grid" },
          el("thead", {}, el("tr", {}, ...header.map((h, i) => el("th", { class: i ? "n" : "", "aria-sort": i === sortCol ? (asc ? "ascending" : "descending") : "none",
            onclick: () => { asc = i === sortCol ? !asc : i === 0 ? false : true; sortCol = i; paintTable(); } }, `${h}${i === sortCol ? (asc ? " ↑" : " ↓") : ""}`)))),
          el("tbody", {}, ...sorted.map((r) => el("tr", {}, ...r.map((x, i) => el("td", { class: i ? "n" : "" }, i || typeof x === "number" ? text(x) : /^\d{4}-\d{2}-\d{2}$/.test(String(x)) ? date(String(x)) : text(x))))))));
    };
    const tableBtn = el("button", { class: "ct-fbtn", title: t("Tabela: as barras do gráfico em linhas (de novo: volta ao gráfico)", "Table: the chart's bars as rows (again: back to the chart)") },
      icon("table"), el("span", {}, t("Tabela", "Table")));
    tableBtn.disabled = !o.table;
    toggleTable = () => {
      if (!o.table) return;
      tableOn = !tableOn;
      if (tableKey) save(tableKey, tableOn);
      tableBtn.classList.toggle("on", tableOn);
      tbl.hidden = !tableOn;
      paintTable();
    };
    if (tableKey && load(tableKey, false)) queueMicrotask(() => { if (!v.signal.aborted && !tableOn) toggleTable(); });
    if (defaults.pageTable) {
      const page = (e: KeyboardEvent) => {
        if (!v.body.closest(".panel.active") || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey ||
            (e.target as HTMLElement)?.closest("input,textarea,select,dialog,[contenteditable=true]")) return;
        if (e.key === "PageDown" && !tableOn || e.key === "PageUp" && tableOn) {
          e.preventDefault();
          e.stopImmediatePropagation();
          toggleTable();
        }
      };
      document.addEventListener("keydown", page, true);
      v.onDispose(() => document.removeEventListener("keydown", page, true));
    }
    tableBtn.addEventListener("click", toggleTable);
    slots.table?.replaceChildren(tableBtn);
    if (!slots.table) {
      // Clock in the settings' time zone.
      const clock = el("span", { class: "ct-clock", title: t(`Hora atual (${settings.tz})`, `Current time (${settings.tz})`) });
      const fmtClock = new Intl.DateTimeFormat(settings.lang === "en" ? "en-US" : "pt-BR",
        { timeZone: settings.tz, hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23", timeZoneName: "short" });
      const tick = () => { clock.textContent = fmtClock.format(new Date()); };
      tick();
      const tmr = window.setInterval(tick, 1000);
      v.onDispose(() => clearInterval(tmr));
      const pct = el("button", { class: "ct-fbtn", title: t("Escala em % desde a primeira barra visível", "Percent scale from the first visible bar") }, "%");
      const log = el("button", { class: "ct-fbtn", title: t("Escala logarítmica", "Logarithmic scale") }, "log");
      const auto = el("button", { class: "ct-fbtn", title: t("Escala automática (ajusta ao que está visível)", "Auto scale (fits what is visible)") }, "auto");
      paintScale = () => {
        pct.classList.toggle("on", prefs.scale === "PCT");
        log.classList.toggle("on", prefs.scale === "LOG");
        auto.classList.toggle("on", autoScaled());
      };
      pct.addEventListener("click", () => { prefs.scale = prefs.scale === "PCT" ? "N" : "PCT"; applyScale(); });
      log.addEventListener("click", () => { prefs.scale = prefs.scale === "LOG" ? "N" : "LOG"; applyScale(); });
      auto.addEventListener("click", () => { ps().applyOptions({ autoScale: !autoScaled() }); paintScale(); });
      const ce = chart.chartElement();
      ce.addEventListener("pointerup", () => paintScale());
      ce.addEventListener("dblclick", () => setTimeout(() => paintScale()));
      foot.append(el("span", { class: "ct-fsep" }), tableBtn, el("span", { class: "ct-spacer" }), clock, el("span", { class: "ct-fsep" }), pct, log, auto);
    }
  }
  applyScale();

  applyTrack();
  return {
    toggleTable,
    /** Re-run after the series data changes (intraday refresh, replay). */
    refresh() { paintStats(); paintTable(); },
  };
}

/** Keeps a row of the head on one line at any width: the classes of `steps` are added in order until it fits (charts2.css says
 *  what each drops). Re-run when the row changes size or content. */
export function fitRow(v: View, row: HTMLElement, steps: readonly string[]) {
  let frame = 0;
  const fit = () => {
    frame = 0;
    if (!row.clientWidth) return;
    row.classList.remove(...steps);
    for (const step of steps) {
      if (row.scrollWidth <= row.clientWidth + 1) return;
      row.classList.add(step);
    }
  };
  const later = () => { frame ||= requestAnimationFrame(fit); };
  const ro = new ResizeObserver(later);
  ro.observe(row);
  const mo = new MutationObserver(later);
  mo.observe(row, { childList: true, subtree: true });
  later();
  v.onDispose(() => { cancelAnimationFrame(frame); ro.disconnect(); mo.disconnect(); });
}
