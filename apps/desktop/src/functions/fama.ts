import "./posfactor.css";
import { LineSeries, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, t } from "../format";
import { el, fill, loading, table, tableExport, type Col } from "../ui";
import { cssVar, makeChart } from "./charts";
import { themedChart, tokenSeries } from "./seriespaint";

interface Point { date: string; [key: string]: number | string | null }
interface Factors {
  factors: string[];
  rows: Point[];
  source: string;
  ingested_at?: string;
  stale: boolean;
}

const REGIONS = ["US", "DEV", "EM"];
const MODELS = ["3F", "5F", "MOM"];
const NAMES: Record<string, [string, string]> = {
  US: ["EUA", "US"], DEV: ["Desenvolvidos", "Developed"], EM: ["Emergentes", "Emerging"],
};

register({
  name: "FAMA",
  title: ["Fatores Fama–French", "Fama–French factors"],
  tails: [...REGIONS, "D", "M", ...MODELS],
  usage: "FAMA [US|DEV|EM] [D|M] [3F|5F|MOM]",
  examples: ["FAMA US D 5F", "FAMA US M 3F", "FAMA DEV MOM", "FAMA EM"],
  help: [
    "Retornos publicados em percentuais pela biblioteca Kenneth French. EUA: 3 e 5 fatores, mais momento, diários ou mensais. Desenvolvidos: diários. Emergentes: 5 fatores e momento mensais.",
    "Returns published in percentage units by the Kenneth French Data Library. US: daily or monthly 3- and 5-factor models and momentum. Developed: daily. Emerging: monthly 5 factors and momentum.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const region = REGIONS.find((x) => tails.includes(x)) ?? "US";
    const freq = region === "EM" || (region === "US" && tails.includes("M")) ? "M" : "D";
    const models = region === "EM" ? ["5F", "MOM"] : MODELS;
    const model = models.find((x) => tails.includes(x)) ?? "5F";
    const chip = (label: string, active: boolean, onclick: () => void) =>
      el("button", { class: `chip ${active ? "on" : ""}`, onclick, "aria-pressed": String(active) }, label);
    v.tool.replaceChildren(
      ...REGIONS.map((r) => chip(t(...NAMES[r]), r === region, () => v.retail([r, freq, model]))),
      ...(region === "US" ? ["D", "M"] : [freq]).map((f) => chip(f === "D" ? t("Diário", "Daily") : t("Mensal", "Monthly"),
        f === freq, () => v.retail([region, f, model]))),
      ...models.map((m) => chip(m, m === model, () => v.retail([region, freq, m]))),
      el("button", { class: "btn sm", onclick: () => v.run("NEFIN") }, "NEFIN"));
    loading(v, "Kenneth R. French Data Library");
    const d = await api<Factors>(`/api/fama-french?${qs({ region, freq, model, limit: freq === "D" ? 252 : 120 })}`,
      { signal: v.signal });
    const cols: Col<Point>[] = [
      { key: "date", label: t("Data", "Date"), fmt: (x) => freq === "M" ? String(x).slice(0, 7) : date(x) },
      ...d.factors.map((key): Col<Point> => ({ key, label: `${key} %`, num: true, fmt: (x) => num(x, 2) })),
    ];
    const chartBox = el("div", { class: "posfactor-chart" });
    fill(v.body, el("div", { class: "pf-page" },
      el("div", { class: "sect" }, t("Retornos acumulados (%)", "Cumulative returns (%)")),
      el("div", { class: "chips" }, d.factors.map((f, i) => el("span", { class: "chip" },
        el("span", { style: { color: `var(--series-${i + 1})` } }, "●"), " ", f))),
      chartBox,
      table(d.rows.slice().reverse(), cols, { sortable: true })));
    const chart = themedChart(v, makeChart(v, chartBox));
    d.factors.forEach((factor, i) => {
      const color = `--series-${i + 1}`;
      const line = tokenSeries(v, chart.addSeries(LineSeries, { color: cssVar(color), title: factor,
        lineWidth: 2, priceFormat: { type: "custom", minMove: 0.01, formatter: (x: number) => `${num(x, 2)}%` } }), color);
      let level = 1;
      line.setData(d.rows.map((r) => {
        const value = r[factor];
        const time = r.date as Time;
        if (typeof value !== "number") return { time };
        level *= 1 + value / 100;
        return { time, value: (level - 1) * 100 };
      }));
    });
    chart.timeScale().fitContent();
    v.subtitle(`${t(...NAMES[region])} · ${model}`);
    v.status({ source: d.source, event: d.rows.at(-1)?.date, ingested: d.ingested_at, base: "%",
      badge: d.stale ? "stale" : "fresh", badgeText: d.stale ? t("cache", "cached") : undefined });
    v.setExport(() => tableExport(`fama_${region}_${freq}_${model}`, d.rows, cols));
  },
});
