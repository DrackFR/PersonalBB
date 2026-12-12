// BI's other pages: the research list, and an industry's companies, events, deals, themes, sources and authors, news and AI reports; and
// for all of BI the coverage matrix and the list of collections.
import { api, post, qs } from "../api";
import { refreshAfter } from "../refresh";
import { big, bilingual, date, dateTime, num, t } from "../format";
import type { MenuItem } from "../menus";
import { settings } from "../state";
import { el, fill, sparkline, table, tableExport, toast, type Col } from "../ui";
import { argsOf, change, dayLabel, dealMatch, feedStatus, figure as fig, moveClass, obsDate, parseArgs, seriesCmd, wordTest, type Deal, type Item, type LibRow, type Meta, type ResearchArgs } from "./bi-core";
import {
  companyMenu, copy, drop, emptyLine, errLine, errText, http, itemRow, itemsExport, L, lang, load, menuAt, nodeName, note, onMy, openUrl, optName, pinToggle, rowKey, secHead, seg, seriesMenu, srcLine, translate, waitLine, type Screen,
} from "./bikit";
import { libName } from "./bidata";
import { reportRow, researchLang, type Report } from "./bihome";
import { canView, openDoc } from "./docview";
import { newsPrefs } from "./newsai";
import { openStory } from "./storyreader";

const failed = (s: Screen, e: unknown) => s.status({ source: "BI", base: errText(e), badge: "error", badgeText: t("erro", "error") });
const statusOf = (s: Screen, meta: Meta, base: string, used: string[] = []) => s.status({ ...feedStatus(meta, lang(), used), base });

// ------------------------------------------------------------------ research list

export function researchPage(s: Screen, host: HTMLElement) {
  const { node } = s.where;
  const a: ResearchArgs = parseArgs(s.where.arg);
  const own = s.where.arg.length > 0; // a feed, author, theme… asked for: the home's region and coverage would hide its items
  const st = { view: s.where.view || "all", region: a.region ?? (own ? "" : s.st.region), coverage: a.coverage ?? (own ? "" : s.st.coverage), kind: a.kind ?? "", days: a.days ?? "", q: a.q ?? "" };
  if (st.view === "saved") { st.region = ""; st.coverage = ""; }
  const SIZE = 60;
  let rows: Item[] = [], total = 0, busy = false, done = false, facets: any = null, token = 0;
  const bar = el("div", { class: "bi-fbar" }), tools = el("div", { class: "bi-tools" }), head = el("div", {}), list = el("div", {}), foot = el("div", { class: "bi-foot" });
  const page = el("div", { class: "bi-page" }, head, bar, tools, list, foot);
  fill(host, page);

  const query = (offset: number, limit = SIZE) => qs({ view: st.view, node: st.view === "saved" ? "" : node, region: st.region, coverage: st.coverage, kind: st.kind, days: st.days, q: st.q ? st.q.trim().replace(/\s+/g, ";") : "",
    feed: a.feed, author: a.author, theme: a.theme, ticker: a.ticker, limit, offset, lang: researchLang() });
  const draw = () => {
    fill(head, secHead(`${optName(s.tax.views, st.view)}${node ? `: ${nodeName(s, node)}` : ""} (${total})`));
    fill(list, ...(rows.length ? rows.map((_, i) => itemRow(s, rows, i, i + 1, { full: true })) : done ? [emptyLine(st.view === "saved" ? t("Nenhum relatório salvo.", "No saved report.") : t("Nenhum item com estes filtros. Aumente o período ou limpe os filtros.", "No item matches these filters. Widen the period or clear the filters."))] : []));
    fill(foot, done ? (rows.length ? el("span", { class: "bi-mut" }, t(`${rows.length} de ${total} itens`, `${rows.length} of ${total} items`)) : null) : el("button", { type: "button", class: "bi-more", onclick: () => void more() }, t("Carregar mais", "Load more")));
  };
  async function more() {
    if (busy || done) return;
    busy = true;
    const my = token;
    fill(foot, waitLine());
    try {
      const d = await api<any>(`/api/bi/research?${query(rows.length)}`, { signal: s.v.signal });
      if (!s.alive() || my !== token) return;
      const have = new Set(rows.map((x) => x.key));
      rows = [...rows, ...d.items.filter((x: Item) => !have.has(x.key))];
      total = d.total;
      facets = d.facets ?? facets;
      done = !d.items.length || rows.length >= total;
      draw();
      statusOf(s, d.meta, t(`${total} itens em ${d.window_days} dias`, `${total} items in ${d.window_days} days`), [...new Set(rows.map((x) => x.publisher))]);
      translate(s, rows, draw);
      if (d.meta?.status?.state === "collecting" && total < 20) later();
    } catch (e: any) {
      if (e?.name !== "AbortError" && s.alive() && my === token) {
        fill(foot, errLine(e, () => void more()));
        s.status({ source: t("feeds públicos", "public feeds"), badge: "error", badgeText: t("erro", "error") });
      }
    } finally { if (my === token) busy = false; }
    if (my === token && !done && near()) void more();
  }
  let stopRefresh: (() => void) | undefined, polls = 30;
  const later = () => {
    stopRefresh?.();
    if (polls-- > 0) stopRefresh = refreshAfter(s.v.every, 6000, () => { if (s.alive()) return restart(true); });
  };
  const near = () => page.isConnected && page.scrollHeight > 0 && page.scrollTop + page.clientHeight > page.scrollHeight - 500 && page.scrollHeight > page.clientHeight;
  page.addEventListener("scroll", () => { if (near()) void more(); }, { passive: true });
  function restart(keep = false) {
    token++;
    busy = false;
    done = false;
    if (!keep) { rows = []; total = 0; draw(); void more(); return; }
    // quiet refresh: the same number of rows again
    const my = token;
    return api<any>(`/api/bi/research?${query(0, Math.max(SIZE, Math.min(200, rows.length)))}`, { signal: s.v.signal }).then((d) => {
      if (!s.alive() || my !== token) return;
      rows = d.items;
      total = d.total;
      done = rows.length >= total;
      draw();
      statusOf(s, d.meta, t(`${total} itens em ${d.window_days} dias`, `${total} items in ${d.window_days} days`), [...new Set(rows.map((x) => x.publisher))]);
      if (d.meta?.status?.state === "collecting" && total < 20) later();
    }, (e) => { if (e?.name !== "AbortError" && s.alive() && my === token) { done = true; draw(); s.status({ source: t("feeds públicos", "public feeds"), badge: "error", badgeText: t("atualização falhou", "refresh failed") }); } });
  }

  const refilter = () => { facets = null; paintBar(); restart(); };
  const counts = async () => { if (!facets && st.view !== "saved") try { facets = (await api<any>(`/api/bi/research?${query(0, 1)}`, { signal: s.v.signal })).facets; } catch { /* no counts */ } };
  const opts = (all: string, list: { id: string; pt: string; en: string }[], c: Record<string, number> | undefined, cur: string, set: (x: string) => void): MenuItem[] => [
    { label: all, checked: !cur, run: () => set("") }, ...list.map((o): MenuItem => ({ label: c ? `${L(o)} (${c[o.id] ?? 0})` : L(o), checked: cur === o.id, run: () => set(o.id) }))];
  const input = el("input", { class: "field sm bi-in", placeholder: t("<buscar nesta lista>", "<search this list>"), value: st.q, spellcheck: "false", "aria-label": t("Buscar nesta lista", "Search this list"),
    title: t("; = e · | = ou (cobre|aço; preço)", "; = and · | = or (copper|steel; price)") }) as HTMLInputElement;
  let typing: ReturnType<typeof setTimeout> | null = null;
  s.v.onDispose(() => { if (typing) clearTimeout(typing); });
  input.addEventListener("input", () => { if (typing) clearTimeout(typing); typing = setTimeout(() => { st.q = input.value; restart(); }, 300); });
  input.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Escape") { input.value = ""; st.q = ""; restart(); input.blur(); } });
  const without = (k: keyof ResearchArgs) => s.go({ node, page: "research", view: st.view, arg: argsOf({ ...a, [k]: undefined }) });
  function paintBar() {
    fill(bar,
      drop(optName(s.tax.views, st.view), () => s.tax.views.map((x): MenuItem => ({ label: L(x), checked: st.view === x.id, run: () => s.go({ node: x.id === "saved" ? "" : node, page: "research", view: x.id, arg: argsOf(a) }) })), t("Visão", "View")),
      drop(st.region ? optName(s.tax.regions, st.region) : t("Todas as regiões", "All Regions"), async () => { await counts(); return opts(t("Todas as regiões", "All Regions"), s.tax.regions, facets?.regions, st.region, (x) => { st.region = x; refilter(); }); }, t("Região", "Region")),
      drop(st.coverage ? optName(s.tax.coverages, st.coverage) : t("Todas as coberturas", "All Coverages"), async () => { await counts(); return opts(t("Todas as coberturas", "All Coverages"), s.tax.coverages, facets?.coverages, st.coverage, (x) => { st.coverage = x; refilter(); }); }, t("Cobertura", "Coverage")),
      drop(node ? nodeName(s, node) : t("Todos os setores", "All Sectors"), async () => {
        await counts();
        return [{ label: t("Todos os setores", "All Sectors"), checked: !node, run: () => s.go({ node: "", page: "research", view: st.view, arg: argsOf(a) }) },
          ...s.tax.sectors.map((id): MenuItem => ({ label: `${nodeName(s, id)}${facets?.nodes ? ` (${facets.nodes[id] ?? 0})` : ""}`, checked: id === node, run: () => s.go({ node: id, page: "research", view: st.view, arg: argsOf(a) }) }))];
      }, t("Setor", "Sector")));
    const tag = (k: keyof ResearchArgs, label: string) => el("button", { type: "button", class: "chip on", title: t("Remover este filtro", "Remove this filter"), onclick: () => without(k) }, `${label} ×`);
    fill(tools, input,
      drop(st.kind ? optName(s.tax.kinds, st.kind) : t("Todos os tipos", "All kinds"), () => opts(t("Todos os tipos", "All kinds"), s.tax.kinds, undefined, st.kind, (x) => { st.kind = x; refilter(); }), t("Tipo", "Kind")),
      drop(st.days ? t(`${st.days} dias`, `${st.days} days`) : t("Período da visão", "View's period"), () => ["", "1", "7", "30", "90", "180", "400"].map((x): MenuItem => ({ label: x ? t(`${x} dias`, `${x} days`) : t("Período da visão", "View's period"), checked: st.days === x, run: () => { st.days = x; refilter(); } })), t("Período", "Period")),
      a.feed ? tag("feed", `${t("Feed", "Feed")}: ${a.feed}`) : null, a.author ? tag("author", `${t("Autor", "Author")}: ${a.author}`) : null,
      a.theme ? tag("theme", `${t("Tema", "Theme")}: ${optName(s.tax.themes, a.theme)}`) : null, a.ticker ? tag("ticker", `${t("Empresa", "Company")}: ${a.ticker}`) : null,
      el("button", { type: "button", class: "btn sm", onclick: () => s.brief(rows.slice(0, 30).map((x) => x.key), optName(s.tax.views, st.view)), title: t("Resumo por IA dos 30 primeiros itens da lista", "AI brief of the first 30 items of the list") }, t("Resumo por IA", "AI Brief")),
      el("button", { type: "button", class: "btn sm", onclick: () => s.v.exportCsv?.() }, t("Exportar", "Export")));
  }
  s.setNumbers((n) => (rows[n - 1] ? (s.open(rows, n - 1), true) : false));
  s.setExport(() => itemsExport(s, `BI_${st.view}_${node || "all"}`, rows));
  s.setRefresh(() => restart(true));
  onMy(s.v, () => { if (!s.alive()) return; if (st.view === "saved") restart(true); else draw(); });
  paintBar();
  restart();
}

// ------------------------------------------------------------------ companies

interface Peer { id: string; name: string; market: string; price: number | null; ccy: string; next_earnings: string | null; ex_dividend: string | null; industry: string | null; reco: number | null; quoted_at: string | null; [k: string]: any }
const CO_TABS: [string, string, string][] = [["perf", "Desempenho", "Performance"], ["val", "Múltiplos", "Valuation"], ["fund", "Fundamentos", "Fundamentals"], ["cons", "Consenso", "Consensus"], ["dates", "Datas", "Dates"]];

export function companiesPage(s: Screen, host: HTMLElement) {
  const { node } = s.where;
  const st = { tab: "perf", market: "ALL" };
  let d: any = null;
  const bar = el("div", { class: "bi-tools" }), body = el("div", {});
  fill(host, el("div", { class: "bi-page" }, bar, body));
  const g = lang();
  const pc = (key: string, pt: string, en: string, o: { width?: string; color?: boolean; title?: string } = {}): Col<Peer> => ({ key, label: t(pt, en), num: true, width: o.width ?? "66px", headTitle: o.title,
    fmt: (x) => (x === null || x === undefined ? "—" : `${fig(x, g, Math.abs(x) >= 1000 ? 0 : 1)}%`), cls: (x) => (o.color === false ? "" : moveClass(x, "up")) });
  const mult = (key: string, label: string): Col<Peer> => ({ key, label, num: true, width: "62px", fmt: (x) => (x === null || x === undefined ? "—" : fig(x, g, 1)), title: (r) => {
    const m = d?.median?.[key];
    return m && r[key] ? t(`${fig((r[key] / m - 1) * 100, g, 0)}% sobre a mediana`, `${fig((r[key] / m - 1) * 100, g, 0)}% vs the median`) : undefined;
  } });
  const vsMed = (key: string, label: string): Col<Peer> => ({ key: `${key}_m`, label, num: true, width: "66px", headTitle: t("Prêmio (+) ou desconto (−) sobre a mediana da lista", "Premium (+) or discount (−) to the list's median"),
    raw: (r) => (r[key] > 0 && d?.median?.[key] > 0 ? (r[key] / d.median[key] - 1) * 100 : null), fmt: (_, r) => (r[key] > 0 && d?.median?.[key] > 0 ? `${fig((r[key] / d.median[key] - 1) * 100, g, 0)}%` : "—") });
  const base: Col<Peer>[] = [
    { key: "id", label: t("Código", "Code"), width: "78px", fmt: (x) => el("span", { "data-id": x }, x.replace(/\.US$/, "")), title: (r) => `${r.id} · ${r.industry ?? ""}` },
    { key: "name", label: t("Empresa", "Company"), title: (r) => r.name },
    { key: "price", label: t("Preço", "Price"), num: true, width: "84px", fmt: (x, r) => (x === null ? "—" : `${fig(x, g, 2)} ${r.ccy ?? ""}`), raw: (r) => r.price, title: (r) => (r.quoted_at ? `${t("cotado em", "quoted at")} ${dateTime(r.quoted_at)}` : undefined) },
    { key: "mcap_usd", label: t("Valor (US$)", "Mkt cap (US$)"), num: true, width: "78px", fmt: (x) => big(x) },
  ];
  const tabs: Record<string, Col<Peer>[]> = {
    perf: [pc("chg", "Dia", "Day"), pc("perf_1w", "1 sem", "1W"), pc("perf_1m", "1 mês", "1M"), pc("perf_3m", "3 meses", "3M"), pc("perf_ytd", "No ano", "YTD"), pc("perf_1y", "1 ano", "1Y")],
    val: [mult("pe", "P/E"), vsMed("pe", t("P/E vs med.", "P/E vs med.")), mult("ev_ebitda", "EV/EBITDA"), vsMed("ev_ebitda", t("EV/E vs med.", "EV/E vs med.")), mult("pb", "P/B"), pc("dy", "Div. yield", "Div. yield", { color: false })],
    fund: [pc("rev_g", "Cresc. receita", "Rev. growth", { width: "84px" }), pc("op_margin", "Margem oper.", "Oper. margin", { width: "84px", color: false }), pc("net_margin", "Margem líq.", "Net margin", { width: "80px", color: false }), pc("roe", "ROE", "ROE"),
      { key: "debt_equity", label: t("Dívida/PL", "Debt/equity"), num: true, width: "74px", fmt: (x) => (x === null ? "—" : fig(x, g, 2)) }],
    cons: [{ key: "reco", label: t("Recom. (1–3)", "Rating (1–3)"), num: true, width: "82px", headTitle: t("Média TradingView: 1 compra, 3 venda", "TradingView mean: 1 buy, 3 sell"), fmt: (x) => (x === null ? "—" : fig(x, g, 2)) },
      { key: "target", label: t("Alvo", "Target"), num: true, width: "74px", fmt: (x) => fig(x, g, 2) }, pc("upside", "Potencial", "Upside"), pc("perf_1m", "1 mês", "1M")],
    dates: [{ key: "next_earnings", label: t("Próximo resultado", "Next earnings"), num: true, width: "104px", fmt: (x) => date(x), headTitle: t("Estimada ou confirmada (TradingView); ERN traz as confirmadas", "Estimated or confirmed (TradingView); ERN has the confirmed ones") },
      { key: "ex_dividend", label: t("Data ex", "Ex-dividend"), num: true, width: "88px", fmt: (x) => date(x) }, pc("dy", "Div. yield", "Div. yield", { color: false }), { key: "industry", label: t("Indústria (TradingView)", "Industry (TradingView)"), width: "150px" }],
  };
  const open = (r: Peer) => { s.select({ kind: "company", id: r.id, name: r.name }); s.v.run(`${r.id} DESC`); };
  function paint() {
    if (!d) return;
    const rows: Peer[] = st.tab === "dates" ? [...d.rows].sort((x: Peer, y: Peer) => (x.next_earnings ?? "9").localeCompare(y.next_earnings ?? "9")) : d.rows;
    const cols = [...base, ...tabs[st.tab]];
    const stat = (name: string, src: any): Peer => ({ ...src, id: "", name, market: "", price: null, ccy: "", mcap_usd: null, next_earnings: null, ex_dividend: null, industry: null, reco: src.reco ?? null, target: null, quoted_at: null });
    const statCols = cols.map((c): Col<Peer> => (c.key === "id" ? { ...c, fmt: () => " " } : ["price", "mcap_usd", "next_earnings", "ex_dividend", "industry", "target", "reco"].includes(c.key) || c.key.endsWith("_m") ? { ...c, fmt: () => " " } : c));
    fill(body,
      ...Object.entries(d.errors ?? {}).map(([k, m]) => el("div", { class: "bi-err" }, `${k}: ${bilingual(String(m))} `, el("button", { type: "button", class: "btn sm", onclick: () => quiet() }, t("Tentar de novo", "Retry")))),
      rows.length ? el("div", { class: "bi-scroll" }, table(rows, cols, { fit: true, numbered: true, onRow: open, sec: (r) => r.id || null,
        footer: [{ rows: [stat(t("Mediana", "Median"), d.median), stat(t("Média", "Mean"), d.mean)], cols: statCols }] })) : emptyLine(t("A fonte não devolveu empresas desta indústria.", "The source returned no company of this industry.")),
      d.missing?.length ? note(t(`Sem cotação na fonte: ${d.missing.join(", ")}`, `No quote at the source: ${d.missing.join(", ")}`)) : null,
      st.tab === "val" ? scatter(s, rows) : null,
      srcLine({ source: d.source, at: d.as_of, stale: d.stale }), d.note ? note(L(d.note)) : null);
    s.setExport(() => tableExport(`BI_companies_${node}`, rows, [...base, { key: "ccy", label: t("Moeda", "Currency") }, ...Object.values(tabs).flat().filter((c, i, all) => all.findIndex((x) => x.key === c.key) === i)]));
  }
  body.oncontextmenu = (e: MouseEvent) => {
    const id = (e.target as HTMLElement).closest("tr")?.querySelector<HTMLElement>("[data-id]")?.dataset.id;
    const r = d?.rows.find((x: Peer) => x.id === id);
    if (!r) return;
    s.select({ kind: "company", id: r.id, name: r.name });
    menuAt(e, companyMenu(s, r.id, r.name));
  };
  const quiet = load<any>(s, body, () => `/api/bi/peers/${node}?${qs({ market: st.market })}`, "TradingView", (x) => {
    d = x;
    paint();
    s.status({ source: d.source, ingested: d.as_of, base: t(`${d.rows.length} empresas · cotações com atraso`, `${d.rows.length} companies · delayed quotes`), badge: d.stale || Object.keys(d.errors ?? {}).length ? "stale" : "fresh",
      badgeText: Object.keys(d.errors ?? {}).length ? t("parcial", "partial") : d.stale ? t("desatualizado", "stale") : t("atual", "fresh") });
  });
  const paintBar = () => fill(bar,
    seg(CO_TABS.map(([k, pt, en]) => ({ label: t(pt, en), on: st.tab === k, run: () => { st.tab = k; paintBar(); paint(); } })), t("Tabela", "Table")),
    seg([["ALL", t("Todas", "All")], ["BR", t("Brasil", "Brazil")], ["US", t("EUA", "US")]].map(([k, l]) => ({ label: l, on: st.market === k, run: () => { st.market = k; paintBar(); quiet(); } })), t("Mercado", "Market")),
    el("button", { type: "button", class: "btn sm", title: t("Comparáveis das 8 maiores no COMP", "The 8 largest in COMP"), onclick: () => { const x: Peer[] = (d?.rows ?? []).slice(0, 8); if (x.length > 1) s.v.run(`COMP ${x.map((r) => r.id).join(" ")}`); else toast(t("Faltam empresas para comparar", "Not enough companies to compare")); } }, "COMP"),
    el("button", { type: "button", class: "btn sm", onclick: () => s.v.exportCsv?.() }, t("Exportar", "Export")));
  paintBar();
  s.setRefresh(quiet);
  s.setNumbers(null);
}

/** ROE × P/B of the companies (a cheap-for-its-return picture), drawn with tokens. */
function scatter(s: Screen, rows: Peer[]): HTMLElement | null {
  const pts = rows.filter((r) => r.roe !== null && r.pb > 0 && r.roe > -40 && r.roe < 80 && r.pb < 25);
  if (pts.length < 4) return null;
  const W = 620, H = 250, P = { l: 34, r: 12, t: 8, b: 24 };
  const xs = pts.map((r) => r.roe), ys = pts.map((r) => r.pb as number);
  const x0 = Math.min(...xs), x1 = Math.max(...xs), y1 = Math.max(...ys);
  const X = (v: number) => P.l + ((v - x0) / (x1 - x0 || 1)) * (W - P.l - P.r), Y = (v: number) => H - P.b - (v / (y1 || 1)) * (H - P.t - P.b);
  const ns = "http://www.w3.org/2000/svg";
  const mk = (tag: string, at: Record<string, string | number>, text?: string) => { const e = document.createElementNS(ns, tag); for (const [k, v] of Object.entries(at)) e.setAttribute(k, String(v)); if (text) e.textContent = text; return e; };
  const svg = mk("svg", { viewBox: `0 0 ${W} ${H}`, class: "bi-scatter", role: "img", "aria-label": "ROE × P/B" });
  for (let k = 0; k <= 4; k++) {
    const yv = (y1 * k) / 4, xv = x0 + ((x1 - x0) * k) / 4;
    svg.append(mk("line", { x1: P.l, x2: W - P.r, y1: Y(yv), y2: Y(yv), class: "bif-grid" }), mk("text", { x: P.l - 4, y: Y(yv) + 3, class: "bif-ax", "text-anchor": "end" }, num(yv, 1)),
      mk("text", { x: X(xv), y: H - P.b + 12, class: "bif-ax", "text-anchor": "middle" }, `${num(xv, 0)}%`));
  }
  svg.append(mk("text", { x: W - P.r, y: H - 2, class: "bif-foot", "text-anchor": "end" }, "ROE"), mk("text", { x: 2, y: P.t + 2, class: "bif-foot" }, "P/B"));
  for (const r of pts) {
    const dot = mk("circle", { cx: X(r.roe).toFixed(1), cy: Y(r.pb).toFixed(1), r: 3, class: r.market === "BR" ? "bi-dot br" : "bi-dot" });
    dot.append(mk("title", {}, `${r.id} ${r.name}\nROE ${num(r.roe, 1)}% · P/B ${num(r.pb, 2)}`));
    dot.addEventListener("click", () => s.v.run(`${r.id} DESC`));
    svg.append(dot, mk("text", { x: X(r.roe) + 5, y: Y(r.pb) + 3, class: "bi-dotl" }, r.id.replace(/\.US$/, "")));
  }
  return el("div", { class: "bi-scatterb" }, secHead(t(`ROE × P/B (${pts.length} de ${rows.length} empresas; clique abre DESC)`, `ROE × P/B (${pts.length} of ${rows.length} companies; a click opens DESC)`)), svg as unknown as HTMLElement);
}

// ------------------------------------------------------------------ events

const EV_KINDS: [string, string, string][] = [["", "Todos", "All"], ["data", "Dados", "Data"], ["policy", "Política", "Policy"], ["earnings", "Resultados", "Earnings"], ["dividend", "Proventos", "Dividends"], ["publication", "Publicações", "Publications"]];
const evVal = (v: any) => (v && v.value !== null && v.value !== undefined ? `${fig(v.value, lang(), Math.abs(v.value) >= 1000 ? 0 : 2)}${v.scale ?? ""}${v.unit ? ` ${v.unit}` : ""}` : "—");

export function eventsPage(s: Screen, host: HTMLElement) {
  const { node } = s.where;
  const st = { kind: "", days: 30 };
  const bar = el("div", { class: "bi-tools" }), body = el("div", {});
  fill(host, el("div", { class: "bi-page" }, secHead(t(`Eventos: ${nodeName(s, node) || "todas as indústrias"}`, `Events: ${nodeName(s, node) || "all industries"}`)), bar, body));
  const today = new Intl.DateTimeFormat("en-CA", { timeZone: settings.tz }).format(new Date());
  const open = (r: any) => { if (r.ticker) { s.select({ kind: "company", id: r.ticker, name: r.title }); s.v.run(r.kind === "dividend" ? `${r.ticker} DIV` : `ERN ${r.ticker}`); } else if (http(r.url)) openUrl(r.url); else s.v.run("CAL"); };
  const time = (r: any) => (r.time ? new Intl.DateTimeFormat("en-GB", { timeZone: settings.tz, hour: "2-digit", minute: "2-digit", hour12: false }).format(new Date(r.time)) : r.time_text ?? "—");
  const cols: Col<any>[] = [
    { key: "date", label: t("Dia", "Day"), width: "82px", fmt: (x) => dayLabel(x, today, lang()), title: (r) => date(r.date) },
    { key: "time", label: t("Hora", "Time"), num: true, width: "64px", fmt: (_, r) => time(r), raw: (r) => r.time ?? r.time_text ?? "" },
    { key: "kind", label: t("Tipo", "Type"), width: "82px", fmt: (x) => { const k = EV_KINDS.find((y) => y[0] === x); return k ? t(k[1], k[2]) : x; } },
    { key: "title", label: t("Evento", "Event"), raw: (r) => t(r.title, r.title_en), fmt: (_, r) => t(r.title, r.title_en), title: (r) => `${t(r.title, r.title_en)}${r.ref ? `\n${t("referência", "period")}: ${r.ref}` : ""}` },
    { key: "country", label: t("País", "Country"), width: "48px" },
    { key: "importance", label: t("Imp.", "Imp."), width: "40px", headTitle: t("Importância (1 a 3) no calendário econômico", "Importance (1 to 3) in the economic calendar"), fmt: (x) => (x ? "●".repeat(Math.min(3, x)) : "—"), raw: (r) => r.importance },
    { key: "prior", label: t("Anterior", "Prior"), num: true, width: "74px", fmt: evVal, raw: (r) => r.prior?.value ?? null },
    { key: "consensus", label: t("Consenso", "Survey"), num: true, width: "74px", fmt: evVal, raw: (r) => r.consensus?.value ?? null },
    { key: "actual", label: t("Efetivo", "Actual"), num: true, width: "74px", fmt: evVal, raw: (r) => r.actual?.value ?? null },
    { key: "source", label: t("Fonte", "Source"), width: "96px", title: (r) => r.source },
  ];
  let rows: any[] = [], d: any = null;
  const paint = () => {
    if (!d) return;
    rows = st.kind ? d.rows.filter((r: any) => r.kind === st.kind) : d.rows;
    fill(body, ...Object.entries(d.errors ?? {}).map(([k, m]) => el("div", { class: "bi-err" }, `${k === "calendar" ? t("calendário", "calendar") : k === "companies" ? t("empresas", "companies") : k}: ${bilingual(String(m))} `, el("button", { type: "button", class: "btn sm", onclick: () => quiet() }, t("Tentar de novo", "Retry")))),
      rows.length ? el("div", { class: "bi-scroll" }, table(rows, cols, { fit: true, numbered: true, onRow: open, sec: (r) => r.ticker, rowClass: (r) => (r.date === today ? "bi-today" : "") }))
        : emptyLine(t("Nenhum evento com estes filtros no período.", "No event for these filters in the period.")),
      note(t("Datas de resultado e ex-dividendo: TradingView, podem ser estimativas; ERN e DVDCAL trazem as confirmadas. Sem indústria escolhida só entram eventos de importância alta.",
             "Earnings and ex-dividend dates: TradingView, may be estimates; ERN and DVDCAL have the confirmed ones. With no industry chosen only high-importance events are listed.")));
  };
  const quiet = load<any>(s, body, () => `/api/bi/events?${qs({ node, days: st.days })}`, t("os eventos", "the events"), (x) => {
    d = x;
    paint();
    const bad = Object.keys(d.errors ?? {}).length;
    s.status({ source: (d.sources ?? []).join(", ") || "BI", base: `${date(d.from)} → ${date(d.to)} · ${t(`${d.total} eventos`, `${d.total} events`)}`, badge: bad ? "stale" : "fresh", badgeText: bad ? t("parcial", "partial") : t("atual", "fresh") });
  });
  const paintBar = () => fill(bar,
    seg(EV_KINDS.map(([k, pt, en]) => ({ label: t(pt, en), on: st.kind === k, run: () => { st.kind = k; paintBar(); paint(); } })), t("Tipo", "Type")),
    seg([7, 30, 60, 120].map((n) => ({ label: t(`${n} d`, `${n}d`), on: st.days === n, run: () => { st.days = n; paintBar(); quiet(); } })), t("Período", "Period")),
    ...["CAL", "ERN", "DVDCAL"].map((f) => el("button", { type: "button", class: "btn sm", onclick: () => s.v.run(f) }, f)),
    el("button", { type: "button", class: "btn sm", onclick: () => s.v.exportCsv?.() }, t("Exportar", "Export")));
  paintBar();
  s.setRefresh(quiet);
  s.setExport(() => tableExport(`BI_events_${node || "all"}`, rows, [...cols, { key: "ticker", label: "ticker" }, { key: "url", label: "url" }]));
}

// ------------------------------------------------------------------ deals

const D_STATUS: Record<string, [string, string]> = { announced: ["Anunciado", "Announced"], pending: ["Em andamento", "Pending"], completed: ["Concluído", "Completed"], terminated: ["Encerrado", "Terminated"] };
export function dealsPage(s: Screen, host: HTMLElement) {
  const { node } = s.where;
  const st = { days: 90 };
  let info: any = null;
  const bar = el("div", { class: "bi-tools" }), body = el("div", {});
  fill(host, el("div", { class: "bi-page" }, secHead(t(`Negócios: ${nodeName(s, node)}`, `Deals: ${nodeName(s, node)}`), () => s.v.run("MNA"), "MNA »"), bar, body));
  const pname = (p: any) => (p ? `${p.name ?? "—"}${p.ticker ? ` (${p.ticker})` : ""}` : "—");
  const value = (d: any) => (!d.value ? d.value_status === "pending" ? t("lendo…", "reading…") : "—" : `${d.value.currency === "BRL" ? "R$" : "US$"} ${d.value.kind === "per_share" ? `${num(d.value.amount, 2)}${t("/ação", "/sh")}` : big(d.value.amount)}`);
  let rows: any[] = [];
  const open = (d: any) => {
    const f = (d.filings ?? [])[0];
    if (f && canView(f.link)) void openDoc(s.v, { link: f.link, delivered: f.date, category: f.form, subject: f.title, version: f.version }, () => s.v.retail(s.v.ctx.tails));
    else if (f?.link) openUrl(f.link);
    else s.v.run("MNA");
  };
  const cols: Col<any>[] = [
    { key: "last", label: t("Data", "Date"), num: true, width: "78px", fmt: (x) => date(x) },
    { key: "target", label: t("Alvo", "Target"), fmt: (x, d) => el("span", { "data-id": d.id }, x ? pname(x) : `${pname(d.party)} ?`), raw: (d) => pname(d.target ?? d.party), title: (d) => (d.filings ?? []).slice(0, 3).map((f: any) => f.title).join("\n") },
    { key: "acquirer", label: t("Adquirente", "Acquirer"), fmt: (x, d) => (x ? pname(x) : d.counterpart ?? "—"), raw: (d) => (d.acquirer ? pname(d.acquirer) : d.counterpart ?? "") },
    { key: "value", label: t("Valor", "Value"), num: true, width: "96px", fmt: (_, d) => value(d), raw: (d) => d.value?.amount ?? null },
    { key: "status", label: "Status", width: "88px", fmt: (x) => (D_STATUS[x] ? t(...D_STATUS[x]) : x ?? "—") },
    { key: "confidence", label: t("Confiança", "Confidence"), width: "72px", fmt: (x) => (x === "high" ? t("alta", "high") : x === "medium" ? t("média", "medium") : x === "low" ? t("baixa", "low") : "—") },
    { key: "why", label: t("Ligação", "Match"), width: "84px", fmt: (x) => (x === "company" ? t("empresa", "company") : t("palavras", "words")), headTitle: t("Empresa da lista da indústria, ou palavras do dicionário nos títulos dos documentos", "A company of the industry's list, or the dictionary's words in the filings' titles") },
    { key: "market", label: t("Merc.", "Mkt"), width: "46px" },
    { key: "filings", label: t("Docs", "Docs"), num: true, width: "42px", fmt: (x) => String(x?.length ?? 0), raw: (d) => d.filings?.length ?? 0 },
  ];
  async function fetchAll(): Promise<any> {
    info ??= await api<any>(`/api/bi/node/${node}`, { signal: s.v.signal });
    return api<any>(`/api/mna?${qs({ days: st.days })}`, { signal: s.v.signal, timeoutMs: 90_000 });
  }
  let token = 0, left = 20;
  let stopRefresh: (() => void) | undefined;
  async function run(quiet: boolean) {
    const my = ++token;
    stopRefresh?.();
    if (!quiet) fill(body, waitLine("SEC EDGAR · CVM IPE"));
    try {
      const d = await fetchAll();
      if (!s.alive() || my !== token) return;
      const has = wordTest(info.words ?? []);
      const all: Deal[] = d.deals ?? [];
      rows = all.map((x: any) => ({ ...x, why: dealMatch(x, info.peers, has) })).filter((x) => x.why).sort((x, y) => (x.why === y.why ? String(y.last).localeCompare(String(x.last)) : x.why === "company" ? -1 : 1));
      const errs = [["SEC", d.us?.error], ["CVM", d.br?.error], ["MNA", d.error]].filter((x) => x[1]);
      fill(body, ...errs.map(([k, m]) => el("div", { class: "bi-err" }, `${k}: ${bilingual(String(m))} `, el("button", { type: "button", class: "btn sm", onclick: () => void run(false) }, t("Tentar de novo", "Retry")))),
        d.us?.refreshing ? el("div", { class: "bi-wait" }, t("SEC: lendo em segundo plano; a lista se atualiza.", "SEC: reading in the background; the list updates by itself.")) : null,
        rows.length ? el("div", { class: "bi-scroll" }, table(rows, cols, { fit: true, numbered: true, onRow: open, sec: (x) => { const p = x.target ?? x.party; return p?.ticker ? (x.market === "US" ? `${p.ticker}.US` : p.ticker) : null; } }))
          : emptyLine(t(`Nenhum dos ${all.length} negócios do período cita as empresas ou as palavras desta indústria.`, `None of the period's ${all.length} deals names this industry's companies or words.`)),
        note(t("Classificação por formulário e palavras-chave (MNA), sem valores de bancos de dados pagos: há falsos positivos. Um clique abre o documento mais recente do negócio.", "Classified by form and keywords (MNA), with no paid deal database: expect false positives. A click opens the deal's newest filing.")));
      s.status({ source: "SEC EDGAR · CVM IPE (MNA)", ingested: d.us?.coverage?.fetched_at ?? d.br?.fetched_at ?? null, base: t(`${rows.length} de ${all.length} negócios em ${st.days} dias`, `${rows.length} of ${all.length} deals in ${st.days} days`), badge: errs.length ? "stale" : "fresh", badgeText: d.us?.refreshing ? t("lendo SEC…", "reading SEC…") : t("palavras-chave", "keyword-based") });
      if (d.us?.refreshing && left-- > 0) stopRefresh = refreshAfter(s.v.every, 8000, () => { if (s.alive()) return run(true); });
    } catch (e: any) {
      if (e?.name === "AbortError" || !s.alive() || my !== token) return;
      fill(body, errLine(e, () => void run(false)));
      s.status({ source: "SEC EDGAR · CVM IPE", badge: "error", badgeText: t("erro", "error") });
    }
  }
  body.oncontextmenu = (e: MouseEvent) => {
    const id = (e.target as HTMLElement).closest("tr")?.querySelector<HTMLElement>("[data-id]")?.dataset.id;
    const d = rows.find((x) => x.id === id);
    if (!d) return;
    const p = d.target ?? d.party, sec = p?.ticker ? (d.market === "US" ? `${p.ticker}.US` : p.ticker) : null;
    menuAt(e, [...(d.filings ?? []).slice(0, 8).map((f: any): MenuItem => ({ label: `${date(f.date)} ${f.form ?? ""}`, run: () => (canView(f.link) ? void openDoc(s.v, { link: f.link, delivered: f.date, category: f.form, subject: f.title, version: f.version }, () => s.v.retail(s.v.ctx.tails)) : openUrl(f.link)) })),
      { label: sec ? `MNA ${sec}` : "MNA", sep: true, run: () => s.v.run(sec ? `MNA ${sec.replace(/\.US$/, " US")}` : "MNA") }, ...(sec ? companyMenu(s, sec, p?.name) : [])]);
  };
  const paintBar = () => fill(bar, seg([30, 90, 180].map((n) => ({ label: t(`${n} dias`, `${n} days`), on: st.days === n, run: () => { st.days = n; paintBar(); void run(false); } })), t("Período", "Period")),
    el("button", { type: "button", class: "btn sm", onclick: () => s.v.exportCsv?.() }, t("Exportar", "Export")));
  paintBar();
  s.setRefresh(() => run(true));
  s.setExport(() => tableExport(`BI_deals_${node}`, rows, cols));
  void run(false);
}

// ------------------------------------------------------------------ themes

export function themesPage(s: Screen, host: HTMLElement) {
  const { node } = s.where;
  const only = s.where.arg[0]?.toLowerCase() ?? "";
  const st = { days: 30 };
  const bar = el("div", { class: "bi-tools" }), body = el("div", {});
  const name = only ? optName(s.tax.themes, only) : "";
  fill(host, el("div", { class: "bi-page" }, secHead([t("Temas", "Themes"), name, nodeName(s, node)].filter(Boolean).join(": "), only ? () => s.go({ node, page: "themes" }) : null, t("Todos os temas »", "All themes »")), bar, body));
  let data: any = null;
  const draw = (d: any) => {
    data = d;
    const list: any[] = only ? d.themes : d.themes.filter((x: any) => x.count || !node);
    const flat: { rows: Item[]; i: number }[] = [];
    fill(body, ...(list.length ? list.map((th) => {
      const rows: Item[] = only ? th.items : th.items.slice(0, 5);
      return el("section", { class: "bi-theme" },
        el("div", { class: "bi-sh" }, el("button", { type: "button", class: "bi-lnk bi-tt", onclick: () => s.go({ node, page: "themes", arg: [th.id] }) }, L(th)), ` ${t(`${th.count} itens`, `${th.count} items`)} `,
          el("span", { class: "bi-mut", title: t("Contagem dos itens já coletados: a primeira coleta de um feed só traz os itens recentes", "Counts the items collected so far: a feed's first collection only brings its recent items") },
            t(`(${th.prev_count} nos ${d.days} dias anteriores)`, `(${th.prev_count} in the ${d.days} days before)`)), " | ",
          el("button", { type: "button", class: "bi-more", onclick: () => s.go({ node, page: "research", view: "all", arg: argsOf({ theme: th.id, days: String(d.days) }) }) }, t("Pesquisa »", "Research »"))),
        el("div", { class: "bi-tgrid" },
          el("div", {}, ...(rows.length ? rows.map((_, i) => { flat.push({ rows, i }); return itemRow(s, rows, i, flat.length); }) : [emptyLine(t("Nenhum item no período.", "No item in the period."))])),
          el("div", { class: "bi-tser" }, ...th.series.map((x: LibRow) => {
            const run = () => s.v.run(seriesCmd(x.id, x.freq));
            const menu = () => seriesMenu(s, { id: x.id, name: libName(x), freq: x.freq });
            return el("div", { class: "bi-serow", role: "button", tabindex: "0", onclick: run, onkeydown: (e: KeyboardEvent) => rowKey(e, run, menu), oncontextmenu: (e: MouseEvent) => menuAt(e, menu()), title: `${libName(x)}\n${x.id} · ${x.src ?? "—"}${x.error ? `\n${bilingual(x.error)}` : ""}` },
              el("span", { class: "bi-sen" }, libName(x)), x.spark?.length > 1 ? sparkline(x.spark, 60, 14) : el("span", {}), el("span", { class: "bi-sev" }, x.pending ? t("lendo…", "reading…") : fig(x.last, lang())),
              el("span", { class: `bi-sev ${moveClass(x.chg, x.good)}` }, change(x.chg, x.chg_kind, lang())), el("span", { class: "bi-mut" }, obsDate(x.date, x.freq, lang())));
          }), only ? el("div", { class: "bi-note" }, `${t("Palavras", "Words")}: ${th.words.slice(0, 30).join(", ")}`) : null)));
    }) : [emptyLine(t("Nenhum tema com itens no período.", "No theme with items in the period."))]),
      note(t("Temas por dicionário de palavras nos títulos e leads; um item pode estar em dois temas.", "Themes by a word dictionary on titles and leads; an item may be in two themes.")));
    s.setNumbers((n) => (flat[n - 1] ? (s.open(flat[n - 1].rows, flat[n - 1].i), true) : false));
    statusOf(s, d.meta, t(`${list.length} temas em ${d.days} dias`, `${list.length} themes in ${d.days} days`));
    translate(s, flat.map((x) => x.rows[x.i]), () => draw(data));
  };
  const quiet = load<any>(s, body, () => `/api/bi/themes?${qs({ node, theme: only, days: st.days, limit: only ? 60 : 6 })}`, t("os temas", "the themes"), draw, { again: (d) => d.meta?.status?.state === "collecting" });
  const paintBar = () => fill(bar, seg([7, 30, 90].map((n) => ({ label: t(`${n} dias`, `${n} days`), on: st.days === n, run: () => { st.days = n; paintBar(); quiet(); } })), t("Período", "Period")),
    drop(name || t("Todos os temas", "All themes"), () => [{ label: t("Todos os temas", "All themes"), checked: !only, run: () => s.go({ node, page: "themes" }) }, ...s.tax.themes.map((x): MenuItem => ({ label: L(x), checked: x.id === only, run: () => s.go({ node, page: "themes", arg: [x.id] }) }))], t("Tema", "Theme")),
    el("button", { type: "button", class: "btn sm", onclick: () => s.v.exportCsv?.() }, t("Exportar", "Export")));
  paintBar();
  s.setRefresh(quiet);
  s.setExport(() => itemsExport(s, `BI_themes_${only || node || "all"}`, (data?.themes ?? []).flatMap((x: any) => x.items)));
  onMy(s.v, () => { if (s.alive() && data) draw(data); });
}

// ------------------------------------------------------------------ sources and authors

export function directoryPage(s: Screen, host: HTMLElement) {
  const { node } = s.where;
  const st = { q: "", tab: "pub" };
  let d: any = null;
  const bar = el("div", { class: "bi-tools" }), body = el("div", {});
  fill(host, el("div", { class: "bi-page" }, secHead(t(`Fontes e autores: ${nodeName(s, node) || "BI"}`, `Sources and authors: ${nodeName(s, node) || "BI"}`)), bar, body));
  const pubGo = (p: any) => s.go({ node, page: "research", view: "all", arg: argsOf({ feed: p.id, days: "180" }) });
  const auGo = (a: any) => s.go({ node: "", page: "research", view: "all", arg: argsOf({ author: a.name, days: "400" }) });
  const pcols: Col<any>[] = [
    { key: "publisher", label: t("Veículo", "Publisher"), width: "150px", fmt: (x, p) => el("span", { "data-id": p.id }, x) }, { key: "name", label: "Feed", width: "130px" },
    { key: "kind", label: t("Tipo", "Kind"), width: "92px", fmt: (x) => optName(s.tax.kinds, x) }, { key: "regions", label: t("Região", "Region"), width: "72px", fmt: (x) => x.join(" "), raw: (p) => p.regions.join(" ") },
    { key: "items30", label: t("30 dias", "30 days"), num: true, width: "56px", headTitle: t("Itens dos últimos 30 dias nesta indústria", "Items of the last 30 days in this industry") },
    { key: "last_title", label: t("Último item", "Latest item"), title: (p) => p.last_title }, { key: "last_at", label: t("Quando", "When"), num: true, width: "76px", fmt: (x) => date(x) },
    { key: "licence", label: t("Licença / uso", "Licence / use"), width: "150px", fmt: (x) => bilingual(x ?? ""), title: (p) => bilingual(p.licence ?? "") },
    { key: "error", label: t("Estado", "State"), width: "66px", fmt: (x, p) => (x ? el("span", { class: "down", title: bilingual(x) }, t("erro", "error")) : p.last_ok ? el("span", { class: "up", title: dateTime(p.last_ok) }, "ok") : t("aguarda", "waiting")), raw: (p) => p.error ?? (p.last_ok ? "ok" : "") },
  ];
  const acols: Col<any>[] = [
    { key: "name", label: t("Autor", "Author"), width: "180px", fmt: (x) => el("span", { "data-id": x }, x) }, { key: "publisher", label: t("Veículo", "Publisher"), width: "140px" }, { key: "items", label: t("Itens 30 d", "Items 30d"), num: true, width: "66px" },
    { key: "last_title", label: t("Último título", "Latest title"), title: (a) => a.last_title }, { key: "last_at", label: t("Quando", "When"), num: true, width: "76px", fmt: (x) => date(x) },
    { key: "nodes", label: t("Indústrias", "Industries"), width: "170px", fmt: (x) => x.map((n: string) => nodeName(s, n)).join(", "), raw: (a) => a.nodes.map((n: string) => nodeName(s, n)).join(", ") },
  ];
  const paint = () => {
    if (!d) return;
    const pubs = d.publishers, aus = d.authors;
    fill(body, st.tab === "pub" ? (pubs.length ? el("div", { class: "bi-scroll" }, table(pubs, pcols, { fit: true, numbered: true, onRow: pubGo })) : emptyLine(t("Nenhuma fonte com estas palavras.", "No source matches these words.")))
      : aus.length ? el("div", { class: "bi-scroll" }, table(aus, acols, { fit: true, numbered: true, onRow: auGo })) : emptyLine(t("Os feeds não citam autores nestes itens.", "The feeds name no author for these items.")),
      st.tab === "au" ? note(t(`${aus.length} de ${d.authors_total} autores citados pelos veículos nos últimos 30 dias. Não são analistas deste aplicativo; o contato está na página de cada item.`, `${aus.length} of ${d.authors_total} authors credited by the publishers in the last 30 days. They are not this app's analysts; contacts are on each item's page.`)) : null,
      st.tab === "pub" && d.no_feed.length ? el("details", { class: "bi-det" }, el("summary", {}, t(`${d.no_feed.length} fontes sem feed público`, `${d.no_feed.length} sources without a public feed`)), ...d.no_feed.map((x: any) => el("div", { class: "bi-note" }, `${x.name}: ${L(x)}`))) : null);
    s.setExport(() => (st.tab === "pub" ? tableExport(`BI_sources_${node || "all"}`, pubs, [...pcols, { key: "url", label: "url" }] as Col<any>[]) : tableExport(`BI_authors_${node || "all"}`, aus, [...acols, { key: "last_url", label: "url" }] as Col<any>[])));
  };
  body.oncontextmenu = (e: MouseEvent) => {
    const id = (e.target as HTMLElement).closest("tr")?.querySelector<HTMLElement>("[data-id]")?.dataset.id;
    if (!id || !d) return;
    if (st.tab === "pub") {
      const p = d.publishers.find((x: any) => x.id === id);
      if (p) menuAt(e, [{ head: p.publisher, label: t("Pesquisa desta fonte", "This source's research"), run: () => pubGo(p) }, { label: t("Fixar em My BI", "Pin to My BI"), run: () => void pinToggle({ kind: "feed", id: p.id }).catch(() => { /* shown */ }) },
        { label: t("Abrir o feed", "Open the feed"), disabled: !http(p.url), run: () => openUrl(p.url) }, { label: t("Ligar / desligar em Ajustes", "Switch on / off in Settings"), run: () => s.go({ node: "", page: "settings" }) }]);
    } else {
      const a = d.authors.find((x: any) => x.name === id);
      if (a) menuAt(e, [{ head: a.name, label: t("Itens deste autor", "This author's items"), run: () => auGo(a) }, { label: t("Abrir o último item", "Open the latest item"), disabled: !http(a.last_url), run: () => openUrl(a.last_url) }, { label: t("Copiar nome", "Copy name"), run: () => copy(a.name) }]);
    }
  };
  const quiet = load<any>(s, body, () => `/api/bi/directory?${qs({ node, q: st.q, limit: 400 })}`, t("as fontes", "the sources"), (x) => { d = x; paint(); paintBar(); statusOf(s, d.meta, t(`${d.publishers.length} feeds · ${d.authors_total} autores`, `${d.publishers.length} feeds · ${d.authors_total} authors`)); });
  const input = el("input", { class: "field sm bi-in", placeholder: t("<filtrar>", "<filter>"), spellcheck: "false", "aria-label": t("Filtrar fontes e autores", "Filter sources and authors") }) as HTMLInputElement;
  let timer: ReturnType<typeof setTimeout> | null = null;
  s.v.onDispose(() => { if (timer) clearTimeout(timer); });
  input.addEventListener("input", () => { if (timer) clearTimeout(timer); timer = setTimeout(() => { st.q = input.value.trim(); quiet(); }, 250); });
  input.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Escape") { input.value = ""; st.q = ""; quiet(); input.blur(); } });
  function paintBar() {
    const had = document.activeElement === input;
    fill(bar, input, seg([["pub", `${t("Fontes", "Sources")}${d ? ` (${d.publishers.length})` : ""}`], ["au", `${t("Autores", "Authors")}${d ? ` (${d.authors_total})` : ""}`]].map(([k, l]) => ({ label: l, on: st.tab === k, run: () => { st.tab = k; paintBar(); paint(); } })), t("Lista", "List")),
      el("button", { type: "button", class: "btn sm", onclick: () => s.go({ node: "", page: "settings" }) }, t("Ligar / desligar feeds", "Switch feeds on / off")), el("button", { type: "button", class: "btn sm", onclick: () => s.v.exportCsv?.() }, t("Exportar", "Export")));
    if (had) input.focus();
  }
  paintBar();
  s.setRefresh(quiet);
}

// ------------------------------------------------------------------ coverage matrix

export function coveragePage(s: Screen, host: HTMLElement) {
  const st = { by: "regions", days: 30 };
  let d: any = null;
  const bar = el("div", { class: "bi-tools" }), body = el("div", {});
  fill(host, el("div", { class: "bi-page" }, secHead(t("Cobertura: itens por setor", "Coverage: items by sector")), bar, body));
  const groups: Record<string, { id: string; pt: string; en: string }[]> = { regions: s.tax.regions, coverages: s.tax.coverages, kinds: s.tax.kinds };
  const paint = () => {
    if (!d) return;
    const opts = groups[st.by];
    const arg = (id: string) => argsOf(st.by === "regions" ? { region: id, days: String(st.days) } : st.by === "coverages" ? { coverage: id, days: String(st.days) } : { kind: id, days: String(st.days) });
    const cols: Col<any>[] = [
      { key: "id", label: t("Setor", "Sector"), raw: (r) => L(r), fmt: (_, r) => L(r) },
      { key: "items", label: t("Itens", "Items"), num: true, width: "54px" },
      ...opts.map((o): Col<any> => ({ key: `c_${o.id}`, label: L(o), num: true, width: "84px", headTitle: L(o), raw: (r) => r[st.by][o.id] ?? 0,
        fmt: (_, r) => { const n = r[st.by][o.id] ?? 0; return n ? el("button", { type: "button", class: "bi-lnk", onclick: (e: Event) => { e.stopPropagation(); s.go({ node: r.id, page: "research", view: "all", arg: arg(o.id) }); } }, String(n)) : el("span", { class: "bi-mut" }, "0"); } })),
      { key: "series", label: t("Séries", "Series"), num: true, width: "54px" }, { key: "peers", label: t("Empresas", "Companies"), num: true, width: "72px" }, { key: "feeds", label: "Feeds", num: true, width: "50px" }, { key: "children", label: t("Subsetores", "Sub-sectors"), num: true, width: "80px" },
    ];
    fill(body, el("div", { class: "bi-scroll" }, table(d.rows, cols, { numbered: true, sortable: true, onRow: (r: any) => s.go({ node: r.id, page: "home" }) })),
      note(t(`${d.totals.feeds} feeds, ${d.totals.series} séries, ${d.totals.nodes} indústrias e ${d.totals.podcasts} podcasts. Um item pode estar em vários setores e regiões. Clique num número para ver os itens.`, `${d.totals.feeds} feeds, ${d.totals.series} series, ${d.totals.nodes} industries and ${d.totals.podcasts} podcasts. An item may be in several sectors and regions. Click a number to see the items.`)));
    s.setExport(() => tableExport("BI_coverage", d.rows, cols));
  };
  const quiet = load<any>(s, body, () => `/api/bi/coverage?${qs({ days: st.days })}`, t("a cobertura", "the coverage"), (x) => { d = x; paint(); statusOf(s, d.meta, t(`${d.days} dias`, `${d.days} days`)); }, { again: (x) => x.meta?.status?.state === "collecting" });
  const paintBar = () => fill(bar, seg([["regions", t("Por região", "By region")], ["coverages", t("Por cobertura", "By coverage")], ["kinds", t("Por tipo", "By kind")]].map(([k, l]) => ({ label: l, on: st.by === k, run: () => { st.by = k; paintBar(); paint(); } })), t("Colunas", "Columns")),
    seg([7, 30, 90].map((n) => ({ label: t(`${n} dias`, `${n} days`), on: st.days === n, run: () => { st.days = n; paintBar(); quiet(); } })), t("Período", "Period")), el("button", { type: "button", class: "btn sm", onclick: () => s.v.exportCsv?.() }, t("Exportar", "Export")));
  paintBar();
  s.setRefresh(quiet);
}

// ------------------------------------------------------------------ news of an industry

export function newsPage(s: Screen, host: HTMLElement) {
  const { node } = s.where;
  const br = el("div", { class: "bi-col" }), en = el("div", { class: "bi-col" });
  fill(host, el("div", { class: "bi-page" }, secHead(t(`Notícias: ${nodeName(s, node)}`, `News: ${nodeName(s, node)}`), () => s.v.run("NEWS"), "NEWS »"), el("div", { class: "bi-cols2" }, br, en),
    note(t("Imprensa geral (não é pesquisa): busca das palavras da indústria no fluxo do NEWS e na busca de notícias em inglês.", "General press (not research): the industry's words searched in the NEWS feed and in the English news search."))));
  let a: any[] = [], b: any[] = [];
  const rowOf = (rows: any[], i: number, n: number) => {
    const g = rows[i];
    const run = () => openStory(s.v, rows, i, newsPrefs());
    const menu = (): MenuItem[] => [{ label: t("Abrir", "Open"), run }, { label: t("Abrir no site", "Open on site"), disabled: !http(g.url), run: () => openUrl(g.url) }, { label: t("Copiar link", "Copy link"), disabled: !http(g.url), run: () => copy(g.url) }];
    return el("div", { class: "bi-row", role: "button", tabindex: "0", title: `${g.title}\n${g.publisher ?? ""}`, onclick: run, onkeydown: (e: KeyboardEvent) => rowKey(e, run, menu), oncontextmenu: (e: MouseEvent) => menuAt(e, menu()) },
      el("span", { class: "bi-rn" }, `${n})`), el("span", { class: "bi-rt" }, g.title), el("span", { class: "bi-rtime" }, dm(g.published_at ?? g.latest)));
  };
  const dm = (x: string | null) => (x ? new Intl.DateTimeFormat("pt-BR", { timeZone: settings.tz, day: "2-digit", month: "2-digit" }).format(new Date(x)) : "—");
  const draw = () => {
    if (done.br) fill(br, secHead(t(`Brasil (${a.length})`, `Brazil (${a.length})`)), ...(a.length ? a.map((_, i) => rowOf(a, i, i + 1)) : [emptyLine(t("Nenhuma notícia em 7 dias.", "No story in 7 days."))]));
    if (done.en) fill(en, secHead(t(`Em inglês (${b.length})`, `English (${b.length})`)), ...(b.length ? b.map((_, i) => rowOf(b, i, a.length + i + 1)) : [emptyLine(t("Nenhuma notícia encontrada.", "No story found."))]));
    s.setNumbers((n) => { const i = n - 1; if (a[i]) { openStory(s.v, a, i, newsPrefs()); return true; } if (b[i - a.length]) { openStory(s.v, b, i - a.length, newsPrefs()); return true; } return false; });
    s.status({ source: t("NEWS e busca de notícias", "NEWS and news search"), base: t(`${a.length + b.length} notícias`, `${a.length + b.length} stories`), badge: "fresh", badgeText: t("imprensa", "press") });
  };
  const done = { br: false, en: false };
  const run = async () => {
    fill(br, waitLine(t("as notícias do Brasil", "the Brazilian news")));
    fill(en, waitLine(t("as notícias em inglês", "the English news")));
    let info: any;
    try { info = await api<any>(`/api/bi/node/${node}`, { signal: s.v.signal }); } catch (e: any) { if (e?.name !== "AbortError" && s.alive()) { fill(br, errLine(e, () => void run())); fill(en); failed(s, e); } return; }
    if (!s.alive()) return;
    const words = String(info.news_q || s.node?.pt || "").split("|").filter((w: string) => w.trim().length >= 4).join("|") || (s.node?.pt ?? "");
    api<any>(`/api/news?${qs({ q: words, hours: 168, limit: 60 })}`, { signal: s.v.signal }).then((d) => { if (!s.alive()) return; a = d.groups ?? []; done.br = true; draw(); }, (e) => { if (e?.name !== "AbortError" && s.alive()) fill(br, errLine(e, () => void run())); });
    const name = s.node?.en ?? "";
    api<any>(`/api/krns/news?${qs({ q: `${name.replace(/[&]/g, " ").replace(/\s+/g, " ")} industry`.slice(0, 110) })}`, { signal: s.v.signal, timeoutMs: 45_000 }).then((d) => {
      if (!s.alive()) return;
      b = (d.items ?? []).map((x: any) => ({ key: x.url, title: x.title, url: x.url, summary: x.summary, publisher: x.source, published_at: x.published_at, tickers: [], topics: [] }));
      done.en = true;
      draw();
    }, (e) => { if (e?.name !== "AbortError" && s.alive()) fill(en, errLine(e, () => void run())); });
  };
  s.setRefresh(run);
  s.setExport(() => ({ name: `BI_news_${node}`, header: [t("Data", "Date"), t("Veículo", "Publisher"), t("Título", "Title"), "Link"], rows: [...a, ...b].map((g) => [g.published_at ?? g.latest ?? null, g.publisher, g.title, g.url]) }));
  void run();
}

// ------------------------------------------------------------------ AI reports

export function reportsPage(s: Screen, host: HTMLElement) {
  const { node } = s.where;
  const body = el("div", {});
  fill(host, el("div", { class: "bi-page" }, secHead(t(`Relatórios de IA${node ? `: ${nodeName(s, node)}` : ""}`, `AI Reports${node ? `: ${nodeName(s, node)}` : ""}`), () => s.v.run("RPT"), t("Biblioteca (RPT) »", "Library (RPT) »")), body,
    note(t("Escritos pela sua IA com os dados do terminal, a pedido seu; não são pesquisa publicada.", "Written by your AI from the terminal's data at your request; not published research."))));
  let rows: Report[] = [];
  const run = async () => {
    fill(body, waitLine());
    try {
      const [d, n] = await Promise.all([api<{ items: Report[] }>("/api/ai/report", { signal: s.v.signal }), node ? api<any>(`/api/bi/node/${node}`, { signal: s.v.signal }) : Promise.resolve(null)]);
      if (!s.alive()) return;
      const peers = n ? new Set<string>([...n.peers.br, ...n.peers.us]) : null;
      rows = (d.items ?? []).filter((r) => !peers || peers.has(r.security) || peers.has(`${r.security}.US`));
      fill(body, ...(rows.length ? rows.map((r, i) => reportRow(s, r, i + 1)) : [emptyLine(t("Nenhum relatório guardado para as empresas desta lista. RPT <ativo> mostra o orçamento de um novo.", "No stored report for this list's companies. RPT <security> quotes a new one."))]));
      s.status({ source: "RPT", base: t(`${rows.length} relatórios`, `${rows.length} reports`), badge: "fresh", badgeText: t("local", "local") });
    } catch (e: any) { if (e?.name !== "AbortError" && s.alive()) { fill(body, errLine(e, () => void run())); failed(s, e); } }
  };
  s.setNumbers((n) => (rows[n - 1] ? (s.v.run(`RPT ${rows[n - 1].id}`), true) : false));
  s.setRefresh(run);
  s.setExport(() => ({ name: "BI_reports", header: ["id", t("título", "title"), t("ativo", "security"), "status", t("atualizado", "updated")], rows: rows.map((r) => [r.id, r.title, r.security, r.status, r.updated]) }));
  void run();
}

// ------------------------------------------------------------------ collections ("Coverage | More »")

export function morePage(s: Screen, host: HTMLElement) {
  const links: { pt: string; en: string; dpt: string; den: string; run: () => void; view?: string }[] = [
    ...s.tax.views.map((x) => ({ pt: x.pt, en: x.en, run: () => s.go({ node: "", page: "research", view: x.id }), view: x.id,
      ...({ best: { dpt: "os mais relevantes de 14 dias, pelo tipo, recência, veículos e indústria", den: "the most relevant of 14 days, by kind, recency, outlets and industry" }, featured: { dpt: "seleção variada de 10 dias", den: "a varied selection of 10 days" },
        deep: { dpt: "artigos e análises longas de 60 dias", den: "papers and long analyses of 60 days" }, marque: { dpt: "relatórios periódicos de bancos centrais e agências", den: "flagship reports of central banks and agencies" },
        theme: { dpt: "itens ligados a um tema", den: "items tied to a theme" }, all: { dpt: "tudo, do mais novo ao mais antigo", den: "everything, newest first" }, saved: { dpt: "os que você salvou", den: "the ones you saved" } } as Record<string, { dpt: string; den: string }>)[x.id] ?? { dpt: "", den: "" } })),
    { pt: "BI Surveys", en: "BI Surveys", dpt: "Focus, SLOOS, BCE, Michigan, confiança e OCDE", den: "Focus, SLOOS, ECB, Michigan, confidence and OECD", run: () => s.go({ node: "", page: "surveys" }) },
    { pt: "Temas", en: "Themes", dpt: "22 temas com itens e séries", den: "22 themes with items and series", run: () => s.go({ node: "", page: "themes" }) },
    { pt: "Cobertura", en: "Coverage", dpt: "itens por setor, região, cobertura e tipo", den: "items by sector, region, coverage and kind", run: () => s.go({ node: "", page: "coverage" }) },
    { pt: "Key Data", en: "Key Data", dpt: "a última mudança de cada série", den: "the latest change of each series", run: () => s.go({ node: "", page: "keydata" }) },
    { pt: "Galeria de gráficos", en: "Chart gallery", dpt: "todas as séries em gráficos pequenos", den: "every series as a small chart", run: () => s.go({ node: "", page: "charts" }) },
    { pt: "Navegador de dados", en: "Data Browser", dpt: "tabelas, gráfico comparado e busca em outras fontes", den: "tables, overlay chart and search in other sources", run: () => s.go({ node: "", page: "data" }) },
    { pt: "Ouvir", en: "Watch/Listen", dpt: "podcasts públicos", den: "public podcasts", run: () => s.go({ node: "", page: "listen" }) },
    { pt: "Relatórios de IA", en: "AI Reports", dpt: "a sua biblioteca RPT", den: "your RPT library", run: () => s.go({ node: "", page: "reports" }) },
  ];
  const body = el("div", {});
  fill(host, el("div", { class: "bi-page" }, secHead(t("Coleções do BI", "BI collections")), body));
  const n: Record<string, number | string> = {};
  const draw = () => fill(body, ...links.map((x, i) => el("div", { class: "bi-row", role: "button", tabindex: "0", onclick: x.run, onkeydown: (e: KeyboardEvent) => rowKey(e, x.run) }, el("span", { class: "bi-rn" }, `${i + 1})`),
    el("span", { class: "bi-rt" }, L(x), el("span", { class: "bi-mut" }, ` ${t(x.dpt, x.den)}`)), el("span", { class: "bi-rtime" }, x.view && n[x.view] !== undefined ? String(n[x.view]) : ""))));
  draw();
  for (const x of links) if (x.view) api<any>(`/api/bi/research?${qs({ view: x.view, limit: 1 })}`, { signal: s.v.signal }).then((d) => { n[x.view!] = d.total; if (s.alive()) { draw(); if (x.view === "all") statusOf(s, d.meta, t("itens por coleção", "items per collection")); } }, (e) => { if (e?.name !== "AbortError" && s.alive()) { n[x.view!] = t("erro", "error"); draw(); } });
  s.setNumbers((k) => (links[k - 1] ? (links[k - 1].run(), true) : false));
  s.setExport(() => ({ name: "BI_collections", header: [t("coleção", "collection"), t("itens", "items")], rows: links.map((x) => [L(x), x.view ? n[x.view] ?? null : null]) }));
}

/** Poll the feeds of an industry (or all) now. */
export async function pollNow(node: string): Promise<void> {
  const r = await post<any>("/api/bi/poll", node ? { node } : {});
  toast(r.started ? t("Coleta iniciada", "Collection started") : t(`Coleta já em andamento: ${r.status?.pt ?? ""}`, `Collection already running: ${r.status?.en ?? ""}`));
}

// ------------------------------------------------------------------ AI view of an industry (BI <INDUSTRY> VIEW): bisectorai.ts

export { viewPage } from "./bisectorai";
