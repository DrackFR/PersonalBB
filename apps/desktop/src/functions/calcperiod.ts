// CALC's own period chips/tail (not charts.PERIODS, which has no 10Y and is shared by CHART/SERIES).
export const CALC_PERIODS = ["1Y", "2Y", "5Y", "10Y", "MAX"];

/** Split CALC tails into the expression words and the trailing period (default 10Y). */
export function splitCalcTails(tails: string[]): { expr: string; period: string } {
  const last = tails[tails.length - 1];
  const has = last !== undefined && CALC_PERIODS.includes(last.toUpperCase());
  return { expr: (has ? tails.slice(0, -1) : tails).join(" "), period: has ? last.toUpperCase() : "10Y" };
}
