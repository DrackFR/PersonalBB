// PORT (positions/performance) and LEDGER (append-only manual ledger), plus the layout pieces the portfolio screens
// share (PORT, EXPO, SCEN, RISK, ATTR, TRA, PERF, BTST, FACT, PORTOPT): the suite's page tabs, the left "navigator"
// with the report definition, grouped table headers, KPI cards and theme-following chart colours
// (docs/ui-design-system.md, references 3, 4 and 5). Styles: portfolio2.css.
import { listOf } from "../listdrag";
import "./portfolio2.css";
import type { IChartApi, ISeriesApi, SeriesType } from "lightweight-charts";
import { apiContract, post } from "../api";
import { register } from "../command";
import { cssVar, onThemeChange } from "../design/theme";
import { date, dateTime, num, pct, signClass, t } from "../format";
import { load, save } from "../state";
import type { View } from "../types";
import { openMenu, type MenuItem } from "../menus";
import { el, fill, loading, showError, table, tableExport, toast, type Col } from "../ui";
import { withBar } from "./actbar";
import { isBench, wsBar, wsHidden, wsPair, wsToggleView } from "./paws";
import { portOverview } from "./portview";

type Kid = HTMLElement | SVGElement | string | null | undefined | false;
const kids = (xs: Kid[]) => xs.filter((x) => x !== null && x !== undefined && x !== false) as (HTMLElement | SVGElement | string)[];

// ================================================================== shared layout (portfolio screens)

const SUITE: [fn: string, pt: string, en: string][] = [
  ["PORT", "Posições", "Positions"], ["EXPO", "Exposição", "Exposure"], ["RISK", "Risco", "Risk"], ["TEV", "Risco ativo", "Tracking Error"],
  ["SCEN", "Cenários", "Scenarios"], ["PERF", "Desempenho", "Performance"], ["ATTR", "Atribuição", "Attribution"],
  ["POPT", "Otimização", "Optimization"], ["LEDGER", "Livro", "Ledger"],
];

/** The other screens of the suite, for a bar's Actions menu. */
export const SUITE_CMDS = (cur: string): [string, string][] => SUITE.filter(([fn]) => fn !== cur).map(([fn, pt, en]) => [fn, t(pt, en)]);

/** Load state of each report in this session, for the tabs: ok = loaded for the definition last run (✓), err = its
 *  last load failed (warn dot), absent = not loaded yet or loading. */
const STATE: Record<string, "ok" | "err"> = {};
const tick = (fn: string) => {
  const s = STATE[fn];
  return s === "ok" ? el("span", { class: "pf-tk", title: t("Carregado", "Loaded") }, "✓")
    : s === "err" ? el("span", { class: "dot warn pf-tk", title: t("Falhou na última carga", "Failed on its last load") }) : el("span", { class: "pf-tk" });
};
/** Marks a report's load state on every suite strip on screen. */
export function reportState(fn: string, s: "ok" | "err" | null) {
  if (s) STATE[fn] = s; else delete STATE[fn];
  document.querySelectorAll(`.pf-suite [data-fn="${fn}"] .pf-tk`).forEach((x) => x.replaceWith(tick(fn)));
}

/** Views that take a benchmark: the workspace's current "portfolio vs benchmark" tab gives it (paws.ts). */
const BENCHED = new Set(["TEV", "ATTR", "ATTD"]);
const benchTail = (fn: string, tails: string[] = []) =>
  BENCHED.has(fn) || (fn === "SCEN" && tails.some((x) => x.toUpperCase() === "GRID")) ? [wsPair().bench] : [];

/** The suite's frame (Portfolio & Risk Analytics reference screens): the workspace row (Workspace ▾ ☆ Default · Save
 *  Configuration), the "portfolio vs benchmark" tabs, then one tab per view with its checkbox (untick = hide the view
 *  in this workspace; + brings hidden ones back), the current one filled blue. At the right, the EXCEPTIONS pill. */
export function suiteTabs(v: View, cur: string): HTMLElement {
  reportState(cur, null);
  const pill: HTMLElement = el("button", { type: "button", class: "pf-exc", hidden: true, "aria-haspopup": "menu",
    onclick: () => openMenu(pill, (pill as any)._items ?? [], { plain: true, alignRight: true }) });
  const hidden = wsHidden();
  const go = (fn: string) => v.run([fn, ...benchTail(fn)].join(" "));
  const views = SUITE.filter(([fn]) => fn === cur || !hidden.has(fn)).map(([fn, pt, en]) => {
    const box = el("input", { type: "checkbox", class: "px-vchk", checked: true, tabindex: -1, disabled: fn === cur,
      title: fn === cur ? undefined : t("Desmarque para ocultar a vista nesta área de trabalho", "Untick to hide the view in this workspace"),
      onclick: (e: Event) => { e.stopPropagation(); wsToggleView(fn, false); (e.currentTarget as HTMLElement).closest(".px-view")?.remove(); } });
    return el("div", { class: `px-view${fn === cur ? " on" : ""}`, role: "tab", "aria-selected": String(fn === cur), title: fn, "data-fn": fn },
      el("button", { type: "button", class: "px-view-b", onclick: () => { if (fn !== cur) go(fn); } }, t(pt, en), tick(fn)), box);
  });
  const more: HTMLElement = el("button", { type: "button", class: "px-view-add", title: t("Mostrar uma vista oculta", "Show a hidden view"), "aria-haspopup": "menu",
    onclick: () => {
      const off = SUITE.filter(([fn]) => wsHidden().has(fn));
      openMenu(more, off.length ? off.map(([fn, pt, en]) => ({ label: t(pt, en), run: () => { wsToggleView(fn, true); go(fn); } }))
        : [{ label: t("Todas as vistas estão visíveis", "Every view is shown"), disabled: true, run: () => undefined }], { plain: true });
    } }, "+");
  const strip = el("div", { class: "tabs pf-suite px-views", role: "tablist" }, ...views, more, el("span", { class: "tb-spacer" }), pill);
  return el("div", { class: "px-frame" },
    wsBar(() => v.retail([...v.ctx.tails.filter((x) => !isBench(x)), ...benchTail(cur, v.ctx.tails)])), strip);
}

/** Takes the user to what an exception line names: its row in the table on screen (scrolled to and flashed), else the
 *  security's description; a line about the book itself opens the ledger. */
function openException(v: View, text: string) {
  const tk = /^\s*([A-Z]{4}\d{1,2}[A-Z]?|[A-Z0-9][A-Z0-9-]*\.[A-Z]{1,6})\b/.exec(text)?.[1];
  const row = tk ? [...v.body.querySelectorAll<HTMLElement>("tbody tr")].find((r) => r.dataset.sec === tk || r.querySelector("td")?.textContent?.trim().startsWith(tk)) : undefined;
  if (row) {
    row.scrollIntoView({ block: "center" });
    row.classList.add("sel");
    setTimeout(() => row.classList.remove("sel"), 2500);
  } else if (tk) v.run(`${tk} DESC`);
  else if (v.ctx.fn !== "LEDGER") v.run("LEDGER");
}

/** The EXCEPTIONS (n) pill of the suite strip: what the report left out or could not compute; a click lists them. */
export function setExceptions(v: View, list: string[]) {
  const pill = v.tool.querySelector<HTMLElement>(".pf-exc");
  if (!pill) return;
  pill.hidden = !list.length;
  pill.replaceChildren(el("span", { class: "dot warn" }), t(`EXCEÇÕES (${list.length})`, `EXCEPTIONS (${list.length})`));
  pill.title = list.join("\n");
  (pill as any)._items = list.map((x): MenuItem => ({ label: x.length > 110 ? `${x.slice(0, 108)}…` : x, run: () => openException(v, x) }));
}

/** The line under a summary row of the reference screens: "Exceptions (n)" (a click lists them; an item with a ticker
 *  scrolls to its row or opens it) and the report's as-of text. */
export function excLine(v: View, list: string[], ...right: Kid[]): HTMLElement {
  const b: HTMLElement = el("button", { type: "button", class: `px-exc${list.length ? "" : " none"}`, "aria-haspopup": list.length ? "menu" : undefined,
    title: list.length ? list.join("\n") : t("Nada ficou de fora do cálculo", "Nothing was left out of the computation"),
    onclick: () => { if (list.length) openMenu(b, list.map((x) => ({ label: x.length > 110 ? `${x.slice(0, 108)}…` : x, run: () => openException(v, x) })), { plain: true }); } },
    t(`Exceções (${list.length})`, `Exceptions (${list.length})`));
  return el("div", { class: "px-asof" }, b, ...kids(right));
}

/** A segmented control (kit .seg): one button per option, the current one filled. */
export function seg(opts: [value: string, label: string, title?: string][], on: (value: string) => boolean, pick: (value: string) => void, cls = "") {
  const box = el("div", { class: `seg sm ${cls}`.trim(), role: "group" });
  const paint = () => box.querySelectorAll<HTMLElement>("button").forEach((b) => { const o = on(b.dataset.v!); b.classList.toggle("on", o); b.setAttribute("aria-pressed", String(o)); });
  box.append(...opts.map(([val, label, title]) => el("button", { type: "button", "data-v": val, title, onclick: () => { pick(val); paint(); } }, label)));
  paint();
  return box;
}

/** Staged report definition (reference 5): navigator edits change `val` only; Apply & Reload (or Enter in the
 *  navigator) runs `apply`. A staged-but-unapplied state marks the navigator and the button. */
export function staged(init: Record<string, string>, apply: (val: Record<string, string>) => void) {
  const val = { ...init };
  const btn = el("button", { type: "button", class: "btn primary pf-apply", title: t("Aplica a definição (Enter)", "Applies the definition (Enter)"),
                             onclick: () => apply(val) }, t("Aplicar e recarregar", "Apply & Reload"));
  const mark = el("span", { class: "pf-dirty", hidden: true }, t("alterações não aplicadas", "unapplied changes"));
  const foot = el("div", { class: "pf-nav-go" }, btn, mark);
  const dirty = () => Object.keys(val).some((k) => val[k] !== init[k]);
  const sync = () => { const d = dirty(); mark.hidden = !d; btn.classList.toggle("dirty", d); foot.closest(".pf-nav")?.classList.toggle("dirty", d); };
  const set = (k: string, x: string) => { val[k] = x; sync(); };
  return {
    val, set, foot, apply: () => apply(val),
    /** A staged segmented control for key `k`. */
    seg: (k: string, opts: [string, string, string?][]) => seg(opts, (x) => val[k] === x, (x) => set(k, x)),
    /** A staged select for key `k`. */
    select: (k: string, opts: [string, string][], disabled = false) => {
      const s = el("select", { class: "field sm", disabled, onchange: () => set(k, s.value) },
        ...opts.map(([x, label]) => el("option", { value: x, selected: x === val[k] }, label))) as HTMLSelectElement;
      return s;
    },
  };
}

const NAV_OFF = "pbb.pfnav.off2";   // collapsed by default, as in the reference screens ("TEV Navigator »")

/** The left "navigator" column of reference 5: "<Report> Navigator «", then sections of label / control rows. Enter
 *  inside it runs `onEnter` (the staged Apply & Reload). */
export function navigator(title: string, onEnter: (() => void) | null, ...body: Kid[]): HTMLElement {
  const nav: HTMLElement = el("aside", { class: "pf-nav" },
    el("div", { class: "pf-nav-t" }, el("span", {}, title),
      el("button", { type: "button", class: "ibtn sm pf-nav-x", title: t("Recolher o navegador", "Collapse the navigator"),
                     onclick: () => { nav.parentElement?.classList.add("navoff"); save(NAV_OFF, true); } },
        "«")),
    el("div", { class: "pf-nav-b" }, ...kids(body)));
  if (onEnter) nav.addEventListener("keydown", (e) => { if (e.key === "Enter" && !(e.target as HTMLElement).closest("textarea")) { e.preventDefault(); onEnter(); } });
  return nav;
}

/** A navigator section: a heading and its rows. */
export const navSec = (title: string, ...rows: Kid[]) => el("div", { class: "pf-nav-s" }, el("div", { class: "pf-nav-h" }, title), ...kids(rows));

/** A navigator row: muted label at the left, the control (or a fixed value) at the right. */
export const navRow = (label: string, control: HTMLElement | string, title?: string) =>
  el("div", { class: "pf-nav-r", title }, el("span", { class: "pf-nav-l" }, label),
    typeof control === "string" ? el("span", { class: "pf-nav-v" }, control) : control);

const HIDDEN = (fn: string) => `pbb.pfcols.${fn}`;
/** The main table's columns without the ones hidden with Hide/Show (the first column always stays). */
export const shownCols = <T>(fn: string, cols: Col<T>[]) => {
  const off = new Set(load<string[]>(HIDDEN(fn), []));
  return cols.filter((c, i) => i === 0 || !off.has(c.key));
};

const REFRESH = () => {
  const ns = "http://www.w3.org/2000/svg";
  const s = document.createElementNS(ns, "svg");
  s.setAttribute("viewBox", "0 0 16 16");
  const p = document.createElementNS(ns, "path");
  p.setAttribute("d", "M13 8a5 5 0 1 1-1.5-3.6M13 2.5v3h-3");
  p.setAttribute("fill", "none"); p.setAttribute("stroke", "currentColor"); p.setAttribute("stroke-width", "1.5"); p.setAttribute("stroke-linecap", "round");
  s.append(p);
  return s;
};

export interface ShellOpts {
  /** Export CSV button and "Find a security" box at the right of the toolbar (default true). */
  csv?: boolean; find?: boolean;
}

/** The report toolbar: "<Navigator> »" while the navigator is collapsed, the view's own controls (lead), Hide/Show (the
 *  main table's columns), refresh + last load time; at the right Export CSV and "Find a security" (filters the rows of
 *  the security tables, .pf-find). */
function reportBar(v: View, fn: string, body: HTMLElement, navTitle: string | null, o: ShellOpts = {}) {
  let cols: Col<any>[] = [];
  const hideBtn: HTMLElement = el("button", { type: "button", class: "btn sm", disabled: true, "aria-haspopup": "menu",
    title: t("Mostrar / ocultar colunas da tabela principal", "Show / hide columns of the main table"),
    onclick: () => {
      const off = new Set(load<string[]>(HIDDEN(fn), []));
      openMenu(hideBtn, cols.slice(1).map((c) => ({ label: c.label || c.key, checked: !off.has(c.key),
        run: () => { off.has(c.key) ? off.delete(c.key) : off.add(c.key); save(HIDDEN(fn), [...off]); v.retail(v.ctx.tails); } })), { plain: true });
    } }, t("Ocultar/Mostrar", "Hide/Show"));
  const time = el("span", { class: "pf-time" });
  const find = el("input", { class: "field sm pf-findin", type: "search", placeholder: t("Buscar um ativo", "Find a security"),
    oninput: () => filterRows(body, find.value) }) as HTMLInputElement;
  const navBtn = navTitle ? el("button", { type: "button", class: "btn sm px-navbtn", title: t("Mostrar o navegador", "Show the navigator"),
    onclick: () => { bar.closest(".pf-rep")?.classList.remove("navoff"); save(NAV_OFF, false); } }, `${navTitle} »`) : null;
  const lead = el("span", { class: "px-lead" });
  const bar = el("div", { class: "toolbar pf-rbar" }, navBtn, lead, hideBtn,
    el("button", { type: "button", class: "ibtn pf-reload", title: t("Recarregar", "Reload"), onclick: () => v.retail(v.ctx.tails) }, REFRESH()), time,
    el("span", { class: "tb-spacer" }),
    o.csv === false ? null : el("button", { type: "button", class: "btn sm", title: t("Exporta a tabela principal em CSV", "Exports the main table as CSV"),
                   onclick: () => (v.exportCsv ? v.exportCsv() : toast(t("Exportar: menu do painel", "Export: panel menu"))) }, "Export CSV"),
    o.find === false ? null : find);
  return {
    el: bar,
    /** The view's own toolbar controls, after "<Navigator> »" (Summary toggles, Column Set…). */
    lead(...nodes: Kid[]) { lead.replaceChildren(...kids(nodes)); },
    /** Appends to the view's controls (after a load: toggles of regions drawn with the data). */
    addLead(...nodes: Kid[]) { lead.append(...kids(nodes)); },
    /** After a load: the time, the Hide/Show columns, the current Find filter re-applied. */
    loaded(c?: Col<any>[]) {
      time.textContent = new Date().toTimeString().slice(0, 5);
      if (c) { cols = c; hideBtn.removeAttribute("disabled"); }
      if (find.value) filterRows(body, find.value);
    },
  };
}

/** "Find a security": rows of .pf-find tables whose text holds the query stay (highlighted), the others hide. */
function filterRows(root: HTMLElement, q: string) {
  const s = q.trim().toUpperCase();
  root.querySelectorAll<HTMLTableRowElement>("table.pf-find tbody tr").forEach((tr) => {
    const hit = !!s && (tr.textContent ?? "").toUpperCase().includes(s);
    tr.classList.toggle("pf-hit", hit);
    tr.hidden = !!s && !hit;
  });
}

/** Navigator (left, optional) + the report (right: toolbar, then the scrolling content) in the panel body. Loading,
 *  error and empty states go into the report side, so the navigator stays usable whatever the request returns. */
export function reportShell(v: View, nav: HTMLElement | null, fn = v.ctx.fn, opts: ShellOpts = {}) {
  const body = el("div", { class: "pf-body" });
  const bar = reportBar(v, fn, body, nav?.querySelector(".pf-nav-t > span")?.textContent ?? null, opts);
  const main = el("div", { class: "pf-main" }, bar.el, body);
  const root = el("div", { class: `pf-rep${nav ? "" : " nonav"}${nav && load<boolean>(NAV_OFF, true) ? " navoff" : ""}` }, nav, main);
  const sig = v.signal;  // this render's; a later render of the panel aborts it
  const attach = () => { if (root.parentNode !== v.body) v.body.replaceChildren(root); };
  return {
    root, main: body, bar,
    /** Runs a writer of v.body (loading, showError, emptyState) and moves what it wrote into the report side. */
    into(write: () => void) {
      // a superseded render (the panel moved on to another command while this one awaited) must not write: its
      // "written" nodes would be the new command's screen, pulled into this stale shell
      if (sig.aborted) return;
      write();
      const written = [...v.body.childNodes].filter((n) => n !== root);
      body.replaceChildren(...written);
      attach();
      reportState(fn, body.querySelector(".err") ? "err" : body.querySelector(".skeleton") ? null : "ok");
    },
    show(...content: Kid[]) { if (sig.aborted) return; fill(body, ...kids(content)); attach(); reportState(fn, "ok"); bar.loaded(); },
  };
}

const SUM_OFF = (fn: string, key: string) => `pbb.pa.${key}.${fn}`;
/** A toolbar toggle for a region of the view ("≈ Summary", "AI Portfolio Commentary »"): shows / hides `region`,
 *  remembered per view. */
export function regionToggle(fn: string, key: string, label: string, region: HTMLElement, icon: string | null = "≈", hiddenByDefault = false): HTMLElement {
  const off = load<boolean>(SUM_OFF(fn, key), hiddenByDefault);
  region.hidden = off;
  const b: HTMLElement = el("button", { type: "button", class: `btn sm px-tgl${off ? "" : " on"}`, "aria-pressed": String(!off),
    onclick: () => { const now = !region.hidden; region.hidden = now; save(SUM_OFF(fn, key), now); b.classList.toggle("on", !now); b.setAttribute("aria-pressed", String(!now)); } },
    icon ? el("span", { class: "px-tgl-i", "aria-hidden": "true" }, icon) : null, label);
  return b;
}

/** Group heading rows over a grid's header (reference 5: "% Wgt" → "1D" → Port / Bmrk / Diff). `groupOf` gives a
 *  column's path of headings, top first (a string = one level, null = none). Follows the user's saved column order. */
export function groupHead<T>(tbl: HTMLTableElement, cols: Col<T>[], groupOf: (key: string) => string | string[] | null, numbered = false): HTMLTableElement {
  const keys = cols.map((c) => c.key);
  const saved = load<Record<string, string[]>>("pbb.colorder", {})[keys.join("|")];
  const order = saved ? [...saved.filter((k) => keys.includes(k)), ...keys.filter((k) => !saved.includes(k))] : keys;
  const path = (k: string) => { const g = groupOf(k); return g == null ? [] : Array.isArray(g) ? g : [g]; };
  const depth = Math.max(0, ...order.map((k) => path(k).length));
  const rows: HTMLTableRowElement[] = [];
  for (let lv = 0; lv < depth; lv++) {
    const tr = el("tr", { class: "pf-grp" }, numbered ? el("th", {}) : null);
    const id = (k: string) => { const p = path(k); return p.length > lv ? p.slice(0, lv + 1).join("\u0001") : null; };
    for (let i = 0; i < order.length;) {
      const g = id(order[i]);
      let j = i + 1;
      while (j < order.length && id(order[j]) === g) j++;
      tr.append(el("th", { colspan: String(j - i), class: g ? "g" : "", style: { top: `${lv * 20}px` } }, g ? g.split("\u0001")[lv] : ""));
      i = j;
    }
    rows.push(tr);
  }
  tbl.tHead?.prepend(...rows);
  (tbl as any).kitOff?.(); // table kit (tablekit.ts): hiding or sorting columns would break the group headings
  tbl.style.setProperty("--pf-gl", String(depth));
  tbl.classList.add("pf-g", "lined");
  return tbl;
}

/** Expandable class rows (reference 5 "▸ Energy"): row i of the (unsorted) table gets a toggle that shows the rows
 *  `children(i)` returns under it. */
export function expandable(tbl: HTMLTableElement, children: (i: number) => HTMLTableRowElement[], open = false): HTMLTableElement {
  const body = tbl.tBodies[0];
  [...body.rows].forEach((tr, i) => {
    const kids = children(i);
    const first = tr.cells[0];
    if (!kids.length) { first?.prepend(el("span", { class: "pf-tg pf-tg0" })); return; }
    kids.forEach((k) => { k.classList.add("pf-child"); k.hidden = !open; });
    const tg = el("button", { type: "button", class: "pf-tg", "aria-expanded": String(open), title: t("Abrir / fechar", "Expand / collapse") }, open ? "▾" : "▸");
    tg.addEventListener("click", (e) => {
      e.stopPropagation();
      const o = tg.getAttribute("aria-expanded") !== "true";
      tg.setAttribute("aria-expanded", String(o));
      tg.textContent = o ? "▾" : "▸";
      kids.forEach((k) => { k.hidden = !o; });
    });
    first?.prepend(tg);
    tr.after(...kids);
  });
  tbl.classList.add("pf-tree");
  (tbl as any).kitOff?.(); // table kit: sorting / filtering would detach the child rows
  return tbl;
}

/** A child row for expandable(): the first cell's text, then cells (strings or nodes) aligned to the columns. */
export const childRow = (first: string, cells: (string | Node)[], cls: (string | undefined)[] = []) =>
  el("tr", {}, el("td", { class: "pf-cl" }, first), ...cells.map((c, i) => el("td", { class: cls[i] ?? "" }, c)));

/** Marks a table whose rows "Find a security" filters. */
export const findable = (tbl: HTMLTableElement) => { tbl.classList.add("pf-find"); (tbl as any).kitOff?.(); return tbl; }; // "Find a security" filters these rows: no table kit

/** A KPI card (kit .kpi, reference 3): caps label, figure, muted foot. */
export const kpiCard = (label: string, value: string | Node, foot?: string | Node | null, cls = "", title?: string) =>
  el("div", { class: "kpi", title }, el("div", { class: "kpi-l" }, label), el("div", { class: `kpi-v ${cls}`.trim() }, value),
    foot ? el("div", { class: "kpi-f" }, foot) : null);

/** A card with a caps heading (and a note at its right); a table inside scrolls in its own box. */
export const card = (title: string | null, note: Kid, ...body: Kid[]) =>
  el("section", { class: "card pf-card" }, title ? el("div", { class: "card-h" }, el("span", {}, title), note ? el("span", {}, note) : null) : null,
    ...kids(body).map((x) => (x instanceof HTMLTableElement ? el("div", { class: "pf-scroll" }, x) : x)));

/** A legend swatch in a token colour ("--series-2"). */
export const swatch = (token: string, mark = "■") => el("span", { class: "pf-sw", style: { color: `var(${token})` } }, mark);

/** Chart colours from tokens, applied now and again whenever the theme changes: the chart's surface, grid and axes,
 *  and each series' colour token. */
export function themeChart(v: View, chart: IChartApi, series: [ISeriesApi<SeriesType>, string][] = []) {
  const paint = () => {
    const grid = cssVar("--chart-grid"), border = cssVar("--border");
    chart.applyOptions({ layout: { background: { color: cssVar("--bg-panel") }, textColor: cssVar("--text-secondary") },
      grid: { vertLines: { color: grid }, horzLines: { color: grid } }, rightPriceScale: { borderColor: border }, timeScale: { borderColor: border } });
    for (const [s, tok] of series) s.applyOptions({ color: cssVar(tok) });
  };
  paint();
  v.onDispose(onThemeChange(paint));
}

/** Header facts of reference 4: muted label, primary value. */
const fact = (label: string, value: HTMLElement, title?: string) =>
  el("div", { class: "pf-fact", title }, el("span", { class: "pf-fact-l" }, label), value);

/** Portfolio / currency rows every portfolio navigator starts with (the LEDGER book, in reais). */
export const bookRows = () => [
  navRow(t("Carteira", "Portfolio"), "LEDGER", t("Todas as contas do LEDGER", "Every LEDGER account")),
  navRow(t("Moeda", "Currency"), "BRL"),
];

// ================================================================== PORT

register({
  name: "PORT",
  title: ["Carteira", "Portfolio"],
  usage: "PORT",
  help: [
    "Posições reconstruídas a partir do LEDGER: quantidade, preço médio ponderado (visão fiscal, IN RFB 1585 art. 58), resultado realizado, proventos, último preço disponível (com fonte e data) e MWR (XIRR). Sem preço = fora do valor de mercado.",
    "Positions rebuilt from the LEDGER: quantity, weighted average cost (Brazilian tax view), realised P&L, income, last available price (with source and date) and MWR (XIRR). No price = excluded from market value.",
  ],
  async render(v) {
    v.tool.replaceChildren(withBar(v, { title: t("Carteira", "Portfolio Analytics"), cmds: SUITE_CMDS("PORT") }, suiteTabs(v, "PORT")));
    // PORT has no parameters: the navigator shows the book and Apply & Reload reloads it.
    const st = staged({}, () => v.retail(v.ctx.tails));
    const sh = reportShell(v, navigator(t("Navegador de posições", "Positions Navigator"), st.apply,
      navSec(t("Definição do relatório", "Report Definition"), ...bookRows(),
        navRow(t("Base de custo", "Cost basis"), t("preço médio", "average cost"))),
      st.foot));
    sh.into(() => loading(v, "ledger"));
    try {
      const d: any = await apiContract("ledger.v1", "/api/ledger", { signal: v.signal });
      const cols: Col<any>[] = [
        { key: "account", label: t("Conta", "Account") },
        { key: "ticker", label: "Ticker", fmt: (x) => el("a", { href: "#", onclick: (e: Event) => { e.preventDefault(); v.run(`${x} DESC`); } }, x) , raw: (r) => r.ticker },
        { key: "qty", label: t("Qtde", "Qty"), num: true, fmt: (x) => num(x, 0) },
        { key: "avg", label: t("PM", "Avg cost"), num: true, fmt: (x) => num(x, 4) },
        { key: "cost", label: t("Custo", "Cost"), num: true, fmt: (x) => num(x) },
        { key: "last", label: t("Último", "Last"), num: true, fmt: (x) => num(x), title: (r) => r.price_source ? `${r.price_source} · ${r.last_date}` : undefined },
        { key: "mv", label: t("Valor merc.", "Mkt value"), num: true, fmt: (x) => num(x) },
        { key: "unrealized", label: t("Não realiz.", "Unrealised"), num: true, fmt: (x) => num(x), cls: (x) => signClass(x) },
        { key: "realized", label: t("Realizado", "Realised"), num: true, fmt: (x) => num(x), cls: (x) => signClass(x) },
        { key: "income", label: t("Proventos", "Income"), num: true, fmt: (x) => num(x) },
      ];
      const GROUPS: Record<string, string> = { qty: t("Posição", "Position"), avg: t("Posição", "Position"), cost: t("Posição", "Position"),
        last: t("Mercado", "Market"), mv: t("Mercado", "Market"), unrealized: t("Resultado", "Result"), realized: t("Resultado", "Result"), income: t("Resultado", "Result") };
      // Time-weighted return comes from PERF (daily valuation); filled in when it arrives.
      const perfCell = el("span", { class: "pf-fact-v" }, el("a", { href: "#", onclick: (e: Event) => { e.preventDefault(); v.run("PERF"); } }, t("calculando… · PERF »", "computing… · PERF »")));
      apiContract("perf.v1", "/api/perf?period=ALL", { signal: v.signal }).then((p: any) => {
        if (p.empty || !p.metrics) return;
        const m = p.metrics;
        perfCell.firstElementChild!.textContent = `${pct(m.twr, 2)} · ${m.pct_cdi != null ? `${num(m.pct_cdi * 100, 0)}% ${t("do CDI", "of CDI")}` : "CDI —"} · PERF »`;
        const c = signClass(m.twr);
        if (c) perfCell.classList.add(c);
      }).catch(() => { perfCell.firstElementChild!.textContent = "PERF »"; });
      const open = d.positions.filter((p: any) => Math.abs(p.qty) > 1e-9 || p.realized || p.income);
      v.setList?.(() => listOf("PORT", t("Carteira (posições abertas)", "Portfolio (open positions)"),
        open.filter((p: any) => Math.abs(p.qty) > 1e-9), (p: any) => p.ticker, "mixed"));
      const fv = (cls: string, ...c: (HTMLElement | string)[]) => el("span", { class: `pf-fact-v ${cls}`.trim() }, ...c);
      const shown = shownCols("PORT", cols);
      sh.show(el("div", { class: "pf-page" },
        el("div", { class: "pf-facts" },
          // BRL total at PTAX (C08); with several currencies the local sums follow; no rate = "—" with the reason.
          fact(t("Valor de mercado", "Market value"), fv("",
            d.market_value != null ? `R$ ${num(d.market_value)}` : "—",
            Object.keys(d.market_value_by_currency ?? {}).length > 1
              ? el("span", { class: "muted" }, ` (${Object.entries(d.market_value_by_currency as Record<string, number>)
                  .map(([c, x]) => `${c} ${num(x)}`).join(" · ")})`) : "",
            // the PTAX rate(s) used for the BRL total (fx block), so the conversion is visible
            Object.keys(d.fx ?? {}).length
              ? el("span", { class: "muted" }, ` · ${Object.entries(d.fx as Record<string, { rate: number; date: string }>)
                  .map(([c, f]) => `${c} ${num(f.rate, 4)} ${t("em", "on")} ${String(f.date).split("-").reverse().join("/")}`)
                  .join(" · ")} (PTAX)`) : ""), d.market_value_reason ?? ""),
          fact(t("Proventos recebidos", "Income received"), fv("",
            d.income != null ? `R$ ${num(d.income)}` : "—",
            d.income == null && d.income_reason ? el("span", { class: "muted" }, ` (${d.income_reason})`) : ""), d.income_reason ?? ""),
          fact("MWR (XIRR)", fv(signClass(d.mwr),
            d.mwr != null ? pct(d.mwr, 2) + t(" a.a.", " p.a.") : "—",
            d.mwr == null && d.mwr_reason ? el("span", { class: "muted" }, ` (${d.mwr_reason})`) : ""), d.mwr_reason ?? ""),
          fact(t("TWR desde o início", "TWR since inception"), perfCell),
          fact(t("Base de custo", "Cost basis"), fv("muted", d.basis)),
          ...d.cash.map((c: any) => fact(`${t("Caixa", "Cash")} ${c.account} ${c.currency}`, fv(signClass(c.balance), num(c.balance))))),
        // Visão geral (portview.ts): look-through, events, news, currency, income, derivatives — each card lazy and on its own
        open.some((p: any) => Math.abs(p.qty) > 1e-9) ? portOverview(v) : null,
        open.length ? findable(groupHead(table(open, shown, { sortable: true }), shown, (k) => GROUPS[k] ?? null))
          : el("div", { class: "empty" }, t("Sem posições — registre operações em LEDGER", "No positions — record trades in LEDGER"),
              el("div", { class: "ex" }, el("button", { class: "chip", onclick: () => v.run("LEDGER") }, "LEDGER"))),
        el("div", { class: "note" }, d.note,
          d.metadata?.portfolio?.missing_prices?.length
            ? ` ${t("Sem preço (fora do valor de mercado)", "No price (left out of the market value)")}: ${d.metadata.portfolio.missing_prices.join(", ")}.` : "",
          d.market_value == null && d.market_value_reason
            ? ` ${t("Sem cotação PTAX para converter o valor de mercado para R$.", "No PTAX rate to convert the market value to BRL.")}` : "",
          d.metadata?.stale ? ` ${t("Há preços desatualizados.", "Some prices are stale.")}` : "")));
      sh.bar.loaded(cols);
      setExceptions(v, [
        ...(d.metadata?.portfolio?.missing_prices ?? []).map((x: string) => t(`${x}: sem preço — fora do valor de mercado`, `${x}: no price — left out of the market value`)),
        ...(d.market_value == null && d.market_value_reason ? [t("Sem PTAX para converter o valor de mercado", "No PTAX rate to convert the market value")] : []),
        ...(d.metadata?.stale ? [t("Há preços desatualizados", "Some prices are stale")] : []),
      ]);
      v.setExport(() => tableExport("carteira", open, cols), { manifests: [d.manifest] });  // the ledger answer only
      v.status({ source: "ledger manual", base: "BRL", badge: "manual", badgeText: "Manual" });
    } catch (e) {
      sh.into(() => showError(v, e));
    }
  },
});

// ================================================================== LEDGER (reference 4: administration grid)

register({
  name: "LEDGER",
  title: ["Livro de operações", "Transaction ledger"],
  usage: "LEDGER",
  help: [
    "Livro manual somente-acréscimo: compras, vendas, dividendos, JCP, taxas, aportes, retiradas e desdobramentos. Correções são feitas por ESTORNO (linha REVERSAL) + novo lançamento; nada é apagado.",
    "Append-only manual ledger: buys, sells, dividends, JCP, fees, deposits, withdrawals and splits. Corrections are a REVERSAL line plus a new entry; nothing is deleted.",
  ],
  async render(v) {
    const kind = el("select", { class: "field" }, ["BUY", "SELL", "DIVIDEND", "JCP", "FEE", "DEPOSIT", "WITHDRAW", "SPLIT"].map((k) => el("option", { value: k }, k))) as HTMLSelectElement;
    const f = {
      trade_date: el("input", { class: "field", type: "date", value: new Date().toISOString().slice(0, 10) }) as HTMLInputElement,
      account: el("input", { class: "field", value: "PRINCIPAL" }) as HTMLInputElement,
      ticker: el("input", { class: "field", placeholder: "PETR4", style: { textTransform: "uppercase" } }) as HTMLInputElement,
      qty: el("input", { class: "field num", type: "number", step: "any" }) as HTMLInputElement,
      price: el("input", { class: "field num", type: "number", step: "any", title: t("SPLIT: razão (ex.: 2)", "SPLIT: ratio (e.g. 2)") }) as HTMLInputElement,
      amount: el("input", { class: "field num", type: "number", step: "any", title: t("Valor para proventos/taxas/aportes", "Amount for income/fees/deposits") }) as HTMLInputElement,
      note: el("input", { class: "field" }) as HTMLInputElement,
    };
    const add = async () => {
      try {
        await post("/api/ledger", { kind: kind.value, trade_date: f.trade_date.value, account: f.account.value, ticker: f.ticker.value,
                                    qty: f.qty.value, price: f.price.value, amount: f.amount.value, note: f.note.value });
        toast(t("Lançamento registrado", "Entry recorded"));
        v.retail(v.ctx.tails);
      } catch (e) {
        toast(String((e as Error).message));
      }
    };
    // The new-entry row: the grid's bordered input cells, one per field, and Add (Enter in any cell adds too).
    const cell = (label: string, input: HTMLElement) => el("td", {}, el("label", { class: "pf-in" }, el("span", { class: "pf-in-l" }, label), input));
    const form = el("table", { class: "grid lined pf-entry", role: "form", "aria-label": t("Novo lançamento", "New entry") },
      el("tbody", {}, el("tr", {},
        el("td", { class: "rn rn-keep" }, "+"),
        cell(t("Tipo", "Kind"), kind), cell(t("Data", "Date"), f.trade_date), cell(t("Conta", "Account"), f.account),
        cell("Ticker", f.ticker), cell(t("Qtde", "Qty"), f.qty), cell(t("Preço", "Price"), f.price),
        cell(t("Valor", "Amount"), f.amount), cell(t("Nota", "Note"), f.note),
        el("td", { class: "pf-entry-go" }, el("button", { class: "btn primary", onclick: add }, t("Lançar", "Add"))))));
    form.addEventListener("keydown", (e) => e.key === "Enter" && add());
    const facts = el("div", { class: "pf-facts" });
    const list = el("div", { class: "pf-ledger" });
    const foot = el("div", { class: "pf-foot" });
    v.tool.replaceChildren(withBar(v, { title: t("Livro de operações", "Trade Ledger"), cmds: SUITE_CMDS("LEDGER") }, el("div", { class: "toolbar pf-ltb" },
      el("button", { class: "btn", onclick: () => v.run("PORT"), title: t("Posições (PORT)", "Positions (PORT)") }, t("‹ Carteira", "‹ Portfolio")),
      el("span", { class: "tb-sep" }),
      el("span", { class: "cap" }, t("Somente acréscimo · correções por estorno", "Append-only · corrections by reversal")))));
    v.body.replaceChildren(el("div", { class: "pf-page pf-ledger-page" }, facts, form, list, foot));
    try {
      const d: any = await apiContract("ledger.v1", "/api/ledger", { signal: v.signal });
      const reversed = new Set(d.entries.filter((e: any) => e.reverses_id).map((e: any) => e.reverses_id));
      const cols: Col<any>[] = [
        { key: "id", label: "#", num: true },
        { key: "trade_date", label: t("Data", "Date"), fmt: date },
        { key: "account", label: t("Conta", "Account") },
        { key: "kind", label: t("Tipo", "Kind") },
        { key: "ticker", label: "Ticker" },
        { key: "qty", label: t("Qtde", "Qty"), num: true, fmt: (x) => (x ? num(x, 0) : "") },
        { key: "price", label: t("Preço", "Price"), num: true, fmt: (x) => (x ? num(x, 4) : "") },
        { key: "amount", label: t("Caixa", "Cash"), num: true, fmt: (x) => num(x), cls: (x) => signClass(x) },
        { key: "note", label: t("Nota", "Note") },
        { key: "act", label: "", fmt: (_, r) => r.kind === "REVERSAL" ? el("span", { class: "muted" }, t(`estorna #${r.reverses_id}`, `reverses #${r.reverses_id}`))
            : reversed.has(r.id) ? el("span", { class: "muted" }, t("estornado", "reversed"))
            : el("button", { class: "btn sm pf-rev", title: t(`Estornar o lançamento #${r.id} (linha REVERSAL; nada é apagado)`, `Reverse entry #${r.id} (a REVERSAL line; nothing is deleted)`),
                             onclick: async () => {
                if (!confirm(t(`Estornar lançamento #${r.id}?`, `Reverse entry #${r.id}?`))) return;
                try { await post(`/api/ledger/${r.id}/reverse`, {}); v.retail(v.ctx.tails); } catch (e) { toast(String((e as Error).message)); }
              } }, t("estornar", "reverse")) },
      ];
      const entries: any[] = d.entries;
      const ccys = new Set(entries.map((e) => e.currency ?? "BRL"));
      const blank = " ";
      const totalCols: Col<any>[] = cols.map((c) => ({ ...c, cls: undefined, title: undefined,
        fmt: c.key === "id" ? () => "Σ"
          : c.key === "trade_date" ? () => t(`${entries.length} lançamentos`, `${entries.length} entries`)
          : c.key === "amount" ? (x) => (x == null ? "—" : num(x))
          : () => blank }));
      const cashSum = ccys.size === 1 ? entries.reduce((s, e) => s + (Number(e.amount) || 0), 0) : null;
      const accounts = [...new Set(entries.map((e) => e.account))];
      const days = entries.map((e) => e.trade_date).filter(Boolean).sort();
      const stamps = entries.map((e) => e.created_at).filter(Boolean).sort();
      fill(facts,
        fact(t("Lançamentos", "Entries"), el("span", { class: "pf-fact-v" }, String(entries.length))),
        fact(t("Estornos", "Reversals"), el("span", { class: "pf-fact-v" }, String(entries.filter((e) => e.kind === "REVERSAL").length))),
        accounts.length ? fact(t("Contas", "Accounts"), el("span", { class: "pf-fact-v" }, accounts.join(", "))) : null,
        days.length ? fact(t("Período", "Period"), el("span", { class: "pf-fact-v" }, `${date(days[0])} → ${date(days[days.length - 1])}`)) : null,
        fact(t("Moeda", "Currency"), el("span", { class: "pf-fact-v" }, [...ccys].join(", ") || "BRL")));
      list.replaceChildren(entries.length
        ? table(entries.slice().reverse(), cols, { footer: [{ rows: [{ amount: cashSum }], cols: totalCols, rowClass: () => "pf-tot" }] })
        : el("div", { class: "empty" }, t("Nenhum lançamento ainda", "No entries yet")));
      list.querySelector("table")?.classList.add("lined");
      fill(foot, el("span", { class: "pf-fact-l" }, t("Último lançamento registrado", "Last entry recorded")), " ",
        el("span", {}, stamps.length ? dateTime(stamps[stamps.length - 1]) : "—"));
      v.setExport(() => tableExport("ledger", d.entries, cols.slice(0, -1)), { manifests: [d.manifest] });
      v.status({ source: "ledger manual (append-only)", badge: "manual", badgeText: "Manual" });
    } catch (e) {
      showError(v, e);
    }
  },
});
