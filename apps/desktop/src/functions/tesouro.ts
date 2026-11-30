// TD (Tesouro Direto via brapi Pro): published taxas/PUs vs the in-house DU/252 engine,
// plus a per-title rate/PU history chart. Row click opens BOND <kind> <year>.
import { LineSeries, createChart, type IChartApi, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, pct, t } from "../format";
import type { View } from "../types";
import { settings } from "../state";
import { el, emptyState, fill, loading, showError, sourceBadge, table, tableExport, toast, type Col } from "../ui";
import { themeChart, tok } from "./macrokit";

const cssVar = tok;
const rate = (x: number | null | undefined) => pct(x, 2, false);

/** Δ cell: engine PU − published PU; green when inside the cent truncation, red otherwise. */
function diffCell(side: any): string {
  if (!side || side.diff == null) return "—";
  return `${side.diff >= 0 ? "+" : ""}${num(side.diff, 4)}`;
}
function diffClass(side: any): string {
  if (!side || side.diff == null) return "";
  if (side.within_truncation || side.rate_consistent) return "up";
  return "down";
}
function diffTitle(side: any): string | undefined {
  if (!side || side.diff == null) return undefined;
  const lines = [`${num(side.diff_bp, 4)} bp`, `${t("liquidação", "settlement")} ${date(side.settle)}`];
  if (side.vna != null) lines.push(`VNA ${num(side.vna, 6)}`);
  if (side.implied_rate != null) lines.push(t(`taxa implícita ${num(side.implied_rate, 4)}%`, `implied rate ${num(side.implied_rate, 4)}%`));
  if (side.engine_pu_simple != null && side.engine_pu_simple !== side.engine_pu)
    lines.push(t(`método simples: ${num(side.engine_pu_simple, 6)}`, `simple method: ${num(side.engine_pu_simple, 6)}`));
  return lines.join(" · ");
}

register({
  name: "TD",
  title: ["Tesouro Direto", "Tesouro Direto (retail treasuries)"],
  usage: "TD [ipca <proj % a.m.>]",
  tails: ["IPCA", "REFRESH", "CARTEIRA"],
  help: [
    "Títulos do Tesouro Direto (brapi Pro, arquivo diário do Tesouro): taxas e PUs de compra/venda, comparados ao motor DU/252 no método STN (Tabela 3 da Metodologia de Cálculo). Compra liquida em D+1 e venda em D+0; o PU publicado é o PU do motor truncado em centavos (0 ≤ Δ < R$ 0,01 = verde). VNA da NTN-B pelo número-índice do IPCA (IBGE) com projeção ANBIMA pro rata dias corridos — informe sua projeção com TD IPCA 0,35. Tesouro Selic: taxa publicada com 2 casas, então a checagem é pela taxa implícita. Renda+/Educa+ (NTN-B1) e IGP-M+ (NTN-C) não são suportados pelo motor. Clique numa linha para abrir BOND; ▸ mostra o histórico. Investimento mínimo é derivado (0,01 título × PU de compra).",
    "Tesouro Direto titles (brapi Pro, Tesouro's daily file): buy/sell rates and PUs, compared with the DU/252 engine under the STN method (Tabela 3 of the Metodologia de Cálculo). Buys settle T+1 and sells T+0; the published PU is the engine PU truncated to cents (0 ≤ Δ < R$ 0.01 = green). NTN-B VNA from the IBGE IPCA index with the ANBIMA projection pro rata calendar days — enter your own with TD IPCA 0.35. Tesouro Selic: the rate is published with 2 decimals, so the check uses the implied rate. Renda+/Educa+ (NTN-B1) and IGP-M+ (NTN-C) are not supported by the engine. Click a row to open BOND; ▸ shows the history. Minimum investment is derived (0.01 title × buy PU).",
  ],
  async render(v) {
    const portfolio = v.ctx.tails.includes("CARTEIRA");
    const at = v.ctx.tails.indexOf("IPCA");
    const proj = at >= 0 ? v.ctx.tails[at + 1]?.replace(",", ".") : undefined;
    const projIn = el("input", { type: "number", class: "field num", step: "0.01", value: proj ?? "", placeholder: t("proj. IPCA % a.m.", "IPCA proj. % m/m"),
                                 title: t("Projeção do IPCA do mês (vazio = ANBIMA)", "IPCA projection for the month (empty = ANBIMA)"),
                                 style: { width: "110px" } }) as HTMLInputElement;
    const apply = () => v.retail(projIn.value ? ["IPCA", projIn.value] : []);
    projIn.addEventListener("keydown", (e) => e.key === "Enter" && apply());
    const search = el("input", { class: "field", type: "search", placeholder: t("Título", "Bond") }) as HTMLInputElement;
    const indexer = el("select", { class: "field", "aria-label": t("Indexador", "Indexer") },
      ...["", "selic", "prefixado", "ipca", "igpm"].map(value => el("option", { value }, value || t("Indexador", "Indexer")))) as HTMLSelectElement;
    const coupon = el("select", { class: "field", "aria-label": t("Cupom", "Coupon") },
      ...["", "zero", "semestral"].map(value => el("option", { value }, value || t("Cupom", "Coupon")))) as HTMLSelectElement;
    const sort = el("select", { class: "field", "aria-label": t("Ordenação", "Sort") },
      ...Object.entries({ maturityDate: t("Vencimento", "Maturity"), buyRate: t("Taxa compra", "Buy rate"), buyPrice: t("PU compra", "Buy price") })
        .map(([value, label]) => el("option", { value }, label))) as HTMLSelectElement;
    v.tool.replaceChildren(el("label", { class: "muted" }, "IPCA "), projIn,
      el("button", { class: "btn", onclick: apply }, t("Aplicar", "Apply")),
      el("button", { class: "btn", onclick: () => v.retail([...v.ctx.tails.filter((x) => x !== "REFRESH"), "REFRESH"]) }, t("Atualizar", "Refresh")));
    v.tool.append(el("button", { class: "btn", "aria-pressed": String(portfolio),
      onclick: () => v.retail(portfolio ? v.ctx.tails.filter(x => x !== "CARTEIRA") : [...v.ctx.tails, "CARTEIRA"]) },
      t("Carteira", "Portfolio")));
    if (portfolio) {
      await renderIncomePortfolio(v, "Tesouro Direto");
      return;
    }
    v.tool.append(search, indexer, coupon, sort,
      el("button", { class: "btn", onclick: () => void loadTitles() }, t("Filtrar", "Filter")));
    await loadTitles();

    async function loadTitles() {
    loading(v, "brapi Pro (Tesouro Direto)");
    try {
      const d = await api(`/api/tesouro?${qs({ ipca_proj: proj, search: search.value || undefined, indexer: indexer.value || undefined, couponType: coupon.value || undefined, sortBy: sort.value, sortOrder: "asc", refresh: v.ctx.tails.includes("REFRESH") ? 1 : undefined })}`, { signal: v.signal });
      if (!d.titles?.length) return emptyState(v, "Nenhum título retornado pela brapi", "No titles returned by brapi");
      const rows = d.titles.map((x: any) => ({ ...x, eng_buy: x.buy?.engine_pu, eng_sell: x.sell?.engine_pu,
                                                d_buy: x.buy?.diff, d_sell: x.sell?.diff, year: x.maturity?.slice(0, 4) }));
      const chartBox = el("div", { style: { position: "relative", height: "230px", borderTop: "1px solid var(--border)" } });
      const chartHead = el("div", { class: "chips", style: { padding: "4px 8px" } });
      let chart: IChartApi | null = null;
      v.onDispose(() => chart?.remove());

      async function showHistory(r: any, mode: "rate" | "pu" = "rate") {
        fill(chartHead, el("span", { class: "covchip" }, `${r.name} ${date(r.maturity)}`),
          el("button", { class: `chip ${mode === "rate" ? "on" : ""}`, onclick: () => showHistory(r, "rate") }, t("Taxa", "Rate")),
          el("button", { class: `chip ${mode === "pu" ? "on" : ""}`, onclick: () => showHistory(r, "pu") }, "PU"));
        chartBox.replaceChildren(el("div", { class: "skeleton" }, el("div")));
        try {
          const h = await api(`/api/tesouro/history?${qs({ title: r.symbol, sortBy: "baseDate", sortOrder: "asc" })}`, { signal: v.signal });
          chart?.remove();
          chartBox.replaceChildren();
          chartHead.append(el("span", { class: "covchip", title: h.brapi_error }, h.source));
          if (!h.points.length) {
            chartBox.append(el("div", { class: "empty" }, t("Sem histórico", "No history")));
            return;
          }
          chart = createChart(chartBox, {
            autoSize: true,
            layout: { background: { color: cssVar("--bg-panel") }, textColor: cssVar("--text-secondary"), fontFamily: cssVar("--stack-num"), attributionLogo: false }, // attribution: status bar + HELP → Credits
            grid: { vertLines: { color: cssVar("--chart-grid") }, horzLines: { color: cssVar("--chart-grid") } },
            rightPriceScale: { borderColor: cssVar("--border") },
            timeScale: { borderColor: cssVar("--border") },
            localization: { locale: settings.lang === "en" ? "en-US" : "pt-BR", priceFormatter: (p: number) => num(p, 2) },
          });
          const [kb, ks] = mode === "rate" ? ["buy_rate", "sell_rate"] : ["buy_price", "sell_price"];
          const buy = chart.addSeries(LineSeries, { color: cssVar("--chart-line"), lineWidth: 1, title: t("compra", "buy"), priceLineVisible: false });
          const sell = chart.addSeries(LineSeries, { color: cssVar("--series-2"), lineWidth: 1, title: t("venda", "sell"), priceLineVisible: false });
          themeChart(v, chart, [[buy, "--chart-line"], [sell, "--series-2"]]);
          const pts = h.points.filter((p: any) => p[kb] != null || p[ks] != null);
          buy.setData(pts.filter((p: any) => p[kb] != null).map((p: any) => ({ time: p.date as Time, value: p[kb] })));
          sell.setData(pts.filter((p: any) => p[ks] != null).map((p: any) => ({ time: p.date as Time, value: p[ks] })));
          chart.timeScale().fitContent();
        } catch (e) {
          if ((e as Error)?.name !== "AbortError") chartBox.replaceChildren(el("div", { class: "err" }, String((e as Error).message)));
        }
      }

      const cols: Col<any>[] = [
        { key: "name", label: t("Título", "Title"), title: (r) => r.unsupported_reason ? t(r.unsupported_reason[0], r.unsupported_reason[1]) : r.symbol },
        { key: "maturity", label: t("Vencimento", "Maturity"), fmt: date },
        { key: "kind", label: t("Motor", "Engine"), cls: (_, r) => (r.supported ? "" : "muted") },
        { key: "buy_rate", label: t("Taxa compra", "Buy rate"), num: true, fmt: rate },
        { key: "sell_rate", label: t("Taxa venda", "Sell rate"), num: true, fmt: rate },
        { key: "buy_price", label: t("PU compra", "Buy PU"), num: true, fmt: (x) => num(x, 2) },
        { key: "sell_price", label: t("PU venda", "Sell PU"), num: true, fmt: (x) => num(x, 2) },
        { key: "eng_buy", label: t("PU motor (C)", "Engine PU (B)"), num: true, fmt: (x) => num(x, 6), headTitle: t("Motor STN na taxa de compra, liquidação D+1", "STN engine at the buy rate, T+1 settlement") },
        { key: "d_buy", label: "Δ C", num: true, fmt: (_, r) => diffCell(r.buy), cls: (_, r) => diffClass(r.buy), title: (r) => diffTitle(r.buy),
          headTitle: t("PU motor − PU publicado (R$)", "Engine PU − published PU (R$)") },
        { key: "eng_sell", label: t("PU motor (V)", "Engine PU (S)"), num: true, fmt: (x) => num(x, 6), headTitle: t("Motor STN na taxa de venda, liquidação D+0", "STN engine at the sell rate, T+0 settlement") },
        { key: "d_sell", label: "Δ V", num: true, fmt: (_, r) => diffCell(r.sell), cls: (_, r) => diffClass(r.sell), title: (r) => diffTitle(r.sell) },
        { key: "min_investment", label: t("Inv. mín.*", "Min. inv.*"), num: true, fmt: (x) => num(x, 2),
          headTitle: t("Derivado: 0,01 título × PU de compra (B3 OC 133/2024) — não vem da fonte", "Derived: 0.01 title × buy PU (B3 OC 133/2024) — not from the source") },
        { key: "hist", label: "", fmt: (_, r) => el("button", { class: "chip", title: t("Histórico", "History"),
            onclick: (e: Event) => { e.stopPropagation(); showHistory(r); } }, "▸") },
      ];
      const kinds = Object.entries(d.summary ?? {}) as [string, any][];
      const vnaChips = Object.entries(d.vna ?? {}).filter(([k]) => !k.startsWith("NTN-B-P")).map(([k, x]: [string, any]) => {
        const [kind, settle] = k.split("@");
        const p = x.projection;
        const label = p?.pct != null ? ` · IPCA ${num(p.pct, 2)}% (${p.kind === "anbima" ? "ANBIMA" : p.kind === "user" ? t("usuário", "user") : p.kind === "closed" ? t("fechado", "closed") : t("PREMISSA", "ASSUMPTION")})` : "";
        return el("span", { class: "covchip", title: [x.index_source, ...(x.notes ?? []), x.error].filter(Boolean).join(" · ") },
          x.vna != null ? `VNA ${kind} ${date(settle)}: ${num(x.vna, 6)}${label}` : `VNA ${kind} ${date(settle)}: ${x.error ?? "—"}`);
      });
      v.body.replaceChildren(
        el("div", { class: "chips", style: { padding: "6px 8px" } },
          ...kinds.map(([k, s]) => el("span", { class: "covchip", title: t("Δ máximo absoluto, compra e venda", "Max absolute Δ, buy and sell") },
            k === "LFT" ? `LFT: ${s.rate_consistent ?? 0}/${s.n} ${t("taxa implícita ok", "implied rate ok")}`
              : `${k}: ${s.within_truncation}/${s.n} ≤ 1 ${t("centavo", "cent")} · máx ${num(s.max_abs_diff, 4)}`)),
          ...vnaChips,
          d.error ? el("span", { class: "covchip down" }, d.error) : null,
          ...(d.notes ?? []).map((n: string) => el("span", { class: "covchip muted" }, n))),
        table(rows, cols, {
          sortable: true,
          rowClass: (r) => (r.supported ? "" : "muted"),
          onRow: (r) => (r.supported ? v.run(`BOND ${r.kind} ${r.year}`)
            : toast(t(r.unsupported_reason?.[0] ?? "Não suportado pelo motor", r.unsupported_reason?.[1] ?? "Not supported by the engine"))),
        }),
        chartHead, chartBox);
      const first = rows.find((r: any) => r.supported);
      if (first) showHistory(first);
      v.setExport(() => tableExport(`tesouro_direto_${d.base_date}`, rows, cols.filter((c) => c.key !== "hist")));
      if (d.brapi_error) v.body.prepend(el("span", { class: "covchip", title: d.brapi_error }, d.source));
      v.status({ source: d.source, event: d.base_date, ingested: d.ingested_at,
                 base: t("compra D+1 · venda D+0 · PU publicado truncado em centavos", "buy T+1 · sell T+0 · published PU truncated to cents"),
                 ...sourceBadge(d.source, d.ingested_at, 180, d.stale) });
    } catch (e) {
      showError(v, e);
    }
    }
  },
});

export async function renderIncomePortfolio(v: View, kind?: string): Promise<void> {
  loading(v, "LEDGER");
  try {
    const data = await api("/api/income-portfolio?" + qs({ scope: "portfolio", kind }), { signal: v.signal });
    const rows = data.rows;
    const cols: Col<any>[] = [
      { key: "symbol", label: t("Ativo", "Asset") }, { key: "kind", label: t("Tipo", "Type") },
      { key: "maturity", label: t("Vencimento", "Maturity"), fmt: date },
      { key: "rate", label: t("Taxa", "Rate"), fmt: rate }, { key: "pu", label: "PU", fmt: x => num(x, 2) },
      { key: "duration", label: t("Duration (dias)", "Duration (days)"), fmt: x => num(x, 0) },
      { key: "dy", label: "DY 12m", fmt: rate }, { key: "pvp", label: "P/VP", fmt: x => num(x, 2) },
      { key: "vacancy", label: t("Vacância", "Vacancy"), fmt: rate },
      { key: "dividend", label: t("Próximo rendimento", "Next distribution"),
        fmt: x => x ? `${date(x.pay_date)} · R$ ${num(x.rate, 4)}` : null },
      { key: "source", label: t("Fonte", "Source"),
        fmt: (value, row) => el("span", { class: "covchip", title: row.brapi_error }, value) },
    ];
    fill(v.body, rows.length ? table(cols, rows) : el("div", { class: "muted" }, t("Nenhuma posição encontrada", "No positions found")), ...data.errors.map((error: string) => el("div", { class: "muted" }, error)));
    v.status({ source: "LEDGER" });
  } catch (error) { showError(v, error); }
}
