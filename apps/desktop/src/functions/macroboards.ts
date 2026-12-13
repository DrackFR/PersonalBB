// PMI (worker: pmiboard.py), OECD (oecdboard.py), BYFC (byfc.py) and ISLM (islm.py): purchasing-manager indices, the
// OECD country board, bond-yield forecasts with the US term premium, and Islamic finance. docs/pmiboard.md,
// docs/oecdboard.md, docs/byfc.md, docs/islm.md.
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, t } from "../format";
import type { View } from "../types";
import { el, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { card, lineChart, note } from "./altdata";
import { seg } from "./macrokit";
import { sourceList, statusOf } from "./macrosurv";
import { bp, calc, n, pc, signCls, source } from "./ratesxkit";

const root = (v: View) => { const r = el("div", { class: "alt-root" }); v.body.replaceChildren(r); return r; };
const get = async (v: View, path: string, what: string) => { loading(v, what); return api(path, { signal: v.signal, timeoutMs: 180_000 }); };
const signed = (x: number | null | undefined, d = 1) => (x == null ? "—" : el("span", { class: signCls(x) }, `${x > 0 ? "+" : ""}${n(x, d)}`));
const both = (s: string) => { const [pt, en] = s.split(" / "); return t(pt, en ?? pt); };
const countryName = (code: string) => {
  try { return new Intl.DisplayNames([t("pt-BR", "en")], { type: "region" }).of(code) ?? code; } catch { return code; }
};

// ------------------------------------------------------------------ PMI

const KINDS: [string, string, string][] = [["manufacturing", "Indústria", "Manufacturing"], ["services", "Serviços", "Services"], ["composite", "Composto", "Composite"]];

async function pmiHistory(v: View, id: string) {
  let d: any;
  try { d = await get(v, `/api/pmi/history?${qs({ id })}`, "FXStreet"); } catch (e) { return showError(v, e); }
  v.subtitle(`${d.title ?? id} · ${d.country ? countryName(d.country) : ""}`);
  const rows = d.rows as any[];
  const chart = lineChart(v, 240, [{ name: d.title ?? "PMI", color: "var(--series-2)", dates: rows.map((r) => String(r.date).slice(0, 10)), values: rows.map((r) => r.actual) }], (x) => n(x, 1));
  const cols: Col<any>[] = [{ key: "date", label: t("Divulgação", "Release"), fmt: (x) => date(x) }, { key: "actual", label: t("Efetivo", "Actual"), num: true, fmt: (x) => n(x, 1) },
    { key: "consensus", label: t("Consenso", "Consensus"), num: true, fmt: (x) => n(x, 1) }, { key: "previous", label: t("Anterior", "Previous"), num: true, fmt: (x) => n(x, 1) }];
  const table_ = [...rows].reverse();
  const box = root(v);
  box.replaceChildren(card(d.title ?? "PMI", chart.wrap, d.description ? note(d.description) : null,
    d.agency_url ? note(d.agency ?? "") : null, source(d)), card(t("Divulgações", "Releases"), table(table_, cols)));
  requestAnimationFrame(() => chart.draw());
  v.setExport(() => tableExport("pmi_history", table_, cols));
  v.status({ source: d.source, ...sourceBadge("PMI", d.ingested_at, 720, !!d.stale) });
}

register({
  name: "PMI",
  title: ["PMIs no mundo", "Global PMIs"],
  usage: "PMI [IND|SERV|COMP]",
  tails: ["IND", "SERV", "COMP"],
  examples: ["PMI", "PMI IND", "PMI SERV"],
  help: [
    "Índices de gerentes de compras (PMI e similares) por país: último valor, anterior, consenso, surpresa, se está acima de 50 (expansão), tendência e próxima divulgação, com a difusão por setor. Clique numa linha para o histórico. Fonte: calendário econômico da FXStreet; alguns valores da S&P Global não são publicados ali.",
    "Purchasing-manager indices (PMI and similar) by country: latest, previous, consensus, surprise, whether above 50 (expansion), trend and next release, with breadth by sector. Click a row for the history. Source: FXStreet economic calendar; some S&P Global values are not published there.",
  ],
  async render(v) {
    const id = v.ctx.tails.find((x) => /^[0-9a-f]{8}-/i.test(x));
    const word = v.ctx.tails.map((x) => x.toUpperCase()).find((x) => ["IND", "SERV", "COMP"].includes(x));
    const kind = word === "IND" ? "manufacturing" : word === "SERV" ? "services" : word === "COMP" ? "composite" : null;
    const tail: Record<string, string> = { manufacturing: "IND", services: "SERV", composite: "COMP" };
    v.tool.replaceChildren(seg([{ label: t("Todos", "All"), on: !kind && !id, run: () => v.retail([]) },
      ...KINDS.map(([k, pt, en]) => ({ label: t(pt, en), on: k === kind, run: () => v.retail([tail[k]]) }))]));
    if (id) return pmiHistory(v, id.toLowerCase());
    let d: any;
    try { d = await get(v, "/api/pmi", "FXStreet"); } catch (e) { return showError(v, e); }
    const rows = (d.rows as any[]).filter((r) => !kind || r.kind === kind).map((r) => ({ ...r, name: countryName(r.country) }));
    const spark = (pts: [string, number][]) => {
      const vals = pts.map((p) => p[1]);
      return el("span", { class: "rx-calc", title: pts.map(([d_, x]) => `${date(d_)}: ${num(x, 1)}`).join("\n") },
        vals.length > 1 ? `${num(vals[0], 1)} → ${num(vals[vals.length - 1], 1)}` : "—");
    };
    const cols: Col<any>[] = [{ key: "name", label: t("País", "Country") }, { key: "title", label: t("Indicador", "Indicator") },
      { key: "date", label: t("Divulgação", "Release"), fmt: (x, r) => `${date(x)}${r.preliminary ? ` (${t("prévia", "flash")})` : ""}` },
      { key: "actual", label: t("Efetivo", "Actual"), num: true, fmt: (x, r) => el("span", { class: r.expanding == null ? "" : r.expanding ? "rx-up" : "rx-down" }, n(x, 1)) },
      { key: "previous", label: t("Anterior", "Previous"), num: true, fmt: (x) => n(x, 1) },
      { key: "change", label: "Δ", num: true, fmt: (x) => signed(x) },
      { key: "consensus", label: t("Consenso", "Consensus"), num: true, fmt: (x) => n(x, 1) },
      { key: "surprise", label: t("Surpresa", "Surprise"), num: true, fmt: (x) => signed(x) },
      { key: "trend", label: t("Tendência", "Trend"), fmt: (x) => spark(x ?? []), raw: (r) => r.trend?.map((p: any) => p[1]).join(" ") },
      { key: "next_date", label: t("Próxima", "Next"), fmt: (x) => (x ? date(x) : "—") }];
    const bcols: Col<any>[] = [{ key: "kind", label: t("Setor", "Sector"), fmt: (x) => { const k = KINDS.find((a) => a[0] === x); return k ? t(k[1], k[2]) : x; } },
      { key: "economies", label: t("Países", "Economies"), num: true }, { key: "expanding", label: t("Acima de 50", "Above 50"), num: true },
      { key: "rising", label: t("Em alta", "Rising"), num: true }, { key: "mean", label: t("Média", "Mean"), num: true, fmt: (x) => calc(n(x, 1)) }];
    const box = root(v);
    box.replaceChildren(card(t("Difusão", "Breadth"), table(d.breadth, bcols, { kit: false })),
      card(t("Último PMI por país", "Latest PMI by country"), table(rows, cols, { onRow: (r) => v.retail([r.id]) }),
        ...(d.notes as string[]).map((x) => note(both(x))), source(d)));
    v.setExport(() => tableExport("pmi", rows, cols));
    v.status({ source: d.source, ...sourceBadge("PMI", d.ingested_at, 720, !!d.stale) });
  },
});

// ------------------------------------------------------------------ OECD

async function oecdSeries(v: View, area: string, id: string) {
  let d: any;
  try { d = await get(v, `/api/oecd/series?${qs({ area, id })}`, "OECD"); } catch (e) { return showError(v, e); }
  v.subtitle(`${t(d.pt, d.en)} · ${t(d.label_pt, d.label_en)}`);
  const pts = d.points as [string, number][];
  const quarter = (p: string) => (/Q/.test(p) ? `${p.slice(0, 4)}-${String(Number(p.slice(-1)) * 3).padStart(2, "0")}` : p);
  const chart = lineChart(v, 260, [{ name: t(d.label_pt, d.label_en), color: "var(--series-2)", dates: pts.map((p) => quarter(p[0])), values: pts.map((p) => p[1]) }], (x) => n(x, 2));
  const rows = [...pts].reverse().map(([period, value]) => ({ period, value }));
  const cols: Col<any>[] = [{ key: "period", label: t("Período", "Period") }, { key: "value", label: t("Valor", "Value"), num: true, fmt: (x) => n(x, 2) }];
  const box = root(v);
  box.replaceChildren(card(`${t(d.pt, d.en)} · ${t(d.label_pt, d.label_en)}`, chart.wrap, source(d)), card(t("Observações", "Observations"), table(rows, cols)));
  requestAnimationFrame(() => chart.draw());
  v.setExport(() => tableExport(`oecd_${area}_${id}`, rows, cols));
  v.status({ source: d.source, ...sourceBadge("OECD", d.ingested_at, 1440, !!d.stale) });
}

register({
  name: "OECD",
  title: ["Indicadores da OCDE", "OECD indicators"],
  usage: "OECD [<BRA|USA|…> <cli|bci|cci|gdp|cpi|une|r3m|y10|shares>]",
  tails: [],
  examples: ["OECD", "OECD BRA CPI"],
  help: [
    "Painel da OCDE por país: indicador antecedente (CLI), confiança de empresas e consumidores, PIB, inflação, desemprego, juros de 3 meses e 10 anos e ações, cada um com o período. Clique numa célula para o histórico (ou OECD BRA CPI). Fonte: OECD Data Explorer (SDMX).",
    "OECD board by country: leading indicator (CLI), business and consumer confidence, GDP, inflation, unemployment, 3-month and 10-year rates and share prices, each with its period. Click a cell for its history (or OECD BRA CPI). Source: OECD Data Explorer (SDMX).",
  ],
  async render(v) {
    const words = v.ctx.tails.map((x) => x.toUpperCase());
    v.tool.replaceChildren(el("button", { type: "button", class: "btn sm ghost", onclick: () => v.retail([]) }, t("Painel", "Board")),
      el("button", { type: "button", class: "btn sm ghost", onclick: () => v.run("PMI") }, "PMI"));
    const area = words.find((x) => /^([A-Z]{3}|G20|EA2[01]|OECD)$/.test(x) && !["CLI", "BCI", "CCI", "GDP", "CPI", "UNE", "R3M", "Y10"].includes(x));
    if (area) return oecdSeries(v, area, (words.find((x) => x !== area) ?? "CLI").toLowerCase());
    let d: any;
    try { d = await get(v, "/api/oecd", "OECD"); } catch (e) { return showError(v, e); }
    const inds = d.indicators as { id: string; pt: string; en: string; unit: string }[];
    const rows = (d.rows as any[]).map((r) => ({ ...r, name: t(r.pt, r.en), ...Object.fromEntries(inds.map((i) => [i.id, r.cells[i.id]?.v ?? null])) }));
    const cols: Col<any>[] = [{ key: "name", label: t("País", "Country") }, ...inds.map((i): Col<any> => ({
      key: i.id, label: t(i.pt, i.en), num: true,
      fmt: (x, r) => {
        if (x == null) return "—";
        const c = r.cells[i.id];
        return el("a", { href: "#", class: i.unit === "pct_calc" ? "rx-calc" : "", title: `${c.period}${c.chg == null ? "" : ` · Δ ${c.chg > 0 ? "+" : ""}${c.chg}`}`,
          onclick: (e: Event) => { e.preventDefault(); v.retail([r.area, i.id.toUpperCase()]); } }, n(x, i.unit === "index" ? 1 : 2));
      } }))];
    const box = root(v);
    box.replaceChildren(card(t("Painel OCDE (último dado de cada série)", "OECD board (latest of each series)"), table(rows, cols),
      ...(d.notes as string[]).map((x) => note(both(x))), sourceList(d.sources)));
    v.setExport(() => tableExport("oecd_board", rows, cols));
    statusOf(v, "OECD", d.sources, d.fixture, 1440);
  },
});

// ------------------------------------------------------------------ BYFC

register({
  name: "BYFC",
  title: ["Previsões de juros e prêmio de prazo", "Bond yield forecasts and term premium"],
  usage: "BYFC",
  examples: ["BYFC"],
  help: [
    "Previsões de juros como cada instituição publica (SPF da Filadélfia para Treasuries de 10 anos e de 3 meses, projeções do FOMC, premissas do BCE, Focus para a Selic) e o prêmio de prazo dos Treasuries por dois modelos: Adrian, Crump e Moench (NY Fed) e Kim e Wright (Fed), com a diferença calculada entre eles.",
    "Yield forecasts as each institution publishes them (Philadelphia Fed SPF for the 10-year and 3-month Treasury, FOMC projections, ECB assumptions, Focus for the Selic) and the US term premium by two models: Adrian, Crump and Moench (NY Fed) and Kim and Wright (Fed), with their difference computed here.",
  ],
  async render(v) {
    v.tool.replaceChildren(el("button", { type: "button", class: "btn sm ghost", onclick: () => v.run("TERMP") }, "TERMP"));
    let d: any;
    try { d = await get(v, "/api/byfc", "Philadelphia Fed · FOMC · BCE · Focus · NY Fed · FRED"); } catch (e) { return showError(v, e); }
    const simple = (rows: any[], cols: Col<any>[]) => table(rows, cols, { kit: false, sortable: false });
    const rate = (key: string, label: string): Col<any> => ({ key, label, num: true, fmt: (x) => pc(x, 2) });
    const cards: (HTMLElement | null)[] = [];
    if (d.spf) {
      cards.push(card(t(`SPF ${d.spf.round} (mediana, divulgada ${date(d.spf.released)})`, `SPF ${d.spf.round} (median, released ${date(d.spf.released)})`),
        simple(d.spf.quarters, [{ key: "period", label: t("Trimestre", "Quarter"), fmt: (x, r) => (r.actual ? `${x} (${t("observado", "actual")})` : x) }, rate("y10", t("10 anos", "10Y")), rate("m3", t("3 meses", "3M"))]),
        simple(d.spf.years, [{ key: "period", label: t("Ano", "Year") }, rate("y10", t("10 anos", "10Y")), rate("m3", t("3 meses", "3M"))])));
    }
    if (d.sep?.length) cards.push(card(t("FOMC: fed funds (mediana)", "FOMC: fed funds (median)"), simple(d.sep, [{ key: "period", label: t("Ano", "Year"), fmt: (x) => (x === "LT" ? t("longo prazo", "longer run") : x) }, rate("median", "Fed funds")])));
    if (d.ecb) cards.push(card(t(`BCE: premissas (${d.ecb.exercise})`, `ECB: assumptions (${d.ecb.exercise})`), simple(d.ecb.years, [{ key: "period", label: t("Ano", "Year") }, rate("short", t("Curto", "Short")), rate("y10", t("10 anos", "10Y"))])));
    if (d.focus) cards.push(card(t(`Focus: Selic (${date(d.focus.date)})`, `Focus: Selic (${date(d.focus.date)})`), simple(d.focus.years, [{ key: "period", label: t("Ano", "Year") }, rate("median", t("Mediana", "Median")), rate("w4", t("Há 4 semanas", "4 weeks ago"))])));
    const models: [string, string, any][] = [["acm", "Adrian-Crump-Moench (NY Fed)", d.acm], ["kw", "Kim-Wright (Fed)", d.kw]];
    const tp = models.filter((m) => m[2]).flatMap(([, name, m]) => (m.latest as any[]).map((x) => ({ model: name, ...x })));
    const tpCols: Col<any>[] = [{ key: "model", label: t("Modelo", "Model") }, { key: "n", label: t("Prazo (anos)", "Maturity (years)"), num: true },
      { key: "date", label: t("Data", "Date"), fmt: (x) => date(x) }, rate("tp", t("Prêmio de prazo", "Term premium")), rate("y", "Yield"),
      { key: "rny", label: t("Juro esperado", "Expected rate"), num: true, fmt: (x, r) => (r.model.startsWith("Kim") ? calc(pc(x, 2)) : pc(x, 2)) }];
    const lines = models.filter((m) => m[2]?.history10?.length).map(([k, name, m]) => ({ name: `${name} 10`, color: k === "acm" ? "var(--series-2)" : "var(--series-6)",
      dates: m.history10.map((p: any) => p[0]), values: m.history10.map((p: any) => p[1]) }));
    const chart = lines.length ? lineChart(v, 220, lines, (x) => pc(x, 2)) : null;
    const chg = models.filter((m) => m[2]?.chg_1y_bp != null).map(([, name, m]) => `${name}: ${bp(m.chg_1y_bp, 0)} bp`).join(" · ");
    cards.push(card(t("Prêmio de prazo dos Treasuries", "US Treasury term premium"), simple(tp, tpCols),
      d.tp_diff_bp == null ? null : note(t(`10 anos, ACM menos Kim-Wright (calculado): ${bp(d.tp_diff_bp, 0)} bp.`, `10-year, ACM less Kim-Wright (computed): ${bp(d.tp_diff_bp, 0)} bp.`)),
      chg ? note(t(`Variação em 12 meses (10 anos): ${chg}`, `12-month change (10-year): ${chg}`)) : null, chart?.wrap ?? null));
    const box = root(v);
    box.replaceChildren(...(cards.filter(Boolean) as HTMLElement[]), ...(d.notes as string[]).map((x) => note(both(x))), sourceList(d.sources));
    if (chart) requestAnimationFrame(() => chart.draw());
    v.setExport(() => tableExport("term_premium", tp, tpCols));
    statusOf(v, "BYFC", d.sources, d.fixture, 1440);
  },
});

// ------------------------------------------------------------------ ISLM

register({
  name: "ISLM",
  title: ["Finanças islâmicas", "Islamic finance"],
  usage: "ISLM",
  examples: ["ISLM"],
  help: [
    "Finanças islâmicas: ETFs de sukuk e de ações compatíveis com a sharia, índices sharia e do Golfo, taxas interbancárias islâmicas da Malásia e a OPR (Bank Negara Malaysia), e links dos relatórios anuais de emissão de sukuk (IIFM, IFSB). Emissão e estoque de sukuk não têm fonte aberta em série.",
    "Islamic finance: sukuk and sharia-compliant equity ETFs, sharia and Gulf indices, Malaysia's Islamic interbank rates and OPR (Bank Negara Malaysia), and links to the yearly sukuk issuance reports (IIFM, IFSB). Sukuk issuance and outstanding have no open data series.",
  ],
  async render(v) {
    let d: any;
    try { d = await get(v, "/api/islm", "TradingView · Bank Negara Malaysia"); } catch (e) { return showError(v, e); }
    const qcols: Col<any>[] = [{ key: "name", label: t("Instrumento", "Instrument"), fmt: (_x, r) => t(r.pt, r.en), raw: (r) => t(r.pt, r.en) },
      { key: "symbol", label: t("Símbolo", "Symbol") }, { key: "last", label: t("Último", "Last"), num: true, fmt: (x, r) => `${n(x, 2)} ${r.ccy ?? ""}` },
      ...(["d1_pct", "m1_pct", "ytd_pct", "y1_pct"] as const).map((k, i): Col<any> => ({ key: k, label: ["1D", "1M", "YTD", t("1A", "1Y")][i], num: true, fmt: (x) => (x == null ? "—" : el("span", { class: signCls(x) }, `${x > 0 ? "+" : ""}${n(x, 2)}%`)) }))];
    const box = root(v);
    const cards: HTMLElement[] = (d.groups as any[]).map((g) => card(t(g.pt, g.en), table((d.rows as any[]).filter((r) => r.group === g.id), qcols, { kit: false })));
    const m = d.malaysia;
    if (m?.rates?.length) {
      const tenors = m.tenors as string[];
      const rcols: Col<any>[] = [{ key: "date", label: t("Data", "Date"), fmt: (x) => date(x) },
        ...tenors.map((k): Col<any> => ({ key: k, label: k.replace("_", " "), num: true, fmt: (x) => pc(x, 2) }))];
      const chart = lineChart(v, 200, [{ name: t("Overnight islâmico", "Islamic overnight"), color: "var(--series-2)", dates: m.rates.map((r: any) => r.date), values: m.rates.map((r: any) => r.overnight) }], (x) => pc(x, 2));
      const opr = m.opr?.length ? m.opr[m.opr.length - 1] : null;
      cards.push(card(t("Malásia: interbancário islâmico (BNM)", "Malaysia: Islamic interbank market (BNM)"),
        opr ? note(t(`OPR ${pc(opr.level, 2)} (${date(opr.date)}) · overnight islâmico menos OPR (calculado): ${bp(m.spread_bp, 0)} bp.`,
          `OPR ${pc(opr.level, 2)} (${date(opr.date)}) · Islamic overnight less OPR (computed): ${bp(m.spread_bp, 0)} bp.`)) : null,
        chart.wrap, table([...m.rates].reverse().slice(0, 60), rcols)));
      requestAnimationFrame(() => chart.draw());
    }
    cards.push(card(t("Relatórios", "Reports"), el("ul", {}, (d.reports as any[]).map((r) => el("li", {}, el("a", { href: r.url, target: "_blank", rel: "noopener noreferrer" }, t(r.pt, r.en)))))));
    box.replaceChildren(...cards, ...(d.notes as string[]).map((x) => note(both(x))), sourceList(d.sources));
    v.setExport(() => tableExport("islamic_finance", d.rows, qcols));
    statusOf(v, "ISLM", d.sources, d.fixture, 30);
  },
});
