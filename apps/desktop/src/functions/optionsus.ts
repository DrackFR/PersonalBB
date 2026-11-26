// OPTUS and VXC (worker: optionsus.py, sources/cboe.py) — Cboe public delayed data, personal use only.
//   OPTUS <SYM> — one expiry of a US listed option chain (calls | strike | puts) with Cboe's IV and greeks, the smile,
//                 the ATM term structure, open interest by strike, put/call ratios, expected move, 25-delta skew and
//                 the bid/ask spread; the snapshot's age is shown (quotes delayed ≥ 15 min).
//   VXC         — VIX futures curve from the CFE daily settlements: contango/backwardation, front premium over VIX,
//                 roll per day, 30-day constant-maturity future, history of the front–second spread.
import { api, qs } from "../api";
import type { View } from "../types";
import { register } from "../command";
import { big, date, num, pct, t } from "../format";
import { el, fill, loading, showError, sourceBadge, tableExport, table, type Col } from "../ui";
import { card, kpi, lineChart } from "./altdata";
import { catChart } from "./catchart";
import "./options.css";
import { withBar } from "./actbar";

// Series colours as token references: catChart paints them as CSS, lineChart resolves them whenever it paints.
const C = { a: "var(--series-2)", b: "var(--series-1)", c: "var(--series-4)", d: "var(--up)", e: "var(--down)", g: "var(--text-muted)" };
const split = (s: string) => { const [pt, en] = s.split("|"); return t(pt, en ?? pt); };
const isExpiry = (x: string) => /^\d{4}-\d{2}(-\d{2})?$/.test(x);
const ivp = (x: number | null | undefined) => (x == null ? "—" : num(x * 100, 1));
const signed = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, d)}`);
const srcLine = (d: any) => el("div", { class: "alt-src" },
  el("span", {}, `${t("Fonte", "Source")}: ${d.source}`), d.url ? el("a", { href: d.url, target: "_blank", rel: "noreferrer" }, "↗") : null,
  d.ingested_at ? el("span", {}, `· ${t("baixado", "downloaded")} ${date(d.ingested_at)} ${String(d.ingested_at).slice(11, 16)} UTC`) : null,
  d.stale ? el("span", { class: "opt-behind" }, t("· cópia antiga (falha na atualização)", "· old copy (refresh failed)")) : null);

register({
  name: "OPTUS",
  title: ["Opções listadas EUA (com atraso)", "US listed options (delayed)"],
  usage: "OPTUS <SÍMBOLO> [vencimento AAAA-MM(-DD)] [ROOT <raiz>]",
  tails: ["ROOT"],
  examples: ["OPTUS SPY", "OPTUS SPX", "OPTUS AAPL 2026-12"],
  help: [
    "Cadeia de opções listadas nos EUA pelos dados públicos com atraso da Cboe (mínimo 15 min; uso pessoal e não comercial) ou, se ela não responder, do Yahoo Finance ou da Nasdaq (a tela diz qual e como a IV foi obtida): calls à esquerda, strike no centro, puts à direita, strike no dinheiro destacado. IV e gregas são as publicadas pela Cboe (modelo da Cboe), não recalculadas. Mostra o sorriso de volatilidade (IV fora do dinheiro), a estrutura a termo da IV no dinheiro, open interest por strike, razões put/call de OI e volume, movimento esperado pelo straddle no dinheiro, skew de 25 delta e o spread mediano bid/ask perto do dinheiro. Índices usam o prefixo da Cboe (SPX → _SPX) e podem ter várias raízes (SPX mensal, SPXW semanal): escolha em Raiz. A hora do instantâneo (UTC) e a idade aparecem no topo.",
    "US listed option chain from Cboe's public delayed data (at least 15 min; personal, non-commercial use) or, when it does not answer, from Yahoo Finance or Nasdaq (the screen says which and how IV was obtained): calls on the left, strike in the middle, puts on the right, at-the-money strike highlighted. IV and greeks are those published by Cboe (Cboe's model), not recomputed. Shows the volatility smile (out-of-the-money IV), the ATM IV term structure, open interest by strike, put/call ratios of OI and volume, the expected move from the ATM straddle, 25-delta skew and the median bid/ask spread near the money. Indices use Cboe's prefix (SPX → _SPX) and may have several roots (SPX monthly, SPXW weekly): pick one under Root. The snapshot time (UTC) and its age are shown at the top.",
  ],
  render: (v) => renderOptus(v),
});

/** The US chain: OPTUS <symbol>, and OPT / OMON of a US security (there the symbol is the panel's security). */
export async function renderOptus(v: View): Promise<void> {
  const tails = v.ctx.tails;
  const ri = tails.indexOf("ROOT");
  const root = ri >= 0 ? tails[ri + 1] : undefined;
  const own = v.ctx.security?.replace(/\.US$/, "");
  const sym = (own ?? tails.filter((x, i) => !isExpiry(x) && x !== "ROOT" && !(ri >= 0 && i === ri + 1))[0] ?? "SPY").toUpperCase().replace(/\.US$/, "");
  const expiry = tails.find(isExpiry);
  const symIn = el("input", { class: "field", value: sym, style: { width: "80px" }, title: t("Símbolo (SPY, AAPL, SPX…)", "Symbol (SPY, AAPL, SPX…)") }) as HTMLInputElement;
  symIn.addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    const s = symIn.value.trim().toUpperCase().replace(/\.US$/, "") || "SPY";
    if (own) v.run(`${s}.US OPT`); else v.retail([s]);
  });
  v.tool.replaceChildren(withBar(v, { sec: own ? v.ctx.security : undefined, title: t("Monitor de opções", "Option Monitor") }, symIn));
  loading(v, "Cboe / Yahoo / Nasdaq");
  let d: any;
  try {
    d = await api(`/api/optus/${encodeURIComponent(sym)}?${qs({ expiry, root })}`, { signal: v.signal });
  } catch (e) { return showError(v, e); }
  v.status({ source: d.source, ingested: d.ingested_at, event: d.session, ...sourceBadge(d.source, d.ingested_at, 15, d.stale) });
  const keep = (e: string, r?: string) => v.retail([...(own ? [] : [sym]), e, ...(r ? ["ROOT", r] : [])]);
  const expSel = el("select", { class: "field", title: t("Vencimento", "Expiry") },
    ...d.expirations.map((x: string) => el("option", { value: x, selected: x === d.expiry }, date(x)))) as HTMLSelectElement;
  expSel.addEventListener("change", () => keep(expSel.value));
  const rootSel = el("select", { class: "field", title: t("Raiz da opção", "Option root") },
    ...Object.entries(d.roots).map(([r, n]) => el("option", { value: r, selected: r === d.root }, `${r} (${n})`))) as HTMLSelectElement;
  rootSel.addEventListener("change", () => keep(d.expiry, rootSel.value));
  v.tool.replaceChildren(withBar(v, { sec: own ? v.ctx.security : undefined, title: t("Monitor de opções", "Option Monitor"),
      cmds: [[`${sym}.US OSTR`, t("Estratégias", "Strategies")], [`${sym}.US ERNM`, t("Movimento implícito", "Implied move")], [`${sym}.US DESC`, t("Descrição", "Description")], ["VXC", t("Curva do VIX", "VIX curve")]] },
    symIn, expSel, el("span", { class: "cap" }, t("Raiz", "Root")), rootSel, el("span", { class: "tb-spacer" }),
    el("button", { class: "btn", onclick: () => v.run(`${sym}.US OSTR`), title: t("Construtor de estratégias: modelos, curvas, prob. de lucro (OSTR)", "Strategy builder: templates, curves, prob. of profit (OSTR)") }, "OSTR"),
    el("button", { class: "btn", onclick: () => v.run(`${sym}.US ERNM`), title: t("Movimento implícito no próximo resultado (ERNM)", "Implied move for the next results (ERNM)") }, "ERNM")));

  const a = d.agg, spot = d.spot;
  const rows: any[] = d.rows;
  const atmK = a.atm_strike;
  const maxOi = Math.max(1, ...rows.flatMap((r) => [r.call?.open_interest ?? 0, r.put?.open_interest ?? 0]));
  // The ladder of OPT (options.css, reference 2): OI bars from the strike side, bid --up, ask --down, ITM on --accent-soft.
  const cell = (s: any, k: string, f: (x: any) => string, side: "c" | "p", itm: boolean) => {
    const oi = k === "open_interest" && s?.open_interest ? s.open_interest : 0;
    const cls = ["n", k === "bid" ? "bid" : k === "ask" ? "ask" : "", itm ? "itm" : "", oi ? `oi ${side} bar-fill${side === "p" ? " l" : ""}` : ""].join(" ");
    return el("td", { class: cls, style: oi ? `--fill: ${((oi / maxOi) * 100).toFixed(1)}%` : undefined }, s ? f(s[k]) : "");
  };
  const callCols: [string, string, (x: any) => string][] = [["open_interest", "OI", (x) => big(x, 1)], ["volume", "Vol", (x) => big(x, 1)],
    ["iv_cboe", "IV %", ivp], ["delta_cboe", "Δ", (x) => num(x, 2)], ["bid", "Bid", (x) => num(x, 2)], ["ask", "Ask", (x) => num(x, 2)]];
  const putCols = [...callCols].reverse();
  const thead = el("thead", {},
    el("tr", {}, el("th", { class: "grp c", colspan: callCols.length }, "CALLS"), el("th", { class: "k" }, ""),
      el("th", { class: "grp p", colspan: putCols.length }, "PUTS")),
    el("tr", {},
      ...callCols.map(([, l]) => el("th", { class: "n", title: `call ${l}` }, l)), el("th", { class: "k" }, "Strike"),
      ...putCols.map(([, l]) => el("th", { class: "n", title: `put ${l}` }, l))));
  let atmRow: HTMLElement | null = null;
  const tbody = el("tbody", {}, ...rows.map((r) => {
    const tr = el("tr", { class: r.strike === atmK ? "atm" : "" },
      ...callCols.map(([k, , f]) => cell(r.call, k, f, "c", !!spot && r.strike < spot)),
      el("td", { class: "k" }, num(r.strike, r.strike % 1 ? 2 : 0)),
      ...putCols.map(([k, , f]) => cell(r.put, k, f, "p", !!spot && r.strike > spot)));
    if (r.strike === atmK) atmRow = tr;
    return tr;
  }));
  const chainTbl = el("div", { class: "opt-chain tall" }, el("table", { class: "grid lined opt-ladder" }, thead, tbody));

  const strikes = d.smile.map((x: any) => num(x.strike, 0));
  const spotAt = (() => {
    const ks: number[] = d.smile.map((x: any) => x.strike);
    const i = ks.findIndex((k) => k >= spot);
    if (i <= 0) return i;
    return i - 1 + (spot - ks[i - 1]) / (ks[i] - ks[i - 1]);
  })();
  const marker = spot ? { at: spotAt, label: `${t("à vista", "spot")} ${num(spot, 2)}` } : null;
  const smile = catChart(strikes, [
    { name: t("IV fora do dinheiro", "OTM IV"), color: C.a, values: d.smile.map((x: any) => (x.iv_otm == null ? null : x.iv_otm * 100)) },
    { name: "call IV", color: C.d, kind: "dot", values: d.smile.map((x: any) => (x.iv_call == null ? null : x.iv_call * 100)) },
    { name: "put IV", color: C.e, kind: "dot", values: d.smile.map((x: any) => (x.iv_put == null ? null : x.iv_put * 100)) },
  ], (x) => `${num(x, 0)}%`, { height: 220, marker });
  const oi = catChart(strikes, [
    { name: "call OI", color: C.d, kind: "bar", values: d.smile.map((x: any) => x.oi_call ?? null) },
    { name: "put OI", color: C.e, kind: "bar", values: d.smile.map((x: any) => x.oi_put ?? null) },
  ], (x) => big(x, 0), { height: 220, marker });
  const term = catChart(d.term.map((x: any) => x.expiry.slice(5)), [
    { name: t("IV no dinheiro", "ATM IV"), color: C.a, values: d.term.map((x: any) => (x.atm_iv == null ? null : x.atm_iv * 100)) },
    { name: t("mensais", "monthlies"), color: C.b, kind: "dot", values: d.term.map((x: any) => (x.monthly && x.atm_iv != null ? x.atm_iv * 100 : null)) },
  ], (x) => `${num(x, 0)}%`, { height: 200 });
  const age = d.age_min;
  fill(v.body, el("div", { class: "alt-root" },
    el("div", { class: "alt-kpis" },
      kpi(d.underlying, num(spot, 2), `${t("sessão", "session")} ${date(d.session)}`),
      kpi(t("Instantâneo", "Snapshot"), d.timestamp ? `${d.timestamp.slice(11, 16)} UTC` : "—",
        age == null ? t("atraso ≥ 15 min", "delayed ≥ 15 min") : `${t("há", "")} ${age < 120 ? `${num(age, 0)} min` : `${num(age / 60, 1)} h`}${t("", " ago")} · ${t("atraso ≥ 15 min", "delayed ≥ 15 min")}`,
        age != null && age > 60 ? "down" : ""),
      kpi(t("Vencimento", "Expiry"), date(d.expiry), `${d.days} ${t("dias", "days")} · ${d.monthly ? t("mensal", "monthly") : t("não mensal", "non-monthly")} · ${d.root}`),
      kpi(t("IV no dinheiro", "ATM IV"), ivp(a.atm_iv) + "%", `strike ${num(atmK, 0)}`),
      kpi(t("Movimento esperado", "Expected move"), a.expected_move_pct == null ? "—" : `±${pct(a.expected_move_pct, 1)}`,
        a.straddle == null ? t("sem bid/ask no ATM", "no ATM bid/ask") : `straddle ${num(a.straddle, 2)}`),
      kpi("Put/Call OI", num(a.pc_oi, 2), `vol ${num(a.pc_volume, 2)}`),
      kpi(t("Skew 25Δ", "25Δ skew"), a.skew25 == null ? "—" : `${signed(a.skew25 * 100, 1)} pp`, `put ${ivp(a.put25_iv)} · call ${ivp(a.call25_iv)}`),
      kpi(t("Spread mediano", "Median spread"), a.median_spread_pct == null ? "—" : pct(a.median_spread_pct, 1),
        `${a.near_quoted}/${a.near_count} ${t("cotadas ±10%", "quoted ±10%")}`)),
    el("div", { class: "alt-grid2" }, card(t("Sorriso (IV % por strike, ±30% do à vista, só séries com bid)", "Smile (IV % by strike, ±30% of spot, quoted series only)"), smile),
      card(t("Open interest por strike (±30% do à vista)", "Open interest by strike (±30% of spot)"), oi)),
    card(t("Estrutura a termo (IV no dinheiro por vencimento)", "Term structure (ATM IV by expiry)"), term),
    card(`${t("Cadeia", "Chain")} — ${d.series_count} ${t("séries", "series")}`, chainTbl),
    ...(d.errors ?? []).map((e: string) => el("div", { class: "alt-note" }, "• " + e)),
    ...d.notes.map((n: string) => el("div", { class: "alt-note" }, "• " + split(n))),
    srcLine(d)));
  // Centre the ATM row inside the chain's own scroll box (scrollIntoView would also scroll the panel past the KPIs).
  requestAnimationFrame(() => {
    const row = atmRow as HTMLElement | null;
    if (row) chainTbl.scrollTop = Math.max(0, row.offsetTop - chainTbl.clientHeight / 2);
  });
  const flat = rows.map((r) => ({ strike: r.strike, c_oi: r.call?.open_interest, c_vol: r.call?.volume, c_iv: r.call?.iv_cboe, c_delta: r.call?.delta_cboe,
                                  c_bid: r.call?.bid, c_ask: r.call?.ask, p_bid: r.put?.bid, p_ask: r.put?.ask, p_delta: r.put?.delta_cboe,
                                  p_iv: r.put?.iv_cboe, p_vol: r.put?.volume, p_oi: r.put?.open_interest }));
  const exCols: Col<any>[] = Object.keys(flat[0] ?? { strike: 0 }).map((k) => ({ key: k, label: k, num: true }));
  v.setExport(() => tableExport(`optus_${d.underlying}_${d.expiry}`, flat, exCols));
}

register({
  name: "VXC",
  title: ["Curva de futuros de VIX (Cboe)", "VIX futures curve (Cboe)"],
  usage: "VXC [meses de histórico: 6 | 12 | 24 | 36]",
  tails: ["6", "12", "24", "36"],
  examples: ["VXC", "VXC 24"],
  help: [
    "Estrutura a termo dos futuros de VIX (VX mensais) pelos preços de liquidação diária oficiais da CFE (Cboe), com o VIX à vista: curva, contango/backwardation (M2/M1 − 1), prêmio do primeiro vencimento sobre o VIX, roll por dia útil até o vencimento, futuro de prazo constante de 30 dias (VX30, interpolado entre M1 e M2) e o roll de 30 dias (VX30/VIX − 1: o que um VX comprado de prazo constante perde num mês se VIX e curva não se moverem — suposição, não previsão). Histórico do spread M2 − M1, do contango e do VIX, com percentil do contango atual. A Cboe publica os CSVs de liquidação com atraso de alguns dias: a data 'em' aparece no topo.",
    "VIX futures term structure (monthly VX) from the official CFE (Cboe) daily settlement prices, with the VIX spot: the curve, contango/backwardation (M2/M1 − 1), the front month's premium over VIX, roll per business day to expiry, a 30-day constant-maturity future (VX30, interpolated between M1 and M2) and the 30-day roll (VX30/VIX − 1: what a constant-maturity long VX position loses in a month if VIX and the curve stay put — an assumption, not a forecast). History of the M2 − M1 spread, contango and VIX, with the current contango's percentile. Cboe publishes the settlement CSVs a few days late: the 'as of' date is shown at the top.",
  ],
  async render(v) {
    const months = ["6", "12", "24", "36"].includes(v.ctx.tails[0]) ? v.ctx.tails[0] : "12";
    v.tool.replaceChildren(...["6", "12", "24", "36"].map((m) => el("button", { class: `chip ${m === months ? "on" : ""}`, onclick: () => v.retail([m]) }, `${m}M`)));
    loading(v, "Cboe CFE");
    let d: any;
    try {
      d = await api(`/api/vxc?${qs({ months })}`, { signal: v.signal });
    } catch (e) { return showError(v, e); }
    v.status({ source: "Cboe", ingested: d.ingested_at, event: d.as_of, ...sourceBadge(d.source, d.ingested_at, 180, d.stale) });
    const m = d.metrics, st = d.stats;
    const curve: any[] = d.curve;
    const curveChart = catChart(curve.map((c) => c.contract), [
      { name: t("liquidação VX", "VX settlement"), color: C.a, values: curve.map((c) => c.settle) },
      ...(d.vix != null ? [{ name: `VIX ${num(d.vix, 2)}`, color: C.b, dash: "4 3", values: curve.map(() => d.vix) }] : []),
    ], (x) => num(x, 1), { height: 230 });
    const h: any[] = d.history;
    const dates = h.map((x) => x.date);
    const lvl = lineChart(v, 220, [
      { name: "M1", color: C.a, dates, values: h.map((x) => x.m1) },
      { name: "M2", color: C.c, dates, values: h.map((x) => x.m2) },
      { name: "VIX", color: C.b, dates, values: h.map((x) => x.vix ?? null), dashed: true },
    ], (x) => num(x, 1));
    const spr = lineChart(v, 200, [{ name: "M2 − M1", color: C.a, dates, values: h.map((x) => x.spread), bars: true }], (x) => num(x, 2));
    const ctg = lineChart(v, 200, [{ name: t("contango %", "contango %"), color: C.c, dates, values: h.map((x) => x.contango_pct) }], (x) => `${num(x, 1)}%`);
    const cols: Col<any>[] = [
      { key: "contract", label: t("Contrato", "Contract") },
      { key: "expiry", label: t("Vencimento", "Expiry"), fmt: date },
      { key: "days", label: t("Dias", "Days"), num: true, fmt: (x) => num(x, 0) },
      { key: "settle", label: t("Liquidação", "Settle"), num: true, fmt: (x) => num(x, 4) },
      { key: "vs_vix", label: t("vs VIX", "vs VIX"), num: true, fmt: (_, r) => (d.vix ? signed(r.settle - d.vix, 2) : "—"), raw: (r) => (d.vix ? r.settle - d.vix : null) },
      { key: "volume", label: "Vol", num: true, fmt: (x) => big(x, 1) },
      { key: "oi", label: "OI", num: true, fmt: (x) => big(x, 1) },
      { key: "as_of", label: t("Em", "As of"), fmt: (x, r) => el("span", { class: r.behind ? "opt-behind" : "" }, date(x)) },
    ];
    const stateTxt = m.state === "contango" ? "contango" : m.state === "backwardation" ? "backwardation" : "—";
    fill(v.body, el("div", { class: "alt-root" },
      el("div", { class: "alt-kpis" },
        kpi(t("Em", "As of"), date(d.as_of), d.as_of_age_days ? t(`${d.as_of_age_days} ${d.as_of_age_days === 1 ? "dia" : "dias"} atrás`, `${d.as_of_age_days} ${d.as_of_age_days === 1 ? "day" : "days"} ago`) : t("hoje", "today"), d.as_of_age_days > 3 ? "down" : ""),
        kpi("VIX", num(d.vix, 2), date(d.vix_date)),
        kpi("M1 / M2", `${num(m.m1, 2)} / ${num(m.m2, 2)}`, `${t("spread", "spread")} ${signed(m.spread, 2)}`),
        kpi(t("Contango", "Contango"), m.contango_pct == null ? "—" : `${signed(m.contango_pct, 1)}%`, stateTxt, m.state === "backwardation" ? "down" : "up"),
        kpi(t("Prêmio M1 / VIX", "M1 premium / VIX"), m.front_premium_pct == null ? "—" : `${signed(m.front_premium_pct, 1)}%`,
          m.roll_per_day == null ? "" : `${signed(m.roll_per_day, 3)} ${t("pts/dia útil", "pts/bus. day")} (${m.bdays_m1} DU)`),
        kpi("VX30", num(m.vx30, 2), m.roll30_pct == null ? "" : `${t("roll 30d", "30d roll")} ${signed(m.roll30_pct, 1)}%`),
        kpi(t("Percentil contango", "Contango percentile"), st.contango_pctile == null ? "—" : `${num(st.contango_pctile, 0)}`,
          `${st.days} ${t("pregões", "sessions")} · ${num(st.backwardation_pct, 0)}% ${t("em backwardation", "in backwardation")}`)),
      ...d.errors.map((e: string) => el("div", { class: "note warn" }, e)),
      el("div", { class: "alt-grid2" },
        card(`${t("Curva", "Curve")} — ${date(d.as_of)}`, curveChart),
        card(t("Contratos", "Contracts"), el("div", { class: "opt-chain tall" }, table(curve, cols, { sortable: false })))),
      card(t("M1, M2 e VIX", "M1, M2 and VIX"), lvl.wrap),
      el("div", { class: "alt-grid2" }, card(t("Spread M2 − M1 (pts)", "M2 − M1 spread (pts)"), spr.wrap), card(t("Contango % (M2/M1 − 1)", "Contango % (M2/M1 − 1)"), ctg.wrap)),
      d.missing.length ? el("div", { class: "alt-note" }, t(`Sem arquivo na Cboe (ainda não listado ou indisponível): ${d.missing.join(", ")}`,
        `No Cboe file (not listed yet or unavailable): ${d.missing.join(", ")}`)) : null,
      ...d.notes.map((n: string) => el("div", { class: "alt-note" }, "• " + split(n))),
      srcLine(d)));
    requestAnimationFrame(() => { lvl.draw(); spr.draw(); ctg.draw(); });
    v.setExport(() => tableExport("vxc_history", h, [
      { key: "date", label: "date" }, { key: "m1", label: "M1", num: true }, { key: "m2", label: "M2", num: true },
      { key: "spread", label: "M2-M1", num: true }, { key: "contango_pct", label: "contango_pct", num: true },
      { key: "vix", label: "VIX", num: true }, { key: "vx30", label: "VX30", num: true }]));
  },
});
