// REGM: market regimes from a Gaussian hidden Markov model (worker regimes.py: Baum–Welch + Viterbi on daily or weekly
// log returns). Layout after the "Mapa de Regimes HMM" widget (references/nofiting-2026-10-31/19): price chart over
// coloured background bands per regime with the regime name in the band, legend at the top right (share / duration),
// interval and state-count dropdowns in the toolbar; the transition matrix is coloured like the P(R_{t+1}|R_t) matrix of
// reference 14. Colours: ALTA green, LATERAL grey, BAIXA orange, CRASH red.
import { AreaSeries, LineSeries, type IChartApi, type ISeriesApi, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, pct, signClass, t } from "../format";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { onThemeChange } from "../design/theme";
import { cssVar, makeChart } from "./charts";
import { themedChart } from "./seriespaint";
import "./regimes.css";

const PERIODS = ["3Y", "5Y", "10Y", "20Y"];
const KS = ["K2", "K3", "K4", "K5"];
/** Design token of each regime (up / neutral / warning / down). */
const TOKENS: Record<string, string> = { alta: "--up", lateral: "--text-muted", baixa: "--warn", crash: "--down" };
const LATERAL2 = "--text-faint"; // a second Lateral state (K = 5 without a crash)
const signed = (x: number | null | undefined, d = 1) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);

interface State {
  id: number; key: string; label: string; label_en: string; mu_ann: number; sigma_ann: number; share: number;
  duration_periods: number | null; duration_days: number | null; segments: number; avg_segment_days: number | null;
  dur_hist: { lo: number; hi: number | null; n: number }[];
}
interface Segment { from: string; to: string; state: number; periods: number; return: number }

const tokenOf = (s: State) => (s.key === "lateral" && /[0-9]$/.test(s.label) && !s.label.endsWith(" 1") ? LATERAL2 : TOKENS[s.key] ?? "--text-muted");
/** For CSS (inline styles follow the theme by themselves). */
const color = (s: State) => `var(${tokenOf(s)})`;
/** The resolved colour, for canvases. */
const resolved = (s: State) => cssVar(tokenOf(s));
const name = (s: State) => t(s.label, s.label_en);
/** A resolved token colour at alpha `a` as an rgb() string (charts do not parse color-mix). */
const rgba = (c: string, a: number) => {
  const m = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(c.trim());
  if (!m) return c;
  const h = m[1].length === 3 ? m[1].split("").map((x) => x + x).join("") : m[1];
  const n = parseInt(h, 16);
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${a})`;
};
const mix = (c: string, pctv: number) => `color-mix(in srgb, ${c} ${Math.round(pctv)}%, transparent)`;
/** Crosshair time back to the ISO date the series were given (business-day objects or strings). */
const isoOf = (tm: Time | undefined): string | undefined => {
  if (tm == null) return undefined;
  if (typeof tm === "string") return tm;
  if (typeof tm === "number") return new Date(tm * 1000).toISOString().slice(0, 10);
  return `${tm.year}-${String(tm.month).padStart(2, "0")}-${String(tm.day).padStart(2, "0")}`;
};
const fmtDays = (d: number | null | undefined) => (d == null ? "—" : d >= 100 ? num(d, 0) : num(d, 1));

register({
  name: "REGM",
  aliases: ["HMM"],
  title: ["Regimes de mercado (HMM)", "Market regimes (HMM)"],
  needsSecurity: true,
  tails: [...PERIODS, ...KS, "D", "W"],
  usage: "<TICKER> REGM [3Y|5Y|10Y|20Y] [K2|K3|K4|K5] [D|W]",
  help: [
    "Regimes de mercado por modelo oculto de Markov gaussiano (K estados, padrão 4) ajustado aos log-retornos diários (D) ou semanais (W) dos preços ajustados por proventos, nos últimos N anos. Cada estado tem média e volatilidade próprias; a sequência de estados segue uma cadeia de Markov. Ajuste por Baum–Welch (EM com escalonamento, início determinístico por k-means em média e volatilidade móveis, até 100 iterações), caminho mais provável por Viterbi. Rótulos: com K ≥ 3, o estado de maior volatilidade com média negativa é Crash; dos demais, a maior média é Alta, a menor é Baixa e os outros são Lateral (K = 2: Alta/Baixa). Mostra o preço com faixas coloridas por regime, regime atual com a probabilidade (filtrada no último pregão), matriz de transição, duração esperada 1/(1 − p_ii), histograma das durações observadas e a tabela de segmentos com o retorno de cada um. O modelo é ajustado em toda a amostra (as faixas usam informação futura — não é um sinal operável em tempo real).",
    "Market regimes from a Gaussian hidden Markov model (K states, default 4) fitted to daily (D) or weekly (W) log returns of dividend-adjusted prices over the last N years. Each state has its own mean and volatility; the state sequence follows a Markov chain. Fitted by Baum–Welch (scaled EM, deterministic k-means start on rolling mean and volatility, up to 100 iterations); most likely path by Viterbi. Labels: with K ≥ 3 the most volatile state with a negative mean is Crash; of the others, the highest mean is Bull (Alta), the lowest Bear (Baixa) and the rest Sideways (Lateral) (K = 2: Bull/Bear). Shows the price over bands coloured by regime, the current regime with its probability (filtered at the last bar), the transition matrix, expected duration 1/(1 − p_ii), a histogram of observed durations and the segment table with each one's return. The model is fitted on the whole sample (the bands use future information — not a real-time trading signal).",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const tk = v.ctx.security!;
    const period = tails.find((x) => PERIODS.includes(x)) ?? "10Y";
    const kTok = tails.find((x) => KS.includes(x)) ?? "K4";
    const freq = tails.includes("W") ? "W" : "D";
    const go = (o: { period?: string; k?: string; freq?: string }) => {
      const p = o.period ?? period, k = o.k ?? kTok, f = o.freq ?? freq;
      v.retail([...(p !== "10Y" ? [p] : []), ...(k !== "K4" ? [k] : []), ...(f !== "D" ? [f] : [])]);
    };
    const sel = (opts: [string, string][], cur: string, on: (x: string) => void, title: string) => {
      const s = el("select", { class: "dark-select rg-sel", title, onchange: (e: Event) => on((e.target as HTMLSelectElement).value) },
        ...opts.map(([val, lab]) => el("option", { value: val, selected: val === cur }, lab))) as HTMLSelectElement;
      return s;
    };
    v.tool.replaceChildren(
      ...PERIODS.map((p) => el("button", { class: `chip ${p === period ? "on" : ""}`, onclick: () => go({ period: p }) }, p)),
      el("span", { style: { width: "8px" } }),
      sel([["D", "1d"], ["W", "1w"]], freq, (f) => go({ freq: f }), t("Intervalo dos retornos", "Return interval")),
      sel(KS.map((k) => [k, k.slice(1)]), kTok, (k) => go({ k }), t("Número de regimes (estados)", "Number of regimes (states)")),
    );

    loading(v, t("preços e ajuste do HMM", "prices and HMM fit"));
    try {
      const d = await api(`/api/regm/${encodeURIComponent(tk)}?${qs({ years: parseInt(period), k: kTok.slice(1), freq })}`, { signal: v.signal });
      if (!d.path?.length) return emptyState(v, "Sem histórico de preços", "No price history");
      draw(v, d);
    } catch (e) {
      showError(v, e);
    }
  },
});

function draw(v: View, d: any) {
  const states: State[] = d.states;
  const segs: Segment[] = d.segments;
  const cur = d.current;
  const cs = states[cur.state];
  const vit = states[cur.viterbi_state];
  const per = d.freq === "W" ? t("semanas", "weeks") : t("pregões", "sessions");

  // ---- chart: price over regime bands
  const box = el("div", { class: "chart-box" });
  const legend = el("div", { class: "chart-legend" }, `${d.ticker} · ${t("fechamento ajustado", "adjusted close")}`);
  const labels = el("div", { class: "rg-bandlabels" });
  const key = el("div", { class: "rg-key" },
    el("div", { class: "rg-key-h" }, el("span", {}, t("Legenda", "Legend")), el("span", {}, t("Tempo", "Share")), el("span", {}, t("Dur.", "Dur."))),
    ...states.map((s) => el("div", { class: "rg-key-r", title: t(`μ ${signed(s.mu_ann)} a.a. · σ ${pct(s.sigma_ann)} a.a. · duração esperada ${fmtDays(s.duration_days)} pregões`,
                                                              `μ ${signed(s.mu_ann)} p.a. · σ ${pct(s.sigma_ann)} p.a. · expected duration ${fmtDays(s.duration_days)} sessions`) },
      el("span", {}, el("i", { style: { background: color(s) } }), name(s)), el("span", {}, pct(s.share, 0)), el("span", {}, `${fmtDays(s.duration_days)}d`))));
  const chartArea = el("div", { class: "rg-chart" }, el("div", { class: "chart-wrap" }, legend, box), labels, key);

  // ---- current regime card
  const card = el("div", { class: "rg-card" },
    el("div", { class: "rg-h" }, t("REGIME ATUAL · HMM", "CURRENT REGIME · HMM")),
    el("div", { class: "rg-big" },
      el("span", { class: "rg-prob" }, num(cur.prob * 100, 1), el("small", {}, "%")),
      el("span", { class: "rg-chip", style: { background: mix(color(cs), 18), color: color(cs), borderColor: mix(color(cs), 50) } }, name(cs).toUpperCase())),
    el("div", { class: "rg-sub" }, t(`probabilidade em ${date(cur.date)}`, `probability on ${date(cur.date)}`)),
    el("div", { class: "rg-bars" }, ...states.map((s, i) => el("div", { class: "rg-bar" },
      el("span", { class: "rg-bl" }, name(s)),
      el("span", { class: "rg-bt" }, el("i", { style: { width: `${Math.max(0, cur.probs[i] * 100)}%`, background: color(s) } })),
      el("span", { class: "rg-bv" }, pct(cur.probs[i], 0))))),
    el("div", { class: "rg-kv" },
      el("div", {}, el("span", {}, t("Viterbi", "Viterbi")), el("b", { style: { color: color(vit) } }, name(vit))),
      el("div", {}, el("span", {}, t("desde", "since")), el("b", {}, date(cur.since))),
      el("div", {}, el("span", {}, t("duração", "length")), el("b", {}, `${cur.periods} ${per}`)),
      el("div", {}, el("span", {}, t("retorno", "return")), el("b", { class: signClass(cur.return) }, signed(cur.return))),
      el("div", {}, el("span", {}, t("μ / σ a.a.", "μ / σ p.a.")), el("b", {}, `${signed(cs.mu_ann, 0)} / ${pct(cs.sigma_ann, 0)}`)),
      el("div", {}, el("span", {}, t("dur. esperada", "exp. duration")), el("b", {}, `${fmtDays(cs.duration_days)} ${t("pregões", "sessions")}`))));

  // ---- transition matrix P(R_{t+1} | R_t)
  const mx = el("div", { class: "rg-mx", style: { gridTemplateColumns: `auto repeat(${states.length}, minmax(0, 1fr))` } },
    el("span", { class: "rg-mx-c" }, ""),
    ...states.map((s) => el("span", { class: "rg-mx-c", style: { color: color(s) }, title: name(s) }, name(s).slice(0, 4).toUpperCase())),
    ...states.flatMap((s, i) => [
      el("span", { class: "rg-mx-r", style: { color: color(s) }, title: name(s) }, name(s).slice(0, 4).toUpperCase()),
      ...states.map((s2, j) => {
        const p = d.transition[i][j];
        return el("span", { class: "rg-mx-v", style: { background: mix(color(s2), 12 + 68 * p), color: p > 0.45 ? "var(--on-heat)" : "var(--text-primary)" },
                            title: `${name(s)} → ${name(s2)}: ${pct(p, 2)} · ${d.transition_counts[i][j]} ${t("transições no caminho Viterbi", "transitions on the Viterbi path")}` },
          num(p * 100, p < 0.1 ? 1 : 0), el("small", {}, "%"));
      }),
    ]));
  const mxBox = el("div", { class: "rg-card" }, el("div", { class: "rg-h" }, t("P(R", "P(R"), el("sub", {}, "t+1"), "|R", el("sub", {}, "t"), ")",
    el("span", { class: "rg-hint" }, d.freq === "W" ? t(" · semanal", " · weekly") : t(" · diário", " · daily"))), mx);

  // ---- duration histograms (observed segment lengths on the Viterbi path, in trading days)
  const binLab = (b: { lo: number; hi: number | null }) => (b.hi == null ? `${b.lo}+` : b.lo === b.hi ? `${b.lo}` : `${b.lo}–${b.hi}`);
  const hist = el("div", { class: "rg-hists" }, ...states.map((s) => {
    const mxN = Math.max(1, ...s.dur_hist.map((b) => b.n));
    return el("div", { class: "rg-hist" },
      el("div", { class: "rg-hist-h" }, el("i", { style: { background: color(s) } }), name(s),
        el("span", {}, `${s.segments} ${t("seg.", "seg.")} · ${t("média", "avg")} ${fmtDays(s.avg_segment_days)}d`)),
      el("div", { class: "rg-hist-b" }, ...s.dur_hist.map((b) => el("div", { class: "rg-hcol", title: `${binLab(b)} ${t("pregões", "sessions")}: ${b.n}` },
        el("span", { class: "rg-hn" }, b.n ? String(b.n) : ""),
        el("i", { style: { height: `${(b.n / mxN) * 100}%`, background: color(s) } })))),
      el("div", { class: "rg-hist-x" }, ...s.dur_hist.map((b) => el("span", {}, binLab(b)))));
  }));

  // ---- segments table, most recent first; a click zooms the chart onto the segment
  const rows = segs.map((s, i) => ({ ...s, n: i, label: name(states[s.state]), days: s.periods * d.days_per_period })).reverse();
  const cols: Col<any>[] = [
    { key: "label", label: t("Regime", "Regime"), fmt: (x, r) => el("span", {}, el("i", { class: "rg-dot", style: { background: color(states[r.state]) } }), x) },
    { key: "from", label: t("De", "From"), fmt: (x) => date(x) },
    { key: "to", label: t("Até", "To"), fmt: (x, r) => (r.n === segs.length - 1 ? `${date(x)} ●` : date(x)),
      title: (r) => (r.n === segs.length - 1 ? t("segmento em curso", "ongoing segment") : undefined) },
    { key: "days", label: t("Pregões", "Sessions"), num: true, fmt: (x) => num(x, 0) },
    { key: "return", label: t("Retorno", "Return"), num: true, fmt: (x) => signed(x), cls: (x) => signClass(x) },
  ];
  let chart: IChartApi | null = null;
  const tbl = table(rows, cols, { sortable: true, onRow: (r) => {
    if (!chart) return;
    const i0 = Math.max(0, d.prices.findIndex((p: any) => p[0] === r.from) - 10);
    const i1 = Math.min(d.prices.length - 1, d.prices.findIndex((p: any) => p[0] === r.to) + 10);
    chart.timeScale().setVisibleRange({ from: d.prices[i0][0] as Time, to: d.prices[i1][0] as Time });
  } });

  const stats = el("div", { class: "note" },
    `HMM gaussiano · K = ${d.k} · ${d.freq === "W" ? t("retornos semanais", "weekly returns") : t("retornos diários", "daily returns")} · n = ${num(d.n, 0)} (${date(d.start)} – ${date(d.end)}) · `,
    `log-veross. ${num(d.ll, 1)} · BIC ${num(d.bic, 1)} · ${d.iterations} ${t("iterações", "iterations")}${d.converged ? "" : t(" (sem convergência)", " (not converged)")} · `,
    t("Ajustado em toda a amostra: as faixas usam informação futura (suavização / Viterbi). A probabilidade atual é a filtrada no último pregão. Rótulos pela média e volatilidade de cada estado; duração esperada = 1/(1 − p", "Fitted on the whole sample: the bands use future information (smoothing / Viterbi). The current probability is the filtered one at the last bar. Labels from each state's mean and volatility; expected duration = 1/(1 − p"),
    el("sub", {}, "ii"), ").");

  fill(v.body, el("div", { class: "rg-root" },
    el("div", { class: "rg-top" }, chartArea, el("div", { class: "rg-side" }, card, mxBox)),
    el("div", { class: "sect" }, t("Duração dos segmentos por regime (pregões)", "Segment length by regime (sessions)")),
    hist,
    el("div", { class: "sect" }, t("Segmentos (mais recentes primeiro) — clique para ampliar no gráfico", "Segments (most recent first) — click to zoom the chart")),
    tbl, stats));

  // ---- chart series
  chart = themedChart(v, makeChart(v, box));
  const c = chart;
  const times = d.prices.map((p: any) => p[0] as Time);
  // one stepped area per regime on a hidden 0–1 scale: 1 on its bars, 0 elsewhere → contiguous bands
  const stateAt: number[] = [d.path[0][1], ...d.path.map((p: any) => p[1])]; // first price bar takes the first return's state
  const bands: [State, ISeriesApi<"Area">][] = [];
  for (const s of states) {
    const col = resolved(s);
    const band = c.addSeries(AreaSeries, {
      priceScaleId: "regm", lineType: 1, lineVisible: false, lineWidth: 1, lineColor: "transparent",
      topColor: rgba(col, 0.2), bottomColor: rgba(col, 0.2), crosshairMarkerVisible: false, lastValueVisible: false,
      priceLineVisible: false, autoscaleInfoProvider: () => ({ priceRange: { minValue: 0, maxValue: 1 } }),
    });
    band.setData(times.map((tm: Time, i: number) => ({ time: tm, value: stateAt[i] === s.id ? 1 : 0 })));
    bands.push([s, band]);
  }
  c.priceScale("regm").applyOptions({ visible: false, scaleMargins: { top: 0, bottom: 0 } });
  const price: ISeriesApi<"Line"> = c.addSeries(LineSeries, { color: cssVar("--chart-line"), lineWidth: 2, priceLineVisible: false });
  v.onDispose(onThemeChange(() => {
    price.applyOptions({ color: cssVar("--chart-line") });
    for (const [s, b] of bands) { const col = resolved(s); b.applyOptions({ topColor: rgba(col, 0.2), bottomColor: rgba(col, 0.2) }); }
  }));
  price.setData(d.prices.map((p: any) => ({ time: p[0] as Time, value: p[1] })));
  c.timeScale().fitContent();

  // regime names centred in the bands wide enough to hold them (as "ALTA" in the reference)
  const placeLabels = () => {
    const ts = c.timeScale();
    const w = box.clientWidth;
    labels.replaceChildren(...segs.flatMap((sg) => {
      const x0 = ts.timeToCoordinate(sg.from as Time), x1 = ts.timeToCoordinate(sg.to as Time);
      if (x0 == null || x1 == null || x1 - x0 < 46) return [];
      const xm = (x0 + x1) / 2;
      if (xm < 20 || xm > w - 80) return [];
      return [el("span", { class: "rg-bl-t", style: { left: `${xm}px` } }, name(states[sg.state]).toUpperCase())];
    }));
  };
  c.timeScale().subscribeVisibleLogicalRangeChange(placeLabels);
  v.onDispose(() => c.timeScale().unsubscribeVisibleLogicalRangeChange(placeLabels));
  requestAnimationFrame(placeLabels);

  // crosshair: date, close, regime and its smoothed probability
  const pathAt = new Map<string, [number, number]>(d.path.map((p: any) => [p[0], [p[1], p[2]]]));
  const base = legend.textContent ?? "";
  c.subscribeCrosshairMove((pr) => {
    const tm = isoOf(pr.time);
    const hit = tm ? pathAt.get(tm) : undefined;
    const pv = tm ? (pr.seriesData.get(price) as any)?.value : undefined;
    if (!tm || !hit) { legend.textContent = base; return; }
    const s = states[hit[0]];
    legend.replaceChildren(`${date(tm)} · ${num(pv)} · `, el("b", { style: { color: color(s) } }, name(s)), ` ${pct(hit[1], 0)}`);
  });

  v.subtitle(`${d.name ?? d.ticker} · ${name(cs)} ${pct(cur.prob, 0)}`);
  v.setExport(() => tableExport(`regimes_${d.ticker}_${d.freq}_K${d.k}`, rows, cols));
  v.status({ source: d.source, base: `HMM K=${d.k} · ${d.freq === "W" ? t("semanal", "weekly") : t("diário", "daily")} · ${d.years}A`,
             ingested: d.computed_at, badge: "fresh", badgeText: t("calculado", "computed") });
}
