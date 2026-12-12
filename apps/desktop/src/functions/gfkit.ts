// Shared pieces of the field-chart screens (GFLD, GR, GRET, MGR; worker gfields.py): the field list, formatting, the
// chart of one series with its mean and ±1/±2σ lines, and the statistics strip. A helper: it registers nothing.
import { LineSeries, type IChartApi, type ISeriesApi, type Time } from "lightweight-charts";
import { cssVar } from "../design/theme";
import { big, date, num, pct, t } from "../format";
import { kvStrip } from "../screen";
import type { View } from "../types";
import { el } from "../ui";
import { makeChart } from "./charts";
import { themedChart, tokenSeries } from "./seriespaint";

export type Unit = "price" | "money" | "per_share" | "pct" | "x";
export interface Stats {
  n: number; mean: number | null; median: number | null; std: number | null; min: number | null; max: number | null;
  percentile: number | null; sigmas: number | null; current: number | null;
}
export type Levels = Partial<Record<"m2" | "m1" | "mean" | "p1" | "p2", number | null>>;
export interface Pt { t: string; v: number | null }

/** key, pt, en — the keys of gfields.FIELDS (tests/test_gfields.py keeps the two lists equal). */
export const FIELDS: [string, string, string][] = [
  ["price", "Preço", "Price"], ["pe", "P/L", "P/E"], ["pb", "P/VP", "P/B"], ["evebitda", "EV/EBITDA", "EV/EBITDA"],
  ["ps", "P/Receita", "P/S"], ["dy", "Dividend yield 12m", "Dividend yield 12m"], ["navps", "VP/cota", "NAV/unit"],
  ["revenue", "Receita", "Revenue"], ["gross_profit", "Lucro bruto", "Gross profit"], ["ebit", "EBIT", "EBIT"],
  ["ebitda", "EBITDA", "EBITDA"], ["net_income", "Lucro líquido", "Net income"], ["eps", "LPA", "EPS"],
  ["cfo", "Caixa das operações", "Cash from operations"], ["capex", "Capex", "Capex"],
  ["fcf", "Fluxo de caixa livre", "Free cash flow"], ["dividends_paid", "Dividendos pagos", "Dividends paid"],
  ["assets", "Ativo total", "Total assets"], ["equity", "Patrimônio líquido", "Total equity"],
  ["cash", "Caixa e aplicações", "Cash & investments"], ["debt", "Dívida bruta", "Total debt"],
  ["net_debt", "Dívida líquida", "Net debt"], ["gross_margin", "Margem bruta", "Gross margin"],
  ["ebitda_margin", "Margem EBITDA", "EBITDA margin"], ["ebit_margin", "Margem EBIT", "EBIT margin"],
  ["net_margin", "Margem líquida", "Net margin"], ["fcf_margin", "Margem de FCL", "FCF margin"],
  ["revenue_growth", "Receita a/a", "Revenue y/y"], ["ebitda_growth", "EBITDA a/a", "EBITDA y/y"],
  ["ni_growth", "Lucro a/a", "Net income y/y"], ["eps_growth", "LPA a/a", "EPS y/y"], ["roe", "ROE", "ROE"],
  ["roic", "ROIC", "ROIC"], ["net_debt_ebitda", "Dív. líquida / EBITDA", "Net debt / EBITDA"], ["payout", "Payout", "Payout"],
];
export const FIELD_KEYS = FIELDS.map((f) => f[0]);
export const FIELD_TAILS = FIELD_KEYS.map((k) => k.toUpperCase());
export const YEAR_TAILS = ["1Y", "3Y", "5Y", "10Y", "15Y"];
export const FREQ_TAILS = ["Q", "A", "TTM"];

export const fieldLabel = (key: string) => {
  const f = FIELDS.find((x) => x[0] === key);
  return f ? t(f[1], f[2]) : key;
};

export function parseTails(tails: string[]) {
  const up = tails.map((x) => x.toUpperCase());
  const words = up.flatMap((x) => x.split(",")).filter(Boolean);
  const fields = [...new Set(words.filter((x) => FIELD_TAILS.includes(x)).map((x) => x.toLowerCase()))];
  const years = YEAR_TAILS.find((y) => up.includes(y)) ?? "5Y";
  const freq = FREQ_TAILS.find((f) => up.includes(f)) ?? "TTM";
  const others = [...new Set(words.filter((x) => !FIELD_TAILS.includes(x) && !YEAR_TAILS.includes(x) && !FREQ_TAILS.includes(x)
    && x !== "VS" && /^[A-Z0-9^][A-Z0-9.^=_-]{0,14}$/.test(x)))];
  return { fields, years, freq, others };
}

export function fmtUnit(v: number | null | undefined, unit: Unit): string {
  if (v == null || !Number.isFinite(v)) return "—";
  return unit === "money" ? big(v, 2) : unit === "pct" ? pct(v, 1) : unit === "x" ? `${num(v, 2)}x` : num(v, 2);
}

// Band key, legend label, colour token, dashed (PEBD's colours).
export const BANDS: [keyof Levels, string, string, boolean][] = [
  ["p2", "+2σ", "--series-5", true], ["p1", "+1σ", "--series-8", true], ["mean", "μ", "--series-4", false],
  ["m1", "−1σ", "--series-6", true], ["m2", "−2σ", "--series-3", true],
];

export function statsStrip(s: Stats, unit: Unit, asof?: string) {
  return kvStrip([
    [t("Atual", "Current"), s.current == null ? "—" : fmtUnit(s.current, unit)],
    asof ? [t("Em", "As of"), date(asof)] : null,
    [t("Média", "Mean"), fmtUnit(s.mean, unit)],
    [t("Mediana", "Median"), fmtUnit(s.median, unit)],
    [t("Desvio", "Std dev"), s.std == null ? "—" : unit === "pct" ? `${num(s.std * 100, 2)} p.p.` : fmtUnit(s.std, unit)],
    [t("Mín / Máx", "Min / Max"), s.n ? `${fmtUnit(s.min, unit)} / ${fmtUnit(s.max, unit)}` : "—"],
    [t("Percentil", "Percentile"), s.percentile == null ? "—" : `${num(s.percentile, 0)}%`],
    ["vs μ", s.sigmas == null ? "—" : `${s.sigmas > 0 ? "+" : ""}${num(s.sigmas, 2)}σ`],
    ["n", num(s.n, 0)],
  ], t("Estatísticas da janela; percentil = fração das observações até o valor atual",
       "Window statistics; percentile = share of observations at or below the current value"));
}

/** A chart on the theme's tokens with a formatter for `unit`. */
export function unitChart(v: View, box: HTMLElement): IChartApi {
  return themedChart(v, makeChart(v, box));
}

export const priceFormat = (unit: Unit) =>
  ({ type: "custom" as const, formatter: (x: number) => fmtUnit(x, unit), minMove: 0.0001 });

export interface LineOpts { token: string; width?: 1 | 2; dashed?: boolean; last?: boolean; scale?: "left" | "right"; pane?: number; title?: string }

/** A line from {t, v} points (a null is a gap) in a token colour that follows the theme. */
export function addLine(v: View, chart: IChartApi, points: Pt[], unit: Unit, o: LineOpts): ISeriesApi<"Line"> {
  const s = tokenSeries(v, chart.addSeries(LineSeries, {
    color: cssVar(o.token), lineWidth: o.width ?? 1, lineStyle: o.dashed ? 2 : 0, priceScaleId: o.scale ?? "right", title: o.title ?? "",
    priceLineVisible: false, lastValueVisible: o.last ?? false, crosshairMarkerVisible: false, priceFormat: priceFormat(unit),
  }, o.pane ?? 0), o.token);
  s.setData(points.map((p) => (p.v == null ? { time: p.t as Time } : { time: p.t as Time, value: p.v })));
  return s;
}

/** The horizontal mean and ±σ lines across the dates of `points`. */
export function addBands(v: View, chart: IChartApi, points: Pt[], levels: Levels, unit: Unit, pane = 0) {
  if (!points.length) return;
  for (const [key, , token, dashed] of BANDS) {
    const level = levels[key];
    if (level == null) continue;
    addLine(v, chart, points.map((p) => ({ t: p.t, v: level })), unit, { token, dashed, pane });
  }
}

export const legend = (items: [string, string][]) =>
  el("div", { class: "chips" }, ...items.map(([name, token]) => el("span", { class: "chip" },
    el("span", { style: { color: `var(${token})` } }, "●"), " ", name)));
