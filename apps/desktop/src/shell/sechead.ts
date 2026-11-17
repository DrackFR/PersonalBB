// Shared security header (BACKLOG H2): one compact strip (~28 px) at the top of DESC, FIN, GD and CHART with the logo,
// ticker + exchange, last price, change (absolute and %), the market state and a freshness dot. It replaces the stacked
// ticker / quote rows those screens used to carry; each function keeps its own tabs and toolbars below the strip.
//
// The strip mounts into the panel's header slot (View.header). While it is there the panel hides the title-line quote
// and the footer's source / freshness text: that text lives in the dot's popover now (source, event time, ingested
// time, the market's state, and "Refresh now"). A panel without the header keeps its footer as it was.
//
// Data: a function that already loaded the price passes it with update() (so no request is repeated); otherwise the
// strip asks the shared quote cache (shell/quotecache.ts, the request the panel's own quote strip uses too).
// Pure logic (market state, change text, dot state) is in sechead-logic.ts.
import { secLabel } from "../command";
import { logo } from "../design/marks";
import { curSym, date, dateTime, t } from "../format";
import { settings } from "../state";
import type { StatusInfo, View } from "../types";
import { el } from "../ui";
import { markets, marketOf, marketTitle, subscribeMarkets } from "./markets";
import { invalidateQuote, quoteFor } from "./quotecache";
import { exchangeLabel, fmtNum, formatChange, freshnessState, marketPhase, priceDigits, type DotState, type HeadQuote, type MarketPhase } from "./sechead-logic";
import "./sechead.css";

export type { HeadQuote } from "./sechead-logic";

export interface SecHeadOpts {
  /** The security id the screen shows (its command-line form, e.g. "PETR4", "AAPL.US"). */
  sec: string;
  /** true (default): the strip asks the shared quote cache for the price. false: the function loaded the price itself
   *  and feeds the strip with update() (also update(null) when that failed, so the strip reads "—" instead of waiting). */
  own?: boolean;
}

export interface SecHead {
  /** The strip (already mounted in the panel's header slot when the view has one). */
  el: HTMLElement;
  /** Feed the quote the function loaded; null = it has none (the strip reads "—"). */
  update(q: HeadQuote | null): void;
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

/** "14:05" for a timestamp, the date for a bare date, "—" for nothing. */
const when = (x: string | null | undefined) => (!x ? "—" : x.length > 10 ? dateTime(x) : date(x));

export function securityHeader(v: View, o: SecHeadOpts): SecHead {
  const sec = o.sec;
  const kind = marketOf(sec);
  const ex = exchangeLabel(kind);
  let q: HeadQuote | null | undefined;   // undefined = not in yet
  let fed = false;                       // the function fed it: the shared cache's answer is ignored
  let status: StatusInfo = {};
  let cached: { savedAt: number; error?: string } | null = null;

  const px = el("span", { class: "sh-px" }, "—");
  const chg = el("span", { class: "sh-chg" }, "—");
  const mkt = el("span", { class: "sh-mkt" });
  const at = el("span", { class: "sh-at" });
  const dotIcon = el("i", { class: "sh-dot unknown", "aria-hidden": "true" });
  const dotBtn = el("button", { type: "button", class: "sh-fresh", "aria-haspopup": "dialog", "aria-expanded": "false" }, dotIcon);
  const root = el("div", { class: "sechead", role: "group", "aria-label": t("Resumo do ativo", "Security summary") },
    el("span", { class: "sh-id", "data-sec": sec, title: secLabel(sec) },
      logo(sec, 18), el("b", { class: "sh-tk" }, shortLabel(sec)), ex ? el("span", { class: "sh-ex", title: t("Bolsa / mercado", "Exchange / market") }, ex) : null),
    px, chg, mkt, at, dotBtn);

  const state = (): DotState => freshnessState({ badge: status.badge, cached: !!cached, stale: q?.stale, ingested: status.ingested ?? q?.ingested, nowMs: Date.now() });
  const phase = () => marketPhase(kind, markets.find((m) => m.market === kind));

  function paint() {
    const loc = locale();
    const last = q?.last ?? null;
    px.textContent = last == null ? "—" : `${q?.currency ? `${curSym(q.currency)} ` : ""}${fmtNum(last, priceDigits(last), loc)}`;
    const c = formatChange(q?.chg, q?.pct, { locale: loc, digits: priceDigits(last) });
    chg.className = `sh-chg${c.dir === "up" || c.dir === "down" ? ` ${c.dir}` : ""}`;
    chg.replaceChildren(
      ...(c.dir === "up" || c.dir === "down" ? [el("span", { class: "sh-ar", "aria-hidden": "true" }, c.dir === "up" ? "▲" : "▼")] : []),
      c.abs === "—" && c.pct === "—" ? "—" : `${c.abs} (${c.pct})`);
    const p = phase();
    const m = markets.find((x) => x.market === kind);
    mkt.className = `sh-mkt ${p}`;
    mkt.replaceChildren(el("i", { class: "sh-dot", "aria-hidden": "true" }), t(...PHASE_TEXT[p]));
    mkt.title = p === "live" ? t("Negocia 24/7", "Trades 24/7") : m ? marketTitle(m) : t("Estado do mercado indisponível", "Market state unavailable");
    at.textContent = q?.date ? when(q.date) : "";
    at.title = q?.date ? `${t("Último preço em", "Last price at")} ${when(q.date)}` : "";
    const s = state();
    dotIcon.className = `sh-dot ${s}`;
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
      const m = markets.find((x) => x.market === kind);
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

  if (o.own !== false) {
    quoteFor(sec).then((x) => {
      if (fed || v.signal.aborted) return;
      q = { last: x.last, chg: x.chg, pct: x.pct, currency: x.currency, date: x.date, source: x.source, ingested: x.ingested, stale: x.stale, volume: x.vol };
      paint();
    }).catch(() => { if (!fed && !v.signal.aborted) { q = null; paint(); } });
  }

  return { el: root, update(next) { fed = true; q = next; paint(); } };
}
