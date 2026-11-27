// BI's home (reference #40): Featured Research and the Spotlight chart, the four amber drop-downs, then Key Data and the research of
// the view in one scrolling list, numbered through ("<n> <GO>"). An industry's Home tab is the same page for its node.
import { api, qs } from "../api";
import { refreshAfter } from "../refresh";
import { dateTime, t } from "../format";
import { type MenuItem } from "../menus";
import { settings } from "../state";
import { el, fill } from "../ui";
import { figure } from "./bichart";
import { childMap, collecting, feedStatus, obsDate, pathOf, seriesCmd, type Item, type KD, type Meta } from "./bi-core";
import { drop, emptyLine, errLine, errText, itemRow, itemsExport, L, lang, load, menuAt, nodeName, onMy, optName, prefs, rowKey, secHead, seriesMenu, translate, waitLine, type Screen } from "./bikit";
import { rowTime } from "./bnef-core";

export interface Spot {
  node: string; title: string; title_en: string; kind: "line" | "bar" | "stacked"; x: string[]; series: { id: string; name: string; name_en: string; values: (number | null)[] }[];
  unit: string; unit_en: string; source: string; asof: string; cmd: string; stale: boolean; ingested_at: string; note?: any; error?: string; why?: { z: number | null; candidates: number };
}
export interface Report { id: string; title: string; security: string; status: string; created: string; updated: string; sections: number; cost?: number }
interface Home { featured: Item[]; keydata: KD[]; best: Item[]; spotlight: Spot | null; spotlight_error: string | null; meta: Meta }

export const researchLang = () => prefs().lang || lang();
export const kdText = (r: KD) => t(r.headline_pt ?? r.name, r.headline_en ?? r.name_en);
export const kdName = (r: { name: string; name_en: string }) => t(r.name, r.name_en);

/** One Key Data row: the automatic headline and the observation's date. */
export function kdRow(s: Screen, r: KD, n: number): HTMLElement {
  const sel = () => s.select({ kind: "series", id: r.id, name: kdName(r), freq: r.freq });
  const run = () => { sel(); s.v.run(seriesCmd(r.id, r.freq)); };
  const menu = () => seriesMenu(s, { id: r.id, name: kdName(r), freq: r.freq, node: r.node });
  return el("div", {
    class: "bi-row", role: "button", tabindex: "0", "data-key": r.id, onclick: run, onfocus: sel,
    onkeydown: (e: KeyboardEvent) => rowKey(e, run, () => { sel(); return menu(); }),
    oncontextmenu: (e: MouseEvent) => { sel(); menuAt(e, menu()); },
    title: [kdText(r), `${r.id} · ${r.src ?? "—"}`, `${t("observação", "observation")} ${obsDate(r.date, "D", lang())}${r.partial ? t(" (pregão em andamento)", " (session still open)") : ""} · ${t("anterior", "previous")} ${obsDate(r.prev_date, "D", lang())}`,
            r.z !== null ? `z ${r.z}` : "", r.ingested_at ? `${t("lido", "read")} ${dateTime(r.ingested_at)}` : ""].filter(Boolean).join("\n"),
  }, el("span", { class: "bi-rn" }, `${n})`), el("span", { class: "bi-rt" }, kdText(r), r.stale ? el("span", { class: "bi-tag" }, ` ${t("cópia antiga", "stale")}`) : null),
    el("span", { class: "bi-rtime" }, obsDate(r.date, r.freq, lang())));
}

export function reportRow(s: Screen, r: Report, n: number): HTMLElement {
  const run = () => s.v.run(`RPT ${r.id}`);
  const menu = (): MenuItem[] => [{ label: t("Abrir o relatório", "Open the report"), run }, { label: `${r.security} DESC`, run: () => s.v.run(`${r.security} DESC`) }];
  return el("div", { class: "bi-row", role: "button", tabindex: "0", onclick: run, title: `${r.title || r.security}\n${r.security} · ${r.status} · ${t(`${r.sections} seções`, `${r.sections} sections`)}`,
    onkeydown: (e: KeyboardEvent) => rowKey(e, run, menu), oncontextmenu: (e: MouseEvent) => menuAt(e, menu()) },
    el("span", { class: "bi-rn" }, `${n})`), el("span", { class: "bi-rt" }, el("span", { class: "bi-ai" }, t("IA", "AI")), ` ${r.title || r.security}`), el("span", { class: "bi-rtime" }, rowTime(r.updated || r.created, new Date(), settings.tz)));
}

/** The Spotlight: title, chart and source; a click opens the data. */
export function spotBox(s: Screen, sp: Spot, height = 118): HTMLElement {
  const ids = sp.series.map((x) => x.id);
  const run = () => (ids.length === 1 ? s.v.run(seriesCmd(ids[0])) : s.go({ node: sp.node, page: "data", arg: ids }));
  const menu = (): MenuItem[] => [
    { label: t("Gráfico na biblioteca de dados", "Chart in the data library"), run: () => s.go({ node: sp.node, page: "data", arg: ids }) },
    ...sp.series.map((x): MenuItem => ({ label: `SERIES ${t(x.name, x.name_en)}`, run: () => s.v.run(seriesCmd(x.id)) })),
    { label: `${t("Painel", "Dashboard")}: ${nodeName(s, sp.node)}`, sep: true, run: () => s.go({ node: sp.node, page: "home" }) },
  ];
  return el("div", { class: "bi-spotb", role: "button", tabindex: "0", onclick: run, onkeydown: (e: KeyboardEvent) => rowKey(e, run, menu), oncontextmenu: (e: MouseEvent) => menuAt(e, menu()),
    title: [t(sp.title, sp.title_en), `${nodeName(s, sp.node)} · ${sp.source}`, sp.why?.z ? t(`escolhido pela maior variação recente (z ${sp.why.z.toFixed(1)}) entre ${sp.why.candidates} gráficos`, `picked for the largest recent move (z ${sp.why.z.toFixed(1)}) among ${sp.why.candidates} charts`) : "",
            sp.stale ? t("cópia antiga", "stale copy") : "", sp.error ?? ""].filter(Boolean).join("\n") },
    el("div", { class: "bi-spot-t" }, t(sp.title, sp.title_en)),
    figure(s.v, { kind: sp.kind, x: sp.x, series: sp.series.map((x) => ({ name: t(x.name, x.name_en), values: x.values })), unit: t(sp.unit, sp.unit_en), freq: "M", height,
      foot: `${t("Fonte", "Source")}: ${sp.source} · ${t("até", "to")} ${obsDate(sp.asof, "M", lang())}${sp.stale ? t(" · cópia antiga", " · stale copy") : ""}` }));
}

/** The options of a drop-down with the number of items of each. */
const counted = (all: string, opts: { id: string; pt: string; en: string }[], counts: Record<string, number> | undefined, cur: string, set: (x: string) => void): MenuItem[] => [
  { label: all, checked: !cur, run: () => set("") },
  ...opts.map((o): MenuItem => ({ label: counts ? `${L(o)} (${counts[o.id] ?? 0})` : L(o), checked: cur === o.id, run: () => set(o.id) }))];

export function homePage(s: Screen, host: HTMLElement) {
  const st = s.st, fixed = s.where.node;
  const node = () => fixed || st.sector;
  let home: Home | null = null, homeErr: unknown = null;
  let rows: Item[] | null = null, rowsErr: unknown = null, total = 0, facets: any = null;
  let spot: Spot | null | undefined;
  let spotMsg: string | null = null;
  let reports: Report[] | null = null;
  let peers: Set<string> | null = null;

  const feat = el("div", { class: "bi-feat" }), spotHost = el("div", { class: "bi-spot" }), bar = el("div", { class: "bi-fbar" });
  const kdHost = el("div", {}), bestHost = el("div", {}), rptHost = el("div", {});
  const list = el("div", { class: "bi-list" }, kdHost, bestHost, rptHost);
  fill(host, el("div", { class: "bi-home" }, el("div", { class: "bi-topsplit" }, feat, spotHost), bar, list));

  const viewName = () => (st.view === "ai" ? t("Relatórios de IA", "AI Reports") : optName(s.tax.views, st.view));
  const shown = () => { // what is on screen, in the order of its numbers
    const f = home?.featured ?? [], k = (home?.keydata ?? []).slice(0, 5), r = st.view === "ai" || fixed ? mine() : [];
    // "Best of" leaves out what Featured already shows (the same story twice in one screen)
    const seen = new Set(f.flatMap((x) => [x.key, x.url].filter(Boolean)));
    const b = st.view === "ai" ? [] : (rows ?? []).filter((x) => !seen.has(x.key) && !(x.url && seen.has(x.url)));
    return { f, k, b, r };
  };
  const mine = () => (reports ?? []).filter((r) => !node() || !peers || peers.has(r.security) || peers.has(`${r.security}.US`));

  function paint() {
    const { f, k, b, r } = shown();
    let n = 1;
    const more = (w: string) => () => s.go({ node: node(), page: "research", view: w });
    fill(feat, secHead(t("Pesquisa em destaque", "Featured Research")),
      ...(homeErr ? [errLine(homeErr, reload)] : !home ? [waitLine(t("a pesquisa", "research"))]
        : f.length ? f.map((_, i) => itemRow(s, f, i, n++, { time: false }))
          : [emptyLine(collecting(home.meta) ? `${L(home.meta.status)}…` : t("Nenhum item nestes filtros nos últimos 10 dias.", "No item for these filters in the last 10 days."))]));
    const kmeta = home?.meta.keydata;
    fill(kdHost, secHead("Key Data", () => s.go({ node: node(), page: "keydata" })),
      ...(homeErr ? [errLine(homeErr, reload)] : !home ? [waitLine("Key Data")] : k.length ? k.map((x) => kdRow(s, x, n++))
        : [emptyLine(!kmeta?.total ? t("Esta indústria não tem séries na biblioteca.", "This industry has no series in the library.")
          : kmeta.updating || kmeta.have < kmeta.total ? t(`Lendo as séries (${kmeta.have} de ${kmeta.total})…`, `Reading the series (${kmeta.have} of ${kmeta.total})…`)
            : t("Nenhuma série com dado novo.", "No series with a new observation."))]));
    const title = st.view === "best" ? t("Best of BI: pesquisa", "Best of BI Research") : st.view === "ai" ? viewName() : t(`${viewName()}: pesquisa`, `${viewName()} Research`);
    if (st.view === "ai") fill(bestHost, secHead(title, () => s.go({ node: node(), page: "reports" })),
      ...(reports === null ? [waitLine()] : r.length ? r.map((x) => reportRow(s, x, n++))
        : [emptyLine(t("Nenhum relatório de IA guardado para este filtro. RPT <ativo> cria um.", "No AI report stored for this filter. RPT <security> creates one."))]));
    else fill(bestHost, secHead(title, st.view === "saved" ? () => s.go({ node: "", page: "research", view: "saved" }) : more(st.view)),
      ...(rowsErr ? [errLine(rowsErr, () => loadList(false))] : rows === null ? [waitLine(t("a lista", "the list"))]
        : b.length ? b.map((_, i) => itemRow(s, b, i, n++))
          : [emptyLine(st.view === "saved" ? t("Nenhum relatório salvo. Use Ações ▸ Salvar relatório ou o botão direito.", "No saved report. Use Actions ▸ Save report or the right button.")
            : t("Nenhum item com estes filtros.", "No item matches these filters."))]),
      rows && total > b.length && b.length ? el("button", { type: "button", class: "bi-more bi-rest", onclick: more(st.view) }, t(`mais ${total - b.length} »`, `${total - b.length} more »`)) : null);
    fill(rptHost, ...(fixed && st.view !== "ai" && r.length ? [secHead(t("Relatórios de IA das empresas", "AI reports on its companies"), () => s.go({ node: fixed, page: "reports" })), ...r.slice(0, 5).map((x) => reportRow(s, x, n++))] : []));
  }

  function paintSpot() {
    const head = el("div", { class: "bi-sh bi-spoth" }, el("span", {}, "Spotlight | "), el("button", { type: "button", class: "bi-more", onclick: () => s.go({ node: node(), page: "charts" }) }, t("Mais »", "More »")));
    fill(spotHost, head, spot ? spotBox(s, spot) : spotMsg ? emptyLine(spotMsg) : waitLine(t("o gráfico", "the chart")));
  }
  let spotToken = 0;
  async function loadSpot() {
    const my = ++spotToken;
    spot = undefined;
    spotMsg = null;
    paintSpot();
    try {
      const d = await api<any>(`/api/bi/spotlight?${qs({ node: node() })}`, { signal: s.v.signal, timeoutMs: 90_000 });
      if (!s.alive() || my !== spotToken) return;
      if (d && d.x) spot = d;
      else spotMsg = t("Esta indústria não tem gráfico em destaque. Veja a galeria em Mais ».", "This industry has no spotlight chart. See the gallery under More ».");
      paintSpot();
    } catch (e: any) {
      if (e?.name === "AbortError" || !s.alive() || my !== spotToken) return;
      fill(spotHost, secHead("Spotlight", () => s.go({ node: node(), page: "charts" })), errLine(e, () => void loadSpot()));
    }
  }

  // ---------------------------------------------------------------- loads
  let homeToken = 0, listToken = 0, polls = 40;
  let stopRefresh: (() => void) | undefined;
  async function loadHome(quiet: boolean) {
    const my = ++homeToken;
    stopRefresh?.();
    if (!quiet) { home = null; homeErr = null; paint(); }
    try {
      const d = await api<Home>(`/api/bi/home?${qs({ node: node(), region: st.region, coverage: st.coverage, lang: researchLang() })}`, { signal: s.v.signal });
      if (!s.alive() || my !== homeToken) return;
      home = d;
      homeErr = null;
      paint();
      if (d.spotlight) { if (spot?.title !== d.spotlight.title || spot?.ingested_at !== d.spotlight.ingested_at) { spotToken++; spot = d.spotlight; paintSpot(); } }
      else if (spot === undefined && !spotMsg) void loadSpot();
      const used = [...new Set([...d.featured, ...d.best].map((x) => x.publisher))];
      s.status({ ...feedStatus(d.meta, lang(), used), base: [nodeName(s, node()) || t("todas as indústrias", "all industries"), d.meta.keydata?.failed ? t(`${d.meta.keydata.failed} séries com erro`, `${d.meta.keydata.failed} series failing`) : ""].filter(Boolean).join(" · ") });
      translate(s, d.featured, paint);
      if (collecting(d.meta) && polls-- > 0) stopRefresh = refreshAfter(s.v.every, 5000, async () => {
        if (!s.alive()) return;
        await Promise.all([loadHome(true), d.meta.status?.state !== "ready" ? loadList(true) : undefined]);
      });
    } catch (e: any) {
      if (e?.name === "AbortError" || !s.alive() || my !== homeToken) return;
      if (quiet && home) { s.status({ source: "BI", base: String(e?.message ?? e), badge: "error", badgeText: t("atualização falhou", "refresh failed") }); return; }
      homeErr = e;
      paint();
      if (spot === undefined && !spotMsg) void loadSpot();
      s.status({ source: t("feeds públicos", "public feeds"), badge: "error", badgeText: t("erro", "error") });
    }
  }
  async function loadList(quiet: boolean) {
    const my = ++listToken;
    if (st.view === "ai") return void loadReports();
    if (!quiet) { rows = null; rowsErr = null; paint(); }
    try {
      const q = st.view === "saved" ? { view: "saved", limit: 60 } : { view: st.view, node: node(), region: st.region, coverage: st.coverage, limit: 40, lang: researchLang() };
      const d = await api<any>(`/api/bi/research?${qs(q)}`, { signal: s.v.signal });
      if (!s.alive() || my !== listToken) return;
      rows = d.items;
      total = d.total;
      rowsErr = null;
      if (d.facets) facets = d.facets;
      paint();
      translate(s, d.items, paint);
    } catch (e: any) {
      if (e?.name === "AbortError" || !s.alive() || my !== listToken || (quiet && rows)) return;
      rowsErr = e;
      paint();
    }
  }
  async function loadReports() {
    try {
      const [d, n] = await Promise.all([api<{ items: Report[] }>("/api/ai/report", { signal: s.v.signal }),
        node() && !peers ? api<any>(`/api/bi/node/${node()}`, { signal: s.v.signal }) : Promise.resolve(null)]);
      if (!s.alive()) return;
      if (n) peers = new Set([...n.peers.br, ...n.peers.us]);
      reports = d.items ?? [];
      paint();
    } catch (e: any) {
      if (e?.name === "AbortError" || !s.alive() || st.view !== "ai") return;
      fill(bestHost, secHead(viewName()), errLine(e, () => void loadReports()));
    }
  }
  function reload() { void loadHome(false); void loadList(false); }

  // ---------------------------------------------------------------- the amber drop-downs
  const ensureFacets = async () => {
    if (facets) return;
    try { facets = (await api<any>(`/api/bi/research?${qs({ view: st.view === "saved" || st.view === "ai" ? "all" : st.view, node: node(), region: st.region, coverage: st.coverage, limit: 1 })}`, { signal: s.v.signal })).facets; } catch { /* the options still open, without counts */ }
  };
  const refilter = () => { facets = null; peers = null; spot = undefined; spotMsg = null; spotToken++; paintBar(); paintSpot(); reload(); };
  function paintBar() {
    const sectorOpts = (): MenuItem[] => {
      const go = (id: string) => { if (fixed) s.go({ node: id, page: "home" }); else { st.sector = id; refilter(); } };
      const by = (ids: string[]) => ids.map((id) => s.tax.nodes.find((x) => x.id === id)!).filter(Boolean);
      const kids = childMap(s.tax.nodes);
      const here = fixed ? [...pathOf(s.tax.nodes, fixed).slice(0, -1), ...(kids.get(fixed) ?? kids.get(s.node?.parent ?? "") ?? [])] : by(s.tax.sectors);
      return [{ label: t("Todos os setores", "All Sectors"), checked: !node(), run: () => go("") },
        ...here.map((n): MenuItem => ({ label: facets?.nodes && !fixed ? `${L(n)} (${facets.nodes[n.id] ?? 0})` : L(n), checked: n.id === node(), run: () => go(n.id) }))];
    };
    fill(bar,
      drop(viewName(), () => [...s.tax.views.map((x): MenuItem => ({ label: L(x), checked: st.view === x.id, run: () => { st.view = x.id; facets = null; paintBar(); void loadList(false); } })),
        { label: t("Relatórios de IA", "AI Reports"), checked: st.view === "ai", run: () => { st.view = "ai"; paintBar(); paint(); void loadReports(); } }], t("Visão", "View")),
      drop(st.region ? optName(s.tax.regions, st.region) : t("Todas as regiões", "All Regions"), async () => { await ensureFacets(); return counted(t("Todas as regiões", "All Regions"), s.tax.regions, facets?.regions, st.region, (x) => { st.region = x; refilter(); }); }, t("Região", "Region")),
      drop(st.coverage ? optName(s.tax.coverages, st.coverage) : t("Todas as coberturas", "All Coverages"), async () => { await ensureFacets(); return counted(t("Todas as coberturas", "All Coverages"), s.tax.coverages, facets?.coverages, st.coverage, (x) => { st.coverage = x; refilter(); }); }, t("Cobertura", "Coverage")),
      drop(node() ? nodeName(s, node()) : t("Todos os setores", "All Sectors"), async () => { await ensureFacets(); return sectorOpts(); }, t("Setor", "Sector")));
  }

  s.setNumbers((n) => {
    const { f, k, b, r } = shown();
    let i = n - 1;
    if (f[i]) { s.open(f, i); return true; }
    i -= f.length;
    if (k[i]) { s.v.run(seriesCmd(k[i].id, k[i].freq)); return true; }
    i -= k.length;
    if (b[i]) { s.open(b, i); return true; }
    i -= b.length;
    if (r[i]) { s.v.run(`RPT ${r[i].id}`); return true; }
    return false;
  });
  s.setExport(() => {
    const { f, b, k } = shown();
    const keys = new Set(f.map((x) => x.key));
    const e = itemsExport(s, `BI_${node() || "home"}`, [...f, ...b.filter((x) => !keys.has(x.key))]);
    const pad = (xs: (string | number | null)[]) => [...xs, ...new Array(Math.max(0, e.header.length - xs.length)).fill("")];
    return { ...e, rows: [...k.map((x) => pad([x.date, x.src, "Key Data", kdText(x), x.id, "", "", nodeName(s, x.node)])), ...e.rows] };
  });
  s.setRefresh(async () => { polls = 40; await Promise.all([loadHome(true), loadList(true)]); });
  onMy(s.v, () => { if (!s.alive()) return; if (st.view === "saved") void loadList(true); else if (home || rows) paint(); });
  paintBar();
  paint();
  paintSpot();
  reload();
  if (fixed && st.view !== "ai") void loadReports();
}

// ------------------------------------------------------------------ gallery of charts ("Spotlight | More »")

export function chartsPage(s: Screen, host: HTMLElement) {
  const { node } = s.where;
  const spotHost = el("div", { class: "bi-galspot" }), grid = el("div", {});
  fill(host, el("div", { class: "bi-page" }, secHead(t(`Galeria de gráficos: ${nodeName(s, node) || "BI"}`, `Chart gallery: ${nodeName(s, node) || "BI"}`), () => s.go({ node, page: "data" }), t("Ver em tabela »", "As a table »")), spotHost, grid));
  load<any>(s, spotHost, `/api/bi/spotlight?${qs({ node })}`, t("o destaque", "the spotlight"), (d) => fill(spotHost, d?.x ? spotBox(s, d, 180) : null), { timeoutMs: 90_000, side: true });
  const quiet = load<any>(s, grid, `/api/bi/library?${qs({ node, view: "charts" })}`, t("as séries", "the series"), (d) => {
    const flat: any[] = d.groups.flatMap((g: any) => g.series);
    const ok = flat.filter((x) => x.hist?.length > 1);
    let n = 0;
    fill(grid, el("div", { class: "bi-note" }, t(`${ok.length} de ${d.total} séries com dados`, `${ok.length} of ${d.total} series with data`), d.pending?.length ? t(` · lendo ${d.pending.length}…`, ` · reading ${d.pending.length}…`) : ""),
      ...d.groups.map((g: any) => {
        const cards = g.series.filter((x: any) => x.hist?.length > 1);
        const errs = g.series.filter((x: any) => x.error && !x.hist?.length);
        return el("section", {}, secHead(L(g), () => s.go({ node: g.node, page: "home" }), t("Painel »", "Dashboard »")),
          el("div", { class: "bi-gal" }, ...cards.map((x: any) => {
            const no = ++n;
            const menu = () => seriesMenu(s, { id: x.id, name: t(x.pt, x.en), freq: x.freq, node: g.node });
            const run = () => s.v.run(seriesCmd(x.id, x.freq));
            return el("div", { class: "bi-card", role: "button", tabindex: "0", onclick: run, onkeydown: (e: KeyboardEvent) => rowKey(e, run, menu), oncontextmenu: (e: MouseEvent) => menuAt(e, menu()), title: `${x.id}\n${x.src ?? ""}` },
              el("div", { class: "bi-cardt" }, el("span", { class: "bi-rn" }, `${no})`), ` ${t(x.pt, x.en)}`),
              figure(s.v, { kind: "line", x: x.hist.map((p: any) => p[0]), series: [{ name: t(x.pt, x.en), values: x.hist.map((p: any) => p[1]) }], unit: t(x.unit, x.unit_en), freq: x.freq, height: 92, foot: `${x.src ?? "—"} · ${obsDate(x.date, x.freq, lang())}` }));
          })), ...errs.map((x: any) => el("div", { class: "bi-err" }, `${t(x.pt, x.en)}: ${errText(x.error)}`)));
      }));
    s.setNumbers((k) => (ok[k - 1] ? (s.v.run(seriesCmd(ok[k - 1].id, ok[k - 1].freq)), true) : false));
    s.setExport(() => ({ name: `BI_charts_${node || "all"}`, header: ["id", t("série", "series"), t("data", "date"), t("valor", "value"), t("fonte", "source")], rows: ok.flatMap((x: any) => x.hist.map((p: any) => [x.id, t(x.pt, x.en), p[0], p[1], x.src])) }));
    s.status({ source: [...new Set(ok.map((x: any) => x.src).filter(Boolean))].slice(0, 5).join(", ") || "BI", ingested: ok.map((x: any) => x.ingested_at).sort().pop() ?? null, base: t(`${ok.length} gráficos`, `${ok.length} charts`),
      badge: d.pending?.length ? "stale" : "fresh", badgeText: d.pending?.length ? t(`lendo ${d.pending.length}`, `reading ${d.pending.length}`) : t("atual", "fresh") });
  }, { again: (d) => d.pending?.length > 0 });
  s.setRefresh(quiet);
}
