// The user's own default parameters of the chart studies (TDEF): saved in this browser, on top of the registry's factory
// values. A chart gets them as P:<study>; tails (chart-core.ts studyGiven), written by the screens that open charts.
import { load, save } from "../state";
import { studyById, studyParams } from "./studyregistry";

const KEY = "pbb.study.defaults";
type Saved = Record<string, Record<string, number>>;

const all = (): Saved => load<Saved>(KEY, {}) ?? {};

/** The user's saved values that differ from the factory ones (clamped to the study's bounds). */
export function savedDefaults(id: string): Record<string, number> {
  const entry = studyById(id), given = all()[id];
  if (!entry || !given) return {};
  const clamped = studyParams(entry, given);
  return Object.fromEntries(entry.params.filter((p) => p.key in given && clamped[p.key] !== p.def).map((p) => [p.key, clamped[p.key]]));
}

/** Saves `values` as the study's defaults; null (or all factory values) removes them. */
export function saveDefaults(id: string, values: Record<string, number> | null): void {
  const next = { ...all() };
  delete next[id];
  if (values) next[id] = values;
  save(KEY, next);
}

/** ["P:RSI;N=9"] for parameters that differ from the factory values, else []. `given` replaces the saved ones. */
export function paramTail(id: string, given: Record<string, number> = savedDefaults(id)): string[] {
  const entry = studyById(id);
  if (!entry) return [];
  const now = studyParams(entry, given);
  const parts = entry.params.filter((p) => now[p.key] !== p.def).map((p) => `${p.key.toUpperCase()}=${now[p.key]}`);
  return parts.length ? [`P:${id};${parts.join(";")}`] : [];
}
