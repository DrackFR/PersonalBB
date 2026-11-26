// CGRID — chart grid: one page of mini price charts (5 x 3 by default) for a W list, the members of a B3 index or
// typed tickers, as the launchpad "Chart Grid" / "Grade do gráfico" component: "Estilo do gráfico ▾" and "Exibir ▾"
// menus with the Source / list / Go / <Prev n /N Next> toolbar, period buttons and a bar-size dropdown, then per cell
// a pencil (change that cell's security), the security name, an "MAvgs" (50/200) toggle and an expand arrow (CHART),
// T=last chg %chg, a mountain / line / candle / OHLC-bar chart with a right-hand axis, the previous close as an orange
// dotted line, a last-price tag, optional volume and a two-row time axis.
import { api, post, qs } from "../api";
import type { PricesV1 } from "../contracts.gen";
import { register, withMarket } from "../command";
import { date, num, signClass, t } from "../format";
import { type MenuItem, openMenu } from "../menus";
import { secLabel } from "../panels";
import { load, save, settings } from "../state";
import { el, emptyState, fill, showError, sourceBadge, toast } from "../ui";
import { PERIODS as DAILY_PERIODS, cutoff } from "./charts";
import { masOf } from "./chart-core";
import { defaultMas } from "./chartdefaults";
import { relatedOf } from "./chartdata";
import { mainListName, resolveListId, watchListTickers } from "./launchpad";
import "./chartgrid.css";

const PERIODS = ["1D", "3D", ...DAILY_PERIODS.filter((p) => p !== "MAX")];
/** Period button label: YTD reads "AcA" (acumulado do ano) in Portuguese, as on the reference; the tail stays YTD. */
const perLabel = (p: string) => (p === "YTD" ? t("AcA", "YTD") : p);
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
/** Lengths of the two averages: the first two simple ones of the chart defaults (50 and 200 until changed there). */
const maLens = (): number[] => {
  const own = masOf([], defaultMas()).filter((m) => m.on).map((m) => m.n);
  return [own[0] ?? 50, own[1] ?? 200];
};
/** Grid sizes the user can fix (⊞): columns × rows; "" = follows the panel. */
const LAYOUTS = ["", "2x2", "3x2", "3x3", "4x3", "5x3"];
const MA_COLORS = ["var(--series-7)", "var(--series-4)"]; // 50 / 200 bars (yellow / purple), from the tokens
/** Years of daily history per bar size: the 5Y window plus the 200-bar MA's warm-up (200 weeks ~ 4 years);
 *  Monthly asks for the whole history (200 months is more than any trim would keep). */
const DAILY_YEARS: Record<string, number | null> = { DAILY: 6, WEEKLY: 10, MONTHLY: null };
const INTRA_MIN: Record<string, number> = { "1MIN": 1, "5MIN": 5, "15MIN": 15, "30MIN": 30, "1H": 60 };

/** Estilo do gráfico (the same tails as CHART); the OHLC ones fall back to the mountain for a close-only series. */
type Style = "MTN" | "LINE" | "CANDLE" | "BARS";
const STYLES: [style: Style, pt: string, en: string, ohlc: boolean][] = [
  ["MTN", "Montanha", "Mountain", false], ["LINE", "Linha", "Line", false], ["CANDLE", "Candles", "Candles", true], ["BARS", "Barras OHLC", "OHLC bars", true],
];
const STYLE_TAILS = STYLES.map((s) => s[0]);
const needsOhlc = (s: Style) => s === "CANDLE" || s === "BARS";

/** pbb.cgrid (synced with the account). period / freq / ma were its first fields; the rest are optional, so an older
 *  saved value reads with the defaults. style is also a tail; the Exibir toggles and the local edits are only here. */
interface Prefs {
  period: string; freq: string; ma: boolean; style: Style;
  /** Exibir ▾: dotted grid, previous-close line, last-price tag, volume bars */
  grid: boolean; prev: boolean; tag: boolean; vol: boolean;
  /** ⊞: "3x2", or "" for the panel's size */
  layout: string;
  /** Pencil edits of a W list or index grid: "list:<name>" / "index:<code>" -> { listed ticker: ticker shown instead } */
  edits: Record<string, Record<string, string>>;
}
const prefs = (): Prefs => {
  const p = { period: "6M", freq: "DAILY", ma: false, style: "MTN" as Style, grid: true, prev: true, tag: true, vol: false, layout: "", edits: {},
              ...load<Partial<Prefs>>("pbb.cgrid", {}) };
  if (!STYLE_TAILS.includes(p.style)) p.style = "MTN";
  if (!p.edits || typeof p.edits !== "object") p.edits = {};
  return p;
};
/** Merge into pbb.cgrid (never drop the fields another control wrote). */
const savePrefs = (p: Partial<Prefs>) => save("pbb.cgrid", { ...load<Partial<Prefs>>("pbb.cgrid", {}), ...p });
/** Re-render of an Exibir choice that changes the tails (MAvgs): reopen the menu on the new render of that panel. */
let menuAgain: { panel: number; menu: "show" } | null = null;

/** port: the open positions of the ledger; gics: an S&P 500 sector; world: WEI's indices; geqs: a saved screen; peers: the
 *  sector peers of a security. */
type Kind = "list" | "index" | "tickers" | "port" | "gics" | "world" | "geqs" | "peers";
/** Kinds whose source is a name after a prefix in the tails ("GICS:ENERGY", "PEERS:PETR4", "GEQS:MY_SCREEN"). */
const PREFIXED: Partial<Record<Kind, string>> = { gics: "GICS:", geqs: "GEQS:", peers: "PEERS:" };
const slug = (x: string) => x.trim().toUpperCase().replace(/\s+/g, "_");
const unslug = (x: string) => x.replace(/_/g, " ");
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

/** Source + view options from the command tails: [@LIST | INDEX | TICKER…] [period] [bar size] [MA|NOMA] [style]. */
function parseTails(tails: string[]): { src: Source; period: string; freq: string; ma: boolean; style: Style } {
  const p = prefs();
  let period = p.period, freq = p.freq, ma = p.ma, style = p.style, explicitFreq = false;
  const rest: string[] = [];
  for (const x of tails) {
    if (PERIODS.includes(x)) period = x;
    else if (FREQ_TAILS.has(x)) { freq = x; explicitFreq = true; }
    else if (x === "MA") ma = true;
    else if (x === "NOMA") ma = false;
    else if ((STYLE_TAILS as string[]).includes(x)) style = x as Style;
    else rest.push(x);
  }
  const intra = INTRADAY.has(period);
  const freqIsIntra = INTRA_FREQS.some((f) => f[0] === freq);
  if (intra && !freqIsIntra) freq = DEF_INTRA[period];
  if (!intra && freqIsIntra) freq = "DAILY";
  if (intra && !explicitFreq && p.period !== period) freq = DEF_INTRA[period];
  let src: Source;
  const pre = (Object.entries(PREFIXED) as [Kind, string][]).find(([, p]) => rest[0]?.startsWith(p));
  if (rest[0] === "PORT" || rest[0] === "WORLD") src = { kind: rest[0] === "PORT" ? "port" : "world", key: rest[0], tickers: [] };
  else if (pre) src = { kind: pre[0], key: rest[0].slice(pre[1].length), tickers: [] };
  else if (rest[0]?.startsWith("@")) {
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
  return { src, period, freq, ma, style };
}
const srcTails = (s: Source) => (s.kind === "list" ? (s.key === mainListName() ? [] : [`@${s.key}`]) : s.kind === "index" || s.kind === "port" || s.kind === "world" ? [s.key]
  : PREFIXED[s.kind] ? [`${PREFIXED[s.kind]}${slug(s.key)}`] : s.tickers);

// ------------------------------------------------------------------ sources of securities beyond the W lists
interface Lists { gics: Record<string, string[]>; world: { id: string; name: string; name_en: string }[]; error: string | null }
let listsP: Promise<Lists> | null = null;
const readyLists = () => { listsP ??= api<Lists>("/api/chart/lists"); listsP.catch(() => { listsP = null; }); return listsP; };
/** The securities of a source, with what to say about it (label, source, date). Throws when the source has none. */
async function resolveSource(s: Source, signal: AbortSignal): Promise<{ tickers: string[]; label: string; note: string }> {
  if (s.kind === "gics") {
    const l = await readyLists();
    const name = Object.keys(l.gics).find((k) => slug(k) === slug(s.key));
    if (!name) throw new Error(l.error ?? t(`Setor ${unslug(s.key)} não existe na lista GICS`, `Sector ${unslug(s.key)} is not in the GICS list`));
    return { tickers: l.gics[name], label: `S&P 500 · ${name}`, note: t("S&P 500 por setor GICS (Wikipédia)", "S&P 500 by GICS sector (Wikipedia)") };
  }
  if (s.kind === "world") return { tickers: (await readyLists()).world.map((x) => x.id), label: t("Índices mundiais", "World indices"), note: t("índices do WEI, pelo Yahoo", "WEI's indices, from Yahoo") };
  if (s.kind === "peers") {
    const r = await relatedOf(s.key);
    if (r.error && !r.peers.length) throw new Error(r.error);
    return { tickers: [s.key, ...r.peers], label: `${t("Pares de", "Peers of")} ${secLabel(s.key)}${r.group ? ` · ${r.group}` : ""}`, note: t("mesmo setor (brapi / GICS)", "same sector (brapi / GICS)") };
  }
  if (s.kind === "port") {
    const d: any = await api("/api/ledger", { signal });
    const rows = (d.positions ?? []).filter((p: any) => p.ticker && Math.abs(Number(p.qty ?? p.quantity ?? 0)) > 0).sort((a: any, b: any) => Number(b.market_value ?? b.value ?? b.cost ?? 0) - Number(a.market_value ?? a.value ?? a.cost ?? 0));
    const tk = [...new Set(rows.map((p: any) => String(p.ticker)))] as string[];
    return { tickers: tk, label: t("Carteira", "Portfolio"), note: t("posições abertas no LEDGER", "open positions in LEDGER") };
  }
  const saved: any = await api("/api/geqs/saved", { signal });
  const hit = (saved.screens ?? []).find((x: any) => slug(x.name) === slug(s.key));
  if (!hit) throw new Error(t(`A triagem ${unslug(s.key)} não está salva no GEQS`, `Screen ${unslug(s.key)} is not saved in GEQS`));
  const d: any = await post("/api/geqs/scan", { ...hit.screen, filters: (hit.screen.filters ?? []).filter((c: any) => String(c.value ?? "").trim() !== "") }, {}, { signal });
  return { tickers: [...new Set((d.rows ?? []).map((r: any) => r.id).filter(Boolean))] as string[], label: `GEQS · ${hit.name}`, note: `${d.source} · ${d.total} ${t("ações na triagem", "stocks in the screen")}` };
}

// ------------------------------------------------------------------ local edits (pencil on a W list or index grid)
/** The pbb.cgrid edits key of a list / index source and its overrides. A list's edits are stored under its name at
 *  the time; they follow a W rename because the stored name still resolves to the list. Typed tickers have none
 *  (the pencil rewrites the tails). */
function editsOf(s: Source): { key: string; map: Record<string, string> } {
  const all = prefs().edits;
  if (s.kind !== "list") return { key: `${s.kind}:${s.key}`, map: s.kind === "index" ? all[`index:${s.key}`] ?? {} : {} };
  const id = resolveListId(s.key) ?? s.key;
  const key = Object.keys(all).find((k) => k.startsWith("list:") && (resolveListId(k.slice(5)) ?? k.slice(5)) === id) ?? `list:${id}`;
  return { key, map: all[key] ?? {} };
}
/** Show `shown` instead of the listed `orig` (shown === orig, or null, drops the edit); empty maps are removed. */
function setEdit(key: string, orig: string, shown: string | null) {
  const all = { ...prefs().edits };
  const map = { ...(all[key] ?? {}) };
  if (shown && shown !== orig) map[orig] = shown;
  else delete map[orig];
  if (Object.keys(map).length) all[key] = map;
  else delete all[key];
  savePrefs({ edits: all });
}

// ------------------------------------------------------------------ data (cached per panel, at most 4 requests at a time)
/** Bar columns: close always; open / high / low / volume null where the source has none. */
interface Cols {
  /** ms since epoch; daily = UTC midnight of the bar date, intraday = shifted so UTC getters read the display time zone */
  t: number[]; c: number[];
  o: (number | null)[]; h: (number | null)[]; l: (number | null)[]; v: (number | null)[];
}
interface Series extends Cols {
  id: string; name: string | null; intraday: boolean;
  /** real open/high/low somewhere in the series (CDI, IPCA, PTAX or a FRED commodity carry the close in all four) */
  ohlc: boolean;
  src: string[]; ingested: string | null; err?: string;
}
const numOrNull = (x: unknown) => (x == null || x === "" || !Number.isFinite(+x!) ? null : +x!);
const hasOhlc = (h: (number | null)[], l: (number | null)[]) => h.some((x, i) => x != null && l[i] != null && x !== l[i]);
const noSeries = (id: string, intraday: boolean, err: string): Series =>
  ({ id, name: null, intraday, t: [], c: [], o: [], h: [], l: [], v: [], ohlc: false, src: [], ingested: null, err });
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
    const d = await api<PricesV1>(`/api/prices/${encodeURIComponent(id)}${years === "all" ? "" : `?years=${years}`}`, { signal });
    // api() turns a body cut short by an abort into {error}: never cache that as "no prices".
    if (signal.aborted) throw abortError();
    const bars = (d.bars ?? []).filter((b: any) => b.close != null && b.date);
    const h = bars.map((b: any) => numOrNull(b.high)), l = bars.map((b: any) => numOrNull(b.low));
    return {
      id, name: d.security?.name ?? null, intraday: false,
      t: bars.map((b: any) => Date.parse(`${String(b.date).slice(0, 10)}T00:00:00Z`)), c: bars.map((b: any) => +b.close),
      o: bars.map((b: any) => numOrNull(b.open)), h, l, v: bars.map((b: any) => numOrNull(b.volume)), ohlc: hasOhlc(h, l),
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
  const h = bars.map((b: any) => numOrNull(b.high)), l = bars.map((b: any) => numOrNull(b.low));
  return {
    id, name: null, intraday: true,
    t: bars.map((b: any) => b.time * 1000 + off), c: bars.map((b: any) => +b.close),
    o: bars.map((b: any) => numOrNull(b.open)), h, l, v: bars.map((b: any) => numOrNull(b.volume)), ohlc: hasOhlc(h, l),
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

/** Weekly (Monday-start) or monthly bars, dated at the group's last bar: first open, highest high, lowest low,
 *  last close, summed volume (null when no bar of the group has one). */
function resampleCols(s: Cols, freq: string): Cols {
  const key = (x: number) => {
    const d = new Date(x);
    if (freq === "MONTHLY") return d.getUTCFullYear() * 12 + d.getUTCMonth();
    return Math.floor((x / 864e5 + 3) / 7); // epoch day 0 was a Thursday: +3 puts week boundaries on Mondays
  };
  const out: Cols = { t: [], c: [], o: [], h: [], l: [], v: [] };
  const ext = (a: number | null, b: number | null, f: (x: number, y: number) => number) => (a == null ? b : b == null ? a : f(a, b));
  let last: number | null = null;
  s.t.forEach((x, i) => {
    const k = key(x), j = out.t.length - 1;
    if (k === last) {
      out.t[j] = x; out.c[j] = s.c[i];
      out.o[j] = out.o[j] ?? s.o[i];
      out.h[j] = ext(out.h[j], s.h[i], Math.max);
      out.l[j] = ext(out.l[j], s.l[i], Math.min);
      out.v[j] = ext(out.v[j], s.v[i], (a, b) => a + b);
    } else {
      out.t.push(x); out.c.push(s.c[i]); out.o.push(s.o[i]); out.h.push(s.h[i]); out.l.push(s.l[i]); out.v.push(s.v[i]);
      last = k;
    }
  });
  return out;
}

interface Win extends Cols {
  ma: [(number | null)[], (number | null)[]]; last: number; chg: number | null; pct: number | null; ret: number | null;
  /** previous session's close (the orange dotted line), the same one the day change uses */
  prev: number | null;
  /** real open/high/low in the window (candles / OHLC bars can be drawn); any volume in the window */
  ohlc: boolean; hasVol: boolean;
  /** bars loaded at this bar size (window + warm-up), for the MA notes */
  bars: number;
}
const dayKey = (x: number) => Math.floor(x / 864e5);
/** Daily quote from /api/monitor (W's endpoint): the official previous close for the intraday header. */
interface Daily { last: number | null; chg: number | null; date: string | null; name: string | null }

function windowOf(s: Series, period: string, freq: string, ref?: Daily): Win | null {
  if (!s.c.length) return null;
  const b: Cols = !s.intraday && (freq === "WEEKLY" || freq === "MONTHLY") ? resampleCols(s, freq) : s;
  const { t, c } = b;
  const [la, lb] = maLens();
  const m50 = sma(c, la), m200 = sma(c, lb);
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
  const h = b.h.slice(i0), l = b.l.slice(i0), v = b.v.slice(i0);
  return {
    t: t.slice(i0), c: c.slice(i0), o: b.o.slice(i0), h, l, v, ma: [m50.slice(i0), m200.slice(i0)], last, prev,
    chg: prev != null ? last - prev : null, pct: prev ? last / prev - 1 : null, ret: base ? c[c.length - 1] / base - 1 : null,
    ohlc: hasOhlc(h, l), hasVol: v.some((x) => x != null && x > 0),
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
    const n = maLens()[k];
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
  // the session's date under a 1-day chart, as on the reference: "05 / Nov 2026"
  const dayLong: K = { key: dayKey, ord: (x) => d(x).getUTCDate(), label: (x) => `${pad2(d(x).getUTCDate())} / ${monName(x, mf)} ${d(x).getUTCFullYear()}` };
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

/** What a mini chart draws: the style (already the mountain when the window has no OHLC) and the Exibir toggles. */
interface Look { style: Style; ma: boolean; grid: boolean; prev: boolean; tag: boolean; vol: boolean }

/** The mini chart: mountain (white line over a navy fill), line, candles or OHLC bars; optional 50/200 moving
 *  averages, volume bars along the bottom, the dotted grid, the previous close as an orange dotted line and the right
 *  axis with tick arrows and a last-price tag. */
function chartSvg(w: Win, W: number, H: number, intraday: boolean, o: Look): string {
  const AX_H = 24;               // two label rows under the plot
  const top = 6, bottom = H - AX_H;
  const ohlc = needsOhlc(o.style);
  // Volume: a band of ~18% along the bottom, under the price area (the price scale never runs into it).
  const volH = o.vol && w.hasVol ? Math.max(8, Math.round((bottom - top) * 0.18)) : 0;
  const pBottom = bottom - (volH ? volH + 3 : 0);
  const plotH = pBottom - top;
  const vals: number[] = [];
  w.c.forEach((c, i) => { if (ohlc) vals.push(w.h[i] ?? c, w.l[i] ?? c); else vals.push(c); });
  if (o.ma) for (const m of w.ma) for (const x of m) if (x != null) vals.push(x);
  if (o.prev && w.prev != null) vals.push(w.prev); // a 1D chart that gapped away still shows yesterday's close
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
  const bw = usable / n;        // one bar's slot (candles, OHLC bars, volume)
  // Candles and OHLC bars sit in the middle of their slot, so the first one is not cut by the left edge.
  const X = (i: number) => (ohlc ? (i + 0.5) * bw : n === 1 ? usable / 2 : (i / (n - 1)) * usable);
  const Y = (v: number) => top + (1 - (v - lo) / (hi - lo)) * plotH;
  const f1 = (x: number) => x.toFixed(1);
  const id = `cgrid-g${++gradSeq}`;
  const parts: string[] = [];
  // fill colours in CSS (.cgrid-mt0/1, from the tokens), so a theme change repaints them
  parts.push(`<defs><linearGradient id="${id}" x1="0" y1="0" x2="0" y2="1"><stop class="cgrid-mt0" offset="0"/>`
    + `<stop class="cgrid-mt1" offset="1"/></linearGradient></defs>`);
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
  // mountain area first, then volume, the dotted grid over them (as on the reference), the previous close, the price
  const pts = w.c.map((v, i) => `${f1(X(i))},${f1(Y(v))}`);
  if (o.style === "MTN") parts.push(`<path d="M${f1(X(0))},${pBottom} L${pts.join(" L")} L${f1(X(n - 1))},${pBottom} Z" fill="url(#${id})"/>`);
  if (volH) {
    const vmax = Math.max(...w.v.map((x) => x ?? 0));
    const vw = Math.max(0.6, Math.min(8, bw * 0.7));
    let d = "";
    w.v.forEach((x, i) => {
      if (!x || x <= 0) return;
      const hgt = Math.max(0.5, (x / vmax) * volH);
      d += `M${f1(Math.max(0, X(i) - vw / 2))},${bottom}v${f1(-hgt)}h${f1(vw)}v${f1(hgt)}Z`;
    });
    if (d) parts.push(`<path class="cgrid-vol" d="${d}"/>`);
  }
  if (o.grid) {
    for (const v of ticks) parts.push(`<line class="cgrid-gl" x1="0" x2="${f1(right)}" y1="${f1(Y(v))}" y2="${f1(Y(v))}"/>`);
    for (const x of kept) parts.push(`<line class="cgrid-gl" x1="${f1(X(x.i))}" x2="${f1(X(x.i))}" y1="${top}" y2="${bottom}"/>`);
  }
  if (o.prev && w.prev != null) {
    const y = Y(w.prev);
    if (y >= top - 1 && y <= pBottom + 1) parts.push(`<line class="cgrid-prev" x1="0" x2="${f1(right)}" y1="${f1(y)}" y2="${f1(y)}"/>`);
  }
  if (ohlc) {
    // One path per colour: wicks / OHLC strokes, and candle bodies when a slot is wide enough to show one.
    const d = { up: "", dn: "", bu: "", bd: "" };
    const body = Math.max(1, Math.min(9, bw * 0.7)), tick = Math.max(1, Math.min(4, bw * 0.4));
    w.c.forEach((c, i) => {
      const op = w.o[i] ?? c, hh = w.h[i] ?? Math.max(op, c), ll = w.l[i] ?? Math.min(op, c);
      const up = c >= op, x = f1(X(i));
      let s = `M${x},${f1(Y(hh))}V${f1(Y(ll))}`;
      if (o.style === "BARS") s += `M${f1(X(i) - tick)},${f1(Y(op))}H${x}M${x},${f1(Y(c))}H${f1(X(i) + tick)}`;
      else if (bw >= 2.5) {
        const y0 = Y(Math.max(op, c)), hgt = Math.max(1, Y(Math.min(op, c)) - y0);
        d[up ? "bu" : "bd"] += `M${f1(X(i) - body / 2)},${f1(y0)}h${f1(body)}v${f1(hgt)}h${f1(-body)}Z`;
      }
      d[up ? "up" : "dn"] += s;
    });
    if (d.up) parts.push(`<path class="cgrid-wk up" d="${d.up}"/>`);
    if (d.dn) parts.push(`<path class="cgrid-wk dn" d="${d.dn}"/>`);
    if (d.bu) parts.push(`<path class="cgrid-bd up" d="${d.bu}"/>`);
    if (d.bd) parts.push(`<path class="cgrid-bd dn" d="${d.bd}"/>`);
  } else parts.push(`<polyline class="cgrid-line" points="${pts.join(" ")}"/>`);
  if (o.ma) {
    w.ma.forEach((m, k) => {
      const seg: string[] = [];
      m.forEach((v, i) => { if (v != null) seg.push(`${f1(X(i))},${f1(Y(v))}`); });
      if (seg.length > 1) parts.push(`<polyline class="cgrid-ma" style="stroke:${MA_COLORS[k]}" points="${seg.join(" ")}"/>`);
    });
  }
  // right axis: line, triangular ticks ("▸60.00"), labels; the last-price tag hides labels it would cover
  const tagY = Math.min(pBottom - 6, Math.max(top + 6, Y(w.c[n - 1])));
  parts.push(`<line class="cgrid-axis" x1="${f1(right)}" x2="${f1(right)}" y1="${top - 4}" y2="${bottom}"/>`);
  ticks.forEach((v, k) => {
    const y = Y(v);
    if (y < top - 1 || y > pBottom + 1) return;
    parts.push(`<path class="cgrid-tri" d="M${f1(right)},${f1(y - 2.5)} L${f1(right + 4)},${f1(y)} L${f1(right)},${f1(y + 2.5)} Z"/>`);
    if (!o.tag || Math.abs(y - tagY) >= 9) parts.push(`<text class="cgrid-yl" x="${f1(right + 6)}" y="${f1(y + 3)}">${labels[k]}</text>`);
  });
  if (o.tag) {
    const tw = tagText.length * CH + 6;
    parts.push(`<path class="cgrid-tag" d="M${f1(right + 1)},${f1(tagY)} L${f1(right + 5)},${f1(tagY - 6)} L${f1(right + 5 + tw)},${f1(tagY - 6)} L${f1(right + 5 + tw)},${f1(tagY + 6)} L${f1(right + 5)},${f1(tagY + 6)} Z"/>`);
    parts.push(`<text class="cgrid-tagt" x="${f1(right + 8)}" y="${f1(tagY + 3.2)}">${tagText}</text>`);
  }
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
  const fixed = /^(\d)x(\d)$/.exec(prefs().layout);
  if (fixed) return { cols: Number(fixed[1]), rows: Number(fixed[2]), size: Number(fixed[1]) * Number(fixed[2]) };
  const cols = Math.max(1, Math.min(5, Math.floor(w / MIN_CELL_W)));
  const rows = Math.max(1, Math.min(Math.floor(h / MIN_CELL_H) || 1, Math.ceil(PAGE_MAX / cols)));
  return { cols, rows, size: Math.min(PAGE_MAX, cols * rows) };
}

const signed = (x: number | null, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, d)}`);
/** Cell header icons of the reference: a pencil (edit the cell's security) and an expand arrow (open in CHART). */
const icon = (svg: string) => {
  const s = el("span", { class: "cgrid-ico", "aria-hidden": "true" });
  s.innerHTML = svg;
  return s;
};
const pencilIcon = () => icon(`<svg width="11" height="11" viewBox="0 0 11 11"><path d="M1.5 9.5 2 7.2 7.6 1.6a.8.8 0 0 1 1.1 0l.7.7a.8.8 0 0 1 0 1.1L3.8 9Z" fill="none" stroke="currentColor"/><path d="M6.6 2.6 8.4 4.4" stroke="currentColor"/></svg>`);
const expandIcon = () => icon(`<svg width="11" height="11" viewBox="0 0 11 11"><path d="M1.8 9.2 9 2M4.4 1.6H9.4V6.6" fill="none" stroke="currentColor" stroke-width="1.3"/></svg>`);
const pages = new Map<string, number>(); // first visible index per panel + source (survives period changes)

// ------------------------------------------------------------------ CGRID
register({
  name: "CGRID",
  title: ["Grade de gráficos", "Chart grid"],
  tails: [...PERIODS, ...FREQ_TAILS, "MA", "NOMA", ...STYLE_TAILS],
  usage: "CGRID [@LISTA | IBOV | IBXX | SMLL | … | GICS:<setor> | WORLD | PORT | GEQS:<triagem> | PEERS:<ticker> | TICKER …] [1D|3D|1M|3M|6M|YTD|1Y|2Y|5Y] [DAILY|WEEKLY|MONTHLY|5MIN|15MIN…] [MA] [MTN|LINE|CANDLE|BARS]",
  help: [
    "Grade de minigráficos (5 x 3 por página; menos colunas/linhas em painéis pequenos) para a lista principal do monitor (padrão), uma lista nomeada do W (@LISTA), os componentes de um índice B3 (IBOV, IBXX, SMLL… pela carteira do dia, ordenados por peso — MEMB), um setor do S&P 500 (GICS:ENERGY), os índices mundiais (WORLD), a carteira (PORT), uma triagem salva do GEQS (GEQS:nome), os pares de um ativo (PEERS:PETR4) ou tickers digitados (aceita 'AAPL US', 'BRENT CMDTY', 'IBOV.IDX'). 'Estilo do gráfico ▾' escolhe Montanha (padrão: linha sobre área sombreada), Linha, Candles ou Barras OHLC (cauda MTN, LINE, CANDLE ou BARS); um ativo só com fechamento (CDI, IPCA, PTAX, commodity pelo FRED) fica em montanha. 'Exibir ▾' liga/desliga a grade pontilhada, a linha pontilhada do fechamento anterior, o rótulo do último preço (caixa no eixo), as médias móveis e o volume (barras no pé do gráfico, quando a fonte informa); o menu fica aberto enquanto você marca, e as escolhas valem para todas as grades. Em cada gráfico: o lápis (✎) troca o ativo da célula — digite o ticker e Enter (aceita 'AAPL US', 'BRENT CMDTY'; Esc cancela): com tickers digitados, troca o ticker na lista; com uma lista do W ou um índice, vira uma edição local desta grade, guardada nas preferências (a lista do W e a carteira do índice não mudam; 'Exibir ▾ › Desfazer edições locais' volta ao original). Depois, o nome do ativo, último preço, variação do dia e % (T=), eixo à direita com o último preço destacado e eixo de datas. 'MAvgs' liga/desliga as médias móveis de 50 e 200 barras (amarelo e roxo); um quadrado vazado (sem a linha) ou meio cheio (linha só a partir de uma data) indica que o histórico não cobre aquela média no período inteiro — passe o mouse para ver o motivo. Períodos 1M a 5Y e AcA (acumulado do ano, cauda YTD) usam o fechamento diário (/api/prices; Diário/Semanal/Mensal no seletor de barra); 1D e 3D usam barras intraday (5/15 min por padrão; brapi com token, cripto via Coinbase/Binance, EUA via Tiingo; índices, commodities e câmbio via Yahoo; CDI, Selic e IPCA só têm série diária). Clique num gráfico para carregar o ativo no grupo do painel; duplo clique (ou a seta ↗) abre o CHART com o mesmo período e estilo. Até 4 consultas simultâneas; os dados ficam em cache no painel por 5 min (intraday 1 min).",
    "Grid of mini charts (5 x 3 per page; fewer columns/rows in small panels) for the main monitor list (default), a named W list (@LIST), the members of a B3 index (IBOV, IBXX, SMLL… from the portfolio of the day, by weight — MEMB), an S&P 500 sector (GICS:ENERGY), the world indices (WORLD), the portfolio (PORT), a saved GEQS screen (GEQS:name), the peers of a security (PEERS:PETR4) or typed tickers (accepts 'AAPL US', 'BRENT CMDTY', 'IBOV.IDX'). 'Chart style ▾' picks Mountain (default: a line over a shaded area), Line, Candles or OHLC bars (tail MTN, LINE, CANDLE or BARS); a close-only security (CDI, IPCA, PTAX, a FRED commodity) stays a mountain. 'Show ▾' toggles the dotted grid, the dotted previous-close line, the last-price label (box on the axis), the moving averages and volume (bars along the bottom, when the source has it); the menu stays open while you tick, and the choices apply to every grid. On each chart, the pencil (✎) changes that cell's security — type the ticker and Enter (accepts 'AAPL US', 'BRENT CMDTY'; Esc cancels): with typed tickers it replaces the ticker in the list; with a W list or an index it becomes a local edit of this grid, kept in your preferences (the W list and the index portfolio do not change; 'View ▾ › Undo local edits' restores them). Then the security name, last price, day change and % (T=), a right-hand axis with the last price tagged and a date axis. 'MAvgs' toggles the 50- and 200-bar moving averages (yellow and purple); a hollow square (no line) or a half-filled one (line only from a later date) means the history does not cover that average over the whole period — hover for the reason. Periods 1M to 5Y and YTD use daily closes (/api/prices; Daily/Weekly/Monthly in the bar-size dropdown); 1D and 3D use intraday bars (5/15 min by default; brapi with a token, crypto via Coinbase/Binance, US via Tiingo; indices, commodities and FX via Yahoo; CDI, Selic and IPCA only have a daily series). Click a chart to load the security into the panel's group; double-click (or the ↗ arrow) opens CHART with the same period and style. At most 4 requests at a time; data is cached in the panel for 5 min (intraday 1 min).",
  ],
  async render(v) {
    const { src, period, freq, ma, style } = parseTails(v.ctx.tails);
    const look: Omit<Look, "style" | "ma"> = (({ grid, prev, tag, vol }) => ({ grid, prev, tag, vol }))(prefs());
    const again = menuAgain?.panel === v.panelId ? menuAgain.menu : null;
    menuAgain = null;
    const intra = INTRADAY.has(period);
    const pid = v.panelId;
    const gen = (renders.get(pid) ?? 0) + 1;
    renders.set(pid, gen);
    // Drop this panel's cache once it stops showing CGRID (a re-render with new options keeps it).
    v.onDispose(() => setTimeout(() => { if (renders.get(pid) === gen) { caches.delete(pid); renders.delete(pid); } }, 1500));

    const go = (o: Partial<{ src: Source; period: string; freq: string; ma: boolean; style: Style }>) => {
      const s = o.src ?? src, p = o.period ?? period;
      let f = o.freq ?? freq;
      if (o.period && o.period !== period) f = INTRADAY.has(p) ? DEF_INTRA[p] : INTRADAY.has(period) ? "DAILY" : freq;
      const m = o.ma ?? ma, st = o.style ?? style;
      savePrefs({ period: p, freq: f, ma: m, style: st });
      v.retail([...srcTails(s), p, ...(f !== "DAILY" ? [f] : []), ...(m ? ["MA"] : []), ...(st !== "MTN" ? [st] : [])]);
    };
    // Filled once the grid is up (the menus can open before: while an index portfolio loads, or on an empty source).
    const loaded = new Map<string, Series>();
    const cells = new Map<string, HTMLElement>();
    let redraw = () => {};

    // ---- menus: Estilo do gráfico ▾ (one choice, re-renders) and Exibir ▾ (toggles; the menu stays open)
    // Drawn as select fields (reference 15: "Bars ▾"); the menus keep their own items (disabled styles, toggles).
    const menuBtn = (label: string, title: string, items: () => MenuItem[]) => {
      const b: HTMLElement = el("button", { type: "button", class: "cgrid-mbtn", title, "aria-haspopup": "menu", onclick: () => openMenu(b, items(), { plain: true }) },
        label);
      return b;
    };
    const styleItems = (): MenuItem[] => {
      // Candles / OHLC bars need open-high-low: greyed out once this page's securities turn out to have none.
      const ok = [...loaded.values()].filter((s) => !s.err && s.c.length);
      const noOhlc = ok.length > 0 && !ok.some((s) => s.ohlc);
      return STYLES.map(([k, pt, en, needs]) => ({
        label: t(pt, en) + (needs && noOhlc ? t(" — sem OHLC nesta página", " — no OHLC on this page") : ""),
        checked: k === style, disabled: needs && noOhlc, run: () => { if (k !== style) go({ style: k }); },
      }));
    };
    const toggleLook = (k: keyof typeof look) => {
      look[k] = !look[k];
      savePrefs({ ...look });
      redraw();
      // An item runs on mousedown, and that same mousedown then reaches the document handler that closes menus.
      setTimeout(() => { if (!v.signal.aborted) openMenu(showBtn, showItems(), { plain: true }); });
    };
    const showItems = (): MenuItem[] => {
      const nEdits = src.kind === "tickers" ? 0 : Object.keys(editsOf(src).map).length;
      return [
        { label: t("Grade pontilhada", "Dotted grid"), checked: look.grid, run: () => toggleLook("grid") },
        { label: t("Linha do fechamento anterior", "Previous close line"), checked: look.prev, run: () => toggleLook("prev") },
        { label: t("Rótulo do último preço", "Last price label"), checked: look.tag, run: () => toggleLook("tag") },
        { label: t(`Médias móveis (${maLens().join(" e ")})`, `Moving averages (${maLens().join(" and ")})`), checked: ma,
          run: () => { menuAgain = { panel: pid, menu: "show" }; go({ ma: !ma }); } },
        { label: "Volume", checked: look.vol, run: () => toggleLook("vol") },
        ...(nEdits ? [{ label: t(`Desfazer edições locais (${nEdits})`, `Undo local edits (${nEdits})`), sep: true, run: () => {
          const all = { ...prefs().edits };
          delete all[editsOf(src).key];
          savePrefs({ edits: all });
          toast(t("Edições locais desfeitas: a grade volta à fonte", "Local edits undone: the grid shows the source again"));
          v.retail(v.ctx.tails);
        } }] : []),
      ];
    };
    const styleName = (([, pt, en]) => t(pt, en))(STYLES.find((s) => s[0] === style)!);
    const styleBtn = menuBtn(styleName, `${t("Estilo do gráfico", "Chart style")}: ${styleName} — ${t("montanha, linha, candles ou barras OHLC", "mountain, line, candles or OHLC bars")}`, styleItems);
    const showBtn = menuBtn(t("Exibir", "View"), t("Grade, fechamento anterior, último preço, médias móveis, volume", "Grid, previous close, last price, moving averages, volume"), showItems);
    // Right-click on the tab or the header: both menus in one.
    v.tabMenu?.(() => [
      ...styleItems().map((it, i) => (i ? it : { ...it, head: t("ESTILO DO GRÁFICO", "CHART STYLE") })),
      ...showItems().map((it, i) => (i ? it : { ...it, head: t("EXIBIR", "VIEW"), sep: true })),
    ]);

    // ---- toolbar: Estilo do gráfico ▾ Exibir ▾  Source [kind ▾] [list ▾] Go <Prev [n] /N Next>  ·  periods  Daily ▾
    const KINDS: [Kind, string][] = [["list", t("Lista W", "W list")], ["index", t("Índice B3", "B3 index")], ["gics", t("Setor S&P 500", "S&P 500 sector")], ["world", t("Índices mundiais", "World indices")],
      ["port", t("Carteira", "Portfolio")], ["geqs", t("Triagem GEQS", "GEQS screen")], ["peers", t("Pares de", "Peers of")], ["tickers", "Tickers"]];
    let kind: Kind = src.kind;
    const kindField = el("span", { class: "cgrid-field cgrid-kind", title: t("Tipo de fonte", "Source type") }, KINDS.find((k) => k[0] === kind)![1]);
    const srcInput = el("input", { class: "cgrid-field cgrid-src", spellcheck: "false",
      title: t("Lista do W, código do índice B3 ou tickers separados por espaço — Enter ou Go", "W list, B3 index code or space-separated tickers — Enter or Go") }) as HTMLInputElement;
    const shownKey = (s: Source) => (s.kind === "tickers" ? s.tickers.join(" ") : s.kind === "port" ? t("CARTEIRA", "PORTFOLIO") : s.kind === "world" ? t("ÍNDICES", "INDICES") : s.kind === "gics" || s.kind === "geqs" ? unslug(s.key) : s.key);
    srcInput.value = shownKey(src);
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
      } else if (kind === "port" || kind === "world") go({ src: { kind, key: kind.toUpperCase(), tickers: [] } });
      else if (kind === "peers") go({ src: { kind, key: parseTickers(raw.split(/\s+/))[0], tickers: [] } });
      else if (kind === "gics" || kind === "geqs") go({ src: { kind, key: slug(raw), tickers: [] } });
      else {
        const tk = parseTickers(raw.split(/[\s,;]+/).filter(Boolean));
        go({ src: { kind: "tickers", key: tk.join(" "), tickers: tk } });
      }
    };
    srcInput.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); e.stopPropagation(); apply(); } });
    const drop = (onclick: (e: Event) => void, title: string) => el("button", { type: "button", class: "cgrid-drop", title, "aria-label": title, onclick });
    const kindDrop = drop((e) => openMenu(e.currentTarget as HTMLElement, KINDS.map(([k, label]) => ({ label, run: () => {
      kind = k;
      kindField.textContent = label;
      srcInput.value = k === "list" ? mainListName() : k === "index" ? "IBOV" : k === "port" || k === "world" ? k.toUpperCase() : k === "gics" ? "Information Technology" : k === "peers" ? (v.ctx.security ?? tickers[0] ?? "") : k === "geqs" ? "" : (src.tickers.join(" ") || "");
      sizeInput();
      if (k === "geqs") srcDrop.click();
      else if (k === "tickers" || !srcInput.value) srcInput.focus();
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
      } else if (kind === "gics") {
        try {
          const l = await readyLists();
          openMenu(anchor, Object.entries(l.gics).map(([k, tk]) => ({ label: `${k} (${tk.length})`, run: () => { srcInput.value = k; apply(); } })));
          if (!Object.keys(l.gics).length) toast(l.error ?? t("Lista GICS indisponível", "GICS list unavailable"));
        } catch (err) { toast(String((err as Error).message ?? err)); }
      } else if (kind === "geqs") {
        try {
          const s: any = await api("/api/geqs/saved", { signal: v.signal });
          if (!(s.screens ?? []).length) return toast(t("Nenhuma triagem salva: salve uma no GEQS", "No saved screen: save one in GEQS"));
          openMenu(anchor, s.screens.map((x: any) => ({ label: x.name, run: () => { srcInput.value = x.name; apply(); } })));
        } catch (err) { toast(String((err as Error).message ?? err)); }
      } else if (kind === "port" || kind === "world") apply();
      else {
        srcInput.focus();
        srcInput.select();
      }
    }, t("Escolher a lista ou o índice", "Choose the list or index"));
    const prevBtn = el("button", { type: "button", class: "btn", title: t("Página anterior (PageUp)", "Previous page (PageUp)") }, t("<Ant", "<Prev")) as HTMLButtonElement;
    const nextBtn = el("button", { type: "button", class: "btn", title: t("Próxima página (PageDown)", "Next page (PageDown)") }, t("Próx>", "Next>")) as HTMLButtonElement;
    const pageInput = el("input", { class: "field cgrid-page", inputmode: "numeric", title: t("Página — digite e Enter", "Page — type and Enter") }) as HTMLInputElement;
    const pageOf = el("span", { class: "cgrid-of" }, "/1");
    const freqs = intra ? INTRA_FREQS.map(([k, , label]) => [k, label] as [string, string]) : DAILY_FREQS.map(([k, pt, en]) => [k, t(pt, en)] as [string, string]);
    const freqSel = el("select", { class: "field cgrid-freq", title: t("Tamanho da barra", "Bar size"),
      onchange: (e: Event) => go({ freq: (e.target as HTMLSelectElement).value }) },
      freqs.map(([k, label]) => el("option", { value: k }, label))) as HTMLSelectElement;
    freqSel.value = freq;
    // Period as a select, as on the reference ("3M ▾"); each option keeps its tooltip.
    const perSel = el("select", { class: "field cgrid-persel", title: t("Período", "Period"), onchange: (e: Event) => go({ period: (e.target as HTMLSelectElement).value }) },
      PERIODS.map((p) => el("option", { value: p, title: INTRADAY.has(p) ? t("Barras intraday (brapi com token, cripto, EUA)", "Intraday bars (brapi with a token, crypto, US)")
        : p === "YTD" ? t("Acumulado do ano", "Year to date") : undefined }, perLabel(p)))) as HTMLSelectElement;
    perSel.value = period;
    // Grid size at the right (reference 15: "⊞ 3×4"): the page layout follows the panel's size.
    const dim: HTMLElement = el("button", { type: "button", class: "cgrid-mbtn cgrid-dim", "aria-haspopup": "menu", title: t("Colunas × linhas da página: automático segue o painel", "Columns × rows of the page: automatic follows the panel"),
      onclick: () => openMenu(dim, LAYOUTS.map((l) => ({ label: l ? l.replace("x", " × ") : t("Automático", "Automatic"), checked: prefs().layout === l, run: () => { savePrefs({ layout: l }); v.retail(v.ctx.tails); } })), { plain: true, alignRight: true }) });
    v.tool.replaceChildren(
      // the source controls wrap as one group in a narrow panel (never a lone "Próx>")
      el("span", { class: "cgrid-srcgrp" },
        el("span", { class: "cgrid-combo", title: t("Tipo de fonte", "Source type") }, kindField, kindDrop),
        el("span", { class: "cgrid-combo" }, srcInput, srcDrop),
        el("button", { type: "button", class: "btn", onclick: apply }, "Go")),
      perSel, freqSel, styleBtn, showBtn,
      el("span", { class: "cgrid-srcgrp" }, prevBtn, pageInput, pageOf, nextBtn),
      el("span", { class: "tb-spacer" }),
      dim,
    );
    if (again === "show") setTimeout(() => { if (!v.signal.aborted && showBtn.isConnected) openMenu(showBtn, showItems(), { plain: true }); });

    // ---- resolve the source to tickers
    const root = el("div", { class: "cgrid" });
    fill(v.body, root);
    let tickers: string[] = [...src.tickers];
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
    if (src.kind !== "list" && src.kind !== "index" && src.kind !== "tickers") {
      root.append(el("div", { class: "cgrid-msg" }, t("Carregando a lista…", "Loading the list…")));
      try {
        const r = await resolveSource(src, v.signal);
        if (v.signal.aborted) return;
        tickers = r.tickers;
        srcLabel = r.label;
        srcNote = r.note;
      } catch (e) {
        if (v.signal.aborted) return;
        return showError(v, e);
      }
    }
    if (!tickers.length) {
      if (src.kind === "port") return emptyState(v, "Nenhuma posição aberta no LEDGER", "No open position in LEDGER", ["LEDGER"]);
      return emptyState(v, "Nenhum ativo na fonte — adicione tickers no W ou digite-os no campo Fonte", "No securities in this source — add tickers in W or type them in the Source field", ["W"]);
    }
    // W list / index: the pencil's local edits show another security in a listed one's place (never one the grid
    // already shows: the grid keeps one cell per security).
    const origOf = new Map<string, string>(); // shown security -> the listed one it replaces
    if (src.kind !== "tickers") {
      const ov = editsOf(src).map;
      const seen = new Set(tickers);
      tickers = tickers.map((x) => {
        const y = ov[x];
        if (!y || seen.has(y)) return x;
        seen.add(y);
        origOf.set(y, x);
        return y;
      });
    }
    v.subtitle(`${srcLabel} · ${tickers.length} ${t("ativos", "securities")} · ${perLabel(period)}`);

    // ---- grid
    const pageKey = `${pid}|${src.kind}|${src.key}`;
    let first = Math.min(pages.get(pageKey) ?? 0, tickers.length - 1);
    let lay = { cols: 5, rows: 3, size: PAGE_MAX };
    let ctl: AbortController | null = null;
    const daily = new Map<string, Daily>(); // intraday only: official previous close per ticker
    let selected: string | null = null;

    // CHART opens on the same view: period, bar size, style and the two averages.
    const chartCmd = (id: string) => [id, "CHART", ...(intra ? [freq, period] : [period, ...(freq !== "DAILY" ? [freq] : [])]), style, ...(ma ? ["MOVAVGS", `MAS:${maLens().map((n) => `${n}S`).join(",")}`] : [])].join(" ");
    const editNote = (id: string) => {
      const orig = origOf.get(id);
      return orig ? t(`Edição local: no lugar de ${secLabel(orig)} (Exibir ▾ desfaz)`, `Local edit: shown instead of ${secLabel(orig)} (View ▾ undoes it)`) : null;
    };
    /** Pencil, Enter: the cell shows `raw` (a ticker as the command line takes it: 'AAPL US', 'BRENT CMDTY'). Typed
     *  tickers are rewritten in the tails; a W list or index cell becomes a local edit kept in pbb.cgrid. */
    const editCell = (id: string, raw: string) => {
      const tokens = raw.trim().toUpperCase().split(/[\s,;]+/).filter(Boolean);
      const nid = tokens.length ? parseTickers(tokens)[0] : "";
      if (!nid || nid === id) return;
      if (tickers.includes(nid)) return toast(t(`${secLabel(nid)} já está na grade`, `${secLabel(nid)} is already in the grid`));
      if (src.kind === "tickers") {
        const tk = tickers.map((x) => (x === id ? nid : x));
        return go({ src: { kind: "tickers", key: tk.join(" "), tickers: tk } });
      }
      const orig = origOf.get(id) ?? id;
      setEdit(editsOf(src).key, orig, nid);
      origOf.delete(id);
      if (nid !== orig) origOf.set(nid, orig);
      tickers[tickers.indexOf(id)] = nid;
      if (selected === id) selected = nid;
      const where = src.kind === "list" ? t(`a lista ${src.key} do W`, `the W list ${src.key}`) : t(`a carteira do ${src.key}`, `the ${src.key} portfolio`);
      toast(nid === orig
        ? t(`${secLabel(nid)} de volta: edição local desfeita`, `${secLabel(nid)} is back: local edit undone`)
        : t(`Edição local: ${secLabel(nid)} no lugar de ${secLabel(orig)}, só nesta grade e guardada — ${where} não muda (Exibir ▾ desfaz)`,
            `Local edit: ${secLabel(nid)} instead of ${secLabel(orig)}, in this grid only and kept — ${where} does not change (View ▾ undoes it)`), 6000);
      paintPage();
      statusLine();
    };
    /** Pencil: an amber field over the security name; Enter changes the cell's security, Esc or leaving the field cancels. */
    const startEdit = (id: string) => {
      const tk = cells.get(id)?.querySelector(".cgrid-tk");
      if (!tk) return;
      const inp = el("input", { class: "cgrid-field cgrid-edin", spellcheck: "false", "aria-label": t("Novo ativo deste gráfico", "New security for this chart"),
        title: t("Ticker como na linha de comando ('AAPL US', 'BRENT CMDTY') — Enter troca, Esc cancela", "Ticker as on the command line ('AAPL US', 'BRENT CMDTY') — Enter changes, Esc cancels") }) as HTMLInputElement;
      inp.value = id;
      let open = true;
      const close = () => { if (open) { open = false; inp.replaceWith(tk); } };
      inp.addEventListener("keydown", (e) => {
        e.stopPropagation(); // typing here never reaches the panel's or the terminal's keys
        if (e.key === "Enter") { e.preventDefault(); const raw = inp.value; close(); editCell(id, raw); }
        else if (e.key === "Escape") { e.preventDefault(); close(); }
      });
      inp.addEventListener("blur", close);
      // not a click on the cell (group link, CHART) nor the start of a drag of the [data-sec] header
      for (const ev of ["click", "dblclick", "pointerdown", "dragstart"]) inp.addEventListener(ev, (e) => e.stopPropagation());
      tk.replaceWith(inp);
      inp.focus();
      inp.select();
    };
    const [la, lb] = maLens();
    const maTitle = ma ? t(`Médias móveis ${la} (amarelo) e ${lb} (roxo) barras — clique para desligar`, `${la}- (yellow) and ${lb}-bar (purple) moving averages — click to hide`)
      : t(`Mostrar médias móveis de ${la} e ${lb} barras`, `Show ${la}- and ${lb}-bar moving averages`);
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
      tk.title = [name ? `${id} — ${name}` : id, editNote(id)].filter(Boolean).join("\n");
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
      // Candles / OHLC bars of a close-only series: the grid's default mountain instead.
      const st: Style = needsOhlc(style) && !w.ohlc ? "MTN" : style;
      plot.innerHTML = chartSvg(w, W, H, s.intraday, { ...look, style: st, ma });
      const span = `${perLabel(period)}: ${w.ret == null ? "—" : `${signed(w.ret * 100)}%`}`;
      plot.title = [`${name ? `${name} · ` : ""}${span} · ${(s.src ?? []).join(", ")}`, ...gaps.map((g) => g.note),
        st !== style ? t("sem abertura/máxima/mínima: em montanha", "no open/high/low: drawn as a mountain") : null,
        look.vol && !w.hasVol ? t("sem volume na fonte", "no volume from the source") : null].filter(Boolean).join("\n");
    };
    redraw = () => { for (const id of cells.keys()) draw(id); };
    const statusLine = () => {
      const all = [...loaded.values()];
      const srcs = [...new Set(all.flatMap((s) => s.src))];
      const ing = all.map((s) => s.ingested).filter((x): x is string => !!x).sort().pop() ?? null;
      const errs = all.filter((s) => s.err).length;
      v.status({
        source: srcs.join(", ") || undefined, ingested: ing,
        base: [srcNote, t("T= último e variação do dia", "T= last and day change"), t("clique = grupo · duplo clique = CHART", "click = group · double-click = CHART"),
          origOf.size ? t(`${origOf.size} ${origOf.size > 1 ? "edições locais" : "edição local"} (✎)`, `${origOf.size} local edit${origOf.size > 1 ? "s" : ""} (✎)`) : null,
          errs ? t(`${errs} sem dados`, `${errs} without data`) : null].filter(Boolean).join(" · "),
        ...sourceBadge(srcs[0], ing, intra ? 30 : 24 * 60),
      });
      v.setExport(() => ({
        name: "chart_grid",
        header: ["Ticker", t("Nome", "Name"), t("Último", "Last"), "Chg", "%1D", `% ${perLabel(period)}`, t("Fonte", "Source")],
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
      dim.textContent = `⊞ ${lay.cols}×${lay.rows}`;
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
          // header as on the reference: ✎ · security name (amber) · MAvgs · ↗; data-sec = the shell's right-click menu and drag
          el("div", { class: "cgrid-h1", "data-sec": id },
            el("button", { type: "button", class: `cgrid-edit ${origOf.has(id) ? "on" : ""}`,
              title: [t("Trocar o ativo deste gráfico", "Change this chart's security"), editNote(id)].filter(Boolean).join("\n"),
              onclick: (e: Event) => { e.stopPropagation(); startEdit(id); }, ondblclick: (e: Event) => e.stopPropagation() }, pencilIcon()),
            el("span", { class: "cgrid-tk", title: [id, editNote(id)].filter(Boolean).join("\n") }, secLabel(id)), maBox,
            el("button", { type: "button", class: "cgrid-pop", title: t("Abrir no CHART", "Open in CHART"),
              onclick: (e: Event) => { e.stopPropagation(); v.run(chartCmd(id)); }, ondblclick: (e: Event) => e.stopPropagation() }, expandIcon())),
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
          loaded.set(id, noSeries(id, intra, e instanceof Error ? e.message : String(e)));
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
        else redraw();
      });
    });
    ro.observe(root);
    v.onDispose(() => { ro.disconnect(); cancelAnimationFrame(raf); ctl?.abort(); });
    statusLine();
  },
});
