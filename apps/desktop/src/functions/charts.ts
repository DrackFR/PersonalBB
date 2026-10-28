// CHART (price history), SERIES (macro time series) and MACRO (monitor tiles).
import {
  AreaSeries, CandlestickSeries, HistogramSeries, LineSeries, createChart, type IChartApi, type Time,
} from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, signClass, t } from "../format";
import type { View } from "../types";
import { secLabel } from "../panels";
import { load, save, settings } from "../state";
import { el, emptyState, fill, loading, showError, sourceBadge, sparkline } from "../ui";
import { MOUNTAIN, chartTools, closePopover } from "./charttools";
import { attachDrawings } from "./drawings";

export const PERIODS = ["1M", "3M", "6M", "YTD", "1Y", "2Y", "5Y", "MAX"];
// Bar size: intraday intervals (brapi Pro / crypto exchanges) and daily/weekly/monthly.
const INTERVALS: [tail: string, label: string, api: string, defRange: string][] = [
  ["1MIN", "1m", "1m", "1D"], ["2MIN", "2m", "2m", "1D"], ["5MIN", "5m", "5m", "5D"], ["15MIN", "15m", "15m", "5D"],
  ["30MIN", "30m", "30m", "1M"], ["1H", "1h", "1h", "1M"], ["90MIN", "90m", "90m", "3M"],
];
const FREQS: [tail: string, label: string][] = [["DAILY", "D"], ["WEEKLY", "W"], ["MONTHLY", "M"]];
const IRANGES: Record<string, string> = { "1D": "1d", "5D": "5d", "1M": "1mo", "3M": "3mo" };
const BAR_TAILS = [...INTERVALS.map((i) => i[0]), ...FREQS.map((f) => f[0])];

/** Seconds to add to a UTC timestamp so the chart's UTC axis reads in `tz`. */
function tzShift(tz: string, at = Date.now()): number {
  const p = Object.fromEntries(new Intl.DateTimeFormat("en-US", { timeZone: tz, hourCycle: "h23", year: "numeric", month: "2-digit",
    day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" }).formatToParts(new Date(at)).map((x) => [x.type, x.value]));
  const local = Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute, +p.second);
  return Math.round((local - Math.floor(at / 1000) * 1000) / 1000);
}

/** Aggregate daily bars into weeks (starting Monday) or months. */
export function resample(bars: any[], freq: "WEEKLY" | "MONTHLY"): any[] {
  const key = (d: string) => {
    if (freq === "MONTHLY") return d.slice(0, 7);
    const dt = new Date(d + "T00:00:00Z");
    dt.setUTCDate(dt.getUTCDate() - ((dt.getUTCDay() + 6) % 7));
    return dt.toISOString().slice(0, 10);
  };
  const out: any[] = [];
  for (const b of bars) {
    const k = key(b.date);
    const cur = out[out.length - 1];
    if (cur && cur._k === k) {
      cur.high = Math.max(cur.high ?? b.close, b.high ?? b.close);
      cur.low = Math.min(cur.low ?? b.close, b.low ?? b.close);
      cur.close = b.close;
      cur.adj_close = b.adj_close;
      cur.volume = (cur.volume ?? 0) + (b.volume ?? 0);
    } else {
      out.push({ ...b, _k: k, date: freq === "MONTHLY" ? `${k}-01` : k });
    }
  }
  return out;
}

export function cutoff(p: string): string {
  const d = new Date();
  if (p.endsWith("D")) {
    d.setDate(d.getDate() - Number(p.slice(0, -1)));
    return d.toISOString().slice(0, 10);
  }
  if (p === "YTD") return `${d.getFullYear()}-01-01`;
  if (p === "MAX") return "0000";
  const n = Number(p.slice(0, -1));
  if (p.endsWith("M")) d.setMonth(d.getMonth() - n);
  else d.setFullYear(d.getFullYear() - n);
  return d.toISOString().slice(0, 10);
}

export const cssVar = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

/** "+12.34%" / "-5.00%" coloured by sign (chart legends). */
const signedPct = (r: number) => el("span", { class: signClass(r) }, `${r > 0 ? "+" : ""}${num(r * 100, 2)}%`);

export function makeChart(v: View, box: HTMLElement): IChartApi {
  const chart = createChart(box, {
    autoSize: true,
    layout: { background: { color: cssVar("--bg-panel") }, textColor: cssVar("--text-secondary"),
              fontFamily: cssVar("--mono"), attributionLogo: true },
    // Dotted grid in both directions, as on the terminal's charts: sparse dots (LineStyle.SparseDotted), light enough
    // to read on black; the mountain fill is slightly translucent so it shows through. Grid lines sit on the axis
    // labels, so the price ticks are spaced out (tickMarkDensity) to about the time-label spacing: near-square cells.
    grid: { vertLines: { color: cssVar("--chart-grid"), style: 4 }, horzLines: { color: cssVar("--chart-grid"), style: 4 } },
    rightPriceScale: { borderColor: cssVar("--border"), tickMarkDensity: 7.5 },
    // Low minimum spacing so "fit" can show decades of daily bars (MAX) in a narrow panel.
    timeScale: { borderColor: cssVar("--border"), minBarSpacing: 0.02 },
    crosshair: { mode: 0 },
    localization: { locale: "pt-BR", priceFormatter: (p: number) => num(p) },
  });
  // Re-fit when the chart's own width changes (maximise, layout switch, window resize); otherwise it
  // keeps its bar spacing and leaves the new width empty. The time scale reports the size the chart
  // actually applied, so this runs after the resize, not before it. The first real width counts too: data
  // set while the box was still 0 px wide would otherwise keep a spacing that shows only the latest years.
  let lastW = 0;
  const onSize = (w: number) => {
    if (w > 0 && Math.abs(w - lastW) > 4) chart.timeScale().fitContent();
    lastW = w;
  };
  chart.timeScale().subscribeSizeChange(onSize);
  v.onDispose(() => { chart.timeScale().unsubscribeSizeChange(onSize); chart.remove(); });
  return chart;
}

/** Custom date range tail from the chart's date pickers: "2023-09-06..2024-09-05". */
const RANGE = /^(\d{4}-\d{2}-\d{2})\.\.(\d{4}-\d{2}-\d{2})$/;
const STYLES = ["LINE", "MTN", "CANDLE"];

function periodChips(v: View, current: string, extra: HTMLElement[] = []) {
  v.tool.replaceChildren(
    ...PERIODS.map((p) => el("button", { class: `chip ${p === current ? "on" : ""}`,
      onclick: () => v.retail([...v.ctx.tails.filter((x) => !PERIODS.includes(x) && !RANGE.test(x)), p]) }, p)),
    ...extra);
}

// ------------------------------------------------------------------ CHART
register({
  name: "CHART",
  title: ["Gráfico de preços", "Price chart"],
  needsSecurity: true,
  tails: [...PERIODS, "1D", "5D", "ADJ", "RAW", ...STYLES, "VS", "PX", "B100", "MA", "BB", "RSI", "MACD", ...BAR_TAILS],
  aliases: ["GP", "G", "GIP"],
  usage: "<TICKER> CHART [1MIN|2MIN|5MIN|15MIN|30MIN|1H|90MIN|DAILY|WEEKLY|MONTHLY] [período] [LINE|MTN|CANDLE] [ADJ] [VS <TICKER> [PX|B100]]",
  help: [
    "Linha de preço diária + volume (MTN = montanha preenchida, CANDLE = candles). Sobre o gráfico: datas de/até, Track (cruz e leitura), Annotate (ferramentas de desenho), News (fatos relevantes e arquivamentos no preço; clique abre o documento) e Zoom (arraste um período; duplo clique volta). VS <TICKER> sobrepõe outro ativo em linha pontilhada: 'Base 100' (B100) rebaseia ambos a 100 para comparar desempenho; 'Preço' (PX) mostra o preço real dos dois no mesmo eixo. A última escolha vira o padrão. Fontes: COTAHIST importado manualmente (IMPORT) tem prioridade; brapi completa os últimos ~3 meses. ADJ sobrepõe a série ajustada por proventos calculada internamente (fator 1 − D/P na data-com). A base é impressa no gráfico.",
    "Daily price line + volume (MTN = filled mountain, CANDLE = candles). Above the chart: from/to dates, Track (crosshair and readout), Annotate (drawing tools), News (material facts and filings on the price; click opens the document) and Zoom (drag a period; double-click resets). VS <TICKER> overlays another security as a dotted line: 'Base 100' (B100) rebases both to 100 to compare performance; 'Price' (PX) shows both real prices on the same axis. Your last choice becomes the default. Manually imported COTAHIST (IMPORT) takes priority; brapi fills the last ~3 months. ADJ overlays the in-house dividend-adjusted series (factor 1 − D/P on the cum date). The base is printed on the chart.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const iv = INTERVALS.find((i) => tails.includes(i[0]));
    if (iv) return renderIntraday(v, iv);
    const freq = (tails.find((x) => x === "WEEKLY" || x === "MONTHLY") ?? "DAILY") as "DAILY" | "WEEKLY" | "MONTHLY";
    const range = tails.map((x) => RANGE.exec(x)).find(Boolean);
    const period = range ? "" : tails.find((x) => PERIODS.includes(x)) ?? (freq === "MONTHLY" ? "MAX" : freq === "WEEKLY" ? "5Y" : "1Y");
    const adj = tails.includes("ADJ");
    const candle = tails.includes("CANDLE");
    const mountain = tails.includes("MTN");
    const vsAt = tails.indexOf("VS");
    const vs = vsAt >= 0 ? tails[vsAt + 1] : undefined;
    periodChips(v, period, [el("span", { style: { width: "6px" } }), ...barChips(v, freq)]);
    loading(v, "brapi / COTAHIST");
    try {
      const [d, dv] = await Promise.all([
        api(`/api/prices/${v.ctx.security}`, { signal: v.signal }),
        vs ? api(`/api/prices/${vs}`, { signal: v.signal }).catch(() => null) : Promise.resolve(null),
      ]);
      const from = range ? range[1] : cutoff(period);
      const to = range ? range[2] : "9999";
      const daily = d.bars.filter((b: any) => b.date >= from && b.date <= to && b.close != null);
      const bars = freq === "DAILY" ? daily : resample(daily, freq);
      if (!bars.length) {
        return emptyState(v, `Sem preços para ${v.ctx.security} — importe um COTAHIST (B3, download manual)`,
          `No prices for ${v.ctx.security} — import a COTAHIST file (B3, manual download)`, ["IMPORT"]);
      }
      const last = bars[bars.length - 1], first = bars[0];
      const chg = last.close / first.close - 1;
      const cmp = dv ? dv.bars.filter((b: any) => b.date >= first.date && b.close != null && (range ? b.date <= to : true)) : [];
      const hasCmp = cmp.length > 0;
      const norm = hasCmp && vsMode(tails) === "B100";
      const base = norm ? t("base: rebaseado a 100", "base: rebased to 100")
        : hasCmp ? t("base: preço (os dois no mesmo eixo)", "base: price (both on the same axis)")
        : adj ? t("base: ajustado por proventos (JCP bruto)", "base: dividend-adjusted (gross JCP)") : t("base: não ajustado", "base: unadjusted");
      const legend = el("div", { class: "chart-legend" },
        el("span", { style: { background: "var(--chart-line)", display: "inline-block", width: "8px", height: "8px", marginRight: "4px" } }),
        `${secLabel(v.ctx.security!)}  ${num(last.close)} `, el("span", { class: signClass(chg) }, `${chg > 0 ? "+" : ""}${num(chg * 100, 2)}%`),
        hasCmp ? el("span", {}, "   ", el("span", { style: { borderTop: "2px dotted #aaa", display: "inline-block", width: "14px", verticalAlign: "middle", marginRight: "4px" } }),
          `${secLabel(vs!)}  ${num(cmp[cmp.length - 1].close)} `, signedPct(cmp[cmp.length - 1].close / cmp[0].close - 1)) : null,
        el("div", { class: "muted" }, `${d.sources.join(" + ")} · ${base} · ${d.security?.currency ?? "BRL"} · ${FREQS.find((f) => f[0] === freq)![1]}`));
      const box = el("div", { class: "chart-box" });
      const wrap = el("div", { class: "chart-wrap" }, legend, box);
      v.body.replaceChildren(wrap);
      const chart = makeChart(v, box);
      const scale = (x: number, b0: number) => (norm ? (x / b0) * 100 : x);
      let mainSeries;
      if (candle && !norm) {
        const candles = chart.addSeries(CandlestickSeries, {
          upColor: cssVar("--up"), downColor: cssVar("--down"), borderVisible: false, wickUpColor: cssVar("--up"), wickDownColor: cssVar("--down"),
          ...(hasCmp ? { title: v.ctx.security } : {}),
        });
        candles.setData(bars.map((b: any) => ({ time: b.date as Time, open: b.open ?? b.close, high: b.high ?? b.close, low: b.low ?? b.close, close: b.close })));
        mainSeries = candles;
      } else {
        // In price mode each axis carries its ticker, so the two scales can't be confused.
        const tag = hasCmp && !norm ? { title: v.ctx.security } : {};
        const line = mountain
          ? chart.addSeries(AreaSeries, { lineColor: cssVar("--chart-line"), lineWidth: 1, priceLineVisible: false, ...MOUNTAIN, ...tag })
          : chart.addSeries(LineSeries, { color: cssVar("--chart-line"), lineWidth: 1, priceLineVisible: false, ...tag });
        line.setData(bars.map((b: any) => ({ time: b.date as Time, value: scale(b.close, first.close) })));
        mainSeries = line;
      }
      // Drawings are anchored to (date, price); in VS mode prices are rebased to 100, so they are paused there.
      const barTimes = bars.map((b: any) => Date.parse(`${b.date}T00:00:00Z`) / 1000);
      attachDrawings({ v, chart, series: mainSeries, host: wrap, box, times: () => barTimes, scope: "D", enabled: !norm,
                       disabledNote: t("Desenhos ficam ocultos no modo comparação (VS)", "Drawings are hidden in comparison (VS) mode") });
      if (hasCmp) {
        // Price mode: both at their real price on the one right axis, each tagged with its ticker.
        const cl = chart.addSeries(LineSeries, { color: "#9a9a9a", lineWidth: 1, lineStyle: 1, priceLineVisible: false, ...(norm ? {} : { title: vs }) });
        cl.setData(cmp.map((b: any) => ({ time: b.date as Time, value: scale(b.close, cmp[0].close) })));
      }
      addStudies(chart, tails)(bars.map((b: any) => ({ time: b.date as Time, value: scale(b.close, first.close) })));
      if (adj && !norm) {
        const line = chart.addSeries(LineSeries, { color: cssVar("--editable"), lineWidth: 1, title: "ADJ", priceLineVisible: false });
        line.setData(bars.map((b: any) => ({ time: b.date as Time, value: b.adj_close })));
      }
      const vol = chart.addSeries(HistogramSeries, { priceScaleId: "", priceFormat: { type: "volume" }, color: cssVar("--chart-volume"), lastValueVisible: false, priceLineVisible: false });
      vol.priceScale().applyOptions({ scaleMargins: { top: 0.88, bottom: 0 } });
      vol.setData(bars.map((b: any) => ({ time: b.date as Time, value: b.volume ?? 0 })));
      const closes = bars.map((b: any) => ({ time: b.date as Time, value: scale(b.close, first.close) }));
      chartTools({ v, chart, series: mainSeries, wrap, box, legend, points: () => closes, content: contentPanel(v, false),
                   fmtTime: (x) => date(String(x)), valueLabel: norm ? t("Índice (100)", "Index (100)") : undefined,
                   range: { from: first.date, to: last.date,
                            apply: (a, b) => v.retail([...tails.filter((x) => !PERIODS.includes(x) && !RANGE.test(x)), `${a}..${b}`]) },
                   news: async () => (await api(`/api/docs/${v.ctx.security}`)).items });
      chart.timeScale().fitContent();
      v.setExport(() => ({ name: `${v.ctx.security}_${period || from}`, header: ["date", "open", "high", "low", "close", "adj_close", "volume", "source"],
        rows: bars.map((b: any) => [b.date, b.open, b.high, b.low, b.close, b.adj_close, b.volume, b.source]) }));
      const src = d.sources.join(" + ");
      v.status({ source: src, event: last.date, ingested: d.ingested_at, base,
                 ...sourceBadge(src, d.ingested_at, 60 * 24, (d.errors ?? []).length > 0) });
      if (d.errors?.length) v.subtitle(t("aviso: ", "warning: ") + d.errors[0]);
    } catch (e) {
      showError(v, e);
    }
  },
});

// ------------------------------------------------------------------ studies (MA, BB, RSI, MACD)
const STUDIES: [tail: string, label: string, pt: string, en: string][] = [
  ["MA", "MA", "Médias móveis 20/50/200", "Moving averages 20/50/200"],
  ["BB", "BB", "Bandas de Bollinger (20, 2σ)", "Bollinger bands (20, 2σ)"],
  ["RSI", "RSI", "IFR 14 (painel próprio)", "RSI 14 (own pane)"],
  ["MACD", "MACD", "MACD 12/26/9 (painel próprio)", "MACD 12/26/9 (own pane)"],
];

export function sma(v: number[], n: number): (number | null)[] {
  let sum = 0;
  return v.map((x, i) => {
    sum += x;
    if (i >= n) sum -= v[i - n];
    return i >= n - 1 ? sum / n : null;
  });
}

export function ema(v: number[], n: number): (number | null)[] {
  const k = 2 / (n + 1);
  let prev: number | null = null;
  return v.map((x, i) => {
    if (i < n - 1) return null;
    prev = prev === null ? v.slice(0, n).reduce((a, b) => a + b, 0) / n : x * k + prev * (1 - k);
    return prev;
  });
}

/** Wilder's RSI. */
export function rsi(v: number[], n = 14): (number | null)[] {
  let gain = 0, loss = 0;
  return v.map((x, i) => {
    if (i === 0) return null;
    const d = x - v[i - 1];
    const g = Math.max(d, 0), l = Math.max(-d, 0);
    if (i <= n) {
      gain += g / n;
      loss += l / n;
      if (i < n) return null;
    } else {
      gain = (gain * (n - 1) + g) / n;
      loss = (loss * (n - 1) + l) / n;
    }
    return loss === 0 ? 100 : 100 - 100 / (1 + gain / loss);
  });
}

type Pt = { time: Time; value: number };

/** Adds the selected studies to a chart and returns an updater (re-run on live refresh). */
function addStudies(chart: IChartApi, tails: string[]): (pts: Pt[]) => void {
  const on = (k: string) => tails.includes(k);
  const line = (color: string, pane = 0, extra: object = {}) =>
    chart.addSeries(LineSeries, { color, lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false, ...extra }, pane);
  let pane = 1;
  const ma = on("MA") ? [[20, "#ffb000"], [50, "#4da6ff"], [200, "#e05cff"]].map(([n, c]) => ({ n: n as number, s: line(c as string, 0, { title: `MA${n}` }) })) : [];
  const bb = on("BB") ? { mid: line("#8a8a8a", 0, { lineStyle: 2 }), up: line("#8a8a8a", 0), lo: line("#8a8a8a", 0) } : null;
  let rsiS: any = null, macdS: any = null;
  if (on("RSI")) {
    rsiS = line("#c08cff", pane, { title: "RSI 14", lastValueVisible: true });
    for (const lvl of [70, 30]) rsiS.createPriceLine({ price: lvl, color: "#555", lineWidth: 1, lineStyle: 2, axisLabelVisible: false });
    pane++;
  }
  if (on("MACD")) {
    macdS = {
      hist: chart.addSeries(HistogramSeries, { priceLineVisible: false, lastValueVisible: false }, pane),
      macd: line("#4da6ff", pane, { title: "MACD" }),
      sig: line("#ffb000", pane, { title: "Sinal" }),
    };
    pane++;
  }
  // Give the price pane most of the height when indicator panes exist.
  const panes = chart.panes();
  if (panes.length > 1) panes.forEach((p, i) => p.setStretchFactor(i === 0 ? 3 : 1));

  const data = (pts: Pt[], vals: (number | null)[]) => pts.flatMap((p, i) => (vals[i] == null ? [] : [{ time: p.time, value: vals[i] as number }]));
  return (pts: Pt[]) => {
    const v = pts.map((p) => p.value);
    for (const m of ma) m.s.setData(data(pts, sma(v, m.n)));
    if (bb) {
      const mid = sma(v, 20);
      const sd = v.map((_, i) => (i < 19 ? null : Math.sqrt(v.slice(i - 19, i + 1).reduce((a, x) => a + (x - (mid[i] as number)) ** 2, 0) / 20)));
      bb.mid.setData(data(pts, mid));
      bb.up.setData(data(pts, mid.map((m, i) => (m == null || sd[i] == null ? null : m + 2 * (sd[i] as number)))));
      bb.lo.setData(data(pts, mid.map((m, i) => (m == null || sd[i] == null ? null : m - 2 * (sd[i] as number)))));
    }
    if (rsiS) rsiS.setData(data(pts, rsi(v, 14)));
    if (macdS) {
      const e12 = ema(v, 12), e26 = ema(v, 26);
      const macd = v.map((_, i) => (e12[i] == null || e26[i] == null ? null : (e12[i] as number) - (e26[i] as number)));
      const start = macd.findIndex((x) => x != null);
      const sig: (number | null)[] = start < 0 ? macd.map(() => null) : [...macd.slice(0, start).map(() => null), ...ema(macd.slice(start) as number[], 9)];
      macdS.macd.setData(data(pts, macd));
      macdS.sig.setData(data(pts, sig));
      macdS.hist.setData(pts.flatMap((p, i) => (macd[i] == null || sig[i] == null ? [] : [{
        time: p.time, value: (macd[i] as number) - (sig[i] as number),
        color: (macd[i] as number) - (sig[i] as number) >= 0 ? cssVar("--up") : cssVar("--down") }])));
    }
  };
}

/** Chart options shared by daily and intraday modes, so the toolbar never changes shape. */
/** Compact dark dropdown (the NEWS topic-picker style); `on` paints it blue when it holds a non-default choice. */
function pick(title: string, options: [value: string, label: string, disabled?: boolean][], value: string, on: boolean,
              change: (v: string) => void, width?: string): HTMLSelectElement {
  const s = el("select", { class: `dark-select ${on ? "on" : ""}`, title, style: width ? { width } : {} },
    ...options.map(([val, label, disabled]) => el("option", { value: val, selected: val === value, disabled: !!disabled }, label))) as HTMLSelectElement;
  s.addEventListener("change", () => change(s.value));
  return s;
}

/** "Chart Content" popover: chart type, studies/overlays and the comparison, each as plain buttons; `active`
 *  summarises what is on for the toolbar button. */
function contentPanel(v: View, intraday: boolean): { body: HTMLElement; active?: string } {
  const tails = v.ctx.tails;
  const go = (next: string[]) => { closePopover(); v.retail(next); };
  const toggle = (k: string) => go(tails.includes(k) ? tails.filter((x) => x !== k) : [...tails, k]);
  const vsAt = tails.indexOf("VS");
  const vs = vsAt >= 0 ? tails[vsAt + 1] : undefined;
  const noVs = vsAt >= 0 ? [...tails.slice(0, vsAt), ...tails.slice(vsAt + 2)] : tails;
  const vsInput = el("input", { placeholder: t("ticker (Enter)", "ticker (Enter)"), value: vs ?? "", class: "ct-vs",
                                title: t("Comparar com outro ativo", "Compare with another security") }) as HTMLInputElement;
  vsInput.addEventListener("keydown", (e) => {
    e.stopPropagation();
    if (e.key === "Enter") go(vsInput.value.trim() ? [...noVs, "VS", vsInput.value.trim().toUpperCase()] : noVs);
  });
  const chip = (label: string, title: string, on: boolean, click: () => void, disabled = false) => {
    const b = el("button", { class: `chip ${on ? "on" : ""}`, title, onclick: disabled ? undefined : click }, label) as HTMLButtonElement;
    if (disabled) { b.disabled = true; b.style.opacity = "0.4"; }
    return b;
  };
  const style = tails.includes("CANDLE") ? "CANDLE" : tails.includes("MTN") ? "MTN" : "LINE";
  const styles: [string, string, string][] = [["LINE", t("Linha", "Line"), t("Linha de preço", "Price line")],
    ["MTN", t("Montanha", "Mountain"), t("Linha com área preenchida", "Line with filled area")], ["CANDLE", "Candle", t("Candles", "Candles")]];
  const studies: [string, string, string, boolean][] = [
    ["ADJ", "ADJ", intraday ? t("Ajuste por proventos: só no gráfico diário", "Dividend adjustment: daily bars only")
                            : t("Série ajustada por proventos", "Dividend-adjusted series"), intraday],
    ...STUDIES.map(([k, label, pt, en]) => [k, label, t(pt, en), false] as [string, string, string, boolean])];
  const mode = vsMode(tails);
  const body = el("div", { class: "ct-pop-body" },
    el("div", { class: "ct-row" }, el("span", { class: "ct-lbl" }, t("Tipo", "Type")),
      ...styles.map(([k, label, title]) => chip(label, title, style === k, () => go([...tails.filter((x) => !STYLES.includes(x)), ...(k === "LINE" ? [] : [k])])))),
    el("div", { class: "ct-row" }, el("span", { class: "ct-lbl" }, t("Estudos", "Studies")),
      ...studies.map(([k, label, title, off]) => chip(label, title, !off && tails.includes(k), () => toggle(k), off))),
    el("div", { class: "ct-row" }, el("span", { class: "ct-lbl" }, t("Comparar", "Compare")), vsInput,
      ...(vs ? [chip(t("Base 100", "Base 100"), t("Ambos rebaseados a 100 no início: compara o desempenho", "Both rebased to 100 at the start: compares performance"),
                     mode === "B100", () => { saveVsMode("B100"); go([...tails.filter((x) => x !== "PX" && x !== "B100"), "B100"]); }),
                chip(t("Preço", "Price"), t("Preço real dos dois ativos no mesmo eixo", "Both securities' real prices on the same axis"),
                     mode === "PX", () => { saveVsMode("PX"); go([...tails.filter((x) => x !== "PX" && x !== "B100"), "PX"]); }),
                chip("×", t("Remover comparação", "Remove comparison"), false, () => go(noVs))] : [])));
  const on = [style !== "LINE" ? styles.find((x) => x[0] === style)![1] : null,
              ...studies.filter(([k, , , off]) => !off && tails.includes(k)).map((x) => x[1]),
              vs ? `VS ${vs}` : null].filter(Boolean);
  return { body, active: on.join(" · ") || undefined };
}

/** VS display: rebased to 100 (performance) or each price on its own axis. An explicit tail wins; otherwise the
 *  user's last choice, so picking "Preço" once makes it the default. */
function vsMode(tails: string[]): "PX" | "B100" {
  if (tails.includes("PX")) return "PX";
  if (tails.includes("B100")) return "B100";
  return load<string>("pbb.vsmode", "B100") === "PX" ? "PX" : "B100";
}
const saveVsMode = (m: "PX" | "B100") => save("pbb.vsmode", m);

/** Bar size in one dropdown: intraday intervals, then daily / weekly / monthly. */
function barChips(v: View, current: string): HTMLElement[] {
  const set = (tail: string) => v.retail([...v.ctx.tails.filter((x) => !BAR_TAILS.includes(x) && !PERIODS.includes(x) && !(x in IRANGES)), tail]);
  const names: Record<string, [string, string]> = { DAILY: ["Diário", "Daily"], WEEKLY: ["Semanal", "Weekly"], MONTHLY: ["Mensal", "Monthly"] };
  return [pick(t("Tamanho da barra", "Bar size"),
    [...INTERVALS.map(([tail, label]) => [tail, label.replace(/m$/, " Min").replace(/h$/, " Hora")] as [string, string]),
     ...FREQS.map(([tail]) => [tail, t(...names[tail])] as [string, string])],
    current, true, set)];
}

/** Intraday chart: brapi (Brazil, paid token) or exchange candles (crypto); refreshes every 60 s. */
async function renderIntraday(v: View, iv: (typeof INTERVALS)[number]) {
  const [tail, label, apiIv, defRange] = iv;
  const rangeTail = v.ctx.tails.find((x) => x in IRANGES) ?? defRange;
  const vsAt = v.ctx.tails.indexOf("VS");
  const vs = vsAt >= 0 ? v.ctx.tails[vsAt + 1] : undefined;
  const norm = !!vs && vsMode(v.ctx.tails) === "B100";
  const candle = v.ctx.tails.includes("CANDLE") && !norm;
  const mountain = v.ctx.tails.includes("MTN");
  v.tool.replaceChildren(
    ...Object.keys(IRANGES).map((r) => el("button", { class: `chip ${r === rangeTail ? "on" : ""}`,
      onclick: () => v.retail([...v.ctx.tails.filter((x) => !(x in IRANGES)), r]) }, r)),
    el("span", { style: { width: "6px" } }),
    ...barChips(v, tail));
  loading(v, "brapi / exchange");
  const q = qs({ interval: apiIv, range: IRANGES[rangeTail] });
  const url = `/api/bars/${v.ctx.security}?${q}`;
  const vsUrl = vs ? `/api/bars/${vs}?${q}` : null;
  try {
    const [d, dv] = await Promise.all([
      api(url, { signal: v.signal }),
      vsUrl ? api(vsUrl, { signal: v.signal }).catch((e) => ({ bars: [], error: String(e?.message ?? e) })) : Promise.resolve(null),
    ]);
    if (!d.bars.length) return emptyState(v, "Sem barras intradiárias no período (mercado fechado?)", "No intraday bars in this window (market closed?)");
    const shift = tzShift(settings.tz);
    const box = el("div", { class: "chart-box" });
    const legend = el("div", { class: "chart-legend" });
    const wrap = el("div", { class: "chart-wrap" }, legend, box);
    v.body.replaceChildren(wrap);
    const chart = makeChart(v, box);
    chart.applyOptions({ timeScale: { timeVisible: true, secondsVisible: false } });
    const main = candle
      ? chart.addSeries(CandlestickSeries, { upColor: cssVar("--up"), downColor: cssVar("--down"), borderVisible: false, wickUpColor: cssVar("--up"), wickDownColor: cssVar("--down") })
      : mountain ? chart.addSeries(AreaSeries, { lineColor: cssVar("--chart-line"), lineWidth: 1, priceLineVisible: false, ...MOUNTAIN })
      : chart.addSeries(LineSeries, { color: cssVar("--chart-line"), lineWidth: 1, priceLineVisible: false });
    const cmpLine = vs ? chart.addSeries(LineSeries, { color: "#9a9a9a", lineWidth: 1, lineStyle: 1, priceLineVisible: false, ...(norm ? {} : { title: vs }) }) : null;
    const studies = addStudies(chart, v.ctx.tails);
    let curBars: any[] = d.bars;
    const layer = attachDrawings({ v, chart, series: main, host: wrap, box, times: () => curBars.map((b: any) => b.time), scope: "I", enabled: !norm,
                                   disabledNote: t("Desenhos ficam ocultos no modo comparação (VS)", "Drawings are hidden in comparison (VS) mode") });
    const vol = chart.addSeries(HistogramSeries, { priceScaleId: "", priceFormat: { type: "volume" }, color: cssVar("--chart-volume"), lastValueVisible: false, priceLineVisible: false });
    vol.priceScale().applyOptions({ scaleMargins: { top: 0.88, bottom: 0 } });
    let pts: { time: Time; value: number }[] = [];
    // Times are UTC shifted into settings.tz, so format them as UTC.
    const hm = new Intl.DateTimeFormat(settings.lang === "en" ? "en-US" : "pt-BR", { timeZone: "UTC", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
    const tools = chartTools({ v, chart, series: main, wrap, box, legend, points: () => pts, content: contentPanel(v, true),
                               fmtTime: (x) => hm.format(new Date(Number(x) * 1000)),
                               valueLabel: norm ? t("Índice (100)", "Index (100)") : undefined });
    const paint = (data: any, cmp: any) => {
      const bars = data.bars;
      const tm = (b: any) => (b.time + shift) as Time;
      const b0 = bars[0].close;
      main.setData(bars.map((b: any) => (candle ? { time: tm(b), open: b.open, high: b.high, low: b.low, close: b.close }
        : { time: tm(b), value: norm ? (b.close / b0) * 100 : b.close })) as any);
      vol.setData(bars.map((b: any) => ({ time: tm(b), value: b.volume ?? 0 })));
      const cb = cmp?.bars ?? [];
      if (cmpLine && cb.length) cmpLine.setData(cb.map((b: any) => ({ time: tm(b), value: norm ? (b.close / cb[0].close) * 100 : b.close })));
      studies(bars.map((b: any) => ({ time: tm(b), value: norm ? (b.close / b0) * 100 : b.close })));
      curBars = bars;
      pts = bars.map((b: any) => ({ time: tm(b), value: norm ? (b.close / b0) * 100 : b.close }));
      layer.refresh();
      tools.refresh();
      const last = bars[bars.length - 1], first = bars[0];
      const chg = last.close / first.open - 1;
      const at = new Intl.DateTimeFormat(settings.lang === "en" ? "en-US" : "pt-BR", { timeZone: settings.tz, day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }).format(new Date(last.time * 1000));
      const cmpPart = !vs ? null : cb.length
        ? el("span", {}, "   ", el("span", { style: { borderTop: "2px dotted #aaa", display: "inline-block", width: "14px", verticalAlign: "middle", marginRight: "4px" } }),
            `${secLabel(vs!)}  ${num(cb[cb.length - 1].close)} `, signedPct(cb[cb.length - 1].close / cb[0].close - 1))
        : el("span", { class: "down" }, `   ${vs}: ${cmp?.error ?? t("sem barras", "no bars")}`);
      fill(legend,
        el("span", { style: { background: "var(--chart-line)", display: "inline-block", width: "8px", height: "8px", marginRight: "4px" } }),
        `${secLabel(v.ctx.security!)} · ${label} · ${num(last.close)} `, el("span", { class: signClass(chg) }, `${chg > 0 ? "+" : ""}${num(chg * 100, 2)}%`),
        cmpPart,
        el("div", { class: "muted" }, `${data.source}${data.note ? ` (${data.note})` : ""}${norm ? ` · ${t("base: rebaseado a 100", "base: rebased to 100")}` : vs ? ` · ${t("preço (mesmo eixo)", "price (same axis)")}` : ""} · ${t("última barra", "last bar")} ${at} · ${bars.length} ${t("barras", "bars")}`));
      v.status({ source: data.source, ingested: new Date(data.fetched_at * 1000).toISOString(), base: `${label} · ${rangeTail}`, badge: "fresh", badgeText: t("ao vivo 60 s", "live 60 s") });
    };
    paint(d, dv);
    chart.timeScale().fitContent();
    if (vs && !norm) main.applyOptions({ title: v.ctx.security });
    v.setExport(() => ({ name: `${v.ctx.security}_${label}`, header: ["time_utc", "open", "high", "low", "close", "volume"],
      rows: d.bars.map((b: any) => [new Date(b.time * 1000).toISOString(), b.open, b.high, b.low, b.close, b.volume]) }));
    const timer = setInterval(async () => {
      try {
        paint(await api(url), vsUrl ? await api(vsUrl).catch(() => dv) : null);
      } catch { /* keep last data */ }
    }, 60_000);
    v.onDispose(() => clearInterval(timer));
  } catch (e) {
    showError(v, e);
  }
}

// ------------------------------------------------------------------ SERIES
register({
  name: "SERIES",
  title: ["Série temporal", "Time series"],
  tails: PERIODS,
  usage: "SERIES SGS:<código> | FRED:<id> | IPEA:<código> | IMF:<indicador>.<país> | PTAX:<moeda> | ECB:<moeda> [período]",
  help: [
    "Gráfico de uma série macro: SGS do Banco Central (ex.: SGS:432 Selic meta, SGS:13522 IPCA 12m), FRED (exige FRED_API_KEY), Ipeadata (IPEA:PRECOS12_IPCA12), WEO do FMI (IMF:NGDP_RPCH.BRA, com projeções), fechamentos PTAX (PTAX:EUR) e referências do BCE (ECB:BRL). Use ECON para buscar séries.",
    "Chart of a macro series: BCB SGS (e.g. SGS:432 Selic target, SGS:13522 IPCA 12m), FRED (needs FRED_API_KEY), Ipeadata (IPEA:PRECOS12_IPCA12), IMF WEO (IMF:NGDP_RPCH.BRA, with projections), PTAX closings (PTAX:EUR) and ECB reference rates (ECB:BRL). Use ECON to search for series.",
  ],
  async render(v) {
    const id = v.ctx.tails.find((x) => x.includes(":"));
    if (!id) return emptyState(v, "Informe a série, ex.: SERIES SGS:432", "Give a series id, e.g. SERIES SGS:432", ["SERIES SGS:432", "SERIES SGS:1"]);
    const period = v.ctx.tails.find((x) => PERIODS.includes(x)) ?? "5Y";
    periodChips(v, period);
    loading(v, id.split(":")[0]);
    try {
      const years = period === "MAX" ? 25 : Math.max(1, Math.ceil(Number(period.slice(0, -1)) / (period.endsWith("M") ? 12 : 1)) || 1);
      const s = await api(`/api/series/${encodeURIComponent(id)}?${qs({ years })}`, { signal: v.signal });
      const from = cutoff(period);
      const obs = s.obs.filter((o: any) => o.date >= from && o.value !== null);
      if (!obs.length) return emptyState(v, "Série sem observações no período", "No observations in this period");
      v.subtitle(`${s.label} (${s.unit})`);
      const box = el("div", { class: "chart-box" });
      const last = obs[obs.length - 1];
      v.body.replaceChildren(el("div", { class: "chart-wrap" },
        el("div", { class: "chart-legend" }, `${s.label} · ${num(last.value, 4)} ${s.unit} · ${date(last.date)} · ${s.source}`), box));
      const chart = makeChart(v, box);
      const line = chart.addSeries(LineSeries, { color: cssVar("--editable"), lineWidth: 2, priceFormat: { type: "price", precision: 4, minMove: 0.0001 } });
      line.setData(obs.map((o: any) => ({ time: o.date as Time, value: o.value })));
      chart.timeScale().fitContent();
      v.setExport(() => ({ name: id.replace(":", "_"), header: ["date", "value"], rows: obs.map((o: any) => [o.date, o.value]) }));
      v.status({ source: s.source, event: last.date, ingested: s.ingested_at, base: s.unit, ...sourceBadge(s.source, s.ingested_at, 60 * 12, s.stale) });
    } catch (e) {
      showError(v, e);
    }
  },
});

// ------------------------------------------------------------------ MACRO
register({
  name: "MACRO",
  title: ["Monitor macro", "Macro monitor"],
  tails: ["BR", "US"],
  aliases: ["ECO"],
  usage: "MACRO BR | MACRO US",
  help: [
    "Painel de indicadores: BR via SGS/BCB (Selic, CDI, IPCA, IGP-M, PTAX, reservas, IBC-Br); US via FRED (requer chave gratuita em FRED_API_KEY). Cada bloco mostra data do evento, horário de ingestão e selo de atualização. Clique para abrir o gráfico.",
    "Indicator board: BR via BCB SGS (Selic, CDI, IPCA, IGP-M, PTAX, reserves, IBC-Br); US via FRED (free key in FRED_API_KEY). Each tile shows event date, ingestion time and a freshness badge. Click to chart.",
  ],
  async render(v) {
    const region = v.ctx.tails[0] === "US" ? "US" : "BR";
    v.tool.replaceChildren(...["BR", "US"].map((r) =>
      el("button", { class: `chip ${r === region ? "on" : ""}`, onclick: () => v.retail([r]) }, r)));
    loading(v, region === "BR" ? "BCB SGS" : "FRED");
    try {
      const d = await api(`/api/macro/${region}`, { signal: v.signal });
      const tiles = d.tiles.map((x: any) => {
        if (x.error) {
          return el("div", { class: "tile", style: { borderColor: "var(--down)" } },
            el("div", { class: "t" }, x.id), el("div", { class: "m", style: { whiteSpace: "normal" } }, x.error));
        }
        const delta = x.last && x.prev ? x.last.value - x.prev.value : null;
        const fresh = sourceBadge(x.source, x.ingested_at, 60 * 12, x.stale);
        return el("div", { class: "tile", tabindex: "0", title: `${x.id} · ${t("ingerido", "ingested")} ${x.ingested_at ?? "—"}`,
                           onclick: () => v.run(`SERIES ${x.id}`), onkeydown: (e: KeyboardEvent) => e.key === "Enter" && v.run(`SERIES ${x.id}`) },
          el("div", { class: "t" }, `${x.label} · ${x.unit}`),
          el("div", { class: "m" },
            el("span", { class: "v" }, x.last ? num(x.last.value, x.unit.includes("mi") || x.unit === "índice" ? 1 : x.unit.includes("R$") ? 4 : 2) : "—"),
            sparkline(x.spark, 70, 22)),
          el("div", { class: "m" },
            el("span", { class: signClass(delta) }, delta !== null ? `${delta >= 0 ? "+" : ""}${num(delta, 2)}` : ""),
            el("span", {}, x.last ? date(x.last.date) : ""),
            el("span", { class: `badge ${fresh.badge}` }, fresh.badgeText ?? "")));
      });
      fill(v.body, el("div", { class: "tiles" }, tiles),
        region === "BR" ? el("div", { class: "note" }, t("Expectativas: FOCUS · câmbio cruzado e PTAX: CROSS · mais séries e outros países: ECON · agenda de divulgações: CAL.",
                                                         "Expectations: FOCUS · cross rates and PTAX: CROSS · more series and other countries: ECON · release calendar: CAL.")) : null);
      v.setExport(() => ({ name: `macro_${region}`, header: ["id", "label", "unit", "date", "value", "source", "ingested_at"],
        rows: d.tiles.filter((x: any) => x.last).map((x: any) => [x.id, x.label, x.unit, x.last.date, x.last.value, x.source, x.ingested_at]) }));
      const ing = d.tiles.map((x: any) => x.ingested_at).filter(Boolean).sort()[0];
      const src = d.tiles[0]?.source ?? "";
      v.status({ source: src, ingested: ing, ...sourceBadge(src, ing, 60 * 12) });
    } catch (e) {
      showError(v, e);
    }
  },
});
