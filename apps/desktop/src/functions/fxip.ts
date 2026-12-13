// FXIP — FX information portal (reference: the terminal's FXIP): crimson "98) Settings", the region accordion with flags
// at the left, the slanted tabs 90) FX Markets Overview | 91) FX Forwards | 92) FX Options and Volatility | 93) Economics.
//
// Sources, and what is missing: spot, crosses, equity indices and 2-day charts from Yahoo Finance (spot falls back to the
// ECB reference fixing); rate curves and the cross-currency basis from swaps reported to the DTCC repository, the US
// Treasury, the ECB, MoF Japan, B3 and the OECD (worker fxrates.py); policy rates from the BIS; monthly reserves and PPP
// from the IMF; forecasts are FXFC's published ones; positioning from the CFTC; the calendar and the headlines are CAL's
// and NEWS's. Forwards: market points (CME, NDF, B3) or covered parity on one family of curves. Volatility: options
// reported to DTCC, ETF options (proxy) and the pair's history. Sovereign ratings: the dated rows of CRPR. What no free
// source publishes (intervention, CDS) reads "—".
import "./fxip.css";
import { spotDate } from "./fxcore";
import { terminalChrome } from "../shell/bbterm";
import { LineSeries, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import type { PricesV1 } from "../contracts.gen";
import { register, yahooEsc } from "../command";
import { flag } from "../design/marks";
import { onThemeChange } from "../design/theme";
import { date, num, signClass, srcText, t } from "../format";
import { openMenu } from "../menus";
import { boxHead, head, menuAct, numberKeys, pickField, redBar } from "../screen";
import { load, save, settings } from "../state";
import type { View } from "../types";
import { el, fill, toast } from "../ui";
import { cssVar, makeChart } from "./charts";
import {
  autoSource, bestVol, buildForwards, ccy, ccyInput, ccyMenu, CIP_NOTE, curveOf, daysBetween, FAMILY, folderTabs, fromIso, iso, fxfmCmd, isCcy, lineCanvas, loadCal, loadForwards, loadPair, loadVol, MARKET, mnemonic, modelBadge,
  pairCmd, pairCurves, pairFromTails, pairOf, pairScale, quotedAt, rateAt, suggestedBar, VOLSRC, type Family, type FwdSet, type FxForwards, type FxVol, type PairData, type RateCurve, type VolKey,
} from "./frd";
import { intraday5d, pool, split2Day } from "./markets";
import { newsPrefs } from "./newsai";
import { openStory } from "./storyreader";

// ------------------------------------------------------------------ regions, flags

interface Region { n: number; id: string; pt: string; en: string; items: string[] }
const REGIONS: Region[] = [
  { n: 1, id: "G10", pt: "G10", en: "G10", items: ["USD", "EUR", "JPY", "GBP", "CAD", "AUD", "NZD", "CHF", "DKK", "NOK", "SEK"] },
  { n: 2, id: "ASIA", pt: "Ásia", en: "Asia", items: ["CNY", "HKD", "INR", "KRW", "SGD", "TWD", "THB", "IDR", "MYR", "PHP"] },
  { n: 3, id: "EMEA", pt: "Europa/África", en: "Europe/Africa", items: ["PLN", "HUF", "CZK", "RON", "TRY", "ZAR"] },
  { n: 4, id: "LATAM", pt: "América Latina", en: "Latin America", items: ["BRL", "MXN", "CLP", "COP", "ARS"] },
  { n: 5, id: "MIDEAST", pt: "Oriente Médio", en: "Middle East", items: ["ILS", "SAR", "AED"] },
  { n: 6, id: "METALS", pt: "Metais", en: "Metals", items: ["XAU", "XAG", "XPT", "XPD"] },
];
const METALS: Record<string, { sym: string; pt: string; en: string }> = {
  XAU: { sym: "GC=F", pt: "Ouro", en: "Gold" }, XAG: { sym: "SI=F", pt: "Prata", en: "Silver" }, XPT: { sym: "PL=F", pt: "Platina", en: "Platinum" }, XPD: { sym: "PA=F", pt: "Paládio", en: "Palladium" } };
/** Names of the accordion, as the terminal writes them (countries, not currencies). */
const NAMES: Record<string, [string, string]> = {
  USD: ["EUA", "US"], EUR: ["Euro", "Euro"], JPY: ["Japão", "Japan"], GBP: ["Reino Unido", "UK"], CAD: ["Canadá", "Canada"], AUD: ["Austrália", "Australia"], NZD: ["N. Zelândia", "N. Zealand"],
  CHF: ["Suíça", "Switzerland"], DKK: ["Dinamarca", "Denmark"], NOK: ["Noruega", "Norway"], SEK: ["Suécia", "Sweden"], CNY: ["China", "China"], HKD: ["Hong Kong", "Hong Kong"], INR: ["Índia", "India"],
  KRW: ["Coreia", "Korea"], SGD: ["Singapura", "Singapore"], TWD: ["Taiwan", "Taiwan"], THB: ["Tailândia", "Thailand"], IDR: ["Indonésia", "Indonesia"], MYR: ["Malásia", "Malaysia"], PHP: ["Filipinas", "Philippines"],
  PLN: ["Polônia", "Poland"], HUF: ["Hungria", "Hungary"], CZK: ["Tchéquia", "Czechia"], RON: ["Romênia", "Romania"], TRY: ["Turquia", "Turkey"], ZAR: ["África do Sul", "South Africa"], BRL: ["Brasil", "Brazil"],
  MXN: ["México", "Mexico"], CLP: ["Chile", "Chile"], COP: ["Colômbia", "Colombia"], ARS: ["Argentina", "Argentina"], ILS: ["Israel", "Israel"], SAR: ["Arábia Saudita", "Saudi Arabia"], AED: ["Emirados", "UAE"] };
const nameOf = (c: string) => (METALS[c] ? t(METALS[c].pt, METALS[c].en) : NAMES[c] ? t(...NAMES[c]) : c);

/** Equity index of each economy (Yahoo symbol). */
const EQUITY: Record<string, string> = { USD: "^GSPC", EUR: "^STOXX50E", JPY: "^N225", GBP: "^FTSE", CAD: "^GSPTSE", AUD: "^AXJO", NZD: "^NZ50", CHF: "^SSMI", DKK: "^OMXC25", NOK: "OSEBX.OL", SEK: "^OMX",
  CNY: "000001.SS", HKD: "^HSI", INR: "^BSESN", KRW: "^KS11", SGD: "^STI", TWD: "^TWII", IDR: "^JKSE", MYR: "^KLSE", ZAR: "^J203.JO", BRL: "^BVSP", MXN: "^MXX", ARS: "^MERV", TRY: "XU100.IS", ILS: "^TA125.TA" };
const CFTC: Record<string, string> = { EUR: "099741", JPY: "097741", AUD: "232741", CAD: "090741", MXN: "095741", GBP: "096742", NZD: "112741", CHF: "092741", BRL: "102741", ZAR: "122741" };
/** Countries of the economic calendar (globalcal); the others have none. */
const CAL: Record<string, string> = { USD: "US", EUR: "EU", JPY: "JP", GBP: "GB", CAD: "CA", AUD: "AU", NZD: "NZ", CHF: "CH", NOK: "NO", SEK: "SE", CNY: "CN", HKD: "HK", INR: "IN", KRW: "KR", SGD: "SG", BRL: "BR",
  MXN: "MX", CLP: "CL", COP: "CO", ARS: "AR", TRY: "TR", ZAR: "ZA" };
const BANK: Record<string, string> = { USD: "FED", EUR: "ECB", JPY: "BOJ", GBP: "BOE", CAD: "BOC", AUD: "RBA", NZD: "RBNZ", CHF: "SNB", DKK: "DN", NOK: "NB", SEK: "RIKSBANK", BRL: "BCB", MXN: "BANXICO", CNY: "PBOC" };
/** KRNS' policy listener reads these banks' own texts; the others open the policy-rate series. */
const LISTENED = new Set(["EUR", "GBP", "JPY"]);

/** The G10 flags drawn inline (crisp at any size, no request); the others use the bundled files (marks.ts). */
const star = (cx: number, cy: number, r: number, fillc: string) => {
  let p = "";
  for (let i = 0; i < 10; i++) { const a = (Math.PI * i) / 5, q = i % 2 ? r * 0.4 : r; p += `${(cx + q * Math.sin(a)).toFixed(2)},${(cy - q * Math.cos(a)).toFixed(2)} `; }
  return `<polygon points="${p.trim()}" fill="${fillc}"/>`;
};
const rect = (x: number, y: number, w: number, h: number, f: string) => `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${f}"/>`;
const nordic = (bg: string, cross: string, inner?: string) => rect(0, 0, 28, 20, bg) + rect(8, 0, 4, 20, cross) + rect(0, 8, 28, 4, cross) + (inner ? rect(9, 0, 2, 20, inner) + rect(0, 9, 28, 2, inner) : "");
const jack = (w: number, h: number) => `<svg width="${w}" height="${h}" viewBox="0 0 60 40" preserveAspectRatio="none">${rect(0, 0, 60, 40, "#012169")}<path d="M0 0 60 40M60 0 0 40" stroke="#fff" stroke-width="8"/><path d="M0 0 60 40M60 0 0 40" stroke="#c8102e" stroke-width="3.2"/><path d="M30 0V40M0 20H60" stroke="#fff" stroke-width="13"/><path d="M30 0V40M0 20H60" stroke="#c8102e" stroke-width="7.6"/></svg>`;
const FLAGS: Record<string, () => string> = {
  USD: () => Array.from({ length: 13 }, (_, i) => rect(0, (i * 20) / 13, 28, 20 / 13 + 0.05, i % 2 ? "#fff" : "#b22234")).join("") + rect(0, 0, 12, 10.8, "#3c3b6e")
    + [2, 5, 8].flatMap((y) => [2, 5, 8, 10.4].map((x) => `<circle cx="${x}" cy="${y}" r=".7" fill="#fff"/>`)).join(""),
  EUR: () => rect(0, 0, 28, 20, "#003399") + Array.from({ length: 12 }, (_, i) => star(14 + 6.4 * Math.sin((i * Math.PI) / 6), 10 - 6.4 * Math.cos((i * Math.PI) / 6), 1.35, "#ffcc00")).join(""),
  JPY: () => rect(0, 0, 28, 20, "#fff") + '<circle cx="14" cy="10" r="6" fill="#bc002d"/>',
  GBP: () => jack(28, 20),
  CAD: () => rect(0, 0, 28, 20, "#fff") + rect(0, 0, 7, 20, "#d80621") + rect(21, 0, 7, 20, "#d80621") + '<path d="M14 3.4l1.2 2.3 1.4-.7-.5 3 1.7-1.6.5 1 1.9-.3-.7 2 1 .6-3.1 2.4.4 1.1-3.4-.4v3h-.8v-3l-3.4.4.4-1.1-3.1-2.4 1-.6-.7-2 1.9.3.5-1 1.7 1.6-.5-3 1.4.7z" fill="#d80621"/>',
  AUD: () => rect(0, 0, 28, 20, "#012169") + jack(14, 10) + star(7, 15, 2.6, "#fff") + star(21, 3.6, 1.4, "#fff") + star(18, 9, 1.4, "#fff") + star(24, 7.8, 1.4, "#fff") + star(21, 16, 1.4, "#fff") + star(22.6, 11.4, 0.8, "#fff"),
  NZD: () => rect(0, 0, 28, 20, "#012169") + jack(14, 10) + [[21, 4], [18, 9], [24, 8], [21, 16]].map(([x, y]) => star(x, y, 1.9, "#fff") + star(x, y, 1.3, "#cc142b")).join(""),
  CHF: () => rect(0, 0, 28, 20, "#da291c") + rect(12, 4, 4, 12, "#fff") + rect(8, 8, 12, 4, "#fff"),
  DKK: () => nordic("#c8102e", "#fff"),
  NOK: () => nordic("#ba0c2f", "#fff", "#00205b"),
  SEK: () => nordic("#006aa7", "#fecc02"),
};
function flagOf(c: string): HTMLElement {
  const f = FLAGS[c];
  const box = el("span", { class: "fxip-flag", "aria-hidden": "true" });
  if (f) box.innerHTML = `<svg viewBox="0 0 28 20" preserveAspectRatio="none" width="28" height="20">${f()}</svg>`;  // constant markup, no data in it
  else if (METALS[c]) box.append(el("b", {}, c.slice(1)));
  else box.append(flag(ccy(c).flag));
  return box;
}

// ------------------------------------------------------------------ data

interface UsdVal { now: number; prev: number | null; time: string | null }
interface EqVal { last: number; chg: number | null; pct: number | null }
const usdMemo = new Map<string, { at: number; v: UsdVal }>();
let usdSource = "";

/** Dollars per unit of each currency (now and at the previous close): one batch from Yahoo, the rest from the ECB fixing. */
async function usdValues(list: string[]): Promise<Map<string, UsdVal>> {
  const out = new Map<string, UsdVal>([["USD", { now: 1, prev: 1, time: null }]]);
  const want = [...new Set(list)].filter((c) => c !== "USD" && isCcy(c));
  const miss = want.filter((c) => { const h = usdMemo.get(c); if (h && Date.now() - h.at < 45_000) { out.set(c, h.v); return false; } return true; });
  if (miss.length) {
    const ids = miss.map((c) => { const [b, q] = pairOf(c, "USD"); return `${b}${q}=X.YF`; });
    const d = await api(`/api/quotes?${qs({ ids: ids.join(",") })}`, { timeoutMs: 60_000 }).catch(() => null);
    const by = new Map<string, any>((d?.rows ?? []).map((r: any) => [String(r.id), r]));
    miss.forEach((c, i) => {
      const r = by.get(ids[i]);
      if (r?.last == null || r.last <= 0) return;
      const inv = pairOf(c, "USD")[0] === "USD";
      const x: UsdVal = { now: inv ? 1 / r.last : r.last, prev: r.prev ? (inv ? 1 / r.prev : r.prev) : null, time: r.time ?? r.date ?? null };
      out.set(c, x);
      usdMemo.set(c, { at: Date.now(), v: x });
      usdSource = "Yahoo Finance";
    });
    const rest = miss.filter((c) => !out.has(c));
    if (rest.length) {
      const e = await api(`/api/fx/cross?${qs({ source: "ECB", ccys: ["EUR", "USD", ...rest.filter((c) => c !== "EUR")].join(",") })}`).catch(() => null);
      if (e) {
        const u = e.ccys.indexOf("USD");
        for (const c of rest) {
          const i = e.ccys.indexOf(c), x = e.matrix[i]?.[u];
          if (x != null) { out.set(c, { now: x, prev: e.prev_matrix?.[i]?.[u] ?? null, time: e.date }); usdSource ||= String(e.source_label); }
        }
      }
    }
  }
  return out;
}
/** The pair in market convention from dollar values: price, change and the base currency's move. */
function crossOf(m: Map<string, UsdVal>, a: string, b: string): { base: string; quote: string; last: number; prev: number | null } | null {
  const [base, quote] = pairOf(a, b);
  const x = m.get(base), y = m.get(quote);
  if (!x || !y) return null;
  return { base, quote, last: x.now / y.now, prev: x.prev && y.prev ? x.prev / y.prev : null };
}

async function yahooRows(syms: string[], signal: AbortSignal): Promise<Map<string, EqVal>> {
  const out = new Map<string, EqVal>();
  if (!syms.length) return out;
  const d = await api(`/api/quotes?${qs({ ids: syms.map((s) => `${s}.YF`).join(",") })}`, { signal, timeoutMs: 60_000 }).catch(() => null);
  for (const r of d?.rows ?? []) if (r.last != null) out.set(String(r.id).replace(/\.YF$/, ""), { last: r.last, chg: r.chg ?? null, pct: r.pct ?? null });
  return out;
}

const newsMemo = new Map<string, { at: number; p: Promise<any[]> }>();
/** The feed's headlines, or those that match a search of it (a country's own words reach further back than the first 200). */
function newsGroups(q = ""): Promise<any[]> {
  const hit = newsMemo.get(q);
  if (hit && Date.now() - hit.at < 60_000) return hit.p;
  const p = api(`/api/news?${qs({ limit: q ? 80 : 200, q: q || undefined })}`).then((d) => d.groups ?? []);
  p.catch(() => newsMemo.delete(q));
  newsMemo.set(q, { at: Date.now(), p });
  return p;
}
/** The word the feed is searched with, per currency, so a country is found even when it left the last 200 headlines. */
const SEARCH: Record<string, string> = { USD: "dólar", EUR: "euro", JPY: "Japão", GBP: "Reino Unido", CAD: "Canadá", AUD: "Austrália", NZD: "Nova Zelândia", CHF: "Suíça", DKK: "Dinamarca", NOK: "Noruega", SEK: "Suécia", CNY: "China", HKD: "Hong Kong",
  INR: "Índia", KRW: "Coreia", SGD: "Singapura", TWD: "Taiwan", THB: "Tailândia", IDR: "Indonésia", MYR: "Malásia", PHP: "Filipinas", PLN: "Polônia", HUF: "Hungria", CZK: "Tcheca", RON: "Romênia", TRY: "Turquia", ZAR: "África do Sul",
  BRL: "Brasil", MXN: "México", CLP: "Chile", COP: "Colômbia", ARS: "Argentina", ILS: "Israel", SAR: "Arábia Saudita", AED: "Emirados", XAU: "ouro", XAG: "prata", XPT: "platina", XPD: "paládio" };
/** Headlines about a currency: the general feed and the search of its word, without repeats, newest first. */
async function newsAbout(c: string): Promise<any[]> {
  const [a, b] = await Promise.all([newsGroups(), SEARCH[c] ? newsGroups(SEARCH[c]).catch(() => []) : Promise.resolve([])]);
  const seen = new Set<string>(), key = (g: any) => String(g.id ?? g.url ?? g.title);
  return [...b, ...a].filter((g) => !seen.has(key(g)) && !!seen.add(key(g))).sort((x, y) => String(y.published_at ?? y.latest ?? "").localeCompare(String(x.published_at ?? x.latest ?? "")));
}
/** Words that tie a headline to a currency's economy (accent-free, the feed is mostly in Portuguese). */
const WORDS: Record<string, RegExp> = {
  USD: /\b(dolar|eua|estados unidos|fed|fomc|treasur(y|ies)|trump|wall street|payroll)\b/, EUR: /\b(euro|bce|ecb|zona do euro|europa|europeu|alemanha|franca|italia|lagarde)\b/, JPY: /\b(iene|japao|boj|toquio|nikkei)\b/,
  GBP: /\b(libra|reino unido|boe|banco da inglaterra|britanic|londres)\b/, CAD: /\b(canada|canadense)\b/, AUD: /\b(australia|rba)\b/, NZD: /\b(nova zelandia|rbnz)\b/, CHF: /\b(suica|franco suico|snb)\b/,
  DKK: /\b(dinamarca|denmark|dinamarques|copenhague|danske)\w*\b/, NOK: /\b(noruega|norway|norges bank|oslo|noruegues)\w*\b/, SEK: /\b(suecia|sweden|riksbank|estocolmo|sueco|sueca)\w*\b/, CNY: /\b(china|yuan|pequim|pboc)\b/, HKD: /\bhong kong\b/, INR: /\bindia\b/, KRW: /\b(coreia|korea|won|seul)\b/, SGD: /\b(singapura|singapore|mas)\b/, TWD: /\b(taiwan|taipe|tsmc)\b/, THB: /\b(tailandia|thailand|baht|bangkok)\b/, IDR: /\b(indonesia|rupia|jacarta)\b/, MYR: /\b(malasia|malaysia|ringgit|kuala lumpur)\b/,
  PHP: /\b(filipinas|philippines|manila)\b/, PLN: /\b(polonia|poland|zloty|varsovia|nbp)\b/, HUF: /\b(hungria|hungary|forint|budapeste|orban)\b/, CZK: /\b(tchequia|republica tcheca|tcheca|czech|praga)\b/, RON: /\b(romenia|romania|bucareste)\b/,
  AED: /\b(emirados|uae|dubai|abu dhabi)\b/, BRL: /\b(brasil|real|copom|selic|banco central|ibovespa)\b/,
  MXN: /\bmexico\b/, CLP: /\bchile\b/, COP: /\bcolombia\b/, ARS: /\b(argentina|milei)\b/, TRY: /\bturquia\b/, ZAR: /\bafrica do sul\b/, ILS: /\bisrael\b/, SAR: /\barabia saudita\b/,
  XAU: /\bouro\b/, XAG: /\bprata\b/, XPT: /\bplatina\b/, XPD: /\bpaladio\b/ };
const plainText = (s: string) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();

const sgn = (x: number, d: number) => `${x > 0 ? "+" : ""}${num(x, d)}`;
const bp = (x: number | null) => (x == null ? "" : `${x > 0 ? "+" : ""}${num(x, 0)} bp`);
function shortDate(value?: string | null) {
  if (!value) return "—";
  const [year, month, day] = value.slice(0, 10).split("-");
  return day ? t(day + "/" + month, month + "/" + day) + "/" + year.slice(-2) : value;
}
/** "14:28" today, "10/23" otherwise. */
function clock(x: string | null | undefined): string {
  if (!x) return "";
  const loc = t("pt-BR", "en-US");
  if (/^\d{4}-\d{2}-\d{2}$/.test(x)) return shortDate(x).slice(0, 5);
  const d = new Date(x);
  if (Number.isNaN(d.getTime())) return "";
  const day = (y: Date) => new Intl.DateTimeFormat("en-CA", { timeZone: settings.tz }).format(y);
  return new Intl.DateTimeFormat(loc, { timeZone: settings.tz, ...(day(d) === day(new Date()) ? { hour: "2-digit", minute: "2-digit", hour12: false } as const : { month: "2-digit", day: "2-digit" } as const) }).format(d);
}

// ------------------------------------------------------------------ pieces

const TAB_TAILS = ["OVERVIEW", "FORWARDS", "OPTIONS", "ECON"] as const;
type TabKey = (typeof TAB_TAILS)[number];
const TABS: [TabKey, string, string][] = [["OVERVIEW", "Visão geral do câmbio", "FX Markets Overview"], ["FORWARDS", "Câmbio a termo", "FX Forwards"], ["OPTIONS", "Opções e volatilidade", "FX Options and Volatility"], ["ECON", "Economia", "Economics"]];
const FWD_TENORS = ["ON", "1W", "1M", "2M", "3M", "6M", "9M", "1Y", "2Y", "5Y", "10Y"];
const VOL_TENORS: [label: string, n: number, years: number][] = [["1W", 5, 5 / 252], ["2W", 10, 10 / 252], ["1M", 21, 1 / 12], ["2M", 42, 2 / 12], ["3M", 63, 0.25], ["6M", 126, 0.5], ["9M", 189, 0.75], ["1Y", 252, 1]];
const BASE_KEY = "pbb.fxip.base", OPT_KEY = "pbb.fxip.opts", BELL_KEY = "pbb.fxip.bells";

// ---- calendar bells: an armed event warns when its time comes, while the app is open
interface Bell { key: string; at: string; title: string; done?: boolean }
let bells: Bell[] = load<Bell[]>(BELL_KEY, []).filter((x) => Date.parse(x.at) > Date.now() - 864e5);
let bellTimer: ReturnType<typeof setInterval> | null = null;
const saveBells = () => save(BELL_KEY, bells);
function bellTick() {
  const due = bells.filter((x) => !x.done && Date.parse(x.at) <= Date.now() + 60_000);
  for (const x of due) {
    x.done = true;
    toast(`${t("Evento", "Event")}: ${x.title} · ${clock(x.at)}`, 12_000);
    try { if (typeof Notification !== "undefined" && Notification.permission === "granted") new Notification("PersonalBB", { body: `${x.title} · ${clock(x.at)}` }); } catch { /* no system notifications here */ }
  }
  if (due.length) saveBells();
  if (!bells.some((x) => !x.done) && bellTimer) { clearInterval(bellTimer); bellTimer = null; }
}
const watchBells = () => { if (!bellTimer && bells.some((x) => !x.done)) bellTimer = setInterval(bellTick, 30_000); };
watchBells();

/** The pop-out mark at the right of a section: opens its function. */
function popMark(run: () => void, title: string): HTMLElement {
  const b = el("button", { type: "button", class: "fxip-pop", title, "aria-label": title, onclick: run });
  b.innerHTML = '<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><path d="M9.5 2h4.5v4.5M14 2 7.5 8.5M12 9.5V14H2V4h4.5"/></svg>';
  return b;
}
const sect = (n: number | null, title: string, link?: { label: string; run: () => void }, ...right: (HTMLElement | null)[]) => {
  const h = boxHead(n, title, link);
  h.classList.add("fxip-sh");
  if (right.length) h.append(el("span", { class: "fa-gap" }), ...right.filter((x): x is HTMLElement => !!x));
  return h;
};
const td = (x: string | HTMLElement | null, cls = "", title?: string) => el("td", { class: `${cls}${x === "—" ? " missing" : ""}`.trim(), title }, x);
const th = (x: string, cls = "n") => el("th", { class: cls }, x);

/** A green price line on the app's chart kit, with the terminal's Track / Zoom mini toolbar and its legend. */
function priceChart(v: View, label: string, pts: { date: string; close: number }[], dp: number): HTMLElement {
  const box = el("div", { class: "fxip-chart" });
  const wrap = el("div", { class: "fxip-cw" }, box);
  if (pts.length < 2) { fill(box, el("div", { class: "empty" }, t("Sem histórico diário na fonte", "No daily history from the source"))); return wrap; }
  const last = pts[pts.length - 1];
  const read = el("span", {}, num(last.close, dp));
  const legend = el("div", { class: "fxip-clg" }, el("i", {}), `${label}  `, read);
  let track = false, zoom = false;
  // The box gets its size when it is in the panel: the chart is created on the first frame after that.
  requestAnimationFrame(() => {
    if (v.signal.aborted || !box.isConnected) return;
    const chart = makeChart(v, box);
    const line = chart.addSeries(LineSeries, { color: cssVar("--series-3"), lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false,
      priceFormat: { type: "custom", minMove: 10 ** -dp, formatter: (p: number) => num(p, dp) } });
    line.setData(pts.map((p) => ({ time: p.date as Time, value: p.close })));
    chart.applyOptions({ handleScroll: false, handleScale: false, layout: { fontSize: 10 }, crosshair: { vertLine: { visible: false, labelVisible: false }, horzLine: { visible: false, labelVisible: false } } });
    chart.timeScale().fitContent();
    v.onDispose(onThemeChange(() => { try { line.applyOptions({ color: cssVar("--series-3") }); } catch { /* chart removed */ } }));
    chart.subscribeCrosshairMove((p) => {
      const x = track ? (p.seriesData.get(line) as { value?: number } | undefined)?.value : undefined;
      read.textContent = x == null ? num(last.close, dp) : `${num(x, dp)}  ${typeof p.time === "string" ? date(p.time) : ""}`;
    });
    const mk = (text: string, on: () => boolean, flip: () => void) => {
      const b = el("button", { type: "button", class: "fxip-cb", "aria-pressed": "false", onclick: () => { flip(); b.setAttribute("aria-pressed", String(on())); } }, text);
      return b;
    };
    wrap.append(el("div", { class: "fxip-ctb" },
      mk(t("＋ Rastrear", "＋ Track"), () => track, () => { track = !track; chart.applyOptions({ crosshair: { vertLine: { visible: track, labelVisible: track }, horzLine: { visible: track, labelVisible: track } } }); }),
      mk("⌕ Zoom", () => zoom, () => { zoom = !zoom; chart.applyOptions({ handleScroll: zoom, handleScale: zoom }); if (!zoom) chart.timeScale().fitContent(); })));
  });
  wrap.append(legend);
  return wrap;
}

/** Annual bars: green up, red down, white projections (the Economics tab). */
function gdpBars(title: string, rows: { year: string; value: number | null; proj: boolean }[], label: string): HTMLElement {
  const ns = "http://www.w3.org/2000/svg";
  const L = 0, R = 23, T = 10, B = 9;
  let W = 480, H = 190;
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("class", "fxip-gdp");
  const add = (tag: string, a: Record<string, string | number>, text?: string) => { const n = document.createElementNS(ns, tag); for (const [k, x] of Object.entries(a)) n.setAttribute(k, String(x)); if (text != null) n.textContent = text; svg.append(n); };
  const vals = rows.map((r) => r.value).filter((x): x is number => x != null);
  const draw = () => {
    svg.replaceChildren();
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    if (!vals.length) return;
    const lo = Math.min(0, ...vals), hi = Math.max(0, ...vals);
    const raw = (hi - lo || 1) / 6, power = 10 ** Math.floor(Math.log10(raw));
    const tick = ([1, 2, 2.5, 5, 10].find((x) => x >= raw / power) ?? 10) * power;
    const top = hi + tick * .15, bot = lo - tick * .55;
    const y = (p: number) => T + ((top - p) / (top - bot)) * (H - T - B);
    for (let k = Math.ceil(bot / tick); k <= Math.floor(top / tick); k++) {
      const p = k * tick;
      add("line", { x1: L, x2: W - R, y1: y(p), y2: y(p), class: "g" });
      add("text", { x: W - R + 3, y: y(p) + 2, class: "ax" }, num(p, 2));
    }
    add("path", { d: `M0 ${H - B}H${W - R}V0`, class: "z", fill: "none" });
    const step = (W - L - R) / (rows.length + 1);
    rows.forEach((r, i) => {
      const x = L + (i + .61) * step;
      add("line", { x1: x + step * .39, x2: x + step * .39, y1: 0, y2: H - B, class: "g" });
      add("text", { x: x + step * .39, y: H - 2, class: "ax", "text-anchor": "middle" }, r.year);
      if (r.value == null) return;
      add("rect", { x, width: step * .78, y: Math.min(y(0), y(r.value)), height: Math.max(1, Math.abs(y(r.value) - y(0))), class: r.proj ? "proj" : r.value >= 0 ? "up" : "down" });
    });
    add("line", { x1: L, x2: W - R, y1: y(0), y2: y(0), class: "z" });
  };
  draw();
  // Drawn at the box's own size, so the labels are never stretched.
  new ResizeObserver(([e]) => {
    const w = Math.round(e.contentRect.width), h = Math.round(e.contentRect.height);
    if (w > 60 && h > 60 && (w !== W || h !== H)) { W = w; H = h; draw(); }
  }).observe(svg);
  const act = [...rows].reverse().find((r) => !r.proj && r.value != null), prj = rows.find((r) => r.proj && r.value != null);
  return el("div", { class: "fxip-gbox" }, el("div", { class: "fxip-gt" }, title), svg as unknown as HTMLElement,
    el("div", { class: "fxip-glg" }, act ? el("span", {}, el("i", { class: "up" }), `${label} ${num(act.value!, 2)}`) : null, prj ? el("span", {}, el("i", { class: "proj" }), `${t("Projeções", "Forecasts")} ${num(prj.value!, 2)}`) : null));
}

// ------------------------------------------------------------------ FXIP

register({
  name: "FXIP",
  title: ["Portal de informações de câmbio", "FX Information Portal"],
  tails: ["OVERVIEW", "FORWARDS", "OPTIONS", "ECON"],
  usage: "FXIP [OVERVIEW|FORWARDS|OPTIONS|ECON] [G10|ASIA|EMEA|LATAM|MIDEAST|METALS] [EUR]",
  help: [
    "Portal de câmbio no leiaute do terminal: à esquerda, as regiões (G10, Ásia, Europa/África, América Latina, Oriente Médio, metais) com as bandeiras; em cima, 90) Visão geral, 91) Câmbio a termo, 92) Opções e volatilidade e 93) Economia. A visão de uma região mostra spot e variação contra a moeda base (escolha no campo âmbar), juros de 3 meses, títulos de 10 anos com o spread em pontos-base, bolsa, o índice do dólar e as manchetes. Clique num país: taxas cruzadas com minigráfico de 2 dias, juros por prazo, dados-chave (juro básico, reservas, PPC, posição na CFTC), ratings e gráfico. Economia: projeções do FMI, calendário e banco central. Fontes: Yahoo Finance, swaps e opções reportados ao DTCC, Tesouro dos EUA, BCE, MoF do Japão, B3, OCDE, BIS, FMI, CFTC, Wikipedia/countryeconomy (ratings, com a data de cada ação) e as notícias do NEWS. Termo: futuros da CME, NDFs, B3 ou paridade coberta; volatilidade implícita das opções reportadas (ETF = proxy, EWMA = modelo, marcados); previsão de 3 meses é o composto do FXFC. O que nenhuma fonte gratuita publica (intervenção, CDS) fica em —.",
    "FX portal in the terminal's layout: regions at the left (G10, Asia, Europe/Africa, Latin America, Middle East, metals) with flags; on top, 90) Overview, 91) FX Forwards, 92) FX Options and Volatility and 93) Economics. A region shows spot and change against the base currency (pick it in the amber field), 3-month rates, 10-year yields with the spread in basis points, equities, the dollar index and headlines. Click a country: crosses with the 2-day chart, rates by tenor, key data (policy rate, reserves, PPP, CFTC positioning), ratings and a chart. Economics: IMF projections, calendar and central bank. Sources: Yahoo Finance, swaps and options reported to DTCC, US Treasury, ECB, MoF Japan, B3, OECD, BIS, IMF, CFTC, Wikipedia/countryeconomy (ratings, with each action's date) and NEWS's headlines. Forwards: CME futures, NDFs, B3 or covered parity; implied volatility from reported options (ETF = proxy, EWMA = model, marked); the 3-month forecast is FXFC's composite. What no free source publishes (intervention, CDS) reads —.",
  ],
  async render(v) {
    const tails = v.ctx.tails.map((x) => x.toUpperCase());
    const tab: TabKey = TAB_TAILS.find((x) => tails.includes(x)) ?? (tails.length ? "OVERVIEW" : "ECON");
    const item = !tails.length ? "EUR" : tails.find((x) => (isCcy(x) || METALS[x]) && REGIONS.some((r) => r.items.includes(x)))
      ?? (() => { const p = pairFromTails(tails.filter((x) => /[A-Z]{6}/.test(x))); return p ? (p[0] === "USD" ? p[1] : p[0]) : null; })();
    const region = REGIONS.find((r) => tails.includes(r.id)) ?? REGIONS.find((r) => item && r.items.includes(item)) ?? REGIONS[0];
    let base = load<string>(BASE_KEY, "USD");
    if (!isCcy(base)) base = "USD";
    const opts = { spark: true, auto: true, newsMacro: false, ...load<{ spark?: boolean; auto?: boolean; newsMacro?: boolean }>(OPT_KEY, {}) };
    const go = (o: { tab?: TabKey; region?: string; item?: string | null }) => {
      const tb = o.tab ?? tab, rg = o.region ?? region.id, it = o.item === undefined ? item : o.item;
      v.retail([tb, ...(rg !== "G10" ? [rg] : []), ...(it ? [it] : [])]);
    };
    const setBase = (c: string) => { base = c; save(BASE_KEY, c); v.retail(v.ctx.tails); };
    const list = [null, ...region.items];

    // ---- crimson bar and the left accordion
    terminalChrome(v, { cls: "fxip-term" });
    const strip = el("div", { class: "fxip-strip" });
    v.tool.replaceChildren(head(strip, redBar({
      acts: [menuAct(98, t("Configurações", "Settings"), () => [
        ...ccyMenu(base, setBase).map((m, i) => ({ ...m, head: i ? undefined : t("Moeda base", "Base currency") })),
        { label: t("Minigráficos de 2 dias", "2-day sparklines"), checked: opts.spark, sep: true, run: () => { save(OPT_KEY, { ...opts, spark: !opts.spark }); v.retail(v.ctx.tails); } },
        { label: t("Atualizar a cada 60 s", "Refresh every 60 s"), checked: opts.auto, run: () => { save(OPT_KEY, { ...opts, auto: !opts.auto }); v.retail(v.ctx.tails); } },
        { label: t("Notícias: só temas macro", "News: macro topics only"), checked: opts.newsMacro, run: () => { save(OPT_KEY, { ...opts, newsMacro: !opts.newsMacro }); v.retail(v.ctx.tails); } },
        { label: t("Exportar (CSV)", "Export (CSV)"), sep: true, run: () => v.exportCsv?.() },
        { label: t("Restaurar padrões", "Restore defaults"), run: () => { save(OPT_KEY, {}); save(BASE_KEY, "USD"); v.retail([]); } }])],
      right: [t("Portal de câmbio", "FX Information Portal")],
    })));
    const navItem = (c: string | null, i: number) => el("button", { type: "button", class: `fxip-it${c === item ? " on" : ""}${c ? "" : " all"}`, "aria-current": c === item ? "true" : undefined, title: `${11 + i} <GO>`, onclick: () => go({ item: c }) },
      el("span", { class: "fxip-n" }, `${11 + i})`), c ? flagOf(c) : null, el("span", { class: "fxip-nm" }, c ? nameOf(c) : t(`Todos ${region.pt}`, `All ${region.en}`)));
    const nav = el("nav", { class: "fxip-nav", "aria-label": t("Regiões", "Regions") }, ...REGIONS.flatMap((r) => [
      el("button", { type: "button", class: "fxip-rg", "aria-expanded": String(r === region), onclick: () => { if (r !== region) go({ region: r.id, item: null }); } }, `${r.n}) ${t(r.pt, r.en)}`),
      r === region ? el("div", { class: "fxip-list" }, ...list.map(navItem)) : null]));
    const main = el("div", { class: "fxip-main" });
    const main0 = item && isCcy(item) && item !== "USD" ? item : region.items.find((c) => isCcy(c) && c !== "USD") ?? "EUR";
    const foot = suggestedBar([
      { fn: "FXCA", text: ["Calcular conversões de moeda", "Calculate currency conversions"], run: () => v.run(`FXCA ${pairOf(main0, base === main0 ? "USD" : base).join("")}`) },
      { fn: "CRYP", text: ["Monitorar preços e futuros de criptomoedas", "Monitor cryptocurrency pricing & futures"], run: () => v.run("CRYPTO") },
      { fn: "FRD", text: ["Obter juros implícitos do câmbio a termo", "Get implied yields from FX forwards"], run: () => v.run(`FRD ${pairOf(main0, "USD").join("")}`) },
      { fn: "FXFC", text: ["Previsões de câmbio", "FX forecasts"], run: () => v.run(`FXFC ${pairOf(main0, "USD").join("")}`) }]);
    v.body.replaceChildren(el("div", { class: tab === "ECON" ? "fxip fxip-econ" : "fxip" }, el("div", { class: "fxip-cols" }, nav, el("div", { class: "fxip-right" },
      folderTabs(TABS.map(([k, pt, en], i) => ({ n: 90 + i, label: t(pt, en), on: k === tab, run: () => go({ tab: k }) }))), main)), tab === "ECON" ? null : foot));
    v.subtitle(item ? nameOf(item) : t(region.pt, region.en));
    if (item && isCcy(item)) {
      const [a, b] = pairOf(item, item === "USD" ? "EUR" : "USD");
      const title = v.header?.closest(".panel")?.querySelector(".ptitle");
      if (title) {
        const picker: HTMLButtonElement = el("button", { type: "button", class: "secsel fxip-picker", "aria-haspopup": "menu",
          onclick: () => openMenu(picker, REGIONS.flatMap((r) => r.items.filter(isCcy).map((code, i) => ({
            head: i === 0 ? t(r.pt, r.en) : undefined, label: code + "  " + nameOf(code), checked: code === item,
            run: () => go({ region: r.id, item: code }),
          })))) }, t(...ccy(item).name) + " Spot Curncy ▾");
        title.append(picker);
        v.onDispose(() => picker.remove());
      }
      const gauge = el("span", { class: "fxip-gauge", "aria-hidden": "true" });
      gauge.innerHTML = '<svg viewBox="0 0 22 20"><path d="M4 17a9 9 0 1 1 14 0M11 2v3M5 5l2 2M17 5l-2 2M2 11h3m12 0h3M11 15V6"/><circle cx="11" cy="13" r="1"/></svg>';
      const spark = el("span", { class: "fxip-mini" });
      const paint = (p: PairData | null, valueDate?: string) => {
        const dp = pairScale(b, p?.last ?? 1).dp, price = (x?: number | null) => x == null ? "—" : num(x, dp);
        const delta = p?.chg, ink = signClass(delta ?? null);
        const field = (label: string, value: string) => el("span", {}, el("b", {}, label), " ", value);
        strip.title = [a + "/" + b, p?.source, p?.date, p?.stale ? t("Defasado", "Stale") : null].filter(Boolean).join(" · ");
        fill(strip, el("div", {}, el("span", {}, a), el("span", { class: ink }, delta ? (delta > 0 ? "↑ " : "↓ ") + price(p?.last) : price(p?.last)),
          el("span", { class: ink }, delta == null ? "—" : sgn(delta, dp).replace(/^([+-])0\./, "$1.")), spark,
          el("span", {}, el("small", {}, b), " ", price(p?.bid), " / ", price(p?.ask), " ", el("small", {}, p?.stale ? t("Defasado", "Stale") : p?.source ?? ""))),
          el("div", {}, gauge, field(t("Às", "At"), p?.date?.includes("T") ? clock(p.date) : "—"), field(t("Ab", "Op"), price(p?.open)),
            field(t("Máx", "Hi"), price(p?.high)), field(t("Mín", "Lo"), price(p?.low)), field(t("Fech", "Close"), price(p?.prev)), valueDate ? field(t("Valor", "Value"), shortDate(valueDate)) : field(t("Data", "Date"), shortDate(p?.date))));
      };
      paint(null);
      const refresh = async () => {
        if (opts.spark) void intraday5d(pairCmd(a, b)).then((bars) => {
          if (bars.length && !v.signal.aborted) spark.replaceChildren(split2Day(bars, 158, 20, true));
        }).catch(() => undefined);
        const holidays = loadCal(a, b);
        const p = await loadPair(a, b).catch(() => null);
        if (v.signal.aborted) return;
        paint(p);
        const { cal, missing } = await holidays;
        if (!v.signal.aborted && cal && !missing.length && p?.date && !p.stale) {
          paint(p, iso(spotDate(a, b, fromIso(p.date.slice(0, 10)), cal)));
        }
      };
      void refresh();
      if (opts.auto) v.every(60_000, refresh);
    }

    const keys = new Map<number, () => void>();
    numberKeys(v, (n) => {
      if (n >= 1 && n <= REGIONS.length) { go({ region: REGIONS[n - 1].id, item: null }); return true; }
      if (n >= 11 && n < 11 + list.length) { go({ item: list[n - 11] }); return true; }
      if (n >= 90 && n <= 93) { go({ tab: TABS[n - 90][0] }); return true; }
      if (n === 98) { setTimeout(() => v.tool.querySelector<HTMLElement>('.fa-bar [data-n="98"]')?.click()); return true; }
      const k = keys.get(n);
      if (k) { k(); return true; }
      return false;
    });
    const cmd = (n: number, fn: () => void) => { keys.set(n, fn); return fn; };
    const sources = new Set<string>();
    let statusBase = "";
    const status = () => v.status({ source: [...sources].filter(Boolean).map((x) => srcText(x)).join(" · ") || "—", base: statusBase || t("atraso de minutos", "minutes delay"),
      badge: [...sources].some((x) => x.startsWith("FIXTURE")) ? "fixture" : "fresh", badgeText: [...sources].some((x) => x.startsWith("FIXTURE")) ? "FIXTURE" : t("atual", "fresh") });
    const baseRow = () => el("div", { class: "fxip-base" }, el("span", {}, t("Moeda base", "Base Currency")), ccyInput(base, setBase, t("Moeda base", "Base currency")),
      (() => { const b: HTMLElement = el("button", { type: "button", class: "fxip-ar", "aria-label": t("Escolher", "Pick"), onclick: () => openMenu(b, ccyMenu(base, setBase), { plain: true }) }, "▾"); return b; })());
    const curves = new Map<string, RateCurve | null>();
    const getCurve = async (c: string) => { const x = await curveOf(c).catch(() => null); curves.set(c, x); if (x) x.source.split(" + ").forEach((s) => sources.add(s)); return x; };
    const tenY = (c: string) => curves.get(c)?.ten?.value ?? null;

    // ---- news block (its tabs repaint in place)
    function newsBlock(first: number, tabs: [n: number, pt: string, en: string, filter: (g: any) => boolean][], moreN: number, more: { label: string; title: [string, string]; run: () => void }, start: number, about0?: string): HTMLElement {
      let cur = Math.max(0, start);
      const strip = el("div", { class: "fxip-ntabs" });
      const body = el("div", { class: "fxip-news", "data-stories": "" });
      const draw = async () => {
        fill(strip, ...tabs.map(([n, pt, en], i) => el("button", { type: "button", class: i === cur ? "on" : "", "aria-pressed": String(i === cur), onclick: () => { cur = i; void draw(); } }, el("span", { class: "n" }, `${n})`), t(pt, en))),
          el("span", { class: "fxip-more" }, el("span", { class: "n" }, `${moreN})`), `${t(...more.title)} `, el("button", { type: "button", onclick: more.run }, `| ${more.label} »`)), popMark(more.run, more.label));
        const all = await (about0 ? newsAbout(about0) : newsGroups()).catch(() => null);
        if (v.signal.aborted) return;
        if (!all) return fill(body, el("div", { class: "fxip-none" }, t("Notícias indisponíveis", "News unavailable"), " ", el("button", { type: "button", class: "btn sm", onclick: () => void draw() }, t("Tentar de novo", "Retry"))));
        const rows = all.filter(tabs[cur][3]).filter((g) => !opts.newsMacro || macro(g)).slice(0, 40);
        rows.forEach((_, i) => keys.set(first + i, () => openStory(v, rows, i, newsPrefs())));
        fill(body, ...(rows.length ? rows.map((g, i) => el("button", { type: "button", class: "fxip-hl", title: g.title, onclick: () => openStory(v, rows, i, newsPrefs()) },
          el("span", { class: "fxip-n" }, `${first + i})`), el("span", { class: "fxip-ht" }, g.title), el("span", { class: "fxip-hs" }, g.publisher ?? ""), el("span", { class: "fxip-hc" }, clock(g.published_at ?? g.latest))))
          : [el("div", { class: "fxip-none" }, t("Nenhuma manchete com esse filtro nas últimas 72 h.", "No headline matches in the last 72 h."))]));
      };
      tabs.forEach(([n], i) => keys.set(n, () => { cur = i; void draw(); }));
      keys.set(moreN, more.run);
      void draw();
      return el("div", { class: "fxip-nbox" }, strip, body);
    }
    const macro = (g: any) => (g.topics ?? []).some((x: string) => ["cambio", "juros", "inflacao", "mercados", "pib", "fiscal"].includes(x));
    const about = (c: string) => (g: any) => { const w = WORDS[c]; return !!w && w.test(plainText(`${g.title} ${g.summary ?? ""}`)); };

    // ------------------------------------------------------------ 90) overview of a region
    async function overview() {
      const ccys = [...new Set([base, ...region.items])];
      const tblBox = el("div", { class: "fxip-tb" }), chartBox = el("div", { class: "fxip-cbox" });
      fill(main, baseRow(), tblBox, chartBox, newsBlock(53, [[40, "Notícias", "News", () => true], [41, "First Word", "First Word", macro]], 42, { label: "FIRS", title: ["First Word", "First Word"], run: () => v.run("FIRS") }, 1));
      let usd = new Map<string, UsdVal>(), eq = new Map<string, EqVal>();
      const m3 = new Map<string, { value: number; proxy: boolean; title: string }>();
      const drawTable = () => {
        const b3 = m3.get(base)?.value ?? null, b10 = tenY(base);
        const rows = ccys.map((c) => {
          const x = c === base ? { base: c, quote: c, last: 1, prev: 1 } : crossOf(usd, c, base);
          // the change is the currency's own move against the base, whatever side of the quote it is on
          const mv = x && x.prev ? (x.base === c ? x.last / x.prev - 1 : x.prev / x.last - 1) : null;
          const s3 = m3.get(c), t10 = tenY(c), e = EQUITY[c] ? eq.get(EQUITY[c]) : undefined;
          const sp = (p: number | null | undefined, q: number | null) => (p == null || q == null || c === base ? null : (p - q) * 100);
          const d3 = sp(s3?.value, b3), d10 = sp(t10, b10);
          const dp = x ? pairScale(x.quote, x.last).dp : 4;
          return el("tr", { class: "fxip-go", title: nameOf(c), onclick: () => { const r = REGIONS.find((g) => g.items.includes(c)); if (r) go({ region: r.id, item: c }); } },
            td(c, "fxip-cc"), td(x ? num(x.last, dp) : "—", "n am", x && c !== base ? `${x.base}${x.quote}` : undefined), td(mv == null ? "—" : sgn(mv * 100, 2), `n ${signClass(mv)}`, t("Variação da moeda contra a base, %", "The currency's move against the base, %")),
            td(s3 ? num(s3.value, 2) : "—", `n${s3?.proxy ? " px" : ""}`, s3?.title), td(d3 == null ? "" : bp(d3), "n"),
            td(t10 == null ? "—" : num(t10, 2), "n am"), td(d10 == null ? "" : bp(d10), "n"),
            td(e ? num(e.last, 2) : "—", "n"), td(e?.pct == null ? "—" : sgn(e.pct * 100, 2), `n ${signClass(e?.pct)}`));
        });
        fill(tblBox, el("table", { class: "grid fxip-tbl" },
          el("thead", {},
            el("tr", { class: "gr" }, el("th", { colspan: "3" }, el("span", { class: "fxip-n" }, "30)"), ` ${t("Câmbio vs", "FX Rate vs")} ${base} `, el("button", { type: "button", class: "fxip-lk", onclick: cmd(30, () => v.run(`DMMV ${base}`)) }, "| DMMV »")),
              el("th", { colspan: "2" }, t("Juros de depósito", "Deposit Rates")), el("th", { colspan: "2" }, t("Títulos", "Bond Yields")), el("th", { colspan: "2" }, t("Bolsas", "Equity Indices"))),
            el("tr", {}, th("", ""), th("Spot"), th(t("% Var", "% Chg")), th("3M"), th("Spread"), th("10Y"), th("Spread"), th(t("Índice", "Index")), th(t("% Var", "% Chg")))),
          el("tbody", {}, ...rows)));
        v.setExport(() => ({ name: `fxip_${region.id}_${base}`, header: ["ccy", "spot", "chg_pct", "3m", "3m_proxy", "10y", "equity", "equity_pct"],
          rows: ccys.map((c) => { const x = c === base ? null : crossOf(usd, c, base), e = EQUITY[c] ? eq.get(EQUITY[c]) : undefined, s = m3.get(c); return [c, x?.last ?? (c === base ? 1 : null), x?.prev ? (x.base === c ? x.last / x.prev - 1 : x.prev / x.last - 1) : null, s?.value ?? null, s?.proxy ? "policy rate" : "", tenY(c), e?.last ?? null, e?.pct ?? null]; }) }));
      };
      drawTable();
      const drawChart = async () => {
        const sym = base === "USD" ? "DX-Y.NYB" : `${pairOf(base, "USD").join("")}=X`;
        const d = await api<PricesV1>(`/api/prices/${encodeURIComponent(yahooEsc(sym))}?${qs({ years: 1 })}`, { signal: v.signal }).catch(() => null);
        if (v.signal.aborted) return;
        const pts = (d?.bars ?? []).filter((b) => b.close != null).slice(-66).map((b) => ({ date: b.date, close: b.close as number }));
        const open = cmd(31, () => v.run(`${yahooEsc(sym)} CHART 6M`));
        fill(chartBox, sect(31, base === "USD" ? t("Índice do dólar dos EUA", "U.S. Dollar Index") : `${pairOf(base, "USD").join("")} ${t("à vista", "spot")}`, { label: base === "USD" ? "DXY" : "GP", run: open },
          base === "USD" ? el("span", { class: "fxip-note", title: t("Índice do dólar da ICE (DXY), do Yahoo Finance; o índice calculado aqui fica em BDXY.", "ICE dollar index (DXY), from Yahoo Finance; a computed index is in BDXY.") }, "ICE") : null, popMark(open, "GP")),
          priceChart(v, base === "USD" ? "DXY Index" : pairOf(base, "USD").join(""), pts, base === "USD" ? 2 : 4));
      };
      const load3m = async (c: string) => {
        const cv = await getCurve(c);
        if (cv?.three) m3.set(c, { value: cv.three.value, proxy: false, title: `${cv.three.source}${cv.three.kind ? ` · ${cv.three.kind}` : ""} · ${date(cv.three.date.length === 7 ? `${cv.three.date}-01` : cv.three.date)}${cv.three.n ? ` · ${t(`${cv.three.n} negócios`, `${cv.three.n} trades`)}` : ""}` });
        else if (cv?.policy != null) m3.set(c, { value: cv.policy, proxy: true, title: t("Sem taxa de 3 meses nas fontes: juro básico (BIS)", "No 3-month rate from the sources: policy rate (BIS)") });
      };
      const spots = async () => { usd = await usdValues([...ccys, "USD"]); if (usdSource) sources.add(usdSource); };
      void drawChart();
      await Promise.all([spots(), yahooRows([...new Set(ccys.map((c) => EQUITY[c]).filter(Boolean))], v.signal).then((x) => { eq = x; })]);
      if (v.signal.aborted) return;
      drawTable();
      status();
      await pool(ccys, 3, async (c) => { if (v.signal.aborted) return; await load3m(c).catch(() => undefined); if (!v.signal.aborted) drawTable(); });
      if (v.signal.aborted) return;
      status();
      if (opts.auto) {
        v.every(60_000, async () => {
          try {
            await spots();
            eq = new Map([...eq, ...await yahooRows([...new Set(ccys.map((c) => EQUITY[c]).filter(Boolean))], v.signal)]);
            if (!v.signal.aborted) drawTable();
          } catch { /* keep the previous quotes */ }
        });
      }
    }

    // ------------------------------------------------------------ 90) overview of the metals
    async function metals(only: string | null) {
      const syms = only ? [only] : region.items;
      const tb = el("div", { class: "fxip-tb" }), cb = el("div", { class: "fxip-cbox" });
      fill(main, tb, cb, newsBlock(53, [[40, "Notícias", "News", only ? about(only) : () => true], [41, "First Word", "First Word", macro]], 42, { label: "FIRS", title: ["First Word", "First Word"], run: () => v.run("FIRS") }, 0));
      const q = await yahooRows(syms.map((m) => METALS[m].sym), v.signal);
      if (v.signal.aborted) return;
      sources.add("Yahoo Finance");
      fill(tb, sect(30, t("Metais (futuro contínuo, US$)", "Metals (continuous future, US$)"), { label: "COMM", run: cmd(30, () => v.run("COMM")) }),
        el("table", { class: "grid fxip-tbl" }, el("thead", {}, el("tr", {}, th("", ""), th(t("Nome", "Name"), ""), th(t("Último", "Last")), th(t("Var", "Change")), th(t("% Var", "% Chg")))),
          el("tbody", {}, ...syms.map((m) => { const x = q.get(METALS[m].sym); return el("tr", { class: "fxip-go", onclick: () => go({ item: m }) }, td(m, "fxip-cc"), td(nameOf(m), ""), td(x ? num(x.last, 2) : "—", "n am"), td(x?.chg == null ? "—" : sgn(x.chg, 2), `n ${signClass(x?.chg)}`), td(x?.pct == null ? "—" : sgn(x.pct * 100, 2), `n ${signClass(x?.pct)}`)); }))));
      const m = only ?? syms[0];
      const d = await api<PricesV1>(`/api/prices/${encodeURIComponent(yahooEsc(METALS[m].sym))}?${qs({ years: 1 })}`, { signal: v.signal }).catch(() => null);
      if (v.signal.aborted) return;
      const open = cmd(31, () => v.run(`${yahooEsc(METALS[m].sym)} CHART 6M`));
      fill(cb, sect(31, nameOf(m), { label: "GP", run: open }, popMark(open, "GP")), priceChart(v, METALS[m].sym, (d?.bars ?? []).filter((b) => b.close != null).slice(-132).map((b) => ({ date: b.date, close: b.close as number })), 2));
      status();
    }

    // ------------------------------------------------------------ 90) one country
    async function country(c: string) {
      const others = [...new Set(["USD", "EUR", "CNY", "GBP", "CHF", "JPY", "AUD", "NZD", "CAD", "DKK", "NOK", "SEK"])].filter((x) => x !== c).slice(0, 11);
      const main2 = c === "USD" ? "EUR" : "USD";           // the pair of the chart
      const [pb, pq] = pairOf(c, main2);
      const xr = el("div", { class: "fxip-tb" }), ir = el("div", { class: "fxip-tb" }), kd = el("div", { class: "fxip-tb" }), cr = el("div", { class: "fxip-tb" }), ch = el("div", { class: "fxip-cbox" });
      fill(main, el("div", { class: "fxip-cgrid" }, el("div", { class: "fxip-cl" }, el("div", { class: "fxip-c1" }, xr, ir), ch), el("div", { class: "fxip-cr" }, kd, cr)),
        newsBlock(70, [[51, "Notícias", "News", about(c)], [52, "First Word", "First Word", (g) => macro(g) && about(c)(g)], [53, "Oficiais", "Official", (g) => g.kind === "oficial" && about(c)(g)]], 60, { label: "NEWS", title: ["Mais manchetes", "More Headlines"], run: () => v.run("NEWS") }, 0, c));
      let usd = new Map<string, UsdVal>();
      const sparks = new Map<string, SVGSVGElement>();
      const drawX = () => fill(xr, sect(30, t("Taxas de câmbio", "Exchange Rates"), { label: "WCR", run: cmd(30, () => v.run(`WCR ${c}`)) }),
        el("table", { class: "grid fxip-tbl" }, el("thead", {}, el("tr", {}, th("", ""), th(t("2 dias", "2 days"), "c"), th(t("Último", "Last")), th(t("Variação", "Change")))),
          el("tbody", {}, ...others.map((x) => {
            const p = crossOf(usd, c, x);
            const [a, b] = pairOf(c, x), dp = p ? pairScale(b, p.last).dp : 4, chg = p?.prev ? p.last - p.prev : null;
            return el("tr", { class: "fxip-go", title: `${a}${b} · ${t("gráfico (GP)", "chart (GP)")}`, onclick: () => v.run(`${pairCmd(a, b)} CHART 6M`) },
              td(`${a}${b}`, "fxip-cc"), el("td", { class: "fxip-sp" }, sparks.get(x) ?? null), td(p ? num(p.last, dp) : "—", "n am"), td(chg == null ? "—" : sgn(chg, dp), `n ${signClass(chg)}`));
          }))));
      drawX();
      const ref = base === c ? (c === "USD" ? "EUR" : "USD") : base;
      const drawI = () => {
        const cv = curves.get(c), rv = curves.get(ref);
        const rows: [string, number][] = [["ON", 0], ["1M", 1 / 12], ["3M", 0.25], ["6M", 0.5], ["12M", 1], ["2Y", 2], ["5Y", 5], ["10Y", 10]];
        fill(ir, sect(null, t("Juros", "Int Rates")), el("table", { class: "grid fxip-tbl" }, el("thead", {}, el("tr", {}, th("", ""), th(t("Taxa", "Yield")), th(`Spread`))),
          el("tbody", {}, ...rows.map(([lab, y]) => {
            const r = quotedAt(cv ?? null, y), q = quotedAt(rv ?? null, y);
            return el("tr", { title: cv ? `${cv.source}${cv.index ? ` ${cv.index}` : ""}${cv.asof ? ` · ${date(cv.asof)}` : ""} · ${t(...FAMILY[cv.family])} · ${t("spread contra", "spread vs")} ${ref}` : undefined }, td(lab, "fxip-cc"), td(r == null ? "—" : num(r, 2), "n am"), td(r == null || q == null ? "" : bp((r - q) * 100), "n am"));
          }))));
      };
      drawI();
      const kv = new Map<string, { last: string; chg: string; dir: number | null; title?: string; run?: () => void }>();
      const KD: [string, string, string][] = [["policy", "Juro básico do BC", "CB Policy Rate"], ["fix", "Fixing (BCE)", "Fixing (ECB)"], ["xccy", "Base cambial 3M (bp)", "3M X-ccy Basis (bp)"], ["res", "Reservas (US$ mi)", "FX Reserves (US$ m)"], ["respct", "Reservas (% var. anual)", "FX Reserves (% YoY)"],
        ["interv", "Intervenção", "Intervention"], ["ppp", "PPC estimada", "PPP Estimate"], ["fc", "Previsão 3M", "3M Forecast"], ["fwd", "Termo 3M", "3M Forward"], ["pos", "Posição (CFTC)", "Positioning"], ["flow", "Fluxo inst. ações", "Inst. Equity Flow"], ["eq", "Índice de ações", "Equity Index"], ["cds", "CDS 5A", "5Y CDS"]];
      const drawK = () => fill(kd, sect(null, t("Dados-chave", "Key Data")), el("table", { class: "grid fxip-tbl" }, el("thead", {}, el("tr", {}, th("", ""), th(t("Último", "Last")), th(t("Variação", "Change")))),
        el("tbody", {}, ...KD.map(([k, pt, en]) => { const x = kv.get(k); return el("tr", { class: x?.run ? "fxip-go" : undefined, onclick: x?.run, title: x?.title ?? (k === "interv" || k === "cds" ? t("Nenhuma fonte gratuita publica", "No free source publishes it") : k === "xccy" ? t("Sem swap de base negociado nos últimos pregões", "No basis swap traded in the last sessions") : k === "flow" ? t("Só o Brasil publica (B3)", "Only Brazil publishes it (B3)") : undefined) },
          td(t(pt, en), "fxip-cc"), td(x?.last ?? "—", "n am"), td(x?.chg ?? "", `n ${signClass(x?.dir)}`)); }))));
      drawK();
      const drawR = (rows: any[] | null, err?: string) => fill(cr, sect(50, t("Ratings de crédito", "Credit Ratings"), { label: "CRPR", run: cmd(50, () => v.run(`CRPR ${c}`)) }),
        err ? el("div", { class: "fxip-none" }, err) : el("table", { class: "grid fxip-tbl" }, el("thead", {}, el("tr", {}, th("", ""), th("Rating", ""), th(t("Perspectiva", "Outlook"), ""))),
          el("tbody", {}, ...["Moody's", "S&P", "Fitch"].map((a) => { const r = rows?.find((x) => x.agency === a); return el("tr", { class: r?.ref ? "fxip-go" : undefined, title: r?.rating ? `${r.source} · ${date(r.date)}` : t("sem rating na fonte", "no rating in the source"), onclick: r?.ref ? () => window.open(r.ref, "_blank", "noopener") : undefined }, td(a, "fxip-cc"), td(rows ? r?.rating ?? "—" : "…", "am"), td(rows ? (r?.outlook ? t(({ Stable: "ESTÁVEL", Positive: "POSITIVA", Negative: "NEGATIVA", Watch: "EM REVISÃO", Developing: "INDEFINIDA" } as Record<string, string>)[r.outlook] ?? String(r.outlook).toUpperCase(), String(r.outlook).toUpperCase()) : "—") : "", "am")); }))));
      drawR(null);
      const ratings = api(`/api/sovereign/ratings/${c}`, { signal: v.signal, timeoutMs: 45_000 }).then((d) => { if (v.signal.aborted) return; sources.add(String(d.source)); drawR(d.ratings); }).catch((e) => { if ((e as Error)?.name !== "AbortError" && !v.signal.aborted) drawR([], (e as Error).message); });
      const done = (k: string, x: { last: string; chg?: string; dir?: number | null; title?: string; run?: () => void } | null) => { if (x && !v.signal.aborted) { kv.set(k, { last: x.last, chg: x.chg ?? "", dir: x.dir ?? null, title: x.title, run: x.run }); drawK(); } };

      // everything below fills its own cells as it arrives; one missing source leaves its row at "—"
      const spots = usdValues([c, ...others, "USD"]).then((m) => { if (v.signal.aborted) return; usd = m; if (usdSource) sources.add(usdSource); drawX(); status(); }).catch(() => undefined);
      const chart = loadPair(pb, pq).then((p) => {
        if (v.signal.aborted) return;
        sources.add(p.source);
        const open = cmd(32, () => v.run(`${pairCmd(pb, pq)} CHART 6M`));
        fill(ch, sect(32, t(`${pb}${pq} à vista — preço de 1 ${pb} em ${pq}`, `${pb}${pq} Spot Exchange Rate - Price of 1 ${pb} in ${pq}`), { label: "GP", run: open }, popMark(open, "GP")),
          priceChart(v, t(`${pb}${pq} à vista`, `${pb}${pq} Spot Exchange Rate`), p.bars.slice(-66), pairScale(pq, p.last).dp));
        return p;
      }).catch(() => undefined);
      const rates = Promise.all([getCurve(c), getCurve(ref)]).then(async ([cv]) => {
        if (v.signal.aborted) return;
        drawI();
        if (cv?.policy != null) done("policy", { last: num(cv.policy, 3), chg: cv.policyPrev == null ? "" : sgn(cv.policy - cv.policyPrev, 3), dir: cv.policyPrev == null ? null : cv.policy - cv.policyPrev, title: t("BIS; variação contra o nível anterior", "BIS; change against the previous level"), run: cv.policySeries ? () => v.run(`SERIES ${cv.policySeries}`) : undefined });
        const p = await chart;
        const g = p ? await fwdSet(c === "USD" ? "EUR" : c).catch(() => null) : null;
        const r3 = g?.f.rows.find((r) => r.tenor === "3M");
        if (g && r3 && p) done("fwd", { last: num(r3.mid, g.f.dp), chg: sgn(r3.mid - p.last, g.f.dp), dir: r3.mid - p.last, title: `${t("Termo de 3 meses: o que os juros implicam, não uma projeção", "3-month forward: what rates imply, not a forecast")} · ${g.used === "CIP" ? CIP_NOTE(g.family) : t(...MARKET[g.used as "CME"])}`, run: () => v.run(`FRD ${g.f.base}${g.f.quote}`) });
      }).catch(() => undefined);
      // the published composite at the quarter-end nearest to three months
      const forecast = api(`/api/fxfc/${pb}${pq}`, { signal: v.signal, timeoutMs: 90_000 }).then((d) => {
        const target = Date.now() + 91 * 864e5;
        const i = d.horizons.reduce((m: number, h: any, k: number) => (Math.abs(Date.parse(h.end) - target) < Math.abs(Date.parse(d.horizons[m].end) - target) ? k : m), 0);
        const x = d.composite.values[i];
        if (x != null) done("fc", { last: num(x, pairScale(pq, x).dp), chg: sgn(x - d.spot, pairScale(pq, x).dp), dir: x - d.spot, title: t(`Composto de ${d.composite.n[i]} fontes para ${d.horizons[i].label} (${d.composite.kind === "published" ? "pesquisas e oficiais" : "com modelos"}); variação contra o spot`, `Composite of ${d.composite.n[i]} sources for ${d.horizons[i].label} (${d.composite.kind === "published" ? "surveys and official" : "with models"}); change against spot`), run: () => v.run(`FXFC ${pb}${pq}`) });
      }).catch(() => undefined);
      const fixing = api(`/api/fx/cross?${qs({ source: "ECB", ccys: [...new Set(["EUR", "USD", c])].join(",") })}`, { signal: v.signal }).then((d) => {
        const x = d.matrix[d.ccys.indexOf(pb)]?.[d.ccys.indexOf(pq)], y = d.prev_matrix?.[d.ccys.indexOf(pb)]?.[d.ccys.indexOf(pq)];
        if (x != null) { sources.add(String(d.source_label)); done("fix", { last: num(x, 5), chg: y ? sgn(x - y, 4) : "", dir: y ? x - y : null, title: `${pb}${pq} · ${date(d.date)}` }); }
      }).catch(() => undefined);
      const keyData = api(`/api/fx/keydata/${c}`, { signal: v.signal, timeoutMs: 60_000 }).then((d) => {
        const r = d.reserves;
        if (r) {
          sources.add(r.source);
          const dv = r.prev == null ? null : r.value - r.prev;
          done("res", { last: num(r.value / 1e6, 0), chg: dv == null ? "" : sgn(dv / 1e6, 0), dir: dv, title: t(`FMI (IL), reservas sem ouro · ${r.date}; variação contra ${r.prev_date ?? "—"}`, `IMF (IL), reserves without gold · ${r.date}; change against ${r.prev_date ?? "—"}`), run: () => window.open(r.url, "_blank", "noopener") });
          if (r.yoy != null) done("respct", { last: `${num(r.yoy * 100, 2)}%`, title: t(`em 12 meses até ${r.date}`, `12 months to ${r.date}`) });
        }
        const pp = d.ppp;
        if (pp) {
          // units of the currency per international dollar, shown on the pair's own side
          const side = (x: number) => (pb === "USD" ? x : 1 / x), val = side(pp.units_per_usd), prev = pp.prev ? side(pp.prev) : null;
          sources.add(pp.source);
          done("ppp", { last: num(val, 4), chg: prev == null ? "" : sgn(val - prev, 4), dir: prev == null ? null : val - prev, title: t(`FMI WEO ${pp.year}: ${pb}${pq} pela paridade do poder de compra${pp.note ? ` (${pp.note})` : ""} · publicado ${date(pp.published)}`, `IMF WEO ${pp.year}: ${pb}${pq} at purchasing-power parity${pp.note ? ` (${pp.note})` : ""} · published ${date(pp.published)}`), run: () => window.open(pp.url, "_blank", "noopener") });
        } else if (c === "USD") done("ppp", { last: num(1, 4), title: t("O dólar é o numerário da PPC do FMI", "The dollar is the numeraire of the IMF's PPP") });
        const bs = d.basis;
        if (bs) done("xccy", { last: sgn(bs.bp, 1), title: `${bs.source} · ${date(bs.date)}${bs.n ? ` · ${t(`${bs.n} negócios`, `${bs.n} trades`)}` : ""} · ${bs.years < 0.9 ? `${num(bs.years * 12, 0)}M` : `${num(bs.years, 0)}Y`}${c === "BRL" ? t(" (cupom cambial contra a SOFR)", " (onshore dollar rate against SOFR)") : ""}`, run: () => v.run(`FRD ${pb}${pq}`) });
      }).catch(() => undefined);
      const flow = c === "BRL" ? api("/api/flow", { signal: v.signal, timeoutMs: 60_000 }).then((d) => {
        const r = d.b3?.mtd?.rows?.find((x: any) => x.key === "foreign");
        if (r) { sources.add("B3"); done("flow", { last: `${sgn(r.net / 1e6, 0)} mi`, dir: r.net, title: t(`B3: saldo do estrangeiro no mês até ${date(d.b3.mtd.cutoff)}, R$`, `B3: foreigners' net month to date, ${date(d.b3.mtd.cutoff)}, R$`), run: () => v.run("FLOW") }); }
      }).catch(() => undefined) : Promise.resolve();
      const pos = CFTC[c] ? api("/api/cftc/cot", { signal: v.signal, timeoutMs: 120_000 }).then((d) => {
        const it = (d.items ?? []).find((x: any) => x.code === CFTC[c]);
        if (it?.spec != null) { sources.add("CFTC"); done("pos", { last: num(it.spec, 0), chg: it.spec_chg == null ? "" : sgn(it.spec_chg, 0), dir: it.spec_chg, title: t(`Líquido dos especuladores, contratos · ${date(d.as_of)}`, `Speculators' net, contracts · ${date(d.as_of)}`) }); }
      }).catch(() => undefined) : Promise.resolve();
      const eq = EQUITY[c] ? yahooRows([EQUITY[c]], v.signal).then((m) => { const x = m.get(EQUITY[c]); if (x) done("eq", { last: num(x.last, 2), chg: x.chg == null ? "" : sgn(x.chg, 2), dir: x.chg, title: EQUITY[c] }); }) : Promise.resolve();
      await Promise.all([spots, chart, rates, fixing, keyData, flow, forecast, ratings, pos, eq]);
      if (v.signal.aborted) return;
      status();
      if (opts.spark) await pool(others, 3, async (x) => {
        if (v.signal.aborted) return;
        const bars = await intraday5d(pairCmd(...pairOf(c, x)));
        if (bars.length && !v.signal.aborted) { sparks.set(x, split2Day(bars, 92, 18, true)); drawX(); }
      });
      if (opts.auto) {
        v.every(60_000, () => usdValues([c, ...others, "USD"]).then((m) => { if (!v.signal.aborted) { usd = m; drawX(); } }).catch(() => undefined));
      }
      v.setExport(() => ({ name: `fxip_${c}`, header: ["item", "last", "change"], rows: [...others.map((x) => { const p = crossOf(usd, c, x); return [pairOf(c, x).join(""), p?.last ?? null, p?.prev ? p.last - p.prev : null]; }), ...KD.map(([k, pt, en]) => [t(pt, en), kv.get(k)?.last ?? null, kv.get(k)?.chg ?? null])] }));
    }

    // ------------------------------------------------------------ 91) forwards
    type FwdPick = "AUTO" | "CIP" | "CME" | "SDR" | "B3";
    interface Fwd { p: PairData; f: FwdSet; used: string; family: Family | null; all: FxForwards | null; asof: string | null }
    const fwdRaw = new Map<string, { p: PairData; cb: RateCurve | null; cq: RateCurve | null; family: Family | null; all: FxForwards | null; cal: Awaited<ReturnType<typeof loadCal>>["cal"] }>();
    /** Forward set of a currency against the dollar (the dollar: EURUSD) from one source; null when that source has none. */
    async function fwdSet(c: string, pickSrc: FwdPick = "AUTO"): Promise<Fwd | null> {
      const [a, b] = pairOf(c, c === "USD" ? "EUR" : "USD"), key = a + b;
      let x = fwdRaw.get(key);
      if (!x) {
        const [p, cv, all, h] = await Promise.all([loadPair(a, b).catch(() => null), pairCurves(a, b), loadForwards(a, b).catch(() => null), loadCal(a, b)]);
        if (!p) return null;
        x = { p, cb: cv.cb, cq: cv.cq, family: cv.family, all, cal: h.cal };
        fwdRaw.set(key, x);
      }
      sources.add(x.p.source);
      const k = pickSrc === "AUTO" ? autoSource(x.all, x.cb, x.cq) : pickSrc, market = k === "CIP" ? null : x.all?.sources[k] ?? null;
      if (k !== "CIP" && !market) return null;
      if (!market && (!x.cb || !x.cq)) return null;
      const mid = x.p.bid != null && x.p.ask != null ? (x.p.bid + x.p.ask) / 2 : x.p.last;
      return { p: x.p, used: k, family: x.family, all: x.all, asof: market ? market.date : x.cb?.asof ?? null,
               f: buildForwards({ base: a, quote: b, mid, bid: x.p.bid, ask: x.p.ask, cb: x.cb, cq: x.cq, today: fromIso(iso(new Date())), cal: x.cal, market, marketName: market ? k : undefined, extend: pickSrc === "AUTO" }) };
    }
    const fwdName = (k: FwdPick) => (k === "AUTO" ? t("Automática", "Auto") : k === "CIP" ? t("Paridade (CIP)", "Parity (CIP)") : t(...MARKET[k]));
    const fwdLinks = (c: string) => el("span", { class: "fxip-lks" }, ...[["FRD", `FRD ${c === "USD" ? "EUR" : c}`], ["ALLQ", `ALLQ ${c === "USD" ? "EUR" : c}`], ["FXFM", fxfmCmd(c)]].map(([l, run]) => el("button", { type: "button", class: "fxip-lk", onclick: () => v.run(run) }, `| ${l} »`)));
    async function forwards() {
      const ccys = item && isCcy(item) ? [item] : region.items.filter((c) => isCcy(c) && c !== "USD");
      const tb = el("div", { class: "fxip-tb" }, el("div", { class: "skeleton" }, el("div"), el("div")));
      const ch = el("div", { class: "fxip-cbox" });
      let mode: "pts" | "out" | "iy" = "pts";
      fill(main, tb, ch);
      const got = new Map<string, Fwd | null>();
      let pickSrc: FwdPick = "AUTO";
      const MODES: ["pts" | "out" | "iy", string, string][] = [["pts", "Pontos a termo", "Forward points"], ["out", "Taxas a termo", "Outrights"], ["iy", "Juro implícito %", "Implied yield %"]];
      const cell = (f: FwdSet, tenor: string) => {
        const r = f.rows.find((x) => x.tenor === tenor);
        if (!r) return "—";
        return mode === "pts" ? num(r.pts, 2) : mode === "out" ? num(r.mid, f.dp + 1) : r.iy == null ? "—" : num(r.iy, 2);
      };
      const rebuild = async () => { await pool(ccys, 3, async (c) => { if (v.signal.aborted) return; got.set(c, await fwdSet(c, pickSrc).catch(() => null)); if (!v.signal.aborted) draw(); }); };
      const tipOf = (g: Fwd) => (g.used === "CIP" ? CIP_NOTE(g.family) : t(...MARKET[g.used as "CME"])) + (g.asof ? ` · ${date(g.asof)}` : "");
      const draw = () => {
        const one = item && isCcy(item) ? item : null;
        const label = one ? pairOf(one, one === "USD" ? "EUR" : "USD").join("") : "EURUSD";
        const hdr = sect(30, one ? t(`${label} a termo`, `${label} forwards`) : t("Pontos a termo contra o dólar", "Forwards against the dollar"), { label: "FRD", run: cmd(30, () => v.run(`FRD ${one ? label : pairOf(ccys[0] ?? "EUR", "USD").join("")}`)) },
          pickField(fwdName(pickSrc), () => (["AUTO", "CIP", "CME", "SDR", "B3"] as FwdPick[]).map((k) => ({ label: fwdName(k), checked: k === pickSrc, run: () => { pickSrc = k; void rebuild(); } })), "fxip-src"),
          el("span", { class: "seg sm" }, ...MODES.map(([k, pt, en]) => el("button", { type: "button", class: mode === k ? "on" : "", "aria-pressed": String(mode === k), onclick: () => { mode = k; draw(); } }, t(pt, en)))));
        if (one) {
          const g = got.get(one);
          const n = (x: number | null, d: number) => td(x == null ? "—" : num(x, d), "n am");
          fill(tb, hdr, g ? el("table", { class: "grid fxip-tbl" }, el("thead", {}, el("tr", {}, th(t("Prazo", "Tenor"), ""), th(t("Data", "Date")), th(t("Pontos", "Points")), th(t("Termo compra", "Fwd Bid")), th(t("Termo venda", "Fwd Ask")), th(t("Termo médio", "Fwd Mid")), th(t("Juro impl. %", "Impl Yld %")), th(t("Fonte", "Source"), ""))),
            el("tbody", {}, ...g.f.rows.map((r) => el("tr", { class: r.spot ? "fxip-spot" : "fxip-go", title: r.spot ? t(`Composto de ${g.p.feeds} fontes`, `Composite of ${g.p.feeds} feeds`) : tipOf(g), onclick: () => v.run(`FRD ${g.f.base}${g.f.quote}`) }, td(r.tenor, "fxip-cc"), td(date(iso(r.date)), "n am"),
              r.spot ? td("", "n") : n(r.pts, 2), n(r.bid, r.spot ? g.f.dp + 1 : g.f.fdp), n(r.ask, r.spot ? g.f.dp + 1 : g.f.fdp), n(r.mid, r.spot ? g.f.dp + 1 : g.f.fdp), td(r.iy == null ? "—" : num(r.iy, 3), "n"), td(r.spot ? "COMP" : r.src, "")))))
            : el("div", { class: "empty" }, got.has(one) ? t("Esta fonte não tem o par (ou não há curvas de juros)", "This source does not have the pair (or there are no rate curves)") : "…"));
          const pts = g?.f.rows.filter((r) => r.days > 0) ?? [];
          if (g) fill(ch, sect(31, t("Curva a termo e juros implícitos", "Forward curve and implied yields"), undefined, fwdLinks(one)), el("div", { class: "fxip-two" },
            lineCanvas(v, { xs: pts.map((r) => r.tenor), lines: [{ label: t("Taxa a termo", "Outright"), token: "--series-3", ys: pts.map((r) => r.mid) }], fmt: (x) => num(x, g.f.dp) }),
            lineCanvas(v, { xs: pts.map((r) => r.tenor), lines: [{ label: `${g.f.base} ${t("implícito", "implied")}`, token: "--series-2", ys: pts.map((r) => r.iy) }, { label: g.f.quote, token: "--series-4", ys: pts.map((r) => rateAt(g.f.cq, r.days / 365)) }], fmt: (x) => num(x, 2) })));
          return;
        }
        fill(tb, hdr, el("table", { class: "grid fxip-tbl" }, el("thead", {}, el("tr", {}, th(t("Par", "Pair"), ""), th("Spot"), ...FWD_TENORS.map((x) => th(x)), th(t("Fonte", "Source"), ""))),
          el("tbody", {}, ...ccys.map((c) => { const g = got.get(c), [a, b] = pairOf(c, "USD"); return el("tr", { class: "fxip-go", title: g ? tipOf(g) : `FRD ${a}${b}`, onclick: () => v.run(`FRD ${a}${b}`) }, td(`${a}${b}`, "fxip-cc"), td(g ? num(g.p.last, g.f.dp) : "—", "n am"), ...FWD_TENORS.map((x) => td(g ? cell(g.f, x) : "—", "n am")), td(g ? (g.used === "CIP" ? `CIP ${g.family ?? ""}` : g.used) : "—", "")); }))));
        fill(ch, sect(31, t("Curvas de juros usadas (% a.a., ACT/365)", "Rate curves used (% p.a., ACT/365)"), { label: "YIELDS", run: cmd(31, () => v.run("YIELDS")) }, fwdLinks("EUR")),
          lineCanvas(v, { xs: FWD_TENORS.slice(1), lines: ["USD", ...ccys].map((c) => [c, fwdRaw.get(pairOf(c, c === "USD" ? ccys[0] ?? "EUR" : "USD").join(""))] as const).flatMap(([c, x]) => { const cv = x ? (x.cb?.ccy === c ? x.cb : x.cq?.ccy === c ? x.cq : null) : null; return cv ? [{ c, cv }] : []; }).slice(0, 6)
            .map(({ c, cv }, i) => ({ label: c, token: `--series-${i + 1}`, ys: FWD_TENORS.slice(1).map((x) => rateAt(cv, x.endsWith("W") ? Number(x.slice(0, -1)) / 52 : x.endsWith("M") ? Number(x.slice(0, -1)) / 12 : Number(x.slice(0, -1)))) })), fmt: (x) => num(x, 2), height: 170 }));
      };
      v.setExport(() => ({ name: `fxip_forwards_${item ?? region.id}`, header: ["pair", "tenor", "date", "points", "bid", "ask", "mid", "implied_yield", "source", "as_of"],
        rows: [...got].flatMap(([, g]) => (g ? g.f.rows.map((r) => [`${g.f.base}${g.f.quote}`, r.tenor, iso(r.date), r.spot ? null : r.pts, r.bid, r.ask, r.mid, r.iy, r.src, g.asof]) : [])) }));
      statusBase = t("pontos: futuros, NDF, B3 ou paridade na mesma família de curvas", "points: futures, NDF, B3 or parity on one family of curves");
      await rebuild();
      if (!v.signal.aborted) { if (!ccys.length) fill(tb, el("div", { class: "empty" }, t("Sem pares nesta região", "No pairs in this region"))); [...fwdRaw.values()].forEach((x) => { if (x.cb) sources.add(x.cb.source); if (x.cq) sources.add(x.cq.source); }); status(); }
    }

    // ------------------------------------------------------------ 92) options and volatility
    async function options() {
      const one = item && isCcy(item) ? item : null;
      const ccys = one ? [one] : region.items.filter((c) => isCcy(c) && c !== "USD");
      const tb = el("div", { class: "fxip-tb" }, el("div", { class: "skeleton" }, el("div"), el("div"))), ch = el("div", { class: "fxip-cbox" });
      fill(main, tb, ch);
      const data = new Map<string, FxVol | null>();
      const errs = new Map<string, string>();
      const pairFor = (c: string) => pairOf(c, c === "USD" ? "EUR" : "USD");
      const row = (x: FxVol | null | undefined, k: VolKey, tn: string) => x?.sources[k]?.rows.find((r) => r.tenor === tn) ?? null;
      const mark = (k: VolKey) => (k === "etf" ? modelBadge("ETF", t("Proxy: opções do ETF da moeda, não do par", "Proxy: options on the currency's ETF, not on the pair")) : k === "ewma" ? modelBadge("EWMA", t("Modelo: EWMA(0,94) revertendo à média do histórico", "Model: EWMA(0.94) reverting to the history's average")) : null);
      const f = (x: number | null | undefined) => td(x == null ? "—" : num(x, 2), "n am");
      const draw = () => {
        if (one) {
          const x = data.get(one), [a, b] = pairFor(one);
          const s = x?.sources.sdr, e = x?.sources.etf, list = VOL_TENORS.map((z) => z[0]);
          const all = [...new Set([...list, "18M", "2Y", ...(s?.rows.map((r) => r.tenor) ?? [])])].filter((tn) => list.includes(tn) || s?.rows.some((r) => r.tenor === tn));
          fill(tb, sect(30, t(`${a}${b}: volatilidade implícita, RR e BF de 25 deltas`, `${a}${b}: implied volatility, 25-delta RR and BF`), { label: "OVML", run: cmd(30, () => v.run(`OVML ${a}${b}`)) }, fwdLinks(one)),
            !x ? el("div", { class: "empty" }, data.has(one) ? errs.get(one) ?? t("Sem volatilidade para o par", "No volatility for the pair") : "…") : el("div", { class: "fxip-two" },
              el("table", { class: "grid fxip-tbl" }, el("thead", {}, el("tr", {}, th(t("Prazo", "Tenor"), ""), th("ATM"), th("25d RR"), th("25d BF"), th(t("Faixa", "Range")), th("n"), th(t("Nocional", "Notional")), th(t("Sessão", "Session")), th(t("Realizada", "Realized")), th("EWMA"))),
                el("tbody", {}, ...all.map((tn) => { const r = row(x, "sdr", tn), h = row(x, "real", tn), m = row(x, "ewma", tn); return el("tr", { title: r ? `${srcText(s!.source)} · ${t(`${r.n} negócios perto do termo, ${r.trades} no prazo`, `${r.n} trades near the forward, ${r.trades} at the maturity`)}${r.smile_n ? ` · ${t(`sorriso de ${r.smile_n} strikes`, `smile of ${r.smile_n} strikes`)}` : ""}` : t("Nenhuma opção reportada neste prazo nas últimas três sessões", "No option reported at this maturity in the last three sessions") }, td(tn, "fxip-cc"), f(r?.atm), td(r?.rr == null ? "—" : sgn(r.rr, 2), `n ${signClass(r?.rr)}`), f(r?.bf), td(r && r.lo !== r.hi ? `${num(r.lo, 1)}–${num(r.hi, 1)}` : "", "n"), td(r ? String(r.n) : "—", "n"), td(r?.notional ? `${num(r.notional / 1e6, 0)} mi ${a}` : "—", "n"), td(r?.session ? date(r.session) : "—", "n"), f(h?.atm), f(m?.atm)); }))),
              lineCanvas(v, { xs: list, lines: [{ label: t("Implícita (DTCC)", "Implied (DTCC)"), token: "--series-2", ys: list.map((tn) => row(x, "sdr", tn)?.atm ?? null) }, { label: t("Realizada", "Realized"), token: "--series-3", ys: list.map((tn) => row(x, "real", tn)?.atm ?? null) }, { label: "EWMA", token: "--series-8", ys: list.map((tn) => row(x, "ewma", tn)?.atm ?? null), dash: true }], fmt: (y) => num(y, 1), height: 190 })),
            e ? el("div", {}, sect(null, t(`Opções de ${e.symbol} (proxy)`, `${e.symbol} options (proxy)`), { label: "OPTUS", run: () => v.run(`OPTUS ${e.symbol}`) }, mark("etf")), el("table", { class: "grid fxip-tbl" }, el("thead", {}, el("tr", {}, th(t("Vencimento", "Expiry"), ""), th("ATM"), th("25d RR"), th("25d BF"), th("n"), th("OI"))),
              el("tbody", {}, ...e.rows.map((r) => el("tr", { title: `${srcText(e.source)} · ${date(e.date)}` }, td(date(r.tenor), "fxip-cc"), f(r.atm), td(r.rr == null ? "—" : sgn(r.rr, 2), `n ${signClass(r.rr)}`), f(r.bf), td(String(r.n ?? ""), "n"), td(r.oi ? num(r.oi, 0) : "—", "n")))))) : null);
          return;
        }
        const T = ["1W", "1M", "3M", "6M", "1Y"];
        fill(tb, sect(30, t("Volatilidade implícita (opções DTCC) e realizada, % a.a.", "Implied (DTCC options) and realized volatility, % p.a."), { label: "ALLQ", run: cmd(30, () => v.run(`ALLQ ${pairFor(ccys[0] ?? "EUR").join("")}`)) }),
          el("table", { class: "grid fxip-tbl" },
            el("thead", {}, el("tr", { class: "gr" }, el("th", {}), el("th", { colspan: "5" }, t("Implícita ATM", "Implied ATM")), el("th", {}, "RR"), el("th", {}, "BF"), el("th", { colspan: "5" }, t("Realizada", "Realized"))),
              el("tr", {}, th(t("Par", "Pair"), ""), ...T.map((x) => th(x)), th("3M"), th("3M"), ...T.map((x) => th(x)))),
            el("tbody", {}, ...ccys.map((c) => { const x = data.get(c); const r3 = row(x, "sdr", "3M"); return el("tr", { class: "fxip-go", title: errs.get(c) ?? (x?.sources.sdr ? `${srcText(x.sources.sdr.source)} · ${date(x.sources.sdr.date)} · ${t(`${x.sources.sdr.read} opções lidas`, `${x.sources.sdr.read} options read`)}` : t("sem opções reportadas", "no options reported")), onclick: () => go({ item: c }) }, td(pairFor(c).join(""), "fxip-cc"), ...T.map((tn) => f(row(x, "sdr", tn)?.atm)), td(r3?.rr == null ? "—" : sgn(r3.rr, 2), `n ${signClass(r3?.rr)}`), f(r3?.bf), ...T.map((tn) => f(row(x, "real", tn)?.atm))); }))));
      };
      v.setExport(() => ({ name: `fxip_vol_${one ?? region.id}`, header: ["pair", "source", "tenor", "atm", "rr25", "bf25", "n", "date"], rows: [...data].flatMap(([c, x]) => (Object.keys(x?.sources ?? {}) as VolKey[]).flatMap((k) => x!.sources[k]!.rows.map((r) => [pairFor(c).join(""), k, r.tenor, r.atm, r.rr, r.bf, r.n, r.date]))) }));
      await pool(ccys, 3, async (c) => { if (v.signal.aborted) return; const x = await loadVol(...pairFor(c)).catch((e) => { errs.set(c, (e as Error).message); return null; }); data.set(c, x); for (const s of Object.values(x?.sources ?? {})) if (s && !s.model) sources.add(s.source); if (!v.signal.aborted) draw(); });
      if (v.signal.aborted) return;
      // the distribution around the forward (what FXFM shows), with the best volatility the pair has
      const c = one ?? (ccys.includes("EUR") ? "EUR" : ccys[0]);
      const g = c ? await fwdSet(c).catch(() => null) : null, x = c ? data.get(c) ?? null : null, k = bestVol(x);
      if (v.signal.aborted) return;
      if (g && x && k) {
        const tn = ["1W", "1M", "3M", "6M", "1Y"].map((z) => ({ z, r: g.f.rows.find((r) => r.tenor === z), vv: (x.sources[k]!.rows.find((r) => r.tenor === z) ?? null)?.atm ?? null })).filter((y): y is { z: string; r: NonNullable<typeof y.r>; vv: number } => !!y.r && y.vv != null);
        const band = (z: number) => tn.map((y) => y.r.mid * Math.exp(z * (y.vv / 100) * Math.sqrt(daysBetween(g.f.spot, y.r.date) / 365)));
        if (tn.length) fill(ch, sect(32, t(`Faixas de ${g.f.base}${g.f.quote} em torno do termo`, `Ranges of ${g.f.base}${g.f.quote} around the forward`), { label: "FXFM", run: cmd(32, () => v.run(fxfmCmd(c))) }, el("span", { class: "fxip-note" }, t(...VOLSRC[k])), mark(k)),
          el("div", { class: "fxip-two" }, el("table", { class: "grid fxip-tbl" }, el("thead", {}, el("tr", {}, th(t("Prazo", "Tenor"), ""), ...["−2σ", "−1σ", t("Termo", "Forward"), "+1σ", "+2σ"].map((y) => th(y)))),
            el("tbody", {}, ...tn.map((y, i) => el("tr", { title: `σ ${num(y.vv, 2)}%` }, td(y.z, "fxip-cc"), ...[-2, -1, 0, 1, 2].map((z) => td(num(band(z)[i], g.f.dp), z ? "n am" : "n")))))),
          lineCanvas(v, { xs: ["SP", ...tn.map((y) => y.z)], lines: ([[2, "--series-5", true], [1, "--series-8", true], [0, "--series-3", false], [-1, "--series-8", true], [-2, "--series-5", true]] as [number, string, boolean][]).map(([z, token, dash]) => ({ label: z ? `${z > 0 ? "+" : "−"}${Math.abs(z)}σ` : t("Termo", "Fwd"), token, dash, ys: [g.p.last, ...band(z)] })), fmt: (y) => num(y, g.f.dp), height: 170 })));
      }
      statusBase = t("implícita: opções reportadas ao DTCC; ETF = proxy; EWMA = modelo", "implied: options reported to DTCC; ETF = proxy; EWMA = model");
      status();
    }

    // ------------------------------------------------------------ 91) / 92) metals: COMEX strip and volatility
    async function metalsForwards() {
      const m = item && METALS[item] ? item : "XAU", root = METALS[m].sym.split("=")[0];
      const tb = el("div", { class: "fxip-tb" }, el("div", { class: "skeleton" }, el("div"), el("div"))), ch = el("div", { class: "fxip-cbox" });
      fill(main, tb, ch);
      try {
        const d = await api(`/api/comm/curve/${root}`, { signal: v.signal, timeoutMs: 60_000 });
        if (v.signal.aborted) return;
        sources.add(d.source);
        const rows: any[] = (d.contracts ?? []).filter((r: any) => r.value != null);
        const front = rows[0]?.value ?? null;
        fill(tb, sect(30, t(`${nameOf(m)}: futuros da COMEX/NYMEX (${d.unit})`, `${nameOf(m)}: COMEX/NYMEX futures (${d.unit})`), { label: "CCRV", run: cmd(30, () => v.run(`CCRV ${root}`)) }, ...["XAU", "XAG", "XPT", "XPD"].map((k) => el("button", { type: "button", class: `fxip-lk${k === m ? " on" : ""}`, onclick: () => go({ item: k }) }, k))),
          el("table", { class: "grid fxip-tbl" }, el("thead", {}, el("tr", {}, th(t("Contrato", "Contract"), ""), th(t("Vencimento", "Expiry")), th(t("Último", "Last")), th(t("Var", "Change")), th(t("Contra o 1º", "vs front")), th(t("Implícito a.a.", "Implied p.a.")), th(t("Volume", "Volume")), th(t("Data", "Date")))),
            el("tbody", {}, ...rows.map((r) => { const days = front != null && rows[0].expiry ? (Date.parse(r.expiry) - Date.parse(rows[0].expiry)) / 864e5 : 0, carry = front && days > 0 ? ((r.value / front - 1) * 365 * 100) / days : null; return el("tr", { title: r.kind === "settle" ? t("ajuste", "settlement") : t("último negócio", "last trade") }, td(r.symbol, "fxip-cc"), td(date(r.expiry), "n am"), td(num(r.value, 2), "n am"), td(r.prev ? sgn(r.value - r.prev, 2) : "—", `n ${signClass(r.prev ? r.value - r.prev : null)}`), td(front && r !== rows[0] ? sgn(r.value - front, 2) : "—", "n"), td(carry == null ? "—" : `${num(carry, 2)}%`, "n"), td(r.volume != null ? num(r.volume, 0) : "—", "n"), td(date(r.date), "n am")); }))));
        fill(ch, sect(31, t("Curva de futuros", "Futures curve"), { label: "CCRV", run: cmd(31, () => v.run(`CCRV ${root}`)) }), lineCanvas(v, { xs: rows.map((r) => r.month), lines: [{ label: nameOf(m), token: "--series-3", ys: rows.map((r) => r.value) }], fmt: (x) => num(x, 2), height: 190 }));
        v.setExport(() => ({ name: `fxip_metals_${m}`, header: ["contract", "expiry", "last", "prev", "kind", "date"], rows: rows.map((r) => [r.symbol, r.expiry, r.value, r.prev, r.kind, r.date]) }));
      } catch (e) {
        if ((e as Error)?.name === "AbortError" || v.signal.aborted) return;
        fill(tb, el("div", { class: "err", role: "alert" }, el("div", {}, (e as Error).message), el("button", { type: "button", class: "btn sm", onclick: () => void metalsForwards() }, t("Tentar de novo", "Retry"))));
      }
      status();
    }
    async function metalsOptions() {
      const m = item && METALS[item] ? item : "XAU";
      const tb = el("div", { class: "fxip-tb" }, el("div", { class: "skeleton" }, el("div"), el("div"))), ch = el("div", { class: "fxip-cbox" });
      fill(main, tb, ch);
      const etf = m === "XAU" ? "GLD" : m === "XAG" ? "SLV" : null;
      const x = etf ? await loadVol(m, "USD").catch((e) => { toast((e as Error).message); return null; }) : null;
      if (v.signal.aborted) return;
      const e = x?.sources.etf;
      const f = (y: number | null | undefined) => td(y == null ? "—" : num(y, 2), "n am");
      if (e) sources.add(e.source);
      fill(tb, sect(30, e ? t(`${nameOf(m)}: opções de ${e.symbol} (proxy), % a.a.`, `${nameOf(m)}: ${e.symbol} options (proxy), % p.a.`) : t(`${nameOf(m)}: volatilidade`, `${nameOf(m)}: volatility`), e ? { label: "OPTUS", run: cmd(30, () => v.run(`OPTUS ${e.symbol}`)) } : undefined, e ? modelBadge("ETF", t("Proxy: opções do ETF, não do metal à vista", "Proxy: options on the ETF, not on spot metal")) : null, ...["XAU", "XAG", "XPT", "XPD"].map((k) => el("button", { type: "button", class: `fxip-lk${k === m ? " on" : ""}`, onclick: () => go({ item: k }) }, k))),
        e ? el("table", { class: "grid fxip-tbl" }, el("thead", {}, el("tr", {}, th(t("Vencimento", "Expiry"), ""), th("ATM"), th("25d RR"), th("25d BF"), th("n"), th("OI"))), el("tbody", {}, ...e.rows.map((r) => el("tr", { title: `${srcText(e.source)} · ${date(e.date)}` }, td(date(r.tenor), "fxip-cc"), f(r.atm), td(r.rr == null ? "—" : sgn(r.rr, 2), `n ${signClass(r.rr)}`), f(r.bf), td(String(r.n ?? ""), "n"), td(r.oi ? num(r.oi, 0) : "—", "n")))))
          : el("div", { class: "empty" }, etf ? t("Nenhuma fonte respondeu com a cadeia de opções do ETF.", "No source answered with the ETF's option chain.") : t("Sem opções de ETF líquidas para este metal: veja a volatilidade do futuro abaixo.", "No liquid ETF options for this metal: see the future's volatility below.")));
      const d = await api<PricesV1>(`/api/prices/${encodeURIComponent(yahooEsc(METALS[m].sym))}?${qs({ years: 2 })}`, { signal: v.signal }).catch(() => null);
      if (v.signal.aborted) return;
      const cl = (d?.bars ?? []).filter((b) => b.close != null && b.close > 0).map((b) => b.close as number);
      const rv = VOL_TENORS.map(([lab, n]) => { const r = cl.slice(1).map((y, i) => Math.log(y / cl[i])).slice(-n), mean = r.reduce((p, q) => p + q, 0) / (r.length || 1); return { lab, vol: r.length < Math.min(n, 5) ? null : Math.sqrt((r.reduce((p, q) => p + (q - mean) ** 2, 0) / Math.max(1, r.length - 1)) * 252) * 100 }; });
      if (cl.length) sources.add("Yahoo Finance");
      fill(ch, sect(31, t(`Volatilidade realizada do futuro (${METALS[m].sym})`, `Realized volatility of the future (${METALS[m].sym})`), m === "XAU" ? { label: "GVZ", run: cmd(31, () => v.run("GVZ HIVG")) } : { label: "GP", run: cmd(31, () => v.run(`${yahooEsc(METALS[m].sym)} CHART 6M`)) }),
        cl.length > 60 ? lineCanvas(v, { xs: rv.map((r) => r.lab), lines: [{ label: t("Realizada", "Realized"), token: "--series-3", ys: rv.map((r) => r.vol) }], fmt: (y) => num(y, 1), height: 190 }) : el("div", { class: "empty" }, t("Sem histórico diário na fonte", "No daily history from the source")));
      status();
    }

    // ------------------------------------------------------------ 93) economics
    async function economics() {
      const c = item && isCcy(item) ? item : base;
      const iso3 = ccy(c).iso3, nm = c === "EUR" ? t("Zona do euro", "Eurozone") : nameOf(c);
      const fc = el("div", { class: "fxip-tb" }, el("div", { class: "skeleton" }, el("div"), el("div"))), gd = el("div", { class: "fxip-gd" }), ca = el("div", { class: "fxip-cal" }), nw = el("div", { class: "fxip-nbox" }), bk = el("div", { class: "fxip-tb" });
      fill(main, el("div", { class: "fxip-e1" }, fc, gd), ca, el("div", { class: "fxip-e3" }, nw, bk));
      const ROWS: [n: number, key: string, pt: string, en: string][] = [[31, "NGDP_RPCH", "PIB real", "Real GDP"], [32, "PCPIPCH", "Inflação", "CPI"], [33, "LUR", "Desemprego", "Unemploy"], [34, "BCA_NGDPD", "Conta corrente", "Curr Acc Bal"],
        [35, "GGXCNL_NGDP", "Resultado fiscal", "Budget Bal"], [36, "@3m", "Juro de 3 meses", "3-Month Rate"], [37, "@10y", "Juro do título", "Bond Yield"], [38, "@fx", "Câmbio", "Exchange Rate"]];
      let weo: any = null, weoErr = false, sel = "NGDP_RPCH";
      const extra: Record<string, { v: string; d: string; run: () => void }> = {};
      let resolveNext: (x: string | null) => void = () => undefined;
      const nextDecision = new Promise<string | null>((r) => { resolveNext = r; });
      const yr = String(new Date().getFullYear());
      const draw = () => {
        const row = (k: string) => weo?.rows.find((r: any) => r.key === k);
        const lastYear = (k: string): string | null => { const r = row(k); return r ? [...weo.years].reverse().find((y: string) => y <= yr && r.values[y] != null) ?? null : null; };
        fill(fc, sect(30, t("Projeções econômicas", "Economic Forecasts"), { label: "ECFC", run: cmd(30, () => v.run(mnemonic("ECFC", iso3, `ECON ${iso3}`))) }),
          el("table", { class: "grid fxip-tbl" }, el("thead", {}, el("tr", {}, th(t("Indicador", "Indicator"), ""), th(t("Último", "Last")), th(t("Observ.", "Obsrv'd")))),
            el("tbody", {}, ...ROWS.map(([n, k, pt, en]) => {
              const x = k.startsWith("@") ? extra[k] : null, y = x ? null : lastYear(k), val = x ? x.v : y ? num(row(k).values[y], 1) : "—";
              const run = cmd(n, () => { if (k.startsWith("@")) extra[k]?.run(); else { sel = k; draw(); } });
              return el("tr", { class: `fxip-go${sel === k ? " sel" : ""}`, onclick: run, title: k.startsWith("@") ? x?.d : y === yr ? t(`FMI WEO, estimativa de ${yr}`, `IMF WEO, ${yr} estimate`) : "IMF WEO" },
                el("td", { class: "am" }, el("span", { class: "fxip-n" }, `${n})`), ` ${t(pt, en)}`), td(val, "n am"), td(x ? x.d : y ?? "—", "n am"));
            }))));
        const r = row(sel), spec = ROWS.find((x) => x[1] === sel);
        if (r && spec) fill(gd, gdpBars(`${nm} ${t(spec[2], spec[3])} (${sel === "NGDP_RPCH" ? t("anual", "Annual YoY") : t("anual", "Annual")} ${r.unit})`, weo.years.slice(0, 7).map((y: string) => ({ year: y, value: r.values[y] ?? null, proj: y >= weo.first_projection })), t(spec[2], spec[3])));
        else fill(gd, el("div", { class: "empty" }, weoErr ? t("FMI WEO indisponível", "IMF WEO unavailable") : "…"));
      };
      draw();
      const w = api(`/api/econ/weo/${iso3}`, { signal: v.signal, timeoutMs: 60_000 }).then((d) => { weo = d; sources.add(String(d.source)); }).catch(() => { weoErr = true; }).then(() => { if (!v.signal.aborted) draw(); });
      const ex = (async () => {
        const [a, b] = pairOf(c, c === "USD" ? "EUR" : "USD");
        const [cv, p] = await Promise.all([getCurve(c).catch(() => null), loadPair(a, b).catch(() => null)]);
        if (v.signal.aborted) return;
        const dd = (x: string) => x.slice(5, 7) + "/" + x.slice(2, 4);
        const r3 = cv?.three ? { v: num(cv.three.value, 2), d: dd(cv.three.date) } : null;
        const openCurve = () => v.run(c === "USD" ? "CURVE US" : c === "EUR" ? "CURVE EU" : c === "BRL" ? "CURVE BR" : "YIELDS");
        if (r3) extra["@3m"] = { ...r3, run: openCurve };
        const t10 = tenY(c);
        if (t10 != null) extra["@10y"] = { v: num(t10, 2), d: cv?.ten ? dd(cv.ten.date) : "—", run: () => v.run(c === "USD" ? "CURVE US" : c === "EUR" ? "CURVE EU" : "YIELDS") };
        if (p) { sources.add(p.source); extra["@fx"] = { v: num(p.last, pairScale(b, p.last).dp), d: p.date ? dd(p.date) : "?", run: () => v.run(`${pairCmd(a, b)} CHART 6M`) }; }
        draw();
        // ---- central bank
        const bank = BANK[c] ?? "CENB";
        const chgDate = cv?.policyChanged ?? null, pol = cv?.policySeries ?? null;
        const series = () => (pol ? v.run(`SERIES ${pol} 5Y`) : openBank());
        const openBank = () => v.run(c === "USD" || c === "BRL" ? "CENB" : LISTENED.has(c) ? "KRNS POLICY" : pol ? `SERIES ${pol} 5Y` : `CAL ${CAL[c] ?? ""}`.trim());
        const bk1 = (n: number, k: string, x: string | null, run: () => void, title?: string) => el("tr", { class: "fxip-go", title, onclick: cmd(n, run) }, el("td", { class: "am" }, el("span", { class: "fxip-n" }, `${n})`), ` ${k}`), td(x ?? "—", "n"));
        const open = cmd(50, openBank);
        const drawBank = (next: string | null) => fill(bk, sect(50, t("Banco central", "Central Bank"), { label: bank, run: open }, popMark(open, bank)), el("table", { class: "grid fxip-tbl" }, el("tbody", {},
          bk1(51, t("Última mudança", "Latest Decision"), chgDate ? shortDate(chgDate) : null, c === "USD" || c === "BRL" ? () => v.run("CENB") : series, t("Data da última mudança do juro básico (BIS)", "Date of the policy rate's last change (BIS)")), bk1(52, t("Juro-alvo", "Target Rate"), cv?.policy != null ? `${num(cv.policy, 3)}%` : null, series, "BIS"),
          bk1(53, t("Próxima decisão", "Next Decision"), next ? shortDate(next) : null, () => v.run(`CAL ${CAL[c] ?? ""}`.trim()), t("Calendário econômico", "Economic calendar")), bk1(54, t("Depósito 3M", "3M Depo. Rate"), r3 ? `${r3.v}%` : null, openCurve, cv?.three ? `${cv.three.source}${cv.three.kind ? ` · ${cv.three.kind}` : ""} · ${dd(cv.three.date)}` : undefined))));
        drawBank(null);
        const next = await nextDecision;
        if (next && !v.signal.aborted) drawBank(next);
      })().catch(() => undefined);

      // ---- calendar: the last days and the week ahead; the next decision from the next 75 days
      const cal = (async () => {
        const cc = CAL[c];
        const open = cmd(60, () => v.run(`CAL ${cc ?? ""}`.trim()));
        const hdr = sect(60, t("Calendário econômico", "Economic Calendar"), { label: "ECO", run: open });
        fill(ca, hdr, el("div", { class: "fxip-none" }, "…"));
        if (!cc) { resolveNext(null); return fill(ca, hdr, el("div", { class: "fxip-none" }, t("Sem calendário para este país nas fontes.", "No calendar for this country in the sources."))); }
        const off = (n: number) => iso(new Date(Date.now() + n * 864e5));
        const us = cc === "US" || cc === "BR";
        const d = await api(`/api/calendar?${qs({ from: off(-4), to: off(75), region: us ? cc : "GLOBAL", countries: us ? undefined : cc, feeds: us ? "1" : undefined })}`, { signal: v.signal, timeoutMs: 90_000 }).catch(() => null);
        if (v.signal.aborted) return;
        if (!d) { resolveNext(null); return fill(ca, hdr, el("div", { class: "fxip-none" }, t("Calendário indisponível", "Calendar unavailable"))); }
        Object.keys(d.sources ?? {}).forEach((s) => sources.add(s));
        const ev: any[] = d.events ?? [];
        const now = new Date().toISOString();
        resolveNext(ev.find((e) => (e.at ?? e.date) >= now.slice(0, e.at ? 24 : 10) && /interest rate decision|rate decision|decisao (de|da) (juro|taxa)|copom|fomc/i.test(plainText(`${e.title[0]} ${e.title[1]}`)))?.date ?? null);
        const win = ev.filter((e) => e.date <= off(9));
        const past = win.filter((e) => e.date < off(0));
        const shown = [...past.slice(-8), ...win.filter((e) => e.date >= off(0))].slice(0, 60);
        const val = (x: any) => (!x || x.value == null ? "--" : `${num(x.value, Math.abs(x.value) >= 1000 ? 0 : x.unit?.startsWith("%") ? 1 : 2)}${x.unit?.startsWith("%") ? "%" : x.scale ?? ""}`);
        const bars = (n: number) => el("span", { class: "fxip-sig", title: t(`importância ${n}/3`, `importance ${n}/3`) }, ...[1, 2, 3, 4].map((i) => el("i", { class: i <= Math.round((n * 4) / 3) ? "on" : "", style: { height: `${2 + i * 2.6}px` } })));
        const bellKey = (e: any) => `${e.at}|${e.title[1] ?? e.title[0]}`;
        const armed = (e: any) => bells.find((x) => x.key === bellKey(e));
        const bell = (e: any, cellA: HTMLElement) => { const fut = e.at && Date.parse(e.at) > Date.now(); const b = el("button", { type: "button", class: `fxip-bell${armed(e) ? " on" : ""}`, disabled: !fut, "aria-pressed": String(!!armed(e)), title: fut ? t("Avisar na hora do evento (com o app aberto)", "Warn at the time of the event (while the app is open)") : t("Evento passado ou sem hora marcada", "Past event, or without a set time"), "aria-label": t("Aviso", "Alert"),
          onclick: (x: Event) => { x.stopPropagation(); if (armed(e)) bells = bells.filter((y) => y.key !== bellKey(e)); else { bells.push({ key: bellKey(e), at: e.at, title: t(e.title[0], e.title[1]) }); try { if (typeof Notification !== "undefined" && Notification.permission === "default") void Notification.requestPermission(); } catch { /* not available */ } } saveBells(); watchBells(); b.classList.toggle("on", !!armed(e)); b.setAttribute("aria-pressed", String(!!armed(e))); cellA.textContent = armed(e) ? "●" : ""; } }) as HTMLButtonElement; b.innerHTML = '<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><path d="M8 2C2 2 6 9 1.5 11h13C10 9 14 2 8 2ZM6.5 13q1.5 2 3 0"/></svg>'; return b; };
        const go1 = (e: any) => (e.cmd ? v.run(e.cmd) : e.url ? window.open(e.url, "_blank", "noopener") : open());
        shown.forEach((e, i) => { if (i < 29) keys.set(61 + i, () => go1(e)); });
        fill(ca, hdr, shown.length ? el("div", { class: "fxip-cs" }, el("table", { class: "grid fxip-tbl" },
          el("colgroup", {}, ...[24, 94, 18, 19, 19, 0, 52, 66, 60, 58, 58].map((width) => el("col", { style: { width: width ? width / 6.78 + "%" : "" } }))),
          el("thead", {}, el("tr", {}, th("", "rn"), th(t("Data Hora", "Date Time")), th("A", "c"), th("M", "c"), th("R", "c"), th(t("Evento", "Event"), ""), th(t("Período", "Period")), th("Surv(M)"), th(t("Atual", "Actual")), th(t("Anterior", "Prior")), th(t("Revisado", "Revised")))),
          el("tbody", {}, ...shown.map((e, i) => { const cellA = td(armed(e) ? (armed(e)!.done ? "○" : "●") : "", "c", t("aviso armado", "alert armed")); return el("tr", { class: "fxip-go", title: e.source, onclick: () => go1(e) }, td(`${61 + i})`, "rn"),
            td(e.at ? new Intl.DateTimeFormat(t("pt-BR", "en-US"), { timeZone: settings.tz, month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false }).format(new Date(e.at)).replace(",", "") : shortDate(e.date).slice(0, 5), "n am"),
            cellA, el("td", { class: "c" }, bell(e, cellA)), el("td", { class: "c" }, bars(Math.max(1, Math.min(3, e.importance ?? 1)))), td(t(e.title[0], e.title[1]), "fxip-ev"), td(e.ref ?? "", "n am"),
            td(val(e.consensus), "n am"), td(val(e.actual), "n"), td(val(e.prior), "n am"), td("--", "n am", t("A fonte não informa a revisão", "The source does not give the revision"))); }))))
          : el("div", { class: "fxip-none" }, t("Nenhum evento no período.", "No events in this period.")));
      })().catch(() => resolveNext(null));

      const news = (async () => {
        const open = cmd(40, () => v.run("NEWS"));
        const hdr = sect(40, t("Notícias econômicas", "Economic News"), { label: "NEWS", run: open });
        fill(nw, hdr, el("div", { class: "fxip-none" }, "…"));
        const rows = (await newsAbout(c)).filter((g) => about(c)(g) && macro(g)).slice(0, 8);
        if (v.signal.aborted) return;
        fill(nw, hdr, el("div", { class: "fxip-news", "data-stories": "" }, ...(rows.length ? rows.map((g, i) => el("button", { type: "button", class: "fxip-hl", title: g.title, onclick: cmd(41 + i, () => openStory(v, rows, i, newsPrefs())) },
          el("span", { class: "fxip-n" }, `${41 + i})`), el("span", { class: "fxip-ht" }, g.title), el("span", { class: "fxip-hs" }, g.publisher ?? ""), el("span", { class: "fxip-hc" }, clock(g.published_at ?? g.latest))))
          : [el("div", { class: "fxip-none" }, t("Nenhuma manchete com esse filtro nas últimas 72 h.", "No headline matches in the last 72 h."))])));
      })().catch(() => fill(nw, el("div", { class: "fxip-none" }, t("Notícias indisponíveis", "News unavailable"))));
      await Promise.all([w, ex, cal, news]);
      if (v.signal.aborted) return;
      v.setExport(() => ({ name: `fxip_econ_${c}`, header: ["indicator", ...(weo?.years ?? [])], rows: (weo?.rows ?? []).map((r: any) => [t(r.label[0], r.label[1]), ...weo.years.map((y: string) => r.values[y])]) }));
      status();
    }
    if (tab === "OVERVIEW") await (item && METALS[item] ? metals(item) : region.id === "METALS" ? metals(null) : item ? country(item) : overview());
    else if (tab === "ECON") await economics();
    else if (region.id === "METALS" && (!item || METALS[item])) await (tab === "FORWARDS" ? metalsForwards() : metalsOptions());
    else if (tab === "FORWARDS") await forwards();
    else await options();
  },
});
