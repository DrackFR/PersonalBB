// DSET: the dataset library and the dataset view (pivot by dimension x period, Export / Import / Balance / Audit tabs, filters,
// date range, data or chart, drill-down, totals, CSV, saved views). Every dataset is read from its publisher by the worker
// (datasets.py); this file only asks for pivots and draws them.
import { HistogramSeries, LineSeries, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { cssVar, onThemeChange } from "../design/theme";
import { dateTime, num, pct, signClass, t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { actBtn, boxHead, chevron, head, menuAct, numberKeys, pickField, redBar, tabsRow } from "../screen";
import { load as loadPref, save as savePref } from "../state";
import type { View } from "../types";
import { el, fill, sourceBadge, table, tableExport, toTsv, toast, type Col } from "../ui";
import { makeChart } from "./charts";

/** "11-26 16:04" (today: the time only): the full date and time made the Downloaded column push the table off narrow panels. */
const shortStamp = (iso: string) => {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const hm = d.toLocaleTimeString(t("pt-BR", "en-US"), { hour: "2-digit", minute: "2-digit" });
  return d.toDateString() === new Date().toDateString() ? hm : `${d.toLocaleDateString(t("pt-BR", "en-US"), { day: "2-digit", month: "2-digit" })} ${hm}`;
};
import { chartRows, colOrder, csvRows, filterText, parseFilter, parseTails, pctChange, periodLabel, stack, treeRows, viewTails, type Label, type PivotCol, type PivotRow, type SavedView } from "./dset-core";
import { seg } from "./macrokit";
import "./dset.css";

const L = (x: Label | string | null | undefined) => (Array.isArray(x) ? t(x[0], x[1]) : x ?? "");
const VIEWS_KEY = "pbb.dset.views";
const FREQS: Record<string, Label> = { D: ["Por dia", "By Day"], W: ["Por semana", "By Week"], M: ["Por mês", "By Month"], Q: ["Por trimestre", "By Quarter"], A: ["Por ano", "By Year"] };
const FREQ_NAME: Record<string, Label> = { D: ["Diária", "Daily"], W: ["Semanal", "Weekly"], M: ["Mensal", "Monthly"], Q: ["Trimestral", "Quarterly"], A: ["Anual", "Annual"] };

interface Card { id: string; title: Label; category: string; source: string; url: string; freq: string; about: Label; lag_text: Label; license: Label; keywords: string[]; link?: string; first: string | null; last: string | null; ingested: string | null; series: number | null; lag_days: number | null;
  tabs: { id: string; label: Label }[]; args: { id: string; label: Label; options: [string, Label][]; default: string }[] }
interface Catalogue { datasets: Card[]; categories: { id: string; label: Label }[]; freqs: { id: string; label: Label }[] }
interface Dim { id: string; label: Label; fixed: boolean; single: boolean; selected: string[]; groups: { key: string; label: Label }[]; members: { key: string; label: Label; parent?: string | null }[] }
interface Pivot extends Card { tab: string; args_now: Record<string, string>; measure: string; measures: { id: string; label: Label; unit: Label }[]; unit: Label; digits: number; time: string; additive: boolean; rows_dim: string; cols_dim: string; freq_now: string; freqs: string[]; dims: Dim[]; row_dims: string[];
  row_labels: Record<string, Label>; columns: PivotCol[]; rows: PivotRow[]; total: PivotRow | null; source_now: string; url_now: string; ingested_now: string | null; stale: boolean; published: string | null; notes: Label[]; missing: string[] }
interface Audit extends Card { of: string; series_list: { id: string; name: string }[]; checks: { label: Label; period: string; ours: number | null; published: number | null; diff: number | null; unit: string }[]; conversions: { measure: Label; unit: Label; rule: Label }[]; revisions: { period: string; old: number; new: number; seen: string }[]; revisions_since: string | null;
  n_series: number; source_now: string; url_now: string; ingested_now: string | null; stale: boolean; published: string | null; notes: Label[]; missing: string[] }

register({
  name: "DSET",
  title: ["Biblioteca de datasets", "Dataset Library"],
  usage: "DSET [LNGJ|NGTR|NGSTO|CRDF|PADD|OILINV|JODIOIL|JODIGAS|EULNG|EUSTO|EUGAS|GRAINS|OILSEEDS|PINK|COMEX|COMTR|PORTQ|CHOKE|GSCPI|EUPOW|CARBON|ANPFUEL|ONSLOAD|WEO|POLICY|USMAC|COT|FLOWB3|ISQ]",
  tails: ["LNGJ", "NGTR", "NGSTO", "CRDF", "PADD", "OILINV", "JODIOIL", "JODIGAS", "EULNG", "EUSTO", "EUGAS", "GRAINS", "OILSEEDS", "PINK", "COMEX", "COMTR", "PORTQ", "CHOKE", "GSCPI", "EUPOW", "CARBON", "ANPFUEL", "ONSLOAD", "WEO", "POLICY", "USMAC", "COT", "FLOWB3", "ISQ"],
  help: ["Biblioteca de datasets reais (EIA, JODI, Eurostat, ENTSOG, USDA, Banco Mundial, Comex Stat, UN Comtrade, PortWatch, FMI, BIS, FRED, CFTC, B3, CVM, ANP, ONS, EEX, NY Fed). Sem código: o catálogo, com busca e filtros. Com código (DSET LNGJ): tabela dinâmica por dimensão e período, abas Exportação, Importação, Balanço e Auditoria, medida e unidade, filtros, intervalo de datas, dados ou gráfico, detalhamento por linha, totais, visões salvas e CSV. * no período: incompleto na fonte; célula vazia: sem dado publicado.",
    "Library of real datasets (EIA, JODI, Eurostat, ENTSOG, USDA, World Bank, Comex Stat, UN Comtrade, PortWatch, IMF, BIS, FRED, CFTC, B3, CVM, ANP, ONS, EEX, NY Fed). Without a code: the catalogue, with search and filters. With a code (DSET LNGJ): a pivot by dimension and period, tabs Export, Import, Balance and Audit, measure and unit, filters, date range, data or chart, drill-down by row, totals, saved views and CSV. * on a period: incomplete at the source; empty cell: no published figure."],
  render(v) {
    const p = parseTails(v.ctx.tails);
    if (p.id) renderDataset(v, p);
    else void renderLibrary(v);
  },
});

// ------------------------------------------------------------------ the library

async function renderLibrary(v: View) {
  let category = "", freq = "", source = "", cat: Catalogue | null = null, visible: Card[] = [], checking = false;
  const search = el("input", { class: "field sm", type: "search", placeholder: t("Nome, ID, fonte ou assunto", "Name, ID, source or subject"), "aria-label": t("Buscar dataset", "Search datasets"), oninput: () => draw() }) as HTMLInputElement;
  const bar = el("div"), tabs = el("div"), picks = el("div", { class: "dset-filter" }), grid = el("section", { class: "dset-grid" });
  const count = el("span", { class: "muted", role: "status" });
  v.tool.replaceChildren(head(bar, tabs, picks));
  v.body.replaceChildren(el("div", { class: "dset-workspace" }, grid, el("footer", { class: "bb-suggested-bar" }, el("span", { class: "lbl" }, t("Funções sugeridas", "Suggested Functions")),
    ...[["LINE", t("Fluxos físicos", "Physical flows")], ["COMM", t("Catálogo de commodities", "Commodity catalog")], ["ECON", t("Séries econômicas", "Economic series")]].map(([c, l]) => el("button", { type: "button", onclick: () => v.run(c) }, el("b", {}, c), el("span", {}, l))))));
  const cols: Col<Card>[] = [
    { key: "id", label: "ID", cls: () => "dset-id" }, { key: "title", label: t("Dataset", "Dataset"), fmt: (_, d) => L(d.title), raw: (d) => L(d.title), title: (d) => L(d.about) }, { key: "source", label: t("Fonte", "Source") },
    { key: "freq", label: t("Frequência", "Frequency"), fmt: (_, d) => L(FREQ_NAME[d.freq]), raw: (d) => L(FREQ_NAME[d.freq]) }, { key: "first", label: t("Primeiro período", "First period"), fmt: (x) => x ?? "—" }, { key: "last", label: t("Último período", "Last period"), fmt: (x) => x ?? "—" },
    { key: "lag_days", label: t("Defasagem (dias)", "Lag (days)"), num: true, fmt: (x) => (x == null ? "—" : num(x, 0)), title: (d) => L(d.lag_text) }, { key: "ingested", label: t("Baixado", "Downloaded"), fmt: (x) => (x ? shortStamp(x) : t("ao abrir", "on opening")), title: (d) => (d.ingested ? dateTime(d.ingested) : undefined) },
    { key: "tabs", label: t("Abas", "Tabs"), fmt: (_, d) => d.tabs.map((x) => L(x.label)).join(" · "), raw: (d) => d.tabs.map((x) => L(x.label)).join(" / ") },
  ];
  v.setExport(() => tableExport("dset_catalogue", visible, cols));
  v.subtitle("");
  numberKeys(v, (n) => {
    if (n === 96) { setTimeout(() => v.tool.querySelector<HTMLElement>('.fa-bar [data-n="96"]')?.click()); return true; }
    const c = cat ? ["", ...cat.categories.map((x) => x.id)][n - 1] : undefined;
    if (c === undefined) return false;
    category = c; draw();
    return true;
  });
  fill(bar, redBar({ acts: [menuAct(96, t("Ações", "Actions"), () => [
    { label: t("Exportar catálogo", "Export catalog"), run: () => v.exportCsv?.() },
    { label: t("Limpar filtros", "Reset filters"), run: () => { search.value = ""; category = freq = source = ""; draw(); } },
    { label: checking ? t("Conferindo a cobertura…", "Checking coverage…") : t(`Conferir a cobertura dos ${visible.length} listados (baixa os dados)`, `Check coverage of the ${visible.length} listed (downloads the data)`), disabled: checking || !visible.length, run: () => void check() },
  ])], right: [t("Biblioteca de datasets", "Dataset Library")] }));
  fill(grid, el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "80%" } })));
  try {
    cat = await api<Catalogue>("/api/dset", { signal: v.signal });
  } catch (e) {
    if ((e as any)?.name === "AbortError") return;
    fill(grid, el("div", { class: "err", role: "alert" }, el("strong", {}, t("O catálogo não carregou", "The catalogue did not load")), el("div", {}, e instanceof Error ? e.message : String(e)), el("button", { type: "button", class: "btn sm primary", onclick: () => v.reload?.() }, t("Tentar de novo", "Retry"))));
    v.status({ badge: "error", badgeText: t("erro", "error") });
    return;
  }
  draw();
  v.status({ source: t("catálogo do worker; cada dataset traz a própria fonte", "worker catalogue; each dataset carries its own source"), badge: "fresh", badgeText: t(`${cat.datasets.length} datasets`, `${cat.datasets.length} datasets`) });

  /** Opens every listed dataset once, one after the other, so the coverage columns show its real periods. */
  async function check() {
    checking = true;
    let bad = 0;
    for (const d of [...visible]) {
      if (v.signal.aborted) return;
      count.textContent = t(`Conferindo ${d.id}…`, `Checking ${d.id}…`);
      try { const p = await api<Pivot>(`/api/dset/${d.id}?n=1`, { signal: v.signal, timeoutMs: 180_000 }); Object.assign(d, { first: p.first, last: p.last, ingested: p.ingested, lag_days: p.lag_days, series: p.series }); } catch (e) { if ((e as any)?.name === "AbortError") return; bad++; }
      draw();
    }
    checking = false;
    try { cat = await api<Catalogue>("/api/dset", { signal: v.signal }); } catch { /* the rows already show what was read */ }
    draw();
    if (bad) toast(t(`${bad} dataset(s) não responderam agora.`, `${bad} dataset(s) did not answer now.`));
  }

  function draw() {
    if (!cat) return;
    const c = cat, q = search.value.trim().toLocaleLowerCase();
    visible = c.datasets.filter((d) => (!category || d.category === category) && (!freq || d.freq === freq) && (!source || d.source === source)
      && (!q || [d.id, ...d.title, d.source, ...d.about, ...d.keywords, L(c.categories.find((x) => x.id === d.category)?.label)].some((s) => s.toLocaleLowerCase().includes(q))));
    if (!checking) count.textContent = t(`${visible.length} datasets`, `${visible.length} datasets`);
    fill(tabs, tabsRow([["", t("Todos", "All")], ...c.categories.map((x) => [x.id, L(x.label)])].map(([id, label], i) => ({ label, n: i + 1, on: id === category, run: () => { category = id; draw(); } }))));
    const opts = (now: string, list: [string, string][], set: (x: string) => void): MenuItem[] => list.map(([id, label]) => ({ label, checked: id === now, run: () => { set(id); draw(); } }));
    fill(picks, search, pickField(freq ? L(FREQ_NAME[freq]) : t("Todas as frequências", "All frequencies"), () => opts(freq, [["", t("Todas as frequências", "All frequencies")], ...c.freqs.map((x) => [x.id, L(x.label)] as [string, string])], (x) => { freq = x; })),
      pickField(source || t("Todas as fontes", "All sources"), () => opts(source, [["", t("Todas as fontes", "All sources")], ...[...new Set(c.datasets.map((d) => d.source))].sort().map((x) => [x, x] as [string, string])], (x) => { source = x; })), count);
    fill(grid, visible.length ? table(visible, cols, { sortable: true, onRow: (d) => v.run(`DSET ${d.id}`) }) : el("div", { class: "empty" }, t("Nenhum dataset encontrado.", "No matching datasets.")));
  }
}

// ------------------------------------------------------------------ one dataset

function renderDataset(v: View, from: Partial<SavedView> & { args: Record<string, string> }) {
  const st: Omit<SavedView, "name"> = { id: from.id!, tab: from.tab ?? "", measure: (from.measure ?? "").toLowerCase(), rows: (from.rows ?? "").toLowerCase(), cols: (from.cols ?? "period").toLowerCase(), freq: from.freq ?? "", start: from.start ?? "", end: from.end ?? "", f: from.f ?? "", args: from.args, chart: !!from.chart };
  let sel = parseFilter(st.f), data: Pivot | null = null, audit: Audit | null = null, seq = 0, query = "", newest = true, kind: "lines" | "stack" = "lines", dialogOpen = false;
  let sort: { col: number | "label" | null; dir: 1 | -1 } = { col: null, dir: -1 };
  let lastTab = st.tab === "audit" ? "" : st.tab;  // the tab the Audit tab speaks of
  const closed = new Set<string>(), picked = new Set<string>();
  const tool = el("div"), titleRow = el("div", { class: "dset-title" }), tabs = el("div"), ctl = el("div", { class: "dset-ctl" });
  const stage = el("div", { class: "dset-stage" }), foot = el("div", { class: "dset-foot" }), layer = el("div", { class: "dset-layer", hidden: true });
  v.tool.replaceChildren(head(tool, titleRow, tabs, ctl));
  v.body.replaceChildren(el("div", { class: "dset-workspace view" }, stage, foot, layer));
  v.subtitle(st.id);
  v.onDispose(onThemeChange(() => { if (st.chart && data) drawBody(); }));
  numberKeys(v, (n) => {
    const list = data?.tabs ?? audit?.tabs ?? [];
    if (n >= 1 && n <= list.length) { setTab(list[n - 1].id); return true; }
    if ([96, 97, 98, 99].includes(n)) { setTimeout(() => v.tool.querySelector<HTMLElement>(`.fa-bar [data-n="${n}"]`)?.click()); return true; }
    return false;
  });
  v.setExport(() => {
    if (st.tab === "audit" && audit) return { name: `dset_${st.id}_audit`, header: [t("Seção", "Section"), t("Item", "Item"), t("Período", "Period"), t("Calculado", "Computed"), t("Publicado", "Published"), t("Diferença", "Difference")], rows: [...audit.checks.map((c) => ["check", L(c.label), c.period, c.ours, c.published, c.diff]), ...audit.revisions.map((r) => ["revision", r.seen, r.period, r.new, r.old, r.new - r.old]), ...audit.series_list.map((s) => ["series", `${s.id} ${s.name}`, "", null, null, null])] };
    if (!data) return { name: `dset_${st.id}`, header: [], rows: [] };
    const order = colOrder(data.columns.length, newest), shown = shownRows(), sums = shown.some((r) => r.sum != null);
    return { name: `dset_${st.id}_${st.tab || data.tab}_${data.measure}_${data.last ?? ""}`, header: [L(data.row_labels[data.rows_dim]), ...order.map((i) => `${L(data!.columns[i].label)}${data!.columns[i].partial ? "*" : ""}`), ...(sums ? ["Σ"] : [])], rows: csvRows(shown, order, L) };
  });
  // charts are rebuilt on every redraw: each one is released before the next, and all of them with the panel
  const charts: (() => void)[] = [];
  const clearCharts = () => { for (const f of charts.splice(0)) f(); };
  v.onDispose(clearCharts);
  const chartView: View = Object.assign(Object.create(v) as View, { onDispose: (f: () => void) => { charts.push(f); } });
  void run();

  // ------------------------------------------------------------------ loading

  function params(): string {
    st.f = filterText(sel);
    return `?${qs({ tab: st.tab === "audit" ? "" : st.tab, measure: st.measure, rows: st.rows, cols: st.cols === "period" ? "" : st.cols, freq: st.freq, start: st.start, end: st.end, f: st.f, ...st.args })}`;
  }

  async function run() {
    const my = ++seq;
    v.ctx.tails = viewTails(st);
    closeDialog();
    if (!data && !audit) { chrome(); fill(stage, el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "80%" } }), el("div", { style: { width: "60%" } }))); fill(foot, el("span", {}, t("Lendo a fonte… a primeira abertura baixa o arquivo do publicador.", "Reading the source… the first opening downloads the publisher's file."))); } else stage.classList.add("busy");
    try {
      if (st.tab === "audit") {
        audit = await api<Audit>(`/api/dset/${st.id}/audit?${qs({ tab: lastTab, ...st.args })}`, { signal: v.signal, timeoutMs: 180_000 });
        if (my !== seq) return;
        status(audit);
      } else {
        const got = await api<Pivot>(`/api/dset/${st.id}${params()}`, { signal: v.signal, timeoutMs: 180_000 });
        if (my !== seq) return;
        data = got;
        Object.assign(st, { tab: got.tab, measure: got.measure, rows: got.rows_dim, cols: got.cols_dim, freq: got.cols_dim === "period" ? got.freq_now : st.freq, args: got.args_now });
        lastTab = got.tab;
        if (typeof sort.col === "number" && sort.col >= got.columns.length) sort = { col: null, dir: -1 };
        v.ctx.tails = viewTails(st);
        status(got);
      }
      chrome();
      drawBody();
    } catch (e) {
      if ((e as any)?.name === "AbortError" || my !== seq) return;
      fill(stage, el("div", { class: "err", role: "alert" }, el("strong", {}, t(`${st.id} não carregou`, `${st.id} did not load`)), el("div", {}, e instanceof Error ? e.message : String(e)),
        el("div", {}, el("button", { type: "button", class: "btn sm primary", onclick: () => void run() }, t("Tentar de novo", "Retry")), el("button", { type: "button", class: "btn sm", onclick: reset }, t("Visão padrão", "Default view")), el("button", { type: "button", class: "btn sm", onclick: () => v.run("DSET") }, t("Biblioteca", "Library")))));
      v.status({ badge: "error", badgeText: t("erro", "error") });
    } finally { stage.classList.remove("busy"); }
  }

  function status(d: Pivot | Audit) {
    v.status({ source: d.source_now, event: d.last, published: d.published, ingested: d.ingested_now, base: "unit" in d ? L(d.unit) : undefined, ...sourceBadge(d.source_now, d.ingested_now, 60 * 24 * 8, d.stale) });
  }

  function setTab(id: string) {
    if (id === st.tab) return;
    st.tab = id;
    if (id !== "audit") { if (id !== lastTab) { st.measure = st.rows = ""; st.cols = "period"; sel = {}; sort = { col: null, dir: -1 }; picked.clear(); closed.clear(); } data = null; }
    audit = null;
    void run();
  }
  function reset() {
    Object.assign(st, { tab: "", measure: "", rows: "", cols: "period", freq: "", start: "", end: "", f: "", args: {}, chart: false });
    sel = {}; sort = { col: null, dir: -1 }; picked.clear(); closed.clear(); query = ""; data = null; audit = null; lastTab = "";
    void run();
  }

  // ------------------------------------------------------------------ chrome

  function chrome() {
    const c: Card | null = data ?? audit;
    fill(tool, redBar({
      acts: [menuAct(96, t("Ações", "Actions"), actions), menuAct(97, t("Visões", "Views"), views), actBtn(98, t("Informações do dataset", "Dataset Information"), info, { disabled: !c }), actBtn(99, t("Exportar", "Export"), () => v.exportCsv?.(), { disabled: !c })],
      right: [t("Biblioteca de datasets: visões", "Dataset Library: Dataset Views")],
    }));
    if (!c) { fill(titleRow, el("span", {}, st.id)); fill(tabs); fill(ctl); return; }
    const url = data?.url_now ?? audit?.url_now ?? c.url;
    fill(titleRow, el("span", { class: "dset-name" }, `${L(c.title)} | ${t("Atalho", "Shortcut")}: DSET ${c.id}`), el("a", { class: "dset-owner", href: url, target: "_blank", rel: "noopener" }, `${t("Dono dos dados", "View Owner")}: ${c.source}`));
    fill(tabs, tabsRow(c.tabs.map((x, i) => ({ label: L(x.label), n: i + 1, on: x.id === st.tab, run: () => setTab(x.id) }))));
    if (st.tab === "audit" || !data) { fill(ctl); return; }
    const d = data;
    const item = (label: string, on: boolean, run: () => void, o: Partial<MenuItem> = {}): MenuItem => ({ label, checked: on, run, ...o });
    const dimLabel = (id: string) => t(`Por ${L(d.row_labels[id])}`, `By ${L(d.row_labels[id])}`);
    const measure = pickField(L(d.measures.find((m) => m.id === d.measure)!.label), () => d.measures.map((m) => item(`${L(m.label)}`, m.id === d.measure, () => { st.measure = m.id; void run(); })), "dset-p");
    const rows = pickField(dimLabel(d.rows_dim), () => d.row_dims.map((x) => item(dimLabel(x), x === d.rows_dim, () => { if (st.cols === x) st.cols = "period"; st.rows = x; delete sel[x]; sort = { col: null, dir: -1 }; picked.clear(); void run(); })), "dset-p");
    const colName = d.cols_dim === "period" ? L(FREQS[d.freq_now]) : dimLabel(d.cols_dim);
    const cols = pickField(colName, () => [...d.freqs.map((f) => item(L(FREQS[f]), d.cols_dim === "period" && f === d.freq_now, () => { st.cols = "period"; st.freq = f; void run(); })),
      ...d.dims.filter((x) => x.id !== d.rows_dim && !x.fixed && x.members.length <= 60).map((x, i) => item(dimLabel(x.id), x.id === d.cols_dim, () => { st.cols = x.id; void run(); }, { sep: i === 0 }))], "dset-p");
    // breadcrumb: the dataset, the tab, then every filter in force with its x
    const crumbs: HTMLElement[] = [el("span", { class: "dset-cr" }, d.id), el("span", { class: "dset-cr" }, L(d.tabs.find((x) => x.id === d.tab)!.label))];
    for (const x of d.dims) for (const k of sel[x.id] ?? []) crumbs.push(el("span", { class: "dset-cr" }, nameOf(x, k), el("button", { type: "button", "aria-label": t("Remover filtro", "Remove filter"), onclick: () => { sel[x.id] = (sel[x.id] ?? []).filter((y) => y !== k); if (!sel[x.id].length) delete sel[x.id]; void run(); } }, "×")));
    for (const x of d.dims) if (x.single && !(sel[x.id] ?? []).length && x.id !== d.rows_dim && x.id !== d.cols_dim && !x.fixed) crumbs.push(el("span", { class: "dset-cr auto", title: t("Escolha única: estes itens não se somam", "Single choice: these items do not add up") }, x.selected.map((k) => nameOf(x, k)).join(", ")));
    // filters
    const picks: HTMLElement[] = d.args.map((a) => pickField(L(a.options.find((o) => o[0] === d.args_now[a.id])?.[1] ?? d.args_now[a.id]), () => a.options.map((o) => item(L(o[1]), o[0] === d.args_now[a.id], () => { st.args = { ...d.args_now, [a.id]: o[0] }; sel = {}; st.rows = st.cols === "period" ? st.rows : ""; st.cols = "period"; picked.clear(); data = null; void run(); })), "dset-p"));
    for (const x of d.dims) if (!x.fixed) picks.push(filterPick(x));
    if (d.id === "LNGJ") picks.push(el("button", { type: "button", class: "field sm fa-pick dset-p", disabled: true, title: t("Tipo de navio e cargas em trânsito vêm de rastreamento AIS pago; a EIA publica só o país de destino declarado.", "Vessel type and cargoes in transit come from paid AIS tracking; the EIA publishes only the declared destination country.") }, t("Qualquer tipo de navio (sem fonte aberta)", "Any Vessel Type (no free source)")));
    const dateIn = (which: "start" | "end") => {
      const edge = which === "start" ? d.columns[0] : d.columns[d.columns.length - 1];
      const shown = st[which] || (d.cols_dim === "period" && edge ? asDay(String(L(edge.label)), which === "end") : "");
      const i = el("input", { type: "date", class: "bb-amber-input dset-date", value: shown, "aria-label": which === "start" ? t("Início", "Start") : t("Fim", "End"), onkeydown: (e: KeyboardEvent) => e.stopPropagation(), onchange: () => { if (i.value && !i.checkValidity()) return; st[which] = i.value; if (which === "start" && !st.end && d.last) st.end = ""; void run(); } }) as HTMLInputElement;
      return i;
    };
    const range = [["12M", 12], ["24M", 24], [t("5A", "5Y"), 60], [t("Tudo", "All"), 0]] as [string, number][];
    const radio = (chart: boolean, label: string) => el("label", { class: "dset-radio" }, el("input", { type: "radio", name: `dset-${v.panelId}`, checked: st.chart === chart, onchange: () => { st.chart = chart; v.ctx.tails = viewTails(st); chrome(); drawBody(); } }), label);
    fill(ctl,
      el("div", { class: "dset-row" }, el("span", { class: "k" }, t("Visão", "View")), measure, rows, cols),
      el("div", { class: "dset-row crumbs" }, crumbs, Object.keys(sel).length ? el("button", { type: "button", class: "btn sm ghost", onclick: () => { sel = {}; void run(); } }, t("Limpar filtros", "Clear filters")) : null),
      picks.length ? el("div", { class: "dset-row" }, picks) : null,
      el("div", { class: "dset-row" }, el("span", { class: "k" }, t("Intervalo", "Date Range")), dateIn("start"), el("span", {}, "-"), dateIn("end"),
        seg(range.map(([label, m]) => ({ label, on: false, run: () => { st.end = ""; st.start = m ? monthsBack(d.last, m) : "1900-01-01"; void run(); } }))),
        st.start || st.end ? el("button", { type: "button", class: "btn sm ghost", onclick: () => { st.start = st.end = ""; void run(); } }, t("Padrão", "Default")) : null),
      el("div", { class: "dset-row" }, radio(false, t("Dados", "Data")), radio(true, t("Gráfico", "Chart")),
        st.chart ? seg([{ label: t("Linhas", "Lines"), on: kind === "lines", run: () => { kind = "lines"; chrome(); drawBody(); } }, { label: t("Empilhado", "Stacked"), on: kind === "stack", run: () => { kind = "stack"; chrome(); drawBody(); } }]) : el("button", { type: "button", class: "btn sm ghost", onclick: () => { newest = !newest; drawBody(); } }, newest ? t("Recente primeiro", "Newest first") : t("Antigo primeiro", "Oldest first")),
        el("span", { class: "dset-gap" }), el("span", { class: "muted" }, L(d.unit)),
        (() => { const i = el("input", { class: "field sm dset-find", type: "search", value: query, placeholder: t("Filtrar linhas", "Filter rows"), "aria-label": t("Filtrar linhas", "Filter rows"), oninput: () => { query = i.value; drawBody(); } }) as HTMLInputElement; return i; })()));
  }

  const asDay = (p: string, end: boolean): string => {
    if (/^\d{4}-\d{2}-\d{2}$/.test(p)) return p;
    if (/^\d{4}-\d{2}$/.test(p)) return end ? new Date(Date.UTC(Number(p.slice(0, 4)), Number(p.slice(5, 7)), 0)).toISOString().slice(0, 10) : `${p}-01`;
    if (/^\d{4}-Q\d$/.test(p)) { const q = Number(p.slice(6)); return end ? new Date(Date.UTC(Number(p.slice(0, 4)), q * 3, 0)).toISOString().slice(0, 10) : `${p.slice(0, 4)}-${String(q * 3 - 2).padStart(2, "0")}-01`; }
    return /^\d{4}$/.test(p) ? (end ? `${p}-12-31` : `${p}-01-01`) : "";
  };
  const monthsBack = (last: string | null, m: number): string => {
    const d = new Date(`${asDay(last ?? "", true) || new Date().toISOString().slice(0, 10)}T00:00:00Z`);
    return new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() - m + 1, 1)).toISOString().slice(0, 10);
  };
  const nameOf = (x: Dim, k: string) => L(k.startsWith("g:") ? x.groups.find((g) => g.key === k)?.label ?? k : x.members.find((m) => m.key === k)?.label ?? k);

  function filterPick(x: Dim): HTMLElement {
    const now = sel[x.id] ?? [];
    const text = now.length ? (now.length === 1 ? nameOf(x, now[0]) : `${L(x.label)}: ${now.length}`) : x.single ? `${L(x.label)}: ${x.selected.length ? x.selected.map((k) => nameOf(x, k)).join(", ") : t("todos", "all")}` : `${t("Qualquer", "Any")} ${L(x.label)}`;
    const btn: HTMLElement = el("button", { type: "button", class: "field sm fa-pick dset-p", "aria-haspopup": "dialog", onclick: () => filterDialog(x) }, el("span", { class: "fa-fld" }, text), chevron("fa-arrow"));
    return btn;
  }

  /** Members of a dimension with a search box; single-choice dimensions pick one, the others any number (and whole groups). */
  function filterDialog(x: Dim) {
    const chosen = new Set(sel[x.id] ?? []);
    const find = el("input", { class: "field sm", type: "search", placeholder: t("Buscar", "Search"), "aria-label": t("Buscar", "Search"), oninput: () => paint() }) as HTMLInputElement;
    const list = el("div", { class: "dset-members", role: "listbox", "aria-multiselectable": String(!x.single) });
    const apply = () => { if (chosen.size) sel[x.id] = [...chosen]; else delete sel[x.id]; closeDialog(); void run(); };
    const paint = () => {
      const q = find.value.trim().toLocaleLowerCase();
      const line = (key: string, label: string, cls: string) => {
        const box = el("input", { type: x.single ? "radio" : "checkbox", name: `dsetf-${v.panelId}`, checked: chosen.has(key), onchange: () => { if (x.single) { chosen.clear(); chosen.add(key); apply(); } else if (chosen.has(key)) chosen.delete(key); else chosen.add(key); } });
        return el("label", { class: `dset-m ${cls}` }, box, label);
      };
      fill(list, ...x.groups.filter((g) => !q || L(g.label).toLocaleLowerCase().includes(q)).map((g) => line(g.key, L(g.label), "grp")), ...x.members.filter((m) => !q || L(m.label).toLocaleLowerCase().includes(q) || m.key.toLocaleLowerCase().includes(q)).slice(0, 400).map((m) => line(m.key, L(m.label), "")));
    };
    paint();
    dialog(L(x.label), [find, list], [x.single ? null : el("button", { type: "button", class: "btn sm primary", onclick: apply }, t("Aplicar", "Apply")), el("button", { type: "button", class: "btn sm", onclick: () => { chosen.clear(); apply(); } }, x.single ? t("Padrão", "Default") : t("Todos", "All"))]);
    find.focus();
  }

  // ------------------------------------------------------------------ menus and dialogs

  function dialog(title: string, body: (HTMLElement | null)[], buttons: (HTMLElement | null)[] = []) {
    const box = el("section", { class: "dset-dialog", role: "dialog", "aria-label": title, tabindex: "-1", onkeydown: (e: KeyboardEvent) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeDialog(); } } },
      el("header", {}, title), el("div", { class: "dset-dbody" }, body), el("footer", {}, buttons, el("button", { type: "button", class: "btn sm", onclick: closeDialog }, t("Fechar", "Close"))));
    layer.replaceChildren(box);
    layer.hidden = false;
    dialogOpen = true;
    layer.onclick = (e) => { if (e.target === layer) closeDialog(); };
    box.focus({ preventScroll: true });
  }
  function closeDialog() {
    if (!dialogOpen) return;
    layer.hidden = true;
    layer.replaceChildren();
    dialogOpen = false;
  }

  async function copy(text: string, done: string) {
    try { await navigator.clipboard.writeText(text); toast(done); } catch { dialog(t("Copie o texto", "Copy the text"), [el("textarea", { class: "field dset-copy", readonly: true, rows: "6" }, text)]); }
  }

  function actions(): MenuItem[] {
    return [
      { label: t("Salvar visão…", "Save view…"), disabled: !data, run: saveDialog },
      { label: t("Copiar atalho desta visão", "Copy shortcut of this view"), run: () => void copy(`DSET ${viewTails(st).join(" ")}`, t("Atalho copiado.", "Shortcut copied.")) },
      { label: t("Copiar tabela", "Copy table"), disabled: !data, run: () => { if (data) { const o = colOrder(data.columns.length, newest); void copy(toTsv({ name: "", header: [L(data.row_labels[data.rows_dim]), ...o.map((i) => L(data!.columns[i].label))], rows: csvRows(shownRows(), o, L) }), t("Tabela copiada.", "Table copied.")); } } },
      { label: t("Abrir tudo", "Expand all"), sep: true, run: () => { closed.clear(); drawBody(); } },
      { label: t("Fechar grupos", "Collapse groups"), disabled: !data?.rows.some((r) => r.group), run: () => { for (const r of data!.rows) if (r.group) closed.add(r.key); drawBody(); } },
      { label: t("Tirar as linhas do gráfico", "Clear chart rows"), disabled: !picked.size, run: () => { picked.clear(); drawBody(); } },
      { label: t("Atualizar", "Refresh"), run: () => void run() },
      ...(data?.link ? [{ label: `${data.link} · ${t("Painel relacionado", "Related panel")}`, sep: true, run: () => v.run(data!.link!) }] : []),
      { label: t("Biblioteca de datasets", "Dataset library"), sep: !data?.link, run: () => v.run("DSET") },
    ];
  }

  function saveDialog() {
    const i = el("input", { class: "field", value: `${st.id} ${t("visão", "view")}`, maxlength: "60", "aria-label": t("Nome da visão", "View name") }) as HTMLInputElement;
    const ok = () => {
      const name = i.value.trim();
      if (!name) return;
      st.f = filterText(sel);
      const all = loadPref<SavedView[]>(VIEWS_KEY, []).filter((x) => !(x.id === st.id && x.name === name));
      savePref(VIEWS_KEY, [...all, { ...st, args: { ...st.args }, name }]);
      closeDialog();
      toast(t(`Visão "${name}" salva.`, `View "${name}" saved.`));
    };
    i.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter") ok(); if (e.key === "Escape") closeDialog(); });
    dialog(t("Salvar visão", "Save view"), [el("label", { class: "dset-save" }, t("Nome", "Name"), i)], [el("button", { type: "button", class: "btn sm primary", onclick: ok }, t("Salvar", "Save"))]);
    i.focus(); i.select();
  }

  function apply(x: Omit<SavedView, "name">) {
    Object.assign(st, { ...x, args: { ...x.args } });
    sel = parseFilter(st.f);
    sort = { col: null, dir: -1 }; picked.clear(); data = null; audit = null;
    if (st.tab !== "audit") lastTab = st.tab;
    void run();
  }

  function views(): MenuItem[] {
    const mine = loadPref<SavedView[]>(VIEWS_KEY, []).filter((x) => x.id === st.id);
    const d = data, out: MenuItem[] = [{ label: t("Visão padrão", "Default view"), run: reset }];
    if (d) for (const x of d.row_dims.slice(0, 4)) for (const f of d.freqs.slice(0, 2)) out.push({ label: `${t(`Por ${L(d.row_labels[x])}`, `By ${L(d.row_labels[x])}`)} · ${L(FREQS[f])}`, checked: d.rows_dim === x && d.cols_dim === "period" && d.freq_now === f, run: () => { st.rows = x; st.cols = "period"; st.freq = f; delete sel[x]; void run(); } });
    mine.forEach((x, i) => out.push({ label: x.name, head: i === 0 ? t("Salvas", "Saved") : undefined, sep: i === 0, run: () => apply(x) }));
    if (mine.length) out.push({ label: t("Apagar visões salvas…", "Delete saved views…"), sep: true, run: () => dialog(t("Visões salvas", "Saved views"), mine.map((x) => el("div", { class: "dset-vrow" }, x.name, el("button", { type: "button", class: "btn sm danger", onclick: (e: Event) => { savePref(VIEWS_KEY, loadPref<SavedView[]>(VIEWS_KEY, []).filter((y) => !(y.id === x.id && y.name === x.name))); (e.currentTarget as HTMLElement).parentElement!.remove(); } }, t("Apagar", "Delete"))))) });
    return out;
  }

  function info() {
    const c = data ?? audit;
    if (!c) return;
    const row = (k: string, x: string | null | undefined) => el("div", { class: "dset-kv" }, el("span", { class: "k" }, k), el("span", {}, x || "—"));
    dialog(t("Informações do dataset", "Dataset Information"), [el("div", { class: "dset-it" }, `${c.id} · ${L(c.title)}`), el("p", {}, L(c.about)), row(t("Fonte", "Source"), c.source_now), row(t("Publicação", "Release"), L(c.lag_text)), row(t("Frequência", "Frequency"), L(FREQ_NAME[c.freq])), row(t("Cobertura", "Coverage"), c.first ? `${c.first} – ${c.last}` : null),
      row(t("Defasagem hoje", "Lag today"), c.lag_days == null ? null : t(`${c.lag_days} dias`, `${c.lag_days} days`)), row(t("Publicado pela fonte", "Published by the source"), c.published), row(t("Baixado", "Downloaded"), c.ingested_now ? dateTime(c.ingested_now) : null), row(t("Licença", "Licence"), L(c.license)),
      data ? row(t("Dimensões", "Dimensions"), data.dims.map((x) => `${L(x.label)} (${x.members.length})`).join(" · ")) : null, data ? row(t("Medidas", "Measures"), data.measures.map((m) => `${L(m.label)} [${L(m.unit)}]`).join(" · ")) : null,
      ...c.notes.map((n) => el("p", { class: "muted" }, L(n))), ...c.missing.map((m) => el("p", { class: "down" }, m)), el("p", {}, el("a", { href: c.url_now, target: "_blank", rel: "noopener" }, c.url_now))], [el("button", { type: "button", class: "btn sm", onclick: () => setTab("audit") }, t("Auditoria", "Audit"))]);
  }

  // ------------------------------------------------------------------ body

  const shownRows = (): PivotRow[] => (data ? treeRows(data.rows, data.total, { ...sort, closed, text: L, query }) : []);
  const fmtCell = (x: number | null, d: Pivot) => (x == null ? "" : num(x, d.digits));

  function drawBody() {
    clearCharts();
    if (st.tab === "audit") return drawAudit();
    const d = data;
    if (!d) return;
    const partial = d.columns.filter((c) => c.partial).length, fc = d.columns.filter((c) => c.forecast).length;
    fill(foot, el("span", {}, `${d.source_now} · ${L(d.unit)} · ${t("último", "last")} ${d.last ?? "—"} · ${t("baixado", "downloaded")} ${d.ingested_now ? dateTime(d.ingested_now) : "—"}`),
      partial ? el("span", {}, t("* período incompleto na fonte", "* period incomplete at the source")) : null, fc ? el("span", {}, t("E = estimativa ou projeção da fonte", "E = the source's estimate or projection")) : null, d.time !== "sum" && d.freq_now !== d.freq ? el("span", {}, d.time === "mean" ? t("período maior = média", "longer period = mean") : t("período maior = último valor", "longer period = last value")) : null,
      ...d.notes.map((n) => el("span", {}, L(n))), ...d.missing.map((m) => el("span", { class: "down" }, m)));
    const rows = shownRows();
    if (!rows.length || !d.columns.length) return fill(stage, el("div", { class: "empty" }, t("Nenhum dado com estes filtros e datas.", "No data for these filters and dates."), el("div", {}, el("button", { type: "button", class: "btn sm", onclick: reset }, t("Visão padrão", "Default view")))));
    if (st.chart) return drawChart(d, rows);
    const order = d.cols_dim === "period" ? colOrder(d.columns.length, newest) : colOrder(d.columns.length, false);
    const sums = rows.some((r) => r.sum != null);
    const sortBy = (c: number | "label") => { sort = sort.col === c ? (sort.dir === -1 ? { col: c, dir: 1 } : { col: null, dir: -1 }) : { col: c, dir: c === "label" ? 1 : -1 }; drawBody(); };
    const mark = (c: number | "label") => (sort.col === c ? el("span", { class: "dset-sort" }, sort.dir === -1 ? "↓" : "↑") : null);
    const thead = el("thead", {}, el("tr", {}, el("th", { class: "dset-h0", onclick: () => sortBy("label") }, L(d.row_labels[d.rows_dim]), mark("label")),
      order.map((i) => { const c = d.columns[i]; const lab = d.cols_dim === "period" ? periodLabel(String(L(c.label as any))) : L(c.label as Label); return el("th", { class: `n${sort.col === i ? " on" : ""}`, title: c.partial ? t("período incompleto na fonte", "period incomplete at the source") : c.forecast ? t("estimativa ou projeção da fonte", "the source's estimate or projection") : undefined, onclick: () => sortBy(i) }, lab, c.partial ? "*" : "", c.forecast ? "E" : "", mark(i)); }), sums ? el("th", { class: "n" }, "Σ") : null));
    const body = el("tbody", {}, rows.map((r) => {
      const open = !closed.has(r.key), can = r.group || r.key === "total";
      const name = el("button", { type: "button", class: "dset-rn", title: L(r.label), onclick: (e: Event) => rowMenu(e.currentTarget as HTMLElement, r) }, L(r.label));
      return el("tr", { class: `${r.key === "total" ? "tot" : r.group ? "grp" : ""}${picked.has(r.key) ? " picked" : ""}` }, el("th", { class: "dset-c0" }, el("span", { class: "dset-ind", style: { width: `${r.depth * 12}px` } }), can ? el("button", { type: "button", class: "dset-pm", "aria-expanded": String(open), "aria-label": open ? t("Fechar", "Collapse") : t("Abrir", "Expand"), onclick: () => { if (open) closed.add(r.key); else closed.delete(r.key); drawBody(); } }, open ? "−" : "+") : el("span", { class: "dset-leaf" }), name),
        order.map((i) => { const x = r.values[i]; const before = d.cols_dim === "period" && i > 0 ? pctChange(x, r.values[i - 1]) : null; return el("td", { class: `n${d.columns[i].forecast ? " fc" : ""}`, title: x == null ? undefined : `${L(r.label)} · ${L(d.columns[i].label as any)}: ${num(x, d.digits + 1)} ${L(d.unit)}${before != null ? ` (${before > 0 ? "+" : ""}${pct(before, 1)})` : ""}` }, fmtCell(x, d)); }),
        sums ? el("td", { class: "n sum" }, r.sum == null ? "" : num(r.sum, d.digits)) : null);
    }));
    fill(stage, el("div", { class: "dset-scroll", tabindex: "0" }, el("table", { class: "grid dset-pivot" }, thead, body)));
  }

  function rowMenu(anchor: HTMLElement, r: PivotRow) {
    const d = data!;
    const items: MenuItem[] = [];
    const others = d.row_dims.filter((x) => x !== d.rows_dim);
    const keep = (then?: string) => { if (r.key !== "total") sel[d.rows_dim] = [r.key]; if (then) { if (st.cols === then) st.cols = "period"; st.rows = then; } sort = { col: null, dir: -1 }; picked.clear(); void run(); };
    for (const x of others) items.push({ label: t(`Detalhar por ${L(d.row_labels[x])}`, `Drill down by ${L(d.row_labels[x])}`), run: () => keep(x) });
    if (r.key !== "total") {
      items.push({ label: t("Só esta linha", "Only this row"), run: () => keep() });
      items.push({ label: picked.has(r.key) ? t("Tirar do gráfico", "Remove from chart") : t("Pôr no gráfico", "Add to chart"), checked: picked.has(r.key), sep: true, run: () => { if (picked.has(r.key)) picked.delete(r.key); else picked.add(r.key); drawBody(); } });
    }
    items.push({ label: t("Gráfico desta linha", "Chart this row"), run: () => { picked.clear(); if (r.key !== "total") picked.add(r.key); st.chart = true; chrome(); drawBody(); } });
    if (r.link) items.push({ label: `${r.link} · ${t("Abrir painel", "Open panel")}`, sep: true, run: () => v.run(r.link!) });
    openMenu(anchor, items, { plain: true, cls: "fa-menu" });
  }

  function drawChart(d: Pivot, rows: PivotRow[]) {
    const solo = !picked.size && rows.length === 1 && rows[0].key === "total";
    const list = solo ? [rows[0]] : chartRows(rows, picked);
    const colors = list.map((_, i) => `--series-${(i % 8) + 1}`);
    const legend = el("div", { class: "dset-legend" }, list.map((r, i) => el("button", { type: "button", title: t("Detalhar", "Drill down"), onclick: (e: Event) => rowMenu(e.currentTarget as HTMLElement, r) }, el("i", { style: { background: `var(${colors[i]})` } }), L(r.label))), el("span", { class: "muted" }, picked.size ? t("linhas escolhidas", "picked rows") : t("maiores linhas; escolha outras no menu da linha", "largest rows; pick others in the row menu")));
    if (d.cols_dim !== "period") {
      const max = Math.max(1e-12, ...list.flatMap((r) => r.values.map((x) => Math.abs(x ?? 0))));
      return fill(stage, legend, el("div", { class: "dset-bars" }, d.columns.map((c, i) => el("div", { class: "dset-bar" }, el("span", { class: "nm" }, L(c.label as Label)), el("div", { class: "tr" }, list.map((r, j) => el("div", { class: "b", title: `${L(r.label)}: ${r.values[i] == null ? "—" : num(r.values[i], d.digits)}`, style: { width: `${(Math.abs(r.values[i] ?? 0) / max) * 100}%`, background: `var(${colors[j]})` } })))))));
    }
    const time = (c: PivotCol): Time => asDay(String(L(c.label as any)), false) as Time;
    const ix = d.columns.map((_, i) => i);
    const box = el("div", { class: "dset-chart" });
    const st2 = stack(list, ix);
    fill(stage, legend, kind === "stack" && !st2.ok ? el("p", { class: "muted dset-warn" }, t("Há valores negativos: as linhas não podem ser empilhadas.", "There are negative values: rows cannot be stacked.")) : null, box);
    const chart = makeChart(chartView, box);
    if (kind === "stack" && st2.ok) [...list.keys()].reverse().forEach((j) => chart.addSeries(HistogramSeries, { color: cssVar(colors[j]), priceLineVisible: false, lastValueVisible: false, title: L(list[j].label) }).setData(ix.map((i) => ({ time: time(d.columns[i]), value: st2.tops[j][i] }))));
    else list.forEach((r, j) => chart.addSeries(LineSeries, { color: cssVar(colors[j]), lineWidth: j ? 1 : 2, priceLineVisible: false, title: L(r.label).slice(0, 18) }).setData(ix.flatMap((i) => (r.values[i] == null ? [] : [{ time: time(d.columns[i]), value: r.values[i]! }]))));
    chart.timeScale().fitContent();
  }

  function drawAudit() {
    const a = audit;
    if (!a) return;
    fill(foot, el("span", {}, `${a.source_now} · ${a.n_series} ${t("séries", "series")} · ${t("baixado", "downloaded")} ${a.ingested_now ? dateTime(a.ingested_now) : "—"}`), ...a.missing.map((m) => el("span", { class: "down" }, m)));
    const sec = (title: string, ...kids: (HTMLElement | null)[]) => [boxHead(null, title), ...kids];
    const tol = (c: Audit["checks"][0]) => (c.diff == null || !c.published ? "" : Math.abs(c.diff) <= Math.abs(c.published) * 0.005 ? t("confere (≤0,5%)", "matches (≤0.5%)") : t("difere", "differs"));
    fill(stage, el("div", { class: "dset-audit" },
      ...sec(t("Proveniência", "Provenance"), el("div", { class: "dset-kvs" }, ...[[t("Fonte", "Source"), a.source_now], ["URL", a.url_now], [t("Cobertura", "Coverage"), a.first ? `${a.first} – ${a.last}` : "—"], [t("Defasagem", "Lag"), a.lag_days == null ? "—" : t(`${a.lag_days} dias`, `${a.lag_days} days`)], [t("Publicado pela fonte", "Published by the source"), a.published ?? "—"], [t("Baixado", "Downloaded"), a.ingested_now ? dateTime(a.ingested_now) : "—"], [t("Cópia", "Copy"), a.stale ? t("antiga: a fonte não respondeu", "old: the source did not answer") : t("atual", "current")], [t("Licença", "Licence"), L(a.license)]].map(([k, x]) => el("div", { class: "dset-kv" }, el("span", { class: "k" }, k), el("span", {}, x)))), ...a.notes.map((n) => el("p", { class: "muted" }, L(n)))),
      ...sec(t("Conciliação com os totais do publicador", "Reconciliation with the publisher's totals"), a.checks.length ? table(a.checks, [{ key: "label", label: t("Teste", "Test"), fmt: (_, c) => L(c.label), raw: (c) => L(c.label) }, { key: "period", label: t("Período", "Period") }, { key: "ours", label: t("Soma aqui", "Sum here"), num: true, fmt: (x) => (x == null ? "—" : num(x, 2)) }, { key: "published", label: t("Publicado", "Published"), num: true, fmt: (x) => (x == null ? "—" : num(x, 2)) }, { key: "diff", label: t("Diferença", "Difference"), num: true, fmt: (x) => (x == null ? "—" : num(x, 2)), cls: signClass }, { key: "unit", label: t("Unidade", "Unit") }, { key: "ok", label: t("Resultado", "Result"), fmt: (_, c) => tol(c), raw: (c) => tol(c) }], { kit: false }) : el("p", { class: "muted" }, t("O publicador não divulga um total independente para conferir.", "The publisher gives no independent total to check against."))),
      ...sec(t("Revisões vistas neste computador", "Revisions seen on this computer"), el("p", { class: "muted" }, a.revisions_since ? t(`Comparação a cada novo arquivo desde ${dateTime(a.revisions_since)}.`, `Compared at each new file since ${dateTime(a.revisions_since)}.`) : t("Primeira leitura: as revisões aparecem a partir do próximo arquivo.", "First read: revisions show from the next file on.")), a.revisions.length ? table(a.revisions, [{ key: "period", label: t("Período", "Period") }, { key: "old", label: t("Antes", "Before"), num: true, fmt: (x) => num(x, 2) }, { key: "new", label: t("Agora", "Now"), num: true, fmt: (x) => num(x, 2) }, { key: "d", label: t("Var.", "Chg"), num: true, fmt: (_, r) => num(r.new - r.old, 2), raw: (r) => r.new - r.old }, { key: "seen", label: t("Vista em", "Seen"), fmt: (x) => dateTime(x) }]) : el("p", {}, t("Nenhuma revisão registrada.", "No revision recorded."))),
      ...sec(t("Conversões e regras", "Conversions and rules"), a.conversions.length ? table(a.conversions, [{ key: "measure", label: t("Medida", "Measure"), fmt: (_, c) => L(c.measure), raw: (c) => L(c.measure) }, { key: "unit", label: t("Unidade", "Unit"), fmt: (_, c) => L(c.unit), raw: (c) => L(c.unit) }, { key: "rule", label: t("Regra", "Rule"), fmt: (_, c) => L(c.rule), raw: (c) => L(c.rule) }], { kit: false }) : el("p", { class: "muted" }, t("Valores como publicados.", "Values as published."))),
      ...sec(t(`Séries de origem (${a.series_list.length})`, `Source series (${a.series_list.length})`), a.series_list.length ? table(a.series_list, [{ key: "id", label: "ID" }, { key: "name", label: t("Nome", "Name") }]) : null)));
  }
}
