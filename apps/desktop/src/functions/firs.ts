// FIRS — First Word: the live wire in the terminal's layout: action bar (Actions ▾ | Custom Searches | Languages ▾), desk
// tabs (N.A. Equities | Markets Live | Morning | Insight ⚙), the filter box with removable chips and Global Macro News, and
// dense rows with time, bold headline, ticker chips, the lead as bullets with "... More", and the envelope and flag.
// Data: /api/firs (newspages.py): each desk is a different wire. Only the feed's own lead is shown as text; a document the
// viewer opens (Fed, ECB, BCB, SEC…) expands to its real paragraphs.
import { api, qs } from "../api";
import { register } from "../command";
import { dateTime, t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { needsKeyCard } from "../needskey";
import { numberKeys } from "../screen";
import { load, save, settings } from "../state";
import type { View } from "../types";
import { el, fill } from "../ui";
import { check, docDialog, field, select } from "./docdialog";
import { canView, openDoc } from "./docview";
import { clock, keep, leadParts, whenOf, type DateRange, type Filter, type Story } from "./news-core";
import {
  aiLine, alertDialog, clearFlags, collecting, errText, feedsDialog, flags, flipFlag, isAbort, isFlagged, metaText, searchItems, shareItems, sourcesDialog, translateItems,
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

interface Prefs { macro: boolean; langs: NonNullable<Filter["langs"]>; hidden: string[]; every: number; size: "s" | "m" | "l"; desks: Desk[]; desk: Desk; tr: boolean }
const PREFS_KEY = "pbb.firs.prefs";
const prefs0: Prefs = { macro: true, langs: "all", hidden: [], every: 60, size: "m", desks: ["na", "live", "morning", "insight"], desk: "live", tr: true };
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

register({
  name: "FIRS",
  aliases: ["FW"],
  title: ["First Word", "First Word"],
  tails: ["US", "BR", "EMEA", "APAC", "CRYPTO", "FLAGGED"],
  usage: "FIRS [US|BR|EMEA|APAC|CRYPTO|FLAGGED]  ·  <TICKER> FIRS",
  help: [
    "First Word: fio de notícias por mesa — N.A. Equities (EUA: imprensa, 8-K de listadas pela SEC, Finnhub com chave), Markets Live (o que mexe com mercados, todas as regiões), Morning (hoje, 00:00–10:00, com o resumo do HERMES) e Insight (opinião, pesquisa, newsletters e discursos de bancos centrais, com a leitura do KRNS). AAPL US FIRS filtra por ativo (com as manchetes do Yahoo); FIRS US/BR/EMEA/APAC/CRYPTO filtra a região. O texto é o lead do próprio feed; documentos de bancos centrais, SEC e CVM abrem os parágrafos reais em '... Mais'. Bandeira guarda a matéria (Custom Searches → Marcadas); envelope copia, abre rascunho de e-mail, anota, cria alerta. Languages filtra o idioma e traduz com a sua chave. Buscas salvas são as mesmas do TOP e do NSE.",
    "First Word: a news wire by desk — N.A. Equities (US: press, 8-K filings of listed companies from the SEC, Finnhub with a key), Markets Live (what moves markets, all regions), Morning (today, 00:00–10:00, with the HERMES brief) and Insight (opinion, research, newsletters and central-bank speeches, with the KRNS reading). AAPL US FIRS filters by security (with Yahoo's headlines); FIRS US/BR/EMEA/APAC/CRYPTO filters the region. The text is the feed's own lead; documents of central banks, the SEC and CVM open their real paragraphs under '... More'. The flag keeps the story (Custom Searches → Flagged); the envelope copies, drafts an e-mail, takes a note, creates an alert. Languages filters the language and translates with your key. Saved searches are shared with TOP and NSE.",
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
    const searchMenu = () => searchItems(v, { current, apply: applySearch, presets: [
      { label: `${t("Marcadas", "Flagged")} (${flags().length})`, checked: flagged, sep: true, run: () => retail({ flagged: !flagged }) },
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
    const abtn = (label: string, items: () => MenuItem[]) => el("button", { type: "button", class: "firs-abtn", onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, items(), { plain: true }) }, label);
    const actBar = el("div", { class: "firs-actbar" }, abtn(`${t("Ações", "Actions")} ▾`, actionsMenu), abtn(t("Buscas salvas", "Custom Searches"), searchMenu), abtn(`${t("Idiomas", "Languages")} ▾`, langMenu));
    function openSources() {
      sourcesDialog(v, { pubs: data?.publishers ?? [], hidden: P.hidden, set: (h) => { keepPrefs({ hidden: h }); paint(); } });
    }
    function notesList() {
      const list = notedStories();
      docDialog(v, t("Notas em matérias", "Notes on stories"), [el("div", { class: "dd-list" }, ...list.map((n) => el("button", { type: "button", class: "dd-item", title: n.url, onclick: () => { window.open(n.url, "_blank", "noopener"); } },
        el("span", {}, n.title), el("span", { class: "dd-sub" }, `${n.publisher} · ${n.n} · ${dateTime(n.at)}`))))]);
    }
    /** ⚙: the wire's own settings. */
    function settingsDialog() {
      const boxes = DESKS.map(([id, tab, , what]) => { const c = check(`${t(...tab)} — ${t(...what)}`, P.desks.includes(id)); return { id, ...c }; });
      const every = select(String(P.every), [["30", "30 s"], ["60", "1 min"], ["120", "2 min"], ["300", "5 min"]]);
      const size = select(P.size, [["s", t("Pequeno", "Small")], ["m", t("Normal", "Normal")], ["l", t("Grande", "Large")]]);
      const d = docDialog(v, t("Configurar o First Word", "Set up First Word"), [el("div", { class: "dd-sect" }, t("Mesas", "Desks")), ...boxes.map((b) => b.row), field(t("Atualizar a cada", "Refresh every"), every), field(t("Tamanho do texto", "Text size"), size),
        el("div", { class: "dd-row" }, el("button", { type: "button", class: "bb-modal-btn", onclick: () => { d.close(); openSources(); } }, t("Fontes nesta tela…", "Sources on this screen…")),
          el("button", { type: "button", class: "bb-modal-btn", onclick: () => { d.close(); feedsDialog(v); } }, t("Feeds coletados…", "Collected feeds…")),
          el("button", { type: "button", class: "bb-modal-btn", onclick: () => { d.close(); v.run("NEWS FONTES"); } }, t("Feed Brasil (NEWS FONTES)", "Brazil feed (NEWS FONTES)")))],
        [{ label: t("Salvar", "Save"), primary: true, run: () => {
          const ds = boxes.filter((b) => b.box.checked).map((b) => b.id);
          if (!ds.length) throw new Error(t("Escolha ao menos uma mesa", "Choose at least one desk"));
          keepPrefs({ desks: ds, every: Number(every.value), size: size.value as Prefs["size"] });
          if (!ds.includes(desk)) { desk = ds[0]; void refresh(true); }
          feed.dataset.size = P.size;
          paintTabs();
          paintBar();
        } }]);
    }

    // ---- desk tabs
    const tabBar = el("div", { class: "firs-tabs", role: "tablist" });
    function paintTabs() {
      fill(tabBar, ...DESKS.filter(([id]) => P.desks.includes(id)).map(([id, tab, , what]) => el("button", { type: "button", role: "tab", class: `firs-tab${desk === id && !flagged ? " on" : ""}`, title: t(...what),
        "aria-selected": String(desk === id && !flagged), onclick: () => { if (flagged) { keepPrefs({ desk: id }); retail({ sec }); return; } if (desk === id) return; desk = id; keepPrefs({ desk: id }); data = null; paintTabs(); paintBar(); paint(); void refresh(true); } }, t(...tab))),
        el("button", { type: "button", class: "firs-gear", title: t("Mesas, intervalo, texto e fontes", "Desks, interval, text and sources"), onclick: settingsDialog }, "⚙"));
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
    const macroCk = el("input", { type: "checkbox", checked: P.macro }) as HTMLInputElement;
    macroCk.onchange = () => { keepPrefs({ macro: macroCk.checked }); paint(); };
    const pillBox = el("div", { class: "firs-pills" });
    const aiHost = el("div", { class: "nwk-ailine" });
    function paintBar() {
      const chip = (txt: string, drop?: () => void) => el("span", { class: "firs-chip" }, txt, drop ? el("button", { type: "button", class: "firs-cx", title: t("Remover", "Remove"), onclick: drop }, "×") : null);
      const d = DESKS.find(([id]) => id === desk)!;
      const any = st.pills.length || st.only.length || sec || region || st.dates !== "all" || P.langs !== "all";
      fill(pillBox,
        chip(flagged ? t("Marcadas", "Flagged") : t(...d[2]), flagged ? () => retail({}) : undefined),
        region ? chip(t(region[2], region[3]), () => retail({ sec })) : null,
        sec ? chip(tickerLabel(sec), () => retail({ region: region?.[1] })) : null,
        P.langs !== "all" ? chip(t(...(LANGS.find(([k]) => k === P.langs)!.slice(1) as [string, string])), () => { keepPrefs({ langs: "all" }); paintBar(); paint(); }) : null,
        st.only.length ? chip(st.only.slice(0, 2).join(", ") + (st.only.length > 2 ? ` +${st.only.length - 2}` : ""), () => { st.only = []; paintBar(); paint(); }) : null,
        st.dates !== "all" ? chip(st.dates, () => { st.dates = "all"; paintBar(); paint(); }) : null,
        ...st.pills.map((p, i) => chip(p, () => { st.pills.splice(i, 1); paintBar(); paint(); })),
        input,
        any ? el("button", { type: "button", class: "firs-clr", title: t("Limpar filtros", "Clear filters"), onclick: clearFilters }, "⊗") : null);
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
    v.tool.replaceChildren(el("div", { class: "firs-head" }, actBar, tabBar, el("div", { class: "firs-fbar" }, pillBox, el("label", { class: "firs-macro", title: t("Incluir notícias de macro (juros, inflação, fiscal, câmbio, PIB, emprego)", "Include macro news (rates, inflation, fiscal, FX, GDP, jobs)") }, macroCk, " Global Macro News")), aiHost));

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
      const vd = verdictOf(s.key);
      return keep(s, { terms: [...st.pills, ...(input.value.trim() ? [input.value.trim()] : [])], hidden: flagged ? [] : P.hidden, only: st.only, dates: st.dates, langs: P.langs }, settings.tz, { tr: shownTr(vd, prefs), lang: vd?.lang });
    });
    const openItem = (i: number) => {
      const s = rows[i];
      if (s.raw && canView(s.url)) openDoc(v, { ...s.raw, link: s.url! }, () => v.retail(v.ctx.tails));
      else openStory(v, rows, i, prefs);
    };
    numberKeys(v, (n) => (rows[n - 1] ? (openItem(n - 1), true) : false));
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
      const btn = more ? el("button", { type: "button", class: "firs-more", onclick: toggle }, isOpen ? ` ${t("Menos", "Less")}` : `... ${t("Mais", "More")}`) : null;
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
      rows = visible();
      fill(notes, ...noteLines());
      fill(feed, ...(rows.length ? rows.slice(0, 250).map((s, i) => {
        const vd = verdictOf(s.key), rv = rated(vd, prefs), on = isFlagged(s.key);
        return el("article", { class: `firs-row${on ? " flagged" : ""} ${relClass(rv)}` },
          el("div", { class: "firs-time", title: whenOf(s) ? dateTime(whenOf(s)) : "" }, clock(whenOf(s), settings.tz), el("span", { class: "firs-n" }, `${i + 1})`)),
          el("div", { class: "firs-content" },
            el("div", { class: `firs-hl${s.alert ? " alert" : ""}`, role: "button", tabindex: "0", onclick: () => openItem(i), onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") { e.preventDefault(); e.stopPropagation(); openItem(i); } } },
              ...headlineText(s.title, vd, prefs), el("span", { class: "firs-src", title: s.others.length ? s.others.map((o) => o.publisher).join(", ") : s.publisher }, ` ${s.code || s.publisher}${s.others.length ? ` +${s.others.length}` : ""}`)),
            s.tickers.length ? el("div", { class: "firs-tks" }, ...s.tickers.slice(0, 5).map((tk) => el("button", { type: "button", class: "firs-tk", "data-sec": tk, title: t(`Carregar ${tk} no grupo`, `Load ${tk} into the link group`),
              onclick: (e: Event) => { e.stopPropagation(); v.link(tk); } }, tickerLabel(tk)))) : null,
            ...body(s, i)),
          el("div", { class: "firs-icons" },
            el("button", { type: "button", class: "firs-ic", title: t("Copiar, e-mail, nota, alerta…", "Copy, e-mail, note, alert…"), onclick: (e: Event) => { e.stopPropagation(); openMenu(e.currentTarget as HTMLElement, shareItems(v, s, paint), { plain: true, alignRight: true }); } }, "✉"),
            el("button", { type: "button", class: `firs-ic${on ? " on" : ""}`, title: on ? t("Retirar a bandeira", "Remove the flag") : t("Marcar (fica em Custom Searches → Marcadas)", "Flag (kept in Custom Searches → Flagged)"), "aria-pressed": String(on),
              onclick: (e: Event) => { e.stopPropagation(); flipFlag(s); paint(); } }, "⚑")));
      }) : [empty()]));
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
        const d = await api<any>(`/api/firs?${qs({ desk, region: region?.[0], ticker: sec || undefined, tz: settings.tz, limit: 300 })}`, { signal: v.signal, timeoutMs: 60_000 });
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
    let wait: ReturnType<typeof setTimeout>;
    const tick = () => { wait = setTimeout(async () => { await refresh(); if (!v.signal.aborted) tick(); }, (collecting(data?.meta) ? 8 : P.every) * 1000); };
    if (!flagged) tick();
    v.onDispose(() => clearTimeout(wait));
  },
});
