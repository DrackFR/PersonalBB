// CRED, USD and the spreads block of YIELDS (Etapa 4, part P2: rates, credit, dollar).
// CRED: US corporate OAS by rating (ICE BofA via FRED; FRED serves only the last 3 years of the ICE series) and Moody's
//   Baa/Aaa − 10y (long history) with percentile / z-score in the window, plus Brazilian debentures: ANBIMA indicative
//   spread of DI+ issues (median, quartiles, duration buckets, widest/tightest names), % do DI and IPCA+ (spread over
//   the NTN-B of ANBIMA's reference maturity, Tesouro Direto buy rate) and SND issuance by indexer per year.
// USD: Fed broad dollar index (not the ICE DXY), USD/BRL PTAX and its realised vol, BCB contracted FX flow (SGS 13961
//   total, 13967 comercial, 13970 financeiro) as weekly/monthly bars with 12-month sums, cupom cambial from B3 DDI.
// yieldSpreads(): the block YIELDS appends — US 2s10s / 3m10y (FRED), Brazil DI 5A−1A / 10A−2A (local DI1 history),
//   TIPS real yields and breakevens, with history chart, percentile and z.
import "./ratesplus.css";
import { LineSeries, type IChartApi, type ISeriesApi, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { onThemeChange } from "../design/theme";
import { makeChart } from "./charts";
import { seg, seriesVar, svgBox, themeChart, tok } from "./macrokit";

// ------------------------------------------------------------------ shared helpers
/** Series colours: the n-th categorical token (--series-1 …); seriesVar() for HTML/SVG, tok() for canvas charts. */
const PAL = (i: number) => `--series-${(i % 8) + 1}`;
const NS = "http://www.w3.org/2000/svg";
const dash = "—";
const signed = (x: number | null | undefined, d = 0, suffix = "") => (x == null ? dash : `${x > 0 ? "+" : x < 0 ? "−" : ""}${num(Math.abs(x), d)}${suffix}`);
const bpTxt = (x: number | null | undefined) => (x == null ? dash : num(x, Math.abs(x) >= 100 ? 0 : 1));
const lvl = (x: number | null | undefined, unit: string) => (x == null ? dash : unit === "%" ? `${num(x, 2)}%` : `${bpTxt(x)} bp`);
const pctl = (x: number | null | undefined) => (x == null ? dash : `p${num(x, 0)}`);
const pctlCls = (x: number | null | undefined) => (x == null ? "muted" : x >= 90 ? "rp-hi" : x <= 10 ? "rp-lo" : "");
const usdMi = (x: number | null | undefined) => (x == null ? dash : `${x < 0 ? "−" : ""}US$ ${big(Math.abs(x) * 1e6, 1)}`);
const name = (x: [string, string]) => t(x[0], x[1]);

type Stat = { id: string; name: [string, string]; unit: string; last: number | null; date: string | null; first: string | null; n: number;
  percentile: number | null; z: number | null; min: number | null; max: number | null; d1W: number | null; d1M: number | null;
  d3M: number | null; d1Y: number | null; cmd?: string | null; [k: string]: any };

function yearChips(v: View, opts: string[], current: number) {
  return [seg(opts.map((y) => ({ label: t(y.replace("Y", "A"), y), on: y === `${current}Y`, title: t(`Janela de ${y.slice(0, -1)} anos`, `${y.slice(0, -1)}-year window`),
    run: () => v.retail([...v.ctx.tails.filter((x) => !opts.includes(x)), y]) })))];
}
const yearsIn = (tails: string[], opts: string[], dflt: number) => Number((tails.find((x) => opts.includes(x)) ?? `${dflt}Y`).slice(0, -1));

const kpi = (label: string, value: string, sub?: string | Node, title?: string, cls = "") =>
  el("div", { class: `kpi sm ${cls}`, title }, el("div", { class: "kpi-l" }, label), el("div", { class: "kpi-v" }, value), sub ? el("div", { class: "kpi-f" }, sub) : null);
const card = (title: string, ...body: (Node | null | false | undefined)[]) =>
  el("section", { class: "card rp-card" }, el("div", { class: "card-h" }, title), ...body.filter(Boolean) as Node[]);
const note = (pt: string, en: string) => el("div", { class: "rp-note" }, t(pt, en));

function statCols(withUnit = true): Col<Stat>[] {
  return [
    { key: "name", label: t("Série", "Series"), fmt: (x) => name(x) },
    { key: "last", label: t("Último", "Last"), num: true, fmt: (x, r) => (withUnit ? lvl(x, r.unit) : bpTxt(x)) },
    { key: "d1W", label: "Δ 1S", num: true, heat: true, fmt: (x) => signed(x, Math.abs(x ?? 0) >= 10 ? 0 : 1), headTitle: t("bp vs. 1 semana", "bp vs 1 week") },
    { key: "d1M", label: "Δ 1M", num: true, heat: true, fmt: (x) => signed(x, Math.abs(x ?? 0) >= 10 ? 0 : 1), headTitle: t("bp vs. 1 mês", "bp vs 1 month") },
    { key: "d3M", label: "Δ 3M", num: true, heat: true, fmt: (x) => signed(x, Math.abs(x ?? 0) >= 10 ? 0 : 1), headTitle: t("bp vs. 3 meses", "bp vs 3 months") },
    { key: "d1Y", label: "Δ 1A", num: true, heat: true, fmt: (x) => signed(x, Math.abs(x ?? 0) >= 10 ? 0 : 1), headTitle: t("bp vs. 1 ano", "bp vs 1 year") },
    { key: "percentile", label: t("Pctl", "Pctl"), num: true, fmt: pctl, cls: (x) => pctlCls(x),
      headTitle: t("Parcela das observações da janela ≤ hoje", "Share of the window's observations ≤ today") },
    { key: "z", label: "z", num: true, fmt: (x) => (x == null ? dash : num(x, 2)), headTitle: t("(hoje − média) / desvio da janela", "(today − mean) / stdev of the window") },
    { key: "min", label: t("Mín", "Min"), num: true, fmt: (x, r) => (withUnit ? lvl(x, r.unit) : bpTxt(x)) },
    { key: "max", label: t("Máx", "Max"), num: true, fmt: (x, r) => (withUnit ? lvl(x, r.unit) : bpTxt(x)) },
    { key: "first", label: t("Desde", "From"), fmt: date, cls: () => "muted", headTitle: t("Início real da janela (dados disponíveis)", "Actual window start (data available)") },
    { key: "date", label: t("Data", "Date"), fmt: date },
  ];
}

/** SVG with themed paint (fill / stroke may be var(--token)). */
const svg = (w: number, h: number, cls = "rp-svg") => svgBox(w, h, { cls });

/** Lines over history with a chip per series (toggle); one chart created once, series swapped in place. */
function seriesChart(v: View, rows: Stat[], history: Record<string, [string, number][]>, on: Set<string>, opts: { fmt: (x: number) => string; height?: string } ) {
  let ready = false;
  const box = el("div", { class: "chart-box" });
  const legend = el("div", { class: "chart-legend rp-legend" });
  const chips = el("div", { class: "rp-chips" });
  const wrap = el("div", { class: "rp-chart", style: { height: opts.height ?? "300px" } }, el("div", { class: "chart-wrap" }, legend, box));
  const idx = (id: string) => Math.max(0, rows.findIndex((r) => r.id === id));
  const color = (id: string) => seriesVar(idx(id));
  let chart: IChartApi | null = null;
  const live = new Map<string, ISeriesApi<"Line">>();
  const draw = () => {
    if (!chart) {
      chart = makeChart(v, box);
      chart.applyOptions({ localization: { locale: "pt-BR", priceFormatter: opts.fmt } });
      // theme change: base colours, then every live series from its token
      themeChart(v, chart);
      v.onDispose(onThemeChange(() => { for (const [id, s] of live) s.applyOptions({ color: tok(PAL(idx(id))) }); }));
    }
    for (const [id, s] of live) if (!on.has(id)) { chart.removeSeries(s); live.delete(id); }
    for (const id of on) {
      if (live.has(id) || !history[id]?.length) continue;
      const s = chart.addSeries(LineSeries, { color: tok(PAL(idx(id))), lineWidth: 2, priceLineVisible: false, lastValueVisible: true });
      s.setData(history[id].map(([d, x]) => ({ time: d as Time, value: x })));
      live.set(id, s);
    }
    chart.timeScale().fitContent();
    legend.replaceChildren(...rows.filter((r) => on.has(r.id)).map((r) =>
      el("span", { style: { color: color(r.id), marginRight: "12px" } }, `■ ${name(r.name)} ${r.last == null ? "" : opts.fmt(r.last)}`)));
    chips.replaceChildren(...rows.map((r) => el("button", {
      class: `chip ${on.has(r.id) ? "on" : ""}`, disabled: !history[r.id]?.length,
      title: history[r.id]?.length ? r.id : t("sem dados", "no data"),
      onclick: () => { on.has(r.id) ? on.delete(r.id) : on.add(r.id); draw(); } },
      el("i", { class: "rp-sw", style: { background: color(r.id) } }), name(r.name))));
  };
  // draw after the element is in the DOM (makeChart measures the box)
  requestAnimationFrame(() => { if (!v.signal.aborted) { ready = true; draw(); } });
  /** Swap the whole data set in place (same chart instance: no new chart per group / window change). */
  const set = (r: Stat[], h: Record<string, [string, number][]>, o: Set<string>, fmt: (x: number) => string) => {
    if (chart) { for (const x of live.values()) chart.removeSeries(x); }
    live.clear();
    rows = r; history = h; on = o; opts = { ...opts, fmt };
    chart?.applyOptions({ localization: { locale: "pt-BR", priceFormatter: fmt } });
    if (ready) draw();
  };
  return { el: el("div", {}, chips, wrap), toggle: (id: string) => { on.has(id) ? on.delete(id) : on.add(id); draw(); }, set };
}

// ------------------------------------------------------------------ CRED
const CRED_YEARS = ["3Y", "5Y", "10Y", "20Y"];

register({
  name: "CRED",
  title: ["Spreads de crédito", "Credit spreads"],
  tails: CRED_YEARS,
  usage: "CRED [3Y|5Y|10Y|20Y]",
  help: [
    "Spreads de crédito. EUA: OAS da ICE BofA via FRED (High Yield, grau de investimento e faixas AAA…CCC, emergentes corporativos) em pontos-base, com variações, percentil e z-score na janela — o FRED só publica os últimos 3 anos das séries ICE, então o percentil delas cobre no máximo ~3 anos (a coluna Desde mostra o início real); Moody's Baa/Aaa − Treasury 10 anos dá a história longa. HY − IG e CCC − BB medem a descompressão de qualidade. Brasil: taxa indicativa ANBIMA das debêntures DI+ (o spread sobre o DI), mediana e quartis, por faixa de duration, maiores e menores spreads (clique abre DEB); % do DI; IPCA+ com spread sobre a NTN-B de referência (taxa de compra do Tesouro Direto, aproximação); emissões por indexador por ano (SND). A ANBIMA só mantém 5 dias úteis online: o histórico cresce localmente.",
    "Credit spreads. US: ICE BofA OAS via FRED (High Yield, investment grade and AAA…CCC buckets, EM corporates) in basis points, with changes, percentile and z-score over the window — FRED only serves the last 3 years of the ICE series, so their percentile covers at most ~3 years (the From column shows the actual start); Moody's Baa/Aaa − 10-year Treasury gives the long history. HY − IG and CCC − BB measure quality decompression. Brazil: ANBIMA indicative rate of DI+ debentures (the spread over DI), median and quartiles, by duration bucket, widest and tightest names (click opens DEB); % of DI; IPCA+ with the spread over the reference NTN-B (Tesouro Direto buy rate, approximate); issuance by indexer per year (SND). ANBIMA keeps only 5 business days online: the history grows locally.",
  ],
  async render(v) {
    const years = yearsIn(v.ctx.tails, CRED_YEARS, 10);
    v.tool.replaceChildren(...yearChips(v, CRED_YEARS, years),
      el("button", { class: "btn", onclick: () => v.run("SERIES IPEA:JPM366_EMBI366 MAX") }, "EMBI+ BR"));
    loading(v, "FRED / ANBIMA / SND");
    try {
      const d = await api(`/api/credit?${qs({ years })}`, { signal: v.signal });
      renderCred(v, d);
    } catch (e) {
      showError(v, e);
    }
  },
});

function renderCred(v: View, d: any) {
  const us = d.us, br = d.br;
  const rows: Stat[] = us?.rows ?? [];
  const by = (id: string) => rows.find((r) => r.id === id);
  const k = (id: string, label: string) => {
    const r = by(id);
    return kpi(label, r?.last == null ? dash : `${bpTxt(r.last)}`, r ? el("span", { class: pctlCls(r.percentile) }, `${pctl(r.percentile)} · Δ1M ${signed(r.d1M)}`) : undefined,
      r ? `${name(r.name)} · ${r.id}` : undefined);
  };
  const deb = br?.latest?.di_plus;
  const head = el("div", { class: "rp-kpis" },
    k("BAMLH0A0HYM2", "HY OAS"), k("BAMLC0A0CM", "IG OAS"), k("BAMLC0A4CBBB", "BBB"), k("BAMLH0A3HYC", "CCC"),
    k("HY-IG", "HY − IG"), k("BAA10Y", "Baa − 10A"),
    kpi(t("Debêntures DI+", "Debentures DI+"), deb?.median == null ? dash : `DI + ${num(deb.median, 2)}%`,
        deb?.median == null ? undefined : `p25 ${num(deb.p25, 2)} · p75 ${num(deb.p75, 2)} · n ${deb.n}`, t("Mediana da taxa indicativa ANBIMA das DI+", "Median ANBIMA indicative rate of DI+ issues")));

  const parts: Node[] = [head];
  if (us) {
    const sc = seriesChart(v, rows, us.history, new Set(["BAMLH0A0HYM2", "BAMLC0A0CM", "BAMLC0A4CBBB"].filter((id) => us.history[id]?.length)),
      { fmt: (x) => `${num(x, 0)}` });
    const tbl = table(rows, statCols(false), { numbered: true, onRow: (r) => sc.toggle(r.id) });
    parts.push(card(t("EUA — spreads ajustados por opção (OAS) e Moody's, bp", "US — option-adjusted spreads (OAS) and Moody's, bp"),
      sc.el, el("div", { class: "rp-scroll" }, tbl),
      note(`Fonte FRED (ICE Data Indices; Moody's). O FRED só publica os últimos 3 anos das séries ICE BofA (desde ${date(us.ice_first)}): percentil e z delas cobrem só esse período; Baa/Aaa − 10A cobrem a janela de ${us.years} anos. Clique numa linha para pôr/tirar do gráfico.`,
           `Source FRED (ICE Data Indices; Moody's). FRED only serves the last 3 years of the ICE BofA series (from ${date(us.ice_first)}): their percentile and z cover that period only; Baa/Aaa − 10Y cover the ${us.years}-year window. Click a row to add/remove it from the chart.`),
      Object.keys(us.errors ?? {}).length ? el("div", { class: "rp-note rp-err" }, Object.entries(us.errors).map(([a, b]) => `${a}: ${b}`).join(" · ")) : null));
  }
  parts.push(brCredit(v, br));
  fill(v.body, el("div", { class: "rp-root" }, ...parts,
    Object.keys(d.errors ?? {}).length ? el("div", { class: "rp-note rp-err" }, Object.entries(d.errors).map(([a, b]) => `${a}: ${b}`).join(" · ")) : null));
  v.setExport(() => tableExport("spreads_credito", rows, statCols(false)));
  v.status({ source: "FRED · ANBIMA · SND", event: by("BAMLH0A0HYM2")?.date ?? undefined, ingested: us?.ingested_at,
             base: t(`bp · janela ${d.years} anos`, `bp · ${d.years}-year window`), ...sourceBadge("FRED", us?.ingested_at, 60 * 12, us?.stale) });
}

function brCredit(v: View, br: any): HTMLElement {
  if (!br || !br.available) {
    return card(t("Brasil — debêntures", "Brazil — debentures"),
      note(br?.note?.pt ?? "Sem arquivo ANBIMA guardado nem disponível agora.", br?.note?.en ?? "No ANBIMA file stored or available now."));
  }
  const L = br.latest;
  const nb = br.ntnb_spread;
  const kp = el("div", { class: "rp-kpis" },
    kpi("DI+ " + t("mediana", "median"), L?.di_plus?.median == null ? dash : `${num(L.di_plus.median, 2)}%`, `n ${L?.di_plus?.n ?? 0}`, t("Taxa indicativa = spread sobre o DI (% a.a.)", "Indicative rate = spread over DI (% p.a.)")),
    kpi("% do DI " + t("mediana", "median"), L?.pct_di?.median == null ? dash : `${num(L.pct_di.median, 2)}%`, `n ${L?.pct_di?.n ?? 0}`),
    kpi("IPCA+ " + t("mediana", "median"), L?.ipca?.median == null ? dash : `${num(L.ipca.median, 2)}%`, `n ${L?.ipca?.n ?? 0}`, t("Taxa real indicativa", "Indicative real yield")),
    kpi(t("IPCA+ sobre NTN-B", "IPCA+ over NTN-B"), nb?.median == null ? dash : `${num(nb.median, 0)} bp`, nb?.n ? `n ${nb.n} · TD ${date(nb.td_date)}` : t("sem NTN-B de mesmo vencimento", "no NTN-B of the same maturity"),
        t("Taxa indicativa − taxa de compra do Tesouro Direto da NTN-B de referência da ANBIMA (aproximação)", "Indicative rate − Tesouro Direto buy rate of ANBIMA's reference NTN-B (approximation)")),
    kpi(t("Dias guardados", "Days stored"), `${br.days_stored}`, date(br.date)));

  const bCols: Col<any>[] = [
    { key: "bucket", label: "Duration", fmt: (x) => name(x) },
    { key: "median", label: t("Mediana", "Median"), num: true, fmt: (x) => (x == null ? dash : `${num(x, 2)}%`) },
    { key: "p25", label: "p25", num: true, fmt: (x) => (x == null ? dash : num(x, 2)) },
    { key: "p75", label: "p75", num: true, fmt: (x) => (x == null ? dash : num(x, 2)) },
    { key: "n", label: "n", num: true },
  ];
  const nCols: Col<any>[] = [
    { key: "code", label: t("Código", "Code") },
    { key: "name", label: t("Emissor", "Issuer") },
    { key: "label", label: t("Remuneração", "Coupon"), cls: () => "muted" },
    { key: "rate", label: t("Taxa ind.", "Ind. rate"), num: true, fmt: (x) => `${num(x, 2)}%` },
    { key: "duration", label: t("Dur. (DU)", "Dur. (bd)"), num: true, fmt: (x) => (x == null ? dash : num(x, 0)) },
  ];
  const parts: (Node | null)[] = [kp];
  if (br.history?.length > 1) parts.push(debHistory(br.history));
  parts.push(el("div", { class: "rp-grid" },
    el("div", {}, el("div", { class: "rp-sub" }, t("DI+ por duration (último dia)", "DI+ by duration (latest day)")), table(br.buckets, bCols)),
    el("div", {}, el("div", { class: "rp-sub" }, t("Maiores spreads DI+", "Widest DI+")), el("div", { class: "rp-scroll rp-short" }, table(br.widest, nCols, { onRow: (r) => v.run(r.cmd) }))),
    el("div", {}, el("div", { class: "rp-sub" }, t("Menores spreads DI+", "Tightest DI+")), el("div", { class: "rp-scroll rp-short" }, table(br.tightest, nCols, { onRow: (r) => v.run(r.cmd) })))));
  if (br.issuance) {
    const source = br.fields_from?.issuance ?? "SND";
    parts.push(el("span", { class: "covchip", title: br.issuance.brapi_error }, source), issuanceBlock(br.issuance));
  }
  parts.push(note(
    `ANBIMA (mercado secundário, taxa indicativa de ${date(br.date)}): nas DI+ a taxa já é o spread sobre o DI. Só os últimos 5 dias úteis ficam online; cada arquivo lido é guardado, então o histórico (${br.days_stored} dias) cresce enquanto o app é usado. Sem rating (fonte paga). Emissões: cadastro do SND — a taxa de juros é o critério vigente (após repactuação, o novo spread).`,
    `ANBIMA (secondary market, indicative rate of ${date(br.date)}): for DI+ issues the rate is the spread over DI. Only the last 5 business days are online; every file read is stored, so the history (${br.days_stored} days) grows while the app is used. No ratings (paid source). Issuance: SND register — the coupon is the current criterion (after a repricing, the new spread).`));
  if (br.errors?.length) parts.push(el("div", { class: "rp-note rp-err" }, br.errors.join(" · ")));
  return card(t("Brasil — debêntures sobre o DI (ANBIMA / SND)", "Brazil — debentures over DI (ANBIMA / SND)"), ...parts);
}

function debHistory(hist: any[]): Node {
  const W = 640, H = 120, L = 36, R = 8, T = 8, B = 18;
  const pts = hist.filter((h) => h.di_plus?.median != null);
  const vals = pts.flatMap((h) => [h.di_plus.p25, h.di_plus.p75, h.di_plus.median]).filter((x) => x != null);
  let lo = Math.min(...vals), hi = Math.max(...vals);
  if (hi - lo < 0.2) { lo -= 0.1; hi += 0.1; }
  const X = (i: number) => L + (pts.length < 2 ? 0 : (i / (pts.length - 1)) * (W - L - R));
  const Y = (x: number) => T + (1 - (x - lo) / (hi - lo)) * (H - T - B);
  const { s, add } = svg(W, H);
  for (const x of [lo, (lo + hi) / 2, hi]) {
    add("line", { x1: L, x2: W - R, y1: Y(x), y2: Y(x), class: "rp-gl" });
    add("text", { x: L - 4, y: Y(x) + 3, "text-anchor": "end", class: "rp-ax" }, num(x, 2));
  }
  const band = pts.map((h, i) => `${X(i)},${Y(h.di_plus.p75)}`).concat(pts.slice().reverse().map((h, j) => `${X(pts.length - 1 - j)},${Y(h.di_plus.p25)}`));
  add("polygon", { points: band.join(" "), fill: "color-mix(in srgb, var(--series-1) 15%, transparent)", stroke: "none" });
  add("polyline", { points: pts.map((h, i) => `${X(i)},${Y(h.di_plus.median)}`).join(" "), fill: "none", stroke: "var(--series-1)", "stroke-width": 2 });
  pts.forEach((h, i) => add("circle", { cx: X(i), cy: Y(h.di_plus.median), r: 2.5, fill: "var(--series-1)" }));
  const step = Math.max(1, Math.ceil(pts.length / 6));
  pts.forEach((h, i) => { if (i % step === 0 || i === pts.length - 1) add("text", { x: X(i), y: H - 4, "text-anchor": "middle", class: "rp-ax" }, date(h.date)); });
  return el("div", {}, el("div", { class: "rp-sub" }, t("Mediana DI+ por dia guardado (faixa p25–p75), % a.a.", "DI+ median per stored day (p25–p75 band), % p.a.")), s);
}

const KIND_NAMES: Record<string, [string, string, string]> = {
  di_plus: ["DI+", "DI+", "var(--series-1)"], pct_di: ["% do DI", "% of DI", "var(--series-2)"], ipca: ["IPCA+", "IPCA+", "var(--series-4)"],
  pre: ["Pré", "Fixed", "var(--series-6)"], other: ["Outros", "Other", "var(--text-faint)"],
};

function issuanceBlock(iss: any): Node {
  const rows = iss.rows as any[];
  const W = 640, H = 150, L = 30, R = 8, T = 8, B = 30;
  const { s, add } = svg(W, H);
  const bw = (W - L - R) / rows.length;
  for (const p of [0, 50, 100]) {
    const y = T + (1 - p / 100) * (H - T - B);
    add("line", { x1: L, x2: W - R, y1: y, y2: y, class: "rp-gl" });
    add("text", { x: L - 4, y: y + 3, "text-anchor": "end", class: "rp-ax" }, `${p}%`);
  }
  rows.forEach((r, i) => {
    let acc = 0;
    for (const k of iss.kinds as string[]) {
      const share = r.n ? r.count[k] / r.n : 0;
      const y0 = T + (1 - acc) * (H - T - B), y1 = T + (1 - acc - share) * (H - T - B);
      if (share > 0) add("rect", { x: L + i * bw + 3, y: y1, width: bw - 6, height: y0 - y1, fill: KIND_NAMES[k][2] });
      acc += share;
    }
    add("text", { x: L + i * bw + bw / 2, y: H - 16, "text-anchor": "middle", class: "rp-ax" }, r.period === "12M" ? t("12m", "12m") : r.ytd ? `${r.period}*` : r.period);
    add("text", { x: L + i * bw + bw / 2, y: H - 5, "text-anchor": "middle", class: "rp-ax" }, `n ${r.n}`);
  });
  const legend = el("div", { class: "rp-legend2" }, ...(iss.kinds as string[]).map((k) =>
    el("span", {}, el("i", { class: "rp-sw", style: { background: KIND_NAMES[k][2] } }), t(KIND_NAMES[k][0], KIND_NAMES[k][1]))));
  const cols: Col<any>[] = [
    { key: "period", label: t("Período", "Period"), fmt: (x, r) => (x === "12M" ? t("Últimos 12 meses", "Last 12 months") : r.ytd ? `${x} (${t("até hoje", "YTD")})` : x) },
    { key: "n", label: t("Emissões", "Issues"), num: true },
    { key: "volume", label: t("Volume (R$)", "Volume (R$)"), num: true, fmt: (x) => big(x, 1) },
    { key: "share_di", label: t("% DI (nº)", "% DI (count)"), num: true, fmt: (x) => (x == null ? dash : `${num(x, 0)}%`), headTitle: t("DI+ e % do DI sobre o total de emissões", "DI+ and % of DI over all issues") },
    { key: "share_di_vol", label: t("% DI (vol.)", "% DI (vol.)"), num: true, fmt: (x) => (x == null ? dash : `${num(x, 0)}%`) },
    { key: "di_spread_median", label: t("Spread DI+ mediano", "Median DI+ spread"), num: true, fmt: (x) => (x == null ? dash : `${num(x, 2)}%`),
      headTitle: t("Critério de juros vigente no SND das emissões DI+ do período", "Current SND coupon criterion of the period's DI+ issues") },
    { key: "di_spread_n", label: "n DI+", num: true },
  ];
  return el("div", {}, el("div", { class: "rp-sub" }, t("Emissões por indexador (participação no nº de emissões; * ano corrente)", "Issuance by indexer (share of the number of issues; * current year)")),
    s, legend, el("div", { class: "rp-scroll" }, table(rows, cols)));
}

// ------------------------------------------------------------------ USD
const USD_YEARS = ["1Y", "3Y", "5Y", "10Y"];

register({
  name: "USD",
  title: ["Monitor do dólar", "Dollar monitor"],
  tails: USD_YEARS,
  usage: "USD [1Y|3Y|5Y|10Y]",
  help: [
    "Dólar: índice amplo do dólar do Fed (FRED DTWEXBGS, pesos de comércio; NÃO é o DXY da ICE — não há fonte gratuita dele aqui) e os subíndices contra economias avançadas e emergentes; USD/BRL PTAX (BCB SGS 1) com variações e volatilidade realizada de 21 e 63 dias (anualizada, percentil na janela); fluxo cambial contratado do BCB (SGS 13961 total, 13967 comercial, 13970 financeiro; US$ milhões, divulgação semanal com defasagem) em barras semanais ou mensais, com soma de 12 meses e no ano; cupom cambial dos futuros DDI da B3 (taxa linear 360, cupom sujo e uma aproximação do limpo pela PTAX do dia), com vértices de 30 a 1080 dias corridos.",
    "Dollar: the Fed's broad dollar index (FRED DTWEXBGS, trade weights; NOT the ICE DXY — no free source of it here) and its advanced- and emerging-economy sub-indices; USD/BRL PTAX (BCB SGS 1) with changes and 21- and 63-day realised volatility (annualised, percentile in the window); BCB contracted FX flow (SGS 13961 total, 13967 commercial, 13970 financial; US$ million, published weekly with a lag) as weekly or monthly bars, with 12-month and year-to-date sums; cupom cambial from B3 DDI futures (linear 360 rate, dirty coupon and an approximate clean one using the day's PTAX), with 30 to 1,080 calendar-day tenors.",
  ],
  async render(v) {
    const years = yearsIn(v.ctx.tails, USD_YEARS, 5);
    v.tool.replaceChildren(...yearChips(v, USD_YEARS, years));
    loading(v, "FRED / BCB SGS / B3");
    try {
      const d = await api(`/api/usdmon?${qs({ years })}`, { signal: v.signal });
      renderUsd(v, d);
    } catch (e) {
      showError(v, e);
    }
  },
});

function renderUsd(v: View, d: any) {
  const broad = d.broad.rows as any[];
  const b0 = broad[0];
  const p = d.ptax;
  const f = d.flow;
  const c = d.cupom;
  const t360 = c?.tenors?.find((x: any) => x.dc === 360);
  const head = el("div", { class: "rp-kpis" },
    kpi(t("Dólar amplo (Fed)", "Broad dollar (Fed)"), b0?.last == null ? dash : num(b0.last, 2), b0 ? `${t("ano", "YTD")} ${signed(b0.pYTD, 1, "%")} · ${pctl(b0.percentile)} · ${date(b0.date)}` : undefined,
        t("Índice nominal amplo do Fed (jan/2006 = 100). Não é o DXY.", "Fed nominal broad index (Jan 2006 = 100). Not the DXY.")),
    kpi("USD/BRL PTAX", p?.last == null ? dash : num(p.last, 4), p ? el("span", {}, `1D ${signed(p.p1D, 2, "%")} · ${t("ano", "YTD")} ${signed(p.pYTD, 1, "%")}`) : undefined),
    kpi(t("Vol 21d USD/BRL", "USD/BRL 21d vol"), p?.vol_now?.["21"]?.now == null ? dash : `${num(p.vol_now["21"].now, 1)}%`,
        p ? el("span", { class: pctlCls(p.vol_now["21"].percentile) }, `${pctl(p.vol_now["21"].percentile)} · ${t("média", "mean")} ${num(p.vol_now["21"].mean, 1)}%`) : undefined),
    kpi(t("Fluxo cambial 12m", "FX flow 12m"), usdMi(f?.sum12m?.total?.value), f?.sum12m?.total?.to ? `${t("365 dias até", "365 days to")} ${date(f.sum12m.total.to)}` : undefined),
    kpi(t("Cupom cambial 360d", "FX coupon 360d"), t360?.rate == null ? dash : `${num(t360.rate, 2)}%`,
        t360?.clean == null ? t("sujo", "dirty") : `${t("limpo≈", "clean≈")} ${num(t360.clean, 2)}%`, t("DDI, linear 360; sujo = contra PTAX de D−1", "DDI, linear 360; dirty = vs PTAX of D−1")));

  // Broad dollar (left scale) × PTAX (right scale)
  const box = el("div", { class: "chart-box" });
  const legend = el("div", { class: "chart-legend rp-legend" },
    el("span", { style: { color: seriesVar(0), marginRight: "12px" } }, `■ ${t("Dólar amplo (Fed, esq.)", "Broad dollar (Fed, left)")}`),
    el("span", { style: { color: seriesVar(1), marginRight: "12px" } }, `■ USD/BRL PTAX (${t("dir.", "right")})`));
  const fx = card(t("Dólar amplo (Fed) × USD/BRL PTAX", "Broad dollar (Fed) × USD/BRL PTAX"),
    el("div", { class: "rp-chart", style: { height: "280px" } }, el("div", { class: "chart-wrap" }, legend, box)),
    el("div", { class: "rp-scroll" }, table([...broad, ...(p ? [{ ...p, id: "SGS:1", name: ["USD/BRL PTAX venda (BCB)", "USD/BRL PTAX ask (BCB)"], cmd: "SERIES SGS:1" }] : [])], fxCols(), { onRow: (r) => r.cmd && v.run(r.cmd) })),
    note("Índice amplo nominal do Fed (H.10), publicado semanalmente com ~1 semana de defasagem; pesos de comércio de bens e serviços. Não é o DXY (ICE, 6 moedas).",
         "Fed nominal broad index (H.10), published weekly with ~1 week lag; goods & services trade weights. Not the DXY (ICE, 6 currencies)."));

  const vbox = el("div", { class: "chart-box" });
  const vol = card(t("Volatilidade realizada USD/BRL (anualizada)", "USD/BRL realised volatility (annualised)"),
    el("div", { class: "rp-chart", style: { height: "200px" } }, el("div", { class: "chart-wrap" },
      el("div", { class: "chart-legend rp-legend" },
        el("span", { style: { color: seriesVar(1), marginRight: "12px" } }, `■ 21d ${p?.vol_now?.["21"]?.now == null ? "" : num(p.vol_now["21"].now, 1) + "%"}`),
        el("span", { style: { color: seriesVar(5) } }, `■ 63d ${p?.vol_now?.["63"]?.now == null ? "" : num(p.vol_now["63"].now, 1) + "%"} (${pctl(p?.vol_now?.["63"]?.percentile)})`)), vbox)),
    note("Desvio-padrão amostral dos retornos log diários da PTAX × √252.", "Sample stdev of daily PTAX log returns × √252."));

  const flowCard = flowBlock(f);
  const cupom = cupomBlock(c);
  fill(v.body, el("div", { class: "rp-root" }, head, fx, vol, flowCard, cupom,
    Object.keys(d.errors ?? {}).length ? el("div", { class: "rp-note rp-err" }, Object.entries(d.errors).map(([a, b]) => `${a}: ${b}`).join(" · ")) : null));

  requestAnimationFrame(() => {
    if (v.signal.aborted) return;
    const ch = makeChart(v, box);
    ch.applyOptions({ leftPriceScale: { visible: true, borderColor: tok("--border") } });
    const sb = ch.addSeries(LineSeries, { color: tok(PAL(0)), lineWidth: 2, priceScaleId: "left", priceLineVisible: false });
    const parts: [any, string][] = themeChart(v, ch, [[sb, PAL(0)]]);
    sb.setData((d.broad.history.DTWEXBGS ?? []).map(([x, y]: [string, number]) => ({ time: x as Time, value: y })));
    if (p) {
      const sp = ch.addSeries(LineSeries, { color: tok(PAL(1)), lineWidth: 2, priceScaleId: "right", priceLineVisible: false,
        priceFormat: { type: "price", precision: 4, minMove: 0.0001 } });
      parts.push([sp, PAL(1)]);
      sp.setData(p.history.map(([x, y]: [string, number]) => ({ time: x as Time, value: y })));
    }
    ch.timeScale().fitContent();
    if (p) {
      const vc = makeChart(v, vbox);
      vc.applyOptions({ localization: { locale: "pt-BR", priceFormatter: (x: number) => `${num(x, 1)}%` } });
      const vparts: [any, string][] = themeChart(v, vc);
      [["21", PAL(1)], ["63", PAL(5)]].forEach(([w, col]) => {
        const s = vc.addSeries(LineSeries, { color: tok(col), lineWidth: w === "21" ? 2 : 1, priceLineVisible: false });
        s.setData((p.vol[w] ?? []).map(([x, y]: [string, number]) => ({ time: x as Time, value: y })));
        vparts.push([s, col]);
      });
      vc.timeScale().fitContent();
    }
  });
  v.setExport(() => ({ name: "fluxo_cambial_semanal", header: ["week_ending", "total_usd_mi", "comercial_usd_mi", "financeiro_usd_mi"],
    rows: (f?.weekly?.total ?? []).map((w: any, i: number) => [w[0], w[1], f.weekly.comercial[i]?.[1] ?? null, f.weekly.financeiro[i]?.[1] ?? null]) }));
  v.status({ source: "FRED · BCB SGS · B3 (brapi Pro)", event: p?.date ?? undefined, ingested: p?.ingested_at,
             base: t(`janela ${d.years} anos`, `${d.years}-year window`), ...sourceBadge("BCB", p?.ingested_at, 60 * 12, p?.stale) });
}

function fxCols(): Col<any>[] {
  const pc = (x: number | null | undefined) => signed(x, 2, "%");
  return [
    { key: "name", label: t("Série", "Series"), fmt: (x) => name(x) },
    { key: "last", label: t("Último", "Last"), num: true, fmt: (x, r) => (x == null ? dash : num(x, r.id === "SGS:1" ? 4 : 2)) },
    { key: "p1W", label: "1S", num: true, heat: true, fmt: pc },
    { key: "p1M", label: "1M", num: true, heat: true, fmt: pc },
    { key: "pYTD", label: t("Ano", "YTD"), num: true, heat: true, fmt: pc },
    { key: "p1Y", label: "1A", num: true, heat: true, fmt: pc },
    { key: "percentile", label: "Pctl", num: true, fmt: pctl, cls: (x) => pctlCls(x) },
    { key: "first", label: t("Desde", "From"), fmt: date, cls: () => "muted" },
    { key: "date", label: t("Data", "Date"), fmt: date },
  ];
}

const FLOW_INK = { com: "var(--series-6)", fin: "var(--series-4)" };

function flowBlock(f: any): Node {
  if (!f?.weekly?.total?.length) return card(t("Fluxo cambial (BCB)", "FX flow (BCB)"), note("Sem dados do SGS.", "No SGS data."));
  let freq: "W" | "M" = "W";
  const holder = el("div", {});
  const draw = () => {
    const src = freq === "W" ? f.weekly : f.monthly;
    const n = freq === "W" ? 52 : 36;
    const tot = (src.total as any[]).slice(-n);
    const keys = tot.map((x) => x[0]);
    const pick = (k: string) => { const m = new Map((src[k] as any[]).map((x) => [x[0], x[1]])); return keys.map((x) => (m.get(x) as number | undefined) ?? 0); };
    const com = pick("comercial"), fin = pick("financeiro"), all = tot.map((x) => x[1] as number);
    const W = 720, H = 190, L = 50, R = 8, T = 10, B = 20;
    const vals = [...com, ...fin, ...all, 0];
    const lo = Math.min(...vals), hi = Math.max(...vals);
    const Y = (x: number) => T + (1 - (x - lo) / (hi - lo || 1)) * (H - T - B);
    const bw = (W - L - R) / keys.length;
    const { s, add } = svg(W, H);
    for (const x of [lo, 0, hi]) {
      add("line", { x1: L, x2: W - R, y1: Y(x), y2: Y(x), class: x === 0 ? "rp-zero" : "rp-gl" });
      add("text", { x: L - 4, y: Y(x) + 3, "text-anchor": "end", class: "rp-ax" }, big(x * 1e6, 0));
    }
    keys.forEach((k, i) => {
      const x0 = L + i * bw;
      const bar = (val: number, off: number, col: string) => add("rect", { x: x0 + off, y: Math.min(Y(val), Y(0)), width: Math.max(1, bw / 2 - 1), height: Math.max(0.5, Math.abs(Y(val) - Y(0))), fill: col },
        undefined).append(Object.assign(document.createElementNS(NS, "title"), { textContent: `${k}: ${usdMi(val)}` }));
      bar(com[i], 0.5, FLOW_INK.com);
      bar(fin[i], bw / 2, FLOW_INK.fin);
      const dot = add("circle", { cx: x0 + bw / 2, cy: Y(all[i]), r: Math.min(3, bw / 3), fill: all[i] >= 0 ? "var(--up)" : "var(--down)" });
      dot.append(Object.assign(document.createElementNS(NS, "title"), { textContent: `${k} ${t("total", "total")}: ${usdMi(all[i])}` }));
    });
    const step = Math.max(1, Math.ceil(keys.length / 8));
    keys.forEach((k, i) => { if (i % step === 0) add("text", { x: L + i * bw + bw / 2, y: H - 5, "text-anchor": "middle", class: "rp-ax" }, freq === "W" ? date(k) : k); });
    holder.replaceChildren(s);
    chips.replaceChildren(seg([{ label: t("Semanal", "Weekly"), on: freq === "W", run: () => { freq = "W"; draw(); } },
      { label: t("Mensal", "Monthly"), on: freq === "M", run: () => { freq = "M"; draw(); } }]));
  };
  const chips = el("div", { class: "rp-chips" });
  draw();
  const segs: [string, string, string][] = [["total", "Total", "Total"], ["comercial", "Comercial", "Commercial"], ["financeiro", "Financeiro", "Financial"]];
  const summary = el("table", { class: "grid rp-tbl" },
    el("thead", {}, el("tr", {}, el("th", {}, ""), el("th", {}, `${t("Semana até", "Week to")} ${date(f.last_week_end)}`), el("th", {}, `${t("Mês", "Month")} ${f.last_month_key}`),
      el("th", {}, t("No ano", "YTD")), el("th", {}, t("12 meses", "12 months")))),
    el("tbody", {}, ...segs.map(([k, pt, en]) => el("tr", {}, el("td", {}, t(pt, en)),
      ...[f.last_week[k], f.last_month[k], f.ytd[k], f.sum12m[k]?.value].map((x) => el("td", { class: `n ${x == null ? "" : x >= 0 ? "up" : "down"}` }, usdMi(x)))))));
  return card(t("Fluxo cambial contratado (BCB)", "Contracted FX flow (BCB)"), chips, holder,
    el("div", { class: "rp-legend2" }, el("span", {}, el("i", { class: "rp-sw", style: { background: FLOW_INK.com } }), t("Comercial", "Commercial")),
      el("span", {}, el("i", { class: "rp-sw", style: { background: FLOW_INK.fin } }), t("Financeiro", "Financial")),
      el("span", {}, el("i", { class: "rp-sw rp-dot", style: { background: "var(--up)" } }), t("Total (saldo)", "Total (net)"))),
    summary,
    note(`BCB SGS 13961 (saldo total), 13967 (comercial), 13970 (financeiro), US$ milhões, dados diários até ${date(f.last_date)} (divulgação semanal, com defasagem). Semana = segunda a sexta, rotulada pela sexta; o mês corrente é parcial. 12 meses = soma dos 365 dias até o último dado. Positivo = entrada líquida.`,
         `BCB SGS 13961 (total net), 13967 (commercial), 13970 (financial), US$ million, daily data to ${date(f.last_date)} (published weekly, with a lag). Week = Monday to Friday, labelled by the Friday; the current month is partial. 12 months = sum of the 365 days to the last print. Positive = net inflow.`));
}

function cupomBlock(c: any): Node {
  if (!c?.available) return card(t("Cupom cambial (DDI)", "FX coupon (DDI)"), note(c?.note?.pt ?? "Indisponível.", c?.note?.en ?? "Unavailable."));
  const rows = (c.rows as any[]).filter((r) => r.date === c.session);
  const W = 640, H = 170, L = 36, R = 8, T = 8, B = 20;
  const live = rows.filter((r) => !r.short);
  const vals = live.flatMap((r) => [r.rate, r.clean]).filter((x) => x != null) as number[];
  let lo = Math.min(...vals, 0), hi = Math.max(...vals, 1);
  const maxDc = Math.max(...live.map((r) => r.dc), 360);
  const X = (dc: number) => L + (dc / maxDc) * (W - L - R);
  const Y = (x: number) => T + (1 - (x - lo) / (hi - lo || 1)) * (H - T - B);
  const { s, add } = svg(W, H);
  for (const x of [lo, (lo + hi) / 2, hi]) {
    add("line", { x1: L, x2: W - R, y1: Y(x), y2: Y(x), class: "rp-gl" });
    add("text", { x: L - 4, y: Y(x) + 3, "text-anchor": "end", class: "rp-ax" }, num(x, 1));
  }
  if (lo < 0 && hi > 0) add("line", { x1: L, x2: W - R, y1: Y(0), y2: Y(0), class: "rp-zero" });
  for (const dc of [360, 720, 1080, 1800, 2520, 3600].filter((x) => x <= maxDc)) add("text", { x: X(dc), y: H - 5, "text-anchor": "middle", class: "rp-ax" }, `${Math.round(dc / 360)}A`);
  add("polyline", { points: live.map((r) => `${X(r.dc)},${Y(r.rate)}`).join(" "), fill: "none", stroke: "var(--text-muted)", "stroke-width": 1.5, "stroke-dasharray": "4 2" });
  const cl = live.filter((r) => r.clean != null);
  if (cl.length) add("polyline", { points: cl.map((r) => `${X(r.dc)},${Y(r.clean)}`).join(" "), fill: "none", stroke: "var(--series-1)", "stroke-width": 2 });
  live.forEach((r) => add("circle", { cx: X(r.dc), cy: Y(r.rate), r: 2, fill: "var(--text-muted)" })
    .append(Object.assign(document.createElementNS(NS, "title"), { textContent: `${r.symbol} · ${r.dc} DC · ${num(r.rate, 3)}%${r.clean == null ? "" : ` · ${t("limpo≈", "clean≈")} ${num(r.clean, 3)}%`}` })));
  const tCols: Col<any>[] = [
    { key: "dc", label: t("Prazo (DC)", "Tenor (cd)"), num: true },
    { key: "rate", label: t("Sujo", "Dirty"), num: true, fmt: (x) => (x == null ? dash : `${num(x, 2)}%`) },
    { key: "clean", label: t("Limpo (aprox.)", "Clean (approx.)"), num: true, fmt: (x) => (x == null ? dash : `${num(x, 2)}%`) },
  ];
  const cCols: Col<any>[] = [
    { key: "symbol", label: t("Contrato", "Contract") },
    { key: "expiry", label: t("Vencimento", "Expiry"), fmt: date },
    { key: "dc", label: "DC", num: true },
    { key: "rate", label: t("Sujo", "Dirty"), num: true, fmt: (x) => `${num(x, 3)}%` },
    { key: "clean", label: t("Limpo≈", "Clean≈"), num: true, fmt: (x) => (x == null ? dash : `${num(x, 3)}%`) },
    { key: "chg_bp", label: "Δ bp", num: true, heat: true, fmt: (x) => signed(x, 1) },
    { key: "pu", label: "PU", num: true, fmt: (x) => (x == null ? dash : num(x, 2)) },
    { key: "short", label: "", fmt: (x) => (x ? t("curto: ruído da PTAX", "short: PTAX noise") : ""), cls: () => "muted" },
  ];
  return card(t(`Cupom cambial — futuros DDI (B3), ${date(c.session)}`, `FX coupon — DDI futures (B3), ${date(c.session)}`),
    el("div", { class: "rp-legend2" }, el("span", {}, el("i", { class: "rp-sw", style: { background: "var(--text-muted)" } }), t("Sujo (ajuste B3)", "Dirty (B3 settlement)")),
      el("span", {}, el("i", { class: "rp-sw", style: { background: "var(--series-1)" } }), t("Limpo (aprox.)", "Clean (approx.)"))),
    s,
    el("div", { class: "rp-grid" }, el("div", {}, el("div", { class: "rp-sub" }, t("Vértices (interpolação linear em DC)", "Tenors (linear in calendar days)")), table(c.tenors, tCols)),
      el("div", {}, el("div", { class: "rp-sub" }, t("Contratos", "Contracts")), el("div", { class: "rp-scroll rp-short" }, table(rows, cCols, { numbered: true })))),
    note(`Taxa linear 360: PU = 100 000 / (1 + i·DC/360). O DDI é o cupom "sujo" (contra a PTAX do dia útil anterior); o limpo é aproximado re-baseando pela PTAX do dia (${num(c.ptax_prev, 4)} → ${num(c.ptax_now, 4)}), não pela taxa à vista da B3. Contratos com menos de 30 dias corridos ficam fora dos vértices. Fonte: ${c.source}.`,
         `Linear 360 rate: PU = 100,000 / (1 + i·DC/360). DDI is the "dirty" coupon (against the previous business day's PTAX); the clean one is approximated by re-basing with the day's PTAX (${num(c.ptax_prev, 4)} → ${num(c.ptax_now, 4)}), not B3's spot rate. Contracts under 30 calendar days stay out of the tenors. Source: ${c.source}.`));
}

// ------------------------------------------------------------------ YIELDS spreads block

const SPREAD_GROUPS: [key: string, pt: string, en: string, ids: string[], unit: string][] = [
  ["slope", "Inclinação (bp)", "Slope (bp)", ["T10Y2Y", "T10Y3M", "DI1Y5Y", "DI2Y10Y"], "bp"],
  ["real", "Juro real TIPS (%)", "TIPS real yield (%)", ["DFII5", "DFII10"], "%"],
  ["bei", "Breakeven (%)", "Breakeven (%)", ["T5YIE", "T10YIE", "T5YIFR"], "%"],
];

/** Spreads, real yields and breakevens block appended by YIELDS (functions/macro.ts). Loads on its own. */
export function yieldSpreads(v: View): HTMLElement {
  const root = el("section", { class: "card rp-card rp-yields" });
  let years = 10;
  let group = "slope";
  let sc: ReturnType<typeof seriesChart> | null = null;   // one chart for the block's lifetime; data swapped in place
  const load = async () => {
    root.replaceChildren(el("div", { class: "card-h" }, t("Spreads, juros reais e breakevens", "Spreads, real yields and breakevens")), el("div", { class: "rp-note" }, t("Carregando FRED / DI1…", "Loading FRED / DI1…")),
      ...(sc ? [sc.el] : []));
    try {
      const d = await api(`/api/yields/spreads?${qs({ years })}`, { signal: v.signal });
      draw(d);
    } catch (e) {
      if ((e as any)?.name === "AbortError") return;
      root.replaceChildren(el("div", { class: "card-h" }, t("Spreads, juros reais e breakevens", "Spreads, real yields and breakevens")),
        el("div", { class: "rp-note rp-err" }, e instanceof Error ? e.message : String(e)));
    }
  };
  const draw = (d: any) => {
    const rows = d.rows as Stat[];
    const by = (id: string) => rows.find((r) => r.id === id);
    const tile = (id: string, label: string) => {
      const r = by(id);
      return kpi(label, r?.last == null ? dash : lvl(r.last, r.unit), r?.last == null ? t("sem dados", "no data") : el("span", { class: pctlCls(r.percentile) }, `${pctl(r.percentile)} · z ${r.z == null ? dash : num(r.z, 1)}`),
        r ? `${name(r.name)} · ${r.id} · ${date(r.date)}` : undefined);
    };
    const tiles = el("div", { class: "rp-kpis" }, tile("T10Y2Y", "2s10s"), tile("T10Y3M", "3m10y"), tile("DI1Y5Y", "DI 1A–5A"), tile("DI2Y10Y", "DI 2A–10A"),
      tile("DFII5", "TIPS 5A"), tile("DFII10", "TIPS 10A"), tile("T5YIE", "BEI 5A"), tile("T10YIE", "BEI 10A"), tile("T5YIFR", "5A5A"));
    const g = SPREAD_GROUPS.find((x) => x[0] === group)!;
    const grows = rows.filter((r) => g[3].includes(r.id));
    const onIds = new Set(grows.filter((r) => d.history[r.id]?.length).map((r) => r.id));
    const fmt = (x: number) => (g[4] === "%" ? `${num(x, 2)}%` : `${num(x, 0)}`);
    if (sc) sc.set(grows, d.history, onIds, fmt);
    else sc = seriesChart(v, grows, d.history, onIds, { fmt, height: "240px" });
    const ctl = el("div", { class: "rp-chips" },
      seg(SPREAD_GROUPS.map(([k, pt, en]) => ({ label: t(pt, en), on: k === group, run: () => { group = k; draw(d); } }))),
      el("span", { class: "tb-gap" }),
      seg([5, 10, 20].map((y) => ({ label: t(`${y}A`, `${y}Y`), on: y === years, run: () => { years = y; load(); } }))));
    const tbl = table(rows, statCols(true), { onRow: (r) => r.cmd && v.run(r.cmd) });
    fill(root, el("div", { class: "card-h" }, t("Spreads, juros reais e breakevens", "Spreads, real yields and breakevens")), tiles, ctl, sc.el,
      el("div", { class: "rp-scroll" }, tbl),
      note(`EUA: FRED (Treasury constant maturity T10Y2Y/T10Y3M; TIPS DFII5/DFII10; breakevens T5YIE/T10YIE e forward 5A5A T5YIFR). Δ em bp; percentil e z na janela de ${d.years} anos. ${d.di_note?.pt ?? ""}`,
           `US: FRED (Treasury constant maturity T10Y2Y/T10Y3M; TIPS DFII5/DFII10; breakevens T5YIE/T10YIE and 5Y5Y forward T5YIFR). Δ in bp; percentile and z over the ${d.years}-year window. ${d.di_note?.en ?? ""}`),
      Object.keys(d.errors ?? {}).length ? el("div", { class: "rp-note rp-err" }, Object.entries(d.errors).map(([a, b]) => `${a}: ${b}`).join(" · ")) : null);
  };
  load();
  return root;
}
