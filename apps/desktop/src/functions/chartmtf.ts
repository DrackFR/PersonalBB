// CHART MTF (multi-timeframe): the same security in side-by-side mini charts on different bar sizes — by default
// D | W | M, or 5MIN | 1H | D when the chart is intraday — each with its own label, candles, MA20 and last-price tag,
// and the crosshair synced across them (the bar that covers the hovered time, where that time exists in the frame).
// Daily/weekly/monthly come from one /api/prices call (W and M resampled as on CHART); intraday frames use the same
// /api/bars endpoint and ranges as CHART's intraday renderer and refresh every 60 s like it.
import {
  CandlestickSeries, LineSeries, type IChartApi, type ISeriesApi, type MouseEventParams, type Time,
} from "lightweight-charts";
import { api, qs } from "../api";
import type { PricesV1 } from "../contracts.gen";
import { num, signClass, t } from "../format";
import { secLabel } from "../panels";
import { settings } from "../state";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge } from "../ui";
import { cssVar, cutoff, makeChart, resample } from "./charts";
import "./chartreplay.css";

/** Intraday frames: api interval, api range (CHART's default range for that bar size), minutes per bar, labels. */
const INTRA: Record<string, [api: string, range: string, min: number, label: string]> = {
  "1MIN": ["1m", "1d", 1, "1 min"], "2MIN": ["2m", "1d", 2, "2 min"], "5MIN": ["5m", "5d", 5, "5 min"],
  "15MIN": ["15m", "5d", 15, "15 min"], "30MIN": ["30m", "1mo", 30, "30 min"], "1H": ["1h", "1mo", 60, "1 h"],
  "90MIN": ["90m", "3mo", 90, "90 min"],
};
/** Daily frames: window shown (CHART's defaults per bar size), seconds per bar, labels. */
const DAILY: Record<string, [period: string, secs: number, pt: string, en: string]> = {
  D: ["1Y", 86400, "Diário", "Daily"], W: ["5Y", 7 * 86400, "Semanal", "Weekly"], M: ["MAX", 31 * 86400, "Mensal", "Monthly"],
};
const RANGES: Record<string, string> = { "1D": "1d", "5D": "5d", "1M": "1mo", "3M": "3mo" };
const ALIAS: Record<string, string> = { DAILY: "D", WEEKLY: "W", MONTHLY: "M" };
const MA_N = 20;

/** Default frames for a CHART tail list: 5MIN | 1H | D with an intraday bar size, else D | W | M. */
export function defaultMtfFrames(tails: string[]): string[] {
  return tails.some((x) => x in INTRA) ? ["5MIN", "1H", "D"] : ["D", "W", "M"];
}

/** Seconds to add to a UTC timestamp so the chart's UTC axis reads in `tz` (same as CHART's intraday axis). */
function tzShift(tz: string, at = Date.now()): number {
  const p = Object.fromEntries(new Intl.DateTimeFormat("en-US", { timeZone: tz, hourCycle: "h23", year: "numeric", month: "2-digit",
    day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" }).formatToParts(new Date(at)).map((x) => [x.type, x.value]));
  const local = Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute, +p.second);
  return Math.round((local - Math.floor(at / 1000) * 1000) / 1000);
}

interface Bar { time: Time; secs: number; open: number; high: number; low: number; close: number; volume?: number | null }
interface Frame {
  key: string;
  label: string;
  dur: number;          // nominal seconds per bar (crosshair overlap test)
  intraday: boolean;
  bars: Bar[];          // what is drawn (the frame's window)
  source: string;
  ingested?: string | null;
  error?: string;
  chart?: IChartApi;
  main?: ISeriesApi<any>;
  ma?: ISeriesApi<any>;
  avg?: (number | null)[]; // daily frames: MA20 warmed up on the whole history, aligned to `bars`
  head?: HTMLElement;
}

function sma(v: number[], n: number): (number | null)[] {
  let sum = 0;
  return v.map((x, i) => {
    sum += x;
    if (i >= n) sum -= v[i - n];
    return i >= n - 1 ? sum / n : null;
  });
}

/** Frames are bar sizes, each with its own window when one is given: "5MIN-5D", "D-2Y". */
export async function renderMtf(v: View, frames: string[]): Promise<void> {
  const asked = (frames.length ? frames : defaultMtfFrames(v.ctx.tails)).map((f) => { const [k, span] = f.split("-"); return { k: ALIAS[k] ?? k, span }; }).filter((f) => f.k in INTRA || f.k in DAILY);
  const spanOf = new Map(asked.map((f) => [f.k, f.span]));
  const keys = [...new Set(asked.map((f) => f.k))];
  if (!keys.length) return emptyState(v, "MTF: nenhum timeframe válido", "MTF: no valid timeframe", ["PETR4 CHART MTF"]);
  const sec = v.ctx.security!;
  const needDaily = keys.some((k) => k in DAILY);
  const intraKeys = keys.filter((k) => k in INTRA);
  loading(v, [needDaily ? "brapi / COTAHIST" : "", intraKeys.length ? "brapi / exchange" : ""].filter(Boolean).join(" · "));
  const shift = tzShift(settings.tz);
  const barsUrl = (k: string) => `/api/bars/${encodeURIComponent(sec)}?${qs({ interval: INTRA[k][0], range: RANGES[spanOf.get(k) ?? ""] ?? INTRA[k][1] })}`;
  // The chart's own axis is UTC shifted into settings.tz, so `secs` is wall-clock-as-UTC for intraday and UTC midnight
  // for daily bars: both on one scale for the crosshair sync.
  const intraBars = (d: any): Bar[] => (d?.bars ?? []).filter((b: any) => b.close != null).map((b: any) => ({
    time: (b.time + shift) as Time, secs: b.time + shift, open: b.open ?? b.close, high: b.high ?? b.close, low: b.low ?? b.close,
    close: b.close, volume: b.volume }));

  try {
    const [daily, ...intra] = await Promise.all([
      needDaily ? api<PricesV1>(`/api/prices/${encodeURIComponent(sec)}`, { signal: v.signal }) : Promise.resolve(null),
      ...intraKeys.map((k) => api(barsUrl(k), { signal: v.signal }).catch((e) => ({ bars: [], error: String(e?.message ?? e) }))),
    ]);
    const dailyAll = (daily?.bars ?? []).filter((b: any) => b.close != null);
    const fr: Frame[] = keys.map((k) => {
      if (k in INTRA) {
        const d: any = intra[intraKeys.indexOf(k)];
        const bars = intraBars(d);
        return { key: k, label: INTRA[k][3], dur: INTRA[k][2] * 60, intraday: true, bars, source: d.source ?? "",
                 ingested: d.fetched_at ? new Date(d.fetched_at * 1000).toISOString() : null,
                 error: bars.length ? undefined : d.error ?? t("Sem barras intradiárias no período (mercado fechado?)", "No intraday bars in this window (market closed?)") };
      }
      const [dflt, secs, pt, en] = DAILY[k];
      const period = spanOf.get(k) || dflt;
      const rs = k === "D" ? dailyAll : resample(dailyAll, k === "W" ? "WEEKLY" : "MONTHLY");
      const from = cutoff(period);
      const bars: Bar[] = rs.filter((b: any) => b.date >= from).map((b: any) => ({
        time: b.date as Time, secs: Date.parse(`${b.date}T00:00:00Z`) / 1000, open: b.open ?? b.close, high: b.high ?? b.close,
        low: b.low ?? b.close, close: b.close, volume: b.volume }));
      // MA20 on the whole history, so the window starts with the average already warmed up.
      const avg = sma(rs.map((b: any) => b.close), MA_N).slice(rs.length - bars.length);
      return { key: k, avg, label: t(pt, en), dur: secs, intraday: false, bars, source: (daily?.sources ?? []).join(" + "), ingested: daily?.ingested_at,
               error: bars.length ? undefined : t(`Sem preços para ${sec}`, `No prices for ${sec}`) };
    });
    if (fr.every((f) => f.error)) return emptyState(v, `Sem dados para ${sec}: ${fr[0].error}`, `No data for ${sec}: ${fr[0].error}`);

    const grid = el("div", { class: "mtf-grid", style: { gridTemplateColumns: `repeat(${fr.length}, minmax(0, 1fr))` } });
    v.body.replaceChildren(el("div", { class: "mtf" }, grid));
    for (const f of fr) {
      f.head = el("div", { class: "mtf-h" });
      const box = el("div", { class: "mtf-box" });
      grid.append(el("div", { class: "mtf-cell" }, f.head, f.error ? el("div", { class: "mtf-na" }, f.error) : box));
      if (f.error) { fill(f.head, el("span", { class: "mtf-tk" }, `${secLabel(sec)} · ${f.label}`)); continue; }
      const chart = makeChart(v, box);
      chart.applyOptions({ layout: { fontSize: 10 }, timeScale: { timeVisible: f.intraday, secondsVisible: false },
                           rightPriceScale: { tickMarkDensity: 4 } });
      f.chart = chart;
      paint(f);
      chart.timeScale().fitContent();
    }

    // Crosshair sync: the hovered bar's span [x0, x1) picks, in each other frame, the last bar that starts before x1,
    // if it overlaps the span (a finer frame lands on the bar that closes the coarse one; a coarser one on its container).
    let syncing = false;
    const live = fr.filter((f) => f.chart);
    for (const src of live) {
      src.chart!.subscribeCrosshairMove((p: MouseEventParams) => {
        if (syncing) return;
        syncing = true;
        try {
          const i = p.logical == null || !p.point ? -1 : Math.round(p.logical);
          const b = src.bars[i];
          for (const dst of live) {
            if (dst === src) continue;
            if (!b) { dst.chart!.clearCrosshairPosition(); continue; }
            const x0 = b.secs, x1 = Math.min(src.bars[i + 1]?.secs ?? Infinity, x0 + src.dur);
            const j = lastBefore(dst.bars, x1);
            const end = j < 0 ? -Infinity : Math.min(dst.bars[j + 1]?.secs ?? Infinity, dst.bars[j].secs + dst.dur);
            if (j < 0 || end <= x0) dst.chart!.clearCrosshairPosition();
            else dst.chart!.setCrosshairPosition(dst.bars[j].close, dst.bars[j].time, dst.main!);
          }
        } finally {
          syncing = false;
        }
      });
    }

    const ok = fr.filter((f) => !f.error);
    const lastAt = (f: Frame) => (f.intraday ? new Date((f.bars[f.bars.length - 1].secs - shift) * 1000).toISOString() : String(f.bars[f.bars.length - 1].time));
    const status = () => {
      const src = [...new Set(ok.map((f) => f.source).filter(Boolean))].join(" + ");
      const ing = ok.map((f) => f.ingested).filter(Boolean).sort()[0] as string | undefined;
      const anyIntra = ok.some((f) => f.intraday);
      v.status({ source: src, event: lastAt(ok[0]), ingested: ing, base: `MTF ${fr.map((f) => f.label).join(" | ")}`,
                 ...(anyIntra ? { badge: "fresh" as const, badgeText: t("ao vivo 60 s", "live 60 s") }
                              : sourceBadge(src, ing, 60 * 24, (daily?.errors ?? []).length > 0)) });
    };
    status();
    v.setExport(() => ({ name: `${sec}_MTF`, header: ["frame", "time", "open", "high", "low", "close", "volume"],
      rows: ok.flatMap((f) => f.bars.map((b) => [f.key, f.intraday ? new Date((b.secs - shift) * 1000).toISOString() : String(b.time),
                                                  b.open, b.high, b.low, b.close, b.volume ?? null])) }));

    // Intraday frames refresh like CHART's intraday renderer; a failed fetch keeps the last data. The view's signal
    // aborts a fetch in flight when the panel moves on, so neither paint nor the status line runs after that.
    const liveIntra = ok.filter((f) => f.intraday);
    if (liveIntra.length) {
      const timer = setInterval(async () => {
        for (const f of liveIntra) {
          if (v.signal.aborted) return;
          try {
            const d = await api(barsUrl(f.key), { signal: v.signal });
            if (v.signal.aborted) return;
            const bars = intraBars(d);
            if (!bars.length) continue;
            f.bars = bars;
            f.source = d.source ?? f.source;
            if (d.fetched_at) f.ingested = new Date(d.fetched_at * 1000).toISOString();
            paint(f);
          } catch { /* keep last data */ }
        }
        if (!v.signal.aborted) status();

      }, 60_000);
      v.onDispose(() => clearInterval(timer));
    }

    function paint(f: Frame) {
      const chart = f.chart!;
      const ohlc = f.bars.some((b) => b.high !== b.low);
      if (!f.main) {
        f.main = ohlc
          ? chart.addSeries(CandlestickSeries, { upColor: cssVar("--chart-candle-up"), downColor: cssVar("--chart-candle-down"), borderVisible: false,
                                                 wickUpColor: cssVar("--chart-candle-up"), wickDownColor: cssVar("--chart-candle-down") })
          : chart.addSeries(LineSeries, { color: cssVar("--chart-line"), lineWidth: 1 });
        f.ma = chart.addSeries(LineSeries, { color: cssVar("--series-2"), lineWidth: 1, title: `MA${MA_N}`,
                                             priceLineVisible: false, crosshairMarkerVisible: false });
      }
      f.main.setData(f.bars.map((b) => (ohlc ? { time: b.time, open: b.open, high: b.high, low: b.low, close: b.close }
                                             : { time: b.time, value: b.close })) as any);
      // Intraday: MA20 over the fetched window (the warm-up is the first 19 bars, as on CHART intraday).
      const ma: (number | null)[] = f.avg ?? sma(f.bars.map((b) => b.close), MA_N);
      f.ma!.setData(f.bars.flatMap((b, i) => (ma[i] == null ? [] : [{ time: b.time, value: ma[i] as number }])));
      const last = f.bars[f.bars.length - 1], first = f.bars[0];
      const chg = last.close / (f.intraday ? first.open || first.close : first.close) - 1;
      const maLast = ma[ma.length - 1];
      fill(f.head!,
        el("span", { class: "mtf-tk" }, `${secLabel(sec)} · ${f.label}`),
        el("span", { class: "mtf-px" }, num(last.close)),
        el("span", { class: signClass(chg) }, `${chg > 0 ? "+" : ""}${num(chg * 100, 2)}%`),
        maLast != null ? el("span", { class: "mtf-ma" }, `MA${MA_N} ${num(maLast)}`) : null,
        el("span", { class: "mtf-n muted", title: f.source }, `${f.bars.length} ${t("barras", "bars")}`));
    }
  } catch (e) {
    showError(v, e);
  }
}

/** Index of the last bar starting strictly before x (bars sorted by time), or −1. */
function lastBefore(bars: Bar[], x: number): number {
  let lo = 0, hi = bars.length - 1, ans = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (bars[mid].secs < x) { ans = mid; lo = mid + 1; } else hi = mid - 1;
  }
  return ans;
}
