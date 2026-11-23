// PERF: portfolio performance from the manual ledger — time-weighted return vs CDI and a benchmark.
// Page 2 "Statistics": the QuantStats / ffn tear sheet of the same TWR curve (/api/perf/stats).
// Layout of reference 3: a toolbar (period, benchmark), KPI cards, chart cards and table cards (portfolio.ts helpers).
// Series colours are tokens: portfolio --chart-line, CDI --series-2, benchmark --series-1 (repainted on theme change).
import "./perf.css";
import { LineSeries, type Time } from "lightweight-charts";
import { apiContract, qs } from "../api";
import { register, withMarket } from "../command";
import { big, num, pct, signClass, t } from "../format";
import { el, emptyState, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { makeChart } from "./charts";
import { pageTabs } from "../screen";
import type { View } from "../types";
import { card, kpiCard, seg, swatch, themeChart } from "./portfolio";

const PERIODS = ["1M", "3M", "6M", "YTD", "12M", "ALL"];
const signed = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);

register({
  name: "PERF",
  title: ["Desempenho da carteira", "Portfolio performance"],
  tails: [...PERIODS, "VS", "STATS", "MULTI", "BRLONLY"],
  usage: "PERF [1M|3M|6M|YTD|12M|ALL] [VS <BENCHMARK>] [MULTI|BRLONLY] [STATS]",
  help: [
    "Retorno ponderado pelo tempo (TWR) da carteira registrada no LEDGER, comparado ao CDI e a um benchmark (padrão Ibovespa; VS <ticker> para outro). Avaliação diária em dias úteis da B3 com o fechamento de cada ativo; aportes e retiradas não contam como rentabilidade. Se o ledger tiver DEPOSIT/WITHDRAW, esses são os fluxos; senão cada compra é dinheiro novo e vendas/proventos ficam como caixa. Mostra volatilidade anualizada, queda máxima, MWR (TIR) e a tabela de retornos mensais. Lançamentos em outras moedas ficam fora (sem conversão cambial ainda). Página 2 (Estatísticas, ou PERF STATS): tabela completa de métricas (CAGR, Sharpe/Sortino sobre o CDI, Calmar, Omega, Ulcer, VaR/CVaR, assimetria, curtose, taxa de acerto, beta, alfa, tracking error, captura de alta/baixa…) da carteira e do benchmark, piores quedas, retornos mensais por ano, Sharpe/vol/beta móveis, histograma dos retornos diários e Monte Carlo (reamostragem dos retornos diários) dos próximos 252 pregões.",
    "Time-weighted return (TWR) of the portfolio recorded in LEDGER, against CDI and a benchmark (default Ibovespa; VS <ticker> for another). Daily valuation on B3 business days at each holding's close; deposits and withdrawals do not count as return. With DEPOSIT/WITHDRAW in the ledger those are the flows; otherwise every purchase is new money and sales/dividends stay as cash. Shows annualised volatility, maximum drawdown, MWR (IRR) and monthly returns. Multi-currency mode converts at PTAX sell; BRLONLY excludes other currencies. Page 2 (Statistics, or PERF STATS): the full metric table (CAGR, Sharpe/Sortino over CDI, Calmar, Omega, Ulcer, VaR/CVaR, skew, kurtosis, win rate, beta, alpha, tracking error, up/down capture…) for the portfolio and the benchmark, worst drawdowns, monthly returns by year, rolling Sharpe/vol/beta, the daily return histogram and a Monte Carlo (bootstrap of daily returns) of the next 252 sessions.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const period = tails.find((x) => PERIODS.includes(x)) ?? "ALL";
    const currency_mode = tails.includes("BRLONLY") ? "brl_only" : "multi";
    const vsAt = tails.indexOf("VS");
    const bench = vsAt >= 0 ? tails[vsAt + 1] : undefined;
    const benchInput = el("input", { class: "field", placeholder: "benchmark (^BVSP)", value: bench ?? "", style: { width: "140px", textTransform: "uppercase" },
                                     title: t("Ex.: ^BVSP, IVVB11, BOVA11, SPY US", "E.g. ^BVSP, IVVB11, BOVA11, SPY US") }) as HTMLInputElement;
    benchInput.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      const base = vsAt >= 0 ? [...tails.slice(0, vsAt), ...tails.slice(vsAt + 2)] : tails;
      const parts = benchInput.value.trim().toUpperCase().split(/\s+/);
      v.retail(parts[0] ? [...base, "VS", withMarket(parts[0], parts[1])[0]] : base);
    });
    v.tool.replaceChildren(
      seg(PERIODS.map((p) => [p, p === "ALL" ? t("Início", "Inception") : p]), (x) => x === period, (p) => v.retail([...tails.filter((x) => !PERIODS.includes(x)), p])),
      seg([["MULTI", t("Multimoeda (BRL)", "Multi-currency (BRL)")], ["BRLONLY", t("Só BRL", "BRL only")]],
        (x) => x === (currency_mode === "multi" ? "MULTI" : "BRLONLY"),
        (x) => v.retail([...tails.filter((y) => y !== "MULTI" && y !== "BRLONLY"), x])),
      el("span", { class: "tb-gap" }), el("span", { class: "cap" }, "vs"), benchInput,
      el("span", { class: "tb-spacer" }),
      el("button", { class: "btn sm", onclick: () => v.run("LEDGER") }, "LEDGER"), el("button", { class: "btn sm", onclick: () => v.run("PORT") }, "PORT"));
    loading(v, t("preços da carteira, CDI e benchmark", "portfolio prices, CDI and benchmark"));
    try {
      const d: any = await apiContract("perf.v1", `/api/perf?${qs({ period, bench, currency_mode })}`, { signal: v.signal });
      if (d.empty) {
        const why = Object.values(d.fx_errors ?? {}).join(" · ");
        return emptyState(v, d.excluded?.length ? `Sem moedas avaliáveis: ${d.excluded.join(", ")}. ${why}` : "Sem lançamentos — registre operações em LEDGER",
          d.excluded?.length ? `No currencies can be valued: ${d.excluded.join(", ")}. ${why}` : "No entries — record trades in LEDGER", ["LEDGER"]);
      }
      const m = d.metrics;
      const chip = (label: string, val: string, cls = "", title?: string) => kpiCard(label, val, null, cls, title);
      const box = el("div", { class: "chart-box" });
      const legend = el("span", { class: "pf-legend" },
        el("span", {}, swatch("--chart-line"), `${t("Carteira", "Portfolio")} ${signed(m.twr)}`),
        el("span", {}, swatch("--series-2"), `CDI ${signed(m.cdi)}`),
        m.bench != null ? el("span", {}, swatch("--series-1"), `${d.bench_label} ${signed(m.bench)}`) : null);
      const chartArea = el("div", { class: "pf-chart", style: { height: "300px" } }, el("div", { class: "chart-wrap" }, box));
      const cols: Col<any>[] = [
        { key: "month", label: t("Mês", "Month") },
        { key: "port", label: t("Carteira", "Portfolio"), num: true, fmt: (x) => signed(x), heat: true },
        { key: "cdi", label: "CDI", num: true, fmt: (x) => signed(x) },
        { key: "bench", label: d.bench_label, num: true, fmt: (x) => signed(x) },
        { key: "excess", label: t("vs CDI (p.p.)", "vs CDI (pp)"), num: true, raw: (r) => (r.port != null && r.cdi != null ? r.port - r.cdi : null),
          fmt: (_, r) => (r.port != null && r.cdi != null ? signed(r.port - r.cdi) : "—"), cls: (_, r) => signClass(r.port - r.cdi) },
      ];
      const months = [...d.monthly].reverse();
      const page1 = el("div", { class: "pf-page" },
        el("div", { class: "kpis sm" },
          chip("TWR", signed(m.twr), signClass(m.twr)),
          m.twr_ann != null ? chip(t("a.a.", "p.a."), signed(m.twr_ann), signClass(m.twr_ann)) : null,
          chip("CDI", signed(m.cdi)), chip(t("% do CDI", "% of CDI"), m.pct_cdi == null ? "—" : `${num(m.pct_cdi * 100, 0)}%`),
          chip(d.bench_label, signed(m.bench)), chip(t("Vol. anual", "Ann. vol"), m.vol == null ? "—" : pct(m.vol, 1)),
          chip(t("Queda máx.", "Max DD"), pct(m.max_drawdown, 1), "down"), chip("MWR", m.mwr == null ? "—" : pct(m.mwr, 2), "", m.mwr == null ? (m.mwr_reason ?? "") : ""),
          chip(t("Valor", "Value"), `R$ ${big(d.value)}`), chip(t("Desde", "Since"), m.since.split("-").reverse().join("/"))),
        card(t("Retorno acumulado (TWR)", "Cumulative return (TWR)"), legend, chartArea),
        card(t("Retornos mensais", "Monthly returns"), null, table(months, cols)),
        el("div", { class: "note" }, d.mode === "conta"
          ? t("Modo conta: aportes (DEPOSIT) e retiradas (WITHDRAW) são os fluxos externos; caixa entra no valor.", "Account mode: DEPOSIT/WITHDRAW are the external flows; cash is part of the value.")
          : t("Modo carteira: cada compra conta como dinheiro novo; vendas e proventos ficam como caixa. Registre DEPOSIT/WITHDRAW no LEDGER para medir a conta inteira.",
              "Portfolio mode: each purchase counts as new money; sales and dividends stay as cash. Record DEPOSIT/WITHDRAW in LEDGER to measure the whole account."),
          d.excluded.length ? ` ${t("Fora do cálculo (outra moeda)", "Excluded (other currency)")}: ${d.excluded.join(", ")}.` : "",
          Object.keys(d.errors).length ? ` ${t("Sem preço (usado o preço da operação)", "No price (trade price used)")}: ${Object.keys(d.errors).join(", ")}.` : "",
          d.metadata?.stale ? ` ${t("Desatualizado", "Stale")}: ${d.metadata.stale_reason}.` : ""),
        el("div", { class: "note" },
          el("div", {}, `${t("Moedas", "Currencies")}: ${(d.currencies ?? []).join(", ")} · ${d.fx_basis ?? ""}`),
          el("div", {}, `${t("Caixa por moeda", "Cash by currency")}: ${Object.entries(d.cash_by_currency ?? {}).map(([c, x]) => `${c} ${num(x as number, 2)}`).join(" · ") || "—"}`),
          ...Object.values(d.fx_errors ?? {}).map((x) => el("div", {}, String(x))),
          ...(d.reconciliation_notes ?? []).map((n: any) => el("div", {}, t(n.pt, n.en)))));
      const tabs = pageTabs(v, [
        { label: t("Desempenho", "Performance"), build: () => page1 },
        { label: t("Estatísticas", "Statistics"), build: () => statsPage(v, period, bench, currency_mode) },
      ], { start: tails.includes("STATS") ? 1 : 0 });
      fill(v.body, tabs.el);
      const chart = makeChart(v, box);
      const pctFmt = { type: "custom" as const, formatter: (x: number) => `${num(x, 1)}%`, minMove: 0.01 };
      const line = (color: string, style = 0) => chart.addSeries(LineSeries, { color, lineWidth: 2, lineStyle: style, priceLineVisible: false, priceFormat: pctFmt });
      const toPts = (s: (number | null)[]) => d.dates.flatMap((dt: string, i: number) => (s[i] == null ? [] : [{ time: dt as Time, value: (s[i]! - 1) * 100 }]));
      const sP = line("transparent", 0), sC = line("transparent", 2);
      sP.setData(toPts(d.port));
      sC.setData(toPts(d.cdi));
      const painted: [any, string][] = [[sP, "--chart-line"], [sC, "--series-2"]];
      if (m.bench != null) { const sB = line("transparent", 1); sB.setData(toPts(d.bench)); painted.push([sB, "--series-1"]); }
      themeChart(v, chart, painted);
      chart.timeScale().fitContent();
      v.setExport(() => tableExport(`desempenho_${period}`, months, cols), { manifests: [d.manifest] });
      v.status({ source: t("LEDGER + preços · CDI: BCB SGS 12", "LEDGER + prices · CDI: BCB SGS 12"), base: `TWR · ${period}`, badge: "fresh", badgeText: t("calculado", "computed") });
    } catch (e) {
      showError(v, e);
    }
  },
});

// ------------------------------------------------------------------ Statistics page

type Fmt = (x: number | null | undefined) => string;
const P1: Fmt = (x) => (x == null ? "—" : pct(x, 1));
const P2: Fmt = (x) => (x == null ? "—" : pct(x, 2));
const N2: Fmt = (x) => (x == null ? "—" : num(x, 2));
const D0: Fmt = (x) => (x == null ? "—" : num(x, 0));
const METRICS: [key: string, pt: string, en: string, f: Fmt][] = [
  ["total", "Retorno total", "Total return", P2], ["cagr", "CAGR", "CAGR", P2], ["vol", "Volatilidade a.a.", "Annual volatility", P1],
  ["sharpe", "Sharpe (sobre CDI)", "Sharpe (over CDI)", N2], ["sortino", "Sortino (sobre CDI)", "Sortino (over CDI)", N2],
  ["calmar", "Calmar", "Calmar", N2], ["omega", "Omega (0)", "Omega (0)", N2],
  ["max_drawdown", "Queda máxima", "Max drawdown", P2], ["avg_drawdown", "Queda média", "Average drawdown", P2],
  ["longest_drawdown_days", "Maior queda (dias)", "Longest drawdown (days)", D0],
  ["ulcer_index", "Ulcer index", "Ulcer index", N2], ["ulcer_performance", "Ulcer performance", "Ulcer performance", N2],
  ["var_95", "VaR 95% diário", "Daily VaR 95%", P2], ["cvar_95", "CVaR 95% diário", "Daily CVaR 95%", P2],
  ["skew", "Assimetria", "Skew", N2], ["kurtosis", "Curtose (excesso)", "Excess kurtosis", N2], ["tail_ratio", "Tail ratio", "Tail ratio", N2],
  ["best_day", "Melhor dia", "Best day", P2], ["worst_day", "Pior dia", "Worst day", P2],
  ["best_month", "Melhor mês", "Best month", P2], ["worst_month", "Pior mês", "Worst month", P2],
  ["best_year", "Melhor ano", "Best year", P2], ["worst_year", "Pior ano", "Worst year", P2],
  ["win_rate", "Dias positivos", "Winning days", P1], ["win_rate_month", "Meses positivos", "Winning months", P1],
  ["avg_win", "Ganho médio (dia)", "Average win (day)", P2], ["avg_loss", "Perda média (dia)", "Average loss (day)", P2],
  ["payoff", "Payoff", "Payoff", N2], ["profit_factor", "Profit factor", "Profit factor", N2], ["gain_to_pain", "Gain/pain", "Gain/pain", N2],
  ["recovery_factor", "Fator de recuperação", "Recovery factor", N2],
  ["beta", "Beta", "Beta", N2], ["alpha", "Alfa a.a.", "Alpha p.a.", P2], ["correlation", "Correlação", "Correlation", N2], ["r2", "R²", "R²", N2],
  ["tracking_error", "Tracking error", "Tracking error", P1], ["information_ratio", "Information ratio", "Information ratio", N2],
  ["up_capture", "Captura de alta", "Up capture", N2], ["down_capture", "Captura de baixa", "Down capture", N2],
];
const MONTHS = [["Jan", "Jan"], ["Fev", "Feb"], ["Mar", "Mar"], ["Abr", "Apr"], ["Mai", "May"], ["Jun", "Jun"], ["Jul", "Jul"], ["Ago", "Aug"],
  ["Set", "Sep"], ["Out", "Oct"], ["Nov", "Nov"], ["Dez", "Dec"]];

const NS = "http://www.w3.org/2000/svg";
function svgBox(W: number, H: number) {
  const s = document.createElementNS(NS, "svg");
  s.setAttribute("viewBox", `0 0 ${W} ${H}`);
  s.setAttribute("class", "pf-svg pf-svgc");
  const add = (tag: string, attrs: Record<string, string | number>, text?: string, parent: Element = s) => {
    const e = document.createElementNS(NS, tag);
    for (const [k, val] of Object.entries(attrs)) e.setAttribute(k, String(val));
    if (text != null) e.textContent = text;
    parent.append(e);
    return e;
  };
  return { s, add };
}

/** Daily return histogram: portfolio bars, benchmark outline, normal curve with the same mean and s.d. */
function histSvg(h: any, benchLabel: string): SVGSVGElement {
  const W = 640, H = 200, L = 30, R = 8, T = 8, B = 22;
  const { s, add } = svgBox(W, H);
  const e = h.edges as number[], c = h.counts as number[], cb = (h.bench ?? null) as number[] | null;
  if (!e.length) return s;
  const max = Math.max(1, ...c, ...(cb ?? []));
  const X = (x: number) => L + ((x - e[0]) / (e[e.length - 1] - e[0])) * (W - L - R);
  const Y = (n: number) => H - B - (n / max) * (H - T - B);
  c.forEach((n, i) => add("rect", { x: X(e[i]) + 0.5, y: Y(n), width: Math.max(1, X(e[i + 1]) - X(e[i]) - 1), height: H - B - Y(n), class: "pf-bar" }));
  if (cb) add("polyline", { points: cb.map((n, i) => `${X(e[i])},${Y(n)} ${X(e[i + 1])},${Y(n)}`).join(" "), class: "pf-bench" });
  if (h.sd > 0) {
    const bw = e[1] - e[0];
    const pts = [];
    for (let k = 0; k <= 80; k++) {
      const x = e[0] + ((e[e.length - 1] - e[0]) * k) / 80;
      pts.push(`${X(x)},${Y((h.n * bw * Math.exp(-0.5 * ((x - h.mean) / h.sd) ** 2)) / (h.sd * Math.sqrt(2 * Math.PI)))}`);
    }
    add("polyline", { points: pts.join(" "), class: "pf-normal" });
  }
  add("line", { x1: X(0), x2: X(0), y1: T, y2: H - B, class: "pf-zero" });
  for (const x of [e[0], e[0] / 2, 0, e[e.length - 1] / 2, e[e.length - 1]]) add("text", { x: X(x), y: H - 6, "text-anchor": "middle", class: "pf-ax" }, pct(x, 1));
  add("text", { x: W - R, y: T + 9, "text-anchor": "end", class: "pf-ax" }, `■ ${t("carteira", "portfolio")}${cb ? `  ▭ ${benchLabel}` : ""}  ~ normal`);
  return s;
}

/** Monte Carlo fan: 5–95 % and 25–75 % bands of the cumulative return, median line. */
function mcSvg(mc: any): SVGSVGElement {
  const W = 640, H = 220, L = 44, R = 8, T = 8, B = 22;
  const { s, add } = svgBox(W, H);
  const steps = mc.steps as number[];
  const lo = Math.min(0, ...mc.p05), hi = Math.max(0, ...mc.p95);
  const X = (k: number) => L + (k / mc.horizon) * (W - L - R);
  const Y = (x: number) => T + ((hi - x) / (hi - lo || 1)) * (H - T - B);
  const area = (a: number[], b: number[], cls: string) =>
    add("polygon", { points: [`${X(0)},${Y(0)}`, ...steps.map((k, i) => `${X(k)},${Y(b[i])}`), ...[...steps].reverse().map((k, i) => `${X(k)},${Y(a[steps.length - 1 - i])}`)].join(" "), class: cls });
  for (let k = 0; k <= 4; k++) {
    const y = lo + ((hi - lo) * k) / 4;
    add("line", { x1: L, x2: W - R, y1: Y(y), y2: Y(y), class: "pf-grid" });
    add("text", { x: L - 4, y: Y(y) + 3, "text-anchor": "end", class: "pf-ax" }, pct(y, 0));
  }
  area(mc.p05, mc.p95, "pf-band95");
  area(mc.p25, mc.p75, "pf-band50");
  add("polyline", { points: [`${X(0)},${Y(0)}`, ...steps.map((k, i) => `${X(k)},${Y(mc.p50[i])}`)].join(" "), class: "pf-median" });
  add("line", { x1: L, x2: W - R, y1: Y(0), y2: Y(0), class: "pf-zero" });
  for (const k of [0, Math.round(mc.horizon / 2), mc.horizon]) add("text", { x: X(k), y: H - 6, "text-anchor": "middle", class: "pf-ax" }, `${k}d`);
  return s;
}

/** A rolling-statistic chart card; `color` is a token name ("--series-1"). */
function rollingChart(v: View, title: string, height: number, dates: string[], series: { name: string; color: string; values: (number | null)[]; style?: number }[]) {
  const chartBox = el("div", { class: "chart-box" });
  const legend = el("span", { class: "pf-legend" }, ...series.map((x) => el("span", {}, swatch(x.color), x.name)));
  const area = el("div", { class: "pf-chart", style: { height: `${height}px` } }, el("div", { class: "chart-wrap" }, chartBox));
  const chart = makeChart(v, chartBox);
  const painted: [any, string][] = [];
  for (const x of series) {
    const s = chart.addSeries(LineSeries, { lineWidth: 2, lineStyle: x.style ?? 0, priceLineVisible: false, priceFormat: { type: "custom", formatter: (y: number) => num(y, 2), minMove: 0.01 } });
    s.setData(dates.flatMap((d, i) => (x.values[i] == null ? [] : [{ time: d as Time, value: x.values[i]! }])));
    painted.push([s, x.color]);
  }
  themeChart(v, chart, painted);
  chart.timeScale().fitContent();
  return card(title, legend, area);
}

function statsPage(v: View, period: string, bench: string | undefined, currency_mode: string): HTMLElement {
  const host = el("div", { class: "pf-page pf-stats" }, el("div", { class: "scr-note" }, t("Calculando estatísticas…", "Computing statistics…")));
  (async () => {
    try {
      const d: any = await apiContract("perf_stats.v1", `/api/perf/stats?${qs({ period, bench, currency_mode })}`, { signal: v.signal });
      if (d.empty || d.short) {
        host.replaceChildren(el("div", { class: "scr-note" }, t("Histórico curto demais para estatísticas.", "History too short for statistics.")));
        return;
      }
      const sp = d.summary.port, sb = d.summary.bench, sc = d.summary.cdi;
      const mRows = METRICS.filter(([k]) => sp[k] !== undefined || (sb && sb[k] !== undefined))
        .map(([k, pt, en, f]) => ({ k, name: t(pt, en), port: sp[k], bench: sb ? sb[k] : null, cdi: sc ? sc[k] : null, f }));
      const mCols: Col<any>[] = [
        { key: "name", label: t("Métrica", "Metric") },
        { key: "port", label: t("Carteira", "Portfolio"), num: true, fmt: (x, r) => r.f(x) },
        { key: "bench", label: d.bench_label, num: true, fmt: (x, r) => r.f(x) },
        { key: "cdi", label: "CDI", num: true, fmt: (x, r) => (["beta", "alpha", "correlation", "r2", "tracking_error", "information_ratio", "up_capture", "down_capture"].includes(r.k) ? "—" : r.f(x)) },
      ];
      const ddCols: Col<any>[] = [
        { key: "start", label: t("Pico", "Peak"), fmt: (x) => fmtDate(x) }, { key: "trough", label: t("Vale", "Trough"), fmt: (x) => fmtDate(x) },
        { key: "end", label: t("Recuperação", "Recovery"), fmt: (x) => (x ? fmtDate(x) : t("em curso", "ongoing")) },
        { key: "depth", label: t("Queda", "Depth"), num: true, fmt: (x) => pct(x, 2), cls: () => "down" },
        { key: "days", label: t("Dias", "Days"), num: true },
      ];
      const monRows = d.monthly.map((r: any) => ({ year: r.year, total: r.total, ...Object.fromEntries(r.months.map((x: number | null, i: number) => [`m${i}`, x])),
        bench: d.monthly_bench?.find((b: any) => b.year === r.year)?.total ?? null }));
      const monCols: Col<any>[] = [
        { key: "year", label: t("Ano", "Year") },
        ...MONTHS.map(([pt, en], i): Col<any> => ({ key: `m${i}`, label: t(pt, en), num: true, fmt: (x) => (x == null ? "" : num(x * 100, 1)), heat: true })),
        { key: "total", label: t("Ano", "Year"), num: true, fmt: (x) => signed(x, 1), heat: true },
        ...(d.monthly_bench?.length ? [{ key: "bench", label: d.bench_label, num: true, fmt: (x: number | null) => signed(x, 1) } as Col<any>] : []),
      ];
      const mc = d.montecarlo;
      const accent = "--series-2";
      const line = "--chart-line";
      const blue = "--series-1";
      const ro = d.rolling;
      const roB = d.rolling_bench;
      host.replaceChildren(
        el("div", { class: "pf-grid2" },
          card(t("Métricas", "Metrics"), null, table(mRows, mCols)),
          el("div", { class: "pf-col" },
            card(t("Piores quedas", "Worst drawdowns"), null, table(d.drawdowns, ddCols)),
            card(t(`Monte Carlo — próximos ${mc.horizon} pregões (${mc.sims} caminhos)`, `Monte Carlo — next ${mc.horizon} sessions (${mc.sims} paths)`), null,
              mc.error ? el("div", { class: "scr-note" }, mc.error) : el("div", {}, mcSvg(mc),
                el("table", { class: "grid pf-mc" },
                  el("thead", {}, el("tr", {}, el("th", {}, ""), ...["p01", "p05", "p25", "p50", "p75", "p95", "p99"].map((k) => el("th", {}, k.replace("p0", "p").replace("p", "")+"%")))),
                  el("tbody", {}, el("tr", {}, el("td", {}, t("Retorno final", "Final return")),
                    ...["p01", "p05", "p25", "p50", "p75", "p95", "p99"].map((k) => el("td", {}, signed(mc.terminal[k], 1)))))),
                el("div", { class: "scr-note" }, t(
                  `P(perda) = ${pct(mc.prob_loss, 0)}; queda máxima mediana ${pct(mc.max_drawdown.p50, 1)}, 5% pior ${pct(mc.max_drawdown.p05, 1)}. Faixas 5–95% e 25–75%, linha = mediana. Reamostragem i.i.d. dos retornos diários do período: ignora autocorrelação, regimes e mudanças na carteira — não é previsão.`,
                  `P(loss) = ${pct(mc.prob_loss, 0)}; median max drawdown ${pct(mc.max_drawdown.p50, 1)}, worst 5% ${pct(mc.max_drawdown.p05, 1)}. Bands 5–95% and 25–75%, line = median. I.i.d. bootstrap of the period's daily returns: ignores autocorrelation, regimes and portfolio changes — not a forecast.`)))))),
        card(t("Retornos mensais (%)", "Monthly returns (%)"), null, table([...monRows].reverse(), monCols)),
        rollingChart(v, t(`Sharpe móvel (${ro.window} pregões, rf = 0)`, `Rolling Sharpe (${ro.window} sessions, rf = 0)`), 180, ro.dates,
          [{ name: t("Carteira", "Portfolio"), color: line, values: ro.sharpe },
            ...(roB ? [{ name: d.bench_label, color: blue, values: roB.sharpe, style: 1 }] : [])]),
        rollingChart(v, t("Volatilidade móvel a.a.", "Rolling annual volatility"), 180, ro.dates,
          [{ name: t("Carteira", "Portfolio"), color: line, values: ro.vol.map((x: number | null) => (x == null ? null : x * 100)) },
            ...(roB ? [{ name: d.bench_label, color: blue, values: roB.vol.map((x: number | null) => (x == null ? null : x * 100)), style: 1 }] : [])]),
        ro.beta ? rollingChart(v, t(`Beta móvel vs ${d.bench_label}`, `Rolling beta vs ${d.bench_label}`), 160, ro.dates, [{ name: "β", color: accent, values: ro.beta }]) : "",
        card(t("Distribuição dos retornos diários", "Daily return distribution"), null, el("div", {}, histSvg(d.hist, d.bench_label)),
          el("div", { class: "scr-note" }, t(`Média ${pct(d.hist.mean, 3)}, desvio ${pct(d.hist.sd, 2)}, n = ${d.hist.n}; caudas além de 0,5%/99,5% somadas nas barras extremas.`,
            `Mean ${pct(d.hist.mean, 3)}, s.d. ${pct(d.hist.sd, 2)}, n = ${d.hist.n}; tails beyond 0.5%/99.5% folded into the end bars.`))),
        el("div", { class: "scr-note" }, ...d.notes.map((n: string) => `${n}. `),
          t("Definições do QuantStats: Sortino com desvio negativo sobre todos os períodos, VaR/CVaR históricos, captura sobre retornos compostos dos períodos de alta/baixa do benchmark.",
            "QuantStats definitions: Sortino with the downside deviation over all periods, historical VaR/CVaR, capture on the compounded returns of the benchmark's up/down periods.")));
    } catch (e) {
      if ((e as any)?.name === "AbortError") return;
      host.replaceChildren(el("div", { class: "scr-note down" }, String((e as any)?.message ?? e)));
    }
  })();
  return host;
}

const fmtDate = (x: string | null | undefined) => (x ? x.split("-").reverse().join("/") : "—");
