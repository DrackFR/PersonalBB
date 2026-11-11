// VCON and RMAP — multi-window and multi-asset volatility / regime views (worker volcones.py and regimemap.py).
// VCON: volatility cone — realised-vol percentiles (min, p10, p25, p50, p75, p90, max) per window 10–252 sessions, today's
// realised vol across the windows (orange) and the implied-vol point(s) HIVG has for the security; the realised-vol
// history of one window below with its p10 / p50 / p90.
// RMAP: regime map after the "Mapa de Regimes HMM" widget (references/nofiting-2026-10-31/19): interval (1d / 1w) and
// regime-count dropdowns in the toolbar, one lane per asset over time coloured by its HMM regime (regime name written in
// the wide bands, as "ALTA" in the reference), each lane ending in a labelled marker in the asset's colour, and the
// "Legenda | Ativo" key at the right with a show/hide eye per asset; the table below adds probability, days in regime and
// the GARCH vol state. Clicking an asset opens REGM (or VOLS) for it.
import "./volmulti.css";
import { LineSeries, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register, withMarket } from "../command";
import { date, num, pct, signClass, t } from "../format";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { makeChart } from "./charts";
import { cssVar, onThemeChange, withAlpha } from "../design/theme";
import { mainListName, watchListTickers } from "./launchpad";

const NS = "http://www.w3.org/2000/svg";
function svg(w: number, h: number, cls: string) {
  const s = document.createElementNS(NS, "svg");
  s.setAttribute("viewBox", `0 0 ${w} ${h}`);
  s.setAttribute("class", cls);
  const add = (tag: string, attrs: Record<string, string | number>, text?: string, parent: Element = s) => {
    const e = document.createElementNS(NS, tag);
    for (const [k, val] of Object.entries(attrs)) e.setAttribute(k, String(val));
    if (text != null) e.textContent = text;
    parent.append(e);
    return e;
  };
  return { s, add };
}
const tip = (e: Element, text: string) => e.append(Object.assign(document.createElementNS(NS, "title"), { textContent: text }));
// Colours as token references: SVG and DOM take them as they are; the lightweight-charts series resolve them with
// tok() and are recoloured on a theme change (recolorOnTheme). Cone purple, today orange (the help text says so),
// implied vol teal.
const VIOLET = "var(--series-4)";
const TODAY = "var(--series-2)";
const IV_COLOR = "var(--series-6)";
const tok = (c: string) => (c.startsWith("var(") ? cssVar(c.slice(4, -1)) : c);
type Recolor = { applyOptions(o: { color: string }): void };
/** Re-applies token colours to chart series / price lines when the theme changes (makeChart repaints only the frame). */
function recolorOnTheme(v: View, items: [Recolor, string][]) {
  v.onDispose(onThemeChange(() => { for (const [o, c] of items) { try { o.applyOptions({ color: tok(c) }); } catch { /* chart removed */ } } }));
}
const vp = (x: number | null | undefined, d = 1) => (x == null ? "—" : `${num(x, d)}%`);

// ------------------------------------------------------------------ VCON

const VC_YEARS = ["1Y", "3Y", "5Y", "10Y"];
const VC_WINDOWS = [10, 21, 42, 63, 126, 252];
const RV_TOK = VC_WINDOWS.map((w) => `RV${w}`);
// estimator tails → worker ?est= (volcones.ESTIMATORS)
const EST_TOK: Record<string, string> = { CC: "cc", PARK: "parkinson", GK: "gk", RS: "rs", YZ: "yz" };
const EST_NAME: Record<string, [string, string]> = {
  cc: ["Fechamento a fechamento", "Close-to-close"], parkinson: ["Parkinson", "Parkinson"], gk: ["Garman–Klass", "Garman–Klass"],
  rs: ["Rogers–Satchell", "Rogers–Satchell"], yz: ["Yang–Zhang", "Yang–Zhang"] };
const EST_SHORT: Record<string, string> = { cc: "CC", parkinson: "PARK", gk: "GK", rs: "RS", yz: "YZ" };
const EST_INFO: Record<string, [string, string]> = {
  cc: ["Desvio-padrão dos log-retornos de fechamento a fechamento (inclui o gap noturno). Referência; o menos eficiente.",
       "Stdev of close-to-close log returns (includes the overnight gap). The benchmark; the least efficient."],
  parkinson: ["Amplitude máxima/mínima do pregão. ~5× mais eficiente que CC sob passeio aleatório contínuo, mas ignora o gap de abertura, supõe drift zero e é viesado para baixo por máximas/mínimas discretas (poucos negócios, tick).",
              "Session high/low range. ~5× more efficient than CC under a continuous random walk, but ignores the opening gap, assumes zero drift and is biased down by discretely observed highs/lows (few trades, tick size)."],
  gk: ["Amplitude + abertura/fechamento do pregão. Mais eficiente que Parkinson; também ignora o gap de abertura e supõe drift zero.",
       "Range + session open/close. More efficient than Parkinson; also ignores the opening gap and assumes zero drift."],
  rs: ["Rogers–Satchell: robusto a drift (tendência forte não infla), ainda sem o gap de abertura.",
       "Rogers–Satchell: drift-robust (a strong trend does not inflate it), still without the opening gap."],
  yz: ["Yang–Zhang: gap noturno + abertura→fechamento + Rogers–Satchell, médias subtraídas, peso k = 0,34/(1,34 + (m+1)/(m−1)). O único estimador por amplitude comparável ao CC; robusto a drift e a gaps. Supõe gap e pregão independentes: um gap que se reverte no pregão deixa YZ acima do CC.",
       "Yang–Zhang: overnight gap + open-to-close + Rogers–Satchell, means subtracted, weight k = 0.34/(1.34 + (m+1)/(m−1)). The only range estimator comparable with CC; robust to drift and gaps. It assumes gap and session independent: a gap that reverses in the session puts YZ above CC."],
};

register({
  name: "VCON",
  title: ["Cone de volatilidade", "Volatility cone"],
  needsSecurity: true,
  tails: [...VC_YEARS, ...RV_TOK, ...Object.keys(EST_TOK), "HT"],
  usage: "<TICKER> VCON [1Y|3Y|5Y|10Y] [RV10|RV21|RV42|RV63|RV126|RV252] [CC|PARK|GK|RS|YZ] [HT]",
  examples: ["PETR4 VCON", "SPY US VCON", "IBOV.IDX VCON 10Y", "PETR4 VCON YZ", "SPY US VCON HT"],
  help: [
    "Cone de volatilidade: para cada janela de 10, 21, 42, 63, 126 e 252 pregões, a distribuição da volatilidade realizada (desvio-padrão amostral dos log-retornos diários dos preços ajustados × √252; cripto × √365) ao longo dos últimos N anos (padrão 5) — mínimo, p10, p25, mediana, p75, p90 e máximo — com a vol realizada de hoje em cada janela (laranja) e o percentil dela. Janelas sobrepostas: valores vizinhos compartilham n−1 retornos, então os percentis descrevem uma série muito autocorrelacionada. Vol implícita quando há série gratuita (como no HIVG): SPY → VIX9D/VIX/VIX3M (9, 30 e 93 dias corridos ≈ 6, 21 e 63 pregões); outros ETFs/ações dos EUA mapeados a um índice da Cboe (30 dias); ações da B3 → último retrato de IV no dinheiro gravado pelo HIVG (21 DU); BOVA11/Ibovespa → VXEWZ só como referência (IV do EWZ, em dólares — não é o mesmo ativo). Abaixo, o histórico da vol realizada de uma janela (RV21 por padrão) com p10/p50/p90. Estimadores (CC, PARK, GK, RS, YZ): o cone pode usar fechamento a fechamento (padrão) ou os estimadores por amplitude de Parkinson, Garman–Klass, Rogers–Satchell e Yang–Zhang, calculados sobre abertura/máxima/mínima/fechamento ajustados pelo mesmo fator do fechamento (proventos e desdobramentos não mudam as razões dentro do pregão; só o gap noturno usa o ajuste). Parkinson, GK e RS medem só o pregão — ignoram o gap da abertura e ficam abaixo do CC em ações; YZ soma o gap e é o comparável ao CC. A tabela Estimadores compara todos com a vol implícita, e o gráfico sobrepõe as séries de uma janela. HT aplica a correção de Hodges–Tompkins ao cone do CC (n = janelas sobrepostas da amostra). Movimentos acima de 28% num dia são listados: podem ser um desdobramento não ajustado na fonte.",
    "Volatility cone: for each window of 10, 21, 42, 63, 126 and 252 sessions, the distribution of realised volatility (sample stdev of daily log returns of adjusted prices × √252; crypto × √365) over the last N years (default 5) — min, p10, p25, median, p75, p90 and max — with today's realised vol in each window (orange) and its percentile. Overlapping windows: neighbouring values share n−1 returns, so the percentiles describe a highly autocorrelated series. Implied vol where a free series exists (as in HIVG): SPY → VIX9D/VIX/VIX3M (9, 30 and 93 calendar days ≈ 6, 21 and 63 sessions); other US ETFs/stocks mapped to a Cboe index (30 days); B3 stocks → the last ATM IV snapshot stored by HIVG (21 business days); BOVA11/Ibovespa → VXEWZ as a reference only (EWZ's IV, in US dollars — not the same asset). Below, the realised-vol history of one window (RV21 by default) with p10/p50/p90. Estimators (CC, PARK, GK, RS, YZ): the cone can use close-to-close (default) or the range-based Parkinson, Garman–Klass, Rogers–Satchell and Yang–Zhang estimators, computed on open/high/low/close adjusted by the close's own factor (proceeds and splits leave the intraday ratios unchanged; only the overnight gap uses the adjustment). Parkinson, GK and RS measure the session only — they ignore the opening gap and sit below CC on stocks; YZ adds the gap and is the one comparable with CC. The Estimators table compares all of them with implied vol, and the chart overlays one window's series. HT applies the Hodges–Tompkins correction to the CC cone (n = overlapping windows in the sample). One-day moves above 28% are listed: they may be a split the source did not adjust.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const yTok = tails.find((x) => VC_YEARS.includes(x)) ?? "5Y";
    const rvTok = tails.find((x) => RV_TOK.includes(x)) ?? "RV21";
    const estTok = tails.find((x) => x in EST_TOK) ?? "CC";
    const ht = tails.includes("HT") && estTok === "CC";
    const go = (o: { y?: string; rv?: string; est?: string; ht?: boolean }) => {
      const y = o.y ?? yTok, rv = o.rv ?? rvTok, est = o.est ?? estTok, h = (o.ht ?? ht) && est === "CC";
      v.retail([...(y !== "5Y" ? [y] : []), ...(rv !== "RV21" ? [rv] : []), ...(est !== "CC" ? [est] : []), ...(h ? ["HT"] : [])]);
    };
    v.tool.replaceChildren(
      ...VC_YEARS.map((y) => el("button", { class: `chip ${y === yTok ? "on" : ""}`, onclick: () => go({ y }), title: t("Amostra do cone", "Cone sample") }, t(y.replace("Y", "A"), y))),
      el("span", { class: "tb-gap" }),
      el("select", { class: "dark-select vc-sel", title: t("Janela do gráfico histórico", "History chart window"),
        onchange: (e: Event) => go({ rv: (e.target as HTMLSelectElement).value }) },
        ...RV_TOK.map((k) => el("option", { value: k, selected: k === rvTok }, `RV ${k.slice(2)}d`))),
      el("select", { class: "dark-select vc-sel", title: t("Estimador do cone", "Cone estimator"),
        onchange: (e: Event) => go({ est: (e.target as HTMLSelectElement).value }) },
        ...Object.entries(EST_TOK).map(([k, id]) => el("option", { value: k, selected: k === estTok }, `${k} · ${t(...EST_NAME[id])}`))),
      el("button", { class: `chip ${ht ? "on" : ""}`, disabled: estTok !== "CC", onclick: () => go({ ht: !ht }),
        title: t("Correção de Hodges–Tompkins para janelas sobrepostas (só fechamento a fechamento)", "Hodges–Tompkins correction for overlapping windows (close-to-close only)") }, "HT"),
      el("span", { class: "tb-gap" }),
      el("button", { class: "chip", onclick: () => v.run(`${v.ctx.security} GARCH`) }, "GARCH"),
      el("button", { class: "chip", onclick: () => v.run(`${v.ctx.security} HIVG`) }, "HIVG"));
    loading(v, t("preços ajustados e Cboe/HIVG", "adjusted prices and Cboe/HIVG"));
    try {
      const d = await api(`/api/vcon/${encodeURIComponent(v.ctx.security!)}?${qs({ years: parseInt(yTok), est: EST_TOK[estTok], ht: ht ? 1 : undefined, rv: Number(rvTok.slice(2)) })}`, { signal: v.signal });
      renderCone(v, d, Number(rvTok.slice(2)));
    } catch (e) {
      showError(v, e);
    }
  },
});

interface ConeRow { window: number; n: number; available: boolean; now?: number; percentile?: number; mean?: number;
  min?: number; p10?: number; p25?: number; p50?: number; p75?: number; p90?: number; max?: number }
interface IvPt { source: string; index: string | null; date: string; iv: number; days: number | null; sessions: number | null;
  proxy: boolean; label: string; label_en: string }

function renderCone(v: View, d: any, rvWin: number) {
  const rows = (d.windows as ConeRow[]).filter((r) => r.available);
  if (!rows.length) return emptyState(v, "Histórico curto para o cone", "History too short for the cone");
  const iv = (d.implied ?? []) as IvPt[];
  const by = new Map(rows.map((r) => [r.window, r]));
  const r21 = by.get(21), r63 = by.get(63);
  const iv21 = iv.find((p) => !p.proxy && p.sessions === 21) ?? iv.find((p) => !p.proxy);
  const est: string = d.est ?? "cc";
  const rvLab = est === "cc" ? "RV" : EST_SHORT[est];
  const kpi = (label: string, value: string, sub?: string, title?: string, cls = "") =>
    el("div", { class: `kpi sm ${cls}`, title }, el("div", { class: "kpi-l" }, label), el("div", { class: "kpi-v" }, value), sub ? el("div", { class: "kpi-f" }, sub) : null);
  const head = el("div", { class: "vc-head" },
    el("div", { class: "vc-title" }, el("div", { class: "cap" }, `${t("Cone de volatilidade", "Volatility cone")} · ${t(...EST_NAME[est])}${d.ht ? " · HT" : ""}`), el("div", { class: "vc-tk" }, d.ticker)),
    el("div", { class: "kpis sm vc-kpis" },
      r21 ? kpi(`${rvLab} 21d`, vp(r21.now, 2), `p${num(r21.percentile, 0)} · ${t("mediana", "median")} ${vp(r21.p50)}`, t("Vol realizada de 21 pregões e seu percentil no cone", "21-session realised vol and its cone percentile"), "hot") : null,
      r63 ? kpi(`${rvLab} 63d`, vp(r63.now, 2), `p${num(r63.percentile, 0)}`) : null,
      by.get(252) ? kpi(`${rvLab} 252d`, vp(by.get(252)!.now, 2), `p${num(by.get(252)!.percentile, 0)}`) : null,
      iv21 ? kpi(t("Vol implícita", "Implied vol"), vp(iv21.iv, 2), `${iv21.index ?? iv21.source} · ${date(iv21.date)}`, t(iv21.label, iv21.label_en), "iv") : null,
      iv21 && r21 ? kpi(`IV − ${rvLab}21`, `${iv21.iv - r21.now! >= 0 ? "+" : "−"}${num(Math.abs(iv21.iv - r21.now!), 2)}pp`, t("prêmio de vol (aprox.)", "vol premium (approx.)")) : null));

  const legend = el("div", { class: "vc-legend" },
    el("span", {}, el("i", { style: { background: withAlpha(VIOLET, 0.18) } }), t("mín–máx", "min–max")),
    el("span", {}, el("i", { style: { background: withAlpha(VIOLET, 0.32) } }), "p10–p90"),
    el("span", {}, el("i", { style: { background: withAlpha(VIOLET, 0.55) } }), "p25–p75"),
    el("span", {}, el("i", { class: "ln", style: { background: VIOLET } }), t("mediana", "median")),
    el("span", {}, el("i", { class: "ln", style: { background: TODAY } }), t("hoje", "today")),
    iv.length ? el("span", {}, el("i", { class: "dia", style: { background: IV_COLOR } }), t("implícita", "implied")) : null);

  const cols: Col<ConeRow>[] = [
    { key: "window", label: t("Janela", "Window"), fmt: (x) => `${x} ${t("pregões", "sessions")}` },
    ...(["min", "p10", "p25", "p50", "p75", "p90", "max"] as const).map((k) => ({
      key: k, label: k === "min" ? t("Mín", "Min") : k === "max" ? t("Máx", "Max") : k === "p50" ? t("Mediana", "Median") : k, num: true, fmt: (x: number) => vp(x, 1) }) as Col<ConeRow>),
    { key: "now", label: t("Hoje", "Today"), num: true, fmt: (x) => vp(x, 2), cls: () => "vc-now" },
    { key: "percentile", label: t("Pctl", "Pctl"), num: true, fmt: (x) => `p${num(x, 0)}`,
      headTitle: t("Parcela dos valores da janela ≤ hoje", "Share of the window's values ≤ today") },
    { key: "n", label: "n", num: true, fmt: (x) => num(x, 0), headTitle: t("Valores (janelas sobrepostas)", "Values (overlapping windows)") },
  ];

  const box = el("div", { class: "chart-box" });
  const hr = by.get(rvWin) ?? r21 ?? rows[0];
  const histWrap = el("div", { class: "vc-hist" }, el("div", { class: "chart-wrap" },
    el("div", { class: "chart-legend" }, el("span", { style: { color: VIOLET } }, `■ ${rvLab} ${hr.window}d`), "   ",
      el("span", { class: "muted" }, `- - p10 ${vp(hr.p10)} · p50 ${vp(hr.p50)} · p90 ${vp(hr.p90)}`)), box));

  const ivNotes = iv.map((p) => t(
    `${p.index ?? p.source}: ${vp(p.iv, 2)} em ${date(p.date)} (${p.label}${p.sessions ? `, ≈ ${p.sessions} pregões` : ""})${p.proxy ? " — referência apenas: EWZ em dólares, não o próprio ativo" : ""}.`,
    `${p.index ?? p.source}: ${vp(p.iv, 2)} on ${date(p.date)} (${p.label_en}${p.sessions ? `, ≈ ${p.sessions} sessions` : ""})${p.proxy ? " — reference only: EWZ in US dollars, not the security itself" : ""}.`));
  const notes = [
    t(d.method.pt, d.method.en),
    t(`Amostra ${date(d.first)} → ${date(d.as_of)}, ${d.n_returns} retornos.`, `Sample ${date(d.first)} → ${date(d.as_of)}, ${d.n_returns} returns.`),
    ...(d.windows as ConeRow[]).filter((r) => !r.available).map((r) => t(`Janela ${r.window}: histórico insuficiente.`, `Window ${r.window}: not enough history.`)),
    ...ivNotes,
    ...(d.implied_notes ?? []).map((n: string) => t(`Vol implícita: ${n}.`, `Implied vol: ${n === "sem índice de volatilidade implícita gratuito para este ativo (Cboe)" ? "no free implied-vol index for this security (Cboe)" : n.startsWith("sem IV histórica") ? "no stored IV history for this security — open HIVG to start the series" : "no free implied-vol series for this security"}.`)),
    ...(d.notes ?? []).map((n: { pt: string; en: string }) => t(n.pt, n.en)),
    ...ohlcNotes(d),
    ...(d.errors ?? []),
  ].join(" ");
  const cmp = compareSection(v, d, iv, rvWin);

  fill(v.body, el("div", { class: "vc-root" }, head,
    el("div", { class: "vc-main" },
      el("section", { class: "card vc-card vc-cone" }, el("div", { class: "card-h" }, el("span", {}, t("Vol realizada por janela (a.a.)", "Realised vol by window (ann.)"))), coneSvg(rows, iv), legend),
      el("section", { class: "card vc-card vc-tblcard" }, el("div", { class: "card-h" }, el("span", {}, t("Percentis", "Percentiles"))), table(rows, cols, {}))),
    el("section", { class: "card vc-card" }, el("div", { class: "card-h" }, el("span", {}, t(`Histórico ${rvLab} ${hr.window}d`, `${rvLab} ${hr.window}d history`))), histWrap),
    cmp.el,
    el("div", { class: "vc-note" }, notes)));

  const series = d.series?.[String(hr.window)] as (number | null)[] | undefined;
  if (series) {
    const chart = makeChart(v, box);
    chart.applyOptions({ localization: { locale: "pt-BR", priceFormatter: (x: number) => `${num(x, 1)}%` } });
    const s = chart.addSeries(LineSeries, { color: tok(VIOLET), lineWidth: 2, priceLineVisible: false, title: `${rvLab}${hr.window}` });
    s.setData((d.dates as string[]).flatMap((dt, i) => (series[i] == null ? [] : [{ time: dt as Time, value: series[i]! }])));
    const recolor: [Recolor, string][] = [[s, VIOLET]];
    for (const [k, lab] of [["p10", "p10"], ["p50", "p50"], ["p90", "p90"]] as const) {
      const c = k === "p50" ? VIOLET : "var(--chart-axis)";
      if (hr[k] != null) recolor.push([s.createPriceLine({ price: hr[k]!, color: tok(c), lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: lab }), c]);
    }
    for (const p of iv.filter((p) => p.sessions === hr.window))
      recolor.push([s.createPriceLine({ price: p.iv, color: tok(IV_COLOR), lineWidth: 1, lineStyle: 0, axisLabelVisible: true, title: p.index ?? "IV" }), IV_COLOR]);
    recolorOnTheme(v, recolor);
    chart.timeScale().fitContent();
  }
  cmp.draw();
  v.setExport(() => tableExport(`${d.ticker}_VCON_${est.toUpperCase()}_${d.years}A`, rows, cols));
  v.status({ source: `${d.source}${iv.length ? ` · IV: ${[...new Set(iv.map((p) => p.source))].join(", ")}` : ""}`, event: d.as_of,
             base: t(`cone de ${d.years} anos desde ${date(d.first)}`, `${d.years}-year cone from ${date(d.first)}`),
             ...sourceBadge(d.source, d.computed_at, 60 * 24) });
}

const estColor = (e: string) => ({
  cc: "var(--chart-line)", parkinson: "var(--series-1)", gk: "var(--up)", rs: "var(--warn)", yz: TODAY } as Record<string, string>)[e] ?? VIOLET;

/** Bar hygiene, adjustment and large-move notes of the range estimators (volcones.cones_all "ohlc" / "large_moves"). */
function ohlcNotes(d: any): string[] {
  const o = d.ohlc;
  const out: string[] = [];
  if (o && !o.has_range) out.push(t("Sem máxima/mínima/abertura reais nesta série (barras planas): só fechamento a fechamento.",
                                     "No real high/low/open in this series (flat bars): close-to-close only."));
  else if (o) out.push(t(
    `OHLC: ${o.valid} de ${o.sessions} pregões válidos${o.invalid ? `, ${o.invalid} sem O/H/L` : ""}${o.repaired ? `, ${o.repaired} com máxima/mínima corrigida para conter abertura e fechamento` : ""}${o.zero_range ? `, ${o.zero_range} sem amplitude (puxam os estimadores por amplitude para baixo)` : ""}. Abertura/máxima/mínima ajustadas pelo fator do fechamento (adj_close ÷ close) da mesma barra.`,
    `OHLC: ${o.valid} of ${o.sessions} sessions valid${o.invalid ? `, ${o.invalid} without O/H/L` : ""}${o.repaired ? `, ${o.repaired} with high/low widened to contain open and close` : ""}${o.zero_range ? `, ${o.zero_range} with zero range (they pull the range estimators down)` : ""}. Open/high/low adjusted by the bar's own close factor (adj_close ÷ close).`));
  const lm = (d.large_moves ?? []) as { date: string; ret: number }[];
  if (lm.length) out.push(t(
    `Movimentos diários acima de 28% (log): ${lm.slice(-5).map((m) => `${date(m.date)} ${pct(Math.exp(m.ret) - 1, 0)}`).join(", ")} — pode ser desdobramento não ajustado na fonte (COTAHIST + brapi em bases diferentes) ou um gap real; inflam CC e YZ, não Parkinson/GK/RS.`,
    `Daily moves above 28% (log): ${lm.slice(-5).map((m) => `${date(m.date)} ${pct(Math.exp(m.ret) - 1, 0)}`).join(", ")} — may be a split the source did not adjust (COTAHIST + brapi on different bases) or a genuine gap; they inflate CC and YZ, not Parkinson/GK/RS.`));
  return out;
}

interface CmpRow { est: string; name: string; info: string; w: Record<string, number | null>; full: number | null; ratio: number | null;
  overnight: boolean | null; iv?: boolean }

/** Every estimator side by side (today per window, whole-sample value, ratio to CC) with the implied vol, and one
 *  window's rolling series of each estimator overlaid. */
function compareSection(v: View, d: any, iv: IvPt[], rvWin: number) {
  const cmp = (d.compare ?? []) as any[];
  const ccFull = cmp.find((c) => c.est === "cc")?.full ?? null;
  const W = ["10", "21", "63", "252"];
  const rows: CmpRow[] = cmp.filter((c) => c.available).map((c) => ({
    est: c.est, name: t(c.label, c.label_en), info: t(...EST_INFO[c.est]),
    w: Object.fromEntries(W.map((k) => [k, c.windows?.[k]?.now ?? null])), full: c.full,
    ratio: c.full != null && ccFull ? c.full / ccFull : null, overnight: c.overnight }));
  // implied vol in the column of the nearest window (log distance), its own tenor in the name
  const nearest = (n: number) => W.reduce((a, k) => (Math.abs(Math.log(Number(k) / n)) < Math.abs(Math.log(Number(a) / n)) ? k : a));
  for (const p of iv.filter((p) => !p.proxy && p.sessions))
    rows.push({ est: "iv", name: `${t("Implícita", "Implied")} ${p.index ?? p.source} (≈ ${p.sessions} ${t("pregões", "sessions")})`, info: t(p.label, p.label_en),
      w: Object.fromEntries(W.map((k) => [k, k === nearest(p.sessions!) ? p.iv : null])), full: null, ratio: null, overnight: null, iv: true });
  const cols: Col<CmpRow>[] = [
    { key: "name", label: t("Estimador", "Estimator"), fmt: (x, r) => el("span", { title: r.info },
      el("i", { class: "vc-sw", style: { background: r.iv ? IV_COLOR : estColor(r.est) } }), x, r.est === d.est ? " ●" : "") },
    ...W.map((k) => ({ key: `w${k}`, label: `${k}d`, num: true, raw: (r: CmpRow) => r.w[k], fmt: (_: unknown, r: CmpRow) => vp(r.w[k], 1),
      headTitle: t(`Valor de hoje na janela de ${k} pregões`, `Today's value in the ${k}-session window`) }) as Col<CmpRow>),
    { key: "full", label: t("Amostra", "Sample"), num: true, fmt: (x) => vp(x, 1),
      headTitle: t("Um só valor sobre todos os pregões da amostra", "One value over every session of the sample") },
    { key: "ratio", label: "÷ CC", num: true, fmt: (x) => (x == null ? "—" : num(x, 2)),
      headTitle: t("Valor da amostra ÷ fechamento a fechamento: abaixo de 1 nos estimadores só do pregão = parte da variância está no gap noturno",
                   "Sample value ÷ close-to-close: below 1 for the session-only estimators = part of the variance sits in the overnight gap") },
    { key: "overnight", label: t("Gap noturno", "Overnight"), fmt: (x) => (x == null ? "" : x ? t("sim", "yes") : t("não", "no")) },
  ];
  const box = el("div", { class: "chart-box" });
  const series = (d.compare_series ?? {}) as Record<string, (number | null)[] | null>;
  const legend = el("div", { class: "chart-legend" }, ...Object.keys(series).flatMap((e) =>
    [el("span", { style: { color: estColor(e) } }, `■ ${EST_SHORT[e]}`), "  "]));
  const node = el("section", { class: "card vc-card" }, el("div", { class: "card-h" }, el("span", {}, t(`Estimadores — hoje e histórico ${rvWin}d`, `Estimators — today and ${rvWin}d history`))),
    el("div", { class: "vc-cmp" },
      el("div", { class: "vc-tblcard" }, table(rows, cols, {}),
        el("div", { class: "vc-note" }, t(
          "Parkinson, Garman–Klass e Rogers–Satchell medem só o pregão (abertura→fechamento): ficam abaixo do CC pela parte da variância que ocorre no gap noturno e são viesados para baixo por máximas/mínimas discretas. Yang–Zhang soma o gap e é o comparável ao CC e à implícita. Passe o mouse no nome para a definição.",
          "Parkinson, Garman–Klass and Rogers–Satchell measure the session only (open→close): they sit below CC by the share of variance in the overnight gap and are biased down by discretely observed highs/lows. Yang–Zhang adds the gap and is the one comparable with CC and implied vol. Hover a name for its definition."))),
      el("div", { class: "vc-hist" }, el("div", { class: "chart-wrap" }, legend, box))));
  const draw = () => {
    if (!Object.keys(series).length) return;
    const chart = makeChart(v, box);
    chart.applyOptions({ localization: { locale: "pt-BR", priceFormatter: (x: number) => `${num(x, 1)}%` } });
    const recolor: [Recolor, string][] = [];
    for (const [e, arr] of Object.entries(series)) {
      if (!arr) continue;
      const s = chart.addSeries(LineSeries, { color: tok(estColor(e)), lineWidth: e === d.est ? 2 : 1, priceLineVisible: false, lastValueVisible: false, title: EST_SHORT[e] });
      s.setData((d.dates as string[]).flatMap((dt, i) => (arr[i] == null ? [] : [{ time: dt as Time, value: arr[i]! }])));
      recolor.push([s, estColor(e)]);
      if (e === "cc") for (const p of iv.filter((p) => p.sessions === rvWin))
        recolor.push([s.createPriceLine({ price: p.iv, color: tok(IV_COLOR), lineWidth: 1, lineStyle: 0, axisLabelVisible: true, title: p.index ?? "IV" }), IV_COLOR]);
    }
    recolorOnTheme(v, recolor);
    chart.timeScale().fitContent();
  };
  return { el: node, draw };
}

/** The cone: windows on a log axis of sessions, nested percentile bands, median, today's term structure, IV points. */
function coneSvg(rows: ConeRow[], iv: IvPt[]): SVGSVGElement {
  const W = 620, H = 290, L = 42, R = 14, T = 12, B = 26;
  const { s, add } = svg(W, H, "vc-svg");
  const ivs = iv.filter((p) => p.sessions);
  const vals = [...rows.flatMap((r) => [r.min!, r.max!, r.now!]), ...ivs.map((p) => p.iv)];
  let lo = Math.max(0, Math.min(...vals) * 0.9), hi = Math.max(...vals) * 1.05;
  if (hi - lo < 1) hi = lo + 1;
  const xs0 = Math.log(5), xs1 = Math.log(270);
  const X = (n: number) => L + ((Math.log(n) - xs0) / (xs1 - xs0)) * (W - L - R);
  const Y = (x: number) => T + (1 - (x - lo) / (hi - lo)) * (H - T - B);
  const step = niceStep((hi - lo) / 5);
  for (let y = Math.ceil(lo / step) * step; y <= hi; y += step) {
    add("line", { x1: L, x2: W - R, y1: Y(y), y2: Y(y), class: "vc-grid" });
    add("text", { x: L - 5, y: Y(y) + 3, "text-anchor": "end", class: "vc-ax" }, `${num(y, step < 1 ? 1 : 0)}%`);
  }
  for (const r of rows) {
    add("line", { x1: X(r.window), x2: X(r.window), y1: T, y2: H - B, class: "vc-grid vc-vgrid" });
    add("text", { x: X(r.window), y: H - 8, "text-anchor": "middle", class: "vc-ax" }, `${r.window}d`);
  }
  const band = (a: keyof ConeRow, b: keyof ConeRow, alpha: number) => {
    const up = rows.map((r) => `${X(r.window).toFixed(1)},${Y(r[b] as number).toFixed(1)}`);
    const dn = rows.slice().reverse().map((r) => `${X(r.window).toFixed(1)},${Y(r[a] as number).toFixed(1)}`);
    add("polygon", { points: [...up, ...dn].join(" "), fill: VIOLET, "fill-opacity": alpha, stroke: "none" });
  };
  band("min", "max", 0.18);
  band("p10", "p90", 0.32);
  band("p25", "p75", 0.55);
  const line = (k: keyof ConeRow, color: string, w: number, dash = "") =>
    add("polyline", { points: rows.map((r) => `${X(r.window).toFixed(1)},${Y(r[k] as number).toFixed(1)}`).join(" "), fill: "none", stroke: color, "stroke-width": w, ...(dash ? { "stroke-dasharray": dash } : {}) });
  line("p50", VIOLET, 1.6);
  line("now", TODAY, 2.2);
  for (const r of rows) {
    const c = add("circle", { cx: X(r.window), cy: Y(r.now!), r: 3.4, fill: TODAY, stroke: "var(--chart-bg)", "stroke-width": 1 });
    tip(c, `${r.window}d: ${t("hoje", "today")} ${vp(r.now, 2)} · p${num(r.percentile, 0)} · ${t("mediana", "median")} ${vp(r.p50)} · [${vp(r.min)} – ${vp(r.max)}]`);
  }
  const last = rows[rows.length - 1];
  add("text", { x: X(last.window) - 6, y: Y(last.now!) - 7, "text-anchor": "end", class: "vc-ax", fill: TODAY }, `${t("hoje", "today")} ${vp(last.now)}`);
  for (const p of ivs) {
    const x = X(Math.max(5, Math.min(260, p.sessions!))), y = Y(p.iv), r = 5;
    const dia = add("polygon", { points: `${x},${y - r} ${x + r},${y} ${x},${y + r} ${x - r},${y}`, fill: p.proxy ? "none" : IV_COLOR, stroke: IV_COLOR, "stroke-width": 1.4,
                                 ...(p.proxy ? { "stroke-dasharray": "2 1.5" } : {}) });
    tip(dia, `${p.index ?? p.source} ${vp(p.iv, 2)} · ${date(p.date)}${p.proxy ? t(" (referência: EWZ em US$)", " (reference: EWZ in USD)") : ""}`);
    add("text", { x: x + 7, y: y + 3, class: "vc-ax", fill: IV_COLOR }, `${p.index ?? "IV"}${p.proxy ? "*" : ""}`);
  }
  return s;
}

function niceStep(raw: number): number {
  const p = Math.pow(10, Math.floor(Math.log10(Math.max(raw, 1e-9))));
  const m = raw / p;
  return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 5 ? 5 : 10) * p;
}

// ------------------------------------------------------------------ RMAP

const RM_YEARS = ["3Y", "5Y", "10Y", "20Y"];
const RM_KS = ["K2", "K3", "K4", "K5"];
const RM_SPANS = ["3M", "6M", "12M", "24M", "60M"];
const RM_CTRL = new Set([...RM_YEARS, ...RM_KS, ...RM_SPANS, "D", "W"]);
// Regimes: bull --up, sideways muted (a second sideways state fainter), bear orange, crash --down; assets --series-N.
const REG_COLORS: Record<string, string> = { alta: "var(--up)", lateral: "var(--text-muted)", baixa: "var(--series-2)", crash: "var(--down)" };
const LATERAL2 = "var(--text-faint)";
const ASSET_COLORS = Array.from({ length: 8 }, (_, i) => `var(--series-${i + 1})`);
const VOL_NAMES: [string, string][] = [["Calmo", "Calm"], ["Transição", "Transition"], ["Estresse", "Stress"]];
const volColor = (i: number) => ["var(--up)", "var(--warn)", "var(--down)"][i];
const regColor = (key: string, label?: string) => (key === "lateral" && label && /\d$/.test(label) && !label.endsWith(" 1") ? LATERAL2 : REG_COLORS[key] ?? "var(--text-muted)");
const hidden = new Set<string>();   // per session: lanes the user hid with the eye

function parseList(tokens: string[]): { tickers: string[]; list: string | null } {
  const tk = tokens.filter((x) => !RM_CTRL.has(x));
  if (tk[0]?.startsWith("@")) return { tickers: watchListTickers(tk[0].slice(1)), list: tk[0].slice(1) };
  const out: string[] = [];
  for (let i = 0; i < tk.length; i++) {
    const [id, used] = withMarket(tk[i], tk[i + 1]);
    out.push(id);
    i += used;
  }
  return { tickers: out, list: null };
}

register({
  name: "RMAP",
  title: ["Mapa de regimes (vários ativos)", "Regime map (multi-asset)"],
  tails: [...RM_YEARS, ...RM_KS, ...RM_SPANS, "D", "W"],
  usage: "RMAP [@LISTA | TICKER …] [3Y|5Y|10Y|20Y] [K2|K3|K4|K5] [D|W] [3M|6M|12M|24M|60M]",
  examples: ["RMAP", "RMAP @PRINCIPAL", "RMAP PETR4 VALE3 ITUB4 K3"],
  help: [
    "Mapa de regimes de vários ativos: para cada ativo (uma lista do W com @LISTA, tickers digitados, ou a cesta macro padrão — Ibovespa, BOVA11, S&P 500 (SPY), dólar PTAX, Brent, ouro, bitcoin e IRFM11 como proxy de juros pré, já que a taxa DI não é uma série de preço), o regime atual do HMM (o mesmo modelo e cache do REGM: K estados, padrão 4, retornos diários ou semanais, N anos) com a probabilidade filtrada no último pregão, há quantos pregões o caminho de Viterbi está nesse regime e o retorno do segmento, e o estado de volatilidade GARCH (o mesmo do VOLS: Calmo < p50, Transição p50–p85, Estresse > p85) com σ e percentil. O mapa mostra uma faixa por ativo ao longo do tempo (3M a 60M, padrão 12M) colorida pelo regime de Viterbi; o olho na legenda oculta uma faixa. Clique num ativo para abrir o REGM (ou o botão VOLS). Até 24 ativos, ajustados em paralelo (4 de cada vez); os modelos usam toda a amostra (rótulos e limiares dentro da amostra): descreve, não prevê.",
    "Regime map of many assets: for each asset (a W list with @LIST, typed tickers, or the default macro basket — Ibovespa, BOVA11, S&P 500 (SPY), USD/BRL PTAX, Brent, gold, bitcoin and IRFM11 as a fixed-rate proxy, since the DI rate is not a price series), the current HMM regime (the same model and cache as REGM: K states, default 4, daily or weekly returns, N years) with the filtered probability at the last bar, how many sessions the Viterbi path has been in it and the segment's return, and the GARCH volatility state (the same as VOLS: Calm < p50, Transition p50–p85, Stress > p85) with σ and percentile. The map shows one lane per asset over time (3M to 60M, default 12M) coloured by the Viterbi regime; the eye in the legend hides a lane. Click an asset to open REGM (or the VOLS button). Up to 24 assets, fitted in parallel (4 at a time); the models use the whole sample (in-sample labels and thresholds): it describes, it does not forecast.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const years = tails.find((x) => RM_YEARS.includes(x)) ?? "10Y";
    const kTok = tails.find((x) => RM_KS.includes(x)) ?? "K4";
    const freq = tails.includes("W") ? "W" : "D";
    const span = tails.find((x) => RM_SPANS.includes(x)) ?? "12M";
    const listToks = tails.filter((x) => !RM_CTRL.has(x));
    const { tickers, list } = parseList(listToks);
    const go = (o: { years?: string; k?: string; freq?: string; span?: string; list?: string[] }) => {
      const y = o.years ?? years, k = o.k ?? kTok, f = o.freq ?? freq, sp = o.span ?? span;
      v.retail([...(o.list ?? listToks), ...(y !== "10Y" ? [y] : []), ...(k !== "K4" ? [k] : []), ...(f !== "D" ? [f] : []), ...(sp !== "12M" ? [sp] : [])]);
    };
    const sel = (opts: [string, string][], cur: string, on: (x: string) => void, title: string) =>
      el("select", { class: "dark-select rm-sel", title, onchange: (e: Event) => on((e.target as HTMLSelectElement).value) },
        ...opts.map(([val, lab]) => el("option", { value: val, selected: val === cur }, lab)));
    v.tool.replaceChildren(
      el("button", { class: `chip ${!listToks.length ? "on" : ""}`, onclick: () => go({ list: [] }), title: t("Cesta macro padrão", "Default macro basket") }, t("Macro", "Macro")),
      el("button", { class: `chip ${list && list.toUpperCase() === mainListName() ? "on" : ""}`, onclick: () => go({ list: [`@${mainListName()}`] }), title: t("Lista principal do W", "W main list") }, `W @${mainListName()}`),
      el("span", { class: "tb-gap" }),
      sel([["D", "1d"], ["W", "1w"]], freq, (f) => go({ freq: f }), t("Intervalo dos retornos", "Return interval")),
      sel(RM_KS.map((k) => [k, k.slice(1)]), kTok, (k) => go({ k }), t("Número de regimes (estados)", "Number of regimes (states)")),
      el("span", { class: "tb-gap" }),
      ...RM_YEARS.map((y) => el("button", { class: `chip ${y === years ? "on" : ""}`, onclick: () => go({ years: y }), title: t("Amostra do ajuste", "Fit sample") }, t(y.replace("Y", "A"), y))),
      el("span", { class: "tb-gap" }),
      sel(RM_SPANS.map((s) => [s, s]), span, (s) => go({ span: s }), t("Período exibido no mapa", "Period shown on the map")));
    if (listToks.length && !tickers.length)
      return emptyState(v, `Lista vazia ou inexistente: ${listToks.join(" ")}`, `Empty or unknown list: ${listToks.join(" ")}`, ["RMAP", "W"]);
    loading(v, t("preços, HMM e GARCH de cada ativo", "prices, HMM and GARCH of each asset"));
    try {
      const d = await api(`/api/rmap?${qs({ tickers: tickers.join(",") || undefined, years: parseInt(years), k: kTok.slice(1), freq, span })}`, { signal: v.signal });
      renderMap(v, d);
    } catch (e) {
      showError(v, e);
    }
  },
});

function renderMap(v: View, d: any) {
  const ok = (d.rows as any[]).filter((r) => !r.error);
  const bad = (d.rows as any[]).filter((r) => r.error);
  if (!ok.length) {
    fill(v.body, el("div", { class: "err" }, el("strong", {}, t("Nenhum ativo pôde ser ajustado", "No asset could be fitted")),
      ...bad.map((r) => el("div", {}, `${r.ticker}: ${r.error}`))));
    return;
  }
  const colorOf = new Map(ok.map((r, i) => [r.ticker, ASSET_COLORS[i % ASSET_COLORS.length]]));
  const nameOf = (r: any) => (r.label ? t(r.label, r.label_en) : r.name && r.name !== r.ticker ? `${r.ticker}` : r.ticker);
  const regLabel = (r: any) => t(r.regime.label, r.regime.label_en);
  const kParam = `K${d.k}`, yParam = `${d.years}Y`;
  const openRegm = (tk: string) => v.run(`${tk} REGM ${yParam !== "10Y" ? yParam : ""} ${kParam !== "K4" ? kParam : ""} ${d.freq === "W" ? "W" : ""}`.replace(/\s+/g, " ").trim());
  const openVols = (tk: string) => v.run(`${tk} VOLS ${yParam}`);

  // ---- map: lanes + legend
  const mapHost = el("div", { class: "rm-map" });
  const draw = () => mapHost.replaceChildren(lanesSvg(ok.filter((r) => !hidden.has(r.ticker)), d, colorOf, openRegm));
  const legend = el("div", { class: "rm-key" },
    el("div", { class: "rm-key-h" }, el("span", {}, t("Legenda", "Legend")), el("span", {}, t("Ativo", "Asset"))),
    ...ok.map((r) => {
      const eye = el("button", { class: `rm-eye ${hidden.has(r.ticker) ? "off" : ""}`, title: t("Mostrar/ocultar a faixa", "Show/hide the lane") }, hidden.has(r.ticker) ? "◌" : "◉");
      eye.addEventListener("click", (e) => {
        e.stopPropagation();
        if (hidden.has(r.ticker)) hidden.delete(r.ticker); else hidden.add(r.ticker);
        eye.classList.toggle("off", hidden.has(r.ticker));
        eye.textContent = hidden.has(r.ticker) ? "◌" : "◉";
        draw();
      });
      return el("div", { class: "rm-key-r", title: nameOf(r) },
        el("span", { class: "rm-key-n", onclick: () => openRegm(r.ticker) }, el("i", { style: { background: colorOf.get(r.ticker) } }), r.ticker), eye);
    }),
    el("div", { class: "rm-key-sep" }),
    ...[["alta", "Alta", "Bull"], ["lateral", "Lateral", "Sideways"], ["baixa", "Baixa", "Bear"], ["crash", "Crash", "Crash"]].map(([k, pt, en]) =>
      el("div", { class: "rm-key-r rm-reg" }, el("span", {}, el("i", { style: { background: REG_COLORS[k] } }), t(pt, en)))));
  draw();

  // ---- table
  const volChip = (r: any) => (r.vol ? el("span", { class: "rm-chip", style: { background: volColor(r.vol.state) } }, t(...VOL_NAMES[r.vol.state])) : "—");
  const cols: Col<any>[] = [
    { key: "ticker", label: t("Ativo", "Asset"), raw: (r) => r.ticker,
      fmt: (_, r) => el("span", { class: "rm-asset" }, el("i", { style: { background: colorOf.get(r.ticker) } }), el("b", {}, r.ticker), r.label ? el("span", { class: "muted" }, ` ${t(r.label, r.label_en)}`) : null),
      title: (r) => [r.name, r.source].filter(Boolean).join(" · ") },
    { key: "regime", label: t("Regime HMM", "HMM regime"), raw: (r) => r.regime.label,
      fmt: (_, r) => el("span", { class: "rm-chip", style: { color: regColor(r.regime.key, r.regime.label), borderColor: regColor(r.regime.key, r.regime.label) } }, regLabel(r).toUpperCase()),
      title: (r) => t(`μ ${pct(r.regime.mu_ann, 1)} a.a. · σ ${pct(r.regime.sigma_ann, 1)} a.a.${r.regime.viterbi_state !== r.regime.state ? ` · Viterbi: ${r.regime.viterbi_label}` : ""}`,
                      `μ ${pct(r.regime.mu_ann, 1)} p.a. · σ ${pct(r.regime.sigma_ann, 1)} p.a.${r.regime.viterbi_state !== r.regime.state ? ` · Viterbi: ${r.regime.viterbi_label_en}` : ""}`) },
    { key: "prob", label: t("Prob.", "Prob."), num: true, raw: (r) => r.regime.prob, fmt: (_, r) => pct(r.regime.prob, 0),
      headTitle: t("Probabilidade filtrada do regime no último pregão", "Filtered regime probability at the last bar") },
    { key: "days", label: t("Pregões no regime", "Sessions in regime"), num: true, raw: (r) => r.regime.days, fmt: (_, r) => num(r.regime.days, 0),
      headTitle: t("Duração do segmento atual do caminho de Viterbi", "Length of the current Viterbi segment") },
    { key: "since", label: t("Desde", "Since"), raw: (r) => r.regime.since, fmt: (_, r) => date(r.regime.since) },
    { key: "segret", label: t("Ret. no regime", "Return in regime"), num: true, raw: (r) => r.regime.return, fmt: (_, r) => `${r.regime.return > 0 ? "+" : ""}${pct(r.regime.return, 1)}`,
      cls: (_, r) => signClass(r.regime.return) },
    { key: "sigma", label: t("σ GARCH", "GARCH σ"), num: true, raw: (r) => r.vol?.now, fmt: (_, r) => vp(r.vol?.now, 1),
      title: (r) => r.vol_error ?? (r.vol ? `σ∞ ${vp(r.vol.sigma_inf)} · p50 ${vp(r.vol.p50)} · p85 ${vp(r.vol.p85)}` : undefined) },
    { key: "vpct", label: t("Pctl σ", "σ pctl"), num: true, raw: (r) => r.vol?.percentile, fmt: (_, r) => (r.vol ? `p${num(r.vol.percentile, 0)}` : "—") },
    { key: "vstate", label: t("Estado vol", "Vol state"), raw: (r) => r.vol?.state, fmt: (_, r) => volChip(r) },
    { key: "vspell", label: t("Pregões no estado", "Sessions in state"), num: true, raw: (r) => r.vol?.spell, fmt: (_, r) => (r.vol ? num(r.vol.spell, 0) : "—") },
    { key: "asof", label: t("Último", "Last"), raw: (r) => r.as_of, fmt: (_, r) => date(r.as_of) },
    { key: "open", label: "", fmt: (_, r) => el("span", { class: "rm-open" },
      el("button", { class: "chip", onclick: (e: Event) => { e.stopPropagation(); openRegm(r.ticker); } }, "REGM"),
      el("button", { class: "chip", onclick: (e: Event) => { e.stopPropagation(); openVols(r.ticker); } }, "VOLS")) },
  ];

  const notes = [
    t(`HMM gaussiano K = ${d.k}, retornos ${d.freq === "W" ? "semanais" : "diários"}, ${d.years} anos; GARCH(1,1) na mesma janela. Rótulos, limiares e faixas usam toda a amostra (informação futura): descrição, não sinal operável.`,
      `Gaussian HMM K = ${d.k}, ${d.freq === "W" ? "weekly" : "daily"} returns, ${d.years} years; GARCH(1,1) on the same window. Labels, thresholds and bands use the whole sample (future information): a description, not a trading signal.`),
    d.default_basket ? t("Cesta padrão: IRFM11 (ETF do IRF-M, títulos prefixados) representa os juros — a taxa DI não é uma série de preço com retornos aqui.",
                         "Default basket: IRFM11 (IRF-M ETF, fixed-rate bonds) stands in for rates — the DI rate is not a price series with returns here.") : "",
    d.dropped?.length ? t(`Acima do limite de ${d.max_tickers} ativos (fora): ${d.dropped.join(", ")}.`, `Over the ${d.max_tickers}-asset limit (left out): ${d.dropped.join(", ")}.`) : "",
    bad.length ? t(`Sem resultado: ${bad.map((r) => `${r.ticker} (${r.error})`).join("; ")}.`, `No result: ${bad.map((r) => `${r.ticker} (${r.error})`).join("; ")}.`) : "",
    ...ok.filter((r) => r.vol_error).map((r) => t(`${r.ticker}: GARCH indisponível (${r.vol_error}).`, `${r.ticker}: GARCH unavailable (${r.vol_error}).`)),
  ].filter(Boolean).join(" ");

  fill(v.body, el("div", { class: "rm-root" },
    el("div", { class: "rm-top" },
      el("div", { class: "card rm-card rm-mapcard" }, el("div", { class: "card-h" }, el("span", {}, t("Mapa de Regimes HMM", "HMM Regime Map")),
        el("span", { class: "rm-hint" }, `${date(d.since)} → ${date(d.as_of)}`)), mapHost),
      legend),
    table(ok, cols, { sortable: true, onRow: (r) => openRegm(r.ticker) }),
    el("div", { class: "note" }, notes)));
  v.setExport(() => ({ name: `RMAP_K${d.k}_${d.freq}_${d.years}A`,
    header: ["ticker", "regime", "prob", "sessions_in_regime", "since", "segment_return", "garch_vol_pct", "vol_percentile", "vol_state", "sessions_in_state", "as_of"],
    rows: ok.map((r) => [r.ticker, r.regime.label, r.regime.prob, r.regime.days, r.regime.since, r.regime.return, r.vol?.now, r.vol?.percentile,
                         r.vol ? VOL_NAMES[r.vol.state][0] : null, r.vol?.spell, r.as_of]) }));
  v.status({ source: [...new Set(ok.map((r) => r.source).filter(Boolean))].join(" · "), base: `HMM K${d.k} ${d.freq} · ${d.years}A · GARCH(1,1)`,
             badge: "fresh", badgeText: t(`${ok.length} ativos · ${num(d.elapsed_ms / 1000, 1)} s`, `${ok.length} assets · ${num(d.elapsed_ms / 1000, 1)} s`) });
}

/** One lane per asset over [since, as_of], coloured by the Viterbi regime; regime names in wide bands; end marker. */
function lanesSvg(rows: any[], d: any, colorOf: Map<string, string>, open: (tk: string) => void): SVGSVGElement {
  const LH = 26, L = 8, R = 64, T = 6, B = 20, W = 900;
  const H = T + Math.max(1, rows.length) * LH + B;
  const { s, add } = svg(W, H, "rm-svg");
  const t0 = Date.parse(d.since), t1 = Math.max(Date.parse(d.as_of), ...rows.map((r) => Date.parse(r.as_of)));
  const X = (iso: string) => L + ((Date.parse(iso) - t0) / (t1 - t0 || 1)) * (W - L - R);
  // month ticks
  const start = new Date(t0);
  const months = (t1 - t0) / (30.4 * 86400e3);
  const every = months > 30 ? 6 : months > 14 ? 3 : 1;
  for (let m = new Date(Date.UTC(start.getUTCFullYear(), start.getUTCMonth() + 1, 1)); m.getTime() <= t1; m = new Date(Date.UTC(m.getUTCFullYear(), m.getUTCMonth() + every, 1))) {
    const iso = m.toISOString().slice(0, 10);
    add("line", { x1: X(iso), x2: X(iso), y1: T, y2: H - B, class: "rm-grid" });
    add("text", { x: X(iso), y: H - 6, "text-anchor": "middle", class: "rm-ax" },
        m.getUTCMonth() === 0 ? String(m.getUTCFullYear()) : m.toLocaleDateString(t("pt-BR", "en-US"), { month: "short", timeZone: "UTC" }).replace(".", ""));
  }
  rows.forEach((r, i) => {
    const y = T + i * LH + 3, h = LH - 8;
    const g = add("g", { class: "rm-lane" });
    g.addEventListener("click", () => open(r.ticker));
    const lane = r.lane as [string, string, number][];
    lane.forEach(([from, to, st], j) => {
      const x1 = X(from), x2 = j + 1 < lane.length ? X(lane[j + 1][0]) : X(to) + 2;
      const s0 = r.states[st];
      const col = regColor(s0.key, s0.label);
      const rect = add("rect", { x: x1.toFixed(1), y, width: Math.max(1, x2 - x1).toFixed(1), height: h, fill: col, "fill-opacity": 0.32 }, undefined, g);
      tip(rect, `${r.ticker} · ${t(s0.label, s0.label_en)} · ${date(from)} → ${date(to)}`);
      if (x2 - x1 > 70) add("text", { x: ((x1 + x2) / 2).toFixed(1), y: y + h / 2 + 4, "text-anchor": "middle", class: "rm-band" }, t(s0.label, s0.label_en).toUpperCase(), g);
    });
    // asset trail line through the lane and the labelled end marker (as the reference's markers)
    const c = colorOf.get(r.ticker)!;
    const xe = X(r.as_of);
    add("line", { x1: X(lane[0]?.[0] ?? d.since), x2: xe, y1: y + h - 2, y2: y + h - 2, stroke: c, "stroke-width": 1.2, "stroke-opacity": 0.8 }, undefined, g);
    add("rect", { x: xe - 4, y: y + h - 6, width: 8, height: 8, fill: c, rx: 1.5 }, undefined, g);
    const lab = add("text", { x: xe + 7, y: y + h / 2 + 4, class: "rm-tk", fill: c }, r.ticker.replace(/\.(US|IDX|CMD|FX|CRYPTO)$/, ""), g);
    tip(lab, `${r.ticker}: ${t(r.regime.label, r.regime.label_en)} ${pct(r.regime.prob, 0)}`);
  });
  return s;
}
