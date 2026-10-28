// Chart toolbar shared by daily and intraday CHART: date range, Track / Annotate / News / Zoom and the
// Bloomberg-style stats box (last, high with date, average, low with date over what is on screen).
import { createSeriesMarkers, type IChartApi, type ISeriesApi, type ISeriesMarkersPluginApi, type SeriesMarker, type Time } from "lightweight-charts";
import { num, t } from "../format";
import { load, save } from "../state";
import type { View } from "../types";
import { el } from "../ui";
import { canView, openDoc, type DocItem } from "./docview";

/** Mountain (area) fill: white price line over a dark navy fill, as on the terminal's line charts. */
export const MOUNTAIN = { topColor: "rgba(22, 54, 98, 0.95)", bottomColor: "rgba(10, 28, 54, 0.95)" };

type Pt = { time: Time; value: number };
interface Prefs { track: boolean; annotate: boolean; news: boolean }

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
}

// Only market-moving filings are marked (routine holdings/form filings would cover the line);
// material facts and 8-Ks in amber, the rest in blue.
const MARK = /fato relevante|comunicado ao mercado|aviso aos acionistas|press-release|^8-k|^10-q|^10-k/i;
const ALERT = /fato relevante|^8-k/i;

export function chartTools(o: ToolOpts) {
  const { v, chart, series, wrap, box, legend } = o;
  const prefs = { track: true, annotate: false, news: false, ...load<Partial<Prefs>>("pbb.chart.tools", {}) } as Prefs;
  const store = () => save("pbb.chart.tools", prefs);

  // ---------------------------------------------------------------- layout: sub-bar, info column
  wrap.classList.add("has-sub");
  const info = el("div", { class: "chart-info" });
  legend.replaceWith(info);
  const stats = el("div", { class: "chart-stats" });
  const cursor = el("div", { class: "chart-cursor" });
  info.append(legend, stats, cursor);

  const btn = (label: string, title: string, on: () => boolean, click: () => void) => {
    const b = el("button", { class: `mini ${on() ? "on" : ""}`, title, onclick: () => { click(); b.classList.toggle("on", on()); } }, label);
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
  const zoomBtn = btn("⌕ Zoom", t("Arraste sobre o gráfico para ampliar um período; duplo clique volta ao período todo",
                                  "Drag across the chart to zoom into a period; double-click shows the whole period"),
                      () => zooming, () => { zooming = !zooming; overlay.style.display = zooming ? "block" : "none"; });
  const sub = el("div", { class: "chart-sub" },
    o.range ? el("span", { class: "range" }, fromIn, " – ", toIn) : el("span"),
    el("span", { class: "minis" },
      btn("✛ Track", t("Cruz e leitura do valor na data sob o cursor", "Crosshair and value readout at the date under the cursor"),
          () => prefs.track, () => { prefs.track = !prefs.track; store(); applyTrack(); }),
      btn("✎ Annotate", t("Ferramentas de desenho (linhas, texto, Fibonacci…)", "Drawing tools (lines, text, Fibonacci…)"),
          () => prefs.annotate, () => { prefs.annotate = !prefs.annotate; store(); applyAnnotate(); }),
      o.news ? btn("▤ News", t("Fatos relevantes, comunicados e arquivamentos marcados no preço; clique para abrir",
                               "Material facts, notices and filings marked on the price; click to open"),
                   () => prefs.news, () => { prefs.news = !prefs.news; store(); applyNews(); }) : null,
      zoomBtn));
  wrap.prepend(sub);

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

  // ---------------------------------------------------------------- Annotate (drawing tools strip)
  const applyAnnotate = () => {
    wrap.classList.toggle("annotate-on", prefs.annotate);
    // Leaving annotate mode drops any half-chosen tool so the chart pans and zooms again.
    if (!prefs.annotate) (wrap.querySelector(".draw-tools button") as HTMLButtonElement | null)?.click();
  };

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
  applyAnnotate();
  if (prefs.news) applyNews();
  return {
    /** Re-run after the series data changes (intraday refresh). */
    refresh() { paintStats(); if (prefs.news) applyNews(); },
  };
}
