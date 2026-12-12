// SKEW and VCMP (worker volskew.py, GET /api/skew/<sec>, /api/vcmp/<sec>).
// SKEW: skew across expiries (IV of 90% of spot − 110%, 25Δ risk reversal and butterfly), the smiles by moneyness and,
// for B3, the skew of the chains already opened in this app. B3 and BTC/ETH from the IVS surface, US from OPTUS' chain.
// VCMP: implied against realised volatility over time, the spread with its mean and ±1/±2σ bands and today's z, and a
// second security or Cboe index beside it (VS).
import "./volskew.css";
import type { Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register, withMarket } from "../command";
import { date, num, pct, t } from "../format";
import { kvStrip } from "../screen";
import { el, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { withBar } from "./actbar";
import { addBands, addLine, legend, statsStrip, unitChart, type Levels, type Pt, type Stats } from "./gfkit";

const chip = (label: string, on: boolean, run: () => void, title?: string) =>
  el("button", { type: "button", class: `chip ${on ? "on" : ""}`, "aria-pressed": String(on), title, onclick: run }, label);
const vol = (x: number | null | undefined) => (x == null ? "—" : pct(x, 1));
/** A difference of two volatilities, in points. */
const pp = (x: number | null | undefined) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x * 100, 2)} p.p.`);
const seriesColor = (i: number) => `var(--series-${(i % 8) + 1})`;

// ---------------------------------------------------------------- SKEW

interface Expiry {
  expiry: string; days: number; atm_iv: number | null; iv90: number | null; iv110: number | null; skew_90_110: number | null;
  rr25: number | null; bf25: number | null; smile: { mny: number; iv: number }[];
}
interface Skew {
  ticker: string; underlying: string; market: string; spot: number; session: string; day_basis: string; expiries: Expiry[];
  history: { date: string; expiry: string; du: number; skew_90_110: number; iv90: number; iv100: number | null; iv110: number }[];
  source: string; ingested_at: string | null; stale: boolean; errors: string[];
}

const NS = "http://www.w3.org/2000/svg";
/** The smiles (IV × K/S, 70–130%) of the first expiries as one SVG; colours are tokens, so both themes follow. */
function smiles(expiries: Expiry[]): HTMLElement {
  const sets = expiries.slice(0, 6).map((e) => ({ e, pts: e.smile.filter((p) => p.mny >= 0.7 && p.mny <= 1.3) })).filter((s) => s.pts.length >= 2);
  if (!sets.length) return el("div", { class: "note" }, "—");
  const W = 640, H = 220, L = 44, R = 8, T = 8, B = 20;
  const ivs = sets.flatMap((s) => s.pts.map((p) => p.iv));
  const lo = Math.min(...ivs), hi = Math.max(...ivs) === lo ? lo + 0.01 : Math.max(...ivs);
  const x = (m: number) => L + ((m - 0.7) / 0.6) * (W - L - R);
  const y = (v: number) => T + ((hi - v) / (hi - lo)) * (H - T - B);
  const root = document.createElementNS(NS, "svg");
  root.setAttribute("viewBox", `0 0 ${W} ${H}`);
  root.setAttribute("class", "vs-smile");
  root.setAttribute("role", "img");
  root.setAttribute("aria-label", t("Sorrisos por vencimento", "Smiles by expiry"));
  const add = (tag: string, attrs: Record<string, string | number>, text?: string) => {
    const n = document.createElementNS(NS, tag);
    for (const [k, val] of Object.entries(attrs)) n.setAttribute(k, String(val));
    if (text != null) n.textContent = text;
    root.append(n);
    return n;
  };
  for (const m of [0.7, 0.8, 0.9, 1, 1.1, 1.2, 1.3]) {
    add("line", { x1: x(m), x2: x(m), y1: T, y2: H - B, class: m === 1 ? "vs-atm" : "vs-grid" });
    add("text", { x: x(m), y: H - 6, "text-anchor": "middle", class: "vs-axis" }, `${num(m * 100, 0)}%`);
  }
  for (let i = 0; i <= 4; i++) {
    const v = lo + ((hi - lo) * i) / 4;
    add("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), class: "vs-grid" });
    add("text", { x: L - 4, y: y(v) + 3, "text-anchor": "end", class: "vs-axis" }, pct(v, 0));
  }
  sets.forEach((s, i) => {
    const line = add("path", { d: s.pts.map((p, j) => `${j ? "L" : "M"}${x(p.mny).toFixed(1)},${y(p.iv).toFixed(1)}`).join(""), class: "vs-line" });
    line.setAttribute("style", `stroke: ${seriesColor(i)}`);
    const tip = document.createElementNS(NS, "title");
    tip.textContent = `${date(s.e.expiry)} · ${s.e.days} d`;
    line.append(tip);
  });
  return el("div", {}, legend(sets.map((s, i) => [`${date(s.e.expiry)} (${s.e.days} d)`, `--series-${(i % 8) + 1}`])), root as unknown as HTMLElement);
}

register({
  name: "SKEW",
  title: ["Skew de volatilidade", "Volatility skew"],
  needsSecurity: true,
  usage: "<TICKER> SKEW",
  examples: ["PETR4 SKEW", "BOVA11 SKEW", "SPY.US SKEW", "BTC-USD.CRYPTO SKEW"],
  help: [
    "A assimetria da volatilidade implícita por vencimento: IV a 90% do preço à vista menos a IV a 110% (positivo = proteção de baixa mais cara), risk reversal (call 25Δ − put 25Δ, o sinal do IVS) e butterfly de 25Δ, a estrutura a termo do skew, os sorrisos por moneyness e, nas ações da B3, a evolução do skew do vencimento mais próximo nas cadeias que este app já abriu (nada é reconstruído para trás). B3 e BTC/ETH: a mesma superfície do IVS; EUA: a cadeia do OPTUS (Cboe, Yahoo ou Nasdaq), com as IVs e deltas publicados. Sem extrapolação: fora dos strikes cotados o valor fica —. A superfície 3D está no IVS.",
    "Implied-volatility skew by expiry: IV at 90% of spot less IV at 110% (positive = downside protection dearer), 25Δ risk reversal (25Δ call − 25Δ put, IVS's sign) and butterfly, the skew term structure, smiles by moneyness and, for B3 stocks, how the nearest expiry's skew moved across the chains this app has already opened (nothing is rebuilt backwards). B3 and BTC/ETH: the same surface as IVS; US: the OPTUS chain (Cboe, Yahoo or Nasdaq) with published IVs and deltas. No extrapolation: outside the quoted strikes the value is —. The 3D surface is in IVS.",
  ],
  async render(v) {
    const sec = v.ctx.security!;
    v.tool.replaceChildren(withBar(v, { sec, title: t("Skew de volatilidade", "Volatility skew"),
      fns: [["IVS", t("Superfície", "Surface")], ["VCMP", t("Implícita × realizada", "Implied × realised")], ["HIVG", t("Histórico de IV", "IV history")]] }));
    loading(v, t("cadeia de opções", "option chain"));
    let d: Skew;
    try {
      d = await api<Skew>(`/api/skew/${encodeURIComponent(sec)}`, { signal: v.signal, timeoutMs: 180_000 });
    } catch (e) {
      showError(v, e);
      return;
    }
    const term = el("div", { class: "vs-chart" });
    const hist = el("div", { class: "vs-chart" });
    const cols: Col<Expiry>[] = [
      { key: "expiry", label: t("Vencimento", "Expiry"), fmt: (x) => date(x) },
      { key: "days", label: d.day_basis === "DU/252" ? "DU" : t("Dias", "Days"), num: true },
      { key: "atm_iv", label: "IV ATM", num: true, fmt: (x) => vol(x) },
      { key: "iv90", label: "IV 90%", num: true, fmt: (x) => vol(x) },
      { key: "iv110", label: "IV 110%", num: true, fmt: (x) => vol(x) },
      { key: "skew_90_110", label: "90 − 110", num: true, fmt: (x) => pp(x), headTitle: t("IV a 90% do à vista − IV a 110%", "IV at 90% of spot − IV at 110%") },
      { key: "rr25", label: "RR 25Δ", num: true, fmt: (x) => pp(x), headTitle: t("Call 25Δ − put 25Δ", "25Δ call − 25Δ put") },
      { key: "bf25", label: "BF 25Δ", num: true, fmt: (x) => pp(x) },
    ];
    const first = d.expiries[0];
    const points = (key: "skew_90_110" | "rr25"): Pt[] => d.expiries.map((e) => ({ t: e.expiry, v: e[key] }));
    const atm: Pt[] = d.expiries.map((e) => ({ t: e.expiry, v: e.atm_iv }));
    fill(v.body, el("div", { class: "vs-page" },
      kvStrip([
        [t("Vencimento", "Expiry"), date(first.expiry)],
        ["IV ATM", vol(first.atm_iv)],
        ["90 − 110", pp(first.skew_90_110)],
        ["RR 25Δ", pp(first.rr25)],
        ["BF 25Δ", pp(first.bf25)],
        [t("Preço", "Spot"), num(d.spot, 2)],
        [t("Pregão", "Session"), date(d.session)],
      ]),
      el("div", { class: "sect" }, t("Estrutura a termo do skew (por vencimento)", "Skew term structure (by expiry)")),
      legend([["90 − 110", "--chart-line"], ["RR 25Δ", "--series-2"], ["IV ATM", "--series-4"]]),
      term,
      table(d.expiries, cols, {}),
      el("div", { class: "sect" }, t("Sorrisos (IV × K/S)", "Smiles (IV × K/S)")),
      smiles(d.expiries),
      d.market === "B3" ? el("div", { class: "sect" }, t("Skew 90 − 110 do vencimento mais próximo nas cadeias já abertas", "90 − 110 skew of the nearest expiry across chains already opened")) : null,
      d.market === "B3" ? (d.history.length > 1 ? hist : el("div", { class: "empty" }, t("Ainda não há duas sessões capturadas: o histórico cresce ao abrir o OPT ou o OPTA.",
        "Fewer than two captured sessions yet: history grows as OPT or OPTA are opened."))) : null,
      ...(d.errors ?? []).map((e) => el("div", { class: "note" }, e))));
    const c1 = unitChart(v, term);
    addLine(v, c1, points("skew_90_110"), "pct", { token: "--chart-line", width: 2, last: true });
    addLine(v, c1, points("rr25"), "pct", { token: "--series-2", last: true });
    c1.applyOptions({ leftPriceScale: { visible: true } });
    addLine(v, c1, atm, "pct", { token: "--series-4", dashed: true, scale: "left" });
    c1.timeScale().fitContent();
    if (d.market === "B3" && d.history.length > 1) {
      const c2 = unitChart(v, hist);
      addLine(v, c2, d.history.map((h) => ({ t: h.date as string & Time, v: h.skew_90_110 })), "pct", { token: "--chart-line", width: 2, last: true });
      c2.timeScale().fitContent();
    }
    v.subtitle(`${d.ticker} · ${t("skew", "skew")}`);
    v.status({ ...sourceBadge(d.source, d.ingested_at, 60, d.stale), source: d.source, event: d.session, ingested: d.ingested_at ?? undefined,
      base: d.day_basis });
    v.setExport(() => tableExport(`skew_${d.ticker}`, d.expiries, cols as Col<any>[]));
  },
});

// ---------------------------------------------------------------- VCMP

interface Vol {
  name: string; label?: string; label_en?: string; underlying?: string; dates: string[]; iv: number[]; rv: (number | null)[];
  rv_dates?: string[]; rv_all?: number[]; spread: (number | null)[]; spread_stats: Stats; spread_levels: Levels; ratio: number | null;
  stats: { iv?: number; rv?: number | null; percentile?: number | null; date?: string | null; vrp_mean?: number | null; vrp_hit?: number | null };
  source: string; ingested_at?: string | null; stale?: boolean;
}
interface Vcmp { ticker: string; period: string; rv_window: number; main: Vol; vs: Vol | null; errors: string[] }

const PERIODS = ["1Y", "2Y", "5Y", "10Y", "MAX"];
const INDICES = ["VIX", "VIX9D", "VIX3M", "VVIX", "VXN", "RVX", "VXD", "VXEWZ", "VXEEM", "VXEFA", "VXFXI", "OVX", "GVZ", "VXSLV", "VXGDX"];

function vcmpArgs(tails: string[]) {
  const up = tails.map((x) => x.toUpperCase());
  const i = up.indexOf("VS");
  const vs = i >= 0 && up[i + 1] ? withMarket(up[i + 1], up[i + 2])[0] : undefined;
  return { period: PERIODS.find((p) => up.includes(p)) ?? "1Y", rv: up.includes("RV63") ? 63 : 21, vs };
}

register({
  name: "VCMP",
  title: ["Implícita × realizada: spread", "Implied × realised: spread"],
  needsSecurity: true,
  tails: ["1Y", "2Y", "5Y", "10Y", "MAX", "RV21", "RV63", "VS"],
  usage: "<TICKER|ÍNDICE> VCMP [1Y|2Y|5Y|10Y|MAX] [RV63] [VS <ATIVO|ÍNDICE>]",
  examples: ["SPY.US VCMP", "VIX VCMP 5Y", "PETR4 VCMP VS VXEWZ", "AAPL.US VCMP VS MSFT.US"],
  help: [
    "Volatilidade implícita contra a realizada ao longo do tempo e o spread IV − RV do mesmo dia com a média, ±1 e ±2 desvios-padrão da janela, o z e o percentil de hoje e a razão IV/RV; VS <ativo ou índice> põe um segundo ao lado. Índices da Cboe (VIX, VXN, VXEWZ, OVX…) e os ativos que eles cobrem (SPY, QQQ, AAPL, EWZ, GLD…); ações da B3 usam os retratos de IV do HIVG (abrir aqui não começa a gravar retratos: isso se faz no HIVG). Sem IV guardada, só a realizada aparece. O prêmio contra a volatilidade que se realizou depois está no HIVG.",
    "Implied against realised volatility over time and the same-day spread IV − RV with the window's mean, ±1 and ±2 standard deviations, today's z and percentile and the IV/RV ratio; VS <security or index> adds a second one. Cboe indices (VIX, VXN, VXEWZ, OVX…) and the securities they cover (SPY, QQQ, AAPL, EWZ, GLD…); B3 stocks use HIVG's IV snapshots (opening them here does not start recording snapshots: that is done in HIVG). With no stored IV, only realised vol shows. The premium against the volatility realised afterwards is in HIVG.",
  ],
  async render(v) {
    const sec = v.ctx.security!;
    const a = vcmpArgs(v.ctx.tails);
    const tails = (period: string, rv: number, vs: string | undefined) => [period, ...(rv === 63 ? ["RV63"] : []), ...(vs ? ["VS", vs] : [])];
    const vsIn = el("input", { class: "field sm gf-other", value: a.vs ?? "", spellcheck: "false", list: "vs-indices",
      placeholder: t("vs ativo ou índice", "vs security or index"), "aria-label": t("Segundo ativo ou índice", "Second security or index"),
      onkeydown: (e: KeyboardEvent) => {
        if (e.key === "Enter") v.retail(tails(a.period, a.rv, (e.target as HTMLInputElement).value.trim().toUpperCase() || undefined));
      } });
    v.tool.replaceChildren(withBar(v, { sec, title: t("Implícita × realizada", "Implied × realised"),
      fns: [["HIVG", t("Histórico de IV", "IV history")], ["SKEW", t("Skew", "Skew")], ["VCON", t("Cone de volatilidade", "Volatility cone")]] },
      el("div", { class: "toolbar" },
        el("span", { class: "chips" }, ...PERIODS.map((x) => chip(x, x === a.period, () => v.retail(tails(x, a.rv, a.vs)))),
          el("span", { class: "tb-gap" }), chip("RV21", a.rv === 21, () => v.retail(tails(a.period, 21, a.vs))), chip("RV63", a.rv === 63, () => v.retail(tails(a.period, 63, a.vs)))),
        vsIn, el("datalist", { id: "vs-indices" }, ...INDICES.map((x) => el("option", { value: x }))))));
    loading(v, "Cboe / brapi");
    let d: Vcmp;
    try {
      d = await api<Vcmp>(`/api/vcmp/${encodeURIComponent(sec)}?${qs({ period: a.period, rv: a.rv, vs: a.vs })}`, { signal: v.signal, timeoutMs: 180_000 });
    } catch (e) {
      showError(v, e);
      return;
    }
    const sides = [d.main, ...(d.vs ? [d.vs] : [])];
    const volBox = el("div", { class: "vs-chart tall" });
    const blocks = sides.map((s) => {
      const box = el("div", { class: "vs-chart" });
      const has = s.spread.some((x) => x != null);
      return { s, box, has, node: el("section", { class: "vs-side" },
        el("div", { class: "sect" }, t(`Spread IV − RV${d.rv_window} · ${s.name}`, `IV − RV${d.rv_window} spread · ${s.name}`)),
        has ? statsStrip(s.spread_stats, "pct", s.dates.at(-1)) : null,
        has ? box : el("div", { class: "empty" }, t("Sem histórico de volatilidade implícita guardado: use o HIVG (retrato ou backfill).",
          "No implied-volatility history stored: use HIVG (snapshot or backfill)."))) };
    });
    const lines: [string, string][] = sides.flatMap((s, i): [string, string][] => [[`${s.name} IV`, i ? "--series-4" : "--chart-line"], [`${s.name} RV${d.rv_window}`, i ? "--series-6" : "--series-2"]]);
    fill(v.body, el("div", { class: "vs-page" },
      kvStrip(sides.flatMap((s): [string, string][] => [
        [`${s.name} IV`, vol(s.stats.iv)], [`RV${d.rv_window}`, vol(s.stats.rv ?? undefined)],
        [t("IV − RV", "IV − RV"), pp(s.spread.at(-1))], ["IV/RV", s.ratio == null ? "—" : num(s.ratio, 2)],
      ])),
      legend(lines), volBox, ...blocks.map((b) => b.node), ...d.errors.map((e) => el("div", { class: "note" }, e))));
    const c = unitChart(v, volBox);
    sides.forEach((s, i) => {
      const rv: Pt[] = s.rv_dates ? s.rv_dates.map((x, j) => ({ t: x, v: s.rv_all![j] })) : s.dates.map((x, j) => ({ t: x, v: s.rv[j] }));
      addLine(v, c, s.dates.map((x, j) => ({ t: x, v: s.iv[j] })), "pct", { token: i ? "--series-4" : "--chart-line", width: 2, last: true });
      addLine(v, c, rv, "pct", { token: i ? "--series-6" : "--series-2" });
    });
    c.timeScale().fitContent();
    for (const b of blocks) {
      if (!b.has) continue;
      const chart = unitChart(v, b.box);
      const pts: Pt[] = b.s.dates.map((x, i) => ({ t: x, v: b.s.spread[i] }));
      addBands(v, chart, pts, b.s.spread_levels, "pct");
      addLine(v, chart, pts, "pct", { token: "--chart-line", width: 2, last: true });
      chart.timeScale().fitContent();
    }
    v.subtitle(`${sides.map((s) => s.name).join(" × ")} · ${d.period}`);
    v.status({ ...sourceBadge(d.main.source, d.main.ingested_at, 60 * 24 * 3, d.main.stale), source: d.main.source,
      event: d.main.stats.date ?? undefined, base: t(`IV anual · RV${d.rv_window} √252`, `annual IV · RV${d.rv_window} √252`) });
    v.setExport(() => ({
      name: `vcmp_${d.ticker}_${d.period}`, header: ["name", "date", "iv", "rv", "spread"],
      rows: sides.flatMap((s) => s.dates.map((x, i) => [s.name, x, s.iv[i], s.rv[i], s.spread[i]])),
    }));
  },
});
