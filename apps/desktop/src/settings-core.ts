// Settings shared by several windows (state.ts): every window keeps a copy in memory and the last stored state it knows
// (`base`). A window writes only the keys it changed itself, so a stale copy never undoes what another window set. Pure
// (tests/shellfns.test.ts).

type Rec = Record<string, unknown>;
const same = (a: unknown, b: unknown) => a === b || JSON.stringify(a) === JSON.stringify(b);

/** Keys `cur` changed since `base`. */
export const changedKeys = (cur: Rec, base: Rec): string[] => [...new Set([...Object.keys(cur), ...Object.keys(base)])].filter((k) => !same(cur[k], base[k]));

/** What to store: the stored settings with this window's own changes (`skip`: keys this window never writes). */
export function mergeSettings(stored: Rec, cur: Rec, base: Rec, skip: readonly string[] = []): Rec {
  const out = { ...stored };
  for (const k of changedKeys(cur, base)) {
    if (skip.includes(k)) continue;
    if (cur[k] === undefined) delete out[k];
    else out[k] = cur[k];
  }
  return out;
}

/** Take another window's settings into `cur` in place; the keys this window changed and has not stored yet stay. Returns the
 *  keys that changed here. */
export function adoptInto(cur: Rec, next: Rec, base: Rec, skip: readonly string[] = []): string[] {
  const own = new Set(changedKeys(cur, base));
  const out: string[] = [];
  for (const k of new Set([...Object.keys(next), ...Object.keys(base)])) {
    if (own.has(k) || skip.includes(k) || same(cur[k], next[k])) continue;
    if (next[k] === undefined) delete cur[k];
    else cur[k] = next[k];
    out.push(k);
  }
  return out;
}
