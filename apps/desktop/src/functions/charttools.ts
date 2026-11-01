// Chart toolbar shared by daily and intraday CHART: the calendar (date range), Chart Content, Track / News / Zoom
// icons, the cog (fit, import) and the Bloomberg-style stats box (last, high with date, average, low with date over
// what is on screen). Drawing tools live in the left sidebar (drawings.ts), so there is no Annotate toggle here.
import { createSeriesMarkers, type IChartApi, type ISeriesApi, type ISeriesMarkersPluginApi, type SeriesMarker, type Time } from "lightweight-charts";
import { num, t } from "../format";
import { load, save } from "../state";
import type { View } from "../types";
import { el } from "../ui";
import { canView, openDoc, type DocItem } from "./docview";

/** Mountain (area) fill: white price line over a dark navy fill, as on the terminal's line charts. */
export const MOUNTAIN = { topColor: "rgba(22, 54, 98, 0.78)", bottomColor: "rgba(10, 28, 54, 0.78)" };

type Pt = { time: Time; value: number };
interface Prefs { track: boolean; news: boolean }

export interface ToolOpts {
  v: View; chart: IChartApi; series: ISeriesApi<any>; wrap: HTMLElement; box: HTMLElement; legend: HTMLElement;
  /** Closes on the chart's own time axis (for stats, tracking and snapping news to bars). */
  points: () => Pt[];
  fmtTime: (t: Time) => string;
  /** Daily charts: the date range shown in the pickers and how to apply a new one. */
  range?: { from: string; to: string; apply: (from: string, to: string) => void };
  /** Daily charts: filings to mark on the price line. */
  news?: () => Promise<DocItem[]>;
  /** Value label in the stats box ("Último" / "Last Price"; "Índice 100" when rebased). */
  valueLabel?: string;
  /** "Chart Content" popover: adjustment and comparison (built by the chart); `active` labels the button. */
  content?: { body: HTMLElement; active?: string };
  /** Where the calendar button goes in the toolbar line (after the interval dropdown); appended on the right if absent. */
  slot?: HTMLElement;
}

export type IconName = "track" | "annotate" | "news" | "zoom" | "cog" | "content" | "calendar" | "studies" | "replay" | "mtf" | "paper";
const PATHS: Record<IconName, string> = {
  track: "M8 1v4M8 11v4M1 8h4M11 8h4M8 6.5a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3",
  annotate: "M13.5 2.5c-3 0-6.5 2.5-8.5 6.5l-1.5 4.5 4.5-1.5c4-2 6.5-5.5 6.5-8.5zM3.5 13.5l4-4M9 4.5l2.5 2.5",
  news: "M2.5 3.5h9v9h-9zM11.5 6.5h2v5.5a.5.5 0 0 1-.5.5h-1.5M4.5 6h5M4.5 8.5h5M4.5 11h3",
  zoom: "M7 2.5a4.5 4.5 0 1 0 0 9 4.5 4.5 0 0 0 0-9zM10.3 10.3l3.7 3.7M5 7h4M7 5v4",
  cog: "M8 5.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5zM8 1.5v2M8 12.5v2M1.5 8h2M12.5 8h2M3.4 3.4l1.4 1.4M11.2 11.2l1.4 1.4M3.4 12.6l1.4-1.4M11.2 4.8l1.4-1.4",
  content: "M1.5 13.5h13M2.5 11l3.5-4 3 2.5 4.5-6",
  calendar: "M2.5 3.5h11v10h-11zM2.5 6.5h11M5.5 2v3M10.5 2v3M5 9h1.5M9.5 9H11M5 11.5h1.5",
  studies: "M1.5 12.5c2-4 3.5-6 5-6s2.5 3 4 3 2.5-3 4-6M1.5 14.5h13",
  replay: "M3 3v10M6 3.5l7 4.5-7 4.5z",
  mtf: "M1.5 3.5h3.5v9h-3.5zM6.25 3.5h3.5v9h-3.5zM11 3.5h3.5v9h-3.5z",
  paper: "M8 1.5v13M11 4H6.5a2 2 0 0 0 0 4h3a2 2 0 0 1 0 4H5",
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
/** Small panel under a toolbar button; a second click, Escape or a click outside closes it. */
export function popover(anchor: HTMLElement, body: HTMLElement) {
  const wasOpen = openPop?.body === body;
  openPop?.close();
  if (wasOpen) return;
  const r = anchor.getBoundingClientRect();
  const box = el("div", { class: "ct-pop" }, body);
  document.body.append(box);
  const left = Math.max(4, Math.min(r.right - box.offsetWidth, window.innerWidth - box.offsetWidth - 4));
  Object.assign(box.style, { top: `${r.bottom + 3}px`, left: `${left}px` });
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
// material facts and 8-Ks in amber, the rest in blue.
const MARK = /fato relevante|comunicado ao mercado|aviso aos acionistas|press-release|^8-k|^10-q|^10-k/i;
const ALERT = /fato relevante|^8-k/i;

export function chartTools(o: ToolOpts) {
  const { v, chart, series, wrap, box, legend } = o;
  const prefs = { track: false, news: false, ...load<Partial<Prefs>>("pbb.chart.tools", {}) } as Prefs;
  const store = () => save("pbb.chart.tools", prefs);

  // ---------------------------------------------------------------- layout: sub-bar, info column
  wrap.classList.add("has-sub");
  const info = el("div", { class: "chart-info" });
  legend.replaceWith(info);
  const stats = el("div", { class: "chart-stats" });
  const cursor = el("div", { class: "chart-cursor" });
  info.append(legend, stats, cursor);

  // Tool buttons are icons on the right of the panel's own toolbar (no separate strip over the chart).
  const btn = (name: IconName, title: string, on: () => boolean, click: () => void) => {
    const b = el("button", { class: `ct-icon ${on() ? "on" : ""}`, title, "aria-label": title,
                             onclick: () => { click(); b.classList.toggle("on", on()); } }, icon(name));
    return b;
  };
  const dateIn = (value: string) => el("input", { type: "date", class: "date-in", value }) as HTMLInputElement;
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
                      () => zooming, () => { zooming = !zooming; overlay.style.display = zooming ? "block" : "none"; });
  // Calendar (daily charts): the custom date range, in a popover next to the interval dropdown.
  if (o.range) {
    const calBody = el("div", { class: "ct-pop-body" },
      el("div", { class: "ct-row" }, el("span", { class: "ct-lbl" }, t("Período", "Range")), fromIn, "–", toIn),
      el("div", { class: "muted", style: { fontSize: "10.5px" } }, t("Enter ou sair do campo aplica", "Enter or leaving the field applies")));
    const cal = el("button", { class: "ct-icon", title: t(`Período: ${o.range.from} – ${o.range.to}`, `Range: ${o.range.from} – ${o.range.to}`),
                               "aria-label": t("Período", "Date range") }, icon("calendar"));
    cal.addEventListener("click", () => popover(cal, calBody));
    if (o.slot) o.slot.append(cal);
    else v.tool.append(cal);
  }
  // Cog: fit, manual COTAHIST import.
  const cogBody = el("div", { class: "ct-pop-body" },
    el("div", { class: "ct-row" },
      el("button", { class: "chip", onclick: () => chart.timeScale().fitContent() }, t("Mostrar tudo", "Fit all")),
      el("button", { class: "chip", onclick: () => v.run("IMPORT") }, t("Importar COTAHIST…", "Import COTAHIST…"))));
  const cog = el("button", { class: "ct-icon", title: t("Configurações do gráfico", "Chart settings"), "aria-label": "settings" }, icon("cog"));
  cog.addEventListener("click", () => popover(cog, cogBody));
  const right: (HTMLElement | null)[] = [];
  if (o.content) {
    const cb = el("button", { class: `ct-content ${o.content.active ? "on" : ""}`, title: t("Ajuste por proventos e comparação", "Dividend adjustment and comparison") },

      icon("content"), el("span", {}, t("Conteúdo", "Chart Content")), o.content.active ? el("span", { class: "ct-badge" }, o.content.active) : null);
    cb.addEventListener("click", () => popover(cb, o.content!.body));
    right.push(cb);
  }
  right.push(
    btn("track", t("Track: cruz, leitura do valor e quadro de estatísticas", "Track: crosshair, value readout and stats box"),
        () => prefs.track, () => { prefs.track = !prefs.track; store(); applyTrack(); }),
    o.news ? btn("news", t("Notícias: fatos relevantes e arquivamentos marcados no preço; clique para abrir",
                           "News: material facts and filings marked on the price; click to open"),
                 () => prefs.news, () => { prefs.news = !prefs.news; store(); applyNews(); }) : null,
    zoomBtn, cog);
  v.tool.append(el("span", { class: "ct-spacer" }), el("span", { class: "ct-right" }, ...right));
  v.onDispose(closePopover);

  // ---------------------------------------------------------------- stats over the visible range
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
    const row = (k: string, val: string) => el("div", {}, el("span", { class: "k" }, k), el("span", { class: "n" }, val));
    stats.replaceChildren(
      row(o.valueLabel ?? t("Último", "Last Price"), num(vis[vis.length - 1].value)),
      row(`${t("Máx. em", "High on")} ${o.fmtTime(hi.time)}`, num(hi.value)),
      row(t("Média", "Average"), num(sum / vis.length, 3)),
      row(`${t("Mín. em", "Low on")} ${o.fmtTime(lo.time)}`, num(lo.value)));
  };
  chart.timeScale().subscribeVisibleTimeRangeChange(paintStats);
  v.onDispose(() => chart.timeScale().unsubscribeVisibleTimeRangeChange(paintStats));

  // ---------------------------------------------------------------- Track
  // The stats box (last / high / average / low) belongs to Track too, so the chart stays clean when it is off.
  const applyTrack = () => {
    chart.applyOptions({ crosshair: { mode: prefs.track ? 0 : 2 } });
    stats.style.display = prefs.track ? "" : "none";
  };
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

  // ---------------------------------------------------------------- News markers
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
    const ms: SeriesMarker<Time>[] = [...docsAt.entries()].map(([time, ds]) => ({
      time: time as Time, position: "aboveBar", shape: "circle", size: 0.6,
      color: ds.some((d) => ALERT.test(d.category ?? "") || ALERT.test(d.type ?? "")) ? "#ff9f1a" : "#5aa9ff",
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

  applyTrack();
  if (prefs.news) applyNews();
  return {
    /** Re-run after the series data changes (intraday refresh). */
    refresh() { paintStats(); if (prefs.news) applyNews(); },
  };
}
