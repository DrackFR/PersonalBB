// What the news reading screens (newsread.ts) keep on this computer: the NZPD preferences (localStorage) and the calls
// that record a read or a search in the worker's local store. Other screens may call noteRead / recordNse; the reading
// history is personal and never leaves the computer.
import { post } from "../api";
import { load, save } from "../state";

export interface ReadPrefs {
  /** Period READ and MNI open with. */
  period: "1h" | "8h" | "1d" | "1w" | "1m";
  /** "" = every language. */
  lang: "" | "pt" | "en";
  /** Publishers these screens leave out. */
  hidden: string[];
  /** Keep the reading history. */
  track: boolean;
  /** Narration speed. */
  rate: number;
}
export const PREFS_KEY = "pbb.newsread.prefs";
export const readPrefs = (): ReadPrefs => {
  const raw = load<Partial<ReadPrefs>>(PREFS_KEY, {}) ?? {};
  return {
    period: (["1h", "8h", "1d", "1w", "1m"] as const).find((p) => p === raw.period) ?? "8h",
    lang: raw.lang === "pt" || raw.lang === "en" ? raw.lang : "",
    hidden: Array.isArray(raw.hidden) ? raw.hidden.filter((x) => typeof x === "string") : [],
    track: raw.track !== false,
    rate: typeof raw.rate === "number" && raw.rate >= 0.5 && raw.rate <= 2 ? raw.rate : 1,
  };
};
export const saveReadPrefs = (p: Partial<ReadPrefs>) => save(PREFS_KEY, { ...readPrefs(), ...p });

export interface LoggedStory {
  key?: string | null; title?: string | null; url?: string | null; publisher?: string | null; summary?: string | null;
  published_at?: string | null; lang?: string | null; tickers?: string[] | null;
}
/** The fields the worker keeps of a story. */
export const logged = (s: LoggedStory) => ({
  key: s.key ?? s.url, title: s.title, url: s.url, publisher: s.publisher, summary: s.summary, published_at: s.published_at, lang: s.lang, tickers: s.tickers ?? [],
});

/** The user opened this story. Best effort: a failure never gets in the way of reading. */
export function noteRead(s: LoggedStory): void {
  if (!readPrefs().track || !(s.key ?? s.url) || !s.title) return;
  void post("/api/newsread/reads", { story: logged(s) }).catch(() => undefined);
}

/** A search the user ran ("nse": the NSE command tails; "tni": the TNI ones). */
export function recordSearch(kind: "nse" | "tni", words: string): void {
  if (!words.trim()) return;
  void post("/api/newsread/searches", { kind, words }).catch(() => undefined);
}
export const recordNse = (tails: string[]) => recordSearch("nse", tails.join(" "));
