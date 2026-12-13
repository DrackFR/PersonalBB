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

/** The token after `key` in the tails (case-insensitive key), e.g. tailValue(["HIST", "N", "60"], "N") = "60". */
export function tailValue(tails: string[], key: string): string | undefined {
  const i = tails.findIndex((x) => x.toUpperCase() === key.toUpperCase());
  return i >= 0 ? tails[i + 1] : undefined;
}

/** A swap trade typed in the tails, as the query of /api/dlib/price: product id (one of `products`), tenor (5Y, 18M…),
 *  PAY / RECEIVE, and K <rate %>, N <notional>, START / END <ISO date>, FREQ <months>, DC <day count>, LAG <days>,
 *  BDC <MF|F|P|U>. Unset keys are left out (the worker then uses the product's standard terms). */
export function tradeQuery(tails: string[], products: readonly string[]): Record<string, string> {
  const up = tails.map((x) => x.toUpperCase());
  const q: Record<string, string> = {};
  const product = up.find((x) => products.includes(x));
  if (product) q.product = product;
  const keyed = new Set<number>();
  const keys: [string, string][] = [["K", "rate"], ["N", "notional"], ["START", "start"], ["END", "end"], ["FREQ", "fixed_months"],
    ["DC", "fixed_dc"], ["LAG", "lag"], ["BDC", "bdc"]];
  for (const [k, name] of keys) {
    const i = up.indexOf(k);
    if (i >= 0 && i + 1 < tails.length) {
      q[name] = name === "fixed_dc" || name === "bdc" ? up[i + 1] : tails[i + 1];
      keyed.add(i + 1);
    }
  }
  const tenor = up.find((x, i) => !keyed.has(i) && /^\d+[DWMY]$/.test(x));
  if (tenor) q.tenor = tenor;
  if (up.includes("RECEIVE") || up.includes("REC")) q.side = "receive";
  else if (up.includes("PAY")) q.side = "pay";
  return q;
}
