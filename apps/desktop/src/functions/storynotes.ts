// Notes the user writes on a story (story reader, First Word). A document the viewer opens (CVM, SEC, central banks) keeps
// them in DOCV's annotation store, so DOCV and DS show them too; a press story keeps them here, by the story's link, since
// only its title and lead may be stored.
import { load, save } from "../state";
import { annotationsOf, docKey, findDoc, saveAnnotations, type Annotation, type StoredDoc } from "./docstore";
import { canView } from "./docview";
import { whenOf, type Story } from "./news-core";

export interface StoryNote { id: string; text: string; quote: string; at: string; kind: Annotation["kind"]; color?: string }
interface Kept { title: string; url: string; publisher: string; date: string; notes: StoryNote[] }

export const NOTES_KEY = "pbb.news.notes";
const all = (): Record<string, Kept> => load<Record<string, Kept>>(NOTES_KEY, {});
const keyOf = (s: Pick<Story, "key" | "url">) => docKey(s.url || s.key);
const inDocv = (s: Pick<Story, "url">) => canView(s.url);

function docOf(s: Story): StoredDoc {
  return { key: keyOf(s), url: s.url!, title: s.title, source: s.publisher, date: whenOf(s).slice(0, 10) || null, tickers: s.tickers ?? [], lang: s.lang ?? undefined, at: new Date().toISOString() };
}

export function notesOf(s: Story): StoryNote[] {
  if (inDocv(s)) return annotationsOf(keyOf(s)).map((a) => ({ id: a.id, text: a.text ?? "", quote: a.quote, at: a.at, kind: a.kind, color: a.color }));
  return all()[keyOf(s)]?.notes ?? [];
}

export function addNote(s: Story, text: string, quote = ""): void {
  const id = `n${Date.now().toString(36)}${Math.floor(Math.random() * 1296).toString(36)}`, at = new Date().toISOString();
  const q = (quote || s.title).slice(0, 600);
  if (inDocv(s)) {
    saveAnnotations(docOf(s), [...annotationsOf(keyOf(s)), { id, kind: "note", sha: findDoc(s.url!)?.sha ?? "", block: "", start: 0, end: 0, quote: q, text, at }]);
    return;
  }
  const a = all(), k = keyOf(s);
  a[k] = { title: s.title, url: s.url ?? "", publisher: s.publisher, date: whenOf(s), notes: [...(a[k]?.notes ?? []), { id, text, quote: q, at, kind: "note" }] };
  save(NOTES_KEY, a);
}

export function removeNote(s: Story, id: string): void {
  if (inDocv(s)) return saveAnnotations(docOf(s), annotationsOf(keyOf(s)).filter((x) => x.id !== id));
  const a = all(), k = keyOf(s);
  if (!a[k]) return;
  a[k].notes = a[k].notes.filter((n) => n.id !== id);
  if (!a[k].notes.length) delete a[k];
  save(NOTES_KEY, a);
}

/** Stories with notes kept here (the press ones), the newest note first. */
export const notedStories = (): { key: string; title: string; url: string; publisher: string; date: string; n: number; at: string }[] =>
  Object.entries(all()).map(([key, x]) => ({ key, title: x.title, url: x.url, publisher: x.publisher, date: x.date, n: x.notes.length, at: x.notes[x.notes.length - 1]?.at ?? "" }))
    .sort((a, b) => b.at.localeCompare(a.at));
