// HSE / SGIP / ISGP: spreads of two securities on intraday bars. HSE draws the two prices, their difference and ratio,
// SGIP the statistical pair spread (hedge ratio, bands, z), ISGP the price spread over 30 days; every screen can switch
// between price, base 100, percentage and statistical. Data and formulas: worker hsxi.py (hsx.py's math on intraday
// bars), /api/hsxi/<a>/<b>.
import { LineSeries, type Time, type UTCTimestamp } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { cssVar } from "../design/theme";
import { num, t } from "../format";
import { settings } from "../state";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge } from "../ui";
import { makeChart } from "./charts";
import { tokenSeries } from "./seriespaint";
import "./hsx.css";

export type SpreadMode = "price" | "norm" | "pct" | "stat";
export type SpreadCode = "HSE" | "SGIP" | "ISGP";
export interface SpreadOpts { a: string; b: string; bar: string; range: string; mode: SpreadMode; window: number; hedge: "ols" | "tls" }

/** Bar-size tail -> API interval, and range tail -> API range (the words CHART takes intraday). */
export const BARS_IV: Record<string, string> = { "1MIN": "1m", "2MIN": "2m", "5MIN": "5m", "15MIN": "15m", "30MIN": "30m", "1H": "1h", "90MIN": "90m" };
export const RANGES_IV: Record<string, string> = { "1D": "1d", "5D": "5d", "1M": "1mo", "3M": "3mo" };
export const SPREAD_DEFAULTS: Record<SpreadCode, { bar: string; range: string; mode: SpreadMode }> = {
  HSE: { bar: "5MIN", range: "5D", mode: "price" },
  SGIP: { bar: "5MIN", range: "5D", mode: "stat" },
  ISGP: { bar: "30MIN", range: "1M", mode: "price" },
};
const MODE_WORDS: Record<string, SpreadMode> = { PRICE: "price", NORM: "norm", PCT: "pct", STAT: "stat" };
const WINDOWS = [20, 60, 120, 240];

/** The words after the function: two securities (defaults PETR4 PETR3), a bar size, a range, the view, W<n>, TLS/OLS. */
export function hsxiArgs(words: string[], code: SpreadCode): SpreadOpts {
  const out: SpreadOpts = { a: "", b: "", ...SPREAD_DEFAULTS[code], window: 60, hedge: "ols" };
  const names: string[] = [];
  for (const raw of words) {
    const x = raw.toUpperCase();
    const w = /^W(\d+)$/.exec(x);
    if (x in BARS_IV) out.bar = x;
    else if (x in RANGES_IV) out.range = x;
    else if (x in MODE_WORDS) out.mode = MODE_WORDS[x];
    else if (w) out.window = Number(w[1]);
    else if (x === "TLS" || x === "OLS") out.hedge = x === "TLS" ? "tls" : "ols";
    else if (/^[A-Z0-9^][A-Z0-9._^=\-]*$/.test(x) && !names.includes(x)) names.push(x);
  }
  out.a = names[0] ?? "PETR4";
  out.b = names[1] ?? (out.a === "PETR3" ? "PETR4" : "PETR3");
  return out;
}

/** The words that reproduce a screen. */
export function hsxiWords(o: SpreadOpts, code: SpreadCode): string[] {
  const d = SPREAD_DEFAULTS[code];
  const mode = Object.keys(MODE_WORDS).find((k) => MODE_WORDS[k] === o.mode)!;
  return [o.a, o.b, ...(o.bar !== d.bar ? [o.bar] : []), ...(o.range !== d.range ? [o.range] : []), ...(o.mode !== d.mode ? [mode] : []),
    ...(o.mode === "stat" && o.window !== 60 ? [`W${o.window}`] : []), ...(o.mode === "stat" && o.hedge === "tls" ? ["TLS"] : [])];
}

const nf = (x: number | null | undefined, d = 2) => (x == null || !Number.isFinite(x) ? "—" : num(x, d));
const unit = (x: number | null | undefined, u: string, d = 2) => (x == null ? "—" : `${nf(x, d)}${u}`);

function tzShift(tz: string, at = Date.now()): number {
  const p = Object.fromEntries(new Intl.DateTimeFormat("en-US", { timeZone: tz, hourCycle: "h23", year: "numeric", month: "2-digit",
    day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" }).formatToParts(new Date(at)).map((x) => [x.type, x.value]));
  return Math.round((Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute, +p.second) - Math.floor(at / 1000) * 1000) / 1000);
}

function toolbar(v: View, code: SpreadCode, o: SpreadOpts) {
  const go = (patch: Partial<SpreadOpts>) => v.retail(hsxiWords({ ...o, ...patch }, code));
  const ticker = (value: string, label: string, set: (x: string) => Partial<SpreadOpts>) => el("input", {
    class: "field sm hsx-ticker", type: "text", value, "aria-label": label, spellcheck: "false",
    onchange: (e: Event) => { const x = (e.target as HTMLInputElement).value.trim().toUpperCase(); if (x) go(set(x)); },
  });
  const select = (label: string, values: (string | number)[], current: string | number, set: (x: string) => void) =>
    el("label", {}, label, el("select", { class: "field sm", "aria-label": label.trim(), onchange: (e: Event) => set((e.target as HTMLSelectElement).value) },
      ...values.map((x) => el("option", { value: x, selected: x === current }, String(x)))));
  const modes: [SpreadMode, string][] = [["price", t("Preço", "Price")], ["norm", "Base 100"], ["pct", "%"], ["stat", t("Estatístico", "Statistical")]];
  v.tool.replaceChildren(
    ticker(o.a, t("Primeiro ativo", "First security"), (x) => ({ a: x })),
    el("button", { type: "button", class: "btn sm", title: t("Inverter os dois", "Swap the two"), "aria-label": t("Inverter os dois", "Swap the two"), onclick: () => go({ a: o.b, b: o.a }) }, "⇄"),
    ticker(o.b, t("Segundo ativo", "Second security"), (x) => ({ b: x })),
    select(t("Barra ", "Bar "), Object.keys(BARS_IV), o.bar, (x) => go({ bar: x })),
    ...Object.keys(RANGES_IV).map((r) => el("button", { type: "button", class: "chip", "aria-pressed": String(r === o.range), onclick: () => go({ range: r }) }, r)),
    el("span", { class: "seg", role: "group", "aria-label": t("Visão", "View") }, ...modes.map(([m, label]) =>
      el("button", { type: "button", class: m === o.mode ? "on" : "", "aria-pressed": String(m === o.mode), onclick: () => go({ mode: m }) }, label))),
    ...(o.mode === "stat" ? [
      select(t("Janela (barras) ", "Window (bars) "), [...new Set([...WINDOWS, o.window])].sort((x, y) => x - y), o.window, (x) => go({ window: Number(x) })),
      el("span", { class: "seg", role: "group", "aria-label": t("Razão de hedge", "Hedge ratio") }, ...(["ols", "tls"] as const).map((h) =>
        el("button", { type: "button", class: h === o.hedge ? "on" : "", "aria-pressed": String(h === o.hedge), onclick: () => go({ hedge: h }) }, h.toUpperCase()))),
    ] : []),
    el("button", { type: "button", class: "btn sm", onclick: () => v.retail(hsxiWords(o, code)) }, t("Atualizar", "Refresh")),
    el("button", { type: "button", class: "btn sm ghost", title: t("O mesmo par em barras diárias", "The same pair on daily bars"),
      onclick: () => v.run(o.mode === "stat" ? `SGP ${o.a} ${o.b}` : o.mode === "norm" ? `HSN ${o.a} ${o.b}` : o.mode === "pct" ? `HSP ${o.a} ${o.b}` : `HS ${o.a} ${o.b}`) },
      t("Diário", "Daily")),
  );
}

interface Line { pane: number; label: string; token: string; values: (number | null)[]; dashed?: boolean; legend?: boolean; left?: boolean }

function linesOf(o: SpreadOpts, d: any): Line[] {
  const flat = (x: number | null) => (d.times as number[]).map(() => x);
  const mean = (x: number | null, pane: number, legend = true): Line => ({ pane, label: t("Média", "Mean"), token: "--warn", values: flat(x), dashed: true, legend });
  if (o.mode === "price") return [
    { pane: 0, label: d.a, token: "--series-1", values: d.a_close },
    { pane: 0, label: t(`${d.b} (eixo esquerdo)`, `${d.b} (left axis)`), token: "--series-2", values: d.b_close, left: true },
    { pane: 1, label: `${d.a} − ${d.b}`, token: "--series-4", values: d.spread },
    mean(d.stats.mean, 1),
    { pane: 2, label: `${d.a} / ${d.b}`, token: "--series-3", values: d.ratio },
    mean(d.ratio_stats.mean, 2, false),
  ];
  if (o.mode === "norm") return [
    { pane: 0, label: d.a, token: "--series-1", values: d.a_norm },
    { pane: 0, label: d.b, token: "--series-2", values: d.b_norm },
    { pane: 1, label: t("Spread (pontos)", "Spread (points)"), token: "--series-4", values: d.spread },
    { pane: 1, label: "0", token: "--text-muted", values: flat(0), dashed: true, legend: false },
  ];
  if (o.mode === "pct") return [
    { pane: 0, label: `${d.a} / ${d.b} − 1 (%)`, token: "--series-1", values: d.pct },
    mean(d.stats.mean, 0),
    { pane: 1, label: `ln(${d.a} / ${d.b})`, token: "--series-4", values: d.log_ratio },
    mean(d.log_stats.mean, 1, false),
  ];
  const band = (k: number) => (d.mean as (number | null)[]).map((m, i) => (m == null || d.roll_sd[i] == null ? null : m + k * d.roll_sd[i]));
  return [
    { pane: 0, label: t("Spread (resíduo)", "Spread (residual)"), token: "--series-1", values: d.spread },
    { pane: 0, label: t("Média móvel", "Rolling mean"), token: "--text-muted", values: d.mean },
    { pane: 0, label: "±1σ", token: "--series-4", values: band(1), dashed: true },
    { pane: 0, label: "±1σ", token: "--series-4", values: band(-1), dashed: true, legend: false },
    { pane: 0, label: "±2σ", token: "--warn", values: band(2), dashed: true },
    { pane: 0, label: "±2σ", token: "--warn", values: band(-2), dashed: true, legend: false },
    { pane: 1, label: "z", token: "--series-2", values: d.z },
    ...[0, 2, -2].map((k) => ({ pane: 1, label: String(k), token: k ? "--warn" : "--text-muted", values: flat(k), dashed: true, legend: false })),
    { pane: 2, label: t("Correlação móvel", "Rolling correlation"), token: "--series-3", values: d.roll_corr },
  ];
}

function statsOf(o: SpreadOpts, d: any): [string, string][] {
  const s = d.stats;
  if (o.mode === "price") return [
    [d.a, nf(d.a_close.at(-1))], [d.b, nf(d.b_close.at(-1))], ["A − B", nf(s.last)], [t("Hoje", "Today"), nf(d.today_change)],
    [t("Média", "Mean"), nf(s.mean)], ["σ", nf(s.sd)], ["z", nf(s.z)], [t("Mín", "Min"), nf(s.min)], [t("Máx", "Max"), nf(s.max)],
    ["A / B", nf(d.ratio_stats.last, 4)],
  ];
  if (o.mode === "norm") return [
    [d.a, nf(d.a_norm.at(-1))], [d.b, nf(d.b_norm.at(-1))], ["Spread", nf(s.last)], [t("Hoje", "Today"), nf(d.today_change)],
    [t("Média", "Mean"), nf(s.mean)], ["σ", nf(s.sd)], ["z", nf(s.z)], [t("Mín", "Min"), nf(s.min)], [t("Máx", "Max"), nf(s.max)],
  ];
  if (o.mode === "pct") return [
    [t("Spread %", "Spread %"), unit(s.last, "%")], [t("Hoje", "Today"), unit(d.today_change, " pp")], [t("Média", "Mean"), unit(s.mean, "%")],
    ["σ", unit(s.sd, " pp")], ["z", nf(s.z)], [t("Percentil", "Percentile"), nf(s.pctile, 0)], ["ln(A/B)", nf(d.log_stats.last, 4)],
  ];
  const c = d.adf?.crit;
  return [
    [`β ${d.hedge.toUpperCase()}`, nf(d.beta, 4)], ["R²", nf(d.r2, 3)], [t(`z (janela ${d.window})`, `z (window ${d.window})`), nf(d.z_now)],
    [t("z (período)", "z (range)"), nf(d.z_full)],
    [t("Meia-vida", "Half-life"), d.half_life == null ? "—" : `${nf(d.half_life, 1)} ${t("barras", "bars")} (${nf(d.half_life_min, 0)} min)`],
    ["ADF Engle–Granger", nf(d.adf?.stat)], [t("Críticos 1/5/10%", "Critical 1/5/10%"), c ? `${nf(c["1%"])} / ${nf(c["5%"])} / ${nf(c["10%"])}` : "—"],
    ["p", nf(d.adf?.pvalue, 3)], [t("Correlação", "Correlation"), nf(d.corr)],
  ];
}

function draw(v: View, code: SpreadCode, o: SpreadOpts, d: any) {
  const lines = linesOf(o, d);
  const seen = new Set<string>();
  const legend = lines.filter((l) => l.legend !== false && !seen.has(`${l.pane}:${l.label}`) && seen.add(`${l.pane}:${l.label}`));
  const chartEl = el("div", { class: "hsx-chart" });
  const fmt = new Intl.DateTimeFormat(settings.lang === "en" ? "en-US" : "pt-BR", { timeZone: settings.tz, day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  const stamp = (x: number) => fmt.format(new Date(x * 1000));
  const note = t(`${d.n} barras de ${o.bar} em comum, ${d.sessions.length} pregões (${stamp(d.times[0])} – ${stamp(d.times[d.n - 1])}); ${d.dropped.total} barras de um só ativo descartadas. Preços como negociados, sem ajuste; a janela inclui os saltos de um pregão para o outro.`,
    `${d.n} common ${o.bar} bars, ${d.sessions.length} sessions (${stamp(d.times[0])} – ${stamp(d.times[d.n - 1])}); ${d.dropped.total} bars of only one security dropped. Prices as traded, unadjusted; the window includes the overnight gaps.`)
    + (o.mode === "stat" ? t(" β e α usam a janela inteira pedida (dentro da amostra).", " β and α use the whole range (in sample).") : "")
    + [...new Set(d.notes as string[])].map((x) => ` ${x}`).join("");
  fill(v.body, el("div", { class: "hsx" },
    el("div", { class: "scr-strip hsx-strip" }, ...statsOf(o, d).map(([k, val]) =>
      el("span", { class: "scr-si" }, el("span", { class: "scr-k" }, k), el("span", { class: "scr-v" }, val)))),
    el("div", { class: "hsx-legend" }, ...legend.map((l) => {
      const s = el("span", {}, l.label);
      s.style.setProperty("--hsx-key", `var(${l.token})`);
      return s;
    })),
    chartEl,
    el("div", { class: "hsx-note" }, note)));

  const chart = makeChart(v, chartEl);
  chart.applyOptions({ timeScale: { timeVisible: true, secondsVisible: false } });
  if (lines.some((l) => l.left)) chart.applyOptions({ leftPriceScale: { visible: true } });
  const shift = tzShift(settings.tz);
  for (const l of lines) {
    const s = tokenSeries(v, chart.addSeries(LineSeries, {
      color: cssVar(l.token), lineWidth: l.pane === 0 && !l.dashed ? 2 : 1, lineStyle: l.dashed ? 2 : 0,
      priceLineVisible: false, lastValueVisible: l.legend !== false, crosshairMarkerVisible: l.legend !== false,
      ...(l.left ? { priceScaleId: "left" } : {}),
      ...(o.mode === "stat" && l.pane === 0 || o.mode === "price" && l.pane === 2 ? { priceFormat: { type: "price" as const, precision: 4, minMove: 0.0001 } } : {}),
    }, l.pane), l.token);
    s.setData((d.times as number[]).map((x, i) => {
      const time = (x + shift) as UTCTimestamp as Time;
      return l.values[i] == null ? { time } : { time, value: l.values[i] as number };
    }));
  }
  chart.panes().forEach((p, i) => p.setStretchFactor(i === 0 ? 3 : i === 1 ? 2 : 1));
  chart.timeScale().fitContent();

  v.setExport(() => {
    const cols = lines.filter((l) => l.legend !== false && !l.label.startsWith("±") && !(o.mode !== "price" && l.token === "--warn"));
    const prices = o.mode === "price" ? [] : [d.a, d.b];
    return {
      name: `${code.toLowerCase()}_${d.a}_${d.b}_${o.bar}`,
      header: [t("Data e hora (UTC)", "Date and time (UTC)"), ...prices, ...cols.map((l) => l.label)],
      rows: (d.times as number[]).map((x, i) => [new Date(x * 1000).toISOString().slice(0, 16).replace("T", " "),
        ...(prices.length ? [d.a_close[i], d.b_close[i]] : []), ...cols.map((l) => l.values[i])]),
    };
  });
}

function screen(code: SpreadCode) {
  const seqs = new WeakMap<View, number>();
  return async (v: View) => {
    const o = hsxiArgs([...(v.ctx.security ? [v.ctx.security] : []), ...v.ctx.tails], code);
    toolbar(v, code, o);
    const seq = (seqs.get(v) ?? 0) + 1;
    seqs.set(v, seq);
    v.subtitle(`${o.a} × ${o.b} · ${o.bar} ${o.range}`);
    loading(v, `${o.a}, ${o.b}`);
    try {
      const d = await api<any>(`/api/hsxi/${encodeURIComponent(o.a)}/${encodeURIComponent(o.b)}?${qs({
        mode: o.mode, interval: BARS_IV[o.bar], range: RANGES_IV[o.range],
        window: o.mode === "stat" ? o.window : undefined, hedge: o.mode === "stat" ? o.hedge : undefined,
      })}`, { signal: v.signal, timeoutMs: 60_000 });
      if (seqs.get(v) !== seq || v.signal.aborted) return;
      draw(v, code, o, d);
      const source = [...new Set((d.sources as string[]).filter(Boolean))].join(" + ");
      v.status({ source, base: t("barras intradiárias", "intraday bars"), ingested: d.computed_at, ...sourceBadge(source, d.computed_at, 30) });
    } catch (e) {
      if (seqs.get(v) === seq) showError(v, e);
    }
  };
}

register({
  name: "HSE",
  title: ["Spread de dois ativos intradiário", "Intraday spread of two securities"],
  needsSecurity: false,
  tails: ["1MIN", "5MIN", "15MIN", "30MIN", "1H", "1D", "5D", "1M", "3M", "PRICE", "NORM", "PCT", "STAT", "PETR4", "PETR3", "VALE3"],
  usage: "HSE <TICKER1> <TICKER2> [5MIN|15MIN|1H] [1D|5D|1M|3M] [PRICE|NORM|PCT|STAT]",
  examples: ["HSE PETR4 PETR3", "HSE AAPL.US MSFT.US 1MIN 1D", "HSE ITUB4 BBDC4 15MIN 1M NORM"],
  help: [
    "Spread intradiário de dois ativos: os dois preços (o segundo no eixo esquerdo), a diferença A − B e a razão A / B nas barras em comum (5 minutos, 5 dias). PRICE, NORM (base 100), PCT ou STAT trocam a visão, com as mesmas contas de HS, HSN, HSP e SGP. Diário abre o par em barras diárias.",
    "Intraday spread of two securities: both prices (the second on the left axis), the difference A − B and the ratio A / B on common bars (5 minutes, 5 days). PRICE, NORM (base 100), PCT or STAT switch the view, with the same math as HS, HSN, HSP and SGP. Daily opens the pair on daily bars.",
  ],
  render: screen("HSE"),
});

register({
  name: "SGIP",
  title: ["Spread estatístico intradiário", "Intraday statistical spread"],
  needsSecurity: false,
  tails: ["1MIN", "5MIN", "15MIN", "30MIN", "1H", "1D", "5D", "1M", "3M", "W20", "W60", "W120", "W240", "OLS", "TLS", "PRICE", "NORM", "PCT", "PETR4", "PETR3"],
  usage: "SGIP <TICKER1> <TICKER2> [5MIN|15MIN] [1D|5D|1M] [W60] [TLS]",
  examples: ["SGIP PETR4 PETR3", "SGIP ITUB4 ITUB3 1MIN 5D W120"],
  help: [
    "Spread estatístico intradiário de um par: razão de hedge (OLS ou TLS) dos preços em log, resíduo com média móvel e bandas ±1σ/±2σ em barras (W60), z-score, meia-vida em barras e minutos, ADF de Engle–Granger e correlação móvel — a conta de SGP sobre barras de 5 minutos. β é estimado na janela inteira (dentro da amostra).",
    "Intraday statistical spread of a pair: hedge ratio (OLS or TLS) of log prices, the residual with rolling mean and ±1σ/±2σ bands in bars (W60), z-score, half-life in bars and minutes, Engle–Granger ADF and rolling correlation — SGP's math on 5-minute bars. β is estimated on the whole range (in sample).",
  ],
  render: screen("SGIP"),
});

register({
  name: "ISGP",
  title: ["Spread intradiário de 30 dias", "30-day intraday spread"],
  needsSecurity: false,
  tails: ["5MIN", "15MIN", "30MIN", "1H", "5D", "1M", "3M", "PRICE", "NORM", "PCT", "STAT", "PETR4", "PETR3", "VALE3"],
  usage: "ISGP <TICKER1> <TICKER2> [30MIN|1H] [5D|1M|3M] [PRICE|NORM|PCT|STAT]",
  examples: ["ISGP PETR4 PETR3", "ISGP KO.US PEP.US 1H 1M PCT"],
  help: [
    "Spread ou razão intradiários de 30 dias: dois ativos em barras de 30 minutos no último mês, com a diferença e a razão; NORM, PCT e STAT trocam a visão.",
    "30 days of intraday spreads or ratios: two securities on 30-minute bars over the last month, with the difference and the ratio; NORM, PCT and STAT switch the view.",
  ],
  render: screen("ISGP"),
});
