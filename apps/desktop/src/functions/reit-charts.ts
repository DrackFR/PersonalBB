// SVG charts of the REIT screens (reit.ts, reitbr.ts): lines, grouped bars and diverging bars. One axis each, a legend for
// two series or more, a hover tooltip per column, missing values left out (never drawn as zero). Tokens only.
import { t } from "../format";
import { el } from "../ui";

const NS = "http://www.w3.org/2000/svg";
function mk(tag: string, attrs: Record<string, string | number>, text?: string): SVGElement {
  const n = document.createElementNS(NS, tag) as SVGElement;
  for (const [k, x] of Object.entries(attrs)) n.setAttribute(k, String(x));
  if (text != null) n.textContent = text;
  return n;
}

export interface Series { name: string; values: (number | null)[]; color: string }
/** The two categorical colours of these screens: validated as a pair on both themes (blue, orange). */
export const C1 = "var(--series-4)", C2 = "var(--series-8)";

const PAD_L = 52, PAD_R = 6, PAD_T = 8, PAD_B = 18;

function frame(W: number, H: number, lo: number, hi: number, fmt: (x: number) => string, label: string) {
  const svg = mk("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", "aria-label": label }) as SVGSVGElement;
  const span = hi - lo || 1;
  const y = (v: number) => PAD_T + ((hi - v) / span) * (H - PAD_T - PAD_B);
  for (const g of [...new Set([hi, lo <= 0 && hi >= 0 ? 0 : hi, lo])]) {
    svg.append(mk("line", { x1: PAD_L, x2: W - PAD_R, y1: y(g), y2: y(g), class: g === 0 ? "reit-zero" : "reit-gridline" }),
      mk("text", { x: PAD_L - 4, y: y(g) + 3, "text-anchor": "end" }, fmt(g)));
  }
  return { svg, y };
}

const legend = (series: { name: string; color: string }[]) => el("div", { class: "reit-legend" }, series.map((s) => {
  const sq = el("i", { "aria-hidden": "true" });
  sq.style.background = s.color;
  return el("span", {}, sq, s.name);
}));

const box = (title: string, svg: SVGElement, series: Series[]) =>
  el("figure", { class: "reit-chart" }, el("figcaption", {}, title), series.length > 1 ? legend(series) : null, svg);

/** A column's hover target with every series' value at that x. */
function hit(x: number, w: number, H: number, head: string, series: Series[], i: number, fmt: (x: number) => string) {
  const r = mk("rect", { x, y: PAD_T, width: Math.max(1, w), height: H - PAD_T - PAD_B, class: "reit-hit" });
  r.append(mk("title", {}, [head, ...series.map((s) => `${s.name}: ${s.values[i] == null ? t("sem dado", "no data") : fmt(s.values[i]!)}`)].join("\n")));
  return r;
}

const values = (series: Series[]) => series.flatMap((s) => s.values).filter((x): x is number => x != null && Number.isFinite(x));

/** Lines over the same dates; a null breaks its line. Returns null with fewer than two points in every series. */
export function lines(title: string, labels: string[], series: Series[], fmt: (x: number) => string, o: { height?: number; ref?: number } = {}): HTMLElement | null {
  const all = values(series);
  if (!series.some((s) => values([s]).length > 1)) return null;
  const W = 640, H = o.height ?? 150;
  const lo = Math.min(...all, o.ref ?? Infinity), hi = Math.max(...all, o.ref ?? -Infinity);
  const { svg, y } = frame(W, H, lo, hi, fmt, title);
  const n = labels.length, x = (i: number) => PAD_L + (i / Math.max(n - 1, 1)) * (W - PAD_L - PAD_R);
  if (o.ref != null) svg.append(mk("line", { x1: PAD_L, x2: W - PAD_R, y1: y(o.ref), y2: y(o.ref), class: "reit-ref" }));
  for (const s of series) {
    let seg: string[] = [];
    const flush = () => {
      if (seg.length > 1) svg.append(mk("polyline", { points: seg.join(" "), class: "reit-line", style: `stroke:${s.color}` }));
      seg = [];
    };
    s.values.forEach((v, i) => (v == null ? flush() : seg.push(`${x(i).toFixed(1)},${y(v).toFixed(1)}`)));
    flush();
  }
  for (const i of n > 1 ? [0, n - 1] : [0]) svg.append(mk("text", { x: x(i), y: H - 4, "text-anchor": i === 0 ? "start" : "end" }, labels[i]));
  const step = (W - PAD_L - PAD_R) / Math.max(n - 1, 1);
  labels.forEach((l, i) => svg.append(hit(x(i) - step / 2, step, H, l, series, i, fmt)));
  return box(title, svg, series);
}

/** Side-by-side bars per label (FFO and distribution per quarter). */
export function groupedBars(title: string, labels: string[], series: Series[], fmt: (x: number) => string, o: { height?: number } = {}): HTMLElement | null {
  const all = values(series);
  if (!all.length) return null;
  const H = o.height ?? 160, bw = 14, group = series.length * (bw + 2) + 12;
  const W = PAD_L + PAD_R + labels.length * group;
  const { svg, y } = frame(W, H, Math.min(0, ...all), Math.max(0, ...all), fmt, title);
  labels.forEach((label, i) => {
    const x0 = PAD_L + i * group + 6;
    series.forEach((s, j) => {
      const v = s.values[i];
      if (v == null) return;
      svg.append(mk("rect", { x: x0 + j * (bw + 2), y: Math.min(y(v), y(0)), width: bw, height: Math.max(1, Math.abs(y(v) - y(0))), style: `fill:${s.color}` }));
    });
    svg.append(mk("text", { x: x0 + (series.length * (bw + 2)) / 2, y: H - 4, "text-anchor": "middle" }, label),
      hit(x0 - 6, group, H, label, series, i, fmt));
  });
  return box(title, svg, series);
}

/** One bar per label around a zero line, positive and negative in the two categorical hues (polarity, not good/bad). */
export function divergingBars(title: string, rows: { label: string; value: number | null; tip: string }[], fmt: (x: number) => string): HTMLElement | null {
  const all = rows.map((r) => r.value).filter((x): x is number => x != null);
  if (!all.length) return null;
  const H = 160, group = 34, W = PAD_L + PAD_R + rows.length * group;
  const { svg, y } = frame(W, H, Math.min(0, ...all), Math.max(0, ...all), fmt, title);
  rows.forEach((r, i) => {
    const x = PAD_L + i * group + 6;
    const g = mk("g", {});
    g.append(mk("title", {}, r.tip));
    if (r.value != null) {
      g.append(mk("rect", { x, y: Math.min(y(r.value), y(0)), width: group - 12, height: Math.max(1, Math.abs(y(r.value) - y(0))), style: `fill:${r.value < 0 ? C2 : C1}` }));
    }
    g.append(mk("rect", { x: x - 6, y: PAD_T, width: group, height: H - PAD_T - PAD_B, class: "reit-hit" }),
      mk("text", { x: x + (group - 12) / 2, y: H - 4, "text-anchor": "middle" }, r.label));
    svg.append(g);
  });
  return box(title, svg, []);
}
