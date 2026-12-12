// Pure helpers of the free rates functions (no DOM, no imports), shared by ratesxkit.ts and covered by
// tests/ratesx-core.test.ts.

/** 0..1 position of x in [lo, hi] (0.5 when the range is empty), for heat colours. */
export function heatLevel(x: number, lo: number, hi: number): number {
  if (!(hi > lo)) return 0.5;
  return Math.max(0, Math.min(1, (x - lo) / (hi - lo)));
}

/** Min and max of the finite numbers of a matrix; null when there is none. */
export function range(values: (number | null | undefined)[][]): [number, number] | null {
  let lo = Infinity, hi = -Infinity;
  for (const row of values) for (const x of row) if (x != null && Number.isFinite(x)) { lo = Math.min(lo, x); hi = Math.max(hi, x); }
  return lo <= hi ? [lo, hi] : null;
}

/** "3M", "1Y", "2.5Y" from years. */
export function tenorLabel(years: number): string {
  if (years < 1) return `${Math.round(years * 12)}M`;
  return Number.isInteger(years) ? `${years}Y` : `${Math.round(years * 10) / 10}Y`;
}

/** Calendar-day tenor of the B3 swap file as a label (30 → 1M, 360 → 1Y, 3600 → 10Y). */
export function dcLabel(dc: number): string {
  if (dc < 360) return `${Math.round(dc / 30)}M`;
  return `${Math.round(dc / 360)}Y`;
}

/** First tail token that is one of `allowed` (case-insensitive), else the default. */
export function pick<T extends string>(tails: string[], allowed: readonly T[], dflt: T): T {
  for (const x of tails) {
    const u = x.toUpperCase();
    if ((allowed as readonly string[]).includes(u)) return u as T;
  }
  return dflt;
}
