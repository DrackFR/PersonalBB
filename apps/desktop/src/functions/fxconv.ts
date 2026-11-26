// Loads the PTAX series FIN and MODL convert with (worker: GET /api/series/PTAX:<CCY>). Rules in fxconv-core.ts.
import { api, qs } from "../api";
import type { Rates } from "./fxconv-core";

export interface RateSet { rates: Rates; source: string; ingested: string | null; stale: boolean; errors: string[] }

/** The series of the currencies that are not BRL, back to `since` (ISO day). A currency that fails is named in errors. */
export async function loadRates(ccys: string[], since: string, signal?: AbortSignal): Promise<RateSet> {
  const years = Math.min(40, Math.max(1, new Date().getFullYear() - Number(since.slice(0, 4)) + 1));
  const want = [...new Set(ccys)].filter((c) => c !== "BRL");
  const out: RateSet = { rates: {}, source: "BCB PTAX", ingested: null, stale: false, errors: [] };
  await Promise.all(want.map(async (c) => {
    try {
      const s: any = await api(`/api/series/PTAX:${c}?${qs({ years })}`, { signal });
      out.rates[c] = s.obs ?? [];
      out.ingested = s.ingested_at ?? out.ingested;
      out.stale ||= !!s.stale;
      if (s.error) out.errors.push(`${c}: ${s.error}`);
    } catch (e) {
      if ((e as any)?.name === "AbortError") throw e;
      out.errors.push(`${c}: ${(e as Error).message}`);
    }
  }));
  return out;
}
