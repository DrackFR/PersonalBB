// Linked charts: charts of one link group (panel group A-F, the one that already shares the ticker) share the time
// marker under the cursor and the visible time range. The pure half (timestamps, nearest bar, range clamping, hub with
// echo suppression, per-panel preference) is chartlink-logic.ts; this file binds it to a lightweight-charts instance.
//
//  - Crosshair: the pointer over a chart publishes the timestamp of its bar under the cursor; every other enabled chart
//    of the group draws a vertical marker (+ time label) on its NEAREST bar, and hides it when that time is outside its data.
//    The marker is its own DOM line, so it works with Track off (the chart's native crosshair is hidden then).
//  - Range: a zoom / pan / double-click done BY THE USER on a chart (wheel, drag, key within the last 0.8 s), or a period /
//    interval change on its panel (CHART re-renders), is applied to the others BY TIMESTAMP, clamped to each chart's data.
//    A chart joining the group (mount, ticker change, indicator toggle) takes the group's current range.
//  - Echo: the hub never sends back to the sender and drops publishes made while delivering; a remotely applied range is
//    never user activity, and its (maybe asynchronous) range event is also ignored when it matches what was applied.
//  - Not linked: ungrouped, pinned or detached panels (View.linkGroup() = null), nor across windows (one hub per window).
import type { IChartApi, Time } from "lightweight-charts";
import { t } from "../format";
import { load, save } from "../state";
import type { View } from "../types";
import { el } from "../ui";
import { DAY_MID, barTolerance, clampRange, createHub, dayMid, extent, fromSec, linkOn, mountAction, nearestIndex, nearestWithin, sameRange, toSec, withLink,
         type LinkMember, type LinkPrefs, type SecRange } from "./chartlink-logic";
import "./chartlink.css";

const hub = createHub();
const PREF_KEY = "pbb.chart.link";
/** panel id → the period/interval key of its last mount: a different key means the user changed the range on that panel. */
const lastKey = new Map<number, string>();
/** How long after a wheel / drag / key on the chart its range changes still count as the user's. */
const ACTIVE_MS = 800;
/** A remotely applied range is ignored when its range event comes back within this time. */
const ECHO_MS = 600;

export interface LinkOpts {
  v: View;
  chart: IChartApi;
  /** The chart's container (the marker lives in it; pointer events are read from it). */
  box: HTMLElement;
  /** The main series' bar times in seconds, ascending: a daily chart gives its dates at 00:00 UTC (moved to midday here),
   *  an intraday chart its (shifted) timestamps. Read again on refresh(). */
  times: () => number[];
  /** Bars are dates ("date") or timestamps ("ts"): what `Time` the chart wants back. */
  kind: "date" | "ts";
  /** Label of a bar's time on the marker. */
  fmt: (sec: number) => string;
  /** The chart's window (what it opens on), when its data goes further back: the range a period change publishes. */
  window?: () => SecRange;
  /** Period + interval of this render; a change since the panel's last mount publishes this chart's range to the group. */
  key: string;
}

export interface ChartLink {
  /** The toolbar's Link toggle (give it to chartTools as `link`). */
  button: HTMLElement;
  /** Call after the series data changed (CHART's show()). */
  refresh(): void;
  /** Call once after the first fitContent: joins the group's range, or publishes this chart's after a period change. */
  ready(): void;
}

export function attachChartLink(o: LinkOpts): ChartLink {
  const { v, chart, box } = o;
  const ts = chart.timeScale();
  const read = () => (o.kind === "date" ? o.times().map((x) => x + DAY_MID) : o.times());
  /** What an incoming timestamp becomes on this chart: daily bars take the day it falls on. */
  const snap = (sec: number) => (o.kind === "date" ? dayMid(sec) : sec);
  let times: number[] = read();
  let tol = barTolerance(times);
  let on = linkOn(load<LinkPrefs>(PREF_KEY, {}), v.panelId);
  const group = () => v.linkGroup?.() ?? null;

  // ---- marker (the other charts' cursor)
  const label = el("span");
  const marker = el("div", { class: "chart-xlink" }, label);
  box.append(marker);
  let markSec: number | null = null;
  const drawMarker = () => {
    if (markSec === null) { marker.style.display = "none"; return; }
    const i = nearestWithin(times, snap(markSec));
    const x = i < 0 ? null : ts.timeToCoordinate(fromSec(times[i], o.kind) as Time);
    if (x === null || x < 0 || x > box.clientWidth) { marker.style.display = "none"; return; }
    marker.style.left = `${x}px`;
    label.textContent = o.fmt(times[i]);
    marker.style.display = "block";
  };

  // ---- range
  let applied: { range: SecRange; at: number } | null = null;
  let activeUntil = 0;
  let pending: SecRange | null = null;
  const currentRange = (): SecRange | null => {
    const r = ts.getVisibleRange();
    const a = r ? toSec(r.from) : null, b = r ? toSec(r.to) : null;
    return a !== null && b !== null ? { from: a, to: b } : extent(times);
  };
  const applyRange = (r: SecRange) => {
    const c = clampRange(times, { from: snap(r.from), to: snap(r.to) });
    if (!c) return;
    try {
      ts.setVisibleRange({ from: fromSec(c.range.from, o.kind) as Time, to: fromSec(c.range.to, o.kind) as Time });
    } catch { return; /* chart already removed */ }
    applied = { range: currentRange() ?? c.range, at: Date.now() };
    drawMarker();
  };
  const onRangeEvent = () => {
    drawMarker();
    if (!on || Date.now() > activeUntil) return;                  // not the user's: data refresh, resize fit, remote apply
    const r = currentRange();
    if (!r) return;
    if (applied && Date.now() - applied.at < ECHO_MS && sameRange(r, applied.range, tol)) return;
    hub.range(member, r);
  };

  const member: LinkMember = {
    group,
    enabled: () => on,
    onCrosshair(sec) { markSec = sec; drawMarker(); },
    onRange(r) { pending = null; applyRange(r); },
  };
  const leave = hub.join(member);

  // ---- pointer: crosshair out, user activity (range) in
  let lastPub: number | null | undefined;
  const publishCross = (sec: number | null) => {
    if (sec === lastPub) return;
    lastPub = sec;
    hub.crosshair(member, sec);
  };
  const onMove = (e: PointerEvent) => {
    if (e.buttons) activeUntil = Date.now() + ACTIVE_MS;          // a drag-pan keeps the activity window open
    if (!on || group() === null) return;
    const r = box.getBoundingClientRect();
    const raw = ts.coordinateToTime(e.clientX - r.left);
    const sec = raw === null ? null : toSec(raw);
    const i = sec === null ? -1 : nearestIndex(times, sec);
    publishCross(i < 0 ? null : times[i]);
  };
  const onLeave = () => publishCross(null);
  const active = () => { activeUntil = Date.now() + ACTIVE_MS; };
  box.addEventListener("pointermove", onMove);
  box.addEventListener("pointerleave", onLeave);
  box.addEventListener("pointerdown", active, true);
  box.addEventListener("wheel", active, { capture: true, passive: true });
  box.addEventListener("dblclick", active, true);
  box.addEventListener("keydown", active, true);
  ts.subscribeVisibleTimeRangeChange(onRangeEvent);
  // The first real width refits the chart (makeChart): re-apply the range this chart joined, which that refit undid.
  const onSize = () => { if (pending) { applyRange(pending); pending = null; } };
  ts.subscribeSizeChange(onSize);

  v.onDispose(() => {
    leave();
    publishCross(null);
    box.removeEventListener("pointermove", onMove);
    box.removeEventListener("pointerleave", onLeave);
    box.removeEventListener("pointerdown", active, true);
    box.removeEventListener("wheel", active, true);
    box.removeEventListener("dblclick", active, true);
    box.removeEventListener("keydown", active, true);
    try { ts.unsubscribeVisibleTimeRangeChange(onRangeEvent); ts.unsubscribeSizeChange(onSize); } catch { /* chart already removed */ }
    marker.remove();
  });

  // ---- the toolbar toggle
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 16 16"); svg.setAttribute("width", "15"); svg.setAttribute("height", "15"); svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", "M6.5 9.5l3-3M7 4.6l1-1a2.4 2.4 0 013.4 3.4l-1 1M9 11.4l-1 1A2.4 2.4 0 014.6 9l1-1");
  path.setAttribute("fill", "none"); path.setAttribute("stroke", "currentColor"); path.setAttribute("stroke-width", "1.3"); path.setAttribute("stroke-linecap", "round");
  svg.append(path);
  const name = t("Vincular gráficos", "Link charts");
  const button = el("button", { class: "ct-icon ct-link", "aria-label": name, "data-k": "link", "data-label": name }, svg);
  const paintButton = () => {
    const g = group();
    button.classList.toggle("on", on && g !== null);
    button.title = g === null
      ? t("Vincular: o painel precisa de um grupo (A–F) para compartilhar cruz e período com outros gráficos",
          "Link: the panel needs a group (A–F) to share the crosshair and time range with other charts")
      : on ? t(`Vinculado ao grupo ${g}: cruz e período compartilhados com os outros gráficos do grupo; clique para desvincular`,
               `Linked to group ${g}: crosshair and time range shared with the group's other charts; click to unlink`)
           : t(`Desvinculado: clique para compartilhar cruz e período com o grupo ${g}`, `Unlinked: click to share crosshair and time range with group ${g}`);
  };
  button.addEventListener("pointerenter", paintButton);
  button.addEventListener("click", () => {
    on = !on;
    save(PREF_KEY, withLink(load<LinkPrefs>(PREF_KEY, {}), v.panelId, on));
    if (!on) { markSec = null; drawMarker(); lastPub = undefined; }
    else { const g = group(), r = g ? hub.lastRange(g) : null; if (r) applyRange(r); }
    paintButton();
  });
  paintButton();

  return {
    button,
    refresh() { times = read(); tol = barTolerance(times); drawMarker(); },
    ready() {
      const g = group();
      const prev = lastKey.get(v.panelId);
      lastKey.set(v.panelId, o.key);
      if (!on || g === null) return;
      const act = mountAction(prev, o.key, hub.lastRange(g));
      if (act === "publish") { const r = o.window ? { from: snap(o.window().from), to: snap(o.window().to) } : extent(times); if (r) hub.range(member, r); }
      else if (act === "apply") { const gr = hub.lastRange(g); if (gr) { pending = gr; applyRange(gr); setTimeout(() => { pending = null; }, 1500); } }
    },
  };
}
