// RBT: rule back-test of one security (worker rulebt.py). Rules: moving-average cross, price vs moving average, n-month
// momentum (vs 0 or vs the CDI), HMM regime filter (long only in Alta/Lateral), vol-target sizing (EWMA or GARCH), AND-
// combined; long-only or long/short; signal at the close of t, execution at the open (or close) of t+1; costs and
// slippage in bps. Shows equity (strategy, buy & hold, CDI; out-of-sample shaded), drawdown, exposure, the metrics
// table in × out of sample, Monte Carlo (block bootstrap) percentiles and histograms, walk-forward and the trades.
// Layout and tokens follow BTST (quant.ts) and GARCH (vol.ts); every colour comes from the theme's CSS variables.
import { AreaSeries, LineSeries, createSeriesMarkers, type IChartApi, type SeriesMarker, type Time } from "lightweight-charts";
import { ApiError, api, post, qs } from "../api";
import { register } from "../command";
import { date, dateTime, num, pct, signClass, t } from "../format";
import { settings } from "../state";
import type { View } from "../types";
import { downloadCsv, el, emptyState, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { pageTabs } from "../screen";
import { cssVar, makeChart } from "./charts";
import { themedChart, tokenSeries } from "./seriespaint";
import "./rulebt.css";

const NS = "http://www.w3.org/2000/svg";
const PERIODS = ["3Y", "5Y", "10Y", "15Y", "20Y"];
const FLAGS = ["REGM", "MOMCDI", "GARCH", "LS", "CLOSE", "ZERO", "FULL", "WF", "NOMC", "BH"];
const KV = /^(MA|PMA|MOM|K|VT|CAP|BAND|COST|SLIP|BORROW|SPLIT|BLOCK)=(.+)$/;
const signed = (x: number | null | undefined, d = 1) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const n2 = (x: number | null | undefined) => (x == null ? "—" : num(x, 2));
const pctFmt = { type: "custom" as const, formatter: (x: number) => `${num(x, 1)}%`, minMove: 0.01 };
const gap = () => el("span", { class: "rb-gap" });
const isoOf = (tm: Time | undefined): string | undefined => {
  if (tm == null) return undefined;
  if (typeof tm === "string") return tm;
  if (typeof tm === "number") return new Date(tm * 1000).toISOString().slice(0, 10);
  return `${tm.year}-${String(tm.month).padStart(2, "0")}-${String(tm.day).padStart(2, "0")}`;
};

/** Options parsed from the tails (and written back to them on every change). */
interface Opts {
  period: string; ma?: string; pma?: string; mom?: string; momcdi: boolean; regm: boolean; k?: string;
  vt?: string; garch: boolean; cap?: string; band?: string; ls: boolean; close: boolean; cost?: string; slip?: string;
  borrow?: string; zero: boolean; full: boolean; split?: string; wf: boolean; nomc: boolean; block?: string; bh: boolean;
}

function parseTails(tails: string[]): Opts {
  const o: Opts = { period: tails.find((x) => PERIODS.includes(x)) ?? "10Y", momcdi: tails.includes("MOMCDI"), regm: tails.includes("REGM"),
    garch: tails.includes("GARCH"), ls: tails.includes("LS"), close: tails.includes("CLOSE"), zero: tails.includes("ZERO"),
    full: tails.includes("FULL"), wf: tails.includes("WF"), nomc: tails.includes("NOMC"), bh: tails.includes("BH") };
  for (const x of tails) {
    const m = x.match(KV);
    if (m) (o as any)[m[1].toLowerCase()] = m[2];
  }
  // no rule at all → the classic 50/200 cross (BH = explicitly no rule: buy & hold with costs)
  if (!o.bh && !o.ma && !o.pma && !o.mom && !o.regm && !o.vt) o.ma = "50/200";
  return o;
}

function toTails(o: Opts): string[] {
  const out: string[] = [];
  if (o.period !== "10Y") out.push(o.period);
  const kv: [keyof Opts, string][] = [["ma", "MA"], ["pma", "PMA"], ["mom", "MOM"], ["k", "K"], ["vt", "VT"], ["cap", "CAP"], ["band", "BAND"],
    ["cost", "COST"], ["slip", "SLIP"], ["borrow", "BORROW"], ["split", "SPLIT"], ["block", "BLOCK"]];
  for (const [key, tok] of kv) if (o[key]) out.push(`${tok}=${o[key]}`);
  const fl: [keyof Opts, string][] = [["momcdi", "MOMCDI"], ["regm", "REGM"], ["garch", "GARCH"], ["ls", "LS"], ["close", "CLOSE"], ["zero", "ZERO"],
    ["full", "FULL"], ["wf", "WF"], ["nomc", "NOMC"], ["bh", "BH"]];
  for (const [key, tok] of fl) if (o[key]) out.push(tok);
  return out;
}

register({
  name: "RBT",
  aliases: ["RULEBT"],
  title: ["Back-test de regras (por ativo)", "Rule back-test (per security)"],
  needsSecurity: true,
  tails: [...PERIODS, ...FLAGS],
  usage: "<TICKER> RBT [3Y|5Y|10Y|15Y|20Y] [MA=50/200] [PMA=200] [MOM=12 [MOMCDI]] [REGM [K=4]] [VT=15 [GARCH] [CAP=1] [BAND=0.1]] [LS] [CLOSE] [COST=5] [SLIP=5] [BORROW=0] [ZERO] [FULL] [SPLIT=70|AAAA-MM-DD] [WF] [NOMC] [BH]",
  help: [
    "Back-test de regras sobre um ativo, com preços diários ajustados por proventos (o mesmo caminho do CHART). Regras, combinadas por E (todas precisam concordar): cruzamento de médias MA=rápida/lenta (comprado quando MM rápida > MM lenta), preço acima da média PMA=n, momento MOM=n meses (retorno de n meses > 0, ou > CDI do mesmo período com MOMCDI), filtro de regime REGM (HMM gaussiano do REGM com K estados: comprado só em Alta/Lateral, pelo estado FILTRADO no dia — nunca o suavizado nem o Viterbi, que usam o futuro). Vol-alvo VT=x% a.a.: exposição = x ÷ σ prevista (EWMA λ = 0,94, ou GARCH(1,1) com GARCH), teto CAP (padrão 1 = sem alavancagem), reajustada só quando o alvo se afasta mais que BAND (padrão 0,10) da última posição. Sem regra: MM 50/200; BH = sempre comprado (compra e mantém com custos). LS = vendido quando todas as regras indicam queda (garantia rende CDI; aluguel BORROW=% a.a., padrão 0 — informe). Sem olhar o futuro: o sinal usa o fechamento do pregão t e é executado na abertura de t+1 (padrão) ou no fechamento de t+1 (CLOSE). Custos COST (padrão 5 bps) + derrapagem SLIP (padrão 5 bps) sobre o valor negociado. Caixa rende CDI (BCB SGS 12; ZERO = sem remuneração). HMM e GARCH reajustados no início e a cada ano só com o passado (padrão); FULL = um ajuste na amostra inteira (parâmetros dentro da amostra). Métricas: CAGR, volatilidade, Sharpe e Sortino (excesso sobre o CDI), queda máxima, Calmar, exposição, operações, taxa de acerto, contra compra e mantém e CDI; dentro × fora da amostra (SPLIT=% das sessões, padrão 70, ou data); walk-forward anual opcional (WF: parâmetros das médias/momento reescolhidos a cada ano pelo Sharpe passado); Monte Carlo por bootstrap em blocos de 21 pregões dos retornos diários da estratégia (500 trajetórias, semente fixa; NOMC desliga) com percentis de CAGR e queda máxima e probabilidade de perda. Sem impostos.",
    "Rule back-test on one security, on daily dividend-adjusted prices (the CHART path). Rules, combined with AND (all must agree): moving-average cross MA=fast/slow (long when the fast SMA > the slow SMA), price above its average PMA=n, momentum MOM=n months (n-month return > 0, or > the CDI over the same window with MOMCDI), regime filter REGM (REGM's Gaussian HMM with K states: long only in Bull/Sideways, from the FILTERED state of the day — never the smoothed one nor Viterbi, which use the future). Vol target VT=x% p.a.: exposure = x ÷ forecast σ (EWMA λ = 0.94, or GARCH(1,1) with GARCH), cap CAP (default 1 = no leverage), re-sized only when the target moves more than BAND (default 0.10) from the last position. No rule: SMA 50/200; BH = always long (buy & hold with costs). LS = short when every rule points down (collateral earns the CDI; lending fee BORROW=% p.a., default 0 — set it). No look-ahead: the signal uses the close of session t and is executed at the open of t+1 (default) or the close of t+1 (CLOSE). Costs COST (default 5 bps) + slippage SLIP (default 5 bps) on the traded notional. Cash earns the CDI (BCB SGS 12; ZERO = nothing). HMM and GARCH are refitted at the start and every year on past data only (default); FULL = one fit on the whole sample (in-sample parameters). Metrics: CAGR, volatility, Sharpe and Sortino (excess over CDI), max drawdown, Calmar, exposure, trades, win rate, against buy & hold and the CDI; in × out of sample (SPLIT=% of sessions, default 70, or a date); optional yearly walk-forward (WF: the average/momentum parameters re-chosen each year by past Sharpe); Monte Carlo by 21-session block bootstrap of the strategy's daily returns (500 paths, fixed seed; NOMC turns it off) with CAGR and max-drawdown percentiles and the probability of a loss. No taxes.",
  ],
  async render(v) {
    const tk = v.ctx.security!;
    const o = parseTails(v.ctx.tails);
    const go = (patch: Partial<Opts>) => v.retail(toTails({ ...o, ...patch }));
    v.tool.replaceChildren(...toolbar(o, go));
    loading(v, t("preços, CDI e simulação (HMM/GARCH reajustados por ano: primeira vez até ~30 s)",
                 "prices, CDI and simulation (yearly HMM/GARCH refits: first run up to ~30 s)"));
    try {
      const [fast, slow] = (o.ma ?? "").split(/[/\-x:]/);
      const d = await api(`/api/rbt/${encodeURIComponent(tk)}?${qs({
        years: parseInt(o.period), ma: o.ma ? `${fast},${slow}` : undefined, pma: o.pma, mom: o.mom, momref: o.momcdi ? "CDI" : undefined,
        regm: o.regm ? 1 : undefined, k: o.k, vt: o.vt, vol: o.garch ? "GARCH" : undefined, cap: o.cap, band: o.band,
        side: o.ls ? "LS" : undefined, exec: o.close ? "CLOSE" : undefined, cost: o.cost, slip: o.slip, borrow: o.borrow,
        cash: o.zero ? "ZERO" : undefined, fit: o.full ? "FULL" : undefined, split: o.split, wf: o.wf ? 1 : undefined,
        mc: o.nomc ? 0 : undefined, block: o.block })}`, { signal: v.signal });
      if (!d.dates?.length) return emptyState(v, "Sem histórico de preços", "No price history");
      draw(v, d);
    } catch (e) {
      showError(v, e);
    }
  },
});

// ------------------------------------------------------------------ toolbar (rule builder)

function toolbar(o: Opts, go: (p: Partial<Opts>) => void): (Node | string)[] {
  const inp = (val: string | undefined, ph: string, title: string, on: (x: string | undefined) => void, cls = "rb-num") => {
    const e = el("input", { class: `field sm ${cls}`, value: val ?? "", placeholder: ph, title }) as HTMLInputElement;
    const fire = () => { const x = e.value.trim().replace(",", "."); if (x !== (val ?? "")) on(x || undefined); };
    e.addEventListener("keydown", (ev) => { if (ev.key === "Enter") fire(); });
    e.addEventListener("change", fire);
    return e;
  };
  // label and box stay together when the toolbar wraps in a narrow panel
  const pair = (label: string, box: HTMLElement) => el("span", { class: "rb-pair" }, el("span", { class: "rb-lbl" }, label), box);
  const tog = (on: boolean, label: string, title: string, click: () => void) =>
    el("button", { class: `chip ${on ? "on" : ""}`, title, onclick: click }, label);
  const [fast, slow] = (o.ma ?? "").split(/[/\-x:]/);
  const maOn = !!o.ma, pmaOn = !!o.pma, momOn = !!o.mom, vtOn = !!o.vt;
  return [
    ...PERIODS.map((p) => tog(p === o.period, p, t("Período do teste", "Test period"), () => go({ period: p }))),
    gap(),
    tog(maOn, "MM", t("Cruzamento de médias: comprado quando a média rápida está acima da lenta", "MA cross: long when the fast average is above the slow one"),
      () => go({ ma: maOn ? undefined : "50/200", bh: false })),
    maOn ? inp(fast, "50", t("Média rápida (pregões)", "Fast average (sessions)"), (x) => go({ ma: `${x ?? 50}/${slow}` })) : null,
    maOn ? inp(slow, "200", t("Média lenta (pregões)", "Slow average (sessions)"), (x) => go({ ma: `${fast}/${x ?? 200}` })) : null,
    tog(pmaOn, "P>MM", t("Preço acima da média de n pregões", "Price above its n-session average"), () => go({ pma: pmaOn ? undefined : "200", bh: false })),
    pmaOn ? inp(o.pma, "200", t("Pregões da média", "Average length (sessions)"), (x) => go({ pma: x ?? "200" })) : null,
    tog(momOn, "MOM", t("Momento: retorno de n meses acima de zero (ou do CDI)", "Momentum: n-month return above zero (or the CDI)"), () => go({ mom: momOn ? undefined : "12", bh: false })),
    momOn ? inp(o.mom, "12", t("Meses", "Months"), (x) => go({ mom: x ?? "12" })) : null,
    momOn ? tog(o.momcdi, "> CDI", t("Comparar com o CDI do mesmo período (momento absoluto)", "Compare with the CDI over the same window (absolute momentum)"), () => go({ momcdi: !o.momcdi })) : null,
    tog(o.regm, "REGM", t("Filtro de regime HMM: comprado só em Alta/Lateral", "HMM regime filter: long only in Bull/Sideways"), () => go({ regm: !o.regm, bh: false })),
    o.regm ? el("select", { class: "dark-select rb-sel", title: t("Estados do HMM", "HMM states"), onchange: (e: Event) => go({ k: (e.target as HTMLSelectElement).value }) },
      ...["2", "3", "4", "5"].map((k) => el("option", { value: k, selected: k === (o.k ?? "4") }, `K${k}`))) : null,
    tog(vtOn, t("Vol-alvo", "Vol target"), t("Tamanho da posição = vol-alvo ÷ vol prevista", "Position size = target vol ÷ forecast vol"), () => go({ vt: vtOn ? undefined : "15", bh: false })),
    vtOn ? inp(o.vt, "15", t("Vol-alvo, % a.a.", "Target vol, % p.a."), (x) => go({ vt: x ?? "15" })) : null,
    vtOn ? el("select", { class: "dark-select rb-sel", title: t("Previsão de vol", "Vol forecast"), onchange: (e: Event) => go({ garch: (e.target as HTMLSelectElement).value === "GARCH" }) },
      el("option", { value: "EWMA", selected: !o.garch }, "EWMA"), el("option", { value: "GARCH", selected: o.garch }, "GARCH")) : null,
    vtOn ? inp(o.cap, "1", t("Teto de exposição (1 = sem alavancagem)", "Exposure cap (1 = no leverage)"), (x) => go({ cap: x })) : null,
    tog(o.bh, "B&H", t("Sem regra: sempre comprado (compra e mantém com custos)", "No rule: always long (buy & hold with costs)"),
      () => go(o.bh ? { bh: false } : { bh: true, ma: undefined, pma: undefined, mom: undefined, regm: false, vt: undefined })),
    gap(),
    tog(!o.ls, t("Comprado", "Long"), t("Só compra", "Long only"), () => go({ ls: false })),
    tog(o.ls, "L/S", t("Comprado e vendido", "Long/short"), () => go({ ls: true })),
    el("select", { class: "dark-select rb-sel", title: t("Execução do sinal do fechamento de t", "Execution of the signal from the close of t"),
      onchange: (e: Event) => go({ close: (e.target as HTMLSelectElement).value === "CLOSE" }) },
      el("option", { value: "OPEN", selected: !o.close }, t("abertura t+1", "open t+1")),
      el("option", { value: "CLOSE", selected: o.close }, t("fechamento t+1", "close t+1"))),
    pair("bps", inp(o.cost, "5", t("Custo por operação, bps do valor negociado", "Cost per trade, bps of traded value"), (x) => go({ cost: x }))),
    pair(t("derr.", "slip"), inp(o.slip, "5", t("Derrapagem, bps do valor negociado", "Slippage, bps of traded value"), (x) => go({ slip: x }))),
    o.ls ? pair(t("aluguel", "borrow"), inp(o.borrow, "0", t("Taxa de aluguel, % a.a. sobre o valor vendido", "Lending fee, % p.a. on the shorted value"), (x) => go({ borrow: x }))) : null,
    gap(),
    el("select", { class: "dark-select rb-sel", title: t("Ajuste do HMM/GARCH", "HMM/GARCH fit"), onchange: (e: Event) => go({ full: (e.target as HTMLSelectElement).value === "FULL" }) },
      el("option", { value: "EXP", selected: !o.full }, t("ajuste anual (passado)", "yearly refit (past)")),
      el("option", { value: "FULL", selected: o.full }, t("ajuste amostra inteira", "full-sample fit"))),
    pair(t("divisão", "split"),
      inp(o.split, "70", t("Início do fora da amostra: % das sessões ou data AAAA-MM-DD", "Out-of-sample start: % of sessions or a YYYY-MM-DD date"), (x) => go({ split: x }), "rb-num rb-wide")),
    tog(o.wf, "WF", t("Walk-forward anual: parâmetros reescolhidos a cada ano pelo Sharpe passado", "Yearly walk-forward: parameters re-chosen each year by past Sharpe"), () => go({ wf: !o.wf })),
    tog(!o.nomc, "MC", t("Monte Carlo (bootstrap em blocos, 500 trajetórias)", "Monte Carlo (block bootstrap, 500 paths)"), () => go({ nomc: !o.nomc })),
  ].filter((x): x is HTMLElement => x !== null);
}

// ------------------------------------------------------------------ charts

interface Line { name: string; short?: string; /** a design token ("--accent"), re-read when the theme changes */ color: string; values: (number | null)[]; width?: number; style?: number }

function lines(v: View, height: number, dates: string[], series: Line[], opts: { oosFrom?: string; markers?: SeriesMarker<Time>[]; step?: boolean; pctAxis?: boolean } = {}) {
  const box = el("div", { class: "chart-box" });
  const base = series.map((s) => s.name);
  const legend = el("div", { class: "chart-legend" }, ...series.flatMap((s, i) => [el("span", { style: { color: `var(${s.color})` } }, `■ ${base[i]}`), "   "]));
  const area = el("div", { class: "rb-chart", style: { height: `${height}px` } }, el("div", { class: "chart-wrap" }, legend, box));
  const draw = (): IChartApi => {
    const chart = themedChart(v, makeChart(v, box));
    if (opts.oosFrom) {
      // out-of-sample span shaded on a hidden 0–1 scale (stepped area: 1 from the split on)
      const tint = cssVar("--bg-hover") || cssVar("--border");
      chart.addSeries(AreaSeries, { priceScaleId: "oos", lineVisible: false, lineWidth: 1, lineType: 1, topColor: tint, bottomColor: tint,
        lineColor: "transparent", crosshairMarkerVisible: false, lastValueVisible: false, priceLineVisible: false,
        autoscaleInfoProvider: () => ({ priceRange: { minValue: 0, maxValue: 1 } }) })
        .setData(dates.map((d) => ({ time: d as Time, value: d >= opts.oosFrom! ? 1 : 0 })));
      chart.priceScale("oos").applyOptions({ visible: false, scaleMargins: { top: 0, bottom: 0 } });
    }
    const made = series.map((s) => {
      const ser = tokenSeries(v, chart.addSeries(LineSeries, { color: cssVar(s.color), lineWidth: (s.width ?? 2) as any, lineStyle: s.style ?? 0, lineType: opts.step ? 1 : 0,
        priceLineVisible: false, priceFormat: opts.pctAxis === false ? { type: "price", precision: 2, minMove: 0.01 } : pctFmt }), s.color);
      ser.setData(dates.flatMap((d, i) => (s.values[i] == null ? [] : [{ time: d as Time, value: s.values[i]! * (opts.pctAxis === false ? 1 : 100) }])));
      return ser;
    });
    if (opts.markers?.length && made[0]) createSeriesMarkers(made[0], opts.markers);
    chart.timeScale().fitContent();
    chart.subscribeCrosshairMove((p) => {
      const tm = isoOf(p.time);
      if (!tm) { legend.replaceChildren(...series.flatMap((s, i) => [el("span", { style: { color: `var(${s.color})` } }, `■ ${base[i]}`), "   "])); return; }
      legend.replaceChildren(`${date(tm)}  `, ...series.flatMap((s, i) => {
        const val = (p.seriesData.get(made[i]) as any)?.value;
        return [el("span", { style: { color: `var(${s.color})` } }, `■ ${s.short ?? s.name.split(" ")[0]} ${val == null ? "—" : opts.pctAxis === false ? num(val, 2) : `${num(val, 1)}%`}`), "   "];
      }));
    });
    return chart;
  };
  return { area, draw };
}

function histogram(h: { edges: number[]; counts: number[] }, actual: number | null, label: string, fmt: (x: number) => string): SVGSVGElement {
  const W = 320, H = 110, L = 6, R = 6, T = 14, B = 18;
  const svg = document.createElementNS(NS, "svg") as SVGSVGElement;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("class", "rb-hist");
  const add = (tag: string, attrs: Record<string, string | number>, text?: string) => {
    const e = document.createElementNS(NS, tag);
    for (const [k, val] of Object.entries(attrs)) e.setAttribute(k, String(val));
    if (text != null) e.textContent = text;
    svg.append(e);
    return e;
  };
  const lo = h.edges[0], hi = h.edges[h.edges.length - 1];
  const X = (x: number) => L + ((x - lo) / (hi - lo || 1)) * (W - L - R);
  const mx = Math.max(1, ...h.counts);
  const bw = (W - L - R) / h.counts.length;
  h.counts.forEach((c, i) => {
    const bh = (c / mx) * (H - T - B);
    add("rect", { x: L + i * bw + 0.5, y: H - B - bh, width: Math.max(bw - 1, 1), height: bh, class: "rb-hbar" })
      .append(Object.assign(document.createElementNS(NS, "title"), { textContent: `${fmt(h.edges[i])} – ${fmt(h.edges[i + 1])}: ${c}` }));
  });
  add("line", { x1: L, x2: W - R, y1: H - B, y2: H - B, class: "rb-hax" });
  add("text", { x: L, y: H - 5, class: "rb-htick" }, fmt(lo));
  add("text", { x: W - R, y: H - 5, class: "rb-htick", "text-anchor": "end" }, fmt(hi));
  if (lo <= 0 && hi >= 0) {
    add("line", { x1: X(0), x2: X(0), y1: T, y2: H - B, class: "rb-hzero" });
  }
  if (actual != null && actual >= lo && actual <= hi) {
    add("line", { x1: X(actual), x2: X(actual), y1: T - 4, y2: H - B, class: "rb-hact" });
    add("text", { x: Math.min(Math.max(X(actual), 40), W - 40), y: T - 6, class: "rb-hact-t", "text-anchor": "middle" }, `${t("real", "actual")} ${fmt(actual)}`);
  }
  add("text", { x: L, y: 10, class: "rb-hlab" }, label);
  return svg;
}

// ------------------------------------------------------------------ body

const paramText = (p: any) => [
  p.ma ? `MM ${p.ma[0]}/${p.ma[1]}` : "", p.pma ? `P>MM${p.pma}` : "", p.mom ? `MOM ${p.mom}m` : "",
].filter(Boolean).join(" · ");

function draw(v: View, d: any) {
  const m = d.metrics.strategy, mb = d.metrics.bh, mc = d.metrics.cdi;
  const sp = d.split;
  const colS = "--accent", colB = "--series-2", colC = "--series-7", colW = "--series-4", colD = "--down";
  const ruleText = d.rules.map((r: any) => t(r.pt, r.en)).join(" · ");
  const kpi = (label: string, val: string, sub: string, cls = "", title?: string) =>
    el("div", { class: "kpi rb-kpi", title }, el("div", { class: "kpi-l" }, label), el("div", { class: `kpi-v rb-kv ${cls}` }, val), el("div", { class: "kpi-f" }, sub));

  // ---- KPIs
  const kpis = el("div", { class: "kpis rb-kpis" },
    kpi("CAGR", signed(m.cagr), `${t("C&M", "B&H")} ${signed(mb.cagr)} · CDI ${signed(mc?.cagr)}`, signClass(m.cagr),
      t(`Retorno total ${signed(m.total)} (compra e mantém ${signed(mb.total)})`, `Total return ${signed(m.total)} (buy & hold ${signed(mb.total)})`)),
    kpi(t("Vol. anual", "Ann. vol"), pct(m.vol, 1), `${t("C&M", "B&H")} ${pct(mb.vol, 1)}`),
    kpi("Sharpe", n2(m.sharpe), `${t("C&M", "B&H")} ${n2(mb.sharpe)}`, "", t("Excesso médio diário sobre o CDI × 252 ÷ vol.", "Mean daily excess over CDI × 252 ÷ vol")),
    kpi("Sortino", n2(m.sortino), `${t("C&M", "B&H")} ${n2(mb.sortino)}`, "", t("Mesmo numerador ÷ desvio dos excessos negativos", "Same numerator ÷ downside deviation of the excess")),
    kpi(t("Queda máx.", "Max DD"), pct(m.max_drawdown, 1), `${t("C&M", "B&H")} ${pct(mb.max_drawdown, 1)}`, "down"),
    kpi("Calmar", n2(m.calmar), `${t("C&M", "B&H")} ${n2(mb.calmar)}`, "", t("CAGR ÷ |queda máxima|", "CAGR ÷ |max drawdown|")),
    kpi(t("Exposição", "Exposure"), pct(m.exposure, 0), `${t("no mercado", "in market")} ${pct(m.time_in_market, 0)}`, "",
      t(`Média de |exposição|; comprado ${pct(m.long_share, 0)} · vendido ${pct(m.short_share, 0)} do tempo`, `Mean |exposure|; long ${pct(m.long_share, 0)} · short ${pct(m.short_share, 0)} of the time`)),
    kpi(t("Operações", "Trades"), num(m.trades, 0), `${t("acerto", "win")} ${m.win_rate == null ? "—" : pct(m.win_rate, 0)}`, "",
      t(`Média por operação ${signed(m.avg_trade)} · ${m.avg_sessions == null ? "—" : num(m.avg_sessions, 0)} pregões`, `Average per trade ${signed(m.avg_trade)} · ${m.avg_sessions == null ? "—" : num(m.avg_sessions, 0)} sessions`)),
    kpi(t("Custos", "Costs"), pct(m.costs, 2), `${t("giro", "turnover")} ${m.turnover_ann == null ? "—" : `${num(m.turnover_ann, 1)}×`} ${t("a.a.", "p.a.")}`, "",
      t("Soma dos custos pagos (% do patrimônio em cada execução) · giro = valor negociado ÷ patrimônio por ano", "Sum of costs paid (% of equity at each execution) · turnover = traded value ÷ equity per year")));

  // ---- charts
  const wf = d.walk_forward?.dates?.length ? d.walk_forward : null;
  const wfVals: (number | null)[] = wf ? (() => {
    const i0 = d.dates.indexOf(wf.dates[0]);
    const base = d.equity[i0];
    return d.dates.map((_: string, i: number) => (i < i0 ? null : (wf.equity[i - i0] * base) - 1));
  })() : [];
  const markers: SeriesMarker<Time>[] = d.trades.length <= 250 ? d.trades.flatMap((tr: any) => [
    { time: tr.entry as Time, position: tr.side > 0 ? "belowBar" : "aboveBar", shape: tr.side > 0 ? "arrowUp" : "arrowDown", color: tr.side > 0 ? cssVar("--up") : cssVar(colD), size: 0.6 },
    ...(tr.open ? [] : [{ time: tr.exit as Time, position: "inBar", shape: "circle", color: cssVar("--text-muted"), size: 0.4 } as SeriesMarker<Time>]),
  ] as SeriesMarker<Time>[]) : [];
  const eq = lines(v, 300, d.dates, [
    { name: `${t("Estratégia", "Strategy")} ${signed(m.total)}`, short: t("Estratégia", "Strategy"), color: colS, values: d.equity.map((x: number) => x - 1) },
    { name: `${t("Compra e mantém", "Buy & hold")} ${signed(mb.total)}`, short: t("C&M", "B&H"), color: colB, values: d.bh.map((x: number) => x - 1), width: 1 },
    ...(d.cdi ? [{ name: `CDI ${signed(mc?.total)}`, color: colC, values: d.cdi.map((x: number) => x - 1), width: 1, style: 2 }] : []),
    ...(wf ? [{ name: `Walk-forward ${signed(wf.metrics?.total)}`, color: colW, values: wfVals, width: 1 }] : []),
  ], { oosFrom: sp?.date, markers });
  const ddc = lines(v, 130, d.dates, [
    { name: t("Drawdown estratégia", "Strategy drawdown"), short: t("Estratégia", "Strategy"), color: colD, values: d.drawdown, width: 1 },
    { name: t("Drawdown C&M", "B&H drawdown"), short: t("C&M", "B&H"), color: colB, values: d.drawdown_bh, width: 1, style: 2 },
  ], { oosFrom: sp?.date });
  const exc = lines(v, 90, d.dates, [{ name: t("Exposição (fração do patrimônio)", "Exposure (fraction of equity)"), short: t("Exposição", "Exposure"), color: colS, values: d.exposure, width: 1 }],
    { step: true, pctAxis: false });

  // ---- metrics table: full period, in sample, out of sample
  const MROWS: [string, string, (x: any) => string, string?][] = [
    ["cagr", "CAGR", (x) => signed(x)],
    ["total", t("Retorno total", "Total return"), (x) => signed(x)],
    ["vol", t("Vol. anual", "Ann. vol"), (x) => pct(x, 1)],
    ["sharpe", "Sharpe", n2],
    ["sortino", "Sortino", n2],
    ["max_drawdown", t("Queda máxima", "Max drawdown"), (x) => pct(x, 1), "down"],
    ["calmar", "Calmar", n2],
  ];
  const cell = (mm: any, key: string) => (mm ? mm[key] : null);
  const mrows = MROWS.map(([key, label, f, cls]) => ({
    label, key, f, cls,
    s: cell(m, key), b: cell(mb, key), c: cell(mc, key),
    si: cell(sp?.is?.strategy, key), so: cell(sp?.oos?.strategy, key), bi: cell(sp?.is?.bh, key), bo: cell(sp?.oos?.bh, key),
  }));
  const mcol = (k: string, label: string, title?: string): Col<any> => ({ key: k, label, num: true, headTitle: title,
    fmt: (x, r) => (x == null ? "—" : r.f(x)), cls: (x, r) => (r.cls === "down" ? "" : r.key === "cagr" || r.key === "total" ? signClass(x) : "") });
  const mcols: Col<any>[] = [
    { key: "label", label: "" },
    mcol("s", t("Estratégia", "Strategy")), mcol("b", t("Compra e mantém", "Buy & hold"), t("Sem custos; proventos reinvestidos (preço ajustado)", "No costs; proceeds reinvested (adjusted price)")), mcol("c", "CDI"),
    ...(sp ? [mcol("si", t("Estrat. dentro", "Strat. in")), mcol("so", t("Estrat. fora", "Strat. out")), mcol("bi", t("C&M dentro", "B&H in")), mcol("bo", t("C&M fora", "B&H out"))] : []),
  ];

  // ---- Monte Carlo
  const mcd = d.monte_carlo;
  const mcBlock = mcd ? el("div", { class: "rb-card rb-mc" },
    el("h4", {}, t(`Monte Carlo · bootstrap em blocos de ${mcd.block} pregões · ${mcd.n} trajetórias · semente ${mcd.seed}`,
                   `Monte Carlo · ${mcd.block}-session block bootstrap · ${mcd.n} paths · seed ${mcd.seed}`)),
    el("div", { class: "rb-mc-grid" },
      el("table", { class: "rb-tbl" },
        el("thead", {}, el("tr", {}, el("th", {}, ""), ...["p5", "p25", "p50", "p75", "p95"].map((p) => el("th", {}, p.toUpperCase())))),
        el("tbody", {},
          el("tr", {}, el("td", {}, "CAGR"), ...["p5", "p25", "p50", "p75", "p95"].map((p) => el("td", { class: `num ${signClass(mcd.cagr[p])}` }, signed(mcd.cagr[p])))),
          el("tr", {}, el("td", {}, t("Queda máx.", "Max DD")), ...["p5", "p25", "p50", "p75", "p95"].map((p) => el("td", { class: "num" }, pct(mcd.max_drawdown[p], 1)))))),
      el("div", { class: "rb-mc-p" },
        el("div", {}, el("span", {}, t("P(perda no período)", "P(loss over the period)")), el("b", {}, pct(mcd.prob_loss, 1))),
        el("div", {}, el("span", {}, t("P(CAGR < CDI)", "P(CAGR < CDI)")), el("b", {}, mcd.prob_below_cdi == null ? "—" : pct(mcd.prob_below_cdi, 1))),
        el("div", {}, el("span", {}, t("CAGR real", "Actual CAGR")), el("b", { class: signClass(m.cagr) }, signed(m.cagr))))),
    el("div", { class: "rb-hists" },
      histogram(mcd.hist_cagr, mcd.actual.cagr, t("Distribuição do CAGR", "CAGR distribution"), (x) => signed(x, 0)),
      histogram(mcd.hist_mdd, mcd.actual.max_drawdown, t("Distribuição da queda máxima", "Max drawdown distribution"), (x) => pct(x, 0))),
    el("div", { class: "rb-note" }, t("Reamostra os retornos diários da própria estratégia em blocos (preserva a autocorrelação curta): mede a sorte da sequência, não o risco de o modelo deixar de funcionar.",
                                      "Resamples the strategy's own daily returns in blocks (keeps short autocorrelation): it measures the luck of the sequence, not the risk of the model ceasing to work."))) : null;

  // ---- walk-forward
  const wfBlock = d.walk_forward ? (d.walk_forward.years?.length ? [
    el("div", { class: "sect" }, t(`Walk-forward anual (âncora no início; grade de ${d.walk_forward.grid} combinações; fora da amostra desde ${date(d.walk_forward.start)})`,
                                   `Yearly walk-forward (anchored; grid of ${d.walk_forward.grid} combinations; out of sample since ${date(d.walk_forward.start)})`)),
    el("div", { class: "rb-wfk" },
      ...[["Walk-forward", d.walk_forward.metrics], [t("Parâmetros fixos", "Fixed parameters"), d.walk_forward.fixed_metrics], [t("Compra e mantém", "Buy & hold"), d.walk_forward.bh_metrics]]
        .map(([lab, mm]: any) => el("span", { class: "covchip" }, `${lab} `, el("b", {}, `${signed(mm?.cagr)} · SR ${n2(mm?.sharpe)} · DD ${pct(mm?.max_drawdown, 0)}`)))),
    table([...d.walk_forward.years].reverse(), [
      { key: "year", label: t("Ano", "Year") },
      { key: "params", label: t("Parâmetros escolhidos", "Chosen parameters"), fmt: (x) => paramText(x), raw: (r) => paramText(r.params) },
      { key: "is_sharpe", label: t("Sharpe até o ano anterior", "Sharpe to prior year"), num: true, fmt: n2 },
      { key: "ret", label: t("Retorno no ano", "Return in year"), num: true, fmt: (x) => signed(x), cls: (x) => signClass(x) },
    ]),
  ] : [el("div", { class: "note" }, d.walk_forward.note ?? "")]) : [];

  // ---- trades
  const trades = [...d.trades].reverse();
  const tcols: Col<any>[] = [
    { key: "entry", label: t("Entrada", "Entry"), fmt: (x) => date(x) },
    { key: "exit", label: t("Saída", "Exit"), fmt: (x, r) => (r.open ? `${date(x)} ●` : date(x)), title: (r) => (r.open ? t("posição aberta (marcada no último fechamento)", "open position (marked at the last close)") : undefined) },
    { key: "side", label: t("Lado", "Side"), fmt: (x) => (x > 0 ? t("Comprado", "Long") : t("Vendido", "Short")), cls: (x) => (x > 0 ? "up" : "down") },
    { key: "exposure", label: t("Exposição", "Exposure"), num: true, fmt: (x) => num(x, 2), headTitle: t("Fração do patrimônio na entrada", "Fraction of equity at entry") },
    { key: "entry_px", label: t("Preço entrada", "Entry price"), num: true, fmt: (x) => num(x, 2) },
    { key: "exit_px", label: t("Preço saída", "Exit price"), num: true, fmt: (x) => num(x, 2) },
    { key: "sessions", label: t("Pregões", "Sessions"), num: true, fmt: (x) => num(x, 0) },
    { key: "px_ret", label: t("Variação do preço", "Price move"), num: true, fmt: (x) => signed(x), cls: (x) => signClass(x), headTitle: t("No sentido da posição", "In the direction of the position") },
    { key: "ret", label: t("Retorno", "Return"), num: true, fmt: (x) => signed(x), cls: (x) => signClass(x), headTitle: t("Do patrimônio da estratégia, com custos e caixa", "Of the strategy's equity, with costs and cash") },
  ];

  // ---- model refits
  const refitNote = Object.entries(d.refits ?? {}).map(([kind, fits]: [string, any]) => {
    const last = fits[fits.length - 1];
    const what = kind === "hmm" ? "HMM" : "GARCH";
    const extra = kind === "hmm" && last?.states ? ` (${t("último", "last")}: ${last.states.map((s: any) => `${s.key} μ ${signed(s.mu_ann, 0)} σ ${pct(s.sigma_ann, 0)}`).join(", ")})`
      : last ? ` (${t("último", "last")}: α+β ${num(last.persistence, 3)})` : "";
    return last?.full ? t(`${what}: um ajuste na amostra inteira${extra}.`, `${what}: one full-sample fit${extra}.`)
      : t(`${what}: ${fits.length} ajustes (início e 1º pregão de cada ano, só com o passado)${extra}.`, `${what}: ${fits.length} fits (start and first session of each year, past data only)${extra}.`);
  }).join(" ");

  const series = d.dates.map((dt: string, i: number) => ({ date: dt, strategy: d.equity[i], bh: d.bh[i], cdi: d.cdi?.[i], drawdown: d.drawdown[i], exposure: d.exposure[i] }));
  const exCols: Col<any>[] = ["date", "strategy", "bh", "cdi", "drawdown", "exposure"].map((k) => ({ key: k, label: k }));
  const tradeExport = () => downloadCsv(tableExport(`rbt_trades_${d.ticker}`, trades, tcols), [`${d.ticker} RBT · ${ruleText}`]);

  // Terminal layout: rules, period and the summary figures on top; the sections in numbered tabs instead of a long
  // scroll — 1) charts, 2) metrics and Monte Carlo, 3) walk-forward, 4) trades and notes.
  const strip = el("div", { class: "rb-root rb-strip" },
    el("div", { class: "rb-head" },
      el("div", { class: "rb-rules" }, ...d.rules.map((r: any) => el("span", { class: "rb-rule" }, t(r.pt, r.en)))),
      el("div", { class: "rb-span" }, `${date(d.start)} → ${date(d.end)} · ${num(d.sessions, 0)} ${t("pregões", "sessions")}`,
        sp ? ` · ${t("fora da amostra desde", "out of sample since")} ${date(sp.date)}` : "")),
    kpis);
  const pg = (...kids: (HTMLElement | null | undefined)[]) => el("div", { class: "rb-root" }, ...kids.filter(Boolean) as HTMLElement[]);
  const tabs = pageTabs(v, [
    { label: t("Gráficos", "Charts"), build: () => pg(eq.area, ddc.area, exc.area) },
    { label: t("Métricas e Monte Carlo", "Metrics and Monte Carlo"), build: () => pg(
        el("div", { class: "sect" }, sp ? t(`Métricas — período inteiro, dentro (${num(sp.is_sessions, 0)} pregões) e fora da amostra (${num(sp.oos_sessions, 0)})`,
                                            `Metrics — full period, in sample (${num(sp.is_sessions, 0)} sessions) and out of sample (${num(sp.oos_sessions, 0)})`)
                                         : t("Métricas", "Metrics")),
        el("div", { class: "rb-x" }, table(mrows, mcols)), mcBlock, validationBlock(v, d), critiqueBlock(v, d)) },
    { label: "Walk-forward", disabled: !wfBlock.length, build: () => pg(...wfBlock) },
    { label: t(`Operações (${d.trades.length})`, `Trades (${d.trades.length})`), build: () => pg(
        el("div", { class: "sect rb-sect" }, t("Operações (mais recentes primeiro)", "Trades (most recent first)"),
          el("button", { class: "btn sm rb-exp", onclick: tradeExport, title: t("Exportar operações (CSV)", "Export trades (CSV)") }, "CSV")),
        d.trades.length ? el("div", { class: "rb-x" }, table(trades, tcols, { sortable: true })) : el("div", { class: "note" }, t("Nenhuma operação no período.", "No trades in the period.")),
        el("div", { class: "note" },
          t(d.timing.pt, d.timing.en), " ",
          d.params.cash === "CDI" ? t("Caixa rende CDI; alavancagem paga CDI. ", "Cash earns the CDI; leverage pays the CDI. ") : t("Caixa sem remuneração. ", "Cash earns nothing. "),
          refitNote, " ", ...d.biases.map((b: string) => `${b} `), ...d.notes.map((n: string) => `${n}. `))) },
  ], { strip, start: 0 });
  fill(v.body, tabs.el);
  eq.draw();
  ddc.draw();
  exc.draw();

  v.subtitle(`${d.name ?? d.ticker} · ${ruleText}`);
  v.setExport(() => tableExport(`rbt_${d.ticker}_${d.start}_${d.end}`, series, exCols));
  v.status({ source: `${d.source}${d.params.cash === "CDI" || d.cdi ? " · CDI: BCB SGS 12" : ""}`,
             base: `RBT · ${d.years}A · ${d.params.exec === "OPEN" ? t("abertura t+1", "open t+1") : t("fechamento t+1", "close t+1")} · ${d.params.cost}+${d.params.slip} bps`,
             ingested: d.computed_at, badge: "fresh", badgeText: t("calculado", "computed") });
}

// ------------------------------------------------------------------ validation (worker overfit.py, POST /api/overfit)

/** Daily excess returns of the strategy over the CDI (or raw returns when there is no CDI), from the equity curves. */
function excessReturns(d: any): number[] {
  const eq: number[] = d.equity, cdi: number[] | null = d.cdi;
  const out: number[] = [];
  for (let i = 1; i < eq.length; i++) {
    if (!eq[i - 1]) continue;
    const r = eq[i] / eq[i - 1] - 1;
    out.push(cdi && cdi[i - 1] ? r - (cdi[i] / cdi[i - 1] - 1) : r);
  }
  return out;
}

const VERDICT: Record<string, [string, string, string]> = {
  pass: ["ok", "passa", "pass"], weak: ["warn", "fraco", "weak"], fail: ["error", "falha", "fail"],
};

/** PSR, deflated Sharpe, minimum track record, expected max Sharpe of the grid and PBO for this run. The request is
 *  built from the payload already on screen (daily excess returns over the CDI; trials = the walk-forward grid). */
function validationBlock(v: View, d: any): HTMLElement {
  const box = el("div", { class: "rb-val" });
  const wt = d.walk_forward?.trials;
  const grid: number | undefined = wt?.n ?? d.walk_forward?.grid;
  const trials = grid && grid > 1 ? grid : 1;
  // the grid's measured Sharpes (annualised) → the deflated Sharpe uses their variance instead of the 1/(T−1) guess
  const trialSharpes: number[] = (wt?.sharpe_ann ?? []).filter((x: number | null) => x != null && Number.isFinite(x));
  const trialsWhy = grid && grid > 1
    ? t(`${grid} = combinações da grade do walk-forward (WF); tentativas feitas à mão não entram na conta.`,
        `${grid} = combinations in the walk-forward grid (WF); configurations you tried by hand are not counted.`)
    : t("1 = só a regra exibida (ligue WF para contar a grade de parâmetros; tentativas feitas à mão não entram na conta).",
        "1 = only the rule shown (turn WF on to count the parameter grid; configurations you tried by hand are not counted).");
  const head = el("div", { class: "sect" }, t("Validação · o resultado é sorte?", "Validation · is the result luck?"));
  box.append(head, el("div", { class: "note" }, t("calculando…", "computing…")));
  const rets = excessReturns(d);
  post("/api/overfit", { returns: rets, periods_per_year: 252, n_trials: trials, benchmark_sr: 0,
    ...(trials > 1 && trialSharpes.length >= 2 ? { trial_sharpes: trialSharpes } : {}) }, {}, { signal: v.signal })
    .then((r: any) => box.replaceChildren(head, ...validationBody(r, trials, trialsWhy, d.cdi != null, wt?.pbo)))
    .catch((e: unknown) => {
      if ((e as Error)?.name === "AbortError") return;
      const missing = e instanceof ApiError && e.status === 404;
      box.replaceChildren(head, el("div", { class: "note" }, missing
        ? t("Validação indisponível: este worker ainda não tem a rota /api/overfit.", "Validation unavailable: this worker does not have the /api/overfit route yet.")
        : t(`Validação indisponível: ${(e as Error)?.message ?? e}`, `Validation unavailable: ${(e as Error)?.message ?? e}`)));
    });
  return box;
}

/** The PBO the walk-forward measured over its days × configurations matrix (rulebt.wf_trials) in the shape of the
 *  /api/overfit answer: verdict by the same thresholds, a reading in both languages. */
function wfPboStat(p: any): any {
  if (!p) return null;
  if (p.value == null) return p.reason ? { value: null, reason: p.reason } : null;
  const v: number = p.value;
  const f = (x: number | null | undefined, d = 2) => (x == null ? "—" : num(x, d));
  const share = `${num(100 * v, 0)}%`;
  return {
    ...p, verdict: v <= 0.2 ? "pass" : v <= 0.5 ? "weak" : "fail",
    reading: {
      pt: `PBO ${f(v)} (walk-forward): em ${share} das ${f(p.combinations_used, 0)} divisões dentro/fora da amostra a melhor de ${f(p.n_configs, 0)} configurações da grade ficou na metade de baixo fora da amostra${p.degradation_slope != null ? `; inclinação da degradação ${f(p.degradation_slope)}` : ""}.`,
      en: `PBO ${f(v)} (walk-forward): in ${share} of the ${f(p.combinations_used, 0)} in/out-of-sample splits the best of the grid's ${f(p.n_configs, 0)} configurations ranked in the bottom half out of sample${p.degradation_slope != null ? `; degradation slope ${f(p.degradation_slope)}` : ""}.`,
    },
  };
}

function validationBody(r: any, trials: number, trialsWhy: string, excess: boolean, wfPbo?: any): HTMLElement[] {
  const badge = (vd: string | null | undefined) => {
    const x = vd ? VERDICT[vd] : null;
    return x ? el("span", { class: `badge ${x[0]}` }, t(x[1], x[2])) : "";
  };
  const p2 = (x: number | null | undefined) => (x == null ? "—" : num(x, 2));
  const tile = (label: string, val: string, verdict: string | null | undefined, foot: string, title: string) =>
    el("div", { class: "kpi", title }, el("div", { class: "kpi-l" }, label), el("div", { class: "kpi-v rb-kv" }, val),
      el("div", { class: "kpi-f rb-vf" }, badge(verdict), " ", foot));
  const psr = r.psr ?? {}, dsr = r.dsr ?? {}, mt = r.min_track_record ?? {}, em = r.expected_max_sharpe ?? {};
  const pbo = r.pbo?.value != null ? r.pbo : wfPboStat(wfPbo) ?? r.pbo ?? {};
  const why = (s: any) => (s?.reason ? t(s.reason.pt, s.reason.en) : "");
  const tiles = el("div", { class: "kpis sm" },
    tile("PSR", p2(psr.value), psr.verdict, `SR ${p2(psr.inputs?.sr_ann)} ${t("a.a.", "p.a.")}`,
      t("Sharpe probabilístico: P(Sharpe verdadeiro > 0) dado o tamanho, a assimetria e a curtose da amostra (Bailey & López de Prado 2012)",
        "Probabilistic Sharpe: P(true Sharpe > 0) given the sample's length, skewness and kurtosis (Bailey & López de Prado 2012)") + (why(psr) ? ` — ${why(psr)}` : "")),
    tile(t("Sharpe deflacionado", "Deflated Sharpe"), p2(dsr.value), dsr.verdict, `N = ${num(trials, 0)}`,
      t("PSR contra o Sharpe máximo esperado de N tentativas sem habilidade (Bailey & López de Prado 2014). ", "PSR against the expected maximum Sharpe of N zero-skill trials (Bailey & López de Prado 2014). ") + trialsWhy + (why(dsr) ? ` — ${why(dsr)}` : "")),
    tile(t("Histórico mínimo", "Min. track record"), mt.value == null ? "—" : `${num(mt.years, 1)} ${t("anos", "yrs")}`, mt.verdict,
      `${t("tem", "has")} ${r.n_obs == null ? "—" : num(r.n_obs / (r.periods_per_year || 252), 1)} ${t("anos", "yrs")}`,
      t("Pregões necessários para 95% de confiança de Sharpe > 0 com os momentos desta amostra", "Sessions needed for 95% confidence that Sharpe > 0 with this sample's moments") + (why(mt) ? ` — ${why(mt)}` : "")),
    tile(t("Sharpe máx. esperado", "Expected max Sharpe"), p2(em.value_ann), null, `${t("de", "of")} ${num(trials, 0)} ${t("tentativas", "trials")}`,
      t("O melhor Sharpe anual que N tentativas sem habilidade mostrariam só por sorte (teorema da estratégia falsa)", "The best annual Sharpe N zero-skill trials would show by luck alone (false strategy theorem)")),
    tile("PBO", p2(pbo.value), pbo.verdict, pbo.value == null ? (wfPbo ? t("não se aplica", "not applicable") : t("ligue WF", "turn WF on")) : `${num(pbo.n_configs, 0)} ${t("config.", "configs")}`,
      t("Probabilidade de sobreajuste por validação cruzada combinatória (Bailey, Borwein, López de Prado & Zhu 2017)", "Probability of backtest overfitting by combinatorially symmetric cross-validation (Bailey, Borwein, López de Prado & Zhu 2017)") + (why(pbo) ? ` — ${why(pbo)}` : "")));
  const lines = [psr, dsr, mt, em].filter((s) => s?.reading).map((s) => el("div", {}, t(s.reading.pt, s.reading.en)));
  if (pbo.reading) lines.push(el("div", {}, t(pbo.reading.pt, pbo.reading.en)));
  else if (pbo.reason) lines.push(el("div", {}, `PBO: ${why(pbo)}${wfPbo ? "" : ` ${t("Ligue WF: o walk-forward mede o PBO sobre a grade de parâmetros.", "Turn WF on: the walk-forward measures PBO over the parameter grid.")}`}`));
  return [
    tiles,
    el("div", { class: "note info rb-vread" }, ...lines),
    el("div", { class: "note" },
      excess ? t("Entrada: retornos diários da estratégia em excesso ao CDI, 252 pregões/ano; fórmulas com o Sharpe diário, anualizado só para exibição. ",
                 "Input: the strategy's daily returns in excess of the CDI, 252 sessions/year; formulas use the daily Sharpe, annualised for display only. ")
             : t("Entrada: retornos diários da estratégia (sem CDI), 252 pregões/ano. ", "Input: the strategy's daily returns (no CDI), 252 sessions/year. "),
      t(`Tentativas: ${trialsWhy} `, `Trials: ${trialsWhy} `),
      em.var_source === "null_sampling" ? t("Variância dos Sharpes das tentativas suposta = 1/(T−1) (sem os Sharpes de cada combinação: ligue WF). ",
                                            "Trial Sharpe variance assumed = 1/(T−1) (no per-combination Sharpes: turn WF on). ")
        : em.var_source === "trial_sharpes" ? t("Variância dos Sharpes medida nas combinações da grade do walk-forward. ",
                                               "Trial Sharpe variance measured on the walk-forward grid's combinations. ") : "",
      t("Limiares são convenções, não leis: PSR e DSR ≥ 0,95 passa, 0,5–0,95 fraco, < 0,5 falha; PBO ≤ 0,2 passa, 0,2–0,5 fraco, > 0,5 falha; histórico mínimo ≤ o real passa.",
        "Thresholds are conventions, not laws: PSR and DSR ≥ 0.95 pass, 0.5–0.95 weak, < 0.5 fail; PBO ≤ 0.2 pass, 0.2–0.5 weak, > 0.5 fail; minimum track record ≤ the actual length passes.")),
  ];
}

// ------------------------------------------------------------------ AI critique (worker btcritic.py, POST /api/btcritic)

/** The result on screen, compacted to the numbers the worker turns into facts (it validates and bounds every field;
 *  nothing is re-run there). The Monte Carlo histograms and the walk-forward curve stay here. */
function compactResult(d: any): any {
  const wf = d.walk_forward, tr = wf?.trials, mc = d.monte_carlo, sp = d.split;
  const pb = tr?.pbo;
  return {
    ticker: d.ticker, years: d.years, params: d.params, dates: d.dates, equity: d.equity, bh: d.bh, cdi: d.cdi, metrics: d.metrics,
    split: sp ? { date: sp.date, is_sessions: sp.is_sessions, oos_sessions: sp.oos_sessions,
                  is: { strategy: sp.is?.strategy, bh: sp.is?.bh }, oos: { strategy: sp.oos?.strategy, bh: sp.oos?.bh } } : null,
    walk_forward: wf ? { grid: wf.grid, start: wf.start, years: wf.years ?? [], metrics: wf.metrics, fixed_metrics: wf.fixed_metrics, bh_metrics: wf.bh_metrics,
      trials: tr ? { n: tr.n, params: tr.params, sharpe_ann: tr.sharpe_ann, n_obs: tr.n_obs,
        pbo: pb ? { value: pb.value, n_configs: pb.n_configs, combinations_used: pb.combinations_used, degradation_slope: pb.degradation_slope,
                    prob_oos_loss: pb.prob_oos_loss } : null } : null } : null,
    monte_carlo: mc ? { n: mc.n, block: mc.block, cagr: mc.cagr, max_drawdown: mc.max_drawdown, prob_loss: mc.prob_loss, prob_below_cdi: mc.prob_below_cdi } : null,
    trades: d.trades.map((x: any) => ({ entry: x.entry, exit: x.exit, side: x.side, ret: x.ret, sessions: x.sessions, open: !!x.open })),
  };
}

const CRIT_VERDICT: Record<string, [string, string, string]> = {
  do_not_trade_yet: ["error", "não operar ainda", "do not trade this yet"],
  plausible_needs_checks: ["warn", "plausível, faltam checagens", "plausible, needs these checks"],
  robust_on_tested: ["ok", "robusto no que foi testado", "robust on what was tested"],
};
const CRIT_SEV: Record<string, [string, string, string]> = {
  high: ["error", "alta", "high"], medium: ["warn", "média", "medium"], low: ["info", "baixa", "low"],
};
/** The last critique of a result object, so a tab rebuilt from the same payload shows it again without a request. */
const critSeen = new WeakMap<object, any>();

/** "✦ Critique": a reviewer's critique of this result by the model, on a click. Every point cites the numbered facts
 *  the worker built; the suggested tests are RBT / REGM runs the worker built from this spec, each opening a new tab. */
function critiqueBlock(v: View, d: any): HTMLElement {
  const box = el("section", { class: "rb-crit" });
  let seq = 0, busy = false, err = "";
  const run = async (fresh: boolean) => {
    const my = ++seq;
    busy = true;
    err = "";
    paint();
    try {
      const r = await post<any>("/api/btcritic", { result: compactResult(d), lang: settings.lang === "en" ? "en" : "pt", fresh },
        {}, { signal: v.signal, timeoutMs: 180_000 });
      if (my !== seq) return;
      critSeen.set(d, r);
    } catch (e) {
      if ((e as Error)?.name === "AbortError" || my !== seq) return;
      err = e instanceof ApiError && e.status === 404
        ? t("Crítica indisponível: este worker ainda não tem a rota /api/btcritic.", "Critique unavailable: this worker does not have the /api/btcritic route yet.")
        : (e as Error)?.message ?? String(e);
    } finally {
      if (my === seq) busy = false;
    }
    if (!v.signal.aborted && my === seq) paint();
  };
  const paint = () => {
    const r = critSeen.get(d);
    const done = r && !r.disabled;
    const btn = el("button", { type: "button", class: "btn sm ai", disabled: busy, onclick: () => run(!!done) },
      busy ? t("Lendo…", "Reading…") : done ? t("✦ Criticar de novo", "✦ Critique again") : t("✦ Criticar", "✦ Critique"));
    const head = el("div", { class: "sect rb-sect" }, t("✦ Crítica · o que um revisor desconfiaria", "✦ Critique · what a reviewer would distrust"), btn);
    const kids: (HTMLElement | null)[] = [head];
    if (err) kids.push(el("div", { class: "note rb-cerr" }, err));
    if (busy) kids.push(el("div", { class: "note" }, t("Enviando os fatos numerados deste resultado ao modelo…", "Sending this result's numbered facts to the model…")));
    else if (r?.disabled) kids.push(el("div", { class: "note" }, r.disabled));
    else if (!r) kids.push(el("div", { class: "note" }, t(
      "Envia ao modelo os números deste resultado (regra e parâmetros, métricas dentro × fora da amostra, walk-forward e tentativas, validação, custos, operações, curvas) como fatos numerados. Nada da carteira. Sua chave, dentro do teto diário; nada é enviado antes do clique.",
      "Sends this result's numbers (rule and parameters, in × out-of-sample metrics, walk-forward and trials, validation, costs, trades, curves) to the model as numbered facts. Nothing from the portfolio. Your key, within the daily ceiling; nothing is sent before the click.")));
    if (done) kids.push(...critiqueBody(v, r));
    box.replaceChildren(...kids.filter(Boolean) as HTMLElement[]);
  };
  paint();
  return box;
}

function critiqueBody(v: View, r: any): HTMLElement[] {
  const facts = new Map<string, string>((r.facts ?? []).map((f: any) => [f.id, f.text]));
  const tests = new Map<string, any>((r.tests_available ?? []).map((x: any) => [x.id, x]));
  const cite = (id: string) => el("span", { class: "rb-cite", title: facts.get(id) ?? "" }, id);
  const cites = (p: any) => (p.unsupported
    ? [el("span", { class: "badge stale", title: t("o modelo não citou um fato válido", "the model cited no valid fact") }, t("sem fonte", "unsupported"))]
    : (p.cites as string[]).map(cite));
  const openRun = (x: any) => v.newTab?.({ fn: x.fn, security: x.security, tails: x.tails });
  const testChip = (id: string) => {
    const x = tests.get(id);
    return x ? el("span", { class: "rb-tchip", title: x.commands.join("\n") }, t(x.pt, x.en)) : null;
  };
  const vd = CRIT_VERDICT[r.verdict] ?? CRIT_VERDICT.plausible_needs_checks;
  const verdict = el("div", { class: "rb-cverd" },
    el("span", { class: `badge ${vd[0]}` }, t(vd[1], vd[2])), el("b", {}, r.verdict_line ?? ""),
    el("span", { class: "rb-cmeta" }, `${r.at ? dateTime(r.at) : ""} · ${r.model ?? ""}${r.cost != null ? ` · US$ ${num(r.cost, 3)}` : ""}${r.cached ? ` · ${t("guardada", "cached")}` : ""}`));
  const doubts = el("div", { class: "rb-cside" }, el("div", { class: "rb-ch down" }, t("Por que desconfiar", "Reasons to distrust")),
    r.doubts?.length ? el("ul", { class: "rb-cpts" }, ...r.doubts.map((p: any) => {
      const sv = CRIT_SEV[p.severity] ?? CRIT_SEV.medium;
      return el("li", {}, el("span", { class: `badge ${sv[0]}` }, t(sv[1], sv[2])), " ", el("span", {}, p.text), " ", ...cites(p),
        ...(p.tests?.length ? [el("div", { class: "rb-ctests" }, `${t("resolve", "settles")}: `, ...p.tests.map(testChip))] : []));
    })) : el("div", { class: "note" }, t("nenhum ponto", "no point")));
  const robust = el("div", { class: "rb-cside" }, el("div", { class: "rb-ch up" }, t("O que parece robusto", "What looks robust")),
    r.robust?.length ? el("ul", { class: "rb-cpts" }, ...r.robust.map((p: any) => el("li", {}, el("span", {}, p.text), " ", ...cites(p))))
      : el("div", { class: "note" }, t("nada que os fatos sustentem", "nothing the facts support")));
  const testRows = (r.tests ?? []).filter((x: any) => tests.has(x.test));
  const testTable = testRows.length ? el("div", { class: "rb-x" }, el("table", { class: "rb-tbl rb-ctbl" },
    el("thead", {}, el("tr", {}, el("th", {}, "#"), el("th", {}, t("Teste", "Test")), el("th", {}, t("Rodar", "Run")), el("th", {}, t("Por quê", "Why")))),
    el("tbody", {}, ...testRows.map((x: any, i: number) => {
      const def = tests.get(x.test);
      return el("tr", {},
        el("td", { class: "num" }, String(i + 1)),
        el("td", {}, t(def.pt, def.en)),
        el("td", {}, ...def.runs.map((run: any, j: number) => el("button", { type: "button", class: "rb-run", title: t("Abrir em nova aba", "Open in a new tab"),
          onclick: () => openRun(run) }, def.commands[j]))),
        el("td", {}, el("span", {}, x.why), " ", ...cites(x)));
    })))) : el("div", { class: "note" }, t("Nenhum teste sugerido.", "No test suggested."));
  return [
    verdict,
    r.summary ? el("p", { class: "rb-csum" }, r.summary) : null,
    el("div", { class: "rb-c2" }, doubts, robust),
    el("div", { class: "rb-ch" }, t("Testes que resolveriam as dúvidas (em ordem)", "Tests that would settle the doubts (in order)")),
    testTable,
    r.limits?.length ? el("div", {}, el("div", { class: "rb-ch" }, t("O que os fatos não respondem", "What the facts cannot answer")),
      el("ul", { class: "rb-cpts" }, ...r.limits.map((x: string) => el("li", {}, x)))) : null,
    el("details", { class: "rb-cfacts" }, el("summary", {}, t(`Fatos enviados (${r.facts?.length ?? 0})`, `Facts sent (${r.facts?.length ?? 0})`)),
      el("ul", {}, ...(r.facts ?? []).map((f: any) => el("li", {}, el("span", { class: "rb-cite" }, f.id), " ", el("small", {}, `${f.group} `), f.text)))),
    el("div", { class: "note" }, t("Gerado por IA a partir dos números deste resultado; confira os fatos citados. Não é recomendação. O terminal não sabe quantas regras você testou à mão antes desta.",
                                   "AI-generated from this result's numbers; check the cited facts. Not a recommendation. The terminal cannot know how many rules you tried by hand before this one.")),
  ].filter(Boolean) as HTMLElement[];
}
