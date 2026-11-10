// Category charts (no register: a helper module) for AUCT, OPTUS and VXC: stacked bars and lines over labelled x
// positions (maturity months, contracts, strikes) — what the time-based lightweight-charts cannot show. SVG drawn at
// the box's real width (redrawn on resize), colours from theme tokens only.
import "./catchart.css";
import { el } from "../ui";

const SVGNS = "http://www.w3.org/2000/svg";
function s(tag: string, attrs: Record<string, string | number>, text?: string): SVGElement {
  const e = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
  if (text != null) e.textContent = text;
  return e;
}

/** A theme token ("var(--bb-amber)") as the colour it resolves to now — canvas charts (lightweight-charts) cannot
 *  read CSS variables. Plain colours pass through. */
export function tokenColor(c: string): string {
  const m = /^var\((--[\w-]+)\)$/.exec(c.trim());
  return m ? getComputedStyle(document.documentElement).getPropertyValue(m[1]).trim() || "#888" : c;
}

export interface CatSeries {
  name: string;
  color: string;
  values: (number | null)[];
  /** "bar" stacks with the other bar series; "line" draws over them; "dot" marks points only. */
  kind?: "bar" | "line" | "dot";
  dash?: string;
}

/** Bars (stacked) and lines over category labels. `marker` draws a dashed vertical line at a fractional x index
 *  (e.g. the spot between two strikes). */
export function catChart(labels: string[], series: CatSeries[], fmt: (v: number) => string,
                         opts: { height?: number; marker?: { at: number; label: string } | null; zero?: boolean } = {}): HTMLElement {
  const h = opts.height ?? 200;
  const box = el("div", { class: "cc-box", style: { height: `${h}px` } });
  const legend = el("div", { class: "cc-legend" }, ...series.map((x) =>
    el("span", {}, el("i", { class: x.kind === "bar" ? "bar" : "", style: { background: x.color } }), x.name)));
  let last = 0;
  const paint = () => {
    const w = Math.round(box.clientWidth);
    if (!w || w === last) return;
    last = w;
    box.replaceChildren(draw(labels, series, fmt, w, h, opts));
  };
  new ResizeObserver(() => { if (box.isConnected) paint(); }).observe(box);
  requestAnimationFrame(paint);
  return el("div", { class: "cc-wrap" }, legend, box);
}

function draw(labels: string[], series: CatSeries[], fmt: (v: number) => string, W: number, H: number,
              opts: { marker?: { at: number; label: string } | null; zero?: boolean }): SVGElement {
  const L = 52, R = 10, T = 8, B = 20;
  const root = s("svg", { class: "cc-svg", width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img" });
  const n = labels.length;
  if (!n) return root;
  const bars = series.filter((x) => x.kind === "bar");
  const stackTop = labels.map((_, i) => bars.reduce((a, b) => a + Math.max(0, b.values[i] ?? 0), 0));
  const vals = [...series.filter((x) => x.kind !== "bar").flatMap((x) => x.values), ...(bars.length ? stackTop : [])]
    .filter((v): v is number => v != null && Number.isFinite(v));
  if (!vals.length) return root;
  let lo = Math.min(...vals), hi = Math.max(...vals);
  if (bars.length || opts.zero) lo = Math.min(0, lo);
  if (lo === hi) { lo -= 1; hi += 1; }
  const pad = (hi - lo) * 0.06;
  hi += pad;
  if (!(bars.length || opts.zero) || lo < 0) lo -= pad;
  const slot = (W - L - R) / n;
  const X = (i: number) => L + slot * (i + 0.5);
  const Y = (v: number) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  for (let k = 0; k <= 4; k++) {
    const v = lo + ((hi - lo) * k) / 4;
    root.append(s("line", { x1: L, x2: W - R, y1: Y(v), y2: Y(v), class: "grid" }));
    root.append(s("text", { x: L - 4, y: Y(v) + 3, "text-anchor": "end", class: "axis" }, fmt(v)));
  }
  const every = Math.max(1, Math.ceil(n / Math.max(1, Math.floor((W - L - R) / 46))));
  labels.forEach((lab, i) => {
    if (i % every === 0) root.append(s("text", { x: X(i), y: H - 5, "text-anchor": "middle", class: "axis" }, lab));
  });
  const bw = Math.max(1, Math.min(28, slot * 0.7));
  labels.forEach((lab, i) => {
    let base = 0;
    for (const b of bars) {
      const v = b.values[i];
      if (v == null || !(v > 0)) continue;
      const y0 = Y(base), y1 = Y(base + v);
      const r = s("rect", { x: X(i) - bw / 2, y: y1, width: bw, height: Math.max(0.5, y0 - y1), style: `fill:${b.color}` });
      r.append(s("title", {}, `${lab} · ${b.name}: ${fmt(v)}`));
      root.append(r);
      base += v;
    }
  });
  for (const l of series.filter((x) => x.kind !== "bar")) {
    let d = "", pen = false;
    l.values.forEach((v, i) => {
      if (v == null || !Number.isFinite(v)) { pen = false; return; }
      d += `${pen ? "L" : "M"}${X(i).toFixed(1)},${Y(v).toFixed(1)}`;
      pen = true;
      if (l.kind === "dot" || n <= 40) {
        const c = s("circle", { cx: X(i), cy: Y(v), r: l.kind === "dot" ? 2.5 : 2, style: `fill:${l.color}` });
        c.append(s("title", {}, `${labels[i]} · ${l.name}: ${fmt(v)}`));
        root.append(c);
      }
    });
    if (l.kind !== "dot") root.append(s("path", { d, fill: "none", style: `stroke:${l.color}`, "stroke-width": 1.6, ...(l.dash ? { "stroke-dasharray": l.dash } : {}) }));
  }
  if (lo < 0 && hi > 0) root.append(s("line", { x1: L, x2: W - R, y1: Y(0), y2: Y(0), class: "zero" }));
  const m = opts.marker;
  if (m && Number.isFinite(m.at)) {
    const x = L + slot * (m.at + 0.5);
    root.append(s("line", { x1: x, x2: x, y1: T, y2: H - B, class: "marker" }));
    root.append(s("text", { x: x + 3, y: T + 9, class: "axis" }, m.label));
  }
  return root;
}
