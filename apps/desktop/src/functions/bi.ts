// BI — Bloomberg Intelligence (reference screens #40 and #41): the crimson bar (Actions | Data Browser | Events | Chatrooms | Directory |
// Settings), the amber <Search BI Research and Data>, the taxonomy tree with the quick links, My BI and Watch/Listen boxes at the left, and
// the page at the right. "BI" is the home; "BI <industry> [page]" an industry's dashboard (Home, Data Library, Companies, Events, Deals,
// Themes, Sources & Authors, News). Every page is a command, so <Back>, HIST and saved workspaces work on it.
// Data: the worker's /api/bi/* (bi.py): public research feeds (title, link and lead only), series with computed headlines, the screener's
// companies, the calendars. Pages: bihome.ts, bidata.ts, bipages.ts, bimy.ts; reader and AI brief: bireader.ts; pure part: bi-core.ts.
import { api, post, qs } from "../api";
import { register } from "../command";
import { date, t } from "../format";
import { closeMenu, openMenu, type MenuItem } from "../menus";
import { numberKeys, tabsRow } from "../screen";
import { load as loadLocal, save as saveLocal } from "../state";
import type { ExportData, View } from "../types";
import { el, fill, toast } from "../ui";
import { clock, hasPin, HOME, NODE_PAGES, pageDef, parseTails, pathOf, seriesCmd, toCommand, treeKey, treeRows, type TaxNode, type Where } from "./bi-core";
import {
  aiNow, aiStatus, companyMenu, copy, emptyLine, errLine, errText, http, isSaved, L, loadMy, menuAt, myNow, nodeName, onMy, openUrl, optName, pinItem, pinToggle, prefs, rowKey, taxonomy, taxonomyNow, toggleSave, waitLine,
  type Episode, type PanelState, type Screen, type Selection,
} from "./bikit";
import { dataPage, keydataPage, searchPage, surveysPage } from "./bidata";
import { chartsPage, homePage } from "./bihome";
import { listenPage, myPage, pinRow, settingsPage } from "./bimy";
import { companiesPage, coveragePage, dealsPage, directoryPage, eventsPage, morePage, newsPage, pollNow, reportsPage, researchPage, themesPage } from "./bipages";
import { dock } from "./biplayer";
import { openBrief, openReader } from "./bireader";
import "./bi.css";

/** What each panel keeps while it moves between BI pages. */
const states = new Map<number, PanelState>();
const OPEN = "pbb.bi.tree";
function stateOf(id: number): PanelState {
  let s = states.get(id);
  if (!s) {
    s = { open: new Set(loadLocal<string[]>(OPEN, [])), treeTop: 0, view: "best", region: "", coverage: "", sector: "", seen: false };
    states.set(id, s);
  }
  return s;
}
const QUICK: [pt: string, en: string, w: Partial<Where>][] = [
  ["Destaques do BI: pesquisa em…", "BI Featured: Research in...", { page: "research", view: "featured" }], ["BI Surveys", "BI Surveys", { page: "surveys" }], ["Best of BI", "Best of BI", { page: "research", view: "best" }],
  ["Deep Dives", "Deep Dives", { page: "research", view: "deep" }], ["Relatórios principais (Marque)", "Marque Reports", { page: "research", view: "marque" }], ["Temas", "Theme", { page: "themes" }],
];

register({
  name: "BI",
  title: ["Bloomberg Intelligence", "Bloomberg Intelligence"],
  usage: "BI [indústria|ticker] [DATA|COMP|EVENTS|DEALS|THEMES|DIRECTORY|NEWS|KEYDATA|RESEARCH]",
  tails: ["DATA", "COMP", "EVENTS", "DEALS", "THEMES", "DIRECTORY", "NEWS", "KEYDATA", "RESEARCH", "CHARTS", "FEATURED", "BEST", "DEEP", "MARQUE", "LATEST", "SAVED", "AIRPT", "SURVEYS", "COVERAGE", "LISTEN", "SETTINGS", "MY", "MORE", "SEARCH",
    "ENERGY", "FIN", "TECH", "HC", "DISC", "STAP", "COMM", "INDU", "MAT", "RE", "UTIL", "CREDIT", "ECON", "EQS", "FICC", "ESG", "GOV"],
  help: [
    "Pesquisa e dados por indústria no leiaute do BI, com fontes públicas: 158 feeds (bancos centrais, agências, artigos acadêmicos, imprensa setorial), dos quais só título, link, lead, autores e data são guardados; cada item abre no leitor e no site do veículo. Key Data são manchetes calculadas da última mudança de cada série (SGS, FRED, Ipeadata, BLS, Yahoo e outras), com a data da observação. Cada indústria da árvore tem painel: início, biblioteca de dados (gráfico comparado, base 100, z, CALC), empresas (TradingView, com atraso), eventos, negócios (MNA), temas, fontes e autores e notícias. BI ENERGY, BI PETR4, BI BANCOS DATA abrem direto; BI sozinho é o início. Best e Featured são ordenados por tipo, recência, número de veículos e indústria; não há dado de mais lidos. My BI guarda painéis, séries e relatórios; Ajustes liga e desliga feeds. O resumo por IA usa a sua chave e manda só títulos, leads e Key Data. Não é a pesquisa paga da Bloomberg Intelligence: não há analistas, previsões nem notas ESG dela.",
    "Research and data by industry in the BI layout, from public sources: 158 feeds (central banks, agencies, academic papers, trade press), of which only title, link, lead, authors and date are stored; each item opens in the reader and on the publisher's site. Key Data are headlines computed from the latest change of each series (SGS, FRED, Ipeadata, BLS, Yahoo and others), with the observation's date. Every industry of the tree has a dashboard: home, data library (overlay chart, base 100, z, CALC), companies (TradingView, delayed), events, deals (MNA), themes, sources and authors, and news. BI ENERGY, BI PETR4, BI BANKS DATA open it directly; BI alone is the home. Best and Featured are ranked by kind, recency, number of outlets and industry; there is no most-read data. My BI keeps dashboards, series and reports; Settings switches feeds on and off. The AI brief uses your key and sends only titles, leads and Key Data. It is not Bloomberg Intelligence's paid research: none of its analysts, forecasts or ESG scores are here.",
  ],
  async render(v: View) {
    const st = stateOf(v.panelId);
    const player = dock(v); // first: a page change must not stop the sound
    const want = parseTails(v.ctx.tails);
    let exportFn: (() => ExportData) | null = null;
    let numbers: ((n: number) => boolean) | null = null;
    let refresh: (() => void) | null = null;
    let sel: Selection = null;
    let closeReader: (() => void) | null = null;
    let node: TaxNode | null = null; // the industry typed (also when its page belongs to all of BI)
    let focusId = "";                // the tree's row that takes the Tab key
    let myErr: unknown = null;

    const side = el("aside", { class: "bi-side" }), body = el("div", { class: "bi-body" }), top = el("div", { class: "bi-top" }), main = el("div", { class: "bi-main" }, top, body);
    const tree = el("div", { class: "bi-tree" }), myBox = el("div", { class: "bi-mybi" }), watch = el("div", { class: "bi-watch" });
    v.body.replaceChildren(el("div", { class: "bi-wrap" }, side, main, player.el));
    v.setExport(() => exportFn?.() ?? { name: "BI", header: [], rows: [] });
    numberKeys(v, (n) => numbers?.(n) ?? false);

    const go = (w: Partial<Where>) => { closeMenu(); v.run(toCommand({ ...HOME, ...w })); };
    const s: Screen = {
      v, where: HOME, tax: taxonomyNow()!, node: null, st,
      alive: () => !v.signal.aborted && main.isConnected,
      go,
      status: (x) => v.status(x),
      setExport: (fn) => { exportFn = fn; },
      setNumbers: (fn) => { numbers = fn; },
      setRefresh: (fn) => { refresh = fn; },
      open: (rows, i) => { closeReader?.(); closeReader = openReader(s, main, rows, i, () => { closeReader = null; }); },
      select: (x) => { sel = x; },
      play: player.play, playing: player.playing, onPlayer: player.onChange,
      brief: (ids, title) => openBrief(s, main, s.where.node || st.sector, ids, title),
    };

    // ---------------------------------------------------------------- red bar (drawn before any answer)
    const here = () => s.where.node;
    const rbtn = (label: string, run: (a: HTMLElement) => void, title = "", on = false) => el("button", { type: "button", class: `bi-rbtn${on ? " on" : ""}`, title, onclick: (e: Event) => run(e.currentTarget as HTMLElement) }, label);
    const paintRed = () => v.tool.replaceChildren(el("div", { class: "bi-redbar bi-bar", role: "toolbar" },
      el("button", { type: "button", class: "bi-rbtn", "aria-haspopup": "menu", onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, actions(), { plain: true }) }, t("Ações ▾", "Actions ▾")),
      rbtn(t("Navegador de dados", "Data Browser"), () => go({ node: here(), page: "data" }), t("Biblioteca de séries: tabelas, gráfico comparado e exportação", "Series library: tables, overlay chart and export"), s.where.page === "data"),
      rbtn(t("Eventos", "Events"), () => go({ node: here(), page: "events" }), t("Resultados, divulgações e datas da indústria", "Earnings, releases and dates of the industry"), s.where.page === "events"),
      rbtn(t("Salas de chat", "Chatrooms"), () => v.run("IB"), t("abre o IB", "opens IB")),
      rbtn(t("Diretório", "Directory"), () => go({ node: here(), page: "directory" }), t("Fontes e autores", "Sources and authors"), s.where.page === "directory"),
      rbtn(t("Ajustes", "Settings"), () => go({ page: "settings" }), t("Feeds, padrões e atualização", "Feeds, defaults and refresh"), s.where.page === "settings"),
      el("span", { class: "bi-sp" }), el("span", { class: "bi-rtitle" }, "Bloomberg Intelligence")));

    const actions = (): MenuItem[] => {
      const it = sel?.kind === "item" ? sel.rows[sel.i] : null;
      const company = sel?.kind === "company" ? sel.id : it?.tickers[0] ?? null;
      const series = sel?.kind === "series" ? sel : null;
      const node = here() || st.sector;
      const name = node ? nodeName(s, node) : "BI";
      const a = aiNow();
      return [
        { head: it ? it.publisher : company ?? series?.name ?? undefined, label: t("Abrir a seleção", "Open the selection"), disabled: !it && !company && !series,
          run: () => { if (sel?.kind === "item") s.open(sel.rows, sel.i); else if (series) v.run(seriesCmd(series.id, series.freq)); else if (company) v.run(`${company} DESC`); } },
        { label: it && isSaved(it) ? t("Remover dos salvos", "Unsave report") : t("Salvar relatório", "Save report"), disabled: !it, run: () => { if (it) void toggleSave(it).catch(() => { /* shown */ }); } },
        { label: t("Abrir no site", "Open on site"), disabled: !it || !http(it.url), run: () => openUrl(it?.url) },
        { label: t("Copiar link", "Copy link"), disabled: !it || !http(it.url), run: () => copy(it!.url, t("Link copiado", "Link copied")) },
        { label: company ? `${t("Descrição", "Description")}: ${company} DESC` : t("Descrição da empresa selecionada", "Description of the selected company"), disabled: !company, run: () => v.run(`${company} DESC`) },
        { label: company ? `${t("Novo relatório de IA", "New AI report")}: RPT ${company}` : t("Novo relatório de IA (selecione uma empresa)", "New AI report (select a company)"), disabled: !company, run: () => v.run(`RPT ${company}`) },
        { label: series ? `${t("Fixar a série", "Pin the series")}: ${series.name}` : t("Fixar a série selecionada", "Pin the selected series"), disabled: !series, run: () => { if (series) void pinToggle({ kind: "series", id: series.id }).catch(() => { /* shown */ }); } },
        a && !a.ok ? { sep: true, label: `${t("Resumo por IA", "AI brief")}: ${a.why} (ASK)`, run: () => v.run("ASK") } : { sep: true, label: `${t("Resumo por IA", "AI brief")}: ${name}`, run: () => s.brief([], name) },
        ...(node ? [{ ...pinItem({ kind: "node", id: node }), label: `${myNow() && hasPin(myNow()!.pins, { kind: "node", id: node }) ? t("Remover o painel de My BI", "Unpin the dashboard") : t("Fixar o painel em My BI", "Pin the dashboard to My BI")}: ${name}` }] : []),
        { label: t(`Criar alerta de notícias: ${name}`, `Create a news alert: ${name}`), disabled: !node, run: () => void newsAlert(node) },
        { label: t("Editar My BI", "Edit My BI"), run: () => go({ page: "my" }) },
        { sep: true, label: t("Exportar CSV", "Export CSV"), run: () => v.exportCsv?.() },
        { label: t("Copiar o comando desta página", "Copy this page's command"), run: () => copy(toCommand(s.where)) },
        { label: t("Atualizar agora", "Refresh now"), run: () => { if (refresh) refresh(); else v.reload?.(); } },
        { label: node ? t(`Coletar os feeds: ${name}`, `Poll the feeds: ${name}`) : t("Coletar todos os feeds", "Poll every feed"), run: () => void pollNow(node).then(() => setTimeout(() => refresh?.(), 2500), (e) => toast(errText(e))) },
        { label: t("Limpar filtros e voltar ao início", "Reset filters and go home"), run: () => { Object.assign(st, { view: "best", region: "", coverage: "", sector: "", seen: true }); go({}); } },
        { sep: true, label: "BloombergNEF (BNEF)", run: () => v.run("BNEF") }, { label: t("Principais notícias (TOP)", "Top News (TOP)"), run: () => v.run("TOP") },
      ];
    };
    /** A SALT rule with the industry's words (SALT reads the NEWS feed). */
    async function newsAlert(node: string) {
      try {
        const n = await api<any>(`/api/bi/node/${node}`, { signal: v.signal });
        const words = [...new Set<string>([...(n.words as string[]).map((w) => w.replace(/\*/g, "").replace(/\.\?/g, " ").replace(/,/g, " ").trim()), ...(n.words.length < 3 ? [n.node.pt, n.node.en] : [])])].filter((w) => w.length >= 3 && w.length <= 60).slice(0, 10).join(", ");
        await post("/api/salt/rules", { op: "create", rule: { kind: "news", words: words.slice(0, 300), note: `BI: ${n.node.pt}`.slice(0, 200) } });
        toast(t(`Alerta criado em SALT (lê o fluxo do NEWS): ${words}`, `Alert created in SALT (it reads the NEWS feed): ${words}`), 6000);
      } catch (e) { if ((e as any)?.name !== "AbortError") toast(errText(e)); }
    }

    paintRed();
    void aiStatus(v.signal);

    // ---------------------------------------------------------------- taxonomy and where we are
    if (!taxonomyNow()) fill(body, waitLine(t("as indústrias", "the industries")));
    try {
      s.tax = await taxonomy(v.signal);
    } catch (e) {
      if ((e as any)?.name === "AbortError" || v.signal.aborted) return;
      fill(body, errLine(e, () => (v.reload ? v.reload() : v.retail(v.ctx.tails))));
      v.status({ source: "BI", badge: "error", badgeText: t("erro", "error") });
      return;
    }
    if (v.signal.aborted) return;
    paintSide();
    let choices: TaxNode[] | null = null;
    node = s.tax.nodes.find((n) => n.id === want.query.toLowerCase()) ?? null;
    if (want.query && !node) {
      fill(body, waitLine(want.query));
      try {
        const r = await api<any>(`/api/bi/resolve?${qs({ q: want.query })}`, { signal: v.signal });
        node = r.node ? s.tax.nodes.find((n) => n.id === r.node.id) ?? null : null;
        choices = r.choices ?? [];
      } catch (e) {
        if ((e as any)?.name === "AbortError" || v.signal.aborted) return;
        fill(body, errLine(e, () => (v.reload ? v.reload() : v.retail(v.ctx.tails))));
        return;
      }
      if (v.signal.aborted) return;
    }
    if (want.query && !node) return choose(want.query, choices ?? []);
    const pd = pageDef(want.page);
    s.where = { node: node && pd.scope !== "home" ? node.id : "", page: pd.scope === "node" && !node ? "home" : want.page, view: want.view, arg: want.arg };
    s.node = s.where.node ? node : null;
    if (node) for (const p of pathOf(s.tax.nodes, node.id).slice(0, -1)) st.open.add(p.id); // the tree shows where we are
    paintRed();
    paintTree();
    paintTop();

    // ---------------------------------------------------------------- the page
    const mine = loadMy(v.signal).catch((e) => { if (e?.name !== "AbortError") myErr = e; paintMy(); });
    if (!myNow()) await mine; // the defaults of My BI
    if (v.signal.aborted) return;
    if (!st.seen) {
      const p = prefs();
      Object.assign(st, { view: p.view || "best", region: p.region || "", coverage: p.coverage || "", sector: p.node && s.tax.nodes.some((n) => n.id === p.node) ? p.node : "", seen: true });
    }
    v.subtitle([s.node ? L(s.node) : "", s.where.page === "research" ? optName(s.tax.views, s.where.view || "all") : s.where.page === "home" ? (s.node ? "" : t("Início", "Home")) : t(pd.pt, pd.en)].filter(Boolean).join(" › "));
    const build = { home: homePage, data: dataPage, companies: companiesPage, events: eventsPage, deals: dealsPage, themes: themesPage, directory: directoryPage, news: newsPage, keydata: keydataPage, research: researchPage,
      reports: reportsPage, surveys: surveysPage, coverage: coveragePage, listen: listenPage, settings: settingsPage, my: myPage, more: morePage, search: searchPage, charts: chartsPage };
    const host = el("div", { class: `bi-host p-${s.where.page}` });
    fill(body, host);
    build[s.where.page](s, host);

    // refresh while the panel is on screen
    let last = Date.now();
    const tick = setInterval(() => {
      if (document.hidden || !main.isConnected || !main.getClientRects().length || closeReader) return;
      if (Date.now() - last < (prefs().refresh_min ?? 10) * 60_000) return;
      last = Date.now();
      refresh?.();
      void loadMy(v.signal).catch(() => { /* the next tick tries again */ });
    }, 30_000);
    v.onDispose(() => clearInterval(tick));

    // ---------------------------------------------------------------- several industries match what was typed
    function choose(q: string, list: TaxNode[]) {
      const rows = list.map((n) => s.tax.nodes.find((x) => x.id === n.id) ?? n);
      v.subtitle(q);
      fill(body, el("div", { class: "bi-page" }, el("div", { class: "bi-sh" }, rows.length ? t(`"${q}" pode ser:`, `"${q}" may be:`) : t(`Nenhuma indústria, nome ou empresa do BI corresponde a "${q}".`, `No BI industry, name or company matches "${q}".`)),
        ...rows.map((n, i) => el("div", { class: "bi-row", role: "button", tabindex: "0", onclick: () => go({ node: n.id, page: want.page, view: want.view, arg: want.arg }), onkeydown: (e: KeyboardEvent) => rowKey(e, () => go({ node: n.id, page: want.page })) },
          el("span", { class: "bi-rn" }, `${i + 1})`), el("span", { class: "bi-rt" }, pathOf(s.tax.nodes, n.id).map(L).join(" › ")), el("span", {}))),
        el("div", { class: "bi-tools" }, el("button", { type: "button", class: "btn sm", onclick: () => go({ page: "search", arg: q.split(" ") }) }, t(`Buscar "${q}" na pesquisa e nos dados`, `Search research and data for "${q}"`)), el("button", { type: "button", class: "btn sm", onclick: () => go({}) }, t("Início do BI", "BI home")))));
      numbers = (n) => (rows[n - 1] ? (go({ node: rows[n - 1].id, page: want.page, view: want.view, arg: want.arg }), true) : false);
      v.status({ source: t("taxonomia do BI", "BI taxonomy"), base: t(`${rows.length} opções`, `${rows.length} choices`), badge: "fresh", badgeText: t("local", "local") });
      void loadMy(v.signal).catch((e) => { if (e?.name !== "AbortError") myErr = e; paintMy(); });
    }

    // ---------------------------------------------------------------- path and tabs of an industry
    function paintTop() {
      const w = s.where;
      if (w.page === "home" && !w.node) { top.replaceChildren(); return; }
      const sep = () => el("span", { class: "bi-crs", "aria-hidden": "true" }, "›");
      const link = (label: string, f: Partial<Where>) => el("button", { type: "button", class: "bi-lnk", onclick: () => go(f) }, label);
      const path = pathOf(s.tax.nodes, w.node);
      const c = s.node?.counts;
      const pinned = !!w.node && !!myNow() && hasPin(myNow()!.pins, { kind: "node", id: w.node });
      fill(top, el("div", { class: "bi-crumbs" }, link("BI", {}), ...path.flatMap((n) => [sep(), link(L(n), { node: n.id })]), ...(w.node ? [] : [sep(), el("b", {}, w.page === "research" ? optName(s.tax.views, w.view || "all") : t(pageDef(w.page).pt, pageDef(w.page).en))]),
        el("span", { class: "bi-sp" }),
        c ? el("span", { class: "bi-mut" }, t(`${c.items30} itens em 30 d · ${c.series} séries · ${c.peers} empresas`, `${c.items30} items in 30d · ${c.series} series · ${c.peers} companies`)) : null,
        w.node ? el("button", { type: "button", class: "btn sm", "aria-pressed": String(pinned), title: t("Fixar este painel em My BI", "Pin this dashboard to My BI"), onclick: () => void pinToggle({ kind: "node", id: w.node }).catch(() => { /* shown */ }) }, pinned ? t("★ Fixado", "★ Pinned") : t("☆ Fixar", "☆ Pin")) : null,
        w.node ? el("button", { type: "button", class: "btn sm", onclick: (e: Event) => void moreLinks(e.currentTarget as HTMLElement) }, t("Funções ▾", "Functions ▾")) : null),
      w.node ? tabsRow(NODE_PAGES.map((p) => ({ label: t(pageDef(p).pt, pageDef(p).en), on: p === w.page, run: () => go({ node: w.node, page: p }),
        disabled: (p === "data" && !c?.series) || ((p === "companies" || p === "deals") && !c?.peers) }))) : null);
    }
    async function moreLinks(a: HTMLElement) {
      try {
        const n = await api<any>(`/api/bi/node/${s.where.node}`, { signal: v.signal });
        if (a.isConnected) openMenu(a, [...(n.links as string[]).map((c): MenuItem => ({ label: c, run: () => v.run(c) })), { label: t("Key Data da indústria", "The industry's Key Data"), sep: n.links.length > 0, run: () => go({ node: s.where.node, page: "keydata" }) },
          { label: t("Pesquisa da indústria", "The industry's research"), run: () => go({ node: s.where.node, page: "research", view: "best" }) }, { label: t("Galeria de gráficos", "Chart gallery"), run: () => go({ node: s.where.node, page: "charts" }) },
          { label: t("Podcasts", "Podcasts"), run: () => go({ node: s.where.node, page: "listen" }) }, { label: t("Relatórios de IA", "AI Reports"), run: () => go({ node: s.where.node, page: "reports" }) },
          ...(n.children as TaxNode[]).map((k, i): MenuItem => ({ label: L(k), sep: !i, run: () => go({ node: k.id }) }))], { plain: true });
      } catch (e) { if ((e as any)?.name !== "AbortError") toast(errText(e)); }
    }

    // ---------------------------------------------------------------- left column
    function paintSide() {
      focusId = focusId || s.tax.nodes[0]?.id || "";
      fill(side, searchBox(), el("div", { class: "bi-treebox" }, el("div", { class: "bi-side-hd" }, t("Navegar todo o BI", "Browse All of BI")), tree), myBox, watch);
      tree.addEventListener("scroll", () => { st.treeTop = tree.scrollTop; }, { passive: true });
      paintTree();
      paintMy();
      void paintWatch();
      requestAnimationFrame(() => { tree.scrollTop = st.treeTop; });
    }
    function paintTree() {
      const rows = treeRows(s.tax.nodes, st.open);
      const cur = node?.id ?? "";
      if (!rows.some((r) => r.id === focusId)) focusId = rows[0]?.id ?? "";
      const had = tree.contains(document.activeElement);
      const toggle = (id: string) => { if (st.open.has(id)) st.open.delete(id); else st.open.add(id); saveLocal(OPEN, [...st.open]); focusId = id; paintTree(); };
      const quick = (label: string, w: Partial<Where>) => el("button", { type: "button", class: "bi-qlink", title: label, onclick: () => go(w) }, label);
      const list = el("div", { role: "tree", "aria-label": t("Indústrias do BI", "BI industries"), onkeydown: (e: KeyboardEvent) => {
        if (e.ctrlKey || e.altKey || e.metaKey) return;
        if (e.key === "ContextMenu" || (e.shiftKey && e.key === "F10")) { menuAt(e, nodeMenu(focusId)); return; }
        const act = treeKey(e.key, treeRows(s.tax.nodes, st.open), focusId);
        if (!act) return;
        e.preventDefault();
        e.stopPropagation();
        if (act.open) go({ node: act.open });
        else if (act.toggle) toggle(act.toggle);
        else if (act.focus) { focusId = act.focus; paintTree(); }
      } }, ...rows.map((r) => el("div", {
        class: `bi-tnode${r.id === cur ? " on" : ""}${r.kids ? "" : " leaf"}`, role: "treeitem", "aria-level": r.depth + 1, "aria-expanded": r.kids ? String(r.open) : undefined, "aria-selected": String(r.id === cur), tabindex: r.id === focusId ? "0" : "-1",
        style: { paddingLeft: `${4 + r.depth * 13}px` }, "data-id": r.id, title: `${L(r.node)}${r.node.counts ? `\n${t(`${r.node.counts.items30} itens em 30 dias · ${r.node.counts.series} séries · ${r.node.counts.peers} empresas`, `${r.node.counts.items30} items in 30 days · ${r.node.counts.series} series · ${r.node.counts.peers} companies`)}` : ""}`,
        onclick: () => { focusId = r.id; if (r.kids) st.open.add(r.id); go({ node: r.id }); }, onfocus: () => { focusId = r.id; }, oncontextmenu: (e: MouseEvent) => menuAt(e, nodeMenu(r.id)),
      }, el("span", { class: "bi-tcaret", onclick: r.kids ? (e: Event) => { e.stopPropagation(); toggle(r.id); } : undefined, "aria-hidden": "true" }, r.kids ? (r.open ? "▾" : "▸") : ""),
        el("span", { class: "bi-tlabel" }, L(r.node)), r.node.counts ? el("span", { class: "bi-tcnt" }, r.node.counts.items30 ? String(r.node.counts.items30) : "") : null)));
      const keep = tree.scrollTop;
      fill(tree, list, el("div", { class: "bi-quicklinks" }, ...QUICK.map(([pt, en, w]) => quick(t(pt, en), w)),
        el("div", { class: "bi-qrow" }, quick(t("Cobertura", "Coverage"), { page: "coverage" }), el("span", { class: "bi-mut" }, " | "), quick(t("Mais »", "More »"), { page: "more" }))));
      tree.scrollTop = keep;
      if (had) tree.querySelector<HTMLElement>(`[data-id="${focusId}"]`)?.focus();
    }
    function nodeMenu(id: string): MenuItem[] {
      const n = s.tax.nodes.find((x) => x.id === id);
      if (!n) return [];
      return [{ head: L(n), label: t("Abrir o painel", "Open the dashboard"), run: () => go({ node: id }) },
        ...NODE_PAGES.slice(1).filter((p) => !((p === "data" && !n.counts?.series) || ((p === "companies" || p === "deals") && !n.counts?.peers))).map((p): MenuItem => ({ label: t(pageDef(p).pt, pageDef(p).en), run: () => go({ node: id, page: p }) })),
        { ...pinItem({ kind: "node", id }), sep: true },
        { label: t("Filtrar o início por este setor", "Filter the home by this sector"), run: () => { st.sector = id; st.seen = true; go({}); } },
        ...(v.newTab ? [{ label: t("Abrir em nova aba", "Open in a new tab"), run: () => v.newTab!({ fn: "BI", tails: [id.toUpperCase()] }) }] : []),
        { label: t("Expandir tudo", "Expand all"), sep: true, run: () => { for (const x of s.tax.nodes) if (!x.leaf) st.open.add(x.id); saveLocal(OPEN, [...st.open]); paintTree(); } },
        { label: t("Recolher tudo", "Collapse all"), run: () => { st.open.clear(); saveLocal(OPEN, []); paintTree(); } }];
    }
    function paintMy() {
      const m = myNow();
      const edit = () => go({ page: "my" });
      fill(myBox, el("div", { class: "bi-side-hd" }, el("span", {}, "My BI"), el("span", { class: "bi-sp" }),
        el("button", { type: "button", class: "bi-pencil", title: t("Editar My BI", "Edit My BI"), "aria-label": t("Editar My BI", "Edit My BI"), onclick: edit }, "✎")),
        el("div", { class: "bi-mylist" }, el("button", { type: "button", class: "bi-cyanbtn", onclick: edit }, t("Selecionar painéis e dados", "Select Dashboards and Data")),
          ...(m ? m.pins.map((p) => pinRow(s, p)) : myErr ? [errLine(myErr, () => { myErr = null; paintMy(); void loadMy(v.signal).catch((e) => { myErr = e; paintMy(); }); })] : []),
          m?.saved.length ? el("button", { type: "button", class: "bi-cyanbtn", onclick: () => go({ page: "research", view: "saved" }) }, t(`Relatórios salvos (${m.saved.length})`, `Saved reports (${m.saved.length})`)) : null));
    }
    onMy(v, () => { if (s.alive()) { paintMy(); if (s.where !== HOME) paintTop(); } });

    /** The latest episode: BI's own public podcast on the home, the industry's shows on a dashboard. */
    async function paintWatch() {
      const head = el("div", { class: "bi-side-hd" }, t("Assistir/Ouvir o BI", "Watch/Listen to BI"));
      const label = (text: string) => el("button", { type: "button", class: "bi-podlbl", title: t("Todos os programas", "All shows"), onclick: () => go({ node: here(), page: "listen" }) }, text);
      const tile = (...kids: (HTMLElement | null)[]) => el("div", { class: "bi-promo" }, ...kids);
      fill(watch, head, label("Podcasts"), tile(el("div", { class: "bi-promo-sub" }, t("Carregando…", "Loading…"))));
      try {
        const d = await api<any>("/api/bi/podcasts?show=bi_ficc&limit=1", { signal: v.signal, timeoutMs: 45_000 });
        const e: Episode | undefined = d.episodes?.[0];
        if (!s.alive()) return;
        if (!e) { const why = Object.values(d.errors ?? {})[0]; fill(watch, head, label("Podcasts"), why ? errLine(new Error(String(why)), () => void paintWatch()) : emptyLine(t("Nenhum episódio.", "No episode."))); return; }
        const draw = () => fill(watch, head, label(`${e.show_name} (Podcast)`), el("button", { type: "button", class: "bi-promo", title: `${e.title}\n${e.show_name} · ${e.host}${e.published_at ? ` · ${date(e.published_at)}` : ""}\n${t("Clique para ouvir aqui", "Click to listen here")}`, onclick: () => player.play(e) },
          el("div", { class: "bi-promo-sub" }, e.host.replace(" ", "\n")), el("div", { class: "bi-promo-main" }, e.show_name, " ", player.playing() === e.url ? "❚❚" : "▶"), el("div", { class: "bi-promo-ep" }, e.title), el("div", { class: "bi-promo-len" }, [e.published_at ? date(e.published_at) : "", e.duration_s ? clock(e.duration_s) : ""].filter(Boolean).join(" · "))));
        draw();
        player.onChange(() => { if (s.alive()) draw(); });
      } catch (e: any) { if (e?.name !== "AbortError" && s.alive()) fill(watch, head, label("Podcasts"), errLine(e, () => void paintWatch())); }
    }

    /** The search field and its suggestions, grouped Industries / Data / Companies / Research. */
    function searchBox(): HTMLElement {
      const input = el("input", { class: "bi-search", placeholder: t("<Buscar pesquisa e dados do BI>", "<Search BI Research and Data>"), spellcheck: "false", autocomplete: "off", role: "combobox", "aria-expanded": "false", "aria-label": t("Buscar pesquisa e dados do BI", "Search BI research and data") }) as HTMLInputElement;
      const pop = el("div", { class: "bi-sug", role: "listbox", hidden: true });
      const box = el("div", { class: "bi-searchb" }, input, pop);
      let timer: ReturnType<typeof setTimeout> | null = null, token = 0, at = -1;
      v.onDispose(() => { if (timer) clearTimeout(timer); });
      const shut = () => { pop.hidden = true; at = -1; input.setAttribute("aria-expanded", "false"); };
      const hits = () => [...pop.querySelectorAll<HTMLElement>(".bi-hit")];
      const mark = (i: number) => { const h = hits(); at = h.length ? (i + h.length) % h.length : -1; h.forEach((x, k) => x.classList.toggle("sel", k === at)); h[at]?.scrollIntoView({ block: "nearest" }); };
      const full = () => { const q = input.value.trim(); if (q) go({ page: "search", arg: q.split(/\s+/) }); };
      const hit = (label: string, extra: string, run: () => void, menu?: () => MenuItem[]) => el("div", { class: "bi-hit", role: "option", title: label, onmousedown: (e: MouseEvent) => { if (e.button === 0) { e.preventDefault(); shut(); run(); } }, oncontextmenu: menu ? (e: MouseEvent) => menuAt(e, menu()) : undefined },
        el("span", { class: "bi-hitl" }, label), el("span", { class: "bi-mut" }, extra));
      const run = async () => {
        const q = input.value.trim(), my = ++token;
        if (q.length < 2) return shut();
        try {
          const d = await api<any>(`/api/bi/search?${qs({ q, limit: 6 })}`, { signal: v.signal });
          if (!s.alive() || my !== token || document.activeElement !== input) return;
          const group = (title: string, kids: HTMLElement[]) => (kids.length ? [el("div", { class: "bi-sugh" }, title), ...kids] : []);
          fill(pop,
            ...group(t("Indústrias", "Industries"), d.nodes.map((n: any) => hit(L(n), n.id.toUpperCase(), () => go({ node: n.id })))),
            ...group(t("Dados", "Data"), d.series.map((x: any) => hit(t(x.label, x.label_en), x.id, () => v.run(seriesCmd(x.id))))),
            ...group(t("Empresas", "Companies"), d.companies.map((c: any) => hit(`${c.id} ${c.name ?? ""}`, nodeName(s, c.node), () => v.run(`${c.id} DESC`), () => companyMenu(s, c.id, c.name ?? "")))),
            ...group(t("Pesquisa", "Research"), d.research.map((r: any, i: number) => hit(r.title, r.code, () => s.open(d.research, i)))),
            hit(t(`Ver tudo para "${q}" (${d.research_total ?? 0} itens)`, `See everything for "${q}" (${d.research_total ?? 0} items)`), "Enter", full));
          pop.hidden = false;
          at = -1;
          input.setAttribute("aria-expanded", "true");
        } catch (e: any) { if (e?.name !== "AbortError" && s.alive() && my === token) { fill(pop, errLine(e, () => void run())); pop.hidden = false; } }
      };
      input.addEventListener("input", () => { if (timer) clearTimeout(timer); timer = setTimeout(() => void run(), 250); });
      input.addEventListener("keydown", (e) => {
        e.stopPropagation();
        if (e.key === "ArrowDown" || e.key === "ArrowUp") { if (!pop.hidden) { e.preventDefault(); mark(at + (e.key === "ArrowDown" ? 1 : at < 0 ? 0 : -1)); } }
        else if (e.key === "Enter") { const h = !pop.hidden && at >= 0 ? hits()[at] : null; if (h) h.dispatchEvent(new MouseEvent("mousedown", { button: 0, bubbles: false, cancelable: true })); else full(); }
        else if (e.key === "Escape") { if (pop.hidden) { input.value = ""; input.blur(); } else shut(); e.preventDefault(); }
      });
      input.addEventListener("blur", () => setTimeout(() => { if (!pop.contains(document.activeElement)) shut(); }, 120));
      input.addEventListener("focus", () => { if (input.value.trim().length >= 2) void run(); });
      return box;
    }
  },
});
