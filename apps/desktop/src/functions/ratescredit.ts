import { createChart, LineSeries, type Time } from "lightweight-charts";
import { date, num, t } from "../format";
import type { View } from "../types";
import { el } from "../ui";
import { themeChart, tok } from "./macrokit";
import "./ratescredit.css";

export const dollars = (x: number | null) => x == null ? "\u2014" : num(x / 1e9, 2);
export const percent = (x: number | null) => x == null ? "\u2014" : `${num(x, 2)}%`;

export function datedSource(source: string, asof: string | null, url?: string) {
  return el("div", { class: "ratescredit-source" },
    url ? el("a", { href: url, target: "_blank", rel: "noreferrer" }, source) : source,
    " · ", asof ? date(asof) : "\u2014");
}

export function historyLine(v: View, host: HTMLElement) {
  const chart = createChart(host, {
    autoSize: true,
    layout: { background: { color: tok("--bg-panel") }, textColor: tok("--text-secondary"), attributionLogo: false },
    grid: { vertLines: { color: tok("--chart-grid") }, horzLines: { color: tok("--chart-grid") } },
    rightPriceScale: { borderColor: tok("--border") },
    timeScale: { borderColor: tok("--border") },
  });
  const line = chart.addSeries(LineSeries, { color: tok("--series-1"), lineWidth: 2, priceLineVisible: false });
  themeChart(v, chart, [[line, "--series-1"]]);
  v.onDispose(() => chart.remove());
  return (rows: { date: string; value: number | null }[], label: string) => {
    host.setAttribute("aria-label", label);
    line.setData(rows.slice().sort((a, b) => a.date.localeCompare(b.date)).map(({ date: day, value }) =>
      value == null ? { time: day as Time } : { time: day as Time, value }));
    chart.timeScale().fitContent();
    host.hidden = !rows.some((r) => r.value != null);
  };
}

export const noRows = () => el("div", { class: "empty" }, t("Sem dados publicados", "No published data"));
