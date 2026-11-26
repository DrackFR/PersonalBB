// FRD — FX forward calculator (reference: the terminal's FRD screen): amber control block (currencies, sources, pricing
// date), slanted tabs Forwards / Cross-Rates Calculator / Par Forwards / Predelivery, the forward curve with the spot
// row in cyan, and the Broken Dates / Forward Forwards calculators on the right.
//
// Where the numbers come from, said on screen too:
//   spot     the composite of the live feeds (/api/fx/quotes: median bid / ask), one feed, Yahoo's last, a fixing, or the
//            spot of a past instant.
//   forwards market points (CME futures, NDF trades reported to the DTCC repository, B3's reference dollar curve) or
//            covered parity on one family of curves for both currencies: traded OIS / swap rates with the traded
//            cross-currency basis, else government curves, else policy + interbank rates. No bid/ask is invented: the
//            points have one mid, and the outright's two sides are the spot's own plus that mid.
// The FX core below (spot loading, curves, quote rows) is shared by FXIP, ALLQ, FXFC, FXFM, FXCA and OVML; the pure
// part (dates, forwards, distributions) is fxcore.ts.
import "./frd.css";
import { api, qs } from "../api";
import type { PricesV1 } from "../contracts.gen";
import { register, registry } from "../command";
import { cssVar, onThemeChange } from "../design/theme";
import { date, num, srcText, t } from "../format";
import type { MenuItem } from "../menus";
import { actBtn, boxHead, head, menuAct, numberKeys, pickField, redBar } from "../screen";
import { load, save, settings } from "../state";
import type { View } from "../types";
import { el, fill, sparkline, toast } from "../ui";
import {
  addBiz, brokenDate, buildForwards, CCYS, commonFamily, crossSet, daysBetween, fromIso, growth, isCcy, iso, isOff, nextBiz, pairCmd, pairFromTails, pairId, pairOf, pairScale,
  parseAmount, plusDays, rateAt, TENORS, tenorDate, toCurve, typedDate, zonedIso, type Cal, type CcyCurves, type Family, type FwdRow, type FwdSet, type MarketFwd, type RateCurve,
} from "./fxcore";

export * from "./fxcore";

// ================================================================== FX core (shared)

// ------------------------------------------------------------------ spot

/** One row of /api/fx/quotes: a real source of the pair's spot, with its own time. */
export interface FxQuote {
  code: string; name: string; kind: "broker" | "exchange" | "last" | "fixing" | "sdr"; bid: number | null; ask: number | null; last: number | null; time: string | null; time_kind?: "query" | "quote" | "date";
  source: string; url?: string | null; flag?: "away" | "wide" | "locked" | null; parent?: string; children?: boolean; note?: string; expiry?: string; n?: number; main?: boolean;
}
export interface FxQuotes { pair: string; live: boolean; rows: FxQuote[]; composite: { bid: number; ask: number; n: number } | null; errors: Record<string, string>; at?: string; note?: string | null; fetched_at: string }
const quoteMemo = new Map<string, { at: number; p: Promise<FxQuotes> }>();
/** Every real source of a pair now (shared by the panels for 8 s), or at a past instant (ISO). */
export function loadQuotes(base: string, quote: string, at?: string): Promise<FxQuotes> {
  const key = `${base}${quote}|${at ?? ""}`, hit = quoteMemo.get(key);
  if (hit && Date.now() - hit.at < (at ? 300_000 : 8_000)) return hit.p;
  const p: Promise<FxQuotes> = api(`/api/fx/quotes/${base}${quote}${at ? `?${qs({ at })}` : ""}`, { timeoutMs: 45_000 });
  p.catch(() => quoteMemo.delete(key));
  quoteMemo.set(key, { at: Date.now(), p });
  if (quoteMemo.size > 60) quoteMemo.delete(quoteMemo.keys().next().value!);
  return p;
}

export interface PairData {
  base: string; quote: string; last: number; prev: number | null; chg: number | null; pct: number | null;
  /** Composite of the live feeds: median bid / ask and how many; null when no feed quotes both sides. */ bid: number | null; ask: number | null; feeds: number;
  open: number | null; high: number | null; low: number | null; /** Instant of the last price, or its date. */ date: string | null; source: string; ingested: string | null; stale: boolean; fixture: boolean;
  /** Daily closes, oldest first (empty when only a fixing is available). */
  bars: { date: string; close: number }[];
}
const pairMemo = new Map<string, { at: number; p: Promise<PairData> }>();
/** Forget a pair's price, so the next load asks the sources again (a refresh button). */
export const forgetPair = (b: string, q: string) => { pairMemo.delete(b + q); quoteMemo.delete(`${b}${q}|`); };

/** Shared by every panel for 20 s (so no panel's abort signal): live last and composite, and two years of closes of a
 *  pair from Yahoo Finance; else the ECB reference fixing (last and previous only). */
export function loadPair(base: string, quote: string): Promise<PairData> {
  const key = base + quote;
  const hit = pairMemo.get(key);
  if (hit && Date.now() - hit.at < 20_000) return hit.p;
  const p = (async (): Promise<PairData> => {
    const [mb, mq] = pairOf(base, quote), flip = mb !== base;
    const live = loadQuotes(base, quote).catch(() => null);
    try {
      const d = await api<PricesV1>(`/api/prices/${pairId(mb, mq)}?${qs({ years: 2 })}`);
      const bars = d.bars.filter((b): b is typeof b & { close: number } => b.close != null && b.close > 0);
      const lastBar = bars[bars.length - 1];
      if (!lastBar) throw new Error("no bars");
      const x = (v: number | null | undefined) => (v == null || !(v > 0) ? null : flip ? 1 / v : v);
      const q = await live;
      const yh = q?.rows.find((r) => r.kind === "last" && r.last != null);
      const today = new Date().toISOString().slice(0, 10);
      const last = yh?.last ?? x(lastBar.close)!;
      const prevBar = lastBar.date >= today || !yh ? bars[bars.length - 2] : lastBar;
      const prev = x(prevBar?.close);
      const ohlc = lastBar.date >= today && lastBar.high != null && lastBar.low != null && lastBar.high > 0 && lastBar.low > 0;
      const hi = ohlc ? x(flip ? lastBar.low : lastBar.high) : null, lo = ohlc ? x(flip ? lastBar.high : lastBar.low) : null;
      return { base, quote, last, prev, chg: prev ? last - prev : null, pct: prev ? last / prev - 1 : null, bid: q?.composite?.bid ?? null, ask: q?.composite?.ask ?? null, feeds: q?.composite?.n ?? 0,
               open: ohlc ? x(lastBar.open) : null, high: hi == null ? null : Math.max(hi, last), low: lo == null ? null : Math.min(lo, last),
               date: yh?.time ?? lastBar.date, source: String(lastBar.source ?? "Yahoo Finance"), ingested: q?.fetched_at ?? d.ingested_at ?? null, stale: !!d.stale_reason, fixture: false,
               bars: bars.map((b) => ({ date: b.date, close: x(b.close)! })) };
    } catch (e) {
      const d = await api(`/api/fx/cross?${qs({ source: "ECB", ccys: [...new Set(["EUR", base, quote])].join(",") })}`);
      const i = d.ccys.indexOf(base), j = d.ccys.indexOf(quote);
      const last = d.matrix[i]?.[j], prev = d.prev_matrix?.[i]?.[j] ?? null;
      if (last == null) throw e;
      const q = await live;
      return { base, quote, last, prev, chg: prev ? last - prev : null, pct: prev ? last / prev - 1 : null, bid: q?.composite?.bid ?? null, ask: q?.composite?.ask ?? null, feeds: q?.composite?.n ?? 0, open: null, high: null, low: null, date: d.date,
               source: `${d.source_label}${d.fixture ? "" : ` (${t("fixing", "fixing")})`}`, ingested: d.ingested_at, stale: !!d.stale, fixture: !!d.fixture, bars: [] };
    }
  })();
  p.catch(() => pairMemo.delete(key));
  pairMemo.set(key, { at: Date.now(), p });
  return p;
}

// ------------------------------------------------------------------ yield curves

const curvesMemo = new Map<string, { at: number; p: Promise<CcyCurves | null> }>();
/** Every family of curves of a currency (today's, or known at a past date), with the traded basis; null when there is none. */
export function curvesOf(c: string, day?: string | null): Promise<CcyCurves | null> {
  const key = `${c}|${day ?? ""}`, hit = curvesMemo.get(key);
  if (hit && Date.now() - hit.at < 300_000) return hit.p;
  const p = (api(`/api/fx/curve/${c}${day ? `?${qs({ date: day })}` : ""}`, { timeoutMs: 60_000 }) as Promise<CcyCurves>).then((x) => (Object.keys(x.families).length ? x : null));
  p.then((x) => { if (!x) curvesMemo.delete(key); }, () => curvesMemo.delete(key));
  curvesMemo.set(key, { at: Date.now(), p });
  if (curvesMemo.size > 120) curvesMemo.delete(curvesMemo.keys().next().value!);
  return p;
}
/** A currency's deepest curve (traded swaps, else government, else policy + interbank), for showing it alone. */
export async function curveOf(c: string, day?: string | null): Promise<RateCurve | null> {
  const x = await curvesOf(c, day);
  return x ? toCurve(x, "OIS") ?? toCurve(x, "GOV") ?? toCurve(x, "MM") : null;
}
/** The two curves of a pair in the same family, for covered parity. */
export async function pairCurves(a: string, b: string, day?: string | null): Promise<{ cb: RateCurve | null; cq: RateCurve | null; family: Family | null }> {
  const [x, y] = await Promise.all([curvesOf(a, day).catch(() => null), curvesOf(b, day).catch(() => null)]);
  const f = x && y ? commonFamily(x, y) : null;
  return { cb: x && f ? toCurve(x, f) : null, cq: y && f ? toCurve(y, f) : null, family: f };
}
export const FAMILY: Record<Family, [string, string]> = { OIS: ["swaps negociados (OIS) + base cambial", "traded swaps (OIS) + currency basis"], GOV: ["curvas de títulos públicos", "government curves"],
  MM: ["juro básico + interbancário 3M + título 10A", "policy + 3M interbank + 10Y bond"] };

const lastObs = (d: any): { value: number; date: string }[] => (d?.obs ?? []).filter((o: any) => o.value != null);
/** Last observation(s) of a SERIES id; null when the source has none. */
export async function seriesLast(id: string, signal?: AbortSignal, years = 3): Promise<{ value: number; date: string; prev: number | null; prevDate: string | null; source: string } | null> {
  try {
    const d = await api(`/api/series/${encodeURIComponent(id)}?${qs({ years })}`, { signal, timeoutMs: 60_000 });
    const o = lastObs(d);
    if (!o.length) return null;
    const last = o[o.length - 1];
    // the latest different value (a policy rate repeats daily): that is the change people mean
    const before = [...o].reverse().find((x) => x.value !== last.value) ?? null;
    return { value: last.value, date: last.date, prev: before?.value ?? null, prevDate: before?.date ?? null, source: String(d.source ?? id.split(":")[0]) };
  } catch (e) {
    if ((e as Error)?.name === "AbortError") throw e;
    return null;
  }
}

// ------------------------------------------------------------------ market forwards, calendars, volatility

export interface FxForwards { pair: string; date: string; spot: number | null; spot_date: string | null; sources: Partial<Record<"CME" | "SDR" | "B3", MarketFwd>> }
const fwdMemo = new Map<string, { at: number; p: Promise<FxForwards> }>();
/** Market forward sources of a pair in the market's order (today, or at a past date). */
export function loadForwards(b: string, q: string, day?: string | null): Promise<FxForwards> {
  const key = `${b}${q}|${day ?? ""}`, hit = fwdMemo.get(key);
  if (hit && Date.now() - hit.at < 300_000) return hit.p;
  const p: Promise<FxForwards> = api(`/api/fx/forwards/${b}${q}${day ? `?${qs({ date: day })}` : ""}`, { timeoutMs: 60_000 });
  p.catch(() => fwdMemo.delete(key));
  fwdMemo.set(key, { at: Date.now(), p });
  if (fwdMemo.size > 80) fwdMemo.delete(fwdMemo.keys().next().value!);
  return p;
}
/** "Auto": the NDF trades where parity has no traded basis to lean on (the non-deliverable currencies), else parity. */
export const autoSource = (f: FxForwards | null, cb: RateCurve | null, cq: RateCurve | null): "CIP" | "SDR" => {
  const sdr = f?.sources.SDR;
  return sdr && sdr.rows.length >= 3 && !(cb?.basis.length && cb.ccy !== "USD") && !(cq?.basis.length && cq.ccy !== "USD") ? "SDR" : "CIP";
};
export const MARKET: Record<"CME" | "SDR" | "B3", [string, string]> = { CME: ["Futuros CME", "CME futures"], SDR: ["NDF (DTCC)", "NDF (DTCC)"], B3: ["B3 dólar/cupom", "B3 dollar/coupon"] };

const calMemo = new Map<string, Promise<{ cal: Cal; missing: string[] }>>();
/** Settlement calendar of a pair (and the dollar): the days on which one of the centres is closed. */
export function loadCal(...ccys: string[]): Promise<{ cal: Cal; missing: string[] }> {
  const list = [...new Set([...ccys, "USD"])].sort(), key = list.join(",");
  let p = calMemo.get(key);
  if (!p) {
    p = api(`/api/fx/holidays?${qs({ ccys: key })}`).then((d) => ({ cal: new Set<string>(d.holidays) as Cal, missing: (d.missing ?? []) as string[] }), () => ({ cal: null as Cal, missing: list }));
    calMemo.set(key, p);
    void p.then((x) => { if (!x.cal) calMemo.delete(key); });
  }
  return p;
}

export interface VolRow { tenor: string; days: number; atm: number; lo?: number; hi?: number; n?: number; rr: number | null; bf: number | null; smile: [number, number, number] | null; smile_n?: number; date: string; session?: string; notional?: number; trades?: number; intraday?: boolean; oi?: number }
export interface VolSource { rows: VolRow[]; date: string; source: string; url?: string; proxy?: boolean; model?: boolean; symbol?: string; read?: number }
export type VolKey = "sdr" | "etf" | "real" | "ewma";
export interface FxVol { pair: string; asof: string; spot?: number; spot_date?: string; spot_source?: string; sources: Partial<Record<VolKey, VolSource>>; errors: Record<string, string> }
const volMemo = new Map<string, { at: number; p: Promise<FxVol> }>();
/** Volatility term structures of a pair in the market's order, by source. */
export function loadVol(b: string, q: string, day?: string | null): Promise<FxVol> {
  const key = `${b}${q}|${day ?? ""}`, hit = volMemo.get(key);
  if (hit && Date.now() - hit.at < 300_000) return hit.p;
  const p: Promise<FxVol> = api(`/api/fxvol/${b}${q}${day ? `?${qs({ asof: day })}` : ""}`, { timeoutMs: 90_000 });
  p.catch(() => volMemo.delete(key));
  volMemo.set(key, { at: Date.now(), p });
  if (volMemo.size > 80) volMemo.delete(volMemo.keys().next().value!);
  return p;
}
export const VOLSRC: Record<VolKey, [string, string]> = { sdr: ["Implícita — opções (DTCC)", "Implied — options (DTCC)"], etf: ["Implícita — ETF (proxy)", "Implied — ETF (proxy)"],
  real: ["Histórica (realizada)", "Historical (realized)"], ewma: ["EWMA (modelo)", "EWMA (model)"] };
/** The best volatility source a pair has: traded options, then the ETF's, then the pair's own history. */
export const bestVol = (v: FxVol | null): VolKey | null => (["sdr", "etf", "real"] as VolKey[]).find((k) => (v?.sources[k]?.rows.length ?? 0) > 0) ?? null;

/** "14:32" today (the user's time zone), else the date. */
export function clock(x: string | null | undefined): string {
  if (!x) return "—";
  if (/^\d{4}-\d{2}-\d{2}$/.test(x)) return date(x);
  const d = new Date(x);
  if (Number.isNaN(d.getTime())) return "—";
  const day = (y: Date) => new Intl.DateTimeFormat("en-CA", { timeZone: settings.tz }).format(y);
  return day(d) === day(new Date()) ? new Intl.DateTimeFormat(t("pt-BR", "en-US"), { timeZone: settings.tz, hour: "2-digit", minute: "2-digit", hour12: false }).format(d) : date(day(d));
}

// ------------------------------------------------------------------ shared pieces of the FX screens

/** A terminal mnemonic as a command: itself when this build registers it, else the function that does its job here. */
export const mnemonic = (name: string, args: string, fallback: string) => (registry.has(name) ? `${name} ${args}`.trim() : fallback);
/** FXFM (forecast distribution) of a currency against the dollar. */
export const fxfmCmd = (c: string) => `FXFM ${pairOf(c === "USD" ? "EUR" : c, "USD").join("")}`;

export interface Suggestion { fn: string; text: [pt: string, en: string]; run: () => void }
/** The footer strip: amber "Suggested Functions" │ bold mnemonic + what it does. */
export const suggestedBar = (items: Suggestion[]) => el("div", { class: "bb-suggested-bar", role: "navigation", "aria-label": t("Funções sugeridas", "Suggested functions") },
  el("span", { class: "lbl" }, t("Funções sugeridas", "Suggested Functions")),
  ...items.map((x) => el("button", { type: "button", title: t(...x.text), onclick: x.run }, el("b", {}, x.fn), el("span", {}, t(...x.text)))));

export interface FolderTab { n: number; label: string; on: boolean; run: () => void }
/** The slanted grey folder tabs ("90) FX Markets Overview ╲"). Not role="tab": appearance.css paints those with the
 *  user's tab colour, and the folder's greys are part of its look. */
export const folderTabs = (tabs: FolderTab[]) => el("div", { class: "bb-folder-tabs", role: "navigation" }, ...tabs.map((x) =>
  el("button", { type: "button", class: x.on ? "on" : "", "aria-current": x.on ? "page" : undefined, title: `${x.n} <GO>`, onclick: x.run }, el("span", { class: "n" }, `${x.n})`), x.label)));

/** The violet "modelled" mark: the demo-data badge of the kit, so a modelled figure is never read as a quote. */
export const modelBadge = (text: string, title: string) => el("span", { class: "badge fixture fxq-model", title }, text);

/** The two quote rows of an FX screen: "EUR ↑1.0646 +.0052 ~spark~ COMP bid/ask" over "At … Op … Hi … Lo … Close … Value …". */
export function fxQuoteHead(p: PairData, o: { label?: string; spark?: number[]; valueDate?: string } = {}): HTMLElement {
  const { dp } = pairScale(p.quote, p.last);
  const dir = p.chg == null || p.chg === 0 ? "" : p.chg > 0 ? "up" : "down";
  const f = (x: number | null) => (x == null ? "—" : num(x, dp));
  const kv = (k: string, val: string) => el("span", { class: "fxq-kv" }, el("span", { class: "fxq-k" }, k), el("span", { class: "fxq-v" }, val));
  const spark = (o.spark ?? p.bars.slice(-40).map((b) => b.close));
  return el("div", { class: "fxq", role: "group", "aria-label": `${p.base}${p.quote}` },
    el("div", { class: "fxq-1" }, el("i", { class: "fxq-tag", "aria-hidden": "true" }),
      el("b", { class: "fxq-tk" }, o.label ?? `${p.base}${p.quote} Curncy`),
      el("span", { class: `fxq-px ${dir}` }, dir === "up" ? "↑ " : dir === "down" ? "↓ " : "", num(p.last, dp)),
      el("span", { class: `fxq-chg ${dir}` }, p.chg == null ? "—" : `${p.chg > 0 ? "+" : ""}${num(p.chg, dp)}`),
      el("span", { class: `fxq-chg ${dir}` }, p.pct == null ? "" : `${p.pct > 0 ? "+" : ""}${num(p.pct * 100, 2)}%`),
      spark.length > 2 ? el("span", { class: "fxq-sp" }, sparkline(spark, 64, 16)) : null,
      p.bid == null || p.ask == null ? null : el("span", { class: "fxq-ba", title: t(`Mediana de compra e de venda de ${p.feeds} fontes ao vivo (veja ALLQ)`, `Median bid and ask of ${p.feeds} live feeds (see ALLQ)`) },
        el("span", { class: "fxq-k" }, "COMP"), ` ${num(p.bid, dp + 1)} / ${num(p.ask, dp + 1)}`)),
    el("div", { class: "fxq-2" }, el("i", { class: "fxq-clk", "aria-hidden": "true" }, "@"),
      kv(t("Em", "At"), clock(p.date)), kv(t("Ab", "Op"), f(p.open)), kv(t("Máx", "Hi"), f(p.high)), kv(t("Mín", "Lo"), f(p.low)), kv(t("Fech", "Close"), f(p.prev)),
      o.valueDate ? kv(t("Valor", "Value"), date(o.valueDate)) : null, el("span", { class: "fxq-src" }, srcText(p.source))));
}

/** A currency input of the FX screens: upper-cased, accepted only when the currency is known. */
export function ccyInput(value: string, set: (c: string) => void, label: string): HTMLInputElement {
  const inp = el("input", { class: "bb-amber-input fxq-ccy", value, maxlength: "3", spellcheck: "false", "aria-label": label }) as HTMLInputElement;
  const commit = () => {
    const c = inp.value.trim().toUpperCase();
    if (c === value) { inp.value = value; return; }
    if (!isCcy(c)) { inp.classList.add("bad"); toast(t(`Moeda desconhecida: ${c}`, `Unknown currency: ${c}`)); return; }
    set(c);
  };
  inp.addEventListener("focus", () => inp.select());
  inp.addEventListener("input", () => { inp.value = inp.value.toUpperCase(); inp.classList.remove("bad"); });
  inp.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter") { e.preventDefault(); commit(); } else if (e.key === "Escape") { inp.value = value; inp.blur(); } });
  inp.addEventListener("change", commit);
  return inp;
}

/** Menu of every currency, for a pick beside an input. */
export const ccyMenu = (cur: string, set: (c: string) => void): MenuItem[] => CCYS.map((x) => ({ label: `${x.c}  ${t(...x.name)}`, checked: x.c === cur, run: () => set(x.c) }));

/** A plain line chart on a canvas (forward curves, vol term structure): amber grid labels, one or more lines over the
 *  same x. Colours are read with cssVar() as plain hex / rgba and repainted on a theme change. */
export function lineCanvas(v: View, o: { xs: string[]; lines: { label: string; token: string; ys: (number | null)[]; dash?: boolean }[]; fmt: (x: number) => string; height?: number }): HTMLElement {
  const cv = el("canvas", { class: "fxq-cv" }) as HTMLCanvasElement;
  const box = el("div", { class: "fxq-plot", style: { height: `${o.height ?? 170}px` } }, cv,
    el("div", { class: "fxq-lg" }, ...o.lines.map((l) => el("span", {}, el("i", { style: { background: `var(${l.token})` } }), l.label))));
  const draw = () => {
    const W = box.clientWidth, H = box.clientHeight;
    if (W < 60 || H < 40) return;
    const dpr = window.devicePixelRatio || 1;
    cv.width = W * dpr; cv.height = H * dpr;
    cv.style.width = `${W}px`; cv.style.height = `${H}px`;
    const g = cv.getContext("2d");
    if (!g) return;
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.fillStyle = cssVar("--chart-bg"); g.fillRect(0, 0, W, H);
    const all = o.lines.flatMap((l) => l.ys).filter((x): x is number => x != null && Number.isFinite(x));
    if (!all.length) return;
    const L = 6, R = 54, T = 18, B = 18;
    let lo = Math.min(...all), hi = Math.max(...all);
    const pad = (hi - lo || Math.abs(hi) || 1) * 0.08;
    lo -= pad; hi += pad;
    const x = (i: number) => L + (i / Math.max(1, o.xs.length - 1)) * (W - L - R);
    const y = (p: number) => T + ((hi - p) / (hi - lo)) * (H - T - B);
    g.font = `10px ${cssVar("--sans") || "sans-serif"}`;
    g.lineWidth = 1;
    for (let k = 0; k <= 4; k++) {
      const p = lo + ((hi - lo) * k) / 4, yy = Math.round(y(p)) + 0.5;
      g.strokeStyle = cssVar("--chart-grid"); g.beginPath(); g.moveTo(L, yy); g.lineTo(W - R, yy); g.stroke();
      g.fillStyle = cssVar("--chart-axis"); g.textAlign = "left"; g.fillText(o.fmt(p), W - R + 5, yy + 3);
    }
    const step = Math.max(1, Math.ceil(o.xs.length / Math.max(2, (W - L - R) / 44)));
    g.textAlign = "center";
    o.xs.forEach((s, i) => { if (i % step === 0) g.fillText(s, Math.max(14, x(i)), H - 5); });
    for (const l of o.lines) {
      g.strokeStyle = cssVar(l.token); g.lineWidth = 1.5; g.setLineDash(l.dash ? [4, 3] : []);
      g.beginPath();
      let pen = false;
      l.ys.forEach((p, i) => { if (p == null || !Number.isFinite(p)) { pen = false; return; } if (pen) g.lineTo(x(i), y(p)); else g.moveTo(x(i), y(p)); pen = true; });
      g.stroke();
      g.setLineDash([]);
      g.fillStyle = cssVar(l.token);
      l.ys.forEach((p, i) => { if (p != null && Number.isFinite(p)) g.fillRect(x(i) - 1.5, y(p) - 1.5, 3, 3); });
    }
  };
  const ro = new ResizeObserver(() => requestAnimationFrame(draw));
  ro.observe(box);
  const off = onThemeChange(draw);
  v.onDispose(() => { ro.disconnect(); off(); });
  return box;
}

/** What the forward numbers of a screen are made of. */
export const CIP_NOTE = (family: Family | null): string => t(
  `Pontos a termo: paridade coberta de juros na mesma família de curvas para as duas moedas${family ? ` (${FAMILY[family][0]})` : ""}. Um só valor médio: nenhuma fonte gratuita publica compra/venda de pontos.`,
  `Forward points: covered interest parity on the same family of curves for both currencies${family ? ` (${FAMILY[family][1]})` : ""}. One mid: no free source publishes a bid/ask of points.`);

// ================================================================== FRD

const FTABS: [tail: string, pt: string, en: string][] = [
  ["FWD", "A termo", "Forwards"], ["XRATE", "Calculadora de cruzadas", "Cross-Rates Calculator"], ["PAR", "Termos ao par", "Par Forwards"], ["PREDEL", "Pré-entrega / rolagem histórica", "Predelivery/Historic Rate Rollover"]];
const ZONES: [string, string, string][] = [["", "Local", "Local"], ["UTC", "UTC", "UTC"], ["America/New_York", "Nova York", "New York"], ["Europe/London", "Londres", "London"], ["America/Sao_Paulo", "São Paulo", "São Paulo"], ["Asia/Tokyo", "Tóquio", "Tokyo"]];
const FRD_KEY = "pbb.frd";
interface FrdSaved { trueDec?: boolean; auto?: boolean; trading?: boolean; spot?: string; fwd?: string; xr?: string[] }
type FwdPick = "AUTO" | "CIP" | "CME" | "SDR" | "B3";

register({
  name: "FRD",
  title: ["Calculadora de câmbio a termo", "FX forward calculator"],
  tails: ["FWD", "XRATE", "PAR", "PREDEL"],
  usage: "FRD [EURUSD] [FWD|XRATE|PAR|PREDEL]",
  help: [
    "Câmbio a termo de um par (EUR USD por padrão): curva de pontos e taxas a termo de ON a 10 anos com a linha do spot em ciano, juro implícito da moeda base e data de liquidação. À direita, 'Datas quebradas' (digite a data ou os dias: pontos interpolados entre os vencimentos) e 'Termo a termo' (entre duas datas). Abas: calculadora de cruzadas (com data a termo), termos ao par e pré-entrega/rolagem histórica. Fonte spot: composto (mediana das fontes ao vivo), uma fonte do ALLQ, um fixing ou um instante passado. Fonte termo: futuros da CME, negócios de NDF (DTCC), curva de dólar da B3 ou paridade coberta na mesma família de curvas para as duas moedas (swaps negociados com a base cambial, títulos públicos, ou juro básico + interbancário). Os pontos têm um só valor médio; a compra e a venda do termo são as do spot mais esse médio. A data de precificação refaz spot, curvas e futuros daquele dia. Datas seguem os calendários das praças por regra (moedas sem calendário: só fins de semana).",
    "FX forwards of a pair (EUR USD by default): points and outright curve from ON to 10 years with the spot row in cyan, the base currency's implied yield and the settlement date. On the right, 'Broken Dates' (type a date or a number of days: points interpolated between the tenors) and 'Forward Forwards' (between two dates). Tabs: cross-rates calculator (with a forward date), par forwards and predelivery / historic rate rollover. Spot source: the composite (median of the live feeds), one feed of ALLQ, a fixing, or a past instant. Forward source: CME futures, NDF trades (DTCC), B3's dollar curve, or covered parity on the same family of curves for both currencies (traded swaps with the cross-currency basis, government bonds, or policy + interbank). Points have a single mid; the outright's bid and ask are the spot's plus that mid. The pricing date redoes spot, curves and futures as of that day. Dates follow each centre's calendar by rule (currencies without one: weekends only).",
  ],
  async render(v) {
    const tails = v.ctx.tails.map((x) => x.toUpperCase());
    const [a, b] = pairFromTails(tails) ?? ["EUR", "USD"];
    const tab = Math.max(0, FTABS.findIndex(([k]) => tails.includes(k)));
    const saved: FrdSaved = load<FrdSaved>(FRD_KEY, {});
    const go = (o: { a?: string; b?: string; tab?: number }) => {
      const x = o.a ?? a, y = o.b ?? b;
      if (x === y) return toast(t("Escolha duas moedas diferentes", "Pick two different currencies"));
      v.retail([x, y, ...((o.tab ?? tab) ? [FTABS[o.tab ?? tab][0]] : [])]);
    };
    const now0 = () => fromIso(iso(new Date()));
    let today = now0();
    let direct = false, trueDec = !!saved.trueDec, auto = saved.auto !== false, trading = !!saved.trading, baseRate: number | null = null, quoteRate: number | null = null;
    let spotSrc = saved.spot ?? "COMP", fwdSrc: FwdPick = (saved.fwd as FwdPick) ?? "AUTO";
    let via: string | null = null, zone = "", time = "", tenorPick = "";
    let pair: PairData | null = null, quotes: FxQuotes | null = null, past: FxQuotes | null = null, set: FwdSet | null = null;
    let cb: RateCurve | null = null, cq: RateCurve | null = null, family: Family | null = null, fwds: FxForwards | null = null, cal: Cal = null, calMissing: string[] = [];
    let used: string = "CIP", spotNote = "";
    let loading = true, loadErr: string[] = [];
    let mode: "points" | "curve" | "yields" = "points", legend = false;
    const broken: string[] = [""], ff: [string, string] = ["", ""];
    const roll = { rate: "", near: "", far: "", amt: "1000000" };
    let xr = { amt: "1,000,000", tenor: "SP", list: (saved.xr ?? []).filter(isCcy) };
    const keep = () => save(FRD_KEY, { trueDec, auto, trading, spot: spotSrc, fwd: fwdSrc, xr: xr.list } satisfies FrdSaved);
    const todayIso = () => iso(new Date());
    const isPast = () => iso(today) < todayIso();
    const dayArg = () => (isPast() ? iso(today) : null);
    /** The instant asked for: a past date or a time box filled in. */
    const instant = (): string | null => (time ? zonedIso(iso(today), time, zone || settings.tz) : isPast() ? zonedIso(iso(today), "23:59", "UTC") : null);

    // ---- header: quote rows, crimson bar, amber controls, tabs
    const quoteBox = el("div", { class: "frd-q" });
    const bar = redBar({
      acts: [
        menuAct(1, t("Ações", "Actions"), () => [
          { label: t("Exportar a curva (CSV)", "Export the curve (CSV)"), run: () => v.exportCsv?.(), disabled: !v.exportCsv },
          { label: t(`Gráfico ${a}${b} (GP)`, `${a}${b} chart (GP)`), run: () => v.run(`${pairCmd(...pairOf(a, b))} CHART`) },
          { label: t("Todas as cotações (ALLQ)", "All quotes (ALLQ)"), run: () => v.run(`ALLQ ${a}${b}`) },
          { label: t("Opção de câmbio (OVML)", "FX option (OVML)"), run: () => v.run(`OVML ${pairOf(a, b).join("")}`) },
          { label: t("Copiar a curva (tabela)", "Copy the curve (table)"), run: () => void copyCurve(), sep: true }]),
        actBtn(2, t("Visão multimoeda", "Multi-Currency View"), () => v.run(`FXIP FORWARDS ${regionOf(b === "USD" ? a : b)}`)),
        menuAct(3, t("Configurações", "Settings"), () => [
          { label: t("Tabela de pontos", "Points table"), checked: mode === "points", run: () => { mode = "points"; paint(); } },
          { label: t("Gráfico da curva", "Curve chart"), checked: mode === "curve", run: () => { mode = "curve"; paint(); } },
          { label: t("Juros implícitos", "Implied yields"), checked: mode === "yields", run: () => { mode = "yields"; paint(); } },
          { label: t("Mostrar decimais completos", "Show True Decimal"), checked: trueDec, sep: true, run: () => { trueDec = !trueDec; keep(); controls(); paint(); } },
          { label: t("Atualização automática (60 s)", "Auto refresh (60 s)"), checked: auto, run: () => { auto = !auto; keep(); controls(); } },
          { label: t("Modo de negociação", "Trading mode"), checked: trading, run: () => { trading = !trading; keep(); controls(); paint(); } }]),
      ],
      right: [t("Câmbio a termo", "Forward Rate Calculator")],
    });
    const ctl = el("div", { class: "frd-ctl" });
    const tabsEl = folderTabs(FTABS.map(([, pt, en], i) => ({ n: 10 + i, label: t(pt, en), on: i === tab, run: () => go({ tab: i }) })));
    v.tool.replaceChildren(head(quoteBox, bar, ctl, tabsEl));
    const copyCurve = async () => {
      if (!set) return;
      const text = ["tenor\tdate\tpoints\tbid\task\tmid", ...set.rows.map((r) => [r.tenor, iso(r.date), r.spot ? "" : r.pts.toFixed(4), r.bid?.toFixed(6) ?? "", r.ask?.toFixed(6) ?? "", r.mid.toFixed(6)].join("\t"))].join("\n");
      try { await navigator.clipboard.writeText(text); toast(t("Curva copiada", "Curve copied")); } catch { toast(t("A área de transferência não está disponível", "The clipboard is not available")); }
    };

    const check = (label: string, on: boolean, set0: (x: boolean) => void, title?: string, disabled = false) => {
      const i = el("input", { type: "checkbox", checked: on, disabled }) as HTMLInputElement;
      i.addEventListener("change", () => set0(i.checked));
      return el("label", { class: "bb-opt", title }, i, label);
    };
    const spotLabel = () => (time || isPast() ? t("Histórico", "History") : spotSrc === "COMP" ? t("Composto", "Composite") : spotSrc);
    const fwdLabel = () => (direct ? t("Entrada direta", "Direct Input") : fwdSrc === "AUTO" ? `Auto (${used === "CIP" ? "CIP" : t(...(MARKET[used as "SDR"] ?? [used, used]))})` : fwdSrc === "CIP" ? t("CIP (paridade)", "CIP (parity)") : t(...MARKET[fwdSrc]));
    const spotItems = (): MenuItem[] => {
      const rows = (quotes?.rows ?? []).filter((r) => r.kind !== "sdr" && !r.parent && (r.last != null || (r.bid != null && r.ask != null)));
      const pick = (k: string) => () => { spotSrc = k; keep(); time = ""; rebuild(); controls(); };
      return [{ label: t("Composto (mediana das fontes)", "Composite (median of the feeds)"), checked: spotSrc === "COMP", run: pick("COMP") },
        ...rows.map((r, i) => ({ label: `${r.code}  ${r.name}${r.flag ? ` · ${r.flag}` : ""}`, checked: spotSrc === r.code, sep: i === 0, run: pick(r.code) }))];
    };
    const fwdItems = (): MenuItem[] => {
      const pick = (k: FwdPick) => () => { fwdSrc = k; direct = false; keep(); rebuild(); controls(); };
      return [{ label: t("Automática", "Auto"), checked: fwdSrc === "AUTO", run: pick("AUTO") }, { label: t("CIP (paridade coberta)", "CIP (covered parity)"), checked: fwdSrc === "CIP", run: pick("CIP") },
        ...(["CME", "SDR", "B3"] as const).map((k) => ({ label: `${t(...MARKET[k])}${fwds?.sources[k] ? ` · ${date(fwds.sources[k]!.date)}` : t(" · sem dados deste par", " · no data for this pair")}`, checked: fwdSrc === k, disabled: !fwds?.sources[k], run: pick(k) }))];
    };
    function controls() {
      const dateIn = el("input", { type: "date", class: "bb-amber-input frd-date", value: iso(today), max: todayIso(), "aria-label": t("Data de precificação", "Pricing date") }) as HTMLInputElement;
      dateIn.addEventListener("keydown", (e) => e.stopPropagation());
      dateIn.addEventListener("change", () => { if (!dateIn.value) return; today = fromIso(dateIn.value > todayIso() ? todayIso() : dateIn.value); controls(); void reload(false); });
      const timeIn = el("input", { class: "bb-amber-input frd-time", value: time, placeholder: "__:__:__", spellcheck: "false", "aria-label": t("Hora (HH:MM)", "Time (HH:MM)"), title: t("Spot desse instante (barras de 5 min até ~55 dias; horárias até 2 anos)", "Spot at that instant (5-minute bars up to ~55 days; hourly up to 2 years)") }) as HTMLInputElement;
      timeIn.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter") timeIn.blur(); });
      timeIn.addEventListener("change", () => { const x = timeIn.value.trim(); if (x && !zonedIso(iso(today), x, "UTC")) { timeIn.classList.add("bad"); return; } time = x; controls(); void reload(false); });
      const rateIn = (val: number | null, hint: number | null, set0: (x: number | null) => void, label: string) => {
        const i = el("input", { class: "bb-amber-input frd-rate", value: val == null ? "" : String(val), placeholder: hint == null ? "—" : num(hint, 2), inputmode: "decimal", "aria-label": label }) as HTMLInputElement;
        i.addEventListener("keydown", (e) => e.stopPropagation());
        i.addEventListener("input", () => { const x = Number(i.value.replace(",", ".")); set0(i.value.trim() && Number.isFinite(x) ? x : null); rebuild(); });
        return i;
      };
      const row = (...k: (HTMLElement | null)[]) => el("div", { class: "frd-row" }, ...k);
      const lab = (x: string, cls = "") => el("span", { class: `frd-l ${cls}`.trim() }, x);
      const swap = el("button", { type: "button", class: "frd-swap", title: t("Inverter o par", "Swap the pair"), onclick: () => go({ a: b, b: a }) }, "↔");
      const three = (c: string, cv: RateCurve | null) => { const x = rateAt(cv, 0.25); return row(lab(`${c} 3M`), el("span", { class: "frd-v", title: cv ? `${cv.source}${cv.index ? ` · ${cv.index}` : ""}${cv.asof ? ` · ${date(cv.asof)}` : ""} · ACT/365` : undefined }, x == null ? "—" : `${num(x, 3)}%`)); };
      fill(ctl,
        el("div", { class: "frd-col" },
          row(lab(t("Moedas", "Currencies"), "box"), ccyInput(a, (c) => go({ a: c }), t("Moeda base", "Base currency")), swap, ccyInput(b, (c) => go({ b: c }), t("Moeda cotada", "Quote currency")),
            pickField(tenorPick || "--", () => [{ label: "--", checked: !tenorPick, run: () => { tenorPick = ""; controls(); paint(); } }, ...TENORS.map((x) => ({ label: x, checked: x === tenorPick, run: () => { tenorPick = x; mode = "points"; controls(); paint(); } }))], "frd-ten")),
          row(lab(t("Fonte spot", "Spot Source")), pickField(spotLabel(), spotItems, "frd-pick")),
          row(lab(t("Fonte termo", "Fwd Source")), pickField(fwdLabel(), fwdItems, "frd-pick"))),
        el("div", { class: "frd-col" },
          row(check("via", !!via, (x) => { via = x ? (a !== "USD" && b !== "USD" ? "USD" : a !== "EUR" && b !== "EUR" ? "EUR" : "JPY") : null; controls(); void reload(false); }, t("Deriva o par por uma terceira moeda", "Derive the pair through a third currency")),
            pickField(via ?? "--", () => CCYS.filter((x) => x.c !== a && x.c !== b).map((x) => ({ label: `${x.c}  ${t(...x.name)}`, checked: x.c === via, run: () => { via = x.c; controls(); void reload(false); } })), "frd-ten")),
          direct ? row(lab(`${a} %`), rateIn(baseRate, rateAt(cb, 0.25), (x) => { baseRate = x; }, t("Juro da moeda base", "Base rate"))) : three(a, cb),
          direct ? row(lab(`${b} %`), rateIn(quoteRate, rateAt(cq, 0.25), (x) => { quoteRate = x; }, t("Juro da moeda cotada", "Quote rate"))) : three(b, cq)),
        el("div", { class: "frd-col" },
          row(check(t("Modo de negociação", "Trading Mode"), trading, (x) => { trading = x; keep(); paint(); }, t("Curva em toda a largura, sem as calculadoras", "The curve at full width, without the calculators"))),
          row(el("button", { type: "button", class: "btn sm", disabled: true, title: t("Este terminal não executa ordens", "This terminal does not execute orders") }, "31) RFQ"), el("button", { type: "button", class: "btn sm", disabled: true, title: t("Este terminal não executa ordens", "This terminal does not execute orders") }, "32) CNF")),
          row(lab(t("Liquidação", "Settlement")), el("span", { class: "frd-v", title: calMissing.length ? t(`Sem calendário de feriados: ${calMissing.join(", ")}`, `No holiday calendar: ${calMissing.join(", ")}`) : undefined }, set ? `${date(iso(set.spot))}${calMissing.some((c) => c === a || c === b) ? " *" : ""}` : "—"))),
        el("div", { class: "frd-col" },
          row(lab(t("Data", "Pricing Date")), dateIn),
          row(lab(t("Hora", "Time")), timeIn, el("button", { type: "button", class: "frd-xb", title: t("Ao vivo: limpa data e hora", "Live: clears date and time"), "aria-label": t("Ao vivo", "Live"), onclick: () => { time = ""; today = now0(); controls(); void reload(false); } }, "⊗")),
          row(lab(t("Fuso", "Zone")), pickField(t(...(ZONES.find((x) => x[0] === zone) ?? ZONES[0]).slice(1) as [string, string]), () => ZONES.map(([k, pt, en]) => ({ label: t(pt, en), checked: k === zone, run: () => { zone = k; controls(); if (time) void reload(false); } })), "frd-zone"))),
        el("div", { class: "frd-col" },
          row(check(t("Atualização automática", "Auto Refresh"), auto, (x) => { auto = x; keep(); }), el("button", { type: "button", class: "frd-swap", title: t("Atualizar agora", "Refresh now"), "aria-label": t("Atualizar agora", "Refresh now"), onclick: () => { forgetPair(a, b); void reload(false); } }, "↻")),
          check(t("Entrada direta", "Direct Input"), direct, (x) => { direct = x; rebuild(); controls(); }, t("Digite o juro de cada moeda (% a.a., curva plana)", "Type each currency's rate (% p.a., flat curve)")),
          check(t("Decimais completos", "Show True Decimal"), trueDec, (x) => { trueDec = x; keep(); paint(); })));
    }

    // ---- the calculation
    const flat = (c: string, r: number): RateCurve => ({ ccy: c, family: "MM", pts: [[0, r]], quoted: [[0, r, null, ""]], kind: "policy", source: t("digitado", "typed"), index: null, asof: null, policy: null, policyPrev: null, policyChanged: null, policySeries: null, basis: [], three: null, ten: null });
    /** Spot of the chosen source: [mid, bid, ask, note]. */
    function spotNow(): [number, number | null, number | null, string] | null {
      if (!pair) return null;
      if (instant()) {
        const r = past?.rows.find((x) => x.kind === "last" && x.last != null);
        return r ? [r.last!, null, null, `${r.name} · ${clock(r.time)}`] : null;
      }
      if (spotSrc !== "COMP") {
        const r = quotes?.rows.find((x) => x.code === spotSrc && (x.last != null || (x.bid != null && x.ask != null)));
        if (r) return [r.bid != null && r.ask != null ? (r.bid + r.ask) / 2 : r.last!, r.bid, r.ask, `${r.code} · ${r.name} · ${clock(r.time)}`];
      }
      if (pair.bid != null && pair.ask != null) return [(pair.bid + pair.ask) / 2, pair.bid, pair.ask, pair.feeds === 1 ? t("Composto de 1 fonte", "Composite of 1 feed") : t(`Composto de ${pair.feeds} fontes`, `Composite of ${pair.feeds} feeds`)];
      return [pair.last, null, null, srcText(pair.source)];
    }
    function rebuild() {
      set = null; used = "CIP"; spotNote = "";
      const s = spotNow();
      if (s) {
        const [mid, bid, ask, note] = s;
        spotNote = note;
        const cvb = direct && baseRate != null ? flat(a, baseRate) : cb, cvq = direct && quoteRate != null ? flat(b, quoteRate) : cq;
        const k = direct ? "CIP" : fwdSrc === "AUTO" ? autoSource(fwds, cb, cq) : fwdSrc;
        const market = k === "CIP" ? null : fwds?.sources[k] ?? null;
        used = market ? k : "CIP";
        if (market || (cvb && cvq)) set = buildForwards({ base: a, quote: b, mid, bid, ask, cb: cvb, cq: cvq, today, cal, market, marketName: market ? k : undefined, extend: fwdSrc === "AUTO" });
      }
      if (via && legs) {
        set = crossSet(legs.av, legs.vb);
        used = "CIP"; spotNote = `${a}${via} × ${via}${b}`;
      }
      paint();
    }
    let legs: { av: FwdSet; vb: FwdSet } | null = null;
    /** Forward set of any pair at the panel's date, live composite or that day's close, on parity. */
    async function setOf(x: string, y: string): Promise<FwdSet | null> {
      if (x === y) return null;
      const at = instant();
      const [p, cv, h, pq] = await Promise.all([loadPair(x, y).catch(() => null), pairCurves(x, y, dayArg()), loadCal(x, y), at ? loadQuotes(x, y, at).catch(() => null) : Promise.resolve(null)]);
      if (!p || !cv.cb || !cv.cq) return null;
      const r = at ? pq?.rows.find((z) => z.kind === "last" && z.last != null) : null;
      if (at && !r) return null;
      const mid = r ? r.last! : p.bid != null && p.ask != null ? (p.bid + p.ask) / 2 : p.last;
      return buildForwards({ base: x, quote: y, mid, bid: r ? null : p.bid, ask: r ? null : p.ask, cb: cv.cb, cq: cv.cq, today, cal: h.cal });
    }

    const pts = (x: number | null) => (x == null ? "—" : num(x, trueDec ? 6 : Math.abs(x) < 1 ? 3 : 2));
    const out = (x: number | null) => (x == null ? "—" : num(x, (set?.fdp ?? 6) + (trueDec ? 2 : 0)));
    const cell = (x: string, cls = "n", title?: string) => el("td", { class: `${cls}${x === "—" ? " missing" : ""}`, title }, x);
    const th = (...xs: string[]) => el("thead", {}, el("tr", {}, ...xs.map((x, i) => el("th", { class: i > 1 ? "n" : "" }, x))));
    const dropHead = (label: string, items: () => MenuItem[]) => el("div", { class: "frd-sub" }, pickField(label, items, "frd-hd"));
    const srcTip = (r: FwdRow) => (r.src === "CIP" ? t("paridade coberta", "covered parity") : MARKET[r.src as "SDR"] ? t(...MARKET[r.src as "SDR"]) : r.src);

    function forwards(): HTMLElement {
      const s = set!;
      const hdr = dropHead(mode === "curve" ? t("Gráfico da curva", "Curve chart") : mode === "yields" ? t("Juros implícitos", "Implied yields") : t("Curva a termo", "Forward Curve"), () => [
        { label: t("Curva a termo (tabela)", "Forward curve (table)"), checked: mode === "points", run: () => { mode = "points"; paint(); } },
        { label: t("Gráfico da curva", "Curve chart"), checked: mode === "curve", run: () => { mode = "curve"; paint(); } },
        { label: t("Juros implícitos (gráfico)", "Implied yields (chart)"), checked: mode === "yields", run: () => { mode = "yields"; paint(); } }]);
      const ch = s.rows.filter((r) => r.days > 0);
      if (mode !== "points") return el("div", { class: "frd-left" }, hdr, el("div", { class: "frd-charts" },
        mode === "curve" ? [boxHead(null, t("Taxas a termo (médio)", "Outright forwards (mid)")), lineCanvas(v, { xs: ch.map((r) => r.tenor), lines: [{ label: `${a}${b}`, token: "--series-3", ys: ch.map((r) => r.mid) }], fmt: (x) => num(x, s.dp), height: 190 }),
          boxHead(null, t("Pontos a termo", "Forward points")), lineCanvas(v, { xs: ch.map((r) => r.tenor), lines: [{ label: used, token: "--series-2", ys: ch.map((r) => r.pts) }], fmt: (x) => num(x, 1), height: 150 })]
          : [boxHead(null, t(`Juro implícito de ${a} × curvas (% a.a., ACT/365)`, `Implied ${a} yield × curves (% p.a., ACT/365)`)), lineCanvas(v, { xs: ch.map((r) => r.tenor), lines: [{ label: `${a} ${t("implícito", "implied")}`, token: "--series-3", ys: ch.map((r) => r.iy) },
            { label: a, token: "--series-2", ys: ch.map((r) => rateAt(s.cb, r.days / 365)), dash: true }, { label: b, token: "--series-4", ys: ch.map((r) => rateAt(s.cq, r.days / 365)), dash: true }], fmt: (x) => num(x, 2), height: 230 })]));
      const rows = s.rows.map((r) => el("tr", { class: `${r.spot ? "frd-sp" : ""}${r.tenor === tenorPick ? " frd-on" : ""}`, "data-t": r.tenor, title: r.spot ? spotNote : srcTip(r) },
        el("td", { class: "frd-t" }, r.tenor), el("td", { class: "frd-d" }, date(iso(r.date))),
        r.spot ? cell(r.bid == null ? "—" : num(r.bid, s.dp + 1)) : cell(pts(r.ptsBid)), r.spot ? cell(r.ask == null ? "—" : num(r.ask, s.dp + 1)) : cell(pts(r.ptsAsk)), r.spot ? cell(num(r.mid, s.dp + 1)) : cell(pts(r.pts), `n${r.src !== used && r.src !== "CIP" ? "" : r.src === "CIP" && used !== "CIP" ? " frd-cip" : ""}`),
        r.spot ? cell(r.bid == null ? "—" : num(r.bid, s.dp + 1)) : cell(out(r.bid)), r.spot ? cell(r.ask == null ? "—" : num(r.ask, s.dp + 1)) : cell(out(r.ask)), cell(out(r.mid)),
        cell(r.iy == null ? "—" : num(r.iy, 3), "n", t(`Juro implícito de ${a} (do termo e da curva de ${b})`, `Implied ${a} yield (from the forward and the ${b} curve)`)),
        el("td", { class: "n frd-set" }, r.days > 0 ? String(r.days) : "")));
      const tbl = el("table", { class: "grid frd-tbl" }, th("T", t("Datas", "Dates"), t("Pts compra", "Pts Bid"), t("Pts venda", "Pts Ask"), t("Pts médio", "Pts Mid"), t("Termo compra", "Fwds Bid"), t("Termo venda", "Fwds Ask"),
        t("Médio", "Mid"), t("Juro impl. %", "Impl Yld %"), t("Dias", "Days")), el("tbody", {}, ...rows));
      const box = el("div", { class: "frd-scroll" }, tbl);
      if (tenorPick) requestAnimationFrame(() => box.querySelector(`[data-t="${tenorPick}"]`)?.scrollIntoView({ block: "nearest" }));
      return el("div", { class: "frd-left" }, hdr, box);
    }

    /** A date typed in a calculator: an ISO or local date, a tenor (3M) or a number of days from spot. */
    function parseDate(raw: string): Date | null {
      const x = raw.trim().toUpperCase();
      if (!x || !set) return null;
      const d = typedDate(x, settings.lang === "en" ? "en" : "pt");
      if (d) return d;
      if (/^\d{1,4}$/.test(x)) return plusDays(set.spot, Number(x));
      if (/^(ON|TN|SP|SN|\d{1,2}[WMY])$/.test(x)) return tenorDate(x, set.spot, today, cal);
      return null;
    }
    const offReason = (d: Date) => (d.getDay() === 0 || d.getDay() === 6 ? t("Fim de semana: não é data de liquidação", "Weekend: not a settlement date") : isOff(d, cal) ? t("Feriado em uma das praças: não é data de liquidação", "Holiday in one of the centres: not a settlement date") : "");
    function calcs(): HTMLElement {
      const s = set!;
      const bd = el("tbody", {}), fwd = el("tbody", {});
      const field = (val: string, on: (x: string) => void, ph: string, label: string) => {
        const i = el("input", { class: "bb-amber-input frd-in", value: val, placeholder: ph, spellcheck: "false", "aria-label": label }) as HTMLInputElement;
        i.addEventListener("keydown", (e) => e.stopPropagation());
        i.addEventListener("input", () => on(i.value));
        return i;
      };
      const dField = (val: string, on: (x: string) => void, label: string) => {
        const i = el("input", { type: "date", class: "bb-amber-input frd-in frd-dt", value: val, min: iso(addBiz(nextBiz(today, cal), 1, cal)), "aria-label": label }) as HTMLInputElement;
        i.addEventListener("keydown", (e) => e.stopPropagation());
        i.addEventListener("input", () => on(i.value));
        return i;
      };
      const four = () => [el("td", { class: "n" }), el("td", { class: "n" }), el("td", { class: "n" }), el("td", { class: "n" })];
      const put = (o: HTMLElement[], r: { pts: number; bid: number | null; ask: number | null; mid: number } | null) => {
        o[0].textContent = r ? pts(r.pts) : ""; o[1].textContent = r ? out(r.mid) : ""; o[2].textContent = r ? out(r.bid) : ""; o[3].textContent = r ? out(r.ask) : "";
      };
      // Broken dates: one row per date and an empty row to add the next; only the figures repaint while typing.
      const bdRow = (i: number) => {
        const o = four();
        const daysIn = field("", (x) => { const d = parseDate(x); dateIn.value = d ? iso(d) : ""; broken[i] = d ? iso(d) : ""; calc(); }, t("dias", "days"), t("Dias, prazo ou data (45, 3M, 31/12/2026)", "Days, tenor or date (45, 3M, 12/31/2026)"));
        const dateIn = dField(broken[i], (x) => { broken[i] = x; daysIn.value = x ? String(daysBetween(s.spot, fromIso(x))) : ""; calc(); }, t("Data quebrada", "Broken date"));
        if (broken[i]) daysIn.value = String(daysBetween(s.spot, fromIso(broken[i])));
        const calc = () => {
          const d = parseDate(broken[i]);
          const r = d ? brokenDate(s, d) : null;
          put(o, r);
          dateIn.classList.toggle("bad", !!d && !r);
          dateIn.title = d ? offReason(d) || (!r ? t("Fora da curva desta fonte", "Outside this source's curve") : "") : "";
          if (d && i === broken.length - 1 && broken.length < 12) { broken.push(""); bd.append(bdRow(broken.length - 1)); }
        };
        calc();
        return el("tr", {}, el("td", {}, daysIn), el("td", {}, dateIn), ...o);
      };
      for (let i = 0; i < broken.length; i++) bd.append(bdRow(i));
      // Forward forwards: near and far legs; the swap points between them.
      const ffOut = ff.map(() => four());
      const swapOut = [cell(""), cell(""), cell(""), cell("")];
      const ffCalc = () => {
        const rs = ff.map((x) => { const d = parseDate(x); return d ? brokenDate(s, d) : null; });
        rs.forEach((r, i) => put(ffOut[i], r));
        const [n, f] = rs;
        const ok = n && f && f.days > n.days;
        swapOut[0].textContent = ok ? pts(f.pts - n.pts) : "";
        swapOut[1].textContent = ok ? `${f.days - n.days} ${t("dias", "days")}` : n && f ? t("2ª data deve ser depois", "2nd date must be later") : "";
        swapOut[2].textContent = ok ? `${num(((f.mid / n.mid - 1) * 365 * 100) / (f.days - n.days), 3)}%` : ""; swapOut[2].title = t("diferencial de juros anualizado do período", "annualised rate differential of the period"); swapOut[3].textContent = "";
      };
      const ffRow = (i: 0 | 1) => {
        const dt = dField(parseDate(ff[i]) ? iso(parseDate(ff[i])!) : "", (x) => { ff[i] = x; sel.value = ""; ffCalc(); }, i ? t("Perna longa", "Far leg") : t("Perna curta", "Near leg"));
        const sel = el("select", { class: "bb-amber-input frd-in", "aria-label": t("Prazo", "Tenor") }, el("option", { value: "" }, "--"),
          ...TENORS.filter((x) => x !== "ON" && x !== "TN").map((x) => el("option", { value: x, selected: ff[i] === x }, x))) as HTMLSelectElement;
        sel.addEventListener("change", () => { ff[i] = sel.value; const d = parseDate(sel.value); dt.value = d ? iso(d) : ""; ffCalc(); });
        return el("tr", {}, el("td", {}, sel), el("td", {}, dt), ...ffOut[i]);
      };
      fwd.append(ffRow(0), ffRow(1), el("tr", { class: "tot" }, el("td", { class: "lbl" }, t("Swap", "Swap")), el("td", {}), ...swapOut));
      ffCalc();
      const cols = (first: string) => el("thead", {}, el("tr", {}, el("th", {}, first), el("th", {}, t("Datas", "Dates")), ...[t("Pts médio", "Pts Mid"), t("Termo médio", "Fwds Mid"), t("Termo compra", "Fwds Bid"), t("Termo venda", "Fwds Ask")].map((x) => el("th", { class: "n" }, x))));
      const setFf = (x: string, y: string) => () => { ff[0] = x; ff[1] = y; paint(); };
      return el("div", { class: "frd-right" },
        el("div", { class: "frd-pane" }, dropHead(t("Datas quebradas", "Broken Dates"), () => [
          { label: t("Limpar", "Clear"), run: () => { broken.splice(0, broken.length, ""); paint(); } },
          { label: t("Adicionar fins de trimestre", "Add quarter-ends"), run: () => { const y = today.getFullYear(), q = Math.floor(today.getMonth() / 3); broken.splice(0, broken.length, ...[1, 2, 3, 4].map((i) => iso(new Date(y, (q + i) * 3, 0, 12))), ""); paint(); } },
          { label: t("Adicionar datas IMM (3ª quarta-feira)", "Add IMM dates (3rd Wednesday)"), run: () => { broken.splice(0, broken.length, ...immDates(today, 4).map(iso), ""); paint(); } },
          { label: t("Exportar (CSV)", "Export (CSV)"), sep: true, run: () => exportBroken() }]),
          el("div", { class: "frd-scroll" }, el("table", { class: "grid frd-calc" }, cols(t("Dias", "Days")), bd))),
        el("div", { class: "frd-pane" }, dropHead(t("Termo a termo", "Forward Forwards"), () => [
          { label: "1M × 2M", run: setFf("1M", "2M") }, { label: "1M × 3M", run: setFf("1M", "3M") }, { label: "3M × 6M", run: setFf("3M", "6M") }, { label: "6M × 1Y", run: setFf("6M", "1Y") }, { label: "1Y × 2Y", run: setFf("1Y", "2Y") },
          { label: t("Inverter as pernas", "Swap the legs"), sep: true, run: setFf(ff[1], ff[0]) }, { label: t("Limpar", "Clear"), run: setFf("", "") }]),
          el("div", { class: "frd-scroll" }, el("table", { class: "grid frd-calc" }, cols(""), fwd))));
    }
    function exportBroken() {
      const s = set;
      if (!s) return;
      const rows = broken.map((x) => parseDate(x)).filter((x): x is Date => !!x).map((d) => { const r = brokenDate(s, d); return [iso(d), r?.days ?? null, r?.pts ?? null, r?.mid ?? null, r?.bid ?? null, r?.ask ?? null]; });
      v.setExport(() => ({ name: `frd_broken_${a}${b}`, header: ["date", "days", "points", "mid", "bid", "ask"], rows }));
      v.exportCsv?.();
      setExport();
    }

    // ---- tab 11: cross rates, spot or at a forward date, through the dollar
    function crossTab(): HTMLElement {
      const list = [...new Set([...(xr.list.length ? xr.list : [a, b, "USD", "EUR", "JPY", "GBP", "CHF", "CAD"])])].slice(0, 10);
      const host = el("div", { class: "frd-scroll frd-x" }, el("div", { class: "skeleton" }, el("div"), el("div")));
      const amount = el("input", { class: "bb-amber-input frd-rate", value: xr.amt, inputmode: "decimal", "aria-label": t("Valor", "Amount") }) as HTMLInputElement;
      const conv = el("span", { class: "frd-v" }), conv2 = el("span", { class: "frd-v" });
      const parseAmt = () => parseAmount(amount.value) ?? NaN;
      const tenorIn = el("input", { class: "bb-amber-input frd-time", value: xr.tenor, spellcheck: "false", "aria-label": t("Prazo ou data", "Tenor or date"), title: t("SP, 3M, 45 (dias) ou uma data", "SP, 3M, 45 (days) or a date") }) as HTMLInputElement;
      const when = () => (xr.tenor.toUpperCase() === "SP" || !xr.tenor ? null : parseDate(xr.tenor));
      const doConv = () => {
        const s = set, x = parseAmt(); xr.amt = amount.value;
        const d = when(), r = s && d ? brokenDate(s, d) : null, rate = r ? r.mid : s?.spotMid;
        conv.textContent = rate && Number.isFinite(x) ? `${num(x, 0)} ${a} = ${num(x * rate, 2)} ${b}` : "—";
        conv2.textContent = rate && Number.isFinite(x) ? `${num(x, 0)} ${b} = ${num(x / rate, 2)} ${a}` : "—";
      };
      amount.addEventListener("keydown", (e) => e.stopPropagation());
      amount.addEventListener("input", doConv);
      tenorIn.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter") tenorIn.blur(); });
      tenorIn.addEventListener("change", () => { xr.tenor = tenorIn.value.trim() || "SP"; const ok = xr.tenor.toUpperCase() === "SP" || !!when(); tenorIn.classList.toggle("bad", !ok); doConv(); if (ok) void fillMatrix(); });
      doConv();
      // dollars per unit of each currency, spot and at the date
      const fillMatrix = async () => {
        const d = when();
        const val = await Promise.all(list.map(async (c): Promise<{ spot: number; fwd: number | null } | null> => {
          if (c === "USD") return { spot: 1, fwd: 1 };
          const [x, y] = pairOf(c, "USD");
          const st = await setOf(x, y).catch(() => null);
          if (!st) return null;
          const r = d ? brokenDate(st, d) : null;
          const inv = x === "USD";
          return { spot: inv ? 1 / st.spotMid : st.spotMid, fwd: d ? (r ? (inv ? 1 / r.mid : r.mid) : null) : null };
        }));
        if (v.signal.aborted || !host.isConnected) return;
        const at = (i: number, j: number) => { const x = val[i], y = val[j]; if (!x || !y) return null; return d ? (x.fwd != null && y.fwd != null ? { r: x.fwd / y.fwd, s: x.spot / y.spot } : null) : { r: x.spot / y.spot, s: x.spot / y.spot }; };
        fill(host, el("table", { class: "grid frd-mx" },
          el("thead", {}, el("tr", {}, el("th", {}, d ? `${t("em", "at")} ${date(iso(d))}` : "Spot"), ...list.map((c) => el("th", { class: "n" }, c)))),
          el("tbody", {}, ...list.map((r, i) => el("tr", {}, el("td", { class: "lbl" }, r), ...list.map((c, j) => {
            const x = i === j ? null : at(i, j);
            return el("td", { class: `n ${x == null ? "missing" : "frd-go"}`, title: x == null ? undefined : d ? `${r}${c}: spot ${num(x.s, x.s < 20 ? 4 : 2)} · ${t("pontos", "points")} ${num((x.r - x.s) * pairScale(c, x.s).pip, 2)}` : `${pairOf(r, c).join("")} (FRD)`,
                              onclick: x == null ? undefined : () => { const [p, q] = pairOf(r, c); go({ a: p, b: q, tab: 0 }); } }, x == null ? "—" : num(x.r, x.r < 20 ? (d ? 5 : 4) : d ? 3 : 2));
          }))))));
      };
      void fillMatrix();
      const ccys = el("div", { class: "frd-row frd-conv" }, el("span", { class: "frd-l" }, t("Moedas", "Currencies")), ...list.map((c, i) => ccyInput(c, (x) => { const n = [...list]; n[i] = x; xr.list = [...new Set(n)]; keep(); paint(); }, `${t("Moeda", "Currency")} ${i + 1}`)),
        el("button", { type: "button", class: "btn sm", disabled: list.length >= 10, onclick: () => { const n = CCYS.find((x) => !list.includes(x.c)); if (n) { xr.list = [...list, n.c]; keep(); paint(); } } }, "+"),
        el("button", { type: "button", class: "btn sm", disabled: list.length <= 2, onclick: () => { xr.list = list.slice(0, -1); keep(); paint(); } }, "−"));
      return el("div", { class: "frd-left" }, el("div", { class: "frd-sub" }, el("span", {}, t("Cruzadas (linha = base, coluna = cotada)", "Cross Rates (row = base, column = quote)"))),
        el("div", { class: "frd-row frd-conv" }, el("span", { class: "frd-l" }, t("Data / prazo", "Date / tenor")), tenorIn, el("span", { class: "frd-l" }, t("Valor", "Amount")), amount), el("div", { class: "frd-row frd-conv" }, conv, conv2), ccys, host);
    }

    // ---- tab 12: par forward (one rate for a strip of equal settlements, PV-neutral on the quote curve)
    function parTab(): HTMLElement {
      const s = set!;
      const strips: [string, string[]][] = [[t("Mensal 6M", "Monthly 6M"), ["1M", "2M", "3M", "4M", "5M", "6M"]], [t("Trimestral 18M", "Quarterly 18M"), ["3M", "6M", "9M", "1Y", "15M", "18M"]], [t("Anual 5A", "Annual 5Y"), ["1Y", "2Y", "3Y", "4Y", "5Y"]], [t("Anual 10A", "Annual 10Y"), ["1Y", "2Y", "3Y", "4Y", "5Y", "6Y", "7Y", "8Y", "9Y", "10Y"]]];
      const rowOf = (tenor: string) => s.rows.find((r) => r.tenor === tenor);
      if (!s.cq) return el("div", { class: "frd-left" }, el("div", { class: "empty" }, t(`Sem curva de ${b} para descontar as liquidações`, `No ${b} curve to discount the settlements`)));
      return el("div", { class: "frd-left frd-scroll" }, ...strips.map(([label, ts]) => {
        const rs = ts.map(rowOf).filter((r): r is FwdRow => !!r);
        if (rs.length < ts.length) return el("section", { class: "frd-par" }, boxHead(null, label), el("div", { class: "note" }, t("A fonte a termo não chega a esse prazo.", "The forward source does not reach that maturity.")));
        const df = rs.map((r) => 1 / growth(rateAt(s.cq, r.days / 365) ?? 0, r.days));
        const par = (k: "bid" | "ask" | "mid") => (rs.some((r) => r[k] == null) ? null : rs.reduce((acc, r, i) => acc + r[k]! * df[i], 0) / df.reduce((x, y) => x + y, 0));
        return el("section", { class: "frd-par" }, boxHead(null, label),
          el("table", { class: "grid frd-tbl" }, th("T", t("Datas", "Dates"), t("Termo compra", "Fwds Bid"), t("Termo venda", "Fwds Ask"), t("Médio", "Mid"), t("Fator desc.", "Disc. factor")),
            el("tbody", {}, ...rs.map((r, i) => el("tr", {}, el("td", { class: "frd-t" }, r.tenor), el("td", { class: "frd-d" }, date(iso(r.date))), cell(out(r.bid)), cell(out(r.ask)), cell(out(r.mid)), cell(num(df[i], 6)))),
              el("tr", { class: "frd-sp" }, el("td", { class: "frd-t" }, "PAR"), el("td", {}), cell(out(par("bid"))), cell(out(par("ask"))), cell(out(par("mid"))), el("td", {})))));
      }), el("div", { class: "note" }, t("Taxa única que zera o valor presente da série de liquidações iguais, descontada na curva da moeda cotada.", "The single rate that zeroes the present value of the strip of equal settlements, discounted on the quote currency's curve.")));
    }

    // ---- tab 13: historic rate rollover (an old contract rate carried to a new date)
    function rollTab(): HTMLElement {
      const s = set!;
      roll.rate ||= s.spotMid.toFixed(s.dp); roll.near ||= iso(s.spot); roll.far ||= iso(tenorDate("3M", s.spot, today, cal));
      const res = el("div", { class: "frd-roll" });
      const inp = (k: keyof typeof roll, type: string, label: string) => {
        const i = el("input", { type, class: "bb-amber-input frd-in", value: roll[k], "aria-label": label }) as HTMLInputElement;
        i.addEventListener("keydown", (e) => e.stopPropagation());
        i.addEventListener("input", () => { roll[k] = i.value; calc(); });
        return el("div", { class: "frd-row" }, el("span", { class: "frd-l wide" }, label), i);
      };
      const calc = () => {
        const old = Number(roll.rate.replace(",", ".")), amt = parseAmount(roll.amt) ?? NaN;
        const n = roll.near ? brokenDate(s, fromIso(roll.near)) : null, f = roll.far ? brokenDate(s, fromIso(roll.far)) : null;
        if (!n || !f || f.days <= n.days || !(old > 0)) return fill(res, el("div", { class: "note" }, t("Informe uma taxa e duas datas dentro da curva, a segunda depois da primeira.", "Give a rate and two dates inside the curve, the second after the first.")));
        const gain = (n.mid - old) * amt;                                        // long base: value at the near date of the old rate
        const r = rateAt(s.cq, (f.days - n.days) / 365);
        const hist = r == null ? null : f.mid - (n.mid - old) * growth(r, f.days - n.days);      // off-market forward: the gain financed to the far date
        const kv = (k: string, x: string) => el("div", { class: "scr-kv" }, el("span", { class: "scr-k" }, k), el("span", { class: "scr-v" }, x));
        fill(res, kv(t("Termo de mercado, 1ª data", "Market forward, near date"), out(n.mid)), kv(t("Termo de mercado, 2ª data", "Market forward, far date"), out(f.mid)), kv(t("Pontos de swap (médio)", "Swap points (mid)"), pts(f.pts - n.pts)),
          kv(t(`Resultado a financiar (${b})`, `Result to finance (${b})`), num(gain, 2)), kv(t(`Juro de ${b} no período`, `${b} rate over the period`), r == null ? "—" : `${num(r, 3)}%`), kv(t("Taxa rolada (histórica)", "Rolled (historic) rate"), out(hist)));
      };
      calc();
      return el("div", { class: "frd-left frd-scroll" }, boxHead(null, t("Pré-entrega / rolagem a taxa histórica", "Predelivery / historic rate rollover")),
        el("div", { class: "frd-form" }, inp("rate", "text", t("Taxa original do contrato", "Original contract rate")), inp("amt", "text", t(`Valor (${a}, comprado)`, `Amount (${a}, bought)`)), inp("near", "date", t("Data de entrega original", "Original delivery date")), inp("far", "date", t("Nova data", "New date"))), res);
    }

    const setExport = () => {
      const s = set;
      if (s) v.setExport(() => ({ name: `frd_${a}${b}_${iso(today)}`, header: ["tenor", "date", "pts_bid", "pts_ask", "pts_mid", "fwd_bid", "fwd_ask", "fwd_mid", "implied_yield", "days", "source"],
        rows: s.rows.map((r) => [r.tenor, iso(r.date), r.ptsBid, r.ptsAsk, r.pts, r.bid, r.ask, r.mid, r.iy, r.days, r.spot ? spotNote : r.src]) }));
    };
    function paint() {
      if (!pair) return;
      const s = set;
      fill(quoteBox, fxQuoteHead(pair, { valueDate: s ? iso(s.spot) : undefined }));
      const curveText = (cv: RateCurve | null, c: string) => (cv ? `${c}: ${srcText(cv.source)}${cv.index ? ` ${cv.index}` : ""}${cv.asof ? ` (${date(cv.asof)})` : ""}` : `${c}: —`);
      const mk = used !== "CIP" ? fwds?.sources[used as "CME"] : null;
      const note = `${spotNote} · ${mk ? `${t(...MARKET[used as "CME"])} ${date(mk.date)} · ${srcText(mk.source)}` : direct ? t("juros digitados", "typed rates") : `${curveText(cb, a)} · ${curveText(cq, b)} · ${CIP_NOTE(family)}`}`;
      const leg = el("div", { class: "frd-leg" }, el("button", { type: "button", class: "frd-lg", "aria-expanded": String(legend), onclick: () => { legend = !legend; paint(); } }, el("span", { class: "n" }, "4) "), t("Legenda", "Legend")), note);
      const full = legend ? el("div", { class: "frd-legend" },
        el("div", {}, el("i", { class: "cy" }), t("linha do spot, com a compra e a venda da fonte escolhida", "spot row, with the chosen source's bid and ask")),
        el("div", {}, el("i", { class: "am" }), t("Pts/Termo médio: o valor único da fonte a termo. Compra/venda do termo = compra/venda do spot + pontos médios. Pts compra/venda: só quando a fonte publica os dois (nenhuma gratuita publica).", "Pts/Fwd mid: the forward source's single value. Outright bid/ask = spot bid/ask + mid points. Pts bid/ask: only when the source publishes both (no free one does).")),
        el("div", {}, el("i", { class: "mu" }), t("pontos por paridade onde a fonte de mercado não chega (Automática)", "points by parity where the market source does not reach (Auto)")),
        el("div", {}, curveText(cb, a)), el("div", {}, curveText(cq, b)), family ? el("div", {}, CIP_NOTE(family)) : null,
        calMissing.length ? el("div", {}, t(`Sem calendário de feriados: ${calMissing.join(", ")} (só fins de semana)`, `No holiday calendar: ${calMissing.join(", ")} (weekends only)`)) : null,
        ...loadErr.map((x) => el("div", { class: "down" }, x))) : null;
      if (!s) {
        fill(v.body, el("div", { class: "frd" }, loading ? el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "80%" } })) : el("div", { class: "empty" },
          instant() && !past?.rows.some((x) => x.kind === "last") ? t("Sem spot na fonte para esse instante.", "The source has no spot for that instant.")
            : !cb || !cq ? t(`Sem curva de juros ${!cb && !cq ? "das duas moedas" : `para ${!cb ? a : b}`} nessa data: marque 'Entrada direta' e digite o juro.`, `No rate curve ${!cb && !cq ? "for the two currencies" : `for ${!cb ? a : b}`} on that date: tick 'Direct Input' and type the rate.`)
              : t("Sem dados desta fonte a termo para o par.", "No data from this forward source for the pair."),
          el("div", {}, el("button", { type: "button", class: "btn sm", onclick: () => void reload(false) }, t("Tentar de novo", "Retry")))), full, leg, foot()));
        return;
      }
      const left = tab === 1 ? crossTab() : tab === 2 ? parTab() : tab === 3 ? rollTab() : forwards();
      fill(v.body, el("div", { class: "frd" }, el("div", { class: `frd-main${trading ? " one" : ""}` }, left, trading ? null : calcs()), full, leg, foot()));
      setExport();
    }
    const foot = () => suggestedBar([
      { fn: "ALLQ", text: ["Ver que fontes têm o melhor preço", "See which sources offer the best price"], run: () => v.run(`ALLQ ${a}${b}`) },
      { fn: "IGPC", text: ["Analisar o gráfico de candles do par", "Analyze candlestick charts"], run: () => v.run(`${pairCmd(...pairOf(a, b))} CHART 6M`) },
      { fn: "FXFM", text: ["Distribuição prevista do câmbio", "Forecast distribution of the rate"], run: () => v.run(`FXFM ${pairOf(a, b).join("")}`) }]);

    numberKeys(v, (n) => {
      if (n >= 10 && n <= 13) { go({ tab: n - 10 }); return true; }
      if (n === 4) { legend = !legend; paint(); return true; }
      const btn = n <= 3 ? v.tool.querySelector<HTMLElement>(`.fa-bar [data-n="${n}"]`) : null;
      if (btn) { setTimeout(() => btn.click()); return true; }
      return false;
    });

    controls();
    v.body.replaceChildren(el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "80%" } }), el("div", { style: { width: "60%" } })));
    let seq = 0;
    const reload = async (first: boolean) => {
      const my = ++seq;
      loading = true;
      loadErr = [];
      try {
        const [mb, mq] = pairOf(a, b), at = instant(), day = dayArg();
        const p = await loadPair(a, b);
        if (v.signal.aborted || my !== seq) return;
        pair = p;
        v.subtitle(`${a}${b}`);
        if (first) paint();
        const [cv, fw, h, q, pq] = await Promise.all([pairCurves(a, b, day), mb === a ? loadForwards(mb, mq, day).catch((e) => { loadErr.push((e as Error).message); return null; }) : Promise.resolve(null), loadCal(a, b),
          loadQuotes(a, b).catch((e) => { loadErr.push((e as Error).message); return null; }), at ? loadQuotes(a, b, at).catch((e) => { loadErr.push((e as Error).message); return null; }) : Promise.resolve(null)]);
        if (v.signal.aborted || my !== seq) return;
        cb = cv.cb; cq = cv.cq; family = cv.family; fwds = fw; cal = h.cal; calMissing = h.missing; quotes = q; past = pq;
        legs = null;
        if (via) { const [x, y] = await Promise.all([setOf(a, via), setOf(via, b)]); if (v.signal.aborted || my !== seq) return; if (x && y) legs = { av: x, vb: y }; }
        loading = false;
        // a refresh while the user types in a calculator would steal the focus: only the data moves on
        const act = document.activeElement;
        const typing = !first && v.body.contains(act) && (act instanceof HTMLInputElement || act instanceof HTMLSelectElement);
        if (!typing) rebuild();
        if (!v.tool.contains(act) || first) controls();
        v.status({ source: srcText([...new Set([p.source, ...(used === "CIP" ? [cb?.source, cq?.source] : [fwds?.sources[used as "CME"]?.source])])].filter(Boolean).join(" · ")), event: isPast() ? iso(today) : p.date, ingested: p.ingested,
                   base: used === "CIP" ? t("termo = paridade coberta", "forward = covered parity") : t(...MARKET[used as "CME"]), badge: p.fixture ? "fixture" : p.stale ? "stale" : "fresh", badgeText: p.fixture ? "FIXTURE" : isPast() || time ? t("histórico", "historic") : t("atual", "fresh") });
      } catch (e) {
        if ((e as Error)?.name === "AbortError" || v.signal.aborted || my !== seq) return;
        loading = false;
        if (first || !pair) {
          fill(v.body, el("div", { class: "err", role: "alert" }, el("strong", {}, t(`Sem cotação para ${a}${b}`, `No price for ${a}${b}`)), el("div", {}, (e as Error).message), el("button", { type: "button", class: "btn sm", onclick: () => void reload(true) }, t("Tentar de novo", "Retry"))));
          v.status({ badge: "error", badgeText: t("erro", "error") });
        } else { loadErr.push((e as Error).message); paint(); }
      }
    };
    await reload(true);
    const timer = setInterval(() => { if (auto && !isPast() && !time) void reload(false); }, 60_000);
    v.onDispose(() => clearInterval(timer));
  },
});

/** Third Wednesdays of March, June, September and December after a date. */
function immDates(from: Date, n: number): Date[] {
  const out: Date[] = [];
  for (let m = from.getMonth(), y = from.getFullYear(); out.length < n; m++) {
    if (m > 11) { m = 0; y++; }
    if (m % 3 !== 2) continue;
    const first = new Date(y, m, 1, 12), d = new Date(y, m, 1 + ((3 - first.getDay() + 7) % 7) + 14, 12);
    if (d > from) out.push(d);
  }
  return out;
}
/** FXIP's region of a currency (the tail its screens take). */
export function regionOf(c: string): string {
  if (["CNY", "HKD", "INR", "KRW", "SGD", "TWD", "THB", "IDR", "MYR", "PHP"].includes(c)) return "ASIA";
  if (["PLN", "HUF", "CZK", "RON", "TRY", "ZAR"].includes(c)) return "EMEA";
  if (["BRL", "MXN", "CLP", "COP", "ARS"].includes(c)) return "LATAM";
  return ["ILS", "SAR", "AED"].includes(c) ? "MIDEAST" : "G10";
}
