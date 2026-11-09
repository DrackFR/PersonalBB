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

/** The note every FactSet view carries. */
export const fsNotice = () => t("FactSet · só exibição: não é gravado, exportado nem enviado à IA",
                                "FactSet · display only: not stored, exported or sent to AI");
