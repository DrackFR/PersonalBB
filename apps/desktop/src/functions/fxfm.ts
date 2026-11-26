// FXFM — FX rate forecast model (references #52 and #53): 96) Overview (price range and probability by date, with the
// distribution and the published forecasts beside it) and 97) Probability Calculator (one editable scenario per line).
//
// The distribution comes from real volatility: implied from the FX options reported to the DTCC repository (with the
// smile of the day where enough strikes traded), from the currency ETF's options (a proxy), the pair's own history, an
// EWMA model or a number typed by hand — the source is always named. The centre is the forward of /api/fxfm (covered
// parity on traded curves, or NDF trades). Without a smile the shape is lognormal and the screen says so. The maths is
// fxcore.ts (tested).
import "./fxfm.css";
import { api, qs } from "../api";
import { register } from "../command";
import { flag } from "../design/marks";
import { bilingual, date, num, pct, srcText, t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { actBtn, menuAct, numberKeys, pickField, redBar } from "../screen";
import { load, save, settings } from "../state";
import type { ExportData, View } from "../types";
import { el, fill, toast } from "../ui";
import {
  ccy, CCYS, daysBetween, fromIso, horizonRows, isCcy, iso, knotForward, loadCal, nearestSmile, pairCmd, pairFromTails, pairOf, pairScale, pctLevel, probAbove, scenarioProbability, suggestedBar, tenorDate, termVol,
  typedDate, spotDate, VOLSRC, type Cal, type Dist, type FxVol, type Scenario, type VolKey,
} from "./frd";
import { svgBox } from "./macrokit";

interface Payload {
  pair: string; asof: string; spot: number; spot_date: string; spot_source: string; first_date: string; forward: { knots: [number, number, string][]; family: string | null; sources: string[]; asof: string | null };
  vol: FxVol; horizons: { key: string; label: string; end: string }[]; contributors: { id: string; name: string; kind: string; date: string | null; values: (number | null)[]; stale: boolean }[];
  extremes: [string, number, number][]; errors: Record<string, string>; fetched_at: string;
}
type Src = VolKey | "custom";
const SRCS: Src[] = ["sdr", "etf", "real", "ewma", "custom"];
const srcName = (s: Src) => (s === "custom" ? t("Personalizada", "Custom") : t(...VOLSRC[s]));
const VIEW_KEY = "pbb.fxfm", ROWS_KEY = "pbb.fxfm.rows";
interface SavedView { pair?: string; source?: Src; custom?: number; range?: number; pctRange?: number; calc?: boolean; show?: { implied: boolean; analysts: boolean; spot: boolean; forward: boolean } }
interface Line { pair: string; source: Src; scenario: Scenario; pct: string; l1: string; l2: string; start: string; end: string }
const SCEN: Record<Scenario, [string, string]> = { touch: ["Tocar", "Touch"], between: ["Entre", "Between"], above: ["Acima", "Above"], below: ["Abaixo", "Below"], gain: ["Ganho", "Gain"], loss: ["Perda", "Loss"] };
const ON: ReadonlySet<Scenario> = new Set<Scenario>(["between", "above", "below"]);
const PER_PAGE = 16, PAGES = 3;
const ENDS = ["1W", "1M", "2M", "3M", "6M", "9M", "1Y", "2Y"];

const memo = new Map<string, { at: number; p: Promise<Payload> }>();
function getPair(pair: string, asof: string | null, analysts: boolean): Promise<Payload> {
  const key = `${pair}|${asof ?? ""}|${analysts}`, hit = memo.get(key);
  if (hit && Date.now() - hit.at < 180_000) return hit.p;
  const p: Promise<Payload> = api(`/api/fxfm/${pair}?${qs({ asof: asof ?? undefined, analysts: analysts ? undefined : "0" })}`, { timeoutMs: 90_000 });
  p.catch(() => memo.delete(key));
  memo.set(key, { at: Date.now(), p });
  if (memo.size > 60) memo.delete(memo.keys().next().value!);
  return p;
}
/** The distribution of a payload at `days`: forward, volatility of the source, smile of the nearest maturity. */
function distAt(d: Payload, src: Src, custom: number, days: number): { dist: Dist; fsrc: string; smileOf: string | null } | null {
  const f = knotForward(d.forward.knots, d.spot, days) ?? (days === 0 ? { f: d.spot, src: "" } : null);
  const rows = src === "custom" ? null : d.vol.sources[src]?.rows.filter((r) => !r.intraday) ?? null;
  const vol = src === "custom" ? custom : rows ? termVol(rows, Math.max(1, days)) : null;
  if (!f || vol == null || !(vol > 0)) return null;
  const sm = src === "sdr" || src === "etf" ? nearestSmile(rows!, days) : null;
  return { dist: { f: f.f, vol: vol / 100, t: days / 365, smile: sm?.smile ?? null }, fsrc: f.src, smileOf: sm?.tenor ?? null };
}
const bestSrc = (d: Payload | null): Src => (["sdr", "etf", "real", "ewma"] as VolKey[]).find((k) => (d?.vol.sources[k]?.rows.length ?? 0) > 0) ?? "custom";

register({
  name: "FXFM",
  title: ["Modelo de previsão cambial", "FX Rate Forecast Model"],
  usage: "FXFM [EURUSD] [CALC] [AAAA-MM-DD]",
  tails: ["CALC"],
  help: [
    "Distribuição de probabilidade de um par por data (1 semana a 2 anos, fins de trimestre e de ano e uma data à escolha): faixa de preço de 1, 2 ou 3 desvios (ou um % seu) e a probabilidade implícita. Volatilidade: implícita das opções de câmbio reportadas ao DTCC (com o sorriso do dia quando há negócios suficientes), opções do ETF da moeda (proxy), histórica do par, EWMA (modelo) ou a que você digitar; o centro é o termo. O histograma mostra também as previsões publicadas (FXFC). Calculadora: uma linha por cenário (tocar, entre, acima, abaixo, ganho, perda), com par, fonte, início e fim; as linhas ficam salvas. Tocar, ganho e perda: preço atingido em algum momento do período; um início passado confere antes as máximas e mínimas reais.",
    "Probability distribution of a pair by date (1 week to 2 years, quarter- and year-ends and a date of your own): price range of 1, 2 or 3 standard deviations (or your %) and the implied probability. Volatility: implied from the FX options reported to DTCC (with the day's smile when enough trades exist), the currency ETF's options (proxy), the pair's history, EWMA (model) or a number you type; the centre is the forward. The histogram also shows the published forecasts (FXFC). Calculator: one line per scenario (touch, between, above, below, gain, loss) with pair, source, start and end; lines are saved. Touch, gain and loss: the price reached at some moment of the period; a past start first checks the real highs and lows.",
  ],
  render(v) { renderModel(v); },
});

function renderModel(v: View) {
  const tails = v.ctx.tails.map((x) => x.toUpperCase());
  const today = iso(new Date());
  const st: SavedView = load<SavedView>(VIEW_KEY, {});
  const raw = pairFromTails([...tails, ...(v.ctx.security ? [v.ctx.security] : [])]);
  const pair = raw ? pairOf(...raw).join("") : st.pair ?? "EURUSD";
  const calc = tails.includes("CALC") || (!raw && !!st.calc);
  const asof = tails.find((x) => /^\d{4}-\d{2}-\d{2}$/.test(x) && x < today) ?? today;
  const asofArg = asof === today ? null : asof;
  let source: Src | null = st.source ?? null, custom = st.custom ?? 10, range = st.range ?? 1, pctRange = st.pctRange ?? 2, ownDate = "";
  const show = { implied: true, analysts: true, spot: true, forward: true, ...st.show };
  let sel = 0, track = false, zoom = false;
  let data: Payload | null = null, cal: Cal = null;
  let activeExport: ExportData = { name: "fxfm", header: [], rows: [] };
  const go = (o: { pair?: string; calc?: boolean; asof?: string }) => v.retail([o.pair ?? pair, ...((o.calc ?? calc) ? ["CALC"] : []), ...((o.asof ?? asof) !== today ? [o.asof ?? asof] : [])]);
  v.subtitle(pair);

  // ---- bar, tabs
  const barBox = el("div", {}), filters = el("div", { class: "fxfm-filters" }), content = el("div", { class: "fxfm-content" });
  const dialog = el("dialog", { class: "fxfm-dialog" }) as HTMLDialogElement;
  const showDialog = (title: string, body: HTMLElement) => { fill(dialog, el("header", {}, el("strong", {}, title), el("button", { type: "button", class: "btn sm ghost", onclick: () => dialog.close() }, t("Fechar", "Close"))), body); if (!dialog.open) dialog.showModal(); };
  v.onDispose(() => { if (dialog.open) dialog.close(); });
  const recalc = () => { for (const k of [...memo.keys()]) if (k.startsWith(`${pair}|`) || calc) memo.delete(k); void (calc ? calculator() : overview()); };
  const makeDefault = () => { save(VIEW_KEY, { pair, source: source ?? undefined, custom, range, pctRange, calc, show } satisfies SavedView); toast(t("Visão padrão salva", "Default view saved")); };
  const restoreDefault = () => { save(VIEW_KEY, {}); go({ pair: "EURUSD", calc: false, asof: today }); };
  const method = () => showDialog(t("Método", "Methodology"), el("div", { class: "fxfm-method" }, ...([
    ["Centro da distribuição", "Centre of the distribution", "O termo da data: paridade coberta na mesma família de curvas para as duas moedas (swaps negociados com a base cambial, quando há), ou NDFs do dia para moedas não entregáveis. O termo não é uma previsão.", "The date's forward: covered parity on the same family of curves for both currencies (traded swaps with the currency basis when there are any), or the day's NDFs for non-deliverable currencies. The forward is not a forecast."],
    ["Implícita — opções (DTCC)", "Implied — options (DTCC)", "Prêmio e strike das opções simples reportadas, invertidos por Garman-Kohlhagen com o spot da hora do negócio; ATM = mediana ponderada dos strikes perto do termo; sorriso quadrático quando há 5 ou mais negócios com strikes dos dois lados. Entre vencimentos a variância total é interpolada.", "Premium and strike of the reported vanilla options, inverted with Garman-Kohlhagen on the spot of the trade's time; ATM = weighted median of the strikes near the forward; quadratic smile with five or more trades and strikes on both sides. Total variance is interpolated between maturities."],
    ["Faixa e probabilidade", "Range and probability", "A faixa é termo × exp(± n σ √T). A probabilidade é a da distribuição: com sorriso, a densidade implícita (Breeden-Litzenberger); sem sorriso, lognormal (68,3%, 95,4%, 99,7%).", "The range is forward × exp(± n σ √T). The probability is the distribution's: with a smile, the implied density (Breeden-Litzenberger); without one, lognormal (68.3%, 95.4%, 99.7%)."],
    ["Tocar, ganho, perda", "Touch, gain, loss", "Primeira passagem de um movimento browniano com a deriva do termo e a volatilidade do prazo; com início futuro, média sobre o preço provável do início.", "First passage of a Brownian motion with the forward's drift and the maturity's volatility; with a future start, averaged over the likely price at the start."],
  ] as [string, string, string, string][]).map(([p, e, a, b]) => el("div", {}, el("strong", {}, t(p, e)), el("p", {}, t(a, b))))));
  const refItems = (): MenuItem[] => [
    { label: t("Método", "Methodology"), run: method },
    { label: t("Fontes deste par", "Sources of this pair"), run: () => showDialog(t(`Fontes de ${pair}`, `Sources of ${pair}`), sourcesBody()), disabled: !data },
    { label: t("Contribuidores (FXFC)", "Contributors (FXFC)"), run: () => v.run(`FXFC ${pair}`), sep: true }, { label: t("Câmbio a termo (FRD)", "Forwards (FRD)"), run: () => v.run(`FRD ${pair}`) }, { label: t("Cotações e volatilidades (ALLQ)", "Quotes and volatilities (ALLQ)"), run: () => v.run(`ALLQ ${pair}`) },
    { label: t("Volatilidade do par (GARCH)", "The pair's volatility (GARCH)"), run: () => v.run(`${pairCmd(pair.slice(0, 3), pair.slice(3))} GARCH`) }, { label: t("Opção de câmbio (OVML)", "FX option (OVML)"), run: () => v.run(`OVML ${pair}`) },
    { label: calc ? t("91) Restaurar cenários padrão", "91) Restore default scenarios") : t("90) Tornar esta a minha visão padrão", "90) Make this my default view"), sep: true, run: () => (calc ? restoreRows() : makeDefault()) },
    { label: calc ? t("92) Limpar tudo", "92) Clear all") : t("91) Restaurar a visão padrão", "91) Restore default view"), run: () => (calc ? clearRows() : restoreDefault()) },
    { label: t("Exportar (CSV)", "Export (CSV)"), sep: true, run: () => v.exportCsv?.() }];
  const sourcesBody = () => el("div", { class: "fxfm-method" },
    el("p", {}, `${t("Spot", "Spot")}: ${srcText(data!.spot_source)} · ${date(data!.spot_date)}`), el("p", {}, `${t("Termo", "Forward")}: ${data!.forward.sources.map((x) => srcText(x)).join(" + ") || "—"} · ${date(data!.forward.asof)} · ${data!.forward.family ?? ""}`),
    ...(["sdr", "etf", "real", "ewma"] as VolKey[]).map((k) => { const s = data!.vol.sources[k]; return el("p", {}, `${t(...VOLSRC[k])}: ${s ? `${srcText(s.source)}${s.symbol ? ` ${s.symbol}` : ""} · ${date(s.date)} · ${s.rows.map((r) => `${r.tenor} ${num(r.atm, 2)}${r.n ? ` (n ${r.n})` : ""}`).join(", ")}` : t("sem dados para este par", "no data for this pair")}`); }),
    ...Object.entries(data!.errors).map(([k, x]) => el("p", { class: "down" }, `${k}: ${bilingual(x)}`)));
  let pageNo = 0;
  const drawBar = () => fill(barBox, redBar({ acts: [actBtn(98, t("Recalcular", "Recalculate"), recalc, { title: t("Busca de novo os dados de mercado", "Reloads the market data") }), menuAct(99, t("Referências", "References"), refItems)],
    right: [calc ? t(`Página ${pageNo + 1}/${PAGES}`, `Page ${pageNo + 1}/${PAGES}`) : null, t("Modelo de previsão cambial", "FX Rate Forecast Model")] }),
    el("div", { class: "bb-folder-tabs" }, ...([[96, "Visão geral", "Overview", !calc, () => go({ calc: false })], [97, "Calculadora de probabilidade", "Probability Calculator", calc, () => go({ calc: true })]] as [number, string, string, boolean, () => void][]).map(([n, p, e, on, run]) =>
      el("button", { type: "button", class: on ? "on" : "", "aria-current": on ? "page" : undefined, title: `${n} <GO>`, onclick: run }, el("span", { class: "n" }, `${n})`), t(p, e)))));
  v.tool.replaceChildren(el("div", { class: "fxfm-controls" }, barBox, filters));
  v.body.replaceChildren(el("div", { class: "fxfm-workspace" }, content,
    suggestedBar([{ fn: "OVML", text: ["Precificar opções de câmbio", "Price multi-leg currency options"], run: () => v.run(`OVML ${pair}`) }, { fn: "MKTP", text: ["Distribuição de preços do par", "Visualize distribution of price"], run: () => v.run(`${pairCmd(pair.slice(0, 3), pair.slice(3))} VCON`) },
      { fn: "FXFC", text: ["Previsões publicadas", "Published forecasts"], run: () => v.run(`FXFC ${pair}`) }, { fn: "FRD", text: ["Câmbio a termo", "FX forwards"], run: () => v.run(`FRD ${pair}`) }]), dialog));
  v.setExport(() => activeExport);
  const rowKeys = new Map<number, () => void>();
  numberKeys(v, (n) => {
    if (n === 96 || n === 97) { go({ calc: n === 97 }); return true; }
    if (n === 98) { recalc(); return true; }
    if (n === 90 && !calc) { makeDefault(); return true; }
    if (n === 91) { if (calc) restoreRows(); else restoreDefault(); return true; }
    if (n === 92 && calc) { clearRows(); return true; }
    if (n === 99) { setTimeout(() => v.tool.querySelector<HTMLElement>('.fa-bar [data-n="99"]')?.click()); return true; }
    const k = rowKeys.get(n);
    if (k) { k(); return true; }
    return false;
  });
  const asofIn = (min?: string) => {
    const i = el("input", { type: "date", class: "bb-amber-input fxfm-date", min, max: today, value: asof, "aria-label": t("Data-base", "As of") }) as HTMLInputElement;
    i.addEventListener("keydown", (e) => e.stopPropagation());
    i.addEventListener("change", () => { if (i.value && i.checkValidity()) go({ asof: i.value }); });
    return i;
  };
  const pairInput = (value: string, set: (p: string) => void, label: string, cls = "fxfm-pair") => {
    const i = el("input", { class: `bb-amber-input ${cls}`, value, maxlength: "6", spellcheck: "false", "aria-label": label, placeholder: "" }) as HTMLInputElement;
    const commit = () => {
      const x = i.value.trim().toUpperCase();
      if (x === value) { i.value = value; return; }
      if (!x) { set(""); return; }
      const p = pairFromTails([x]);
      if (!p || !isCcy(p[0]) || (x.length !== 6 && x.length !== 3)) { i.classList.add("bad"); toast(t(`Par desconhecido: ${x}`, `Unknown pair: ${x}`)); return; }
      set(pairOf(...p).join(""));
    };
    i.addEventListener("focus", () => i.select());
    i.addEventListener("input", () => { i.value = i.value.toUpperCase(); i.classList.remove("bad"); });
    i.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter") { e.preventDefault(); commit(); } else if (e.key === "Escape") { i.value = value; i.blur(); } });
    i.addEventListener("change", commit);
    return i;
  };
  const dpOf = (p: string, x: number) => pairScale(p.slice(3), x).dp;
  const px = (x: number | null | undefined) => (x == null ? "—" : num(x, dpOf(pair, data?.spot ?? x)));
  const fail = (e: unknown) => {
    if ((e as Error)?.name === "AbortError" || v.signal.aborted) return;
    fill(content, el("div", { class: "err", role: "alert" }, el("strong", {}, t(`Sem dados para ${pair}`, `No data for ${pair}`)), el("div", {}, (e as Error).message), el("button", { type: "button", class: "btn sm", onclick: recalc }, t("Tentar de novo", "Retry"))));
    v.status({ badge: "error", badgeText: t("erro", "error") });
  };
  const skeleton = () => fill(content, el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "80%" } }), el("div", { style: { width: "60%" } })));

  // ------------------------------------------------------------------ 96) overview
  interface Row { label: string; date: Date; days: number; low: number; high: number; prob: number; d: NonNullable<ReturnType<typeof distAt>> }
  async function overview() {
    drawBar();
    skeleton();
    drawFilters();
    try {
      const [d, h] = await Promise.all([getPair(pair, asofArg, true), loadCal(pair.slice(0, 3), pair.slice(3))]);
      if (v.signal.aborted) return;
      data = d; cal = h.cal;
      if (!source || (source !== "custom" && !d.vol.sources[source])) source = bestSrc(d);
      draw();
    } catch (e) { fail(e); }
  }
  function rows(): Row[] {
    const d = data!, base = fromIso(asof);
    const sp = spotDate(pair.slice(0, 3), pair.slice(3), base, cal);
    const list = horizonRows(base, cal, sp).map((x) => ({ label: x.label, date: x.date }));
    const own = ownDate ? fromIso(ownDate) : null;
    if (own) list.push({ label: "", date: own });
    return list.flatMap(({ label, date: dt }) => {
      const days = daysBetween(base, dt);
      const z = days > 0 ? distAt(d, source!, custom, days) : null;
      if (!z) return [];
      const s = z.dist.vol * Math.sqrt(z.dist.t);
      const [low, high] = range ? [z.dist.f * Math.exp(-range * s), z.dist.f * Math.exp(range * s)] : [z.dist.f * (1 - pctRange / 100), z.dist.f * (1 + pctRange / 100)];
      return [{ label, date: dt, days, low, high, prob: Math.max(0, probAbove(z.dist, low) - probAbove(z.dist, high)), d: z }];
    });
  }
  const RANGE = (r: number) => (r ? t(`${r} desvio${r > 1 ? "s" : ""}-padrão`, `${r} Standard Deviation${r > 1 ? "s" : ""}`) : t(`± ${num(pctRange, 1)}% do termo`, `± ${num(pctRange, 1)}% of the forward`));
  function drawFilters() {
    const num0 = (val: number, set: (x: number) => void, label: string) => { const i = el("input", { type: "number", class: "bb-amber-input fxfm-num", min: "0.01", max: "250", step: "any", value: String(val), "aria-label": label }) as HTMLInputElement; i.addEventListener("keydown", (e) => e.stopPropagation()); i.addEventListener("change", () => { const x = Number(i.value); if (i.checkValidity() && x > 0) { set(x); draw(); } }); return i; };
    const fl = flag(ccy(pair.startsWith("USD") ? pair.slice(3) : pair.slice(0, 3)).flag); fl.classList.add("fxfm-flag");
    const pickPair: HTMLElement = el("button", { type: "button", class: "fxfm-ar", title: t("Escolher o par", "Pick the pair"), "aria-label": t("Escolher o par", "Pick the pair"), onclick: () => openMenu(pickPair, CCYS.filter((c) => c.c !== "USD").map((c) => { const p = pairOf(c.c, "USD").join(""); return { label: `${p}  ${t(...c.name)}`, checked: p === pair, run: () => go({ pair: p }) }; }), { plain: true }) }, "▾");
    fill(filters, el("div", { class: "fxfm-col" },
      el("div", { class: "fxfm-row" }, pairInput(pair, (p) => p && go({ pair: p }), t("Par", "Pair")), fl, pickPair, el("span", { class: "fxfm-l" }, t("em", "as of")), asofIn(data?.first_date)),
      el("div", { class: "fxfm-row" }, el("span", { class: "fxfm-l w" }, t("Fonte", "Source")), pickField(source ? srcName(source) : "…", () => SRCS.map((k) => ({ label: `${srcName(k)}${k !== "custom" && data && !data.vol.sources[k] ? t(" · sem dados", " · no data") : ""}`, checked: source === k, disabled: k !== "custom" && !data?.vol.sources[k], run: () => { source = k; drawFilters(); draw(); } })), "fxfm-src"),
        source === "custom" ? num0(custom, (x) => { custom = x; }, t("Volatilidade anual (%)", "Annual volatility (%)")) : null),
      el("div", { class: "fxfm-row" }, el("span", { class: "fxfm-l w" }, t("Faixa", "Range")), pickField(RANGE(range), () => [1, 2, 3, 0].map((k) => ({ label: RANGE(k), checked: range === k, run: () => { range = k; drawFilters(); draw(); } })), "fxfm-src"), range ? null : num0(pctRange, (x) => { pctRange = x; drawFilters(); }, t("Faixa (%)", "Range (%)")))));
  }
  let lastW = 0;
  const ro = new ResizeObserver(() => { if (!calc && data && Math.abs(content.clientWidth - lastW) > 40) requestAnimationFrame(() => draw()); });
  ro.observe(content);
  v.onDispose(() => ro.disconnect());
  function draw() {
    if (!data || calc) return;
    drawFilters();
    const list = rows();
    rowKeys.clear();
    sel = Math.min(sel, Math.max(0, list.length - 1));
    list.forEach((_, i) => rowKeys.set(i + 1, () => { sel = i; draw(); }));
    const own = el("input", { type: "date", class: "bb-amber-input fxfm-date", value: ownDate, min: asof, "aria-label": t("Outra data", "Another date") }) as HTMLInputElement;
    own.addEventListener("keydown", (e) => e.stopPropagation());
    own.addEventListener("change", () => { ownDate = own.value > asof ? own.value : ""; const i = rows().findIndex((r) => ownDate && iso(r.date) === ownDate && !r.label); sel = i >= 0 ? i : sel; draw(); });
    const tip = (r: Row) => `${t("termo", "forward")} ${px(r.d.dist.f)} (${r.d.fsrc}) · σ ${num(r.d.dist.vol * 100, 2)}% · ${r.d.smileOf ? t(`sorriso ${r.d.smileOf}`, `smile ${r.d.smileOf}`) : "lognormal"}`;
    const shown = list.filter((r) => r.label), ownRow = list.find((r) => !r.label);
    const tr = (r: Row, i: number, dateCell: HTMLElement | string) => el("tr", { class: `fxfm-go${i === sel ? " on" : ""}`, title: tip(r), onclick: () => { sel = i; draw(); } }, el("td", { class: "rn" }, `${i + 1})`), el("td", { class: "fxfm-t" }, r.label), el("td", { class: "fxfm-d" }, dateCell), el("td", { class: "n" }, px(r.low)), el("td", { class: "c" }, "-"), el("td", { class: "n" }, px(r.high)), el("td", { class: "n fxfm-p" }, pct(r.prob, 1)));
    const table = el("table", { class: "grid fxfm-tbl" }, el("thead", {}, el("tr", {}, el("th", {}), el("th", {}), el("th", {}, t("Data", "Date")), el("th", { colspan: "3", class: "c" }, t("Faixa de preço", "Price Range")), el("th", { class: "n" }, "Prob"))),
      el("tbody", {}, ...shown.map((r, i) => tr(r, i, date(iso(r.date)))),
        ownRow ? tr(ownRow, shown.length, own) : el("tr", {}, el("td", { class: "rn" }, `${shown.length + 1})`), el("td", {}), el("td", {}, own), el("td", { colspan: "4", class: "c" }, ownDate ? t("fora do alcance das curvas", "beyond the curves") : "-"))));
    const errs = Object.entries(data.errors);
    const row = list[sel];
    fill(content, el("div", { class: "fxfm-overview" }, el("div", { class: "fxfm-left" }, el("div", { class: "fxfm-grid" }, table)),
      el("div", { class: "fxfm-right" }, row ? plot(row) : el("div", { class: "empty" }, !data.forward.knots.length ? t("Sem curvas de juros para o termo deste par: escolha outra data.", "No rate curves for this pair's forward: pick another date.") : t("Sem volatilidade desta fonte para o par: escolha outra fonte ou 'Personalizada'.", "No volatility from this source for the pair: pick another source or 'Custom'.")))),
      errs.length ? el("div", { class: "fxfm-err" }, errs.map(([k, x]) => `${k}: ${bilingual(x)}`).join(" · ")) : null);
    const vs = source === "custom" ? null : data.vol.sources[source!];
    activeExport = { name: `fxfm_${pair}_${asof}`, header: ["tenor", "date", "days", "forward", "forward_source", "vol_pct", "vol_source", "smile", "low", "high", "probability"], rows: list.map((r) => [r.label, iso(r.date), r.days, r.d.dist.f, r.d.fsrc, r.d.dist.vol * 100, source, r.d.smileOf, r.low, r.high, r.prob]) };
    v.status({ source: [vs ? srcText(vs.source) : srcName("custom"), ...data.forward.sources.map((x) => srcText(x)), srcText(data.spot_source)].filter((x, i, a) => a.indexOf(x) === i).join(" · "), event: data.spot_date, published: vs?.date ?? null, ingested: data.fetched_at,
      base: `${source ? srcName(source) : ""}${vs?.proxy ? t(" — proxy", " — proxy") : ""}`, badge: source === "ewma" || source === "custom" ? "manual" : "fresh", badgeText: source === "ewma" ? t("modelo", "model") : source === "custom" ? t("digitada", "typed") : asofArg ? t("histórico", "historic") : t("atual", "fresh") });
  }

  /** The distribution of one date with the published forecasts nearest to it: two axes, spot and forward lines. */
  function plot(r: Row): HTMLElement {
    const d = data!, z = r.d.dist;
    const hz = d.horizons.map((h, i) => ({ i, gap: Math.abs(daysBetween(r.date, fromIso(h.end))), label: h.label })).sort((a, b) => a.gap - b.gap)[0];
    const analysts = hz && hz.gap <= Math.max(50, r.days * 0.3) ? d.contributors.flatMap((c) => (c.values[hz.i] == null ? [] : [{ name: c.name, v: c.values[hz.i]! }])) : [];
    // Drawn at the size it gets (a fixed 620x330 scaled down shrank the labels to ~7 px on narrow panels); redrawn on resize.
    const cw = content.clientWidth || 1240, colW = cw >= 720 ? cw * 0.58 - 12 : cw - 12;
    const W = Math.round(Math.max(360, Math.min(900, colW))), H = Math.round(Math.max(240, Math.min(420, W * 0.53))), L = 46, R = 46, T = 14, B = 26;
    lastW = cw;
    const { s, add } = svgBox(W, H, { cls: "fxfm-plot" });
    const sd = z.vol * Math.sqrt(z.t), k = zoom ? 1.6 : 3.6;
    const inRange = analysts.map((a) => a.v).filter((x) => Math.abs(Math.log(x / z.f)) < 8 * sd);
    let lo = z.f * Math.exp(-k * sd), hi = z.f * Math.exp(k * sd);
    if (!zoom) { lo = Math.min(lo, d.spot * 0.999, ...(show.analysts ? inRange : [])); hi = Math.max(hi, d.spot * 1.001, ...(show.analysts ? inRange : [])); }
    const bins = 36, w = (hi - lo) / bins, at = (i: number) => lo + i * w;
    const above = Array.from({ length: bins + 1 }, (_, i) => probAbove(z, at(i)));
    const mass = Array.from({ length: bins }, (_, i) => Math.max(0, above[i] - above[i + 1]));
    const count = Array.from({ length: bins }, (_, i) => analysts.filter((a) => a.v >= at(i) && (a.v < at(i + 1) || (i === bins - 1 && a.v <= hi))));
    const topM = Math.max(...mass, 1e-9) * 1.12, topC = Math.max(1, ...count.map((c) => c.length)) * 1.12;
    const x = (p: number) => L + ((p - lo) / (hi - lo)) * (W - L - R), yM = (m: number) => H - B - (m / topM) * (H - T - B), yC = (c: number) => H - B - (c / topC) * (H - T - B);
    s.setAttribute("role", "img");
    s.setAttribute("aria-label", t("Distribuição por faixa de preço", "Distribution by price bin"));
    for (let i = 0; i <= 5; i++) {
      const yy = T + ((H - T - B) * i) / 5;
      add("line", { x1: L, x2: W - R, y1: yy, y2: yy, stroke: "var(--chart-grid)" });
      if (show.implied) add("text", { x: L - 5, y: yy + 3, "text-anchor": "end", fill: "var(--chart-axis)" }, num((topM * (5 - i) * 100) / 5, 2));
      if (show.analysts && analysts.length) add("text", { x: W - R + 5, y: yy + 3, fill: "var(--chart-axis)" }, num((topC * (5 - i)) / 5, 1));
    }
    add("text", { x: 11, y: H / 2, fill: "var(--chart-axis)", "text-anchor": "middle", transform: `rotate(-90 11 ${H / 2})` }, t("Percentual (%)", "Percent (%)"));
    if (analysts.length) add("text", { x: W - 8, y: H / 2, fill: "var(--chart-axis)", "text-anchor": "middle", transform: `rotate(90 ${W - 8} ${H / 2})` }, t("Nº de contribuidores", "Number of Contributors"));
    for (let i = 0; i <= 4; i++) add("text", { x: x(at((bins / 4) * i)), y: H - 8, "text-anchor": i === 0 ? "start" : i === 4 ? "end" : "middle", fill: "var(--chart-axis)" }, px(at((bins / 4) * i)));
    const bw = (W - L - R) / bins;
    if (show.analysts) count.forEach((c, i) => { if (!c.length) return; const b = add("rect", { x: x(at(i)) + 1, y: yC(c.length), width: Math.max(2, bw - 2), height: H - B - yC(c.length), fill: "var(--up)" }); add("title", {}, `${px(at(i))} – ${px(at(i + 1))}: ${c.map((a) => a.name).join(", ")}`, b); });
    if (show.implied) mass.forEach((m, i) => { const b = add("rect", { x: x(at(i)) + bw * 0.25, y: yM(m), width: Math.max(1.5, bw * 0.5), height: Math.max(0, H - B - yM(m)), fill: "var(--bb-amber-text)", opacity: show.analysts && analysts.length ? 0.75 : 1 }); add("title", {}, `${px(at(i))} – ${px(at(i + 1))} · ${pct(m, 2)}`, b); });
    const vline = (p: number, color: string, label: string) => { if (p < lo || p > hi) return; const g = add("line", { x1: x(p), x2: x(p), y1: T, y2: H - B, stroke: color, "stroke-width": 1.4, "stroke-dasharray": "3 3" }); add("title", {}, label, g); };
    vline(r.low, "var(--bb-cyan)", `${t("mínimo da faixa", "range low")} ${px(r.low)}`);
    vline(r.high, "var(--bb-cyan)", `${t("máximo da faixa", "range high")} ${px(r.high)}`);
    if (show.spot) vline(d.spot, "var(--text-primary)", `Spot ${px(d.spot)}`);
    if (show.forward) vline(z.f, "var(--series-7)", `${t("A termo", "Forward")} ${px(z.f)}`);
    const cross = add("line", { y1: T, y2: H - B, stroke: "var(--text-primary)", "stroke-width": 1, visibility: "hidden", "pointer-events": "none" });
    const readout = el("output", { class: "fxfm-readout" });
    const clear = () => { cross.setAttribute("visibility", "hidden"); readout.textContent = ""; };
    s.addEventListener("pointermove", (e) => {
      if (!track) return clear();
      const m = s.getScreenCTM();
      if (!m) return;
      const pos = new DOMPoint(e.clientX, e.clientY).matrixTransform(m.inverse());
      if (pos.x < L || pos.x > W - R || pos.y < T || pos.y > H - B) return clear();
      const p = lo + ((pos.x - L) / (W - L - R)) * (hi - lo), i = Math.min(bins - 1, Math.max(0, Math.floor((p - lo) / w)));
      cross.setAttribute("x1", String(pos.x)); cross.setAttribute("x2", String(pos.x)); cross.setAttribute("visibility", "visible");
      const up = probAbove(z, p);
      readout.textContent = `${px(p)} · ${t("acima", "above")} ${pct(up, 1)} · ${t("abaixo", "below")} ${pct(1 - up, 1)} · ${t("faixa", "bin")} ${pct(mass[i], 2)}`;
    });
    s.addEventListener("pointerleave", clear);
    const box = (key: keyof typeof show, label: HTMLElement | string, cls = "", disabled = false) => { const i = el("input", { type: "checkbox", checked: show[key], disabled }) as HTMLInputElement; i.addEventListener("change", () => { show[key] = i.checked; draw(); }); return el("label", { class: `bb-opt ${cls}` }, i, label); };
    const tool = (text: string, on: boolean, run: () => void) => el("button", { type: "button", class: "fxfm-cb", "aria-pressed": String(on), onclick: run }, text);
    return el("div", { class: "fxfm-plotbox" },
      el("div", { class: "fxfm-title" }, t("Distribuição do modelo e previsões publicadas", "Forecast Model Distribution with Analyst Estimates"), el("br", {}), `${t("para", "for")} ${date(iso(r.date))}${r.label ? ` (${r.label})` : ""}`),
      el("div", { class: "fxfm-opts" }, box("implied", r.d.smileOf ? t("Probabilidade implícita", "Implied Probability") : t("Probabilidade (lognormal)", "Probability (lognormal)")), el("span", { class: "fa-gap" }), box("analysts", `${t("Previsões publicadas", "Analyst Forecasts")}${hz && analysts.length ? ` (${analysts.length}, ${hz.label})` : ""}`, "gr", !analysts.length)),
      el("div", { class: "fxfm-tools" }, tool(t("＋ Rastrear", "＋ Track"), track, () => { track = !track; draw(); }), tool("⌕ Zoom", zoom, () => { zoom = !zoom; draw(); }), readout),
      s as unknown as HTMLElement,
      el("div", { class: "fxfm-opts" }, box("spot", t("Spot atual", "Current Spot")), el("b", {}, px(d.spot)), el("span", { class: "fa-gap" }), box("forward", t("A termo", "Forward"), "mg"), el("b", {}, px(z.f))),
      el("div", { class: "fxfm-note" }, tipLine(r)));
  }
  const tipLine = (r: Row) => `${source ? srcName(source) : ""} σ ${num(r.d.dist.vol * 100, 2)}% · ${r.d.smileOf ? t(`sorriso do vencimento ${r.d.smileOf}`, `smile of the ${r.d.smileOf} maturity`) : t("lognormal (modelo)", "lognormal (model)")} · ${t("termo", "forward")} ${r.d.fsrc}`;

  // ------------------------------------------------------------------ 97) probability calculator
  let lines: (Line | null)[] = [];
  const cache = new Map<string, Payload | Error>();
  const blank = (): (Line | null)[] => Array.from({ length: PER_PAGE * PAGES }, () => null);
  const loadRows = () => { const x = load<(Line | null)[]>(ROWS_KEY, []); const out = blank(); x.slice(0, out.length).forEach((r, i) => { out[i] = r && SCEN[r.scenario] ? r : null; }); return out; };
  const keepRows = () => { let n = lines.length; while (n && !lines[n - 1]) n--; save(ROWS_KEY, lines.slice(0, n)); };
  const ensure = async (p: string): Promise<Payload | null> => {
    const hit = cache.get(p);
    if (hit) return hit instanceof Error ? null : hit;
    try { const d = await getPair(p, asofArg, false); cache.set(p, d); return d; } catch (e) { cache.set(p, e as Error); return null; }
  };
  async function defaults(): Promise<(Line | null)[]> {
    const out = blank();
    const spec: [string, Scenario, number, number, string, string][] = [["USDJPY", "touch", -0.04, 0, "", "Q"], ["EURUSD", "touch", 0.015, 0, "", "1M"], ["USDCHF", "between", -0.02, 0.02, "", "3M"], ["GBPUSD", "gain", 0, 0, "2", "Q"], ["USDBRL", "touch", 0.05, 0, "", "3M"], ["AUDUSD", "loss", 0, 0, "5", "6M"], ["USDBRL", "above", 0.03, 0, "", "1Y"]];
    const y = fromIso(asof), q = Math.floor(y.getMonth() / 3), qEnd = iso(new Date(y.getFullYear(), (q + 1) * 3, 0, 12));
    await Promise.all(spec.map(async ([p, scenario, a, b, pc, end], i) => {
      const d = await ensure(p);
      if (!d) return;
      const dp = Math.max(1, dpOf(p, d.spot) - 2);
      out[i] = { pair: p, source: bestSrc(d), scenario, pct: pc, l1: scenario === "gain" || scenario === "loss" ? "" : (d.spot * (1 + a)).toFixed(dp), l2: scenario === "between" ? (d.spot * (1 + b)).toFixed(dp) : "", start: "", end: end === "Q" ? qEnd : end };
    }));
    return out;
  }
  const restoreRows = () => void (async () => { lines = await defaults(); if (v.signal.aborted) return; keepRows(); drawCalc(); })();
  const clearRows = () => { lines = blank(); keepRows(); drawCalc(); };
  const endDate = (l: Line): Date | null => {
    const base = fromIso(asof);
    if (ENDS.includes(l.end)) return tenorDate(l.end, spotDate(l.pair.slice(0, 3), l.pair.slice(3), base, cal), base, cal);
    return /^\d{4}-\d{2}-\d{2}$/.test(l.end) ? fromIso(l.end) : typedDate(l.end, settings.lang === "en" ? "en" : "pt");
  };
  const numOf = (x: string) => { const k = Number(x.replace(",", ".")); return x.trim() && Number.isFinite(k) ? k : null; };
  /** Result of a line: probability, or why there is none. */
  function compute(l: Line): { prob: number | null; note: string; level: number | null } {
    const d = cache.get(l.pair);
    if (!d) return { prob: null, note: t("carregando", "loading"), level: null };
    if (d instanceof Error) return { prob: null, note: d.message, level: null };
    const end = endDate(l), base = fromIso(asof);
    const pc = numOf(l.pct), level = (l.scenario === "gain" || l.scenario === "loss") && pc != null ? pctLevel(d.spot, l.scenario, pc) : numOf(l.l1);
    if (!end) return { prob: null, note: t("data final inválida", "invalid end date"), level };
    const days = daysBetween(base, end);
    if (days < 0) return { prob: null, note: t("a data final já passou", "the end date is past"), level };
    const z = distAt(d, l.source, custom, days);
    if (!z) return { prob: null, note: !d.forward.knots.length ? t("sem curvas para o termo", "no curves for the forward") : t("sem volatilidade desta fonte ou data além das curvas", "no volatility from this source, or the date is beyond the curves"), level };
    let t1 = 0, f1 = d.spot, past: { hi: number; lo: number } | null = null;
    if (!ON.has(l.scenario) && l.start && l.start !== asof) {
      const s = fromIso(l.start);
      const ds = daysBetween(base, s);
      if (ds > 0) { if (ds >= days) return { prob: null, note: t("o início é depois do fim", "the start is after the end"), level }; t1 = ds / 365; f1 = knotForward(d.forward.knots, d.spot, ds)?.f ?? d.spot; }
      else {
        const win = d.extremes.filter(([x]) => x >= l.start && x <= asof);
        if (!win.length || d.extremes[0][0] > l.start) return { prob: null, note: t("início anterior ao histórico disponível", "the start is before the available history"), level };
        past = { hi: Math.max(...win.map((x) => x[1])), lo: Math.min(...win.map((x) => x[2])) };
      }
    }
    const prob = scenarioProbability({ scenario: l.scenario, spot: d.spot, level1: numOf(l.l1), level2: numOf(l.l2), pct: pc, f1, f2: z.dist.f, vol: z.dist.vol, t1, t2: z.dist.t, smile: z.dist.smile, past });
    const hit = past && level != null && past.hi >= level && past.lo <= level;
    return { prob, level, note: prob == null ? t("preencha os níveis", "fill in the levels") : `${srcName(l.source)} σ ${num(z.dist.vol * 100, 2)}% · ${t("termo", "forward")} ${num(z.dist.f, dpOf(l.pair, d.spot) + 1)}${ON.has(l.scenario) ? (z.smileOf ? t(` · sorriso ${z.smileOf}`, ` · smile ${z.smileOf}`) : " · lognormal") : ""}${hit ? t(" · já atingido no período", " · already reached in the period") : past ? t(" · não atingido até a data-base", " · not reached up to the as-of date") : ""}` };
  }
  async function calculator() {
    drawBar();
    skeleton();
    fill(filters, el("div", { class: "fxfm-col wide" }, el("div", { class: "fxfm-help" }, t("Cada linha calcula a probabilidade de um cenário de câmbio se realizar numa data ou durante um período. Tudo é recalculado com o mercado da data-base.", "Each line calculates the implied probability of a currency exchange rate scenario being realized on an exact date or during a date range. All values are recalculated from the as-of market data.")),
      el("div", { class: "fxfm-row end" }, el("span", { class: "fxfm-l" }, t("em", "as of")), asofIn())));
    lines = loadRows();
    cache.clear();
    if (!lines.some(Boolean) && load<unknown>(ROWS_KEY, null) === null) lines = await defaults();
    const pairs = [...new Set(lines.flatMap((l) => (l ? [l.pair] : [])))];
    const h = await loadCal("EUR", "USD");
    if (v.signal.aborted) return;
    cal = h.cal;
    drawCalc();
    // a few pairs at a time: each one brings its curves, volatilities and history
    const queue = [...pairs];
    await Promise.all([0, 1, 2].map(async () => { while (queue.length && !v.signal.aborted) { await ensure(queue.shift()!); if (!v.signal.aborted) drawCalc(); } }));
  }
  function drawCalc() {
    if (!calc || v.signal.aborted) return;
    drawBar();
    const typing = content.contains(document.activeElement) && document.activeElement instanceof HTMLInputElement && document.activeElement.value !== document.activeElement.defaultValue;
    if (typing) return;  // the data of other lines arrived while the user types: the next change repaints
    const first = pageNo * PER_PAGE;
    const out: ExportData["rows"] = [];
    const body = Array.from({ length: PER_PAGE }, (_, k) => {
      const i = first + k, l = lines[i];
      const upd = (patch: Partial<Line>) => { lines[i] = { ...(lines[i] ?? { pair: "EURUSD", source: "sdr", scenario: "touch", pct: "", l1: "", l2: "", start: "", end: "1M" }), ...patch }; keepRows(); (document.activeElement as HTMLElement | null)?.blur?.(); drawCalc(); };
      const addPair = (p: string) => { if (!p) { lines[i] = null; keepRows(); drawCalc(); return; } upd({ pair: p }); void ensure(p).then((d) => { if (v.signal.aborted || !lines[i]) return; if (d && !d.vol.sources[lines[i]!.source as VolKey] && lines[i]!.source !== "custom") lines[i]!.source = bestSrc(d); keepRows(); drawCalc(); }); };
      const ccyCell = pairInput(l?.pair ?? "", addPair, t(`Par da linha ${i + 1}`, `Pair of line ${i + 1}`), "fxfm-cell");
      ccyCell.addEventListener("contextmenu", (e) => { e.preventDefault(); openMenu(ccyCell, [{ label: t("Apagar linha", "Delete line"), disabled: !l, run: () => { lines[i] = null; keepRows(); drawCalc(); } }, { label: t("Duplicar linha", "Duplicate line"), disabled: !l, run: () => { const free = lines.findIndex((x) => !x); if (free >= 0 && l) { lines[free] = { ...l }; keepRows(); pageNo = Math.floor(free / PER_PAGE); drawCalc(); } } }, { label: "FXFM", disabled: !l, run: () => go({ pair: l!.pair, calc: false }) }], { plain: true }); });
      if (!l) return el("tr", {}, el("td", {}, ccyCell), ...Array.from({ length: 11 }, () => el("td", { class: "fxfm-empty" })));
      const d = cache.get(l.pair), ok = d && !(d instanceof Error) ? d : null;
      const txt = (val: string, set: (x: string) => void, label: string, o: { disabled?: boolean; shown?: string } = {}) => {
        if (o.disabled) return el("span", { class: "fxfm-off" }, o.shown ?? "");
        const n = el("input", { class: "bb-amber-input fxfm-cell n", value: val, inputmode: "decimal", spellcheck: "false", "aria-label": label }) as HTMLInputElement;
        n.defaultValue = val;
        n.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter") n.blur(); else if (e.key === "Escape") { n.value = val; n.blur(); } });
        n.addEventListener("change", () => { const x = n.value.trim(); if (x && numOf(x) == null) { n.classList.add("bad"); return; } set(x.replace(",", ".")); });
        return n;
      };
      const r = compute(l), on = ON.has(l.scenario), isPct = l.scenario === "gain" || l.scenario === "loss";
      const dateBox = (val: string, min: string | undefined, set: (x: string) => void, label: string) => { const n = el("input", { type: "date", class: "bb-amber-input fxfm-cell", value: val, min, "aria-label": label }) as HTMLInputElement; n.defaultValue = val; n.addEventListener("keydown", (e) => e.stopPropagation()); n.addEventListener("change", () => set(n.value)); return n; };
      const endIso = /^\d{4}-/.test(l.end), base = fromIso(asof);
      const ends: MenuItem[] = [...ENDS.map((x) => ({ label: x, checked: l.end === x, run: () => upd({ end: x }) })), ...horizonRows(base, cal).filter((h) => h.kind === "period").map((h, n) => ({ label: `${h.label} · ${date(iso(h.date))}`, checked: l.end === iso(h.date), sep: !n, run: () => upd({ end: iso(h.date) }) })), { label: t("Outra data…", "Another date…"), sep: true, run: () => upd({ end: iso(endDate(l) ?? base) }) }];
      out.push([l.pair, l.source, ok?.spot ?? null, l.scenario, l.pct || null, isPct ? r.level : l.l1 || null, l.l2 || null, on ? null : l.start || asof, on ? "on" : "by", endDate(l) ? iso(endDate(l)!) : null, r.prob]);
      return el("tr", { title: r.note }, el("td", {}, ccyCell),
        el("td", {}, pickField(l.source === "custom" ? `${num(custom, 1)}%` : ({ sdr: "DTCC", etf: "ETF", real: "HIST", ewma: "EWMA" })[l.source], () => [...SRCS.map((k2) => ({ label: `${srcName(k2)}${k2 === "custom" ? ` (${num(custom, 1)}%)` : ok && !ok.vol.sources[k2] ? t(" · sem dados", " · no data") : ""}`, checked: l.source === k2, disabled: k2 !== "custom" && !!ok && !ok.vol.sources[k2], run: () => upd({ source: k2 }) }))], "fxfm-cell")),
        el("td", { class: "n fxfm-w" }, ok ? num(ok.spot, dpOf(l.pair, ok.spot)) : d instanceof Error ? "N/A" : "…"),
        el("td", {}, pickField(t(...SCEN[l.scenario]), () => (Object.keys(SCEN) as Scenario[]).map((s2) => ({ label: t(...SCEN[s2]), checked: s2 === l.scenario, run: () => upd({ scenario: s2, pct: (s2 === "gain" || s2 === "loss") && !l.pct ? "2" : l.pct, l1: !(s2 === "gain" || s2 === "loss") && !l.l1 && ok ? ok.spot.toFixed(dpOf(l.pair, ok.spot)) : l.l1, l2: s2 === "between" && !l.l2 && ok ? (ok.spot * 1.02).toFixed(dpOf(l.pair, ok.spot)) : l.l2 }) })), "fxfm-cell")),
        el("td", {}, txt(l.pct, (x) => upd({ pct: x }), "%", { disabled: !isPct })),
        el("td", {}, txt(l.l1, (x) => upd({ l1: x }), t("Nível 1", "Level 1"), { disabled: isPct, shown: isPct && r.level != null ? num(r.level, dpOf(l.pair, r.level)) : "" })),
        el("td", {}, txt(l.l2, (x) => upd({ l2: x }), t("Nível 2", "Level 2"), { disabled: l.scenario !== "between" })),
        el("td", {}, on ? el("span", { class: "fxfm-off" }, "") : l.start ? el("span", { class: "fxfm-two" }, dateBox(l.start, undefined, (x) => upd({ start: x }), t("Início", "Start")), el("button", { type: "button", class: "fxfm-ar", title: t("Começar hoje", "Start today"), "aria-label": t("Começar hoje", "Start today"), onclick: () => upd({ start: "" }) }, "×"))
          : pickField(t("Hoje", "Today"), () => [{ label: t("Hoje", "Today"), checked: true, run: () => upd({ start: "" }) }, ...["1W", "1M", "3M"].map((x) => ({ label: t(`Em ${x}`, `In ${x}`), run: () => upd({ start: iso(tenorDate(x, base, base, cal)) }) })), { label: t("Outra data…", "Another date…"), sep: true, run: () => upd({ start: asof }) }], "fxfm-cell")),
        el("td", { class: "c fxfm-w" }, on ? t("em", "on") : t("até", "by")),
        el("td", {}, endIso ? el("span", { class: "fxfm-two" }, dateBox(l.end, asof, (x) => x && upd({ end: x }), t("Fim", "End")), el("button", { type: "button", class: "fxfm-ar", title: t("Prazos", "Tenors"), "aria-label": t("Prazos", "Tenors"), onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, ends, { plain: true }) }, "▾")) : pickField(l.end, () => ends, "fxfm-cell")),
        el("td", { class: "n fxfm-w", title: r.note }, r.prob == null ? "N/A" : pct(r.prob, 1)), el("td", {}, el("button", { type: "button", class: "fxfm-ar", title: t("Apagar linha", "Delete line"), "aria-label": t("Apagar linha", "Delete line"), onclick: () => { lines[i] = null; keepRows(); drawCalc(); } }, "⊗")));
    });
    const cust = el("input", { type: "number", class: "bb-amber-input fxfm-num", min: "0.01", max: "250", step: "any", value: String(custom), "aria-label": t("Volatilidade personalizada (%)", "Custom volatility (%)") }) as HTMLInputElement;
    cust.addEventListener("keydown", (e) => e.stopPropagation());
    cust.addEventListener("change", () => { if (cust.checkValidity()) { custom = Number(cust.value); drawCalc(); } });
    fill(content, el("div", { class: "fxfm-grid fxfm-calc" }, el("table", { class: "grid fxfm-sheet" },
      el("thead", {}, el("tr", {}, ...[t("Moeda", "Currency"), t("Fonte", "Source"), "Spot", t("Cenário", "Scenario"), "%", t("Nível 1", "Level 1"), t("Nível 2", "Level 2"), t("Início", "Start"), "", t("Fim", "End"), "Prob", ""].map((x) => el("th", {}, x)))), el("tbody", {}, ...body))),
      el("div", { class: "fxfm-foot" }, el("button", { type: "button", class: "btn sm", disabled: pageNo === 0, onclick: () => { pageNo--; drawCalc(); } }, "◂"), t(`Página ${pageNo + 1}/${PAGES}`, `Page ${pageNo + 1}/${PAGES}`), el("button", { type: "button", class: "btn sm", disabled: pageNo >= PAGES - 1, onclick: () => { pageNo++; drawCalc(); } }, "▸"),
        el("span", { class: "fxfm-l" }, t("Vol. personalizada %", "Custom vol. %")), cust, el("span", { class: "fa-gap" }), el("button", { type: "button", class: "btn sm", onclick: restoreRows }, t("91) Restaurar padrão", "91) Restore Defaults")), el("button", { type: "button", class: "btn sm", onclick: clearRows }, t("92) Limpar tudo", "92) Clear All"))));
    activeExport = { name: `fxfm_calc_${asof}`, header: ["pair", "vol_source", "spot", "scenario", "pct", "level1", "level2", "start", "when", "end", "probability"], rows: out };
    const bad = [...cache].filter(([, x]) => x instanceof Error) as [string, Error][];
    if (bad.length) content.append(el("div", { class: "fxfm-err" }, bad.map(([k, x]) => `${k}: ${x.message}`).join(" · "), " ", el("button", { type: "button", class: "btn sm", onclick: () => { bad.forEach(([k]) => cache.delete(k)); void (async () => { for (const [k] of bad) await ensure(k); drawCalc(); })(); } }, t("Tentar de novo", "Retry"))));
    const one = [...cache.values()].find((x): x is Payload => !(x instanceof Error));
    v.status({ source: t("opções DTCC · ETF · histórico Yahoo · curvas negociadas", "DTCC options · ETF · Yahoo history · traded curves"), event: asof, ingested: one?.fetched_at, base: t("cada linha nomeia a sua fonte", "each line names its source"), badge: "fresh", badgeText: asofArg ? t("histórico", "historic") : t("atual", "fresh") });
  }

  void (calc ? calculator() : overview());
}
