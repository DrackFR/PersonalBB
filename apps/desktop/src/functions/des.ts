// DESC (DES) — security description in the terminal's DES layout: the red bar (98 Report · 99 Contact IR · "Page 1/4 ·
// Security Description: Equity"), the Profile / Issue Info / Ratios / Revenue & EPS tabs, and on the profile the name,
// classification, a description built from the registry, and three columns of numbered boxes (price chart, multiples,
// dividends, corporate info, analysts, trading). Only facts from the sources are shown: a missing one reads "—".
import { api, qs } from "../api";
import type { PricesV1 } from "../contracts.gen";
import { register, secLabel } from "../command";
import { big, curSym, date, num, t } from "../format";
import type { MenuItem } from "../menus";
import type { View } from "../types";
import { actBtn, box, boxHead, fitCenter, fnLink, head, kvRow, menuAct, numberKeys, redBar, tabsRow } from "../screen";
import { el, loading, showError, sourceBadge } from "../ui";
import "./des.css";
import { fsConfigured, fsForwardMemo, fsNotice, fsSupported, fsValues } from "./factsetkit";
import "./factset.css";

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

/** "16) Consenso FactSet | FH »": FY1/FY2 consensus against the screen's price (display only, never exported). */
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
  } catch { /* FactSet unavailable: the box stays hidden */ }
}

const PAGES: [string, string, string][] = [["P1", "Perfil", "Profile"], ["P2", "Emissão", "Issue Info"], ["P3", "Indicadores", "Ratios"], ["P4", "Receita e LPA", "Revenue & EPS"]];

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
    tr12: yearAgo ? (adj(last) / adj(yearAgo) - 1) * 100 : null, volume: last.volume ?? null, series: yr,
  };
}

/** The profile's price chart: white line over a dark-blue area, prices on the right, months below. */
function areaChart(series: Bar[]): SVGSVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const W = 300, H = 118, padR = 24, padB = 12;
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("class", "des-chart");
  const v = series.map((x) => x.close!);
  if (v.length < 2) return svg;
  const hi = Math.max(...v), lo = Math.min(...v), span = hi - lo || 1;
  const x = (i: number) => (i / (v.length - 1)) * (W - padR);
  const y = (p: number) => 4 + ((hi - p) / span) * (H - padB - 8);
  const pts = v.map((p, i) => `${x(i).toFixed(1)},${y(p).toFixed(1)}`).join(" ");
  const grad = document.createElementNS(ns, "linearGradient");
  grad.id = `desg${Math.random().toString(36).slice(2, 7)}`;
  grad.setAttribute("x1", "0"); grad.setAttribute("x2", "0"); grad.setAttribute("y1", "0"); grad.setAttribute("y2", "1");
  for (const [o, c] of [["0", "#2a5597"], ["1", "#0b1d3d"]]) {
    const s = document.createElementNS(ns, "stop");
    s.setAttribute("offset", o); s.setAttribute("stop-color", c);
    grad.append(s);
  }
  const defs = document.createElementNS(ns, "defs");
  defs.append(grad);
  const area = document.createElementNS(ns, "polygon");
  area.setAttribute("points", `0,${H - padB} ${pts} ${x(v.length - 1).toFixed(1)},${H - padB}`);
  area.setAttribute("fill", `url(#${grad.id})`);
  const line = document.createElementNS(ns, "polyline");
  line.setAttribute("points", pts);
  line.setAttribute("class", "des-line");
  svg.append(defs, area, line);
  for (const p of [lo + span * 0.1, lo + span * 0.5, lo + span * 0.9]) {
    const tx = document.createElementNS(ns, "text");
    tx.setAttribute("x", String(W - padR + 3)); tx.setAttribute("y", String(y(p) + 3));
    tx.textContent = num(p, p < 10 ? 2 : 0);
    svg.append(tx);
  }
  let month = "";
  series.forEach((b, i) => {
    const m = b.date.slice(0, 7);
    if (m !== month && i > 5 && Number(m.slice(5)) % 3 === 1) {
      const tx = document.createElementNS(ns, "text");
      tx.setAttribute("x", String(x(i))); tx.setAttribute("y", String(H - 2)); tx.setAttribute("text-anchor", "middle");
      tx.textContent = new Date(`${m}-15`).toLocaleDateString(t("pt-BR", "en-US"), { month: "short" }).replace(".", "");
      svg.append(tx);
    }
    month = m;
  });
  return svg;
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

/** DES middle column for a perpetual (.PERP): the contract's live state from the venue — mark, oracle, premium,
 *  funding, open interest, 24 h volume, positions and leverage. Nothing derived beyond the premium and the funding
 *  annualised at its own interval (rate × periods per year). */
function perpCol(d: any, cur: string, monitor: () => void): HTMLElement {
  const p = d.perp ?? {}, s = d.security;
  const prem = p.mark != null && p.oracle ? (p.mark / p.oracle - 1) * 100 : null;
  const per = { "1h": 8760, "8h": 1095 }[p.funding_interval as string] ?? null;
  const sg = (x: number) => (x > 0 ? "+" : "");
  return el("div", { class: "des-col" },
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
      kvRow(t("Alavancagem máx.", "Max leverage"), (p.max_leverage ?? s.max_leverage) ? `${p.max_leverage ?? s.max_leverage}x` : null)),
    d.extra_error ? el("div", { class: "scr-kv" }, el("span", { class: "scr-grey" }, d.extra_error)) : null);
}

register({
  name: "DESC",
  title: ["Descrição do ativo", "Security description"],
  needsSecurity: true,
  aliases: ["DES"],
  tails: ["P1", "P2", "P3", "P4"],
  usage: "<TICKER> DESC [P1–P4]",
  help: [
    "Descrição do ativo no leiaute do terminal: Perfil (nome, classificação, descrição a partir do cadastro, gráfico de 1 ano, máxima/mínima de 52 semanas, variação no ano, valor de mercado, múltiplos, proventos, informações corporativas, consenso de analistas e retorno total de 12 meses), Emissão (códigos e cadastro), Indicadores (das demonstrações como arquivadas) e Receita e LPA (5 exercícios). Page Down/Page Up trocam de página; os números dos quadros (6, 8, 9, 12, 14…) abrem a função ao lado. Fontes: CVM (FCA), SEC, brapi/Tiingo, Finnhub (EUA).",
    "Security description in the terminal's layout: Profile (name, classification, a description from the registry, 1-year chart, 52-week high/low, year-to-date change, market cap, multiples, dividends, corporate info, analyst consensus and 12-month total return), Issue Info (codes and registry), Ratios (from the as-filed statements) and Revenue & EPS (5 fiscal years). Page Down/Page Up switch pages; the box numbers (6, 8, 9, 12, 14…) open the function beside them. Sources: CVM (FCA), SEC, brapi/Tiingo, Finnhub (US).",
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
      { label: t("Eventos corporativos (EVTS)", "Corporate events (EVTS)"), run: run("EVTS") },
    ];
    // The kind from the terminal label ("CDI Index", "BRENT Comdty", "USDBRL Curncy", "BTC-USD Crypto"): macro ids
    // such as CDI carry no suffix of their own.
    const lbl = secLabel(sec);
    const kind = lbl.endsWith(" Crypto") ? t("Cripto", "Crypto") : lbl.endsWith(" Index") ? t("Índice", "Index")
      : lbl.endsWith(" Comdty") ? t("Commodity", "Commodity") : lbl.endsWith(" Curncy") ? t("Moeda", "Currency") : t("Ação", "Equity");
    v.tool.replaceChildren(head(
      redBar({ sec, acts: [actBtn(98, t("Relatório", "Report"), run("TEAR")), menuAct(99, t("Contato RI", "Contact IR"), ir, false)],
               right: [el("span", { class: "des-pg" }, `${t("Página", "Page")} ${page + 1}/${PAGES.length}`), `${t("Descrição do ativo", "Security Description")}: ${kind}`] })));
    const tabs = () => el("div", { class: "fa-head des-tabs" }, tabsRow(PAGES.map(([, pt, en], i) => ({ label: t(pt, en), on: i === page, run: () => goPage(i) }))));
    const openSite = () => { if (site) window.open(site.startsWith("http") ? site : `https://${site}`, "_blank"); };
    const keys: Record<number, () => void> = page === 2
      ? { 1: run("FIN RAT RENT"), 2: run("FIN RAT CRED"), 3: run("FIN RAT VALU"), 98: run("TEAR") }
      : { 6: run("FIN"), 8: run("CHART"), 9: run("FIN RAT VALU"), 12: run("DIV"), 14: openSite, 15: run("EST"), 16: run("FH"), 98: run("TEAR") };
    // 99 opens a menu: after numberKeys has closed the menus of the number just typed.
    numberKeys(v, (n) => (keys[n] ? (keys[n](), true)
      : n === 99 ? (setTimeout(() => (v.tool.querySelector('[data-n="99"]') as HTMLElement | null)?.click()), true) : false));
    v.body.addEventListener("keydown", (e) => {
      if (e.key === "PageDown" && page < PAGES.length - 1) { e.preventDefault(); goPage(page + 1); }
      if (e.key === "PageUp" && page > 0) { e.preventDefault(); goPage(page - 1); }
    }, { signal: v.signal });  // the body outlives this render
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
      const mcap = q.market_cap ?? d.market_cap ?? d.coin?.mcap ?? null;
      const name = (c.name ?? s.name ?? s.ticker ?? sec).toUpperCase();
      const page0 = () => {
        // Dividends: trailing-12-month cash per share over the last price.
        const cut = new Date(Date.parse(ps?.date ?? new Date().toISOString().slice(0, 10)) - 365 * 864e5).toISOString().slice(0, 10);
        const divs = (dv?.items ?? []).filter((x: any) => x.rate != null && (x.ex_date ?? "") >= cut && !/BONIF|DESDOB|GRUP|SPLIT/i.test(x.label ?? ""));
        const ttm = divs.reduce((a: number, x: any) => a + x.rate, 0);
        const lastDiv = (dv?.items ?? []).filter((x: any) => x.rate != null && !/BONIF|DESDOB|GRUP|SPLIT/i.test(x.label ?? ""))
          .reduce((a: any, x: any) => (!a || (x.ex_date ?? "") > (a.ex_date ?? "") ? x : a), null);
        const total = d.consensus ? ["strongBuy", "buy", "hold", "sell", "strongSell"].reduce((a, k) => a + (d.consensus[k] ?? 0), 0) : 0;
        const id = s.market === "US" ? ["CIK", s.cik] : s.isin ? ["ISIN", s.isin] : ["CNPJ", s.cnpj ?? c.cnpj];
        const where = [c.city && (c.uf ? `${c.city}/${c.uf}` : c.city), c.country ?? (!s.market && (s.cd_cvm || c.cd_cvm) ? "Brasil" : null)].filter(Boolean).join(", ");
        return el("div", { class: "des-page" },
          el("div", { class: "des-l" }, el("span", { class: "scr-cyan" }, name),
            id[1] ? el("span", { class: "des-r" }, el("span", { class: "scr-amber" }, id[0]), ` ${id[1]}`) : null),
          el("div", { class: "des-l" }, s.market === "PERP" ? fnLink(6, t("Todos os perpétuos", "All perpetuals"), "PERP", run("PERP"))
            : fnLink(6, t("Demonstrações financeiras", "Financial statements"), "FIN", run("FIN")),
            c.sector || c.industry ? el("span", { class: "des-r" }, el("span", { class: "scr-amber" }, t("Classificação", "Classification")), ` ${c.industry ?? c.sector}`) : null),
          describe(d) ? el("p", { class: "des-desc", title: t("Montado a partir do cadastro da fonte (CVM FCA / SEC)", "Built from the source's registry (CVM FCA / SEC)") },
            describe(d), el("span", { class: "scr-grey des-more", role: "button", onclick: () => goPage(1) }, t(" … Mais", " … More"))) : null,
          el("div", { class: "des-grid" },
            el("div", { class: "des-col" },
              box(boxHead(8, t("Gráfico de preços", "Price Chart"), { label: "CHART", run: run("CHART") }),
                ps ? el("div", { class: "des-cw", role: "button", onclick: run("CHART"), title: t("Abrir o gráfico", "Open the chart") }, areaChart(ps.series)) : null,
                kvRow(t("Px/Var 1D", "Px/Chg 1D"), ps ? `${num(ps.last, ps.last < 1 ? 4 : 2)}/${ps.pct != null ? `${ps.pct >= 0 ? "+" : ""}${num(ps.pct, 2)}%` : "—"}` : q.price != null ? num(q.price, 2) : null, `(${cur})`),
                kvRow(t("Máx 52 sem", "52 Wk H"), ps?.hi ? num(ps.hi.close, 2) : !s.market && q.high52 != null ? num(q.high52, 2) : null, ps?.hi ? el("span", { class: "scr-up" }, `(${date(ps.hi.date)})`) : null),
                kvRow(t("Mín 52 sem", "52 Wk L"), ps?.lo ? num(ps.lo.close, 2) : !s.market && q.low52 != null ? num(q.low52, 2) : null, ps?.lo ? el("span", { class: "scr-down" }, `(${date(ps.lo.date)})`) : null),
                kvRow(t("Var. no ano/%", "YTD Change/%"), ps?.ytd != null ? `${num(ps.ytd, 2)}/${num(ps.ytdPct, 2)}%` : null),
                kvRow(t("Valor de mercado", "Mkt Cap"), mcap ? `${sym} ${big(mcap)}` : null, `(${cur})`),
                kvRow(t("Volume", "Volume"), (ps?.volume ?? q.volume) != null ? big(ps?.volume ?? q.volume) : null))),
            s.market === "PERP" ? perpCol(d, cur, run("PERP")) : el("div", { class: "des-col" },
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
              // FactSet consensus (filled after the page draws, when a FactSet key is saved; display only).
              el("div", { class: "des-fs", hidden: true })),
            s.market === "PERP" ? el("div", { class: "des-col" },
              box(boxHead(21, t("Negociação", "Trading")),
                kvRow(t("Plataforma", "Venue"), s.mic), kvRow(t("Moeda", "Currency"), cur), kvRow(t("Colateral", "Collateral"), s.collateral),
                kvRow(t("Negocia desde", "Trading since"), s.live_since ? date(s.live_since) : null),
                kvRow(t("Horário", "Hours"), "24/7"),
                kvRow(t("Última vela", "Last candle"), ps ? date(ps.date) : null))) :
            el("div", { class: "des-col" },
              box(boxHead(13, t("Informações corporativas", "Corporate Info")),
                site ? el("div", { class: "scr-fl", role: "button", onclick: () => window.open(site!.startsWith("http") ? site! : `https://${site}`, "_blank") },
                  el("span", { class: "nmark" }, "14)"), el("span", { class: "scr-cyan" }, ` ${site.replace(/^https?:\/\//, "").replace(/\/$/, "")}`)) : null,
                where ? el("div", { class: "scr-kv" }, el("span", { class: "scr-k" }, where)) : null,
                s.market === "US" ? kvRow(t("Bolsa", "Exchange"), c.situation) : kvRow(t("Situação", "Status"), c.situation),
                s.market === "US" ? kvRow("IPO", c.ipo ? date(c.ipo) : null) : kvRow(t("Controle", "Control"), c.control)),
              box(boxHead(15, t("Consenso de analistas", "Analyst Consensus"), { label: "EST", run: run("EST") }),
                total ? kvRow(t("Compra / Neutro / Venda", "Buy / Hold / Sell"), `${d.consensus.strongBuy + d.consensus.buy} / ${d.consensus.hold} / ${d.consensus.sell + d.consensus.strongSell}`) : el("div", { class: "scr-kv" }, el("span", { class: "scr-grey" }, t("Sem consenso na fonte", "No consensus from the source"))),
                total ? kvRow(t("Analistas", "Analysts"), String(total), `(${d.consensus.period})`) : null),
              kvRow(t("Retorno total 12M", "12M Tot Ret"), ps?.tr12 != null ? `${num(ps.tr12, 2)}%` : null),
              kvRow("Beta", m?.beta != null ? num(m.beta, 2) : null),
              box(boxHead(21, t("Negociação", "Trading")),
                kvRow(t("Bolsa", "Exchange"), s.mic),
                kvRow(t("Moeda", "Currency"), cur),
                kvRow(t("Último pregão", "Last session"), ps ? date(ps.date) : q.time ? date(String(q.time)) : null)))));
      };
      const page1 = () => el("div", { class: "des-page" },
        el("div", { class: "des-grid" },
          el("div", { class: "des-col" }, box(boxHead(null, t("Identificação", "Identifiers")),
            kvRow("Ticker", s.ticker), kvRow(t("Bolsa (MIC)", "Exchange (MIC)"), s.mic), kvRow(t("Moeda", "Currency"), cur), kvRow(t("Classe", "Class"), s.class),
            kvRow("ISIN", s.isin), s.market === "US" ? kvRow("EIN", c.cnpj) : kvRow("CNPJ", s.cnpj ?? c.cnpj), kvRow(t("Código CVM", "CVM code"), s.cd_cvm), kvRow("CIK", s.cik))),
          el("div", { class: "des-col" }, box(boxHead(null, t("Cadastro", "Registry")),
            kvRow(t("Razão social", "Legal name"), c.name), kvRow(t("Nome de pregão", "Trading name"), c.trade_name), kvRow(t("Categoria", "Category"), c.category),
            s.market === "US" ? kvRow(t("Bolsa", "Exchange"), c.situation) : kvRow(t("Situação", "Status"), c.situation),
            kvRow(t("Registro", "Registered"), c.registered ? date(c.registered) : null),
            s.market === "US" ? null : kvRow(t("Controle", "Control"), c.control), kvRow(t("Setor", "Sector"), c.sector), kvRow(t("Indústria", "Industry"), c.industry))),
          el("div", { class: "des-col" }, box(boxHead(null, t("Fontes", "Sources")),
            kvRow(t("Cadastro", "Registry"), s.source ?? c.source), kvRow(t("Cotação", "Quote"), q.source), kvRow(t("Ingerido", "Ingested"), q.ingested_at ? date(q.ingested_at) : null)))),
        el("p", { class: "des-desc" }, describe(d)));
      const body = el("div", { class: "des-center" }, page === 0 ? page0() : page === 1 ? page1() : el("div", { class: "des-page" }, el("div", { class: "skeleton" }, el("div"), el("div"))));
      v.body.replaceChildren(el("div", { class: "des-wrap" }, fitCenter(v, el("div", { class: "des-sheet" }, tabs(), body))));
      v.status({ source: [s.source, q.source, d.metrics ? "Finnhub" : null].filter(Boolean).join(" + "), ingested: q.ingested_at ?? s.ingested_at,
                 ...sourceBadge(q.source ?? s.source, q.ingested_at, 30, q.stale) });
      if (page >= 2) body.replaceChildren(await statsPage(v, sec, page, cur));
      const fsBox = body.querySelector<HTMLElement>(".des-fs");
      if (page === 0 && fsBox && fsSupported(sec)) void fillFactSet(v, fsBox, sec, ps?.last ?? q.price ?? null, cur, run("FH"));
      // Brazil has no market-data multiples: fill the box from the as-filed statements (FIN RAT, latest fiscal year).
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
    const group = (n: number, title: string, re: RegExp, fn: string) => box(boxHead(n, title, { label: "FIN", run: () => v.run(`${sec} FIN RAT ${fn}`) }),
      ...d.rows.filter((r: any) => re.test(r.code)).map((r: any) => kvRow(t(r.label, r.label_en ?? r.label), fmt(r, r.values[newest]))));
    return el("div", { class: "des-page" },
      el("div", { class: "des-sub" }, `${t("Demonstrações como arquivadas", "As-filed statements")} · ${cols.map((c) => c.split("|")[0]).join(" · ")}`),
      el("div", { class: "des-grid" },
        el("div", { class: "des-col" }, group(1, t("Rentabilidade", "Profitability"), /^[mr]/, "RENT")),
        el("div", { class: "des-col" }, group(2, t("Crédito e liquidez", "Credit & liquidity"), /^[dl]/, "CRED")),
        el("div", { class: "des-col" }, group(3, t("Valuation", "Valuation"), /^v/, "VALU"))));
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
    el("div", { class: "des-grid des-g2" },
      bars(t("Receita líquida", "Revenue"), row("k05")),
      bars(t("LPA", "EPS"), row("k15")),
      bars(t("Lucro líquido", "Net income"), row("k13")),
      bars(t("Fluxo de caixa livre", "Free cash flow"), row("k19"))));
}
