// Pure logic of the FX fixing screens (fxfix.ts): command tails and the decimals of a rate.

export type FixTab = "MATRIX" | "PAIR" | "INDEX" | "FIXI" | "BFIX" | "NDF";
export type Quote = "USD" | "BRL" | "EM";
export const BASKETS = ["BBG", "BROAD", "G6", "EQUAL"] as const;
export type Basket = (typeof BASKETS)[number];

export interface FixTails {
  tab: FixTab;
  pair: string | null;
  quote: Quote;
  basket: Basket | null;
  years: number;
  days: number;
  date: string | null;
  at: string | null;
}

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v));

/** Tails of FXFIX / BFIX / FIXI / BDXY. `forced` is the tab a mnemonic opens on; FXFIX itself passes null. */
export function parseFix(tails: string[], forced: FixTab | null = null): FixTails {
  const up = tails.map((x) => x.toUpperCase().replace("/", ""));
  const basket = BASKETS.find((b) => up.includes(b)) ?? null;
  const year = up.map((x) => /^(\d{1,2})Y$/.exec(x)).find(Boolean);
  const days = up.map((x) => /^(\d{1,3})D$/.exec(x)).find(Boolean);
  const date = up.find((x) => /^\d{4}-\d{2}-\d{2}$/.test(x)) ?? null;
  const at = up.map((x) => /^([01]\d|2[0-3]):?([0-5]\d)$/.exec(x)).find(Boolean);
  const word = (w: string) => up.includes(w);
  const pair = up.find((x) => /^[A-Z]{6}$/.test(x) && !["MATRIZ", "MATRIX"].includes(x)) ?? null;
  const quote: Quote = word("BRL") ? "BRL" : word("EM") ? "EM" : "USD";
  let tab: FixTab;
  if (word("NDF")) tab = "NDF";
  else if (forced === "BFIX" || word("BFIX") || word("INTRADAY")) tab = "BFIX";
  else if (forced === "FIXI" || word("FIXI")) tab = "FIXI";
  else if (forced === "INDEX" || word("INDEX") || word("INDICE") || word("ÍNDICE") || basket) tab = "INDEX";
  else tab = pair ? "PAIR" : "MATRIX";
  return {
    tab, pair, quote, basket, date, at: at ? `${at[1]}${at[2]}` : null,
    years: year ? clamp(Number(year[1]), 1, 20) : 5, days: days ? clamp(Number(days[1]), 7, 365) : 90,
  };
}

/** Decimals a rate is quoted with: more for small numbers (JPYBRL 0.0356). */
export const rateDigits = (v: number) => (Math.abs(v) >= 100 ? 2 : Math.abs(v) >= 10 ? 3 : Math.abs(v) >= 0.1 ? 4 : 6);

/** Pip size of a pair's forward points: a hundredth for yen-like levels, a ten-thousandth for the rest. */
export const pipOf = (spot: number) => (Math.abs(spot) >= 20 ? 0.01 : 0.0001);
