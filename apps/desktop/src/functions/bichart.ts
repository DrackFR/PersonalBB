// BI's charts. figure(): the Spotlight's small chart (reference #40: legend on top, the last values at the right, the source at the
// foot) and the gallery's, as SVG drawn with CSS variables, so a theme change needs no redraw. linesChart(): the data library's large
// chart on the app's chart helper (makeChart), its series recoloured on a theme change.
import { LineSeries, type ISeriesApi, type Time } from "lightweight-charts";
import { onThemeChange, seriesColors } from "../design/theme";
import { t } from "../format";
import type { View } from "../types";
import { el } from "../ui";
import { figure as fig, obsDate, type Pt } from "./bi-core";
import { ticks } from "./bnef-core";
import { lang } from "./bikit";
import { makeChart } from "./charts";

const NS = "http://www.w3.org/2000/svg";
function svg<K extends keyof SVGElementTagNameMap>(tag: K, at: Record<string, string | number>, text?: string): SVGElementTagNameMap[K] {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(at)) e.setAttribute(k, String(v));
  if (text !== undefined) e.textContent = text;
  return e;
}

export interface FigSpec {
  kind: "line" | "bar" | "stacked";
  x: string[];
  series: { name: string; values: (number | null)[] }[];
  unit: string;
  freq: string;
  height: number;
  /** Text at the foot ("Source: …"). */
  foot?: string;
  legend?: boolean;
}
const color = (i: number) => `var(--series-${(i % 8) + 1})`;
const short = (v: number) => { const a = Math.abs(v); return fig(v, lang(), a >= 100 ? 0 : a >= 10 ? 1 : 2); };

/** A small chart that follows its box's width; a readout replaces the legend under the pointer. */
export function figure(v: View, spec: FigSpec): HTMLElement {
  const host = el("div", { class: "bif" });
  const n = spec.x.length;
  if (!n || !spec.series.some((s) => s.values.some((x) => x !== null))) {
    host.append(el("div", { class: "bif-none" }, t("Sem dados", "No data")));
    return host;
  }
  const many = spec.series.length > 1;
  const legend = el("div", { class: "bif-legend" });
  const box = el("div", { class: "bif-box", style: { height: `${spec.height}px` } });
  const sq = (i: number) => el("i", { style: { background: color(i) } });
  const plain = () => {
    if (many || spec.legend) legend.replaceChildren(...spec.series.map((s, i) => el("span", { title: s.name }, sq(i), s.name)));
    else legend.replaceChildren(el("span", {}, spec.unit));
  };
  const readout = (i: number) => legend.replaceChildren(el("b", {}, obsDate(spec.x[i], spec.freq, lang())),
    ...spec.series.map((s, k) => el("span", { title: s.name }, sq(k), s.values[i] === null || s.values[i] === undefined ? "—" : fig(s.values[i], lang()))), el("span", { class: "bif-u" }, spec.unit));
  plain();
  host.append(legend, box);

  const draw = (W: number) => {
    const H = spec.height, foot = spec.foot ? 11 : 0;
    const P = { l: 30, r: many || spec.kind === "stacked" ? 34 : 32, t: 4, b: 13 + foot };
    const pw = Math.max(20, W - P.l - P.r), ph = H - P.t - P.b;
    let lo = Infinity, hi = -Infinity;
    for (let i = 0; i < n; i++) {
      if (spec.kind === "stacked") {
        let up = 0, dn = 0;
        for (const s of spec.series) { const x = s.values[i] ?? 0; if (x >= 0) up += x; else dn += x; }
        hi = Math.max(hi, up);
        lo = Math.min(lo, dn);
      } else for (const s of spec.series) { const x = s.values[i]; if (x !== null && x !== undefined) { lo = Math.min(lo, x); hi = Math.max(hi, x); } }
    }
    if (spec.kind !== "line") { lo = Math.min(lo, 0); hi = Math.max(hi, 0); }
    const yt = ticks(lo, hi, 4);
    const y0 = Math.min(lo, yt[0]), y1 = Math.max(hi, yt[yt.length - 1]);
    const Y = (x: number) => P.t + ph - ((x - y0) / (y1 - y0 || 1)) * ph;
    const step = pw / n;
    const X = (i: number) => (spec.kind === "line" ? P.l + (n > 1 ? (i / (n - 1)) * pw : pw / 2) : P.l + step * (i + 0.5));
    const s = svg("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, class: "bif-svg", role: "img", "aria-label": spec.series.map((x) => x.name).join(", ") });
    const gap = yt.length > 1 ? Math.abs(yt[1] - yt[0]) : 1;
    const dec = [0, 1, 2, 3].find((d) => Math.abs(gap * 10 ** d - Math.round(gap * 10 ** d)) < 1e-6) ?? 3;
    for (const k of yt) {
      s.append(svg("line", { x1: P.l, x2: W - P.r, y1: Y(k), y2: Y(k), class: k === 0 ? "bif-zero" : "bif-grid" }));
      s.append(svg("text", { x: P.l - 3, y: Y(k) + 3, class: "bif-ax", "text-anchor": "end" }, fig(k, lang(), dec)));
    }
    const every = Math.max(1, Math.ceil(n / Math.max(2, Math.floor(pw / 46))));
    for (let i = n - 1; i >= 0; i -= every) {
      const x = X(i);
      if (x > P.l + 8) s.append(svg("text", { x: Math.min(x, W - P.r - 2), y: P.t + ph + 10, class: "bif-ax", "text-anchor": x > W - P.r - 18 ? "end" : "middle" }, obsDate(spec.x[i], spec.freq, lang())));
    }
    const ends: { y: number; text: string; c: string }[] = [];
    const tops = new Array(n).fill(0), bots = new Array(n).fill(0);
    spec.series.forEach((sr, k) => {
      const c = color(k);
      if (spec.kind === "line") {
        let path = "", pen = false, last = -1;
        sr.values.forEach((x, i) => { if (x === null || x === undefined) return; path += `${pen ? "L" : "M"}${X(i).toFixed(1)} ${Y(x).toFixed(1)}`; pen = true; last = i; });
        s.append(svg("path", { d: path, class: "bif-line", style: `stroke:${c}` }));
        if (last >= 0) ends.push({ y: Y(sr.values[last]!), text: short(sr.values[last]!), c });
      } else if (spec.kind === "stacked") {
        const w = Math.max(0.8, step * 0.82);
        let mid = 0, val: number | null = null;
        sr.values.forEach((x, i) => {
          if (!x) return;
          const a = x >= 0 ? tops[i] : bots[i], b = a + x;
          if (x >= 0) tops[i] = b; else bots[i] = b;
          s.append(svg("rect", { x: (X(i) - w / 2).toFixed(2), y: Math.min(Y(a), Y(b)).toFixed(2), width: w.toFixed(2), height: Math.max(0.4, Math.abs(Y(a) - Y(b))).toFixed(2), style: `fill:${c}` }));
          mid = (Y(a) + Y(b)) / 2;
          val = x;
        });
        if (val !== null) ends.push({ y: mid, text: short(val), c });
      } else {
        const g = Math.max(0.8, (step * 0.84) / spec.series.length);
        let last: number | null = null;
        sr.values.forEach((x, i) => {
          if (x === null || x === undefined) return;
          s.append(svg("rect", { x: (X(i) - (g * spec.series.length) / 2 + g * k).toFixed(2), y: Math.min(Y(0), Y(x)).toFixed(2), width: Math.max(0.6, g * 0.92).toFixed(2), height: Math.max(0.4, Math.abs(Y(0) - Y(x))).toFixed(2), style: `fill:${c}` }));
          last = x;
        });
        if (last !== null) ends.push({ y: Y(last), text: short(last), c });
      }
    });
    // the last values at the right, kept apart
    ends.sort((a, b) => a.y - b.y);
    for (let i = 1; i < ends.length; i++) ends[i].y = Math.max(ends[i].y, ends[i - 1].y + 8.5);
    const over = ends.length ? ends[ends.length - 1].y - (P.t + ph) : 0;
    if (over > 0) for (const e of ends) e.y -= over;
    for (const e of ends) s.append(svg("text", { x: W - P.r + 3, y: e.y + 3, class: "bif-end", style: `fill:${e.c}` }, e.text));
    if (spec.foot) s.append(svg("text", { x: 3, y: H - 2.5, class: "bif-foot" }, spec.foot));
    const cross = svg("line", { x1: 0, x2: 0, y1: P.t, y2: P.t + ph, class: "bif-cross", visibility: "hidden" });
    s.append(cross);
    s.addEventListener("pointermove", (e) => {
      const r = s.getBoundingClientRect();
      const px = ((e.clientX - r.left) / (r.width || 1)) * W - P.l;
      const i = Math.max(0, Math.min(n - 1, spec.kind === "line" ? Math.round((px / pw) * (n - 1)) : Math.floor(px / step)));
      cross.setAttribute("x1", String(X(i)));
      cross.setAttribute("x2", String(X(i)));
      cross.setAttribute("visibility", "visible");
      readout(i);
    });
    s.addEventListener("pointerleave", () => { cross.setAttribute("visibility", "hidden"); plain(); });
    box.replaceChildren(s);
  };
  let width = 0, shown = false;
  const ro = new ResizeObserver((es) => {
    if (box.isConnected) shown = true;
    else if (shown) { ro.disconnect(); return; } // the page moved on
    const w = Math.round(es[0].contentRect.width);
    if (w > 40 && Math.abs(w - width) > 1) { width = w; draw(w); }
  });
  ro.observe(box);
  v.onDispose(() => ro.disconnect());
  return host;
}

// ------------------------------------------------------------------ the data library's chart

export interface LineIn { id: string; points: Pt[] }
/** A line chart whose series can be replaced; colours in the order given. */
export function linesChart(v: View, box: HTMLElement): { set: (lines: LineIn[], digits: number) => void } {
  const chart = makeChart(v, box);
  let drawn: ISeriesApi<"Line">[] = [];
  const day = (d: string) => (d.length >= 10 ? d.slice(0, 10) : d.length === 7 ? `${d}-01` : `${d}-01-01`) as Time;
  v.onDispose(onThemeChange(() => { const c = seriesColors(); drawn.forEach((s, i) => { try { s.applyOptions({ color: c[i % c.length] }); } catch { /* chart removed */ } }); }));
  return {
    set: (lines, digits) => {
      for (const s of drawn) chart.removeSeries(s);
      const c = seriesColors();
      drawn = lines.map((l, i) => {
        const s = chart.addSeries(LineSeries, { color: c[i % c.length], lineWidth: 2, priceLineVisible: false, priceFormat: { type: "price", precision: digits, minMove: 10 ** -digits } });
        const seen = new Map<string, number>();
        for (const [d, x] of l.points) seen.set(day(d) as string, x);
        s.setData([...seen.entries()].sort((a, b) => (a[0] < b[0] ? -1 : 1)).map(([time, value]) => ({ time: time as Time, value })));
        return s;
      });
      chart.timeScale().fitContent();
    },
  };
}
