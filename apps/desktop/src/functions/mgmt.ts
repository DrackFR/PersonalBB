// VTGT (vol targeting / position sizing) and PAIR (pairs / cointegration, PAIR SCAN). Worker: vtgt.py, pairs.py.
// VTGT: the LEDGER portfolio (no tickers) or a typed list ("PETR4:30 VALE3 IVVB11"), target annual vol, GARCH or EWMA
// σ per asset, inverse-vol / risk-parity / "scale current" weights with weight and leverage caps, lots, cash residual,
// risk contributions before × after and the monthly-rebalanced history of a vol-targeted version (no look-ahead).
// PAIR: OLS hedge ratio (and rolling), Engle–Granger ADF with MacKinnon values, half-life, z-score with ±1/±2 bands and
// an entry/exit back-test split in and out of sample; PAIR SCAN ranks every pair of a list by p-value and half-life.
import "./mgmt.css";
import { AreaSeries, createSeriesMarkers, LineSeries, type IChartApi, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register, withMarket } from "../command";
import { date, num, pct, signClass, t } from "../format";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { chartTheme, cssVar, onThemeChange } from "../design/theme";
import { makeChart } from "./charts";
import { mainListName, watchListTickers } from "./launchpad";
import { ownCard } from "./ownkit";

const shortId = (s: string) => s.replace(/\.(US|CRYPTO|CR)$/, "").replace(/-USD$/, "");
const brl = (x: number | null | undefined, d = 2) => (x == null ? "—" : `R$ ${num(x, d)}`);
const signed = (x: number | null | undefined, d = 1) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const gap = () => el("span", { class: "mg-gap" });
const lbl = (s: string) => el("span", { class: "mg-lbl" }, s);
const kpi = (label: string, value: string | Node, sub?: string | Node | null, title?: string, cls = "") =>
  el("div", { class: `kpi sm mg-kpi ${cls}`, title }, el("div", { class: "kpi-l" }, label), el("div", { class: "kpi-v" }, value), sub ? el("div", { class: "kpi-f" }, sub) : null);
const card = (title: string, ...body: (Node | null)[]) => el("section", { class: "card mg-card" }, el("div", { class: "card-h" }, el("span", {}, title)), ...body);
// Colours are token references ("var(--accent)"): CSS paints swatches from them directly, charts resolve them through
// res() and repaint on a theme change (watchTheme).
const accent = () => "var(--accent)";
const muted = () => "var(--text-muted)";
const res = (c: string) => (c.startsWith("var(") ? cssVar(c.slice(4, -1)) : c);
/** A token / colour at `alpha` as rgba() (lightweight-charts cannot parse color-mix); the canvas normalises any CSS colour. */
function rgba(color: string, alpha: number): string {
  const ctx = document.createElement("canvas").getContext("2d");
  if (!ctx) return color;
  ctx.fillStyle = "#000"; ctx.fillStyle = res(color);
  const m = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(ctx.fillStyle);
  return m ? `rgba(${parseInt(m[1], 16)}, ${parseInt(m[2], 16)}, ${parseInt(m[3], 16)}, ${alpha})` : ctx.fillStyle;
}
const painters = new WeakMap<IChartApi, (() => void)[]>();
const onPaint = (c: IChartApi, fn: () => void) => { (painters.get(c) ?? painters.set(c, []).get(c)!).push(fn); };
/** Charts of a screen repaint (chart theme and every registered series / line colour) when the theme changes. */
function watchTheme(v: View, charts: IChartApi[]) {
  v.onDispose(onThemeChange(() => {
    for (const c of charts) {
      const th = chartTheme();
      c.applyOptions({ layout: { ...th.layout, background: { color: cssVar("--bg-panel") } }, grid: th.grid, rightPriceScale: th.rightPriceScale, timeScale: th.timeScale });
      for (const fn of painters.get(c) ?? []) fn();
    }
  }));
}

/** A number box in the toolbar: Enter re-tails with `prefix<value>` replacing any token matching `rx`. */
function numBox(v: View, label: string, value: string, rx: RegExp, prefix: string, title: string, width = 46) {
  const input = el("input", { class: "field sm mg-num", value, title, style: { width: `${width}px` } }) as HTMLInputElement;
  input.addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    const raw = input.value.trim().replace(",", ".");
    const rest = v.ctx.tails.filter((x) => !rx.test(x));
    v.retail(raw && Number.isFinite(Number(raw)) ? [...rest, `${prefix}${raw}`] : rest);
  });
  // label and box stay together when the toolbar wraps in a narrow panel
  return [el("span", { class: "mg-pair" }, lbl(label), input)];
}

const chipGroup = (v: View, opts: [string, string, string?][], cur: string, group: string[], dflt?: string) =>
  opts.map(([tail, label, title]) => el("button", { class: `chip ${tail === cur ? "on" : ""}`, title,
    onclick: () => v.retail([...v.ctx.tails.filter((x) => !group.includes(x)), ...(tail === dflt ? [] : [tail])]) }, label));

/** Lightweight chart in a fixed-height box with a legend line above it. */
function chartBox(legend: (Node | string)[], cls = "mg-chart") {
  const box = el("div", { class: "chart-box" });
  const wrap = el("div", { class: cls }, el("div", { class: "chart-wrap" }, el("div", { class: "chart-legend" }, ...legend), box));
  return { wrap, box };
}
const lineOf = (c: IChartApi, color: string, width = 2, extra: Record<string, unknown> = {}) => {
  const s = c.addSeries(LineSeries, { color: res(color), lineWidth: width as 1 | 2 | 3 | 4, priceLineVisible: false, ...extra });
  onPaint(c, () => s.applyOptions({ color: res(color) }));
  return s;
};
const priceLine = (c: IChartApi, s: ReturnType<typeof lineOf>, color: string, o: Record<string, unknown>) => {
  const l = s.createPriceLine({ color: res(color), ...o } as any);
  onPaint(c, () => l.applyOptions({ color: res(color) }));
  return l;
};
const pts = (dates: string[], vals: (number | null)[]) =>
  dates.flatMap((d, i) => (vals[i] == null ? [] : [{ time: d as Time, value: vals[i] as number }]));
const swatch = (color: string, text: string, dashed = false) =>
  el("span", { class: "mg-sw" }, el("i", { style: { borderTopColor: color, borderTopStyle: dashed ? "dashed" : "solid" } }), text);

// ================================================================== VTGT
const MODELS: [string, string, string][] = [["GARCH", "GARCH", "σ GARCH(1,1) do próximo pregão / next-session GARCH(1,1) σ"],
  ["EWMA", "EWMA", "σ EWMA λ = 0,94 (RiskMetrics)"]];
const METHODS = (): [string, string, string][] => [
  ["IVOL", "1/σ", t("Inverso da volatilidade", "Inverse volatility")],
  ["RP", t("Paridade", "Parity"), t("Paridade de risco (contribuições iguais)", "Risk parity (equal contributions)")],
  ["SCALE", t("Escalar", "Scale"), t("Escalar os pesos atuais até o alvo", "Scale the current weights to the target")]];
const LOTS = (): [string, string, string][] => [
  ["LOTAUTO", t("lote auto", "auto lot"), t("B3: ações e units 100; FIIs, ETFs e BDRs 1; EUA 1; cripto fracionário", "B3: shares and units 100; FIIs, ETFs and BDRs 1; US 1; crypto fractional")],
  ["LOT100", "100", t("Lote padrão de 100 para B3", "Standard lot of 100 for B3")],
  ["LOT1", "1", t("Mercado fracionário (1 ação)", "Odd-lot market (1 share)")],
  ["FRAC", t("fração", "fraction"), t("Sem arredondamento", "No rounding")]];
const WINDOWS = ["6M", "1Y", "2Y", "3Y"];
const BTS = (): [string, string, string][] => [["BT0", t("sem hist.", "no hist."), t("Sem back-test", "No back-test")],
  ["BT3", t("3A", "3Y"), t("Back-test de 3 anos", "3-year back-test")], ["BT5", t("5A", "5Y"), t("Back-test de 5 anos", "5-year back-test")],
  ["BT10", t("10A", "10Y"), t("Back-test de 10 anos", "10-year back-test")]];
const MODEL_T = ["GARCH", "EWMA"], METHOD_T = ["IVOL", "RP", "SCALE"], LOT_T = ["LOTAUTO", "LOT100", "LOT1", "FRAC"], BT_T = ["BT0", "BT3", "BT5", "BT10"];
const V_RX = { target: /^T\d+(\.\d+)?$/, max: /^MAX\d+(\.\d+)?$/, lev: /^LEV\d+(\.\d+)?$/, cap: /^CAP\d+(\.\d+)?$/ };
const V_FIXED = new Set([...MODEL_T, ...METHOD_T, ...LOT_T, ...WINDOWS, ...BT_T]);
const vOpt = (x: string) => V_FIXED.has(x) || Object.values(V_RX).some((r) => r.test(x));
const valOf = (tails: string[], rx: RegExp, pre: string) => tails.find((x) => rx.test(x))?.slice(pre.length);
const METHOD_NAME: Record<string, [string, string]> = { ivol: ["Inverso da vol", "Inverse vol"], rp: ["Paridade de risco", "Risk parity"], scale: ["Escalar atuais", "Scale current"] };

/** Entries from the tails: '@LIST' (a W list), typed "TICKER[:peso]" tokens (market words folded), or [] = portfolio. */
function vEntries(tails: string[]): { entries: string[]; label: string } {
  const rest = tails.filter((x) => !vOpt(x));
  const at = rest.find((x) => x.startsWith("@"));
  if (at) {
    const name = at.slice(1) || mainListName();
    return { entries: watchListTickers(name), label: `@${name}` };
  }
  const out: string[] = [];
  for (let i = 0; i < rest.length; i++) {
    const [tk, w] = rest[i].split(":");
    const [id, used] = withMarket(tk, rest[i + 1]);
    out.push(w ? `${id}:${w}` : id);
    i += used;
  }
  return { entries: out, label: out.join(" ") };
}

register({
  name: "VTGT",
  title: ["Vol-targeting / tamanho de posição", "Vol targeting / position sizing"],
  tails: [...V_FIXED],
  usage: "VTGT [TICKER[:peso%] … | @LISTA] [T15] [GARCH|EWMA] [IVOL|RP|SCALE] [MAX40] [LEV1.5] [LOTAUTO|LOT100|LOT1|FRAC] [CAP100000] [6M|1Y|2Y|3Y] [BT0|BT3|BT5|BT10]   (sem tickers: carteira do LEDGER)",
  examples: ["VTGT", "VTGT PETR4 VALE3 ITUB4 BOVA11 T12", "VTGT PETR4:40 VALE3:30 IVVB11 RP MAX35"],
  help: [
    "Dimensiona posições para uma vol anual-alvo (padrão 15%). Sem tickers usa a carteira do LEDGER (posições atuais, USD pela PTAX); ou uma lista digitada (TICKER:peso% — sem pesos, pesos iguais) ou @LISTA do W. σ de cada ativo por GARCH(1,1) (σ do próximo pregão) ou EWMA λ = 0,94; correlação amostral dos retornos diários na janela (1A padrão); vol da carteira √(w'Σw). Pesos: inverso da vol (1/σ), paridade de risco (contribuições de risco iguais, solver iterativo) ou escalar os pesos atuais; depois escalados até o alvo, com teto por ativo (MAX%) e de exposição/alavancagem (LEV×, padrão 1 = sem alavancagem). Quantidades arredondadas para baixo ao lote (B3 100; FIIs/ETFs/BDRs 1; LOT1 fracionário; FRAC sem arredondar), caixa residual, contribuição de risco antes × depois. Histórico: vol realizada que uma versão com vol-alvo teria tido (rebalanceamento mensal, só dados até cada data — sem look-ahead; GARCH reajustado a cada ano), contra a mesma carteira sem alvo. Caixa rende 0%.",
    "Sizes positions to a target annual vol (default 15%). Without tickers it uses the LEDGER portfolio (current positions, USD at PTAX); or a typed list (TICKER:weight% — no weights, equal weights) or a W @LIST. Each asset's σ by GARCH(1,1) (next-session σ) or EWMA λ = 0.94; sample correlation of daily returns in the window (1Y default); portfolio vol √(w'Σw). Weights: inverse vol (1/σ), risk parity (equal risk contributions, iterative solver) or scale the current weights; then scaled to the target, with a per-asset cap (MAX%) and an exposure/leverage cap (LEV×, default 1 = no leverage). Quantities rounded down to the lot (B3 100; FIIs/ETFs/BDRs 1; LOT1 odd lot; FRAC unrounded), cash residual, risk contribution before × after. History: the realised vol a vol-targeted version would have had (monthly rebalancing, only data up to each date — no look-ahead; GARCH re-fitted yearly), against the same portfolio without a target. Cash earns 0%.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const { entries, label } = vEntries(tails);
    const target = valOf(tails, V_RX.target, "T") ?? "15";
    const model = tails.find((x) => MODEL_T.includes(x)) ?? "GARCH";
    const method = tails.find((x) => METHOD_T.includes(x)) ?? "IVOL";
    const lot = tails.find((x) => LOT_T.includes(x)) ?? "LOTAUTO";
    const win = tails.find((x) => WINDOWS.includes(x)) ?? "1Y";
    const bt = tails.find((x) => BT_T.includes(x)) ?? "BT5";
    const maxW = valOf(tails, V_RX.max, "MAX") ?? "";
    const lev = valOf(tails, V_RX.lev, "LEV") ?? "";
    const cap = valOf(tails, V_RX.cap, "CAP") ?? "";
    const src = el("input", { class: "field wide mg-src", value: label, placeholder: t("vazio = carteira · PETR4:30 VALE3 · @LISTA", "empty = portfolio · PETR4:30 VALE3 · @LIST"),
      title: t("Tickers (opcional :peso%) separados por espaço, ou @LISTA do W; vazio = carteira do LEDGER", "Tickers (optional :weight%) separated by spaces, or a W @LIST; empty = LEDGER portfolio") }) as HTMLInputElement;
    src.addEventListener("keydown", (e) => {
      if (e.key === "Enter") v.retail([...src.value.trim().toUpperCase().split(/\s+/).filter(Boolean), ...tails.filter(vOpt)]);
    });
    v.tool.replaceChildren(
      src, el("button", { class: `chip ${entries.length ? "" : "on"}`, title: t("Usar a carteira do LEDGER", "Use the LEDGER portfolio"),
        onclick: () => v.retail(tails.filter(vOpt)) }, t("Carteira", "Portfolio")), gap(),
      ...numBox(v, t("alvo %", "target %"), target, V_RX.target, "T", t("Vol anual-alvo em % (Enter)", "Target annual vol in % (Enter)")), gap(),
      ...chipGroup(v, MODELS, model, MODEL_T, "GARCH"), gap(),
      ...chipGroup(v, METHODS(), method, METHOD_T, "IVOL"), gap(),
      ...numBox(v, t("máx %", "max %"), maxW, V_RX.max, "MAX", t("Peso máximo por ativo em % (vazio = sem teto)", "Max weight per asset in % (empty = no cap)")),
      ...numBox(v, t("alav ×", "lev ×"), lev, V_RX.lev, "LEV", t("Exposição bruta máxima (1 = sem alavancagem)", "Max gross exposure (1 = no leverage)"), 40), gap(),
      ...chipGroup(v, LOTS(), lot, LOT_T, "LOTAUTO"), gap(),
      ...numBox(v, t("capital", "capital"), cap, V_RX.cap, "CAP", t("Capital em R$ (vazio: valor de mercado da carteira ou R$ 100 mil)", "Capital in BRL (empty: portfolio market value or R$ 100k)"), 78), gap(),
      lbl(t("corr", "corr")), ...chipGroup(v, WINDOWS.map((w) => [w, w, t("Janela da correlação", "Correlation window")] as [string, string, string]), win, WINDOWS, "1Y"), gap(),
      ...chipGroup(v, BTS(), bt, BT_T, "BT5"));
    loading(v, t("preços, GARCH e histórico", "prices, GARCH and history"));
    try {
      const d = await api(`/api/vtgt?${qs({
        tickers: entries.length ? entries.join(",") : undefined, target, model: model.toLowerCase(), method: method.toLowerCase(),
        max_w: maxW || undefined, lev: lev || undefined, lot: { LOTAUTO: "auto", LOT100: "100", LOT1: "1", FRAC: "frac" }[lot],
        capital: cap || undefined, window: win, bt: bt.slice(2) })}`, { signal: v.signal });
      if (d.empty) {
        return emptyState(v, "Carteira vazia no LEDGER — digite tickers (ex.: PETR4:30 VALE3) ou uma @LISTA",
          "Empty LEDGER portfolio — type tickers (e.g. PETR4:30 VALE3) or a @LIST", ["VTGT PETR4 VALE3 ITUB4 BOVA11", "VTGT @" + mainListName()]);
      }
      renderVtgt(v, d);
    } catch (e) {
      showError(v, e);
    }
  },
});

function renderVtgt(v: View, d: any) {
  const p = d.portfolio;
  const P = d.params;
  const port = d.mode === "portfolio";
  const tgt = P.target as number;
  const volCls = (x: number) => (Math.abs(x - tgt) <= 0.2 * tgt ? "ok" : x > tgt ? "hi" : "lo");
  const head = el("div", { class: "mg-head" },
    el("div", { class: "mg-big-wrap" },
      el("div", { class: "mg-cap" }, `${t("Vol-alvo", "Vol target")} · ${port ? t("carteira", "portfolio") : t("lista", "list")} · ${P.model.toUpperCase()}`),
      el("div", { class: "mg-big" }, num(tgt, 1), el("span", { class: "mg-unit" }, "% a.a.")),
      el("div", { class: "mg-sub" }, `${t(...METHOD_NAME[P.method])} · ${t("capital", "capital")} ${brl(d.capital, 0)} (${d.capital_source})`)),
    el("div", { class: "kpis sm mg-kpis" },
      kpi(t("Vol atual", "Current vol"), `${num(p.vol_before, 1)}%`, `${t("exposição", "exposure")} ${pct(p.exposure_before, 0)}`,
        t("√(w'Σw) com os pesos atuais", "√(w'Σw) at the current weights"), volCls(p.vol_before)),
      kpi(t("Vol sugerida", "Suggested vol"), `${num(p.vol_after, 1)}%`, `${t("pesos-alvo", "target weights")} ${num(p.vol_target_weights, 1)}%`,
        t("Com as quantidades arredondadas ao lote", "With quantities rounded to the lot"), volCls(p.vol_after)),
      kpi(t("Exposição", "Exposure"), pct(p.exposure_after, 0), `${t("alvo", "target")} ${pct(p.exposure_target, 0)}`, t("Σ pesos após o arredondamento", "Σ weights after rounding")),
      kpi(t("Caixa residual", "Cash residual"), el("span", { class: signClass(p.cash_residual) }, brl(p.cash_residual, 0)),
        p.cash_residual < 0 ? t("financiado", "financed") : pct(p.cash_residual / d.capital, 1)),
      kpi(t("Diversificação", "Diversification"), num(p.div_after ?? p.div_before, 2), `${t("antes", "before")} ${num(p.div_before, 2)}`,
        t("Σ w σ / σ carteira (1 = sem benefício de diversificação)", "Σ w σ / portfolio σ (1 = no diversification benefit)"))));
  const notes = [...(d.notes ?? [])];
  if (d.fx_note) notes.push(d.fx_note);
  if (d.excluded?.length) notes.push(`${t("fora (moeda)", "excluded (currency)")}: ${d.excluded.join(", ")}`);
  const errs = Object.entries(d.errors ?? {}) as [string, string][];
  const noteBox = notes.length || errs.length
    ? el("div", { class: "note warn mg-notes" }, ...notes.map((n) => el("div", {}, n)), ...errs.map(([k, e]) => el("div", { class: "mg-err" }, `${k}: ${e}`)))
    : null;

  // method comparison strip (click to switch)
  const tok: Record<string, string> = { ivol: "IVOL", rp: "RP", scale: "SCALE" };
  const comp = el("div", { class: "mg-methods" }, ...Object.entries(d.comparison as Record<string, any>).map(([m, c]) =>
    el("button", { class: `mg-method ${m === P.method ? "on" : ""}`, disabled: !!c.error, title: c.error ?? "",
      onclick: () => v.retail([...v.ctx.tails.filter((x) => !METHOD_T.includes(x)), ...(m === "ivol" ? [] : [tok[m]])]) },
      el("b", {}, t(...METHOD_NAME[m])),
      c.error ? el("span", { class: "mg-err" }, c.error)
        : el("span", {}, `σ ${num(c.vol, 1)}% · ${t("exp.", "exp.")} ${pct(c.exposure, 0)} · ${t("máx", "max")} ${pct(c.max_weight, 0)} · DR ${num(c.div_ratio, 2)}`))));

  const cols: Col<any>[] = [
    { key: "ticker", label: t("Ativo", "Asset"), fmt: (x) => el("button", { class: "mg-link", onclick: () => v.run(`${x} GARCH`) }, shortId(x)) },
    { key: "price", label: t("Preço R$", "Price BRL"), num: true, fmt: (x) => num(x, 2), headTitle: t("Último fechamento (USD → BRL pela PTAX)", "Last close (USD → BRL at PTAX)") },
    { key: "sigma", label: "σ a.a.", num: true, fmt: (x, r) => el("span", { title: r.sigma_model.toUpperCase() }, `${num(x, 1)}%`) },
    { key: "w_now", label: t("Peso atual", "Weight now"), num: true, fmt: (x) => pct(x, 1) },
    ...(port ? [{ key: "qty_now", label: t("Qtd atual", "Qty now"), num: true, fmt: (x: number) => num(x, x % 1 ? 4 : 0) } as Col<any>] : []),
    { key: "w_target", label: t("Peso-alvo", "Target wt"), num: true, fmt: (x, r) => el("span", { class: r.capped ? "mg-capped" : "" }, `${pct(x, 1)}${r.capped ? " ⊤" : ""}`),
      headTitle: t("Antes do arredondamento; ⊤ = no teto por ativo", "Before rounding; ⊤ = at the per-asset cap") },
    { key: "qty", label: t("Qtd sugerida", "Suggested qty"), num: true, fmt: (x, r) => num(x, r.lot ? 0 : 4) },
    ...(port ? [{ key: "dqty", label: "Δ Qtd", num: true, cls: (x: number) => signClass(x), fmt: (x: number, r: any) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, r.lot ? 0 : 4)}`) } as Col<any>] : []),
    { key: "value", label: t("Valor R$", "Value BRL"), num: true, fmt: (x) => num(x, 0) },
    { key: "w_final", label: t("Peso final", "Final wt"), num: true, fmt: (x) => pct(x, 1) },
    { key: "lot", label: t("Lote", "Lot"), num: true, fmt: (x) => (x ? String(x) : t("fração", "frac")) },
    { key: "rc_before", label: t("RC antes", "RC before"), num: true, fmt: (x) => pct(x, 1), headTitle: t("Parcela do risco da carteira (Euler), pesos atuais", "Share of portfolio risk (Euler), current weights") },
    { key: "rc_after", label: t("RC depois", "RC after"), num: true, fmt: (x) => pct(x, 1), headTitle: t("Parcela do risco com as quantidades sugeridas", "Share of risk with the suggested quantities") },
  ];
  const grid = table(d.assets, cols, { sortable: true });

  const top = el("div", { class: "mg-two" },
    card(t("Contribuição de risco · antes × depois", "Risk contribution · before × after"), rcBars(d.assets)),
    card(t(`Correlação · ${P.window} · ${d.corr.n} retornos`, `Correlation · ${P.window} · ${d.corr.n} returns`), corrTable(d.corr)));

  const btSec = d.backtest ? backtestSection(v, d.backtest, tgt) : null;
  fill(v.body, el("div", { class: "mg-root" }, head, noteBox, comp, el("div", { class: "mg-grid" }, grid), top, btSec?.node ?? null));
  btSec?.draw();
  v.setExport(() => tableExport(`VTGT_${port ? "carteira" : "lista"}`, d.assets, cols));
  const srcs = [...new Set(Object.values(d.sources ?? {}) as string[])].join(" + ");
  v.subtitle(`${t("alvo", "target")} ${num(tgt, 1)}% · ${P.model.toUpperCase()} · ${t(...METHOD_NAME[P.method])}`);
  v.status({ source: `${srcs || "—"} · ${P.model === "garch" ? "GARCH(1,1)" : "EWMA 0,94"}`, event: d.as_of,
    base: t(`correlação ${P.window}, desde ${date(d.corr.since)}`, `correlation ${P.window}, from ${date(d.corr.since)}`),
    ...sourceBadge(srcs, d.computed_at, 60 * 24) });
}

function rcBars(rows: any[]): SVGSVGElement {
  const NS = "http://www.w3.org/2000/svg";
  const W = 420, rowH = 22, L = 70, R = 46, H = rows.length * rowH + 22;
  const s = document.createElementNS(NS, "svg");
  s.setAttribute("viewBox", `0 0 ${W} ${H}`);
  s.setAttribute("class", "mg-svg");
  const add = (tag: string, a: Record<string, string | number>, text?: string) => {
    const e = document.createElementNS(NS, tag);
    for (const [k, x] of Object.entries(a)) e.setAttribute(k, String(x));
    if (text != null) e.textContent = text;
    s.append(e);
    return e;
  };
  const max = Math.max(0.05, ...rows.flatMap((r) => [r.rc_before ?? 0, r.rc_after ?? 0]));
  const X = (x: number) => L + (Math.max(0, x) / max) * (W - L - R);
  rows.forEach((r, i) => {
    const y = 4 + i * rowH;
    add("text", { x: L - 6, y: y + 13, "text-anchor": "end", class: "mg-ax" }, shortId(r.ticker));
    add("rect", { x: L, y: y + 2, width: Math.max(1, X(r.rc_before ?? 0) - L), height: 7, class: "mg-bar-before" });
    add("rect", { x: L, y: y + 10, width: Math.max(1, X(r.rc_after ?? 0) - L), height: 7, class: "mg-bar-after" });
    add("text", { x: X(Math.max(r.rc_before ?? 0, r.rc_after ?? 0)) + 4, y: y + 15, class: "mg-ax" }, pct(r.rc_after, 0));
  });
  const yb = rows.length * rowH + 16;
  add("rect", { x: L, y: yb - 7, width: 10, height: 6, class: "mg-bar-before" });
  add("text", { x: L + 14, y: yb, class: "mg-ax" }, t("antes", "before"));
  add("rect", { x: L + 70, y: yb - 7, width: 10, height: 6, class: "mg-bar-after" });
  add("text", { x: L + 84, y: yb, class: "mg-ax" }, t("depois", "after"));
  return s;
}

function corrTable(c: any): HTMLElement {
  const tk = c.tickers as string[];
  return el("div", { class: "mg-corr-wrap" }, el("table", { class: "mg-corr" },
    el("thead", {}, el("tr", {}, el("th", {}, ""), ...tk.map((x) => el("th", {}, shortId(x))))),
    el("tbody", {}, ...tk.map((x, i) => el("tr", {}, el("th", {}, shortId(x)), ...tk.map((_, j) => {
      const r = c.matrix[i][j] as number;
      const a = Math.round(Math.min(1, Math.abs(r)) * 55);
      return el("td", { class: "num", style: { background: i === j ? "transparent" : `color-mix(in srgb, var(${r >= 0 ? "--accent" : "--down"}) ${a}%, transparent)` } },
        i === j ? "1" : num(r, 2));
    }))))));
}

function backtestSection(v: View, bt: any, tgt: number): { node: HTMLElement; draw: () => void } {
  if (bt.error) return { node: card(t("Histórico com vol-alvo", "Vol-targeted history"), el("div", { class: "mg-muted" }, bt.error)), draw: () => {} };
  const s = bt.stats;
  const row = (label: string, f: (x: any) => string, title?: string) =>
    el("tr", { title }, el("td", {}, label), el("td", { class: "num" }, f(s.vt)), el("td", { class: "num" }, f(s.base)));
  const stats = el("table", { class: "mg-tbl" },
    el("thead", {}, el("tr", {}, el("th", {}, ""), el("th", {}, t("Com alvo", "Targeted")), el("th", {}, t("Sem alvo", "Untargeted")))),
    el("tbody", {},
      row(t("Vol realizada", "Realised vol"), (x) => pct(x.vol, 1)),
      row(t("Desvio médio do alvo", "Mean deviation from target"), (x) => `${num(x.mad_pp, 1)} pp`, t("Média de |vol mensal − alvo|", "Mean of |monthly vol − target|")),
      row(t("Meses no alvo (±20%)", "Months on target (±20%)"), (x) => pct(x.on_target, 0)),
      row("CAGR", (x) => signed(x.cagr, 1)),
      row(t("Queda máxima", "Max drawdown"), (x) => pct(x.max_dd, 1)),
      row(t("Retorno / vol", "Return / vol"), (x) => num(x.ret_vol, 2), t("Sem taxa livre de risco; caixa rende 0%", "No risk-free rate; cash earns 0%"))),
    el("caption", { class: "mg-note" }, t(
      `${bt.rebalances} rebalanceamentos mensais de ${date(bt.start)} a ${date(bt.end)} · exposição média ${pct(bt.mean_exposure, 0)} · giro médio ${pct(bt.turnover, 1)} por rebalanceamento · caixa a 0%, sem custos`,
      `${bt.rebalances} monthly rebalances from ${bt.start} to ${bt.end} · mean exposure ${pct(bt.mean_exposure, 0)} · mean turnover ${pct(bt.turnover, 1)} per rebalance · cash at 0%, no costs`)));
  const extra = [bt.note, bt.note_garch].filter(Boolean).map((x: string) => el("div", { class: "mg-note" }, x));
  const vt = accent(), base = muted();
  const c1 = chartBox([swatch(vt, t(`Vol ${bt.rv_window}d com alvo`, `${bt.rv_window}d vol targeted`)), " ", swatch(base, t("sem alvo", "untargeted")), " ",
    swatch("var(--warn)", t(`alvo ${num(tgt, 1)}%`, `target ${num(tgt, 1)}%`), true)]);
  const c2 = chartBox([swatch(vt, t("Patrimônio com alvo", "Equity targeted")), " ", swatch(base, t("sem alvo", "untargeted")), " ",
    swatch("var(--up)", t("exposição (eixo esq.)", "exposure (left axis)"), true)], "mg-chart mg-chart-l");
  const node = el("div", { class: "mg-bt" },
    el("div", { class: "mg-sec" }, t(`Histórico · vol-alvo ${bt.model.toUpperCase()} · ${bt.years} anos`, `History · vol target ${bt.model.toUpperCase()} · ${bt.years} years`)),
    el("div", { class: "mg-two" }, c1.wrap, c2.wrap),
    el("div", { class: "mg-two" }, card(t("Resumo", "Summary"), stats, ...extra), card(t("Vol realizada por mês", "Realised vol by month"), monthBars(bt.months, tgt))));
  const draw = () => {
    const a = makeChart(v, c1.box);
    a.applyOptions({ localization: { locale: "pt-BR", priceFormatter: (x: number) => `${num(x, 1)}%` } });
    const l1 = lineOf(a, vt, 2, { title: t("com alvo", "targeted") });
    l1.setData(pts(bt.dates, bt.rv_vt));
    lineOf(a, base, 1).setData(pts(bt.dates, bt.rv_base));
    priceLine(a, l1, "var(--warn)", { price: tgt, lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: t("alvo", "target") });
    a.timeScale().fitContent();
    const b = makeChart(v, c2.box);
    b.applyOptions({ leftPriceScale: { visible: true, borderColor: cssVar("--border") } });
    onPaint(b, () => b.applyOptions({ leftPriceScale: { borderColor: cssVar("--border") } }));
    lineOf(b, vt, 2).setData(pts(bt.dates, bt.eq_vt));
    lineOf(b, base, 1).setData(pts(bt.dates, bt.eq_base));
    const ex = bt.exposure as [string, number, number][];
    const expoSeries = lineOf(b, "var(--up)", 1, { priceScaleId: "left", lineStyle: 2, lineType: 1, lastValueVisible: false,
      priceFormat: { type: "custom", formatter: (x: number) => pct(x, 0), minMove: 0.001 } });
    expoSeries.setData(ex.map((e) => ({ time: e[0] as Time, value: e[1] })));
    b.timeScale().fitContent();
    watchTheme(v, [a, b]);
  };
  return { node, draw };
}

function monthBars(months: any[], tgt: number): SVGSVGElement {
  const NS = "http://www.w3.org/2000/svg";
  const W = 460, H = 150, L = 30, R = 6, T = 8, B = 18;
  const s = document.createElementNS(NS, "svg");
  s.setAttribute("viewBox", `0 0 ${W} ${H}`);
  s.setAttribute("class", "mg-svg");
  const add = (tag: string, a: Record<string, string | number>, text?: string) => {
    const e = document.createElementNS(NS, tag);
    for (const [k, x] of Object.entries(a)) e.setAttribute(k, String(x));
    if (text != null) e.textContent = text;
    s.append(e);
    return e;
  };
  const vals = months.flatMap((m) => [m.rv_vt ?? 0, m.rv_base ?? 0]).map((x) => x * 100);
  const hi = Math.max(tgt * 1.6, ...vals);
  const Y = (x: number) => T + (1 - x / hi) * (H - T - B);
  const n = Math.max(1, months.length);
  const bw = (W - L - R) / n;
  for (const g of [0, tgt, hi]) {
    add("line", { x1: L, x2: W - R, y1: Y(g), y2: Y(g), class: g === tgt ? "mg-tgt" : "mg-gridl" });
    add("text", { x: L - 4, y: Y(g) + 3, "text-anchor": "end", class: "mg-ax" }, num(g, 0));
  }
  months.forEach((m, i) => {
    const x = L + i * bw;
    if (m.rv_base != null) add("rect", { x: x + bw * 0.1, y: Y(m.rv_base * 100), width: bw * 0.4, height: Math.max(0.5, Y(0) - Y(m.rv_base * 100)), class: "mg-bar-before" });
    if (m.rv_vt != null) {
      const r = add("rect", { x: x + bw * 0.5, y: Y(m.rv_vt * 100), width: bw * 0.4, height: Math.max(0.5, Y(0) - Y(m.rv_vt * 100)), class: "mg-bar-after" });
      r.append(Object.assign(document.createElementNS(NS, "title"), { textContent: `${m.month}: ${num(m.rv_vt * 100, 1)}% × ${num((m.rv_base ?? 0) * 100, 1)}%${m.exposure != null ? ` · ${t("exp.", "exp.")} ${pct(m.exposure, 0)}` : ""}` }));
    }
    if (m.month.endsWith("-01") || n <= 14) add("text", { x: x + bw / 2, y: H - 5, "text-anchor": "middle", class: "mg-ax" }, m.month.endsWith("-01") ? m.month.slice(0, 4) : m.month.slice(5));
  });
  return s;
}

// ================================================================== PAIR
const P_YEARS = ["1Y", "2Y", "3Y", "5Y", "10Y"];
const P_RX = { entry: /^Z\d+(\.\d+)?$/, exit: /^X\d+(\.\d+)?$/, split: /^IS\d{2}$/, window: /^W\d+$/, cost: /^C\d+(\.\d+)?$/ };
const pOpt = (x: string) => x === "SCAN" || P_YEARS.includes(x) || Object.values(P_RX).some((r) => r.test(x));

function pTickers(tails: string[]): string[] {
  const rest = tails.filter((x) => !pOpt(x));
  const at = rest.find((x) => x.startsWith("@"));
  if (at) return watchListTickers(at.slice(1) || mainListName());
  const out: string[] = [];
  for (let i = 0; i < rest.length; i++) {
    const [id, used] = withMarket(rest[i], rest[i + 1]);
    if (!out.includes(id)) out.push(id);
    i += used;
  }
  return out;
}

register({
  name: "PAIR",
  title: ["Pares / cointegração", "Pairs / cointegration"],
  tails: ["SCAN", ...P_YEARS],
  usage: "PAIR <A> <B> [1Y|2Y|3Y|5Y|10Y] [Z2] [X0.5] [IS70] [W120] [C10]   ·   PAIR SCAN <TICKERS … | @LISTA> [3Y]",
  examples: ["PAIR PETR4 PETR3", "PAIR ITUB4 BBDC4 5Y", "PAIR SCAN PETR4 PETR3 VALE3 ITUB4 BBDC4 BBAS3"],
  help: [
    "Par de ativos: razão de hedge por MQO dos log-preços (ln A = α + β ln B, e β móvel em W pregões), teste de Engle–Granger (ADF sem constante nos resíduos, defasagens por AIC, valores críticos MacKinnon 2010 e p-valor MacKinnon 1994 para 2 variáveis), meia-vida da reversão (AR(1)/OU do spread) e z-escore do spread com faixas ±1/±2. Back-test simples: z > Z (2) vende o spread, z < −Z compra; sai quando z volta para dentro de ±X (0,5); a posição definida num fechamento rende a partir do pregão seguinte (sem look-ahead), custos C bps (10) por lado; separado dentro × fora da amostra (IS70 = 70% iniciais estimam α, β e o desvio, aplicados sem reestimar aos 30% finais). ADF fora da amostra confirma se a relação se manteve. PAIR SCAN <lista> testa todos os pares (até 15 tickers), nas duas direções, e ordena por p-valor e meia-vida — com muitos pares alguns p-valores baixos são acaso (~5% a 5%). Com o pacote analysis (instalável sob demanda) o PAIR mostra também Johansen (traço e máx. autovalor, 90/95/99%, posto, vetor de cointegração × β de Engle–Granger), causalidade de Granger nos dois sentidos (em retornos, não preços) e a comparação dos p-valores MacKinnon internos com os do statsmodels. O Johansen rejeita demais em amostras finitas (≈9% a 5% com n≈525) e o F de Granger homocedástico também com volatilidade agrupada (≈10% a 5%). Sem o pacote nada muda, só aparece o link de instalação.",
    "A pair of securities: hedge ratio by OLS of log prices (ln A = α + β ln B, and a rolling β over W sessions), Engle–Granger test (ADF without constant on the residuals, lags by AIC, MacKinnon 2010 critical values and MacKinnon 1994 p-value for 2 variables), half-life of mean reversion (AR(1)/OU of the spread) and the spread's z-score with ±1/±2 bands. Simple back-test: z > Z (2) shorts the spread, z < −Z buys it; exits when z comes back inside ±X (0.5); the position from a close signal earns from the next session (no look-ahead), costs C bps (10) per side; split in × out of sample (IS70 = the first 70% estimate α, β and the deviation, applied unchanged to the last 30%). An out-of-sample ADF checks that the relation held. PAIR SCAN <list> tests every pair (up to 15 tickers), both directions, ranked by p-value and half-life — with many pairs some low p-values are luck (~5% at 5%). With the analysis pack (installable on demand) PAIR also shows Johansen (trace and max-eigenvalue, 90/95/99%, rank, cointegrating vector vs the Engle–Granger β), Granger causality both ways (on returns, not prices) and a comparison of the built-in MacKinnon p-values with statsmodels'. Johansen over-rejects in finite samples (≈9% at 5% with n≈525) and the homoskedastic Granger F does too with volatility clustering (≈10% at 5%). Without the pack nothing changes except an install link.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const scan = tails.includes("SCAN");
    const years = tails.find((x) => P_YEARS.includes(x)) ?? "3Y";
    const tickers = pTickers(tails);
    const at = tails.find((x) => x.startsWith("@") && !pOpt(x));
    const src = el("input", { class: "field wide mg-src", value: at ?? tickers.join(" "),
      placeholder: scan ? t("tickers ou @LISTA (até 15)", "tickers or @LIST (up to 15)") : t("A B (ex.: PETR4 PETR3)", "A B (e.g. PETR4 PETR3)") }) as HTMLInputElement;
    src.addEventListener("keydown", (e) => {
      if (e.key === "Enter") v.retail([...(scan ? ["SCAN"] : []), ...src.value.trim().toUpperCase().split(/\s+/).filter(Boolean), ...tails.filter((x) => pOpt(x) && x !== "SCAN")]);
    });
    const yChips = [el("select", { class: "field sm", title: t("Período", "Period"), "aria-label": t("Período", "Period"),
      onchange: (e: Event) => { const y = (e.target as HTMLSelectElement).value; v.retail([...tails.filter((x) => !P_YEARS.includes(x)), ...(y === "3Y" ? [] : [y])]); } },
      ...P_YEARS.map((y) => el("option", { value: y, selected: y === years }, t(`${y.replace("Y", "")} ${y === "1Y" ? "Ano" : "Anos"}`, `${y.replace("Y", "")} ${y === "1Y" ? "Year" : "Years"}`))))];
    const modeChip = el("button", { class: `chip ${scan ? "on" : ""}`, title: t("Varrer todos os pares de uma lista", "Scan every pair of a list"),
      onclick: () => v.retail(scan ? tails.filter((x) => x !== "SCAN") : ["SCAN", ...tails]) }, "SCAN");
    if (scan) {
      v.tool.replaceChildren(src, modeChip, gap(), ...yChips);
      if (tickers.length < 2) return emptyState(v, "Informe ao menos 2 tickers ou uma @LISTA", "Give at least 2 tickers or a @LIST", ["PAIR SCAN PETR4 PETR3 VALE3 ITUB4 BBDC4 BBAS3"]);
      loading(v, t("preços e testes de cointegração", "prices and cointegration tests"));
      try {
        const d = await api(`/api/pair/scan?${qs({ tickers: tickers.slice(0, 40).join(","), years: years.replace("Y", "") })}`, { signal: v.signal });
        renderScan(v, d, years);
      } catch (e) {
        showError(v, e);
      }
      return;
    }
    const z = valOf(tails, P_RX.entry, "Z") ?? "2", x = valOf(tails, P_RX.exit, "X") ?? "0.5";
    const split = valOf(tails, P_RX.split, "IS") ?? "70", w = valOf(tails, P_RX.window, "W") ?? "120", c = valOf(tails, P_RX.cost, "C") ?? "10";
    v.tool.replaceChildren(src, modeChip, gap(), ...yChips, gap(),
      ...numBox(v, t("entrada z", "entry z"), z, P_RX.entry, "Z", t("|z| de entrada (Enter)", "Entry |z| (Enter)"), 38),
      ...numBox(v, t("saída z", "exit z"), x, P_RX.exit, "X", t("|z| de saída", "Exit |z|"), 38),
      ...numBox(v, t("amostra %", "in-sample %"), split, P_RX.split, "IS", t("Parcela inicial usada para estimar (30–95)", "Initial share used to estimate (30–95)"), 34),
      ...numBox(v, t("β móvel", "rolling β"), w, P_RX.window, "W", t("Janela do β móvel em pregões", "Rolling β window in sessions"), 40),
      ...numBox(v, t("custo bps", "cost bps"), c, P_RX.cost, "C", t("Custo por lado em bps do bruto", "Cost per side in bps of gross"), 34));
    if (tickers.length < 2) return emptyState(v, "Informe dois tickers: PAIR A B", "Give two tickers: PAIR A B", ["PAIR PETR4 PETR3", "PAIR ITUB4 BBDC4"]);
    loading(v, t("preços dos dois ativos", "prices of both securities"));
    try {
      const d = await api(`/api/pair?${qs({ a: tickers[0], b: tickers[1], years: years.replace("Y", ""), entry: z, exit: x, split, window: w, cost: c })}`, { signal: v.signal });
      renderPair(v, d);
    } catch (e) {
      showError(v, e);
    }
  },
});

const SIGNAL: Record<string, [string, string, string]> = {
  short: ["vender spread", "short spread", "down"], long: ["comprar spread", "long spread", "up"],
  exit: ["zona de saída", "exit zone", ""], hold: ["neutro", "neutral", ""],
};

function renderPair(v: View, d: any) {
  const A = shortId(d.a), B = shortId(d.b);
  const eg = d.eg;
  const coint = eg.cointegrated_5;
  const sig = SIGNAL[d.signal];
  const head = el("div", { class: "mg-two mg-rail" },
    el("div", { class: "card mg-bigcard" },
      el("div", { class: "mg-big-wrap" },
        el("div", { class: "mg-cap" }, `${A} × ${B} · ln ${A} = ${num(d.alpha, 3)} + ${num(d.beta, 3)} · ln ${B}`),
        el("div", { class: "mg-big" }, `${d.z_now > 0 ? "+" : ""}${num(d.z_now, 2)}`, el("span", { class: "mg-unit" }, "z")),
        el("div", { class: "mg-sub" }, el("span", { class: `mg-chip ${sig[2]}` }, t(sig[0], sig[1])), ` · ${t("spread hoje", "spread today")} ${num(d.spread[d.spread.length - 1], 4)}`))),
    ownCard(t("Estatísticas do par", "Pair statistics"), [
      [t("β (hedge)", "β (hedge)"), `${num(d.beta, 3)} · R² ${num(d.r2, 2)}`, "", t(`Vender 1 de ${A} ↔ comprar β de ${B} (em valor, log-preços)`, `Short 1 of ${A} ↔ long β of ${B} (in value, log prices)`)],
      ["Engle–Granger", `p ${num(eg.pvalue, 3)} · ${coint ? t("cointegrado 5%", "cointegrated 5%") : t("não cointegrado", "not cointegrated")}`, coint ? "up" : "",
        t("p-valor MacKinnon (assintótico), dentro da amostra", "MacKinnon p-value (asymptotic), in sample")],
      ["τ ADF", `${num(eg.stat, 2)} · 5% ${num(eg.crit["5%"], 2)} · lag ${eg.lag}`],
      [t("Meia-vida", "Half-life"), d.half_life == null ? "∞" : `${num(d.half_life, d.half_life < 10 ? 1 : 0)} d`, "", t("pregões (AR(1) do spread)", "sessions (AR(1) of the spread)")],
      [t("ρ retornos", "ρ returns"), `${num(d.corr_returns, 2)} · n ${d.n}`],
      [t("Fora da amostra", "Out of sample"), d.oos_adf ? `p ${num(d.oos_adf.pvalue, 3)} · τ ${num(d.oos_adf.stat, 2)} · ${t("desde", "since")} ${date(d.split_date)}` : null, "",
        t("ADF (com constante) do spread com α, β da amostra", "ADF (with constant) of the spread with in-sample α, β")]]));
  const acc = accent();
  const cz = chartBox([swatch(acc, t("z-escore do spread", "spread z-score")), " ", swatch(muted(), "±1 / ±2", true), " ",
    el("span", { class: "mg-muted" }, t(`▼ fora da amostra a partir de ${date(d.split_date)}`, `▼ out of sample from ${d.split_date}`))], "mg-chart mg-chart-tall");
  const cb = chartBox([swatch(acc, t(`β móvel ${d.window} pregões`, `rolling β ${d.window} sessions`)), " ", swatch(muted(), t("β da amostra", "in-sample β"), true)]);
  const isC = "var(--accent)", ooC = "var(--up)";
  const ce = chartBox([swatch(isC, t("dentro da amostra", "in sample")), " ", swatch(ooC, t("fora da amostra", "out of sample"))]);
  const vbA = el("div"), vbB = el("div"), vbR = el("div");
  const cp = chartBox([el("div", { class: "mg-vbox" }, vbA, vbB)], "mg-chart mg-chart-l mg-chart-px");
  const cr = chartBox([el("div", { class: "mg-vbox" }, vbR)], "mg-chart mg-chart-rt");
  const legend = el("div", { class: "mg-pairleg" },
    el("span", {}, "Y (buy):", el("i", { class: "mg-sq", style: { background: "var(--series-8)" } }), el("span", { class: "mg-tkf" }, A)),
    el("span", {}, "X (sell):", el("i", { class: "mg-sq", style: { background: "var(--series-1)" } }), el("span", { class: "mg-tkf" }, B)),
    el("span", { class: "mg-muted" }, `▼ / ▲ ${t("Valores mín./máx.", "Min/Max values")}`));
  v.tool.append(el("span", { class: "tb-spacer" }), el("span", { class: "mg-range" }, `${d.n} ${t("observações", "observations")} · ${date(d.start)} → ${date(d.end)}`));

  const bt = d.backtest;
  const m = (k: string) => bt[k]?.metrics;
  const mrow = (label: string, f: (x: any) => string) => el("tr", {}, el("td", {}, label),
    el("td", { class: "num" }, m("is") ? f(m("is")) : "—"), el("td", { class: "num" }, m("oos") ? f(m("oos")) : "—"));
  const mt = el("table", { class: "mg-tbl" },
    el("thead", {}, el("tr", {}, el("th", {}, ""), el("th", {}, t("Dentro", "In sample")), el("th", {}, t("Fora", "Out of sample")))),
    el("tbody", {},
      mrow(t("Retorno total", "Total return"), (x) => signed(x.total, 1)),
      mrow("CAGR", (x) => signed(x.cagr, 1)),
      mrow(t("Vol a.a.", "Ann. vol"), (x) => pct(x.vol, 1)),
      mrow("Sharpe", (x) => num(x.sharpe, 2)),
      mrow(t("Queda máxima", "Max drawdown"), (x) => pct(x.max_dd, 1)),
      mrow(t("Operações", "Trades"), (x) => String(x.trades)),
      mrow(t("Acerto", "Win rate"), (x) => pct(x.win_rate, 0)),
      mrow(t("Duração média", "Avg duration"), (x) => (x.avg_days == null ? "—" : `${num(x.avg_days, 0)} d`)),
      mrow(t("Tempo posicionado", "Time in market"), (x) => pct(x.exposure, 0))),
    el("caption", { class: "mg-note" }, t(
      `Entrada |z| > ${num(d.params.entry, 1)}, saída |z| < ${num(d.params.exit, 1)}, ${num(d.params.cost_bps, 0)} bps por lado. Sharpe sem taxa livre de risco. Dentro da amostra α, β e o desvio viram toda a amostra (otimista).`,
      `Entry |z| > ${num(d.params.entry, 1)}, exit |z| < ${num(d.params.exit, 1)}, ${num(d.params.cost_bps, 0)} bps per side. Sharpe without a risk-free rate. In sample, α, β and the deviation saw the whole sample (optimistic).`)));
  const crit = eg.crit;
  const egT = el("table", { class: "mg-tbl" },
    el("tbody", {},
      el("tr", {}, el("td", {}, t("τ (ADF nos resíduos)", "τ (ADF on residuals)")), el("td", { class: "num" }, num(eg.stat, 3))),
      el("tr", {}, el("td", {}, t("Defasagens (AIC) / máx.", "Lags (AIC) / max")), el("td", { class: "num" }, `${eg.lag} / ${eg.maxlag}`)),
      el("tr", {}, el("td", {}, t("Observações (amostra)", "Observations (in sample)")), el("td", { class: "num" }, String(eg.nobs))),
      el("tr", {}, el("td", {}, t("Críticos 1% · 5% · 10%", "Critical 1% · 5% · 10%")), el("td", { class: "num" }, `${num(crit["1%"], 2)} · ${num(crit["5%"], 2)} · ${num(crit["10%"], 2)}`)),
      el("tr", {}, el("td", {}, "p-valor"), el("td", { class: "num" }, num(eg.pvalue, 4))),
      el("tr", {}, el("td", {}, t("AR(1) b · θ OU", "AR(1) b · OU θ")), el("td", { class: "num" }, `${num(d.ar_b, 4)} · ${num(d.theta, 4)}`)),
      el("tr", {}, el("td", {}, t("Desvio do spread", "Spread deviation")), el("td", { class: "num" }, num(d.sd, 4))),
      d.oos_adf ? el("tr", {}, el("td", {}, t("ADF fora da amostra τ · p", "Out-of-sample ADF τ · p")), el("td", { class: "num" }, `${num(d.oos_adf.stat, 2)} · ${num(d.oos_adf.pvalue, 3)}`)) : null),
    el("caption", { class: "mg-note" }, t(
      `${date(d.start)} a ${date(d.end)} · amostra até ${date(d.split_date)}. MacKinnon (2010) N=2 com constante; p-valor assintótico (MacKinnon 1994).`,
      `${d.start} to ${d.end} · in sample until ${d.split_date}. MacKinnon (2010) N=2 with constant; asymptotic p-value (MacKinnon 1994).`)));
  const trades = [...(bt.is?.trades ?? []), ...(bt.oos?.trades ?? [])];
  const tcols: Col<any>[] = [
    { key: "sample", label: t("Amostra", "Sample"), fmt: (x) => (x === "is" ? t("dentro", "in") : t("fora", "out")) },
    { key: "side", label: t("Lado", "Side"), fmt: (x) => (x === "long" ? t("compra spread", "long spread") : t("vende spread", "short spread")) },
    { key: "entry", label: t("Entrada", "Entry"), fmt: (x) => date(x) },
    { key: "exit", label: t("Saída", "Exit"), fmt: (x, r) => `${date(x)}${r.forced ? " *" : ""}` },
    { key: "z_entry", label: "z in", num: true, fmt: (x) => num(x, 2) },
    { key: "z_exit", label: "z out", num: true, fmt: (x) => num(x, 2) },
    { key: "days", label: t("Pregões", "Sessions"), num: true },
    { key: "ret", label: t("Retorno", "Return"), num: true, cls: (x) => signClass(x), fmt: (x) => signed(x, 2) },
  ];
  fill(v.body, el("div", { class: "mg-root" }, legend, cp.wrap, cr.wrap, head, cz.wrap,
    el("div", { class: "mg-two" }, ce.wrap, cb.wrap),
    el("div", { class: "mg-two" }, card(t("Back-test do z-escore", "z-score back-test"), mt), card("Engle–Granger", egT)),
    pairExtras(v, d),
    el("div", { class: "mg-two" },
      card(t(`Operações (${trades.length}) · * fechada no fim da amostra`, `Trades (${trades.length}) · * closed at the end of the sample`),
        trades.length ? el("div", { class: "mg-grid" }, table(trades, tcols, { sortable: true })) : el("div", { class: "mg-muted" }, t("Nenhuma operação: |z| não passou da entrada.", "No trades: |z| never crossed the entry."))))));

  // charts
  const zc = makeChart(v, cz.box);
  const zs = lineOf(zc, acc, 2, { title: "z" });
  zs.setData(pts(d.dates, d.z));
  for (const [lv, st] of [[2, 2], [1, 3], [0, 1], [-1, 3], [-2, 2]] as [number, number][]) {
    priceLine(zc, zs, lv === 0 ? muted() : Math.abs(lv) === 2 ? "var(--warn)" : muted(), { price: lv, lineWidth: 1, lineStyle: st as 1 | 2 | 3,
      axisLabelVisible: lv !== 0, title: lv ? `${lv > 0 ? "+" : ""}${lv}` : "" });
  }
  createSeriesMarkers(zs, [{ time: d.split_date as Time, position: "aboveBar", color: res(muted()), shape: "arrowDown", text: t("fora da amostra", "out of sample") }]);
  zc.timeScale().fitContent();
  const bc = makeChart(v, cb.box);
  const bs = lineOf(bc, acc, 2);
  bs.setData(pts(d.dates, d.rolling_beta));
  priceLine(bc, bs, muted(), { price: d.beta, lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: "β" });
  bc.timeScale().fitContent();
  const ec = makeChart(v, ce.box);
  if (bt.is) lineOf(ec, isC, 2).setData(pts(bt.is.dates, bt.is.equity));
  if (bt.oos) {
    const base = bt.is?.equity?.length ? bt.is.equity[bt.is.equity.length - 1] : 1;   // chain OOS on the in-sample end
    lineOf(ec, ooC, 2).setData(pts(bt.oos.dates, bt.oos.equity.map((x: number) => x * base)));
  }
  ec.timeScale().fitContent();
  // top: both prices rebased to 100 (A on the left axis, B on the right), dashed horizontal grid, min/max triangles
  const dashed = { vertLines: { visible: false }, horzLines: { style: 2 } };
  const pc = makeChart(v, cp.box);
  pc.applyOptions({ grid: dashed, leftPriceScale: { visible: true, borderColor: cssVar("--border") } });
  const CA = "var(--series-8)", CB = "var(--series-1)", CR = "var(--up)";
  const sa = lineOf(pc, CA, 2, { priceScaleId: "left" }), sb = lineOf(pc, CB, 2);
  sa.setData(pts(d.dates, d.norm_a));
  sb.setData(pts(d.dates, d.norm_b));
  const mk = (series: any, vals: (number | null)[], color: string, c: IChartApi) => {
    let lo = -1, hi = -1;
    vals.forEach((x, i) => { if (x == null) return; if (lo < 0 || x < (vals[lo] as number)) lo = i; if (hi < 0 || x > (vals[hi] as number)) hi = i; });
    const list = () => (lo < 0 ? [] : [{ time: d.dates[hi] as Time, position: "aboveBar" as const, color: res(color), shape: "arrowUp" as const },
      { time: d.dates[lo] as Time, position: "belowBar" as const, color: res(color), shape: "arrowDown" as const }].sort((p, q) => (p.time < q.time ? -1 : 1)));
    const api = createSeriesMarkers(series, list());
    onPaint(c, () => api.setMarkers(list()));
  };
  mk(sa, d.norm_a, CA, pc); mk(sb, d.norm_b, CB, pc);
  const ratio: (number | null)[] = d.norm_a.map((x: number | null, i: number) => (x == null || d.norm_b[i] == null || d.norm_b[i] === 0 ? null : x / d.norm_b[i]));
  // bottom: the ratio of the two rebased prices (computed here), green area fading out
  const rc = makeChart(v, cr.box);
  rc.applyOptions({ grid: dashed });
  const ra = rc.addSeries(AreaSeries, { lineColor: res(CR), topColor: rgba(CR, 0.45), bottomColor: rgba(CR, 0), lineWidth: 2, priceLineVisible: false });
  ra.setData(pts(d.dates, ratio));
  onPaint(rc, () => ra.applyOptions({ lineColor: res(CR), topColor: rgba(CR, 0.45), bottomColor: rgba(CR, 0) }));
  mk(ra, ratio, CR, rc);
  const lastOf = (xs: (number | null)[]) => { for (let i = xs.length - 1; i >= 0; i--) if (xs[i] != null) return xs[i] as number; return null; };
  const idx = new Map<string, number>(d.dates.map((x: string, i: number) => [x, i]));
  const paintBoxes = (i: number | null) => {
    const at = (xs: (number | null)[]) => (i == null ? lastOf(xs) : xs[i]);
    vbA.textContent = `${A}: ${num(at(d.norm_a) ?? NaN, 2)}`; vbA.className = "mg-vb-a";
    vbB.textContent = `${B}: ${num(at(d.norm_b) ?? NaN, 2)}`; vbB.className = "mg-vb-b";
    vbR.textContent = `${A}/${B}: ${num(at(ratio) ?? NaN, 4)}`;
  };
  paintBoxes(null);
  const onMove = (p: { time?: Time }) => paintBoxes(p.time == null ? null : idx.get(String(p.time)) ?? null);
  pc.subscribeCrosshairMove(onMove); rc.subscribeCrosshairMove(onMove);
  pc.timeScale().fitContent(); rc.timeScale().fitContent();
  watchTheme(v, [zc, bc, ec, pc, rc]);

  v.setExport(() => ({ name: `PAIR_${A}_${B}`, header: ["date", "z", "spread", "rolling_beta", `${A}_base100`, `${B}_base100`],
    rows: d.dates.map((x: string, i: number) => [x, d.z[i], d.spread[i], d.rolling_beta[i], d.norm_a[i], d.norm_b[i]]) }));
  v.subtitle(`${A} × ${B}`);
  const srcs = [...new Set((d.sources ?? []).filter(Boolean))].join(" + ");
  v.status({ source: `${srcs || "—"} · Engle–Granger`, event: d.end, base: t(`${d.years} anos desde ${date(d.start)}`, `${d.years} years from ${d.start}`),
    ...sourceBadge(srcs, d.computed_at, 60 * 24) });
}

/** Johansen, Granger and the MacKinnon comparison (analysis pack); without it a small link, not a blocking card. */
function pairExtras(v: View, d: any): Node {
  const ex = d.extras;
  if (!ex) {
    return el("div", { class: "note warn mg-notes" },
      el("div", {}, t("Johansen, causalidade de Granger e p-valores MacKinnon via statsmodels precisam do pacote analysis. ",
        "Johansen, Granger causality and statsmodels' MacKinnon p-values need the analysis pack. "),
        el("a", { href: "#", class: "mg-packlink", onclick: (e: Event) => {
          e.preventDefault();
          void import("../packs").then((m) => m.showPackCard(v, d.needs_pack ?? "analysis", () => v.retail([...v.ctx.tails])));
        } }, t("Instalar o pacote analysis", "Install the analysis pack"))));
  }
  const err = (x: any) => el("div", { class: "mg-muted" }, `${t("indisponível", "unavailable")}: ${x.error}`);
  const dec = (r: boolean) => el("span", { class: r ? "up" : "" }, r ? t("rejeita H0", "rejects H0") : t("não rejeita", "does not reject"));
  const cv = (a: number[]) => a.map((x) => num(x, 2)).join(" · ");
  const j = ex.johansen, g = ex.granger, mk = ex.mackinnon;
  const jBox = j?.error ? err(j) : el("div", {},
    el("table", { class: "mg-tbl" },
      el("thead", {}, el("tr", {}, el("th", {}, "H0"), el("th", {}, t("Traço", "Trace")), el("th", {}, "90 · 95 · 99%"), el("th", {}, ""),
        el("th", {}, t("Máx. autovalor", "Max-eig")), el("th", {}, "90 · 95 · 99%"), el("th", {}, ""))),
      el("tbody", {}, ...j.rows.map((r: any) => el("tr", {}, el("td", {}, r.h0), el("td", { class: "num" }, num(r.trace, 2)),
        el("td", { class: "num" }, cv(r.trace_cv)), el("td", {}, dec(r.trace_reject_5)),
        el("td", { class: "num" }, num(r.maxeig, 2)), el("td", { class: "num" }, cv(r.maxeig_cv)), el("td", {}, dec(r.maxeig_reject_5))))),
      el("caption", { class: "mg-note" }, t(
        `Posto (traço, 5%): ${j.rank} · (máx. autovalor): ${j.rank_maxeig}. Defasagens: VAR(${j.var_order ?? "—"}) por ${String(j.ic).toUpperCase()} (máx. ${j.maxlags}) → ${j.k_ar_diff} diferença(s) defasada(s); constante irrestrita; n ${j.nobs}; amostra dentro. Críticos MacKinnon–Haug–Michelis (1999).`,
        `Rank (trace, 5%): ${j.rank} · (max-eig): ${j.rank_maxeig}. Lags: VAR(${j.var_order ?? "—"}) by ${String(j.ic).toUpperCase()} (max ${j.maxlags}) → ${j.k_ar_diff} lagged difference(s); unrestricted constant; n ${j.nobs}; in sample. MacKinnon–Haug–Michelis (1999) critical values.`))),
    el("div", { class: `mg-note ${j.vector_identified ? "" : "mg-muted"}` }, t(
      `Vetor de cointegração (ln ${shortId(d.a)} = 1): (1, ${num(j.vector[1], 3)}) → β Johansen ${num(j.beta, 3)} × β Engle–Granger ${num(j.beta_eg, 3)} (dif. ${num(j.beta_diff, 3)}).${j.vector_identified ? "" : " Não significativo: posto 0, o autovetor não é uma relação de cointegração identificada."}`,
      `Cointegrating vector (ln ${shortId(d.a)} = 1): (1, ${num(j.vector[1], 3)}) → Johansen β ${num(j.beta, 3)} vs Engle–Granger β ${num(j.beta_eg, 3)} (diff ${num(j.beta_diff, 3)}).${j.vector_identified ? "" : " Not significant: rank 0, the eigenvector is not an identified cointegrating relation."}`)),
    el("div", { class: "mg-note" }, t(
      "O teste de Johansen rejeita demais em amostras finitas (≈9% ao nível de 5% com n≈525 em simulações): trate rejeições marginais com cautela.",
      "The Johansen test over-rejects in finite samples (≈9% at 5% with n≈525 in simulations): treat marginal rejections with caution.")));
  const grow = (lab: string, r: any) => el("tr", {}, el("td", {}, lab), el("td", { class: "num" }, String(r.lags)), el("td", { class: "num" }, num(r.F, 3)),
    el("td", { class: "num" }, `${r.df1}, ${r.df2}`), el("td", { class: "num" }, num(r.pvalue, 4)), el("td", {}, dec(r.reject_5)));
  const gBox = g?.error ? err(g) : el("table", { class: "mg-tbl" },
    el("thead", {}, el("tr", {}, el("th", {}, t("Direção (H0: não causa)", "Direction (H0: no causality)")), el("th", {}, t("Lags", "Lags")), el("th", {}, "F"), el("th", {}, "gl"), el("th", {}, "p"), el("th", {}, "5%"))),
    el("tbody", {}, grow(`${shortId(d.a)} → ${shortId(d.b)}`, g.a_to_b), grow(`${shortId(d.b)} → ${shortId(d.a)}`, g.b_to_a)),
    el("caption", { class: "mg-note" }, t(
      `Teste F em retornos logarítmicos (estacionários, não preços), lags por ${String(g.ic).toUpperCase()} até ${g.cap}, dentro da amostra. ${g.caveat?.[0] ?? ""}${g.ecm_hint ? " " + g.ecm_note[0] : ""}`,
      `F-test on log returns (stationary, not prices), lags by ${String(g.ic).toUpperCase()} up to ${g.cap}, in sample. ${g.caveat?.[1] ?? ""}${g.ecm_hint ? " " + g.ecm_note[1] : ""}`)));
  const mrow = (lab: string, m: any) => el("tr", {}, el("td", {}, lab), el("td", { class: "num" }, num(m.stat, 3)), el("td", { class: "num" }, num(m.p_stdlib, 4)),
    el("td", { class: "num" }, num(m.p_statsmodels, 4)), el("td", { class: "num" }, `${num(m.crit_stdlib["5%"], 3)} · ${num(m.crit_statsmodels["5%"], 3)}`),
    el("td", {}, m.differ ? el("span", { class: "down" }, t("diferem", "differ")) : t("iguais", "same")));
  const mBox = mk?.error ? err(mk) : el("table", { class: "mg-tbl" },
    el("thead", {}, el("tr", {}, el("th", {}, ""), el("th", {}, "τ"), el("th", {}, t("p (interno)", "p (built-in)")), el("th", {}, "p (statsmodels)"), el("th", {}, t("crít. 5% int. · sm", "crit 5% int. · sm")), el("th", {}, ""))),
    el("tbody", {}, mrow(t("Engle–Granger (N=2)", "Engle–Granger (N=2)"), mk.eg), mk.oos ? mrow(t("ADF fora da amostra (N=1)", "Out-of-sample ADF (N=1)"), mk.oos) : null),
    el("caption", { class: "mg-note" }, t(
      "Ambos usam a superfície de p-valor de MacKinnon (1994); os críticos de amostra finita são de MacKinnon (2010).",
      "Both use MacKinnon's (1994) p-value surface; the finite-sample critical values are MacKinnon (2010).")));
  return el("div", { class: "mg-two" }, card(t("Johansen (pacote analysis)", "Johansen (analysis pack)"), jBox),
    el("div", {}, card(t("Causalidade de Granger", "Granger causality"), gBox), card(t("MacKinnon: interno × statsmodels", "MacKinnon: built-in vs statsmodels"), mBox)));
}

function renderScan(v: View, d: any, years: string) {
  const cols: Col<any>[] = [
    { key: "rank", label: "#", num: true, width: "40px" },
    { key: "a", label: "A", fmt: (x) => shortId(x) },
    { key: "b", label: "B", fmt: (x) => shortId(x) },
    { key: "pvalue", label: "p", num: true, cls: (x) => (x < 0.05 ? "up" : ""), fmt: (x) => num(x, 3), headTitle: t("p-valor Engle–Granger (MacKinnon), ajustado pelas duas direções testadas (2×p, Bonferroni)", "Engle–Granger p-value (MacKinnon), adjusted for the two directions tested (2×p, Bonferroni)") },
    { key: "stat", label: "τ", num: true, fmt: (x) => num(x, 2) },
    { key: "half_life", label: t("Meia-vida", "Half-life"), num: true, fmt: (x) => (x == null ? "∞" : num(x, 0)) },
    { key: "beta", label: "β", num: true, fmt: (x) => num(x, 3) },
    { key: "z_now", label: t("z hoje", "z now"), num: true, cls: (x) => (x > 2 ? "down" : x < -2 ? "up" : ""), fmt: (x) => num(x, 2) },
    { key: "corr_returns", label: t("ρ retornos", "ρ returns"), num: true, fmt: (x) => num(x, 2) },
    { key: "n", label: "n", num: true },
  ];
  const errs = Object.entries(d.errors ?? {}) as [string, string][];
  fill(v.body, el("div", { class: "mg-root" },
    el("div", { class: "note warn mg-notes" },
      el("div", {}, t(`${d.valid} de ${d.tested} pares testados (${d.years} anos, as duas direções; vale a de menor p). Clique numa linha para abrir o par.`,
        `${d.valid} of ${d.tested} pairs tested (${d.years} years, both directions; the lower p is kept). Click a row to open the pair.`)),
      el("div", {}, t(`Testes múltiplos: entre pares sem relação, ~5% ficam abaixo de p 0,05 por acaso (≈ ${num(d.expected_false_5, 1)} aqui).`,
        `Multiple testing: among unrelated pairs ~5% fall below p 0.05 by chance (≈ ${num(d.expected_false_5, 1)} here).`)),
      ...errs.map(([k, e]) => el("div", { class: "mg-err" }, `${k}: ${e}`))),
    el("div", { class: "mg-grid" }, table(d.pairs, cols, { sortable: true, onRow: (r) => v.run(`PAIR ${r.a} ${r.b} ${years}`) }))));
  v.setExport(() => tableExport("PAIR_SCAN", d.pairs, cols));
  v.subtitle(`SCAN · ${d.tickers.length} tickers`);
  const srcs = [...new Set(Object.values(d.sources ?? {}) as string[])].join(" + ");
  v.status({ source: `${srcs || "—"} · Engle–Granger`, base: t(`${d.years} anos`, `${d.years} years`), ...sourceBadge(srcs, d.computed_at, 60 * 24) });
}
