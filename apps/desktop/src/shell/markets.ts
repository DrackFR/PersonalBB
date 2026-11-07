// Market open/closed state (B3, NYSE) shared by the top bar pills and the panel headers' state pill.
// /api/markets/hours (markethours.py: sessions and holidays from the worker) is re-read every minute and whenever a
// listed open or close time passes; subscribers repaint on every change.
import { api } from "../api";
import { macroId } from "../command";
import { t } from "../format";
import { settings } from "../state";

export interface MarketState { market: string; open: boolean; closes_at?: string; opens_at?: string | null; reason?: string }

export let markets: MarketState[] = [];
let marketsAt = 0;
let started = false;
const subs = new Set<() => void>();

/** Call fn on every change of the market states; returns the unsubscribe function. */
export function subscribeMarkets(fn: () => void): () => void {
  subs.add(fn);
  return () => subs.delete(fn);
}

async function poll() {
  try {
    markets = (await api<{ markets: MarketState[] }>("/api/markets/hours")).markets;
    marketsAt = Date.now();
    subs.forEach((f) => { try { f(); } catch { /* a broken subscriber must not stop the others */ } });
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
  }, 5000);
}

/** Tooltip of a market pill: open/closed, why, next open or close time. */
export function marketTitle(m: MarketState): string {
  const fmt = (iso: string) => new Intl.DateTimeFormat(settings.lang === "en" ? "en-US" : "pt-BR", {
    timeZone: settings.tz, weekday: "short", hour: "2-digit", minute: "2-digit" }).format(new Date(iso));
  const why: Record<string, [string, string]> = { holiday: ["feriado", "holiday"], weekend: ["fim de semana", "weekend"],
    before: ["antes da abertura", "before the open"], after: ["após o fechamento", "after the close"] };
  const [pt, en] = why[m.reason ?? ""] ?? ["", ""];
  const title = m.open
    ? t(`${m.market} aberto · fecha ${fmt(m.closes_at!)}`, `${m.market} open · closes ${fmt(m.closes_at!)}`)
    : `${t(`${m.market} fechado`, `${m.market} closed`)}${pt ? ` (${t(pt, en)})` : ""}${m.opens_at ? t(` · abre ${fmt(m.opens_at)}`, ` · opens ${fmt(m.opens_at)}`) : ""}`;
  return title + t(" · horário regular; meio-pregões não considerados", " · regular hours; half days not modelled");
}

/** Market a security trades on: *.US → NYSE, *.CRYPTO → 24/7, B3 tickers (and IBOV) → B3; other macro series none. */
export function marketOf(sec: string | undefined): "B3" | "NYSE" | "CRYPTO" | "PERP" | null {
  if (!sec) return null;
  if (sec.endsWith(".CRYPTO")) return "CRYPTO";
  if (sec.endsWith(".PERP")) return "PERP";
  if (sec.endsWith(".US")) return "NYSE";
  const macro = macroId(sec);
  if (macro) return macro === "IBOV.IDX" ? "B3" : null;
  return "B3";
}

export interface SecPill { kind: "live" | "delayed" | "closed"; text: string; title: string }

/** Panel header state pill for a security: AO VIVO (crypto), ATRASO (its market open; brapi ~15 min, Tiingo end of
 *  day/IEX), FECHADO (closed). null when there is no security, no market or the state is not known yet. */
export function secPill(sec: string | undefined): SecPill | null {
  const mk = marketOf(sec);
  if (!mk) return null;
  if (mk === "CRYPTO") return { kind: "live", text: t("AO VIVO", "LIVE"), title: t("Cripto negocia 24/7", "Crypto trades 24/7") };
  if (mk === "PERP") return { kind: "live", text: t("AO VIVO", "LIVE"), title: t("Perpétuos negociam 24/7 (Polymarket / Hyperliquid)", "Perpetuals trade 24/7 (Polymarket / Hyperliquid)") };
  const m = markets.find((x) => x.market === mk);
  if (!m) return null;
  return m.open
    ? { kind: "delayed", text: t("ATRASO", "DELAYED"), title: `${marketTitle(m)} · ${t("cotações com atraso (~15 min)", "delayed quotes (~15 min)")}` }
    : { kind: "closed", text: t("FECHADO", "CLOSED"), title: marketTitle(m) };
}
