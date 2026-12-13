// TOP — Top News in the terminal's two-column layout (references #57, #58): the red bar (All Stories | Pages ▾ | Custom
// Searches | Translate ▾, the pop-out mark and the title), the amber <Narrow> box with Pause (Sources, dates and Search at
// the right), at the left Top Stories, Featured Stories, Opinion, Research & Newsletters, the "Scroll Down For:" boxes and
// one block per section, at the right the Spotlight (a photo story, or a chart) and the First Word column.
// Data: /api/top (newspages.py: the Brazil feed, international press, trade press, central banks and research, ranked by
// coverage without AI; the AI score of the headline goes first when the user turned it on); the Spotlight's picture is
// the feed's own, served by key through /api/newsimg. More » lists a whole block. Key Themes and brapi's market news
// live in Pages ▾.
import { marketNews } from "./marketnews";
import { api, API_BASE, post, qs } from "../api";
import { register } from "../command";
import { dateTime, t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { numberKeys } from "../screen";
import { load, save, settings } from "../state";
import type { View } from "../types";
import { el, fill, toast } from "../ui";
import { toCommand } from "./bi-core";
import { canView, openDoc } from "./docview";
import {
  byRank, byTime, clock, DATE_RANGES, freshKeys, hoursOf, keep, pageCount, rankText, sectionList, sections, seriesTails, splitTail, whenOf, wireOf,
  type DateRange, type Filter, type Story,
} from "./news-core";
import {
  aiLine, collecting, editionThemes, errText, isAbort, metaText, rowCursor, searchItems, sourcesDialog, ThemesStrip, translateItems, type SearchState,
} from "./newskit";
import { aiState, aiWanted, headlineText, newsPrefs, rankItems, rated, relClass, shownTr, verdictOf } from "./newsai";
import { openStory } from "./storyreader";
import "./bi.css";
import "./news.css";
import "./top.css";
import { renderThemed, themeOfTails } from "./topthemes";

const SECTIONS_KEY = "pbb.top.sections.v3", HIDDEN_KEY = "pbb.top.sources", SPOT_KEY = "pbb.top.spot";
const DEFAULT_ON = ["deals", "esg", "finance", "ecogov", "tech", "markets", "companies", "energy", "regulation"];
/** Section order of the reference (Deals … Sports), then the other ones. */
const CATS: [id: string, pt: string, en: string][] = [
  ["deals", "Negócios", "Deals"], ["esg", "ESG", "ESG"], ["finance", "Finanças", "Finance"], ["ecogov", "Economia e governo", "Eco & Gov"],
  ["tech", "Tecnologia", "Tech"], ["sports", "Esportes", "Sports"], ["markets", "Mercados", "Markets"], ["companies", "Empresas", "Companies"],
  ["energy", "Energia", "Energy"], ["regulation", "Regulação", "Regulation"]];
/** The reference's six boxes of "Scroll Down For:"; the other sections follow after a thin rule. */
const MAIN_CATS = 6;
const EDITIONS: [id: string, tail: string, pt: string, en: string][] = [
  ["ALL", "", "Mundo", "World"], ["BR", "BR", "Brasil", "Brazil"], ["NA", "US", "Américas", "Americas"], ["EMEA", "EMEA", "Europa, Oriente Médio e África", "EMEA"],
  ["APAC", "APAC", "Ásia-Pacífico", "Asia Pacific"], ["CRYPTO", "CRYPTO", "Cripto", "Crypto"], ["DOCS", "DOCS", "Documentos CVM", "CVM filings"]];
/** What the Spotlight shows: the photo story (default; the chart when no story has a picture) or a chart of a BI
 *  taxonomy node ("" = the one whose latest data moved most). */
const PHOTO = "photo";
const SPOTS: [node: string, pt: string, en: string][] = [
  [PHOTO, "Matéria com foto", "Photo story"],
  ["", "Gráfico automático (maior variação recente)", "Chart: automatic (largest recent move)"], ["eqs", "Ações: S&P 500 e Ibovespa", "Equities: S&P 500 and Ibovespa"],
  ["ficc_rates", "Juros: Treasuries de 2, 10 e 30 anos", "Rates: 2-, 10- and 30-year Treasuries"], ["cong", "Petróleo: Brent e WTI", "Oil: Brent and WTI"],
  ["credit", "Crédito: spreads corporativos", "Credit: corporate spreads"], ["econ_us", "EUA: desemprego e fed funds", "US: unemployment and fed funds"],
  ["econ_br", "Brasil: Selic e IPCA", "Brazil: Selic and IPCA"], ["steel", "Metais: minério e cobre", "Metals: iron ore and copper"], ["agri", "Grãos", "Grains"],
  ["semis", "Semicondutores", "Semiconductors"], ["banks", "Crédito no Brasil: inadimplência", "Brazil credit delinquency"]];
const LISTS: Record<string, [string, string]> = { ALL: ["Todas as notícias", "All Stories"], TOP: ["Principais notícias", "Top Stories"], FEATURED: ["Notícias em destaque", "Featured Stories"],
  OPINION: ["Opinião, pesquisa e newsletters", "Opinion, Research & Newsletters"], SPOT: ["Matérias com foto", "Photo stories"], MKT: ["Notícias do mercado (brapi)", "Market news (brapi)"] };
const GROUP_NAME: Record<string, [string, string]> = { opinion: ["Opinião", "Opinion"], research: ["Pesquisa", "Research"], newsletter: ["Newsletter", "Newsletter"], speech: ["Discurso", "Speech"],
  official: ["Oficial", "Official"], data: ["Dado", "Data"], policy: ["Regulador", "Regulator"], trade: ["Imprensa setorial", "Trade press"], release: ["Comunicado", "Press release"], sport: ["Esporte", "Sport"] };

/** What a panel keeps when it moves between TOP's editions and lists. */
interface Kept { pills: string[]; only: string[]; ticker: string; dates: DateRange }
const kept = new Map<number, Kept>();
const FIRST_HOURS = 72;

interface Spot { node: string; title: string; title_en: string; kind: "line" | "bar" | "stacked"; x: string[]; series: { id: string; name: string; name_en: string; values: (number | null)[] }[];
  unit: string; unit_en: string; source: string; asof: string | null; cmd: string; stale?: boolean; error?: string; why?: { z: number | null; candidates: number } }

/** The pop-out mark before the bar's title (panels.ts listens for pbb:popout). */
function popButton(): HTMLElement {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("width", "13");
  svg.setAttribute("height", "13");
  svg.setAttribute("aria-hidden", "true");
  const p = document.createElementNS(ns, "path");
  p.setAttribute("d", "M9.5 2h4.5v4.5M14 2 7.5 8.5M12 9.5V14H2V4h4.5");
  svg.append(p);
  const label = t("Destacar em uma nova janela", "Pop out into a new window");
  return el("button", { type: "button", class: "top-pop", title: label, "aria-label": label,
    onclick: (e: Event) => (e.currentTarget as HTMLElement).dispatchEvent(new CustomEvent("pbb:popout", { bubbles: true })) }, svg);
}

/** The dark magnifier at the right edge of the amber box. */
function magIcon(): SVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("width", "12");
  svg.setAttribute("height", "12");
  svg.setAttribute("aria-hidden", "true");
  const c = document.createElementNS(ns, "circle");
  c.setAttribute("cx", "6.5"); c.setAttribute("cy", "6.5"); c.setAttribute("r", "4.5");
  const l = document.createElementNS(ns, "path");
  l.setAttribute("d", "M10 10l4.5 4.5");
  svg.append(c, l);
  return svg;
}

register({
  name: "TOP",
  title: ["Principais notícias", "Top News"],
  tails: ["BR", "US", "EMEA", "APAC", "CRYPTO", "DOCS", "ECO", "BON", "EM", "CM", "CMD", "NRG", "ENERGY", "24H", "48H", "72H", "168H"],
  usage: "TOP [BR|US|EMEA|APAC|CRYPTO|DOCS|ECO|BON|EM|CM|ENERGY]",
  help: [
    "Principais notícias no leiaute do terminal: as matérias do feed Brasil, da imprensa internacional (CNBC, MarketWatch, WSJ, FT, BBC, Guardian, NYT, SCMP…), da imprensa setorial, de bancos centrais e reguladores, agrupadas por fato e ordenadas pela cobertura (número de veículos, alertas oficiais, temas, recência; a conta aparece na dica da linha) ou pela nota da IA quando ligada. Pages troca a edição (Mundo, Brasil, Américas, EMEA, Ásia, Cripto, Documentos CVM) e abre os temas-chave, as matérias com foto e as notícias do mercado (brapi); Custom Searches guarda buscas (as mesmas no First Word e no NSE); Translate traduz com a sua chave; Pause congela a tela e conta as novas; Fontes escolhe os veículos; a janela de datas vai de hoje a 60 dias. More » abre a lista inteira de um bloco. Destaque mostra a matéria com foto mais bem colocada das últimas 24 horas (a foto vem do próprio feed; ◄ ► passa as cinco) ou um gráfico, à escolha no ▾. Opinião, pesquisa e newsletters vêm da base de pesquisa do BI e de feeds de opinião. Esportes é opcional. TOP ECO, TOP BON, TOP EM, TOP CM (commodities, também CTOP) e TOP ENERGY (também ETOP) mostram só o tema, por blocos. ↑ ↓ PgUp PgDn Home End movem a seleção e Enter abre; número + Enter abre a matéria (título, lead e link, conforme os termos do RSS).",
    "Top news in the terminal's layout: stories of the Brazil feed, the international press (CNBC, MarketWatch, WSJ, FT, BBC, Guardian, NYT, SCMP…), trade press, central banks and regulators, grouped by event and ranked by coverage (number of outlets, official alerts, topics, recency; the sum is in the row's tooltip) or by the AI score when it is on. Pages switches the edition (World, Brazil, Americas, EMEA, Asia, Crypto, CVM filings) and opens Key Themes, the photo stories and brapi's market news; Custom Searches keeps searches (shared with First Word and NSE); Translate uses your key; Pause freezes the page and counts the new ones; Sources picks the outlets; the date window goes from today to 60 days. More » lists a whole block. Spotlight shows the best-ranked photo story of the last 24 hours (the picture is the feed's own; ◄ ► steps through five) or a chart, as chosen in ▾. Opinion, research and newsletters come from BI's research store and opinion feeds. Sports is opt-in. TOP ECO, TOP BON, TOP EM, TOP CM (commodities, also CTOP) and TOP ENERGY (also ETOP) show one theme only, in blocks. ↑ ↓ PgUp PgDn Home End move the selection and Enter opens it; a number + Enter opens the story (title, lead and link, as the RSS terms allow).",
  ],
  async render(v: View) {
    const tails = v.ctx.tails.map((x) => x.toUpperCase());
    const theme = themeOfTails(tails);
    if (theme) return renderThemed(v, theme);
    const edition = EDITIONS.find(([, tail]) => tail && tails.includes(tail)) ?? EDITIONS[0];
    const listId = tails.find((x) => x.startsWith("L:"))?.slice(2) ?? "";
    const st: Kept = kept.get(v.panelId) ?? { pills: [], only: [], ticker: "", dates: "all" };
    kept.set(v.panelId, st);
    let prefs = newsPrefs();
    let narrow = "";
    let hidden = load<string[]>(HIDDEN_KEY, []);
    let paused = false, buffer: any = null;
    let featuredPage = 0, opinionPage = 0;
    const catPage: Record<string, number> = {};
    let data: any = null, loadErr: unknown = null, full = false;
    let spot: Spot | null = null, spotMsg = "", spotNode = load<string>(SPOT_KEY, PHOTO), spotFor: string | null = null, spotIdx = 0;
    const on = new Set<string>(load<string[]>(SECTIONS_KEY, DEFAULT_ON));
    const en = () => settings.lang === "en";
    const clk = (s: Story) => clock(whenOf(s), settings.tz, new Date(), en() ? "en" : "pt");
    const goList = (id: string) => v.retail([...(edition[1] ? [edition[1]] : []), ...(id ? [`L:${id}`] : [])]);
    const score = (s: Story) => rated(verdictOf(s.key), prefs)?.score ?? 0;

    // ---- red bar
    const pagesMenu = (): MenuItem[] => [
      ...EDITIONS.map(([id, tail, pt, e], i): MenuItem => ({ label: `${t(pt, e)} (TOP${tail ? ` ${tail}` : ""})`, checked: id === edition[0], ...(i ? {} : { head: t("Edições", "Editions") }), run: () => v.retail(tail ? [tail] : []) })),
      ...CATS.filter(([k]) => k !== "sports" || data?.sports).map(([k, pt, e], i): MenuItem => ({ label: t(pt, e), checked: listId === k.toUpperCase(), ...(i ? {} : { head: t("Seções", "Sections"), sep: true }), run: () => goList(k.toUpperCase()) })),
      { label: t("Temas-chave", "Key Themes"), head: t("Nesta tela", "On this screen"), sep: true, checked: themes.open, disabled: !!listId, run: () => themes.toggle() },
      { label: t("Matérias com foto", "Photo stories"), checked: listId === "SPOT", run: () => goList("SPOT") },
      { label: t("Notícias do mercado (brapi)", "Market news (brapi)"), checked: listId === "MKT", run: () => goList("MKT") },
      ...([["ECO", "Economia", "Economics"], ["BON", "Renda fixa", "Bonds"], ["EM", "Emergentes", "Emerging markets"], ["CM", "Commodities", "Commodities"], ["ENERGY", "Energia", "Energy"]] as const).map(([w, pt, e], i): MenuItem => ({ label: `${t(pt, e)} (TOP ${w})`, ...(i ? {} : { head: t("Temas", "Themes"), sep: true }), run: () => v.retail([w]) })),
      { label: "First Word (FIRS)", sep: true, run: () => v.run("FIRS") },
      { label: t("Busca de notícias (NSE)", "News search (NSE)"), run: () => v.run("NSE") },
      { label: t("Busca de documentos (DS)", "Document search (DS)"), run: () => v.run("DS") },
      { label: t("Pesquisa (BI)", "Research (BI)"), run: () => v.run("BI RESEARCH") },
      { label: t("Feed do mercado (NEWS)", "Market feed (NEWS)"), run: () => v.run("NEWS") },
    ];
    const current = (): SearchState => ({ terms: [...st.pills, ...(narrow ? [narrow] : [])], sources: st.only, dates: st.dates, ticker: st.ticker || undefined });
    const applySearch = (s: SearchState) => {
      st.pills = [...s.terms];
      st.only = [...s.sources];
      st.ticker = s.ticker ?? "";
      narrow = input.value = "";
      setDates(s.dates);
      changed();
    };
    /** Pills, security or sources changed: show what is loaded, then ask the worker for the whole window with that search. */
    function changed() {
      featuredPage = opinionPage = 0;
      paintAmber();
      draw();
      void refresh();
    }
    const searchMenu = () => searchItems(v, { current, apply: applySearch,
      presets: CATS.filter(([k]) => k !== "sports").map(([k, pt, e], i): MenuItem => ({ label: t(pt, e), ...(i ? {} : { head: t("Por seção", "By section"), sep: true }), run: () => goList(k.toUpperCase()) })) });
    const caret = () => el("span", { class: "top-caret", "aria-hidden": "true" }, "▾");
    const rbtn = (label: (string | HTMLElement)[], run: (a: HTMLElement) => void, cls = "top-rbtn") =>
      el("button", { type: "button", class: cls, onclick: (e: Event) => run(e.currentTarget as HTMLElement) }, ...label);
    const menu = (items: () => MenuItem[]) => (a: HTMLElement) => openMenu(a, items(), { plain: true });
    const themes = new ThemesStrip({
      load: () => editionThemes(edition[0], v.signal), key: () => edition[0], button: () => null,
      pick: (th) => { addPill(th.terms.join("|")); }, more: () => v.run("NSIG") });
    const redbar = el("div", { class: "top-redbar", role: "toolbar" },
      rbtn([t("Todas as notícias", "All Stories")], () => goList(listId === "ALL" ? "" : "ALL"), `top-rbtn${listId === "ALL" ? " on" : ""}`),
      rbtn([t("Páginas", "Pages"), caret()], menu(pagesMenu)),
      rbtn([t("Buscas salvas", "Custom Searches")], menu(searchMenu)),
      rbtn([t("Traduzir", "Translate"), caret()], menu(() => translateItems(prefs, () => { prefs = newsPrefs(); draw(); void rankShown(); }))),
      el("span", { class: "top-sp" }),
      popButton(),
      el("span", { class: "top-rtitle" }, edition[0] === "ALL" ? t("Principais notícias", "Top News") : `${t("Principais notícias", "Top News")} · ${t(edition[2], edition[3])}`));

    // ---- amber <Narrow> box and Pause; sources, dates and search as quiet buttons at the right
    const input = el("input", { class: "top-fin", placeholder: t("<Filtrar>", "<Narrow>"), spellcheck: "false", "aria-label": t("Filtrar manchetes", "Narrow headlines") }) as HTMLInputElement;
    const commit = () => {
      const x = input.value.trim();
      if (!x) { input.focus(); return; }
      narrow = input.value = "";
      addPill(x);
    };
    function addPill(x: string) {
      if (!st.pills.some((p) => p.toLowerCase() === x.toLowerCase())) st.pills.push(x);
      changed();
    }
    const clearAll = () => { st.pills = []; st.only = []; st.ticker = ""; narrow = input.value = ""; changed(); };
    input.addEventListener("input", () => { narrow = input.value.trim(); featuredPage = opinionPage = 0; draw(); });
    input.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key === "Enter" && e.altKey && input.value.trim()) v.run(`NSE ${input.value.trim()}`);
      else if (e.key === "Enter") commit();
      else if (e.key === "Escape") input.blur();
      else if (e.key === "Backspace" && !input.value && st.pills.length) { st.pills.pop(); changed(); }
    });
    const pillWrap = el("div", { class: "top-amber", onclick: (e: Event) => { if (e.target === pillWrap) input.focus(); } });
    const pill = (label: string, drop: () => void) => el("span", { class: "top-pill" }, label, " ", el("button", { type: "button", class: "top-px", title: t("Remover", "Remove"), onclick: () => { drop(); changed(); } }, "×"));
    function paintAmber() {
      const active = st.pills.length || st.only.length || st.ticker;
      fill(pillWrap,
        ...st.pills.map((p, i) => pill(p, () => st.pills.splice(i, 1))),
        st.ticker ? pill(st.ticker, () => { st.ticker = ""; }) : null,
        st.only.length ? pill(st.only.slice(0, 2).join(", ") + (st.only.length > 2 ? ` +${st.only.length - 2}` : ""), () => { st.only = []; }) : null,
        input,
        active ? el("button", { type: "button", class: "top-clr", title: t("Limpar o filtro", "Clear the filter"), onclick: clearAll }, "×") : null,
        el("button", { type: "button", class: "top-mag", title: t("Aplicar o filtro (Enter) · Alt+Enter busca no NSE", "Apply the filter (Enter) · Alt+Enter searches NSE"), "aria-label": t("Filtrar", "Narrow"), onclick: commit }, magIcon()));
    }
    const pauseLabel = () => {
      const n = buffer ? freshKeys(data?.stories ?? [], buffer.stories) : 0;
      return paused ? `▶ ${t("Retomar", "Resume")}${n ? ` (${n} ${t("novas", "new")})` : ""}` : `‖ ${t("Pausar", "Pause")}`;
    };
    const pauseBtn = el("button", { type: "button", class: "top-pause", onclick: () => {
      paused = !paused;
      if (!paused) {
        if (buffer) { data = buffer; buffer = null; draw(); } else void refresh();
      }
      paintPause();
      paintStatus();
    } });
    function paintPause() {
      pauseBtn.textContent = pauseLabel();
      pauseBtn.classList.toggle("on", paused);
      pauseBtn.setAttribute("aria-pressed", String(paused));
    }
    const dateBtn = el("button", { type: "button", class: "top-dbtn", onclick: () => openMenu(dateBtn, DATE_RANGES.map(([k, pt, e]): MenuItem => ({ label: t(pt, e), checked: st.dates === k, run: () => { setDates(k); draw(); } })), { plain: true }) });
    function setDates(r: DateRange) {
      const before = hoursOf(st.dates);
      st.dates = r;
      const [, pt, e] = DATE_RANGES.find(([k]) => k === r)!;
      dateBtn.textContent = `${t(pt, e)} ▾`;
      dateBtn.classList.toggle("on", r !== "all");
      if (data && hoursOf(r) !== before && !full) void refresh();
    }
    const srcBtn = el("button", { type: "button", class: "top-dbtn", onclick: () => sourcesDialog(v, { pubs: data?.publishers ?? [], hidden, set: (h) => { hidden = h; save(HIDDEN_KEY, h); paintSrc(); draw(); } }) });
    function paintSrc() {
      srcBtn.textContent = `${t("Fontes", "Sources")}${hidden.length ? ` (−${hidden.length})` : ""}`;
      srcBtn.classList.toggle("on", hidden.length > 0);
    }
    const aiHost = el("div", { class: "nwk-ailine", hidden: true });
    /** The AI line only when the AI is on and has something to say: not the test profile's "automatic ranking is off". */
    const paintAi = () => {
      const x = aiLine(v, prefs);
      const show = !!x && !/PERSONALBB_TEST_AI/.test(aiState.disabled || "");
      fill(aiHost, show ? x : null);
      aiHost.hidden = !show;
    };
    const filterLine = el("div", { class: "top-fline" }, pillWrap, pauseBtn, el("span", { class: "top-sp" }), srcBtn, dateBtn,
      el("button", { type: "button", class: "top-dbtn", onclick: () => v.run(current().terms.length ? `NSE ${current().terms.join(" ").replace(/\|/g, " ")}` : "NSE") }, t("Buscar (NSE)", "Search News")));
    const relatedLine = el("div", { class: "top-rel", hidden: true });
    paintAmber();
    paintPause();
    paintSrc();
    setDates(st.dates);
    v.tool.replaceChildren(el("div", { class: "top-head" }, redbar, filterLine, themes.el, aiHost, relatedLine));

    // ---- rows
    let shown: Story[] = [];
    let tailSet = new Set<string>();
    const open = (rows: Story[], i: number) => {
      const s = rows[i];
      if (s?.raw && canView(s.url)) openDoc(v, { ...s.raw, link: s.url! }, () => v.retail(v.ctx.tails));
      else openStory(v, rows, i, prefs);
    };
    numberKeys(v, (n) => (shown[n - 1] ? (open(shown, n - 1), true) : false));
    const left = el("div", { class: "top-left", "data-stories": "" });
    const cursor = rowCursor(v, left);
    // Enter / Space on the Spotlight and First Word (the list's rows are the cursor's)
    v.body.addEventListener("keydown", (e) => {
      const r = (e.target as HTMLElement).closest?.<HTMLElement>("[data-row]");
      if (r && !left.contains(r) && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); e.stopPropagation(); r.click(); }
    }, { signal: v.signal });

    const filterOf = (): Filter => ({ terms: [...st.pills, ...(narrow ? [narrow] : [])], hidden, only: st.only, dates: st.dates, ticker: st.ticker || undefined });
    const pass = (s: Story) => {
      const vd = verdictOf(s.key);
      return keep(s, filterOf(), settings.tz, { tr: shownTr(vd, prefs), lang: vd?.lang }) && !(prefs.rate && prefs.min && (vd?.score ?? 0) < prefs.min);
    };
    const tip = (s: Story) => [s.title, shownTr(verdictOf(s.key), prefs), s.summary ?? "", GROUP_NAME[s.group] ? t(...GROUP_NAME[s.group]) : "",
      s.others.length ? `${t("Também em", "Also in")}: ${s.others.map((o) => o.publisher).join(", ")}` : "",
      rated(verdictOf(s.key), prefs)?.why ? `${t("IA", "AI")} ${score(s)}/5 — ${verdictOf(s.key)!.why}` : "", rankText(s, en())].filter(Boolean).join("\n\n");
    /** The headline, with a series tail (": Markets Wrap") in its own colour; a translation is shown as it comes. */
    const hlText = (s: Story) => {
      const vd = verdictOf(s.key);
      if (shownTr(vd, prefs)) return headlineText(s.title, vd, prefs);
      const sp = splitTail(s.title, tailSet);
      return sp ? [sp[0], el("span", { class: "top-tail" }, sp[1])] : [s.title];
    };
    const row = (s: Story, kind = false) => {
      shown.push(s);
      const i = shown.length - 1, rows = shown;
      const rv = rated(verdictOf(s.key), prefs);
      return el("div", { class: `top-row ${relClass(rv)}`, role: "button", tabindex: "0", "data-row": "", "data-key": s.key, title: tip(s), onclick: () => open(rows, i) },
        el("span", { class: "top-n" }, `${i + 1})`),
        el("span", { class: `top-hl ${relClass(rv)}` }, ...hlText(s), kind && GROUP_NAME[s.group] ? el("span", { class: "top-kind" }, ` ${t(...GROUP_NAME[s.group])}`) : null),
        el("span", { class: "top-src", title: s.publisher }, s.code),
        el("span", { class: "top-tm", title: whenOf(s) ? dateTime(whenOf(s)) : "" }, clk(s)),
        s.alert ? el("span", { class: "top-bdg alert", title: t("Comunicado oficial", "Official announcement") }, "!")
          : s.outlets > 1 ? el("span", { class: "top-bdg", title: `${s.outlets} ${t("veículos", "outlets")}` }, String(Math.min(9, s.outlets))) : el("span", {}));
    };
    const pager = (cur: number, total: number, set: (n: number) => void) => el("span", { class: "top-pager" },
      el("button", { type: "button", class: "top-pbtn", "aria-label": t("Página anterior", "Previous page"), disabled: cur <= 0, onclick: () => { set(cur - 1); draw(); } }, "◀"),
      el("span", { class: "top-pnum" }, `${cur + 1} ${t("de", "of")} ${total}`),
      el("button", { type: "button", class: "top-pbtn", "aria-label": t("Próxima página", "Next page"), disabled: cur >= total - 1, onclick: () => { set(cur + 1); draw(); } }, "▶"));
    const secHead = (title: string, more: string, page: HTMLElement | null, o: { cat?: string; tip?: string } = {}) => el("div", { class: "top-sh", ...(o.cat ? { "data-top-cat": o.cat } : {}), title: o.tip },
      el("span", { class: "top-sht" }, title), page ?? el("span", { class: "top-pipe" }, "|"),
      el("button", { type: "button", class: "top-more", onclick: () => goList(more) }, `${t("Mais", "More")} »`));

    // ---- spotlight: the photo story (or a chart)
    const spotHost = el("section", { class: "top-spot" });
    const blobs: string[] = [];
    v.onDispose(() => { blobs.forEach((u) => URL.revokeObjectURL(u)); });
    const imgs = new Map<string, Promise<string>>();
    const noImg = new Set<string>();
    /** The picture of a story as a blob URL (the CSP has no worker origin in img-src: fetched, never an <img src>). */
    const picture = (key: string): Promise<string> => {
      let pr = imgs.get(key);
      if (!pr) {
        pr = fetch(`${API_BASE}/api/newsimg?${qs({ key })}`, { signal: v.signal })
          .then((r) => (r.ok ? r.blob() : Promise.reject(new Error(String(r.status)))))
          .then((b) => { const u = URL.createObjectURL(b); blobs.push(u); return u; });
        imgs.set(key, pr);
      }
      return pr;
    };
    const photos = (): Story[] => ((data?.spotlight ?? []) as Story[]).filter((s) => !hidden.includes(s.publisher) && !noImg.has(s.key));
    const chartNode = () => (spotNode === PHOTO ? "" : spotNode);
    const spotCmd = () => (spot ? toCommand({ node: spot.node, page: "data", arg: spot.series.map((x) => x.id) }) : "BI");
    function spotHead(photo: Story[] | null): HTMLElement {
      const pick = el("button", { type: "button", class: "top-more top-spick", title: t("Escolher o destaque", "Choose the spotlight"), "aria-label": t("Escolher o destaque", "Choose the spotlight"),
        onclick: () => openMenu(pick, SPOTS.map(([n, pt, e], i): MenuItem => ({ label: t(pt, e), checked: spotNode === n, ...(i === 1 ? { sep: true, head: t("Gráficos", "Charts") } : {}),
          run: () => { spotNode = n; save(SPOT_KEY, n); spot = null; spotMsg = ""; spotFor = null; void paintSpot(); } })), { plain: true }) }, "▾");
      const step = (d: number) => { spotIdx = (spotIdx + d + photo!.length) % photo!.length; void paintSpot(); };
      return el("div", { class: "top-side-hd" }, el("span", {}, t("Destaque", "Spotlight")), el("span", { class: "top-pipe" }, "|"),
        el("button", { type: "button", class: "top-more", onclick: () => (photo ? goList("SPOT") : v.run(spotCmd())) }, `${t("Mais", "More")} »`), el("span", { class: "top-sp" }),
        photo && photo.length > 1 ? el("span", { class: "top-pager" },
          el("button", { type: "button", class: "top-pbtn", "aria-label": t("Foto anterior", "Previous photo"), onclick: () => step(-1) }, "◀"),
          el("span", { class: "top-pnum" }, `${(spotIdx % photo.length) + 1}/${photo.length}`),
          el("button", { type: "button", class: "top-pbtn", "aria-label": t("Próxima foto", "Next photo"), onclick: () => step(1) }, "▶")) : null,
        pick);
    }
    let spotSig = "";
    /** Paint the Spotlight when what it shows changed (`force`: a step, a new choice, the chart arrived). */
    async function paintSpot(force = true) {
      const ph = spotNode === PHOTO ? photos() : [];
      const sig = ph.length ? `${PHOTO}|${ph.map((x) => x.key).join(",")}|${spotIdx % ph.length}|${prefs.translate}` : `chart|${chartNode()}|${spotFor}|${spot ? 1 : 0}|${spotMsg}`;
      if (!force && sig === spotSig) return;
      spotSig = sig;
      if (ph.length) {
        const i = spotIdx % ph.length, s = ph[i];
        const vd = verdictOf(s.key);
        const img = el("div", { class: "top-spot-img", role: "img", "aria-label": s.title });
        const open1 = () => open(ph, i);
        fill(spotHost, spotHead(ph),
          el("div", { class: "top-spot-photo", role: "button", tabindex: "0", "data-row": "", "data-key": s.key, title: tip(s), onclick: open1 },
            el("div", { class: "top-spot-cap" }, ...headlineText(s.title, vd, prefs)), img));
        picture(s.key).then((u) => { img.style.backgroundImage = `url("${u}")`; img.classList.add("has"); }, (e) => {
          if (isAbort(e)) return;
          noImg.add(s.key);  // no picture after all (gone, too big, not an image): the next story takes its place
          void paintSpot();
        });
        return;
      }
      // the chart: chosen in ▾, or the fallback of the photo story
      if (spotFor !== chartNode()) { void loadSpot(); return; }
      if (!spot) {
        // the photo story's fallback chart is not there either: say why the photo is missing, not the chart's error
        const quiet = spotMsg && spotNode === PHOTO;
        fill(spotHost, spotHead(null), el("div", { class: "top-spot-msg", title: quiet ? spotMsg : undefined },
          quiet ? t("Nenhuma matéria com foto ainda: as fotos vêm dos feeds que as publicam.", "No photo story yet: pictures come from the feeds that publish them.")
            : spotMsg || t("Carregando o gráfico…", "Loading the chart…"),
          spotMsg && !quiet ? el("button", { type: "button", class: "btn sm", onclick: () => { spotMsg = ""; spotFor = null; void paintSpot(); } }, t("Tentar de novo", "Retry")) : null));
        return;
      }
      const sp = spot;
      const { figure } = await import("./bichart");
      if (v.signal.aborted || spot !== sp) return;
      fill(spotHost, spotHead(null), el("div", { class: "top-spot-sub" }, t(sp.title, sp.title_en)),
        el("div", { class: "top-spot-chart", role: "button", tabindex: "0", "data-row": "", onclick: () => v.run(spotCmd()),
          title: [`${sp.source}${sp.asof ? ` · ${sp.asof}` : ""}`, sp.why?.z ? t(`maior variação recente (z ${sp.why.z.toFixed(1)}) entre ${sp.why.candidates} gráficos`, `largest recent move (z ${sp.why.z.toFixed(1)}) among ${sp.why.candidates} charts`) : "", sp.error ? errText({ message: sp.error }) : ""].filter(Boolean).join("\n") },
          figure(v, { kind: sp.kind, x: sp.x, series: sp.series.map((x) => ({ name: t(x.name, x.name_en), values: x.values })), unit: t(sp.unit, sp.unit_en), freq: "M", height: 132,
            foot: `${t("Fonte", "Source")}: ${sp.source}${sp.asof ? ` · ${sp.asof}` : ""}${sp.stale ? t(" · cópia antiga", " · stale copy") : ""}` })));
    }
    async function loadSpot() {
      const node = chartNode();
      spotFor = node;
      spot = null;
      spotMsg = "";
      void paintSpot();
      try {
        const d = await api<any>(`/api/bi/spotlight?${qs({ node })}`, { signal: v.signal, timeoutMs: 90_000 });
        if (node !== chartNode()) return;
        spot = d?.x ? d : null;
        spotMsg = spot ? "" : errText({ message: d?.reason ?? "—" });
      } catch (e) {
        if (isAbort(e) || node !== chartNode()) return;
        spot = null;
        spotMsg = errText(e);
      }
      void paintSpot();
    }

    // ---- the page
    const fwHost = el("section", { class: "top-fw" });
    const side = listId ? null : el("aside", { class: "top-right" }, spotHost, fwHost);
    const grid = el("div", { class: `top-grid${listId ? " solo" : ""}` }, left, side);
    let mkt: HTMLElement | null = null;
    function draw() {
      const y = v.body.scrollTop;
      const focus = (document.activeElement as HTMLElement | null)?.closest?.<HTMLElement>(".top-left [data-key]")?.dataset.key;
      shown = [];
      const terms = filterOf().terms;
      relatedLine.hidden = !terms.length && !listId;
      fill(relatedLine, listId ? el("button", { type: "button", class: "top-more", onclick: () => goList("") }, `◂ ${t("Voltar", "Back")}`) : null,
        el("span", {}, terms.length ? `${t("Filtro", "Filter")}: ${terms.map((x) => `"${x}"`).join(" ")}` : ""), el("span", { class: "top-sp" }),
        terms.length ? el("button", { type: "button", class: "top-relx", title: t("Limpar", "Clear"), onclick: clearAll }, "×") : null);
      if (listId === "MKT") {
        // brapi's market news, a page of its own (it left the right column)
        mkt ??= marketNews(v, { open: true, limit: 50 });
        if (!left.contains(mkt)) fill(left, el("div", { class: "top-sh" }, el("span", { class: "top-sht" }, t(...LISTS.MKT))), mkt);
        v.setExport(() => ({ name: "top", header: [], rows: [] }));
        return;
      }
      if (!data) {
        fill(left, loadErr ? el("div", { class: "top-err", role: "alert" }, errText(loadErr), " ", el("button", { type: "button", class: "btn sm", onclick: () => { loadErr = null; draw(); void refresh(); } }, t("Tentar de novo", "Retry")))
          : el("div", { class: "skeleton" }, el("div"), el("div"), el("div")));
        fill(fwHost);
        if (spotNode !== PHOTO) void paintSpot(false);
        else if (!spotHost.firstChild) fill(spotHost, spotHead(null), el("div", { class: "top-spot-msg" }, t("Carregando…", "Loading…")));
        return;
      }
      const all: Story[] = (data.stories as Story[]).filter(pass);
      const ops: Story[] = (data.opinion as Story[]).filter(pass);
      tailSet = seriesTails([...(data.stories as Story[]), ...(data.opinion as Story[])]);
      const out: (HTMLElement | null)[] = [];
      if (loadErr) out.push(el("div", { class: "top-err" }, `${t("Última atualização falhou", "Last refresh failed")}: ${errText(loadErr)} `, el("button", { type: "button", class: "btn sm", onclick: () => void refresh() }, t("Tentar de novo", "Retry"))));
      // the collection's progress only while nothing is listed yet (the status bar carries it otherwise)
      if (collecting(data.meta) && !all.length && (listId || ops.length)) out.push(el("div", { class: "top-note" }, metaText(data.meta)));
      if (listId) {
        const cat = CATS.find(([k]) => k.toUpperCase() === listId);
        const title = LISTS[listId] ?? (cat ? [cat[1], cat[2]] as [string, string] : ["", ""]);
        const spotRows = () => {
          const first = ((data.spotlight ?? []) as Story[]).filter(pass);
          const have = new Set(first.map((s) => s.key));
          return [...first, ...byRank(all.filter((s) => s.image && !have.has(s.key)), score)];
        };
        const rows = listId === "TOP" ? byRank(all, score) : listId === "OPINION" ? ops : listId === "FEATURED" ? sections(all, [], { score, featured: 200 }).featured
          : listId === "SPOT" ? spotRows() : cat ? sectionList(all, cat[0]) : byTime([...all]);
        out.push(el("div", { class: "top-sh" }, el("span", { class: "top-sht" }, t(title[0], title[1])), el("span", { class: "top-pnum" }, `${rows.length}${listId === "ALL" && data.total > data.stories.length ? ` ${t("de", "of")} ${data.total}` : ""}`)),
          ...rows.slice(0, 600).map((s) => row(s, listId === "OPINION" || listId === "ALL")));
        if (!rows.length) out.push(listId === "SPOT" ? el("div", { class: "top-empty" }, t("Nenhuma matéria com foto nesta janela: as fotos vêm dos feeds que as publicam.", "No photo story in this window: pictures come from the feeds that publish them.")) : emptyNote());
      } else {
        const sec = sections(all, CATS.map(([k]) => k), { score });
        const featPages = pageCount(sec.featured.length, 10);
        featuredPage = Math.min(featuredPage, featPages - 1);
        const opPages = pageCount(ops.length, 7);
        opinionPage = Math.min(opinionPage, opPages - 1);
        const nothing = !all.length && !ops.length;  // nothing collected (or nothing passes the filter): one note, no empty blocks
        const topTitle = sec.top.some((s) => score(s)) ? t("Principais notícias pela IA", "Top Stories Ranked By AI") : t("Principais notícias pela cobertura", "Top Stories Ranked By Coverage");
        if (sec.top.length) out.push(secHead(topTitle, "TOP", null), ...sec.top.map((s) => row(s)));
        if (sec.featured.length) out.push(secHead(t("Notícias em destaque", "Featured Stories"), "FEATURED", pager(featuredPage, featPages, (n) => { featuredPage = n; })),
          ...sec.featured.slice(featuredPage * 10, featuredPage * 10 + 10).map((s) => row(s)));
        if (!nothing) out.push(secHead(t("Opinião, pesquisa e newsletters", "Opinion, Research & Newsletters"), "OPINION", ops.length ? pager(opinionPage, opPages, (n) => { opinionPage = n; }) : null),
          ...(ops.length ? ops.slice(opinionPage * 7, opinionPage * 7 + 7).map((s) => row(s))
            : [el("div", { class: "top-note" }, (data.opinion as Story[]).length ? t("Nenhum item com este filtro.", "No item matches this filter.") : t("Nenhum item de opinião ou pesquisa nesta edição.", "No opinion or research item in this edition."))]));
        if (!sec.top.length) out.push(emptyNote());
        if (edition[0] !== "DOCS" && !nothing) {
          const box = ([k, pt, e]: [string, string, string]) => {
            const ck = el("input", { type: "checkbox", class: "top-ck", checked: k === "sports" ? !!data.sports && on.has(k) : on.has(k), onchange: () => toggleCat(k, ck) }) as HTMLInputElement;
            return el("label", { class: "top-sdck", title: k === "sports" ? t("Fonte opcional (BBC Sport): marcar liga a coleta", "Optional source (BBC Sport): checking turns the collection on") : undefined }, ck,
              el("span", { onclick: (x: Event) => { if (ck.checked) { x.preventDefault(); jump(k); } } }, k === "ecogov" ? t("Econ. e gov.", e) : t(pt, e)));
          };
          out.push(el("div", { class: "top-scrollbar" }, el("span", { class: "top-sdlbl" }, t("Rolar para:", "Scroll Down For:")),
            ...CATS.slice(0, MAIN_CATS).map(box), el("span", { class: "top-sdsep", "aria-hidden": "true" }), ...CATS.slice(MAIN_CATS).map(box)));
          for (const [k, pt, e] of CATS) {
            if (!on.has(k) || (k === "sports" && !data.sports)) continue;
            const items = sec.by[k] ?? [];
            const pages = pageCount(items.length, 4);
            const cur = (catPage[k] = Math.min(catPage[k] ?? 0, pages - 1));
            out.push(secHead(t(pt, e), k.toUpperCase(), items.length > 4 ? pager(cur, pages, (n) => { catPage[k] = n; }) : null, { cat: k }),
              ...(items.length ? items.slice(cur * 4, cur * 4 + 4).map((s) => row(s)) : [el("div", { class: "top-note" }, t("Nenhuma notícia nesta seção agora.", "No story in this section right now."))]));
          }
        }
        const wire = wireOf(all, new Set(shown.map((s) => s.key)), 14);
        fill(fwHost, el("div", { class: "top-side-hd" }, el("span", {}, "First Word"), el("span", { class: "top-pipe" }, "|"), el("button", { type: "button", class: "top-more", onclick: () => v.run("FIRS") }, `${t("Mais", "More")} »`)),
          el("div", { class: "top-fw-list" }, ...(wire.length ? wire.map((s, i) => el("div", { class: "top-fw-item", role: "button", tabindex: "0", "data-row": "", title: tip(s), onclick: () => open(wire, i) },
            el("span", { class: `top-fw-hl${s.alert ? " alert" : ""}` }, ...headlineText(s.title, verdictOf(s.key), prefs)), el("span", { class: "top-fw-tm" }, ` [${clk(s)}]`)))
            : [el("div", { class: "top-note" }, t("Nenhuma nota.", "No wire items."))])));
        void paintSpot(false);
      }
      fill(left, ...out);
      v.body.scrollTop = y;
      cursor.restore();
      if (focus) left.querySelector<HTMLElement>(`[data-key="${CSS.escape(focus)}"]`)?.focus({ preventScroll: true });
      paintAi();
      v.setExport(() => ({ name: "top", header: ["n", "manchete", "traducao", "fonte", "hora", "relevancia_ia", "cobertura", "veiculos", "tickers", "url"],
        rows: shown.map((s, i) => [i + 1, s.title, shownTr(verdictOf(s.key), prefs), s.publisher, whenOf(s), score(s) || "", s.rank?.score ?? "", s.outlets, s.tickers.join(" "), s.url ?? ""]) }));
    }
    const emptyNote = () => el("div", { class: "top-empty" },
      (data.stories as Story[]).length ? t("Nenhuma notícia com este filtro.", "No story matches this filter.")
        : collecting(data.meta) ? `${t("Primeira coleta em andamento: as manchetes aparecem em instantes", "First collection in progress: the headlines appear shortly")} (${metaText(data.meta)}).`
          : t("Nenhuma notícia na janela escolhida.", "No story in the chosen window."),
      (data.stories as Story[]).length ? el("button", { type: "button", class: "btn sm", onclick: () => { hidden = []; save(HIDDEN_KEY, hidden); paintSrc(); setDates("all"); clearAll(); } }, t("Limpar filtros", "Clear filters")) : null);
    const jump = (k: string) => v.body.querySelector<HTMLElement>(`[data-top-cat="${k}"]`)?.scrollIntoView({ behavior: "smooth", block: "start" });
    async function toggleCat(k: string, box: HTMLInputElement) {
      const want = box.checked;
      if (want) on.add(k); else on.delete(k);
      save(SECTIONS_KEY, [...on]);
      if (k === "sports") {
        try {
          await post("/api/newspages/sources/w_bbc_sport", { enabled: want });
          data.sports = want;
          if (want) { toast(t("Coletando esportes (BBC Sport)…", "Collecting sports (BBC Sport)…")); setTimeout(() => void refresh(), 5000); }
        } catch (e) {
          on.delete(k);
          toast(errText(e));
        }
      }
      draw();
      if (want) requestAnimationFrame(() => jump(k));
    }

    // ---- loading
    function paintStatus() {
      if (listId === "MKT") { v.status({ source: "brapi", base: t("notícias do mercado", "market news") }); return; }
      if (!data) { if (loadErr) v.status({ source: "/api/top", base: errText(loadErr), badge: "error", badgeText: t("erro", "error") }); return; }
      const m = data.meta;
      v.status({ source: data.source === "CVM IPE" ? "CVM IPE" : `${data.publishers.length} ${t("fontes (RSS, BI)", "sources (RSS, BI)")}`, ingested: m?.as_of,
        base: `${data.total} ${t("notícias", "stories")} · ${data.opinion_total} ${t("de opinião e pesquisa", "opinion and research")} · ${metaText(m)}`,
        badge: loadErr ? "error" : m?.errors?.length ? "stale" : "fresh",
        badgeText: loadErr ? t("erro", "error") : paused ? t("pausado", "paused") : t("ao vivo", "live") });
    }
    let seq = 0;
    async function refresh(hours = hoursOf(st.dates)) {
      const mine = ++seq;
      try {
        const d = await api<any>(`/api/top?${qs({ edition: edition[0], hours, q: st.pills.join(";") || undefined, ticker: st.ticker || undefined, only: st.only.join("|") || undefined })}`, { signal: v.signal, timeoutMs: 60_000 });
        if (mine !== seq || v.signal.aborted) return;
        loadErr = null;
        full = hours >= hoursOf("all");
        if (paused) buffer = d;
        else { data = d; buffer = null; draw(); themes.refresh(); void rankShown(); }
      } catch (e) {
        if (isAbort(e) || mine !== seq) return;
        loadErr = e;
        if (!paused) draw();
      }
      paintPause();
      paintStatus();
    }
    /** AI on the headlines of the page (what is on screen first, at most 160), only when the user turned it on. */
    async function rankShown() {
      paintAi();
      if (!aiWanted(prefs) || !data) return;
      const rows = [...new Map([...shown, ...byRank(data.stories as Story[]).slice(0, 80)].map((s) => [s.key, s])).values()].slice(0, 160);
      await rankItems(rows.map((s) => ({ id: s.key, title: s.title, summary: s.summary, source: s.publisher })), v.signal, () => { if (!paused) draw(); }, paintAi);
      if (!v.signal.aborted) paintAi();
    }

    v.body.replaceChildren(grid);
    draw();
    if (listId === "MKT") { paintStatus(); return; }
    await refresh(Math.min(FIRST_HOURS, hoursOf(st.dates)));
    if (!v.signal.aborted && hoursOf(st.dates) > FIRST_HOURS) void refresh();
    v.every(() => collecting(data?.meta) ? 8_000 : 60_000, () => refresh());
  },
});
