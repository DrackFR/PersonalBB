// FCTR — fatores Brasil: monthly long–short factor returns on B3 stocks in terciles (market, cap-weighted market, SMB,
// HML, E/P, WML, low vol, quality ROE) from FACT's point-in-time panel (worker brfactors.py on factors.py), with the
// cumulative / drawdown chart, the stats table (ann. return, vol, Sharpe, t, p, max DD), the correlation matrix and,
// for a security, its factor loadings (OLS of the monthly excess return over CDI) with 36-month rolling betas.
// "PETR4 FCTR" or "FCTR PETR4" loads the loadings; without a security only the factor panel is shown.
import { themedChart, tokenSeries } from "./seriespaint";
import "./fctr.css";
import { LineSeries, type IChartApi, type ISeriesApi, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { MARKETS, register, withMarket } from "../command";
import { date, num, pct, signClass, t } from "../format";
import { load, save } from "../state";
import type { View } from "../types";
import { el, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { cssVar, makeChart } from "./charts";

const WINDOWS = ["5Y", "10Y", "15Y", "MAX"];
const SIZES = ["N50", "N100", "N150"];
const OPTS = [...WINDOWS, ...SIZES, "PIT", "T30", "CW", "EP", "DD"];
const IDS = ["MKT", "MKTCW", "SMB", "HML", "EP", "WML", "LOWVOL", "QUAL"];
/** Line colour of a factor: theme tokens --series-1..8, so every theme can retune them. */
const tokOf = (id: string) => `--series-${(Math.max(0, IDS.indexOf(id)) % 8) + 1}`;
/** CSS colour (follows the theme by itself); charts re-read the token through tokenSeries. */
const colorOf = (id: string) => `var(${tokOf(id)})`;
const signed = (x: number | null | undefined, d = 1) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const pval = (p: number | null | undefined) => (p == null ? "—" : p < 0.001 ? "<0,001" : num(p, 3));
const gap = () => el("span", { class: "fctr-gap" });
const present = <T,>(xs: (T | null | undefined | false)[]): T[] => xs.filter((x): x is T => !!x);

interface Prefs { hidden: string[] }
const prefs = (): Prefs => ({ hidden: ["MKTCW", "EP"], ...load<Partial<Prefs>>("pbb.fctr", {}) });

/** The security among the tails ("AAPL US" → AAPL.US), skipping the function's own tokens. */
function tickerIn(tails: string[]): string | undefined {
  for (let i = 0; i < tails.length; i++) {
    const x = tails[i];
    if (OPTS.includes(x) || MARKETS[x] || !/^\^?[A-Z0-9][A-Z0-9.\-]*$/.test(x)) continue;
    return withMarket(x, tails[i + 1])[0];
  }
  return undefined;
}

register({
  name: "FCTR",
  title: ["Fatores Brasil", "Brazil factors"],
  tails: OPTS,
  examples: ["FCTR", "FCTR PIT", "PETR4 FCTR", "BOVA11 FCTR 15Y"],
  usage: "[TICKER] FCTR [5Y|10Y|15Y|MAX] [N50|N100|N150] [PIT] [T30] [CW] [EP] [DD]",
  help: [
    "Fatores de risco do mercado brasileiro em carteiras long–short mensais por terços (1/3 superior − 1/3 inferior, pesos iguais, retorno total do mês seguinte): mercado (Ibovespa − CDI) e mercado ponderado por valor (universo − CDI), tamanho SMB (pequenas − grandes, valor de mercado ponto-no-tempo da CVM), valor HML (B/P alto − baixo) e E/P, momento WML 12-1, baixa volatilidade e qualidade (ROE = lucro 12 meses ÷ patrimônio, ambos recebidos pela CVM antes do mês). Gráfico do acumulado (ou da queda desde o pico, DD), tabela com retorno anualizado, volatilidade, Sharpe, estatística t e valor-p, % de meses positivos e queda máxima, e a correlação entre os fatores. Com um ativo (PETR4 FCTR) mostra as cargas fatoriais: regressão do retorno mensal em excesso ao CDI nos fatores (mercado IBOV ou CW, valor B/P ou E/P), alfa anualizado, R² e betas móveis de 36 meses. Universo: lista de hoje (viés de sobrevivência) ou PIT (empresas listadas em cada data segundo a CVM, inclusive as que saíram depois — preços da brapi e do COTAHIST importado). T30 usa as pernas de 30% do FACT. Mesmo painel do FACT (cache de 6 h); a primeira execução baixa os históricos e os arquivos da CVM.",
    "Brazilian equity risk factors as monthly long–short tercile portfolios (top third − bottom third, equal weights, next month's total return): market (Ibovespa − CDI) and cap-weighted market (universe − CDI), size SMB (small − big, CVM point-in-time market cap), value HML (high − low B/P) and E/P, momentum WML 12-1, low volatility and quality (ROE = TTM earnings ÷ book equity, both received by CVM before the month). Cumulative chart (or drawdown from peak, DD), a table with annualised return, volatility, Sharpe, t-statistic and p-value, % positive months and max drawdown, and the factor correlations. With a security (PETR4 FCTR) it shows the factor loadings: regression of its monthly excess return over CDI on the factors (market IBOV or CW, value B/P or E/P), annualised alpha, R² and 36-month rolling betas. Universe: today's list (survivorship bias) or PIT (companies listed on each date per CVM, including those that left later — prices from brapi and imported COTAHIST). T30 uses FACT's 30% legs. Same panel as FACT (6 h cache); the first run downloads the histories and the CVM files.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const window = tails.find((x) => WINDOWS.includes(x)) ?? "10Y";
    const size = tails.find((x) => SIZES.includes(x)) ?? "N100";
    const pit = tails.includes("PIT");
    const t30 = tails.includes("T30");
    const cw = tails.includes("CW");
    const ep = tails.includes("EP");
    const ddMode = tails.includes("DD");
    const ticker = tickerIn(tails);
    const set = (drop: string[], add?: string | false) => v.retail([...tails.filter((x) => !drop.includes(x)), ...(add ? [add] : [])]);
    const chip = (label: string, on: boolean, onclick: () => void, title?: string) =>
      el("button", { class: `chip ${on ? "on" : ""}`, onclick, title }, label);
    const tk = el("input", { class: "field fctr-tk", value: ticker ?? "", placeholder: t("ativo (cargas)", "security (loadings)"),
      title: t("Ativo para as cargas fatoriais (Enter); vazio = só o painel", "Security for the factor loadings (Enter); empty = panel only") }) as HTMLInputElement;
    tk.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      const raw = tk.value.trim().toUpperCase().split(/\s+/).filter(Boolean);
      v.retail([...tails.filter((x) => OPTS.includes(x)), ...raw]);
    });
    v.tool.replaceChildren(...present<HTMLElement>([
      ...WINDOWS.map((w) => chip(w, w === window, () => set(WINDOWS, w))), gap(),
      ...SIZES.map((s) => chip(s.slice(1), s === size, () => set(SIZES, s), t("Ações no universo (mais negociadas)", "Stocks in the universe (most traded)"))), gap(),
      chip(t("Hoje", "Today"), !pit, () => set(["PIT"]), t("Lista de hoje (viés de sobrevivência)", "Today's list (survivorship bias)")),
      chip("PIT", pit, () => set(["PIT"], "PIT"), t("Universo ponto-no-tempo da CVM, inclusive empresas que saíram", "CVM point-in-time universe, including companies that left")), gap(),
      chip(t("Terços", "Terciles"), !t30, () => set(["T30"]), t("1/3 superior − 1/3 inferior", "Top third − bottom third")),
      chip("30%", t30, () => set(["T30"], "T30"), t("30% / 30% como no FACT", "30% / 30% as in FACT")), gap(),
      chip(t("Acumulado", "Cumulative"), !ddMode, () => set(["DD"])), chip(t("Queda", "Drawdown"), ddMode, () => set(["DD"], "DD")), gap(),
      tk,
      ticker ? chip("IBOV", !cw, () => set(["CW"]), t("Mercado na regressão: Ibovespa − CDI", "Market regressor: Ibovespa − CDI")) : null,
      ticker ? chip("CW", cw, () => set(["CW"], "CW"), t("Mercado na regressão: universo ponderado por valor − CDI", "Market regressor: cap-weighted universe − CDI")) : null,
      ticker ? chip("B/P", !ep, () => set(["EP"]), t("Valor na regressão: HML (B/P)", "Value regressor: HML (B/P)")) : null,
      ticker ? chip("E/P", ep, () => set(["EP"], "EP"), t("Valor na regressão: lucro/preço", "Value regressor: earnings yield")) : null,
      gap(), el("button", { class: "chip", onclick: () => v.run(`FACT ${window}${pit ? " PIT" : ""}`) }, "FACT"),
      el("button", { class: "chip", onclick: () => v.run("NEFIN") }, "NEFIN"),
      el("button", { class: "chip", onclick: () => v.run("FAMA") }, "FAMA")]));
    loading(v, pit ? t("universo ponto-no-tempo: arquivos da CVM e até 300 históricos (primeira vez: vários minutos)",
                       "point-in-time universe: CVM files and up to 300 histories (first time: several minutes)")
                   : t("históricos das ações líquidas da B3 e arquivos da CVM (primeira vez: 1–3 min)", "liquid B3 stock histories and CVM files (first time: 1–3 min)"));
    let d: any;
    try {
      d = await api(`/api/fctr?${qs({ window, n: size.slice(1), mode: pit ? "PIT" : undefined, split: t30 ? "30" : undefined,
                                       ticker, mkt: cw ? "CW" : undefined, value: ep ? "EP" : undefined })}`, { signal: v.signal });
    } catch (e) {
      return showError(v, e);
    }
    renderPanel(v, d, { window, size, ddMode });
  },
});

function renderPanel(v: View, d: any, o: { window: string; size: string; ddMode: boolean }) {
  const p = prefs();
  const hidden = new Set<string>(p.hidden.filter((x) => IDS.includes(x)));
  const name = (id: string) => t(d.names[id]?.pt ?? id, d.names[id]?.en ?? id);
  const st: Record<string, any> = Object.fromEntries(d.stats.map((s: any) => [s.id, s]));
  const root = el("div", { class: "fctr-root" });

  // ---- KPI strip: one card per factor (ann. mean, t), click toggles the line
  const kpis = el("div", { class: "fctr-kpis" });
  const cards = new Map<string, HTMLElement>();
  for (const id of d.factors as string[]) {
    const s = st[id] ?? {};
    const card = el("button", { class: `kpi fctr-kpi ${hidden.has(id) ? "off" : ""}`, title: `${name(id)}\n${t("Clique: mostra/oculta a linha", "Click: show/hide the line")}`,
      onclick: () => toggle(id) },
      el("span", { class: "kpi-l fctr-kl" }, el("i", { class: "fctr-sw", style: { background: colorOf(id) } }), id),
      el("span", { class: `kpi-v fctr-kv ${signClass(s.ann)}` }, s.n ? signed(s.ann, 1) : "—"),
      el("span", { class: "kpi-f fctr-ks" }, s.n ? `t ${num(s.t, 2)}${s.p != null && s.p < 0.05 ? " ●" : ""}` : t("sem dados", "no data")));
    cards.set(id, card);
    kpis.append(card);
  }

  // ---- chart: cumulative growth (% since start) or drawdown from the running peak
  const legend = el("div", { class: "fctr-legend" });
  const box = el("div", { class: "fctr-box" });
  const chartEl = el("div", { class: "fctr-chart" }, box, legend);
  const series = new Map<string, ISeriesApi<"Line">>();
  let repaint = () => {};
  const toggle = (id: string) => {
    if (hidden.has(id)) hidden.delete(id); else hidden.add(id);
    save("pbb.fctr", { hidden: [...hidden] });
    series.get(id)?.applyOptions({ visible: !hidden.has(id) });
    cards.get(id)?.classList.toggle("off", hidden.has(id));
    repaint();
  };

  // ---- stats, correlations, loadings, monthly table
  const stCols: Col<any>[] = [
    { key: "id", label: t("Fator", "Factor"), fmt: (x) => el("span", { class: "fctr-fn" }, el("i", { class: "fctr-sw", style: { background: colorOf(x) } }), el("b", {}, x), " ", name(x)), raw: (r) => r.id },
    { key: "ann", label: t("Média a.a.", "Mean p.a."), num: true, heat: true, fmt: (x) => signed(x, 1), headTitle: t("Média mensal × 12", "Monthly mean × 12") },
    { key: "vol", label: t("Vol. a.a.", "Vol p.a."), num: true, fmt: (x) => pct(x, 1) },
    { key: "sharpe", label: "Sharpe", num: true, fmt: (x) => num(x, 2), headTitle: t("Média ÷ desvio, anualizado (o fator long–short já é um excesso)", "Mean ÷ stdev, annualised (a long–short factor is already an excess return)") },
    { key: "t", label: "t", num: true, fmt: (x) => num(x, 2), cls: (x) => (x != null && Math.abs(x) >= 2 ? "fctr-strong" : ""),
      headTitle: t("Média ÷ erro-padrão (meses independentes)", "Mean ÷ standard error (independent months)") },
    { key: "p", label: "p", num: true, fmt: (x) => pval(x), cls: (x) => (x != null && x < 0.05 ? "fctr-strong" : ""), headTitle: t("Valor-p bicaudal da média ≠ 0", "Two-sided p-value of mean ≠ 0") },
    { key: "hit", label: t("Meses > 0", "Months > 0"), num: true, fmt: (x) => pct(x, 0) },
    { key: "cum", label: t("Acumulado", "Cumulative"), num: true, fmt: (x) => signed(x, 0), cls: (x) => signClass(x) },
    { key: "max_dd", label: t("Queda máx.", "Max DD"), num: true, fmt: (x) => pct(x, 0), cls: (x) => (x ? "down" : "") },
    { key: "avg_stocks", label: t("Ações/mês", "Stocks/mo"), num: true, fmt: (x) => (x == null ? "—" : num(x, 0)), headTitle: t("Ações com sinal por mês (média)", "Stocks with a signal per month (average)") },
    { key: "n", label: t("Meses", "Months"), num: true },
    { key: "since", label: t("Desde", "Since") },
  ];
  const corrRows = d.factors.map((f: string, i: number) => ({ id: f, ...Object.fromEntries(d.factors.map((g: string, j: number) => [g, d.corr[i][j]])) }));
  const corrCols: Col<any>[] = [{ key: "id", label: "" },
    ...d.factors.map((g: string): Col<any> => ({ key: g, label: g, num: true, heat: true, fmt: (x) => num(x, 2) }))];
  const monthRows = (d.month_list as string[]).map((m, i) => ({ month: m, ...Object.fromEntries(d.factors.map((f: string) => [f, d.returns[f][i]])), CDI: d.cdi[i] })).reverse();
  const mCols: Col<any>[] = [{ key: "month", label: t("Mês", "Month") },
    ...d.factors.map((f: string): Col<any> => ({ key: f, label: f, num: true, heat: true, fmt: (x) => signed(x, 1) })),
    { key: "CDI", label: "CDI", num: true, fmt: (x) => pct(x, 2) }];

  const lo = d.loadings;
  const loBlock = lo ? loadingsBlock(lo, name) : null;

  const cov = d.coverage ?? [];
  const covCols: Col<any>[] = [
    { key: "date", label: t("Data", "Date"), fmt: (x) => date(x) },
    { key: "members", label: t("Listadas (CVM)", "Listed (CVM)"), num: true },
    { key: "priced", label: t("Com preço", "Priced"), num: true },
    { key: "universe", label: t("No universo", "In universe"), num: true },
    { key: "missing", label: t("Sem preço", "No price"), num: true },
  ];
  const sug: number[] = d.cotahist?.suggest ?? [];
  const fs = d.fund_stats ?? {};

  fill(v.body, root);
  root.append(...present<HTMLElement>([
    el("div", { class: "fctr-head" },
      el("div", { class: "fctr-title" }, el("span", { class: "fctr-lbl" }, t("Fatores Brasil", "Brazil factors")),
        el("span", { class: "fctr-sub" }, `${d.mode === "PIT" ? "PIT" : t("lista de hoje", "today's list")} · ${d.universe_size} ${t("ações", "stocks")} · ${d.since} → ${d.until} · ${d.months} ${t("meses", "months")} · ${d.split === "T3" ? t("terços", "terciles") : "30%/30%"}`)),
      kpis),
    chartEl,
    loBlock,
    el("div", { class: "fctr-grid" },
      el("section", { class: "fctr-card fctr-wide" }, el("h4", {}, t("Estatísticas (long–short mensal)", "Statistics (monthly long–short)")), table(d.stats, stCols)),
      el("section", { class: "fctr-card fctr-wide" }, el("h4", {}, t("Correlação entre fatores (mensal)", "Factor correlations (monthly)")), table(corrRows, corrCols))),
    cov.length ? el("section", { class: "fctr-card" }, el("h4", {}, t("Cobertura ponto-no-tempo", "Point-in-time coverage")), table([...cov].reverse(), covCols),
      el("div", { class: "fctr-note" }, sug.length
        ? t(`Para incluir empresas que saíram da bolsa, importe o COTAHIST anual da B3 dos anos ${sug.join(", ")} (IMPORT). `, `To include delisted companies, import B3's yearly COTAHIST for ${sug.join(", ")} (IMPORT). `)
        : t("COTAHIST importado cobre o período. ", "Imported COTAHIST covers the period. "),
        el("button", { class: "chip", onclick: () => v.run("IMPORT") }, t("Importar COTAHIST…", "Import COTAHIST…")))) : null,
    el("details", { class: "fctr-card" }, el("summary", {}, t("Retornos mensais dos fatores", "Monthly factor returns")), table(monthRows, mCols)),
    el("div", { class: "fctr-note" },
      el("b", {}, t("Limites dos dados. ", "Data limits. ")),
      ...(d.limits as any[]).map((x) => `${t(x.pt, x.en)} `),
      t(`Sinais CVM: ${fs.pit ?? 0} ação-meses com valor de mercado ponto-no-tempo, ${fs.none ?? 0} sem. `, `CVM signals: ${fs.pit ?? 0} stock-months with a point-in-time market cap, ${fs.none ?? 0} without. `),
      t(`Painel calculado em ${d.seconds} s (cache de 6 h, compartilhado com o FACT). `, `Panel computed in ${d.seconds} s (6 h cache, shared with FACT). `),
      ...(d.notes ?? []).map((x: string) => `${x} `),
      Object.keys(d.errors ?? {}).length ? t(`Sem histórico: ${Object.keys(d.errors).join(", ")}.`, `No history: ${Object.keys(d.errors).join(", ")}.`) : "")]));

  // Chart after the box is in the DOM (autoSize).
  const chart = themedChart(v, makeChart(v, box));
  chart.applyOptions({ rightPriceScale: { scaleMargins: { top: 0.08, bottom: 0.06 } },
    localization: { priceFormatter: (x: number) => `${num(x, 0)}%` } });
  for (const id of d.factors as string[]) {
    const vals: (number | null)[] = o.ddMode ? d.drawdown[id] : d.cum[id];
    const pts = (d.dates as string[]).flatMap((dt, i) => (vals[i] == null ? [] : [{ time: dt as Time, value: (o.ddMode ? vals[i]! : vals[i]! - 1) * 100 }]));
    if (!pts.length) continue;
    const s = tokenSeries(v, chart.addSeries(LineSeries, { color: cssVar(tokOf(id)), lineWidth: id.startsWith("MKT") ? 1 : 2, lineStyle: id.startsWith("MKT") ? 2 : 0,
      priceLineVisible: false, lastValueVisible: false, visible: !hidden.has(id), crosshairMarkerRadius: 3,
      priceFormat: { type: "custom", formatter: (x: number) => `${num(x, 1)}%`, minMove: 0.01 } }), tokOf(id));
    s.setData(pts);
    series.set(id, s);
  }
  chart.timeScale().fitContent();
  const paintLegend = (time?: string) => {
    const at = time ? (d.dates as string[]).indexOf(time) : -1;
    const i = at >= 0 ? at : (d.dates as string[]).length - 1;
    legend.replaceChildren(el("span", { class: "fctr-lg-h" }, `${o.ddMode ? t("Queda desde o pico", "Drawdown from peak") : t("Acumulado", "Cumulative")} · ${date(d.dates[i])}`),
      ...(d.factors as string[]).filter((id) => series.has(id) && !hidden.has(id)).map((id) => {
        const x = (o.ddMode ? d.drawdown[id] : d.cum[id])[i];
        const val = x == null ? null : o.ddMode ? x : x - 1;
        return el("span", { class: "fctr-lg" }, el("i", { class: "fctr-sw", style: { background: colorOf(id) } }), id, " ",
          el("b", { class: signClass(val) }, val == null ? "—" : signed(val, 0)));
      }));
  };
  paintLegend();
  repaint = () => paintLegend();
  chart.subscribeCrosshairMove((param) => paintLegend(param.time ? isoOf(param.time as Time) : undefined));

  if (lo?.rolling?.length) drawRolling(v, lo, root.querySelector<HTMLElement>(".fctr-roll-box"));

  v.subtitle([lo?.ticker ? `${lo.ticker}${lo.name ? ` · ${lo.name}` : ""}` : t("painel de fatores", "factor panel"), `${o.window} · ${o.size.slice(1)} ${t("ações", "stocks")}`].join(" · "));
  v.setExport(() => tableExport(`fatores_br_${o.window}_${o.size}${d.mode === "PIT" ? "_pit" : ""}${d.split === "T3" ? "_tercos" : "_30"}`, monthRows, mCols));
  v.status({
    source: d.mode === "PIT" ? t("CVM (cadastro, FCA, ITR/DFP, FRE) · brapi + COTAHIST · CDI: BCB SGS 12", "CVM (cadastro, FCA, ITR/DFP, FRE) · brapi + COTAHIST · CDI: BCB SGS 12")
                             : t("brapi (lista e preços) · CVM (ações, balanços) · CDI: BCB SGS 12", "brapi (list and prices) · CVM (shares, statements) · CDI: BCB SGS 12"),
    base: `${d.mode === "PIT" ? "PIT · " : ""}${d.split === "T3" ? t("terços", "terciles") : "30%"} · ${t("retorno total", "total return")} · ${o.window}`,
    badge: "fresh", badgeText: t("calculado", "computed"),
  });
}

/** Crosshair time back to an ISO date. */
function isoOf(tm: Time): string {
  if (typeof tm === "string") return tm;
  if (typeof tm === "number") return new Date(tm * 1000).toISOString().slice(0, 10);
  return `${tm.year}-${String(tm.month).padStart(2, "0")}-${String(tm.day).padStart(2, "0")}`;
}

function loadingsBlock(lo: any, name: (id: string) => string): HTMLElement {
  if (lo.error) {
    return el("section", { class: "fctr-card fctr-lo" }, el("h4", {}, `${t("Cargas fatoriais", "Factor loadings")} · ${lo.ticker}`),
      el("div", { class: "fctr-err" }, t(`Indisponível: ${lo.error}`, `Unavailable: ${lo.error}`)));
  }
  const coefCols: Col<any>[] = [
    { key: "factor", label: t("Fator", "Factor"), fmt: (x) => (x === "ALPHA" ? t("Alfa (a.a.)", "Alpha (p.a.)") : el("span", { class: "fctr-fn" }, el("i", { class: "fctr-sw", style: { background: colorOf(x) } }), el("b", {}, x), " ", name(x))), raw: (r) => r.factor },
    { key: "beta", label: t("Carga (beta)", "Loading (beta)"), num: true, fmt: (x, r) => (r.factor === "ALPHA" ? signed(x, 1) : num(x, 2)), cls: (x) => signClass(x) },
    { key: "se", label: t("Erro-padrão", "Std. error"), num: true, fmt: (x, r) => (r.factor === "ALPHA" ? pct(x, 1) : num(x, 2)) },
    { key: "t", label: "t", num: true, fmt: (x) => num(x, 2), cls: (x) => (x != null && Math.abs(x) >= 2 ? "fctr-strong" : "") },
    { key: "p", label: "p", num: true, fmt: (x) => pval(x), cls: (x) => (x != null && x < 0.05 ? "fctr-strong" : "") },
  ];
  const kpi = (label: string, value: string, title?: string) => el("div", { class: "kpi sm fctr-mini", title }, el("span", { class: "kpi-l" }, label), el("b", { class: "kpi-v" }, value));
  return el("section", { class: "fctr-card fctr-lo" },
    el("h4", {}, `${t("Cargas fatoriais", "Factor loadings")} · ${lo.ticker}${lo.name ? ` — ${lo.name}` : ""}`),
    lo.coef ? el("div", { class: "fctr-lo-grid" },
      el("div", {}, table(lo.coef, coefCols),
        el("div", { class: "fctr-minis" },
          kpi("R²", num(lo.r2, 2)), kpi(t("R² ajust.", "Adj. R²"), num(lo.r2_adj, 2)),
          kpi(t("Vol. residual", "Residual vol"), pct(lo.resid_vol, 1), t("Desvio dos resíduos, anualizado", "Residual stdev, annualised")),
          kpi(t("Excesso a.a.", "Excess p.a."), signed(lo.ann_excess, 1), t("Média do retorno sobre o CDI × 12", "Mean return over CDI × 12")),
          kpi(t("Meses", "Months"), `${lo.n_months}`, `${lo.since} → ${lo.until}`))),
      el("div", { class: "fctr-roll" }, el("div", { class: "fctr-roll-h" }, t(`Betas móveis (${lo.roll} meses)`, `Rolling betas (${lo.roll} months)`)),
        lo.rolling?.length ? el("div", { class: "fctr-roll-box" }) : el("div", { class: "fctr-muted" }, t("Histórico curto para betas móveis.", "History too short for rolling betas."))))
      : el("div", { class: "fctr-err" }, t(`Sem regressão: ${lo.reason}`, `No regression: ${lo.reason}`)),
    el("div", { class: "fctr-note" },
      t(`Retorno total mensal de ${lo.ticker}${lo.fx ? " convertido para BRL pela PTAX" : ""} menos o CDI, regredido por MQO em ${(lo.regressors ?? []).join(", ")}`,
        `Monthly total return of ${lo.ticker}${lo.fx ? " converted to BRL at PTAX" : ""} minus CDI, OLS on ${(lo.regressors ?? []).join(", ")}`),
      lo.dropped?.length ? t(`; fora por falta de meses em comum: ${lo.dropped.join(", ")}`, `; left out for lack of common months: ${lo.dropped.join(", ")}`) : "",
      t(". Erros-padrão clássicos; alfa anualizado × 12. ", ". Classical standard errors; alpha annualised × 12. "),
      lo.sources?.length ? `${t("Fonte", "Source")}: ${lo.sources.join(", ")}. ` : "",
      ...(lo.notes ?? []).map((x: string) => `${x}. `),
      lo.stale ? t("Histórico em cache (fonte indisponível agora).", "Cached history (source unavailable now).") : ""));
}

function drawRolling(v: View, lo: any, boxEl: HTMLElement | null) {
  if (!boxEl) return;
  const chart: IChartApi = themedChart(v, makeChart(v, boxEl));
  chart.applyOptions({ rightPriceScale: { scaleMargins: { top: 0.1, bottom: 0.1 } }, localization: { priceFormatter: (x: number) => num(x, 2) } });
  for (const f of lo.regressors as string[]) {
    const s = tokenSeries(v, chart.addSeries(LineSeries, { color: cssVar(tokOf(f)), lineWidth: f.startsWith("MKT") ? 2 : 1, priceLineVisible: false, lastValueVisible: true,
      title: f, priceFormat: { type: "price", precision: 2, minMove: 0.01 } }), tokOf(f));
    s.setData((lo.rolling as any[]).filter((r) => r[f] != null).map((r) => ({ time: `${r.month}-28` as Time, value: r[f] })));
  }
  chart.timeScale().fitContent();
}
