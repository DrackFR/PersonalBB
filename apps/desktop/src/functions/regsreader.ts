// REGS story reader (docs/regs.md §6 "Reader"): one regulatory item opened over the REGS page, in the layout of the
// terminal's regulatory story screen — the crimson bar (<list>: Regulatory | Previous | Next | Send ▾ | Actions ▾ … n of N
// and icons), the grey band (dd/mm/yyyy HH:MM:SS [REG], text size A˅ A A˄, bookmark, the amber <Find in Page> box with
// ▲ ▼ ×), the left sidebar (Search: related items, press coverage and a search of the archive; Annotations: the user's
// notes, comments and highlights), the toolbar (Actions ▾ | Comment | Highlight ▾ … Subscribe ▾ | − + zoom ▾ | ⚙) and
// the body: title, lead, metadata, the AI briefing (on click), the official abstract, the source document (with find
// and highlight marks), related items and press coverage. Also the subscribe dialog (POST /api/regs/subs).
// Data: GET /api/regs/item/<key>, GET /api/regs/doc/<key>, POST /api/ai/regs/brief, POST /api/newspages/translate.
// Notes go through storynotes (a document DOCV can open keeps them in DOCV's store); the colour of a highlight is kept
// here by note id (pbb.regs.hl). Esc closes, ←/→ or ↑/↓ move through the list, Ctrl+F finds in the page.
import { api, post, qs } from "../api";
import { bilingual, date, dateTime, t } from "../format";
import { closeMenu, menuAnchor, openMenu, type MenuItem } from "../menus";
import { needsKeyCard } from "../needskey";
import { chevron } from "../screen";
import { load, save, settings } from "../state";
import type { View } from "../types";
import { el, fill, toast } from "../ui";
import { docDialog, field, input } from "./docdialog";
import { canView } from "./docview";
import { docKey, isBookmarked, openInDocv, toggleBookmark } from "./docstore";
import { pieces } from "./docv-core";
import { clock, dayIn, type Story } from "./news-core";
import { copyText, errText, isAbort, shareItems } from "./newskit";
import { dayOf, itemStamp } from "./regs-core";
import type { BriefAnswer, Pair, PressRow, RegItem, RegItemFull, RegsDetail, RegsDoc, RegsList, RegsMeta, Sub, SubQuery } from "./regs-types";
import {
  autoName, basisText, briefText, citation, clampZoom, cleanQuery, cleanQuote, deadlineText, daysBetween, effectiveText, markRanges, navBack, navMove,
  navOpen, navStart, parseCodes, policyReason, queryEmpty, referenceText, SIZES, stamp, subSeeds, titleWords, zoomStep, ZOOMS,
  type Lang, type Nav, type QuoteMark, type TextSize,
} from "./regsreader-core";
import { addNote, notesOf, removeNote, type StoryNote } from "./storynotes";
import "./regsreader.css";

type Item = RegItem & Partial<Pick<RegItemFull, "abstract" | "extra">>;
type Ctx = { meta: RegsMeta; title?: string; onClose?: () => void };

const lang = (): Lang => (settings.lang === "en" ? "en" : "pt");
const L2 = (p: Pair | undefined | null, fb = ""): string => (p ? t(p[0], p[1]) : fb);
const prevent = (e: Event) => e.preventDefault(); // toolbar buttons keep the text selection
const today = () => dayIn(new Date(), settings.tz);

// ------------------------------------------------------------------ preferences and stores

interface Prefs { size: TextSize; zoom: number; order: "brief" | "doc"; side: boolean; tab: "search" | "notes"; color: string }
const PREFS_KEY = "pbb.regs.reader";
const readPrefs = (): Prefs => {
  const p = { size: "m", zoom: 100, order: "brief", side: true, tab: "search", color: "y", ...load<Partial<Prefs>>(PREFS_KEY, {}) } as Prefs;
  return { ...p, size: p.size in SIZES ? p.size : "m", zoom: clampZoom(p.zoom), color: COLOR_IDS.includes(p.color) ? p.color : "y" };
};

/** Highlight colours (the ids DOCV uses) and their swatches. */
const COLORS: [id: string, pt: string, en: string, swatch: string][] = [
  ["y", "Amarelo", "Yellow", "var(--bb-yellow)"], ["g", "Verde", "Green", "var(--up)"], ["b", "Azul", "Blue", "var(--bb-blue-hi)"], ["o", "Laranja", "Orange", "var(--bb-amber)"]];
const COLOR_IDS = COLORS.map((c) => c[0]);
/** The colour of each highlight, by note id (storynotes keeps the quote, not the colour). */
/** What storynotes does not keep of a note made here, by note id: a highlight's colour (c) and where the passage was
 *  selected (at: the start of its text block, o: the offset there), so the mark lands where it was made. */
type NoteMark = { c?: string; at?: string; o?: number };
const MARKS_KEY = "pbb.regs.marks";
const markMap = (): Record<string, NoteMark> => load<Record<string, NoteMark>>(MARKS_KEY, {});
/** A passage selected in the body. */
type Sel = { q: string; at?: string; o?: number };
/** The text of the note that bookmarks an item DOCV cannot open. */
const BOOKMARK = "★";

/** Answers of this session, by item key (a few hundred at most; the worker caches too). */
const details = new Map<string, { d: RegsDetail; at: number }>();
const docs = new Map<string, RegsDoc>();
const briefs = new Map<string, BriefAnswer>();
const translated = new Map<string, { title: string; lead: string; cost: number; cached: boolean }>();
function remember<V>(m: Map<string, V>, k: string, v: V, max = 200) {
  m.delete(k);
  m.set(k, v);
  if (m.size > max) m.delete(m.keys().next().value as string);
}
const DETAIL_TTL = 10 * 60_000;
const detail = (key: string): RegsDetail | undefined => {
  const x = details.get(key);
  return x && Date.now() - x.at < DETAIL_TTL ? x.d : undefined;
};
/** Paragraphs of a long document drawn at first ("Show the rest" draws all). */
const DOC_MAX = 600;

/** A regulatory item in the story shape storynotes and the Send menu read. */
const story = (it: RegItem): Story => ({
  key: it.key, source: "regs", publisher: it.publisher || it.regulator, code: it.regulator, group: "official", kind: it.type,
  title: it.title, url: it.url || null, summary: it.summary, published_at: it.published_at ?? it.first_seen, collected_at: it.first_seen,
  topics: it.areas ?? [], cats: [], tickers: [], others: [], outlets: 1, regions: [it.region], lang: it.lang,
});

/** The address DOCV can open for an item: the official document, else the publication's page; null when neither. */
const viewUrl = (it: RegItem): string | null => (it.doc_url && canView(it.doc_url) ? it.doc_url : canView(it.url) ? it.url : null);
/** The document DOCV opens: the worker's answer once read (the govinfo HTML of a Federal Register notice; none for a
 *  source whose page is a web app, such as a BCB act, whose text the reader shows itself), else viewUrl. */
const docvUrl = (it: RegItem, d: RegsDoc | undefined): string | null => (d ? (d.viewable && d.url ? d.url : null) : viewUrl(it));
const openSite = (url: string | null | undefined) => {
  if (url) window.open(url, "_blank", "noopener");
  else toast(t("Este item não tem link", "This item has no link"));
};
const consentBtn = () => el("button", { type: "button", class: "regsr-sb", onclick: () => void import("./ai").then((m) => m.openConsent()) }, t("Ver e concordar", "Review and agree"));
const keyError = (msg: string) => /chave|_key|api key/i.test(msg);
const isConsent = (e: unknown) => {
  const x = e as { status?: number; body?: { code?: string } };
  return x?.body?.code === "consent_required" || x?.status === 403;
};

/** Extra fields of a source worth a chip (the rest stays in the API answer). */
const EXTRA: Record<string, Pair> = {
  action: ["Ação", "Action"], status: ["Situação", "Status"], phase: ["Fase", "Phase"], docket_ids: ["Processo", "Docket"], rin: ["RIN", "RIN"],
  cfr: ["CFR", "CFR"], agencies: ["Órgãos", "Agencies"], via: ["Via", "Via"],
};
function extraValue(x: unknown): string {
  if (typeof x === "string" || typeof x === "number") return String(x).slice(0, 120);
  if (Array.isArray(x)) return x.filter((y) => typeof y === "string" || typeof y === "number").slice(0, 6).join(", ");
  return "";
}

/** The reader open over each panel body (one at a time: opening another item replaces it). */
const openIn = new WeakMap<HTMLElement, () => void>();

/** Hover text of a time: a bare publication day stays that day (dateTime would read it as midnight UTC, the evening
 *  before west of Greenwich); anything else is the date and time in the display zone. */
export const whenTitle = (iso: string | null | undefined): string => (iso && /^\d{4}-\d{2}-\d{2}$/.test(iso) ? date(iso) : dateTime(iso));

// ------------------------------------------------------------------ the reader

/** Open item `index` of `items` (the list as shown) in the reader over the panel's page. Esc or ◂ closes it (◂ first
 *  walks back through the related items opened), ←/→ or ↑/↓ move through the list, Ctrl+F finds in the page. */
export function openRegsReader(v: View, items: RegItem[], index: number, ctx: Ctx): void {
  openIn.get(v.body)?.();
  if (v.signal.aborted || !items[index]) return;
  const rows = items.slice();
  const meta = ctx.meta;
  const P = readPrefs();
  const setP = (p: Partial<Prefs>) => { Object.assign(P, p); save(PREFS_KEY, P); };
  let nav: Nav<RegItem> = navStart(index);
  let closed = false;
  let showTr = false;           // the AI translation of title and lead (asked with a click, kept while the reader is open)
  let findQ = "", findCur = 0, findHits = 0;
  let lastSel: Sel | null = null; // the passage selected last in the body (a toolbar click may collapse the selection)
  let docAll = false;           // every paragraph of a long document
  let found: RegItem[] | null = null, foundQ = "", foundErr = "", foundBusy = false, searchSeq = 0;
  let texts: string[] = [], nodes: HTMLElement[] = []; // the body's text blocks (find and highlight marks)
  let docTimer = 0;
  const trState = new Map<string, { pending?: boolean; error?: string; consent?: boolean }>();
  const briefState = new Map<string, { pending?: boolean; error?: unknown }>();
  const docState = new Map<string, { pending?: boolean; error?: unknown }>();
  const detState = new Map<string, { pending?: boolean; error?: string }>();

  const item = (): Item => {
    const it = nav.extra ?? rows[nav.i];
    return detail(it.key)?.item ?? it;
  };
  const briefKey = (it: RegItem) => `${it.key}|${lang()}`;

  // ---------------------------------------------------------------- the fixed elements
  const bar = el("div", { class: "regsr-top" });
  const stampEl = el("span", { class: "regsr-stamp" });
  const SIZE_IDS: TextSize[] = ["s", "m", "l"];
  const sizeBtns = SIZE_IDS.map((sz) => el("button", {
    type: "button", class: "regsr-fs", onmousedown: prevent,
    title: sz === "s" ? t("Texto menor", "Smaller text") : sz === "m" ? t("Texto normal", "Normal text") : t("Texto maior", "Larger text"),
    onclick: () => { setP({ size: sz }); applyZoom(); paintBand(); },
  }, sz === "s" ? "A˅" : sz === "m" ? "A" : "A˄"));
  const bmBtn = el("button", { type: "button", class: "regsr-bm", onmousedown: prevent, onclick: () => toggleMark() });
  const findIn = el("input", { class: "regsr-find-in", placeholder: t("<Buscar na página>", "<Find in Page>"), spellcheck: "false", "aria-label": t("Buscar na página", "Find in page") }) as HTMLInputElement;
  const findCnt = el("span", { class: "regsr-find-n", "aria-live": "polite" });
  const fbtn = (label: string, title: string, run: () => void) => el("button", { type: "button", class: "regsr-fb", title, "aria-label": title, onmousedown: prevent, onclick: run }, label);
  const findBox = el("div", { class: "regsr-find", role: "search" }, findIn, findCnt,
    fbtn("▲", t("Anterior (Shift+Enter)", "Previous (Shift+Enter)"), () => step(-1)),
    fbtn("▼", t("Próximo (Enter)", "Next (Enter)"), () => step(1)),
    fbtn("×", t("Limpar a busca (Esc)", "Clear the search (Esc)"), () => clearFind(true)));
  const band = el("div", { class: "regsr-band" }, stampEl, el("span", { class: "regsr-gap" }), el("span", { class: "regsr-sizes" }, ...sizeBtns), bmBtn, findBox);
  const side = el("aside", { class: "regsr-side", "aria-label": t("Barra lateral", "Sidebar") });
  const tools = el("div", { class: "regsr-tools", role: "toolbar" });
  const art = el("article", { class: "regsr-art" });
  const doc = el("div", { class: "regsr-doc", tabindex: "-1" }, art);
  /** Scroll `m` into view inside `box` only: scrollIntoView would also scroll the panel body, which the reader
   *  covers (pinned at open), and shift the whole reader up. */
  const reveal = (box: HTMLElement, m: Element | null | undefined, center = true) => {
    if (!m) return;
    const r = m.getBoundingClientRect(), b = box.getBoundingClientRect();
    if (center) box.scrollTop += r.top - b.top - (box.clientHeight - r.height) / 2;
    else if (r.top < b.top) box.scrollTop -= b.top - r.top;
    else if (r.bottom > b.bottom) box.scrollTop += r.bottom - b.bottom;
  };
  const main = el("div", { class: "regsr-main" }, side, el("div", { class: "regsr-col" }, tools, doc));
  const root = el("div", { class: "regsr", role: "dialog", "aria-label": t("Item regulatório", "Regulatory item") }, bar, band, main);
  // the sidebar's inputs live across redraws (a draft is never lost to a refresh)
  const sq = el("input", { class: "regsr-sq", placeholder: t("Buscar no arquivo regulatório", "Search the regulatory archive"), spellcheck: "false" }) as HTMLInputElement;
  const nta = el("textarea", { class: "regsr-nta", rows: "3", placeholder: t("Nova nota sobre este item", "New note on this item") }) as HTMLTextAreaElement;

  for (const x of [sq, nta] as HTMLElement[]) x.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); doc.focus({ preventScroll: true }); return; } // a second Esc closes
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "f") return;
    if (x === sq && e.key === "Enter") { e.preventDefault(); void search(sq.value); }
    e.stopPropagation();
  });
  findIn.addEventListener("input", () => { findQ = findIn.value; findCur = 0; paintMarks(true); });
  findIn.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (!findIn.value) return; // the reader's Esc: close
      e.preventDefault();
      e.stopPropagation();
      clearFind(true);
      return;
    }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "f") { e.preventDefault(); e.stopPropagation(); findIn.select(); return; }
    if (e.key === "Enter" || e.key === "F3") { e.preventDefault(); step(e.shiftKey ? -1 : 1); }
    e.stopPropagation();
  });
  art.addEventListener("mouseup", () => { lastSel = readSel(); });
  art.addEventListener("keyup", (e) => { if (e.shiftKey) lastSel = readSel(); });
  art.addEventListener("click", (e) => {
    const m = (e.target as Element).closest?.("mark[data-id]") as HTMLElement | null;
    if (!m || readSel()) return;
    setP({ side: true, tab: "notes" });
    paintSide();
    paintTools();
    if (!side.offsetParent) main.classList.add("peek");  // a narrow panel: the sidebar opens over the text
    reveal(side, side.querySelector<HTMLElement>(`[data-note="${CSS.escape(m.dataset.id ?? "")}"]`), false);
  });

  /** Redraw keeping the focus and caret of a field of the reader (a redraw moves the persistent inputs). */
  function keep(fn: () => void) {
    const a = document.activeElement as HTMLElement | null;
    const inside = !!a && root.contains(a);
    const fld = inside && (a instanceof HTMLInputElement || a instanceof HTMLTextAreaElement) ? a : null;
    const s0 = fld?.selectionStart ?? null, s1 = fld?.selectionEnd ?? null;
    fn();
    if (fld?.isConnected) {
      if (document.activeElement !== fld) {
        fld.focus({ preventScroll: true });
        if (s0 != null) fld.setSelectionRange(s0, s1 ?? s0);
      }
    } else if (inside && !root.contains(document.activeElement)) doc.focus({ preventScroll: true });
  }

  // ---------------------------------------------------------------- navigation
  function show(top: boolean) {
    closeOwnMenu();
    lastSel = null;
    docAll = false;
    findCur = 0;
    const it = item();
    void loadDetail(it);
    if (showTr) void translate(it);
    render(top);
  }
  const go = (d: number) => {
    const n = navMove(nav, d, rows.length);
    if (!n) return;
    nav = n;
    show(true);
  };
  const openRelated = (r: RegItem) => {
    nav = navOpen(nav, r);
    show(true);
  };
  const back = () => {
    const b = navBack(nav);
    if (!b) return close();
    nav = b;
    show(true);
  };
  function closeOwnMenu() {
    const a = menuAnchor();
    if (a && root.contains(a)) closeMenu();
  }

  // ---------------------------------------------------------------- loading
  async function loadDetail(it: RegItem) {
    if (detail(it.key) || detState.get(it.key)?.pending) return;
    detState.set(it.key, { pending: true });
    try {
      const d = await api<RegsDetail>(`/api/regs/item/${encodeURIComponent(it.key)}?today=${today()}`, { signal: v.signal });
      remember(details, it.key, { d, at: Date.now() });
      detState.delete(it.key);
    } catch (e) {
      if (isAbort(e)) { detState.delete(it.key); return; }
      detState.set(it.key, { error: errText(e) });
    }
    if (!closed && (nav.extra ?? rows[nav.i]).key === it.key) render(false);
  }
  function maybeLoadDoc(it: Item) {
    if (it.text !== "show" || docs.has(it.key) || docState.has(it.key)) return;
    clearTimeout(docTimer);
    // a short wait: paging quickly through the list does not fetch every official text
    docTimer = window.setTimeout(() => void loadDoc(it), 350);
  }
  async function loadDoc(it: RegItem) {
    if (closed || item().key !== it.key || docState.get(it.key)?.pending) return;
    docState.set(it.key, { pending: true });
    if (!closed) paintBody(false);
    try {
      const d = await api<RegsDoc>(`/api/regs/doc/${encodeURIComponent(it.key)}`, { signal: v.signal, timeoutMs: 90_000 });
      remember(docs, it.key, d, 30);
      docState.delete(it.key);
    } catch (e) {
      if (isAbort(e)) { docState.delete(it.key); return; }
      docState.set(it.key, { error: e });
    }
    if (!closed && item().key === it.key) paintBody(false);
  }
  async function brief(it: RegItem, refresh: boolean) {
    const k = briefKey(it);
    if (briefState.get(k)?.pending) return;
    briefState.set(k, { pending: true });
    if (item().key === it.key) paintBody(false);
    try {
      const r = await post<BriefAnswer>("/api/ai/regs/brief", { key: it.key, lang: lang(), refresh }, {}, { signal: v.signal, timeoutMs: 180_000 });
      remember(briefs, k, r);
      briefState.delete(k);
    } catch (e) {
      if (isAbort(e)) { briefState.delete(k); return; }
      briefState.set(k, { error: e });
    }
    if (!closed && item().key === it.key) paintBody(false);
  }
  const trKey = (it: RegItem) => `${lang()}|${it.key}`;
  async function translate(it: RegItem) {
    const k = trKey(it);
    if (translated.has(k) || trState.get(k)?.pending) return;
    trState.set(k, { pending: true });
    if (!closed) paintBody(false);
    try {
      const r = await post<any>("/api/newspages/translate", { title: it.title, summary: it.summary ?? "", lang: lang() }, {}, { signal: v.signal, timeoutMs: 90_000 });
      remember(translated, k, { title: String(r.title ?? ""), lead: String(r.lead ?? ""), cost: Number(r.cost ?? 0), cached: !!r.cached });
      trState.delete(k);
    } catch (e) {
      if (isAbort(e)) { trState.delete(k); return; }
      trState.set(k, { error: String((e as Error)?.message ?? e), consent: isConsent(e) });
    }
    if (!closed && item().key === it.key) paintBody(false);
  }
  const toggleTr = () => {
    showTr = !showTr;
    if (showTr) void translate(item());
    paintBody(false);
  };
  async function search(q: string) {
    q = q.trim();
    const my = ++searchSeq;
    if (!q) { found = null; foundErr = ""; foundBusy = false; paintSide(); return; }
    foundQ = q;
    foundBusy = true;
    foundErr = "";
    setP({ side: true, tab: "search" });
    paintSide();
    paintTools();
    try {
      const r = await api<RegsList>(`/api/regs/items?${qs({ q, limit: 20, today: today() })}`, { signal: v.signal });
      if (my !== searchSeq) return;
      found = r.items ?? [];
    } catch (e) {
      if (isAbort(e) || my !== searchSeq) return;
      found = null;
      foundErr = errText(e);
    }
    foundBusy = false;
    if (!closed) paintSide();
  }

  // ---------------------------------------------------------------- selection, notes, highlights, bookmark
  /** The passage selected in the body, with the text block it starts in (its start and the offset there). */
  function readSel(): Sel | null {
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || !sel.rangeCount || !art.contains(sel.anchorNode) || !art.contains(sel.focusNode)) return null;
    const q = cleanQuote(sel.toString());
    if (!q) return null;
    const rg = sel.getRangeAt(0), sc = rg.startContainer;
    const host = (sc instanceof Element ? sc : sc.parentElement)?.closest(".regsr-t") as HTMLElement | null;
    const i = host ? nodes.indexOf(host) : -1;
    if (!host || i < 0) return { q };
    const pre = document.createRange();
    pre.setStart(host, 0);
    pre.setEnd(sc, rg.startOffset);
    return { q, at: texts[i].slice(0, 48), o: pre.toString().length };
  }
  const takeSel = (): Sel | null => readSel() ?? lastSel;
  const clearSel = () => { window.getSelection()?.removeAllRanges(); lastSel = null; };
  const afterNotes = () => { keep(() => { paintSide(); paintBand(); }); paintMarks(false); };
  /** Add a note (on the selected passage when there is one) and keep its colour and anchor here. */
  function addMarked(it: Item, text: string, sel: Sel | null, c?: string) {
    const s = story(it);
    addNote(s, text, sel?.q ?? "");
    if (!c && !sel?.at) return;
    const ns = notesOf(s), last = ns[ns.length - 1];
    if (!last || last.quote !== (sel?.q || s.title).slice(0, 600)) return;
    const mm = markMap();
    mm[last.id] = { ...(c ? { c } : {}), ...(sel?.at ? { at: sel.at, o: sel.o } : {}) };
    save(MARKS_KEY, mm);
  }

  function comment() {
    const sel = takeSel();
    if (!sel) {
      setP({ side: true, tab: "notes" });
      paintSide();
      paintTools();
      nta.focus();
      return;
    }
    const it = item();
    const ta = el("textarea", { class: "field dd-in regsr-dta", rows: "4", placeholder: t("Seu comentário sobre o trecho", "Your comment on the passage") }) as HTMLTextAreaElement;
    docDialog(v, t("Comentar o trecho", "Comment on the passage"), [el("blockquote", { class: "regsr-dq" }, sel.q), ta], [{
      label: t("Salvar", "Save"), primary: true, run: () => {
        const x = ta.value.trim();
        if (!x) throw new Error(t("Escreva o comentário", "Write the comment"));
        addMarked(it, x.slice(0, 2000), sel);
        clearSel();
        if (!closed) afterNotes();
      },
    }]);
  }
  function highlight(color = P.color) {
    const sel = takeSel();
    if (!sel) { toast(t("Selecione um trecho do texto para destacar", "Select a passage of the text to highlight")); return; }
    const it = item(), s = story(it), mm = markMap(), q = sel.q.slice(0, 600);
    const same = notesOf(s).find((n) => !n.text && n.quote === q && mm[n.id]?.c && mm[n.id].at === sel.at && mm[n.id].o === sel.o);
    if (same && mm[same.id].c === color) { // the same passage in the same colour: the highlight comes off
      removeNote(s, same.id);
      delete mm[same.id];
      save(MARKS_KEY, mm);
    } else if (same) {
      mm[same.id] = { ...mm[same.id], c: color };
      save(MARKS_KEY, mm);
    } else addMarked(it, "", sel, color);
    clearSel();
    afterNotes();
  }
  function dropNote(it: Item, n: StoryNote) {
    removeNote(story(it), n.id);
    const mm = markMap();
    if (mm[n.id]) { delete mm[n.id]; save(MARKS_KEY, mm); }
    afterNotes();
  }
  function addFromBox() {
    const x = nta.value.trim();
    if (!x) { nta.focus(); return; }
    addMarked(item(), x.slice(0, 2000), takeSel());
    nta.value = "";
    afterNotes();
  }
  const isMarked = (it: Item) => (canView(it.url) ? isBookmarked(docKey(it.url)) : notesOf(story(it)).some((n) => n.text === BOOKMARK));
  function toggleMark() {
    const it = item();
    if (canView(it.url)) {
      const on = toggleBookmark({ key: docKey(it.url), url: it.url, title: it.title, source: it.publisher || it.regulator, date: dayOf(it.published_at ?? it.first_seen, settings.tz),
        type: L2(meta.types?.[it.type], it.type), lang: it.lang ?? undefined, at: new Date().toISOString() });
      toast(on ? t("Marcado (DOCV)", "Bookmarked (DOCV)") : t("Marcador removido", "Bookmark removed"));
    } else {
      const s = story(it), mk = notesOf(s).find((n) => n.text === BOOKMARK);
      if (mk) removeNote(s, mk.id);
      else addNote(s, BOOKMARK);
      toast(mk ? t("Marcador removido", "Bookmark removed") : t("Marcado (Anotações)", "Bookmarked (Annotations)"));
    }
    afterNotes();
  }
  function quoteMarks(it: Item): { marks: QuoteMark[]; tips: Map<string, string> } {
    const mm = markMap(), tips = new Map<string, string>(), marks: QuoteMark[] = [];
    for (const n of notesOf(story(it))) {
      if (!n.quote || n.text === BOOKMARK) continue;
      const x = mm[n.id], c = x?.c ?? (n.kind === "hl" ? n.color ?? "y" : "");
      if (c) marks.push({ id: n.id, quote: n.quote, cls: `regsr-hl ${COLOR_IDS.includes(c) ? c : "y"}`, at: x?.at, o: x?.o });
      else if (n.quote !== it.title) marks.push({ id: n.id, quote: n.quote, cls: "regsr-cm", at: x?.at, o: x?.o });
      if (n.text) tips.set(n.id, n.text);
    }
    return { marks, tips };
  }

  // ---------------------------------------------------------------- find in page
  /** Mark the find hits and the saved quotes in the body's text blocks; `scroll` brings the current hit into view. */
  function paintMarks(scroll: boolean) {
    const { marks, tips } = quoteMarks(item());
    const m = markRanges(texts, findQ, findCur, marks);
    findHits = m.hits;
    findCur = Math.max(0, m.cur);
    nodes.forEach((node, i) => {
      const r = m.ranges[i];
      if (!r.length) {
        if (node.childElementCount) node.textContent = texts[i];
        return;
      }
      node.replaceChildren(...pieces(texts[i], r).map((p) => (p.cls.length
        ? el("mark", { class: p.cls.join(" "), "data-id": p.id, title: p.id ? tips.get(p.id) : undefined }, p.t) : p.t)));
    });
    findCnt.textContent = findQ.trim() ? (findHits ? `${findCur + 1}/${findHits}` : "0/0") : "";
    findBox.classList.toggle("miss", !!findQ.trim() && !findHits);
    if (scroll) reveal(doc, art.querySelector("mark.regsr-hit.cur"));
  }
  const step = (d: number) => {
    if (!findHits) { findIn.focus(); return; }
    findCur += d;
    paintMarks(true);
  };
  function clearFind(focusDoc: boolean) {
    findIn.value = "";
    findQ = "";
    findCur = 0;
    paintMarks(false);
    if (focusDoc) doc.focus({ preventScroll: true });
  }
  const focusFind = () => { findIn.focus(); findIn.select(); };
  /** A text block of the body: find and highlight marks are painted into it. */
  const txt = (s: string): HTMLElement => {
    const n = el("span", { class: "regsr-t" });
    n.textContent = s;
    texts.push(s);
    nodes.push(n);
    return n;
  };

  // ---------------------------------------------------------------- zoom
  function applyZoom() {
    root.style.setProperty("--regsr-zoom", String(P.zoom / 100));
    root.style.setProperty("--regsr-size", String(SIZES[P.size]));
  }
  const setZoom = (z: number) => { setP({ zoom: clampZoom(z) }); applyZoom(); paintTools(); };

  // ---------------------------------------------------------------- menus
  const sendItems = (): MenuItem[] => {
    const it = item();
    return [...shareItems(v, story(it), () => { if (!closed) afterNotes(); }),
      { label: t("Copiar referência", "Copy reference"), sep: true, run: () => void copyText(referenceText(it), t("Referência copiada", "Reference copied")) },
      { label: t("Copiar citação", "Copy citation"), run: () => void copyText(citation(it, lang(), settings.tz), t("Citação copiada", "Citation copied")) }];
  };
  const actionItems = (): MenuItem[] => {
    const it = item(), a = briefs.get(briefKey(it));
    return [
      { label: t("Abrir no site", "Open on site"), disabled: !it.url, run: () => openSite(it.url) },
      ...(it.doc_url && it.doc_url !== it.url ? [{ label: t("Abrir o documento oficial", "Open the official document"), run: () => openSite(it.doc_url) }] : []),
      { label: t("Abrir o documento no DOCV", "Open the document in DOCV"), disabled: !docvUrl(it, docs.get(it.key)), run: () => openDocv(it) },
      { label: t("Traduzir título e lead (IA)", "Translate title and lead (AI)"), checked: showTr, sep: true, run: toggleTr },
      { label: a?.brief ? t("Refazer o briefing (IA)", "Regenerate the briefing (AI)") : t("Gerar o briefing (IA)", "Generate the briefing (AI)"), run: () => void brief(it, !!a?.brief) },
      { label: t("Copiar o briefing", "Copy the briefing"), disabled: !a?.brief, run: () => void copyText(briefText(a!.brief!, lang(), it.title), t("Briefing copiado", "Briefing copied")) },
      { label: t("Copiar citação", "Copy citation"), sep: true, run: () => void copyText(citation(it, lang(), settings.tz), t("Citação copiada", "Citation copied")) },
      { label: t("Buscar relacionados no arquivo", "Search related items in the archive"), run: () => { sq.value = titleWords(it.title, 3).join(" "); void search(sq.value); } },
      { label: t("Assinar…", "Subscribe…"), run: () => subscribeDialog(v, { name: it.regulator, query: { reg: [it.regulator] } }, meta) },
      { label: t("Voltar à lista (Esc)", "Back to the list (Esc)"), sep: true, run: () => close() },
    ];
  };
  /** The toolbar's Actions: what to do with the selected passage and the text. */
  const textItems = (): MenuItem[] => {
    const it = item(), q = takeSel()?.q ?? "", d = docs.get(it.key);
    return [
      { label: t("Copiar o trecho selecionado", "Copy the selected passage"), disabled: !q, run: () => void copyText(q, t("Copiado", "Copied")) },
      { label: t("Buscar o trecho na página", "Find the passage in the page"), disabled: !q, run: () => { findIn.value = q.split("\n")[0].slice(0, 120); findQ = findIn.value; findCur = 0; paintMarks(true); } },
      { label: t("Buscar o trecho no arquivo", "Search the archive for the passage"), disabled: !q, run: () => { sq.value = q.split("\n")[0].slice(0, 120); void search(sq.value); } },
      { label: t("Comentar…", "Comment…"), sep: true, run: comment },
      { label: t("Destacar", "Highlight"), disabled: !q, run: () => highlight() },
      { label: t("Copiar título, lead e link", "Copy title, lead and link"), sep: true, run: () => void copyText([it.title, it.summary ?? "", it.url].filter(Boolean).join("\n"), t("Copiado", "Copied")) },
      { label: t("Copiar o texto do documento", "Copy the document text"), disabled: !d?.show || !d.blocks?.length,
        run: () => void copyText((d?.blocks ?? []).map((b) => b.text).join("\n\n"), t("Texto copiado", "Text copied")) },
    ];
  };
  const colorItems = (): MenuItem[] => COLORS.map(([id, pt, en, sw]) => ({
    label: t(pt, en), checked: P.color === id, swatch: sw,
    run: () => { setP({ color: id }); paintTools(); if (takeSel()) highlight(id); },
  }));
  const subItems = (): MenuItem[] => {
    const it = item();
    return [
      ...subSeeds(it, lang(), (a) => meta.areas?.[a]).map((sd) => ({ label: sd.label, run: () => subscribeDialog(v, { name: sd.name, query: sd.query }, meta) })),
      { label: t("Personalizada…", "Custom…"), sep: true, run: () => subscribeDialog(v, { name: "", query: { reg: [it.regulator] } }, meta) },
      { label: t("Minhas assinaturas (REGS MY)", "My subscriptions (REGS MY)"), run: () => v.run("REGS MY") },
    ];
  };
  const gearItems = (): MenuItem[] => [
    { label: t("Briefing antes do documento", "Briefing before the document"), checked: P.order === "brief", run: () => { setP({ order: "brief" }); paintBody(false); } },
    { label: t("Documento antes do briefing", "Document before the briefing"), checked: P.order === "doc", run: () => { setP({ order: "doc" }); paintBody(false); } },
    { label: t("Barra lateral", "Sidebar"), checked: P.side, sep: true, run: () => toggleSide() },
    { label: t("Zoom 100%", "Zoom 100%"), checked: P.zoom === 100, run: () => setZoom(100) },
  ];
  function toggleSide() {
    main.classList.remove("peek");
    setP({ side: !P.side });
    keep(() => { paintSide(); paintTools(); });
  }
  function openDocv(it: Item) {
    const url = docvUrl(it, docs.get(it.key)) ?? it.doc_url ?? it.url;
    openInDocv(v, { url, title: it.title, source: it.publisher || it.regulator, date: dayOf(it.published_at ?? it.first_seen, settings.tz),
      type: L2(meta.types?.[it.type], it.type), lang: it.lang ?? undefined }, findQ.trim() ? { query: findQ.trim() } : {});
  }

  // ---------------------------------------------------------------- painting
  function render(top: boolean) {
    applyZoom();
    paintBar();
    paintBand();
    keep(() => { paintSide(); paintTools(); });
    paintBody(top);
  }

  function paintBar() {
    const n = rows.length;
    const act = (label: string, title: string, run: (a: HTMLElement) => void, o: { disabled?: boolean; arrow?: boolean } = {}) =>
      el("button", { type: "button", class: "fa-act", title, disabled: o.disabled, onmousedown: prevent, onclick: (e: Event) => run(e.currentTarget as HTMLElement) },
        label, o.arrow ? chevron() : null);
    const ico = (label: string, title: string, run: () => void) =>
      el("button", { type: "button", class: "regsr-ico", title, "aria-label": title, onmousedown: prevent, onclick: run }, label);
    // "<list>: <document type>", as the reference's "Top News: Research" names the story's category
    const kind = L2(meta.types?.[item().type], item().type);
    const listTitle = ctx.title ? `${ctx.title}: ${kind}` : kind;
    fill(bar, el("div", { class: "fa-head" }, el("div", { class: "fa-bar regsr-bar", role: "toolbar" },
      act("◂", nav.back.length ? t("Voltar ao item anterior", "Back to the previous item") : t("Voltar à lista (Esc)", "Back to the list (Esc)"), back),
      el("span", { class: "regsr-bt", title: listTitle }, listTitle),
      act(t("Anterior", "Previous"), t("Item anterior (← ↑)", "Previous item (← ↑)"), () => go(-1), { disabled: nav.i <= 0 }),
      act(t("Próximo", "Next"), t("Próximo item (→ ↓)", "Next item (→ ↓)"), () => go(1), { disabled: nav.i >= n - 1 }),
      act(t("Enviar", "Send"), t("Copiar, e-mail, nota, alerta, referência, citação", "Copy, e-mail, note, alert, reference, citation"),
        (b) => openMenu(b, sendItems(), { plain: true, cls: "fa-menu" }), { arrow: true }),
      act(t("Ações", "Actions"), t("Ações do item", "Item actions"), (b) => openMenu(b, actionItems(), { plain: true, cls: "fa-menu" }), { arrow: true }),
      el("span", { class: "fa-title regsr-pos" },
        nav.extra ? el("span", { class: "regsr-rel-tag" }, t("relacionado", "related")) : null,
        t(`${nav.i + 1} de ${n}`, `${nav.i + 1} of ${n}`),
        ico("⎘", t("Abrir no site", "Open on site"), () => openSite(item().url)),
        ico("✕", t("Fechar (Esc)", "Close (Esc)"), () => close())))));
  }

  function paintBand() {
    const it = item();
    const when = itemStamp(it, settings.tz);  // an undated item: only the day it was first seen
    const jur = meta.jurisdictions?.[it.jurisdiction];
    const pub = [it.publisher || meta.regulators?.[it.regulator]?.name || "", jur ? L2(jur.label, it.jurisdiction) : it.jurisdiction].filter(Boolean).join(" · ");
    fill(stampEl,
      el("span", { class: "regsr-when", title: whenTitle(when) }, stamp(when, settings.tz) || "—"), " ",
      el("b", { class: "regsr-reg" }, `[${it.regulator}]`), " ",
      el("span", { class: "regsr-pub", title: pub }, pub));
    sizeBtns.forEach((b, k) => b.classList.toggle("on", SIZE_IDS[k] === P.size));
    const on = isMarked(it);
    bmBtn.textContent = on ? "★" : "☆";
    bmBtn.classList.toggle("on", on);
    bmBtn.setAttribute("aria-pressed", String(on));
    bmBtn.title = on ? t("Remover o marcador", "Remove the bookmark")
      : canView(it.url) ? t("Marcar (marcadores do DOCV)", "Bookmark (DOCV bookmarks)") : t("Marcar (fica nas Anotações)", "Bookmark (kept in Annotations)");
  }

  const sh = (label: string, n?: number | null) => el("div", { class: "regsr-sh" }, label, n != null ? el("span", { class: "regsr-cnt" }, ` ${n}`) : null);
  const none = (text: string) => el("div", { class: "regsr-si regsr-none" }, text);

  /** A related or found item: time, regulator code, title (opens it in this reader; ◂ comes back). */
  const relLine = (r: RegItem, compact: boolean) => {
    const when = itemStamp(r, settings.tz);  // an undated item: only the day it was first seen
    const open = () => openRelated(r);
    return el("div", { class: compact ? "regsr-rl compact" : "regsr-rl", role: "button", tabindex: "0", title: r.title, onclick: open,
      onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); e.stopPropagation(); open(); } } },
      el("span", { class: "regsr-rtm", title: whenTitle(when) }, clock(when, settings.tz)),
      el("span", { class: "regsr-code" }, r.regulator),
      el("span", { class: "regsr-rtt" }, r.title),
      compact ? null : el("span", { class: "regsr-rty" }, [L2(meta.types?.[r.type], r.type), r.stage ? L2(meta.stages?.[r.stage], r.stage) : ""].filter(Boolean).join(" · ")));
  };
  /** A press story about the item: outlet code, title, time (opens on the outlet's site). */
  const pressLine = (p: PressRow, compact: boolean) => {
    const when = p.published_at ?? p.collected_at;
    const kids = [el("span", { class: "regsr-rtm", title: whenTitle(when) }, clock(when, settings.tz)), el("span", { class: "regsr-code" }, p.code || p.publisher),
      el("span", { class: "regsr-rtt" }, p.title), compact ? null : el("span", { class: "regsr-rty" }, p.publisher)];
    return p.url
      ? el("a", { class: compact ? "regsr-rl press compact" : "regsr-rl press", href: p.url, target: "_blank", rel: "noopener noreferrer", title: `${p.publisher}: ${p.title}` }, ...kids)
      : el("div", { class: compact ? "regsr-rl press compact" : "regsr-rl press", title: `${p.publisher}: ${p.title}` }, ...kids);
  };

  function paintSide() {
    main.classList.toggle("noside", !P.side);
    if (!P.side) { fill(side); return; }
    const it = item(), ns = notesOf(story(it));
    const tab = (id: Prefs["tab"], label: string, extra?: HTMLElement | null) => el("button", {
      type: "button", role: "tab", class: P.tab === id ? "on" : "", "aria-selected": String(P.tab === id),
      onclick: () => { setP({ tab: id }); keep(paintSide); },
    }, label, extra ?? null);
    fill(side,
      el("div", { class: "regsr-stabs", role: "tablist" },
        tab("search", t("Busca", "Search")),
        tab("notes", t("Anotações", "Annotations"), ns.length ? el("span", { class: "regsr-cnt" }, ` ${ns.length}`) : null),
        el("span", { class: "regsr-gap" }),
        el("button", { type: "button", class: "regsr-x", title: t("Ocultar a barra lateral", "Hide the sidebar"), onclick: toggleSide }, "«")),
      ...(P.tab === "notes" ? notesPane(it, ns) : searchPane(it)));
  }

  function searchPane(it: Item): (HTMLElement | null)[] {
    const d = detail(it.key), st = detState.get(it.key);
    const out: (HTMLElement | null)[] = [
      el("div", { class: "regsr-si regsr-sbox" }, sq,
        el("button", { type: "button", class: "regsr-sb", onclick: () => void search(sq.value) }, t("Buscar", "Search"))),
    ];
    if (found || foundBusy || foundErr) {
      out.push(sh(t("Resultados", "Results"), found?.length ?? null));
      if (foundBusy) out.push(el("div", { class: "regsr-si regsr-wait" }, t("Buscando…", "Searching…")));
      else if (foundErr) out.push(el("div", { class: "regsr-si regsr-err" }, foundErr));
      else if (!found?.length) out.push(none(t("Nada encontrado.", "Nothing found.")));
      else out.push(...found.map((r) => relLine(r, true)));
      out.push(el("div", { class: "regsr-si regsr-acts" },
        el("button", { type: "button", class: "regsr-lnk", onclick: () => v.run(`REGS SEARCH ${foundQ}`) }, t("Abrir no arquivo (REGS) »", "Open in the archive (REGS) »")),
        el("button", { type: "button", class: "regsr-lnk", onclick: () => { sq.value = ""; void search(""); } }, t("Limpar", "Clear"))));
    }
    out.push(sh(t("Relacionados", "Related"), d ? d.related.length : null));
    if (!d) out.push(st?.error ? el("div", { class: "regsr-si regsr-err" }, st.error) : el("div", { class: "regsr-si regsr-wait" }, t("Carregando…", "Loading…")));
    else out.push(...(d.related.length ? d.related.map((r) => relLine(r, true)) : [none(t("Nenhum item relacionado.", "No related item."))]));
    out.push(sh(t("Na imprensa", "Press coverage"), d ? d.coverage.length : null));
    if (d) out.push(...(d.coverage.length ? d.coverage.map((p) => pressLine(p, true)) : [none(t("Nenhuma matéria encontrada.", "No story found."))]));
    return out;
  }

  function notesPane(it: Item, ns: StoryNote[]): (HTMLElement | null)[] {
    const mm = markMap();
    const row = (n: StoryNote) => {
      const c = mm[n.id]?.c ?? (n.kind === "hl" ? n.color ?? "y" : "");
      const bm = n.text === BOOKMARK;
      const quoted = !bm && n.quote && (c || n.quote !== it.title);
      return el("div", { class: "regsr-note", "data-note": n.id },
        el("div", { class: "regsr-nk" }, bm ? t("★ Marcador", "★ Bookmark") : c ? t("Destaque", "Highlight") : n.kind === "clip" ? t("Recorte", "Clip") : t("Comentário", "Comment"),
          el("span", { class: "regsr-ailbl" }, ` · ${dateTime(n.at)}`)),
        quoted ? el("div", { class: `regsr-q${c ? ` ${COLOR_IDS.includes(c) ? c : "y"}` : ""}`, role: "button", tabindex: "0", title: t("Mostrar no texto", "Show in the text"),
          onclick: () => reveal(doc, art.querySelector(`mark[data-id="${CSS.escape(n.id)}"]`)) }, `“${n.quote}”`) : null,
        n.text && !bm ? el("div", { class: "regsr-ntx" }, n.text) : null,
        el("button", { type: "button", class: "regsr-x regsr-ndel", title: t("Excluir", "Delete"), "aria-label": t("Excluir", "Delete"), onclick: () => dropNote(it, n) }, "×"));
    };
    return [
      ...ns.map(row),
      ns.length ? null : none(t("Nenhuma anotação neste item.", "No annotation on this item.")),
      el("div", { class: "regsr-si" }, nta,
        el("button", { type: "button", class: "regsr-sb", onclick: addFromBox }, t("Adicionar nota", "Add note"))),
      el("div", { class: "regsr-si regsr-hint" }, t("Selecione um trecho do texto e use Comentar ou Destacar.", "Select a passage of the text and use Comment or Highlight.")),
    ];
  }

  function paintTools() {
    const b = (kids: (string | HTMLElement)[], title: string, run: (a: HTMLElement) => void, cls = "") =>
      el("button", { type: "button", class: `regsr-tb${cls ? ` ${cls}` : ""}`, title, onmousedown: prevent, onclick: (e: Event) => run(e.currentTarget as HTMLElement) }, ...kids);
    const sep = () => el("span", { class: "regsr-tsep", "aria-hidden": "true" });
    const sw = COLORS.find((c) => c[0] === P.color)?.[3] ?? "var(--bb-yellow)";
    fill(tools,
      // » shows the sidebar; in a narrow panel (where the sidebar does not fit) it opens it over the text
      b(["»"], t("Mostrar a barra lateral", "Show the sidebar"), () => (P.side ? main.classList.toggle("peek") : toggleSide()), "sq regsr-sidetog"),
      b([t("Ações", "Actions"), chevron()], t("Ações sobre o trecho selecionado e o texto", "Actions on the selected passage and the text"),
        (a) => openMenu(a, textItems(), { plain: true, cls: "fa-menu" })),
      sep(),
      b([t("Comentar", "Comment")], t("Nota sobre o item ou sobre o trecho selecionado", "Note on the item or on the selected passage"), comment),
      el("span", { class: "regsr-split" },
        b([el("span", { class: "regsr-sw", style: { background: sw } }), t("Destacar", "Highlight")], t("Destacar o trecho selecionado (guardado nas Anotações)", "Highlight the selected passage (kept in Annotations)"), () => highlight()),
        b([chevron()], t("Cor do destaque", "Highlight colour"), (a) => openMenu(a, colorItems(), { plain: true }), "sq")),
      el("span", { class: "regsr-gap" }),
      b([t("Assinar", "Subscribe"), chevron()], t("Avisar de novos itens como este (REGS → Minhas assinaturas)", "Be told of new items like this one (REGS → My subscriptions)"),
        (a) => openMenu(a, subItems(), { plain: true, cls: "fa-menu" })),
      sep(),
      b(["−"], t("Reduzir", "Zoom out"), () => setZoom(zoomStep(P.zoom, -1)), "sq"),
      b(["+"], t("Ampliar", "Zoom in"), () => setZoom(zoomStep(P.zoom, 1)), "sq"),
      b([`${P.zoom}%`, chevron()], t("Zoom", "Zoom"), (a) => openMenu(a, ZOOMS.map((z) => ({ label: `${z}%`, checked: P.zoom === z, run: () => setZoom(z) })), { plain: true }), "regsr-zoom"),
      sep(),
      b(["⚙"], t("Ajustes do leitor", "Reader settings"), (a) => openMenu(a, gearItems(), { plain: true, cls: "fa-menu" }), "sq"));
  }

  const secHead = (label: string, ...right: (HTMLElement | string | null)[]) => el("div", { class: "regsr-sec" }, el("span", { class: "regsr-sect" }, label), el("span", { class: "regsr-gap" }), ...right);
  const waitP = (text: string) => el("p", { class: "regsr-wait" }, text);

  function metaStrip(it: Item): HTMLElement {
    const chip = (k: string, val: string | HTMLElement, cls = "") => el("span", { class: `regsr-mc${cls ? ` ${cls}` : ""}` }, el("span", { class: "regsr-mk" }, k), " ", val);
    const now = today();
    const extras = Object.entries(it.extra ?? {}).filter(([k, x]) => EXTRA[k] && extraValue(x)).slice(0, 6);
    return el("div", { class: "regsr-meta" },
      chip(t("Tipo", "Type"), L2(meta.types?.[it.type], it.type)),
      it.stage ? chip(t("Estágio", "Stage"), L2(meta.stages?.[it.stage], it.stage), `st-${it.stage}`) : null,
      it.ref ? chip(t("Referência", "Reference"), txt(it.ref)) : null,
      it.comment_close ? chip(t("Comentários", "Comments"), deadlineText(it.comment_close, now, lang()), (daysBetween(now, it.comment_close) ?? -1) >= 0 ? "open" : "") : null,
      it.effective_on ? chip(t("Vigência", "Effective"), effectiveText(it.effective_on, now, lang())) : null,
      it.areas?.length ? chip(t("Áreas", "Areas"), it.areas.map((a) => L2(meta.areas?.[a], a)).join(", ")) : null,
      ...extras.map(([k, x]) => chip(L2(EXTRA[k]), txt(extraValue(x)))),
      chip(t("Licença", "Licence"), it.licence ? bilingual(it.licence) : "—"),
      it.significant ? el("span", { class: "regsr-mc sig" }, t("Significativo", "Significant")) : null);
  }

  function trBox(it: Item): HTMLElement | null {
    if (!showTr) return null;
    const tr = translated.get(trKey(it)), ts = trState.get(trKey(it));
    return el("div", { class: "regsr-tr" }, el("span", { class: "regsr-k" }, t("Tradução (IA)", "Translation (AI)")),
      tr ? [el("p", { class: "regsr-trh" }, txt(tr.title)), tr.lead ? el("p", {}, txt(tr.lead)) : null,
        el("span", { class: "regsr-ailbl" }, `${tr.cached ? t("em cache", "cached") : tr.cost ? `US$ ${tr.cost.toFixed(4)}` : t("IA", "AI")}`)]
        : ts?.pending ? el("p", { class: "regsr-wait" }, t("Traduzindo…", "Translating…"))
          : ts?.error ? (!ts.consent && keyError(ts.error) ? needsKeyCard("anthropic", "Anthropic (IA)", { run: (c) => v.run(c), why: errText({ message: ts.error }), compact: true })
            : el("p", { class: "regsr-err" }, errText({ message: ts.error }), " ", ts.consent ? consentBtn() : null,
              el("button", { type: "button", class: "regsr-sb", onclick: () => { trState.delete(trKey(it)); void translate(it); } }, t("Tentar de novo", "Retry"))))
            : null);
  }

  function briefSec(it: Item): HTMLElement {
    const k = briefKey(it), a = briefs.get(k), st = briefState.get(k);
    const btn = el("button", { type: "button", class: "regsr-sb regsr-gen", disabled: !!st?.pending, onclick: () => void brief(it, !!a?.brief),
      title: t("Usa a sua chave de IA; o texto oficial (ou o resumo, ou título e lead) vai para o modelo", "Uses your AI key; the official text (or the abstract, or title and lead) goes to the model") },
      a?.brief ? t("Refazer", "Regenerate") : t("Gerar", "Generate"));
    const head = el("div", { class: "regsr-sec" }, el("span", { class: "regsr-star" }, "✦"), el("span", { class: "regsr-sect" }, " Briefing"),
      el("span", { class: "regsr-ailbl" }, t(" · IA", " · AI")), el("span", { class: "regsr-gap" }), btn);
    let body: (HTMLElement | null)[];
    if (st?.pending) body = [waitP(t("Gerando o briefing…", "Generating the briefing…"))];
    else if (st?.error) {
      const e = st.error, msg = errText(e), consent = isConsent(e);
      body = [!consent && keyError(msg) ? needsKeyCard("anthropic", "Anthropic (IA)", { run: (c) => v.run(c), why: msg })
        : el("p", { class: "regsr-err" }, msg, " ", consent ? consentBtn() : null,
          el("button", { type: "button", class: "regsr-sb", onclick: () => { briefState.delete(k); void brief(it, false); } }, t("Tentar de novo", "Retry")))];
    } else if (a?.disabled) {
      const why = bilingual(a.disabled);
      body = [/consent|consentimento|aceit/i.test(a.disabled) ? el("p", { class: "regsr-err" }, t("A IA precisa do seu consentimento para enviar dados. ", "The AI needs your consent to send data. "), consentBtn())
        : /chave|key/i.test(a.disabled) ? needsKeyCard("anthropic", "Anthropic (IA)", { run: (c) => v.run(c), why: t("O briefing usa a sua chave de IA.", "The briefing uses your AI key.") })
          : el("p", { class: "regsr-err" }, t("IA indisponível: ", "AI unavailable: "), why)];
    } else if (a?.brief) {
      const b = a.brief;
      const list = (title: string, xs: string[]) => (xs?.length ? el("div", { class: "regsr-bblk" }, el("h4", { class: "regsr-bh" }, title), el("ul", { class: "regsr-ul" }, ...xs.map((x) => el("li", {}, txt(x))))) : null);
      const foot = [basisText(a, lang()), a.model ?? "", a.cost != null ? `US$ ${Number(a.cost).toFixed(4)}` : "", a.cached ? t("em cache", "cached") : "",
        a.generated_at ? dateTime(a.generated_at) : "", a.note ? bilingual(a.note) : ""].filter(Boolean).join(" · ");
      body = [
        b.headline ? el("p", { class: "regsr-bhl" }, txt(b.headline)) : null,
        el("p", { class: "regsr-bp" }, el("b", { class: "regsr-bl" }, t("Resumo:", "Summary:")), " ", txt(b.summary)),
        b.context ? el("p", { class: "regsr-bp" }, el("b", { class: "regsr-bl" }, t("Contexto:", "Context:")), " ", txt(b.context)) : null,
        list(t("O que muda", "What changes"), b.changes),
        list(t("Quem é afetado", "Who is affected"), b.affected),
        b.dates?.length ? el("div", { class: "regsr-bblk" }, el("h4", { class: "regsr-bh" }, t("Datas-chave", "Key dates")), el("ul", { class: "regsr-ul" },
          ...b.dates.map((d) => el("li", {}, txt(d.label), " — ", d.date ? el("b", { class: "regsr-bd" }, txt(d.date)) : el("span", { class: "regsr-ns" }, t("não informada na fonte", "not stated in the source")))))) : null,
        b.next_steps ? el("div", { class: "regsr-bblk" }, el("h4", { class: "regsr-bh" }, t("Próximos passos", "Next steps")), el("p", { class: "regsr-bp" }, txt(b.next_steps))) : null,
        el("div", { class: "regsr-bsrc" }, el("span", { class: "regsr-aitag" }, "✦ IA"), " ", foot),
      ];
    } else {
      body = [el("p", { class: "regsr-hint" }, t("Um clique escreve um briefing neutro a partir do texto oficial (ou do resumo oficial, ou do título e lead) com a sua chave de IA: resumo, contexto, o que muda, quem é afetado, datas-chave e próximos passos.",
        "One click writes a neutral briefing from the official text (or the official abstract, or the title and lead) with your AI key: summary, context, what changes, who is affected, key dates and next steps."))];
    }
    return el("section", { class: "regsr-block regsr-brief" }, head, ...body);
  }

  function abstractSec(it: Item): HTMLElement | null {
    if (!it.abstract?.trim()) return null;
    return el("section", { class: "regsr-block" }, secHead(t("Resumo oficial", "Official abstract")),
      ...it.abstract.split(/\n{2,}/).map((x) => x.trim()).filter(Boolean).map((x) => el("p", { class: "regsr-dp" }, txt(x))));
  }

  function docSec(it: Item): HTMLElement {
    const d = docs.get(it.key), st = docState.get(it.key);
    const viewable = !!docvUrl(it, d);
    const acts = el("div", { class: "regsr-acts" },
      el("button", { type: "button", class: "regsr-sb", disabled: !it.doc_url && !it.url, onclick: () => openSite(it.doc_url || it.url) }, t("⎘ Abrir no site", "⎘ Open on site")),
      viewable ? el("button", { type: "button", class: "regsr-sb", title: t("Texto, busca, anotações e tradução (DOCV)", "Text, search, annotations and translation (DOCV)"), onclick: () => openDocv(it) }, t("Abrir no DOCV", "Open in DOCV")) : null);
    const head = secHead(t("Documento-fonte", "Source document"),
      it.doc_url && it.doc_url !== it.url ? el("a", { class: "regsr-lnk", href: it.doc_url, target: "_blank", rel: "noopener noreferrer" }, t("documento oficial ↗", "official document ↗")) : null);
    if (it.text !== "show") return el("section", { class: "regsr-block" }, head, el("p", { class: "regsr-why" }, policyReason(it.text, lang())), acts);
    if (!d) {
      if (st?.error) return el("section", { class: "regsr-block" }, head, el("p", { class: "regsr-err" }, errText(st.error), " ",
        el("button", { type: "button", class: "regsr-sb", onclick: () => { docState.delete(it.key); void loadDoc(it); } }, t("Tentar de novo", "Retry"))), acts);
      return el("section", { class: "regsr-block" }, head, waitP(t("Carregando o texto oficial…", "Loading the official text…")));
    }
    const foot = [d.source ?? "", d.kind ? d.kind.toUpperCase() : "", d.chars ? `${d.chars.toLocaleString(lang() === "en" ? "en-US" : "pt-BR")} ${t("caracteres", "characters")}` : "",
      d.fetched_at ? `${t("obtido", "fetched")} ${dateTime(d.fetched_at)}` : "", d.licence ? bilingual(d.licence) : "", d.note ? L2(d.note) : ""].filter(Boolean).join(" · ");
    if (!d.show || !d.blocks?.length) {
      return el("section", { class: "regsr-block" }, head, el("p", { class: "regsr-why" }, d.unavailable ? L2(d.unavailable) : policyReason(it.text, lang())),
        foot ? el("div", { class: "regsr-bsrc" }, foot) : null, acts);
    }
    const blocks = docAll ? d.blocks : d.blocks.slice(0, DOC_MAX);
    const rest = d.blocks.length - blocks.length;
    return el("section", { class: "regsr-block regsr-docsec" }, head,
      el("div", { class: "regsr-docb" }, ...blocks.map((b) => (b.h ? el("h4", { class: "regsr-dh" }, txt(b.text)) : el("p", { class: "regsr-dp", title: b.page ? t(`página ${b.page}`, `page ${b.page}`) : undefined }, txt(b.text))))),
      rest > 0 ? el("button", { type: "button", class: "regsr-sb regsr-more", onclick: () => { docAll = true; paintBody(false); } },
        t(`Mostrar os ${rest} parágrafos restantes`, `Show the remaining ${rest} paragraphs`)) : null,
      el("div", { class: "regsr-bsrc" }, foot), acts);
  }

  function relSec(it: Item): HTMLElement {
    const d = detail(it.key), st = detState.get(it.key);
    const head = secHead(t("Relacionados", "Related"), d ? el("span", { class: "regsr-cnt" }, String(d.related.length)) : null);
    if (!d) return el("section", { class: "regsr-block" }, head, st?.error
      ? el("p", { class: "regsr-err" }, st.error, " ", el("button", { type: "button", class: "regsr-sb", onclick: () => { detState.delete(it.key); void loadDetail(it); } }, t("Tentar de novo", "Retry")))
      : waitP(t("Carregando…", "Loading…")));
    return el("section", { class: "regsr-block" }, head, d.related.length
      ? el("div", { class: "regsr-rlist" }, ...d.related.map((r) => relLine(r, false)))
      : el("p", { class: "regsr-none" }, t("Nenhum item relacionado (mesma referência ou processo, mesmo regulador e área).", "No related item (same reference or docket, same regulator and area).")));
  }

  function covSec(it: Item): HTMLElement | null {
    const d = detail(it.key);
    if (!d) return null;
    return el("section", { class: "regsr-block" }, secHead(t("Na imprensa", "Press coverage"), el("span", { class: "regsr-cnt" }, String(d.coverage.length))),
      d.coverage.length ? el("div", { class: "regsr-rlist" }, ...d.coverage.map((p) => pressLine(p, false)))
        : el("p", { class: "regsr-none" }, t("Nenhuma matéria da imprensa sobre este item.", "No press story about this item.")));
  }

  function paintBody(top: boolean) {
    const it = item(), y = top ? 0 : doc.scrollTop;
    texts = [];
    nodes = [];
    // built in reading order: the text blocks are numbered as they are made, and find walks them in that order
    const head = [el("h1", { class: "regsr-h" }, txt(it.title)), it.summary ? el("p", { class: "regsr-lead" }, txt(it.summary)) : null, metaStrip(it), trBox(it)];
    const parts = P.order === "brief" ? [briefSec(it), abstractSec(it), docSec(it)] : [abstractSec(it), docSec(it), briefSec(it)];
    const tail = [relSec(it), covSec(it),
      el("p", { class: "regsr-foot" }, `${t("Fonte", "Source")}: ${it.publisher || it.regulator}${it.feed_name ? ` — ${it.feed_name}` : ""}. `,
        t("Só o que a licença da fonte permite é mostrado; o texto completo está no site do regulador.", "Only what the source's licence allows is shown; the full text is on the regulator's site."))];
    keep(() => fill(art, ...head, ...parts, ...tail));
    paintMarks(false);
    doc.scrollTop = y;
    maybeLoadDoc(it);
  }

  // ---------------------------------------------------------------- the shell (as the NEWS reader: over the page)
  const overflow = v.body.style.overflow;
  /** Cover the visible part of the body wherever the page is scrolled to. */
  const pin = () => {
    const { scrollTop: y, scrollLeft: x } = v.body;
    Object.assign(root.style, { top: `${y}px`, bottom: `${-y}px`, left: `${x}px`, right: `${-x}px` });
  };

  /** Close the reader; `follow` leaves the page's focus on the row of the item read last. */
  function close(follow = true, notify = true) {
    if (closed) return;
    closeOwnMenu();
    closed = true;
    clearTimeout(docTimer);
    obs.disconnect();
    v.signal.removeEventListener("abort", onAbort);
    if (openIn.get(v.body) === drop) openIn.delete(v.body);
    const focused = root.contains(document.activeElement);
    root.remove();
    panelEl?.classList.remove("regsr-open");
    v.body.style.overflow = overflow;
    const key = rows[nav.i]?.key;
    const row = follow && key ? v.body.querySelector<HTMLElement>(`[data-key="${CSS.escape(key)}"]`) : null;
    if (row) {
      if (row.tagName === "TR") {
        row.parentElement?.querySelectorAll("tr.sel").forEach((x) => x.classList.remove("sel"));
        row.classList.add("sel");
      }
      row.scrollIntoView({ block: "nearest" });
    }
    if (focused) (row && row.tabIndex >= 0 ? row : v.body).focus({ preventScroll: true });
    if (notify && !v.signal.aborted) ctx.onClose?.();
  }
  const drop = () => close(false, false);
  const onAbort = () => close(false, false);

  root.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === "f") {
      e.preventDefault();
      e.stopPropagation();
      focusFind();
      return;
    }
    if (e.ctrlKey || e.altKey || e.metaKey) return; // Ctrl+C, Alt+←, Ctrl+1…9 keep their panel and terminal meaning
    if (e.key !== "Escape" && (e.target as Element).closest("input, textarea, select")) return; // the fields' own keys
    if (menuAnchor()) return; // an open menu owns its keys
    if (e.key === "Escape") close();
    else if (e.key === "ArrowUp" || e.key === "ArrowLeft") go(-1);
    else if (e.key === "ArrowDown" || e.key === "ArrowRight") go(1);
    else return;
    e.preventDefault();
    e.stopPropagation(); // the panel's and the terminal's keys don't see these
  });

  // The page under the reader is drawn again on its refresh (fill() empties the body): put the reader back on top while
  // the page keeps a list (a stable [data-regs] / [data-stories] child or a numbered table). Anything else taking the
  // body (another function, an error, the empty state) closes it.
  const obs = new MutationObserver(() => {
    if (root.isConnected || closed) return;
    if (v.signal.aborted || !v.body.querySelector("[data-regs], [data-stories], table[data-numbered]")) return close(false);
    v.body.append(root);
    pin();
    if (!document.activeElement || document.activeElement === document.body) doc.focus({ preventScroll: true });
  });

  v.body.style.position = "relative";
  v.body.style.overflow = "hidden"; // the page stays put under the reader, which scrolls on its own
  // The reader is its own screen: the page's bars (toolbar, menu row) step aside while it is open.
  const panelEl = v.body.closest(".panel");
  panelEl?.classList.add("regsr-open");
  v.body.append(root);
  pin();
  show(true);
  doc.focus({ preventScroll: true });
  obs.observe(v.body, { childList: true });
  v.signal.addEventListener("abort", onAbort, { once: true });
  openIn.set(v.body, drop);
}

// ------------------------------------------------------------------ subscribe dialog

/** Save a subscription (a saved REGS query: words, regulators, jurisdictions, regions, types, areas) with POST
 *  /api/regs/subs. `seed.id` edits an existing one. `done` gets the subscriptions as the worker returns them. */
export function subscribeDialog(v: View, seed: { name: string; query: SubQuery; id?: string }, meta: RegsMeta, done?: (subs: Sub[]) => void): void {
  const q0 = cleanQuery(seed.query ?? {});
  const labels = { regions: meta.regions, types: meta.types, areas: meta.areas };
  const name = input(seed.name || autoName(q0, lang(), labels), { maxlength: "60", placeholder: t("nome da assinatura", "subscription name") });
  let named = !!seed.name.trim();
  name.addEventListener("input", () => { named = !!name.value.trim(); });
  const words = input(q0.q ?? "", { placeholder: t("palavras", "words") });
  const regs = input((q0.reg ?? []).join(", "), { placeholder: "SEC, ESMA, CVM" });
  const jurs = input((q0.jur ?? []).join(", "), { placeholder: "US, EU, BR" });
  const query = (): SubQuery => cleanQuery({ q: words.value, reg: parseCodes(regs.value), jur: parseCodes(jurs.value), region: [...regions.set], type: [...types.set], area: [...areas.set] });
  const sync = () => { if (!named) name.value = autoName(query(), lang(), labels); };
  const chips = (pairs: Record<string, Pair> | undefined, on: string[] | undefined) => {
    const set = new Set(on ?? []);
    const row = el("div", { class: "regsr-chips" }, ...Object.entries(pairs ?? {}).map(([id, p]) => el("button", {
      type: "button", class: `chip${set.has(id) ? " on" : ""}`, "aria-pressed": String(set.has(id)),
      onclick: (e: Event) => {
        const b = e.currentTarget as HTMLElement;
        if (set.has(id)) set.delete(id);
        else set.add(id);
        b.classList.toggle("on", set.has(id));
        b.setAttribute("aria-pressed", String(set.has(id)));
        sync();
      },
    }, L2(p, id))));
    return { row, set };
  };
  const regions = chips(meta.regions as Record<string, Pair> | undefined, q0.region);
  const types = chips(meta.types as Record<string, Pair> | undefined, q0.type);
  const areas = chips(meta.areas, q0.area);
  for (const x of [words, regs, jurs]) x.addEventListener("input", sync);
  docDialog(v, seed.id ? t("Editar assinatura", "Edit subscription") : t("Assinar itens regulatórios", "Subscribe to regulatory items"), [
    field(t("Nome", "Name"), name),
    field(t("Palavras", "Words"), words, t("todas as palavras; \"frase exata\"; -palavra exclui", "every word; \"exact phrase\"; -word excludes")),
    field(t("Reguladores", "Regulators"), regs, t("códigos separados por vírgula", "comma-separated codes")),
    field(t("Jurisdições", "Jurisdictions"), jurs, t("códigos separados por vírgula", "comma-separated codes")),
    el("div", { class: "dd-sect" }, t("Regiões", "Regions")), regions.row,
    el("div", { class: "dd-sect" }, t("Tipos de documento", "Document types")), types.row,
    el("div", { class: "dd-sect" }, t("Áreas", "Policy areas")), areas.row,
    el("div", { class: "dd-note" }, t("Os itens novos que atendem a todos os critérios aparecem com a contagem em REGS → Minhas assinaturas.",
      "New items that meet every criterion show with a count in REGS → My subscriptions.")),
  ], [{
    label: t("Salvar", "Save"), primary: true, run: async () => {
      const q = query();
      if (queryEmpty(q)) throw new Error(t("Dê ao menos um critério: palavras, regulador, jurisdição, região, tipo ou área.", "Give at least one criterion: words, regulator, jurisdiction, region, type or area."));
      // unknown codes are refused only against loaded vocabularies; a code the seed brought (an item's, a facet's) is known
      const badReg = Object.keys(meta.regulators ?? {}).length ? (q.reg ?? []).filter((r) => !meta.regulators[r] && !(q0.reg ?? []).includes(r)) : [];
      if (badReg.length) throw new Error(t(`Regulador desconhecido: ${badReg.join(", ")}`, `Unknown regulator: ${badReg.join(", ")}`));
      const badJur = Object.keys(meta.jurisdictions ?? {}).length ? (q.jur ?? []).filter((j) => !meta.jurisdictions[j]) : [];
      if (badJur.length) throw new Error(t(`Jurisdição desconhecida: ${badJur.join(", ")}`, `Unknown jurisdiction: ${badJur.join(", ")}`));
      const nm = (name.value.trim() || autoName(q, lang(), labels)).slice(0, 60);
      const r = await post<{ subs: Sub[] }>("/api/regs/subs", { action: "save", sub: { ...(seed.id ? { id: seed.id } : {}), name: nm, query: q }, today: today() });
      toast(seed.id ? t(`Assinatura atualizada: ${nm}`, `Subscription updated: ${nm}`) : t(`Assinatura salva: ${nm}`, `Subscription saved: ${nm}`));
      done?.(r?.subs ?? []);
    },
  }]);
}
