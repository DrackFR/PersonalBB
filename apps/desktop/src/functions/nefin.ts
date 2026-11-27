// NEFIN (worker: nefin.py + sources/nefin.py). NEFIN-USP's daily Brazilian risk factors — market (Rm − Rf), size
// (SMB), value (HML), momentum (WML), illiquidity (IML) and the risk-free rate: cumulative chart, statistics, rolling
// return / volatility, correlations, a period table (trailing periods and calendar years) and, for a security or the
// LEDGER portfolio (PORT), the daily regression on the factors (alpha, betas, t and Newey–West t, R², annualised alpha,
// contributions, rolling betas). The attribution "Fonte: NEFIN-USP" is shown on every view, as the data requires.
import "./nefin.css";
import { LineSeries, type ISeriesApi, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { looksLikeTicker, register, withMarket } from "../command";
import { date, num, pct, signClass, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { onThemeChange } from "../design/theme";
import { cssVar, makeChart } from "./charts";

const WINDOWS = ["1Y", "3Y", "5Y", "10Y", "MAX"];
const MODELS = ["CAPM", "FF3", "C4", "N5"];
const ROLLS = ["R63", "R126", "R252"];
const TWR = "TWR";
const PORT = "PORT";
// Token references: CSS takes them as they are (legend text, swatches), charts resolve them with rv() when they paint.
const COLORS: Record<string, string> = { MKT: "var(--series-2)", SMB: "var(--series-3)", HML: "var(--series-5)", WML: "var(--series-1)", IML: "var(--series-4)" };
const rv = (c: string) => (c.startsWith("var(") ? cssVar(c.slice(4, -1)) : c);
const MODEL_NAMES: Record<string, [string, string]> = {
  CAPM: ["CAPM (só mercado)", "CAPM (market only)"], FF3: ["3 fatores (MKT, SMB, HML)", "3 factors (MKT, SMB, HML)"],
  C4: ["4 fatores (+ WML)", "4 factors (+ WML)"], N5: ["5 fatores NEFIN (+ IML)", "5 NEFIN factors (+ IML)"],
};
const pctFmt = { type: "custom" as const, formatter: (x: number) => `${num(x, 1)}%`, minMove: 0.01 };
const signed = (x: number | null | undefined, d = 1) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const tStat = (x: number | null | undefined) => (x == null ? "—" : num(x, 2));
const sig = (x: number | null | undefined) => (x != null && Math.abs(x) >= 2 ? "up" : "");
const swatch = (f: string) => el("span", { style: { color: COLORS[f] ?? "inherit" } }, "■ ");
const kpi = (label: string, value: string, sub?: string, cls = "", title?: string) =>
  el("div", { class: "kpi", title }, el("div", { class: "kpi-l" }, label), el("div", { class: `kpi-v ${cls}` }, value),
     sub ? el("div", { class: "kpi-f" }, sub) : null);
const card = (head: string | Node, ...body: (Node | null)[]) => el("div", { class: "card nf-card" }, el("div", { class: "card-h" }, head), ...body);
const gap = () => el("span", { class: "nf-gap" });

interface Line { name: string; color: string; dates: string[]; values: (number | null)[]; dashed?: boolean; width?: number }
interface Block { wrap: HTMLElement; draw: () => void }
const numFmt = { type: "custom" as const, formatter: (x: number) => num(x, 2), minMove: 0.01 };

/** A line chart card body; `draw` runs after the element is in the panel (the chart sizes itself to it). Values are
 *  decimal returns shown in % unless `plain` (betas). */
function lineChart(v: View, height: number, lines: Line[], plain = false) {
  const box = el("div", { class: "chart-box" });
  const legend = el("div", { class: "chart-legend nf-legend" }, ...lines.map((s) => el("span", { style: { color: s.color } }, `■ ${s.name}`)));
  const wrap = el("div", { class: "nf-chart", style: { height: `${height}px` } }, el("div", { class: "chart-wrap" }, legend, box));
  const draw = (): ISeriesApi<"Line">[] => {
    const chart = makeChart(v, box);
    const out = lines.map((s) => {
      const series = chart.addSeries(LineSeries, { color: rv(s.color), lineWidth: (s.width ?? 2) as any, lineStyle: s.dashed ? 2 : 0,
                                                   priceLineVisible: false, priceFormat: plain ? numFmt : pctFmt });
      series.setData(s.dates.flatMap((d, i) => (s.values[i] == null ? [] : [{ time: d as Time, value: s.values[i]! * (plain ? 1 : 100) }])));
      return series;
    });
    chart.timeScale().fitContent();
    v.onDispose(onThemeChange(() => {
      chart.applyOptions({ layout: { background: { color: cssVar("--bg-panel") }, textColor: cssVar("--text-secondary") },
        grid: { vertLines: { color: cssVar("--chart-grid") }, horzLines: { color: cssVar("--chart-grid") } },
        rightPriceScale: { borderColor: cssVar("--border") }, timeScale: { borderColor: cssVar("--border") } });
      out.forEach((se, i) => se.applyOptions({ color: rv(lines[i].color) }));
    }));
    return out;
  };
  return { wrap, draw };
}

/** Subject (ticker with its market folded in, or PORT) and options from the tails. */
function parseTails(tails: string[]) {
  let subject: string | undefined;
  for (let i = 0; i < tails.length && !subject; i++) {
    const x = tails[i];
    if ([...WINDOWS, ...MODELS, ...ROLLS, TWR].includes(x)) continue;
    if (x === PORT) subject = PORT;
    else if (looksLikeTicker(x)) subject = withMarket(x, tails[i + 1])[0];
  }
  return {
    subject, window: tails.find((x) => WINDOWS.includes(x)) ?? "5Y", model: tails.find((x) => MODELS.includes(x)) ?? "N5",
    roll: tails.find((x) => ROLLS.includes(x)) ?? "R252", twr: tails.includes(TWR),
  };
}

function regressionCard(v: View, d: any, names: (f: string) => string): Block {
  const r = d.regression;
  const who = r.ticker === PORT ? t("Carteira (LEDGER)", "Portfolio (LEDGER)") : `${r.ticker}${r.name ? ` — ${r.name}` : ""}`;
  const head = `${t("Regressão diária", "Daily regression")} · ${who} · ${t(...MODEL_NAMES[r.model ?? "N5"])}`;
  const only = (...body: (Node | string)[]): Block => ({ wrap: card(head, el("div", { class: "nf-note" }, ...body)), draw: () => {} });
  if (r.error) return only(el("span", { class: "nf-err" }, r.error));
  if (r.empty) return only(r.basis === TWR ? t("O LEDGER não tem lançamentos.", "The LEDGER has no entries.")
    : t("Sem posições no LEDGER: lance compras para ver a exposição da carteira.", "No LEDGER holdings: add trades to see the portfolio's exposure."),
    " ", el("button", { class: "chip", onclick: () => v.run("LEDGER") }, "LEDGER"));
  if (r.reason) return only(t(r.reason.pt, r.reason.en));
  const coef = r.coef as any[];
  const alpha = coef.find((c) => c.factor === "ALPHA");
  const mkt = coef.find((c) => c.factor === "MKT");
  const cols: Col<any>[] = [
    { key: "factor", label: t("Fator", "Factor"), raw: (x) => x.factor,
      fmt: (x) => (x === "ALPHA" ? t("Alfa (a.a.)", "Alpha (p.a.)") : el("span", {}, swatch(x), names(x))) },
    { key: "beta", label: "Beta", num: true, cls: (x) => signClass(x), fmt: (x, row) => (row.factor === "ALPHA" ? signed(x, 2) : num(x, 2)),
      headTitle: t("Coeficiente; o alfa é diário × 252", "Coefficient; alpha is daily × 252") },
    { key: "t", label: "t", num: true, fmt: tStat, headTitle: t("t clássico (erros independentes)", "Classical t (independent errors)") },
    { key: "t_nw", label: "t (NW)", num: true, fmt: tStat, cls: sig,
      headTitle: t(`t com erros de Newey–West (${r.nw_lags} defasagens); |t| ≥ 2 ≈ significativo a 5%`, `t with Newey–West errors (${r.nw_lags} lags); |t| ≥ 2 ≈ significant at 5%`) },
    { key: "p", label: "p", num: true, fmt: (x) => (x == null ? "—" : x < 0.001 ? "<0,001" : num(x, 3)) },
    { key: "se", label: t("Erro-padrão", "Std. error"), num: true, fmt: (x, row) => (row.factor === "ALPHA" ? pct(x, 2) : num(x, 3)) },
    { key: "mean", label: t("Fator a.a.", "Factor p.a."), num: true, fmt: (x) => signed(x), headTitle: t("Média diária do fator × 252 no período", "Factor's daily mean × 252 over the period") },
    { key: "contrib", label: t("Contribuição a.a.", "Contribution p.a."), num: true, cls: (x) => signClass(x), fmt: (x) => signed(x, 2),
      headTitle: t("Beta × média anualizada do fator: quanto do excesso de retorno o fator explica", "Beta × the factor's annualised mean: how much of the excess return the factor explains") },
  ];
  const fit = lineChart(v, 220, [
    { name: t("Excesso sobre Rf (acumulado)", "Excess over Rf (cumulative)"), color: "var(--series-2)", dates: r.chart.dates, values: r.chart.actual },
    { name: t("Explicado pelos fatores (Σ β·fator)", "Explained by the factors (Σ β·factor)"), color: "var(--chart-line)", dates: r.chart.dates, values: r.chart.factors, dashed: true },
  ]);
  const pts = r.rolling.points as any[];
  const roll = pts.length ? lineChart(v, 200, (r.regressors as string[]).map((f) => ({
    name: f, color: COLORS[f], dates: pts.map((p) => p.date), values: pts.map((p) => p[f]) })), true) : null;
  const info: string[] = [];
  if (r.ticker === PORT && r.weights) info.push(t("Pesos de hoje, constantes: ", "Today's weights, held constant: ") +
    Object.entries(r.weights as Record<string, number>).map(([k, w]) => `${k} ${pct(w, 0)}`).join(", "));
  if (r.ticker === PORT && r.mode) info.push(t(`Retorno realizado (TWR, modo ${r.mode}).`, `Realised return (TWR, ${r.mode} mode).`));
  if (r.sources?.length) info.push(`${t("Preços", "Prices")}: ${r.sources.join(" + ")}`);
  if (r.excluded?.length) info.push(`${t("Fora (outra moeda)", "Left out (other currency)")}: ${r.excluded.join(", ")}`);
  if (r.errors && Object.keys(r.errors).length) info.push(`${t("Sem histórico", "No history")}: ${Object.keys(r.errors).join(", ")}`);
  info.push(...(r.notes ?? []));
  const wrap = card(head,
    el("div", { class: "kpis sm nf-kpis" },
      kpi(t("Alfa a.a.", "Alpha p.a."), signed(alpha?.beta, 2), `t (NW) ${tStat(alpha?.t_nw)}`, signClass(alpha?.beta)),
      mkt ? kpi(t("Beta de mercado", "Market beta"), num(mkt.beta, 2), `t (NW) ${tStat(mkt.t_nw)}`) : null,
      kpi("R²", num(r.r2, 2), `${t("ajustado", "adjusted")} ${num(r.r2_adj, 2)}`),
      kpi(t("Excesso a.a.", "Excess p.a."), signed(r.ann_excess), `${t("vol.", "vol")} ${pct(r.vol, 1)}`, signClass(r.ann_excess)),
      kpi(t("Vol. residual a.a.", "Residual vol p.a."), pct(r.resid_vol, 1)),
      kpi(t("Dias", "Days"), num(r.n, 0), `${date(r.since)} → ${date(r.until)}`)),
    table(coef, cols),
    fit.wrap,
    roll ? el("div", { class: "sect nf-sub" }, t(`Betas móveis (${r.rolling.days} pregões, a cada 21)`, `Rolling betas (${r.rolling.days} sessions, every 21)`)) : null,
    roll?.wrap ?? null,
    info.length ? el("div", { class: "nf-note" }, info.join(" · ")) : null);
  return { wrap, draw: () => { fit.draw(); roll?.draw(); } };
}

function rollingCard(v: View, d: any, names: (f: string) => string): Block {
  const ro = d.rolling;
  if (!ro.dates.length) return { wrap: card(t("Janela móvel", "Rolling window"), el("div", { class: "nf-note" }, t("Período menor que a janela móvel.", "Period shorter than the rolling window."))), draw: () => {} };
  const lines = (key: "ret" | "vol") => (d.factors as string[]).map((f) => ({ name: names(f), color: COLORS[f], dates: ro.dates, values: ro[key][f] }));
  const chart = lineChart(v, 220, [...lines("ret"), ...lines("vol").map((l) => ({ ...l, dashed: true }))]);
  let series: ISeriesApi<"Line">[] = [];
  const n = d.factors.length;
  const retBtn = el("button", { class: "chip on", onclick: () => show(false) }, t(`Retorno em ${ro.days} pregões`, `${ro.days}-session return`));
  const volBtn = el("button", { class: "chip", onclick: () => show(true) }, t("Volatilidade a.a.", "Volatility p.a."));
  // One chart holds both views (returns solid, volatility dashed); the chips switch which half is visible.
  function show(vol: boolean) {
    series.forEach((s, i) => s.applyOptions({ visible: vol ? i >= n : i < n }));
    retBtn.classList.toggle("on", !vol);
    volBtn.classList.toggle("on", vol);
  }
  return { wrap: card(el("span", { class: "nf-hrow" }, t("Janela móvel", "Rolling window"), gap(), retBtn, volBtn), chart.wrap),
           draw: () => { series = chart.draw(); show(false); } };
}

register({
  name: "NEFIN",
  title: ["Fatores NEFIN-USP", "NEFIN-USP factors"],
  usage: "NEFIN [TICKER|PORT] [1Y|3Y|5Y|10Y|MAX] [CAPM|FF3|C4|N5] [R63|R126|R252] [TWR]",
  examples: ["NEFIN", "NEFIN PETR4", "NEFIN PORT", "NEFIN VALE3 10Y FF3"],
  help: [
    "Fatores de risco diários do NEFIN-USP (FEA-USP) para ações da B3: mercado (Rm − Rf), tamanho SMB (pequenas − grandes), valor HML (book-to-market alto − baixo), momento WML (vencedores − perdedores), iliquidez IML (ilíquidas − líquidas) e a taxa livre de risco diária. Mostra o acumulado, média e volatilidade anualizadas (× 252, × √252), Sharpe, t, queda máxima, retorno e volatilidade em janela móvel (R63/R126/R252), correlações e a tabela de períodos (1M…10A e anos-calendário, sempre o arquivo inteiro). Com um ticker (ou PORT = carteira do LEDGER) faz a regressão diária do excesso de retorno sobre Rf nos fatores — CAPM, FF3 (+SMB, HML), C4 (+WML) ou N5 (os cinco, padrão): alfa anualizado, betas, t clássico e de Newey–West, R², contribuição de cada fator e betas móveis. PORT usa os pesos de hoje, constantes (a carteira atual projetada no passado); TWR usa o retorno realizado do LEDGER (como no PERF). Janela padrão 5Y. Dados: NEFIN-USP (nefin.com.br), atualizados no máximo semanalmente — Fonte: NEFIN-USP.",
    "NEFIN-USP (FEA-USP) daily risk factors for B3 stocks: market (Rm − Rf), size SMB (small − big), value HML (high − low book-to-market), momentum WML (winners − losers), illiquidity IML (illiquid − liquid) and the daily risk-free rate. Shows the cumulative growth, annualised mean and volatility (× 252, × √252), Sharpe, t, max drawdown, rolling return and volatility (R63/R126/R252), correlations and the period table (1M…10Y and calendar years, always the whole file). With a ticker (or PORT = the LEDGER portfolio) it runs the daily regression of the excess return over Rf on the factors — CAPM, FF3 (+SMB, HML), C4 (+WML) or N5 (all five, default): annualised alpha, betas, classical and Newey–West t, R², each factor's contribution and rolling betas. PORT uses today's weights held constant (the current portfolio back-cast); TWR uses the LEDGER's realised return (as PERF does). Default window 5Y. Data: NEFIN-USP (nefin.com.br), updated at most weekly — Source: NEFIN-USP.",
  ],
  async render(v) {
    const o = parseTails(v.ctx.tails);
    const go = (p: Partial<typeof o>) => {
      const n = { ...o, ...p };
      v.retail([...(n.subject ? [n.subject] : []), ...(n.window === "5Y" ? [] : [n.window]), ...(n.subject && n.model !== "N5" ? [n.model] : []),
                ...(n.roll === "R252" ? [] : [n.roll]), ...(n.subject === PORT && n.twr ? [TWR] : [])]);
    };
    const input = el("input", { class: "nf-in", placeholder: t("ticker ou PORT", "ticker or PORT"), value: o.subject ?? "",
                                title: t("Ativo para a regressão nos fatores (Enter)", "Security for the factor regression (Enter)") }) as HTMLInputElement;
    input.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      const [x, mkt] = input.value.trim().toUpperCase().split(/\s+/);
      go({ subject: !x ? undefined : x === PORT ? PORT : withMarket(x, mkt)[0] });
    });
    v.tool.replaceChildren(
      ...WINDOWS.map((w) => el("button", { class: `chip ${w === o.window ? "on" : ""}`, onclick: () => go({ window: w }) }, w)),
      gap(),
      el("span", { class: "cap nf-tool-lbl" }, t("móvel", "rolling")),
      ...ROLLS.map((r) => el("button", { class: `chip ${r === o.roll ? "on" : ""}`, onclick: () => go({ roll: r }),
                                         title: t(`Janela móvel de ${r.slice(1)} pregões`, `${r.slice(1)}-session rolling window`) }, r.slice(1))),
      gap(), input,
      el("button", { class: `chip ${o.subject === PORT ? "on" : ""}`, onclick: () => go({ subject: PORT }), title: t("Carteira do LEDGER", "LEDGER portfolio") }, "PORT"),
      ...(o.subject ? [
        el("button", { class: "chip", onclick: () => go({ subject: undefined }), title: t("Só os fatores", "Factors only") }, "×"),
        gap(),
        ...MODELS.map((m) => el("button", { class: `chip ${m === o.model ? "on" : ""}`, onclick: () => go({ model: m }), title: t(...MODEL_NAMES[m]) }, m))] : []),
      ...(o.subject === PORT ? [gap(),
        el("button", { class: `chip ${o.twr ? "" : "on"}`, onclick: () => go({ twr: false }),
                       title: t("Posições de hoje com os pesos de hoje, projetadas no passado", "Today's holdings at today's weights, back-cast") }, t("Pesos atuais", "Current weights")),
        el("button", { class: `chip ${o.twr ? "on" : ""}`, onclick: () => go({ twr: true }),
                       title: t("Retorno realizado do LEDGER (TWR, como no PERF)", "The LEDGER's realised return (TWR, as in PERF)") }, t("TWR realizado", "Realised TWR"))] : []),
      el("button", { class: "chip", onclick: () => v.run("FAMA") }, "FAMA"),
      el("button", { class: "chip", onclick: () => v.run("FRSK BR") }, "FRSK"));
    loading(v, o.subject ? t(`NEFIN-USP e o histórico de ${o.subject}`, `NEFIN-USP and ${o.subject}'s history`) : "NEFIN-USP");
    let d: any;
    try {
      d = await api(`/api/nefin?${qs({ window: o.window, roll: o.roll.slice(1), ticker: o.subject, model: o.subject ? o.model : undefined,
                                        basis: o.subject === PORT && o.twr ? TWR : undefined })}`, { signal: v.signal });
    } catch (e) {
      return showError(v, e);
    }
    const names = (f: string) => (d.names[f] ? t(d.names[f].pt, d.names[f].en) : f);
    const stats = d.stats as any[];
    const cum = lineChart(v, 280, (d.factors as string[]).map((f) => ({ name: f, color: COLORS[f], dates: d.chart.dates, values: d.chart.cum[f], width: f === "MKT" ? 2 : 1.5 })));
    const statCols: Col<any>[] = [
      { key: "id", label: t("Fator", "Factor"), raw: (r) => r.id, fmt: (x) => el("span", {}, swatch(x), names(x)) },
      { key: "ann_mean", label: t("Média a.a.", "Mean p.a."), num: true, heat: true, fmt: (x) => signed(x), headTitle: t("Média diária × 252", "Daily mean × 252") },
      { key: "cagr", label: "CAGR", num: true, cls: (x) => signClass(x), fmt: (x) => signed(x) },
      { key: "vol", label: t("Vol. a.a.", "Vol p.a."), num: true, fmt: (x) => pct(x, 1) },
      { key: "sharpe", label: "Sharpe", num: true, fmt: (x) => num(x, 2) },
      { key: "t", label: "t", num: true, fmt: tStat, cls: sig, headTitle: t("Média ÷ erro-padrão (dias independentes)", "Mean ÷ standard error (independent days)") },
      { key: "hit", label: t("Dias > 0", "Days > 0"), num: true, fmt: (x) => pct(x, 0) },
      { key: "cum", label: t("Acumulado", "Cumulative"), num: true, cls: (x) => signClass(x), fmt: (x) => signed(x, 0) },
      { key: "max_dd", label: t("Queda máx.", "Max DD"), num: true, fmt: (x) => pct(x, 0), cls: () => "down" },
      { key: "best", label: t("Melhor dia", "Best day"), num: true, fmt: (x) => signed(x, 2) },
      { key: "worst", label: t("Pior dia", "Worst day"), num: true, fmt: (x) => signed(x, 2) },
      { key: "n", label: t("Dias", "Days"), num: true },
    ];
    const series = [...d.factors, "RF"] as string[];
    const factorCols = series.map((f): Col<any> => ({ key: f, label: f === "RF" ? "Rf" : f, num: true, heat: f !== "RF", fmt: (x) => signed(x) }));
    const trailCols: Col<any>[] = [
      { key: "id", label: t("Período", "Period"), raw: (r) => r.id,
        fmt: (x, r) => el("span", { title: `${t("desde", "since")} ${date(r.from)} · ${r.days} ${t("pregões", "sessions")}` },
                          x === "MAX" ? t("Desde o início", "Since inception") : x.replace("A", t("A", "Y")), r.ann ? el("span", { class: "nf-ann" }, t(" a.a.", " p.a.")) : null) },
      ...factorCols];
    const yearCols: Col<any>[] = [
      { key: "year", label: t("Ano", "Year"), fmt: (x, r) => (r.partial ? el("span", { title: t("Ano incompleto no arquivo", "Year not complete in the file") }, `${x}*`) : x) },
      ...factorCols, { key: "days", label: t("Pregões", "Sessions"), num: true }];
    const corrRows = d.factors.map((f: string, i: number) => ({ id: f, ...Object.fromEntries(d.factors.map((g: string, j: number) => [g, d.corr[i][j]])) }));
    const corrCols: Col<any>[] = [{ key: "id", label: "", fmt: (x) => el("span", {}, swatch(x), x) },
      ...d.factors.map((g: string): Col<any> => ({ key: g, label: g, num: true, heat: true, fmt: (x) => num(x, 2) }))];
    const reg = d.regression ? regressionCard(v, d, names) : null;
    const rolling = rollingCard(v, d, names);
    const attribution = el("div", { class: "nf-attr" }, d.attribution, d.fixture ? null : [" · ",
      el("a", { href: "https://nefin.com.br", target: "_blank", rel: "noopener noreferrer" }, "nefin.com.br")],
      d.meta.fetched_at ? ` · ${t("dados até", "data to")} ${date(d.until)}` : "");
    fill(v.body, el("div", { class: "nf-root" },
      el("div", { class: "kpis sm nf-kpis" },
        kpi(t("Período", "Period"), `${date(d.since)} → ${date(d.until)}`, `${num(d.days, 0)} ${t("pregões", "sessions")} · ${d.window}`),
        ...stats.map((s) => kpi(s.id, signed(s.ann_mean), `Sharpe ${num(s.sharpe, 2)} · t ${tStat(s.t)}`, signClass(s.ann_mean), names(s.id))),
        kpi(t("Rf a.a.", "Rf p.a."), pct(d.rf.ann, 2), `${t("acumulado", "cumulative")} ${pct(d.rf.cum, 0)}`)),
      card(t("Acumulado (crescimento de 1, em %)", "Cumulative (growth of 1, in %)"), cum.wrap),
      reg?.wrap ?? null,
      card(t("Estatísticas no período", "Statistics over the period"), table(stats, statCols)),
      rolling.wrap,
      card(t("Tabela de períodos (até a última data do arquivo)", "Period table (to the file's last date)"),
        table(d.trailing, trailCols), el("div", { class: "sect nf-sub" }, t("Anos-calendário (* = incompleto)", "Calendar years (* = incomplete)")),
        table(d.years, yearCols)),
      card(t("Correlações diárias", "Daily correlations"), table(corrRows, corrCols)),
      ...(d.limits as any[]).map((n) => el("div", { class: "nf-note" }, t(n.pt, n.en))),
      attribution));
    cum.draw();
    reg?.draw();
    rolling.draw();
    v.setExport(() => {
      const ex = tableExport(`nefin_anos${d.fixture ? "_fixture" : ""}`, d.years, yearCols);
      ex.rows.push([d.attribution]);
      return ex;
    });
    v.status({ source: d.fixture ? "FIXTURE" : "NEFIN-USP", event: d.until, ingested: d.meta.fetched_at,
               base: `${d.window}${d.regression ? ` · ${d.regression.ticker} ${d.regression.model ?? ""}` : ""}`,
               ...sourceBadge(d.meta.source, d.meta.fetched_at, 60 * 24 * 2, d.meta.stale) });
  },
});
