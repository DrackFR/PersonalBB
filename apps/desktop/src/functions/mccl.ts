// MCCL — the McClellan oscillator and summation index on their own, under the Ibovespa, from BRDTH's breadth data
// (GET /api/breadth; worker breadth.py). B3 universes only, like BRDTH.
//   MCCL [IBOV|IBRA|SMLL|<index>] [6M|1Y|2Y|3Y]
import "./mccl.css";
import { HistogramSeries, LineSeries, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, t } from "../format";
import type { MenuItem } from "../menus";
import { kvStrip, numberKeys, pickField, subsRow } from "../screen";
import { cssVar, onThemeChange } from "../design/theme";
import { el, fill, loading, showError, sourceBadge, tableExport } from "../ui";
import { withBar } from "./actbar";
import { makeChart } from "./charts";
import { themedChart, tokenSeries } from "./seriespaint";

const INDEXES = ["IBOV", "IBRA", "SMLL", "IBXX", "IBXL", "MLCX", "IDIV", "IFNC", "IMAT", "INDX", "ICON", "IEEX", "UTIL", "IMOB"];
const PERIODS: [string, number][] = [["6M", 6], ["1Y", 12], ["2Y", 24], ["3Y", 36]];
/** Oscillator levels usually read as stretched (BRDTH's signals use the same ±100). */
const LEVELS = [-100, 0, 100];

register({
  name: "MCCL",
  title: ["Oscilador McClellan e índice de soma", "McClellan oscillator and summation index"],
  tails: ["IBOV", "IBRA", "SMLL", "IBXX", "IBXL", "MLCX", "IDIV", "IFNC", "IMAT", "INDX", "ICON", "IEEX", "UTIL", "IMOB", "6M", "1Y", "2Y", "3Y"],
  usage: "MCCL [IBOV|IBRA|SMLL|<índice B3>] [6M|1Y|2Y|3Y]",
  examples: ["MCCL", "MCCL IBRA 2Y", "MCCL SMLL"],
  help: [
    "O oscilador McClellan (média exponencial de 19 menos a de 39 pregões de (altas − baixas) / (altas + baixas) × 1000) e o índice de soma (soma acumulada do oscilador) sozinhos, sob o Ibovespa. Acima de +100 a amplitude está esticada para cima e abaixo de −100 para baixo; o cruzamento do zero muda o sinal. O índice de soma começa no primeiro dia calculado: vale a direção e os cruzamentos, não o nível absoluto. Universo: carteira atual do índice da B3 (viés de sobrevivência no passado). Mesmos dados do BRDTH, que tem os demais indicadores de amplitude.",
    "The McClellan oscillator (19- less 39-session EMA of (advancers − decliners) / (advancers + decliners) × 1000) and the summation index (running sum of the oscillator) on their own, under the Ibovespa. Above +100 breadth is stretched up and below −100 down; a zero cross flips the signal. The summation index starts on the first computed day: read its direction and crosses, not its absolute level. Universe: the B3 index's current portfolio (survivorship bias in the past). The same data as BRDTH, which has the other breadth indicators.",
  ],
  async render(v) {
    const up = v.ctx.tails.map((x) => x.toUpperCase());
    const index = up.find((x) => INDEXES.includes(x)) ?? "IBOV";
    const period = PERIODS.find(([p]) => up.includes(p))?.[0] ?? "1Y";
    const go = (i: string, p: string) => v.retail([i, p]);
    const pick = pickField(index, () => INDEXES.map((x): MenuItem => ({ label: x, checked: x === index, run: () => go(x, period) })));
    v.tool.replaceChildren(
      withBar(v, { title: t("Oscilador McClellan", "McClellan oscillator"), fns: [["BRDTH", t("Amplitude completa", "Full breadth")]] },
        el("div", { class: "toolbar" }, pick)),
      subsRow(PERIODS.map(([p], i) => ({ label: p, n: 11 + i, on: p === period, run: () => go(index, p) }))));
    numberKeys(v, (n) => {
      if (n >= 11 && n <= 10 + PERIODS.length) { go(index, PERIODS[n - 11][0]); return true; }
      return false;
    });
    loading(v, t("B3 carteira do dia · brapi (preços diários)", "B3 portfolio of the day · brapi (daily prices)"));
    let d: any;
    try {
      d = await api(`/api/breadth?${qs({ universe: index })}`, { signal: v.signal, timeoutMs: 240_000 });
    } catch (e) {
      showError(v, e);
      return;
    }
    const months = PERIODS.find(([p]) => p === period)![1];
    const last = d.dates.at(-1);
    if (!last) {
      fill(v.body, el("div", { class: "note" }, t("Sem sessões.", "No sessions.")));
      return;
    }
    const cut = new Date(`${last}T12:00:00`);
    cut.setMonth(cut.getMonth() - months);
    const i0 = Math.max(0, d.dates.findIndex((x: string) => x >= cut.toISOString().slice(0, 10)));
    const dates: string[] = d.dates.slice(i0);
    const osc: (number | null)[] = d.series.mcc_osc.slice(i0), sum: (number | null)[] = d.series.mcc_sum.slice(i0), ix: (number | null)[] = d.index.values.slice(i0);
    const n = d.snapshot?.now ?? {};
    const box = el("div", { class: "mccl-chart" });
    const sig = (x: number | null | undefined) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, 1)}`);
    fill(v.body, el("div", { class: "mccl-page" },
      kvStrip([
        [t("Data", "Date"), date(last)],
        [t("Oscilador", "Oscillator"), sig(n.mcc_osc), n.mcc_osc == null ? "" : n.mcc_osc > 0 ? "scr-up" : "scr-down"],
        [t("Índice de soma", "Summation"), n.mcc_sum == null ? "—" : num(n.mcc_sum, 0)],
        [t("Altas/Baixas", "Adv/Dec"), n.adv == null ? "—" : `${n.adv}/${n.dec}`],
        [t("Membros", "Members"), `${d.universe.with_data}/${d.universe.count}`],
      ]),
      el("div", { class: "cap" }, t("Painéis: Ibovespa · oscilador (linhas em 0 e ±100) · índice de soma", "Panes: Ibovespa · oscillator (lines at 0 and ±100) · summation index")),
      box,
      ...(d.notes as { pt: string; en: string }[]).map((x) => el("div", { class: "note" }, t(x.pt, x.en)))));
    const chart = themedChart(v, makeChart(v, box));
    const points = (xs: (number | null)[]) => dates.map((x, i) => (xs[i] == null ? { time: x as Time } : { time: x as Time, value: xs[i]! }));
    const fmt = (digits: number) => ({ type: "custom" as const, formatter: (x: number) => num(x, digits), minMove: 0.01 });
    tokenSeries(v, chart.addSeries(LineSeries, { color: cssVar("--chart-line"), lineWidth: 2, priceLineVisible: false, priceFormat: fmt(0) }, 0), "--chart-line").setData(points(ix));
    const bars = chart.addSeries(HistogramSeries, { priceLineVisible: false, priceFormat: fmt(1) }, 1);
    const paint = () => bars.setData(dates.flatMap((x, i) => (osc[i] == null ? [] : [{ time: x as Time, value: osc[i]!, color: cssVar(osc[i]! >= 0 ? "--up" : "--down") }])));
    paint();
    const zero = LEVELS.map((price) => bars.createPriceLine({ price, color: cssVar("--text-muted"), lineWidth: 1, lineStyle: 2, axisLabelVisible: false, title: "" }));
    v.onDispose(onThemeChange(() => { paint(); zero.forEach((z) => z.applyOptions({ color: cssVar("--text-muted") })); }));
    tokenSeries(v, chart.addSeries(LineSeries, { color: cssVar("--series-6"), lineWidth: 2, priceLineVisible: false, priceFormat: fmt(0) }, 2), "--series-6").setData(points(sum));
    const panes = chart.panes();
    [1.6, 1.2, 1.2].forEach((f, i) => panes[i]?.setStretchFactor(f));
    chart.timeScale().fitContent();
    v.subtitle(`${d.universe.code} · ${period}`);
    v.status({ source: d.source, ...sourceBadge(d.source, d.fetched_at, 20, d.stale), ingested: d.fetched_at, event: last });
    v.setExport(() => tableExport(`mccl_${d.universe.code.toLowerCase()}`, dates.map((x, i) => ({ date: x, ibov: ix[i], oscillator: osc[i], summation: sum[i] })),
      [{ key: "date", label: "date" }, { key: "ibov", label: "ibov" }, { key: "oscillator", label: "oscillator" }, { key: "summation", label: "summation" }]));
  },
});
