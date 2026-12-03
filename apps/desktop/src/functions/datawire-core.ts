// Pure helpers of the Data Wire stories in FIRS (worker datawire.py): the structured body `ds` = {lead, bullets, table?,
// links} per language, inline links matched by label, the compact table, the story kinds and the combined filter chip.
// No DOM here: tests/datawire.test.ts runs it in node.
import type { Story } from "./news-core";

export type DsBullet = string | { text: string; tip?: string };
export interface DsLink { label: string; cmd?: string; url?: string | null; head?: boolean; tip?: string }
export interface DsTable { caption?: string; cols: string[]; rows: (string | null)[][]; num?: number[] }
export interface DS { lead: string; bullets: DsBullet[]; table?: DsTable | null; links?: DsLink[] }
/** A wire row with the Data Wire fields (news-core's Story stays as it is). */
export type DwStory = Story & { ds?: { pt?: DS; en?: DS } | DS; dw_kind?: string; title_pt?: string; title_en?: string; scope?: string; dw_source?: string };

/** The publisher the worker stamps on every Data Wire row (datawire.PUBLISHER). */
export const DW_PUBLISHER = "Fio de dados / Data Wire";
export const DW_KINDS: [kind: string, pt: string, en: string][] = [
  ["analyst", "Ações de analistas (preço-alvo e recomendação)", "Analyst actions (targets and ratings)"],
  ["earnings", "Resultados contra o consenso", "Earnings vs. estimates"],
  ["moves", "Grandes variações de preço", "Large price moves"],
  ["dividends", "Dividendos e JCP aprovados", "Dividends declared"],
  ["macro", "Indicadores macro contra o consenso", "Macro prints vs. consensus"],
  ["mna", "Fusões e aquisições", "M&A filings"],
];

export const isDataWire = (s: Pick<Story, "source">): boolean => s.source === "datawire";

const isDs = (x: unknown): x is DS => !!x && typeof x === "object" && typeof (x as DS).lead === "string";

/** The body in the display language (the worker sends both; an older answer may send one). */
export function dsFor(s: DwStory, lang: "pt" | "en"): DS | null {
  const d = s.ds;
  if (!d) return null;
  if (isDs(d)) return d;
  const pick = (d as { pt?: DS; en?: DS })[lang] ?? (d as { pt?: DS; en?: DS })[lang === "pt" ? "en" : "pt"];
  return isDs(pick) ? pick : null;
}

/** The headline in the display language. */
export const titleFor = (s: DwStory, lang: "pt" | "en"): string => (lang === "en" ? s.title_en : s.title_pt) || s.title;

export const bulletText = (b: DsBullet): string => (typeof b === "string" ? b : b?.text ?? "");
export const bulletTip = (b: DsBullet): string => (typeof b === "string" ? "" : b?.tip ?? "");

export interface Seg { text: string; link?: DsLink }
/** Text split into plain and linked pieces: each inline link (not `head`) turns the first occurrence of its label into a
 *  link; longer labels win over the shorter ones they contain; pieces never overlap. */
export function linkify(text: string, links: readonly DsLink[] = []): Seg[] {
  const hits: { at: number; end: number; link: DsLink }[] = [];
  for (const l of [...links].filter((x) => !x.head && x.label).sort((a, b) => b.label.length - a.label.length)) {
    let from = 0;
    while (from <= text.length) {
      const at = text.indexOf(l.label, from);
      if (at < 0) break;
      const end = at + l.label.length;
      if (!hits.some((h) => at < h.end && end > h.at)) { hits.push({ at, end, link: l }); break; }
      from = at + 1;
    }
  }
  hits.sort((a, b) => a.at - b.at);
  const out: Seg[] = [];
  let pos = 0;
  for (const h of hits) {
    if (h.at > pos) out.push({ text: text.slice(pos, h.at) });
    out.push({ text: text.slice(h.at, h.end), link: h.link });
    pos = h.end;
  }
  if (pos < text.length || !out.length) out.push({ text: text.slice(pos) });
  return out;
}

export interface Cell { text: string; num: boolean }
/** The table as cells: numeric columns right-aligned, a missing value printed as n/a (n/d in Portuguese). */
export function tableModel(tb: DsTable | null | undefined, lang: "pt" | "en"): { caption: string; head: Cell[]; rows: Cell[][] } | null {
  if (!tb || !tb.cols?.length || !tb.rows?.length) return null;
  const num = new Set(tb.num ?? []);
  const na = lang === "pt" ? "n/d" : "n/a";
  return {
    caption: tb.caption ?? "",
    head: tb.cols.map((c, i) => ({ text: c, num: num.has(i) })),
    rows: tb.rows.map((r) => tb.cols.map((_, i) => ({ text: r[i] == null || r[i] === "" ? na : String(r[i]), num: num.has(i) }))),
  };
}

export type Part = "head" | "lead" | "bullets" | "caption" | "table";
/** What a Data Wire row prints, in order: link lines (head), the lead, the bullets, then (open rows only) the table. */
export function bodyParts(d: DS, open: boolean): Part[] {
  const out: Part[] = [];
  if ((d.links ?? []).some((l) => l.head)) out.push("head");
  if (d.lead) out.push("lead");
  if (d.bullets?.some((b) => bulletText(b))) out.push("bullets");
  if (open && d.table?.rows?.length) out.push(...(d.table.caption ? (["caption", "table"] as Part[]) : (["table"] as Part[])));
  return out;
}

/** Off kinds of the FIRS settings: a Data Wire row of a kind turned off is hidden. */
export const kindShown = (s: DwStory, off: readonly string[]): boolean => !isDataWire(s) || !off.includes(s.dw_kind ?? "");

/** The one chip of the filter box: the facets joined with ", " (the box truncates it with an ellipsis). */
export const chipText = (facets: readonly (string | null | undefined | false)[]): string => facets.filter(Boolean).join(", ");

/** The generators' status as short lines for the settings dialog: "analyst: ok 14:02 (3)" / "macro: error …". */
export function statusLines(st: any, fmtTime: (iso: string) => string): string[] {
  const gens = st?.gens ?? {};
  return Object.keys(gens).sort().map((g) => {
    const x = gens[g] ?? {};
    const when = x.last_ok ? fmtTime(x.last_ok) : "—";
    return `${g}: ${x.last_error ? `${x.last_error}`.slice(0, 120) : `ok ${when}`}${x.count != null ? ` (${x.count})` : ""}`;
  });
}
