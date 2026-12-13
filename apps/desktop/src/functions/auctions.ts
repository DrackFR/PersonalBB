// AUCT (worker: auctions.py; sources treasury_auctions.py, selic_leiloes.py). Government bond auctions:
//   US   — US Treasury results (FiscalData history + TreasuryDirect for the last weeks and the calendar): bid-to-cover
//          (recomputed and checked), indirect/direct/primary-dealer shares, high vs median; demand per security.
//   MAT  — US marketable debt outstanding by maturity (MSPD): the maturity wall.
//   BR   — Tesouro Nacional (BCB Selic open data): offered vs accepted, average/cut-off rate and PU, financial volume;
//          demand per title over time; volume sold by maturity year.
// No tail (no when-issued yield in the free data) and no Brazilian bid-to-cover (Selic has no bid quantity): the
// panel says so instead of approximating them.
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, pct, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { card, kpi, lineChart } from "./altdata";
import { catChart } from "./catchart";
import { seg } from "./macrokit";

const TABS = ["US", "MAT", "BR"] as const;
type Tab = (typeof TABS)[number];
const US_TYPES = ["", "Bill", "CMB", "Note", "Bond", "TIPS", "FRN"];
const YEARS = ["1", "2", "5", "10"];
// Chart colours: the categorical series tokens (altdata lineChart and catChart resolve var() and follow the theme).
const C = { a: "var(--series-2)", b: "var(--series-6)", c: "var(--series-1)", d: "var(--series-3)", e: "var(--series-5)", f: "var(--series-4)", g: "var(--text-muted)" };
const CLASS_COLORS: Record<string, string> = {
  "Bills Maturity Value": C.a, Notes: C.b, Bonds: C.c, "Inflation-Protected Securities": C.d, "Floating Rate Notes": C.f,
};
const TITLE_COLORS: Record<string, string> = { LTN: C.a, "NTN-F": C.b, "NTN-B": C.d, LFT: C.c };
const split = (s: string) => { const [pt, en] = s.split("|"); return t(pt, en ?? pt); };
const bn = (x: number | null | undefined) => (x == null ? "—" : `${num(x / 1e9, 1)}`);
const mark = (ok: boolean | null | undefined) =>
  ok == null ? el("span", { class: "w2-muted" }, "—") : el("span", { class: ok ? "w2-ok" : "w2-bad" }, ok ? "✓" : "✗");
const vsAvg = (x: number | null | undefined, avg: number | null | undefined, d = 2) =>
  x == null ? "—" : avg == null ? num(x, d) : `${num(x, d)} (${x >= avg ? "+" : ""}${num(x - avg, d)})`;
const notes = (ns: string[]) => ns.map((n) => el("div", { class: "alt-note" }, "• " + split(n)));
const srcLine = (d: any, extra?: Node | null) => el("div", { class: "alt-src" },
  el("span", {}, `${t("Fonte", "Source")}: ${d.source}`), d.url ? el("a", { href: d.url, target: "_blank", rel: "noreferrer" }, "↗") : null,
  d.ingested_at ? el("span", {}, `· ${t("ingerido", "ingested")} ${date(d.ingested_at)} ${String(d.ingested_at).slice(11, 16)}`) : null,
  d.stale ? el("span", { class: "alt-err" }, t("· cópia antiga (falha na atualização)", "· old copy (refresh failed)")) : null, extra ?? null);

function select(values: string[], cur: string, label: (x: string) => string, on: (x: string) => void, title: string) {
  const s = el("select", { class: "alt-sel", title }, ...values.map((x) => el("option", { value: x, selected: x === cur }, label(x)))) as HTMLSelectElement;
  s.addEventListener("change", () => on(s.value));
  return s;
}

register({
  name: "AUCT",
  title: ["Leilões de títulos públicos (EUA e Brasil)", "Government bond auctions (US and Brazil)"],
  usage: "AUCT [US | MAT | BR]",
  tails: [...TABS],
  examples: ["AUCT", "AUCT BR", "AUCT MAT"],
  aliases: ["AUTOR"],
  help: [
    "Leilões do Tesouro americano e do Tesouro Nacional. US: resultados (FiscalData para o histórico, TreasuryDirect para as últimas semanas e o calendário), bid-to-cover recalculado e conferido com o publicado, participação de indirect/direct/primary dealers no competitivo, máxima vs mediana, % alocado na máxima, demanda por título ao longo do tempo e o próximo calendário. O tail não é calculado: o rendimento when-issued das 13h não é publicado nessas fontes. MAT: dívida negociável em circulação por vencimento (MSPD, mensal). BR: leilões do Tesouro Nacional (dados abertos Selic/BCB): quantidade ofertada e aceita, taxa média e de corte, PU, volume financeiro, demanda por título e volume vendido por ano de vencimento. A Selic não publica a quantidade demandada, então não há bid-to-cover brasileiro — mostramos aceito/ofertado.",
    "US Treasury and Tesouro Nacional auctions. US: results (FiscalData for the history, TreasuryDirect for the last weeks and the calendar), bid-to-cover recomputed and checked against the published one, indirect/direct/primary-dealer shares of the competitive award, high vs median, % allotted at the high, demand per security over time and the upcoming calendar. The tail is not computed: the 1 pm when-issued yield is not published by these sources. MAT: marketable debt outstanding by maturity (MSPD, monthly). BR: Tesouro Nacional auctions (BCB Selic open data): quantity offered and accepted, average and cut-off rate, PU, financial volume, demand per title and volume sold by maturity year. Selic does not publish the quantity bid, so there is no Brazilian bid-to-cover — accepted/offered is shown instead.",
  ],
  async render(v) {
    const tab: Tab = (TABS as readonly string[]).includes(v.ctx.tails[0]?.toUpperCase()) ? (v.ctx.tails[0].toUpperCase() as Tab) : "US";
    const opt = (k: string, d: string) => { const i = v.ctx.tails.indexOf(k); return i >= 0 ? v.ctx.tails[i + 1] ?? d : d; };
    const go = (tb: Tab, extra: string[] = []) => v.retail([tb, ...extra]);
    const tabs = seg(TABS.map((x) => ({ label: { US: t("EUA", "US"), MAT: t("EUA vencimentos", "US maturities"), BR: t("Brasil", "Brazil") }[x],
      on: x === tab, run: () => go(x) })));
    const root = el("div", { class: "alt-root" });
    v.body.replaceChildren(root);
    if (tab === "US") {
      const years = opt("Y", "2"), type = opt("T", "");
      v.tool.replaceChildren(tabs,
        select(YEARS, years, (x) => `${x}${t("a", "y")}`, (x) => go("US", ["Y", x, ...(type ? ["T", type] : [])]), t("Anos de histórico", "Years of history")),
        select(US_TYPES, type, (x) => x || t("todos", "all"), (x) => go("US", ["Y", years, ...(x ? ["T", x] : [])]), t("Tipo", "Type")));
      return renderUS(v, root, years, type);
    }
    if (tab === "MAT") {
      v.tool.replaceChildren(tabs);
      return renderMat(v, root);
    }
    const years = opt("Y", "2"), aud = opt("A", "all"), off = opt("O", "all");
    const keep = (k: string, x: string) => ["Y", k === "Y" ? x : years, "A", k === "A" ? x : aud, "O", k === "O" ? x : off];
    v.tool.replaceChildren(tabs,
      select(YEARS, years, (x) => `${x}${t("a", "y")}`, (x) => go("BR", keep("Y", x)), t("Anos de histórico", "Years of history")),
      select(["all", "market", "dealers"], aud, (x) => ({ all: t("todo público", "all audiences"), market: t("todo o mercado", "whole market"), dealers: t("só dealers", "dealers only") }[x] ?? x),
        (x) => go("BR", keep("A", x)), t("Público", "Audience")),
      select(["all", "sale", "buyback", "exchange"], off, (x) => ({ all: t("todas ofertas", "all offers"), sale: t("venda", "sale"), buyback: t("compra (recompra)", "buyback"), exchange: t("troca", "exchange") }[x] ?? x),
        (x) => go("BR", keep("O", x)), t("Tipo de oferta", "Offer type")));
    return renderBR(v, root, years, aud, off);
  },
});

// ------------------------------------------------------------------ US

async function renderUS(v: View, root: HTMLElement, years: string, type: string) {
  loading(v, "FiscalData + TreasuryDirect");
  let d: any;
  try {
    d = await api(`/api/auct/us?${qs({ years, type: type || undefined })}`, { signal: v.signal });
  } catch (e) { return showError(v, e); }
  v.body.replaceChildren(root);
  v.status({ source: d.source, ingested: d.ingested_at, ...sourceBadge(d.source, d.ingested_at, 30, d.stale) });
  const res = d.auctions.filter((r: any) => r.has_results);
  const lastA = res[0];
  const chartBox = el("div");
  const showDemand = (key: string) => {
    const pts: any[] = d.demand[key] ?? [];
    const dates = pts.map((p) => p.date);
    const b1 = lineChart(v, 200, [{ name: "bid-to-cover", color: C.a, dates, values: pts.map((p) => p.btc) }], (x) => num(x, 2));
    const b2 = lineChart(v, 200, [
      { name: "indirect %", color: C.b, dates, values: pts.map((p) => p.indirect_pct) },
      { name: "direct %", color: C.d, dates, values: pts.map((p) => p.direct_pct) },
      { name: t("primary dealers %", "primary dealers %"), color: C.e, dates, values: pts.map((p) => p.dealers_pct) },
    ], (x) => `${num(x, 0)}%`);
    fill(chartBox, card(`${t("Demanda", "Demand")} — ${key} · ${pts.length} ${t("leilões", "auctions")}`,
      el("div", { class: "alt-grid2" }, b1.wrap, b2.wrap)));
    requestAnimationFrame(() => { b1.draw(); b2.draw(); });
  };
  const sumCols: Col<any>[] = [
    { key: "key", label: t("Título", "Security") },
    { key: "count", label: "N", num: true },
    { key: "last_date", label: t("Último", "Last"), fmt: date },
    { key: "btc", label: t("BTC (vs média)", "BTC (vs avg)"), num: true, fmt: (x, r) => vsAvg(x, r.btc_avg),
      headTitle: t("Bid-to-cover do último leilão e diferença para a média dos 6 anteriores", "Last auction's bid-to-cover and its difference to the mean of the previous 6") },
    { key: "indirect_pct", label: t("Indirect % (vs média)", "Indirect % (vs avg)"), num: true, fmt: (x, r) => vsAvg(x, r.indirect_avg, 1) },
    { key: "dealers_pct", label: t("Dealers % (vs média)", "Dealers % (vs avg)"), num: true, fmt: (x, r) => vsAvg(x, r.dealers_avg, 1),
      headTitle: t("Fatia alta dos primary dealers = demanda fraca do resto do mercado", "A high primary-dealer share = weak demand from the rest of the market") },
    { key: "high", label: t("Máxima", "High"), num: true, fmt: (x, r) => (x == null ? "—" : `${num(x, 3)}${r.rate_basis === "discount margin" ? "" : "%"}`),
      title: (r) => r.rate_basis },
  ];
  const upCols: Col<any>[] = [
    { key: "auction_date", label: t("Leilão", "Auction"), fmt: date },
    { key: "type", label: t("Tipo", "Type") },
    { key: "term", label: t("Prazo", "Term") },
    { key: "reopening", label: t("Reab.", "Reopen"), fmt: (x) => (x ? t("sim", "yes") : "") },
    { key: "offering", label: t("Oferta US$ bi", "Offering US$ bn"), num: true, fmt: (x) => (x == null ? t("a anunciar", "TBA") : bn(x)) },
    { key: "issue_date", label: t("Emissão", "Issue"), fmt: date },
    { key: "maturity_date", label: t("Vencimento", "Maturity"), fmt: date },
    { key: "cusip", label: "CUSIP" },
  ];
  const cols: Col<any>[] = [
    { key: "auction_date", label: t("Data", "Date"), fmt: date },
    { key: "type", label: t("Tipo", "Type") },
    { key: "term", label: t("Prazo", "Term"), title: (r) => (r.original_term && r.original_term !== r.term ? `${t("original", "original")} ${r.original_term}` : undefined) },
    { key: "reopening", label: "R", fmt: (x) => (x ? "R" : ""), headTitle: t("Reabertura", "Reopening") },
    { key: "offering", label: t("Oferta bi", "Offer bn"), num: true, fmt: bn },
    { key: "btc", label: "BTC", num: true, fmt: (x) => num(x, 2) },
    { key: "btc_computed", label: t("BTC calc.", "BTC calc."), num: true, fmt: (x) => num(x, 3),
      headTitle: t("Ofertado ÷ aceito, sem as adições do SOMA fora da oferta", "Tendered ÷ accepted, without SOMA add-ons outside the offering") },
    { key: "btc_check", label: "✓", fmt: (x) => mark(x), raw: (r) => (r.btc_check == null ? "" : r.btc_check ? "ok" : "diff") },
    { key: "high", label: t("Máxima", "High"), num: true, fmt: (x) => num(x, 3), title: (r) => r.rate_basis },
    { key: "median", label: t("Mediana", "Median"), num: true, fmt: (x) => num(x, 3) },
    { key: "high_minus_median_bp", label: t("Máx−med bp", "High−med bp"), num: true, fmt: (x) => num(x, 1) },
    { key: "allotted_at_high", label: t("% na máx.", "% at high"), num: true, fmt: (x) => num(x, 1) },
    { key: "indirect_pct", label: "Ind %", num: true, fmt: (x) => num(x, 1) },
    { key: "direct_pct", label: "Dir %", num: true, fmt: (x) => num(x, 1) },
    { key: "dealers_pct", label: "PD %", num: true, fmt: (x) => num(x, 1) },
    { key: "cusip", label: "CUSIP" },
    { key: "source", label: t("Fonte", "Source"), fmt: (x) => (x === "TreasuryDirect" ? "TD" : "FD") },
  ];
  const ck = d.checks;
  fill(root,
    el("div", { class: "alt-kpis" },
      kpi(t("Último leilão", "Last auction"), lastA ? date(lastA.auction_date) : "—", lastA ? `${lastA.type} ${lastA.term}` : ""),
      kpi(t("BTC último", "Last BTC"), num(lastA?.btc, 2), lastA ? `${t("calc.", "calc.")} ${num(lastA.btc_computed, 3)}` : ""),
      kpi(t("Próximos", "Upcoming"), String(d.upcoming.length), d.upcoming[0] ? `${date(d.upcoming[0].auction_date)} ${d.upcoming[0].type} ${d.upcoming[0].term}` : ""),
      kpi(t("BTC conferidos", "BTC checked"), `${ck.btc_checked - ck.btc_mismatch.length}/${ck.btc_checked}`,
        ck.btc_mismatch.length ? t(`${ck.btc_mismatch.length} divergentes`, `${ck.btc_mismatch.length} mismatches`) : t("todos batem (±0,005)", "all match (±0.005)"),
        ck.btc_mismatch.length ? "down" : "up"),
      kpi(t("Fatias conferidas", "Shares checked"), `${ck.shares_checked - ck.shares_mismatch}/${ck.shares_checked}`, "PD + direct + indirect = comp."),
      kpi("Tail", t("n/d", "n/a"), t("sem rendimento WI", "no WI yield"), "", split(d.notes[0]))),
    ...d.errors.map((e: string) => el("div", { class: "alt-note alt-err" }, e)),
    card(t("Próximos leilões (TreasuryDirect)", "Upcoming auctions (TreasuryDirect)"),
      d.upcoming.length ? el("div", { class: "w2-tbl" }, table(d.upcoming, upCols, { sortable: true }))
        : el("div", { class: "alt-note" }, t("Nenhum leilão anunciado.", "No auction announced."))),
    card(t("Demanda por título — clique numa linha para o gráfico", "Demand by security — click a row for the chart"),
      el("div", { class: "w2-tbl" }, table(d.summary, sumCols, { sortable: true, onRow: (r) => showDemand(r.key) }))),
    chartBox,
    card(`${t("Leilões", "Auctions")} (${d.count}${d.count > d.auctions.length ? ` · ${t("mostrando", "showing")} ${d.auctions.length}` : ""})`,
      el("div", { class: "w2-tbl tall" }, table(d.auctions, cols, { sortable: true, rowClass: (r) => (r.has_results ? "" : "w2-muted") }))),
    ...notes(d.notes),
    srcLine(d, el("a", { href: d.url_td, target: "_blank", rel: "noreferrer" }, "TreasuryDirect ↗")));
  const first = d.summary.find((s: any) => s.key === "Note 10-Year") ?? d.summary[0];
  if (first) showDemand(first.key);
  v.setExport(() => tableExport("auct_us", d.auctions, cols));
}

// ------------------------------------------------------------------ US maturities

async function renderMat(v: View, root: HTMLElement) {
  loading(v, "FiscalData MSPD");
  let d: any;
  try {
    d = await api(`/api/auct/us/maturities`, { signal: v.signal });
  } catch (e) { return showError(v, e); }
  v.body.replaceChildren(root);
  v.status({ source: d.source, ingested: d.ingested_at, ...sourceBadge(d.source, d.ingested_at, 24 * 60, d.stale) });
  const classes: string[] = d.classes;
  const short = (c: string) => ({ "Bills Maturity Value": "Bills", "Inflation-Protected Securities": "TIPS", "Floating Rate Notes": "FRN" }[c] ?? c);
  const bars = (rows: any[]) => classes.map((c) => ({ name: short(c), color: CLASS_COLORS[c] ?? C.g, kind: "bar" as const,
                                                       values: rows.map((r) => r.by_class[c] ?? null) }));
  const fmtBn = (x: number) => (Math.abs(x) >= 1000 ? `${num(x / 1000, 1)}T` : num(x, 0));
  const checks = Object.entries(d.check ?? {}) as [string, any][];
  const yCols: Col<any>[] = [{ key: "period", label: t("Ano", "Year") },
    ...classes.map((c) => ({ key: c, label: short(c), num: true, fmt: (_: any, r: any) => num(r.by_class[c], 1), raw: (r: any) => r.by_class[c] ?? null })),
    { key: "total", label: "Total", num: true, fmt: (x: number) => num(x, 1) }];
  const all = [...d.months, ...d.years];
  fill(root,
    el("div", { class: "alt-kpis" },
      kpi(t("Data-base", "As of"), date(d.record_date), "MSPD"),
      kpi(t("Em circulação", "Outstanding"), `US$ ${num(d.total_bn / 1000, 2)} tri`.replace(" tri", t(" tri", "T")), t("títulos a vencer", "unmatured securities")),
      kpi(t("Vence em 12 meses", "Due in 12 months"), `US$ ${num(d.next_12m_bn / 1000, 2)}${t(" tri", "T")}`, pct(d.next_12m_bn / d.total_bn, 1)),
      kpi(t("Conferência", "Check"), checks.every(([, c]) => c.ok) ? "✓" : "✗",
        t("soma por CUSIP = subtotal 'a vencer' de cada classe", "sum by CUSIP = each class's 'unmatured' subtotal"), checks.every(([, c]) => c.ok) ? "up" : "down")),
    card(t("Vencimentos por mês (US$ bi)", "Maturities by month (US$ bn)"), catChart(d.months.map((r: any) => r.period.slice(2)), bars(d.months), fmtBn, { height: 230 })),
    card(t("Depois: por ano (US$ bi)", "After that: by year (US$ bn)"), catChart(d.years.map((r: any) => r.period), bars(d.years), fmtBn, { height: 200 })),
    card(t("Tabela", "Table"), el("div", { class: "w2-tbl" }, table(all, yCols, { sortable: false }))),
    el("div", { class: "alt-note" }, "• " + split(d.note)),
    srcLine(d));
  v.setExport(() => tableExport("auct_us_maturities", all, yCols));
}

// ------------------------------------------------------------------ BR

async function renderBR(v: View, root: HTMLElement, years: string, audience: string, offer: string) {
  loading(v, "BCB Selic");
  let d: any;
  try {
    d = await api(`/api/auct/br?${qs({ years, audience, offer })}`, { signal: v.signal });
  } catch (e) { return showError(v, e); }
  v.body.replaceChildren(root);
  v.status({ source: d.source, ingested: d.ingested_at, ...sourceBadge(d.source, d.ingested_at, 120, d.stale) });
  const offerLbl = (x: string) => ({ sale: t("venda", "sale"), buyback: t("compra", "buyback"), exchange: t("troca", "exchange") }[x] ?? x);
  const cols: Col<any>[] = [
    { key: "date", label: t("Data", "Date"), fmt: date },
    { key: "title", label: t("Título", "Title") },
    { key: "maturity", label: t("Vencimento", "Maturity"), fmt: date },
    { key: "offer", label: t("Oferta", "Offer"), fmt: offerLbl },
    { key: "audience", label: t("Público", "Audience"), fmt: (x) => (x === "SomenteDealerApto" ? "dealers" : t("mercado", "market")) },
    { key: "offered", label: t("Ofertado", "Offered"), num: true, fmt: (x) => big(x, 1) },
    { key: "accepted", label: t("Aceito", "Accepted"), num: true, fmt: (x) => big(x, 1) },
    { key: "accept_ratio", label: t("Aceito/ofert.", "Acc./offered"), num: true, fmt: (x) => pct(x, 0) },
    { key: "accepted_2", label: t("2ª rodada", "2nd round"), num: true, fmt: (x) => big(x, 1) },
    { key: "rate_avg", label: t("Taxa média", "Avg rate"), num: true, fmt: (x) => num(x, 4) },
    { key: "rate_cut", label: t("Taxa corte", "Cut-off rate"), num: true, fmt: (x) => num(x, 4) },
    { key: "pu_cut", label: t("PU corte", "Cut-off PU"), num: true, fmt: (x) => num(x, 6) },
    { key: "financial_mm", label: t("Financeiro R$ mi", "Volume R$ mm"), num: true, fmt: (x) => num(x, 1) },
    { key: "notice", label: t("Edital", "Notice") },
  ];
  const last: any[] = d.last;
  const lastFin = last.reduce((a, r) => a + (r.financial_mm || 0), 0);
  const titles = Object.keys(d.demand);
  const chartBox = el("div");
  const show = (title: string) => {
    const pts: any[] = d.demand[title] ?? [];
    const dates = pts.map((p) => p.date);
    const b1 = lineChart(v, 200, [{ name: t("volume R$ mi", "volume R$ mm"), color: TITLE_COLORS[title] ?? C.a, dates, values: pts.map((p) => p.financial_mm), bars: true }], (x) => num(x, 0));
    const b2 = lineChart(v, 200, [{ name: t("aceito/ofertado %", "accepted/offered %"), color: C.b, dates, values: pts.map((p) => (p.accept_ratio == null ? null : p.accept_ratio * 100)) }], (x) => `${num(x, 0)}%`);
    const b3 = lineChart(v, 200, [{ name: t("taxa de corte (média ponderada)", "cut-off rate (weighted mean)"), color: C.a, dates, values: pts.map((p) => p.rate_cut_w) }], (x) => num(x, 2));
    fill(chartBox, card(el("span", { class: "alt-hrow" }, `${t("Demanda", "Demand")} — ${title}`,
        ...titles.map((x) => el("button", { class: `chip ${x === title ? "on" : ""}`, onclick: () => show(x) }, x))),
      el("div", { class: "alt-grid2" }, b1.wrap, b2.wrap, b3.wrap),
      el("div", { class: "alt-note" }, t("Só vendas ao mercado todo; um ponto por data de leilão (todos os vencimentos somados).",
        "Sales to the whole market only; one point per auction date (all maturities added up)."))));
    requestAnimationFrame(() => { b1.draw(); b2.draw(); b3.draw(); });
  };
  const wallTitles = [...new Set(d.wall.flatMap((w: any) => Object.keys(w.by_title)))] as string[];
  fill(root,
    el("div", { class: "alt-kpis" },
      kpi(t("Último leilão", "Last auction"), date(d.last_date), `${last.length} ${t("vencimentos", "maturities")}`),
      kpi(t("Financeiro do último", "Last volume"), `R$ ${num(lastFin / 1000, 2)} bi`, t("1ª + 2ª rodada", "1st + 2nd round")),
      kpi(t("Leilões na janela", "Auction lines in window"), String(d.count), `${d.years} ${t("anos", "years")}`),
      kpi("Bid-to-cover", t("n/d", "n/a"), t("Selic não publica demanda", "Selic publishes no bids"), "", split(d.notes[0]))),
    card(`${t("Último leilão", "Last auction")} — ${date(d.last_date)}`, el("div", { class: "w2-tbl" }, table(last, cols, { sortable: true }))),
    chartBox,
    d.wall.length ? card(t("Volume vendido por ano de vencimento (R$ bi) — emissão na janela, não estoque", "Volume sold by maturity year (R$ bn) — issuance in the window, not the stock"),
      catChart(d.wall.map((w: any) => w.year), wallTitles.map((x) => ({ name: x, color: TITLE_COLORS[x] ?? C.g, kind: "bar" as const,
        values: d.wall.map((w: any) => w.by_title[x] ?? null) })), (x) => num(x, 0), { height: 220 })) : null,
    card(`${t("Leilões", "Auctions")} (${d.count})`, el("div", { class: "w2-tbl tall" }, table(d.auctions, cols, { sortable: true, rowClass: (r) => (r.awarded ? "" : "w2-muted") }))),
    ...notes(d.notes),
    srcLine(d));
  if (titles.length) show(titles.includes("NTN-B") ? "NTN-B" : titles[0]);
  v.setExport(() => tableExport("auct_br", d.auctions, cols));
}
