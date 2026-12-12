// REITP / REITBR / REITUS without the DOM (tests/reit-ui.test.ts): the shared metric contract of fiireit.py and
// reitus.py, formatting, percentile and sort, the series and gap shaping of the charts, the pending loop and the tails.
import { big, num, pct, t } from "../format";

export type Market = "br" | "us";
export type Pair = [pt: string, en: string];
export type Kind = "money" | "price" | "multiple" | "pct" | "count" | "area" | "rent" | "text";
export interface Method { source: string; approx: boolean; note: string | null }
export type Row = Record<string, any> & { symbol: string; cls: string };

export interface Metric { key: string; kind: Kind; pt: string; en: string; us?: Pair; help?: Pair }
const m = (key: string, kind: Kind, pt: string, en: string, us?: Pair, help?: Pair): Metric => ({ key, kind, pt, en, us, help });

export const METRICS: Record<string, Metric> = Object.fromEntries([
  m("price", "price", "Cotação", "Price"),
  m("mcap", "money", "Valor de mercado", "Market cap"),
  m("nav_ps", "price", "VP/cota", "NAV/unit", ["VPA contábil", "Book value/share"]),
  m("p_nav", "multiple", "P/VP", "P/NAV", ["P/VPA (custo)", "P/B (at cost)"],
    ["FII: patrimônio da CVM com imóveis a valor justo; REIT dos EUA: patrimônio contábil a custo.",
     "FII: CVM equity with buildings at fair value; US REIT: book equity at cost."]),
  m("dy_12m", "pct", "DY 12m", "12m yield"),
  m("dist_ps_ttm", "price", "Rendimento/cota 12m", "Distribution/unit 12m", ["Dividendos/ação 12m", "Dividends/share 12m"]),
  m("ffo_ps_ttm", "price", "FFO/cota 12m", "FFO/unit 12m", ["FFO/ação 12m", "FFO/share 12m"]),
  m("affo_ps_ttm", "price", "AFFO/cota 12m", "AFFO/unit 12m", ["AFFO/ação 12m", "AFFO/share 12m"]),
  m("p_ffo", "multiple", "P/FFO", "P/FFO"),
  m("ffo_yield", "pct", "FFO yield", "FFO yield"),
  m("payout", "pct", "Payout (FFO)", "Payout (FFO)"),
  m("ev", "money", "EV", "EV"),
  m("debt", "money", "Dívida", "Debt"),
  m("assets", "money", "Ativo total", "Total assets"),
  m("ltv", "pct", "LTV", "LTV"),
  m("noi_ttm", "money", "NOI 12m", "NOI 12m"),
  m("cap_rate", "pct", "Cap rate", "Cap rate"),
  m("vacancy_phys", "pct", "Vacância física", "Physical vacancy"),
  m("vacancy_fin", "pct", "Vacância financeira", "Financial vacancy"),
  m("delinquency", "pct", "Inadimplência", "Delinquency"),
  m("area_m2", "area", "Área (m²)", "Area (m²)"),
  m("rent_m2", "rent", "Aluguel/m²/mês", "Rent/m²/month"),
  m("top_asset_share", "pct", "Maior ativo (% receita)", "Top asset (% revenue)"),
  m("n_assets", "count", "Nº de ativos", "No. of assets"),
  m("investors", "count", "Cotistas", "Unitholders"),
  m("cri_share", "pct", "CRI / ativo", "CRI / assets"),
  m("idx_mix", "text", "Indexadores dos CRIs", "CRI indexers"),
  m("avg_spread", "pct", "Spread médio dos CRIs", "Average CRI spread"),
  m("cri_ltv", "pct", "LTV dos CRIs", "CRI LTV"),
  m("cri_duration", "multiple", "Duration dos CRIs (anos)", "CRI duration (years)"),
].map((x) => [x.key, x]));

export const VALUATION = ["price", "mcap", "p_nav", "nav_ps", "dy_12m", "p_ffo", "ffo_yield", "payout", "ffo_ps_ttm", "affo_ps_ttm",
  "dist_ps_ttm", "ev", "debt", "ltv", "noi_ttm", "cap_rate"];
export const OPERATIONS = ["vacancy_phys", "delinquency", "area_m2", "rent_m2", "top_asset_share", "n_assets", "investors"];
export const MORTGAGE = ["cri_share", "idx_mix", "avg_spread", "cri_ltv", "cri_duration"];
export const PEER_KEYS = ["mcap", "p_nav", "dy_12m", "p_ffo", "cap_rate", "ltv", "vacancy_phys"];
/** The medians of the sector routes (reitus MEDIAN_KEYS / fiireit AGG_KEYS). */
export const MEDIAN_KEYS = ["p_nav", "dy_12m", "p_ffo", "ffo_yield", "cap_rate", "vacancy_phys", "ltv"];
export const GAP_KEYS = ["p_nav", "dy_12m", "p_ffo", "cap_rate", "ltv"];

export const metricLabel = (key: string, market: Market = "br") => {
  const x = METRICS[key];
  if (!x) return key;
  return market === "us" && x.us ? t(...x.us) : t(x.pt, x.en);
};
export const metricHelp = (key: string) => (METRICS[key]?.help ? t(...METRICS[key].help!) : null);

export const currencySym = (market: Market) => (market === "us" ? "US$" : "R$");

const times = (x: number) => `${num(x, 2)}x`;
/** A contract value as shown; null (missing) stays null so tables and tiles can leave it blank. Never 0 for missing. */
export function formatMetric(key: string, x: unknown, market: Market = "br"): string | null {
  if (x === null || x === undefined || x === "") return null;
  const kind = METRICS[key]?.kind ?? "text";
  if (kind === "text" || typeof x !== "number") return String(x);
  if (!Number.isFinite(x)) return null;
  switch (kind) {
    case "money": return `${currencySym(market)} ${big(x)}`;
    case "price": return `${currencySym(market)} ${num(x, Math.abs(x) < 10 ? 4 : 2)}`;
    case "rent": return `${currencySym(market)} ${num(x, 2)}`;
    case "multiple": return times(x);
    case "pct": return pct(x, 2);
    case "count": return num(x, 0);
    case "area": return num(x, 0);
    default: return String(x);
  }
}

/** A computed or approximate value is italic (method[key].approx), and its tooltip says where it came from. */
export const isApprox = (method: Record<string, Method> | undefined, key: string) => !!method?.[key]?.approx;
export function methodTip(method: Record<string, Method> | undefined, key: string): string | undefined {
  const x = method?.[key];
  const help = metricHelp(key);
  const parts = [x?.approx ? t("Calculado / aproximado", "Computed / approximate") : null, x?.source, x?.note, help];
  const out = parts.filter(Boolean).join(" · ");
  return out || undefined;
}

// ------------------------------------------------------------------ statistics

export const finite = (xs: unknown[]): number[] => xs.filter((x): x is number => typeof x === "number" && Number.isFinite(x));

export function median(xs: unknown[]): number | null {
  const s = finite(xs).sort((a, b) => a - b);
  if (!s.length) return null;
  const h = s.length >> 1;
  return s.length % 2 ? s[h] : (s[h - 1] + s[h]) / 2;
}

/** Share (0–100) of the values at or below `value`; null without the value or with fewer than two values to rank in. */
export function percentileOf(value: unknown, values: unknown[]): number | null {
  const v = finite([value])[0];
  const s = finite(values);
  if (v === undefined || s.length < 2) return null;
  return (100 * s.filter((x) => x <= v).length) / s.length;
}

/** Each metric's percentile of the security within its class (itself included, counted once). */
export function percentiles(row: Row, others: Row[], keys: string[]): Record<string, number | null> {
  const rest = others.filter((r) => r.symbol !== row.symbol);
  return Object.fromEntries(keys.map((k) => [k, percentileOf(row[k], [row, ...rest].map((r) => r[k]))]));
}

export const medians = (rows: Row[], keys: string[] = MEDIAN_KEYS): Record<string, number | null> =>
  Object.fromEntries(keys.map((k) => [k, median(rows.map((r) => r[k]))]));

/** Sort by a key; "-key" is descending; rows without the value go last in both directions, ties by symbol. */
export function sortRows<T extends Row>(rows: T[], sort: string): T[] {
  const desc = sort.startsWith("-"), key = sort.replace(/^-/, "");
  const have = rows.filter((r) => r[key] !== null && r[key] !== undefined);
  const cmp = (a: T, b: T) => {
    const x = a[key], y = b[key];
    const d = typeof x === "string" ? x.localeCompare(String(y)) : (x as number) - (y as number);
    return (desc ? -d : d) || a.symbol.localeCompare(b.symbol);
  };
  return [...have.sort(cmp), ...rows.filter((r) => r[key] === null || r[key] === undefined)];
}

/** The peers table: the security first (marked), then the others, largest market value first. */
export function peerRows<T extends Row>(row: T, others: T[], limit = 15): (T & { role?: string })[] {
  return [{ ...row, role: "target" }, ...sortRows(others.filter((r) => r.symbol !== row.symbol), "-mcap").slice(0, limit)];
}

// ------------------------------------------------------------------ symbols

export const isFiiSymbol = (s: string) => /^[A-Z]{4}1[1-5][A-Z]?$/.test(s);
const isB3 = (s: string) => /^[A-Z0-9]{4}\d{1,2}[A-Z]?$/.test(s);
/** Which profile a security has: a FII (XXXX11…15), a US REIT (PLD, PLD.US) or neither (a B3 stock, crypto, index). */
export function marketOf(sec: string | undefined): { market: Market; symbol: string } | null {
  const s = (sec ?? "").toUpperCase();
  if (isFiiSymbol(s)) return { market: "br", symbol: s };
  if (isB3(s)) return null;
  const us = s.replace(/\.US$/, "");
  return /^[A-Z][A-Z.-]{0,9}$/.test(us) && !/\.(CRYPTO|CR|IDX|CMD|FX|PERP|YF|CIX)$/.test(us) ? { market: "us", symbol: us } : null;
}

// ------------------------------------------------------------------ charts' data

export interface FfoBar { label: string; ffo: number | null; dist: number | null; affo: number | null; payout: number | null }
/** The quarterly FFO history of fiireit (`ffo_history`, oldest first) as chart and table rows. */
export function ffoBars(history: any[] | null | undefined): FfoBar[] {
  return (history ?? []).map((q) => ({ label: quarterLabel(q.quarter ?? q.period_end), ffo: q.ffo_ps ?? null,
    dist: q.dist_ps ?? null, affo: q.affo_ps ?? null, payout: q.payout ?? null }));
}

/** "2026Q3" / "2026-Q3" -> "3T26"; anything else as is. */
export function quarterLabel(q: string | null | undefined): string {
  const m = /^(\d{4})-?Q([1-4])$/.exec(q ?? "");
  return m ? t(`${m[2]}T${m[1].slice(2)}`, `${m[2]}Q${m[1].slice(2)}`) : q ?? "—";
}

export const monthLabel = (d: string) => `${d.slice(5, 7)}/${d.slice(2, 4)}`;

export interface Line { name: string; values: (number | null)[] }
/** fiireit spread history of one group as three aligned lines (percent points: fraction × 100 is left to the chart). */
export function spreadSeries(hist: any[] | null | undefined): { dates: string[]; lines: Line[] } {
  const pts = [...(hist ?? [])].sort((a, b) => String(a.date).localeCompare(String(b.date)));
  return {
    dates: pts.map((p) => p.date),
    lines: [
      { name: t("DY 12m (mediana)", "12m yield (median)"), values: pts.map((p) => p.dy_12m ?? null) },
      { name: "NTN-B", values: pts.map((p) => p.ntnb ?? null) },
      { name: t("Spread", "Spread"), values: pts.map((p) => p.spread ?? null) },
    ],
  };
}

export const hasLine = (lines: Line[]) => lines.some((l) => finite(l.values).length > 1);

/** Which classes have a history with at least two points, "ALL" first then by name of the group list. */
export function historyGroups(history: Record<string, any[]> | null | undefined, order: string[]): string[] {
  const have = Object.keys(history ?? {}).filter((g) => (history![g] ?? []).length > 1);
  const rank = (g: string) => (g === "ALL" ? -1 : order.indexOf(g) < 0 ? order.length : order.indexOf(g));
  return have.sort((a, b) => rank(a) - rank(b));
}

export interface GapBar { cls: string; label: string; gap: number | null; br: number | null; us: number | null }
/** reitus compare rows -> one bar per class for a metric (Brazil − US); a side without the median gives no gap. */
export function gapBars(rows: any[] | null | undefined, key: string): GapBar[] {
  return (rows ?? []).map((r) => {
    const br = r.br?.[key] ?? null, us = r.us?.[key] ?? null;
    return { cls: r.cls, label: r.cls === "ALL" ? t("Todos", "All") : r.cls, gap: r.gap?.[key] ?? (br != null && us != null ? br - us : null), br, us };
  });
}

/** Gap units: multiples in "x", rates in percentage points. */
export function formatGap(key: string, x: number | null | undefined): string | null {
  if (x === null || x === undefined) return null;
  const sign = x > 0 ? "+" : "";
  return METRICS[key]?.kind === "pct" ? `${sign}${num(x * 100, 2)} pp` : `${sign}${num(x, 2)}x`;
}

// ------------------------------------------------------------------ the SEC pending loop

export const MAX_ROUNDS = 40;
/** Whether to ask /api/reitus/universe again: something is still pending and the last answer made progress. */
export function shouldContinue(pending: number, previous: number | null, rounds: number): boolean {
  if (!(pending > 0) || rounds >= MAX_ROUNDS) return false;
  return previous === null || pending < previous;
}

export const pendingText = (computed: number, pending: number, failed = 0) =>
  t(`SEC: ${computed} calculado(s), ${pending} pendente(s)${failed ? `, ${failed} com falha` : ""}`,
    `SEC: ${computed} computed, ${pending} pending${failed ? `, ${failed} failed` : ""}`);

// ------------------------------------------------------------------ tails of REITBR / REITUS

export const CLASS_CODES = ["IND", "OFF", "RET", "RES", "HOT", "HLT", "EDU", "AGR", "DC", "STO", "TWR", "TIM", "BNK", "MTG", "DEV", "DIV", "FOF", "OTH"];
export type Tab = "CLASSES" | "UNIVERSO" | "SPREAD" | "BRUS" | "HIST";
export const TABS: [Tab, string, string][] = [["CLASSES", "Classes", "Classes"], ["UNIVERSO", "Universo", "Universe"], ["SPREAD", "Spread NTN-B", "NTN-B spread"],
  ["BRUS", "BR × EUA", "BR × US"], ["HIST", "Histórico", "History"]];
export const US_TABS: Tab[] = ["CLASSES", "UNIVERSO", "BRUS"];
const TAB_ALIAS: Record<string, Tab> = { CLASSES: "CLASSES", CLASSE: "CLASSES", UNIVERSO: "UNIVERSO", UNIVERSE: "UNIVERSO", SPREAD: "SPREAD",
  BRUS: "BRUS", COMPARE: "BRUS", HIST: "HIST" };

export interface Where { tab: Tab; cls: string[]; expr: string }
/** "UNIVERSO RET p_nav < 0.9" -> tab, classes and the expression (lower case, as SCREEN). A class or an expression
 *  alone opens the universe. */
export function parseWhere(tails: string[], market: Market): Where {
  const up = tails.map((x) => x.toUpperCase());
  const tabs = up.filter((x) => TAB_ALIAS[x]).map((x) => TAB_ALIAS[x]);
  const cls = up.filter((x) => CLASS_CODES.includes(x));
  const expr = tails.filter((x) => !TAB_ALIAS[x.toUpperCase()] && !CLASS_CODES.includes(x.toUpperCase())).join(" ").toLowerCase();
  let tab: Tab = tabs[0] ?? (cls.length || expr ? "UNIVERSO" : "CLASSES");
  if (market === "us" && !US_TABS.includes(tab)) tab = "CLASSES";
  return { tab, cls: [...new Set(cls)], expr };
}

export function toTails(w: Partial<Where>): string[] {
  const out: string[] = [w.tab ?? "CLASSES", ...(w.cls ?? [])];
  if (w.expr?.trim()) out.push(...w.expr.trim().split(/\s+/));
  return out;
}

// ------------------------------------------------------------------ AI facts (fiidocs)

/** Why the report cannot be read now ("" = it can), from the /api/fiidocs view: the states dockpi shows. */
export function readBlock(d: { ai?: { state: string; reason?: string }; documents?: unknown[]; fixture?: boolean } | null,
                          busy: boolean, off = ""): string {
  if (!d) return t("sem dados", "no data");
  if (d.fixture) return t("modo fixtures", "fixtures mode");
  if (off) return off;
  if (d.ai?.state === "disabled") return d.ai.reason ?? t("IA desligada", "AI off");
  if (busy || d.ai?.state === "running") return t("há uma leitura em andamento", "a reading is running");
  if (!d.documents?.length) return t("nenhum relatório para ler", "no report to read");
  return "";
}
