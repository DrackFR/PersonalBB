// Chart drawing tools: trend line, horizontal/vertical line, rectangle, text, Fibonacci retracement.
// Drawings live in data space — points are (t = epoch seconds, v = price) — and are projected through
// the chart's own scales on every zoom/scroll/resize, so they stay anchored to the bars. Positions
// between bars are interpolated by bar index, which keeps them right on weekly/monthly charts and
// lets them extend past the last bar. Saved per security in the worker (scope D = date charts, I = intraday).
import type { IChartApi, ISeriesApi, Logical, SeriesType } from "lightweight-charts";
import { api, post } from "../api";
import { num, t } from "../format";
import type { View } from "../types";
import { el, toast } from "../ui";

type Tool = "select" | "trend" | "hline" | "vline" | "rect" | "text" | "fib";
interface Pt { t: number; v: number }
interface Drawing { id: string; type: Exclude<Tool, "select">; p: Pt[]; color: string; text?: string }

const TOOLS: [Tool, string, string, string][] = [
  ["select", "↖", "Selecionar / mover (Esc)", "Select / move (Esc)"],
  ["trend", "╱", "Linha de tendência (2 cliques)", "Trend line (2 clicks)"],
  ["hline", "─", "Linha horizontal (1 clique)", "Horizontal line (1 click)"],
  ["vline", "│", "Linha vertical (1 clique)", "Vertical line (1 click)"],
  ["rect", "▭", "Retângulo (2 cliques)", "Rectangle (2 clicks)"],
  ["text", "T", "Texto (1 clique, digite e Enter)", "Text (1 click, type, Enter)"],
  ["fib", "F", "Retração de Fibonacci (2 cliques)", "Fibonacci retracement (2 clicks)"],
];
const COLORS = ["#ffb000", "#ffffff", "#3ecf4c", "#ff3b3b", "#4da6ff", "#e05cff"];
const FIB = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1];
const NS = "http://www.w3.org/2000/svg";
const TWO_POINT = new Set(["trend", "rect", "fib"]);

export interface DrawingLayer { refresh(): void }

export function attachDrawings(opts: {
  v: View; chart: IChartApi; series: ISeriesApi<SeriesType>; host: HTMLElement; box: HTMLElement;
  times: () => number[]; scope: "D" | "I"; enabled: boolean; disabledNote?: string;
}): DrawingLayer {
  const { v, chart, series, host, box, times, scope } = opts;
  const ticker = v.ctx.security!;
  let items: Drawing[] = [];
  let tool: Tool = "select";
  let color = COLORS[0];
  let selected: string | null = null;
  let pending: Pt | null = null;     // first point of a 2-point tool
  let hover: Pt | null = null;       // live preview end point
  let drag: { id: string; idx: number | null; start: Pt; orig: Pt[] } | null = null;
  let saveTimer = 0;

  // ---------------------------------------------------------------- projection
  const T = () => times();
  const step = (ts: number[]) => (ts.length > 1 ? (ts[ts.length - 1] - ts[0]) / (ts.length - 1) : 86400);
  const logicalOf = (tv: number): number | null => {
    const ts = T();
    if (!ts.length) return null;
    const n = ts.length;
    if (tv <= ts[0]) return (tv - ts[0]) / step(ts);
    if (tv >= ts[n - 1]) return n - 1 + (tv - ts[n - 1]) / step(ts);
    let lo = 0, hi = n - 1;
    while (hi - lo > 1) {
      const mid = (lo + hi) >> 1;
      if (ts[mid] <= tv) lo = mid; else hi = mid;
    }
    return lo + (tv - ts[lo]) / (ts[hi] - ts[lo] || 1);
  };
  const timeOf = (logical: number): number => {
    const ts = T();
    const n = ts.length;
    if (logical <= 0) return ts[0] + logical * step(ts);
    if (logical >= n - 1) return ts[n - 1] + (logical - (n - 1)) * step(ts);
    const i = Math.floor(logical);
    return ts[i] + (logical - i) * (ts[i + 1] - ts[i]);
  };
  const toX = (tv: number) => {
    const l = logicalOf(tv);
    return l === null ? null : chart.timeScale().logicalToCoordinate(l as Logical);
  };
  const toY = (pv: number) => series.priceToCoordinate(pv);
  const fromXY = (x: number, y: number): Pt | null => {
    const l = chart.timeScale().coordinateToLogical(x);
    const pv = series.coordinateToPrice(y);
    return l === null || pv === null ? null : { t: timeOf(l), v: pv };
  };
  const paneH = () => chart.paneSize(0).height;
  const plotW = () => chart.timeScale().width();

  // ---------------------------------------------------------------- DOM
  const svg = document.createElementNS(NS, "svg");
  svg.classList.add("draw-layer");
  host.append(svg);
  const bar = el("div", { class: "draw-tools" });
  host.append(bar);
  const editor = el("input", { class: "draw-text", hidden: true }) as HTMLInputElement;
  host.append(editor);

  const placeLayer = () => {
    const hb = host.getBoundingClientRect(), bb = box.getBoundingClientRect();
    Object.assign(svg.style, { left: `${bb.left - hb.left}px`, top: `${bb.top - hb.top}px`, width: `${plotW()}px`, height: `${paneH()}px` });
    svg.setAttribute("width", String(plotW()));
    svg.setAttribute("height", String(paneH()));
    svg.style.pointerEvents = tool === "select" ? "none" : "all";
    svg.style.cursor = tool === "select" ? "default" : "crosshair";
  };

  const paintBar = () => {
    if (!opts.enabled) {
      bar.replaceChildren(el("span", { class: "draw-off", title: opts.disabledNote ?? "" }, "✎"));
      return;
    }
    bar.replaceChildren(
      ...TOOLS.map(([k, icon, pt, en]) => el("button", { class: tool === k ? "on" : "", title: t(pt, en), onclick: () => setTool(k) }, icon)),
      el("span", { class: "sep" }),
      ...COLORS.map((c) => el("button", { class: `sw ${c === color ? "on" : ""}`, title: t("Cor", "Colour"), style: { color: c },
        onclick: () => { color = c; const d = cur(); if (d) { d.color = c; save(); } paintBar(); render(); } }, "■")),
      el("span", { class: "sep" }),
      el("button", { title: t("Apagar selecionado (Delete)", "Delete selected (Delete)"), onclick: () => removeSelected() }, "⌫"),
      el("button", { title: t("Apagar todos os desenhos deste ativo", "Delete every drawing on this security"), onclick: () => {
        if (items.length && confirm(t(`Apagar ${items.length} desenho(s) de ${ticker}?`, `Delete ${items.length} drawing(s) on ${ticker}?`))) {
          items = []; selected = null; save(); render();
        } } }, "✕"));
  };

  const cur = () => items.find((d) => d.id === selected) ?? null;
  const setTool = (k: Tool) => {
    tool = k;
    pending = null;
    hover = null;
    if (k !== "select") selected = null;
    paintBar();
    placeLayer();
    render();
  };

  // ---------------------------------------------------------------- render
  const mk = (tag: string, attrs: Record<string, string | number>, text?: string) => {
    const e = document.createElementNS(NS, tag);
    for (const [k, val] of Object.entries(attrs)) e.setAttribute(k, String(val));
    if (text !== undefined) e.textContent = text;
    return e;
  };

  function shape(d: Drawing, preview = false): SVGGElement | null {
    const g = document.createElementNS(NS, "g") as SVGGElement;
    const sel = d.id === selected;
    const w = sel ? 2 : 1.3;
    const xs = d.p.map((p) => toX(p.t)), ys = d.p.map((p) => toY(p.v));
    if (xs.some((x) => x === null) || ys.some((y) => y === null)) return null;
    const [x0, x1] = [xs[0]!, xs[1] ?? xs[0]!], [y0, y1] = [ys[0]!, ys[1] ?? ys[0]!];
    const W = plotW(), H = paneH();
    const hit = (e: SVGElement) => { e.setAttribute("pointer-events", preview ? "none" : "stroke"); return e; };
    const label = (x: number, y: number, s: string, anchor = "end") =>
      mk("text", { x, y, fill: d.color, "font-size": 11, "text-anchor": anchor, "pointer-events": "none" }, s);
    if (d.type === "trend") {
      g.append(hit(mk("line", { x1: x0, y1: y0, x2: x1, y2: y1, stroke: d.color, "stroke-width": w })));
    } else if (d.type === "hline") {
      g.append(hit(mk("line", { x1: 0, y1: y0, x2: W, y2: y0, stroke: d.color, "stroke-width": w, "stroke-dasharray": "6 3" })),
               label(W - 4, y0 - 3, num(d.p[0].v)));
    } else if (d.type === "vline") {
      g.append(hit(mk("line", { x1: x0, y1: 0, x2: x0, y2: H, stroke: d.color, "stroke-width": w, "stroke-dasharray": "6 3" })));
    } else if (d.type === "rect") {
      const r = mk("rect", { x: Math.min(x0, x1), y: Math.min(y0, y1), width: Math.abs(x1 - x0), height: Math.abs(y1 - y0),
                             stroke: d.color, "stroke-width": w, fill: d.color, "fill-opacity": 0.12 });
      r.setAttribute("pointer-events", preview ? "none" : "visible");
      g.append(r);
    } else if (d.type === "text") {
      const tx = mk("text", { x: x0, y: y0, fill: d.color, "font-size": 13, "font-weight": sel ? 700 : 400 }, d.text || "…");
      tx.setAttribute("pointer-events", preview ? "none" : "visible");
      g.append(tx);
    } else if (d.type === "fib") {
      const left = Math.min(x0, x1);
      for (const L of FIB) {
        const price = d.p[0].v + (d.p[1].v - d.p[0].v) * (1 - L);
        const y = toY(price);
        if (y === null) continue;
        g.append(hit(mk("line", { x1: left, y1: y, x2: W, y2: y, stroke: d.color, "stroke-width": L === 0.5 || L === 0.618 ? w : 1, "stroke-opacity": 0.85 })),
                 label(left + 4, y - 2, `${(L * 100).toFixed(1)}%  ${num(price)}`, "start"));
      }
      g.append(mk("line", { x1: x0, y1: y0, x2: x1, y2: y1, stroke: d.color, "stroke-width": 1, "stroke-dasharray": "2 3", "pointer-events": "none" }));
    }
    if (!preview) {
      g.style.cursor = "move";
      g.addEventListener("mousedown", (e) => startDrag(e, d.id, null));
      if (d.type === "text") g.addEventListener("dblclick", (e) => { e.stopPropagation(); editText(d); });
      if (sel && d.type !== "hline" && d.type !== "vline" && d.type !== "text") {
        const corners: [number, number, number][] = [[0, x0, y0], [1, x1, y1]];
        if (d.type === "rect") corners.push([2, x0, y1], [3, x1, y0]);
        for (const [corner, hx, hy] of corners) {
          const hnd = mk("rect", { x: hx - 4, y: hy - 4, width: 8, height: 8, fill: "#000", stroke: d.color, "pointer-events": "all" });
          // Resize cursor follows the corner's diagonal (↖↘ vs ↗↙); line/Fibonacci endpoints use a crosshair.
          const other = corners.find(([c]) => c === [1, 0, 3, 2][corner])!;
          (hnd as SVGElement).style.cursor = d.type !== "rect" ? "crosshair" : (hx - other[1]) * (hy - other[2]) > 0 ? "nwse-resize" : "nesw-resize";
          hnd.addEventListener("mousedown", (e) => startDrag(e as MouseEvent, d.id, corner));
          g.append(hnd);
        }
      }
    }
    return g;
  }

  function render() {
    if (!opts.enabled) { svg.replaceChildren(); return; }
    placeLayer();
    const nodes: SVGGElement[] = [];
    for (const d of items) { const s = shape(d); if (s) nodes.push(s); }
    if (pending && hover && TWO_POINT.has(tool)) {
      const s = shape({ id: "_preview", type: tool as Drawing["type"], p: [pending, hover], color }, true);
      if (s) nodes.push(s);
    }
    svg.replaceChildren(...nodes);
  }

  // ---------------------------------------------------------------- interaction
  const pointFrom = (e: MouseEvent): Pt | null => {
    const r = svg.getBoundingClientRect();
    return fromXY(e.clientX - r.left, e.clientY - r.top);
  };

  svg.addEventListener("mousemove", (e) => {
    if (tool === "select" || !pending) return;
    hover = pointFrom(e);
    render();
  });
  svg.addEventListener("mousedown", (e) => {
    if (tool === "select" || e.button !== 0) return;
    e.preventDefault();      // no text selection; the click still reaches the panel, which becomes active
    takeFocus();
    const p = pointFrom(e);
    if (!p) return;
    const add = (d: Omit<Drawing, "id" | "color">) => {
      const nd = { ...d, id: Math.random().toString(36).slice(2, 10), color } as Drawing;
      items.push(nd);
      selected = nd.id;
      save();
      setTool("select");
      return nd;
    };
    if (tool === "hline" || tool === "vline") add({ type: tool, p: [p] });
    else if (tool === "text") editText(add({ type: "text", p: [p], text: "" }));
    else if (!pending) { pending = p; hover = p; render(); }
    else add({ type: tool as Drawing["type"], p: [pending, p] });
  });

  function startDrag(e: MouseEvent, id: string, idx: number | null) {
    if (tool !== "select" || e.button !== 0 || (e as any).__pbbDrag) return;
    (e as any).__pbbDrag = true;   // the handle (target) handles this press; the shape (bubbling) must not
    e.preventDefault();
    takeFocus();             // so Del / Backspace go to this chart, not to the command line
    const d = items.find((x) => x.id === id);
    const p = pointFrom(e);
    if (!d || !p) return;
    selected = id;
    drag = { id, idx, start: p, orig: d.p.map((q) => ({ ...q })) };
    paintBar();
    render();
  }
  const onMove = (e: MouseEvent) => {
    if (!drag) return;
    const d = items.find((x) => x.id === drag!.id);
    const p = pointFrom(e);
    if (!d || !p) return;
    if (drag.idx === null) {
      // Move the whole shape: shift in bar-index space (keeps shape across gaps) and in price.
      const l0 = logicalOf(drag.start.t)!, l1 = logicalOf(p.t)!;
      d.p = drag.orig.map((q) => ({ t: timeOf(logicalOf(q.t)! + (l1 - l0)), v: q.v + (p.v - drag!.start.v) }));
    } else {
      // Resize: corner 0/1 move a point; rectangle corners 2/3 combine one point's time with the other's price.
      const [a, b] = drag.orig;
      if (drag.idx === 0) d.p = [p, ...(b ? [b] : [])];
      else if (drag.idx === 1) d.p = [a, p];
      else if (drag.idx === 2) d.p = [{ t: p.t, v: a.v }, { t: b.t, v: p.v }];
      else d.p = [{ t: a.t, v: p.v }, { t: p.t, v: b.v }];
    }
    render();
  };
  const onUp = () => { if (drag) { drag = null; save(); } };
  window.addEventListener("mousemove", onMove);
  window.addEventListener("mouseup", onUp);

  // Click on the empty chart (not on a shape) clears the selection.
  const onChartClick = () => { if (tool === "select" && selected && !drag) { selected = null; render(); } };
  chart.subscribeClick(onChartClick);

  function removeSelected() {
    if (!selected) return toast(t("Selecione um desenho primeiro", "Select a drawing first"));
    items = items.filter((d) => d.id !== selected);
    selected = null;
    save();
    render();
  }
  function takeFocus() {
    (document.activeElement as HTMLElement | null)?.blur();
    v.body.focus({ preventScroll: true });
  }
  const onKey = (e: KeyboardEvent) => {
    const tgt = e.target as HTMLInputElement | null;
    // Keys typed into a field belong to it — except an empty command line, where Del means "delete drawing".
    const inField = tgt?.tagName === "INPUT" && !(tgt.id === "cmd" && tgt.value === "");
    if (!host.isConnected || inField || tgt === editor) return;
    if (!v.body.closest(".panel")?.classList.contains("active")) return;
    if (e.key === "Escape" && (tool !== "select" || selected)) { selected = null; setTool("select"); }
    else if ((e.key === "Delete" || e.key === "Backspace") && selected) { e.preventDefault(); removeSelected(); }
  };
  document.addEventListener("keydown", onKey);

  function editText(d: Drawing) {
    const x = toX(d.p[0].t), y = toY(d.p[0].v);
    if (x === null || y === null) return;
    const sb = svg.getBoundingClientRect(), hb = host.getBoundingClientRect();
    Object.assign(editor.style, { left: `${sb.left - hb.left + x}px`, top: `${sb.top - hb.top + y - 16}px`, color: d.color });
    editor.value = d.text ?? "";
    editor.hidden = false;
    editor.focus();
    const done = (commit: boolean) => {
      editor.hidden = true;
      editor.onkeydown = null;
      editor.onblur = null;
      if (commit && editor.value.trim()) d.text = editor.value.trim();
      else if (!d.text) items = items.filter((x) => x.id !== d.id);
      save();
      render();
    };
    editor.onkeydown = (e) => { if (e.key === "Enter") done(true); else if (e.key === "Escape") done(false); e.stopPropagation(); };
    editor.onblur = () => done(true);
  }

  // ---------------------------------------------------------------- persistence
  let dirty = false;
  const flush = () => {
    clearTimeout(saveTimer);
    if (!dirty) return;
    dirty = false;
    post(`/api/drawings/${ticker}`, { scope, items }).catch((e) => toast(t(`Desenhos não salvos: ${e.message}`, `Drawings not saved: ${e.message}`)));
  };
  function save() {
    dirty = true;
    clearTimeout(saveTimer);
    saveTimer = window.setTimeout(flush, 400);
  }
  api(`/api/drawings/${ticker}?scope=${scope}`).then((d) => { items = d.items ?? []; render(); }).catch(() => {});

  // ---------------------------------------------------------------- lifecycle
  const onRange = () => render();
  chart.timeScale().subscribeVisibleLogicalRangeChange(onRange);
  chart.timeScale().subscribeSizeChange(onRange);
  v.onDispose(() => {
    chart.timeScale().unsubscribeVisibleLogicalRangeChange(onRange);
    chart.timeScale().unsubscribeSizeChange(onRange);
    chart.unsubscribeClick(onChartClick);
    window.removeEventListener("mousemove", onMove);
    window.removeEventListener("mouseup", onUp);
    document.removeEventListener("keydown", onKey);
    flush();  // never lose an edit made just before the panel changes
  });
  paintBar();
  setTimeout(render, 0);
  return { refresh: render };
}
