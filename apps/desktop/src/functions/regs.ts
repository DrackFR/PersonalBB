// REGS — Assuntos governamentais e regulatórios / Government & Regulatory Affairs (docs/regs.md §6). The home follows the
// reference screen: at the left TOP Regulation News (press stories about regulation, opened in the NEWS story reader)
// and the Regulatory Updates of each region (official publications, opened in the REGS reader); at the right Policy
// Spotlight, Search Archive, Open for comment, Coming into force, My subscriptions, Resources and Coverage. The pages:
// a region, the press (NEWS), the archive with facets and filter chips (SEARCH), the calendar of comment deadlines and
// effective dates (CAL), the tracker heat table jurisdiction × policy area (MAP), subscriptions and annotated items (MY)
// and the feeds with their switches (SRC). Pure logic: regs-core.ts; the reader and the subscribe dialog: regsreader.ts.
import { api, post } from "../api";
import { register } from "../command";
import { bilingual, dateTime, num, t } from "../format";
import type { MenuItem } from "../menus";
import { fnLink, kvRow, numberKeys, pickField, tabsRow } from "../screen";
import { load, save, settings } from "../state";
import type { View } from "../types";
import { el, emptyState, fill, showError, table, toast, type Col } from "../ui";
import { withBar } from "./actbar";
import { clock } from "./news-core";
import { newsPrefs } from "./newsai";
import { errText, isAbort } from "./newskit";
import {
  activeChips, byWeek, calendarPath, cellOf, clearFilters, closesText, collectingText, daysLeft, daysShort, daysText, dropChip, dueText,
  effectiveText, emptyTails, FACET_KEYS, FACET_TITLES, facetEntries, fallbackMeta, FEED_STATES, feedState, fullDay, hasFilters, heatLevel, hitRanges, HOME_REGIONS,
  itemExport, itemsPath, itemStamp, itemWhen, labelOf, matrixMax, matrixPath, newsPath, PAGE_SIZE, parseTails, pick, pollText, REGION_SHORT, rowChip,
  segments, shortDay, SORTS, subName, subParts, subQueryOf, toCommand, toggleFacet, toTails, ymdIn,
  type FacetKey, type Lang, type Page, type Sort, type Tails,
} from "./regs-core";
import type {
  CalendarAnswer, FeedRow, FeedsAnswer, MatrixAnswer, Pair, PressRow, Region, RegItem, RegsDetail, RegsHome, RegsList, RegsMeta, RegsNews, Sub, TextPolicy,
} from "./regs-types";
import { openRegsReader, subscribeDialog, whenTitle } from "./regsreader";
import { openStory } from "./storyreader";
import { notedStories } from "./storynotes";
import "./regs.css";

const TITLE: Pair = ["Assuntos governamentais e regulatórios", "Government & Regulatory Affairs"];
const SOURCE: Pair = ["Reguladores (REGS)", "Regulators (REGS)"];
const PAGE_NAMES: Record<Exclude<Page, "home" | "region">, Pair> = {
  news: ["Notícias de regulação", "Regulation News"], search: ["Arquivo", "Archive"], cal: ["Calendário", "Calendar"], map: ["Mapa regulatório", "Tracker"],
  my: ["Minhas assinaturas", "My subscriptions"], src: ["Fontes", "Sources"],
};
const TOP_NEWS: Pair = ["TOP Notícias de Regulação", "TOP Regulation News"];
const UPDATES: Pair = ["Atualizações regulatórias", "Regulatory Updates"];
const DAY_CHOICES: [number | null, Pair][] = [[null, ["Todas as datas", "All dates"]], [7, ["Últimos 7 dias", "Last 7 days"]], [30, ["Últimos 30 dias", "Last 30 days"]],
  [90, ["Últimos 90 dias", "Last 90 days"]], [365, ["Último ano", "Last year"]]];
const SORT_LABELS: Record<Sort, Pair> = { new: ["Mais recentes", "Newest"], rank: ["Relevância", "Relevance"], close: ["Prazo de comentários", "Comment deadline"], effective: ["Data de vigência", "Effective date"] };
const TEXT_LABELS: Record<TextPolicy, Pair> = { show: ["Texto no app", "Text in the app"], brief: ["Só no resumo de IA", "AI brief only"], none: ["Título e resumo", "Title and lead"] };
const RESOURCES: [cmd: string, label: Pair][] = [
  ["BI SEARCH REGULATION", ["Pesquisa sobre regulação", "Regulation research"]], ["CENB", ["Bancos centrais", "Central banks"]],
  ["CAL", ["Calendário econômico", "Economic calendar"]], ["DOCS", ["Documentos de empresas", "Company filings"]],
  ["ALRT", ["Alertas", "Alerts"]], ["SOURCES", ["Fontes de dados", "Data sources"]],
];
const MAP_BY_KEY = "pbb.regs.mapby";

/** Choices of a panel's pages that are not in the tails (they last for the session). */
let newsHours = 48, calAhead = 120, calBack = 14, srcRegion: Region | "" = "", srcErrors = false;

type Kid = Node | string | null | undefined | false;

register({
  name: "REGS",
  aliases: ["REGU", "GOVT"],
  title: ["Assuntos governamentais e regulatórios", "Government & Regulatory Affairs"],
  tails: ["BR", "AMER", "EU", "UK", "APAC", "GLOBAL", "NEWS", "CAL", "MAP", "MY", "SRC", "SEARCH"],
  usage: "REGS [BR|AMER|EU|UK|APAC|GLOBAL|NEWS|CAL|MAP|MY|SRC] [SEARCH <termos>]",
  examples: ["REGS", "REGS EU", "REGS BR", "REGS CAL", "REGS MAP", "REGS SEARCH basileia"],
  help: [
    "Inteligência regulatória: regras, propostas, consultas públicas, orientações, sanções e sinais de política de reguladores, bancos centrais, governos, legislativos e organismos internacionais, por jurisdição. A tela inicial segue o terminal: à esquerda as notícias de regulação da imprensa (TOP Regulation News) e as atualizações de cada região (Brasil, UE, Reino Unido, Américas, APAC, Global), lidas dos feeds oficiais; à direita o destaque regulatório (a publicação mais importante dos últimos 7 dias e por quê), a busca no arquivo, as consultas abertas a comentários com os dias que faltam, o que entra em vigor, as suas assinaturas com as novas publicações, atalhos (BI, CENB, CAL, DOCS, ALRT, SOURCES) e a cobertura das fontes. Uma publicação abre no leitor regulatório com o resumo de IA (com a sua chave, a partir do texto oficial quando a licença permite), o documento, os itens relacionados e a cobertura da imprensa. Páginas: região (BR, EU, UK, AMER, APAC, GLOBAL), NEWS (imprensa), SEARCH <termos> (arquivo com facetas por região, jurisdição, regulador, tipo, área, estágio e ano; \"frase exata\" e -exclusão; salva como assinatura), CAL (prazos de comentários e datas de vigência por semana), MAP (mapa de calor jurisdição × área), MY (assinaturas e itens anotados) e SRC (as fontes, com liga/desliga e leitura imediata). Filtros: R:SEC,ESMA reguladores, J:US,BR jurisdições, T:PROPOSAL tipos, A:CRYPTO áreas, S:OPEN estágio, D:30 dias, Y:2026 ano, SORT:RANK|NEW|CLOSE|EFFECTIVE. Número + Enter abre a linha.",
    "Regulatory intelligence: rules, proposals, consultations, guidance, enforcement and policy signals from regulators, central banks, governments, legislatures and international standard setters, by jurisdiction. The home follows the terminal: at the left the press stories about regulation (TOP Regulation News) and the updates of each region (Brazil, EU, UK, Americas, APAC, Global), read from the official feeds; at the right the policy spotlight (the most important item of the last 7 days and why), the archive search, the consultations open for comment with the days left, what comes into force, your subscriptions with their new items, shortcuts (BI, CENB, CAL, DOCS, ALRT, SOURCES) and the coverage of the feeds. An item opens in the regulatory reader with the AI briefing (with your key, from the official text when the licence allows), the document, related items and press coverage. Pages: a region (BR, EU, UK, AMER, APAC, GLOBAL), NEWS (press), SEARCH <terms> (the archive with facets by region, jurisdiction, regulator, type, area, stage and year; \"exact phrase\" and -exclusion; saved as a subscription), CAL (comment deadlines and effective dates by week), MAP (heat table jurisdiction × policy area), MY (subscriptions and annotated items) and SRC (the feeds, with on/off switches and poll now). Filters: R:SEC,ESMA regulators, J:US,BR jurisdictions, T:PROPOSAL types, A:CRYPTO areas, S:OPEN stage, D:30 days, Y:2026 year, SORT:RANK|NEW|CLOSE|EFFECTIVE. A number + Enter opens the row.",
  ],
  async render(v: View) {
    const s = parseTails(v.ctx.tails);
    const c = screen(v, s);
    v.body.addEventListener("keydown", (e) => {
      const r = (e.target as HTMLElement).closest?.<HTMLElement>("[data-row]");
      if (r && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); e.stopPropagation(); r.click(); }
    }, { signal: v.signal });
    const page = { home: homePage, region: listPage, search: listPage, news: newsPage, cal: calPage, map: mapPage, my: myPage, src: srcPage }[s.page];
    await page(c);
    if (s.id && !v.signal.aborted) void openItem(c, s.id);
  },
});

// ------------------------------------------------------------------ the screen: header, tabs, shared helpers

interface Scr {
  v: View;
  s: Tails;
  /** The stable child of the body ([data-stories]): the pages fill it, the readers open over it. */
  root: HTMLElement;
  meta: RegsMeta;
  metaP: Promise<RegsMeta>;
  lang(): Lang;
  L(p: Pair | null | undefined, fallback?: string): string;
  lab(kind: FacetKey, id: string): string;
  today(): string;
  /** Another REGS page (panel history keeps Back working). */
  go(next: Partial<Tails>): void;
  /** This page with some tails changed (the reader's ID: dropped). */
  with(change: Partial<Tails>): void;
  /** Put the root back after an error or empty state took the body. */
  mount(): void;
  setLine(...kids: Kid[]): void;
  status(asOf: string | null | undefined, base: string, o?: { collecting?: boolean; err?: unknown }): void;
  openRegs(items: RegItem[], i: number, title?: string): void;
  openPress(rows: PressRow[], i: number): void;
  refresh: () => void;
  settings: () => MenuItem[];
  onReaderClose: () => void;
}

let metaCache: { at: number; meta: RegsMeta } | null = null;
/** The vocabularies (kept 10 minutes); the labels fall back to built-in ones when the route fails. */
async function getMeta(signal: AbortSignal): Promise<RegsMeta> {
  if (metaCache && Date.now() - metaCache.at < 10 * 60_000) return metaCache.meta;
  try {
    const m = await api<RegsMeta>("/api/regs/meta", { signal });
    const base = fallbackMeta();
    metaCache = { at: Date.now(), meta: { ...base, ...m, types: { ...base.types, ...m.types }, stages: { ...base.stages, ...m.stages }, regions: { ...base.regions, ...m.regions } } };
    return metaCache.meta;
  } catch (e) {
    if (isAbort(e)) throw e;
    return metaCache?.meta ?? fallbackMeta();
  }
}

function screen(v: View, s: Tails): Scr {
  const root = el("div", { class: "regs-root", "data-stories": "" }, skeleton());
  const line = el("div", { class: "fa-line regs-line", hidden: true });
  const metaP = getMeta(v.signal);
  metaP.catch(() => { /* an abort: the page's own request reports it */ });
  const c: Scr = {
    v, s, root, metaP, meta: metaCache?.meta ?? fallbackMeta(),
    lang: () => (settings.lang === "en" ? "en" : "pt"),
    L: (p, fallback = "") => pick(p, c.lang(), fallback),
    lab: (kind, id) => labelOf(c.meta, kind, id, c.lang()),
    today: () => ymdIn(new Date(), settings.tz),
    go: (next) => v.run(toCommand({ ...emptyTails(), ...next })),  // a page change: in the panel history, so Back works
    with: (change) => v.retail(toTails({ ...s, id: null, ...change })),
    mount: () => { if (!v.signal.aborted && !root.isConnected) v.body.replaceChildren(root); },  // a late callback never brings an old page back
    setLine: (...kids) => { fill(line, ...kids); line.hidden = !line.childElementCount; },
    status: (asOf, base, o = {}) => v.status({
      source: t(...SOURCE), ingested: asOf ?? undefined, base,
      badge: o.err ? "error" : o.collecting ? "stale" : "fresh",
      badgeText: o.err ? t("erro", "error") : o.collecting ? t("coletando", "collecting") : t("ao vivo", "live"),
    }),
    openRegs: (items, i, title) => openRegsReader(v, items, i, { meta: c.meta, title, onClose: () => c.onReaderClose() }),
    openPress: (rows, i) => openStory(v, rows, i, newsPrefs()),
    refresh: () => v.retail(v.ctx.tails),
    settings: () => [],
    onReaderClose: () => {},
  };
  const tab = (label: Pair, on: boolean, to: Partial<Tails>) => ({ label: t(...label), on, run: () => c.go(to) });
  const tabs = tabsRow([
    tab(["Início", "Home"], s.page === "home", { page: "home" }),
    ...HOME_REGIONS.map((r) => tab(REGION_SHORT[r], s.page === "region" && s.region === r, { page: "region", region: r })),
    tab(["Calendário", "Calendar"], s.page === "cal", { page: "cal" }),
    tab(["Mapa", "Tracker"], s.page === "map", { page: "map" }),
    tab(["Arquivo", "Archive"], s.page === "search", { page: "search" }),
    tab(["Minhas", "My"], s.page === "my", { page: "my" }),
    tab(["Fontes", "Sources"], s.page === "src", { page: "src" }),
  ]);
  const name = s.page === "home" ? "" : s.page === "region" ? t(...REGION_SHORT[s.region ?? "BR"]) : t(...PAGE_NAMES[s.page]);
  const head = withBar(v, {
    title: name ? `${t(...TITLE)} · ${name}` : t(...TITLE),
    refresh: () => c.refresh(),
    settings: () => c.settings(),
    cmds: [["BI SEARCH REGULATION", t("Pesquisa sobre regulação", "Regulation research")], ["TOP", t("Principais notícias", "Top news")],
      ["CENB", t("Bancos centrais", "Central banks")], ["CAL", t("Calendário econômico", "Economic calendar")], ["DS", t("Busca de documentos", "Document search")]],
  }, tabs);
  head.append(line);
  v.tool.replaceChildren(head);
  v.body.replaceChildren(root);
  return c;
}

const skeleton = () => el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "80%" } }), el("div", { style: { width: "60%" } }));
const note = (text: string) => el("div", { class: "regs-note" }, text);
const btn = (label: string, run: () => void, o: { disabled?: boolean; cls?: string; title?: string } = {}) =>
  el("button", { type: "button", class: `btn sm${o.cls ? ` ${o.cls}` : ""}`, disabled: o.disabled, title: o.title, onclick: run }, label);
const more = (run: () => void) => el("button", { type: "button", class: "regs-more", onclick: run }, `${t("Mais", "More")} »`);
/** A section header of the left column: white bold title, then "More »". */
const secHead = (title: string, run?: (() => void) | null, extra?: Kid) =>
  el("div", { class: "regs-sh" }, el("span", { class: "regs-sht" }, title), extra ?? null, run ? more(run) : null);
/** A box header of the right column. */
const sideHead = (title: string, run?: (() => void) | null, extra?: Kid) =>
  el("div", { class: "regs-side-hd" }, el("span", {}, title), run ? more(run) : null, el("span", { class: "regs-sp" }), extra ?? null);
const errLine = (e: unknown, retry: () => void) =>
  el("div", { class: "regs-err", role: "alert" }, `${t("Última atualização falhou", "Last refresh failed")}: ${errText(e)} `, btn(t("Tentar de novo", "Retry"), retry));
const http = (u: string | null | undefined): u is string => !!u && /^https?:\/\//i.test(u);
function openUrl(u: string | null | undefined) {
  if (http(u)) window.open(u, "_blank", "noopener");
  else toast(t("Este item não tem link", "This item has no link"));
}
/** A field that keeps its keys from the terminal's command line (Enter runs `enter`). */
function field(value: string, placeholder: string, label: string, enter: (x: string) => void, cls = "") {
  const f = el("input", { class: `field sm regs-field ${cls}`.trim(), value, placeholder, spellcheck: "false", "aria-label": label }) as HTMLInputElement;
  f.addEventListener("keydown", (e) => {
    e.stopPropagation();
    if (e.key === "Enter") enter(f.value.trim());
    else if (e.key === "Escape") f.blur();
  });
  return f;
}
const feedPath = (id: string) => (/^[\w:.-]+$/.test(id) ? id : encodeURIComponent(id));

function regTip(c: Scr, it: RegItem): string {
  const facts = [it.publisher, c.lab("jurisdiction", it.jurisdiction), c.lab("type", it.type), it.stage ? c.lab("stage", it.stage) : "", it.ref ?? ""].filter(Boolean).join(" · ");
  return [it.title, it.summary ?? "", facts].filter(Boolean).join("\n\n");
}
function pressTip(p: PressRow): string {
  return [p.title, p.summary ?? "", p.regulators.length ? `${t("Reguladores citados", "Regulators named")}: ${p.regulators.join(", ")}` : "",
    p.others.length ? `${t("Também em", "Also in")}: ${p.others.map((o) => o.publisher).join(", ")}` : "", p.publisher].filter(Boolean).join("\n\n");
}
const pressWhen = (p: PressRow) => p.published_at ?? p.collected_at ?? "";
const typeChip = (c: Scr, it: RegItem) => el("span", { class: "regs-chip type" }, c.lab("type", it.type));
const stageChip = (c: Scr, it: RegItem) => (it.stage ? el("span", { class: `regs-chip st-${it.stage}` }, c.lab("stage", it.stage)) : null);

/** A row of the reference: n) headline (amber) [deadline chip] SRC (red) time. */
function regRow(c: Scr, it: RegItem, n: number, open: () => void): HTMLElement {
  const chip = rowChip(it, c.today(), c.lang());
  return el("div", { class: `regs-row${it.significant ? " sig" : ""}`, role: "button", tabindex: "0", "data-row": "", "data-key": it.key, title: regTip(c, it), onclick: open },
    el("span", { class: "regs-n" }, `${n})`),
    el("span", { class: "regs-hl" }, it.title),
    chip ? el("span", { class: `regs-chip ${chip.cls}` }, chip.text) : el("span"),
    el("span", { class: "regs-src", title: it.publisher }, it.regulator),
    el("span", { class: "regs-tm", title: whenTitle(itemStamp(it, settings.tz)) }, clock(itemStamp(it, settings.tz), settings.tz)));
}
function pressRow(p: PressRow, n: number, open: () => void): HTMLElement {
  return el("div", { class: "regs-row press", role: "button", tabindex: "0", "data-row": "", "data-key": p.key, title: pressTip(p), onclick: open },
    el("span", { class: "regs-n" }, `${n})`),
    el("span", { class: "regs-hl" }, p.title),
    p.outlets > 1 ? el("span", { class: "regs-bdg", title: `${p.outlets} ${t("veículos", "outlets")}` }, String(Math.min(9, p.outlets))) : el("span"),
    el("span", { class: "regs-src", title: p.publisher }, p.code),
    el("span", { class: "regs-tm", title: whenTitle(pressWhen(p)) }, clock(pressWhen(p), settings.tz)));
}

async function openItem(c: Scr, key: string) {
  try {
    const d = await api<RegsDetail>(`/api/regs/item/${encodeURIComponent(key)}?today=${c.today()}`, { signal: c.v.signal });
    if (!c.v.signal.aborted) c.openRegs([d.item], 0);
  } catch (e) {
    if (!isAbort(e)) toast(`${t("Publicação não encontrada", "Item not found")}: ${errText(e)}`);
  }
}

// ------------------------------------------------------------------ home

async function homePage(c: Scr) {
  const { v } = c;
  let data: RegsHome | null = null, err: unknown = null, seq = 0;
  let opens: (() => void)[] = [];
  const left = el("div", { class: "regs-left" }, skeleton());
  // the right column's boxes stay put (the search field keeps what is typed across the refresh)
  const spotHost = el("section", { class: "regs-box" });
  const input = field("", t("Palavras, \"frase\", -excluir", "Words, \"phrase\", -exclude"), t("Buscar no arquivo", "Search the archive"),
    (q) => c.go({ page: "search", q: q.toLowerCase() }));
  const areasHost = el("div", { class: "regs-areas" });
  const searchBox = el("section", { class: "regs-box" }, sideHead(t("Buscar no arquivo", "Search Archive"), () => c.go({ page: "search" })),
    el("div", { class: "regs-search" }, input, btn(t("Buscar", "Search"), () => c.go({ page: "search", q: input.value.trim().toLowerCase() }))), areasHost);
  const dlHost = el("section", { class: "regs-box" }), effHost = el("section", { class: "regs-box" });
  const subsHost = el("section", { class: "regs-box" }), covHost = el("section", { class: "regs-box" });
  const resBox = el("section", { class: "regs-box" }, sideHead(t("Recursos", "Resources")),
    ...RESOURCES.map(([cmd, label]) => fnLink(null, t(...label), cmd.split(" ")[0], () => v.run(cmd))));
  fill(c.root, el("div", { class: "regs-grid" }, left, el("aside", { class: "regs-right" }, spotHost, searchBox, dlHost, effHost, subsHost, resBox, covHost)));
  numberKeys(v, (n) => (opens[n - 1] ? (opens[n - 1](), true) : false));
  c.refresh = () => void refresh();
  c.onReaderClose = () => void refresh();

  function draw() {
    if (!data) return;
    const d = data, lang = c.lang(), today = c.today();
    const regAll = HOME_REGIONS.flatMap((r) => d.regions?.[r] ?? []);
    if (d.collecting && !d.top.length && !regAll.length) {
      emptyState(v, `${collectingText(d.collecting, "pt")}: as publicações aparecem em instantes.`, `${collectingText(d.collecting, "en")}: the items appear shortly.`, ["REGS SRC"]);
      c.status(d.as_of, collectingText(d.collecting, lang), { collecting: true });
      return;
    }
    c.mount();
    const y = v.body.scrollTop;
    opens = [];
    const out: Kid[] = [];
    if (err) out.push(errLine(err, () => void refresh()));
    if (d.collecting) out.push(note(collectingText(d.collecting, lang)));
    out.push(secHead(t(...TOP_NEWS), () => c.go({ page: "news" })));
    d.top.forEach((p, i) => { const open = () => c.openPress(d.top, i); opens.push(open); out.push(pressRow(p, opens.length, open)); });
    if (!d.top.length) out.push(note(t("Nenhuma notícia de regulação nas últimas 72 horas.", "No regulation story in the last 72 hours.")));
    for (const r of HOME_REGIONS) {
      const items = d.regions?.[r] ?? [];
      out.push(secHead(`${t(...UPDATES)} – ${t(...REGION_SHORT[r])}`, () => c.go({ page: "region", region: r })));
      for (const it of items) {
        const i = regAll.indexOf(it), open = () => c.openRegs(regAll, i, t(...UPDATES));
        opens.push(open);
        out.push(regRow(c, it, opens.length, open));
      }
      if (!items.length) out.push(note(t("Nenhuma publicação recente desta região.", "No recent item from this region.")));
    }
    fill(left, ...out);

    // Policy Spotlight
    const sp = d.spotlight;
    fill(spotHost, sideHead(t("Destaque regulatório", "Policy Spotlight"), () => c.go({ page: "search", sort: "rank", days: 7 })),
      sp ? el("div", { class: "regs-spot", role: "button", tabindex: "0", "data-row": "", title: regTip(c, sp), onclick: () => c.openRegs([sp], 0, t("Destaque regulatório", "Policy Spotlight")) },
        el("div", { class: "regs-spot-top" }, el("span", { class: "regs-code", title: sp.publisher }, sp.regulator),
          el("span", { class: "regs-chips" }, typeChip(c, sp), stageChip(c, sp), sp.comment_close ? el("span", { class: "regs-chip open" }, closesText(sp.comment_close, today, lang)) : null)),
        el("div", { class: "regs-spot-title" }, sp.title),
        sp.summary ? el("div", { class: "regs-spot-lead" }, sp.summary) : null,
        sp.why?.length ? el("ul", { class: "regs-why", "aria-label": t("Por que está em destaque", "Why it is in the spotlight") }, ...sp.why.slice(0, 4).map((w) => el("li", {}, c.L(w)))) : null,
        el("div", { class: "regs-spot-foot" }, [sp.publisher, c.lab("jurisdiction", sp.jurisdiction), whenTitle(itemStamp(sp, settings.tz))].filter(Boolean).join(" · ")))
        : note(t("Nada em destaque nos últimos 7 dias.", "Nothing in the spotlight in the last 7 days.")));

    // Search Archive: the most active areas
    fill(areasHost, ...(d.areas ?? []).slice(0, 10).map((a) => el("button", { type: "button", class: "chip regs-area", title: t(`${a.n} publicações em 30 dias`, `${a.n} items in 30 days`),
      onclick: () => c.go({ page: "search", area: [a.id], days: 30 }) }, c.lab("area", a.id), el("span", { class: "regs-cnt" }, String(a.n)))));

    // Open for comment, Coming into force
    const dateList = (items: RegItem[], dateOf: (x: RegItem) => string | null, title: string, closing: boolean) => items.map((it, i) => {
      const n = daysLeft(dateOf(it), today);
      return el("div", { class: "regs-dl", role: "button", tabindex: "0", "data-row": "", title: `${regTip(c, it)}\n\n${closing ? closesText(dateOf(it), today, lang) : effectiveText(dateOf(it), today, lang)}`,
        onclick: () => c.openRegs(items, i, title) },
        el("span", { class: "regs-src" }, it.regulator), el("span", { class: "regs-dl-t" }, it.title),
        el("span", { class: `regs-days${closing && n !== null && n <= 7 ? " soon" : ""}` }, closing ? daysShort(n, lang) : shortDay(dateOf(it), lang)));
    });
    const dlTitle = t("Abertas a comentários", "Open for comment"), effTitle = t("Entram em vigor", "Coming into force");
    fill(dlHost, sideHead(dlTitle, () => c.go({ page: "cal" })),
      ...(d.deadlines.length ? dateList(d.deadlines, (x) => x.comment_close, dlTitle, true) : [note(t("Nenhuma consulta aberta agora.", "No consultation open right now."))]));
    fill(effHost, sideHead(effTitle, () => c.go({ page: "cal" })),
      ...(d.effective.length ? dateList(d.effective, (x) => x.effective_on, effTitle, false) : [note(t("Nada entra em vigor nos próximos 60 dias.", "Nothing comes into force in the next 60 days."))]));

    // My subscriptions
    const newSub = () => subscribeDialog(v, { name: "", query: {} }, c.meta, () => void refresh());
    fill(subsHost, sideHead(t("Minhas assinaturas", "My subscriptions"), () => c.go({ page: "my" }),
      el("button", { type: "button", class: "regs-more", title: t("Nova assinatura", "New subscription"), onclick: newSub }, "+")),
      ...(d.subs.length ? d.subs.map((x) => el("div", { class: "regs-subrow", role: "button", tabindex: "0", "data-row": "", onclick: () => c.go({ page: "search", sub: x.id }) },
        el("span", { class: "regs-subn" }, x.name),
        x.new ? el("span", { class: "regs-badge" }, `${x.new} ${t(x.new === 1 ? "nova" : "novas", "new")}`) : el("span", { class: "regs-mut" }, "0")))
        : [note(t("Nenhuma assinatura: salve uma busca do arquivo ou use +.", "No subscription: save an archive search or use +."))]));

    // Coverage
    const st = d.stats;
    fill(covHost, sideHead(t("Cobertura", "Coverage"), () => c.go({ page: "src" })),
      kvRow(t("Fontes em dia", "Feeds OK"), `${num(st.feeds_ok, 0)} / ${num(st.feeds_total, 0)}`),
      kvRow(t("Reguladores", "Regulators"), num(st.regulators, 0)),
      kvRow(t("Publicações (7 dias)", "Items (7 days)"), num(st.items_7d, 0)),
      kvRow(t("No arquivo", "In the archive"), num(st.items_total, 0)),
      st.mirrors ? kvRow(t("Feeds espelhados do BI", "Feeds mirrored from BI"), num(st.mirrors, 0)) : null,
      kvRow(t("Atualizado", "As of"), d.as_of ? dateTime(d.as_of) : "—"));

    v.body.scrollTop = y;
    const rows: (string | number | null)[][] = [
      ...d.top.map((p, i) => [i + 1, "press", p.title, p.publisher, p.code, pressWhen(p), p.url ?? ""]),
      ...regAll.map((it, i) => [d.top.length + i + 1, it.region, it.title, it.publisher, it.regulator, itemWhen(it), it.url]),
    ];
    v.setExport(() => ({ name: "regs", header: ["n", "bloco", "titulo", "publicador", "fonte", "data", "url"], rows }));
    c.status(d.as_of, `${num(st.feeds_ok, 0)}/${num(st.feeds_total, 0)} ${t("fontes em dia", "feeds OK")} · ${num(st.items_7d, 0)} ${t("publicações em 7 dias", "items in 7 days")}`,
      { collecting: !!d.collecting, err });
  }

  async function refresh() {
    const mine = ++seq;
    try {
      const [meta, d] = await Promise.all([c.metaP, api<RegsHome>(`/api/regs/home?today=${c.today()}`, { signal: v.signal, timeoutMs: 60_000 })]);
      if (mine !== seq || v.signal.aborted) return;
      c.meta = meta;
      data = { as_of: null, collecting: null, top: [], spotlight: null, deadlines: [], effective: [], areas: [], subs: [], ...(d as Partial<RegsHome>),
        regions: { ...d.regions } as RegsHome["regions"], stats: { items_7d: 0, items_total: 0, regulators: 0, feeds_ok: 0, feeds_total: 0, mirrors: 0, ...(d.stats as Partial<RegsHome["stats"]> | undefined) } };
      err = null;
    } catch (e) {
      if (isAbort(e) || mine !== seq) return;
      err = e;
      if (!data) return showError(v, e);
    }
    draw();
  }

  await refresh();
  v.every(() => (data?.collecting ? 8_000 : 60_000), () => refresh());
}

// ------------------------------------------------------------------ region and archive (SEARCH): list + facets

async function listPage(c: Scr) {
  const { v, s } = c;
  let data: RegsList | null = null, err: unknown = null, seq = 0, offset = 0, sub: Sub | null = null;
  const facetsHost = el("aside", { class: "regs-facets", "aria-label": t("Filtros", "Filters") });
  const main = el("div", { class: "regs-main" }, skeleton());
  fill(c.root, el("div", { class: "regs-lgrid" }, facetsHost, main));
  const title = s.page === "region" && s.region ? `${t(...UPDATES)} – ${t(...REGION_SHORT[s.region])}` : t("Arquivo regulatório", "Regulatory archive");

  // the field line: search words (archive), period, order, save as subscription
  const dayItems = (): MenuItem[] => DAY_CHOICES.map(([d, label]) => ({ label: t(...label), checked: s.days === d, run: () => c.with({ days: d }) }));
  const sortItems = (): MenuItem[] => SORTS.map((x) => ({ label: t(...SORT_LABELS[x]), checked: (s.sort ?? "new") === x, run: () => c.with({ sort: x === "new" ? null : x }) }));
  const dayText = DAY_CHOICES.find(([d]) => d === s.days)?.[1] ?? null;
  const countEl = el("span", { class: "fa-note" });
  const saveSub = () => subscribeDialog(v, { name: subName(subQueryOf(s), c.meta, c.lang()), query: subQueryOf(s) }, c.meta);
  c.setLine(
    s.page === "search" ? el("span", { class: "fa-lbl" }, t("Buscar", "Search")) : null,
    s.page === "search" ? field(s.q, t("Palavras, \"frase\", -excluir", "Words, \"phrase\", -exclude"), t("Buscar no arquivo", "Search the archive"), (q) => c.with({ q: q.toLowerCase() }), "regs-qf") : null,
    el("span", { class: "fa-lbl" }, t("Período", "Period")),
    pickField(dayText ? t(...dayText) : t(`Últimos ${s.days} dias`, `Last ${s.days} days`), dayItems),
    el("span", { class: "fa-lbl" }, t("Ordem", "Sort")),
    pickField(t(...SORT_LABELS[s.sort ?? "new"]), sortItems),
    el("span", { class: "fa-gap" }), countEl,
    btn(`☆ ${t("Salvar como assinatura", "Save as subscription")}`, saveSub, { title: t("Palavras, região, jurisdições, reguladores, tipos e áreas desta lista", "Words, region, jurisdictions, regulators, types and areas of this list") }));
  c.settings = () => [...sortItems().map((x, i) => (i ? x : { ...x, head: t("Ordem", "Sort") })), ...dayItems().map((x, i) => (i ? x : { ...x, head: t("Período", "Period"), sep: true }))];
  c.refresh = () => void load(true);

  const lang = () => c.lang();
  const isNew = (it: RegItem) => !!sub && it.first_seen > (sub.seen_at ?? sub.created_at);
  const titleCell = (it: RegItem) => {
    const segs = s.q ? segments(it.title, hitRanges(it.title, s.q)) : [{ text: it.title, hit: false }];
    return el("span", { class: "regs-tt" }, ...segs.map((g) => (g.hit ? el("mark", { class: "regs-hit" }, g.text) : g.text)),
      it.ref ? el("span", { class: "regs-ref" }, ` · ${it.ref}`) : null);
  };
  const cols: Col<RegItem>[] = [
    { key: "published_at", label: t("Data", "Date"), width: "62px", raw: (r) => itemWhen(r), fmt: (_x, r) => el("span", { class: "regs-tm", title: whenTitle(itemStamp(r, settings.tz)) }, clock(itemStamp(r, settings.tz), settings.tz)) },
    { key: "regulator", label: t("Fonte", "Src"), width: "62px", fmt: (_x, r) => el("span", { class: "regs-src", title: r.publisher }, r.regulator) },
    { key: "title", label: t("Título", "Title"), fmt: (_x, r) => titleCell(r), title: (r) => regTip(c, r) },
    { key: "type", label: t("Tipo", "Type"), width: "112px", fmt: (x) => c.lab("type", String(x ?? "")) },
    { key: "stage", label: t("Estágio", "Stage"), width: "128px", fmt: (x) => (x ? el("span", { class: `regs-st st-${x}` }, c.lab("stage", String(x))) : "") },
    { key: "comment_close", label: t("Prazo / vigência", "Closes / Effective"), width: "128px", raw: (r) => r.comment_close ?? r.effective_on,
      fmt: (_x, r) => { const ch = rowChip(r, c.today(), lang()); return el("span", { class: `regs-due ${ch?.cls ?? ""}` }, dueText(r, c.today(), lang())); } },
  ];

  function drawFacets() {
    const f = data?.facets;
    fill(facetsHost, ...FACET_KEYS.filter((k) => !(k === "region" && s.page === "region")).map((k) => {
      const list = facetEntries(f, k, s, c.meta, lang(), k === "regulator" || k === "jurisdiction" ? 15 : 12);
      if (!list.length) return null;
      return el("section", { class: "regs-fc" }, el("div", { class: "regs-fch" }, c.L(FACET_TITLES[k])),
        ...list.map((e) => el("button", { type: "button", class: `regs-fci${e.on ? " on" : ""}`, "aria-pressed": String(e.on), title: e.title ?? e.label,
          onclick: () => c.go(toggleFacet(s, k, e.id)) }, el("span", { class: "regs-fcl" }, e.label), el("span", { class: "regs-fcn" }, e.n ? num(e.n, 0) : ""))));
    }));
  }

  function draw() {
    if (!data) return;
    const d = data;
    if (d.collecting && !d.items.length && !hasFilters(s)) {
      emptyState(v, `${collectingText(d.collecting, "pt")}: as publicações aparecem em instantes.`, `${collectingText(d.collecting, "en")}: the items appear shortly.`, ["REGS SRC"]);
      c.status(d.as_of, collectingText(d.collecting, lang()), { collecting: true });
      return;
    }
    c.mount();
    const y = v.body.scrollTop;
    drawFacets();
    const chips = activeChips(s, c.meta, lang()).map((ch) => (ch.key === "sub" && sub ? { ...ch, label: `${t("Assinatura", "Subscription")}: ${sub.name}` } : ch));
    const chipRow = chips.length ? el("div", { class: "regs-chiprow" },
      ...chips.map((ch) => el("span", { class: "regs-fchip" }, ch.label,
        el("button", { type: "button", class: "regs-x", title: t("Remover este filtro", "Remove this filter"), "aria-label": t("Remover", "Remove"), onclick: () => c.go(dropChip(s, ch)) }, "×"))),
      el("button", { type: "button", class: "regs-more", onclick: () => c.go(clearFilters(s)) }, t("Limpar tudo", "Clear all"))) : null;
    const banner = sub ? el("div", { class: "regs-subbar" },
      el("span", {}, `${t("Assinatura", "Subscription")}: `), el("b", {}, sub.name),
      el("span", { class: "regs-mut" }, ` · ${sub.new} ${t(sub.new === 1 ? "nova" : "novas", "new")} · ${t("vista em", "seen")} ${sub.seen_at ? dateTime(sub.seen_at) : "—"}`),
      el("span", { class: "regs-sp" }),
      btn(t("Marcar como vista", "Mark as seen"), () => void markSeen(), { disabled: !sub.new }),
      btn(t("Gerenciar (MY)", "Manage (MY)"), () => c.go({ page: "my" }))) : null;
    const to = offset + d.items.length;
    const pager = d.total > PAGE_SIZE || offset > 0 ? el("div", { class: "regs-pager" },
      btn("◀", () => { offset = Math.max(0, offset - PAGE_SIZE); v.body.scrollTop = 0; void load(); }, { disabled: offset <= 0, title: t("Página anterior", "Previous page") }),
      el("span", {}, `${num(offset + 1, 0)}–${num(to, 0)} ${t("de", "of")} ${num(d.total, 0)}`),
      btn("▶", () => { offset += PAGE_SIZE; v.body.scrollTop = 0; void load(); }, { disabled: to >= d.total, title: t("Próxima página", "Next page") })) : null;
    const body = d.items.length
      ? table(d.items, cols, { numbered: true, fit: true, sortable: false, rowClass: (r) => (isNew(r) ? "regs-new" : ""), onRow: (r) => c.openRegs(d.items, d.items.indexOf(r), title) })
      : el("div", { class: "empty" }, d.collecting ? collectingText(d.collecting, lang()) : t("Nenhuma publicação com estes filtros.", "No item matches these filters."),
        hasFilters(s) ? el("div", { class: "ex" }, btn(t("Limpar filtros", "Clear filters"), () => c.go(clearFilters(s)))) : null);
    fill(main, err ? errLine(err, () => void load()) : null, d.collecting ? note(collectingText(d.collecting, lang())) : null, chipRow, banner, body, pager);
    countEl.textContent = `${num(d.total, 0)} ${t(d.total === 1 ? "publicação" : "publicações", d.total === 1 ? "item" : "items")}`;
    v.body.scrollTop = y;
    const ex = itemExport(d.items, c.meta, lang());
    v.setExport(() => ({ name: s.page === "region" ? `regs-${(s.region ?? "").toLowerCase()}` : "regs-arquivo", header: ex.header, rows: ex.rows }));
    c.status(d.as_of, `${num(d.total, 0)} ${t("publicações", "items")}${d.window_days ? ` · ${d.window_days} ${t("dias", "days")}` : ""}`, { collecting: !!d.collecting, err });
  }

  async function markSeen() {
    if (!sub) return;
    try {
      await post("/api/regs/subs", { action: "seen", id: sub.id }, {}, { signal: v.signal });
      await load();
    } catch (e) {
      if (!isAbort(e)) toast(errText(e));
    }
  }

  async function load(kick = false) {
    const mine = ++seq;
    try {
      const subsP = s.sub ? api<{ subs: Sub[] }>(`/api/regs/subs?today=${c.today()}`, { signal: v.signal }).catch((e) => { if (isAbort(e)) throw e; return null; }) : Promise.resolve(null);
      const [meta, d, subs] = await Promise.all([c.metaP, api<RegsList>(itemsPath(s, { offset, facets: true, refresh: kick, today: c.today() }), { signal: v.signal, timeoutMs: 60_000 }), subsP]);
      if (mine !== seq || v.signal.aborted) return;
      c.meta = meta;
      data = { total: 0, window_days: null, as_of: null, collecting: null, ...(d as Partial<RegsList>), items: d.items ?? [] };
      err = null;
      if (subs) sub = (subs.subs ?? []).find((x) => x.id === s.sub) ?? null;
    } catch (e) {
      if (isAbort(e) || mine !== seq) return;
      err = e;
      if (!data) return showError(v, e);
    }
    draw();
  }

  await load();
  v.every(() => (data?.collecting ? 8_000 : 60_000), () => load());
}

// ------------------------------------------------------------------ NEWS: press stories about regulation

async function newsPage(c: Scr) {
  const { v, s } = c;
  let data: RegsNews | null = null, err: unknown = null, seq = 0;
  let opens: (() => void)[] = [];
  const list = el("div", { class: "regs-left regs-solo" }, skeleton());
  fill(c.root, list);
  numberKeys(v, (n) => (opens[n - 1] ? (opens[n - 1](), true) : false));
  const HOURS: [number, Pair][] = [[24, ["Últimas 24 horas", "Last 24 hours"]], [48, ["Últimas 48 horas", "Last 48 hours"]], [72, ["Últimas 72 horas", "Last 72 hours"]], [168, ["Últimos 7 dias", "Last 7 days"]]];
  const hourItems = (): MenuItem[] => HOURS.map(([h, label]) => ({ label: t(...label), checked: newsHours === h, run: () => { newsHours = h; paintLine(); void load(); } }));
  function paintLine() {
    const cur = HOURS.find(([h]) => h === newsHours)?.[1] ?? HOURS[1][1];
    c.setLine(el("span", { class: "fa-lbl" }, t("Filtrar", "Narrow")),
      field(s.q, t("Palavras, \"frase\", -excluir", "Words, \"phrase\", -exclude"), t("Filtrar as notícias", "Narrow the stories"), (q) => c.with({ q: q.toLowerCase() }), "regs-qf"),
      el("span", { class: "fa-lbl" }, t("Janela", "Window")), pickField(t(...cur), hourItems),
      el("span", { class: "fa-gap" }), btn(t("Busca de notícias (NSE)", "News search (NSE)"), () => v.run(s.q ? `NSE ${s.q}` : "NSE")));
  }
  paintLine();
  c.settings = hourItems;
  c.refresh = () => void load();

  function draw() {
    if (!data) return;
    const d = data;
    c.mount();
    const y = v.body.scrollTop;
    opens = [];
    const rows = d.items.slice(0, PAGE_SIZE);
    fill(list, err ? errLine(err, () => void load()) : null,
      secHead(t(...TOP_NEWS), null, el("span", { class: "regs-cnt" }, `${rows.length}`)),
      ...rows.map((p, i) => { const open = () => c.openPress(rows, i); opens.push(open); return pressRow(p, i + 1, open); }),
      rows.length ? null : el("div", { class: "empty" }, s.q ? t("Nenhuma notícia com este filtro.", "No story matches this filter.") : t("Nenhuma notícia de regulação na janela escolhida.", "No regulation story in the chosen window.")));
    v.body.scrollTop = y;
    v.setExport(() => ({ name: "regs-noticias", header: ["n", "titulo", "veiculo", "codigo", "data", "reguladores", "url"],
      rows: rows.map((p, i) => [i + 1, p.title, p.publisher, p.code, pressWhen(p), p.regulators.join(" "), p.url ?? ""]) }));
    c.status(d.as_of, `${rows.length} ${t("notícias", "stories")} · ${d.hours} h`, { err });
  }

  async function load() {
    const mine = ++seq;
    try {
      const [meta, d] = await Promise.all([c.metaP, api<RegsNews>(newsPath(newsHours, s.q), { signal: v.signal, timeoutMs: 60_000 })]);
      if (mine !== seq || v.signal.aborted) return;
      c.meta = meta;
      data = { as_of: null, hours: newsHours, ...(d as Partial<RegsNews>), items: d.items ?? [] };
      err = null;
    } catch (e) {
      if (isAbort(e) || mine !== seq) return;
      err = e;
      if (!data) return showError(v, e);
    }
    draw();
  }

  await load();
  v.every(60_000, () => load());
}

// ------------------------------------------------------------------ CAL: comment deadlines and effective dates by week

async function calPage(c: Scr) {
  const { v, s } = c;
  let data: CalendarAnswer | null = null, err: unknown = null, seq = 0;
  let opens: (() => void)[] = [];
  const host = el("div", { class: "regs-cal" }, skeleton());
  fill(c.root, host);
  numberKeys(v, (n) => (opens[n - 1] ? (opens[n - 1](), true) : false));
  const AHEAD: [number, Pair][] = [[30, ["Próximos 30 dias", "Next 30 days"]], [60, ["Próximos 60 dias", "Next 60 days"]], [120, ["Próximos 120 dias", "Next 120 days"]], [365, ["Próximo ano", "Next year"]]];
  const BACK: [number, Pair][] = [[0, ["Sem passados", "No past dates"]], [14, ["Passados 14 dias", "Past 14 days"]], [30, ["Passados 30 dias", "Past 30 days"]]];
  const aheadItems = (): MenuItem[] => AHEAD.map(([n, label]) => ({ label: t(...label), checked: calAhead === n, run: () => { calAhead = n; paintLine(); void load(); } }));
  const backItems = (): MenuItem[] => BACK.map(([n, label]) => ({ label: t(...label), checked: calBack === n, run: () => { calBack = n; paintLine(); void load(); } }));
  function paintLine() {
    const chips = activeChips(s, c.meta, c.lang()).filter((ch) => ch.key === "region" || ch.key === "area" || ch.key === "regulator");
    c.setLine(el("span", { class: "fa-lbl" }, t("Janela", "Window")), pickField(t(...(AHEAD.find(([n]) => n === calAhead)?.[1] ?? AHEAD[2][1])), aheadItems),
      pickField(t(...(BACK.find(([n]) => n === calBack)?.[1] ?? BACK[1][1])), backItems),
      ...chips.map((ch) => el("span", { class: "regs-fchip" }, ch.label,
        el("button", { type: "button", class: "regs-x", title: t("Remover este filtro", "Remove this filter"), onclick: () => c.go({ ...dropChip(s, ch), page: "cal" }) }, "×"))),
      el("span", { class: "fa-gap" }),
      el("span", { class: "fa-note" }, s.region || s.area.length || s.reg.length ? "" : t("Filtre com REGS <região> CAL, A:<área> ou R:<regulador>", "Filter with REGS <region> CAL, A:<area> or R:<regulator>")));
  }
  paintLine();
  c.settings = () => [...aheadItems().map((x, i) => (i ? x : { ...x, head: t("Janela", "Window") })), ...backItems().map((x, i) => (i ? x : { ...x, sep: true }))];
  c.refresh = () => void load();

  function column(title: string, items: RegItem[], dateOf: (x: RegItem) => string | null, closing: boolean): HTMLElement {
    const today = c.today(), lang = c.lang();
    const weeks = byWeek(items, dateOf, today);
    const flat = weeks.flatMap((w) => w.items);
    return el("section", { class: "regs-calcol" }, secHead(title, null, el("span", { class: "regs-cnt" }, String(flat.length))),
      ...(weeks.length ? weeks.flatMap((w) => [
        el("div", { class: "regs-wk" }, c.L(w.label), el("span", { class: "regs-mut" }, ` · ${w.items.length}`)),
        ...w.items.map((it) => {
          const i = flat.indexOf(it), n = daysLeft(dateOf(it), today);
          const open = () => c.openRegs(flat, i, title);
          if (opens.length < PAGE_SIZE) opens.push(open);
          const no = opens[opens.length - 1] === open ? opens.length : null;
          return el("div", { class: `regs-crow${n !== null && n < 0 ? " past" : ""}`, role: "button", tabindex: "0", "data-row": "", title: `${regTip(c, it)}\n\n${fullDay(dateOf(it), lang)} · ${daysText(n, lang)}`, onclick: open },
            el("span", { class: "regs-n" }, no ? `${no})` : ""),
            el("span", { class: "regs-cday" }, shortDay(dateOf(it), lang)),
            el("span", { class: `regs-days${closing && n !== null && n >= 0 && n <= 7 ? " soon" : ""}` }, daysShort(n, lang)),
            el("span", { class: "regs-src", title: it.publisher }, it.regulator),
            el("span", { class: "regs-hl" }, it.title),
            el("span", { class: "regs-ctype" }, c.lab("type", it.type)));
        })])
        : [note(closing ? t("Nenhum prazo de comentários nesta janela.", "No comment deadline in this window.") : t("Nenhuma data de vigência nesta janela.", "No effective date in this window."))]));
  }

  function draw() {
    if (!data) return;
    const d = data;
    c.mount();
    const y = v.body.scrollTop;
    opens = [];
    fill(host, err ? errLine(err, () => void load()) : null,
      el("div", { class: "regs-calgrid" },
        column(t("Prazos de comentários", "Comment deadlines"), d.deadlines, (x) => x.comment_close, true),
        column(t("Datas de vigência", "Effective dates"), d.effective, (x) => x.effective_on, false)));
    v.body.scrollTop = y;
    const ex = (items: RegItem[], kind: string, dateOf: (x: RegItem) => string | null) => items.map((it) => [kind, dateOf(it) ?? "", it.regulator, it.jurisdiction, it.title, it.ref ?? "", it.url]);
    v.setExport(() => ({ name: "regs-calendario", header: ["evento", "data", "regulador", "jurisdicao", "titulo", "referencia", "url"],
      rows: [...ex(d.deadlines, "prazo_comentarios", (x) => x.comment_close), ...ex(d.effective, "vigencia", (x) => x.effective_on)] }));
    c.status(null, `${d.deadlines.length} ${t("prazos", "deadlines")} · ${d.effective.length} ${t("vigências", "effective dates")} · ${t("hoje", "today")} ${fullDay(d.today, c.lang())}`, { err });
  }

  async function load() {
    const mine = ++seq;
    try {
      const [meta, d] = await Promise.all([c.metaP, api<CalendarAnswer>(calendarPath(s, calBack, calAhead, c.today()), { signal: v.signal, timeoutMs: 60_000 })]);
      if (mine !== seq || v.signal.aborted) return;
      c.meta = meta;
      data = { today: c.today(), ...(d as Partial<CalendarAnswer>), deadlines: d.deadlines ?? [], effective: d.effective ?? [] };
      err = null;
      paintLine();
    } catch (e) {
      if (isAbort(e) || mine !== seq) return;
      err = e;
      if (!data) return showError(v, e);
    }
    draw();
  }

  await load();
  v.every(5 * 60_000, () => load());
}

// ------------------------------------------------------------------ MAP: the tracker (jurisdiction × policy area)

async function mapPage(c: Scr) {
  const { v, s } = c;
  let data: MatrixAnswer | null = null, err: unknown = null, seq = 0;
  let by = load<"jurisdiction" | "region">(MAP_BY_KEY, "jurisdiction");
  const days = s.days ?? 90;
  const type = s.type[0] ?? null;
  const host = el("div", { class: "regs-map" }, skeleton());
  fill(c.root, host);
  const DAYS: [number, Pair][] = [[30, ["30 dias", "30 days"]], [90, ["90 dias", "90 days"]], [365, ["1 ano", "1 year"]]];
  const seg = <T>(opts: [T, string][], cur: T, set: (x: T) => void, label: string) => el("div", { class: "seg", role: "group", "aria-label": label },
    ...opts.map(([x, text]) => el("button", { type: "button", class: x === cur ? "on" : "", "aria-pressed": String(x === cur), onclick: () => set(x) }, text)));
  const typeItems = (): MenuItem[] => [{ label: t("Todos os tipos", "All types"), checked: !type, run: () => c.with({ type: [] }) },
    ...Object.keys(c.meta.types).map((x): MenuItem => ({ label: c.lab("type", x), checked: type === x, run: () => c.with({ type: [x] }) }))];
  function paintLine() {
    c.setLine(el("span", { class: "fa-lbl" }, t("Período", "Period")), seg(DAYS.map(([n, p]) => [n, t(...p)]), days, (n) => c.with({ days: n }), t("Período", "Period")),
      el("span", { class: "fa-lbl" }, t("Linhas", "Rows")),
      seg<"jurisdiction" | "region">([["jurisdiction", t("Jurisdição", "Jurisdiction")], ["region", t("Região", "Region")]], by, (x) => { by = x; save(MAP_BY_KEY, x); paintLine(); void reload(); }, t("Linhas", "Rows")),
      el("span", { class: "fa-lbl" }, t("Tipo", "Type")), pickField(type ? c.lab("type", type) : t("Todos os tipos", "All types"), typeItems),
      el("span", { class: "fa-gap" }), el("span", { class: "fa-note" }, t("Clique numa célula para abrir as publicações", "Click a cell to open its items")));
  }
  paintLine();
  c.refresh = () => void reload();

  const goCell = (m: MatrixAnswer, row: string | null, col: string | null) => {
    const next: Partial<Tails> = { page: "search", days: m.days, type: s.type };
    if (row) { if (m.by === "region") next.region = row as Region; else next.jur = [row]; }
    if (col) next.area = [col];
    c.go(next);
  };

  function draw() {
    if (!data) return;
    const m = data, max = matrixMax(m);
    c.mount();
    if (!m.rows.length || !m.cols.length) {
      fill(host, err ? errLine(err, () => void reload()) : null, el("div", { class: "empty" }, t("Nenhuma publicação classificada neste período.", "No classified item in this period.")));
    } else {
      const cellBtn = (title: string, run: () => void, ...label: Kid[]) => el("button", { type: "button", class: "regs-hbtn", title, onclick: run }, ...label);
      const tbl = el("table", { class: "grid regs-heat" },
        el("thead", {}, el("tr", {}, el("th", { class: "regs-hc" }, m.by === "region" ? t("Região", "Region") : t("Jurisdição", "Jurisdiction")),
          ...m.cols.map((col) => el("th", { class: "regs-hcol" }, cellBtn(`${c.L(col.label, col.id)} · ${col.total}`, () => goCell(m, null, col.id), c.L(col.label, col.id)))),
          el("th", { class: "n" }, t("Total", "Total")))),
        el("tbody", {}, ...m.rows.map((row) => el("tr", {},
          el("th", { class: "regs-hrow" }, cellBtn(`${c.L(row.label, row.id)} · ${row.total}`, () => goCell(m, row.id, null), c.L(row.label, row.id), " ", el("span", { class: "regs-mut" }, row.id))),
          ...m.cols.map((col) => {
            const n = cellOf(m, row.id, col.id), lv = heatLevel(n, max);
            return el("td", { class: `n regs-h regs-h${lv}`, title: `${c.L(row.label, row.id)} × ${c.L(col.label, col.id)}: ${n}`,
              role: n ? "button" : undefined, tabindex: n ? "0" : undefined, "data-row": n ? "" : undefined, onclick: n ? () => goCell(m, row.id, col.id) : undefined }, n ? String(n) : "·");
          }),
          el("td", { class: "n regs-htot" }, num(row.total, 0))))),
        el("tfoot", {}, el("tr", {}, el("th", {}, t("Total", "Total")), ...m.cols.map((col) => el("td", { class: "n regs-htot" }, num(col.total, 0))), el("td", { class: "n regs-htot" }, num(m.total, 0)))));
      fill(host, err ? errLine(err, () => void reload()) : null, el("div", { class: "regs-heatwrap" }, tbl),
        el("div", { class: "regs-legend" }, t("Menos", "Fewer"), ...[1, 2, 3, 4, 5].map((l) => el("span", { class: `regs-h regs-h${l} regs-sw`, "aria-hidden": "true" })), t("Mais", "More"),
          el("span", { class: "regs-mut" }, ` · ${t("escala de raiz quadrada sobre a maior célula", "square-root scale over the largest cell")} (${max})`)));
    }
    v.setExport(() => ({ name: "regs-mapa", header: [m.by, ...m.cols.map((x) => x.id), "total"],
      rows: m.rows.map((r) => [r.id, ...m.cols.map((x) => cellOf(m, r.id, x.id)), r.total]) }));
    c.status(null, `${num(m.total, 0)} ${t("publicações", "items")} · ${m.days} ${t("dias", "days")}${type ? ` · ${c.lab("type", type)}` : ""}`, { err });
  }

  async function reload() {
    const mine = ++seq;
    try {
      const [meta, d] = await Promise.all([c.metaP, api<MatrixAnswer>(matrixPath(days, by, type), { signal: v.signal, timeoutMs: 60_000 })]);
      if (mine !== seq || v.signal.aborted) return;
      c.meta = meta;
      data = { days, by, total: 0, ...(d as Partial<MatrixAnswer>), rows: d.rows ?? [], cols: d.cols ?? [], cells: d.cells ?? {} };
      err = null;
      paintLine();
    } catch (e) {
      if (isAbort(e) || mine !== seq) return;
      err = e;
      if (!data) return showError(v, e);
    }
    draw();
  }

  await reload();
  v.every(5 * 60_000, () => reload());
}

// ------------------------------------------------------------------ MY: subscriptions and annotated items

async function myPage(c: Scr) {
  const { v } = c;
  let subs: Sub[] | null = null, err: unknown = null, seq = 0, confirmDel: string | null = null;
  let opens: (() => void)[] = [];  // the numbered rows of the cards, in order ("<n> <GO>")
  const subsHost = el("section", { class: "regs-mysec" }), notesHost = el("section", { class: "regs-mysec" });
  numberKeys(v, (n) => (opens[n - 1] ? (opens[n - 1](), true) : false));
  fill(c.root, el("div", { class: "regs-my" }, subsHost, notesHost));
  fill(subsHost, skeleton());
  const newSub = () => subscribeDialog(v, { name: "", query: {} }, c.meta, (x) => { subs = x; draw(); });
  const seenAll = async () => {
    try {
      subs = (await post<{ subs: Sub[] }>("/api/regs/subs", { action: "seen_all", today: c.today() }, {}, { signal: v.signal })).subs;
      draw();
    } catch (e) {
      if (!isAbort(e)) toast(errText(e));
    }
  };
  c.setLine(btn(`+ ${t("Nova assinatura", "New subscription")}`, newSub), btn(t("Marcar todas como vistas", "Mark all as seen"), () => void seenAll()),
    el("span", { class: "fa-gap" }), el("span", { class: "fa-note" }, t("Uma assinatura é uma busca salva: as publicações novas são contadas desde a última visita", "A subscription is a saved search: new items are counted since your last visit")));
  c.refresh = () => void reload();
  c.onReaderClose = () => void reload();

  const act = async (body: Record<string, unknown>) => {
    try {
      subs = (await post<{ subs: Sub[] }>("/api/regs/subs", { ...body, today: c.today() }, {}, { signal: v.signal })).subs;
      confirmDel = null;
      draw();
    } catch (e) {
      if (!isAbort(e)) toast(errText(e));
    }
  };

  function card(x: Sub): HTMLElement {
    const open = () => c.go({ page: "search", sub: x.id });
    const del = () => {
      if (confirmDel !== x.id) {
        confirmDel = x.id;
        draw();
        const tm = setTimeout(() => { if (!v.signal.aborted && confirmDel === x.id) { confirmDel = null; draw(); } }, 5000);
        v.signal.addEventListener("abort", () => clearTimeout(tm), { once: true });
        return;
      }
      void act({ action: "delete", id: x.id });
    };
    return el("div", { class: `regs-sub${x.new ? " has-new" : ""}` },
      el("div", { class: "regs-subhd" },
        el("button", { type: "button", class: "regs-subname", title: t("Abrir as publicações", "Open the items"), onclick: open }, x.name),
        x.new ? el("span", { class: "regs-badge" }, `${x.new} ${t(x.new === 1 ? "nova" : "novas", "new")}`) : null,
        el("span", { class: "regs-mut" }, `${num(x.total, 0)} ${t("no total", "in total")}`),
        el("span", { class: "regs-sp" }),
        btn(t("Abrir", "Open"), open),
        btn(t("Marcar como vista", "Mark as seen"), () => void act({ action: "seen", id: x.id }), { disabled: !x.new }),
        btn(t("Editar", "Edit"), () => subscribeDialog(v, { name: x.name, query: x.query, id: x.id }, c.meta, (list) => { subs = list; draw(); })),
        btn(confirmDel === x.id ? t("Confirmar exclusão", "Confirm delete") : t("Excluir", "Delete"), del, { cls: confirmDel === x.id ? "danger" : "" })),
      el("div", { class: "regs-subq" }, subParts(x.query, c.meta, c.lang()).join(" · ") || t("Todas as publicações", "All publications")),
      ...x.latest.map((it, i) => {
        const open = () => c.openRegs(x.latest, i, x.name);
        opens.push(open);
        return regRow(c, it, opens.length, open);
      }));
  }

  function drawNotes() {
    const names = new Set([...Object.values(c.meta.regulators).flatMap((r) => [r.name, ...(r.aliases ?? [])]), ...Object.keys(c.meta.regulators)]);
    const noted = notedStories().filter((x) => names.has(x.publisher));
    fill(notesHost, secHead(t("Itens anotados", "Annotated items"), null, el("span", { class: "regs-cnt" }, String(noted.length))),
      ...(noted.length ? noted.slice(0, 60).map((x) => el("div", { class: "regs-row noted", role: "button", tabindex: "0", "data-row": "", title: `${x.title}\n\n${x.publisher}`, onclick: () => void openNoted(x) },
        el("span", { class: "regs-n" }, "✎"), el("span", { class: "regs-hl" }, x.title),
        el("span", { class: "regs-mut" }, `${x.n} ${t(x.n === 1 ? "nota" : "notas", x.n === 1 ? "note" : "notes")}`),
        el("span", { class: "regs-src" }, x.publisher.length > 10 ? x.publisher.slice(0, 10) : x.publisher),
        el("span", { class: "regs-tm", title: x.at ? dateTime(x.at) : "" }, x.at ? clock(x.at, settings.tz) : "")))
        : [note(t("Nenhuma nota em publicações regulatórias: use Comentar ou Destacar no leitor (as notas de documentos abertos no DOCV ficam no DOCV).",
          "No note on regulatory items: use Comment or Highlight in the reader (notes on documents opened in DOCV stay in DOCV)."))]));
  }

  async function openNoted(x: { title: string; url: string }) {
    try {
      const q = `"${x.title.replace(/"/g, " ").replace(/\s+/g, " ").trim().slice(0, 120).toLowerCase()}"`;
      const d = await api<RegsList>(itemsPath({ ...emptyTails(), page: "search", q }, { limit: 5, today: c.today() }), { signal: v.signal });
      const hit = d.items.find((it) => it.url === x.url) ?? d.items[0];
      if (hit) c.openRegs([hit], 0, t("Itens anotados", "Annotated items"));
      else openUrl(x.url);
    } catch (e) {
      if (!isAbort(e)) toast(errText(e));
    }
  }

  function draw() {
    c.mount();
    if (subs) {
      const list = subs;
      opens = [];
      fill(subsHost, err ? errLine(err, () => void reload()) : null,
        secHead(t("Minhas assinaturas", "My subscriptions"), null, el("span", { class: "regs-cnt" }, String(list.length))),
        ...(list.length ? list.map(card) : [el("div", { class: "empty" }, t("Nenhuma assinatura ainda. Salve uma busca do arquivo (☆ Salvar como assinatura) ou crie uma aqui.",
          "No subscription yet. Save an archive search (☆ Save as subscription) or create one here."), el("div", { class: "ex" }, btn(`+ ${t("Nova assinatura", "New subscription")}`, newSub)))]));
      const totalNew = list.reduce((a, x) => a + x.new, 0);
      v.setExport(() => ({ name: "regs-assinaturas", header: ["nome", "consulta", "novas", "total", "criada", "vista"],
        rows: list.map((x) => [x.name, subParts(x.query, c.meta, "pt").join(" · "), x.new, x.total, x.created_at, x.seen_at ?? ""]) }));
      c.status(null, `${list.length} ${t("assinaturas", "subscriptions")} · ${totalNew} ${t("publicações novas", "new items")}`, { err });
    }
    drawNotes();
  }

  async function reload() {
    const mine = ++seq;
    try {
      const [meta, d] = await Promise.all([c.metaP, api<{ subs: Sub[] }>(`/api/regs/subs?today=${c.today()}`, { signal: v.signal })]);
      if (mine !== seq || v.signal.aborted) return;
      c.meta = meta;
      subs = d.subs ?? [];
      err = null;
    } catch (e) {
      if (isAbort(e) || mine !== seq) return;
      err = e;
      if (!subs) return showError(v, e);
    }
    draw();
  }

  await reload();
  v.every(60_000, () => reload());
}

// ------------------------------------------------------------------ SRC: the feeds

async function srcPage(c: Scr) {
  const { v } = c;
  let data: FeedsAnswer | null = null, err: unknown = null, seq = 0;
  const host = el("div", { class: "regs-src-page" }, skeleton());
  fill(c.root, host);
  const noteEl = el("span", { class: "fa-note" });
  function paintLine() {
    const chip = (label: string, on: boolean, run: () => void, title?: string) => el("button", { type: "button", class: `chip${on ? " on" : ""}`, "aria-pressed": String(on), title, onclick: run }, label);
    c.setLine(btn(`↻ ${t("Ler todas agora", "Poll all now")}`, () => void pollNow(), { title: t("Lê as fontes vencidas agora (as principais primeiro)", "Reads the due feeds now (core ones first)") }),
      el("span", { class: "fa-lbl" }, t("Região", "Region")),
      chip(t("Todas", "All"), !srcRegion, () => { srcRegion = ""; paintLine(); draw(); }),
      ...HOME_REGIONS.map((r) => chip(t(...REGION_SHORT[r]), srcRegion === r, () => { srcRegion = r; paintLine(); draw(); })),
      chip(t("Só com erro", "Errors only"), srcErrors, () => { srcErrors = !srcErrors; paintLine(); draw(); }, t("Fontes cuja última leitura falhou", "Feeds whose last read failed")),
      el("span", { class: "fa-gap" }), noteEl);
  }
  paintLine();
  c.refresh = () => void reload();

  async function pollNow(id?: string) {
    try {
      const r = await post<{ started: boolean }>("/api/regs/poll", id ? { feed: id } : {}, {}, { signal: v.signal });
      toast(r.started ? t("Leitura iniciada", "Poll started") : t("Uma leitura já está em andamento", "A poll is already running"));
      setTimeout(() => { if (!v.signal.aborted) void reload(); }, 4000);
    } catch (e) {
      if (!isAbort(e)) toast(errText(e));
    }
  }
  async function setEnabled(f: FeedRow, on: boolean, sw: HTMLInputElement) {
    sw.disabled = true;
    try {
      data = await post<FeedsAnswer>(`/api/regs/feeds/${feedPath(f.id)}`, { enabled: on }, {}, { signal: v.signal });
      toast(on ? t(`${f.name}: ligada`, `${f.name}: on`) : t(`${f.name}: desligada`, `${f.name}: off`));
      draw();
    } catch (e) {
      if (isAbort(e)) return;
      sw.checked = !on;
      sw.disabled = false;
      toast(errText(e));
    }
  }

  const stCls: Record<string, string> = { ok: "ok", error: "bad", off: "off", pending: "off" };
  const cols: Col<FeedRow>[] = [
    { key: "enabled", label: t("Lig.", "On"), width: "46px", raw: (f) => (f.enabled ? 1 : 0), fmt: (_x, f) => {
      const sw = el("input", { type: "checkbox", class: "switch", checked: f.enabled, title: f.enabled ? t("Desligar esta fonte", "Turn this feed off") : t("Ligar esta fonte", "Turn this feed on"),
        "aria-label": `${f.name}: ${f.enabled ? t("ligada", "on") : t("desligada", "off")}`, onclick: (e: Event) => e.stopPropagation() }) as HTMLInputElement;
      sw.addEventListener("change", () => void setEnabled(f, sw.checked, sw));
      return sw;
    } },
    { key: "regulator", label: t("Regulador", "Regulator"), width: "78px", fmt: (_x, f) => el("span", { class: "regs-src", title: f.publisher }, f.regulator) },
    { key: "name", label: t("Fonte", "Feed"), title: (f) => [f.publisher, f.url, f.parser].filter(Boolean).join("\n"),
      fmt: (_x, f) => el("span", {}, f.name, f.mirror ? el("span", { class: "regs-chip type", title: t("Copiada do BI (não é lida duas vezes)", "Copied from BI (not polled twice)") }, "BI") : null,
        f.core ? el("span", { class: "regs-mut", title: t("Fonte principal: lida primeiro", "Core feed: read first") }, " ★") : null) },
    { key: "region", label: t("Região", "Region"), width: "86px", fmt: (_x, f) => `${c.L(REGION_SHORT[f.region], f.region)} · ${f.jurisdiction}` },
    { key: "status", label: t("Situação", "Status"), width: "84px", raw: (f) => feedState(f), title: (f) => f.last_error ?? "",
      fmt: (_x, f) => { const st = feedState(f); return el("span", { class: `regs-fst ${stCls[st]}` }, t(...FEED_STATES[st])); } },
    { key: "last_ok", label: t("Última leitura", "Last OK"), width: "112px", fmt: (x) => (x ? dateTime(String(x)) : "") },
    { key: "items", label: t("Itens", "Items"), num: true, width: "64px", fmt: (x) => num(Number(x ?? 0), 0) },
    { key: "poll", label: t("A cada", "Every"), width: "64px", fmt: (x) => pollText(Number(x)) },
    { key: "text", label: t("Texto", "Text"), width: "110px", fmt: (x) => t(...(TEXT_LABELS[x as TextPolicy] ?? TEXT_LABELS.none)) },
    { key: "licence", label: t("Licença", "Licence"), title: (f) => bilingual(f.licence), fmt: (x) => bilingual(String(x ?? "")) },
    { key: "id", label: "", width: "86px", fmt: (_x, f) => (f.mirror ? "" : el("button", { type: "button", class: "btn sm", disabled: !f.enabled, title: t("Ler esta fonte agora", "Read this feed now"),
      onclick: (e: Event) => { e.stopPropagation(); void pollNow(f.id); } }, t("Ler agora", "Poll now"))) },
  ];

  function draw() {
    if (!data) return;
    const d = data;
    c.mount();
    const y = v.body.scrollTop;
    const rows = d.feeds.filter((f) => (!srcRegion || f.region === srcRegion) && (!srcErrors || feedState(f) === "error"));
    const okN = d.feeds.filter((f) => feedState(f) === "ok").length, bad = d.feeds.filter((f) => feedState(f) === "error").length, on = d.feeds.filter((f) => f.enabled).length;
    noteEl.textContent = `${d.feeds.length} ${t("fontes", "feeds")} · ${on} ${t("ligadas", "on")} · ${okN} ${t("em dia", "OK")} · ${bad} ${t("com erro", "failing")}${d.polling ? ` · ${t("lendo…", "polling…")}` : ""}`;
    fill(host, err ? errLine(err, () => void reload()) : null,
      rows.length ? table(rows, cols, { fit: true, rowClass: (f) => (f.enabled ? "" : "regs-off") })
        : el("div", { class: "empty" }, t("Nenhuma fonte com este filtro.", "No feed matches this filter.")),
      el("div", { class: "regs-foot" }, t("As fontes são feeds oficiais de reguladores, bancos centrais, governos e organismos internacionais; o texto oficial só aparece no app quando a licença permite (coluna Texto).",
        "The feeds are official feeds of regulators, central banks, governments and international bodies; the official text shows in the app only when the licence allows (Text column).")));
    v.body.scrollTop = y;
    v.setExport(() => ({ name: "regs-fontes", header: ["id", "regulador", "fonte", "regiao", "jurisdicao", "situacao", "ultima_leitura", "itens", "minutos", "texto", "licenca", "url", "erro"],
      rows: rows.map((f) => [f.id, f.regulator, f.name, f.region, f.jurisdiction, feedState(f), f.last_ok ?? "", f.items, f.poll, f.text, f.licence, f.url, f.last_error ?? ""]) }));
    c.status(d.as_of, `${okN}/${d.feeds.length} ${t("fontes em dia", "feeds OK")} · ${bad} ${t("com erro", "failing")}`, { collecting: d.polling, err });
  }

  async function reload() {
    const mine = ++seq;
    try {
      const [meta, d] = await Promise.all([c.metaP, api<FeedsAnswer>("/api/regs/feeds", { signal: v.signal, timeoutMs: 60_000 })]);
      if (mine !== seq || v.signal.aborted) return;
      c.meta = meta;
      data = { polling: false, as_of: null, ...(d as Partial<FeedsAnswer>), feeds: d.feeds ?? [] };
      err = null;
    } catch (e) {
      if (isAbort(e) || mine !== seq) return;
      err = e;
      if (!data) return showError(v, e);
    }
    draw();
  }

  await reload();
  v.every(() => (data?.polling ? 5_000 : 60_000), () => reload());
}
