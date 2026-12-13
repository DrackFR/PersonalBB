// SEAS — seasonality, as the launchpad "Custom Seasonality" chart: each calendar year's path rebased to the previous
// year's last close (% change, so years are comparable), the current year as a thick line in the chart accent and the previous
// years in fainter shades, months on the time axis, a value tag per line on the right axis and a legend box at the bottom.
import { LineSeries, type ISeriesApi, type Time } from "lightweight-charts";
import { api, qs } from "../api";
import type { PricesV1 } from "../contracts.gen";
import { register, secLabel, withMarket } from "../command";
import { date, num, t } from "../format";
import { actBtn, head, menuAct, numberKeys, redBar } from "../screen";
import { securityHeader } from "../shell/sechead";
import { quoteFromBars } from "../shell/sechead-logic";
import { load, save, settings } from "../state";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge } from "../ui";
import { chartFx, cssVar, makeChart, rebuildOnTheme } from "./charts";
import { majorCurrency, unitFactor, unitsOf } from "./commcore";
import { plotStrip } from "./commkit";
import "./chartgrid.css";
import "./seassig.css";

const BACK = ["1Y", "2Y", "3Y", "4Y", "5Y"];
const REF = 2000; // leap year: every calendar day (29 Feb included) maps onto one shared axis
/** The previous years' lines: the theme's --chart-seas-past list (1..5 years ago, fading); the current year is the chart
 *  accent. Past the list's end the last shade repeats. */
const PALETTE = ["#47abec", "#b4ca62", "#bc83f4", "#e274a5", "#4ac9ae"];
const pastColor = (k: number) => cssVar(`--series-${k + 1}`, PALETTE[k - 1]);
/** The current year: the chart accent (amber). */
const nowColor = () => cssVar("--chart-accent", "#f29100");
/** Dashed average line: the theme's chart ink (--chart-line). */
const avgColor = () => cssVar("--chart-line", "#e4eef8");

interface Prefs {
  n: number; avg: boolean; freq: "DAILY" | "WEEKLY"; sig: boolean; sigYears: number;
  envelope?: boolean; heat?: boolean; ending?: number; trailing?: boolean; norm?: boolean; base?: "percent" | "index";
  field?: "last" | "adjusted"; currency?: string; spread?: boolean; comparison?: string; comparisonField?: "last" | "adjusted";
  from?: string; to?: string;
  /** Unit of the prices (commcore UNITS), the base of "Base 100", the comparison's unit and currency, extra securities. */
  unit?: string; baseValue?: number; compUnit?: string; compCurrency?: string; extra?: string[]; fold?: boolean;
  /** Shape of what is stored: 2 = price levels by default, nothing of one security kept. */
  v?: number;
}
/** What belongs to the security on screen: kept while the panel is open, never carried to another security or day. */
const LOCAL = ["ending", "spread", "comparison", "comparisonField", "from", "to", "unit", "compUnit", "compCurrency", "extra", "currency", "field"] as const satisfies readonly (keyof Prefs)[];
const local = new Map<string, Partial<Prefs>>();
const pickLocal = (o: Partial<Prefs>, mine: boolean) => Object.fromEntries(Object.entries(o).filter(([k]) => (LOCAL as readonly string[]).includes(k) === mine)) as Partial<Prefs>;
const prefs = (key: string): Prefs => {
  const { norm, ...old } = pickLocal(load<Partial<Prefs>>("pbb.seas", {}), false);
  return { n: 5, avg: true, freq: "DAILY", sig: false, sigYears: 15, ...old, norm: old.v === 2 ? !!norm : false, ...local.get(key) };
};
/** Daily conversion between two currencies: BCB's USD / EUR / BRL histories (chartFx), other pairs from Yahoo. */
async function seasFx(v: View, from: string | null | undefined, to: string | undefined, start?: string) {
  if (!to || !from || from === to) return undefined;
  const bcb = ["BRL", "EUR", "USD"];
  if (bcb.includes(from) && bcb.includes(to)) return chartFx(v, from, to, start);
  const years = start ? Math.max(1, Math.ceil((Date.now() - Date.parse(start)) / (365.25 * 86_400_000)) + 1) : 2;
  const d = await api<PricesV1>(`/api/prices/${from}${to}_X.YF?${qs({ years })}`, { signal: v.signal });
  const bars = d.bars.filter((b) => b.close != null && b.close > 0).map((b) => ({ date: b.date, close: b.close as number }));
  if (!bars.length) throw new Error("Currency history empty");
  return (day: string) => {
    const hit = previousBar(bars, day, true);
    return hit && Date.parse(day) - Date.parse(hit.date) <= 7 * 86_400_000 ? hit.close : undefined;
  };
}

interface Pt { time: string; value: number }
interface Line {
  key: string; label: string; color: string; width: 1 | 2 | 3; dashed?: boolean;
  pts: Pt[]; last: number | null; issues: string[]; /** Drawn on the left scale. */ left?: boolean; series?: ISeriesApi<"Line">; months?: (number | null)[];
}

const loc = () => (settings.lang === "en" ? "en-US" : "pt-BR");
const monShort = (m: number) => {
  const s = new Intl.DateTimeFormat(loc(), { month: "short", timeZone: "UTC" }).format(new Date(Date.UTC(REF, m - 1, 1))).replace(".", "");
  return s.charAt(0).toUpperCase() + s.slice(1);
};
/** "2000-03-15" (or the chart's BusinessDay / timestamp forms) -> [month, day]. */
function md(time: Time | string): [number, number] {
  if (typeof time === "string") return [+time.slice(5, 7), +time.slice(8, 10)];
  if (typeof time === "number") { const d = new Date(time * 1000); return [d.getUTCMonth() + 1, d.getUTCDate()]; }
  return [time.month, time.day];
}
const dayLabel = (time: Time | string) => {
  const [m, d] = md(time);
  return settings.lang === "en" ? `${monShort(m)} ${d}` : `${d} ${monShort(m)}`;
};
/** "12-31" <-> "31-Dec" (the fields also take MM-DD as typed). */
const showMD = (value: string) => `${value.slice(3)}-${monShort(+value.slice(0, 2))}`;
function readMD(text: string): string | null {
  const m = /^(\d{1,2})-(\p{L}{3,4})\.?$/u.exec(text.trim());
  const month = m ? Array.from({ length: 12 }, (_, i) => monShort(i + 1).slice(0, 3).toLowerCase()).indexOf(m[2].slice(0, 3).toLowerCase()) + 1 : 0;
  const value = m ? `${String(month).padStart(2, "0")}-${m[1].padStart(2, "0")}` : text.trim();
  if (!/^\d{2}-\d{2}$/.test(value)) return null;
  const d = new Date(`${REF}-${value}T00:00:00Z`);
  return Number.isFinite(d.getTime()) && d.toISOString().slice(5, 10) === value ? value : null;
}
const signed = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, d)}`);
const previousBar = <T extends { date: string }>(bars: T[], before: string, inclusive = false) => {
  let lo = 0, hi = bars.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (bars[mid].date < before || (inclusive && bars[mid].date === before)) lo = mid + 1;
    else hi = mid;
  }
  return bars[lo - 1] as T | undefined;
};

/** Last point at or before `time` (points are sorted by time). */
function valueAt(pts: Pt[], time: string): number | null {
  let lo = 0, hi = pts.length - 1, hit = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (pts[mid].time <= time) { hit = mid; lo = mid + 1; } else hi = mid - 1;
  }
  return hit >= 0 ? pts[hit].value : null;
}

register({
  name: "SEAS",
  title: ["Sazonalidade", "Seasonality Chart"],
  needsSecurity: true,
  aliases: ["SEAG"],
  tails: [...BACK, "AVG", "NOAVG", "DAILY", "WEEKLY", "SIG", "NOSIG"],
  examples: ["PETR4 SEAS", "IBOV.IDX SEAS", "USDBRL.FX SEAS", "BRENT.CMD SEAS 5Y AVG"],
  usage: "<TICKER> SEAS [1Y|2Y|3Y|4Y|5Y] [AVG] [WEEKLY] [NOSIG]",
  help: [
    "Sazonalidade: o caminho de cada ano civil rebaseado no último fechamento do ano anterior (variação %, para os anos ficarem comparáveis), com o ano atual em destaque e os N anos anteriores em tons mais apagados (1Y–5Y; padrão 3). AVG acrescenta a média dos anos anteriores (linha tracejada). Eixo de meses Jan–Dez, etiqueta com o último valor de cada linha no eixo direito e legenda com o acumulado no ano (YTD) do ano atual e o resultado de cada ano anterior; passe o mouse para ler todos os anos na mesma data. 'Chart Content' ou um clique na legenda liga/desliga linhas. Funciona com ações (preço de fechamento, sem proventos) e com índices, commodities e câmbio (IBOV.IDX, BRENT.CMD, USDBRL.FX, CDI.IDX). Anos sem histórico suficiente aparecem marcados como incompletos (ex.: sem o fechamento do ano anterior a base vira o 1º pregão do ano). Abaixo do gráfico, a significância por mês (e por dia da semana no modo diário) sobre 10–30 anos: média, mediana, % de alta, t e p contra zero e contra os demais meses (Welch), IC 95% por bootstrap e p ajustado por Holm; ● marca o mês com p de Holm < 5% contra zero e ○ contra os demais. NOSIG oculta.",
    "Seasonality: each calendar year's path rebased to the previous year's last close (% change, so years are comparable), with the current year highlighted and the N previous years in fainter shades (1Y–5Y; default 3). AVG adds the average of the previous years (dashed line). Jan–Dec month axis, a tag with each line's last value on the right axis and a legend with the current year's YTD and each previous year's full-year result; hover to read every year on the same date. 'Chart Content' or a click on the legend toggles lines. Works for equities (closing price, dividends not reinvested) and for indices, commodities and FX (IBOV.IDX, BRENT.CMD, USDBRL.FX, CDI.IDX). Years without enough history are flagged as incomplete (e.g. without the prior year's close the base becomes the year's first session). Below the chart, per-month (and per-weekday in daily mode) significance over 10–30 years: mean, median, % up, t and p vs zero and vs the other months (Welch), bootstrap 95% CI and Holm-adjusted p; ● marks a month with Holm p < 5% vs zero and ○ vs the rest. NOSIG hides it.",
  ],
  async render(v) {
    rebuildOnTheme(v);
    const sec = v.ctx.security!;
    const hd = securityHeader(v, { sec, own: false });
    const key = `${v.panelId}|${sec}`;
    const p = prefs(key);
    const tails = v.ctx.tails;
    const back = tails.find((x) => BACK.includes(x));
    const n = back ? +back[0] : Math.min(5, Math.max(1, p.n));
    const avg = tails.includes("AVG") ? true : tails.includes("NOAVG") ? false : p.avg;
    const freq: "DAILY" | "WEEKLY" = tails.includes("WEEKLY") ? "WEEKLY" : tails.includes("DAILY") ? "DAILY" : p.freq;
    const sig = tails.includes("NOSIG") ? false : tails.includes("SIG") ? true : p.sig;
    const go = (o: Partial<Prefs>) => {
      const q = { ...p, n, avg, freq, sig, ...o };
      save("pbb.seas", { ...pickLocal(q, false), v: 2 });
      local.set(key, pickLocal(q, true));
      v.retail([`${q.n}Y`, q.avg ? "AVG" : "NOAVG", q.freq, q.sig ? "SIG" : "NOSIG"]);
    };
    const hidden = new Set<string>();
    const ccBtn = el("button", { type: "button", class: "seas-cc", title: t("Linhas exibidas", "Lines shown") }, t("Ativos/Linhas", "Securities/Lines"));
    const freqSel = el("select", { class: "seas-dark", title: t("Frequência dos pontos", "Point frequency"),
      onchange: (e: Event) => go({ freq: (e.target as HTMLSelectElement).value as Prefs["freq"] }) },
      el("option", { value: "DAILY" }, t("Diário", "Daily")), el("option", { value: "WEEKLY" }, t("Semanal", "Weekly"))) as HTMLSelectElement;
    freqSel.value = freq;
    const opts = (name: string, options: [string, string][], value: string, set: (x: string) => void) => {
      const sel = el("select", { class: "seas-field", "aria-label": name, onchange: () => set(sel.value) },
        ...options.map(([key, label]) => el("option", { value: key }, label)));
      sel.value = value;
      return sel;
    };
    const check = (label: string, checked: boolean, set: (x: boolean) => void, disabled = false) =>
      el("label", {}, el("input", { type: "checkbox", checked, disabled, onchange: (e: Event) => set((e.target as HTMLInputElement).checked) }), label);
    const btn = (label: string, run: () => void, on = false) => el("button", { type: "button", class: on ? "on" : "", onclick: run }, label);
    const comp = el("input", { class: "seas-field", placeholder: t("<Digite o ativo>", "<Type security>"), "aria-label": t("Ativo do spread", "Spread security"), value: p.comparison ?? "", disabled: !p.spread });
    const compField = opts(t("Campo da comparação", "Comparison field"), [["last", t("Último preço", "Last Price")], ["adjusted", t("Fech. ajustado", "Adjusted Close")]], p.comparisonField ?? "last",
      (val) => go({ comparisonField: val as Prefs["comparisonField"] }));
    compField.disabled = !p.spread;
    const setSpread = () => {
      const [ticker = "", market] = comp.value.trim().toUpperCase().split(/\s+/);
      go({ comparison: ticker ? withMarket(ticker, market)[0] : "", spread: true });
    };
    comp.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter") setSpread(); });
    /** "Spread Builder": the second security of the line below takes the typing (the box turns the spread on). */
    const spreadBuilder = () => { comp.disabled = compField.disabled = false; comp.focus(); comp.select(); };
    const year = el("input", { class: "seas-field", type: "number", min: 1901, max: new Date().getFullYear(), step: 1,
      value: p.ending ?? new Date().getFullYear(), "aria-label": t("Ano final", "Ending year"), onchange: () => {
        if (year.checkValidity() && Number.isInteger(year.valueAsNumber)) go({ ending: year.valueAsNumber });
      } });
    const days = [[p.from ?? "01-01", t("Dia e mês iniciais", "Start day and month")], [p.to ?? "12-31", t("Dia e mês finais", "End day and month")]].map(([value, label]) =>
      el("input", { class: "seas-field seas-md", value: showMD(value), maxlength: 6, placeholder: "dd-Mmm", "aria-label": label, spellcheck: false }));
    for (const day of days) {
      const set = () => {
        const [a, b] = days.map((x) => readMD(x.value));
        day.classList.toggle("bad", !readMD(day.value));
        if (a && b && a <= b && (a !== (p.from ?? "01-01") || b !== (p.to ?? "12-31"))) go({ from: a, to: b });
      };
      day.addEventListener("change", set);
      day.addEventListener("keydown", (e) => e.stopPropagation());
    }
    const units = unitsOf(sec), compUnits = p.comparison ? unitsOf(p.comparison) : undefined;
    const CCYS = ["USD", "BRL", "EUR", "GBP", "JPY"];
    const unitSel = opts(t("Unidade", "Unit"), units ? [["", units.quote], ...units.to.map(([u]): [string, string] => [u, u])] : [["", "—"]], p.unit ?? "", (x) => go({ unit: x || undefined }));
    unitSel.disabled = !units;
    unitSel.title = units ? t("Converte os preços para outra unidade", "Converts the prices to another unit") : t("Sem conversão de unidade para este ativo", "No unit conversion for this security");
    const compUnitSel = opts(t("Unidade da comparação", "Comparison unit"), compUnits ? [["", compUnits.quote], ...compUnits.to.map(([u]): [string, string] => [u, u])] : [["", "—"]], p.compUnit ?? "", (x) => go({ compUnit: x || undefined }));
    compUnitSel.disabled = !p.spread || !compUnits;
    const compCcy = opts(t("Moeda da comparação", "Comparison currency"), p.spread ? [["", t("Moeda do ativo", "As the security")], ["local", t("Sem converter", "Unconverted")]] : [["", "—"]], p.compCurrency ?? "", (x) => go({ compCurrency: x || undefined }));
    compCcy.disabled = !p.spread;
    const baseIn = el("input", { class: "seas-field seas-base", type: "number", min: 1, step: "any", value: p.baseValue ?? 100, "aria-label": t("Valor da base", "Base value"), disabled: !p.norm || p.base !== "index" || !!p.spread,
      onchange: () => { if (baseIn.checkValidity() && baseIn.valueAsNumber > 0) go({ baseValue: baseIn.valueAsNumber }); } }) as HTMLInputElement;
    baseIn.addEventListener("keydown", (e) => e.stopPropagation());
    const foldBtn = btn(p.fold ? "»" : "«", () => go({ fold: !p.fold }));
    foldBtn.title = p.fold ? t("Mostrar os campos", "Show the fields") : t("Recolher os campos", "Fold the fields");
    const actions = el("div", { class: "seas-strip", hidden: true }, check(t("Média histórica", "Historical average"), avg, (x) => go({ avg: x })),
      check(t("Significância estatística", "Statistical significance"), sig, (x) => go({ sig: x })));
    const fields: [string, string][] = [["last", t("Último preço", "Last Price")], ["adjusted", t("Fech. ajustado", "Adjusted Close")]];
    /** A number with its [+][−] keys. */
    const stepper = (inp: HTMLInputElement, step: (d: number) => void) => el("span", { class: "seas-step" }, inp,
      el("span", { class: "seas-pm" }, ...([[1, "+"], [-1, "−"]] as const).map(([d, s]) => el("button", { type: "button", tabindex: -1, "aria-label": `${s}1`, onclick: () => step(d) }, s))));
    const back0 = el("input", { class: "seas-field seas-n", type: "number", min: 1, max: 5, value: n, "aria-label": t("Anos anteriores", "Lookback years"),
      onchange: () => { if (back0.checkValidity() && back0.value) go({ n: +back0.value }); } }) as HTMLInputElement;
    const endNow = p.ending ?? new Date().getFullYear();
    const optBtn = el("button", { type: "button", onclick: () => { actions.hidden = !actions.hidden; optBtn.classList.toggle("on", !actions.hidden); } }, el("i", { class: "tg-gear" }, "⚙ "), t("Opções", "Chart Options"));
    v.tool.replaceChildren(head(
      redBar({
        sec,
        acts: [actBtn(95, t("Criar spread", "Spread Builder"), spreadBuilder),
          menuAct(96, t("Exibir", "View"), () => [
            { label: t("Linhas", "Line"), checked: !p.heat, run: () => go({ heat: false }) }, { label: t("Mapa de calor", "Heat Map"), checked: !!p.heat, run: () => go({ heat: true }) },
            { label: t("Ano civil", "Calendar Year"), sep: true, checked: !p.trailing, run: () => go({ trailing: false }) },
            { label: t("Últimos 12 meses", "Trailing 12M"), checked: !!p.trailing, run: () => go({ trailing: true }) },
            { label: t("Significância estatística", "Statistical significance"), sep: true, checked: sig, run: () => go({ sig: !sig }) }]),
          menuAct(97, t("Editar", "Edit"), () => [
            { label: t("Máx./mín./média", "High/Low/Avg"), checked: !!p.envelope, run: () => go({ envelope: !p.envelope }) },
            { label: t("Média histórica", "Historical average"), checked: avg, run: () => go({ avg: !avg }) },
            { label: t("Normalizar", "Normalize chart"), checked: !!p.norm, disabled: !!p.spread, run: () => go({ norm: !p.norm }) },
            { label: t("Tirar o spread", "Remove spread"), sep: true, disabled: !p.spread, run: () => go({ spread: false }) }])],
        right: [t("Gráfico de sazonalidade", "Seasonality Chart")],
      }),
      p.fold ? null : el("div", { class: "seas-strip" }, opts(t("Campo", "Price field"), fields, p.field ?? "last", (x) => go({ field: x as Prefs["field"] })),
        opts(t("Moeda", "Currency"), [["local", t("Moeda local", "Local CCY")], ...CCYS.map((x): [string, string] => [x, x])], p.currency ?? "local", (x) => go({ currency: x })), unitSel,
        check("Spread", !!p.spread, (x) => go({ spread: x })), comp, compField, compUnitSel, compCcy),
      p.fold ? null : el("div", { class: "seas-strip" }, stepper(back0, (d) => { if (n + d >= 1 && n + d <= 5) go({ n: n + d }); }), el("span", {}, t("anos até", "Years Ending")),
        stepper(year, (d) => { if (endNow + d <= new Date().getFullYear()) go({ ending: endNow + d }); }),
        check(t("Normalizar", "Normalize Chart"), !!p.norm, (x) => go({ norm: x }), !!p.spread),
        (() => { const s = opts(t("Normalização", "Normalization"), [["percent", t("Variação %", "Percent Change")], ["index", t("Índice (base)", "Indexed (base)")]], p.base ?? "percent", (x) => go({ base: x as Prefs["base"] }));
          s.disabled = !p.norm || !!p.spread; return s; })(), baseIn,
        el("span", { class: "seas-sp" }), check(t("Máx./mín./média", "High/Low/Avg"), !!p.envelope, (x) => go({ envelope: x }))),
      el("div", { class: "seas-strip seas-modes" },
        el("div", { class: "seg" }, btn(t("Ano civil", "Calendar Year"), () => go({ trailing: false }), !p.trailing), btn(t("Últimos 12M", "Trailing 12M"), () => go({ trailing: true }), !!p.trailing)),
        ...(!p.trailing ? [days[0], el("span", {}, "-"), days[1]] : []), freqSel,
        el("div", { class: "seg" }, btn(t("Linhas", "Line"), () => go({ heat: false }), !p.heat), btn(t("Mapa de calor", "Heat Map"), () => go({ heat: true }), !!p.heat)),
        el("span", { class: "seas-sp" }), el("div", { class: "seg" }, foldBtn, ccBtn, optBtn)), actions));
    numberKeys(v, (k) => {
      const b = k >= 95 && k <= 97 ? v.tool.querySelector<HTMLElement>(`.fa-bar [data-n="${k}"]`) : null;
      if (b) setTimeout(() => b.click());  // the menu opens after numberKeys has closed the one of the number just typed
      return !!b;
    });
    loading(v, "brapi / BCB SGS / FRED");
    let d: PricesV1, other: PricesV1 | null = null, extras: { id: string; d: PricesV1 | null; error?: string }[] = [];
    const years = Math.max(n + 2, new Date().getFullYear() - (p.ending ?? new Date().getFullYear()) + n + 2);
    const prices = (id: string) => api<PricesV1>(`/api/prices/${encodeURIComponent(id)}?${qs({ years })}`, { signal: v.signal });
    try {
      [d, other, extras] = await Promise.all([prices(sec), p.spread && p.comparison ? prices(p.comparison).catch(() => null) : null,
        Promise.all((p.extra ?? []).map((id) => prices(id).then((x) => ({ id, d: x as PricesV1 | null }), (e) => ({ id, d: null, error: e instanceof Error ? e.message : String(e) }))))]);
    } catch (e) {
      hd.update(null);
      return showError(v, e);
    }
    if (v.signal.aborted) return;
    const quote = quoteFromBars(d.bars);
    const lastBar = d.bars.filter((b) => b.close != null).at(-1);
    hd.update(quote ? { ...quote, currency: d.security?.currency ?? null, source: d.sources.join(" + "), ingested: d.ingested_at ?? null, open: lastBar?.open, high: lastBar?.high, low: lastBar?.low } : null);
    const notes: string[] = [];
    const bars = (data: PricesV1, field: Prefs["field"], k = 1) => data.bars.flatMap((b) => {
      const close = field === "adjusted" ? b.adj_close : b.close;
      return close == null ? [] : [{ date: b.date, close: close * k }];
    });
    const wanted = p.currency && p.currency !== "local" ? p.currency : undefined;
    // Cents ("USX") are converted from their major currency; in the local currency they stay in cents.
    const [major, cents] = majorCurrency(d.security?.currency);
    const curr = wanted ? major : d.security?.currency;
    const target = wanted ?? curr ?? undefined;
    const wantsSpread = p.spread && !!p.comparison;
    let all = bars(d, p.field, unitFactor(sec, p.unit) * (wanted ? cents : 1));
    let spreadApplied = false;
    let currency = curr;
    try {
      const fx = await seasFx(v, curr, target, all[0]?.date);
      if (fx) {
        all = all.flatMap((b) => {
          const factor = fx(b.date);
          return factor ? [{ ...b, close: b.close * factor }] : [];
        });
        currency = target;
      }
    } catch {
      notes.push(t("Histórico da moeda indisponível: mostrando a moeda local.", "Currency history unavailable. Showing local currency."));
      if (wanted) all = bars(d, p.field, unitFactor(sec, p.unit));
      currency = d.security?.currency;
    }
    if (wantsSpread) {
      try {
        if (!other || !currency || !other.security?.currency) throw new Error("Spread unavailable");
        // Same currency as the security unless "unconverted": cents become the major currency on both sides of the conversion.
        const raw = p.compCurrency === "local" || other.security.currency === currency;
        const [oCur, oCents] = majorCurrency(other.security.currency), [cCur, cCents] = majorCurrency(currency);
        const fx = raw ? undefined : await seasFx(v, oCur, cCur ?? undefined, all[0]?.date);
        const b = new Map(bars(other, p.comparisonField, unitFactor(p.comparison!, p.compUnit) * (raw ? 1 : oCents / cCents)).map((x) => [x.date, x.close]));
        const joined = all.flatMap((x) => {
          const rhs = b.get(x.date), factor = fx ? fx(x.date) : 1;
          return rhs === undefined || !factor ? [] : [{ ...x, close: x.close - rhs * factor }];
        });
        if (!joined.length) throw new Error("No shared trading dates");
        all = joined;
        spreadApplied = true;
      } catch { notes.push(t("Spread indisponível: mostrando só o ativo principal.", "Spread unavailable. Showing the primary security.")); }
    }
    if (v.signal.aborted) return;
    const normalized = !!p.norm && !spreadApplied;
    const indexed = p.base === "index";
    const baseLevel = p.baseValue ?? 100;
    const baseIndex = indexed ? baseLevel : 0;
    const norming = (close: number, base: number) => (indexed ? (close / base) * baseLevel : (close / base - 1) * 100);
    if (!all.length) {
      return emptyState(v, `Sem histórico de preços para ${sec}${d.errors?.length ? ` — ${d.errors[0]}` : ""}`,
        `No price history for ${sec}${d.errors?.length ? ` — ${d.errors[0]}` : ""}`, [`${sec} CHART`]);
    }
    const lastDate = all.at(-1)!.date;
    const Y = p.ending ?? +lastDate.slice(0, 4);
    year.value = String(Y);
    const selectedEnd = previousBar(all, `${Y}-12-31`, true)?.date ?? lastDate;
    const endMD = p.trailing ? selectedEnd.slice(5) : "12-31";
    const startMD = p.trailing ? endMD : "01-01";
    const referenceEnd = p.trailing && endMD < "02-29" ? REF + 1 : REF;
    const commonTime = (value: string, y: number) => `${referenceEnd + (+value.slice(0, 4) - y)}${value.slice(4)}`;
    const firstDate = all[0].date;
    // Weekly: the last close of each 7-day block counted from 1 Jan, so no point crosses into another year.
    const pick = (ys: typeof all) => {
      if (freq === "DAILY") return ys;
      const out: typeof all = [];
      let last = -1;
      for (const b of ys) {
        const doy = Math.floor((Date.parse(`${b.date}T00:00:00Z`) - Date.UTC(+b.date.slice(0, 4), 0, 1)) / 864e5);
        const k = Math.floor(doy / 7);
        if (k === last) out[out.length - 1] = b;
        else { out.push(b); last = k; }
      }
      return out;
    };

    const lines: Line[] = [];
    for (let k = 0; k <= n; k++) {
      const y = Y - k;
      const label = k === 0 ? `${secLabel(sec)} (${p.field === "adjusted" ? t("Fech. ajustado", "Adjusted Close") : t("Último preço", "Last Price")}) ${y}` : String(y);
      const line: Line = { key: String(y), label, color: k === 0 ? nowColor() : pastColor(k), width: k === 0 ? 2 : 1, pts: [], last: null, issues: [] };
      lines.push(line);
      const lower = `${p.trailing ? y - 1 : y}-${startMD}`, upper = `${y}-${endMD}`;
      const ys = all.filter((b) => (p.trailing ? b.date > lower : b.date >= lower) && b.date <= upper);
      if (!ys.length) {
        line.issues.push(t(`${y}: sem dados (histórico desde ${date(firstDate)})`, `${y}: no data (history starts ${date(firstDate)})`));
        continue;
      }
      const prev = previousBar(all, lower, p.trailing);
      const baseOk = !!prev && Date.parse(lower) - Date.parse(prev.date) < 184 * 86_400_000;
      const base = baseOk ? prev!.close : ys[0].close;
      if (!baseOk && normalized) line.issues.push(t(`${y}: normalizado a partir de ${date(ys[0].date)}`, `${y}: normalized from ${date(ys[0].date)}`));
      if (k > 0 && Date.parse(upper) - Date.parse(ys.at(-1)!.date) > 17 * 86_400_000) line.issues.push(t(`${y}: dados até ${date(ys.at(-1)!.date)}`, `${y}: data through ${date(ys.at(-1)!.date)}`));
      const pts = pick(ys).filter((b) => p.trailing || (b.date.slice(5) >= (p.from ?? "01-01") && b.date.slice(5) <= (p.to ?? "12-31")))
        .map((b) => ({ time: commonTime(b.date, y), value: normalized && base ? norming(b.close, base) : b.close }));
      if (normalized && baseOk && base && pts.length && !p.trailing && (!p.from || p.from === "01-01") && pts[0].time > `${REF}-01-01`)
        pts.unshift({ time: `${REF}-01-01`, value: baseIndex });
      line.pts = pts;
      line.last = pts.at(-1)?.value ?? null;
      line.months = Array.from({ length: 12 }, (_, i) => {
        const mm = String(i + 1).padStart(2, "0");
        const ysMonth = ys.filter((b) => b.date.slice(5, 7) === mm);
        if (!ysMonth.length) return null;
        const previous = previousBar(all, ysMonth[0].date)?.close;
        return spreadApplied && previous !== undefined ? ysMonth.at(-1)!.close - previous
          : previous ? 100 * (ysMonth.at(-1)!.close / previous - 1) : null;
      });
    }
    // Average of the previous years: on each day, the mean of every year that has started (values carried forward).
    const band: { time: string; high: number; low: number }[] = [];
    if (avg || p.envelope) {
      const past = lines.slice(1).filter((l) => l.pts.length);
      const times = [...new Set(past.flatMap((l) => l.pts.map((x) => x.time)))].sort();
      const pts: Pt[] = [];
      for (const tm of times) {
        const vals = past.filter((l) => l.pts[0].time <= tm && l.pts.at(-1)!.time >= tm)
          .map((l) => valueAt(l.pts, tm)).filter((x): x is number => x != null);
        if (vals.length >= Math.min(2, past.length)) {
          pts.push({ time: tm, value: vals.reduce((s, x) => s + x, 0) / vals.length });
          band.push({ time: tm, high: Math.max(...vals), low: Math.min(...vals) });
        }
      }
      lines.push({ key: "avg", label: `${t("Média", "Average")} [${Y - n}-${Y - 1}]`, color: avgColor(), width: 1, dashed: true, pts,
        last: pts.length ? pts[pts.length - 1].value : null, issues: past.length < n ? [t(`média sobre ${past.length} de ${n} anos`, `average over ${past.length} of ${n} years`)] : [] });
    }
    const annual = lines.filter((l) => l.months);
    // Added securities: their own line of the year on screen, on the left scale while the prices are not normalised.
    extras.forEach((x, i) => {
      const own = x.d ? bars(x.d, p.field) : [];
      const lower = `${p.trailing ? Y - 1 : Y}-${startMD}`, upper = `${Y}-${endMD}`;
      const ys = own.filter((b) => (p.trailing ? b.date > lower : b.date >= lower) && b.date <= upper);
      const line: Line = { key: `x:${x.id}`, label: `${secLabel(x.id)} ${Y}`, color: cssVar(`--series-${((i + 6) % 8) + 1}`), width: 1, pts: [], last: null, issues: [], left: !normalized };
      if (!ys.length) line.issues.push(x.error ?? t(`${secLabel(x.id)}: sem dados em ${Y}`, `${secLabel(x.id)}: no data in ${Y}`));
      const prev = previousBar(own, lower, p.trailing)?.close ?? ys[0]?.close;
      line.pts = pick(ys).filter((b) => p.trailing || (b.date.slice(5) >= (p.from ?? "01-01") && b.date.slice(5) <= (p.to ?? "12-31"))).map((b) => ({ time: commonTime(b.date, Y), value: normalized && prev ? norming(b.close, prev) : b.close }));
      line.last = line.pts.at(-1)?.value ?? null;
      lines.push(line);
    });
    if (p.envelope && band.length) {
      lines.splice(1, n);
      for (const [key, label] of [["high", `${t("Máx.", "High")} [${Y - n}-${Y - 1}]`], ["low", `${t("Mín.", "Low")} [${Y - n}-${Y - 1}]`]] as const) {
        const pts = band.map((b) => ({ time: b.time, value: b[key] }));
        lines.push({ key, label, color: cssVar("--chart-ma50", "#b0b0b0"), width: 1, pts, last: pts.at(-1)!.value, issues: [] });
      }
    }

    // ---- chart
    const root = el("div", { class: "seas" });
    const chartWrap = el("div", { class: "seas-chart" });
    const box = el("div", { class: "seas-box" });
    const legend = el("div", { class: "seas-legend" });
    chartWrap.append(box, legend);
    const issues = lines.flatMap((l) => l.issues);
    fill(v.body, root);
    root.append(p.heat ? heatTable(annual, spreadApplied) : chartWrap, el("div", { class: "seas-years" },
      `${p.trailing ? t("Últimos 12 meses", "Trailing 12 months") : t("Ano civil", "Calendar year")} · ${Y} · ${normalized ? indexed ? `${t("Base", "Base")} ${num(baseLevel, 0)}` : t("Variação %", "Percent change") : `${currency === "USX" ? "US¢" : currency ?? t("Unidade local", "Local units")}${units ? ` / ${p.unit ?? units.quote}` : ""}`}`));
    if (notes.length) root.append(el("div", { class: "seas-note" }, notes.join(" · ")));
    if (issues.length) root.append(el("div", { class: "seas-note" }, `${t("Incompleto", "Incomplete")}: ${issues.join(" · ")}`));
    if (sig) root.append(el("div", { class: "seas-note" }, t("A significância usa os retornos do ativo principal.", "Significance uses the primary security’s calendar returns.")),
      sigPanel(v, sec, freq, p.sigYears, (sigYears) => go({ sigYears })));
    const chart = p.heat ? null : makeChart(v, box);
    ccBtn.disabled = !chart;
    if (chart) {
    chart.applyOptions({
      timeScale: {
        fixLeftEdge: true, fixRightEdge: true, lockVisibleTimeRangeOnResize: true,
        tickMarkFormatter: (time: Time, type: number) => (type <= 1 ? monShort(md(time)[0]) : ""),
      },
      rightPriceScale: { scaleMargins: { top: 0.06, bottom: 0.2 } },
      leftPriceScale: { visible: lines.some((l) => l.left && l.pts.length) },
      localization: { locale: loc(), priceFormatter: (x: number) => num(x, 2), timeFormatter: (time: Time) => dayLabel(time) },
    });
    // Older years first so the current year draws on top.
    for (const l of [...lines].reverse()) {
      if (!l.pts.length) continue;
      l.series = chart.addSeries(LineSeries, {
        color: l.color, lineWidth: l.width, lineStyle: l.dashed ? 2 : 0, priceLineVisible: false, lastValueVisible: true,
        crosshairMarkerVisible: true, crosshairMarkerRadius: 3, priceScaleId: l.left ? "left" : "right", priceFormat: { type: "price", precision: 2, minMove: 0.01 },
      });
      l.series.setData(l.pts.map((x) => ({ time: x.time as Time, value: x.value })));
    }
    if (p.envelope && band.length) {
      const edge = lines.find((l) => l.key === "high")!;
      const bandFill = cssVar("--text-muted");
      edge.series?.attachPrimitive({ paneViews: () => [{
        zOrder: () => "bottom",
        renderer: () => ({ draw: (target) => target.useMediaCoordinateSpace(({ context }) => {
          if (hidden.has("high") || hidden.has("low") || !edge.series) return;
          const xs = band.flatMap((b) => {
            const x = chart.timeScale().timeToCoordinate(b.time);
            const top = edge.series!.priceToCoordinate(b.high), bottom = edge.series!.priceToCoordinate(b.low);
            return x == null || top == null || bottom == null ? [] : [{ x, top, bottom }];
          });
          if (!xs.length) return;
          context.save();
          context.globalAlpha = 0.45;
          context.fillStyle = bandFill;
          context.beginPath();
          context.moveTo(xs[0].x, xs[0].top);
          for (const point of xs) context.lineTo(point.x, point.top);
          for (const point of [...xs].reverse()) context.lineTo(point.x, point.bottom);
          context.closePath();
          context.fill();
          context.restore();
        }) }),
      }] });
    }
    // A full Jan..Dec axis even early in the year: the past years cover it; fit everything.
    chart.timeScale().fitContent();

    // ---- legend: "Normalized" + one item per line (hover reads every line on the same date)
    const norm = el("span", { class: "seas-norm" });
    const vals = new Map<string, HTMLElement>();
    const items = lines.map((l) => {
      const val = el("span", { class: "seas-val" });
      vals.set(l.key, val);
      const item = el("span", { class: "seas-item", title: [l.label, ...l.issues].join("\n"),
        onclick: () => toggle(l.key) },
        el("i", { class: `seas-sw ${l.dashed ? "dash" : ""}`, style: l.dashed ? {} : { background: l.color } }),
        l.label, l.issues.length && l.pts.length ? el("span", { class: "seas-inc", title: l.issues.join("\n") }, "*") : null, val);
      if (!l.pts.length) item.classList.add("off");
      return item;
    });
    legend.append(norm, ...items);
    const paintLegend = (time?: string) => {
      norm.textContent = time
        ? `${normalized && !indexed ? t("Variação % em", "Change % on") : t("Valores em", "Values on")} ${dayLabel(time)}`
        : normalized ? (indexed ? t(`Base ${num(baseLevel, 0)}`, `Indexed to ${num(baseLevel, 0)}`) : t("Variação %", "Percent change")) : spreadApplied ? `${secLabel(sec)} − ${secLabel(p.comparison!)}` : "";
      for (const l of lines) {
        const x = time ? (l.pts.length && l.pts[0].time <= time ? valueAt(l.pts, time) : null) : l.last;
        vals.get(l.key)!.textContent = l.pts.length ? (normalized && !baseIndex ? signed(x) : num(x)) : t("sem dados", "no data");
      }
    };
    paintLegend();
    chart.subscribeCrosshairMove((param) => {
      if (!param.time || !param.point || param.point.x < 0) return paintLegend();
      const [m, dd] = md(param.time as Time);
      const y = typeof param.time === "string" ? +param.time.slice(0, 4) : typeof param.time === "number"
        ? new Date(param.time * 1000).getUTCFullYear() : param.time.year;
      paintLegend(`${y}-${String(m).padStart(2, "0")}-${String(dd).padStart(2, "0")}`);
    });
    const toggle = (key: string) => {
      const l = lines.find((x) => x.key === key);
      if (!l?.series) return;
      if (hidden.has(key)) hidden.delete(key); else hidden.add(key);
      l.series.applyOptions({ visible: !hidden.has(key) });
      items[lines.indexOf(l)].classList.toggle("off", hidden.has(key));
    };

    const shownSeries = () => lines.find((l) => l.series && !l.left)!.series!;
    if (lines.some((l) => l.series && !l.left)) plotStrip(v, { chart, wrap: chartWrap, box, key: `seas.${sec}`, series: shownSeries, read: (time) => {
      const rows = lines.filter((l) => l.series && !hidden.has(l.key)).flatMap((l): [string, string, string][] => {
        const x = l.pts.length && l.pts[0].time <= time ? valueAt(l.pts, time) : null;
        return x == null ? [] : [[l.label, normalized && !baseIndex ? signed(x) : num(x), l.color]];
      });
      return rows.length ? { head: dayLabel(time), rows } : null;
    } });

    // ---- Chart Content: checkboxes per line. One popup per render; the button toggles it and an outside click
    // closes it, and every way of closing also drops the outside-click handler.
    let pop: HTMLElement | null = null;
    /** "Add security": its line of the year on screen joins the chart. */
    const addSecurity = (close: () => void) => {
      const inp = el("input", { class: "seas-field", placeholder: t("Incluir ativo…", "Add security…"), "aria-label": t("Incluir ativo", "Add security") }) as HTMLInputElement;
      inp.addEventListener("keydown", (e) => {
        e.stopPropagation();
        if (e.key === "Escape") close();
        if (e.key !== "Enter") return;
        const [ticker = "", market] = inp.value.trim().toUpperCase().split(/\s+/);
        if (!ticker) return;
        const id = withMarket(ticker, market)[0];
        close();
        go({ extra: [...new Set([...(p.extra ?? []), id])].slice(0, 4) });
      });
      return inp;
    };
    const outside = (e: MouseEvent) => {
      if (pop?.contains(e.target as Node) || ccBtn.contains(e.target as Node)) return;
      closePop();
    };
    const closePop = () => {
      pop?.remove();
      pop = null;
      ccBtn.classList.remove("open");
      document.removeEventListener("mousedown", outside);
    };
    v.onDispose(closePop);
    ccBtn.addEventListener("click", () => {
      if (pop?.isConnected) return closePop();
      closePop();
      pop = el("div", { class: "seas-pop" },
        ...lines.filter((l) => l.series).map((l) => {
          const box = el("input", { type: "checkbox" }) as HTMLInputElement;
          box.checked = !hidden.has(l.key);
          box.addEventListener("change", () => toggle(l.key));
          const own = l.key.startsWith("x:") ? l.key.slice(2) : null;
          return el("label", {}, box, el("i", { class: `seas-sw ${l.dashed ? "dash" : ""}`, style: l.dashed ? {} : { background: l.color } }), l.label,
            own ? el("button", { type: "button", class: "btn sm", title: t("Tirar o ativo", "Remove the security"), onclick: () => { closePop(); go({ extra: (p.extra ?? []).filter((x) => x !== own) }); } }, "×") : null);
        }), el("hr", {}), addSecurity(closePop));
      const r = ccBtn.getBoundingClientRect();
      Object.assign(pop.style, { top: `${r.bottom + 2}px`, left: `${Math.max(4, Math.min(r.right - 200, innerWidth - 210))}px` });
      document.body.append(pop);
      ccBtn.classList.add("open");
      setTimeout(() => { if (pop) document.addEventListener("mousedown", outside); });
    });
    }

    const s = d.security ?? {};
    v.subtitle([s.name ?? sec, currency, t(`${n} anos anteriores`, `${n} historical years`)].filter(Boolean).join(" · "));
    const srcs: string[] = d.sources ?? [];
    // Index / commodity / FX series (also bare aliases such as CDI or BRENT) are not share prices: no dividend caveat.
    const cls = String(s.market ?? s.class ?? "");
    const macro = cls ? ["INDEX", "CMDTY", "FX"].includes(cls) : /\.(IDX|CMD|FX)$/.test(sec);
    v.status({
      source: srcs.join(", ") || undefined, ingested: d.ingested_at,
      base: [normalized ? (indexed ? `Base ${num(baseLevel, 0)}` : t("Variação %", "Percent change")) : spreadApplied ? t("Spread de preços", "Price spread") : t("Nível de preço", "Price level"),
        !macro ? t("preço de fechamento, sem proventos", "closing price, no dividends") : null,
        freq === "WEEKLY" ? t("semanal", "weekly") : t("diário", "daily")].filter(Boolean).join(" · "),
      ...sourceBadge(srcs[0], d.ingested_at, 24 * 60),
    });
    v.setExport(() => ({
      name: `sazonalidade_${sec}`,
      header: p.heat ? [t("Ano", "Year"), t("Mês", "Month"), spreadApplied ? t("Variação do spread", "Spread change") : t("Retorno (%)", "Return (%)")] : [t("Linha", "Line"), t("Mês-dia", "Month-day"), t("Valor", "Value")],
      rows: p.heat ? annual.flatMap((l) => (l.months ?? []).map((x, i) => [l.label, monShort(i + 1), x]))
        : lines.flatMap((l) => l.pts.map((x) => [l.label, x.time.slice(5), +x.value.toFixed(4)])),
    }), { manifests: [d.manifest, ...(spreadApplied && other ? [other.manifest] : [])] });
  },
});

function heatTable(lines: Line[], spread: boolean) {
  const byYear = lines.filter((line) => line.months);
  const rows = byYear.map((line) => el("tr", {}, el("th", { scope: "row" }, line.label),
    ...line.months!.map((x) => {
      const cell = el("td", { class: x === null ? "" : x > 0 ? "up" : x < 0 ? "down" : "" }, x == null ? "—" : signed(x));
      if (x != null) cell.style.setProperty("--heat", `${Math.min(72, 14 + Math.abs(x) * 3.5)}%`);
      return cell;
    })));
  return el("div", { class: "seas-heat" }, el("table", { class: "grid" },
    el("caption", {}, spread ? t("Variação mensal do spread", "Monthly spread change") : t("Retorno mensal (%)", "Monthly return (%)")),
    el("thead", {}, el("tr", {}, el("th", { scope: "col" }, t("Ano", "Year")),
      ...Array.from({ length: 12 }, (_, i) => el("th", { scope: "col" }, monShort(i + 1))))),
    el("tbody", {}, ...rows)));
}

// ------------------------------------------------------------------ significance (worker seasstats.py)

const SIG_YEARS = [10, 15, 20, 30];
const sgn = (x: number | null | undefined, d: number) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x * 100, d)}%`);
const pv = (x: number | null | undefined) => (x == null ? "—" : x < 0.001 ? t("<0,001", "<0.001") : num(x, 3));

/** Strip under the chart: per-month (and per-weekday when daily) mean, median, % up, t, p, Holm p, vs-rest and the
 *  bootstrap CI; ● = Holm p < 5% vs zero, ○ = vs the other groups. Loads after the chart, which never waits for it. */
function sigPanel(v: View, sec: string, freq: "DAILY" | "WEEKLY", years: number, setYears: (y: number) => void): HTMLElement {
  const box = el("div", { class: "seas-sig" }, el("div", { class: "seas-sig-h" }, t("calculando significância…", "computing significance…")));
  const yrSel = el("select", { class: "seas-sig-yr", title: t("Anos de histórico para a estatística", "Years of history for the statistics"),
    onchange: (e: Event) => setYears(+(e.target as HTMLSelectElement).value) },
    ...SIG_YEARS.map((y) => el("option", { value: String(y) }, t(`${y} anos`, `${y} years`)))) as HTMLSelectElement;
  yrSel.value = String(years);
  const now = new Date();
  const curDay = now.getDay() - 1;  // 0 = Monday, as the worker
  api(`/api/seas/sig/${encodeURIComponent(sec)}?${qs({ years })}`, { signal: v.signal }).then((d: any) => {
    const sigM = d.months.filter((r: any) => r.sig || r.sig_vs);
    const sigD = freq === "DAILY" ? d.weekdays.filter((r: any) => r.sig || r.sig_vs) : [];
    const an = d.months_anova ?? {};
    box.replaceChildren(
      el("div", { class: "seas-sig-h" },
        el("b", {}, t("Significância", "Significance")),
        yrSel,
        el("span", {}, `${d.first ?? "—"} → ${d.last ?? "—"} · ${d.n_months} ${t("meses", "months")}${freq === "DAILY" ? ` · ${d.n_days} ${t("pregões", "sessions")}` : ""}`),
        el("span", { title: t("ANOVA de um fator: as 12 médias mensais são iguais?", "One-way ANOVA: are the 12 monthly means equal?") },
          `ANOVA p ${pv(an.p)}`),
        el("span", { class: sigM.length || sigD.length ? "seas-sig-yes" : "" },
          sigM.length || sigD.length
            ? `${t("Significativos (Holm 5%)", "Significant (Holm 5%)")}: ${[...sigM, ...sigD].map((r: any) => t(r.pt, r.en)).join(", ")}`
            : t("Nenhum mês significativo após Holm (5%)", "No month significant after Holm (5%)"))),
      el("div", { class: "seas-sig-grid" },
        groupTable(d.months, now.getMonth() + 1, 2),
        freq === "DAILY" ? groupTable(d.weekdays, curDay, 3) : null),
      el("div", { class: "seas-sig-note" },
        el("span", { class: "seas-sig-dot" }), t(" p de Holm < 5% contra zero · ", " Holm p < 5% vs zero · "),
        el("span", { class: "seas-sig-dot vs" }), t(" contra os demais (Welch) · ", " vs the rest (Welch) · "),
        t(d.method?.pt ?? "", d.method?.en ?? ""),
        d.adjusted ? "" : t(" Fechamento sem proventos, como o gráfico.", " Closing price without dividends, as the chart.")));
  }).catch((e) => {
    if ((e as any)?.name === "AbortError") return;
    box.replaceChildren(el("div", { class: "seas-sig-h" }, el("b", {}, t("Significância", "Significance")), yrSel,
      el("span", { class: "seas-sig-err" }, e instanceof Error ? e.message : String(e))));
  });
  return box;
}

function groupTable(rows: any[], current: number, digits: number): HTMLTableElement {
  const mark = (r: any) => (r.sig || r.sig_vs ? "on" : "");
  const head = el("tr", {}, el("th", {}, ""), ...rows.map((r) => el("th", {
    class: [r.id === current ? "cur" : "", mark(r)].join(" "),
    title: `${t(r.pt, r.en)} · n ${r.n}${r.first_year ? ` (${r.first_year}–${r.last_year})` : ""}`,
  }, t(r.pt, r.en), r.sig ? el("span", { class: "seas-sig-dot" }) : null, r.sig_vs ? el("span", { class: "seas-sig-dot vs" }) : null)));
  const cs = (x: number | null | undefined) => (x == null ? "" : x > 0 ? "up" : x < 0 ? "down" : "");
  const line = (label: string, title: string, cell: (r: any) => [string, string?]) =>
    el("tr", {}, el("th", { scope: "row", title }, label), ...rows.map((r) => {
      const [txt, cls] = cell(r);
      return el("td", { class: [cls ?? "", mark(r)].join(" ") }, txt);
    }));
  return el("table", { class: "seas-sig-t" }, el("thead", {}, head), el("tbody", {},
    line(t("Média", "Mean"), t("Retorno médio", "Mean return"), (r) => [sgn(r.mean, digits), cs(r.mean)]),
    line(t("Mediana", "Median"), t("Retorno mediano", "Median return"), (r) => [sgn(r.median, digits), cs(r.median)]),
    line(t("% alta", "% up"), t("Parcela de retornos > 0", "Share of returns > 0"), (r) => [r.hit == null ? "—" : `${num(r.hit * 100, 0)}%`]),
    line("t", t("t de Student contra zero", "Student t vs zero"), (r) => [r.t == null ? "—" : num(r.t, 2)]),
    line("p", t("p bicaudal contra zero, sem ajuste", "Two-sided p vs zero, unadjusted"), (r) => [pv(r.p)]),
    line("p Holm", t("p contra zero ajustado por Holm entre os grupos", "p vs zero, Holm-adjusted across the groups"), (r) => [pv(r.p_holm), r.sig ? "strong" : ""]),
    line(t("vs demais", "vs rest"), t("Diferença para a média dos demais grupos · p de Welch ajustado por Holm", "Difference to the other groups' mean · Holm-adjusted Welch p"),
      (r) => [r.diff_vs == null ? "—" : `${sgn(r.diff_vs, digits)} · ${pv(r.p_vs_holm)}`, r.sig_vs ? "strong" : ""]),
    line("IC 95%", t("Intervalo de confiança da média por bootstrap (semente fixa)", "Bootstrap confidence interval of the mean (fixed seed)"),
      (r) => [r.ci_lo == null ? "—" : `${sgn(r.ci_lo, digits)} … ${sgn(r.ci_hi, digits)}`, r.ci_lo > 0 ? "up" : r.ci_hi < 0 ? "down" : ""]),
    line("n", t("Observações", "Observations"), (r) => [String(r.n)])));
}
