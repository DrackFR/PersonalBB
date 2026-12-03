// RMSI — the idea pipeline of the user's research (docs/rms.md, image 1; worker rmsviews.py GET /api/rms/pipeline).
// A grid grouped by the UD_BUYSIDE_EQ_IDEA_STAGE field: collapsible groups "▾ 2. WIP (18)" (empty stages hidden),
// amber tickers with the d / S flag, white company names, the stage as a solid pill, signed green / red changes and the
// computed columns on a dark-blue tint. Sort by any column inside the groups (default Days in Stage), optional
// columns from the Columns menu, stage chips / analyst / theme / search filters, "+ Add idea". A click on a ticker
// loads it into the panel's link group; double-click or Enter opens RMST; right-click a row for its actions (change
// stage, new note, edit values), on the ticker for the security's functions; drag a row onto a panel. Prices refresh
// every 60 s while the panel is visible.
// Tails: RMSI [STAGE …]
import "./rmsui.css";
import { api, post } from "../api";
import { looksLikeTicker, register, secLabel, withMarket } from "../command";
import { bilingual, date as fmtDate, num, t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { pickField } from "../screen";
import { load, save, settings } from "../state";
import type { ExportData, View } from "../types";
import { el, loading, showError, toast } from "../ui";
import { pointerAnchor, popUnder } from "./rmschart";
import * as k from "./rmsview-core";
import type { PipeRow } from "./rmsview-core";

const STORE = "pbb.rmsi";
const lang = (): k.Lang => (settings.lang === "en" ? "en" : "pt");

interface Prefs { collapsed: string[]; sort: k.Sort | null; cols: string[]; px: k.PxMode; filter: k.PipeFilter }
const defaults = (): Prefs => ({ collapsed: [], sort: { key: "days", dir: "asc" }, cols: [], px: "auto", filter: k.emptyFilter() });
function loadPrefs(): Prefs {
  const p = { ...defaults(), ...load<Partial<Prefs>>(STORE, {}) };
  p.filter = { ...k.emptyFilter(), ...(p.filter ?? {}) };
  if (!Array.isArray(p.collapsed)) p.collapsed = [];
  if (!Array.isArray(p.cols)) p.cols = [];
  return p;
}

// ------------------------------------------------------------------ columns

interface ColDef {
  key: string; head: () => string; w: number; align: "l" | "c" | "r";
  /** Italic header (fields read from the security or the user's values, as in image 1). */ it?: boolean;
  /** Computed column (dark-blue tint). */ calc?: boolean;
  /** Offered in the Columns menu, hidden by default. */ opt?: boolean;
  numeric?: boolean; field?: string;
  cell(r: PipeRow, td: HTMLTableCellElement, px: k.PxMode): void;
  csv(r: PipeRow): string | number | null;
}

/** A signed % cell; when the value is missing and `why` is given, a muted dash whose tooltip says why. */
const pctCell = (val: k.N, td: HTMLTableCellElement, why: string | null) => {
  const s = k.signedPct(val, lang());
  if (s) { td.textContent = s; const c = k.signOf(val); if (c) td.classList.add(c); }
  else if (why) td.append(el("span", { class: "rms-nan", title: why }, "—"));
};
const NO_INPUTS = () => t("Sem os dados do cálculo (preço ou data)", "Missing inputs for the computation (price or date)");
const pxCell = (val: k.N, td: HTMLTableCellElement, px: k.PxMode, r?: PipeRow) => {
  td.textContent = k.fmtPx(val, lang(), px);
  if (val != null) td.title = `${num(val, 4)}${r?.currency ? ` ${r.currency}` : ""}`;
};
const ratio = (v: k.N) => (v == null || !Number.isFinite(v) ? null : Math.round(v * 10000) / 10000);

const COLS: ColDef[] = [
  { key: "ticker", head: () => "Ticker", w: 118, align: "l",
    cell: (r, td) => {
      td.classList.add("tk");
      td.append(el("span", { class: "rmsi-tkb", title: t("Clique: carrega no grupo do painel · duplo clique: RMST", "Click: load into the panel's group · double-click: RMST") }, k.shortLabel(secLabel(r.ticker))));
      if (r.error) td.append(el("span", { class: "rms-warn", title: bilingual(r.error) }, " ⚠"));
    },
    csv: (r) => r.ticker },
  { key: "flag", head: () => "", w: 16, align: "r",
    cell: (r, td) => {
      td.classList.add("rmsi-flag");
      const f = r.flag ?? "";
      td.textContent = f;
      if (f) td.title = f === "d" ? t("Preço atrasado / fechamento anterior", "Delayed / prior close") : f === "S" ? t("Na carteira (LEDGER)", "Held in the ledger") : f;
    },
    csv: (r) => r.flag ?? "" },
  { key: "name", head: () => t("Nome da empresa", "Company Name"), w: 0, align: "l", it: true,
    cell: (r, td) => { td.classList.add("nm"); td.textContent = r.name ?? ""; td.title = r.name ?? ""; }, csv: (r) => r.name ?? "" },
  { key: "last", head: () => t("Último preço", "Last Price"), w: 76, align: "c", it: true, numeric: true,
    cell: (r, td, px) => { pxCell(r.last, td, px, r); if (r.last_date) td.title += ` · ${fmtDate(r.last_date)}`; }, csv: (r) => r.last ?? null },
  { key: "stage", head: () => t("Estágio", "Idea Stage"), w: 86, align: "c", field: k.F.stage,
    cell: (r, td) => {
      if (!r.stage) return;
      td.classList.add("rms-pill");
      td.style.background = `var(${k.stageToken(r.stage)})`;
      td.textContent = String(r.stage).toUpperCase();
      if (r.stage_since) td.title = `${t("desde", "since")} ${fmtDate(r.stage_since)}`;
    },
    csv: (r) => r.stage ?? "" },
  { key: "days", head: () => t("Dias no estágio", "Days in Stage"), w: 70, align: "c", calc: true, numeric: true,
    cell: (r, td) => { td.textContent = r.days_in_stage == null ? "" : num(r.days_in_stage, 0); }, csv: (r) => r.days_in_stage ?? null },
  { key: "pxs", head: () => t("Var. no estágio", "Px Chg in Stage"), w: 78, align: "c", calc: true, numeric: true,
    cell: (r, td) => { pctCell(r.px_chg_in_stage, td, r.stage ? NO_INPUTS() : null); if (r.px_at_stage != null) td.title = `${t("preço no início", "price at start")} ${num(r.px_at_stage, 2)}`; },
    csv: (r) => ratio(r.px_chg_in_stage) },
  { key: "rec", head: () => "Rec", w: 66, align: "c", it: true, field: k.F.rec,
    cell: (r, td) => { td.textContent = r.rec ?? ""; if (r.rec_since) td.title = `${t("desde", "since")} ${fmtDate(r.rec_since)}`; }, csv: (r) => r.rec ?? "" },
  { key: "pxr", head: () => t("Var. desde a rec.", "Px Chg Since Rec"), w: 78, align: "c", calc: true, numeric: true,
    cell: (r, td) => { pctCell(r.px_chg_since_rec, td, r.rec ? NO_INPUTS() : t("Sem recomendação registrada", "No recommendation recorded")); if (r.px_at_rec != null) td.title = `${t("preço na recomendação", "price at the call")} ${num(r.px_at_rec, 2)}`; },
    csv: (r) => ratio(r.px_chg_since_rec) },
  { key: "base", head: () => t("Alvo base", "Base PT"), w: 74, align: "c", it: true, numeric: true, field: k.F.base,
    cell: (r, td, px) => pxCell(r.base_pt, td, px, r), csv: (r) => r.base_pt ?? null },
  { key: "exp", head: () => t("Retorno esperado", "Exp Return"), w: 78, align: "c", calc: true, numeric: true,
    cell: (r, td) => pctCell(r.exp_return, td, null), csv: (r) => ratio(r.exp_return) },
  // optional columns (Columns menu)
  { key: "bull", head: () => t("Alvo otimista", "Bull PT"), w: 74, align: "c", it: true, opt: true, numeric: true, field: k.F.bull,
    cell: (r, td, px) => { pxCell(r.bull_pt, td, px, r); if (r.bull_return != null) td.title += ` · ${k.signedPct(r.bull_return, lang())}`; }, csv: (r) => r.bull_pt ?? null },
  { key: "bear", head: () => t("Alvo pessimista", "Bear PT"), w: 74, align: "c", it: true, opt: true, numeric: true, field: k.F.bear,
    cell: (r, td, px) => { pxCell(r.bear_pt, td, px, r); if (r.bear_return != null) td.title += ` · ${k.signedPct(r.bear_return, lang())}`; }, csv: (r) => r.bear_pt ?? null },
  { key: "rr", head: () => t("Risco/retorno", "Risk/Reward"), w: 70, align: "c", calc: true, opt: true, numeric: true,
    cell: (r, td) => { td.textContent = r.risk_reward == null ? "" : num(r.risk_reward, 2); const c = k.signOf(r.risk_reward); if (c) td.classList.add(c); },
    csv: (r) => r.risk_reward ?? null },
  { key: "theme", head: () => t("Tema", "Theme"), w: 120, align: "l", opt: true, field: k.F.theme,
    cell: (r, td) => { td.textContent = r.theme ?? ""; td.title = r.theme ?? ""; }, csv: (r) => r.theme ?? "" },
  { key: "analyst", head: () => t("Analista", "Analyst"), w: 110, align: "l", opt: true, field: k.F.analyst,
    cell: (r, td) => { td.textContent = r.analyst ?? ""; td.title = r.analyst ?? ""; }, csv: (r) => r.analyst ?? "" },
  { key: "conviction", head: () => t("Convicção", "Conviction"), w: 66, align: "c", opt: true, numeric: true,
    cell: (r, td) => { td.textContent = r.conviction == null ? "" : String(r.conviction); }, csv: (r) => (r.conviction == null ? "" : String(r.conviction)) },
  { key: "weight", head: () => t("Peso %", "Weight %"), w: 64, align: "c", opt: true, numeric: true,
    cell: (r, td) => { td.textContent = r.weight == null ? "" : num(r.weight, 2); }, csv: (r) => r.weight ?? null },
  { key: "note", head: () => t("Última nota", "Last Note"), w: 220, align: "l", opt: true,
    cell: (r, td) => {
      const n = r.last_note;
      if (!n) return;
      td.classList.add("rmsi-note");
      td.dataset.note = String(n.id);
      td.title = `${n.title}${n.doc_date ? ` · ${fmtDate(n.doc_date)}` : ""}${r.n_notes ? ` · ${r.n_notes} ${t("notas", "notes")}` : ""}`;
      td.append(n.title, n.doc_date ? el("span", { class: "rms-hint" }, fmtDate(n.doc_date)) : "");
    },
    csv: (r) => r.last_note?.title ?? "" },
];

// ------------------------------------------------------------------ the function

register({
  name: "RMSI",
  title: ["Pipeline de ideias (RMS)", "Idea pipeline (RMS)"],
  usage: "RMSI [IDEA|WIP|ACTIVE|APPROVED|INVESTED|EXITED|PASSED …]",
  tails: ["IDEA", "WIP", "ACTIVE", "APPROVED", "INVESTED", "EXITED", "PASSED"],
  examples: ["RMSI", "RMSI WIP ACTIVE"],
  help: [
    "Pipeline das suas ideias de investimento, agrupado pelo campo UD_BUYSIDE_EQ_IDEA_STAGE (1. Ideia, 2. Em análise, 3. Ativa, 4. Aprovada, 5. Investida, 6. Encerrada, 7. Descartada; estágios vazios ficam ocultos). Por linha: ticker (d = preço do fechamento anterior, S = na carteira), empresa, último preço, estágio, dias no estágio e a variação do preço desde que entrou nele, recomendação e a variação desde ela, alvo base e o retorno esperado (alvo / preço − 1); as colunas calculadas ficam em fundo azul. O menu Colunas acrescenta alvos otimista e pessimista, risco/retorno, tema, analista, convicção, peso na carteira e a última nota. Clique num cabeçalho para ordenar dentro dos grupos (padrão: dias no estágio) e num grupo para recolhê-lo (fica salvo). Filtros: estágios, analista, tema e busca. Clique no ticker para carregá-lo nos painéis do grupo; duplo clique ou Enter abre o RMST; botão direito na linha muda o estágio, cria uma nota (NOTE) ou edita os valores; no ticker abre as funções do ativo; arraste a linha para outro painel. + Adicionar ideia grava o estágio de um ticker novo. Preços atualizam a cada 60 s com o painel visível. Dados pessoais (RMS).",
    "Pipeline of your investment ideas, grouped by the UD_BUYSIDE_EQ_IDEA_STAGE field (1. Idea, 2. WIP, 3. Active, 4. Approved, 5. Invested, 6. Exited, 7. Passed; empty stages are hidden). Per row: ticker (d = prior close, S = held in the ledger), company, last price, stage, days in the stage and the price change since it entered, recommendation and the change since it, base target and the expected return (target / price − 1); computed columns sit on a blue tint. The Columns menu adds bull and bear targets, risk/reward, theme, analyst, conviction, portfolio weight and the last note. Click a header to sort inside the groups (default: days in stage) and a group to collapse it (remembered). Filters: stages, analyst, theme and search. Click a ticker to load it into the panels of the group; double-click or Enter opens RMST; right-click a row to change its stage, write a note (NOTE) or edit its values; right-click the ticker for the security's functions; drag a row onto another panel. + Add idea sets the stage of a new ticker. Prices refresh every 60 s while the panel is visible. Personal data (RMS).",
  ],
  async render(v: View) {
    const prefs = loadPrefs();
    const tails = v.ctx.tails.map((x) => x.toUpperCase()).filter((x) => k.STAGES.some((s) => s.value === x));
    if (tails.length) prefs.filter.stages = tails;
    const persist = () => save(STORE, { ...prefs, filter: { ...prefs.filter, q: "" } });
    let data: k.Pipeline | null = null;
    let sel: string | null = null;
    let loadedAt = "";

    // ---- toolbar
    const q = el("input", { type: "search", class: "field sm rmsi-q", placeholder: t("Buscar ticker, nome, tema…", "Search ticker, name, theme…"),
                            value: prefs.filter.q, "aria-label": t("Buscar", "Search") }) as HTMLInputElement;
    let qTimer = 0;
    q.addEventListener("input", () => { clearTimeout(qTimer); qTimer = window.setTimeout(() => { prefs.filter.q = q.value; paint(); }, 120); });
    q.addEventListener("keydown", (e) => { if (e.key === "Escape" && q.value) { e.stopPropagation(); q.value = ""; prefs.filter.q = ""; paint(); } if (e.key === "ArrowDown") { e.preventDefault(); wrap.focus(); move(1); } });
    const chips = el("span", { class: "seg rmsi-chips", role: "group", "aria-label": t("Estágios", "Stages") });
    const picks = el("span", { class: "rmsi-picks" });
    const addBtn = el("button", { type: "button", class: "btn sm", title: t("Gravar o estágio de um ticker novo", "Set the stage of a new ticker"),
                                  onclick: (e: Event) => addIdea(e.currentTarget as HTMLElement) }, t("+ Adicionar ideia", "+ Add idea"));
    const colBtn = el("button", { type: "button", class: "btn sm", onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, columnMenu(), { plain: true, cls: "fa-menu" }) },
      t("Colunas ▾", "Columns ▾"));
    const actBtn = el("button", { type: "button", class: "btn sm", title: t("Ações da linha selecionada", "Actions on the selected row"),
                                  onclick: (e: Event) => { const r = selected(); if (r) openMenu(e.currentTarget as HTMLElement, rowMenu(r), { plain: true, cls: "fa-menu" }); else toast(t("Selecione uma linha", "Select a row")); } },
      t("Ações ▾", "Actions ▾"));
    const refBtn = el("button", { type: "button", class: "btn sm", title: t("Atualizar agora", "Refresh now"), onclick: () => void reload(false) }, "↻");
    v.tool.replaceChildren(el("div", { class: "rmsi-bar" }, chips, picks, q, el("span", { class: "tb-spacer" }), addBtn, colBtn, actBtn, refBtn));

    // ---- grid
    const wrap = el("div", { class: "rmsi-wrap", tabindex: "0" });
    const msg = el("div", { class: "rmsi-msg", hidden: true });

    const visibleCols = () => COLS.filter((c) => !c.opt || prefs.cols.includes(c.key));
    const groups = () => k.groupPipeline(data, prefs.filter, prefs.sort);
    const flatVisible = () => groups().flatMap((g) => (prefs.collapsed.includes(g.stage.value) ? [] : g.rows));
    const selected = () => (sel ? k.allRows(data).find((r) => r.ticker === sel) ?? null : null);

    function paintBar() {
      const rows = k.allRows(data);
      const count = (s: string) => rows.filter((r) => String(r.stage ?? "").toUpperCase() === s && k.rowMatches(r, { ...prefs.filter, stages: [] })).length;
      const present = (data?.stages ?? []).map((s) => s.value).filter((s) => count(s) > 0 || prefs.filter.stages.includes(s));
      chips.replaceChildren(
        el("button", { type: "button", class: `chip sm${prefs.filter.stages.length ? "" : " on"}`, "aria-pressed": String(!prefs.filter.stages.length),
                       onclick: () => { prefs.filter.stages = []; persist(); paint(); } }, t("Todos", "All")),
        ...present.map((s) => {
          const on = prefs.filter.stages.includes(s);
          return el("button", { type: "button", class: `chip sm${on ? " on" : ""}`, "aria-pressed": String(on),
                                title: t("Clique: só este estágio · Ctrl+clique: soma ao filtro", "Click: this stage only · Ctrl+click: add to the filter"),
                                onclick: (e: MouseEvent) => {
                                  const multi = e.ctrlKey || e.metaKey || e.shiftKey;
                                  prefs.filter.stages = multi ? (on ? prefs.filter.stages.filter((x) => x !== s) : [...prefs.filter.stages, s]) : on && prefs.filter.stages.length === 1 ? [] : [s];
                                  persist(); paint();
                                } },
            el("i", { class: "rms-sw", style: { background: `var(${k.stageToken(s)})` } }), s, el("span", { class: "rmsi-n" }, String(count(s))));
        }));
      const pick = (key: "analyst" | "theme", label: string) => {
        const cur = prefs.filter[key];
        return pickField(`${label}: ${cur || t("Todos", "All")}`, () => [
          { label: t("Todos", "All"), checked: !cur, run: () => { prefs.filter[key] = ""; persist(); paint(); } },
          ...k.distinct(rows, key).map((x, i): MenuItem => ({ label: x, checked: cur === x, sep: i === 0, run: () => { prefs.filter[key] = x; persist(); paint(); } })),
        ]);
      };
      picks.replaceChildren(pick("analyst", t("Analista", "Analyst")), pick("theme", t("Tema", "Theme")));
    }

    function paint() {
      paintBar();
      const cols = visibleCols();
      const gs = groups();
      const errs = Object.entries(data?.errors ?? {});
      msg.hidden = !errs.length;
      msg.textContent = errs.map(([s, e]) => `${s}: ${bilingual(String(e))}`).join(" · ");
      if (!data || !k.allRows(data).length) {
        wrap.replaceChildren(msg, el("div", { class: "empty" },
          t("Nenhuma ideia no pipeline. Use + Adicionar ideia, o UDF ou uma NOTE para gravar o campo UD_BUYSIDE_EQ_IDEA_STAGE de um ticker.",
            "No ideas in the pipeline yet. Use + Add idea, UDF or a NOTE to set a ticker's UD_BUYSIDE_EQ_IDEA_STAGE field."),
          el("div", { class: "ex" }, el("button", { type: "button", class: "chip", onclick: (e: Event) => addIdea(e.currentTarget as HTMLElement) }, t("+ Adicionar ideia", "+ Add idea")))));
        return;
      }
      const fixedW = cols.reduce((s, c) => s + (c.w || 0), 0);
      const tbl = el("table", { class: "grid rmsi-grid", style: { minWidth: `${fixedW + 200}px` } });
      tbl.append(el("colgroup", {}, ...cols.map((c) => el("col", { style: c.w ? { width: `${c.w}px` } : undefined }))));
      // header: the column names, then the grouping field's row (image 1)
      const sort = prefs.sort;
      const h1 = el("tr", {}, ...cols.map((c) => {
        const on = sort?.key === c.key;
        const th = el("th", { class: [c.align === "c" ? "c" : c.align === "r" ? "r" : "", c.it ? "it" : "", c.calc ? "calc" : "", c.key === "flag" ? "rmsi-flag" : "", c.key !== "flag" ? "sortable" : ""].filter(Boolean).join(" "),
                              "aria-sort": on ? (sort!.dir === "asc" ? "ascending" : "descending") : undefined,
                              title: c.key === "flag" ? undefined : `${c.field ? `${c.field} · ` : ""}${t("Clique para ordenar dentro dos grupos", "Click to sort inside the groups")}` },
          c.head(), on ? el("span", { class: "rmsi-sm", "aria-hidden": "true" }, sort!.dir === "asc" ? "▲" : "▼") : null);
        if (c.key !== "flag") th.addEventListener("click", () => { prefs.sort = k.nextSort(prefs.sort, c.key, !!c.numeric); persist(); paint(); });
        return th;
      }));
      const stageAt = Math.max(1, cols.findIndex((c) => c.key === "stage"));
      const h2 = el("tr", { class: "rmsi-field" },
        el("td", { colspan: String(stageAt), title: t("Campo de agrupamento", "Grouping field") }, data.field ?? k.F_STAGE),
        ...cols.slice(stageAt).map((c) => el("td", { class: c.calc ? "calc" : "" })));
      tbl.append(el("thead", {}, h1, h2));
      const body = el("tbody");
      const px = prefs.px;
      for (const g of gs) {
        const closed = prefs.collapsed.includes(g.stage.value);
        const label = `${g.stage.order}. ${g.stage.value} (${g.rows.length})`;
        const gr = el("tr", { class: "rmsi-grp", "data-stage": g.stage.value, "aria-expanded": String(!closed),
                              title: `${g.stage.label ?? g.stage.value} · ${closed ? t("clique para abrir", "click to expand") : t("clique para recolher", "click to collapse")}` },
          el("td", { colspan: String(cols.length) }, el("span", { class: "rmsi-caret" }, closed ? "▶" : "▼"), label));
        gr.addEventListener("click", () => toggleGroup(g.stage.value));
        gr.addEventListener("contextmenu", (e) => {
          e.preventDefault();
          openMenu(pointerAnchor(e), [
            { label: t("Recolher todos", "Collapse all"), run: () => { prefs.collapsed = gs.map((x) => x.stage.value); persist(); paint(); } },
            { label: t("Abrir todos", "Expand all"), run: () => { prefs.collapsed = []; persist(); paint(); } },
            { label: t(`Só ${g.stage.value}`, `Only ${g.stage.value}`), sep: true, run: () => { prefs.filter.stages = [g.stage.value]; persist(); paint(); } },
          ], { plain: true });
        });
        body.append(gr);
        if (closed) continue;
        for (const r of g.rows) {
          const tr = el("tr", { class: `rmsi-row${r.ticker === sel ? " sel" : ""}`, "data-sec": r.ticker, "data-tk": r.ticker });
          for (const c of cols) {
            const td = el("td", { class: [c.align === "c" ? "c" : c.align === "r" ? "r" : "", c.calc ? "calc" : ""].filter(Boolean).join(" ") });
            c.cell(r, td, px);
            tr.append(td);
          }
          body.append(tr);
        }
      }
      tbl.append(body);
      wrap.replaceChildren(msg, tbl);
      if (!gs.length) wrap.append(el("div", { class: "empty" }, t("Nenhuma ideia com estes filtros.", "No ideas match these filters."),
        el("div", { class: "ex" }, el("button", { type: "button", class: "chip", onclick: () => { prefs.filter = k.emptyFilter(); q.value = ""; persist(); paint(); } }, t("Limpar filtros", "Clear filters")))));
    }

    const toggleGroup = (s: string) => {
      prefs.collapsed = prefs.collapsed.includes(s) ? prefs.collapsed.filter((x) => x !== s) : [...prefs.collapsed, s];
      persist();
      paint();
    };
    const select = (tk: string | null, scroll = false) => {
      sel = tk;
      wrap.querySelectorAll("tr.rmsi-row.sel").forEach((n) => n.classList.remove("sel"));
      const tr = tk ? [...wrap.querySelectorAll<HTMLElement>("tr.rmsi-row")].find((n) => n.dataset.tk === tk) : null;
      tr?.classList.add("sel");
      if (scroll) tr?.scrollIntoView({ block: "nearest" });
    };
    const move = (d: number) => {
      const rows = flatVisible();
      if (!rows.length) return;
      const i = rows.findIndex((r) => r.ticker === sel);
      const j = i < 0 ? (d > 0 ? 0 : rows.length - 1) : Math.max(0, Math.min(rows.length - 1, i + d));
      select(rows[j].ticker, true);
    };
    const openTear = (tk: string) => v.run(`${tk} RMST`);

    // ---- row events (delegated)
    const rowOf = (e: Event) => (e.target as HTMLElement).closest<HTMLElement>("tr.rmsi-row");
    wrap.addEventListener("click", (e) => {
      const tr = rowOf(e);
      if (!tr) return;
      const tk = tr.dataset.tk!;
      select(tk);
      const note = (e.target as HTMLElement).closest<HTMLElement>("td.rmsi-note");
      if (note?.dataset.note) { v.run(`NOTE ${note.dataset.note}`); return; }
      if ((e.target as HTMLElement).closest(".rmsi-tkb")) v.link(tk);
    });
    wrap.addEventListener("dblclick", (e) => { const tr = rowOf(e); if (tr) openTear(tr.dataset.tk!); });
    wrap.addEventListener("contextmenu", (e) => {
      const tr = rowOf(e);
      if (!tr || (e.target as HTMLElement).closest("td.tk")) return;   // the ticker keeps the security menu (secactions.ts)
      e.preventDefault();
      select(tr.dataset.tk!);
      const r = selected();
      if (r) openMenu(pointerAnchor(e), rowMenu(r), { plain: true });
    });
    wrap.addEventListener("keydown", (e) => {
      if (e.target !== wrap) return;
      if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); move(e.key === "ArrowDown" ? 1 : -1); }
      else if (e.key === "Enter" && sel) { e.preventDefault(); openTear(sel); }
      else if (e.key === "ContextMenu" && sel) {
        e.preventDefault();
        const tr = [...wrap.querySelectorAll<HTMLElement>("tr.rmsi-row")].find((n) => n.dataset.tk === sel);
        const r = selected();
        if (tr && r) openMenu(tr.querySelector<HTMLElement>("td.nm") ?? tr, rowMenu(r), { plain: true });
      }
    });

    // ---- menus and actions
    const setStage = async (tk: string, stage: string) => {
      try {
        await post("/api/rms", { op: "fields", ticker: tk, values: { [k.F_STAGE]: stage } }, {}, { signal: v.signal });
        toast(t(`${tk}: estágio ${stage}`, `${tk}: stage ${stage}`), 1800);
        await reload(true);
      } catch (e) {
        if ((e as Error)?.name !== "AbortError") toast((e as Error).message);
      }
    };
    const editValues = (tk: string) =>
      void import("./udfedit").then((m) => m.openFieldEditor(tk, { onSaved: () => void reload(true) }))
        .catch((e) => toast(`UDF: ${(e as Error).message}`));
    function rowMenu(r: PipeRow): MenuItem[] {
      const tk = r.ticker;
      return [
        { label: t("Abrir tearsheet (RMST)", "Open tearsheet (RMST)"), head: k.shortLabel(secLabel(tk)), run: () => openTear(tk) },
        ...(v.newTab ? [{ label: t("RMST em nova aba", "RMST in a new tab"), run: () => v.newTab!({ fn: "RMST", security: tk, tails: [] }) }] : []),
        { label: t("Carregar no grupo do painel", "Load into the panel's group"), run: () => v.link(tk) },
        ...k.STAGES.map((s, i): MenuItem => ({ label: `${s.order}. ${s.value}`, swatch: `var(${k.stageToken(s.value)})`, checked: String(r.stage ?? "").toUpperCase() === s.value,
                                               head: i === 0 ? t("Mudar estágio", "Change stage") : undefined, sep: i === 0,
                                               run: () => { if (String(r.stage ?? "").toUpperCase() !== s.value) void setStage(tk, s.value); } })),
        { label: t("Nova nota (NOTE)", "New note (NOTE)"), sep: true, run: () => v.run(`NOTE NEW ${tk}`) },
        ...(r.last_note ? [{ label: t(`Última nota: ${r.last_note.title}`, `Last note: ${r.last_note.title}`), run: () => v.run(`NOTE ${r.last_note!.id}`) }] : []),
        { label: t("Editar valores (UDF)…", "Edit values (UDF)…"), run: () => editValues(tk) },
        { label: t("Gráfico (CHART)", "Chart (CHART)"), sep: true, run: () => v.run(`${tk} CHART`) },
        { label: t("Copiar ticker", "Copy ticker"), run: () => void navigator.clipboard?.writeText(tk).then(() => toast(t(`${tk} copiado`, `${tk} copied`), 1500)) },
      ];
    }
    function columnMenu(): MenuItem[] {
      const opt = COLS.filter((c) => c.opt);
      return [
        ...opt.map((c, i): MenuItem => ({ label: c.head(), checked: prefs.cols.includes(c.key), head: i === 0 ? t("Colunas extras", "Extra columns") : undefined,
                                          run: () => { prefs.cols = prefs.cols.includes(c.key) ? prefs.cols.filter((x) => x !== c.key) : [...prefs.cols, c.key]; persist(); paint(); } })),
        ...(["auto", "0", "2"] as k.PxMode[]).map((m, i): MenuItem => ({
          label: m === "auto" ? t("Automático", "Automatic") : m === "0" ? t("Inteiros", "Whole numbers") : t("2 casas", "2 decimals"),
          checked: prefs.px === m, sep: i === 0, head: i === 0 ? t("Casas dos preços", "Price decimals") : undefined,
          run: () => { prefs.px = m; persist(); paint(); } })),
        { label: t("Restaurar padrão", "Restore defaults"), sep: true, run: () => { const d = defaults(); prefs.cols = d.cols; prefs.sort = d.sort; prefs.px = d.px; persist(); paint(); } },
      ];
    }
    function addIdea(anchor: HTMLElement) {
      const tkIn = el("input", { class: "field sm", placeholder: "NVDA US / PETR4", "aria-label": "Ticker", style: { textTransform: "uppercase" } }) as HTMLInputElement;
      let stage = "IDEA";
      const pills = el("div", { class: "rms-pills", role: "radiogroup" });
      const paintPills = () => pills.replaceChildren(...k.STAGES.map((s) => el("button", { type: "button", role: "radio", "aria-checked": String(s.value === stage),
        class: s.value === stage ? "on" : "", style: { background: `var(${k.stageToken(s.value)})` }, onclick: () => { stage = s.value; paintPills(); } }, s.value)));
      paintPills();
      const rec = el("select", { class: "field sm" }, el("option", { value: "" }, "—"), ...k.RECS.map((x) => el("option", { value: x }, x))) as HTMLSelectElement;
      const base = el("input", { class: "field sm num", inputmode: "decimal", placeholder: t("opcional", "optional") }) as HTMLInputElement;
      const theme = el("input", { class: "field sm", placeholder: t("opcional", "optional"), list: "rmsi-themes" }) as HTMLInputElement;
      const dl = el("datalist", { id: "rmsi-themes" }, ...k.distinct(k.allRows(data), "theme").map((x) => el("option", { value: x })));
      const err = el("div", { class: "rms-err", hidden: true });
      const saveIt = async () => {
        const tok = tkIn.value.trim().toUpperCase().split(/\s+/).filter(Boolean);
        const [id] = tok.length ? withMarket(tok[0], tok[1]) : [""];
        if (!id || !looksLikeTicker(id)) { err.hidden = false; err.textContent = t("Ticker inválido", "Invalid ticker"); tkIn.focus(); return; }
        const values: Record<string, unknown> = { [k.F_STAGE]: stage };
        if (rec.value) values[k.F.rec] = rec.value;
        const b = k.parseNumber(base.value);
        if (base.value.trim() && b == null) { err.hidden = false; err.textContent = t("Alvo inválido", "Invalid target"); base.focus(); return; }
        if (b != null) values[k.F.base] = b;
        if (theme.value.trim()) values[k.F.theme] = theme.value.trim();
        try {
          await post("/api/rms", { op: "fields", ticker: id, values }, {}, { signal: v.signal });
          close();
          toast(t(`${id} adicionado em ${stage}`, `${id} added to ${stage}`), 2000);
          sel = id;
          await reload(true);
          select(id, true);
        } catch (e) {
          err.hidden = false;
          err.textContent = (e as Error).message;
        }
      };
      const form = el("div", { class: "rms-form" },
        el("label", {}, "Ticker"), tkIn,
        el("label", {}, t("Estágio", "Stage")), pills,
        el("label", {}, "Rec"), rec,
        el("label", {}, t("Alvo base", "Base PT")), base,
        el("label", {}, t("Tema", "Theme")), el("span", {}, theme, dl),
        err,
        el("div", { class: "rms-form-act" },
          el("button", { type: "button", class: "btn sm", onclick: () => close() }, t("Cancelar", "Cancel")),
          el("button", { type: "button", class: "btn sm primary", onclick: () => void saveIt() }, t("Gravar", "Save"))));
      form.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.target as HTMLElement).tagName !== "BUTTON") { e.preventDefault(); void saveIt(); } });
      const close = popUnder(anchor, form);
    }

    // ---- load, refresh, export, status
    async function reload(silent: boolean) {
      if (!silent) loading(v, "RMS");
      try {
        data = await api<k.Pipeline>("/api/rms/pipeline", { signal: v.signal });
        loadedAt = new Date().toISOString();
        if (!wrap.isConnected) v.body.replaceChildren(wrap);
        paint();
        if (sel) select(sel);
        const tot = data.totals ?? {};
        const n = k.allRows(data).length;
        v.status({ source: data.source ?? t("RMS (campos UD) + preços do terminal", "RMS (UD fields) + terminal prices"), ingested: data.asof ?? loadedAt,
                   base: t(`${n} ideias · ${tot.invested ?? 0} investidas`, `${n} ideas · ${tot.invested ?? 0} invested`),
                   badge: Object.keys(data.errors ?? {}).length ? "stale" : "fresh",
                   badgeText: Object.keys(data.errors ?? {}).length ? t("parcial", "partial") : t("atual", "fresh") });
      } catch (e) {
        if ((e as Error)?.name === "AbortError") return;
        if (silent && data) { v.status({ badge: "error", badgeText: t("falha ao atualizar", "refresh failed") }); return; }
        showError(v, e);
      }
    }
    v.setExport((): ExportData => {
      const cols = visibleCols().filter((c) => c.key !== "flag");
      const gs = groups();
      return {
        name: "rmsi_pipeline",
        header: [t("Grupo", "Group"), ...cols.map((c) => (c.key === "ticker" ? "Ticker" : c.head())), "Flag"],
        rows: gs.flatMap((g) => g.rows.map((r) => [`${g.stage.order}. ${g.stage.value}`, ...cols.map((c) => c.csv(r)), r.flag ?? ""])),
      };
    });
    v.tabMenu?.(() => [
      { label: t("+ Adicionar ideia", "+ Add idea"), run: () => addIdea(addBtn) },
      { label: t("Atualizar", "Refresh"), run: () => void reload(false) },
      ...(v.exportCsv ? [{ label: t("Exportar CSV", "Export CSV"), run: () => v.exportCsv!() }] : []),
    ]);
    v.subtitle(prefs.filter.stages.length ? prefs.filter.stages.join(" · ") : t("todos os estágios", "all stages"));
    await reload(false);
    v.every(60_000, () => reload(true));
  },
});
