// LIQ (liquidity) and FLOW (investor / FX flow). Worker: liquidity.py (/api/liq/*) and flow.py (/api/flow).
//   LIQ            portfolio liquidity: ADTV 20/60 of each LEDGER position, days to liquidate at 20% / 30% of ADTV20,
//                  liquidation profile and score (tabs CART | B3 | GLOBAL in the toolbar)
//   LIQ B3         B3 official traded value (BDI): monthly ADTV, last sessions, day/month/year averages
//   LIQ GLOBAL     Fed balance sheet, RRP, TGA → net liquidity; US M2, Brazil M2/M4 with 12m growth
//   LIQ <TICKER>   one security's daily financial volume with ADTV20/60; several tickers → comparison table
//   FLOW           B3 investor participation (foreigners, institutions, individuals…) month to date, daily net by
//                  cut-off and previous months by market; BCB contracted FX flow (total / commercial / financial)
// Modern theme tokens (shell/shell.css); charts in lightweight-charts like vol.ts / regimes.ts.
import { HistogramSeries, LineSeries, type IChartApi, type ISeriesApi, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { looksLikeTicker, register, withMarket } from "../command";
import { big, date, num, pct, signClass, t } from "../format";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { onThemeChange } from "../design/theme";
import { cssVar, makeChart } from "./charts";
import "./liquidity.css";

const TABS = ["CART", "B3", "GLOBAL"];
const PARTS = ["P10", "P20", "P30", "P50"];
const YEARS = ["1Y", "2Y", "5Y", "10Y"];
// Colours are token references: CSS (legend swatches) takes them as they are, charts resolve them with rv() whenever
// they paint (creation and every theme change).
const C = { a: "var(--series-2)", b: "var(--series-1)", c: "var(--series-4)", d: "var(--chart-line)", e: "var(--series-6)", up: "var(--up)", down: "var(--down)", bar: "var(--chart-volume)",
  upStrong: "var(--heat-up)", downStrong: "var(--heat-down)" };
const rv = (c: string) => (c.startsWith("var(") ? cssVar(c.slice(4, -1)) : c);
/** Repaints a chart when the theme changes: its frame (as makeChart sets it) and, through `paint`, its series. */
function repaint(v: View, ch: IChartApi, paint: () => void) {
  v.onDispose(onThemeChange(() => {
    ch.applyOptions({ layout: { background: { color: cssVar("--bg-panel") }, textColor: cssVar("--text-secondary") },
      grid: { vertLines: { color: cssVar("--chart-grid") }, horzLines: { color: cssVar("--chart-grid") } },
      rightPriceScale: { borderColor: cssVar("--border") }, timeScale: { borderColor: cssVar("--border") } });
    paint();
  }));
}
const cur = (c: string | null | undefined) => (c === "USD" ? "US$" : c === "BRL" || !c ? "R$" : c);
const money = (x: number | null | undefined, c?: string | null) => (x == null ? "—" : `${cur(c)} ${big(x)}`);
const signedBig = (x: number | null | undefined, unit = "") => (x == null ? "—" : `${x > 0 ? "+" : ""}${big(x)}${unit}`);
const signedPct = (x: number | null | undefined, d = 1) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const days = (x: number | null | undefined) => (x == null ? "—" : x < 0.01 ? "<0,01" : x < 10 ? num(x, 2) : num(x, 1));
const note = (n: { pt: string; en: string } | undefined) => (n ? el("div", { class: "lq-note" }, t(n.pt, n.en)) : null);
const kpi = (label: string, value: string, sub?: string, cls = "") =>
  el("div", { class: "kpi" }, el("div", { class: "kpi-l" }, label), el("div", { class: `kpi-v ${cls}` }, value), sub ? el("div", { class: "kpi-f" }, sub) : null);
const errNote = (errors: Record<string, string> | undefined) => {
  const e = Object.entries(errors ?? {});
  return e.length ? el("div", { class: "note warn lq-err" }, `${t("Falhas parciais", "Partial failures")}: ${e.map(([k, m]) => `${k}: ${m}`).join(" · ")}`) : null;
};

/** A chart box of fixed height with a legend line; returns [element, chart (after mount), legend]. */
function chartBox(v: View, h = 260): { wrap: HTMLElement; mount: () => IChartApi; legend: HTMLElement } {
  const box = el("div", { class: "chart-box" });
  const legend = el("div", { class: "chart-legend lq-legend" });
  const wrap = el("div", { class: "lq-chart", style: { height: `${h}px` } }, el("div", { class: "chart-wrap" }, legend, box));
  return { wrap, legend, mount: () => makeChart(v, box) };
}
const swatch = (col: string, label: string) => el("span", { class: "lq-sw" }, el("i", { style: { background: col } }), label);

// ================================================================== LIQ

register({
  name: "LIQ",
  aliases: ["LIQD", "ADTV"],
  title: ["Liquidez (carteira, B3, global)", "Liquidity (portfolio, B3, global)"],
  tails: [...TABS, ...PARTS, ...YEARS],
  usage: "LIQ [CART|B3|GLOBAL] [P10|P20|P30|P50] · LIQ <TICKER> [1Y|2Y|5Y|10Y] · LIQ <T1> <T2> …",
  examples: ["LIQ", "LIQ B3", "LIQ GLOBAL", "LIQ PETR4"],
  help: [
    "Liquidez em três visões. CART (padrão): posições do LEDGER (somadas entre contas) com o ADTV — média do volume financeiro dos últimos 20 e 60 pregões — e os dias para liquidar cada posição vendendo no máximo 20% ou 30% (ou P10/P50) do ADTV20 por pregão, sem impacto de preço; perfil de liquidação (parcela do valor vendável em 1, 2, 5, 10 e 20 pregões) e pontuação = % do valor vendável em 1 pregão a 20% do ADTV20, por moeda (R$ e US$ não são somados). Volume financeiro: COTAHIST já traz o valor negociado em R$; brapi, Tiingo e cripto trazem quantidade, então valor = quantidade × fechamento sem ajuste (aproximação). B3: totais oficiais do Boletim Diário da B3 (BDI) — média diária do volume financeiro por mês (cerca de 5 anos), valor negociado por pregão no último mês publicado (a B3 só mantém ~1 mês de boletins; o histórico diário cresce a cada consulta) e médias do dia/mês/ano. GLOBAL: balanço do Fed (FRED WALCL), reverse repo overnight (RRPONTSYD) e conta do Tesouro (WTREGEN) → liquidez líquida = WALCL − RRP − TGA (semanal, quarta-feira), M2 dos EUA (M2SL) e M2/M4 do Brasil (BCB SGS 27810/27815), com variação em 12 meses. LIQ <TICKER>: volume financeiro diário de um ativo com ADTV20/60 e o percentil do ADTV20 atual no próprio histórico; vários tickers: tabela comparativa de ADTV.",
    "Liquidity in three views. CART (default): LEDGER positions (accounts summed) with ADTV — mean traded value over the last 20 and 60 sessions — and the days to liquidate each position selling at most 20% or 30% (or P10/P50) of ADTV20 per session, with no price impact; liquidation profile (share of value sellable within 1, 2, 5, 10 and 20 sessions) and score = % of value sellable in 1 session at 20% of ADTV20, per currency (R$ and US$ are not added). Traded value: COTAHIST already holds the R$ value; brapi, Tiingo and crypto hold a quantity, so value = quantity × unadjusted close (approximation). B3: official totals from the B3 daily bulletin (BDI) — average daily traded value per month (about 5 years), value traded per session over the last published month (B3 keeps only ~1 month of bulletins; the daily history grows with each visit) and day/month/year averages. GLOBAL: Fed balance sheet (FRED WALCL), overnight reverse repo (RRPONTSYD) and Treasury General Account (WTREGEN) → net liquidity = WALCL − RRP − TGA (weekly, Wednesday), US M2 (M2SL) and Brazil M2/M4 (BCB SGS 27810/27815), with 12-month growth. LIQ <TICKER>: a security's daily traded value with ADTV20/60 and the percentile of today's ADTV20 within its own history; several tickers: an ADTV comparison table.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    // fold market qualifiers ("LIQ AAPL US" → AAPL.US, "LIQ BTC CRYPTO" → BTC-USD.CRYPTO), as RMAP/CORM/ANOM do
    const tickers: string[] = [];
    for (let i = 0; i < tails.length; i++) {
      const x = tails[i];
      if (TABS.includes(x) || PARTS.includes(x) || YEARS.includes(x) || !looksLikeTicker(x)) continue;
      const [id, used] = withMarket(x, tails[i + 1]);
      if (!tickers.includes(id)) tickers.push(id);
      i += used;
    }
    const tab = tails.find((x) => TABS.includes(x)) ?? "CART";
    const partTok = tails.find((x) => PARTS.includes(x)) ?? "P20";
    const yearsTok = tails.find((x) => YEARS.includes(x)) ?? "2Y";
    const keep = (extra: string[]) => v.retail([...tickers, ...extra]);
    if (tickers.length === 1) {
      v.tool.replaceChildren(
        ...YEARS.map((y) => el("button", { class: `chip ${y === yearsTok ? "on" : ""}`, onclick: () => keep(y === "2Y" ? [] : [y]) }, y)),
        el("button", { class: "chip", title: t("Voltar à carteira", "Back to the portfolio"), onclick: () => v.retail([]) }, t("Carteira", "Portfolio")));
      return stock(v, tickers[0], parseInt(yearsTok));
    }
    v.tool.replaceChildren(
      ...TABS.map((x) => el("button", { class: `chip ${x === tab && !tickers.length ? "on" : ""}`, onclick: () => v.retail(x === "CART" ? [] : [x]) },
        x === "CART" ? t("Carteira", "Portfolio") : x === "B3" ? "B3" : "Global")),
      ...(tab === "CART" || tickers.length ? [
        el("span", { class: "cap lq-tsep" }, t("participação", "participation")),
        ...PARTS.map((p) => el("button", { class: `chip ${p === partTok ? "on" : ""}`, title: t(`${p.slice(1)}% do ADTV20 por pregão`, `${p.slice(1)}% of ADTV20 per session`),
          onclick: () => v.retail([...tickers, ...(p === "P20" ? [] : [p])]) }, `${p.slice(1)}%`))] : []));
    if (tickers.length) return holdings(v, parseInt(partTok.slice(1)) / 100, tickers);
    if (tab === "B3") return market(v);
    if (tab === "GLOBAL") return globalLiq(v);
    return holdings(v, parseInt(partTok.slice(1)) / 100);
  },
});

async function holdings(v: View, part: number, tickers?: string[]) {
  loading(v, t("posições, preços e volumes", "positions, prices and volumes"));
  let d: any;
  try {
    d = await api(`/api/liq/holdings?${qs({ part, ...(tickers?.length ? { tickers: tickers.join(",") } : {}) })}`, { signal: v.signal });
  } catch (e) {
    return showError(v, e);
  }
  if (d.empty) return emptyState(v, "Sem posições no LEDGER — use LIQ <TICKER> ou LIQ B3 / LIQ GLOBAL", "No LEDGER positions — use LIQ <TICKER> or LIQ B3 / LIQ GLOBAL", ["LIQ PETR4", "LIQ B3", "LIQ GLOBAL"]);
  const pk = `days_${Math.round(part * 100)}`;
  const list = d.mode === "list";
  const rows = d.positions.map((r: any) => ({ ...r, src: (r.sources ?? []).join(" + ") }));
  const cols: Col<any>[] = [
    { key: "ticker", label: "Ticker", fmt: (x, r) => el("span", { title: r.name ?? "" }, x) },
    ...(list ? [] : [{ key: "qty", label: t("Qtd.", "Qty"), num: true, fmt: (x: any) => num(x, 0) } as Col<any>,
                     { key: "value", label: t("Valor", "Value"), num: true, fmt: (x: any, r: any) => money(x, r.currency) } as Col<any>]),
    { key: "adtv20", label: "ADTV20", num: true, fmt: (x, r) => money(x, r.currency), headTitle: t("Média do volume financeiro dos últimos 20 pregões", "Mean traded value, last 20 sessions") },
    { key: "adtv60", label: "ADTV60", num: true, fmt: (x, r) => money(x, r.currency) },
    { key: "median20", label: t("Mediana 20", "Median 20"), num: true, fmt: (x, r) => money(x, r.currency) },
    { key: "rvol", label: t("Vol. rel.", "Rel. vol."), num: true, fmt: (x) => (x == null ? "—" : `${num(x, 2)}×`),
      headTitle: t("Volume do último pregão ÷ média dos 20 anteriores", "Last session's value ÷ mean of the previous 20") },
    ...(list ? [] : [
      { key: "pct_adtv20", label: t("% ADTV20", "% ADTV20"), num: true, fmt: (x: any) => pct(x, 2), headTitle: t("Valor da posição ÷ ADTV20", "Position value ÷ ADTV20") } as Col<any>,
      { key: "days_20", label: t("Dias @20%", "Days @20%"), num: true, fmt: (x: any) => days(x), cls: (x: any) => (x != null && x > 1 ? "lq-warn" : "") } as Col<any>,
      { key: "days_30", label: t("Dias @30%", "Days @30%"), num: true, fmt: (x: any) => days(x), cls: (x: any) => (x != null && x > 1 ? "lq-warn" : "") } as Col<any>,
      ...(pk !== "days_20" && pk !== "days_30" ? [{ key: pk, label: t(`Dias @${Math.round(part * 100)}%`, `Days @${Math.round(part * 100)}%`), num: true,
        fmt: (x: any) => days(x), cls: (x: any) => (x != null && x > 1 ? "lq-warn" : "") } as Col<any>] : [])]),
    { key: "last_date", label: t("Último", "Last"), fmt: (x) => date(x) },
    { key: "src", label: t("Fonte", "Source"), fmt: (x, r) => (r.error ? el("span", { class: "lq-errtxt", title: r.error }, r.error) : x) },
  ];
  const tbl = table(rows, cols, { sortable: true, onRow: (r) => r.ticker && !r.error && v.run(`LIQ ${r.ticker}`) });
  const blocks: (Node | null)[] = [];
  if (!list) {
    for (const [c, b] of Object.entries<any>(d.by_currency ?? {})) {
      const prof = b.profile as { sessions: number; share: number | null; value: number }[];
      blocks.push(el("div", { class: "lq-head" },
        kpi(t(`Pontuação de liquidez (${cur(c)})`, `Liquidity score (${cur(c)})`), b.score == null ? "—" : num(b.score, 0), t("% vendável em 1 pregão a 20% do ADTV20", "% sellable in 1 session at 20% of ADTV20"),
          b.score == null ? "" : b.score >= 95 ? "up" : b.score < 60 ? "down" : ""),
        kpi(t("Valor", "Value"), money(b.value, c)),
        kpi(t(`Maior prazo @${Math.round(part * 100)}%`, `Longest @${Math.round(part * 100)}%`), b.max_days == null ? "—" : `${days(b.max_days)} ${t("preg.", "sess.")}`),
        el("div", { class: "card lq-prof" },
          el("div", { class: "card-h" }, t(`Perfil de liquidação @${Math.round(part * 100)}% do ADTV20`, `Liquidation profile @${Math.round(part * 100)}% of ADTV20`)),
          ...prof.map((p) => el("div", { class: "lq-pr" },
            el("span", { class: "lq-prl" }, `${p.sessions} ${t("preg.", "sess.")}`),
            el("span", { class: "lq-prt" }, el("i", { style: { width: `${Math.max(0, (p.share ?? 0) * 100)}%` } })),
            el("span", { class: "lq-prv" }, pct(p.share, 0))))),
        b.no_volume?.length ? el("div", { class: "note warn lq-err" }, `${t("Sem volume (fora do perfil)", "No volume (left out of the profile)")}: ${b.no_volume.join(", ")}`) : null));
    }
  }
  fill(v.body, el("div", { class: "lq-root" },
    ...blocks,
    el("div", { class: "sect" }, list ? t("Comparação de liquidez — clique numa linha para o histórico", "Liquidity comparison — click a row for its history")
      : t("Posições — clique numa linha para o histórico de volume", "Positions — click a row for its volume history")),
    tbl, note(d.note)));
  v.subtitle(list ? tickers!.join(" · ") : t("carteira (LEDGER)", "portfolio (LEDGER)"));
  v.setExport(() => tableExport(list ? "liq_list" : "liq_portfolio", rows, cols));
  v.status({ source: "brapi / COTAHIST / Tiingo", base: `ADTV20/60 · ${Math.round(part * 100)}%`, ingested: d.computed_at, badge: "fresh", badgeText: t("calculado", "computed") });
}

async function stock(v: View, ticker: string, years: number) {
  loading(v, t("preços e volumes", "prices and volumes"));
  let d: any;
  try {
    d = await api(`/api/liq/stock/${encodeURIComponent(ticker)}?${qs({ years })}`, { signal: v.signal });
  } catch (e) {
    return showError(v, e);
  }
  const c = d.currency;
  const { wrap, mount, legend } = chartBox(v, 300);
  const base = el("span", {}, swatch(C.bar, t("valor negociado", "traded value")), swatch(C.a, "ADTV20"), swatch(C.b, "ADTV60"));
  legend.replaceChildren(base);
  fill(v.body, el("div", { class: "lq-root" },
    el("div", { class: "lq-head" },
      kpi("ADTV20", money(d.adtv20, c), t(`${d.sessions20} pregões`, `${d.sessions20} sessions`)),
      kpi("ADTV60", money(d.adtv60, c)),
      kpi(t("Mediana 20", "Median 20"), money(d.median20, c)),
      kpi(t("Último pregão", "Last session"), money(d.last_value, c), date(d.last_date)),
      kpi(t("Vol. relativo", "Relative vol."), d.rvol == null ? "—" : `${num(d.rvol, 2)}×`, t("vs média dos 20 anteriores", "vs mean of previous 20")),
      kpi(t("Percentil ADTV20", "ADTV20 percentile"), d.pct_adtv20 == null ? "—" : pct(d.pct_adtv20, 0), t(`no histórico de ${d.years}A`, `within ${d.years}Y history`)),
      d.zero_days20 ? kpi(t("Dias sem negócio", "Days without trades"), String(d.zero_days20), t("nos últimos 20", "in the last 20"), "down") : null),
    wrap,
    d.mixed_sources ? el("div", { class: "note warn lq-err" }, t(`Fontes misturadas na janela (${d.bar_sources.join(", ")}): COTAHIST traz o valor em R$, as demais quantidade × fechamento.`,
      `Mixed sources in the window (${d.bar_sources.join(", ")}): COTAHIST holds the R$ value, the others quantity × close.`)) : null,
    note(d.note)));
  const ch = mount();
  const s = d.series as [string, number | null, number | null, number | null][];
  const hist = ch.addSeries(HistogramSeries, { color: rv(C.bar), priceLineVisible: false, lastValueVisible: false, priceFormat: { type: "custom", formatter: (x: number) => big(x) } });
  hist.setData(s.filter((r) => r[1] != null).map((r) => ({ time: r[0] as Time, value: r[1]! })));
  const l20 = ch.addSeries(LineSeries, { color: rv(C.a), lineWidth: 2, priceLineVisible: false, priceFormat: { type: "custom", formatter: (x: number) => big(x) } });
  l20.setData(s.filter((r) => r[2] != null).map((r) => ({ time: r[0] as Time, value: r[2]! })));
  const l60 = ch.addSeries(LineSeries, { color: rv(C.b), lineWidth: 1, priceLineVisible: false, priceFormat: { type: "custom", formatter: (x: number) => big(x) } });
  l60.setData(s.filter((r) => r[3] != null).map((r) => ({ time: r[0] as Time, value: r[3]! })));
  ch.timeScale().fitContent();
  repaint(v, ch, () => { hist.applyOptions({ color: rv(C.bar) }); l20.applyOptions({ color: rv(C.a) }); l60.applyOptions({ color: rv(C.b) }); });
  ch.subscribeCrosshairMove((p) => {
    const tm = p.time as string | undefined;
    const row = tm ? s.find((r) => r[0] === tm) : undefined;
    if (!row) return legend.replaceChildren(base);
    legend.replaceChildren(`${date(row[0])} · ${t("valor", "value")} ${money(row[1], c)} · ADTV20 ${money(row[2], c)} · ADTV60 ${money(row[3], c)}`);
  });
  const rows = s.map((r) => ({ date: r[0], value: r[1], adtv20: r[2], adtv60: r[3] }));
  v.subtitle(`${d.ticker}${d.name ? ` · ${d.name}` : ""} · ADTV20 ${money(d.adtv20, c)}`);
  v.setExport(() => tableExport(`liq_${d.ticker}`, rows, [
    { key: "date", label: "date" }, { key: "value", label: "traded_value" }, { key: "adtv20", label: "adtv20" }, { key: "adtv60", label: "adtv60" }]));
  v.status({ source: (d.sources ?? []).join(" + "), base: `${t("volume financeiro", "traded value")} · ${d.years}A`, ingested: d.computed_at, badge: "fresh", badgeText: t("calculado", "computed") });
}

async function market(v: View) {
  loading(v, t("Boletim Diário da B3 (BDI)", "B3 daily bulletin (BDI)"));
  let d: any;
  try {
    d = await api("/api/liq/market", { signal: v.signal });
  } catch (e) {
    return showError(v, e);
  }
  const av = new Map<string, any>((d.averages ?? []).map((a: any) => [a.key, a]));
  const avg = (k: string) => av.get(k)?.value ?? null;
  const vsPrev = (a: number | null, b: number | null) => (a != null && b ? a / b - 1 : null);
  const m = d.monthly as { month: string; adtv: number }[];
  const yoyM = m.length > 12 ? vsPrev(m[m.length - 1].adtv, m[m.length - 13].adtv) : null;
  const top = el("div", { class: "lq-head" },
    kpi(t("Último pregão", "Last session"), money(avg("day")), d.latest ? date(d.latest.date) : undefined),
    kpi(t("Média do mês", "Month average"), money(avg("month")), d.mtd ? t(`até ${date(d.mtd.date)}`, `to ${date(d.mtd.date)}`) : undefined),
    kpi(t("Mês anterior", "Previous month"), money(avg("prev_month")), `${t("mês atual", "current month")} ${signedPct(vsPrev(avg("month"), avg("prev_month")))}`),
    kpi(t("Média do ano", "Year average"), money(avg("year")), `${signedPct(vsPrev(avg("year"), avg("prev_year")))} vs ${t("ano anterior", "previous year")} ${money(avg("prev_year"))}`),
    kpi(t("Último mês fechado", "Last full month"), m.length ? money(m[m.length - 1].adtv) : "—", m.length ? `${m[m.length - 1].month} · ${signedPct(yoyM)} ${t("em 12m", "12m")}` : undefined));
  const mc = chartBox(v, 240);
  mc.legend.replaceChildren(swatch(C.a, t("média diária do volume financeiro por mês (ações, R$)", "average daily traded value per month (equities, R$)")),
    d.mtd ? swatch(C.c, t("mês corrente (parcial)", "current month (partial)")) : "");
  const dc = chartBox(v, 200);
  dc.legend.replaceChildren(swatch(C.b, t("valor negociado por pregão — total geral", "value traded per session — grand total")), swatch(C.bar, t("à vista", "cash market")));
  const latest = (d.latest?.rows ?? []) as any[];
  const bcols: Col<any>[] = [
    { key: "label", label: t("Discriminação", "Item") },
    { key: "trades", label: t("Negócios", "Trades"), num: true, fmt: (x) => num(x, 0) },
    { key: "value", label: t("Valor (R$)", "Value (R$)"), num: true, fmt: (x) => big(x) },
    { key: "share", label: "%", num: true, fmt: (x) => (x == null ? "—" : num(x, 2)) },
  ];
  fill(v.body, el("div", { class: "lq-root" }, top,
    el("div", { class: "sect" }, t("Média diária do volume financeiro por mês — B3 ações", "Average daily traded value per month — B3 equities")), mc.wrap,
    el("div", { class: "sect" }, t(`Valor negociado por pregão (${d.daily.length} pregões; média 20: ${money(d.daily_mean20)})`, `Value traded per session (${d.daily.length} sessions; 20-session mean: ${money(d.daily_mean20)})`)), dc.wrap,
    latest.length ? el("div", { class: "sect" }, t(`Resumo das operações — ${date(d.latest.date)}`, `Transactions summary — ${date(d.latest.date)}`)) : null,
    latest.length ? table(latest, bcols, { fit: false }) : null,
    errNote(d.errors), note(d.note)));
  const ch = mc.mount();
  const fmt = { type: "custom" as const, formatter: (x: number) => big(x) };
  const hs = ch.addSeries(HistogramSeries, { color: rv(C.a), priceLineVisible: false, lastValueVisible: false, priceFormat: fmt });
  const drawMonthly = () => {
    const pts = m.map((r) => ({ time: `${r.month}-01` as Time, value: r.adtv, color: rv(C.a) }));
    if (d.mtd) pts.push({ time: `${d.mtd.date.slice(0, 7)}-01` as Time, value: d.mtd.adtv, color: rv(C.c) });
    hs.setData(pts);
  };
  drawMonthly();
  ch.timeScale().fitContent();
  repaint(v, ch, drawMonthly);
  const ch2 = dc.mount();
  const tot = ch2.addSeries(LineSeries, { color: rv(C.b), lineWidth: 2, priceLineVisible: false, priceFormat: fmt });
  const cash = ch2.addSeries(HistogramSeries, { color: rv(C.bar), priceLineVisible: false, lastValueVisible: false, priceFormat: fmt });
  cash.setData(d.daily.map((r: any) => ({ time: r.date as Time, value: r.cash })));
  tot.setData(d.daily.filter((r: any) => r.total != null).map((r: any) => ({ time: r.date as Time, value: r.total })));
  ch2.timeScale().fitContent();
  repaint(v, ch2, () => { tot.applyOptions({ color: rv(C.b) }); cash.applyOptions({ color: rv(C.bar) }); });
  v.subtitle(`B3 · ${t("último pregão", "last session")} ${money(avg("day"))}`);
  v.setExport(() => tableExport("liq_b3_monthly", m, [{ key: "month", label: "month" }, { key: "adtv", label: "adtv_brl" }]));
  const ing = d.ingested_at ?? d.cache_ingested_at;
  v.status({ source: "B3 BDI", base: t("volume financeiro", "traded value"), ingested: ing, ...sourceBadge("B3 BDI", ing, 24 * 60, !!d.stale) });
}

async function globalLiq(v: View) {
  loading(v, "FRED + BCB SGS");
  let d: any;
  try {
    d = await api("/api/liq/global", { signal: v.signal });
  } catch (e) {
    return showError(v, e);
  }
  if (!d.net?.length && !d.m2us?.length) return emptyState(v, "Sem dados do FRED/BCB (chave FRED configurada?)", "No FRED/BCB data (FRED key set?)");
  const tb = d.table as any[];
  const row = (k: string) => tb.find((r) => r.key === k) ?? {};
  const nl = row("net");
  const top = el("div", { class: "lq-head" },
    kpi(t("Liquidez líquida EUA", "US net liquidity"), nl.last == null ? "—" : `US$ ${num(nl.last / 1000, 2)} ${t("tri", "tn")}`,
      `${date(nl.date)} · ${signedBig(nl.chg_3m == null ? null : nl.chg_3m * 1e9)} ${t("em 3m", "3m")}`, signClass(nl.chg_3m)),
    kpi(t("Balanço do Fed", "Fed balance sheet"), row("walcl").last == null ? "—" : `US$ ${num(row("walcl").last / 1000, 2)} ${t("tri", "tn")}`, `${signedPct(row("walcl").pct_12m)} ${t("em 12m", "12m")}`),
    kpi("TGA", row("tga").last == null ? "—" : `US$ ${num(row("tga").last, 0)} ${t("bi", "bn")}`, date(row("tga").date)),
    kpi("RRP", row("rrp").last == null ? "—" : `US$ ${num(row("rrp").last, 1)} ${t("bi", "bn")}`, date(row("rrp").date)),
    kpi(t("M2 EUA 12m", "US M2 12m"), signedPct(row("m2us").pct_12m), date(row("m2us").date), signClass(row("m2us").pct_12m)),
    kpi(t("M2 Brasil 12m", "Brazil M2 12m"), signedPct(row("m2br").pct_12m), date(row("m2br").date), signClass(row("m2br").pct_12m)),
    kpi(t("M4 Brasil 12m", "Brazil M4 12m"), signedPct(row("m4br").pct_12m), date(row("m4br").date), signClass(row("m4br").pct_12m)));
  const a = chartBox(v, 280);
  a.legend.replaceChildren(swatch(C.a, t("liquidez líquida", "net liquidity")), swatch(C.d, "WALCL"), swatch(C.b, "TGA"), swatch(C.c, "RRP"), el("span", { class: "lq-unit" }, t("US$ bi", "US$ bn")));
  const b = chartBox(v, 220);
  b.legend.replaceChildren(swatch(C.a, t("liquidez líquida 52s", "net liquidity 52w")), swatch(C.d, t("M2 EUA", "US M2")), swatch(C.up, t("M2 Brasil", "Brazil M2")), swatch(C.e, t("M4 Brasil", "Brazil M4")),
    el("span", { class: "lq-unit" }, t("variação em 12 meses", "12-month change")));
  const cols: Col<any>[] = [
    { key: "label", label: t("Série", "Series"), fmt: (_x, r) => t(r.label, r.label_en) },
    { key: "last", label: t("Último", "Last"), num: true, fmt: (x, r) => `${num(x, r.key === "rrp" ? 1 : 0)} ${r.unit}` },
    { key: "date", label: t("Data", "Date"), fmt: (x) => date(x) },
    { key: "chg_1m", label: "Δ 1m", num: true, fmt: (x) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, 0)}`), cls: (x) => signClass(x) },
    { key: "chg_3m", label: "Δ 3m", num: true, fmt: (x) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, 0)}`), cls: (x) => signClass(x) },
    { key: "chg_12m", label: "Δ 12m", num: true, fmt: (x) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, 0)}`), cls: (x) => signClass(x) },
    { key: "pct_12m", label: "% 12m", num: true, fmt: (x, r) => (r.key === "rrp" ? "—" : signedPct(x)), cls: (x) => signClass(x) },
    { key: "source", label: t("Fonte", "Source") },
  ];
  fill(v.body, el("div", { class: "lq-root" }, top,
    el("div", { class: "sect" }, t("Liquidez do dólar: balanço do Fed − TGA − reverse repo (semanal)", "Dollar liquidity: Fed balance sheet − TGA − reverse repo (weekly)")), a.wrap,
    el("div", { class: "sect" }, t("Crescimento monetário (12 meses)", "Money growth (12 months)")), b.wrap,
    el("div", { class: "sect" }, t("Últimos valores", "Latest values")), table(tb, cols),
    errNote(d.errors), note(d.note)));
  const fmtBn = { type: "custom" as const, formatter: (x: number) => num(x, 0) };
  const ch = a.mount();
  const painters: (() => void)[] = [];
  const line = (c: IChartApi, col: string, w: 1 | 2, data: { time: Time; value: number }[], fmt: any) => {
    const s = c.addSeries(LineSeries, { color: rv(col), lineWidth: w, priceLineVisible: false, priceFormat: fmt });
    s.setData(data);
    painters.push(() => s.applyOptions({ color: rv(col) }));
    return s;
  };
  line(ch, C.d, 1, d.net.map((r: any) => ({ time: r.date as Time, value: r.walcl })), fmtBn);
  line(ch, C.a, 2, d.net.map((r: any) => ({ time: r.date as Time, value: r.net })), fmtBn);
  line(ch, C.b, 1, d.net.map((r: any) => ({ time: r.date as Time, value: r.tga })), fmtBn);
  line(ch, C.c, 1, d.net.map((r: any) => ({ time: r.date as Time, value: r.rrp })), fmtBn);
  ch.timeScale().fitContent();
  const ch2 = b.mount();
  const fmtPct = { type: "custom" as const, formatter: (x: number) => `${num(x * 100, 1)}%` };
  const pts = (xs: [string, number][]) => xs.map(([dt, x]) => ({ time: dt as Time, value: x }));
  line(ch2, C.a, 1, pts(d.yoy.net), fmtPct);
  line(ch2, C.d, 2, pts(d.yoy.m2us), fmtPct);
  line(ch2, C.up, 2, pts(d.yoy.m2br), fmtPct);
  line(ch2, C.e, 2, pts(d.yoy.m4br), fmtPct);
  ch2.timeScale().fitContent();
  repaint(v, ch, () => painters.forEach((p) => p()));
  repaint(v, ch2, () => painters.forEach((p) => p()));
  v.subtitle(`${t("liquidez líquida", "net liquidity")} US$ ${nl.last == null ? "—" : num(nl.last / 1000, 2)} ${t("tri", "tn")}`);
  v.setExport(() => tableExport("liq_global_net", d.net, [{ key: "date", label: "date" }, { key: "walcl", label: "walcl_bn" }, { key: "tga", label: "tga_bn" },
    { key: "rrp", label: "rrp_bn" }, { key: "net", label: "net_bn" }]));
  v.status({ source: "FRED + BCB SGS", base: `WALCL − RRP − TGA · M2/M4`, ingested: d.computed_at, badge: "fresh", badgeText: t("calculado", "computed") });
}

// ================================================================== FLOW

const FX_TABS = ["TOTAL", "COM", "FIN"];
const FX_CODE: Record<string, string> = { TOTAL: "13961", COM: "13967", FIN: "13970" };

register({
  name: "FLOW",
  aliases: ["FLUXO"],
  title: ["Fluxo de investidores (B3) e cambial (BCB)", "Investor flow (B3) and FX flow (BCB)"],
  tails: [...FX_TABS, "W", "M"],
  usage: "FLOW [TOTAL|COM|FIN] [W|M]",
  examples: ["FLOW", "FLOW FIN M"],
  help: [
    "Fluxo por tipo de investidor na B3 e fluxo cambial do BCB. B3 (Boletim Diário, tabela 'Participação dos investidores', gratuita): compras, vendas e saldo no mercado à vista acumulados no mês até a data de corte informada pela B3 (cerca de 2 pregões antes do boletim), por estrangeiro, institucional, pessoa física, instituições financeiras e outros; participação no volume (compras + vendas); saldo diário do estrangeiro = diferença entre cortes consecutivos do mesmo mês (o primeiro corte de um mês é o acumulado desde o dia 1); mês anterior por mercado (à vista, termo, opções, exercício, blocos, total — compras + vendas). A B3 mantém só ~1 mês de boletins online: o histórico é guardado localmente e cresce a cada consulta. BCB: fluxo cambial contratado (SGS 13961 total = 13967 comercial + 13970 financeiro; exportações 13962, importações 13966, financeiro compras 13968 / vendas 13969), US$ mi, publicado semanalmente com defasagem; barras semanais (W) ou mensais (M) e soma em 12 meses. O financeiro é um indicador aproximado do fluxo de portfólio (inclui investimento direto, empréstimos etc.).",
    "Flow by investor type on B3 and the BCB foreign-exchange flow. B3 (daily bulletin, 'Participação dos investidores' table, free): purchases, sales and net in the cash equity market, month to date up to the cut-off B3 states (about 2 sessions before the bulletin), for foreigners, institutions, individuals, financial institutions and others; share of volume (buys + sells); foreign daily net = difference between consecutive cut-offs in the same month (a month's first cut-off is the total since the 1st); previous month by market (cash, forward, options, exercise, block trades, total — buys + sells). B3 keeps only ~1 month of bulletins online: the history is stored locally and grows with each visit. BCB: contracted FX flow (SGS 13961 total = 13967 commercial + 13970 financial; exports 13962, imports 13966, financial purchases 13968 / sales 13969), US$ mn, published weekly with a lag; weekly (W) or monthly (M) bars and the 12-month sum. The financial flow is a rough proxy for portfolio flows (it also includes direct investment, loans, etc.).",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const fx = tails.find((x) => FX_TABS.includes(x)) ?? "FIN";
    const freq = tails.includes("M") ? "M" : "W";
    const go = (o: { fx?: string; freq?: string }) => {
      const f = o.fx ?? fx, q = o.freq ?? freq;
      v.retail([...(f !== "FIN" ? [f] : []), ...(q !== "W" ? [q] : [])]);
    };
    v.tool.replaceChildren(
      el("span", { class: "cap lq-tsep" }, t("câmbio BCB", "BCB FX")),
      ...FX_TABS.map((x) => el("button", { class: `chip ${x === fx ? "on" : ""}`, onclick: () => go({ fx: x }) },
        x === "TOTAL" ? "Total" : x === "COM" ? t("Comercial", "Commercial") : t("Financeiro", "Financial"))),
      el("span", { class: "tb-gap" }),
      ...["W", "M"].map((x) => el("button", { class: `chip ${x === freq ? "on" : ""}`, onclick: () => go({ freq: x }) }, x === "W" ? t("Semanal", "Weekly") : t("Mensal", "Monthly"))));
    loading(v, t("B3 BDI e BCB SGS", "B3 BDI and BCB SGS"));
    let d: any;
    try {
      d = await api("/api/flow", { signal: v.signal });
    } catch (e) {
      return showError(v, e);
    }
    drawFlow(v, d, fx, freq);
  },
});

function drawFlow(v: View, d: any, fxTab: string, freq: string) {
  const b3 = d.b3;
  const parts: (Node | null)[] = [];
  const fxs = d.fx?.series ?? {};
  const fin = fxs["13970"], com = fxs["13967"], tot = fxs["13961"];
  const usd = (x: number | null | undefined) => (x == null ? "—" : `US$ ${signedBig(x * 1e6)}`);
  const fgn = b3?.mtd?.rows?.find((r: any) => r.key === "foreign");
  parts.push(el("div", { class: "lq-head" },
    kpi(t("Estrangeiro — saldo no mês", "Foreign — month-to-date net"), fgn ? `R$ ${signedBig(fgn.net)}` : "—",
      b3?.mtd ? t(`até ${date(b3.mtd.cutoff)} (boletim ${date(b3.mtd.bulletin)})`, `to ${date(b3.mtd.cutoff)} (bulletin ${date(b3.mtd.bulletin)})`) : t("indisponível", "unavailable"), signClass(fgn?.net)),
    kpi(t("Participação do estrangeiro", "Foreign share of volume"), fgn ? pct(fgn.share, 1) : "—", t("compras + vendas, à vista", "buys + sells, cash market")),
    kpi(t("Câmbio financeiro 12m", "Financial FX 12m"), usd(fin?.last12m), fin ? t(`até ${date(fin.last_date)}`, `to ${date(fin.last_date)}`) : undefined, signClass(fin?.last12m)),
    kpi(t("Câmbio comercial 12m", "Commercial FX 12m"), usd(com?.last12m), undefined, signClass(com?.last12m)),
    kpi(t("Câmbio total no ano", "Total FX YTD"), usd(tot?.ytd), undefined, signClass(tot?.ytd))));

  // ---- B3 investor participation
  let rowsB3: any[] = [];
  if (b3?.mtd) {
    rowsB3 = b3.mtd.rows;
    const cols: Col<any>[] = [
      { key: "label", label: t("Investidor", "Investor"), fmt: (_x, r) => t(r.label, r.label_en) },
      { key: "buy", label: t("Compras", "Buys"), num: true, fmt: (x) => big(x) },
      { key: "sell", label: t("Vendas", "Sales"), num: true, fmt: (x) => big(x) },
      { key: "net", label: t("Saldo", "Net"), num: true, fmt: (x) => signedBig(x), cls: (x) => signClass(x) },
      { key: "share", label: t("Part. %", "Share %"), num: true, fmt: (x) => pct(x, 1) },
    ];
    parts.push(el("div", { class: "sect" }, t(`B3 · mercado à vista · acumulado do mês até ${date(b3.mtd.cutoff)} (R$)`, `B3 · cash market · month to date to ${date(b3.mtd.cutoff)} (R$)`)), table(rowsB3, cols));
    const flows = (b3.daily ?? []) as any[];
    if (flows.length) {
      const c = chartBox(v, 220);
      c.legend.replaceChildren(swatch(C.up, t("saldo diário do estrangeiro (R$) — entrada", "foreign daily net (R$) — inflow")), swatch(C.down, t("saída", "outflow")),
        el("span", { class: "lq-unit" }, t("barras com borda = primeiro corte do mês (acumulado desde o dia 1)", "first cut-off of a month = total since the 1st")));
      parts.push(el("div", { class: "sect" }, t("Saldo do estrangeiro por data de corte", "Foreign net by cut-off date")), c.wrap);
      queueMicrotask(() => {
        const ch = c.mount();
        const h = ch.addSeries(HistogramSeries, { priceLineVisible: false, lastValueVisible: false, priceFormat: { type: "custom", formatter: (x: number) => big(x) } });
        const drawFlows = () => h.setData(flows.filter((f) => f.foreign_net != null).map((f) => ({ time: f.date as Time, value: f.foreign_net,
          color: rv(f.mtd_start ? (f.foreign_net >= 0 ? C.upStrong : C.downStrong) : f.foreign_net >= 0 ? C.up : C.down) })));
        drawFlows();
        ch.timeScale().fitContent();
        repaint(v, ch, drawFlows);
        ch.subscribeCrosshairMove((p) => {
          const f = flows.find((x) => x.date === p.time);
          if (!f) return;
          c.legend.replaceChildren(`${date(f.since)} – ${date(f.date)}: ${Object.entries<any>(f.by).map(([k, x]) => `${t(b3Label(k)[0], b3Label(k)[1])} ${signedBig(x.net)}`).join(" · ")}`);
        });
      });
      const mn = (b3.month_net ?? []) as any[];
      if (mn.length) {
        const mcols: Col<any>[] = [
          { key: "month", label: t("Mês", "Month") }, { key: "cutoff", label: t("Corte", "Cut-off"), fmt: (x) => date(x) },
          ...["foreign", "institutional", "individual", "financial", "other"].map((k) => ({ key: k, label: t(b3Label(k)[0], b3Label(k)[1]), num: true,
            fmt: (x: any) => signedBig(x), cls: (x: any) => signClass(x) }) as Col<any>)];
        parts.push(el("div", { class: "sect" }, t("Saldo acumulado por mês (último corte visto de cada mês, R$)", "Net per month (last cut-off seen in each month, R$)")), table(mn.slice().reverse(), mcols));
      }
    }
    const months = (b3.months ?? []) as any[];
    if (months.length) {
      const last = months[months.length - 1];
      const mk = [["cash", "À vista", "Cash"], ["forward", "Termo", "Forward"], ["options", "Opções", "Options"], ["exercise", "Exercício", "Exercise"], ["block", "Blocos", "Block"], ["total", "Total", "Total"]];
      const rows = Object.entries<any>(last.by).map(([k, m]) => ({ key: k, ...Object.fromEntries(mk.flatMap(([x]) => [[`${x}_v`, m[x]?.value ?? null], [`${x}_s`, m[x]?.share ?? null]])) }))
        .sort((a: any, b: any) => (b.total_v ?? 0) - (a.total_v ?? 0));
      const pcols: Col<any>[] = [{ key: "key", label: t("Investidor", "Investor"), fmt: (x) => t(b3Label(x)[0], b3Label(x)[1]) },
        ...mk.map(([x, pt, en]) => ({ key: `${x}_v`, label: t(pt, en), num: true, fmt: (val: any, r: any) => (val == null ? "—" : `${big(val)} · ${r[`${x}_s`] ?? "—"}%`) }) as Col<any>)];
      parts.push(el("div", { class: "sect" }, t(`Mês fechado ${last.month} por mercado (compras + vendas, R$ · participação)`, `Full month ${last.month} by market (buys + sells, R$ · share)`)), table(rows, pcols));
    }
    parts.push(errNote(b3.errors));
  } else {
    parts.push(el("div", { class: "note warn lq-err" }, t(`Participação dos investidores da B3 indisponível agora${d.b3_error ? `: ${d.b3_error}` : ""}. O fluxo cambial do BCB abaixo é o indicador substituto (aproximado).`,
      `B3 investor participation unavailable now${d.b3_error ? `: ${d.b3_error}` : ""}. The BCB FX flow below is the (rough) substitute.`)));
  }

  // ---- BCB FX flow
  const code = FX_CODE[fxTab];
  const s = fxs[code];
  if (s) {
    const c = chartBox(v, 240);
    c.legend.replaceChildren(swatch(C.up, t(`${s.label} — entrada líquida`, `${s.label_en} — net inflow`)), swatch(C.down, t("saída líquida", "net outflow")),
      ...(freq === "M" ? [swatch(C.a, t("soma 12 meses (escala à esquerda)", "12-month sum (left scale)"))] : []), el("span", { class: "lq-unit" }, "US$ mi"));
    parts.push(el("div", { class: "sect" }, t(`Fluxo cambial contratado — ${s.label} (BCB SGS ${code}) · ${freq === "M" ? "mensal" : "semanal"} · até ${date(s.last_date)}`,
      `Contracted FX flow — ${s.label_en} (BCB SGS ${code}) · ${freq === "M" ? "monthly" : "weekly"} · to ${date(s.last_date)}`)), c.wrap);
    const bars = (freq === "M" ? s.monthly.slice(-72) : s.weekly) as [string, number, number][];
    queueMicrotask(() => {
      const ch = c.mount();
      const h = ch.addSeries(HistogramSeries, { priceLineVisible: false, lastValueVisible: false, priceFormat: { type: "custom", formatter: (x: number) => num(x, 0) } });
      const drawBars = () => h.setData(bars.map(([k, x]) => ({ time: (k.length === 7 ? `${k}-01` : k) as Time, value: x, color: rv(x >= 0 ? C.up : C.down) })));
      drawBars();
      let l: ISeriesApi<"Line"> | null = null;
      if (freq === "M") {
        l = ch.addSeries(LineSeries, { color: rv(C.a), lineWidth: 2, priceScaleId: "left", priceLineVisible: false, priceFormat: { type: "custom", formatter: (x: number) => num(x, 0) } });
        const first = bars.length ? bars[0][0] : "";
        l.setData((s.sum12m as [string, number][]).filter(([k]) => k >= first).map(([k, x]) => ({ time: `${k}-01` as Time, value: x })));
        ch.priceScale("left").applyOptions({ visible: true, borderColor: cssVar("--border") });
      }
      ch.timeScale().fitContent();
      repaint(v, ch, () => { drawBars(); l?.applyOptions({ color: rv(C.a) }); if (l) ch.priceScale("left").applyOptions({ borderColor: cssVar("--border") }); });
    });
    const mrows = (tot?.monthly ?? []).slice(-13).reverse().map(([k, x, n]: [string, number, number]) => ({
      month: k, days: n, total: x, commercial: com?.monthly.find((m: any) => m[0] === k)?.[1] ?? null, financial: fin?.monthly.find((m: any) => m[0] === k)?.[1] ?? null }));
    const fcols: Col<any>[] = [
      { key: "month", label: t("Mês", "Month") }, { key: "days", label: t("Dias", "Days"), num: true },
      { key: "commercial", label: t("Comercial", "Commercial"), num: true, fmt: (x) => (x == null ? "—" : num(x, 0)), cls: (x) => signClass(x) },
      { key: "financial", label: t("Financeiro", "Financial"), num: true, fmt: (x) => (x == null ? "—" : num(x, 0)), cls: (x) => signClass(x) },
      { key: "total", label: "Total", num: true, fmt: (x) => num(x, 0), cls: (x) => signClass(x) },
    ];
    parts.push(el("div", { class: "sect" }, t("Fluxo cambial por mês (US$ mi; mês corrente parcial)", "FX flow by month (US$ mn; current month partial)")), table(mrows, fcols));
    v.setExport(() => tableExport("flow_fx_monthly", mrows, fcols));
  }
  parts.push(errNote(d.fx?.errors), note(d.note));
  fill(v.body, el("div", { class: "lq-root" }, ...parts));
  v.subtitle(fgn ? `${t("estrangeiro no mês", "foreign MTD")} R$ ${signedBig(fgn.net)}` : t("fluxo cambial BCB", "BCB FX flow"));
  const ing = b3?.ingested_at ?? d.fx?.ingested_at;
  v.status({ source: b3 ? "B3 BDI + BCB SGS" : "BCB SGS", base: t("fluxo", "flow"), ingested: ing, ...sourceBadge("B3 BDI", ing, 24 * 60, !!b3?.stale) });
}

const b3Label = (k: string): [string, string] => ({ foreign: ["Estrangeiro", "Foreign"], institutional: ["Institucionais", "Institutional"],
  individual: ["Pessoa física", "Individuals"], financial: ["Inst. financeiras", "Financial inst."], other: ["Outros", "Other"] } as Record<string, [string, string]>)[k] ?? [k, k];
