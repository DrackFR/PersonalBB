// Helpers for charts that paint their own colours from design tokens: they repaint when the theme (or the colour-blind
// palette) changes. makeChart() (charts.ts) sets the chart's chrome at creation; `themedChart` re-applies it on change.
import type { IChartApi, ISeriesApi } from "lightweight-charts";
import { chartTheme, cssVar, onThemeChange } from "../design/theme";
import type { View } from "../types";

/** Keeps a chart's background / text / grid / borders in the current theme. Returns the chart. */
export function themedChart(v: View, chart: IChartApi): IChartApi {
  v.onDispose(onThemeChange(() => chart.applyOptions(chartTheme() as any)));
  return chart;
}

/** A series whose colour is a design token, re-read on theme change. `opts` adds other colour options derived from it. */
export function tokenSeries<S extends ISeriesApi<any>>(v: View, s: S, token: string, opts?: (color: string) => Record<string, unknown>): S {
  v.onDispose(onThemeChange(() => { const c = cssVar(token); s.applyOptions({ color: c, ...(opts ? opts(c) : {}) } as any); }));
  return s;
}
