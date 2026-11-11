// Shared helpers of the macro / rates screens (macro.ts, macro2.ts, cycles.ts, ratesplus.ts, vintages.ts, tesouro.ts,
// futures.ts): theme-following SVG drawing, repainting of lightweight-charts after a theme change, and the segmented
// toolbar control. No register() here: a helper module (functions/index.ts).
import type { IChartApi } from "lightweight-charts";
import { cssVar, onThemeChange } from "../design/theme";
import type { View } from "../types";
import { el } from "../ui";
import "./macro.css";

export const SVG_NS = "http://www.w3.org/2000/svg";
/** Paint attributes written as inline style, so a token (`var(--up)`) follows the theme without a repaint. */
const PAINT = new Set(["fill", "stroke", "stop-color"]);

/** Sets the attributes of an SVG element; fill / stroke go to its style (they may hold `var(--token)`). */
export function svgAttrs(e: Element, attrs: Record<string, string | number | null | undefined>) {
  for (const [k, val] of Object.entries(attrs)) {
    if (val == null) continue;
    if (PAINT.has(k)) (e as SVGElement).style.setProperty(k, String(val));
    else e.setAttribute(k, String(val));
  }
  return e;
}

/** An <svg> with a viewBox (and fixed size when w/h are given) plus an `add` that appends themed children. */
export function svgBox(w: number, h: number, o: { cls?: string; fixed?: boolean } = {}) {
  const s = document.createElementNS(SVG_NS, "svg") as SVGSVGElement;
  s.setAttribute("viewBox", `0 0 ${w} ${h}`);
  if (o.fixed) { s.setAttribute("width", String(w)); s.setAttribute("height", String(h)); }
  if (o.cls) s.setAttribute("class", o.cls);
  const add = (tag: string, attrs: Record<string, string | number | null | undefined>, text?: string | null, parent: Element = s) => {
    const e = svgAttrs(document.createElementNS(SVG_NS, tag), attrs);
    if (text != null) e.textContent = text;
    parent.append(e);
    return e;
  };
  return { s, add };
}

/** Current value of a token ("--series-1"); `var(--x)` is accepted too. */
export const tok = (name: string) => cssVar(name.startsWith("var(") ? name.slice(4, -1) : name);
/** The n-th categorical series colour (0-based) as a CSS value for HTML / SVG styles. */
export const seriesVar = (i: number) => `var(--series-${(i % 8) + 1})`;

type Paintable = { applyOptions(o: { color: string }): void };

/** Keeps a makeChart() chart in the current theme: re-applies the base colours makeChart sets (charts.ts) and the
 *  colour of each [series or price line, token] pair whenever the theme or the colour-blind palette changes. */
export function themeChart(v: View, chart: IChartApi, parts: [Paintable, string][] = []) {
  const off = onThemeChange(() => {
    try {
      const border = tok("--border");
      chart.applyOptions({
        layout: { background: { color: tok("--bg-panel") }, textColor: tok("--text-secondary") },
        grid: { vertLines: { color: tok("--chart-grid") }, horzLines: { color: tok("--chart-grid") } },
        rightPriceScale: { borderColor: border }, leftPriceScale: { borderColor: border }, timeScale: { borderColor: border },
      });
      for (const [p, name] of parts) p.applyOptions({ color: tok(name) });
    } catch { /* chart already removed */ }
  });
  v.onDispose(off);
  return parts;
}

/** Segmented control (kit .seg): one button per choice, the current one .on. */
export function seg(items: { label: string; on: boolean; run: () => void; title?: string }[], cls = "") {
  return el("div", { class: `seg ${cls}`.trim(), role: "group" },
    ...items.map((i) => el("button", { class: i.on ? "on" : "", "aria-pressed": String(i.on), title: i.title, onclick: i.run }, i.label)));
}

/** Small fixed gap between toolbar groups (kit .tb-gap). */
export const tbGap = () => el("span", { class: "tb-gap" });

/** Inline legend swatch: a short line in `color` (solid / dashed / dotted). */
export const swatch = (color: string, style: "solid" | "dashed" | "dotted" = "solid") =>
  el("span", { class: "mk-sw", style: { borderTopColor: color, borderTopStyle: style } });
