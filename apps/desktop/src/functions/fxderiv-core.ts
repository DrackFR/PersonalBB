// Pure logic of XCCY / FXFA / EFP / XNDF (fxderiv.ts): tails and the covered-interest arithmetic of the calculator.

export interface Legs {
  spot: number;       // quote currency per unit of base
  forward: number;    // outright for the same date
  rBase: number;      // % a year of the base currency
  rQuote: number;     // % a year of the quote currency
  days: number;
  baseDays?: number;  // day-count basis (360 or 365)
  quoteDays?: number;
}

/** The forward that leaves no covered arbitrage (money-market convention). */
export function parityForward(x: Omit<Legs, "forward">): number {
  const tb = x.days / (x.baseDays ?? 360), tq = x.days / (x.quoteDays ?? 360);
  return x.spot * (1 + (x.rQuote / 100) * tq) / (1 + (x.rBase / 100) * tb);
}

/** Rate of the base currency that the forward implies, given the quote rate. */
export function impliedBaseRate(x: Legs): number {
  const tb = x.days / (x.baseDays ?? 360), tq = x.days / (x.quoteDays ?? 360);
  return 100 * ((x.spot / x.forward) * (1 + (x.rQuote / 100) * tq) - 1) / tb;
}

export interface Arbitrage {
  parity: number;
  /** "lend-base": borrow quote, buy base at spot, lend it, sell it forward; "lend-quote": the mirror trade. */
  trade: "lend-base" | "lend-quote" | "none";
  profit: number;      // quote currency at maturity, on the notional in base
  bp: number;          // the same, a year, over the spot value of the notional
  impliedBase: number;
}

/** Profit of the covered trade on `notional` units of base, ignoring bid/ask and credit. */
export function arbitrage(x: Legs, notional: number): Arbitrage {
  const tb = x.days / (x.baseDays ?? 360), tq = x.days / (x.quoteDays ?? 360);
  const lendBase = x.forward * notional * (1 + (x.rBase / 100) * tb) - x.spot * notional * (1 + (x.rQuote / 100) * tq);
  const profit = Math.abs(lendBase);
  return {
    parity: parityForward(x),
    trade: profit / (x.spot * notional) < 1e-7 ? "none" : lendBase > 0 ? "lend-base" : "lend-quote",
    profit,
    bp: (profit / (x.spot * notional) / tq) * 1e4,
    impliedBase: impliedBaseRate(x),
  };
}

export type DerivTab = "XCCY" | "FXFA" | "EFP" | "XNDF";

export interface DerivTails { pair: string | null; ccy: string | null; source: string; family: string; date: string | null }

/** Tails: a pair (USDBRL), a currency (BRL), a forward source, a rate family and a date, in any order. */
export function parseDeriv(tails: string[]): DerivTails {
  const up = tails.map((x) => x.toUpperCase().replace("/", ""));
  const sources = ["CME", "SDR", "B3"], families = ["OIS", "GOV", "MM"];
  const pair = up.find((x) => /^[A-Z]{6}$/.test(x)) ?? null;
  const ccy = up.find((x) => /^[A-Z]{3}$/.test(x) && !sources.includes(x) && !families.includes(x)) ?? null;
  return {
    pair,
    ccy: ccy ?? (pair ? (pair.startsWith("USD") ? pair.slice(3) : pair.slice(0, 3)) : null),
    source: up.find((x) => sources.includes(x)) ?? "AUTO",
    family: up.find((x) => families.includes(x)) ?? "AUTO",
    date: up.find((x) => /^\d{4}-\d{2}-\d{2}$/.test(x)) ?? null,
  };
}

/** A currency as the dollar pair the market quotes it in. */
export const marketPairOf = (ccy: string) => (["EUR", "GBP", "AUD", "NZD"].includes(ccy) ? `${ccy}USD` : `USD${ccy}`);
