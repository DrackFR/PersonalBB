// OSTR — option strategy builder (worker: optstrat.py, GET /api/ostr/<ticker>): ready-made templates (verticals,
// straddle, strangle, iron condor, iron butterfly, butterflies, calendars, diagonals) with automatic leg selection
// under liquidity filters, editable legs, P&L curves today / mid / day before the first expiry / at the first expiry
// (sticky strike), breakevens, max profit/loss, greeks, and the probability of profit under an explicit lognormal
// hypothesis. B3 chains (brapi Pro) and US chains (Cboe delayed, TICKER.US). Every choice is a tail token:
//   <TICKER> OSTR [IC|IB|STRD|STRG|BULLC|BEARP|BEARC|BULLP|BFLYC|BFLYP|CALC|CALP|DIAGC|DIAGP] [SHORT] [AAAA-MM(-DD)]
//                 [ATM | D<nn> | OTM<n>] [W<n>] [HV | V<nn>] [ZD] [MID | CROSS] [FEES] [AGE<n>] [OI<n>] [Q<n>]
import "./ostrat.css";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, pct, t } from "../format";
import type { MenuItem } from "../menus";
import { actBtn, box, boxHead, head, kvRow, kvStrip, menuAct, numberKeys, pageTabs, redBar } from "../screen";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";

// ---------------------------------------------------------------- payload

type N = number | null;
type Txt = { pt: string; en: string };
/** worker texts arrive as {pt, en} pairs */
const tx = (x: Txt | string | null | undefined) => (x == null ? "" : typeof x === "string" ? x : t(x.pt, x.en));
interface Leg {
  kind: "call" | "put"; qty: number; strike: number; expiry: string; symbol: string | null; premium: N; price_basis: string | null;
  iv: N; iv_source: string | null; delta: N; oi: N; vol_session: N; age_du: N; spread_pct: N; bid: N; ask: N;
  quote_date: string | null; style: string | null; flags: string[]; role?: string;
}
interface Curve { key: "today" | "mid" | "pre" | "expiry"; date: string; du_left: number; pnl: number[] | null; reason: Txt | null }
interface Metrics {
  net_premium: N; debit: boolean | null; fees: N; fee_rate: number; breakevens: number[]; max_profit: N; max_loss: N;
  unbounded_profit: boolean; unbounded_loss: boolean; extremes_basis: "exact" | "grid"; at_spot_expiry: N; reward_risk?: number;
  reason: Txt | null;
}
interface Greeks { delta: number; gamma: number; vega_pp: number; theta_du: number }
interface Pop {
  pop: N; expected_pnl: N; horizon: string; t: number; sigma: N; drift: "rn" | "zero"; mu: N; range_1sd: [number, number] | null;
  basis: string; expected_basis: string; reason: Txt | null; vol_mode: string; vol_source: Txt | null; atm_iv: N;
  hypothesis: { pt: string; en: string };
}
interface Ostr {
  underlying: string; market: "BR" | "US"; currency: string; spot: number; spot_source: string | null; trade_date: string | null;
  settle: string; rate: { annual: number; r_cont: number; source: string; series: string | null; date: string | null } | null; q: number;
  template: string; template_label: { pt: string; en: string }; dir: "long" | "short";
  expirations: string[]; expiries: string[];
  selection: { method: "auto" | "user"; rules: Txt[]; notes: Txt[]; candidates: number; series: number; dropped: Record<string, number>;
               filters: { min_oi: number; min_vol: number; max_age: number | null; require_iv: boolean } };
  legs: Leg[]; flagged_legs: number[]; flag_text: Record<string, string>;
  contract: { multiplier: number; check: string; ratio: N; lot: N; size: number; scale: number; size_unit: Txt; basis?: Txt; unit_note: Txt };
  fees: { rate: number; source: string | null };
  first_expiry: string; single_expiry: boolean; grid: number[]; curves: Curve[]; metrics: Metrics; greeks: Greeks | null;
  greeks_reason: Txt | null; pop: Pop; scale: number;
  totals: { net_premium: N; fees: N; max_profit: N; max_loss: N; expected_pnl: N; delta_shares: N; gamma: N; vega_pp: N; theta_du: N };
  assumptions: { pt: string[]; en: string[] }; price_mode: string;
  templates: Record<string, { pt: string; en: string; two: boolean }>;
  source: string; ingested_at: string | null; stale: boolean; errors: string[]; fixture: boolean;
}

// ---------------------------------------------------------------- tails

const CODES: Record<string, string> = {
  IC: "iron_condor", IB: "iron_butterfly", STRD: "straddle", STRG: "strangle", BULLC: "bull_call", BEARP: "bear_put",
  BEARC: "bear_call", BULLP: "bull_put", BFLYC: "butterfly_call", BFLYP: "butterfly_put", CALC: "calendar_call",
  CALP: "calendar_put", DIAGC: "diagonal_call", DIAGP: "diagonal_put",
};
const codeOf = (tpl: string) => Object.keys(CODES).find((k) => CODES[k] === tpl) ?? "IC";
const ORDER = ["bull_call", "bear_put", "bear_call", "bull_put", "straddle", "strangle", "iron_condor", "iron_butterfly",
  "butterfly_call", "butterfly_put", "calendar_call", "calendar_put", "diagonal_call", "diagonal_put"];
const LABEL: Record<string, [string, string]> = {
  bull_call: ["Trava de alta com calls", "Bull call spread"], bear_put: ["Trava de baixa com puts", "Bear put spread"],
  bear_call: ["Trava de baixa com calls (crédito)", "Bear call spread (credit)"], bull_put: ["Trava de alta com puts (crédito)", "Bull put spread (credit)"],
  straddle: ["Straddle", "Straddle"], strangle: ["Strangle", "Strangle"], iron_condor: ["Iron condor (vendido)", "Iron condor (short)"],
  iron_butterfly: ["Iron butterfly (vendido)", "Iron butterfly (short)"], butterfly_call: ["Borboleta com calls", "Call butterfly"],
  butterfly_put: ["Borboleta com puts", "Put butterfly"], calendar_call: ["Calendário com calls", "Call calendar"],
  calendar_put: ["Calendário com puts", "Put calendar"], diagonal_call: ["Diagonal com calls", "Call diagonal"],
  diagonal_put: ["Diagonal com puts", "Put diagonal"],
};

interface Opts {
  template: string; short: boolean; expiry: string | null; sel: "auto" | "atm" | "delta" | "otm"; delta: number | null; otm: number | null;
  wing: number | null; vol: "atm" | "hv" | number; zero: boolean; price: "auto" | "mid" | "cross"; fees: boolean; maxAge: number | null;
  minOi: number | null; size: number | null;
}
const EXPIRY = /^\d{4}-\d{2}(-\d{2})?$/;

function parseTails(tails: string[]): Opts {
  const tk = tails.map((x) => x.toUpperCase());
  const num1 = (re: RegExp) => { const m = tk.map((x) => re.exec(x)).find(Boolean); return m ? Number(m[1]) : null; };
  const code = tk.find((x) => x in CODES);
  const d = num1(/^D(\d{1,2})$/), o = num1(/^OTM(\d{1,2}(?:\.\d+)?)$/), v = num1(/^V(\d{1,3})$/);
  return {
    template: code ? CODES[code] : "iron_condor", short: tk.includes("SHORT"), expiry: tk.find((x) => EXPIRY.test(x)) ?? null,
    sel: tk.includes("ATM") ? "atm" : d != null ? "delta" : o != null ? "otm" : "auto", delta: d != null ? d / 100 : null,
    otm: o != null ? o / 100 : null, wing: ((x) => (x == null ? null : x / 100))(num1(/^W(\d{1,2}(?:\.\d+)?)$/)),
    vol: tk.includes("HV") ? "hv" : v != null ? v / 100 : "atm", zero: tk.includes("ZD"),
    price: tk.includes("MID") ? "mid" : tk.includes("CROSS") ? "cross" : "auto", fees: tk.includes("FEES"),
    maxAge: num1(/^AGE(\d{1,2})$/), minOi: num1(/^OI(\d{1,12})$/), size: num1(/^Q(\d{1,9})$/),
  };
}

const toTails = (o: Opts) => [
  codeOf(o.template), ...(o.short ? ["SHORT"] : []), ...(o.expiry ? [o.expiry] : []),
  ...(o.sel === "atm" ? ["ATM"] : o.sel === "delta" && o.delta != null ? [`D${Math.round(o.delta * 100)}`] : o.sel === "otm" && o.otm != null ? [`OTM${+(o.otm * 100).toFixed(2)}`] : []),
  ...(o.wing != null ? [`W${+(o.wing * 100).toFixed(2)}`] : []),
  ...(o.vol === "hv" ? ["HV"] : typeof o.vol === "number" ? [`V${Math.round(o.vol * 100)}`] : []),
  ...(o.zero ? ["ZD"] : []), ...(o.price !== "auto" ? [o.price.toUpperCase()] : []), ...(o.fees ? ["FEES"] : []),
  ...(o.maxAge != null ? [`AGE${o.maxAge}`] : []), ...(o.minOi ? [`OI${o.minOi}`] : []), ...(o.size ? [`Q${o.size}`] : []),
];

// ---------------------------------------------------------------- text helpers

const f2 = (x: N | undefined) => (x == null ? "—" : num(x, 2));
const money = (d: Ostr, x: N | undefined) => (x == null ? "—" : `${d.currency} ${num(x, 2)}`);
const sgnCls = (x: N | undefined) => (x == null ? "" : x > 0 ? "scr-up" : x < 0 ? "scr-down" : "");
const FLAG: Record<string, [string, string]> = {
  no_price: ["sem prêmio", "no premium"], no_iv: ["sem IV", "no IV"], stale_close: ["fechamento antigo", "older close"],
  idle: ["sem negócio recente", "no recent trade"], wide_spread: ["spread largo", "wide spread"], no_oi: ["sem OI", "no OI"],
  not_in_chain: ["fora da cadeia", "not in the chain"],
};
const flagText = (f: string) => t(...(FLAG[f] ?? [f, f]));
const DROP: Record<string, [string, string]> = {
  no_price: ["sem prêmio", "no premium"], no_iv: ["sem IV", "no IV"], low_oi: ["OI abaixo do mínimo", "OI below minimum"],
  low_volume: ["volume abaixo do mínimo", "volume below minimum"], stale: ["sem negócio recente", "no recent trade"],
};
const CURVE: Record<string, [string, string]> = {
  today: ["Hoje", "Today"], mid: ["Meio do prazo", "Mid-term"], pre: ["Véspera do 1º venc.", "Day before 1st expiry"],
  expiry: ["No 1º vencimento", "At 1st expiry"],
};
const BASIS: Record<string, [string, string]> = {
  close: ["fech. do pregão", "session close"], mid: ["meio bid/ask", "bid/ask mid"], close_stale: ["fech. antigo", "older close"],
  bid: ["bid (venda)", "bid (sell)"], ask: ["ask (compra)", "ask (buy)"], user: ["informado", "typed"],
};
const basisText = (b: string | null) => (b ? t(...(BASIS[b] ?? [b, b])) : "—");
const CHECK: Record<string, [string, string]> = {
  confirmed: ["conferido nos dados", "checked on the data"], detected_100: ["detectado nos dados: 100", "detected in the data: 100"],
  unavailable: ["não conferido (assumido)", "not checked (assumed)"], inconsistent: ["dados inconsistentes (assumido)", "inconsistent data (assumed)"],
  assumed_occ_standard: ["padrão OCC assumido", "OCC standard assumed"],
};
const checkText = (c: string) => t(...(CHECK[c] ?? [c, c]));
const IVSRC: Record<string, [string, string]> = {
  own: ["IV própria (invertida do prêmio)", "own IV (backed out of the premium)"], user: ["informada", "typed"],
  inverted_user_premium: ["invertida do prêmio digitado", "backed out of the typed premium"],
  cboe_rescaled: ["IV da Cboe reescalada de dias corridos/365 para pregões/252", "Cboe IV rescaled from calendar days/365 to sessions/252"],
};

// ---------------------------------------------------------------- chart

const SVGNS = "http://www.w3.org/2000/svg";
function s<K extends keyof SVGElementTagNameMap>(tag: K, attrs: Record<string, string | number> = {}, ...kids: (Node | string)[]) {
  const e = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
  e.append(...kids);
  return e;
}
const W = 900, H = 300, PADL = 70, PADR = 12, PADT = 16, PADB = 24;

function payoffChart(d: Ostr, perUnit: boolean): HTMLElement {
  const k = perUnit ? 1 : d.scale;
  const xs = d.grid;
  const lines = d.curves.filter((c) => c.pnl).map((c) => ({ key: c.key, ys: c.pnl!.map((y) => y * k), name: `${t(...CURVE[c.key])} · ${date(c.date)}` }));
  const svg = s("svg", { class: "ostr-svg", viewBox: `0 0 ${W} ${H}`, role: "img" });
  const tip = el("div", { class: "ostr-tip" });
  const wrap = el("div", { class: "ostr-chart" }, svg, tip);
  if (xs.length < 2 || !lines.length) {
    wrap.append(el("div", { class: "ostr-empty" }, tx(d.curves.find((c) => c.reason)?.reason) || t("sem curvas", "no curves")));
    return wrap;
  }
  const all = lines.flatMap((l) => l.ys);
  const ymax = Math.max(0, ...all), ymin = Math.min(0, ...all), span = ymax - ymin || 1;
  const lo = xs[0], hi = xs[xs.length - 1];
  const X = (x: number) => PADL + ((x - lo) / (hi - lo || 1)) * (W - PADL - PADR);
  const Y = (y: number) => PADT + ((ymax - y) / span) * (H - PADT - PADB);
  // profit / loss zones of the expiry curve
  const exp = lines.find((l) => l.key === "expiry");
  if (exp) {
    const up = `M${X(lo)},${Y(0)}` + exp.ys.map((y, i) => `L${X(xs[i]).toFixed(1)},${Y(Math.max(0, y)).toFixed(1)}`).join("") + `L${X(hi)},${Y(0)}Z`;
    const dn = `M${X(lo)},${Y(0)}` + exp.ys.map((y, i) => `L${X(xs[i]).toFixed(1)},${Y(Math.min(0, y)).toFixed(1)}`).join("") + `L${X(hi)},${Y(0)}Z`;
    svg.append(s("path", { class: "z-up", d: up }), s("path", { class: "z-dn", d: dn }));
  }
  if (d.pop.range_1sd) {
    const [a, b] = d.pop.range_1sd;
    const xa = X(Math.max(lo, a)), xb = X(Math.min(hi, b));
    if (xb > xa) svg.append(s("rect", { class: "ostr-band", x: xa, y: PADT, width: xb - xa, height: H - PADT - PADB }));
  }
  svg.append(s("line", { class: "ostr-zero", x1: PADL, x2: W - PADR, y1: Y(0), y2: Y(0) }));
  const fy = (v: number) => num(v, Math.abs(v) >= 100 ? 0 : 2);
  for (const v of [ymax, ymin, (ymax + ymin) / 2]) {
    svg.append(s("text", { class: "ostr-ax", x: PADL - 4, y: Y(v) + 4, "text-anchor": "end" }, fy(v)));
  }
  for (const l of lines) {
    const p = s("path", { class: `l-${l.key}`, d: l.ys.map((y, i) => `${i ? "L" : "M"}${X(xs[i]).toFixed(1)},${Y(y).toFixed(1)}`).join("") });
    p.append(s("title", {}, l.name));
    svg.append(p);
  }
  const marks = [{ x: d.spot, label: `S ${num(d.spot, 2)}`, cls: "m-spot" },
    ...d.metrics.breakevens.map((b) => ({ x: b, label: `BE ${num(b, 2)}`, cls: "m-be" }))].filter((m) => m.x >= lo && m.x <= hi);
  marks.forEach((m, i) => {
    const x = X(m.x);
    svg.append(s("line", { class: `ostr-mark ${m.cls}`, x1: x, x2: x, y1: PADT - 4, y2: H - PADB }));
    svg.append(s("text", { class: `ostr-mlab ${m.cls}`, x: x + 3, y: PADT + 6 + (i % 3) * 11 }, m.label));
  });
  for (const x of [lo, (lo + hi) / 2, hi]) {
    svg.append(s("text", { class: "ostr-ax", x: X(x), y: H - 7, "text-anchor": x === lo ? "start" : x === hi ? "end" : "middle" }, num(x, 2)));
  }
  const cross = s("line", { class: "ostr-cross", x1: 0, x2: 0, y1: PADT, y2: H - PADB, visibility: "hidden" });
  svg.append(cross);
  svg.addEventListener("mousemove", (e) => {
    const r = svg.getBoundingClientRect();
    const px = ((e.clientX - r.left) / r.width) * W;
    if (px < PADL || px > W - PADR) { cross.setAttribute("visibility", "hidden"); tip.hidden = true; return; }
    const xv = lo + ((px - PADL) / (W - PADL - PADR)) * (hi - lo);
    let i = 0;
    for (let j = 1; j < xs.length; j++) if (Math.abs(xs[j] - xv) < Math.abs(xs[i] - xv)) i = j;
    cross.setAttribute("x1", String(X(xs[i])));
    cross.setAttribute("x2", String(X(xs[i])));
    cross.setAttribute("visibility", "visible");
    tip.hidden = false;
    fill(tip, el("b", {}, `S ${num(xs[i], 2)} (${pct(xs[i] / d.spot - 1, 1)})`),
      ...lines.map((l) => el("div", {}, el("i", { class: `l-${l.key}` }), `${t(...CURVE[l.key])}: `, el("span", { class: sgnCls(l.ys[i]) }, fy(l.ys[i])))));
  });
  svg.addEventListener("mouseleave", () => { cross.setAttribute("visibility", "hidden"); tip.hidden = true; });
  tip.hidden = true;
  return wrap;
}

const legend = (d: Ostr) => el("div", { class: "ostr-legend" },
  ...d.curves.map((c) => el("span", { class: c.pnl ? "" : "off", title: tx(c.reason) }, el("i", { class: `l-${c.key}` }),
    `${t(...CURVE[c.key])} ${date(c.date)}${c.key !== "expiry" ? ` · ${c.du_left} ${t("pregões até o venc.", "sessions to expiry")}` : ""}${c.pnl ? "" : ` (${t("indisponível", "unavailable")})`}`)),
  d.pop.range_1sd ? el("span", {}, el("i", { class: "band" }), t("±1 desvio-padrão no horizonte (hipótese)", "±1 standard deviation at the horizon (hypothesis)")) : null);

// ---------------------------------------------------------------- pages

function summary(d: Ostr): HTMLElement {
  const m = d.metrics, T = d.totals;
  const inf = t("ilimitado", "unlimited");
  return kvStrip([
    [t("Spot", "Spot"), `${num(d.spot, 2)}`],
    [m.debit === false ? t("Crédito", "Credit") : t("Débito", "Debit"), T.net_premium == null ? null : money(d, Math.abs(T.net_premium))],
    [t("Lucro máx.", "Max profit"), m.unbounded_profit ? inf : money(d, T.max_profit), "scr-up"],
    [t("Perda máx.", "Max loss"), m.unbounded_loss ? inf : money(d, T.max_loss), "scr-down"],
    ["BE", m.breakevens.length ? m.breakevens.map((b) => num(b, 2)).join(" / ") : "—"],
    [t("Prob. lucro", "Prob. profit"), d.pop.pop == null ? null : pct(d.pop.pop, 1)],
    [t("P&L esperado", "Expected P&L"), money(d, T.expected_pnl), sgnCls(T.expected_pnl)],
    ["Δ", T.delta_shares == null ? null : `${num(T.delta_shares, 1)} ${t("ações", "sh")}`],
    ["Θ/" + t("dia", "day"), money(d, T.theta_du), sgnCls(T.theta_du)],
    ["Vega/pp", money(d, T.vega_pp)],
  ], t("Valores da posição: × tamanho × multiplicador", "Position values: × size × multiplier"));
}

function payoffPage(d: Ostr, state: { perUnit: boolean }): HTMLElement {
  const host = el("div");
  const draw = () => fill(host, payoffChart(d, state.perUnit));
  draw();
  const unitChips = el("div", { class: "chips" },
    ...[[false, t("Posição", "Position")], [true, t("Por unidade (prêmio por ação)", "Per unit (premium per share)")]].map(([v, label]) => {
      const b = el("button", { class: `chip${state.perUnit === v ? " on" : ""}`, onclick: () => {
        state.perUnit = v as boolean; draw(); unitChips.querySelectorAll("button").forEach((x, i) => x.classList.toggle("on", (i === 1) === state.perUnit));
      } }, label as string);
      return b;
    }));
  const m = d.metrics, pop = d.pop, g = d.greeks;
  const left = box(boxHead(null, t("Resultado", "Outcome")),
    kvRow(t("Prêmio líquido (por ação)", "Net premium (per share)"), f2(m.net_premium), m.debit == null ? null : m.debit ? t("débito", "debit") : t("crédito", "credit")),
    kvRow(t("Taxas na entrada", "Entry fees"), d.fees.rate ? money(d, d.totals.fees) : t("não incluídas", "not included"), d.fees.source ?? undefined),
    kvRow(t("Lucro máximo", "Max profit"), m.unbounded_profit ? "∞" : money(d, d.totals.max_profit)),
    kvRow(t("Perda máxima", "Max loss"), m.unbounded_loss ? "−∞" : money(d, d.totals.max_loss)),
    kvRow(t("Relação ganho/risco", "Reward/risk"), m.reward_risk == null ? null : num(m.reward_risk, 2)),
    kvRow(t("Breakevens (no 1º venc.)", "Breakevens (1st expiry)"), m.breakevens.length ? m.breakevens.map((b) => `${num(b, 2)} (${pct(b / d.spot - 1, 1)})`).join(" · ") : null),
    kvRow(t("Base dos extremos", "Extremes basis"), m.extremes_basis === "exact" ? t("exata (payoff linear por partes)", "exact (piecewise-linear payoff)") : t("grade 0 … 3× spot (curva não linear)", "grid 0 … 3× spot (non-linear curve)")),
    m.reason ? el("div", { class: "ostr-warn" }, tx(m.reason)) : null);
  const mid = box(boxHead(null, t("Probabilidade (hipótese explícita)", "Probability (explicit hypothesis)")),
    kvRow(t("Prob. de lucro no 1º venc.", "Prob. of profit at 1st expiry"), pop.pop == null ? null : pct(pop.pop, 1)),
    kvRow(t("P&L esperado", "Expected P&L"), money(d, d.totals.expected_pnl), pop.expected_basis === "closed_form" ? t("fórmula fechada", "closed form") : t("quadratura", "quadrature")),
    kvRow("σ", pop.sigma == null ? null : pct(pop.sigma, 1), pop.vol_source ? tx(pop.vol_source) : undefined),
    kvRow(t("Deriva", "Drift"), pop.drift === "rn" ? `${t("neutra ao risco", "risk-neutral")} μ = ${pop.mu == null ? "—" : pct(pop.mu, 2)}` : t("zero (E[S] = S)", "zero (E[S] = S)")),
    kvRow(t("±1 DP no horizonte", "±1 SD at horizon"), pop.range_1sd ? `${num(pop.range_1sd[0], 2)} – ${num(pop.range_1sd[1], 2)}` : null, date(pop.horizon)),
    el("div", { class: "ostr-hyp" }, t(pop.hypothesis.pt, pop.hypothesis.en)),
    pop.reason ? el("div", { class: "ostr-warn" }, tx(pop.reason)) : null);
  const right = box(boxHead(null, t("Gregas da posição (hoje, no spot)", "Position greeks (today, at spot)")),
    kvRow("Delta", g ? `${num(g.delta, 3)} · ${num(d.totals.delta_shares, 1)} ${t("ações", "shares")}` : null),
    kvRow("Gamma", g ? num(g.gamma, 4) : null),
    kvRow(t("Vega (1 p.p.)", "Vega (1 pp)"), g ? `${num(g.vega_pp, 4)} · ${money(d, d.totals.vega_pp)}` : null),
    kvRow(t("Theta (1 pregão)", "Theta (1 session)"), g ? `${num(g.theta_du, 4)} · ${money(d, d.totals.theta_du)}` : null),
    kvRow(t("Tamanho", "Size"), `${num(d.contract.size, 0)} ${tx(d.contract.size_unit)} × ${num(d.contract.multiplier, 0)}`, checkText(d.contract.check)),
    d.greeks_reason ? el("div", { class: "ostr-warn" }, tx(d.greeks_reason)) : null);
  return el("div", { class: "ostr-page" }, unitChips, host, legend(d), el("div", { class: "ostr-cols" }, left, mid, right),
    el("div", { class: "ostr-asof" }, `${d.source} · ${t("pregão", "session")} ${date(d.trade_date)} · ${t("curvas por BS com IV fixa por perna (sticky strike)", "curves by BS with a fixed IV per leg (sticky strike)")}`));
}

function legsPage(d: Ostr, apply: (legs: Record<string, unknown>[] | null) => void): HTMLElement {
  type Ed = { kind: "call" | "put"; qty: string; strike: string; expiry: string; premium: string };
  const eds: Ed[] = d.legs.map((x) => ({ kind: x.kind, qty: String(x.qty), strike: String(x.strike), expiry: x.expiry, premium: "" }));
  const ro = d.legs.map((x) => x);
  const cols: Col<Leg>[] = [
    { key: "qty", label: t("Qtd", "Qty"), num: true, fmt: (v) => (v > 0 ? `+${v}` : String(v)), cls: (v) => (v > 0 ? "up" : "down") },
    { key: "kind", label: t("Tipo", "Type") },
    { key: "strike", label: "Strike", num: true, fmt: (v) => num(v, 2) },
    { key: "expiry", label: t("Venc.", "Expiry"), fmt: (v) => date(v) },
    { key: "symbol", label: t("Série", "Series") },
    { key: "premium", label: t("Prêmio", "Premium"), num: true, fmt: (v) => f2(v) },
    { key: "price_basis", label: t("Base", "Basis"), fmt: (v) => basisText(v) },
    { key: "iv", label: "IV", num: true, fmt: (v, r) => (v == null ? "—" : `${pct(v, 1)}${r.iv_source && r.iv_source !== "own" ? "*" : ""}`), title: (r) => (r.iv_source ? t(...(IVSRC[r.iv_source] ?? [r.iv_source, r.iv_source])) : undefined) },
    { key: "delta", label: "Δ", num: true, fmt: (v) => (v == null ? "—" : num(v, 2)) },
    { key: "oi", label: "OI", num: true, fmt: (v) => (v == null ? "—" : num(v, 0)) },
    { key: "vol_session", label: t("Vol. pregão", "Session vol."), num: true, fmt: (v) => (v == null ? "—" : num(v, 0)) },
    { key: "age_du", label: t("Idade (preg.)", "Age (sess.)"), num: true, fmt: (v) => (v == null ? "—" : String(v)) },
    { key: "spread_pct", label: "Spread", num: true, fmt: (v) => (v == null ? "—" : pct(v, 1)) },
    { key: "flags", label: t("Alertas", "Flags"), fmt: (v: string[]) => v.map(flagText).join(", "), cls: (v: string[]) => (v.length ? "ostr-flag" : "") },
  ];
  const grid = table(ro, cols, { numbered: true });
  const edHost = el("div", { class: "ostr-edit" });
  const drawEd = () => {
    // Editable grid (reference 4): one row per leg, bordered inputs in the cells; the row number is the leg's number.
    const hd = ["", t("Qtd", "Qty"), t("Tipo", "Type"), "Strike", t("Venc.", "Expiry"), t("Prêmio", "Premium"), ""];
    fill(edHost, el("div", { class: "sect" }, t("Editar pernas (prêmio vazio = o da cadeia)", "Edit legs (empty premium = the chain's)")),
      eds.length ? el("div", { class: "ostr-edit-wrap" }, el("table", { class: "grid lined ostr-ed" },
        el("thead", {}, el("tr", {}, ...hd.map((h) => el("th", {}, h)))),
        el("tbody", {}, ...eds.map((e, i) => el("tr", {},
          el("td", { class: "rn rn-keep" }, String(i + 1)),
          el("td", {}, inp(e.qty, "qty", (v) => (e.qty = v), "field num")),
          el("td", {}, sel(e.kind, (v) => (e.kind = v as "call" | "put"))),
          el("td", {}, inp(e.strike, "strike", (v) => (e.strike = v), "field num w")),
          el("td", {}, selExp(d, e.expiry, (v) => (e.expiry = v))),
          el("td", {}, inp(e.premium, t("prêmio", "premium"), (v) => (e.premium = v), "field num w")),
          el("td", { class: "act" }, el("button", { class: "btn ghost", title: t("Remover", "Remove"), onclick: () => { eds.splice(i, 1); drawEd(); } }, "×"))))))) : null,
      el("div", { class: "chips" },
        el("button", { class: "btn", onclick: () => { eds.push({ kind: "call", qty: "1", strike: String(d.legs[0]?.strike ?? d.spot), expiry: d.first_expiry, premium: "" }); drawEd(); } }, t("+ perna", "+ leg")),
        el("button", { class: "btn primary", onclick: () => apply(eds.map((e) => ({ kind: e.kind, qty: Number(e.qty), strike: Number(e.strike.replace(",", ".")), expiry: e.expiry,
                                                                               ...(e.premium.trim() ? { premium: Number(e.premium.replace(",", ".")) } : {}) }))) }, t("Aplicar pernas editadas", "Apply edited legs")),
        d.selection.method === "user" ? el("button", { class: "btn", onclick: () => apply(null) }, t("Voltar ao modelo", "Back to the template")) : null));
  };
  drawEd();
  const sel0 = d.selection;
  const dropped = Object.entries(sel0.dropped).map(([k, n]) => `${t(...(DROP[k] ?? [k, k]))}: ${n}`).join(" · ");
  return el("div", { class: "ostr-page" }, grid,
    el("div", { class: "ostr-asof" }, t("* IV não própria (informada, invertida do prêmio digitado ou da Cboe)", "* IV not ours (typed, backed out of the typed premium, or Cboe's)")),
    box(boxHead(null, t("Seleção automática", "Automatic selection")),
      kvRow(t("Método", "Method"), sel0.method === "auto" ? t("modelo", "template") : t("pernas editadas", "edited legs")),
      ...sel0.rules.map((r) => el("div", { class: "ostr-rule" }, tx(r))),
      ...sel0.notes.map((r) => el("div", { class: "ostr-warn" }, tx(r))),
      kvRow(t("Séries elegíveis", "Eligible series"), `${sel0.candidates} / ${sel0.series}`, dropped || undefined),
      kvRow(t("Filtros", "Filters"), `OI ≥ ${num(sel0.filters.min_oi, 0)} · vol ≥ ${num(sel0.filters.min_vol, 0)} · ${t("idade ≤", "age ≤")} ${sel0.filters.max_age ?? "∞"} ${t("pregões", "sessions")} · ${sel0.filters.require_iv ? t("exige IV", "IV required") : t("IV opcional", "IV optional")}`)),
    edHost);
}

const inp = (v: string, ph: string, set: (v: string) => void, cls: string) =>
  el("input", { class: cls, value: v, placeholder: ph, oninput: (e: Event) => set((e.target as HTMLInputElement).value) });
const sel = (v: string, set: (v: string) => void) => {
  const s0 = el("select", { class: "field", onchange: (e: Event) => set((e.target as HTMLSelectElement).value) },
    ...["call", "put"].map((k) => el("option", { value: k, selected: k === v }, k)));
  return s0;
};
const selExp = (d: Ostr, v: string, set: (v: string) => void) =>
  el("select", { class: "field", onchange: (e: Event) => set((e.target as HTMLSelectElement).value) },
    ...[...new Set([v, ...d.expirations.filter((e) => e >= d.settle).slice(0, 16)])].sort().map((e) => el("option", { value: e, selected: e === v }, date(e))));

function notesPage(d: Ostr): HTMLElement {
  const en = t("pt", "en") === "en";
  const r = d.rate;
  return el("div", { class: "ostr-notes" },
    el("div", { class: "ostr-dh" }, t("Hipóteses", "Assumptions")),
    ...(en ? d.assumptions.en : d.assumptions.pt).map((x) => el("p", {}, x)),
    el("div", { class: "ostr-dh" }, t("Dados desta tela", "Data on this screen")),
    el("p", {}, `${t("Fonte", "Source")}: ${d.source} · ${t("pregão", "session")} ${date(d.trade_date)} · spot ${num(d.spot, 2)} (${d.spot_source ?? "—"})`),
    el("p", {}, `${t("Taxa livre de risco", "Risk-free rate")}: ${r ? `${pct(r.annual, 2)} a.a. (${r.source}${r.date ? `, ${date(r.date)}` : ""}) → r = ${pct(r.r_cont, 3)} ${t("contínua", "continuous")}` : t("indisponível — IV e curvas antes do vencimento ficam em branco", "unavailable — IV and pre-expiry curves stay blank")}`),
    el("p", {}, `${t("Prêmio de entrada", "Entry premium")}: ${d.price_mode === "cross" ? t("cruzando o spread (compra no ask, venda no bid)", "crossing the spread (buy at ask, sell at bid)") : d.price_mode === "mid" ? t("meio bid/ask", "bid/ask mid") : t("fechamento do pregão; senão meio bid/ask; senão fechamento antigo (marcado)", "session close; else bid/ask mid; else older close (flagged)")}`),
    el("p", {}, `${t("Contrato", "Contract")}: ${tx(d.contract.unit_note)}${d.contract.basis ? ` — ${tx(d.contract.basis)}` : ""} (${checkText(d.contract.check)}${d.contract.ratio != null ? `, ${t("razão", "ratio")} ${num(d.contract.ratio, 3)}` : ""})`),
    el("p", {}, `${t("Hipótese de probabilidade", "Probability hypothesis")}: ${t(d.pop.hypothesis.pt, d.pop.hypothesis.en)}`),
    d.fees.rate ? el("p", {}, `${t("Taxas", "Fees")}: ${pct(d.fees.rate, 4)} ${t("do prêmio por perna", "of the premium per leg")} — ${d.fees.source}`) : null,
    d.errors.length ? el("p", { class: "ostr-err" }, d.errors.join(" · ")) : null);
}

// ---------------------------------------------------------------- register

register({
  name: "OSTR",
  title: ["Construtor de estratégias de opções", "Option strategy builder"],
  needsSecurity: true,
  aliases: ["OSA", "STRAT"],
  tails: [...Object.keys(CODES), "SHORT", "ATM", "HV", "ZD", "MID", "CROSS", "FEES"],
  usage: "<TICKER> OSTR [IC|IB|STRD|STRG|BULLC|BEARP|BEARC|BULLP|BFLYC|BFLYP|CALC|CALP|DIAGC|DIAGP] [SHORT] [AAAA-MM(-DD)] [ATM|D<nn>|OTM<n>] [W<n>] [HV|V<nn>] [ZD] [MID|CROSS] [FEES] [AGE<n>] [OI<n>] [Q<n>]",
  examples: ["PETR4 OSTR", "PETR4 OSTR STRD", "VALE3 OSTR BULLC D40 W5", "BOVA11 OSTR CALC", "SPY.US OSTR IC D16 W3"],
  help: [
    "Construtor de estratégias de opções com modelos prontos — travas de alta e de baixa (débito e crédito), straddle, strangle, iron condor, "
    + "iron butterfly, borboletas, calendários e diagonais — sobre as cadeias da B3 (brapi Pro; sem token só PETR4) ou dos EUA (Cboe com atraso, "
    + "TICKER.US). As pernas são escolhidas automaticamente por delta alvo (D25 = |delta| 0,25), por % fora do dinheiro (OTM5) ou ATM, com asas "
    + "a W<n>% do spot, só entre séries elegíveis: com prêmio, com IV (séries sem IV ficam de fora), OI ≥ OI<n>, sem negócio há no máximo AGE<n> "
    + "pregões (5 por padrão). As pernas podem ser editadas (quantidade, tipo, strike, vencimento, prêmio). Curvas de P&L hoje, no meio do prazo, "
    + "na véspera e no 1º vencimento, com a IV de cada perna fixa (sticky strike) — nos calendários a perna longa é avaliada no vencimento da curta "
    + "com a própria IV. Breakevens, lucro e perda máximos (∞ marcado), prêmio líquido, gregas da posição, probabilidade de lucro e P&L esperado sob "
    + "uma hipótese explícita: lognormal com σ = IV ATM (padrão), vol histórica de 63 pregões (HV) ou um número (V35 = 35%), deriva neutra ao risco "
    + "(padrão) ou zero (ZD). Prêmio de entrada: fechamento/meio (padrão), MID ou CROSS (compra no ask, venda no bid). FEES soma as tarifas da B3 "
    + "sobre o prêmio (parâmetro). Contrato: B3 1 opção = 1 ação (conferido nos dados), EUA 100 ações (padrão OCC assumido: a Cboe não informa o multiplicador); Q<n> = tamanho por unidade. Prêmio ou IV "
    + "ausente nunca vira zero: a perna é marcada e os números que dependem dela ficam em branco.",
    "Option strategy builder with ready-made templates — bull and bear verticals (debit and credit), straddle, strangle, iron condor, iron "
    + "butterfly, butterflies, calendars and diagonals — on B3 chains (brapi Pro; without a token only PETR4) or US chains (Cboe delayed, "
    + "TICKER.US). Legs are picked automatically by target delta (D25 = |delta| 0.25), by % out of the money (OTM5) or ATM, with wings W<n>% of "
    + "spot away, among eligible series only: with a premium, with an IV (series without IV are excluded), OI ≥ OI<n>, no trade for at most AGE<n> "
    + "sessions (5 by default). Legs can be edited (quantity, type, strike, expiry, premium). P&L curves today, mid-term, the day before and at the "
    + "first expiry, each leg's IV held fixed (sticky strike) — in calendars the long leg is valued at the short expiry with its own IV. Breakevens, "
    + "max profit and loss (∞ flagged), net premium, position greeks, probability of profit and expected P&L under an explicit hypothesis: "
    + "lognormal with σ = ATM IV (default), 63-session historical vol (HV) or a number (V35 = 35%), risk-neutral (default) or zero drift (ZD). "
    + "Entry premium: close/mid (default), MID or CROSS (buy at the ask, sell at the bid). FEES adds the B3 tariffs on the premium (a parameter). "
    + "Contract: B3 1 option = 1 share (checked on the data), US 100 shares (OCC standard assumed: Cboe does not report the multiplier); Q<n> = size per unit. A missing premium or IV never becomes zero: "
    + "the leg is flagged and the numbers that need it stay blank.",
  ],
  async render(v: View) {
    const sec = v.ctx.security!;
    const o = parseTails(v.ctx.tails);
    const go = (q: Partial<Opts>) => v.retail(toTails({ ...o, ...q }));
    let refreshNow = false;
    let edited: Record<string, unknown>[] | null = null;
    let data: Ostr | null = null;
    const state = { perUnit: false };

    const tplItems = (): MenuItem[] => ORDER.map((k, i) => ({
      label: t(...LABEL[k]), checked: o.template === k, sep: [4, 6, 8, 10].includes(i), run: () => go({ template: k, short: false }) }))
      .concat([{ label: t("Inverter (vendido ↔ comprado)", "Flip (short ↔ long)"), checked: o.short, sep: true, run: () => go({ short: !o.short }) }]);
    const selItems = (): MenuItem[] => [
      { label: t("Padrão do modelo", "Template default"), checked: o.sel === "auto", run: () => go({ sel: "auto", delta: null, otm: null }) },
      { label: "ATM", checked: o.sel === "atm", run: () => go({ sel: "atm", delta: null, otm: null }) },
      ...[0.10, 0.16, 0.20, 0.25, 0.30, 0.40].map((x, i) => ({ label: `|delta| ${num(x, 2)}`, checked: o.sel === "delta" && o.delta === x, sep: i === 0,
                                                             run: () => go({ sel: "delta", delta: x, otm: null }) })),
      ...[0.02, 0.05, 0.10].map((x, i) => ({ label: `${pct(x, 0)} ${t("fora do dinheiro", "out of the money")}`, checked: o.sel === "otm" && o.otm === x, sep: i === 0,
                                            run: () => go({ sel: "otm", otm: x, delta: null }) })),
      ...[0.02, 0.05, 0.10].map((x, i) => ({ label: `${t("Asas", "Wings")} ${pct(x, 0)} ${t("do spot", "of spot")}`, checked: (o.wing ?? 0.05) === x, sep: i === 0,
                                            run: () => go({ wing: x }) })),
      ...(data?.expirations ?? []).slice(0, 12).map((e, i) => ({ label: `${t("1º venc.", "1st exp.")} ${date(e)}`, checked: (o.expiry ?? data?.expiries[0]) === e, sep: i === 0,
                                                                 run: () => go({ expiry: e }) })),
    ];
    const hypItems = (): MenuItem[] => [
      { label: t("σ = IV ATM do 1º vencimento", "σ = ATM IV of the 1st expiry"), checked: o.vol === "atm", run: () => go({ vol: "atm" }) },
      { label: t("σ = vol histórica (63 pregões)", "σ = historical vol (63 sessions)"), checked: o.vol === "hv", run: () => go({ vol: "hv" }) },
      ...[0.2, 0.3, 0.4, 0.5].map((x) => ({ label: `σ = ${pct(x, 0)}`, checked: o.vol === x, run: () => go({ vol: x }) })),
      { label: t("Deriva neutra ao risco (μ = r − q)", "Risk-neutral drift (μ = r − q)"), checked: !o.zero, sep: true, run: () => go({ zero: false }) },
      { label: t("Deriva zero (E[S] = S)", "Zero drift (E[S] = S)"), checked: o.zero, run: () => go({ zero: true }) },
      { label: t("Prêmio: fechamento/meio", "Premium: close/mid"), checked: o.price === "auto", sep: true, run: () => go({ price: "auto" }) },
      { label: t("Prêmio: meio bid/ask", "Premium: bid/ask mid"), checked: o.price === "mid", run: () => go({ price: "mid" }) },
      { label: t("Prêmio: cruzando o spread", "Premium: crossing the spread"), checked: o.price === "cross", run: () => go({ price: "cross" }) },
      { label: t("Incluir tarifas da B3 (0,134% do prêmio)", "Include B3 tariffs (0.134% of premium)"), checked: o.fees, sep: true, run: () => go({ fees: !o.fees }) },
    ];
    const bTpl = menuAct(96, t("Modelo", "Template"), tplItems);
    const bSel = menuAct(97, t("Pernas", "Legs"), selItems);
    const bHyp = menuAct(98, t("Hipótese", "Hypothesis"), hypItems);
    const bRef = actBtn(99, t("Atualizar", "Refresh"), () => { refreshNow = true; void paint(); });
    const n = (x: number | null) => (x == null ? "" : String(x));
    const ageIn = el("input", { type: "number", min: "0", max: "60", class: "field sm num", value: n(o.maxAge), placeholder: "5",
                                title: t("Excluir séries sem negócio há mais de N pregões (padrão 5)", "Drop series without a trade for over N sessions (default 5)") }) as HTMLInputElement;
    const oiIn = el("input", { type: "number", min: "0", step: "100", class: "field sm num w", value: n(o.minOi), placeholder: "0" }) as HTMLInputElement;
    const qIn = el("input", { type: "number", min: "1", class: "field sm num w", value: n(o.size), placeholder: t("padrão", "default"),
                              title: t("Opções (B3) ou contratos (EUA) por unidade de quantidade", "Options (B3) or contracts (US) per unit of quantity") }) as HTMLInputElement;
    const applyF = () => {
      const a = ageIn.value.trim() === "" ? null : Math.max(0, Math.min(60, Math.round(Number(ageIn.value))));
      const m = oiIn.value.trim() === "" ? null : Math.max(0, Math.round(Number(oiIn.value)));
      const z = qIn.value.trim() === "" ? null : Math.max(1, Math.round(Number(qIn.value)));
      go({ maxAge: Number.isFinite(a as number) ? a : null, minOi: m || null, size: z || null });
    };
    for (const i of [ageIn, oiIn, qIn]) i.addEventListener("keydown", (e) => (e as KeyboardEvent).key === "Enter" && applyF());
    const filters = el("div", { class: "ostr-flt" },
      el("span", { class: "cap" }, t("Liquidez", "Liquidity")),
      el("label", {}, t("sem negócio há ≤", "no trade for ≤"), ageIn, t("pregões", "sessions")),
      el("label", {}, t("OI mínimo", "min OI"), oiIn),
      el("label", {}, t("Tamanho", "Size"), qIn),
      el("button", { class: "btn sm", onclick: applyF }, t("Aplicar", "Apply")));
    const hdr = el("div", { class: "ostr-hdr" });
    const right = el("span", {}, t("Construtor de estratégias", "Strategy builder"));
    v.tool.replaceChildren(head(redBar({ sec, acts: [bTpl, bSel, bHyp, bRef], right: [right] }), filters, hdr));
    numberKeys(v, (k) => {
      const b = ({ 96: bTpl, 97: bSel, 98: bHyp, 99: bRef } as Record<number, HTMLElement>)[k];
      if (b) { b.click(); return true; }
      return false;
    });

    const paint = async () => {
      const refresh = refreshNow;
      refreshNow = false;
      loading(v, sec.toUpperCase().endsWith(".US") ? "Cboe" : "brapi Pro");
      try {
        const q = qs({
          template: edited ? "custom" : o.template, dir: o.short ? "short" : "long", expiry: o.expiry ?? undefined,
          sel: o.sel === "auto" ? undefined : o.sel, delta: o.delta ?? undefined, otm: o.otm ?? undefined, wing: o.wing ?? undefined,
          vol: typeof o.vol === "number" ? o.vol : o.vol, drift: o.zero ? "zero" : "rn", price: o.price, fees: o.fees ? "b3" : undefined,
          max_age: o.maxAge ?? undefined, min_oi: o.minOi ?? undefined, size: o.size ?? undefined,
          legs: edited ? JSON.stringify(edited) : undefined, refresh: refresh ? 1 : undefined,
        });
        const d = await api<Ostr>(`/api/ostr/${encodeURIComponent(sec)}?${q}`, { signal: v.signal, timeoutMs: 120_000 });
        data = d;
        right.textContent = `${t(d.template_label.pt, d.template_label.en)}${d.dir === "short" && d.selection.method === "auto" ? t(" — invertido", " — flipped") : ""} · ${d.expiries.map(date).join(" / ")}`;
        fill(hdr, summary(d),
          d.flagged_legs.length ? el("div", { class: "ostr-warn" }, t(`Pernas com alerta: ${d.flagged_legs.join(", ")} — veja a aba Pernas`, `Flagged legs: ${d.flagged_legs.join(", ")} — see the Legs tab`)) : null,
          el("div", { class: "ostr-hyp" }, el("b", {}, t("Hipótese: ", "Hypothesis: ")), t(d.pop.hypothesis.pt, d.pop.hypothesis.en),
            ` · ${t("IV fixa por perna (sticky strike)", "fixed IV per leg (sticky strike)")}`),
          d.errors.length ? el("div", { class: "ostr-err" }, d.errors.join(" · ")) : null);
        const tabs = pageTabs(v, [
          { label: t("Payoff e curvas", "Payoff and curves"), build: () => payoffPage(d, state) },
          { label: t("Pernas", "Legs"), build: () => legsPage(d, (legs) => { edited = legs; void paint(); }) },
          { label: t("Hipóteses e notas", "Assumptions and notes"), build: () => notesPage(d) },
        ], { key: "ostr", keys: true });
        fill(v.body, tabs.el);
        v.setExport(() => {
          if (tabs.current() === 1) {
            return tableExport(`ostr_legs_${d.underlying.toLowerCase()}`, d.legs, ["qty", "kind", "strike", "expiry", "symbol", "premium", "price_basis", "iv",
              "iv_source", "delta", "oi", "vol_session", "age_du", "spread_pct"].map((k) => ({ key: k, label: k })));
          }
          const cs = d.curves.filter((c) => c.pnl);
          return { name: `ostr_curves_${d.underlying.toLowerCase()}_${d.template}`, header: ["spot", ...cs.map((c) => `pnl_${c.key}_${c.date}_per_unit`)],
                   rows: d.grid.map((x, i) => [x, ...cs.map((c) => c.pnl![i])]) };
        });
        v.status({
          source: d.source,
          base: `${t(d.template_label.pt, d.template_label.en)} · ${d.legs.length} ${t("pernas", "legs")} · ${t("pregão", "session")} ${date(d.trade_date)}`,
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
