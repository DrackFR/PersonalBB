// FactSet helpers shared by FH, COMP, EST and DCF. FactSet data is licensed to the user for viewing only: it comes from
// /api/factset/* (memory-only on the worker, no-store, never callable by ASK) and is kept out of panel exports, SNAP
// and saved state — callers merge it into what they draw, never into what they export or save.
import { api, qs } from "../api";
import { t } from "../format";

export interface FsPeriod { label: string; fy: number | null; month: number | null; kind: "actual" | "estimate" }
export interface FsRow { key: string; label: string; unit: "money" | "money_unit" | "pct" | "per_share" | "x" | "days"; values: (number | null)[] }
export interface FsHighlights {
  ticker: string; fs_id: string; fsym_id: string | null; entity_type: string | null; industry: string | null;
  no_coverage: boolean; message: string | null; currency: string | null; periodicity: string | null;
  notes: string[]; sources: string[]; periods: FsPeriod[]; rows: FsRow[]; fetched_at: string; source: string;
}
export interface FsFy { label: string; fy: number; revenue: number | null; ebitda: number | null; ebit: number | null;
  net_income: number | null; eps_diluted: number | null; dividend_per_share: number | null }
export interface FsForward { ticker: string; fs_id?: string; currency?: string | null; fy1?: FsFy; fy2?: FsFy; error?: string }

let status: Promise<boolean> | null = null;

/** Whether a FactSet key is saved (asked once per page load; SOURCES changes take effect after a reload). */
export function fsConfigured(): Promise<boolean> {
  status ??= api<{ configured: boolean }>("/api/factset/status").then((r) => !!r.configured, () => false);
  return status;
}

/** FactSet accepts B3 stocks and US stocks (.US). */
export const fsSupported = (sec: string | undefined | null) => !!sec && (/^[A-Z]{4}\d{1,2}[A-Z]?$/.test(sec) || /^[A-Z0-9.]{1,10}\.US$/.test(sec));

export const fsHighlights = (sec: string, actual: number, estimate: number, signal?: AbortSignal) =>
  api<FsHighlights>(`/api/factset/fh/${encodeURIComponent(sec)}?${qs({ actual, estimate })}`, { signal });

export const fsConsensus = (sec: string, signal?: AbortSignal) =>
  api<{ currency: string | null; items: { metric: string; period: string; fiscal_end: string; kind: string; value: number }[];
        no_coverage: boolean; message: string | null; fetched_at: string }>(`/api/factset/consensus/${encodeURIComponent(sec)}`, { signal });

export const fsForward = (tickers: string[], signal?: AbortSignal) =>
  api<{ items: FsForward[]; fetched_at: string }>(`/api/factset/forward?${qs({ tickers: tickers.join(",") })}`, { signal, timeoutMs: 60_000 });

// ---- forward fields for other screens (W columns, DES box): FY1/FY2 consensus against the screen's own price

/** W/DES fields: key, pt, en, kind (W's extraCol kinds). */
export const FS_FIELDS: [key: string, pt: string, en: string, kind: "multiple" | "pct" | "price" | "money"][] = [
  ["fs_pe1", "P/L FY1ᶠ", "P/E FY1ᶠ", "multiple"],
  ["fs_pe2", "P/L FY2ᶠ", "P/E FY2ᶠ", "multiple"],
  ["fs_eps1", "LPA FY1ᶠ", "EPS FY1ᶠ", "price"],
  ["fs_eps2", "LPA FY2ᶠ", "EPS FY2ᶠ", "price"],
  ["fs_eps_g", "Cresc. LPA FY2/FY1ᶠ", "EPS growth FY2/FY1ᶠ", "pct"],
  ["fs_dy1", "DY FY1ᶠ", "DY FY1ᶠ", "pct"],
  ["fs_dps1", "DPA FY1ᶠ", "DPS FY1ᶠ", "price"],
  ["fs_rev1", "Receita FY1ᶠ", "Revenue FY1ᶠ", "money"],
  ["fs_ebitda1", "EBITDA FY1ᶠ", "EBITDA FY1ᶠ", "money"],
  ["fs_ni1", "Lucro FY1ᶠ", "Net income FY1ᶠ", "money"],
];
export const isFsField = (k: string) => k.startsWith("fs_");

/** The currency a quote of this security is in (B3 = BRL, .US = USD), to refuse a mismatched FactSet currency. */
const quoteCurrency = (sec: string) => (/\.US$/.test(sec) ? "USD" : /^[A-Z]{4}\d{1,2}[A-Z]?$/.test(sec) ? "BRL" : null);

/** Field values for one security at `price` (null when FactSet has no number or the currencies differ). */
export function fsValues(sec: string, f: FsForward | undefined, price: number | null | undefined): Record<string, number | null> {
  const out: Record<string, number | null> = {};
  for (const [k] of FS_FIELDS) out[k] = null;
  if (!f || f.error || (f.currency && f.currency !== quoteCurrency(sec))) return out;
  const p = price != null && price > 0 ? price : null;
  const e1 = f.fy1?.eps_diluted ?? null, e2 = f.fy2?.eps_diluted ?? null;
  out.fs_eps1 = e1;
  out.fs_eps2 = e2;
  out.fs_pe1 = p && e1 && e1 > 0 ? p / e1 : null;
  out.fs_pe2 = p && e2 && e2 > 0 ? p / e2 : null;
  out.fs_eps_g = e1 && e1 > 0 && e2 != null ? e2 / e1 - 1 : null;
  out.fs_dps1 = f.fy1?.dividend_per_share ?? null;
  out.fs_dy1 = p && out.fs_dps1 != null ? out.fs_dps1 / p : null;
  out.fs_rev1 = f.fy1?.revenue ?? null;
  out.fs_ebitda1 = f.fy1?.ebitda ?? null;
  out.fs_ni1 = f.fy1?.net_income ?? null;
  return out;
}

// FY1/FY2 by ticker for screens that refresh every few seconds (W): kept in this page's memory for 10 minutes so a
// refresh does not ask the worker again. Never written to storage.
const fwdMemo = new Map<string, { at: number; f: FsForward }>();
const FWD_TTL = 10 * 60_000;
export async function fsForwardMemo(tickers: string[], signal?: AbortSignal): Promise<Map<string, FsForward>> {
  const now = Date.now();
  const need = tickers.filter((x) => fsSupported(x) && !((fwdMemo.get(x)?.at ?? 0) > now - FWD_TTL));
  for (let i = 0; i < need.length; i += 60) {
    const r = await fsForward(need.slice(i, i + 60), signal);
    for (const f of r.items) fwdMemo.set(f.ticker, { at: now, f });
  }
  return new Map(tickers.filter((x) => fwdMemo.has(x)).map((x) => [x, fwdMemo.get(x)!.f]));
}

/** The note every FactSet view carries. */
export const fsNotice = () => t("FactSet · só exibição: não é gravado, exportado nem enviado à IA",
                                "FactSet · display only: not stored, exported or sent to AI");
