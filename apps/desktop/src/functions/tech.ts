// TECH: the usual indicators of one security on 15-minute, hourly, daily and weekly bars side by side, each with a
// mechanical buy / sell / neutral reading (worker: techsummary.py, rules in its docstring), and shortcuts to the chart.
import "./altdata.css";
import { api } from "../api";
import { register } from "../command";
import { date, num, pct, signClass, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { card, note } from "./altdata";

interface Reading { value: number | null; signal: "buy" | "sell" | "neutral" | null }
interface Frame {
  key: string; pt: string; en: string; date: string | null; source: string | null; reason: string | null; last: number | null; bars: number;
  values: Record<string, Reading>; groups: Record<string, { buy: number; sell: number; neutral: number }>;
}

const WORD: Record<string, [pt: string, en: string]> = { buy: ["compra", "buy"], sell: ["venda", "sell"], neutral: ["neutro", "neutral"] };
const PLAIN = new Set(["rsi", "stoch", "cci", "willr", "adx"]);

const value = (id: string, x: number | null) =>
  (x === null || x === undefined ? "—" : id === "atr" ? pct(x, 2) : PLAIN.has(id) ? num(x, 1) : num(x, Math.abs(x) < 10 ? 3 : 2));

function cell(id: string, r: Reading | undefined) {
  if (!r || r.value === null) return el("span", {}, "—");
  const tone = r.signal === "buy" ? signClass(1) : r.signal === "sell" ? signClass(-1) : "";
  return el("span", {}, el("i", {}, value(id, r.value)), r.signal ? el("b", { class: tone }, ` ${t(...WORD[r.signal]!)}`) : "");
}

const tally = (g: { buy: number; sell: number; neutral: number } | undefined) =>
  (g ? `${g.buy} ${t("compra", "buy")} · ${g.sell} ${t("venda", "sell")} · ${g.neutral} ${t("neutro", "neutral")}` : "—");

async function tech(v: View) {
  const ticker = v.ctx.security!;
  loading(v, t("barras intradiárias e diárias", "intraday and daily bars"));
  try {
    const d = await api<any>(`/api/techsummary/${encodeURIComponent(ticker)}`, { signal: v.signal, timeoutMs: 120_000 });
    const frames = d.frames as Frame[];
    const rows = (d.indicators as { id: string; pt: string; en: string; group: string }[]).map((x) => ({
      id: x.id, name: t(x.pt, x.en), ...Object.fromEntries(frames.map((f) => [f.key, f.values[x.id]?.value ?? null])),
    }));
    const cols: Col<any>[] = [
      { key: "name", label: t("Indicador", "Indicator") },
      ...frames.map((f) => ({ key: f.key, label: t(f.pt, f.en), num: true, fmt: (_x: unknown, r: any) => cell(r.id, f.values[r.id]) })),
    ];
    const summary = frames.map((f) => ({ frame: t(f.pt, f.en), last: f.last, date: f.date, bars: f.bars,
      ma: tally(f.groups.ma), osc: tally(f.groups.osc) }));
    const go = (cmd: string, label: string) => el("button", { type: "button", class: "chip", onclick: () => v.run(`${ticker} ${cmd}`) }, label);
    fill(v.body, el("div", { class: "alt-root" },
      card(t("Resumo por tempo gráfico", "Summary by timeframe"), table(summary, [
        { key: "frame", label: t("Tempo", "Timeframe") },
        { key: "last", label: t("Último", "Last"), num: true, fmt: (x: number | null) => (x === null ? "—" : num(x, 2)) },
        { key: "ma", label: t("Tendência (médias, MACD, ADX)", "Trend (averages, MACD, ADX)") },
        { key: "osc", label: t("Osciladores", "Oscillators") },
        { key: "date", label: t("Última barra", "Last bar"), fmt: (x: string | null) => (x ? date(x) : "—") },
        { key: "bars", label: t("Barras", "Bars"), num: true },
      ], { fit: true, kit: false })),
      card(t("Indicadores", "Indicators"), table(rows, cols, { fit: true, kit: false })),
      el("div", { class: "alt-hrow" }, go("CHART 5MIN VWAP RSI", t("Gráfico 5 min", "5-minute chart")),
        go("CHART 15MIN BB MACD", t("Gráfico 15 min", "15-minute chart")), go("CHART DAILY MA RSI STOCH ADX", t("Gráfico diário", "Daily chart")),
        go("CHART MTF", t("Vários tempos (MTF)", "Multi-timeframe (MTF)")),
        el("button", { type: "button", class: "chip", onclick: () => v.run("STDY") }, t("Estudos explicados (STDY)", "Studies explained (STDY)"))),
      ...frames.filter((f) => f.reason).map((f) => note(`${t(f.pt, f.en)}: ${f.reason}`)),
      ...(d.errors as string[]).map((e) => note(e, "alt-err")),
      note(t("Leituras mecânicas de regras de livro, calculadas aqui (itálico); não são recomendação. Médias, MACD e ADX seguem a tendência; osciladores são lidos ao contrário (sobrevendido = compra). Barras intradiárias atrasadas.",
        "Mechanical textbook readings computed here (italic), not advice. Averages, MACD and ADX follow the trend; oscillators read the other way (oversold = buy). Intraday bars are delayed.")),
      note([...new Set(frames.map((f) => f.source).filter(Boolean))].join(" · "))));
    v.setExport(() => tableExport(`TECH_${ticker}`, rows, cols));
    v.status({ source: [...new Set(frames.map((f) => f.source).filter(Boolean))].join(" · "), base: frames[2]?.date ?? "" });
  } catch (e) {
    showError(v, e);
  }
}

register({
  name: "TECH",
  title: ["Painel de indicadores técnicos", "Technical indicator dashboard"],
  usage: "<TICKER> TECH",
  needsSecurity: true,
  examples: ["PETR4 TECH", "AAPL US TECH", "WIN1 TECH"],
  help: [
    "Os indicadores mais usados (médias, MACD, SuperTrend, ADX, IFR, estocástico, CCI, Williams %R, Bollinger, ATR) do mesmo ativo em 15 minutos, 1 hora, diário e semanal, cada um com a leitura mecânica compra / venda / neutro e o placar por tempo gráfico. Ativos sem negócios intradiários (CDI, IPCA, a maioria das taxas) mostram diário e semanal. Os botões abrem o gráfico com os estudos; STDY explica cada estudo.",
    "The common indicators (moving averages, MACD, SuperTrend, ADX, RSI, stochastic, CCI, Williams %R, Bollinger, ATR) of one security on 15-minute, hourly, daily and weekly bars, each with a mechanical buy / sell / neutral reading and a tally per timeframe. Series without intraday trading (CDI, IPCA, most rates) show daily and weekly. The buttons open the chart with the studies; STDY explains each study.",
  ],
  render: (v) => tech(v),
});
