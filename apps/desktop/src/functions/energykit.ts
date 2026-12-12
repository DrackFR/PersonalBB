// Shared pieces of the energy screens (NRGP, DOE, ELXN, CARX, OPEC, BIOM, STORM, UNTC): page tabs, loading, footer
// status, stat tiles and a small line chart with an optional min–max band. Registers no function.
import "./energy.css";
import { api } from "../api";
import { num, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge } from "../ui";

type Child = Node | string | number | null | undefined | false;

export interface Prov { source: string; url: string | null; ingested_at: string | null; stale: boolean; fixture: boolean; errors?: string[] }
export interface Line { name: string; color: string; values: (number | null)[]; dash?: string }
export interface Band { name: string; lo: (number | null)[]; hi: (number | null)[] }
export interface Tab { id: string; tails: string[]; pt: string; en: string }

export const COLORS = ["var(--series-1)", "var(--series-2)", "var(--series-3)", "var(--series-4)", "var(--series-5)", "var(--series-6)",
  "var(--series-7)", "var(--series-8)"];

/** Text of a number, "—" when missing (never zero). */
export const n = (v: number | null | undefined, digits = 2) => num(v, digits);

/** A change with its sign and direction colour; blank when missing. */
export function signed(v: number | null | undefined, digits = 2, suffix = ""): HTMLElement {
  if (v == null || !Number.isFinite(v)) return el("span", { class: "nrg-mute" }, "—");
  return el("span", { class: v > 0 ? "nrg-up" : v < 0 ? "nrg-down" : "" }, `${v > 0 ? "+" : ""}${num(v, digits)}${suffix}`);
}

/** The tab the tails ask for: the first tab one of whose words was typed, else `fallback`. */
export function tabFromTails(tabs: Tab[], tails: string[], fallback: string): string {
  const words = new Set(tails.map((x) => x.toUpperCase()));
  return tabs.find((tab) => tab.tails.some((w) => words.has(w)))?.id ?? fallback;
}

export function tabBar(v: View, tabs: Tab[], active: string, extra: Child[] = []) {
  v.tool.replaceChildren(el("div", { class: "nrg-bar" },
    el("div", { class: "seg", role: "tablist" }, ...tabs.map((tab) =>
      el("button", { type: "button", role: "tab", class: tab.id === active ? "on" : "", "aria-selected": String(tab.id === active),
        onclick: () => v.retail([tab.tails[0]]) }, t(tab.pt, tab.en)))),
    ...extra.filter((x): x is Node => x instanceof Node),
    el("button", { type: "button", class: "btn sm ghost", onclick: () => v.reload?.() }, t("Atualizar", "Refresh"))));
}

/** Fetch one route and paint it; the loading line and the error card are the terminal's. */
export async function page<T>(v: View, source: string, path: string, paint: (d: T) => void) {
  loading(v, source);
  try {
    const d = await api<T>(path, { signal: v.signal, timeoutMs: 180_000 });
    if (!v.signal.aborted) paint(d);
  } catch (e) {
    if (!v.signal.aborted) showError(v, e);
  }
}

export function status(v: View, d: Prov, ttlMin: number, base: string) {
  v.status({ source: d.source, ingested: d.ingested_at, base, ...sourceBadge(d.source, d.ingested_at, ttlMin, d.stale) });
}

/** The warnings under a screen: sources that failed, and the fixtures notice. */
export function notes(d: Prov, ...extra: string[]): HTMLElement {
  return el("div", { class: "nrg-notes" },
    ...extra.map((x) => el("span", { class: "covchip" }, x)),
    ...(d.errors ?? []).map((e) => el("span", { class: "covchip err-chip" }, e)),
    d.fixture ? el("div", { class: "note" }, t("Dados FICTÍCIOS (modo fixtures) — apenas para testar a interface.", "FICTIONAL data (fixtures mode) — UI testing only.")) : null);
}

export const stat = (label: string, value: Child, sub: Child = null, title = "") =>
  el("div", { class: "nrg-stat", title: title || undefined }, el("span", {}, label), el("b", {}, value), sub ? el("small", {}, sub) : null);

export const stats = (...tiles: Child[]) => el("div", { class: "nrg-stats" }, ...tiles);

export const section = (title: string, ...kids: Child[]) => el("section", { class: "nrg-sec" }, el("h3", {}, title), ...kids);

export const wrap = (v: View, ...kids: Child[]) => fill(v.body, el("div", { class: "nrg-wrap" }, ...kids));

/** A scrollable box around a wide table. */
export const scroll = (child: Child, cls = "") => el("div", { class: `nrg-scroll ${cls}`.trim() }, child);

/** Aligns series of [x, value] points on the union of their x values (sorted). */
export function align(series: [string, number | null][][]): { labels: string[]; values: (number | null)[][] } {
  const labels = [...new Set(series.flatMap((s) => s.map((p) => p[0])))].sort();
  const values = series.map((s) => {
    const by = new Map(s);
    return labels.map((x) => by.get(x) ?? null);
  });
  return { labels, values };
}

// ------------------------------------------------------------------ chart

const NS = "http://www.w3.org/2000/svg";
function s(tag: string, attrs: Record<string, string | number> = {}, ...kids: (Node | string)[]) {
  const e = document.createElementNS(NS, tag);
  for (const [k, val] of Object.entries(attrs)) e.setAttribute(k, String(val));
  e.append(...kids);
  return e;
}

/** About five round values covering [lo, hi]. */
export function ticks(lo: number, hi: number, count = 5): number[] {
  if (!(hi > lo)) return [lo];
  const raw = (hi - lo) / count;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((k) => k * mag).find((k) => k >= raw)!;
  const out: number[] = [];
  for (let x = Math.ceil(lo / step) * step; x <= hi + step * 1e-9; x += step) out.push(Math.abs(x) < step * 1e-9 ? 0 : x);
  return out;
}

export function chart(o: { labels: string[]; lines: Line[]; band?: Band; digits?: number; height?: number }): HTMLElement {
  const { labels, lines, band } = o;
  const digits = o.digits ?? 2, H = o.height ?? 210;
  const L = 56, R = 10, T = 8, B = 18;
  const box = el("div", { class: "nrg-chartbox", style: { height: `${H}px` } });
  const readout = el("div", { class: "nrg-readout", "aria-live": "off" });
  const keys = el("div", { class: "nrg-legend" },
    ...lines.map((l) => el("span", {}, el("i", { style: { background: l.color } }), l.name)),
    band ? el("span", {}, el("i", { class: "band" }), band.name) : null);
  let width = 0;

  const all = [...lines.flatMap((l) => l.values), ...(band ? [...band.lo, ...band.hi] : [])].filter((x): x is number => x != null && Number.isFinite(x));
  const paint = () => {
    const W = Math.round(box.clientWidth);
    if (!W || W === width) return;
    width = W;
    if (!labels.length || !all.length) return box.replaceChildren(el("div", { class: "empty" }, t("Sem dados para o gráfico.", "No data to chart.")));
    let lo = Math.min(...all), hi = Math.max(...all);
    if (lo === hi) { lo -= 1; hi += 1; }
    const pad = (hi - lo) * 0.06;
    lo -= pad; hi += pad;
    const count = labels.length;
    const X = (i: number) => L + (i / Math.max(1, count - 1)) * (W - L - R);
    const Y = (x: number) => T + (1 - (x - lo) / (hi - lo)) * (H - T - B);
    const svg = s("svg", { class: "nrg-chart", width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img",
      "aria-label": lines.map((l) => l.name).join(", ") });
    for (const x of ticks(lo, hi)) {
      svg.append(s("line", { class: "grid", x1: L, x2: W - R, y1: Y(x), y2: Y(x) }),
        s("text", { class: "tick", x: L - 5, y: Y(x) + 3, "text-anchor": "end" }, num(x, Math.abs(hi - lo) >= 100 ? 0 : digits)));
    }
    const marks = Math.max(2, Math.min(6, Math.floor(W / 140)));
    for (let k = 0; k < marks && count > 1; k++) {
      const i = Math.round(((count - 1) * k) / (marks - 1));
      svg.append(s("text", { class: "tick", x: X(i), y: H - 4, "text-anchor": k === 0 ? "start" : k === marks - 1 ? "end" : "middle" }, labels[i]));
    }
    if (band) {
      const have = labels.map((_, i) => i).filter((i) => band.lo[i] != null && band.hi[i] != null);
      if (have.length > 1) {
        const top = have.map((i) => `${X(i).toFixed(1)},${Y(band.hi[i]!).toFixed(1)}`);
        const bottom = [...have].reverse().map((i) => `${X(i).toFixed(1)},${Y(band.lo[i]!).toFixed(1)}`);
        svg.append(s("polygon", { class: "band", points: [...top, ...bottom].join(" ") }));
      }
    }
    for (const l of lines) {
      let d = "", pen = false, last = -1;
      for (let i = 0; i < count; i++) {
        const x = l.values[i];
        if (x == null || !Number.isFinite(x)) continue;
        // Series of different calendars have holes: join across short ones, break on long gaps.
        pen = pen && i - last <= 8;
        d += `${pen ? "L" : "M"}${X(i).toFixed(1)},${Y(x).toFixed(1)}`;
        pen = true;
        last = i;
      }
      const path = s("path", { class: "line", d });
      path.setAttribute("style", `stroke:${l.color}${l.dash ? `;stroke-dasharray:${l.dash}` : ""}`);
      svg.append(path);
    }
    const cross = s("line", { class: "cross", y1: T, y2: H - B, x1: -10, x2: -10 });
    svg.append(cross);
    svg.addEventListener("pointermove", (e) => {
      const at = (e as PointerEvent).clientX - svg.getBoundingClientRect().left;
      const i = Math.max(0, Math.min(count - 1, Math.round(((at - L) / (W - L - R)) * (count - 1))));
      cross.setAttribute("x1", String(X(i)));
      cross.setAttribute("x2", String(X(i)));
      fill(readout, el("b", {}, labels[i]), ...lines.filter((l) => l.values[i] != null).map((l) => el("span", {}, `${l.name} ${num(l.values[i], digits)}`)),
        band && band.lo[i] != null ? el("span", {}, `${band.name} ${num(band.lo[i], digits)} – ${num(band.hi[i], digits)}`) : null);
    });
    svg.addEventListener("pointerleave", () => { cross.setAttribute("x1", "-10"); cross.setAttribute("x2", "-10"); readout.replaceChildren(); });
    box.replaceChildren(svg);
  };

  new ResizeObserver(() => { if (box.isConnected) paint(); }).observe(box);
  requestAnimationFrame(paint);
  return el("div", { class: "nrg-chartwrap" }, keys, box, readout);
}
