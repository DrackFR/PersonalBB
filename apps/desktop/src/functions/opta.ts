// OPTA — aggregated B3 options analysis (worker: optagg.py, GET /api/opta/<ticker>): put/call ratios, open interest
// by strike and its change, max pain, gamma exposure (GEX) under a switchable dealer hypothesis, and the liquidity and
// quote age behind every number. The caveat about dealer positioning stays on screen whatever the tab. Every choice
// is a tail token, so the panel keeps it:
//   <TICKER> OPTA [AAAA-MM-DD | AAAA-MM | ALL [N<n>]] [SIGNA | SIGNB | SIGNU] [IVBRAPI] [IVSTALE] [AGE<n>] [OI<n>]
import "./opta.css";
import { portfolioToggle } from "./futoptions";
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, pct, t } from "../format";
import type { MenuItem } from "../menus";
import { actBtn, box, boxHead, head, kvRow, kvStrip, menuAct, numberKeys, pageTabs, redBar } from "../screen";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";

// ---------------------------------------------------------------- payload

type N = number | null;
type Sign = "a" | "b" | "unknown";
interface Asof { trade_date: string | null; oi_date: string | null; source: string; ingested_at: string | null }
interface Pcr {
  volume: N; oi: N; notional: N; call_volume: N; put_volume: N; call_oi: N; put_oi: N; call_notional: N; put_notional: N;
  volume_missing: number; oi_missing: number; notional_missing: number; notional_estimated: number; reasons: Record<string, string>;
}
interface Coverage { oi_used: N; oi_total: N; share: N; n_used: number; n_total: number; n_no_oi: number }
interface Strike {
  strike: number; call_oi: N; put_oi: N; total_oi: N; call_chg: N; put_chg: N; call_vol: N; put_vol: N; chg_missing: number;
}
interface OiSource { call: N; put: N; total: number; n: number; oi_dates: string[]; prev_dates: string[]; window: string }
interface OiChange {
  call: N; put: N; total: N; n_known: number; n_missing: number; sources: string[]; oi_share?: N; reason: string | null;
  by_source: Record<string, OiSource>; rejected: Record<string, number>;
}
interface PainPoint { strike: number; calls: number; puts: number; total: number }
interface MaxPain { strike: N; pain?: number; ties?: number[]; curve: PainPoint[]; distance?: N; reason: string | null }
interface Expiry {
  expiry: string; monthly: boolean; trade_date: string | null; du: N; oi_dates: string[]; n_series: number;
  coverage: Coverage; pcr: Pcr; max_pain: MaxPain; oi_change: OiChange; strikes: Strike[];
  gex: { net: N; gross: N; n_used: number }; source: string; ingested_at: string | null; stale: boolean;
}
interface GexStrike { strike: number; call: number; put: number; call_abs: number; put_abs: number; gross: number; net: N }
interface Flip {
  spots: number[]; net: number[]; level: N; crossings: number[]; distance: N; span: number; reason: string | null;
  regime: "positive" | "negative" | null;
}
interface Gex {
  convention: Sign; multiplier: number; spot: N; strikes: GexStrike[]; call: N; put: N; net: N; gross: N;
  call_gross: N; put_gross: N; call_wall: N; put_wall: N; flip: Flip | null; n_used: number;
  excluded: Record<string, number>; excluded_oi: number; oi_used: number; iv_mode: "own" | "brapi";
  hypothesis: { code: Sign; pt: string; en: string }; coverage: { oi_used: N; oi_total: N; share: N };
  stale_iv: "drop" | "keep"; iv_basis: Record<string, { n: number; oi: number; gross: number; gross_share: N }>; reason: string | null;
}
interface Bucket { n: number; oi: N; share: N; n_no_oi: number }
interface Liquidity {
  oi_total: N; stale_du: number; traded_session: Bucket; age_1_to_cut: Bucket; age_over_cut: Bucket; age_unknown: Bucket;
  no_book: Bucket; wide_spread: Bucket; no_oi: number; max_age_du: N; median_spread: N; wide_spread_cut: number;
}
interface Contract {
  symbol: string; side: "call" | "put"; strike: number; expiry: string; style: string | null; du: N; oi: N; oi_date: string | null;
  oi_chg: N; oi_chg_src: "brapi" | "captura" | null; oi_prev_date: string | null; oi_chg_note: "old_capture" | "oi_not_advanced" | null;
  volume: N; vol_session: N; trades: N; iv_basis: string | null; t_brapi: N;
  fin_volume: N; notional: N; notional_est: boolean; close: N; bid: N; ask: N; spread_pct: N; quote_date: string | null;
  age_du: N; price_basis: string | null; iv: N; iv_src: string; iv_reason: string | null; iv_own: N; iv_brapi: N; gamma: N;
  gamma_brapi: N; gex: N; flags: string[]; included: boolean;
}
interface Opta {
  underlying: string; spot: N; spot_source: string | null; trade_date: string | null; asof: Asof;
  chain_age: { du: N; days: N; ingested_at: string | null };
  params: { sign: Sign; iv: "own" | "brapi"; stale_iv: "drop" | "keep"; max_age: N; min_oi: number; span: number; all: boolean; n: number };
  expirations: string[]; selected: string[];
  rate: { annual: number; r_cont: number; source: string; series: string | null; date: string | null; override: boolean } | null;
  contract: { multiplier: number; check: string; ratio: N; n: number; basis: string };
  coverage: Coverage; filters_excluded: Record<string, number>;
  pcr: Pcr & { asof: string | null; source: string; definition: string };
  oi: { strikes: Strike[]; concentration: { top_n: number; share: N; top: { strike: number; total_oi: number; call_oi: N; put_oi: N; share: N }[];
        call_oi_wall: N; put_oi_wall: N }; change: OiChange; oi_dates: string[]; asof: string | null; source: string };
  expiries: Expiry[]; gex: Gex; liquidity: Liquidity; contracts: Contract[];
  partial: boolean; partial_reasons: string[]; caveat: { pt: string; en: string }; notes: { pt: string[]; en: string[] };
  source: string; ingested_at: string | null; stale: boolean; errors: string[]; fixture: boolean;
  capture: { saved: number; skipped: number; reason: string | null };
}

// ---------------------------------------------------------------- tails

interface Opts {
  expiry: string | null; all: boolean; n: number; sign: Sign; iv: "own" | "brapi"; staleIv: "drop" | "keep"; maxAge: number | null; minOi: number | null;
}
const EXPIRY = /^\d{4}-\d{2}(-\d{2})?$/;
const SIGN_TAIL: Record<string, Sign> = { SIGNA: "a", SIGNB: "b", SIGNU: "unknown" };

function parseTails(tails: string[]): Opts {
  const tk = tails.map((x) => x.toUpperCase());
  const num1 = (re: RegExp) => { const m = tk.map((x) => re.exec(x)).find(Boolean); return m ? Number(m[1]) : null; };
  return {
    expiry: tk.find((x) => EXPIRY.test(x)) ?? null, all: tk.includes("ALL"), n: Math.min(12, Math.max(1, num1(/^N(\d{1,2})$/) ?? 6)),
    sign: SIGN_TAIL[tk.find((x) => x in SIGN_TAIL) ?? "SIGNA"], iv: tk.includes("IVBRAPI") ? "brapi" : "own",
    staleIv: tk.includes("IVSTALE") ? "keep" : "drop",
    maxAge: ((x) => (x == null ? null : Math.min(60, x)))(num1(/^AGE(\d{1,2})$/)), minOi: num1(/^OI(\d{1,12})$/),
  };
}

const toTails = (o: Opts) => [
  ...(o.all ? ["ALL", ...(o.n !== 6 ? [`N${o.n}`] : [])] : o.expiry ? [o.expiry] : []),
  ...(o.sign !== "a" ? [Object.keys(SIGN_TAIL).find((k) => SIGN_TAIL[k] === o.sign)!] : []),
  ...(o.iv === "brapi" ? ["IVBRAPI"] : []), ...(o.staleIv === "keep" ? ["IVSTALE"] : []),
  ...(o.maxAge != null ? [`AGE${o.maxAge}`] : []), ...(o.minOi ? [`OI${o.minOi}`] : [])];

// ---------------------------------------------------------------- text

const SIGN_LABEL: Record<Sign, [string, string]> = {
  a: ["a) Dealers comprados em calls, vendidos em puts", "a) Dealers long calls, short puts"],
  b: ["b) Dealers vendidos em calls, comprados em puts", "b) Dealers short calls, long puts"],
  unknown: ["c) Desconhecido — só gama bruto", "c) Unknown — gross gamma only"],
};
const FLAG: Record<string, [string, string]> = {
  no_oi: ["sem OI", "no OI"], stale: ["parada (filtro)", "idle (filter)"], low_oi: ["OI < mínimo", "OI < minimum"],
  no_trade_session: ["sem negócio no pregão", "no trade in session"], no_book: ["sem bid/ask", "no bid/ask"],
  wide_spread: ["spread largo", "wide spread"], no_gamma: ["sem gama", "no gamma"],
  stale_iv: ["IV de fechamento antigo (fora do GEX)", "IV from an older close (out of GEX)"],
};
const BASIS: Record<string, [string, string]> = {
  close: ["negócio do pregão", "session trade"], mid: ["meio bid/ask", "bid/ask mid"],
  close_stale: ["fechamento antigo", "older close"], other: ["outra", "other"],
};
const basisText = (b: string | null) => (b ? t(...(BASIS[b] ?? [b, b])) : "—");
const IV_REASON: Record<string, [string, string]> = {
  below_intrinsic: ["prêmio abaixo do intrínseco (europeu)", "premium below European intrinsic"],
  no_time_value: ["sem valor extrínseco", "no time value"],
  above_max: ["prêmio acima do máximo teórico", "premium above theoretical max"],
  expired: ["vence hoje (DU = 0)", "expires today (DU = 0)"],
  no_price: ["sem preço (sem negócio nem bid/ask)", "no price (no trade nor bid/ask)"],
  no_spot: ["sem preço do ativo-objeto", "no underlying price"],
  no_side: ["tipo da opção desconhecido", "unknown option type"],
  no_convergence: ["IV não convergiu", "IV did not converge"],
  invalid_input: ["dados inválidos", "invalid input"],
  no_rate: ["sem taxa livre de risco", "no risk-free rate"],
  no_brapi_iv: ["sem IV da brapi", "no brapi IV"],
  no_iv: ["sem IV", "no IV"],
  no_brapi_time: ["sem prazo da brapi para converter a IV", "no brapi time to convert the IV"],
  stale_iv: ["IV de fechamento antigo", "IV from an older close"],
};
const reason = (r: string) => t(...(IV_REASON[r] ?? [r, r]));
const flagText = (f: string) => t(...(FLAG[f] ?? [f, f]));

// ---------------------------------------------------------------- formatting

const f2 = (x: N | undefined) => (x == null ? "—" : num(x, 2));
const ratio = (x: N | undefined) => (x == null ? "—" : num(x, 2));
const share = (x: N | undefined) => (x == null ? "—" : pct(x, 1));
const qty = (x: N | undefined) => (x == null ? "—" : big(x, 1));
const brl = (x: N | undefined) => (x == null ? "—" : `R$ ${big(x, 1)}`);
const sgn = (x: N | undefined, f: (v: number) => string = (v) => big(v, 1)) => (x == null ? "—" : `${x > 0 ? "+" : ""}${f(x)}`);
const dist = (x: N | undefined) => (x == null ? "" : ` (${x > 0 ? "+" : ""}${num(x * 100, 1)}%)`);
const updn = (x: N | undefined) => (x == null ? "" : x > 0 ? "scr-up" : x < 0 ? "scr-down" : "");

function asofLine(src: string, trade: string | null, oi: string | null, cov: N | undefined, extra?: string) {
  return el("div", { class: "opta-asof" },
    `${src} · ${t("pregão", "session")} ${date(trade)}`, oi ? ` · OI ${t("de", "as of")} ${date(oi)}` : "",
    cov !== undefined ? ` · ${t("base", "based on")} ${share(cov)} ${t("do OI", "of OI")}` : "", extra ? ` · ${extra}` : "");
}

// ---------------------------------------------------------------- SVG charts

const SVGNS = "http://www.w3.org/2000/svg";
function s<K extends keyof SVGElementTagNameMap>(tag: K, attrs: Record<string, string | number> = {}, ...kids: (Node | string)[]) {
  const e = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
  e.append(...kids);
  return e;
}

interface Mark { x: number; label: string; cls: string }
interface BarSeries { vals: (number | null)[]; cls: string; name: string }
const W = 900, PADL = 64, PADR = 12, PADT = 14, PADB = 22;

/** Bars per x (two series side by side, signed from the zero line), vertical markers, y labels at max/min. */
function barChart(xs: number[], series: BarSeries[], marks: Mark[], fmtY: (v: number) => string, h = 230, fmtX = (x: number) => num(x, 2)) {
  const svg = s("svg", { class: "opta-svg", viewBox: `0 0 ${W} ${h}`, role: "img" });
  const wrap = el("div", { class: "opta-chart" }, svg);
  if (!xs.length) return wrap;
  const vals = series.flatMap((x) => x.vals.filter((v): v is number => v != null));
  const ymax = Math.max(0, ...vals), ymin = Math.min(0, ...vals);
  const span = ymax - ymin || 1;
  const lo = Math.min(...xs, ...marks.map((m) => m.x)), hi = Math.max(...xs, ...marks.map((m) => m.x));
  const xr = hi - lo || 1;
  const X = (x: number) => PADL + ((x - lo) / xr) * (W - PADL - PADR);
  const Y = (y: number) => PADT + ((ymax - y) / span) * (h - PADT - PADB);
  const gaps = xs.slice(1).map((x, i) => x - xs[i]).filter((g) => g > 0);
  const step = gaps.length ? Math.min(...gaps) : xr / 10;
  const bw = Math.max(1, Math.min(18, ((step / xr) * (W - PADL - PADR)) * 0.8)) / series.length;
  svg.append(s("line", { class: "opta-zero", x1: PADL, x2: W - PADR, y1: Y(0), y2: Y(0) }));
  for (const [y, txt] of [[ymax, fmtY(ymax)], [ymin, fmtY(ymin)], [0, "0"]] as [number, string][]) {
    if (y === 0 && (ymax === 0 || ymin === 0)) continue;
    svg.append(s("text", { class: "opta-ax", x: PADL - 4, y: Y(y) + 4, "text-anchor": "end" }, txt));
  }
  series.forEach((sr, si) => {
    sr.vals.forEach((v, i) => {
      if (v == null || v === 0) return;
      const x = X(xs[i]) - (bw * series.length) / 2 + si * bw;
      const r = s("rect", { class: sr.cls, x, width: bw, y: Math.min(Y(v), Y(0)), height: Math.max(0.5, Math.abs(Y(v) - Y(0))) });
      r.append(s("title", {}, `${sr.name} · K ${fmtX(xs[i])}: ${fmtY(v)}`));
      svg.append(r);
    });
  });
  marks.forEach((m, i) => {
    const x = X(m.x);
    svg.append(s("line", { class: `opta-mark ${m.cls}`, x1: x, x2: x, y1: PADT - 4, y2: h - PADB }));
    svg.append(s("text", { class: `opta-mlab ${m.cls}`, x: x + 3, y: PADT + 6 + (i % 3) * 11 }, m.label));
  });
  svg.append(s("text", { class: "opta-ax", x: PADL, y: h - 6 }, fmtX(lo)));
  svg.append(s("text", { class: "opta-ax", x: W - PADR, y: h - 6, "text-anchor": "end" }, fmtX(hi)));
  return wrap;
}

/** Lines over a numeric x axis with a zero line and markers. */
function lineChart(xs: number[], lines: { ys: number[]; cls: string; name: string }[], marks: Mark[], fmtY: (v: number) => string, h = 200) {
  const svg = s("svg", { class: "opta-svg", viewBox: `0 0 ${W} ${h}`, role: "img" });
  const wrap = el("div", { class: "opta-chart" }, svg);
  if (xs.length < 2) return wrap;
  const all = lines.flatMap((l) => l.ys);
  const ymax = Math.max(0, ...all), ymin = Math.min(0, ...all);
  const span = ymax - ymin || 1;
  const lo = xs[0], hi = xs[xs.length - 1];
  const X = (x: number) => PADL + ((x - lo) / (hi - lo || 1)) * (W - PADL - PADR);
  const Y = (y: number) => PADT + ((ymax - y) / span) * (h - PADT - PADB);
  svg.append(s("line", { class: "opta-zero", x1: PADL, x2: W - PADR, y1: Y(0), y2: Y(0) }));
  svg.append(s("text", { class: "opta-ax", x: PADL - 4, y: Y(ymax) + 4, "text-anchor": "end" }, fmtY(ymax)));
  if (ymin < 0) svg.append(s("text", { class: "opta-ax", x: PADL - 4, y: Y(ymin) + 4, "text-anchor": "end" }, fmtY(ymin)));
  for (const l of lines) {
    const d = l.ys.map((y, i) => `${i ? "L" : "M"}${X(xs[i]).toFixed(1)},${Y(y).toFixed(1)}`).join("");
    const p = s("path", { class: l.cls, d });
    p.append(s("title", {}, l.name));
    svg.append(p);
  }
  marks.filter((m) => m.x >= lo && m.x <= hi).forEach((m, i) => {
    const x = X(m.x);
    svg.append(s("line", { class: `opta-mark ${m.cls}`, x1: x, x2: x, y1: PADT - 4, y2: h - PADB }));
    svg.append(s("text", { class: `opta-mlab ${m.cls}`, x: x + 3, y: PADT + 6 + (i % 3) * 11 }, m.label));
  });
  svg.append(s("text", { class: "opta-ax", x: PADL, y: h - 6 }, num(lo, 2)));
  svg.append(s("text", { class: "opta-ax", x: W - PADR, y: h - 6, "text-anchor": "end" }, num(hi, 2)));
  return wrap;
}

const legend = (...items: [string, string][]) =>
  el("div", { class: "opta-legend" }, ...items.map(([cls, txt]) => el("span", {}, el("i", { class: cls }), txt)));

/** Strikes inside spot ± 35% (all of them without a spot); the rest is counted under the chart. */
function nearSpot<T extends { strike: number }>(rows: T[], spot: N): { rows: T[]; out: number } {
  if (!spot) return { rows, out: 0 };
  const inside = rows.filter((r) => r.strike >= spot * 0.65 && r.strike <= spot * 1.35);
  return { rows: inside, out: rows.length - inside.length };
}

function marksFor(d: Opta, painStrike: N): Mark[] {
  const out: Mark[] = [];
  if (d.spot) out.push({ x: d.spot, label: `S ${num(d.spot, 2)}`, cls: "m-spot" });
  if (painStrike != null) out.push({ x: painStrike, label: `${t("max pain", "max pain")} ${num(painStrike, 2)}`, cls: "m-pain" });
  if (d.gex.flip?.level != null) out.push({ x: d.gex.flip.level, label: `${t("virada", "flip")} ${num(d.gex.flip.level, 2)}`, cls: "m-flip" });
  return out;
}

const chips = (items: { label: string; on: boolean; run: () => void; title?: string }[]) =>
  el("div", { class: "chips" }, ...items.map((c) => el("button", { class: `chip${c.on ? " on" : ""}`, title: c.title, onclick: c.run }, c.label)));

// ---------------------------------------------------------------- caveat (always visible)

function caveatBox(d: Opta) {
  const h = d.gex.hypothesis;
  return el("div", { class: "opta-caveat", role: "note" },
    el("b", {}, t("Atenção: ", "Caution: ")), t(d.caveat.pt, d.caveat.en),
    el("div", { class: "opta-hyp" }, t("Hipótese em uso: ", "Hypothesis in use: "), el("b", {}, t(h.pt, h.en)),
      ` · IV ${d.gex.iv_mode === "brapi" ? t("da brapi (convertida p/ DU/252)", "from brapi (converted to DU/252)") : t("própria (BS, DU/252)", "own (BS, DU/252)")}`,
      ` · ${d.gex.stale_iv === "keep" ? t("IVs de fechamento antigo mantidas no GEX", "IVs from an older close kept in GEX") : t("IVs de fechamento antigo fora do GEX", "IVs from an older close left out of GEX")}`));
}

// ---------------------------------------------------------------- page 1: OI by strike

function oiPage(d: Opta): HTMLElement {
  let pick = d.expiries.length > 1 ? "" : d.expiries[0]?.expiry ?? "";
  let mode: "oi" | "chg" | "vol" = "oi";
  const host = el("div", { class: "opta-page" });
  const paint = () => {
    const exp = d.expiries.find((e) => e.expiry === pick);
    const strikes = exp ? exp.strikes : d.oi.strikes;
    const pcrv = exp ? exp.pcr : d.pcr;
    const chg = exp ? exp.oi_change : d.oi.change;
    const cov = exp ? exp.coverage : d.coverage;
    const { rows, out } = nearSpot(strikes, d.spot);
    const key = mode === "oi" ? "oi" : mode === "chg" ? "chg" : "vol";
    const callV = rows.map((r) => (r as any)[`call_${key}`] as N);
    const putV = rows.map((r) => (r as any)[`put_${key}`] as N);
    const series: BarSeries[] = mode === "chg"
      ? [{ vals: callV, cls: "b-call", name: "ΔOI calls" }, { vals: putV, cls: "b-put", name: "ΔOI puts" }]
      : [{ vals: callV, cls: "b-call", name: mode === "oi" ? "OI calls" : t("Volume calls", "Call volume") },
         { vals: putV.map((v) => (v == null ? null : -v)), cls: "b-put", name: mode === "oi" ? "OI puts" : t("Volume puts", "Put volume") }];
    const fmtY = (v: number) => (mode === "chg" ? sgn(v) : big(Math.abs(v), 1));
    const conc = d.oi.concentration;
    const topCols: Col<any>[] = [
      { key: "strike", label: "Strike", num: true, fmt: (x) => f2(x) },
      { key: "total_oi", label: t("OI total", "Total OI"), num: true, fmt: (x) => qty(x) },
      { key: "call_oi", label: "OI calls", num: true, fmt: (x) => qty(x) },
      { key: "put_oi", label: "OI puts", num: true, fmt: (x) => qty(x) },
      { key: "share", label: t("% do OI", "% of OI"), num: true, fmt: (x) => share(x) },
    ];
    const pcrRows = [...d.expiries.map((e) => ({ name: `${date(e.expiry)}${e.monthly ? "" : " (W)"}`, du: e.du, ...e.pcr, cov: e.coverage.share })),
                     { name: t("Total selecionado", "Selected total"), du: null, ...d.pcr, cov: d.coverage.share }];
    const pcrCols: Col<any>[] = [
      { key: "name", label: t("Vencimento", "Expiry") },
      { key: "du", label: "DU", num: true, fmt: (x) => (x == null ? "" : String(x)) },
      { key: "volume", label: t("PCR vol.", "PCR vol"), num: true, fmt: (x, r) => (x == null ? el("span", { class: "muted", title: r.reasons?.volume }, "—") : ratio(x)) },
      { key: "oi", label: "PCR OI", num: true, fmt: (x) => ratio(x) },
      { key: "notional", label: t("PCR nocional", "PCR notional"), num: true, fmt: (x, r) => (x == null ? "—" : `${ratio(x)}${r.notional_estimated ? "*" : ""}`),
        headTitle: t("Prêmio negociado (valor financeiro) das puts ÷ das calls; * = parte estimada por preço médio × volume",
                     "Premium traded (traded value) of puts ÷ calls; * = partly estimated as average price × volume") },
      { key: "call_oi", label: "OI calls", num: true, fmt: (x) => qty(x) },
      { key: "put_oi", label: "OI puts", num: true, fmt: (x) => qty(x) },
      { key: "call_volume", label: t("Vol. calls", "Call vol"), num: true, fmt: (x) => qty(x) },
      { key: "put_volume", label: t("Vol. puts", "Put vol"), num: true, fmt: (x) => qty(x) },
      { key: "cov", label: t("Base OI", "OI base"), num: true, fmt: (x) => share(x), headTitle: t("Parcela do OI usada (após filtros)", "Share of OI used (after filters)") },
    ];
    host.replaceChildren(
      d.expiries.length > 1 ? chips([{ label: t("Todos", "All"), on: !pick, run: () => { pick = ""; paint(); } },
        ...d.expiries.map((e) => ({ label: date(e.expiry), on: pick === e.expiry, run: () => { pick = e.expiry; paint(); } }))]) : el("span"),
      chips([{ label: "OI", on: mode === "oi", run: () => { mode = "oi"; paint(); } },
             { label: t("Variação de OI", "OI change"), on: mode === "chg", run: () => { mode = "chg"; paint(); } },
             { label: t("Volume do pregão", "Session volume"), on: mode === "vol", run: () => { mode = "vol"; paint(); } }]),
      box(boxHead(null, mode === "oi" ? t("Contratos em aberto por strike — calls ↑, puts ↓", "Open interest by strike — calls ↑, puts ↓")
                        : mode === "chg" ? t("Variação de contratos em aberto por strike", "Change in open interest by strike")
                        : t("Volume do pregão por strike — calls ↑, puts ↓", "Session volume by strike — calls ↑, puts ↓")),
        mode === "chg" && chg.total == null
          ? el("div", { class: "opta-empty" }, t("Sem histórico de OI: a brapi não informou a variação e não há captura local anterior "
              + "(OPT/OPTA guardam uma por pregão visto). Nada é suposto zero.", "No OI history: brapi gave no change and there is no "
              + "earlier local capture (OPT/OPTA store one per session viewed). Nothing is assumed zero."))
          : barChart(rows.map((r) => r.strike), series, marksFor(d, exp?.max_pain.strike ?? null), fmtY),
        legend(["b-call", "calls"], ["b-put", "puts"], ["m-spot", t("à vista", "spot")], ["m-pain", "max pain"], ["m-flip", t("virada de gama", "gamma flip")]),
        out ? el("div", { class: "opta-asof" }, t(`${out} strikes fora de ±35% do preço não aparecem no gráfico (entram nos totais).`,
                                                  `${out} strikes outside ±35% of spot are not drawn (they count in the totals).`)) : null,
        asofLine(d.source, exp?.trade_date ?? d.trade_date, d.oi.asof, cov.share)),
      el("div", { class: "opta-cols" },
        box(boxHead(null, t("Concentração", "Concentration")),
          kvRow(t(`OI nos ${conc.top_n} maiores strikes`, `OI in top ${conc.top_n} strikes`), share(exp ? topShare(exp.strikes, conc.top_n) : conc.share)),
          kvRow(t("Parede de OI — calls", "OI wall — calls"), f2(exp ? wallOf(exp.strikes, "call_oi") : conc.call_oi_wall)),
          kvRow(t("Parede de OI — puts", "OI wall — puts"), f2(exp ? wallOf(exp.strikes, "put_oi") : conc.put_oi_wall)),
          table(exp ? topOf(exp.strikes) : conc.top, topCols, { sortable: true }),
          asofLine(d.source, d.trade_date, d.oi.asof, cov.share)),
        box(boxHead(null, t("Variação de contratos em aberto", "Change in open interest")),
          kvRow("ΔOI calls", sgn(chg.call), undefined, undefined),
          kvRow("ΔOI puts", sgn(chg.put)),
          kvRow(t("ΔOI total", "Total ΔOI"), el("span", { class: updn(chg.total) }, sgn(chg.total))),
          kvRow(t("Séries com variação conhecida", "Series with known change"), `${chg.n_known} / ${chg.n_known + chg.n_missing}`),
          kvRow(t("Origem", "Origin"), chg.sources.length ? chg.sources.map((x) => {
            const b = chg.by_source?.[x];
            const oiD = b?.oi_dates.length ? b.oi_dates.map(date).join(", ") : "—";
            return x === "brapi"
              ? t(`brapi openInterestChange (OI de ${oiD} vs pregão anterior; ${b?.n ?? 0} séries)`, `brapi openInterestChange (OI as of ${oiD} vs previous session; ${b?.n ?? 0} series)`)
              : t(`captura local de ${(b?.prev_dates ?? []).map(date).join(", ")} → OI de ${oiD} (${b?.n ?? 0} séries)`,
                  `local capture of ${(b?.prev_dates ?? []).map(date).join(", ")} → OI as of ${oiD} (${b?.n ?? 0} series)`);
          }).join(" + ") : "—"),
          Object.keys(chg.rejected ?? {}).length ? kvRow(t("Capturas recusadas pela janela", "Captures refused for their window"),
            Object.entries(chg.rejected).map(([k, n]) => `${n} ${k === "old_capture" ? t("anteriores ao pregão imediatamente anterior", "older than the previous session")
              : t("com OI da brapi ainda não atualizado", "with brapi OI not yet updated")}`).join(" · ")) : null,
          chg.reason ? el("div", { class: "opta-warn" }, chg.reason.startsWith("sem histórico")
            ? t("Sem histórico de OI — variação desconhecida (não é zero).", "No OI history — change unknown (not zero).")
            : t("Parcial: séries sem variação conhecida ficam de fora.", "Partial: series without a known change are left out.")) : null,
          asofLine(d.source, d.trade_date, d.oi.asof, chg.oi_share ?? null))),
      box(boxHead(null, t("Razão put/call", "Put/call ratio")),
        table(pcrRows, pcrCols, {}),
        el("div", { class: "opta-def" }, t("PCR vol. = volume de puts ÷ calls no pregão da cadeia (série sem negócio no pregão = 0 nesse dia); "
          + "PCR OI = contratos em aberto de puts ÷ calls; PCR nocional = prêmio negociado (valor financeiro, Σ preço × quantidade) das puts ÷ das calls. "
          + "Denominador zero ou ausente = —.",
          "PCR vol = put ÷ call volume in the chain's session (a series without a trade that session = 0 that day); PCR OI = put ÷ call open "
          + "interest; notional PCR = premium traded (traded value, Σ price × quantity) of puts ÷ calls. Zero or missing denominator = —.")),
        asofLine(d.pcr.source, d.pcr.asof, d.oi.asof, d.coverage.share, pcrv.volume_missing ? t(`${pcrv.volume_missing} séries sem volume`, `${pcrv.volume_missing} series without volume`) : undefined)));
  };
  paint();
  return host;
}

const topOf = (st: Strike[]) => {
  const tot = st.reduce((a, r) => a + (r.total_oi ?? 0), 0);
  return st.filter((r) => r.total_oi).sort((a, b) => (b.total_oi ?? 0) - (a.total_oi ?? 0)).slice(0, 10)
    .map((r) => ({ ...r, share: tot ? (r.total_oi ?? 0) / tot : null }));
};
const topShare = (st: Strike[], n: number) => {
  const tot = st.reduce((a, r) => a + (r.total_oi ?? 0), 0);
  return tot ? topOf(st).slice(0, n).reduce((a, r) => a + (r.total_oi ?? 0), 0) / tot : null;
};
const wallOf = (st: Strike[], k: "call_oi" | "put_oi") =>
  st.reduce<Strike | null>((best, r) => ((r[k] ?? 0) > ((best?.[k]) ?? 0) ? r : best), null)?.strike ?? null;

// ---------------------------------------------------------------- page 2: GEX

function basisLine(g: Gex) {
  const parts = Object.entries(g.iv_basis ?? {}).map(([k, b]) => `${basisText(k)} ${share(b.gross_share)} (${qty(b.oi)} OI)`);
  return parts.length ? kvRow(t("Gama bruto por origem do prêmio", "Gross gamma by premium basis"), parts.join(" · ")) : null;
}

function gexPage(d: Opta, go: (o: Partial<Opts>) => void, o: Opts): HTMLElement {
  const g = d.gex;
  const unknown = g.convention === "unknown";
  const { rows, out } = nearSpot(g.strikes, d.spot);
  const series: BarSeries[] = unknown
    ? [{ vals: rows.map((r) => r.call_abs), cls: "b-call", name: t("Gama bruto calls", "Call gross gamma") },
       { vals: rows.map((r) => -r.put_abs), cls: "b-put", name: t("Gama bruto puts (espelhado)", "Put gross gamma (mirrored)") }]
    : [{ vals: rows.map((r) => r.call), cls: "b-call", name: "GEX calls" }, { vals: rows.map((r) => r.put), cls: "b-put", name: "GEX puts" }];
  const marks = marksFor(d, null);
  if (g.call_wall != null) marks.push({ x: g.call_wall, label: `${t("parede calls", "call wall")} ${num(g.call_wall, 2)}`, cls: "m-cwall" });
  if (g.put_wall != null) marks.push({ x: g.put_wall, label: `${t("parede puts", "put wall")} ${num(g.put_wall, 2)}`, cls: "m-pwall" });
  const excl = Object.entries(g.excluded);
  const nExcl = excl.reduce((s, [, n]) => s + n, 0);
  // net is null either because no sign was chosen (hypothesis c) or because no series has gamma (no IV, rate or spot)
  const netNull = unknown ? t("— (sinal desconhecido)", "— (unknown sign)")
    : t(`— (sem gama/IV disponível: ${nExcl} séries fora)`, `— (no gamma/IV available: ${nExcl} series excluded)`);
  const f = g.flip;
  return el("div", { class: "opta-page" },
    chips((["a", "b", "unknown"] as Sign[]).map((x) => ({ label: t(...SIGN_LABEL[x]), on: g.convention === x, run: () => go({ sign: x }) }))),
    chips([{ label: t("IV própria (BS, DU/252)", "Own IV (BS, DU/252)"), on: o.iv === "own", run: () => go({ iv: "own" }) },
           { label: t("IV da brapi", "brapi IV"), on: o.iv === "brapi", run: () => go({ iv: "brapi" }),
             title: t("IV da brapi (dias corridos/365, binomial nas americanas), convertida para a mesma variância total em DU/252; o gama é sempre recalculado aqui com ela",
                      "brapi's IV (calendar days/365, binomial for American series), converted to the same total variance on DU/252; gamma is always recomputed here with it") }]),
    chips([{ label: t("Excluir IV de fechamento antigo", "Drop IVs from an older close"), on: o.staleIv === "drop", run: () => go({ staleIv: "drop" }),
             title: t("Séries sem negócio no pregão e sem bid e ask: a IV vem de um fechamento anterior contra o preço de hoje", "Series without a session trade and without both bid and ask: the IV comes from an older close against today's price") },
           { label: t("Manter", "Keep"), on: o.staleIv === "keep", run: () => go({ staleIv: "keep" }) }]),
    el("div", { class: "opta-caveat big" }, el("b", {}, t("O sinal do GEX é uma hipótese. ", "The GEX sign is a hypothesis. ")), t(d.caveat.pt, d.caveat.en)),
    box(boxHead(null, unknown ? t("Gama bruto por strike (sem sinal) — R$ por 1% do ativo", "Gross gamma by strike (unsigned) — R$ per 1% move")
                              : t("GEX por strike — R$ por 1% de movimento do ativo", "GEX by strike — R$ per 1% move of the underlying")),
      barChart(rows.map((r) => r.strike), series, marks, (v) => `R$ ${big(v, 1)}`),
      legend(["b-call", "calls"], ["b-put", "puts"], ["m-spot", t("à vista", "spot")], ["m-flip", t("virada", "flip")], ["m-cwall", t("parede calls", "call wall")], ["m-pwall", t("parede puts", "put wall")]),
      out ? el("div", { class: "opta-asof" }, t(`${out} strikes fora de ±35% não aparecem no gráfico (entram nos totais).`, `${out} strikes outside ±35% are not drawn (they count in the totals).`)) : null,
      asofLine(d.source, d.trade_date, d.asof.oi_date, g.coverage.share, t(`${g.n_used} séries`, `${g.n_used} series`))),
    el("div", { class: "opta-cols" },
      box(boxHead(null, t("Exposição de gama", "Gamma exposure")),
        kvRow(t("GEX líquido", "Net GEX"), el("span", { class: updn(g.net) }, g.net == null ? netNull : `R$ ${sgn(g.net)}`)),
        kvRow("GEX calls", g.call == null ? "—" : `R$ ${sgn(g.call)}`),
        kvRow("GEX puts", g.put == null ? "—" : `R$ ${sgn(g.put)}`),
        kvRow(t("Gama bruto (sem sinal)", "Gross gamma (unsigned)"), brl(g.gross)),
        kvRow(t("Parede de calls (maior gama)", "Call wall (largest gamma)"), f2(g.call_wall)),
        kvRow(t("Parede de puts (maior gama)", "Put wall (largest gamma)"), f2(g.put_wall)),
        kvRow(t("Multiplicador", "Multiplier"), `${num(g.multiplier, 0)} ${t("ação/opção", "share/option")}`),
        kvRow(t("Base de OI", "OI base"), `${share(g.coverage.share)} (${qty(g.coverage.oi_used)} / ${qty(g.coverage.oi_total)})`),
        basisLine(g),
        g.reason ? el("div", { class: "opta-warn" }, t("Nenhuma série com gama: GEX indisponível (não é zero).", "No series with gamma: GEX unavailable (not zero).")) : null,
        excl.length ? el("div", { class: "opta-warn" }, t("Fora do GEX: ", "Left out of GEX: "),
          excl.map(([k, n]) => `${reason(k)} ${n}`).join(" · "), ` — ${qty(g.excluded_oi)} ${t("opções em aberto", "open options")}`) : null,
        asofLine(d.source, d.trade_date, d.asof.oi_date, g.coverage.share)),
      box(boxHead(null, t("Virada de gama (flip)", "Gamma flip")),
        unknown || !f
          ? el("div", { class: "opta-empty" }, unknown ? t("Sem sinal não há GEX líquido nem virada. Escolha a hipótese a ou b para vê-los.",
                                                         "Without a sign there is no net GEX nor flip. Pick hypothesis a or b to see them.")
                                                       : t("Sem séries com gama: sem GEX líquido nem virada (não é zero).", "No series with gamma: no net GEX nor flip (not zero)."))
          : el("div", {},
            kvRow(t("Nível de virada", "Flip level"), f.level == null ? (f.reason ?? "—") : `${num(f.level, 2)}${dist(f.distance)}`),
            kvRow(t("Regime no preço atual", "Regime at spot"), f.regime == null ? "—" : f.regime === "positive"
              ? el("span", { class: "scr-up" }, t("gama positivo (hipótese)", "positive gamma (hypothesis)"))
              : el("span", { class: "scr-down" }, t("gama negativo (hipótese)", "negative gamma (hypothesis)"))),
            f.crossings.length > 1 ? kvRow(t("Outras trocas de sinal", "Other sign changes"), f.crossings.slice(1).map((x) => num(x, 2)).join(" · ")) : null,
            lineChart(f.spots, [{ ys: f.net, cls: "l-net", name: t("GEX líquido", "Net GEX") }], marksFor(d, null), (v) => `R$ ${big(v, 1)}`, 180),
            el("div", { class: "opta-def" }, t(`GEX líquido recalculado numa grade de ±${num(f.span * 100, 0)}% do preço, com IV, prazo e taxa de cada série fixos (sticky strike).`,
                                               `Net GEX recomputed on a ±${num(f.span * 100, 0)}% price grid, each series keeping its IV, time and rate (sticky strike).`))),
        asofLine(d.source, d.trade_date, d.asof.oi_date, g.coverage.share))),
    el("div", { class: "opta-def" }, t("GEX = Γ × OI × multiplicador × S² × 0,01 (variação em R$ da exposição em delta para 1% de movimento). "
      + "Γ = gama Black-Scholes (DU/252, r = CDI) com a IV da série (a da brapi, em dias corridos/365, é convertida para a mesma variância total); "
      + "o gama da brapi só aparece na tabela de contratos, como conferência. "
      + "Paredes = strike de maior exposição de gama em calls / em puts (sem sinal).",
      "GEX = Γ × OI × multiplier × S² × 0.01 (R$ change of the delta exposure for a 1% move). Γ = Black-Scholes gamma (DU/252, r = CDI) "
      + "with the series' IV (brapi's, on calendar days/365, is converted to the same total variance); brapi's gamma is shown only in the contracts table, as a cross-check. Walls = strike with the largest call / put gamma exposure (unsigned).")));
}

// ---------------------------------------------------------------- page 3: max pain

function painPage(d: Opta): HTMLElement {
  let pick = d.expiries[0]?.expiry ?? "";
  const host = el("div", { class: "opta-page" });
  const paint = () => {
    const e = d.expiries.find((x) => x.expiry === pick);
    if (!e) { host.replaceChildren(el("div", { class: "opta-empty" }, "—")); return; }
    const mp = e.max_pain;
    const { rows } = nearSpot(mp.curve, d.spot);
    const xs = rows.map((r) => r.strike);
    const cols: Col<PainPoint>[] = [
      { key: "strike", label: t("Preço no vencimento", "Price at expiry"), num: true, fmt: (x) => f2(x) },
      { key: "calls", label: t("Pago a titulares de calls", "Paid to call holders"), num: true, fmt: (x) => brl(x) },
      { key: "puts", label: t("Pago a titulares de puts", "Paid to put holders"), num: true, fmt: (x) => brl(x) },
      { key: "total", label: "Total", num: true, fmt: (x) => brl(x) },
    ];
    host.replaceChildren(
      d.expiries.length > 1 ? chips(d.expiries.map((x) => ({ label: `${date(x.expiry)}${x.monthly ? "" : " W"}`, on: x.expiry === pick, run: () => { pick = x.expiry; paint(); } }))) : el("span"),
      el("div", { class: "opta-cols" },
        box(boxHead(null, `Max pain — ${date(e.expiry)}`),
          kvRow("Max pain", mp.strike == null ? (mp.reason ?? "—") : `${num(mp.strike, 2)}${dist(mp.distance)}`),
          mp.ties?.length ? kvRow(t("Empates", "Ties"), mp.ties.map((x) => num(x, 2)).join(" · ")) : null,
          kvRow(t("Valor pago no max pain", "Paid at max pain"), brl(mp.pain ?? null)),
          kvRow("DU", e.du == null ? "—" : String(e.du)),
          kvRow(t("Séries / base de OI", "Series / OI base"), `${e.coverage.n_used} / ${e.coverage.n_total} · ${share(e.coverage.share)}`),
          el("div", { class: "opta-def" }, t("Strike que minimiza o valor intrínseco total pago aos titulares no vencimento, com o OI atual. Supõe "
            + "que as posições de hoje ficam abertas até o vencimento; não é previsão de preço.",
            "Strike minimising the total intrinsic value paid to holders at expiry, with today's OI. Assumes today's positions stay open to "
            + "expiry; not a price forecast.")),
          asofLine(e.source, e.trade_date, e.oi_dates.at(-1) ?? null, e.coverage.share)),
        box(boxHead(null, t("Curva de pagamento no vencimento", "Payout curve at expiry")),
          lineChart(xs, [{ ys: rows.map((r) => r.total), cls: "l-net", name: "Total" },
                         { ys: rows.map((r) => r.calls), cls: "l-call", name: "calls" },
                         { ys: rows.map((r) => r.puts), cls: "l-put", name: "puts" }],
                    marksFor(d, mp.strike), (v) => `R$ ${big(v, 1)}`, 220),
          legend(["l-net", "total"], ["b-call", "calls"], ["b-put", "puts"], ["m-spot", t("à vista", "spot")], ["m-pain", "max pain"]),
          asofLine(e.source, e.trade_date, e.oi_dates.at(-1) ?? null, e.coverage.share))),
      box(boxHead(null, t("Pagamento por preço no vencimento", "Payout by price at expiry")), table(mp.curve, cols, { sortable: true })));
  };
  paint();
  return host;
}

// ---------------------------------------------------------------- page 4: liquidity and contracts

function liqPage(d: Opta, v: View): HTMLElement {
  const L = d.liquidity;
  const buckets = [
    { name: t("Negociou no pregão da cadeia", "Traded in the chain's session"), ...L.traded_session },
    { name: t(`Sem negócio há 1–${L.stale_du} pregões`, `No trade for 1–${L.stale_du} sessions`), ...L.age_1_to_cut },
    { name: t(`Sem negócio há mais de ${L.stale_du} pregões`, `No trade for over ${L.stale_du} sessions`), ...L.age_over_cut },
    { name: t("Data do último negócio desconhecida", "Last trade date unknown"), ...L.age_unknown },
    { name: t("Sem bid ou sem ask no fechamento", "No closing bid or ask"), ...L.no_book },
    { name: t(`Spread > ${num(L.wide_spread_cut * 100, 0)}% do meio`, `Spread > ${num(L.wide_spread_cut * 100, 0)}% of mid`), ...L.wide_spread },
  ];
  const bCols: Col<any>[] = [
    { key: "name", label: t("Grupo", "Group") },
    { key: "n", label: t("Séries", "Series"), num: true, fmt: (x) => String(x) },
    { key: "oi", label: "OI", num: true, fmt: (x) => qty(x) },
    { key: "share", label: t("% do OI", "% of OI"), num: true, fmt: (x) => share(x) },
  ];
  const cCols: Col<Contract>[] = [
    { key: "symbol", label: t("Série", "Series") },
    { key: "side", label: t("Tipo", "Type"), fmt: (x) => (x === "call" ? "C" : "P") },
    { key: "expiry", label: t("Venc.", "Exp."), fmt: (x) => date(x) },
    { key: "strike", label: "Strike", num: true, fmt: (x) => f2(x) },
    { key: "oi", label: "OI", num: true, fmt: (x) => qty(x) },
    { key: "oi_chg", label: "ΔOI", num: true, cls: (x) => updn(x), fmt: (x, r) => (x == null ? "—" : `${sgn(x)}${r.oi_chg_src === "captura" ? "ᶜ" : ""}`),
      headTitle: t("brapi openInterestChange; ᶜ = calculado com a captura local anterior; — = sem histórico", "brapi openInterestChange; ᶜ = from the earlier local capture; — = no history") },
    { key: "vol_session", label: t("Vol. pregão", "Session vol"), num: true, fmt: (x) => qty(x) },
    { key: "trades", label: t("Negócios", "Trades"), num: true, fmt: (x) => (x == null ? "—" : num(x, 0)) },
    { key: "bid", label: "Bid", num: true, fmt: (x) => f2(x) },
    { key: "ask", label: "Ask", num: true, fmt: (x) => f2(x) },
    { key: "spread_pct", label: "Spread", num: true, fmt: (x) => share(x), headTitle: t("(ask − bid) ÷ meio, no fechamento", "(ask − bid) ÷ mid, at the close") },
    { key: "quote_date", label: t("Últ. negócio", "Last trade"), fmt: (x) => date(x), headTitle: t("Pregão do último negócio (a fonte não dá a hora)", "Session of the last trade (the source gives no time)") },
    { key: "age_du", label: t("Idade (DU)", "Age (DU)"), num: true, fmt: (x) => (x == null ? "—" : String(x)), cls: (x) => (x != null && x > L.stale_du ? "opta-stale" : "") },
    { key: "iv_basis", label: t("Base IV", "IV basis"), fmt: (x) => basisText(x), cls: (x) => (x === "close_stale" ? "opta-stale" : ""),
      headTitle: t("Prêmio de onde a IV saiu: negócio do pregão, meio bid/ask de fechamento ou fechamento antigo", "Premium the IV comes from: session trade, closing bid/ask mid or an older close") },
    { key: "iv", label: "IV", num: true, fmt: (x, r) => (x == null ? el("span", { class: "muted", title: r.iv_reason ? reason(r.iv_reason) : "" }, "—") : pct(x, 1)) },
    { key: "iv_brapi", label: t("IV brapi", "brapi IV"), num: true, fmt: (x) => (x == null ? "—" : pct(x, 1)) },
    { key: "gamma", label: t("Gama", "Gamma"), num: true, fmt: (x) => (x == null ? "—" : num(x, 4)) },
    { key: "gamma_brapi", label: t("Gama brapi", "brapi gamma"), num: true, fmt: (x) => (x == null ? "—" : num(x, 4)),
      headTitle: t("Conferência: gama da brapi (dias corridos/365); não entra no GEX", "Cross-check: brapi's gamma (calendar days/365); not used in GEX") },
    { key: "gex", label: "GEX R$", num: true, cls: (x) => updn(x), fmt: (x) => (x == null ? "—" : sgn(x)) },
    { key: "flags", label: t("Marcas", "Flags"), fmt: (x: string[]) => x.map(flagText).join(", "), raw: (r) => r.flags.join(" ") },
  ];
  return el("div", { class: "opta-page" },
    el("div", { class: "opta-cols" },
      box(boxHead(null, t("Liquidez e idade da cotação", "Liquidity and quote age")),
        table(buckets, bCols, {}),
        kvRow(t("Idade da cadeia", "Chain age"), d.chain_age.du == null ? "—"
          : t(`${d.chain_age.du} pregão(ões) · ${d.chain_age.days} dia(s) corridos`, `${d.chain_age.du} session(s) · ${d.chain_age.days} calendar day(s)`)),
        kvRow(t("Série mais parada", "Most idle series"), L.max_age_du == null ? "—" : t(`${L.max_age_du} pregões sem negócio`, `${L.max_age_du} sessions without a trade`)),
        kvRow(t("Spread mediano", "Median spread"), share(L.median_spread)),
        kvRow(t("Séries sem OI", "Series without OI"), String(L.no_oi)),
        el("div", { class: "opta-def" }, t("A brapi só lista séries com negócio nos 10 pregões até a data da cadeia; o OI de séries paradas há mais tempo "
          + "não aparece. Cotações de fechamento: só a data do último negócio, sem hora.",
          "brapi lists only series traded in the 10 sessions up to the chain date; the OI of series idle for longer is missing. Closing "
          + "quotes: only the last trade's date, no time.")),
        asofLine(d.source, d.trade_date, d.asof.oi_date, undefined, `${t("ingerido", "ingested")} ${d.ingested_at ? `${d.ingested_at.slice(0, 16).replace("T", " ")} UTC` : "—"}`)),
      box(boxHead(null, t("Filtros aplicados", "Filters in use")),
        kvRow(t("Excluir sem negócio há mais de", "Drop if no trade for over"), d.params.max_age == null ? t("desligado", "off") : t(`${d.params.max_age} pregões`, `${d.params.max_age} sessions`)),
        kvRow(t("OI mínimo por série", "Minimum OI per series"), d.params.min_oi ? qty(d.params.min_oi) : t("desligado", "off")),
        kvRow(t("Séries usadas", "Series used"), `${d.coverage.n_used} / ${d.coverage.n_total}`),
        kvRow(t("OI usado", "OI used"), `${share(d.coverage.share)} (${qty(d.coverage.oi_used)} / ${qty(d.coverage.oi_total)})`),
        ...Object.entries(d.filters_excluded).map(([k, n]) => kvRow(`${t("Excluídas", "Dropped")}: ${flagText(k)}`, String(n))))),
    box(boxHead(null, t("Contratos", "Contracts")),
      table(d.contracts, cCols, { sortable: true, rowClass: (r) => (r.included ? "" : "opta-out"), onRow: (r) => v.run(`${d.underlying} OPT ${r.expiry}`), fit: false })));
}

// ---------------------------------------------------------------- page 5: notes

function notesPage(d: Opta): HTMLElement {
  const r = d.rate;
  const checkText: Record<string, [string, string]> = {
    confirmed: ["confirmado nos dados", "confirmed by the data"], detected_100: ["dados indicam 100 ações por contrato", "data indicate 100 shares per contract"],
    unavailable: ["sem valor financeiro para conferir", "no traded value to check"], inconsistent: ["inconsistente — mantido 1", "inconsistent — kept at 1"],
  };
  return el("div", { class: "opta-notes" },
    el("div", { class: "opta-dh" }, t("Hipóteses e limites", "Assumptions and limits")),
    el("p", { class: "opta-caveat" }, t(d.caveat.pt, d.caveat.en)),
    ...(isEn() ? d.notes.en : d.notes.pt).map((x) => el("p", {}, x)),
    el("div", { class: "opta-dh" }, t("Dados desta consulta", "Data of this query")),
    el("p", {}, `${t("Fonte", "Source")}: ${d.source}. ${t("Pregão da cadeia", "Chain session")}: ${date(d.trade_date)}; OI ${t("de", "as of")} ${d.oi.oi_dates.map(date).join(", ") || "—"}. `
      + `${t("Preço do ativo", "Underlying price")}: ${f2(d.spot)} (${d.spot_source ?? "—"}).`),
    el("p", {}, `${t("Taxa livre de risco", "Risk-free rate")}: ${r ? `${pct(r.annual, 2)} a.a. (${r.override ? t("informada", "given") : `${r.series ?? r.source}${r.date ? `, ${date(r.date)}` : ""}`})` : t("indisponível — sem IV/gama", "unavailable — no IV/gamma")}.`),
    el("p", {}, `${t("Tamanho do contrato", "Contract size")}: ${num(d.contract.multiplier, 0)} ${t("ação por opção", "share per option")} — ${t(...(checkText[d.contract.check] ?? [d.contract.check, d.contract.check]))}`
      + `${d.contract.ratio != null ? ` (${t("valor negociado ÷ volume × preço médio", "traded value ÷ volume × average price")} = ${num(d.contract.ratio, 3)}, ${d.contract.n} ${t("séries", "series")})` : ""}.`),
    el("p", {}, `${t("Vencimentos", "Expiries")}: ${d.selected.map(date).join(", ")}${d.params.all ? t(` (próximos ${d.params.n})`, ` (next ${d.params.n})`) : ""}.`),
    d.fixture ? null : el("p", {}, `${t("Captura local (histórico de OI e IV)", "Local capture (OI and IV history)")}: ${d.capture.saved} ${t("séries gravadas", "series stored")}`
      + `${d.capture.skipped ? `, ${d.capture.skipped} ${t("não", "not")}` : ""}${d.capture.reason ? ` — ${d.capture.reason}` : ""}.`),
    d.errors.length ? el("p", { class: "opta-err" }, d.errors.join(" · ")) : null);
}

const isEn = () => t("pt", "en") === "en";

// ---------------------------------------------------------------- header strip

function strip(d: Opta) {
  const g = d.gex;
  const front = d.expiries[0];
  return kvStrip([
    [t("À vista", "Spot"), f2(d.spot)],
    [t("PCR vol.", "PCR vol"), ratio(d.pcr.volume)],
    ["PCR OI", ratio(d.pcr.oi)],
    [t("PCR nocional", "PCR notional"), ratio(d.pcr.notional)],
    ["OI", qty(d.coverage.oi_total)],
    ["ΔOI", sgn(d.oi.change.total), updn(d.oi.change.total)],
    [`${t("Conc.", "Conc.")} top ${d.oi.concentration.top_n}`, share(d.oi.concentration.share)],
    d.expiries.length === 1 && front ? ["Max pain", `${f2(front.max_pain.strike)}${dist(front.max_pain.distance)}`] : false,
    [g.convention === "unknown" ? t("Gama bruto", "Gross γ") : t("GEX líq.", "Net GEX"),
     g.convention === "unknown" ? brl(g.gross) : g.net == null ? "—" : `R$ ${sgn(g.net)}`, updn(g.net)],
    [t("Virada", "Flip"), g.flip?.level != null ? `${num(g.flip.level, 2)}${dist(g.flip.distance)}` : "—"],
    [t("Pregão", "Session"), `${date(d.trade_date)}${d.chain_age.du ? ` (−${d.chain_age.du} DU)` : ""}`],
    [t("OI de", "OI as of"), date(d.asof.oi_date)],
    [t("Base", "Base"), share(d.coverage.share), d.partial ? "opta-partial" : ""],
  ], t("Totais dos vencimentos selecionados, depois dos filtros", "Totals of the selected expiries, after filters"));
}

// ---------------------------------------------------------------- function

register({
  name: "OPTA",
  title: ["Análise agregada de opções (B3)", "Aggregated options analysis (B3)"],
  needsSecurity: true,
  aliases: ["GEX"],
  tails: ["ALL", "SIGNA", "SIGNB", "SIGNU", "IVBRAPI", "IVSTALE"],
  usage: "<TICKER> OPTA [AAAA-MM-DD | AAAA-MM | ALL [N<n>]] [SIGNA|SIGNB|SIGNU] [IVBRAPI] [IVSTALE] [AGE<n>] [OI<n>]",
  examples: ["PETR4 OPTA", "PETR4 OPTA ALL", "VALE3 OPTA ALL N4 SIGNU", "BOVA11 OPTA 2026-12 AGE5"],
  help: [
    "Análise agregada das opções listadas de um ativo da B3 (cadeias de fechamento da brapi Pro; sem token só PETR4): razão put/call por volume do "
    + "pregão, por contratos em aberto (OI) e por prêmio negociado; OI por strike (calls para cima, puts para baixo), maiores strikes e concentração "
    + "(parcela do OI nos 5 maiores strikes); variação do OI (openInterestChange da brapi ou, na falta, a captura local do pregão anterior — sem "
    + "histórico fica em branco, nunca zero); max pain por vencimento com a curva de pagamento; exposição de gama (GEX = Γ × OI × multiplicador × S² × 0,01, "
    + "em R$ por 1% do ativo; 1 opção = 1 ação, conferido nos dados), paredes de calls e puts e o nível de virada de gama (recalculando o gama de cada "
    + "série numa grade de preços). O sinal do GEX é uma hipótese escolhida por você (96/97 ou SIGNA/SIGNB/SIGNU): a) dealers comprados em calls e "
    + "vendidos em puts (convenção usual: GEX de calls +, puts −), b) o inverso, c) desconhecido (só gama bruto). Contratos em aberto, sozinhos, não "
    + "revelam a posição dos dealers — o aviso fica sempre na tela. A aba Liquidez mostra, por série, último negócio (pregão; a fonte não dá a hora), "
    + "idade em pregões, volume, negócios, bid/ask e spread, e quanto OI está em séries paradas ou sem livro; AGE<n> exclui séries sem negócio há mais "
    + "de n pregões e OI<n> as de OI abaixo de n, e cada bloco informa a parcela do OI que usou. Vencimento: o próximo mensal por padrão, uma data ou "
    + "mês, ou ALL (próximos N, semanais incluídos). IV e gama: Black-Scholes europeu, DU/252, r = CDI (IVBRAPI usa a IV da brapi, convertida de dias "
    + "corridos/365 para a mesma variância total). IVs invertidas de um fechamento antigo (série sem negócio no pregão e sem bid e ask) ficam fora do GEX; "
    + "IVSTALE as mantém.",
    "Aggregated analysis of a B3 underlying's listed options (brapi Pro closing chains; without a token only PETR4): put/call ratio by session "
    + "volume, by open interest (OI) and by premium traded; OI by strike (calls up, puts down), top strikes and concentration (share of OI in the 5 "
    + "largest strikes); change in OI (brapi's openInterestChange or, failing that, the local capture of the previous session — without history it "
    + "stays blank, never zero); max pain per expiry with its payout curve; gamma exposure (GEX = Γ × OI × multiplier × S² × 0.01, in R$ per 1% move; "
    + "1 option = 1 share, checked on the data), call and put walls and the gamma flip level (recomputing each series' gamma on a price grid). The GEX "
    + "sign is a hypothesis you choose (96/97 or SIGNA/SIGNB/SIGNU): a) dealers long calls and short puts (the usual convention: call GEX +, put GEX −), "
    + "b) the inverse, c) unknown (gross gamma only). Open interest alone does not reveal dealer positioning — the warning stays on screen. The "
    + "Liquidity tab shows, per series, the last trade (session; the source gives no time), age in sessions, volume, trades, bid/ask and spread, and "
    + "how much OI sits in idle or unquoted series; AGE<n> drops series without a trade for over n sessions and OI<n> those with OI below n, and every "
    + "block states the share of OI it used. Expiry: the next monthly by default, a date or month, or ALL (next N, weeklies included). IV and gamma: "
    + "European Black-Scholes, DU/252, r = CDI (IVBRAPI uses brapi's IV, converted from calendar days/365 to the same total variance). IVs backed "
    + "out of an older close (no trade in the session and no bid and ask) are left out of GEX; IVSTALE keeps them.",
  ],
  async render(v) {
    const sec = v.ctx.security!;
    const o = parseTails(v.ctx.tails);
    const go = (q: Partial<Opts>) => v.retail(toTails({ ...o, ...q }));
    let refreshNow = false;
    let data: Opta | null = null;

    const expItems = (): MenuItem[] => [
      { label: t("Próximo vencimento mensal", "Next monthly expiry"), checked: !o.all && !o.expiry, run: () => go({ all: false, expiry: null }) },
      ...[3, 6, 12].map((n) => ({ label: t(`Todos — próximos ${n}`, `All — next ${n}`), checked: o.all && o.n === n, run: () => go({ all: true, n, expiry: null }) })),
      ...(data?.expirations ?? []).slice(0, 24).map((e, i) => ({ label: date(e), checked: !o.all && (o.expiry === e || (!o.expiry && data?.selected[0] === e)),
                                                                  sep: i === 0, run: () => go({ all: false, expiry: e }) })),
    ];
    const signItems = (): MenuItem[] => (["a", "b", "unknown"] as Sign[]).map((x) => ({ label: t(...SIGN_LABEL[x]), checked: o.sign === x, run: () => go({ sign: x }) }));
    const ivItems = (): MenuItem[] => [
      { label: t("IV própria (BS, DU/252)", "Own IV (BS, DU/252)"), checked: o.iv === "own", run: () => go({ iv: "own" }) },
      { label: t("IV da brapi (gama recalculado)", "brapi IV (gamma recomputed)"), checked: o.iv === "brapi", run: () => go({ iv: "brapi" }) },
      { label: t("Excluir do GEX IVs de fechamento antigo", "Drop IVs from an older close from GEX"), checked: o.staleIv === "drop", sep: true,
        run: () => go({ staleIv: o.staleIv === "drop" ? "keep" : "drop" }) },
    ];
    const bExp = menuAct(96, t("Vencimento", "Expiry"), expItems);
    const bSign = menuAct(97, t("Hipótese GEX", "GEX hypothesis"), signItems);
    const bIv = menuAct(98, "IV", ivItems);
    const bRef = actBtn(99, t("Atualizar", "Refresh"), () => { refreshNow = true; void paint(); });
    const ageIn = el("input", { type: "number", min: "0", max: "60", step: "1", class: "field sm num", value: o.maxAge ?? "", placeholder: "—",
                                title: t("Excluir séries sem negócio há mais de N pregões (vazio = não excluir)", "Drop series without a trade for over N sessions (empty = keep)") }) as HTMLInputElement;
    const oiIn = el("input", { type: "number", min: "0", step: "100", class: "field sm num wide", value: o.minOi ?? "", placeholder: "0",
                               title: t("OI mínimo por série, em opções (vazio = sem mínimo)", "Minimum OI per series, in options (empty = none)") }) as HTMLInputElement;
    const applyFilters = () => {
      const a = ageIn.value.trim() === "" ? null : Math.max(0, Math.min(60, Math.round(Number(ageIn.value))));
      const m = oiIn.value.trim() === "" ? null : Math.max(0, Math.round(Number(oiIn.value)));
      go({ maxAge: Number.isFinite(a as number) ? a : null, minOi: m ? m : null });
    };
    for (const inp of [ageIn, oiIn]) inp.addEventListener("keydown", (e) => (e as KeyboardEvent).key === "Enter" && applyFilters());
    const filters = el("div", { class: "opta-flt" },
      el("span", { class: "cap" }, t("Filtros", "Filters")),
      el("label", {}, t("excluir sem negócio há >", "drop if no trade for >"), ageIn, t("pregões", "sessions")),
      el("label", {}, t("OI mínimo", "min OI"), oiIn),
      el("button", { class: "btn sm", onclick: applyFilters }, t("Aplicar", "Apply")),
      (o.maxAge != null || o.minOi) ? el("button", { class: "btn sm ghost", onclick: () => go({ maxAge: null, minOi: null }) }, t("Limpar", "Clear")) : null);
    const oiDate = el("input", { type: "date", class: "field sm", "aria-label": "Data histórica do OI" }) as HTMLInputElement;
    const oiHistory = el("div");
    const loadOi = async () => {
      const expiry = data?.selected[0];
      if (!expiry || !oiDate.value) return;
      try {
        const args = qs({ underlying: sec, expirationDate: expiry, date: oiDate.value });
        const result = await api<{
          positions: { strike: number; side: string; openInterest: number | null; openInterestDate: string }[];
          source: string;
        }>(`/api/opt-data/positions?${args}`, { signal: v.signal });
        const grouped = new Map<string, { strike: number; side: string; date: string; oi: number | null }>();
        for (const r of result.positions) {
          const key = `${r.strike}|${r.side}|${r.openInterestDate}`;
          const row = grouped.get(key) ?? { strike: r.strike, side: r.side, date: r.openInterestDate, oi: null };
          if (r.openInterest != null) row.oi = (row.oi ?? 0) + r.openInterest;
          grouped.set(key, row);
        }
        fill(oiHistory, el("div", { class: "sect" }, `OI por strike · ${expiry} · ${result.source}`),
          table([...grouped.values()], [{ key: "strike", label: "Strike" }, { key: "side", label: "Tipo" },
            { key: "date", label: "Data da apuração" }, { key: "oi", label: "OI" }], { sortable: true }));
      } catch (error) {
        fill(oiHistory, el("div", { class: "note" }, String(error)));
      }
    };
    filters.append(oiDate, el("button", { class: "btn sm", onclick: () => void loadOi() }, "OI por data"));
    const hdr = el("div", { class: "opta-hdr" });
    const right = el("span", {}, t("Análise agregada de opções", "Aggregated options analysis"));
    v.tool.replaceChildren(head(redBar({ sec, acts: [bExp, bSign, bIv, bRef], right: [right] }), filters, hdr, oiHistory),
      portfolioToggle(v, () => void paint()));
    numberKeys(v, (n) => {
      const b = ({ 96: bExp, 97: bSign, 98: bIv, 99: bRef } as Record<number, HTMLElement>)[n];
      if (b) { b.click(); return true; }
      return false;
    });

    const paint = async () => {
      const refresh = refreshNow;
      refreshNow = false;
      loading(v, t("brapi Pro · cadeias de opções da B3", "brapi Pro · B3 option chains"));
      try {
        const q = qs({ positions: 1, expiry: o.all ? "all" : o.expiry ?? undefined, n: o.all ? o.n : undefined, sign: o.sign, iv: o.iv, stale_iv: o.staleIv,
                       max_age: o.maxAge ?? undefined, min_oi: o.minOi ?? undefined, refresh: refresh ? 1 : undefined });
        const d = await api<Opta>(`/api/opta/${encodeURIComponent(sec)}?${q}`, { signal: v.signal, timeoutMs: 180_000 });
        data = d;
        right.textContent = t(`Análise agregada de opções — ${d.selected.length > 1 ? `${d.selected.length} vencimentos` : date(d.selected[0])}`,
                              `Aggregated options analysis — ${d.selected.length > 1 ? `${d.selected.length} expiries` : date(d.selected[0])}`);
        fill(hdr, strip(d), caveatBox(d),
          d.partial ? el("div", { class: "opta-warn" }, t("Parcial: ", "Partial: "), t(
            d.partial_reasons.join("; "),
            d.partial_reasons.map((x) => (x.startsWith("séries excluídas") ? "series dropped by the filters or without OI"
              : "series without IV/gamma or with an IV from an older close left out of GEX")).join("; "))) : null,
          d.errors.length ? el("div", { class: "opta-err" }, d.errors.join(" · ")) : null);
        const tabs = pageTabs(v, [
          { label: t("OI e put/call", "OI and put/call"), build: () => oiPage(d) },
          { label: "GEX", build: () => gexPage(d, go, o) },
          { label: "Max pain", build: () => painPage(d) },
          { label: t("Liquidez e contratos", "Liquidity and contracts"), build: () => liqPage(d, v) },
          { label: t("Hipóteses e notas", "Assumptions and notes"), build: () => notesPage(d) },
        ], { key: "opta", keys: true });
        fill(v.body, tabs.el);
        v.setExport(() => {
          const i = tabs.current();
          if (i === 0) {
            return tableExport(`opta_oi_${d.underlying.toLowerCase()}`, d.oi.strikes, [
              { key: "strike", label: "strike" }, { key: "call_oi", label: "call_oi" }, { key: "put_oi", label: "put_oi" },
              { key: "call_chg", label: "call_oi_chg" }, { key: "put_chg", label: "put_oi_chg" }, { key: "call_vol", label: "call_vol" }, { key: "put_vol", label: "put_vol" }]);
          }
          if (i === 1) {
            return tableExport(`opta_gex_${d.underlying.toLowerCase()}_${d.gex.convention}`, d.gex.strikes, [
              { key: "strike", label: "strike" }, { key: "call", label: "call_gex" }, { key: "put", label: "put_gex" }, { key: "net", label: "net_gex" },
              { key: "gross", label: "gross_gamma" }]);
          }
          if (i === 2) {
            return { name: `opta_maxpain_${d.underlying.toLowerCase()}`, header: ["expiry", "price", "calls", "puts", "total"],
                     rows: d.expiries.flatMap((e) => e.max_pain.curve.map((c) => [e.expiry, c.strike, c.calls, c.puts, c.total])) };
          }
          return tableExport(`opta_contracts_${d.underlying.toLowerCase()}`, d.contracts, [
            "symbol", "side", "expiry", "strike", "oi", "oi_date", "oi_chg", "oi_chg_src", "vol_session", "trades", "fin_volume", "bid", "ask",
            "spread_pct", "quote_date", "age_du", "iv_basis", "iv", "iv_src", "iv_reason", "iv_brapi", "t_brapi", "gamma", "gamma_brapi", "gex", "included",
          ].map((k) => ({ key: k, label: k, raw: (r: Contract) => { const x = (r as any)[k]; return typeof x === "boolean" ? String(x) : x; } })));
        });
        v.status({
          source: d.source,
          base: `${d.selected.length} ${t("venc.", "exp.")} · ${d.coverage.n_total} ${t("séries", "series")} · ${t("pregão", "session")} ${date(d.trade_date)} · OI ${date(d.asof.oi_date)}`,
          ingested: d.ingested_at,
          ...sourceBadge(d.source, d.ingested_at, 60, d.stale),
        });
      } catch (e) {
        showError(v, e);
      }
    };
    await paint();
  },
});
