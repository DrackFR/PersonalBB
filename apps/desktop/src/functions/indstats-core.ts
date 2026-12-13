// Pure part of IFS AIR / AUTO / RETAIL (indstats.ts).
export type IndustryPage = "air" | "auto" | "retail";

export const INDUSTRY_TAILS: Readonly<Record<string, IndustryPage>> = { AIR: "air", AUTO: "auto", RETAIL: "retail" };

/** The statistics page an IFS command asks for, or null (then IFS reads its word as a ticker). */
export function industryOfTails(tails: string[]): IndustryPage | null {
  return INDUSTRY_TAILS[(tails[0] ?? "").toUpperCase()] ?? null;
}

/** A change for display: levels as percent ("+3.2%"), shares as points ("+1.4 p.p."); missing is "—". */
export function changeText(v: number | null | undefined, share: boolean, comma: boolean): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  const x = v * 100;
  const text = `${x > 0 ? "+" : ""}${x.toFixed(1)}${share ? " p.p." : "%"}`;
  return comma ? text.replace(".", ",").replace("p,p,", "p.p.") : text;
}

/** How many decimals a level needs. */
export function decimals(v: number): number {
  const a = Math.abs(v);
  return a >= 1000 ? 0 : a >= 100 ? 1 : 2;
}
