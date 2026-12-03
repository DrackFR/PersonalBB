// ECFC — Economic Forecasts (reference: the terminal's ECFC screen). The crimson bar "96) Chart | 97) Set as Default View |
// Disclaimer" with the title at the right; the field lines (Country/Region/World and Contributor picks, Yearly /
// Quarterly; the flag, the typeable country field, Browse, Private / Official / All); the line "Actual / Forecasts" with
// the probability of recession at the right; the grid of indicators by year or quarter in sections (amber actuals,
// white forecasts, a divider at the first forecast column, ⊞/⊟ rows with components); and "50) News Headlines" with
// numbered headlines at the bottom.
//
// Data: GET /api/econ/ecfc (worker ecfc.py: IMF WEO, OECD Economic Outlook, European Commission AMECO, ECB staff
// projections and SPF, Fed SEP, Philadelphia Fed SPF and Livingston, BCB Focus; actuals from national data and the
// official datasets; the composite is the median of the contributors that share the row's definition), /countries
// (the pickers) and /history (96) Chart). Headlines: GET /api/krns/news (English search of the country's economy) and,
// for Brazil, the Brazilian feed (/api/news). Missing values read "—" with the reason in the tooltip; models and market
// prices are labelled as such.
import "./ecfc.css";
import type { IChartApi, ISeriesApi, Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { flag } from "../design/marks";
import { cssVar, onThemeChange } from "../design/theme";
import { bilingual, num, srcText, t } from "../format";
import { closeMenu, type MenuItem } from "../menus";
import { actBtn, head, numberKeys, pickField, redBar } from "../screen";
import { load, save, settings } from "../state";
import type { View } from "../types";
import { el, fill, showError, sourceBadge, toast } from "../ui";
import { docDialog } from "./docdialog";
import { seg } from "./macrokit";
import { newsPrefs } from "./newsai";
import { openStory } from "./storyreader";
import * as C from "./ecfc-core";

const HOME = "BRA";                     // the user's market: the first country without a saved default
const DEFAULT_KEY = "pbb.ecfc.default"; // 97) Set as Default View
const OPEN_KEY = "pbb.ecfc.open";       // expanded rows (⊞ / ⊟)
const NEWS_KEY = "pbb.ecfc.news";       // the headlines box open or folded
const SVG = "http://www.w3.org/2000/svg";

const lang = (): C.Lang => (settings.lang === "en" ? "en" : "pt");
const L = (p: C.Pair | null | undefined) => C.L(p, lang());
const fmt: C.Fmt = (v, d) => num(v, d);

/** Per panel, for the session: the selected row and the grid's scroll (a re-render with fresh data keeps them). */
const kept = new Map<number, { sel: string | null; scroll: number }>();

/** The country list: one request per session (its first build can take ~30 s on a fresh install). */
let countriesP: Promise<{ countries: C.Country[]; contributors: Record<string, { name: string; kind: string; url: string }> }> | null = null;
function countryList() {
  if (!countriesP) {
    countriesP = api<any>("/api/econ/ecfc/countries", { timeoutMs: 120_000 });
    countriesP.catch(() => { countriesP = null; });
  }
  return countriesP;
}

const openRows = () => new Set(load<string[]>(OPEN_KEY, C.DEFAULT_OPEN));

/** A globe for the world (no flag). */
function globe(): HTMLElement {
  const s = document.createElementNS(SVG, "svg");
  s.setAttribute("viewBox", "0 0 20 20");
  s.setAttribute("width", "15");
  s.setAttribute("height", "15");
  s.setAttribute("aria-hidden", "true");
  s.innerHTML = '<circle cx="10" cy="10" r="8.2"/><ellipse cx="10" cy="10" rx="3.6" ry="8.2"/><path d="M2 10h16M3.4 5.6h13.2M3.4 14.4h13.2"/>';
  return el("span", { class: "ecfc-globe" }, s);
}
const markOf = (iso3: string, iso2: string | null | undefined, title?: string) => (iso3 === "WLD" ? globe() : flag(iso2 || iso3, title));

// ------------------------------------------------------------------ small popups (cell values, recession, Browse, suggestions)

let popNow: { node: HTMLElement; close: () => void } | null = null;
function closePop() { popNow?.close(); }

/** A floating box under (or beside) `anchor`; closed by a click outside, Esc, or opening another. */
function popUnder(anchor: HTMLElement, node: HTMLElement, o: { right?: boolean; onClose?: () => void } = {}) {
  closePop();
  closeMenu();
  document.body.append(node);
  const r = anchor.getBoundingClientRect(), b = node.getBoundingClientRect();
  let left = o.right ? r.right - b.width : r.left;
  let top = r.bottom + 2;
  if (left + b.width > innerWidth - 4) left = innerWidth - b.width - 4;
  if (top + b.height > innerHeight - 4) top = Math.max(4, r.top - b.height - 2);
  node.style.left = `${Math.max(4, left)}px`;
  node.style.top = `${top}px`;
  const onDown = (e: Event) => { if (!node.contains(e.target as Node) && !anchor.contains(e.target as Node)) close(); };
  const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); } };
  const close = () => {
    document.removeEventListener("mousedown", onDown, true);
    document.removeEventListener("keydown", onKey, true);
    node.remove();
    if (popNow?.node === node) popNow = null;
    o.onClose?.();
  };
  setTimeout(() => document.addEventListener("mousedown", onDown, true), 0);
  document.addEventListener("keydown", onKey, true);
  popNow = { node, close };
  return close;
}

/** A radio group of amber options (kit radios: cobalt when on). */
function radios(name: string, items: { label: string; on: boolean; run: () => void; title?: string; disabled?: boolean }[]) {
  return el("span", { class: "ecfc-radios", role: "radiogroup" }, ...items.map((i) =>
    el("label", { class: `bb-opt ecfc-opt${i.disabled ? " dis" : ""}`, title: i.title },
      el("input", { type: "radio", name, checked: i.on, disabled: i.disabled, onchange: () => { if (!i.on) i.run(); } }), i.label)));
}

// ------------------------------------------------------------------ the screen

register({
  name: "ECFC",
  title: ["Projeções econômicas", "Economic Forecasts"],
  aliases: ["ECOF"],
  tails: ["Q", "A", "OFFICIAL", "PRIVATE", "ALL", "COMPOSITE", "IMF", "OECD", "ECB", "FED", "SPF", "LIV", "ECBSPF", "FOCUS", "TOP5"],
  examples: ["ECFC BRA", "ECFC JPN", "ECFC USA Q", "ECFC EMU OFFICIAL"],
  usage: "ECFC [<país ISO3|ISO2|nome>|EMU|WLD] [Q] [OFFICIAL|PRIVATE|ALL] [IMF|OECD|EC|ECB|FED|SPF|LIV|ECBSPF|FOCUS|TOP5]",
  help: [
    "Projeções econômicas por país, região (zona do euro) ou mundo: PIB e componentes, produção industrial, construção, inflação e núcleo, desemprego, conta corrente, resultado e dívida do governo, juro básico, juros de 3 meses e 10 anos e câmbio, por ano ou por trimestre. Os anos (ou trimestres) encerrados mostram o realizado em âmbar (dado nacional ou o histórico dos conjuntos oficiais); os seguintes, em branco, o composto — a mediana dos contribuintes com a mesma definição da linha — ou um contribuinte só: FMI (WEO), OCDE (Economic Outlook), Comissão Europeia (AMECO), BCE (projeções dos especialistas e SPF), Fed (SEP), SPF e Livingston (Fed da Filadélfia) e Focus/Top 5 (BCB). Privado / Oficial restringe o composto a esse tipo de contribuinte. Passe o mouse numa célula para ver cada valor, n e a faixa; clique para a lista completa (e os valores fora do composto, com o motivo). 96) Gráfico mostra o histórico da linha selecionada com as previsões de cada contribuinte e como elas mudaram; 97) guarda país, contribuinte, frequência e tipo como visão padrão. À direita, a probabilidade de recessão (modelo da curva de juros do NY Fed para os EUA, bandas do SPF do BCE para a zona do euro, mercados de previsão ou o mesmo modelo para os demais, sempre rotulados). Embaixo, as manchetes sobre a economia do país (50 dobra a caixa; 51, 52… abrem a matéria).",
    "Economic forecasts by country, region (euro area) or the world: GDP and components, industrial production, housing starts, inflation and core, unemployment, current account, government balance and debt, policy rate, 3-month and 10-year rates and the exchange rate, by year or by quarter. Periods that are over show the actual value in amber (national data or the official datasets' history); the next ones, in white, the composite — the median of the contributors that share the row's definition — or one contributor alone: IMF (WEO), OECD (Economic Outlook), European Commission (AMECO), ECB (staff projections and SPF), Fed (SEP), Philadelphia Fed SPF and Livingston, and BCB Focus / Top 5. Private / Official restricts the composite to that kind of contributor. Hover a cell for each value, n and the range; click it for the full list (and the values left out of the composite, with the reason). 96) Chart plots the selected row's history with each contributor's forecasts and how they moved; 97) saves country, contributor, frequency and kind as the default view. At the right, the probability of recession (the NY Fed yield-curve model for the US, ECB SPF bins for the euro area, prediction markets or the same model elsewhere, always labelled). At the bottom, headlines on the country's economy (50 folds the box; 51, 52… open the story).",
  ],
  async render(v: View) {
    const dflt = load<Partial<C.EcfcState>>(DEFAULT_KEY, {});
    const st = C.parseTails(v.ctx.tails, dflt);
    const country = st.country ?? dflt.country ?? HOME;
    const state: C.EcfcState = { ...st, country };
    const go = (patch: Partial<C.EcfcState>) => { closePop(); v.retail(C.toTails({ ...state, ...patch }, dflt)); };
    const keep = kept.get(v.panelId) ?? { sel: null, scroll: 0 };
    kept.set(v.panelId, keep);
    const open = openRows();
    let grid: C.Grid | null = null;
    let countries: C.Country[] = [];
    let meta: Record<string, { name: string; kind: string; url: string }> = {};
    v.onDispose(() => closePop());
    // 96) needs the grid: until it is in, the button says so (the chart's state is declared further down)
    const acts = { chart: () => toast(t("Aguarde a grade carregar", "Wait for the grid to load")) };

    // ---------------------------------------------------------------- header: crimson bar and the two field lines
    const contribName = (id: string) => (id === "composite" ? t("Composto dos contribuintes", "Contributor Composite")
      : grid?.contributors.find((c) => c.id === id)?.name ?? meta[id]?.name ?? C.shortName(id, lang()));
    const scopePick = pickField(t("País/Região/Mundo", "Country/Region/World"), () => scopeItems(), "ecfc-scope");
    const contribPick = pickField(contribName(state.contributor), () => contribItems(), "ecfc-contrib");
    const flagBox = el("span", { class: "ecfc-flag" }, markOf(String(country).toUpperCase(), String(country).length === 2 ? country : null));
    const cin = el("input", { class: "bb-amber-input ecfc-cin", value: String(country), spellcheck: "false", autocomplete: "off",
                              "aria-label": t("País, região ou mundo", "Country, region or world"), "aria-autocomplete": "list", "aria-expanded": "false" }) as HTMLInputElement;
    const browseBtn: HTMLElement = el("button", { type: "button", class: "ecfc-browse", "aria-haspopup": "tree", onclick: () => openBrowse() }, t("Procurar", "Browse"));
    const freqR = radios(`ecfc-f${v.panelId}`, [
      { label: t("Anual", "Yearly"), on: state.freq === "A", run: () => go({ freq: "A" }) },
      { label: t("Trimestral", "Quarterly"), on: state.freq === "Q", run: () => go({ freq: "Q" }) },
    ]);
    const kindR = radios(`ecfc-k${v.panelId}`, [
      { label: t("Privado", "Private"), on: state.kind === "private", run: () => go({ kind: "private" }) },
      { label: t("Oficial", "Official"), on: state.kind === "official", run: () => go({ kind: "official" }) },
      { label: t("Todos", "All"), on: state.kind === "all", run: () => go({ kind: "all" }) },
    ]);
    const fields = el("div", { class: "ecfc-fields" },
      scopePick, el("span", { class: "ecfc-lbl" }, t("Contribuinte", "Contributor")), contribPick, freqR,
      el("span", { class: "ecfc-cbox" }, flagBox, cin, browseBtn), el("span", { class: "ecfc-kinds" }, kindR));
    v.tool.replaceChildren(head(redBar({
      acts: [actBtn(96, t("Gráfico", "Chart"), () => acts.chart()), actBtn(97, t("Definir como visão padrão", "Set as Default View"), () => saveDefault()),
             actBtn(null, t("Aviso legal", "Disclaimer"), () => disclaimer())],
      right: [t("Projeções Econômicas", "Economic Forecasts")],
    }), fields));

    // ---------------------------------------------------------------- body: caption, grid, notes, headlines
    const cap = el("div", { class: "ecfc-cap" });
    const gw = el("div", { class: "ecfc-gw", tabindex: "0", role: "region", "aria-label": t("Projeções", "Forecasts") });
    const foot = el("div", { class: "ecfc-foot" });
    const newsBox = el("section", { class: "ecfc-news" });
    const root = el("div", { class: "ecfc" }, cap, gw, foot, newsBox);
    v.body.replaceChildren(root);
    fill(gw, el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "80%" } }), el("div", { style: { width: "60%" } })));
    const slow = setTimeout(() => gw.querySelector(".skeleton")?.append(el("div", { class: "slow" },
      t("Ainda carregando… (fontes: FMI, OCDE, Comissão Europeia, BCE, Fed, BCB; a primeira carga pode levar ~30 s)",
        "Still loading… (sources: IMF, OECD, European Commission, ECB, Fed, BCB; the first load can take ~30 s)"))), 3000);
    v.onDispose(() => clearTimeout(slow));
    gw.addEventListener("scroll", () => { keep.scroll = gw.scrollTop; closePop(); }, { passive: true });

    // countries (pickers, flag, the Private hint) — never blocks the grid
    countryList().then((d) => {
      if (v.signal.aborted) return;
      countries = d.countries ?? [];
      meta = d.contributors ?? {};
      paintCountry();
    }).catch(() => { /* the pickers fall back to typing a code or name */ });

    const here = () => {
      const iso3 = grid?.country.iso3 ?? String(country).toUpperCase();
      return countries.find((c) => c.iso3 === iso3) ?? C.resolveCountry(countries, String(country));
    };
    function paintCountry() {
      const c = here();
      const iso3 = grid?.country.iso3 ?? c?.iso3 ?? String(country).toUpperCase();
      const name = grid ? L(grid.country.name) : c ? L(c.name) : String(country);
      flagBox.replaceChildren(markOf(iso3, grid?.country.iso2 ?? c?.iso2 ?? null, name));
      if (document.activeElement !== cin) cin.value = name;
      v.subtitle(name);
      contribPick.querySelector(".fa-fld")!.textContent = contribName(state.contributor);
      // the Private / Official switches say what each covers here
      const opts = kindR.querySelectorAll<HTMLElement>("label");
      if (c && opts.length >= 2) {
        opts[0].title = c.private ? t(`${c.private} contribuinte(s) privado(s) para ${name}`, `${c.private} private contributor(s) for ${name}`)
          : t(`Nenhum contribuinte privado gratuito para ${name}; há para ${L(C.PRIVATE_COVERAGE)}`, `No free private contributor for ${name}; there are for ${L(C.PRIVATE_COVERAGE)}`);
        opts[1].title = t(`${c.official} contribuinte(s) oficial(is) para ${name}`, `${c.official} official contributor(s) for ${name}`);
      }
    }

    // ---------------------------------------------------------------- country field: type, suggestions, Enter
    let sugAt = -1, sugList: C.Country[] = [];
    const sug = el("div", { class: "menu plain ecfc-sug", role: "listbox" });
    const hideSug = () => { if (sug.isConnected) sug.remove(); cin.setAttribute("aria-expanded", "false"); sugAt = -1; };
    v.onDispose(hideSug);
    const showSug = () => {
      sugList = C.searchCountries(countries, cin.value, 14);
      if (!sugList.length || !cin.value.trim()) return hideSug();
      sugAt = Math.min(Math.max(sugAt, 0), sugList.length - 1);
      fill(sug, ...sugList.map((c, i) => el("div", { role: "option", class: `ecfc-so${i === sugAt ? " sel" : ""}`, "aria-selected": String(i === sugAt),
        onmousedown: (e: Event) => { e.preventDefault(); pick(c); } },
        markOf(c.iso3, c.iso2), el("span", { class: "ecfc-sn" }, L(c.name)), el("span", { class: "ecfc-sc" }, c.iso3),
        el("span", { class: "ecfc-sk" }, `${c.contributors.length}`))));
      if (!sug.isConnected) document.body.append(sug);
      const r = cin.getBoundingClientRect();
      sug.style.left = `${r.left}px`;
      sug.style.top = `${r.bottom + 2}px`;
      sug.style.minWidth = `${Math.max(r.width + 40, 260)}px`;
      cin.setAttribute("aria-expanded", "true");
    };
    const pick = (c: C.Country) => { hideSug(); go({ country: c.iso3, contributor: c.contributors.includes(state.contributor) ? state.contributor : "composite" }); };
    const commit = () => {
      const text = cin.value.trim();
      if (!text) { paintCountry(); return; }
      const hit = sugAt >= 0 && sugList[sugAt] ? sugList[sugAt] : C.resolveCountry(countries, text);
      if (hit) return pick(hit);
      if (!countries.length) { hideSug(); return go({ country: text.toUpperCase(), contributor: "composite" }); } // the worker resolves names too
      cin.classList.add("bad");
      toast(t(`País não encontrado: ${text}`, `Country not found: ${text}`));
    };
    cin.addEventListener("focus", () => cin.select());
    cin.addEventListener("input", () => { cin.classList.remove("bad"); sugAt = 0; showSug(); });
    cin.addEventListener("blur", () => setTimeout(() => { hideSug(); if (document.activeElement !== cin) paintCountry(); }, 120));
    cin.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        if (!sug.isConnected) { sugAt = 0; showSug(); return; }
        sugAt = (sugAt + (e.key === "ArrowDown" ? 1 : -1) + sugList.length) % Math.max(1, sugList.length);
        showSug();
      } else if (e.key === "Enter") { e.preventDefault(); commit(); }
      else if (e.key === "Escape") { e.preventDefault(); hideSug(); paintCountry(); cin.blur(); }
    });

    // ---------------------------------------------------------------- the picks' menus
    function scopeItems(): MenuItem[] {
      const cur = grid?.country.iso3 ?? String(country).toUpperCase();
      const item = (c: C.Country): MenuItem => ({ label: `${L(c.name)}  ·  ${c.iso3}`, checked: c.iso3 === cur, run: () => pick(c) });
      const groups = countries.filter((c) => c.group);
      const major = C.MAJOR.map((x) => countries.find((c) => c.iso3 === x)).filter((c): c is C.Country => !!c);
      const out: MenuItem[] = [];
      const world = groups.find((c) => c.iso3 === "WLD"), emu = groups.find((c) => c.iso3 === "EMU");
      if (world) out.push({ ...item(world), head: t("Mundo", "World") });
      if (emu) out.push({ ...item(emu), head: t("Regiões", "Regions"), sep: !!world });
      major.forEach((c, i) => out.push(i === 0 ? { ...item(c), head: t("Principais economias", "Major economies"), sep: true } : item(c)));
      out.push({ label: t("Todos os países… (Procurar)", "All countries… (Browse)"), sep: true, run: () => openBrowse() });
      if (!countries.length) out.unshift({ label: t("Lista de países carregando…", "Country list loading…"), disabled: true, run: () => {} });
      return out;
    }

    function contribItems(): MenuItem[] {
      const c = here();
      const answered = new Map((grid?.contributors ?? []).map((x) => [x.id, x]));
      const covers = (id: string) => (answered.has(id) && !answered.get(id)!.error) || !!c?.contributors.includes(id);
      const kindOf = (id: string) => answered.get(id)?.kind ?? meta[id]?.kind ?? (["spf", "liv", "ecbspf", "focus", "top5"].includes(id) ? "private" : "official");
      const label = (id: string) => {
        const a = answered.get(id);
        const base = a?.name ?? meta[id]?.name ?? C.shortName(id, lang());
        return a?.error ? `${base} — ${t("sem resposta", "no answer")}` : a?.edition && !base.includes(a.edition) ? `${base} · ${a.edition}` : base;
      };
      const out: MenuItem[] = [{ label: t("Composto dos contribuintes", "Contributor Composite"), checked: state.contributor === "composite", run: () => go({ contributor: "composite" }) }];
      for (const [kind, headTxt] of [["official", t("Oficiais", "Official")], ["private", t("Privados", "Private")]] as const) {
        const ids = C.CONTRIBUTOR_IDS.filter((id) => kindOf(id) === kind);
        ids.forEach((id, i) => out.push({ label: label(id), checked: state.contributor === id, disabled: !covers(id) || !!answered.get(id)?.error,
                                           head: i === 0 ? headTxt : undefined, sep: i === 0, run: () => go({ contributor: id }) }));
      }
      // the probability of recession: a market price or a model, never a contributor of the forecasts
      const rec = grid?.recession;
      const recs = rec && rec.value !== null ? [rec, ...(rec.alternatives ?? [])] : [];
      const market = recs.filter((r) => r.kind === "market"), model = recs.filter((r) => r.kind === "model" || r.kind === "survey");
      const recItem = (r: C.Recession): MenuItem => ({ label: `${r.source ?? "—"} — ${t("prob. de recessão", "recession probability")} ${num(C.roundTo(r.value, 1), 1)}%`, run: () => recPop() });
      market.forEach((r, i) => out.push({ ...recItem(r), head: i === 0 ? t("Mercado", "Market") : undefined, sep: i === 0 }));
      model.forEach((r, i) => out.push({ ...recItem(r), head: i === 0 ? t("Modelo / pesquisa", "Model / survey") : undefined, sep: i === 0 }));
      return out;
    }

    // ---------------------------------------------------------------- Browse: the region tree
    function openBrowse() {
      hideSug();
      if (!countries.length) {
        toast(t("A lista de países ainda está carregando…", "The country list is still loading…"));
        countryList().then(() => { if (!v.signal.aborted) openBrowse(); }).catch(() => {});
        return;
      }
      const cur = grid?.country.iso3 ?? String(country).toUpperCase();
      const tree = C.browseTree(countries, lang());
      const curGroup = tree.find((g) => g.countries.some((c) => c.iso3 === cur))?.id;
      const expanded = new Set<string>(curGroup ? [curGroup] : [tree[0]?.id]);
      let at = 0;
      type Item = { kind: "g"; g: C.BrowseGroup } | { kind: "c"; c: C.Country };
      let items: Item[] = [];
      const list = el("div", { class: "ecfc-bwl", role: "tree", tabindex: "0" });
      const box = el("div", { class: "ecfc-bw", "aria-label": t("Procurar países", "Browse countries") },
        el("div", { class: "ecfc-bwh" }, t("Países, regiões e mundo", "Countries, regions and world")), list);
      const paint = (scroll = false) => {
        items = tree.flatMap((g): Item[] => [{ kind: "g", g }, ...(expanded.has(g.id) ? g.countries.map((c): Item => ({ kind: "c", c })) : [])]);
        at = Math.max(0, Math.min(items.length - 1, at));
        fill(list, ...items.map((it, i) => it.kind === "g"
          ? el("div", { role: "treeitem", class: `ecfc-bwg${i === at ? " sel" : ""}`, "aria-expanded": String(expanded.has(it.g.id)),
                        onclick: () => { at = i; toggle(it.g.id); } },
              el("span", { class: "ecfc-bwa" }, expanded.has(it.g.id) ? "▾" : "▸"), L(it.g.label), el("span", { class: "ecfc-bwn" }, String(it.g.countries.length)))
          : el("div", { role: "treeitem", class: `ecfc-bwc${i === at ? " sel" : ""}${it.c.iso3 === cur ? " cur" : ""}`, onclick: () => { close(); pick(it.c); } },
              markOf(it.c.iso3, it.c.iso2), el("span", { class: "ecfc-sn" }, L(it.c.name)), el("span", { class: "ecfc-sc" }, it.c.iso3),
              el("span", { class: "ecfc-sk", title: it.c.contributors.map((id) => C.shortName(id, lang())).join(", ") }, it.c.contributors.length))));
        if (scroll) list.children[at]?.scrollIntoView({ block: "nearest" });
      };
      const toggle = (id: string) => { if (expanded.has(id)) expanded.delete(id); else expanded.add(id); paint(); };
      list.addEventListener("keydown", (e) => {
        const it = items[at];
        e.stopPropagation();
        if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); at += e.key === "ArrowDown" ? 1 : -1; paint(true); }
        else if (e.key === "ArrowRight" && it?.kind === "g" && !expanded.has(it.g.id)) { e.preventDefault(); toggle(it.g.id); }
        else if (e.key === "ArrowLeft") {
          e.preventDefault();
          const gi = it?.kind === "g" ? at : items.slice(0, at).map((x) => x.kind).lastIndexOf("g");
          const g = items[gi];
          if (g?.kind === "g") { at = gi; if (expanded.has(g.g.id)) toggle(g.g.id); else paint(true); }
        } else if (e.key === "Enter" && it) { e.preventDefault(); if (it.kind === "g") toggle(it.g.id); else { close(); pick(it.c); } }
      });
      at = Math.max(0, tree.findIndex((g) => g.id === curGroup));
      paint();
      const close = popUnder(browseBtn, box);
      const ci = items.findIndex((x) => x.kind === "c" && x.c.iso3 === cur);
      if (ci >= 0) { at = ci; paint(true); }
      list.focus();
    }

    // ---------------------------------------------------------------- 97) and Disclaimer
    function saveDefault() {
      const d: C.EcfcState = { country: grid?.country.iso3 ?? String(country).toUpperCase(), freq: state.freq, kind: state.kind, contributor: state.contributor };
      save(DEFAULT_KEY, d);
      toast(t(`Visão padrão guardada: ${d.country} · ${d.freq === "Q" ? "trimestral" : "anual"} · ${contribName(d.contributor)} · ${d.kind === "all" ? "todos" : d.kind === "private" ? "privados" : "oficiais"}`,
              `Default view saved: ${d.country} · ${d.freq === "Q" ? "quarterly" : "yearly"} · ${contribName(d.contributor)} · ${d.kind}`));
    }

    function disclaimer() {
      const g = grid;
      const sect = (title: string, ...kids: (Node | string | null)[]) => el("section", { class: "ecfc-ds" }, el("h4", {}, title), ...kids);
      const link = (url: string | null | undefined, text: string) => (url ? el("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, text) : text);
      const contribRows = (g?.contributors ?? []).map((c) => el("tr", {},
        el("td", {}, link(c.url, c.name)), el("td", {}, c.kind === "official" ? t("oficial", "official") : t("privado", "private")),
        el("td", {}, c.edition ?? "—"), el("td", {}, c.as_of ?? "—"), el("td", {}, c.error ? bilingual(c.error) : c.stale ? t("cópia antiga", "stale copy") : "")));
      const srcRows = Object.entries(g?.sources ?? {}).map(([id, s]) => el("tr", {}, el("td", {}, link(s.url, id === "nat" ? t("Dados nacionais (FRED, BCB SGS, FRED H.10)", "National data (FRED, BCB SGS, FRED H.10)") : s.name)),
        el("td", {}, s.edition ?? ""), el("td", {}, s.as_of ?? "—")));
      const defs = (g?.sections ?? []).flatMap((s) => s.rows).map((r) => el("tr", {}, el("td", {}, L(r.label)), el("td", {}, L(r.definition)), el("td", {}, r.unit || ""), el("td", { class: "ecfc-mono" }, r.series ?? "")));
      const rec = C.recessionView(g?.recession, lang(), fmt);
      docDialog(v, t("Aviso legal — Projeções Econômicas", "Disclaimer — Economic Forecasts"), [el("div", { class: "ecfc-disc" },
        el("p", {}, t("PersonalBB Economics. As projeções são publicadas por terceiros (organismos oficiais, bancos centrais e pesquisas com economistas) e reunidas pelo PersonalBB a partir de dados públicos e gratuitos. O composto é calculado pelo PersonalBB (mediana dos contribuintes com a mesma definição); não é uma previsão própria. Não é recomendação de investimento.",
                      "PersonalBB Economics. The forecasts are published by third parties (official bodies, central banks and surveys of economists) and gathered by PersonalBB from free public data. The composite is computed by PersonalBB (median of the contributors that share the row's definition); it is not a forecast of its own. Not investment advice.")),
        g ? el("p", { class: "ecfc-muted" }, srcText(bilingual(g.source))) : null,
        sect(t("Contribuintes", "Contributors"), el("table", { class: "ecfc-dt" }, el("tr", {}, el("th", {}, t("Contribuinte", "Contributor")), el("th", {}, t("Tipo", "Kind")), el("th", {}, t("Edição", "Edition")), el("th", {}, t("Data-base", "As of")), el("th", {}, "")), ...contribRows)),
        sect(t("Fontes", "Sources"), el("table", { class: "ecfc-dt" }, ...srcRows)),
        sect(t("Probabilidade de recessão", "Probability of recession"), el("pre", { class: "ecfc-pre" }, rec.tip)),
        sect(t("Método", "Method"), ...(g?.notes ?? []).map((n) => el("p", {}, L(n))),
          el("p", {}, t("Realizado (âmbar): dado publicado. Estimativa (e): período encerrado sem o dado completo publicado — mostra o composto das previsões. Previsão (branco): períodos seguintes. Um valor que falta aparece como “—” com o motivo na dica; nunca vira zero.",
                        "Actual (amber): published data. Estimate (e): the period is over but its full data are not published — it shows the forecasts' composite. Forecast (white): the following periods. A missing value reads “—” with the reason in the tooltip; it never becomes zero."))),
        sect(t("Definições", "Definitions"), el("table", { class: "ecfc-dt" }, el("tr", {}, el("th", {}, t("Indicador", "Indicator")), el("th", {}, t("Definição", "Definition")), el("th", {}, t("Unidade", "Unit")), el("th", {}, t("Série do realizado", "Actual series"))), ...defs)),
        sect(t("Termos de uso", "Terms of use"),
          el("p", {}, t("Cada fonte é usada conforme os seus próprios termos, com atribuição (links acima): FMI, OCDE, Comissão Europeia, BCE, Federal Reserve (Board, Filadélfia, Nova York), BCB, FRED (St. Louis Fed). Preços de mercados de previsão (Polymarket, Kalshi) são informativos: preço de mercado, não pesquisa. As manchetes mostram título, fonte e link, como os feeds permitem.",
                        "Each source is used under its own terms, with attribution (links above): IMF, OECD, European Commission, ECB, Federal Reserve (Board, Philadelphia, New York), BCB, FRED (St. Louis Fed). Prediction-market prices (Polymarket, Kalshi) are informational: a market price, not a survey. Headlines show title, source and link, as the feeds allow."))))],
        [{ label: "OK", primary: true, run: () => {} }]);
    }

    // ---------------------------------------------------------------- load the grid
    let data: C.Grid;
    try {
      data = await api<C.Grid>(`/api/econ/ecfc?${qs({ country, freq: state.freq === "Q" ? "Q" : undefined, kind: state.kind !== "all" ? state.kind : undefined,
                                                       contributor: state.contributor !== "composite" ? state.contributor : undefined })}`, { signal: v.signal, timeoutMs: 150_000 });
    } catch (e: any) {
      clearTimeout(slow);
      if (e?.name === "AbortError" || v.signal.aborted) return;
      if (e?.status === 400 && state.contributor !== "composite") {
        // a contributor that does not cover this country: say so and offer the composite
        fill(gw, el("div", { class: "err", role: "alert" }, el("strong", {}, t("Contribuinte sem cobertura", "Contributor without coverage")), el("div", {}, String(e.message ?? e)),
          el("div", { style: { marginTop: "8px" } }, el("button", { type: "button", class: "btn sm primary", onclick: () => go({ contributor: "composite" }) }, t("Ver o composto", "Show the composite")))));
        v.status({ badge: "error", badgeText: t("erro", "error") });
        return;
      }
      if (e?.status === 400) {
        fill(gw, el("div", { class: "err", role: "alert" }, el("strong", {}, t("País não reconhecido", "Country not recognised")), el("div", {}, String(e.message ?? e)),
          el("div", { style: { marginTop: "8px" } }, el("button", { type: "button", class: "btn sm", onclick: () => openBrowse() }, t("Procurar país", "Browse countries")),
            " ", el("button", { type: "button", class: "btn sm", onclick: () => go({ country: HOME, contributor: "composite" }) }, t("Brasil", "Brazil")))));
        v.status({ badge: "error", badgeText: t("erro", "error") });
        return;
      }
      showError(v, e);
      return;
    }
    clearTimeout(slow);
    if (v.signal.aborted) return;
    grid = C.trimEmptyTail(data);
    const g = grid;
    paintCountry();

    // ---------------------------------------------------------------- caption: Actual / Forecasts · Probability of Recession
    const rec = C.recessionView(g.recession, lang(), fmt);
    function recPop() {
      const anchor = cap.querySelector<HTMLElement>(".ecfc-rec") ?? cap;
      const r = g.recession;
      popUnder(anchor, el("div", { class: "ecfc-pop" }, el("div", { class: "ecfc-pop-h" }, t("Probabilidade de recessão", "Probability of recession")),
        el("pre", { class: "ecfc-pre" }, rec.tip),
        r?.url ? el("div", { class: "ecfc-pop-f" }, el("a", { href: r.url, target: "_blank", rel: "noopener noreferrer" }, t("Abrir a fonte", "Open the source"))) : null), { right: true });
    }
    fill(cap, el("span", { class: "ecfc-cap-l" }),
      el("span", { class: "ecfc-cap-m" }, t("Realizado / Projeções", "Actual / Forecasts")),
      el("button", { type: "button", class: `ecfc-rec${rec.missing ? " missing" : ""}`, title: rec.tip, onclick: () => recPop() },
        el("span", { class: "ecfc-rec-l" }, t("Probabilidade de recessão", "Probability of Recession")),
        el("span", { class: "ecfc-rec-v" }, rec.text),
        g.recession?.kind && g.recession.kind !== "survey" ? el("span", { class: "ecfc-rec-k" }, g.recession.kind === "model" ? t("modelo", "model") : t("mercado", "market")) : null));

    // ---------------------------------------------------------------- the grid
    const ff = C.firstForecast(g.columns);
    const rowsById = new Map(C.allRows(g.sections).map((r) => [r.id, r]));
    if (!keep.sel || !rowsById.has(keep.sel)) keep.sel = C.allRows(g.sections)[0]?.id ?? null;
    let lines: C.GridLine[] = [];
    const tbl = el("table", { class: "ecfc-t" });

    function drawGrid() {
      lines = C.gridLines(g.sections, open);
      const colCls = (i: number) => `n ${g.columns[i].kind}${i === ff ? " ecfc-ff" : ""}`;
      const headRow = el("tr", {}, el("th", { class: "ecfc-hi" }, t("Indicador", "Indicator")),
        ...g.columns.map((c, i) => el("th", { class: colCls(i), title: L(C.KIND_LABEL[c.kind]) }, c.label)));
      const body = lines.map((ln) => {
        if (ln.type === "sec") return el("tr", { class: "ecfc-sec" }, el("td", { class: "ecfc-li" }, L(ln.label)), ...g.columns.map((_, i) => el("td", { class: colCls(i) })));
        const r = ln.row;
        const lab = el("td", { class: "ecfc-li", title: `${L(r.label)} — ${L(r.definition)}${r.series ? `\n${t("Série do realizado", "Actual series")}: ${r.series}` : ""}` },
          ln.depth ? el("span", { class: "ecfc-tree", "aria-hidden": "true" }, ln.last ? "└" : "├") : null,
          ln.kids ? el("button", { type: "button", class: "ecfc-tg", "aria-expanded": String(ln.open), tabindex: "-1",
                                   title: ln.open ? t("Fechar componentes", "Collapse components") : t("Abrir componentes", "Expand components") }, ln.open ? "−" : "+") : null,
          el("span", { class: "ecfc-lt" }, L(r.label)));
        return el("tr", { class: `ecfc-r${ln.depth ? " d1" : ""}${r.id === keep.sel ? " sel" : ""}`, "data-id": r.id }, lab,
          ...g.columns.map((c, i) => {
            const cell = r.cells[i] ?? { value: null, kind: c.kind };
            const miss = cell.value === null || cell.value === undefined;
            return el("td", { class: `${colCls(i)} k-${cell.kind}${miss ? " miss" : ""}`, "data-i": i }, C.cellText(r, cell.value, fmt));
          }));
      });
      fill(tbl, el("colgroup", {}, el("col", { class: "ecfc-ci" }), ...g.columns.map(() => el("col", {}))), el("thead", {}, headRow), el("tbody", {}, ...body));
    }

    const selectRow = (id: string | null, scroll = false) => {
      if (!id) return;
      keep.sel = id;
      tbl.querySelectorAll("tr.sel").forEach((x) => x.classList.remove("sel"));
      const tr = tbl.querySelector<HTMLElement>(`tr[data-id="${CSS.escape(id)}"]`);
      tr?.classList.add("sel");
      if (scroll) tr?.scrollIntoView({ block: "nearest" });
      if (chartOpen) void drawChart();
    };
    const toggleRow = (id: string, want?: boolean) => {
      const on = want ?? !open.has(id);
      if (on) open.add(id); else open.delete(id);
      save(OPEN_KEY, [...open]);
      drawGrid();
    };

    tbl.addEventListener("click", (e) => {
      const tgt = e.target as HTMLElement;
      const tr = tgt.closest<HTMLElement>("tr.ecfc-r");
      if (!tr) return;
      const id = tr.dataset.id!;
      if (tgt.closest(".ecfc-tg")) { toggleRow(id); selectRow(id); return; }
      const td = tgt.closest<HTMLElement>("td.n");
      selectRow(id);
      if (td) cellPop(td, rowsById.get(id)!, Number(td.dataset.i));
    });
    tbl.addEventListener("dblclick", (e) => {
      const tr = (e.target as HTMLElement).closest<HTMLElement>("tr.ecfc-r");
      if (tr && (e.target as HTMLElement).closest(".ecfc-li") && !(e.target as HTMLElement).closest(".ecfc-tg")) { selectRow(tr.dataset.id!); void openChart(); }
    });
    // tooltips are built on first hover (a grid has ~200 cells)
    tbl.addEventListener("mouseover", (e) => {
      const td = (e.target as HTMLElement).closest<HTMLElement>("tr.ecfc-r td.n");
      if (!td || td.title) return;
      const r = rowsById.get(td.parentElement!.dataset.id!);
      const i = Number(td.dataset.i);
      if (r && g.columns[i]) td.title = C.cellTip(r, g.columns[i], r.cells[i] ?? { value: null, kind: g.columns[i].kind }, g, lang(), fmt);
    });
    gw.addEventListener("keydown", (e) => {
      if (e.target !== gw || e.altKey || e.ctrlKey || e.metaKey) return;
      const id = keep.sel;
      if (e.key === "ArrowDown" || e.key === "ArrowUp") selectRow(C.stepRow(lines, id, e.key === "ArrowDown" ? 1 : -1), true);
      else if ((e.key === "ArrowRight" || e.key === "+") && id && rowsById.get(id)?.expandable) toggleRow(id, true);
      else if ((e.key === "ArrowLeft" || e.key === "-") && id) {
        const r = rowsById.get(id);
        if (r?.parent) { toggleRow(r.parent, false); selectRow(r.parent); } else if (r) toggleRow(r.id, false);
      } else if (e.key === "Enter") void openChart();
      else return;
      e.preventDefault();
      e.stopPropagation();
    });

    // the cell popup: every contributor's value for this period
    function cellPop(td: HTMLElement, r: C.Row, i: number) {
      const col = g.columns[i], cell = r.cells[i];
      if (!col || !cell) return;
      const pl = C.popLines(cell, g.contributors, lang());
      const val = (x: number | null | undefined) => C.cellText(r, x, fmt);
      const single = g.contributor !== "composite";
      const headLine = cell.value === null || cell.value === undefined ? (cell.why ? L(cell.why) : "—")
        : cell.kind === "actual" ? `${t("Realizado", "Actual")} ${val(cell.value)}${cell.source ? ` · ${t("fonte", "source")}: ${C.nameOf(cell.source, g.contributors, lang())}` : ""}`
        : single ? `${contribName(g.contributor)}: ${val(cell.value)}`
        : `${t("Composto (mediana)", "Composite (median)")} ${val(cell.value)} · n = ${cell.n ?? 0}${cell.n && cell.n > 1 ? ` · ${val(cell.min)} – ${val(cell.max)}` : ""}`;
      const rows = pl.map((p) => el("tr", { class: p.used ? "" : "out", title: p.used ? t("Ver a grade só deste contribuinte", "Show this contributor's grid alone") : p.why,
                                            onclick: () => go({ contributor: p.id }) },
        el("td", {}, p.name), el("td", { class: "ecfc-muted" }, p.kind === "official" ? t("oficial", "official") : p.kind === "private" ? t("privado", "private") : ""),
        el("td", { class: "ecfc-muted" }, p.edition), el("td", { class: "n" }, val(p.value)), el("td", { class: "ecfc-why" }, p.used ? "" : p.why)));
      popUnder(td, el("div", { class: "ecfc-pop", role: "dialog", "aria-label": `${L(r.label)} ${col.label}` },
        el("div", { class: "ecfc-pop-h" }, `${L(r.label)} · ${col.label}`, el("span", { class: `ecfc-pop-k k-${cell.kind}` }, L(C.KIND_LABEL[cell.kind]).split(" (")[0])),
        el("div", { class: "ecfc-pop-v" }, headLine),
        rows.length ? el("table", { class: "ecfc-pt" }, ...rows) : null,
        ...(cell.notes ?? []).map((n) => el("div", { class: "ecfc-pop-n" }, `• ${L(n)}`)),
        el("div", { class: "ecfc-pop-f" }, `${t("Definição", "Definition")}: ${L(r.definition)}`, r.series && cell.kind === "actual" ? ` · ${r.series}` : "")));
    }

    drawGrid();
    fill(gw, tbl);
    gw.scrollTop = keep.scroll;

    // ---------------------------------------------------------------- notes under the grid
    const L2 = (x: string) => bilingual(x);
    const notes: (HTMLElement | null)[] = [];
    const privateCount = g.contributors.filter((c) => c.kind === "private" && !c.error).length;
    if (state.kind === "private" && state.contributor === "composite" && !privateCount) {
      notes.push(el("div", { class: "ecfc-note warn" },
        t(`Nenhum contribuinte privado gratuito cobre ${L(g.country.name)} (há para ${L(C.PRIVATE_COVERAGE)}): o composto privado fica vazio e só o realizado aparece. `,
          `No free private contributor covers ${L(g.country.name)} (there are for ${L(C.PRIVATE_COVERAGE)}): the private composite is empty and only actuals show. `),
        el("button", { type: "button", class: "ecfc-lk", onclick: () => go({ kind: "official" }) }, t("Ver oficiais", "Show official")), " · ",
        el("button", { type: "button", class: "ecfc-lk", onclick: () => go({ kind: "all" }) }, t("Ver todos", "Show all"))));
    }
    const errs = Object.entries(g.errors ?? {});
    if (errs.length) notes.push(el("div", { class: "ecfc-note warn", title: errs.map(([k, m]) => `${k}: ${L2(m)}`).join("\n") },
      t("Sem resposta agora (fica fora do composto): ", "No answer now (left out of the composite): "), errs.map(([k]) => C.shortName(k, lang())).join(", ")));
    if (g.omitted_rows?.length) notes.push(el("div", { class: "ecfc-note", title: g.omitted_rows.map((o) => `${L(o.label)}: ${L(o.why)}`).join("\n") },
      t("Sem fonte para este país: ", "No source for this country: "), g.omitted_rows.filter((o) => !o.parent).map((o) => L(o.label)).join(", ") || g.omitted_rows.map((o) => L(o.label)).join(", ")));
    if (g.fixture) notes.push(el("div", { class: "ecfc-note warn" }, t("Dados sintéticos (modo FIXTURE).", "Synthetic data (FIXTURE mode).")));
    notes.push(el("div", { class: "ecfc-note src" }, srcText(L2(g.source))));
    fill(foot, ...notes);

    // ---------------------------------------------------------------- status and export
    v.status({ source: srcText(L2(g.source)), ingested: g.ingested_at, ...sourceBadge(g.fixture ? "FIXTURE" : g.source, g.ingested_at, 24 * 60, g.stale) });
    v.setExport(() => {
      const x = C.exportTable(g, lang());
      return { name: `ECFC_${g.country.iso3}_${g.freq}${g.contributor !== "composite" ? `_${g.contributor}` : ""}${g.kind !== "all" ? `_${g.kind}` : ""}`, header: x.header, rows: x.rows };
    });

    // ---------------------------------------------------------------- 96) Chart
    let chartOpen = false;
    let chartMode: "latest" | "evo" = "latest";
    let target: string | null = null;
    let chart: IChartApi | null = null;
    let plotted: { s: ISeriesApi<"Line">; label: string; color: string; val: HTMLElement; digits: number }[] = [];
    let hist: { id: string; data: any } | null = null;
    const ov = el("div", { class: "ecfc-ch", hidden: true, role: "dialog", "aria-label": t("Gráfico", "Chart") });
    const chBar = el("div", { class: "ecfc-ch-bar" });
    const legend = el("div", { class: "ecfc-ch-lg" });
    const plot = el("div", { class: "ecfc-ch-plot" });
    const chFoot = el("div", { class: "ecfc-ch-foot" });
    ov.append(chBar, legend, plot, chFoot);
    root.append(ov);
    const onEsc = (e: KeyboardEvent) => { if (e.key === "Escape" && chartOpen && !popNow && !document.querySelector(".menu") && root.closest(".panel.active")) { e.preventDefault(); e.stopPropagation(); closeChart(); } };
    document.addEventListener("keydown", onEsc, true);
    v.onDispose(() => document.removeEventListener("keydown", onEsc, true));
    v.onDispose(onThemeChange(() => { if (chartOpen) void drawChart(); }));
    acts.chart = toggleChart;

    function closeChart() { chartOpen = false; ov.hidden = true; gw.focus({ preventScroll: true }); }
    function toggleChart() { if (chartOpen) closeChart(); else void openChart(); }
    async function openChart() {
      if (!keep.sel) { toast(t("Escolha uma linha da grade", "Pick a row of the grid")); return; }
      closePop();
      chartOpen = true;
      ov.hidden = false;
      await drawChart();
    }

    async function drawChart() {
      const r = keep.sel ? rowsById.get(keep.sel) : null;
      if (!r || !chartOpen) return;
      const rowId = r.id;
      const where = `${L(r.label)} — ${L(g.country.name)} · ${g.contributor === "composite" ? `${t("composto", "composite")}${g.kind !== "all" ? ` (${g.kind === "private" ? t("privados", "private") : t("oficiais", "official")})` : ""}` : contribName(g.contributor)}`;
      if (hist?.id !== rowId) {
        fill(chBar, el("span", { class: "ecfc-ch-t" }, where), el("span", { class: "ecfc-gap" }), el("button", { type: "button", class: "ecfc-x", onclick: closeChart, title: "Esc" }, "×"));
        fill(legend, el("span", { class: "ecfc-muted" }, t("Carregando o histórico…", "Loading the history…")));
        const h = await api<any>(`/api/econ/ecfc/history?${qs({ country: g.country.iso3, row: rowId, freq: g.freq === "Q" ? "Q" : undefined, kind: g.kind !== "all" ? g.kind : undefined,
                                                              contributor: g.contributor !== "composite" ? g.contributor : undefined })}`, { signal: v.signal, timeoutMs: 120_000 })
          .catch((e) => ({ error: e?.message ?? String(e) }));
        if (v.signal.aborted || keep.sel !== rowId || !chartOpen) return;
        hist = { id: rowId, data: h };
      }
      const h = hist!.data ?? {};
      const fcs: C.HistForecast[] = h.forecasts ?? [];
      const targets = C.targetsOf(fcs);
      if (!target || !targets.includes(target)) target = targets.find((x) => x === g.columns[ff >= 0 ? ff : 0]?.key) ?? targets[targets.length - 1] ?? null;
      const evoOk = g.freq === "A" && targets.length > 0;
      if (!evoOk) chartMode = "latest";
      fill(chBar, el("span", { class: "ecfc-n" }, "96)"), el("span", { class: "ecfc-ch-t" }, where),
        seg([{ label: t("Realizado e projeções", "Actual & forecasts"), on: chartMode === "latest", run: () => { chartMode = "latest"; void drawChart(); } },
             ...(evoOk ? [{ label: t("Evolução das projeções", "Forecast evolution"), on: chartMode === "evo", run: () => { chartMode = "evo"; void drawChart(); },
                            title: t("Como a previsão de cada contribuinte para um ano mudou a cada edição", "How each contributor's forecast for a year moved, edition by edition") }] : [])], "ecfc-seg"),
        chartMode === "evo" ? seg(targets.map((x) => ({ label: x, on: x === target, run: () => { target = x; void drawChart(); } })), "ecfc-seg") : null,
        el("span", { class: "ecfc-gap" }), el("button", { type: "button", class: "ecfc-x", onclick: closeChart, title: t("Fechar (Esc)", "Close (Esc)") }, "×"));

      const [{ makeChart }, lw] = await Promise.all([import("./charts"), import("lightweight-charts")]);
      if (!chartOpen || keep.sel !== rowId) return;
      if (!chart) {
        chart = makeChart(v, plot);
        chart.subscribeCrosshairMove((p) => {
          for (const x of plotted) {
            const d = p.time !== undefined ? p.seriesData.get(x.s) as { value?: number } | undefined : undefined;
            const last = x.s.data().at(-1) as { value?: number } | undefined;
            x.val.textContent = C.cellText({ id: rowId, digits: x.digits }, (d?.value ?? last?.value) ?? null, fmt);
          }
        });
      }
      for (const x of plotted) chart.removeSeries(x.s);
      plotted = [];
      const digits = C.displayDigits(r, r.cells.find((c) => c.value !== null)?.value ?? null);
      const palette = ["--series-4", "--series-3", "--series-5", "--series-7", "--series-6", "--series-2"];
      const add = (label: string, color: string, pts: C.Pt[], o: Record<string, unknown> = {}) => {
        if (!pts.length) return null;
        const s = chart!.addSeries(lw.LineSeries, { color, lineWidth: 2, priceLineVisible: false, lastValueVisible: true, title: "", ...o }) as ISeriesApi<"Line">;
        s.setData(pts.map((p) => ({ time: p.time as Time, value: p.value })));
        plotted.push({ s, label, color, digits, val: el("b", {}, C.cellText(r, pts[pts.length - 1].value, fmt)) });
        return s;
      };
      const notesLine: string[] = [];
      if (chartMode === "latest") {
        const set = C.chartSeries(r, g.columns, g.freq === "A" || h.freq === g.freq ? (h.actual ?? []) : []);
        add(t("Realizado", "Actual"), cssVar("--chart-line"), set.actual);
        add(g.contributor === "composite" ? t("Composto (mediana)", "Composite (median)") : contribName(g.contributor), cssVar("--bb-amber"),
            set.composite, { lineWidth: 3, lineStyle: 2, pointMarkersVisible: true, pointMarkersRadius: 4 });
        if (g.contributor === "composite") set.contributors.forEach((c, i) => add(C.nameOf(c.id, g.contributors, lang()), cssVar(palette[i % palette.length]), c.points,
          { lineVisible: false, pointMarkersVisible: true, pointMarkersRadius: 3, lastValueVisible: false, crosshairMarkerVisible: false }));
        notesLine.push(t("Linha branca: realizado; âmbar tracejada: composto; pontos: a última edição de cada contribuinte.", "White line: actual; dashed amber: composite; dots: each contributor's latest edition."));
      } else if (target) {
        const evo = C.evolution(fcs, target);
        // a contributor seen in one edition only is a dot, not a step line running to the next one's date
        evo.forEach((f, i) => add(C.nameOf(f.id, g.contributors, lang()) || f.name, cssVar(palette[i % palette.length]), f.points,
          f.points.length > 1 ? { lineType: 1, pointMarkersVisible: true, pointMarkersRadius: 3 } : { lineVisible: false, pointMarkersVisible: true, pointMarkersRadius: 4 }));
        const act = (h.actual ?? []).find((p: any) => p.date === target);
        if (act && act.value !== null && plotted[0]) plotted[0].s.createPriceLine({ price: act.value, color: cssVar("--chart-line"), lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: t("realizado", "actual") });
        if (!h.notes?.length) notesLine.push(t(`Previsões para ${target} na data em que cada uma foi publicada; FMI, OCDE, CE e Fed só têm as edições já vistas por este app.`,
                                               `Forecasts for ${target} on the date each was published; the IMF, OECD, EC and Fed only have the editions this app has seen.`));
      }
      if (h.error) notesLine.push(`${t("Histórico indisponível", "History unavailable")}: ${h.error}`);
      // notes[0] explains the evolution chart; the rest (quarterly, paths left out of it / on another definition) also
      // say why there is no evolution tab, so they show here when it is missing
      if (chartMode === "evo") for (const n of h.notes ?? []) notesLine.push(L(n));
      else if (!evoOk) for (const n of (h.notes ?? []).slice(1)) notesLine.push(L(n));
      fill(legend, ...(plotted.length ? plotted.map((x) => el("span", { class: "ecfc-lgi" }, el("i", { style: { background: x.color } }), x.label, " ", x.val))
        : [el("span", { class: "ecfc-muted" }, t("Sem dados para o gráfico desta linha.", "No data to chart for this row."))]));
      fill(chFoot, `${notesLine.join(" ")} ${srcText(L2(g.source))}`);
      chart.timeScale().fitContent();
    }

    // ---------------------------------------------------------------- 50) News Headlines
    let newsOpen = load<boolean>(NEWS_KEY, true);
    let heads: C.Headline[] = [];
    const nList = el("div", { class: "ecfc-nl", "data-stories": "" });
    const nToggle = el("button", { type: "button", class: "ecfc-nt", "aria-expanded": String(newsOpen), title: t("Dobrar / abrir (50)", "Fold / unfold (50)"),
                                   onclick: () => setNews(!newsOpen) }, el("span", { class: "ecfc-chev" }));
    const nameEn = g.country.name[1];
    const nseCmd = `NSE ${g.country.iso3 === "WLD" ? t("economia mundial", "global economy") : L(g.country.name)}`;
    fill(newsBox, el("div", { class: "ecfc-nh" }, nToggle, el("span", { class: "ecfc-n" }, "50)"), el("span", { class: "ecfc-nht" }, t("Manchetes", "News Headlines")),
      el("button", { type: "button", class: "ecfc-nse", title: nseCmd, onclick: () => v.run(nseCmd) }, "| NSE »")), nList);
    const setNews = (on: boolean) => { newsOpen = on; save(NEWS_KEY, on); newsBox.classList.toggle("folded", !on); nToggle.setAttribute("aria-expanded", String(on)); };
    setNews(newsOpen);
    const openHead = (i: number) => { if (heads[i]) openStory(v, heads.map((h) => ({ ...h, tickers: [], topics: [] })), i, newsPrefs()); };
    (async () => {
      fill(nList, el("div", { class: "ecfc-none" }, t("Buscando manchetes…", "Fetching headlines…")));
      const q = C.newsQuery(nameEn, g.country.iso3);
      const en = api<any>(`/api/krns/news?${qs({ q })}`, { signal: v.signal, timeoutMs: 60_000 })
        .then((d) => (d.items ?? []).map((x: any): C.Headline => ({ key: x.url ?? x.id, title: x.title, url: x.url, publisher: C.shortSource(x.source), published_at: x.published_at, summary: x.summary })))
        .catch(() => null);
      const br = g.country.iso3 === "BRA"
        ? api<any>(`/api/news?${qs({ q: "previsão|projeção|projeções|focus|pib|ipca|selic|copom|economia", hours: 168, limit: 40 })}`, { signal: v.signal, timeoutMs: 60_000 })
          .then((d) => (d.groups ?? []).map((x: any): C.Headline => ({ key: x.key ?? x.url, title: x.title, url: x.url ?? null, publisher: C.shortSource(x.publisher ?? x.source), published_at: x.published_at ?? x.latest ?? null, summary: x.summary })))
          .catch(() => null)
        : Promise.resolve([] as C.Headline[]);
      const [a, b] = await Promise.all([en, br]);
      if (v.signal.aborted) return;
      if (a === null && b === null) {
        fill(nList, el("div", { class: "ecfc-none" }, t("Manchetes indisponíveis agora.", "Headlines unavailable now."), " ",
          el("button", { type: "button", class: "ecfc-lk", onclick: () => v.reload?.() }, t("Tentar de novo", "Retry"))));
        return;
      }
      heads = C.mergeNews([b ?? [], a ?? []], 30);
      fill(nList, ...(heads.length ? heads.map((h, i) => el("button", { type: "button", class: "ecfc-hl", title: `${h.title}\n${h.publisher}`, onclick: () => openHead(i) },
        el("span", { class: "ecfc-hn" }, `${51 + i})`), el("span", { class: "ecfc-ht" }, h.title), el("span", { class: "ecfc-hs" }, h.publisher),
        el("span", { class: "ecfc-hd" }, C.shortDate(h.published_at, lang(), settings.tz))))
        : [el("div", { class: "ecfc-none" }, t("Nenhuma manchete sobre a economia deste país nos últimos 30 dias.", "No headline on this economy in the last 30 days."))]));
    })();

    // ---------------------------------------------------------------- <n> <GO>
    numberKeys(v, (n) => {
      if (n === 96) { acts.chart(); return true; }
      if (n === 97) { saveDefault(); return true; }
      if (n === 50) { setNews(!newsOpen); return true; }
      if (n > 50 && n <= 50 + heads.length) { openHead(n - 51); return true; }
      return false;
    });
  },
});
