// CGRID — chart grid: one page of mini price charts (5 x 3 by default) for a W list, the members of a B3 index or
// typed tickers, as the launchpad "Chart Grid" component: Source / list / Go / <Prev n /N Next> toolbar, period
// buttons and a bar-size dropdown, then per cell the ticker, an "MAvgs" (50/200) toggle, T=last chg %chg, a filled
// area chart with a right-hand axis and a last-price tag, and a two-row time axis.
import { api, qs } from "../api";
import { register, withMarket } from "../command";
import { date, num, signClass, t } from "../format";
import { openMenu } from "../menus";
import { load, save, settings } from "../state";
import { el, emptyState, fill, showError, sourceBadge } from "../ui";
import { cutoff } from "./charts";
import { mainListName, resolveListId, watchListTickers } from "./launchpad";
import "./chartgrid.css";

const PERIODS = ["1D", "3D", "1M", "6M", "YTD", "1Y", "5Y"];
const INTRADAY = new Set(["1D", "3D"]);
const DAILY_FREQS: [tail: string, pt: string, en: string][] = [["DAILY", "Diário", "Daily"], ["WEEKLY", "Semanal", "Weekly"], ["MONTHLY", "Mensal", "Monthly"]];
const INTRA_FREQS: [tail: string, api: string, label: string][] = [
  ["1MIN", "1m", "1 Min"], ["5MIN", "5m", "5 Min"], ["15MIN", "15m", "15 Min"], ["30MIN", "30m", "30 Min"], ["1H", "1h", "1 Hr"],
];
const DEF_INTRA: Record<string, string> = { "1D": "5MIN", "3D": "15MIN" };
const FREQ_TAILS = new Set([...DAILY_FREQS.map((f) => f[0]), ...INTRA_FREQS.map((f) => f[0])]);
/** B3 index codes served by MEMB (members.py INDEXES) and their common spellings. */
const B3_INDEXES = ["IBOV", "IBXX", "IBXL", "IBRA", "SMLL", "MLCX", "IDIV", "IVBX", "IGCX", "IGCT", "IGNM", "ITAG", "ICO2", "ISEE",
  "IFNC", "IMAT", "INDX", "ICON", "IEEX", "UTIL", "IMOB", "IFIX", "AGFS", "BDRX"];
const IDX_ALIASES: Record<string, string> = { IBOVESPA: "IBOV", IBRX: "IBXX", IBRX100: "IBXX", IBX100: "IBXX", IBRX50: "IBXL", IBX50: "IBXL",
  SMALL: "SMLL", SMALLCAP: "SMLL", ISE: "ISEE", IEE: "IEEX", IGC: "IGCX", IAGRO: "AGFS" };
const PAGE_MAX = 15;
const MIN_CELL_W = 150, MIN_CELL_H = 100;
const MA_LENS = [50, 200];
const MA_COLORS = ["#ffd23d", "#e05cff"]; // 50 / 200 bars
/** Years of daily history per bar size: the 5Y window plus the 200-bar MA's warm-up (200 weeks ~ 4 years);
 *  Monthly asks for the whole history (200 months is more than any trim would keep). */
const DAILY_YEARS: Record<string, number | null> = { DAILY: 6, WEEKLY: 10, MONTHLY: null };
const INTRA_MIN: Record<string, number> = { "1MIN": 1, "5MIN": 5, "15MIN": 15, "30MIN": 30, "1H": 60 };

interface Prefs { period: string; freq: string; ma: boolean }
const prefs = (): Prefs => ({ period: "6M", freq: "DAILY", ma: false, ...load<Partial<Prefs>>("pbb.cgrid", {}) });

type Kind = "list" | "index" | "tickers";
interface Source { kind: Kind; key: string; tickers: string[] }

// ------------------------------------------------------------------ W lists (launchpad.ts owns names, storage and renames)
/** Current display name of the W list that '@name' answers to — PRINCIPAL, the main list's display name, a named
 *  list or a name a list was renamed from in W — or null when no list does. */
function listName(name: string): string | null {
  const id = resolveListId(name);
  return id == null ? null : id === "PRINCIPAL" ? mainListName() : id; // PRINCIPAL = the main list's internal id
}
/** Display names of every W list, main list first (the Source dropdown). */
const listNames = () => [mainListName(), ...Object.keys(load<Record<string, string[]>>("pbb.lists", {}))];

function parseTickers(tokens: string[]): string[] {
  const out: string[] = [];
  for (let i = 0; i < tokens.length; i++) {
    const [id, used] = withMarket(tokens[i].toUpperCase(), tokens[i + 1]?.toUpperCase());
    out.push(id);
    i += used;
  }
  return [...new Set(out)];
}
const indexCode = (s: string) => {
  const c = IDX_ALIASES[s] ?? s;
  return B3_INDEXES.includes(c) ? c : undefined;
};

/** Source + view options from the command tails: [@LIST | INDEX | TICKER…] [period] [bar size] [MA|NOMA]. */
function parseTails(tails: string[]): { src: Source; period: string; freq: string; ma: boolean } {
  const p = prefs();
  let period = p.period, freq = p.freq, ma = p.ma, explicitFreq = false;
  const rest: string[] = [];
  for (const x of tails) {
    if (PERIODS.includes(x)) period = x;
    else if (FREQ_TAILS.has(x)) { freq = x; explicitFreq = true; }
    else if (x === "MA") ma = true;
    else if (x === "NOMA") ma = false;
    else rest.push(x);
  }
  const intra = INTRADAY.has(period);
  const freqIsIntra = INTRA_FREQS.some((f) => f[0] === freq);
  if (intra && !freqIsIntra) freq = DEF_INTRA[period];
  if (!intra && freqIsIntra) freq = "DAILY";
  if (intra && !explicitFreq && p.period !== period) freq = DEF_INTRA[period];
  let src: Source;
  if (rest[0]?.startsWith("@")) {
    // A saved '@OLD' follows the W rename to the list's current name; an unknown name stays as typed (empty state).
    const typed = rest[0].slice(1).toUpperCase() || mainListName();
    const key = listName(typed) ?? typed;
    src = { kind: "list", key, tickers: watchListTickers(key) };
  } else if (rest.length === 1 && indexCode(rest[0])) {
    src = { kind: "index", key: indexCode(rest[0])!, tickers: [] };
  } else if (rest.length) {
    const tk = parseTickers(rest);
    src = { kind: "tickers", key: tk.join(" "), tickers: tk };
  } else {
    src = { kind: "list", key: mainListName(), tickers: watchListTickers(mainListName()) };
  }
  return { src, period, freq, ma };
}
const srcTails = (s: Source) => (s.kind === "list" ? (s.key === mainListName() ? [] : [`@${s.key}`]) : s.kind === "index" ? [s.key] : s.tickers);

// ------------------------------------------------------------------ data (cached per panel, at most 4 requests at a time)
interface Series {
  id: string; name: string | null; intraday: boolean;
  /** ms since epoch; daily = UTC midnight of the bar date, intraday = shifted so UTC getters read the display time zone */
  t: number[]; c: number[]; src: string[]; ingested: string | null; err?: string;
}
interface Entry { at: number; ttl: number; p: Promise<Series> }
const caches = new Map<number, Map<string, Entry>>();
const renders = new Map<number, number>();
const indexCache = new Map<string, { at: number; p: Promise<{ tickers: string[]; date: string | null; name: string; source: string }> }>();

function tzOffsetMs(tz: string, at: number): number {
  try {
    const p = Object.fromEntries(new Intl.DateTimeFormat("en-US", { timeZone: tz, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", second: "2-digit" }).formatToParts(new Date(at)).map((x) => [x.type, x.value]));
    return Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute, +p.second) - Math.floor(at / 1000) * 1000;
  } catch {
    return 0;
  }
}

/** Cache / fetch mode: daily `D:<years>` (`D:all` = no trim) sized by the bar size, or intraday `I:<bar>:<range>`. */
function modeOf(id: string, period: string, freq: string, ma: boolean): string {
  if (!INTRADAY.has(period)) return `D:${DAILY_YEARS[freq] ?? "all"}`;
  if (!ma) return `I:${freq}:5d`;
  // MAvgs on: enough sessions before the 1- or 3-session window for the 200-bar MA. Sessions each range holds:
  // 5d = 5 (brapi and Tiingo count sessions, crypto 5 x 24 h), 1mo ~ 20, 3mo ~ 60 (holidays aside).
  const perSession = /\.(CRYPTO|CR)$/.test(id) ? 1440 : 390; // minutes: 24 h crypto, 6.5 h US (B3 ~7 h)
  const need = (period === "1D" ? 1 : 3) + Math.ceil((200 * (INTRA_MIN[freq] ?? 5)) / perSession);
  return `I:${freq}:${need <= 5 ? "5d" : need <= 20 ? "1mo" : "3mo"}`;
}

const abortError = () => new DOMException("aborted", "AbortError");

async function fetchSeries(id: string, mode: string, signal: AbortSignal): Promise<Series> {
  if (mode.startsWith("D:")) {
    const years = mode.slice(2);
    const d = await api(`/api/prices/${encodeURIComponent(id)}${years === "all" ? "" : `?years=${years}`}`, { signal });
    // api() turns a body cut short by an abort into {error}: never cache that as "no prices".
    if (signal.aborted) throw abortError();
    const bars = (d.bars ?? []).filter((b: any) => b.close != null && b.date);
    return {
      id, name: d.security?.name ?? null, intraday: false,
      t: bars.map((b: any) => Date.parse(`${String(b.date).slice(0, 10)}T00:00:00Z`)), c: bars.map((b: any) => +b.close),
      src: d.sources ?? [], ingested: d.ingested_at ?? null,
      err: bars.length ? undefined : (d.errors?.[0] ?? t("sem preços", "no prices")),
    };
  }
  const [, bar, range] = mode.split(":");
  const iv = INTRA_FREQS.find((f) => f[0] === bar)?.[1] ?? "5m";
  const url = (r: string) => `/api/bars/${encodeURIComponent(id)}?${qs({ interval: iv, range: r })}`;
  let d: any;
  try {
    d = await api(url(range), { signal });
  } catch (e) {
    // A longer range (MA warm-up) refused upstream: show the window anyway — the cell then marks the MA it lacks.
    if (range === "5d" || signal.aborted || (e as Error)?.name === "AbortError") throw e;
    d = await api(url("5d"), { signal });
  }
  if (signal.aborted) throw abortError();
  const bars = (d.bars ?? []).filter((b: any) => b.close != null && b.time != null);
  const off = bars.length ? tzOffsetMs(settings.tz, bars[bars.length - 1].time * 1000) : 0;
  return {
    id, name: null, intraday: true,
    t: bars.map((b: any) => b.time * 1000 + off), c: bars.map((b: any) => +b.close),
    src: d.source ? [d.source + (d.note ? ` (${d.note})` : "")] : [], ingested: d.fetched_at ? new Date(d.fetched_at * 1000).toISOString() : null,
    err: bars.length ? undefined : t("sem barras intraday", "no intraday bars"),
  };
}

function getSeries(panel: number, id: string, mode: string, signal: AbortSignal): Promise<Series> {
  let cache = caches.get(panel);
  if (!cache) caches.set(panel, (cache = new Map()));
  const key = `${mode}|${id}`;
  const hit = cache.get(key);
  if (hit && Date.now() - hit.at < hit.ttl) return hit.p;
  const p = fetchSeries(id, mode, signal);
  const entry: Entry = { at: Date.now(), ttl: mode.startsWith("D:") ? 5 * 60_000 : 60_000, p };
  cache.set(key, entry);
  p.catch(() => { if (cache!.get(key) === entry) cache!.delete(key); }); // failures and aborts are retried next time
  if (cache.size > 160) cache.delete(cache.keys().next().value!);
  return p;
}

function indexMembers(code: string) {
  const hit = indexCache.get(code);
  if (hit && Date.now() - hit.at < 30 * 60_000) return hit.p;
  // Shared by every render and panel, so not tied to one render's signal: a re-render while the portfolio loads
  // (period click, Go) awaits the same request instead of a cancelled one.
  const p = api(`/api/members/${code}`).then((d: any) => ({
    tickers: (d.rows ?? []).map((r: any) => String(r.ticker)).filter(Boolean) as string[], date: d.date ?? null, name: d.name ?? code, source: d.source ?? "B3",
  }));
  indexCache.set(code, { at: Date.now(), p });
  p.catch(() => indexCache.delete(code));
  return p;
}

/** Run tasks with at most `n` in flight; stops starting new ones once `signal` aborts. */
function pool(tasks: (() => Promise<void>)[], n: number, signal: AbortSignal) {
  let i = 0;
  const next = (): Promise<void> | undefined => {
    if (signal.aborted || i >= tasks.length) return;
    const task = tasks[i++];
    return task().catch(() => undefined).then(() => next());
  };
  for (let k = 0; k < n; k++) next();
}

// ------------------------------------------------------------------ series maths
function sma(c: number[], n: number): (number | null)[] {
  const out: (number | null)[] = new Array(c.length).fill(null);
  let s = 0;
  for (let i = 0; i < c.length; i++) {
    s += c[i];
    if (i >= n) s -= c[i - n];
    if (i >= n - 1) out[i] = s / n;
  }
  return out;
}

/** Weekly (Monday-start) or monthly bars: the last close of each group, dated at its last bar. */
function resampleTC(ts: number[], cs: number[], freq: string): [number[], number[]] {
  const key = (x: number) => {
    const d = new Date(x);
    if (freq === "MONTHLY") return d.getUTCFullYear() * 12 + d.getUTCMonth();
    return Math.floor((x / 864e5 + 3) / 7); // epoch day 0 was a Thursday: +3 puts week boundaries on Mondays
  };
  const t: number[] = [], c: number[] = [];
  let last: number | null = null;
  ts.forEach((x, i) => {
    const k = key(x);
    if (k === last) { t[t.length - 1] = x; c[c.length - 1] = cs[i]; }
    else { t.push(x); c.push(cs[i]); last = k; }
  });
  return [t, c];
}

interface Win {
  t: number[]; c: number[]; ma: [(number | null)[], (number | null)[]]; last: number; chg: number | null; pct: number | null; ret: number | null;
  /** bars loaded at this bar size (window + warm-up), for the MA notes */
  bars: number;
}
const dayKey = (x: number) => Math.floor(x / 864e5);
/** Daily quote from /api/monitor (W's endpoint): the official previous close for the intraday header. */
interface Daily { last: number | null; chg: number | null; date: string | null; name: string | null }

function windowOf(s: Series, period: string, freq: string, ref?: Daily): Win | null {
  if (!s.c.length) return null;
  let t = s.t, c = s.c;
  if (!s.intraday && (freq === "WEEKLY" || freq === "MONTHLY")) [t, c] = resampleTC(t, c, freq);
  const m50 = sma(c, 50), m200 = sma(c, 200);
  let i0: number;
  // Day change: last close against the previous session's close (daily bars, or the last intraday bar of the prior day).
  let prev: number | null = null;
  if (s.intraday) {
    const days = [...new Set(s.t.map(dayKey))];
    const keep = period === "1D" ? 1 : 3;
    const start = days[Math.max(0, days.length - keep)];
    i0 = t.findIndex((x) => dayKey(x) >= start);
    const lastDay = days[days.length - 1];
    // Previous close from the daily series when it is there (the last intraday candle of the prior session is not
    // always the closing-auction price); otherwise that last candle.
    const iso = new Date(lastDay * 864e5).toISOString().slice(0, 10);
    if (ref?.last != null && ref.date && ref.date === iso && ref.chg != null) prev = ref.last - ref.chg;
    else if (ref?.last != null && ref.date && ref.date < iso) prev = ref.last;
    else for (let i = s.t.length - 1; i >= 0; i--) if (dayKey(s.t[i]) < lastDay) { prev = s.c[i]; break; }
  } else {
    const cut = Date.parse(`${cutoff(period)}T00:00:00Z`);
    i0 = t.findIndex((x) => x >= cut);
    prev = s.c.length > 1 ? s.c[s.c.length - 2] : null;
  }
  if (i0 < 0) return null;
  const last = s.c[s.c.length - 1];
  const base = i0 > 0 ? c[i0 - 1] : c[i0];
  return {
    t: t.slice(i0), c: c.slice(i0), ma: [m50.slice(i0), m200.slice(i0)], last,
    chg: prev != null ? last - prev : null, pct: prev ? last / prev - 1 : null, ret: base ? c[c.length - 1] / base - 1 : null,
    bars: c.length,
  };
}

/** Moving averages the history cannot cover from the window's first bar: missing entirely, or drawn only from
 *  a later bar (too little warm-up before the window). Empty when both lines span the whole window. */
function maGaps(w: Win, intraday: boolean): { k: number; from: number | null; note: string }[] {
  const out: { k: number; from: number | null; note: string }[] = [];
  w.ma.forEach((m, k) => {
    const i = m.findIndex((x) => x != null);
    if (i === 0) return;
    const n = MA_LENS[k];
    if (i < 0 || i >= m.length - 1) {
      out.push({ k, from: null, note: t(`MM${n}: histórico insuficiente (${w.bars} barras)`, `MA${n}: not enough history (${w.bars} bars)`) });
      return;
    }
    const d = new Date(w.t[i]);
    const when = date(d.toISOString()) + (intraday ? ` ${pad2(d.getUTCHours())}:${pad2(d.getUTCMinutes())}` : "");
    out.push({ k, from: i, note: t(`MM${n} só a partir de ${when} (histórico curto)`, `MA${n} only from ${when} (short history)`) });
  });
  return out;
}

// ------------------------------------------------------------------ axis helpers
const loc = () => (settings.lang === "en" ? "en-US" : "pt-BR");
const monthFmt = () => new Intl.DateTimeFormat(loc(), { month: "short", timeZone: "UTC" });
const monName = (x: number, f = monthFmt()) => {
  const s = f.format(new Date(x)).replace(".", "");
  return s.charAt(0).toUpperCase() + s.slice(1);
};
const pad2 = (n: number) => String(n).padStart(2, "0");

function niceTicks(lo: number, hi: number, maxN: number): { ticks: number[]; step: number } {
  const span = hi - lo || Math.abs(hi) * 0.02 || 1;
  const raw = span / Math.max(1, maxN);
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw * 0.999) ?? 10 * mag;
  const ticks: number[] = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-9; v += step) ticks.push(+v.toPrecision(12));
  return { ticks, step };
}
const decFor = (step: number) => (step >= 5 ? 0 : step >= 0.01 ? 2 : 4);
const CH = 5.3; // approx. width of one 9px axis character

interface TopTick { i: number; ord: number; label: string }
interface Seg { i: number; label: string }

/** Two-row time axis: fine ticks with grid lines on top (hours / days / weeks / months / years), coarse segments below. */
function timeAxis(ts: number[], intraday: boolean): { top: TopTick[]; bottom: Seg[]; steps: number[] } {
  const n = ts.length;
  const span = (ts[n - 1] - ts[0]) / 864e5;
  const d = (x: number) => new Date(x);
  const mf = monthFmt();
  type K = { key: (x: number) => number; ord: (x: number) => number; label: (x: number) => string };
  const hour: K = { key: (x) => Math.floor(x / 36e5), ord: (x) => d(x).getUTCHours(), label: (x) => `${pad2(d(x).getUTCHours())}:00` };
  const day: K = { key: dayKey, ord: (x) => d(x).getUTCDate(), label: (x) => String(d(x).getUTCDate()) };
  const dayLong: K = { key: dayKey, ord: (x) => d(x).getUTCDate(), label: (x) => (settings.lang === "en" ? `${monName(x, mf)} ${d(x).getUTCDate()}` : `${d(x).getUTCDate()} ${monName(x, mf)}`) };
  const week: K = { key: (x) => Math.floor((x / 864e5 + 3) / 7), ord: (x) => Math.floor((x / 864e5 + 3) / 7), label: (x) => String(d(x).getUTCDate()) };
  const month: K = { key: (x) => d(x).getUTCFullYear() * 12 + d(x).getUTCMonth(), ord: (x) => d(x).getUTCMonth(), label: (x) => monName(x, mf) };
  const year: K = { key: (x) => d(x).getUTCFullYear(), ord: (x) => d(x).getUTCFullYear(), label: (x) => String(d(x).getUTCFullYear()) };
  let top: K, bottom: K | null, steps: number[];
  if (intraday && span < 1.5) [top, bottom, steps] = [hour, dayLong, [1, 2, 3, 4, 6]];
  else if (intraday || span <= 8) [top, bottom, steps] = [day, month, [1, 2]];
  else if (span <= 62) [top, bottom, steps] = [week, month, [1, 2, 4]];
  else if (span <= 800) [top, bottom, steps] = [month, year, [1, 2, 3, 6, 12]];
  else [top, bottom, steps] = [year, null, [1, 2, 5, 10]];
  const tops: TopTick[] = [];
  const segs: Seg[] = [];
  for (let i = 0; i < n; i++) {
    if (i > 0 && top.key(ts[i]) !== top.key(ts[i - 1])) tops.push({ i, ord: top.ord(ts[i]), label: top.label(ts[i]) });
    if (bottom && (i === 0 || bottom.key(ts[i]) !== bottom.key(ts[i - 1]))) segs.push({ i, label: bottom.label(ts[i]) });
  }
  return { top: tops, bottom: segs, steps };
}

let gradSeq = 0;

/** The mini chart: filled area + close line, optional 50/200 moving averages, dotted grid, right axis with a last-price tag. */
function chartSvg(w: Win, W: number, H: number, intraday: boolean, ma: boolean): string {
  const AX_H = 24;               // two label rows under the plot
  const top = 6, bottom = H - AX_H;
  const plotH = bottom - top;
  const vals = [...w.c];
  if (ma) for (const m of w.ma) for (const x of m) if (x != null) vals.push(x);
  let lo = Math.min(...vals), hi = Math.max(...vals);
  const pad = (hi - lo || Math.abs(hi) * 0.02 || 1) * 0.06;
  lo -= pad; hi += pad;
  const { ticks, step } = niceTicks(lo, hi, Math.max(2, Math.floor(plotH / 30)));
  const dec = decFor(step);
  const tagDec = w.last < 1 ? 4 : 2;
  const tagText = num(w.last, tagDec);
  const labels = ticks.map((v) => num(v, dec));
  const axisW = Math.ceil(Math.max(...labels.map((l) => l.length), tagText.length) * CH) + 12;
  const right = W - axisW;      // the axis line
  const plotW = right - 1;
  const n = w.c.length;
  const usable = plotW * 0.94;  // leave a little air before the axis, as the reference does
  const X = (i: number) => (n === 1 ? usable / 2 : (i / (n - 1)) * usable);
  const Y = (v: number) => top + (1 - (v - lo) / (hi - lo)) * plotH;
  const f1 = (x: number) => x.toFixed(1);
  const id = `cgrid-g${++gradSeq}`;
  const parts: string[] = [];
  parts.push(`<defs><linearGradient id="${id}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#16325c"/><stop offset="1" stop-color="#0a1a36"/></linearGradient></defs>`);
  // grid: dotted horizontals at the price ticks, verticals at the time ticks
  const ax = timeAxis(w.t, intraday);
  const minGap = Math.max(...ax.top.map((x) => x.label.length), 2) * CH + 8;
  // pick the smallest step whose labels do not collide
  let kept: TopTick[] = ax.top;
  for (const st of ax.steps) {
    kept = ax.top.filter((x) => x.ord % st === 0 || st === 1);
    const ok = kept.every((x, k) => k === 0 || X(x.i) - X(kept[k - 1].i) >= minGap);
    if (ok) break;
    kept = [];
  }
  // area first, then the dotted grid over it (as on the reference), then the close line
  const pts = w.c.map((v, i) => `${f1(X(i))},${f1(Y(v))}`);
  parts.push(`<path d="M${f1(X(0))},${bottom} L${pts.join(" L")} L${f1(X(n - 1))},${bottom} Z" fill="url(#${id})"/>`);
  for (const v of ticks) parts.push(`<line class="cgrid-gl" x1="0" x2="${f1(right)}" y1="${f1(Y(v))}" y2="${f1(Y(v))}"/>`);
  for (const x of kept) parts.push(`<line class="cgrid-gl" x1="${f1(X(x.i))}" x2="${f1(X(x.i))}" y1="${top}" y2="${bottom}"/>`);
  parts.push(`<polyline class="cgrid-line" points="${pts.join(" ")}"/>`);
  if (ma) {
    w.ma.forEach((m, k) => {
      const seg: string[] = [];
      m.forEach((v, i) => { if (v != null) seg.push(`${f1(X(i))},${f1(Y(v))}`); });
      if (seg.length > 1) parts.push(`<polyline class="cgrid-ma" stroke="${MA_COLORS[k]}" points="${seg.join(" ")}"/>`);
    });
  }
  // right axis: line, triangular ticks, labels; the last-price tag hides labels it would cover
  const tagY = Math.min(bottom - 6, Math.max(top + 6, Y(w.c[n - 1])));
  parts.push(`<line class="cgrid-axis" x1="${f1(right)}" x2="${f1(right)}" y1="${top - 4}" y2="${bottom}"/>`);
  ticks.forEach((v, k) => {
    const y = Y(v);
    if (y < top - 1 || y > bottom + 1) return;
    parts.push(`<path class="cgrid-tri" d="M${f1(right)},${f1(y - 2.5)} L${f1(right + 4)},${f1(y)} L${f1(right)},${f1(y + 2.5)} Z"/>`);
    if (Math.abs(y - tagY) >= 9) parts.push(`<text class="cgrid-yl" x="${f1(right + 6)}" y="${f1(y + 3)}">${labels[k]}</text>`);
  });
  const tw = tagText.length * CH + 6;
  parts.push(`<path class="cgrid-tag" d="M${f1(right + 1)},${f1(tagY)} L${f1(right + 5)},${f1(tagY - 6)} L${f1(right + 5 + tw)},${f1(tagY - 6)} L${f1(right + 5 + tw)},${f1(tagY + 6)} L${f1(right + 5)},${f1(tagY + 6)} Z"/>`);
  parts.push(`<text class="cgrid-tagt" x="${f1(right + 8)}" y="${f1(tagY + 3.2)}">${tagText}</text>`);
  // time axis: baseline, ticks + top-row labels, bottom-row segments with separators
  parts.push(`<line class="cgrid-axis" x1="0" x2="${f1(right)}" y1="${bottom}" y2="${bottom}"/>`);
  for (const x of kept) {
    const px = X(x.i);
    parts.push(`<line class="cgrid-axis" x1="${f1(px)}" x2="${f1(px)}" y1="${bottom}" y2="${bottom + 3}"/>`);
    const half = (x.label.length * CH) / 2;
    if (px - half >= 0 && px + half <= right + 4) parts.push(`<text class="cgrid-xl" x="${f1(px)}" y="${bottom + 11}" text-anchor="middle">${x.label}</text>`);
  }
  ax.bottom.forEach((s, k) => {
    const x0 = X(s.i), x1 = k + 1 < ax.bottom.length ? X(ax.bottom[k + 1].i) : X(n - 1);
    if (k > 0) parts.push(`<line class="cgrid-axis" x1="${f1(x0)}" x2="${f1(x0)}" y1="${bottom + 14}" y2="${H - 1}"/>`);
    const lw = s.label.length * CH;
    if (x1 - x0 >= lw + 4) parts.push(`<text class="cgrid-xl" x="${f1((x0 + x1) / 2)}" y="${H - 2}" text-anchor="middle">${s.label}</text>`);
  });
  return `<svg class="cgrid-svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" xmlns="http://www.w3.org/2000/svg">${parts.join("")}</svg>`;
}

// ------------------------------------------------------------------ layout
/** Columns x rows for the body size: 5 x 3 when it fits, fewer per page when cells would get too small to read.
 *  The grid does not shrink to the number of securities (a short list leaves empty slots), so cells keep the
 *  reference proportions. */
function layoutFor(w: number, h: number): { cols: number; rows: number; size: number } {
  const cols = Math.max(1, Math.min(5, Math.floor(w / MIN_CELL_W)));
  const rows = Math.max(1, Math.min(Math.floor(h / MIN_CELL_H) || 1, Math.ceil(PAGE_MAX / cols)));
  return { cols, rows, size: Math.min(PAGE_MAX, cols * rows) };
}

const short = (id: string) => id.replace(/\.(US|CRYPTO|IDX|CMD|FX)$/, "");
const signed = (x: number | null, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, d)}`);
const popIcon = () => {
  const s = el("span", { class: "cgrid-popi", "aria-hidden": "true" });
  s.innerHTML = `<svg width="13" height="11" viewBox="0 0 13 11"><rect x="0.5" y="0.5" width="12" height="10" fill="none" stroke="currentColor"/><rect x="2" y="5" width="5" height="4" fill="currentColor"/></svg>`;
  return s;
};
const pages = new Map<string, number>(); // first visible index per panel + source (survives period changes)

// ------------------------------------------------------------------ CGRID
register({
  name: "CGRID",
  title: ["Grade de gráficos", "Chart grid"],
  tails: [...PERIODS, ...FREQ_TAILS, "MA", "NOMA"],
  usage: "CGRID [@LISTA | IBOV | IBXX | SMLL | … | TICKER …] [1D|3D|1M|6M|YTD|1Y|5Y] [DAILY|WEEKLY|MONTHLY|5MIN|15MIN…] [MA]",
  help: [
    "Grade de minigráficos (5 x 3 por página; menos colunas/linhas em painéis pequenos) para a lista principal do monitor (padrão), uma lista nomeada do W (@LISTA), os componentes de um índice B3 (IBOV, IBXX, SMLL… pela carteira do dia, ordenados por peso — MEMB) ou tickers digitados (aceita 'AAPL US', 'BRENT CMDTY', 'IBOV.IDX'). Em cada gráfico: último preço, variação do dia e % (T=), área preenchida, eixo à direita com o último preço destacado e eixo de datas. 'MAvgs' liga/desliga as médias móveis de 50 e 200 barras (amarelo e magenta); um quadrado vazado (sem a linha) ou meio cheio (linha só a partir de uma data) indica que o histórico não cobre aquela média no período inteiro — passe o mouse para ver o motivo. Períodos 1M a 5Y usam o fechamento diário (/api/prices; Diário/Semanal/Mensal no seletor azul); 1D e 3D usam barras intraday (5/15 min por padrão; brapi com token, cripto via Coinbase/Binance, EUA via Tiingo; índices, commodities e câmbio só têm série diária). Clique num gráfico para carregar o ativo no grupo do painel; duplo clique (ou o ícone ⧉) abre o CHART. Até 4 consultas simultâneas; os dados ficam em cache no painel por 5 min (intraday 1 min).",
    "Grid of mini charts (5 x 3 per page; fewer columns/rows in small panels) for the main monitor list (default), a named W list (@LIST), the members of a B3 index (IBOV, IBXX, SMLL… from the portfolio of the day, by weight — MEMB) or typed tickers (accepts 'AAPL US', 'BRENT CMDTY', 'IBOV.IDX'). Each chart shows the last price, day change and % (T=), a filled area, a right-hand axis with the last price tagged and a date axis. 'MAvgs' toggles the 50- and 200-bar moving averages (yellow and magenta); a hollow square (no line) or a half-filled one (line only from a later date) means the history does not cover that average over the whole period — hover for the reason. Periods 1M to 5Y use daily closes (/api/prices; Daily/Weekly/Monthly in the blue dropdown); 1D and 3D use intraday bars (5/15 min by default; brapi with a token, crypto via Coinbase/Binance, US via Tiingo; indices, commodities and FX only have a daily series). Click a chart to load the security into the panel's group; double-click (or the ⧉ icon) opens CHART. At most 4 requests at a time; data is cached in the panel for 5 min (intraday 1 min).",
  ],
  async render(v) {
    const { src, period, freq, ma } = parseTails(v.ctx.tails);
    const intra = INTRADAY.has(period);
    const pid = v.panelId;
    const gen = (renders.get(pid) ?? 0) + 1;
    renders.set(pid, gen);
    // Drop this panel's cache once it stops showing CGRID (a re-render with new options keeps it).
    v.onDispose(() => setTimeout(() => { if (renders.get(pid) === gen) { caches.delete(pid); renders.delete(pid); } }, 1500));

    const go = (o: Partial<{ src: Source; period: string; freq: string; ma: boolean }>) => {
      const s = o.src ?? src, p = o.period ?? period;
      let f = o.freq ?? freq;
      if (o.period && o.period !== period) f = INTRADAY.has(p) ? DEF_INTRA[p] : INTRADAY.has(period) ? "DAILY" : freq;
      const m = o.ma ?? ma;
      save("pbb.cgrid", { period: p, freq: f, ma: m });
      v.retail([...srcTails(s), p, ...(f !== "DAILY" ? [f] : []), ...(m ? ["MA"] : [])]);
    };

    // ---- toolbar: Source [kind ▾] [list ▾] Go <Prev [n] /N Next>  ·  periods  Daily ▾
    const KINDS: [Kind, string][] = [["list", t("Lista W", "W list")], ["index", t("Índice B3", "B3 index")], ["tickers", "Tickers"]];
    let kind: Kind = src.kind;
    const kindField = el("span", { class: "cgrid-field cgrid-kind", title: t("Tipo de fonte", "Source type") }, KINDS.find((k) => k[0] === kind)![1]);
    const srcInput = el("input", { class: "cgrid-field cgrid-src", spellcheck: "false",
      title: t("Lista do W, código do índice B3 ou tickers separados por espaço — Enter ou Go", "W list, B3 index code or space-separated tickers — Enter or Go") }) as HTMLInputElement;
    srcInput.value = src.kind === "tickers" ? src.tickers.join(" ") : src.key;
    // Upper-case letters run wider than 1ch, plus the 5px side padding: 'TECNO' or 'PRINCIPAL' must not clip.
    const sizeInput = () => { srcInput.style.width = `calc(${Math.max(5, Math.min(40, Math.ceil(srcInput.value.length * 1.2)))}ch + 12px)`; };
    sizeInput();
    srcInput.addEventListener("input", sizeInput);
    const apply = () => {
      const raw = srcInput.value.trim().toUpperCase();
      if (!raw) return;
      if (kind === "list") go({ src: { kind: "list", key: raw.replace(/^@/, ""), tickers: [] } });
      else if (kind === "index") {
        const c = indexCode(raw.split(/\s+/)[0]);
        if (!c) return srcInput.select();
        go({ src: { kind: "index", key: c, tickers: [] } });
      } else {
        const tk = parseTickers(raw.split(/[\s,;]+/).filter(Boolean));
        go({ src: { kind: "tickers", key: tk.join(" "), tickers: tk } });
      }
    };
    srcInput.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); e.stopPropagation(); apply(); } });
    const drop = (onclick: (e: Event) => void, title: string) => el("button", { class: "cgrid-drop", title, onclick }, "▾");
    const kindDrop = drop((e) => openMenu(e.currentTarget as HTMLElement, KINDS.map(([k, label]) => ({ label, run: () => {
      kind = k;
      kindField.textContent = label;
      srcInput.value = k === "list" ? mainListName() : k === "index" ? "IBOV" : (src.tickers.join(" ") || "");
      sizeInput();
      if (k === "tickers") srcInput.focus();
      else apply();
    } }))), t("Escolher o tipo de fonte", "Choose the source type"));
    const srcDrop = drop(async (e) => {
      const anchor = e.currentTarget as HTMLElement;
      if (kind === "list") {
        openMenu(anchor, listNames().map((n) => ({ label: `${n} (${watchListTickers(n).length})`, run: () => { srcInput.value = n; apply(); } })));
      } else if (kind === "index") {
        let items: { code: string; name: string }[] = B3_INDEXES.map((c) => ({ code: c, name: c }));
        try { items = (await api("/api/members", { signal: v.signal })).items ?? items; } catch { /* static codes */ }
        openMenu(anchor, items.map((x) => ({ label: `${x.code} — ${x.name}`, run: () => { srcInput.value = x.code; apply(); } })));
      } else {
        srcInput.focus();
        srcInput.select();
      }
    }, t("Escolher a lista ou o índice", "Choose the list or index"));
    const prevBtn = el("button", { class: "cgrid-btn" }, t("<Ant", "<Prev")) as HTMLButtonElement;
    const nextBtn = el("button", { class: "cgrid-btn" }, t("Próx>", "Next>")) as HTMLButtonElement;
    const pageInput = el("input", { class: "cgrid-field cgrid-page", inputmode: "numeric", title: t("Página — digite e Enter", "Page — type and Enter") }) as HTMLInputElement;
    const pageOf = el("span", { class: "cgrid-of" }, "/1");
    const freqs = intra ? INTRA_FREQS.map(([k, , label]) => [k, label] as [string, string]) : DAILY_FREQS.map(([k, pt, en]) => [k, t(pt, en)] as [string, string]);
    const freqSel = el("select", { class: "cgrid-freq", title: t("Tamanho da barra", "Bar size"),
      onchange: (e: Event) => go({ freq: (e.target as HTMLSelectElement).value }) },
      freqs.map(([k, label]) => el("option", { value: k }, label))) as HTMLSelectElement;
    freqSel.value = freq;
    v.tool.replaceChildren(
      el("span", { class: "cgrid-lbl" }, t("Fonte", "Source")),
      el("span", { class: "cgrid-combo" }, kindField, kindDrop),
      el("span", { class: "cgrid-combo" }, srcInput, srcDrop),
      el("button", { class: "cgrid-btn", onclick: apply }, "Go"),
      prevBtn, pageInput, pageOf, nextBtn,
      el("span", { class: "cgrid-break" }),
      ...PERIODS.map((p) => el("button", { class: `cgrid-per ${p === period ? "on" : ""}`, onclick: () => go({ period: p }),
        title: INTRADAY.has(p) ? t("Barras intraday (brapi com token, cripto, EUA)", "Intraday bars (brapi with a token, crypto, US)") : undefined }, p)),
      freqSel,
    );

    // ---- resolve the source to tickers
    const root = el("div", { class: "cgrid" });
    fill(v.body, root);
    let tickers: string[] = src.tickers;
    let srcLabel = src.kind === "list" ? `${t("Lista", "List")} ${src.key}` : src.kind === "index" ? src.key : "Tickers";
    let srcNote: string | null = null;
    if (src.kind === "list" && !resolveListId(src.key)) {
      return emptyState(v, `Lista ${src.key} não existe — crie-a no W ou escolha outra no seletor`, `List ${src.key} does not exist — create it in W or pick another in the selector`, ["W", "CGRID"]);
    }
    if (src.kind === "index") {
      root.append(el("div", { class: "cgrid-msg" }, t(`Carregando a carteira de ${src.key} (B3)…`, `Loading the ${src.key} portfolio (B3)…`)));
      try {
        const m = await indexMembers(src.key);
        if (v.signal.aborted) return; // re-rendered or closed meanwhile: the new render owns the panel
        tickers = m.tickers;
        srcLabel = `${src.key} · ${m.name}`;
        srcNote = t(`${m.source}, carteira de ${m.date ?? "—"}, por peso`, `${m.source}, portfolio of ${m.date ?? "—"}, by weight`);
      } catch (e) {
        if (v.signal.aborted) return;
        return showError(v, e);
      }
    }
    if (!tickers.length) {
      return emptyState(v, "Nenhum ativo na fonte — adicione tickers no W ou digite-os no campo Fonte", "No securities in this source — add tickers in W or type them in the Source field", ["W"]);
    }
    v.subtitle(`${srcLabel} · ${tickers.length} ${t("ativos", "securities")} · ${period}`);

    // ---- grid
    const pageKey = `${pid}|${src.kind}|${src.key}`;
    let first = Math.min(pages.get(pageKey) ?? 0, tickers.length - 1);
    let lay = { cols: 5, rows: 3, size: PAGE_MAX };
    let ctl: AbortController | null = null;
    const loaded = new Map<string, Series>();
    const daily = new Map<string, Daily>(); // intraday only: official previous close per ticker
    const cells = new Map<string, HTMLElement>();
    let selected: string | null = null;

    const chartCmd = (id: string) => intra ? `${id} CHART ${freq} ${period === "1D" ? "1D" : "5D"}` : `${id} CHART ${period}${freq !== "DAILY" ? ` ${freq}` : ""}${ma ? " MA" : ""}`;
    const maTitle = ma ? t("Médias móveis 50 (amarelo) e 200 (magenta) barras — clique para desligar", "50- (yellow) and 200-bar (magenta) moving averages — click to hide")
      : t("Mostrar médias móveis de 50 e 200 barras", "Show 50- and 200-bar moving averages");
    /** MAvgs squares: hollow = that MA has no value in the window, half = it starts after the window's first bar. */
    const markMa = (cell: HTMLElement, gaps: ReturnType<typeof maGaps>) => {
      const box = cell.querySelector(".cgrid-ma-tog") as HTMLElement | null;
      if (!box || !ma) return;
      box.querySelectorAll(".cgrid-sq").forEach((sq, k) => {
        const g = gaps.find((x) => x.k === k);
        sq.classList.toggle("na", !!g && g.from == null);
        sq.classList.toggle("part", !!g && g.from != null);
      });
      box.title = [maTitle, ...gaps.map((g) => g.note)].join("\n");
    };
    const draw = (id: string) => {
      const cell = cells.get(id), s = loaded.get(id);
      if (!cell || !s) return;
      const tk = cell.querySelector(".cgrid-tk") as HTMLElement;
      const name = s.name ?? daily.get(id)?.name ?? null;
      if (name) tk.title = `${id} — ${name}`;
      const h2 = cell.querySelector(".cgrid-h2") as HTMLElement;
      const plot = cell.querySelector(".cgrid-plot") as HTMLElement;
      const w = s.err ? null : windowOf(s, period, freq, daily.get(id));
      if (!w || w.c.length < 2) {
        h2.className = "cgrid-h2";
        h2.textContent = w ? `T=${num(w.last, w.last < 1 ? 4 : 2)}` : "T=—";
        plot.replaceChildren(el("div", { class: "cgrid-na" }, s.err ?? t("sem dados no período", "no data in this period")));
        markMa(cell, []);
        return;
      }
      h2.className = `cgrid-h2 ${signClass(w.chg)}`;
      h2.textContent = `T=${num(w.last, w.last < 1 ? 4 : 2)} ${signed(w.chg, w.last < 1 ? 4 : 2)} ${w.pct == null ? "" : `${signed(w.pct * 100)}%`}`;
      h2.title = t("Último · variação do dia · % do dia", "Last · day change · day %");
      const gaps = ma ? maGaps(w, s.intraday) : [];
      markMa(cell, gaps);
      const W = Math.floor(plot.clientWidth), H = Math.floor(plot.clientHeight);
      if (W < 40 || H < 30) return plot.replaceChildren();
      plot.innerHTML = chartSvg(w, W, H, s.intraday, ma);
      const span = `${period}: ${w.ret == null ? "—" : `${signed(w.ret * 100)}%`}`;
      plot.title = [`${name ? `${name} · ` : ""}${span} · ${(s.src ?? []).join(", ")}`, ...gaps.map((g) => g.note)].join("\n");
    };
    const statusLine = () => {
      const all = [...loaded.values()];
      const srcs = [...new Set(all.flatMap((s) => s.src))];
      const ing = all.map((s) => s.ingested).filter((x): x is string => !!x).sort().pop() ?? null;
      const errs = all.filter((s) => s.err).length;
      v.status({
        source: srcs.join(", ") || undefined, ingested: ing,
        base: [srcNote, t("T= último e variação do dia", "T= last and day change"), t("clique = grupo · duplo clique = CHART", "click = group · double-click = CHART"),
          errs ? t(`${errs} sem dados`, `${errs} without data`) : null].filter(Boolean).join(" · "),
        ...sourceBadge(srcs[0], ing, intra ? 30 : 24 * 60),
      });
      v.setExport(() => ({
        name: "chart_grid",
        header: ["Ticker", t("Nome", "Name"), t("Último", "Last"), "Chg", "%1D", `% ${period}`, t("Fonte", "Source")],
        rows: tickers.map((id) => {
          const s = loaded.get(id);
          const w = s && !s.err ? windowOf(s, period, freq, daily.get(id)) : null;
          return [id, s?.name ?? daily.get(id)?.name ?? null, w?.last ?? null, w?.chg ?? null, w?.pct ?? null, w?.ret ?? null, s?.src.join(", ") ?? null];
        }),
      }));
    };

    v.signal.addEventListener("abort", () => ctl?.abort(), { once: true });
    const paintPage = () => {
      ctl?.abort();
      if (v.signal.aborted) return; // this render no longer owns the panel
      ctl = new AbortController();
      const sig = ctl.signal;
      const r = root.getBoundingClientRect();
      lay = layoutFor(r.width, r.height);
      first = Math.floor(first / lay.size) * lay.size;
      pages.set(pageKey, first);
      const npages = Math.max(1, Math.ceil(tickers.length / lay.size));
      const page = Math.floor(first / lay.size) + 1;
      pageInput.value = String(page);
      pageInput.style.width = `${Math.max(3, String(npages).length + 2)}ch`;
      pageOf.textContent = `/${npages}`;
      prevBtn.disabled = page <= 1;
      nextBtn.disabled = page >= npages;
      const ids = tickers.slice(first, first + lay.size);
      cells.clear();
      const grid = el("div", { class: "cgrid-grid", style: { gridTemplateColumns: `repeat(${lay.cols}, minmax(0, 1fr))`, gridTemplateRows: `repeat(${lay.rows}, minmax(0, 1fr))` } });
      for (const id of ids) {
        const maBox = el("span", { class: `cgrid-ma-tog ${ma ? "on" : ""}`, role: "button", tabindex: "0", title: maTitle,
          onclick: (e: Event) => { e.stopPropagation(); go({ ma: !ma }); },
          ondblclick: (e: Event) => e.stopPropagation() },
          ma ? MA_COLORS.map((c) => el("i", { class: "cgrid-sq", style: { color: c } })) : el("i", { class: "cgrid-sq" }), "MAvgs");
        const cell = el("div", { class: `cgrid-cell ${selected === id ? "sel" : ""}`, "data-id": id,
          onclick: () => {
            selected = id;
            grid.querySelectorAll(".cgrid-cell.sel").forEach((x) => x.classList.remove("sel"));
            cell.classList.add("sel");
            v.link(id);
          },
          ondblclick: () => v.run(chartCmd(id)) },
          el("div", { class: "cgrid-h1" },
            el("span", { class: "cgrid-tk", title: id }, short(id)), maBox,
            el("button", { class: "cgrid-pop", title: t("Abrir no CHART", "Open in CHART"),
              onclick: (e: Event) => { e.stopPropagation(); v.run(chartCmd(id)); } }, popIcon())),
          el("div", { class: "cgrid-h2 muted" }, "T=…"),
          el("div", { class: "cgrid-plot" }, el("div", { class: "cgrid-na" }, "…")));
        cells.set(id, cell);
        grid.append(cell);
      }
      root.replaceChildren(grid);
      if (intra) {
        // One W-monitor request for the page: daily last/change give the official previous close for T=.
        api(`/api/monitor?${qs({ tickers: ids.join(",") })}`, { signal: sig }).then((d: any) => {
          if (sig.aborted) return;
          (d.rows ?? []).forEach((r: any, k: number) => {
            if (ids[k] && !r.error) daily.set(ids[k], { last: r.last ?? null, chg: r.chg ?? null, date: r.date ?? null, name: r.name ?? null });
          });
          for (const id of ids) if (loaded.has(id)) draw(id);
        }).catch(() => undefined);
      }
      pool(ids.map((id) => async () => {
        try {
          // A request cancelled by a previous page flip may still be in the cache for a moment: retry it once.
          const mode = modeOf(id, period, freq, ma);
          const s = await getSeries(pid, id, mode, sig).catch((e) => {
            if ((e as Error)?.name === "AbortError" && !sig.aborted) return getSeries(pid, id, mode, sig);
            throw e;
          });
          if (sig.aborted) return;
          loaded.set(id, s);
        } catch (e) {
          if (sig.aborted || (e as Error)?.name === "AbortError") return;
          loaded.set(id, { id, name: null, intraday: intra, t: [], c: [], src: [], ingested: null, err: e instanceof Error ? e.message : String(e) });
        }
        draw(id);
        statusLine();
      }), 4, sig);
    };
    const goPage = (p: number) => {
      const npages = Math.max(1, Math.ceil(tickers.length / lay.size));
      const n = Math.max(1, Math.min(npages, p));
      first = (n - 1) * lay.size;
      paintPage();
    };
    prevBtn.addEventListener("click", () => goPage(Math.floor(first / lay.size)));
    nextBtn.addEventListener("click", () => goPage(Math.floor(first / lay.size) + 2));
    pageInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); e.stopPropagation(); goPage(parseInt(pageInput.value, 10) || 1); }
    });
    // PageUp / PageDown flip pages while the grid has focus.
    root.tabIndex = -1;
    root.addEventListener("keydown", (e) => {
      if (e.key === "PageDown") { e.preventDefault(); goPage(Math.floor(first / lay.size) + 2); }
      if (e.key === "PageUp") { e.preventDefault(); goPage(Math.floor(first / lay.size)); }
    });

    paintPage();
    // Re-flow on resize: a new page size rebuilds the page, otherwise the charts are redrawn at the new size.
    let raf = 0;
    const ro = new ResizeObserver(() => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => {
        const r = root.getBoundingClientRect();
        if (r.width < 10 || r.height < 10) return;
        const next = layoutFor(r.width, r.height);
        if (next.size !== lay.size || next.cols !== lay.cols || next.rows !== lay.rows) paintPage();
        else for (const id of cells.keys()) draw(id);
      });
    });
    ro.observe(root);
    v.onDispose(() => { ro.disconnect(); cancelAnimationFrame(raf); ctl?.abort(); });
    statusLine();
  },
});
