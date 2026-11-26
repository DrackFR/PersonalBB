// The pure part of the FX screens (FRD, FXIP, ALLQ, FXFC, FXFM, FXCA, OVML): currencies and pairs, settlement dates,
// forwards from coherent curves or market points, normal distribution, first passage, Garman-Kohlhagen and the
// option-implied distribution. No DOM, no network: tests/fxcore.test.ts.

export interface CcyDef {
  c: string; name: [pt: string, en: string]; flag: string; /** ISO-3 of the economy (IMF WEO, World Bank) */ iso3: string;
  /** BIS policy-rate area, or null. */ cb: string | null; /** Spot lag in business days of the pair against USD. */ lag: 1 | 2;
  /** 10^n that turns a price difference into points when this is the quote currency. */ pip: number;
}
const C = (c: string, pt: string, en: string, flag: string, iso3: string, cb: string | null, o: { lag?: 1 | 2; pip?: number } = {}): CcyDef =>
  ({ c, name: [pt, en], flag, iso3, cb, lag: o.lag ?? 2, pip: o.pip ?? 1e4 });

/** Every currency the FX screens know. Order = market quoting priority (the earlier one is the base of a pair). */
export const CCYS: CcyDef[] = [
  C("EUR", "Euro", "Euro", "eu", "EURO", "XM"), C("GBP", "Libra", "Pound sterling", "gb", "GBR", "GB"), C("AUD", "Dólar australiano", "Australian dollar", "au", "AUS", "AU"),
  C("NZD", "Dólar neozelandês", "New Zealand dollar", "nz", "NZL", "NZ"), C("USD", "Dólar americano", "US dollar", "us", "USA", "US"),
  C("CAD", "Dólar canadense", "Canadian dollar", "ca", "CAN", "CA", { lag: 1 }), C("CHF", "Franco suíço", "Swiss franc", "ch", "CHE", "CH"),
  C("DKK", "Coroa dinamarquesa", "Danish krone", "dk", "DNK", "DK"), C("NOK", "Coroa norueguesa", "Norwegian krone", "no", "NOR", "NO"),
  C("SEK", "Coroa sueca", "Swedish krona", "se", "SWE", "SE"), C("JPY", "Iene", "Japanese yen", "jp", "JPN", "JP", { pip: 1e2 }),
  C("CNY", "Yuan", "Chinese yuan", "cn", "CHN", "CN"), C("HKD", "Dólar de Hong Kong", "Hong Kong dollar", "hk", "HKG", "HK"),
  C("SGD", "Dólar de Singapura", "Singapore dollar", "sg", "SGP", null), C("INR", "Rúpia indiana", "Indian rupee", "in", "IND", "IN"),
  C("KRW", "Won", "Korean won", "kr", "KOR", "KR", { pip: 1 }), C("TWD", "Dólar de Taiwan", "Taiwan dollar", "tw", "TWN", null),
  C("THB", "Baht", "Thai baht", "th", "THA", "TH"), C("IDR", "Rupia indonésia", "Indonesian rupiah", "id", "IDN", "ID", { pip: 1 }),
  C("MYR", "Ringgit", "Malaysian ringgit", "my", "MYS", "MY"), C("PHP", "Peso filipino", "Philippine peso", "ph", "PHL", "PH", { lag: 1 }),
  C("PLN", "Zloty", "Polish zloty", "pl", "POL", "PL"), C("HUF", "Forint", "Hungarian forint", "hu", "HUN", "HU", { pip: 1e2 }),
  C("CZK", "Coroa tcheca", "Czech koruna", "cz", "CZE", "CZ"), C("RON", "Leu romeno", "Romanian leu", "ro", "ROU", "RO"),
  C("TRY", "Lira turca", "Turkish lira", "tr", "TUR", "TR", { lag: 1 }), C("ZAR", "Rand", "South African rand", "za", "ZAF", "ZA"),
  C("ILS", "Shekel", "Israeli shekel", "il", "ISR", "IL"), C("SAR", "Riyal saudita", "Saudi riyal", "sa", "SAU", "SA"), C("AED", "Dirham", "UAE dirham", "ae", "ARE", null),
  C("BRL", "Real", "Brazilian real", "br", "BRA", "BR"), C("MXN", "Peso mexicano", "Mexican peso", "mx", "MEX", "MX"),
  C("CLP", "Peso chileno", "Chilean peso", "cl", "CHL", "CL", { pip: 1e2 }), C("COP", "Peso colombiano", "Colombian peso", "co", "COL", "CO", { pip: 1 }),
  C("ARS", "Peso argentino", "Argentine peso", "ar", "ARG", "AR", { pip: 1e2 }),
];
const CCY_AT = new Map(CCYS.map((x, i) => [x.c, i]));
export const isCcy = (c: string) => CCY_AT.has(c);
export const ccy = (c: string): CcyDef => CCYS[CCY_AT.get(c) ?? 4];

/** The pair as the market quotes it: ("JPY","USD") → ["USD","JPY"]. */
export const pairOf = (a: string, b: string): [base: string, quote: string] => ((CCY_AT.get(a) ?? 99) <= (CCY_AT.get(b) ?? 99) ? [a, b] : [b, a]);
/** Yahoo id of a pair for the price routes, and the one a command takes ("EURUSD=X"). */
export const pairId = (b: string, q: string) => `${b}${q}=X.YF`;
export const pairCmd = (b: string, q: string) => `${b}${q}=X`;

/** A currency pair in a panel's tails: "EURUSD", "EUR USD", "EURUSD=X", "EURUSD_X.YF"; null when there is none. */
export function pairFromTails(tails: readonly string[]): [string, string] | null {
  const toks = tails.flatMap((x) => {
    const m = /^([A-Z]{3})([A-Z]{3})(?:[=_]X)?(?:\.(?:YF|FX))?$/.exec(x.toUpperCase());
    return m && isCcy(m[1]) && isCcy(m[2]) ? [m[1], m[2]] : isCcy(x.toUpperCase()) ? [x.toUpperCase()] : [];
  });
  if (toks.length >= 2 && toks[0] !== toks[1]) return [toks[0], toks[1]];
  if (toks.length === 1) return toks[0] === "USD" ? ["EUR", "USD"] : pairOf(toks[0], "USD");
  return null;
}

/** Points factor and decimals of a pair: spot as the market shows it, outrights two decimals finer. */
export function pairScale(q: string, spot: number): { pip: number; dp: number; fdp: number } {
  const pip = ccy(q).pip;
  const dp = pip >= 1e4 ? 4 : pip >= 1e2 ? (spot < 20 ? 4 : 2) : 2;
  return { pip, dp, fdp: pip >= 1e4 ? 6 : 4 };
}

// ------------------------------------------------------------------ dates

export const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
export const fromIso = (s: string) => { const [y, m, d] = s.slice(0, 10).split("-").map(Number); return new Date(y, m - 1, d, 12); };
/** A settlement calendar: ISO dates on which at least one of the pair's centres is closed (weekends apart). */
export type Cal = ReadonlySet<string> | null;
export const isOff = (d: Date, cal: Cal = null) => d.getDay() === 0 || d.getDay() === 6 || (cal ? cal.has(iso(d)) : (d.getMonth() === 11 && d.getDate() === 25) || (d.getMonth() === 0 && d.getDate() === 1));
export const plusDays = (d: Date, n: number) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n, 12);
export const nextBiz = (d: Date, cal: Cal = null) => { let x = d; while (isOff(x, cal)) x = plusDays(x, 1); return x; };
export function addBiz(d: Date, n: number, cal: Cal = null): Date {
  let x = d;
  for (let i = 0; i < n; i++) x = nextBiz(plusDays(x, 1), cal);
  return x;
}
/** Months ahead, modified following, end-of-month rule (a month-end spot date gives month-end maturities). */
export function addMonths(d: Date, n: number, cal: Cal = null): Date {
  const last = (y: number, m: number) => new Date(y, m + 1, 0, 12).getDate();
  const eom = iso(nextBiz(plusDays(d, 1), cal)).slice(0, 7) !== iso(d).slice(0, 7);
  const y = d.getFullYear(), m = d.getMonth() + n;
  const day = eom ? last(y, m) : Math.min(d.getDate(), last(y, m));
  const t0 = new Date(y, m, day, 12);
  const f = nextBiz(t0, cal);
  if (f.getMonth() === t0.getMonth()) return f;
  let b = t0;
  while (isOff(b, cal)) b = plusDays(b, -1);
  return b;
}
export const daysBetween = (a: Date, b: Date) => Math.round((b.getTime() - a.getTime()) / 864e5);
export function spotDate(base: string, quote: string, today: Date, cal: Cal = null): Date {
  const other = base === "USD" ? quote : quote === "USD" ? base : "";
  return addBiz(nextBiz(today, cal), other && ccy(other).lag === 1 ? 1 : 2, cal);
}
/** "TOD", "ON", "TOM", "1W", "3M", "2Y"… from the spot date. */
export function tenorDate(tenor: string, spot: Date, today: Date, cal: Cal = null): Date {
  if (tenor === "TOD") return nextBiz(today, cal);
  if (tenor === "ON" || tenor === "TOM") return addBiz(nextBiz(today, cal), 1, cal);
  if (tenor === "TN" || tenor === "SP") return spot;
  if (tenor === "SN") return addBiz(spot, 1, cal);
  const n = Number(tenor.slice(0, -1));
  return tenor.endsWith("W") ? nextBiz(plusDays(spot, 7 * n), cal) : tenor.endsWith("M") ? addMonths(spot, n, cal) : addMonths(spot, 12 * n, cal);
}

/** A date typed by hand: ISO, "dd/mm/yyyy" (pt) or "mm/dd/yy(yy)" (en), "20261231"; null when it is none. */
export function typedDate(raw: string, lang: "pt" | "en"): Date | null {
  const x = raw.trim();
  let y = 0, m = 0, d = 0;
  let k = /^(\d{4})-(\d{2})-(\d{2})$/.exec(x) ?? /^(\d{4})(\d{2})(\d{2})$/.exec(x);
  if (k) [y, m, d] = [Number(k[1]), Number(k[2]), Number(k[3])];
  else if ((k = /^(\d{1,2})[/.](\d{1,2})[/.](\d{2}|\d{4})$/.exec(x))) {
    y = Number(k[3]) + (k[3].length === 2 ? 2000 : 0);
    [d, m] = lang === "pt" ? [Number(k[1]), Number(k[2])] : [Number(k[2]), Number(k[1])];
  } else return null;
  const out = new Date(y, m - 1, d, 12);
  return out.getMonth() === m - 1 && out.getDate() === d ? out : null;
}

/** The instant of a wall-clock time in a time zone (ISO, UTC): zonedIso("2026-11-25", "14:30", "America/New_York"). */
export function zonedIso(day: string, time: string, tz: string): string | null {
  const m = /^(\d{1,2}):(\d{2})(?::(\d{2}))?$/.exec(time.trim());
  if (!m || Number(m[1]) > 23 || Number(m[2]) > 59) return null;
  const [y, mo, d] = day.split("-").map(Number);
  const want = Date.UTC(y, mo - 1, d, Number(m[1]), Number(m[2]), Number(m[3] ?? 0));
  const offset = (at: number) => {
    const p = Object.fromEntries(new Intl.DateTimeFormat("en-US", { timeZone: tz, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" })
      .formatToParts(new Date(at)).map((x) => [x.type, x.value]));
    return Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute, +p.second) - at;
  };
  let at = want - offset(want);
  at = want - offset(at);
  return new Date(at).toISOString();
}

// ------------------------------------------------------------------ curves

export type Family = "OIS" | "GOV" | "MM";
export interface RateCurve {
  ccy: string; family: Family;
  /** [years, zero rate % ACT/365 (simple to a year, annual beyond)], ascending. */ pts: [number, number][];
  /** [years, rate as its market quotes it, trades, date]. */ quoted: [number, number, number | null, string][];
  kind: "gov" | "mixed" | "policy" | "ois"; source: string; index: string | null; asof: string | null;
  policy: number | null; policyPrev: number | null; policyChanged: string | null; policySeries: string | null;
  /** Traded cross-currency basis against the dollar: [years, bp]. */ basis: [number, number][];
  three: { value: number; date: string; source: string; kind?: string | null; n?: number | null } | null;
  ten: { value: number; date: string; source: string; kind?: string | null } | null;
}
interface RawFamily { pts: [number, number, number, number | null, string][]; source: string; index: string | null; asof: string }
export interface CcyCurves {
  ccy: string; date: string; policy: { value: number; date: string; prev: number | null; changed: string | null; series: string } | null;
  families: Partial<Record<Family, RawFamily>>; basis: [number, number, number | null, string][]; three: RateCurve["three"]; ten: RateCurve["ten"]; errors?: Record<string, string>;
}
export function toCurve(x: CcyCurves, f: Family): RateCurve | null {
  const c = x.families[f];
  if (!c?.pts.length) return null;
  return { ccy: x.ccy, family: f, pts: c.pts.map((p) => [p[0], p[1]]), quoted: c.pts.map((p) => [p[0], p[2], p[3], p[4]]),
           kind: f === "OIS" ? "ois" : f === "GOV" ? "gov" : c.pts.length > 2 ? "mixed" : "policy", source: c.source, index: c.index, asof: c.asof,
           policy: x.policy?.value ?? null, policyPrev: x.policy?.prev ?? null, policyChanged: x.policy?.changed ?? null, policySeries: x.policy?.series ?? null,
           basis: f === "OIS" ? x.basis.map((p) => [p[0], p[1]]) : [], three: x.three, ten: x.ten };
}
/** The family both currencies have, the deepest first: covered parity never mixes two kinds of rates. */
export function commonFamily(a: CcyCurves, b: CcyCurves): Family | null {
  for (const f of ["OIS", "GOV", "MM"] as Family[]) {
    const x = a.families[f]?.pts.length ?? 0, y = b.families[f]?.pts.length ?? 0;
    if (f === "MM" ? x && y : x >= 3 && y >= 3) return f;
  }
  return null;
}
const lin = (p: readonly (readonly number[])[], x: number): number | null => {
  if (!p.length) return null;
  if (x <= p[0][0]) return p[0][1];
  for (let i = 1; i < p.length; i++) if (x <= p[i][0]) return p[i - 1][1] + ((p[i][1] - p[i - 1][1]) * (x - p[i - 1][0])) / (p[i][0] - p[i - 1][0]);
  return p[p.length - 1][1];
};
/** The curve's zero rate at `years` (linear between points, flat beyond the ends). */
export const rateAt = (cv: RateCurve | null, years: number): number | null => (cv ? lin(cv.pts, years) : null);
/** The rate as quoted, only between known points (null beyond the last one; `years` 0 = the policy rate). */
export function quotedAt(cv: RateCurve | null, years: number): number | null {
  if (!cv?.quoted.length) return null;
  if (years <= 0.003) return cv.policy ?? cv.quoted[0][1];
  const p = cv.quoted.map((x) => [x[0], x[1]] as [number, number]);
  if (years > p[p.length - 1][0] + 0.5 || years < p[0][0] * 0.6) return null;
  return lin(p, years);
}
/** The rate that enters covered parity: the curve's plus the traded basis of the currency. */
export function parityRate(cv: RateCurve | null, years: number): number | null {
  const r = rateAt(cv, years);
  return r == null ? null : r + (cv!.basis.length ? (lin(cv!.basis, years) ?? 0) / 100 : 0);
}
/** Growth of one unit over `days` at `pctPa` (ACT/365): simple up to a year, compounded beyond. */
export function growth(pctPa: number, days: number): number {
  const y = days / 365, r = pctPa / 100;
  return y <= 1 ? 1 + r * y : (1 + r) ** y;
}

// ------------------------------------------------------------------ forwards

export const TENORS = ["ON", "TN", "SP", "SN", "1W", "2W", "3W", "1M", "2M", "3M", "4M", "5M", "6M", "9M", "1Y", "15M", "18M", "2Y", "3Y", "4Y", "5Y", "6Y", "7Y", "8Y", "9Y", "10Y"];
export interface FwdRow {
  tenor: string; date: Date; days: number; /** Points: the single mid of the source; bid / ask only when the source quotes both. */ pts: number; ptsBid: number | null; ptsAsk: number | null;
  bid: number | null; ask: number | null; mid: number; /** implied yield of the base currency, % */ iy: number | null; spot?: boolean; /** where the points come from */ src: string;
}
export interface FwdSet {
  base: string; quote: string; today: Date; spot: Date; spotMid: number; spotBid: number | null; spotAsk: number | null; pip: number; dp: number; fdp: number; rows: FwdRow[];
  cb: RateCurve | null; cq: RateCurve | null; cal: Cal; source: string;
}
/** A market source of forwards: outright minus spot per delivery date (already in price, not in points). */
export interface MarketFwd { rows: { date: string; points: number; mid?: number; label?: string; n?: number }[]; date: string; source: string; url?: string }

/** Mid forward points for `days` from spot, from covered interest parity; null without curves. */
export function cipPoints(p: { cb: RateCurve | null; cq: RateCurve | null; pip: number }, spotMid: number, days: number): number | null {
  const y = Math.abs(days) / 365;
  const rb = parityRate(p.cb, y), rq = parityRate(p.cq, y);
  if (rb == null || rq == null) return null;
  const f = (spotMid * growth(rq, Math.abs(days))) / growth(rb, Math.abs(days));
  return (f - spotMid) * p.pip * (days < 0 ? -1 : 1);
}

/** Points of a market source at `days` from spot: linear between its delivery dates, none beyond the last one. */
export function marketPoints(m: MarketFwd, spot: Date, pip: number, days: number): number | null {
  const k = m.rows.map((r) => [daysBetween(spot, fromIso(r.date)), r.points * pip] as [number, number]).filter((x) => x[0] > 0).sort((x, y) => x[0] - y[0]);
  if (!k.length || days > k[k.length - 1][0] + 3) return null;
  return lin([[0, 0], ...k], days);
}

export type FwdSource = "AUTO" | "CIP" | "CME" | "SDR" | "B3";
export function buildForwards(p: {
  base: string; quote: string; mid: number; bid?: number | null; ask?: number | null; cb: RateCurve | null; cq: RateCurve | null; today: Date; cal?: Cal;
  market?: MarketFwd | null; marketName?: string; /** beyond the market source's last date: covered parity (marked), or nothing. */ extend?: boolean;
}): FwdSet {
  const { pip, dp, fdp } = pairScale(p.quote, p.mid), cal = p.cal ?? null;
  const sp = spotDate(p.base, p.quote, p.today, cal);
  const bid = p.bid ?? null, ask = p.ask ?? null;
  const set: FwdSet = { base: p.base, quote: p.quote, today: p.today, spot: sp, spotMid: p.mid, spotBid: bid, spotAsk: ask, pip, dp, fdp, rows: [], cb: p.cb, cq: p.cq, cal, source: p.market ? p.marketName ?? "MKT" : "CIP" };
  const points = (days: number): [number, string] | null => {
    if (p.market) {
      const m = marketPoints(p.market, sp, pip, days);
      if (m != null) return [m, p.marketName ?? "MKT"];
      if (!p.extend) return null;
      // the parity curve's own shape, joined to the market's last point
      const lastDays = Math.max(0, ...p.market.rows.map((r) => daysBetween(sp, fromIso(r.date))));
      const at = marketPoints(p.market, sp, pip, lastDays), c0 = cipPoints(set, p.mid, lastDays), c1 = cipPoints(set, p.mid, days);
      return at == null || c0 == null || c1 == null ? null : [c1 + (at - c0), "CIP"];
    }
    const c = cipPoints(set, p.mid, days);
    return c == null ? null : [c, "CIP"];
  };
  const iy = (fwd: number, days: number) => {
    const rq = rateAt(p.cq, Math.max(0, days) / 365);
    if (rq == null || days <= 0) return null;
    const g = (p.mid * growth(rq, days)) / fwd, y = days / 365;
    return (y <= 1 ? (g - 1) / y : g ** (1 / y) - 1) * 100;
  };
  const out = (m: number) => ({ bid: bid == null ? null : bid + m / pip, ask: ask == null ? null : ask + m / pip, mid: p.mid + m / pip });
  let tnPts = 0;
  for (const tenor of TENORS) {
    const d = tenorDate(tenor, sp, p.today, cal);
    if (tenor === "SP") { set.rows.push({ tenor, date: sp, days: 0, pts: p.mid, ptsBid: bid, ptsAsk: ask, bid, ask, mid: p.mid, iy: null, spot: true, src: "SPOT" }); continue; }
    if (tenor === "ON" || tenor === "TN") {
      // swap points of the single period (today→tomorrow, tomorrow→spot); outrights before spot subtract them
      const t1 = tenorDate("ON", sp, p.today, cal);
      const span = tenor === "ON" ? daysBetween(nextBiz(p.today, cal), t1) : daysBetween(t1, sp);
      if (span <= 0) continue;  // T+1 pairs have no tom/next
      const m = points(span);
      if (!m) continue;
      set.rows.push({ tenor, date: d, days: -daysBetween(d, sp), pts: m[0], ptsBid: null, ptsAsk: null, bid: null, ask: null, mid: 0, iy: null, src: m[1] });
      if (tenor === "TN") tnPts = m[0];
      continue;
    }
    const days = daysBetween(sp, d);
    const m = points(days);
    if (!m) continue;
    const o = out(m[0]);
    set.rows.push({ tenor, date: d, days, pts: m[0], ptsBid: null, ptsAsk: null, ...o, iy: iy(o.mid, days), src: m[1] });
  }
  const on = set.rows.find((r) => r.tenor === "ON"), tn = set.rows.find((r) => r.tenor === "TN");
  if (tn) Object.assign(tn, out(-tn.pts));
  if (on) Object.assign(on, out(-(on.pts + tnPts)));
  return set;
}

/** Points and outright of a broken date: linear in days between the set's maturities (the market's convention). */
export function brokenDate(set: FwdSet, d: Date): { days: number; pts: number; bid: number | null; ask: number | null; mid: number } | null {
  const days = daysBetween(set.spot, d);
  if (days < 0) {
    const r = set.rows.find((x) => (x.tenor === "ON" || x.tenor === "TN") && iso(x.date) === iso(d));
    return r ? { days, pts: (r.mid - set.spotMid) * set.pip, bid: r.bid, ask: r.ask, mid: r.mid } : null;
  }
  const k = [[0, 0], ...set.rows.filter((r) => r.days > 0).map((r) => [r.days, r.pts])];
  if (days > k[k.length - 1][0]) return null;
  const pts = lin(k, days)!;
  return { days, pts, bid: set.spotBid == null ? null : set.spotBid + pts / set.pip, ask: set.spotAsk == null ? null : set.spotAsk + pts / set.pip, mid: set.spotMid + pts / set.pip };
}

/** A cross through a third currency: a/v × v/b, maturity by maturity (the sets share their dates). */
export function crossSet(av: FwdSet, vb: FwdSet): FwdSet {
  const mul = (x: number | null, y: number | null) => (x == null || y == null ? null : x * y);
  const mid = av.spotMid * vb.spotMid, { pip, dp, fdp } = pairScale(vb.quote, mid);
  const rows = av.rows.flatMap((r): FwdRow[] => {
    const o = vb.rows.find((x) => x.tenor === r.tenor);
    if (!o) return [];
    if (r.spot) return [{ ...r, pts: mid, ptsBid: mul(r.bid, o.bid), ptsAsk: mul(r.ask, o.ask), bid: mul(r.bid, o.bid), ask: mul(r.ask, o.ask), mid, date: av.spot }];
    const m = r.mid * o.mid;
    return [{ ...r, pts: (m - mid) * pip * (r.days < 0 ? -1 : 1), ptsBid: null, ptsAsk: null, bid: mul(r.bid, o.bid), ask: mul(r.ask, o.ask), mid: m, iy: r.iy, src: `${r.src}×${o.src}` }];
  });
  return { ...av, quote: vb.quote, spotMid: mid, spotBid: mul(av.spotBid, vb.spotBid), spotAsk: mul(av.spotAsk, vb.spotAsk), pip, dp, fdp, rows, cq: vb.cq, source: `${av.source} × ${vb.source}` };
}

// ------------------------------------------------------------------ volatility from a history

const logRets = (cl: number[]) => cl.slice(1).map((x, i) => Math.log(x / cl[i]));
/** Annualised close-to-close volatility (%) of the last `n` returns. */
export function realizedVol(closes: number[], n: number): number | null {
  const r = logRets(closes).slice(-n);
  if (r.length < Math.min(n, 5)) return null;
  const m = r.reduce((a, b) => a + b, 0) / r.length;
  return Math.sqrt((r.reduce((a, b) => a + (b - m) ** 2, 0) / Math.max(1, r.length - 1)) * 252) * 100;
}
/** The EWMA model the screens label "EWMA (model)" (%): EWMA(0.94) today reverting to the sample's average, 3-month half-life. */
export function modelVol(closes: number[], years: number): number | null {
  const r = logRets(closes);
  if (r.length < 60) return null;
  let v = r.slice(0, 20).reduce((a, b) => a + b * b, 0) / 20;
  for (const x of r) v = 0.94 * v + 0.06 * x * x;
  const lr = r.reduce((a, b) => a + b * b, 0) / r.length, k = Math.LN2 / 0.25;
  const w = years > 0 ? (1 - Math.exp(-k * years)) / (k * years) : 1;
  return Math.sqrt((lr + (v - lr) * w) * 252) * 100;
}

// ------------------------------------------------------------------ normal distribution, first passage, options

/** Log of the standard normal upper tail for a nonnegative argument (erfc approximation). */
function logTail(z: number): number {
  const x = z / Math.SQRT2;
  const q = 1 / (1 + 0.5 * x);
  const c = [1.00002368, 0.37409196, 0.09678418, -0.18628806, 0.27886807, -1.13520398, 1.48851587, -0.82215223, 0.17087277];
  return Math.log(q / 2) - x * x - 1.26551223 + q * c.reduceRight((acc, k) => k + q * acc, 0);
}
export const logCdf = (z: number) => (z === 0 ? -Math.LN2 : z < 0 ? logTail(-z) : Math.log1p(-Math.exp(logTail(z))));
export const cdf = (z: number) => Math.exp(logCdf(z));
export const intervalProbability = (low: number, high: number) => (low > 0 ? cdf(-low) - cdf(-high) : cdf(high) - cdf(low));

/** Continuous first passage of drifted Brownian motion to a log-price barrier at `distance` above the start. */
export function touch(distance: number, drift: number, sigma: number, years: number): number {
  if (distance <= 0) return 1;
  if (years <= 0) return 0;
  const root = sigma * Math.sqrt(years);
  const first = cdf((drift * years - distance) / root);
  const second = Math.exp((2 * drift * distance) / (sigma * sigma) + logCdf((-drift * years - distance) / root));
  return Math.max(0, Math.min(1, first + second));
}

/** Touch of a level between two dates, seen from today: the level counts only after `t1` years; the price of `t1` is
 *  lognormal around its own forward. Averaged over 400 equal-probability slices of it. */
export function forwardTouch(spot: number, level: number, f1: number, f2: number, sigma: number, t1: number, t2: number): number {
  const up = level >= spot;
  if (t1 <= 0) {
    const mu = Math.log(f2 / spot) / Math.max(t2, 1e-9) - (sigma * sigma) / 2;
    const d = Math.log(level / spot);
    return up ? touch(d, mu, sigma, t2) : touch(-d, -mu, sigma, t2);
  }
  const dt = t2 - t1, mu = Math.log(f2 / f1) / dt - (sigma * sigma) / 2, s1 = sigma * Math.sqrt(t1);
  let acc = 0;
  const N = 400;
  for (let i = 0; i < N; i++) {
    const x = f1 * Math.exp(s1 * invCdf((i + 0.5) / N) - (s1 * s1) / 2);
    const d = Math.log(level / x);
    // the level is reached from whichever side the price starts on
    acc += d >= 0 ? (up ? touch(d, mu, sigma, dt) : 1) : up ? 1 : touch(-d, -mu, sigma, dt);
  }
  return acc / N;
}

/** Inverse of the normal distribution (bisection on cdf: 1e-9). */
export function invCdf(p: number): number {
  let lo = -8, hi = 8;
  for (let i = 0; i < 60; i++) { const m = (lo + hi) / 2; if (cdf(m) < p) lo = m; else hi = m; }
  return (lo + hi) / 2;
}

/** A terminal distribution of the pair: lognormal around the forward, or the option-implied one of a quadratic smile
 *  vol(z) = a + b z + c z² (z = ln(K/F) / (a √T), kept within ±2.5), by Breeden-Litzenberger. */
export interface Dist { f: number; vol: number; t: number; smile: [number, number, number] | null }
export function smileVol(d: Dist, k: number): number {
  if (!d.smile || d.t <= 0) return d.vol;
  const z = Math.max(-2.5, Math.min(2.5, Math.log(k / d.f) / (d.vol * Math.sqrt(d.t))));
  const [a, b, c] = d.smile;
  // the smile keeps its shape and takes the level of the volatility in use
  return Math.max(0.2 * d.vol, d.vol * ((a + b * z + c * z * z) / a));
}
export function blackCall(f: number, k: number, vol: number, t: number): number {
  if (t <= 0 || vol <= 0) return Math.max(0, f - k);
  const s = vol * Math.sqrt(t), d1 = Math.log(f / k) / s + s / 2;
  return f * cdf(d1) - k * cdf(d1 - s);
}
/** Probability of ending above a level. */
export function probAbove(d: Dist, k: number): number {
  if (d.t <= 0 || d.vol <= 0) return d.f > k ? 1 : 0;
  if (!d.smile) { const s = d.vol * Math.sqrt(d.t); return cdf((Math.log(d.f / k) - (s * s) / 2) / s); }
  const h = k * 2e-4;
  const dC = (blackCall(d.f, k - h, smileVol(d, k - h), d.t) - blackCall(d.f, k + h, smileVol(d, k + h), d.t)) / (2 * h);
  return Math.max(0, Math.min(1, dC));
}
/** The price with `p` of the probability below it. */
export function quantile(d: Dist, p: number): number {
  if (!d.smile) { const s = d.vol * Math.sqrt(d.t); return d.f * Math.exp(s * invCdf(p) - (s * s) / 2); }
  const s = d.vol * Math.sqrt(d.t);
  let lo = d.f * Math.exp(-6 * s), hi = d.f * Math.exp(6 * s);
  for (let i = 0; i < 70; i++) { const m = (lo + hi) / 2; if (1 - probAbove(d, m) < p) lo = m; else hi = m; }
  return (lo + hi) / 2;
}

/** Volatility (%) at `days` from a term structure: total variance linear in time between its maturities, flat beyond. */
export function termVol(rows: readonly { days: number; atm: number }[], days: number): number | null {
  const r = rows.filter((x) => x.atm > 0 && x.days > 0).sort((a, b) => a.days - b.days);
  if (!r.length) return null;
  if (days <= r[0].days) return r[0].atm;
  for (let i = 1; i < r.length; i++) if (days <= r[i].days) {
    const [a, b] = [r[i - 1], r[i]], va = a.atm ** 2 * a.days, vb = b.atm ** 2 * b.days;
    return Math.sqrt(Math.max(0, va + ((vb - va) * (days - a.days)) / (b.days - a.days)) / days);
  }
  return r[r.length - 1].atm;
}
/** Smile of the maturity nearest to `days` (within a factor of 1.6). */
export function nearestSmile(rows: readonly { days: number; smile: [number, number, number] | null; tenor?: string }[], days: number) {
  let best: (typeof rows)[number] | null = null, gap = Math.log(1.6);
  for (const r of rows) { const g = Math.abs(Math.log(r.days / Math.max(1, days))); if (r.smile && g < gap) { best = r; gap = g; } }
  return best;
}

export interface GkResult { price: number; pctBase: number; pips: number; delta: number; gamma: number; vega: number; theta: number; rho: number }
/** Garman-Kohlhagen: price in quote currency per unit of base; delta is spot delta (of the base amount), gamma per 1% of
 *  spot, vega per vol point, theta per day, rho per 1% of the quote rate. Rates as growth factors of the period. */
export function garmanKohlhagen(o: { call: boolean; spot: number; strike: number; vol: number; t: number; dfBase: number; dfQuote: number; pip: number }): GkResult {
  const { call, spot, strike: k, vol, t, dfBase, dfQuote, pip } = o;
  const f = (spot * dfBase) / dfQuote;
  if (t <= 0 || vol <= 0) {
    const p = dfQuote * Math.max(0, call ? f - k : k - f);
    return { price: p, pctBase: (p / spot) * 100, pips: p * pip, delta: f > k === call ? (call ? 1 : -1) * dfBase : 0, gamma: 0, vega: 0, theta: 0, rho: 0 };
  }
  const s = vol * Math.sqrt(t), d1 = Math.log(f / k) / s + s / 2, d2 = d1 - s;
  const n = Math.exp(-(d1 * d1) / 2) / Math.sqrt(2 * Math.PI);
  const price = call ? dfQuote * (f * cdf(d1) - k * cdf(d2)) : dfQuote * (k * cdf(-d2) - f * cdf(-d1));
  const rq = -Math.log(dfQuote) / t, rb = -Math.log(dfBase) / t;
  const theta = (-(spot * dfBase * n * vol) / (2 * Math.sqrt(t)) + (call ? rb * spot * dfBase * cdf(d1) - rq * k * dfQuote * cdf(d2) : rq * k * dfQuote * cdf(-d2) - rb * spot * dfBase * cdf(-d1))) / 365;
  return { price, pctBase: (price / spot) * 100, pips: price * pip, delta: dfBase * (call ? cdf(d1) : cdf(d1) - 1), gamma: ((dfBase * n) / (spot * s)) * spot * 0.01, vega: spot * dfBase * n * Math.sqrt(t) * 0.01,
           theta, rho: (call ? 1 : -1) * k * t * dfQuote * cdf(call ? d2 : -d2) * 0.01 };
}
/** Strike of a spot delta ("25d" call = 0.25). */
export function strikeOfDelta(o: { call: boolean; delta: number; spot: number; vol: number; t: number; dfBase: number; dfQuote: number }): number {
  const f = (o.spot * o.dfBase) / o.dfQuote, s = o.vol * Math.sqrt(o.t);
  const d1 = o.call ? invCdf(Math.min(0.999, o.delta / o.dfBase)) : -invCdf(Math.min(0.999, o.delta / o.dfBase));
  return f * Math.exp(-d1 * s + (s * s) / 2);
}

// ------------------------------------------------------------------ FXFM's probability calculator

export type Scenario = "touch" | "between" | "above" | "below" | "gain" | "loss";
export interface CalcInput { scenario: Scenario; spot: number; level1: number | null; level2: number | null; pct: number | null; f1: number; f2: number; vol: number; t1: number; t2: number; smile?: [number, number, number] | null;
  /** The period already past (start before today): daily highs and lows to look the level up in. */ past?: { hi: number; lo: number } | null }
/** Level that a gain / loss percentage means, from today's spot. */
export const pctLevel = (spot: number, scenario: Scenario, pct: number) => spot * (1 + ((scenario === "loss" ? -1 : 1) * pct) / 100);
/** Probability of a calculator row, or null when it has no meaning (dates or levels missing or out of order). */
export function scenarioProbability(x: CalcInput): number | null {
  if (!(x.spot > 0) || !(x.vol > 0) || !Number.isFinite(x.t2) || x.t2 < 0 || x.t1 > x.t2) return null;
  const d: Dist = { f: x.f2, vol: x.vol, t: x.t2, smile: x.smile ?? null };
  if (x.scenario === "between") {
    if (!(x.level1! > 0) || !(x.level2! > 0) || x.level1 === x.level2) return null;
    const lo = Math.min(x.level1!, x.level2!), hi = Math.max(x.level1!, x.level2!);
    return Math.max(0, probAbove(d, lo) - probAbove(d, hi));
  }
  const level = x.scenario === "gain" || x.scenario === "loss" ? (x.pct == null || x.pct < 0 || (x.scenario === "loss" && x.pct >= 100) ? null : pctLevel(x.spot, x.scenario, x.pct)) : x.level1;
  if (level == null || !(level > 0)) return null;
  if (x.scenario === "above") return probAbove(d, level);
  if (x.scenario === "below") return 1 - probAbove(d, level);
  // touch, gain and loss: the level reached at some moment of the period
  if (x.past && (x.past.hi >= level && x.past.lo <= level)) return 1;
  return forwardTouch(x.spot, level, x.f1, x.f2, x.vol, Math.max(0, x.t1), x.t2);
}

/** Quarter-ends and year-ends of FXFM's table with the usual tenors, in date order ("Q4 26", "2027"). */
export function horizonRows(today: Date, cal: Cal = null, spot: Date = addBiz(nextBiz(today, cal), 2, cal)): { label: string; date: Date; kind: "tenor" | "period" }[] {
  const out: { label: string; date: Date; kind: "tenor" | "period" }[] = ["1W", "1M", "2M", "3M", "6M", "9M", "1Y", "2Y"].map((x) => ({ label: x, date: tenorDate(x, spot, today, cal), kind: "tenor" as const }));
  const y = today.getFullYear(), q = Math.floor(today.getMonth() / 3);
  for (let i = 0; i < 4; i++) {
    const end = new Date(y, (q + i + 1) * 3, 0, 12);
    out.push({ label: `Q${Math.floor(end.getMonth() / 3) + 1} ${String(end.getFullYear()).slice(-2)}`, date: end, kind: "period" });
  }
  const y0 = new Date(y, (q + 4) * 3, 0).getFullYear();
  for (let i = 0; i < 3; i++) out.push({ label: String(y0 + i), date: new Date(y0 + i, 11, 31, 12), kind: "period" });
  return out.sort((a, b) => a.date.getTime() - b.date.getTime());
}

/** Forward at a number of days from the worker's knots [[days, forward, source]]: linear between them; null beyond the last one. */
export function knotForward(knots: readonly (readonly [number, number, string])[], spot: number, days: number): { f: number; src: string } | null {
  if (!knots.length || days < 0 || days > knots[knots.length - 1][0] + 40) return null;
  let p: readonly [number, number, string] = [0, spot, knots[0][2]];
  for (const k of knots) {
    if (days <= k[0]) return { f: p[1] + ((k[1] - p[1]) * (days - p[0])) / (k[0] - p[0] || 1), src: k[2] };
    p = k;
  }
  return { f: p[1], src: p[2] };
}

/** An amount typed by hand in either convention: "1,000,000", "1.000.000,50", "2500.75", "10m", "250k". */
export function parseAmount(raw: string): number | null {
  const m = /^([+-]?[\d.,\s]+)([kmb])?$/i.exec(raw.trim());
  if (!m) return null;
  let x = m[1].replace(/\s/g, "");
  const dot = x.lastIndexOf("."), com = x.lastIndexOf(",");
  if (dot >= 0 && com >= 0) x = dot > com ? x.replace(/,/g, "") : x.replace(/\./g, "").replace(",", ".");
  else if (com >= 0) x = /^[+-]?\d{1,3}(,\d{3})+$/.test(x) ? x.replace(/,/g, "") : x.replace(",", ".");
  else if (/^[+-]?\d{1,3}(\.\d{3}){2,}$/.test(x)) x = x.replace(/\./g, "");
  const n = Number(x), mult = m[2] ? ({ k: 1e3, m: 1e6, b: 1e9 } as Record<string, number>)[m[2].toLowerCase()] : 1;
  return x && Number.isFinite(n) ? n * mult : null;
}
