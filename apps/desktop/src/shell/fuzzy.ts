// Fuzzy ranking for the command line (search.ts): function codes, titles and security tickers. Pure (no DOM, no
// registry): callers hand in the candidates, so the ranking is unit-tested (tests/cmdline.test.ts).
// Tiers, best first: exact code > code prefix > alias > word of the title > title substring > one-typo code >
// letters of the code in order ("CHRT" -> CHART) > letters of the title in order. Inside a tier shorter codes win,
// then a small bonus for the functions the user ran lately, then alphabetical.

/** Upper case without accents ("Gráfico" -> "GRAFICO"). */
export const fold = (s: string) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").toUpperCase();

const SEP = /[\s\-._/:]/;

/** How well `q` matches `cand` as letters in order (both already folded); null when it does not. Consecutive letters,
 *  a first letter at the start and letters after a separator score higher, gaps cost a little. */
export function subseqScore(q: string, cand: string): number | null {
  if (!q || q.length > cand.length) return null;
  let at = 0, score = 0, prev = -2;
  for (let i = 0; i < q.length; i++) {
    const j = cand.indexOf(q[i], at);
    if (j < 0) return null;
    score += 1;
    if (j === 0) score += 8;
    else if (SEP.test(cand[j - 1])) score += 6;
    if (j === prev + 1) score += 5;
    else if (prev >= 0) score -= Math.min(3, j - prev - 1) * 0.5;
    prev = j;
    at = j + 1;
  }
  return score - cand.length * 0.05;
}

/** True when two different words differ by one insertion, deletion, substitution or adjacent swap. */
export function oneTypo(a: string, b: string): boolean {
  if (a === b || Math.abs(a.length - b.length) > 1) return false;
  if (a.length === b.length) {
    let i = 0;
    while (a[i] === b[i]) i++;
    return a.slice(i + 1) === b.slice(i + 1) || (a[i] === b[i + 1] && a[i + 1] === b[i] && a.slice(i + 2) === b.slice(i + 2));
  }
  const [s, l] = a.length < b.length ? [a, b] : [b, a];
  let i = 0;
  while (i < s.length && s[i] === l[i]) i++;
  return s.slice(i) === l.slice(i + 1);
}

export interface FnLike { name: string; title: [pt: string, en: string]; aliases?: string[] }
export type Why = "exact" | "prefix" | "alias" | "word" | "title" | "typo" | "letters" | "title-letters";
export interface Ranked<T> { item: T; score: number; why: Why }

export interface RankOpts<T> {
  /** Most functions returned (default 8). */
  limit?: number;
  /** Functions to leave out (internal ones). */
  skip?: (d: T) => boolean;
  /** Bonus 0..1 for a function the user ran recently (1 = the latest). */
  recency?: (name: string) => number;
}

/** The functions matching `query`, best first. A query shorter than 1 character matches nothing. */
export function rankFunctions<T extends FnLike>(query: string, defs: Iterable<T>, opts: RankOpts<T> = {}): Ranked<T>[] {
  const q = fold(query.trim());
  if (!q) return [];
  const out: Ranked<T>[] = [];
  for (const d of defs) {
    if (opts.skip?.(d)) continue;
    const hit = scoreFn(q, d);
    if (!hit) continue;
    const bonus = Math.min(1, Math.max(0, opts.recency?.(d.name) ?? 0)) * 24;
    out.push({ item: d, score: hit[0] + bonus, why: hit[1] });
  }
  out.sort((a, b) => b.score - a.score || a.item.name.localeCompare(b.item.name));
  return out.slice(0, opts.limit ?? 8);
}

function scoreFn(q: string, d: FnLike): [number, Why] | null {
  const name = fold(d.name);
  if (name === q) return [1000, "exact"];
  if (name.startsWith(q)) return [900 - (name.length - q.length) * 2, "prefix"];
  const aliases = (d.aliases ?? []).map(fold);
  if (aliases.includes(q)) return [850, "alias"];
  const ap = aliases.filter((a) => a.startsWith(q));
  if (ap.length) return [700 - (Math.min(...ap.map((a) => a.length)) - q.length), "alias"];
  const titles = d.title.map(fold);
  if (q.length >= 3) {
    for (const ti of titles) {
      const words = ti.split(/[^A-Z0-9]+/).filter(Boolean);
      const w = words.findIndex((x) => x.startsWith(q));
      if (w >= 0) return [600 - w * 4 - ti.length * 0.1, "word"];
    }
    const sub = titles.find((ti) => ti.includes(q));
    if (sub) return [500 - sub.indexOf(q) * 0.5 - sub.length * 0.1, "title"];
  }
  if (q.length >= 3 && [name, ...aliases].some((n) => oneTypo(q, n))) return [400, "typo"];
  if (q.length >= 3 && name[0] === q[0]) {  // letters in order, first letter kept ("CHRT" -> CHART, not any name with C…R…T)
    const s = subseqScore(q, name);
    if (s !== null) return [300 + Math.min(s, 60), "letters"];
  }
  if (q.length >= 4) {
    let best: number | null = null;
    for (const ti of titles) {
      const s = subseqScore(q, ti);
      if (s !== null && (best === null || s > best)) best = s;
    }
    // Letters spread over a long title match almost anything: require a tight match (few gaps).
    if (best !== null && best >= q.length * 1.4) return [100 + Math.min(best, 60), "title-letters"];
  }
  return null;
}

/** Security hits reordered for what was typed: the exact ticker first, then tickers that start with it (those the user
 *  opened lately before the others), then the rest in the worker's own order. Stable. */
export function rankSecurities<T extends { ticker: string }>(query: string, hits: readonly T[], recent: readonly string[] = []): T[] {
  const q = fold(query.trim());
  const rec = new Set(recent.map(fold));
  const tier = (h: T) => {
    const tk = fold(h.ticker);
    if (tk === q) return 0;
    if (tk.startsWith(q)) return rec.has(tk) ? 1 : 2;
    return 3;
  };
  return hits.map((h, i) => ({ h, i, k: tier(h) })).sort((a, b) => a.k - b.k || a.i - b.i).map((x) => x.h);
}

/** Recent securities that match what was typed (ticker prefix first, then letters in order), at most `limit`. */
export function matchRecentSecurities(query: string, recent: readonly string[], limit = 3): string[] {
  const q = fold(query.trim());
  if (!q) return recent.slice(0, limit);
  const scored: [string, number][] = [];
  for (const tk of recent) {
    const f = fold(tk);
    if (f === q) scored.push([tk, 1000]);
    else if (f.startsWith(q)) scored.push([tk, 900 - f.length]);
    else if (q.length >= 3) {
      const s = subseqScore(q, f);
      if (s !== null) scored.push([tk, 300 + s]);
    }
  }
  scored.sort((a, b) => b[1] - a[1]);
  return scored.slice(0, limit).map((x) => x[0]);
}
