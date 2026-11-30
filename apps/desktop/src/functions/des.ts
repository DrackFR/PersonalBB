// DESC (DES) — security description in the terminal's layout: the crimson bar (98 Report · 99 Contact IR, "Page 1/4 ·
// Security Description: Equity" at the right), the Profile / Issue Info / Ratios / Revenue & EPS tabs (Page Up / Page
// Down), and on the profile the amber company line with its identifiers, a description built from the registry, the
// numbered sections ("8) Price Chart | GP »", "6) …", multiples, dividends, corporate info, analysts, trading) and the
// suggested functions at the foot. Only facts from the sources are shown: a missing one reads "—".
import { api, qs } from "../api";
import type { PricesV1 } from "../contracts.gen";
import { register, secLabel } from "../command";
import { tickerBox } from "./brapitkr";
import { big, curSym, date, num, srcText, t } from "../format";
import type { MenuItem } from "../menus";
import type { View } from "../types";
import { actBtn, box, boxHead, fnLink, head, kvRow, menuAct, numberKeys, redBar, tabsRow } from "../screen";
import { el, loading, showError, sourceBadge } from "../ui";
import { suggestedStrip } from "./actbar";
import "./des.css";
import { logo } from "../design/marks";
import { securityHeader } from "../shell/sechead";
import { fsConfigured, fsForwardMemo, fsNotice, fsSupported, fsValues } from "./factsetkit";
import "./factset.css";
import * as brief from "./secbrief";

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
    target.replaceChildren(box(boxHead(16, t("Consenso FactSet", "FactSet Consensus"), { label: "FH", run: open }),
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

const PAGES: [string, string, string][] = [["P1", "Perfil", "Profile"], ["P2", "Emissão", "Issue Info"], ["P3", "Indicadores", "Ratios"], ["P4", "Receita e LPA", "Revenue & EPS"]];

/** Price chart periods: label pt/en and days back from the last bar ("ytd": since 1 January). */
const PERIODS: [string, string, string, number | "ytd"][] = [
  ["1M", "1M", "1M", 31], ["3M", "3M", "3M", 92], ["6M", "6M", "6M", 183], ["YTD", "No ano", "YTD", "ytd"], ["1Y", "1A", "1Y", 365], ["2Y", "2A", "2Y", 731],
];
const PERIOD_KEY = "pbb.des.period";

interface Bar { date: string; close: number | null; adj_close?: number | null; volume?: number | null; split_adj?: number; close_raw?: number | null }

/** Closes in today's shares: US bars carry each bar's factor of later splits (split_adj, from the split events);
 *  sources that already give split-adjusted closes send none. A B3 bar with close_raw is already restated by the
 *  worker (contract prices.v1): never divided again. */
function splitAdjusted(b: Bar[]): Bar[] {
  return b.map((x) => (x.split_adj && x.close != null && x.close_raw == null ? { ...x, close: x.close / x.split_adj } : x));
}

/** Price figures from daily bars: 1-day change, 52-week high/low with dates, year to date, 12-month total return.
 *  The 52-week and 12-month figures need a year of bars; with less they are left out (the quote's own 52-week range
 *  is shown instead). */
function priceStats(bars: Bar[]) {
  const b = splitAdjusted(bars.filter((x) => x.close != null).sort((x, y) => (x.date < y.date ? -1 : x.date > y.date ? 1 : 0)));
  if (!b.length) return null;
  const last = b[b.length - 1], prev = b[b.length - 2];
  const cut = new Date(Date.parse(last.date) - 365 * 864e5).toISOString().slice(0, 10);
  const full = b[0].date <= cut;
  const yr = b.filter((x) => x.date >= cut);
  const hi = full ? yr.reduce((a, x) => (x.close! > a.close! ? x : a), yr[0]) : null;
  const lo = full ? yr.reduce((a, x) => (x.close! < a.close! ? x : a), yr[0]) : null;
  const ytdBase = [...b].reverse().find((x) => x.date < `${last.date.slice(0, 4)}-01-01`);
  const adj = (x: Bar) => x.adj_close ?? x.close!;
  const yearAgo = full ? b.find((x) => x.date >= cut) : undefined;
  return {
    last: last.close!, date: last.date, chg: prev ? last.close! - prev.close! : null, pct: prev ? (last.close! / prev.close! - 1) * 100 : null,
    hi, lo, ytd: ytdBase ? last.close! - ytdBase.close! : null, ytdPct: ytdBase ? (last.close! / ytdBase.close! - 1) * 100 : null,
    tr12: yearAgo ? (adj(last) / adj(yearAgo) - 1) * 100 : null, volume: last.volume ?? null, series: yr, all: b,
  };
}

const SVG = "http://www.w3.org/2000/svg";
const svgEl = <K extends keyof SVGElementTagNameMap>(tag: K, attrs: Record<string, string | number>) => {
  const n = document.createElementNS(SVG, tag);
  for (const [k, x] of Object.entries(attrs)) n.setAttribute(k, String(x));
  return n;
};

/** The profile's price chart, drawn at the host's size (redrawn when it changes): an area under the close line, the
 *  last price marked on the right-hand scale, months below. Colours are the chart tokens, through the des-c* classes
 *  of des.css, so the chart follows the theme by itself. */
function drawChart(host: HTMLElement, bars: Bar[]) {
  const W = Math.max(160, Math.round(host.clientWidth)), H = Math.max(100, Math.round(host.clientHeight));
  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, class: "des-chart", "aria-hidden": "true" });
  const v = bars.map((x) => x.close!);
  if (v.length < 2) { host.replaceChildren(svg); return; }
  const padR = 56, padB = 18, padT = 8;
  const hi = Math.max(...v), lo = Math.min(...v), span = hi - lo || Math.abs(hi) || 1;
  const x = (i: number) => (i / (v.length - 1)) * (W - padR - 1);
  const y = (p: number) => padT + ((hi - p) / span) * (H - padB - padT);
  const dp = hi < 10 ? 2 : hi < 1000 ? 2 : 0;
  // horizontal grid and the price scale
  for (let k = 0; k <= 4; k++) {
    const p = lo + (span * k) / 4, yy = y(p);
    svg.append(svgEl("line", { x1: 0, x2: W - padR, y1: yy.toFixed(1), y2: yy.toFixed(1), class: "des-cg" }));
    const tx = svgEl("text", { x: W - padR + 6, y: (yy + 3.5).toFixed(1), class: "des-ct" });
    tx.textContent = num(p, dp);
    svg.append(tx);
  }
  const pts = v.map((p, i) => `${x(i).toFixed(1)},${y(p).toFixed(1)}`).join(" ");
  const gid = `desg${Math.random().toString(36).slice(2, 8)}`;
  const grad = svgEl("linearGradient", { id: gid, x1: 0, x2: 0, y1: 0, y2: 1 });
  grad.append(svgEl("stop", { offset: 0, class: "des-cs0" }), svgEl("stop", { offset: 1, class: "des-cs1" }));
  const defs = svgEl("defs", {});
  defs.append(grad);
  svg.append(defs,
    svgEl("polygon", { points: `0,${H - padB} ${pts} ${x(v.length - 1).toFixed(1)},${H - padB}`, fill: `url(#${gid})` }),
    svgEl("polyline", { points: pts, class: "des-cl" }));
  // the last price: a dotted line across and its figure on the scale
  const ly = y(v[v.length - 1]);
  svg.append(svgEl("line", { x1: 0, x2: W - padR, y1: ly.toFixed(1), y2: ly.toFixed(1), class: "des-clast" }),
    svgEl("rect", { x: W - padR + 2, y: (ly - 8).toFixed(1), width: padR - 4, height: 16, class: "des-cbox" }));
  const lt = svgEl("text", { x: W - padR + 6, y: (ly + 3.5).toFixed(1), class: "des-cbt" });
  lt.textContent = num(v[v.length - 1], dp);
  svg.append(lt);
  // month labels: every month on short ranges, every quarter on long ones
  const step = bars.length > 300 ? 3 : bars.length > 130 ? 2 : 1;
  let month = "", lastX = -99;
  bars.forEach((b, i) => {
    const m = b.date.slice(0, 7);
    if (m !== month && i > 0 && (Number(m.slice(5)) - 1) % step === 0 && x(i) - lastX > 46 && x(i) < W - padR - 20) {
      const tx = svgEl("text", { x: x(i).toFixed(1), y: H - 4, "text-anchor": "middle", class: "des-ct" });
      tx.textContent = m.slice(5) === "01"
        ? m.slice(0, 4)
        : new Date(`${m}-15`).toLocaleDateString(t("pt-BR", "en-US"), { month: "short" }).replace(".", "");
      svg.append(tx);
      lastX = x(i);
    }
    month = m;
  });
  host.replaceChildren(svg);
}

/** The bars of one chart period (`all` sorted oldest first). */
function periodBars(all: Bar[], p: number | "ytd"): Bar[] {
  if (!all.length) return all;
  const last = all[all.length - 1].date;
  const from = p === "ytd" ? `${last.slice(0, 4)}-01-01` : new Date(Date.parse(last) - p * 864e5).toISOString().slice(0, 10);
  const out = all.filter((x) => x.date >= from);
  return out.length >= 2 ? out : all.slice(-2);
}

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

/** A group of label/value rows under a muted caption (the key metrics columns). */
const group = (caption: string, ...rows: (HTMLElement | null)[]) =>
  el("div", { class: "des-grp" }, el("div", { class: "des-gc" }, caption), ...rows.filter((r): r is HTMLElement => !!r));

/** A small chain icon for the site link (currentColor). */
/** An old code the worker resolved through brapi v2 (/api/security: resolution, resolved_from): said, never hidden. */
function resolvedNote(d: any): HTMLElement | null {
  const r = d.resolution;
  if (!r?.note) return null;
  const [pt, en] = String(r.note).split(" / ");
  return el("div", { class: "note info", title: t("Resolução de ticker da brapi v2 (/tickers/resolve)", "brapi v2 ticker resolution (/tickers/resolve)") },
    t(pt, en ?? pt));
}

function linkIcon() {
  const svg = svgEl("svg", { viewBox: "0 0 16 16", width: 12, height: 12, "aria-hidden": "true", class: "des-li" });
  svg.append(svgEl("path", { d: "M6.5 9.5l3-3M7 4.5l1.3-1.3a2.6 2.6 0 0 1 3.7 3.7L10.7 8.2M9 11.5l-1.3 1.3a2.6 2.6 0 0 1-3.7-3.7L5.3 7.8" }));
  return svg;
}

register({
  name: "DESC",
  title: ["Descrição do ativo", "Security description"],
  needsSecurity: true,
  aliases: ["DES"],
  tails: ["P1", "P2", "P3", "P4"],
  usage: "<TICKER> DESC [P1–P4]",
  help: [
    "Descrição do ativo no leiaute do terminal: Perfil (nome, classificação, descrição a partir do cadastro, gráfico de 1 ano, máxima/mínima de 52 semanas, variação no ano, valor de mercado, múltiplos, proventos, informações corporativas, consenso de analistas e retorno total de 12 meses), Emissão (códigos e cadastro), Indicadores (das demonstrações como arquivadas) e Receita e LPA (5 exercícios). Page Down/Page Up trocam de página; os números dos quadros (6, 8, 9, 12, 14…) abrem a função ao lado. Numa ação da B3 o Perfil traz ainda a Visão brapi v2, carregada depois da página: receita por atividade (22 SEGM), controle e free float (23 OWNN / HDS), próximo resultado (24 ERN), as 3 notícias mais recentes com importância ≥ 3 (25 CN), o dinheiro dos fundos no ativo e a variação do mês (26 CROWD) e o saldo dos insiders em 6 meses (27 INS); um quadro sem dados não aparece. Fontes: CVM (FCA), SEC, brapi/Tiingo, Finnhub (EUA).",
    "Security description in the terminal's layout: Profile (name, classification, a description from the registry, 1-year chart, 52-week high/low, year-to-date change, market cap, multiples, dividends, corporate info, analyst consensus and 12-month total return), Issue Info (codes and registry), Ratios (from the as-filed statements) and Revenue & EPS (5 fiscal years). Page Down/Page Up switch pages; the box numbers (6, 8, 9, 12, 14…) open the function beside them. On a B3 equity the Profile also has the brapi v2 view, loaded after the page: revenue by activity (22 SEGM), control and free float (23 OWNN / HDS), next earnings (24 ERN), the 3 latest stories with importance ≥ 3 (25 CN), fund money in the security and the month's change (26 CROWD) and the insiders' 6-month net flow (27 INS); a box without data is left out. Sources: CVM (FCA), SEC, brapi/Tiingo, Finnhub (US).",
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
    v.tool.replaceChildren(head(
      redBar({ sec, acts: [actBtn(98, t("Relatório", "Report"), run("TEAR")), menuAct(99, t("Contato RI", "Contact IR"), ir)],
               right: [el("span", { class: "des-pg" }, `${t("Página", "Page")} ${page + 1}/${PAGES.length}`), `${t("Descrição do ativo", "Security Description")}: ${kind}`] }),
      el("div", { class: "des-tabs", title: pgTip }, tabsRow(PAGES.map(([, pt, en], i) => ({ label: t(pt, en), on: i === page, run: () => goPage(i) }))))));
    const openSite = () => { if (site) window.open(site.startsWith("http") ? site : `https://${site}`, "_blank"); };
    const keys: Record<number, () => void> = page === 2
      ? { 1: run("FIN RAT RENT"), 2: run("FIN RAT CRED"), 3: run("FIN RAT VALU"), 98: run("TEAR") }
      : { 6: run("FIN"), 8: run("CHART"), 9: run("FIN RAT VALU"), 12: run("DIV"), 14: openSite, 15: run("EST"), 16: run("FH"), 98: run("TEAR"),
          ...(page === 0 && brief.isB3(sec) ? { 22: () => v.run(`SEGM ${sec}`), 23: () => v.run(`OWNN ${sec}`), 24: run("ERN"), 25: run("CN"), 26: () => v.run("CROWD"), 27: run("INS") } as Record<number, () => void> : {}) };
    // 99 opens a menu: after numberKeys has closed the menus of the number just typed.
    numberKeys(v, (n) => (keys[n] ? (keys[n](), true)
      : n === 99 ? (setTimeout(() => (v.tool.querySelector('[data-n="99"]') as HTMLElement | null)?.click()), true) : false));
    v.body.addEventListener("keydown", (e) => {
      if (e.key === "PageDown" && page < PAGES.length - 1) { e.preventDefault(); goPage(page + 1); }
      if (e.key === "PageUp" && page > 0) { e.preventDefault(); goPage(page - 1); }
    }, { signal: v.signal });  // the body outlives this render
    // The shared security header (logo, ticker, price, change, market state, freshness) leads the screen; the price comes
    // from the bars and quote this screen loads below, so it asks for none of its own.
    const hd = securityHeader(v, { sec, own: false });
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
      const ps = px?.bars ? priceStats(px.bars) : null;
      const cur = s.currency ?? (s.market === "US" ? "USD" : "BRL");
      const sym = curSym(cur);
      // open / high / low of the last bar when it carries a real range (single-value series have open = high = low = close)
      const lb = px?.bars?.length ? px.bars[px.bars.length - 1] : null;
      const ranged = !!lb && lb.high != null && lb.low != null && lb.high > 0 && lb.low > 0 && !(lb.high === lb.low && lb.open === lb.close);
      hd.update(ps ? { last: ps.last, chg: ps.chg, pct: ps.pct, currency: cur, date: ps.date ?? (q.time ? String(q.time) : null), source: q.source ?? s.source,
                       ingested: q.ingested_at ?? s.ingested_at, stale: !!q.stale, volume: ps.volume,
                       ...(ranged && lb ? { open: lb.open ?? null, high: lb.high ?? null, low: lb.low ?? null } : {}), spark: ps.all.slice(-30).map((x) => x.close!) }
        : q.price != null ? { last: q.price, chg: null, pct: null, currency: cur, date: q.time ? String(q.time) : null, source: q.source ?? s.source,
                              ingested: q.ingested_at ?? s.ingested_at, stale: !!q.stale, volume: q.volume ?? null } : null);
      const mcap = q.market_cap ?? d.market_cap ?? d.coin?.mcap ?? null;
      const name = c.name ?? s.name ?? s.ticker ?? sec;
      const perp = s.market === "PERP";
      const page0 = () => {
        // Dividends: trailing-12-month cash per share over the last price.
        const cut = new Date(Date.parse(ps?.date ?? new Date().toISOString().slice(0, 10)) - 365 * 864e5).toISOString().slice(0, 10);
        const divs = (dv?.items ?? []).filter((x: any) => x.rate != null && (x.ex_date ?? "") >= cut && !/BONIF|DESDOB|GRUP|SPLIT/i.test(x.label ?? ""));
        const ttm = divs.reduce((a: number, x: any) => a + x.rate, 0);
        const lastDiv = (dv?.items ?? []).filter((x: any) => x.rate != null && !/BONIF|DESDOB|GRUP|SPLIT/i.test(x.label ?? ""))
          .reduce((a: any, x: any) => (!a || (x.ex_date ?? "") > (a.ex_date ?? "") ? x : a), null);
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
          return box(boxHead(15, t("Consenso de analistas", "Analyst Consensus"), { label: "ANR", run: run("ANR") }), body);
        };
        const id = s.market === "US" ? ["CIK", s.cik] : s.isin ? ["ISIN", s.isin] : ["CNPJ", s.cnpj ?? c.cnpj];
        const where = [c.city && (c.uf ? `${c.city}/${c.uf}` : c.city), c.country ?? (!s.market && (s.cd_cvm || c.cd_cvm) ? "Brasil" : null)].filter(Boolean).join(", ");
        const siteText = site ? site.replace(/^https?:\/\//, "").replace(/\/$/, "") : "";

        // ---- hero: name, class, site, identifier, classification (the price, change and time are in the shared header)
        const hero = el("div", { class: "des-hero" },
          el("div", { class: "des-brand" }, logo(s.ticker ?? sec, 40), el("div", { class: "des-id" },
            el("div", { class: "des-name" }, el("span", { class: "des-nm", title: name }, name), el("span", { class: "badge manual des-kind" }, kind)),
            el("div", { class: "des-sub" },
              site ? el("button", { type: "button", class: "des-site", title: t("Abrir o site (tecla 14)", "Open the website (key 14)"), onclick: openSite }, linkIcon(), siteText) : null,
              id[1] ? el("span", { class: "des-si" }, el("span", { class: "des-cap" }, id[0]), ` ${id[1]}`) : null,
              c.sector || c.industry ? el("span", { class: "des-si" }, el("span", { class: "des-cap" }, t("Classificação", "Classification")), ` ${c.industry ?? c.sector}`) : null))));

        // ---- description with "See more" (the Issue Info page holds the registry in full)
        const text = describe(d);
        const desc = text ? el("div", { class: "des-dw" },
          el("p", { class: "des-desc", title: t("Montado a partir do cadastro da fonte (CVM FCA / SEC)", "Built from the source's registry (CVM FCA / SEC)") }, text),
          el("button", { type: "button", class: "des-more", onclick: () => goPage(1) }, t("Ver mais", "See more"))) : null;

        // ---- price chart: period control and the chart (click: CHART)
        let per = "1Y";
        try { per = localStorage.getItem(PERIOD_KEY) ?? "1Y"; } catch { /* storage off */ }
        if (!PERIODS.some((p) => p[0] === per)) per = "1Y";
        const chartHost = el("div", { class: "des-cw", role: "button", tabindex: "0", title: t("Abrir o gráfico (CHART)", "Open the chart (CHART)"),
                                      onclick: run("CHART"), onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") run("CHART")(); } });
        const segHost = el("span", { class: "des-per" });
        const paint = () => { if (ps && chartHost.isConnected) drawChart(chartHost, periodBars(ps.all, PERIODS.find((p) => p[0] === per)![3])); };
        const paintSeg = () => {
          segHost.replaceChildren(el("div", { class: "seg sm", role: "group", "aria-label": t("Período", "Period") }, ...PERIODS.map(([k, pt, en]) =>
            el("button", { type: "button", class: k === per ? "on" : "", "aria-pressed": String(k === per), onclick: () => {
              per = k;
              try { localStorage.setItem(PERIOD_KEY, k); } catch { /* storage off */ }
              paintSeg(); paint();
            } }, t(pt, en)))));
        };
        paintSeg();
        if (ps) {
          const ro = new ResizeObserver(() => requestAnimationFrame(paint));
          ro.observe(chartHost);
          v.onDispose(() => ro.disconnect());
        }
        const chartHead = (seg: HTMLElement | null) => {
          const h = boxHead(8, t("Gráfico de preços", "Price Chart"), { label: "GP", run: run("CHART") });
          h.classList.add("des-ch");
          if (seg) h.append(el("span", { class: "fa-gap" }), seg);
          return h;
        };
        const chart = el("section", { class: "scr-box des-chartbox" },
          chartHead(ps ? segHost : null),
          ps ? chartHost : el("div", { class: "scr-kv" }, el("span", { class: "scr-k" }, t("Sem histórico de preços", "No price history"))));

        // ---- key metrics: grouped columns
        const keyMetrics = el("section", { class: "scr-box des-km" },
          perp ? boxHead(6, t("Indicadores-chave", "Key metrics"), { label: "PERP", run: run("PERP") }) : boxHead(6, t("Indicadores-chave", "Key metrics"), { label: "FA", run: run("FIN") }),
          el("div", { class: "des-groups" },
            group(t("Preço", "Price"),
              kvRow(t("Px/Var 1D", "Px/Chg 1D"), ps ? `${num(ps.last, ps.last < 1 ? 4 : 2)}/${ps.pct != null ? `${ps.pct >= 0 ? "+" : ""}${num(ps.pct, 2)}%` : "—"}` : q.price != null ? num(q.price, 2) : null, `(${cur})`),
              kvRow(t("Máx 52 sem", "52 Wk H"), ps?.hi ? num(ps.hi.close, 2) : !s.market && q.high52 != null ? num(q.high52, 2) : null, ps?.hi ? el("span", { class: "scr-up" }, `(${date(ps.hi.date)})`) : null),
              kvRow(t("Mín 52 sem", "52 Wk L"), ps?.lo ? num(ps.lo.close, 2) : !s.market && q.low52 != null ? num(q.low52, 2) : null, ps?.lo ? el("span", { class: "scr-down" }, `(${date(ps.lo.date)})`) : null),
              kvRow(t("Var. no ano/%", "YTD Change/%"), ps?.ytd != null ? `${num(ps.ytd, 2)}/${num(ps.ytdPct, 2)}%` : null)),
            group(t("Mercado", "Market"),
              kvRow(t("Valor de mercado", "Mkt Cap"), mcap ? `${sym} ${big(mcap)}` : null, `(${cur})`),
              kvRow(t("Volume", "Volume"), (ps?.volume ?? q.volume) != null ? big(ps?.volume ?? q.volume) : null),
              perp ? null : kvRow(t("Retorno total 12M", "12M Tot Ret"), ps?.tr12 != null ? `${num(ps.tr12, 2)}%` : null),
              perp ? null : kvRow("Beta", m?.beta != null ? num(m.beta, 2) : null))));

        // ---- sections
        const boxes: HTMLElement[] = perp ? [
          ...perpBoxes(d, cur, run("PERP")),
          box(boxHead(21, t("Negociação", "Trading")),
            kvRow(t("Plataforma", "Venue"), s.mic), kvRow(t("Moeda", "Currency"), cur), kvRow(t("Colateral", "Collateral"), s.collateral),
            kvRow(t("Negocia desde", "Trading since"), s.live_since ? date(s.live_since) : null),
            kvRow(t("Horário", "Hours"), "24/7"),
            kvRow(t("Última vela", "Last candle"), ps ? date(ps.date) : null)),
        ] : [
          box(boxHead(9, t("Múltiplos", "Multiples"), { label: "FIN", run: run("FIN RAT VALU") }),
            el("div", { class: "des-rat" },
              kvRow("P/L", m?.pe != null ? num(m.pe, 2) : null),
              kvRow("P/VP", m?.pb != null ? num(m.pb, 2) : null),
              kvRow(t("P/Receita", "P/Sales"), m?.ps != null ? num(m.ps, 2) : null),
              kvRow("EV/EBITDA", m?.ev_ebitda != null ? num(m.ev_ebitda, 2) : null),
              kvRow(t("LPA 12M", "T12M EPS"), m?.eps_ttm != null ? num(m.eps_ttm, 2) : null, `(${cur})`),
              kvRow("ROE", m?.roe != null ? `${num(m.roe, 1)}%` : null)),
            // SCORE line (Piotroski / Altman / Beneish, latest fiscal year): filled after the page draws.
            el("div", { class: "des-score", hidden: true })),
          box(boxHead(12, t("Proventos", "Dividend"), { label: "DIV", run: run("DIV") }),
            kvRow(t("Dividend yield 12M", "Ind Gross Yield"), ps && ttm ? `${num((ttm / ps.last) * 100, 2)}%` : dv ? t("N.D.", "N.A.") : null),
            lastDiv ? kvRow(t("Último provento", "Last dividend"), `${num(lastDiv.rate, 4)}`, `(${date(lastDiv.ex_date)})`) : el("div", { class: "scr-kv" }, el("span", { class: "scr-k" }, t("Sem proventos em dinheiro", "No cash dividends"))),
            kvRow(t("Proventos em 12M", "Payments in 12M"), dv ? String(divs.length) : null)),
          box(boxHead(13, t("Informações corporativas", "Corporate Info")),
            site ? el("div", { class: "scr-kv" }, el("span", { class: "scr-k" }, t("Site", "Website")),
              el("button", { type: "button", class: "scr-v des-sitev", title: t("Abrir o site (tecla 14)", "Open the website (key 14)"), onclick: openSite }, siteText)) : null,
            where ? kvRow(t("Sede", "Location"), where) : null,
            s.market === "US" ? kvRow(t("Bolsa", "Exchange"), c.situation) : kvRow(t("Situação", "Status"), c.situation),
            s.market === "US" ? kvRow("IPO", c.ipo ? date(c.ipo) : null) : kvRow(t("Controle", "Control"), c.control)),
          anrBox(),
          // FactSet consensus (filled after the page draws, when a FactSet key is saved; display only).
          el("div", { class: "des-fs", hidden: true }),
          box(boxHead(21, t("Negociação", "Trading")),
            kvRow(t("Bolsa", "Exchange"), s.mic),
            kvRow(t("Moeda", "Currency"), cur),
            kvRow(t("Último pregão", "Last session"), ps ? date(ps.date) : q.time ? date(String(q.time)) : null)),
        ];
        const pageEl = el("div", { class: "des-page des-p0" },
          el("div", { class: "des-top" },
            el("div", { class: "des-left" }, resolvedNote(d), hero, desc, chart),
            el("div", { class: "des-right" }, keyMetrics, el("div", { class: "des-boxes" }, ...boxes))),
          // brapi v2 blocks (B3 equities): drawn empty, filled after the page is on screen.
          !perp && !s.market && brief.isB3(sec) ? briefRow(v, sec) : null);
        requestAnimationFrame(paint);
        return pageEl;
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
      const body = el("div", { class: "des-center" }, page === 0 ? page0() : page === 1 ? page1() : el("div", { class: "des-page" }, el("div", { class: "skeleton" }, el("div"), el("div"))));
      const plain = /\.(CRYPTO|PERP|IDX|CMD|FX|YF)$/.test(sec) || sec.startsWith("^");
      const foot = suggestedStrip(plain ? [["GP", t("Gráfico de preços", "Price chart"), run("CHART")], ["HP", t("Preços históricos", "Historical prices"), run("HP")], ["SEAR", t("Pesquisar no terminal", "Search the terminal"), () => v.run("SEAR")]]
        : [["FA", t("Demonstrações financeiras", "Financial analysis"), run("FIN")], ["GP", t("Gráfico de preços", "Price chart"), run("CHART")], ["ANR", t("Recomendações de analistas", "Analyst recommendations"), run("ANR")], ["DVD", t("Dividendos e proventos", "Dividends and splits"), run("DIV")], ["SKPI", t("KPIs setoriais (reguladores BR)", "BR regulator sector KPIs"), run("SKPI")]]);
      v.body.replaceChildren(el("div", { class: "des-wrap" }, el("div", { class: "des-scroll" }, body), foot));
      v.status({ source: srcText([s.source, q.source, d.metrics ? "Finnhub" : null].filter(Boolean).join(" + ")), ingested: q.ingested_at ?? s.ingested_at,
                 base: d.brapi_error,
                 ...sourceBadge(q.source ?? s.source, q.ingested_at, 30, q.stale) });
      if (page >= 2) body.replaceChildren(await statsPage(v, sec, page, cur));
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
