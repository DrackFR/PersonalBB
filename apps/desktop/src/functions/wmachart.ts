// WMA chart (styles: wma.css): a canvas drawing of contributions — per period, the components' bars stacked from zero
// (positive ones up, negative ones down), the published headline as a plain line in the text colour over them,
// a value axis at the right with its caption ("Percent/Percentage Point"), coloured tags with each series' last value
// (pushed apart so none hides another), month / quarter / day labels with the years centred under them, and a
// crosshair with a readout of every series at the hovered period. Growth and level views draw one line per series.
// Two canvases: the bars (repainted on data, size and theme changes) and an overlay for the crosshair, so a mouse
// move never repaints ~1300 daily bars × 20 series. Colours come from the theme tokens at paint time and the chart
// repaints when the theme changes (design/theme.ts onThemeChange). No register(): a helper of wma.ts.
import { cssVar, onThemeChange, withAlpha } from "../design/theme";
import type { View } from "../types";
import { el } from "../ui";
import { darkTextOn, extent, niceTicks, paletteColor, paletteCss, stackLayout, tagLayout, xTicks, type Freq, type Lang } from "./wma-core";

export interface ChartSeries {
  id: string;
  label: string;
  /** Palette index (wma-core PALETTE) or "resid" (the residual row: muted grey). */
  color: number | "resid";
  values: (number | null)[];
  visible: boolean;
}

export interface ChartSpec {
  /** Every period of the answer; the chart draws i0..i1-1. */
  periods: string[];
  i0: number;
  i1: number;
  freq: Freq;
  lang: Lang;
  /** "stack": contributions and weights; "lines": growth and levels (adding them up means nothing). */
  mode: "stack" | "lines";
  series: ChartSeries[];
  /** The headline (white line); null for none. */
  total: { label: string; values: (number | null)[]; visible: boolean } | null;
  /** Right axis caption. */
  caption: string;
  /** A value as text (locale and decimals of the screen). */
  fmt: (v: number) => string;
  /** A period as text for the readout. */
  periodText: (iso: string) => string;
  /** Period (absolute index) shaded as picked in the table, or null. */
  highlight: number | null;
  /** Period (absolute index) whose values become the right-axis tags (the legend's period). */
  tagAt: number | null;
  /** First provisional / advance period (absolute index): its bars are faded and marked. */
  provisionalFrom: number | null;
  provisionalText?: string;
  /** A click on the plot picks the period under the mouse (absolute index). */
  onPick?: (i: number) => void;
}

interface Geo { x0: number; x1: number; y0: number; y1: number; slot: number; lo: number; hi: number; n: number; i0: number; W: number }

export interface WmaChart { el: HTMLElement; set(spec: ChartSpec): void }



export function wmaChart(v: View): WmaChart {
  const base = el("canvas", { class: "wma-cv-base", "aria-hidden": "true" });
  const over = el("canvas", { class: "wma-cv-over", role: "img" });
  const rd = el("div", { class: "wma-rd", hidden: true });
  const root = el("div", { class: "wma-cv" }, base, over, rd);
  let spec: ChartSpec | null = null;
  let geo: Geo | null = null;
  let hover: { k: number; y: number } | null = null;
  let shownK = -1;
  let raf = 0;
  const schedule = () => { if (!raf) raf = requestAnimationFrame(() => { raf = 0; paint(); }); };
  const ro = new ResizeObserver(schedule);
  ro.observe(root);
  const off = onThemeChange(schedule);
  v.onDispose(() => { ro.disconnect(); off(); if (raf) cancelAnimationFrame(raf); });

  const tok = (n: string) => cssVar(n);

  function sizeCanvas(c: HTMLCanvasElement, W: number, H: number, dpr: number) {
    const w = Math.max(1, Math.round(W * dpr)), h = Math.max(1, Math.round(H * dpr));
    if (c.width !== w) c.width = w;
    if (c.height !== h) c.height = h;
    c.style.width = `${W}px`;
    c.style.height = `${H}px`;
    const ctx = c.getContext("2d")!;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return ctx;
  }

  function colorOf(s: ChartSeries) {
    return s.color === "resid" ? tok("--text-muted") : paletteColor(s.color, tok);
  }

  function paint() {
    const W = root.clientWidth, H = root.clientHeight;
    if (!spec || W < 60 || H < 60) return;
    const sp = spec;
    const dpr = window.devicePixelRatio || 1;
    const ctx = sizeCanvas(base, W, H, dpr);
    sizeCanvas(over, W, H, dpr);
    const cs = getComputedStyle(root);
    const fs = parseFloat(cs.fontSize) || 11;
    const font = `${fs}px ${cs.fontFamily}`;
    const C = { bg: tok("--chart-bg"), grid: tok("--chart-grid"), axis: tok("--chart-axis"), text: tok("--text-primary"), border: tok("--border-strong"),
                dark: tok("--field-text"), light: tok("--on-heat"), accent: tok("--accent") };
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = C.bg;
    ctx.fillRect(0, 0, W, H);
    ctx.font = font;

    const { i0, i1 } = sp;
    const n = Math.max(0, i1 - i0);
    const shown = sp.series.filter((s) => s.visible);
    const totalOn = !!sp.total?.visible;
    const y0 = 8, y1 = H - Math.round(fs * 2 + 14);
    // ---- value range
    let lo = 0, hi = 0;
    const stack = sp.mode === "stack" ? stackLayout(sp.series.map((s) => s.values), sp.series.map((s) => s.visible), i0, i1) : null;
    if (stack) { lo = stack.min; hi = stack.max; }
    const ext = extent([...(stack ? [] : shown.map((s) => s.values)), ...(totalOn ? [sp.total!.values] : [])], i0, i1);
    if (ext) { lo = stack ? Math.min(lo, ext[0]) : ext[0]; hi = stack ? Math.max(hi, ext[1]) : ext[1]; }
    if (!stack && ext) { const pad = (hi - lo) * 0.06 || Math.abs(hi) * 0.05 || 1; lo -= pad; hi += pad; }
    const nice = niceTicks(lo, hi, Math.max(3, Math.min(9, Math.round((y1 - y0) / 46))));
    const yOf = (val: number) => y1 - ((val - nice.lo) / (nice.hi - nice.lo || 1)) * (y1 - y0);
    // ---- tags (they decide the axis width)
    const tags: { val: number; color: string; total: boolean }[] = [];
    if (sp.tagAt != null && sp.tagAt >= i0 && sp.tagAt < i1) {
      for (const s of shown) { const val = s.values[sp.tagAt]; if (val != null) tags.push({ val, color: colorOf(s), total: false }); }
      const tv = totalOn ? sp.total!.values[sp.tagAt] : null;
      if (tv != null) tags.push({ val: tv, color: C.text, total: true });
    }
    const tickText = nice.ticks.map((t) => sp.fmt(t));
    // the tags sit against the axis line in a column of their own (one width), the tick values right of them
    const tagBody = Math.ceil(Math.max(0, ...tags.map((t) => ctx.measureText(sp.fmt(t.val)).width)) + 8);
    const tickOff = tags.length ? tagBody + 10 : 7;
    const axisW = Math.ceil(tickOff + Math.max(0, ...tickText.map((t) => ctx.measureText(t).width)) + 6);
    const capW = Math.ceil(fs + 8);
    const x0 = 2, x1 = Math.max(x0 + 40, W - axisW - capW);
    const slot = (x1 - x0) / Math.max(1, n);
    geo = { x0, x1, y0, y1, slot, lo: nice.lo, hi: nice.hi, n, i0, W };
    const xc = (k: number) => x0 + (k + 0.5) * slot;
    const crisp = (v: number) => Math.round(v) + 0.5;

    // ---- grid
    const xt = xTicks(sp.periods.slice(i0, i1), sp.freq, slot, sp.lang);
    ctx.strokeStyle = C.grid;
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (const t of nice.ticks) { const y = crisp(yOf(t)); ctx.moveTo(x0, y); ctx.lineTo(x1, y); }
    for (const t of xt.ticks) { const x = crisp(xc(t.i)); ctx.moveTo(x, y0); ctx.lineTo(x, y1); }
    for (const b of xt.bounds) { const x = crisp(x0 + b * slot); ctx.moveTo(x, y0); ctx.lineTo(x, y1); }
    ctx.stroke();
    // the period picked in the table
    if (sp.highlight != null && sp.highlight >= i0 && sp.highlight < i1) {
      const k = sp.highlight - i0;
      ctx.fillStyle = withAlpha(C.accent, 0.28);
      ctx.fillRect(x0 + k * slot, y0, Math.max(2, slot), y1 - y0);
    }
    // zero line
    if (nice.lo < 0 && nice.hi > 0) {
      ctx.strokeStyle = withAlpha(C.axis, 0.45);
      ctx.beginPath();
      const y = crisp(yOf(0));
      ctx.moveTo(x0, y); ctx.lineTo(x1, y);
      ctx.stroke();
    }

    // ---- bars or lines
    if (stack) {
      const bw = slot >= 4 ? slot * 0.86 : Math.max(1, slot * 0.92);
      const off = (slot - bw) / 2;
      sp.series.forEach((s, si) => {
        if (!s.visible) return;
        const a = stack.y0[si], b = stack.y1[si];
        ctx.fillStyle = colorOf(s);
        ctx.beginPath();
        for (let k = 0; k < n; k++) {
          const v0 = a[k];
          if (Number.isNaN(v0)) continue;
          const ya = yOf(v0), yb = yOf(b[k]);
          ctx.rect(x0 + k * slot + off, Math.min(ya, yb), bw, Math.max(0.6, Math.abs(yb - ya)));
        }
        ctx.fill();
      });
    } else {
      ctx.lineWidth = 1.4;
      ctx.lineJoin = "round";
      for (const s of shown) {
        ctx.strokeStyle = colorOf(s);
        line(ctx, s.values, i0, n, xc, yOf);
      }
    }
    // provisional / advance periods: faded, with a dashed edge and a letter
    if (sp.provisionalFrom != null && sp.provisionalFrom < i1) {
      const k = Math.max(0, sp.provisionalFrom - i0);
      const x = x0 + k * slot;
      ctx.fillStyle = withAlpha(C.bg, 0.42);
      ctx.fillRect(x, y0, x1 - x, y1 - y0);
      ctx.save();
      ctx.setLineDash([3, 3]);
      ctx.strokeStyle = C.axis;
      ctx.beginPath();
      ctx.moveTo(crisp(x), y0); ctx.lineTo(crisp(x), y1);
      ctx.stroke();
      ctx.restore();
      if (sp.provisionalText) {
        ctx.fillStyle = C.axis;
        ctx.textAlign = x1 - x > 30 ? "left" : "right";
        ctx.textBaseline = "top";
        ctx.fillText(sp.provisionalText, x1 - x > 30 ? x + 3 : x - 3, y0 + 1);
      }
    }
    // ---- the headline: a plain line over the bars (as on the reference screens)
    if (totalOn) {
      ctx.strokeStyle = C.text;
      ctx.lineWidth = 1.8;
      ctx.lineJoin = "round";
      line(ctx, sp.total!.values, i0, n, xc, yOf);
    }

    // ---- right axis
    ctx.strokeStyle = C.border;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(crisp(x1), y0 - 4); ctx.lineTo(crisp(x1), y1);
    ctx.moveTo(x0, crisp(y1)); ctx.lineTo(x1, crisp(y1));
    for (const t of nice.ticks) { const y = crisp(yOf(t)); ctx.moveTo(x1, y); ctx.lineTo(x1 + 4, y); }
    ctx.stroke();
    ctx.fillStyle = C.axis;
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    nice.ticks.forEach((t, i) => ctx.fillText(tickText[i], x1 + tickOff, yOf(t)));
    // caption, read top to bottom
    ctx.save();
    ctx.translate(W - capW / 2, (y0 + y1) / 2);
    ctx.rotate(Math.PI / 2);
    ctx.textAlign = "center";
    const capFit = ctx.measureText(sp.caption).width;
    if (capFit > y1 - y0) ctx.font = `${Math.max(8, fs * (y1 - y0) / capFit)}px ${cs.fontFamily}`;
    ctx.fillText(sp.caption, 0, 0);
    ctx.restore();
    ctx.font = font;

    // ---- x axis: ticks, labels, year spans
    ctx.strokeStyle = C.border;
    ctx.beginPath();
    for (const t of xt.ticks) { const x = crisp(xc(t.i)); ctx.moveTo(x, y1); ctx.lineTo(x, y1 + 3); }
    for (const b of xt.bounds) { const x = crisp(x0 + b * slot); ctx.moveTo(x, y1); ctx.lineTo(x, y1 + fs * 2 + 8); }
    ctx.stroke();
    ctx.fillStyle = C.axis;
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    let right = -Infinity;
    for (const t of xt.ticks) {
      const w = ctx.measureText(t.text).width, x = xc(t.i);
      if (x - w / 2 < right + 4 || x + w / 2 > x1 + 2) continue;
      ctx.fillText(t.text, x, y1 + 4);
      right = x + w / 2;
    }
    const yy = xt.ticks.length ? y1 + 5 + fs : y1 + 4 + fs / 2;
    for (const y of xt.years) {
      if (!y.text) continue;
      const x = (xc(y.a) + xc(y.b)) / 2, w = ctx.measureText(y.text).width;
      if (x + w / 2 > x1 + 4 || x - w / 2 < x0 - 2) continue;
      ctx.fillText(y.text, x, yy);
    }

    // ---- last-value tags on the axis (the headline's on top)
    if (tags.length) {
      const th = Math.round(fs + 4);
      const ys = tags.map((t) => Math.max(y0, Math.min(y1, yOf(t.val))));
      const pos = tagLayout(ys, th + 1, y0 - 6, y1 + 6);
      ctx.textBaseline = "middle";
      ctx.textAlign = "left";
      const order = tags.map((_, i) => i).sort((a, b) => Number(tags[a].total) - Number(tags[b].total));
      for (const i of order) {
        const tg = tags[i], yc = pos[i], txt = sp.fmt(tg.val);
        const w = tagBody, xl = x1 + 6;
        if (Math.abs(yc - ys[i]) > 1) { // pushed away from its value: a thin lead back to it
          ctx.strokeStyle = tg.color;
          ctx.beginPath();
          ctx.moveTo(x1, ys[i]); ctx.lineTo(x1 + 3, yc);
          ctx.stroke();
        }
        ctx.fillStyle = tg.color;
        ctx.beginPath();
        ctx.moveTo(x1 + 1, yc);
        ctx.lineTo(xl, yc - th / 2); ctx.lineTo(xl + w, yc - th / 2); ctx.lineTo(xl + w, yc + th / 2); ctx.lineTo(xl, yc + th / 2);
        ctx.closePath();
        ctx.fill();
        ctx.fillStyle = tg.total ? C.bg : darkTextOn(tg.color) ? C.dark : C.light;
        ctx.textAlign = "right";
        ctx.fillText(txt, xl + w - 4, yc + 0.5);
      }
    }
    over.setAttribute("aria-label", sp.caption);
    shownK = -1;
    paintOver();
  }

  function paintOver() {
    const W = root.clientWidth, H = root.clientHeight;
    const ctx = over.getContext("2d");
    if (!ctx) return;
    const dpr = window.devicePixelRatio || 1;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    if (!hover || !geo || !spec || hover.k < 0 || hover.k >= geo.n) { rd.hidden = true; shownK = -1; return; }
    const g = geo, sp = spec;
    const x = Math.round(g.x0 + (hover.k + 0.5) * g.slot) + 0.5;
    const cs = getComputedStyle(root);
    const fs = parseFloat(cs.fontSize) || 11;
    ctx.font = `${fs}px ${cs.fontFamily}`;
    ctx.strokeStyle = tok("--text-muted");
    ctx.lineWidth = 1;
    ctx.setLineDash([4, 3]);
    ctx.beginPath();
    ctx.moveTo(x, g.y0); ctx.lineTo(x, g.y1);
    const inPlot = hover.y >= g.y0 && hover.y <= g.y1;
    if (inPlot) { const y = Math.round(hover.y) + 0.5; ctx.moveTo(g.x0, y); ctx.lineTo(g.x1, y); }
    ctx.stroke();
    ctx.setLineDash([]);
    if (inPlot) {
      const val = g.lo + ((g.y1 - hover.y) / (g.y1 - g.y0)) * (g.hi - g.lo);
      const txt = sp.fmt(val), th = Math.round(fs + 4), w = ctx.measureText(txt).width + 8;
      ctx.fillStyle = tok("--bb-amber");
      ctx.fillRect(g.x1 + 6, hover.y - th / 2, w, th);
      ctx.fillStyle = tok("--bb-on-amber");
      ctx.textBaseline = "middle";
      ctx.textAlign = "left";
      ctx.fillText(txt, g.x1 + 10, hover.y + 0.5);
    }
    // readout
    const i = g.i0 + hover.k;
    if (shownK !== i) {
      shownK = i;
      const rows: HTMLElement[] = [];
      const tv = sp.total?.visible ? sp.total.values[i] : null;
      if (sp.total?.visible) rows.push(rdRow(sp.total.label, "var(--text-primary)", tv == null ? "—" : sp.fmt(tv), true));
      for (const s of sp.series) {
        if (!s.visible) continue;
        const val = s.values[i];
        rows.push(rdRow(s.label, s.color === "resid" ? "var(--text-muted)" : paletteCss(s.color), val == null ? "—" : sp.fmt(val), false));
      }
      rd.replaceChildren(el("div", { class: "wma-rd-h" }, sp.periodText(sp.periods[i])), ...rows);
    }
    rd.hidden = false;
    const rw = rd.offsetWidth, rh = rd.offsetHeight;
    const left = x + 14 + rw < g.x1 ? x + 14 : Math.max(g.x0, x - 14 - rw);
    rd.style.left = `${left}px`;
    rd.style.top = `${Math.max(0, Math.min(H - rh - 2, g.y0 + 4))}px`;
  }

  const rdRow = (label: string, color: string, value: string, bold: boolean) =>
    el("div", { class: `wma-rd-r${bold ? " b" : ""}` }, el("i", { style: { background: color } }), el("span", { class: "wma-rd-l" }, label), el("span", { class: "wma-rd-v" }, value));

  const kAt = (e: MouseEvent) => {
    if (!geo) return -1;
    const r = over.getBoundingClientRect();
    const x = e.clientX - r.left;
    if (x < geo.x0 || x > geo.x1) return -1;
    return Math.max(0, Math.min(geo.n - 1, Math.floor((x - geo.x0) / geo.slot)));
  };
  over.addEventListener("mousemove", (e) => {
    const k = kAt(e);
    const r = over.getBoundingClientRect();
    hover = k < 0 ? null : { k, y: e.clientY - r.top };
    paintOver();
  });
  over.addEventListener("mouseleave", () => { hover = null; paintOver(); });
  over.addEventListener("click", (e) => {
    const k = kAt(e);
    if (k >= 0 && geo && spec?.onPick) spec.onPick(geo.i0 + k);
  });

  return {
    el: root,
    set(s: ChartSpec) {
      spec = s;
      shownK = -1;
      if (hover && geo && hover.k >= Math.max(0, s.i1 - s.i0)) hover = null;
      schedule();
    },
  };
}

/** One polyline over periods i0..i0+n-1, broken where a value is missing. */
function line(ctx: CanvasRenderingContext2D, vals: (number | null)[], i0: number, n: number, xc: (k: number) => number, yOf: (v: number) => number) {
  ctx.beginPath();
  let pen = false;
  for (let k = 0; k < n; k++) {
    const val = vals[i0 + k];
    if (val == null || !Number.isFinite(val)) { pen = false; continue; }
    const x = xc(k), y = yOf(val);
    if (pen) ctx.lineTo(x, y);
    else { ctx.moveTo(x, y); pen = true; }
  }
  ctx.stroke();
}
