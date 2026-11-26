// What DS and DOCV keep about documents, on this computer (localStorage): the documents opened (History), the bookmarks
// and the annotations (highlights, comments, clips), plus the hand-off of a document from any list to DOCV. Small on
// purpose: docview.ts (boot bundle) imports it.
import { ctxToCommand } from "../command";
import { load, save } from "../state";
import type { View } from "../types";

/** A document as a list knows it. `url` is the link of the source (CVM, SEC, a central bank), copom:<ata|comunicado>:<n>
 *  or report:<id>. */
export interface DocRef {
  url: string;
  title: string;
  source?: string;
  date?: string | null;
  type?: string;
  form?: string;
  company?: string;
  tickers?: string[];
  lang?: string;
}
export interface StoredDoc extends DocRef { key: string; at: string; sha?: string }

export type AnnKind = "hl" | "note" | "clip";
export interface Annotation {
  id: string;
  kind: AnnKind;
  /** SHA-256 of the document it was made on: a filing the source changed keeps its old marks apart. */
  sha: string;
  block: string;
  start: number;
  end: number;
  quote: string;
  color?: string;
  text?: string;
  page?: number;
  speaker?: string;
  at: string;
}

const RECENT = "pbb.docv.recent", MARKS = "pbb.docv.bookmarks", ANN = "pbb.docv.ann.v2", MAX_RECENT = 50;

/** Stable, case-insensitive key of a document (the command line upper-cases what is typed). */
export function docKey(url: string): string {
  let h1 = 0xdeadbeef, h2 = 0x41c6ce57;
  for (let i = 0; i < url.length; i++) {
    const c = url.charCodeAt(i);
    h1 = Math.imul(h1 ^ c, 2654435761);
    h2 = Math.imul(h2 ^ c, 1597334677);
  }
  h1 = Math.imul(h1 ^ (h1 >>> 16), 2246822507) ^ Math.imul(h2 ^ (h2 >>> 13), 3266489909);
  h2 = Math.imul(h2 ^ (h2 >>> 16), 2246822507) ^ Math.imul(h1 ^ (h1 >>> 13), 3266489909);
  return (4294967296 * (2097151 & h2) + (h1 >>> 0)).toString(36).toUpperCase();
}

export const recentDocs = (): StoredDoc[] => load<StoredDoc[]>(RECENT, []);
export const bookmarks = (): StoredDoc[] => load<StoredDoc[]>(MARKS, []);

export function rememberDoc(d: DocRef): StoredDoc {
  const key = docKey(d.url), list = recentDocs();
  const old = list.find((x) => x.key === key);
  const rec: StoredDoc = { ...old, ...Object.fromEntries(Object.entries(d).filter(([, v]) => v !== undefined && v !== "")) as unknown as DocRef, key, at: new Date().toISOString() };
  save(RECENT, [rec, ...list.filter((x) => x.key !== key)].slice(0, MAX_RECENT));
  return rec;
}

/** Title / source / date / sha learned when the document loaded. */
export function updateDoc(key: string, patch: Partial<StoredDoc>) {
  save(RECENT, recentDocs().map((x) => (x.key === key ? { ...x, ...patch } : x)));
  const bm = bookmarks();
  if (bm.some((x) => x.key === key)) save(MARKS, bm.map((x) => (x.key === key ? { ...x, ...patch } : x)));
}

export const clearRecent = () => save(RECENT, []);

export function findDoc(keyOrUrl: string): StoredDoc | undefined {
  const k = keyOrUrl.toUpperCase();
  return [...recentDocs(), ...bookmarks()].find((x) => x.key === k || x.url.toUpperCase() === k);
}

export function toggleBookmark(d: StoredDoc): boolean {
  const list = bookmarks();
  const on = !list.some((x) => x.key === d.key);
  save(MARKS, on ? [{ ...d, at: new Date().toISOString() }, ...list] : list.filter((x) => x.key !== d.key));
  return on;
}
export const isBookmarked = (key: string) => bookmarks().some((x) => x.key === key);

type AnnStore = Record<string, { doc: StoredDoc; items: Annotation[] }>;
export const allAnnotations = (): AnnStore => load<AnnStore>(ANN, {});
export const annotationsOf = (key: string): Annotation[] => allAnnotations()[key]?.items ?? [];

export function saveAnnotations(doc: StoredDoc, items: Annotation[]) {
  const all = allAnnotations();
  if (items.length) all[doc.key] = { doc, items };
  else delete all[doc.key];
  save(ANN, all);
}

/** Documents of the annotation store and the bookmarks, for DS's Annotations filter. */
export function annotatedDocs(kind: "any" | AnnKind | "bookmark"): StoredDoc[] {
  const out = new Map<string, StoredDoc>();
  if (kind !== "bookmark") for (const x of Object.values(allAnnotations())) if (kind === "any" || x.items.some((i) => i.kind === kind)) out.set(x.doc.key, x.doc);
  if (kind === "any" || kind === "bookmark") for (const b of bookmarks()) out.set(b.key, b);
  return [...out.values()];
}

// ------------------------------------------------------------------ hand-off to DOCV

export interface PendingOpen { query?: string; block?: string; quote?: string }
const pending = new Map<string, PendingOpen>();

export function takePending(key: string): PendingOpen | undefined {
  const p = pending.get(key);
  pending.delete(key);
  return p;
}

/** Open a document in DOCV: in a tab of its own when the panel has tabs (the list stays where it is), else in place. */
export function openInDocv(v: View, d: DocRef, p: PendingOpen = {}) {
  const rec = rememberDoc(d);
  pending.set(rec.key, p);
  const ctx = { fn: "DOCV", tails: [`ID:${rec.key}`] };
  if (v.newTab && v.ctx.fn !== "DOCV") v.newTab(ctx);
  else v.run(ctxToCommand(ctx));
}
