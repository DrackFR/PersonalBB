// DESC (DES) — security description exactly as the terminal prints it: the title line, the two quote rows, the crimson
// bar (98 Report · 99 Contact IR, "Page 1/5 · Security Description: Equity"), the Profile / Issue Info / Ratios /
// Revenue & EPS / ESG tabs (Page Up / Page Down) and, on the profile, the company line with its FIGI, the business
// summary and three columns: price chart and price figures, estimates and dividend, corporate info, management and
// depositary receipts (desterm.ts draws them). Below the fold: multiples, analyst and FactSet consensus and the brapi
// v2 view. Only facts from the sources are shown: a missing one reads "—".
import { api, qs } from "../api";
import type { PricesV1 } from "../contracts.gen";
import { register, secLabel } from "../command";
import { tickerBox } from "./brapitkr";
import { big, date, num, srcText, t } from "../format";
import type { MenuItem } from "../menus";
import type { View } from "../types";
import { actBtn, box, boxHead, fnLink, head, kvRow, menuAct, numberKeys, redBar } from "../screen";
import { el, loading, showError, sourceBadge } from "../ui";
import { suggestedStrip } from "./actbar";
import { terminalChrome } from "../shell/bbterm";
import "./des.css";
import { securityHeader } from "../shell/sechead";
import { fsConfigured, fsForwardMemo, fsNotice, fsSupported, fsValues } from "./factsetkit";
import "./factset.css";
import * as brief from "./secbrief";
import {
  abbrev, bare, drawChart, gap, officerRows, priceStats, row, sect, shortDate, summary, type DesProfile, type PriceStats,
} from "./desterm";

/** Short names of the SCORE input fields (keys of fscores.FIELDS, which SCORE's full payload sends as `fields`; the
 *  summary sends only the keys). An unknown key shows as is. */
const SCORE_FIELDS: Record<string, [pt: string, en: string]> = {
  revenue: ["Receita líquida", "Revenue"], gp: ["Lucro bruto", "Gross profit"], sga: ["Despesas VG&A", "SG&A expense"],
  ebit: ["EBIT", "EBIT"], ni: ["Lucro líquido", "Net income"],
  ni_parent: ["Lucro atribuível aos controladores", "Income attributable to the parent"], cfo: ["Caixa operacional", "Cash from operations"],
  da: ["Depreciação e amortização", "D&A"], ta: ["Ativo total", "Total assets"], ca: ["Ativo circulante", "Current assets"],
  cl: ["Passivo circulante", "Current liabilities"], tl: ["Passivo total", "Total liabilities"], equity: ["Patrimônio líquido", "Total equity"],
  re: ["Lucros retidos", "Retained earnings"], rec: ["Contas a receber", "Receivables"], ppe: ["Imobilizado", "Net PP&E"],
  ltd: ["Dívida de longo prazo", "Long-term debt"], eq_issue: ["Emissão de ações", "Equity issued"], shares: ["Ações (média)", "Shares (average)"],
  shares_prior: ["Ações do ano anterior", "Prior-year shares"], mve: ["Valor de mercado do PL", "Market value of equity"],
};
const scoreField = (k: string) => (SCORE_FIELDS[k] ? t(...SCORE_FIELDS[k]) : k);

/** One DESC line with the latest fiscal year's Piotroski F, Altman Z and Beneish M, linking to SCORE. A cold summary
 *  reads 2–3 CVM DFPs (cached afterwards); any failure, or no data, leaves the line hidden. */
async function fillScores(v: View, target: HTMLElement, sec: string, open: () => void) {
  try {
    const s = await api(`/api/fscore/${encodeURIComponent(sec)}/summary`, { signal: v.signal });
    if (!s || s.status === "no_data") return;
    const z = s.altman_z == null ? "—" : num(s.altman_z, 2);
    const mm = s.beneish_m == null ? "—" : num(s.beneish_m, 2);
    const txt = s.status === "not_applicable" ? t("n/a (financeira)", "n/a (financial)")
      : `F ${s.piotroski ?? "—"}/${s.piotroski_max ?? "—"} · ${s.altman_variant_name ?? "Z"} ${z} · M ${mm}${s.beneish_flag ? " ⚑" : ""}`;
    const fy = s.fiscal_year ? ` ${s.fiscal_year}` : "";
    target.replaceChildren(fnLink(null, `${t("Scores", "Scores")}${fy}: ${txt}`, "SCORE", open));
    const miss = (s.missing ?? []).length ? (s.missing as string[]).map(scoreField).join(", ") : "";
    target.title = [
      s.status === "partial" ? t(`Parcial — insumos ausentes: ${miss || "—"}`, `Partial — missing inputs: ${miss || "—"}`) : null,
      s.beneish_flag ? t("⚑ Beneish M > −1,78 (sinal de possível manipulação, não prova)", "⚑ Beneish M > −1.78 (possible manipulation flag, not proof)") : null,
      `${t("Fonte", "Source")}: ${s.source ?? "—"}${s.as_of ? ` · ${t("em", "as of")} ${date(s.as_of)}` : ""}`,
    ].filter(Boolean).join("\n");
    target.hidden = false;
  } catch {
    // SCORE unavailable for this security (fund, ETF, source down): the line stays hidden.
  }
}

/** "FactSet Consensus | FH": FY1/FY2 consensus against the screen's price (display only, never exported). */
async function fillFactSet(v: View, target: HTMLElement, sec: string, price: number | null, cur: string, open: () => void) {
  if (!(await fsConfigured())) return;
  try {
    const f = (await fsForwardMemo([sec], v.signal)).get(sec);
    if (!f || f.error || !f.fy1) return;
    const x = fsValues(sec, f, price);
    const fy1 = f.fy1.label, fy2 = f.fy2?.label;
    const m = (a: number | null) => (a == null ? null : `${num(a, 2)}x`);
    const p = (a: number | null) => (a == null ? null : `${num(a * 100, 2)}%`);
    target.replaceChildren(box(boxHead(20, t("Consenso FactSet", "FactSet Consensus"), { label: "FH", run: open }),
      kvRow(t("P/L FY1 / FY2", "P/E FY1 / FY2"), x.fs_pe1 != null || x.fs_pe2 != null ? `${m(x.fs_pe1) ?? "—"} / ${m(x.fs_pe2) ?? "—"}` : null),
      kvRow(t("LPA FY1 / FY2", "EPS FY1 / FY2"), x.fs_eps1 != null ? `${num(x.fs_eps1, 2)} / ${x.fs_eps2 != null ? num(x.fs_eps2, 2) : "—"}` : null, `(${cur})`),
      kvRow(t("Cresc. LPA FY2", "EPS growth FY2"), x.fs_eps_g != null ? el("span", { class: x.fs_eps_g >= 0 ? "scr-up" : "scr-down" }, p(x.fs_eps_g)!) : null),
      kvRow(t("DY FY1", "DY FY1"), p(x.fs_dy1)),
      kvRow(t("Receita / EBITDA FY1", "Revenue / EBITDA FY1"), x.fs_rev1 != null ? `${big(x.fs_rev1)} / ${x.fs_ebitda1 != null ? big(x.fs_ebitda1) : "—"}` : null),
      el("div", { class: "scr-kv", title: fsNotice() }, el("span", { class: "scr-k fs-cons" }, `FY1 = ${fy1}${fy2 ? ` · FY2 = ${fy2}` : ""}`))));
    target.hidden = false;
  } catch { /* FactSet unavailable: the section stays hidden */ }
}

/** "Visão brapi v2" row of the profile (B3 equities): revenue by activity, control, next earnings, important news, fund
 *  money and insider flow, each from its own route (secbrief.ts), fetched after the page has drawn. A block without
 *  data is left out; when none has any, one muted line says so. Keys 22–27 open the function beside each block. */
function briefRow(v: View, sec: string): HTMLElement {
  const grid = el("div", { class: "des-boxes des-b3" });
  const note = el("div", { class: "des-note" }, t("Carregando dados da brapi v2…", "Loading brapi v2 data…"));
  const wrap = el("section", { class: "des-v2" }, el("div", { class: "des-v2h" }, el("span", { class: "des-gc" }, t("Visão brapi v2", "brapi v2 view")), note), grid);
  const run = (cmd: string) => () => v.run(cmd);
  const pc = (x: number | null | undefined, d = 1) => (x == null ? null : `${num(x * 100, d)}%`);
  const signed = (x: number | null | undefined, d = 1) => (x == null ? null : el("span", { class: x >= 0 ? "scr-up" : "scr-down" }, `${x > 0 ? "+" : ""}${num(x * 100, d)}%`));
  const money = (x: number | null | undefined) => (x == null ? null : `R$ ${big(x)}`);
  const smoney = (x: number | null | undefined) => (x == null ? null : el("span", { class: x >= 0 ? "scr-up" : "scr-down" }, `${x > 0 ? "+" : x < 0 ? "−" : ""}R$ ${big(Math.abs(x))}`));
  const grey = (x: string) => el("span", { class: "scr-grey" }, x);
  const slots: (HTMLElement | null)[] = [null, null, null, null, null, null];
  let pending = slots.length;
  const put = (i: number, node: HTMLElement | null) => {
    slots[i] = node;
    pending -= 1;
    if (v.signal.aborted) return;
    grid.replaceChildren(...slots.filter((x): x is HTMLElement => !!x));
    if (pending === 0) {
      const any = slots.some(Boolean);
      note.textContent = any ? "" : t("Sem dados da brapi v2 para este ativo (sem token, plano ou cobertura).", "No brapi v2 data for this security (no token, plan or coverage).");
      note.hidden = any;
    }
  };
  const foot = (...kids: (HTMLElement | string | null)[]) => el("div", { class: "scr-kv des-v2f" }, ...kids.filter((k): k is HTMLElement | string => k != null));
  void brief.revenue(sec).then((r) => put(0, r && box(boxHead(22, t("Receita por atividade", "Revenue by activity"), { label: "SEGM", run: run(`SEGM ${sec}`) }),
    ...r.acts.slice(0, 4).map((a) => kvRow(a.label, pc(a.share), a.growth != null ? signed(a.growth) : null, `${a.code}${a.growth != null ? ` · ${t("crescimento a/a ao lado", "YoY growth beside it")}` : ""}`)),
    foot(grey(r.lookThrough ? t("pela carteira do fundo (CVM)", "through the fund's portfolio (CVM)")
      : `${t("Exercício", "FY")} ${r.year ?? "—"}${r.total != null ? ` · ${t("soma dos segmentos", "segment sum")} ${r.currency ?? ""} ${big(r.total)}` : ""}${r.status ? ` · ${r.status}` : ""}`)))));
  void brief.control(sec).then((c) => put(1, c && box(boxHead(23, t("Controle", "Control"), { label: "OWNN", run: run(`OWNN ${sec}`) }),
    kvRow(t("Tipo", "Type"), brief.controlLabel(c.type), c.agreement ? grey(t("acordo", "agreement")) : null, c.agreement ? t("Controladores em acordo de acionistas", "Controllers bound by a shareholder agreement") : undefined),
    c.controllers.length
      ? kvRow(t("Controlador", "Controller"), el("span", { class: "des-ell", title: c.controllers.join(", ") }, c.controllers.slice(0, 2).join(", ") + (c.controllers.length > 2 ? ` +${c.controllers.length - 2}` : "")))
      : kvRow(t("Maior acionista", "Largest holder"), c.largest ? el("span", { class: "des-ell", title: c.largest }, c.largest) : null, pc(c.largestPct)),
    kvRow(t("Controle ON / total", "Control voting / total"), c.votingPct != null || c.totalPct != null ? `${pc(c.votingPct) ?? "—"} / ${pc(c.totalPct) ?? "—"}` : null),
    kvRow("Free float", pc(c.freeFloat)),
    foot(grey(`${c.fallback ? "CVM FRE" : "brapi v2 (FRE)"}${c.asOf ? ` · ${date(c.asOf)}` : ""}`), fnLink(null, t("Acionistas", "Holders"), "HDS", run(`${sec} HDS`))))));
  void brief.earnings(sec).then((e) => put(2, e && box(boxHead(24, t("Próximo resultado", "Next earnings"), { label: "ERN", run: run(`${sec} ERN`) }),
    kvRow(e.next ? `${e.next.kind}${e.next.period ? ` ${e.next.period}` : ""}` : t("Próxima entrega", "Next filing"), e.next ? date(e.next.date) : null,
      e.next?.days != null ? grey(t(`em ${e.next.days} d`, `in ${e.next.days} d`)) : null),
    e.call ? kvRow(t("Teleconferência", "Call"), date(e.call)) : null,
    kvRow(t("Último entregue", "Last filed"), e.last ? date(e.last.date) : null, e.last?.period ? grey(e.last.period) : null),
    foot(grey(`${e.source}${e.next?.status ? ` · ${e.next.status}` : ""}`)))));
  void brief.news(sec).then((n) => put(3, n && box(boxHead(25, t("Notícias importantes", "Important news"), { label: "CN", run: run(`${sec} CN`) }),
    ...n.items.map((x) => el("div", { class: "scr-kv des-news", title: `${x.title}\n${x.publisher}${x.importance != null ? ` · ${t("importância", "importance")} ${x.importance}/5` : ""}${x.sentiment ? ` · ${x.sentiment}` : ""}` },
      el("span", { class: "scr-k" }, date(x.at), x.importance != null ? el("span", { class: `des-imp i${Math.min(5, x.importance)}` }, `${x.importance}`) : null, x.event ? el("span", { class: "scr-kx" }, x.event) : null),
      x.url ? el("a", { class: "scr-v des-ell", href: x.url, target: "_blank", rel: "noopener noreferrer" }, x.title) : el("span", { class: "scr-v des-ell" }, x.title))),
    foot(grey(n.brapi ? t("brapi v2 · importância 1–5", "brapi v2 · importance 1–5") : t("feed local (sem brapi)", "local feed (no brapi)"))))));
  void brief.funds(sec).then((f) => put(4, f && box(boxHead(26, t("Dinheiro dos fundos", "Fund money"), { label: "CROWD", run: run("CROWD") }),
    kvRow(t("Em fundos", "Held by funds"), money(f.value), f.funds != null ? grey(`${num(f.funds, 0)} ${t("fundos", "funds")}`) : null),
    kvRow(t("Variação no mês", "Month's change"), smoney(f.change), f.changePct != null ? signed(f.changePct) : null,
      t("Variação da posição de todos os fundos sobre o mês anterior (carteiras CVM)", "Change of all funds' position over the month before (CVM portfolios)")),
    kvRow(t("Compradores / vendedores", "Buyers / sellers"), f.buyers != null || f.sellers != null ? `${f.buyers ?? "—"} / ${f.sellers ?? "—"}` : null),
    foot(grey(`${t("carteiras CVM de", "CVM portfolios of")} ${date(f.month)}`)))));
  void brief.insiders(sec).then((x) => put(5, x && box(boxHead(27, t("Insiders", "Insiders"), { label: "INS", run: run(`${sec} INS`) }),
    kvRow(t(`Saldo ${x.months}M`, `Net ${x.months}M`), smoney(x.net)),
    kvRow(t("Compras / vendas", "Buys / sells"), `${x.buys} / ${x.sells}`),
    kvRow(t("Comprado / vendido", "Bought / sold"), `${x.buyValue != null ? big(x.buyValue) : "—"} / ${x.sellValue != null ? big(x.sellValue) : "—"}`),
    foot(grey(`CVM ${t("por cargo", "by role")}${x.lastMonth ? ` · ${t("até", "to")} ${x.lastMonth}` : ""}`)))));
  return wrap;
}

const PAGES: [string, string, string][] = [["P1", "Perfil", "Profile"], ["P2", "Emissão", "Issue Info"], ["P3", "Indicadores", "Ratios"], ["P4", "Receita e LPA", "Revenue & EPS"], ["P5", "ESG", "ESG"]];

/** One paragraph from the registry facts (BR: CVM FCA; US: SEC/Finnhub profile). Never invented: unknown parts are left out. */
function describe(d: any): string {
  const s = d.security, c = d.company ?? {};
  if (s.market === "US") {
    const parts = [c.name ?? s.name];
    if (c.industry || c.sector) parts.push(t(`atua em ${[c.industry, c.sector].filter(Boolean).join(" / ")}`, `operates in ${[c.industry, c.sector].filter(Boolean).join(" / ")}`));
    if (c.situation) parts.push(t(`listada na ${c.situation}`, `listed on ${c.situation}`) + (c.ipo ? t(` desde ${date(c.ipo)}`, ` since ${date(c.ipo)}`) : ""));
    if (c.city) parts.push(t(`com sede em ${c.city}${c.country ? `, ${c.country}` : ""}`, `headquartered in ${c.city}${c.country ? `, ${c.country}` : ""}`));
    return parts.join(t(", ", ", ")) + ".";
  }
  if (s.market === "CRYPTO") return d.coin?.description ?? "";
  if (s.market === "PERP") {  // facts from the venue's instrument list only
    const cat = s.category_label ? t(s.category_label[0], s.category_label[1]) : s.category;
    return t(`Contrato perpétuo ${s.contract} na ${s.venue}${cat ? ` (${cat})` : ""}, sem vencimento, liquidado em ${s.collateral ?? "stablecoin"}, com funding a cada ${s.funding_interval ?? "1h"}${s.max_leverage ? ` e alavancagem máxima de ${s.max_leverage}x` : ""}${s.live_since ? `, negociado desde ${date(s.live_since)}` : ""}.` + (s.category === "pre_ipo" ? " Ativo pré-IPO: não há ação listada por trás; o preço de referência (oráculo) é o da própria plataforma e a unidade do contrato é definida por ela." : ""),
             `Perpetual contract ${s.contract} on ${s.venue}${cat ? ` (${cat})` : ""}, no expiry, settled in ${s.collateral ?? "a stablecoin"}, with funding every ${s.funding_interval ?? "1h"}${s.max_leverage ? ` and up to ${s.max_leverage}x leverage` : ""}${s.live_since ? `, trading since ${date(s.live_since)}` : ""}.` + (s.category === "pre_ipo" ? " Pre-IPO asset: there is no listed share behind it; the reference (oracle) price is the venue's own and the contract unit is set by the venue." : ""));
  }
  if (!c.name) return "";
  const bits: string[] = [];
  bits.push(t(`${c.name}${c.trade_name ? ` (${c.trade_name})` : ""} é companhia aberta${c.category ? ` de ${c.category.toLowerCase()}` : ""}`,
              `${c.name}${c.trade_name ? ` (${c.trade_name})` : ""} is a listed company${c.category ? ` (${c.category})` : ""}`));
  if (c.registered) bits.push(t(`registrada na CVM desde ${date(c.registered)}`, `registered with CVM since ${date(c.registered)}`));
  if (c.city) bits.push(t(`com sede em ${c.city}/${c.uf}`, `headquartered in ${c.city}/${c.uf}`));
  let txt = bits.join(", ") + ".";
  if (c.sector) txt += t(` Setor de atividade: ${c.sector}.`, ` Sector: ${c.sector}.`);
  if (c.control) txt += t(` Controle acionário: ${c.control.toLowerCase()}.`, ` Shareholder control: ${c.control.toLowerCase()}.`);
  if (c.situation) txt += t(` Situação do registro: ${c.situation.toLowerCase()}.`, ` Registration status: ${c.situation.toLowerCase()}.`);
  return txt;
}

/** DES sections for a perpetual (.PERP): the contract's live state from the venue — mark, oracle, premium, funding,
 *  open interest, 24 h volume, positions and leverage. Nothing derived beyond the premium and the funding annualised
 *  at its own interval (rate × periods per year). */
function perpBoxes(d: any, cur: string, monitor: () => void): HTMLElement[] {
  const p = d.perp ?? {}, s = d.security;
  const prem = p.mark != null && p.oracle ? (p.mark / p.oracle - 1) * 100 : null;
  const per = { "1h": 8760, "8h": 1095 }[p.funding_interval as string] ?? null;
  const sg = (x: number) => (x > 0 ? "+" : "");
  return [
    box(boxHead(9, t("Contrato perpétuo", "Perpetual contract"), { label: "PERP", run: monitor }),
      kvRow(t("Plataforma", "Venue"), p.venue ?? s.venue), kvRow(t("Contrato", "Contract"), p.contract ?? s.contract),
      kvRow(t("Categoria", "Category"), s.category_label ? t(s.category_label[0], s.category_label[1]) : s.category),
      kvRow("Mark", p.mark != null ? num(p.mark, p.mark < 1 ? 5 : 2) : null, `(${cur})`),
      kvRow(t("Oráculo", "Oracle"), p.oracle != null ? num(p.oracle, p.oracle < 1 ? 5 : 2) : null),
      kvRow(t("Prêmio sobre oráculo", "Premium to oracle"), prem != null ? `${sg(prem)}${num(prem, 3)}%` : null),
      kvRow(t("Var. 24 h", "24 h change"), p.change24_pct != null ? el("span", { class: p.change24_pct >= 0 ? "scr-up" : "scr-down" }, `${sg(p.change24_pct)}${num(p.change24_pct, 2)}%`) : null)),
    box(boxHead(10, t("Funding e posições", "Funding and positions")),
      kvRow(`Funding (${p.funding_interval ?? "1h"})`, p.funding != null ? `${sg(p.funding)}${num(p.funding * 100, 4)}%` : null,
            per && p.funding != null ? el("span", { class: "scr-grey" }, t(`≈ ${num(p.funding * per * 100, 1)}% a.a.`, `≈ ${num(p.funding * per * 100, 1)}% p.a.`)) : null),
      kvRow(t("Próximo funding", "Next funding"), p.next_funding ? new Date(p.next_funding).toLocaleTimeString() : null),
      kvRow(t("Contratos em aberto", "Open interest"), p.oi_usd != null ? `$ ${big(p.oi_usd)}` : null, p.oi != null ? el("span", { class: "scr-grey" }, `${num(p.oi, 2)} ${t("contr.", "contr.")}`) : null),
      kvRow(t("Volume 24 h", "24 h volume"), p.vol24_usd != null ? `$ ${big(p.vol24_usd)}` : null),
      p.longs != null ? kvRow(t("Posições compradas / vendidas", "Long / short accounts"), `${p.longs} / ${p.shorts}`) : null,
      kvRow(t("Alavancagem máx.", "Max leverage"), (p.max_leverage ?? s.max_leverage) ? `${p.max_leverage ?? s.max_leverage}x` : null),
      d.extra_error ? el("div", { class: "scr-kv" }, el("span", { class: "scr-grey" }, d.extra_error)) : null),
  ];
}

/** An old code the worker resolved through brapi v2 (/api/security: resolution, resolved_from): said, never hidden. */
function resolvedNote(d: any): HTMLElement | null {
  const r = d.resolution;
  if (!r?.note) return null;
  const [pt, en] = String(r.note).split(" / ");
  return el("div", { class: "note info", title: t("Resolução de ticker da brapi v2 (/tickers/resolve)", "brapi v2 ticker resolution (/tickers/resolve)") },
    t(pt, en ?? pt));
}

register({
  name: "DESC",
  title: ["Descrição do ativo", "Security description"],
  needsSecurity: true,
  aliases: ["DES"],
  tails: ["P1", "P2", "P3", "P4", "P5"],
  usage: "<TICKER> DESC [P1–P5]",
  help: [
    "Descrição do ativo no leiaute do terminal: Perfil (nome e FIGI, classificação, resumo do negócio, gráfico de 1 ano com preço, máxima/mínima de 52 semanas, variação no ano, valor de mercado, ações e posições vendidas; estimativas e proventos; dados corporativos, administração, retorno de 12 meses, beta e recibos de depósito), Emissão (códigos e cadastro), Indicadores (das demonstrações como arquivadas), Receita e LPA (5 exercícios) e ESG (notas de governança). Page Down/Page Up trocam de página; os números dos quadros (6 BI, 8 CHART, 9 EE, 12 DIV, 14 site, 15–18 MGMT) abrem a função ao lado. Abaixo da primeira tela: múltiplos (10), consenso de analistas (19 ANR), consenso FactSet (20 FH) e, numa ação da B3, a Visão brapi v2: receita por atividade (22 SEGM), controle e free float (23 OWNN / HDS), próximo resultado (24 ERN), as 3 notícias mais recentes com importância ≥ 3 (25 CN), o dinheiro dos fundos no ativo (26 CROWD) e o saldo dos insiders em 6 meses (27 INS). Fontes: Yahoo (perfil e estimativas), OpenFIGI, CVM (FCA), SEC, brapi/Tiingo, Finnhub (EUA); recibos de depósito não têm fonte gratuita.",
    "Security description in the terminal's layout: Profile (name and FIGI, classification, business summary, 1-year chart with price, 52-week high/low, year-to-date change, market cap, shares and short interest; estimates and dividend; corporate info, management, 12-month return, beta and depositary receipts), Issue Info (codes and registry), Ratios (from the as-filed statements), Revenue & EPS (5 fiscal years) and ESG (governance scores). Page Down/Page Up switch pages; the box numbers (6 BI, 8 CHART, 9 EE, 12 DIV, 14 website, 15–18 MGMT) open the function beside them. Below the first screen: multiples (10), analyst consensus (19 ANR), FactSet consensus (20 FH) and, on a B3 equity, the brapi v2 view: revenue by activity (22 SEGM), control and free float (23 OWNN / HDS), next earnings (24 ERN), the 3 latest stories with importance ≥ 3 (25 CN), fund money in the security (26 CROWD) and the insiders' 6-month net flow (27 INS). Sources: Yahoo (profile and estimates), OpenFIGI, CVM (FCA), SEC, brapi/Tiingo, Finnhub (US); depositary receipts have no free source.",
  ],
  async render(v) {
    const sec = v.ctx.security ?? "";
    const page = Math.max(0, PAGES.findIndex(([k]) => v.ctx.tails.includes(k)));
    const goPage = (i: number) => v.retail(i ? [PAGES[i][0]] : []);
    const run = (fn: string) => () => v.run(`${sec} ${fn}`);
    let site: string | null = null;
    const ir = (): MenuItem[] => [
      { label: t("Site da empresa", "Company website"), disabled: !site, run: () => site && window.open(site.startsWith("http") ? site : `https://${site}`, "_blank") },
      { label: t("Documentos arquivados (DOCS)", "Filed documents (DOCS)"), run: run("DOCS") },
      { label: t("Administração (MGMT)", "Management (MGMT)"), run: run("MGMT"), sep: true },
      { label: t("Eventos da empresa (CACS)", "Company events (CACS)"), run: run("CACS") },
      { label: t("Datas de resultado (ERN)", "Earnings dates (ERN)"), run: run("ERN") },
      { label: t("Calendário de proventos (DVDCAL)", "Dividend calendar (DVDCAL)"), run: () => v.run(`DVDCAL ${sec}`) },
      { label: t("Estudo de evento (EVTS)", "Event study (EVTS)"), run: run("EVTS"), sep: true },
    ];
    // The kind from the terminal label ("CDI Index", "BRENT Comdty", "USDBRL Curncy", "BTC-USD Crypto"): macro ids
    // such as CDI carry no suffix of their own.
    const lbl = secLabel(sec);
    const kind = lbl.endsWith(" Crypto") ? t("Cripto", "Crypto") : lbl.endsWith(" Index") ? t("Índice", "Index")
      : lbl.endsWith(" Comdty") ? t("Commodity", "Commodity") : lbl.endsWith(" Curncy") ? t("Moeda", "Currency") : t("Ação", "Equity");
    const pgTip = t("Page Up / Page Down", "Page Up / Page Down");
    const chrome = terminalChrome(v, { cls: "des-term", key: /(Equity|Index|Comdty|Curncy|Crypto)$/.exec(lbl)?.[1] });
    const equity = !/ (Index|Comdty|Curncy|Crypto)$/.test(lbl) && !/\.PERP$/.test(sec);
    v.tool.replaceChildren(head(
      redBar({ sec, acts: [actBtn(98, t("Relatório", "Report"), run("TEAR")), menuAct(99, t("Contato RI", "Contact IR"), ir, false)],
               right: [el("span", { class: "des-pg" }, `${t("Página", "Page")} ${page + 1}/${PAGES.length}`), `${t("Descrição do ativo", "Security Description")}: ${kind}`] }),
      el("div", { class: "dt-tabs", role: "tablist", title: pgTip }, ...PAGES.map(([, pt, en], i) =>
        el("button", { type: "button", class: `dt-tab${i === page ? " on" : ""}`, role: "tab", "aria-selected": String(i === page), onclick: () => goPage(i) }, t(pt, en))))));
    const openSite = () => { if (site) window.open(site.startsWith("http") ? site : `https://${site}`, "_blank"); };
    const keys: Record<number, () => void> = page === 2
      ? { 1: run("FIN RAT RENT"), 2: run("FIN RAT CRED"), 3: run("FIN RAT VALU"), 98: run("TEAR") }
      : page > 0 ? { 98: run("TEAR") }
      : { 6: run("BI"), 8: run("CHART"), 9: run("EE"), 10: run("FIN RAT VALU"), 12: run("DIV"), 14: openSite, 15: run("MGMT"), 16: run("MGMT"), 17: run("MGMT"),
          18: run("MGMT"), 19: run("ANR"), 20: run("FH"), 98: run("TEAR"),
          ...(brief.isB3(sec) ? { 22: () => v.run(`SEGM ${sec}`), 23: () => v.run(`OWNN ${sec}`), 24: run("ERN"), 25: run("CN"), 26: () => v.run("CROWD"), 27: run("INS") } as Record<number, () => void> : {}) };
    // 99 opens a menu: after numberKeys has closed the menus of the number just typed.
    numberKeys(v, (n) => (keys[n] ? (keys[n](), true)
      : n === 99 ? (setTimeout(() => (v.tool.querySelector('[data-n="99"]') as HTMLElement | null)?.click()), true) : false));
    v.body.addEventListener("keydown", (e) => {
      if (e.key === "PageDown" && page < PAGES.length - 1) { e.preventDefault(); goPage(page + 1); }
      if (e.key === "PageUp" && page > 0) { e.preventDefault(); goPage(page - 1); }
    }, { signal: v.signal });  // the body outlives this render
    // The shared security header (logo, ticker, price, change, market state, freshness) leads the screen; the price comes
    // from the bars and quote this screen loads below, so it asks for none of its own.
    const hd = securityHeader(v, { sec, own: false, terminal: true });
    loading(v, "CVM / SEC");
    try {
      const [d, px, dv] = await Promise.all([
        api(`/api/security/${sec}`, { signal: v.signal }),
        api<PricesV1>(`/api/prices/${sec}?${qs({ years: 2 })}`, { signal: v.signal }).catch(() => null),
        /\.(CRYPTO|PERP)$/.test(sec) ? Promise.resolve(null) : api(`/api/div/${sec}`, { signal: v.signal }).catch(() => null),
      ]);
      const s = d.security, c = d.company ?? {}, q = d.quote ?? {}, m = d.metrics;
      site = c.weburl ?? d.coin?.homepage ?? null;
      v.subtitle(s.name ?? "");
      chrome.name(c.name ?? s.name ?? sec);
      const ps = px?.bars ? priceStats(px.bars) : null;
      const cur = s.currency ?? (s.market === "US" ? "USD" : "BRL");
      // open / high / low of the last bar when it carries a real range (single-value series have open = high = low = close)
      const lb = px?.bars?.length ? px.bars[px.bars.length - 1] : null;
      const ranged = !!lb && lb.high != null && lb.low != null && lb.high > 0 && lb.low > 0 && !(lb.high === lb.low && lb.open === lb.close);
      hd.update(ps ? { last: ps.last, chg: ps.chg, pct: ps.pct, currency: cur, date: ps.date ?? (q.time ? String(q.time) : null), source: q.source ?? s.source,
                       ingested: q.ingested_at ?? s.ingested_at, stale: !!q.stale, volume: ps.volume,
                       ...(ranged && lb ? { open: lb.open ?? null, high: lb.high ?? null, low: lb.low ?? null } : {}), spark: ps.all.slice(-30).map((x) => x.close!) }
        : q.price != null ? { last: q.price, chg: null, pct: null, currency: cur, date: q.time ? String(q.time) : null, source: q.source ?? s.source,
                              ingested: q.ingested_at ?? s.ingested_at, stale: !!q.stale, volume: q.volume ?? null } : null);
      const mcap = q.market_cap ?? d.market_cap ?? d.coin?.mcap ?? null;
      const perp = s.market === "PERP";
      let prof: DesProfile | null = null;
      const chartHost = el("div", { class: "dt-chart", role: "button", tabindex: "0", title: t("Abrir o gráfico (CHART)", "Open the chart (CHART)"),
                                    onclick: run("CHART"), onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") run("CHART")(); } });
      const paint = () => { if (ps && chartHost.isConnected) drawChart(chartHost, ps.all.slice(-253)); };
      const profile = el("div", {});
      let fitDesc = () => {};
      // B3: Yahoo has no next announcement date for most names; the ERN calendar (filed or estimated) stands in.
      let ern: DesProfile["earnings"] = null;
      const fillProfile = () => {
        const x = { s, c, q, m, d, ps, dv, cur, mcap, prof, ern, perp, equity, sec, site, chartHost, openSite, run, goPage };
        const built = profileView(x);
        fitDesc = built.fit;
        profile.replaceChildren(built.el);
        requestAnimationFrame(() => { fitDesc(); paint(); });
      };
      const page0 = () => {
        const total = d.consensus ? ["strongBuy", "buy", "hold", "sell", "strongSell"].reduce((a, k) => a + (d.consensus[k] ?? 0), 0) : 0;
        // Analyst consensus: Yahoo Finance (/api/analyst: counts, mean target, upside, FY1 EPS), filled after the page
        // draws; the Finnhub counts of /api/security show meanwhile and stay when Yahoo has nothing.
        const anrBox = () => {
          const fin = total ? [
            kvRow(t("Compra / Neutro / Venda", "Buy / Hold / Sell"), `${d.consensus.strongBuy + d.consensus.buy} / ${d.consensus.hold} / ${d.consensus.sell + d.consensus.strongSell}`),
            kvRow(t("Analistas", "Analysts"), String(total), `(${d.consensus.period} · Finnhub)`)] : [];
          const body = el("div", {}, ...(fin.length ? fin : [el("div", { class: "scr-kv" }, el("span", { class: "scr-grey" },
            /\.(CRYPTO|PERP)$/.test(sec) || sec.startsWith("^") ? t("Sem consenso na fonte", "No consensus from the source") : t("Buscando consenso…", "Fetching consensus…")))]));
          if (!/\.(CRYPTO|PERP)$/.test(sec) && !sec.startsWith("^")) {
            api<any>(`/api/analyst/${encodeURIComponent(sec)}`, { signal: v.signal }).then((a) => {
              const r = a.rec ?? {}, tg = a.target ?? {}, fy1 = a.periods?.fy1;
              const rows = [
                r.buy != null ? kvRow(t("Compra/Neutro/Venda", "Buy/Hold/Sell"), `${r.buy}/${r.hold}/${r.sell}`, undefined, r.key ? `${t("Recomendação", "Rating")}: ${r.key}` : undefined) : null,
                tg.mean != null ? kvRow(t("Alvo médio", "Mean target"), `${num(tg.mean, 2)}${tg.upside != null ? ` (${tg.upside > 0 ? "+" : ""}${num(tg.upside * 100, 1)}%)` : ""}`) : null,
                fy1?.eps != null ? kvRow(t(`LPA ${fy1.label}`, `EPS ${fy1.label}`), `${num(fy1.eps, 2)}${fy1.currency && fy1.currency !== a.currency ? ` ${fy1.currency}` : ""}`, undefined,
                  a.forward_pe != null ? t(`P/L 12M à frente ${num(a.forward_pe, 1)}x`, `Forward 12M P/E ${num(a.forward_pe, 1)}x`) : undefined) : null,
                r.n != null ? kvRow(t("Analistas", "Analysts"), String(r.n), undefined, "Yahoo Finance") : null].filter(Boolean) as HTMLElement[];
              if (rows.length) body.replaceChildren(...rows);
            }).catch(() => { if (!fin.length) body.replaceChildren(el("div", { class: "scr-kv" }, el("span", { class: "scr-grey" }, t("Sem consenso na fonte", "No consensus from the source")))); });
          }
          return box(boxHead(19, t("Consenso de analistas", "Analyst Consensus"), { label: "ANR", run: run("ANR") }), body);
        };
        fillProfile();
        // below the fold: what the terminal's first screen has no room for
        const extras = perp ? [] : [
          box(boxHead(10, t("Múltiplos", "Multiples"), { label: "FIN", run: run("FIN RAT VALU") }),
            el("div", { class: "des-rat" },
              kvRow(t("P/L", "P/E"), m?.pe != null ? num(m.pe, 2) : null),
              kvRow(t("P/VP", "P/B"), m?.pb != null ? num(m.pb, 2) : null),
              kvRow(t("P/Receita", "P/Sales"), m?.ps != null ? num(m.ps, 2) : null),
              kvRow("EV/EBITDA", m?.ev_ebitda != null ? num(m.ev_ebitda, 2) : null),
              kvRow("ROE", m?.roe != null ? `${num(m.roe, 1)}%` : null)),
            // SCORE line (Piotroski / Altman / Beneish, latest fiscal year): filled after the page draws.
            el("div", { class: "des-score", hidden: true })),
          anrBox(),
          // FactSet consensus (filled after the page draws, when a FactSet key is saved; display only).
          el("div", { class: "des-fs", hidden: true }),
        ];
        return el("div", { class: "des-page des-p0" }, resolvedNote(d), profile,
          extras.length && equity ? el("div", { class: "des-boxes des-x" }, ...extras) : null,
          // brapi v2 blocks (B3 equities): drawn empty, filled after the page is on screen.
          !perp && !s.market && brief.isB3(sec) ? briefRow(v, sec) : null);
      };
      const page1 = () => el("div", { class: "des-page" },
        el("div", { class: "des-boxes des-b3" },
          box(boxHead(null, t("Identificação", "Identifiers")),
            kvRow("Ticker", s.ticker), kvRow(t("Bolsa (MIC)", "Exchange (MIC)"), s.mic), kvRow(t("Moeda", "Currency"), cur), kvRow(t("Classe", "Class"), s.class),
            kvRow("ISIN", s.isin), s.market === "US" ? kvRow("EIN", c.cnpj) : kvRow("CNPJ", s.cnpj ?? c.cnpj), kvRow(t("Código CVM", "CVM code"), s.cd_cvm), kvRow("CIK", s.cik)),
          box(boxHead(null, t("Cadastro", "Registry")),
            kvRow(t("Razão social", "Legal name"), c.name), kvRow(t("Nome de pregão", "Trading name"), c.trade_name), kvRow(t("Categoria", "Category"), c.category),
            s.market === "US" ? kvRow(t("Bolsa", "Exchange"), c.situation) : kvRow(t("Situação", "Status"), c.situation),
            kvRow(t("Registro", "Registered"), c.registered ? date(c.registered) : null),
            s.market === "US" ? null : kvRow(t("Controle", "Control"), c.control), kvRow(t("Setor", "Sector"), c.sector), kvRow(t("Indústria", "Industry"), c.industry)),
          box(boxHead(null, t("Fontes", "Sources")),
            kvRow(t("Cadastro", "Registry"), s.source ?? c.source), kvRow(t("Cotação", "Quote"), q.source, q.brapi_api ? `(${q.brapi_api})` : undefined,
              q.brapi_v2_error ? `${t("brapi v2 não respondeu; v1", "brapi v2 did not answer; v1")}: ${q.brapi_v2_error}` : undefined), kvRow(t("Ingerido", "Ingested"), q.ingested_at ? date(q.ingested_at) : null)),
          tickerBox(v, s.ticker ?? sec)),
        describe(d) ? el("section", { class: "scr-box des-full" }, el("div", { class: "sect" }, t("Descrição", "Description")), el("p", { class: "des-desc des-open" }, describe(d))) : null);
      const body = el("div", { class: "des-center" }, page === 0 ? page0() : page === 1 ? page1() : page === 4 ? esgPage(null) : el("div", { class: "des-page" }, el("div", { class: "skeleton" }, el("div"), el("div"))));
      const plain = /\.(CRYPTO|PERP|IDX|CMD|FX|YF)$/.test(sec) || sec.startsWith("^");
      const foot = suggestedStrip(plain ? [["GP", t("Gráfico de preços", "Price chart"), run("CHART")], ["HP", t("Preços históricos", "Historical prices"), run("HP")], ["SEAR", t("Pesquisar no terminal", "Search the terminal"), () => v.run("SEAR")]]
        : [["FA", t("Demonstrações financeiras", "Financial analysis"), run("FIN")], ["GP", t("Gráfico de preços", "Price chart"), run("CHART")], ["ANR", t("Recomendações de analistas", "Analyst recommendations"), run("ANR")], ["DVD", t("Dividendos e proventos", "Dividends and splits"), run("DIV")], ["SKPI", t("KPIs setoriais (reguladores BR)", "BR regulator sector KPIs"), run("SKPI")]]);
      v.body.replaceChildren(el("div", { class: "des-wrap" }, el("div", { class: "des-scroll" }, body, foot)));
      v.status({ source: srcText([s.source, q.source, d.metrics ? "Finnhub" : null].filter(Boolean).join(" + ")), ingested: q.ingested_at ?? s.ingested_at,
                 base: d.brapi_error,
                 ...sourceBadge(q.source ?? s.source, q.ingested_at, 30, q.stale) });
      if (page === 2 || page === 3) body.replaceChildren(await statsPage(v, sec, page, cur));
      if (page === 0) {
        const ro = new ResizeObserver(() => requestAnimationFrame(() => { fitDesc(); paint(); }));
        ro.observe(chartHost);
        v.onDispose(() => ro.disconnect());
        void document.fonts.ready.then(() => fitDesc());
      }
      if (equity && page === 0 && brief.isB3(sec)) {
        void brief.earnings(sec).then((e) => {
          if (!e?.next || v.signal.aborted) return;
          ern = { date: e.next.date, estimated: /estim/i.test(e.next.status ?? "") };
          fillProfile();
        });
      }
      // The profile's own source (Yahoo + OpenFIGI) comes after the page is drawn: a slow Yahoo never holds the screen.
      if (equity && (page === 0 || page === 4)) {
        api<DesProfile>(`/api/des/${encodeURIComponent(sec)}`, { signal: v.signal }).then((p) => {
          prof = p;
          site = p.website ?? site;
          chrome.name(p.figi_name ?? c.name ?? s.name ?? sec);
          if (page === 0) fillProfile();
          else body.replaceChildren(esgPage(p));
        }).catch(() => { /* no profile for this security: its figures stay "—" */ });
      }
      const fsBox = body.querySelector<HTMLElement>(".des-fs");
      if (page === 0 && fsBox && fsSupported(sec)) void fillFactSet(v, fsBox, sec, ps?.last ?? q.price ?? null, cur, run("FH"));
      // Brazil has no market-data multiples: fill the section from the as-filed statements (FIN RAT, latest fiscal year).
      const rat = body.querySelector<HTMLElement>(".des-rat");
      if (page === 0 && rat && !m && !/\.(CRYPTO|PERP)$/.test(sec)) {
        rat.classList.add("loading");
        api(`/api/fin/${sec}?${qs({ doc: "DFP", stmt: "RAT", n: 1 })}`, { signal: v.signal }).then((r: any) => {
          const col = r.columns?.[0];
          const val = (code: string) => r.rows.find((x: any) => x.code === code)?.values?.[col] ?? null;
          const pctv = (x: number | null) => (x == null ? null : `${num(x * 100, 1)}%`);
          rat.replaceChildren(
            kvRow(t("P/L (12M)", "P/E (TTM)"), val("v2") != null ? num(val("v2"), 2) : null),
            kvRow("P/VP", val("v3") != null ? num(val("v3"), 2) : null),
            kvRow("EV/EBIT", val("v4") != null ? num(val("v4"), 2) : null),
            kvRow(t("Margem líquida", "Net margin"), pctv(val("m3"))),
            kvRow("ROE", pctv(val("r1"))),
            kvRow(t("Dív. líq./PL", "Net debt/Equity"), val("d4") != null ? num(val("d4"), 2) : null, col ? el("span", { class: "scr-grey" }, col.split("|")[0]) : null));
        }).catch(() => {}).finally(() => rat.classList.remove("loading"));
      }
      const scoreBox = body.querySelector<HTMLElement>(".des-score");
      if (page === 0 && scoreBox && !/\.(CRYPTO|PERP)$/.test(sec) && (s.market === "US" || s.cd_cvm || c.cd_cvm)) void fillScores(v, scoreBox, sec, run("SCORE"));
    } catch (e) {
      hd.update(null);
      showError(v, e);
    }
  },
});

/** Pages 3 (ratios from FIN RAT) and 4 (revenue and EPS from FIN KEY, five fiscal years). */
async function statsPage(v: View, sec: string, page: number, cur: string): Promise<HTMLElement> {
  const d = await api(`/api/fin/${sec}?${qs({ doc: "DFP", stmt: page === 2 ? "RAT" : "KEY", n: page === 2 ? 2 : 5 })}`, { signal: v.signal });
  const cols: string[] = [...d.columns].reverse();
  const newest = cols[cols.length - 1];
  const row = (code: string) => d.rows.find((r: any) => r.code === code);
  const fmt = (r: any, x: number | null | undefined) => (x == null ? null : r.unit === "pct" ? `${num(x * 100, 1)}%` : r.unit === "x" ? num(x, 2)
    : r.unit === "eps" ? num(x, 2) : num(x * (d.escala === "MIL" ? 1e-3 : d.escala === "UNIDADE" ? 1e-6 : 1), 1));
  if (page === 2) {
    const ratios = (n: number, title: string, re: RegExp, fn: string) => box(boxHead(n, title, { label: "FIN", run: () => v.run(`${sec} FIN RAT ${fn}`) }),
      ...d.rows.filter((r: any) => re.test(r.code)).map((r: any) => kvRow(t(r.label, r.label_en ?? r.label), fmt(r, r.values[newest]))));
    return el("div", { class: "des-page" },
      el("div", { class: "des-note" }, `${t("Demonstrações como arquivadas", "As-filed statements")} · ${cols.map((c) => c.split("|")[0]).join(" · ")}`),
      el("div", { class: "des-boxes des-b3" },
        ratios(1, t("Rentabilidade", "Profitability"), /^[mr]/, "RENT"),
        ratios(2, t("Crédito e liquidez", "Credit & liquidity"), /^[dl]/, "CRED"),
        ratios(3, t("Valuation", "Valuation"), /^v/, "VALU")));
  }
  const bars = (title: string, r: any) => {
    if (!r) return null;
    const vals = cols.map((c) => r.values[c] as number | null);
    const ok = vals.filter((x): x is number => x != null);
    if (!ok.length) return null;
    const hi = Math.max(0, ...ok), lo = Math.min(0, ...ok), span = hi - lo || 1;
    return box(boxHead(null, `${title}${r.unit === "eps" ? ` (${cur})` : t(` (milhões de ${cur})`, ` (${cur} millions)`)}`),
      el("div", { class: "des-bars" }, ...cols.map((c, i) => {
        const x = vals[i];
        const h = x == null ? 0 : (Math.abs(x) / span) * 100;
        return el("div", { class: "des-bar" },
          el("span", { class: "des-bv" }, fmt(r, x) ?? "—"),
          el("span", { class: "des-bt" }, el("span", { class: `des-bf${x != null && x < 0 ? " neg" : ""}`, style: { height: `${h}%` } })),
          el("span", { class: "des-bx" }, c.split("|")[0].replace(/^FY /, "")));
      })));
  };
  return el("div", { class: "des-page" },
    el("div", { class: "des-boxes des-b2" },
      bars(t("Receita líquida", "Revenue"), row("k05")),
      bars(t("LPA", "EPS"), row("k15")),
      bars(t("Lucro líquido", "Net income"), row("k13")),
      bars(t("Fluxo de caixa livre", "Free cash flow"), row("k19"))));
}

/** Page 5: the governance scores of the profile (ISS QualityScore through Yahoo, 1 = lowest risk, 10 = highest). No free
 *  source publishes environmental or social scores. */
function esgPage(p: DesProfile | null): HTMLElement {
  const g = p?.governance ?? {};
  const score = (k: string) => (g[k] != null ? `${g[k]}/10` : null);
  return el("div", { class: "des-page" },
    el("div", { class: "des-boxes des-b3" },
      box(boxHead(null, t("Governança (ISS QualityScore)", "Governance (ISS QualityScore)")),
        kvRow(t("Risco geral", "Overall risk"), score("overallRisk")), kvRow(t("Auditoria", "Audit"), score("auditRisk")),
        kvRow(t("Conselho", "Board"), score("boardRisk")), kvRow(t("Remuneração", "Compensation"), score("compensationRisk")),
        kvRow(t("Direitos dos acionistas", "Shareholder rights"), score("shareHolderRightsRisk"))),
      box(boxHead(null, t("Ambiental e social", "Environmental and social")),
        kvRow(t("Ambiental", "Environmental"), null), kvRow(t("Social", "Social"), null))),
    el("div", { class: "des-note" }, t("1 = menor risco, 10 = maior (Yahoo). Notas ambientais e sociais não têm fonte gratuita.",
      "1 = lowest risk, 10 = highest (Yahoo). Environmental and social scores have no free source.")));
}

/** The first screen of the profile: company and classification lines, business summary, three columns. */
function profileView(x: {
  s: any; c: any; q: any; m: any; d: any; ps: PriceStats | null; dv: any; cur: string; mcap: number | null; prof: DesProfile | null;
  ern: DesProfile["earnings"]; perp: boolean; equity: boolean; sec: string; site: string | null; chartHost: HTMLElement; openSite: () => void;
  run: (fn: string) => () => void; goPage: (i: number) => void;
}): { el: HTMLElement; fit: () => void } {
  const { s, c, q, m, d, ps, dv, cur, prof: p, perp, equity, run } = x;
  const name = p?.figi_name ?? c.name ?? s.name ?? s.ticker ?? x.sec;
  const industry = p?.industry ?? c.industry ?? c.sector ?? (perp && s.category_label ? t(s.category_label[0], s.category_label[1]) : null);
  const text = p?.description ?? describe(d);
  const desc = text ? summary(text, () => x.goPage(1)) : null;

  // ---- column 1: price chart and price figures
  const n2 = (a: number) => num(a, Math.abs(a) < 1 ? 4 : 2);
  const sign = (a: number) => (a >= 0 ? "+" : "");
  const pxChg = ps ? `${n2(ps.last)}/${ps.pct != null ? bare(`${sign(ps.pct)}${num(ps.pct, 2)}%`) : "—"}` : q.price != null ? n2(q.price) : null;
  const hi = ps?.hi?.value ?? (!s.market ? q.high52 : null), lo = ps?.lo?.value ?? (!s.market ? q.low52 : null);
  const cap = p?.market_cap || x.mcap || null;
  const col1 = el("div", { class: "dt-col" },
    sect(8, t("Gráfico de preços", "Price Chart"), { label: "GP", run: run("CHART") }),
    ps ? x.chartHost : el("div", { class: "dt-chart dt-none" }, t("Sem histórico de preços", "No price history")),
    row(`${t("Px/Var 1D", "Px/Chg 1D")} (${cur})`, pxChg),
    row(t("Máx 52 sem", "52 Wk H"), hi != null ? n2(hi) : null, { at: 128, mid: ps?.hi ? `(${shortDate(ps.hi.date)})` : null, midCls: "dt-up" }),
    row(t("Mín 52 sem", "52 Wk L"), lo != null ? n2(lo) : null, { at: 128, mid: ps?.lo ? `(${shortDate(ps.lo.date)})` : null }),
    row(t("Var. no ano/%", "YTD Change/%"), ps?.ytd != null ? `${num(ps.ytd, 2)}/${num(ps.ytdPct, 2)}%` : null, { cls: "dt-rule" }),
    row(t("Valor merc.", "Mkt Cap"), abbrev(cap), { at: 146, mid: `(${cur})` }),
    ...(equity ? [
      row(t("Ações/Float", "Shrs Out/Float"), p?.shares != null ? `${abbrev(p.shares, true)}/${abbrev(p.float, true) ?? "—"}` : null),
      row(t("Vendido/% float", "SI/% of Float"), p?.short != null ? `${abbrev(p.short, true)}/${p.short_pct != null ? `${num(p.short_pct, 2)}%` : "—"}` : null),
      row(t("Dias p/ cobrir", "Days to Cover"), p?.short_ratio != null ? num(p.short_ratio, 1) : null),
    ] : [row(t("Volume", "Volume"), (ps?.volume ?? q.volume) != null ? big(ps?.volume ?? q.volume) : null)]));

  if (!equity) {
    // Perpetuals, coins, indices: the chart column as above, their own figures beside it.
    const boxes = perp ? perpBoxes(d, cur, run("PERP")) : [box(boxHead(13, t("Informações", "Information")),
      kvRow(t("Moeda", "Currency"), cur), kvRow(t("Bolsa", "Exchange"), s.mic), kvRow(t("Último pregão", "Last session"), ps ? date(ps.date) : null),
      x.site ? kvRow(t("Site", "Website"), el("button", { type: "button", class: "dt-link", onclick: x.openSite }, x.site.replace(/^https?:\/\//, "").replace(/\/$/, ""))) : null)];
    return {
      el: el("div", {}, el("div", { class: "dt-name" }, el("span", { class: "dt-nm" }, name)),
        desc?.el ?? null, el("div", { class: "dt-grid" }, col1, ...boxes.map((b) => el("div", { class: "dt-col des-page" }, b)))),
      fit: desc?.fit ?? (() => {}),
    };
  }

  // ---- column 2: estimates and dividend (dividends: trailing-12-month cash per share over the last price)
  const cut = new Date(Date.parse(ps?.date ?? new Date().toISOString().slice(0, 10)) - 365 * 864e5).toISOString().slice(0, 10);
  const paid = (dv?.items ?? []).filter((y: any) => y.rate != null && !/BONIF|DESDOB|GRUP|SPLIT/i.test(y.label ?? ""));
  const ttm = paid.filter((y: any) => (y.ex_date ?? "") >= cut).reduce((a: number, y: any) => a + y.rate, 0);
  const lastDiv = paid.reduce((a: any, y: any) => (!a || (y.ex_date ?? "") > (a.ex_date ?? "") ? y : a), null);
  const yld = p?.dividend_yield ?? (ps && ttm ? (ttm / ps.last) * 100 : null);
  const pays = !!(p?.dividend_rate || ttm);
  const f2 = (a: number | null | undefined) => (a == null ? null : num(a, 2));
  const next = p?.earnings ?? x.ern;
  const per = p?.est_period ? `${p.est_period.slice(5, 7)}/${p.est_period.slice(2, 4)}` : null;
  const col2 = el("div", { class: "dt-col" },
    sect(9, t("Estimativas", "Estimates"), { label: "EE", run: run("EE") }),
    row(t("Data", "Date"), shortDate(next?.date), { at: 185, mid: next?.estimated ? "(E)" : null }),
    row(t("P/L", "P/E"), f2(p?.pe ?? m?.pe)),
    row(t("P/L est.", "Est P/E"), f2(p?.pe_est), { at: 149, mid: per }),
    row(t("LPA 12M", "T12M EPS"), f2(p?.eps_ttm ?? m?.eps_ttm), { at: 149, mid: `(${cur})` }),
    row(t("LPA est.", "Est EPS"), f2(p?.eps_est)),
    row(t("PEG est.", "Est PEG"), f2(p?.peg)),
    gap(),
    sect(12, t("Proventos", "Dividend"), { label: "DVD", run: run("DIV") }),
    row(t("Yield bruto ind.", "Ind Gross Yield"), yld != null && pays ? `${num(yld, 2)}%` : p || dv ? "N.A." : null),
    gap(),
    ...(pays
      ? [row(t("Dvd/ação ind.", "Ind Dvd/Shr"), f2(p?.dividend_rate ?? ttm), { at: 149, mid: `(${cur})` }),
         row(t("Último", "Last Dvd"), lastDiv ? num(lastDiv.rate, 4) : null, { at: 149, mid: lastDiv ? shortDate(lastDiv.ex_date) : null, cls: "dt-rule" }),
         gap()]
      : [el("div", { class: "dt-r" }, el("span", { class: "dt-k" }, p || dv ? t("Sem proventos em dinheiro", "No cash dividends") : "—")), gap(true), gap()]),
    row(t("Multiclasse (EV)", "Multi-shares (EV)"), p?.multi_share == null ? null : p.multi_share ? "Y" : "N"));

  // ---- column 3: corporate info, management, depositary receipts
  const site = x.site ? x.site.replace(/^https?:\/\//, "").replace(/\/$/, "") : null;
  const where = p?.city ? [p.city, p.state, p.country].filter(Boolean).join(", ")
    : [c.city && (c.uf ? `${c.city}/${c.uf}` : c.city), c.country].filter(Boolean).join(", ");
  const beta = p?.beta ?? m?.beta;
  const col3 = el("div", { class: "dt-col" },
    sect(13, t("Dados corporativos", "Corporate Info")),
    el("div", { class: "dt-r" }, el("span", { class: "dt-n" }, "14)"),
      site ? el("button", { type: "button", class: "dt-link", title: t("Abrir o site (tecla 14)", "Open the website (key 14)"), onclick: x.openSite }, site) : el("span", { class: "dt-v missing" }, "—")),
    el("div", { class: "dt-r" }, el("span", { class: "dt-k dt-ell", title: where }, where || "—")),
    el("div", { class: "dt-r" }, el("span", { class: "dt-k" }, t("Empreg.", "Empls")), el("span", { class: "dt-w" }, p?.employees != null ? num(p.employees, 0) : "—")),
    sect(15, t("Administração", "Management"), { label: "MGMT", run: run("MGMT") }),
    ...officerRows(p, run("MGMT")),
    row(t("Ret. total 12M", "12M Tot Ret"), ps?.tr12 != null ? `${num(ps.tr12, 2)}%` : null, { cls: "dt-top" }),
    row(t("Beta vs SPX", "Beta vs SPX"), f2(beta)),
    sect(21, t("Recibos de depósito", "Depositary Receipts")),
    row(t("Recibos ativos", "Active Receipts"), null, { title: t("Sem fonte gratuita", "No free source") }));

  const cls = industry ? el("span", { class: "dt-cls" }, el("span", { class: "dt-k" }, t("Classificação", "Classification")), ` ${industry}`) : null;
  return {
    el: el("div", {},
      el("div", { class: "dt-name" }, el("span", { class: "dt-nm", title: name }, name),
        el("span", {}, el("span", { class: "dt-k" }, "FIGI"), el("span", { class: "dt-w" }, p?.figi ?? "—"))),
      el("div", { class: "dt-bi" }, el("button", { type: "button", class: "dt-primer", onclick: run("BI") },
        el("span", { class: "dt-n" }, "6)"), t("Introdução BI Research", "BI Research Primer"), el("i", {}, "|"), "BICO", el("i", {}, "»")), cls),
      desc?.el ?? null,
      el("div", { class: "dt-grid" }, col1, col2, col3)),
    fit: desc?.fit ?? (() => {}),
  };
}
