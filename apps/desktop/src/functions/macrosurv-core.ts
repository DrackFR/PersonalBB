// Pure logic of the central-bank, country and forecast screens (CBRT, FOMS, FCI, CLI, COUN, EMRV, WFII, EQRP, SURV,
// CPFC). No DOM, no app state: tested by tests/macrosurv.test.ts.

export type Lang = "pt" | "en";
export type Pair = [pt: string, en: string];

export interface Move { date: string; from: number; to: number; bp: number }

/** "▲ 25 pb" / "▼ 50 bp"; null when there is no move. */
export function moveText(move: Move | null | undefined, lang: Lang): string | null {
  if (!move) return null;
  return `${move.bp > 0 ? "▲" : "▼"} ${Math.abs(Math.round(move.bp))} ${lang === "en" ? "bp" : "pb"}`;
}

/** A signed figure with its sign written ("+1.2", "-0.4", "0.0"); null stays null. */
export function signed(x: number | null | undefined, digits = 1): string | null {
  if (x === null || x === undefined || Number.isNaN(x)) return null;
  const s = x.toFixed(digits);
  return x > 0 && Number(s) !== 0 ? `+${s}` : Number(s) === 0 ? (0).toFixed(digits) : s;
}

export interface WordOp { 0: "=" | "-" | "+"; 1: string }

/** The word operations of a changed sentence as two readable sides: what the earlier text had, what the new one has. */
export function diffSides(ops: [string, string][]): { old: [boolean, string][]; new: [boolean, string][] } {
  const out = { old: [] as [boolean, string][], new: [] as [boolean, string][] };
  for (const [op, text] of ops) {
    if (op !== "+") out.old.push([op === "-", text]);
    if (op !== "-") out.new.push([op === "+", text]);
  }
  return out;
}

export const PHASES: Record<string, Pair> = {
  expansion: ["Expansão", "Expansion"],
  downturn: ["Desaceleração", "Downturn"],
  slowdown: ["Retração", "Slowdown"],
  recovery: ["Recuperação", "Recovery"],
};

export interface SurveyLine { source: string; def_pt: string; def_en: string; round: string | null; values: Record<string, number>; computed: string[] }

/** The year columns a set of survey lines fills, in order, with the longer run last. */
export function surveyColumns(lines: SurveyLine[], years: string[], longRun = "LT"): string[] {
  const used = new Set(lines.flatMap((l) => Object.keys(l.values)));
  return [...years, longRun].filter((y) => used.has(y));
}

/** Highest minus lowest forecast of one column across sources (null under two values). Definitions differ. */
export function spread(lines: SurveyLine[], column: string): number | null {
  const values = lines.map((l) => l.values[column]).filter((v) => v !== undefined && v !== null);
  return values.length < 2 ? null : Math.round((Math.max(...values) - Math.min(...values)) * 100) / 100;
}

/** Points of a polyline over `values` in a w×h box; gaps (null) split it. Flat series sit in the middle. */
export function linePaths(values: (number | null)[], w: number, h: number, pad = 2): string[] {
  const nums = values.filter((v): v is number => v !== null && v !== undefined);
  if (nums.length < 2) return [];
  const min = Math.min(...nums), max = Math.max(...nums), span = max - min;
  const step = (w - 2 * pad) / Math.max(1, values.length - 1);
  const paths: string[] = [];
  let part: string[] = [];
  values.forEach((v, i) => {
    if (v === null || v === undefined) {
      if (part.length > 1) paths.push(part.join(" "));
      part = [];
      return;
    }
    const y = span === 0 ? h / 2 : pad + (max - v) / span * (h - 2 * pad);
    part.push(`${(pad + i * step).toFixed(1)},${y.toFixed(1)}`);
  });
  if (part.length > 1) paths.push(part.join(" "));
  return paths;
}

/** A forecast history of annual rows by commodity group, in the order the rows come. */
export function byGroup<T extends { group: string | null }>(rows: T[]): [string, T[]][] {
  const out = new Map<string, T[]>();
  for (const r of rows) {
    const key = r.group ?? "—";
    if (!out.has(key)) out.set(key, []);
    out.get(key)!.push(r);
  }
  return [...out];
}

/** The oldest ingestion time among the sources and whether any is stale or failed (for the panel's status line). */
export function worstSource(sources: Record<string, { ingested_at?: string | null; stale?: boolean; error?: string | null } | null | undefined>):
  { ingested: string | null; stale: boolean; failed: string[] } {
  let ingested: string | null = null, stale = false;
  const failed: string[] = [];
  for (const [name, s] of Object.entries(sources)) {
    if (!s) continue;
    if (s.error) failed.push(name);
    if (s.stale) stale = true;
    if (s.ingested_at && (ingested === null || s.ingested_at < ingested)) ingested = s.ingested_at;
  }
  return { ingested, stale, failed };
}
