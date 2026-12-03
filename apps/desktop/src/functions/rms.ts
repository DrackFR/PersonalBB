// RMS — research management hub (docs/rms.md, reference image 2): top menu row, tab row, "Search Criteria" + "Securities/Lists"
// amber fields, facet filter strip, Documents | Trends, results table, Missed Opportunities, alerts, drag & drop import.
// Everything comes from the worker's /api/rms/* routes (rms.py, rmssearch.py, rmsoffice.py, rmsviews.py).
import { api, post, qs } from "../api";
import { register } from "../command";
import { date as fmtDate, num, pct, t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { chevron, tabsRow } from "../screen";
import { load, save, settings } from "../state";
import type { View } from "../types";
import { downloadCsv, el, fill, toast } from "../ui";
import { check, docDialog, field, input } from "./docdialog";
import {
  FACET_FILTER, addChips, applyFacet, askPrompt, bucketRange, chipKey, chipLabel, chipTickers, emptyState, hasAnything, hasMore,
  highlight, importable, moveClass, newBadge, nextSort, parseChips, searchName, sortDocs, splitTails, stateFromQuery, stateToQuery, toParams, toggle,
  trendHeights, trendTicks, TAB_FUNCTIONS, type Chip, type DocRow, type ListFilter, type RmsState, type SortKey,
} from "./rms-core";
import "./rms.css";

const SVG_NS = "http://www.w3.org/2000/svg";
const PAGE = 100;
const en = () => settings.lang === "en";

interface Doc extends DocRow {
  doc_type: string; template?: string; team?: string | null; excerpts?: { text: string; hl: [number, number][] }[]; excerpt?: string;
  status?: string; source?: string; matches?: number; n_comments?: number; n_attachments?: number;
}
interface Tpl { id: string; group: string; name_pt: string; name_en: string; doc_type: string }

register({
  name: "RMS",
  aliases: ["RESEARCH", "NOTEBOOK"],
  title: ["Gestão de pesquisa (RMS)", "Research management (RMS)"],
  usage: "RMS [busca] · RMS @ticker",
  examples: ["RMS supply chain or ai", "RMS @NVDA.US", "RMS \"cadeia de suprimentos\""],
  help: [
    "Gestão de pesquisa (RMS): o caderno das suas notas de pesquisa. Busca booleana (e/ou/não, \"frases\", ticker:NVDA, tag:ai) com sinônimos, filtros por equipe, dono, tags, comunidade, modelo, setor, anotações e tópicos, tendência por mês, alertas de busca, importação de arquivos (.docx .eml .pdf .pptx .xlsx .md .txt…) por arrastar e soltar ou pela pasta de entrada, e as oportunidades perdidas. Criar nota abre o NOTE; o pipeline de ideias é o RMSI e a ficha de uma ação o RMST.",
    "Research management (RMS): the notebook of your research notes. Boolean search (and/or/not, \"phrases\", ticker:NVDA, tag:ai) with synonyms, filters by team, owner, tags, community, template, industry, annotations and topics, a monthly trend, search alerts, file import (.docx .eml .pdf .pptx .xlsx .md .txt…) by drag and drop or the inbox folder, and missed opportunities. Create Note opens NOTE; the idea pipeline is RMSI and a security's tearsheet RMST.",
  ],
  render(v: View) {
    const key = `pbb.rms.state.${v.panelId}`;
    const saved = load<string>(key, "");
    let st: RmsState = saved ? stateFromQuery(saved) : emptyState();
    const typed = splitTails(v.ctx.tails, v.ctx.security);
    if (typed.q || typed.chips.length) {
      st = { ...st, q: typed.q || st.q, chips: addChips(st.chips, typed.chips), tab: "notebook" };
    }
    let docs: Doc[] = [];
    let data: any = null;
    let trend: any = null;
    let missed: any = null;
    let meta: any = null;
    let templates: Tpl[] = [];
    let alerts: any = { alerts: [], total_new: 0 };
    let error = "";
    let busy = false;
    let ctl: AbortController | null = null;
    let timer = 0;
    let resolved: Record<string, string[]> = {};

    v.onDispose(() => { ctl?.abort(); clearTimeout(timer); });
    const persist = () => save(key, stateToQuery(st));
    const tickers = () => chipTickers(st.chips, resolved);

    // ------------------------------------------------------------------ chips -> tickers
    async function resolveChips(sig: AbortSignal) {
      const next: Record<string, string[]> = {};
      for (const c of st.chips) {
        const k = chipKey(c);
        if (c.kind === "ticker") continue;
        if (resolved[k] && c.kind !== "stage") { next[k] = resolved[k]; continue; }
        try {
          if (c.kind === "holdings") {
            const d = await api("/api/ledger", { signal: sig });
            const q = new Map<string, number>();
            for (const p of d.positions ?? []) if (p.ticker) q.set(p.ticker, (q.get(p.ticker) ?? 0) + Number(p.qty ?? p.quantity ?? 0));
            next[k] = [...q].filter(([, n]) => Math.abs(n) > 1e-9).map(([tk]) => tk);
          } else if (c.kind === "list") {
            const { watchListTickers } = await import("./launchpad");
            next[k] = watchListTickers(c.value);
          } else {
            const d = await api(`/api/rms/pipeline?${qs({ stages: c.value })}`, { signal: sig });
            next[k] = (d.stages ?? []).flatMap((s: any) => (s.rows ?? []).map((r: any) => r.ticker));
          }
        } catch (e) {
          if (sig.aborted) throw e;
          next[k] = [];
        }
      }
      resolved = next;
    }

    // ------------------------------------------------------------------ requests
    function schedule(ms = 300) { clearTimeout(timer); timer = window.setTimeout(() => void run(), ms); }
    async function run(more = false) {
      persist();
      if (st.tab === "missed") return void loadMissed();
      ctl?.abort();
      const mine = (ctl = new AbortController());
      const sig = AbortSignal.any ? AbortSignal.any([mine.signal, v.signal]) : mine.signal;
      busy = true;
      error = "";
      if (!more) { docs = []; data = null; if (st.view === "trends") trend = null; }
      drawAll();
      try {
        await resolveChips(sig);
        const tk = tickers();
        if (st.chips.length && !tk.length && st.chips.some((c) => c.kind !== "ticker")) {
          data = { total: 0, docs: [], facets: {}, query: { synonyms: [], n_synonyms: 0 } };
          docs = [];
        } else if (st.view === "trends") {
          trend = await api(`/api/rms/trends?${qs(toParams(st, tk, { by: "month", span: 24 }))}`, { signal: sig });
          const d = await api(`/api/rms/search?${qs(toParams(st, tk, { limit: 1, details: 0 }))}`, { signal: sig });
          data = d;
        } else {
          const d = await api(`/api/rms/search?${qs(toParams(st, tk, { limit: PAGE, offset: more ? docs.length : 0, details: st.details ? 1 : 0 }))}`, { signal: sig });
          if (mine.signal.aborted) return;
          const have = new Set(docs.map((x) => x.id));
          docs = more ? [...docs, ...(d.docs as Doc[]).filter((x) => !have.has(x.id))] : d.docs;
          data = d;
        }
      } catch (e) {
        if (mine.signal.aborted || v.signal.aborted || (e as any)?.name === "AbortError") return;
        error = String((e as Error)?.message ?? e);
      }
      if (mine.signal.aborted || v.signal.aborted) return;
      busy = false;
      drawAll();
    }
    async function loadMissed() {
      ctl?.abort();
      const mine = (ctl = new AbortController());
      busy = true;
      error = "";
      drawAll();
      try {
        missed = await api("/api/rms/missed?days=365", { signal: mine.signal });
      } catch (e) {
        if (mine.signal.aborted) return;
        error = String((e as Error)?.message ?? e);
      }
      if (mine.signal.aborted || v.signal.aborted) return;
      busy = false;
      drawAll();
    }
    async function loadAux() {
      try { meta = await api("/api/rms/meta", { signal: v.signal }); } catch { /* menus fall back to the facets */ }
      try { templates = (await api("/api/rms/templates", { signal: v.signal })).templates ?? []; } catch { /* menus say so */ }
      await loadAlerts();
      if (!v.signal.aborted) drawMenu();
    }
    async function loadAlerts() {
      try { alerts = await api("/api/rms/alerts", { signal: v.signal }); } catch { /* no badge */ }
      if (!v.signal.aborted) drawStrip();
    }
    const update = (f: (s: RmsState) => RmsState, delay = 0) => { st = f(st); if (delay) { drawChrome(); schedule(delay); } else void run(); };
    const refilter = (f: (s: RmsState) => RmsState) => update(f);

    // ------------------------------------------------------------------ actions
    const primary = () => tickers()[0] ?? st.chips.find((c) => c.kind === "ticker")?.value ?? "";
    const newNote = (tpl?: string) => v.run(`NOTE NEW${primary() ? ` ${primary()}` : ""}${tpl ? ` ${tpl}` : ""}`);
    const openNote = (id: number) => (v.newTab ? v.newTab({ fn: "NOTE", tails: [String(id)] }, `NOTE ${id}`) : v.run(`NOTE ${id}`));
    const openFn = (fn: string, tails: string[] = []) => (v.newTab ? v.newTab({ fn, tails }) : v.run([fn, ...tails].join(" ")));
    const askAi = () => v.run(`ASK ${askPrompt(st, tickers(), en())}`);

    async function importFiles(files: File[]) {
      const ok = files.filter((f) => importable(f.name) && f.size > 0);
      if (!ok.length) return void toast(t("Nenhum arquivo importável (.docx .eml .pdf .pptx .xlsx .md .txt .csv .html)", "No importable file (.docx .eml .pdf .pptx .xlsx .md .txt .csv .html)"));
      toast(t(`Importando ${ok.length} arquivo(s)…`, `Importing ${ok.length} file(s)…`));
      // One raw-body request per file (POST /api/rms/upload, X-Filename): no base64 and no JSON size limit.
      const tk = st.chips.filter((c) => c.kind === "ticker").map((c) => c.value);
      const qs = tk.length ? `?tickers=${encodeURIComponent(tk.join(","))}` : "";
      const all = { created: [] as any[], duplicates: [] as any[], failed: [] as any[] };
      for (const f of ok) {
        try {
          const r = await post(`/api/rms/upload${qs}`, await f.arrayBuffer(), { "X-Filename": encodeURIComponent(f.name) }, { timeoutMs: 120_000 });
          all.created.push(...(r.created ?? [])); all.duplicates.push(...(r.duplicates ?? [])); all.failed.push(...(r.failed ?? []));
        } catch (e) { all.failed.push({ name: f.name, error: String((e as Error).message ?? e) }); }
      }
      reportImport(all);
    }
    function reportImport(r: any) {
      const c = r.created?.length ?? 0, d = r.duplicates?.length ?? 0, f = r.failed?.length ?? 0;
      toast(t(`${c} criado(s) · ${d} duplicado(s) · ${f} falha(s)`, `${c} created · ${d} duplicate(s) · ${f} failed`) + (f ? ` — ${r.failed[0].name}: ${r.failed[0].error}` : ""), 6000);
      void run();
      void loadAux();
    }
    function pickFiles() {
      const i = el("input", { type: "file", multiple: true, style: { display: "none" }, onchange: () => { void importFiles([...(i.files ?? [])]); i.remove(); } }) as HTMLInputElement;
      document.body.append(i);
      i.click();
    }
    async function scanInbox() {
      try { reportImport(await post("/api/rms/office", { op: "inbox_scan" }, {}, { timeoutMs: 120_000 })); } catch (e) { toast(String((e as Error).message ?? e)); }
    }
    async function pin(d: Doc) {
      try {
        await post("/api/rms", { op: "pin", id: d.id, pinned: !d.pinned });
        d.pinned = !d.pinned;
        drawBody();
      } catch (e) { toast(String((e as Error).message ?? e)); }
    }
    function saveAlert() {
      const name = input(searchName(st, tickers()));
      docDialog(v, t("Alerta de busca", "Search alert"), [field(t("Nome", "Name"), name), el("div", { class: "rms-note" }, t("Avisa quando entram notas novas que casam com esta busca.", "Tells you when new notes match this search."))], [
        { label: t("Salvar", "Save"), primary: true, run: async () => {
          await post("/api/rms", { op: "search_save", search: { name: name.value.trim() || searchName(st, tickers()), query: st.q.trim() || stateToQuery(st), alert: true } });
          toast(t("Alerta salvo", "Alert saved"));
          void loadAlerts();
        } }]);
    }
    async function synonymsDialog() {
      const area = el("textarea", { class: "rms-area", rows: 10, spellcheck: "false", placeholder: t("um grupo por linha, termos separados por vírgula", "one group per line, terms separated by commas") }) as HTMLTextAreaElement;
      let builtin: string[][] = [];
      const d = docDialog(v, t("Editor de sinônimos", "Synonyms editor"), [el("div", { class: "rms-note" }, t("Seus grupos (os embutidos de finanças PT/EN seguem valendo).", "Your groups (the built-in PT/EN finance groups still apply).")), area, el("div", { class: "rms-note", id: "rms-bi" })], [
        { label: t("Salvar", "Save"), primary: true, run: async () => {
          const groups = area.value.split("\n").map((l) => l.split(",").map((x) => x.trim()).filter(Boolean)).filter((g) => g.length > 1);
          await post("/api/rms/search", { op: "synonyms", groups });
          toast(t("Sinônimos salvos", "Synonyms saved"));
          void run();
        } }]);
      try {
        const r = await api("/api/rms/synonyms", { signal: v.signal });
        area.value = (r.user ?? []).map((g: string[]) => g.join(", ")).join("\n");
        builtin = r.builtin ?? [];
        const n = d.body.querySelector("#rms-bi");
        if (n) n.textContent = t(`${builtin.length} grupos embutidos.`, `${builtin.length} built-in groups.`);
      } catch (e) { d.error(String((e as Error).message)); }
    }
    function defaultsDialog() {
      const owner = input(meta?.defaults?.owner ?? ""), team = input(meta?.defaults?.team ?? "");
      docDialog(v, t("Padrões de dono e equipe", "Default owner and team"), [field(t("Dono", "Owner"), owner), field(t("Equipe", "Team"), team)], [
        { label: t("Salvar", "Save"), primary: true, run: async () => {
          await post("/api/rms", { op: "defaults", owner: owner.value.trim(), team: team.value.trim() });
          toast(t("Padrões salvos", "Defaults saved"));
          void loadAux();
        } }]);
    }
    function moreFilters() {
      const from = input(st.from, { type: "date" }), to = input(st.to, { type: "date" });
      const sel = (val: string, opts: [string, string][]) => {
        const s = el("select", {}, ...opts.map(([k, l]) => el("option", { value: k, selected: k === val }, l))) as HTMLSelectElement;
        return s;
      };
      const status = sel(st.status, [["", t("Publicadas e rascunhos", "Published and drafts")], ["published", t("Só publicadas", "Published only")], ["draft", t("Só rascunhos", "Drafts only")], ["archived", t("Arquivadas", "Archived")]]);
      const mk = (title: string, facet: string, f: ListFilter) => {
        const vals = [...new Set([...st.lists[f], ...Object.keys(data?.facets?.[facet] ?? {})])].slice(0, 30);
        const boxes = vals.map((x) => [x, check(`${x}${data?.facets?.[facet]?.[x] != null ? ` (${data.facets[facet][x]})` : ""}`, st.lists[f].includes(x))] as const);
        return { nodes: [el("div", { class: "rms-dsect" }, title), ...(boxes.length ? boxes.map(([, b]) => b.row) : [el("div", { class: "rms-note" }, "—")])], boxes };
      };
      const ty = mk(t("Tipo de documento", "Document type"), "type", "types");
      const so = mk(t("Fonte", "Source"), "source", "sources");
      docDialog(v, t("Mais filtros", "More filters"), [field(t("De", "From"), from), field(t("Até", "To"), to), field(t("Status", "Status"), status), ...ty.nodes, ...so.nodes], [
        { label: t("Aplicar", "Apply"), primary: true, run: () => {
          if (from.value && to.value && from.value > to.value) throw new Error(t("A data inicial é depois da final", "The first date is after the last"));
          const pick = (m: typeof ty.boxes) => m.filter(([, b]) => b.box.checked).map(([k]) => k);
          st = { ...st, from: from.value, to: to.value, status: status.value, lists: { ...st.lists, types: pick(ty.boxes), sources: pick(so.boxes) } };
          void run();
        } }]);
    }

    // ------------------------------------------------------------------ menus
    const dd = (label: string, items: () => MenuItem[], cls = "rms-mbtn") => {
      const b: HTMLElement = el("button", { type: "button", class: cls, onclick: () => openMenu(b, items(), { plain: true }) }, label, chevron("rms-car"));
      return b;
    };
    const tplItems = (group: string): MenuItem[] => {
      const rows = templates.filter((x) => x.group === group);
      return rows.length ? rows.map((x) => ({ label: en() ? x.name_en : x.name_pt, run: () => newNote(x.id) }))
        : [{ label: t("Sem modelos (worker indisponível?)", "No templates (worker unavailable?)"), disabled: true, run: () => {} }];
    };
    const analyticsItems = (): MenuItem[] => [
      { label: t("Pipeline de ideias (RMSI)", "Idea pipeline (RMSI)"), run: () => openFn("RMSI") },
      { label: primary() ? t(`Ficha de ${primary()} (RMST)`, `Tearsheet ${primary()} (RMST)`) : t("Ficha (RMST) — escolha um ativo", "Tearsheet (RMST) — pick a security"), disabled: !primary(), run: () => openFn(`RMST ${primary()}`.trim()) },
      { label: t("Oportunidades perdidas", "Missed opportunities"), run: () => { st = { ...st, tab: "missed" }; void run(); } },
      { label: t("Atividade de pesquisa (tendências)", "Research activity (trends)"), run: () => { st = { ...st, tab: "notebook", view: "trends" }; void run(); } },
      { label: t("Exportar resultados (CSV)", "Export results (CSV)"), sep: true, disabled: !docs.length, run: () => v.exportCsv?.() ?? downloadCsv(exportData()) },
    ];
    const otherItems = (): MenuItem[] => [
      { label: t("Importar arquivos…", "Import files…"), run: pickFiles },
      { label: `${t("Importar pasta de entrada", "Import inbox")}${meta?.inbox ? ` (${meta.inbox.pending ?? 0})` : ""}`, run: () => void scanInbox() },
      ...(meta?.inbox?.path ? [{ label: meta.inbox.path, disabled: true, run: () => {} }] : []),
      { label: t("Campos personalizados (UDF)", "Custom fields (UDF)"), sep: true, run: () => openFn("UDF") },
      { label: t("Editor de sinônimos…", "Synonyms editor…"), run: () => void synonymsDialog() },
      { label: t("Dono e equipe padrão…", "Default owner / team…"), run: defaultsDialog },
    ];
    const menuEl = v.menu ?? el("div", { class: "rms-menurow" });
    function drawMenu() {
      fill(menuEl,
        el("button", { type: "button", class: "rms-mbtn strong", onclick: () => newNote() }, t("Criar nota", "Create Note")),
        dd(t("Criar pesquisa (BUYSIDE EQ)", "Create Research (BUYSIDE EQ)"), () => tplItems("BUYSIDE EQ")),
        dd(t("Criar pesquisa (EQ EVAL)", "Create Research (EQ EVAL)"), () => tplItems("EQ EVAL")),
        dd(t("Análises e relatórios", "Analytics & Reporting"), analyticsItems),
        dd(t("Outros", "Other"), otherItems),
        el("span", { class: "rms-sp" }),
        el("button", { type: "button", class: "rms-mbtn", title: t("Perguntar ao ASK sobre esta busca", "Ask ASK about this search"), onclick: askAi }, "Ask AI"));
    }

    // ------------------------------------------------------------------ header (tool area)
    const tabsEl = el("div", { class: "rms-tabs" });
    const linkEl = el("div", { class: "rms-linkrow" });
    const qIn = el("input", { type: "text", class: "rms-amber-in", value: st.q, spellcheck: "false", "aria-label": t("Critérios de busca", "Search criteria"),
      placeholder: t("Ex.: cadeia de suprimentos ou IA, ticker:NVDA, \"margem bruta\"", "E.g. supply chain or ai, ticker:NVDA, \"gross margin\"") }) as HTMLInputElement;
    qIn.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter") { clearTimeout(timer); st = { ...st, q: qIn.value }; void run(); } });
    qIn.addEventListener("input", () => { st = { ...st, q: qIn.value }; schedule(300); });
    const chipsEl = el("span", { class: "rms-chips" });
    const secIn = el("input", { type: "text", class: "rms-amber-in", spellcheck: "false", autocomplete: "off", "aria-label": t("Ativos ou listas", "Securities or lists"),
      placeholder: t("Ticker, Holdings, @lista, Stage: WIP", "Ticker, Holdings, @list, Stage: WIP") }) as HTMLInputElement;
    const addTyped = () => {
      const cs = parseChips(secIn.value);
      if (!cs.length) return;
      secIn.value = "";
      update((s) => ({ ...s, chips: addChips(s.chips, cs) }));
    };
    secIn.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key === "Enter" || e.key === ",") { e.preventDefault(); addTyped(); }
      else if (e.key === "Backspace" && !secIn.value && st.chips.length) update((s) => ({ ...s, chips: s.chips.slice(0, -1) }));
    });
    secIn.addEventListener("blur", addTyped);
    const quick = (label: string, c: Chip) => el("button", { type: "button", class: "rms-quick", onclick: () => update((s) => ({ ...s, chips: addChips(s.chips, [c]) })) }, label);
    const matchBtn = el("button", { type: "button", class: "rms-match", title: t("Notas com qualquer um ou com todos os ativos", "Notes with any or all of the securities"),
      onclick: () => update((s) => ({ ...s, match: s.match === "any" ? "all" : "any" })) });
    const stripEl = el("div", { class: "rms-fstrip" });
    const docTabsEl = el("div", { class: "rms-doctabs" });
    const barEl = el("div", { class: "rms-dbar" });
    v.tool.replaceChildren(el("div", { class: "rms-head" }, ...(v.menu ? [] : [menuEl]), tabsEl, linkEl,
      el("div", { class: "rms-search-row" },
        el("div", { class: "rms-col main" }, el("div", { class: "rms-flbl" }, t("Critérios de busca", "Search Criteria")),
          el("div", { class: "rms-amber" }, qIn, el("button", { type: "button", class: "rms-x", title: t("Limpar busca", "Clear search"), "aria-label": t("Limpar busca", "Clear search"),
            onclick: () => { qIn.value = ""; qIn.focus(); update((s) => ({ ...s, q: "" })); } }, "×"))),
        el("div", { class: "rms-col sec" }, el("div", { class: "rms-flbl" }, t("Ativos/Listas", "Securities/Lists"), " ", matchBtn,
          el("span", { class: "rms-quicks" }, quick("Holdings", { kind: "holdings", value: "" }), quick("Stage: WIP", { kind: "stage", value: "WIP" }))),
          el("div", { class: "rms-amber" }, chipsEl, secIn, el("button", { type: "button", class: "rms-x", title: t("Limpar ativos", "Clear securities"), "aria-label": t("Limpar ativos", "Clear securities"),
            onclick: () => update((s) => ({ ...s, chips: [] })) }, "×")))),
      stripEl, docTabsEl, barEl));
    drawMenu();

    function drawChrome() {
      drawTabs();
      drawChips();
      drawStrip();
      drawDocTabs();
      drawBar();
    }
    function drawTabs() {
      fill(tabsEl, tabsRow(TAB_FUNCTIONS.map((x) => ({
        label: en() ? x.en : x.pt, on: (x.id === "notebook" && st.tab === "notebook") || (x.id === "missed" && st.tab === "missed"),
        run: () => { if (x.fn) openFn(x.fn, x.tails); else { st = { ...st, tab: x.id === "missed" ? "missed" : "notebook" }; void run(); } },
      }))));
      fill(linkEl, el("button", { type: "button", class: "rms-link", onclick: () => openFn(`DS ${st.q.trim()}`.trim()) }, el("b", {}, "DS"), " ", t("Busca e análise de documentos", "Document Search & Analytics")));
    }
    function drawChips() {
      fill(chipsEl, ...st.chips.map((c) => el("span", { class: `rms-chip ${c.kind}`, title: c.kind === "ticker" ? c.value : `${(resolved[chipKey(c)] ?? []).length} ${t("ativos", "securities")}` },
        chipLabel(c, "Holdings"), el("button", { type: "button", title: t("Remover", "Remove"), "aria-label": t(`Remover ${chipLabel(c)}`, `Remove ${chipLabel(c)}`),
          onclick: () => update((s) => ({ ...s, chips: s.chips.filter((x) => chipKey(x) !== chipKey(c)) })) }, "×"))));
      matchBtn.textContent = st.match === "any" ? t("Qualquer", "Match Any") : t("Todos", "Match All");
      matchBtn.hidden = st.chips.length < 2;
    }
    const join = (xs: string[]) => (xs.length > 1 ? `${xs[0]} +${xs.length - 1}` : xs[0] ?? "");
    function facetMenu(facet: string, head: string): () => MenuItem[] {
      const f = FACET_FILTER[facet];
      return () => {
        const counts: Record<string, number> = data?.facets?.[facet] ?? {};
        const keys = [...new Set([...st.lists[f], ...Object.keys(counts)])].sort((a, b) => st.lists[f].includes(b) === st.lists[f].includes(a) ? (counts[b] ?? 0) - (counts[a] ?? 0) : st.lists[f].includes(a) ? -1 : 1).slice(0, 40);
        const label = (k: string) => facet === "type" ? (meta?.types?.find((x: any) => x.doc_type === k) ? (en() ? meta.types.find((x: any) => x.doc_type === k).label_en : meta.types.find((x: any) => x.doc_type === k).label_pt) : k) : k;
        const tplName = (k: string) => { const x = templates.find((y) => y.id === k); return x ? (en() ? x.name_en : x.name_pt) : k; };
        return [
          ...keys.map((k, i) => ({ label: `${facet === "template" ? tplName(k) : label(k)}${counts[k] != null ? ` (${counts[k]})` : ""}`, checked: st.lists[f].includes(k), head: i === 0 ? head : undefined,
            run: () => refilter((s) => applyFacet(s, facet, k)) })),
          ...(keys.length ? [] : [{ label: t("Sem valores nesta busca", "No values in this search"), disabled: true, run: () => {} }]),
          ...(st.lists[f].length ? [{ label: t("Limpar", "Clear"), sep: true, run: () => refilter((s) => ({ ...s, lists: { ...s.lists, [f]: [] } })) }] : []),
        ];
      };
    }
    function drop(label: string, value: string, items: () => MenuItem[]) {
      const b: HTMLElement = el("button", { type: "button", class: `rms-fbtn${value ? " on" : ""}`, title: value ? `${label}: ${value}` : label, onclick: () => openMenu(b, items(), { plain: true }) },
        el("span", { class: "rms-fbl" }, value ? `${label}: ${value}` : label), chevron("rms-car"));
      return b;
    }
    function drawStrip() {
      const syn: any[] = data?.query?.synonyms ?? [];
      const nsyn = data?.query?.n_synonyms ?? syn.reduce((a, x) => a + (x.adds?.length ?? 0), 0);
      const L = st.lists;
      const more: HTMLElement = el("button", { type: "button", class: `rms-fbtn${hasMore(st) ? " on" : ""}`, onclick: moreFilters }, t("Mais filtros", "More Filters"), el("span", { "aria-hidden": "true" }, " »"));
      const nNew = alerts.total_new ?? 0;
      const clear = hasAnything(st);
      fill(stripEl,
        drop(st.synonyms ? t(`${nsyn} Sinônimos`, `${nsyn} Synonyms`) : t("Sinônimos desligados", "Synonyms off"), "", () => [
          { label: t("Usar sinônimos", "Use synonyms"), checked: st.synonyms, run: () => refilter((s) => ({ ...s, synonyms: !s.synonyms })) },
          ...syn.map((x, i) => ({ label: `${x.term} → ${(x.adds ?? []).join(", ")}`, sep: i === 0, disabled: true, run: () => {} })),
          { label: t("Editar sinônimos…", "Edit synonyms…"), sep: true, run: () => void synonymsDialog() }]),
        drop(t("Equipes", "Publishing Teams"), join(L.teams), facetMenu("team", t("Equipe de publicação", "Publishing team"))),
        drop(t("Donos", "RMS Owners"), join(L.owners), facetMenu("owner", t("Dono", "Owner"))),
        drop("Tags", join(L.tags), facetMenu("tag", "Tags")),
        drop(t("Comunidades", "Communities"), join(L.communities), facetMenu("community", t("Comunidade", "Community"))),
        drop(t("Páginas", "Pages"), join(L.templates.map((k) => { const x = templates.find((y) => y.id === k); return x ? (en() ? x.name_en : x.name_pt) : k; })), facetMenu("template", t("Modelo da página", "Page template"))),
        drop(t("Setores", "Industries"), join(L.industries), facetMenu("industry", t("Setor / indústria", "Industry"))),
        drop(t("Anotações", "Annotations"), st.annotations ? ({ any: t("qualquer", "any"), comments: t("comentários", "comments"), attachments: t("anexos", "attachments"), none: t("nenhuma", "none") })[st.annotations] : "", () =>
          ([["", t("Todas as notas", "All notes")], ["any", t("Com qualquer anotação", "Any annotation")], ["comments", t("Com comentários", "With comments")], ["attachments", t("Com anexos", "With attachments")], ["none", t("Sem anotações", "None")]] as [RmsState["annotations"], string][])
            .map(([k, l]) => ({ label: l, checked: st.annotations === k, run: () => refilter((s) => ({ ...s, annotations: k })) }))),
        drop(t("Tópicos", "Topics"), join(L.topics), facetMenu("topic", t("Tópico", "Topic"))),
        more,
        el("span", { class: "rms-sp" }),
        el("button", { type: "button", class: "rms-faction", disabled: !hasAnything(st), title: t("Salvar esta busca como alerta", "Save this search as an alert"), onclick: saveAlert }, t("Alerta", "Alert")),
        nNew ? el("button", { type: "button", class: "rms-new", title: t("Notas novas nas buscas com alerta", "New notes in alert searches"), onclick: (e: Event) => alertsMenu(e.currentTarget as HTMLElement) }, newBadge(nNew, en())) : null,
        el("button", { type: "button", class: `rms-faction clr${clear ? " active" : ""}`, title: t("Limpar tudo", "Clear all"), onclick: () => { qIn.value = ""; update((s) => ({ ...emptyState(), tab: s.tab, view: s.view, details: s.details })); } }, "⊗ ", t("Limpar", "Clear")));
    }
    function alertsMenu(anchor: HTMLElement) {
      const items: MenuItem[] = [];
      for (const a of alerts.alerts ?? []) {
        items.push({ label: `${a.name} (${a.new?.length ?? 0})`, head: undefined, disabled: true, sep: items.length > 0, run: () => {} });
        for (const d of (a.new ?? []).slice(0, 8)) items.push({ label: `  ${d.title}`, run: () => openNote(d.id) });
      }
      items.push({ label: t("Marcar como vistos", "Mark seen"), sep: true, run: async () => { try { await post("/api/rms", { op: "alerts_seen" }); await loadAlerts(); } catch (e) { toast(String((e as Error).message)); } } });
      openMenu(anchor, items, { plain: true });
    }
    function drawDocTabs() {
      const mk = (view: RmsState["view"], label: string) => el("button", { type: "button", class: `rms-dt${st.view === view && st.tab === "notebook" ? " on" : ""}`, onclick: () => { st = { ...st, tab: "notebook", view }; void run(); } }, label);
      fill(docTabsEl, mk("documents", t("Documentos", "Documents")), mk("trends", t("Tendências", "Trends")));
      docTabsEl.hidden = st.tab !== "notebook";
    }
    function drawBar() {
      barEl.hidden = st.tab !== "notebook";
      if (st.tab !== "notebook") return;
      const cb = el("input", { type: "checkbox", checked: st.details, onchange: (e: Event) => { st = { ...st, details: (e.target as HTMLInputElement).checked }; void run(); } });
      const colMenu = (b: HTMLElement) => openMenu(b, [["date", t("Data", "Date")], ["owner", t("Dono", "Owner")], ["team", t("Equipe", "Team")]].map(([k, l]) => ({ label: l, checked: st.cols.includes(k),
        run: () => { st = { ...st, cols: toggle(st.cols, k) }; persist(); drawBody(); } })), { plain: true });
      const cols: HTMLElement = el("button", { type: "button", class: "rms-sbtn", onclick: () => colMenu(cols) }, t("Colunas", "Columns"), chevron("rms-car"));
      const total = data?.total ?? 0;
      fill(barEl,
        el("button", { type: "button", class: "rms-sbtn primary", onclick: () => newNote() }, t("Criar nota", "Create Note")),
        dd(t("Modelos", "Templates"), () => [...tplItems("NOTE"), ...tplItems("BUYSIDE EQ").map((x, i) => ({ ...x, sep: i === 0 })), ...tplItems("EQ EVAL").map((x, i) => ({ ...x, sep: i === 0 }))], "rms-sbtn"),
        el("label", { class: "rms-ck" }, cb, " ", t("Mostrar detalhes", "Show Details")),
        cols,
        el("span", { class: "rms-sp" }),
        el("span", { class: "rms-meta" }, busy ? t("buscando…", "searching…") : data ? `${docs.length} ${t("de", "of")} ${total} ${t("notas", "notes")}${data?.query?.engine ? ` · ${data.query.engine}` : ""}` : ""));
    }

    // ------------------------------------------------------------------ body
    const bodyEl = el("div", { class: "rms-body" });
    const sug = el("div", { class: "rms-sugbar" });
    v.body.replaceChildren(el("div", { class: "rms-wrap" }, bodyEl, sug));
    const dropHint = el("div", { class: "rms-drop", hidden: true }, t("Solte os arquivos para importar no RMS", "Drop files to import into RMS"));
    v.body.append(dropHint);
    for (const host of [v.body, v.tool]) {
      host.addEventListener("dragover", (e) => { if (e.dataTransfer?.types.includes("Files")) { e.preventDefault(); dropHint.hidden = false; } });
      host.addEventListener("dragleave", (e) => { if (e.target === host || e.target === dropHint) dropHint.hidden = true; });
      host.addEventListener("drop", (e) => {
        dropHint.hidden = true;
        const fs = [...(e.dataTransfer?.files ?? [])];
        if (!fs.length) return;
        e.preventDefault();
        void importFiles(fs);
      });
    }

    const exportData = () => ({
      name: "rms_notes", header: ["id", "title", "doc_type", "tickers", "matches", "doc_date", "owner", "team", "status"],
      rows: sortedDocs().map((d) => [d.id, d.title, d.doc_type, (d.tickers ?? []).join(" "), d.matches ?? "", d.doc_date ?? "", d.owner ?? "", d.team ?? "", d.status ?? ""]),
    });
    const sortedDocs = () => (st.sort === "relevance" || st.sort === "date" || st.sort === "matches") && st.dir === -1 ? sortDocs(docs, "relevance", -1) : sortDocs(docs, st.sort, st.dir);
    const typeLabel = (k: string) => { const x = meta?.types?.find((y: any) => y.doc_type === k); return x ? (en() ? x.label_en : x.label_pt) : k; };

    function header(label: string, k: SortKey, cls = "") {
      const on = st.sort === k;
      return el("th", { class: `${cls}${on ? " sorted" : ""}`, role: "columnheader", "aria-sort": on ? (st.dir === 1 ? "ascending" : "descending") : "none", tabindex: "0",
        onclick: () => { const n = nextSort(st, k); st = { ...st, ...n }; persist(); if (k === "date" || k === "matches" || k === "relevance") void run(); else drawBody(); },
        onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") (e.currentTarget as HTMLElement).click(); } }, label, on ? el("span", { class: "rms-arr" }, st.dir === 1 ? " ▲" : " ▼") : null);
    }
    const marked = (text: string, hl: [number, number][]) => highlight(text, hl).map((s) => (s.on ? el("mark", {}, s.t) : s.t));

    function docsTable(): HTMLElement {
      const rows = sortedDocs();
      const top = new Set(rows.slice(0, 3).filter((d) => !d.pinned && (d.score ?? 0) > 0 && st.q.trim()).map((d) => d.id));
      const tb = el("tbody", {});
      for (const d of rows) {
        const tk = d.tickers ?? [];
        const cls = `rms-row${top.has(d.id) ? " top" : ""}${d.status === "draft" ? " draft" : ""}${d.status === "archived" ? " archived" : ""}`;
        tb.append(el("tr", { class: cls, tabindex: "0", onclick: () => openNote(d.id), onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") openNote(d.id); } },
          el("td", { class: "bm" }, el("button", { type: "button", class: `rms-pin${d.pinned ? " on" : ""}`, title: d.pinned ? t("Desafixar", "Unpin") : t("Fixar", "Pin"), "aria-pressed": String(!!d.pinned),
            onclick: (e: Event) => { e.stopPropagation(); void pin(d); } }, d.pinned ? "★" : "☆")),
          el("td", { class: "ttl" }, el("span", { class: "rms-title", title: d.title }, d.title || t("(sem título)", "(untitled)")), d.status === "draft" ? el("span", { class: "rms-tag" }, t("rascunho", "draft")) : null,
            d.status === "archived" ? el("span", { class: "rms-tag" }, t("arquivada", "archived")) : null,
            st.details ? el("div", { class: "rms-ex" }, ...(d.excerpts?.length ? d.excerpts.slice(0, 3).map((x) => el("div", { class: "rms-exrow" }, ...marked(x.text, x.hl)))
              : d.excerpt ? [el("div", { class: "rms-exrow" }, d.excerpt)] : [])) : null),
          el("td", { class: "sec", "data-sec": tk[0] || undefined }, tk.length ? el("span", { class: "rms-tk" }, tk[0].replace(/\.US$/, " US"), tk.length > 1 ? el("span", { class: "rms-more", title: tk.join(", ") }, ` +${tk.length - 1}`) : null) : "—"),
          el("td", { class: "num" }, d.matches ? el("span", { class: "rms-matches" }, String(d.matches), el("span", { class: "rms-doc", "aria-hidden": "true" }, "▤")) : ""),
          el("td", { class: "typ" }, typeLabel(d.doc_type)),
          st.cols.includes("date") ? el("td", { class: "dt" }, d.doc_date ? fmtDate(d.doc_date) : "—") : null,
          st.cols.includes("owner") ? el("td", {}, d.owner ?? "—") : null,
          st.cols.includes("team") ? el("td", {}, d.team ?? "—") : null));
      }
      return el("table", { class: "rms-grid", role: "grid" },
        el("thead", {}, el("tr", {}, el("th", { class: "bm", title: t("Fixadas", "Pinned") }, "★"), header(t("Título", "Title"), "title"), header(t("Ativo", "Security"), "security"),
          header(t("Ocorrências", "Matches"), "matches", "num"), header(t("Tipo de documento", "Document Type"), "type"),
          st.cols.includes("date") ? header(t("Data", "Date"), "date") : null, st.cols.includes("owner") ? header(t("Dono", "Owner"), "owner") : null, st.cols.includes("team") ? header(t("Equipe", "Team"), "team") : null)),
        tb);
    }

    function emptyBlock(): HTMLElement {
      return el("div", { class: "rms-empty" },
        el("div", {}, hasAnything(st) ? t("Nenhuma nota para esta busca e estes filtros.", "No notes for this search and these filters.")
          : t("O caderno está vazio. Crie uma nota ou importe seus arquivos de pesquisa (.docx, .eml, .pdf, .pptx…), ou arraste-os para cá.", "The notebook is empty. Create a note or import your research files (.docx, .eml, .pdf, .pptx…), or drag them here.")),
        el("div", { class: "rms-empty-act" }, el("button", { type: "button", class: "btn sm primary", onclick: () => newNote() }, t("Criar nota", "Create Note")),
          el("button", { type: "button", class: "btn sm", onclick: pickFiles }, t("Importar arquivos", "Import files")),
          hasAnything(st) ? el("button", { type: "button", class: "btn sm", onclick: () => { qIn.value = ""; update(() => emptyState()); } }, t("Limpar filtros", "Clear filters")) : null));
    }

    function trendsBlock(): HTMLElement {
      const b: { period: string; n: number }[] = trend?.buckets ?? [];
      const W = 560, H = 120, L = 6, T0 = 14, B0 = 18, h = H - T0 - B0, step = b.length ? (W - 2 * L) / b.length : 0;
      const svg = document.createElementNS(SVG_NS, "svg");
      svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
      svg.setAttribute("class", "rms-tsvg");
      const add = (tag: string, a: Record<string, string | number>, text?: string, parent: Element = svg) => {
        const n = document.createElementNS(SVG_NS, tag);
        for (const [k, val] of Object.entries(a)) n.setAttribute(k, String(val));
        if (text !== undefined) n.textContent = text;
        parent.append(n);
        return n;
      };
      for (let i = 0; i <= 3; i++) add("line", { x1: L, x2: W - L, y1: T0 + (h * i) / 3, y2: T0 + (h * i) / 3, class: "rms-tgrid" });
      const hs = trendHeights(b, h);
      b.forEach((x, i) => {
        const g = add("g", { class: "rms-tcol", role: "button", tabindex: 0 });
        add("title", {}, `${x.period}: ${x.n}`, g);
        add("rect", { x: L + i * step, y: T0, width: step, height: h, class: "rms-thit" }, undefined, g);
        if (hs[i]) add("rect", { x: L + i * step + 1, y: T0 + h - hs[i], width: Math.max(2, step - 2), height: hs[i], class: "rms-tbar" }, undefined, g);
        const go = () => { const r = bucketRange(x.period); if (r) { st = { ...st, view: "documents", from: r.from, to: r.to }; void run(); } };
        g.addEventListener("click", go);
        g.addEventListener("keydown", (e) => { if ((e as KeyboardEvent).key === "Enter") go(); });
      });
      for (const k of trendTicks(b)) add("text", { x: L + k.i * step, y: H - 5, class: "rms-tax" }, k.label);
      const col = (title: string, rows: { label: string; n: number; facet: string; value: string }[]) => el("div", { class: "rms-tcolbox" }, el("div", { class: "rms-flbl" }, title),
        ...(rows.length ? rows.slice(0, 8).map((r) => el("button", { type: "button", class: "rms-flink", onclick: () => { st = { ...applyFacet(st, r.facet, r.value), view: "documents" }; void run(); } },
          el("span", { class: "rms-flname" }, r.label), el("span", { class: "rms-flcnt" }, String(r.n)))) : [el("span", { class: "rms-note" }, "—")]));
      return el("div", { class: "rms-trends" },
        el("div", { class: "rms-ttl" }, t("Notas por mês (24 meses)", "Notes per month (24 months)")), svg,
        el("div", { class: "rms-tcols" },
          col(t("Ativos", "Tickers"), (trend?.by_ticker ?? []).map((x: any) => ({ label: x.ticker, n: x.n, facet: "ticker", value: x.ticker }))),
          col("Tags", (trend?.by_tag ?? []).map((x: any) => ({ label: x.tag ?? x.key ?? "", n: x.n, facet: "tag", value: x.tag ?? x.key ?? "" }))),
          col(t("Tipos", "Types"), (trend?.by_type ?? []).map((x: any) => ({ label: typeLabel(x.doc_type ?? x.type ?? x.key ?? ""), n: x.n, facet: "type", value: x.doc_type ?? x.type ?? x.key ?? "" }))),
          col(t("Donos", "Owners"), (trend?.by_owner ?? []).map((x: any) => ({ label: x.owner ?? x.key ?? "", n: x.n, facet: "owner", value: x.owner ?? x.key ?? "" })))));
    }

    function missedBlock(): HTMLElement {
      const rows: any[] = missed?.rows ?? [];
      if (!rows.length) return el("div", { class: "rms-empty" }, el("div", {}, missed?.note ? String(missed.note) : t("Nenhuma oportunidade perdida: ideias com estágio PASSED ou sem ação aparecem aqui.", "No missed opportunities: ideas passed or never acted on show up here.")));
      const px = (x: any) => (x == null ? "—" : num(x, 2));
      const sg = (x: any) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, 1)}`);
      return el("table", { class: "rms-grid", role: "grid" },
        el("thead", {}, el("tr", {}, ...[t("Ativo", "Ticker"), t("Estágio", "Stage"), t("Desde", "Since"), t("Dias", "Days"), t("Px na data", "Px at"), t("Último", "Last"), t("Variação", "Move"), t("Máx.", "Max move"),
          t("PT base na data", "Base PT at"), t("Atingiu alvo", "Hit target"), t("Motivo", "Reason")].map((x, i) => el("th", { class: i >= 3 && i <= 8 ? "num" : "" }, x)))),
        el("tbody", {}, ...rows.map((r) => el("tr", { class: "rms-row", tabindex: "0", onclick: () => openFn(`RMST ${r.ticker}`), onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") openFn(`RMST ${r.ticker}`); } },
          el("td", { class: "sec", "data-sec": r.ticker }, el("span", { class: "rms-tk" }, String(r.ticker).replace(/\.US$/, " US")), r.name ? el("span", { class: "rms-note" }, ` ${r.name}`) : null),
          el("td", {}, el("span", { class: `rms-stage s-${String(r.stage ?? "").toLowerCase()}` }, r.stage ?? "—")),
          el("td", { class: "dt" }, r.since ? fmtDate(r.since) : "—"), el("td", { class: "num" }, r.days ?? "—"), el("td", { class: "num" }, px(r.px_at)), el("td", { class: "num" }, px(r.last)),
          el("td", { class: `num ${moveClass(r.move)}` }, sg(r.move)), el("td", { class: `num ${moveClass(r.max_move)}` }, sg(r.max_move)), el("td", { class: "num" }, px(r.base_pt_at)),
          el("td", { class: r.hit_target ? "up" : "" }, r.hit_target == null ? "—" : r.hit_target ? t("sim", "yes") : t("não", "no")), el("td", { class: "ttl" }, r.reason ?? "—")))));
    }

    function drawBody() {
      if (st.tab === "missed") {
        v.setExport(() => ({ name: "rms_missed", header: ["ticker", "stage", "since", "days", "px_at", "last", "move", "max_move", "base_pt_at", "hit_target", "reason"],
          rows: (missed?.rows ?? []).map((r: any) => [r.ticker, r.stage, r.since, r.days, r.px_at, r.last, r.move, r.max_move, r.base_pt_at, r.hit_target, r.reason]) }));
        return fill(bodyEl, error ? errBlock() : busy && !missed ? skeleton() : missedBlock());
      }
      v.setExport(exportData);
      if (error) return fill(bodyEl, errBlock());
      if (busy && !docs.length && !trend) return fill(bodyEl, skeleton());
      if (st.view === "trends") return fill(bodyEl, trend ? trendsBlock() : skeleton());
      if (!docs.length && !busy) return fill(bodyEl, emptyBlock());
      const left = (data?.total ?? 0) - docs.length;
      fill(bodyEl, docsTable(), left > 0 ? el("button", { type: "button", class: "rms-loadmore btn sm", disabled: busy, onclick: () => void run(true) },
        busy ? t("Carregando…", "Loading…") : t(`Carregar mais (${left})`, `Load more (${left})`)) : null);
    }
    const skeleton = () => el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "80%" } }), el("div", { style: { width: "60%" } }));
    const errBlock = () => el("div", { class: "err", role: "alert" }, el("strong", {}, t("Falha na busca", "Search failed")), el("div", {}, error), el("button", { type: "button", class: "btn sm primary", onclick: () => void run() }, t("Tentar de novo", "Retry")));

    function drawSug() {
      const tk = primary();
      fill(sug, el("span", { class: "rms-suglbl" }, t("Funções sugeridas:", "Suggested Functions:")),
        ...([["NOTE", t("Nova nota", "New note"), () => newNote()], ["RMSI", t("Pipeline de ideias", "Idea pipeline"), () => openFn("RMSI")], ...(tk ? [["RMST", t(`Ficha ${tk}`, `Tearsheet ${tk}`), () => openFn(`RMST ${tk}`)]] : []),
          ["UDF", t("Campos", "Fields"), () => openFn("UDF")], ["ASK", t("Perguntar ao ASK", "Ask ASK"), askAi]] as [string, string, () => void][]).map(([code, tip, go]) =>
          el("button", { type: "button", class: "rms-sugbtn", title: tip, onclick: go }, el("b", {}, code), ` ${tip}`)));
    }

    function drawAll() {
      drawChrome();
      drawBody();
      drawSug();
      v.subtitle([st.q.trim(), tickers().slice(0, 2).join(" ")].filter(Boolean).join(" · "));
      v.status(error ? { source: "RMS", badge: "error", badgeText: t("erro", "error") } : busy ? { source: "RMS", base: t("buscando…", "searching…") }
        : { source: "RMS", base: st.tab === "missed" ? `${missed?.rows?.length ?? 0} ${t("oportunidades", "opportunities")}` : `${data?.total ?? 0} ${t("notas", "notes")}`, badge: "fresh", badgeText: t("local", "local") });
    }

    drawAll();
    void loadAux();
    void run();
  },
});
