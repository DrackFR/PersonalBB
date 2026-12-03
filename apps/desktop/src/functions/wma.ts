// WMA — World Macroeconomic Analyzer (alias ECAN): how much each component adds to an index or aggregate. The crimson
// bar holds the dataset field (typed, with suggestions), Browse (datasets by country and category), Copy Link, Refresh,
// the spend Tier and the options menu; under it Dimension / Transform and the Range presets with the from–to fields.
// The chart (wmachart.ts) stacks the components' contributions per period with the published headline as a white
// line; the data table below is the component tree (drill-down crosshair, chart checkbox, ▸/▾ carets, tickers, the
// latest periods as a graduated heat map, weights sorted ↓). Tails: "WMA <DS> [<TRANSFORM>] [<RANGE>]" (+ GROWTH /
// LEVEL / WEIGHT, SECTOR / CHANNEL, SIMPLE / EXACT, or a custom "2020-06-01..2025-05-01" range). The whole history is
// fetched once per dataset view and the range is cut locally; legend, table and chart toggles repaint in place.
// Worker: GET /api/econ/wma/datasets, GET /api/econ/wma (docs/econ-wma.md; a slow source answers status "loading"
// and the screen polls). Pure logic: wma-core.ts (tests/wma-core.test.ts). Styles: wma.css (tokens only).
import { api, ApiError, qs } from "../api";
import { register } from "../command";
import { flag } from "../design/marks";
import { bilingual, num, srcText, t } from "../format";
import { closeMenu, openMenu, type MenuItem } from "../menus";
import { actBtn, head, menuAct, pickField, redBar } from "../screen";
import { secBox, type SecChoice } from "../shell/secbox";
import { load, save } from "../state";
import { el, showError, sourceBadge, toast } from "../ui";
import { seg } from "./macrokit";
import * as C from "./wma-core";
import { wmaChart, type ChartSeries, type ChartSpec } from "./wmachart";
import "./wma.css";

// ------------------------------------------------------------------ worker shapes

interface Dataset {
  id: string; title: [string, string]; country: string; category: string; freq: C.Freq; transforms: string[];
  default_transform: string; dims: C.Dim[]; source: string; heat: C.HeatKind; adj: string;
  methods?: string[]; default_method?: string; groups?: string[];
}
interface Catalogue { datasets: Dataset[]; dims: string[]; transform_labels: Record<string, [string, string]> }
interface WNode {
  id: string; parent: string | null; label: [string, string]; ticker: string | null; level: number; weight: number | null;
  weight_date: string | null; values: (number | null)[]; children_count: number; is_residual: boolean;
  naics?: string | null; channel?: string | null;
}
interface WData {
  id: string; status: "ok" | "loading" | "error"; retry_after: number | null; title: [string, string]; subtitle: [string, string] | null;
  source_line: [string, string] | null; freq: C.Freq; unit: string | null; transform: string; dim: C.Dim; method: string | null;
  methods: string[]; group: string | null; groups: string[]; tiers: string[]; tier: string | null; node: string;
  transforms: string[]; dims: C.Dim[]; heat: C.HeatKind; adj: string | null; range: { first: string | null; last: string | null };
  periods: string[]; total: { id: string; label: [string, string]; ticker: string | null; values: (number | null)[] } | null;
  nodes: WNode[]; notes: [string, string][]; source: string; ingested_at: string | null; stale: boolean; error: string | null;
  provisional_from?: string; advance_period?: string;
  /** PersonalBB Second Measure answered from its synthetic DEMO feed: never shown as real data. */
  synthetic?: boolean;
}

// ------------------------------------------------------------------ labels

const DEFAULT_DS = "BR.IPCA"; // the user's market
const APP_TITLE: [string, string] = ["Analisador Macroeconômico Mundial", "World Macroeconomic Analyzer"];
const COUNTRY: Record<string, [string, string]> = {
  BR: ["Brasil", "Brazil"], US: ["Estados Unidos", "United States"], EU: ["Zona do euro", "Euro Area"], DE: ["Alemanha", "Germany"],
  FR: ["França", "France"], IT: ["Itália", "Italy"], ES: ["Espanha", "Spain"], GB: ["Reino Unido", "United Kingdom"],
  JP: ["Japão", "Japan"], IN: ["Índia", "India"], CA: ["Canadá", "Canada"],
};
const COUNTRY_ORDER = ["BR", "US", "EU", "DE", "FR", "IT", "ES", "GB", "JP", "IN", "CA"];
const CATEGORY: Record<string, [string, string]> = { Prices: ["Preços", "Prices"], Activity: ["Atividade", "Activity"], Labor: ["Mercado de trabalho", "Labor"], Consumer: ["Consumo", "Consumer"] };
const DIM_LABEL: Record<C.Dim, [string, string]> = { contribution: ["Contribuição", "Contribution"], growth: ["Crescimento", "Growth"], level: ["Nível", "Level"], weight: ["Peso", "Weight"] };
const FREQ_LABEL: Record<C.Freq, [string, string]> = { M: ["Padrão-Mensal", "Default-Monthly"], Q: ["Padrão-Trimestral", "Default-Quarterly"], D: ["Padrão-Diário", "Default-Daily"] };
const RANGE_LABEL: Record<C.Range, [string, string]> = { "6M": ["6M", "6M"], YTD: ["Ano", "YTD"], "1Y": ["1A", "1Y"], "3Y": ["3A", "3Y"], "5Y": ["5A", "5Y"], "10Y": ["10A", "10Y"], MAX: ["Máx", "MAX"] };
const GROUP_LABEL: Record<string, [string, string]> = { sector: ["Setor", "Sector"], channel: ["Canal", "Channel"] };
const METHOD_LABEL: Record<string, [string, string]> = {
  simple: ["Simples: peso da base × variação do grupo", "Simple: base weight × group change"],
  exact: ["Exato: Laspeyres de base fixa", "Exact: fixed-base Laspeyres"],
};
const L = (p: [string, string] | string | null | undefined) => (Array.isArray(p) ? t(p[0], p[1]) : p ?? "");
const lang = (): C.Lang => (t("pt", "en") === "en" ? "en" : "pt");

// ------------------------------------------------------------------ catalogue, per-panel state, preferences

let catP: Promise<Catalogue> | null = null;
function catalogue(): Promise<Catalogue> {
  catP ??= api<Catalogue>("/api/econ/wma/datasets").catch((e) => { catP = null; throw e; });
  return catP;
}

interface Sess {
  ds: string; node: string | null; rootLabel: [string, string] | null; path: { id: string; label: [string, string] }[];
  hidden: Set<string>; residOn: Set<string>; expanded: Set<string>; rootOpen: boolean; more: number; tableHidden: boolean;
  hl: string | null; sort: C.SortDir; tier: string | null; key?: string; data?: WData;
}
/** Session-only view state per panel (drill-down path, hidden series, expanded rows…) and its last answer, so a range
 *  change (a new tail) repaints at once without asking the worker again. */
const sessions = new Map<number, Sess>();
const freshSess = (ds: string): Sess => ({ ds, node: null, rootLabel: null, path: [], hidden: new Set(), residOn: new Set(), expanded: new Set(),
  rootOpen: true, more: 0, tableHidden: false, hl: null, sort: "desc", tier: null });

interface Prefs { weights: boolean; heat: boolean; tickers: boolean; legend: boolean; notes: boolean; height: "auto" | "s" | "m" | "l" }
const PREF_KEY = "pbb.wma.prefs";
const prefsNow = (): Prefs => ({ weights: true, heat: true, tickers: true, legend: true, notes: true, height: "auto", ...load<Partial<Prefs>>(PREF_KEY, {}) });
const MORE = [6, 12, 24];

function sleep(ms: number, signal: AbortSignal) {
  return new Promise<void>((res, rej) => {
    if (signal.aborted) return rej(new DOMException("aborted", "AbortError"));
    const id = setTimeout(res, ms);
    signal.addEventListener("abort", () => { clearTimeout(id); rej(new DOMException("aborted", "AbortError")); }, { once: true });
  });
}

/** The crosshair of the table's drill-down column. */
function crossIcon(): SVGSVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const s = document.createElementNS(ns, "svg");
  s.setAttribute("viewBox", "0 0 16 16");
  s.setAttribute("width", "14");
  s.setAttribute("height", "14");
  s.setAttribute("aria-hidden", "true");
  const p = document.createElementNS(ns, "path");
  p.setAttribute("d", "M8 1v4M8 11v4M1 8h4M11 8h4M8 4.2a3.8 3.8 0 1 0 0 7.6a3.8 3.8 0 1 0 0-7.6z");
  s.append(p);
  return s;
}

// ------------------------------------------------------------------ dataset browser (Browse)

let browser: { node: HTMLElement; anchor: HTMLElement; close: () => void } | null = null;

function openBrowser(anchor: HTMLElement, cat: Catalogue, current: string, pick: (id: string) => void) {
  if (browser) { const same = browser.anchor === anchor; browser.close(); if (same) return; }
  closeMenu();
  const countries = [...new Set([...COUNTRY_ORDER.filter((c) => cat.datasets.some((d) => d.country === c)), ...cat.datasets.map((d) => d.country)])];
  let cur = cat.datasets.find((d) => d.id === current)?.country ?? countries[0];
  const left = el("div", { class: "wma-br-l", role: "listbox", "aria-label": t("Países", "Countries") });
  const right = el("div", { class: "wma-br-r" });
  const drawRight = () => {
    const ds = cat.datasets.filter((d) => d.country === cur);
    const cats = [...new Set(ds.map((d) => d.category))];
    right.replaceChildren(...cats.flatMap((c) => [
      el("div", { class: "wma-br-cat" }, L(CATEGORY[c] ?? c)),
      ...ds.filter((d) => d.category === c).map((d) => el("button", { type: "button", class: `wma-br-it${d.id === current ? " on" : ""}`,
        onclick: () => { close(); pick(d.id); } },
        el("span", { class: "wma-br-t" }, L(d.title)), el("span", { class: "wma-br-id" }, d.id),
        el("span", { class: "wma-br-f" }, t({ M: "Mensal", Q: "Trimestral", D: "Diário" }[d.freq], { M: "Monthly", Q: "Quarterly", D: "Daily" }[d.freq])))),
    ]));
  };
  const rows = countries.map((c) => {
    const b = el("button", { type: "button", class: `wma-br-c${c === cur ? " on" : ""}`, role: "option",
      onmouseenter: () => choose(c), onclick: () => choose(c) },
      flag(c === "EU" ? "EU" : c), el("span", { class: "wma-br-cn" }, L(COUNTRY[c] ?? c)),
      el("span", { class: "wma-br-n" }, String(cat.datasets.filter((d) => d.country === c).length)));
    b.dataset.c = c;
    return b;
  });
  const choose = (c: string) => {
    if (c === cur) return;
    cur = c;
    rows.forEach((r) => r.classList.toggle("on", r.dataset.c === c));
    drawRight();
  };
  left.append(...rows);
  drawRight();
  const node = el("div", { class: "wma-br", role: "dialog", "aria-label": t("Conjuntos de dados", "Datasets") },
    el("div", { class: "wma-br-h" }, t("Conjuntos de dados por país e categoria", "Datasets by country and category")),
    el("div", { class: "wma-br-b" }, left, right));
  const r = anchor.getBoundingClientRect();
  Object.assign(node.style, { left: `${Math.max(0, r.left)}px`, top: `${r.bottom + 2}px` });
  document.body.append(node);
  const over = node.getBoundingClientRect();
  if (over.right > innerWidth) node.style.left = `${Math.max(0, innerWidth - over.width - 4)}px`;
  const onDown = (e: Event) => { if (!node.contains(e.target as Node) && !anchor.contains(e.target as Node)) close(); };
  const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); close(); } };
  document.addEventListener("mousedown", onDown, true);
  document.addEventListener("keydown", onKey, true);
  anchor.classList.add("open");
  function close() {
    node.remove();
    anchor.classList.remove("open");
    document.removeEventListener("mousedown", onDown, true);
    document.removeEventListener("keydown", onKey, true);
    if (browser?.node === node) browser = null;
  }
  browser = { node, anchor, close };
}

/** Suggestions of the dataset field: every typed word must start a word of the id, title, country or category. */
function dsChoices(cat: Catalogue | null, typed: string): SecChoice[] {
  const fold = (s: string) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
  const words = fold(typed).split(/\s+/).filter(Boolean);
  return (cat?.datasets ?? []).filter((d) => {
    const hay = fold([d.id, d.id.replace(".", " "), ...d.title, ...(COUNTRY[d.country] ?? []), ...(CATEGORY[d.category] ?? [d.category])].join(" ")).split(/[^\p{L}\p{N}]+/u);
    return words.every((w) => hay.some((h) => h.startsWith(w)));
  }).map((d) => ({ id: d.id, label: d.id, name: `${L(d.title)} · ${L(CATEGORY[d.category] ?? d.category)}` }));
}

// ------------------------------------------------------------------ the screen

register({
  name: "WMA",
  title: ["Analisador macroeconômico mundial (contribuições)", "World Macroeconomic Analyzer (contributions)"],
  aliases: ["ECAN"],
  usage: "WMA [<conjunto> ex. BR.IPCA, IN.CPI, US.SPEND] [MOM|YOY|QOQ|SAAR|CHG|T3M|WOW|T28D|T91D] [6M|YTD|1Y|3Y|5Y|10Y|MAX]",
  tails: ["MOM", "YOY", "QOQ", "SAAR", "CHG", "T3M", "WOW", "T28D", "T91D", "6M", "YTD", "1Y", "3Y", "5Y", "10Y", "MAX",
          "CONTRIBUTION", "GROWTH", "LEVEL", "WEIGHT", "SECTOR", "CHANNEL", "SIMPLE", "EXACT"],
  examples: ["WMA BR.IPCA YOY 5Y", "WMA IN.CPI YOY 5Y", "WMA US.SPEND YOY 1Y", "WMA US.GDP SAAR 10Y"],
  help: ["Analisador de contribuições: quanto cada componente soma à variação de um índice ou agregado (grupos do IPCA, IPC da Índia, do Japão, do Reino Unido e dos EUA, HICP, PIB, emprego e gasto do consumidor), com o índice publicado como linha branca, a árvore de componentes com drill-down, mapa de calor e pesos. Exemplos: WMA BR.IPCA MOM 3Y, WMA IN.CPI YOY 5Y, WMA US.SPEND T3M 1Y CHANNEL. Dados públicos sem chave (IBGE, MOSPI, BLS/BEA via FRED, Eurostat, ONS, Stat Japan, Census).",
         "Contributions analyzer: how much each component adds to the change of an index or aggregate (IPCA groups, India, Japan, UK and US CPI, HICP, GDP, payrolls and consumer spend), with the published headline as the white line, the component tree with drill-down, heat map and weights. Examples: WMA BR.IPCA MOM 3Y, WMA IN.CPI YOY 5Y, WMA US.SPEND T3M 1Y CHANNEL. Keyless public data (IBGE, MOSPI, BLS/BEA via FRED, Eurostat, ONS, Stat Japan, Census)."],
  async render(v) {
    const st = C.parseTails(v.ctx.tails);
    let cat: Catalogue | null = null;
    try { cat = await catalogue(); } catch { /* the data answer carries what the screen needs */ }
    if (v.signal.aborted) return;
    const ids = cat?.datasets.map((d) => d.id) ?? [];
    let sess = sessions.get(v.panelId);
    const ds = (st.ds && (C.resolveDs(st.ds, ids) ?? (ids.length ? null : st.ds))) || (st.ds ? null : sess?.ds ?? DEFAULT_DS);
    if (!ds) {
      v.tool.replaceChildren();
      v.body.replaceChildren(el("div", { class: "empty" }, t(`Conjunto desconhecido: ${st.ds}.`, `Unknown dataset: ${st.ds}.`),
        el("div", { class: "ex" }, ["WMA BR.IPCA", "WMA IN.CPI", "WMA US.CPI", "WMA US.SPEND"].map((x) => el("button", { class: "chip", onclick: () => v.run(x) }, x)))));
      return;
    }
    if (!sess || sess.ds !== ds) { sess = freshSess(ds); sessions.set(v.panelId, sess); }
    const S = sess;
    const spec = cat?.datasets.find((d) => d.id === ds) ?? null;
    const dim: C.Dim = st.dim && (!spec || spec.dims.includes(st.dim)) ? st.dim : "contribution";
    const tr = st.tr && (!spec || spec.transforms.includes(st.tr)) ? st.tr : null;
    const group = st.group && (!spec || (spec.groups ?? []).includes(st.group)) ? st.group : null;
    const method = st.method && (!spec || (spec.methods ?? []).includes(st.method)) ? st.method : null;
    const prefs = prefsNow();
    const setPref = (p: Partial<Prefs>) => { Object.assign(prefs, p); save(PREF_KEY, { ...load<Partial<Prefs>>(PREF_KEY, {}), ...p }); };

    /** New tails (persisted with the workspace): the dataset, its transform, range and options. */
    const go = (o: Partial<C.WmaState>) => {
      const nxt: C.WmaState = { ds, tr, range: st.range, from: st.from, to: st.to, dim, group, method, ...o };
      v.retail(C.stateTails(nxt, { method: spec?.default_method ?? "simple", group: spec?.groups?.[0] ?? "sector" }));
    };
    const pickDs = (id: string) => {
      const nd = cat?.datasets.find((d) => d.id === id);
      const keep = nd && spec && nd.freq === spec.freq;
      v.retail([id, ...(keep && st.tr && nd.transforms.includes(st.tr) ? [st.tr.toUpperCase()] : []), ...(keep && st.range ? [st.range] : [])]);
    };

    // ---- the header (drawn now from the catalogue, again from the answer)
    interface HeadInfo { title: [string, string] | null; freq: C.Freq; transforms: string[]; dims: C.Dim[]; groups: string[]; methods: string[]; tiers: string[];
                         tr: string | null; first: string | null; last: string | null; i0: number; i1: number; periods: string[] }
    const drawHead = (h: HeadInfo) => {
      const box = secBox({ label: h.title ? L(h.title) : ds, cls: "wma-dsbox", choices: (typed) => dsChoices(cat, typed), pick: (id) => pickDs(C.resolveDs(id, ids) ?? id) });
      const browse = actBtn(null, t("Navegar", "Browse"), (a) => { if (cat) openBrowser(a, cat, ds, pickDs); else toast(t("Catálogo indisponível", "Catalogue unavailable")); },
        { title: t("Conjuntos de dados por país e categoria", "Datasets by country and category") });
      const copy = actBtn(null, t("Copiar link", "Copy Link"), () => void copyLink(h), { title: t("Copia o comando desta visão", "Copies this view's command") });
      const refresh = actBtn(null, t("Atualizar", "Refresh"), () => { S.key = undefined; S.data = undefined; (v.reload ?? (() => v.retail(v.ctx.tails)))(); });
      let tierBtn: HTMLElement | null = null;
      if (ds === "US.SPEND") {
        const has = h.tiers.length > 0;
        const tierItems = (): MenuItem[] => h.tiers.map((x) => ({ label: x, checked: (S.tier ?? h.tiers[0]) === x,
          run: () => { S.tier = x; S.key = undefined; (v.reload ?? (() => v.retail(v.ctx.tails)))(); } }));
        tierBtn = actBtn(null, `${t("Faixa", "Tier")} - ${S.tier ?? h.tiers[0] ?? "—"}`, (a) => openMenu(a, tierItems(), { plain: true, cls: "fa-menu" }), {
          arrow: has, disabled: !has,
          title: has ? undefined : t("Faixas existem só nos dados diários de transações (módulo não instalado); o proxy público do Census não tem faixas",
                                    "Tiers come only with the daily transaction data (module not installed); the public Census proxy has none") });
        tierBtn.classList.add("wma-tier");
      }
      const opts = menuAct(null, "", () => optionsMenu(h));
      opts.classList.add("wma-opt");
      opts.title = t("Opções", "Options");
      opts.setAttribute("aria-label", t("Opções", "Options"));
      const dimPick = pickField(L(DIM_LABEL[dim]), () => h.dims.map((d) => ({ label: L(DIM_LABEL[d]), checked: d === dim, run: () => go({ dim: d }) })), "wma-dim");
      const curTr = tr ?? h.tr;
      const trSeg = seg(h.transforms.map((x) => ({ label: C.trLabel(x, lang(), ds, h.freq), on: x === curTr, run: () => go({ tr: x }) })), "sm wma-trs");
      const custom = !!(st.from && st.to);
      const rangeOn = custom ? null : st.range ?? C.defaultRange(h.freq, ds);
      const rngSeg = seg(C.RANGES.map((r) => ({ label: L(RANGE_LABEL[r]), on: r === rangeOn, run: () => go({ range: r, from: null, to: null }) })), "sm wma-rng");
      if (h.first && h.last) C.RANGES.forEach((r, i) => { if (!C.rangeFits(r, h.last!, h.first!, h.freq)) (rngSeg.children[i] as HTMLButtonElement).disabled = true; });
      const fFrom = el("input", { class: "field sm wma-date", type: "text", spellcheck: "false", "aria-label": t("Início", "From"),
        value: h.i1 > h.i0 ? C.fieldDate(h.periods[h.i0], h.freq, lang()) : "" }) as HTMLInputElement;
      const fTo = el("input", { class: "field sm wma-date", type: "text", spellcheck: "false", "aria-label": t("Fim", "To"),
        value: h.i1 > h.i0 ? C.fieldDate(h.periods[h.i1 - 1], h.freq, lang()) : "" }) as HTMLInputElement;
      const startF = fFrom.value, startT = fTo.value;
      const apply = () => {
        if (fFrom.value === startF && fTo.value === startT) return;
        const a = C.parseFieldDate(fFrom.value, h.freq, lang()), b = C.parseFieldDate(fTo.value, h.freq, lang());
        fFrom.classList.toggle("bad", !a);
        fTo.classList.toggle("bad", !b);
        if (a && b) go({ range: null, from: a <= b ? a : b, to: a <= b ? b : a });
      };
      for (const f of [fFrom, fTo]) {
        f.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); apply(); } if (e.key === "Escape") { fFrom.value = startF; fTo.value = startT; f.blur(); } });
        // leaving both fields applies; moving from one to the other does not
        f.addEventListener("blur", () => setTimeout(() => { if (document.activeElement !== fFrom && document.activeElement !== fTo && f.isConnected) apply(); }, 0));
      }
      fFrom.title = fTo.title = h.freq === "D" ? t("DD/MM/AAAA, Enter aplica", "MM/DD/YYYY, Enter applies") : t("MM/AAAA, Enter aplica", "MM/YYYY, Enter applies");
      v.tool.replaceChildren(head(
        redBar({ box, acts: [browse, copy, refresh, tierBtn, opts].filter(Boolean) as HTMLElement[], right: [L(APP_TITLE)] }),
        el("div", { class: "fa-line wma-line" },
          el("span", { class: "fa-lbl" }, t("Dimensão", "Dimension")), dimPick,
          el("span", { class: "fa-lbl" }, t("Transformação", "Transform")), trSeg),
        el("div", { class: "fa-line wma-line" },
          el("span", { class: "fa-lbl" }, t("Período", "Range")), rngSeg, fFrom, el("span", { class: "wma-dash" }, "-"), fTo,
          el("span", { class: "wma-freq" }, L(FREQ_LABEL[h.freq])))));
    };

    const copyLink = async (h: HeadInfo) => {
      const s: C.WmaState = { ds, tr: tr ?? h.tr, range: st.from && st.to ? null : st.range ?? C.defaultRange(h.freq, ds), from: st.from, to: st.to, dim, group, method };
      const cmd = C.linkString(s, { method: spec?.default_method ?? "simple", group: spec?.groups?.[0] ?? "sector" });
      try { await navigator.clipboard.writeText(cmd); toast(t(`Copiado: ${cmd}`, `Copied: ${cmd}`)); } catch { toast(t("A área de transferência não está disponível", "The clipboard is not available")); }
    };

    let repaint: () => void = () => {};
    let resid = false;
    const optionsMenu = (h: HeadInfo): MenuItem[] => {
      const items: MenuItem[] = [
        { label: t("Exportar CSV (tabela visível)", "Export CSV (visible table)"), run: () => v.exportCsv?.() },
        { label: t("Copiar link", "Copy link"), run: () => void copyLink(h) },
        { head: t("Gráfico", "Chart"), sep: true, label: t("Mostrar legenda", "Show legend"), checked: prefs.legend, run: () => { setPref({ legend: !prefs.legend }); repaint(); } },
        { label: t("Mostrar notas da fonte", "Show source notes"), checked: prefs.notes, run: () => { setPref({ notes: !prefs.notes }); repaint(); } },
      ];
      if (resid) items.push({ label: t("Mostrar resíduo no gráfico", "Show residual in chart"), checked: S.residOn.size > 0, run: () => {
        if (S.residOn.size) S.residOn.clear(); else S.data?.nodes.filter((n) => n.is_residual).forEach((n) => S.residOn.add(n.id));
        repaint();
      } });
      (["auto", "s", "m", "l"] as const).forEach((x, i) => items.push({ head: i ? undefined : t("Altura do gráfico", "Chart height"), sep: !i,
        label: L(({ auto: ["Automática", "Auto"], s: ["Pequena", "Small"], m: ["Média", "Medium"], l: ["Grande", "Large"] } as Record<string, [string, string]>)[x]),
        checked: prefs.height === x, run: () => { setPref({ height: x }); repaint(); } }));
      if (h.methods.length) h.methods.forEach((m, i) => items.push({ head: i ? undefined : t("Método", "Method"), sep: !i, label: L(METHOD_LABEL[m] ?? m),
        checked: (method ?? spec?.default_method ?? h.methods[0]) === m, run: () => go({ method: m }) }));
      items.push({ sep: true, label: t("Restaurar a visão (séries, árvore, drill-down)", "Reset the view (series, tree, drill-down)"), run: () => {
        sessions.set(v.panelId, freshSess(ds));
        v.retail([ds]);
      } });
      return items;
    };

    const fromSpec = (): HeadInfo => ({ title: spec?.title ?? null, freq: spec?.freq ?? "M", transforms: spec?.transforms ?? [], dims: spec?.dims ?? ["contribution"],
      groups: spec?.groups ?? [], methods: spec?.methods ?? [], tiers: [], tr: spec?.default_transform ?? null, first: null, last: null, i0: 0, i1: 0, periods: [] });

    // ---- the answer: cached per panel, else fetched (polling while the worker builds a slow dataset)
    const query = { ds, dim, tr: tr ?? undefined, group: group ?? undefined, method: method ?? undefined, tier: S.tier ?? undefined, node: S.node ?? undefined,
                    from: "1900-01-01", to: st.from && st.to ? st.to : undefined };
    const key = JSON.stringify(query);
    let data: WData | undefined = S.key === key ? S.data : undefined;
    if (!data) {
      drawHead(fromSpec());
      const wait = el("div", { class: "slow wma-wait" });
      v.body.replaceChildren(el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "80%" } }), el("div", { style: { width: "60%" } }), wait));
      v.status({ source: spec?.source, badge: undefined });
      try {
        for (let tries = 0; ; tries++) {
          const d = await api<WData>(`/api/econ/wma?${qs(C.pollQuery(query, tries))}`, { signal: v.signal });
          if (d.status !== "loading") { data = d; break; }
          if (tries > 100) throw new Error(t("O conjunto demorou demais para carregar; tente de novo.", "The dataset took too long to load; try again."));
          wait.textContent = t(`Montando o painel com a fonte (${d.source ?? spec?.source ?? ""}); fontes lentas levam até 1–2 min na primeira vez…`,
                               `Building the panel from the source (${d.source ?? spec?.source ?? ""}); slow sources take up to 1–2 min the first time…`);
          await sleep(Math.max(1, d.retry_after ?? 3) * 1000, v.signal);
        }
      } catch (e) {
        if ((e as any)?.name === "AbortError" || v.signal.aborted) return;
        if (e instanceof ApiError && e.status === 400 && (st.tr || st.dim || st.group || st.method || S.node)) {
          // a tail that does not fit this dataset (or a node gone after a revision): back to its default view
          S.node = null; S.path = [];
          v.retail([ds]);
          return;
        }
        showError(v, e);
        return;
      }
      if (v.signal.aborted) return;
      if (data.status === "error" || !data.total) {
        drawHead(fromSpec());
        showError(v, new ApiError(data.error ? bilingual(data.error) : t("A fonte não respondeu.", "The source did not answer."), 502, data.source));
        return;
      }
      S.key = key;
      S.data = data;
    }
    const D = data;

    // ---- the window
    const freq = D.freq;
    const P = D.periods;
    const first = D.range.first ?? P[0] ?? null, last = D.range.last ?? P[P.length - 1] ?? null;
    const custom = !!(st.from && st.to);
    const range: C.Range = st.range ?? C.defaultRange(freq, ds);
    const wFrom = custom ? st.from! : first && last ? C.rangeStart(range, last, first, freq) : null;
    const wTo = custom ? st.to! : null;
    const [i0, i1] = C.sliceIdx(P, wFrom, wTo);
    if (S.node == null) S.rootLabel = D.subtitle;
    drawHead({ title: spec?.title ?? null, freq, transforms: D.transforms, dims: D.dims, groups: D.groups, methods: D.methods, tiers: D.tiers,
               tr: D.transform, first, last, i0, i1, periods: P });
    v.subtitle(`${ds} ${C.trLabel(D.transform, lang(), ds, freq)}`);
    const srcLine = L(D.source_line) || D.source;
    v.status({ source: srcText(`${D.source}${D.synthetic ? t(" — DEMO (sintético, não são dados reais)", " — DEMO (synthetic, not real data)") : ""}${D.stale ? t(" (cópia anterior)", " (previous copy)") : ""}`), ingested: D.ingested_at,
               ...sourceBadge(D.source, D.ingested_at, 720, D.stale) });

    // ---- series
    const root = D.node;
    const legend = C.legendNodes(D.nodes, root, spec?.category === "Prices" ? (n) => n.label[1] : undefined); // English order: colours do not change with the language
    const colorOf = C.legendColors(legend, ds === "US.SPEND" ? C.SPEND_COLOR : undefined);
    resid = legend.some((n) => n.is_residual);
    const shown = (n: WNode) => (n.is_residual ? S.residOn.has(n.id) : !S.hidden.has(n.id));
    const totalShown = () => !S.hidden.has("__total");
    const toggle = (n: WNode | null) => {
      if (!n) { if (S.hidden.has("__total")) S.hidden.delete("__total"); else S.hidden.add("__total"); }
      else if (n.is_residual) { if (S.residOn.has(n.id)) S.residOn.delete(n.id); else S.residOn.add(n.id); }
      else if (S.hidden.has(n.id)) S.hidden.delete(n.id); else S.hidden.add(n.id);
      repaint();
    };
    const tagAt = C.lastIndex(legend.map((n) => n.values), i0, i1) ?? C.lastIndex([D.total!.values], i0, i1);
    const digits = C.digitsFor(D.unit);
    const fmt = (x: number | null | undefined) => num(x, digits);
    const provIdx = (() => {
      const p = D.provisional_from ?? D.advance_period;
      if (!p) return null;
      const i = P.findIndex((x) => x >= p);
      return i < 0 ? null : i;
    })();
    const provText = D.advance_period ? t("Antecipado", "Advance") : D.provisional_from ? t("Provisório", "Provisional") : undefined;
    const drillTo = (id: string | null, label: [string, string] | null) => {
      if (id == null) { S.node = null; S.path = []; }
      else {
        const at = S.path.findIndex((p) => p.id === id);
        if (at >= 0) S.path = S.path.slice(0, at + 1); else S.path.push({ id, label: label ?? [id, id] });
        S.node = id;
      }
      S.hidden.clear(); S.residOn.clear(); S.expanded.clear(); S.rootOpen = true; S.hl = null;
      (v.reload ?? (() => v.retail(v.ctx.tails)))();
    };

    // ---- the chart block
    const chart = wmaChart(v);
    const titleEl = el("div", { class: "wma-title" }, L(D.title),
      D.synthetic ? el("span", { class: "badge warn wma-demo", title: t("Feed sintético de demonstração: estes números não são dados reais.", "Synthetic demonstration feed: these numbers are not real data.") }, "DEMO") : null);
    const crumbs = [{ id: null as string | null, label: S.rootLabel ?? D.subtitle ?? ["", ""] }, ...S.path.map((p) => ({ id: p.id as string | null, label: p.label }))];
    const sub = el("div", { class: "wma-sub" },
      ...crumbs.flatMap((c, i) => {
        const lastC = i === crumbs.length - 1;
        const node = lastC ? el("span", { class: "wma-crumb on" }, L(c.label))
          : el("button", { type: "button", class: "wma-crumb", title: t("Voltar a este nível", "Back to this level"), onclick: () => drillTo(c.id, null) }, L(c.label));
        return i ? [el("span", { class: "wma-crumb-sep" }, "›"), node] : [node];
      }),
      D.groups.length ? el("span", { class: "wma-gb" }, el("span", { class: "wma-gb-l" }, t("Agrupar por", "Group by")),
        seg(D.groups.map((g) => ({ label: L(GROUP_LABEL[g] ?? g), on: (D.group ?? D.groups[0]) === g, run: () => { S.node = null; S.path = []; go({ group: g }); } })), "sm wma-gbs")) : null);
    const srcEl = el("div", { class: "wma-src", title: srcLine }, srcLine);
    const notesEl = el("div", { class: "wma-notes", role: "note", title: t("Clique para expandir", "Click to expand"),
      onclick: () => notesEl.classList.toggle("open") });
    const legendEl = el("div", { class: "wma-lg" });
    const chartHost = el("div", { class: "wma-chart" }, chart.el);
    const tbar = el("div", { class: "wma-tbar" });
    const tw = el("div", { class: "wma-tw" });
    const rootEl = el("div", { class: "wma" },
      el("div", { class: "wma-ch" }, titleEl, el("div", { class: "wma-hd2" }, sub, srcEl), notesEl, legendEl),
      chartHost, tbar, tw);
    v.body.replaceChildren(rootEl);

    const notesText = () => {
      const out = D.notes.map((n) => L(n));
      if (D.stale && D.error) out.unshift(t(`Fonte falhou (${bilingual(D.error)}); mostrando a cópia anterior.`, `Source failed (${bilingual(D.error)}); showing the previous copy.`));
      if (D.advance_period) out.push(t(`${C.periodLabel(D.advance_period, freq, lang())}: estimativa antecipada (subsetores sem estimativa ficam em branco).`,
                                       `${C.periodLabel(D.advance_period, freq, lang())}: advance estimate (sub-sectors without one stay blank).`));
      return out;
    };

    const drawLegend = () => {
      legendEl.hidden = !prefs.legend;
      if (!prefs.legend) return;
      const items = [
        { id: "__total", label: L(D.total!.label), color: "var(--text-primary)", val: tagAt == null ? null : D.total!.values[tagAt], on: totalShown(), node: null as WNode | null },
        ...legend.map((n) => ({ id: n.id, label: L(n.label), color: colorOf.get(n.id) === "resid" ? "var(--text-muted)" : C.paletteCss(colorOf.get(n.id) as number),
                                val: tagAt == null ? null : n.values[tagAt], on: shown(n), node: n })),
      ];
      legendEl.className = `wma-lg${items.length > 8 ? " grid" : ""}`;
      legendEl.replaceChildren(...items.map((x) => el("button", { type: "button", class: `wma-li${x.on ? "" : " off"}`, "aria-pressed": String(x.on),
        title: `${x.label}${tagAt != null ? ` · ${C.longLabel(P[tagAt], freq, lang())}` : ""} — ${t("clique para mostrar/ocultar", "click to show/hide")}`,
        onclick: () => toggle(x.node) },
        el("i", { style: { background: x.color } }), el("span", { class: "wma-li-l" }, x.label), el("span", { class: "wma-li-v" }, fmt(x.val)))));
    };

    const drawChart = () => {
      const series: ChartSeries[] = legend.map((n) => ({ id: n.id, label: L(n.label), color: colorOf.get(n.id)!, values: n.values, visible: shown(n) }));
      const hl = S.hl ? P.indexOf(S.hl) : -1;
      const cs: ChartSpec = {
        periods: P, i0, i1, freq, lang: lang(), mode: D.dim === "contribution" || D.dim === "weight" ? "stack" : "lines",
        series, total: { label: L(D.total!.label), values: D.total!.values, visible: totalShown() },
        caption: L(C.unitCaption(D.unit, D.dim)), fmt: (x) => fmt(x), periodText: (iso) => C.longLabel(iso, freq, lang()),
        highlight: hl >= 0 ? hl : null, tagAt, provisionalFrom: provIdx, provisionalText: provText,
        onPick: (i) => { S.hl = S.hl === P[i] ? null : P[i]; drawChart(); drawTable(); },
      };
      chart.set(cs);
    };

    // ---- the data table
    let tableRows: { label: string; depth: number; ticker: string | null; values: (number | null)[]; weight: number | null }[] = [];
    let tableCols: number[] = [];
    const drawTbar = () => {
      const chk = (label: string, on: boolean, run: () => void) => el("label", { class: "wma-tt" },
        el("input", { type: "checkbox", checked: on || undefined, onchange: run }), el("span", {}, label));
      tbar.replaceChildren(
        el("span", { class: "wma-tbar-t" }, t("Tabela de dados", "Data Table")),
        el("span", { class: "wma-tbar-r" },
          chk(t("Mostrar pesos", "Show Weights"), prefs.weights, () => { setPref({ weights: !prefs.weights }); drawTable(); }),
          chk(t("Mapa de calor", "Show Heat Map"), prefs.heat, () => { setPref({ heat: !prefs.heat }); drawTable(); }),
          chk(t("Mostrar tickers", "Show Tickers"), prefs.tickers, () => { setPref({ tickers: !prefs.tickers }); drawTable(); }),
          el("button", { type: "button", class: "wma-tb", disabled: S.tableHidden || undefined, title: t(`Colunas: ${MORE.join(" → ")}`, `Columns: ${MORE.join(" → ")}`),
                         onclick: () => { S.more = (S.more + 1) % MORE.length; drawTbar(); drawTable(); } },
            el("span", { class: "wma-tb-i" }, S.more === MORE.length - 1 ? "⌄" : "⌃"), S.more === MORE.length - 1 ? t("Mostrar menos", "Show Less") : t("Mostrar mais", "Show More")),
          el("button", { type: "button", class: "wma-tb", onclick: () => { S.tableHidden = !S.tableHidden; layout(); drawTbar(); } },
            el("span", { class: "wma-tb-i" }, S.tableHidden ? "⌃" : "⌄"), S.tableHidden ? t("Mostrar tabela", "Show Table") : t("Ocultar tabela", "Hide Table"))));
    };

    const drawTable = () => {
      const n = MORE[S.more];
      const ks: number[] = [];
      for (let k = Math.max(i0, i1 - n); k < i1; k++) ks.push(k);
      tableCols = ks;
      const kind = D.heat;
      const hlK = S.hl ? P.indexOf(S.hl) : -1;
      const cellsOf = (vals: (number | null)[]) => {
        const hs = C.heatStats(vals.slice(i0, i1));
        return ks.map((k) => {
          const x = vals[k] ?? null;
          const h = prefs.heat ? C.heatCell(x, hs, kind) : null;
          return el("td", { class: `n wma-v${x == null ? " missing" : ""}${k === hlK ? " hl" : ""}`,
                            style: h ? { background: h.bg, color: h.dark ? "var(--field-text)" : "var(--on-heat)" } : undefined }, fmt(x));
        });
      };
      const wCell = (w: number | null) => (prefs.weights ? el("td", { class: "n wma-w" }, w == null ? "" : num(w, 3)) : null);
      const tkCell = (tk: string | null) => (prefs.tickers ? el("td", { class: "wma-tk", title: tk ?? undefined }, tk ?? "—") : null);
      const caret = (open: boolean, run: () => void) => el("button", { type: "button", class: "wma-caret", "aria-expanded": String(open),
        title: open ? t("Recolher", "Collapse") : t("Expandir", "Expand"), onclick: run }, open ? "▾" : "▸");
      const box = (on: boolean, run: () => void, label: string) => el("input", { type: "checkbox", checked: on || undefined, "aria-label": label, onchange: run });
      const anyCh = legend.filter((x) => !x.is_residual);
      const allOn = anyCh.every((x) => shown(x)) && totalShown();
      const headRow = el("tr", {},
        el("th", { class: "wma-c-d", title: t("Drill-down: abre os componentes da linha", "Drill-down: opens the row's components") }, crossIcon()),
        el("th", { class: "wma-c-k" }, box(allOn, () => {
          if (allOn) { S.hidden.add("__total"); anyCh.forEach((x) => S.hidden.add(x.id)); } else S.hidden.clear();
          repaint();
        }, t("Todas as séries", "All series"))),
        el("th", { class: "wma-c-s" }, t("Série", "Series")),
        prefs.tickers ? el("th", { class: "wma-c-t" }, "Ticker") : null,
        ...ks.map((k) => el("th", { class: `n wma-c-p${k === hlK ? " hl" : ""}${provIdx != null && k >= provIdx ? " prov" : ""}`,
          title: `${C.longLabel(P[k], freq, lang())}${provIdx != null && k >= provIdx ? ` · ${provText}` : ""} — ${t("clique para destacar no gráfico", "click to highlight in the chart")}`,
          onclick: () => { S.hl = S.hl === P[k] ? null : P[k]; drawChart(); drawTable(); } }, C.periodLabel(P[k], freq, lang()))),
        prefs.weights ? el("th", { class: "n wma-c-w", "aria-sort": S.sort === "desc" ? "descending" : "ascending",
          title: t("Peso no período mais recente (%) — clique para inverter a ordem", "Weight in the latest period (%) — click to reverse the order"),
          onclick: () => { S.sort = S.sort === "desc" ? "asc" : "desc"; drawTable(); } }, t("Peso", "Weight")) : null);
      const rows: HTMLElement[] = [];
      tableRows = [{ label: L(D.total!.label), depth: 0, ticker: D.total!.ticker, values: D.total!.values, weight: null }];
      rows.push(el("tr", { class: "wma-root" },
        el("td", { class: "wma-c-d" }),
        el("td", { class: "wma-c-k" }, box(totalShown(), () => toggle(null), L(D.total!.label))),
        el("td", { class: "wma-c-s" }, el("span", { class: "wma-ser", style: { paddingLeft: "2px" } },
          D.nodes.length ? caret(S.rootOpen, () => { S.rootOpen = !S.rootOpen; drawTable(); }) : el("span", { class: "wma-caret-x" }),
          el("span", { class: "wma-lbl", title: L(D.total!.label) }, L(D.total!.label)))),
        tkCell(D.total!.ticker), ...cellsOf(D.total!.values), wCell(null)));
      if (S.rootOpen) {
        for (const r of C.treeRows(D.nodes, root, S.expanded, S.sort)) {
          const nd = r.node;
          tableRows.push({ label: L(nd.label), depth: r.depth, ticker: nd.ticker, values: nd.values, weight: nd.weight });
          rows.push(el("tr", { class: `wma-d${Math.min(r.depth, 4)}${nd.is_residual ? " wma-res" : ""}` },
            el("td", { class: "wma-c-d" }, r.hasKids ? el("button", { type: "button", class: "wma-drill", title: t(`Abrir os componentes de ${L(nd.label)}`, `Open the components of ${L(nd.label)}`),
              "aria-label": t("Drill-down", "Drill-down"), onclick: () => drillTo(nd.id, nd.label) }, crossIcon()) : null),
            el("td", { class: "wma-c-k" }, r.depth === 1 ? box(shown(nd), () => toggle(nd), L(nd.label)) : null),
            el("td", { class: "wma-c-s" }, el("span", { class: "wma-ser", style: { paddingLeft: `${2 + r.depth * 14}px` } },
              r.hasKids ? caret(r.open, () => { if (S.expanded.has(nd.id)) S.expanded.delete(nd.id); else S.expanded.add(nd.id); drawTable(); }) : el("span", { class: "wma-caret-x" }),
              el("span", { class: "wma-lbl", title: `${L(nd.label)}${nd.weight_date ? ` · ${t("peso de", "weight as of")} ${C.periodLabel(nd.weight_date, freq, lang())}` : ""}` }, L(nd.label)))),
            tkCell(nd.ticker), ...cellsOf(nd.values), wCell(nd.weight)));
        }
      }
      const tbl = el("table", { class: "grid wma-tbl" }, el("thead", {}, headRow), el("tbody", {}, ...rows));
      const sl = tw.scrollLeft, stp = tw.scrollTop;
      tw.replaceChildren(tbl);
      tw.scrollLeft = sl;
      tw.scrollTop = stp;
    };

    const layout = () => {
      rootEl.className = `wma wma-h-${prefs.height}${S.tableHidden ? " wma-notable" : ""}`;
      const ns = notesText();
      notesEl.hidden = !prefs.notes || !ns.length;
      notesEl.textContent = ns.join(" · ");
      notesEl.classList.toggle("warn", !!(D.stale && D.error));
    };

    repaint = () => { layout(); drawLegend(); drawChart(); drawTable(); };
    repaint();
    drawTbar();

    v.setExport(() => ({
      name: C.exportName(ds, D.transform, D.dim, !!D.synthetic),
      header: [t("Série", "Series"), "Ticker", ...tableCols.map((k) => P[k]), t("Peso (%)", "Weight (%)")],
      rows: C.exportRows(tableRows, tableCols, Math.max(digits, 3)),
    }));
  },
});
