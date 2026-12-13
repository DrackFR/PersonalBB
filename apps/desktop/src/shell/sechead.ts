// Shared security header (BACKLOG H2): the terminal's two quote rows at the top of DESC, FIN, GD and CHART — ticker,
// currency, ↑/↓ last price, net change, sparkline and bid / ask; then the market state, the time, volume, open, high,
// low and traded value — with a freshness dot at the right. Each function keeps its own tabs and toolbars below them.
//
// The strip mounts into the panel's header slot (View.header). While it is there the panel hides the title-line quote
// and the footer's source / freshness text: that text lives in the dot's popover now (source, event time, ingested
// time, the market's state, and "Refresh now"). A panel without the header keeps its footer as it was.
//
// Data: a function that already loaded the price passes it with update() (so no request is repeated); otherwise the
// strip asks the shared quote cache (shell/quotecache.ts, the request the panel's own quote strip uses too). A quote fed
// without open / high / low / sparkline is completed from that same cache, quietly. The running quote (quotestream.ts) then
// repaints the price in place, with the tick flash, while the panel is on screen. Bid / ask show "—" unless a quote carries them
// or a free source has the market's book (bidask.ts).
// Pure logic (market state, change text, dot state) is in sechead-logic.ts.
import { secLabel } from "../command";
import { logo } from "../design/marks";
import { big, curSym, date, dateTime, t } from "../format";
import { settings } from "../state";
import type { StatusInfo, View } from "../types";
import { el, flashTick, sparkline } from "../ui";
import { terminalFrames } from "./bbterm";
import { watchBidAsk, type BidAsk } from "./bidask";
import { marketOf, marketState, marketTitle, subscribeMarkets } from "./markets";
import { invalidateQuote, quoteFor } from "./quotecache";
import { subscribeQuote } from "./quotestream";
import { newer } from "./quotetick";
import { isWorldMarket, worldLabel } from "./worldhours";
import { exchangeLabel, fmtNum, formatChange, freshnessState, marketPhase, priceDigits, type DotState, type HeadQuote, type MarketPhase } from "./sechead-logic";
import "./sechead.css";

export type { HeadQuote } from "./sechead-logic";

/** What the header can show beyond HeadQuote; every field optional (a missing one reads "—" or leaves its slot out). */
export interface HeadQuoteX extends HeadQuote {
  open?: number | null; high?: number | null; low?: number | null;
  bid?: number | null; ask?: number | null; bidSize?: number | null; askSize?: number | null;
  /** Last closes, oldest first. */
  spark?: readonly number[];
}

export interface SecHeadOpts {
  /** The security id the screen shows (its command-line form, e.g. "PETR4", "AAPL.US"). */
  sec: string;
  /** true (default): the strip asks the shared quote cache for the price. false: the function loaded the price itself
   *  and feeds the strip with update() (also update(null) when that failed, so the strip reads "—" instead of waiting). */
  own?: boolean;
  /** DESC's strip, as the terminal prints it (des.css): signal bars (the freshness button) and the market gauge lead row
   *  2, the volume is written in full, the change has no percentage and the sizes read "1x6". */
  terminal?: boolean;
}

export interface SecHead {
  /** The strip (already mounted in the panel's header slot when the view has one). */
  el: HTMLElement;
  /** Feed the quote the function loaded; null = it has none (the strip reads "—"). */
  update(q: HeadQuoteX | null): void;
}

const shortLabel = (sec: string) => secLabel(sec).replace(/ (Equity|Crypto|Index|Comdty|Curncy)$/, "");
const locale = () => (settings.lang === "en" ? "en-US" : "pt-BR");

const PHASE_TEXT: Record<MarketPhase, [string, string]> = {
  open: ["ABERTO", "OPEN"], closed: ["FECHADO", "CLOSED"], pre: ["PRÉ", "PRE"], after: ["APÓS", "AFTER"], live: ["24/7", "24/7"], unknown: ["—", "—"],
};
const DOT_TEXT: Record<DotState, [string, string]> = {
  fresh: ["Atual", "Fresh"], stale: ["Desatualizado", "Stale"], fixture: ["FIXTURE", "FIXTURE"], manual: ["Manual", "Manual"],
  error: ["Erro", "Error"], unknown: ["Sem informação", "No information"],
};

/** Date and time for a timestamp, the date for a bare date, "—" for nothing. */
const when = (x: string | null | undefined) => (!x ? "—" : x.length > 10 ? dateTime(x) : date(x));
/** Row 2's short time: "14:05" for a timestamp of today, else as `when`. */
const atText = (x: string) => {
  if (x.length <= 10) return date(x);
  const d = new Date(x);
  if (Number.isNaN(d.getTime())) return when(x);
  try {
    const key = (v: Date) => new Intl.DateTimeFormat("en-CA", { timeZone: settings.tz }).format(v);
    return key(d) === key(new Date()) ? new Intl.DateTimeFormat(locale(), { timeZone: settings.tz, hour: "2-digit", minute: "2-digit" }).format(d) : when(x);
  } catch { return when(x); }
};

const SVGNS = "http://www.w3.org/2000/svg";
function icon(box: string, d: string, cls: string): SVGSVGElement {
  const svg = document.createElementNS(SVGNS, "svg");
  svg.setAttribute("viewBox", box);
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", cls);
  const p = document.createElementNS(SVGNS, "path");
  p.setAttribute("d", d);
  svg.append(p);
  return svg;
}
/** Four rising bars (the terminal's feed mark) and its round gauge. */
const barsIcon = () => icon("0 0 14 12", "M0 9h2.4v3H0zM3.8 6h2.4v6H3.8zM7.6 3h2.4v9H7.6zM11.4 0h2.4v12h-2.4z", "sh-bars");
const gaugeIcon = () => icon("0 0 16 16", "M8 2.5a6 6 0 1 0 0 12 6 6 0 0 0 0-12M8 8.5V4.8M2.6 8.5h1.8M11.6 8.5h1.8M4.2 4.7l1.2 1.2M11.8 4.7l-1.2 1.2", "sh-gauge");

export function securityHeader(v: View, o: SecHeadOpts): SecHead {
  const sec = o.sec;
  const kind = marketOf(sec);
  const ex = exchangeLabel(kind && isWorldMarket(kind) ? worldLabel(kind) : kind);
  let book: BidAsk | null = null;        // best bid / ask of the market, when a source gives one
  let q: HeadQuoteX | null | undefined;  // undefined = not in yet
  let extra: HeadQuoteX | null = null;   // open / high / low / sparkline from the shared cache when the function fed none
  let fed = false;                       // the function fed it: the shared cache's answer is ignored
  let status: StatusInfo = {};
  let cached: { savedAt: number; error?: string } | null = null;

  const cur = el("span", { class: "sh-cur", title: t("Moeda", "Currency") });
  const px = el("span", { class: "sh-px" }, "—");
  const chg = el("span", { class: "sh-chg" }, "—");
  const spark = el("span", { class: "sh-spark" });
  const ba = el("span", { class: "sh-ba none" });
  const mkt = el("span", { class: "sh-mkt" });
  const at = el("span", { class: "sh-at" });
  /** One "O 189.325" field of row 2. */
  const field = (cls: string, label: string, title: string) => {
    const val = el("span", { class: "sh-v missing" }, "—");
    return { el: el("span", { class: `sh-f ${cls}`, title }, el("span", { class: "sh-l" }, label), val),
             set: (s: string | null) => { val.textContent = s ?? "—"; val.classList.toggle("missing", s === null); } };
  };
  const fVol = field("vol", "Vol", t("Volume", "Volume")), fO = field("o", "O", t("Abertura", "Open")), fH = field("h", "H", t("Máxima", "High")),
        fL = field("l", "L", t("Mínima", "Low")), fVal = field("val", "Val", t("Valor negociado ≈ volume × último preço", "Traded value ≈ volume × last price"));
  const dotIcon = el("i", { class: "sh-dot unknown", "aria-hidden": "true" });
  const term = o.terminal ?? terminalFrames();
  const dotBtn = el("button", { type: "button", class: "sh-fresh", "aria-haspopup": "dialog", "aria-expanded": "false" }, term ? barsIcon() : dotIcon);
  const root = el("div", { class: `sechead${term ? " sh-term" : ""}`, role: "group", "aria-label": t("Resumo do ativo", "Security summary") },
    el("div", { class: "sh-rows" },
      el("div", { class: "sh-1" },
        el("span", { class: "sh-id", "data-sec": sec, title: secLabel(sec) },
          el("i", { class: "sh-tag", "aria-hidden": "true" }), logo(sec, 16), el("b", { class: "sh-tk" }, shortLabel(sec))),
        cur, px, chg, spark, ba),
      el("div", { class: "sh-2" }, term ? dotBtn : null, mkt, at, fVol.el, fO.el, fH.el, fL.el, fVal.el)),
    term ? null : dotBtn);

  const state = (): DotState => freshnessState({ badge: status.badge, cached: !!cached, stale: q?.stale, ingested: status.ingested ?? q?.ingested, nowMs: Date.now() });
  const phase = () => marketPhase(kind, marketState(kind));

  function paint() {
    const loc = locale();
    const last = q?.last ?? null;
    const digits = priceDigits(last);
    const c = formatChange(q?.chg, q?.pct, { locale: loc, digits });
    const dir = c.dir === "up" || c.dir === "down" ? ` ${c.dir}` : "";
    const curText = q?.currency ?? extra?.currency;
    cur.textContent = curText ? curSym(curText) : "";
    px.className = `sh-px${dir}`;
    px.replaceChildren(...(dir && last != null ? [el("span", { class: "sh-ar", "aria-hidden": "true" }, c.dir === "up" ? "↑" : "↓")] : []), fmtNum(last, digits, loc));
    chg.className = `sh-chg${dir}`;
    chg.replaceChildren(c.abs, ...(c.pct === "—" || term ? [] : [el("span", { class: "sh-pct" }, c.pct)]));
    const pts = q?.spark ?? extra?.spark ?? [];
    spark.replaceChildren(...(pts.length > 2 ? [sparkline([...pts], 56, 15, c.dir === "down" ? "var(--down)" : "var(--up)")] : []));
    if (term) spark.firstElementChild?.setAttribute("viewBox", "0 0 56 15");  // des.css sizes it with the panel
    const bid = q?.bid ?? book?.bid ?? null, ask = q?.ask ?? book?.ask ?? null, hasBa = bid != null || ask != null;
    const bidSize = q?.bidSize ?? book?.bid_size, askSize = q?.askSize ?? book?.ask_size;
    const size = (x: number | null | undefined) => (x == null ? "—" : Math.abs(x) >= 100 ? fmtNum(x, 0, loc) : new Intl.NumberFormat(loc, { maximumFractionDigits: 3 }).format(x));
    const baDigits = [bid, ask].some((x) => x != null && Math.abs(x) < 20 && Math.abs(x * 100 - Math.round(x * 100)) > 1e-9) ? 4 : digits;
    ba.className = `sh-ba${hasBa ? "" : " none"}`;
    const sizes = bidSize != null || askSize != null;
    ba.replaceChildren(...(term
      ? [`${fmtNum(bid, baDigits, loc)}/${fmtNum(ask, baDigits, loc)}`, ...(sizes ? [el("span", { class: "sh-sz" }, `${size(bidSize)}x${size(askSize)}`)] : [])]
      : [`${fmtNum(bid, baDigits, loc)} / ${fmtNum(ask, baDigits, loc)}${sizes ? `  ${size(bidSize)} x ${size(askSize)}` : ""}`]));
    ba.title = hasBa ? [t("Compra / venda", "Bid / ask"), book?.source ? `${t("fonte", "source")} ${book.source}` : "", book?.time ? when(book.time) : "", book?.note ?? ""].filter(Boolean).join(" · ")
      : book?.note ? `${t("Compra / venda", "Bid / ask")}: ${book.note}` : t("Compra / venda: a fonte não informa", "Bid / ask: not given by the source");
    const p = phase();
    const m = marketState(kind);
    mkt.className = `sh-mkt ${p}`;
    if (term) mkt.replaceChildren(gaugeIcon());
    else mkt.replaceChildren(...(ex ? [el("span", { class: "sh-ex" }, ex)] : []), t(...PHASE_TEXT[p]));
    mkt.title = p === "live" ? t("Negocia 24/7", "Trades 24/7") : m ? marketTitle(m) : t("Estado do mercado indisponível", "Market state unavailable");
    if (term) mkt.title = `${t(...PHASE_TEXT[p])} · ${mkt.title}`;
    // "d" = delayed while the market trades, "c" = the close
    at.hidden = !q?.date;
    // the terminal prints a past day as "12/11" (month first in English)
    const day = q?.date && term && q.date.length <= 10 ? `${q.date.slice(settings.lang === "en" ? 5 : 8, settings.lang === "en" ? 7 : 10)}/${q.date.slice(settings.lang === "en" ? 8 : 5, settings.lang === "en" ? 10 : 7)}` : null;
    at.replaceChildren(...(q?.date ? [el("span", { class: "sh-l" }, t("Às", "At")), day ?? atText(q.date),
      el("span", { class: "sh-d" }, p === "open" ? "d" : p === "closed" || p === "after" || p === "pre" ? "c" : "")] : []));
    at.title = q?.date ? `${t("Último preço em", "Last price at")} ${when(q.date)}` : "";
    const vol = q?.volume ?? extra?.volume ?? null;
    const fig = (x: number | null | undefined) => (x == null || !Number.isFinite(x) ? null : fmtNum(x, digits, loc));
    fVol.set(vol == null ? null : term ? fmtNum(vol, 0, loc) : big(vol));
    fO.set(fig(q?.open ?? extra?.open));
    fH.set(fig(q?.high ?? extra?.high));
    fL.set(fig(q?.low ?? extra?.low));
    fVal.set(vol == null || last == null ? null : big(vol * last));
    const s = state();
    dotIcon.className = `sh-dot ${s}`;
    if (term) dotBtn.dataset.state = s;
    dotBtn.title = `${t("Atualização", "Freshness")}: ${t(...DOT_TEXT[s])}`;
    dotBtn.setAttribute("aria-label", `${t("Atualização", "Freshness")}: ${t(...DOT_TEXT[s])} — ${t("clique para detalhes", "click for details")}`);
    if (pop) pop.fill();
  }

  // ---- the dot's popover: source, event time, ingested time, market, Refresh now
  let pop: { close(): void; fill(): void } | null = null;
  function refresh() {
    invalidateQuote(sec);
    if (v.reload) v.reload(); else v.retail(v.ctx.tails);
  }
  function openPop() {
    if (pop) return pop.close();
    const body = el("div", { class: "sh-pop", role: "dialog", "aria-label": t("Atualização dos dados", "Data freshness") });
    const fill = () => {
      const s = state();
      const row = (l: string, x: string | null | undefined) => [el("dt", {}, l), el("dd", {}, x || "—")];
      const m = marketState(kind);
      body.replaceChildren(
        el("div", { class: "sh-pop-h" }, el("i", { class: `sh-dot ${s}`, "aria-hidden": "true" }), el("b", {}, t(...DOT_TEXT[s])),
          status.badgeText && status.badgeText !== t(...DOT_TEXT[s]) ? el("span", { class: "sh-muted" }, status.badgeText) : null),
        el("dl", { class: "sh-kv" },
          ...row(t("Fonte", "Source"), status.source ?? q?.source ?? null),
          ...row(t("Evento", "Event time"), status.event ? when(status.event) : q?.date ? when(q.date) : null),
          ...(status.published ? row(t("Publicado", "Published"), when(status.published)) : []),
          ...row(t("Ingerido", "Ingested"), (status.ingested ?? q?.ingested) ? dateTime(status.ingested ?? q?.ingested) : null),
          ...row(t("Mercado", "Market"), kind === "CRYPTO" || kind === "PERP" ? t("Negocia 24/7", "Trades 24/7") : m ? marketTitle(m) : null),
          ...(status.base ? row(t("Nota", "Note"), status.base) : [])),
        ...(cached ? [el("div", { class: "sh-note" }, cached.error ? `${cached.error} — ` : "",
          t("Mostrando a última cópia boa em cache.", "Showing the last good cached copy."))] : []),
        el("div", { class: "sh-pop-f" },
          el("button", { type: "button", class: "btn sm primary", onclick: () => { close(); refresh(); } }, t("Atualizar agora", "Refresh now"))));
    };
    const place = () => {
      const r = dotBtn.getBoundingClientRect();
      const w = body.offsetWidth, h = body.offsetHeight;
      const left = Math.max(4, Math.min(r.right - w, window.innerWidth - w - 4));
      const below = r.bottom + 4 + h <= window.innerHeight - 4 || r.top < h + 8;
      Object.assign(body.style, { left: `${left}px`, top: `${below ? r.bottom + 4 : r.top - h - 4}px` });
    };
    const outside = (e: MouseEvent) => { if (!body.contains(e.target as Node) && !dotBtn.contains(e.target as Node)) close(); };
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); close(); dotBtn.focus(); } };
    const close = () => {
      body.remove();
      dotBtn.setAttribute("aria-expanded", "false");
      document.removeEventListener("mousedown", outside, true);
      document.removeEventListener("keydown", key, true);
      window.removeEventListener("resize", close);
      if (pop?.close === close) pop = null;
    };
    fill();
    document.body.append(body);
    place();
    dotBtn.setAttribute("aria-expanded", "true");
    document.addEventListener("mousedown", outside, true);
    document.addEventListener("keydown", key, true);
    window.addEventListener("resize", close);
    pop = { close, fill: () => { fill(); place(); } };
    body.querySelector<HTMLElement>("button")?.focus();
  }
  dotBtn.addEventListener("click", openPop);

  // ---- data in: the function's quote, the panel's status stamps, the market state
  const onStatus = (e: Event) => {
    const d = (e as CustomEvent<{ status: StatusInfo; cached: typeof cached }>).detail;
    status = d.status ?? {};
    cached = d.cached ?? null;
    paint();
  };
  if (v.header) {
    v.header.replaceChildren(root);
    v.header.hidden = false;
    v.header.closest(".panel")?.classList.add("has-sechead");
    v.header.addEventListener("pbb:status", onStatus);
    const host = v.header;
    v.onDispose(() => host.removeEventListener("pbb:status", onStatus));
  } else v.tool.prepend(root);   // a view without the slot (not a panel): the strip leads the function's own toolbar
  v.onDispose(subscribeMarkets(paint));
  v.onDispose(() => pop?.close());
  paint();

  const ask = () => quoteFor(sec).then((x): HeadQuoteX => ({ last: x.last, chg: x.chg, pct: x.pct, currency: x.currency, date: x.date, source: x.source,
    ingested: x.ingested, stale: x.stale, volume: x.vol, open: x.open, high: x.high, low: x.low, spark: x.spark }));
  if (o.own !== false) {
    ask().then((x) => {
      if (fed || v.signal.aborted) return;
      q = x;
      paint();
    }).catch(() => { if (!fed && !v.signal.aborted) { q = null; paint(); } });
  }

  // ---- the running quote and the book
  const onScreen = () => root.isConnected && root.offsetParent !== null;
  v.onDispose(subscribeQuote(sec, (tk, prev) => {
    if (v.signal.aborted || (q && !newer(tk.date, q.date))) return;
    if (q === undefined && !fed) return; // the first answer is on its way
    const sameDay = !!q?.date && !!tk.date && q.date.slice(0, 10) === tk.date.slice(0, 10);
    const was = q?.last ?? null;
    // a function may show another basis (adjusted, its own source): its change stays when the price is the same
    q = { ...(q ?? { last: null, chg: null, pct: null }), last: tk.last, ...(tk.last === was && sameDay ? {} : { chg: tk.chg, pct: tk.pct }), date: tk.time ?? (sameDay ? q!.date : tk.date),
          ...(tk.open != null ? { open: tk.open } : {}), ...(tk.high != null ? { high: tk.high } : {}), ...(tk.low != null ? { low: tk.low } : {}),
          ...(tk.vol != null ? { volume: tk.vol } : {}), ...(q?.currency ? {} : { currency: tk.currency }), ingested: tk.ingested ?? q?.ingested, source: q?.source ?? tk.source };
    paint();
    if (prev && was != null && tk.last != null && tk.last !== was) flashTick(px, tk.last - was);
  }, onScreen));
  v.onDispose(watchBidAsk(sec, (b) => { book = b; paint(); }, onScreen));

  return { el: root, update(next) {
    fed = true;
    q = next;
    paint();
    // The rest of the two rows (open, high, low, sparkline), only for a quote of the same day as the one shown.
    if (next?.last != null && !extra && (next.open === undefined || next.spark === undefined)) {
      ask().then((x) => {
        if (v.signal.aborted || (q?.date && x.date && q.date.slice(0, 10) !== x.date.slice(0, 10))) return;
        extra = x;
        paint();
      }).catch(() => { /* the rows keep "—" */ });
    }
  } };
}
