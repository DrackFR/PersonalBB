// Key Events and News of CHART / SERIES: small lettered badges on the time axis of the price pane — E earnings, D dividends,
// S splits, R rating changes, F filings, I insiders, M macro releases — and, with News on, a count per bar over them. Hover
// lists what happened; a click opens it (the filing, ERN, DIV, ANR, INS, CAL, the story). Dividends and splits come with the
// prices; the rest from GET /api/chart/events, one request per type so that a slow or failing one never hides the others.
// News of a B3 equity add brapi v2's ranked stories (importance >= 3; 4-5 drawn as alerts).
// What a source does not cover is said in the note under the badges, never drawn.
import type { IChartApi, ISeriesApi, Time } from "lightweight-charts";
import { api, qs } from "../api";
import { bilingual, date, num, t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import type { View } from "../types";
import { el } from "../ui";
import { chartDefaults, type EventPrefs } from "./chartdefaults";
import { EVENT_TYPES } from "./chartdlg";
import { canView, openDoc } from "./docview";

export interface ChartEvent {
  date: string; type: string; title: string | string[]; at?: string | null; link?: string | null; upcoming?: boolean; status?: string; alert?: boolean;
  category?: string; publisher?: string; also?: number; detail?: Record<string, any>;
}
interface Answer { events: ChartEvent[]; source: string; notes: string[]; applies: boolean }

const LETTER: Record<string, string> = { ...Object.fromEntries(EVENT_TYPES.map(([k, l]) => [k, l])), news: "N" };

export interface EventsOpts {
  v: View; chart: IChartApi; wrap: HTMLElement; box: HTMLElement;
  id: string;
  /** Macro subject (a series, an index, a currency): macro releases instead of a company's events. */
  macro: boolean;
  /** Every bar: its chart time, the last calendar day it covers (ISO) and its high on the chart's scale, ascending. */
  bars: () => { time: Time; day: string; high?: number | null }[];
  range: { from: string; to: string };
  dividends: { date: string; title: string }[];
  splits: { date: string; title: string }[];
  types: () => EventPrefs;
  /** The main price series: with it (and a bar's high) the badges float over the bars, joined to the high by a stem. */
  series?: ISeriesApi<any>;
  /** "floating" (default) over the bars' highs, or "axis": the strip at the bottom of the price pane. */
  eventStyle?: "floating" | "axis";
}

export interface EventsLayer {
  setEvents(on: boolean): void;
  setNews(on: boolean): void;
  refresh(): void;
  /** What is on a bar, for the tracking readout. */
  at(time: Time): ChartEvent[];
  /** Everything loaded, for the table. */
  all(): ChartEvent[];
}

const key = (x: Time) => String(typeof x === "object" ? `${x.year}-${String(x.month).padStart(2, "0")}-${String(x.day).padStart(2, "0")}` : x);
const textOf = (x: string | string[]) => (Array.isArray(x) ? t(x[0] ?? "", x[1] ?? "") : x);

/** One line of an event for a tooltip or a menu. */
export function eventText(e: ChartEvent): string {
  const d = e.detail ?? {};
  const pct = (x: unknown) => (typeof x === "number" ? `${x > 0 ? "+" : ""}${num(x * 100, 1)}%` : "");
  const extra = e.type === "earnings"
    ? [d.eps != null ? `${t("LPA", "EPS")} ${num(d.eps)}${d.est != null ? ` (${t("consenso", "est.")} ${num(d.est)})` : ""}` : "", d.surprise != null ? `${t("surpresa", "surprise")} ${pct(d.surprise)}` : "",
       d.day0 != null ? `${t("reação", "reaction")} ${pct(d.day0)}` : "", e.upcoming ? `${t("previsto", "expected")}${e.status ? ` (${e.status})` : ""}` : ""]
    : e.type === "ratings" ? [d.target ? `${t("alvo", "target")} ${num(d.target)}` : ""]
    : e.type === "insiders" ? [`${t("compras", "buys")} ${num(d.buy ?? 0, 0)} · ${t("vendas", "sells")} ${num(d.sell ?? 0, 0)} ${d.currency ?? ""}`]
    : e.type === "macro" ? [d.actual?.value != null ? `${t("atual", "actual")} ${num(d.actual.value)}` : "", d.consensus?.value != null ? `${t("consenso", "cons.")} ${num(d.consensus.value)}` : "",
       d.prior?.value != null ? `${t("anterior", "prior")} ${num(d.prior.value)}` : ""]
    : e.type === "news" ? [e.publisher ?? "", e.also ? `+${e.also}` : "",
       // brapi v2 stories: importance 1-5 and event type (chartfields.brapi_news_events)
       d.importance != null ? `${t("importância", "importance")} ${d.importance}/5` : "", d.event_type ? String(d.event_type).replace(/_/g, " ") : ""]
    : [e.category ?? ""];
  const name = EVENT_TYPES.find(([k]) => k === e.type);
  const head = ["filings", "ratings", "macro", "news"].includes(e.type) ? "" : `${name ? t(name[2], name[3]) : e.type}: `;
  const tail = extra.filter(Boolean).join(" · ");
  return `${head}${textOf(e.title)}${tail ? ` · ${tail}` : ""}`;
}

export function attachEvents(o: EventsOpts): EventsLayer {
  const { v, chart, wrap, box } = o;
  const defs = chartDefaults();
  const size = defs.eventSize === "S" ? 10 : defs.eventSize === "M" ? 12 : 14;
  const layer = el("div", { class: "ce-layer", "aria-label": t("Eventos", "Events") });
  const note = el("div", { class: "ce-note", hidden: true });
  wrap.append(layer, note);
  let events = false, news = false;
  const data = new Map<string, Answer>();
  const loading = new Set<string>();
  let byBar = new Map<string, ChartEvent[]>();

  /** The bar an event lands on: the first one that reaches its day (a holiday's goes to the next session); none before the
   *  first bar (by more than one bar) or after the last. */
  const barOf = (day: string): Time | null => {
    const bars = o.bars();
    if (!bars.length) return null;
    let lo = 0, hi = bars.length - 1;
    if (day > bars[hi].day) return null;
    while (lo < hi) { const m = (lo + hi) >> 1; if (bars[m].day >= day) hi = m; else lo = m + 1; }
    if (lo === 0 && day < bars[0].day) {
      const gap = bars.length > 1 ? Date.parse(bars[1].day) - Date.parse(bars[0].day) : 86_400_000;
      if (Date.parse(bars[0].day) - Date.parse(day) >= Math.max(gap, 86_400_000)) return null;
    }
    return bars[lo].time;
  };

  const load = (type: string) => {
    if (data.has(type) || loading.has(type)) return;
    loading.add(type);
    api<Answer>(`/api/chart/events/${encodeURIComponent(o.id)}?${qs({ type, start: o.range.from, end: o.range.to })}`, { signal: v.signal, timeoutMs: 90_000 })
      .then((d) => { data.set(type, d); })
      .catch((e) => { if (e?.name !== "AbortError") data.set(type, { events: [], source: "", notes: [String(e?.message ?? e)], applies: true }); })
      .finally(() => { loading.delete(type); if (!v.signal.aborted) rebuild(); });
  };
  const wanted = () => {
    const on = o.types();
    const kinds = o.macro ? ["macro"] : ["earnings", "ratings", "filings", "insiders"];
    return { remote: events ? kinds.filter((k) => on[k as keyof EventPrefs]) : [], div: events && !o.macro && on.dividends, split: events && !o.macro && on.splits };
  };
  const list = (): ChartEvent[] => {
    const w = wanted();
    return [
      ...w.remote.flatMap((k) => data.get(k)?.events ?? []),
      ...(w.div ? o.dividends.map((d) => ({ ...d, type: "dividends" })) : []),
      ...(w.split ? o.splits.map((d) => ({ ...d, type: "splits" })) : []),
      ...(news ? data.get("news")?.events ?? [] : []),
    ];
  };

  function rebuild() {
    byBar = new Map();
    for (const e of list()) {
      const time = barOf(e.date.slice(0, 10));
      if (time === null) continue;
      const k = key(time);
      const at = byBar.get(k);
      if (at) at.push(e); else byBar.set(k, [e]);
    }
    const notes = [...wanted().remote, ...(news ? ["news"] : [])].flatMap((k) => {
      const a = data.get(k);
      const name = EVENT_TYPES.find(([x]) => x === k);
      const head = k === "news" ? t("Notícias", "News") : name ? t(name[2], name[3]) : k;
      return a ? a.notes.map((x) => `${head}: ${bilingual(x)}`) : loading.has(k) ? [`${head}: ${t("carregando…", "loading…")}`] : [];
    });
    const next = wanted().remote.includes("earnings") ? data.get("earnings")?.events.filter((e) => e.upcoming).sort((a, b) => a.date.localeCompare(b.date))[0] : undefined;
    if (next) notes.unshift(`${t("Próximo resultado", "Next earnings")}: ${date(next.date)}${next.status ? ` (${next.status})` : ""}`);
    const text = [...new Set(notes)].join(" · ");
    note.hidden = !text;
    note.textContent = text;
    note.title = text;
    paint();
  }

  // ---- the badges, laid out at the bottom of the price pane for the bars on screen
  let frame = 0;
  const paint = () => {
    frame = 0;
    if (v.signal.aborted) return;
    if (!byBar.size) { layer.replaceChildren(); return; }
    let left = 0;
    try { left = chart.priceScale("left").width(); } catch { /* no left axis */ }
    const hr = wrap.getBoundingClientRect(), br = box.getBoundingClientRect();
    const paneTop = br.top - hr.top, paneH = chart.paneSize(0).height;
    const base = paneTop + paneH - 14, x0 = br.left - hr.left + left;
    const ts = chart.timeScale(), width = ts.width();
    const nodes: HTMLElement[] = [];
    const used = new Map<number, number>();  // badges already in a 14-px column
    const floating = o.eventStyle !== "axis" && !!o.series;
    for (const b of o.bars()) {
      const on = byBar.get(key(b.time));
      if (!on) continue;
      const x = ts.timeToCoordinate(b.time);
      if (x === null || x < -2 || x > width + 2) continue;
      // Floating: over the bar's high (the terminal's lettered flags), stacked upwards; otherwise the strip on the time axis.
      let highY: number | null = null;
      if (floating && b.high != null && Number.isFinite(b.high)) {
        try { highY = o.series!.priceToCoordinate(b.high); } catch { highY = null; }
        if (highY !== null && (!Number.isFinite(highY) || highY < 0 || highY > paneH)) highY = null;
      }
      let stack = 0;
      for (const type of [...new Set(on.map((e) => e.type))].sort((p, q) => Number(p === "news") - Number(q === "news"))) {
        const mine = on.filter((e) => e.type === type);
        let top: number;
        if (highY !== null) {
          const row = stack++;
          if (row > 5) continue;
          top = paneTop + Math.min(Math.max(highY - 20 - row * 16, 4), Math.max(4, paneH - 18));
          // The dashed leader from under the lowest badge down to the high.
          const from = top + 14, to = paneTop + highY - 1;
          if (row === 0 && to - from >= 2) nodes.push(el("div", { class: "ce-stem", "data-t": type, "aria-hidden": "true", style: { left: `${Math.round(x0 + x)}px`, top: `${from}px`, height: `${to - from}px` } }));
        } else {
          const col = Math.round(x / size), row = used.get(col) ?? 0;
          if (row > 5) continue;
          used.set(col, row + 1);
          top = base - row * size;
        }
        const n: HTMLElement = el("button", { type: "button", class: `ce-b${highY !== null ? " fl" : ""}${mine.some((e) => e.alert) ? " al" : ""}${mine.some((e) => e.upcoming) ? " up" : ""}`, "data-t": type,
          style: { left: `${x0 + x - size / 2}px`, top: `${top}px`, width: size + "px", height: size + "px", fontSize: size - 4 + "px",
            ...(on.length > 1 ? { backgroundColor: defs.collision } : {}) },
          title: [date(b.day), ...mine.slice(0, 8).map(eventText), mine.length > 8 ? `… +${mine.length - 8}` : ""].filter(Boolean).join("\n"),
          onclick: () => openMenu(n, items(mine), { plain: true, cls: "fa-menu" }) }, type === "news" && mine.length > 1 ? String(Math.min(99, mine.length)) : LETTER[type] ?? "·");
        nodes.push(n);
      }
    }
    layer.replaceChildren(...nodes);
  };
  const redraw = () => { if (!frame) frame = requestAnimationFrame(() => { frame = requestAnimationFrame(paint); }); };

  const back = () => v.retail(v.ctx.tails);
  const items = (on: ChartEvent[]): MenuItem[] => on.slice(0, 40).map((e, i): MenuItem => ({
    label: eventText(e).slice(0, 130), ...(i ? {} : { head: date(e.date) }),
    run: () => {
      if (!e.link && e.type === "news" && defs.newsLP && !document.body.classList.contains("lpwin")) return v.run(`LP ${o.id} CN`);
      if (canView(e.link)) return void openDoc(v, { link: e.link!, delivered: e.date, category: e.category, subject: textOf(e.title) }, back);
      if (e.link) return void window.open(e.link, "_blank", "noopener");
      const cmd: Record<string, string> = { earnings: `${o.id} ERN`, dividends: `${o.id} DIV`, splits: `${o.id} DIV`, ratings: `${o.id} ANR`, insiders: `${o.id} INS`, macro: "CAL", filings: `${o.id} DOCS`, news: `${o.id} CN` };
      v.run(cmd[e.type] ?? `${o.id} DESC`);
    },
  }));

  const ts = chart.timeScale();
  ts.subscribeVisibleLogicalRangeChange(redraw);
  ts.subscribeSizeChange(redraw);
  const ro = new ResizeObserver(redraw);
  ro.observe(box);
  v.onDispose(() => {
    cancelAnimationFrame(frame);
    ro.disconnect();
    try { ts.unsubscribeVisibleLogicalRangeChange(redraw); ts.unsubscribeSizeChange(redraw); } catch { /* chart already removed */ }
  });
  const start = () => {
    for (const k of wanted().remote) load(k);
    if (news) load("news");
    rebuild();
  };
  return {
    setEvents(on) { events = on; start(); },
    setNews(on) { news = on; start(); },
    refresh: rebuild,
    at: (time) => byBar.get(key(time)) ?? [],
    all: list,
  };
}
