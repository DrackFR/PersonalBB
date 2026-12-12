// FII and FIIS: fundos imobiliários on brapi Pro (profile, indicators, rendimentos, imóveis, peers, screen).
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, pct, t } from "../format";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { kpiTile, ownCard, ownCards, ownHead, segOf } from "./ownkit";
import "./ownership.css";
import { renderIncomePortfolio } from "./tesouro";
import { fundStart, looksLikeFund } from "./fundpick";
import { renderReitProfile } from "./reit";

type Kind = "price" | "multiple" | "pct" | "money" | "count";
interface Metric { key: string; pt: string; en: string; kind: Kind; value: number | null; basis: "provided" | "computed" | null; note: string | null }

export const fmtKind = (kind: Kind) => (x: number | null | undefined): string | null => {
  if (x === null || x === undefined) return null;
  switch (kind) {
    case "multiple": return `${num(x, 2)}x`;
    case "pct": return pct(x, 2);
    case "money": return `R$ ${big(x)}`;
    case "price": return `R$ ${num(x, x < 10 ? 4 : 2)}`;
    default: return num(x, 0);
  }
};

const basisText = (b: string | null) => b === "computed" ? t("Calculado internamente", "Computed in-house")
  : b === "provided" ? t("Fornecido pela brapi", "Provided by brapi") : t("Não disponível na fonte", "Not available from the source");

// ------------------------------------------------------------------ SVG bars (shared with INS)
export interface Bar { label: string; value: number | null; stack?: number | null; title?: string }

/** Vertical bar chart with a zero line; null bars are drawn as a faint stub ("no data", not zero). */
export function barChart(data: Bar[], fmt: (x: number) => string, opts: { height?: number; color?: string; neg?: string; stackColor?: string } = {}): SVGSVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const mk = (tag: string, attrs: Record<string, string | number>) => {
    const n = document.createElementNS(ns, tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, String(v));
    return n;
  };
  const H = opts.height ?? 150, padL = 56, padB = 18, padT = 8;
  const bw = 22, W = padL + Math.max(data.length, 1) * bw + 4;
  const svg = mk("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": t("Gráfico de barras", "Bar chart") }) as SVGSVGElement;
  const tops = data.map((d) => (d.value ?? 0) + Math.max(0, d.stack ?? 0));
  const max = Math.max(0, ...tops), min = Math.min(0, ...data.map((d) => d.value ?? 0));
  const span = max - min || 1;
  const y = (v: number) => padT + (max - v) / span * (H - padT - padB);
  // gridlines: max, zero, min
  for (const g of [...new Set([max, 0, min])]) {
    svg.append(mk("line", { x1: padL, x2: W, y1: y(g), y2: y(g), stroke: g === 0 ? "var(--border)" : "var(--chart-grid)", "stroke-width": 1 }));
    const tx = mk("text", { x: padL - 4, y: y(g) + 3, "text-anchor": "end", "font-size": 9, fill: "var(--text-muted)" });
    tx.textContent = fmt(g);
    svg.append(tx);
  }
  const every = Math.ceil(data.length / 12);
  data.forEach((d, i) => {
    const x = padL + i * bw + 2;
    const g = mk("g", {});
    const title = mk("title", {});
    title.textContent = d.title ?? `${d.label}: ${d.value === null ? t("sem dado", "no data") : fmt(d.value)}`;
    g.append(title);
    if (d.value === null) {
      g.append(mk("rect", { x, y: y(0) - 2, width: bw - 4, height: 2, fill: "var(--text-muted)", opacity: 0.4 }));
    } else {
      const v = d.value;
      g.append(mk("rect", { x, y: Math.min(y(v), y(0)), width: bw - 4, height: Math.max(1, Math.abs(y(v) - y(0))),
                            fill: v < 0 ? (opts.neg ?? "var(--down)") : (opts.color ?? "var(--accent)") }));
      if (d.stack && d.stack > 0) {
        const base = Math.max(v, 0);
        g.append(mk("rect", { x, y: y(base + d.stack), width: bw - 4, height: Math.max(1, y(base) - y(base + d.stack)),
                              fill: opts.stackColor ?? "var(--series-4)" }));
      }
    }
    // invisible hit area so the tooltip works on short bars too
    g.append(mk("rect", { x: x - 2, y: padT, width: bw, height: H - padT - padB, fill: "transparent" }));
    svg.append(g);
    if (i % every === 0) {
      const tx = mk("text", { x: x + (bw - 4) / 2, y: H - 5, "text-anchor": "middle", "font-size": 9, fill: "var(--text-muted)" });
      tx.textContent = d.label;
      svg.append(tx);
    }
  });
  return svg;
}

const monthLabel = (m: string) => `${m.slice(5, 7)}/${m.slice(2, 4)}`;

function kv(k: string, val: unknown): HTMLElement[] {
  const missing = val === null || val === undefined || val === "";
  return [el("dt", {}, k), el("dd", { class: missing ? "muted" : "", title: missing ? t("Não disponível na fonte", "Not available from the source") : undefined }, missing ? "—" : String(val))];
}

const TYPE_LABEL: Record<string, [string, string]> = {
  tijolo: ["Tijolo", "Brick (properties)"], papel: ["Papel", "Paper (credit)"], hibrido: ["Híbrido", "Hybrid"], fof: ["FoF", "Fund of funds"],
};
const typeLabel = (x?: string | null) => (x ? (TYPE_LABEL[x] ? t(...TYPE_LABEL[x]) : x) : null);

// ------------------------------------------------------------------ FII
// tab tail, pt, en, worker path suffix, renderer
const FII_TABS: [string, string, string, string, (v: View, d: any) => void][] = [
  ["RES", "Resumo", "Summary", "", renderFii],
  ["HIST", "Histórico", "History", "/history", renderHistory],
  ["CART", "Carteira", "Portfolio", "/portfolio", renderPortfolio],
  ["INF", "Informes", "Filings", "/reports", renderReports],
  ["REIT", "REIT", "REIT", "", () => {}],   // drawn by reit.ts (REITP profile)
];

register({
  name: "FII",
  title: ["Fundo imobiliário", "Real-estate fund (FII)"],
  needsSecurity: true,
  examples: ["HGLG11 FII", "KNRI11 FII", "MXRF11 FII", "DEMO11 FII", "FIIS"],
  usage: "<TICKER> FII [RES|HIST|CART|INF|REIT]   ex.: HGLG11 FII HIST",
  help: [
    "Ficha detalhada de FII com dados da brapi Pro (requer BRAPI_TOKEN): cadastro (CNPJ, segmento de atuação, tipo papel/tijolo/híbrido/FoF, gestão, administrador), indicadores mensais da brapi (VP/cota, P/VP, DY 12m e 1m, cotistas, cotas, patrimônio, ativo total), vacância física do último informe trimestral, gráfico dos rendimentos mensais (24 meses, por data-com; amortizações em laranja, nunca somadas ao yield) e pares do mesmo segmento. Calculado aqui e mostrado em itálico: DY 12m = soma dos rendimentos dos 12 meses completos anteriores ÷ última cotação; P/VP = cotação ÷ VP/cota; consistência = meses pagos/12, média, desvio-padrão e coeficiente de variação. Abas: HIST = série mensal de P/VP, DY 12m e VP/cota (com mínimo, máximo, média, percentil e CAGR do VP calculados aqui), vacância trimestral e retorno 12m de preço e total (fechamento ajustado); CART = carteira do último informe trimestral (alocação por classe de ativo, CRIs, cotas de FIIs, terrenos, direitos, concentração dos 5 maiores) e histórico da alocação; INF = informes mensais da CVM (composição do ativo e do passivo, alavancagem e liquidez calculadas), informes anuais e demonstrações auditadas (DFIN) com link para o documento no fnet. Dados ausentes ficam em branco, nunca zero. Clique num par para abri-lo.",
    "Detailed FII (Brazilian REIT) sheet on brapi Pro data (needs BRAPI_TOKEN): registry (CNPJ, segment, paper/brick/hybrid/FoF type, management, administrator), brapi's monthly indicators (NAV/unit, P/NAV, 12m and 1m yield, unitholders, units, net assets, total assets), physical vacancy from the latest quarterly report, a monthly distributions chart (24 months, by last-cum date; amortizations in orange, never counted as yield) and same-segment peers. Computed in-house and shown in italics: 12m yield = distributions over the 12 complete months before this one ÷ latest price; P/NAV = price ÷ NAV/unit; consistency = months paid/12, mean, standard deviation and coefficient of variation. Tabs: HIST = monthly P/NAV, 12m yield and NAV/unit series (min, max, mean, percentile and NAV CAGR computed in-house), quarterly vacancy and 12m price and total return (adjusted close); CART = portfolio from the latest quarterly report (allocation by asset class, CRIs, FII holdings, land, rights, top-5 concentration) and allocation history; INF = monthly CVM reports (asset and liability breakdown, computed leverage and liquidity), annual reports and audited statements (DFIN) linking to the fnet document. Missing data is blank, never zero. Click a peer to open it.",
  ],
  tails: FII_TABS.map(([k]) => k),
  async render(v) {
    const tab = FII_TABS.find(([k]) => v.ctx.tails.includes(k)) ?? FII_TABS[0];
    const [key, , , path, draw] = tab;
    if (!looksLikeFund(v.ctx.security)) return fundStart(v, { fn: "FII", what: ["um fundo imobiliário", "a real-estate fund"], list: "FIIS", listLabel: ["Lista de FIIs", "FII list"], examples: ["HGLG11", "KNRI11", "MXRF11"] });
    if (key === "REIT") {
      v.tool.replaceChildren(
        segOf(FII_TABS.map(([k, pt, en]) => ({ label: t(pt, en), on: k === key,
          run: () => v.retail([...v.ctx.tails.filter((x) => !FII_TABS.some(([kk]) => kk === x)), k]) }))),
        el("span", { class: "tb-spacer" }),
        el("button", { class: "btn", onclick: () => v.run("FIIS") }, t("Lista FIIs", "FII list")));
      return renderReitProfile(v, v.ctx.security!);
    }
    const start = el("input", { type: "date", class: "field", "aria-label": t("Data inicial", "Start date") }) as HTMLInputElement;
    const end = el("input", { type: "date", class: "field", "aria-label": t("Data final ou referência", "End or reference date") }) as HTMLInputElement;
    const filedBy = el("input", { type: "date", class: "field", "aria-label": t("Entregue até", "Filed by") }) as HTMLInputElement;
    const versions = el("select", { class: "field", "aria-label": t("Informes", "Filings") },
      ...Object.entries({ reports: t("Informes mensais", "Monthly filings"), portfolio: t("Carteira", "Portfolio"),
        properties: t("Imóveis", "Properties"), financials: t("Demonstrações", "Financial statements"),
        "annual-reports": t("Informes anuais", "Annual filings"), dividends: t("Rendimentos", "Distributions"),
        historical: t("Preços históricos", "Historical prices"), "indicators/history": t("Indicadores históricos", "Indicator history"),
        "portfolio/history": t("Histórico da carteira", "Portfolio history"),
        "properties/history": t("Histórico de imóveis", "Property history") }).map(([value, label]) =>
        el("option", { value }, label))) as HTMLSelectElement;
    const filters = el("details", {},
      el("summary", {}, t("Opções da consulta", "Query options")));
    const options = Object.fromEntries(Object.entries({
      sortBy: t("Campo de ordenação", "Sort field"), sortOrder: t("Ordem (asc/desc)", "Order (asc/desc)"),
      include: t("Seções", "Sections"), year: t("Ano", "Year"), cnpjs: "CNPJs",
      page: t("Página", "Page"), limit: t("Limite", "Limit"),
    }).map(([key, label]) => {
      const input = el("input", { class: "field", placeholder: label, "aria-label": label }) as HTMLInputElement;
      filters.append(input);
      return [key, input];
    }));
    async function loadVersions() {
      const endpoint = versions.value;
      const snapshot = endpoint === "portfolio" || endpoint === "properties";
      loading(v, "brapi Pro");
      try {
        const result = await api("/api/v2/fii/" + endpoint + "?" + qs({
          ...Object.fromEntries(Object.entries(options).filter(([, input]) => input.value.trim())
            .map(([key, input]) => [key, input.value.trim()])),
          symbols: options.cnpjs.value && ["financials", "annual-reports"].includes(endpoint) ? undefined : v.ctx.security,
          allVersions: "true", filedBy: filedBy.value || undefined,
          referenceDate: snapshot ? end.value || undefined : undefined,
          startDate: snapshot ? undefined : start.value || undefined,
          endDate: snapshot ? undefined : end.value || undefined,
        }), { signal: v.signal });
        const rows = result.reports ?? result.fiis ?? result.history ?? result.dividends ?? result.financials ?? [];
        const cols: Col<any>[] = [
          { key: "symbol", label: t("Ativo", "Asset") },
          { key: "referenceDate", label: t("Referência", "Reference period"), fmt: (_, row) => date(row.referenceDate ?? row.lastDatePrior ?? row.asOfDate) },
          { key: "version", label: t("Versão", "Version") },
          { key: "deliveryDate", label: t("Entrega (CVM)", "Filed (CVM)"), fmt: date },
          { key: "data", label: t("Informe", "Filing"), fmt: (_, row) =>
            el("details", {}, el("summary", {}, t("Ver dados", "View data")), el("pre", {}, JSON.stringify(row, null, 2))) },
        ];
        const missing = result.unverifiedVersions ?? 0;
        fill(v.body,
          missing ? el("div", { class: "note warn" }, t(
            `${missing} versão(ões) sem data de entrega verificada na CVM.`,
            `${missing} version(s) without a verified CVM filing date.`)) : null,
          ...((result.filingErrors ?? []) as string[]).map(message => el("div", { class: "note warn" }, message)),
          table(cols, rows));
        v.status({ source: result.source });
      } catch (e) { showError(v, e); }
    }
    const load = async (refresh = false) => {
      loading(v, "brapi Pro");
      try {
        const d = await api(`/api/fii/${v.ctx.security}${path}?${qs({ refresh: refresh ? 1 : undefined })}`, { signal: v.signal });
        draw(v, d);
      } catch (e) {
        showError(v, e);
      }
    };
    v.tool.replaceChildren(
      segOf(FII_TABS.map(([k, pt, en]) => ({ label: t(pt, en), on: k === key,
        run: () => v.retail([...v.ctx.tails.filter((x) => !FII_TABS.some(([kk]) => kk === x)), k]) }))),
      el("span", { class: "tb-spacer" }),
      el("button", { class: "btn", onclick: () => v.run("FIIS") }, t("Lista FIIs", "FII list")),
      el("button", { class: "btn", onclick: () => load(true), title: t("Ignorar cache e consultar a brapi", "Bypass cache and query brapi") }, t("Atualizar", "Refresh")));
    v.tool.append(versions, start, end, el("label", {}, t("Entregue até", "Filed by"), filedBy), filters,
      el("button", { class: "btn", onclick: () => void loadVersions() }, t("Consultar versões", "View versions")));
    await load();
  },
});

function renderFii(v: View, d: any) {
  const p = d.profile ?? {}, a = d.admin ?? {};
  const metrics: Metric[] = d.metrics ?? [];
  v.subtitle(d.name ?? d.symbol);
  const price = metrics.find((m) => m.key === "price");

  const tiles = el("div", { class: "kpis" }, metrics.map((m) =>
    kpiTile(t(m.pt, m.en), fmtKind(m.kind)(m.value), m.note ?? (m.basis === "computed" ? t("calculado", "computed") : "brapi"),
      { calc: m.basis === "computed", missing: m.value === null, title: [basisText(m.basis), m.note].filter(Boolean).join(" · ") })));

  // Rendimentos chart: 24 complete months; amortizações stacked in orange.
  const months: any[] = d.monthly ?? [];
  const chart = months.length ? el("div", { class: "fii-chart" },
    barChart(months.map((m) => ({
      label: monthLabel(m.month), value: m.rendimento, stack: m.amortizacao,
      title: m.rendimento === null ? `${monthLabel(m.month)}: ${t("sem histórico na fonte", "no history at the source")}`
        : `${monthLabel(m.month)}: ${t("rendimento", "distribution")} R$ ${num(m.rendimento, 4)}`
          + (m.amortizacao ? ` · ${t("amortização", "amortization")} R$ ${num(m.amortizacao, 4)}` : ""),
    })), (x) => num(x, 2))) : null;
  const c = d.consistency;
  const consChips = c ? el("div", { class: "chips", style: { padding: "2px var(--pad) 8px" } },
    el("span", { class: "covchip", title: t("Janela: 12 meses completos anteriores ao mês corrente (data-com)", "Window: 12 complete months before the current one (last-cum date)") },
      `${t("Janela", "Window")} ${c.window?.[0] ?? ""}…${c.window?.[1] ?? ""}`),
    el("span", { class: "covchip" }, `${t("Meses pagos", "Months paid")}: ${c.months_paid ?? "—"}/12`),
    el("span", { class: "covchip" }, `${t("Média", "Mean")}: ${c.avg != null ? "R$ " + num(c.avg, 4) : "—"}`),
    el("span", { class: "covchip" }, `${t("Desvio-padrão", "Std dev")}: ${c.stdev != null ? "R$ " + num(c.stdev, 4) : "—"}`),
    el("span", { class: "covchip" }, `CV: ${c.cv != null ? pct(c.cv, 1) : "—"}`),
    c.partial ? el("span", { class: "covchip", title: t("O histórico da fonte começa dentro da janela", "The source history starts inside the window") },
      t(`histórico parcial (${c.months_considered} meses)`, `partial history (${c.months_considered} months)`)) : null,
    el("span", { class: "covchip", style: { fontStyle: "italic" } }, t("calculado", "computed"))) : null;

  // Properties (tijolo funds): top by revenue share.
  const pr = d.properties;
  const propCols: Col<any>[] = [
    { key: "name", label: t("Imóvel", "Property"), title: (r) => r.address ?? undefined },
    { key: "class", label: t("Classe", "Class") },
    { key: "area", label: t("Área (m²)", "Area (m²)"), num: true, fmt: (x) => (x == null ? null : num(x, 0)) },
    { key: "vacancy_rate", label: t("Vacância", "Vacancy"), num: true, fmt: (x) => (x == null ? null : pct(x, 1)) },
    { key: "delinquency_rate", label: t("Inadimpl.", "Delinquency"), num: true, fmt: (x) => (x == null ? null : pct(x, 1)) },
    { key: "revenue_share", label: t("% receita", "% revenue"), num: true, fmt: (x) => (x == null ? null : pct(x, 1)) },
  ];
  const props = pr?.properties?.length ? [
    el("div", { class: "sect" }, `${t("Imóveis", "Properties")} · ${t("informe de", "report")} ${date(pr.reference_date)} · ${pr.count ?? pr.properties.length}`
      + ` · ${t("vacância física", "physical vacancy")} ${pr.vacancy_rate != null ? pct(pr.vacancy_rate, 2) : "—"}`),
    table(pr.properties, propCols, { sortable: true }),
  ] : [];

  // Peers: same segment from brapi's FII list (brapi-provided values), target first, median last.
  const peer = d.peers;
  const peerCols: Col<any>[] = [
    { key: "symbol", label: "Ticker", title: (r) => r.name ?? undefined },
    { key: "name", label: t("Fundo", "Fund") },
    { key: "segment_type", label: t("Tipo", "Type"), fmt: (x) => typeLabel(x) },
    { key: "price", label: t("Cotação", "Price"), num: true, fmt: fmtKind("price") },
    { key: "nav_per_share", label: t("VP/cota", "NAV/unit"), num: true, fmt: fmtKind("price") },
    { key: "p_vp", label: "P/VP", num: true, fmt: fmtKind("multiple") },
    { key: "dy_12m", label: "DY 12m", num: true, fmt: fmtKind("pct") },
    { key: "investors", label: t("Cotistas", "Unitholders"), num: true, fmt: (x) => (x == null ? null : big(x)) },
  ];
  const peerRows = peer ? [...(peer.target ? [{ ...peer.target, role: "target" }] : []), ...peer.rows] : [];
  const peerBlock = peer && peer.segment ? [
    el("div", { class: "sect" }, `${t("Pares", "Peers")} · ${peer.by === "segment" ? t("segmento", "segment") : t("tipo", "type")} ${peer.by === "segment" ? peer.segment : typeLabel(peer.segment)}`
      + ` · ${peer.rows.length}/${peer.count} · ${t("valores da brapi", "brapi values")}`),
    peerRows.length > 1 ? table(peerRows, peerCols, { sortable: true, rowClass: (r) => (r.role === "target" ? "fii-target" : ""),
                                                       onRow: (r) => r.symbol !== d.symbol && v.run(`${r.symbol} FII`),
                                                       // The peer median sits in the same table (footer row), aligned with its columns.
                                                       footer: [{ rows: [{ symbol: t("Mediana", "Median"), name: t(`pares (n=${peer.count})`, `peers (n=${peer.count})`), ...peer.median }],
                                                                  rowClass: () => "fii-agg" }] })
      : el("div", { class: "note" }, t("Nenhum outro fundo no segmento.", "No other fund in the segment.")),
  ] : [];

  const errs: string[] = d.errors ?? [];
  fill(v.body,
    ownHead(d.symbol, d.name, [price?.value != null ? [t("Cotação", "Price"), `R$ ${num(price.value, 2)}${d.price?.date ? ` · ${date(d.price.date)}` : ""}`] : null,
      p.segment ? [t("Segmento", "Segment"), p.segment] : null, typeLabel(p.segment_type) ? [t("Tipo", "Type"), typeLabel(p.segment_type)] : null]),
    d.fixture ? el("div", { class: "note warn" }, t("Dados FICTÍCIOS (modo fixtures) — apenas para testar a interface.", "FICTIONAL data (fixtures mode) — UI testing only.")) : null,
    ...errs.map((e) => el("div", { class: "note warn" }, e)),
    tiles,
    ownCards(
      ownCard(t("Cadastro", "Registry"), [["Ticker", d.symbol], ["CNPJ", p.cnpj], [t("Segmento", "Segment"), p.segment], [t("Tipo", "Type"), typeLabel(p.segment_type)],
        [t("Mandato", "Mandate"), p.mandate], [t("Gestão", "Management"), p.management], [t("Indicadores em", "Indicators as of"), p.as_of ? date(p.as_of) : null]]),
      ownCard(t("Administrador", "Administrator"), [[t("Nome", "Name"), a.name], [t("CNPJ adm.", "Admin CNPJ"), a.cnpj],
        [t("Cidade/UF", "City/State"), a.city ? `${a.city}${a.state ? "/" + a.state : ""}` : null], ["Site", a.website], ["E-mail", a.email], [t("Telefone", "Phone"), a.phone]])),
    sect("Rendimentos mensais (R$/cota, por data-com)", "Monthly distributions (R$/unit, by last-cum date)"),
    chart ?? el("div", { class: "note" }, t("Rendimentos indisponíveis na fonte.", "Distributions not available from the source.")),
    consChips,
    ...props,
    ...peerBlock);

  const evCols: Col<any>[] = [
    { key: "ex_date", label: t("Data-com", "Last cum date"), fmt: date },
    { key: "pay_date", label: t("Pagamento", "Payment"), fmt: date },
    { key: "label", label: t("Tipo", "Type") },
    { key: "rate", label: t("R$/cota", "R$/unit"), num: true },
    { key: "related", label: t("Referente a", "Related to") },
  ];
  v.setExport(() => tableExport(`${d.symbol}_rendimentos`, d.rendimentos ?? [], evCols));
  const srcs = Object.values(d.sources ?? {}).map((s: any) => s.source);
  v.status({ source: [...new Set([d.source, ...srcs])].filter(Boolean).join(" + "), ingested: d.ingested_at, event: p.as_of,
             base: t("itálico = calculado; DY sem amortizações", "italic = computed; yield excludes amortizations"),
             ...sourceBadge(d.source, d.ingested_at, 60 * 12, d.stale) });
}

// ------------------------------------------------------------------ FII tabs: HIST / CART / INF
const SVGNS = "http://www.w3.org/2000/svg";
function svgEl(tag: string, attrs: Record<string, string | number>): SVGElement {
  const n = document.createElementNS(SVGNS, tag) as SVGElement;
  for (const [k, val] of Object.entries(attrs)) n.setAttribute(k, String(val));
  return n;
}

export interface Pt { label: string; value: number | null }

/** Line chart; null points break the line (no data is not zero). `ref` draws a dashed reference level. */
export function lineChart(pts: Pt[], fmt: (x: number) => string, opts: { height?: number; color?: string; ref?: number } = {}): SVGSVGElement {
  const H = opts.height ?? 120, padL = 56, padB = 16, padT = 8, W = 640;
  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": t("Gráfico de linha", "Line chart") }) as SVGSVGElement;
  const vals = pts.map((p) => p.value).filter((x): x is number => x != null);
  if (vals.length < 2) return svg;
  const lo = Math.min(...vals, opts.ref ?? Infinity), hi = Math.max(...vals, opts.ref ?? -Infinity);
  const span = hi - lo || 1;
  const x = (i: number) => padL + (i / Math.max(pts.length - 1, 1)) * (W - padL - 4);
  const y = (v: number) => padT + (hi - v) / span * (H - padT - padB);
  for (const g of [hi, lo]) {
    svg.append(svgEl("line", { x1: padL, x2: W, y1: y(g), y2: y(g), stroke: "var(--chart-grid)" }));
    const tx = svgEl("text", { x: padL - 4, y: y(g) + 3, "text-anchor": "end", "font-size": 9, fill: "var(--text-muted)" });
    tx.textContent = fmt(g);
    svg.append(tx);
  }
  if (opts.ref != null) svg.append(svgEl("line", { x1: padL, x2: W, y1: y(opts.ref), y2: y(opts.ref), stroke: "var(--text-muted)", "stroke-dasharray": "3 3" }));
  let seg: string[] = [];
  const flush = () => {
    if (seg.length > 1) svg.append(svgEl("polyline", { points: seg.join(" "), fill: "none", stroke: opts.color ?? "var(--accent)", "stroke-width": 1.4 }));
    seg = [];
  };
  pts.forEach((p, i) => (p.value == null ? flush() : seg.push(`${x(i).toFixed(1)},${y(p.value).toFixed(1)}`)));
  flush();
  // hover targets with values
  pts.forEach((p, i) => {
    if (p.value == null) return;
    const c = svgEl("circle", { cx: x(i), cy: y(p.value), r: 3, fill: "transparent" });
    const tt = svgEl("title", {});
    tt.textContent = `${p.label}: ${fmt(p.value)}`;
    c.append(tt);
    svg.append(c);
  });
  for (const i of [0, pts.length - 1]) {
    const tx = svgEl("text", { x: x(i), y: H - 3, "text-anchor": i === 0 ? "start" : "end", "font-size": 9, fill: "var(--text-muted)" });
    tx.textContent = pts[i].label;
    svg.append(tx);
  }
  return svg;
}

const PALETTE = ["var(--series-1)", "var(--series-2)", "var(--series-3)", "var(--series-4)", "var(--series-5)", "var(--series-6)", "var(--series-7)", "var(--series-8)"];

/** Stacked bars per period; a null part is simply not drawn (unpriced / absent), with a legend. */
export function stackedBars(rows: { label: string; parts: Record<string, number | null> }[], keys: string[], name: (k: string) => string,
                            fmt: (x: number) => string): HTMLElement {
  const H = 160, padL = 56, padB = 18, padT = 6, bw = 34, W = padL + rows.length * bw + 4;
  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": t("Barras empilhadas", "Stacked bars") }) as SVGSVGElement;
  const totals = rows.map((r) => keys.reduce((s, k) => s + Math.max(0, r.parts[k] ?? 0), 0));
  const max = Math.max(...totals, 1);
  const y = (v: number) => padT + (1 - v / max) * (H - padT - padB);
  for (const g of [max, 0]) {
    svg.append(svgEl("line", { x1: padL, x2: W, y1: y(g), y2: y(g), stroke: "var(--chart-grid)" }));
    const tx = svgEl("text", { x: padL - 4, y: y(g) + 3, "text-anchor": "end", "font-size": 9, fill: "var(--text-muted)" });
    tx.textContent = fmt(g);
    svg.append(tx);
  }
  rows.forEach((r, i) => {
    let base = 0;
    const x0 = padL + i * bw + 3;
    keys.forEach((k, j) => {
      const val = r.parts[k];
      if (val == null || val <= 0) return;
      const rect = svgEl("rect", { x: x0, y: y(base + val), width: bw - 6, height: Math.max(1, y(base) - y(base + val)), fill: PALETTE[j % PALETTE.length] });
      const tt = svgEl("title", {});
      tt.textContent = `${r.label} · ${name(k)}: ${fmt(val)}`;
      rect.append(tt);
      svg.append(rect);
      base += val;
    });
    const tx = svgEl("text", { x: x0 + (bw - 6) / 2, y: H - 5, "text-anchor": "middle", "font-size": 9, fill: "var(--text-muted)" });
    tx.textContent = r.label;
    svg.append(tx);
  });
  return el("div", { class: "fii-chart" }, svg,
    el("div", { class: "chips" }, keys.map((k, j) => el("span", { class: "covchip" },
      el("span", { class: "fii-legend-sq", style: { background: PALETTE[j % PALETTE.length] } }), name(k)))));
}

const ASSET_CLASS: Record<string, [string, string]> = {
  real_estate: ["Imóveis", "Properties"], real_estate_company: ["Sociedades imobiliárias", "Real-estate companies"],
  cri: ["CRI", "CRI"], lci: ["LCI", "LCI"], fii: ["Cotas de FII", "FII units"], fund_share: ["Cotas de fundos", "Fund units"],
  financial_asset: ["Ativos financeiros", "Financial assets"],
  lands: ["Terrenos", "Land"], rights: ["Direitos", "Rights"],
};
const className = (k: string) => (ASSET_CLASS[k] ? t(...ASSET_CLASS[k]) : k);

const REPORT_LINE: Record<string, [string, string]> = {
  cash: ["Caixa", "Cash"], government_bonds: ["Títulos públicos", "Government bonds"], private_bonds: ["Títulos privados", "Private bonds"],
  fixed_income_funds: ["Fundos de renda fixa", "Fixed-income funds"], real_estate: ["Imóveis", "Real estate"],
  real_estate_company_shares: ["Ações de soc. imobiliárias", "Real-estate company shares"],
  real_estate_company_units: ["Cotas de soc. imobiliárias", "Real-estate company units"], cri: ["CRI", "CRI"], lci: ["LCI", "LCI"],
  fii_holdings: ["Cotas de FII", "FII units"], rental_receivables: ["Aluguéis a receber", "Rent receivable"],
  other_receivables: ["Outros valores a receber", "Other receivables"], distributions_payable: ["Rendimentos a distribuir", "Distributions payable"],
  admin_fees_payable: ["Taxa de administração a pagar", "Admin fees payable"], real_estate_obligations: ["Obrigações imobiliárias", "Real-estate obligations"],
};
const lineName = (k: string) => (REPORT_LINE[k] ? t(...REPORT_LINE[k]) : k);

const sect = (pt: string, en: string, extra = "") => el("div", { class: "sect" }, t(pt, en) + (extra ? ` · ${extra}` : ""));
const chip = (text: string, title?: string, italic = false) =>
  el("span", { class: "covchip", title, style: italic ? { fontStyle: "italic" } : undefined }, text);
const errChips = (d: any) => (d.errors?.length ? el("div", { class: "chips", style: { padding: "4px 8px" } }, d.errors.map((e: string) => el("span", { class: "covchip down" }, e))) : null);
const fixtureNote = (d: any) => (d.fixture ? el("div", { class: "note warn" }, t("Dados FICTÍCIOS (modo fixtures) — apenas para testar a interface.", "FICTIONAL data (fixtures mode) — UI testing only.")) : null);
const sectionStatus = (v: View, d: any, base: string) =>
  v.status({ source: d.source, ingested: d.ingested_at, base, ...sourceBadge(d.source, d.ingested_at, 60 * 12, d.stale) });

function statChips(label: string, s: any, f: (x: number | null | undefined) => string | null) {
  if (!s || !s.n) return chip(`${label}: —`);
  return chip(`${label}: ${f(s.last) ?? "—"} · min ${f(s.min) ?? "—"} · máx ${f(s.max) ?? "—"} · ${t("média", "mean")} ${f(s.mean) ?? "—"} · ${t("percentil", "percentile")} ${pct(s.percentile, 0)}`,
    t(`Calculado sobre ${s.n} meses (${s.from} a ${s.to}); percentil = fração dos meses com valor ≤ ao atual`,
      `Computed over ${s.n} months (${s.from} to ${s.to}); percentile = share of months at or below the latest`), true);
}

function renderHistory(v: View, d: any) {
  v.subtitle(d.symbol);
  const ind: any[] = d.indicators ?? [];
  const st = d.stats ?? {};
  const ml = (m: string) => `${m.slice(5, 7)}/${m.slice(2, 4)}`;
  const mk = (key: string) => ind.map((r) => ({ label: ml(r.date), value: r[key] }));
  const chart = (pt: string, en: string, key: string, f: (x: number) => string, ref?: number) =>
    ind.length > 1 ? [sect(pt, en), el("div", { class: "fii-chart" }, lineChart(mk(key), f, { ref }))] : [];
  const vac: any[] = d.vacancy ?? [];
  const r = d.returns ?? {};
  const cols: Col<any>[] = [
    { key: "date", label: t("Mês", "Month"), fmt: (x) => (x ? ml(x) : null) },
    { key: "price", label: t("Cotação", "Price"), num: true, fmt: fmtKind("price") },
    { key: "nav_per_share", label: t("VP/cota", "NAV/unit"), num: true, fmt: fmtKind("price") },
    { key: "p_vp", label: "P/VP", num: true, fmt: fmtKind("multiple") },
    { key: "dy_12m", label: "DY 12m", num: true, fmt: fmtKind("pct") },
    { key: "dy_1m", label: "DY 1m", num: true, fmt: fmtKind("pct") },
    { key: "monthly_return", label: t("Retorno", "Return"), num: true, fmt: fmtKind("pct") },
    { key: "investors", label: t("Cotistas", "Unitholders"), num: true, fmt: (x) => (x == null ? null : big(x)) },
    { key: "equity", label: "PL", num: true, fmt: fmtKind("money") },
  ];
  fill(v.body,
    fixtureNote(d), errChips(d),
    el("div", { class: "chips", style: { padding: "6px 8px" } },
      statChips("P/VP", st.p_vp, (x) => (x == null ? null : num(x, 2))),
      statChips("DY 12m", st.dy_12m, (x) => (x == null ? null : pct(x, 2))),
      chip(`${t("VP/cota CAGR", "NAV/unit CAGR")}: ${d.nav_cagr != null ? pct(d.nav_cagr, 2) : "—"}`, t("Calculado: crescimento anualizado do VP/cota na janela", "Computed: annualised NAV/unit growth over the window"), true),
      chip(`${t("Retorno 12m preço", "12m price return")}: ${r.price_return != null ? pct(r.price_return, 1) : "—"}`, `${r.from ?? ""} → ${r.to ?? ""}`, true),
      chip(`${t("Retorno 12m total", "12m total return")}: ${r.total_return != null ? pct(r.total_return, 1) : "—"}`,
        r.total_basis === "adjustedClose brapi"
          ? t("Fechamento ajustado de /fii/historical (rendimentos indisponíveis)", "/fii/historical adjusted close (distributions unavailable)")
          : t(`Calculado: ${r.events ?? 0} rendimento(s)/amortização(ões) reinvestido(s) no fechamento do 1º pregão após a data-com`,
              `Computed: ${r.events ?? 0} distribution(s) reinvested at the close of the first session after the record date`), true)),
    ...chart("P/VP mensal (linha tracejada = 1,0)", "Monthly P/NAV (dashed line = 1.0)", "p_vp", (x) => num(x, 2), 1),
    ...chart("DY 12m mensal (brapi)", "Monthly 12m yield (brapi)", "dy_12m", (x) => pct(x, 1)),
    ...chart("VP/cota (R$)", "NAV/unit (R$)", "nav_per_share", (x) => num(x, 2)),
    ...chart("Cotação no fim do mês (R$)", "Month-end price (R$)", "price", (x) => num(x, 2)),
    vac.length > 1 ? sect("Vacância física por trimestre", "Physical vacancy by quarter") : null,
    vac.length > 1 ? el("div", { class: "fii-chart" }, lineChart(vac.map((x) => ({ label: x.reference_date, value: x.vacancy_rate })), (x) => pct(x, 1), { color: "var(--series-3)" })) : null,
    ind.length ? sect("Indicadores mensais", "Monthly indicators") : null,
    ind.length ? table(ind.slice().reverse(), cols, { sortable: true }) : el("div", { class: "note" }, t("Histórico indisponível na fonte.", "History not available from the source.")));
  v.setExport(() => tableExport(`${d.symbol}_historico`, ind, cols));
  sectionStatus(v, d, t("estatísticas calculadas sobre a série da brapi", "stats computed on brapi's series"));
}

function renderPortfolio(v: View, d: any) {
  v.subtitle(d.symbol);
  const p = d.portfolio;
  const a = d.allocation, c = d.concentration, mx = d.matrix ?? { classes: [], rows: [] };
  const allocCols: Col<any>[] = [
    { key: "asset_class", label: t("Classe", "Class"), fmt: (x) => className(x) },
    { key: "count", label: t("Itens", "Items"), num: true, fmt: (x) => (x == null ? null : num(x, 0)) },
    { key: "value", label: t("Valor (R$)", "Value (R$)"), num: true, fmt: (x) => (x == null ? null : big(x)),
      title: (r) => (r.value == null ? t("O informe não precifica esta classe", "The report does not price this class") : undefined) },
    { key: "share", label: t("% do valor declarado", "% of priced value"), num: true, fmt: (x) => (x == null ? null : pct(x, 1)), cls: () => "fii-calc" },
  ];
  const holdCols: Col<any>[] = [
    { key: "asset_class", label: t("Classe", "Class"), fmt: (x) => className(x) },
    { key: "name", label: t("Ativo", "Asset"), title: (r) => r.issuer ?? undefined },
    { key: "ticker", label: "Ticker" },
    { key: "series", label: t("Emissão/série", "Issue/series"), fmt: (x, r) => [r.issue, x].filter((z) => z != null && z !== "").join("/") || null },
    { key: "maturity", label: t("Vencimento", "Maturity"), fmt: date },
    { key: "quantity", label: t("Qtde", "Qty"), num: true, fmt: (x) => (x == null ? null : num(x, 0)) },
    { key: "value", label: t("Valor (R$)", "Value (R$)"), num: true, fmt: (x) => (x == null ? null : big(x)) },
  ];
  const holdings = p ? [...p.financial_assets, ...p.fund_holdings].sort((x: any, y: any) => (y.value ?? -1) - (x.value ?? -1)) : [];

  // Imóveis: every building of the report, biggest revenue share first. Columns that only apply to some
  // classes (for sale, under construction) appear when the report fills them for at least one building.
  const props: any[] = (p?.properties ?? []).slice().sort((x: any, y: any) => (y.revenue_share ?? -1) - (x.revenue_share ?? -1));
  const s = p?.summary ?? {};
  const pc = (x: any) => (x == null ? null : pct(x, 1));
  const n0 = (x: any) => (x == null ? null : num(x, 0));
  const asGiven = (x: any) => (x == null ? null : Math.abs(x) >= 1000 ? big(x) : num(x, 2));
  const noUnit = t("Valor como veio da brapi (a fonte não documenta a unidade)", "Value as provided by brapi (the source documents no unit)");
  const propCols: Col<any>[] = [
    { key: "name", label: t("Imóvel", "Property"), fmt: (x, r) => x ?? (r.confidential ? t("(confidencial)", "(confidential)") : null) },
    { key: "address", label: t("Endereço", "Address") },
    { key: "class", label: t("Classe", "Class") },
    { key: "area", label: t("Área (m²)", "Area (m²)"), num: true, fmt: n0 },
    { key: "units", label: t("Unid.", "Units"), num: true, fmt: n0 },
    { key: "vacancy_rate", label: t("Vacância", "Vacancy"), num: true, fmt: pc },
    { key: "delinquency_rate", label: t("Inadimpl.", "Delinquency"), num: true, fmt: pc },
    { key: "revenue_share", label: t("% receita", "% revenue"), num: true, fmt: (x) => (x == null ? null : pct(x, 2)),
      headTitle: t("Participação do imóvel nas receitas do fundo", "Property's share of the fund's revenue") },
  ];
  const optCols: Col<any>[] = [
    { key: "leased_rate", label: t("% locado", "% leased"), num: true, fmt: pc },
    { key: "sold_rate", label: t("% vendido", "% sold"), num: true, fmt: pc },
    { key: "construction_progress", label: t("Obra realiz.", "Built (actual)"), num: true, fmt: pc },
    { key: "construction_progress_expected", label: t("Obra prev.", "Built (planned)"), num: true, fmt: pc },
    { key: "construction_cost", label: t("Custo obra realiz.", "Build cost (actual)"), num: true, fmt: asGiven, headTitle: noUnit },
    { key: "construction_cost_expected", label: t("Custo obra prev.", "Build cost (planned)"), num: true, fmt: asGiven, headTitle: noUnit },
    { key: "invested_share", label: t("% investido", "% invested"), num: true, fmt: pc },
  ];
  propCols.push(...optCols.filter((c) => props.some((r) => r[c.key] != null)));
  const propHead = [
    props.length === s.properties || s.properties == null ? `${props.length}` : `${props.length}/${s.properties}`,
    s.properties_area != null ? `${t("área total", "total area")} ${num(s.properties_area, 0)} m²` : null,
    s.vacancy_rate != null ? `${t("vacância física", "physical vacancy")} ${pct(s.vacancy_rate, 2)}` : null,
  ].filter(Boolean).join(" · ");

  fill(v.body,
    fixtureNote(d), errChips(d),
    p ? el("div", { class: "chips", style: { padding: "6px 8px" } },
      chip(`${t("Informe trimestral", "Quarterly report")} ${date(p.reference_date)} · v${p.version ?? "?"}`),
      chip(`${t("Valor declarado", "Declared value")}: R$ ${big(p.summary?.declared_value)}`),
      chip(`${t("Itens", "Items")}: ${p.summary?.total_items ?? "—"} · ${t("imóveis", "properties")} ${p.summary?.properties ?? "—"}`),
      c ? chip(`${t("Top 5", "Top 5")}: ${c.top_share != null ? pct(c.top_share, 1) : "—"} ${t("do valor declarado", "of declared value")}`, t("Calculado", "Computed"), true) : null,
      a?.unpriced?.length ? chip(`${t("sem valor no informe", "not priced in the report")}: ${a.unpriced.map(className).join(", ")}`) : null)
      : el("div", { class: "note" }, t("Carteira indisponível na fonte.", "Portfolio not available from the source.")),
    a ? sect("Alocação por classe de ativo", "Allocation by asset class") : null,
    a ? table(a.rows, allocCols, { sortable: true }) : null,
    mx.rows.length > 1 ? sect("Histórico da alocação (R$, classes com valor)", "Allocation history (R$, priced classes)") : null,
    mx.rows.length > 1 ? stackedBars(mx.rows.map((r: any) => ({ label: `${r.date.slice(5, 7)}/${r.date.slice(2, 4)}`, parts: r.values })), mx.classes, className, (x) => big(x)) : null,
    props.length ? sect("Imóveis", "Properties", propHead) : null,
    props.length ? table(props, propCols, { sortable: true }) : null,
    !props.length && s.properties ? el("div", { class: "note" },
      t(`O informe conta ${s.properties} imóveis, mas a fonte não trouxe a lista.`, `The report counts ${s.properties} properties, but the source sent no list.`)) : null,
    holdings.length ? sect("Ativos financeiros e cotas de fundos", "Financial assets and fund units", `${holdings.length}`) : null,
    holdings.length ? table(holdings, holdCols, { sortable: true }) : null,
    p?.lands?.length ? sect("Terrenos", "Land") : null,
    p?.lands?.length ? table(p.lands, [{ key: "name", label: t("Terreno", "Land") }, { key: "address", label: t("Endereço", "Address") },
      { key: "area", label: t("Área (m²)", "Area (m²)"), num: true, fmt: (x) => (x == null ? null : num(x, 0)) }]) : null,
    p?.rights?.length ? sect("Direitos", "Rights") : null,
    p?.rights?.length ? table(p.rights, [{ key: "name", label: t("Direito", "Right") }, { key: "description", label: t("Descrição", "Description") },
      { key: "value", label: t("Valor (R$)", "Value (R$)"), num: true, fmt: (x) => (x == null ? null : big(x)) }]) : null);
  // Export: every item of the report in one sheet (one row per item, "Seção" column), raw values (rates as fractions);
  // columns the report leaves empty for this fund are left out.
  const tag = (pt: string, en: string, rows: any[] | undefined, extra: (r: any) => any = () => ({})) =>
    (rows ?? []).map((r) => ({ ...r, section: t(pt, en), ...extra(r) }));
  const items = [
    ...tag("Imóvel", "Property", props),
    ...tag("Ativo financeiro", "Financial asset", p?.financial_assets, (r) => ({ class: className(r.asset_class) })),
    ...tag("Cota de fundo", "Fund unit", p?.fund_holdings, (r) => ({ class: className(r.asset_class) })),
    ...tag("Terreno", "Land", p?.lands),
    ...tag("Direito", "Right", p?.rights),
  ];
  const expCols = ([
    { key: "section", label: t("Seção", "Section") },
    ...propCols,
    ...optCols,
    { key: "issuer", label: t("Emissor", "Issuer") },
    { key: "issuer_cnpj", label: t("CNPJ do emissor", "Issuer CNPJ") },
    { key: "ticker", label: "Ticker" },
    { key: "issue", label: t("Emissão", "Issue") },
    { key: "series", label: t("Série", "Series") },
    { key: "maturity", label: t("Vencimento", "Maturity") },
    { key: "quantity", label: t("Qtde", "Qty") },
    { key: "value", label: t("Valor (R$)", "Value (R$)") },
    { key: "equity_share", label: t("% do PL", "% of equity") },
    { key: "description", label: t("Descrição", "Description") },
    { key: "confidential", label: t("Confidencial", "Confidential"), raw: (r) => (r.confidential ? t("sim", "yes") : null) },
  ] as Col<any>[]).filter((c, i, all) => all.findIndex((x) => x.key === c.key) === i
    && items.some((r) => { const x = c.raw ? c.raw(r) : r[c.key]; return x != null && x !== ""; }));
  v.setExport(() => tableExport(`${d.symbol}_carteira`, items, expCols));
  sectionStatus(v, d, t("% e concentração calculados", "% and concentration computed"));
}

/** Open a document link in the system browser / a new window (links come from brapi `fields`). */
const openLink = (url: string) => el("button", { class: "btn sm", onclick: () => window.open(url, "_blank", "noopener") }, t("abrir", "open"));

function renderReports(v: View, d: any) {
  v.subtitle(d.symbol);
  const monthly: any[] = d.monthly ?? [];
  const L = d.latest;
  const brkCols: Col<any>[] = [
    { key: "key", label: t("Linha", "Line"), fmt: (x) => lineName(x) },
    { key: "value", label: "R$", num: true, fmt: (x) => (x == null ? null : big(x)) },
    { key: "share", label: "%", num: true, fmt: (x) => (x == null ? null : pct(x, 1)), cls: () => "fii-calc" },
  ];
  const repCols: Col<any>[] = [
    { key: "reference_date", label: t("Mês", "Month"), fmt: (x) => (x ? `${x.slice(5, 7)}/${x.slice(0, 4)}` : null) },
    { key: "total_assets", label: t("Ativo", "Assets"), num: true, fmt: fmtKind("money") },
    { key: "equity", label: "PL", num: true, fmt: fmtKind("money") },
    { key: "total_liabilities", label: t("Passivo", "Liabilities"), num: true, fmt: fmtKind("money") },
    { key: "nav_per_share", label: t("VP/cota", "NAV/unit"), num: true, fmt: fmtKind("price") },
    { key: "monthly_return", label: t("Retorno", "Return"), num: true, fmt: fmtKind("pct") },
    { key: "monthly_yield", label: "DY", num: true, fmt: fmtKind("pct") },
    { key: "admin_fee_rate", label: t("Tx. adm.", "Admin fee"), num: true, fmt: (x) => (x == null ? null : pct(x, 3)) },
    { key: "investors", label: t("Cotistas", "Unitholders"), num: true, fmt: (x) => (x == null ? null : big(x)) },
    { key: "leverage", label: t("Passivo/ativo", "Liab./assets"), num: true, fmt: fmtKind("pct"), cls: () => "fii-calc" },
    { key: "liquid_share", label: t("Liquidez/ativo", "Liquid/assets"), num: true, fmt: fmtKind("pct"), cls: () => "fii-calc" },
  ];
  const finCols: Col<any>[] = [
    { key: "year", label: t("Exercício", "Year") },
    { key: "reference_date", label: t("Referência", "Reference"), fmt: date },
    { key: "document_type", label: t("Documento", "Document") },
    { key: "delivered", label: t("Entrega", "Delivered"), fmt: date },
    { key: "auditor_opinion", label: t("Parecer do auditor", "Auditor opinion") },
    { key: "link", label: "", fmt: (x) => (x ? openLink(x) : null) },
  ];
  const annual: any[] = d.annual ?? [];
  fill(v.body,
    fixtureNote(d), errChips(d),
    L ? sect("Composição do ativo — informe mensal", "Asset breakdown — monthly report", date(L.reference_date)) : null,
    L ? el("div", { class: "cols" }, table(L.assets, brkCols), table(L.liabilities, brkCols)) : null,
    monthly.length ? sect("Informes mensais (CVM)", "Monthly reports (CVM)", t("itálico = calculado", "italic = computed")) : null,
    monthly.length ? table(monthly, repCols, { sortable: true }) : el("div", { class: "note" }, t("Informes mensais indisponíveis na fonte.", "Monthly reports not available from the source.")),
    sect("Demonstrações financeiras auditadas (DFIN)", "Audited financial statements (DFIN)",
      t("a brapi traz os metadados e o link do documento, não as linhas do balanço", "brapi provides metadata and the document link, not statement lines")),
    d.financials?.length ? table(d.financials, finCols, { sortable: true }) : el("div", { class: "note" }, t("Nenhuma demonstração na fonte.", "No statements from the source.")),
    sect("Informes anuais (CVM)", "Annual reports (CVM)"),
    annual.length ? el("div", { style: { padding: "0 8px 8px" } }, annual.map((r) =>
      el("details", {},
        el("summary", {}, `${r.year ?? ""} · ${date(r.reference_date)} · ${t("seções", "sections")}: ${r.sections.join(", ") || "—"} `,
          ...r.links.map((l: any) => openLink(l.url))),
        el("dl", { class: "kv" }, Object.entries(r.fields).flatMap(([k, val]) => kv(k, typeof val === "object" ? JSON.stringify(val) : val))))))
      : el("div", { class: "note" }, t("Nenhum informe anual na fonte.", "No annual report from the source.")));
  v.setExport(() => tableExport(`${d.symbol}_informes`, monthly, repCols));
  sectionStatus(v, d, t("passivo/ativo e liquidez calculados", "leverage and liquidity computed"));
}

// ------------------------------------------------------------------ FIIS
register({
  name: "FIIS",
  tails: ["CARTEIRA"],
  title: ["Lista / screening de FIIs", "FII list / screen"],
  usage: "FIIS [expressão]   ex.: FIIS dy > 10% and pvp < 0.95",
  help: [
    "Todos os FIIs da brapi Pro (requer BRAPI_TOKEN) com segmento, tipo (papel/tijolo/híbrido/FoF), cotação, VP/cota, P/VP, DY 12m e cotistas — valores fornecidos pela brapi. Filtre por segmento e tipo e use a mesma gramática do SCREEN com as métricas preco, vp_cota, pvp, dy e cotistas (ex.: dy > 10% and pvp < 1 and cotistas > 10000). Cada critério mostra a cobertura; a política para dados ausentes é explícita (excluir ou reprovar). Ordene com 'dy' (crescente) ou '-dy' (decrescente). Clique numa linha para abrir o FII.",
    "Every FII on brapi Pro (needs BRAPI_TOKEN) with segment, type (paper/brick/hybrid/FoF), price, NAV/unit, P/NAV, 12m yield and unitholders — values provided by brapi. Filter by segment and type and use the SCREEN grammar with the metrics preco, vp_cota, pvp, dy and cotistas (e.g. dy > 10% and pvp < 1 and cotistas > 10000). Each criterion shows coverage; missing-data policy is explicit (exclude or fail). Sort with 'dy' (asc) or '-dy' (desc). Click a row to open the FII.",
  ],
  render(v) {
    const portfolioButton = el("button", { class: "btn", onclick: () => v.retail(["CARTEIRA"]) },
      t("Carteira", "Portfolio"));
    if (v.ctx.tails.includes("CARTEIRA")) {
      v.tool.replaceChildren(el("button", { class: "btn", "aria-pressed": "true", onclick: () => v.retail([]) },
        t("Carteira", "Portfolio")));
      void renderIncomePortfolio(v, "FII");
      return;
    }
    const expr = el("input", { class: "wide", value: v.ctx.tails.join(" ").toLowerCase(), placeholder: "dy > 10% and pvp < 1",
                               "aria-label": t("Expressão", "Expression") }) as HTMLInputElement;
    const seg = el("select", { title: t("Segmento", "Segment") }, el("option", { value: "" }, t("todos os segmentos", "all segments"))) as HTMLSelectElement;
    const typ = el("select", { title: t("Tipo", "Type") }, el("option", { value: "" }, t("todos os tipos", "all types"))) as HTMLSelectElement;
    const policy = el("select", { title: t("Dados ausentes", "Missing data") },
      el("option", { value: "exclude" }, t("ausente: excluir", "missing: exclude")),
      el("option", { value: "fail" }, t("ausente: reprovar", "missing: fail"))) as HTMLSelectElement;
    const sort = el("input", { value: "-dy", style: { width: "80px" }, title: t("Ordenação", "Sort") }) as HTMLInputElement;
    const go = el("button", { class: "btn primary", onclick: () => run() }, t("Executar", "Run"));
    const mandate = el("input", { class: "field", placeholder: t("Mandato", "Mandate"), "aria-label": t("Mandato", "Mandate") }) as HTMLInputElement;
    const management = el("input", { class: "field", placeholder: t("Gestão", "Management"), "aria-label": t("Gestão", "Management") }) as HTMLInputElement;
    v.tool.replaceChildren(seg, typ, mandate, management, expr, policy, sort, go, portfolioButton);
    expr.addEventListener("keydown", (e) => e.key === "Enter" && run());
    seg.addEventListener("change", () => run());
    typ.addEventListener("change", () => run());
    let filled = false;

    async function run() {
      loading(v, "brapi Pro");
      try {
        const d = await api(`/api/fii-list?${qs({ segment: seg.value, type: typ.value, mandate: mandate.value, tipoGestao: management.value, expr: expr.value.trim(), policy: policy.value, sort: sort.value })}`, { signal: v.signal });
        if (!filled) {
          seg.append(...d.segments.map((s: any) => el("option", { value: s.name }, `${s.name} (${s.n})`)));
          typ.append(...d.types.map((s: any) => el("option", { value: s.name }, `${typeLabel(s.name)} (${s.n})`)));
          filled = true;
        }
        if (!d.fiis.length) return emptyState(v, "Nenhum FII atende aos filtros", "No FII matches the filters");
        const cols: Col<any>[] = [
          { key: "symbol", label: "Ticker", title: (r) => r.name ?? undefined },
          { key: "name", label: t("Fundo", "Fund") },
          { key: "segment", label: t("Segmento", "Segment") },
          { key: "segment_type", label: t("Tipo", "Type"), fmt: (x) => typeLabel(x) },
          { key: "price", label: t("Cotação", "Price"), num: true, fmt: fmtKind("price") },
          { key: "nav_per_share", label: t("VP/cota", "NAV/unit"), num: true, fmt: fmtKind("price") },
          { key: "p_vp", label: "P/VP", num: true, fmt: fmtKind("multiple") },
          { key: "dy_12m", label: "DY 12m", num: true, fmt: fmtKind("pct") },
          { key: "investors", label: t("Cotistas", "Unitholders"), num: true, fmt: (x) => (x == null ? null : big(x)) },
          { key: "administrator", label: t("Administrador", "Administrator") },
        ];
        fill(v.body,
          el("div", { class: "chips", style: { padding: "6px 8px" } },
            el("span", { class: "covchip" }, `${d.matches} / ${d.universe} ${t("FIIs", "FIIs")}` + (d.universe !== d.total ? ` (${t("de", "of")} ${d.total})` : "")),
            ...d.coverage.map((c: any) => el("span", { class: "covchip", title: t("Cobertura do critério", "Criterion coverage") }, `${c.criterion}: ${c.available}/${c.total}`)),
            d.excluded_missing ? el("span", { class: "covchip" }, `${d.excluded_missing} ${t("excluídos por dado ausente", "excluded for missing data")}`) : null,
            el("span", { class: "covchip", title: d.metrics.join(", ") }, `${t("métricas", "metrics")}: ${d.metrics.join(" ")}`),
            d.fiis.length < d.matches ? el("span", { class: "covchip" }, t(`mostrando ${d.fiis.length}`, `showing ${d.fiis.length}`)) : null),
          d.fixture ? el("div", { class: "note warn" }, t("Dados FICTÍCIOS (modo fixtures) — apenas para testar a interface.", "FICTIONAL data (fixtures mode) — UI testing only.")) : null,
          table(d.fiis, cols, { sortable: true, onRow: (r) => v.run(`${r.symbol} FII`) }));
        v.setExport(() => tableExport("fiis", d.fiis, cols));
        v.status({ source: d.source, ingested: d.ingested_at, base: `${t("política", "policy")}: ${d.policy}`,
                   ...sourceBadge(d.source, d.ingested_at, 60 * 12, d.stale) });
      } catch (e) {
        showError(v, e);
      }
    }
    run();
  },
});
