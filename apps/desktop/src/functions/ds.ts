// DS — Document Search (references #59/#60): crimson bar (Options ▾ | Export ▾ | Settings), two amber fields (Search and
// Securities/Lists), the filter strip (Filings ▾ Industries ▾ Annotations ▾ Pages ▾ Providers ▾ Topics ▾ More Filters »
// | Alert | Clear; with transcripts on: Remark Type ▾ and Transcript Type ▾), the Mentions drawer (three columns of
// counts and the 24-month trend) and the ranked documents with excerpts of their own text.
// Everything comes from the worker's /api/docsearch (docsearch.py): SEC EDGAR full text, CVM filings, central banks, the
// news index, research, the documents opened here and the AI reports; a source that fails says so in its own chip.
import { api, qs } from "../api";
import { post } from "../api";
import { register } from "../command";
import { bilingual, date as fmtDate, dateTime, t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { needsKeyCard, sourcesCommand } from "../needskey";
import { chevron, numberKeys } from "../screen";
import { load, save, settings } from "../state";
import type { View } from "../types";
import { downloadCsv, el, fill, toast } from "../ui";
import { canView } from "./docview";
import { check, docDialog, field, input, select } from "./docdialog";
import { allAnnotations, annotatedDocs, docKey, openInDocv } from "./docstore";
import {
  alertWords, applyCheck, countLabel, emptyState, hasFilters, headingOf, markRead, requestOf, segments, splitTails, trendBars, trendTicks, unmark,
  windowOf, type DsItem, type DsState, type SavedSearch, type TrendMonth,
} from "./ds-core";
import "./ds.css";

const SVG_NS = "http://www.w3.org/2000/svg";
const SAVED = "pbb.ds.saved", RECENT = "pbb.ds.recent", SETTINGS = "pbb.ds.settings";
const WATCH_MS = 15 * 60_000;

interface DsSettings { on: Record<string, boolean>; range: DsState["range"]; excerpts: number; details: boolean; rows: number }
const DEFAULTS: DsSettings = { on: {}, range: "24m", excerpts: 3, details: true, rows: 40 };
const PROVIDERS: [string, string, string][] = [
  ["sec", "SEC EDGAR (texto integral, desde 2001)", "SEC EDGAR (full text, since 2001)"], ["cvm", "CVM IPE (títulos dos arquivamentos)", "CVM IPE (filing titles)"],
  ["cb", "Bancos centrais", "Central banks"], ["news", "Notícias (60 dias)", "News (60 days)"], ["res", "Feed de research", "Research feed"],
  ["doc", "Documentos abertos aqui", "Documents opened here"], ["rep", "Relatórios IA (RPT)", "AI reports (RPT)"],
];
/** EDGAR location codes worth naming (the others show the code). */
const PLACES: Record<string, [string, string]> = {
  D5: ["Brasil", "Brazil"], X0: ["Reino Unido", "United Kingdom"], F4: ["China", "China"], K3: ["Hong Kong", "Hong Kong"], M0: ["Japão", "Japan"],
  A6: ["Ontário (Canadá)", "Ontario (Canada)"], A1: ["Colúmbia Britânica", "British Columbia"], A0: ["Alberta (Canadá)", "Alberta (Canada)"], L3: ["Israel", "Israel"], L2: ["Irlanda", "Ireland"],
  V8: ["Suíça", "Switzerland"], I0: ["França", "France"], "2M": ["Alemanha", "Germany"], P7: ["Países Baixos", "Netherlands"], U0: ["Singapura", "Singapore"],
  C3: ["Austrália", "Australia"], K7: ["Índia", "India"], N4: ["Luxemburgo", "Luxembourg"], D0: ["Bermudas", "Bermuda"], E9: ["Ilhas Cayman", "Cayman Islands"],
  O5: ["México", "Mexico"], C1: ["Argentina", "Argentina"], F3: ["Chile", "Chile"], F8: ["Colômbia", "Colombia"], CA: ["Califórnia", "California"], NY: ["Nova York", "New York"],
  TX: ["Texas", "Texas"], MA: ["Massachusetts", "Massachusetts"], IL: ["Illinois", "Illinois"], FL: ["Flórida", "Florida"], NJ: ["Nova Jersey", "New Jersey"], WA: ["Washington", "Washington"],
};
const REMARKS: [DsState["remark"], string, string][] = [["prepared", "Comentários preparados", "Prepared Remarks"], ["answer", "Respostas da administração", "Mgmt Answers"],
  ["question", "Perguntas de analistas", "Analyst Questions"]];
const CALLS: Record<string, [string, string]> = { earnings: ["Teleconferência de resultados", "Earnings Call"], conference: ["Conferência / apresentação", "Conf Presentation Call"],
  investorday: ["Investor Day", "Investor Day"], cmd: ["Capital Markets Day", "Capital Markets Day"], ma: ["Fusões e aquisições", "M&A Call"] };

interface Excerpts {
  total: number; hits: number; items: { id: string; idx: number; text: string; page?: number; speaker?: string; section?: string }[];
  kind: string; pages: number | null; chars: number; note: string | null; transcript: { type: string; speakers: string[] } | null;
  sections: Record<string, number> | null; topics: { id: string; n: number }[];
}
interface Status { id: string; label: string; total: number; loaded: number; capped?: boolean; approx?: boolean; error?: string; pending?: boolean; skipped?: string; note?: string; ingested?: string; stale?: boolean; more?: boolean }

const en = () => settings.lang === "en";
const pick = (p: [string, string]) => p[en() ? 1 : 0];
const readable = (i: { url: string | null }) => !!i.url && (canView(i.url) || /^(?:copom|report):/.test(i.url));

register({
  name: "DS",
  aliases: ["DOCSEARCH"],
  title: ["Busca de Documentos", "Document Search"],
  usage: "DS [security] [query]",
  examples: ["DS \"generative AI\"", "NVDA US DS data center", "PETR4 DS dividendos"],
  help: [
    "Busca de Documentos (DS): uma busca só em vários acervos reais. SEC EDGAR por texto integral (arquivamentos desde 2001), arquivamentos da CVM (título, categoria, empresa), documentos de bancos centrais, notícias do feed (60 dias), feed de research, documentos abertos neste terminal e relatórios IA. Aspas fazem frase exata, OR e -palavra funcionam no EDGAR. Campos: Busca e Ativos/Listas (tickers e listas do W; filtram por empresa). Filtros: Arquivamentos, Setores, Anotações, Páginas, Provedores, Tópicos, Mais filtros (período, idioma, país, empresa); com Transcrições: tipo de fala e de teleconferência. O painel Menções conta os resultados por tópico, tipo e provedor (clique filtra) e o gráfico mostra documentos por mês nos últimos 24 meses. Os trechos vêm do texto do próprio documento, lido e guardado em cache. Alerta cria uma regra no SALT e guarda a busca com contador de novidades. Clique abre o documento no DOCV. Precisa do contato da SEC em SOURCES para o EDGAR.",
    "Document Search (DS): one search over several real collections. SEC EDGAR full text (filings since 2001), CVM filings (title, category, company), central-bank documents, feed news (60 days), the research feed, documents opened in this terminal and AI reports. Quotes make an exact phrase; OR and -word work on EDGAR. Fields: Search and Securities/Lists (tickers and W lists; they filter by company). Filters: Filings, Industries, Annotations, Pages, Providers, Topics, More Filters (date range, language, country, company); with transcripts on: remark type and transcript type. Mentions counts the results by topic, filing and provider (a click filters) and the chart shows documents per month over the last 24 months. Excerpts come from the text of the document itself, read once and cached. Alert creates a SALT rule and keeps the search with a new-hit counter. A click opens the document in DOCV. EDGAR needs the SEC contact set in SOURCES.",
  ],
  async render(v: View) {
    const prefs: DsSettings = { ...DEFAULTS, ...load<Partial<DsSettings>>(SETTINGS, {}) };
    const st = emptyState();
    st.range = prefs.range;
    const typed = splitTails(v.ctx.tails);
    st.secs = [...new Set([...(v.ctx.security ? [v.ctx.security] : []), ...typed.secs])];
    st.q = typed.words.join(" ");
    let mentionsOpen = true;
    let showDetails = prefs.details;
    let items: DsItem[] = [];
    let data: any = null;          // the first page's answer (facets, status, securities)
    let page = 0;
    let shown = prefs.rows;
    let loadingNow = false;
    let error = "";
    let topicCounts: { key: string; n: number; capped?: boolean }[] | null = null;
    let trend: any = null;
    let trendErr = "";
    let trendBusy = false;
    const ex = new Map<string, Excerpts | { error: string } | "wait">();
    const expanded = new Map<string, number>();
    let saved = load<SavedSearch[]>(SAVED, []);
    let fresh = new Set<string>(); // ids new in the saved search being shown
    let ctl: AbortController | null = null;

    const today = () => new Date().toISOString().slice(0, 10);
    const isCalls = () => st.doctype === "call";
    const typeName = (id: string) => { const p = data?.types?.[id] as [string, string] | undefined; return p ? pick(p) : id; };
    const topicName = (id: string) => { const p = data?.topics?.[id] as [string, string] | undefined; return p ? pick(p) : id; };
    const onList = () => PROVIDERS.map((p) => p[0]).filter((p) => prefs.on[p] !== false);
    /** Anything asked? Without a search DS lists the latest filings (EDGAR and CVM only: quick). */
    const landing = () => !st.q.trim() && !st.secs.length && !hasFilters({ ...st, range: "24m" });

    // ---------------------------------------------------------------- requests
    const extra = () => ({ on: (landing() ? onList().filter((p) => p === "sec" || p === "cvm" || p === "res") : onList()).join(","), personal: prefs.on.doc === false ? 0 : 1,
                           reports: prefs.on.rep === false ? 0 : 1 });

    async function search() {
      ctl?.abort();
      const mine = (ctl = new AbortController());
      page = 0;
      shown = prefs.rows;
      items = [];
      data = null;
      error = "";
      topicCounts = null;
      trend = null;
      trendErr = "";
      fresh = new Set();
      ex.clear();
      expanded.clear();
      loadingNow = true;
      draw();
      try {
        const d = await api(`/api/docsearch?${qs(requestOf(st, today(), extra()))}`, { signal: mine.signal, timeoutMs: 40_000 });
        if (mine.signal.aborted || v.signal.aborted) return;
        data = d;
        items = d.items;
        remember();
      } catch (e) {
        if (mine.signal.aborted || v.signal.aborted || (e as any)?.name === "AbortError") return;
        error = String((e as Error)?.message ?? e);
      }
      loadingNow = false;
      draw();
      if (data) {
        // at landing the trend is the local index's month counts (CVM + news; no EDGAR call without a query), as on the terminal
        void loadTrend(mine);
        if (!landing() && st.q.trim()) void loadTopics(mine);
      }
    }

    async function loadMore() {
      if (shown < filtered().length) {
        shown += prefs.rows;
        return drawList();
      }
      if (!data?.more || loadingNow) return;
      loadingNow = true;
      drawList();
      const mine = ctl!;
      try {
        const d = await api(`/api/docsearch?${qs(requestOf(st, today(), { ...extra(), page: page + 1 }))}`, { signal: mine.signal, timeoutMs: 40_000 });
        if (mine.signal.aborted) return;
        page++;
        const have = new Set(items.map((i) => i.id));
        items = [...items, ...(d.items as DsItem[]).filter((i) => !have.has(i.id))];
        data.more = d.more;
        for (const s of d.status as Status[]) {
          const o = (data.status as Status[]).find((x) => x.id === s.id);
          if (o) o.loaded += s.loaded;
        }
        shown += prefs.rows;
      } catch (e) {
        if (!mine.signal.aborted) toast(String((e as Error)?.message ?? e));
      }
      loadingNow = false;
      draw();
    }

    async function loadTrend(mine: AbortController) {
      trendBusy = true;
      drawMentions();
      try {
        trend = await api(`/api/docsearch/trends?${qs(requestOf(st, today(), { on: onList().join(",") }))}`, { signal: mine.signal, timeoutMs: 40_000 });
        trendErr = Object.values(trend.errors ?? {}).map((x) => bilingual(String(x))).join(" · ");
      } catch (e) {
        if (mine.signal.aborted) return;
        trendErr = String((e as Error)?.message ?? e);
      }
      trendBusy = false;
      if (!mine.signal.aborted && !v.signal.aborted) drawMentions();
    }
    async function loadTopics(mine: AbortController) {
      try {
        const d = await api(`/api/docsearch/topics?${qs(requestOf(st, today(), { on: onList().join(",") }))}`, { signal: mine.signal, timeoutMs: 40_000 });
        if (mine.signal.aborted) return;
        topicCounts = d.topics;
        drawMentions();
      } catch { /* the dictionary counts of the loaded texts stay */ }
    }

    // Excerpts: only of the rows on screen, three at a time, dropped when the search changes.
    const queue: DsItem[] = [];
    let busy = 0;
    const want = (i: DsItem) => {
      const k = exKey(i);
      if (!readable(i) || ex.has(k)) return;
      ex.set(k, "wait");
      queue.push(i);
      pump();
    };
    const exKey = (i: DsItem) => `${i.url}|${expanded.get(i.id) ?? 0}|${st.remark}`;
    function pump() {
      while (busy < 3 && queue.length) {
        const i = queue.shift()!, k = exKey(i), mine = ctl;
        busy++;
        api(`/api/docsearch/excerpts?${qs({ url: i.url!, q: st.q.trim(), n: expanded.get(i.id) ?? prefs.excerpts, section: st.remark || undefined })}`, { signal: mine?.signal, timeoutMs: 60_000 })
          .then((d) => { ex.set(k, d as Excerpts); }, (e) => { if (mine?.signal.aborted) ex.delete(k); else ex.set(k, { error: String((e as Error)?.message ?? e) }); })
          .finally(() => {
            busy--;
            if (v.signal.aborted) return;
            if (mine === ctl) { paintDoc(i); lateFacets(); }
            pump();
          });
      }
    }
    const seen = new IntersectionObserver((rows) => {
      for (const r of rows) if (r.isIntersecting) { const i = nodes.get((r.target as HTMLElement).dataset.id!); if (i) want(i.item); seen.unobserve(r.target); }
    }, { rootMargin: "200px" });
    let lateTimer = 0;
    /** Facets that only the texts know (topics of EDGAR documents, remark and call types). */
    const lateFacets = () => { clearTimeout(lateTimer); lateTimer = window.setTimeout(() => { drawMentions(); drawBar(); if (clientFilter()) drawList(); }, 250); };
    v.onDispose(() => { ctl?.abort(); seen.disconnect(); clearTimeout(lateTimer); });
    const exOf = (i: DsItem): Excerpts | null => { const x = ex.get(exKey(i)); return x && x !== "wait" && !("error" in x) ? x : null; };

    // ---------------------------------------------------------------- client filters (annotations, pages, transcripts)
    const clientFilter = () => !!(st.ann || st.pages || st.callType || isCalls());
    function filtered(): DsItem[] {
      let rows = items;
      if (st.ann) {
        const marked = annotatedDocs(st.ann);
        const keys = new Set(marked.map((d) => d.key));
        const have = new Set(rows.map((i) => i.url && docKey(i.url)));
        const q = st.q.replace(/"/g, "").trim().toLowerCase();
        const own: DsItem[] = marked.filter((d) => !have.has(d.key)).filter((d) => !q || `${d.title} ${(allAnnotations()[d.key]?.items ?? []).map((a) => `${a.quote} ${a.text ?? ""}`).join(" ")}`.toLowerCase().includes(q))
          .map((d) => ({ id: `ann:${d.key}`, provider: "doc", source: d.source ?? "DOCV", type: d.type ?? "filing", form: d.form ?? "", company: d.company ?? "", tickers: d.tickers ?? [],
                         title: d.title, date: d.date ?? null, lang: d.lang ?? "", url: d.url, personal: true }));
        rows = [...own, ...rows.filter((i) => i.url && keys.has(docKey(i.url)))];
      }
      if (isCalls()) rows = rows.filter((i) => { const x = exOf(i); return i.check !== "transcript" || !x || !!x.transcript; });
      if (st.callType) rows = rows.filter((i) => exOf(i)?.transcript?.type === st.callType);
      if (isCalls() && st.remark) rows = rows.filter((i) => { const x = exOf(i); return !x || x.total > 0; });
      if (st.pages) rows = rows.filter((i) => { const n = pagesOf(i); return n === null ? !ex.has(exKey(i)) || ex.get(exKey(i)) === "wait" : st.pages === "s" ? n <= 10 : st.pages === "m" ? n > 10 && n <= 50 : n > 50; });
      if (st.sort === "mentions") rows = [...rows].sort((a, b) => mentionsOf(b) - mentionsOf(a));
      return rows;
    }
    const pagesOf = (i: DsItem): number | null => { const x = exOf(i); return x ? x.pages ?? Math.max(1, Math.round(x.chars / 3000)) : null; };
    const mentionsOf = (i: DsItem): number => exOf(i)?.hits ?? i.mentions ?? (i.snippet ? segments(i.snippet).filter((s) => s.on).length : -1);

    // ---------------------------------------------------------------- header: red bar, fields, filter strip
    const menuBtn = (label: string, menu: () => MenuItem[], n: number) => {
      const b: HTMLElement = el("button", { type: "button", class: "ds-rbtn", "data-n": n, title: t(`tecla ${n}`, `key ${n}`), onclick: () => openMenu(b, menu(), { plain: true }) }, label, chevron("ds-car"));
      return b;
    };
    const newCount = () => saved.reduce((a, s) => a + s.fresh.length, 0);
    const optBtn = menuBtn(t("Opções", "Options"), () => [
      { label: t("Salvar busca…", "Save Search…"), disabled: landing(), run: saveDialog },
      { label: `${t("Buscas salvas", "Saved Searches")}${saved.length ? ` (${saved.length}${newCount() ? ` · ${newCount()} ${t("novos", "new")}` : ""})` : ""}`, disabled: !saved.length, run: savedDialog },
      { label: t("Buscas recentes", "Search History"), disabled: !load<DsState[]>(RECENT, []).length, run: () => openMenu(optBtn, recentMenu(), { plain: true }) },
      { label: t("Carregar próxima página", "Load Next Page"), disabled: !data?.more, run: () => void loadMore() },
      { label: t("Atualizar", "Refresh"), run: () => void search() },
      { label: mentionsOpen ? t("Recolher Menções", "Collapse Mentions") : t("Expandir Menções", "Expand Mentions"), sep: true, run: () => { mentionsOpen = !mentionsOpen; drawMentions(); } },
      { label: t("Visualizador de documentos (DOCV)", "Document Viewer (DOCV)"), run: () => v.run("DOCV") },
      ...(st.q.trim() ? [{ label: t("Buscar no acervo local (NSE)", "Search the local corpus (NSE)"), run: () => v.run(`NSE ${st.q.trim()}`) }] : []),
      { label: t("Limpar tudo", "Reset"), sep: true, run: reset },
    ], 94);
    const expBtn = menuBtn(t("Exportar", "Export"), () => [
      { label: t("Resultados (CSV)", "Results (CSV)"), disabled: !items.length, run: () => downloadCsv(resultsCsv(), csvMeta()) },
      { label: t("Trechos (CSV)", "Excerpts (CSV)"), disabled: !items.length, run: () => downloadCsv(excerptsCsv(), csvMeta()) },
      { label: t("Tendência mensal (CSV)", "Monthly Trend (CSV)"), disabled: !trend, run: () => downloadCsv(trendCsv(), csvMeta()) },
      { label: t("Copiar lista", "Copy List"), disabled: !items.length, run: () => {
        const txt = filtered().slice(0, 200).map((i, k) => `${k + 1}. ${heading(i)} (${i.source}) ${i.url ?? ""}`).join("\n");
        void navigator.clipboard?.writeText(txt).then(() => toast(t("Lista copiada", "List copied")));
      } },
    ], 95);
    const setBtn = el("button", { type: "button", class: "ds-rbtn", "data-n": 96, title: t("tecla 96", "key 96"), onclick: () => settingsDialog() }, t("Configurações", "Settings"));
    const redBar = el("div", { class: "ds-redbar", role: "toolbar" }, optBtn, expBtn, setBtn, el("span", { class: "ds-sp" }), el("span", { class: "ds-rtitle" }, t("Busca de Documentos", "Document Search")));
    numberKeys(v, (n) => {
      if (n === 94) optBtn.click();
      else if (n === 95) expBtn.click();
      else if (n === 96) setBtn.click();
      else {
        const i = n >= 1 && n <= 80 ? filtered().slice(0, shown)[n - 1] : undefined;
        if (!i) return false;
        open(i);
      }
      return true;
    });

    const qInput = el("input", { type: "text", class: "ds-amber-in", value: st.q, spellcheck: "false", placeholder: t("Ex.: \"inteligência artificial\", guidance, margem…", "E.g. \"generative AI\", guidance, margin…"),
      "aria-label": t("Buscar documentos", "Search documents") }) as HTMLInputElement;
    const go = () => {
      const q = qInput.value.trim();
      if (q === st.q.trim() && data) return void search();
      st.q = q;
      void search();
    };
    qInput.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter") go(); });
    qInput.addEventListener("change", () => { if (qInput.value.trim() !== st.q.trim()) go(); });
    const secBox = securitiesBox();
    const searchRow = el("div", { class: "ds-search-row" },
      el("div", { class: "ds-search-col main" }, el("div", { class: "ds-flbl" }, t("Busca", "Search")),
        el("div", { class: "ds-amber-wrap" }, qInput, el("button", { type: "button", class: "ds-in-x", title: t("Limpar busca", "Clear search"), "aria-label": t("Limpar busca", "Clear search"),
          onclick: () => { qInput.value = ""; qInput.focus(); if (st.q) { st.q = ""; void search(); } } }, "×"))),
      el("div", { class: "ds-search-col sec" }, el("div", { class: "ds-flbl" }, t("Ativos/Listas", "Securities/Lists")), secBox.root));
    const strip = el("div", { class: "ds-fstrip" });
    v.tool.replaceChildren(el("div", { class: "ds-head" }, redBar, searchRow, strip));

    /** The amber field of the securities: one chip per security, the security search and the W lists while typing. */
    function securitiesBox() {
      const inp = el("input", { type: "text", class: "ds-amber-in", spellcheck: "false", "aria-label": t("Ativos ou listas", "Securities or lists"), autocomplete: "off" }) as HTMLInputElement;
      const chips = el("span", { class: "ds-chips" });
      const list = el("div", { class: "ds-dd", hidden: true, role: "listbox" });
      const root = el("div", { class: "ds-amber-wrap ds-sec" }, chips, inp,
        el("button", { type: "button", class: "ds-in-x", title: t("Limpar ativos", "Clear securities"), "aria-label": t("Limpar ativos", "Clear securities"), onclick: () => { inp.value = ""; hide(); if (st.secs.length) { st.secs = []; paint(); void search(); } } }, "×"));
      document.body.append(list); // fixed: the panel clips what leaves its header
      v.onDispose(() => list.remove());
      let rows: { label: string; sub: string; run: () => void }[] = [];
      let sel = -1, timer = 0, seq = 0;
      const hide = () => { list.hidden = true; rows = []; sel = -1; };
      const add = (ids: string[]) => {
        inp.value = "";
        hide();
        const next = [...new Set([...st.secs, ...ids])].slice(0, 40);
        if (next.length === st.secs.length) return;
        st.secs = next;
        paint();
        void search();
      };
      const addList = async (name: string) => {
        const { watchListTickers } = await import("./launchpad");
        const ids = watchListTickers(name).filter((x) => /\.US$/.test(x) || /^[A-Z]{4}\d{1,2}[A-Z]?$/.test(x));
        if (!ids.length) return toast(t(`A lista ${name} não tem ações da B3 ou dos EUA`, `List ${name} has no B3 or US stocks`));
        add(ids);
      };
      const show = () => {
        list.replaceChildren(...rows.map((r, i) => el("div", { class: `ds-dd-row${i === sel ? " sel" : ""}`, role: "option", "aria-selected": String(i === sel), onmousedown: (e: MouseEvent) => { e.preventDefault(); r.run(); } },
          el("b", {}, r.label), el("span", {}, r.sub))));
        list.hidden = !rows.length;
        const r = root.getBoundingClientRect();
        Object.assign(list.style, { left: `${Math.round(r.left)}px`, top: `${Math.round(r.bottom)}px`, width: `${Math.round(Math.max(r.width, 240))}px` });
      };
      inp.addEventListener("input", () => {
        clearTimeout(timer);
        const q = inp.value.trim(), mine = ++seq;
        if (!q) return hide();
        timer = window.setTimeout(async () => {
          const named = load<Record<string, string[]>>("pbb.lists", {});
          const { mainListName } = await import("./launchpad");
          const lists = [mainListName(), ...Object.keys(named)].filter((n) => n.toUpperCase().includes(q.replace(/^@/, "").toUpperCase())).slice(0, 5);
          let secs: any[] = [];
          if (!q.startsWith("@")) try { secs = (await api(`/api/search?${qs({ q })}`, { signal: v.signal })).items ?? []; } catch { /* typed tickers still work */ }
          if (mine !== seq || v.signal.aborted) return;
          rows = [...secs.filter((s) => /\.US$/.test(s.ticker) || /^[A-Z]{4}\d{1,2}[A-Z]?$/.test(s.ticker)).slice(0, 8).map((s) => ({ label: s.ticker, sub: s.name ?? "", run: () => add([s.ticker]) })),
                  ...lists.map((n) => ({ label: `@${n}`, sub: t("lista do W", "W list"), run: () => void addList(n) }))];
          sel = -1;
          show();
        }, 140);
      });
      inp.addEventListener("keydown", (e) => {
        e.stopPropagation();
        if (e.key === "ArrowDown" || e.key === "ArrowUp") {
          e.preventDefault();
          sel = rows.length ? (sel + (e.key === "ArrowDown" ? 1 : -1) + rows.length) % rows.length : -1;
          show();
        } else if (e.key === "Escape") hide();
        else if (e.key === "Backspace" && !inp.value && st.secs.length) { st.secs = st.secs.slice(0, -1); paint(); void search(); }
        else if (e.key === "Enter") {
          if (sel >= 0) return rows[sel].run();
          const raw = inp.value.trim().toUpperCase();
          if (!raw) return void search();
          if (raw.startsWith("@")) return void addList(raw.slice(1));
          add(raw.split(/[,;]+/).map((x) => x.trim().replace(/\s+(EQUITY|EQ)$/, "").replace(/\s+US$/, ".US").replace(/\s+(BZ|BR)$/, "")).filter(Boolean));
        }
      });
      inp.addEventListener("blur", () => setTimeout(hide, 120));
      const paint = () => {
        chips.replaceChildren(...st.secs.map((s) => el("span", { class: "ds-chip" }, s.replace(/\.US$/, " US"),
          el("button", { type: "button", title: t("Remover", "Remove"), "aria-label": t(`Remover ${s}`, `Remove ${s}`), onclick: () => { st.secs = st.secs.filter((x) => x !== s); paint(); void search(); } }, "×"))));
        inp.placeholder = st.secs.length ? "" : t("Ticker, empresa ou @lista", "Ticker, company or @list");
      };
      paint();
      return { root, paint };
    }

    // ---- filter strip
    const toggle = (list: string[], x: string) => (list.includes(x) ? list.filter((y) => y !== x) : [...list, x]);
    const setAnd = (f: () => void, server = true) => () => { f(); if (server) void search(); else draw(); };
    function drop(label: string, value: string, menu: () => MenuItem[]) {
      const b: HTMLElement = el("button", { type: "button", class: `ds-fbtn${value ? " on" : ""}`, title: value ? `${label}: ${value}` : label, onclick: () => openMenu(b, menu(), { plain: true }) },
        el("span", { class: "ds-fbl" }, value ? `${label}: ${value}` : label), chevron("ds-car"));
      return b;
    }
    const join = (xs: string[]) => (xs.length > 1 ? `${xs[0]} +${xs.length - 1}` : xs[0] ?? "");
    const typeItems = (): MenuItem[] => {
      const order = ["", "call", "presentation", "press", "annual", "quarterly", "current", "proxy", "prospectus", "ownership", "letter", "cbdoc", "news", "research", "report"];
      const names: Record<string, [string, string]> = data?.types ?? {};
      return order.filter((k) => !k || names[k] || !data).map((k, i) => ({ label: k ? (names[k] ? pick(names[k]) : k) : t("Todos os tipos", "All types"), checked: st.doctype === k,
        head: i === 0 ? t("Tipo de documento", "Document type") : undefined,
        run: setAnd(() => { st.doctype = k; st.remark = ""; st.callType = ""; }) }));
    };
    const filingsMenu = (): MenuItem[] => {
      const f = data?.facets ?? {};
      return [...typeItems(),
        ...((f.forms ?? []) as any[]).slice(0, 14).map((x, i) => ({ label: `${x.key} (${countLabel(x.n)})`, checked: st.forms.includes(x.key), sep: i === 0, head: i === 0 ? t("Formulário da SEC", "SEC form") : undefined,
          run: setAnd(() => { st.forms = toggle(st.forms, x.key); }) })),
        ...((f.cats ?? []) as any[]).slice(0, 12).map((x, i) => ({ label: `${x.key} (${x.n})`, checked: st.cats.includes(x.key), sep: i === 0, head: i === 0 ? t("Categoria da CVM", "CVM category") : undefined,
          run: setAnd(() => { st.cats = toggle(st.cats, x.key); }) })),
        ...(st.forms.length || st.cats.length ? [{ label: t("Limpar formulários e categorias", "Clear forms and categories"), sep: true, run: setAnd(() => { st.forms = []; st.cats = []; }) }] : [])];
    };
    const industriesMenu = (): MenuItem[] => {
      const f = data?.facets ?? {};
      return [
        ...((f.sics ?? []) as any[]).slice(0, 16).map((x, i) => ({ label: `${x.name ?? `SIC ${x.key}`} (${countLabel(x.n)})`, checked: st.sics.includes(x.key), head: i === 0 ? t("Setor (SIC) · SEC", "Industry (SIC) · SEC") : undefined,
          run: setAnd(() => { st.sics = toggle(st.sics, x.key); }) })),
        ...((f.sectors ?? []) as any[]).slice(0, 12).map((x, i) => ({ label: `${x.key} (${x.n})`, checked: st.sectors.includes(x.key), sep: i === 0, head: i === 0 ? t("Setor · CVM", "Sector · CVM") : undefined,
          run: setAnd(() => { st.sectors = toggle(st.sectors, x.key); }) })),
        { label: t("Todos os setores…", "All industries…"), sep: true, run: () => void industriesDialog() },
        ...(st.sics.length || st.sectors.length ? [{ label: t("Limpar setores", "Clear industries"), run: setAnd(() => { st.sics = []; st.sectors = []; }) }] : [])];
    };
    const annMenu = (): MenuItem[] => ([["", t("Todos os documentos", "All documents")], ["any", t("Com anotações ou favoritos", "Annotated or bookmarked")], ["hl", t("Com destaques", "With highlights")], ["note", t("Com comentários", "With comments")],
      ["clip", t("Com recortes", "With clips")], ["bookmark", t("Favoritos", "Bookmarked")]] as [DsState["ann"], string][]).map(([k, label]) => ({
      label: k ? `${label} (${annotatedDocs(k as any).length})` : label, checked: st.ann === k, run: setAnd(() => { st.ann = k; }, false) }));
    const pagesMenu = (): MenuItem[] => ([["", t("Qualquer tamanho", "Any length")], ["s", t("Até 10 páginas", "Up to 10 pages")], ["m", t("11 a 50 páginas", "11 to 50 pages")], ["l", t("Mais de 50 páginas", "Over 50 pages")]] as [DsState["pages"], string][])
      .map(([k, label], i) => ({ label, checked: st.pages === k, head: i === 0 ? t("Só documentos com o texto já lido", "Only documents whose text was read") : undefined, run: setAnd(() => { st.pages = k; }, false) }));
    const providersMenu = (): MenuItem[] => [
      { label: t("Todos os provedores", "All providers"), checked: !st.sources.length, run: setAnd(() => { st.sources = []; }) },
      ...((data?.facets?.providers ?? []) as any[]).slice(0, 24).map((x, i) => ({ label: `${x.key} (${countLabel(x.n, x.capped)})`, checked: st.sources.includes(x.key), sep: i === 0, run: setAnd(() => { st.sources = toggle(st.sources, x.key === "DOCV" ? "DOCV" : x.key); }) }))];
    const topicList = () => (topicCounts?.length ? topicCounts : lateTopics());
    const topicsMenu = (): MenuItem[] => [
      { label: t("Todos os tópicos", "All topics"), checked: !st.topic, head: t("Dicionário de termos (não é IA)", "Term dictionary (not AI)"), run: setAnd(() => { st.topic = ""; }) },
      ...Object.keys(data?.topics ?? {}).map((k, i) => ({ label: `${topicName(k)}${topicList().find((x) => x.key === k) ? ` (${countLabel(topicList().find((x) => x.key === k)!.n)})` : ""}`, checked: st.topic === k, sep: i === 0, run: setAnd(() => { st.topic = k; }) }))];
    const rangeLabel = (r: DsState["range"]) => ({ "24m": t("Últimos 24 meses", "Last 24 Months"), "12m": t("Últimos 12 meses", "Last 12 Months"), "90d": t("Últimos 90 dias", "Last 90 Days"), "30d": t("Últimos 30 dias", "Last 30 Days"),
      all: t("Todas as datas", "All Dates"), custom: `${st.since || "…"} → ${st.until || "…"}` })[r];
    const moreMenu = (b: () => HTMLElement): MenuItem[] => [
      ...(["24m", "12m", "90d", "30d", "all"] as DsState["range"][]).map((r, i) => ({ label: rangeLabel(r), checked: st.range === r, head: i === 0 ? t("Período", "Date range") : undefined, run: setAnd(() => { st.range = r; }) })),
      { label: t("Período próprio…", "Custom range…"), checked: st.range === "custom", run: rangeDialog },
      ...([["", t("Todos os idiomas", "All languages")], ["en", "English"], ["pt", "Português"], ["es", "Español"]] as [string, string][]).map(([k, l], i) => ({ label: l, checked: st.lang === k, sep: i === 0, head: i === 0 ? t("Idioma", "Language") : undefined,
        run: setAnd(() => { st.lang = k; }) })),
      { label: st.loc ? `${t("País", "Country")}: ${place(st.loc)} ▸` : `${t("País da sede (SEC)", "Country of the filer (SEC)")} ▸`, sep: true, run: () => openMenu(b(), placeMenu(), { plain: true }) },
      { label: st.company ? `${t("Empresa", "Company")}: ${st.company} ▸` : `${t("Empresa", "Company")} ▸`, run: () => openMenu(b(), companyMenu(), { plain: true }) },
      ...(isCalls() ? [{ label: `${t("Arquivamentos", "Filings")} ▸`, run: () => openMenu(b(), filingsMenu(), { plain: true }) }, { label: `${t("Provedores", "Providers")} ▸`, run: () => openMenu(b(), providersMenu(), { plain: true }) },
                       { label: `${t("Páginas", "Pages")} ▸`, run: () => openMenu(b(), pagesMenu(), { plain: true }) }] : [])];
    const place = (c: string) => (PLACES[c] ? pick(PLACES[c]) : c);
    const placeMenu = (): MenuItem[] => {
      const got = ((data?.facets?.states ?? []) as any[]).slice(0, 18);
      const rest = Object.keys(PLACES).filter((k) => !got.some((g) => g.key === k)).slice(0, 14);
      return [{ label: t("Todos os países", "All countries"), checked: !st.loc, run: setAnd(() => { st.loc = ""; }) },
        ...got.map((x, i) => ({ label: `${place(x.key)} (${countLabel(x.n)})`, checked: st.loc === x.key, sep: i === 0, run: setAnd(() => { st.loc = x.key; }) })),
        ...rest.map((k, i) => ({ label: place(k), checked: st.loc === k, sep: i === 0, run: setAnd(() => { st.loc = k; }) }))];
    };
    const companyMenu = (): MenuItem[] => [{ label: t("Todas as empresas", "All companies"), checked: !st.company, run: setAnd(() => { st.company = ""; st.cik = ""; }) },
      ...((data?.facets?.companies ?? []) as any[]).slice(0, 24).map((x, i) => ({ label: `${x.key} (${countLabel(x.n)})`, checked: st.company === x.key, sep: i === 0, run: setAnd(() => pickCompany(x)) }))];
    const pickCompany = (x: any) => {
      const off = st.company === x.key;
      st.company = off ? "" : x.key;
      st.cik = off ? "" : x.cik ?? "";
    };

    function drawStrip() {
      const more: HTMLElement = el("button", { type: "button", class: `ds-fbtn${st.range !== "24m" || st.lang || st.loc || st.company ? " on" : ""}`, onclick: () => openMenu(more, moreMenu(() => more), { plain: true }) },
        t("Mais filtros", "More Filters"), el("span", { class: "ds-raquo", "aria-hidden": "true" }, " »"));
      const remark = REMARKS.find((r) => r[0] === st.remark);
      const pill = (label: string, off: () => void) => el("button", { type: "button", class: "ds-fbtn on", title: t("Remover filtro", "Remove filter"), onclick: setAnd(off) }, `${label} ×`);
      const clear = !!(st.q || hasFilters(st));
      fill(strip,
        isCalls() ? null : drop(t("Arquivamentos", "Filings"), st.doctype ? typeName(st.doctype) : join([...st.forms, ...st.cats]), filingsMenu),
        drop(t("Setores", "Industries"), join([...st.sics.map((s) => ((data?.facets?.sics ?? []) as any[]).find((x) => x.key === s)?.name ?? `SIC ${s}`), ...st.sectors]), industriesMenu),
        drop(t("Anotações", "Annotations"), st.ann ? t("ligado", "on") : "", annMenu),
        isCalls() ? drop(t("Tipo de fala", "Remark Type"), remark ? t(remark[1], remark[2]) : "", () => [{ label: t("Todas as falas", "All remarks"), checked: !st.remark, run: setAnd(remarkSet(""), false) },
          ...REMARKS.map(([k, p, e]) => ({ label: t(p, e), checked: st.remark === k, run: setAnd(remarkSet(k), false) }))]) : drop(t("Páginas", "Pages"), st.pages ? { s: "≤10", m: "11–50", l: ">50" }[st.pages] : "", pagesMenu),
        isCalls() ? drop(t("Tipo de transcrição", "Transcript Type"), st.callType ? pick(CALLS[st.callType]) : t("Todas", "All"), () => [
          { label: t("Todas as transcrições", "All transcripts"), checked: !st.callType, run: setAnd(() => { st.callType = ""; }, false) },
          ...Object.entries(CALLS).map(([k, p]) => ({ label: pick(p), checked: st.callType === k, run: setAnd(() => { st.callType = k; }, false) })),
          { label: t("Sair das transcrições", "Leave transcripts"), sep: true, run: setAnd(() => { st.doctype = ""; st.remark = ""; st.callType = ""; }) }])
          : drop(t("Provedores", "Providers"), join(st.sources), providersMenu),
        drop(t("Tópicos", "Topics"), st.topic ? topicName(st.topic) : "", topicsMenu),
        more,
        st.range !== "24m" ? pill(rangeLabel(st.range), () => { st.range = "24m"; }) : null,
        st.company ? pill(st.company, () => { st.company = ""; st.cik = ""; }) : null,
        st.loc ? pill(place(st.loc), () => { st.loc = ""; }) : null,
        st.lang ? pill(st.lang.toUpperCase(), () => { st.lang = ""; }) : null,
        el("button", { type: "button", class: "ds-faction", disabled: landing(), title: t("Criar alerta para esta busca", "Create an alert for this search"), onclick: () => void alertDialog() }, "🔔 ", t("Alerta", "Alert")),
        el("button", { type: "button", class: `ds-faction clr${clear ? " active" : ""}`, onclick: reset }, "⊗ ", t("Limpar", "Clear")));
    }
    const remarkSet = (k: DsState["remark"]) => () => { st.remark = k; };

    function reset() {
      Object.assign(st, emptyState(), { range: prefs.range });
      qInput.value = "";
      secBox.paint();
      void search();
    }

    // ---------------------------------------------------------------- dialogs
    function rangeDialog() {
      const a = input(st.range === "custom" ? st.since : windowOf(st, today()).since, { type: "date" }), b = input(st.until || today(), { type: "date" });
      docDialog(v, t("Período próprio", "Custom range"), [field(t("De", "From"), a), field(t("Até", "To"), b)], [
        { label: t("Aplicar", "Apply"), primary: true, run: () => {
          if (a.value && b.value && a.value > b.value) throw new Error(t("A data inicial é depois da final", "The first date is after the last"));
          st.range = "custom";
          st.since = a.value;
          st.until = b.value;
          void search();
        } }]);
    }
    async function industriesDialog() {
      const q = input("", { placeholder: t("Filtrar…", "Filter…") });
      const list = el("div", { class: "dd-list" }, el("div", { class: "dd-note" }, t("carregando…", "loading…")));
      const d = docDialog(v, t("Setores", "Industries"), [q, list]);
      try {
        const r = await api("/api/docsearch/industries", { signal: v.signal });
        const rows: [string, string, () => void][] = [
          ...(r.sics as any[]).map((x): [string, string, () => void] => [`${x.name}`, `SIC ${x.key}`, () => { st.sics = [x.key]; st.sectors = []; }]),
          ...(r.sectors as string[]).map((x): [string, string, () => void] => [x, "CVM", () => { st.sectors = [x]; st.sics = []; }])];
        const paint = () => {
          const f = q.value.trim().toLowerCase();
          list.replaceChildren(...rows.filter((x) => !f || x[0].toLowerCase().includes(f) || x[1].toLowerCase().includes(f)).slice(0, 200).map(([name, code, set]) =>
            el("button", { type: "button", class: "dd-item", onclick: () => { set(); d.close(); void search(); } }, el("span", {}, name), el("span", { class: "dd-sub" }, code))));
          if (!list.childElementCount) list.append(el("div", { class: "dd-note" }, t("nada encontrado", "nothing found")));
        };
        q.addEventListener("input", paint);
        paint();
      } catch (e) {
        d.error(String((e as Error).message));
      }
    }
    function settingsDialog() {
      const boxes = PROVIDERS.map(([k, p, e]) => [k, check(t(p, e), prefs.on[k] !== false)] as const);
      const range = select(prefs.range === "custom" ? "24m" : prefs.range, (["24m", "12m", "90d", "30d", "all"] as DsState["range"][]).map((r) => [r, rangeLabel(r)]));
      const n = select(String(prefs.excerpts), [["1", "1"], ["3", "3"], ["5", "5"]]);
      const rows = select(String(prefs.rows), [["20", "20"], ["40", "40"], ["80", "80"]]);
      const det = check(t("Mostrar detalhes (trechos)", "Show details (excerpts)"), prefs.details);
      const msg = el("span", { class: "dd-note" });
      docDialog(v, t("Configurações da busca", "Search settings"), [
        el("div", { class: "dd-sect" }, t("Fontes consultadas", "Sources searched")), ...boxes.map(([, b]) => b.row),
        el("div", { class: "dd-sect" }, t("Padrões", "Defaults")), field(t("Período", "Date range"), range), field(t("Trechos por documento", "Excerpts per document"), n), field(t("Documentos por vez", "Documents at a time"), rows), det.row,
        el("div", { class: "dd-sect" }, t("Manutenção", "Maintenance")),
        el("div", { class: "dd-row" },
          el("button", { type: "button", class: "bb-modal-btn", onclick: () => v.run(sourcesCommand("edgar")) }, t("Contato da SEC (SOURCES)", "SEC contact (SOURCES)")),
          el("button", { type: "button", class: "bb-modal-btn", onclick: async (e: Event) => {
            const b = e.currentTarget as HTMLButtonElement;
            b.disabled = true;
            msg.textContent = t("indexando…", "indexing…");
            try {
              const r = await post("/api/nse/reindex", {});
              msg.textContent = r.skipped ? t("índice ocupado", "index busy") : t(`índice atualizado em ${r.ms} ms`, `index updated in ${r.ms} ms`);
            } catch (x) {
              msg.textContent = String((x as Error).message);
            }
            b.disabled = false;
          } }, t("Reindexar acervo local", "Reindex local corpus")), msg),
      ], [{ label: t("Salvar", "Save"), primary: true, run: () => {
        prefs.on = Object.fromEntries(boxes.map(([k, b]) => [k, b.box.checked]));
        if (!Object.values(prefs.on).some(Boolean)) throw new Error(t("Escolha ao menos uma fonte", "Choose at least one source"));
        prefs.range = range.value as DsState["range"];
        prefs.excerpts = Number(n.value);
        prefs.rows = Number(rows.value);
        prefs.details = showDetails = det.box.checked;
        save(SETTINGS, prefs);
        void search();
      } }]);
    }

    const copyState = (): DsState => JSON.parse(JSON.stringify(st));
    const nameOf = (s: DsState) => [s.q, s.secs.join(" "), s.doctype ? typeName(s.doctype) : "", [...s.forms, ...s.cats].join(" ")].filter(Boolean).join(" · ") || t("Busca", "Search");
    function remember() {
      if (landing()) return;
      const s = copyState(), k = JSON.stringify({ ...s, sort: "" });
      save(RECENT, [s, ...load<DsState[]>(RECENT, []).filter((x) => JSON.stringify({ ...x, sort: "" }) !== k)].slice(0, 20));
    }
    function apply(s: DsState) {
      Object.assign(st, emptyState(), s);
      qInput.value = st.q;
      secBox.paint();
      return search();
    }
    const recentMenu = (): MenuItem[] => [...load<DsState[]>(RECENT, []).map((s) => ({ label: nameOf(s), run: () => void apply(s) })),
      { label: t("Limpar histórico", "Clear history"), sep: true, run: () => save(RECENT, []) }];
    const storeSaved = (list: SavedSearch[]) => { saved = list; save(SAVED, list); };

    function saveDialog() {
      const name = input(nameOf(st));
      const watch = check(t("Contar documentos novos (conferido ao abrir o DS e a cada 15 min)", "Count new documents (checked when DS opens and every 15 min)"), true);
      docDialog(v, t("Salvar busca", "Save search"), [field(t("Nome", "Name"), name), watch.row], [{ label: t("Salvar", "Save"), primary: true, run: () => { addSaved(name.value.trim() || nameOf(st), watch.box.checked); toast(t("Busca salva", "Search saved")); } }]);
    }
    function addSaved(name: string, watch: boolean, salt?: number) {
      storeSaved([{ id: Math.random().toString(36).slice(2, 10), name, state: copyState(), at: new Date().toISOString(), watch, seen: items.map((i) => i.id), checked: new Date().toISOString(), fresh: [], salt }, ...saved]);
      if (landing()) draw();
    }
    function savedDialog() {
      const list = el("div", { class: "dd-list" });
      const d = docDialog(v, t("Buscas salvas", "Saved searches"), [list]);
      const paint = () => list.replaceChildren(...(saved.length ? saved.map((s) => el("div", { class: "dd-item" },
        el("span", { role: "button", tabindex: "0", onclick: () => { d.close(); void openSaved(s); }, onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") { d.close(); void openSaved(s); } } }, s.name),
        s.fresh.length ? el("b", { class: "ds-new" }, `${s.fresh.length} ${t("novos", "new")}`) : null,
        el("span", { class: "dd-sub" }, s.checked ? dateTime(s.checked) : fmtDate(s.at)),
        el("button", { type: "button", class: "bb-modal-btn", title: s.watch ? t("Parar de contar novidades", "Stop counting new documents") : t("Contar novidades", "Count new documents"), onclick: () => { storeSaved(saved.map((x) => (x.id === s.id ? { ...x, watch: !x.watch, fresh: [] } : x))); paint(); } }, s.watch ? "🔔" : "🔕"),
        el("button", { type: "button", class: "bb-modal-btn", onclick: () => {
          if (!confirm(t(`Excluir a busca “${s.name}”?${s.salt ? " A regra do SALT continua." : ""}`, `Delete the search “${s.name}”?${s.salt ? " The SALT rule stays." : ""}`))) return;
          storeSaved(saved.filter((x) => x.id !== s.id));
          paint();
        } }, "×"))) : [el("div", { class: "dd-note" }, t("Nenhuma busca salva.", "No saved searches."))]));
      paint();
    }
    async function openSaved(s: SavedSearch) {
      const news = new Set(s.fresh);
      storeSaved(saved.map((x) => (x.id === s.id ? markRead(x) : x)));
      await apply(s.state);
      fresh = news;
      drawList();
    }
    let checking = false;
    async function checkSaved() {
      if (checking || document.hidden) return;
      checking = true;
      try {
        for (const s of saved.filter((x) => x.watch && (!x.checked || Date.now() - Date.parse(x.checked) > WATCH_MS - 30_000))) {
          const since = new Date(Date.parse(s.checked ?? s.at) - 3 * 86_400_000).toISOString().slice(0, 10);
          try {
            const r = await api(`/api/docsearch?${qs(requestOf({ ...s.state, sort: "date", range: "custom", since, until: "" }, today(), { on: "sec,cvm,cb,news,res" }))}`, { signal: v.signal, timeoutMs: 40_000 });
            storeSaved(saved.map((x) => (x.id === s.id ? applyCheck(x, (r.items as DsItem[]).map((i) => i.id), new Date().toISOString()) : x)));
          } catch { /* tried again at the next round */ }
          if (v.signal.aborted) return;
        }
      } finally {
        checking = false;
      }
      if (!v.signal.aborted && landing()) draw();
    }
    const watchTimer = setInterval(() => void checkSaved(), WATCH_MS);
    v.onDispose(() => clearInterval(watchTimer));

    async function alertDialog() {
      const name = input(nameOf(st));
      const words = input(alertWords(st.q), { placeholder: t("palavras ou frases, separadas por vírgula", "words or phrases, comma separated") });
      const sec = select(st.secs[0] ?? "", [["", t("— qualquer —", "— any —")], ...st.secs.map((s): [string, string] => [s, s])]);
      const salt = check(t("Regra no SALT (avisa na barra de status, mesmo com o DS fechado)", "SALT rule (alerts in the status bar, even with DS closed)"), true);
      const watch = check(t("Guardar a busca no DS com contador de novos documentos", "Keep the search in DS with a new-document counter"), true);
      const note = el("div", { class: "dd-note" }, "…");
      let kind = "news";
      const d = docDialog(v, t("Criar alerta", "Create alert"), [field(t("Nome", "Name"), name), field(t("Palavras", "Words"), words), field(t("Ativo", "Security"), sec), salt.row, watch.row, note,
        el("div", { class: "dd-row" }, el("button", { type: "button", class: "bb-modal-btn", onclick: () => { d.close(); v.run("SALT"); } }, t("Gerenciar alertas (SALT)", "Manage alerts (SALT)")))], [
        { label: t("Criar", "Create"), primary: true, run: async () => {
          if (!salt.box.checked && !watch.box.checked) throw new Error(t("Escolha ao menos uma opção", "Choose at least one option"));
          let id: number | undefined;
          if (salt.box.checked) {
            const r = await post("/api/salt/rules", { op: "create", rule: { kind, words: words.value, ticker: sec.value || undefined, note: `DS: ${name.value}`.slice(0, 200) } });
            id = r.rule?.id;
          }
          if (watch.box.checked) addSaved(name.value.trim() || nameOf(st), true, id);
          toast(id ? t(`Alerta #${id} criado no SALT`, `Alert #${id} created in SALT`) : t("Busca vigiada no DS", "Search watched in DS"));
        } }]);
      try {
        const s = await api("/api/salt?days=1&limit=1", { signal: v.signal });
        if ((s.kinds as string[]).includes("docs")) kind = "docs";
      } catch { /* the news rule is the fallback */ }
      note.textContent = kind === "docs"
        ? t("A regra confere SEC EDGAR e CVM a cada 15 min e dispara no máximo uma vez por dia.", "The rule checks SEC EDGAR and CVM every 15 min and fires at most once a day.")
        : t("A regra do SALT vigia as notícias do feed (título e lead). Novos arquivamentos da SEC e da CVM são contados pela busca guardada no DS.",
            "The SALT rule watches the news feed (title and lead). New SEC and CVM filings are counted by the search kept in DS.");
    }

    // ---------------------------------------------------------------- exports
    const heading = (i: DsItem) => headingOf(i, typeName(i.type));
    const csvMeta = () => [`DS ${st.q} ${st.secs.join(" ")}`.trim(), `${rangeLabel(st.range)} · ${new Date().toISOString()}`,
      ...((data?.status ?? []) as Status[]).filter((s) => !s.skipped).map((s) => `${bilingual(s.label)}: ${s.error ? bilingual(s.error) : `${s.total}${s.capped ? "+" : ""}`}`)];
    const resultsCsv = () => ({ name: "ds_documents", header: ["title", "company", "tickers", "type", "form", "source", "date", "lang", "mentions", "url"],
      rows: filtered().map((i) => [heading(i), i.company, i.tickers.join(" "), i.type, i.form, i.source, i.date ?? "", i.lang, Math.max(0, mentionsOf(i)) || "", i.url ?? ""]) });
    const excerptsCsv = () => ({ name: "ds_excerpts", header: ["title", "source", "date", "page", "speaker", "section", "excerpt", "url"],
      rows: filtered().flatMap((i) => { const x = exOf(i); return x ? x.items.map((e) => [heading(i), i.source, i.date ?? "", e.page ?? "", e.speaker ?? "", e.section ?? "", unmark(e.text), i.url ?? ""])
        : i.snippet ? [[heading(i), i.source, i.date ?? "", "", "", "", unmark(i.snippet), i.url ?? ""]] : []; }) });
    const trendCsv = () => ({ name: "ds_trend", header: ["month", "sec_edgar", "cvm", "news", "capped"], rows: ((trend?.months ?? []) as TrendMonth[]).map((m) => [m.month, m.sec, m.cvm, m.news, m.capped ? 1 : 0]) });

    // ---------------------------------------------------------------- body
    const mentionsEl = el("section", { class: "ds-mentions" });
    const barEl = el("div", { class: "ds-dbar" });
    const statEl = el("div", { class: "ds-stat" });
    const subEl = el("div", { class: "ds-docs-sub" });
    const listEl = el("div", { class: "ds-list" });
    const sug = el("div", { class: "ds-sugbar" });
    v.body.replaceChildren(el("div", { class: "ds-wrap" }, el("div", { class: "ds-scroll" }, mentionsEl, barEl, statEl,
      el("div", { class: "ds-docs-bar" }, el("span", { class: "ds-docs-sq", "aria-hidden": "true" }, "▪"), el("span", {}, t("Documentos", "Documents"))), subEl, listEl), sug));

    /** Topics counted in the texts read so far (the filter's own list while EDGAR's counts load or are unavailable). */
    const lateTopics = (): { key: string; n: number; capped?: boolean }[] => {
      const m = new Map<string, number>((data?.facets?.topics ?? []).map((x: any) => [x.key, x.n]));
      for (const i of items) for (const x of i.provider === "sec" ? exOf(i)?.topics ?? [] : []) m.set(x.id, (m.get(x.id) ?? 0) + 1);
      return [...m].map(([key, n]) => ({ key, n })).sort((a, b) => b.n - a.n);
    };
    function column(title: string, rows: { label: string; n: string; on: boolean; run: () => void }[], more?: (a: HTMLElement) => void, empty = "—") {
      return el("div", { class: "ds-fcol" }, el("div", { class: "ds-fchd" }, title),
        ...(rows.length ? rows.slice(0, 4).map((r) => el("button", { type: "button", class: `ds-flink${r.on ? " on" : ""}`, title: r.label, onclick: r.run }, el("span", { class: "ds-flname" }, r.label), el("span", { class: "ds-flcnt" }, r.n)))
          : [el("span", { class: "ds-fnone" }, empty)]),
        rows.length > 4 && more ? el("button", { type: "button", class: "ds-fmore", onclick: (e: Event) => more(e.currentTarget as HTMLElement) }, t(`+ ${rows.length - 4} mais`, `${rows.length - 4} more`)) : null);
    }
    function drawMentions() {
      mentionsEl.classList.toggle("collapsed", !mentionsOpen);
      const head = el("div", { class: "ds-mhd" },
        el("button", { type: "button", class: "ds-mtoggle", "aria-expanded": String(mentionsOpen), onclick: () => { mentionsOpen = !mentionsOpen; drawMentions(); } }, el("span", { class: `ds-mcar${mentionsOpen ? "" : " shut"}`, "aria-hidden": "true" }, "︽"), " ", t("Menções", "Mentions")));
      if (!mentionsOpen) return fill(mentionsEl, head);
      const f = data?.facets;
      const tl = topicList();
      const wait = loadingNow ? t("carregando…", "loading…") : "—";
      const topicCol = column(t("Tópico", "Topic"), tl.filter((x) => data?.topics?.[x.key]).map((x) => ({ label: topicName(x.key), n: countLabel(x.n, x.capped), on: st.topic === x.key, run: setAnd(() => { st.topic = st.topic === x.key ? "" : x.key; }) })),
        (a) => openMenu(a, topicsMenu(), { plain: true }), wait);
      const cols = isCalls() ? [topicCol,
        column(t("Falas", "Transcript Remarks"), REMARKS.map(([k, p, e]) => ({ label: t(p, e), n: countLabel(items.reduce((a, i) => a + (exOf(i)?.sections?.[k] ?? 0), 0)), on: st.remark === k, run: setAnd(remarkSet(st.remark === k ? "" : k), false) }))),
        column(t("Tipos de transcrição", "Transcript Types"), Object.entries(CALLS).map(([k, p]) => ({ label: pick(p), n: countLabel(items.filter((i) => exOf(i)?.transcript?.type === k).length), on: st.callType === k,
          run: setAnd(() => { st.callType = st.callType === k ? "" : k; }, false) })).filter((r) => r.n !== "0" || r.on), undefined, wait)]
        : [topicCol,
          column(t("Arquivamentos", "Filings"), [
            ...((f?.types ?? []) as any[]).filter((x) => ["presentation", "press", "call"].includes(x.key)).map((x) => ({ label: typeName(x.key), n: countLabel(x.n), on: st.doctype === x.key, run: setAnd(() => { st.doctype = st.doctype === x.key ? "" : x.key; }), w: x.n })),
            ...((f?.forms ?? []) as any[]).map((x) => ({ label: formName(x.key), n: countLabel(x.n), on: st.forms.includes(x.key), run: setAnd(() => { st.forms = toggle(st.forms, x.key); }), w: x.n })),
            ...((f?.cats ?? []) as any[]).map((x) => ({ label: x.key, n: countLabel(x.n), on: st.cats.includes(x.key), run: setAnd(() => { st.cats = toggle(st.cats, x.key); }), w: x.n }))].sort((a, b) => Number(b.on) - Number(a.on) || b.w - a.w),
            (a) => openMenu(a, filingsMenu(), { plain: true }), wait),
          column(t("Provedores", "Providers"), ((f?.providers ?? []) as any[]).map((x) => ({ label: x.key, n: countLabel(x.n, x.capped), on: st.sources.includes(x.key), run: setAnd(() => { st.sources = toggle(st.sources, x.key); }) })),
            (a) => openMenu(a, providersMenu(), { plain: true }), wait)];
      fill(mentionsEl, head, el("div", { class: "ds-mbody" }, el("div", { class: "ds-facets" }, ...cols), trendBox()));
    }
    const FORM_NAMES: Record<string, [string, string]> = { "10-K": ["Relatório anual (10-K)", "Annual Report (10-K)"], "20-F": ["Relatório anual (20-F)", "Annual Report (20-F)"], "10-Q": ["Trimestral (10-Q)", "Quarterly (10-Q)"], ARS: ["Relatório anual (ARS)", "Annual Report (ARS)"] };
    const formName = (k: string) => (FORM_NAMES[k] ? pick(FORM_NAMES[k]) : k);

    function trendBox(): HTMLElement {
      const months = (trend?.months ?? []) as TrendMonth[];
      const W = 250, H = 104, L = 4, R = 4, T0 = 18, B = 24, h = H - T0 - B, step = (W - L - R) / 24;
      const svg = document.createElementNS(SVG_NS, "svg");
      svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
      svg.setAttribute("class", "ds-trends-svg");
      const add = (tag: string, a: Record<string, string | number>, text?: string, parent: Element = svg) => {
        const n = document.createElementNS(SVG_NS, tag);
        for (const [k, val] of Object.entries(a)) n.setAttribute(k, String(val));
        if (text !== undefined) n.textContent = text;
        parent.append(n);
        return n;
      };
      for (let i = 0; i <= 3; i++) add("line", { x1: L, x2: W - R, y1: T0 + (h * i) / 3, y2: T0 + (h * i) / 3, class: "ds-tgrid" });
      const legend: [string, string][] = [["sec", (st.q.replace(/"/g, "").trim() || "SEC EDGAR").toUpperCase().slice(0, 22)], ["local", t("CVM + notícias", "CVM + news")]];
      let x = L + 2;
      for (const [cls, label] of legend) {
        if (cls === "sec" ? !trend?.has_sec : !months.some((m) => m.cvm || m.news)) continue;
        add("rect", { x, y: 4, width: 6, height: 6, class: `ds-tbar ${cls}` });
        add("text", { x: x + 9, y: 10, class: "ds-tleg" }, label);
        x += 16 + label.length * 5.2;
      }
      const bars = trendBars(months, h);
      const ticks = trendTicks(months);
      months.forEach((m, i) => {
        const bx = L + i * step, on = st.range === "custom" && st.since === m.since;
        const g = add("g", { class: `ds-tcol${on ? " sel" : ""}`, role: "button", tabindex: 0 });
        add("title", {}, `${m.month}: ${m.sec === null ? "SEC —" : `SEC ${countLabel(m.sec, m.capped)}`}${m.cvm ? ` · CVM ${m.cvm}` : ""}${m.news ? ` · ${t("notícias", "news")} ${m.news}` : ""}`, g);
        add("rect", { x: bx, y: T0, width: step, height: h, class: "ds-thit" }, undefined, g);
        const w = Math.max(2, step - 2), b = bars[i];
        if (b.sec) add("rect", { x: bx + 1, y: T0 + h - b.sec, width: w, height: b.sec, class: "ds-tbar sec" }, undefined, g);
        if (b.local) add("rect", { x: bx + 1, y: T0 + h - b.sec - b.local, width: w, height: b.local, class: "ds-tbar local" }, undefined, g);
        const go2 = () => { if (on) st.range = prefs.range; else { st.range = "custom"; st.since = m.since; st.until = m.until; } void search(); };
        g.addEventListener("click", go2);
        g.addEventListener("keydown", (e) => { if ((e as KeyboardEvent).key === "Enter") go2(); });
      });
      for (const k of ticks) {
        add("line", { x1: L + k.i * step, x2: L + k.i * step, y1: T0 + h, y2: T0 + h + 3, class: "ds-tgrid" });
        if (k.i % 6 === ticks[0].i % 6 || k.year) add("text", { x: L + k.i * step + 1, y: H - 13, class: "ds-tax" }, k.q);
        if (k.year) add("text", { x: L + k.i * step + 1, y: H - 3, class: "ds-tax" }, k.year);
      }
      const msg = trendBusy ? t("contando por mês…", "counting by month…") : trendErr;
      return el("div", { class: "ds-trends-box" },
        el("div", { class: "ds-trends-hd" }, el("span", { class: "ds-t24" }, t("Últimos 24 meses", "Last 24 Months")), el("span", { class: "ds-ttitle", title: trend?.note ? trend.note[en() ? 1 : 0] : "" }, t("Tendências", "Trends"))),
        svg,
        msg ? el("div", { class: `ds-tmsg${trendErr && !trendBusy ? " down" : ""}`, title: msg }, msg, trendErr && !trendBusy ? el("button", { type: "button", class: "ds-fmore", onclick: () => ctl && void loadTrend(ctl) }, t("Tentar de novo", "Retry")) : null) : null);
    }

    function drawBar() {
      const rows = filtered();
      const total = data?.total ?? 0;
      const cb = el("input", { type: "checkbox", checked: showDetails, onchange: (e: Event) => { showDetails = (e.target as HTMLInputElement).checked; drawList(); } });
      const read = items.filter((i) => exOf(i)).length;
      fill(barEl,
        el("label", { class: "ds-ck" }, cb, " ", t("Mostrar detalhes", "Show Details")),
        el("span", { class: "ds-dmeta" }, loadingNow ? t("buscando…", "searching…") : data ? `${countLabel(rows.length)} ${t("de", "of")} ${countLabel(total, data.capped)} ${t("documentos", "documents")}${read ? ` · ${read} ${t("textos lidos", "texts read")}` : ""}` : ""),
        el("span", { class: "ds-sp" }),
        el("div", { class: "ds-sorts" }, ...([["rank", t("Relevância", "Top Ranked")], ["date", t("Data", "Date")], ["mentions", t("Menções", "Mentions")]] as [DsState["sort"], string][]).map(([k, label]) =>
          el("button", { type: "button", class: `ds-sbtn${st.sort === k ? " on" : ""}`, title: k === "mentions" ? t("Pelas ocorrências nos textos já lidos", "By occurrences in the texts read so far") : label, onclick: () => {
            if (st.sort === k) return;
            const server = k === "date" || st.sort === "date";
            st.sort = k;
            if (server) void search();
            else { drawBar(); drawList(); }
          } }, label))));
      const stat = (data?.status ?? []) as Status[];
      const contact = stat.find((s) => s.error && /SEC_USER_AGENT/.test(s.error)) ?? (data?.securities?.error && /SEC_USER_AGENT/.test(data.securities.error) ? ({ error: data.securities.error } as Status) : undefined);
      const bad = (data?.securities?.unresolved ?? []) as string[];
      fill(statEl,
        ...stat.filter((s) => !s.skipped).map((s) => el("span", { class: `ds-chipst${s.error ? " down" : s.stale ? " warn" : ""}`, title: [s.error, s.note, s.ingested ? `${t("obtido", "fetched")} ${dateTime(s.ingested)}` : ""].filter(Boolean).map((x) => bilingual(String(x))).join("\n") },
          `${bilingual(s.label)} ${s.error ? "✕" : `${s.approx ? "≈" : ""}${countLabel(s.total, s.capped)}`}`)),
        ...stat.filter((s) => s.error && !/SEC_USER_AGENT/.test(s.error)).map((s) => el("span", { class: "ds-err down" }, `${bilingual(s.label)}: ${bilingual(s.error!)} `, el("button", { type: "button", class: "ds-fmore", onclick: () => void search() }, t("Tentar de novo", "Retry")))),
        ...stat.filter((s) => s.note && s.id === "sec").map((s) => el("span", { class: "ds-note" }, bilingual(s.note!))),
        stat.some((s) => s.skipped) ? el("span", { class: "ds-note", title: stat.filter((s) => s.skipped).map((s) => `${bilingual(s.label)}: ${bilingual(s.skipped!)}`).join("\n") },
          t(`${stat.filter((s) => s.skipped).length} fontes fora deste filtro`, `${stat.filter((s) => s.skipped).length} sources outside this filter`)) : null,
        bad.length ? el("span", { class: "ds-err down" }, t(`Não encontrado: ${bad.join(", ")}`, `Not found: ${bad.join(", ")}`)) : null,
        contact ? needsKeyCard("edgar", "SEC EDGAR", { run: (c) => v.run(c), why: bilingual(contact.error!) }) : null);
    }

    // ---- documents
    const nodes = new Map<string, { item: DsItem; node: HTMLElement; n: number }>();
    function open(i: DsItem, at?: { block?: string; quote?: string }) {
      if (!i.url) return toast(t("Este item não tem documento ligado", "This item has no linked document"));
      if (readable(i)) return openInDocv(v, { url: i.url, title: heading(i), source: i.source, date: i.date, type: i.type, form: i.form, company: i.company, tickers: i.tickers, lang: i.lang }, { query: st.q.trim(), ...at });
      window.open(i.url, "_blank", "noopener");
    }
    const marked = (text: string) => segments(text).map((s) => (s.on ? el("mark", { class: "ds-hit" }, s.t) : s.t));
    function excerptRows(i: DsItem): (HTMLElement | null)[] {
      if (!showDetails) return [];
      const row = (label: string, body: (string | HTMLElement)[], run?: () => void) => el("div", { class: `ds-ex-row${run ? "" : " flat"}`, role: run ? "button" : null, tabindex: run ? "0" : null, onclick: run, onkeydown: run ? (e: KeyboardEvent) => { if (e.key === "Enter") run(); } : null },
        el("div", { class: "ds-ex-sp" }, label), el("div", { class: "ds-ex-txt" }, ...body));
      const anns = i.url ? (allAnnotations()[docKey(i.url)]?.items ?? []) : [];
      const annRow = st.ann && anns.length ? anns.slice(0, 3).map((a) => row(a.kind === "note" ? t("Comentário", "Comment") : t("Destaque", "Highlight"), [`“${a.quote.slice(0, 220)}”${a.text ? ` — ${a.text}` : ""}`], () => open(i, { block: a.block }))) : [];
      if (!readable(i)) return [...annRow, i.snippet ? row(i.source, marked(i.snippet), () => open(i)) : null];
      const x = ex.get(exKey(i));
      if (!x || x === "wait") return [...annRow, i.snippet ? row("", marked(i.snippet), () => open(i)) : row("", [el("span", { class: "ds-wait" }, t("lendo o documento…", "reading the document…"))])];
      if ("error" in x) return [...annRow, i.snippet ? row("", marked(i.snippet), () => open(i)) : null, row("", [el("span", { class: "down" }, x.error), " ", el("button", { type: "button", class: "ds-fmore", onclick: (e: Event) => { e.stopPropagation(); ex.delete(exKey(i)); want(i); paintDoc(i); } }, t("Tentar de novo", "Retry"))])];
      const out: (HTMLElement | null)[] = [...annRow, ...x.items.map((e) => row(e.speaker ?? (e.page ? t(`Página ${e.page}`, `Page ${e.page}`) : ""), marked(e.text), () => open(i, { block: e.id, quote: unmark(e.text).replace(/^… | …$/g, "").slice(0, 80) })))];
      if (!x.items.length) out.push(row("", [el("span", { class: "ds-wait" }, x.note ? bilingual(x.note) : st.q ? t("A busca não aparece no texto lido deste arquivo (pode estar em outro anexo).", "The search is not in the text read from this file (it may be in another exhibit).") : "—")]));
      const rest = x.total - x.items.length;
      if (rest > 0) out.push(el("button", { type: "button", class: "ds-more-ex", onclick: () => { expanded.set(i.id, 40); want(i); paintDoc(i); } }, t(`+ ${rest} ${rest > 1 ? "trechos" : "trecho"}`, `${rest} more excerpt${rest > 1 ? "s" : ""}`)));
      return out;
    }
    function docNode(i: DsItem, n: number): HTMLElement {
      const x = exOf(i);
      const go1 = () => open(i, x?.items[0] ? { block: x.items[0].id } : undefined);
      return el("article", { class: `ds-doc${i.url && readable(i) ? "" : " ext"}`, "data-id": i.id },
        el("div", { class: "ds-doc-hd", role: "button", tabindex: "0", title: i.url ? `${n}) ${unmark(i.title) || heading(i)}` : "", onclick: go1, onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") go1(); } },
          el("span", { class: "ds-doc-title" }, ...(i.provider === "sec" || i.provider === "cvm" ? [heading(i)] : marked(i.title || heading(i)))),
          el("span", { class: "ds-doc-badges" },
            fresh.has(i.id) ? el("span", { class: "ds-new" }, t("NOVO", "NEW")) : null,
            ...i.tickers.slice(0, 2).map((tk) => el("button", { type: "button", class: "ds-tk", title: t("Filtrar por este ativo", "Filter by this security"), onclick: (e: Event) => { e.stopPropagation(); if (!st.secs.includes(tk)) { st.secs = [tk]; secBox.paint(); void search(); } } }, tk.replace(/\.US$/i, " US"))),
            i.personal ? el("span", { class: "ds-badge dim", title: t("Do que você abriu ou dos seus alertas", "From what you opened or your alerts") }, i.alert ? "ALRT" : i.provider === "rep" ? "RPT" : t("aberto por você", "opened by you")) : null,
            el("span", { class: "ds-badge type" }, typeName(i.type)),
            el("span", { class: "ds-badge src" }, i.source),
            x?.pages ? el("span", { class: "ds-badge dim" }, t(`${x.pages} p.`, `${x.pages}p`)) : null,
            x?.hits ? el("span", { class: "ds-badge dim", title: t("ocorrências no texto", "occurrences in the text") }, `${x.hits}×`) : null,
            el("span", { class: "ds-doc-dt" }, i.date ? (i.date.length > 10 ? dateTime(i.date) : fmtDate(i.date)) : "—"))),
        ...(showDetails ? [el("div", { class: "ds-excerpts" }, ...excerptRows(i))] : []));
    }
    function paintDoc(i: DsItem) {
      const hit = nodes.get(i.id);
      if (!hit?.node.isConnected) return;
      const node = docNode(i, hit.n);
      hit.node.replaceWith(node);
      nodes.set(i.id, { ...hit, node });
      if (showDetails && readable(i) && !ex.has(exKey(i))) seen.observe(node);
    }
    function drawList() {
      seen.disconnect();
      nodes.clear();
      const rows = filtered();
      subEl.textContent = landing() ? t("Documentos mais recentes", "Latest Documents") : st.sort === "date" ? t("Documentos por data", "Most Recent Documents") : st.sort === "mentions" ? t("Mais menções (textos lidos)", "Most Mentions (texts read)") : t("Documentos mais relevantes", "Top Ranked Documents");
      if (error) {
        listEl.replaceChildren(el("div", { class: "err", role: "alert" }, el("strong", {}, t("Falha na busca", "Search failed")), el("div", {}, error), el("button", { type: "button", class: "btn sm primary", onclick: () => void search() }, t("Tentar de novo", "Retry"))));
        return;
      }
      if (loadingNow && !items.length) {
        listEl.replaceChildren(el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "80%" } }), el("div", { style: { width: "60%" } })),
          el("div", { class: "ds-wait" }, t("Consultando SEC EDGAR, CVM, bancos centrais, notícias…", "Asking SEC EDGAR, CVM, central banks, news…")));
        return;
      }
      const head: (HTMLElement | null)[] = [];
      if (landing() && saved.length) head.push(el("div", { class: "ds-savedrow" }, el("span", { class: "ds-note" }, t("Buscas salvas:", "Saved searches:")), ...saved.slice(0, 8).map((s) => el("button", { type: "button", class: "ds-sugbtn", onclick: () => void openSaved(s) }, s.name, s.fresh.length ? el("b", { class: "ds-new" }, ` ${s.fresh.length} ${t("novos", "new")}`) : null))));
      const gone = isCalls() ? items.filter((i) => i.check === "transcript" && exOf(i) && !exOf(i)!.transcript).length : 0;
      if (gone) head.push(el("div", { class: "ds-note" }, t(`${gone} documentos citam a teleconferência mas não são a transcrição: retirados depois de ler o texto.`, `${gone} documents quote the call but are not its transcript: removed after reading the text.`)));
      if (!rows.length) {
        listEl.replaceChildren(...head.filter((x): x is HTMLElement => !!x), el("div", { class: "empty" }, st.ann && !annotatedDocs(st.ann).length ? t("Nenhum documento anotado ainda: destaque, comente ou favorite no DOCV.", "No annotated documents yet: highlight, comment or bookmark in DOCV.")
          : isCalls() ? t("Nenhuma transcrição: só aparecem as que as empresas arquivam na SEC (8-K, 6-K, 425) ou na CVM.", "No transcripts: only those companies file with the SEC (8-K, 6-K, 425) or CVM appear.")
          : t("Nenhum documento para esta busca e estes filtros. Clique em Limpar para recomeçar.", "No documents for this search and these filters. Click Clear to start over.")));
        return;
      }
      rows.slice(0, shown).forEach((i, k) => { const node = docNode(i, k + 1); nodes.set(i.id, { item: i, node, n: k + 1 }); });
      const left = rows.length - Math.min(shown, rows.length);
      listEl.replaceChildren(...head.filter((x): x is HTMLElement => !!x), ...[...nodes.values()].map((x) => x.node),
        ...(left || data?.more ? [el("button", { type: "button", class: "ds-loadmore btn sm", disabled: loadingNow, onclick: () => void loadMore() }, loadingNow ? t("Carregando…", "Loading…") : left ? t(`Mostrar mais ${Math.min(left, prefs.rows)} de ${left}`, `Show ${Math.min(left, prefs.rows)} more of ${left}`)
          : t("Carregar a próxima página", "Load the next page"))] : []));
      if (showDetails || clientFilter() || st.sort === "mentions") for (const x of nodes.values()) if (readable(x.item) && !ex.has(exKey(x.item))) seen.observe(x.node);
    }

    function drawSug() {
      const sec = st.secs[0];
      fill(sug, el("span", { class: "ds-suglbl" }, t("Funções sugeridas:", "Suggested Functions:")),
        ...([["DOCV", t("Visualizador", "Document Viewer"), () => v.run("DOCV")], ...(st.q.trim() ? [["NSE", t("Acervo local", "Local corpus"), () => v.run(`NSE ${st.q.trim()}`)]] : []),
          ...(sec ? [["CN", t("Notícias da empresa", "Company News"), () => v.run(`${sec} CN`)], ["DOCS", t("Arquivamentos", "Filings"), () => v.run(`${sec} DOCS`)]] : []),
          ["SALT", t("Alertas", "Alerts"), () => v.run("SALT")], ["BI", t("Research", "Research"), () => v.run("BI")]] as [string, string, () => void][]).map(([code, tip, run]) =>
          el("button", { type: "button", class: "ds-sugbtn", title: tip, onclick: run }, el("b", {}, code), ` ${tip}`)));
    }

    function draw() {
      drawStrip();
      drawMentions();
      drawBar();
      drawList();
      drawSug();
      const stat = (data?.status ?? []) as Status[];
      const bad = stat.filter((s) => s.error).length, good = stat.filter((s) => !s.error && !s.skipped);
      v.setExport(resultsCsv);
      v.subtitle(nameOf(st) === t("Busca", "Search") ? "" : nameOf(st));
      v.status(error ? { source: "DS", badge: "error", badgeText: t("erro", "error") }
        : loadingNow || !data ? { source: "DS", base: t("buscando…", "searching…") }
        : { source: good.filter((s) => s.total).map((s) => bilingual(s.label)).join(" + ") || "DS", ingested: data.fetched_at, base: `${countLabel(data.total, data.capped)} ${t("documentos", "documents")} · ${rangeLabel(st.range)}`,
            badge: bad ? (good.length ? "stale" : "error") : stat.some((s) => s.stale) ? "stale" : "fresh", badgeText: bad ? t(`${bad} fonte(s) com erro`, `${bad} source(s) failed`) : undefined });
    }

    drawSug();
    void search();
    void checkSaved();
  },
});
