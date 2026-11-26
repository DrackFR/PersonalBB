// Market open/closed state shared by the status bar pills and the panel headers' state pill.
// B3 and NYSE: /api/markets/hours (markethours.py: sessions and holidays from the worker), re-read every minute and whenever a
// listed open or close time passes; subscribers repaint on every change. The other exchanges (a Yahoo id's own one, currencies,
// Globex futures) are computed here (worldhours.ts). A security whose exchange is not known has no state.
import { api } from "../api";
import { macroId } from "../command";
import { t } from "../format";
import { load, settings } from "../state";
import { tickAge, tickOf } from "./quotestream";
import { isWorldMarket, worldLabel, worldMarketOf, worldState, type WorldMarket } from "./worldhours";

export interface MarketState { market: string; open: boolean; closes_at?: string; opens_at?: string | null; reason?: string;
  /** false: full-day holidays of this market are not modelled. */
  holidays?: boolean }

export let markets: MarketState[] = [];
let marketsAt = 0;
let started = false;
const subs = new Set<() => void>();

/** Call fn on every change of the market states; returns the unsubscribe function. */
export function subscribeMarkets(fn: () => void): () => void {
  subs.add(fn);
  return () => subs.delete(fn);
}

const notify = () => subs.forEach((f) => { try { f(); } catch { /* a broken subscriber must not stop the others */ } });

async function poll() {
  try {
    markets = (await api<{ markets: MarketState[] }>("/api/markets/hours")).markets;
    marketsAt = Date.now();
    notify();
  } catch { /* keep the last state; the footer shows the worker */ }
}

/** Start polling (once per window). */
export function startMarkets() {
  if (started) return;
  started = true;
  void poll();
  setInterval(() => {
    const due = markets.some((m) => Date.parse((m.open ? m.closes_at : m.opens_at) ?? "") <= Date.now());
    if (due || Date.now() - marketsAt > 60_000) void poll();
    else if (worldDue <= Date.now() && worldDue) { worldDue = 0; notify(); } // an exchange computed here opened or closed
  }, 5000);
}

/** Tooltip of a market pill: open/closed, why, next open or close time. */
export function marketTitle(m: MarketState): string {
  const fmt = (iso: string) => new Intl.DateTimeFormat(settings.lang === "en" ? "en-US" : "pt-BR", {
    timeZone: settings.tz, weekday: "short", hour: "2-digit", minute: "2-digit" }).format(new Date(iso));
  const why: Record<string, [string, string]> = { holiday: ["feriado", "holiday"], weekend: ["fim de semana", "weekend"],
    before: ["antes da abertura", "before the open"], after: ["após o fechamento", "after the close"], break: ["intervalo", "lunch break"] };
  const [pt, en] = why[m.reason ?? ""] ?? ["", ""];
  const title = m.open
    ? t(`${m.market} aberto · fecha ${fmt(m.closes_at!)}`, `${m.market} open · closes ${fmt(m.closes_at!)}`)
    : `${t(`${m.market} fechado`, `${m.market} closed`)}${pt ? ` (${t(pt, en)})` : ""}${m.opens_at ? t(` · abre ${fmt(m.opens_at)}`, ` · opens ${fmt(m.opens_at)}`) : ""}`;
  return title + (m.holidays === false ? t(" · horário regular; feriados e meio-pregões não considerados", " · regular hours; holidays and half days not modelled")
    : t(" · horário regular; meio-pregões não considerados", " · regular hours; half days not modelled"));
}

export type MarketId = "B3" | "NYSE" | "CRYPTO" | "PERP" | WorldMarket;

/** Market a security trades on: *.US → NYSE, *.CRYPTO / *.PERP → 24/7, B3 tickers (and IBOV) → B3, a Yahoo id → its exchange;
 *  null: macro series, custom indices and exchanges whose hours are not known. */
export function marketOf(sec: string | undefined): MarketId | null {
  if (!sec) return null;
  if (sec.endsWith(".CRYPTO")) return "CRYPTO";
  if (sec.endsWith(".PERP")) return "PERP";
  if (sec.endsWith(".US")) return "NYSE";
  if (sec.endsWith(".YF")) return worldMarketOf(sec);
  if (sec.endsWith(".CIX")) return null;
  const macro = macroId(sec);
  if (macro) return macro === "IBOV.IDX" ? "B3" : null;
  return "B3";
}

let worldDue = 0;
/** The state of a market now; undefined: not known yet (the worker has not answered) or a 24/7 market. */
export function marketState(m: MarketId | null): MarketState | undefined {
  if (!m || m === "CRYPTO" || m === "PERP") return undefined;
  if (!isWorldMarket(m)) return markets.find((x) => x.market === m);
  const s = worldState(m, new Date());
  const next = Date.parse((s.open ? s.closes_at : s.opens_at) ?? "");
  if (Number.isFinite(next) && (!worldDue || next < worldDue)) worldDue = next;
  return s;
}

/** The markets of the status bar: B3 and NYSE, then the ones the securities of the W lists trade on (at most six in all). */
export function statusMarkets(): MarketState[] {
  const lists = load<unknown>("pbb.lists", {});
  const main = load<unknown>("pbb.watch", []);
  const ids = [...(Array.isArray(main) ? main : []), ...(lists && typeof lists === "object" ? Object.values(lists as Record<string, unknown>).flat() : [])]
    .filter((x): x is string => typeof x === "string").slice(0, 400);
  const extra = [...new Set(ids.map((x) => marketOf(x)).filter((m): m is WorldMarket => !!m && isWorldMarket(m)))].sort((a, b) => worldLabel(a).localeCompare(worldLabel(b)));
  return [...markets, ...extra.slice(0, Math.max(0, 6 - markets.length)).flatMap((m) => { const s = marketState(m); return s ? [s] : []; })];
}

export interface SecPill { kind: "live" | "delayed" | "closed" | "idle"; text: string; title: string }

/** "14:05" in the settings' zone. */
const clock = (ms: number) => new Intl.DateTimeFormat(settings.lang === "en" ? "en-US" : "pt-BR", { timeZone: settings.tz, hour: "2-digit", minute: "2-digit" }).format(new Date(ms));

/** Panel header state pill for a security: LIVE (a 24/7 market whose last price is under a minute old, else that price's time),
 *  ATRASO (its market open; brapi ~15 min, Tiingo end of day/IEX, Yahoo delayed), FECHADO (closed). null when there is no
 *  security, no market or the state is not known yet. */
export function secPill(sec: string | undefined): SecPill | null {
  const mk = marketOf(sec);
  if (!mk || !sec) return null;
  if (mk === "CRYPTO" || mk === "PERP") {
    const age = tickAge(sec);
    const what = mk === "CRYPTO" ? t("Cripto negocia 24/7", "Crypto trades 24/7") : t("Perpétuos negociam 24/7 (Polymarket / Hyperliquid)", "Perpetuals trade 24/7 (Polymarket / Hyperliquid)");
    if (age !== null && age < 60_000) return { kind: "live", text: t("AO VIVO", "LIVE"), title: `${what} · ${t("último preço há menos de um minuto", "last price under a minute ago")}` };
    const tick = tickOf(sec);
    const at = tick ? Date.parse(tick.time ?? tick.ingested ?? "") : NaN;
    return Number.isFinite(at) ? { kind: "idle", text: clock(at), title: `${what} · ${t("último preço às", "last price at")} ${clock(at)}` } : { kind: "idle", text: "24/7", title: what };
  }
  const m = marketState(mk);
  if (!m) return null;
  return m.open
    ? { kind: "delayed", text: t("ATRASO", "DELAYED"), title: `${marketTitle(m)} · ${isWorldMarket(mk) ? t("cotações do Yahoo, com atraso", "Yahoo quotes, delayed") : t("cotações com atraso (~15 min)", "delayed quotes (~15 min)")}` }
    : { kind: "closed", text: t("FECHADO", "CLOSED"), title: marketTitle(m) };
}
