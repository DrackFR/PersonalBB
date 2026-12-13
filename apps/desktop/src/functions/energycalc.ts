// Arithmetic of the energy screens with no DOM and no imports: cargo netbacks and hub arbitrage under the user's own cost
// assumptions, strip averages over a chosen window and crack swaps built from two strips. Registers no function.

/** Costs the reader can edit; none of them is a market quote (freight indices are paid data). */
export interface Costs {
  fuelPct: number; // gas used by liquefaction, % on top of Henry Hub
  liquefaction: number; // US$/MMBtu, tolling fee
  freightEurope: number; // US$/MMBtu, US Gulf -> north-west Europe
  freightAsia: number; // US$/MMBtu, US Gulf -> Japan/Korea
  regas: number; // US$/MMBtu at destination
  crudeFreight: number; // US$/bbl, US Gulf -> Europe
  pipeline: number; // US$/gal, Gulf Coast -> New York
}

export const COSTS: Costs = { fuelPct: 15, liquefaction: 2.5, freightEurope: 0.8, freightAsia: 1.8, regas: 0.4, crudeFreight: 2.5, pipeline: 0.06 };

export interface Netback { delivered: number; margin: number; breakevenFreight: number }

/** A US LNG cargo: what it costs delivered and what the destination price leaves over (US$/MMBtu). */
export function lngNetback(henry: number | null, destination: number | null, freight: number, c: Costs): Netback | null {
  if (henry == null || destination == null) return null;
  const atShip = henry * (1 + c.fuelPct / 100) + c.liquefaction;
  const delivered = atShip + freight + c.regas;
  return { delivered, margin: destination - delivered, breakevenFreight: destination - atShip - c.regas };
}

/** What a price difference between two hubs leaves after the cost of moving the product between them. */
export const arbMargin = (difference: number | null, cost: number): number | null => (difference == null ? null : difference - cost);

export interface StripPoint { month: string; value: number; prev: number | null }
export interface Strip { average: number; prev: number | null; change: number | null; low: number; high: number; months: string[]; missing: string[] }

/** The YYYY-MM after `month`. */
export function nextMonth(month: string): string {
  const y = Number(month.slice(0, 4)), m = Number(month.slice(5, 7));
  return m === 12 ? `${y + 1}-01` : `${y}-${String(m + 1).padStart(2, "0")}`;
}

/** Simple mean of the listed months from `from` to `to`; months the curve does not list are named, never filled. */
export function stripOver(points: StripPoint[], from: string, to: string): Strip | null {
  const by = new Map(points.map((p) => [p.month, p]));
  const months: string[] = [], missing: string[] = [];
  for (let m = from, k = 0; m <= to && k < 120; m = nextMonth(m), k++) (by.has(m) ? months : missing).push(m);
  if (!months.length) return null;
  const rows = months.map((m) => by.get(m)!);
  const average = rows.reduce((a, r) => a + r.value, 0) / rows.length;
  const prev = rows.every((r) => r.prev != null) ? rows.reduce((a, r) => a + r.prev!, 0) / rows.length : null;
  return { average, prev, change: prev == null ? null : average - prev, low: Math.min(...rows.map((r) => r.value)),
    high: Math.max(...rows.map((r) => r.value)), months, missing };
}

export const isMonth = (word: string) => /^20\d\d-(0[1-9]|1[0-2])$/.test(word);

export const GALLONS_PER_BARREL = 42;

/** 3-2-1 crack of a period from the gasoline and heating-oil strips (US$/gal) and the crude strip (US$/bbl). */
export function crack321(gasoline: number | null, distillate: number | null, crude: number | null): number | null {
  if (gasoline == null || distillate == null || crude == null) return null;
  return ((2 * gasoline + distillate) * GALLONS_PER_BARREL - 3 * crude) / 3;
}

/** Venue prices of one product: simple composite, best low and high; venues without a price are left out. */
export function composite(prices: (number | null)[]): { mid: number; low: number; high: number; n: number } | null {
  const got = prices.filter((x): x is number => x != null && Number.isFinite(x));
  if (!got.length) return null;
  return { mid: got.reduce((a, x) => a + x, 0) / got.length, low: Math.min(...got), high: Math.max(...got), n: got.length };
}

/** US gallons in a metric tonne of gas oil (0.845 kg/l), to put the ICE contract beside NYMEX heating oil. */
export const GASOIL_GALLONS_PER_TONNE = 312.6;
