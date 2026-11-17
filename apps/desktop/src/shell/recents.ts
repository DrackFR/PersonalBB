// Recent securities for the command line, kept in localStorage (key below): the ones named by the commands the user ran,
// newest first, beyond the 50 commands that `history` (state.ts) keeps. Pure helpers plus one persisting wrapper.
import { load, save } from "../state";

export const RECENT_SECURITIES_KEY = "pbb.recentSecurities";
export const MAX_RECENT_SECURITIES = 30;

/** `fresh` (newest first) followed by the `stored` ones it does not repeat, at most `max`. */
export function mergeRecents(fresh: readonly string[], stored: readonly string[], max = MAX_RECENT_SECURITIES): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const s of [...fresh, ...stored]) {
    if (!s || seen.has(s)) continue;
    seen.add(s);
    out.push(s);
    if (out.length === max) break;
  }
  return out;
}

/** The securities the command lines name (`secOf` reads one; undefined = none), newest first, no repeats. */
export function securitiesOf(cmds: readonly string[], secOf: (cmd: string) => string | undefined): string[] {
  return mergeRecents(cmds.map((c) => { try { return secOf(c); } catch { return undefined; } }).filter((s): s is string => !!s), []);
}

let cached: string[] | null = null;

/** Recent securities: those named by `history` first, then the ones remembered from earlier sessions. Persists the merge
 *  when it changed. */
export function recentSecurities(history: readonly string[], secOf: (cmd: string) => string | undefined): string[] {
  const stored = cached ?? load<string[]>(RECENT_SECURITIES_KEY, []).filter((s) => typeof s === "string");
  const merged = mergeRecents(securitiesOf(history, secOf), stored);
  if (!cached || merged.length !== cached.length || merged.some((s, i) => s !== cached![i])) save(RECENT_SECURITIES_KEY, merged);
  cached = merged;
  return merged;
}
