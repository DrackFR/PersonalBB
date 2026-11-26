// DOCV logic without the DOM (tests/docs.test.ts): finding text in the document, splitting a paragraph into marked
// pieces, the reading-time estimate and speech chunks, the outline, annotation exports.
import type { Annotation, StoredDoc } from "./docstore";

export interface Block {
  id: string;
  text: string;
  h?: boolean;
  page?: number;
  speaker?: string;
  role?: string;
  section?: "prepared" | "question" | "answer" | "operator";
  rows?: string[][];
}
export interface Match { b: number; s: number; e: number }

/** Accent-free lower case of the same length, so offsets stay valid on the original text. */
export function fold(s: string): string {
  let out = "";
  for (const ch of s) {
    const f = ch.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
    out += f.length === ch.length ? f : ch.length === 1 ? (f[0] ?? ch) : ch;
  }
  return out;
}

/** "…" = exact phrase; otherwise the words as typed, as one phrase with free spacing (as a browser's find). */
export function queryRegex(q: string): RegExp | null {
  const x = fold(q.trim().replace(/^["“”']+|["“”']+$/g, "").trim());
  if (!x) return null;
  return new RegExp(x.split(/\s+/).map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("\\s+"), "g");
}

export function findMatches(blocks: Block[], q: string, max = 5000): Match[] {
  const rx = queryRegex(q);
  if (!rx) return [];
  const out: Match[] = [];
  for (let b = 0; b < blocks.length && out.length < max; b++) {
    const f = fold(blocks[b].text);
    for (const m of f.matchAll(rx)) {
      out.push({ b, s: m.index!, e: m.index! + m[0].length });
      if (out.length >= max) break;
    }
  }
  return out;
}

/** The phrases and words of a DS query, for the first search inside the document: the first quoted phrase, else the
 *  words that the document has together, else its longest word. */
export function inDocQuery(q: string, blocks: Block[]): string {
  const phrase = /"([^"]+)"/.exec(q)?.[1];
  const words = q.replace(/-?"[^"]*"/g, " ").split(/\s+/).filter((w) => w && !w.startsWith("-") && !/^(AND|OR|NOT)$/i.test(w));
  // a single short word ("AI") would match inside others ("again"): only the whole query may be short
  const tries = [phrase, words.join(" "), ...[...words].sort((a, b) => b.length - a.length).filter((w) => w.length >= 4)].filter((x): x is string => !!x && x.length >= 2);
  return tries.find((x) => findMatches(blocks, x, 1).length) ?? tries[0] ?? "";
}

export interface Range { s: number; e: number; cls: string; id?: string }
export interface Piece { t: string; cls: string[]; id?: string }
/** A paragraph's text cut at every range edge; a piece carries the classes of the ranges over it. */
export function pieces(text: string, ranges: Range[]): Piece[] {
  if (!ranges.length) return text ? [{ t: text, cls: [] }] : [];
  const cuts = new Set([0, text.length]);
  for (const r of ranges) {
    cuts.add(Math.max(0, Math.min(text.length, r.s)));
    cuts.add(Math.max(0, Math.min(text.length, r.e)));
  }
  const at = [...cuts].sort((a, b) => a - b);
  const out: Piece[] = [];
  for (let i = 0; i + 1 < at.length; i++) {
    const over = ranges.filter((r) => r.s <= at[i] && r.e >= at[i + 1] && r.e > r.s);
    out.push({ t: text.slice(at[i], at[i + 1]), cls: over.map((r) => r.cls), id: over.find((r) => r.id)?.id });
  }
  return out;
}

// ---------------------------------------------------------------- reading aloud

/** Characters a synthetic voice reads per second at 1x (Windows voices: 13–16). An estimate, shown as one. */
export const CHARS_PER_SEC = 14.5;

/** What is read of a block: tables are announced by their first cells only. */
export function speechText(b: Block): string {
  if (b.rows) return "";
  return b.text.replace(/[_.]{4,}/g, " ").trim();
}
export function speechSeconds(blocks: Block[], rate: number, from = 0, to = blocks.length): number {
  let n = 0;
  for (let i = from; i < to; i++) n += speechText(blocks[i]).length;
  return n / CHARS_PER_SEC / (rate || 1);
}
/** Pieces of at most `max` characters cut at sentence ends (engines stop in the middle of long utterances). */
export function speechChunks(text: string, max = 240): { t: string; at: number }[] {
  const out: { t: string; at: number }[] = [];
  let i = 0;
  while (i < text.length) {
    let z = Math.min(text.length, i + max);
    if (z < text.length) {
      const cut = Math.max(text.lastIndexOf(". ", z), text.lastIndexOf("; ", z), text.lastIndexOf("? ", z), text.lastIndexOf("! ", z));
      const sp = text.lastIndexOf(" ", z);
      z = cut > i + 40 ? cut + 1 : sp > i + 20 ? sp : z;
    }
    const t = text.slice(i, z);
    if (t.trim()) out.push({ t, at: i });
    i = z;
  }
  return out;
}
export function clock(sec: number): string {
  const s = Math.max(0, Math.floor(sec)), h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return `${h ? `${h}:` : ""}${String(m).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

// ---------------------------------------------------------------- outline

export interface OutlineRow { i: number; label: string; sub?: string; level: number }
/** A transcript: its turns (one row per change of speaker, under the section); another document: its headings. */
export function outline(blocks: Block[], isCall: boolean, max = 400): OutlineRow[] {
  const out: OutlineRow[] = [];
  let last = "";
  for (let i = 0; i < blocks.length && out.length < max; i++) {
    const b = blocks[i];
    if (b.h && b.text.length <= 140) out.push({ i, label: b.text, level: 0 });
    else if (isCall && b.speaker && b.speaker !== last) out.push({ i, label: b.speaker, sub: b.role, level: 1 });
    if (b.speaker) last = b.speaker;
  }
  return out;
}

// ---------------------------------------------------------------- annotations

export const KIND: Record<string, [string, string]> = { hl: ["Destaque", "Highlight"], note: ["Comentário", "Comment"], clip: ["Recorte", "Clip"] };

export function annotationsText(doc: StoredDoc, items: Annotation[], en: boolean): string {
  const where = (a: Annotation) => [a.page ? `${en ? "page" : "página"} ${a.page}` : "", a.speaker ?? ""].filter(Boolean).join(" · ");
  return [
    `${doc.title}${doc.source ? ` — ${doc.source}` : ""}${doc.date ? `, ${doc.date.slice(0, 10)}` : ""}`, doc.url, "",
    ...items.flatMap((a) => [`[${KIND[a.kind][en ? 1 : 0]}${where(a) ? ` · ${where(a)}` : ""} · ${a.at.slice(0, 16).replace("T", " ")} UTC]`, `“${a.quote}”`,
      ...(a.text ? [`→ ${a.text}`] : []), ""]),
  ].join("\n").trim();
}

export const annotationRows = (doc: StoredDoc, items: Annotation[]): (string | number)[][] =>
  items.map((a) => [a.kind, a.at, doc.title, doc.source ?? "", doc.date ?? "", a.page ?? "", a.speaker ?? "", a.quote, a.text ?? "", a.color ?? "", doc.url, a.sha]);
export const ANN_HEADER = ["kind", "at", "document", "source", "date", "page", "speaker", "quote", "comment", "color", "url", "sha256"];

/** Highlights over one another: the new one replaces what it covers. */
export function addHighlight(items: Annotation[], h: Annotation): Annotation[] {
  return [...items.filter((x) => !(x.kind === "hl" && x.sha === h.sha && x.block === h.block && x.start >= h.start && x.end <= h.end)), h];
}

/** The search inside an annotation list or a document list. */
export const textHas = (hay: string, q: string): boolean => { const rx = queryRegex(q); return !rx || rx.test(fold(hay)); };
