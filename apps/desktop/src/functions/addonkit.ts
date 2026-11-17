// Shared pieces of the KRNS-family add-ons (REIA, ERA, ATLAS, PLUTO, THEMIS, ATHENA; no register: a helper module):
// the header strip with the family switcher, a skeleton, and a small multi-line SVG chart.
import { t } from "../format";
import type { View } from "../types";
import { el } from "../ui";

const SVGNS = "http://www.w3.org/2000/svg";
function s(tag: string, attrs: Record<string, string | number>, text?: string): SVGElement {
  const e = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
  if (text != null) e.textContent = text;
  return e;
}

/** The add-on's top strip: name, family tag, a one-line description. */
export function addonTop(name: string, desc: [string, string], ...right: (Node | null)[]): HTMLElement {
  return el("header", { class: "adn-top" }, el("span", { class: "adn-title" }, name), el("span", { class: "adn-brand" }, "KRNS AI"),
    el("span", { class: "adn-tag" }, t(...desc)), el("span", { class: "adn-fill" }), ...right.filter(Boolean));
}

/** The KRNS AI family, in the order of the KRNS menu. */
export const FAMILY = ["KRNS", "REIA", "ERA", "ATLAS", "PLUTO", "THEMIS", "ATHENA", "ARGOS", "CLIO", "PHEME", "MNEME", "DELPHI", "GAIA", "HERMES"] as const;

/** Switcher between the screens of the family (the right side of the top strip): the current one is marked, the others
 *  open in a tab of their own. */
export function familyNav(current: string, v: View): HTMLElement {
  return el("nav", { class: "seg sm adn-fam", "aria-label": "KRNS AI" },
    ...FAMILY.map((fn) => el("button", { type: "button", "aria-pressed": String(fn === current), title: fn === current ? "" : `${fn} <GO>`,
      onclick: () => { if (fn !== current) v.newTab?.({ fn, tails: [] }); } }, fn)));
}

export const skeleton =() => el("div", { class: "adn-skel" }, el("i", { style: { width: "80%" } }), el("i", { style: { width: "55%" } }), el("i", { style: { width: "68%" } }));

export interface Line { name: string; color: string; values: (number | null)[]; dash?: string; width?: number }

/** Lines over a shared x axis (labels = dates), y axis with 4 grid lines; values thinned to ≤ 500 points. Drawn at
 *  the box's real width (redrawn when it resizes), so the axis text is never stretched. */
export function lineChart(labels: string[], lines: Line[], fmt: (v: number) => string, h = 190): HTMLElement {
  const box = el("div", { class: "adn-chartbox", style: { height: `${h}px` } });
  let last = 0;
  const paint = () => {
    const w = Math.round(box.clientWidth);
    if (!w || w === last) return;
    last = w;
    box.replaceChildren(drawLines(labels, lines, fmt, w, h));
  };
  new ResizeObserver(() => { if (box.isConnected) paint(); }).observe(box);
  requestAnimationFrame(paint);
  return box;
}

function drawLines(labels: string[], lines: Line[], fmt: (v: number) => string, W: number, H: number): SVGElement {
  const L = 46, R = 8, T = 8, B = 18;
  const root = s("svg", { class: "adn-chart", width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img" });
  const all = lines.flatMap((l) => l.values.filter((v): v is number => v != null && Number.isFinite(v)));
  if (!labels.length || !all.length) return root;
  let lo = Math.min(...all), hi = Math.max(...all);
  if (lo === hi) { lo -= 1; hi += 1; }
  const pad = (hi - lo) * 0.06;
  lo -= pad; hi += pad;
  const n = labels.length;
  const step = Math.max(1, Math.ceil(n / 500));
  const X = (i: number) => L + (i / Math.max(1, n - 1)) * (W - L - R);
  const Y = (v: number) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  for (let k = 0; k <= 4; k++) {
    const v = lo + ((hi - lo) * k) / 4;
    root.append(s("line", { x1: L, x2: W - R, y1: Y(v), y2: Y(v), class: "grid" }));
    root.append(s("text", { x: L - 4, y: Y(v) + 3, "text-anchor": "end", class: "axis" }, fmt(v)));
  }
  for (let k = 0; k < 5; k++) {
    const i = Math.round(((n - 1) * k) / 4);
    root.append(s("text", { x: X(i), y: H - 4, "text-anchor": k === 0 ? "start" : k === 4 ? "end" : "middle", class: "axis" }, labels[i]));
  }
  for (const l of lines) {
    let d = "", pen = false;
    for (let i = 0; i < n; i += step) {
      const v = l.values[i];
      if (v == null || !Number.isFinite(v)) { pen = false; continue; }
      d += `${pen ? "L" : "M"}${X(i).toFixed(1)},${Y(v).toFixed(1)}`;
      pen = true;
    }
    const last = l.values[n - 1];
    if (step > 1 && last != null) d += `L${X(n - 1).toFixed(1)},${Y(last).toFixed(1)}`;
    root.append(s("path", { d, fill: "none", stroke: l.color, "stroke-width": l.width ?? 1.4, "vector-effect": "non-scaling-stroke",
                            ...(l.dash ? { "stroke-dasharray": l.dash } : {}) }));
  }
  return root;
}

export function legend(lines: Line[]): HTMLElement {
  return el("div", { class: "adn-legend" }, ...lines.map((l) => el("span", {}, el("i", { style: { background: l.color } }), l.name)));
}
