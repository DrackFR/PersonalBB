// Helpers shared by MKT and GICS (no register: a helper module): one batch of /api/quotes rows (quotes.py, the same
// price path as CHART / W / COT) plus two honest marks per row —
//  * live: the price is a live quote (Finnhub live bar for US listings, a timed brapi quote for DXY / VIX), not the
//    close of a daily bar. A price that is not live gets a "*" and the reason in its tooltip.
//  * stale: the quote belongs to an earlier session than the one that should be showing now (US session calendar,
//    weekends; exchange holidays are not known here), or, while the US session is open, a timed quote is more than
//    STALE_MIN minutes old. A stale reading says STALE beside it rather than passing as current.
import { api, qs } from "../api";
import { date as fmtDate, num, t } from "../format";

export interface QRow {
  id: string; ticker?: string; name?: string | null; name_en?: string | null; unit?: string | null;
  last?: number | null; prev?: number | null; chg?: number | null; pct?: number | null;
  date?: string | null; time?: string | null; source?: string | null; ingested_at?: string | null; error?: string;
  warnings?: string[] | null; link?: boolean;
}

export interface Marks { live: boolean; why: string; stale: boolean; staleWhy: string }

/** Minutes a timed quote may lag during the session before it reads STALE (brapi is ~15 min delayed). */
const STALE_MIN = 30;

/** Fetch rows for `ids` (at most 40 per request; more are split), keyed by id. */
export async function fetchQuotes(ids: string[], signal: AbortSignal): Promise<Map<string, QRow>> {
  const out = new Map<string, QRow>();
  const chunks: string[][] = [];
  for (let i = 0; i < ids.length; i += 40) chunks.push(ids.slice(i, i + 40));
  const res = await Promise.all(chunks.map((c) => api<{ rows: QRow[] }>(`/api/quotes?${qs({ ids: c.join(",") })}`, { signal })));
  for (const r of res.flatMap((x) => x.rows)) out.set(r.id, r);
  return out;
}

const NY = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit",
                                            hour: "2-digit", minute: "2-digit", hourCycle: "h23", weekday: "short" });

/** New York calendar date, minutes since midnight and weekday (0 = Sunday) for `now`. */
function nyParts(now: Date): { iso: string; min: number; wd: number } {
  const p = Object.fromEntries(NY.formatToParts(now).map((x) => [x.type, x.value]));
  const wd = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].indexOf(p.weekday ?? "");
  return { iso: `${p.year}-${p.month}-${p.day}`, min: Number(p.hour) * 60 + Number(p.minute), wd };
}

const minusDays = (iso: string, n: number) => {
  const d = new Date(`${iso}T12:00:00Z`);
  d.setUTCDate(d.getUTCDate() - n);
  return d.toISOString().slice(0, 10);
};

/** The US session whose prices should be showing now: today once it has opened (9:30 ET, weekdays), else the last
 *  weekday before. `open`: the regular session is running. */
export function expectedSession(now = new Date()): { date: string; open: boolean } {
  const { iso, min, wd } = nyParts(now);
  const weekday = wd >= 1 && wd <= 5;
  if (weekday && min >= 570) return { date: iso, open: min < 960 };
  const back = wd === 1 ? 3 : wd === 0 ? 2 : wd === 6 ? 1 : 1; // Mon before the open -> Fri; Sun -> Fri; Sat -> Fri
  return { date: minusDays(iso, back), open: false };
}

export function marks(r: QRow, now = new Date()): Marks {
  if (r.error || r.last == null) return { live: false, why: r.error ?? t("sem cotação", "no quote"), stale: false, staleWhy: "" };
  const src = r.source ?? "";
  const timed = !!r.time;
  const liveBar = /ao vivo|live/i.test(src);
  const live = liveBar || timed;
  const when = r.date ? fmtDate(r.date) : "—";
  const warn = (r.warnings ?? []).filter(Boolean).join(" · ");
  const why = live
    ? t(`Cotação ao vivo (${src || "—"})`, `Live quote (${src.replace("ao vivo", "live") || "—"})`)
    : t(`Fechamento diário de ${when} (${src || "—"}), não do fluxo ao vivo — a cotação ao vivo vem da Finnhub (chave FINNHUB_API_KEY em SOURCES) durante o pregão americano.`,
        `Daily close of ${when} (${src || "—"}), not from the live stream — live quotes come from Finnhub (FINNHUB_API_KEY in SOURCES) during US market hours.`)
      + (warn ? `\n${warn}` : "");
  const crypto = /\.CRYPTO$/.test(r.id);
  const exp = expectedSession(now);
  let stale = false, staleWhy = "";
  if (r.date) {
    const due = crypto ? minusDays(now.toISOString().slice(0, 10), 1) : exp.date;
    if (r.date < due) {
      stale = true;
      staleWhy = t(`Última cotação de ${when}; a sessão esperada é ${fmtDate(due)}.`, `Last quote is from ${when}; the expected session is ${fmtDate(due)}.`);
    }
  }
  if (!stale && timed && exp.open && !crypto) {
    const age = (now.getTime() - new Date(r.time!).getTime()) / 60_000;
    if (age > STALE_MIN) {
      stale = true;
      staleWhy = t(`Cotação parada há ${Math.round(age)} min com o mercado aberto.`, `Quote unchanged for ${Math.round(age)} min while the market is open.`);
    }
  }
  return { live, why, stale, staleWhy };
}

/** Signed percent from a ratio (0.0165 -> "+1.65%"). */
export const signedPct = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x * 100, d)}%`);

/** Short label of an id: SPY.US -> SPY, BTC-USD.CRYPTO -> BTC-USD. */
export const shortId = (id: string) => id.replace(/\.(CRYPTO|CR|US|FX|CMD|IDX|PERP)$/, "");
