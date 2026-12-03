// ECTR — PersonalBB Economics Trade: the trade screen in five tabs (Latest, Historical Flows, Trade Concentration,
// Value Added – Flows, Value Added – Sectors) over the worker's /api/econ/trade/* routes (ectr.py: OECD TiVA / IMTS /
// BIMTS, IMF IMTS, US Census, Comex Stat; docs/econ-ectr.md). The header has the home button, the wordmark and title,
// the amber (i) (sources and method) and </> (the equivalent request) buttons and the tab strip; each tab has boxed
// control groups. Value Added – Flows draws an N-column Sankey (layout in ectr-core.ts): amber bars, grey ribbons,
// hover highlights a node's flows with a tooltip, a click on a node makes it the filter. State lives in the tails
// (ECTR <tab> <importer|country> <va country|partner> [<year>] KEY:VALUE…), so every change re-renders through retail.
import { LineSeries, type IChartApi, type Time } from "lightweight-charts";
import { API_BASE, api, ApiError } from "../api";
import { register, registry } from "../command";
import { num, srcText, t } from "../format";
import { numberKeys } from "../screen";
import { settings } from "../state";
import type { View } from "../types";
import { el, fill, sourceBadge, table, toast, type Col } from "../ui";
import { makeChart } from "./charts";
import { docDialog } from "./docdialog";
import * as C from "./ectr-core";
import { SVG_NS, svgAttrs, themeChart, tok } from "./macrokit";
import "./ectr.css";

type St = C.St;
type Go = (patch: Partial<St>) => void;
const en = () => settings.lang === "en";
const L = (x: { label?: string | null; label_pt?: string | null } | null | undefined, dflt = "—") =>
  (x ? (en() ? x.label : x.label_pt || x.label) || x.label || dflt : dflt);

// ------------------------------------------------------------------ reference lists (GET /api/econ/trade/meta)

interface Area { code: string; label: string; label_pt: string; kind: "economy" | "rest" | "aggregate"; groups: string[] }
interface Meta {
  areas: Area[]; industries: C.Industry[]; industry_choices: { code: string; label: string; label_pt: string }[];
  groups: { code: string; label: string; label_pt: string; leaves: string[] }[]; broad: { code: string; label: string; label_pt: string }[];
  columns: { key: string; label: string; label_pt: string }[]; countries: { iso3: string; label: string; label_pt: string }[];
  datasets: { tiva?: { years?: number[]; name?: string; version?: string; url?: string }; bimts?: { years?: number[] | null } };
}
let META: Meta | null = null;
let metaFlight: Promise<Meta> | null = null;
/** The reference lists, fetched once per session (a failure is forgotten, so the next render asks again). */
function getMeta(v: View): Promise<Meta> {
  if (META) return Promise.resolve(META);
  metaFlight ??= poll<Meta>(v, { path: "/api/econ/trade/meta", params: {} }, () => {}).then((m) => (META = m), (e) => { metaFlight = null; throw e; });
  return metaFlight;
}
/** Aggregates offered in the area pickers (the others are regional remainders or overlapping blocs). */
const GROUP_AREAS = ["EU27_2020", "OECD", "WXOECD", "ASEAN", "APEC", "G20", "NAFTA", "MERCOSUR", "EA21"];

// ------------------------------------------------------------------ loading (the worker answers {status:"loading"} first)

const sleep = (ms: number, signal: AbortSignal) => new Promise<void>((res, rej) => {
  const id = setTimeout(res, ms);
  signal.addEventListener("abort", () => { clearTimeout(id); rej(new DOMException("aborted", "AbortError")); }, { once: true });
});

/** GET a tab's answer, asking again while the worker builds it in the background (first download of a selection). */
async function poll<T>(v: View, q: C.Query, onWait: (msg: string, since: number) => void): Promise<T> {
  const url = C.urlOf(q);
  for (let i = 0; i < 90; i++) {
    // a poll number keeps the panel's last-good cache from answering with the earlier "loading" body
    const d = await api<any>(i ? `${url}${url.includes("?") ? "&" : "?"}poll=${i}` : url, { signal: v.signal, timeoutMs: 45_000 });
    if (d?.status !== "loading") return d as T;
    onWait(bi(String(d.message ?? "")), Number(d.since ?? 0));
    await sleep(Math.max(600, Number(d.retry_ms ?? 1500)), v.signal);
  }
  throw new Error(t("A fonte ainda está carregando; tente de novo em instantes.", "The source is still loading; try again in a moment."));
}

/** The waiting line of a tab's data area. */
function waiting(host: HTMLElement, source: string) {
  const msg = el("span", {}, t(`Carregando… (${source})`, `Loading… (${source})`));
  host.replaceChildren(el("div", { class: "ectr-wait", "aria-busy": "true" }, el("span", { class: "ectr-spin", "aria-hidden": "true" }), msg));
  return (text: string, since: number) => { msg.textContent = `${text}${since ? ` · ${Math.round(since)} s` : ""}`; };
}

/** An error inside the tab (the header and the controls stay): message, source and Retry. */
function inlineError(v: View, host: HTMLElement, e: unknown) {
  if ((e as any)?.name === "AbortError") return;
  const msg = bi(e instanceof Error ? e.message : String(e));
  const src = e instanceof ApiError && e.source ? e.source : "";
  const bad = e instanceof ApiError && e.kind === "http" && e.status < 500;
  host.replaceChildren(el("div", { class: "err ectr-err", role: "alert" },
    el("strong", {}, bad ? t("Seleção sem dados", "No data for this selection") : src ? t(`Falha ao consultar ${src}`, `Request to ${src} failed`) : t("Erro", "Error")),
    el("div", {}, msg),
    el("div", { class: "ectr-err-act" }, el("button", { type: "button", class: bad ? "btn sm" : "btn sm primary", onclick: () => (v.reload ? v.reload() : v.retail(v.ctx.tails)) }, t("Tentar de novo", "Retry")))));
  v.status({ source: src || undefined, badge: "error", badgeText: t("erro", "error") });
}

// ------------------------------------------------------------------ formatting

/** A worker text "pt / en" in the UI language (ectr-core pickLang). */
const bi = (msg: string | null | undefined) => C.pickLang(msg, en() ? "en" : "pt");

/** USD million → "US$ 325.6 bn" (pt: "US$ 325,6 bi"). */
function usd(vMn: number | null | undefined, digits = 1): string {
  const s = C.usdScale(vMn);
  if (!s) return "—";
  const unit = { mn: t("mi", "mn"), bn: t("bi", "bn"), tn: t("tri", "tn") }[s[1]];
  return `US$ ${num(s[0], s[1] === "mn" ? 0 : digits)} ${unit}`;
}
const mn = (v: number | null | undefined, d = 1) => num(v, d);
const pctTxt = (v: number | null | undefined, d = 1) => (v == null ? "—" : `${num(v, d)}%`);
const signed = (v: number | null | undefined, d = 1, unit = "%") => (v == null ? "—" : `${v > 0 ? "+" : ""}${num(v, d)}${unit}`);
const dirCls = (v: number | null | undefined) => (v == null || v === 0 ? "" : v > 0 ? "up" : "down");
const MONTHS_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const MONTHS_PT = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"];
function monthText(p: string | null | undefined): string {
  const m = /^(\d{4})-(\d{2})$/.exec(p ?? "");
  if (!m) return p ?? "—";
  return `${(en() ? MONTHS_EN : MONTHS_PT)[Number(m[2]) - 1]} ${m[1]}`;
}

// ------------------------------------------------------------------ controls (boxed groups like the reference)

interface Opt { value: string; label: string; depth?: number }
interface OptGroup { group: string; options: Opt[] }

/** A dark select of the screen; a value not in the list is kept as its own first option. */
function select(value: string, items: (Opt | OptGroup)[], onChange: (v: string) => void, o: { label: string; cls?: string } = { label: "" }): HTMLSelectElement {
  const opt = (x: Opt) => el("option", { value: x.value, selected: x.value === value }, `${"  ".repeat(x.depth ?? 0)}${x.label}`);
  const all = items.flatMap((x) => ("group" in x ? x.options : [x]));
  const kids: HTMLElement[] = all.some((x) => x.value === value) ? [] : [opt({ value, label: value })];
  for (const x of items) kids.push("group" in x ? el("optgroup", { label: x.group }, ...x.options.map(opt)) : opt(x));
  const s = el("select", { class: `ectr-sel ${o.cls ?? ""}`.trim(), "aria-label": o.label, onchange: (e: Event) => onChange((e.target as HTMLSelectElement).value) }, ...kids);
  s.value = value;
  return s;
}

const field = (label: string, control: HTMLElement) => el("label", { class: "ectr-fld" }, el("span", { class: "ectr-fl" }, label), control);
const box = (title: string, ...fields: (HTMLElement | null)[]) => el("fieldset", { class: "ectr-box" }, el("legend", { class: "ectr-bt" }, title), el("div", { class: "ectr-bf" }, ...fields));

/** Year: − select + (the reference's "Data to Display"). */
function yearField(years: number[], cur: number | null, set: (y: number) => void): HTMLElement {
  const ys = [...years].sort((a, b) => a - b);
  const now = cur ?? ys[ys.length - 1] ?? null;
  const step = (dir: -1 | 1) => { const y = C.stepYear(ys, now, dir); if (y != null && y !== now) set(y); };
  const at = now == null ? -1 : ys.indexOf(now);
  return field(t("Ano", "Year"), el("span", { class: "ectr-year" },
    el("button", { type: "button", class: "ectr-step", title: t("Ano anterior", "Previous year"), "aria-label": t("Ano anterior", "Previous year"), disabled: at <= 0, onclick: () => step(-1) }, "−"),
    select(now == null ? "" : String(now), ys.slice().reverse().map((y) => ({ value: String(y), label: String(y) })), (x) => set(Number(x)), { label: t("Ano", "Year"), cls: "ectr-ysel" }),
    el("button", { type: "button", class: "ectr-step", title: t("Ano seguinte", "Next year"), "aria-label": t("Ano seguinte", "Next year"), disabled: at < 0 || at >= ys.length - 1, onclick: () => step(1) }, "+")));
}

function areaItems(meta: Meta | null, withAll: string | null): (Opt | OptGroup)[] {
  const out: (Opt | OptGroup)[] = withAll ? [{ value: "ALL", label: withAll }] : [];
  if (!meta) return out;
  const byLabel = (a: Opt, b: Opt) => a.label.localeCompare(b.label, en() ? "en" : "pt");
  out.push({ group: t("Economias", "Economies"), options: meta.areas.filter((a) => a.kind === "economy").map((a) => ({ value: a.code, label: L(a) })).sort(byLabel) });
  out.push({ group: t("Grupos", "Groups"), options: GROUP_AREAS.map((c) => meta.areas.find((a) => a.code === c)).filter((a): a is Area => !!a).map((a) => ({ value: a.code, label: L(a) })) });
  return out;
}

function countryItems(meta: Meta | null): Opt[] {
  const list = meta?.countries?.length ? meta.countries : C.FALLBACK_COUNTRIES;
  return list.map((c) => ({ value: c.iso3, label: L(c) })).sort((a, b) => a.label.localeCompare(b.label, en() ? "en" : "pt"));
}

function industryItems(meta: Meta | null, first: Opt[]): (Opt | OptGroup)[] {
  if (!meta) return first;
  const tree = C.industryTree(meta.industries);
  return [...first, { group: t("Setores e indústrias (ISIC Rev. 4)", "Sectors and industries (ISIC Rev. 4)"),
                      options: tree.map((x) => ({ value: x.code, label: C.shortLabel(en() ? x.label : x.label_pt), depth: x.depth })) }];
}

/** The three boxes of the two Value Added tabs. */
function vaControls(st: St, go: Go, meta: Meta | null, tab: "VA" | "SECTORS", years: number[]): HTMLElement {
  const choices = (meta?.industry_choices ?? [{ code: "GOODS", label: "All Goods", label_pt: "todos os bens" }]).map((c) => ({ value: c.code, label: cap(L(c)) }));
  const maxTop = tab === "VA" ? 15 : 10;
  const tops = Array.from({ length: maxTop }, (_, i) => ({ value: String(i + 1), label: String(i + 1) }));
  const top = Math.min(maxTop, st.top);
  const row1 = box(t("Regiões comerciais", "Trading Regions"),
    field(t("País do valor adicionado", "Value Added Country"), select(tab === "SECTORS" && st.b === "ALL" ? "CHN" : st.b, areaItems(meta, tab === "VA" ? t("Todos", "All") : null), (x) => go(C.vaCountryPatch(st, x)), { label: t("País do valor adicionado", "Value Added Country"), cls: "w-area" })),
    field(t("Exportador", "Exporter"), select(st.exp, areaItems(meta, t("Todos", "All")), (x) => go(C.exporterPatch(st, x)), { label: t("Exportador", "Exporter"), cls: "w-area" })),
    field(t("Importador", "Importer"), select(st.a, areaItems(meta, t("Todos (mundo)", "All (world)")), (x) => go({ a: x }), { label: t("Importador", "Importer"), cls: "w-area" })));
  const row2a = box(t("Setores", "Sectors"),
    field(t("Setor do valor adicionado", "Value Added Sector"), select(st.vas, industryItems(meta, [{ value: "ALL", label: t("Todos", "All") }]), (x) => go({ vas: x }), { label: t("Setor do valor adicionado", "Value Added Sector"), cls: "w-sec" })),
    field(t("Indústria exportadora", "Exporting Industry"), select(st.ind, industryItems(meta, choices), (x) => go({ ind: x }), { label: t("Indústria exportadora", "Exporting Industry"), cls: "w-ind" })),
    field(tab === "VA" ? "Top" : t("Top exportadores", "Top exporters"), select(String(top), tops, (x) => go({ top: Number(x) }), { label: "Top N", cls: "w-top" })));
  const row2b = box(t("Dados exibidos", "Data to Display"), yearField(years, st.year, (y) => go({ year: y })));
  return el("div", { class: "ectr-ctl" }, el("div", { class: "ectr-row" }, row1), el("div", { class: "ectr-row" }, row2a, row2b));
}
const cap = (s: string) => (s ? s[0].toUpperCase() + s.slice(1) : s);

// ------------------------------------------------------------------ header

const SVG = (w: number, h: number, vb: string, d: string, extra: Record<string, string> = {}) => {
  const s = document.createElementNS(SVG_NS, "svg");
  svgAttrs(s, { viewBox: vb, width: w, height: h, "aria-hidden": "true", ...extra });
  const p = document.createElementNS(SVG_NS, "path");
  p.setAttribute("d", d);
  p.setAttribute("fill", "currentColor");
  s.append(p);
  return s as unknown as HTMLElement;
};
const HOUSE = "M8 1.2 0.8 7.6h2.1V15h3.8v-4.4h2.6V15h3.8V7.6h2.1z";
const INFO = "M8 .8a7.2 7.2 0 1 0 0 14.4A7.2 7.2 0 0 0 8 .8zm.9 11.6H7.1V6.8h1.8zM8 5.6a1.1 1.1 0 1 1 0-2.2 1.1 1.1 0 0 1 0 2.2z";

const TAB_LABEL: Record<C.Tab, [string, string]> = {
  LATEST: ["Mais recente", "Latest"], HIST: ["Fluxos históricos", "Historical Flows"], CONC: ["Concentração do comércio", "Trade Concentration"],
  VA: ["Valor adicionado - Fluxos", "Value Added - Flows"], SECTORS: ["Valor adicionado - Setores", "Value Added - Sectors"],
};

function header(v: View, st: St, go: Go, ctx: { info: () => void; code: () => void }): HTMLElement {
  const home = registry.has("BECO") ? "BECO" : "ECON";
  const credit = (name: string, role: string) => [el("span", { class: "ectr-cn" }, name), el("span", { class: "ectr-cr" }, ` (${role})`)];
  return el("div", { class: "ectr-head" },
    el("div", { class: "ectr-brand" },
      el("button", { type: "button", class: "ectr-home", title: t(`Início de Economia (${home})`, `Economics home (${home})`), onclick: () => v.run(home) }, SVG(14, 14, "0 0 16 16", HOUSE), el("span", {}, "BECO")),
      el("span", { class: "ectr-logo" }, "PersonalBB"),
      el("span", { class: "ectr-pipe", "aria-hidden": "true" }),
      el("span", { class: "ectr-name" }, t("PersonalBB Economics · Comércio exterior", "PersonalBB Economics Trade"))),
    el("div", { class: "ectr-info" },
      el("button", { type: "button", class: "ectr-ib", title: t("Fontes e método", "Sources and method"), "aria-label": t("Fontes e método", "Sources and method"), onclick: ctx.info }, SVG(16, 16, "0 0 16 16", INFO)),
      el("button", { type: "button", class: "ectr-ib ectr-code", title: t("Consulta equivalente (API / pql)", "Equivalent query (API / pql)"), "aria-label": t("Consulta equivalente", "Equivalent query"), onclick: ctx.code }, "</>"),
      el("span", { class: "ectr-credit" }, el("b", {}, t("Fontes: ", "Sources: ")),
        ...credit("OECD TiVA", t("valor adicionado, modelo", "value added, model")), " ",
        ...credit("OECD IMTS / BIMTS", t("totais, concentração", "totals, concentration")), " ",
        ...credit("IMF IMTS", t("parceiros, histórico", "partners, history")), " ",
        ...credit("US Census · Comex Stat", t("parceiros do mês", "monthly partners")))),
    // not role="tab": appearance.css paints those with the user's tab colour, and the open tab here is amber
    el("div", { class: "ectr-tabs", role: "navigation", "aria-label": t("Abas", "Tabs") }, ...C.TABS.map((x, i) =>
      el("button", { type: "button", class: `ectr-tab${x === st.tab ? " on" : ""}`, "aria-current": x === st.tab ? "page" : undefined, title: `${i + 1} <GO>`,
                     onclick: () => { if (x !== st.tab) go(C.switchTab(st, x)); } }, t(...TAB_LABEL[x])))));
}

/** (i): sources and method of the open tab, from the answer itself. */
function infoDialog(v: View, st: St, d: any | null) {
  const p = (pt: string, en_: string) => el("p", {}, t(pt, en_));
  const method: Record<C.Tab, HTMLElement[]> = {
    VA: [p("Valor adicionado de um país de origem embutido nas importações de bens (ou serviços) de um importador, por exportador e indústria exportadora: OECD TiVA, edição 2026 (IMGRVA; EXGRVA quando o importador é 'Todos' ou há coluna/filtro de setor de origem).",
           "Value added from a source country embedded in an importer's imports of goods (or services), by exporter and exporting industry: OECD TiVA 2026 edition (IMGRVA; EXGRVA when the importer is 'All' or a source-sector column or filter is asked)."),
         p("TiVA é um modelo: estimativas da OCDE a partir de tabelas insumo-produto entre países, não dados aduaneiros. Setor de origem: VA(c,s,e,k,i) = EXGRVA(c,s,e,k) × IMGRVA(i,c,e,k) / EXGRVA(c,_T,e,k) — exato por exportador; os nós UE27, de exportador agregado e Outros são aproximações.",
           "TiVA is a model: OECD estimates from inter-country input-output tables, not customs data. Source sector: VA(c,s,e,k,i) = EXGRVA(c,s,e,k) × IMGRVA(i,c,e,k) / EXGRVA(c,_T,e,k) — exact per exporter; the EU27, aggregate-exporter and Other nodes are approximations."),
         p("Top N por coluna; o resto vira 'Outros'. Valores em US$ milhões; cada coluna soma o total. Passe o mouse num nó ou faixa para ver valores; clique num nó para filtrar por ele.",
           "Top N per column; the rest becomes 'Other'. Values in USD million; every column sums to the total. Hover a node or band for values; click a node to filter by it.")],
    SECTORS: [p("Valor adicionado de um país por indústria de ORIGEM (50 indústrias TiVA, 21 grupos, 6 setores amplos), a matriz origem × indústria exportadora e, por exportador, conteúdo de valor adicionado e parcelas DVA/FVA (MAINLV; FVA = EXGR − DVA).",
                "Value added from one country by SOURCE industry (50 TiVA industries, 21 groups, 6 broad sectors), the source × exporting-industry matrix and, per exporter, the value-added content and DVA/FVA shares (MAINLV; FVA = EXGR − DVA).")],
    LATEST: [p("Último mês de comércio de bens: variação mensal sobre a série dessazonalizada (OECD IMTS), variação anual e acumulado do ano sobre a série sem ajuste. Parceiros: US Census (EUA), Comex Stat (Brasil), FMI IMTS (demais países, ~3 meses de defasagem).",
               "Latest month of goods trade: month-on-month change on the seasonally adjusted series (OECD IMTS), year-on-year and year-to-date on the unadjusted series. Partners: US Census (US), Comex Stat (Brazil), IMF IMTS (other countries, ~3 months behind).")],
    HIST: [p("Séries bilaterais do FMI IMTS (exportações FOB, importações CIF): anual desde 1948, mensal desde 1971. Saldo = exportações − importações (base do FMI). Ranking de parceiros: últimos 25 anos.",
             "Bilateral series from IMF IMTS (exports FOB, imports CIF): annual from 1948, monthly from 1971. Balance = exports − imports (IMF basis). Partner ranking: last 25 years.")],
    CONC: [p("Índice Herfindahl-Hirschman: HHI = Σ s², com s a participação de cada parceiro (ou capítulo HS2) em %; 0-10.000. Faixas (só guia de leitura, limiares DOJ/FTC 2023): < 1.000 não concentrado, 1.000-1.800 moderado, > 1.800 alto. Fonte: OECD BIMTS (balanceado, 1995-2024) ou FMI IMTS.",
             "Herfindahl-Hirschman index: HHI = Σ s², with s each partner's (or HS2 chapter's) share in %; 0-10,000. Bands (a reading aid only, DOJ/FTC 2023 thresholds): < 1,000 unconcentrated, 1,000-1,800 moderate, > 1,800 high. Source: OECD BIMTS (balanced, 1995-2024) or IMF IMTS.")],
  };
  const notes = ((d?.notes ?? []) as string[]).map((n) => el("li", {}, bi(n)));
  const srcs = d?.sources?.length
    ? (d.sources as any[]).map((s) => el("li", {}, `${s.name}${s.as_of ? ` · ${s.as_of}` : ""}${s.url ? ` — ${s.url}` : ""}`))
    : d?.source ? [el("li", {}, `${srcText(en() ? d.source : d.source_pt || d.source)}${d.source_url ? ` — ${d.source_url}` : ""}`)] : [];
  docDialog(v, t("Fontes e método", "Sources and method"), [
    el("div", { class: "ectr-dlg" },
      el("h4", {}, t(...TAB_LABEL[st.tab])), ...method[st.tab],
      srcs.length ? el("h4", {}, t("Fontes desta resposta", "Sources of this answer")) : null, srcs.length ? el("ul", {}, ...srcs) : null,
      d?.edition?.name ? el("p", { class: "ectr-muted" }, `${d.edition.name} (v${d.edition.version})`) : null,
      notes.length ? el("h4", {}, t("Notas", "Notes")) : null, notes.length ? el("ul", {}, ...notes) : null,
      el("p", { class: "ectr-muted" }, t("Calculado pelo PersonalBB. Dados públicos, sem chave. Valores ausentes aparecem como — e nunca como zero.",
                                         "Computed by PersonalBB. Public, keyless data. Missing values read — and never zero.")))],
    [{ label: t("Fechar", "Close"), primary: true, run: () => undefined }]);
}

/** </>: the request behind the open tab, for a notebook or a shell. */
function codeDialog(v: View, st: St) {
  const q = C.queryOf(st);
  const base = API_BASE || location.origin;
  const r = C.requestText(q, base);
  const copy = (text: string) => { void navigator.clipboard?.writeText(text).then(() => toast(t("Copiado", "Copied")), () => toast(t("Não foi possível copiar", "Could not copy"))); };
  const block = (title: string, text: string) => el("div", { class: "ectr-cb" },
    el("div", { class: "ectr-cbh" }, el("b", {}, title), el("button", { type: "button", class: "btn sm", onclick: () => copy(text) }, t("Copiar", "Copy"))),
    el("pre", { class: "ectr-pre" }, text));
  docDialog(v, t("Consulta equivalente", "Equivalent query"), [
    el("div", { class: "ectr-dlg" },
      block(t("Comando", "Command"), `ECTR ${C.toTails(st).join(" ")}`),
      block("HTTP GET", r.url),
      block(t("pql (PBQuant Desktop)", "pql (PBQuant Desktop)"), r.pql),
      el("p", { class: "ectr-muted" }, t("A primeira consulta de uma seleção pode responder {\"status\": \"loading\"}: pergunte de novo depois de retry_ms.",
                                         "The first request of a selection can answer {\"status\": \"loading\"}: ask again after retry_ms.")))],
    [{ label: t("Fechar", "Close"), primary: true, run: () => undefined }]);
}

// ------------------------------------------------------------------ the function

register({
  name: "ECTR",
  title: ["Comércio exterior: fluxos, concentração e valor adicionado", "Trade: flows, concentration and value added"],
  aliases: ["TRADE", "WTRD"],
  tails: ["VA", "FLOWS", "SECTORS", "LATEST", "HIST", "HISTORY", "CONC", "HHI"],
  examples: ["ECTR", "ECTR VA USA CHN 2024", "ECTR LATEST BRA", "ECTR HIST USA CHN", "ECTR CONC USA"],
  usage: "ECTR [VA|SECTORS|LATEST|HIST|CONC] <importador|país> <país do VA|parceiro> [<ano>]",
  help: [
    "PersonalBB Economics Trade, em cinco abas. Mais recente: exportações, importações e saldo de bens do último mês com variação mensal (dessazonalizada, OECD IMTS), anual e no ano, e os principais parceiros (US Census para os EUA, Comex Stat para o Brasil, FMI IMTS para os demais). Fluxos históricos: séries bilaterais do FMI IMTS desde 1948 (anual) ou 1971 (mensal) e o ranking de parceiros em 25 anos. Concentração do comércio: HHI por parceiro ou por capítulo HS2 (OECD BIMTS ou FMI), faixas DOJ/FTC como guia de leitura e o histórico. Valor adicionado - Fluxos: diagrama de Sankey do valor adicionado de um país embutido nas importações de outro, por exportador e indústria exportadora (OECD TiVA 2026, um modelo insumo-produto); escolha as colunas nos botões âmbar, passe o mouse para ver valores e clique num nó para filtrar. Valor adicionado - Setores: o mesmo valor por indústria de origem, a matriz origem × indústria exportadora e o DVA/FVA por exportador. (i) mostra fontes e método; </> mostra a consulta equivalente (HTTP e pql). Teclas 1-5 <GO> abrem as abas. Exemplos: ECTR VA USA CHN 2024, ECTR LATEST BRA, ECTR HIST USA CHN FLOW:M FREQ:M, ECTR CONC USA CFLOW:X BY:PRODUCT.",
    "PersonalBB Economics Trade, in five tabs. Latest: the latest month's goods exports, imports and balance with month-on-month (seasonally adjusted, OECD IMTS), year-on-year and year-to-date changes, and the top partners (US Census for the US, Comex Stat for Brazil, IMF IMTS for the others). Historical Flows: IMF IMTS bilateral series from 1948 (annual) or 1971 (monthly) and the partner ranking over 25 years. Trade Concentration: HHI by partner or by HS2 chapter (OECD BIMTS or IMF), DOJ/FTC bands as a reading aid, and its history. Value Added - Flows: a Sankey of the value added from one country embedded in another's imports, by exporter and exporting industry (OECD TiVA 2026, an input-output model); choose the columns with the amber buttons, hover for values and click a node to filter by it. Value Added - Sectors: the same value by source industry, the source × exporting-industry matrix and DVA/FVA per exporter. (i) shows sources and method; </> shows the equivalent request (HTTP and pql). Keys 1-5 <GO> open the tabs. Examples: ECTR VA USA CHN 2024, ECTR LATEST BRA, ECTR HIST USA CHN FLOW:M FREQ:M, ECTR CONC USA CFLOW:X BY:PRODUCT.",
  ],
  async render(v) {
    const st = C.parseTails(v.ctx.tails);
    const go: Go = (patch) => v.retail(C.toTails({ ...st, ...patch }));
    let answer: any = null;
    const main = el("div", { class: "ectr-main" });
    const root = el("div", { class: "ectr" }, header(v, st, go, { info: () => infoDialog(v, st, answer), code: () => codeDialog(v, st) }), main);
    v.tool.replaceChildren();
    v.body.replaceChildren(root);
    v.subtitle(t(...TAB_LABEL[st.tab]));
    numberKeys(v, (n) => (n >= 1 && n <= C.TABS.length ? (C.TABS[n - 1] !== st.tab && go(C.switchTab(st, C.TABS[n - 1])), true) : false));
    const meta = getMeta(v);
    meta.catch(() => { /* each tab says what it misses */ });
    const done = (d: any, ttlMin: number) => {
      answer = d;
      const src = srcText(en() ? d?.source : d?.source_pt || d?.source) as string | undefined;
      v.status({ source: src, ingested: d?.ingested_at ?? null, ...sourceBadge(src, d?.ingested_at, ttlMin, !!d?.stale) });
    };
    if (st.tab === "VA") await tabVA(v, st, go, main, meta, done);
    else if (st.tab === "SECTORS") await tabSectors(v, st, go, main, meta, done);
    else if (st.tab === "LATEST") await tabLatest(v, st, go, main, meta, done);
    else if (st.tab === "HIST") await tabHist(v, st, go, main, meta, done);
    else await tabConc(v, st, go, main, meta, done);
  },
});

type Done = (d: any, ttlMin: number) => void;

/** Controls drawn at once with the lists at hand, then again when the reference lists arrive. */
function liveControls(v: View, host: HTMLElement, meta: Promise<Meta>, build: (m: Meta | null) => HTMLElement) {
  fill(host, build(META));
  if (!META) meta.then((m) => { if (!v.signal.aborted) fill(host, build(m)); }, () => { /* lists stay as they are */ });
}

function footer(d: any, extra: (HTMLElement | null)[] = []): HTMLElement {
  const notes = ((d?.notes ?? []) as string[]).map((n) => el("li", {}, bi(n)));
  const errs = ((d?.errors ?? []) as any[]).map((e) => el("li", { class: "down" }, bi(typeof e === "string" ? e : e?.error ?? JSON.stringify(e))));
  return el("div", { class: "ectr-foot" }, ...extra,
    notes.length || errs.length ? el("ul", { class: "ectr-notes" }, ...notes, ...errs) : null,
    d?.source ? el("div", { class: "ectr-src" }, srcText(en() ? d.source : d.source_pt || d.source)) : null);
}

// ------------------------------------------------------------------ Value Added – Flows

async function tabVA(v: View, st: St, go: Go, main: HTMLElement, meta: Promise<Meta>, done: Done) {
  const ctl = el("div");
  const toggles = el("div", { class: "ectr-tg", role: "group", "aria-label": t("Colunas do diagrama", "Diagram columns") });
  const title = el("div", { class: "ectr-title" });
  const stage = el("div", { class: "ectr-stage" });
  const foot = el("div");
  fill(main, ctl, toggles, title, stage, foot);
  main.classList.add("ectr-fill");
  let years: number[] = META?.datasets?.tiva?.years ?? [];
  let cs = st;
  const drawCtl = (m: Meta | null) => vaControls(cs, go, m, "VA", years.length ? years : m?.datasets?.tiva?.years ?? []);
  liveControls(v, ctl, meta, drawCtl);
  const colLabel = (k: string) => {
    const c = (META?.columns ?? []).find((x) => x.key === k);
    return c ? L(c) : ({ va: t("País do valor adicionado", "Value Added Country"), vasec: t("Setor do valor adicionado", "Value Added Sector"),
                         vaind: t("Indústria do valor adicionado", "Value Added Industry"), exp: t("Exportador", "Exporter"), ind: t("Indústria exportadora", "Exporting Industry"),
                         expsec: t("Setor exportador", "Export Sector"), imp: t("Importador", "Importer") } as Record<string, string>)[k];
  };
  fill(toggles, ...C.COLS.map((k) => {
    const on = st.cols.includes(k);
    return el("button", { type: "button", class: `ectr-col${on ? " on" : ""}`, "aria-pressed": String(on),
                          title: on ? t("Tirar esta coluna do diagrama", "Remove this column from the diagram") : t("Mostrar esta coluna", "Show this column"),
                          onclick: () => {
                            const next = on ? st.cols.filter((c) => c !== k) : C.COLS.filter((c) => c === k || st.cols.includes(c));
                            if (next.length < 2) { toast(t("O diagrama precisa de ao menos duas colunas", "The diagram needs at least two columns")); return; }
                            go({ cols: next });
                          } }, colLabel(k));
  }));
  const wait = waiting(stage, "OECD TiVA");
  let d: any;
  try {
    d = await poll<any>(v, C.queryOf(st), wait);
  } catch (e) { inlineError(v, stage, e); return; }
  if (v.signal.aborted) return;
  if (d.years_available?.length && !years.length) years = d.years_available;
  // the worker's normalised codes (ISO2 or names in the tails become ISO3) for the pickers
  const p = d.params ?? {};
  cs = { ...st, a: p.importer ?? st.a, b: p.va ?? st.b, exp: p.exporter ?? st.exp, ind: p.industry ?? st.ind, vas: p.va_sector ?? st.vas };
  fill(ctl, drawCtl(META));
  title.textContent = en() ? d.title : d.title_pt || d.title;
  const nodes: C.SkNode[] = (d.nodes ?? []).map((n: any) => ({ ...n, label: L(n, n.code) }));
  if (!nodes.length) { stage.replaceChildren(el("div", { class: "empty" }, t("Sem fluxos para esta seleção.", "No flows for this selection."))); done(d, 24 * 60); return; }
  drawSankey(v, stage, d, nodes, go, st, colLabel);
  fill(foot, footer(d, [el("div", { class: "ectr-legend" },
    el("span", { class: "ectr-badge" }, t("MODELO", "MODEL")), " ",
    t(`OECD TiVA ${d.edition?.version ? `v${d.edition.version} ` : ""}· ${d.year} · US$ milhões · total ${usd(d.total)} · ${bi(d.other_rule ?? "")}`,
      `OECD TiVA ${d.edition?.version ? `v${d.edition.version} ` : ""}· ${d.year} · USD million · total ${usd(d.total)} · ${bi(d.other_rule ?? "")}`))]));
  v.setExport(() => ({
    name: `ectr_va_${d.params?.importer ?? st.a}_${d.params?.va ?? st.b}_${d.year}`,
    header: [t("De (coluna)", "From (column)"), t("De", "From"), t("Para (coluna)", "To (column)"), t("Para", "To"), t("Valor (US$ mi)", "Value (USD mn)"), t("% do total", "% of total")],
    rows: (d.links as any[]).map((l) => {
      const s = nodes.find((n) => n.id === l.source), g = nodes.find((n) => n.id === l.target);
      return [colLabel(s?.col ?? ""), s?.label ?? l.source, colLabel(g?.col ?? ""), g?.label ?? l.target, l.value, d.total ? Math.round((l.value / d.total) * 10000) / 100 : null];
    }),
  }));
  done(d, 30 * 24 * 60);
}

/** The Sankey in an SVG sized to the stage (redrawn when the panel resizes). */
function drawSankey(v: View, host: HTMLElement, d: any, nodes: C.SkNode[], go: Go, st: St, colLabel: (k: string) => string) {
  const svg = document.createElementNS(SVG_NS, "svg") as SVGSVGElement;
  svg.setAttribute("class", "ectr-sk");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", en() ? d.title : d.title_pt || d.title);
  const tip = el("div", { class: "ectr-tip", role: "tooltip", hidden: true });
  host.replaceChildren(svg as unknown as HTMLElement, tip);
  const total = Number(d.total) || 0;
  const colKeys: string[] = (d.columns ?? []).map((c: any) => c.key);
  const share = (x: number) => (total > 0 ? `${num((x / total) * 100, 1)}%` : "—");
  const add = (tag: string, attrs: Record<string, string | number | null | undefined>, parent: Element, text?: string) => {
    const e = svgAttrs(document.createElementNS(SVG_NS, tag), attrs);
    if (text != null) e.textContent = text;
    parent.append(e);
    return e as SVGElement;
  };
  const showTip = (e: MouseEvent, html: HTMLElement[]) => {
    tip.replaceChildren(...html);
    tip.hidden = false;
    const r = host.getBoundingClientRect();
    const x = e.clientX - r.left + 14, y = e.clientY - r.top + 12;
    const w = tip.offsetWidth, h = tip.offsetHeight;
    tip.style.left = `${Math.max(4, x + w > r.width - 4 ? x - w - 24 : x)}px`;
    tip.style.top = `${Math.max(4, y + h > r.height - 4 ? y - h - 20 : y)}px`;
  };
  const hideTip = () => { tip.hidden = true; };
  const inds = () => META?.industries ?? [];
  let W = 0, H = 0;
  const draw = () => {
    W = Math.round(host.clientWidth); H = Math.round(host.clientHeight);
    if (W < 120 || H < 120) return;
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.setAttribute("width", String(W));
    svg.setAttribute("height", String(H));
    svg.replaceChildren();
    const fs = 16 * (parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--fs-scale")) || 1);
    const headH = Math.round(fs * 2.6);
    const lay = C.layoutSankey(nodes, d.links ?? [], colKeys, { width: W, height: H, top: headH, bottom: 4, lineH: fs * 1.25 });
    // column headers
    const gh = add("g", { class: "ectr-hd" }, svg);
    lay.cols.forEach((c, i) => {
      const last = i === lay.cols.length - 1 && i > 0;
      add("text", { x: i === 0 ? 0 : last ? W : c.x + c.w / 2, y: fs * 1.05, "text-anchor": i === 0 ? "start" : last ? "end" : "middle" }, gh, colLabel(c.key));
    });
    // ribbons, the thickest first so thin ones stay on top
    const gl = add("g", { class: "ectr-lks" }, svg);
    const linkEls = new Map<C.PLink, SVGElement>();
    for (const l of [...lay.links].sort((a, b) => b.w - a.w)) {
      const p = add("path", { d: l.d, class: "ectr-lk" }, gl);
      linkEls.set(l, p);
      p.addEventListener("mousemove", (e) => {
        svg.classList.add("hov");
        p.classList.add("hl");
        showTip(e, [el("div", { class: "ectr-tt" }, `${l.source.label} → ${l.target.label}`),
          el("div", {}, `${usd(l.value)} · ${share(l.value)} ${t("do total", "of total")}`),
          el("div", { class: "ectr-tm" }, `${colLabel(l.source.col)} → ${colLabel(l.target.col)}`)]);
      });
      p.addEventListener("mouseleave", () => { svg.classList.remove("hov"); p.classList.remove("hl"); hideTip(); });
    }
    // bars and labels
    const gn = add("g", { class: "ectr-nds" }, svg);
    const gt = add("g", { class: "ectr-lbls" }, svg);
    for (const n of lay.nodes) {
      const f0 = C.filterOf(n, inds());
      const f = f0 && C.clickPatch(st, f0) ? f0 : null;  // a click that would change nothing is not offered
      const r = add("rect", { x: n.x, y: n.y, width: n.w, height: Math.max(1, n.h), class: `ectr-nd${n.other ? " other" : ""}${f ? " go" : ""}`, "data-id": n.id,
                              role: f ? "button" : null, tabindex: f ? 0 : null, "aria-label": `${n.label} · ${colLabel(n.col)}: ${usd(n.value)} (${share(n.value ?? 0)})` }, gn);
      const lx = n.side === "right" ? n.x + n.w + 6 : n.x - 6;
      const lbl = add("text", { x: lx, y: n.ly, dy: "0.35em", "text-anchor": n.side === "right" ? "start" : "end", class: `ectr-lbl${f ? " go" : ""}` }, gt, n.label);
      const enter = (e: MouseEvent) => {
        svg.classList.add("hov");
        const chain = C.connected(n.id, lay.links);
        for (const [l, p] of linkEls) p.classList.toggle("hl", l.source === n || l.target === n);
        gn.querySelectorAll<SVGElement>(".ectr-nd").forEach((x, i) => x.classList.toggle("dim", !chain.has(lay.nodes[i].id)));
        gt.querySelectorAll<SVGElement>(".ectr-lbl").forEach((x, i) => x.classList.toggle("dim", !chain.has(lay.nodes[i].id)));
        const ins = lay.links.filter((l) => l.target === n).sort((a, b) => b.value - a.value).slice(0, 4);
        const outs = lay.links.filter((l) => l.source === n).sort((a, b) => b.value - a.value).slice(0, 4);
        const line = (l: C.PLink, other: C.PNode) => el("div", { class: "ectr-tl" }, el("span", {}, other.label), el("span", {}, usd(l.value)));
        showTip(e, [
          el("div", { class: "ectr-tt" }, n.label, el("span", { class: "ectr-tm" }, ` · ${colLabel(n.col)}`)),
          el("div", {}, `${usd(n.value)} · ${share(n.value ?? 0)} ${t("do total", "of total")}${n.rank ? ` · #${n.rank}` : ""}`),
          n.members?.length ? el("div", { class: "ectr-tm" }, t(`${n.members.length} membros`, `${n.members.length} members`)) : null,
          n.other ? el("div", { class: "ectr-tm" }, t("Soma dos que ficaram fora do Top N", "Sum of those outside the Top N")) : null,
          ins.length ? el("div", { class: "ectr-ts" }, t("De", "From")) : null, ...ins.map((l) => line(l, l.source)),
          outs.length ? el("div", { class: "ectr-ts" }, t("Para", "To")) : null, ...outs.map((l) => line(l, l.target)),
          f ? el("div", { class: "ectr-th" }, t("Clique para filtrar", "Click to filter")) : null,
        ].filter(Boolean) as HTMLElement[]);
      };
      const leave = () => {
        svg.classList.remove("hov");
        for (const p of linkEls.values()) p.classList.remove("hl");
        svg.querySelectorAll(".dim").forEach((x) => x.classList.remove("dim"));
        hideTip();
      };
      const click = () => {
        if (!f) return;
        const patch = C.clickPatch(st, f);
        if (patch) go(patch);
      };
      for (const x of [r, lbl]) {
        x.addEventListener("mousemove", enter);
        x.addEventListener("mouseleave", leave);
        x.addEventListener("click", click);
      }
      r.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); e.stopPropagation(); click(); } });
    }
  };
  const ro = new ResizeObserver(() => { if (Math.round(host.clientWidth) !== W || Math.round(host.clientHeight) !== H) draw(); });
  ro.observe(host);
  v.onDispose(() => ro.disconnect());
  draw();
}

// ------------------------------------------------------------------ Value Added – Sectors

async function tabSectors(v: View, st: St, go: Go, main: HTMLElement, meta: Promise<Meta>, done: Done) {
  const ctl = el("div");
  const title = el("div", { class: "ectr-title" });
  const body = el("div", { class: "ectr-body" });
  fill(main, ctl, title, body);
  let years: number[] = META?.datasets?.tiva?.years ?? [];
  let cs = st;
  const drawCtl = (m: Meta | null) => vaControls(cs, go, m, "SECTORS", years.length ? years : m?.datasets?.tiva?.years ?? []);
  liveControls(v, ctl, meta, drawCtl);
  const wait = waiting(body, "OECD TiVA");
  let d: any;
  try { d = await poll<any>(v, C.queryOf(st), wait); } catch (e) { inlineError(v, body, e); return; }
  if (v.signal.aborted) return;
  if (d.years_available?.length && !years.length) years = d.years_available;
  const p = d.params ?? {};
  cs = { ...st, a: p.importer ?? st.a, b: p.va ?? st.b, exp: p.exporter ?? st.exp, ind: p.industry ?? st.ind, vas: p.va_sector ?? st.vas };
  fill(ctl, drawCtl(META));
  title.textContent = en() ? d.title : d.title_pt || d.title;
  let level: "group" | "sector" | "broad" = "group";
  const barsHost = el("div");
  const drawBars = () => {
    const rows: any[] = level === "group" ? d.by_group : level === "sector" ? d.by_sector : d.by_broad;
    fill(barsHost, hbars((rows ?? []).map((r) => ({ label: L(r, r.code), value: r.value, note: pctTxt(r.share), title: r.oecd_label ?? undefined })), { fmt: (x) => usd(x) }));
  };
  const lvlSeg = el("div", { class: "ectr-seg", role: "group" });
  const drawSeg = () => fill(lvlSeg, ...([["group", "Grupos", "Groups"], ["sector", "Indústrias", "Industries"], ["broad", "Setores amplos", "Broad sectors"]] as const).map(([k, pt, en_]) =>
    el("button", { type: "button", class: level === k ? "on" : "", "aria-pressed": String(level === k), onclick: () => { level = k; drawSeg(); drawBars(); } }, t(pt, en_))));
  drawSeg(); drawBars();
  const vaCode = d.params?.va ?? st.b;
  const vaName = L(META?.areas.find((a) => a.code === vaCode) ?? { label: vaCode, label_pt: vaCode });
  const expCols: Col<any>[] = [
    { key: "label", label: t("Exportador", "Exporter"), fmt: (_x, r) => L(r, r.code) },
    { key: "value", label: t("VA (US$ mi)", "VA (USD mn)"), num: true, fmt: (x) => mn(x), width: "96px", headTitle: t(`Valor adicionado de ${vaName} embutido (US$ mi)`, `Value added from ${vaName} embedded (USD mn)`) },
    { key: "share", label: "%", num: true, fmt: (x) => pctTxt(x), width: "56px" },
    { key: "gross_exports", label: t("Export. brutas", "Gross exports"), num: true, fmt: (x) => mn(x), width: "96px", headTitle: t("MAINLV EXGR do exportador ao importador (US$ mi)", "MAINLV EXGR of the exporter to the importer (USD mn)") },
    { key: "va_content_pct", label: t("VA/export. %", "VA share %"), num: true, fmt: (x) => pctTxt(x, 2), width: "86px", headTitle: t(`Valor adicionado de ${vaName} ÷ exportações brutas`, `Value added from ${vaName} ÷ gross exports`) },
    { key: "dva_pct", label: "DVA %", num: true, fmt: (x) => pctTxt(x, 2), width: "64px", headTitle: t("Valor adicionado doméstico nas exportações brutas", "Domestic value added in gross exports") },
    { key: "fva_pct", label: "FVA %", num: true, fmt: (x) => pctTxt(x, 2), width: "64px", headTitle: t("Valor adicionado estrangeiro = EXGR − DVA", "Foreign value added = EXGR − DVA") },
  ];
  const m = d.matrix ?? { rows: [], cols: [], values: [] };
  const maxCell = Math.max(0, ...((m.values ?? []) as (number | null)[][]).flat().map((x) => (typeof x === "number" ? x : 0)));
  const matrix = el("table", { class: "grid ectr-mx" },
    el("thead", {}, el("tr", {}, el("th", { class: "ectr-mx0" }, t("Origem ↓ / exportadora →", "Source ↓ / exporting →")),
      ...(m.cols as any[]).map((c) => el("th", { class: "n", title: L(c, c.code) }, C.shortLabel(L(c, c.code), 16))))),
    el("tbody", {}, ...(m.rows as any[]).map((r, i) => el("tr", {}, el("td", { title: L(r, r.code) }, L(r, r.code)),
      ...(m.cols as any[]).map((_c, j) => {
        const x = m.values?.[i]?.[j];
        const f = typeof x === "number" && maxCell > 0 ? Math.round(Math.sqrt(x / maxCell) * 70) : 0;
        return el("td", { class: "n ectr-hc", style: { "--hx": `${f}%` } as any, title: typeof x === "number" ? usd(x) : "—" }, typeof x === "number" ? num(x, 0) : "—");
      })))));
  fill(body,
    el("div", { class: "ectr-grid2" },
      el("section", { class: "ectr-card" }, el("div", { class: "ectr-ch" }, el("b", {}, t("Valor adicionado por indústria de origem", "Value added by source industry")), lvlSeg), barsHost),
      el("section", { class: "ectr-card" }, el("div", { class: "ectr-ch" }, el("b", {}, t("Por exportador", "By exporter"))),
        el("div", { class: "ectr-scroll" }, table(d.by_exporter ?? [], expCols, { kit: false, fit: true })),
        el("div", { class: "ectr-ch" }, el("b", {}, t("Por indústria exportadora", "By exporting industry"))),
        hbars((d.by_exporting_industry ?? []).map((r: any) => ({ label: L(r, r.code), value: r.value, note: pctTxt(r.share) })), { fmt: (x) => usd(x) }))),
    el("section", { class: "ectr-card" }, el("div", { class: "ectr-ch" }, el("b", {}, t("Matriz: indústria de origem × indústria exportadora (US$ mi)", "Matrix: source industry × exporting industry (USD mn)"))),
      el("div", { class: "ectr-scroll" }, matrix)),
    footer(d, [el("div", { class: "ectr-legend" }, el("span", { class: "ectr-badge" }, t("MODELO", "MODEL")), " ",
      t(`OECD TiVA · ${d.year} · total ${usd(d.total)}`, `OECD TiVA · ${d.year} · total ${usd(d.total)}`))]));
  v.setExport(() => ({
    name: `ectr_vasectors_${d.params?.importer ?? st.a}_${d.params?.va ?? st.b}_${d.year}`,
    header: [t("Código", "Code"), t("Indústria de origem", "Source industry"), t("Grupo", "Group"), t("Valor (US$ mi)", "Value (USD mn)"), "%"],
    rows: (d.by_sector ?? []).map((r: any) => [r.code, L(r, r.code), r.group, r.value, r.share]),
  }));
  done(d, 30 * 24 * 60);
}

/** Horizontal bars: label, bar, value, note (share). */
function hbars(rows: { label: string; value: number | null; note?: string; title?: string }[], o: { fmt: (x: number | null) => string; max?: number; cls?: (i: number) => string }): HTMLElement {
  const max = o.max ?? Math.max(0, ...rows.map((r) => (r.value != null && r.value > 0 ? r.value : 0)));
  return el("div", { class: "ectr-bars" }, ...rows.map((r, i) => el("div", { class: `ectr-bar ${o.cls?.(i) ?? ""}`.trim(), title: r.title },
    el("span", { class: "ectr-bl" }, r.label),
    el("span", { class: "ectr-bt2" }, el("i", { style: { width: `${max > 0 && r.value != null && r.value > 0 ? (r.value / max) * 100 : 0}%` } })),
    el("span", { class: "ectr-bv" }, o.fmt(r.value)),
    el("span", { class: "ectr-bn" }, r.note ?? ""))));
}

// ------------------------------------------------------------------ Latest

async function tabLatest(v: View, st: St, go: Go, main: HTMLElement, meta: Promise<Meta>, done: Done) {
  const ctl = el("div");
  const title = el("div", { class: "ectr-title" });
  const body = el("div", { class: "ectr-body" });
  fill(main, ctl, title, body);
  const country = C.reporterOf(st.a);
  liveControls(v, ctl, meta, (m) => el("div", { class: "ectr-ctl" }, el("div", { class: "ectr-row" },
    box(t("País", "Country"), field(t("País", "Country"), select(country, countryItems(m), (x) => go({ a: x }), { label: t("País", "Country"), cls: "w-area" }))),
    box(t("Dados exibidos", "Data to Display"), field(t("Parceiros", "Partners"),
      select(String(st.ptop), [5, 10, 15, 20, 30, 60].map((n) => ({ value: String(n), label: `Top ${n}` })), (x) => go({ ptop: Number(x) }), { label: t("Parceiros", "Partners"), cls: "w-top" }))))));
  const wait = waiting(body, t("OECD IMTS, US Census, Comex Stat, FMI", "OECD IMTS, US Census, Comex Stat, IMF"));
  let d: any;
  try { d = await poll<any>(v, C.queryOf(st), wait); } catch (e) { inlineError(v, body, e); return; }
  if (v.signal.aborted) return;
  const tot = d.totals;
  const name = L(d, d.country);
  title.textContent = t(`${name}: comércio de bens — ${monthText(tot?.period ?? d.as_of?.partners)}`, `${name} Goods Trade — ${monthText(tot?.period ?? d.as_of?.partners)}`);
  const kpi = (label: string, x: any, bal = false) => el("div", { class: "ectr-kpi" },
    el("div", { class: "ectr-kl" }, label),
    el("div", { class: `ectr-kv ${bal ? dirCls(x?.value) : ""}`.trim() }, usd(x?.value)),
    el("div", { class: "ectr-kg" },
      bal ? el("span", {}, t("Mês ant.", "Prior"), " ", el("b", { class: dirCls(x?.change) }, signed(x?.change == null ? null : x.change / 1000, 1, t(" bi", " bn"))))
        : el("span", {}, t("M/M", "MoM"), " ", el("b", { class: dirCls(x?.mom_pct) }, signed(x?.mom_pct))),
      bal ? el("span", {}, t("A/A", "YoY"), " ", el("b", { class: dirCls(x?.yoy_change) }, signed(x?.yoy_change == null ? null : x.yoy_change / 1000, 1, t(" bi", " bn"))))
        : el("span", {}, t("A/A", "YoY"), " ", el("b", { class: dirCls(x?.yoy_pct) }, signed(x?.yoy_pct))),
      bal ? el("span", {}, t("No ano", "YTD"), " ", el("b", {}, usd(x?.ytd)))
        : el("span", {}, t("No ano", "YTD"), " ", el("b", { class: dirCls(x?.ytd_pct) }, signed(x?.ytd_pct)))));
  const basis = tot ? t(`Variação mensal: ${tot.basis?.month_mom === "SA" ? "dessazonalizada" : "sem ajuste"}; anual e no ano: sem ajuste · ${tot.source ?? ""}`,
                        `MoM: ${tot.basis?.month_mom === "SA" ? "seasonally adjusted" : "not adjusted"}; YoY and YTD: not adjusted · ${tot.source ?? ""}`) : "";
  const p = d.partners ?? {};
  const rows: any[] = p.rows ?? [];
  const cols: Col<any>[] = [
    { key: "rank", label: "#", num: true, width: "34px" },
    { key: "label", label: t("Parceiro", "Partner"), fmt: (_x, r) => L(r, r.code ?? r.iso3) },
    { key: "exports", label: t("Export.", "Exports"), num: true, fmt: (x) => mn(x), width: "78px" },
    { key: "imports", label: t("Import.", "Imports"), num: true, fmt: (x) => mn(x), width: "78px" },
    { key: "balance", label: t("Saldo", "Balance"), num: true, fmt: (x) => mn(x), cls: (x) => dirCls(x), width: "78px" },
    { key: "share_exports", label: t("% export.", "% exp."), num: true, fmt: (x) => pctTxt(x), width: "58px" },
    { key: "share_imports", label: t("% import.", "% imp."), num: true, fmt: (x) => pctTxt(x), width: "58px" },
    { key: "exports_yoy_pct", label: t("Exp. A/A", "Exp. YoY"), num: true, fmt: (x) => signed(x), cls: (x) => dirCls(x), width: "70px" },
    { key: "imports_yoy_pct", label: t("Imp. A/A", "Imp. YoY"), num: true, fmt: (x) => signed(x), cls: (x) => dirCls(x), width: "70px" },
  ];
  const top10 = rows.slice(0, 10);
  const maxPX = Math.max(0, ...top10.map((r) => Math.max(r.exports ?? 0, r.imports ?? 0)));
  const pbars = el("div", { class: "ectr-pb" }, ...top10.map((r) => el("div", { class: "ectr-pbr" },
    el("span", { class: "ectr-bl" }, L(r, r.code ?? r.iso3)),
    el("span", { class: "ectr-pbt" },
      el("i", { class: "x", style: { width: `${maxPX > 0 ? ((r.exports ?? 0) / maxPX) * 100 : 0}%` }, title: `${t("Exportações", "Exports")} ${mn(r.exports)}` }),
      el("i", { class: "m", style: { width: `${maxPX > 0 ? ((r.imports ?? 0) / maxPX) * 100 : 0}%` }, title: `${t("Importações", "Imports")} ${mn(r.imports)}` })))));
  const asOf = el("div", { class: "ectr-asof" },
    el("span", {}, t("Totais: ", "Totals: "), el("b", {}, monthText(d.as_of?.totals))),
    el("span", {}, t("Parceiros: ", "Partners: "), el("b", {}, monthText(d.as_of?.partners)), ` · ${p.source ?? "—"}`));
  fill(body,
    tot ? el("div", { class: "ectr-kpis" }, kpi(t("Exportações", "Exports"), tot.exports), kpi(t("Importações", "Imports"), tot.imports), kpi(t("Saldo", "Balance"), tot.balance, true))
      : el("div", { class: "note" }, t("Totais indisponíveis para este país.", "Totals unavailable for this country.")),
    el("div", { class: "ectr-basis" }, basis), asOf,
    el("div", { class: "ectr-grid2" },
      el("section", { class: "ectr-card" }, el("div", { class: "ectr-ch" }, el("b", {}, t(`Principais parceiros — ${monthText(p.period)} (US$ mi)`, `Top partners — ${monthText(p.period)} (USD mn)`))),
        rows.length ? el("div", { class: "ectr-scroll" }, table(rows, cols, { kit: false, fit: true })) : el("div", { class: "empty" }, t("Sem parceiros publicados.", "No partners published."))),
      el("section", { class: "ectr-card" },
        el("div", { class: "ectr-ch" }, el("b", {}, t("Últimos 25 meses (US$ bi)", "Last 25 months (USD bn)")),
          el("span", { class: "ectr-lg" }, el("i", { class: "x" }), t("Export.", "Exports"), el("i", { class: "m" }), t("Import.", "Imports"), el("i", { class: "b" }), t("Saldo", "Balance"))),
        monthsChart(tot?.series ?? []),
        el("div", { class: "ectr-ch" }, el("b", {}, t("Top 10 parceiros: exportações e importações", "Top 10 partners: exports and imports")),
          el("span", { class: "ectr-lg" }, el("i", { class: "x" }), t("Export.", "Exports"), el("i", { class: "m" }), t("Import.", "Imports"))),
        pbars)),
    footer(d));
  v.setExport(() => ({ name: `ectr_latest_${d.country}_${p.period ?? ""}`, header: cols.map((c) => c.label), rows: rows.map((r) => [r.rank, L(r, r.code), r.exports, r.imports, r.balance, r.share_exports, r.share_imports, r.exports_yoy_pct, r.imports_yoy_pct]) }));
  done(d, 12 * 60);
}

/** The last months as grouped bars (exports, imports) with the balance as a line, in an SVG that scales with its box. */
function monthsChart(series: { period: string; exports: number | null; imports: number | null; balance: number | null }[]): HTMLElement {
  const W = 640, H = 210, l = 44, r = 8, tp = 10, b = 22;
  const s = document.createElementNS(SVG_NS, "svg") as SVGSVGElement;
  s.setAttribute("viewBox", `0 0 ${W} ${H}`);
  s.setAttribute("class", "ectr-mc");
  if (!series.length) return el("div", { class: "empty" }, t("Sem série mensal.", "No monthly series."));
  const vals = series.flatMap((x) => [x.exports, x.imports, x.balance]).filter((x): x is number => typeof x === "number").map((x) => x / 1000);
  const ticks = C.niceTicks(Math.min(0, ...vals), Math.max(0, ...vals), 5);
  const lo = ticks[0], hi = ticks[ticks.length - 1];
  const y = (x: number) => tp + (H - tp - b) * (1 - (x - lo) / (hi - lo || 1));
  const bw = (W - l - r) / series.length;
  const add = (tag: string, a: Record<string, string | number>, text?: string) => { const e = svgAttrs(document.createElementNS(SVG_NS, tag), a); if (text) e.textContent = text; s.append(e); return e; };
  for (const tk of ticks) {
    add("line", { x1: l, x2: W - r, y1: y(tk), y2: y(tk), class: tk === 0 ? "ectr-ax0" : "ectr-gr" });
    add("text", { x: l - 4, y: y(tk), dy: "0.35em", "text-anchor": "end", class: "ectr-tk" }, num(tk, 0));
  }
  series.forEach((x, i) => {
    const x0 = l + i * bw + bw * 0.12, w = bw * 0.36;
    for (const [k, off] of [["exports", 0], ["imports", 1]] as const) {
      const val = x[k];
      if (val == null) continue;
      const v1 = val / 1000;
      add("rect", { x: x0 + off * w, y: Math.min(y(v1), y(0)), width: Math.max(0.5, w - 0.5), height: Math.abs(y(v1) - y(0)), class: k === "exports" ? "ectr-mx-x" : "ectr-mx-m" })
        .appendChild(svgAttrs(document.createElementNS(SVG_NS, "title"), {})).textContent = `${monthText(x.period)} · ${k === "exports" ? t("Exportações", "Exports") : t("Importações", "Imports")} ${usd(val)}`;
    }
    if (i % 3 === 0 || i === series.length - 1) add("text", { x: l + i * bw + bw / 2, y: H - 6, "text-anchor": "middle", class: "ectr-tk" }, monthText(x.period).replace(/ 20(\d\d)$/, " $1"));
  });
  const pts = series.map((x, i) => (x.balance == null ? null : `${(l + i * bw + bw / 2).toFixed(1)},${y(x.balance / 1000).toFixed(1)}`));
  const segs: string[][] = [[]];
  for (const p of pts) { if (p) segs[segs.length - 1].push(p); else if (segs[segs.length - 1].length) segs.push([]); }
  for (const sg of segs) if (sg.length > 1) add("polyline", { points: sg.join(" "), class: "ectr-mx-b" });
  return s as unknown as HTMLElement;
}

// ------------------------------------------------------------------ Historical Flows

async function tabHist(v: View, st: St, go: Go, main: HTMLElement, meta: Promise<Meta>, done: Done) {
  const ctl = el("div");
  const title = el("div", { class: "ectr-title" });
  const body = el("div", { class: "ectr-body" });
  fill(main, ctl, title, body);
  const reporter = C.reporterOf(st.a), partner = C.partnerOf(st.b);
  liveControls(v, ctl, meta, (m) => el("div", { class: "ectr-ctl" }, el("div", { class: "ectr-row" },
    box(t("Parceiros comerciais", "Trading Partners"),
      field(t("Declarante", "Reporter"), select(reporter, countryItems(m), (x) => go({ a: x }), { label: t("Declarante", "Reporter"), cls: "w-area" })),
      field(t("Parceiro", "Partner"), select(partner, [{ value: "ALL", label: t("Mundo", "World") }, { value: "EU", label: t("União Europeia", "European Union") }, ...countryItems(m)], (x) => go({ b: x }), { label: t("Parceiro", "Partner"), cls: "w-area" }))),
    box(t("Dados exibidos", "Data to Display"),
      field(t("Fluxo", "Flow"), select(st.flow, [{ value: "X", label: t("Exportações", "Exports") }, { value: "M", label: t("Importações", "Imports") }, { value: "B", label: t("Saldo", "Balance") }], (x) => go({ flow: x as St["flow"] }), { label: t("Fluxo", "Flow"), cls: "w-top2" })),
      field(t("Frequência", "Frequency"), select(st.freq, [{ value: "A", label: t("Anual", "Annual") }, { value: "Q", label: t("Trimestral", "Quarterly") }, { value: "M", label: t("Mensal", "Monthly") }], (x) => go({ freq: x as St["freq"] }), { label: t("Frequência", "Frequency"), cls: "w-top2" }))))));
  const wait = waiting(body, t("FMI IMTS", "IMF IMTS"));
  let d: any;
  try { d = await poll<any>(v, C.queryOf(st), wait); } catch (e) { inlineError(v, body, e); return; }
  if (v.signal.aborted) return;
  title.textContent = en() ? d.title : d.title_pt || d.title;
  const sm = d.summary ?? {};
  const flowName = { X: t("Exportações", "Exports"), M: t("Importações", "Imports"), B: t("Saldo", "Balance") }[st.flow];
  const chartBox = el("div", { class: "ectr-chart" });
  const rk = d.ranking ?? { years: [], rows: [] };
  let mode: "values" | "shares" | "ranks" = "shares";
  const rkHost = el("div", { class: "ectr-scroll" });
  const years: string[] = rk.years ?? [];
  const showYears = years.slice(-8);
  const drawRank = () => {
    const off = years.length - showYears.length;
    const head = el("tr", {}, el("th", {}, t("Parceiro", "Partner")), ...showYears.map((y) => el("th", { class: "n" }, y)), el("th", { class: "n" }, t("Tendência", "Trend")));
    const body_ = (rk.rows as any[]).map((r) => {
      const arr = mode === "values" ? r.values : mode === "shares" ? r.shares : r.ranks;
      const isPartner = r.iso3 === partner;
      return el("tr", { class: isPartner ? "sel" : "" }, el("td", {}, L(r, r.iso3)),
        ...showYears.map((_y, j) => { const x = arr?.[off + j]; return el("td", { class: "n" }, x == null ? "—" : mode === "values" ? num(x, 0) : mode === "shares" ? pctTxt(x, 2) : `#${x}`); }),
        el("td", { class: "n" }, sparkSvg((r.shares ?? []).map((x: any) => (typeof x === "number" ? x : null)))));
    });
    fill(rkHost, el("table", { class: "grid ectr-rk" }, el("thead", {}, head), el("tbody", {}, ...body_)));
  };
  const seg = el("div", { class: "ectr-seg", role: "group" });
  const drawSeg = () => fill(seg, ...([["values", "Valores", "Values"], ["shares", "Participação", "Shares"], ["ranks", "Posição", "Ranks"]] as const).map(([k, pt, en_]) =>
    el("button", { type: "button", class: mode === k ? "on" : "", "aria-pressed": String(mode === k), onclick: () => { mode = k; drawSeg(); drawRank(); } }, t(pt, en_))));
  drawSeg(); drawRank();
  const basisTxt = { exports: t("exportações", "exports"), imports: t("importações", "imports"), "total trade (exports + imports)": t("comércio total (exportações + importações)", "total trade (exports + imports)") } as Record<string, string>;
  fill(body,
    el("div", { class: "ectr-kpis" },
      el("div", { class: "ectr-kpi" }, el("div", { class: "ectr-kl" }, `${flowName} · ${sm.period ?? "—"}`), el("div", { class: `ectr-kv ${st.flow === "B" ? dirCls(sm.value) : ""}`.trim() }, usd(sm.value))),
      el("div", { class: "ectr-kpi" }, el("div", { class: "ectr-kl" }, t("Variação anual", "Year on year")),
        el("div", { class: `ectr-kv ${dirCls(st.flow === "B" ? sm.yoy_change : sm.yoy_pct)}`.trim() }, st.flow === "B" ? (sm.yoy_change == null ? "—" : `${sm.yoy_change > 0 ? "+" : "−"}${usd(Math.abs(sm.yoy_change))}`) : signed(sm.yoy_pct))),
      el("div", { class: "ectr-kpi" }, el("div", { class: "ectr-kl" }, t("Observações", "Observations")), el("div", { class: "ectr-kv" }, `${(d.series ?? []).length}`),
        el("div", { class: "ectr-kg" }, `${d.series?.[0]?.period ?? "—"} – ${d.series?.[d.series.length - 1]?.period ?? "—"}`))),
    el("section", { class: "ectr-card" }, el("div", { class: "ectr-ch" }, el("b", {}, t("Série (US$ mi)", "Series (USD mn)")),
      el("span", { class: "ectr-lg" }, el("i", { class: "x" }), t("Export.", "Exports"), el("i", { class: "m" }), t("Import.", "Imports"), el("i", { class: "b" }), t("Saldo", "Balance"))), chartBox),
    el("section", { class: "ectr-card" }, el("div", { class: "ectr-ch" },
      el("b", {}, t(`Ranking de parceiros de ${L({ label: d.reporter_label, label_pt: d.reporter_label_pt })} (${basisTxt[rk.basis] ?? rk.basis ?? ""}), anual`, `${L({ label: d.reporter_label, label_pt: d.reporter_label_pt })}'s partner ranking (${basisTxt[rk.basis] ?? rk.basis ?? ""}), annual`)), seg),
      rkHost),
    footer(d));
  requestAnimationFrame(() => {
    if (v.signal.aborted || !chartBox.isConnected) return;
    const chart: IChartApi = makeChart(v, chartBox);
    chart.applyOptions({ localization: { priceFormatter: (x: number) => num(x, 0) } });
    const ser = (key: "exports" | "imports" | "balance", color: string, width: number) => {
      const s = chart.addSeries(LineSeries, { color: tok(color), lineWidth: width as any, priceLineVisible: false, lastValueVisible: true, title: "" });
      s.setData((d.series ?? []).map((x: any) => ({ time: C.periodDate(x.period) as Time, value: x[key] })).filter((x: any) => x.time && typeof x.value === "number"));
      return s;
    };
    const parts: [any, string][] = [];
    const flowKey = { X: "exports", M: "imports", B: "balance" } as const;
    for (const [k, c] of [["exports", "--bb-amber"], ["imports", "--series-6"], ["balance", "--series-1"]] as const) parts.push([ser(k, c, flowKey[st.flow] === k ? 3 : 1), c]);
    themeChart(v, chart, parts);
    chart.timeScale().fitContent();
  });
  v.setExport(() => ({ name: `ectr_hist_${d.reporter}_${d.partner}_${d.flow}_${d.freq}`, header: [t("Período", "Period"), t("Exportações", "Exports"), t("Importações", "Imports"), t("Saldo", "Balance")],
                       rows: (d.series ?? []).map((x: any) => [x.period, x.exports, x.imports, x.balance]) }));
  done(d, 24 * 60);
}

/** A tiny line of values (shares over the years) for a table cell. */
function sparkSvg(vals: (number | null)[]): HTMLElement {
  const W = 70, H = 16;
  const s = document.createElementNS(SVG_NS, "svg") as SVGSVGElement;
  svgAttrs(s, { viewBox: `0 0 ${W} ${H}`, width: W, height: H, class: "ectr-sp" });
  const xs = vals.map((x, i) => [i, x] as const).filter((p): p is readonly [number, number] => p[1] != null);
  if (xs.length < 2) return s as unknown as HTMLElement;
  const lo = Math.min(...xs.map((p) => p[1])), hi = Math.max(...xs.map((p) => p[1]));
  const pts = xs.map(([i, x]) => `${((i / Math.max(1, vals.length - 1)) * (W - 2) + 1).toFixed(1)},${(H - 2 - ((x - lo) / (hi - lo || 1)) * (H - 4)).toFixed(1)}`);
  s.append(svgAttrs(document.createElementNS(SVG_NS, "polyline"), { points: pts.join(" ") }));
  return s as unknown as HTMLElement;
}

// ------------------------------------------------------------------ Trade Concentration

async function tabConc(v: View, st: St, go: Go, main: HTMLElement, meta: Promise<Meta>, done: Done) {
  const ctl = el("div");
  const title = el("div", { class: "ectr-title" });
  const body = el("div", { class: "ectr-body" });
  fill(main, ctl, title, body);
  const country = C.reporterOf(st.a);
  let yrs: number[] = [];
  let shownYear: number | null = st.year;
  const bimtsYears = (m: Meta | null) => {
    const r = m?.datasets?.bimts?.years;
    return r && r.length >= 2 ? Array.from({ length: r[1] - r[0] + 1 }, (_, i) => r[0] + i) : [];
  };
  const drawCtl = (m: Meta | null) => {
    const base = yrs.length ? yrs : bimtsYears(m);
    const years = st.by === "partner" && st.src !== "bimts" && base.length ? [...base, base[base.length - 1] + 1] : base;
    return el("div", { class: "ectr-ctl" }, el("div", { class: "ectr-row" },
      box(t("País", "Country"),
        field(t("País", "Country"), select(country, countryItems(m), (x) => go({ a: x }), { label: t("País", "Country"), cls: "w-area" })),
        field(t("Fluxo", "Flow"), select(st.cflow, [{ value: "X", label: t("Exportações", "Exports") }, { value: "M", label: t("Importações", "Imports") }], (x) => go({ cflow: x as St["cflow"] }), { label: t("Fluxo", "Flow"), cls: "w-top2" }))),
      box(t("Dados exibidos", "Data to Display"),
        field(t("Por", "By"), select(st.by, [{ value: "partner", label: t("Parceiro", "Partner") }, { value: "product", label: t("Produto (HS2)", "Product (HS2)") }], (x) => go({ by: x as St["by"], src: x === "product" ? "auto" : st.src }), { label: t("Por", "By"), cls: "w-top2" })),
        years.length ? yearField(years, shownYear, (y) => go({ year: y })) : null,
        st.by === "partner" ? field(t("Fonte", "Source"), select(st.src, [{ value: "auto", label: "Auto" }, { value: "bimts", label: "OECD BIMTS" }, { value: "imf", label: t("FMI IMTS", "IMF IMTS") }], (x) => go({ src: x as St["src"] }), { label: t("Fonte", "Source"), cls: "w-top2" })) : null,
        field("Top", select(String(st.ctop), [10, 15, 25, 50, 100, 250].map((n) => ({ value: String(n), label: String(n) })), (x) => go({ ctop: Number(x) }), { label: "Top", cls: "w-top" })))));
  };
  liveControls(v, ctl, meta, drawCtl);
  const wait = waiting(body, t("OECD BIMTS / FMI IMTS", "OECD BIMTS / IMF IMTS"));
  let d: any;
  try { d = await poll<any>(v, C.queryOf(st), wait); } catch (e) { inlineError(v, body, e); return; }
  if (v.signal.aborted) return;
  if (d.years_available?.length >= 2 && !yrs.length) {
    const [a, b] = d.years_available;
    yrs = d.years_available.length === 2 ? Array.from({ length: b - a + 1 }, (_, i) => a + i) : d.years_available;
  }
  shownYear = typeof d.year === "number" ? d.year : st.year;
  fill(ctl, drawCtl(META));
  const name = L(d, d.country);
  const flowName = st.cflow === "X" ? t("exportações", "Exports") : t("importações", "Imports");
  title.textContent = st.by === "partner"
    ? t(`${name}: concentração das ${flowName} por parceiro, ${d.year}`, `${name} ${flowName} Concentration by Partner, ${d.year}`)
    : t(`${name}: concentração das ${flowName} por produto (HS2), ${d.year}`, `${name} ${flowName} Concentration by Product (HS2), ${d.year}`);
  const band = d.hhi_band ? L(d.hhi_band) : "—";
  const bandCls = C.hhiBand(d.hhi) ?? "";
  const MAXH = Math.max(3000, Math.ceil(((d.hhi ?? 0) * 1.1) / 500) * 500);
  const pos = C.hhiPos(d.hhi, MAXH);
  const gauge = el("div", { class: "ectr-gauge", role: "img", "aria-label": `HHI ${num(d.hhi, 0)} — ${band}` },
    el("div", { class: "ectr-gz" },
      el("i", { class: "lo", style: { width: `${(1000 / MAXH) * 100}%` } }), el("i", { class: "md", style: { width: `${(800 / MAXH) * 100}%` } }), el("i", { class: "hi", style: { flex: "1" } })),
    pos == null ? null : el("b", { class: "ectr-gm", style: { left: `${pos * 100}%` } }),
    el("div", { class: "ectr-gt" }, el("span", { style: { left: "0%" } }, "0"), el("span", { style: { left: `${(1000 / MAXH) * 100}%` } }, num(1000, 0)),
      el("span", { style: { left: `${(1800 / MAXH) * 100}%` } }, num(1800, 0)), el("span", { style: { left: "100%" } }, num(MAXH, 0))));
  const shareKpi = (label: string, x: number | null | undefined) => el("div", { class: "ectr-kpi sm" }, el("div", { class: "ectr-kl" }, label), el("div", { class: "ectr-kv" }, pctTxt(x, 2)));
  const rows: any[] = d.rows ?? [];
  const isP = st.by === "partner";
  const cols: Col<any>[] = isP ? [
    { key: "rank", label: "#", num: true, width: "34px" },
    { key: "label", label: t("Parceiro", "Partner"), fmt: (_x, r) => L(r, r.code) },
    { key: "value", label: t("Valor (US$ mi)", "Value (USD mn)"), num: true, fmt: (x) => mn(x), width: "104px" },
    { key: "share", label: "%", num: true, fmt: (x) => pctTxt(x, 2), width: "64px" },
    { key: "cum_share", label: t("% acum.", "Cum. %"), num: true, fmt: (x) => pctTxt(x, 2), width: "70px" },
  ] : [
    { key: "rank", label: "#", num: true, width: "34px" },
    { key: "code", label: "HS", width: "40px" },
    { key: "label", label: t("Capítulo", "Chapter"), fmt: (x, r) => el("span", { title: r.label_full ?? x }, x) },
    { key: "value", label: t("Valor (US$ mi)", "Value (USD mn)"), num: true, fmt: (x) => mn(x), width: "104px" },
    { key: "share", label: "%", num: true, fmt: (x) => pctTxt(x, 2), width: "64px" },
    { key: "partner_hhi", label: t("HHI parceiros", "Partner HHI"), num: true, fmt: (x) => num(x, 0), cls: (_x, r) => `ectr-hb ${r.partner_band?.code ?? ""}`, width: "84px" },
    { key: "top_partner", label: t("Maior parceiro", "Top partner"), fmt: (x) => (x ? `${L(x, x.code)} ${pctTxt(x.share)}` : "—"), width: "150px" },
    { key: "n_partners", label: t("Parceiros", "Partners"), num: true, width: "70px" },
  ];
  const histBox = el("div", { class: "ectr-chart sm" });
  const topBars = hbars(rows.slice(0, 15).map((r) => ({ label: isP ? L(r, r.code) : `${r.code} ${C.shortLabel(r.label, 28)}`, value: r.share, note: isP ? "" : `HHI ${num(r.partner_hhi, 0)}`, title: r.label_full ?? undefined })),
    { fmt: (x) => pctTxt(x, 2) });
  fill(body,
    el("div", { class: "ectr-hhi" },
      el("div", { class: "ectr-kpi big" }, el("div", { class: "ectr-kl" }, isP ? t("HHI por parceiro", "HHI by partner") : t("HHI por produto", "HHI by product")),
        el("div", { class: `ectr-kv ectr-hb ${bandCls}` }, num(d.hhi, 0)), el("div", { class: "ectr-kg" }, band)),
      el("div", { class: "ectr-hg" }, gauge,
        el("div", { class: "ectr-kpis" },
          isP ? shareKpi(t(`Maior: ${L(d.top1, d.top1?.code)}`, `Top 1: ${L(d.top1, d.top1?.code)}`), d.top1?.share) : shareKpi(t("Maior capítulo", "Top chapter"), d.top1_share),
          shareKpi("Top 3", d.top3_share), shareKpi("Top 5", d.top5_share), isP ? shareKpi("Top 10", d.top10_share) : null,
          el("div", { class: "ectr-kpi sm" }, el("div", { class: "ectr-kl" }, isP ? t("Parceiros", "Partners") : t("Capítulos", "Chapters")), el("div", { class: "ectr-kv" }, num(isP ? d.n_partners : d.n_products, 0))),
          !isP ? el("div", { class: "ectr-kpi sm" }, el("div", { class: "ectr-kl" }, t("HHI parceiros (todos)", "Partner HHI (all)")), el("div", { class: "ectr-kv" }, num(d.partner_hhi_all_products, 0))) : null,
          el("div", { class: "ectr-kpi sm" }, el("div", { class: "ectr-kl" }, t("Total", "Total")), el("div", { class: "ectr-kv" }, usd(d.total)))))),
    el("div", { class: "ectr-grid2" },
      el("section", { class: "ectr-card" }, el("div", { class: "ectr-ch" }, el("b", {}, isP ? t("Participação dos maiores parceiros", "Top partners' shares") : t("Participação dos maiores capítulos", "Top chapters' shares"))), topBars),
      isP && d.history?.length ? el("section", { class: "ectr-card" }, el("div", { class: "ectr-ch" }, el("b", {}, t("HHI ao longo do tempo", "HHI over time")),
        el("span", { class: "ectr-lg" }, el("i", { class: "x" }), "HHI", el("i", { class: "m" }), t("Top 1 (%)", "Top 1 (%)"))), histBox)
        : el("section", { class: "ectr-card" }, el("div", { class: "ectr-ch" }, el("b", {}, t("Leitura", "Reading"))),
          el("p", { class: "ectr-muted" }, t("HHI = Σ s² (participações em %). < 1.000 não concentrado; 1.000-1.800 moderado; > 1.800 alto (DOJ/FTC 2023, guia de leitura).",
                                             "HHI = Σ s² (shares in %). < 1,000 unconcentrated; 1,000-1,800 moderate; > 1,800 high (DOJ/FTC 2023, reading aid)."))) ),
    el("section", { class: "ectr-card" }, el("div", { class: "ectr-ch" }, el("b", {}, isP ? t("Parceiros", "Partners") : t("Capítulos HS2", "HS2 chapters"))),
      rows.length ? el("div", { class: "ectr-scroll" }, table(rows, cols, { kit: false, fit: true })) : el("div", { class: "empty" }, t("Sem dados.", "No data."))),
    footer(d));
  if (isP && d.history?.length) requestAnimationFrame(() => {
    if (v.signal.aborted || !histBox.isConnected) return;
    const chart: IChartApi = makeChart(v, histBox);
    chart.applyOptions({ leftPriceScale: { visible: true, borderColor: tok("--border") }, localization: { priceFormatter: (x: number) => num(x, Math.abs(x) >= 100 ? 0 : 1) } });
    const h = chart.addSeries(LineSeries, { color: tok("--bb-amber"), lineWidth: 2, priceLineVisible: false, lastValueVisible: true, priceScaleId: "right" });
    h.setData((d.history as any[]).filter((x) => x.hhi != null).map((x) => ({ time: `${x.year}-01-01` as Time, value: x.hhi })));
    const s1 = chart.addSeries(LineSeries, { color: tok("--series-6"), lineWidth: 1, priceLineVisible: false, lastValueVisible: true, priceScaleId: "left" });
    s1.setData((d.history as any[]).filter((x) => x.top1_share != null).map((x) => ({ time: `${x.year}-01-01` as Time, value: x.top1_share })));
    const p1 = h.createPriceLine({ price: 1000, color: tok("--warn"), lineWidth: 1, lineStyle: 2, axisLabelVisible: false, title: "" });
    const p2 = h.createPriceLine({ price: 1800, color: tok("--down"), lineWidth: 1, lineStyle: 2, axisLabelVisible: false, title: "" });
    themeChart(v, chart, [[h, "--bb-amber"], [s1, "--series-6"], [p1, "--warn"], [p2, "--down"]]);
    chart.timeScale().fitContent();
  });
  v.setExport(() => ({ name: `ectr_conc_${d.country}_${d.flow}_${d.year}_${d.by}`, header: cols.map((c) => c.label),
                       rows: rows.map((r) => (isP ? [r.rank, L(r, r.code), r.value, r.share, r.cum_share] : [r.rank, r.code, r.label, r.value, r.share, r.partner_hhi, r.top_partner ? L(r.top_partner, r.top_partner.code) : null, r.n_partners])) }));
  done(d, 24 * 60);
}
