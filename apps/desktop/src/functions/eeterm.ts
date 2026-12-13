// EE's two charts and its number formats, as the terminal draws them (reference: the user's "VOLKSWAGEN AG EE" capture,
// 2026-12-13): estimate (blue) against actual (orange) bars with the scale at the right, and the estimate (red) against
// the price (white) with a mark on each report date. SVG in pixels of the host; ee.css colours it.
import { num, t } from "../format";
import { settings } from "../state";

export type N = number | null;

const SVG = "http://www.w3.org/2000/svg";
function svg<K extends keyof SVGElementTagNameMap>(tag: K, attrs: Record<string, string | number>, text?: string): SVGElementTagNameMap[K] {
  const n = document.createElementNS(SVG, tag);
  for (const [k, x] of Object.entries(attrs)) n.setAttribute(k, String(x));
  if (text != null) n.textContent = text;
  return n;
}

/** "10/26/23" (day first in Portuguese). */
export function shortDate(iso: string | null | undefined): string | null {
  const m = /^(\d{4})-(\d\d)-(\d\d)/.exec(iso ?? "");
  if (!m) return null;
  return settings.lang === "en" ? `${m[2]}/${m[3]}/${m[1].slice(2)}` : `${m[3]}/${m[2]}/${m[1].slice(2)}`;
}

/** Round steps covering lo..hi, about `n` of them. */
export function ticks(lo: number, hi: number, n = 5): number[] {
  if (!(hi > lo)) return [lo];
  const raw = (hi - lo) / n, mag = 10 ** Math.floor(Math.log10(raw)), f = raw / mag;
  const step = (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * mag;
  const out: number[] = [];
  for (let x = Math.ceil(lo / step - 1e-9) * step; x <= hi + step * 1e-9; x += step) out.push(Math.abs(x) < step * 1e-9 ? 0 : x);
  return out;
}

/** The scale's figures: whole numbers when the steps are, B / M for amounts. */
function axisText(x: number, step: number): string {
  const a = Math.abs(x);
  if (a >= 1e9 || step >= 1e9) return `${num(x / 1e9, step >= 1e9 ? 0 : 1)}B`;
  if (a >= 1e6 || step >= 1e6) return `${num(x / 1e6, step >= 1e6 ? 0 : 1)}M`;
  return num(x, step >= 1 ? 0 : step >= 0.1 ? 1 : 2);
}

export interface Bar { label: string; est: N; act: N; gaap?: boolean }

/** Estimate and actual bars per period; the values stand at the right. */
export function trendChart(bars: Bar[], W: number, H: number, fs: number): SVGSVGElement {
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, class: "ee-svg" });
  const vals = bars.flatMap((b) => [b.est, b.act]).filter((x): x is number => x != null);
  if (!vals.length) {
    root.append(svg("text", { x: W / 2, y: H / 2, "text-anchor": "middle", class: "ee-none" }, t("Sem períodos.", "No periods.")));
    return root;
  }
  let lo = Math.min(0, ...vals), hi = Math.max(0, ...vals);
  if (hi === lo) hi = lo + 1;
  hi += (hi - lo) * 0.24;
  if (lo < 0) lo -= (hi - lo) * 0.06;
  const scale = ticks(lo, hi, 7), step = scale.length > 1 ? scale[1] - scale[0] : 1;
  const x0 = fs * 0.4, x1 = W - Math.max(fs * 2.4, ...scale.map((v) => axisText(v, step).length * fs * 0.58 + fs)), y0 = fs * 0.5, y1 = H - fs * 1.7;
  const y = (v: number) => y1 - ((v - lo) / (hi - lo)) * (y1 - y0);
  for (const v of scale) {
    root.append(svg("line", { x1: x0, x2: x1, y1: y(v), y2: y(v), class: "ee-gl" }));
    root.append(svg("path", { d: `M${x1} ${y(v)}l${fs * 0.45} ${-fs * 0.3}v${fs * 0.6}z`, class: "ee-tick" }));
    root.append(svg("text", { x: x1 + fs * 0.7, y: y(v) + fs * 0.34, class: "ee-ax" }, axisText(v, step)));
  }
  root.append(svg("line", { x1, x2: x1, y1: y0, y2: y1, class: "ee-axl" }));
  root.append(svg("line", { x1: x0, x2: x1, y1: y(0), y2: y(0), class: "ee-axl" }));
  const slot = (x1 - x0) / bars.length, bw = Math.min(fs * 1.7, slot * 0.36);
  const every = Math.ceil((fs * 2.8) / slot);
  bars.forEach((b, i) => {
    const cx = x0 + slot * (i + 0.5);
    const bar = (v: N, dx: number, cls: string, what: string) => {
      if (v == null) return;
      const r = svg("rect", { x: cx + dx, y: Math.min(y(v), y(0)), width: bw, height: Math.max(1, Math.abs(y(v) - y(0))), class: cls });
      r.append(svg("title", {}, `${b.label} · ${what}: ${Math.abs(v) >= 1e6 ? axisText(v, 1e8) : num(v, 3)}`));
      root.append(r);
    };
    bar(b.est, -bw - 0.5, "ee-est", t("estimado", "estimate"));
    bar(b.act, 0.5, b.gaap ? "ee-act ee-gaap" : "ee-act", b.gaap ? t("realizado (contábil)", "actual (GAAP)") : t("realizado", "actual"));
    if (i % every === 0) root.append(svg("text", { x: cx, y: H - fs * 0.45, "text-anchor": "middle", class: "ee-ax" }, b.label));
  });
  return root;
}

export interface Pt { date: string; value: number }
export interface Flag { date: string; good: boolean | null; tip: string }

const day = (iso: string) => Date.parse(`${iso.slice(0, 10)}T00:00:00Z`) / 864e5;

/** The estimate (steps, its own scale at the right) over the price (left scale), with the report dates marked "E". */
export function estimateChart(price: Pt[], est: Pt[], flags: Flag[], W: number, H: number, fs: number): SVGSVGElement {
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, class: "ee-svg" });
  const all = [...price, ...est];
  if (!all.length) {
    root.append(svg("text", { x: W / 2, y: H / 2, "text-anchor": "middle", class: "ee-none" }, t("Sem pontos no período.", "No points in the period.")));
    return root;
  }
  const d0 = Math.min(...all.map((p) => day(p.date))), d1 = Math.max(d0 + 1, ...all.map((p) => day(p.date)));
  const x0 = price.length ? fs * 3 : fs * 0.4, x1 = W - (est.length ? fs * 3.2 : fs * 0.4), y0 = fs * 0.4, y1 = H - fs * 1.7;
  const x = (iso: string) => x0 + ((day(iso) - d0) / (d1 - d0)) * (x1 - x0);
  // A scale with room above the lines for the legend and the marks.
  const axis = (pts: Pt[], side: "l" | "r") => {
    if (!pts.length) return null;
    let lo = Math.min(...pts.map((p) => p.value)), hi = Math.max(...pts.map((p) => p.value));
    if (hi === lo) { hi += Math.abs(hi) * 0.05 || 1; lo -= Math.abs(lo) * 0.05 || 1; }
    const span = hi - lo;
    hi += span * 0.55; lo -= span * 0.08;
    const y = (v: number) => y1 - ((v - lo) / (hi - lo)) * (y1 - y0);
    const scale = ticks(lo, hi, 5), step = scale.length > 1 ? scale[1] - scale[0] : 1;
    const ax = side === "l" ? x0 : x1, out = side === "l" ? -1 : 1, red = side === "r" ? " ee-red" : "";
    for (const v of scale) {
      if (side === "l" || !price.length) root.append(svg("line", { x1: x0, x2: x1, y1: y(v), y2: y(v), class: "ee-gl" }));
      root.append(svg("path", { d: `M${ax} ${y(v)}l${out * fs * 0.45} ${-fs * 0.3}v${fs * 0.6}z`, class: `ee-tick${red}` }));
      root.append(svg("text", { x: ax + out * fs * 0.7, y: y(v) + fs * 0.34, "text-anchor": side === "l" ? "end" : "start", class: "ee-ax" }, side === "r" && Math.abs(v) < 1e6 ? num(v, 2) : axisText(v, step)));
    }
    return y;
  };
  const py = axis(price, "l"), ey = axis(est, "r");
  root.append(svg("line", { x1: x0, x2: x0, y1: y0, y2: y1, class: "ee-axl" }));
  root.append(svg("line", { x1: x1, x2: x1, y1: y0, y2: y1, class: ey ? "ee-axl ee-red" : "ee-axl" }));
  root.append(svg("line", { x1: x0, x2: x1, y1, y2: y1, class: "ee-axl" }));
  // years under the axis (months when the whole span is inside one)
  const from = new Date(d0 * 864e5), to = new Date(d1 * 864e5), years = to.getUTCFullYear() - from.getUTCFullYear();
  const marks: { at: number; end: number; label: string }[] = [];
  if (d1 - d0 > 200) {
    for (let yr = from.getUTCFullYear(); yr <= to.getUTCFullYear(); yr++) {
      marks.push({ at: Math.max(d0, Date.UTC(yr, 0, 1) / 864e5), end: Math.min(d1, Date.UTC(yr, 11, 31) / 864e5), label: String(yr) });
    }
  } else {
    for (let m = from.getUTCMonth(); m <= to.getUTCMonth() + years * 12; m++) {
      const a = Date.UTC(from.getUTCFullYear(), m, 1), b = Date.UTC(from.getUTCFullYear(), m + 1, 0);
      marks.push({ at: Math.max(d0, a / 864e5), end: Math.min(d1, b / 864e5),
        label: new Intl.DateTimeFormat(settings.lang === "en" ? "en-US" : "pt-BR", { month: "short", timeZone: "UTC" }).format(a) });
    }
  }
  marks.forEach((m, i) => {
    const a = x0 + ((m.at - d0) / (d1 - d0)) * (x1 - x0), b = x0 + ((m.end - d0) / (d1 - d0)) * (x1 - x0);
    if (i > 0) root.append(svg("line", { x1: a, x2: a, y1, y2: y1 + fs * 1.4, class: "ee-axl" }));
    if (b - a > fs * 2.2) root.append(svg("text", { x: (a + b) / 2, y: H - fs * 0.45, "text-anchor": "middle", class: "ee-ax" }, m.label));
  });
  if (py) root.append(svg("path", { class: "ee-px", d: price.map((p, i) => `${i ? "L" : "M"}${x(p.date).toFixed(1)} ${py(p.value).toFixed(1)}`).join("") }));
  if (ey) {
    root.append(svg("path", { class: "ee-eline", d: est.map((p, i) => `${i ? "H" : "M"}${x(p.date).toFixed(1)}${i ? `V${ey(p.value).toFixed(1)}` : ` ${ey(p.value).toFixed(1)}`}`).join("") }));
    est.forEach((p, i) => {
      if (i && i < est.length - 1 && est[i - 1].value === p.value) return;
      const c = svg("circle", { cx: x(p.date), cy: ey(p.value), r: fs * 0.14, class: "ee-dot" });
      c.append(svg("title", {}, `${shortDate(p.date)}: ${num(p.value, 3)}`));
      root.append(c);
    });
  }
  // report marks: a square "E" above the line it belongs to, green when the report beat
  const near = (pts: Pt[], iso: string) => pts.reduce<Pt | null>((b, p) => (!b || Math.abs(day(p.date) - day(iso)) < Math.abs(day(b.date) - day(iso)) ? p : b), null);
  for (const f of flags) {
    if (day(f.date) < d0 || day(f.date) > d1) continue;
    const pp = near(price, f.date), ep = near(est, f.date);
    const onEst = ep && Math.abs(day(ep.date) - day(f.date)) < 10;
    const anchor = onEst && ey ? ey(ep.value) : py && pp ? py(pp.value) : y1;
    const side = fs * 1.15, cx = Math.min(x1 - side / 2, Math.max(x0 + side / 2, x(f.date)));
    const top = Math.max(y0, anchor - side * 2.1);
    const g = svg("g", { class: `ee-flag ${f.good == null ? "none" : f.good ? "good" : "bad"}` });
    g.append(svg("line", { x1: cx, x2: cx, y1: top + side, y2: anchor }),
      svg("rect", { x: cx - side / 2, y: top, width: side, height: side }),
      svg("text", { x: cx, y: top + side * 0.8, "text-anchor": "middle" }, "E"),
      svg("title", {}, f.tip));
    root.append(g);
  }
  return root;
}
