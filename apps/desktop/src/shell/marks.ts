// What is typed against what is listed: the parts of a text to mark in bold, and the order of the securities found.
// Pure (tests/secbox.test.ts); accents and case do not matter.
import { fold } from "./fuzzy";

export interface Part { text: string; on: boolean }

/** `text` cut into parts, `on` those that match: each word of `words` at the start of a word, and a word of `inner`
 *  letters or more anywhere. */
export function marks(text: string, words: readonly string[], inner = 3): Part[] {
  const chars = [...text];
  // folded one character at a time, so the positions stay those of `text`
  const flat = chars.map((c) => { const f = fold(c); return f.length === 1 ? f : " "; }).join("");
  const on = new Array<boolean>(chars.length).fill(false);
  for (const w of words) {
    if (!w) continue;
    for (let i = flat.indexOf(w); i >= 0; i = flat.indexOf(w, i + 1)) {
      if (w.length < inner && i > 0 && /[\p{L}\p{N}]/u.test(flat[i - 1])) continue;
      on.fill(true, i, i + w.length);
    }
  }
  const out: Part[] = [];
  for (let i = 0; i < chars.length;) {
    let j = i;
    while (j < chars.length && on[j] === on[i]) j++;
    out.push({ text: chars.slice(i, j).join(""), on: on[i] });
    i = j;
  }
  return out;
}

/** Choices in the terminal's order: the symbol typed exactly, then the symbols that start with it, then the rest as they
 *  came. Stable; a label ("PETR4 BZ Equity") typed in full counts as exact. */
export function rankChoices<T extends { label: string }>(typed: string, list: readonly T[]): T[] {
  const q = fold(typed.trim()).replace(/\s+/g, " ");
  const tier = (c: T) => {
    const label = fold(c.label), sym = label.split(" ")[0];
    return label === q || sym === q ? 0 : label.startsWith(q) ? 1 : 2;
  };
  return list.map((c, i) => ({ c, i, k: tier(c) })).sort((a, b) => a.k - b.k || a.i - b.i).map((x) => x.c);
}

/** True when every word typed starts a word of the choice (used to keep the rows on screen while the next ones load). */
export function stillMatches(typed: string, c: { label: string; name: string }): boolean {
  const have = fold(`${c.label} ${c.name}`).split(/[^\p{L}\p{N}^=.&-]+/u);
  return fold(typed).split(/\s+/).filter(Boolean).every((w) => have.some((h) => h.startsWith(w)));
}
