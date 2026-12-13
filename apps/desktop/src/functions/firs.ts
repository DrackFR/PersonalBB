// FIRS — First Word: the live wire in the terminal's layout: action bar (Actions ▾ | Custom Searches | Languages ▾ … ⇗ First
// Word), desk tabs (N.A. Equities | Markets Live | Morning | Insight ⚙), the amber filter box with one combined chip, ⊗ and
// Global Macro News, and dense rows with time, headline, blue ticker line, the lead as bullets with "... More", and the
// envelope and flag. Data: /api/firs (newspages.py): each desk is a different wire. Only the feed's own lead is shown as
// text; a document the viewer opens (Fed, ECB, BCB, SEC…) expands to its real paragraphs. Data Wire rows (datawire.py)
// carry a structured body: amber lead, bullets, a compact table on the open row and blue links that run commands.
import { api, post, qs } from "../api";
import { register } from "../command";
import { dateTime, t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { needsKeyCard } from "../needskey";
import { numberKeys } from "../screen";
import { load, save, settings } from "../state";
import type { View } from "../types";
import { el, fill } from "../ui";
import { bodyParts, bulletText, bulletTip, chipText, dsFor, DW_KINDS, DW_PUBLISHER, isDataWire, kindShown, linkify, statusLines, tableModel, titleFor,
  type DsLink, type DwStory } from "./datawire-core";
import { check, docDialog, field, select } from "./docdialog";
import { canView, openDoc } from "./docview";
import { clock, DATE_RANGES, keep, leadParts, whenOf, type DateRange, type Filter, type Story } from "./news-core";
import {
  aiLine, alertDialog, clearFlags, collecting, errText, feedsDialog, flags, flipFlag, isAbort, isFlagged, metaText, rowCursor, searchItems, shareItems, sourcesDialog, translateItems,
  type SearchState,
} from "./newskit";
import { aiWanted, headlineText, newsPrefs, rankItems, rated, relClass, shownTr, verdictOf } from "./newsai";
import { openStory } from "./storyreader";
import { notedStories } from "./storynotes";
import "./news.css";
import "./firs.css";

type Desk = "na" | "live" | "morning" | "insight";
const DESKS: [id: Desk, tab: [string, string], chip: [string, string], what: [string, string]][] = [
  ["na", ["N.A. Equities", "N.A. Equities"], ["Ações da América do Norte", "North America Equities"], ["Notícias dos EUA de todos os feeds, 8-K de companhias listadas (EDGAR) e Finnhub com chave", "US stories of every feed, 8-K filings of listed companies (EDGAR) and Finnhub with a key"]],
  ["live", ["Markets Live", "Markets Live"], ["Markets Live", "Markets Live"], ["O que mexe com mercados, de todas as regiões", "What moves markets, all regions"]],
  ["morning", ["Morning", "Morning"], ["Manhã", "Morning Briefing"], ["Notícias de hoje entre 00:00 e 10:00 e o resumo do HERMES", "Today's stories from 00:00 to 10:00 and the HERMES brief"]],
  ["insight", ["Insight", "Insight"], ["Análises", "Market Insight"], ["Opinião, pesquisa, newsletters e discursos de bancos centrais", "Opinion, research, newsletters and central-bank speeches"]]];
const REGIONS: [id: string, tail: string, pt: string, en: string][] = [["NA", "US", "EUA", "US"], ["BR", "BR", "Brasil", "Brazil"], ["EMEA", "EMEA", "EMEA", "EMEA"], ["APAC", "APAC", "Ásia-Pacífico", "Asia Pacific"], ["CRYPTO", "CRYPTO", "Cripto", "Crypto"]];
const LANGS: [NonNullable<Filter["langs"]>, string, string][] = [["all", "Todos os idiomas", "All Languages"], ["en", "Inglês", "English"], ["pt", "Português", "Portuguese"], ["other", "Outros", "Other"]];

/** dwOff: Data Wire kinds turned off in ⚙ (datawire-core DW_KINDS). */
interface Prefs { macro: boolean; langs: NonNullable<Filter["langs"]>; hidden: string[]; every: number; size: "s" | "m" | "l"; desks: Desk[]; desk: Desk; tr: boolean; dwOff: string[] }
const PREFS_KEY = "pbb.firs.prefs";
const prefs0: Prefs = { macro: true, langs: "all", hidden: [], every: 60, size: "m", desks: ["na", "live", "morning", "insight"], desk: "live", tr: true, dwOff: [] };
const loadPrefs = (): Prefs => ({ ...prefs0, ...load<Partial<Prefs>>(PREFS_KEY, {}) });

/** What a panel keeps when its region or security changes. */
const keptPills = new Map<number, { pills: string[]; only: string[]; dates: DateRange }>();
/** A security typed before or after the function: AAPL.US, PETR4, BTC-USD.CRYPTO, SAP.DE.YF. */
const isSec = (x: string) => /^[A-Z0-9][A-Z0-9.\-]{0,10}\.(US|CRYPTO|YF)$/.test(x) || /^[A-Z]{4}\d{1,2}$/.test(x);

function tickerLabel(tk: string): string {
  if (tk.endsWith(".US")) return `${tk.slice(0, -3)} US`;
  if (tk.endsWith(".CRYPTO")) return `${tk.replace(/-USD\.CRYPTO$|\.CRYPTO$/, "")} CRYPTO`;
  if (tk.endsWith(".IDX")) return `${tk.slice(0, -4)} IDX`;
  if (!tk.includes(".")) return `${tk} BZ`;
  return tk;
}

interface DocText { state: "loading" | "ready" | "error"; paras: string[]; note: string }

/** Small filled glyphs of the bar and the rows (pop-out box, envelope, flag) as inline SVG, so they follow currentColor. */
const GLYPHS: Record<"pop" | "mail" | "flag", [viewBox: string, d: string]> = {
  pop: ["0 0 14 14", "M1 2h6v1.6H2.6v8.8h8.8V7.5H13V14H1zM8.5 0H14v5.5l-2-2-4.6 4.6-1.5-1.5 4.6-4.6z"],
  mail: ["0 0 16 13", "M0 0h16v1.2L8 6.6 0 1.2zM0 3l8 5.4L16 3v10H0z"],
  flag: ["0 0 16 13", "M1 0h14v9H5.5L1 13z"],
};
function glyph(name: keyof typeof GLYPHS, cls = ""): SVGSVGElement {
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", GLYPHS[name][0]);
  svg.setAttribute("aria-hidden", "true");
  if (cls) svg.setAttribute("class", cls);
  const path = document.createElementNS(NS, "path");
  path.setAttribute("d", GLYPHS[name][1]);
  svg.append(path);
  return svg;
}

register({
  name: "FIRS",
  aliases: ["FW"],
  title: ["First Word", "First Word"],
  tails: ["US", "BR", "EMEA", "APAC", "CRYPTO", "FLAGGED"],
  usage: "FIRS [US|BR|EMEA|APAC|CRYPTO|FLAGGED]  ·  <TICKER> FIRS",
  help: [
    "First Word: fio de notícias por mesa — N.A. Equities (EUA: imprensa, 8-K de listadas pela SEC, Finnhub com chave), Markets Live (o que mexe com mercados, todas as regiões), Morning (hoje, 00:00–10:00, com o resumo do HERMES) e Insight (opinião, pesquisa, newsletters e discursos de bancos centrais, com a leitura do KRNS). AAPL US FIRS filtra por ativo (com as manchetes do Yahoo); FIRS US/BR/EMEA/APAC/CRYPTO filtra a região. O texto é o lead do próprio feed; documentos de bancos centrais, SEC e CVM abrem os parágrafos reais em '... Mais'. Bandeira guarda a matéria (Custom Searches → Marcadas); envelope copia, abre rascunho de e-mail, anota, cria alerta. Languages filtra o idioma e traduz com a sua chave. Buscas salvas são as mesmas do TOP e do NSE. O Fio de dados (DW) escreve notas a partir de dados públicos, sem IA: ações de analistas (preço-alvo, recomendação, com o histórico da casa), resultados contra o consenso, grandes variações, dividendos e JCP, indicadores macro contra o consenso e fusões; ⚙ escolhe os tipos. ↑ ↓ movem a seleção, Enter abre.",
    "First Word: a news wire by desk — N.A. Equities (US: press, 8-K filings of listed companies from the SEC, Finnhub with a key), Markets Live (what moves markets, all regions), Morning (today, 00:00–10:00, with the HERMES brief) and Insight (opinion, research, newsletters and central-bank speeches, with the KRNS reading). AAPL US FIRS filters by security (with Yahoo's headlines); FIRS US/BR/EMEA/APAC/CRYPTO filters the region. The text is the feed's own lead; documents of central banks, the SEC and CVM open their real paragraphs under '... More'. The flag keeps the story (Custom Searches → Flagged); the envelope copies, drafts an e-mail, takes a note, creates an alert. Languages filters the language and translates with your key. Saved searches are shared with TOP and NSE. The Data Wire (DW) writes items from public data, without AI: analyst actions (targets, ratings, with the firm's track record), earnings vs. estimates, large moves, dividends, macro prints vs. consensus and M&A; ⚙ picks the kinds. ↑ ↓ move the selection, Enter opens.",
  ],
  async render(v: View) {
    const tails = v.ctx.tails.map((x) => x.toUpperCase());
    const region = REGIONS.find(([, tail]) => tails.includes(tail));
    const flagged = tails.includes("FLAGGED");
    // "AAPL US FIRS" / "FIRS AAPL US" (command.ts keeps the security with the panel) or a security typed as a tail
    const sec = (v.ctx.security ?? tails.find(isSec) ?? "").toUpperCase();
    const P = loadPrefs();
    const keepPrefs = (p: Partial<Prefs>) => { Object.assign(P, p); save(PREFS_KEY, P); };
    let desk: Desk = P.desks.includes(P.desk) ? P.desk : P.desks[0] ?? "live";
    const st = keptPills.get(v.panelId) ?? { pills: [], only: [], dates: "all" as DateRange };
    keptPills.set(v.panelId, st);
    let prefs = { ...newsPrefs(), min: 0 };
    let data: any = null, loadErr: unknown = null, seq = 0;
    let hermes: any = null, listener: Story[] | null = null, listenerErr = "";
    const expanded = new Set<string>();
    const docs = new Map<string, DocText>();

    /** Another region, security or the flagged list: the region first, so the security is read as one ("FIRS US AAPL.US"); a
     *  command line, since the panel's own security is only replaced (or dropped) by running FIRS again. */
    const retail = (o: { region?: string; sec?: string; flagged?: boolean }) =>
      v.run(["FIRS", ...(o.region ? [o.region] : []), ...(o.flagged ? ["FLAGGED"] : []), ...(o.sec ? [o.sec] : [])].join(" "));

    // ---- action bar
    const current = (): SearchState => ({ terms: [...st.pills, ...(input.value.trim() ? [input.value.trim()] : [])], sources: st.only, dates: st.dates, ticker: sec || undefined });
    const applySearch = (s: SearchState) => {
      st.pills = [...s.terms];
      st.only = [...s.sources];
      st.dates = s.dates;
      input.value = "";
      if ((s.ticker ?? "") !== sec || flagged) return retail({ sec: s.ticker, region: region?.[1] });
      paintBar();
      paint();
    };
    const dwOnly = () => st.only.length === 1 && st.only[0] === DW_PUBLISHER;
    const searchMenu = () => searchItems(v, { current, apply: applySearch, presets: [
      { label: `${t("Marcadas", "Flagged")} (${flags().length})`, checked: flagged, sep: true, run: () => retail({ flagged: !flagged }) },
      { label: t("Só o Fio de dados (DW)", "Data Wire only (DW)"), checked: dwOnly(), run: () => { st.only = dwOnly() ? [] : [DW_PUBLISHER]; paintBar(); paint(); } },
      { label: t("Todas as regiões", "All regions"), checked: !region && !flagged, head: t("Regiões", "Regions"), sep: true, run: () => retail({ sec }) },
      ...REGIONS.map(([id, tail, pt, e]): MenuItem => ({ label: `${t(pt, e)} (FIRS ${tail})`, checked: region?.[0] === id, run: () => retail({ region: tail, sec }) }))] });
    const actionsMenu = (): MenuItem[] => [
      { label: t("Atualizar o fio", "Refresh the wire"), run: () => void refresh() },
      { label: t("Exportar CSV", "Export CSV"), disabled: !rows.length, run: () => v.exportCsv?.() },
      { label: t("Resumo por IA (últimas 24 h)", "AI brief (last 24 h)"), run: () => void import("./ai").then((m) => m.newsBrief(v, sec && !sec.includes(".") ? sec : undefined, false, st.pills.join(";") || undefined)) },
      { label: t("Criar alerta com este filtro…", "Create an alert from this filter…"), sep: true, run: () => alertDialog(v, { words: st.pills.join(", "), ticker: sec, note: "FIRS" }) },
      { label: t("Notas em matérias…", "Notes on stories…"), disabled: !notedStories().length, run: notesList },
      { label: t("Limpar as bandeiras", "Clear the flags"), disabled: !flags().length, run: () => { if (confirm(t("Retirar todas as bandeiras?", "Remove every flag?"))) { clearFlags(); paint(); } } },
      { label: t("Fontes nesta tela…", "Sources on this screen…"), sep: true, run: openSources },
      { label: t("Feeds coletados…", "Collected feeds…"), run: () => feedsDialog(v) },
      { label: t("Principais notícias (TOP)", "Top News (TOP)"), sep: true, run: () => v.run("TOP") },
      { label: t("Busca de notícias (NSE)", "News search (NSE)"), run: () => v.run("NSE") },
    ];
    const langMenu = (): MenuItem[] => [
      ...LANGS.map(([k, pt, e]): MenuItem => ({ label: t(pt, e), checked: P.langs === k, run: () => { keepPrefs({ langs: k }); paintBar(); paint(); } })),
      ...translateItems(prefs, () => { prefs = { ...newsPrefs(), min: 0 }; paint(); void rankShown(); }).slice(0, 2).map((x, i): MenuItem => ({ ...x, sep: i === 0 })),
    ];
    const abtn = (label: string, items: () => MenuItem[], caret = false) => el("button", { type: "button", class: "firs-abtn", onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, items(), { plain: true }) },
      label, caret ? el("span", { class: "firs-caret", "aria-hidden": "true" }, "▼") : null);
    /** ⇗ First Word: the same wire in a new tab of this panel (keeps this one as it is). */
    const popOut = () => (v.newTab ? v.newTab({ ...v.ctx, tails: [...v.ctx.tails] }, "First Word") : retail({ sec, region: region?.[1], flagged }));
    const actBar = el("div", { class: "firs-actbar" }, abtn(t("Ações", "Actions"), actionsMenu, true), abtn(t("Buscas salvas", "Custom Searches"), searchMenu), abtn(t("Idiomas", "Languages"), langMenu, true),
      el("button", { type: "button", class: "firs-title", title: t("Abrir o First Word numa nova aba", "Open First Word in a new tab"), onclick: popOut }, glyph("pop", "firs-pop"), "First Word"));
    function openSources() {
      sourcesDialog(v, { pubs: data?.publishers ?? [], hidden: P.hidden, set: (h) => { keepPrefs({ hidden: h }); paint(); } });
    }
    function notesList() {
      const list = notedStories();
      docDialog(v, t("Notas em matérias", "Notes on stories"), [el("div", { class: "dd-list" }, ...list.map((n) => el("button", { type: "button", class: "dd-item", title: n.url, onclick: () => { const m = /^pbb:aiod:([^:]+):/.exec(n.url); if (m) { v.run(`${m[1]} AIOD`); return; } window.open(n.url, "_blank", "noopener"); } },
        el("span", {}, n.title), el("span", { class: "dd-sub" }, `${n.publisher} · ${n.n} · ${dateTime(n.at)}`))))]);
    }
    /** ⚙: the wire's own settings. */
    function settingsDialog() {
      const boxes = DESKS.map(([id, tab, , what]) => { const c = check(`${t(...tab)} — ${t(...what)}`, P.desks.includes(id)); return { id, ...c }; });
      const every = select(String(P.every), [["30", "30 s"], ["60", "1 min"], ["120", "2 min"], ["300", "5 min"]]);
      const size = select(P.size, [["s", t("Pequeno", "Small")], ["m", t("Normal", "Normal")], ["l", t("Grande", "Large")]]);
      const kinds = DW_KINDS.map(([k, pt, en]) => ({ k, ...check(t(pt, en), !P.dwOff.includes(k)) }));
      const dwSt = data?.datawire;
      const dwNote = el("div", { class: "dd-sub" }, dwSt?.mode === "fixtures" ? t("Modo fixtures: notas fictícias da DEMO3.", "Fixtures mode: fictitious DEMO3 items.")
        : [dwSt?.on_demand_only ? t("Perfil de desenvolvimento/teste: a varredura do Yahoo, dividendos e M&A só rodam com 'Gerar agora'.", "Dev/test profile: the Yahoo sweep, dividends and M&A run only with 'Generate now'.") : "",
          ...statusLines(dwSt, (iso) => dateTime(iso))].filter(Boolean).join(" · ") || t("Sem rodadas ainda.", "No run yet."));
      const runNow = el("button", { type: "button", class: "bb-modal-btn", onclick: async (e: Event) => {
        const b = e.currentTarget as HTMLButtonElement;
        b.disabled = true;
        try { await post("/api/datawire/run", {}, {}, { signal: v.signal }); dwNote.textContent = t("Gerando… as notas aparecem na próxima atualização.", "Generating… items appear on the next refresh."); }
        catch (err) { if (!isAbort(err)) dwNote.textContent = errText(err); }
        finally { b.disabled = false; }
      } }, t("Gerar agora", "Generate now"));
      const d = docDialog(v, t("Configurar o First Word", "Set up First Word"), [el("div", { class: "dd-sect" }, t("Mesas", "Desks")), ...boxes.map((b) => b.row), field(t("Atualizar a cada", "Refresh every"), every), field(t("Tamanho do texto", "Text size"), size),
        el("div", { class: "dd-sect" }, t("Fio de dados (sem IA, de dados públicos)", "Data Wire (no AI, from public data)")), ...kinds.map((b) => b.row), dwNote, el("div", { class: "dd-row" }, runNow),
        el("div", { class: "dd-row" }, el("button", { type: "button", class: "bb-modal-btn", onclick: () => { d.close(); openSources(); } }, t("Fontes nesta tela…", "Sources on this screen…")),
          el("button", { type: "button", class: "bb-modal-btn", onclick: () => { d.close(); feedsDialog(v); } }, t("Feeds coletados…", "Collected feeds…")),
          el("button", { type: "button", class: "bb-modal-btn", onclick: () => { d.close(); v.run("NEWS FONTES"); } }, t("Feed Brasil (NEWS FONTES)", "Brazil feed (NEWS FONTES)")))],
        [{ label: t("Salvar", "Save"), primary: true, run: () => {
          const ds = boxes.filter((b) => b.box.checked).map((b) => b.id);
          if (!ds.length) throw new Error(t("Escolha ao menos uma mesa", "Choose at least one desk"));
          keepPrefs({ desks: ds, every: Number(every.value), size: size.value as Prefs["size"], dwOff: kinds.filter((b) => !b.box.checked).map((b) => b.k) });
          if (!ds.includes(desk)) { desk = ds[0]; void refresh(true); }
          feed.dataset.size = P.size;
          paintTabs();
          paintBar();
          paint();
        } }]);
    }

    // ---- desk tabs
    const tabBar = el("div", { class: "firs-tabs", role: "tablist" });
    function paintTabs() {
      fill(tabBar, ...DESKS.filter(([id]) => P.desks.includes(id)).map(([id, tab, , what]) => el("button", { type: "button", role: "tab", class: `firs-tab${desk === id && !flagged ? " on" : ""}`, title: t(...what),
        "aria-selected": String(desk === id && !flagged), onclick: () => { if (flagged) { keepPrefs({ desk: id }); retail({ sec }); return; } if (desk === id) return; desk = id; keepPrefs({ desk: id }); data = null; paintTabs(); paintBar(); paint(); void refresh(true); } }, t(...tab))),
        el("button", { type: "button", class: "firs-gear tg-gear", title: t("Mesas, intervalo, texto e fontes", "Desks, interval, text and sources"), onclick: settingsDialog }, "⚙"));
    }

    // ---- filter box
    const input = el("input", { class: "firs-fin", placeholder: t("Filtrar o fio…", "Add filter…"), spellcheck: "false", "aria-label": t("Filtrar o fio", "Filter the wire") }) as HTMLInputElement;
    input.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key === "Enter" && input.value.trim()) {
        const x = input.value.trim().toUpperCase();
        // an unmistakable security becomes the security filter (exact tickers), anything else a word
        if (isSec(x) && x !== sec) return retail({ sec: x, region: region?.[1] });
        st.pills.push(input.value.trim());
        input.value = "";
        paintBar();
        paint();
      } else if (e.key === "Backspace" && !input.value && st.pills.length) { st.pills.pop(); paintBar(); paint(); }
      else if (e.key === "Escape") input.blur();
    });
    input.addEventListener("input", () => paint());
    const macroCk = el("input", { type: "checkbox", class: "firs-mck", checked: P.macro }) as HTMLInputElement;
    macroCk.onchange = () => { keepPrefs({ macro: macroCk.checked }); paint(); };
    const pillBox = el("div", { class: "firs-pills" });
    const aiHost = el("div", { class: "nwk-ailine" });
    /** The filter box as the reference draws it: one chip with every facet (desk, region, security, language, sources,
     *  dates) truncated with an ellipsis, a menu on it to drop one facet, the typed words as their own chips, the input and
     *  ⊗ at the right end. */
    function paintBar() {
      const d = DESKS.find(([id]) => id === desk)!;
      const facets: { text: string; drop?: () => void }[] = [
        { text: flagged ? t("Marcadas", "Flagged") : t(...d[2]), drop: flagged ? () => retail({}) : undefined },
        ...(region ? [{ text: t(region[2], region[3]), drop: () => retail({ sec }) }] : []),
        ...(sec ? [{ text: tickerLabel(sec), drop: () => retail({ region: region?.[1] }) }] : []),
        ...(P.langs !== "all" ? [{ text: t(...(LANGS.find(([k]) => k === P.langs)!.slice(1) as [string, string])), drop: () => { keepPrefs({ langs: "all" }); paintBar(); paint(); } }] : []),
        ...(st.only.length ? [{ text: dwOnly() ? t("Fio de dados", "Data Wire") : st.only.slice(0, 2).join(", ") + (st.only.length > 2 ? ` +${st.only.length - 2}` : ""), drop: () => { st.only = []; paintBar(); paint(); } }] : []),
        ...(st.dates !== "all" ? [{ text: ((r) => (r ? t(r[1], r[2]) : st.dates))(DATE_RANGES.find(([k]) => k === st.dates)), drop: () => { st.dates = "all"; paintBar(); paint(); } }] : []),
      ];
      const label = chipText(facets.map((f) => f.text));
      const drops = facets.filter((f) => f.drop);
      const chipMenu = (e: Event) => {
        if (!drops.length) return;
        openMenu(e.currentTarget as HTMLElement, drops.map((f): MenuItem => ({ label: `${t("Remover", "Remove")}: ${f.text}`, run: f.drop! })), { plain: true });
      };
      const any = st.pills.length || st.only.length || sec || region || flagged || st.dates !== "all" || P.langs !== "all";
      fill(pillBox,
        el("button", { type: "button", class: "firs-chip firs-chipall", title: drops.length ? `${label}
${t("Clique para remover um filtro", "Click to remove a filter")}` : label, onclick: chipMenu }, el("span", { class: "firs-chiptx" }, label)),
        ...st.pills.map((p, i) => el("span", { class: "firs-chip" }, p, el("button", { type: "button", class: "firs-cx", title: t("Remover", "Remove"), onclick: () => { st.pills.splice(i, 1); paintBar(); paint(); } }, "×"))),
        input,
        el("button", { type: "button", class: "firs-clr", title: t("Limpar filtros", "Clear filters"), disabled: !any, onclick: clearFilters }, "×"));
    }
    function clearFilters() {
      st.pills = [];
      st.only = [];
      st.dates = "all";
      input.value = "";
      macroCk.checked = true;
      keepPrefs({ langs: "all", macro: true, hidden: [] });
      if (sec || region || flagged) return retail({});
      paintBar();
      paint();
    }
    v.tool.replaceChildren(el("div", { class: "firs-head" }, actBar, tabBar, el("div", { class: "firs-fbar" }, pillBox, el("label", { class: "firs-macro", title: t("Incluir notícias e indicadores de macro (juros, inflação, fiscal, câmbio, PIB, emprego)", "Include macro news and prints (rates, inflation, fiscal, FX, GDP, jobs)") }, macroCk, t("Notícias macro globais", "Global Macro News"))), aiHost));

    // ---- the wire
    const notes = el("div", { class: "firs-notes" });
    const feed = el("div", { class: "firs-feed", "data-stories": "", "data-size": P.size });
    v.body.replaceChildren(notes, feed);
    let rows: Story[] = [];
    const source = (): Story[] => {
      if (flagged) return flags().map((f) => f.story ?? ({ key: f.key, source: "", publisher: f.publisher, code: "", group: "press", kind: "", title: f.title, url: f.url, published_at: f.at, latest: f.at, topics: [], cats: [], tickers: [], others: [], outlets: 1, regions: [] } as Story));
      const items: Story[] = data?.items ?? [];
      if (desk !== "insight" || region || sec || !listener?.length) return items;
      const have = new Set(items.map((s) => s.url));
      return [...items, ...listener.filter((s) => !have.has(s.url))].sort((a, b) => (Date.parse(b.latest ?? "") || 0) - (Date.parse(a.latest ?? "") || 0));
    };
    const visible = () => source().filter((s) => {
      if (!P.macro && s.macro && !flagged) return false;
      if (!flagged && !kindShown(s as DwStory, P.dwOff)) return false;
      const vd = verdictOf(s.key);
      return keep(s, { terms: [...st.pills, ...(input.value.trim() ? [input.value.trim()] : [])], hidden: flagged ? [] : P.hidden, only: st.only, dates: st.dates, langs: P.langs }, settings.tz, { tr: shownTr(vd, prefs), lang: vd?.lang });
    });
    const openItem = (i: number) => {
      const s = rows[i];
      if (s.raw && canView(s.url)) openDoc(v, { ...s.raw, link: s.url! }, () => v.retail(v.ctx.tails));
      else openStory(v, rows, i, prefs);
    };
    numberKeys(v, (n) => (rows[n - 1] ? (openItem(n - 1), true) : false));
    const cursor = rowCursor(v, feed);
    const lang = (): "pt" | "en" => (settings.lang === "en" ? "en" : "pt");
    const runLink = (l: DsLink) => (e: Event) => {
      e.stopPropagation();
      if (l.cmd) v.run(l.cmd);
      else if (l.url) window.open(l.url, "_blank", "noopener");
    };
    const linkBtn = (l: DsLink, text = l.label) => el("button", { type: "button", class: "firs-link", title: l.tip ?? l.cmd ?? l.url ?? "", onclick: runLink(l) }, text);
    /** Text with the story's inline links (the firm, "rating calls", a related headline) as blue buttons. */
    const linked = (text: string, links: readonly DsLink[]) => linkify(text, links).map((g) => (g.link ? linkBtn(g.link, g.text) : g.text));
    /** A Data Wire row: link lines, the amber lead, bullets (a method in the tip), and on the open row the compact table. */
    function dsBody(s: DwStory): (HTMLElement | null)[] {
      const d = dsFor(s, lang());
      if (!d) return [];
      const open = expanded.has(s.key);
      const links = d.links ?? [];
      const tm = tableModel(d.table, lang());
      const toggle = (e: Event) => { e.stopPropagation(); if (open) expanded.delete(s.key); else expanded.add(s.key); paint(); };
      const more = tm ? el("button", { type: "button", class: "firs-more", onclick: toggle }, open ? ` ${t("Menos", "Less")}` : `... ${t("Mais", "More")}`) : null;
      const out: (HTMLElement | null)[] = [];
      for (const part of bodyParts(d, open)) {
        if (part === "head") out.push(...links.filter((l) => l.head).map((l) => el("div", { class: "firs-headlink" }, linkBtn(l))));
        else if (part === "lead") out.push(el("div", { class: "firs-body" }, ...linked(d.lead, links), d.bullets.some((b) => bulletText(b)) || open ? null : more));
        else if (part === "bullets") out.push(el("ul", { class: "firs-bullets" }, ...d.bullets.filter((b) => bulletText(b)).map((b, k, all) => el("li", { title: bulletTip(b) || null },
          ...linked(bulletText(b), links), bulletTip(b) ? el("span", { class: "firs-tip", "aria-label": bulletTip(b) }, " ⓘ") : null, k === all.length - 1 && !open ? more : null))));
        else if (part === "caption") out.push(el("div", { class: "firs-body" }, tm!.caption, open ? more : null));
        else if (part === "table") out.push(el("table", { class: "firs-tbl" },
          el("thead", {}, el("tr", {}, ...tm!.head.map((c) => el("th", { class: c.num ? "num" : "" }, c.text)))),
          el("tbody", {}, ...tm!.rows.map((r) => el("tr", {}, ...r.map((c) => el("td", { class: c.num ? "num" : "" }, c.text)))))), open && !tm!.caption ? el("div", { class: "firs-body" }, more) : null);
      }
      return out;
    }
    /** The real text of a document (central bank, SEC, CVM) for "... More"; a press story only has its lead. */
    async function loadDoc(s: Story) {
      if (docs.get(s.key)?.state === "ready" || docs.get(s.key)?.state === "loading") return;
      docs.set(s.key, { state: "loading", paras: [], note: "" });
      paint();
      try {
        const d = await api<any>(`/api/doc/text?${qs({ url: s.url! })}`, { signal: v.signal, timeoutMs: 60_000 });
        const paras = (d.blocks ?? []).filter((b: any) => !b.rows && (b.text ?? "").length > 60).slice(0, 8).map((b: any) => String(b.text));
        docs.set(s.key, { state: "ready", paras, note: paras.length ? `${d.source ?? s.publisher} · ${t("texto do documento", "document text")}` : t("O documento não tem texto legível aqui.", "The document has no readable text here.") });
      } catch (e) {
        if (isAbort(e)) return;
        docs.set(s.key, { state: "error", paras: [], note: errText(e) });
      }
      paint();
    }
    function body(s: Story, i: number): (HTMLElement | null)[] {
      if (isDataWire(s) && dsFor(s as DwStory, lang())) return dsBody(s as DwStory);
      const p = leadParts(s.summary), isOpen = expanded.has(s.key), viewable = !!s.url && canView(s.url);
      const long = p.body.length > 220;
      const text = !isOpen && long ? p.body.slice(0, 220).replace(/\s+\S*$/, "") : p.body;
      const d = docs.get(s.key);
      const more = viewable || long || p.cut;
      const toggle = (e: Event) => {
        e.stopPropagation();
        if (!isOpen && !viewable && !long) return openItem(i); // the feed cut the lead: the rest is on the outlet's page (reader)
        if (isOpen) expanded.delete(s.key);
        else expanded.add(s.key);
        if (!isOpen && viewable) void loadDoc(s);
        else paint();
      };
      // a lead the feed already cut ends in "…": no second ellipsis before "More"
      const dots = /(?:…|\.\.\.)\s*$/.test(text) ? " " : "... ";
      const btn = more ? el("button", { type: "button", class: "firs-more", onclick: toggle }, isOpen ? ` ${t("Menos", "Less")}` : `${dots}${t("Mais", "More")}`) : null;
      return [
        p.bullets.length ? el("ul", { class: "firs-bullets" }, ...p.bullets.map((b) => el("li", {}, b))) : null,
        text || btn ? el("div", { class: "firs-body" }, text, btn) : null,
        isOpen && viewable ? el("div", { class: "firs-doc" }, ...(d?.state === "ready" ? d.paras.map((x) => el("p", {}, x)) : []),
          el("div", { class: d?.state === "error" ? "down" : "muted" }, d?.state === "loading" ? t("Abrindo o documento…", "Opening the document…") : d?.note ?? "",
            d?.state === "error" ? el("button", { type: "button", class: "firs-more", onclick: (e: Event) => { e.stopPropagation(); docs.delete(s.key); void loadDoc(s); } }, t("Tentar de novo", "Retry")) : null)) : null,
      ];
    }
    function paint() {
      const y = v.body.scrollTop;
      // the redraw replaces every row: the focused one (or a control inside it) gets the focus back below, so Enter still opens it
      const active = document.activeElement as HTMLElement | null;
      const focusKey = active && feed.contains(active) ? active.closest<HTMLElement>("[data-row]")?.dataset.key : undefined;
      rows = visible();
      fill(notes, ...noteLines());
      fill(feed, ...(rows.length ? rows.slice(0, 250).map((s, i) => {
        const vd = verdictOf(s.key), rv = rated(vd, prefs), on = isFlagged(s.key), dwr = isDataWire(s), open = expanded.has(s.key);
        const title = dwr && !vd ? titleFor(s as DwStory, lang()) : s.title;
        return el("article", { class: `firs-row${on ? " flagged" : ""}${open ? " open" : ""}${dwr ? " dw" : ""} ${relClass(rv)}`, "data-row": "", "data-key": s.key, tabindex: "-1",
          onclick: (e: MouseEvent) => { if ((e.target as HTMLElement).closest("button, a, input") || String(window.getSelection?.() ?? "")) return; openItem(i); } },
          el("div", { class: "firs-idx" }, String(i + 1)),
          el("div", { class: "firs-time", title: whenOf(s) ? dateTime(whenOf(s)) : "" }, clock(whenOf(s), settings.tz)),
          el("div", { class: "firs-content" },
            el("div", { class: `firs-hl${s.alert ? " alert" : ""}`, role: "button", tabindex: "0", onclick: (e: Event) => { e.stopPropagation(); openItem(i); }, onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") { e.preventDefault(); e.stopPropagation(); openItem(i); } } },
              ...(dwr && !vd ? [title] : headlineText(s.title, vd, prefs)),
              dwr ? null : el("span", { class: "firs-src", title: s.others.length ? s.others.map((o) => o.publisher).join(", ") : s.publisher }, ` ${s.code || s.publisher}${s.others.length ? ` +${s.others.length}` : ""}`)),
            s.tickers.length ? el("div", { class: "firs-tks" }, ...s.tickers.slice(0, 5).map((tk) => el("button", { type: "button", class: "firs-tk", "data-sec": tk, title: t(`Carregar ${tk} no grupo`, `Load ${tk} into the link group`),
              onclick: (e: Event) => { e.stopPropagation(); v.link(tk); } }, tickerLabel(tk)))) : null,
            ...body(s, i)),
          el("div", { class: "firs-icons" },
            el("button", { type: "button", class: "firs-ic", title: t("Copiar, e-mail, nota, alerta…", "Copy, e-mail, note, alert…"), onclick: (e: Event) => { e.stopPropagation(); openMenu(e.currentTarget as HTMLElement, shareItems(v, s, paint), { plain: true, alignRight: true }); } }, glyph("mail")),
            el("button", { type: "button", class: `firs-ic${on ? " on" : ""}`, title: on ? t("Retirar a bandeira", "Remove the flag") : t("Marcar (fica em Custom Searches → Marcadas)", "Flag (kept in Custom Searches → Flagged)"), "aria-pressed": String(on),
              onclick: (e: Event) => { e.stopPropagation(); flipFlag(s); paint(); } }, glyph("flag"))));
      }) : [empty()]));
      cursor.restore();
      if (focusKey) feed.querySelector<HTMLElement>(`[data-row][data-key="${CSS.escape(focusKey)}"]`)?.focus({ preventScroll: true });
      v.body.scrollTop = y;
      fill(aiHost, aiLine(v, prefs));
      v.setExport(() => ({ name: "first_word", header: ["time", "headline", "translation", "tickers", "source", "lang", "summary", "url"],
        rows: rows.map((r) => [whenOf(r), r.title, shownTr(verdictOf(r.key), prefs), r.tickers.join(" "), r.publisher, r.lang ?? "", r.summary ?? "", r.url ?? ""]) }));
    }
    function noteLines(): (HTMLElement | null)[] {
      const out: (HTMLElement | null)[] = [];
      if (flagged) return out;
      if (loadErr && data) out.push(el("div", { class: "firs-note down" }, `${t("Última atualização falhou", "Last refresh failed")}: ${errText(loadErr)} `, el("button", { type: "button", class: "firs-more", onclick: () => void refresh() }, t("Tentar de novo", "Retry"))));
      if (data && collecting(data.meta)) out.push(el("div", { class: "firs-note" }, metaText(data.meta)));
      for (const e of data?.errors ?? []) {
        if (/SEC_USER_AGENT/.test(e.error)) out.push(needsKeyCard("edgar", "SEC EDGAR (8-K)", { run: (c) => v.run(c), why: errText({ message: e.error }), compact: true }));
        else out.push(el("div", { class: "firs-note down" }, `${e.source}: ${errText({ message: e.error })} `, el("button", { type: "button", class: "firs-more", onclick: () => void refresh() }, t("Tentar de novo", "Retry"))));
      }
      if (desk === "insight" && listenerErr) out.push(el("div", { class: "firs-note down" }, `KRNS: ${listenerErr}`));
      if (desk === "morning" && hermes) {
        const b = hermes.today;
        out.push(el("section", { class: "firs-brief" }, el("div", { class: "firs-brief-h" }, el("b", {}, "HERMES"), b ? ` · ${b.headline ?? t("Resumo de hoje", "Today's brief")} · ${dateTime(b.ts)}` : ` · ${t("nada entregue hoje", "nothing delivered today")} `,
          el("button", { type: "button", class: "firs-more", onclick: () => v.run("HERMES") }, t("Abrir »", "Open »"))),
          b ? el("ul", { class: "firs-bullets" }, ...(b.points ?? []).slice(0, 8).map((p: any) => el("li", {}, [p.signal && !String(p.text).startsWith(p.signal) ? `${p.signal}: ` : "", p.text].join("")))) : null));
      }
      return out;
    }
    const empty = () => el("div", { class: "firs-empty" },
      el("div", {}, flagged ? t("Nenhuma matéria marcada. A bandeira ⚑ de cada linha guarda a matéria aqui.", "No flagged story. The ⚑ flag of each row keeps the story here.")
        : loadErr && !data ? errText(loadErr) : !data ? t("Carregando o fio…", "Loading the wire…")
          : source().length ? t("Nenhuma nota corresponde aos filtros atuais.", "No First Word items match the current filters.")
            : collecting(data.meta) ? t("Primeira coleta em andamento: as notas aparecem em instantes.", "First collection in progress: the items appear shortly.")
              : desk === "morning" ? t("Nenhuma nota entre 00:00 e 10:00 de hoje.", "No items between 00:00 and 10:00 today.") : t("Nenhuma nota nesta mesa agora.", "No items on this desk right now.")),
      el("div", { class: "firs-empty-acts" },
        data || loadErr ? el("button", { type: "button", class: "btn sm", onclick: () => void refresh() }, loadErr ? t("Tentar de novo", "Retry") : t("Atualizar", "Refresh")) : null,
        data && source().length ? el("button", { type: "button", class: "btn sm", onclick: clearFilters }, t("Limpar filtros", "Clear filters")) : null));

    // ---- loading
    async function refresh(fresh = false) {
      if (flagged) return paint();
      const mine = ++seq;
      if (fresh) { loadErr = null; paint(); }
      try {
        const d = await api<any>(`/api/firs?${qs({ desk, region: region?.[0], ticker: sec || undefined, tz: settings.tz, limit: 300, lang: lang() })}`, { signal: v.signal, timeoutMs: 60_000 });
        if (mine !== seq || v.signal.aborted) return;
        data = d;
        loadErr = null;
      } catch (e) {
        if (isAbort(e) || mine !== seq) return;
        loadErr = e;
      }
      paint();
      const m = data?.meta;
      v.status({ source: data ? `${data.publishers.length} ${t("fontes", "sources")}` : "/api/firs", ingested: m?.as_of, base: data ? `${data.total} ${t("notas", "items")} · ${metaText(m)}` : errText(loadErr),
        badge: loadErr ? (data ? "stale" : "error") : data?.errors?.length ? "stale" : "fresh", badgeText: loadErr ? t("desatualizado", "stale") : t("ao vivo", "live") });
      if (!loadErr) void rankShown();
      if (desk === "morning" && !hermes) api<any>("/api/hermes", { signal: v.signal }).then((h) => { hermes = h; if (desk === "morning") paint(); }).catch(() => undefined);
      if (desk === "insight" && !listener) void loadListener();
    }
    /** KRNS's policy listener: central-bank statements, minutes and speeches with their hawkish / dovish reading. */
    async function loadListener() {
      listener = [];
      try {
        const d = await api<any>("/api/krns/listener", { signal: v.signal, timeoutMs: 60_000 });
        listener = (d.items ?? []).slice(0, 60).map((x: any): Story => ({ key: `krns:${x.key ?? x.url}`, source: "krns", publisher: x.source ?? x.bank, code: x.bank, group: "speech", kind: "oficial", category: x.kind, title: x.speaker && !String(x.title).includes(x.speaker) ? `${x.speaker}: ${x.title}` : x.title,
          url: x.url, summary: x.evidence?.length ? `${x.stance ? `KRNS: ${x.stance} (${Number(x.net).toFixed(2)}). ` : ""}${(typeof x.evidence[0] === "string" ? x.evidence[0] : x.evidence[0]?.text ?? x.evidence[0]?.s ?? "")}`.slice(0, 300) : null,
          published_at: x.published_at, latest: x.published_at, topics: ["juros"], cats: ["ecogov"], tickers: [], others: [], outlets: 1, regions: [], lang: x.bank === "BCB" || x.bank === "COPOM" ? "pt" : "en", macro: true }));
        listenerErr = "";
      } catch (e) {
        if (!isAbort(e)) listenerErr = errText(e);
      }
      if (desk === "insight" && !v.signal.aborted) paint();
    }
    async function rankShown() {
      if (!aiWanted(prefs) || !rows.length) return;
      await rankItems(rows.slice(0, 120).map((s) => ({ id: s.key, title: s.title, summary: s.summary, source: s.publisher })), v.signal, paint, () => fill(aiHost, aiLine(v, prefs)));
      if (!v.signal.aborted) fill(aiHost, aiLine(v, prefs));
    }

    paintTabs();
    paintBar();
    paint();
    await refresh(true);
    if (!flagged) v.every(() => (collecting(data?.meta) ? 8 : P.every) * 1000, () => refresh());
  },
});
