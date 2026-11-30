// FXCA — currency conversion, spot or at a forward date, two-way, with the rate of each source beside it (composite of the
// live feeds, one feed, or an official fixing); and the screens FXIP links to: WCR (live matrix of every currency against
// a base) and DMMV (moves of every currency in a base over 1 day to 1 year). Prices: /api/fx/quotes, Yahoo Finance daily
// closes and the ECB / PTAX / Fed / Treasury fixings; forwards as in FRD.
import "./fxca.css";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, signClass, srcText, t } from "../format";
import { actBtn, head, menuAct, numberKeys, pickField, redBar } from "../screen";
import { load, save, settings } from "../state";
import type { View } from "../types";
import { el, fill, toast } from "../ui";
import {
  autoSource, brokenDate, buildForwards, ccy, CCYS, ccyInput, ccyMenu, clock, CIP_NOTE, fromIso, isCcy, iso, loadCal, loadForwards, loadPair, loadQuotes, MARKET, pairCmd, pairCurves, pairFromTails, pairOf, regionOf, suggestedBar,
  parseAmount, tenorDate, typedDate, type FwdSet, type FxQuotes, type PairData,
} from "./frd";
import { openMenu } from "../menus";
import { flag } from "../design/marks";

const KEY = "pbb.fxca";
interface Saved { amount?: string; src?: string; list?: string[] }

register({
  name: "FXCA",
  title: ["Conversão de moedas", "Currency conversion"],
  usage: "FXCA [USDBRL] [valor]",
  tails: [],
  help: [
    "Converte um valor entre duas moedas, à vista ou numa data futura (prazo ou data), nos dois sentidos e com a taxa de cada fonte ao lado: composto das fontes ao vivo, uma fonte, ou um fixing oficial (BCE, PTAX, Fed H.10, Tesouro dos EUA). A tabela de baixo converte o mesmo valor para outras moedas. O termo usa o FRD (futuros, NDF, B3 ou paridade coberta).",
    "Converts an amount between two currencies, spot or at a future date (tenor or date), both ways and with each source's rate beside it: the composite of the live feeds, one feed, or an official fixing (ECB, PTAX, Fed H.10, US Treasury). The table below converts the same amount to other currencies. The forward uses FRD's (futures, NDF, B3 or covered parity).",
  ],
  async render(v: View) {
    const tails = v.ctx.tails.map((x) => x.toUpperCase());
    const st: Saved = load<Saved>(KEY, {});
    const [a, b] = pairFromTails(tails) ?? ["USD", "BRL"];
    let amount = tails.find((x) => /^\d[\d.,]*$/.test(x)) ?? st.amount ?? "1000", src = st.src ?? "AUTO", when = "SP", rate = "";
    let list = (st.list ?? ["EUR", "USD", "GBP", "JPY", "BRL", "CHF", "CNY", "MXN"]).filter(isCcy);
    const keep = () => save(KEY, { amount, src, list } satisfies Saved);
    const go = (x: string, y: string) => { if (x !== y) v.retail([x, y]); else toast(t("Escolha duas moedas diferentes", "Pick two different currencies")); };
    let q: FxQuotes | null = null, p: PairData | null = null, set: FwdSet | null = null, fwdNote = "", err = "";
    const form = el("div", { class: "fxca-form" }), main = el("div", { class: "fxca-main" });
    v.tool.replaceChildren(head(redBar({ acts: [actBtn(1, t("Inverter", "Swap"), () => go(b, a)), actBtn(2, t("Atualizar", "Refresh"), () => void refresh()),
      actBtn(null, t("Carteira", "Portfolio"), () => v.run("BRMFX FX PORT")),
      menuAct(97, t("Exportar", "Export"), () => [{ label: "CSV", run: () => v.exportCsv?.() }, { label: t("Copiar o resultado", "Copy the result"), run: () => void copy() }])], right: [t("Conversão de moedas", "Currency conversion")] })));
    v.body.replaceChildren(el("div", { class: "fxca" }, form, main, suggestedBar([{ fn: "FRD", text: ["Calcular câmbio a termo", "Price FX forwards"], run: () => v.run(`FRD ${pairOf(a, b).join("")}`) }, { fn: "ALLQ", text: ["Todas as cotações do par", "All quotes of the pair"], run: () => v.run(`ALLQ ${a}${b}`) }, { fn: "WCR", text: ["Matriz de moedas", "World currency rates"], run: () => v.run(`WCR ${a}`) }])));
    v.subtitle(`${a}${b}`);
    numberKeys(v, (n) => { const btn = v.tool.querySelector<HTMLButtonElement>(`.fa-bar [data-n="${n}"]`); if (btn && !btn.disabled) { setTimeout(() => btn.click()); return true; } return false; });
    const amt = () => parseAmount(amount);
    const whenDate = (): Date | null => { const x = when.trim().toUpperCase(); if (!x || x === "SP" || !set) return null; const d = typedDate(x, settings.lang === "en" ? "en" : "pt"); return d ?? (/^(\d{1,2}[WMY])$/.test(x) ? tenorDate(x, set.spot, set.today, set.cal) : /^\d{1,4}$/.test(x) ? new Date(set.spot.getFullYear(), set.spot.getMonth(), set.spot.getDate() + Number(x), 12) : null); };
    /** Rate of the chosen source: typed, composite, one row, or the last. */
    const spotRate = (): { r: number; note: string } | null => {
      const typed = Number(rate.replace(",", "."));
      if (rate.trim() && typed > 0) return { r: typed, note: t("taxa digitada", "typed rate") };
      if (src !== "COMP") { const x = q?.rows.find((y) => y.code === (src === "AUTO" ? "BRAPI" : src) && (y.last != null || (y.bid != null && y.ask != null))); if (x) return { r: x.bid != null && x.ask != null ? (x.bid + x.ask) / 2 : x.last!, note: `${x.name} · ${clock(x.time)}` }; }
      if (q?.composite) return { r: (q.composite.bid + q.composite.ask) / 2, note: t(`composto de ${q.composite.n} fontes`, `composite of ${q.composite.n} feeds`) };
      return p ? { r: p.last, note: `${srcText(p.source)} · ${clock(p.date)}` } : null;
    };
    const result = (): { r: number; note: string; fwd: boolean } | null => {
      const s = spotRate(), d = whenDate();
      if (!s) return null;
      if (!d || !set) return { ...s, fwd: false };
      const z = brokenDate(set, d);
      return z ? { r: s.r + z.pts / set.pip, note: `${s.note} · ${t("termo", "forward")} ${date(iso(d))}: ${num(z.pts, 2)} ${t("pontos", "points")} (${fwdNote})`, fwd: true } : null;
    };
    const copy = async () => { const r = result(), x = amt(); if (!r || x == null) return; try { await navigator.clipboard.writeText(`${num(x, 2)} ${a} = ${num(x * r.r, 2)} ${b} @ ${num(r.r, 6)}`); toast(t("Copiado", "Copied")); } catch { toast(t("A área de transferência não está disponível", "The clipboard is not available")); } };
    const inp = (val: string, cls: string, label: string, set0: (x: string) => void, ph = "") => { const i = el("input", { class: `bb-amber-input ${cls}`, value: val, placeholder: ph, inputmode: "decimal", spellcheck: "false", "aria-label": label }) as HTMLInputElement; i.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter") i.blur(); }); i.addEventListener("input", () => { set0(i.value); paint(); }); return i; };
    const out1 = el("div", { class: "fxca-out" }), out2 = el("div", { class: "fxca-out two" }), note = el("div", { class: "fxca-note" });
    function drawForm() {
      const fl = (c: string) => { const f = flag(ccy(c).flag); f.classList.add("fxca-flag"); return f; };
      const pick = (cur: string, f: (c: string) => void): HTMLElement => { const b0: HTMLElement = el("button", { type: "button", class: "fxca-ar", "aria-label": t("Escolher moeda", "Pick a currency"), onclick: () => openMenu(b0, ccyMenu(cur, f), { plain: true }) }, "▾"); return b0; };
      const rows = (q?.rows ?? []).filter((r) => r.kind !== "sdr" && !r.parent && (r.last != null || (r.bid != null && r.ask != null)));
      fill(form,
        el("div", { class: "fxca-row" }, el("span", { class: "fxca-l" }, t("Valor", "Amount")), inp(amount, "fxca-amt", t("Valor", "Amount"), (x) => { amount = x; keep(); }), fl(a), ccyInput(a, (c) => go(c, b), t("De", "From")), pick(a, (c) => go(c, b)), el("button", { type: "button", class: "fxca-sw", title: t("Inverter", "Swap"), "aria-label": t("Inverter", "Swap"), onclick: () => go(b, a) }, "↔"), fl(b), ccyInput(b, (c) => go(a, c), t("Para", "To")), pick(b, (c) => go(a, c))),
        el("div", { class: "fxca-row" }, el("span", { class: "fxca-l" }, t("Data", "Date")), inp(when, "fxca-when", t("SP, prazo (3M), dias ou data", "SP, tenor (3M), days or date"), (x) => { when = x; }, "SP"), ...["SP", "1M", "3M", "6M", "1Y"].map((x) => el("button", { type: "button", class: "btn sm", onclick: () => { when = x; drawForm(); paint(); } }, x)),
          el("span", { class: "fxca-l" }, t("Fonte", "Source")), pickField(src === "AUTO" ? t("Autom?tica", "Automatic") : src === "COMP" ? t("Composto", "Composite") : src, () => [
            { label: t("Autom?tica", "Automatic"), checked: src === "AUTO", run: () => { src = "AUTO"; rate = ""; keep(); drawForm(); paint(); } },
            { label: t("Composto (mediana das fontes)", "Composite (median of the feeds)"), checked: src === "COMP", run: () => { src = "COMP"; rate = ""; keep(); drawForm(); paint(); } }, ...rows.map((r, i) => ({ label: `${r.code}  ${r.name}${r.flag ? ` · ${r.flag}` : ""}`, checked: src === r.code, sep: !i, run: () => { src = r.code; rate = ""; keep(); drawForm(); paint(); } }))], "fxca-src"),
          el("span", { class: "fxca-l" }, t("ou taxa", "or rate")), inp(rate, "fxca-when", t("Taxa própria", "Your own rate"), (x) => { rate = x; })),
        out1, out2, note);
    }
    function paint() {
      const r = result(), x = amt();
      const dp = (c: string) => (ccy(c).pip <= 1 ? 0 : 2);
      fill(out1, r && x != null ? `${num(x, 2)} ${a} = ` : "—", r && x != null ? el("b", {}, `${num(x * r.r, dp(b))} ${b}`) : null);
      fill(out2, r && x != null ? `${num(x, 2)} ${b} = ${num(x / r.r, dp(a))} ${a}  ·  1 ${a} = ${num(r.r, r.r < 1 ? 6 : 5)} ${b}  ·  1 ${b} = ${num(1 / r.r, 1 / r.r < 1 ? 6 : 5)} ${a}` : "");
      if (q?.errors.brapi) note.title = q.errors.brapi;
      fill(note, err ? el("span", { class: "down" }, err) : r ? r.note : whenDate() ? t("A data está fora da curva a termo do par.", "The date is outside the pair's forward curve.") : "…");
      // every source's own answer, then other currencies at the composite
      const rows = (q?.rows ?? []).filter((y) => !y.parent && y.kind !== "sdr" && (y.last != null || (y.bid != null && y.ask != null)));
      const cell = (k: number | null, d: number, cls = "n") => el("td", { class: cls }, k == null ? "—" : num(k, d));
      const tblA = el("table", { class: "grid fxca-tbl" }, el("thead", {}, el("tr", {}, ...[t("Fonte", "Source"), t("Compra", "Bid"), t("Venda", "Ask"), t("Taxa", "Rate"), `${b}`, t("Hora", "Time")].map((h, i) => el("th", { class: i ? "n" : "" }, h)))),
        el("tbody", {}, ...rows.map((y) => { const mid = y.bid != null && y.ask != null ? (y.bid + y.ask) / 2 : y.last!; return el("tr", { class: `fxca-go${src === y.code ? " on" : ""}${y.flag ? " dim" : ""}`, title: y.note ?? srcText(y.source), onclick: () => { src = y.code; rate = ""; keep(); drawForm(); paint(); } }, el("td", {}, `${y.code} · ${y.name}`), cell(y.bid, 5), cell(y.ask, 5), cell(mid, 5), cell(x == null ? null : x * mid, dp(b)), el("td", { class: "n" }, clock(y.time))); })));
      fill(main, el("section", {}, el("div", { class: "sect" }, t("Por fonte (clique para usar)", "By source (click to use)")), tblA), el("section", { class: "fxca-multi" }, el("div", { class: "sect" }, t(`${amount} ${a} em outras moedas (à vista)`, `${amount} ${a} in other currencies (spot)`), el("button", { type: "button", class: "btn sm", onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, CCYS.map((c) => ({ label: `${c.c}  ${t(...c.name)}`, checked: list.includes(c.c), run: () => { list = list.includes(c.c) ? list.filter((z) => z !== c.c) : [...list, c.c]; keep(); void multi(); } })), { plain: true }) }, t("Moedas…", "Currencies…"))), multiBox));
    }
    const multiBox = el("div", {});
    async function multi() {
      const x = amt();
      const rows = await Promise.all(list.filter((c) => c !== a).map(async (c) => { const z = await loadPair(...pairOf(a, c)).catch(() => null); return { c, z, r: z ? (z.base === a ? z.last : 1 / z.last) : null }; }));
      if (v.signal.aborted) return;
      fill(multiBox, el("table", { class: "grid fxca-tbl" }, el("thead", {}, el("tr", {}, el("th", {}, t("Moeda", "Currency")), ...[t("Taxa", "Rate"), t("Valor", "Amount"), t("Var % dia", "Day % chg"), t("Em", "As of")].map((h) => el("th", { class: "n" }, h)))),
        el("tbody", {}, ...rows.map(({ c, z, r }) => { const ch = z?.pct == null ? null : z.base === a ? z.pct : 1 / (1 + z.pct) - 1; return el("tr", { class: "fxca-go", onclick: () => go(a, c) }, el("td", {}, `${c} · ${t(...ccy(c).name)}`), el("td", { class: "n" }, r == null ? "—" : num(r, r < 1 ? 6 : 4)), el("td", { class: "n" }, r == null || x == null ? "—" : num(x * r, ccy(c).pip <= 1 ? 0 : 2)), el("td", { class: `n ${signClass(ch)}` }, ch == null ? "—" : `${ch > 0 ? "+" : ""}${num(ch * 100, 2)}%`), el("td", { class: "n" }, z ? clock(z.date) : "—")); }))));
      v.setExport(() => ({ name: `fxca_${a}${b}`, header: ["from", "to", "rate", "amount", "source", "time"], rows: [...(q?.rows ?? []).filter((y) => !y.parent && y.kind !== "sdr").map((y) => { const m = y.bid != null && y.ask != null ? (y.bid + y.ask) / 2 : y.last; return [a, b, m, m == null || x == null ? null : m * x, y.name, y.time]; }), ...rows.map(({ c, z, r }) => [a, c, r, r == null || x == null ? null : r * x, z?.source, z?.date])] }));
    }
    async function refresh() {
      err = "";
      const [pd, qq] = await Promise.all([loadPair(a, b).catch((e) => { err = (e as Error).message; return null; }), loadQuotes(a, b).catch((e) => { err ||= (e as Error).message; return null; })]);
      if (v.signal.aborted) return;
      p = pd; q = qq;
      if (q && pd) err = "";
      drawForm(); paint(); void multi();
      v.status({ source: srcText([...new Set((q?.rows ?? []).map((r) => r.source))].slice(0, 5).join(" · ") || pd?.source || "—"), event: pd?.date, ingested: q?.fetched_at ?? pd?.ingested, badge: err ? "error" : "fresh", badgeText: err ? t("erro", "error") : t("ao vivo", "live") });
      // the forward curve arrives after the spot
      const [mb, mq] = pairOf(a, b);
      const [cv, f, h] = await Promise.all([pairCurves(a, b), mb === a ? loadForwards(mb, mq).catch(() => null) : Promise.resolve(null), loadCal(a, b)]);
      const s = spotRate();
      if (v.signal.aborted || !s) return;
      const k = autoSource(f, cv.cb, cv.cq), market = k === "CIP" ? null : f?.sources[k] ?? null;
      if (market || (cv.cb && cv.cq)) { set = buildForwards({ base: a, quote: b, mid: s.r, cb: cv.cb, cq: cv.cq, today: fromIso(iso(new Date())), cal: h.cal, market, marketName: k, extend: true }); fwdNote = market ? t(...MARKET[k as "SDR"]) : "CIP"; note.title = CIP_NOTE(cv.family); }
      paint();
    }
    drawForm();
    fill(main, el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "70%" } })));
    await refresh();
    v.every(60_000, refresh, { when: () => !form.contains(document.activeElement) });
  },
});

// ================================================================== WCR and DMMV: every currency against a base

interface Usd { now: number; prev: number | null; time: string | null }
/** Dollars per unit of every currency, now and at the previous close: one batch from Yahoo, the rest from the ECB fixing. */
async function usdAll(signal: AbortSignal): Promise<{ m: Map<string, Usd>; source: string; missing: string[] }> {
  const m = new Map<string, Usd>([["USD", { now: 1, prev: 1, time: null }]]);
  const want = CCYS.map((c) => c.c).filter((c) => c !== "USD");
  const ids = want.map((c) => { const [b, q] = pairOf(c, "USD"); return `${b}${q}=X.YF`; });
  const src = new Set<string>();
  const d = await api(`/api/quotes?${qs({ ids: ids.join(",") })}`, { signal, timeoutMs: 60_000 });
  const by = new Map<string, any>((d?.rows ?? []).map((r: any) => [String(r.id), r]));
  want.forEach((c, i) => { const r = by.get(ids[i]); if (r?.last > 0) { const inv = pairOf(c, "USD")[0] === "USD"; m.set(c, { now: inv ? 1 / r.last : r.last, prev: r.prev ? (inv ? 1 / r.prev : r.prev) : null, time: r.time ?? r.date ?? null }); src.add("Yahoo Finance"); } });
  const rest = want.filter((c) => !m.has(c));
  if (rest.length) {
    const e = await api(`/api/fx/cross?${qs({ source: "ECB", ccys: ["EUR", "USD", ...rest.filter((c) => c !== "EUR" && !["SAR", "AED", "CLP", "COP", "ARS", "TWD"].includes(c))].join(",") })}`, { signal }).catch(() => null);
    const u = e?.ccys.indexOf("USD") ?? -1;
    for (const c of rest) { const i = e?.ccys.indexOf(c) ?? -1, x = i >= 0 && u >= 0 ? e.matrix[i]?.[u] : null; if (x) { m.set(c, { now: x, prev: e.prev_matrix?.[i]?.[u] ?? null, time: e.date }); src.add(String(e.source_label)); } }
  }
  return { m, source: [...src].join(" · "), missing: want.filter((c) => !m.has(c)) };
}
const RN: Record<string, [string, string]> = { G10: ["G10", "G10"], ASIA: ["Ásia", "Asia"], EMEA: ["Europa/África", "Europe/Africa"], LATAM: ["América Latina", "Latin America"], MIDEAST: ["Oriente Médio", "Middle East"] };

register({
  name: "WCR",
  title: ["Taxas de câmbio do mundo", "World currency rates"],
  usage: "WCR [USD|EUR|BRL|…]",
  tails: [],
  help: [
    "Matriz ao vivo: cada moeda das telas de câmbio contra a moeda base escolhida, agrupada por região, com a variação do dia, e a matriz cruzada das principais. Yahoo Finance em lote; o que faltar vem do fixing do BCE. Clique numa célula para abrir o par.",
    "Live matrix: every currency of the FX screens against the base you pick, by region, with the day's change, and the cross matrix of the majors. Yahoo Finance in one batch; what is missing comes from the ECB fixing. Click a cell to open the pair.",
  ],
  async render(v: View) {
    const base = v.ctx.tails.map((x) => x.toUpperCase()).find(isCcy) ?? "USD";
    let invert = false;
    const ctl = el("div", { class: "fxca-row" }), main = el("div", { class: "fxca-wide" });
    v.tool.replaceChildren(head(redBar({ acts: [actBtn(1, t("Inverter a cotação", "Invert the quote"), () => { invert = !invert; draw(); }), actBtn(2, t("Atualizar", "Refresh"), () => void get()), actBtn(97, t("Exportar", "Export"), () => v.exportCsv?.())], right: [t("Câmbio do mundo", "World Currency Rates")] }), ctl));
    v.body.replaceChildren(el("div", { class: "fxca" }, main, suggestedBar([{ fn: "DMMV", text: ["Variações por período", "Moves by period"], run: () => v.run(`DMMV ${base}`) }, { fn: "FXIP", text: ["Portal de câmbio", "FX information portal"], run: () => v.run("FXIP") }, { fn: "FXCA", text: ["Conversão", "Conversion"], run: () => v.run(`FXCA ${base} ${base === "USD" ? "EUR" : "USD"}`) }])));
    v.subtitle(base);
    const b0: HTMLElement = el("button", { type: "button", class: "fxca-ar", "aria-label": t("Escolher", "Pick"), onclick: () => openMenu(b0, ccyMenu(base, (c) => v.retail([c])), { plain: true }) }, "▾");
    fill(ctl, el("span", { class: "fxca-l" }, t("Moeda base", "Base currency")), ccyInput(base, (c) => v.retail([c]), t("Moeda base", "Base currency")), b0);
    numberKeys(v, (n) => { const btn = v.tool.querySelector<HTMLButtonElement>(`.fa-bar [data-n="${n}"]`); if (btn) { setTimeout(() => btn.click()); return true; } return false; });
    let d: Awaited<ReturnType<typeof usdAll>> | null = null;
    const MAJ = [...new Set([base, "USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "BRL", "CNY"])].slice(0, 9);
    function draw() {
      if (!d) return;
      const m = d.m, bu = m.get(base);
      if (!bu) return fill(main, el("div", { class: "empty" }, t(`Sem cotação de ${base}`, `No price for ${base}`)));
      const val = (c: string) => { const x = m.get(c); if (!x) return null; const r = x.now / bu.now, p = x.prev && bu.prev ? x.prev / bu.prev : null; return { r: invert ? r : 1 / r, chg: p ? r / p - 1 : null, time: x.time }; };
      const groups = Object.keys(RN).map((g) => ({ g, list: CCYS.map((c) => c.c).filter((c) => regionOf(c) === g && c !== base) }));
      const fmt = (x: number) => num(x, x < 0.01 ? 6 : x < 20 ? 4 : 2);
      const at = (i: string, j: string) => { const x = m.get(i), y = m.get(j); return x && y && i !== j ? x.now / y.now : null; };
      fill(main, el("div", { class: "fxca-groups" }, ...groups.map(({ g, list }) => el("section", {}, el("div", { class: "sect" }, t(...RN[g])), el("table", { class: "grid fxca-tbl" }, el("thead", {}, el("tr", {}, el("th", {}, t("Moeda", "Currency")), el("th", { class: "n" }, invert ? `${base}/1` : `1 ${base}`), el("th", { class: "n" }, t("Var % da moeda", "Ccy % chg")), el("th", { class: "n" }, t("Em", "As of")))),
        el("tbody", {}, ...list.map((c) => { const x = val(c); const [p, q] = pairOf(c, base); return el("tr", { class: "fxca-go", title: `${p}${q}`, onclick: () => v.run(`${pairCmd(p, q)} CHART 6M`) }, el("td", {}, (() => { const f = flag(ccy(c).flag); f.classList.add("fxca-flag"); return f; })(), ` ${c} · ${t(...ccy(c).name)}`), el("td", { class: "n am" }, x ? fmt(x.r) : "—"), el("td", { class: `n ${signClass(x?.chg)}` }, x?.chg == null ? "—" : `${x.chg > 0 ? "+" : ""}${num(x.chg * 100, 2)}`), el("td", { class: "n" }, x?.time ? clock(x.time) : "—")); })))))),
        el("div", { class: "sect" }, t("Cruzadas (linha = 1 unidade, coluna = cotada)", "Crosses (row = 1 unit, column = quote)")), el("div", { class: "fxca-x" }, el("table", { class: "grid fxca-tbl" }, el("thead", {}, el("tr", {}, el("th", {}), ...MAJ.map((c) => el("th", { class: "n" }, c)))), el("tbody", {}, ...MAJ.map((i) => el("tr", {}, el("td", { class: "am" }, i), ...MAJ.map((j) => { const x = at(i, j); return el("td", { class: `n${x == null ? "" : " fxca-go am"}`, title: x == null ? undefined : pairOf(i, j).join(""), onclick: x == null ? undefined : () => v.run(`FRD ${pairOf(i, j).join("")}`) }, x == null ? "—" : fmt(x)); })))))),
        d.missing.length ? el("div", { class: "fxca-note" }, t(`Sem cotação nas fontes: ${d.missing.join(", ")}`, `No price in the sources: ${d.missing.join(", ")}`)) : null);
      v.setExport(() => ({ name: `wcr_${base}`, header: ["ccy", "rate", "chg_pct", "time"], rows: groups.flatMap(({ list }) => list.map((c) => { const x = val(c); return [c, x?.r ?? null, x?.chg ?? null, x?.time ?? null]; })) }));
      v.status({ source: d.source, ingested: new Date().toISOString(), base: t("variação da moeda contra a base", "the currency's move against the base"), badge: "fresh", badgeText: t("atraso de minutos", "minutes delay") });
    }
    async function get() {
      try { d = await usdAll(v.signal); if (!v.signal.aborted) draw(); } catch (e) {
        if ((e as Error)?.name === "AbortError" || v.signal.aborted) return;
        if (!d) fill(main, el("div", { class: "err", role: "alert" }, el("div", {}, (e as Error).message), el("button", { type: "button", class: "btn sm", onclick: () => void get() }, t("Tentar de novo", "Retry"))));
        v.status({ badge: "error", badgeText: t("erro", "error") });
      }
    }
    fill(main, el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "70%" } })));
    await get();
    v.every(60_000, get);
  },
});

register({
  name: "DMMV",
  title: ["Variações de câmbio numa moeda", "FX moves in a currency"],
  usage: "DMMV [USD|EUR|BRL|…]",
  tails: [],
  help: [
    "Variação de cada moeda contra a base escolhida em 1 dia, 1 semana, 1 mês, 3 meses, no ano e em 12 meses, ordenada pelo período que você clicar, com barras. Preços ao vivo e fechamentos diários do Yahoo Finance.",
    "Move of every currency against the base you pick over 1 day, 1 week, 1 month, 3 months, year to date and 12 months, sorted by the period you click, with bars. Live prices and daily closes from Yahoo Finance.",
  ],
  async render(v: View) {
    const base = v.ctx.tails.map((x) => x.toUpperCase()).find(isCcy) ?? "USD";
    const PER: [string, (d: Date) => Date | null][] = [["1D", () => null], ["1W", (d) => new Date(d.getTime() - 7 * 864e5)], ["1M", (d) => new Date(d.getFullYear(), d.getMonth() - 1, d.getDate())], ["3M", (d) => new Date(d.getFullYear(), d.getMonth() - 3, d.getDate())], ["YTD", (d) => new Date(d.getFullYear() - 1, 11, 31)], ["1Y", (d) => new Date(d.getFullYear() - 1, d.getMonth(), d.getDate())]];
    let by = 0, desc = true, region = "ALL";
    const ctl = el("div", { class: "fxca-row" }), main = el("div", { class: "fxca-wide" });
    v.tool.replaceChildren(head(redBar({ acts: [actBtn(2, t("Atualizar", "Refresh"), () => void get()), actBtn(97, t("Exportar", "Export"), () => v.exportCsv?.())], right: [t("Variações de câmbio", "FX Movers")] }), ctl));
    v.body.replaceChildren(el("div", { class: "fxca" }, main, suggestedBar([{ fn: "WCR", text: ["Taxas do mundo", "World currency rates"], run: () => v.run(`WCR ${base}`) }, { fn: "FXIP", text: ["Portal de câmbio", "FX information portal"], run: () => v.run("FXIP") }])));
    v.subtitle(base);
    numberKeys(v, (n) => { const btn = v.tool.querySelector<HTMLButtonElement>(`.fa-bar [data-n="${n}"]`); if (btn) { setTimeout(() => btn.click()); return true; } if (n >= 11 && n < 11 + PER.length) { by = n - 11; draw(); return true; } return false; });
    const rows = new Map<string, (number | null)[]>(), errs: string[] = [];
    let newest = "";
    const controls = () => { const b0: HTMLElement = el("button", { type: "button", class: "fxca-ar", "aria-label": t("Escolher", "Pick"), onclick: () => openMenu(b0, ccyMenu(base, (c) => v.retail([c])), { plain: true }) }, "▾");
      fill(ctl, el("span", { class: "fxca-l" }, t("Moeda base", "Base currency")), ccyInput(base, (c) => v.retail([c]), t("Moeda base", "Base currency")), b0, el("span", { class: "fxca-l" }, t("Região", "Region")), pickField(region === "ALL" ? t("Todas", "All") : t(...RN[region]), () => [{ label: t("Todas", "All"), checked: region === "ALL", run: () => { region = "ALL"; controls(); draw(); } }, ...Object.keys(RN).map((g) => ({ label: t(...RN[g]), checked: region === g, run: () => { region = g; controls(); draw(); } }))])); };
    function draw() {
      const list = [...rows].filter(([c]) => region === "ALL" || regionOf(c) === region).sort((x, y) => ((y[1][by] ?? -9) - (x[1][by] ?? -9)) * (desc ? 1 : -1));
      const top = Math.max(1e-9, ...list.map(([, r]) => Math.abs(r[by] ?? 0)));
      fill(main, el("table", { class: "grid fxca-tbl" }, el("thead", {}, el("tr", {}, el("th", {}), el("th", {}, t("Moeda", "Currency")), ...PER.map(([p], i) => el("th", { class: `n sortable`, "aria-sort": i === by ? (desc ? "descending" : "ascending") : "none", title: `${11 + i} <GO>`, onclick: () => { if (by === i) desc = !desc; else { by = i; desc = true; } draw(); } }, `${p}${i === by ? (desc ? " ▾" : " ▴") : ""}`)), el("th", {}, PER[by][0]))),
        el("tbody", {}, ...list.map(([c, r], i) => { const [p, q] = pairOf(c, base), x = r[by]; return el("tr", { class: "fxca-go", title: `${p}${q}`, onclick: () => v.run(`${pairCmd(p, q)} CHART 1Y`) }, el("td", { class: "rn" }, `${i + 1})`), el("td", {}, (() => { const f = flag(ccy(c).flag); f.classList.add("fxca-flag"); return f; })(), ` ${c} · ${t(...ccy(c).name)}`), ...r.map((z) => el("td", { class: `n ${signClass(z)}` }, z == null ? "—" : `${z > 0 ? "+" : ""}${num(z * 100, 2)}`)), el("td", { class: "fxca-bar" }, x == null ? null : el("i", { class: x >= 0 ? "up" : "down", style: { width: `${Math.max(1, (Math.abs(x) / top) * 100).toFixed(1)}%` } }))); }))),
        rows.size < CCYS.length - 1 && !errs.length ? el("div", { class: "fxca-note" }, t(`carregando… ${rows.size}/${CCYS.length - 1}`, `loading… ${rows.size}/${CCYS.length - 1}`)) : null, errs.length ? el("div", { class: "fxca-note" }, t(`Sem histórico: ${errs.join(", ")}`, `No history: ${errs.join(", ")}`)) : null);
      v.setExport(() => ({ name: `dmmv_${base}`, header: ["ccy", ...PER.map(([p]) => p)], rows: list.map(([c, r]) => [c, ...r]) }));
      v.status({ source: "Yahoo Finance", event: newest || null, base: t(`variação da moeda contra ${base}, %`, `the currency's move against ${base}, %`), badge: "fresh", badgeText: t("atual", "fresh") });
    }
    async function get() {
      rows.clear(); errs.length = 0;
      const queue = CCYS.map((c) => c.c).filter((c) => c !== base);
      const at = (p: PairData, d: string) => { for (let i = p.bars.length - 1; i >= 0; i--) if (p.bars[i].date <= d) return p.bars[i].close; return null; };
      await Promise.all([0, 1, 2, 3].map(async () => {
        while (queue.length && !v.signal.aborted) {
          const c = queue.shift()!, [b, q] = pairOf(c, base);
          try {
            const p = await loadPair(b, q);
            if (!p.bars.length) { errs.push(c); continue; }
            const sign = (was: number | null) => (was ? (b === c ? p.last / was - 1 : was / p.last - 1) : null);
            if (p.date && p.date > newest) newest = p.date;
            rows.set(c, PER.map(([k, f]) => { const d = f(new Date()); return k === "1D" ? sign(p.prev) : d ? sign(at(p, iso(d))) : null; }));
          } catch (e) { if ((e as Error)?.name === "AbortError") return; errs.push(c); }
          if (!v.signal.aborted) draw();
        }
      }));
    }
    controls();
    fill(main, el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "70%" } })));
    await get();
  },
});
