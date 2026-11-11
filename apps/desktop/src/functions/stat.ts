// STAT — return and risk statistics of a security (worker retstats.py, GET /api/retstat/<ticker>). Reference 27:
// header (ticker, name, range, sessions, period picker); RETURN AND RISK, DISTRIBUTION and BENCHMARKS as Metric /
// Value tables; RISK OVER TIME: rolling annualised volatility (area, peak marked, first benchmark as a line) and the
// drawdown (area, trough marked, deepest episode shaded with its peak / trough / recovery dates).
//   STAT <TICKER> [6M|1Y|2Y|3Y|5Y|10Y|MAX]
import "./stat.css";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError } from "../ui";
import { dateTicks, liveSvg, niceTicks, pc, spct, sv } from "./hrh";

type N = number | null | undefined;
const PERIODS = ["6M", "1Y", "2Y", "3Y", "5Y", "10Y", "MAX"];
const memo = new Map<string, { at: number; d: any }>();

register({
  name: "STAT",
  title: ["Estatísticas de retorno e risco", "Return and risk statistics"],
  needsSecurity: true,
  aliases: ["RSTAT"],
  tails: PERIODS,
  usage: "<TICKER> STAT [6M|1Y|2Y|3Y|5Y|10Y|MAX]",
  examples: ["PETR4 STAT", "VALE3 STAT 5Y", "AAPL US STAT", "DEMO3 STAT"],
  help: [
    "Estatísticas de retorno e risco de um ativo sobre retornos diários simples dos preços ajustados por proventos. Retorno total; CAGR = (P_fim/P_início)^(365,25/dias) − 1; média anualizada = média·252; volatilidade anualizada = σ·√252 (365 para cripto); Sharpe = média(r − rf)/σ(r − rf)·√252; Sortino = média(r − rf)/DD·√252 com DD = √(Σ min(r − rf, 0)²/n); Calmar = CAGR/|queda máxima|; queda máxima = mínimo de P/pico − 1. Taxa livre de risco: CDI acumulado (CDI.IDX, BCB SGS 12) para ações da B3 — sem CDI no período, Sharpe e Sortino ficam em branco (nunca rf = 0); zero para EUA e cripto. Distribuição diária: média, desvio-padrão, melhor e pior dia, VaR 95% histórico (5º percentil), assimetria, curtose em excesso, parcela de dias positivos. Benchmarks (Ibovespa e SPY para a B3; SPY e QQQ para os EUA; BTC e SPY para cripto): regressão por MQO do retorno diário do ativo sobre o do benchmark nos pregões em comum — correlação, β, R², α = intercepto·252 e o p-valor bicaudal do α (aproximação normal). Risco no tempo: volatilidade móvel de 30 pregões anualizada (pico marcado; linha do primeiro benchmark) e drawdown (vale marcado; o episódio mais profundo sombreado com pico, vale e recuperação). Dado ausente nunca vira zero.",
    "Return and risk statistics of a security on daily simple returns of dividend-adjusted prices. Total return; CAGR = (P_end/P_start)^(365.25/days) − 1; annualised mean = mean·252; annualised volatility = σ·√252 (365 for crypto); Sharpe = mean(r − rf)/σ(r − rf)·√252; Sortino = mean(r − rf)/DD·√252 with DD = √(Σ min(r − rf, 0)²/n); Calmar = CAGR/|max drawdown|; max drawdown = minimum of P/peak − 1. Risk-free rate: the accumulated CDI (CDI.IDX, BCB SGS 12) for B3 stocks — without the CDI over the period Sharpe and Sortino are left blank (never rf = 0); zero for the US and crypto. Daily distribution: mean, standard deviation, best and worst day, historical 95% VaR (5th percentile), skewness, excess kurtosis, share of positive days. Benchmarks (Ibovespa and SPY for B3; SPY and QQQ for the US; BTC and SPY for crypto): OLS regression of the security's daily return on the benchmark's over the common sessions — correlation, β, R², α = intercept·252 and the two-sided p-value of α (normal approximation). Risk over time: 30-session rolling annualised volatility (peak marked; the first benchmark as a line) and drawdown (trough marked; the deepest episode shaded with its peak, trough and recovery). Missing data never becomes zero.",
  ],
  async render(v) {
    const sec = v.ctx.security!;
    const period = v.ctx.tails.map((x) => x.toUpperCase()).find((x) => PERIODS.includes(x)) ?? "2Y";
    const pick = el("select", { class: "field", title: t("Período", "Period"),
      onchange: (e: Event) => { const x = (e.target as HTMLSelectElement).value; v.retail(x === "2Y" ? [] : [x]); } },
      ...PERIODS.map((x) => el("option", { value: x, selected: x === period }, x)));
    v.tool.replaceChildren(el("label", {}, t("Período", "Period"), pick), el("span", { class: "tb-spacer" }),
      el("button", { class: "btn ghost", title: t("Distribuição histórica de retornos (HRH)", "Historical return distribution (HRH)"), onclick: () => v.run(`${sec} HRH`) }, el("span", { class: "mn" }, "HRH")),
      el("button", { class: "btn ghost", title: t("Beta contra um índice (BETA)", "Beta against an index (BETA)"), onclick: () => v.run(`${sec} BETA`) }, el("span", { class: "mn" }, "BETA")));
    const key = `${sec}|${period}`;
    const hit = memo.get(key);
    let d: any = hit && Date.now() - hit.at < 60_000 ? hit.d : null;
    if (!d) {
      loading(v, t("preços ajustados, CDI e benchmarks", "adjusted prices, CDI and benchmarks"));
      try {
        d = await api(`/api/retstat/${encodeURIComponent(sec)}?${qs({ period })}`, { signal: v.signal, timeoutMs: 120_000 });
        memo.set(key, { at: Date.now(), d });
      } catch (e) {
        showError(v, e);
        return;
      }
    }
    paint(v, d);
  },
});

// ---------------------------------------------------------------- page

const n2 = (x: N, d = 2) => (x == null ? "—" : num(x, d));

/** A Metric / Value table (reference 27: lined grid). `cls` colours the value. */
function mv(rows: [string, string, string?, string?][]) {
  return el("table", { class: "grid lined st-mv" },
    el("thead", {}, el("tr", {}, el("th", {}, t("Métrica", "Metric")), el("th", { class: "n" }, t("Valor", "Value")))),
    el("tbody", {}, ...rows.map(([k, val, cls, title]) => el("tr", { title },
      el("td", {}, k), el("td", { class: `n ${val === "—" ? "missing" : cls ?? ""}`.trim() }, val)))));
}

function paint(v: View, d: any) {
  const r = d.risk, ds = d.dist;
  const noRf = !d.rf.zero && !d.rf.used;
  const rfTip = d.rf.zero ? t("rf = 0 (EUA / cripto)", "rf = 0 (US / crypto)")
    : d.rf.used ? t("rf = CDI acumulado (CDI.IDX)", "rf = accumulated CDI (CDI.IDX)")
    : t(`Sem CDI: ${d.rf.note ?? ""} — Sharpe e Sortino não calculados`, `No CDI: ${d.rf.note ?? ""} — Sharpe and Sortino not computed`);
  const head = el("div", { class: "st-head" },
    el("div", { class: "st-title" }, el("span", { class: "st-tk" }, d.id), el("span", { class: "st-co" }, d.name ?? "")),
    el("div", { class: "st-range" }, `${d.first} → ${d.last}`, el("span", { class: "muted" }, t(` (${d.sessions} pregões)`, ` (${d.sessions} sessions)`))));
  const risk = el("section", { class: "st-blk" },
    el("div", { class: "st-bh" }, el("span", {}, t("Retorno e risco", "Return and risk")), el("span", { class: "st-note" }, d.period)),
    mv([
      [t("Retorno total", "Total return"), spct(r.total, 2), cls(r.total)],
      ["CAGR", spct(r.cagr, 2), cls(r.cagr)],
      [t("Média anualizada", "Ann. mean"), spct(r.ann_mean, 2), cls(r.ann_mean)],
      [t("Volatilidade anualizada", "Ann. volatility"), pc(r.ann_vol, 2)],
      ["Sharpe", n2(r.sharpe), "", rfTip],
      ["Sortino", n2(r.sortino), "", rfTip],
      ["Calmar", n2(r.calmar)],
      [t("Queda máxima", "Max drawdown"), spct(r.max_drawdown, 2), "down"],
    ]),
    el("div", { class: `st-fn${noRf ? " st-warn" : ""}` }, rfTip));
  const dist = el("section", { class: "st-blk" },
    el("div", { class: "st-bh" }, el("span", {}, t("Distribuição", "Distribution")), el("span", { class: "st-note" }, t("retornos diários", "daily returns"))),
    mv([
      [t("Média diária", "Daily mean"), spct(ds.mean, 3), cls(ds.mean)],
      [t("Desvio-padrão diário", "Daily std dev"), pc(ds.sd, 3)],
      [t("Melhor dia", "Best day"), spct(ds.best.value, 2), "up", date(ds.best.date)],
      [t("Pior dia", "Worst day"), spct(ds.worst.value, 2), "down", date(ds.worst.date)],
      ["VaR 95%", spct(ds.var95, 2), "", t("5º percentil dos retornos diários (histórico)", "5th percentile of the daily returns (historical)")],
      [t("Assimetria", "Skewness"), n2(ds.skew)],
      [t("Curtose em excesso", "Excess kurtosis"), n2(ds.kurt)],
      [t("Dias positivos", "Positive days"), pc(ds.positive, 1)],
    ]));
  const bench = el("section", { class: "st-blk st-wide" },
    el("div", { class: "st-bh" }, el("span", {}, t("Benchmarks", "Benchmarks")), el("span", { class: "st-note" }, t("retornos diários na mesma janela", "daily returns over the same window"))),
    el("table", { class: "grid lined st-mv" },
      el("thead", {}, el("tr", {}, el("th", {}, "Benchmark"), ...[t("Correlação", "Correlation"), "Beta", "R²", "Alpha", "p-value"].map((h) => el("th", { class: "n" }, h)))),
      el("tbody", {}, ...d.benchmarks.map((b: any) => b.error
        ? el("tr", {}, el("td", { title: b.id }, b.label), el("td", { class: "missing st-err", colspan: "5" }, t(`não disponível: ${b.error}`, `not available: ${b.error}`)))
        : el("tr", {}, el("td", { title: `${b.id} · n ${b.n}` }, b.label), el("td", { class: "n" }, n2(b.corr)), el("td", { class: "n" }, n2(b.beta)),
            el("td", { class: "n" }, n2(b.r2)), el("td", { class: `n ${cls(b.alpha)}` }, spct(b.alpha, 2)), el("td", { class: "n" }, n2(b.p_alpha)))))));

  const rl = d.rolling, dd = d.drawdown;
  const b0 = rl.bench?.[0];
  const ep = dd.episode;
  const volHead = el("div", { class: "st-ch" },
    el("span", { class: "muted" }, t(`${d.window} pregões, anualizada`, `${d.window}-session, annualized`)),
    el("span", { class: "st-chr" },
      b0 ? el("span", { class: "muted" }, `— ${b0.label} ${pc(lastVal(b0.vol), 1)} · ${n2(rl.current != null && lastVal(b0.vol) ? rl.current / lastVal(b0.vol)! : null, 1)}×`) : null,
      el("b", {}, pc(rl.current, 1))));
  const ddHead = el("div", { class: "st-ch" },
    el("span", { class: "muted" }, ep ? `${date(ep.peak)} → ${date(ep.trough)} · ${ep.recovered ? t(`recuperado ${date(ep.recovered)}`, `regained ${date(ep.recovered)}`) : t("não recuperado", "not regained")}` : t("sem queda no período", "no drawdown in the period")),
    el("b", { class: (dd.current ?? 0) < 0 ? "down" : "" }, pc(dd.current, 1)));
  const charts = el("section", { class: "st-blk st-charts" },
    el("div", { class: "st-bh" }, el("span", {}, t("Risco no tempo", "Risk over time"))),
    volHead, liveSvg(v, "st-plot", (s, w, h) => volPlot(s, w, h, rl)),
    ddHead, liveSvg(v, "st-plot", (s, w, h) => ddPlot(s, w, h, dd)));

  fill(v.body, el("div", { class: "st-page" }, head,
    el("div", { class: "st-grid" }, el("div", { class: "st-tables" }, risk, dist, bench), charts)));
  v.subtitle(d.name ?? d.id);
  v.setExport(() => ({ name: `${d.id}_STAT_${d.period}`, header: ["metric", "value"], rows: [
    ...Object.entries(r).map(([k, x]) => [k, x as number | null]),
    ["daily_mean", ds.mean], ["daily_sd", ds.sd], ["best_day", ds.best.value], ["best_day_date", ds.best.date], ["worst_day", ds.worst.value],
    ["worst_day_date", ds.worst.date], ["var95", ds.var95], ["skew", ds.skew], ["excess_kurtosis", ds.kurt], ["positive_days", ds.positive],
    ["rf", d.rf.used ? d.rf.id : d.rf.zero ? "0" : `none (${d.rf.note ?? ""})`],
    ...d.benchmarks.flatMap((b: any) => b.error ? [[`bench_${b.id}`, `n/a: ${b.error}`]]
      : [[`bench_${b.id}_corr`, b.corr], [`bench_${b.id}_beta`, b.beta], [`bench_${b.id}_r2`, b.r2], [`bench_${b.id}_alpha`, b.alpha], [`bench_${b.id}_p_alpha`, b.p_alpha]]),
  ] }));
  v.status({ source: d.source, event: d.last, base: t(`retornos diários · ${d.period} · ${rfTip}`, `daily returns · ${d.period} · ${rfTip}`),
             badge: d.source?.includes("FIXTURE") ? "fixture" : "fresh", badgeText: t("calculado", "computed") });
}

const cls = (x: N) => (x == null ? "" : x > 0 ? "up" : x < 0 ? "down" : "");
const lastVal = (xs: N[]) => { for (let i = xs.length - 1; i >= 0; i--) if (xs[i] != null) return xs[i] as number; return null; };

// ---------------------------------------------------------------- charts

function frame(s: SVGSVGElement, w: number, h: number, dates: string[], lo: number, hi: number, fmt: (x: number) => string, axis: string) {
  const L = 62, R = 12, T = 10, B = 22;
  const X = (i: number) => L + (i / Math.max(1, dates.length - 1)) * (w - L - R);
  const Y = (y: number) => T + (1 - (y - lo) / (hi - lo || 1)) * (h - T - B);
  for (const k of niceTicks(lo, hi, 4)) s.append(sv("line", { x1: L, x2: w - R, y1: Y(k), y2: Y(k), class: "rs-grid" }),
    sv("text", { x: L - 6, y: Y(k) + 3, "text-anchor": "end", class: "rs-ax" }, fmt(k)));
  for (const i of dateTicks(dates, Math.max(3, Math.min(8, Math.floor((w - L - R) / 90)))))
    s.append(sv("text", { x: X(i), y: h - 6, "text-anchor": i === 0 ? "start" : i === dates.length - 1 ? "end" : "middle", class: "rs-ax" }, date(dates[i])));
  s.append(sv("text", { x: 11, y: (T + h - B) / 2, "text-anchor": "middle", class: "rs-axl", transform: `rotate(-90 11 ${(T + h - B) / 2})` }, axis));
  return { X, Y, L, R, T, B };
}

function area(ys: N[], X: (i: number) => number, Y: (y: number) => number, base: number): string {
  let path = "", open = false, firstX = 0, lastX = 0;
  ys.forEach((y, i) => {
    if (y == null) { if (open) { path += `L${lastX.toFixed(1)},${Y(base).toFixed(1)}L${firstX.toFixed(1)},${Y(base).toFixed(1)}Z`; open = false; } return; }
    const x = X(i);
    if (!open) { path += `M${x.toFixed(1)},${Y(y).toFixed(1)}`; firstX = x; open = true; } else path += `L${x.toFixed(1)},${Y(y).toFixed(1)}`;
    lastX = x;
  });
  if (open) path += `L${lastX.toFixed(1)},${Y(base).toFixed(1)}L${firstX.toFixed(1)},${Y(base).toFixed(1)}Z`;
  return path;
}
const line = (ys: N[], X: (i: number) => number, Y: (y: number) => number) =>
  ys.map((y, i) => (y == null ? "" : `${X(i).toFixed(1)},${Y(y).toFixed(1)}`)).filter(Boolean).join(" ");

function volPlot(s: SVGSVGElement, w: number, h: number, rl: any) {
  const dates: string[] = rl.dates, vol: N[] = rl.vol;
  const b0 = rl.bench?.[0];
  const bmap = new Map<string, number | null>((b0?.dates ?? []).map((dt: string, i: number) => [dt, b0.vol[i]]));
  const bvol = dates.map((dt) => bmap.get(dt) ?? null);
  const all = [...vol, ...bvol].filter((x): x is number => x != null);
  if (!all.length) { s.append(sv("text", { x: w / 2, y: h / 2, "text-anchor": "middle", class: "rs-axl" }, t("sem dados suficientes", "not enough data"))); return; }
  const hi = Math.max(...all) * 1.15;
  const { X, Y, L, R } = frame(s, w, h, dates, 0, hi, (x) => pc(x, 0), t("Volatilidade", "Volatility"));
  s.append(sv("path", { d: area(vol, X, Y, 0), class: "st-vol-a" }), sv("polyline", { points: line(vol, X, Y), class: "st-vol-l" }));
  if (b0) s.append(sv("polyline", { points: line(bvol, X, Y), class: "st-bench-l" }));
  if (rl.peak) {
    const i = dates.indexOf(rl.peak.date);
    if (i >= 0) {
      s.append(sv("line", { x1: L, x2: w - R, y1: Y(rl.peak.value), y2: Y(rl.peak.value), class: "st-mark-l" }),
        sv("circle", { cx: X(i), cy: Y(rl.peak.value), r: 3.5, class: "st-mark-d" }),
        sv("text", { x: X(i) + (X(i) > w - 120 ? -7 : 7), y: Y(rl.peak.value) - 6, "text-anchor": X(i) > w - 120 ? "end" : "start", class: "st-mark-t" },
          pc(rl.peak.value, 2)));
    }
  }
}

function ddPlot(s: SVGSVGElement, w: number, h: number, dd: any) {
  const dates: string[] = dd.dates, ys: number[] = dd.dd;
  const lo = Math.min(-0.01, ...ys) * 1.15;
  const { X, Y, L, R, T, B } = frame(s, w, h, dates, lo, 0, (x) => pc(x, 0), "Drawdown");
  const ep = dd.episode;
  if (ep) {
    const a = dates.indexOf(ep.peak), b = ep.recovered ? dates.indexOf(ep.recovered) : dates.length - 1;
    if (a >= 0 && b >= a) s.append(sv("rect", { x: X(a), y: T, width: Math.max(1, X(b) - X(a)), height: h - T - B, class: "st-ep" }));
  }
  s.append(sv("path", { d: area(ys, X, Y, 0), class: "st-dd-a" }), sv("polyline", { points: line(ys, X, Y), class: "st-dd-l" }));
  const tr = dd.trough;
  const i = dates.indexOf(tr.date);
  if (i >= 0 && tr.value < 0) {
    s.append(sv("line", { x1: L, x2: w - R, y1: Y(tr.value), y2: Y(tr.value), class: "st-mark-l" }),
      sv("circle", { cx: X(i), cy: Y(tr.value), r: 3.5, class: "st-mark-d" }),
      sv("text", { x: X(i) + (X(i) > w - 120 ? -7 : 7), y: Y(tr.value) + 14, "text-anchor": X(i) > w - 120 ? "end" : "start", class: "st-mark-t" },
        spct(tr.value, 2)));
  }
}
