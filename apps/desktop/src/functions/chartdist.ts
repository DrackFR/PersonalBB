// Distribution profile of CHART (tail DIST): a frequency histogram of the visible values of a series with the Gaussian
// normal curve over it, docked at the right edge of the series' own pane (the price pane or any stacked sub-pane, as the
// terminal draws it next to a P/E or a ratio), with the mean, the current value's bar and a μ / Z badge.
// Two halves: computeDistribution() is pure maths (no DOM, tested in Node); attachDistributionProfile() paints it on a
// canvas over the chart, from the same visible range as the deviation lines of rangeDeviation (studies.ts).
import type { IChartApi, ISeriesApi, SeriesType, Time } from "lightweight-charts";
import { cssVar, onThemeChange, withAlpha } from "../design/theme";
import { t } from "../format";

export interface DistBin { lo: number; hi: number; mid: number; count: number }
export interface DistStats {
  count: number; mean: number; sigma: number; min: number; max: number;
  /** The last value of the sample (the one the chart ends on); null when it is not finite. */
  current: number | null;
  /** (current − mean) / sigma; null without a current value or without spread. */
  zScore: number | null;
  /** Share of the sample at or below the current value, 0–100 (ties count half). */
  percentile: number | null;
  bins: DistBin[]; maxCount: number;
  /** The normal curve over [min, max]: `density` is the expected count per bin (same scale as the bars). */
  gaussian: { y: number; density: number }[];
  /** mean ± factor·sigma: each factor gives a +factor and a −factor row, in this order (+1, −1, +2, −2…). */
  bands: { factor: number; value: number }[];
}

const GAUSS_POINTS = 64;

/** Histogram + normal curve of `values` (population sigma, like rangeDeviation); null with fewer than 2 finite values or
 *  no spread at all (there is nothing to draw). The last finite value is the "current" one. */
export function computeDistribution(values: number[], numBins = 24, factors: number[] = [1, 2]): DistStats | null {
  const xs = values.filter((x) => typeof x === "number" && Number.isFinite(x));
  const count = xs.length;
  if (count < 2) return null;
  let mean = 0, sq = 0, min = Infinity, max = -Infinity;
  xs.forEach((x, i) => {
    const d = x - mean;
    mean += d / (i + 1);
    sq += d * (x - mean);
    if (x < min) min = x;
    if (x > max) max = x;
  });
  const sigma = Math.sqrt(Math.max(0, sq / count));
  if (!(max > min)) return null;
  const n = Math.max(2, Math.min(200, Math.floor(numBins) || 24));
  const width = (max - min) / n;
  const bins: DistBin[] = Array.from({ length: n }, (_, i) => ({ lo: min + i * width, hi: i === n - 1 ? max : min + (i + 1) * width, mid: min + (i + 0.5) * width, count: 0 }));
  for (const x of xs) bins[Math.min(n - 1, Math.floor((x - min) / width))].count++;
  const maxCount = Math.max(...bins.map((b) => b.count));
  const current = xs[count - 1];
  let below = 0, equal = 0;
  for (const x of xs) { if (x < current) below++; else if (x === current) equal++; }
  const gaussian: { y: number; density: number }[] = [];
  if (sigma > 0) {
    for (let i = 0; i < GAUSS_POINTS; i++) {
      const y = min + ((max - min) * i) / (GAUSS_POINTS - 1);
      const z = (y - mean) / sigma;
      gaussian.push({ y, density: (count * width * Math.exp(-0.5 * z * z)) / (sigma * Math.sqrt(2 * Math.PI)) });
    }
  }
  return {
    count, mean, sigma, min, max, current,
    zScore: sigma > 0 ? (current - mean) / sigma : null,
    percentile: ((below + equal / 2) / count) * 100,
    bins, maxCount, gaussian,
    bands: factors.filter((f) => Number.isFinite(f) && f > 0).flatMap((f) => [{ factor: f, value: mean + f * sigma }, { factor: -f, value: mean - f * sigma }]),
  };
}

/** A chart time as a comparable number (UTC seconds; a business day object or "YYYY-MM-DD" included). */
export function timeKey(x: Time): number {
  if (typeof x === "number") return x;
  if (typeof x === "string") return Date.parse(x) / 1000;
  return Date.UTC(x.year, x.month - 1, x.day) / 1000;
}

const num = (x: number) => { const a = Math.abs(x); return a >= 1000 ? x.toFixed(0) : a >= 100 ? x.toFixed(1) : a >= 10 ? x.toFixed(2) : x.toFixed(3); };
const signed = (x: number) => `${x >= 0 ? "+" : "−"}${Math.abs(x).toFixed(1)}`;

const STRIP_W = 78;
const FOOT_H = 14;

/** Paints the distribution of the series' visible points in a strip at the right edge of the series' pane. Redraws on
 *  scrolling / zooming, a resize and a theme change; call redraw() after the data changes. dispose() removes it all. */
export function attachDistributionProfile(
  chart: IChartApi,
  series: ISeriesApi<SeriesType>,
  wrap: HTMLElement,
  points: () => { time: Time; value: number }[],
  opts: { color: string; factors: number[]; bins?: number; showStats?: boolean; separate?: boolean },
): { redraw(): void; dispose(): void } {
  const canvas = document.createElement("canvas");
  canvas.className = "dist-profile";
  canvas.setAttribute("aria-hidden", "true");
  canvas.style.cssText = "position:absolute;pointer-events:none;z-index:3;display:none";
  if (getComputedStyle(wrap).position === "static") wrap.style.position = "relative";
  wrap.append(canvas);
  const table = document.createElement("details");
  table.className = "gp-hist-table";
  const summary = document.createElement("summary");
  summary.textContent = t("Faixas", "Bins");
  const rows = document.createElement("table");
  table.append(summary, rows);
  if (opts.showStats) wrap.append(table);
  let alive = true;

  /** Where the series' pane sits inside `wrap`: the pane's own element when there is one (it stacks every pane and
   *  separator exactly), else the heights of the panes above it. */
  function paneBox(): { top: number; height: number } | null {
    const pane = series.getPane();
    const origin = wrap.getBoundingClientRect();
    const node = pane.getHTMLElement();
    if (node) {
      const r = node.getBoundingClientRect();
      if (r.height > 0) return { top: r.top - origin.top, height: r.height };
    }
    const panes = chart.panes(), idx = pane.paneIndex();
    const chartTop = chart.chartElement().getBoundingClientRect().top - origin.top;
    let top = chartTop;
    for (let i = 0; i < idx; i++) top += panes[i].getHeight() + 1;
    return { top, height: pane.getHeight() };
  }

  function draw() {
    if (!alive) return;
    table.hidden = true;
    const box = paneBox();
    const plot = chart.paneSize(series.getPane().paneIndex());
    if (!box || box.height < 40 || plot.width < 160) { canvas.style.display = "none"; return; }
    const range = chart.timeScale().getVisibleRange();
    const from = range ? timeKey(range.from) : -Infinity, to = range ? timeKey(range.to) : Infinity;
    const vals = points().filter((p) => Number.isFinite(p.value) && timeKey(p.time) >= from && timeKey(p.time) <= to).map((p) => p.value);
    const d = computeDistribution(vals, opts.bins ?? 24, opts.factors);
    if (!d) { canvas.style.display = "none"; return; }

    const origin = wrap.getBoundingClientRect();
    const chartLeft = chart.chartElement().getBoundingClientRect().left - origin.left;
    const leftAxis = chart.priceScale("left").options().visible ? chart.priceScale("left").width() : 0;
    const w = Math.min(STRIP_W, Math.floor(plot.width * 0.35)), h = Math.floor(box.height);
    const left = chartLeft + leftAxis + plot.width - w;
    if (opts.separate && chart.timeScale().options().rightOffsetPixels !== w) chart.timeScale().applyOptions({ rightOffsetPixels: w });
    const dpr = window.devicePixelRatio || 1;
    canvas.style.display = "block";
    canvas.style.left = `${left}px`;
    canvas.style.top = `${box.top}px`;
    canvas.style.width = `${w}px`;
    canvas.style.height = `${h}px`;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) { canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr); }
    const g = canvas.getContext("2d");
    if (!g) return;
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, h);

    const ink = cssVar("--chart-line", "#d0d0d0"), axis = cssVar("--chart-axis", "#888888"), bg = cssVar("--chart-bg", "#000000");
    const mono = cssVar("--mono") || "monospace";
    const right = w - 2, maxLen = w - 6;
    const bottom = h - FOOT_H;
    const scaleMax = Math.max(d.maxCount, ...d.gaussian.map((p) => p.density)) || 1;
    const px = (n: number) => (n / scaleMax) * maxLen;
    const yOf = (price: number) => series.priceToCoordinate(price);

    // A faint backing so the bars read over the grid and the lines of the pane.
    g.fillStyle = withAlpha(bg, opts.separate ? 1 : 0.45);
    g.fillRect(0, 0, w, h);

    for (const b of d.bins) {
      if (!b.count) continue;
      const y1 = yOf(b.hi), y2 = yOf(b.lo);
      if (y1 === null || y2 === null) continue;
      const hit = d.current !== null && d.current >= b.lo && (d.current < b.hi || b === d.bins[d.bins.length - 1]);
      const yy = Math.min(y1, y2), hh = Math.max(1, Math.abs(y2 - y1) - 1);
      if (yy > bottom || yy + hh < 0) continue;
      g.fillStyle = withAlpha(opts.color, hit ? 0.95 : 0.55);
      g.fillRect(right - px(b.count), yy, px(b.count), hh);
    }

    // Mean: dash-dot across the strip.
    const ym = yOf(d.mean);
    if (ym !== null && ym >= 0 && ym <= bottom) {
      g.save();
      g.strokeStyle = ink; g.lineWidth = 1; g.setLineDash([5, 2, 1, 2]);
      g.beginPath(); g.moveTo(0, Math.round(ym) + 0.5); g.lineTo(w, Math.round(ym) + 0.5); g.stroke();
      g.restore();
    }

    // The normal curve.
    if (d.gaussian.length) {
      g.save();
      g.strokeStyle = ink; g.lineWidth = 1.5; g.lineJoin = "round";
      g.beginPath();
      let started = false;
      for (const p of d.gaussian) {
        const y = yOf(p.y);
        if (y === null) continue;
        const x = right - px(p.density);
        if (started) g.lineTo(x, y); else { g.moveTo(x, y); started = true; }
      }
      g.stroke();
      g.restore();
    }

    // Frequency scale along the bottom: 0, middle, max.
    g.font = `9px ${mono}`; g.textBaseline = "alphabetic"; g.fillStyle = axis; g.strokeStyle = withAlpha(axis, 0.6); g.lineWidth = 1;
    g.beginPath(); g.moveTo(right - maxLen * (d.maxCount / scaleMax), bottom + 0.5); g.lineTo(right, bottom + 0.5); g.stroke();
    const ticks: [number, string][] = [[0, "0"], [d.maxCount / 2, String(Math.round(d.maxCount / 2))], [d.maxCount, String(d.maxCount)]];
    for (const [v, label] of ticks) {
      const x = right - px(v);
      g.beginPath(); g.moveTo(x + 0.5, bottom); g.lineTo(x + 0.5, bottom + 3); g.stroke();
      g.textAlign = v === 0 ? "right" : v === d.maxCount ? "left" : "center";
      g.fillText(label, v === 0 ? right : x, h - 2);
    }

    // Stats badge.
    if (opts.showStats) {
      table.hidden = false;
      table.style.top = box.top + 18 + "px";
      table.style.right = Math.max(0, origin.width - left - w) + "px";
      rows.replaceChildren(...[ [t("De", "From"), t("Até", "To"), "N"], ...d.bins.map((b) => [num(b.lo), num(b.hi), String(b.count)]) ].map((values, i) => {
        const tr = document.createElement("tr");
        for (const value of values) {
          const cell = document.createElement(i ? "td" : "th");
          cell.textContent = value;
          tr.append(cell);
        }
        return tr;
      }));
    }
    if (opts.showStats !== false) {
      const label = `μ ${num(d.mean)}${d.zScore !== null ? ` · Z ${signed(d.zScore)}` : ""}`;
      g.font = `10px ${mono}`;
      const tw = g.measureText(label).width + 8;
      g.fillStyle = withAlpha(bg, 0.8); g.fillRect(right - tw + 2, 1, tw, 12);
      g.fillStyle = ink; g.textAlign = "right"; g.textBaseline = "middle";
      g.fillText(label, right - 2, 7.5);
      canvas.title = t(`Distribuição: ${d.count} pontos · média ${num(d.mean)} · σ ${num(d.sigma)}${d.percentile !== null ? ` · percentil ${d.percentile.toFixed(0)}` : ""}`,
        `Distribution: ${d.count} points · mean ${num(d.mean)} · σ ${num(d.sigma)}${d.percentile !== null ? ` · percentile ${d.percentile.toFixed(0)}` : ""}`);
    }
  }

  const redraw = () => { try { draw(); } catch { /* chart or series already removed */ } };
  chart.timeScale().subscribeVisibleLogicalRangeChange(redraw);
  chart.timeScale().subscribeSizeChange(redraw);
  const ro = new ResizeObserver(redraw);
  ro.observe(wrap);
  const stopTheme = onThemeChange(redraw);
  redraw();
  return {
    redraw,
    dispose() {
      alive = false;
      try { chart.timeScale().unsubscribeVisibleLogicalRangeChange(redraw); chart.timeScale().unsubscribeSizeChange(redraw); } catch { /* chart removed */ }
      ro.disconnect();
      stopTheme();
      table.remove();
      canvas.remove();
    },
  };
}
