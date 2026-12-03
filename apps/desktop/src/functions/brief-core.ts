// BRIEF's pure helpers (no DOM): the edition's shapes as the worker sends them (briefing.py), the paragraphs with the AI
// rewrite applied, the text read aloud, the hero's background path, the dual-axis chart geometry, the voice choice and
// the archive grouping. Unit-tested in tests/brief-core.test.ts.
import { ticks } from "./bnef-core";
import { CHARS_PER_SEC, speechChunks } from "./docv-core";

export type Lang = "pt" | "en";
export type Pair = [pt: string, en: string];

export interface Part { text: string; ref?: number; kind?: "num" | "src" | "time"; dir?: "up" | "down" | "flat" | null; at?: string; orig?: string }
export interface Paragraph { lead: string; kind: "story" | "numbers"; parts: Part[] }
export interface Chart { node: string; title: string; unit: string; x: string[]; series: { id: string; name: string; values: (number | null)[] }[]; source: string | null; asof: string | null; cmd?: string | null }
export interface Table { cols: Pair[]; kinds: ("time" | "text" | "num")[]; rows: (string | number | null)[][] }
export interface Section { id: string; title: Pair; paragraphs: Paragraph[]; table?: Table; chart?: Chart; note?: string; empty_reason?: string }
export interface Item {
  n: number; key: string; title: string; title_tr: string | null; url: string | null; publisher: string; code: string; group: string; kind: string;
  published_at: string | null; latest: string | null; lang: string; outlets: number; others: { publisher: string; title: string; url: string }[];
  tickers: string[]; cats: string[]; regions: string[]; summary: string | null; authors: string[]; image: boolean; doc: string | null;
}
export interface Hero { word: string; word_src: string; theme: string | null; tone: number | null; lines: { text: string; ref?: number }[]; spark: number[]; spark_symbol: string | null; spark_label: string | null; image_ref: number | null }
export interface Body { v: number; lang: Lang; day: string; since: string; built_at: string; window_h: number; regions: string[]; hero: Hero; items: Item[]; sections: Section[]; errors: Record<string, string>; fixture: boolean; sources: string[] }
export interface AiRewrite { hero_word: string; lines: string[]; sections: Record<string, Paragraph[]>; dropped: number; fallback: string[]; model: string; cost: number | null; at: string; note: string }
export interface EditionRow { id: number; day: string; lang: Lang; rev: number; ts: string; trigger: string; since: string | null; content: "numbers" | "ai"; hero: string | null; lines: string[]; cost: number | null; model: string | null; inbox_id: string | null; ai_done: boolean; body?: Body; ai?: AiRewrite | null }
export interface BriefSettings {
  enabled: boolean; hour: number; lang: Lang; content: "numbers" | "ai"; sections: { id: string; on: boolean }[]; regions: string[];
  window_min_h: number; window_max_h: number; include_watch: boolean; inbox: boolean; notify: boolean;
}
export interface Job { state: "idle" | "running" | "done" | "failed"; done?: string[]; total?: number; id?: number | null; note?: string | null; trigger?: string; lang?: string | null }
export interface Payload {
  settings: BriefSettings; lang: Lang; day: string; edition: EditionRow | null; prev_id: number | null; next_id: number | null; today_id: number | null;
  status: { state: { status?: string; note?: string | null; trigger?: string } | null; next_at: string | null; busy: boolean; job: Job; ai: string | null; background: string | null; auto_off: string | null; fixture: boolean };
  sections: { id: string; title: Pair }[]; regions: string[]; inbox_kind: string; note: Pair;
  result?: { cost?: number | null; dropped?: number; fallback?: string[]; translated?: number; failed?: number }; disabled?: string;
}

export const pick = (p: Pair | string[] | undefined, lang: Lang): string => (p ? (lang === "en" ? p[1] ?? p[0] : p[0]) : "");

/** The sections as shown: with the AI rewrite on, each rewritten section's paragraphs replace the edition's. */
export function shownSections(body: Body, ai: AiRewrite | null | undefined, useAi: boolean): Section[] {
  if (!useAi || !ai) return body.sections;
  return body.sections.map((s) => (ai.sections[s.id] ? { ...s, paragraphs: ai.sections[s.id] } : s));
}

/** The hero lines as shown (AI lines keep no links). */
export function shownHero(body: Body, ai: AiRewrite | null | undefined, useAi: boolean): { word: string; lines: { text: string; ref?: number }[] } {
  if (!useAi || !ai) return { word: body.hero.word, lines: body.hero.lines };
  return { word: ai.hero_word || body.hero.word, lines: ai.lines.length ? ai.lines.map((text) => ({ text })) : body.hero.lines };
}

/** The visible text of a part: a time part in the reader's zone and language, anything else as sent (the worker swaps a
 *  linked headline for its translation when one was made). */
export function partText(p: Part, tz: string, lang: Lang): string {
  if (p.kind === "time" && p.at) return hm(p.at, tz, lang) ?? p.text;
  return p.text;
}

export function hm(iso: string, tz: string, lang: Lang): string | null {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime()) || iso.length <= 10) return null;
  try {
    return new Intl.DateTimeFormat(lang === "en" ? "en-GB" : "pt-BR", { timeZone: tz, hour: "2-digit", minute: "2-digit" }).format(d);
  } catch {
    return new Intl.DateTimeFormat(lang === "en" ? "en-GB" : "pt-BR", { hour: "2-digit", minute: "2-digit" }).format(d);
  }
}

/** A paragraph as one line of text (lead-in, then the parts), for reading aloud and copying. */
export function paragraphText(p: Paragraph, tz: string, lang: Lang): string {
  const body = p.parts.map((x) => partText(x, tz, lang)).join("");
  return `${p.lead} ${body}`.replace(/\s+/g, " ").trim();
}

export interface SpeechStep { sec: number; par: number; text: string }

/** What is read, in order: each section's title, then its paragraphs (an empty section is skipped). par -1 = the title. */
export function speechPlan(secs: Section[], tz: string, lang: Lang, heroWord?: string, heroLines: string[] = []): SpeechStep[] {
  const out: SpeechStep[] = [];
  if (heroWord) out.push({ sec: -1, par: -1, text: [heroWord.charAt(0) + heroWord.slice(1).toLowerCase(), ...heroLines].join(". ") + "." });
  secs.forEach((s, i) => {
    if (!s.paragraphs.length) return;
    out.push({ sec: i, par: -1, text: pick(s.title, lang) + "." });
    s.paragraphs.forEach((p, k) => out.push({ sec: i, par: k, text: paragraphText(p, tz, lang) }));
  });
  return out;
}

/** Chunks of one step (engines stop in the middle of long utterances). */
export const stepChunks = (s: SpeechStep) => speechChunks(s.text).map((c) => c.t);

/** Seconds to read the plan from step `from` at `rate`. */
export function speechSeconds(plan: SpeechStep[], rate: number, from = 0): number {
  let n = 0;
  for (let i = Math.max(0, from); i < plan.length; i++) n += plan[i].text.length;
  return n / CHARS_PER_SEC / (rate || 1);
}

export const minutesText = (sec: number): string => `${Math.max(1, Math.round(sec / 60))} min`;

export interface VoiceLike { name: string; lang: string; localService: boolean; default?: boolean }
/** The voice for the edition's language: the saved one if it speaks that language, else a local one, else any; none when
 *  no installed voice speaks it (Portuguese is never read with an English voice). */
export function voiceFor<V extends VoiceLike>(voices: V[], lang: Lang, saved?: string | null): V | undefined {
  const want = lang === "en" ? "en" : "pt";
  const ok = voices.filter((v) => v.lang.toLowerCase().replace("_", "-").startsWith(want));
  const pref = lang === "en" ? /^en-us/i : /^pt-br/i;
  return ok.find((v) => v.name === saved) ?? ok.find((v) => pref.test(v.lang) && v.localService) ?? ok.find((v) => v.localService) ?? ok.find((v) => pref.test(v.lang)) ?? ok[0];
}

/** The section order of the rail: the edition's own order (what was built), each id once. */
export function railIds(secs: Section[]): string[] {
  return [...new Set(secs.map((s) => s.id))];
}

/** The settings' sections after moving one up (-1) or down (+1). Pure. */
export function moveSection(list: { id: string; on: boolean }[], id: string, delta: -1 | 1): { id: string; on: boolean }[] {
  const i = list.findIndex((x) => x.id === id), j = i + delta;
  if (i < 0 || j < 0 || j >= list.length) return list;
  const out = list.slice();
  [out[i], out[j]] = [out[j], out[i]];
  return out;
}

// ---------------------------------------------------------------- hero background

/** The SVG line and area paths of a sparkline across w × h (the lower 60 % of the hero), or null with < 2 values. */
export function heroPath(values: (number | null)[], w: number, h: number): { line: string; area: string; dir: "up" | "down" | "flat" } | null {
  const pts = values.map((v, i) => [i, v] as const).filter((p): p is readonly [number, number] => typeof p[1] === "number" && Number.isFinite(p[1]));
  if (pts.length < 2) return null;
  const lo = Math.min(...pts.map((p) => p[1])), hi = Math.max(...pts.map((p) => p[1]));
  const span = hi - lo || 1, n = values.length - 1 || 1;
  const top = h * 0.4, bottom = h - 4;
  const xy = pts.map(([i, v]) => [(i / n) * w, bottom - ((v - lo) / span) * (bottom - top)] as const);
  const f = (x: number) => Math.round(x * 10) / 10;
  const line = xy.map(([x, y], k) => `${k ? "L" : "M"}${f(x)},${f(y)}`).join("");
  const area = `${line}L${f(xy[xy.length - 1][0])},${h}L${f(xy[0][0])},${h}Z`;
  const first = pts[0][1], last = pts[pts.length - 1][1];
  const dir = last > first * 1.001 ? "up" : last < first * 0.999 ? "down" : "flat";
  return { line, area, dir };
}

// ---------------------------------------------------------------- the dual-axis chart

export interface AxisTick { v: number; y: number; label: string }
export interface ChartGeom {
  w: number; h: number; plot: { l: number; r: number; t: number; b: number };
  left: AxisTick[]; right: AxisTick[]; lines: string[]; years: { x: number; label: string }[]; zero: number | null;
}

/** Compact number for an axis: 30 / 2,5 / 1.200. */
export function axisLabel(v: number, lang: Lang, step: number): string {
  const d = step >= 1 || v === 0 ? 0 : step >= 0.1 ? 1 : 2;
  return new Intl.NumberFormat(lang === "en" ? "en-US" : "pt-BR", { minimumFractionDigits: d, maximumFractionDigits: d }).format(v);
}

/** Geometry of the embedded chart: series 1 on the left axis, series 2 on the right one (the reference's dual-line
 *  figure), year labels on the x axis, a zero line on the left axis when it crosses zero. */
export function chartGeom(ch: Chart, w: number, h: number, lang: Lang, top = 46, foot = 18, sides: [number, number] = [30, 30]): ChartGeom {
  const plot = { l: sides[0], r: w - sides[1], t: top, b: h - foot - 16 };
  const n = ch.x.length;
  const xAt = (i: number) => plot.l + (n > 1 ? (i / (n - 1)) * (plot.r - plot.l) : (plot.r - plot.l) / 2);
  const axes = ch.series.slice(0, 2).map((s) => {
    const vals = s.values.filter((v): v is number => typeof v === "number" && Number.isFinite(v));
    if (!vals.length) return null;
    const tk = ticks(Math.min(...vals), Math.max(...vals), 4);
    const lo = Math.min(tk[0], ...vals), hi = Math.max(tk[tk.length - 1], ...vals);
    const yAt = (v: number) => plot.b - ((v - lo) / (hi - lo || 1)) * (plot.b - plot.t);
    const step = tk.length > 1 ? tk[1] - tk[0] : 1;
    const line = s.values.map((v, i) => (typeof v === "number" && Number.isFinite(v) ? [xAt(i), yAt(v)] as const : null))
      .reduce((acc, p, i, arr) => (p ? acc + `${i && arr[i - 1] ? "L" : "M"}${p[0].toFixed(1)},${p[1].toFixed(1)}` : acc), "");
    return { ticks: tk.filter((v) => v >= lo && v <= hi).map((v) => ({ v, y: yAt(v), label: axisLabel(v, lang, step) })), line, lo, hi, yAt };
  });
  const a0 = axes[0], a1 = axes[1];
  // a label at each January (the first month of a year); a series shorter than a year: its first and last months
  let years = ch.x.map((d, i) => ({ d, i })).filter(({ d }) => d.slice(5, 7) === "01").map(({ d, i }) => ({ x: xAt(i), label: d.slice(0, 4) }));
  if (!years.length && n) years = [...new Set([0, n - 1])].map((i) => ({ x: xAt(i), label: ch.x[i] }));
  // at most 5 labels, evenly kept
  const keep = years.length > 5 ? years.filter((_, i) => i % Math.ceil(years.length / 5) === 0) : years;
  return {
    w, h, plot, left: a0?.ticks ?? [], right: a1?.ticks ?? [], lines: axes.map((a) => a?.line ?? ""), years: keep,
    zero: a0 && a0.lo < 0 && a0.hi > 0 ? a0.yAt(0) : null,
  };
}

/** The x axis as bands, the reference's way: a hairline at each new year (or month, for a series shorter than about
 *  14 months) and the label centred in the span it names; a span too narrow for its label is left blank, and at most
 *  `max` labels are kept (evenly). */
export function xBands(ch: Chart, g: Pick<ChartGeom, "plot">, lang: Lang, minW = 34, max = 5): { bounds: number[]; labels: { x: number; label: string }[] } {
  const n = ch.x.length;
  if (!n) return { bounds: [], labels: [] };
  const { l, r } = g.plot;
  const xAt = (i: number) => l + (n > 1 ? (i / (n - 1)) * (r - l) : (r - l) / 2);
  const t0 = Date.parse(ch.x[0]), t1 = Date.parse(ch.x[n - 1]);
  const byYear = !(Number.isFinite(t0) && Number.isFinite(t1)) || t1 - t0 > 425 * 86_400_000;
  const key = (d: string) => (byYear ? d.slice(0, 4) : d.slice(0, 7));
  const mon = new Intl.DateTimeFormat(lang === "en" ? "en-US" : "pt-BR", { month: "short", timeZone: "UTC" });
  const name = (k: string) => (byYear ? k : mon.format(new Date(`${k}-15T12:00:00Z`)).replace(".", ""));
  const starts: { i: number; k: string }[] = [];
  ch.x.forEach((d, i) => { const k = key(d); if (!starts.length || starts[starts.length - 1].k !== k) starts.push({ i, k }); });
  const bounds = starts.slice(1).map((s) => xAt(s.i));
  const spans = starts.map((s, j) => ({ x0: j ? xAt(s.i) : l, x1: j + 1 < starts.length ? xAt(starts[j + 1].i) : r, label: name(s.k) }))
    .filter((s) => s.x1 - s.x0 >= minW && /\d|\p{L}/u.test(s.label));
  const step = Math.ceil(spans.length / max) || 1;
  const keep = spans.filter((_, j) => (spans.length - 1 - j) % step === 0);
  return { bounds, labels: keep.map((s) => ({ x: (s.x0 + s.x1) / 2, label: s.label })) };
}

// ---------------------------------------------------------------- archive

export interface ArchiveGroup { month: string; rows: EditionRow[] }
/** Editions grouped by month (newest first, the order of the archive route). */
export function archiveGroups(rows: EditionRow[]): ArchiveGroup[] {
  const out: ArchiveGroup[] = [];
  for (const r of rows) {
    const m = r.day.slice(0, 7);
    const g = out[out.length - 1];
    if (g && g.month === m) g.rows.push(r);
    else out.push({ month: m, rows: [r] });
  }
  return out;
}

/** A day without its year for the archive list: "03/12" (pt) / "Dec 3" (en). */
export function dayShort(day: string, lang: Lang): string {
  const d = new Date(`${day.slice(0, 10)}T12:00:00Z`);
  if (Number.isNaN(d.getTime())) return day;
  return lang === "en" ? new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", timeZone: "UTC" }).format(d)
    : `${day.slice(8, 10)}/${day.slice(5, 7)}`;
}

export function monthName(ym: string, lang: Lang): string {
  const d = new Date(`${ym}-15T12:00:00Z`);
  if (Number.isNaN(d.getTime())) return ym;
  const s = new Intl.DateTimeFormat(lang === "en" ? "en-US" : "pt-BR", { month: "long", year: "numeric", timeZone: "UTC" }).format(d);
  return s.charAt(0).toUpperCase() + s.slice(1);
}

/** "3 of 11" progress of a build job. */
export function jobProgress(j: Job | null | undefined): { done: number; total: number; pct: number } {
  const total = j?.total || 11, done = Math.min(total, j?.done?.length ?? 0);
  return { done, total, pct: Math.round((done / total) * 100) };
}

/** The tails of the command line: language (PT/EN) and a day (YYYY-MM-DD). */
export function parseTails(tails: string[]): { lang?: Lang; day?: string } {
  const out: { lang?: Lang; day?: string } = {};
  for (const x of tails) {
    const u = x.toUpperCase();
    if (u === "PT" || u === "EN") out.lang = u.toLowerCase() as Lang;
    else if (/^\d{4}-\d{2}-\d{2}$/.test(x)) out.day = x;
  }
  return out;
}

/** Whether the screen should ask the worker to build today's edition: viewing the latest (no day or id asked), no
 *  edition of today in that language, nothing building and no build already asked in this view. */
export function needsBuild(p: Pick<Payload, "today_id" | "status">, asked: boolean, explicit: boolean): boolean {
  return !explicit && !asked && p.today_id == null && p.status.job.state !== "running" && !p.status.busy;
}

/** GET /api/brief/latest (the "brief ready" notice's poll). */
export interface Latest { id: number | null; day?: string; lang?: string; hero?: string | null; lines?: string[]; trigger?: string; notify?: boolean }

/** Whether this edition deserves a notice: a scheduled build, notices switched on, newer than the last one recorded.
 *  `seen` null = first run on this profile: record only, never replay. */
export function shouldAnnounce(l: Latest, seen: number | null): boolean {
  if (!l.id || seen === null) return false;
  return l.id > seen && l.trigger === "schedule" && l.notify === true;
}

/** Which edition the panel follows after an AI rewrite or translation of edition `id`: pinned to it only when the user
 *  had picked an edition (archive, ◂ ▸, a day); on the latest it stays unpinned, so new editions keep replacing it. */
export function pinAfterEdit(cur: { id: number | null; day: string | null }, id: number): { id: number | null; day: string | null } {
  return cur.id || cur.day ? { id, day: null } : { id: null, day: null };
}

/** Whether the latest edition replaces the one on screen when a build job ends: always when nothing is pinned, and
 *  when the user started the build (Build now) unless it failed. */
export function showsBuilt(pinned: boolean, follow: boolean, job: Pick<Job, "state">): boolean {
  return !pinned || (follow && job.state !== "failed");
}
