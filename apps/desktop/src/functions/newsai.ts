// AI on the NEWS feed: every headline gets a relevance score (1–5) and, when it is not in the terminal's language,
// a translation ("Tradução:"), from Claude Haiku 5.5 at medium effort (worker: aidocs.news_rank, which checks the
// headline's language first and translates only what is not in the terminal's). Verdicts are stored
// by the worker per headline, and kept here per session, so a headline is rated once and the 60 s refresh only sends
// the new ones. Also the feed preferences (Opções ▾) and the cells that draw the verdicts.
import { post } from "../api";
import { t } from "../format";
import { load, save, settings } from "../state";
import { el } from "../ui";

export interface Verdict { score: number | null; tr: string; why: string; /** the headline's own language (ISO 639-1) */ lang?: string | null }
export interface RankItem { id: string; title: string; summary?: string | null; source?: string | null }

export const NEWS_PREFS_KEY = "pbb.news.prefs";
export interface NewsPrefs {
  /** Rate headlines with AI: relevance bars, bold/red rows, "relevant only". */
  rate: boolean;
  /** Translate headlines written in another language than the terminal's (settings.lang, `:lang pt|en`). */
  translate: boolean;
  /** "time" = latest first; "rel" = most relevant first, then latest. Works with or without the AI: without
   *  ratings (and between equal scores) alerts and stories carried by more outlets come first. */
  sort: "time" | "rel";
  /** Hide headlines scored below this (0 = show all; needs `rate`). */
  min: number;
}
/** Stored prefs, also in the old shape: { ai } switched rating and translation together, { original } hid the
 *  translation. */
export const newsPrefs = (): NewsPrefs => {
  const raw = load<Record<string, unknown>>(NEWS_PREFS_KEY, {}) ?? {};
  const ai = raw.ai !== false;
  return {
    rate: typeof raw.rate === "boolean" ? raw.rate : ai,
    translate: typeof raw.translate === "boolean" ? raw.translate : ai && raw.original !== true,
    sort: raw.sort === "rel" ? "rel" : "time",
    min: typeof raw.min === "number" ? raw.min : 0,
  };
};
export const saveNewsPrefs = (p: Partial<NewsPrefs>) => save(NEWS_PREFS_KEY, { ...newsPrefs(), ...p });
/** The model is called when either AI feature is on (one call rates and translates). */
export const aiWanted = (p: NewsPrefs = newsPrefs()) => p.rate || p.translate;

const verdicts = new Map<string, Verdict>();
const lang = () => (settings.lang === "en" ? "en" : "pt");
const vkey = (id: string) => `${lang()}:${id}`;
export const verdictOf = (id: string): Verdict | undefined => verdicts.get(vkey(id));

/** Last outcome, for the status chip: how many rated, the model, the session's cost, and why AI is off if it is.
 *  `pending` = headlines still waiting in the run in progress (0 when idle): after a `:lang` switch every headline is
 *  checked again in the new language, which takes a minute or so, and the chip says so instead of looking idle. */
export const aiState = { rated: 0, pending: 0, cost: 0, model: "Claude Haiku 5.5", disabled: "" as string, error: "" as string };
/** Headlines checked in the terminal's current language (not those of a run in the other one). */
export const ratedNow = () => { const p = `${lang()}:`; let n = 0; for (const k of verdicts.keys()) if (k.startsWith(p)) n++; return n; };

let inflight: Promise<boolean> | null = null;

/** Id sent to the worker: long ids (Google News links run to 400+ characters) go as a 64-bit FNV-1a hash. */
function wireId(id: string): string {
  if (id.length <= 120) return id;
  let h1 = 0x811c9dc5, h2 = 0x01000193;
  for (let i = 0; i < id.length; i++) {
    const c = id.charCodeAt(i);
    h1 = Math.imul(h1 ^ c, 0x01000193) >>> 0;
    h2 = Math.imul(h2 ^ c, 0x5bd1e995) >>> 0;
  }
  return `h:${h1.toString(36)}${h2.toString(36)}:${id.length}`;
}

/** Rate the headlines not rated yet (several requests while the worker reports more pending; `onRound` runs after
 *  each one that brought verdicts, so the list fills in as they arrive; `onStart` when a run with work begins, for the
 *  "translating…" chip). Items are sent in the order given: pass them in display order so the rows on screen come
 *  first. True when any verdict arrived. One run at a time across panels. */
export async function rankItems(items: RankItem[], signal?: AbortSignal, onRound?: () => void, onStart?: () => void): Promise<boolean> {
  if (!aiWanted()) return false;
  while (inflight) await inflight.catch(() => false);  // NEWS and TOP both call: never two runs at once
  // One language for the whole run: a :lang switch meanwhile must not file verdicts under the other language.
  const lg = lang();
  const key = (id: string) => `${lg}:${id}`;
  const todo = items.filter((x) => x.id && x.title && !verdicts.has(key(x.id)));
  if (!todo.length || signal?.aborted) return false;
  const run = (async () => {
    let got = false;
    for (let round = 0; round < 4; round++) {
      const left = todo.filter((x) => !verdicts.has(key(x.id)));
      aiState.pending = left.length;
      if (round === 0 && left.length) onStart?.();
      if (!left.length || signal?.aborted) break;
      const sent = new Map(left.slice(0, 160).map((x) => [wireId(x.id), x] as const));
      // auto: this ranking runs by itself while the feed is open (no click), so a test worker can refuse it
      const d = await post("/api/ai/news/rank", { lang: lg, auto: true, items: [...sent].map(([id, x]) => ({
        id, title: x.title, summary: x.summary ?? undefined, source: x.source ?? undefined })) });
      aiState.disabled = d.disabled ?? "";
      aiState.error = d.error ?? "";
      aiState.cost += d.cost ?? 0;
      let fresh = false;
      for (const [wid, v] of Object.entries(d.items as Record<string, Verdict>)) {
        const id = sent.get(wid)?.id;
        if (!id) continue;
        if (!verdicts.has(key(id))) fresh = true;
        verdicts.set(key(id), v);
      }
      aiState.rated = [...verdicts.keys()].filter((k) => k.startsWith(`${lg}:`)).length;
      aiState.pending = todo.filter((x) => !verdicts.has(key(x.id))).length;
      got ||= fresh;
      if (fresh && !signal?.aborted) onRound?.();
      if (d.disabled || d.error || !d.pending) break;
    }
    return got;
  })();
  inflight = run;
  try {
    return await run;
  } catch (e) {
    aiState.error = String((e as Error).message ?? e);
    return false;
  } finally {
    if (inflight === run) inflight = null;
    aiState.pending = 0;
  }
}

/** Signal bars (five, lit up to the score), as in the reference's monitor rows; blank until rated. */
export function relBars(v: Verdict | undefined): HTMLElement {
  const n = v?.score ?? 0;
  const bars = el("span", { class: `nws-bars s${n}`, "aria-label": n ? t(`relevância ${n} de 5`, `relevance ${n} of 5`) : "" },
    ...[1, 2, 3, 4, 5].map((i) => el("i", { class: i <= n ? "on" : "", style: { height: `${2 + i * 2}px` } })));
  bars.title = n ? `${t("Relevância", "Relevance")} ${n}/5${v?.why ? ` — ${v.why}` : ""} · ${t("IA", "AI")}` : t("Ainda não classificada", "Not rated yet");
  return bars;
}

/** Headline text: the translation with its yellow "Tradução:" label when there is one and translation is on, else
 *  the headline itself. */
export function headlineText(title: string, v: Verdict | undefined, prefs: Pick<NewsPrefs, "translate">): (string | HTMLElement)[] {
  if (v?.tr && prefs.translate) return [el("span", { class: "nws-trl" }, t("Tradução: ", "Translation: ")), v.tr];
  return [title];
}

/** The translation to show: "" when translation is off or there is none. */
export const shownTr = (v: Verdict | undefined, prefs: Pick<NewsPrefs, "translate"> = newsPrefs()) => (prefs.translate ? v?.tr ?? "" : "");

/** The verdict as far as rating is on: the score and its reason only when `rate` is (translation stays apart). */
export const rated = (v: Verdict | undefined, prefs: Pick<NewsPrefs, "rate"> = newsPrefs()) => (prefs.rate ? v : undefined);

/** Row class from the score: 4–5 = important (bold headline font), 5 also hot (red, as in the reference), 1 = dimmed. */
export const relClass = (v: Verdict | undefined) =>
  (v?.score === 5 ? "nws-hot nws-imp" : v?.score === 4 ? "nws-imp" : v?.score === 1 ? "nws-low" : "");

/** Order and filter by the preferences. "rel" sorts by the AI score when rating is on, then by `weight` (also when
 *  rating is off, so the sort never depends on the AI — nor on translation), then in the feed's order (latest
 *  first). "Relevant only" needs the ratings. */
export function arrange<T>(rows: T[], idOf: (r: T) => string, prefs: NewsPrefs, weight: (r: T) => number = () => 0): T[] {
  const sc = (r: T) => (prefs.rate ? verdictOf(idOf(r))?.score ?? 0 : 0);
  const kept = prefs.rate && prefs.min ? rows.filter((r) => sc(r) >= prefs.min) : rows;
  if (prefs.sort !== "rel") return kept;
  return kept.map((r, i) => [r, i, sc(r), weight(r)] as const)
    .sort((a, b) => b[2] - a[2] || b[3] - a[3] || a[1] - b[1]).map(([r]) => r);
}

/** Relevance without the AI for a feed story: regulator alerts first, then how many outlets carried it, then tickers. */
export const storyWeight = (g: { alert?: boolean; others?: unknown[]; tickers?: unknown[] }) =>
  (g.alert ? 1000 : 0) + (g.others?.length ?? 0) * 10 + Math.min(g.tickers?.length ?? 0, 5);
