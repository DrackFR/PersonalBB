// Shared pieces of the commodity screens (COMM, CT, CCRV, CFVL) and of SEAS: the worker's answers, the commands of a
// root, the gear popover and the Track | Annotate | Zoom strip over a plot. No register() here: a helper module.
import { type IChartApi, type ISeriesApi, type SeriesType, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { dateTime, t } from "../format";
import { load, save } from "../state";
import type { View } from "../types";
import { el } from "../ui";
import { icon } from "./charttools";
import type { Vertex } from "./commcore";
import "./commkit.css";

export interface RootSpec {
  root: string; pt: string; en: string; unit: string; currency: string; src: "yahoo" | "ice" | "b3"; exchange: string; cls: string; cls_pt: string; cls_en: string;
  size: string | null; tick: number | null; settle: string | null; sec: string | null; front: string | null; cot: string | null; alias: string[]; rate: boolean; cyc: string | null;
}
export interface CurveData extends RootSpec {
  requested: string | null; asOf: string | null; epoch: number | null; points: Vertex[]; contracts: Vertex[]; unpriced: number; only_listed: boolean; sampled: boolean;
  source: string; delay: string; fixture: boolean; ingested_at: string | null; stale: boolean; errors: string[];
}
export const rootName = (r: { pt: string; en: string }) => t(r.pt, r.en);
export { rootCommands, unitText } from "./commcmds";

let rootsMemo: Promise<RootSpec[]> | null = null;
/** The roots that have a listed strip (one answer per session; a failure is not kept). */
export function commRoots(signal: AbortSignal): Promise<RootSpec[]> {
  rootsMemo ??= api<{ roots: RootSpec[] }>("/api/comm/roots").then((d) => d.roots).catch((e) => { rootsMemo = null; throw e; });
  return rootsMemo.then((r) => { signal.throwIfAborted(); return r; });
}
export const commCurve = (root: string, day: string | null, signal: AbortSignal) =>
  api<CurveData>(`/api/comm/curve/${encodeURIComponent(root)}?${qs({ date: day ?? undefined })}`, { signal, timeoutMs: 60_000 });

/** "25/11 15:14" of a curve: the newest trade, or the session of its settlements. */
export const curveTime = (c: { epoch: number | null; asOf: string | null }) => (c.epoch ? dateTime(new Date(c.epoch * 1000).toISOString()) : c.asOf ?? "—");

// ------------------------------------------------------------------ Track | Annotate | Zoom

interface Note { t: string; p: number; text: string }
export const timeText = (x: Time) => (typeof x === "object" ? `${x.year}-${String(x.month).padStart(2, "0")}-${String(x.day).padStart(2, "0")}` : typeof x === "number" ? new Date(x * 1000).toISOString().slice(0, 10) : x);

/** The small strip over a plot, as on the terminal: Track = crosshair with a readout of every line; Annotate = click the
 *  plot and type a note (kept per `key` on this computer; its × takes it away); Zoom = drag a period (double click: all). */
export function plotStrip(v: View, o: {
  chart: IChartApi; wrap: HTMLElement; box: HTMLElement; series: () => ISeriesApi<SeriesType>; key: string;
  /** Readout lines at a time of the axis. */
  read: (time: string) => { head: string; rows: [label: string, value: string, color?: string][] } | null;
}) {
  const store = `pbb.plotnotes.${o.key}`;
  let notes = load<Note[]>(store, []);
  let mode: "" | "annotate" | "zoom" = "";
  let track = load<boolean>("pbb.plottrack", false);
  const readout = el("div", { class: "cmk-read", hidden: true });
  const layer = el("div", { class: "cmk-layer" });
  const notesBox = el("div", { class: "cmk-notes" });
  const rect = el("div", { class: "cmk-rect", hidden: true });
  layer.append(rect);
  const btn = (name: "track" | "annotate" | "zoom", label: string, title: string, run: () => void) =>
    el("button", { type: "button", class: "ct-icon", title, onclick: run }, icon(name), el("span", {}, label));
  const bTrack = btn("track", "Track", t("Cruz e leitura de todas as linhas", "Crosshair and readout of every line"), () => { track = !track; save("pbb.plottrack", track); paint(); });
  const bAnn = btn("annotate", "Annotate", t("Clique no gráfico para anotar", "Click the chart to add a note"), () => { mode = mode === "annotate" ? "" : "annotate"; paint(); });
  const bZoom = btn("zoom", "Zoom", t("Arraste um período; duplo clique mostra tudo", "Drag a period; double click shows everything"), () => { mode = mode === "zoom" ? "" : "zoom"; paint(); });
  const strip = el("div", { class: "gp-plot-tools cmk-strip", role: "toolbar", "aria-label": t("Ferramentas do gráfico", "Plot tools") }, bTrack, bAnn, bZoom);
  o.wrap.append(notesBox, layer, readout, strip);

  const paint = () => {
    bTrack.classList.toggle("on", track);
    bAnn.classList.toggle("on", mode === "annotate");
    bZoom.classList.toggle("on", mode === "zoom");
    layer.style.display = mode ? "block" : "none";
    layer.style.cursor = mode === "zoom" ? "ew-resize" : "crosshair";
    o.chart.applyOptions({ crosshair: { mode: track ? 0 : 2 } });
    if (!track) readout.hidden = true;
  };
  const place = () => {
    const s = o.series();
    notesBox.replaceChildren(...notes.flatMap((note, i) => {
      const x = o.chart.timeScale().timeToCoordinate(note.t as Time), y = s.priceToCoordinate(note.p);
      if (x == null || y == null) return [];
      const left = o.chart.priceScale("left").width(); // the plot starts after the left scale
      return [el("div", { class: "cmk-note", style: { left: `${x + left}px`, top: `${y}px` } }, el("span", {}, note.text),
        el("button", { type: "button", title: t("Apagar a nota", "Delete the note"), "aria-label": t("Apagar a nota", "Delete the note"),
          onclick: () => { notes = notes.filter((_, k) => k !== i); save(store, notes); place(); } }, "×"))];
    }));
  };
  let x0: number | null = null;
  layer.addEventListener("mousedown", (e) => {
    if (mode !== "zoom") return;
    x0 = e.offsetX;
    rect.hidden = false;
    Object.assign(rect.style, { left: `${x0}px`, width: "0px" });
  });
  layer.addEventListener("mousemove", (e) => {
    if (x0 !== null) Object.assign(rect.style, { left: `${Math.min(x0, e.offsetX)}px`, width: `${Math.abs(e.offsetX - x0)}px` });
  });
  layer.addEventListener("mouseup", (e) => {
    if (x0 === null) return;
    const off = o.chart.priceScale("left").width();
    const a = o.chart.timeScale().coordinateToLogical(Math.min(x0, e.offsetX) - off), b = o.chart.timeScale().coordinateToLogical(Math.max(x0, e.offsetX) - off);
    x0 = null;
    rect.hidden = true;
    if (a !== null && b !== null && b - a >= 1) o.chart.timeScale().setVisibleLogicalRange({ from: a, to: b });
    mode = "";
    paint();
  });
  layer.addEventListener("click", (e) => {
    if (mode !== "annotate") return;
    const off = o.chart.priceScale("left").width();
    const at = o.chart.timeScale().coordinateToTime(e.offsetX - off), price = o.series().coordinateToPrice(e.offsetY);
    if (at == null || price == null) return;
    const inp = el("input", { class: "bb-amber-input cmk-in", maxlength: 80, placeholder: t("Nota…", "Note…"), style: { left: `${e.offsetX}px`, top: `${e.offsetY}px` } });
    const done = (keep: boolean) => {
      const text = inp.value.trim();
      inp.remove();
      if (keep && text) { notes = [...notes, { t: timeText(at), p: price, text }]; save(store, notes); }
      mode = "";
      paint();
      place();
    };
    inp.addEventListener("keydown", (k) => { k.stopPropagation(); if (k.key === "Enter") done(true); if (k.key === "Escape") done(false); });
    inp.addEventListener("blur", () => { if (inp.isConnected) done(true); });
    o.wrap.append(inp);
    inp.focus();
  });
  o.box.addEventListener("dblclick", () => o.chart.timeScale().fitContent());
  const onMove = (p: { time?: Time; point?: { x: number; y: number } }) => {
    if (!track) return;
    const r = p.time !== undefined && p.point ? o.read(timeText(p.time)) : null;
    readout.hidden = !r;
    if (r) readout.replaceChildren(el("div", { class: "h" }, r.head), ...r.rows.map(([k, x, c]) => el("div", {}, el("i", { style: c ? { background: c } : {} }), el("span", {}, k), el("b", {}, x))));
  };
  o.chart.subscribeCrosshairMove(onMove);
  const onRange = () => requestAnimationFrame(() => { if (!v.signal.aborted) place(); });
  o.chart.timeScale().subscribeVisibleLogicalRangeChange(onRange);
  o.chart.timeScale().subscribeSizeChange(onRange);
  v.onDispose(() => {
    o.chart.unsubscribeCrosshairMove(onMove);
    o.chart.timeScale().unsubscribeVisibleLogicalRangeChange(onRange);
    o.chart.timeScale().unsubscribeSizeChange(onRange);
  });
  paint();
  return { place: onRange };
}
