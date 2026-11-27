import "./posfactor.css";
import { LineSeries, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { bilingual, date, num, pct, t } from "../format";
import { el, emptyState, fill, loading, table, tableExport, type Col } from "../ui";
import { cssVar, makeChart } from "./charts";
import { themedChart, tokenSeries } from "./seriespaint";

interface Coef { factor: string; beta: number | null; se: number | null; t: number | null }
interface Point { date: string; coefficients: Coef[] }
interface Panel { dates: number; observations: number; coefficients: Coef[] }
interface Risk {
  empty?: boolean; currency: string; observations: number; from: string; to: string; r2: number | null;
  coefficients: Coef[]; rolling: Point[]; rolling_sessions: number;
  variance: { total: number; systematic: number; idiosyncratic: number };
  volatility: number; contributions: { factor: string; variance: number; share: number | null }[];
  coverage: { min: number; mean: number; eligible_days: number };
  panel?: { pooled?: Panel; fama_macbeth?: Panel }; panel_error?: string;
  excluded: string[]; errors?: Record<string, string>; notes?: string[];
  sources: { source: string; stale?: boolean }[];
}

const MARKETS = ["BOTH", "BR", "US"];
const WINDOWS = ["1Y", "2Y", "3Y", "5Y"];
const ROLLS = ["R63", "R126", "R252"];

register({
  name: "FRSK",
  title: ["Risco fatorial da carteira", "Portfolio factor risk"],
  needs: ["analysis"],
  tails: [...MARKETS, ...WINDOWS, ...ROLLS, "PANEL"],
  usage: "FRSK [BOTH|BR|US] [1Y|2Y|3Y|5Y] [R63|R126|R252] [PANEL]",
  examples: ["FRSK", "FRSK US R63", "FRSK BR PANEL"],
  help: [
    "Betas e estatísticas t robustas da carteira atual do LEDGER. NEFIN para B3, Fama–French 5F + momento para EUA e PTAX no modelo conjunto em BRL. PANEL estima cargas comuns e prêmios Fama–MacBeth quando há ativos e pregões suficientes.",
    "Robust betas and t-statistics for current LEDGER holdings. NEFIN for B3, Fama–French 5F plus momentum for the US and PTAX for the joint BRL model. PANEL estimates pooled loadings and Fama–MacBeth premia when the cross-section and history are sufficient.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const market = MARKETS.find((x) => tails.includes(x)) ?? "BOTH";
    const window = WINDOWS.find((x) => tails.includes(x)) ?? "3Y";
    const roll = ROLLS.find((x) => tails.includes(x)) ?? "R126";
    const panel = tails.includes("PANEL");
    const go = (m = market, w = window, r = roll, p = panel) => v.retail([m, w, r, ...(p ? ["PANEL"] : [])]);
    const chip = (label: string, active: boolean, onclick: () => void) =>
      el("button", { class: `chip ${active ? "on" : ""}`, onclick, "aria-pressed": String(active) }, label);
    v.tool.replaceChildren(
      ...MARKETS.map((m) => chip(m === "BOTH" ? "BR + US" : m, m === market, () => go(m))),
      ...WINDOWS.map((w) => chip(w, w === window, () => go(market, w))),
      ...ROLLS.map((r) => chip(r, r === roll, () => go(market, window, r))),
      chip("PANEL", panel, () => go(market, window, roll, !panel)),
      el("button", { class: "btn sm", onclick: () => v.run("EXPO") }, "EXPO"));
    loading(v, "LEDGER · NEFIN · Kenneth R. French");
    const d = await api<Risk>(`/api/factor-risk?${qs({ market, window, roll: roll.slice(1), panel: panel ? 1 : undefined })}`,
      { signal: v.signal, timeoutMs: 90_000 });
    if (d.empty) {
      emptyState(v, "Sem posições elegíveis com histórico no mercado selecionado.",
        "No eligible positions with history in the selected market.", ["LEDGER"]);
      if (d.excluded.length || Object.keys(d.errors ?? {}).length) {
        v.body.append(el("div", { class: "note" }, [...d.excluded, ...Object.keys(d.errors ?? {})].join(", ")));
      }
      return;
    }

    const coefficients: Col<Coef>[] = [
      { key: "factor", label: t("Fator", "Factor") },
      { key: "beta", label: "β", num: true, fmt: (x) => num(x, 4) },
      { key: "se", label: t("Erro-padrão", "Std. error"), num: true, fmt: (x) => num(x, 4) },
      { key: "t", label: "t", num: true, fmt: (x) => num(x, 2) },
    ];
    const share = (part: number) => d.variance.total > 0 ? part / d.variance.total : null;
    const decomposition = [
      { factor: t("Sistemático", "Systematic"), variance: d.variance.systematic, share: share(d.variance.systematic) },
      ...d.contributions,
      { factor: t("Idiossincrático", "Idiosyncratic"), variance: d.variance.idiosyncratic, share: share(d.variance.idiosyncratic) },
    ];
    const riskCols: Col<(typeof decomposition)[number]>[] = [
      { key: "factor", label: t("Componente", "Component") },
      { key: "variance", label: t("Variância anual", "Annual variance"), num: true, fmt: (x) => num(x, 6) },
      { key: "share", label: t("% da variância", "% of variance"), num: true, fmt: (x) => pct(x, 2) },
    ];
    const factor = el("select", { class: "field", "aria-label": t("Fator", "Factor") },
      d.contributions.map((x) => el("option", { value: x.factor }, x.factor))) as HTMLSelectElement;
    const metric = el("select", { class: "field", "aria-label": t("Métrica", "Metric") },
      el("option", { value: "beta" }, "β"), el("option", { value: "t" }, "t")) as HTMLSelectElement;
    const chartBox = el("div", { class: "posfactor-chart" });
    const rollRows = el("div");
    const panelBlock = panel ? [
      el("div", { class: "sect" }, t("Regressão agrupada · Driscoll–Kraay", "Pooled regression · Driscoll–Kraay")),
      d.panel?.pooled ? table(d.panel.pooled.coefficients, coefficients) : el("div", { class: "note" },
        t("Histórico insuficiente para o painel.", "Insufficient history for the panel.")),
      el("div", { class: "sect" }, t("Fama–MacBeth · prêmios diários, erros HAC", "Fama–MacBeth · daily premia, HAC errors")),
      d.panel?.fama_macbeth ? table(d.panel.fama_macbeth.coefficients, coefficients.map((c) => c.key === "beta"
        ? { ...c, label: t("Prêmio (bps/dia)", "Premium (bps/day)"), fmt: (x) => x == null ? "—" : num(x * 10000, 2) }
        : c.key === "se" ? { ...c, label: t("Erro-padrão (bps)", "Std. error (bps)"),
          fmt: (x) => x == null ? "—" : num(x * 10000, 2) } : c))
        : el("div", { class: "note" }, t("Amostra transversal insuficiente.", "Insufficient cross-sectional sample.")),
      d.panel_error ? el("div", { class: "note" }, bilingual(d.panel_error)) : null,
    ] : [];
    fill(v.body, el("div", { class: "pf-page" },
      el("div", { class: "chips" },
        el("span", { class: "chip" }, `${d.observations}/${d.coverage.eligible_days} ${t("pregões", "sessions")}`),
        el("span", { class: "chip" }, `R² ${pct(d.r2, 1)}`),
        el("span", { class: "chip" }, `${t("Vol. anual", "Annual vol.")} ${pct(d.volatility, 1)}`),
        el("span", { class: "chip" }, `${t("Cobertura média", "Mean weight coverage")} ${pct(d.coverage.mean, 1)}`)),
      el("div", { class: "sect" }, t("Decomposição do risco", "Risk decomposition")),
      table(decomposition, riskCols),
      el("div", { class: "sect" }, t("Cargas fatoriais · erros HAC", "Factor loadings · HAC errors")),
      table(d.coefficients, coefficients),
      el("div", { class: "sect" }, t(`Janela móvel · ${d.rolling_sessions} pregões`, `Rolling window · ${d.rolling_sessions} sessions`),
        d.rolling.length ? el("span", { class: "chips" }, factor, metric) : null),
      ...(d.rolling.length ? [chartBox, rollRows] : [el("div", { class: "note" },
        t("Histórico insuficiente para a janela móvel.", "Insufficient history for the rolling window."))]),
      ...panelBlock,
      el("div", { class: "note" }, t(
        "Excesso de retorno das posições compradas atuais com pesos constantes e cobertura diária de pelo menos 80% do valor precificado.",
        "Excess return of current long positions at constant weights with daily coverage of at least 80% of priced holdings.")),
      d.excluded.length ? el("div", { class: "note" }, `${t("Fora do modelo", "Outside model")} · ${d.excluded.join(", ")}`) : null,
      ...Object.entries(d.errors ?? {}).map(([ticker, error]) => el("div", { class: "note" }, `${ticker} · ${bilingual(error)}`))));
    if (d.rolling.length) {
      const chart = themedChart(v, makeChart(v, chartBox));
      const line = tokenSeries(v, chart.addSeries(LineSeries, { color: cssVar("--series-1"), lineWidth: 2 }), "--series-1");
      const draw = () => {
        const key = metric.value === "t" ? "t" : "beta";
        const rows = d.rolling.flatMap((r) => {
          const coef = r.coefficients.find((c) => c.factor === factor.value);
          return coef ? [{ date: r.date, ...coef }] : [];
        });
        line.setData(rows.map((r) => r[key] == null ? { time: r.date as Time } : { time: r.date as Time, value: r[key]! }));
        chart.timeScale().fitContent();
        rollRows.replaceChildren(table(rows.slice().reverse().slice(0, 15), [
          { key: "date", label: t("Data", "Date"), fmt: date }, ...coefficients,
        ]));
      };
      factor.addEventListener("change", draw);
      metric.addEventListener("change", draw);
      draw();
    }
    v.subtitle(`${market} · ${d.currency} · ${window}`);
    v.status({ source: [...new Set(d.sources.map((s) => s.source))].join(" · "), event: d.to,
      base: `${date(d.from)} – ${date(d.to)}`, badge: d.sources.some((s) => s.stale) ? "stale" : "fresh" });
    v.setExport(() => tableExport(`frsk_${market}_${window}`, decomposition, riskCols));
  },
});
