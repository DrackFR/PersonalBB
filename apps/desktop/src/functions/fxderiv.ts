// XCCY, FXFA, EFP (worker: fxbasis.py) and XNDF (worker: fxndf.py): basis, covered-parity arbitrage, futures against
// spot and NDF curves. The forward source and rate family default to the choices of XDF / XODF (fxdefaults.ts).
import "./altdata.css";
import "./fxfix.css";
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, signClass, t } from "../format";
import { load } from "../state";
import type { View } from "../types";
import { el, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { card, chip, gap, lineChart, note, PALETTE, signedNum, signedPct, type Block } from "./altdata";
import { arbitrage, marketPairOf, parseDeriv } from "./fxderiv-core";
import { pipOf, rateDigits } from "./fxfix-core";

export const DEFAULTS_KEY = "pbb.fxdefaults";
export interface FxDefaults { forward?: string; family?: string; spot?: string }

const rate = (v: number | null | undefined) => (v == null ? "—" : num(v, rateDigits(v)));
const pips = (v: number | null | undefined, spot: number) => (v == null ? "—" : signedNum(v / pipOf(spot), 1));
const bp = (v: number | null | undefined) => (v == null ? "—" : signedNum(v, 1));
const flags = (d: any) => [d.fixture ? el("span", { class: "badge fixture" }, "FIXTURE") : null, ...(d.errors ?? []).map((e: string) => note(e, "alt-err"))];
const nav = (v: View, cur: string) => v.tool.replaceChildren(...[["XCCY", t("Base entre moedas", "Cross-currency basis")],
  ["FXFA", t("Arbitragem", "Arbitrage")], ["EFP", "EFP"], ["XNDF", "NDF"]].map(([k, label]) => chip(label, k === cur, () => v.run(k))));

function show(v: View, body: (Node | null)[], blocks: Block[], exp: () => ReturnType<typeof tableExport>, source: string, event?: string) {
  fill(v.body, el("div", { class: "alt-root" }, ...body));
  for (const b of blocks) b.draw();
  v.setExport(exp);
  v.status({ source, event });
}

// ------------------------------------------------------------------ XCCY

async function xccyScreen(v: View) {
  const p = parseDeriv(v.ctx.tails);
  nav(v, "XCCY");
  loading(v, "DTCC · CME");
  const d = await api(`/api/fxbasis/xccy?${qs({ date: p.date ?? undefined })}`, { signal: v.signal, timeoutMs: 420_000 });
  const rows = d.rows.map((r: any) => ({ ccy: r.ccy, source: r.forward_source, family: r.family,
    ...Object.fromEntries(d.tenors.flatMap((k: string) => [[`t${k}`, r.traded[k]?.bp ?? null], [`i${k}`, r.implied[k]?.bp ?? null]])), r }));
  const cols: Col<any>[] = [
    { key: "ccy", label: t("Moeda", "Currency") },
    ...d.tenors.map((k: string) => ({ key: `t${k}`, label: `${k} ${t("negociada", "traded")}`, num: true, heat: true,
      headTitle: t("Swaps de base contra SOFR reportados à DTCC", "Basis swaps against SOFR reported to DTCC"),
      fmt: (x: number | null, r: any) => el("span", { title: r.r.traded[k] ? `${date(r.r.traded[k].session)} · ${r.r.traded[k].n ?? "—"} ${t("negócios", "trades")}` : "" }, bp(x)) })),
    ...d.tenors.map((k: string) => ({ key: `i${k}`, label: `${k} ${t("implícita", "implied")}`, num: true, heat: true, cls: () => "agx-calc",
      headTitle: t("Calculada: forward de mercado contra as curvas", "Computed: market forward against the curves"), fmt: (x: number | null) => bp(x) })),
    { key: "source", label: t("Forward", "Forward"), fmt: (x) => x ?? "—" },
    { key: "family", label: t("Curva", "Curve"), fmt: (x) => x ?? "—" },
  ];
  const detail = el("div", {});
  const blocks: Block[] = [];
  const pick = async (ccy: string) => {
    fill(detail, note(t("carregando histórico…", "loading history…")));
    try {
      const h = await api(`/api/fxbasis/xccy/${ccy}?sessions=20`, { signal: v.signal, timeoutMs: 420_000 });
      const dates = h.traded.map((x: any) => x.date);
      const chart = lineChart(v, 200, ["3M", "1Y", "2Y", "5Y"].map((k, i) => ({ name: `${k}`, color: PALETTE[i], dates,
        values: h.traded.map((x: any) => x.bp[k] ?? null) })), (x) => `${num(x, 1)} bp`);
      fill(detail, card(`${ccy} · ${t("base negociada por sessão (bp)", "traded basis by session (bp)")}`, chart.wrap),
        h.implied.length > 1 ? card(t("Base implícita guardada a cada consulta", "Implied basis kept at each query"),
          table(h.implied.slice().reverse().slice(0, 20).map((x: any) => ({ date: x.date, ...x.bp })),
            [{ key: "date", label: t("Data", "Date"), fmt: (x: string) => date(x) }, ...["3M", "6M", "1Y"].map((k) => ({ key: k, label: k, num: true, fmt: bp }))], { fit: true })) : null,
        note(h.note), ...(h.errors ?? []).map((e: string) => note(e, "alt-err")));
      chart.draw();
      detail.scrollIntoView({ block: "nearest" });
    } catch (e) {
      if (!v.signal.aborted) fill(detail, note((e as Error).message, "alt-err"));
    }
  };
  show(v, [
    card(t("Base entre moedas, bp sobre a curva da própria moeda (clique para o histórico)", "Cross-currency basis, bp over the currency's own curve (click for history)"),
      el("div", { class: "agx-scroll" }, table(rows, cols, { onRow: (r: any) => void pick(r.ccy) }))),
    note(t("Negociada: swaps de base contra SOFR da DTCC. Implícita (calculada): a taxa que o forward de mercado (CME, NDF ou B3) paga na moeda, menos a curva dela. BRL implícita = cupom cambial da B3 contra o DI. Positiva = o forward paga mais que a curva.",
      "Traded: DTCC basis swaps against SOFR. Implied (computed): the rate the market forward (CME, NDF or B3) pays in the currency, minus its own curve. BRL implied = B3's onshore dollar rate against DI. Positive = the forward pays more than the curve.")),
    detail,
    el("div", { class: "alt-src" }, "DTCC SDR · CME (Yahoo) · B3 · BIS / OECD"), ...flags(d),
  ], blocks, () => tableExport("xccy_basis", rows, cols), "DTCC · CME · B3", d.date);
  if (p.ccy) void pick(p.ccy);
}

// ------------------------------------------------------------------ FXFA

async function fxfaScreen(v: View) {
  const p = parseDeriv(v.ctx.tails);
  const saved = load<FxDefaults>(DEFAULTS_KEY, {});
  const pair = p.pair ?? (p.ccy ? marketPairOf(p.ccy) : "USDBRL");
  const source = p.source !== "AUTO" ? p.source : saved.forward ?? "AUTO";
  const family = p.family !== "AUTO" ? p.family : saved.family ?? "AUTO";
  nav(v, "FXFA");
  const input = el("input", { class: "fxx-in", value: pair, size: 8, "aria-label": t("Par", "Pair") }) as HTMLInputElement;
  const go = (s: string, f: string, pr = pair) => v.retail([pr, ...(s === "AUTO" ? [] : [s]), ...(f === "AUTO" ? [] : [f])]);
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") go(source, family, input.value.toUpperCase().replace("/", "")); });
  v.tool.append(gap(), input, ...["AUTO", "CME", "SDR", "B3"].map((s) => chip(s === "AUTO" ? t("Fonte auto", "Auto source") : s, s === source, () => go(s, family))),
    gap(), ...["AUTO", "OIS", "GOV", "MM"].map((f) => chip(f === "AUTO" ? t("Curva auto", "Auto curve") : f, f === family, () => go(source, f))));
  loading(v, "DTCC · CME · B3");
  const d = await api(`/api/fxbasis/fxfa/${pair}?${qs({ source, family, date: p.date ?? undefined })}`, { signal: v.signal, timeoutMs: 420_000 });
  const spot = d.spot.value;
  const rows = d.rows.map((r: any) => ({ ...r, mkt: r.market?.outright ?? null, mktp: r.market?.points ?? null,
    par: r.parity?.outright ?? null, parp: r.parity?.points ?? null, tr: r.parity_traded?.points ?? null }));
  const cols: Col<any>[] = [
    { key: "tenor", label: t("Prazo", "Tenor") },
    { key: "mktp", label: t("Pontos de mercado", "Market points"), num: true, fmt: (x) => pips(x, spot) },
    { key: "mkt", label: t("Forward de mercado", "Market forward"), num: true, fmt: rate },
    { key: "parp", label: t("Pontos da paridade", "Parity points"), num: true, cls: () => "agx-calc", fmt: (x) => pips(x, spot) },
    { key: "tr", label: t("Paridade c/ base negociada", "Parity with traded basis"), num: true, cls: () => "agx-calc", fmt: (x) => pips(x, spot) },
    { key: "r_usd", label: "USD %", num: true, fmt: (x) => (x == null ? "—" : num(x, 3)) },
    { key: "r_ccy", label: `${d.ccy} %`, num: true, fmt: (x) => (x == null ? "—" : num(x, 3)) },
    { key: "implied", label: t(`${d.ccy} implícita %`, `Implied ${d.ccy} %`), num: true, cls: () => "agx-calc", fmt: (x) => (x == null ? "—" : num(x, 3)) },
    { key: "basis_bp", label: t("Base (bp)", "Basis (bp)"), num: true, heat: true, cls: () => "agx-calc", fmt: bp },
  ];
  // calculator: the legs of one tenor, editable
  const withFwd = d.rows.filter((r: any) => r.market && r.r_usd != null);
  const start = withFwd.find((r: any) => r.tenor === "3M") ?? withFwd[0];
  const baseUsd = d.pair.startsWith("USD");
  const field = (label: string, value: number | null, step: string) => {
    const i = el("input", { type: "number", step, value: value == null ? "" : String(+value.toFixed(6)), "aria-label": label }) as HTMLInputElement;
    return { wrap: el("label", {}, label, i), input: i };
  };
  const f = {
    spot: field("Spot", spot, "0.0001"), forward: field("Forward", start?.market.outright ?? null, "0.0001"),
    rBase: field(t(`Juro ${d.pair.slice(0, 3)} %`, `${d.pair.slice(0, 3)} rate %`), start ? (baseUsd ? start.r_usd : start.r_ccy) : null, "0.01"),
    rQuote: field(t(`Juro ${d.pair.slice(3)} %`, `${d.pair.slice(3)} rate %`), start ? (baseUsd ? start.r_ccy : start.r_usd) : null, "0.01"),
    days: field(t("Dias", "Days"), start?.days ?? 91, "1"), notional: field(t(`Valor (${d.pair.slice(0, 3)})`, `Notional (${d.pair.slice(0, 3)})`), 1_000_000, "1000"),
  };
  const out = el("div", { class: "fxx-rows" });
  const compute = () => {
    const n = (x: { input: HTMLInputElement }) => Number(x.input.value);
    const legs = { spot: n(f.spot), forward: n(f.forward), rBase: n(f.rBase), rQuote: n(f.rQuote), days: n(f.days) };
    if (!(legs.spot > 0 && legs.forward > 0 && legs.days > 0 && n(f.notional) > 0)) { fill(out, note(t("preencha todos os campos", "fill every field"))); return; }
    const a = arbitrage(legs, n(f.notional));
    const base = d.pair.slice(0, 3), quote = d.pair.slice(3);
    const how = a.trade === "lend-base" ? t(`tomar ${quote}, comprar ${base} à vista, aplicar e vender ${base} a termo`, `borrow ${quote}, buy ${base} spot, lend it and sell ${base} forward`)
      : a.trade === "lend-quote" ? t(`tomar ${base}, vender à vista, aplicar ${quote} e recomprar ${base} a termo`, `borrow ${base}, sell it spot, lend ${quote} and buy ${base} back forward`)
      : t("sem arbitragem", "no arbitrage");
    fill(out, el("div", { class: "fxx-row" }, el("strong", {}, `${t("Paridade", "Parity")} ${rate(a.parity)}`),
      el("span", {}, `${t(`${base} implícito`, `implied ${base}`)} ${num(a.impliedBase, 3)}%`),
      el("span", { class: a.trade === "none" ? "fxx-muted" : "fxx-rich" }, `${t("Ganho no vencimento", "Profit at maturity")} ${quote} ${big(a.profit, 2)} (${num(a.bp, 1)} bp ${t("a.a.", "p.a.")})`)),
      note(how));
  };
  for (const x of Object.values(f)) x.input.addEventListener("input", compute);
  const curves = Object.entries(d.curves as Record<string, any>).map(([c, x]) => `${c}: ${x.source}${x.index ? ` (${x.index})` : ""} ${date(x.asof)}`).join(" · ");
  show(v, [
    card(`${d.pair} · spot ${rate(spot)} ${d.spot.time ?? date(d.spot.date)} · forward ${d.forward_source ?? "—"}`,
      el("div", { class: "agx-scroll" }, table(rows, cols, { fit: true }))),
    note(`${t("Curvas", "Curves")} (${d.family ?? "—"}): ${curves || "—"}`),
    card(t("Calculadora de arbitragem coberta", "Covered-arbitrage calculator"),
      el("div", { class: "fxx-form" }, ...Object.values(f).map((x) => x.wrap)), out,
      note(t("Sem spread de compra e venda, custos nem limite de crédito; juros simples ACT/360.", "No bid/ask, costs or credit limits; simple ACT/360 rates."))),
    d.expiries.length ? card(t("Vencimentos da fonte de forward", "Expiries of the forward source"),
      table(d.expiries.map((r: any) => ({ label: r.label, date: r.date, points: r.points, mid: r.mid, n: r.n_bars ?? r.n ?? null })),
        [{ key: "label", label: t("Contrato", "Contract") }, { key: "date", label: t("Vencimento", "Expiry"), fmt: (x: string) => date(x) },
          { key: "points", label: t("Pontos", "Points"), num: true, fmt: (x: number) => pips(x, spot) }, { key: "mid", label: "Outright", num: true, fmt: rate },
          { key: "n", label: t("Barras / negócios", "Bars / trades"), num: true }], { fit: true })) : null,
    d.forward ? el("div", { class: "alt-src" }, el("a", { href: d.forward.url, target: "_blank", rel: "noopener noreferrer" }, d.forward.name)) : null,
    ...flags(d),
  ], [], () => tableExport(`fxfa_${d.pair}`, rows, cols), d.forward?.name ?? "DTCC", d.date);
  compute();
}

// ------------------------------------------------------------------ EFP

async function efpScreen(v: View) {
  const p = parseDeriv(v.ctx.tails);
  nav(v, "EFP");
  loading(v, "CME (Yahoo Finance)");
  const d = await api(`/api/fxbasis/efp?${qs({ date: p.date ?? undefined })}`, { signal: v.signal, timeoutMs: 420_000 });
  const groups = p.ccy && d.groups.some((g: any) => g.ccy === p.ccy) ? d.groups.filter((g: any) => g.ccy === p.ccy) : d.groups;
  v.tool.append(gap(), chip(t("Todas", "All"), !p.ccy, () => v.retail([])), ...d.groups.map((g: any) => chip(g.ccy, g.ccy === p.ccy, () => v.retail([g.ccy]))));
  const cols: Col<any>[] = [
    { key: "contract", label: t("Contrato", "Contract") },
    { key: "expiry", label: t("Vencimento", "Expiry"), fmt: (x) => date(x) },
    { key: "future", label: t("Futuro (CME)", "Future (CME)"), num: true, fmt: (x) => (x == null ? "—" : num(x, x < 0.1 ? 6 : 4)) },
    { key: "change", label: t("Dia", "Day"), num: true, cls: (x: number) => signClass(x), fmt: (x) => signedPct(x, 2) },
    { key: "spot", label: t("Spot (par)", "Spot (pair)"), num: true, fmt: rate },
    { key: "efp", label: t("EFP (pips)", "EFP (pips)"), num: true, fmt: (x, r) => pips(x, r.spot) },
    { key: "efp_fair", label: t("Justo (pips)", "Fair (pips)"), num: true, cls: () => "agx-calc", fmt: (x, r) => pips(x, r.spot) },
    { key: "rich", label: t("Caro/barato", "Rich/cheap"), num: true, heat: true, cls: () => "agx-calc", fmt: (x, r) => pips(x, r.spot) },
    { key: "basis_bp", label: t("Base implícita (bp)", "Implied basis (bp)"), num: true, cls: () => "agx-calc", fmt: bp },
    { key: "bid", label: t("Compra", "Bid"), num: true, fmt: (x) => (x == null ? "—" : num(x, x < 0.1 ? 6 : 4)) },
    { key: "ask", label: t("Venda", "Ask"), num: true, fmt: (x) => (x == null ? "—" : num(x, x < 0.1 ? 6 : 4)) },
    { key: "volume", label: t("Volume", "Volume"), num: true, fmt: (x) => (x == null ? "—" : big(x, 0)) },
    { key: "oi", label: t("Contratos em aberto", "Open interest"), num: true, fmt: (x) => (x == null ? "—" : big(x, 0)) },
    { key: "n_bars", label: t("Barras", "Bars"), num: true, headTitle: t("Barras de 15 min casadas nas últimas 24 h; poucas = número pouco confiável", "Matched 15-minute bars of the last 24 h; few = weak number") },
  ];
  show(v, [
    ...groups.map((g: any) => card(`${g.pair} · ${g.root} · ${t("curva", "curve")} ${g.family ?? "—"}`,
      el("div", { class: "agx-scroll" }, table(g.contracts, cols, { fit: true })))),
    note(t("EFP = futuro menos spot, nos termos do par (JPY, CAD, CHF, MXN, BRL e ZAR invertidos). Justo = paridade coberta nas curvas, sem base. O preço negociado de EFP não é publicado de graça. Futuros com ~10 min de atraso; negociar o EFP exige cotação de mesa.",
      "EFP = future minus spot, in the pair's terms (JPY, CAD, CHF, MXN, BRL and ZAR inverted). Fair = covered parity on the curves, without basis. The negotiated EFP price has no free publication. Futures ~10 minutes delayed; dealing an EFP needs a desk quote.")),
    el("div", { class: "alt-src" }, el("a", { href: "https://www.cmegroup.com/markets/fx.html", target: "_blank", rel: "noopener noreferrer" }, "CME (Yahoo Finance)")),
    ...flags(d),
  ], [], () => tableExport("fx_efp", groups.flatMap((g: any) => g.contracts.map((c: any) => ({ pair: g.pair, ...c }))), [{ key: "pair", label: "pair" }, ...cols]), "CME (Yahoo Finance)", d.date);
}

// ------------------------------------------------------------------ XNDF

async function xndfScreen(v: View) {
  const p = parseDeriv(v.ctx.tails);
  nav(v, "XNDF");
  loading(v, "DTCC");
  if (p.ccy) {
    const d = await api(`/api/fxndf/${p.ccy}?${qs({ date: p.date ?? undefined })}`, { signal: v.signal, timeoutMs: 420_000 });
    v.tool.append(gap(), chip(t("← todas", "← all"), false, () => v.retail([])), el("strong", {}, d.pair));
    const rows = d.expiries;
    const cols: Col<any>[] = [
      { key: "date", label: t("Vencimento", "Expiry"), fmt: (x) => date(x) },
      { key: "days", label: t("Dias", "Days"), num: true },
      { key: "mid", label: "Outright", num: true, fmt: rate },
      { key: "points", label: t("Pontos", "Points"), num: true, cls: () => "agx-calc", fmt: (x) => (x == null ? "—" : num(x, 4)) },
      { key: "lo", label: t("Mín.", "Low"), num: true, fmt: rate },
      { key: "hi", label: t("Máx.", "High"), num: true, fmt: rate },
      { key: "n", label: t("Negócios", "Trades"), num: true },
      { key: "usd", label: "US$", num: true, fmt: (x) => (x == null ? "—" : big(x, 1)) },
    ];
    const tenorRows = Object.entries(d.tenors as Record<string, any>).map(([k, x]) => ({ tenor: k, ...x }));
    const hist = d.history;
    const chart = lineChart(v, 200, ["1M", "3M", "1Y"].map((k, i) => ({ name: `${k} ${t("yield implícito %", "implied yield %")}`, color: PALETTE[i],
      dates: hist.map((h: any) => h.session), values: hist.map((h: any) => h.tenors[k]?.yield ?? null) })), (x) => `${num(x, 2)}%`);
    show(v, [
      card(`${d.pair} · ${date(d.session)} · spot ${rate(d.spot)}${d.fixing ? ` · fixing ${rate(d.fixing.value)} ${d.fixing.source}` : ""}`,
        table(tenorRows, [{ key: "tenor", label: t("Prazo", "Tenor") }, { key: "points", label: t("Pontos", "Points"), num: true, cls: () => "agx-calc", fmt: (x: number) => num(x, 4) },
          { key: "outright", label: "Outright", num: true, cls: () => "agx-calc", fmt: rate }, { key: "yield", label: t("Yield implícito %", "Implied yield %"), num: true, cls: () => "agx-calc", fmt: (x: number) => (x == null ? "—" : num(x, 2)) }], { fit: true })),
      card(t("Histórico por sessão (yield implícito)", "History by session (implied yield)"), chart.wrap),
      card(t("Vencimentos negociados na sessão", "Expiries traded in the session"), table(rows, cols, { fit: true })),
      note(t("Composto calculado dos negócios que a DTCC publica; não é cotação de fechamento de mesa.", "Composite computed from the trades DTCC publishes; not a dealer's closing quote.")),
      el("div", { class: "alt-src" }, el("a", { href: d.url, target: "_blank", rel: "noopener noreferrer" }, d.source)), ...flags(d),
    ], [chart], () => tableExport(`xndf_${d.pair}`, rows, cols), "DTCC", d.session);
    return;
  }
  const d = await api(`/api/fxndf?${qs({ date: p.date ?? undefined })}`, { signal: v.signal, timeoutMs: 420_000 });
  const rows = d.rows.map((r: any) => ({ ...r, ...Object.fromEntries(d.tenors.map((k: string) => [`p${k}`, r.tenors[k]?.points ?? null])),
    y3: r.tenors["3M"]?.yield ?? null, y12: r.tenors["1Y"]?.yield ?? null, fix: r.fixing?.value ?? null }));
  const shown = ["1W", "1M", "2M", "3M", "6M", "1Y"].filter((k) => d.tenors.includes(k));
  const cols: Col<any>[] = [
    { key: "pair", label: t("Par", "Pair") },
    { key: "session", label: t("Sessão", "Session"), fmt: (x) => date(x) },
    { key: "spot", label: "Spot", num: true, fmt: rate },
    { key: "fix", label: t("Fixing de liquidação", "Settlement fixing"), num: true, fmt: (x, r) => (r.fixing ? el("span", { class: "agx-cell", title: `${r.fixing.settles} · ${r.fixing.source} · ${date(r.fixing.date)}` },
      rate(x), r.fixing.proxy ? el("span", { class: "fxx-tag" }, "proxy") : null) : "—") },
    ...shown.map((k) => ({ key: `p${k}`, label: `${k} ${t("pontos", "points")}`, num: true, cls: () => "agx-calc",
      fmt: (x: number | null, r: any) => (x == null ? "—" : el("span", { class: "agx-cell" }, num(x, 4),
        el("span", { class: "agx-sub" }, r.tenors[k].change == null ? "" : signedNum(r.tenors[k].change, 4)))) })),
    { key: "y3", label: t("3M yield %", "3M yield %"), num: true, cls: () => "agx-calc", fmt: (x) => (x == null ? "—" : num(x, 2)) },
    { key: "y12", label: t("1Y yield %", "1Y yield %"), num: true, cls: () => "agx-calc", fmt: (x) => (x == null ? "—" : num(x, 2)) },
    { key: "trades", label: t("Negócios", "Trades"), num: true },
    { key: "usd", label: "US$", num: true, fmt: (x) => big(x, 1) },
  ];
  show(v, [
    card(t("Curvas de NDF compostas da sessão (clique para o detalhe)", "Composite NDF curves of the session (click for detail)"),
      el("div", { class: "agx-scroll" }, table(rows, cols, { onRow: (r: any) => v.retail([r.ccy]) }))),
    note(t("Pontos por prazo interpolados dos negócios da DTCC; a variação (menor) é contra a sessão anterior. KRW, TWD, INR, IDR e PHP não têm fixing gratuito: mostra-se uma referência de banco central (proxy).",
      "Points by tenor interpolated from DTCC trades; the small figure is the change from the previous session. KRW, TWD, INR, IDR and PHP have no free fixing: a central-bank reference is shown (proxy).")),
    el("div", { class: "alt-src" }, el("a", { href: d.url, target: "_blank", rel: "noopener noreferrer" }, d.source)), ...flags(d),
  ], [], () => tableExport("xndf", rows, cols), "DTCC", d.rows[0]?.session);
}

const guard = (fn: (v: View) => Promise<void>) => async (v: View) => {
  try { await fn(v); } catch (e) { showError(v, e); }
};

register({
  name: "XCCY",
  title: ["Base entre moedas", "Cross-currency basis"],
  usage: "XCCY [BRL|EUR|JPY|…] [AAAA-MM-DD]",
  tails: ["EUR", "GBP", "JPY", "CHF", "AUD", "CAD", "BRL", "MXN", "ZAR"],
  examples: ["XCCY", "XCCY JPY", "XCCY BRL"],
  help: [
    "Base entre moedas por prazo: a negociada (swaps de base contra SOFR reportados à DTCC) e a implícita nos forwards (CME, NDF da DTCC ou B3) contra as curvas, com histórico por sessão.",
    "Cross-currency basis by tenor: traded (basis swaps against SOFR reported to DTCC) and implied by forwards (CME, DTCC NDFs or B3) against the curves, with history by session.",
  ],
  render: (v) => guard(xccyScreen)(v),
});

register({
  name: "FXFA",
  title: ["Arbitragem de câmbio e juros", "FX and interest-rate arbitrage"],
  usage: "FXFA [USDBRL] [CME|SDR|B3] [OIS|GOV|MM]",
  tails: ["USDBRL", "EURUSD", "USDJPY", "USDMXN", "CME", "SDR", "B3", "OIS", "GOV", "MM"],
  examples: ["FXFA", "FXFA EURUSD", "FXFA USDMXN CME"],
  help: [
    "Paridade coberta por prazo: forward de mercado, forward de paridade, juros das duas moedas, juro implícito e base; calculadora da operação de arbitragem com spot, forward e juros que você pode editar.",
    "Covered parity by tenor: market forward, parity forward, both currencies' rates, implied rate and basis; a calculator of the arbitrage trade with spot, forward and rates you can edit.",
  ],
  render: (v) => guard(fxfaScreen)(v),
});

register({
  name: "EFP",
  title: ["EFP e futuros de câmbio", "EFP and FX futures"],
  usage: "EFP [EUR|JPY|BRL|…]",
  tails: ["EUR", "GBP", "AUD", "NZD", "JPY", "CAD", "CHF", "MXN", "BRL", "ZAR"],
  examples: ["EFP", "EFP BRL"],
  help: [
    "Todos os futuros de câmbio da CME: preço, compra e venda, volume, contratos em aberto, EFP (futuro menos spot em barras casadas) contra o EFP justo pela paridade e a base implícita.",
    "Every CME FX future: price, bid and ask, volume, open interest, EFP (future minus spot on matched bars) against the parity fair EFP and the implied basis.",
  ],
  render: (v) => guard(efpScreen)(v),
});

register({
  name: "XNDF",
  title: ["Curvas de NDF", "NDF curves"],
  usage: "XNDF [BRL|KRW|INR|…]",
  tails: ["BRL", "CLP", "COP", "CNY", "INR", "IDR", "KRW", "MYR", "PHP", "TWD", "ARS"],
  examples: ["XNDF", "XNDF BRL"],
  help: [
    "Curvas de NDF por prazo padrão (1S a 1 ano) compostas dos negócios que a DTCC publica: pontos, outright, yield implícito, variação contra a sessão anterior, fixing de liquidação e histórico por sessão.",
    "NDF curves at standard tenors (1W to 1Y) composed from the trades DTCC publishes: points, outright, implied yield, change from the previous session, settlement fixing and history by session.",
  ],
  render: (v) => guard(xndfScreen)(v),
});
