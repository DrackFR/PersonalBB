// Trading hours of the exchanges the terminal quotes but the worker's /api/markets/hours does not cover (it has B3 and NYSE):
// regular sessions in local time (time zones from Intl), with full-day holidays where the rules are simple enough to compute;
// the others say so ("holidays not modelled"). Half days, lunch changes and special closures are not modelled anywhere.
// Pure (tests/worldhours.test.ts); markets.ts turns it into the header's state.

export type WorldMarket = "LSE" | "XETRA" | "EURONEXT" | "MILAN" | "BME" | "SIX" | "STO" | "CPH" | "HEL" | "OSLO" | "TSE" | "HKEX" | "CHINA" | "KRX" | "TWSE"
  | "SGX" | "ASX" | "NSE" | "TSX" | "FX" | "CME";

interface Exchange {
  /** Short name in the pill and the header. */
  label: string;
  tz: string;
  /** Local sessions, minutes from midnight. */
  sessions: [number, number][];
  /** Full-day holidays of a year, "MM-DD"; null = not modelled. */
  holidays: ((year: number) => Set<string>) | null;
}

export interface WorldState { market: string; open: boolean; closes_at?: string; opens_at?: string | null; reason?: string; /** full-day holidays are known */ holidays: boolean }

const hm = (h: number, m = 0) => h * 60 + m;
const key = (m: number, d: number) => `${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
const utc = (y: number, m: number, d: number) => new Date(Date.UTC(y, m - 1, d));
const keyOf = (d: Date) => key(d.getUTCMonth() + 1, d.getUTCDate());
const addDays = (d: Date, n: number) => new Date(d.getTime() + n * 86400_000);
/** Easter Sunday (Gregorian, anonymous algorithm). */
export function easter(y: number): Date {
  const a = y % 19, b = Math.floor(y / 100), c = y % 100, d = Math.floor(b / 4), e = b % 4, f = Math.floor((b + 8) / 25), g = Math.floor((b - f + 1) / 3),
    h = (19 * a + b - d - g + 15) % 30, i = Math.floor(c / 4), k = c % 4, l = (32 + 2 * e + 2 * i - h - k) % 7, m = Math.floor((a + 11 * h + 22 * l) / 451);
  const month = Math.floor((h + l - 7 * m + 114) / 31), day = ((h + l - 7 * m + 114) % 31) + 1;
  return utc(y, month, day);
}
/** n-th weekday (0 = Sunday) of a month; n = -1: the last. */
function nth(y: number, m: number, wd: number, n: number): Date {
  if (n > 0) {
    const first = utc(y, m, 1);
    return addDays(first, ((wd - first.getUTCDay() + 7) % 7) + 7 * (n - 1));
  }
  const last = addDays(utc(y, m + 1, 1), -1);
  return addDays(last, -((last.getUTCDay() - wd + 7) % 7));
}
const goodFriday = (y: number) => addDays(easter(y), -2), easterMonday = (y: number) => addDays(easter(y), 1);
const set = (...days: Date[]) => new Set(days.map(keyOf));
/** Fixed holidays moved to the next free weekday when they fall on a weekend (UK, Canada, Australia). */
function substituted(days: Date[]): Date[] {
  const out: Date[] = [];
  const taken = new Set<string>();
  for (const d of days) {
    let x = d;
    while (x.getUTCDay() === 0 || x.getUTCDay() === 6 || taken.has(x.toISOString())) x = addDays(x, 1);
    taken.add(x.toISOString());
    out.push(x);
  }
  return out;
}

const LONDON = (y: number) => set(...substituted([utc(y, 1, 1)]), goodFriday(y), easterMonday(y), nth(y, 5, 1, 1), nth(y, 5, 1, -1), nth(y, 8, 1, -1),
  ...substituted([utc(y, 12, 25), utc(y, 12, 26)]));
const EURO = (y: number) => set(utc(y, 1, 1), goodFriday(y), easterMonday(y), utc(y, 5, 1), utc(y, 12, 25), utc(y, 12, 26));
const GERMANY = (y: number) => new Set([...EURO(y), "12-24", "12-31"]);
const MILAN = (y: number) => new Set([...EURO(y), "08-15", "12-24", "12-31"]);
const SWISS = (y: number) => new Set([...GERMANY(y), "01-02", "08-01", keyOf(addDays(easter(y), 39)), keyOf(addDays(easter(y), 50))]);
const SWEDEN = (y: number) => new Set([...EURO(y), "01-06", "06-06", "12-24", "12-31", keyOf(addDays(easter(y), 39)), keyOf(addDays(nth(y, 6, 6, 1), midsummer(y)))]);
/** Days from the first Saturday of June to Midsummer Eve, the Friday between 19 and 25 June. */
function midsummer(y: number): number {
  let d = utc(y, 6, 19);
  while (d.getUTCDay() !== 5) d = addDays(d, 1);
  return Math.round((d.getTime() - nth(y, 6, 6, 1).getTime()) / 86400_000);
}
const CANADA = (y: number) => {
  let victoria = utc(y, 5, 24);
  while (victoria.getUTCDay() !== 1) victoria = addDays(victoria, -1);
  return set(...substituted([utc(y, 1, 1)]), nth(y, 2, 1, 3), goodFriday(y), victoria, ...substituted([utc(y, 7, 1)]), nth(y, 8, 1, 1), nth(y, 9, 1, 1),
    nth(y, 10, 1, 2), ...substituted([utc(y, 12, 25), utc(y, 12, 26)]));
};
const AUSTRALIA = (y: number) => set(...substituted([utc(y, 1, 1)]), ...substituted([utc(y, 1, 26)]), goodFriday(y), easterMonday(y), utc(y, 4, 25), nth(y, 6, 1, 2),
  ...substituted([utc(y, 12, 25), utc(y, 12, 26)]));
const JAPAN = (y: number) => {
  const vernal = Math.floor(20.8431 + 0.242194 * (y - 1980) - Math.floor((y - 1980) / 4));
  const autumn = Math.floor(23.2488 + 0.242194 * (y - 1980) - Math.floor((y - 1980) / 4));
  const national = [utc(y, 1, 1), nth(y, 1, 1, 2), utc(y, 2, 11), utc(y, 2, 23), utc(y, 3, vernal), utc(y, 4, 29), utc(y, 5, 3), utc(y, 5, 4), utc(y, 5, 5), nth(y, 7, 1, 3),
    utc(y, 8, 11), nth(y, 9, 1, 3), utc(y, 9, autumn), nth(y, 10, 1, 2), utc(y, 11, 3), utc(y, 11, 23)];
  const out = new Set(national.map(keyOf));
  for (const d of national) { // a Sunday holiday moves to the next day that is not one
    if (d.getUTCDay() !== 0) continue;
    let x = addDays(d, 1);
    while (out.has(keyOf(x))) x = addDays(x, 1);
    out.add(keyOf(x));
  }
  // a day between two holidays is one (Respect-for-the-Aged Day and the equinox)
  const eq = utc(y, 9, autumn);
  if (out.has(keyOf(addDays(eq, -2)))) out.add(keyOf(addDays(eq, -1)));
  for (const k of ["01-02", "01-03", "12-31"]) out.add(k);
  return out;
};

const EX: Record<Exclude<WorldMarket, "FX" | "CME">, Exchange> = {
  LSE: { label: "LSE", tz: "Europe/London", sessions: [[hm(8), hm(16, 30)]], holidays: LONDON },
  XETRA: { label: "XETRA", tz: "Europe/Berlin", sessions: [[hm(9), hm(17, 30)]], holidays: GERMANY },
  EURONEXT: { label: "Euronext", tz: "Europe/Paris", sessions: [[hm(9), hm(17, 30)]], holidays: EURO },
  MILAN: { label: "Milan", tz: "Europe/Rome", sessions: [[hm(9), hm(17, 30)]], holidays: MILAN },
  BME: { label: "Madrid", tz: "Europe/Madrid", sessions: [[hm(9), hm(17, 30)]], holidays: EURO },
  SIX: { label: "SIX", tz: "Europe/Zurich", sessions: [[hm(9), hm(17, 30)]], holidays: SWISS },
  STO: { label: "Stockholm", tz: "Europe/Stockholm", sessions: [[hm(9), hm(17, 30)]], holidays: SWEDEN },
  CPH: { label: "Copenhagen", tz: "Europe/Copenhagen", sessions: [[hm(9), hm(17)]], holidays: null },
  HEL: { label: "Helsinki", tz: "Europe/Helsinki", sessions: [[hm(10), hm(18, 30)]], holidays: null },
  OSLO: { label: "Oslo", tz: "Europe/Oslo", sessions: [[hm(9), hm(16, 20)]], holidays: null },
  TSE: { label: "TSE", tz: "Asia/Tokyo", sessions: [[hm(9), hm(11, 30)], [hm(12, 30), hm(15, 30)]], holidays: JAPAN },
  HKEX: { label: "HKEX", tz: "Asia/Hong_Kong", sessions: [[hm(9, 30), hm(12)], [hm(13), hm(16)]], holidays: null },
  CHINA: { label: "China", tz: "Asia/Shanghai", sessions: [[hm(9, 30), hm(11, 30)], [hm(13), hm(15)]], holidays: null },
  KRX: { label: "KRX", tz: "Asia/Seoul", sessions: [[hm(9), hm(15, 30)]], holidays: null },
  TWSE: { label: "TWSE", tz: "Asia/Taipei", sessions: [[hm(9), hm(13, 30)]], holidays: null },
  SGX: { label: "SGX", tz: "Asia/Singapore", sessions: [[hm(9), hm(12)], [hm(13), hm(17)]], holidays: null },
  ASX: { label: "ASX", tz: "Australia/Sydney", sessions: [[hm(10), hm(16)]], holidays: AUSTRALIA },
  NSE: { label: "NSE", tz: "Asia/Kolkata", sessions: [[hm(9, 15), hm(15, 30)]], holidays: null },
  TSX: { label: "TSX", tz: "America/Toronto", sessions: [[hm(9, 30), hm(16)]], holidays: CANADA },
};

/** Yahoo exchange suffix -> exchange (the suffixes without one here have no state). */
const SUFFIX: Record<string, WorldMarket> = { L: "LSE", IL: "LSE", DE: "XETRA", PA: "EURONEXT", AS: "EURONEXT", BR: "EURONEXT", LS: "EURONEXT", MI: "MILAN", MC: "BME", SW: "SIX",
  ST: "STO", CO: "CPH", HE: "HEL", OL: "OSLO", T: "TSE", HK: "HKEX", SS: "CHINA", SZ: "CHINA", KS: "KRX", KQ: "KRX", TW: "TWSE", TWO: "TWSE", SI: "SGX", AX: "ASX",
  NS: "NSE", BO: "NSE", TO: "TSX", V: "TSX" };
/** Yahoo indices (without the ^) -> exchange; the American and Brazilian ones are the worker's own markets. */
const INDEX: Record<string, WorldMarket | "NYSE" | "B3"> = { N225: "TSE", TOPX: "TSE", FTSE: "LSE", FTMC: "LSE", GDAXI: "XETRA", MDAXI: "XETRA", STOXX50E: "XETRA", STOXX: "XETRA", FCHI: "EURONEXT", AEX: "EURONEXT",
  BFX: "EURONEXT", IBEX: "BME", SSMI: "SIX", OMX: "STO", HSI: "HKEX", HSCE: "HKEX", KS11: "KRX", TWII: "TWSE", STI: "SGX", AXJO: "ASX", AORD: "ASX", NSEI: "NSE", BSESN: "NSE", GSPTSE: "TSX",
  GSPC: "NYSE", IXIC: "NYSE", DJI: "NYSE", NDX: "NYSE", RUT: "NYSE", VIX: "NYSE", SOX: "NYSE", NYA: "NYSE", BVSP: "B3" };
/** Roots that trade on CME Globex almost round the clock (CME, CBOT rates, NYMEX, COMEX); the ags and ICE do not. */
const GLOBEX = new Set(["CL", "NG", "RB", "HO", "BZ", "GC", "SI", "HG", "PL", "PA", "MGC", "MCL", "ES", "NQ", "YM", "RTY", "MES", "MNQ", "MYM", "M2K", "ZB", "ZN", "ZF", "ZT", "UB", "TN", "6E", "6J",
  "6B", "6A", "6C", "6S", "6N", "6M", "6L", "BTC", "ETH", "MBT"]);

/** The exchange of a Yahoo id ("SAP.DE.YF", "IDX_N225.YF", "EURUSD_X.YF", "CL_F.YF"); null: unknown. */
export function worldMarketOf(id: string): WorldMarket | "NYSE" | "B3" | null {
  if (!id.endsWith(".YF")) return null;
  const s = id.slice(0, -3);
  if (s.startsWith("IDX_")) return INDEX[s.slice(4)] ?? null;
  if (s.endsWith("_X")) return "FX";
  if (s.endsWith("_F")) return GLOBEX.has(s.slice(0, -2)) ? "CME" : null;
  const dot = s.lastIndexOf(".");
  if (dot < 0) return null;
  const sfx = s.slice(dot + 1);
  return sfx === "SA" ? "B3" : SUFFIX[sfx] ?? null;
}

export const isWorldMarket = (m: string): m is WorldMarket => m === "FX" || m === "CME" || m in EX;
export const worldLabel = (m: WorldMarket): string => (m === "FX" ? "FX" : m === "CME" ? "CME" : EX[m].label);

// ------------------------------------------------------------------------------------------------------------ the clock
interface Local { y: number; m: number; d: number; wd: number; min: number }
const fmts = new Map<string, Intl.DateTimeFormat>();
function fmtOf(tz: string): Intl.DateTimeFormat {
  let f = fmts.get(tz);
  if (!f) fmts.set(tz, f = new Intl.DateTimeFormat("en-US", { timeZone: tz, hourCycle: "h23", year: "numeric", month: "numeric", day: "numeric", hour: "numeric", minute: "numeric" }));
  return f;
}
export function localTime(tz: string, at: Date): Local {
  const p = Object.fromEntries(fmtOf(tz).formatToParts(at).map((x) => [x.type, Number(x.value)])) as Record<string, number>;
  return { y: p.year, m: p.month, d: p.day, wd: utc(p.year, p.month, p.day).getUTCDay(), min: p.hour * 60 + p.minute };
}
/** The instant of a local wall-clock time. */
export function instant(tz: string, y: number, m: number, d: number, min: number): Date {
  const want = Date.UTC(y, m - 1, d, 0, min);
  let at = want;
  for (let i = 0; i < 3; i++) {
    const l = localTime(tz, new Date(at));
    const diff = want - Date.UTC(l.y, l.m - 1, l.d, 0, l.min);
    if (!diff) break;
    at += diff;
  }
  return new Date(at);
}

function fxState(m: "FX" | "CME", now: Date): WorldState {
  // New York: Sunday 17:00 (FX) / 18:00 (Globex) to Friday 17:00; Globex rests 17:00-18:00 every day.
  const tz = "America/New_York", openAt = m === "FX" ? hm(17) : hm(18), end = hm(17);
  const l = localTime(tz, now);
  const day = (n: number) => { const x = addDays(utc(l.y, l.m, l.d), n); return [x.getUTCFullYear(), x.getUTCMonth() + 1, x.getUTCDate()] as const; };
  const at = (n: number, min: number) => instant(tz, ...day(n), min).toISOString();
  const base = { market: worldLabel(m), holidays: false };
  if (l.wd === 6 || (l.wd === 0 && l.min < openAt) || (l.wd === 5 && l.min >= end)) {
    return { ...base, open: false, reason: "weekend", opens_at: at((7 - l.wd) % 7, openAt) };
  }
  if (m === "CME" && l.wd >= 1 && l.wd <= 4 && l.min >= end && l.min < openAt) return { ...base, open: false, reason: "after", opens_at: at(0, openAt) };
  if (m === "FX") return { ...base, open: true, closes_at: at(5 - l.wd, end) };
  return { ...base, open: true, closes_at: at(l.min < end && l.wd !== 0 ? 0 : 1, end) };
}

/** Whether a market is open at `now`, and when it next changes. */
export function worldState(m: WorldMarket, now: Date): WorldState {
  if (m === "FX" || m === "CME") return fxState(m, now);
  const ex = EX[m];
  const l = localTime(ex.tz, now);
  const trading = (d: Date) => d.getUTCDay() !== 0 && d.getUTCDay() !== 6 && !ex.holidays?.(d.getUTCFullYear()).has(keyOf(d));
  const today = utc(l.y, l.m, l.d), on = trading(today);
  const at = (d: Date, min: number) => instant(ex.tz, d.getUTCFullYear(), d.getUTCMonth() + 1, d.getUTCDate(), min).toISOString();
  const base = { market: ex.label, holidays: !!ex.holidays };
  const cur = on ? ex.sessions.find(([a, b]) => l.min >= a && l.min < b) : undefined;
  if (cur) return { ...base, open: true, closes_at: at(today, cur[1]) };
  const later = on ? ex.sessions.find(([a]) => l.min < a) : undefined;
  const reason = !on ? (l.wd === 0 || l.wd === 6 ? "weekend" : "holiday") : later ? (later === ex.sessions[0] ? "before" : "break") : "after";
  if (later) return { ...base, open: false, reason, opens_at: at(today, later[0]) };
  for (let i = 1; i < 16; i++) {
    const d = addDays(today, i);
    if (trading(d)) return { ...base, open: false, reason, opens_at: at(d, ex.sessions[0][0]) };
  }
  return { ...base, open: false, reason, opens_at: null };
}
