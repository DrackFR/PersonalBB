// Visuals shared by the PORT analytics screens (TEV, ATTR, ATTD, POPT, SCEN grid): horizontal bar lists from a zero
// line (Top CTEV), paired Port / Bmrk bars, a donut, grouped vertical bars and line charts with a hover read-out.
// HTML / SVG whose colours are CSS classes or var(--token) values (pa.css), so both themes follow without a repaint.
// The info boxes and sub-tab strip of the reference screens are here too.
import "./pa.css";
import { niceTicks } from "../pacore";
import { t } from "../format";
import { el } from "../ui";

const NS = "http://www.w3.org/2000/svg";
type Attrs = Record<string, string | number | undefined>;
const svg = <K extends keyof SVGElementTagNameMap>(tag: K, attrs: Attrs = {}, ...kids: (SVGElement | string)[]): SVGElementTagNameMap[K] => {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v !== undefined) e.setAttribute(k, String(v));
  for (const c of kids) e.append(c);
  return e;
};

/** Deadline of the suite's heavy calls (model build, long price histories, optimiser runs): minutes on a cold cache. */
export const SLOW_MS = 300_000;

/** Series colour i (tokens --series-1…8); 0 = the accent blue of the reference's bars. */
export const SERIES = (i: number) => (i === 0 ? "var(--pa-blue)" : `var(--series-${((i - 1) % 8) + 1})`);

export interface BarItem { label: string; value: number | null; text?: string; title?: string; onclick?: () => void; muted?: boolean }

/** Horizontal bars from a zero line, one row per item (label | bar | value). Positive bars in the reference blue, negative
 *  ones in `--down` (`signed`) or the same blue; the zero line sits where the range puts it. */
export function hbars(items: BarItem[], fmt: (x: number | null) => string, opts: { signed?: boolean; empty?: string; labelWidth?: string } = {}): HTMLElement {
  if (!items.length) return el("div", { class: "pa-empty" }, opts.empty ?? "—");
  const pos = Math.max(0, ...items.map((x) => x.value ?? 0));
  const neg = Math.max(0, ...items.map((x) => -(x.value ?? 0)));
  const span = pos + neg || 1;
  const zero = (neg / span) * 100;
  const box = el("div", { class: "pa-hbars", style: opts.labelWidth ? { "--pa-lw": opts.labelWidth } as any : undefined });
  for (const x of items) {
    const v = x.value ?? 0;
    const w = (Math.abs(v) / span) * 100;
    const bar = el("i", { class: v < 0 && opts.signed ? "neg" : x.muted ? "mut" : "", style: { left: `${v < 0 ? zero - w : zero}%`, width: `${w}%` } });
    box.append(el("div", { class: `pa-hb${x.onclick ? " click" : ""}`, title: x.title ?? `${x.label}: ${x.text ?? fmt(x.value)}`, onclick: x.onclick },
      el("span", { class: "pa-hl" }, x.label),
      el("span", { class: "pa-ht" }, neg > 0 ? el("span", { class: "pa-h0", style: { left: `${zero}%` } }) : null, bar),
      el("span", { class: `pa-hv${opts.signed && v ? (v > 0 ? " up" : " down") : ""}` }, x.text ?? fmt(x.value))));
  }
  return box;
}

/** Two bars per row (Port in blue, Bmrk in the second series colour), e.g. "Outperformance". */
export function pairBars(rows: { label: string; a: number | null; b: number | null }[], fmt: (x: number | null) => string, names: [string, string]): HTMLElement {
  const vals = rows.flatMap((r) => [r.a ?? 0, r.b ?? 0]);
  const pos = Math.max(0, ...vals), neg = Math.max(0, ...vals.map((x) => -x));
  const span = pos + neg || 1, zero = (neg / span) * 100;
  const bar = (v: number | null, cls: string) => {
    const w = (Math.abs(v ?? 0) / span) * 100;
    return el("i", { class: cls, style: { left: `${(v ?? 0) < 0 ? zero - w : zero}%`, width: `${w}%` } });
  };
  return el("div", { class: "pa-pairs" },
    el("div", { class: "pa-legend" }, legendItem(SERIES(0), names[0]), legendItem("var(--pa-bench)", names[1])),
    ...rows.map((r) => el("div", { class: "pa-pair", title: `${r.label}: ${names[0]} ${fmt(r.a)} · ${names[1]} ${fmt(r.b)}` },
      el("span", { class: "pa-hl" }, r.label),
      el("span", { class: "pa-pt" }, neg > 0 ? el("span", { class: "pa-h0", style: { left: `${zero}%` } }) : null, bar(r.a, "a"), bar(r.b, "b")),
      el("span", { class: "pa-pv" }, el("span", {}, fmt(r.a)), el("span", { class: "muted" }, fmt(r.b))))));
}

export const legendItem = (color: string, label: string) => el("span", { class: "pa-li" }, el("i", { style: { background: color } }), label);

/** A donut of shares (values ≥ 0), the centre showing `center`; legend at the right with the percentages. */
export function donut(items: { label: string; value: number; color?: string }[], center: [string, string], fmt: (x: number) => string): HTMLElement {
  const tot = items.reduce((s, x) => s + Math.max(0, x.value), 0);
  const R = 46, r = 30, C = 60;
  const g = svg("svg", { viewBox: "0 0 120 120", class: "pa-donut", role: "img" });
  let a0 = -Math.PI / 2;
  items.forEach((x, i) => {
    const v = Math.max(0, x.value);
    if (!tot || !v) return;
    const a1 = a0 + (v / tot) * Math.PI * 2 - (v === tot ? 1e-4 : 0);
    const large = a1 - a0 > Math.PI ? 1 : 0;
    const p = (rad: number, ang: number) => `${C + rad * Math.cos(ang)} ${C + rad * Math.sin(ang)}`;
    const path = svg("path", { d: `M ${p(R, a0)} A ${R} ${R} 0 ${large} 1 ${p(R, a1)} L ${p(r, a1)} A ${r} ${r} 0 ${large} 0 ${p(r, a0)} Z`,
      style: `fill:${x.color ?? SERIES(i)}`, class: "pa-arc" });
    path.append(svg("title", {}, `${x.label}: ${fmt(v / tot)}`));
    g.append(path);
    a0 = a1;
  });
  g.append(svg("text", { x: C, y: C - 2, class: "pa-dc1", "text-anchor": "middle" }, center[0]),
    svg("text", { x: C, y: C + 11, class: "pa-dc2", "text-anchor": "middle" }, center[1]));
  return el("div", { class: "pa-donut-w" }, g,
    el("div", { class: "pa-dleg" }, ...items.map((x, i) => el("div", { class: "pa-dli" },
      el("i", { style: { background: x.color ?? SERIES(i) } }), el("span", { class: "pa-dll" }, x.label),
      el("span", { class: "pa-dlv" }, tot ? fmt(Math.max(0, x.value) / tot) : "—")))));
}

/** Draws an SVG at its host's real width and redraws it when that changes, so axis text and strokes keep their pixel
 *  size (a fixed viewBox stretched across a wide card scales them up). `before` = the node it goes in front of. */
function fitWidth(host: HTMLElement, draw: (W: number) => SVGSVGElement, before: Node | null = null, minW = 300, initW = 720) {
  let lastW = initW;
  let cur = draw(initW);
  host.insertBefore(cur, before);
  if (typeof ResizeObserver === "undefined") return;
  new ResizeObserver(() => {
    const w = Math.max(minW, Math.round(host.clientWidth));
    if (!host.clientWidth || Math.abs(w - lastW) < 4) return;
    lastW = w;
    const next = draw(w);
    cur.replaceWith(next);
    cur = next;
  }).observe(host);
}

/** Grouped vertical bars: one group per category, one bar per series, around zero. */
export function vbars(cats: string[], series: { name: string; color: string; values: (number | null)[] }[], fmt: (x: number) => string, height = 220): HTMLElement {
  const H = height, L = 48, B = 46, T = 10;
  const all = series.flatMap((s) => s.values.filter((x): x is number => x != null));
  const ticks = niceTicks(Math.min(0, ...all), Math.max(0, ...all), 4);
  const lo = ticks[0], hi = ticks[ticks.length - 1];
  const y = (v: number) => T + (H - T - B) * (1 - (v - lo) / (hi - lo || 1));
  const need = cats.length * (series.length * 14 + 18) + 60;
  const draw = (Wh: number) => {
    const W = Math.max(need, Wh);
    const g = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "pa-svg", role: "img" });
    for (const tv of ticks) {
      g.append(svg("line", { x1: L, x2: W - 6, y1: y(tv), y2: y(tv), class: tv === 0 ? "zl" : "gl" }),
        svg("text", { x: L - 5, y: y(tv) + 3, class: "ax", "text-anchor": "end" }, fmt(tv)));
    }
    const gw = (W - L - 10) / Math.max(1, cats.length);
    const bw = Math.min(28, (gw - 8) / Math.max(1, series.length));
    cats.forEach((c, i) => {
      const x0 = L + 4 + i * gw + (gw - bw * series.length) / 2;
      series.forEach((s, k) => {
        const v = s.values[i];
        if (v == null) return;
        const r = svg("rect", { x: x0 + k * bw, y: Math.min(y(v), y(0)), width: Math.max(1, bw - 1), height: Math.max(0.5, Math.abs(y(v) - y(0))), style: `fill:${s.color}` });
        r.append(svg("title", {}, `${c} · ${s.name}: ${fmt(v)}`));
        g.append(r);
      });
      const lbl = c.length > 14 ? `${c.slice(0, 13)}…` : c;
      const cx = L + 4 + i * gw + gw / 2;
      g.append(gw > 90 ? svg("text", { x: cx, y: H - B + 14, class: "ax", "text-anchor": "middle" }, lbl)
        : svg("text", { x: cx, y: H - B + 12, class: "ax", "text-anchor": "end", transform: `rotate(-35 ${cx} ${H - B + 12})` }, lbl));
    });
    return g;
  };
  const box = el("div", { class: "pa-chart" }, el("div", { class: "pa-legend" }, ...series.map((s) => legendItem(s.color, s.name))));
  fitWidth(box, draw);
  return box;
}

export interface LineSeries { name: string; color: string; values: (number | null)[]; dash?: boolean; width?: number }

/** Line chart over x labels (dates) or numbers, with y ticks, an optional zero line and a hover read-out of every series
 *  at the nearest point. `points` marks extra dots (e.g. the current portfolio on a frontier). With numeric x the points
 *  are joined in x order. */
export function lineChart(xs: (string | number)[], series: LineSeries[], o: {
  yFmt: (x: number) => string; xFmt?: (x: string | number) => string; height?: number; numericX?: boolean; dots?: boolean;
  points?: { x: number; y: number; label: string; color?: string }[]; yZero?: boolean;
}): HTMLElement {
  const H = o.height ?? 240, L = 54, R = 12, T = 12, B = 26;
  const ys = series.flatMap((s) => s.values.filter((v): v is number => v != null)).concat((o.points ?? []).map((p) => p.y));
  if (!ys.length || !xs.length) return el("div", { class: "pa-empty" }, t("Sem dados para o gráfico", "No data to chart"));
  if (o.numericX) {  // join the points left to right
    const ord = xs.map((_, i) => i).sort((a, b) => (xs[a] as number) - (xs[b] as number));
    xs = ord.map((i) => xs[i]);
    series = series.map((s) => ({ ...s, values: ord.map((i) => s.values[i]) }));
  }
  let lo = Math.min(...ys), hi = Math.max(...ys);
  if (o.yZero) { lo = Math.min(0, lo); hi = Math.max(0, hi); }
  const ticks = niceTicks(lo, hi, 5);
  lo = ticks[0]; hi = ticks[ticks.length - 1];
  const xn = o.numericX ? (xs as number[]).concat((o.points ?? []).map((p) => p.x)) : [];
  const xlo = o.numericX ? Math.min(...xn) : 0, xhi = o.numericX ? Math.max(...xn) : xs.length - 1;
  const xticks = o.numericX ? niceTicks(xlo, xhi, 6) : [];
  const X0 = o.numericX ? xticks[0] : 0, X1 = o.numericX ? xticks[xticks.length - 1] : Math.max(1, xs.length - 1);
  const py = (v: number) => T + (H - T - B) * (1 - (v - lo) / (hi - lo || 1));
  const xf = o.xFmt ?? ((x) => String(x));
  const tip = el("div", { class: "pa-tip", hidden: true });
  const wrap = el("div", { class: "pa-chart pa-linew" },
    series.length > 1 ? el("div", { class: "pa-legend" }, ...series.map((s) => legendItem(s.color, s.name))) : null, tip);
  const draw = (W: number) => {
    const pxv = (v: number) => L + (W - L - R) * ((v - X0) / (X1 - X0 || 1));
    const px = (i: number) => (o.numericX ? pxv(xs[i] as number) : L + (W - L - R) * (i / (X1 - X0 || 1)));
    const g = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "pa-svg pa-line", role: "img" });
    for (const tv of ticks) g.append(svg("line", { x1: L, x2: W - R, y1: py(tv), y2: py(tv), class: tv === 0 ? "zl" : "gl" }),
      svg("text", { x: L - 5, y: py(tv) + 3, class: "ax", "text-anchor": "end" }, o.yFmt(tv)));
    if (o.numericX) {
      xticks.forEach((tv, k) => g.append(svg("text", { x: pxv(tv), y: H - 8, class: "ax",
        "text-anchor": k === 0 ? "start" : k === xticks.length - 1 ? "end" : "middle" }, xf(tv))));
    } else {
      const n = Math.min(Math.max(2, Math.floor(W / 110)), xs.length);
      for (let k = 0; k < n; k++) {
        const i = n === 1 ? 0 : Math.round((k * (xs.length - 1)) / (n - 1));
        g.append(svg("text", { x: px(i), y: H - 8, class: "ax", "text-anchor": k === 0 ? "start" : k === n - 1 ? "end" : "middle" }, xf(xs[i])));
      }
    }
    for (const s of series) {
      let d = "", pen = false;  // pen: the previous point was drawn, so this one continues the line
      s.values.forEach((v, i) => {
        if (v == null) { pen = false; return; }
        d += `${pen ? "L" : "M"}${px(i).toFixed(1)} ${py(v).toFixed(1)} `;
        pen = true;
      });
      g.append(svg("path", { d: d.trim(), class: `pa-ln${s.dash ? " dash" : ""}`, style: `stroke:${s.color};stroke-width:${s.width ?? 1.6}` }));
      if (o.dots) s.values.forEach((v, i) => { if (v != null) g.append(svg("circle", { cx: px(i), cy: py(v), r: 2.6, style: `fill:${s.color}` })); });
    }
    for (const p of o.points ?? []) {
      const c = svg("circle", { cx: pxv(p.x), cy: py(p.y), r: 4.5, class: "pa-dot", style: `fill:${p.color ?? "var(--warn)"}` });
      c.append(svg("title", {}, p.label));
      g.append(c, svg("text", { x: pxv(p.x) + 7, y: py(p.y) - 6, class: "ax pa-ptl" }, p.label));
    }
    // hover read-out
    const vline = svg("line", { y1: T, y2: H - B, class: "pa-cross", visibility: "hidden" });
    const hit = svg("rect", { x: L, y: T, width: W - L - R, height: H - T - B, class: "pa-hit" });
    g.append(vline, hit);
    hit.addEventListener("mousemove", (e) => {
      const box = g.getBoundingClientRect();
      const fx = ((e.clientX - box.left) / box.width) * W;
      let best = 0, bd = Infinity;
      xs.forEach((_, i) => { const dd = Math.abs(px(i) - fx); if (dd < bd) { bd = dd; best = i; } });
      vline.setAttribute("x1", String(px(best))); vline.setAttribute("x2", String(px(best))); vline.setAttribute("visibility", "visible");
      tip.replaceChildren(el("div", { class: "pa-tip-x" }, xf(xs[best])),
        ...series.map((s) => el("div", {}, legendItem(s.color, `${s.name}: ${s.values[best] == null ? "—" : o.yFmt(s.values[best] as number)}`))));
      tip.hidden = false;
      const left = (px(best) / W) * box.width;
      tip.style.left = `${Math.min(box.width - 170, left + 10)}px`;
      tip.style.top = "22px";
    });
    hit.addEventListener("mouseleave", () => { vline.setAttribute("visibility", "hidden"); tip.hidden = true; });
    return g;
  };
  fitWidth(wrap, draw, tip);
  return wrap;
}

/** Sub-tabs of a report (folder tabs, kit .bb-folder-tabs): Overview | Factor Risk | …; `pick` swaps the content. */
export function subTabs(items: [id: string, label: string][], cur: string, pick: (id: string) => void): HTMLElement {
  const box = el("div", { class: "bb-folder-tabs pa-subtabs", role: "tablist" });
  const paint = (id: string) => box.querySelectorAll<HTMLElement>("button").forEach((b) => b.setAttribute("aria-current", b.dataset.id === id ? "page" : "false"));
  box.append(...items.map(([id, label]) => el("button", { type: "button", "data-id": id, role: "tab", onclick: () => { paint(id); pick(id); } }, label)));
  paint(cur);
  return box;
}

/** "Portfolio Info" style box: a caps title and label / value lines. */
export const infoBox = (title: string, rows: [string, string | Node, string?][]) =>
  el("section", { class: "pa-info" }, el("div", { class: "pa-info-h" }, title),
    ...rows.map(([l, v, tip]) => el("div", { class: "pa-info-r", title: tip }, el("span", { class: "pa-info-l" }, l), el("span", { class: "pa-info-v" }, v))));

/** The big-figure strip at the top of TEV / ATTR (reference): label over a large value, optional bar and foot. */
export const bigStat = (label: string, value: string, o: { cls?: string; foot?: string | Node; share?: number | null; title?: string } = {}) =>
  el("div", { class: "pa-big", title: o.title },
    el("div", { class: "pa-big-l" }, label),
    el("div", { class: `pa-big-v ${o.cls ?? ""}`.trim() }, value),
    o.share != null ? el("div", { class: "pa-big-bar" }, el("i", { style: { width: `${Math.max(0, Math.min(1, o.share)) * 100}%` } })) : null,
    o.foot ? el("div", { class: "pa-big-f" }, o.foot) : null);

// ---------------------------------------------------------------- reference look (Portfolio & Risk Analytics screens)

type Kid = Node | string | null | false | undefined;
const kidsOf = (xs: Kid[]) => xs.filter((x): x is Node | string => x !== null && x !== undefined && x !== false);

/** A summary box ("Total Active Risk", "Top CTEV (%) by Factor Group"…): bold title, then its rows. */
export const sumBox = (title: string, ...body: Kid[]) =>
  el("section", { class: "px-box" }, el("div", { class: "px-box-t" }, title), ...kidsOf(body));

/** The summary row: boxes side by side (`cols` = CSS grid columns). */
export const sumRow = (cols: string, ...boxes: Kid[]) => el("div", { class: "px-sum", style: { gridTemplateColumns: cols } }, ...kidsOf(boxes));

export interface KvBar { label: string; value: number | null; title?: string; onclick?: () => void; color?: string }

/** "Label   value  ██████" rows of the summary boxes: orange label, the value, then a bar ∝ |value| (the reference blue,
 *  or green / red by sign with `signColors`). `max` fixes the full-width value (default: the largest |value|). */
export function kvBars(items: KvBar[], fmt: (x: number | null) => string, o: { signColors?: boolean; max?: number; labelW?: string } = {}): HTMLElement {
  if (!items.length) return el("div", { class: "pa-empty" }, "—");
  const max = o.max ?? Math.max(1e-12, ...items.map((i) => Math.abs(i.value ?? 0)));
  return el("div", { class: "px-kvb", style: o.labelW ? { gridTemplateColumns: `${o.labelW} auto minmax(40px, 1fr)` } : undefined }, ...items.map((it) => {
    const v = it.value ?? 0;
    const color = it.color ?? (o.signColors ? (v < 0 ? "var(--down)" : "var(--up)") : "var(--pa-blue)");
    return el("div", { class: `px-kvb-r${it.onclick ? " click" : ""}`, title: it.title ?? it.label, onclick: it.onclick },
      el("span", { class: "px-kvb-l" }, it.label), el("span", { class: "px-kvb-v" }, fmt(it.value)),
      el("span", { class: "px-kvb-b" }, el("i", { style: { width: `${Math.min(100, (Math.abs(v) / max) * 100)}%`, background: color } })));
  }));
}

/** "Portfolio Info" of the reference: an orange title, then an Attribute | Value table (orange labels). */
export const kvTable = (title: string, head: [string, string], rows: [string, string | Node, string?][]) =>
  el("section", { class: "px-panel" }, el("div", { class: "px-sec-t" }, title),
    el("table", { class: "grid px-kv" },
      el("thead", {}, el("tr", {}, el("th", {}, head[0]), el("th", { class: "n" }, head[1]))),
      el("tbody", {}, ...rows.map(([l, v, tip]) => el("tr", { title: tip }, el("td", { class: "px-kv-l" }, l), el("td", { class: "n" }, v))))));

/** A titled panel of the reference screens ("Top 15 CTEV by Factor"): orange title strip (optional note at its right,
 *  optional tools), then the body. */
export const refPanel = (title: string, note: string | null, ...body: Kid[]) =>
  el("section", { class: "px-panel" }, el("div", { class: "px-sec-t" }, el("span", {}, title), note ? el("span", { class: "px-sec-n" }, note) : null),
    ...kidsOf(body));

/** The BI dashboard's donut (reference 5): legend at the left (dot + name), the ring with every slice's value outside,
 *  on a leader line. `fmt` formats a share of the total. */
export function donutOut(items: { label: string; value: number; color?: string }[], fmt: (share: number) => string): HTMLElement {
  const tot = items.reduce((s, x) => s + Math.max(0, x.value), 0);
  const W = 300, H = 180, C = { x: 150, y: 90 }, R = 54, r = 34;
  const g = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "px-donut", role: "img" });
  const labels: { x: number; y: number; side: 1 | -1; ax: number; ay: number; text: string; color: string }[] = [];
  let a0 = -Math.PI / 2;
  items.forEach((x, i) => {
    const v = Math.max(0, x.value);
    if (!tot || !v) return;
    const color = x.color ?? SERIES(i);
    const a1 = a0 + (v / tot) * Math.PI * 2 - (v === tot ? 1e-4 : 0);
    const large = a1 - a0 > Math.PI ? 1 : 0;
    const p = (rad: number, ang: number) => `${C.x + rad * Math.cos(ang)} ${C.y + rad * Math.sin(ang)}`;
    const path = svg("path", { d: `M ${p(R, a0)} A ${R} ${R} 0 ${large} 1 ${p(R, a1)} L ${p(r, a1)} A ${r} ${r} 0 ${large} 0 ${p(r, a0)} Z`, style: `fill:${color}`, class: "pa-arc" });
    path.append(svg("title", {}, `${x.label}: ${fmt(v / tot)}`));
    g.append(path);
    const m = (a0 + a1) / 2;
    const side = Math.cos(m) >= 0 ? 1 : -1;
    labels.push({ ax: C.x + (R + 1) * Math.cos(m), ay: C.y + (R + 1) * Math.sin(m), x: C.x + side * (R + 22), y: C.y + (R + 12) * Math.sin(m), side, text: fmt(v / tot), color });
    a0 = a1;
  });
  // labels of one side kept 11px apart, inside the box
  for (const side of [1, -1] as const) {
    const ls = labels.filter((l) => l.side === side).sort((a, b) => a.y - b.y);
    for (let k = 1; k < ls.length; k++) ls[k].y = Math.max(ls[k].y, ls[k - 1].y + 11);
    const over = ls.length ? ls[ls.length - 1].y - (H - 6) : 0;
    if (over > 0) for (const l of ls) l.y -= over;
    for (let k = ls.length - 2; k >= 0; k--) ls[k].y = Math.min(ls[k].y, ls[k + 1].y - 11);
  }
  for (const l of labels) {
    g.append(svg("polyline", { points: `${l.ax},${l.ay} ${l.x - l.side * 8},${l.y} ${l.x - l.side * 2},${l.y}`, class: "px-lead-l" }),
      svg("text", { x: l.x, y: l.y + 3, class: "px-dlab", "text-anchor": l.side > 0 ? "start" : "end" }, l.text));
  }
  return el("div", { class: "px-donut-w" },
    el("div", { class: "px-dleg" }, ...items.map((x, i) => el("div", { class: "px-dli", title: `${x.label}: ${tot ? fmt(Math.max(0, x.value) / tot) : "—"}` },
      el("i", { style: { background: x.color ?? SERIES(i) } }), el("span", {}, x.label)))),
    el("div", { class: "px-donut-s" }, g));
}

/** Horizontal bars around zero, one per item, with a dot legend and an axis (reference 5 "Attribution Effects"). */
export function effectBars(items: { label: string; value: number | null; color: string }[], fmt: (x: number) => string, caption = ""): HTMLElement {
  const box = el("div", { class: "px-eff" },
    el("div", { class: "px-eff-leg" }, ...items.map((x) => el("div", {}, el("i", { style: { background: x.color } }), x.label))));
  const vals = items.map((x) => x.value ?? 0);
  const mx = Math.max(1e-9, ...vals.map(Math.abs));
  const step = niceStep(mx);
  const lim = Math.ceil(mx / step) * step;
  const draw = (W: number) => {
    const H = 34 + items.length * 18, L = 12, Rr = 12, T = 6, B = 26;
    const px = (v: number) => L + ((v + lim) / (2 * lim)) * (W - L - Rr);
    const g = svg("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, class: "px-eff-svg", role: "img" });
    for (let v = -lim; v <= lim + 1e-12; v += step) {
      g.append(svg("line", { x1: px(v), x2: px(v), y1: T, y2: H - B, class: Math.abs(v) < 1e-12 ? "px-ax0" : "px-grid" }),
        svg("text", { x: px(v), y: H - B + 12, class: "ax", "text-anchor": "middle" }, fmt(v)));
    }
    items.forEach((x, i) => {
      const v = x.value ?? 0, y = T + 4 + i * 18;
      const rct = svg("rect", { x: Math.min(px(0), px(v)), y, width: Math.max(1, Math.abs(px(v) - px(0))), height: 10, style: `fill:${x.color}` });
      rct.append(svg("title", {}, `${x.label}: ${x.value == null ? "—" : fmt(v)}`));
      g.append(rct);
    });
    if (caption) g.append(svg("text", { x: W / 2, y: H - 2, class: "px-eff-cap", "text-anchor": "middle" }, caption));
    return g;
  };
  const host = el("div", { class: "px-eff-host" });
  box.append(host);
  fitWidth(host, draw, null, 220, 360);
  return box;
}

function niceStep(mx: number): number {
  const raw = mx / 2;
  const p = 10 ** Math.floor(Math.log10(raw));
  const m = raw / p;
  return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 5 ? 5 : 10) * p;
}
