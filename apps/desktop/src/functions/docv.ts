// DOCV — Document Viewer (references #61/#62): grey title bar, the open documents as tabs with History, the amber search
// inside the document (n/total, ▲ ▼), Share Annotations / Bookmark / gear, the toolbar (Sidebar, Print, Download, Excel,
// Translate, Comment, Highlight, Clip, More, zoom), the dark sidebar (Home, Annotations, Intelligence, Search) and the
// white page with the reading bar, the orange stripe on the paragraphs and the match ticks in the gutter.
// The text is the document's own (GET /api/doc/text: the filing as stored by its SHA-256, reduced to paragraphs);
// "Original" shows the bytes as filed. Audio is a synthetic voice (Web Speech), labelled as such.
import { API_BASE, api, post, qs } from "../api";
import { register } from "../command";
import { bilingual, date as fmtDate, dateTime, num, t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { needsKeyCard } from "../needskey";
import { chevron, numberKeys } from "../screen";
import { load, save, settings } from "../state";
import type { View } from "../types";
import { downloadCsv, el, fill, toast } from "../ui";
import { canView } from "./docview";
import { check, docDialog, field, input, select } from "./docdialog";
import {
  annotationsOf, bookmarks, clearRecent, findDoc, isBookmarked, recentDocs, rememberDoc, saveAnnotations, takePending, toggleBookmark, updateDoc,
  type Annotation, type AnnKind, type DocRef, type PendingOpen, type StoredDoc,
} from "./docstore";
import {
  addHighlight, ANN_HEADER, annotationRows, annotationsText, clock, findMatches, inDocQuery, outline, pieces, speechChunks, speechSeconds, speechText, textHas,
  type Block, type Match, type Range as Mark,
} from "./docv-core";
import { splitTails } from "./ds-core";
import "./docv.css";

const TABS = "pbb.docv.tabs", PREFS = "pbb.docv.settings";
const SPEEDS = [0.75, 1, 1.25, 1.5, 2];
const COLORS: [string, string, string][] = [["y", "Amarelo", "Yellow"], ["g", "Verde", "Green"], ["b", "Azul", "Blue"], ["o", "Laranja", "Orange"]];
const CARD_MAX = 150;

interface Prefs { font: number; mode: "text" | "orig"; voice: string; speed: number; volume: number; sync: boolean; color: string }
const DEFAULTS: Prefs = { font: 13.5, mode: "text", voice: "", speed: 1, volume: 1, sync: true, color: "y" };

type Side = "home" | "annotations" | "intelligence" | "search";
interface Stamp { sha256: string; kind: string; size: number; source: string; fetched_at?: string; checked_at?: string; first_sha256?: string; changed?: boolean }
interface Answer { title: string | null; kind: string; source: string; sha256: string; blocks: Block[]; note: string | null; stamp: Stamp | null; web?: string; published?: string; date?: string;
  fetched_at?: string; topics: { id: string; n: number }[]; transcript: { type: string; qa: boolean; speakers: { name: string; role: string; side: string; turns: number }[] } | null }
interface Doc {
  rec: StoredDoc;
  status: "new" | "loading" | "ok" | "error";
  error: string;
  a: Answer | null;
  q: string;
  matches: Match[];
  cur: number;
  active: number;
  mode: "text" | "orig";
  want?: PendingOpen;
  tr: Map<string, string>;
  trLang: "" | "pt" | "en";
  trBusy: boolean;
  facts: any;
  factsErr: string;
  factsBusy: boolean;
  draft: { block: number; s: number; e: number; text: string } | null;
  ai: HTMLElement | null;
  scroll: number;
  page: number;
}

const errText = (e: unknown) => String((e as Error)?.message ?? e);
const pseudo = (url: string) => /^(?:copom|report):/.test(url);
const readable = (url: string) => canView(url) || pseudo(url);
const uid = () => Math.random().toString(36).slice(2, 10) + Date.now().toString(36);
const en = () => settings.lang === "en";
function saveBlob(blob: Blob, name: string) {
  const a = el("a", { href: URL.createObjectURL(blob), download: name });
  document.body.append(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1500);
}
const fileName = (s: string) => s.replace(/[^\p{L}\p{N}._-]+/gu, "_").replace(/^_+|_+$/g, "").slice(0, 80) || "document";
const copy = (text: string, done: string) => navigator.clipboard?.writeText(text).then(() => toast(done), () => toast(t("Não foi possível copiar", "Could not copy")));

register({
  name: "DOCV",
  aliases: ["VIEWER"],
  title: ["Visualizador de Documentos", "Document Viewer"],
  usage: "DOCV [security]",
  examples: ["DOCV", "NVDA US DOCV", "PETR4 DOCV"],
  help: [
    "Visualizador de Documentos (DOCV): o texto real de um documento da SEC, CVM, Banco Central, Fed, BCE, BoE ou BoJ, guardado pelo SHA-256, em parágrafos legíveis, com o original como arquivado a um clique. Abas e histórico ficam guardados. Busca dentro do documento com contador e setas; destaque em cores, comentário e recorte do trecho selecionado, favoritos, compartilhar anotações, imprimir, baixar original, texto ou anotações, exportar parágrafos, ocorrências e tabelas. Tradução por IA com a sua chave e custo estimado antes. Inteligência: números, datas, tickers, tópicos, tom por léxico e documentos parecidos calculados do texto, e resumo ou perguntas por IA só quando você clica. Transcrições de teleconferência mostram quem fala, comentários preparados, perguntas e respostas. Áudio: voz sintética do sistema lê o texto com sincronia, velocidade e volume (não é a gravação da teleconferência). DS busca documentos; o ativo no comando lista os arquivamentos dele.",
    "Document Viewer (DOCV): the real text of an SEC, CVM, Banco Central, Fed, ECB, BoE or BoJ document, stored by its SHA-256, as readable paragraphs, with the original as filed one click away. Tabs and history are kept. Search inside the document with counter and arrows; colour highlight, comment and clip of the selected passage, bookmarks, sharing of annotations, printing, download of the original, the text or the annotations, export of paragraphs, matches and tables. AI translation with your key and the cost estimated first. Intelligence: figures, dates, tickers, topics, lexicon tone and similar documents computed from the text, and an AI summary or questions only when you click. Call transcripts show who speaks, prepared remarks, questions and answers. Audio: the system's synthetic voice reads the text with sync, speed and volume (not the recording of the call). DS searches documents; a security in the command lists its filings.",
  ],
  async render(v: View) {
    const prefs: Prefs = { ...DEFAULTS, ...load<Partial<Prefs>>(PREFS, {}) };
    const storePrefs = () => save(PREFS, prefs);
    const docs = new Map<string, Doc>();
    let order: string[] = [];
    let active = "";
    let sideOpen = true;
    let side: Side = "search";
    let zoom: number | "auto" = "auto";
    let compact = false;
    let secList: { sec: string; items: any[]; error: string; busy: boolean; calls: any[] | null; callsBusy: boolean; callsErr: string } | null = null;

    // ---------------------------------------------------------------- tabs: kept per panel
    const storeTabs = () => {
      const all = load<Record<string, { keys: string[]; active: string }>>(TABS, {});
      all[v.panelId] = { keys: order.slice(0, 12), active };
      save(TABS, all);
    };
    const newDoc = (rec: StoredDoc): Doc => ({ rec, status: "new", error: "", a: null, q: "", matches: [], cur: 0, active: 0, mode: prefs.mode, tr: new Map(), trLang: "", trBusy: false,
      facts: null, factsErr: "", factsBusy: false, draft: null, ai: null, scroll: 0, page: 0 });
    const cur = (): Doc | undefined => docs.get(active);
    function addTab(rec: StoredDoc, want?: PendingOpen) {
      let d = docs.get(rec.key);
      if (!d) {
        d = newDoc(rec);
        docs.set(rec.key, d);
        order = [...order.filter((k) => k !== rec.key), rec.key];
      }
      if (want) d.want = want;
      return d;
    }
    function show(key: string) {
      const old = cur();
      if (old && paper.scroll) old.scroll = paper.scroll.scrollTop;
      stopAudio();
      active = key;
      storeTabs();
      const d = cur();
      if (d && d.status === "new") void loadDoc(d);
      else if (d?.want && d.status === "ok") landAt(d);
      draw();
      if (d && d.status === "ok" && paper.scroll) paper.scroll.scrollTop = d.scroll;
    }
    function openRef(ref: DocRef, want?: PendingOpen) {
      if (!readable(ref.url)) return void window.open(ref.url, "_blank", "noopener");
      const d = addTab(rememberDoc(ref), want);
      show(d.rec.key);
    }
    function closeTab(key: string) {
      const i = order.indexOf(key);
      order = order.filter((k) => k !== key);
      docs.delete(key);
      if (active === key) {
        stopAudio();
        active = order[Math.max(0, i - 1)] ?? "";
        const d = cur();
        if (d && d.status === "new") void loadDoc(d);
      }
      storeTabs();
      draw();
    }

    async function loadDoc(d: Doc, refresh = false) {
      d.status = "loading";
      d.error = "";
      if (d === cur()) draw();
      try {
        const a: Answer = await api(`/api/doc/text?${qs({ url: d.rec.url, refresh: refresh ? 1 : undefined })}`, { signal: v.signal, timeoutMs: 120_000 });
        d.a = a;
        d.status = "ok";
        const title = d.rec.title && d.rec.title !== d.rec.url ? d.rec.title : a.title || d.rec.url.split("/").pop() || d.rec.url;
        d.rec = { ...d.rec, title, source: d.rec.source || a.source, date: d.rec.date ?? a.date ?? a.published ?? null, sha: a.sha256 };
        updateDoc(d.rec.key, d.rec);
        if (!a.blocks.length) d.mode = "orig";
        else if (!a.stamp) d.mode = "text";
        landAt(d);
      } catch (e) {
        if ((e as any)?.name === "AbortError" || v.signal.aborted) return;
        d.status = "error";
        d.error = errText(e);
      }
      if (d === cur()) draw();
    }
    /** Go to what the opener asked for: the search carried over and the excerpt clicked. */
    function landAt(d: Doc) {
      const w = d.want, blocks = d.a!.blocks;
      d.want = undefined;
      if (w?.query) setQuery(d, inDocQuery(w.query, blocks));
      if (w?.block || w?.quote) {
        let i = blocks.findIndex((b) => b.id === w.block);
        if (w.quote && (i < 0 || !blocks[i].text.includes(w.quote.slice(0, 40)))) {
          const k = blocks.findIndex((b) => b.text.includes(w.quote!.slice(0, 40)));
          if (k >= 0) i = k;
        }
        if (i >= 0) {
          d.active = i;
          const m = d.matches.findIndex((x) => x.b === i);
          if (m >= 0) d.cur = m;
        }
      } else if (d.matches.length) d.active = d.matches[0].b;
      queueMicrotask(() => { if (d === cur()) scrollTo(d.active, true); });
    }
    function setQuery(d: Doc, q: string) {
      d.q = q;
      d.matches = d.a ? findMatches(d.a.blocks, q) : [];
      d.cur = 0;
    }

    // ---------------------------------------------------------------- annotations
    const sha = (d: Doc) => d.a?.sha256 ?? d.rec.sha ?? "";
    const anns = (d: Doc) => annotationsOf(d.rec.key);
    const live = (d: Doc) => anns(d).filter((a) => a.sha === sha(d));
    function putAnns(d: Doc, items: Annotation[], blocks: number[]) {
      saveAnnotations(d.rec, items);
      annCache = null;
      for (const b of blocks) paintBlock(b);
      paintSide();
      paintGutter();
      paintTools();
    }
    const blockIx = (d: Doc, id: string) => { const i = Number(id.slice(1)); return d.a?.blocks[i]?.id === id ? i : d.a?.blocks.findIndex((b) => b.id === id) ?? -1; };
    function make(d: Doc, kind: AnnKind, r: { b: number; s: number; e: number }, more: Partial<Annotation> = {}): Annotation {
      const b = d.a!.blocks[r.b];
      return { id: uid(), kind, sha: sha(d), block: b.id, start: r.s, end: r.e, quote: b.text.slice(r.s, r.e), page: b.page, speaker: b.speaker, at: new Date().toISOString(), ...more };
    }

    /** The selected passage, per paragraph; without a selection, the whole active paragraph. */
    let lastSel: { b: number; s: number; e: number }[] = [];
    function readSelection(): { b: number; s: number; e: number }[] {
      const sel = window.getSelection(), root = paper.sheet;
      if (!sel || sel.isCollapsed || !sel.rangeCount || !root || !root.contains(sel.anchorNode) || !root.contains(sel.focusNode)) return [];
      const rg = sel.getRangeAt(0), out: { b: number; s: number; e: number }[] = [], d = cur();
      if (!d?.a) return [];
      const at = (host: Node, node: Node, off: number) => { const x = document.createRange(); x.setStart(host, 0); x.setEnd(node, off); return x.toString().length; };
      paper.txt.forEach((host, i) => {
        if (!host || !rg.intersectsNode(host)) return;
        const len = d.a!.blocks[i].text.length;
        if (d.a!.blocks[i].rows) return void out.push({ b: i, s: 0, e: len });
        const s = host.contains(rg.startContainer) ? at(host, rg.startContainer, rg.startOffset) : 0;
        const e = host.contains(rg.endContainer) ? at(host, rg.endContainer, rg.endOffset) : len;
        if (e > s) out.push({ b: i, s: Math.min(s, len), e: Math.min(e, len) });
      });
      return out.slice(0, 200);
    }
    const target = (d: Doc) => {
      const now = readSelection();
      const got = now.length ? now : lastSel;
      return got.length ? got : d.a?.blocks[d.active] ? [{ b: d.active, s: 0, e: d.a.blocks[d.active].text.length }] : [];
    };
    const clearSel = () => { lastSel = []; window.getSelection()?.removeAllRanges(); };

    function highlight(d: Doc, ranges: { b: number; s: number; e: number }[], color = prefs.color) {
      let items = anns(d);
      const same = (a: Annotation, r: { b: number; s: number; e: number }) => a.kind === "hl" && a.sha === sha(d) && a.block === d.a!.blocks[r.b].id && a.start === r.s && a.end === r.e;
      const off = ranges.every((r) => items.some((a) => same(a, r) && a.color === color));
      for (const r of ranges) items = off ? items.filter((a) => !same(a, r)) : addHighlight(items, make(d, "hl", r, { color }));
      putAnns(d, items, ranges.map((r) => r.b));
      clearSel();
    }
    function clip(d: Doc) {
      const rs = target(d);
      if (!rs.length) return;
      putAnns(d, [...anns(d), ...rs.map((r) => make(d, "clip", r))], []);
      clearSel();
      side = "annotations";
      sideOpen = true;
      drawBody();
      toast(t("Trecho guardado em Anotações", "Passage saved to Annotations"));
    }
    function comment(d: Doc) {
      const r = target(d)[0];
      if (!r) return;
      if (d.draft && d.draft.block === r.b) return void paper.nodes[r.b]?.querySelector<HTMLElement>("textarea")?.focus();
      const old = d.draft?.block;
      d.draft = { block: r.b, s: r.s, e: r.e, text: d.draft?.text ?? "" };
      if (old !== undefined) paintExtras(old);
      paintExtras(r.b);
      scrollTo(r.b);
      paper.nodes[r.b]?.querySelector<HTMLElement>("textarea")?.focus();
    }
    function removeAnn(d: Doc, id: string) {
      const a = anns(d).find((x) => x.id === id);
      putAnns(d, anns(d).filter((x) => x.id !== id), a && a.sha === sha(d) ? [blockIx(d, a.block)].filter((i) => i >= 0) : []);
      if (a) paintExtras(blockIx(d, a.block));
    }

    // ---------------------------------------------------------------- reading aloud (Web Speech)
    const synth: SpeechSynthesis | undefined = "speechSynthesis" in window ? window.speechSynthesis : undefined;
    const audio = { playing: false, block: 0, chunk: 0, token: 0, word: null as { b: number; s: number; e: number } | null, offset: 0, muted: false };
    let voices: SpeechSynthesisVoice[] = [];
    let voicesAsked = false;
    const readVoices = () => { voices = synth?.getVoices() ?? []; voicesAsked = true; if (!v.signal.aborted) paintAudio(); };
    if (synth) {
      synth.addEventListener?.("voiceschanged", readVoices);
      voices = synth.getVoices();
      if (!voices.length) setTimeout(readVoices, 1500);
      v.onDispose(() => synth.removeEventListener?.("voiceschanged", readVoices));
    }
    v.onDispose(() => stopAudio());
    const docLang = (d: Doc) => (d.trLang && d.tr.size ? d.trLang : d.rec.lang || (/cvm\.gov|bcb\.gov|^copom:/.test(d.rec.url) ? "pt" : "en"));
    const voiceOf = (d: Doc): SpeechSynthesisVoice | undefined => {
      const l = docLang(d);
      const pick = voices.find((x) => x.name === prefs.voice && x.lang.toLowerCase().startsWith(l));
      return pick ?? voices.find((x) => x.lang.toLowerCase().startsWith(l) && x.localService) ?? voices.find((x) => x.lang.toLowerCase().startsWith(l)) ?? voices[0];
    };
    function stopAudio() {
      if (!audio.playing) return;
      audio.playing = false;
      audio.token++;
      synth?.cancel();
      clearWord();
    }
    function clearWord() {
      const w = audio.word;
      audio.word = null;
      if (w) paintBlock(w.b);
    }
    const spoken = (d: Doc, i: number) => { const b = d.a!.blocks[i]; const tr = d.tr.get(b.id); return tr && d.trLang ? tr : speechText(b); };
    function speak(d: Doc, block: number, chunk = 0) {
      if (!synth || !d.a) return;
      const token = ++audio.token;
      synth.cancel();
      audio.playing = true;
      const step = (i: number, k: number) => {
        if (token !== audio.token || v.signal.aborted) return;
        while (i < d.a!.blocks.length && !spoken(d, i)) { i++; k = 0; }
        if (i >= d.a!.blocks.length) {
          audio.playing = false;
          clearWord();
          audio.block = 0;
          audio.chunk = 0;
          return paintAudio();
        }
        const text = spoken(d, i), chunks = speechChunks(text), c = chunks[Math.min(k, chunks.length - 1)];
        const moved = audio.block !== i;
        audio.block = i;
        audio.chunk = k;
        audio.offset = c.at;
        if (prefs.sync && (moved || d.active !== i)) { setActive(d, i); scrollTo(i); }
        paintAudio();
        const u = new SpeechSynthesisUtterance(c.t);
        const voice = voiceOf(d);
        if (voice) { u.voice = voice; u.lang = voice.lang; } else u.lang = docLang(d) === "pt" ? "pt-BR" : "en-US";
        u.rate = prefs.speed;
        u.volume = audio.muted ? 0 : prefs.volume;
        u.onboundary = (e) => {
          if (token !== audio.token || e.name === "sentence") return;
          audio.offset = c.at + e.charIndex;
          tickClock();
          if (!prefs.sync || spoken(d, i) !== d.a!.blocks[i].text) return;
          const len = (e as any).charLength || /^[\p{L}\p{N}'’.,%$-]+/u.exec(c.t.slice(e.charIndex))?.[0].length || 1;
          audio.word = { b: i, s: c.at + e.charIndex, e: c.at + e.charIndex + len };
          paintBlock(i);
        };
        u.onend = () => {
          if (token !== audio.token) return;
          clearWord();
          if (k + 1 < chunks.length) step(i, k + 1);
          else step(i + 1, 0);
        };
        u.onerror = (e) => {
          if (token !== audio.token || e.error === "interrupted" || e.error === "canceled") return;
          audio.playing = false;
          clearWord();
          paintAudio();
          toast(t(`A voz do sistema falhou (${e.error})`, `The system voice failed (${e.error})`));
        };
        synth.speak(u);
      };
      step(block, chunk);
    }
    const restart = () => { const d = cur(); if (audio.playing && d) speak(d, audio.block, audio.chunk); };
    function playPause() {
      const d = cur();
      if (!d?.a) return;
      if (audio.playing) { stopAudio(); return paintAudio(); }
      const start = Math.abs(audio.block - d.active) > 0 ? d.active : audio.block;
      speak(d, start, start === audio.block ? audio.chunk : 0);
    }
    const cumul = (d: Doc): number[] => {
      const c = d as Doc & { cum?: number[] };
      if (!c.cum || c.cum.length !== d.a!.blocks.length + 1) {
        c.cum = [0];
        for (const b of d.a!.blocks) c.cum.push(c.cum[c.cum.length - 1] + speechText(b).length);
      }
      return c.cum;
    };
    const perSec = () => speechSeconds([{ id: "", text: "x".repeat(1000) }], prefs.speed) / 1000;
    const elapsed = (d: Doc) => (cumul(d)[audio.playing ? audio.block : d.active] + (audio.playing ? Math.min(audio.offset, 4000) : 0)) * perSec();
    const total = (d: Doc) => cumul(d)[d.a!.blocks.length] * perSec();

    // ---------------------------------------------------------------- header (built once; parts are repainted in place)
    const btn = (label: (string | Node)[], title: string, run: (e: Event) => void, cls = "dv-gbtn") =>
      el("button", { type: "button", class: cls, title, "aria-label": title, onmousedown: (e: Event) => e.preventDefault(), onclick: run }, ...label) as HTMLButtonElement;
    const menuBtn = (label: (string | Node)[], title: string, items: () => MenuItem[], cls = "dv-gbtn") => {
      const b: HTMLButtonElement = btn([...label, chevron("dv-car")], title, () => openMenu(b, items(), { plain: true }), cls);
      return b;
    };
    const chrome = el("div", { class: "dv-chrome" });
    const optBtn = menuBtn(["≡ ", t("Opções", "Options")], t("Opções", "Options"), optionsMenu, "dv-chrome-btn");
    // The panel's own title bar (in a pop-out window too) already names DOCV and carries pop-out / maximize / close: this strip
    // keeps only what is DOCV's own — Options, reading mode, back to the search.
    fill(chrome, el("span", { class: "dv-sp" }), optBtn,
      btn(["_"], t("Recolher ou mostrar as barras (modo leitura)", "Collapse or show the bars (reading mode)"), () => { compact = !compact; drawHeader(); drawBody(); }, "dv-chrome-btn"),
      btn(["×"], t("Fechar e voltar à busca (DS)", "Close and go back to the search (DS)"), () => v.run("DS"), "dv-chrome-btn"));
    const tabbar = el("div", { class: "dv-tabbar" });
    const sIn = el("input", { type: "text", class: "dv-sin", spellcheck: "false", placeholder: t("Buscar neste documento…", "Search in this document…"), "aria-label": t("Buscar no documento", "Search in the document") }) as HTMLInputElement;
    const sCnt = el("span", { class: "dv-scnt" });
    let typeTimer = 0;
    const applyQuery = () => {
      const d = cur();
      if (!d) return;
      setQuery(d, sIn.value);
      if (d.mode === "orig" && d.a?.blocks.length && d.q) { d.mode = "text"; drawBody(); }
      side = "search";
      refreshMatches(d);
      if (d.matches.length) goMatch(0, false);
    };
    sIn.addEventListener("input", () => { clearTimeout(typeTimer); typeTimer = window.setTimeout(applyQuery, 160); });
    sIn.addEventListener("keydown", (e) => {
      e.stopPropagation();
      const d = cur();
      if (e.key === "Enter" && d) {
        e.preventDefault();
        if (sIn.value !== d.q) { clearTimeout(typeTimer); applyQuery(); } else goMatch(e.shiftKey ? -1 : 1);
      } else if (e.key === "Escape" && sIn.value) { sIn.value = ""; applyQuery(); }
    });
    v.onDispose(() => clearTimeout(typeTimer));
    const shareBtn = menuBtn(["▤ ", t("Compartilhar anotações", "Share Annotations")], t("Copiar ou baixar as anotações deste documento", "Copy or download this document's annotations"), shareMenu);
    const bmBtn = btn([], "", () => { const d = cur(); if (!d) return; toast(toggleBookmark(d.rec) ? t("Adicionado aos favoritos", "Bookmarked") : t("Removido dos favoritos", "Bookmark removed")); paintTools(); if (side === "home") paintSide(); });
    const sbar = el("div", { class: "dv-sbar" },
      el("div", { class: "dv-sbox" }, sIn, sCnt),
      btn(["▲"], t("Ocorrência anterior", "Previous match"), () => goMatch(-1), "dv-gbtn sq"), btn(["▼"], t("Próxima ocorrência", "Next match"), () => goMatch(1), "dv-gbtn sq"),
      el("span", { class: "dv-sp" }), shareBtn, bmBtn, btn(["⚙"], t("Configurações do visualizador", "Viewer settings"), settingsDialog, "dv-gbtn sq"));
    const sideBtn = btn([], t("Mostrar ou ocultar a barra lateral", "Show or hide the sidebar"), () => { sideOpen = !sideOpen; drawBody(); paintTools(); });
    const printBtn = menuBtn(["⎙ ", t("Imprimir", "Print")], t("Imprimir", "Print"), printMenu);
    const dlBtn = menuBtn(["↓ ", t("Baixar", "Download")], t("Baixar", "Download"), downloadMenu);
    const xlBtn = menuBtn([el("b", { class: "dv-xl" }, "X")], t("Exportar para o Excel (CSV)", "Export to Excel (CSV)"), excelMenu);
    const trBtn = menuBtn(["文 ", t("Traduzir", "Translate")], t("Traduzir com IA (sua chave)", "Translate with AI (your key)"), translateMenu);
    const noteBtn = btn(["✎ ", t("Comentar", "Comment")], t("Comentar o trecho selecionado", "Comment the selected passage"), () => withText(comment));
    const hlBtn = btn(["🖍 ", t("Destacar", "Highlight")], t("Destacar o trecho selecionado (ou o parágrafo ativo)", "Highlight the selected passage (or the active paragraph)"), () => withText((d) => highlight(d, target(d))));
    const hlMenu: HTMLButtonElement = btn([chevron("dv-car0")], t("Cor do destaque", "Highlight colour"), () => openMenu(hlMenu, COLORS.map(([k, p, e]) => ({ label: t(p, e), checked: prefs.color === k, swatch: `var(--dv-hl-${k})`,
      run: () => { prefs.color = k; storePrefs(); if (lastSel.length || readSelection().length) withText((d) => highlight(d, target(d), k)); } })), { plain: true }), "dv-gbtn sq");
    const clipBtn = btn(["✂ ", t("Recortar", "Clip")], t("Guardar o trecho selecionado em Anotações", "Save the selected passage to Annotations"), () => withText(clip));
    const moreBtn = menuBtn([t("Mais", "More")], t("Mais", "More"), moreMenu);
    const zoomLabel = el("span", {});
    const zoomBtn: HTMLButtonElement = btn([zoomLabel, chevron("dv-car")], t("Zoom", "Zoom"), () => openMenu(zoomBtn, [{ label: t("Automático", "Automatic"), checked: zoom === "auto", run: () => setZoom("auto") },
      ...[75, 90, 100, 115, 130, 150, 200].map((z) => ({ label: `${z}%`, checked: zoom === z, run: () => setZoom(z) }))], { plain: true }), "dv-zoom-amber");
    const abar = el("div", { class: "dv-abar" }, sideBtn, printBtn, dlBtn, xlBtn, trBtn, noteBtn, el("span", { class: "dv-split" }, hlBtn, hlMenu), clipBtn, moreBtn, el("span", { class: "dv-sp" }),
      btn(["−"], t("Reduzir", "Zoom out"), () => setZoom(Math.max(60, (zoom === "auto" ? 100 : zoom) - 10)), "dv-gbtn sq"), btn(["+"], t("Ampliar", "Zoom in"), () => setZoom(Math.min(250, (zoom === "auto" ? 100 : zoom) + 10)), "dv-gbtn sq"), zoomBtn);
    const headEl = el("div", { class: "dv-head" }, chrome, tabbar, sbar, abar);
    v.tool.replaceChildren(headEl);
    const setZoom = (z: number | "auto") => { zoom = z; paintZoom(); paintTools(); };

    numberKeys(v, (n) => {
      const s = ([, "home", "annotations", "intelligence", "search"] as (Side | undefined)[])[n];
      if (!s || !cur()) return false;
      side = s;
      sideOpen = true;
      drawBody();
      return true;
    });

    /** Tools that need the text: from the original they switch to it; without text they say why. */
    function withText(run: (d: Doc) => void) {
      const d = cur();
      if (!d?.a) return;
      if (!d.a.blocks.length) return void toast(bilingual(d.a.note ?? "") || t("Este documento não tem texto extraído", "This document has no extracted text"));
      if (d.mode === "orig") { d.mode = "text"; drawBody(); paintTools(); }
      run(d);
    }

    // ---- menus
    function historyMenu(): MenuItem[] {
      const rec = recentDocs(), bm = bookmarks();
      const item = (x: StoredDoc) => ({ label: `${x.title}${x.date ? ` · ${fmtDate(x.date)}` : ""}`, checked: x.key === active, run: () => openRef(x) });
      return [...(bm.length ? bm.slice(0, 12).map((x, i) => ({ ...item(x), head: i === 0 ? t("Favoritos", "Bookmarks") : undefined })) : []),
        ...rec.slice(0, 30).map((x, i) => ({ ...item(x), sep: i === 0 && bm.length > 0, head: i === 0 ? t("Abertos recentemente", "Recently opened") : undefined })),
        ...(rec.length ? [{ label: t("Limpar histórico", "Clear history"), sep: true, run: () => { if (confirm(t("Limpar a lista de documentos abertos? Anotações e favoritos ficam.", "Clear the list of opened documents? Annotations and bookmarks stay."))) { clearRecent(); draw(); } } }]
          : [{ label: t("Nenhum documento aberto ainda", "No documents opened yet"), disabled: true, run: () => {} }])];
    }
    function optionsMenu(): MenuItem[] {
      const d = cur(), list = d ? anns(d) : [];
      const drop = (kind: AnnKind, pt: string, e: string): MenuItem => ({ label: t(`Apagar ${pt} (${list.filter((a) => a.kind === kind).length})`, `Delete ${e} (${list.filter((a) => a.kind === kind).length})`), disabled: !list.some((a) => a.kind === kind), run: () => {
        if (!d || !confirm(t(`Apagar ${pt} deste documento?`, `Delete this document's ${e}?`))) return;
        saveAnnotations(d.rec, anns(d).filter((a) => a.kind !== kind));
        drawBody();
        paintTools();
      } });
      return [
        { label: t("Buscar documentos (DS)", "Search documents (DS)"), run: () => v.run(d?.q ? `DS ${d.q}` : "DS") },
        { label: t("Abrir outro documento…", "Open another document…"), run: openDialog },
        { label: t("Reconferir na fonte", "Re-check at the source"), disabled: !d?.a?.stamp, run: () => d && void loadDoc(d, true) },
        { label: t("Copiar SHA-256", "Copy SHA-256"), disabled: !d?.a, run: () => d?.a && void copy(d.a.sha256, t("Hash copiado", "Hash copied")) },
        { label: t("Abrir na fonte ↗", "Open at source ↗"), disabled: !d || (pseudo(d.rec.url) && !d.a?.web), run: () => d && openSource(d) },
        { ...drop("hl", "destaques", "highlights"), sep: true }, drop("note", "comentários", "comments"), drop("clip", "recortes", "clips"),
      ];
    }
    const openSource = (d: Doc) => void window.open(pseudo(d.rec.url) ? d.a?.web ?? "" : d.rec.url, "_blank", "noopener");
    function moreMenu(): MenuItem[] {
      const d = cur();
      return [
        { label: t("Texto", "Text"), checked: d?.mode === "text", disabled: !d?.a?.blocks.length, run: () => d && setMode(d, "text") },
        { label: t("Original (como arquivado)", "Original (as filed)"), checked: d?.mode === "orig", disabled: !d?.a?.stamp, run: () => d && setMode(d, "orig") },
        { label: t("Copiar citação", "Copy Citation"), sep: true, disabled: !d, run: () => d && void copy(`${d.rec.title}. ${d.rec.source ?? ""}${d.rec.date ? `, ${d.rec.date.slice(0, 10)}` : ""}. ${d.rec.url}${d.a ? ` (SHA-256 ${d.a.sha256.slice(0, 16)})` : ""}`, t("Citação copiada", "Citation copied")) },
        { label: t("Copiar link", "Copy Link"), disabled: !d || pseudo(d.rec.url), run: () => d && void copy(d.rec.url, t("Link copiado", "Link copied")) },
        { label: t("Copiar parágrafo ativo", "Copy Active Paragraph"), disabled: !d?.a?.blocks.length, run: () => d?.a && void copy(d.a.blocks[d.active].text, t("Parágrafo copiado", "Paragraph copied")) },
        { label: t("Buscar isto no DS", "Search this in DS"), disabled: !d?.q, run: () => d && v.run(`DS ${d.q}`) },
        { label: t("Abrir na fonte ↗", "Open at source ↗"), disabled: !d || (pseudo(d.rec.url) && !d.a?.web), run: () => d && openSource(d) },
      ];
    }
    function setMode(d: Doc, m: "text" | "orig") { d.mode = m; stopAudio(); drawBody(); paintTools(); }
    function shareMenu(): MenuItem[] {
      const d = cur(), list = d ? anns(d) : [], none = !list.length;
      if (!d) return [];
      return [
        { label: t("Copiar anotações (texto)", "Copy Annotations (text)"), disabled: none, run: () => void copy(annotationsText(d.rec, list, en()), t("Anotações copiadas", "Annotations copied")) },
        { label: t("Copiar em JSON", "Copy as JSON"), disabled: none, run: () => void copy(JSON.stringify({ document: d.rec, annotations: list }, null, 2), t("JSON copiado", "JSON copied")) },
        { label: t("Baixar texto (.txt)", "Download text (.txt)"), sep: true, disabled: none, run: () => saveBlob(new Blob([annotationsText(d.rec, list, en())], { type: "text/plain;charset=utf-8" }), `${fileName(d.rec.title)}_annotations.txt`) },
        { label: t("Baixar planilha (.csv)", "Download sheet (.csv)"), disabled: none, run: () => annCsv(d) },
        { label: t("Baixar JSON", "Download JSON"), disabled: none, run: () => annJson(d) },
        ...(none ? [{ label: t("Sem anotações neste documento", "No annotations on this document"), disabled: true, sep: true, run: () => {} }] : []),
      ];
    }
    const annCsv = (d: Doc) => downloadCsv({ name: `${fileName(d.rec.title)}_annotations`, header: ANN_HEADER, rows: annotationRows(d.rec, anns(d)) }, meta(d));
    const annJson = (d: Doc) => saveBlob(new Blob([JSON.stringify({ document: d.rec, annotations: anns(d) }, null, 2)], { type: "application/json" }), `${fileName(d.rec.title)}_annotations.json`);
    const meta = (d: Doc) => [d.rec.title, `${d.rec.source ?? ""} ${d.rec.date ?? ""}`.trim(), d.rec.url, `SHA-256 ${sha(d)}`];
    function downloadMenu(): MenuItem[] {
      const d = cur(), list = d ? anns(d) : [];
      if (!d?.a) return [{ label: t("Documento ainda não carregado", "Document not loaded yet"), disabled: true, run: () => {} }];
      const stamp = d.a.stamp;
      return [
        { label: stamp ? t(`Original (${stamp.kind.toUpperCase()}, ${num(stamp.size / 1024, 0)} KB)`, `Original (${stamp.kind.toUpperCase()}, ${num(stamp.size / 1024, 0)} KB)`) : t("Original (não há arquivo)", "Original (no file)"), disabled: !stamp, run: async () => {
          try {
            const r = await fetch(`${API_BASE}/api/doc/raw/${stamp!.sha256}.${stamp!.kind}`, { signal: v.signal });
            if (!r.ok) throw new Error(`HTTP ${r.status}`);
            saveBlob(await r.blob(), `${fileName(d.rec.title)}_${stamp!.sha256.slice(0, 8)}.${stamp!.kind}`);
          } catch (e) {
            toast(errText(e));
          }
        } },
        { label: t("Texto (.txt)", "Text (.txt)"), disabled: !d.a.blocks.length, run: () => saveBlob(new Blob([plainText(d)], { type: "text/plain;charset=utf-8" }), `${fileName(d.rec.title)}.txt`) },
        { label: t("Anotações (.json)", "Annotations (.json)"), sep: true, disabled: !list.length, run: () => annJson(d) },
        { label: t("Anotações (.csv)", "Annotations (.csv)"), disabled: !list.length, run: () => annCsv(d) },
      ];
    }
    const plainText = (d: Doc) => [...meta(d), "", ...d.a!.blocks.map((b, i) => {
      const head = b.speaker && b.speaker !== d.a!.blocks[i - 1]?.speaker ? `\n[${b.speaker}${b.role ? `, ${b.role}` : ""}]\n` : "";
      return `${head}${b.rows ? b.rows.map((r) => r.join("\t")).join("\n") : b.text}${d.tr.get(b.id) ? `\n  > ${d.tr.get(b.id)}` : ""}\n`;
    })].join("\n");
    function excelMenu(): MenuItem[] {
      const d = cur(), tables = d?.a?.blocks.filter((b) => b.rows && b.rows.length > 1) ?? [];
      return [
        { label: t("Parágrafos (CSV)", "Paragraphs (CSV)"), disabled: !d?.a?.blocks.length, run: () => d && downloadCsv(paragraphsCsv(d), meta(d)) },
        { label: t(`Ocorrências da busca (${d?.matches.length ?? 0}) (CSV)`, `Search matches (${d?.matches.length ?? 0}) (CSV)`), disabled: !d?.matches.length, run: () => d && downloadCsv({ name: `${fileName(d.rec.title)}_matches`, header: ["n", "page", "speaker", "paragraph", "match", "text"],
          rows: d.matches.map((m, i) => { const b = d.a!.blocks[m.b]; return [i + 1, b.page ?? "", b.speaker ?? "", m.b + 1, b.text.slice(m.s, m.e), b.text]; }) }, [...meta(d), `query: ${d.q}`]) },
        { label: t(`Tabelas (${tables.length}) (CSV)`, `Tables (${tables.length}) (CSV)`), disabled: !tables.length, run: () => {
          if (!d) return;
          const w = Math.max(...tables.flatMap((b) => b.rows!.map((r) => r.length)));
          downloadCsv({ name: `${fileName(d.rec.title)}_tables`, header: ["table", "page", ...Array.from({ length: w }, (_, i) => `c${i + 1}`)], rows: tables.flatMap((b, k) => b.rows!.map((r) => [k + 1, b.page ?? "", ...r])) }, meta(d));
        } },
      ];
    }
    const paragraphsCsv = (d: Doc) => ({ name: `docv_${fileName(d.rec.title)}`, header: ["paragraph", "page", "speaker", "role", "section", "text", "translation"],
      rows: d.a!.blocks.map((b, i) => [i + 1, b.page ?? "", b.speaker ?? "", b.role ?? "", b.section ?? "", b.text, d.tr.get(b.id) ?? ""]) });

    function printMenu(): MenuItem[] {
      const d = cur(), sel = readSelection().length ? readSelection() : lastSel;
      return [
        { label: t("Documento", "Document"), disabled: !d?.a, run: () => d && printDoc(d, false) },
        { label: t("Com anotações", "With annotations"), disabled: !d?.a?.blocks.length || !anns(d).length, run: () => d && printDoc(d, true) },
        { label: t("Trecho selecionado", "Selected passage"), disabled: !sel.length, run: () => d && printDoc(d, false, sel.map((r) => r.b)) },
      ];
    }
    function printDoc(d: Doc, withAnns: boolean, only?: number[]) {
      const esc = (s: string) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);
      const frame = el("iframe", { class: "dv-print", "aria-hidden": "true" }) as HTMLIFrameElement;
      const done = () => setTimeout(() => frame.remove(), 1000);
      const go = () => { const w = frame.contentWindow!; w.addEventListener("afterprint", done); w.focus(); w.print(); setTimeout(done, 120_000); };
      if (d.mode === "orig" && d.a?.stamp?.kind === "pdf" && !only) { // the PDF itself, through a same-origin blob
        fetch(`${API_BASE}/api/doc/raw/${d.a.stamp.sha256}.pdf`).then((r) => r.blob()).then((b) => { frame.src = URL.createObjectURL(b); frame.onload = go; document.body.append(frame); }, (e) => toast(errText(e)));
        return;
      }
      const list = withAnns ? live(d) : [];
      const body = d.a!.blocks.map((b, i) => {
        if (only && !only.includes(i)) return "";
        const sp = b.speaker && (only || b.speaker !== d.a!.blocks[i - 1]?.speaker) ? `<p class="sp">${esc(b.speaker)}${b.role ? ` <i>${esc(b.role)}</i>` : ""}</p>` : "";
        const marks: Mark[] = list.filter((a) => a.kind === "hl" && a.block === b.id).map((a) => ({ s: a.start, e: a.end, cls: "hl" }));
        const txt = b.rows ? `<table>${b.rows.map((r) => `<tr>${r.map((c) => `<td>${esc(c)}</td>`).join("")}</tr>`).join("")}</table>`
          : `<${b.h ? "h3" : "p"}>${pieces(b.text, marks).map((p) => (p.cls.length ? `<mark>${esc(p.t)}</mark>` : esc(p.t))).join("")}</${b.h ? "h3" : "p"}>`;
        const tr = d.tr.get(b.id);
        return `${sp}${txt}${tr ? `<p class="tr">${esc(tr)}</p>` : ""}${list.filter((a) => a.kind === "note" && a.block === b.id).map((a) => `<p class="note">${esc(a.text ?? "")} — ${esc(dateTime(a.at))}</p>`).join("")}`;
      }).join("\n");
      frame.srcdoc = `<!doctype html><html><head><meta charset="utf-8"><title>${esc(d.rec.title)}</title><style>body{font:11pt/1.5 Georgia,serif;margin:18mm}h1{font-size:16pt;margin:0 0 4pt}.meta{font-size:8pt;border-bottom:1px solid;padding-bottom:6pt;margin-bottom:10pt}
h3{font-size:12pt}table{border-collapse:collapse;font-size:8.5pt}td{border:1px solid;padding:1pt 4pt}.sp{font-weight:bold;margin:8pt 0 0}.tr{font-style:italic;margin-left:12pt}.note{border-left:3px solid;padding-left:6pt;font-size:9pt}</style></head>
<body><h1>${esc(d.rec.title)}</h1><div class="meta">${meta(d).slice(1).map(esc).join("<br>")}</div>${body}</body></html>`;
      frame.onload = go;
      document.body.append(frame);
    }

    // ---- translation (the user's Anthropic key; docsearch.translate)
    function translateMenu(): MenuItem[] {
      const d = cur();
      if (!d?.a?.blocks.length) return [{ label: t("Sem texto para traduzir", "No text to translate"), disabled: true, run: () => {} }];
      return [
        { label: t("Para português", "To Portuguese"), checked: d.trLang === "pt", run: () => void translate(d, "pt") },
        { label: t("Para inglês", "To English"), checked: d.trLang === "en", run: () => void translate(d, "en") },
        { label: t("Parar", "Stop"), sep: true, disabled: !d.trBusy, run: () => { d.trBusy = false; } },
        { label: t("Só o original", "Original only"), disabled: !d.trLang, run: () => { d.trBusy = false; d.trLang = ""; d.tr.clear(); stopAudio(); drawBody(); paintTools(); } },
      ];
    }
    async function translate(d: Doc, lang: "pt" | "en") {
      if (d.trBusy) return;
      try {
        const st = await api("/api/ai/status", { signal: v.signal });
        if (!st.key) {
          docDialog(v, t("Traduzir", "Translate"), [needsKeyCard("anthropic", "Anthropic (Claude)", { run: (c) => v.run(c), why: t("A tradução usa a sua chave da Anthropic; custo por uso.", "Translation uses your Anthropic key; pay per use.") })]);
          return;
        }
        if (st.consent && st.consent.given === false) {
          const { consentLine } = await import("./ai");
          docDialog(v, t("Traduzir", "Translate"), [consentLine()]);
          return;
        }
        const ids = d.a!.blocks.filter((b) => !b.rows).map((b) => b.id);
        const first = visibleIds(d);
        const queue = [...new Set([...first, ...ids])];
        const est = { pending: 0, chars: 0, est_usd: 0, model: "", items: {} as Record<string, string> };
        for (let i = 0; i < queue.length; i += 400) {
          const e = await post("/api/docsearch/translate", { url: d.rec.url, ids: queue.slice(i, i + 400), lang, estimate: true });
          Object.assign(est, { pending: est.pending + e.pending, chars: est.chars + e.chars, est_usd: est.est_usd + e.est_usd, model: e.model, items: { ...est.items, ...e.items } });
        }
        if (est.pending && !(await ask(t("Traduzir", "Translate"), t(`Traduzir ${est.pending} parágrafos (${num(est.chars, 0)} caracteres) com ${est.model}: cerca de US$ ${num(est.est_usd, 4)}. Os textos vão para a Anthropic.`,
          `Translate ${est.pending} paragraphs (${num(est.chars, 0)} characters) with ${est.model}: about US$ ${num(est.est_usd, 4)}. The text is sent to Anthropic.`), t("Traduzir", "Translate")))) return;
        if (d.trLang !== lang) d.tr.clear();
        d.trLang = lang;
        d.trBusy = true;
        paintTools();
        const put = (m: Record<string, string>) => { for (const [k, x] of Object.entries(m)) { d.tr.set(k, x); if (d === cur()) paintExtras(blockIx(d, k)); } };
        put(est.items);
        let cost = 0, left = queue.filter((i) => !d.tr.has(i));
        while (left.length && d.trBusy && !v.signal.aborted && docs.get(d.rec.key) === d) {
          const r = await post("/api/docsearch/translate", { url: d.rec.url, ids: left.slice(0, 60), lang });
          const before = d.tr.size;
          put(r.items ?? {});
          cost += r.cost ?? 0;
          const asked = new Set(left.slice(0, 60));
          left = left.filter((i) => !d.tr.has(i) && !(asked.has(i) && r.pending === 0));
          if (d === cur()) paintNote(d, t(`traduzindo… ${d.tr.size} de ${queue.length}`, `translating… ${d.tr.size} of ${queue.length}`));
          if (d.tr.size === before) break;
        }
        if (d === cur()) paintNote(d, t(`Tradução por IA (${est.model}), US$ ${num(cost, 4)}: confira com o original.`, `AI translation (${est.model}), US$ ${num(cost, 4)}: check against the original.`));
      } catch (e) {
        if (!v.signal.aborted) toast(errText(e));
      }
      d.trBusy = false;
      if (!v.signal.aborted) paintTools();
    }
    const ask = (title: string, text: string, ok: string) => new Promise<boolean>((done) => {
      const dlg = docDialog(v, title, [el("div", {}, text)], [{ label: t("Cancelar", "Cancel"), run: () => done(false) }, { label: ok, primary: true, run: () => done(true) }]);
      const gone = new MutationObserver(() => { if (!dlg.body.isConnected) { gone.disconnect(); done(false); } });
      gone.observe(document.body, { childList: true });
    });
    const visibleIds = (d: Doc): string[] => {
      const r = paper.scroll?.getBoundingClientRect();
      if (!r) return [];
      return d.a!.blocks.filter((b, i) => { const n = paper.nodes[i]?.getBoundingClientRect(); return !b.rows && !!n && n.bottom > r.top && n.top < r.bottom; }).map((b) => b.id);
    };

    // ---- dialogs
    function settingsDialog() {
      const font = select(String(prefs.font), [["12", "12"], ["13.5", "13.5"], ["15", "15"], ["17", "17"], ["20", "20"]]);
      const mode = select(prefs.mode, [["text", t("Texto", "Text")], ["orig", t("Original", "Original")]]);
      const voice = select(prefs.voice, [["", t("Automática (pelo idioma)", "Automatic (by language)")], ...voices.map((x): [string, string] => [x.name, `${x.name} (${x.lang})`])]);
      const speed = select(String(prefs.speed), SPEEDS.map((s) => [String(s), `${s}x`]));
      const color = select(prefs.color, COLORS.map(([k, p, e]) => [k, t(p, e)]));
      const sync = check(t("Sincronizar texto com a leitura", "Sync text with the reading"), prefs.sync);
      docDialog(v, t("Configurações do visualizador", "Viewer settings"), [field(t("Tamanho da letra", "Font size"), font), field(t("Abrir em", "Open in"), mode), field(t("Voz", "Voice"), voice, voices.length ? undefined : t("nenhuma voz instalada no sistema", "no voice installed on this system")),
        field(t("Velocidade", "Speed"), speed), field(t("Cor do destaque", "Highlight colour"), color), sync.row], [{ label: t("Salvar", "Save"), primary: true, run: () => {
        Object.assign(prefs, { font: Number(font.value), mode: mode.value, voice: voice.value, speed: Number(speed.value), color: color.value, sync: sync.box.checked });
        storePrefs();
        restart();
        paintZoom();
        paintAudio();
      } }]);
    }
    function openDialog() {
      const url = input("", { placeholder: "https://www.sec.gov/… · https://www.rad.cvm.gov.br/…" });
      const sec = input(secList?.sec ?? "", { placeholder: t("ticker: NVDA US, PETR4", "ticker: NVDA US, PETR4") });
      const list = el("div", { class: "dd-list", hidden: true });
      const d = docDialog(v, t("Abrir documento", "Open document"), [
        field(t("Endereço", "Address"), url, t("SEC, CVM, Banco Central, Fed, BCE, BoE, BoJ", "SEC, CVM, Banco Central, Fed, ECB, BoE, BoJ")),
        el("div", { class: "dd-row" }, el("button", { type: "button", class: "bb-modal-btn primary", onclick: () => {
          const u = url.value.trim();
          if (!readable(u)) return d.error(t("Só documentos da SEC, CVM, Banco Central, Fed, BCE, BoE ou BoJ abrem aqui", "Only SEC, CVM, Banco Central, Fed, ECB, BoE or BoJ documents open here"));
          d.close();
          openRef({ url: u, title: u.split("/").pop() || u });
        } }, t("Abrir", "Open"))),
        field(t("Ativo", "Security"), sec),
        el("div", { class: "dd-row" },
          el("button", { type: "button", class: "bb-modal-btn", onclick: () => void fillList("docs") }, t("Últimos arquivamentos", "Latest filings")),
          el("button", { type: "button", class: "bb-modal-btn", onclick: () => void fillList("call") }, t("Transcrições (SEC)", "Transcripts (SEC)")),
          el("button", { type: "button", class: "bb-modal-btn", onclick: () => void fillList("press") }, t("Releases de resultados", "Earnings releases"))),
        list, el("div", { class: "dd-row" }, el("button", { type: "button", class: "bb-modal-btn", onclick: () => { d.close(); v.run("DS"); } }, t("Buscar no DS", "Search in DS")))]);
      const fillList = async (kind: "docs" | "call" | "press") => {
        const s = secId(sec.value);
        if (!s) return d.error(t("Digite um ticker (NVDA US ou PETR4)", "Type a ticker (NVDA US or PETR4)"));
        d.error("");
        list.hidden = false;
        list.replaceChildren(el("div", { class: "dd-note" }, t("carregando…", "loading…")));
        try {
          const rows = await securityDocs(s, kind);
          list.replaceChildren(...(rows.length ? rows.map((r) => el("button", { type: "button", class: "dd-item", onclick: () => { d.close(); openRef(r); } }, el("span", {}, r.title), el("span", { class: "dd-sub" }, `${r.form ?? ""} ${fmtDate(r.date)}`)))
            : [el("div", { class: "dd-note" }, t("nada encontrado", "nothing found"))]));
        } catch (e) {
          list.replaceChildren(el("div", { class: "dd-note down" }, errText(e)));
        }
      };
    }
    const secId = (raw: string): string => {
      const x = raw.trim().toUpperCase().replace(/\s+(EQUITY|EQ)$/, "").replace(/\s+US$/, ".US").replace(/\s+(BZ|BR)$/, "");
      return /^[A-Z][A-Z.-]{0,6}(\.US)?$/.test(x) ? (x.endsWith(".US") ? x : `${x}.US`) : /^[A-Z]{4}\d{1,2}[A-Z]?$/.test(x) ? x : "";
    };
    async function securityDocs(sec: string, kind: "docs" | "call" | "press"): Promise<DocRef[]> {
      if (kind === "docs") {
        const r = await api(`/api/docs/${encodeURIComponent(sec)}`, { signal: v.signal });
        return (r.items as any[]).filter((x) => x.link && readable(x.link)).slice(0, 60).map((x) => ({ url: x.link, title: `${sec.replace(/\.US$/, " US")}: ${x.subject || x.type || x.category}`, source: sec.endsWith(".US") ? "SEC EDGAR" : "CVM",
          date: x.delivered, form: x.category, lang: sec.endsWith(".US") ? "en" : "pt", tickers: [sec] }));
      }
      const r = await api(`/api/docsearch?${qs({ sec, doctype: kind, sort: "date", on: "sec,cvm" })}`, { signal: v.signal, timeoutMs: 40_000 });
      const errs = (r.status as any[]).filter((s) => s.error);
      if (!r.items.length && errs.length) throw new Error(errs.map((s) => bilingual(s.error)).join(" · "));
      return (r.items as any[]).filter((x) => x.url && readable(x.url)).slice(0, 60).map((x) => ({ url: x.url, title: `${x.company}: ${(x.title || r.types[x.type]?.[en() ? 1 : 0] || x.form).replace(/[\u0002\u0003]/g, "")}`, source: x.source, date: x.date, form: x.form, type: x.type, lang: x.lang, tickers: x.tickers }));
    }
    async function loadSec(sec: string) {
      secList = { sec, items: [], error: "", busy: true, calls: null, callsBusy: false, callsErr: "" };
      draw();
      try {
        secList.items = await securityDocs(sec, "docs");
      } catch (e) {
        secList.error = errText(e);
      }
      secList.busy = false;
      if (!v.signal.aborted && !cur()) draw();
    }

    // ---------------------------------------------------------------- body
    const paper: { scroll: HTMLElement | null; sheet: HTMLElement | null; nodes: (HTMLElement | null)[]; txt: (HTMLElement | null)[]; gutter: HTMLElement | null; note: HTMLElement | null; frame: HTMLIFrameElement | null; doc: Doc | null } =
      { scroll: null, sheet: null, nodes: [], txt: [], gutter: null, note: null, frame: null, doc: null };
    let sideHost: HTMLElement | null = null;
    let audioHost: HTMLElement | null = null;

    function drawHeader() {
      const d = cur();
      fill(tabbar,
        (() => { const b: HTMLElement = el("button", { type: "button", class: "dv-histbtn", title: t("Histórico e favoritos", "History and bookmarks"), onclick: () => openMenu(b, historyMenu(), { plain: true }) }, "◷ ", t("Histórico", "History")); return b; })(),
        ...order.map((k) => { const x = docs.get(k)!; return el("div", { class: `dv-tab${k === active ? " on" : ""}`, role: "tab", "aria-selected": String(k === active), title: x.rec.title, onclick: () => k !== active && show(k), onauxclick: (e: MouseEvent) => { if (e.button === 1) closeTab(k); } },
          el("span", { class: "dv-tab-lbl" }, x.rec.title), el("button", { type: "button", class: "dv-tab-x", title: t("Fechar aba", "Close tab"), "aria-label": t("Fechar aba", "Close tab"), onclick: (e: Event) => { e.stopPropagation(); closeTab(k); } }, "×")); }),
        el("button", { type: "button", class: "dv-addtab", title: t("Abrir outro documento", "Open another document"), "aria-label": t("Abrir outro documento", "Open another document"), onclick: openDialog }, "+"));
      sbar.hidden = abar.hidden = compact || !d;
      if (document.activeElement !== sIn) sIn.value = d?.q ?? "";
      paintCount();
      paintTools();
    }
    function paintCount() { const d = cur(); sCnt.textContent = d ? (d.matches.length ? `${d.cur + 1}/${d.matches.length}` : "0/0") : ""; }
    function paintTools() {
      const d = cur(), has = !!d?.a?.blocks.length;
      fill(sideBtn, `${t("Barra lateral", "Sidebar")} ${sideOpen ? "«" : "»"}`);
      sideBtn.classList.toggle("on", sideOpen);
      const bm = !!d && isBookmarked(d.rec.key);
      fill(bmBtn, bm ? `★ ${t("Favorito", "Bookmarked")}` : `☆ ${t("Favoritar", "Bookmark")}`);
      bmBtn.title = bm ? t("Remover dos favoritos", "Remove bookmark") : t("Adicionar aos favoritos", "Bookmark");
      bmBtn.classList.toggle("on", bm);
      const why = d?.status === "loading" ? t("carregando…", "loading…") : bilingual(d?.a?.note ?? "") || t("sem texto extraído", "no extracted text");
      for (const b of [trBtn, noteBtn, hlBtn, hlMenu, clipBtn]) { b.disabled = !has; b.title = has ? b.getAttribute("aria-label") ?? "" : why; }
      for (const b of [printBtn, dlBtn, xlBtn]) b.disabled = !d?.a;
      trBtn.classList.toggle("on", !!d?.trLang);
      sIn.disabled = !has;
      sIn.title = has ? "" : why;
      zoomLabel.textContent = zoom === "auto" ? t("Automático", "Automatic") : `${zoom}%`;
      if (d?.a) v.setExport(() => paragraphsCsv(d));
    }

    function draw() {
      drawHeader();
      drawBody();
    }

    function drawBody() {
      const d = cur();
      annCache = null;
      paper.scroll = paper.sheet = paper.gutter = paper.note = null;
      paper.frame = null;
      paper.nodes = [];
      paper.txt = [];
      paper.doc = null;
      sideHost = audioHost = null;
      lastSel = [];
      if (!d) return startPage();
      v.subtitle(d.rec.title);
      if (d.status === "loading" || d.status === "new") {
        v.body.replaceChildren(el("div", { class: "dv-wrap" }, el("div", { class: "skeleton dv-load", "aria-busy": "true" }, el("div"), el("div", { style: { width: "80%" } }), el("div", { style: { width: "60%" } }), el("div", { class: "slow" }, t(`Baixando e lendo o documento (${d.rec.source ?? ""})…`, `Downloading and reading the document (${d.rec.source ?? ""})…`)))));
        v.status({ source: d.rec.source, published: d.rec.date, base: t("carregando…", "loading…") });
        return;
      }
      if (d.status === "error") {
        v.body.replaceChildren(el("div", { class: "err", role: "alert" }, el("strong", {}, t("Não foi possível abrir o documento", "Could not open the document")), el("div", {}, d.error), el("div", { class: "dv-errbar" },
          el("button", { type: "button", class: "btn sm primary", onclick: () => void loadDoc(d) }, t("Tentar de novo", "Retry")), pseudo(d.rec.url) ? null : el("a", { class: "btn sm", href: d.rec.url, target: "_blank", rel: "noopener noreferrer" }, t("Abrir na fonte ↗", "Open at source ↗")))));
        v.status({ source: d.rec.source, published: d.rec.date, badge: "error", badgeText: t("erro", "error") });
        return;
      }
      const a = d.a!;
      paper.doc = d;
      const aside = sideOpen && !compact ? el("aside", { class: "dv-side" }) : null;
      sideHost = aside;
      const stage = el("div", { class: "dv-stage" });
      const stampBar = el("div", { class: "dv-ext-bar" },
        el("span", { class: `badge ${a.stamp?.changed ? "stale" : "fresh"}`, title: t("Bytes exatamente como baixados da fonte, guardados pelo hash", "Bytes exactly as downloaded from the source, stored by hash") }, a.stamp ? t("COMO ARQUIVADO", "AS FILED") : t("TEXTO", "TEXT")),
        el("span", { class: "dv-ext-meta" }, [a.source, d.rec.date ? `${t("data", "date")} ${fmtDate(d.rec.date)}` : "", a.stamp ? `${a.stamp.kind.toUpperCase()} · SHA-256 ${a.sha256.slice(0, 12)}` : "", a.stamp?.fetched_at || a.fetched_at ? `${t("obtido", "fetched")} ${dateTime(a.stamp?.fetched_at ?? a.fetched_at)}` : ""].filter(Boolean).join(" · ")),
        a.stamp?.changed ? el("span", { class: "down" }, t("a fonte mudou o arquivo desde a 1ª obtenção", "the source changed the file since the first fetch")) : null,
        el("span", { class: "dv-sp" }),
        a.blocks.length && a.stamp ? el("span", { class: "dv-modes" }, ...(["text", "orig"] as const).map((m) => el("button", { type: "button", class: `dv-gbtn${d.mode === m ? " on" : ""}`, "aria-pressed": String(d.mode === m), onclick: () => setMode(d, m) }, m === "text" ? t("Texto", "Text") : t("Original", "Original")))) : null);
      if (d.mode === "text" && a.blocks.length) {
        audioHost = el("div", { class: "dv-audio" });
        paper.note = el("div", { class: "dv-tr-note", hidden: true });
        paper.sheet = buildSheet(d);
        paper.scroll = el("div", { class: "dv-paper-scroll" }, paper.sheet);
        paper.gutter = el("div", { class: "dv-gutter", "aria-label": t("Marcadores", "Markers") });
        stage.append(stampBar, audioHost, el("div", { class: "dv-paper-frame" }, paper.scroll, paper.gutter));
      } else {
        const st = a.stamp;
        stage.append(stampBar);
        if (a.note) stage.append(el("div", { class: "dv-origwhy" }, bilingual(a.note)));
        if (st && ["pdf", "html", "txt", "xml"].includes(st.kind)) {
          paper.frame = el("iframe", { class: "dv-iframe", title: d.rec.title, ...(st.kind === "pdf" ? {} : { sandbox: "" }) }) as HTMLIFrameElement;
          stage.append(el("div", { class: "dv-ext-wrap" }, paper.frame));
        } else stage.append(el("div", { class: "empty" }, st ? t(`Arquivo ${st.kind.toUpperCase()}: use Baixar.`, `${st.kind.toUpperCase()} file: use Download.`) : t("Sem arquivo original.", "No original file.")));
      }
      v.body.replaceChildren(el("div", { class: "dv-wrap" }, aside, stage));
      paintZoom();
      paintSide();
      paintAudio();
      paintGutter();
      v.status({ source: a.source, event: a.published ?? null, published: d.rec.date, ingested: a.stamp?.fetched_at ?? a.fetched_at, base: `${a.blocks.length} ${t("parágrafos", "paragraphs")}${a.stamp ? ` · SHA-256 ${a.sha256.slice(0, 12)}` : ""}`,
        badge: a.stamp?.changed ? "stale" : "fresh", badgeText: a.stamp ? t("como arquivado", "as filed") : undefined });
    }

    const frameSrc = (d: Doc) => {
      const st = d.a!.stamp!;
      const base = `${API_BASE}/api/doc/raw/${st.sha256}.${st.kind}${st.kind === "html" ? `?${qs({ base: d.rec.url })}` : ""}`;
      const frag = st.kind === "pdf" ? [d.page ? `page=${d.page}` : "", zoom === "auto" ? "" : `zoom=${zoom}`].filter(Boolean).join("&") : "";
      return frag ? `${base}#${frag}` : base;
    };
    function paintZoom() {
      const d = cur();
      if (paper.sheet) paper.sheet.style.fontSize = `${(prefs.font * (zoom === "auto" ? 1 : zoom / 100)).toFixed(1)}px`;
      if (paper.frame && d?.a?.stamp) {
        const src = frameSrc(d);
        if (paper.frame.getAttribute("src") !== src) {
          if (d.a.stamp.kind === "pdf" && paper.frame.getAttribute("src")) { // the PDF viewer reads the fragment only when it loads
            const f = paper.frame.cloneNode(false) as HTMLIFrameElement;
            f.src = src;
            paper.frame.replaceWith(f);
            paper.frame = f;
          } else paper.frame.src = src;
        }
        if (d.a.stamp.kind !== "pdf") (paper.frame.style as any).zoom = zoom === "auto" ? "" : String(zoom / 100);
      }
    }

    // ---- the page
    function buildSheet(d: Doc): HTMLElement {
      const a = d.a!;
      const sheet = el("article", { class: "dv-paper", tabindex: "-1" },
        el("header", { class: "dv-paper-hd" }, el("h1", { class: "dv-paper-title" }, d.rec.title),
          el("div", { class: "dv-paper-meta" }, [d.rec.company, (d.rec.tickers ?? []).map((x) => x.replace(/\.US$/, " US")).join(", "), d.rec.form, a.source, d.rec.date ? fmtDate(d.rec.date) : ""].filter(Boolean).join(" · ")), paper.note));
      let page = 0;
      a.blocks.forEach((b, i) => {
        if (b.page && b.page !== page) {
          page = b.page;
          if (i) sheet.append(el("div", { class: "dv-pagemark" }, t(`Página ${page}`, `Page ${page}`)));
        }
        const txt = b.rows ? el("div", { class: "dv-para-txt dv-tblwrap" }) : el(b.h ? "h3" : "p", { class: `dv-para-txt${b.h ? " h" : ""}` });
        const turn = b.speaker && b.speaker !== a.blocks[i - 1]?.speaker;
        const node = el("div", { class: `dv-para${i === d.active ? " active" : ""}${b.section === "question" ? " q" : ""}`, "data-i": i },
          turn ? el("div", { class: "dv-para-hd" }, el("span", { class: "dv-para-sp" }, b.speaker!), b.role ? el("span", { class: "dv-para-role" }, b.role) : null, b.section && b.section !== "operator" ? el("span", { class: "dv-para-tm" }, sectionName(b.section)) : null) : null,
          txt, el("div", { class: "dv-extras" }));
        paper.nodes[i] = node;
        paper.txt[i] = txt;
        sheet.append(node);
      });
      if (a.blocks.length >= 6000) sheet.append(el("div", { class: "dv-pagemark" }, t("Texto cortado em 6.000 parágrafos: veja o original.", "Text cut at 6,000 paragraphs: see the original.")));
      sheet.addEventListener("click", (e) => {
        const n = (e.target as HTMLElement).closest<HTMLElement>(".dv-para");
        if (!n || window.getSelection()?.isCollapsed === false || (e.target as HTMLElement).closest("button, textarea")) return;
        setActive(d, Number(n.dataset.i));
        if (audio.playing) speak(d, d.active);
        else { audio.block = d.active; audio.chunk = 0; tickClock(); }
      });
      sheet.addEventListener("mouseup", () => setTimeout(() => { if (!v.signal.aborted) lastSel = readSelection(); }, 0));
      queueMicrotask(() => { if (paper.doc === d) a.blocks.forEach((_, i) => { paintBlock(i); paintExtras(i); }); });
      return sheet;
    }
    const sectionName = (s: string) => ({ prepared: t("comentários preparados", "prepared remarks"), question: t("pergunta", "question"), answer: t("resposta", "answer"), operator: "" })[s] ?? "";
    const byBlock = { doc: null as Doc | null, matches: null as Match[] | null, map: new Map<number, { s: number; e: number; n: number }[]>() };
    function matchesIn(d: Doc, i: number) {
      if (byBlock.doc !== d || byBlock.matches !== d.matches) {
        byBlock.doc = d;
        byBlock.matches = d.matches;
        byBlock.map = new Map();
        d.matches.forEach((m, n) => { const l = byBlock.map.get(m.b) ?? []; l.push({ s: m.s, e: m.e, n }); byBlock.map.set(m.b, l); });
      }
      return byBlock.map.get(i) ?? [];
    }
    let annCache: { key: string; list: Annotation[]; at: number } | null = null;
    const liveCached = (d: Doc) => { if (!annCache || annCache.key !== d.rec.key + sha(d) || Date.now() - annCache.at > 200) annCache = { key: d.rec.key + sha(d), list: live(d), at: Date.now() }; return annCache.list; };
    function paintBlock(i: number) {
      const d = paper.doc, host = paper.txt[i];
      if (!d?.a || !host) return;
      const b = d.a.blocks[i];
      const mine = liveCached(d).filter((x) => x.block === b.id);
      paper.nodes[i]!.classList.toggle("user-hl", b.rows ? mine.some((x) => x.kind === "hl") : false);
      if (b.rows) {
        const hit = matchesIn(d, i).length > 0;
        paper.nodes[i]!.classList.toggle("hit", hit);
        if (!host.childElementCount) host.append(el("table", { class: "dv-tbl" }, ...b.rows.map((r) => el("tr", {}, ...r.map((c) => el("td", { class: /^[(−-]?[$€£R]*\s?[\d.,]+[)%]*$/.test(c) ? "n" : "" }, c))))));
        return;
      }
      const ranges: Mark[] = [...mine.filter((x) => x.kind === "hl").map((x) => ({ s: x.start, e: x.end, cls: `dv-hl ${x.color ?? "y"}`, id: x.id })),
        ...mine.filter((x) => x.kind === "note").map((x) => ({ s: x.start, e: x.end, cls: "dv-noted", id: x.id })),
        ...matchesIn(d, i).map((m) => ({ s: m.s, e: m.e, cls: `dv-mark${m.n === d.cur ? " cur" : ""}` })),
        ...(audio.word?.b === i ? [{ s: audio.word.s, e: audio.word.e, cls: "dv-word" }] : [])];
      if (!ranges.length) { if (host.childNodes.length !== 1 || host.firstChild?.nodeType !== 3) host.textContent = b.text; return; }
      host.replaceChildren(...pieces(b.text, ranges).map((p) => (p.cls.length ? el("mark", { class: p.cls.join(" "), title: p.cls.some((c) => c === "dv-noted") ? mine.find((x) => x.id === p.id)?.text ?? null : null }, p.t) : p.t)));
    }
    /** Under a paragraph: its translation, its comments and the comment being written (kept while other parts repaint). */
    function paintExtras(i: number) {
      const d = paper.doc, host = paper.nodes[i]?.querySelector<HTMLElement>(".dv-extras");
      if (!d?.a || !host) return;
      const b = d.a.blocks[i], tr = d.trLang ? d.tr.get(b.id) : undefined;
      const notes = liveCached(d).filter((x) => x.kind === "note" && x.block === b.id);
      const draft = d.draft?.block === i ? d.draft : null;
      const typing = host.contains(document.activeElement) ? (document.activeElement as HTMLTextAreaElement).selectionStart : null;
      if (!tr && !notes.length && !draft && !host.childNodes.length) return;
      const ta = draft ? el("textarea", { class: "dv-cin", rows: "2", placeholder: t("Escreva e pressione Enter (Shift+Enter quebra a linha, Esc cancela)", "Write and press Enter (Shift+Enter for a line break, Esc cancels)") }) as HTMLTextAreaElement : null;
      if (ta && draft) {
        ta.value = draft.text;
        ta.addEventListener("input", () => { draft.text = ta.value; });
        ta.addEventListener("keydown", (e) => {
          e.stopPropagation();
          if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            if (!ta.value.trim()) return;
            const item = make(d, "note", { b: i, s: draft.s, e: draft.e }, { text: ta.value.trim() });
            d.draft = null;
            annCache = null;
            putAnns(d, [...anns(d), item], [i]);
            paintExtras(i);
            clearSel();
            toast(t("Comentário salvo", "Comment saved"));
          } else if (e.key === "Escape") { d.draft = null; paintExtras(i); }
        });
      }
      fill(host, tr ? el("p", { class: "dv-tr", lang: d.trLang }, tr) : null,
        ...notes.map((c) => el("div", { class: "dv-comment-box" }, el("b", {}, `${dateTime(c.at)} `), c.quote.length < b.text.length ? el("i", {}, `“${c.quote.slice(0, 80)}${c.quote.length > 80 ? "…" : ""}” `) : null, c.text ?? "",
          el("button", { type: "button", class: "dv-x", title: t("Apagar comentário", "Delete comment"), "aria-label": t("Apagar comentário", "Delete comment"), onclick: () => removeAnn(d, c.id) }, "×"))),
        ta ? el("div", { class: "dv-comment-edit" }, ta) : null);
      if (ta && typing !== null) { ta.focus({ preventScroll: true }); ta.setSelectionRange(typing, typing); }
    }
    function paintNote(d: Doc, text: string) { if (paper.doc === d && paper.note) { paper.note.hidden = !text; paper.note.textContent = text; } }

    function setActive(d: Doc, i: number) {
      if (i === d.active) return;
      paper.nodes[d.active]?.classList.remove("active");
      d.active = i;
      paper.nodes[i]?.classList.add("active");
      sideHost?.querySelectorAll<HTMLElement>("[data-go]").forEach((n) => n.classList.toggle("on", Number(n.dataset.go) === i));
    }
    function scrollTo(i: number, now = false) {
      const n = paper.nodes[i];
      if (!n || !paper.scroll) return;
      const put = () => {
        const mark = n.querySelector<HTMLElement>("mark.cur") ?? n;
        const r = mark.getBoundingClientRect(), box = paper.scroll!.getBoundingClientRect();
        paper.scroll!.scrollBy({ top: r.top - box.top - box.height * 0.32, behavior: now ? "auto" : "smooth" });
      };
      requestAnimationFrame(() => { put(); if (now) requestAnimationFrame(put); }); // twice: the blocks above take their height when shown
    }
    function goMatch(step: number, scroll = true) {
      const d = cur();
      if (!d?.matches.length) return;
      const old = d.matches[d.cur]?.b;
      d.cur = (d.cur + step + d.matches.length) % d.matches.length;
      const m = d.matches[d.cur];
      if (d.mode === "orig") { // the original cannot be searched from here: its page, or the text
        const p = d.a!.blocks[m.b].page;
        if (d.a!.stamp?.kind === "pdf" && p) { d.page = p; paintZoom(); } else { d.mode = "text"; drawBody(); paintTools(); }
      }
      setActive(d, m.b);
      if (old !== undefined) paintBlock(old);
      paintBlock(m.b);
      paintCount();
      paintGutter();
      if (scroll || step === 0) scrollTo(m.b);
    }
    function refreshMatches(d: Doc) {
      paintCount();
      if (paper.doc === d) d.a!.blocks.forEach((_, i) => paintBlock(i));
      paintGutter();
      paintSide();
    }
    function paintGutter() {
      const d = paper.doc, g = paper.gutter;
      if (!d?.a || !g) return;
      const c = cumul(d), all = Math.max(1, c[d.a.blocks.length]);
      const at = (i: number) => `${Math.min(99, Math.max(0.5, ((c[i] + (c[i + 1] - c[i]) / 2) / all) * 100))}%`;
      const ticks: HTMLElement[] = [];
      const step = Math.ceil(d.matches.length / 400);
      d.matches.forEach((m, n) => {
        if (n % step && n !== d.cur) return;
        ticks.push(el("button", { type: "button", class: `dv-gtick${n === d.cur ? " cur" : ""}`, style: { top: at(m.b) }, title: `${t("Ocorrência", "Match")} ${n + 1}/${d.matches.length}`, "aria-label": `${t("Ocorrência", "Match")} ${n + 1}`, onclick: () => goMatch(n - d.cur) }));
      });
      for (const x of live(d)) {
        const i = blockIx(d, x.block);
        if (i >= 0 && x.kind !== "clip") ticks.push(el("button", { type: "button", class: `dv-gtick hl${x.kind === "note" ? " note" : ""}`, style: { top: at(i) }, title: x.kind === "note" ? x.text ?? "" : x.quote.slice(0, 80), onclick: () => { setActive(d, i); scrollTo(i); } }));
      }
      g.replaceChildren(...ticks);
    }

    // ---- audio bar
    let clockEl: HTMLElement | null = null, scrub: HTMLInputElement | null = null, playBtn: HTMLButtonElement | null = null;
    function tickClock() {
      const d = paper.doc;
      if (!d || !clockEl || !scrub) return;
      const now = elapsed(d);
      clockEl.textContent = `≈ ${clock(now)} / ${clock(total(d))}`;
      if (document.activeElement !== scrub || audio.playing) scrub.value = String(Math.round(now));
    }
    function paintAudio() {
      const d = paper.doc, host = audioHost;
      if (!d?.a || !host) return;
      if (!synth || (voicesAsked && !voices.length)) {
        fill(host, el("div", { class: "dv-arow dv-anone" }, !synth ? t("Leitura em voz alta indisponível: este ambiente não tem síntese de voz.", "Reading aloud unavailable: this environment has no speech synthesis.")
          : t("Leitura em voz alta indisponível: nenhuma voz instalada no Windows (Configurações → Hora e idioma → Fala).", "Reading aloud unavailable: no voice installed in Windows (Settings → Time & language → Speech).")));
        clockEl = scrub = playBtn = null;
        return;
      }
      if (!playBtn || !host.contains(playBtn)) {
        playBtn = btn([], "", playPause, "dv-aplay");
        scrub = el("input", { type: "range", class: "dv-ascrub", min: "0", max: "1", step: "1", value: "0", "aria-label": t("Posição da leitura", "Reading position") }) as HTMLInputElement;
        const seek = () => {
          const x = Number(scrub!.value) / perSec(), c = cumul(d);
          let i = 0;
          while (i + 1 < d.a!.blocks.length && c[i + 1] <= x) i++;
          setActive(d, i);
          audio.block = i;
          audio.chunk = 0;
          audio.offset = 0;
          scrollTo(i);
          return i;
        };
        scrub.addEventListener("input", () => { seek(); clockEl!.textContent = `≈ ${clock(Number(scrub!.value))} / ${clock(total(d))}`; });
        scrub.addEventListener("change", () => { const i = seek(); if (audio.playing) speak(d, i); });
        const vol = el("input", { type: "range", class: "dv-avolr", min: "0", max: "1", step: "0.05", value: String(prefs.volume), "aria-label": t("Volume", "Volume") }) as HTMLInputElement;
        const mute: HTMLButtonElement = btn([audio.muted ? "🔇" : "🔊"], t("Silenciar", "Mute"), () => { audio.muted = !audio.muted; mute.textContent = audio.muted ? "🔇" : "🔊"; restart(); }, "dv-avol");
        vol.addEventListener("change", () => { prefs.volume = Number(vol.value); audio.muted = prefs.volume === 0; mute.textContent = audio.muted ? "🔇" : "🔊"; storePrefs(); restart(); });
        clockEl = el("span", { class: "dv-aclock", title: t("Tempo estimado pelo número de caracteres e pela velocidade", "Time estimated from the number of characters and the speed") });
        const speed: HTMLButtonElement = btn([`${prefs.speed}x`], t("Velocidade", "Speed"), () => openMenu(speed, SPEEDS.map((s) => ({ label: `${s}x`, checked: prefs.speed === s, run: () => { prefs.speed = s; speed.textContent = `${s}x`; storePrefs(); restart(); tickClock(); } })), { plain: true }), "dv-aspeed");
        fill(host, el("div", { class: "dv-atrack" }, scrub), el("div", { class: "dv-arow" }, playBtn, mute, vol, clockEl,
          el("span", { class: "dv-asyn", title: t("A voz do sistema lê o texto; não é a gravação da teleconferência", "The system voice reads the text; it is not the recording of the call") }, t("voz sintética", "synthetic voice")), el("span", { class: "dv-sp" }),
          el("label", { class: "dv-async" }, el("input", { type: "checkbox", checked: prefs.sync, onchange: (e: Event) => { prefs.sync = (e.target as HTMLInputElement).checked; storePrefs(); if (!prefs.sync) clearWord(); } }), ` ${t("Sincronizar texto com áudio", "Sync Text with Audio")}`), speed));
      }
      playBtn.textContent = audio.playing ? "❚❚" : "▶";
      playBtn.title = audio.playing ? t("Pausar", "Pause") : t("Ler a partir do parágrafo ativo", "Read from the active paragraph");
      scrub!.max = String(Math.max(1, Math.round(total(d))));
      tickClock();
    }

    // ---- sidebar
    function paintSide() {
      const d = cur(), host = sideHost;
      if (!host || !d?.a) return;
      const list = anns(d), keep = host.querySelector(".dv-slist")?.scrollTop ?? 0, was = host.dataset.side;
      host.dataset.side = side;
      const tab = (k: Side, label: string, n: number) => el("button", { type: "button", class: `dv-stab${side === k ? " on" : ""}`, role: "tab", "aria-selected": String(side === k), title: t(`tecla ${n}`, `key ${n}`), onclick: () => { side = k; paintSide(); } }, label);
      const body = el("div", { class: "dv-slist" }, ...(side === "home" ? homeRows(d) : side === "annotations" ? annRows(d) : side === "intelligence" ? intelRows(d) : searchRows(d)));
      fill(host, el("div", { class: "dv-stabs", role: "tablist" }, tab("home", t("Início", "Home"), 1), tab("annotations", `${t("Anotações", "Annotations")}${list.length ? ` (${list.length})` : ""}`, 2), tab("intelligence", t("Inteligência", "Intelligence"), 3), tab("search", t("Busca", "Search"), 4)), body);
      if (was === side) body.scrollTop = keep;
    }
    const sub = (label: string, n?: string | number) => el("div", { class: "dv-ssub" }, el("span", {}, `▾ ${label}`), n !== undefined ? el("span", { class: "dv-scount" }, String(n)) : null);
    const goto = (d: Doc, i: number) => () => {
      if (d.mode === "orig" && d.a!.blocks.length) {
        const p = d.a!.blocks[i].page;
        if (d.a!.stamp?.kind === "pdf" && p) { d.page = p; d.active = i; return paintZoom(); }
        d.mode = "text";
        drawBody();
        paintTools();
      }
      setActive(d, i);
      if (!audio.playing) { audio.block = i; audio.chunk = 0; audio.offset = 0; tickClock(); }
      scrollTo(i);
    };
    const where = (b: Block) => b.speaker ?? (b.page ? t(`Página ${b.page}`, `Page ${b.page}`) : "");

    function searchRows(d: Doc): HTMLElement[] {
      const label = d.a!.transcript ? t("Transcrição", "Transcript") : d.rec.form || t("Documento", "Document");
      if (!d.q.trim()) return [sub(label, d.a!.blocks.length), el("div", { class: "dv-sempty" }, t("Digite no campo âmbar para buscar neste documento.", "Type in the amber field to search this document."))];
      const ids = [...new Set(d.matches.map((m) => m.b))];
      if (!ids.length) return [sub(label, 0), el("div", { class: "dv-sempty" }, t("Nenhuma ocorrência neste documento.", "No matches in this document."))];
      const list = live(d);
      return [sub(label, d.matches.length), ...ids.slice(0, CARD_MAX).map((i) => {
        const b = d.a!.blocks[i], whole = list.find((x) => x.kind === "hl" && x.block === b.id && x.start === 0 && x.end === b.text.length);
        const ms = matchesIn(d, i);
        const a = b.text.length > 420 ? Math.max(0, ms[0].s - 140) : 0, z = b.text.length > 420 ? Math.min(b.text.length, a + 420) : b.text.length;
        return el("div", { class: `dv-card${i === d.active ? " on" : ""}`, "data-go": i, role: "button", tabindex: "0", onclick: goto(d, i), onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") goto(d, i)(); } },
          where(b) ? el("div", { class: "dv-card-meta" }, el("span", {}, where(b)), b.section ? el("span", {}, sectionName(b.section)) : null) : null,
          el("div", { class: "dv-card-txt" }, a ? "… " : null, ...pieces(b.text.slice(a, z), ms.filter((m) => m.s >= a && m.e <= z).map((m) => ({ s: m.s - a, e: m.e - a, cls: "x" }))).map((p) => (p.cls.length ? el("mark", { class: "dv-smark" }, p.t) : p.t)), z < b.text.length ? " …" : null),
          el("div", { class: "dv-card-acts" }, el("button", { type: "button", class: `dv-hlbtn${whole ? " on" : ""}`, onclick: (e: Event) => { e.stopPropagation(); withText((x) => highlight(x, [{ b: i, s: 0, e: b.text.length }])); } }, whole ? `✓ ${t("Destacado", "Highlighted")}` : `🖍 ${t("Destacar", "Highlight")}`)));
      }), ...(ids.length > CARD_MAX ? [el("div", { class: "dv-sempty" }, t(`+ ${ids.length - CARD_MAX} parágrafos: use ▲ ▼`, `${ids.length - CARD_MAX} more paragraphs: use ▲ ▼`))] : [])];
    }
    function homeRows(d: Doc): HTMLElement[] {
      const a = d.a!, rows = outline(a.blocks, !!a.transcript), st = a.stamp;
      const kv = (k: string, val: string, title?: string) => el("div", { class: "dv-intel-row" }, el("span", {}, k), el("b", { title: title ?? val }, val));
      const bm = bookmarks();
      return [sub(t("Documento", "Document")), el("div", { class: "dv-intel" }, kv(t("Fonte", "Source"), a.source), kv(t("Data", "Date"), d.rec.date ? fmtDate(d.rec.date) : "—"), d.rec.form ? kv(t("Tipo", "Type"), d.rec.form) : null,
          st ? kv("SHA-256", st.sha256.slice(0, 16), st.sha256) : null, st ? kv(t("Obtido", "Fetched"), dateTime(st.fetched_at)) : null, st?.checked_at ? kv(t("Conferido", "Checked"), dateTime(st.checked_at)) : null,
          st ? kv(t("Arquivo", "File"), `${st.kind.toUpperCase()} · ${num(st.size / 1024, 0)} KB`) : null),
        sub(a.transcript ? t("Falas", "Speakers") : t("Estrutura", "Outline"), rows.length),
        ...(rows.length ? rows.map((r) => el("div", { class: `dv-outline l${r.level}${r.i === d.active ? " on" : ""}`, "data-go": r.i, role: "button", tabindex: "0", title: r.sub ? `${r.label} · ${r.sub}` : r.label, onclick: goto(d, r.i), onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") goto(d, r.i)(); } },
          el("span", { class: "dv-olbl" }, r.label), r.sub ? el("span", { class: "dv-orole" }, r.sub) : null, a.blocks[r.i].page ? el("span", { class: "dv-otm" }, String(a.blocks[r.i].page)) : null)) : [el("div", { class: "dv-sempty" }, t("Este documento não tem títulos reconhecíveis.", "This document has no recognisable headings."))]),
        sub(t("Favoritos", "Bookmarks"), bm.length), ...(bm.length ? bm.map((x) => el("div", { class: "dv-outline", role: "button", tabindex: "0", title: x.title, onclick: () => openRef(x), onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") openRef(x); } }, el("span", { class: "dv-olbl" }, x.title), el("span", { class: "dv-otm" }, fmtDate(x.date)))) : [el("div", { class: "dv-sempty" }, t("Nenhum favorito.", "No bookmarks."))])];
    }
    let annFilter = "";
    function annRows(d: Doc): HTMLElement[] {
      const all = anns(d), now = sha(d);
      const f = el("input", { type: "text", class: "dv-annq", value: annFilter, placeholder: t("Filtrar anotações…", "Filter annotations…"), "aria-label": t("Filtrar anotações", "Filter annotations") }) as HTMLInputElement;
      f.addEventListener("keydown", (e) => e.stopPropagation());
      const host = el("div", {});
      const card = (a: Annotation) => {
        const i = a.sha === now ? blockIx(d, a.block) : -1;
        return el("div", { class: "dv-card", role: "button", tabindex: "0", onclick: () => i >= 0 && goto(d, i)(), onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter" && i >= 0) goto(d, i)(); } },
          el("div", { class: "dv-card-meta" }, el("span", {}, [a.speaker ?? (a.page ? t(`Página ${a.page}`, `Page ${a.page}`) : ""), dateTime(a.at)].filter(Boolean).join(" · ")),
            el("span", {}, el("button", { type: "button", class: "dv-hlbtn", title: t("Copiar", "Copy"), onclick: (e: Event) => { e.stopPropagation(); void copy(`“${a.quote}”${a.text ? `\n${a.text}` : ""}\n${d.rec.title} ${d.rec.url}`, t("Copiado", "Copied")); } }, "⧉"), " ",
              el("button", { type: "button", class: "dv-hlbtn", title: t("Apagar", "Delete"), "aria-label": t("Apagar", "Delete"), onclick: (e: Event) => { e.stopPropagation(); removeAnn(d, a.id); } }, "×"))),
          el("div", { class: `dv-card-txt${a.kind === "hl" ? ` hl ${a.color ?? "y"}` : ""}` }, a.quote), a.text ? el("div", { class: "dv-card-note" }, a.text) : null,
          a.sha !== now ? el("div", { class: "dv-sempty" }, t("de uma versão anterior do arquivo", "from an earlier version of the file")) : null);
      };
      const paint = () => {
        annFilter = f.value;
        const rows = all.filter((a) => textHas(`${a.quote} ${a.text ?? ""}`, annFilter));
        host.replaceChildren(...([["hl", t("Destaques", "Highlights")], ["note", t("Comentários", "Comments")], ["clip", t("Recortes", "Clips")]] as [AnnKind, string][]).flatMap(([k, label]) => {
          const part = rows.filter((a) => a.kind === k).sort((x, y) => y.at.localeCompare(x.at));
          return [sub(label, part.length), ...(part.length ? part.map(card) : [el("div", { class: "dv-sempty" }, "—")])];
        }));
      };
      f.addEventListener("input", paint);
      paint();
      return [f, host];
    }
    async function loadFacts(d: Doc) {
      if (d.facts || d.factsBusy) return;
      d.factsBusy = true;
      d.factsErr = "";
      try {
        d.facts = await api(`/api/docsearch/facts?${qs({ url: d.rec.url, form: d.rec.form, title: d.rec.title })}`, { signal: v.signal, timeoutMs: 60_000 });
      } catch (e) {
        if (!v.signal.aborted) d.factsErr = errText(e);
      }
      d.factsBusy = false;
      if (!v.signal.aborted && d === cur() && side === "intelligence") paintSide();
    }
    const aiSide = (d: Doc): HTMLElement => {
      if (d.ai) return d.ai;
      const pane = el("div", { class: "ai-side dv-aiside", hidden: true });
      const bar = el("div", { class: "dv-airow" });
      const st = d.a!.stamp;
      d.ai = el("div", { class: "dv-aibox" }, bar, pane);
      if (!st) bar.append(el("span", { class: "dv-sempty" }, t("Resumo por IA: só para documentos com arquivo.", "AI summary: only for documents with a file.")));
      else void import("./ai").then(({ docAiButtons }) => bar.append(...docAiButtons(st, d.rec.title, pane, (p) => {
        const i = d.a!.blocks.findIndex((b) => (b.page ?? 0) >= p);
        if (d.mode === "orig" || i < 0) { d.page = p; if (d.mode !== "orig" && i < 0 && d.a!.stamp) setMode(d, "orig"); else paintZoom(); } else goto(d, i)();
      })));
      return d.ai;
    };
    function intelRows(d: Doc): HTMLElement[] {
      void loadFacts(d);
      const f = d.facts, out: HTMLElement[] = [sub(t("IA (só ao clicar)", "AI (only on click)")), aiSide(d)];
      if (d.factsErr) return [...out, el("div", { class: "dv-sempty down" }, d.factsErr, " ", el("button", { type: "button", class: "dv-hlbtn", onclick: () => { d.factsErr = ""; paintSide(); } }, t("Tentar de novo", "Retry")))];
      if (!f) return [...out, el("div", { class: "dv-sempty" }, t("Lendo números, datas e tickers do texto…", "Reading figures, dates and tickers from the text…"))];
      const row = (label: string, val: Node | string, i?: number, title?: string) => el("div", { class: `dv-intel-row${i !== undefined && i >= 0 ? " go" : ""}`, title: title ?? null, role: i !== undefined ? "button" : null, tabindex: i !== undefined ? "0" : null, onclick: i !== undefined && i >= 0 ? goto(d, i) : undefined,
        onkeydown: i !== undefined && i >= 0 ? (e: KeyboardEvent) => { if (e.key === "Enter") goto(d, i)(); } : undefined }, el("span", {}, label), typeof val === "string" ? el("b", {}, val) : val);
      const find = (q: string) => () => { sIn.value = q; setQuery(d, q); side = "search"; refreshMatches(d); if (d.matches.length) goMatch(0); };
      const names: Record<string, [string, string]> = TOPICS;
      out.push(sub(t("Calculado do texto", "Computed from the text")), el("div", { class: "dv-intel" },
        row(t("Palavras", "Words"), num(f.words, 0)), f.pages ? row(t("Páginas", "Pages"), String(f.pages)) : null,
        f.tone?.net !== null && f.tone ? row(t("Tom (léxico)", "Tone (lexicon)"), el("b", { class: f.tone.net > 0.05 ? "up" : f.tone.net < -0.05 ? "down" : "" }, `${f.tone.net > 0 ? "+" : ""}${num(f.tone.net, 2)} (${f.tone.pos}+ / ${f.tone.neg}−)`), undefined,
          t("Termos positivos menos negativos sobre o total, léxico PHEME; não é IA", "Positive minus negative terms over the total, PHEME lexicon; not AI")) : null,
        el("div", { class: "dv-intel-sec" }, t("Ativos citados (dicionário)", "Securities mentioned (dictionary)")),
        el("div", { class: "dv-tks" }, ...(f.tickers.length ? (f.tickers as string[]).map((tk) => el("button", { type: "button", class: "dv-tkbtn", title: t(`Abrir ${tk}`, `Open ${tk}`), onclick: () => v.run(`${tk} DESC`) }, tk.replace(/\.US$/, " US"))) : [el("span", { class: "dv-sempty" }, "—")])),
        el("div", { class: "dv-intel-sec" }, t("Tópicos (dicionário)", "Topics (dictionary)")),
        el("div", { class: "dv-tags" }, ...((f.topics as any[]).length ? (f.topics as any[]).map((x) => el("button", { type: "button", class: "dv-tag", title: t("Buscar no DS", "Search in DS"), onclick: () => v.run(`DS "${(names[x.id]?.[1] ?? x.id)}"`) }, `${names[x.id]?.[en() ? 1 : 0] ?? x.id} ${x.n}`)) : [el("span", { class: "dv-sempty" }, "—")])),
        f.transcript ? el("div", { class: "dv-intel-sec" }, t("Quem fala", "Speakers")) : null,
        ...(f.transcript?.speakers ?? []).slice(0, 12).map((s: any) => row(s.name, `${s.role ? `${s.role} · ` : ""}${s.turns}`, d.a!.blocks.findIndex((b) => b.speaker === s.name), s.role)),
        el("div", { class: "dv-intel-sec" }, t("Valores", "Amounts")), ...(f.money as any[]).map((m) => row(m.value, m.n > 1 ? `${m.n}×` : "", m.idx, m.context)), f.money.length ? null : el("span", { class: "dv-sempty" }, "—"),
        f.percents.length ? el("div", { class: "dv-intel-sec" }, t("Percentuais mais citados", "Most cited percentages")) : null,
        f.percents.length ? el("div", { class: "dv-tags" }, ...(f.percents as any[]).map((p) => el("button", { type: "button", class: "dv-tag", title: p.context, onclick: find(p.value) }, `${p.value} ${p.n}×`))) : null,
        f.future_dates.length ? el("div", { class: "dv-intel-sec" }, t("Datas futuras citadas", "Future dates mentioned")) : null, ...(f.future_dates as any[]).map((x) => row(fmtDate(x.date), "", x.idx, x.context)),
        f.dates.length ? el("div", { class: "dv-intel-sec" }, t("Datas mais citadas", "Most cited dates")) : null, ...(f.dates as any[]).map((x) => row(fmtDate(x.date), `${x.n}×`, x.idx, x.context)),
        f.tone?.top?.length ? el("div", { class: "dv-intel-sec" }, t("Termos de tom", "Tone terms")) : null,
        f.tone?.top?.length ? el("div", { class: "dv-tags" }, ...(f.tone.top as any[]).map((x) => el("button", { type: "button", class: `dv-tag ${x.sign > 0 ? "up" : "down"}`, onclick: find(x.term) }, `${x.term} ${x.n}`))) : null));
      out.push(sub(t("Mais documentos da empresa", "More documents of the company"), f.similar.length), ...(f.similar.length ? (f.similar as any[]).map((x) => el("div", { class: "dv-outline", role: "button", tabindex: "0", title: x.title, onclick: () => openRef({ url: x.url, title: x.title, source: x.source, date: x.date, form: x.form, company: d.rec.company, tickers: d.rec.tickers, lang: d.rec.lang }) },
        el("span", { class: "dv-olbl" }, `${x.form} · ${x.title}`), el("span", { class: "dv-otm" }, fmtDate(x.date)))) : [el("div", { class: `dv-sempty${f.similar_error ? " down" : ""}` }, f.similar_error ? bilingual(f.similar_error) : "—")]));
      return out;
    }

    // ---- start page: nothing open
    function startPage() {
      const rec = recentDocs(), bm = bookmarks();
      const list = (title: string, rows: StoredDoc[] | DocRef[], empty: string) => el("section", { class: "dv-start-col" }, el("div", { class: "dv-ssub" }, el("span", {}, title), el("span", {}, String(rows.length))),
        ...(rows.length ? rows.slice(0, 40).map((x) => el("button", { type: "button", class: "dv-startrow", title: x.title, onclick: () => openRef(x) }, el("span", { class: "dv-olbl" }, x.title), el("span", { class: "dv-otm" }, [x.source ?? "", fmtDate(x.date)].filter((y) => y && y !== "—").join(" · ")))) : [el("div", { class: "dv-sempty" }, empty)]));
      const sl = secList;
      const secCol = sl ? el("section", { class: "dv-start-col" }, el("div", { class: "dv-ssub" }, el("span", {}, t(`Arquivamentos de ${sl.sec.replace(/\.US$/, " US")}`, `Filings of ${sl.sec.replace(/\.US$/, " US")}`)), el("span", {}, String(sl.items.length))),
        el("div", { class: "dv-airow" }, el("button", { type: "button", class: "dv-hlbtn", disabled: sl.callsBusy, onclick: async () => {
          sl.callsBusy = true;
          sl.callsErr = "";
          draw();
          try { sl.calls = await securityDocs(sl.sec, "call"); } catch (e) { sl.callsErr = errText(e); }
          sl.callsBusy = false;
          if (!v.signal.aborted && !cur()) draw();
        } }, sl.callsBusy ? t("procurando…", "searching…") : t("Procurar transcrições de teleconferência", "Find call transcripts"))),
        sl.callsErr ? el("div", { class: "dv-sempty down" }, sl.callsErr) : null,
        ...(sl.calls ? (sl.calls.length ? sl.calls.map((x: DocRef) => el("button", { type: "button", class: "dv-startrow", title: x.title, onclick: () => openRef(x) }, el("span", { class: "dv-olbl" }, `🎙 ${x.title}`), el("span", { class: "dv-otm" }, fmtDate(x.date))))
          : [el("div", { class: "dv-sempty" }, t("Nenhuma transcrição arquivada na SEC ou na CVM por esta empresa.", "No transcript filed with the SEC or CVM by this company."))]) : []),
        sl.busy ? el("div", { class: "dv-sempty" }, t("carregando…", "loading…")) : null,
        sl.error ? el("div", { class: "dv-sempty down" }, sl.error, " ", el("button", { type: "button", class: "dv-hlbtn", onclick: () => void loadSec(sl.sec) }, t("Tentar de novo", "Retry"))) : null,
        ...sl.items.map((x: DocRef) => el("button", { type: "button", class: "dv-startrow", title: x.title, onclick: () => openRef(x) }, el("span", { class: "dv-olbl" }, x.title), el("span", { class: "dv-otm" }, [x.form, fmtDate(x.date)].filter(Boolean).join(" · "))))) : null;
      v.body.replaceChildren(el("div", { class: "dv-start" },
        el("div", { class: "dv-airow" }, el("button", { type: "button", class: "btn sm primary", onclick: openDialog }, t("Abrir documento…", "Open document…")), el("button", { type: "button", class: "btn sm", onclick: () => v.run("DS") }, t("Buscar no DS", "Search in DS"))),
        el("div", { class: "dv-start-cols" }, secCol, list(t("Abertos recentemente", "Recently opened"), rec, t("Nenhum documento aberto ainda.", "No documents opened yet.")), list(t("Favoritos", "Bookmarks"), bm, t("Nenhum favorito ainda.", "No bookmarks yet.")))));
      v.subtitle("");
      v.status({ source: "DOCV", base: t("nenhum documento aberto", "no document open") });
    }

    // ---------------------------------------------------------------- what to open
    const savedTabs = load<Record<string, { keys: string[]; active: string }>>(TABS, {})[v.panelId];
    for (const k of savedTabs?.keys ?? []) { const r = findDoc(k); if (r) addTab(r); }
    const tail = v.ctx.tails[0] ?? "";
    const { secs, words } = splitTails(v.ctx.tails);
    let start = savedTabs && docs.has(savedTabs.active) ? savedTabs.active : order[order.length - 1] ?? "";
    if (/^ID:/i.test(tail)) {
      const r = findDoc(tail.slice(3));
      if (r) start = addTab(rememberDoc(r), takePending(r.key)).rec.key;
      else toast(t("Este documento não está mais no histórico deste computador", "This document is no longer in this computer's history"));
    } else if (/^(?:URL:)?https?:\/\//i.test(tail)) {
      // a typed link arrives in capitals unless the command line keeps DOCV's case: the history knows how it is written
      const raw = tail.replace(/^URL:/i, ""), known = findDoc(raw), url = known?.url ?? raw.replace(/^HTTPS/, "https").replace(/^(https:\/\/)([^/]+)/, (_, a: string, h: string) => a + h.toLowerCase());
      if (readable(url)) start = addTab(rememberDoc({ url, title: known?.title ?? url.split("/").pop() ?? url })).rec.key;
      else toast(t("Só documentos da SEC, CVM, Banco Central, Fed, BCE, BoE ou BoJ abrem aqui", "Only SEC, CVM, Banco Central, Fed, ECB, BoE or BoJ documents open here"));
    } else if (v.ctx.security || secs.length) {
      start = "";
      void loadSec(v.ctx.security ?? secs[0]);
    } else if (words.length) {
      const hit = recentDocs().find((x) => textHas(x.title, words.join(" ")));
      if (hit) start = addTab(hit).rec.key;
      else toast(t(`Nenhum documento do histórico com “${words.join(" ")}”: use o DS`, `No document in the history matches “${words.join(" ")}”: use DS`));
    }
    active = start;
    const first = cur();
    if (first) { storeTabs(); void loadDoc(first); } else draw();
  },
});

/** Labels of the worker's topic dictionary (doctext.TOPICS). */
const TOPICS: Record<string, [string, string]> = {
  genai: ["IA generativa", "Generative AI"], ai: ["IA e aprendizado de máquina", "AI & Machine Learning"], cloud: ["Computação em nuvem", "Cloud Computing"], automation: ["Automação", "Automation"], revenue: ["Receita", "Revenue"],
  margins: ["Margens", "Margins"], guidance: ["Projeções", "Guidance"], capex: ["Investimentos", "Capex"], dividends: ["Dividendos e recompras", "Dividends & Buybacks"], debt: ["Dívida", "Debt"], ma: ["Fusões e aquisições", "M&A"],
  tariffs: ["Tarifas", "Tariffs"], inflation: ["Inflação", "Inflation"], rates: ["Juros", "Rates & Monetary Policy"], climate: ["Clima e energia", "Climate & Energy"], cyber: ["Cibersegurança", "Cybersecurity"], legal: ["Litígios", "Litigation & Regulation"],
};
