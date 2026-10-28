// Locale-aware formatting. Values are stored as plain numbers / ISO dates and
// only formatted at render time (":lang pt" / ":lang en").
import { settings } from "./state";

const loc = () => (settings.lang === "en" ? "en-US" : "pt-BR");
export const t = (pt: string, en: string) => (settings.lang === "en" ? en : pt);

export function num(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return new Intl.NumberFormat(loc(), { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(v);
}

export function pct(v: number | null | undefined, digits = 1, ratio = true): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return num(ratio ? v * 100 : v, digits) + "%";
}

/** Compact large numbers: mil/mi/bi (pt) or K/M/B (en). */
export function big(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  const units = settings.lang === "en" ? ["", "K", "M", "B", "T"] : ["", " mil", " mi", " bi", " tri"];
  let i = 0;
  let x = Math.abs(v);
  while (x >= 1000 && i < units.length - 1) {
    x /= 1000;
    i++;
  }
  return (v < 0 ? "-" : "") + num(x, i === 0 ? 0 : digits) + units[i];
}

export function date(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = iso.slice(0, 10);
  if (settings.lang === "en") return d;
  const [y, m, dd] = d.split("-");
  return dd && m ? `${dd}/${m}/${y}` : d;
}

export function dateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return new Intl.DateTimeFormat(loc(), {
    timeZone: settings.tz, day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit",
  }).format(d);
}

export function ageMinutes(iso: string | null | undefined): number | null {
  if (!iso) return null;
  const ms = Date.now() - new Date(iso).getTime();
  return Number.isNaN(ms) ? null : Math.round(ms / 60000);
}

/** Currency prefix for prices: R$, US$, € … (falls back to the ISO code). */
export const curSym = (iso?: string | null) => ({ BRL: "R$", USD: "US$", EUR: "€", GBP: "£", USDT: "USDT", USDC: "USDC" } as Record<string, string>)[iso ?? "BRL"] ?? iso ?? "";

export const signClass = (v: number | null | undefined) => (v == null ? "" : v > 0 ? "up" : v < 0 ? "down" : "");
export const arrow = (v: number | null | undefined) => (v == null ? "" : v > 0 ? "▲ " : v < 0 ? "▼ " : "");

/** brapi / TradingView sector names in Portuguese (falls back to the original; English UI keeps it). */
const SECTORS_PT: Record<string, string> = {
  "Commercial Services": "Serviços comerciais", Communications: "Comunicações", "Consumer Durables": "Bens duráveis",
  "Consumer Non-Durables": "Bens não duráveis", "Consumer Services": "Serviços ao consumidor", "Distribution Services": "Distribuição",
  "Electronic Technology": "Tecnologia eletrônica", "Energy Minerals": "Petróleo, gás e carvão", Finance: "Financeiro",
  "Health Services": "Serviços de saúde", "Health Technology": "Tecnologia da saúde", "Industrial Services": "Serviços industriais",
  Miscellaneous: "Diversos", "Non-Energy Minerals": "Mineração e siderurgia", "Process Industries": "Indústrias de processo",
  "Producer Manufacturing": "Bens de capital", "Retail Trade": "Varejo", "Technology Services": "Serviços de tecnologia",
  Transportation: "Transporte", Utilities: "Utilidade pública", Outros: "Outros",
};
export const sectorName = (s: string | null | undefined) => (s ? t(SECTORS_PT[s] ?? s, s === "Outros" ? "Other" : s) : "—");
