// RMS charts and small shared widgets for RMSI / RMST (docs/rms.md, image 4). No register: a helper module.
//   lifecycleChart — the "Idea Lifecycle Chart": last price (white) and the base / bear / bull targets as step lines on
//     the right axis, the relative index (blue) on its own left axis, document icons at note dates, green diamonds at
//     stage changes (cyan at recommendation changes), a legend box with the last values at the top left (click a row
//     to hide / show the series), value tags on the axes coloured per series, a date axis with the year under the
//     first tick of each year, and a crosshair with a tooltip of every series at the date under the pointer.
//   weightChart — the "Portfolio Weight" lines, one per portfolio, same legend / tags / crosshair.
// Both are SVG sized to their host (ResizeObserver) and redrawn on a theme change. Colours are design tokens written as
// var(--token) in style properties, so the light print copy of RMST (a clone) recolours itself too.
import { onThemeChange } from "../design/theme";
import { date as fmtDate, num, t } from "../format";
import { settings } from "../state";
import { el } from "../ui";
import * as k from "./rmsview-core";
import type { Lifecycle, Weights } from "./rmsview-core";
import "./rmsui.css";

const NS = "http://www.w3.org/2000/svg";
const lang = (): k.Lang => (settings.lang === "en" ? "en" : "pt");

type Attrs = Record<string, string | number | null | undefined>;
function svg<K extends keyof SVGElementTagNameMap>(tag: K, attrs: Attrs = {}, style: Record<string, string> = {}, text?: string): SVGElementTagNameMap[K] {
  const e = document.createElementNS(NS, tag);
  for (const [a, v] of Object.entries(attrs)) if (v != null) e.setAttribute(a, String(v));
  for (const [p, v] of Object.entries(style)) e.style.setProperty(p, v);
  if (text != null) e.textContent = text;
  return e;
}
const v = (token: string) => `var(${token})`;

export interface ChartHandle { el: HTMLElement; redraw(): void; dispose(): void }

interface Series {
  key: string; label: string; color: string; axis: "l" | "r"; step: boolean;
  pts: { t: number; v: number | null }[]; last: number | null; digits: number;
}

interface Frame {
  W: number; H: number; L: number; R: number; T: number; B: number;
  X: (t: number) => number; T2X: (x: number) => number; t0: number; t1: number;
}

/** Host + svg + legend + tooltip, redrawn on resize and theme change. `draw` builds the chart for a width. */
function mount(cls: string, height: number, draw: (w: number, host: HTMLElement) => void): ChartHandle {
  const host = el("div", { class: `rmsc ${cls}`, style: { height: `${height}px` } });
  let lastW = 0, raf = 0;
  const redraw = () => {
    const w = Math.round(host.clientWidth);
    if (w < 60) return;                       // hidden (another tab): drawn when it shows
    lastW = w;
    draw(w, host);
  };
  const ro = new ResizeObserver(() => {
    if (Math.round(host.clientWidth) === lastW) return;
    cancelAnimationFrame(raf);
    raf = requestAnimationFrame(redraw);
  });
  ro.observe(host);
  const offTheme = onThemeChange(() => { lastW = 0; redraw(); });
  return { el: host, redraw: () => { lastW = 0; redraw(); }, dispose: () => { ro.disconnect(); offTheme(); cancelAnimationFrame(raf); } };
}

/** Axis value with the digits of its step ("7,400" / "6.5"). */
const axisText = (x: number, step: number) => num(x, k.stepDigits(step));

/** The legend box: swatch, name, last value; a click hides / shows the series. */
function legend(series: Series[], hidden: Set<string>, toggle: (key: string) => void): HTMLElement {
  return el("div", { class: "rmsc-legend" }, ...series.map((s) =>
    el("div", { class: `rmsc-lg${hidden.has(s.key) ? " off" : ""}`, role: "button", tabindex: "0",
                title: hidden.has(s.key) ? t("Mostrar a série", "Show the series") : t("Esconder a série", "Hide the series"),
                onclick: () => toggle(s.key), onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(s.key); } } },
      el("i", { class: "rmsc-sw", style: { background: s.color } }),
      el("span", { class: "rmsc-ln" }, s.label),
      el("span", { class: "rmsc-lv" }, s.last == null ? "—" : num(s.last, s.digits)))));
}

/** Coloured value tags at the axis (spread so they do not overlap). */
function tags(g: SVGGElement, items: { y: number; text: string; color: string }[], x: number, side: "l" | "r", f: Frame) {
  const h = 14;
  const ys = k.spreadTags(items.map((i) => i.y), h, f.T, f.H - f.B);
  items.forEach((it, i) => {
    const w = Math.max(34, it.text.length * 6.2 + 8);
    const gx = side === "r" ? x + 3 : x - 3 - w;
    g.append(svg("path", { d: side === "r" ? `M${x},${ys[i]}l3,-${h / 2}h${w}v${h}h-${w}z` : `M${x},${ys[i]}l-3,-${h / 2}h-${w}v${h}h${w}z` }, { fill: it.color }));
    g.append(svg("text", { x: gx + w / 2, y: ys[i] + 3.5, "text-anchor": "middle", class: "rmsc-tag" }, { fill: v("--chart-bg") }, it.text));
  });
}

/** Grid, date axis and the two value axes. */
function axes(g: SVGGElement, f: Frame, right: ReturnType<typeof k.niceTicks> | null, left: ReturnType<typeof k.niceTicks> | null,
              Yr: (x: number) => number, Yl: (x: number) => number) {
  const ticks = k.timeTicks(f.t0, f.t1, f.W - f.L - f.R, lang());
  const grid = { stroke: v("--chart-grid") };
  for (const tk of ticks) {
    const x = f.X(tk.t);
    g.append(svg("line", { x1: x, x2: x, y1: f.T, y2: f.H - f.B, "stroke-dasharray": "1 3" }, grid));
    g.append(svg("line", { x1: x, x2: x, y1: f.H - f.B, y2: f.H - f.B + 4 }, { stroke: v("--chart-axis") }));
    g.append(svg("text", { x, y: f.H - f.B + 14, "text-anchor": "middle", class: "rmsc-ax" }, { fill: v("--chart-axis") }, tk.label));
    if (tk.year) g.append(svg("text", { x, y: f.H - f.B + 26, "text-anchor": "middle", class: "rmsc-ax" }, { fill: v("--chart-axis") }, tk.year));
  }
  if (right) for (const y of right.ticks) {
    const py = Yr(y);
    if (py < f.T - 0.5 || py > f.H - f.B + 0.5) continue;
    g.append(svg("line", { x1: f.L, x2: f.W - f.R, y1: py, y2: py, "stroke-dasharray": "1 3" }, grid));
    g.append(svg("line", { x1: f.W - f.R, x2: f.W - f.R + 4, y1: py, y2: py }, { stroke: v("--chart-axis") }));
    g.append(svg("text", { x: f.W - f.R + 6, y: py + 3.5, class: "rmsc-ax" }, { fill: v("--chart-axis") }, axisText(y, right.step)));
  }
  if (left) for (const y of left.ticks) {
    const py = Yl(y);
    if (py < f.T - 0.5 || py > f.H - f.B + 0.5) continue;
    g.append(svg("line", { x1: f.L - 4, x2: f.L, y1: py, y2: py }, { stroke: v("--chart-axis") }));
    g.append(svg("text", { x: f.L - 6, y: py + 3.5, "text-anchor": "end", class: "rmsc-ax" }, { fill: v("--chart-axis") }, axisText(y, left.step)));
  }
  const frame = { stroke: v("--border-strong") };
  g.append(svg("line", { x1: f.L, x2: f.W - f.R, y1: f.H - f.B, y2: f.H - f.B }, frame));
  if (right) g.append(svg("line", { x1: f.W - f.R, x2: f.W - f.R, y1: f.T, y2: f.H - f.B }, frame));
  if (left) g.append(svg("line", { x1: f.L, x2: f.L, y1: f.T, y2: f.H - f.B }, frame));
}

/** Crosshair + tooltip over the plot: snaps to the nearest date of `times`. */
function crosshair(root: SVGSVGElement, host: HTMLElement, f: Frame, times: { t: number }[],
                   rows: (t: number) => { label: string; color: string; value: string; y?: number | null }[], extra: (t: number) => string[]) {
  const g = svg("g", { class: "rmsc-x", visibility: "hidden" });
  const line = svg("line", { y1: f.T, y2: f.H - f.B }, { stroke: v("--text-muted") });
  const dots = svg("g");
  g.append(line, dots);
  root.append(g);
  const tip = el("div", { class: "rmsc-tip", hidden: true });
  host.append(tip);
  const zone = svg("rect", { x: f.L, y: f.T, width: Math.max(0, f.W - f.L - f.R), height: Math.max(0, f.H - f.T - f.B), fill: "transparent", class: "rmsc-zone" });
  root.insertBefore(zone, root.firstChild?.nextSibling ?? null);
  const hide = () => { g.setAttribute("visibility", "hidden"); tip.hidden = true; };
  const move = (e: PointerEvent) => {
    const box = root.getBoundingClientRect();
    const px = e.clientX - box.left;
    if (px < f.L || px > f.W - f.R || !times.length) return hide();
    const tt = k.nearestTime(times, f.T2X(px));
    if (tt == null) return hide();
    const x = f.X(tt);
    line.setAttribute("x1", String(x));
    line.setAttribute("x2", String(x));
    const rs = rows(tt);
    dots.replaceChildren(...rs.filter((r) => r.y != null).map((r) => svg("circle", { cx: x, cy: r.y!, r: 2.6 }, { fill: r.color, stroke: v("--chart-bg") })));
    g.setAttribute("visibility", "visible");
    tip.replaceChildren(
      el("div", { class: "rmsc-td" }, fmtDate(k.isoDay(tt))),
      ...rs.map((r) => el("div", { class: "rmsc-tr" }, el("i", { class: "rmsc-sw", style: { background: r.color } }), el("span", {}, r.label), el("b", {}, r.value))),
      ...extra(tt).map((s) => el("div", { class: "rmsc-te" }, s)));
    tip.hidden = false;
    const tw = tip.offsetWidth, hw = host.clientWidth;
    tip.style.left = `${x + 12 + tw > hw ? Math.max(0, x - 12 - tw) : x + 12}px`;
    tip.style.top = `${f.T + 4}px`;
  };
  root.addEventListener("pointermove", move);
  root.addEventListener("pointerleave", hide);
}

// ------------------------------------------------------------------ the idea lifecycle chart

export interface LifecycleOpts {
  height?: number;
  /** A click on a note's document icon. */
  onNote?: (docId: number) => void;
  /** Price digits (default 2). */
  digits?: number;
}

const FIELD_LABEL = { base: "UD BUYSIDE EQ TARGET PX", bear: "UD BUYSIDE EQ BEAR TARGET", bull: "UD BUYSIDE EQ BULL TARGET" };
/** Series colours (tokens): price white (--series-1), index blue, base orange, bear lilac, bull yellow (image 4). */
export const LIFECYCLE_COLORS = { price: "--series-1", index: "--series-4", base: "--series-8", bear: "--series-7", bull: "--series-2", stage: "--up", rec: "--bb-cyan", note: "--text-primary" };

export function lifecycleChart(data: Lifecycle, opts: LifecycleOpts = {}): ChartHandle {
  const digits = opts.digits ?? 2;
  const idxName = data.index?.name || data.index?.ticker || t("índice", "index");
  const series: Series[] = [
    { key: "price", label: t("Último preço", "Last Price"), color: v(LIFECYCLE_COLORS.price), axis: "r", step: false, pts: k.toPoints(data.price), last: null, digits },
    { key: "index", label: `${t("Índice relativo", "Relative Index")} (${idxName})`, color: v(LIFECYCLE_COLORS.index), axis: "l", step: false, pts: k.toPoints(data.index_series), last: null, digits: 2 },
    { key: "base", label: FIELD_LABEL.base, color: v(LIFECYCLE_COLORS.base), axis: "r", step: true, pts: k.toPoints(data.lines?.base), last: null, digits },
    { key: "bear", label: FIELD_LABEL.bear, color: v(LIFECYCLE_COLORS.bear), axis: "r", step: true, pts: k.toPoints(data.lines?.bear), last: null, digits },
    { key: "bull", label: FIELD_LABEL.bull, color: v(LIFECYCLE_COLORS.bull), axis: "r", step: true, pts: k.toPoints(data.lines?.bull), last: null, digits },
  ];
  const lastOf: Record<string, k.N> = data.last ?? {};
  for (const s of series) s.last = lastOf[s.key] ?? k.lastValue(s.pts);
  const shown = series.filter((s) => s.pts.some((p) => p.v != null));
  const hidden = new Set<string>();
  const markers = (data.markers ?? []).map((m) => ({ ...m, t: k.dayMs(m.date) })).filter((m) => Number.isFinite(m.t));
  const price = series[0];

  const handle = mount("rmsc-life", opts.height ?? 280, (W, host) => {
    const H = host.clientHeight || opts.height || 280;
    const live = shown.filter((s) => !hidden.has(s.key));
    const all = shown.flatMap((s) => s.pts);
    if (!price.pts.length && !all.length) {
      host.replaceChildren(el("div", { class: "rmsc-empty" }, data.error ?? t("Sem histórico de preços para o gráfico", "No price history for the chart")));
      return;
    }
    const hasLeft = live.some((s) => s.axis === "l");
    const f: Frame = { W, H, L: hasLeft ? 58 : 10, R: 62, T: 8, B: 32, X: () => 0, T2X: () => 0, t0: 0, t1: 0 };
    const times = (price.pts.length ? price.pts : all).map((p) => p.t);
    f.t0 = Math.min(...times, ...all.map((p) => p.t));
    f.t1 = Math.max(...times);
    if (!(f.t1 > f.t0)) f.t1 = f.t0 + 864e5;
    const pw = W - f.L - f.R;
    f.X = (tt) => f.L + ((tt - f.t0) / (f.t1 - f.t0)) * pw;
    f.T2X = (x) => f.t0 + ((x - f.L) / pw) * (f.t1 - f.t0);
    const rExt = k.extent(...live.filter((s) => s.axis === "r").map((s) => s.pts.filter((p) => p.t >= f.t0 && p.t <= f.t1 || s.step)));
    const lExt = k.extent(...live.filter((s) => s.axis === "l").map((s) => s.pts));
    const rT = rExt ? k.niceTicks(rExt[0], rExt[1], Math.max(3, Math.floor((H - f.T - f.B) / 26))) : null;
    const lT = lExt ? k.niceTicks(lExt[0], lExt[1], Math.max(3, Math.floor((H - f.T - f.B) / 26))) : null;
    const ph = H - f.T - f.B;
    const Yr = (x: number) => (rT ? f.T + ((rT.hi - x) / (rT.hi - rT.lo)) * ph : f.T + ph / 2);
    const Yl = (x: number) => (lT ? f.T + ((lT.hi - x) / (lT.hi - lT.lo)) * ph : f.T + ph / 2);
    const Y = (s: Series) => (s.axis === "l" ? Yl : Yr);

    const root = svg("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, class: "rmsc-svg", role: "img",
                              "aria-label": t("Gráfico do ciclo da ideia", "Idea lifecycle chart") });
    root.append(svg("rect", { x: 0, y: 0, width: W, height: H }, { fill: v("--chart-bg") }));
    const gAx = svg("g");
    root.append(gAx);
    axes(gAx, f, rT, hasLeft ? lT : null, Yr, Yl);
    const clipId = `rmsc-clip-${Math.random().toString(36).slice(2, 8)}`;
    const defs = svg("defs");
    const clip = svg("clipPath", { id: clipId });
    clip.append(svg("rect", { x: f.L, y: f.T - 2, width: pw, height: ph + 4 }));
    defs.append(clip);
    root.append(defs);
    const gS = svg("g", { "clip-path": `url(#${clipId})` });
    root.append(gS);
    for (const key of ["index", "bear", "base", "bull", "price"]) {
      const s = live.find((x) => x.key === key);
      if (!s) continue;
      const d = s.step ? k.stepPath(s.pts, f.X, Y(s), f.t1) : k.linePath(s.pts, f.X, Y(s));
      if (d) gS.append(svg("path", { d, fill: "none", "stroke-width": s.key === "price" ? 1.4 : 1.25, "stroke-linejoin": "round" }, { stroke: s.color }));
    }

    // markers: notes (document icons on the price), stage changes (green diamonds), recommendation changes (cyan)
    const gM = svg("g", { class: "rmsc-marks" });
    root.append(gM);
    const stackAt = new Map<string, number>();
    for (const m of markers) {
      if (m.t < f.t0 || m.t > f.t1) continue;
      const x = f.X(m.t);
      // A stage / rec marker's value is its label ("ACTIVE", "Hold"): only a number positions it; else the price.
      const num = typeof m.value === "number" && Number.isFinite(m.value) ? m.value : null;
      const pv = (m.kind === "stage" || m.kind === "rec" ? null : num) ?? k.valueAt(price.pts, m.t);
      const yBase = pv != null && rT ? Yr(pv) : f.T + ph - 12;
      const n = stackAt.get(`${m.kind}|${Math.round(x)}`) ?? 0;
      stackAt.set(`${m.kind}|${Math.round(x)}`, n + 1);
      const tip = `${fmtDate(m.date)} · ${m.label ?? m.kind}`;
      let node: SVGElement;
      if (m.kind === "note") {
        const y = Math.max(f.T + 2, yBase - 18 - n * 13);
        node = svg("g", { transform: `translate(${(x - 4.5).toFixed(1)},${y.toFixed(1)})`, class: m.doc_id ? "rmsc-doc link" : "rmsc-doc" });
        node.append(svg("path", { d: "M0,0h6l3,3v9h-9z" }, { fill: v(LIFECYCLE_COLORS.note), stroke: v("--chart-bg"), "stroke-width": "0.8" }),
                    svg("path", { d: "M2,5h5M2,7h5M2,9h4" }, { stroke: v("--chart-bg"), "stroke-width": "0.8" }));
        if (m.doc_id && opts.onNote) node.addEventListener("click", () => opts.onNote!(m.doc_id!));
      } else if (m.kind === "stage" || m.kind === "rec") {
        const y = yBase - 10 - n * 11;
        node = svg("path", { d: `M${x},${y - 5}l5,5l-5,5l-5,-5z`, class: "rmsc-dia" },
                   { fill: v("--chart-bg"), stroke: v(m.kind === "stage" ? LIFECYCLE_COLORS.stage : LIFECYCLE_COLORS.rec), "stroke-width": "1.6" });
      } else {
        const tv = m.value ?? k.valueAt(series[2].pts, m.t);
        const y = tv != null && rT ? Yr(tv) : yBase;
        node = svg("circle", { cx: x, cy: y, r: 3 }, { fill: v("--chart-bg"), stroke: v(LIFECYCLE_COLORS.base), "stroke-width": "1.4" });
      }
      node.append(svg("title", {}, {}, tip));
      gM.append(node);
    }

    // value tags: price and targets at the right axis, the index at the left
    const gT = svg("g");
    root.append(gT);
    if (rT) tags(gT, live.filter((s) => s.axis === "r" && s.last != null).map((s) => ({ y: Yr(s.last!), text: num(s.last!, s.digits), color: s.color })), W - f.R, "r", f);
    const idx = live.find((s) => s.key === "index");
    if (idx && idx.last != null && lT) tags(gT, [{ y: Yl(idx.last), text: num(idx.last, 2), color: idx.color }], f.L, "l", f);

    const lg = legend(shown, hidden, (key) => { hidden.has(key) ? hidden.delete(key) : hidden.add(key); handle.redraw(); });
    lg.style.left = `${f.L + 8}px`;
    host.replaceChildren(root, lg);
    crosshair(root, host, f, price.pts.length ? price.pts : all,
      (tt) => live.map((s) => {
        const val = k.valueAt(s.pts, tt);
        return { label: s.label, color: s.color, value: val == null ? "—" : num(val, s.digits), y: val == null ? null : Y(s)(val) };
      }),
      (tt) => markers.filter((m) => k.isoDay(m.t) === k.isoDay(tt)).map((m) => `${m.kind === "note" ? "▤" : "◆"} ${m.label ?? m.kind}`));
  });
  return handle;
}

// ------------------------------------------------------------------ portfolio weight chart

const WEIGHT_COLORS = ["--series-1", "--series-4", "--series-8", "--series-7", "--series-2", "--series-3", "--series-6", "--series-5"];

export function weightChart(data: Weights, opts: { height?: number } = {}): ChartHandle {
  const series: Series[] = (data.portfolios ?? []).map((p, i) => {
    const pts = k.toPoints(p.series);
    return { key: p.key || String(i), label: p.name || p.key, color: v(WEIGHT_COLORS[i % WEIGHT_COLORS.length]), axis: "r" as const,
             step: p.kind === "target", pts, last: p.last ?? k.lastValue(pts), digits: 2 };
  });
  const hidden = new Set<string>();
  const handle = mount("rmsc-weight", opts.height ?? 170, (W, host) => {
    const H = host.clientHeight || opts.height || 170;
    const live = series.filter((s) => !hidden.has(s.key));
    const all = series.flatMap((s) => s.pts);
    if (!all.length) {
      host.replaceChildren(el("div", { class: "rmsc-empty" }, data.error ?? data.note ?? t("Sem posições nas carteiras", "No positions in the portfolios")));
      return;
    }
    const f: Frame = { W, H, L: 10, R: 56, T: 8, B: 32, X: () => 0, T2X: () => 0, t0: 0, t1: 0 };
    const ts = all.map((p) => p.t);
    f.t0 = Math.min(...ts);
    f.t1 = Math.max(...ts);
    if (!(f.t1 > f.t0)) f.t1 = f.t0 + 864e5;
    const pw = W - f.L - f.R, ph = H - f.T - f.B;
    f.X = (tt) => f.L + ((tt - f.t0) / (f.t1 - f.t0)) * pw;
    f.T2X = (x) => f.t0 + ((x - f.L) / pw) * (f.t1 - f.t0);
    const ext = k.extent(...live.map((s) => s.pts));
    const rT = ext ? k.niceTicks(Math.min(0, ext[0]), ext[1], Math.max(3, Math.floor(ph / 24))) : null;
    const Y = (x: number) => (rT ? f.T + ((rT.hi - x) / (rT.hi - rT.lo)) * ph : f.T + ph / 2);
    const root = svg("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, class: "rmsc-svg", role: "img", "aria-label": t("Peso nas carteiras", "Portfolio weight") });
    root.append(svg("rect", { x: 0, y: 0, width: W, height: H }, { fill: v("--chart-bg") }));
    const gAx = svg("g");
    root.append(gAx);
    axes(gAx, f, rT, null, Y, Y);
    for (const s of live) {
      // held weights as lines; ALOC model targets as dashed steps (they change only when the target is edited)
      const d = s.step ? k.stepPath(s.pts, f.X, Y, f.t1) : k.linePath(s.pts, f.X, Y);
      if (d) root.append(svg("path", { d, fill: "none", "stroke-width": 1.25, "stroke-linejoin": "round", ...(s.step ? { "stroke-dasharray": "5 3" } : {}) }, { stroke: s.color }));
    }
    const gT = svg("g");
    root.append(gT);
    if (rT) tags(gT, live.filter((s) => s.last != null && s.last !== 0).map((s) => ({ y: Y(s.last!), text: num(s.last!, 2), color: s.color })), W - f.R, "r", f);
    const lg = legend(series, hidden, (key) => { hidden.has(key) ? hidden.delete(key) : hidden.add(key); handle.redraw(); });
    lg.style.left = `${f.L + 8}px`;
    host.replaceChildren(root, lg);
    crosshair(root, host, f, all.slice().sort((a, b) => a.t - b.t),
      (tt) => live.map((s) => { const val = k.valueAt(s.pts, tt); return { label: s.label, color: s.color, value: val == null ? "—" : `${num(val, 2)}%`, y: val == null ? null : Y(val) }; }),
      () => []);
  });
  return handle;
}

// ------------------------------------------------------------------ shared widgets of RMSI / RMST

/** The stage as a solid pill (image 1: WIP lilac, ACTIVE green, INVESTED yellow, black text in both themes). */
export function stagePill(stage: string | null | undefined, tag: "span" | "td" = "span"): HTMLElement {
  const s = String(stage ?? "").toUpperCase();
  return el(tag, { class: "rms-pill", style: s ? { background: v(k.stageToken(s)) } : undefined }, s);
}

/** An invisible fixed anchor at the pointer, for openMenu on a right-click. */
export function pointerAnchor(e: MouseEvent): HTMLElement {
  let a = document.getElementById("rms-ptr-anchor");
  if (!a) {
    a = el("span", { id: "rms-ptr-anchor", style: { position: "fixed", width: "0", height: "0", pointerEvents: "none" } });
    document.body.append(a);
  }
  a.style.left = `${e.clientX}px`;
  a.style.top = `${e.clientY}px`;
  return a;
}

let openPop: { box: HTMLElement; close: () => void } | null = null;
/** A small form panel under a button (Escape, a click outside or a second click closes it). Returns close(). */
export function popUnder(anchor: HTMLElement, body: HTMLElement): () => void {
  const again = openPop?.box.firstChild === body;
  openPop?.close();
  if (again) return () => {};
  const box = el("div", { class: "rms-pop", role: "dialog" }, body);
  document.body.append(box);
  const r = anchor.getBoundingClientRect();
  const left = Math.max(4, Math.min(r.left, innerWidth - box.offsetWidth - 4));
  const below = r.bottom + 3 + box.offsetHeight <= innerHeight - 4 || r.top < box.offsetHeight + 8;
  Object.assign(box.style, { left: `${left}px`, top: `${below ? r.bottom + 3 : r.top - box.offsetHeight - 3}px` });
  const outside = (e: MouseEvent) => { if (!box.contains(e.target as Node) && !anchor.contains(e.target as Node)) close(); };
  const esc = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); close(); } };
  const close = () => {
    box.remove();
    document.removeEventListener("mousedown", outside, true);
    document.removeEventListener("keydown", esc, true);
    if (openPop?.box === box) openPop = null;
  };
  document.addEventListener("mousedown", outside, true);
  document.addEventListener("keydown", esc, true);
  openPop = { box, close };
  (body.querySelector("input, select, textarea, button") as HTMLElement | null)?.focus();
  return close;
}
