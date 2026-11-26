// BNEF's charts: one SVG renderer for lines, stacked areas and stacked bars, drawn with the theme's tokens (CSS variables, so a
// theme change needs no redraw), redrawn when its box changes width, with a readout under the pointer.
import { num, t } from "../format";
import type { View } from "../types";
import { el } from "../ui";
import { stack, ticks, unionDates } from "./bnef-core";

export interface ChartLine { key: string; label: [string, string]; points: [string, number][]; dashed?: boolean }
export interface ChartSpec {
  kind: "line" | "stack" | "bar";
  lines: ChartLine[];
  unit: string;
  digits: number;
  freq: "A" | "M" | "W" | "D" | "H";
  /** Small figure: no legend, two ticks per axis. */
  compact?: boolean;
  height: number;
  /** Text drawn inside the figure at its foot (the source, for the compact figure). */
  foot?: string;
}

const NS = "http://www.w3.org/2000/svg";
// a source keeps its colour on every chart; everything else takes the series palette in order
const FIXED: Record<string, number | "muted" | "accent"> = {
  Hydro: 4, Hydropower: 4, hydro: 4, "Small Hydropower": 6, Wind: 6, wind: 6, "Wind Energy": 6, "Onshore wind": 6, "Offshore wind": 4, Solar: 2, solar: 2,
  "Solar Energy": 2, "Solar photovoltaic": 2, Bioenergy: 3, Biofuels: 3, "Liquid Biofuels": 3, biomass: 3, Nuclear: 7, nuclear: 7, Gas: 8, thermal: 8,
  Oil: 5, Coal: "muted", "Other fossil": "muted", "Other renewables": 1, small_hydro: 6, ENE: 8, CNF: 4, REL: 5, OTHER: "muted",
};
export function lineColor(key: string, i: number): string {
  const f = FIXED[key];
  return f === "muted" ? "var(--text-muted)" : typeof f === "number" ? `var(--series-${f})` : `var(--series-${(i % 8) + 1})`;
}
const lab = (l: ChartLine) => t(l.label[0], l.label[1]);

function svg<K extends keyof SVGElementTagNameMap>(tag: K, attrs: Record<string, string | number>, text?: string): SVGElementTagNameMap[K] {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
  if (text !== undefined) e.textContent = text;
  return e;
}

/** A date as the axis or the readout prints it, for the frequency of the series. */
export function dateText(d: string, freq: ChartSpec["freq"]): string {
  if (freq === "A") return d.slice(0, 4);
  if (freq === "M") return `${d.slice(5, 7)}/${d.slice(0, 4)}`;
  if (freq === "H") return d;
  return `${d.slice(8, 10)}/${d.slice(5, 7)}/${d.slice(2, 4)}`;
}

export function chart(v: View, spec: ChartSpec): HTMLElement {
  const host = el("div", { class: `bnc${spec.compact ? " compact" : ""}` });
  const box = el("div", { class: "bnc-box", style: { height: `${spec.height}px` } });
  const read = el("div", { class: "bnc-read" });
  const hidden = new Set<string>();
  const dates = unionDates(spec.lines);
  if (!dates.length) {
    host.append(el("div", { class: "bnc-none" }, t("Sem dados", "No data")));
    return host;
  }
  const colors = new Map(spec.lines.map((l, i) => [l.key, lineColor(l.key, i)]));
  const legend = el("div", { class: "bnc-legend" });
  const values = new Map(spec.lines.map((l) => [l.key, new Map(l.points)]));

  const readout = (i: number) => {
    const d = dates[i];
    const on = spec.lines.filter((l) => !hidden.has(l.key));
    const total = spec.kind === "line" ? null : on.reduce((s, l) => s + (values.get(l.key)!.get(d) ?? 0), 0);
    read.replaceChildren(el("b", {}, dateText(d, spec.freq)),
      ...on.map((l) => {
        const x = values.get(l.key)!.get(d);
        return el("span", {}, el("i", { style: { background: colors.get(l.key)! } }), on.length > 1 ? `${lab(l)} ` : "", x == null ? "—" : num(x, spec.digits));
      }),
      total !== null && on.length > 1 ? el("span", {}, `Total ${num(total, spec.digits)}`) : "", el("span", { class: "bnc-u" }, spec.unit));
  };

  const draw = (W: number) => {
    const H = spec.height, small = !!spec.compact;
    const pad = { l: small ? 24 : 46, r: small ? 4 : 10, t: 6, b: (small ? 13 : 17) + (spec.foot ? 10 : 0) };
    const pw = Math.max(20, W - pad.l - pad.r), ph = H - pad.t - pad.b;
    const on = spec.lines.filter((l) => !hidden.has(l.key));
    const bands = spec.kind === "line" ? [] : stack(on, dates);
    const all = spec.kind === "line" ? on.flatMap((l) => l.points.map((p) => p[1])) : bands.flatMap((b) => b.flatMap((x) => [x.lo, x.hi]));
    let lo = Math.min(...all), hi = Math.max(...all);
    if (!all.length) { lo = 0; hi = 1; }
    if (spec.kind !== "line" || (lo > 0 && lo < hi * 0.6)) lo = Math.min(0, lo);
    const yt = ticks(lo, hi, small ? 2 : 5);
    const y0 = Math.min(yt[0], lo), y1 = Math.max(yt[yt.length - 1], hi);
    const Y = (x: number) => pad.t + ph - ((x - y0) / (y1 - y0 || 1)) * ph;
    const step = pw / dates.length;
    const at = new Map(dates.map((d, i) => [d, i]));
    const X = (i: number) => (spec.kind === "bar" ? pad.l + step * (i + 0.5) : pad.l + (dates.length > 1 ? (i / (dates.length - 1)) * pw : pw / 2));
    const s = svg("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, class: "bnc-svg", role: "img" });
    const gap = yt.length > 1 ? Math.abs(yt[1] - yt[0]) : 1;
    const dec = [0, 1, 2, 3].find((d) => Math.abs(gap * 10 ** d - Math.round(gap * 10 ** d)) < 1e-6) ?? 3;
    for (const k of yt) {
      s.append(svg("line", { x1: pad.l, x2: W - pad.r, y1: Y(k), y2: Y(k), class: k === 0 ? "bnc-zero" : "bnc-grid" }));
      s.append(svg("text", { x: pad.l - 4, y: Y(k) + 3, class: "bnc-ax", "text-anchor": "end" }, num(k, dec)));
    }
    const want = Math.max(2, Math.floor(pw / (small ? 60 : 78)));
    const every = Math.max(1, Math.ceil((dates.length - 1) / want));
    for (let i = dates.length - 1; i >= 0; i -= every) {
      const x = X(i);
      s.append(svg("text", { x, y: pad.t + ph + 11, class: "bnc-ax", "text-anchor": x > W - 26 ? "end" : x < pad.l + 12 ? "start" : "middle" }, dateText(dates[i], spec.freq)));
    }
    if (spec.foot) s.append(svg("text", { x: 3, y: H - 3, class: "bnc-foot" }, spec.foot));
    on.forEach((l, li) => {
      const c = colors.get(l.key)!;
      if (spec.kind === "line") {
        let path = "";
        for (const [d, x] of l.points) { const i = at.get(d)!; path += `${path ? "L" : "M"}${X(i).toFixed(1)} ${Y(x).toFixed(1)}`; }
        s.append(svg("path", { d: path, class: "bnc-line", style: `stroke:${c}${l.dashed ? ";stroke-dasharray:4 3" : ""}` }));
        if (l.points.length === 1) s.append(svg("circle", { cx: X(at.get(l.points[0][0])!), cy: Y(l.points[0][1]), r: 2.5, style: `fill:${c}` }));
      } else if (spec.kind === "stack") {
        const b = bands[li];
        const up = b.map((x, i) => `${i ? "L" : "M"}${X(i).toFixed(1)} ${Y(x.hi).toFixed(1)}`).join("");
        const down = b.map((x, i) => `L${X(i).toFixed(1)} ${Y(x.lo).toFixed(1)}`).reverse().join("");
        s.append(svg("path", { d: `${up}${down}Z`, class: "bnc-area", style: `fill:${c}` }));
      } else {
        const w = Math.max(1, step * 0.76);
        bands[li].forEach((x, i) => {
          if (x.hi !== x.lo) s.append(svg("rect", { x: (X(i) - w / 2).toFixed(1), y: Y(x.hi).toFixed(1), width: w.toFixed(1), height: Math.max(0.5, Y(x.lo) - Y(x.hi)).toFixed(1), style: `fill:${c}` }));
        });
      }
    });
    const cross = svg("line", { x1: 0, x2: 0, y1: pad.t, y2: pad.t + ph, class: "bnc-cross" });
    cross.style.display = "none";
    s.append(cross);
    if (!small) {
      s.addEventListener("pointermove", (e) => {
        const r = s.getBoundingClientRect();
        const px = ((e.clientX - r.left) / (r.width || 1)) * W - pad.l;
        const i = Math.max(0, Math.min(dates.length - 1, spec.kind === "bar" ? Math.floor(px / step) : Math.round((px / pw) * (dates.length - 1))));
        cross.style.display = "";
        cross.setAttribute("x1", String(X(i)));
        cross.setAttribute("x2", String(X(i)));
        readout(i);
      });
      s.addEventListener("pointerleave", () => { cross.style.display = "none"; readout(dates.length - 1); });
    }
    box.replaceChildren(s);
  };

  let width = 0;
  const paint = () => { if (width > 0) draw(width); };
  if (spec.lines.length > 1 && !spec.compact) {
    const paintLegend = () => legend.replaceChildren(...spec.lines.map((l) => el("button", {
      type: "button", class: `bnc-key${hidden.has(l.key) ? " off" : ""}`, title: t("Mostrar ou ocultar", "Show or hide"),
      onclick: () => {
        if (hidden.has(l.key)) hidden.delete(l.key); else if (hidden.size < spec.lines.length - 1) hidden.add(l.key);
        paintLegend(); paint(); readout(dates.length - 1);
      },
    }, el("i", { style: { background: colors.get(l.key)! } }), lab(l))));
    paintLegend();
    host.append(legend);
  }
  host.append(box);
  if (!spec.compact) { host.append(read); readout(dates.length - 1); }
  let shown = false;
  const ro = new ResizeObserver((es) => {
    if (box.isConnected) shown = true; else if (shown) { ro.disconnect(); return; } // the page moved on
    const w = Math.round(es[0].contentRect.width);
    if (w > 0 && Math.abs(w - width) > 1) { width = w; paint(); }
  });
  ro.observe(box);
  v.onDispose(() => ro.disconnect());
  return host;
}
