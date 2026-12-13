// OVML — FX option pricer: European options on a pair, up to six legs, priced with Garman-Kohlhagen on the live spot, the
// FRD forward and a real volatility (options reported to DTCC with the day's smile, ETF options as a proxy, the pair's own
// history, or a number typed per leg). Premium in four units, greeks per leg and total, and the profit at expiry and today.
// A theoretical value: no dealer quotes it, and the source of each input is on the leg.
import "./ovml.css";
import { register } from "../command";
import { date, num, signClass, srcText, t } from "../format";
import type { MenuItem } from "../menus";
import { actBtn, boxHead, head, menuAct, numberKeys, pickField, redBar } from "../screen";
import { load, save, settings } from "../state";
import type { View } from "../types";
import { el, fill, toast } from "../ui";
import {
  autoSource, bestVol, brokenDate, buildForwards, ccyInput, CIP_NOTE, clock, daysBetween, fromIso, fxQuoteHead, garmanKohlhagen, growth, iso, loadCal, loadForwards, loadPair, loadVol, MARKET, nearestSmile, pairCurves, pairFromTails, pairOf,
  pairScale, parseAmount, rateAt, smileVol, strikeOfDelta, suggestedBar, tenorDate, termVol, typedDate, VOLSRC, type Cal, type Dist, type Family, type FwdSet, type FxForwards, type FxVol, type PairData, type RateCurve, type VolKey,
} from "./frd";
import { svgBox } from "./macrokit";

interface Leg { side: 1 | -1; call: boolean; strike: string; expiry: string; notional: string; vol: string }
interface Priced { leg: Leg; days: number; t: number; f: number; k: number; vol: number; volSrc: string; dfB: number; dfQ: number; price: number; pips: number; pctBase: number; delta: number; gamma: number; vega: number; theta: number; rho: number; n: number }
const KEY = "pbb.ovml";
interface Saved { pair?: string; legs?: Leg[]; src?: VolKey | "custom"; custom?: string; spot?: string }
const EXP = ["1W", "2W", "1M", "2M", "3M", "6M", "9M", "1Y", "18M", "2Y"];

register({
  name: "OVML",
  title: ["Precificação de opções de câmbio", "FX option pricing"],
  usage: "OVML [EURUSD]",
  tails: [],
  help: [
    "Precifica opções europeias de câmbio com até seis pernas (compra/venda, call/put da moeda base): strike em preço, ATM, ATMF ou delta (25D), vencimento em prazo ou data e nocional na moeda base. Spot ao vivo, termo do FRD e volatilidade das opções reportadas ao DTCC (com o sorriso), de ETF (proxy), histórica ou digitada. Mostra prêmio em moeda cotada, em pips, % e moeda base, gregas por perna e total e o resultado no vencimento e hoje. Valor teórico: não é cotação de dealer.",
    "Prices European FX options with up to six legs (buy/sell, call/put on the base currency): strike as a price, ATM, ATMF or delta (25D), expiry as a tenor or date and the notional in the base currency. Live spot, FRD's forward and volatility from options reported to DTCC (with the smile), ETF options (proxy), history or typed. Shows the premium in quote currency, pips, % and base currency, greeks per leg and total and the profit at expiry and today. A theoretical value: not a dealer's quote.",
  ],
  async render(v: View) {
    const st: Saved = load<Saved>(KEY, {});
    const raw = pairFromTails([...v.ctx.tails.map((x) => x.toUpperCase()), ...(v.ctx.security ? [v.ctx.security] : [])]);
    const pair = raw ? pairOf(...raw).join("") : st.pair ?? "EURUSD", b = pair.slice(0, 3), q = pair.slice(3);
    let legs: Leg[] = st.pair === pair && st.legs?.length ? st.legs : [{ side: 1, call: true, strike: "ATMF", expiry: "3M", notional: "1000000", vol: "" }];
    let src: VolKey | "custom" | null = st.src ?? null, custom = st.custom ?? "", spotTyped = "", unit: "q" | "pips" | "pct" | "b" = "q";
    let p: PairData | null = null, vol: FxVol | null = null, set: FwdSet | null = null, cb: RateCurve | null = null, cq: RateCurve | null = null, cal: Cal = null, family: Family | null = null, fwds: FxForwards | null = null, err: string[] = [], loading = true;
    const keep = () => save(KEY, { pair, legs, src: src ?? undefined, custom } satisfies Saved);
    const go = (x: string, y: string) => { if (x !== y) v.retail([pairOf(x, y).join("")]); else toast(t("Escolha duas moedas diferentes", "Pick two different currencies")); };
    const quoteBox = el("div", {}), ctl = el("div", { class: "ovml-ctl" }), main = el("div", { class: "ovml-main" });
    const strat = (xs: [1 | -1, boolean, string][]) => () => { const e = legs[0]?.expiry ?? "3M", n = legs[0]?.notional ?? "1000000"; legs = xs.map(([side, call, strike]) => ({ side, call, strike, expiry: e, notional: n, vol: "" })); keep(); paint(); };
    v.tool.replaceChildren(head(quoteBox, redBar({ acts: [
      menuAct(91, t("Estratégias", "Strategies"), () => [
        { label: "Call", run: strat([[1, true, "ATMF"]]) }, { label: "Put", run: strat([[1, false, "ATMF"]]) }, { label: "Straddle", run: strat([[1, true, "ATMF"], [1, false, "ATMF"]]) }, { label: "Strangle 25D", run: strat([[1, true, "25D"], [1, false, "25D"]]) },
        { label: "Risk reversal 25D", run: strat([[1, true, "25D"], [-1, false, "25D"]]) }, { label: "Butterfly 25D", run: strat([[1, true, "25D"], [1, false, "25D"], [-1, true, "ATMF"], [-1, false, "ATMF"]]) }, { label: t("Trava de alta (call spread)", "Call spread"), run: strat([[1, true, "ATMF"], [-1, true, "25D"]]) }, { label: t("Trava de baixa (put spread)", "Put spread"), run: strat([[1, false, "ATMF"], [-1, false, "25D"]]) }]),
      actBtn(92, t("Adicionar perna", "Add leg"), () => { if (legs.length < 6) { legs.push({ ...legs[legs.length - 1], vol: "" }); keep(); paint(); } else toast(t("Máximo de seis pernas", "Six legs at most")); }),
      menuAct(93, t("Unidade do prêmio", "Premium unit"), () => ([["q", q], ["pips", "pips"], ["pct", `% ${b}`], ["b", b]] as [typeof unit, string][]).map(([k, l]) => ({ label: l, checked: unit === k, run: () => { unit = k; paint(); } }))),
      actBtn(98, t("Recalcular", "Recalculate"), () => void refresh()), menuAct(99, t("Exportar", "Export"), () => [{ label: "CSV", run: () => v.exportCsv?.() }])], right: [t("Opções de câmbio", "Currency Options Valuation")] }), ctl));
    v.body.replaceChildren(el("div", { class: "ovml" }, main, suggestedBar([{ fn: "FXFM", text: ["Distribuição do par", "Distribution of the pair"], run: () => v.run(`FXFM ${pair}`) }, { fn: "FRD", text: ["Câmbio a termo", "FX forwards"], run: () => v.run(`FRD ${pair}`) }, { fn: "ALLQ", text: ["Cotações e volatilidades", "Quotes and volatilities"], run: () => v.run(`ALLQ ${pair}`) }])));
    v.subtitle(pair);
    numberKeys(v, (n) => { const btn = v.tool.querySelector<HTMLButtonElement>(`.fa-bar [data-n="${n}"]`); if (btn && !btn.disabled) { setTimeout(() => btn.click()); return true; } return false; });
    const numOf = (x: string) => (x.trim() ? parseAmount(x) : null);
    const spot = (): number | null => { const x = numOf(spotTyped); return x && x > 0 ? x : p ? (p.bid != null && p.ask != null ? (p.bid + p.ask) / 2 : p.last) : null; };
    const legDate = (l: Leg): Date | null => { if (!set) return null; const x = l.expiry.trim().toUpperCase(); if (/^\d{1,2}[WMY]$/.test(x)) return tenorDate(x, set.spot, set.today, cal); return typedDate(x, settings.lang === "en" ? "en" : "pt"); };
    /** One leg priced, or why it is not. */
    function price(l: Leg): Priced | string {
      const s = spot();
      if (s == null || !set) return loading ? "…" : t("sem curvas para o termo", "no curves for the forward");
      const d = legDate(l);
      if (!d) return t("vencimento inválido", "invalid expiry");
      const z = brokenDate(set, d), days = daysBetween(set.today, d);
      if (!z || days < 1) return t("vencimento fora da curva", "expiry outside the curve");
      const T = days / 365, f = s + z.pts / set.pip;
      // the discount factor of the quote currency, and the base's implied by the forward used
      const rq = rateAt(cq, T);
      const dfQ = rq == null ? 1 : 1 / growth(rq, days), dfB = (f / s) * dfQ;
      const rows = src && src !== "custom" ? vol?.sources[src]?.rows.filter((r) => !r.intraday) ?? [] : [];
      const atm = numOf(l.vol) ?? (src === "custom" ? numOf(custom) : termVol(rows, days));
      if (!atm || atm <= 0) return t("sem volatilidade: digite uma", "no volatility: type one");
      const sm = numOf(l.vol) != null || src === "custom" ? null : nearestSmile(rows, days);
      const dist: Dist = { f, vol: atm / 100, t: T, smile: sm?.smile ?? null };
      const key = l.strike.trim().toUpperCase();
      let k: number | null = key === "ATM" ? s : key === "ATMF" || !key ? f : numOf(l.strike);
      const dm = /^(\d{1,2}(?:[.,]\d)?)D$/.exec(key);
      let vv = atm / 100;
      if (dm) { const dl = Number(dm[1].replace(",", ".")) / 100; k = strikeOfDelta({ call: l.call, delta: dl, spot: s, vol: vv, t: T, dfBase: dfB, dfQuote: dfQ }); for (let i = 0; i < 12; i++) { vv = smileVol(dist, k); k = strikeOfDelta({ call: l.call, delta: dl, spot: s, vol: vv, t: T, dfBase: dfB, dfQuote: dfQ }); } }
      if (!k || k <= 0) return t("strike inválido", "invalid strike");
      vv = smileVol(dist, k);
      const n = numOf(l.notional);
      if (!n || n <= 0) return t("nocional inválido", "invalid notional");
      const g = garmanKohlhagen({ call: l.call, spot: s, strike: k, vol: vv, t: T, dfBase: dfB, dfQuote: dfQ, pip: set.pip });
      return { leg: l, days, t: T, f, k, vol: vv * 100, volSrc: numOf(l.vol) != null ? t("digitada", "typed") : src === "custom" ? t("digitada", "typed") : `${t(...VOLSRC[src!])}${sm ? ` · ${t("sorriso", "smile")} ${sm.tenor}` : ""}`, dfB, dfQ, n, ...g };
    }
    const money = (x: number) => num(x, Math.abs(x) >= 1e5 ? 0 : 2);
    const prem = (r: Priced) => (unit === "q" ? `${money(r.price * r.n)} ${q}` : unit === "pips" ? num(r.pips, 1) : unit === "pct" ? `${num(r.pctBase, 4)}%` : `${money((r.price * r.n) / spot()!)} ${b}`);

    function drawCtl() {
      const inp = (val: string, cls: string, label: string, set0: (x: string) => void, ph = "") => { const i = el("input", { class: `bb-amber-input ${cls}`, value: val, placeholder: ph, inputmode: "decimal", spellcheck: "false", "aria-label": label }) as HTMLInputElement; i.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter") i.blur(); }); i.addEventListener("change", () => { set0(i.value); keep(); drawCtl(); paint(); }); return i; };
      const items = (): MenuItem[] => [...(["sdr", "etf", "real", "ewma"] as VolKey[]).map((k) => ({ label: `${t(...VOLSRC[k])}${vol && !vol.sources[k] ? t(" · sem dados", " · no data") : ""}`, checked: src === k, disabled: !!vol && !vol.sources[k], run: () => { src = k; keep(); drawCtl(); paint(); } })), { label: t("Digitada", "Typed"), checked: src === "custom", sep: true, run: () => { src = "custom"; custom ||= "10"; keep(); drawCtl(); paint(); } }];
      fill(ctl, el("span", { class: "ovml-l" }, t("Par", "Pair")), ccyInput(b, (c) => go(c, q), t("Moeda base", "Base currency")), ccyInput(q, (c) => go(b, c), t("Moeda cotada", "Quote currency")),
        el("span", { class: "ovml-l" }, "Spot"), inp(spotTyped, "ovml-n", t("Spot (vazio = ao vivo)", "Spot (empty = live)"), (x) => { spotTyped = x; rebuild(); }, p ? num(spot(), pairScale(q, p.last).dp + 1) : "…"),
        el("span", { class: "ovml-l" }, t("Volatilidade", "Volatility")), pickField(src === "custom" ? t("Digitada", "Typed") : src ? t(...VOLSRC[src]) : "…", items, "ovml-src"), src === "custom" ? inp(custom, "ovml-n", t("Volatilidade (%)", "Volatility (%)"), (x) => { custom = x; }) : null);
    }
    function paint() {
      if (p) fill(quoteBox, fxQuoteHead(p, { valueDate: set ? iso(set.spot) : undefined }));
      const s = spot();
      const priced = legs.map(price), ok = priced.filter((x): x is Priced => typeof x !== "string");
      const dp = p ? pairScale(q, p.last).dp : 4;
      const upd = (i: number, patch: Partial<Leg>) => { legs[i] = { ...legs[i], ...patch }; keep(); paint(); };
      const txt = (i: number, key: "strike" | "expiry" | "notional" | "vol", label: string, ph = "", list?: string[]) => { const n = el("input", { class: "bb-amber-input ovml-cell", value: legs[i][key], placeholder: ph, spellcheck: "false", "aria-label": `${label} ${i + 1}`, title: list?.join(", ") }) as HTMLInputElement; n.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter") n.blur(); else if (e.key === "Escape") { n.value = legs[i][key]; n.blur(); } }); n.addEventListener("change", () => upd(i, { [key]: n.value.trim().toUpperCase() })); return n; };
      const rows: [string, (r: Priced) => string, boolean][] = [
        [t("Vencimento", "Expiry date"), (r) => date(iso(legDate(r.leg)!)), false], [t("Dias", "Days"), (r) => String(r.days), false], [t("Termo", "Forward"), (r) => num(r.f, dp + 2), false], ["Strike", (r) => num(r.k, dp + 1), false], [t("Volatilidade %", "Volatility %"), (r) => num(r.vol, 3), false],
        [t("Prêmio", "Premium"), (r) => prem(r), true], ["Delta %", (r) => num(r.delta * 100 * r.leg.side, 2), true], [t(`Delta (${b})`, `Delta (${b})`), (r) => money(r.delta * r.n * r.leg.side), true], [t("Gama (1%)", "Gamma (1%)"), (r) => money(r.gamma * r.n * r.leg.side), true],
        ["Vega (1 vol)", (r) => `${money(r.vega * r.n * r.leg.side)} ${q}`, true], [t("Teta (1 dia)", "Theta (1 day)"), (r) => `${money(r.theta * r.n * r.leg.side)} ${q}`, true], [t(`Rô (1% ${q})`, `Rho (1% ${q})`), (r) => `${money(r.rho * r.n * r.leg.side)} ${q}`, true]];
      const total = (f: (r: Priced) => number) => ok.reduce((x, r) => x + f(r), 0);
      const tot: Record<string, string> = ok.length ? { [rows[5][0]]: unit === "q" || unit === "b" ? `${money(total((r) => r.leg.side * r.price * r.n) / (unit === "b" ? s! : 1))} ${unit === "b" ? b : q}` : unit === "pips" ? num(total((r) => r.leg.side * r.pips), 1) : `${num(total((r) => r.leg.side * r.pctBase), 4)}%`,
        [rows[7][0]]: money(total((r) => r.leg.side * r.delta * r.n)), [rows[8][0]]: money(total((r) => r.leg.side * r.gamma * r.n)), [rows[9][0]]: `${money(total((r) => r.leg.side * r.vega * r.n))} ${q}`, [rows[10][0]]: `${money(total((r) => r.leg.side * r.theta * r.n))} ${q}`, [rows[11][0]]: `${money(total((r) => r.leg.side * r.rho * r.n))} ${q}` } : {};
      const tbl = el("table", { class: "grid ovml-tbl" }, el("thead", {}, el("tr", {}, el("th", {}), ...legs.map((_, i) => el("th", {}, t(`Perna ${i + 1}`, `Leg ${i + 1}`), legs.length > 1 ? el("button", { type: "button", class: "ovml-x", title: t("Remover perna", "Remove leg"), "aria-label": t("Remover perna", "Remove leg"), onclick: () => { legs.splice(i, 1); keep(); paint(); } }, "×") : null)), el("th", { class: "n" }, "Total"))),
        el("tbody", {},
          el("tr", {}, el("td", { class: "ovml-l" }, t("Operação", "Side")), ...legs.map((l, i) => el("td", {}, pickField(l.side > 0 ? t("Compra", "Buy") : t("Venda", "Sell"), () => [{ label: t("Compra", "Buy"), checked: l.side > 0, run: () => upd(i, { side: 1 }) }, { label: t("Venda", "Sell"), checked: l.side < 0, run: () => upd(i, { side: -1 }) }], "ovml-cell"))), el("td", {})),
          el("tr", {}, el("td", { class: "ovml-l" }, t("Tipo", "Type")), ...legs.map((l, i) => el("td", {}, pickField(`${l.call ? "Call" : "Put"} ${b}`, () => [{ label: `Call ${b} / Put ${q}`, checked: l.call, run: () => upd(i, { call: true }) }, { label: `Put ${b} / Call ${q}`, checked: !l.call, run: () => upd(i, { call: false }) }], "ovml-cell"))), el("td", {})),
          el("tr", {}, el("td", { class: "ovml-l", title: t("preço, ATM (spot), ATMF (termo) ou delta: 25D", "price, ATM (spot), ATMF (forward) or delta: 25D") }, "Strike / delta"), ...legs.map((_, i) => el("td", {}, txt(i, "strike", "Strike", "ATMF", ["ATM", "ATMF", "25D", "10D"]))), el("td", {})),
          el("tr", {}, el("td", { class: "ovml-l" }, t("Vencimento", "Expiry")), ...legs.map((_, i) => el("td", {}, txt(i, "expiry", t("Vencimento", "Expiry"), "3M", EXP))), el("td", {})),
          el("tr", {}, el("td", { class: "ovml-l" }, t(`Nocional (${b})`, `Notional (${b})`)), ...legs.map((_, i) => el("td", {}, txt(i, "notional", t("Nocional", "Notional"), "1000000"))), el("td", {})),
          el("tr", {}, el("td", { class: "ovml-l", title: t("vazio = da fonte escolhida", "empty = from the chosen source") }, t("Vol própria %", "Own vol %")), ...legs.map((_, i) => el("td", {}, txt(i, "vol", t("Volatilidade própria", "Own volatility"), "auto"))), el("td", {})),
          ...rows.map(([label, f, tt]) => el("tr", { class: label === rows[5][0] ? "ovml-prem" : "" }, el("td", { class: "ovml-l" }, label), ...priced.map((r) => el("td", { class: `n${typeof r === "string" ? " missing" : ""}`, title: typeof r === "string" ? r : `${r.volSrc}` }, typeof r === "string" ? (label === rows[5][0] ? r : "—") : f(r))), el("td", { class: "n ovml-tot" }, tt ? tot[label] ?? "" : "")))));
      const note = el("div", { class: "ovml-note" }, [p ? `Spot ${num(s, dp + 1)} ${spotTyped ? t("digitado", "typed") : p.bid != null ? t(`composto de ${p.feeds} fontes · ${clock(p.date)}`, `composite of ${p.feeds} feeds · ${clock(p.date)}`) : `${srcText(p.source)} · ${clock(p.date)}`}` : null,
        set ? (set.source === "CIP" ? CIP_NOTE(family) : `${t("Termo", "Forward")}: ${t(...MARKET[set.source as "SDR"])}`) : null, src && src !== "custom" && vol?.sources[src] ? `σ: ${t(...VOLSRC[src])} · ${srcText(vol.sources[src]!.source)} · ${date(vol.sources[src]!.date)}` : src === "custom" ? t("σ digitada", "typed σ") : null,
        t("valor teórico (Garman-Kohlhagen), não é cotação", "theoretical value (Garman-Kohlhagen), not a quote")].filter(Boolean).join(" · "));
      fill(main, err.length ? el("div", { class: "err", role: "alert" }, el("div", {}, err.join(" · ")), el("button", { type: "button", class: "btn sm", onclick: () => void refresh() }, t("Tentar de novo", "Retry"))) : null, el("div", { class: "ovml-scroll" }, tbl), ok.length === legs.length && s ? payoff(ok, s, dp) : null, note);
      v.setExport(() => ({ name: `ovml_${pair}`, header: ["leg", "side", "type", "strike", "expiry", "days", "notional", "spot", "forward", "vol_pct", "vol_source", "premium_quote", "premium_pips", "premium_pct_base", "delta", "gamma_1pct", "vega", "theta", "rho"], rows: priced.map((r, i) => (typeof r === "string" ? [i + 1, legs[i].side > 0 ? "buy" : "sell", legs[i].call ? "call" : "put", legs[i].strike, legs[i].expiry, null, legs[i].notional, s, null, null, r] : [i + 1, r.leg.side > 0 ? "buy" : "sell", r.leg.call ? "call" : "put", r.k, iso(legDate(r.leg)!), r.days, r.n, s, r.f, r.vol, r.volSrc, r.price * r.n, r.pips, r.pctBase, r.delta, r.gamma * r.n, r.vega * r.n, r.theta * r.n, r.rho * r.n])) }));
    }
    /** Profit in quote currency against the spot: at the first expiry, and today. */
    function payoff(rs: Priced[], s: number, dp: number): HTMLElement {
      const W = 700, H = 230, L = 70, R = 12, T = 10, B = 22;
      const { s: svg, add } = svgBox(W, H, { cls: "ovml-plot" });
      const first = Math.min(...rs.map((r) => r.days)), sd = Math.max(...rs.map((r) => (r.vol / 100) * Math.sqrt(r.t)));
      const ks = rs.map((r) => r.k), lo = Math.min(s * Math.exp(-3 * sd), ...ks.map((k) => k * 0.99)), hi = Math.max(s * Math.exp(3 * sd), ...ks.map((k) => k * 1.01));
      const cost = rs.reduce((x, r) => x + r.leg.side * r.price * r.n, 0);
      const xs = Array.from({ length: 121 }, (_, i) => lo + ((hi - lo) * i) / 120);
      const value = (x: number, after: number) => rs.reduce((acc, r) => {
        const left = Math.max(0, r.days - after), tt = left / 365, dfQ = tt ? r.dfQ ** (tt / r.t) : 1, dfB = tt ? r.dfB ** (tt / r.t) : 1;
        return acc + r.leg.side * r.n * garmanKohlhagen({ call: r.leg.call, spot: x, strike: r.k, vol: r.vol / 100, t: tt, dfBase: dfB, dfQuote: dfQ, pip: 1 }).price;
      }, 0) - cost;
      const now = xs.map((x) => value(x, 0)), end = xs.map((x) => value(x, first));
      const ys = [...now, ...end, 0], top = Math.max(...ys), bot = Math.min(...ys), pad = (top - bot || 1) * 0.08;
      const X = (x: number) => L + ((x - lo) / (hi - lo)) * (W - L - R), Y = (y: number) => T + ((top + pad - y) / (top - bot + 2 * pad)) * (H - T - B);
      for (let i = 0; i <= 4; i++) { const y = bot - pad + ((top - bot + 2 * pad) * i) / 4; add("line", { x1: L, x2: W - R, y1: Y(y), y2: Y(y), stroke: "var(--chart-grid)" }); add("text", { x: L - 5, y: Y(y) + 3, "text-anchor": "end", fill: "var(--chart-axis)" }, num(y, Math.abs(top) > 1e4 ? 0 : 2)); }
      for (let i = 0; i <= 4; i++) add("text", { x: X(lo + ((hi - lo) * i) / 4), y: H - 6, "text-anchor": i === 0 ? "start" : i === 4 ? "end" : "middle", fill: "var(--chart-axis)" }, num(lo + ((hi - lo) * i) / 4, dp));
      add("line", { x1: L, x2: W - R, y1: Y(0), y2: Y(0), stroke: "var(--chart-axis)" });
      add("line", { x1: X(s), x2: X(s), y1: T, y2: H - B, stroke: "var(--text-primary)", "stroke-dasharray": "3 3" });
      add("polyline", { points: xs.map((x, i) => `${X(x).toFixed(1)},${Y(end[i]).toFixed(1)}`).join(" "), fill: "none", stroke: "var(--bb-amber-text)", "stroke-width": 1.8 });
      add("polyline", { points: xs.map((x, i) => `${X(x).toFixed(1)},${Y(now[i]).toFixed(1)}`).join(" "), fill: "none", stroke: "var(--bb-cyan)", "stroke-width": 1.5 });
      const be: number[] = [];
      for (let i = 1; i < xs.length; i++) if (end[i - 1] * end[i] < 0) be.push(xs[i - 1] + ((xs[i] - xs[i - 1]) * -end[i - 1]) / (end[i] - end[i - 1]));
      const line = add("line", { y1: T, y2: H - B, stroke: "var(--text-secondary)", visibility: "hidden", "pointer-events": "none" }), read = el("output", { class: "ovml-read" });
      svg.addEventListener("pointermove", (e) => { const m = svg.getScreenCTM(); if (!m) return; const pt = new DOMPoint(e.clientX, e.clientY).matrixTransform(m.inverse()); if (pt.x < L || pt.x > W - R) return; const x = lo + ((pt.x - L) / (W - L - R)) * (hi - lo); line.setAttribute("x1", String(pt.x)); line.setAttribute("x2", String(pt.x)); line.setAttribute("visibility", "visible"); const a = value(x, first), c = value(x, 0); read.textContent = `${num(x, dp)} · ${t("no vencimento", "at expiry")} ${money(a)} · ${t("hoje", "today")} ${money(c)} ${q}`; read.className = `ovml-read ${signClass(a)}`; });
      svg.addEventListener("pointerleave", () => { line.setAttribute("visibility", "hidden"); read.textContent = ""; });
      return el("section", {}, boxHead(null, t(`Resultado em ${q}`, `Profit in ${q}`)), svg as unknown as HTMLElement, el("div", { class: "ovml-key" }, el("span", { style: { color: "var(--bb-amber-text)" } }, `■ ${t("no 1º vencimento", "at the first expiry")}`), el("span", { style: { color: "var(--bb-cyan)" } }, `■ ${t("hoje", "today")}`), be.length ? el("span", {}, `${t("Equilíbrio", "Break-even")}: ${be.map((x) => num(x, dp)).join(" · ")}`) : null, read));
    }
    function rebuild() {
      const s = spot();
      set = null;
      if (s == null) return;
      const want = load<{ fwd?: string }>("pbb.frd", {}).fwd as ReturnType<typeof autoSource> | undefined;
      const k = want === "CIP" || (want && fwds?.sources[want]) ? want : autoSource(fwds, cb, cq), market = k === "CIP" ? null : fwds?.sources[k] ?? null;
      if (market || (cb && cq)) set = buildForwards({ base: b, quote: q, mid: s, cb, cq, today: fromIso(iso(new Date())), cal, market, marketName: market ? k : undefined, extend: true });
    }
    async function refresh() {
      err = []; loading = true;
      const note = (e: unknown) => { if ((e as Error)?.name !== "AbortError") err.push((e as Error).message); return null; };
      const [pd, cv, h, f, vv] = await Promise.all([loadPair(b, q).catch(note), pairCurves(b, q), loadCal(b, q), loadForwards(b, q).catch(() => null), loadVol(b, q).catch(note)]);
      if (v.signal.aborted) return;
      loading = false;
      p = pd; cb = cv.cb; cq = cv.cq; family = cv.family; cal = h.cal; fwds = f; vol = vv;
      if (!src || (src !== "custom" && vol && !vol.sources[src])) src = bestVol(vol) ?? "custom";
      if (src === "custom") custom ||= "10";
      rebuild();
      const typing = main.contains(document.activeElement) && document.activeElement instanceof HTMLInputElement;
      if (!typing) { drawCtl(); paint(); }
      v.status({ source: srcText([p?.source, src !== "custom" ? vol?.sources[src!]?.source : null, cb?.source, cq?.source].filter((x, i, arr): x is string => !!x && arr.indexOf(x) === i).join(" · ")) || "—", event: p?.date, ingested: p?.ingested, base: t("valor teórico, não é cotação", "theoretical value, not a quote"), badge: err.length ? "error" : "manual", badgeText: err.length ? t("erro", "error") : t("modelo", "model") });
    }
    drawCtl();
    fill(main, el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "70%" } })));
    await refresh();
    v.every(60_000, refresh);
  },
});
