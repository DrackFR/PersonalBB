// DESC's profile page and chrome as the terminal draws them (reference: "GOOGL US Equity DES", 2026-12-12): the title
// line ("< > | NAME Equity ▾ | DES ▾ | Related Functions Menu"), the company and classification lines, the business
// summary, and three columns on one row grid: Price Chart, Estimates / Dividend, Corporate Info / Management /
// Depositary Receipts. Every measure in des.css is in --du, one pixel of the reference picture.
import { num, t } from "../format";
import { settings } from "../state";
import type { View } from "../types";
import { el } from "../ui";

export interface Bar { date: string; close: number | null; adj_close?: number | null; high?: number | null; low?: number | null; volume?: number | null; split_adj?: number; close_raw?: number | null }

/** /api/des/<ticker> (desprofile.py). */
export interface DesProfile {
  name: string | null; figi_name: string | null; figi: string | null; currency: string | null;
  industry: string | null; sector: string | null; description: string | null; website: string | null;
  city: string | null; state: string | null; country: string | null; employees: number | null;
  officers: { name: string; title: string | null }[];
  earnings: { date: string; estimated: boolean | null } | null;
  pe: number | null; pe_est: number | null; est_period: string | null; eps_ttm: number | null; eps_est: number | null; peg: number | null;
  dividend_rate: number | null; dividend_yield: number | null;
  market_cap: number | null; shares: number | null; float: number | null;
  short: number | null; short_pct: number | null; short_ratio: number | null; beta: number | null; multi_share: boolean | null;
  governance: Record<string, number>; source: string; ingested_at: string | null;
}

export interface PriceStats {
  last: number; date: string; chg: number | null; pct: number | null;
  hi: { date: string; value: number } | null; lo: { date: string; value: number } | null;
  ytd: number | null; ytdPct: number | null; tr12: number | null; volume: number | null; all: Bar[];
}

/** Closes (and ranges) in today's shares: US bars carry each bar's factor of later splits (split_adj, from the split
 *  events); sources that already give split-adjusted closes send none. A B3 bar with close_raw is already restated by
 *  the worker (contract prices.v1): never divided again. */
function splitAdjusted(b: Bar[]): Bar[] {
  return b.map((x) => (x.split_adj && x.close != null && x.close_raw == null
    ? { ...x, close: x.close / x.split_adj, high: x.high != null ? x.high / x.split_adj : x.high, low: x.low != null ? x.low / x.split_adj : x.low }
    : x));
}

/** Price figures from daily bars: 1-day change, 52-week high/low (of the day's range when the bar has one) with dates,
 *  year to date, 12-month total return. The 52-week and 12-month figures need a year of bars; with less they are left
 *  out. */
export function priceStats(bars: Bar[]): PriceStats | null {
  const b = splitAdjusted(bars.filter((x) => x.close != null).sort((x, y) => (x.date < y.date ? -1 : x.date > y.date ? 1 : 0)));
  if (!b.length) return null;
  const last = b[b.length - 1], prev = b[b.length - 2];
  const cut = new Date(Date.parse(last.date) - 365 * 864e5).toISOString().slice(0, 10);
  const full = b[0].date <= cut;
  const yr = b.filter((x) => x.date >= cut);
  const top = (x: Bar) => (x.high != null && x.high >= x.close! ? x.high : x.close!);
  const bot = (x: Bar) => (x.low != null && x.low > 0 && x.low <= x.close! ? x.low : x.close!);
  const hi = full ? yr.reduce((a, x) => (top(x) > top(a) ? x : a), yr[0]) : null;
  const lo = full ? yr.reduce((a, x) => (bot(x) < bot(a) ? x : a), yr[0]) : null;
  const ytdBase = [...b].reverse().find((x) => x.date < `${last.date.slice(0, 4)}-01-01`);
  const adj = (x: Bar) => x.adj_close ?? x.close!;
  const yearAgo = full ? yr[0] : undefined;
  return {
    last: last.close!, date: last.date, chg: prev ? last.close! - prev.close! : null, pct: prev ? (last.close! / prev.close! - 1) * 100 : null,
    hi: hi && { date: hi.date, value: top(hi) }, lo: lo && { date: lo.date, value: bot(lo) },
    ytd: ytdBase ? last.close! - ytdBase.close! : null, ytdPct: ytdBase ? (last.close! / ytdBase.close! - 1) * 100 : null,
    tr12: yearAgo ? (adj(last) / adj(yearAgo) - 1) * 100 : null, volume: last.volume ?? null, all: b,
  };
}

const SVG = "http://www.w3.org/2000/svg";
export const svgEl = <K extends keyof SVGElementTagNameMap>(tag: K, attrs: Record<string, string | number>) => {
  const n = document.createElementNS(SVG, tag);
  for (const [k, x] of Object.entries(attrs)) n.setAttribute(k, String(x));
  return n;
};
const glyph = (box: string, d: string, cls: string) => {
  const svg = svgEl("svg", { viewBox: box, class: cls, "aria-hidden": "true" });
  svg.append(svgEl("path", { d }));
  return svg;
};

/** One year of closes as the terminal's small chart: a navy area under a pale line, round figures on the right-hand
 *  scale, quarter months and years below. Drawn at the host's size. */
export function drawChart(host: HTMLElement, bars: Bar[]) {
  const W = Math.round(host.clientWidth), H = Math.round(host.clientHeight);
  if (W < 50 || H < 40) return;
  const k = W / 482;                     // the chart is 482 reference pixels wide
  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, class: "des-chart", "aria-hidden": "true" });
  const v = bars.map((x) => x.close!);
  if (v.length < 2) { host.replaceChildren(svg); return; }
  const bottom = H - 32 * k, top = 8 * k;
  const min = Math.min(...v), max = Math.max(...v);
  const ticks = Math.max(2, Math.min(6, Math.floor((bottom - top) / 13)));
  const raw = (max - min || Math.abs(max) || 1) / ticks;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].find((m) => m * mag >= raw)! * mag;
  const lo = Math.floor(min / step) * step, hi = Math.ceil(max / step) * step || lo + step;
  const y = (p: number) => top + ((hi - p) / (hi - lo || 1)) * (bottom - top);
  const dp = step < 1 ? 2 : Number.isInteger(step) ? 0 : 1;
  // room for the widest price label ("425" fits the reference's margin, "90,000" needs more)
  const right = W - Math.max(38 * k, 10 * k + num(hi, dp).length * Math.max(4.4, 8 * k));
  const x = (i: number) => (i / (v.length - 1)) * right;
  const text = (s: string, tx: number, ty: number, anchor: string) => {
    const n = svgEl("text", { x: tx.toFixed(1), y: ty.toFixed(1), "text-anchor": anchor, class: "des-ct" });
    n.textContent = s;
    svg.append(n);
  };
  const line = (x1: number, y1: number, x2: number, y2: number) =>
    svg.append(svgEl("line", { x1: x1.toFixed(1), y1: y1.toFixed(1), x2: x2.toFixed(1), y2: y2.toFixed(1), class: "des-cax" }));
  const pts = v.map((p, i) => `${x(i).toFixed(1)},${y(p).toFixed(1)}`).join(" ");
  svg.append(svgEl("polygon", { points: `0,${bottom} ${pts} ${right.toFixed(1)},${bottom}`, class: "des-ca" }),
    svgEl("polyline", { points: pts, class: "des-cl" }));
  line(right + 3 * k, top, right + 3 * k, bottom);
  line(0, bottom, right + 3 * k, bottom);
  for (let p = lo; p <= hi + step / 1e3; p += step) {
    line(right + 3 * k, y(p), right + 7 * k, y(p));
    text(num(p, dp), right + 9 * k, y(p) + 5 * k, "start");
  }
  // quarter months under the middle of the month, years under the middle of their stretch with a mark between them
  const spans = (key: (d: string) => string) => {
    const out: { key: string; from: number; to: number }[] = [];
    bars.forEach((b, i) => {
      const id = key(b.date);
      if (out[out.length - 1]?.key === id) out[out.length - 1].to = i;
      else out.push({ key: id, from: i, to: i });
    });
    return out;
  };
  const locale = settings.lang === "en" ? "en-US" : "pt-BR";
  for (const s of spans((d) => d.slice(0, 7))) {
    if (Number(s.key.slice(5)) % 3 || s.to - s.from < 8) continue;
    const at = Math.min(right - 14 * k, Math.max(14 * k, x((s.from + s.to) / 2)));
    line(at, bottom, at, bottom + 3 * k);
    const m = new Date(`${s.key}-15T12:00:00`).toLocaleDateString(locale, { month: "short" }).replace(".", "");
    text(m[0].toUpperCase() + m.slice(1), at, bottom + 15 * k, "middle");
  }
  for (const s of spans((d) => d.slice(0, 4))) {
    if (s.from > 0) line(x(s.from), bottom + 21 * k, x(s.from), bottom + 32 * k);
    if (x(s.to) - x(s.from) > 36 * k) text(s.key, Math.max(16 * k, x((s.from + s.to) / 2)), bottom + 31 * k, "middle");
  }
  host.replaceChildren(svg);
}

/** "08/31/23" (English) or "31/08/23". */
export function shortDate(d: string | null | undefined): string | null {
  const m = /^(\d{4})-(\d\d)-(\d\d)/.exec(d ?? "");
  if (!m) return null;
  return settings.lang === "en" ? `${m[2]}/${m[3]}/${m[1].slice(2)}` : `${m[3]}/${m[2]}/${m[1].slice(2)}`;
}

/** "1,727.9B" / "46.2M". */
export function abbrev(x: number | null | undefined, millions = false): string | null {
  if (x == null || !Number.isFinite(x)) return null;
  if (!millions && Math.abs(x) >= 1e9) return `${num(x / 1e9, 1)}B`;
  if (Math.abs(x) >= 1e5) return `${num(x / 1e6, 1)}M`;
  return num(x, 0);
}

/** The terminal prints no leading zero before the decimals of a change ("+.46%"). */
export const bare = (s: string) => s.replace(/^([+\-−]?)0([.,])/, "$1$2");

/** "ALPHABET INC-CL A" reads "ALPHABET INC-A Equity" on the title line. */
export const titleName = (name: string, key = "Equity") => `${name.toUpperCase().replace(/-CL /, "-")} ${key}`;

/** Section header: "8) Price Chart | GP »". The whole strip opens the function. */
export function sect(n: number, title: string, link?: { label: string; run: () => void }) {
  const kids = [el("span", { class: "dt-n" }, `${n})`), el("span", { class: "dt-t" }, title),
    ...(link ? [el("span", { class: "dt-ln" }, el("i", {}, "|"), link.label, el("i", {}, "»"))] : [])];
  return link ? el("button", { type: "button", class: "dt-h", "data-n": n, onclick: link.run }, ...kids)
    : el("div", { class: "dt-h", "data-n": n }, ...kids);
}

/** Label (amber), an optional middle mark at `at` reference pixels ("(USD)", a date) and the value at the right. */
export function row(label: string, value: string | null, o: { mid?: string | null; at?: number; midCls?: string; title?: string; cls?: string } = {}) {
  return el("div", { class: `dt-r ${o.cls ?? ""}`.trim(), title: o.title },
    el("span", { class: "dt-k", style: o.at ? { minWidth: `calc(${o.at} * var(--du))` } : {} }, label),
    o.mid ? el("span", { class: o.midCls ?? "dt-k" }, o.mid) : null,
    el("span", { class: `dt-v${value == null ? " missing" : ""}` }, value ?? "—"));
}

/** An empty line of the grid; `rule` draws the column's separator under it. */
export const gap = (rule = false) => el("div", { class: `dt-r dt-gap${rule ? " dt-rule" : ""}` });

/** The business summary in three lines ending "... More": the text is cut at a sentence, else at a word. */
export function summary(text: string, more: () => void): { el: HTMLElement; fit: () => void } {
  const body = el("span", {}, text);
  const p = el("p", { class: "dt-desc", title: text }, body, " ... ",
    el("button", { type: "button", class: "dt-more", onclick: more }, t("Mais", "More")));
  const fits = () => p.scrollHeight <= p.clientHeight + 1;
  const fit = () => {
    body.textContent = text;
    if (!p.isConnected || fits()) return;
    const words = text.split(" ");
    let a = 0, b = words.length;
    while (a < b) {
      const mid = Math.ceil((a + b) / 2);
      body.textContent = words.slice(0, mid).join(" ");
      if (fits()) a = mid;
      else b = mid - 1;
    }
    const cut = words.slice(0, a).join(" ");
    // the last whole sentence, when it keeps at least two thirds of what fits
    const stop = Math.max(cut.lastIndexOf(". "), cut.endsWith(".") ? cut.length - 1 : -1);
    body.textContent = stop > cut.length * 0.66 ? cut.slice(0, stop + 1) : cut;
  };
  return { el: p, fit };
}

/** The panel's title line as the terminal's: the panel's own back / forward, security field, function picker, options
 *  and help, restyled by des.css, plus "Related Functions Menu" and "Message". Undone when the panel moves on. */
export function terminalChrome(v: View, key?: string): { name: (n: string) => void } {
  const panel = v.header?.closest<HTMLElement>(".panel") ?? null;
  const title = panel?.querySelector<HTMLElement>(":scope > .ptitle") ?? null;
  if (!panel || !title) return { name: () => {} };
  const rel = el("button", { type: "button", class: "dt-rel", "data-tauri-drag-region": "false",
    onclick: (e: Event) => { e.stopPropagation(); (e.currentTarget as HTMLElement).dispatchEvent(new CustomEvent("pbb:related", { bubbles: true })); } },
    t("Menu de funções relacionadas", "Related Functions Menu"), glyph("0 0 10 12", "M1 1l4 4 4-4M1 6l4 4 4-4", "dt-chev"));
  const msg = el("button", { type: "button", class: "dt-msg", "data-tauri-drag-region": "false", onclick: (e: Event) => { e.stopPropagation(); v.run("IB"); } },
    glyph("0 0 18 13", "M0 0h18v13H0zM1 1.6V12h16V1.6L9 8z", "dt-env"), t("Mensagem", "Message"));
  panel.classList.add("des-term");
  title.append(rel, msg);
  let box: HTMLElement | null = null;
  v.onDispose(() => {
    panel.classList.remove("des-term");
    rel.remove();
    msg.remove();
    if (box) delete box.dataset.name;
  });
  return { name: (n) => {
    box = title.querySelector<HTMLElement>(".psec .fa-sec");
    if (box) box.dataset.name = titleName(n, key);
  } };
}

/** "Mr. …" is already stripped by the worker; a title too long for the column ends in an ellipsis (des.css). */
export const officerRows = (p: DesProfile | null, open: () => void) => [0, 1, 2].flatMap((i) => {
  const o = p?.officers[i];
  return o
    ? [el("button", { type: "button", class: "dt-r dt-who", "data-n": 16 + i, onclick: open }, el("span", { class: "dt-n" }, `${16 + i})`), el("span", { class: "dt-k" }, o.name)),
       el("div", { class: "dt-r dt-role", title: o.title ?? "" }, o.title ?? "—")]
    : [gap(), gap()];
});
