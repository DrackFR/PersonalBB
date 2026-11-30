// NSIG — news signals on the NEWS Brazil feed (worker: newssignals.py). Ranking: tickers whose coverage accelerates
// against their own baseline (z, ratio), multi-source events and repeated themes; a ticker: acceleration in 6/12/24 h
// windows, news per session next to close, traded value and abnormal volume (co-occurrence, not causation), hourly
// counts against the usual profile, its events, themes and stories. Stories open in the NEWS story reader.
import { HistogramSeries, LineSeries, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { big, dateTime, num, pct, signClass, t } from "../format";
import { settings } from "../state";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sparkline, table, tableExport, type Col } from "../ui";
import { onThemeChange, tokens } from "../design/theme";
import { makeChart } from "./charts";
import { mainListName, watchListTickers } from "./launchpad";
import { newsPrefs } from "./newsai";
import { openStory } from "./storyreader";
import "./nsig.css";

const WINDOWS = ["6H", "12H", "24H"];
const SOURCES = ["S2", "S3", "S4", "S5"];
const isOpt = (x: string) => WINDOWS.includes(x) || SOURCES.includes(x);
const signed = (x: number | null | undefined, d = 1) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const tr = (x: { pt: string; en: string } | null | undefined) => (x ? t(x.pt, x.en) : "");
const gap = () => el("span", { class: "ns-gap" });
const hhmm = (iso: string) => new Intl.DateTimeFormat("pt-BR", { hour: "2-digit", minute: "2-digit", timeZone: settings.tz }).format(new Date(iso));

/** z / signal cell: n/d (with the reason) when the history is too short — never a zero. */
function zCell(a: any): HTMLElement {
  if (a.status !== "ok") return el("span", { class: "ns-na", title: tr(a.reason) }, t("n/d", "n/a"));
  return el("span", { class: a.signal ? "ns-hot" : "" }, num(a.z, 1));
}
function sigChip(a: any): HTMLElement {
  if (a.status !== "ok") return el("span", { class: "ns-chip ns-chip-na", title: tr(a.reason) }, t("sem histórico", "no history"));
  return a.signal ? el("span", { class: "ns-chip ns-chip-on" }, t("aceleração", "accelerating")) : el("span", { class: "ns-chip" }, "—");
}

register({
  name: "NSIG",
  title: ["Sinais de notícias", "News signals"],
  tails: [...WINDOWS, ...SOURCES],
  usage: "NSIG [TICKER | @LISTA] [6H|12H|24H] [S2|S3|S4|S5]",
  examples: ["NSIG", "NSIG PETR4", "NSIG @W 6H"],
  help: [
    "Sinais do feed Brasil do NEWS. Sem ticker: ranking dos ativos cuja cobertura acelera contra a própria base (artigos independentes na janela de 6, 12 ou 24 h contra a mesma janela nos 28 dias anteriores; z = (R − μ)/max(σ, √μ, 1), sinal com z ≥ 2 e R ≥ 3; menos de 14 janelas com cobertura = n/d, nunca zero), eventos cobertos por N veículos independentes em 24 h (S2–S5, padrão 3; cópias quase idênticas e atualizações do mesmo veículo contam uma vez) e temas repetidos nos títulos (7 dias contra os 21 anteriores). @LISTA restringe a uma lista do W. Com ticker: aceleração nas três janelas, notícias por pregão ao lado do preço, do volume financeiro e do volume anormal (≥ 2× a média de 20 pregões), contagem por hora contra o perfil habitual, eventos, temas e matérias (abrem no leitor do NEWS). Coocorrência, não causalidade. Cobertura: só as fontes ativadas no NEWS e os tickers marcados pelo dicionário do feed.",
    "Signals from NEWS's Brazil feed. Without a ticker: securities whose coverage accelerates against their own baseline (independent articles in a 6, 12 or 24 h window against the same window on the 28 previous days; z = (R − μ)/max(σ, √μ, 1), signal when z ≥ 2 and R ≥ 3; fewer than 14 covered windows = n/a, never zero), events covered by N independent outlets within 24 h (S2–S5, default 3; near-identical copies and same-outlet updates count once) and repeated title themes (7 days against the 21 before). @LIST restricts to a W list. With a ticker: acceleration in the three windows, news per session next to price, traded value and abnormal volume (≥ 2× the 20-session mean), hourly counts against the usual profile, events, themes and stories (open in the NEWS reader). Co-occurrence, not causation. Coverage: only the sources enabled in NEWS and the tickers tagged by the feed's dictionary.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const win = (tails.find((x) => WINDOWS.includes(x)) ?? "24H").slice(0, -1);
    const src = (tails.find((x) => SOURCES.includes(x)) ?? "S3").slice(1);
    const rest = tails.filter((x) => !isOpt(x));
    const at = rest.find((x) => x.startsWith("@"));
    const ticker = rest.find((x) => !x.startsWith("@") && /^[A-Z0-9.^-]{2,16}$/.test(x));
    const opts = tails.filter(isOpt);
    const input = el("input", { class: "wide ns-src", value: ticker ?? at ?? "", spellcheck: "false",
      placeholder: t("ticker, @LISTA ou vazio (feed inteiro)", "ticker, @LIST or empty (whole feed)") }) as HTMLInputElement;
    input.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key === "Enter") v.retail([...input.value.trim().toUpperCase().split(/\s+/).filter(Boolean).slice(0, 1), ...opts]);
    });
    const chip = (group: string[], tok: string, cur: string, lab: string, dflt: string) =>
      el("button", { type: "button", class: tok === cur ? "on" : "", "aria-pressed": String(tok === cur),
                     onclick: () => v.retail([...tails.filter((x) => !group.includes(x)), ...(tok === dflt ? [] : [tok])]) }, lab);
    v.tool.replaceChildren(input,
      ticker || at ? el("button", { class: "btn", title: t("Voltar ao ranking do feed inteiro", "Back to the whole-feed ranking"), onclick: () => v.retail(opts) }, t("◂ ranking", "◂ ranking")) : el("span"),
      gap(), ticker ? el("span") : el("span", { class: "seg", role: "group" }, ...WINDOWS.map((w) => chip(WINDOWS, w, `${win}H`, w.toLowerCase(), "24H"))),
      gap(), el("span", { class: "ns-lbl", title: t("Veículos independentes para um evento multifonte", "Independent outlets for a multi-source event") }, t("fontes ≥", "outlets ≥")),
      el("span", { class: "seg", role: "group" }, ...SOURCES.map((s) => chip(SOURCES, s, `S${src}`, s.slice(1), "S3"))),
      gap(), el("button", { class: "btn", title: t("Atualizar", "Refresh"), onclick: () => v.retail(tails) }, "↻"));
    if (ticker) return detail(v, ticker, src);
    let tickers: string[] = [];
    if (at) {
      const name = at.slice(1) || mainListName();
      tickers = watchListTickers(name === "W" ? mainListName() : name);
      if (!tickers.length) return emptyState(v, `Lista ${at} vazia`, `List ${at} is empty`, ["NSIG"]);
    }
    loading(v, t("feed de notícias e preços dos primeiros do ranking", "news feed and prices of the top-ranked"));
    try {
      const d = await api(`/api/nsig?${qs({ window: win, min_sources: src, tickers: tickers.join(",") || undefined })}`, { signal: v.signal });
      drawRank(v, d, at, opts);
    } catch (e) {
      showError(v, e);
    }
  },
});

// ================================================================== ranking
function drawRank(v: View, d: any, at: string | undefined, opts: string[]) {
  const prefs = newsPrefs();
  const open = (tk: string) => v.retail([tk, ...opts.filter((x) => !WINDOWS.includes(x))]);
  const cols: Col<any>[] = [
    { key: "ticker", label: "Ticker", width: "70px", fmt: (x, r) => el("b", { title: r.tickers.join(" ") }, x) },
    { key: "signal", label: t("Sinal", "Signal"), fmt: (_x, r) => sigChip(r), raw: (r) => (r.status !== "ok" ? null : r.signal ? 1 : 0) },
    { key: "recent", label: `R ${d.window_h}h`, num: true, fmt: (x) => String(x),
      headTitle: t("Artigos independentes na janela", "Independent articles in the window") },
    { key: "mean", label: "μ", num: true, fmt: (x) => num(x, 2), headTitle: t("Média na mesma janela dos 28 dias anteriores (só janelas com cobertura)", "Mean in the same window of the 28 previous days (covered windows only)") },
    { key: "z", label: "z", num: true, fmt: (_x, r) => zCell(r), raw: (r) => r.z, headTitle: "(R − μ) / max(σ, √μ, 1)" },
    { key: "ratio", label: t("Razão", "Ratio"), num: true, fmt: (x) => (x == null ? t("n/d", "n/a") : `${num(x, 1)}×`), headTitle: "(R + 1) / (μ + 1)" },
    { key: "stories", label: t("Eventos", "Events"), num: true, fmt: (x) => String(x) },
    { key: "multi_events", label: t("Multifonte", "Multi-src"), num: true, fmt: (x) => (x ? el("b", { class: "ns-hot" }, String(x)) : "0"),
      headTitle: t(`Eventos com ≥ ${d.params.min_sources} veículos independentes (últimas ${d.params.event_hours} h)`, `Events with ≥ ${d.params.min_sources} independent outlets (last ${d.params.event_hours} h)`) },
    { key: "ret", label: t("Ret. pregão", "Session ret."), num: true, fmt: (x, r) => (r.price_error ? el("span", { class: "ns-na", title: r.price_error }, "—") : signed(x, 2)), cls: (x) => signClass(x) },
    { key: "relvol", label: t("Vol. rel.", "Rel. vol"), num: true, fmt: (x, r) => (x == null ? "—" : el("span", { class: r.abnormal ? "ns-hot" : "" }, `${num(x, 1)}×`)),
      headTitle: t("Volume financeiro do último pregão / média dos 20 anteriores (parcial durante o pregão)", "Last session's traded value / mean of the previous 20 (partial during the session)") },
    { key: "spark", label: "20d", fmt: (x) => (x ? sparkline(x, 60, 16) : ""), raw: () => null },
    { key: "headline", label: t("Última manchete", "Latest headline"), fmt: (x, r) => el("span", { class: "ns-hl", title: `${x ?? ""} — ${dateTime(r.last_at)}` }, x ?? "—") },
  ];
  const rows = d.rows as any[];
  const nSig = rows.filter((r) => r.signal).length;
  const nNa = rows.filter((r) => r.status !== "ok").length;
  const card = (h: string, b: string, title?: string) => el("div", { class: "ns-card", title }, el("div", { class: "ns-h" }, h), el("b", {}, b));
  const evRows = (d.events as any[]).map((e) => e.story);
  fill(v.body, el("div", { class: "ns-root" },
    el("div", { class: "ns-cards" },
      card(t("POSIÇÃO", "AS OF"), dateTime(d.as_of)),
      card(t("UNIVERSO", "UNIVERSE"), at ? at : t("feed inteiro", "whole feed")),
      card(t("COM SINAL", "SIGNALS"), `${nSig} / ${rows.length}`),
      card(t("SEM HISTÓRICO", "NO HISTORY"), String(nNa), t("Menos de 14 janelas com cobertura do feed: z e sinal ficam n/d", "Fewer than 14 windows with feed coverage: z and signal are n/a")),
      card(t("HISTÓRICO DO FEED", "FEED HISTORY"), `${num(d.coverage.history_days, 1)} ${t("dias", "days")} · ${d.coverage.items} ${t("itens", "items")}`),
      card(t("MULTIFONTE", "MULTI-SOURCE"), String(d.events.length))),
    rows.length ? table(rows, cols, { sortable: true, numbered: true, onRow: (r) => open(r.ticker), sec: (r) => r.ticker })
      : el("div", { class: "empty" }, t("Nenhum ativo com notícia marcada na janela.", "No security with tagged news in the window.")),
    el("div", { class: "ns-two" },
      el("div", { class: "ns-sec" }, el("div", { class: "ns-sh" }, t(`Eventos multifonte (≥ ${d.params.min_sources} veículos em 24 h, últimas ${d.params.event_hours} h)`, `Multi-source events (≥ ${d.params.min_sources} outlets within 24 h, last ${d.params.event_hours} h)`)),
        eventList(v, d.events, evRows, prefs, open)),
      el("div", { class: "ns-sec" }, el("div", { class: "ns-sh" }, t("Temas repetidos (7 dias vs 21 anteriores)", "Repeated themes (7 days vs the 21 before)")),
        themeList(v, d.themes, prefs, open))),
    notes(d)));
  v.subtitle(`${d.window_h}h · ${nSig} ${t("com sinal", "signals")}`);
  v.setExport(() => tableExport(`nsig_${d.window_h}h`, rows, cols.filter((c) => c.key !== "spark")));
  v.status({ source: t(`NEWS (${d.sources.length} fontes ativas) + CHART`, `NEWS (${d.sources.length} enabled sources) + CHART`),
             base: t("contagem de manchetes; coocorrência, não causalidade", "headline counts; co-occurrence, not causation"), ingested: d.as_of,
             badge: "fresh", badgeText: t("calculado", "computed") });
}

function eventList(v: View, events: any[], storyRows: any[], prefs: any, open: (tk: string) => void): HTMLElement {
  if (!events.length) return el("div", { class: "ns-muted" }, t("Nenhum evento passou do limite de veículos.", "No event reached the outlet threshold."));
  return el("div", { class: "ns-list" }, ...events.map((e, i) => el("div", { class: "ns-ev" },
    el("div", { class: "ns-ev-h", role: "button", title: t("Abrir no leitor", "Open in the reader"), onclick: () => openStory(v, storyRows, i, prefs) },
      el("span", { class: "ns-n" }, `${e.n_sources}`), el("span", { class: "ns-ev-t" }, e.title), el("span", { class: "ns-tm" }, dateTime(e.first))),
    el("div", { class: "ns-ev-s" },
      ...e.sources.map((s: any) => el("a", { class: `ns-pub ${s.within ? "" : "ns-late"}`, href: s.url, target: "_blank", rel: "noopener",
        title: `${s.title} — ${dateTime(s.at)}${s.within ? "" : t(" (fora das 24 h)", " (after 24 h)")}` }, s.publisher)),
      e.copies.length ? el("span", { class: "ns-copy", title: e.copies.map((c: any) => `${c.publisher} ← ${c.of}`).join("\n") },
        t(`+${e.copies.length} cópia(s)`, `+${e.copies.length} copy(ies)`)) : null,
      ...e.tickers.slice(0, 6).map((tk: string) => el("button", { class: "ns-tk", onclick: () => open(tk) }, tk))))));
}

function themeList(v: View, th: any, prefs: any, open: (tk: string) => void): HTMLElement {
  const list = th.themes as any[];
  const head = th.lift_applied ? null : el("div", { class: "ns-muted" },
    t(`Base curta (${th.base_events} eventos antes dos últimos ${th.recent_days} dias): temas sem filtro de lift — palavras sempre presentes podem aparecer.`,
      `Short base (${th.base_events} events before the last ${th.recent_days} days): no lift filter — always-present words may show.`));
  if (!list.length) return el("div", {}, head, el("div", { class: "ns-muted" }, t("Nenhum termo repetido o bastante.", "No term repeated enough.")));
  return el("div", { class: "ns-list" }, head, ...list.map((x) => {
    const body = el("div", { class: "ns-th-stories", hidden: true },
      ...x.stories.map((s: any, i: number) => el("div", { class: "ns-st", role: "button", onclick: () => openStory(v, x.stories, i, prefs) },
        el("span", { class: "ns-pubc" }, s.publisher), el("span", {}, s.title), el("span", { class: "ns-tm" }, dateTime(s.latest)))));
    return el("div", { class: "ns-th" },
      el("div", { class: "ns-th-h", role: "button", onclick: () => { body.hidden = !body.hidden; } },
        el("b", { class: "ns-th-l" }, x.label),
        el("span", { class: "ns-th-m", title: t("eventos recentes · eventos na base · lift", "recent events · base events · lift") },
          `${x.events} ${t("ev.", "ev.")} · ${t("base", "base")} ${x.base_events} · lift ${num(x.lift, 1)}`)),
      el("div", { class: "ns-ev-s" }, el("span", { class: "ns-muted" }, x.sources.join(", ")),
        ...x.tickers.map((tk: string) => el("button", { class: "ns-tk", onclick: () => open(tk) }, tk))),
      body);
  }));
}

function notes(d: any): HTMLElement {
  return el("div", { class: "ns-notes" },
    el("div", { class: "note" }, el("b", {}, t("Método: ", "Method: ")), tr(d.rule)),
    el("div", { class: "note" }, el("b", {}, t("Cobertura: ", "Coverage: ")), tr(d.caveat),
      d.sources?.length ? ` ${t("Fontes ativas", "Enabled sources")}: ${[...new Set(d.sources.map((s: any) => s.publisher))].join(", ")}.` : ""));
}

// ================================================================== ticker detail
async function detail(v: View, ticker: string, src: string) {
  loading(v, t("notícias marcadas e pregões do ativo", "tagged news and the security's sessions"));
  let d: any;
  try {
    d = await api(`/api/nsig/${encodeURIComponent(ticker)}?${qs({ min_sources: src })}`, { signal: v.signal });
  } catch (e) {
    return showError(v, e);
  }
  const prefs = newsPrefs();
  const open = (tk: string) => v.retail([tk, ...v.ctx.tails.filter(isOpt)]);
  const accCard = (w: string) => {
    const a = d.acceleration[w];
    return el("div", { class: `ns-card ${a.signal ? "ns-card-on" : ""}` },
      el("div", { class: "ns-h" }, `${w}h`),
      el("div", { class: "ns-acc" }, el("b", {}, String(a.recent)), el("span", {}, ` ${t("artigos", "articles")}`)),
      a.status === "ok"
        ? el("div", { class: "ns-sub" }, `μ ${num(a.mean, 2)} · σ ${num(a.sd, 2)} · z `, zCell(a), ` · ${num(a.ratio, 1)}×`)
        : el("div", { class: "ns-sub ns-na" }, tr(a.reason)),
      a.low_coverage_now ? el("div", { class: "ns-sub ns-warn" }, t("cobertura baixa do feed agora", "low feed coverage now")) : null);
  };
  const s = d.sessions;
  const co = s?.cooccurrence;
  const chartBox = el("div", { class: "ns-chart" });
  const hourly = hourBars(d.hourly);
  const globalBox = el("div", { class: "ns-sec" }, el("div", { class: "ns-sh" }, t("Cobertura global & tom (GDELT) · Atenção (Wikipédia)", "Global coverage & tone (GDELT) · Attention (Wikipedia)")),
    el("div", { class: "ns-muted" }, t("Carregando GDELT e Wikimedia…", "Loading GDELT and Wikimedia…")));
  fill(v.body, el("div", { class: "ns-root" },
    el("div", { class: "ns-cards" },
      el("div", { class: "ns-card" }, el("div", { class: "ns-h" }, t("ATIVO", "SECURITY")), el("b", {}, d.ticker),
        el("div", { class: "ns-sub" }, d.tickers.length ? `${t("marcado como", "tagged as")} ${d.tickers.join(", ")}` : t("sem marcação no feed", "not tagged in the feed"))),
      ...["6", "12", "24"].map(accCard),
      el("div", { class: "ns-card" }, el("div", { class: "ns-h" }, t("MULTIFONTE", "MULTI-SOURCE")), el("b", {}, String(d.multi_events)),
        el("div", { class: "ns-sub" }, t(`eventos ≥ ${d.params.min_sources} veículos (60 dias)`, `events ≥ ${d.params.min_sources} outlets (60 days)`)))),
    el("div", { class: "ns-sh" }, t("Notícias por pregão × preço × volume financeiro (coocorrência, não causalidade)", "News per session × price × traded value (co-occurrence, not causation)")),
    s ? chartBox : el("div", { class: "ns-muted" }, `${t("Sem pregões", "No sessions")}: ${d.price_error ?? "—"}`),
    s ? coLine(co, s.pending) : null,
    el("div", { class: "ns-sh" }, t("Últimas 48 h por hora (barras) × perfil habitual da hora (linha, média dos 28 dias)", "Last 48 h by hour (bars) × usual hourly profile (line, 28-day mean)")),
    hourly,
    globalBox,
    el("div", { class: "ns-two" },
      el("div", { class: "ns-sec" }, el("div", { class: "ns-sh" }, t("Eventos do ativo", "The security's events")),
        eventList(v, d.events.slice(0, 25), d.events.slice(0, 25).map((e: any) => e.story), prefs, open)),
      el("div", { class: "ns-sec" }, el("div", { class: "ns-sh" }, t("Temas repetidos do ativo (7 dias vs 21 anteriores)", "The security's repeated themes (7 days vs the 21 before)")),
        themeList(v, d.themes, prefs, open))),
    notes(d)));
  if (s) drawChart(v, chartBox, s.rows); // the box is in the panel already (fill); autoSize follows its width
  void loadGlobalAndAttn(v, globalBox, d.ticker);
  v.subtitle(`${d.ticker} · 24h ${d.acceleration["24"].recent} ${t("artigos", "articles")}`);
  v.setExport(() => ({ name: `nsig_${d.ticker}`, header: ["date", "covered", "articles", "events", "feed_items", "close", "ret", "traded", "relvol", "abnormal"],
    rows: (s?.rows ?? []).map((r: any) => [r.date, r.covered ? 1 : 0, r.articles, r.stories, r.feed_items, r.close, r.ret, r.traded, r.relvol, r.abnormal ? 1 : 0]) }));
  v.status({ source: `NEWS + ${d.price_source || "CHART"}`, base: t("contagem de manchetes marcadas; pregões diários", "tagged headline counts; daily sessions"),
             ingested: d.as_of, badge: "fresh", badgeText: t("calculado", "computed") });
}

function coLine(co: any, pending: number): HTMLElement {
  const pend = pending ? ` ${t(`${pending} artigo(s) depois do último pregão (pendentes).`, `${pending} article(s) after the last session (pending).`)}` : "";
  if (!co || co.status !== "ok") return el("div", { class: "ns-co ns-muted" }, `${tr(co?.reason)}.${pend}`);
  return el("div", { class: "ns-co" },
    t(`Pregões com cobertura alta (≥ ${num(co.threshold, 1)} artigos): ${co.high_sessions} de ${co.sessions}. `,
      `High-coverage sessions (≥ ${num(co.threshold, 1)} articles): ${co.high_sessions} of ${co.sessions}. `),
    el("b", {}, t("|Retorno| médio ", "Mean |return| ")), `${pct(co.abs_ret_high, 2)} ${t("vs", "vs")} ${pct(co.abs_ret_other, 2)}; `,
    el("b", {}, t("vol. relativo médio ", "mean relative volume ")), `${co.relvol_high == null ? "—" : num(co.relvol_high, 2) + "×"} vs ${co.relvol_other == null ? "—" : num(co.relvol_other, 2) + "×"}; `,
    el("b", {}, t("volume anormal ", "abnormal volume ")), `${co.abnormal_vol_high} vs ${co.abnormal_vol_other} ${t("pregões", "sessions")}. `,
    el("span", { class: "ns-muted" }, t("Coocorrência: a notícia pode seguir o movimento tanto quanto antecedê-lo.", "Co-occurrence: news may follow a move as often as precede it.")), pend);
}

function drawChart(v: View, box: HTMLElement, rows: any[]) {
  const chart = makeChart(v, box);
  chart.applyOptions({ rightPriceScale: { minimumWidth: 64 } });
  const price = chart.addSeries(LineSeries, { lineWidth: 2, priceLineVisible: false, title: "" }, 0);
  price.setData(rows.map((r) => ({ time: r.date as Time, value: r.close })));
  const vol = chart.addSeries(HistogramSeries, { priceLineVisible: false, lastValueVisible: false, title: "",
    priceFormat: { type: "custom", formatter: (x: number) => big(x), minMove: 1 } }, 1);
  const avg = chart.addSeries(LineSeries, { lineWidth: 1, lineStyle: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }, 1);
  avg.setData(rows.filter((r) => r.adtv20 != null).map((r) => ({ time: r.date as Time, value: r.adtv20 })));
  const news = chart.addSeries(HistogramSeries, { priceLineVisible: false, title: "", priceFormat: { type: "custom", formatter: (x: number) => num(x, 0), minMove: 1 } }, 2);
  // Series colours from the tokens, painted again when the theme (or the colour-blind palette) changes.
  const paint = () => {
    const c = tokens("up", "down", "warn", "accent", "text-muted", "chart-line");
    price.applyOptions({ color: c["chart-line"] });
    avg.applyOptions({ color: c["text-muted"] });
    vol.setData(rows.map((r) => ({ time: r.date as Time, value: r.traded ?? 0, color: r.abnormal ? c.warn : (r.ret ?? 0) < 0 ? c.down : c.up })));
    // Sessions without feed coverage: no bar (missing, not zero).
    news.setData(rows.map((r) => (r.covered ? { time: r.date as Time, value: r.articles, color: c.accent } : { time: r.date as Time })) as any);
  };
  paint();
  v.onDispose(onThemeChange(paint));
  const ps = chart.panes();
  ps[0]?.setStretchFactor(2);
  ps[1]?.setStretchFactor(1);
  ps[2]?.setStretchFactor(1);
  chart.timeScale().fitContent();
  const labels = el("div", { class: "ns-legend" },
    el("span", { class: "ns-lg-px" }, t("■ fechamento", "■ close")),
    el("span", {}, t("■ volume financeiro (", "■ traded value ("), el("span", { class: "ns-lg-ab" }, t("âmbar = ≥ 2× média 20", "amber = ≥ 2× 20-session mean")), ")"),
    el("span", { class: "ns-lg-news" }, t("■ artigos por pregão (sem barra = sem cobertura)", "■ articles per session (no bar = not covered)")));
  box.before(labels);
}

function hourBars(hours: any[]): HTMLElement {
  const NS = "http://www.w3.org/2000/svg";
  const W = 960, H = 110, pad = 18, bw = (W - 2 * pad) / hours.length;
  const max = Math.max(1, ...hours.map((h) => Math.max(h.articles, h.expected ?? 0)));
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("class", "ns-hours");
  const add = (tag: string, a: Record<string, string | number>, text?: string) => {
    const e = document.createElementNS(NS, tag);
    for (const [k, x] of Object.entries(a)) e.setAttribute(k, String(x));
    if (text != null) e.textContent = text;
    svg.appendChild(e);
    return e;
  };
  const y = (n: number) => H - pad - (n / max) * (H - 2 * pad);
  hours.forEach((h, i) => {
    const x = pad + i * bw;
    const r = add("rect", { x: x + 1, y: y(h.articles), width: Math.max(1, bw - 2), height: H - pad - y(h.articles), class: "ns-hbar" });
    const tt = document.createElementNS(NS, "title");
    tt.textContent = `${dateTime(h.start)} — ${h.articles} ${t("artigos", "articles")}${h.expected != null ? ` · ${t("habitual", "usual")} ${num(h.expected, 2)}` : ""}`;
    r.appendChild(tt);
    if (i % 6 === 0) add("text", { x, y: H - 4, class: "ns-htick" }, hhmm(h.start));
  });
  if (hours.some((h) => h.expected != null)) {
    add("polyline", { class: "ns-hexp", points: hours.map((h, i) => `${pad + i * bw + bw / 2},${y(h.expected ?? 0)}`).join(" ") });
  }
  add("text", { x: W - pad, y: 12, class: "ns-htick", "text-anchor": "end" }, `max ${max < 10 ? num(max, 1) : Math.round(max)}`);
  return el("div", { class: "ns-hwrap" }, svg);
}

/** Lazy GDELT global volume/tone + Wikimedia attention cards for NSIG ticker detail (never blocks local NSIG). */
async function loadGlobalAndAttn(v: View, host: HTMLElement, ticker: string) {
  const [gdRes, artRes, atRes] = await Promise.all([
    api(`/api/gdelt/timeline?${qs({ ticker, timespan: "3m" })}`, { signal: v.signal }).then((d) => ({ d }), (e) => ({ e })),
    api(`/api/gdelt/articles?${qs({ ticker, limit: 8 })}`, { signal: v.signal }).then((d) => ({ d }), (e) => ({ e })),
    api(`/api/attn/${encodeURIComponent(ticker)}?${qs({ days: 90, prices: 0 })}`, { signal: v.signal }).then((d) => ({ d }), (e) => ({ e })),
  ]);
  if (v.signal.aborted || !host.isConnected) return;
  const gd = "d" in gdRes ? gdRes.d : null;
  const articleFeed = "d" in artRes ? artRes.d : null;
  const arts = articleFeed?.items ?? [];
  const at = "d" in atRes ? atRes.d : null;
  const card = (h: string, val: string, sub?: string, cls = "") =>
    el("div", { class: `ns-card ${cls}`.trim() }, el("div", { class: "ns-h" }, h), el("b", {}, val), sub ? el("div", { class: "ns-sub" }, sub) : null);

  const cards = el("div", { class: "ns-cards" },
    gd ? card("GDELT VOL 7D", gd.vol_7d != null ? num(gd.vol_7d, 4) : "—",
              `${t("base", "base")} ${gd.vol_mean != null ? num(gd.vol_mean, 4) : "—"} · z ${gd.vol_z != null ? num(gd.vol_z, 2) : "—"}`,
              gd.signal ? "ns-card-on" : "")
       : card("GDELT VOL", "—", "e" in gdRes ? String(gdRes.e?.message ?? gdRes.e).slice(0, 80) : ""),
    gd ? card(t("GDELT TOM 7D", "GDELT TONE 7D"), gd.tone_7d != null ? num(gd.tone_7d, 2) : "—",
              `${t("base", "base")} ${gd.tone_mean != null ? num(gd.tone_mean, 2) : "—"} · Δ ${gd.tone_delta != null ? `${gd.tone_delta > 0 ? "+" : ""}${num(gd.tone_delta, 2)}` : "—"}`)
       : null,
    at ? el("div", { class: `ns-card ${at.spike ? "ns-card-on" : ""}` },
            el("div", { class: "ns-h" }, t("ATENÇÃO WIKIPÉDIA (7D)", "WIKIPEDIA ATTENTION (7D)")),
            el("b", {}, at.avg_7d != null ? `${big(at.avg_7d)}/d` : "—"),
            el("div", { class: "ns-sub" }, `z ${at.z_7d != null ? num(at.z_7d, 2) : "—"} · ${at.ratio_7d != null ? `${num(at.ratio_7d, 2)}×` : "—"} · `,
               el("button", { type: "button", class: "ns-tk", onclick: () => v.run(`ATTN ${ticker}`) }, "ATTN")))
       : card(t("ATENÇÃO WIKIPÉDIA", "WIKIPEDIA ATTENTION"), "—", "e" in atRes ? String(atRes.e?.message ?? atRes.e).slice(0, 80) : ""));

  const hlList = arts.length
    ? el("div", { class: "ns-list" }, ...arts.map((a: any, i: number) => el("div", { class: "ns-ev" },
        a.brapi_id ? el("button", { type: "button", class: "ns-ev-t", onclick: () => openStory(v, arts, i, newsPrefs()) }, a.title)
          : el("a", { href: a.url, target: "_blank", rel: "noopener noreferrer", class: "ns-ev-t" }, a.title),
        el("div", { class: "ns-ev-s" },
          el("span", { class: "ns-pub" }, a.domain ?? "GDELT"),
          a.published_at ? el("span", { class: "ns-tm" }, dateTime(a.published_at)) : null,
          a.tone != null ? el("span", { class: `ns-tm ${signClass(a.tone)}` }, `tom ${num(a.tone, 2)}`) : null))))
    : null;

  fill(host,
    el("div", { class: "ns-sh" }, t("Cobertura global & tom (GDELT) · Atenção (Wikipédia)", "Global coverage & tone (GDELT) · Attention (Wikipedia)")),
    cards,
    hlList ? el("div", { class: "ns-sh", title: articleFeed?.brapi_error ?? "" },
      t("Manchetes recentes", "Recent headlines"), " | ", articleFeed?.source ?? "GDELT") : null,
    hlList);
}
