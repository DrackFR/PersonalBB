// Pure part of AGEX / IHC: a company's revenue share for one commodity.
export interface ShareLine { label: string; value: number | null; share: number | null; commodities: string[] }
export interface ShareResult {
  ticker: string; source: string; basis: string; fiscal_year: number | null; currency: string | null; url: string | null;
  lines: ShareLine[]; by_commodity: Record<string, number>; covered: number | null; shared: string[];
}

/** The share of revenue tied to a commodity; null when the company was not read or no line names it. */
export function shareOf(r: ShareResult | undefined, commodity: string): { share: number | null; shared: boolean } {
  const share = r?.by_commodity?.[commodity];
  return share === undefined ? { share: null, shared: false } : { share, shared: r!.shared.includes(commodity) };
}

/** The revenue lines, largest share first, lines without a share last. */
export function shareRows(r: ShareResult): ShareLine[] {
  return [...r.lines].sort((a, b) => (b.share ?? -1) - (a.share ?? -1));
}
