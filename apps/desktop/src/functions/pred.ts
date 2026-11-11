// PRED: read-only prediction-markets monitor over Kalshi and Polymarket (worker: predmkt.py + sources/kalshi.py,
// sources/polymarket_gamma.py). Numbered category tabs (1–8) and the FOMC / Copom / CPI odds pages (9–11), a sortable
// table (question, venue, leading outcome, Yes %, 24 h change, volumes, close date); a row opens the event's page with
// the probability chart (up to four outcomes), every outcome, the order book, the strike distribution of Kalshi
// ladders and the rules text. Tails: PRED FED | BRASIL | INFL | ECON | POLITICS | GEO | CRYPTO | FOMC | COPOM | CPI,
// PRED <words> (search), KALSHI | POLY (one venue), K:<event> / P:<event> (detail), 1D…MAX, O:<outcome>.
// No trading, no keys: prices are implied probabilities, not forecasts.
import "./pred.css";
import { LineSeries, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, dateTime, num, signClass, t } from "../format";
import { actBtn, box, boxHead, head, kvStrip, numberKeys, redBar, subsRow, tabsRow } from "../screen";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { cssVar, makeChart } from "./charts";
import { themedChart, tokenSeries } from "./seriespaint";

type Page = { tail: string; pt: string; en: string; kind: "list" | "fomc" | "copom" | "cpi" };
const PAGES: Page[] = [
  { tail: "TOP", pt: "Destaques", en: "Top", kind: "list" },
  { tail: "FED", pt: "Fed / juros EUA", en: "Fed / US rates", kind: "list" },
  { tail: "INFL", pt: "Inflação", en: "Inflation", kind: "list" },
  { tail: "ECON", pt: "Economia", en: "Economics", kind: "list" },
  { tail: "BRASIL", pt: "Brasil", en: "Brazil", kind: "list" },
  { tail: "POLITICS", pt: "Política", en: "Politics", kind: "list" },
  { tail: "GEO", pt: "Geopolítica", en: "Geopolitics", kind: "list" },
  { tail: "CRYPTO", pt: "Cripto", en: "Crypto", kind: "list" },
  { tail: "FOMC", pt: "Odds FOMC", en: "FOMC odds", kind: "fomc" },
  { tail: "COPOM", pt: "Odds Copom", en: "Copom odds", kind: "copom" },
  { tail: "CPI", pt: "Odds CPI EUA", en: "US CPI odds", kind: "cpi" },
];
const ALIASES: Record<string, string> = { ALL: "TOP", BR: "BRASIL", BRAZIL: "BRASIL", RATES: "FED", JUROS: "FED", INFLATION: "INFL",
  "INFLAÇÃO": "INFL", INFLACAO: "INFL", ECONOMY: "ECON", ECONOMIA: "ECON", POLITICA: "POLITICS", "POLÍTICA": "POLITICS",
  POL: "POLITICS", GEOPOLITICS: "GEO", CRIPTO: "CRYPTO", SELIC: "COPOM" };
const VENUES: [tail: string, id: string | null, label: string][] = [["", null, ""], ["KALSHI", "kalshi", "Kalshi"], ["POLY", "polymarket", "Polymarket"]];
const RANGES = ["1D", "1W", "1M", "3M", "MAX"];
const SRC = "Kalshi · Polymarket (API pública)";
const venueName = (v: string) => (v === "kalshi" ? "Kalshi" : "Polymarket");
const venueTag = (v: string) => (v === "kalshi" ? "K" : "P");
const pp = (x: number | null | undefined, d = 1) => (x == null ? "—" : `${num(x * 100, d)}%`);
const dpp = (x: number | null | undefined) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x * 100, 1)}`);
const outName = (s: string | null | undefined) => (s === "Yes" ? t("Sim", "Yes") : s ?? "—");
const unitOf = (u: string | undefined) => (u === "contracts" ? t("contr.", "contr.") : "US$");
/** The list tails each panel last showed, for the detail page's Back. */
const lastList = new Map<number, string[]>();

interface Parsed { page: Page; venue: (typeof VENUES)[number]; q: string | null; detail: { venue: string; id: string } | null;
  range: string; outcome: string | null }

function parse(tails: string[]): Parsed {
  const up = tails.map((x) => x.toUpperCase());
  const venue = VENUES.find((x) => x[0] && (up.includes(x[0]) || (x[0] === "POLY" && up.includes("POLYMARKET")))) ?? VENUES[0];
  const det = tails.find((x) => /^[KP]:/i.test(x));
  const range = up.find((x) => RANGES.includes(x)) ?? "1M";
  const oc = tails.find((x) => /^O:/i.test(x));
  const rest = tails.filter((x, i) => !["KALSHI", "POLY", "POLYMARKET"].includes(up[i]) && x !== det && x !== oc && !RANGES.includes(up[i]));
  const one = rest.length === 1 ? (ALIASES[rest[0].toUpperCase()] ?? rest[0].toUpperCase()) : null;
  const page = PAGES.find((p) => p.tail === one) ?? PAGES[0];
  const q = rest.length && !(one && PAGES.some((p) => p.tail === one)) ? rest.join(" ").toLowerCase() : null;
  return { page, venue, q, range, outcome: oc ? oc.slice(2) : null,
           detail: det ? { venue: det[0].toUpperCase() === "K" ? "kalshi" : "polymarket", id: det.slice(2) } : null };
}

register({
  name: "PRED",
  title: ["Mercados de previsão (Kalshi, Polymarket)", "Prediction markets (Kalshi, Polymarket)"],
  aliases: ["KALSHI", "POLYMARKET", "ODDS"],
  tails: [...PAGES.map((p) => p.tail), ...Object.keys(ALIASES), "KALSHI", "POLY", "POLYMARKET", ...RANGES],
  usage: "PRED [FED|INFL|ECON|BRASIL|POLITICS|GEO|CRYPTO|FOMC|COPOM|CPI|<palavras>] [KALSHI|POLY]",
  examples: ["PRED FED", "PRED BRASIL", "PRED FOMC", "PRED inflação brasil", "PRED bitcoin POLY"],
  help: [
    "Monitor somente leitura de mercados de previsão da Kalshi e da Polymarket (sem conta, sem chaves, sem ordens). Abas numeradas por categoria (Fed/juros EUA, inflação, economia, Brasil, política, geopolítica, cripto) e as páginas de odds de FOMC, Copom e CPI EUA; PRED <palavras> busca nas duas plataformas (português ou inglês). Cada linha é um evento: o resultado líder (o mais provável; nas escadas de strikes da Kalshi, o strike mais perto de 50%), Sim %, variação em 24 h (pontos percentuais), volume total e de 24 h (Kalshi em contratos de US$ 1; Polymarket em US$) e data de encerramento. Clique abre o evento: gráfico de probabilidade, todos os resultados, livro de ofertas, distribuição implícita (escadas Kalshi) e regras de liquidação. Preços são probabilidades implícitas definidas por quem negocia — não são previsões; incluem spread, taxas e prêmio de risco, e mercados com pouco volume podem estar desatualizados. A negociação na Kalshi é restrita a residentes dos EUA e a Polymarket bloqueia algumas jurisdições; os dados públicos de mercado são lidos apenas para consulta. Atualiza a cada 60 s.",
    "Read-only monitor of Kalshi and Polymarket prediction markets (no account, no keys, no orders). Numbered tabs per category (Fed/US rates, inflation, economics, Brazil, politics, geopolitics, crypto) and the FOMC, Copom and US CPI odds pages; PRED <words> searches both venues (Portuguese or English). Each row is an event: the leading outcome (the most likely; on Kalshi strike ladders, the strike nearest 50%), Yes %, 24 h change (percentage points), total and 24 h volume (Kalshi in US$1 contracts; Polymarket in US$) and close date. Click opens the event: probability chart, every outcome, order book, implied distribution (Kalshi ladders) and settlement rules. Prices are implied probabilities set by traders — not forecasts; they include spread, fees and risk premia, and thinly traded markets can be stale. Trading on Kalshi is limited to US residents and Polymarket blocks some jurisdictions; the public market data is read for reference only. Refreshes every 60 s.",
  ],
  async render(v) {
    const p = parse(v.ctx.tails);
    if (p.detail) return renderDetail(v, p);
    lastList.set(v.panelId, v.ctx.tails);
    const go = (pg: Page, vn = p.venue) => v.retail([pg.tail, ...(vn[0] ? [vn[0]] : [])].filter((x) => x !== "TOP"));
    const input = el("input", { class: "field pred-q", placeholder: t("buscar (ex.: inflação brasil, bitcoin, eleição)", "search (e.g. brazil inflation, bitcoin)"),
      value: p.q ?? "", spellcheck: "false",
      onkeydown: (e: KeyboardEvent) => {
        e.stopPropagation();  // typing here is a search, not the terminal's command line
        if (e.key !== "Enter") return;
        const words = (e.currentTarget as HTMLInputElement).value.trim().split(/\s+/).filter(Boolean);
        v.retail([...words, ...(p.venue[0] ? [p.venue[0]] : [])]);
      } });
    const isOdds = p.page.kind !== "list";
    v.tool.replaceChildren(head(
      redBar({ acts: [], right: [p.q ? t(`Busca: “${p.q}”`, `Search: “${p.q}”`) : t("Mercados de previsão — Kalshi · Polymarket", "Prediction markets — Kalshi · Polymarket")] }),
      tabsRow(PAGES.map((pg, i) => ({ label: t(pg.pt, pg.en), n: i + 1, on: !p.q && pg === p.page, run: () => go(pg) }))),
      isOdds ? null : el("div", { class: "fa-subs pred-subs" },
        ...subsRow(VENUES.map((x) => ({ label: x[0] ? x[2] : t("Todas as plataformas", "All venues"), on: x === p.venue,
                                        run: () => v.retail([...(p.q ? p.q.split(" ") : p.page.tail === "TOP" ? [] : [p.page.tail]), ...(x[0] ? [x[0]] : [])]) }))).children,
        el("span", { class: "pred-qwrap" }, input))));
    numberKeys(v, (n) => (n >= 1 && n <= PAGES.length ? (go(PAGES[n - 1]), true) : false));
    if (p.page.kind === "fomc" || p.page.kind === "copom") return renderBank(v, p.page.kind);
    if (p.page.kind === "cpi") return renderCpi(v);
    const paint = async (first: boolean) => {
      if (first) loading(v, SRC);
      try {
        const d = await api(`/api/pred/markets?${qs({ cat: p.q ? undefined : p.page.tail, q: p.q ?? undefined, venue: p.venue[1] ?? undefined })}`,
                            { signal: v.signal, timeoutMs: 60_000 });
        const rows: any[] = d.rows;
        const cols: Col<any>[] = [
          { key: "question", label: t("Evento", "Event"), title: (r) => r.top.map((o: any) => `${outName(o.name)}: ${pp(o.price)}`).join(" · "),
            fmt: (x, r) => el("span", { class: "pred-q-cell" }, x, r.restricted ? el("span", { class: "pred-tag", title: t("Restrito em algumas jurisdições", "Restricted in some jurisdictions") }, "R") : null) },
          { key: "venue", label: t("Plataforma", "Venue"), fmt: (x) => venueName(x), width: "86px" },
          { key: "lead", label: t("Resultado líder", "Leading outcome"), fmt: (x, r) => (r.n_outcomes > 1 ? `${outName(x)} (${r.n_outcomes})` : outName(x)) },
          { key: "prob", label: t("Sim %", "Yes %"), num: true, fmt: (x) => pp(x), cls: () => "pred-prob", width: "64px",
            headTitle: t("Preço do contrato SIM do resultado líder = probabilidade implícita", "Price of the leading outcome's YES contract = implied probability") },
          { key: "change24", label: "Δ 24h", num: true, fmt: (x) => dpp(x), cls: (x) => signClass(x), width: "62px",
            headTitle: t("Variação em 24 h, pontos percentuais", "24 h change, percentage points") },
          { key: "volume24", label: "Vol 24h", num: true, fmt: (x, r) => (x == null ? "—" : `${big(x)} ${unitOf(r.volume_unit)}`), width: "100px" },
          { key: "volume", label: t("Volume", "Volume"), num: true, fmt: (x, r) => (x == null ? "—" : `${big(x)} ${unitOf(r.volume_unit)}`), width: "100px" },
          { key: "close_time", label: t("Encerra", "Closes"), fmt: (x) => (x ? date(x) : "—"), raw: (r) => r.close_time ?? "9999", width: "86px" },
        ];
        const errs = Object.entries(d.errors ?? {});
        fill(v.body,
          rows.length ? table(rows, cols, { sortable: true, numbered: true, fit: true, rowClass: () => "pred-row",
                                            onRow: (r) => v.run(`PRED ${venueTag(r.venue)}:${r.id}`) })
            : el("div", { class: "empty" }, t("Nenhum mercado aberto encontrado.", "No open market found.")),
          errs.length ? el("div", { class: "scr-note" }, errs.map(([k, e]) => `${k}: ${e}`).join(" · ")) : null,
          el("div", { class: "scr-note" }, t(
            "Preços = probabilidades implícitas (não previsões). Kalshi: volume em contratos de US$ 1; Polymarket: US$. R = negociação restrita em algumas jurisdições.",
            "Prices = implied probabilities (not forecasts). Kalshi: volume in US$1 contracts; Polymarket: US$. R = trading restricted in some jurisdictions.")));
        v.setExport(() => tableExport(`pred_${(p.q ?? p.page.tail).replace(/\W+/g, "_").toLowerCase()}`, rows, cols));
        v.status({ source: SRC, base: `${rows.length} ${t("eventos", "events")}`, ...sourceBadge(SRC, d.ingested_at, 5, d.stale) });
      } catch (e) {
        if (first) showError(v, e);
      }
    };
    await paint(true);
    const timer = setInterval(() => paint(false), 60_000);
    v.onDispose(() => clearInterval(timer));
  },
});

// ------------------------------------------------------------------ detail page

/** Line tokens of the outcomes (re-read when the theme changes). */
const LINE_TOKENS = ["--series-1", "--series-2", "--series-3", "--series-4", "--series-5", "--series-6", "--series-7", "--series-8"];

function probChart(v: View, series: { id: string; name: string; points: [number, number][] }[], sel: string | null) {
  const boxEl = el("div", { class: "chart-box pred-chart-box" });
  const tok = (i: number) => LINE_TOKENS[i % LINE_TOKENS.length];
  const legend = el("div", { class: "pred-legend" }, ...series.map((s, i) =>
    el("span", { style: { color: `var(${tok(i)})` }, class: s.id === sel ? "on" : "" }, `■ ${outName(s.name)}`)));
  const wrap = el("div", { class: "pred-chart" }, legend, boxEl);
  requestAnimationFrame(() => {
    if (!boxEl.isConnected) return;
    const chart = themedChart(v, makeChart(v, boxEl));
    const fmt = (x: number) => `${num(x, x < 1 ? 2 : 0)}%`;
    chart.applyOptions({ localization: { priceFormatter: fmt }, timeScale: { timeVisible: true, secondsVisible: false } });
    series.forEach((s, i) => {
      const seen = new Set<number>();
      const data = s.points.filter(([ts]) => (seen.has(ts) ? false : (seen.add(ts), true)))
        .map(([ts, p]) => ({ time: ts as Time, value: p * 100 }));
      const line = tokenSeries(v, chart.addSeries(LineSeries, { color: cssVar(tok(i)), lineWidth: (s.id === sel ? 3 : 2) as any,
        priceFormat: { type: "custom", formatter: fmt, minMove: 0.01 }, priceLineVisible: false, lastValueVisible: true }), tok(i));
      line.setData(data);
    });
    chart.timeScale().fitContent();
  });
  return wrap;
}

function bookBox(ob: any | null, unit: string) {
  if (!ob) return el("div", { class: "scr-note" }, t("Livro indisponível.", "Book unavailable."));
  const n = Math.max(ob.bids.length, ob.asks.length, 1);
  const maxSz = Math.max(1, ...ob.bids.map((x: number[]) => x[1]), ...ob.asks.map((x: number[]) => x[1]));
  const bar = (sz: number | undefined, side: string) => el("span", { class: `pred-depth ${side}`, style: { width: `${Math.round(((sz ?? 0) / maxSz) * 100)}%` } });
  const rows = Array.from({ length: Math.min(n, 12) }, (_, i) => {
    const b = ob.bids[i], a = ob.asks[i];
    return el("tr", {},
      el("td", { class: "pred-bsz" }, bar(b?.[1], "bid"), b ? big(b[1], 1) : ""),
      el("td", { class: "scr-up" }, b ? num(b[0] * 100, 1) : ""),
      el("td", { class: "scr-down" }, a ? num(a[0] * 100, 1) : ""),
      el("td", { class: "pred-asz" }, bar(a?.[1], "ask"), a ? big(a[1], 1) : ""));
  });
  const spread = ob.bids[0] && ob.asks[0] ? (ob.asks[0][0] - ob.bids[0][0]) * 100 : null;
  return el("div", {},
    el("table", { class: "scr-tbl pred-book" },
      el("thead", {}, el("tr", {}, el("th", {}, `${t("Qtd", "Size")} (${unit})`), el("th", {}, t("Compra ¢", "Bid ¢")), el("th", {}, t("Venda ¢", "Ask ¢")), el("th", {}, t("Qtd", "Size")))),
      el("tbody", {}, ...rows)),
    el("div", { class: "scr-note" }, spread == null ? "" : `${t("Spread", "Spread")} ${num(spread, 1)} ¢ · ${t("lado SIM do resultado selecionado", "YES side of the selected outcome")}`));
}

function distBox(dist: any) {
  const max = Math.max(...dist.buckets.map((b: any) => b.p), 0.0001);
  return el("div", {},
    el("table", { class: "scr-tbl pred-dist" }, el("tbody", {}, ...dist.buckets.filter((b: any) => b.p >= 0.0005).map((b: any) =>
      el("tr", { class: b.label === dist.mode ? "on" : "" },
        el("td", {}, b.label),
        el("td", { class: "pred-dbar" }, el("span", { style: { width: `${Math.round((b.p / max) * 100)}%` } })),
        el("td", {}, pp(b.p)))))),
    el("div", { class: "scr-note" }, `${t("Mediana", "Median")} ${dist.median ?? "—"} · ${t("média", "mean")} ${num(dist.mean, 3)} · ${t(
      "das cotações 'acima de X' (cumulativas), cada faixa ≥ 0 e normalizada", "from the 'above X' quotes (cumulative), each band ≥ 0 and normalised")}`));
}

async function renderDetail(v: View, p: Parsed) {
  const det = p.detail!;
  const listTails = lastList.get(v.panelId) ?? [];
  const back = () => v.run(["PRED", ...listTails].join(" "));
  const base = [`${venueTag(det.venue)}:${det.id}`];
  const retail = (range: string, outcome: string | null) => v.retail([...base, ...(range !== "1M" ? [range] : []), ...(outcome ? [`O:${outcome}`] : [])]);
  loading(v, venueName(det.venue));
  let d: any;
  try {
    d = await api(`/api/pred/event/${det.venue}/${encodeURIComponent(det.id)}?${qs({ range: p.range, outcome: p.outcome ?? undefined })}`,
                  { signal: v.signal, timeoutMs: 60_000 });
  } catch (e) {
    v.tool.replaceChildren(head(redBar({ acts: [actBtn(1, t("Voltar", "Back"), back)], right: [`${venueName(det.venue)} · ${det.id}`] })));
    return showError(v, e);
  }
  const outs: any[] = d.outcomes;
  const sel = outs.find((o) => o.id === d.selected) ?? outs[0];
  v.tool.replaceChildren(head(
    redBar({ acts: [actBtn(1, t("Voltar", "Back"), back),
                    actBtn(2, `${t("Abrir na", "Open on")} ${venueName(det.venue)} ↗`, () => d.url && window.open(d.url, "_blank", "noopener"), { disabled: !d.url })],
             right: [el("span", { class: "pred-title", title: d.question }, d.question)] }),
    subsRow(RANGES.map((r, i) => ({ label: r, n: 11 + i, on: r === p.range, run: () => retail(r, p.outcome) }))),
    kvStrip([
      [t("Resultado", "Outcome"), outName(sel?.name)],
      [t("Prob.", "Prob."), pp(sel?.price), "pred-prob"],
      ["Δ 24h", dpp(sel?.change24), sel?.change24 > 0 ? "scr-up" : sel?.change24 < 0 ? "scr-down" : ""],
      [t("Compra", "Bid"), pp(sel?.bid)], [t("Venda", "Ask"), pp(sel?.ask)],
      ["Vol", d.volume == null ? "—" : `${big(d.volume)} ${unitOf(d.volume_unit)}`],
      ["Vol 24h", d.volume24 == null ? "—" : `${big(d.volume24)} ${unitOf(d.volume_unit)}`],
      d.open_interest != null ? [t("Em aberto", "Open int."), `${big(d.open_interest)} ${unitOf(d.volume_unit)}`] : null,
      d.liquidity != null ? [t("Liquidez", "Liquidity"), `${big(d.liquidity)} US$`] : null,
      [t("Encerra", "Closes"), sel?.close_time ? dateTime(sel.close_time) : "—"],
    ], d.question)));
  numberKeys(v, (n) => {
    if (n === 1) { back(); return true; }
    if (n === 2 && d.url) { window.open(d.url, "_blank", "noopener"); return true; }
    if (n >= 11 && n < 11 + RANGES.length) { retail(RANGES[n - 11], p.outcome); return true; }
    return false;
  });
  const oCols: Col<any>[] = [
    { key: "name", label: t("Resultado", "Outcome"), fmt: (x) => outName(x), title: (r) => r.question ?? r.name },
    { key: "price", label: t("Prob.", "Prob."), num: true, fmt: (x) => pp(x), cls: () => "pred-prob" },
    { key: "bid", label: t("Compra", "Bid"), num: true, fmt: (x) => pp(x) },
    { key: "ask", label: t("Venda", "Ask"), num: true, fmt: (x) => pp(x) },
    { key: "change24", label: "Δ 24h", num: true, fmt: (x) => dpp(x), cls: (x) => signClass(x) },
    { key: "volume24", label: "Vol 24h", num: true, fmt: (x) => big(x) },
    { key: "volume", label: "Vol", num: true, fmt: (x) => big(x) },
    { key: "close_time", label: t("Encerra", "Closes"), fmt: (x) => (x ? date(x) : "—") },
  ];
  const rules = sel?.rules || d.rules;
  const errs = Object.entries(d.errors ?? {});
  const side = el("div", { class: "scr-side pred-side" },
    box(boxHead(null, `${t("Livro de ofertas", "Order book")} · ${outName(sel?.name)}`), bookBox(d.book, d.venue === "kalshi" ? t("contr.", "contr.") : t("cotas", "shares"))),
    d.distribution ? box(boxHead(null, t("Distribuição implícita", "Implied distribution")), distBox(d.distribution)) : null,
    box(boxHead(null, t("Regras de liquidação", "Settlement rules")),
      el("div", { class: "pred-rules" }, rules ?? t("Sem texto de regras.", "No rules text.")),
      d.sources?.length ? el("div", { class: "scr-note" }, `${t("Fonte de liquidação", "Settlement source")}: ${d.sources.join(", ")}`) : null),
    el("div", { class: "scr-note" }, t(
      "Preços são probabilidades implícitas do mercado — não previsões. Somente leitura; a negociação nessas plataformas é restrita por jurisdição.",
      "Prices are the market's implied probabilities — not forecasts. Read only; trading on these venues is restricted by jurisdiction.")),
    errs.length ? el("div", { class: "scr-note" }, errs.map(([k, e]) => `${k}: ${e}`).join(" · ")) : null);
  const main = el("div", { class: "scr-main pred-main" },
    box(boxHead(null, `${t("Probabilidade", "Probability")} · ${p.range}`), d.history.length
      ? probChart(v, d.history, sel?.id ?? null) : el("div", { class: "scr-note" }, t("Sem histórico.", "No history."))),
    el("div", { class: "pred-outs" }, table(outs, oCols, { sortable: true, rowClass: (r) => (r.id === sel?.id ? "pred-sel" : ""),
                                                          onRow: (r) => retail(p.range, r.id) })));
  fill(v.body, el("div", { class: "scr-split pred-split" }, main, side));
  v.setExport(() => tableExport(`pred_${det.id.toLowerCase()}`, outs, oCols));
  v.status({ source: `${d.source} (API pública)`, base: `${outs.length} ${t("resultados", "outcomes")}`,
             ...sourceBadge(d.source, d.ingested_at, 5, d.stale) });
}

// ------------------------------------------------------------------ odds pages (FOMC, Copom, CPI)

async function renderBank(v: View, kind: "fomc" | "copom") {
  loading(v, SRC);
  try {
    const d = await api(`/api/pred/${kind}`, { signal: v.signal, timeoutMs: 60_000 });
    const decs: [string, string, string, number][] = d.decisions;
    const cell = (b: any, k: string) => (b && b.probs[k] != null ? pp(b.probs[k]) : "—");
    const head1 = el("tr", {}, el("th", {}, t("Reunião", "Meeting")), el("th", {}, t("Fonte", "Source")),
      ...decs.map(([, pt, en]) => el("th", {}, t(pt, en))), el("th", { title: t("Variação esperada da taxa (≥50 bp conta como 50)", "Expected rate change (≥50 bp counted as 50)") }, t("Δ esp. bp", "Exp. Δ bp")),
      kind === "fomc" ? el("th", { title: t("Faixa mediana do limite superior (escada KXFED)", "Median band of the upper bound (KXFED ladder)") }, t("Taxa mediana", "Median rate")) : null);
    const rows: HTMLElement[] = [];
    for (const m of d.meetings) {
      const lines: [string, any, string | null][] = [["Kalshi", m.kalshi, m.kalshi?.url], ["Polymarket", m.polymarket, m.polymarket?.url],
                                                     [t("Média", "Blend"), m.blend ? { probs: m.blend } : null, null]];
      lines.forEach(([src, b, url], i) => {
        if (!b && i < 2) return;
        const best = b ? decs.reduce((a, x) => ((b.probs[x[0]] ?? -1) > (b.probs[a[0]] ?? -1) ? x : a))[0] : null;
        rows.push(el("tr", { class: i === 2 ? "pred-blend" : "" },
          el("td", {}, i === 0 || (i === 1 && !m.kalshi) ? `${m.date ? date(m.date) : m.meeting}` : ""),
          el("td", {}, url ? el("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, src) : src),
          ...decs.map(([k]) => el("td", { class: k === best ? "pred-best" : "" }, cell(b, k))),
          el("td", {}, b?.exp_bps != null ? `${b.exp_bps > 0 ? "+" : ""}${num(b.exp_bps, 1)}` : ""),
          kind === "fomc" ? el("td", {}, i === 0 && m.kalshi_rate ? `${m.kalshi_rate.median}%` : "") : null));
      });
    }
    fill(v.body, el("div", { class: "scr-page" },
      box(boxHead(null, kind === "fomc" ? t("FOMC — probabilidades implícitas por reunião", "FOMC — implied probabilities by meeting")
                                         : t("Copom — probabilidades implícitas por reunião", "Copom — implied probabilities by meeting")),
        d.meetings.length ? el("table", { class: "scr-tbl pred-odds" }, el("thead", {}, head1), el("tbody", {}, ...rows))
          : el("div", { class: "scr-note" }, t("Nenhuma reunião aberta nas duas plataformas.", "No open meeting on either venue."))),
      Object.keys(d.errors ?? {}).length ? el("div", { class: "scr-note" }, Object.entries(d.errors).map(([k, e]) => `${k}: ${e}`).join(" · ")) : null,
      el("div", { class: "scr-note" }, t(
        "Preços de mercado = probabilidades implícitas (não previsões). 'Média' = média simples das duas plataformas, cada uma normalizada para somar 100%. Kalshi: séries KXFEDDECISION / KXFED (Fed) e KXCBDECISIONBRAZIL (Copom); Polymarket: eventos 'Fed Decision in …' / 'Bank of Brazil decision in …'.",
        "Market prices = implied probabilities (not forecasts). 'Blend' = simple mean of both venues, each normalised to 100%. Kalshi: KXFEDDECISION / KXFED (Fed) and KXCBDECISIONBRAZIL (Copom) series; Polymarket: 'Fed Decision in …' / 'Bank of Brazil decision in …' events."))));
    v.setExport(() => ({ name: `pred_${kind}`, header: ["meeting", "source", ...decs.map((x) => x[0]), "exp_bps"],
      rows: d.meetings.flatMap((m: any) => (["kalshi", "polymarket"] as const).filter((s) => m[s]).map((s) =>
        [m.meeting, s, ...decs.map(([k]) => m[s].probs[k] ?? null), m[s].exp_bps])) }));
    v.status({ source: SRC, base: `${d.meetings.length} ${t("reuniões", "meetings")}`, ...sourceBadge(SRC, d.ingested_at, 5, d.stale) });
  } catch (e) {
    showError(v, e);
  }
}

async function renderCpi(v: View) {
  loading(v, SRC);
  try {
    const d = await api("/api/pred/cpi", { signal: v.signal, timeoutMs: 60_000 });
    const kBoxes = d.kalshi.map((x: any) => box(
      boxHead(null, `${t(x.label[0], x.label[1])} · ${x.question}`, x.url ? { label: "Kalshi", run: () => window.open(x.url, "_blank", "noopener") } : undefined),
      kvStrip([[t("Mediana", "Median"), `${x.median}%`], [t("Média", "Mean"), `${num(x.mean, 2)}%`], [t("Moda", "Mode"), `${x.mode}% (${pp(x.mode_p)})`],
               [t("Divulgação", "Release"), x.release ? dateTime(x.release) : "—"]]),
      distBox(x)));
    const pBoxes = d.polymarket.map((x: any) => box(
      boxHead(null, `Polymarket · ${x.question}`, x.url ? { label: "Polymarket", run: () => window.open(x.url, "_blank", "noopener") } : undefined),
      el("table", { class: "scr-tbl pred-dist" }, el("tbody", {}, ...x.buckets.map((b: any) => el("tr", {}, el("td", {}, b.label), el("td", {}, pp(b.p))))))));
    fill(v.body, el("div", { class: "scr-page pred-cpi" }, ...kBoxes, ...pBoxes,
      Object.keys(d.errors ?? {}).length ? el("div", { class: "scr-note" }, Object.entries(d.errors).map(([k, e]) => `${k}: ${e}`).join(" · ")) : null,
      el("div", { class: "scr-note" }, t(
        "Kalshi cota 'CPI acima de X%' por strike; a distribuição sai das diferenças entre strikes vizinhos (cada faixa ≥ 0, normalizada). Probabilidades implícitas, não previsões.",
        "Kalshi quotes 'CPI above X%' per strike; the distribution comes from differences between neighbouring strikes (each band ≥ 0, normalised). Implied probabilities, not forecasts."))));
    v.status({ source: SRC, base: `${d.kalshi.length + d.polymarket.length} ${t("eventos", "events")}`, ...sourceBadge(SRC, d.ingested_at, 5, false) });
  } catch (e) {
    showError(v, e);
  }
}
