// CHART's data: prices of any subject (a security, or a macro series "SGS:432" as close-only bars), the field catalogue and
// the field histories of the worker (/api/chart/…), and currency conversion by dated rates. No DOM.
import { api, apiContract, qs } from "../api";
import type { PricesV1, SecurityRefV1 } from "../contracts.gen";
import { bilingual, date, t } from "../format";
import type { View } from "../types";
import { clientField, finite, joinHist, minorUnit, type CBar, type HistPoint, type Shape } from "./chart-core";

export interface FieldDef { code: string; short: [string, string]; name: [string, string]; group: string; unit: string; shape: Shape; client: boolean; source: [string, string] }
export interface FieldList { ticker: string; kind: string; fields: FieldDef[]; groups: Record<string, [string, string]>; benchmarks: string[]; intraday: boolean }
export interface Related { ticker: string; kind: string; peers: string[]; group: string | null; error: string | null; benchmarks: string[] }
export interface Tenor { key: string; label: [string, string] }
export interface Hist {
  field: string; unit: string; shape: Shape; points: HistPoint[]; currency: string | null; source: string; method: [string, string] | null; pit: boolean | null;
  note: [string, string] | null; ingested_at: string | null; loading: { done: number; total: number } | null; tenors: Tenor[] | null; tenor: string | null; name: [string, string];
}

/** "SGS:432": a macro series rather than a security. */
export const isSeries = (id: string) => id.includes(":");
const enc = encodeURIComponent;

/** Last price is always there, whatever the worker answers (an older worker, a failed request). */
export const LAST_PX: FieldDef = { code: "PR005", short: ["Últ preço", "Last Px"], name: ["Último preço", "Last Price"], group: "price", unit: "px", shape: "daily", client: true, source: ["", ""] };

const lists = new Map<string, Promise<FieldList>>();
/** Fields that can be charted for a subject (kept for the session; a failure is asked again). */
export function fieldList(id: string): Promise<FieldList> {
  const k = id.toUpperCase();
  let p = lists.get(k);
  if (!p) {
    p = api<FieldList>(`/api/chart/fields/${enc(k)}`);
    lists.set(k, p);
    p.catch(() => lists.delete(k));
    if (lists.size > 80) lists.delete(lists.keys().next().value!);
  }
  return p;
}
const relatedCache = new Map<string, Promise<Related>>();
export function relatedOf(id: string): Promise<Related> {
  const k = id.toUpperCase();
  let p = relatedCache.get(k);
  if (!p) {
    p = api<Related>(`/api/chart/related/${enc(k)}`);
    relatedCache.set(k, p);
    p.catch(() => relatedCache.delete(k));
  }
  return p;
}

export type PriceBar = PricesV1["bars"][number];
export interface Loaded {
  id: string; series: boolean; sec: Partial<SecurityRefV1> & { unit?: string | null; name_en?: string | null }; bars: CBar[]; sources: string[]; errors: string[]; ingested: string | null; stale: boolean;
  dividends: { date: string; title: string }[]; splits: { date: string; title: string }[]; raw: PricesV1 | null; note: string; canExport: boolean; freq?: string; bar?: string; url?: string;
}

/** The bars of a subject: prices.v1, or the series' own observations. `years` trims a series (the price answer is whole). */
export async function loadSubject(id: string, signal: AbortSignal, years = 100): Promise<Loaded> {
  if (isSeries(id)) {
    const d = await api<any>(`/api/chart/series/${enc(id)}?${qs({ years })}`, { signal, timeoutMs: 60_000 });
    return { id, series: true, sec: d.security, bars: d.bars, sources: d.sources ?? [], errors: d.errors ?? [], ingested: d.ingested_at ?? null, stale: !!d.stale, dividends: [], splits: [], raw: null, canExport: d.usage?.export !== false,
      note: d.note ? t(d.note[0], d.note[1]) : "", freq: d.freq, bar: d.bar, url: d.url };
  }
  const d = await apiContract("prices.v1", `/api/prices/${enc(id)}`, { signal });
  const ccy = d.security?.currency ?? "";
  return {
    id, series: false, sec: d.security ?? {}, bars: d.bars as CBar[], sources: d.sources ?? [], errors: d.errors ?? [], ingested: d.ingested_at ?? null,
    stale: !!(d.metadata?.stale ?? (d.errors ?? []).length > 0), raw: d, note: "", canExport: d.metadata?.usage.export !== false,
    dividends: (d.dividends ?? []).flatMap((x: any) => (x.ex_date && x.rate ? [{ date: x.ex_date, title: `${x.label ?? ""} ${x.rate} ${ccy}`.trim() }] : [])),
    splits: splitsOf(d),
  };
}
/** Splits of a price answer: brapi's share events, or the jumps of split_adj (US bars are stored as traded). */
function splitsOf(d: PricesV1): { date: string; title: string }[] {
  const ev = (d.share_events ?? []).map((e: any) => ({ date: e.date, title: `${e.factor}:1` }));
  if (ev.length) return ev;
  const out: { date: string; title: string }[] = [];
  let prev: number | null = null;
  for (const b of d.bars as any[]) {
    const f = b.split_adj ?? 1;
    if (prev !== null && Math.abs(prev / f - 1) > 1e-9) out.push({ date: b.date, title: `${Number((prev / f).toFixed(4))}:1` });
    prev = f;
  }
  return out;
}

/** "Sem ajuste" (CHART tail SEMAJ): a B3 subject's bars as traded — brapi v2's raw OHLC stored with includeRaw
 *  (GET /api/brapi/stocks/raw-bars, no request to brapi) on the dates that have them, volume from the price answer.
 *  No dividend-adjusted close (ADJ means nothing on unadjusted prices). `note` says the span, or why there is none. */
export async function asTraded(sub: Loaded, signal: AbortSignal): Promise<{ sub: Loaded; note: string; ok: boolean }> {
  if (sub.series || !/^[A-Z]{4}\d{1,2}[A-Z]?$/.test(sub.id)) {
    return { sub, ok: false, note: t("sem ajuste: só ações da B3 (barras como negociadas da brapi)", "unadjusted: B3 equities only (brapi as-traded bars)") };
  }
  try {
    const d = await api<any>(`/api/brapi/stocks/raw-bars/${enc(sub.id)}`, { signal });
    const raw: any[] = d.bars ?? [];
    if (!raw.length) return { sub, ok: false, note: t("sem ajuste indisponível: nenhuma barra como negociada armazenada (plano da brapi sem includeRaw?) — preços no padrão da fonte",
      "unadjusted unavailable: no as-traded bars stored (brapi plan without includeRaw?) — prices on the source's basis") };
    const vol = new Map(sub.bars.map((b) => [b.date, b.volume ?? null]));
    const bars = raw.filter((b) => b.close != null).map((b): CBar => ({ date: b.date, open: b.open, high: b.high, low: b.low, close: b.close, adj_close: null, volume: vol.get(b.date) ?? null }));
    const first = bars[0]?.date, cut = sub.bars.find((b) => b.date < first);
    return { sub: { ...sub, bars, sources: [...new Set([...sub.sources, d.source ?? "brapi v2 (includeRaw)"])] }, ok: true,
      note: t(`sem ajuste (como negociado, brapi): ${date(first)} a ${date(bars[bars.length - 1].date)}${cut ? "; antes disso não há barra crua" : ""}`,
              `unadjusted (as traded, brapi): ${date(first)} to ${date(bars[bars.length - 1].date)}${cut ? "; no raw bar before that" : ""}`) };
  } catch (e) {
    if ((e as Error)?.name === "AbortError") throw e;
    return { sub, ok: false, note: `${t("sem ajuste indisponível", "unadjusted unavailable")}: ${(e as Error).message}` };
  }
}

export function loadHist(id: string, field: string, tenor: string | undefined, start: string, signal: AbortSignal): Promise<Hist> {
  return api<Hist>(`/api/chart/hist/${enc(id)}?${qs({ fld: field, tenor, start })}`, { signal, timeoutMs: 90_000 });
}

/** A field of a subject as close-only bars on the subject's own dates; `error` says why there is none. */
export interface FieldData {
  def: FieldDef; bars: CBar[]; unit: string; currency: string | null; source: string; note: string; tenors: Tenor[]; tenor?: string; error?: string; loading?: { done: number; total: number } | null;
  shape: Shape; ingested?: string | null;
}
export async function fieldData(sub: Loaded, def: FieldDef, o: { tenor?: string; from: string; signal: AbortSignal }): Promise<FieldData> {
  const base = { def, unit: def.unit, currency: sub.sec.currency ?? null, source: "", note: "", tenors: [] as Tenor[], shape: def.shape };
  const bars = sub.bars.filter((b) => finite(b.close));
  if (def.code === "PR005") return { ...base, bars, unit: sub.series ? sub.sec.unit ?? "" : "px" };
  const only = (b: CBar, x: number): CBar => ({ ...b, open: null, high: null, low: null, close: x, adj_close: null, volume: null });
  if (def.client) {
    const year = /CRYPTO|PERP/.test(String(sub.sec.market ?? "")) ? 365 : 252;
    const vals = clientField(def.code, bars, o.from, year);
    const out = bars.flatMap((b, i) => (finite(vals[i]) ? [only(b, vals[i] as number)] : []));
    return { ...base, bars: out, currency: def.unit === "px" || def.unit === "money" ? base.currency : null,
      ...(out.length ? {} : { error: t(`${sub.id} não tem ${def.name[0].toLowerCase()} na fonte de preços`, `${sub.id} has no ${def.name[1].toLowerCase()} in its price source`) }) };
  }
  const first = bars[0]?.date ?? o.from;
  // A year before the window, so that a step (an EPS, a target) already has its value on the first bar.
  const want = o.from <= "0001" ? first : new Date(Date.parse(`${o.from}T00:00:00Z`) - 400 * 86_400_000).toISOString().slice(0, 10);
  const start = want > first || !bars.length ? want : first;
  try {
    const h = await loadHist(sub.id, def.code, o.tenor, start, o.signal);
    const src = h.source, note = [h.note ? t(h.note[0], h.note[1]) : "", h.loading ? t(`carregando ${h.loading.done}/${h.loading.total}`, `loading ${h.loading.done}/${h.loading.total}`) : ""].filter(Boolean).join(" · ");
    const meth = h.method ? t(h.method[0], h.method[1]) : "";
    let out: CBar[];
    if (h.shape === "daily" || !bars.length) out = h.points.map((p) => ({ date: p.date, close: p.value, source: src }));
    else {
      const dates = bars.map((b) => b.date);
      const vals = joinHist(dates, h.points, h.shape);
      out = bars.flatMap((b, i) => (finite(vals[i]) ? [{ ...only(b, vals[i] as number), source: src }] : []));
      // Points after the last bar (today's consensus before the first trade) keep their own date.
      const last = dates[dates.length - 1] ?? "";
      if (h.shape === "step") out.push(...h.points.filter((p) => p.date > last).map((p) => ({ date: p.date, close: p.value, source: src })));
    }
    return { ...base, bars: out, currency: h.currency, source: src, note: [note, meth].filter(Boolean).join(" · "), tenors: h.tenors ?? [], tenor: h.tenor ?? undefined, loading: h.loading, shape: h.shape, ingested: h.ingested_at,
      ...(out.length || h.loading ? {} : { error: t("sem dados no período", "no data in this period") }) };
  } catch (e) {
    if ((e as Error)?.name === "AbortError") throw e;
    return { ...base, bars: [], error: bilingual(String((e as Error)?.message ?? e)) };
  }
}

/** Calendar-dated currency conversion: day -> units of `to` per unit of `from`. BCB's PTAX for BRL / USD / EUR, Yahoo's
 *  daily cross (or both legs through the dollar) for the others; quotes in pence, cents… (GBp, ZAc) in their currency. */
export async function chartFx(v: View, from?: string | null, to?: string, start?: string): Promise<((day: string) => number | undefined) | undefined> {
  if (!to) return undefined;
  const m = minorUnit(from);
  if (!m) throw new Error("Currency unavailable");
  const src = m.ccy;
  if (src === to) return m.k === 1 ? undefined : () => m.k;
  const years = start ? Math.max(1, Math.ceil((Date.now() - Date.parse(start)) / (365.25 * 86_400_000)) + 1) : 2;
  type Pt = { time: string; value: number };
  const closes = (id: string) => apiContract("prices.v1", `/api/prices/${enc(id)}?${qs({ years })}`, { signal: v.signal }).then((x) => {
    const pts: Pt[] = [...x.bars].sort((a, b) => a.date.localeCompare(b.date)).flatMap((b) => (finite(b.close) && b.close > 0 ? [{ time: b.date, value: b.close }] : []));
    if (!pts.length) throw new Error("Currency history empty");
    return pts;
  });
  const asOf = (series: Pt[], at: string) => {
    let lo = 0, hi = series.length;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      if (series[mid].time <= at) lo = mid + 1; else hi = mid;
    }
    const hit = series[lo - 1];
    return hit && Date.parse(at) - Date.parse(hit.time) <= 7 * 86_400_000 ? hit.value : undefined;
  };
  const BCB = ["BRL", "EUR", "USD"];
  if (BCB.includes(src) && BCB.includes(to)) {
    const rates = (ccy: string) => (ccy === "BRL" ? Promise.resolve([] as Pt[]) : closes(`${ccy}BRL.FX`));
    const [a, b] = await Promise.all([rates(src), rates(to)]);
    return (day) => {
      const x = src === "BRL" ? 1 : asOf(a, day), y = to === "BRL" ? 1 : asOf(b, day);
      return x && y ? (x / y) * m.k : undefined;
    };
  }
  try {
    const pts = await closes(`${src}${to}_X.YF`);
    return (day) => { const x = asOf(pts, day); return x ? x * m.k : undefined; };
  } catch (e) {
    if ((e as Error)?.name === "AbortError" || src === "USD" || to === "USD") throw e;
    const [a, b] = await Promise.all([closes(`${src}USD_X.YF`), closes(`${to}USD_X.YF`)]);
    return (day) => { const x = asOf(a, day), y = asOf(b, day); return x && y ? (x / y) * m.k : undefined; };
  }
}

/** Bars in another currency; without the rates they stay as they are and the note says so. */
export async function convertBars(v: View, bars: CBar[], source?: string | null, target?: string): Promise<{ bars: CBar[]; currency: string | null; note: string }> {
  const own = source ?? null;
  if (!target || target === source) return { bars, currency: own, note: "" };
  try {
    const at = await chartFx(v, source, target, bars[0]?.date);
    if (!at) return { bars, currency: target, note: "" };
    const out = bars.flatMap((b) => {
      const f = at(b.date);
      if (!f) return [];
      const c = (x: number | null | undefined) => (x == null ? null : x * f);
      return [{ ...b, open: c(b.open), high: c(b.high), low: c(b.low), close: b.close * f, adj_close: c(b.adj_close) }];
    });
    if (!out.length) throw new Error("No overlapping FX dates");
    return { bars: out, currency: target, note: "" };
  } catch (e) {
    if ((e as Error)?.name === "AbortError") throw e;
    return { bars, currency: own, note: t(`Sem histórico de câmbio ${source ?? "?"}/${target}: na moeda local.`, `No ${source ?? "?"}/${target} FX history: in local currency.`) };
  }
}
