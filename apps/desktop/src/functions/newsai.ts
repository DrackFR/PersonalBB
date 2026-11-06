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
  /** Rate and translate headlines with AI. */
  ai: boolean;
  /** "time" = latest first; "rel" = most relevant first, then latest. */
  sort: "time" | "rel";
  /** Hide headlines scored below this (0 = show all). */
  min: number;
  /** Show the original headline instead of the translation. */
  original: boolean;
}
const DEFAULT_PREFS: NewsPrefs = { ai: true, sort: "time", min: 0, original: false };
export const newsPrefs = (): NewsPrefs => ({ ...DEFAULT_PREFS, ...load<Partial<NewsPrefs>>(NEWS_PREFS_KEY, {}) });
export const saveNewsPrefs = (p: Partial<NewsPrefs>) => save(NEWS_PREFS_KEY, { ...newsPrefs(), ...p });

const verdicts = new Map<string, Verdict>();
const lang = () => (settings.lang === "en" ? "en" : "pt");
const vkey = (id: string) => `${lang()}:${id}`;
export const verdictOf = (id: string): Verdict | undefined => verdicts.get(vkey(id));

/** Last outcome, for the status chip: how many rated, the model, the session's cost, and why AI is off if it is. */
export const aiState = { rated: 0, cost: 0, model: "Claude Haiku 5.5", disabled: "" as string, error: "" as string };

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
 *  each one that brought verdicts, so the list fills in as they arrive). True when any verdict arrived. One run at
 *  a time across panels. */
export async function rankItems(items: RankItem[], signal?: AbortSignal, onRound?: () => void): Promise<boolean> {
  if (!newsPrefs().ai) return false;
  while (inflight) await inflight.catch(() => false);  // NEWS and TOP both call: never two runs at once
  const todo = items.filter((x) => x.id && x.title && !verdicts.has(vkey(x.id)));
  if (!todo.length || signal?.aborted) return false;
  const run = (async () => {
    let got = false;
    for (let round = 0; round < 4; round++) {
      const left = todo.filter((x) => !verdicts.has(vkey(x.id)));
      if (!left.length || signal?.aborted) break;
      const sent = new Map(left.slice(0, 160).map((x) => [wireId(x.id), x] as const));
      const d = await post("/api/ai/news/rank", { lang: lang(), items: [...sent].map(([id, x]) => ({
        id, title: x.title, summary: x.summary ?? undefined, source: x.source ?? undefined })) });
      aiState.disabled = d.disabled ?? "";
      aiState.error = d.error ?? "";
      aiState.cost += d.cost ?? 0;
      let fresh = false;
      for (const [wid, v] of Object.entries(d.items as Record<string, Verdict>)) {
        const id = sent.get(wid)?.id;
        if (!id) continue;
        if (!verdicts.has(vkey(id))) fresh = true;
        verdicts.set(vkey(id), v);
      }
      aiState.rated = [...verdicts.keys()].filter((k) => k.startsWith(`${lang()}:`)).length;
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

/** Headline text: the translation with its yellow "Tradução:" label when there is one (and the original is not
 *  asked for), else the headline itself. */
export function headlineText(title: string, v: Verdict | undefined, prefs: NewsPrefs): (string | HTMLElement)[] {
  if (v?.tr && !prefs.original) return [el("span", { class: "nws-trl" }, t("Tradução: ", "Translation: ")), v.tr];
  return [title];
}

/** Row class from the score: 4–5 = important (bold headline font), 5 also hot (red, as in the reference), 1 = dimmed. */
export const relClass = (v: Verdict | undefined) =>
  (v?.score === 5 ? "nws-hot nws-imp" : v?.score === 4 ? "nws-imp" : v?.score === 1 ? "nws-low" : "");

/** Order and filter by the preferences: relevance first when asked, low scores hidden when asked. */
export function arrange<T>(rows: T[], idOf: (r: T) => string, prefs: NewsPrefs): T[] {
  const sc = (r: T) => verdictOf(idOf(r))?.score ?? 0;
  const kept = prefs.ai && prefs.min ? rows.filter((r) => sc(r) >= prefs.min) : rows;
  return prefs.ai && prefs.sort === "rel" ? kept.map((r, i) => [r, i] as const).sort((a, b) => sc(b[0]) - sc(a[0]) || a[1] - b[1]).map(([r]) => r) : kept;
}
