// Chart controls shared by daily and intraday CHART (layout of the user's chart reference, images 17 / 18):
//   - top toolbar pieces: Events (filings on the price), the compare field + Chart Content popover, and the icon tools
//     at the right (calendar = date range, Track, Zoom, drawing bar toggle, cog = fit / import);
//   - the legend box at the top left (series name and last, then high with date, average, low with date over what is
//     on screen; the crosshair readout under it while Track is on);
//   - the bottom row after the period buttons: table view, clock, and the price scale modes %, log, auto.
// Drawing tools live in the left sidebar (drawings.ts). Colours come from design tokens only.
import { PriceScaleMode, createSeriesMarkers, type IChartApi, type ISeriesApi, type ISeriesMarkersPluginApi, type SeriesMarker, type Time } from "lightweight-charts";
import { cssVar } from "../design/theme";
import { num, t } from "../format";
import { load, save, settings } from "../state";
import type { View } from "../types";
import { el } from "../ui";
import { canView, openDoc, type DocItem } from "./docview";
import { lcAlpha } from "./studies";

/** Mountain (area) fill under the price line: a neutral wash of the line ink (--chart-line) fading to transparent. Getters, so every use reads the
 *  current theme's tokens (spread it into the series options: `...MOUNTAIN`). */
export const MOUNTAIN = {
  get topColor() { return lcAlpha(cssVar("--chart-line"), 0.24); },
  get bottomColor() { return lcAlpha(cssVar("--chart-line"), 0); },
};

type Pt = { time: Time; value: number };
interface Prefs { track: boolean; news: boolean; side: boolean; fold: boolean; scale: "N" | "PCT" | "LOG" }

/** Slots of CHART's toolbar and bottom row that chartTools fills (charts.ts chartBar builds them). */
export interface BarSlots {
  /** After Indicators: the Events toggle. */
  events: HTMLElement;
  /** The compare field and the Chart Content button. */
  cmp: HTMLElement;
  /** Icon tools at the right end of the toolbar (after Replay / MTF / Paper). */
  right: HTMLElement;
  /** Bottom row, after the period buttons: table, clock, %, log, auto. */
  foot: HTMLElement | null;
}

export interface ToolOpts {
  v: View; chart: IChartApi; series: ISeriesApi<any>; wrap: HTMLElement; box: HTMLElement; legend: HTMLElement;
  /** Closes on the chart's own time axis (for stats, tracking and snapping news to bars). */
  points: () => Pt[];
  fmtTime: (t: Time) => string;
  /** Daily charts: the date range shown in the pickers and how to apply a new one. */
  range?: { from: string; to: string; apply: (from: string, to: string) => void };
  /** Daily charts: filings to mark on the price line. */
  news?: () => Promise<DocItem[]>;
  /** Value label of the last row in the legend box when the chart is not in price ("Índice (100)" when rebased). */
  valueLabel?: string;
  /** "Chart Content" popover: adjustment and comparison (built by the chart); `active` labels the button; `field` is
   *  the toolbar's compare input. */
  content?: { body: HTMLElement; active?: string; field?: HTMLElement };
  /** Where the pieces go; without it they are appended to the panel toolbar. */
  bar?: BarSlots;
  /** The bars as a table (the table view of the bottom row). */
  table?: () => { header: string[]; rows: (string | number | null | undefined)[][] };
  /** Linked charts (chartlink.ts): the Link toggle goes in the right-hand icons, after Zoom. */
  link?: { button: HTMLElement };
}

export type IconName = "track" | "annotate" | "news" | "zoom" | "cog" | "content" | "calendar" | "studies" | "replay" | "mtf" | "paper"
  | "line" | "mountain" | "candle" | "bars" | "ha" | "table" | "pencil" | "events" | "chev" | "fold" | "unfold" | "more";
const PATHS: Record<IconName, string> = {
  track: "M8 1v4M8 11v4M1 8h4M11 8h4M8 6.5a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3",
  annotate: "M13.5 2.5c-3 0-6.5 2.5-8.5 6.5l-1.5 4.5 4.5-1.5c4-2 6.5-5.5 6.5-8.5zM3.5 13.5l4-4M9 4.5l2.5 2.5",
  news: "M2.5 3.5h9v9h-9zM11.5 6.5h2v5.5a.5.5 0 0 1-.5.5h-1.5M4.5 6h5M4.5 8.5h5M4.5 11h3",
  zoom: "M7 2.5a4.5 4.5 0 1 0 0 9 4.5 4.5 0 0 0 0-9zM10.3 10.3l3.7 3.7M5 7h4M7 5v4",
  cog: "M8 5.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5zM8 1.5v2M8 12.5v2M1.5 8h2M12.5 8h2M3.4 3.4l1.4 1.4M11.2 11.2l1.4 1.4M3.4 12.6l1.4-1.4M11.2 4.8l1.4-1.4",
  content: "M3.5 4l4 4-4 4M8.5 4l4 4-4 4",
  calendar: "M2.5 3.5h11v10h-11zM2.5 6.5h11M5.5 2v3M10.5 2v3M5 9h1.5M9.5 9H11M5 11.5h1.5",
  studies: "M5.5 13.5c1.5 0 1.8-1.2 2-3l.6-5.5c.2-1.6.6-2.5 2.1-2.5M5 6.5h5M10 10.5l3.5 3.5M13.5 10.5L10 14",
  replay: "M3 3v10M6 3.5l7 4.5-7 4.5z",
  mtf: "M1.5 3.5h3.5v9h-3.5zM6.25 3.5h3.5v9h-3.5zM11 3.5h3.5v9h-3.5z",
  paper: "M8 1.5v13M11 4H6.5a2 2 0 0 0 0 4h3a2 2 0 0 1 0 4H5",
  line: "M1.5 12.5l4-5 3 3 6-7",
  mountain: "M1.5 13.5V11l4-5 3 3 6-6v10.5zM1.5 13.5h13",
  candle: "M4.5 1.5v3M4.5 11.5v3M3 4.5h3v7H3zM11.5 2.5v2.5M11.5 10v3.5M10 5h3v5h-3z",
  bars: "M4.5 2v12M2.5 5h2M4.5 11h2M11.5 2v12M9.5 4h2M11.5 9h2",
  ha: "M4.5 2.5v11M3 5h3v6H3zM11.5 2.5v11M10 4h3v5h-3zM7 8h2",
  table: "M2 2.5h12v11H2zM2 6h12M2 9.5h12M6 6v7.5",
  pencil: "M10.5 2.5l3 3-8 8H2.5v-3zM9 4l3 3",
  events: "M8 2.5a5.5 5.5 0 1 0 0 11 5.5 5.5 0 0 0 0-11z",
  chev: "M4.5 6.5L8 10l3.5-3.5",
  fold: "M3.5 8h9",
  unfold: "M3.5 8h9M8 3.5v9",
  more: "M3 8a1 1 0 1 0 2 0 1 1 0 1 0-2 0M7 8a1 1 0 1 0 2 0 1 1 0 1 0-2 0M11 8a1 1 0 1 0 2 0 1 1 0 1 0-2 0",
};

/** 15-px stroke icon in the text colour. */
export function icon(name: IconName): SVGSVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("width", "15");
  svg.setAttribute("height", "15");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", PATHS[name]);
  path.setAttribute("fill", "none");
  path.setAttribute("stroke", "currentColor");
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

// Only market-moving filings are marked (routine holdings/form filings would cover the line);
// material facts and 8-Ks in the warning colour, the rest in the accent.
const MARK = /fato relevante|comunicado ao mercado|aviso aos acionistas|press-release|^8-k|^10-q|^10-k/i;
const ALERT = /fato relevante|^8-k/i;

export function chartTools(o: ToolOpts) {
  const { v, chart, series, wrap, box, legend } = o;
  const prefs = { track: false, news: false, side: true, fold: false, scale: "N", ...load<Partial<Prefs>>("pbb.chart.tools", {}) } as Prefs;
  const store = () => save("pbb.chart.tools", prefs);
  const slots: BarSlots = o.bar ?? { events: v.tool, cmp: v.tool, right: v.tool, foot: null };

  // ---------------------------------------------------------------- legend box (top left)
  // [−] ■ NAME  last  ±chg%            (legend, painted by the chart)
  //     ┬ High on <date>      value
  //     ┄ Average             value
  //     ┴ Low on <date>       value
  //     cursor readout (Track)
  wrap.classList.add("has-sub");
  const info = el("div", { class: `chart-info ${prefs.fold ? "fold" : ""}` });
  legend.replaceWith(info);
  const stats = el("div", { class: "chart-stats" });
  const cursor = el("div", { class: "chart-cursor" });
  const foldBtn = el("button", { class: "ct-fold", title: t("Recolher / mostrar máxima, média e mínima", "Collapse / show high, average and low"),
                                 "aria-label": t("Recolher legenda", "Collapse legend") }, icon(prefs.fold ? "unfold" : "fold"));
  foldBtn.addEventListener("click", () => {
    prefs.fold = !prefs.fold;
    store();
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
    // The native date field fires "change" on every keystroke and arrow step (2001, 2002, …); redrawing then
    // resets the field mid-edit. Apply only a complete, settled date: on Enter, on leaving the field, or once
    // it has stopped changing for a moment (covers the calendar popup).
    const initial = `${o.range.from}|${o.range.to}`;
    let timer = 0;
    const ok = (d: string) => /^(19|20)\d{2}-\d{2}-\d{2}$/.test(d);
    const go = () => {
      clearTimeout(timer);
      const a = fromIn!.value, b = toIn!.value;
      const valid = ok(a) && ok(b) && a < b;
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
  /** Buttons whose popover can open under another anchor (the ⋯ overflow button, when they are folded into it). */
  const popAt = new Map<HTMLElement, (anchor: HTMLElement) => void>();
  // Calendar (daily charts): the custom date range, in a popover.
  if (o.range) {
    const calBody = el("div", { class: "ct-pop-body" },
      el("div", { class: "ct-row" }, el("span", { class: "ct-lbl" }, t("Período", "Range")), fromIn, "–", toIn),
      el("div", { class: "ct-hint" }, t("Enter ou sair do campo aplica", "Enter or leaving the field applies")));
    const cal = el("button", { class: "ct-icon", title: t(`Período: ${o.range.from} – ${o.range.to}`, `Range: ${o.range.from} – ${o.range.to}`),
                               "aria-label": t("Período", "Date range"), "data-k": "cal", "data-label": t("Período", "Date range") }, icon("calendar"));
    cal.addEventListener("click", () => popover(cal, calBody));
    popAt.set(cal, (a) => popover(a, calBody));
    right.push(cal);
  }
  // Cog: fit, manual COTAHIST import.
  const cogBody = el("div", { class: "ct-pop-body" },
    el("div", { class: "ct-row" },
      el("button", { class: "btn sm", onclick: () => { chart.timeScale().fitContent(); closePopover(); } }, t("Mostrar tudo", "Fit all")),
      el("button", { class: "btn sm", onclick: () => v.run("IMPORT") }, t("Importar COTAHIST…", "Import COTAHIST…"))));
  const cog = el("button", { class: "ct-icon", title: t("Configurações do gráfico", "Chart settings"), "aria-label": "settings",
                             "data-k": "cog", "data-label": t("Configurações do gráfico", "Chart settings") }, icon("cog"));
  cog.addEventListener("click", () => popover(cog, cogBody));
  popAt.set(cog, (a) => popover(a, cogBody));
  // Compare field + Chart Content (ADJ, quick comparisons, Base 100 / Price).
  const cmp: HTMLElement[] = [];
  if (o.content) {
    if (o.content.field) cmp.push(o.content.field);
    // Icon only (the reference's »); what is on (ADJ, VS VALE3) shows as a small badge.
    const cb = el("button", { class: `ct-content ct-cc ${o.content.active ? "on" : ""}`,
                              title: t("Conteúdo: ajuste por proventos e comparação", "Chart Content: dividend adjustment and comparison") },
      icon("content"), o.content.active ? el("span", { class: "ct-badge" }, o.content.active) : null);
    cb.addEventListener("click", () => popover(cb, o.content!.body));
    cmp.push(cb);
  }
  slots.cmp.append(...cmp);
  // Events: material facts and filings marked on the price.
  if (o.news) {
    const ev = el("button", { class: `ct-content ct-btn ${prefs.news ? "on" : ""}`,
                              title: t("Eventos: fatos relevantes e arquivamentos marcados no preço; clique num marcador para abrir",
                                       "Events: material facts and filings marked on the price; click a marker to open it") },
      icon("events"), el("span", {}, t("Eventos", "Events")));
    ev.addEventListener("click", () => { prefs.news = !prefs.news; store(); ev.classList.toggle("on", prefs.news); applyNews(); });
    slots.events.append(ev);
  }
  // Drawing bar on/off (only where the chart has one).
  const sideBtn = wrap.classList.contains("has-side")
    ? btn("pencil", t("Barra de desenho: mostrar / ocultar", "Drawing bar: show / hide"), () => prefs.side,
          () => { prefs.side = !prefs.side; store(); wrap.classList.toggle("side-off", !prefs.side); }, t("Barra de desenho", "Drawing bar"))
    : null;
  wrap.classList.toggle("side-off", !!sideBtn && !prefs.side);
  right.push(
    btn("track", t("Track: cruz e leitura do valor sob o cursor", "Track: crosshair and value readout under the cursor"),
        () => prefs.track, () => { prefs.track = !prefs.track; store(); applyTrack(); }, "Track"),
    zoomBtn, o.link?.button ?? null, sideBtn, cog);
  if (o.bar) {
    slots.right.append(...right.filter((x): x is HTMLElement => !!x));
    fitToolbar(v, slots.right, popAt);
  } else v.tool.append(el("span", { class: "ct-spacer" }), el("span", { class: "ct-right" }, ...right));
  v.onDispose(closePopover);

  // ---------------------------------------------------------------- stats over the visible range (legend box)
  const paintStats = () => {
    const pts = o.points();
    const vr = chart.timeScale().getVisibleRange();
    const vis = vr ? pts.filter((p) => p.time >= vr.from && p.time <= vr.to) : pts;
    if (!vis.length) return stats.replaceChildren();
    let hi = vis[0], lo = vis[0], sum = 0;
    for (const p of vis) {
      if (p.value > hi.value) hi = p;
      if (p.value < lo.value) lo = p;
      sum += p.value;
    }
    const row = (g: string, k: string, val: string) => el("div", {}, el("span", { class: "g" }, g), el("span", { class: "k" }, k), el("span", { class: "n" }, val));
    stats.replaceChildren(...[
      // The legend line carries the last price; the last visible value gets its own row when the chart is not in price.
      o.valueLabel ? row("·", o.valueLabel, num(vis[vis.length - 1].value)) : null,
      row("┬", `${t("Máx. em", "High on")} ${o.fmtTime(hi.time)}`, num(hi.value)),
      row("┄", t("Média", "Average"), num(sum / vis.length, 3)),
      row("┴", `${t("Mín. em", "Low on")} ${o.fmtTime(lo.time)}`, num(lo.value))].filter((x): x is HTMLDivElement => !!x));
  };
  chart.timeScale().subscribeVisibleTimeRangeChange(paintStats);
  v.onDispose(() => chart.timeScale().unsubscribeVisibleTimeRangeChange(paintStats));

  // ---------------------------------------------------------------- Track
  const applyTrack = () => chart.applyOptions({ crosshair: { mode: prefs.track ? 0 : 2 } });
  let docsAt = new Map<string, DocItem[]>();
  const onMove = (p: any) => {
    if (!prefs.track || p.time === undefined) return cursor.replaceChildren();
    const pt = o.points().find((x) => x.time === p.time);
    const docs = prefs.news ? docsAt.get(String(p.time)) ?? [] : [];
    cursor.replaceChildren(
      el("div", {}, el("span", { class: "k" }, o.fmtTime(p.time)), el("span", { class: "n" }, pt ? num(pt.value) : "—")),
      ...docs.slice(0, 3).map((d) => el("div", { class: "doc" }, `▤ ${d.category ?? ""}: ${d.subject ?? ""}`)));
  };
  chart.subscribeCrosshairMove(onMove);
  v.onDispose(() => chart.unsubscribeCrosshairMove(onMove));

  // ---------------------------------------------------------------- Events (news markers)
  let markers: ISeriesMarkersPluginApi<Time> | null = null;
  let docs: DocItem[] | null = null;
  const applyNews = async () => {
    if (!o.news) return;
    if (!prefs.news) { markers?.setMarkers([]); docsAt = new Map(); return; }
    try {
      docs ??= await o.news();
    } catch {
      docs = [];
    }
    const times = o.points().map((p) => String(p.time));
    docsAt = new Map();
    for (const d of docs) {
      if (!MARK.test(d.category ?? "") && !MARK.test(d.type ?? "")) continue;
      const day = (d.delivered ?? "").slice(0, 10);
      const i = times.findIndex((x) => x >= day); // filings after the close or on a holiday land on the next session
      if (!day || i < 0 || day < times[0]) continue;
      docsAt.set(times[i], [...(docsAt.get(times[i]) ?? []), d]);
    }
    const warn = cssVar("--warn"), acc = cssVar("--chart-accent");
    const ms: SeriesMarker<Time>[] = [...docsAt.entries()].map(([time, ds]) => ({
      time: time as Time, position: "aboveBar", shape: "circle", size: 0.6,
      color: ds.some((d) => ALERT.test(d.category ?? "") || ALERT.test(d.type ?? "")) ? warn : acc,
    }));
    markers ??= createSeriesMarkers<Time>(series, []);
    markers.setMarkers(ms);
  };
  const onClick = (p: any) => {
    if (!prefs.news || zooming || p.time === undefined) return;
    const d = docsAt.get(String(p.time))?.find((x) => canView(x.link));
    if (d) openDoc(v, d, () => v.retail(v.ctx.tails));
  };
  chart.subscribeClick(onClick);
  v.onDispose(() => chart.unsubscribeClick(onClick));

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
  box.addEventListener("dblclick", () => chart.timeScale().fitContent());

  // ---------------------------------------------------------------- bottom row: table, clock, % / log / auto
  let paintTable = () => {};
  if (slots.foot) {
    const foot = slots.foot;
    // Table view: the bars shown as rows (newest first) over the plot, until toggled off.
    let tableOn = false;
    const tbl = el("div", { class: "ct-table", hidden: true });
    (wrap.parentElement ?? wrap).append(tbl);
    paintTable = () => {
      if (!tableOn || !o.table) return;
      const { header, rows } = o.table();
      tbl.replaceChildren(el("table", { class: "grid" },
        el("thead", {}, el("tr", {}, ...header.map((h, i) => el("th", { class: i ? "n" : "" }, h)))),
        el("tbody", {}, ...[...rows].reverse().map((r) => el("tr", {}, ...r.map((x, i) =>
          el("td", { class: i ? "n" : "" }, x == null ? "" : typeof x === "number" ? num(x, Number.isInteger(x) ? 0 : 2) : String(x))))))));
    };
    const tableBtn = el("button", { class: "ct-fbtn", title: t("Tabela: as barras do gráfico em linhas (de novo: volta ao gráfico)", "Table: the chart's bars as rows (again: back to the chart)") },
      icon("table"), el("span", {}, t("Tabela", "Table")));
    tableBtn.disabled = !o.table;
    tableBtn.addEventListener("click", () => {
      tableOn = !tableOn;
      tableBtn.classList.toggle("on", tableOn);
      tbl.hidden = !tableOn;
      paintTable();
    });
    // Clock in the settings' time zone.
    const clock = el("span", { class: "ct-clock", title: t(`Hora atual (${settings.tz})`, `Current time (${settings.tz})`) });
    const fmtClock = new Intl.DateTimeFormat(settings.lang === "en" ? "en-US" : "pt-BR",
      { timeZone: settings.tz, hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23", timeZoneName: "short" });
    const tick = () => { clock.textContent = fmtClock.format(new Date()); };
    tick();
    const tmr = window.setInterval(tick, 1000);
    v.onDispose(() => clearInterval(tmr));
    // Price scale: percent and log are exclusive modes; auto = autoscale (dragging the axis turns it off).
    const ps = () => chart.priceScale("right");
    const pct = el("button", { class: "ct-fbtn", title: t("Escala em % desde a primeira barra visível", "Percent scale from the first visible bar") }, "%");
    const log = el("button", { class: "ct-fbtn", title: t("Escala logarítmica", "Logarithmic scale") }, "log");
    const auto = el("button", { class: "ct-fbtn", title: t("Escala automática (ajusta ao que está visível)", "Auto scale (fits what is visible)") }, "auto");
    const paintScale = () => {
      pct.classList.toggle("on", prefs.scale === "PCT");
      log.classList.toggle("on", prefs.scale === "LOG");
      let a = true;
      try { a = ps().options().autoScale !== false; } catch { /* chart gone */ }
      auto.classList.toggle("on", a);
    };
    const applyScale = () => {
      ps().applyOptions({ mode: prefs.scale === "PCT" ? PriceScaleMode.Percentage : prefs.scale === "LOG" ? PriceScaleMode.Logarithmic : PriceScaleMode.Normal });
      paintScale();
    };
    pct.addEventListener("click", () => { prefs.scale = prefs.scale === "PCT" ? "N" : "PCT"; store(); applyScale(); });
    log.addEventListener("click", () => { prefs.scale = prefs.scale === "LOG" ? "N" : "LOG"; store(); applyScale(); });
    auto.addEventListener("click", () => {
      let a = true;
      try { a = ps().options().autoScale !== false; } catch { /* chart gone */ }
      ps().applyOptions({ autoScale: !a });
      paintScale();
    });
    const ce = chart.chartElement();
    ce.addEventListener("pointerup", paintScale);
    ce.addEventListener("dblclick", () => setTimeout(paintScale));
    applyScale();
    foot.append(el("span", { class: "ct-fsep" }), tableBtn, el("span", { class: "ct-spacer" }), clock,
      el("span", { class: "ct-fsep" }), pct, log, auto);
  }

  applyTrack();
  if (prefs.news) applyNews();
  return {
    /** Re-run after the series data changes (intraday refresh, replay). */
    refresh() { paintStats(); if (prefs.news) applyNews(); paintTable(); },
  };
}

/** Folding order of the right-hand icons when the toolbar runs out of room (first = folded first). */
const FOLD_ORDER = ["cog", "mtf", "cal", "link", "zoom", "track", "pencil", "paper", "replay"];

/** Keeps CHART's toolbar on one row at any width: the steps are tried in order until the row fits — (1) the compare
 *  field narrows, (2) Indicators / Events drop their text (icon only), (3) the right-hand icons fold one by one, lowest
 *  priority first, into a ⋯ menu. Re-run whenever the toolbar changes size. `popAt` opens a folded button's popover
 *  under the ⋯ button instead of its own (hidden) one. */
export function fitToolbar(v: View, right: HTMLElement, popAt: Map<HTMLElement, (anchor: HTMLElement) => void>) {
  const more = el("button", { class: "ct-icon ct-more", title: t("Mais ferramentas", "More tools"), "aria-label": t("Mais ferramentas", "More tools") }, icon("more"));
  more.hidden = true;
  right.append(more);
  const order = () => FOLD_ORDER.flatMap((k) => [...right.querySelectorAll<HTMLElement>(`[data-k="${k}"]`)]);
  let folded: HTMLElement[] = [];
  let bar: HTMLElement | null = null;
  const fits = (b: HTMLElement) => b.scrollWidth <= b.clientWidth + 1;
  const fit = () => {
    const b = right.closest<HTMLElement>(".ptool");
    if (!b || !b.clientWidth) return;
    bar = b;
    b.classList.remove("ct-n1", "ct-n2");
    for (const x of order()) x.classList.remove("ct-folded");
    more.hidden = true;
    folded = [];
    if (fits(b)) return;
    b.classList.add("ct-n1");
    if (fits(b)) return;
    b.classList.add("ct-n2");
    if (fits(b)) return;
    more.hidden = false;
    for (const x of order()) {
      x.classList.add("ct-folded");
      folded.push(x);
      if (fits(b)) break;
    }
  };
  more.addEventListener("click", () => {
    const body = el("div", { class: "ct-pop-body ct-menu" },
      ...folded.map((x) => el("button", { class: `ct-mi ${x.classList.contains("on") ? "on" : ""}`, disabled: (x as HTMLButtonElement).disabled, title: x.title,
                                          onclick: () => { closePopover(); const open = popAt.get(x); if (open) open(more); else x.click(); } },
        x.querySelector("svg")?.cloneNode(true) ?? null, el("span", {}, x.dataset.label ?? x.title))));
    popover(more, body);
  });
  const ro = new ResizeObserver(() => fit());
  requestAnimationFrame(() => {
    const b = right.closest<HTMLElement>(".ptool");
    if (b) ro.observe(b);
    fit();
  });
  v.onDispose(() => { ro.disconnect(); bar?.classList.remove("ct-n1", "ct-n2"); });
}