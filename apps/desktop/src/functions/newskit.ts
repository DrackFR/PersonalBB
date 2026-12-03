// What TOP, FIRS, NSE and the story reader share: the saved searches (Custom Searches), the Sources window, Key Themes, the
// Translate menu with its honest AI line, the envelope menu of a story (copy, mail, note, alert, related), and the flags.
import { api, post, qs } from "../api";
import { dateTime, t } from "../format";
import type { MenuItem } from "../menus";
import { needsKeyCard } from "../needskey";
import { load, save, settings } from "../state";
import type { View } from "../types";
import { el, fill, toast } from "../ui";
import { check, docDialog, field, input, select } from "./docdialog";
import { canView } from "./docview";
import { openInDocv } from "./docstore";
import {
  DATE_RANGES, dropSearch, mailto, moveSel, newSearchId, putSearch, sameSearch, searchName, SEARCHES_KEY, toggleFlag, useClockLang, whenOf,
  type DateRange, type Feedback, type Flag, type NewsSearch, type Story,
} from "./news-core";
import { aiState, aiWanted, newsPrefs, ratedNow, saveNewsPrefs, type NewsPrefs } from "./newsai";
import { addNote, notesOf, removeNote } from "./storynotes";
import "./newskit.css";

// The day of a story in the screen's language (DD/MM in Portuguese, MM/DD in English) on every news screen.
useClockLang(() => (settings.lang === "en" ? "en" : "pt"));

export const errText = (e: unknown) => {
  const s = String((e as Error)?.message ?? e);
  const i = s.indexOf(" / ");
  return i < 0 ? s : t(s.slice(0, i), s.slice(i + 3));
};
export const isAbort = (e: unknown) => (e as Error)?.name === "AbortError";
/** The bilingual status of the collection (worker: {pt, en}). */
export const L = (o: { pt?: string; en?: string } | null | undefined) => (o ? t(o.pt ?? "", o.en ?? o.pt ?? "") : "");
export const copyText = (text: string, done: string) =>
  (navigator.clipboard ? navigator.clipboard.writeText(text) : Promise.reject(new Error(t("área de transferência indisponível", "clipboard unavailable"))))
    .then(() => toast(done), (e) => toast(`${t("Não foi copiado", "Not copied")}: ${errText(e)}`));

// ------------------------------------------------------------------ saved searches

export const searches = (): NewsSearch[] => load<NewsSearch[]>(SEARCHES_KEY, []);
const keepSearches = (list: NewsSearch[]) => save(SEARCHES_KEY, list);

export type SearchState = Pick<NewsSearch, "terms" | "sources" | "dates" | "ticker">;

const rangeOptions = (): [string, string][] => DATE_RANGES.map(([k, pt, en]) => [k, t(pt, en)]);

/** Create or edit a saved search. Terms: one per line ("a|b" = either, "-x" = without). */
export function searchDialog(v: View, init: NewsSearch | (SearchState & { id?: string; name?: string }), done: (s: NewsSearch) => void) {
  const name = input(("name" in init && init.name) || searchName(init), { maxlength: "60" });
  const terms = el("textarea", { class: "field dd-in nwk-ta", rows: "4", spellcheck: "false", placeholder: t("um termo por linha; a|b = um ou outro; -x = sem", "one term per line; a|b = either; -x = without") }) as HTMLTextAreaElement;
  terms.value = init.terms.join("\n");
  terms.addEventListener("keydown", (e) => e.stopPropagation());
  const ticker = input(init.ticker ?? "", { placeholder: "PETR4, AAPL.US" });
  const sources = input(init.sources.join(", "), { placeholder: t("todas", "all") });
  const dates = select(init.dates, rangeOptions());
  docDialog(v, init.id ? t("Editar busca", "Edit search") : t("Salvar busca", "Save search"),
    [field(t("Nome", "Name"), name), field(t("Termos", "Terms"), terms), field(t("Ativo", "Security"), ticker), field(t("Só as fontes", "Only sources"), sources, t("separadas por vírgula", "comma-separated")), field(t("Datas", "Dates"), dates)],
    [{ label: t("Salvar", "Save"), primary: true, run: () => {
      const s: NewsSearch = { id: init.id ?? newSearchId(), name: name.value.trim(), terms: terms.value.split("\n").map((x) => x.trim()).filter(Boolean).slice(0, 12),
        sources: sources.value.split(",").map((x) => x.trim()).filter(Boolean), dates: dates.value as DateRange, ticker: ticker.value.trim().toUpperCase() || undefined, at: new Date().toISOString() };
      if (!s.terms.length && !s.ticker && !s.sources.length) throw new Error(t("Dê ao menos um termo, um ativo ou uma fonte", "Give at least one term, security or source"));
      keepSearches(putSearch(searches(), s));
      const kept = searches().find((x) => x.id === s.id) ?? s;
      toast(t(`Busca salva: ${kept.name}`, `Search saved: ${kept.name}`));
      done(kept);
    } }]);
}

/** Manage the saved searches: run, edit, delete. */
export function manageSearches(v: View, apply: (s: NewsSearch) => void) {
  const list = el("div", { class: "dd-list nwk-manage" });
  const d = docDialog(v, t("Buscas salvas", "Custom Searches"), [list,
    el("div", { class: "dd-note" }, t("As mesmas buscas aparecem no TOP, no First Word e no NSE.", "The same searches appear in TOP, First Word and NSE."))]);
  const paint = () => fill(list, ...(searches().length ? searches().map((s) => el("div", { class: "nwk-mrow" },
    el("button", { type: "button", class: "dd-item", title: [...s.terms, s.ticker ?? "", ...s.sources].filter(Boolean).join(" · "), onclick: () => { d.close(); apply(s); } }, el("span", {}, s.name), el("span", { class: "dd-sub" }, [...s.terms, s.ticker ?? ""].filter(Boolean).join(" + ").slice(0, 40))),
    el("button", { type: "button", class: "nwk-x", title: t("Editar", "Edit"), onclick: () => { d.close(); searchDialog(v, s, () => manageSearches(v, apply)); } }, "✎"),
    el("button", { type: "button", class: "nwk-x", title: t("Excluir", "Delete"), onclick: () => { if (!confirm(t(`Excluir a busca “${s.name}”?`, `Delete the search “${s.name}”?`))) return; keepSearches(dropSearch(searches(), s.id)); paint(); } }, "×")))
    : [el("div", { class: "dd-note nwk-pad" }, t("Nenhuma busca salva.", "No saved search."))]));
  paint();
}

/** The Custom Searches menu: the user's searches (a click runs one), save / manage, then the screen's ready-made ones. */
export function searchItems(v: View, o: { current: () => SearchState; apply: (s: SearchState) => void; presets?: MenuItem[] }): MenuItem[] {
  const list = searches(), cur = o.current();
  const empty = !cur.terms.length && !cur.ticker && !cur.sources.length;
  return [
    ...list.slice(0, 30).map((s, i): MenuItem => ({ label: s.name, checked: sameSearch(s, cur), ...(i ? {} : { head: t("Minhas buscas", "My searches") }), run: () => o.apply(s) })),
    { label: t("Salvar a busca atual…", "Save the current search…"), sep: list.length > 0, disabled: empty || list.some((s) => sameSearch(s, cur)), run: () => searchDialog(v, { ...cur }, () => undefined) },
    { label: t("Nova busca…", "New search…"), run: () => searchDialog(v, { terms: [], sources: [], dates: "all" }, (s) => o.apply(s)) },
    { label: t("Gerenciar buscas…", "Manage searches…"), disabled: !list.length, run: () => manageSearches(v, o.apply) },
    { label: t("Limpar a busca", "Clear the search"), disabled: empty && cur.dates === "all", run: () => o.apply({ terms: [], sources: [], dates: "all" }) },
    ...(o.presets ?? []),
  ];
}

// ------------------------------------------------------------------ sources

/** The Sources window: which outlets this screen lists (saved per screen), and the feeds that are collected. */
export function sourcesDialog(v: View, o: { pubs: { publisher: string; n: number }[]; hidden: readonly string[]; set: (hidden: string[]) => void }) {
  const hidden = new Set(o.hidden);
  const names = [...new Set([...o.pubs.map((p) => p.publisher), ...hidden])];
  const count = new Map(o.pubs.map((p) => [p.publisher, p.n]));
  const boxes: HTMLInputElement[] = [];
  const rows = names.map((p) => {
    const c = check(`${p}${count.has(p) ? ` (${count.get(p)})` : ""}`, !hidden.has(p));
    c.box.addEventListener("change", () => { if (c.box.checked) hidden.delete(p); else hidden.add(p); o.set([...hidden]); });
    boxes.push(c.box);
    return c.row;
  });
  const all = (on: boolean) => { boxes.forEach((b) => { b.checked = on; }); hidden.clear(); if (!on) names.forEach((p) => hidden.add(p)); o.set([...hidden]); };
  const d = docDialog(v, t("Fontes nesta tela", "Sources on this screen"), [
    el("div", { class: "dd-row" }, el("button", { type: "button", class: "bb-modal-btn", onclick: () => all(true) }, t("Todas", "All")), el("button", { type: "button", class: "bb-modal-btn", onclick: () => all(false) }, t("Nenhuma", "None"))),
    el("div", { class: "nwk-srcs" }, ...rows),
    el("div", { class: "dd-note" }, t("Escolhe o que esta tela mostra; a coleta continua.", "Chooses what this screen shows; collection goes on."))],
    [{ label: t("Configurar feeds…", "Configure feeds…"), run: () => { d.close(); feedsDialog(v); } }, { label: t("Fechar", "Close"), primary: true, run: () => undefined }]);
}

/** Every Brazilian and international feed with its switch, last collection and error (the real state of the worker). */
export function feedsDialog(v: View) {
  const host = el("div", { class: "nwk-feeds" }, t("Carregando…", "Loading…"));
  const d = docDialog(v, t("Feeds coletados", "Collected feeds"), [host], [
    { label: t("Pesquisa (BI)…", "Research (BI)…"), run: () => { d.close(); v.run("BI SETTINGS"); } },
    { label: t("Coletar agora", "Collect now"), primary: true, run: async () => {
      const r = await post<any>("/api/newspages/poll", {}, {}, { timeoutMs: 120_000 });
      toast(t(`${r.polled} feeds lidos · ${r.new} itens novos`, `${r.polled} feeds read · ${r.new} new items`));
      await paint();
      return false as const;
    } }]);
  const paint = async () => {
    try {
      const x = await api<any>("/api/newspages/sources", { signal: v.signal });
      const group = (g: string, title: string) => [el("div", { class: "dd-sect" }, title), ...x.sources.filter((s: any) => s.group === g).map((s: any) => {
        const c = check(`${s.publisher} · ${s.name}`, s.enabled);
        c.row.title = `${s.licence}\n${t("a cada", "every")} ${s.poll_minutes} min`;
        c.box.addEventListener("change", () => {
          post(`/api/newspages/sources/${s.id}`, { enabled: c.box.checked }).catch((e) => { c.box.checked = !c.box.checked; toast(errText(e)); });
        });
        return el("div", { class: "nwk-feed" }, c.row,
          el("span", { class: s.last_error ? "down" : "muted", title: s.last_error ?? "" }, s.last_error ? t("erro", "error") : s.last_ok ? `${dateTime(s.last_ok)}${s.last_count != null ? ` · ${s.last_count}` : ""}` : t("ainda não coletado", "not collected yet")));
      })];
      fill(host, ...group("br", t("Brasil", "Brazil")), ...group("world", t("Internacionais", "International")),
        el("div", { class: "dd-note" }, `${t("Pesquisa (BI)", "Research (BI)")}: ${x.bi.enabled} ${t("feeds ligados", "feeds on")} · ${x.bi.failed} ${t("com erro", "failing")}`));
    } catch (e) {
      if (!isAbort(e)) fill(host, el("div", { class: "down" }, errText(e)), el("button", { type: "button", class: "btn sm", onclick: () => void paint() }, t("Tentar de novo", "Retry")));
    }
  };
  void paint();
}

// ------------------------------------------------------------------ key themes

export interface Theme { label: string; terms: string[]; n: number; detail?: string }

/** The Key Themes strip under a screen's bars: one chip per theme (a click adds it to the filter). */
export class ThemesStrip {
  readonly el = el("div", { class: "nwk-themes", hidden: true });
  private loaded = "";
  constructor(private o: { load: () => Promise<{ themes: Theme[]; note: string }>; pick: (th: Theme) => void; more?: () => void; key: () => string; button: () => HTMLElement | null }) {}
  get open() { return !this.el.hidden; }
  toggle(on = this.el.hidden) {
    this.el.hidden = !on;
    this.o.button()?.setAttribute("aria-pressed", String(on));
    if (on && this.loaded !== this.o.key()) void this.paint();
  }
  /** The page's data changed (edition, dates, query): read again when the strip is open. */
  refresh() { if (this.open && this.loaded !== this.o.key()) void this.paint(); }
  private async paint() {
    const key = this.o.key();
    fill(this.el, el("span", { class: "nwk-th-l" }, t("Temas-chave", "Key Themes")), el("span", { class: "muted" }, t("Lendo as manchetes…", "Reading the headlines…")));
    try {
      const d = await this.o.load();
      if (key !== this.o.key()) return;
      this.loaded = key;
      fill(this.el, el("span", { class: "nwk-th-l", title: d.note }, t("Temas-chave", "Key Themes")),
        ...(d.themes.length ? d.themes.map((th) => el("button", { type: "button", class: "nwk-chip", title: th.detail ?? "", onclick: () => this.o.pick(th) }, th.label, el("span", {}, ` ${th.n}`)))
          : [el("span", { class: "muted" }, t("Nenhum tema se repete nesta janela.", "No theme repeats in this window."))]),
        this.o.more ? el("button", { type: "button", class: "nwk-th-more", onclick: this.o.more }, t("Mais »", "More »")) : null,
        el("button", { type: "button", class: "nwk-x", title: t("Fechar", "Close"), onclick: () => this.toggle(false) }, "×"));
    } catch (e) {
      if (isAbort(e)) return;
      fill(this.el, el("span", { class: "nwk-th-l" }, t("Temas-chave", "Key Themes")), el("span", { class: "down" }, errText(e)),
        el("button", { type: "button", class: "nwk-th-more", onclick: () => void this.paint() }, t("Tentar de novo", "Retry")),
        el("button", { type: "button", class: "nwk-x", title: t("Fechar", "Close"), onclick: () => this.toggle(false) }, "×"));
    }
  }
}

/** Themes of an edition, from the worker (terms repeated by distinct stories, no AI). */
export async function editionThemes(edition: string, signal: AbortSignal): Promise<{ themes: Theme[]; note: string }> {
  const d = await api<any>(`/api/top/themes?${qs({ edition })}`, { signal, timeoutMs: 60_000 });
  return { note: `${t(d.note[0], d.note[1])} ${t(`${d.recent_events} matérias em ${d.recent_days} dias; base ${d.base_events} em ${d.base_days} dias.`, `${d.recent_events} stories in ${d.recent_days} days; base ${d.base_events} in ${d.base_days} days.`)}`,
    themes: d.themes.map((x: any): Theme => ({ label: x.label, terms: x.terms, n: x.events,
      detail: [x.headline, `${x.events} ${t("matérias", "stories")} · ${t("antes", "before")} ${x.base_events} · ×${Number(x.lift).toFixed(1)}`, x.sources.slice(0, 6).join(", "), x.tickers.join(" ")].filter(Boolean).join("\n") })) };
}

// ------------------------------------------------------------------ translate / rate with AI

/** The Translate menu. `again` redraws (and asks the model for what is missing). */
export function translateItems(prefs: NewsPrefs, again: (p: Partial<NewsPrefs>) => void): MenuItem[] {
  const set = (p: Partial<NewsPrefs>) => { saveNewsPrefs(p); again(p); };
  const to = t("português", "English");
  return [
    { label: t(`Traduzir manchetes para o ${to} (IA)`, `Translate headlines into ${to} (AI)`), checked: prefs.translate, run: () => set({ translate: true }) },
    { label: t("Mostrar o original", "Show the original"), checked: !prefs.translate, run: () => set({ translate: false }) },
    { label: t("Classificar a relevância (IA)", "Rate relevance (AI)"), checked: prefs.rate, sep: true, run: () => set({ rate: !prefs.rate }) },
    { label: t("Só as relevantes (4–5)", "Relevant only (4–5)"), checked: prefs.rate && prefs.min >= 4, disabled: !prefs.rate, run: () => set({ min: prefs.min >= 4 ? 0 : 4 }) },
  ];
}

/** The state of the AI on the headlines: no key, no consent, error, pending or what was checked. "" when AI is off. */
export function aiLine(v: View, prefs: NewsPrefs = newsPrefs()): HTMLElement | null {
  if (!aiWanted(prefs)) return null;
  if (aiState.disabled) {
    if (/consent|consentimento|aceit/i.test(aiState.disabled))
      return el("span", { class: "nwk-ai" }, t("IA sem consentimento: manchetes no original. ", "No AI consent: headlines in the original. "),
        el("button", { type: "button", class: "nwk-ai-b", onclick: () => void import("./ai").then((m) => m.openConsent()) }, t("Ver e concordar", "Review and agree")));
    if (/chave|key/i.test(aiState.disabled)) return el("span", { class: "nwk-ai" }, t("Sem tradução nem relevância: ", "No translation or rating: "), needsKeyCard("anthropic", "Anthropic (IA)", { run: (c) => v.run(c), compact: true }));
    return el("span", { class: "nwk-ai" }, `IA: ${errText({ message: aiState.disabled })}`);
  }
  if (aiState.error) return el("span", { class: "nwk-ai down" }, `IA: ${errText({ message: aiState.error })}`);
  return el("span", { class: "nwk-ai" }, `${prefs.rate && prefs.translate ? t("Relevância e tradução", "Relevance and translation") : prefs.rate ? t("Relevância", "Relevance") : t("Tradução", "Translation")}: ${aiState.model} · ${ratedNow()} ${t("analisadas", "checked")}`
    + (aiState.pending ? ` · ${t(`faltam ${aiState.pending}…`, `${aiState.pending} pending…`)}` : "") + (aiState.cost ? ` · US$ ${aiState.cost.toFixed(4)}` : ""));
}

// ------------------------------------------------------------------ alerts, notes, sharing, flags

/** A real SALT rule from words / a ticker: news or SEC/CVM documents. */
export function alertDialog(v: View, o: { words?: string; ticker?: string; note?: string; kind?: "news" | "docs" }) {
  const kind = select(o.kind ?? "news", [["news", t("Notícia (feed Brasil, internacional e pesquisa)", "News (Brazil, international and research feeds)")], ["docs", t("Documento SEC / CVM", "SEC / CVM document")]]);
  const words = input((o.words ?? "").slice(0, 300), { placeholder: t("palavras separadas por vírgula", "comma-separated words") });
  const ticker = input(o.ticker ?? "", { placeholder: t("(opcional) PETR4, AAPL.US", "(optional) PETR4, AAPL.US") });
  const note = input((o.note ?? "").slice(0, 200));
  const d = docDialog(v, t("Criar alerta", "Create alert"), [field(t("Tipo", "Kind"), kind), field(t("Palavras", "Words"), words, t("qualquer uma delas, palavra inteira", "any of them, whole words")), field(t("Ativo", "Security"), ticker), field(t("Nota", "Note"), note),
    el("div", { class: "dd-row" }, el("button", { type: "button", class: "bb-modal-btn", onclick: () => { d.close(); v.run("SALT"); } }, t("Gerenciar alertas (SALT)", "Manage alerts (SALT)")))],
    [{ label: t("Criar", "Create"), primary: true, run: async () => {
      const r = await post<any>("/api/salt/rules", { op: "create", rule: { kind: kind.value, words: words.value, ticker: ticker.value.trim().toUpperCase() || undefined, note: note.value || undefined } });
      toast(t(`Alerta #${r.rule.id} criado no SALT`, `Alert #${r.rule.id} created in SALT`));
    } }]);
}

/** The notes of a story: list, add, delete. `done` runs after each change. */
export function notesDialog(v: View, s: Story, done: () => void = () => undefined) {
  const list = el("div", { class: "nwk-notes" });
  const ta = el("textarea", { class: "field dd-in nwk-ta", rows: "3", placeholder: t("Nova nota sobre esta matéria", "New note on this story") }) as HTMLTextAreaElement;
  ta.addEventListener("keydown", (e) => e.stopPropagation());
  const paint = () => {
    const ns = notesOf(s);
    fill(list, ...(ns.length ? ns.map((n) => el("div", { class: "nwk-note" }, el("div", {}, n.text || n.quote), el("span", { class: "muted" }, dateTime(n.at)),
      el("button", { type: "button", class: "nwk-x", title: t("Excluir a nota", "Delete the note"), onclick: () => { removeNote(s, n.id); paint(); done(); } }, "×"))) : [el("div", { class: "dd-note" }, t("Nenhuma nota.", "No notes."))]));
  };
  paint();
  docDialog(v, s.title.slice(0, 70), [list, ta], [{ label: t("Adicionar nota", "Add note"), primary: true, run: () => {
    if (!ta.value.trim()) throw new Error(t("Escreva a nota", "Write the note"));
    addNote(s, ta.value.trim().slice(0, 2000));
    ta.value = "";
    paint();
    done();
    return false;
  } }]);
}

/** Key words of a headline for an alert or a search: the longer words, in order. */
export const keyWords = (title: string, n = 5): string[] => [...new Set(title.replace(/[“”"'’‘(),.:;!?]/g, " ").split(/\s+/).filter((w) => w.length >= 5 || /^[A-Z]{2,}\d*$/.test(w)))].slice(0, n);

/** The envelope menu of a story. */
export function shareItems(v: View, s: Story, done: () => void = () => undefined): MenuItem[] {
  const tk = s.tickers?.[0];
  return [
    { label: t("Copiar link", "Copy link"), disabled: !s.url, run: () => void copyText(s.url!, t("Link copiado", "Link copied")) },
    { label: t("Copiar manchete e link", "Copy headline and link"), run: () => void copyText(`${s.title}${s.url ? `\n${s.url}` : ""}`, t("Copiado", "Copied")) },
    { label: t("Copiar manchete, lead e fonte", "Copy headline, lead and source"), run: () => void copyText([s.title, s.summary ?? "", `${s.publisher} · ${whenOf(s)}`, s.url ?? ""].filter(Boolean).join("\n"), t("Copiado", "Copied")) },
    { label: t("Rascunho de e-mail", "E-mail draft"), run: () => { window.open(mailto(s), "_self"); } },
    { label: `${t("Nota na matéria…", "Note on the story…")}${notesOf(s).length ? ` (${notesOf(s).length})` : ""}`, sep: true, run: () => notesDialog(v, s, done) },
    { label: t("Criar alerta deste assunto…", "Create an alert on this topic…"), run: () => alertDialog(v, { words: keyWords(s.title, 3).join(", "), ticker: tk, note: `${s.publisher}: ${s.title}`.slice(0, 200) }) },
    { label: t("Notícias relacionadas (NSE)", "Related news (NSE)"), sep: true, run: () => v.run(`NSE ${keyWords(s.title, 3).join(" ")}`) },
    ...(tk ? [{ label: `${t("Notícias de", "News on")} ${tk} (CN)`, run: () => v.run(`${tk} CN`) }] : []),
    ...(s.url && canView(s.url) ? [{ label: t("Abrir o documento (DOCV)", "Open the document (DOCV)"), run: () => openInDocv(v, { url: s.url!, title: s.title, source: s.publisher, date: whenOf(s).slice(0, 10), tickers: s.tickers }) }] : []),
    { label: t("Abrir no site", "Open on the site"), disabled: !s.url, run: () => { window.open(s.url!, "_blank", "noopener"); } },
  ];
}

export const FLAGS_KEY = "pbb.firs.flags";
export const flags = (): Flag[] => load<Flag[]>(FLAGS_KEY, []);
export const isFlagged = (key: string) => flags().some((f) => f.key === key);
export const flipFlag = (s: Story) => save(FLAGS_KEY, toggleFlag(flags(), s, new Date().toISOString()));
export const clearFlags = () => save(FLAGS_KEY, []);

export const FB_KEY = "pbb.nse.fb";
export const feedback = (): Feedback => load<Feedback>(FB_KEY, {});

/** Text of the collection's state for a status line: errors of the feeds are named. */
export function metaText(m: any): string {
  if (!m) return "";
  const errs = (m.errors ?? []).map((e: any) => `${e.publisher}: ${errText({ message: e.error })}`);
  return [L(m), L(m.bi), errs.length ? `${errs.length} ${t("com erro", "failing")}` : ""].filter(Boolean).join(" · ");
}
export const collecting = (m: any): boolean => m?.state === "collecting" || m?.bi?.state === "collecting" || m?.bi?.state === "empty";
export const tz = () => settings.tz;

// ------------------------------------------------------------------ row cursor (TOP, FIRS)

export interface RowCursor {
  /** Put the selection back on the row it was on (by data-key) after a redraw. */
  restore(): void;
  /** The key of the selected row, or null. */
  key(): string | null;
  /** Select a row (and focus it). */
  select(row: HTMLElement | null, focus?: boolean): void;
}

/** A keyboard cursor over the rows of a list (`sel` inside `host`): ↑ ↓ PgUp PgDn Home End move a `.sel` row (scrolled into
 *  view and focused), Enter or Space opens it (its click). The selection follows the row's data-key across redraws
 *  (call restore() after each one) and a row focused with Tab or the mouse becomes the selected one. Keys typed in a
 *  field are left alone. */
export function rowCursor(v: View, host: HTMLElement, sel = "[data-row]"): RowCursor {
  let selKey: string | null = null;
  const rows = () => [...host.querySelectorAll<HTMLElement>(sel)];
  const mark = (row: HTMLElement | null) => {
    host.querySelectorAll<HTMLElement>(`${sel}.sel`).forEach((r) => { if (r !== row) { r.classList.remove("sel"); r.removeAttribute("aria-selected"); } });
    if (row) { row.classList.add("sel"); row.setAttribute("aria-selected", "true"); }
  };
  const select = (row: HTMLElement | null, focus = true) => {
    selKey = row?.dataset.key ?? null;
    mark(row);
    if (row && focus) {
      row.focus({ preventScroll: true });
      row.scrollIntoView({ block: "nearest" });
    }
  };
  const pageRows = (list: HTMLElement[]) => {
    const h = list.find((r) => r.offsetHeight > 0)?.offsetHeight ?? 18;
    return Math.max(1, Math.floor((v.body.clientHeight || 360) / h) - 2);
  };
  v.body.addEventListener("keydown", (e) => {
    if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey) return;
    const target = e.target as HTMLElement;
    if (target.closest?.("input, textarea, select, [contenteditable='true']")) return;
    // a row or a button of another part of the screen (a side column) keeps its own keys
    const at = target.closest?.<HTMLElement>(sel);
    if (at ? !host.contains(at) : target !== v.body && (!host.contains(target) || !!target.closest?.("button, a"))) return;
    const list = rows();
    if (!list.length) return;
    const current = list.findIndex((r) => r.classList.contains("sel"));
    if (e.key === "Enter" || e.key === " ") {
      const go = at ?? (current >= 0 ? list[current] : null);
      if (!go) return;
      e.preventDefault();
      e.stopPropagation();
      go.click();
      return;
    }
    const from = at ? list.indexOf(at) : current;
    const to = moveSel(list.length, from, e.key, pageRows(list));
    if (to == null) return;
    e.preventDefault();
    e.stopPropagation();
    select(list[to]);
  }, { signal: v.signal });
  // Nothing focused yet in the active panel: ↑ ↓ Home End start the cursor (PgUp / PgDn keep paging the screen).
  const fromOutside = (e: KeyboardEvent) => {
    if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || !["ArrowDown", "ArrowUp", "Home", "End"].includes(e.key)) return;
    if (!v.body.isConnected || !v.body.closest(".panel.active") || v.body.contains(e.target as Node)) return;
    const a = document.activeElement as HTMLElement | null;
    const panel = v.body.closest(".panel");
    if (a && a !== document.body && !(panel?.contains(a) && !a.closest("input, textarea, select, [contenteditable='true']"))) return;
    const list = rows();
    if (!list.length) return;
    const to = moveSel(list.length, list.findIndex((r) => r.classList.contains("sel")), e.key);
    if (to == null) return;
    e.preventDefault();
    select(list[to]);
  };
  document.addEventListener("keydown", fromOutside);
  v.onDispose(() => document.removeEventListener("keydown", fromOutside));
  host.addEventListener("focusin", (e) => {
    const row = (e.target as HTMLElement).closest?.<HTMLElement>(sel);
    if (row && host.contains(row)) { selKey = row.dataset.key ?? null; mark(row); }
  }, { signal: v.signal });
  return {
    restore() {
      if (!selKey) return;
      mark(host.querySelector<HTMLElement>(`${sel}[data-key="${CSS.escape(selKey)}"]`));
    },
    key: () => selKey,
    select,
  };
}
