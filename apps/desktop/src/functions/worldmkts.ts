// WB / WBIX / WEIF / EMKT / MRV / EMEQ (worker: worldmkts.py, docs/worldmkts.md): world sovereign yields and curves,
// bond indices and ETFs, stock index futures, the emerging and developed market monitor with the EM regions, relative
// value across countries and the largest companies of an emerging market.
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, t } from "../format";
import type { View } from "../types";
import { el, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { card, note } from "./altdata";
import { seg } from "./macrokit";
import { bp, calc, errorsNote, n, pc, signCls, source, tr } from "./ratesxkit";

const root = (v: View) => { const r = el("div", { class: "alt-root" }); v.body.replaceChildren(r); return r; };
const load = async (v: View, path: string, what: string) => { loading(v, what); return api(path, { signal: v.signal, timeoutMs: 180_000 }); };
const status = (v: View, code: string, d: any, ttl = 30) => v.status({ source: d.source, ...sourceBadge(code, d.ingested_at ?? d.fetched_at, ttl, !!d.stale) });
const words = (v: View) => v.ctx.tails.map((x) => x.toUpperCase());

/** A signed number coloured by its direction; `up` = false when a rise is bad (yields, spreads). */
const move = (x: number | null | undefined, d: number, suffix = "", up = true) =>
  x == null ? "—" : el("span", { class: signCls(up ? x : -x) }, `${x > 0 ? "+" : ""}${n(x, d)}${suffix}`);
const pctCol = (key: string, label: string): Col<any> => ({ key, label, num: true, fmt: (x) => move(x, 2, "%") });
const bpCol = (key: string, label: string): Col<any> => ({ key, label, num: true, fmt: (x) => move(x, 0, "", false) });
const nameCol: Col<any> = { key: "name", label: t("País", "Country"), fmt: (x) => tr(x), raw: (r) => tr(r.name) };

const SETS = [["ALL", "Todos", "All"], ["EM", "Emergentes", "Emerging"], ["DM", "Desenvolvidos", "Developed"]] as const;
/** The set named in the tails: "E"/"EM", "DM"/"D", "ALL". */
function setOf(v: View, dflt: "ALL" | "EM" | "DM") {
  const w = words(v);
  if (w.includes("E") || w.includes("EM")) return "EM";
  if (w.includes("D") || w.includes("DM")) return "DM";
  return w.includes("ALL") ? "ALL" : dflt;
}
const setSeg = (cur: string, go: (s: string) => void) => seg(SETS.map(([k, pt, en]) => ({ label: t(pt, en), on: k === cur, run: () => go(k) })));

// ------------------------------------------------------------------ WB: world bond yields

async function curve(v: View, iso: string) {
  let d: any;
  try { d = await load(v, `/api/worldcurve?${qs({ country: iso })}`, "TradingView"); } catch (e) { return showError(v, e); }
  v.subtitle(tr(d.name));
  const pts = d.points as any[];
  const cols: Col<any>[] = [{ key: "tenor", label: t("Prazo", "Tenor") }, { key: "y", label: "Yield", num: true, fmt: (x) => pc(x, 3) },
    bpCol("d1_bp", "1D (bp)"), bpCol("w1_bp", "1S (bp)"), bpCol("m1_bp", "1M (bp)"), bpCol("ytd_bp", "YTD (bp)"), bpCol("y1_bp", "1A (bp)")];
  const box = root(v);
  box.replaceChildren(card(t(`Curva de ${tr(d.name)}`, `${tr(d.name)} curve`), table(pts, cols, { sortable: false }),
    note(t("Rendimentos por prazo cotados pela TradingView (atraso); prazo sem cotação não aparece.", "Yields by tenor as quoted by TradingView (delayed); a tenor without a quote is left out.")), source(d)));
  v.setExport(() => tableExport(`curve_${iso}`, pts, cols));
  status(v, "WB", d);
}

register({
  name: "WB",
  title: ["Juros soberanos no mundo", "World bond yields"],
  usage: "WB [E|DM] | WB <BR|US|…>",
  tails: ["E", "EM", "DM", "D", "ALL"],
  aliases: ["WBX", "WBMV", "WBI"],
  examples: ["WB", "WB E", "WB BR"],
  help: [
    "Juros de 10 e 2 anos de cerca de 55 países com variações de 1 dia, 1 semana, 1 mês, no ano e em 12 meses (pontos-base), inclinação e spread contra EUA e Alemanha. WB E mostra só emergentes; clique num país (ou WB BR) para a curva por prazo. Cotações da TradingView, com atraso.",
    "10- and 2-year yields of about 55 countries with 1-day, 1-week, 1-month, year-to-date and 1-year changes (basis points), slope and spreads to the US and Germany. WB E shows emerging markets only; click a country (or WB BR) for its curve by tenor. TradingView quotes, delayed.",
  ],
  async render(v) {
    const w = words(v);
    const iso = w.find((x) => /^[A-Z]{2}$/.test(x) && !["EM", "DM"].includes(x));
    const set = setOf(v, "ALL");
    v.tool.replaceChildren(setSeg(iso ? "" : set, (s) => v.retail(s === "ALL" ? [] : [s])),
      el("button", { type: "button", class: "btn sm ghost", onclick: () => v.run("WBIX") }, "WBIX"));
    if (iso) return curve(v, iso);
    let d: any;
    try { d = await load(v, `/api/worldyields?set=${set.toLowerCase()}`, "TradingView"); } catch (e) { return showError(v, e); }
    const cols: Col<any>[] = [nameCol, { key: "y", label: t("10 anos", "10Y"), num: true, fmt: (x) => pc(x, 3) },
      bpCol("d1_bp", "1D"), bpCol("w1_bp", "1S"), bpCol("m1_bp", "1M"), bpCol("ytd_bp", "YTD"), bpCol("y1_bp", "1A"),
      { key: "y2", label: t("2 anos", "2Y"), num: true, fmt: (x) => pc(x, 3) },
      { key: "slope_bp", label: "10a−2a", num: true, fmt: (x) => calc(bp(x, 0)) },
      { key: "vs_us_bp", label: t("vs EUA", "vs US"), num: true, fmt: (x) => calc(bp(x, 0)) },
      { key: "vs_de_bp", label: t("vs Alemanha", "vs Germany"), num: true, fmt: (x) => calc(bp(x, 0)) }];
    const box = root(v);
    box.replaceChildren(card(t("Juros soberanos (variações em pontos-base)", "Sovereign yields (changes in basis points)"),
      table(d.rows, cols, { onRow: (r) => v.retail([r.code]) }),
      note(t("Variações em pontos-base calculadas da variação percentual do rendimento. Itálico = calculado.", "Basis-point changes computed from the percentage change of the yield. Italics = computed.")),
      source(d)));
    v.setExport(() => tableExport(`world_yields_${set}`, d.rows, cols));
    status(v, "WB", d);
  },
});

// ------------------------------------------------------------------ WBIX: bond indices

register({
  name: "WBIX",
  title: ["Índices de títulos no mundo", "World bond indices"],
  usage: "WBIX",
  examples: ["WBIX"],
  help: [
    "Índices de retorno total ICE BofA (grau de investimento, high yield e emergentes por região) com spread (OAS), via FRED, e o desempenho de ETFs de renda fixa (globais, EUA, emergentes, Brasil). Retorno dos ETFs é só de preço.",
    "ICE BofA total-return indices (investment grade, high yield and emerging markets by region) with their spread (OAS), via FRED, and the performance of bond ETFs (global, US, emerging, Brazil). ETF returns are price only.",
  ],
  async render(v) {
    v.tool.replaceChildren(el("button", { type: "button", class: "btn sm ghost", onclick: () => v.run("WB") }, "WB"));
    let d: any;
    try { d = await load(v, "/api/bondindices", "FRED · TradingView"); } catch (e) { return showError(v, e); }
    const icols: Col<any>[] = [{ key: "name", label: t("Índice", "Index"), fmt: (x) => tr(x), raw: (r) => tr(r.name) },
      { key: "date", label: t("Data", "Date"), fmt: (x) => (x ? date(x) : "—") }, { key: "level", label: t("Nível", "Level"), num: true, fmt: (x) => n(x, 2) },
      pctCol("d1_pct", "1D"), pctCol("m1_pct", "1M"), pctCol("ytd_pct", "YTD"), pctCol("y1_pct", "1A"),
      { key: "oas_bp", label: "OAS (bp)", num: true, fmt: (x) => n(x, 0) }, bpCol("oas_m1_bp", "OAS 1M"), bpCol("oas_y1_bp", "OAS 1A")];
    const ecols: Col<any>[] = [{ key: "group", label: t("Grupo", "Group"), fmt: (x) => tr(x), raw: (r) => tr(r.group) },
      { key: "name", label: "ETF", fmt: (x) => tr(x), raw: (r) => tr(r.name) }, { key: "last", label: t("Último", "Last"), num: true, fmt: (x) => n(x, 2) },
      pctCol("d1_pct", "1D"), pctCol("m1_pct", "1M"), pctCol("ytd_pct", "YTD"), pctCol("y1_pct", "1A")];
    const box = root(v);
    box.replaceChildren(
      card(t("Índices ICE BofA (retorno total e spread)", "ICE BofA indices (total return and spread)"), table(d.indices, icols, { sortable: false }),
        source({ source: "FRED (ICE BofA)", url: "https://fred.stlouisfed.org/", ingested_at: d.ice_ingested_at, stale: d.ice_stale, fixture: d.fixture })),
      card(t("ETFs de renda fixa (preço)", "Bond ETFs (price)"), table(d.etfs, ecols, { sec: (r) => r.symbol.split(":")[1] }), source(d)),
      errorsNote(d.errors) ?? "");
    v.setExport(() => tableExport("bond_indices", d.indices, icols));
    status(v, "WBIX", d);
  },
});

// ------------------------------------------------------------------ WEIF: index futures

register({
  name: "WEIF",
  title: ["Futuros de índices no mundo", "World equity index futures"],
  usage: "WEIF",
  examples: ["WEIF"],
  help: [
    "Contratos futuros mais próximos dos índices de ações das Américas, Europa e Ásia (S&P, Nasdaq, Dow, Ibovespa, Euro Stoxx, DAX, FTSE, Nikkei, Hang Seng, A50, CSI 300, Nifty, KOSPI e outros), com variações do dia, no mês, no ano e em 12 meses. Cotações da TradingView, em geral com atraso.",
    "Front futures of the stock indices of the Americas, Europe and Asia (S&P, Nasdaq, Dow, Ibovespa, Euro Stoxx, DAX, FTSE, Nikkei, Hang Seng, A50, CSI 300, Nifty, KOSPI and others), with day, month, year-to-date and 1-year changes. TradingView quotes, mostly delayed.",
  ],
  async render(v) {
    v.tool.replaceChildren(el("button", { type: "button", class: "btn sm ghost", onclick: () => v.run("WEI") }, "WEI"));
    let d: any;
    try { d = await load(v, "/api/indexfutures", "TradingView"); } catch (e) { return showError(v, e); }
    const cols: Col<any>[] = [{ key: "name", label: t("Índice", "Index"), fmt: (x) => tr(x), raw: (r) => tr(r.name) },
      { key: "exchange", label: t("Bolsa", "Exchange"), fmt: (x, r) => (r.delayed ? `${x} (${t("atraso", "delayed")})` : x) },
      { key: "last", label: t("Último", "Last"), num: true, fmt: (x) => n(x, 2) },
      pctCol("d1_pct", "1D"), pctCol("m1_pct", "1M"), pctCol("ytd_pct", "YTD"), pctCol("y1_pct", "1A"),
      { key: "symbol", label: t("Símbolo", "Symbol") }];
    const box = root(v);
    box.replaceChildren(card(t("Futuros de índices (contrato mais próximo)", "Index futures (front contract)"), table(d.rows, cols),
      note(t("As variações são do contrato contínuo (inclui a rolagem). Para índices à vista, WEI.", "Changes are of the continuous contract (roll included). For cash indices, WEI.")), source(d)));
    v.setExport(() => tableExport("index_futures", d.rows, cols));
    status(v, "WEIF", d, 15);
  },
});

// ------------------------------------------------------------------ EMKT: market monitor

register({
  name: "EMKT",
  title: ["Monitor de mercados emergentes", "Emerging markets monitor"],
  usage: "EMKT [EM|DM|ALL] [REG]",
  tails: ["EM", "DM", "ALL", "REG"],
  aliases: ["EMG", "EMMV"],
  examples: ["EMKT", "EMKT REG", "EMKT ALL"],
  help: [
    "Por país: índice de ações, moeda contra o dólar (positivo = valorizou) e juro de 10 anos, com variações do dia, mês, ano e 12 meses. EMKT REG resume América Latina, Ásia e EMEA (mediana dos países); EMKT ALL junta os desenvolvidos; ordene uma coluna para ver os maiores movimentos. Cotações da TradingView (e Yahoo para alguns índices), com atraso.",
    "By country: stock index, currency against the dollar (positive = it gained) and 10-year yield, with day, month, year-to-date and 1-year changes. EMKT REG summarises Latin America, Asia and EMEA (median of the countries); EMKT ALL adds developed markets; sort a column to see the biggest moves. TradingView quotes (Yahoo for some indices), delayed.",
  ],
  async render(v) {
    const set = setOf(v, "EM");
    const reg = words(v).includes("REG") && set !== "DM";
    const go = (s: string, r: boolean) => v.retail([s, ...(r ? ["REG"] : [])]);
    v.tool.replaceChildren(setSeg(set, (s) => go(s, false)),
      seg([{ label: t("Países", "Countries"), on: !reg, run: () => go(set, false) }, { label: t("Regiões", "Regions"), on: reg, run: () => go("EM", true) }]),
      el("button", { type: "button", class: "btn sm ghost", onclick: () => v.run("MRV") }, "MRV"),
      el("button", { type: "button", class: "btn sm ghost", onclick: () => v.run("EMEQ") }, "EMEQ"));
    let d: any;
    try { d = await load(v, `/api/emmonitor?set=${set.toLowerCase()}`, "TradingView · Yahoo"); } catch (e) { return showError(v, e); }
    const flat = (d.rows as any[]).map((r) => ({ ...r, eq_last: r.equity?.last, eq_d1: r.equity?.d1_pct, eq_m1: r.equity?.m1_pct, eq_ytd: r.equity?.ytd_pct,
      eq_y1: r.equity?.y1_pct, fx_d1: r.fx?.d1_pct, fx_m1: r.fx?.m1_pct, fx_ytd: r.fx?.ytd_pct, y10: r.y10?.y, y_d1: r.y10?.d1_bp, y_ytd: r.y10?.ytd_bp }));
    const cols: Col<any>[] = [nameCol,
      { key: "eq_last", label: t("Índice", "Index"), num: true, fmt: (x, r) => el("span", { title: r.index ?? "" }, n(x, 0)) },
      pctCol("eq_d1", t("Ações 1D", "Equity 1D")), pctCol("eq_m1", "1M"), pctCol("eq_ytd", "YTD"), pctCol("eq_y1", "1A"),
      pctCol("fx_d1", t("Moeda 1D", "FX 1D")), pctCol("fx_m1", "1M"), pctCol("fx_ytd", "YTD"),
      { key: "y10", label: t("10 anos", "10Y"), num: true, fmt: (x) => pc(x, 2) }, bpCol("y_d1", "1D bp"), bpCol("y_ytd", "YTD bp")];
    const regions = (d.regions as any[]).map((r) => ({ ...r, eq_d1: r.equity.d1_pct, eq_m1: r.equity.m1_pct, eq_ytd: r.equity.ytd_pct, eq_y1: r.equity.y1_pct,
      fx_d1: r.fx.d1_pct, fx_m1: r.fx.m1_pct, fx_ytd: r.fx.ytd_pct, y: r.y10.y, y_d1: r.y10.d1_bp, y_ytd: r.y10.ytd_bp }));
    const rcols: Col<any>[] = [{ key: "name", label: t("Região", "Region"), fmt: (x) => tr(x), raw: (r) => tr(r.name) }, { key: "n", label: t("Países", "Countries"), num: true },
      pctCol("eq_d1", t("Ações 1D", "Equity 1D")), pctCol("eq_m1", "1M"), pctCol("eq_ytd", "YTD"), pctCol("eq_y1", "1A"),
      pctCol("fx_d1", t("Moeda 1D", "FX 1D")), pctCol("fx_m1", "1M"), pctCol("fx_ytd", "YTD"),
      { key: "y", label: t("10 anos", "10Y"), num: true, fmt: (x) => calc(pc(x, 2)) }, bpCol("y_d1", "1D bp"), bpCol("y_ytd", "YTD bp")];
    const box = root(v);
    box.replaceChildren(reg
      ? card(t("Regiões emergentes (mediana dos países, calculada)", "EM regions (median of countries, computed)"), table(regions, rcols, { sortable: false }),
        note(t("Mediana simples dos países com dado; não é um índice ponderado por valor de mercado.", "Plain median of the countries with data; not a market-cap weighted index.")), source(d))
      : card(t("Ações, moedas e juros por país", "Equities, currencies and rates by country"), table(flat, cols),
        note(t("Moeda: variação da moeda contra o dólar.", "FX: the currency's move against the dollar.")), source(d)));
    v.setExport(() => (reg ? tableExport("em_regions", regions, rcols) : tableExport(`markets_${set}`, flat, cols)));
    status(v, "EMKT", d);
  },
});

// ------------------------------------------------------------------ MRV: relative value

register({
  name: "MRV",
  title: ["Valor relativo entre países", "Cross-country relative value"],
  usage: "MRV [EM|DM|ALL]",
  tails: ["EM", "DM", "ALL"],
  examples: ["MRV", "MRV ALL"],
  help: [
    "Compara países por juro real (10 anos menos inflação), carry da taxa básica contra os EUA, câmbio real efetivo contra a média de 10 anos (z-score), prêmio de risco país (Damodaran) e retorno das ações em 12 meses, com uma nota calculada de -1 (caro) a +1 (barato). Fontes: TradingView, BIS, Damodaran.",
    "Compares countries by real yield (10-year less inflation), policy-rate carry over the US, real effective exchange rate against its 10-year average (z-score), country risk premium (Damodaran) and 1-year equity return, with a computed score from -1 (rich) to +1 (cheap). Sources: TradingView, BIS, Damodaran.",
  ],
  async render(v) {
    const set = setOf(v, "EM");
    v.tool.replaceChildren(setSeg(set, (s) => v.retail([s])), el("button", { type: "button", class: "btn sm ghost", onclick: () => v.run("EMKT") }, "EMKT"));
    let d: any;
    try { d = await load(v, `/api/emvalue?set=${set.toLowerCase()}`, "BIS · TradingView · Damodaran"); } catch (e) { return showError(v, e); }
    const cols: Col<any>[] = [nameCol,
      { key: "score", label: t("Nota", "Score"), num: true, fmt: (x, r) => el("span", { class: `rx-calc ${signCls(x)}`, title: t(`${r.score_inputs} medidas`, `${r.score_inputs} measures`) }, n(x, 2)) },
      { key: "y10", label: t("10 anos", "10Y"), num: true, fmt: (x) => pc(x, 2) },
      { key: "cpi", label: t("Inflação 12m", "CPI y/y"), num: true, fmt: (x, r) => el("span", { title: r.cpi_month ?? "" }, pc(x, 2)) },
      { key: "real_yield", label: t("Juro real", "Real yield"), num: true, fmt: (x) => calc(pc(x, 2)) },
      { key: "rate", label: t("Taxa básica", "Policy rate"), num: true, fmt: (x) => pc(x, 2) },
      { key: "carry_bp", label: t("Carry vs EUA (bp)", "Carry vs US (bp)"), num: true, fmt: (x) => calc(bp(x, 0)) },
      { key: "reer_z", label: t("Câmbio real (z)", "REER (z)"), num: true, fmt: (x) => calc(n(x, 2)) },
      { key: "crp", label: t("Prêmio de risco", "Country risk premium"), num: true, fmt: (x) => pc(x, 2) },
      pctCol("equity_y1", t("Ações 1A", "Equity 1Y")), pctCol("fx_y1", t("Moeda 1A", "FX 1Y"))];
    const box = root(v);
    box.replaceChildren(card(t("Valor relativo", "Relative value"), table(d.rows, cols),
      note(t("Juro real = 10 anos − inflação em 12 meses. Nota = média das posições (juro real, carry e prêmio altos e câmbio real e ações baixos pontuam mais); exige 3 medidas.",
        "Real yield = 10-year − 12-month CPI. Score = mean of the ranks (high real yield, carry and premium and low REER and equity return score higher); needs 3 measures.")),
      errorsNote(d.errors), source(d)));
    v.setExport(() => tableExport(`relative_value_${set}`, d.rows, cols));
    status(v, "MRV", d, 360);
  },
});

// ------------------------------------------------------------------ EMEQ: EM stocks

register({
  name: "EMEQ",
  title: ["Ações emergentes", "Emerging market equities"],
  usage: "EMEQ [EM|BR|IN|CN|KR|TW|…]",
  tails: ["EM"],
  examples: ["EMEQ", "EMEQ IN", "EMEQ KR"],
  help: [
    "As maiores empresas listadas de um mercado emergente (EMEQ IN) ou de todos (EMEQ): preço, variações, valor de mercado em US$, P/L, P/VPA e dividendos. Triagem da TradingView, com atraso; para filtros completos, EQS.",
    "The largest listed companies of one emerging market (EMEQ IN) or all of them (EMEQ): price, changes, market value in USD, P/E, P/B and dividend yield. TradingView screener, delayed; for full filters, EQS.",
  ],
  async render(v) {
    const iso = words(v).find((x) => /^[A-Z]{2}$/.test(x) && x !== "EM") ?? "EM";
    loading(v, "TradingView");
    let d: any;
    try { d = await api(`/api/emstocks?${qs({ country: iso })}`, { signal: v.signal, timeoutMs: 90_000 }); } catch (e) { return showError(v, e); }
    const pick = el("select", { class: "input sm", "aria-label": t("Mercado", "Market"), onchange: (e: Event) => v.retail([(e.target as HTMLSelectElement).value]) },
      ["EM", ...(d.countries as string[])].map((c) => el("option", { value: c, selected: c === iso ? "" : null }, c === "EM" ? t("Todos emergentes", "All emerging") : c)));
    v.tool.replaceChildren(pick, el("button", { type: "button", class: "btn sm ghost", onclick: () => v.run("EMKT") }, "EMKT"));
    const cols: Col<any>[] = [
      { key: "name", label: "Ticker" }, { key: "description", label: t("Empresa", "Company") },
      { key: "close", label: t("Preço", "Price"), num: true, fmt: (x, r) => `${n(x, 2)} ${r.currency ?? ""}` },
      pctCol("change", "1D"), pctCol("Perf.1M", "1M"), pctCol("Perf.YTD", "YTD"), pctCol("Perf.Y", "1A"),
      { key: "market_cap_basic", label: t("Valor de mercado (US$)", "Market cap (USD)"), num: true, fmt: (x) => (x == null ? "—" : big(x)) },
      { key: "price_earnings_ttm", label: t("P/L", "P/E"), num: true, fmt: (x) => n(x, 1) },
      { key: "price_book_fq", label: t("P/VPA", "P/B"), num: true, fmt: (x) => n(x, 2) },
      { key: "dividends_yield_current", label: t("Dividendos %", "Div. yield %"), num: true, fmt: (x) => n(x, 2) },
      { key: "sector", label: t("Setor", "Sector") }];
    const box = root(v);
    box.replaceChildren(card(t("Maiores empresas por valor de mercado", "Largest companies by market value"), table(d.rows, cols),
      note(t(d.note_pt, d.note_en)), source(d)));
    v.setExport(() => tableExport(`em_stocks_${iso}`, d.rows, cols));
    status(v, "EMEQ", d);
  },
});
