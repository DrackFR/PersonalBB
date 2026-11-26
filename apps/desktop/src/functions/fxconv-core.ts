// Currency conversion of statement and estimate figures (FIN, MODL) — pure part, no fetch. Rates are the BCB's PTAX
// closing offer, in BRL per unit; any pair goes through BRL. Stock figures (balance sheet) use the rate of the date, or
// the last one before it; flows (income statement, cash flow) the mean of the daily rates of the period. A period the
// series does not cover gives null: the figure stays blank, never converted at a guessed rate.

export interface Obs { date: string; value: number | null }
/** BRL per unit of each currency, oldest first. BRL itself is never in here. */
export type Rates = Record<string, Obs[]>;
export interface Rate { rate: number; from: string; to: string; n: number }

export const CONV_CCYS = ["BRL", "USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "DKK", "NOK", "SEK"];
const DAY = 864e5;
const MAX_AGE = 10; // days: the longest run of holidays a carried-forward rate may cover

const ms = (iso: string) => Date.parse(`${iso}T00:00:00Z`);
export const isoDay = (t: number) => new Date(t).toISOString().slice(0, 10);

/** The rate of `day` or the last one before it (at most MAX_AGE days old). */
export function rateOn(obs: Obs[], day: string): Rate | null {
  let hit: Obs | null = null;
  for (const o of obs) {
    if (o.date > day) break;
    if (o.value != null && o.value > 0) hit = o;
  }
  return hit && ms(day) - ms(hit.date) <= MAX_AGE * DAY ? { rate: hit.value as number, from: hit.date, to: hit.date, n: 1 } : null;
}

/** Mean of the daily rates in [start, end]; null when the series does not cover the period end to end. */
export function meanRate(obs: Obs[], start: string, end: string): Rate | null {
  const xs = obs.filter((o) => o.date >= start && o.date <= end && o.value != null && o.value > 0);
  if (!xs.length) return null;
  const first = xs[0].date, last = xs[xs.length - 1].date;
  if (ms(first) - ms(start) > MAX_AGE * DAY || ms(end) - ms(last) > MAX_AGE * DAY) return null;
  return { rate: xs.reduce((a, o) => a + (o.value as number), 0) / xs.length, from: first, to: last, n: xs.length };
}

/** Factor from `from` to `to`: on a date (start null), else the ratio of the two period means. */
export function factor(rates: Rates, from: string, to: string, start: string | null, end: string): Rate | null {
  if (from === to) return { rate: 1, from: end, to: end, n: 0 };
  const leg = (c: string): Rate | null => (c === "BRL" ? { rate: 1, from: start ?? end, to: end, n: 0 }
    : !rates[c] ? null : start ? meanRate(rates[c], start, end) : rateOn(rates[c], end));
  const a = leg(from), b = leg(to);
  if (!a || !b) return null;
  const w = from === "BRL" ? b : a;
  return { rate: a.rate / b.rate, from: w.from, to: w.to, n: Math.max(a.n, b.n) };
}

/** First day of a period of `months` months that ends on `end` ("2025-12-31", 12 -> "2025-01-01"). */
export function periodStart(end: string, months: number): string {
  const [y, m, d] = end.split("-").map(Number);
  const lastOfMonth = new Date(Date.UTC(y, m, 0)).getUTCDate() === d;
  const t = lastOfMonth ? Date.UTC(y, m - months, 1) : Date.UTC(y, m - 1 - months, d + 1);
  return isoDay(t);
}

/** "2026" / "2026T3" / "2026Q3" of an estimate -> its [start, end] days. */
export function estimatePeriod(p: string): [string, string] | null {
  const m = /^(\d{4})(?:[TQ]([1-4]))?$/.exec(p);
  if (!m) return null;
  const y = Number(m[1]);
  if (!m[2]) return [`${y}-01-01`, `${y}-12-31`];
  const q = Number(m[2]);
  return [isoDay(Date.UTC(y, (q - 1) * 3, 1)), isoDay(Date.UTC(y, q * 3, 0))];
}
