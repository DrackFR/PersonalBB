// ECST (alias WES) — PersonalBB World Economic Statistics, laid out like the terminal's ECST screen: the crimson bar
// "Search | Settings ▾ | Export" with the title at the right, the folder tabs Standard Views | Custom Views | Economic
// Reports, a resizable and collapsible left pane (flag + amber country field + 1) Browse, the "Find concepts from tree."
// filter, Key Indicators and the concept tree with ⊞/⊟ boxes and guide lines, keyboard navigation) and the right pane
// (Source / Transformation pickers, the Range month–year pickers and the Frequency, the breakdown tabs 11) All
// Respondents … for the University of Michigan survey, the tree table with cyan sections, amber series, the "*"
// magnitude mark, a chart icon, the Ticker column and the period columns newest first, the footer "* Different magnitude
// or currency | 2) Legend" and the "Maximize Chart" strip that docks a chart of the selected rows).
//
// Data: GET /api/econ/wes/{countries,tree,table,search,series} (worker wes.py; FRED, University of Michigan, BCB SGS,
// Ipeadata, OECD, IMF WEO, World Bank — all keyless). Tickers are our own series ids (FRED:, UMICH:, SGS:, IPEA:,
// OECD:, IMF:, WB:). Missing values stay "—" with the reason in the tooltip; models and proxies say so in their labels
// (the worker's). Custom Views are saved row selections (localStorage pbb.ecst.views); Economic Reports is the
// country's release calendar (GET /api/calendar), with CAL <country> one click away.
// Pure logic: wes-core.ts (tests/wes-core.test.ts).
import "./wes.css";
import { LineSeries, type IChartApi, type ISeriesApi, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { flag } from "../design/marks";
import { bilingual, t } from "../format";
import { closeMenu, openMenu, type MenuItem } from "../menus";
import { actBtn, chevron, head, menuAct, numberKeys, pickField, redBar, tabsRow, type TabSpec } from "../screen";
import { load, save, settings } from "../state";
import type { ExportData, View } from "../types";
import { el, sourceBadge, toast, toTsv } from "../ui";
import { makeChart } from "./charts";
import { docDialog } from "./docdialog";
import { themeChart, tok } from "./macrokit";
import * as C from "./wes-core";

type L2 = C.L2;
const lang = (): C.Lang => (settings.lang === "en" ? "en" : "pt");
const tx = (l: L2 | string | null | undefined) => C.pick(l, lang());

// ------------------------------------------------------------------ worker answers (loose shapes)

interface Country { code: string; iso3: string; label: L2; region: string; curated: boolean; sources: string[] }
interface SourceInfo { id: string; name?: string; label: L2; url?: string; attribution?: string; licence?: string }
interface TreeAnswer {
  country: string; iso3: string; label: L2; curated: boolean; default_node: string; count: number; sources: SourceInfo[];
  breakdowns?: { id: string; label: L2 }[]; tree: C.GroupIn[];
}
interface TableAnswer {
  country: string; node: { id: string; label: L2; path: L2[] }; title: L2; source: { id: string; label: L2 };
  sources: { id: string; label: L2; name?: string }[]; breakdown: string; breakdowns: { id: string; label: L2 }[];
  transformation: { id: string; label: L2; adjustment?: string }; transformations: { id: string; label: L2 }[];
  frequency: { id: string; label: L2 }; frequencies: { id: string; label: L2 }[]; from: string; to: string;
  periods: string[]; period_labels: L2[]; rows: C.TRow[]; legend?: { mark: string; label: L2 }[]; notes?: L2[];
  errors?: Record<string, string>; ingested_at?: string | null; stale?: boolean; fixture?: boolean;
}

// ------------------------------------------------------------------ state kept across re-renders (per panel) and caches

interface Kept {
  open: Map<string, Set<string>>;   // left tree: open groups per country
  filter: string;
  focus: string | null;             // keyboard row of the left tree
  tOpen: Map<string, Set<string>>;  // table: open rows per table key
  sel: Set<string>;                 // selected table rows
  scroll: Map<string, number>;      // table scroll per key
  navTop: number;
  chart: boolean;
  legend: boolean;
}
const kept = new Map<number, Kept>();
const keptOf = (id: number): Kept => {
  let k = kept.get(id);
  if (!k) kept.set(id, (k = { open: new Map(), filter: "", focus: null, tOpen: new Map(), sel: new Set(), scroll: new Map(), navTop: 0, chart: false, legend: false }));
  return k;
};

let countries: { list: Country[]; def: string } | null = null;
const trees = new Map<string, { at: number; d: TreeAnswer }>();
const tables = new Map<string, { at: number; d: TableAnswer }>();
const CACHE_MS = 10 * 60_000;
const remember = <T>(m: Map<string, { at: number; d: T }>, k: string, d: T, max = 24) => {
  m.delete(k);
  m.set(k, { at: Date.now(), d });
  while (m.size > max) m.delete(m.keys().next().value as string);
};
const recall = <T>(m: Map<string, { at: number; d: T }>, k: string): T | null => {
  const x = m.get(k);
  return x && Date.now() - x.at < CACHE_MS ? x.d : null;
};

interface Prefs { lw: number; collapsed: boolean; components: boolean; lines: boolean }
const PREFS = "pbb.ecst.prefs", VIEWS = "pbb.ecst.views", LAST = "pbb.ecst.country";
const prefsNow = (): Prefs => ({ lw: 270, collapsed: false, components: true, lines: true, ...load<Partial<Prefs>>(PREFS, {}) });
const setPrefs = (p: Partial<Prefs>) => save(PREFS, { ...prefsNow(), ...p });
const viewsNow = () => load<C.CView[]>(VIEWS, []);

const ALIASES: Record<string, string> = { UK: "GB", EUA: "US", USA: "US", BRASIL: "BR", BRAZIL: "BR", EURO: "EA", EZ: "EA", EMU: "EA", EA20: "EA", EUROZONE: "EA" };
/** A tail token's country (ISO-2, ISO-3, a name without spaces or an alias). */
function countryOf(tok: string): string | null {
  const up = tok.toUpperCase(), list = countries?.list ?? [];
  const hit = list.find((c) => c.code === up || c.iso3 === up) ?? list.find((c) => ALIASES[up] === c.code)
    ?? list.find((c) => C.norm(c.label[1]).replace(/ /g, "") === C.norm(tok) || C.norm(c.label[0]).replace(/ /g, "") === C.norm(tok));
  return hit?.code ?? null;
}

const SRC_NAMES: Record<string, L2> = {
  all: ["Todas as fontes", "All Sources"], fred: ["FRED (Fed de St. Louis)", "FRED (St. Louis Fed)"], umich: ["Universidade de Michigan", "University of Michigan"],
  sgs: ["BCB SGS", "BCB SGS"], ipea: ["Ipeadata", "Ipeadata"], oecd: ["OCDE", "OECD"], imf: ["FMI WEO", "IMF WEO"], wb: ["Banco Mundial", "World Bank"],
};
const REGION: Record<string, L2> = { Americas: ["Américas", "Americas"], Europe: ["Europa", "Europe"], "Asia-Pacific": ["Ásia-Pacífico", "Asia-Pacific"],
  "Middle East & Africa": ["Oriente Médio e África", "Middle East & Africa"], Asia: ["Ásia", "Asia"], Africa: ["África", "Africa"], Oceania: ["Oceania", "Oceania"] };

/** "Value NSA", "% MoM", "% YoY", "Diff", "Ann. %": the transformation as the picker shows it. */
function trLabel(tr: string, freq: string, adj?: string): string {
  if (tr === "mom") return freq === "Q" ? t("% t/t", "% QoQ") : freq === "A" ? t("% a/a", "% YoY") : t("% m/m", "% MoM");
  if (tr === "yoy") return t("% a/a (12 meses)", "% YoY");
  if (tr === "diff") return t("Diferença", "Diff");
  if (tr === "ann") return t("% anualizada", "Ann. % Chg");
  return adj && adj !== "mixed" ? t(`Valor ${adj === "SA" ? "c/ ajuste" : "s/ ajuste"}`, `Value ${adj}`) : t("Valor", "Value");
}
const FREQ_NAME: Record<string, L2> = { M: ["Mensal", "Monthly"], Q: ["Trimestral", "Quarterly"], A: ["Anual", "Annual"] };

// ------------------------------------------------------------------ small DOM pieces

const SVG = "http://www.w3.org/2000/svg";
function icon(d: string, cls: string, w = 14, h = 12): SVGSVGElement {
  const s = document.createElementNS(SVG, "svg");
  s.setAttribute("viewBox", `0 0 ${w} ${h}`);
  s.setAttribute("width", String(w));
  s.setAttribute("height", String(h));
  s.setAttribute("class", cls);
  s.setAttribute("aria-hidden", "true");
  const p = document.createElementNS(SVG, "path");
  p.setAttribute("d", d);
  s.append(p);
  return s;
}
const chartIcon = () => icon("M1 1v10h12M3 8l3-3 2 2 4-5", "wes-ci");
const lensIcon = () => icon("M8.6 8.6 12.5 12.5M9.5 5.5a4 4 0 1 1-8 0 4 4 0 0 1 8 0Z", "wes-lens", 14, 14);

/** The guide slots and the ⊞/⊟ box (or ├ / └) in front of a tree label. */
function lead(depth: number, g: C.Guide, box: "open" | "closed" | null, lines: boolean, toggle: (() => void) | null): HTMLElement {
  const slots: HTMLElement[] = [];
  for (let k = 0; k < depth; k++) slots.push(el("span", { class: `wes-g${lines && g.lines[k] ? " v" : ""}` }));
  const conn = lines && depth >= 1 ? (g.last ? " l" : " t") : "";
  slots.push(el("span", { class: `wes-g own${conn}${box ? " has-box" : ""}` },
    box ? el("button", { type: "button", class: `wes-box ${box}`, tabindex: "-1", "aria-label": box === "open" ? t("Recolher", "Collapse") : t("Expandir", "Expand"),
                         onclick: (e: Event) => { e.stopPropagation(); toggle?.(); } }) : null));
  return el("span", { class: "wes-lead" }, ...slots);
}

// ------------------------------------------------------------------ the function

register({
  name: "ECST",
  title: ["Estatísticas econômicas mundiais", "World Economic Statistics"],
  aliases: ["WES"],
  usage: "ECST [<país>] [<conceito>] [SRC=<fonte>] [BD=AGE|REGION|INCOME|GENDER|EDUCATION] [TR=MOM|YOY|DIFF|ANN] [F=M|Q|A] [FROM=AAAA-MM TO=AAAA-MM] [CUSTOM|REPORTS]",
  examples: ["ECST", "ECST US SURVEYS.CONSUMER", "ECST US SURVEYS.CONSUMER FROM=2025-03 TO=2025-04", "ECST BR PRICES", "ECST DE KEY F=Q", "ECST US LABOR TR=YOY"],
  help: [
    "Estatísticas econômicas mundiais do PersonalBB: à esquerda, a árvore de conceitos do país (Indicadores-chave, Contas nacionais, Preços, Mercado de trabalho … Pesquisas/indicadores cíclicos › Confiança do consumidor …), com bandeira, campo do país, 1) Procurar e o filtro \"Buscar conceitos na árvore\" (Enter sem resultado busca no ECON); à direita, o conceito escolhido numa tabela em árvore: seções em ciano, séries em âmbar, \"*\" quando a unidade difere da primeira série (magnitude ou moeda diferente), ícone de gráfico, Ticker (ids nossos: FRED:, UMICH:, SGS:, IPEA:, OECD:, IMF:, WB:) e os períodos do mais recente ao mais antigo. Acima: Fonte, Transformação (valor, % no período, % em 12 meses, diferença, % anualizada), Período (mês/ano de–até) e Frequência (mensal, trimestral, anual; conversão pela média do período). Na pesquisa da Universidade de Michigan, as abas 11) Todos os entrevistados, 12) Por região, 13) Por idade, 14) Por faixa de renda, 15) Por gênero, 16) Por escolaridade; as parcelas de cada resposta abrem no ⊞ da variável. Rodapé: 2) Legenda (marcas, notas, fontes e licenças) e \"Maximizar gráfico\", que encaixa um gráfico das linhas selecionadas (Ctrl/Shift+clique para várias). Visões personalizadas: salve linhas escolhidas (botão direito ou Configurações) e abra-as juntas. Divulgações econômicas: o calendário do país, com o CAL a um clique. Fontes públicas e sem chave: FRED, Universidade de Michigan (Surveys of Consumers), BCB SGS, Ipeadata, OCDE, FMI WEO e Banco Mundial; valor ausente é \"—\" com o motivo, nunca zero.",
    "PersonalBB World Economic Statistics: at the left, the country's concept tree (Key Indicators, National Accounts, Prices, Labor Market … Surveys/Cyclical Indicators › Consumer Confidence …), with a flag, the country field, 1) Browse and the \"Find concepts from tree\" filter (Enter with no hit searches ECON); at the right, the chosen concept as a tree table: sections in cyan, series in amber, \"*\" when the unit differs from the first series (different magnitude or currency), a chart icon, the Ticker (our own ids: FRED:, UMICH:, SGS:, IPEA:, OECD:, IMF:, WB:) and the periods newest first. Above it: Source, Transformation (value, % period over period, % year over year, difference, annualised %), Range (month/year from–to) and Frequency (monthly, quarterly, annual; converted with the period average). For the University of Michigan survey, the tabs 11) All Respondents, 12) By Region, 13) By Age, 14) By Income Bracket, 15) By Gender, 16) By Education; each answer's shares open under the variable's ⊞. Footer: 2) Legend (marks, notes, sources and licences) and \"Maximize Chart\", which docks a chart of the selected rows (Ctrl/Shift+click for several). Custom Views: save chosen rows (right click or Settings) and open them together. Economic Reports: the country's release calendar, with CAL one click away. Public keyless sources: FRED, University of Michigan (Surveys of Consumers), BCB SGS, Ipeadata, OECD, IMF WEO and the World Bank; a missing value is \"—\" with its reason, never zero.",
  ],
  async render(v) {
    const L = lang();
    const K = keptOf(v.panelId);
    let prefs = prefsNow();

    // ---- countries (once per session), then the state from the tails
    if (!countries) {
      try {
        const d = await api<{ countries: Country[]; default: string }>("/api/econ/wes/countries", { signal: v.signal });
        countries = { list: d.countries ?? [], def: d.default ?? "US" };
      } catch (e) {
        return failWhole(v, e);
      }
    }
    const S = C.parseTails(v.ctx.tails, countryOf);
    const code = S.country ?? countryOf(load<string>(LAST, "")) ?? countries.def;
    const country = countries.list.find((c) => c.code === code) ?? countries.list[0];
    if (!country) return failWhole(v, new Error(t("Lista de países vazia", "Empty country list")));
    save(LAST, country.code);
    const go = (patch: Partial<C.WState>) => v.retail(C.buildTails({ ...S, country: country.code, ...patch }));

    // ---- crimson bar and folder tabs
    let exporter: (() => ExportData) | null = null;
    let shownId: string | null = null;  // the custom view on screen (set when the Custom Views tab renders)
    const setExport = (fn: () => ExportData) => { exporter = fn; v.setExport(fn); };
    const findIn = el("input", { class: "wes-find-in", type: "text", spellcheck: "false", autocomplete: "off", value: K.filter,
                                 placeholder: t("Buscar conceitos na árvore.", "Find concepts from tree."), "aria-label": t("Buscar conceitos na árvore", "Find concepts from tree") }) as HTMLInputElement;
    const settingsItems = (): MenuItem[] => [
      { label: t("Mostrar as parcelas das respostas (UMich)", "Show answer shares (UMich)"), checked: prefs.components, head: t("Tabela", "Table"),
        run: () => { setPrefs({ components: !prefs.components }); v.retail(v.ctx.tails); } },
      { label: t("Linhas-guia da árvore", "Tree guide lines"), checked: prefs.lines, run: () => { setPrefs({ lines: !prefs.lines }); prefs = prefsNow(); repaint(); } },
      { label: t("Expandir tudo", "Expand all"), run: () => table.expandAll(true) },
      { label: t("Recolher tudo", "Collapse all"), run: () => table.expandAll(false) },
      { label: t("Período: os mais recentes (padrão)", "Range: latest periods (default)"), disabled: !S.from && !S.to, run: () => go({ from: null, to: null }) },
      { label: t("Salvar linhas selecionadas como visão…", "Save selected rows as a custom view…"), sep: true, head: t("Visões personalizadas", "Custom Views"),
        disabled: !table.selection().length, run: () => saveView(table.selection()) },
      ...viewsNow().filter((w) => w.country === country.code).slice(0, 8).map((w): MenuItem => ({
        label: t(`Acrescentar à visão "${w.name}"`, `Add to view "${w.name}"`), disabled: !table.selection().length, run: () => addToView(w.id, table.selection()) })),
      { label: prefs.collapsed ? t("Mostrar a árvore de conceitos", "Show the concept tree") : t("Esconder a árvore de conceitos", "Hide the concept tree"), sep: true,
        run: () => setCollapsed(!prefs.collapsed) },
      { label: t("Restaurar padrões", "Restore defaults"), run: () => { save(PREFS, {}); kept.delete(v.panelId); v.retail([country.code]); } },
    ];
    const exportItems = (): MenuItem[] => [
      { label: "Excel (.csv)", disabled: !exporter || !v.exportCsv, run: () => v.exportCsv?.() },
      { label: t("Área de transferência (TSV)", "Clipboard (TSV)"), disabled: !exporter,
        run: () => exporter && navigator.clipboard?.writeText(toTsv(exporter())).then(() => toast(t("Tabela copiada (TSV)", "Table copied (TSV)")),
          () => toast(t("A área de transferência recusou a cópia", "The clipboard refused the copy"))) },
      { label: t("Copiar os tickers visíveis", "Copy the visible tickers"), disabled: !table.tickers().length,
        run: () => navigator.clipboard?.writeText(table.tickers().join("\n")).then(() => toast(t("Tickers copiados", "Tickers copied")), () => undefined) },
    ];
    const focusFind = () => {
      if (prefs.collapsed) setCollapsed(false);
      findIn.focus();
      findIn.select();
    };
    v.tool.replaceChildren(head(
      redBar({ acts: [actBtn(null, t("Buscar", "Search"), focusFind, { title: t("Buscar conceitos na árvore", "Find concepts in the tree") }),
                      menuAct(null, t("Configurações", "Settings"), settingsItems),
                      menuAct(null, t("Exportar", "Export"), exportItems, false)],
               right: [t("Estatísticas econômicas mundiais", "World Economic Statistics")] }),
      tabsRow([
        { label: t("Visões padrão", "Standard Views"), on: S.tab === "std", run: () => go({ tab: "std", view: null }) },
        { label: t("Visões personalizadas", "Custom Views"), on: S.tab === "custom", run: () => go({ tab: "custom" }) },
        { label: t("Divulgações econômicas", "Economic Reports"), on: S.tab === "reports", run: () => go({ tab: "reports", view: null }) },
      ])));

    // ---- the two panes
    const nav = el("div", { class: "wes-nav", role: "tree", tabindex: "0", "aria-label": t("Árvore de conceitos", "Concept tree") });
    const cField = el("input", { class: "wes-cfld", type: "text", spellcheck: "false", autocomplete: "off", value: tx(country.label),
                                 title: `${tx(country.label)} (${country.code})`, "aria-label": t("País", "Country") }) as HTMLInputElement;
    const browseBtn = el("button", { type: "button", class: "wes-browse", title: "1 <GO>", onclick: (e: Event) => browse(e.currentTarget as HTMLElement) },
      el("span", { class: "scr-n" }, "1)"), t("Procurar", "Browse"));
    const left = el("aside", { class: "wes-left" },
      el("div", { class: "wes-ctry" }, flag(country.code, tx(country.label)), cField,
        el("button", { type: "button", class: "wes-ccap", "aria-label": t("Escolher o país", "Pick the country"), onclick: () => browse(cField) }, chevron("wes-dd")),
        browseBtn),
      el("div", { class: "wes-find" }, lensIcon(), findIn),
      nav);
    const right = el("section", { class: "wes-right" });
    const handle = el("div", { class: "wes-split", title: t("Arraste para redimensionar", "Drag to resize") },
      el("button", { type: "button", class: "wes-coll", "aria-label": prefs.collapsed ? t("Mostrar a árvore", "Show the tree") : t("Esconder a árvore", "Hide the tree"),
                     onclick: () => setCollapsed(!prefs.collapsed) }, prefs.collapsed ? "»" : "«"));
    const root = el("div", { class: `wes${prefs.collapsed ? " collapsed" : ""}` }, left, handle, right);
    const table = makeTable(v, K, () => prefs, {
      openSeries: (r) => openSeries(r),
      contextItems: (rows) => rowMenu(rows),
    });
    root.style.setProperty("--wes-lw", `${prefs.lw}px`);
    v.body.replaceChildren(root);
    v.subtitle(country.code);

    function setCollapsed(on: boolean) {
      setPrefs({ collapsed: on });
      prefs = prefsNow();
      root.classList.toggle("collapsed", on);
      const b = handle.querySelector(".wes-coll") as HTMLElement;
      b.textContent = on ? "»" : "«";
      b.setAttribute("aria-label", on ? t("Mostrar a árvore", "Show the tree") : t("Esconder a árvore", "Hide the tree"));
    }
    // drag the splitter to resize the left pane (kept in the preferences)
    handle.addEventListener("pointerdown", (e: PointerEvent) => {
      if ((e.target as HTMLElement).closest(".wes-coll") || prefs.collapsed) return;
      e.preventDefault();
      const x0 = e.clientX, w0 = left.getBoundingClientRect().width;
      handle.setPointerCapture(e.pointerId);
      const move = (m: PointerEvent) => root.style.setProperty("--wes-lw", `${Math.round(Math.min(560, Math.max(180, w0 + m.clientX - x0)))}px`);
      const up = () => {
        handle.removeEventListener("pointermove", move);
        handle.removeEventListener("pointerup", up);
        setPrefs({ lw: Math.round(left.getBoundingClientRect().width) });
        prefs = prefsNow();
      };
      handle.addEventListener("pointermove", move);
      handle.addEventListener("pointerup", up);
    });

    // ---- country field: type a name or code (a menu of matches follows), ▾ / 1) Browse: every country by region
    const pickCountry = (c: Country) => {
      closeMenu();
      if (c.code !== country.code) v.retail(C.buildTails({ ...S, country: c.code, node: null, src: null, bd: null, from: null, to: null, view: null, tab: S.tab === "custom" ? "std" : S.tab }));
      else cField.value = tx(country.label);
    };
    const countryItems = (list: Country[], grouped: boolean): MenuItem[] => {
      let last = "";
      return list.map((c) => {
        const hd = grouped && c.region !== last ? tx(REGION[c.region] ?? [c.region, c.region]) : undefined;
        last = c.region;
        return { label: `${tx(c.label)} (${c.code})${c.curated ? " ★" : ""}`, checked: c.code === country.code, head: hd, run: () => pickCountry(c) };
      });
    };
    function browse(anchor: HTMLElement) {
      const list = [...countries!.list].sort((a, b) => a.region.localeCompare(b.region) || Number(b.curated) - Number(a.curated) || tx(a.label).localeCompare(tx(b.label)));
      openMenu(anchor, countryItems(list, true), { plain: true, cls: "fa-menu wes-cmenu" });
    }
    const matchesOf = (q: string) => {
      const w = C.norm(q);
      if (!w) return countries!.list;
      return countries!.list.filter((c) => c.code.toLowerCase() === w || c.iso3.toLowerCase() === w || C.norm(c.label[0]).includes(w) || C.norm(c.label[1]).includes(w));
    };
    cField.addEventListener("focus", () => cField.select());
    cField.addEventListener("input", () => {
      closeMenu();
      const hits = matchesOf(cField.value);
      if (hits.length) openMenu(cField, countryItems(hits.slice(0, 20), false), { plain: true, cls: "fa-menu wes-cmenu" });
    });
    cField.addEventListener("keydown", (e: KeyboardEvent) => {
      if (e.key === "Enter" && !e.defaultPrevented) {
        e.preventDefault();
        const hit = matchesOf(cField.value)[0];
        if (hit) pickCountry(hit);
      } else if (e.key === "Escape") {
        cField.value = tx(country.label);
        cField.blur();
      }
    });
    cField.addEventListener("blur", () => setTimeout(() => { if (document.activeElement !== cField) cField.value = tx(country.label); }, 200));

    // ---- number keys: 1) Browse, 2) Legend, 11)–17) breakdown tabs
    let bdKeys: Map<number, () => void> = new Map();
    numberKeys(v, (n) => {
      if (n === 1) { browse(cField); return true; }
      if (n === 2) { table.legend(); return true; }
      const f = bdKeys.get(n);
      if (f) { f(); return true; }
      return false;
    });

    // ---- the concept tree
    let tree: TreeAnswer | null = recall(trees, country.code);
    let nodes: C.CNode[] = [];
    let nodeId = S.node ?? "";
    const KEY = "key";
    const openSet = () => {
      let s = K.open.get(country.code);
      if (!s) {
        s = new Set(C.pathOf(nodes, nodeId).map((n) => n.id));
        K.open.set(country.code, s);
      }
      return s;
    };
    let navList: (C.NavRow | { id: string; depth: number; box: null; key: true })[] = [];
    const select = (id: string) => {
      K.focus = id;
      if (S.tab === "custom") return go({ tab: "std", view: null, node: id, src: null, bd: null });
      if (id === nodeId && S.tab === "std") return;
      go({ tab: "std", view: null, node: id, src: null, bd: null });
    };
    const toggleNav = (id: string) => {
      const s = openSet();
      if (s.has(id)) s.delete(id); else s.add(id);
      paintNav();
    };
    function paintNav() {
      if (S.tab === "custom") return paintViewList();
      const hasKey = nodes.some((n) => n.id === KEY) && !K.filter;
      const rows = C.navRows(nodes, openSet(), K.filter, new Set(K.filter ? [] : [KEY]));
      navList = [...(hasKey ? [{ id: KEY, depth: 0, box: null, key: true as const }] : []), ...rows];
      const gs = C.guides(rows);
      const focus = K.focus ?? nodeId;
      const kids: HTMLElement[] = [];
      if (hasKey) {
        const k = nodes.find((n) => n.id === KEY)!;
        kids.push(el("div", { class: `wes-nr wes-key${nodeId === KEY && S.tab === "std" ? " sel" : ""}${focus === KEY ? " focus" : ""}`, role: "treeitem", "aria-level": "1",
                              "aria-selected": String(nodeId === KEY), "data-id": KEY, onclick: () => select(KEY) },
          el("span", { class: "wes-lead" }, el("span", { class: "wes-g own" })), el("span", { class: "wes-nl" }, tx(k.label))));
      }
      rows.forEach((r, i) => {
        const n = r.node, on = r.id === nodeId && S.tab === "std";
        const tip = [tx(n.label), n.ticker, n.leaf ? null : t(`${n.count} séries`, `${n.count} series`), n.unavailable ? tx(n.unavailable) : null, n.note ? tx(n.note) : null].filter(Boolean).join(" · ");
        kids.push(el("div", { class: `wes-nr${n.depth === 0 ? " top" : ""}${n.leaf ? " leaf" : ""}${on ? " sel" : ""}${r.hit ? " hit" : ""}${focus === r.id ? " focus" : ""}${n.unavailable ? " unav" : ""}`,
                              role: "treeitem", "aria-level": String(r.depth + 1), "aria-expanded": r.box ? String(r.box === "open") : undefined,
                              "aria-selected": String(on), "data-id": r.id, title: tip, onclick: () => select(r.id) },
          lead(r.depth, gs[i], r.box, prefs.lines, () => toggleNav(r.id)),
          el("span", { class: "wes-nl" }, tx(n.label), n.leaf && n.ticker ? el("span", { class: "wes-ntk" }, n.ticker) : null)));
      });
      if (K.filter && !rows.length) kids.push(el("div", { class: "wes-nohit" }, t("Nada na árvore. Enter busca no ECON.", "Nothing in the tree. Enter searches ECON.")));
      nav.replaceChildren(...kids);
      nav.querySelector(".focus")?.scrollIntoView({ block: "nearest" });
    }
    nav.addEventListener("scroll", () => { K.navTop = nav.scrollTop; });
    nav.addEventListener("keydown", (e: KeyboardEvent) => {
      const cur = K.focus ?? nodeId;
      const act = C.treeKey(e.key, navList.map((r) => ({ id: r.id, depth: r.depth, box: r.box })), navList.some((r) => r.id === cur) ? cur : navList[0]?.id ?? "");
      if (!act) return;
      e.preventDefault();
      if (act.toggle) toggleNav(act.toggle);
      if (act.open) select(act.open);
      if (act.focus) { K.focus = act.focus; paintNav(); }
    });
    findIn.addEventListener("input", () => { K.filter = findIn.value; if (S.tab === "custom") paintViewList(); else paintNav(); });
    findIn.addEventListener("keydown", (e: KeyboardEvent) => {
      if (e.key === "Escape" && findIn.value) { e.preventDefault(); e.stopPropagation(); findIn.value = ""; K.filter = ""; paintNav(); return; }
      if (e.key === "ArrowDown") { e.preventDefault(); nav.focus(); return; }
      if (e.key !== "Enter") return;
      e.preventDefault();
      if (S.tab === "custom") return;
      const first = navList.find((r) => "hit" in r && r.hit);
      if (first) return select(first.id);
      if (C.norm(findIn.value).length >= 3) void searchEcon(findIn.value);
    });

    // ---- right pane
    if (!tree) {
      nav.replaceChildren(el("div", { class: "skeleton wes-sk" }, el("div"), el("div", { style: { width: "70%" } }), el("div", { style: { width: "80%" } })));
      right.replaceChildren(el("div", { class: "skeleton" }, el("div"), el("div", { style: { width: "80%" } })));
      try {
        tree = await api<TreeAnswer>(`/api/econ/wes/tree?${qs({ country: country.code })}`, { signal: v.signal, timeoutMs: 60_000 });
        remember(trees, country.code, tree, 12);
      } catch (e) {
        return failWhole(v, e);
      }
    }
    nodes = C.flattenTree(tree.tree);
    if (!nodeId || !nodes.some((n) => n.id === nodeId)) nodeId = tree.default_node || nodes[0]?.id || "";
    const found = nodes.find((n) => n.id === nodeId);
    paintNav();
    nav.scrollTop = K.navTop;
    nav.querySelector(".sel")?.scrollIntoView({ block: "nearest" });
    if (!found) {
      right.replaceChildren(el("div", { class: "empty" }, t("Árvore vazia para este país.", "Empty tree for this country.")));
      return;
    }
    const node: C.CNode = found;

    function repaint() { paintNav(); table.repaint(); }

    function openSeries(r: C.TRow) {
      if (!r.ticker) return;
      if (r.ticker.startsWith("UMICH:")) { table.chartRows([r.id]); return; }
      v.run(`SERIES ${r.ticker}`);
    }
    function rowMenu(rows: C.TRow[]): MenuItem[] {
      const series = rows.filter((r) => r.kind === "series");
      const one = series[0];
      const views = viewsNow().filter((w) => w.country === country.code);
      return [
        { label: t("Gráfico (encaixado)", "Chart (docked)"), disabled: !series.length, run: () => table.chartRows(series.map((r) => r.id)) },
        { label: one?.ticker && !one.ticker.startsWith("UMICH:") ? t(`Abrir ${one.ticker} no SERIES`, `Open ${one.ticker} in SERIES`) : t("Abrir no SERIES", "Open in SERIES"),
          disabled: !one?.ticker || one.ticker.startsWith("UMICH:"), run: () => v.run(`SERIES ${one!.ticker}`) },
        { label: t("Copiar ticker", "Copy ticker"), disabled: !one?.ticker, run: () => navigator.clipboard?.writeText(series.map((r) => r.ticker).filter(Boolean).join("\n")) },
        ...(S.tab === "custom" ? [{ label: t("Remover da visão", "Remove from view"), sep: true, disabled: !rows.length, run: () => removeFromView(rows.map((r) => r.id)) }] : [
          { label: t("Nova visão personalizada com a seleção…", "New custom view with the selection…"), sep: true, disabled: !rows.length, run: () => saveView(rows) },
          ...views.slice(0, 10).map((w): MenuItem => ({ label: t(`Acrescentar à visão "${w.name}"`, `Add to view "${w.name}"`), disabled: !rows.length, run: () => addToView(w.id, rows) })),
        ]),
      ];
    }

    // ---- custom views: saved selections of rows
    const itemsOf = (rows: C.TRow[]): C.CItem[] => {
      const all = table.rows(), out: C.CItem[] = [];
      const kids = C.childIndex(all);
      const add = (r: C.TRow) => {
        if (r.kind === "series") out.push({ node: nodeId, bd: S.bd ?? "all", src: S.src ?? "", row: r.id, label: r.label, ticker: r.ticker ?? null });
        else for (const k of kids.get(r.id) ?? []) add(k);
      };
      rows.forEach(add);
      return out;
    };
    function saveView(rows: C.TRow[]) {
      const items = itemsOf(rows);
      if (!items.length) return toast(t("Selecione linhas de séries primeiro (Ctrl/Shift+clique)", "Select series rows first (Ctrl/Shift+click)"));
      const name = el("input", { class: "field", value: `${country.code} ${tx(node.label)}`.slice(0, 40), "aria-label": t("Nome da visão", "View name") }) as HTMLInputElement;
      const dlg = docDialog(v, t("Nova visão personalizada", "New custom view"), [
        el("label", { class: "wes-dl" }, t("Nome", "Name")), name,
        el("p", { class: "wes-dn" }, t(`${items.length} série(s) de ${country.code}. As visões ficam neste computador.`, `${items.length} series of ${country.code}. Views are kept on this computer.`)),
      ], [
        { label: t("Cancelar", "Cancel"), run: () => undefined },
        { label: t("Salvar", "Save"), primary: true, run: () => {
          const nm = name.value.trim();
          if (!nm) { dlg.error(t("Dê um nome à visão", "Give the view a name")); return false; }
          const all = viewsNow();
          const id = C.viewId(nm, new Set(all.map((w) => w.id)));
          save(VIEWS, [...all, { id, name: nm, country: country.code, created: new Date().toISOString().slice(0, 10), items }]);
          toast(t(`Visão "${nm}" salva — aba Visões personalizadas`, `View "${nm}" saved — Custom Views tab`));
        } },
      ]);
      setTimeout(() => { name.focus(); name.select(); });
    }
    function addToView(id: string, rows: C.TRow[]) {
      const all = viewsNow(), w = all.find((x) => x.id === id);
      if (!w) return;
      const items = itemsOf(rows);
      save(VIEWS, all.map((x) => (x.id === id ? C.addItems(x, items) : x)));
      toast(t(`${items.length} série(s) em "${w.name}"`, `${items.length} series in "${w.name}"`));
    }
    function removeFromView(ids: string[]) {
      const all = viewsNow(), cur = all.find((x) => x.id === shownId);
      if (!cur) return;
      save(VIEWS, C.removeItems(all, cur.id, new Set(ids)));
      v.retail(v.ctx.tails);
    }
    function paintViewList() {
      const all = viewsNow().filter((w) => !K.filter || C.norm(w.name).includes(C.norm(K.filter)));
      const cur = all.find((w) => w.id === shownId);
      nav.replaceChildren(
        el("div", { class: "wes-nr top wes-vh" }, el("span", { class: "wes-nl" }, t("Visões personalizadas", "Custom Views"))),
        ...all.map((w) => el("div", { class: `wes-nr wes-vr${w === cur ? " sel" : ""}`, role: "treeitem", title: `${w.name} · ${w.items.length} · ${w.created}`,
                                      onclick: () => go({ tab: "custom", view: w.id, country: w.country }),
                                      oncontextmenu: (e: MouseEvent) => {
                                        e.preventDefault();
                                        openMenu(e.currentTarget as HTMLElement, [
                                          { label: t("Renomear…", "Rename…"), run: () => renameView(w) },
                                          { label: t("Excluir", "Delete"), run: () => { save(VIEWS, viewsNow().filter((x) => x.id !== w.id)); go({ tab: "custom", view: null }); } },
                                        ], { plain: true, cls: "fa-menu" });
                                      } },
          flag(w.country), el("span", { class: "wes-nl" }, w.name), el("span", { class: "wes-vn" }, String(w.items.length)))),
        ...(all.length ? [] : [el("div", { class: "wes-nohit" }, t("Nenhuma visão ainda. Em Visões padrão, selecione linhas (Ctrl/Shift+clique) e use o botão direito ou Configurações › Salvar.",
          "No views yet. In Standard Views, select rows (Ctrl/Shift+click) and use the right click or Settings › Save."))]),
      );
    }
    function renameView(w: C.CView) {
      const name = el("input", { class: "field", value: w.name }) as HTMLInputElement;
      docDialog(v, t("Renomear visão", "Rename view"), [name], [
        { label: t("Cancelar", "Cancel"), run: () => undefined },
        { label: t("Salvar", "Save"), primary: true, run: () => { save(VIEWS, viewsNow().map((x) => (x.id === w.id ? { ...x, name: name.value.trim() || x.name } : x))); paintViewList(); } },
      ]);
      setTimeout(() => name.focus());
    }

    // ---- ECON search when the tree has nothing
    async function searchEcon(q: string) {
      right.replaceChildren(el("div", { class: "skeleton" }, el("div"), el("div", { style: { width: "70%" } })));
      try {
        const d = await api<any>(`/api/econ/wes/search?${qs({ country: country.code, q })}`, { signal: v.signal, timeoutMs: 60_000 });
        const hits: any[] = d.results ?? [], econ: any[] = d.econ?.results ?? [];
        const line = (label: string, sub: string, tk: string | null, run: () => void) =>
          el("tr", { class: "go", onclick: run }, el("td", {}, label), el("td", { class: "wes-sub" }, sub), el("td", { class: "wes-tkc" }, tk ?? ""));
        right.replaceChildren(el("div", { class: "wes-search" },
          el("div", { class: "sect" }, t(`Resultados para "${q}"`, `Results for "${q}"`)),
          hits.length ? el("table", { class: "grid wes-sr" }, el("tbody", {}, ...hits.map((h) => line(tx(h.label), (h.path ?? []).map(tx).join(" › "), h.ticker, () => select(h.id))))) : null,
          econ.length ? el("div", { class: "sect" }, t("Busca do ECON (outras séries)", "ECON search (other series)")) : null,
          econ.length ? el("table", { class: "grid wes-sr" }, el("tbody", {}, ...econ.slice(0, 40).map((r) => line(r.name, [r.source, r.freq, r.unit].filter(Boolean).join(" · "), r.id, () => v.run(`SERIES ${r.id}`))))) : null,
          !hits.length && !econ.length ? el("div", { class: "empty" }, t("Nada encontrado.", "Nothing found.")) : null));
      } catch (e) {
        if ((e as Error)?.name !== "AbortError") right.replaceChildren(el("div", { class: "err" }, bilingual(String((e as Error)?.message ?? e))));
      }
    }

    // ---- the tab's right side
    if (S.tab === "reports") return renderReports(v, right, country);
    right.replaceChildren(table.el);
    const ctl = table.controls;

    if (S.tab === "custom") {
      const w = C.shownView(viewsNow(), S.view);
      shownId = w?.id ?? null;
      paintViewList();
      if (!w) {
        table.empty(t("Nenhuma visão personalizada. Em Visões padrão, selecione linhas e salve-as (botão direito ou Configurações).",
          "No custom views. In Standard Views, select rows and save them (right click or Settings)."));
        return;
      }
      fillControls(null, w);
      table.loading();
      const parts = await Promise.all(C.groupItems(w.items).map(async (g): Promise<C.TablePart> => {
        try {
          const d = await fetchTable({ country: w.country, node: g.node, source: g.src || undefined, breakdown: g.bd !== "all" ? g.bd : undefined });
          return { node: g.node, bd: g.bd, src: g.src, periods: d.periods, period_labels: d.period_labels, rows: d.rows };
        } catch (e) {
          if ((e as Error)?.name === "AbortError") throw e;
          return { node: g.node, bd: g.bd, src: g.src, periods: [], rows: [], error: bilingual(String((e as Error)?.message ?? e)) };
        }
      })).catch(() => null);
      if (!parts) return;
      const m = C.mergeTables(parts, w.items, L);
      table.paint({ key: `view:${w.id}`, periods: m.periods, labels: m.periods.map((p) => m.labels.get(p)!), rows: m.rows, title: w.name });
      v.status({ source: t("Visão personalizada", "Custom view") + ` · ${w.name}` });
      v.subtitle(`${w.country} · ${w.name}`);
      setExport(() => table.exportData(`ECST ${w.name}`));
      return;
    }

    // Standard Views: the node's table
    fillControls(null, null);
    if (node.unavailable && !node.count) {
      table.empty(`${tx(node.label)}: ${tx(node.unavailable)}`);
      return;
    }
    table.loading();
    let d: TableAnswer;
    try {
      d = await fetchTable({ country: country.code, node: nodeId, source: S.src ?? undefined, breakdown: S.bd ?? undefined, components: prefs.components ? undefined : "0" });
    } catch (e) {
      if ((e as Error)?.name === "AbortError") return;
      table.fail(e);
      v.status({ badge: "error", badgeText: t("erro", "error") });
      return;
    }
    fillControls(d, null);
    table.paint({ key: `${country.code}|${nodeId}|${d.breakdown}|${d.source.id}`, periods: d.periods, labels: d.period_labels, rows: d.rows, answer: d, title: tx(d.title) });
    const used = [...new Set(d.rows.map((r) => r.source).filter(Boolean) as string[])];
    v.status({ source: used.map((s) => tx(SRC_NAMES[s] ?? [s, s])).join(" · ") || tx(d.source.label), ingested: d.ingested_at ?? null,
               ...sourceBadge(d.fixture ? "FIXTURE" : used.join(","), d.ingested_at, 12 * 60, !!d.stale) });
    v.subtitle(`${country.code} · ${tx(node.label)}`);
    setExport(() => table.exportData(`ECST ${country.code} ${tx(node.label)}`));

    // ---- helpers bound to this render
    async function fetchTable(q: Record<string, string | undefined>): Promise<TableAnswer> {
      const path = `/api/econ/wes/table?${qs({ ...q, tr: S.tr ?? undefined, freq: S.freq ?? undefined, from: S.from ?? undefined, to: S.to ?? undefined })}`;
      const hit = recall(tables, path);
      if (hit) return hit;
      const ans = await api<TableAnswer>(path, { signal: v.signal, timeoutMs: 150_000 });
      remember(tables, path, ans);
      return ans;
    }

    /** Source / Transformation at the left, Range / Frequency at the right; the breakdown tabs under them. */
    function fillControls(d: TableAnswer | null, view: C.CView | null) {
      const freq = (d?.frequency.id ?? S.freq ?? "M") as C.Freq;
      const tr = d?.transformation.id ?? S.tr ?? "value";
      const srcId = d?.source.id ?? S.src ?? node.defaultSource ?? "all";
      const srcLabel = view ? t("Várias (visão)", "Mixed (view)") : tx(d?.source.label ?? SRC_NAMES[srcId] ?? [srcId, srcId]);
      const srcs = d?.sources ?? node.sources.map((id) => ({ id, label: SRC_NAMES[id] ?? [id, id] as L2 }));
      const srcPick = pickField(srcLabel, () => [
        ...(srcs.length > 1 ? [{ label: tx(SRC_NAMES.all), checked: srcId === "all", run: () => go({ src: "all", bd: null }) }] : []),
        ...srcs.map((s) => ({ label: tx(s.label), checked: s.id === srcId, run: () => go({ src: s.id, bd: s.id === "umich" ? S.bd : null }) })),
      ], "wes-src");
      if (view) srcPick.setAttribute("disabled", "");
      const trs = d?.transformations ?? ["value", "mom", "yoy", "diff", "ann"].map((id) => ({ id, label: ["", ""] as L2 }));
      const trPick = pickField(trLabel(tr, freq, d?.transformation.adjustment), () => trs.map((x) => ({
        label: `${trLabel(x.id, freq, d?.transformation.adjustment)}${tx(x.label) ? ` — ${tx(x.label)}` : ""}`, checked: x.id === tr, run: () => go({ tr: x.id as C.Tr }) })), "wes-tr");
      // range: month (quarter) picker + year field, twice
      const from = d?.from ?? S.from, to = d?.to ?? S.to;
      const end = (which: "from" | "to") => {
        const p = which === "from" ? from : to;
        const parts = p ? C.partsAt(p, freq, which === "to") : null;
        const set = (y: number, s: number) => {
          const other = which === "from" ? to : from;
          const np = C.periodOf(freq, y, s);
          const [a, b] = other ? (which === "from" ? C.orderRange(np, other) : C.orderRange(other, np)) : [np, np];
          go(which === "from" ? { from: a, to: other ? b : null } : { from: other ? a : null, to: b });
        };
        const subs = C.subOptions(freq, L);
        const sub = subs.length ? pickField(parts ? subs.find(([n]) => n === parts.s)?.[1] ?? "—" : "—",
          () => subs.map(([n, lbl]) => ({ label: lbl, checked: parts?.s === n, run: () => set(parts?.y ?? new Date().getFullYear(), n) })), "wes-mon") : null;
        const yr = el("input", { class: "wes-yr", type: "text", inputmode: "numeric", maxlength: "4", value: parts ? String(parts.y) : "", "aria-label": which === "from" ? t("Ano inicial", "From year") : t("Ano final", "To year") }) as HTMLInputElement;
        const apply = () => {
          const y = Number(yr.value);
          if (!/^\d{4}$/.test(yr.value) || y < 1900 || y > 2100) { yr.classList.add("bad"); return; }
          yr.classList.remove("bad");
          if (y !== parts?.y) set(y, parts?.s ?? (which === "from" ? 1 : freq === "Q" ? 4 : 12));
        };
        yr.addEventListener("keydown", (e: KeyboardEvent) => { if (e.key === "Enter") { e.preventDefault(); apply(); } });
        yr.addEventListener("change", apply);
        return [sub, yr];
      };
      const freqs = d?.frequencies ?? (["M", "Q", "A"] as const).map((id) => ({ id, label: FREQ_NAME[id] }));
      const freqBtn = el("button", { type: "button", class: "wes-freq", "aria-haspopup": "menu",
        onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, freqs.map((f) => ({ label: tx(f.label), checked: f.id === freq, run: () => go({ freq: f.id as C.Freq, from: null, to: null }) })), { plain: true, cls: "fa-menu", alignRight: true }) },
        tx(FREQ_NAME[freq] ?? [freq, freq]), chevron("wes-dd"));
      ctl.replaceChildren(
        el("div", { class: "wes-cl" },
          el("div", { class: "wes-crow" }, el("span", { class: "wes-lbl" }, t("Fonte", "Source")), srcPick),
          el("div", { class: "wes-crow" }, el("span", { class: "wes-lbl" }, t("Transformação", "Transformation")), trPick)),
        el("div", { class: "wes-cr" },
          el("div", { class: "wes-crow" }, el("span", { class: "wes-lbl" }, t("Período", "Range")), ...end("from"), el("span", { class: "wes-dash" }, "-"), ...end("to")),
          el("div", { class: "wes-crow" }, el("span", { class: "wes-lbl" }, t("Frequência", "Frequency")), freqBtn)));
      // breakdown tabs (University of Michigan nodes)
      const bds = d?.breakdowns ?? (node.breakdowns ? tree!.breakdowns ?? [] : []);
      bdKeys = new Map();
      if (view || bds.length < 2) { table.setTabs(null); return; }
      const bdNow = d?.breakdown ?? S.bd ?? "all";
      const specs: TabSpec[] = bds.map((b, i) => {
        const run = () => { if (b.id !== bdNow) go({ bd: b.id === "all" ? null : b.id, src: "umich" }); };
        bdKeys.set(11 + i, run);
        return { n: 11 + i, label: tx(b.label), on: b.id === bdNow, run };
      });
      const party = country.code === "US" ? nodes.find((n) => n.unavailable && /party/.test(n.id) && nodeId.startsWith(n.parent ?? "\u0000")) : undefined;
      if (party) specs.push({ n: 11 + bds.length, label: tx(party.label), on: false, run: () => undefined, disabled: true });
      const row = tabsRow(specs);
      if (party) row.lastElementChild?.setAttribute("title", tx(party.unavailable));
      table.setTabs(row);
    }
  },
});

/** The whole panel failed before the panes exist (country list or tree). */
function failWhole(v: View, e: unknown) {
  if ((e as Error)?.name === "AbortError") return;
  const msg = bilingual(String((e as Error)?.message ?? e));
  v.body.replaceChildren(el("div", { class: "err", role: "alert" }, el("strong", {}, t("Falha ao consultar o worker (ECST)", "Request to the worker failed (ECST)")),
    el("div", {}, msg), el("div", { style: { marginTop: "8px" } }, el("button", { type: "button", class: "btn sm primary", onclick: () => (v.reload ? v.reload() : v.retail(v.ctx.tails)) }, t("Tentar de novo", "Retry")))));
  v.status({ badge: "error", badgeText: t("erro", "error") });
}

// ------------------------------------------------------------------ the tree table (right pane)

const TK = 150; // Ticker column width
interface Model { key: string; periods: string[]; labels: L2[]; rows: C.TRow[]; answer?: TableAnswer; title: string }

function makeTable(v: View, K: Kept, prefs: () => Prefs, o: { openSeries: (r: C.TRow) => void; contextItems: (rows: C.TRow[]) => MenuItem[] }) {
  const controls = el("div", { class: "wes-ctl" });
  const tabsHost = el("div", { class: "wes-bd" });
  const errs = el("div", { class: "wes-errs", hidden: true });
  const wrap = el("div", { class: "wes-wrap", tabindex: "0", role: "grid", "aria-label": t("Tabela", "Table") });
  const legendBox = el("div", { class: "wes-legend", hidden: true, role: "dialog", "aria-label": t("Legenda", "Legend") });
  const legendBtn = el("button", { type: "button", class: "wes-lgb", title: "2 <GO>", onclick: () => legend() }, el("span", { class: "scr-n" }, "2)"), t("Legenda", "Legend"));
  const foot = el("div", { class: "wes-foot" },
    el("span", { class: "wes-mag" }, el("b", {}, "*"), " ", t("Magnitude ou moeda diferente", "Different magnitude or currency")), legendBtn);
  const chartHead = el("div", { class: "wes-chh" });
  const chartHost = el("div", { class: "wes-chb" });
  const chartBox = el("div", { class: "wes-chart", hidden: !K.chart }, chartHead, chartHost);
  const maxLbl = el("span", {}, "");
  const maxIco = el("span", { class: "wes-maxi", "aria-hidden": "true" }, icon("M2 7 6 3l4 4M2 11l4-4 4 4", "wes-maxs", 12, 12));
  const maxBar = el("button", { type: "button", class: "wes-max", onclick: () => setChart(!K.chart) }, maxLbl, maxIco);
  const root = el("div", { class: "wes-rp" }, controls, tabsHost, errs, wrap, foot, legendBox, chartBox, maxBar);
  let model: Model | null = null;
  let vis: C.TRow[] = [];
  let anchor: string | null = null;
  let chart: IChartApi | null = null;
  let lines: ISeriesApi<"Line">[] = [];
  const parts: [ISeriesApi<"Line">, string][] = [];
  let chartToken = 0;

  const paintMax = () => {
    maxLbl.textContent = K.chart ? t("Minimizar gráfico", "Minimize Chart") : t("Maximizar gráfico", "Maximize Chart");
    maxIco.className = `wes-maxi${K.chart ? " down" : ""}`;
    maxBar.setAttribute("aria-expanded", String(K.chart));
  };
  paintMax();
  function setChart(on: boolean) {
    K.chart = on;
    chartBox.hidden = !on;
    paintMax();
    if (on) void drawChart();
  }

  const budget = () => {
    const rowH = parseFloat(getComputedStyle(wrap).getPropertyValue("--h-row")) || 20;
    const h = wrap.clientHeight || 600;
    return Math.max(8, Math.floor(h / rowH) - 2);
  };
  const openOf = (m: Model) => {
    let s = K.tOpen.get(m.key);
    if (!s) K.tOpen.set(m.key, (s = C.autoOpen(m.rows, budget())));
    return s;
  };

  function paint(m: Model) {
    model = m;
    const known = new Set(m.rows.map((r) => r.id));
    for (const id of [...K.sel]) if (!known.has(id)) K.sel.delete(id);
    errs.hidden = true;
    const e = m.answer?.errors ?? {};
    const keys = Object.keys(e);
    if (keys.length) {
      errs.hidden = false;
      errs.replaceChildren(...keys.map((k) => el("div", {}, el("b", {}, `${tx(SRC_NAMES[k] ?? [k, k])}: `), bilingual(e[k]))));
    }
    draw();
    wrap.scrollTop = K.scroll.get(m.key) ?? 0;
    if (K.chart) void drawChart();
  }

  function draw() {
    if (!model) return;
    const m = model, L = lang();
    const open = openOf(m);
    vis = C.visibleRows(m.rows, open);
    const gs = C.guides(vis);
    const kids = C.childIndex(m.rows);
    const counted = C.countedSections(m.rows);
    const n = m.periods.length;
    const per = n <= 4 ? 118 : 86, mk = 12, ic = 22, tk = TK;
    const avail = wrap.clientWidth || 900;
    const lab = Math.max(300, Math.min(1100, avail - mk - ic - tk - n * per - 2));
    const tbl = el("table", { class: "wes-tbl" });
    tbl.style.setProperty("--wl", `${lab}px`);
    tbl.style.width = `${lab + mk + ic + tk + n * per}px`;
    tbl.append(el("colgroup", {}, el("col", { style: { width: `${lab}px` } }), el("col", { style: { width: `${mk}px` } }), el("col", { style: { width: `${ic}px` } }),
      el("col", { style: { width: `${tk}px` } }), ...m.periods.map(() => el("col", { style: { width: `${per}px` } }))));
    tbl.append(el("thead", {}, el("tr", {}, el("th", { class: "lab" }), el("th", { class: "mk" }), el("th", { class: "ic" }), el("th", { class: "tk" }, "Ticker"),
      ...m.labels.map((l, i) => el("th", { class: "n", title: m.periods[i] }, C.pick(l, L))))));
    const body = el("tbody", {});
    vis.forEach((r, i) => {
      const has = (kids.get(r.id) ?? []).length > 0;
      const box = has ? (open.has(r.id) ? "open" : "closed") : null;
      const sec = r.kind === "section";
      const label = `${tx(r.label)}${sec && counted.has(r.id) && r.count ? ` (${r.count})` : ""}`;
      const tip = sec ? [label, r.unavailable ? tx(r.unavailable) : null, r.note ? tx(r.note) : null].filter(Boolean).join(" · ")
        : [tx(r.label), r.ticker, r.unit ? tx(r.unit) : null, r.freq_native && r.freq_native !== r.freq ? t(`nativa ${r.freq_native}`, `native ${r.freq_native}`) : null,
           r.sa ? t("com ajuste sazonal", "seasonally adjusted") : null, r.last ? t(`último ${r.last}`, `last ${r.last}`) : null, r.note ? tx(r.note) : null, r.error].filter(Boolean).join(" · ");
      const cells: HTMLElement[] = [
        el("td", { class: "lab", title: tip }, el("div", { class: "wes-lc" }, lead(r.depth, gs[i], box, prefs().lines, () => toggle(r.id)),
          el("span", { class: "wes-lt" }, label),
          sec && r.unavailable ? el("span", { class: "wes-un" }, tx(r.unavailable)) : null,
          r.error ? el("span", { class: "wes-er", title: r.error }, "!") : null)),
        el("td", { class: "mk" }, C.magnitudeMark(r)),
        el("td", { class: "ic" }, !sec && r.ticker ? el("button", { type: "button", class: "wes-cib", tabindex: "-1", title: t("Gráfico", "Chart"),
          onclick: (e: Event) => { e.stopPropagation(); chartRows([r.id]); } }, chartIcon()) : null),
        el("td", { class: "tk", title: r.ticker ?? "" }, r.ticker ?? ""),
        ...m.periods.map((_, j) => {
          if (sec) return el("td", { class: "n" });
          const c = C.cell(r, j, L);
          return el("td", { class: `n ${c.cls}`.trim(), title: c.title ?? undefined }, c.text);
        }),
      ];
      const gap = sec && r.depth === 0 && i > 0 && vis[i - 1].depth >= 2;
      body.append(el("tr", { class: `${sec ? "sec" : "ser"}${r.component ? " comp" : ""}${K.sel.has(r.id) ? " sel" : ""}${gap ? " gap" : ""}`, "data-id": r.id,
                             "aria-expanded": box ? String(box === "open") : undefined }, ...cells));
    });
    if (!vis.length) body.append(el("tr", {}, el("td", { colspan: String(4 + n), class: "wes-none" }, t("Sem linhas.", "No rows."))));
    tbl.append(body);
    wrap.replaceChildren(tbl);
  }

  function toggle(id: string) {
    if (!model) return;
    const s = openOf(model);
    if (s.has(id)) s.delete(id); else s.add(id);
    const top = wrap.scrollTop;
    draw();
    wrap.scrollTop = top;
  }
  function expandAll(on: boolean) {
    if (!model) return;
    K.tOpen.set(model.key, on ? new Set(C.expandable(model.rows)) : new Set());
    draw();
  }
  const rowOf = (id: string | null | undefined) => (id ? model?.rows.find((r) => r.id === id) ?? null : null);
  function pick(id: string, e: MouseEvent | KeyboardEvent | null) {
    if (e && (e.ctrlKey || e.metaKey)) { if (K.sel.has(id)) K.sel.delete(id); else K.sel.add(id); anchor = id; }
    else if (e && e.shiftKey && anchor) {
      const a = vis.findIndex((r) => r.id === anchor), b = vis.findIndex((r) => r.id === id);
      if (a >= 0 && b >= 0) { K.sel = new Set(vis.slice(Math.min(a, b), Math.max(a, b) + 1).map((r) => r.id)); }
    } else { K.sel = new Set([id]); anchor = id; }
    wrap.querySelectorAll("tr.sel").forEach((tr) => tr.classList.remove("sel"));
    for (const s of K.sel) wrap.querySelector(`tr[data-id="${CSS.escape(s)}"]`)?.classList.add("sel");
    if (K.chart) void drawChart();
  }
  wrap.addEventListener("click", (e: MouseEvent) => {
    const tr = (e.target as HTMLElement).closest("tr[data-id]") as HTMLElement | null;
    if (tr) pick(tr.dataset.id!, e);
  });
  wrap.addEventListener("dblclick", (e: MouseEvent) => {
    const r = rowOf(((e.target as HTMLElement).closest("tr[data-id]") as HTMLElement | null)?.dataset.id);
    if (!r) return;
    if (r.kind === "section") toggle(r.id); else o.openSeries(r);
  });
  wrap.addEventListener("contextmenu", (e: MouseEvent) => {
    const tr = (e.target as HTMLElement).closest("tr[data-id]") as HTMLElement | null;
    if (!tr) return;
    e.preventDefault();
    if (!K.sel.has(tr.dataset.id!)) pick(tr.dataset.id!, null);
    openMenu(tr.querySelector("td.lab") as HTMLElement ?? tr, o.contextItems(selection()), { plain: true, cls: "fa-menu" });
  });
  wrap.addEventListener("scroll", () => { if (model) K.scroll.set(model.key, wrap.scrollTop); });
  wrap.addEventListener("keydown", (e: KeyboardEvent) => {
    if (!model || !vis.length) return;
    const cur = anchor && vis.some((r) => r.id === anchor) ? anchor : vis[0].id;
    const kids = C.childIndex(model.rows), open = openOf(model);
    const rows = vis.map((r) => ({ id: r.id, depth: r.depth, box: (kids.get(r.id) ?? []).length ? (open.has(r.id) ? "open" as const : "closed" as const) : null }));
    const act = C.treeKey(e.key === "Enter" ? "Enter" : e.key, rows, cur);
    if (!act) return;
    e.preventDefault();
    if (act.toggle) toggle(act.toggle);
    if (act.focus) { pick(act.focus, e.shiftKey ? e : null); wrap.querySelector(`tr[data-id="${CSS.escape(act.focus)}"]`)?.scrollIntoView({ block: "nearest" }); }
    if (act.open) { const r = rowOf(act.open); if (r?.kind === "series") o.openSeries(r); else if (r) toggle(r.id); }
  });
  // the label column follows the pane's width
  const ro = new ResizeObserver(() => {
    const tbl = wrap.querySelector("table.wes-tbl") as HTMLElement | null;
    if (!tbl || !model) return;
    const n = model.periods.length, per = n <= 4 ? 118 : 86;
    const lab = Math.max(300, Math.min(1100, wrap.clientWidth - 12 - 22 - TK - n * per - 2));
    tbl.style.setProperty("--wl", `${lab}px`);
    (tbl.querySelector("col") as HTMLElement).style.width = `${lab}px`;
    tbl.style.width = `${lab + 12 + 22 + TK + n * per}px`;
  });
  ro.observe(wrap);
  v.onDispose(() => ro.disconnect());

  function selection(): C.TRow[] {
    return model ? model.rows.filter((r) => K.sel.has(r.id)) : [];
  }

  // ---- legend popover (2) Legend)
  function legend() {
    if (!legendBox.hidden) { legendBox.hidden = true; K.legend = false; return; }
    const a = model?.answer;
    const marks = a?.legend ?? [{ mark: "*", label: ["Unidade ou escala diferente da primeira série da tabela", "Different magnitude or unit than the table's first series"] as L2 }];
    legendBox.replaceChildren(
      el("div", { class: "wes-lgh" }, el("span", {}, t("Legenda", "Legend")), el("button", { type: "button", class: "wes-lgx", "aria-label": t("Fechar", "Close"), onclick: () => legend() }, "×")),
      el("table", { class: "wes-lgt" }, el("tbody", {}, ...marks.map((m) => el("tr", {},
        el("td", { class: `wes-lgm ${/^[a-z]+$/.test(m.mark) ? m.mark : ""}`.trim() }, /^[a-z]+$/.test(m.mark) ? C.fmtNum(1, 1, lang()) : m.mark), el("td", {}, tx(m.label)))))),
      ...(a?.notes?.length ? [el("div", { class: "wes-lgn" }, ...a.notes.map((n) => el("p", {}, tx(n))))] : []),
      el("p", { class: "wes-lgc" }, t("Calculado pelo PersonalBB com dados das fontes citadas.", "Computed by PersonalBB using data from the sources named above.")));
    legendBox.hidden = false;
    K.legend = true;
  }

  // ---- docked chart of the selected rows ("Maximize Chart")
  function chartRows(ids: string[]) {
    K.sel = new Set(ids);
    wrap.querySelectorAll("tr.sel").forEach((tr) => tr.classList.remove("sel"));
    for (const s of ids) wrap.querySelector(`tr[data-id="${CSS.escape(s)}"]`)?.classList.add("sel");
    setChart(true);
  }
  async function drawChart() {
    if (!model) return;
    const me = ++chartToken;
    const series = selection().filter((r) => r.kind === "series" && r.ticker);
    const rows = (series.length ? series : vis.filter((r) => r.kind === "series" && r.ticker && r.values.some((x) => x != null)).slice(0, 1)).slice(0, 6);
    if (!rows.length) { chartHead.replaceChildren(el("span", { class: "wes-chn" }, t("Selecione uma série para o gráfico.", "Select a series to chart."))); return; }
    chartHead.replaceChildren(el("span", { class: "wes-chn" }, t("Carregando…", "Loading…")));
    const tr = (model.answer?.transformation.id ?? "value") as C.Tr;
    const freqT = model.answer?.frequency.id ?? "M";
    const got = await Promise.all(rows.map(async (r) => {
      try {
        const tk = r.ticker!;
        const d = tk.startsWith("UMICH:")
          ? await api<any>(`/api/econ/wes/series?${qs({ ticker: tk, years: 15, freq: freqT })}`, { signal: v.signal, timeoutMs: 90_000 })
          : await api<any>(`/api/series/${encodeURIComponent(tk)}?${qs({ years: 15 })}`, { signal: v.signal, timeoutMs: 90_000 });
        if (d?.error && !(d.obs ?? []).length) return { r, obs: [] as C.Obs[], err: bilingual(String(d.error)) };
        return { r, obs: C.transform((d.obs ?? []) as C.Obs[], tr, r.chg, d.freq ?? r.freq_native ?? r.freq), err: null as string | null };
      } catch (e) {
        return { r, obs: [] as C.Obs[], err: (e as Error)?.name === "AbortError" ? null : bilingual(String((e as Error)?.message ?? e)) };
      }
    }));
    if (me !== chartToken || !chartHost.isConnected) return;
    if (!chart) { chart = makeChart(v, chartHost); themeChart(v, chart, parts); }
    for (const s of lines) { try { chart.removeSeries(s); } catch { /* gone */ } }
    lines = [];
    parts.length = 0;
    const L = lang();
    const legendItems: HTMLElement[] = [];
    got.forEach((g, i) => {
      const color = `--series-${(i % 8) + 1}`;
      const pts = g.obs.filter((x) => x.value != null).map((x) => ({ time: x.date.slice(0, 10) as Time, value: x.value as number }));
      const dedup = pts.filter((p, k) => k === 0 || p.time !== pts[k - 1].time);
      const s = chart!.addSeries(LineSeries, { color: tok(color), lineWidth: 2, priceLineVisible: false, lastValueVisible: true, title: "" });
      s.setData(dedup);
      lines.push(s);
      parts.push([s, color]);
      const last = dedup[dedup.length - 1];
      legendItems.push(el("span", { class: "wes-chl", title: g.err ?? g.r.ticker ?? "" },
        el("i", { class: "wes-sw", style: { background: `var(${color})` } }), tx(g.r.label), g.r.ticker ? el("span", { class: "wes-chk" }, g.r.ticker) : null,
        el("span", { class: "wes-chv" }, g.err ? `— ${g.err}` : last ? `${C.fmtNum(last.value, g.r.decimals, L)} (${last.time})` : "—")));
    });
    chart.timeScale().fitContent();
    chartHead.replaceChildren(...legendItems,
      el("span", { class: "wes-chn" }, `${trLabel(tr, "M")} · ${t("série nativa, 15 anos", "native series, 15 years")}`));
  }

  return {
    el: root, controls,
    setTabs(row: HTMLElement | null) {
      if (!row) { tabsHost.replaceChildren(); tabsHost.hidden = true; return; }
      tabsHost.hidden = false;
      const scroll = (dx: number) => row.scrollBy({ left: dx, behavior: "smooth" });
      const all = [...row.querySelectorAll<HTMLButtonElement>("button")];
      tabsHost.replaceChildren(
        el("button", { type: "button", class: "wes-bdx", "aria-label": t("Abas anteriores", "Previous tabs"), onclick: () => scroll(-180) }, "◂"),
        row,
        el("button", { type: "button", class: "wes-bdx", "aria-label": t("Todas as abas", "All tabs"),
          onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, all.map((b) => ({ label: b.textContent ?? "", checked: b.classList.contains("on"), disabled: b.disabled, run: () => b.click() })), { plain: true, cls: "fa-menu", alignRight: true }) }, "▾"),
        el("button", { type: "button", class: "wes-bdx", "aria-label": t("Próximas abas", "Next tabs"), onclick: () => scroll(180) }, "▸"));
    },
    paint, repaint: () => draw(), expandAll, chartRows, legend,
    selection, rows: () => model?.rows ?? [],
    tickers: () => vis.filter((r) => r.ticker).map((r) => r.ticker!) ,
    loading() {
      wrap.replaceChildren(el("div", { class: "skeleton wes-sk" }, el("div"), el("div", { style: { width: "80%" } }), el("div", { style: { width: "60%" } })));
      const timer = setTimeout(() => wrap.querySelector(".skeleton")?.append(el("div", { class: "slow" },
        t("Ainda carregando… (FRED / Universidade de Michigan / OCDE / FMI; a primeira consulta de cada fonte demora mais)",
          "Still loading… (FRED / University of Michigan / OECD / IMF; the first query of each source takes longer)"))), 3000);
      v.onDispose(() => clearTimeout(timer));
    },
    empty(text: string) { wrap.replaceChildren(el("div", { class: "empty" }, text)); },
    fail(e: unknown) {
      wrap.replaceChildren(el("div", { class: "err", role: "alert" }, el("strong", {}, t("Falha ao montar a tabela", "The table failed")),
        el("div", {}, bilingual(String((e as Error)?.message ?? e))),
        el("div", { style: { marginTop: "8px" } }, el("button", { type: "button", class: "btn sm primary", onclick: () => (v.reload ? v.reload() : v.retail(v.ctx.tails)) }, t("Tentar de novo", "Retry")))));
    },
    exportData(name: string): ExportData {
      const m = model, L = lang();
      if (!m) return { name, header: [], rows: [] };
      return {
        name,
        header: [t("Conceito", "Concept"), "*", "Ticker", t("Unidade", "Unit"), ...m.labels.map((l) => C.pick(l, L))],
        rows: vis.map((r) => [`${"  ".repeat(r.depth)}${tx(r.label)}`, C.magnitudeMark(r), r.ticker ?? "", r.unit ? tx(r.unit) : "",
          ...m.periods.map((_, j) => (r.kind === "section" ? null : r.values[j] ?? null))]),
      };
    },
  };
}

// ------------------------------------------------------------------ Economic Reports: the country's calendar

async function renderReports(v: View, right: HTMLElement, country: Country) {
  const L = lang();
  const cc = country.code;
  const calCmd = `CAL ${cc}`;
  const openCal = () => (v.newTab ? v.newTab({ fn: "CAL", tails: [cc] }) : v.run(calCmd));
  const list = el("div", { class: "wes-cal" }, el("div", { class: "skeleton" }, el("div"), el("div", { style: { width: "80%" } })));
  right.replaceChildren(el("div", { class: "wes-rp" },
    el("div", { class: "wes-ctl wes-calh" },
      el("div", { class: "wes-crow" }, flag(cc), el("span", { class: "wes-calt" }, `${tx(country.label)} — ${t("divulgações econômicas", "economic releases")}`),
        el("span", { class: "wes-calw" }, t("14 dias para trás, 28 à frente", "past 14 days, next 28"))),
      el("div", { class: "wes-crow" }, el("button", { type: "button", class: "mn scr-bl", onclick: openCal, title: t("Abrir o calendário completo numa aba nova", "Open the full calendar in a new tab") }, calCmd))),
    list));
  const day = 86400000, now = Date.now();
  const iso = (x: number) => new Date(x).toISOString().slice(0, 10);
  try {
    const d = await api<any>(`/api/calendar?${qs({ region: "GLOBAL", countries: cc, feeds: 1, from: iso(now - 14 * day), to: iso(now + 28 * day) })}`, { signal: v.signal, timeoutMs: 90_000 });
    const rows = C.calRows((d.events ?? []) as C.CalEvent[], now);
    const tz = settings.tz || undefined;
    const fmtD = new Intl.DateTimeFormat(L === "en" ? "en-US" : "pt-BR", { timeZone: tz, month: "2-digit", day: "2-digit" });
    const fmtT = new Intl.DateTimeFormat(L === "en" ? "en-US" : "pt-BR", { timeZone: tz, hour: "2-digit", minute: "2-digit", hour12: false });
    const bars = (n: number) => el("span", { class: "wes-rel", title: t(`Relevância ${n} de 4`, `Relevance ${n} of 4`) }, ...[1, 2, 3, 4].map((k) => el("i", { class: k <= n ? "on" : "" })));
    const tbl = el("table", { class: "grid wes-calg" },
      el("thead", {}, el("tr", {}, ...[t("Data", "Date"), t("Hora", "Time"), "R", t("Evento", "Event"), t("Período", "Period"), t("Atual", "Actual"), t("Consenso", "Survey"), t("Anterior", "Prior"), t("Fonte", "Source")]
        .map((h, i) => el("th", { class: i >= 5 && i <= 7 ? "n" : "" }, h)))),
      el("tbody", {}, ...rows.map((r) => {
        const e = r.e, at = e.at ? new Date(e.at) : null;
        const rel = e.relevance ?? (e.importance != null ? Math.min(4, e.importance + 1) : 1);
        return el("tr", { class: `go${r.past ? " past" : ""}${r.next ? " next" : ""}`, title: t("Abrir o CAL do país", "Open the country's CAL"), onclick: openCal },
          el("td", {}, at ? fmtD.format(at) : e.date.slice(5)),
          el("td", {}, at && e.time_known !== false ? fmtT.format(at) : "—"),
          el("td", {}, bars(rel)),
          el("td", { class: "wes-calev" }, tx(e.title as L2)),
          el("td", {}, e.period ?? e.ref ?? ""),
          el("td", { class: "n wes-act" }, C.calVal(e.actual, L) || "—"),
          el("td", { class: "n" }, C.calVal(e.consensus, L) || "—"),
          el("td", { class: "n" }, C.calVal(e.prior, L) || "—"),
          el("td", { class: "muted" }, e.source ?? ""));
      })));
    list.replaceChildren(rows.length ? tbl : el("div", { class: "empty" }, t(`Nenhuma divulgação de ${cc} no período nas fontes do calendário.`, `No ${cc} releases in the period in the calendar sources.`)));
    list.querySelector("tr.next")?.scrollIntoView({ block: "center" });
    v.status({ source: Object.keys(d.sources ?? {}).join(" · ") || "CAL", ingested: null });
    v.setExport(() => ({ name: `ECST ${cc} reports`, header: ["date", "time", "event", "period", "actual", "survey", "prior", "source"],
      rows: rows.map((r) => [r.e.date, r.e.at ?? "", tx(r.e.title as L2), r.e.period ?? r.e.ref ?? "", C.calVal(r.e.actual, L), C.calVal(r.e.consensus, L), C.calVal(r.e.prior, L), r.e.source ?? ""]) }));
  } catch (e) {
    if ((e as Error)?.name === "AbortError") return;
    list.replaceChildren(el("div", { class: "err" }, bilingual(String((e as Error)?.message ?? e))));
  }
}
