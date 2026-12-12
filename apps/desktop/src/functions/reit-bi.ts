// Bloomberg Intelligence REIT industry codes -> the REIT panels (reitbr.ts). No imports: command.ts can use it.
// The "N" codes are North America panels (US REITs, reitus). REALA is Real Estate Asia Pacific: there is no source
// for it here, so it is left to BI.

const PAGES: Readonly<Record<string, string>> = {
  REITN: "REITUS",
  RETRN: "REITUS UNIVERSO RET",
  OFCRN: "REITUS UNIVERSO OFF",
  APTRN: "REITUS UNIVERSO RES",
  HLCRN: "REITUS UNIVERSO HLT",
  HLCR: "REITUS UNIVERSO HLT", // Bloomberg writes the industry-data page "BI HLCR INDD"
};

/** The words after "BI" ("RETRN", "OFCRN INDD") -> the command that opens them, or undefined (BI handles them). */
export function biReitCommand(words: string): string | undefined {
  const [code, page, ...rest] = words.trim().toUpperCase().split(/\s+/);
  if (rest.length || (page && page !== "INDD")) return undefined;
  return Object.prototype.hasOwnProperty.call(PAGES, code) ? PAGES[code] : undefined;
}
