// TEAR: one-page printable tear sheet for a security, assembled from the endpoints DES, CHART, COMP, DIV and DOCS
// already use (no worker module of its own). "Exportar PDF" prints only the sheet (window.print on a light copy
// of it; the system dialog saves it as PDF). A B3 equity also gets the brapi v2 blocks of DESC (secbrief.ts: revenue
// by activity, control, next earnings, important news, fund money, insiders) and the multiples of the last fiscal
// years (v2 statistics, mode=history), added to the sheet as they arrive: the first draw never waits for them.
import { api, qs } from "../api";
import type { PricesV1 } from "../contracts.gen";
import { register } from "../command";
import { big, curSym, date, dateTime, num, pct, signClass, t } from "../format";
import type { View } from "../types";
import { el, loading, showError } from "../ui";
import "./tearsheet.css";
import * as brief from "./secbrief";

const SVG = "http://www.w3.org/2000/svg";
const N_DIVS = 8;
const N_DOCS = 6;

/** Optional sections: a failing source leaves its block empty instead of failing the sheet. */
const soft = <T>(p: Promise<T>) => p.catch((e: unknown) => ({ error: e instanceof Error ? e.message : String(e) }) as any);

function priceChart(bars: { date: string; close: number | null; adj_close?: number | null }[]): SVGSVGElement | HTMLElement {
  const pts = bars.map((b) => ({ d: b.date, y: b.adj_close ?? b.close })).filter((p): p is { d: string; y: number } => p.y != null);
  if (pts.length < 2) return el("div", { class: "muted" }, t("Sem histórico de preços", "No price history"));
  const w = 420, h = 150, padL = 40, padR = 8, padT = 8, padB = 18;
  const ys = pts.map((p) => p.y);
  const lo = Math.min(...ys), hi = Math.max(...ys), span = hi - lo || 1;
  const X = (i: number) => padL + (i / (pts.length - 1)) * (w - padL - padR);
  const Y = (y: number) => padT + ((hi - y) / span) * (h - padT - padB);
  const s = document.createElementNS(SVG, "svg");
  s.setAttribute("viewBox", `0 0 ${w} ${h}`);
  s.setAttribute("class", "tear-chart");
  const add = (tag: string, attrs: Record<string, string | number>, text?: string) => {
    const e = document.createElementNS(SVG, tag);
    for (const [k, val] of Object.entries(attrs)) e.setAttribute(k, String(val));
    if (text != null) e.textContent = text;
    s.append(e);
  };
  for (const f of [0, 0.5, 1]) {
    const yv = lo + span * f;
    add("line", { x1: padL, x2: w - padR, y1: Y(yv), y2: Y(yv), class: "grid" });
    add("text", { x: padL - 4, y: Y(yv) + 3, class: "tick", "text-anchor": "end" }, num(yv, 2));
  }
  for (const i of [0, Math.floor((pts.length - 1) / 2), pts.length - 1])
    add("text", { x: X(i), y: h - 4, class: "tick", "text-anchor": i === 0 ? "start" : i === pts.length - 1 ? "end" : "middle" }, date(pts[i].d));
  add("polyline", { points: pts.map((p, i) => `${X(i).toFixed(1)},${Y(p.y).toFixed(1)}`).join(" "), class: "line" });
  return s;
}

function kv(pairs: [string, string | Node][]): HTMLElement {
  return el("dl", { class: "tear-kv" }, ...pairs.flatMap(([k, val]) => [el("dt", {}, k), el("dd", {}, val)]));
}

function miniTable(head: string[], rows: (string | Node)[][], numCols: number[] = []): HTMLElement {
  return el("table", { class: "tear-t" },
    el("thead", {}, el("tr", {}, ...head.map((h, i) => el("th", { class: numCols.includes(i) ? "n" : "" }, h)))),
    el("tbody", {}, ...rows.map((r) => el("tr", {}, ...r.map((c, i) => el("td", { class: numCols.includes(i) ? "n" : "" }, c))))));
}

function description(sec: any, company: any, pro: any): string {
  const summary = pro?.data?.summaryProfile?.longBusinessSummary;
  if (summary) return summary;
  const c = company ?? {};
  const parts = [
    c.sector && `${t("Setor", "Sector")}: ${c.sector}`,
    c.city && `${t("Sede", "Headquarters")}: ${c.city}${c.uf ? `/${c.uf}` : ""}`,
    c.control && `${t("Controle", "Control")}: ${c.control}`,
    c.category && c.category,
    c.registered && `${t("Registro CVM desde", "CVM registration since")} ${date(c.registered)}`,
    (c.cnpj ?? sec.cnpj) && `CNPJ ${c.cnpj ?? sec.cnpj}`,
  ].filter(Boolean);
  return parts.length ? `${parts.join(" · ")}.` : t("Sem descrição na fonte.", "No description in the source.");
}

function ratios(target: any): HTMLElement {
  if (!target) return el("div", { class: "muted" }, t("Fundamentos indisponíveis (requer token brapi Pro)", "Fundamentals unavailable (needs a brapi Pro token)"));
  const x = (v: number | null | undefined) => (v == null ? "—" : `${num(v, 1)}x`);
  const p = (v: number | null | undefined) => (v == null ? "—" : pct(v, 1));
  return kv([
    [t("Valor de mercado", "Market cap"), big(target.market_cap)], ["EV", big(target.ev)],
    [t("P/L", "P/E"), x(target.pe)], [t("P/VP", "P/B"), x(target.pvp)], ["EV/EBITDA", x(target.ev_ebitda)],
    ["Dividend yield", p(target.dy)], ["ROE", p(target.roe)], ["ROIC", p(target.roic)],
    [t("Margem EBITDA", "EBITDA margin"), p(target.ebitda_margin)], [t("Margem líquida", "Net margin"), p(target.net_margin)],
    [t("Dív. líq./EBITDA", "Net debt/EBITDA"), x(target.net_debt_ebitda)],
  ]);
}

/** Print only the sheet: a light copy at the top of the document, everything else hidden by tearsheet.css. */
function printSheet(sheet: HTMLElement) {
  const root = el("div", { id: "tear-print-root" }, sheet.cloneNode(true));
  document.body.append(root);
  document.body.classList.add("tear-printing");
  // The printed copy is light: the root takes the light tokens for the duration of the print dialog.
  const html = document.documentElement, prev = html.dataset.theme;
  html.dataset.theme = "light";
  const done = () => {
    if (prev === undefined) delete html.dataset.theme; else html.dataset.theme = prev;
    document.body.classList.remove("tear-printing");
    root.remove();
    window.removeEventListener("afterprint", done);
  };
  window.addEventListener("afterprint", done);
  window.print();
}

register({
  name: "TEAR",
  aliases: ["TEARSHEET"],
  title: ["Tear sheet", "Tear sheet"],
  needsSecurity: true,
  usage: "<TICKER> TEAR",
  help: [
    "Tear sheet de uma página do ativo, para imprimir ou salvar em PDF: descrição (perfil da brapi Pro, ou o cadastro CVM), indicadores-chave (mesmo cálculo do COMP), gráfico de 1 ano (fechamento ajustado por proventos), proventos recentes com a soma de 12 meses e os últimos documentos entregues à CVM. Numa ação da B3 entram ainda, assim que chegam, os blocos da brapi v2: receita por atividade, controle e free float, próximo resultado, notícias importantes, dinheiro dos fundos, saldo dos insiders e os múltiplos dos últimos exercícios (P/L, P/VP, EV/EBITDA, DY, margem). 'Exportar PDF' abre a impressão só com a folha, em fundo claro; escolha 'Salvar como PDF' no diálogo do sistema. Cada bloco vem da sua fonte; se uma falhar, o bloco fica vazio e o resto da folha sai.",
    "One-page tear sheet of the security, to print or save as PDF: description (brapi Pro profile, or the CVM registry), key ratios (same computation as COMP), 1-year chart (dividend-adjusted close), recent dividends with the trailing-12-month sum and the latest CVM filings. A B3 equity also gets, as they arrive, the brapi v2 blocks: revenue by activity, control and free float, next earnings, important news, fund money, insider net flow and the multiples of the last fiscal years (P/E, P/B, EV/EBITDA, DY, margin). 'Export PDF' prints only the sheet, on a light background; pick 'Save as PDF' in the system dialog. Each block comes from its own source; if one fails, that block is left empty and the rest of the sheet still prints.",
  ],
  async render(v) {
    const tk = v.ctx.security!;
    loading(v, t("cadastro, preços, fundamentos, proventos e documentos", "registry, prices, fundamentals, dividends and filings"));
    try {
      const [sec, px, comp, pro, div, docs] = await Promise.all([
        api(`/api/security/${tk}`, { signal: v.signal }),
        soft(api<PricesV1>(`/api/prices/${tk}?${qs({ years: 1 })}`, { signal: v.signal })),
        soft(api(`/api/comps/${tk}?${qs({ n: 1 })}`, { signal: v.signal })),
        soft(api(`/api/pro/${tk}`, { signal: v.signal })),
        soft(api(`/api/div/${tk}`, { signal: v.signal })),
        soft(api(`/api/docs/${tk}`, { signal: v.signal })),
      ]);
      render(v, tk, { sec, px, comp, pro, div, docs });
    } catch (e) {
      showError(v, e);
    }
  },
});

function render(v: View, tk: string, d: Record<string, any>) {
  const s = d.sec.security ?? {};
  const q = d.sec.quote;
  const cur = curSym(s.currency);
  const yearAgo = new Date(Date.now() - 365 * 864e5).toISOString().slice(0, 10);
  const bars = (d.px.bars ?? []).filter((b: any) => b.date >= yearAgo);  // fixtures and some markets ignore ?years
  const first = bars.find((b: any) => (b.adj_close ?? b.close) != null), last = bars[bars.length - 1];
  const r1y = first && last ? (last.adj_close ?? last.close) / (first.adj_close ?? first.close) - 1 : null;
  const closes = bars.map((b: any) => b.close).filter((x: any) => x != null);
  const divs = (d.div.items ?? []).slice().sort((a: any, b: any) => (b.ex_date ?? "").localeCompare(a.ex_date ?? ""));
  const ttm = divs.filter((x: any) => (x.ex_date ?? "") > yearAgo).reduce((a: number, x: any) => a + (x.rate ?? 0), 0);
  const price = q?.price ?? last?.close ?? null;
  const name = s.name ?? d.sec.company?.name ?? tk;
  const sources = [q?.source, ...(d.px.sources ?? []), d.comp.source, d.div.source, d.docs.meta?.source].filter((x, i, a) => x && x !== "—" && a.indexOf(x) === i);

  const sheet = el("div", { class: "tear-sheet" },
    el("header", { class: "tear-head" },
      el("div", {}, el("div", { class: "tear-name" }, name), el("div", { class: "tear-sub" }, [tk, d.sec.company?.sector, s.mic].filter(Boolean).join(" · "))),
      el("div", { class: "tear-px" },
        el("div", { class: "tear-price" }, price == null ? "—" : `${cur} ${num(price, 2)}`),
        el("div", { class: `tear-chg ${signClass(q?.change_pct)}` }, q?.change_pct == null ? "" : `${q.change_pct > 0 ? "+" : ""}${num(q.change_pct, 2)}% ${t("no dia", "today")}`))),
    el("section", { class: "tear-blk tear-desc" }, el("div", { class: "sect" }, t("Descrição", "Description")), el("p", {}, description(s, d.sec.company, d.pro))),
    el("div", { class: "tear-grid" },
      el("section", { class: "tear-blk" }, el("div", { class: "sect" }, t("Indicadores-chave", "Key ratios")), ratios(d.comp.target)),
      el("section", { class: "tear-blk" },
        el("div", { class: "sect" }, t("Preço — 1 ano (ajustado)", "Price — 1 year (adjusted)")),
        priceChart(bars),
        kv([[t("Retorno 1 ano", "1-year return"), r1y == null ? "—" : `${r1y > 0 ? "+" : ""}${pct(r1y, 1)}`],
            [t("Mín.–máx. 1 ano", "1-year low–high"), closes.length ? `${num(Math.min(...closes), 2)} – ${num(Math.max(...closes), 2)}` : "—"]]))),
    el("div", { class: "tear-grid" },
      el("section", { class: "tear-blk" },
        el("div", { class: "sect" }, `${t("Proventos", "Dividends")} · ${t("soma 12m", "TTM")} ${cur} ${num(ttm, 4)}${price ? ` (${pct(ttm / price, 2)})` : ""}`),
        divs.length
          ? miniTable([t("Data-com", "Cum date"), t("Pagamento", "Payment"), t("Tipo", "Type"), `${cur}/${t("ação", "share")}`],
                      divs.slice(0, N_DIVS).map((x: any) => [date(x.ex_date), date(x.pay_date), x.label ?? "—", num(x.rate, 4)]), [3])
          : el("div", { class: "muted tear-pad" }, d.div.error ?? t("Nenhum provento", "No dividends"))),
      el("section", { class: "tear-blk" },
        el("div", { class: "sect" }, t("Últimos documentos (CVM)", "Latest filings (CVM)")),
        (d.docs.items ?? []).length
          ? miniTable([t("Entrega", "Filed"), t("Categoria", "Category"), t("Assunto", "Subject")],
                      d.docs.items.slice(0, N_DOCS).map((x: any) => [date(x.delivered), x.category ?? "—", x.subject || x.type || "—"]))
          : el("div", { class: "muted tear-pad" }, d.docs.error ?? t("Nenhum documento", "No filings")))),
    el("footer", { class: "tear-foot" },
      `${t("Fontes", "Sources")}: ${sources.join(" · ") || "—"} · ${t("gerado em", "generated")} ${dateTime(new Date().toISOString())} · PersonalBB`));

  v.tool.replaceChildren(el("button", { class: "btn sm", title: t("Imprime só a folha; escolha 'Salvar como PDF'", "Prints only the sheet; pick 'Save as PDF'"),
                                         onclick: () => printSheet(sheet) }, t("Exportar PDF", "Export PDF")));
  v.subtitle(name);
  v.body.replaceChildren(el("div", { class: "tear-wrap" }, sheet));
  if (brief.isB3(tk) && !s.market) fillBrief(v, tk, sheet, sheet.querySelector("footer")!);
  v.status({ source: sources.join(" + ") || "—", ingested: q?.ingested_at ?? null, base: t("preço ajustado por proventos", "dividend-adjusted price") });
}

/** brapi v2 blocks, inserted before the footer as each arrives (none = nothing added). */
function fillBrief(v: View, tk: string, sheet: HTMLElement, foot: HTMLElement) {
  const p1 = (x: number | null | undefined) => (x == null ? "—" : pct(x, 1));
  const sg = (x: number | null | undefined, fmt: (y: number) => string) => (x == null ? "—" : el("span", { class: signClass(x) }, `${x > 0 ? "+" : x < 0 ? "−" : ""}${fmt(Math.abs(x))}`));
  const blk = (title: string, ...kids: (Node | null)[]) => el("section", { class: "tear-blk" }, el("div", { class: "sect" }, title), ...kids.filter((k): k is Node => !!k));
  const muted = (x: string) => el("div", { class: "muted tear-pad" }, x);
  // two rows of two blocks + the multiples history; slots keep the order whatever arrives first
  const rows = [el("div", { class: "tear-grid" }), el("div", { class: "tear-grid" }), el("div", {})];
  const slots: (HTMLElement | null)[][] = [[null, null], [null, null], [null]];
  const put = (r: number, i: number, node: HTMLElement | null) => {
    if (v.signal.aborted || !node) return;
    slots[r][i] = node;
    rows[r].replaceChildren(...slots[r].filter((x): x is HTMLElement => !!x));
    if (!rows[r].isConnected) sheet.insertBefore(rows[r], [rows[r + 1], rows[r + 2]].find((x) => x?.isConnected) ?? foot);
  };
  void brief.revenue(tk).then((r) => put(0, 0, r && blk(`${t("Receita por atividade", "Revenue by activity")} · ${r.lookThrough ? t("carteira do fundo", "fund portfolio") : `${t("exercício", "FY")} ${r.year ?? "—"}`}`,
    miniTable([t("Atividade", "Activity"), t("Parte", "Share"), t("Cresc. a/a", "YoY growth")],
      r.acts.slice(0, 5).map((a) => [a.label, p1(a.share), sg(a.growth, (y) => pct(y, 1))]), [1, 2]))));
  void brief.control(tk).then((c) => put(0, 1, c && blk(t("Controle acionário", "Shareholder control"),
    kv([[t("Tipo", "Type"), brief.controlLabel(c.type) + (c.agreement ? t(" (acordo de acionistas)", " (shareholder agreement)") : "")],
        [t("Controlador", "Controller"), c.controllers.slice(0, 3).join(", ") || (c.largest ? `${c.largest} (${p1(c.largestPct)})` : "—")],
        [t("Controle ON / total", "Control voting / total"), `${p1(c.votingPct)} / ${p1(c.totalPct)}`],
        ["Free float", p1(c.freeFloat)],
        [t("Fonte", "Source"), `${c.fallback ? "CVM FRE" : "brapi v2 (FRE)"}${c.asOf ? ` · ${date(c.asOf)}` : ""}`]]))));
  const ernNews = { e: undefined as brief.ErnBrief | null | undefined, n: undefined as Awaited<ReturnType<typeof brief.news>> | undefined };
  const drawEn = () => {
    if (ernNews.e === undefined || ernNews.n === undefined || (!ernNews.e && !ernNews.n)) return;
    const e = ernNews.e, n = ernNews.n;
    put(1, 0, blk(t("Próximo resultado e notícias", "Next earnings and news"),
      e ? kv([[e.next ? `${e.next.kind}${e.next.period ? ` ${e.next.period}` : ""}` : t("Próximo resultado", "Next earnings"),
               e.next ? `${date(e.next.date)}${e.next.status ? ` (${e.next.status})` : ""}` : "—"],
              [t("Último entregue", "Last filed"), e.last ? `${date(e.last.date)}${e.last.period ? ` · ${e.last.period}` : ""}` : "—"]]) : null,
      n ? miniTable([t("Data", "Date"), t("Imp.", "Imp."), t("Manchete", "Headline")],
        n.items.map((x) => [date(x.at), x.importance != null ? `${x.importance}/5` : "—", `${x.event ? `[${x.event}] ` : ""}${x.title}`]), [1])
        : muted(t("Sem notícias", "No news"))));
  };
  void brief.earnings(tk).then((e) => { ernNews.e = e; drawEn(); });
  void brief.news(tk).then((n) => { ernNews.n = n; drawEn(); });
  const fi = { f: undefined as brief.FundsBrief | null | undefined, i: undefined as brief.InsBrief | null | undefined };
  const drawFi = () => {
    if (fi.f === undefined || fi.i === undefined || (!fi.f && !fi.i)) return;
    const f = fi.f, x = fi.i;
    put(1, 1, blk(t("Fundos e insiders", "Funds and insiders"), kv([
      ...(f ? [[t("Dinheiro dos fundos", "Fund money"), `R$ ${big(f.value)}${f.funds != null ? ` · ${num(f.funds, 0)} ${t("fundos", "funds")}` : ""}`],
               [t("Variação no mês", "Month's change"), sg(f.change, (y) => `R$ ${big(y)}`)],
               [t("Carteiras CVM de", "CVM portfolios of"), date(f.month)]] as [string, string | Node][] : []),
      ...(x ? [[t(`Insiders: saldo ${x.months}M`, `Insiders: net ${x.months}M`), sg(x.net, (y) => `R$ ${big(y)}`)],
               [t("Compras / vendas", "Buys / sells"), `${x.buys} / ${x.sells}`]] as [string, string | Node][] : [])])));
  };
  void brief.funds(tk).then((f) => { fi.f = f; drawFi(); });
  void brief.insiders(tk).then((x) => { fi.i = x; drawFi(); });
  const mx = (y: number | null) => (y == null ? "—" : `${num(y, 1)}x`);
  void brief.statHistory(tk).then((h) => put(2, 0, h && el("section", { class: "tear-blk" },
    el("div", { class: "sect" }, t("Múltiplos por exercício (brapi v2, preço do fim do exercício)", "Multiples by fiscal year (brapi v2, fiscal year-end price)")),
    miniTable([t("Exercício", "FY"), t("P/L", "P/E"), t("P/VP", "P/B"), "EV/EBITDA", "DY", t("Margem líq.", "Net margin"), t("Valor de mercado", "Market cap")],
      h.map((r) => [r.year, mx(r.pe), mx(r.pb), mx(r.evEbitda), r.dy == null ? "—" : pct(r.dy, 1), r.margin == null ? "—" : pct(r.margin, 1), r.mcap == null ? "—" : big(r.mcap)]),
      [1, 2, 3, 4, 5, 6]))));
}
