// Paper trading on the chart: a compact order ticket (top-right), the open position as a price line at the
// average price with a P&L tag and ✕ to flatten (NoFiting 14: "Comprado 100 @ 52,40  +R$ 31,00 ✕"), and
// ▲/▼ execution markers on the main series. Simulated only — no broker.
// Live orders go to the worker (/api/paper), which fills them at its own delayed last price (the client
// never sends a price). In CHART replay mode (opts.replay() returns the current bar) orders are simulated
// here at the replay bar's close and never stored; leaving replay drops them and shows the live position again.
import { createSeriesMarkers, LineStyle, type IChartApi, type IPriceLine, type ISeriesApi, type ISeriesMarkersPluginApi,
         type SeriesMarker, type SeriesType, type Time } from "lightweight-charts";
import { api, post, qs } from "../api";
import { num, t } from "../format";
import { settings } from "../state";
import type { View } from "../types";
import { el, toast } from "../ui";
import "./paper.css";
import { cssVar } from "../design/theme";
import type { AxisTags } from "./studies";

type Side = "buy" | "sell";
interface Order { id: number | string; side: Side; qty: number; price: number; ts?: string; price_date?: string | null; source?: string | null; time?: Time }
interface Position { qty: number; avg: number | null; realized: number }
interface State { ticker: string; orders: Order[]; position: Position; last: number | null; last_date: string | null;
                  source: string | null; upnl: number | null; error?: string | null; note?: string }

export interface PaperLayer { refresh(): void; dispose(): void }

const NOTE_PT = "Simulado / paper — preço atrasado: ordens preenchidas no último preço do worker (brapi ~15 min, EUA Finnhub/Tiingo, COTAHIST no fim do dia). Sem corretora.";
const NOTE_EN = "Simulated / paper — delayed price: orders fill at the worker's last price (brapi ~15 min, US Finnhub/Tiingo, COTAHIST end of day). No broker.";
const POLL_MS = 60_000;
/** Below this chart width the ticket drops its PAPER label and info line and shortens the buttons (paper.css). */
const COMPACT_W = 720;

/** Average-cost position from fills in order (same rules as the worker's paper.position). */
export function paperPosition(orders: Pick<Order, "side" | "qty" | "price">[]): Position {
  let qty = 0, avg = 0, realized = 0;
  for (const o of orders) {
    const q = o.side === "buy" ? o.qty : -o.qty;
    if (qty === 0 || qty > 0 === q > 0) {
      avg = (avg * Math.abs(qty) + o.price * Math.abs(q)) / (Math.abs(qty) + Math.abs(q));
      qty += q;
      continue;
    }
    realized += Math.min(Math.abs(q), Math.abs(qty)) * (o.price - avg) * (qty > 0 ? 1 : -1);
    const rest = qty + q;
    if (Math.abs(rest) < 1e-9) { qty = 0; avg = 0; }
    else if (rest > 0 !== qty > 0) { qty = rest; avg = o.price; } // crossed zero: the remainder opens at the fill
    else qty = rest;
  }
  return { qty, avg: qty ? avg : null, realized };
}

/** Seconds to add to a UTC timestamp so it reads in `tz` (the intraday chart's shifted axis). */
function tzShift(tz: string, at: number): number {
  const p = Object.fromEntries(new Intl.DateTimeFormat("en-US", { timeZone: tz, hourCycle: "h23", year: "numeric", month: "2-digit",
    day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" }).formatToParts(new Date(at)).map((x) => [x.type, x.value]));
  return Math.round((Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute, +p.second) - Math.floor(at / 1000) * 1000) / 1000);
}

export function attachPaper(opts: {
  v: View; chart: IChartApi; series: ISeriesApi<SeriesType>; host: HTMLElement;
  replay: () => { price: number; time: Time } | null;
  /** The modern tag layer (null/absent elsewhere): the position's price label joins its de-overlapped stack. */
  tags?: AxisTags | null;
}): PaperLayer {
  const { v, chart, series, host, replay } = opts;
  const tagLayer = opts.tags ?? null;
  const TAG_KEY = "paper-pos";
  let posTag: { price: number; color: string } | null = null;
  tagLayer?.add({ key: TAG_KEY, series, value: () => posTag });
  const security = v.ctx.security!;
  // B3 tickers trade in reais, .US in dollars; indices, FX and crypto pairs show plain numbers.
  const cur = /^[A-Z0-9]+$/i.test(security) ? "R$ " : /\.US$/i.test(security) ? "US$ " : "";
  const qtyDigits = (q: number) => (Number.isInteger(q) ? 0 : 4);
  let live: State | null = null;
  let rOrders: Order[] = [];        // replay-mode fills (browser only)
  let wasReplay = false;
  let busy = false;
  let disposed = false;
  let line: IPriceLine | null = null;
  let markers: ISeriesMarkersPluginApi<Time> | null = null;
  let resetArmed = 0;

  // ---------------------------------------------------------------- DOM: ticket + position tag
  const qtyIn = el("input", { class: "pp-qty", type: "number", min: "0", step: "any", value: "100",
                              title: t("Quantidade", "Quantity"), "aria-label": t("Quantidade", "Quantity") });
  const mode = el("span", { class: "pp-mode", title: t(NOTE_PT, NOTE_EN) }, "PAPER");
  const btn = (cls: string, label: string, title: string, fn: () => void) =>
    el("button", { class: `pp-btn ${cls}`, title, onclick: (e: Event) => { e.stopPropagation(); fn(); } }, label);
  const buyB = btn("buy", t("Comprar", "Buy"), t("Ordem a mercado: compra (simulada)", "Market order: buy (simulated)"), () => order("buy"));
  const sellB = btn("sell", t("Vender", "Sell"), t("Ordem a mercado: venda (simulada)", "Market order: sell (simulated)"), () => order("sell"));
  const flatB = btn("flat", t("Zerar", "Flat"), t("Zerar a posição a mercado", "Flatten the position at market"), () => flatten());
  const resetB = btn("reset", "↺", t("Apagar o histórico paper deste ativo", "Clear this security's paper history"), () => resetAll());
  // One-letter labels for the compact ticket (narrow charts, paper.css).
  buyB.dataset.short = t("C", "B"); sellB.dataset.short = t("V", "S"); flatB.dataset.short = t("Z", "F");

  const info = el("div", { class: "pp-info" });
  const ticket = el("div", { class: "pp-ticket", onmousedown: (e: Event) => e.stopPropagation() },
    el("div", { class: "pp-row" }, mode, qtyIn, buyB, sellB, flatB, resetB), info);
  qtyIn.addEventListener("keydown", (e) => e.stopPropagation()); // typing a quantity is not a chart/command shortcut
  const tag = el("div", { class: "pp-pos", hidden: true, onmousedown: (e: Event) => e.stopPropagation() });
  host.append(ticket, tag);

  // ---------------------------------------------------------------- state
  const view = (): { pos: Position; last: number | null; orders: Order[]; replaying: boolean } => {
    const r = replay();
    if (r) return { pos: paperPosition(rOrders), last: r.price, orders: rOrders, replaying: true };
    return { pos: live?.position ?? { qty: 0, avg: null, realized: 0 }, last: live?.last ?? null, orders: live?.orders ?? [], replaying: false };
  };

  async function load() {
    try {
      const d = await api<State>(`/api/paper?${qs({ ticker: security })}`, { signal: v.signal });
      if (disposed) return;
      live = d;
      render();
    } catch (e: any) {
      if (!disposed && e?.name !== "AbortError") info.textContent = t(`Paper indisponível: ${e.message}`, `Paper unavailable: ${e.message}`);
    }
  }

  async function order(side: Side, qtyOverride?: number) {
    const qty = qtyOverride ?? Number(qtyIn.value);
    if (!Number.isFinite(qty) || qty <= 0) return toast(t("Quantidade inválida", "Invalid quantity"));
    const r = replay();
    if (r) { // replay: fill at the replay bar's close, kept in the browser only
      rOrders.push({ id: `r${rOrders.length + 1}`, side, qty, price: r.price, time: r.time });
      toast(t(`Replay: ${side === "buy" ? "compra" : "venda"} ${num(qty, qtyDigits(qty))} @ ${num(r.price)}`,
              `Replay: ${side} ${num(qty, qtyDigits(qty))} @ ${num(r.price)}`));
      return render();
    }
    if (busy) return;
    busy = true;
    ticket.classList.add("busy");
    try {
      const d = await post<State & { fill: { price: number; date: string; source: string | null } }>("/api/paper/orders",
        { ticker: live?.ticker ?? security, side, qty });
      if (disposed) return;
      live = d;
      toast(t(`Paper: ${side === "buy" ? "compra" : "venda"} ${num(qty, qtyDigits(qty))} ${d.ticker} @ ${num(d.fill.price)} (preço de ${d.fill.date}${d.fill.source ? `, ${d.fill.source}` : ""})`,
              `Paper: ${side} ${num(qty, qtyDigits(qty))} ${d.ticker} @ ${num(d.fill.price)} (price of ${d.fill.date}${d.fill.source ? `, ${d.fill.source}` : ""})`));
      render();
    } catch (e: any) {
      if (!disposed) toast(t(`Ordem paper recusada: ${e.message}`, `Paper order rejected: ${e.message}`));
    } finally {
      busy = false;
      ticket.classList.remove("busy");
    }
  }

  function flatten() {
    const { pos } = view();
    if (!pos.qty) return toast(t("Sem posição para zerar", "No position to flatten"));
    void order(pos.qty > 0 ? "sell" : "buy", Math.abs(pos.qty));
  }

  async function resetAll() {
    if (replay()) { rOrders = []; return render(); }
    if (!resetArmed) { // two clicks: the first arms the button for 3 s
      resetB.classList.add("armed");
      resetB.textContent = t("Apagar?", "Clear?");
      resetArmed = window.setTimeout(disarm, 3000);
      return;
    }
    disarm();
    try {
      await post("/api/paper/reset", { ticker: live?.ticker ?? security });
      await load();
    } catch (e: any) {
      toast(t(`Paper: ${e.message}`, `Paper: ${e.message}`));
    }
  }
  function disarm() {
    clearTimeout(resetArmed);
    resetArmed = 0;
    resetB.classList.remove("armed");
    resetB.textContent = "↺";
  }

  // ---------------------------------------------------------------- render
  /** Chart time of a stored live fill: the last bar at or before it (daily: the price's date; intraday: the fill time). */
  function chartTime(o: Order, times: Time[]): Time | null {
    if (!times.length) return null;
    let key: string | number;
    if (typeof times[0] === "number") {
      const ms = Date.parse(o.ts ?? "");
      if (!Number.isFinite(ms)) return null;
      key = Math.floor(ms / 1000) + tzShift(settings.tz, ms);
    } else key = String(o.price_date ?? o.ts ?? "").slice(0, 10);
    let found: Time | null = null;
    for (const x of times) {
      if ((typeof x === "number" ? x : String(x)) <= key) found = x;
      else break;
    }
    return found ?? null;
  }

  function renderMarkers(orders: Order[], replaying: boolean) {
    const times = series.data().map((d) => d.time);
    const have = new Set(times.map(String));
    const ms: SeriesMarker<Time>[] = [];
    for (const o of orders) {
      const time = replaying ? o.time ?? null : chartTime(o, times);
      if (time === null || !have.has(String(time))) continue;
      const buy = o.side === "buy";
      ms.push({ time, position: buy ? "belowBar" : "aboveBar", shape: buy ? "arrowUp" : "arrowDown", size: 1,
                color: buy ? cssVar("--up") : cssVar("--down"), text: `${buy ? t("C", "B") : t("V", "S")} ${num(o.qty, qtyDigits(o.qty))}` });
    }
    const k = (x: Time) => (typeof x === "number" ? x : String(x));
    ms.sort((a, b) => (k(a.time) < k(b.time) ? -1 : k(a.time) > k(b.time) ? 1 : 0)); // the plugin wants time order
    markers ??= createSeriesMarkers<Time>(series, []);
    markers.setMarkers(ms);
  }

  function placeTag() {
    // The ticket sits left of the price axis whatever its width (wide IBOV labels, a volume-formatted OBV pane), and
    // goes compact in a narrow chart so it stays clear of the legend.
    const ce = chart.chartElement().getBoundingClientRect(), hb = host.getBoundingClientRect();
    const right = `${hb.right - ce.right + chart.priceScale("right").width() + 6}px`;
    ticket.style.right = right;
    ticket.classList.toggle("compact", host.clientWidth > 0 && host.clientWidth < COMPACT_W);
    const { pos } = view();
    if (!pos.qty || pos.avg == null) { tag.hidden = true; return; }
    const y = series.priceToCoordinate(pos.avg);
    // Price pane only (pane 0): below it are the study panes and the time axis, where the price line is not drawn.
    const paneH = chart.panes()[0]?.getHeight() ?? ce.height;
    if (y === null || y < 0 || y > paneH) { tag.hidden = true; return; }
    tag.hidden = false;
    // Left edge of the plot (NoFiting 14): the right side holds the axis tags and the VAP histogram.
    Object.assign(tag.style, { top: `${ce.top - hb.top + y - 9}px`, left: `${ce.left - hb.left + 8}px`, right: "auto" });
  }

  function render() {
    if (disposed) return;
    const r = replay();
    if (wasReplay && !r) rOrders = []; // replay ended: its simulated fills go away
    // stepping back past a replay fill undoes it (the bar it filled on is no longer shown)
    if (r) rOrders = rOrders.filter((o) => o.time === undefined || (typeof o.time === "number" ? o.time <= (r.time as number) : String(o.time) <= String(r.time)));
    wasReplay = !!r;
    const { pos, last, orders, replaying } = view();
    ticket.classList.toggle("replay", replaying);
    mode.textContent = replaying ? "PAPER · REPLAY" : "PAPER";
    flatB.disabled = !pos.qty;
    const upnl = pos.qty && pos.avg != null && last != null ? pos.qty * (last - pos.avg) : null;

    // position line at the average price (axis tag shows the price), DOM tag with side, size and P&L
    if (pos.qty && pos.avg != null) {
      const o = { price: pos.avg, color: pos.qty > 0 ? cssVar("--chart-accent") : cssVar("--warn"), lineWidth: 1 as const, lineStyle: LineStyle.Dashed, axisLabelVisible: !tagLayer, title: "" };
      if (line) line.applyOptions(o); else line = series.createPriceLine(o);
      posTag = { price: o.price, color: o.color };
    } else {
      if (line) { series.removePriceLine(line); line = null; }
      posTag = null;
    }
    tagLayer?.redraw();
    if (pos.qty && pos.avg != null) {
      const side = el("span", { class: `pp-side ${pos.qty > 0 ? "long" : "short"}` },
        `${pos.qty > 0 ? t("Comprado", "Long") : t("Vendido", "Short")} ${num(Math.abs(pos.qty), qtyDigits(pos.qty))} @ ${num(pos.avg)}`);
      const pnl = el("span", { class: `pp-pnl ${upnl == null ? "" : upnl >= 0 ? "up" : "down"}`,
                               title: t("P&L não realizado ao último preço", "Unrealized P&L at the last price") },
        upnl == null ? "—" : `${upnl >= 0 ? "+" : "−"}${cur}${num(Math.abs(upnl))}`);
      const x = el("button", { class: "pp-x", title: t("Zerar posição", "Flatten position"), onclick: (e: Event) => { e.stopPropagation(); flatten(); } }, "✕");
      tag.replaceChildren(side, pnl, x);
    }
    placeTag();

    const bits: (string | HTMLElement)[] = [];
    bits.push(el("span", { class: "pp-sim" }, replaying ? t("simulado no replay — fecho da barra", "simulated in replay — bar close")
                                                         : t("simulado · preço atrasado", "simulated · delayed price")));
    if (pos.realized) bits.push(el("span", { class: pos.realized >= 0 ? "up" : "down" },
      `${t("Realizado", "Realized")} ${pos.realized >= 0 ? "+" : "−"}${cur}${num(Math.abs(pos.realized))}`));
    if (!replaying && live?.last != null) bits.push(el("span", { title: live.source ?? "" }, `${t("últ.", "last")} ${num(live.last)} (${live.last_date ?? "—"})`));
    if (!replaying && live?.error) bits.push(el("span", { class: "down", title: live.error }, t("sem preço", "no price")));
    info.replaceChildren(...bits);
    renderMarkers(orders, replaying);
  }

  // ---------------------------------------------------------------- lifecycle
  const onRange = () => placeTag();
  chart.timeScale().subscribeVisibleLogicalRangeChange(onRange);
  chart.timeScale().subscribeSizeChange(onRange);
  const ro = new ResizeObserver(() => placeTag());
  ro.observe(host);
  const onData = () => renderMarkers(view().orders, view().replaying);
  series.subscribeDataChanged(onData);
  let raf = 0;
  const onPointer = (e: PointerEvent | WheelEvent) => { // price-scale drags/zooms move the avg line without a range event
    if (e instanceof PointerEvent && e.type === "pointermove" && !e.buttons) return;
    cancelAnimationFrame(raf);
    raf = requestAnimationFrame(placeTag);
  };
  host.addEventListener("pointermove", onPointer);
  host.addEventListener("pointerup", onPointer);
  host.addEventListener("wheel", onPointer, { passive: true });
  const poll = window.setInterval(() => { if (!replay()) void load(); }, POLL_MS);

  function dispose() {
    if (disposed) return;
    disposed = true;
    tagLayer?.remove(TAG_KEY);
    ro.disconnect();
    clearInterval(poll);
    disarm();
    cancelAnimationFrame(raf);
    chart.timeScale().unsubscribeVisibleLogicalRangeChange(onRange);
    chart.timeScale().unsubscribeSizeChange(onRange);
    series.unsubscribeDataChanged(onData);
    host.removeEventListener("pointermove", onPointer);
    host.removeEventListener("pointerup", onPointer);
    host.removeEventListener("wheel", onPointer);
    try {
      if (line) series.removePriceLine(line);
      markers?.detach();
    } catch { /* chart already removed with the panel */ }
    line = null;
    markers = null;
    ticket.remove();
    tag.remove();
  }
  v.onDispose(dispose);
  render();
  void load();

  return {
    refresh() {
      if (disposed) return;
      if (replay()) return render();
      // Replay over: its simulated fills go now, not when (or if) the live GET answers, so a new replay never
      // starts with the old one's fills; the cached live view shows at once.
      if (wasReplay) { rOrders = []; wasReplay = false; }
      render();
      void load();
    },

    dispose,
  };
}
