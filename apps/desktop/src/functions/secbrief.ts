// Company brief from the brapi v2 data, shared by DESC and TEAR: revenue by activity (SEGM), control (OWNN / HDS),
// next earnings (ERN), the latest important news (CN), fund money (CROWD) and insider net flow (INS). Each block is
// one request to a route that already exists (revenue-sources, company/control, ern, news, fundsv2/holders,
// insiders), fetched after the screen has drawn and kept here for a few minutes, so reopening the screen costs no
// brapi quota. A block whose source fails, or that has nothing, resolves to null and the screen leaves it out.
import { api, qs } from "../api";
import { t } from "../format";

/** B3 cash-market code (PETR4, TAEE11, BPAC11): the blocks are asked only for these. */
export const isB3 = (sec: string) => /^[A-Z]{4}\d{1,2}[A-Z]?$/.test(sec);

const TTL_MS = 15 * 60_000;
const memo = new Map<string, { at: number; p: Promise<any> }>();

/** One GET shared by every screen for TTL_MS. No view signal: a closed screen must not abort a request another one
 *  waits on (callers check that their nodes are still on screen). A failure is not kept. */
export function shared<T = any>(path: string, timeoutMs = 60_000): Promise<T> {
  const hit = memo.get(path);
  if (hit && Date.now() - hit.at < TTL_MS) return hit.p;
  const p = api<T>(path, { timeoutMs });
  memo.set(path, { at: Date.now(), p });
  p.catch(() => { if (memo.get(path)?.p === p) memo.delete(path); });
  if (memo.size > 200) memo.delete(memo.keys().next().value!);
  return p;
}

/** A failure as null (the block is left out). */
const soft = <T>(p: Promise<T>): Promise<T | null> => p.catch(() => null);

// ------------------------------------------------------------------ revenue by activity

export interface RevenueBrief { year: number | null; currency: string | null; total: number | null; acts: { label: string; code: string; share: number | null; growth: number | null }[];
  lookThrough: boolean; source: string; status: string | null }

export function revenueOf(d: any): RevenueBrief | null {
  const r = (d?.results ?? [])[0];
  if (!r) return null;
  const years: any[] = (r.years ?? []).filter((y: any) => (y.activities ?? []).length);
  const y = years.sort((a, b) => (b.fiscalYear ?? 0) - (a.fiscalYear ?? 0))[0];
  const lt = r.lookThrough;
  const list: any[] = y ? y.activities : lt?.activities ?? [];
  if (!list.length) return null;
  const acts = [...list].sort((a, b) => (b.share ?? b.weight ?? 0) - (a.share ?? a.weight ?? 0))
    .map((a) => ({ label: a.activityLabel ?? a.label ?? a.activity, code: a.activity, share: a.share ?? a.weight ?? null, growth: a.growth ?? null }));
  return { year: y?.fiscalYear ?? null, currency: y?.currency ?? null, total: y?.segmentsTotal ?? null, acts, lookThrough: !y, source: d.source ?? "brapi v2",
           status: y?.status && y.status !== "ok" ? y.status : null };
}
export const revenue = (sec: string) => soft(shared(`/api/revenue-sources?${qs({ symbols: sec })}`).then(revenueOf));

// ------------------------------------------------------------------ control

const CONTROL: Record<string, [string, string]> = {
  state: ["Estatal", "State"], foreign: ["Estrangeiro", "Foreign"], person: ["Pessoa física / família", "Individual / family"],
  company: ["Empresa", "Company"], fund: ["Fundo", "Fund"], dispersed: ["Sem controlador (difuso)", "No controller (dispersed)"],
};
export const controlLabel = (k: string | null | undefined) => (k && CONTROL[k] ? t(...CONTROL[k]) : k ?? "—");

export interface ControlBrief { type: string; controllers: string[]; votingPct: number | null; totalPct: number | null; freeFloat: number | null;
  largest: string | null; largestPct: number | null; agreement: boolean; asOf: string | null; source: string; fallback: boolean }

export function controlOf(d: any): ControlBrief | null {
  const r = (d?.rows ?? [])[0];
  if (!r) return null;
  return { type: r.control_type, controllers: r.controllers ?? [], votingPct: r.controllers_on_pct ?? null, totalPct: r.controllers_total_pct ?? null,
           freeFloat: r.free_float_pct ?? null, largest: r.largest ?? null, largestPct: r.largest_pct ?? null, agreement: !!r.agreement,
           asOf: r.as_of ?? null, source: r.source ?? d.source ?? "", fallback: r.source_used === "fallback" };
}
export const control = (sec: string) => soft(shared(`/api/company/control?${qs({ tickers: sec })}`).then(controlOf));

// ------------------------------------------------------------------ next earnings

export interface ErnBrief { next: { date: string; kind: string; period: string | null; status: string | null; days: number | null } | null;
  call: string | null; last: { date: string; period: string | null } | null; source: string }

export function ernOf(d: any, sec: string, today = new Date().toISOString().slice(0, 10)): ErnBrief | null {
  if (!d) return null;
  const rows: any[] = (d.rows ?? []).filter((r: any) => (!r.ticker || r.ticker === sec) && r.date >= today).sort((a: any, b: any) => (a.date < b.date ? -1 : 1));
  const res = rows.find((r) => r.kind !== "CALL");
  const call = rows.find((r) => r.kind === "CALL" && (!res || r.date >= res.date));
  const last = d.last?.[sec] ?? null;
  if (!res && !last) return null;
  return { next: res ? { date: res.date, kind: res.kind, period: res.period ?? null, status: res.status ?? null, days: res.days ?? null } : null,
           call: call?.date ?? null, last: last ? { date: last.date, period: last.period ?? null } : null,
           source: d.source_used === "brapi" ? "brapi v2" : t("CVM (estimado pelo histórico)", "CVM (estimated from history)") };
}
export const earnings = (sec: string) => soft(shared(`/api/ern?${qs({ tickers: sec, days: 200 })}`).then((d) => ernOf(d, sec)));

// ------------------------------------------------------------------ news

const EVENT: Record<string, [string, string]> = {
  dividends: ["Proventos", "Dividends"], earnings: ["Resultado", "Earnings"], analyst: ["Analistas", "Analysts"],
  legal_regulatory: ["Jurídico/regulatório", "Legal/regulatory"], mna: ["Fusões e aquisições", "M&A"], m_and_a: ["Fusões e aquisições", "M&A"],
  guidance: ["Projeções", "Guidance"], management: ["Administração", "Management"], buyback: ["Recompra", "Buyback"],
  debt: ["Dívida", "Debt"], offering: ["Oferta", "Offering"], operations: ["Operacional", "Operations"], macro: ["Macro", "Macro"],
};
export const eventLabel = (k: string | null | undefined) => (!k ? "" : EVENT[k] ? t(...EVENT[k]) : k.replace(/_/g, " "));

export interface NewsItem { title: string; url: string | null; at: string; importance: number | null; event: string; sentiment: string | null; publisher: string }

/** The 3 latest stories with brapi importance >= 3, completed by the latest others; without brapi (local feed) the
 *  3 latest. */
export function newsOf(d: any, n = 3): { items: NewsItem[]; brapi: boolean } | null {
  const gs: any[] = d?.groups ?? [];
  if (!gs.length) return null;
  const items: NewsItem[] = gs.map((g) => ({ title: g.title ?? g.subject ?? "", url: g.url ?? g.link ?? null, at: g.published_at ?? g.latest ?? g.time ?? "",
    importance: typeof g.importance === "number" ? g.importance : null, event: eventLabel(g.eventType),
    sentiment: typeof g.sentiment === "object" ? g.sentiment?.label ?? null : g.sentiment ?? null, publisher: g.publisher ?? g.src ?? "" }))
    .filter((x) => x.title && x.at).sort((a, b) => (a.at < b.at ? 1 : -1));
  const top = items.filter((x) => (x.importance ?? 0) >= 3).slice(0, n);
  const rest = items.filter((x) => !top.includes(x)).slice(0, n - top.length);
  const out = [...top, ...rest].sort((a, b) => (a.at < b.at ? 1 : -1));
  return out.length ? { items: out, brapi: d.source_used === "brapi" } : null;
}
export const news = (sec: string) => soft(shared(`/api/news?${qs({ tickers: sec, limit: 20 })}`).then((d) => newsOf(d)));

// ------------------------------------------------------------------ fund money

export interface FundsBrief { value: number | null; funds: number | null; buyers: number | null; sellers: number | null; change: number | null;
  changePct: number | null; month: string | null; source: string }

export function fundsOf(d: any): FundsBrief | null {
  const x = d?.data ?? {}, s = x.summary ?? {};
  const value = s.total_value ?? s.total_market_value ?? null;
  if (value == null && !s.funds_count) return null;
  const change = s.change_value ?? null, before = value != null && change != null ? value - change : null;
  return { value, funds: s.funds_count ?? null, buyers: s.buyers_count ?? null, sellers: s.sellers_count ?? null, change,
           changePct: before && before > 0 ? change! / before : null, month: x.reference_date ?? null, source: d.source ?? "brapi" };
}
export const funds = (sec: string) => soft(shared(`/api/fundsv2/holders?${qs({ symbol: sec, scope: "all", limit: 1 })}`, 120_000).then(fundsOf));

// ------------------------------------------------------------------ insiders

export interface InsBrief { months: number; net: number | null; buys: number; sells: number; buyValue: number | null; sellValue: number | null;
  lastMonth: string | null; source: string }

export function insidersOf(d: any): InsBrief | null {
  const s = d?.summary;
  if (!s || (!s.buys && !s.sells)) return null;
  const bm: any[] = d.by_month ?? [];
  return { months: d.months ?? 6, net: s.net_value ?? null, buys: s.buys ?? 0, sells: s.sells ?? 0, buyValue: s.buy_value ?? null,
           sellValue: s.sell_value ?? null, lastMonth: bm.length ? bm[bm.length - 1].month : null, source: d.source ?? "brapi" };
}
export const insiders = (sec: string) => soft(shared(`/api/insiders/${encodeURIComponent(sec)}?${qs({ months: 6 })}`).then(insidersOf));

// ------------------------------------------------------------------ multiples over time (TEAR)

export interface StatYear { year: string; pe: number | null; pb: number | null; evEbitda: number | null; dy: number | null; margin: number | null; mcap: number | null }

export function statHistoryOf(d: any, n = 5): StatYear[] | null {
  const rows: any[] = (d?.records ?? [])[0]?.data;
  if (!Array.isArray(rows) || !rows.length) return null;
  const pos = (x: any) => (typeof x === "number" && x > 0 ? x : null);
  const out = rows.filter((r) => r?.endDate).sort((a, b) => (a.endDate < b.endDate ? 1 : -1)).slice(0, n)
    .map((r) => ({ year: String(r.endDate).slice(0, 4), pe: pos(r.trailingPE), pb: pos(r.priceToBook), evEbitda: pos(r.enterpriseToEbitda),
                   dy: r.dividendYield ?? r.yield ?? null, margin: r.profitMargins ?? null, mcap: r.marketCap ?? null }));
  return out.some((r) => r.pe != null || r.pb != null || r.evEbitda != null) ? out : null;
}
export const statHistory = (sec: string) =>
  soft(shared(`/api/company/v2/statistics?${qs({ symbols: sec, mode: "history", period: "annual" })}`).then((d) => statHistoryOf(d)));
