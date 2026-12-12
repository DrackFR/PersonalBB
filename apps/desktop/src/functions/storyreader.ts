// Story reader for NEWS and TOP: a headline opened inside the panel, over the list, in the layout of the terminal's
// story screen (NSN) — the action bar (Anterior | Próxima | Enviar ▾ | Ações ▾ … n de N), the date and source band, the
// headline, the "Buscar por palavra-chave" box, the Sidebar / Abrir no site strip, and a sidebar
// (relevance, tickers, other outlets, current news; the Annotations tab holds the user's notes on the story) beside the
// lead. Only what the RSS terms allow is shown (title, lead and link): the full story opens on the outlet's site.
// Translate sends the title and the lead to the user's AI key on a click (POST /api/newspages/translate, cached).
import { api, post } from "../api";
import { dateTime, t } from "../format";
import { settings } from "../state";
import type { View } from "../types";
import { closeMenu, menuAnchor, openMenu, type MenuItem } from "../menus";
import { aiKeyCard } from "../shell/aiconnect";
import { noteRead } from "./newsread-log";
import { el, fill, toast } from "../ui";
import { canView, openDoc } from "./docview";
import type { Story } from "./news-core";
import { aiState, headlineText, rated, relBars, verdictOf, type NewsPrefs } from "./newsai";
import { copyText, errText, shareItems } from "./newskit";
import { addNote, notesOf, removeNote } from "./storynotes";
import "./storyreader.css";

/** Translations of title + lead asked in this session, by link (or key) and language. */
const translated = new Map<string, { title: string; lead: string; cost: number; cached: boolean }>();

/** A row of any list (NEWS, TOP, FIRS, NSE) in the story shape the notes and the share menu read. */
const story = (g: any): Story => ({ key: String(g.key ?? g.url ?? g.title), source: g.source ?? "", publisher: g.publisher ?? g.src ?? "", code: g.code ?? "", group: g.group ?? "press",
  kind: g.kind ?? "", title: g.title ?? g.subject ?? "", url: g.url ?? g.link ?? null, summary: g.summary ?? null, published_at: g.published_at ?? g.time ?? null, latest: g.latest ?? null,
  collected_at: g.collected_at ?? null, topics: g.topics ?? [], cats: g.cats ?? [], tickers: g.tickers ?? (g.ticker ? [g.ticker] : []), others: g.others ?? [], outlets: g.outlets ?? 1,
  regions: g.regions ?? [], lang: g.lang ?? null });

/** The reader open over each panel body (one at a time: opening another story replaces it). */
const openIn = new WeakMap<HTMLElement, () => void>();

const REGIONS: Record<string, [pt: string, en: string]> = {
  BR: ["Brasil", "Brazil"], US: ["EUA", "US"], CRYPTO: ["Cripto", "Crypto"],
  GLOBAL: ["Global (GDELT)", "Global (GDELT)"], DOCS: ["Docs CVM", "CVM filings"],
};

const bareDate = (x: string) => /^\d{4}-\d{2}-\d{2}$/.test(x);

/** As the feed's time column: "16:05" today, "27/10" otherwise (display time zone); a bare date (CVM filings) shows
 *  as the day. */
function storyTime(x: string | null | undefined): string {
  if (!x) return "—";
  if (bareDate(x)) return `${x.slice(8, 10)}/${x.slice(5, 7)}`;
  const d = new Date(x);
  if (Number.isNaN(d.getTime())) return "—";
  const day = (y: Date) => new Intl.DateTimeFormat("en-CA", { timeZone: settings.tz }).format(y);
  const fmt = day(d) === day(new Date()) ? { hour: "2-digit", minute: "2-digit" } as const : { day: "2-digit", month: "2-digit" } as const;
  return new Intl.DateTimeFormat("pt-BR", { timeZone: settings.tz, ...fmt }).format(d);
}

/** The full stamp, for the byline's tooltip: "05/11/2026, 16:05". */
function fullTime(x: string | null | undefined): string {
  if (!x) return "";
  if (bareDate(x)) return `${x.slice(8, 10)}/${x.slice(5, 7)}/${x.slice(0, 4)}`;
  const d = new Date(x);
  return Number.isNaN(d.getTime()) ? x : new Intl.DateTimeFormat("pt-BR", { timeZone: settings.tz, dateStyle: "short", timeStyle: "short" }).format(d);
}

/** Open story `index` of `rows` (the list as shown) in a reader over the panel's list. Esc or ◂ Voltar closes it,
 *  ↑/↓ move through the list, Enter opens the story on the outlet's site (a regulator filing in the document viewer,
 *  as from the list). */
export function openStory(v: View, rows: any[], index: number, prefs: NewsPrefs): void {
  openIn.get(v.body)?.();
  if (v.signal.aborted || !rows[index]) return;
  let i = index;
  let original = !prefs.translate; // the Original / Tradução switch, kept while the reader is open
  let side = true;                // the sidebar, kept while the reader is open
  let big = false;                // larger text (A˄ / A)
  let word = "";                  // "Buscar por palavra-chave": highlighted in the headline and the lead
  let tab: "home" | "notes" = "home"; // the sidebar's tab
  let showTr = false;             // the AI translation of title and lead, asked with a click
  const trState = new Map<string, { pending?: boolean; error?: string; consent?: boolean }>();
  const lang = () => (settings.lang === "en" ? "en" : "pt");
  const trKey = (g: any) => `${lang()}|${g.url ?? g.key ?? g.title}`;
  async function translate(g: any) {
    const k = trKey(g);
    if (translated.has(k) || trState.get(k)?.pending) return;
    trState.set(k, { pending: true });
    render(false);
    try {
      const r = await post<any>("/api/newspages/translate", { title: g.title, summary: g.summary ?? g.raw?.summary ?? "", lang: lang() }, {}, { signal: v.signal, timeoutMs: 90_000 });
      translated.set(k, { title: r.title, lead: r.lead, cost: r.cost ?? 0, cached: !!r.cached });
      trState.delete(k);
    } catch (e) {
      if ((e as Error)?.name === "AbortError") return;
      const x = e as { message?: string; status?: number; body?: { code?: string } };
      trState.set(k, { error: String(x?.message ?? e), consent: x?.body?.code === "consent_required" || x?.status === 403 });
    }
    if (!closed) render(false);
  }
  const toggleTr = () => { showTr = !showTr; if (showTr) void translate(rows[i]); render(false); };
  /** The Annotations tab: the user's notes on this story (a viewer document keeps them in DOCV's store). */
  function notesPane(g: any): (HTMLElement | null)[] {
    const s = story(g), ns = notesOf(s);
    const ta = el("textarea", { class: "nwr-nta", rows: "3", placeholder: t("Nova nota sobre esta matéria", "New note on this story") }) as HTMLTextAreaElement;
    ta.addEventListener("keydown", (e) => { if (e.key !== "Escape") e.stopPropagation(); });
    const add = () => {
      const x = ta.value.trim();
      if (!x) { ta.focus(); return; }
      addNote(s, x.slice(0, 2000), word ? word : "");
      render(false);
    };
    return [
      el("div", { class: "nwr-sh" }, t("Anotações", "Annotations"), el("span", { class: "nwr-cnt" }, ` ${ns.length}`)),
      ...ns.map((n) => el("div", { class: "nwr-si nwr-note" }, el("div", {}, n.text || n.quote), el("span", { class: "nwr-ailbl" }, dateTime(n.at)),
        el("button", { type: "button", class: "nwr-x", title: t("Excluir a nota", "Delete the note"), onclick: () => { removeNote(s, n.id); render(false); } }, "×"))),
      ns.length ? null : el("div", { class: "nwr-si nwr-none" }, t("Nenhuma nota nesta matéria.", "No note on this story.")),
      el("div", { class: "nwr-si" }, ta, el("button", { type: "button", class: "nwr-sb", onclick: add }, t("Adicionar nota", "Add note"))),
    ];
  }
  let closed = false;
  const overflow = v.body.style.overflow;
  const list = v.body.querySelector("table[data-numbered]"); // the list under the reader: its row follows on close
  const bar = el("div", { class: "nwr-bar" });
  const doc = el("div", { class: "nwr-doc", tabindex: "-1" });
  const root = el("div", { class: "nwr", role: "dialog", "aria-label": t("Notícia", "Story") }, bar, doc);

  /** Cover the visible part of the body wherever its list is scrolled to (inset 0 is relative to the scrolled
   *  content). */
  const pin = () => {
    const { scrollTop: y, scrollLeft: x } = v.body;
    Object.assign(root.style, { top: `${y}px`, bottom: `${-y}px`, left: `${x}px`, right: `${-x}px` });
  };
  const isDoc = (g: any) => !!g.raw && canView(g.url);
  const site = () => {
    const g = rows[i];
    if (isDoc(g)) {
      close(false);
      openDoc(v, g.raw, () => v.retail(v.ctx.tails));
    } else if (g.url) window.open(g.url, "_blank", "noopener");
    else toast(t("Esta notícia não tem link", "This story has no link"));
  };
  const go = (d: number) => {
    if (i + d < 0 || i + d >= rows.length) return;
    closeOwnMenu();
    i += d;
    render(true);
  };
  /** Close a menu only when it is the reader's own (Send / Actions), never one open elsewhere. */
  function closeOwnMenu() {
    const a = menuAnchor();
    if (a && root.contains(a)) closeMenu();
  }
  /** Text with the keyword highlighted. */
  const mark = (text: string): (string | HTMLElement)[] => {
    if (!word || !text) return [text];
    const out: (string | HTMLElement)[] = [];
    const low = text.toLowerCase();
    let k = 0;
    for (let j = low.indexOf(word); j >= 0; j = low.indexOf(word, j + word.length)) {
      out.push(text.slice(k, j), el("mark", { class: "nwr-mark" }, text.slice(j, j + word.length)));
      k = j + word.length;
    }
    out.push(text.slice(k));
    return out;
  };
  const kw = el("input", { class: "nwr-kw", placeholder: t("Buscar por palavra-chave", "Search by Keyword"), spellcheck: "false" }) as HTMLInputElement;
  kw.addEventListener("input", () => { word = kw.value.trim().toLowerCase(); render(false); });
  kw.addEventListener("keydown", (e) => { if (e.key !== "Escape") e.stopPropagation(); });
  let kwFocus = false;  // the box had the focus (it is moved on every redraw, which may drop the focus with it)
  kw.addEventListener("focus", () => { kwFocus = true; });
  kw.addEventListener("blur", () => { if (kw.isConnected && root.isConnected) kwFocus = false; });

  const articles = new Map<string, string | null>();
  function render(top: boolean) {
    const g = rows[i];
    if (top) noteRead(g);
    const vd = verdictOf(g.key);
    const rv = rated(vd, prefs); // score and reason only while rating is on
    const focused = root.contains(document.activeElement);
    const kwHad = kwFocus || document.activeElement === kw;
    const k0 = kw.selectionStart, k1 = kw.selectionEnd;
    const when = g.published_at ?? g.collected_at ?? g.latest;
    // copy, e-mail draft, note, SALT alert, related news (NSE / CN), the document (DOCV); IB messages are out of scope
    const send = (): MenuItem[] => shareItems(v, story(g), () => render(false));
    const actions = (): MenuItem[] => [
      { label: isDoc(g) ? t("Abrir documento", "Open document") : t("Abrir no site (Enter)", "Open on site (Enter)"), disabled: !g.url && !isDoc(g), run: site },
      { label: t("Voltar à lista (Esc)", "Back to the list (Esc)"), run: () => close() },
      { label: t("Traduzir título e lead (IA)", "Translate title and lead (AI)"), checked: showTr, sep: true, run: toggleTr },
      ...(vd?.tr ? [{ label: t("Manchete original", "Original headline"), checked: original, sep: true, run: () => { original = true; render(false); } },
                    { label: t("Manchete traduzida (IA)", "Translated headline (AI)"), checked: !original, run: () => { original = false; render(false); } }] as MenuItem[] : []),
    ];
    const act = (label: string, title: string, run: (a: HTMLElement) => void, o: { disabled?: boolean; arrow?: boolean } = {}) =>
      el("button", { type: "button", class: "fa-act", title, disabled: o.disabled, onmousedown: (e: Event) => e.preventDefault(),
                     onclick: (e: Event) => run(e.currentTarget as HTMLElement) }, label, o.arrow ? el("span", { class: "fa-dd" }, "▾") : null);
    fill(bar, el("div", { class: "fa-head" }, el("div", { class: "fa-bar" },
      act(t("◂ Voltar", "◂ Back"), t("Voltar à lista (Esc)", "Back to the list (Esc)"), () => close()),
      act(t("Anterior", "Previous"), t("Notícia anterior (↑)", "Previous story (↑)"), () => go(-1), { disabled: i === 0 }),
      act(t("Próxima", "Next"), t("Próxima notícia (↓)", "Next story (↓)"), () => go(1), { disabled: i >= rows.length - 1 }),
      act(t("Enviar", "Send"), t("Copiar, e-mail, nota, alerta, relacionadas", "Copy, e-mail, note, alert, related"), (b) => openMenu(b, send(), { plain: true, cls: "fa-menu" }), { arrow: true }),
      act(t("Ações", "Actions"), t("Ações da notícia", "Story actions"), (b) => openMenu(b, actions(), { plain: true, cls: "fa-menu" }), { arrow: true }),
      el("span", { class: "fa-title" }, t(`${i + 1} de ${rows.length}`, `${i + 1} of ${rows.length}`)))));
    const lead = g.summary ?? g.raw?.summary;
    const articleId = g.brapi_id;
    if (articleId && !articles.has(articleId)) {
      articles.set(articleId, null);
      void api(`/api/news/${encodeURIComponent(articleId)}`, { signal: v.signal }).then((data) => {
        articles.set(articleId, data.results?.[0]?.article ?? "");
        if (!v.signal.aborted && rows[i]?.brapi_id === articleId) render(false);
      }, () => {
        articles.set(articleId, "");
        if (!v.signal.aborted && rows[i]?.brapi_id === articleId) render(false);
      });
    }
    const keep = top ? 0 : doc.scrollTop;
    const others = rows.slice(i + 1, i + 6);
    const sideEl = side ? el("aside", { class: "nwr-side" },
      el("div", { class: "nwr-stabs", role: "tablist" },
        el("button", { type: "button", role: "tab", class: tab === "home" ? "on" : "", "aria-selected": String(tab === "home"), onclick: () => { tab = "home"; render(false); } }, t("Início", "Home")),
        el("button", { type: "button", role: "tab", class: tab === "notes" ? "on" : "", "aria-selected": String(tab === "notes"), onclick: () => { tab = "notes"; render(false); } },
          t("Anotações", "Annotations"), notesOf(story(g)).length ? el("span", { class: "nwr-cnt" }, ` ${notesOf(story(g)).length}`) : null)),
      ...(tab === "notes" ? notesPane(g) : [
      rv && (rv.score != null || rv.why) ? el("div", { class: "nwr-sh" }, t("Relevância IA", "AI relevance"), el("span", { class: "nwr-cnt" }, rv.score != null ? ` ${rv.score}/5` : "")) : null,
      rv && (rv.score != null || rv.why) ? el("div", { class: "nwr-si nwr-ai" }, relBars(rv), el("span", { class: "nwr-why" }, rv.why || ""),
        el("span", { class: "nwr-ailbl" }, `${t("IA", "AI")} · ${aiState.model}`)) : null,
      g.tickers?.length ? el("div", { class: "nwr-sh" }, t("Dados de apoio", "Supporting Data")) : null,
      g.tickers?.length ? el("div", { class: "nwr-si" }, ...g.tickers.map((tk: string) => el("a", { href: "#", class: "tkchip", "data-sec": tk, title: t(`Carregar ${tk} no grupo`, `Load ${tk} into the group`),
        onclick: (e: Event) => { e.preventDefault(); v.link(tk); } }, tk))) : null,
      g.others?.length ? el("div", { class: "nwr-sh" }, t("Também em", "Also in"), el("span", { class: "nwr-cnt" }, ` ${g.others.length}`)) : null,
      ...(g.others ?? []).map((o: any) => el("div", { class: "nwr-si" }, o.url
        ? el("a", { href: o.url, target: "_blank", rel: "noopener noreferrer", class: "nwr-o", title: o.url }, el("b", {}, o.publisher), " ", o.title)
        : el("span", { class: "nwr-o" }, el("b", {}, o.publisher), " ", o.title))),
      others.length ? el("div", { class: "nwr-sh" }, t("Notícias atuais", "Current News")) : null,
      ...others.map((o: any, k: number) => el("div", { class: "nwr-si nwr-cur", role: "button", title: o.title, onclick: () => go(k + 1) },
        ...headlineText(o.title, verdictOf(o.key), { translate: !original })))])) : null;
    const tr = translated.get(trKey(g)), ts = trState.get(trKey(g));
    const trBox = !showTr ? null : el("div", { class: "nwr-tr" }, el("span", { class: "nwr-k" }, t("Tradução (IA)", "Translation (AI)")),
      tr ? [el("p", { class: "nwr-trh" }, tr.title), tr.lead ? el("p", {}, tr.lead) : null,
        el("span", { class: "nwr-ailbl" }, `${aiState.model || "AI"}${tr.cached ? t(" · em cache", " · cached") : tr.cost ? ` · US$ ${tr.cost.toFixed(4)}` : ""}`)]
        : ts?.pending ? el("p", { class: "nwr-ailbl" }, t("Traduzindo…", "Translating…"))
          : ts?.error ? (!ts.consent && /chave|_key|api key/i.test(ts.error) ? aiKeyCard({ why: errText({ message: ts.error }), compact: true })
            : el("p", { class: "down" }, errText({ message: ts.error }), " ",
              ts.consent ? el("button", { type: "button", class: "nwr-sb", onclick: () => void import("./ai").then((m) => m.openConsent()) }, t("Ver e concordar", "Review and agree")) : null,
              el("button", { type: "button", class: "nwr-sb", onclick: () => { trState.delete(trKey(g)); void translate(g); } }, t("Tentar de novo", "Retry"))))
          : null);
    fill(doc,
      el("div", { class: "nwr-date" }, el("span", { title: fullTime(when) }, fullTime(when) || storyTime(when)), ` [${g.publisher}]`,
        REGIONS[g.region] ? el("span", { class: "nwr-reg" }, ` ${t(...REGIONS[g.region])}`) : null,
        g.kind === "oficial" && g.category ? el("span", { class: g.alert ? "nwr-alert" : "nwr-cat" }, ` ${g.category}`) : g.alert ? el("span", { class: "nwr-alert" }, ` ${t("Alerta", "Alert")}`) : null,
        el("span", { class: "nwr-gap" }),
        el("button", { type: "button", class: `nwr-fs${big ? " on" : ""}`, title: t("Texto maior", "Larger text"), onclick: () => { big = true; render(false); } }, "A˄"),
        el("button", { type: "button", class: `nwr-fs${big ? "" : " on"}`, title: t("Texto normal", "Normal text"), onclick: () => { big = false; render(false); } }, "A")),
      el("h2", { class: `nwr-h${rv?.score === 5 ? " hot" : ""}${(rv?.score ?? 0) >= 4 ? " nws-imp" : ""}` }, ...(vd?.tr && !original ? headlineText(g.title, vd, { translate: !original }) : mark(g.title))),
      el("div", { class: "nwr-kwbar" }, kw),
      el("div", { class: "nwr-strip" },
        el("button", { type: "button", class: "nwr-sb", onclick: () => { side = !side; render(false); } }, t("Barra lateral", "Sidebar"), side ? " «" : " »"),
        el("button", { type: "button", class: "nwr-sb", disabled: !g.url && !isDoc(g), onclick: site }, isDoc(g) ? t("⎘ Abrir documento", "⎘ Open document") : t("⎘ Abrir no site", "⎘ Open on site")),
        el("button", { type: "button", class: "nwr-sb", onclick: () => void copyText(`${g.title}${g.url ? `\n${g.url}` : ""}`, t("Copiado", "Copied")) }, t("⤓ Copiar", "⤓ Copy")),
        el("button", { type: "button", class: `nwr-sb${showTr ? " on" : ""}`, "aria-pressed": String(showTr), title: t("Traduz título e lead com a sua chave de IA (um clique, guardado em cache)", "Translates the title and lead with your AI key (one click, cached)"), onclick: toggleTr }, t("文A Traduzir", "文A Translate"))),
      el("div", { class: `nwr-cols${side ? "" : " noside"}${big ? " big" : ""}` },
        sideEl,
        el("article", { class: "nwr-story" },
          articleId ? el("div", { class: "nwr-lead", style: { whiteSpace: "pre-wrap" } },
            articles.get(articleId) ?? t("Carregando matéria...", "Loading article...")) : null,
          lead ? el("p", { class: "nwr-lead" }, ...mark(lead))
            : el("p", { class: "nwr-lead none" }, t("O feed não traz lead para esta manchete: a matéria está no site do veículo.",
                                                    "The feed carries no lead for this headline: the story is on the outlet's site.")),
          vd?.tr && !original ? el("p", { class: "nwr-orig" }, el("span", { class: "nwr-k" }, "Original: "), g.title) : null,
          trBox,
          el("p", { class: "nwr-foot" }, t("Só título, lead e link (termos do RSS) — a matéria completa abre no site do veículo.",
                                           "Title, lead and link only (RSS terms) — the full story opens on the outlet's site.")))));
    doc.scrollTop = keep;
    if (kwHad) {
      kw.focus({ preventScroll: true });
      if (k0 != null) kw.setSelectionRange(k0, k1 ?? k0);
    } else if (focused && !root.contains(document.activeElement)) doc.focus({ preventScroll: true }); // a focused ticker was redrawn
  }

  /** Close the reader; `follow` leaves the list's selection on the story being read. */
  function close(follow = true) {
    if (closed) return;
    closeOwnMenu();
    closed = true;
    obs.disconnect();
    v.signal.removeEventListener("abort", onAbort);
    if (openIn.get(v.body) === drop) openIn.delete(v.body);
    const focused = root.contains(document.activeElement);
    root.remove();
    panelEl?.classList.remove("nwr-open");
    v.body.style.overflow = overflow;
    // Unless the list was drawn again meanwhile, its rows are `rows` in order (the feed table is not sortable).
    const tr = follow && list?.isConnected ? list.querySelector("tbody")?.children[i] as HTMLElement | undefined : undefined;
    if (tr) {
      list!.querySelectorAll("tr.sel").forEach((x) => x.classList.remove("sel"));
      tr.classList.add("sel");
      tr.scrollIntoView({ block: "nearest" });
    }
    if (focused) v.body.focus({ preventScroll: true });
  }
  const drop = () => close(false);
  const onAbort = () => close(false);

  root.addEventListener("keydown", (e) => {
    if (e.ctrlKey || e.altKey || e.metaKey) return; // Ctrl+C, Alt+←, Ctrl+1…9 keep their panel and terminal meaning
    if (e.key === "Escape") close();
    else if (e.key === "ArrowUp") go(-1);
    else if (e.key === "ArrowDown") go(1);
    else if (e.key === "Enter" && !(e.target as Element).closest("a, button")) site(); // Enter on a link or button is its own
    else return;
    e.preventDefault();
    e.stopPropagation(); // the panel's and the terminal's keys don't see these
  });

  // The list under the reader is drawn again on the 60 s refresh and when AI verdicts arrive (fill() empties the
  // body): put the reader back on top, with the verdict that may have come in. Anything else taking the body (a new
  // render, a filing, an error, the empty state) closes it.
  const obs = new MutationObserver(() => {
    if (root.isConnected || closed) return;
    if (v.signal.aborted || !v.body.querySelector("table[data-numbered], [data-stories]")) return close(false);
    v.body.append(root);
    pin();
    render(false);
    if (!document.activeElement || document.activeElement === document.body) doc.focus({ preventScroll: true });
  });

  v.body.style.position = "relative";
  v.body.style.overflow = "hidden"; // the list stays put under the reader, which scrolls on its own
  // The reader is its own screen (NSN): the list's bars (toolbar, search, menu row) step aside while it is open.
  const panelEl = v.body.closest(".panel");
  panelEl?.classList.add("nwr-open");
  v.body.append(root);
  pin();
  render(true);
  doc.focus({ preventScroll: true });
  obs.observe(v.body, { childList: true });
  v.signal.addEventListener("abort", onAbort, { once: true });
  openIn.set(v.body, drop);
}
