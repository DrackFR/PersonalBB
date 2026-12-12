// GFLD, GR, GRET, MGR — graph fields (worker gfields.py): one field of a security over time with its mean and ±1/±2σ
// bands, two fields (or two securities) with ratio and spread, returns from a common start, and several fields of one
// company. Data is composed from PEBD, MGF and the price history; a value that does not exist shows as "—".
// The Bloomberg mnemonic GE is General Electric's ticker, so this screen is GFLD (docs/gfields.md).
import "./gfields.css";
import type { Time } from "lightweight-charts";
import { api, qs } from "../api";
import { register, withMarket } from "../command";
import { date, num, t } from "../format";
import type { MenuItem } from "../menus";
import { pickField } from "../screen";
import type { View } from "../types";
import { el, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { withBar } from "./actbar";
import {
  addBands, addLine, fieldLabel, FIELDS, fmtUnit, FREQ_TAILS, legend, parseTails, statsStrip, unitChart, YEAR_TAILS,
  type Levels, type Pt, type Stats, type Unit,
} from "./gfkit";

interface Series {
  ticker: string; field: string; pt: string; en: string; unit: Unit; daily: boolean; points: (Pt & { derived?: boolean })[];
  stats?: Stats; levels?: Levels; current_date?: string; currency?: string; source?: string; error?: string;
  warnings?: [string, string][]; reasons?: Record<string, number>;
}
interface Graph { ticker: string; name?: string | null; years: number; freq: string; fields: string[]; series: Series[] }

const LINE = "--chart-line";
const MGR_DEFAULT = ["pe", "evebitda", "dy", "roe", "net_margin", "net_debt_ebitda"];
const COMPARE_TOKENS = ["--chart-line", "--series-2", "--series-6", "--series-4", "--series-3", "--series-5", "--series-8", "--series-1"];

const yearsOf = (y: string) => Number(y.slice(0, -1));
const chip = (label: string, on: boolean, run: () => void, title?: string) =>
  el("button", { type: "button", class: `chip ${on ? "on" : ""}`, "aria-pressed": String(on), title, onclick: run }, label);
const notes = (w: [string, string][] | undefined) => (w ?? []).map((x) => el("div", { class: "note" }, t(...x)));

/** Years and (for per-period fields) Q/A/TTM chips; `keep` = the other tails. */
function periodChips(v: View, keep: string[], years: string, freq: string | null) {
  const set = (y: string, f: string) => v.retail([...keep, y, ...(f !== "TTM" ? [f] : [])]);
  return el("span", { class: "chips" },
    ...YEAR_TAILS.map((y) => chip(y, y === years, () => set(y, freq ?? "TTM"))),
    freq == null ? null : el("span", { class: "tb-gap" }),
    ...(freq == null ? [] : FREQ_TAILS.map((f) => chip(f === "Q" ? t("Trim.", "Qtr") : f === "A" ? t("Ano", "Year") : "12M",
      f === freq, () => set(years, f)))));
}

/** A menu of the fields; `picked` are ticked. */
function fieldMenu(label: string, picked: string[], run: (key: string) => void) {
  return pickField(label, (): MenuItem[] => FIELDS.map(([key]) => ({
    label: fieldLabel(key), checked: picked.includes(key), sep: ["revenue", "gross_margin", "roe"].includes(key), run: () => run(key),
  })));
}

const sourceOf = (list: (string | undefined)[]) => [...new Set(list.filter(Boolean))].join(" · ");

/** One series with its bands in `box`. */
function drawBands(v: View, box: HTMLElement, s: Series) {
  const chart = unitChart(v, box);
  if (s.levels) addBands(v, chart, s.points, s.levels, s.unit);
  addLine(v, chart, s.points, s.unit, { token: LINE, width: 2, last: true });
  chart.timeScale().fitContent();
}

// ---------------------------------------------------------------- GFLD

register({
  name: "GFLD",
  title: ["Gráfico de um campo com bandas", "Graph field with bands"],
  needsSecurity: true,
  tails: ["PRICE", "PE", "PB", "EVEBITDA", "PS", "DY", "NAVPS", "REVENUE", "GROSS_PROFIT", "EBIT", "EBITDA", "NET_INCOME", "EPS", "CFO", "CAPEX",
    "FCF", "DIVIDENDS_PAID", "ASSETS", "EQUITY", "CASH", "DEBT", "NET_DEBT", "GROSS_MARGIN", "EBITDA_MARGIN", "EBIT_MARGIN",
    "NET_MARGIN", "FCF_MARGIN", "REVENUE_GROWTH", "EBITDA_GROWTH", "NI_GROWTH", "EPS_GROWTH", "ROE", "ROIC", "NET_DEBT_EBITDA",
    "PAYOUT", "1Y", "3Y", "5Y", "10Y", "15Y", "Q", "A", "TTM"],
  usage: "<TICKER> GFLD [PE|PB|EVEBITDA|PS|DY|ROE|EBITDA_MARGIN…] [1Y|3Y|5Y|10Y|15Y] [Q|A|TTM]",
  examples: ["PETR4 GFLD PE", "WEGE3 GFLD ROE 10Y", "AAPL.US GFLD EVEBITDA"],
  help: [
    "Um campo de uma empresa ao longo do tempo, com a média, ±1 e ±2 desvios-padrão da janela e o percentil do valor de hoje: P/L, P/VP, EV/EBITDA, P/Receita (mesma conta do PEBD, cada balanço só a partir do dia em que foi entregue), dividend yield de 12 meses, preço, e os fundamentos do MGF (ROE, ROIC, margens, crescimento, dívida líquida/EBITDA, payout…) em trimestre, ano ou 12 meses. Dado que não existe aparece como —. É o \"GE\" do terminal de referência: aqui chama GFLD porque GE é o ticker da General Electric.",
    "One field of a company over time, with the window's mean, ±1 and ±2 standard deviations and today's percentile: P/E, P/B, EV/EBITDA, price/sales (PEBD's computation, each statement only from the day it was filed), 12-month dividend yield, price, and MGF's fundamentals (ROE, ROIC, margins, growth, net debt/EBITDA, payout…) by quarter, year or trailing twelve months. A value that does not exist shows as —. The reference terminal's \"GE\": here it is GFLD because GE is General Electric's ticker.",
  ],
  async render(v) {
    const sec = v.ctx.security!;
    const p = parseTails(v.ctx.tails);
    const field = p.fields[0] ?? "pe";
    const keep = [field.toUpperCase()];
    const periodic = !["price", "pe", "pb", "evebitda", "ps", "dy", "navps"].includes(field);
    v.tool.replaceChildren(withBar(v, { sec, title: t("Gráfico de campo", "Graph field"), fns: [["MGR", t("Vários campos", "Several fields")], ["GR", t("Dois campos ou ativos", "Two fields or securities")], ["PEBD", t("Bandas de preço", "Price bands")]] },
      el("div", { class: "toolbar" }, fieldMenu(fieldLabel(field), [field], (k) => v.retail([k.toUpperCase(), p.years, ...(p.freq !== "TTM" ? [p.freq] : [])])),
        periodChips(v, keep, p.years, periodic ? p.freq : null))));
    loading(v, "CVM / SEC / preço");
    let d: Graph;
    try {
      d = await api<Graph>(`/api/gfields/${encodeURIComponent(sec)}?${qs({ fields: field, years: yearsOf(p.years), freq: p.freq })}`,
        { signal: v.signal, timeoutMs: 300_000 });
    } catch (e) {
      showError(v, e);
      return;
    }
    const s = d.series[0];
    const box = el("div", { class: "gf-chart" });
    fill(v.body, el("div", { class: "gf-page" },
      statsStrip(s.stats!, s.unit, s.current_date),
      legend([[`${fieldLabel(field)}`, LINE], ["μ", "--series-4"], ["±1σ", "--series-8"], ["±2σ", "--series-5"]]),
      box, ...notes(s.warnings)));
    drawBands(v, box, s);
    v.subtitle(`${d.ticker} · ${fieldLabel(field)} · ${p.years}`);
    v.status({ source: s.source ?? "", base: s.currency ?? "", event: s.current_date });
    v.setExport(() => ({ name: `gfld_${d.ticker}_${field}_${p.years}`, header: ["date", field], rows: s.points.map((x) => [x.t, x.v]) }));
  },
});

// ---------------------------------------------------------------- MGR

register({
  name: "MGR",
  title: ["Vários campos com bandas", "Several fields with bands"],
  needsSecurity: true,
  aliases: ["RG"],
  tails: ["PRICE", "PE", "PB", "EVEBITDA", "PS", "DY", "NAVPS", "REVENUE", "GROSS_PROFIT", "EBIT", "EBITDA", "NET_INCOME", "EPS", "CFO", "CAPEX",
    "FCF", "DIVIDENDS_PAID", "ASSETS", "EQUITY", "CASH", "DEBT", "NET_DEBT", "GROSS_MARGIN", "EBITDA_MARGIN", "EBIT_MARGIN",
    "NET_MARGIN", "FCF_MARGIN", "REVENUE_GROWTH", "EBITDA_GROWTH", "NI_GROWTH", "EPS_GROWTH", "ROE", "ROIC", "NET_DEBT_EBITDA",
    "PAYOUT", "1Y", "3Y", "5Y", "10Y", "15Y", "Q", "A", "TTM"],
  usage: "<TICKER> MGR [campos] [1Y|3Y|5Y|10Y|15Y] [Q|A|TTM]",
  examples: ["PETR4 MGR", "ITUB4 MGR PE PB ROE 10Y", "MSFT.US MGR ROIC NET_MARGIN"],
  help: [
    "Até oito campos de uma empresa, um gráfico cada, todos com a média e ±1/±2 desvios-padrão da janela e o percentil de hoje. Sem campos escolhidos: P/L, EV/EBITDA, dividend yield, ROE, margem líquida e dívida líquida/EBITDA. Fundamentos por trimestre, ano ou 12 meses (Q, A, TTM). Um campo sem dado mostra o motivo no lugar do gráfico.",
    "Up to eight fields of one company, one chart each, all with the window's mean, ±1/±2 standard deviations and today's percentile. With none picked: P/E, EV/EBITDA, dividend yield, ROE, net margin and net debt/EBITDA. Fundamentals by quarter, year or trailing twelve months (Q, A, TTM). A field with no data shows why instead of a chart.",
  ],
  async render(v) {
    const sec = v.ctx.security!;
    const p = parseTails(v.ctx.tails);
    const fields = p.fields.length ? p.fields.slice(0, 8) : MGR_DEFAULT;
    const keep = fields.map((x) => x.toUpperCase());
    const toggle = (k: string) => {
      const next = fields.includes(k) ? fields.filter((x) => x !== k) : [...fields, k].slice(-8);
      v.retail([...(next.length ? next : MGR_DEFAULT).map((x) => x.toUpperCase()), p.years, ...(p.freq !== "TTM" ? [p.freq] : [])]);
    };
    v.tool.replaceChildren(withBar(v, { sec, title: t("Campos com bandas", "Fields with bands"), fns: [["MGF", t("Fundamentos com pares", "Fundamentals with peers")], ["GFLD", t("Um campo", "One field")]] },
      el("div", { class: "toolbar" }, fieldMenu(`${t("Campos", "Fields")} (${fields.length})`, fields, toggle), periodChips(v, keep, p.years, p.freq))));
    loading(v, "CVM / SEC / preço");
    let d: Graph;
    try {
      d = await api<Graph>(`/api/gfields/${encodeURIComponent(sec)}?${qs({ fields: fields.join(","), years: yearsOf(p.years), freq: p.freq })}`,
        { signal: v.signal, timeoutMs: 300_000 });
    } catch (e) {
      showError(v, e);
      return;
    }
    const boxes: [HTMLElement, Series][] = [];
    const cards = d.series.map((s) => {
      const name = fieldLabel(s.field);
      if (s.error) return el("section", { class: "gf-card" }, el("header", {}, el("b", {}, name)), el("div", { class: "note" }, "— ", s.error));
      const st = s.stats!;
      const box = el("div", { class: "gf-small" });
      boxes.push([box, s]);
      return el("section", { class: "gf-card", title: (s.warnings ?? []).map((w) => t(...w)).join("\n") },
        el("header", {}, el("b", { class: "gf-open", role: "button", tabindex: 0, onclick: () => v.run(`${sec} GFLD ${s.field.toUpperCase()} ${p.years}`) }, name),
          el("span", {}, `${fmtUnit(st.current, s.unit)} · μ ${fmtUnit(st.mean, s.unit)} · ${st.percentile == null ? "—" : `${num(st.percentile, 0)}%`}`)),
        box);
    });
    fill(v.body, el("div", { class: "gf-grid" }, ...cards));
    for (const [box, s] of boxes) drawBands(v, box, s);
    v.subtitle(`${d.ticker} · ${p.years}`);
    v.status({ source: sourceOf(d.series.map((s) => s.source)), base: t("μ e ±σ da janela", "window μ and ±σ") });
    v.setExport(() => ({
      name: `mgr_${d.ticker}_${p.years}`, header: ["field", "date", "value"],
      rows: d.series.flatMap((s) => s.points.map((x) => [s.field, x.t, x.v])),
    }));
  },
});

// ---------------------------------------------------------------- GR

interface Side { ticker: string; field: string; pt: string; en: string; unit: Unit; currency?: string; source?: string }
interface Pair {
  a: Side; b: Side; years: number; freq: string; dates: string[]; values: { a: (number | null)[]; b: (number | null)[] };
  ratio: (number | null)[]; spread: (number | null)[] | null; ratio_stats: Stats; ratio_levels: Levels;
  spread_stats: Stats | null; spread_levels: Levels | null; warnings: [string, string][];
}

/** "PETR4 GR PE VS VALE3 [PB]" -> {field, other, field2}: field words before VS are A's, after it B's. */
function pairArgs(tails: string[]) {
  const up = tails.map((x) => x.toUpperCase());
  const i = up.indexOf("VS");
  const head = parseTails(i < 0 ? up : up.slice(0, i));
  const tail = parseTails(i < 0 ? [] : up.slice(i + 1));
  let other = tail.others[0] ?? head.others[0];
  if (other) {
    const at = up.indexOf(other);
    const [id] = withMarket(other, up[at + 1]);
    other = id;
  }
  const field = head.fields[0] ?? "pe";
  const field2 = tail.fields[0] ?? head.fields[1];
  const all = parseTails(up);
  return { field, other, field2, years: all.years, freq: all.freq };
}

register({
  name: "GR",
  title: ["Razão e spread de dois campos ou ativos", "Ratio and spread of two fields or securities"],
  needsSecurity: true,
  tails: ["VS", "PRICE", "PE", "PB", "EVEBITDA", "PS", "DY", "NAVPS", "REVENUE", "GROSS_PROFIT", "EBIT", "EBITDA", "NET_INCOME", "EPS", "CFO",
    "CAPEX", "FCF", "DIVIDENDS_PAID", "ASSETS", "EQUITY", "CASH", "DEBT", "NET_DEBT", "GROSS_MARGIN", "EBITDA_MARGIN", "EBIT_MARGIN",
    "NET_MARGIN", "FCF_MARGIN", "REVENUE_GROWTH", "EBITDA_GROWTH", "NI_GROWTH", "EPS_GROWTH", "ROE", "ROIC", "NET_DEBT_EBITDA",
    "PAYOUT", "1Y", "3Y", "5Y", "10Y", "15Y", "Q", "A", "TTM"],
  usage: "<TICKER> GR [campo] [VS <ATIVO> [campo]] [campo 2] [1Y|3Y|5Y|10Y] [Q|A|TTM]",
  examples: ["PETR4 GR PE VS PRIO3", "ITUB4 GR PE PB", "AAPL.US GR PRICE VS MSFT.US"],
  help: [
    "Dois campos da mesma empresa (PETR4 GR PE PB) ou o mesmo campo de duas (PETR4 GR PE VS PRIO3; dá para trocar o campo do segundo depois do VS): as duas séries, a razão A/B e o spread A−B com média e ±1/±2 desvios-padrão e o percentil de hoje. A razão só existe quando B é positivo; o spread só quando unidade e moeda são as mesmas. Campos por período entram em cada data a partir do dia da entrega do balanço. (Spread estatístico de preços: HSN, HSP, SGP.)",
    "Two fields of one company (PETR4 GR PE PB) or one field of two (PETR4 GR PE VS PRIO3; the second field may differ, after VS): both series, the ratio A/B and the spread A−B with mean, ±1/±2 standard deviations and today's percentile. The ratio exists only where B is positive; the spread only where unit and currency match. Per-period fields enter each date from the day their statement was filed. (Statistical price spreads: HSN, HSP, SGP.)",
  ],
  async render(v) {
    const sec = v.ctx.security!;
    const a = pairArgs(v.ctx.tails);
    const rebuild = (field: string, field2: string | undefined, other: string | undefined, years = a.years) => v.retail([
      field.toUpperCase(), ...(other ? ["VS", other] : []), ...(field2 && field2 !== field ? [field2.toUpperCase()] : []),
      years, ...(a.freq !== "TTM" ? [a.freq] : [])]);
    const otherIn = el("input", { class: "field sm gf-other", value: a.other ?? "", spellcheck: "false", placeholder: t("vs ativo", "vs security"),
      "aria-label": t("Segundo ativo", "Second security"),
      onkeydown: (e: KeyboardEvent) => {
        if (e.key === "Enter") rebuild(a.field, a.field2, (e.target as HTMLInputElement).value.trim().toUpperCase() || undefined);
      } });
    v.tool.replaceChildren(withBar(v, { sec, title: t("Razão e spread", "Ratio and spread"), fns: [["GFLD", t("Um campo", "One field")], ["GRET", t("Retornos", "Returns")]] },
      el("div", { class: "toolbar" }, fieldMenu(`A: ${fieldLabel(a.field)}`, [a.field], (k) => rebuild(k, a.field2, a.other)), otherIn,
        fieldMenu(`B: ${fieldLabel(a.field2 ?? a.field)}`, [a.field2 ?? a.field], (k) => rebuild(a.field, k, a.other)),
        el("span", { class: "chips" }, ...YEAR_TAILS.map((y) => chip(y, y === a.years, () => rebuild(a.field, a.field2, a.other, y)))))));
    if (!a.other && (!a.field2 || a.field2 === a.field)) {
      fill(v.body, el("div", { class: "empty" }, t("Escolha um segundo campo ou um segundo ativo (ex.: PETR4 GR PE VS PRIO3).",
        "Pick a second field or a second security (e.g. PETR4 GR PE VS PRIO3).")));
      return;
    }
    loading(v, "CVM / SEC / preço");
    let d: Pair;
    try {
      d = await api<Pair>(`/api/gfields/${encodeURIComponent(sec)}/pair?${qs({ field: a.field, other: a.other, field2: a.field2,
        years: yearsOf(a.years), freq: a.freq })}`, { signal: v.signal, timeoutMs: 300_000 });
    } catch (e) {
      showError(v, e);
      return;
    }
    const name = (s: Side) => `${s.ticker} ${fieldLabel(s.field)}`;
    const top = el("div", { class: "gf-chart" }), mid = el("div", { class: "gf-chart gf-low" }), bot = el("div", { class: "gf-chart gf-low" });
    fill(v.body, el("div", { class: "gf-page" },
      legend([[name(d.a), LINE], [name(d.b), "--series-2"]]), top,
      el("div", { class: "sect" }, t("Razão A / B", "Ratio A / B")), statsStrip(d.ratio_stats, "price"), mid,
      d.spread ? el("div", { class: "sect" }, t("Spread A − B", "Spread A − B")) : null,
      d.spread ? statsStrip(d.spread_stats!, d.a.unit) : null, d.spread ? bot : null,
      ...notes(d.warnings)));
    const pts = (xs: (number | null)[]): Pt[] => d.dates.map((x, i) => ({ t: x, v: xs[i] }));
    const c1 = unitChart(v, top);
    const sameUnit = d.a.unit === d.b.unit;
    if (!sameUnit) c1.applyOptions({ leftPriceScale: { visible: true } });
    addLine(v, c1, pts(d.values.a), d.a.unit, { token: LINE, width: 2, last: true });
    addLine(v, c1, pts(d.values.b), d.b.unit, { token: "--series-2", last: true, scale: sameUnit ? "right" : "left" });
    c1.timeScale().fitContent();
    const c2 = unitChart(v, mid);
    addBands(v, c2, pts(d.ratio), d.ratio_levels, "price");
    addLine(v, c2, pts(d.ratio), "price", { token: LINE, width: 2, last: true });
    c2.timeScale().fitContent();
    if (d.spread) {
      const c3 = unitChart(v, bot);
      addBands(v, c3, pts(d.spread), d.spread_levels!, d.a.unit);
      addLine(v, c3, pts(d.spread), d.a.unit, { token: LINE, width: 2, last: true });
      c3.timeScale().fitContent();
    }
    v.subtitle(`${name(d.a)} / ${name(d.b)} · ${a.years}`);
    v.status({ source: sourceOf([d.a.source, d.b.source]), event: d.dates.at(-1) });
    v.setExport(() => ({
      name: `gr_${d.a.ticker}_${d.a.field}_${d.b.ticker}_${d.b.field}`, header: ["date", "a", "b", "ratio", "spread"],
      rows: d.dates.map((x, i) => [x, d.values.a[i], d.values.b[i], d.ratio[i], d.spread?.[i] ?? null]),
    }));
  },
});

// ---------------------------------------------------------------- GRET

interface Ret {
  ticker: string; field: string; pt: string; en: string; unit: Unit; kind: "pct" | "pp"; source?: string;
  from: string; to: string; last: number | null; points: { t: string; v: number | null; change: number | null }[];
}
interface Rets { start: string; years: number; freq: string; items: Ret[]; errors: { ticker: string; field: string; error: string }[] }

register({
  name: "GRET",
  title: ["Retornos comparados de ativos ou campos", "Compared returns of securities or fields"],
  needsSecurity: true,
  tails: ["PRICE", "PE", "PB", "EVEBITDA", "PS", "DY", "NAVPS", "REVENUE", "GROSS_PROFIT", "EBIT", "EBITDA", "NET_INCOME", "EPS", "CFO", "CAPEX",
    "FCF", "DIVIDENDS_PAID", "ASSETS", "EQUITY", "CASH", "DEBT", "NET_DEBT", "GROSS_MARGIN", "EBITDA_MARGIN", "EBIT_MARGIN",
    "NET_MARGIN", "FCF_MARGIN", "REVENUE_GROWTH", "EBITDA_GROWTH", "NI_GROWTH", "EPS_GROWTH", "ROE", "ROIC", "NET_DEBT_EBITDA",
    "PAYOUT", "1Y", "3Y", "5Y", "10Y", "15Y", "Q", "A", "TTM"],
  usage: "<TICKER> GRET [outros ativos] [campos] [1Y|3Y|5Y|10Y] [Q|A|TTM]",
  examples: ["PETR4 GRET PRIO3 VALE3", "WEGE3 GRET PRICE EPS 10Y", "AAPL.US GRET MSFT.US 3Y"],
  help: [
    "Quanto cada ativo ou campo mudou desde um início comum (o mais recente dos primeiros dados), no mesmo gráfico: preço = retorno total com proventos reinvestidos (a conta do TRA); outros campos = variação em % sobre o valor inicial; margens, ROE e demais percentuais em pontos percentuais. Cada ativo recebe cada campo pedido, até oito linhas. Sem campo, compara o retorno total.",
    "How much each security or field changed from a common start (the latest of their first figures), on one chart: price = total return with distributions reinvested (TRA's computation); other fields = % change from the first value; margins, ROE and other percentages in percentage points. Every security gets every field asked for, up to eight lines. With no field, total return is compared.",
  ],
  async render(v) {
    const sec = v.ctx.security!;
    const p = parseTails(v.ctx.tails);
    const names = [sec, ...p.others.filter((x) => x !== sec)];
    const fields = p.fields.length ? p.fields : ["price"];
    const items = names.flatMap((n) => fields.map((f) => `${n}:${f}`)).slice(0, 8);
    const tails = (others: string[], fs: string[], years: string) => [...others, ...fs.map((x) => x.toUpperCase()), years, ...(p.freq !== "TTM" ? [p.freq] : [])];
    const addIn = el("input", { class: "field sm gf-other", value: p.others.join(" "), spellcheck: "false", placeholder: t("Outros: PRIO3 VALE3", "Others: PRIO3 VALE3"),
      "aria-label": t("Outros ativos", "Other securities"),
      onkeydown: (e: KeyboardEvent) => {
        if (e.key === "Enter") v.retail(tails((e.target as HTMLInputElement).value.toUpperCase().split(/[\s,;]+/).filter(Boolean), fields, p.years));
      } });
    const toggle = (k: string) => {
      const next = fields.includes(k) ? fields.filter((x) => x !== k) : [...fields, k];
      v.retail(tails(p.others, next.length ? next : ["price"], p.years));
    };
    v.tool.replaceChildren(withBar(v, { sec, title: t("Retornos comparados", "Compared returns"), fns: [["TRA", t("Retorno total", "Total return")], ["GR", t("Razão e spread", "Ratio and spread")]] },
      el("div", { class: "toolbar" }, addIn, fieldMenu(`${t("Campos", "Fields")} (${fields.length})`, fields, toggle),
        el("span", { class: "chips" }, ...YEAR_TAILS.map((y) => chip(y, y === p.years, () => v.retail(tails(p.others, fields, y))))))));
    loading(v, "preço / CVM / SEC");
    let d: Rets;
    try {
      d = await api<Rets>(`/api/gret?${qs({ items: items.join(","), years: yearsOf(p.years), freq: p.freq })}`, { signal: v.signal, timeoutMs: 300_000 });
    } catch (e) {
      showError(v, e);
      return;
    }
    const label = (r: Ret) => `${r.ticker} ${r.field === "price" ? t("retorno total", "total return") : fieldLabel(r.field)}`;
    const box = el("div", { class: "gf-chart" });
    const rows = d.items.map((r) => ({ name: label(r), from: r.from, to: r.to, change: r.last, kind: r.kind, ticker: r.ticker }));
    const cols: Col<any>[] = [
      { key: "name", label: t("Série", "Series") },
      { key: "from", label: t("De", "From"), fmt: (x) => date(x) },
      { key: "to", label: t("Até", "To"), fmt: (x) => date(x) },
      { key: "change", label: t("Variação", "Change"), num: true, cls: (x) => (x == null ? "" : x > 0 ? "up" : x < 0 ? "down" : ""),
        fmt: (x, r) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x * 100, 1)}${r.kind === "pp" ? " p.p." : "%"}`) },
    ];
    fill(v.body, el("div", { class: "gf-page" },
      legend(d.items.map((r, i) => [label(r), COMPARE_TOKENS[i % COMPARE_TOKENS.length]])), box,
      table(rows, cols, { sec: (r) => r.ticker }),
      ...d.errors.map((e) => el("div", { class: "note" }, `${e.ticker} ${fieldLabel(e.field)}: ${e.error}`))));
    const chart = unitChart(v, box);
    d.items.forEach((r, i) => addLine(v, chart, r.points.map((x) => ({ t: x.t as string & Time, v: x.change })), "pct",
      { token: COMPARE_TOKENS[i % COMPARE_TOKENS.length], width: i ? 1 : 2, last: true }));
    chart.timeScale().fitContent();
    v.subtitle(`${d.items.map((r) => r.ticker).join(" · ")} · ${p.years}`);
    v.status({ source: sourceOf(d.items.map((r) => r.source)), base: t(`desde ${date(d.start)}`, `since ${date(d.start)}`) });
    v.setExport(() => tableExport("gret", d.items.flatMap((r) => r.points.map((x) => ({ series: label(r), date: x.t, value: x.v, change: x.change }))),
      [{ key: "series", label: "series" }, { key: "date", label: "date" }, { key: "value", label: "value" }, { key: "change", label: "change" }]));
  },
});
