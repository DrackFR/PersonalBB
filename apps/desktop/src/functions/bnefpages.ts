// BNEF's pages behind the side menu: Data, New Energy Outlook, Electric Vehicle Outlook, Energy Transition, Grid & Storage and
// Other Tools | USER (the calculators are in bneftools.ts). Every figure comes from /api/bnef/* with its source and download date.
import { api, qs } from "../api";
import { date, num, t } from "../format";
import type { MenuItem } from "../menus";
import { pickField } from "../screen";
import { load as loadPref, save as savePref } from "../state";
import { el, fill, table, tableExport, type Col } from "../ui";
import { chart, dateText, type ChartSpec } from "./bnefchart";
import { PAGES, unionDates, type Where } from "./bnef-core";
import { errLine, errText, L2, load, loadingLine, srcLine, type Screen } from "./bnefkit";
import { buildTool } from "./bneftools";

const COUNTRY_KEY = "pbb.bnef.country";
const country = (): string => loadPref<string>(COUNTRY_KEY, "BRA");
const signed = (x: number | null | undefined, digits: number, suffix = "") => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, digits)}${suffix}`);
const cls = (x: number | null | undefined) => (x == null || x === 0 ? "" : x > 0 ? "up" : "down");
const when = (iso: string | null | undefined) => (iso ? `${iso.slice(8, 10)}/${iso.slice(5, 7)}/${iso.slice(2, 4)}` : "—");
const h3 = (text: string, extra?: HTMLElement | null) => el("div", { class: "bi-sh bnef-h" }, el("span", {}, text), extra ?? null);
const note = (text: string) => el("div", { class: "bnef-note" }, text);
const scroll = (...kids: (HTMLElement | null)[]) => el("div", { class: "bnef-scroll" }, ...kids);
const line = (...kids: (HTMLElement | string | null)[]) => el("div", { class: "bnef-line" }, ...kids);
const lbl = (pt: string, en: string) => el("span", { class: "bnef-dlbl" }, t(pt, en));

// ------------------------------------------------------------------ one series: title, chart, notes, source

interface SeriesOpts { country?: string; sub?: string; years?: number; months?: number; height?: number; /** last n points only */ last?: number; export?: boolean; title?: boolean }

export function seriesBlock(s: Screen, host: HTMLElement, id: string, o: SeriesOpts = {}): void {
  load<any>(s, host, `/api/bnef/series?${qs({ id, country: o.country, sub: o.sub, years: o.years, months: o.months })}`, t("a série", "the series"), (d) => {
    const waiting = d.status === "loading" && !d.lines.length;
    const lines = o.last ? d.lines.map((l: any) => ({ ...l, points: l.points.slice(-o.last!) })) : d.lines;
    const spec: ChartSpec = { kind: d.kind, lines, unit: L2(d.unit), digits: d.digits, freq: d.freq, height: o.height ?? 230 };
    fill(host,
      o.title === false ? null : h3(`${L2(d.title)} (${L2(d.unit)})`),
      waiting ? loadingLine(t("um arquivo grande (na primeira vez leva cerca de um minuto)", "a large file (about a minute the first time)")) : lines.length ? chart(s.v, spec) : el("div", { class: "bi-empty" }, t("A fonte não tem dados para esta escolha.", "The source has no data for this choice.")),
      d.note ? note(L2(d.note)) : null,
      d.error ? note(`${t("Última atualização falhou", "Last refresh failed")}: ${errText(new Error(d.error))}`) : null,
      srcLine({ source: d.citation ? `${d.source} — ${d.citation}` : d.source, url: d.url, at: d.ingested_at, stale: d.stale, extra: d.updated ? `${t("publicado", "published")} ${d.updated}` : null }));
    if (o.export !== false) {
      const dates = unionDates(lines);
      s.setExport(() => ({ name: `BNEF_${id.replace(/[^A-Za-z0-9]+/g, "_")}`, header: [t("Data", "Date"), ...lines.map((l: any) => `${L2(l.label)} (${L2(d.unit)})`)],
        rows: dates.map((x) => [x, ...lines.map((l: any) => l.points.find((p: any) => p[0] === x)?.[1] ?? null)]) }));
      s.status({ source: d.source, base: L2(d.unit), published: d.updated ?? null, ingested: d.ingested_at, badge: waiting ? "manual" : d.stale ? "stale" : "fresh",
                 badgeText: waiting ? t("baixando", "downloading") : d.stale ? t("desatualizado", "stale") : t("atual", "fresh") });
    }
  }, 90_000);
}

/** A country menu: the picked code is remembered for the next page. */
function countryPick(codes: { id: string; label: [string, string] }[], cur: string, run: (id: string) => void) {
  return pickField(L2(codes.find((c) => c.id === cur)?.label) || cur, () => codes.map((c): MenuItem => ({ label: L2(c.label), checked: c.id === cur, run: () => { savePref(COUNTRY_KEY, c.id); run(c.id); } })));
}

/** Compared countries: the chips (click removes) and the "+" menu. */
function comparePick(codes: { id: string; label: [string, string] }[], cur: string[], set: (x: string[]) => void) {
  const nm = (id: string) => L2(codes.find((c) => c.id === id)?.label) || id;
  return el("span", { class: "bnef-chips" }, ...cur.map((id) => el("button", { type: "button", class: "chip on", title: t("Remover", "Remove"), disabled: cur.length < 2, onclick: () => set(cur.filter((x) => x !== id)) }, `${nm(id)} ×`)),
    cur.length < 6 ? pickField(t("+ país", "+ country"), () => codes.filter((c) => !cur.includes(c.id)).map((c): MenuItem => ({ label: L2(c.label), run: () => set([...cur, c.id]) }))) : null);
}

// ------------------------------------------------------------------ BNEF Data

const chg = (r: any): number | null => (r.value == null || r.prev == null ? null : r.unit[0] === "%" ? r.value - r.prev : r.prev !== 0 ? (r.value / r.prev - 1) * 100 : null);
const chgUnit = (r: any) => (r.unit[0] === "%" ? t(" p.p.", " pp") : "%");
const DEFAULT_COMPARE = ["BRA", "USA", "OWID_WRL"];

function dataPage(s: Screen, host: HTMLElement) {
  const sub = s.where.sub;
  if (sub === "markets") return marketsPage(s, host);
  const handed = /^@([^|]+)\|(.*)$/.exec(s.filters.q); // a chart opened from another page
  let cur = country();
  let compare = handed?.[2] && /^[A-Z_0-9]{3,9}(,|$)/.test(handed[2]) ? handed[2].split(",").slice(0, 6) : [...new Set([cur, ...DEFAULT_COMPARE])];
  let picked = handed?.[1] ?? "";
  let subsys = "SIN";
  const bar = el("div", {});
  const box = el("div", {});
  const fig = el("div", { class: "bnef-fig" });
  fill(host, bar, fig, box);
  let codes: { id: string; label: [string, string] }[] = [];

  const draw = () => {
    if (!picked) { fill(fig, note(t("Clique numa série para abrir o gráfico.", "Click a series to open its chart."))); return; }
    const inner = el("div", {});
    const base = picked.split("#")[0];
    const perCountry = base.startsWith("owid:") || base === "ember:price" || base === "ember:mix";
    const tools = base === "ons:mix"
      ? line(lbl("Subsistema", "Subsystem"), pickField(subsys, () => ["SIN", "SE", "S", "NE", "N"].map((x): MenuItem => ({ label: x, checked: x === subsys, run: () => { subsys = x; draw(); } }))))
      : perCountry && codes.length ? line(lbl("Comparar", "Compare"), comparePick(codes, compare, (x) => { compare = x; draw(); })) : null;
    fill(fig, tools, inner);
    seriesBlock(s, inner, picked, { country: perCountry ? compare.join(",") : undefined, sub: base === "ons:mix" ? subsys : undefined, height: 220 });
  };
  const pick = (r: any) => {
    picked = r.id;
    if (r.columns > 1 && compare[0] !== cur) compare = [cur, ...compare.filter((x) => x !== cur)].slice(0, 6);
    draw();
    host.scrollTo?.({ top: 0 });
  };
  const run = () => load<any>(s, box, `/api/bnef/data?${qs({ country: cur, topic: sub === "all" ? "" : sub })}`, t("o catálogo", "the catalogue"), (d) => {
    codes = d.countries;
    fill(bar, line(lbl("País", "Country"), countryPick(codes, cur, (id) => { cur = id; compare = [...new Set([id, ...compare])].slice(0, 6); run(); draw(); }),
      d.pending ? el("span", { class: "bnef-wait" }, t(`baixando mais ${d.pending} séries…`, `downloading ${d.pending} more series…`)) : null));
    const topic = new Map<string, any>(d.topics.map((x: any) => [x.id, x]));
    const cols: Col<any>[] = [
      { key: "label", label: t("Série", "Series"), fmt: (_, r) => el("span", { class: "bnef-cell" }, L2(r.label)), raw: (r) => L2(r.label), title: (r) => r.error ? errText(new Error(r.error)) : `${r.id}` },
      { key: "unit", label: t("Unidade", "Unit"), fmt: (_, r) => L2(r.unit), raw: (r) => L2(r.unit) },
      { key: "value", label: t("Último", "Last"), num: true, fmt: (x, r) => (r.error ? el("span", { class: "down", title: errText(new Error(r.error)) }, t("erro", "error")) : r.pending ? "…" : x == null ? (r.freq === "A" ? "—" : t("abrir", "open")) : num(x, r.digits)), raw: (r) => r.value },
      { key: "year", label: t("Ano", "Year"), num: true, fmt: (x) => (x == null ? "—" : String(x)) },
      { key: "chg", label: t("Var.", "Chg"), num: true, fmt: (_, r) => { const c = chg(r); return c == null ? "—" : el("span", { class: cls(c) }, signed(c, 1, chgUnit(r))); }, raw: chg },
      { key: "world", label: t("Mundo", "World"), num: true, fmt: (x, r) => (x == null ? "—" : num(x, r.digits)) },
      { key: "topic", label: t("Tema", "Topic"), fmt: (x) => L2(topic.get(x)?.label), raw: (r) => L2(topic.get(r.topic)?.label) },
      { key: "freq", label: "F", fmt: (x) => x, headTitle: t("Frequência: A anual, M mensal, W semanal, D diária", "Frequency: A annual, M monthly, W weekly, D daily") },
      { key: "source", label: t("Fonte", "Source") },
    ];
    const tbl = table(d.rows as any[], cols, { numbered: true, onRow: pick, rowClass: (r) => (r.id === picked ? "sel" : "") });
    fill(box, scroll(tbl), note(t("Séries anuais: o país escolhido e o total mundial. Var. = ano anterior (p.p. quando a unidade é %). Séries com várias colunas mostram a soma.",
      "Annual series: the chosen country and the world total. Chg = previous year (pp when the unit is %). Series with several columns show their sum.")),
      srcLine({ source: "Our World in Data (CC BY 4.0); Ember; ONS; CCEE", at: d.ingested_at, stale: d.stale, url: "https://ourworldindata.org/energy" }));
    if (!picked) {
      s.setExport(() => tableExport("BNEF_DATA", d.rows, cols));
      s.status({ source: "Our World in Data", base: L2(codes.find((c) => c.id === cur)?.label), ingested: d.ingested_at, badge: d.stale ? "stale" : "fresh", badgeText: d.pending ? t("baixando", "downloading") : t("atual", "fresh") });
      draw();
    }
  }, 90_000);
  if (picked) draw();
  run();
}

/** Market and official series the rest of the terminal already charts (SERIES). Ids read live on 2026-11-25. */
const MARKETS: [id: string, pt: string, en: string, unit: string][] = [
  ["YF:ICLN", "ETF iShares Global Clean Energy", "iShares Global Clean Energy ETF", "US$"], ["YF:TAN", "ETF Invesco Solar", "Invesco Solar ETF", "US$"],
  ["YF:LIT", "ETF Global X Lithium & Battery", "Global X Lithium & Battery ETF", "US$"], ["YF:URA", "ETF Global X Uranium", "Global X Uranium ETF", "US$"],
  ["YF:KRBN", "ETF KraneShares Global Carbon", "KraneShares Global Carbon ETF", "US$"], ["YF:BZ=F", "Petróleo Brent (futuro)", "Brent crude (future)", "US$/bbl"],
  ["YF:CL=F", "Petróleo WTI (futuro)", "WTI crude (future)", "US$/bbl"], ["YF:NG=F", "Gás Henry Hub (futuro)", "Henry Hub gas (future)", "US$/MMBtu"],
  ["YF:TTF=F", "Gás TTF (futuro)", "TTF gas (future)", "€/MWh"], ["FRED:PCOALAUUSDM", "Carvão, Austrália", "Coal, Australia", "US$/t"],
  ["IPEA:ONS12_SOL12", "Geração solar no Brasil", "Solar generation, Brazil", "MW"], ["IPEA:ONS12_EOL12", "Geração eólica no Brasil", "Wind generation, Brazil", "MW"],
  ["IPEA:ONS12_HIDR12", "Geração hidráulica no Brasil", "Hydro generation, Brazil", "MW"],
];

function marketsPage(s: Screen, host: HTMLElement) {
  const rows: any[] = MARKETS.map(([id, pt, en, unit]) => ({ id, label: t(pt, en), unit, value: null, prev: null, date: null, source: null, state: "…", ingested: null }));
  const box = el("div", {});
  const cols: Col<any>[] = [
    { key: "label", label: t("Série", "Series") }, { key: "id", label: "ID" }, { key: "unit", label: t("Unidade", "Unit"), fmt: (x, r) => r.su || x },
    { key: "value", label: t("Último", "Last"), num: true, fmt: (x, r) => (x == null ? el("span", { title: r.state }, r.state === "…" ? "…" : "—") : num(x, 2)) },
    { key: "chg", label: t("Var. %", "Chg %"), num: true, fmt: (_, r) => { const c = r.value != null && r.prev ? (r.value / r.prev - 1) * 100 : null; return el("span", { class: cls(c) }, signed(c, 2)); },
      raw: (r) => (r.value != null && r.prev ? (r.value / r.prev - 1) * 100 : null) },
    { key: "date", label: t("Data", "Date"), fmt: (x) => when(x) }, { key: "source", label: t("Fonte", "Source"), fmt: (x, r) => x ?? (r.state === "…" ? "…" : r.state) },
  ];
  const draw = () => fill(box, scroll(table(rows, cols, { numbered: true, kit: false, onRow: (r) => s.v.run(`SERIES ${r.id}`) })),
    note(t("Clique abre a série em SERIES. Var. = última observação contra a anterior.", "Click opens the series in SERIES. Chg = last observation against the one before.")));
  fill(host, h3(t("Séries de mercado e oficiais", "Market and official series")), box);
  draw();
  s.setExport(() => tableExport("BNEF_MARKETS", rows, cols));
  let i = 0;
  const next = async (): Promise<void> => {
    const r = rows[i++];
    if (!r || !s.alive()) return;
    try {
      const d = await api<any>(`/api/series/${encodeURIComponent(r.id)}?years=1`, { signal: s.v.signal, timeoutMs: 45_000 });
      const obs = (d.obs ?? []).filter((x: any) => x.value != null);
      const a = obs[obs.length - 1], b = obs[obs.length - 2];
      Object.assign(r, { value: a?.value ?? null, prev: b?.value ?? null, date: a?.date ?? null, source: d.source ?? null, su: d.unit, state: d.error ? errText(new Error(d.error)) : a ? "ok" : t("sem dados", "no data"), ingested: d.ingested_at });
    } catch (e) { if ((e as any)?.name === "AbortError") return; r.state = errText(e); }
    if (s.alive()) draw();
    return next();
  };
  void Promise.all([next(), next(), next()]).then(() => {
    if (!s.alive()) return;
    const bad = rows.filter((r) => r.value == null).length;
    s.status({ source: "SERIES", base: t(`${rows.length - bad} de ${rows.length} séries`, `${rows.length - bad} of ${rows.length} series`), ingested: rows.map((r) => r.ingested).filter(Boolean).sort()[0] ?? null, badge: bad ? "stale" : "fresh", badgeText: bad ? t(`${bad} sem dados`, `${bad} without data`) : t("atual", "fresh") });
  });
}

// ------------------------------------------------------------------ New Energy Outlook

function neoPage(s: Screen, host: HTMLElement) {
  const sub = s.where.sub;
  if (sub === "history") {
    let cur = country();
    const a = el("div", {}), b = el("div", {}), bar = el("div", {});
    fill(host, bar, a, b, note(t("Histórico apenas. As projeções oficiais estão em Longo prazo (EIA AEO) e Curto prazo (EIA STEO); a IEA e a BNEF não publicam as suas em dados abertos.",
      "History only. Official projections are under Long term (EIA AEO) and Short term (EIA STEO); the IEA and BNEF do not publish theirs as open data.")));
    const run = () => {
      seriesBlock(s, a, "owid:electricity-prod-source-stacked", { country: cur, height: 210 });
      seriesBlock(s, b, "owid:energy-consumption-by-source-and-country", { country: cur, height: 210, export: false });
    };
    api<any>("/api/bnef/data?topic=transport", { signal: s.v.signal, timeoutMs: 60_000 }).then((d) => { if (s.alive()) paintBar(d.countries); }).catch((e) => { if (s.alive() && e?.name !== "AbortError") fill(bar, errLine(e, () => neoPage(s, host))); });
    const paintBar = (codes: any[]) => fill(bar, line(lbl("País", "Country"), countryPick(codes, cur, (id) => { cur = id; paintBar(codes); run(); })));
    run();
    return;
  }
  if (sub === "research") {
    const list = el("div", {});
    fill(host, h3(t("Pesquisa com a palavra \"outlook\" (90 dias; a busca acima troca a palavra)", "Research with the word \"outlook\" (90 days; the search above changes the word)")), list);
    s.research(list, { q: s.filters.q && !s.filters.q.startsWith("@") ? s.filters.q : "outlook", days: 90 });
    return;
  }
  const fig = el("div", { class: "bnef-fig" }), box = el("div", {});
  fill(host, fig, box);
  load<any>(s, box, "/api/bnef/neo", t("as projeções da EIA", "the EIA projections"), (d) => {
    const pick = (r: any) => seriesBlock(s, fig, r.id, { height: 210 });
    if (sub === "steo") {
      const st = d.steo;
      if (!st) { fill(box, errLine(new Error(d.errors?.steo ?? "EIA STEO"), () => neoPage(s, host))); return; }
      const years: string[] = [...new Set<string>(st.rows.flatMap((r: any) => Object.keys(r.years)))].sort();
      const how: Record<string, string> = { mean: t("média", "average"), sum: t("soma", "sum"), last: t("dezembro", "December") };
      const cols: Col<any>[] = [
        { key: "label", label: t("Série", "Series"), fmt: (_, r) => L2(r.label), raw: (r) => L2(r.label) }, { key: "unit", label: t("Unidade", "Unit"), fmt: (_, r) => L2(r.unit), raw: (r) => L2(r.unit) },
        { key: "agg", label: t("Ano =", "Year ="), fmt: (x) => how[x] ?? x },
        ...years.map((y): Col<any> => ({ key: y, label: y >= st.forecast_year ? `${y}E` : y, num: true, headTitle: y >= st.forecast_year ? t("Inclui projeção da EIA", "Includes EIA forecast") : undefined,
          fmt: (_, r) => (r.years[y] == null ? "—" : num(r.years[y], r.digits)), raw: (r) => r.years[y] ?? null, cls: () => (y >= st.forecast_year ? "bnef-fc" : "") }))];
      fill(box, h3(`EIA Short-Term Energy Outlook — ${st.issue}`), scroll(table(st.rows, cols, { numbered: true, onRow: pick, kit: false })),
        note(t(`E = ano com projeção da EIA (a partir de ${dateText(`${st.forecast_from}-01`, "M")}). Anos completos apenas.`, `E = year with EIA forecast (from ${dateText(`${st.forecast_from}-01`, "M")}). Complete years only.`)),
        srcLine({ source: "EIA STEO (domínio público / public domain)", url: st.url, at: st.ingested_at, stale: st.stale, extra: st.issue }));
      s.status({ source: "EIA STEO", published: st.issue, ingested: st.ingested_at, badge: st.stale ? "stale" : "fresh", badgeText: st.stale ? t("desatualizado", "stale") : t("atual", "fresh") });
      pick(st.rows.find((r: any) => r.code === "SOEPGEN_US") ?? st.rows[0]);
      return;
    }
    const a = d.aeo;
    if (!a) { fill(box, errLine(new Error(Object.values(d.errors ?? {})[0] as string ?? "EIA AEO"), () => neoPage(s, host))); return; }
    const years: string[] = [...new Set<string>(a.rows.flatMap((r: any) => Object.keys(r.years)))].sort();
    const cols: Col<any>[] = [
      { key: "label", label: t("Série (EUA)", "Series (US)"), fmt: (_, r) => L2(r.label), raw: (r) => L2(r.label) }, { key: "unit", label: t("Unidade", "Unit") },
      ...years.map((y): Col<any> => ({ key: y, label: y, num: true, fmt: (_, r) => (r.years[y] == null ? "—" : num(r.years[y], 1)), raw: (r) => r.years[y] ?? null })),
      { key: "cagr", label: t("a.a.", "p.a."), num: true, fmt: (x) => el("span", { class: cls(x) }, signed(x == null ? null : x * 100, 2, "%")), raw: (r) => r.cagr }];
    fill(box, h3(`EIA ${a.report} — ${a.case} (${a.released})`), scroll(table(a.rows, cols, { numbered: true, onRow: pick, kit: false })),
      note(t(`Projeção oficial da EIA para os EUA, caso "${a.case}": não é previsão nossa nem da BNEF.`, `The EIA's official projection for the US, "${a.case}" case: neither ours nor BNEF's.`)),
      Object.keys(d.errors ?? {}).filter((k) => k.startsWith("aeo")).length ? note(Object.values(d.errors).map((x) => errText(new Error(x as string))).join(" · ")) : null,
      srcLine({ source: "EIA AEO (domínio público / public domain)", url: a.url, at: a.ingested_at, stale: a.stale, extra: a.released }));
    pick(a.rows.find((r: any) => r.code.includes("RenewableSour")) ?? a.rows[0]);
  }, 90_000);
}

// ------------------------------------------------------------------ Electric Vehicle Outlook

const EV_IDS: Record<string, string> = { share: "owid:electric-car-sales-share", sales: "owid:electric-car-sales", stock: "owid:electric-car-stocks" };

function evoPage(s: Screen, host: HTMLElement) {
  const sub = s.where.sub;
  if (sub === "research") return researchSub(s, host, { sector: "ev" }, t("Pesquisa: veículos elétricos", "Research: electric vehicles"));
  if (sub === "minerals") {
    const blocks = ["owid:lithium-production", "owid:cobalt-production", "owid:graphite-production"].map((id) => ({ id, box: el("div", {}) }));
    fill(host, ...blocks.map((b) => b.box), note(t("Preço de célula de bateria: não há série aberta (a da BNEF é paga e o CSV da OWID é bloqueado).", "Battery cell price: no open series (BNEF's is paid and OWID's CSV is blocked).")));
    blocks.forEach((b, i) => seriesBlock(s, b.box, b.id, { country: "OWID_WRL,CHN,AUS,CHL,ARG,BRA", height: 150, export: i === 0 }));
    return;
  }
  const fig = el("div", { class: "bnef-fig" }), bar = el("div", {}), box = el("div", {});
  fill(host, bar, fig, box);
  let compare = [...new Set([country(), "CHN", "OWID_EU27", "USA", "OWID_WRL"])].slice(0, 6);
  let metric = EV_IDS[sub] ? sub : "share";
  let codes: any[] = [];
  const draw = () => {
    fill(bar, line(lbl("Série", "Series"), pickField({ share: t("Parcela nas vendas (%)", "Share of sales (%)"), sales: t("Vendas (mil)", "Sales (thousand)"), stock: t("Frota (mil)", "Fleet (thousand)") }[metric]!,
      () => (["share", "sales", "stock"] as const).map((k): MenuItem => ({ label: { share: t("Parcela nas vendas (%)", "Share of sales (%)"), sales: t("Vendas (mil)", "Sales (thousand)"), stock: t("Frota (mil)", "Fleet (thousand)") }[k], checked: k === metric, run: () => { metric = k; draw(); } }))),
      lbl("Países", "Countries"), codes.length ? comparePick(codes, compare, (x) => { compare = x; draw(); }) : null));
    seriesBlock(s, fig, EV_IDS[metric], { country: compare.join(","), height: sub === "countries" ? 190 : 300 });
  };
  draw();
  load<any>(s, box, "/api/bnef/evo", t("os países", "the countries"), (d) => {
    codes = d.rows.map((r: any) => ({ id: r.id, label: r.label }));
    draw();
    if (sub !== "countries") { box.replaceChildren(); return; }
    const pair = (k: string, digits: number): Col<any>[] => [
      { key: k, label: { share: t("Parcela %", "Share %"), sales: t("Vendas (mil)", "Sales (k)"), stock: t("Frota (mil)", "Fleet (k)") }[k]!, num: true, fmt: (x, r) => (x == null ? "—" : el("span", { title: String(r[`${k}_year`]) }, num(x, digits))) },
      { key: `${k}_chg`, label: k === "share" ? t("Var. p.p.", "Chg pp") : t("Var. %", "Chg %"), num: true,
        fmt: (_, r) => { const c = delta(r, k); return el("span", { class: cls(c) }, signed(c, 1)); }, raw: (r) => delta(r, k) }];
    const delta = (r: any, k: string) => (r[k] == null || r[`${k}_prev`] == null ? null : k === "share" ? r[k] - r[`${k}_prev`] : r[`${k}_prev`] ? (r[k] / r[`${k}_prev`] - 1) * 100 : null);
    const cols: Col<any>[] = [{ key: "label", label: t("País", "Country"), fmt: (_, r) => L2(r.label), raw: (r) => L2(r.label) }, ...pair("share", 1), ...pair("sales", 1), ...pair("stock", 0),
      { key: "share_year", label: t("Ano", "Year"), num: true, fmt: (x) => (x == null ? "—" : String(x)) }];
    const rows = [...d.rows].sort((a: any, b: any) => (b.share ?? -1) - (a.share ?? -1));
    fill(box, h3(t("Carros elétricos por país (elétricos a bateria e híbridos plug-in)", "Electric cars by country (battery electric and plug-in hybrid)")),
      scroll(table(rows, cols, { numbered: true, onRow: (r) => { compare = [r.id, ...compare.filter((x) => x !== r.id)].slice(0, 6); draw(); } })),
      ...Object.values(d.errors ?? {}).map((x) => note(errText(new Error(x as string)))),
      note(t("Histórico apenas: não há projeção aberta da IEA ou da BNEF neste painel.", "History only: there is no open IEA or BNEF projection here.")),
      srcLine({ source: d.citation ? `Our World in Data — ${d.citation}` : "Our World in Data", url: d.url, at: d.ingested_at, stale: d.stale }));
    s.setExport(() => tableExport("BNEF_EVO", rows, cols));
  }, 90_000);
}

// ------------------------------------------------------------------ Energy Transition

function researchSub(s: Screen, host: HTMLElement, preset: { sector?: string }, title: string) {
  const box = el("div", {});
  fill(host, h3(title), box);
  s.research(box, { ...preset, sector: s.filters.sector || preset.sector });
}

function transitionPage(s: Screen, host: HTMLElement) {
  const sub = s.where.sub;
  if (sub === "research") return researchSub(s, host, { sector: "carbon" }, t("Pesquisa: carbono e finanças climáticas", "Research: carbon and climate finance"));
  if (sub === "europe") {
    const a = el("div", {});
    let codes = ["DEU", "FRA", "ESP", "ITA", "GBR"];
    const all: [string, string, string][] = [["DEU", "Alemanha", "Germany"], ["FRA", "França", "France"], ["ESP", "Espanha", "Spain"], ["ITA", "Itália", "Italy"], ["GBR", "Reino Unido", "United Kingdom"],
      ["NLD", "Países Baixos", "Netherlands"], ["PRT", "Portugal", "Portugal"], ["POL", "Polônia", "Poland"], ["NOR", "Noruega", "Norway"], ["SWE", "Suécia", "Sweden"], ["DNK", "Dinamarca", "Denmark"]];
    const list = all.map(([id, pt, en]) => ({ id, label: [pt, en] as [string, string] }));
    const bar = el("div", {});
    const run = () => { fill(bar, line(lbl("Países", "Countries"), comparePick(list, codes, (x) => { codes = x; run(); }))); seriesBlock(s, a, "ember:price", { country: codes.join(","), height: 280 }); };
    fill(host, bar, a, note(t("Preço médio mensal do mercado do dia seguinte; o mês corrente é parcial.", "Monthly average of the day-ahead market; the current month is partial.")));
    run();
    return;
  }
  if (sub === "investment") {
    const a = el("div", {});
    fill(host, a, note(t("A série aberta termina em 2019: o investimento recente da BNEF (Energy Transition Investment Trends) e da IEA não sai em dados abertos. O mundo é mostrado; países não existem nesta série.",
      "The open series ends in 2019: recent BNEF (Energy Transition Investment Trends) and IEA investment figures are not open data. The world is shown; this series has no countries.")));
    seriesBlock(s, a, "owid:investment-in-renewable-energy-by-technology", { country: "OWID_WRL", height: 280 });
    return;
  }
  let cur = country();
  const bar = el("div", {}), a = el("div", { class: "bnef-fig" }), b = el("div", {});
  fill(host, bar, a, b);
  const bars = (codes: any[]) => fill(bar, line(lbl("País", "Country"), countryPick(codes, cur, (id) => { cur = id; run(); })));
  const run = () => load<any>(s, b, `/api/bnef/transition?${qs({ country: cur })}`, t("os indicadores", "the indicators"), (d) => {
    bars(d.countries);
    if (sub === "mix") { b.replaceChildren(); seriesBlock(s, a, "ember:mix", { country: cur, height: 290, last: 60 }); return; }
    if (sub === "carbon") {
      seriesBlock(s, a, "owid:emissions-weighted-carbon-price", { country: [...new Set([cur, "OWID_EU27", "CHN", "OWID_WRL"])].join(","), height: 200 });
      seriesBlock(s, b, "owid:carbon-tax-trading-coverage", { country: cur, height: 200, export: false });
      return;
    }
    const cols: Col<any>[] = [
      { key: "label", label: t("Indicador", "Indicator"), fmt: (_, r) => L2(r.label), raw: (r) => L2(r.label), title: (r) => (r.error ? errText(new Error(r.error)) : r.id) }, { key: "unit", label: t("Unidade", "Unit"), fmt: (_, r) => L2(r.unit), raw: (r) => L2(r.unit) },
      { key: "value", label: L2(d.label), num: true, fmt: (x, r) => (r.error ? t("erro", "error") : r.pending ? "…" : x == null ? "—" : num(x, r.digits)) }, { key: "year", label: t("Ano", "Year"), num: true, fmt: (x) => (x == null ? "—" : String(x)) },
      { key: "y5", label: t("5 anos antes", "5 years before"), num: true, fmt: (x, r) => (x == null ? "—" : num(x, r.digits)) }, { key: "y10", label: t("10 anos antes", "10 years before"), num: true, fmt: (x, r) => (x == null ? "—" : num(x, r.digits)) },
      { key: "world", label: t("Mundo", "World"), num: true, fmt: (x, r) => (x == null ? "—" : num(x, r.digits)) },
      { key: "rank", label: t("Posição", "Rank"), num: true, headTitle: t("Posição do maior para o menor entre os países do menu, no mesmo ano", "Position from highest to lowest among the countries of the menu, same year"), fmt: (x, r) => (x == null ? "—" : `${x}/${r.of}`) }];
    const pick = (r: any) => seriesBlock(s, a, r.id, { country: [...new Set([cur, "USA", "OWID_WRL"])].join(","), height: 190 });
    fill(b, scroll(table(d.rows, cols, { numbered: true, onRow: pick, kit: false })),
      note(t("Clique num indicador para ver o gráfico. Valores publicados, sem nota nem pontuação.", "Click an indicator for its chart. Published values, no rating or score.")),
      srcLine({ source: "Our World in Data (CC BY 4.0)", at: d.ingested_at, stale: d.stale, url: "https://ourworldindata.org/energy" }));
    pick(d.rows[0]);
  }, 90_000);
  run();
}

// ------------------------------------------------------------------ Grid & Storage (Brazil)

function gridPage(s: Screen, host: HTMLElement) {
  const sub = s.where.sub;
  if (sub === "research") return researchSub(s, host, { sector: "grid" }, t("Pesquisa: redes e transmissão", "Research: power grids"));
  if (sub === "ear" || sub === "cmo") {
    let years = sub === "ear" ? 5 : 3;
    const a = el("div", {}), bar = el("div", {});
    const run = () => {
      fill(bar, line(lbl("Período", "Period"), pickField(t(`${years} anos`, `${years} years`), () => [1, 2, 3, 5, 10].map((y): MenuItem => ({ label: t(`${y} anos`, `${y} years`), checked: y === years, run: () => { years = y; run(); } })))));
      seriesBlock(s, a, `ons:${sub}`, { years, height: 300 });
    };
    fill(host, bar, a);
    run();
    return;
  }
  if (sub === "mix") {
    let sys = "SIN", years = 1;
    const a = el("div", {}), bar = el("div", {});
    const run = () => {
      fill(bar, line(lbl("Subsistema", "Subsystem"), pickField(sys, () => ["SIN", "SE", "S", "NE", "N"].map((x): MenuItem => ({ label: x, checked: x === sys, run: () => { sys = x; run(); } }))),
        lbl("Período", "Period"), pickField(years === 1 ? t("ano corrente", "this year") : t(`${years} anos`, `${years} years`), () => [1, 2, 3].map((y): MenuItem => ({ label: y === 1 ? t("ano corrente", "this year") : t(`${y} anos`, `${y} years`), checked: y === years, run: () => { years = y; run(); } })))));
      seriesBlock(s, a, "ons:mix", { sub: sys, years, height: 300 });
    };
    fill(host, bar, a, note(t("Média diária de MWmed dos dias com ao menos 20 horas publicadas.", "Daily average (MWavg) of the days with at least 20 published hours.")));
    run();
    return;
  }
  if (sub === "pld") return pldPage(s, host);
  if (sub === "curtailment") return curtailPage(s, host);
  if (sub === "pipeline") return pipelinePage(s, host);

  load<any>(s, host, "/api/bnef/grid", t("o sistema elétrico (ONS e CCEE)", "the power system (ONS and CCEE)"), (d) => {
    const go = (x: string) => s.go({ page: "grid", sub: x } as Where);
    const block = (k: string, title: string, subpage: string, body: (x: any) => HTMLElement | null) => {
      const x = d[k];
      const link = el("button", { type: "button", class: "bi-more bnef-lnk", onclick: () => go(subpage) }, t("Mais »", "More »"));
      return el("section", { class: "bnef-card" }, h3(`${title} | `, link),
        x ? body(x) : d.errors?.[k] ? errLine(new Error(d.errors[k]), () => gridPage(s, host)) : loadingLine(),
        x ? srcLine({ source: x.source, url: x.url, at: x.fetched_at, stale: x.stale }) : null);
    };
    const sub2 = (r: any) => L2(r.label);
    const n = (digits: number) => (x: any) => (x == null ? "—" : num(x, digits));
    const diff = (a: string, digits: number): Pick<Col<any>, "fmt" | "raw"> => ({ fmt: (_, r) => { const c = r[a] == null ? null : r.value - r[a]; return el("span", { class: cls(c) }, signed(c, digits)); }, raw: (r) => (r[a] == null ? null : r.value - r[a]) });
    const earCols: Col<any>[] = [{ key: "label", label: t("Subsistema", "Subsystem"), fmt: (_, r) => sub2(r), raw: sub2 }, { key: "value", label: "%", num: true, fmt: n(1) }, { key: "d7", label: "7d", num: true, ...diff("d7", 1) },
      { key: "d30", label: "30d", num: true, ...diff("d30", 1) }, { key: "y1", label: t("1 ano", "1 year"), num: true, ...diff("y1", 1) }, { key: "date", label: t("Data", "Date"), fmt: (x) => when(x) }];
    const cmoCols: Col<any>[] = [{ key: "label", label: t("Subsistema", "Subsystem"), fmt: (_, r) => sub2(r), raw: sub2 }, { key: "value", label: "R$/MWh", num: true, fmt: n(2) }, { key: "w1", label: t("sem. ant.", "prev. week"), num: true, fmt: n(2) },
      { key: "w4", label: t("4 sem.", "4 weeks"), num: true, fmt: n(2) }, { key: "y1", label: t("1 ano", "1 year"), num: true, fmt: n(2) }, { key: "date", label: t("Semana", "Week"), fmt: (x) => when(x) }];
    const pldCols: Col<any>[] = [{ key: "label", label: t("Submercado", "Submarket"), fmt: (_, r) => sub2(r), raw: sub2 }, { key: "value", label: t("Média dia", "Day avg"), num: true, fmt: n(2) }, { key: "min", label: t("Mín.", "Min"), num: true, fmt: n(2) },
      { key: "max", label: t("Máx.", "Max"), num: true, fmt: n(2) }, { key: "d1", label: t("Véspera", "Day before"), num: true, fmt: n(2) }, { key: "month", label: t("Média mês", "Month avg"), num: true, fmt: n(2) }, { key: "date", label: t("Dia", "Day"), fmt: (x) => when(x) }];
    const mixCols: Col<any>[] = [{ key: "label", label: t("Fonte", "Source"), fmt: (_, r) => sub2(r), raw: sub2 }, { key: "value", label: "MWmed", num: true, fmt: n(0) }, { key: "share", label: "%", num: true, fmt: (x) => (x == null ? "—" : num(x * 100, 1)) },
      { key: "share_y1", label: t("% 1 ano antes", "% a year before"), num: true, fmt: (x) => (x == null ? "—" : num(x * 100, 1)) }];
    const plain = { kit: false as const, sortable: false };
    fill(host, el("div", { class: "bnef-cards" },
      block("ear", t("Reservatórios (EAR, % do máximo; variação em p.p.)", "Reservoirs (EAR, % of maximum; change in pp)"), "ear", (x) => table(x.rows, earCols, plain)),
      block("pld", t("PLD horário (R$/MWh)", "Hourly PLD (R$/MWh)"), "pld", (x) => table(x.rows, pldCols, plain)),
      block("cmo", t("Custo marginal de operação, semanal", "Marginal cost of operation, weekly"), "cmo", (x) => table(x.rows, cmoCols, plain)),
      block("mix", t("Geração do SIN por fonte, 30 dias", "SIN generation by source, 30 days"), "mix", (x) => (x.table ? el("div", {}, table(x.table.rows, mixCols, plain), note(`${when(x.table.from)} – ${when(x.table.to)} · ${t("carga média", "average load")} ${num(x.table.load, 0)} MWmed`)) : null))),
      el("div", { class: "bnef-links" }, ...PAGES.find((p) => p.id === "grid")!.subs.filter((x) => ["curtailment", "pipeline", "research"].includes(x.id)).map((x) => el("button", { type: "button", class: "btn sm", onclick: () => go(x.id) }, t(x.pt, x.en))),
        el("button", { type: "button", class: "btn sm", onclick: () => s.v.run("ALT ONS") }, t("Carga diária (ALT ONS)", "Daily load (ALT ONS)")),
        el("button", { type: "button", class: "btn sm", onclick: () => s.go({ page: "tools", sub: "storage" }) }, t("Arbitragem com bateria", "Storage arbitrage"))));
    s.setExport(() => ({ name: "BNEF_GRID", header: [t("Bloco", "Block"), t("Subsistema", "Subsystem"), t("Data", "Date"), t("Valor", "Value")],
      rows: ["ear", "pld", "cmo"].flatMap((k) => (d[k]?.rows ?? []).map((r: any) => [k.toUpperCase(), r.sub, r.date, r.value])) }));
    const ok = ["ear", "pld", "cmo", "mix"].filter((k) => d[k]);
    s.status({ source: "ONS, CCEE", base: t(`${ok.length} de 4 blocos`, `${ok.length} of 4 blocks`), published: d.ear?.rows?.[0]?.date ?? null, ingested: ok.map((k) => d[k].fetched_at).filter(Boolean).sort()[0] ?? null,
               badge: Object.keys(d.errors ?? {}).length ? "error" : ok.some((k) => d[k].stale) ? "stale" : "fresh", badgeText: Object.keys(d.errors ?? {}).length ? t("com erro", "with errors") : t("atual", "fresh") });
  }, 60_000);
}

function pldPage(s: Screen, host: HTMLElement) {
  let sub = "SE", day = "";
  let months = 2;
  const bar = el("div", {}), a = el("div", {}), b = el("div", {});
  fill(host, bar, a, b);
  const run = () => load<any>(s, a, `/api/bnef/grid?${qs({ part: "pld", months })}`, "PLD (CCEE)", (d) => {
    const days = Object.keys(d.days).filter((x) => d.days[x][sub]);
    const draw = () => {
      if (!days.includes(day)) day = days[days.length - 1] ?? "";
      const hours: (number | null)[] = d.days[day]?.[sub] ?? [];
      const k = days.indexOf(day);
      fill(bar, line(lbl("Submercado", "Submarket"), pickField(L2(d.subs.find((x: any) => x.id === sub)?.label), () => d.subs.map((x: any): MenuItem => ({ label: L2(x.label), checked: x.id === sub, run: () => { sub = x.id; draw(); } }))),
        lbl("Dia", "Day"), el("button", { type: "button", class: "btn sm", disabled: k <= 0, "aria-label": t("Dia anterior", "Previous day"), onclick: () => { day = days[k - 1]; draw(); } }, "‹"),
        pickField(when(day), () => [...days].reverse().slice(0, 31).map((x): MenuItem => ({ label: when(x), checked: x === day, run: () => { day = x; draw(); } }))),
        el("button", { type: "button", class: "btn sm", disabled: k + 1 >= days.length, "aria-label": t("Próximo dia", "Next day"), onclick: () => { day = days[k + 1]; draw(); } }, "›"),
        lbl("Histórico", "History"), pickField(t(`${months} meses`, `${months} months`), () => [1, 2, 3, 6].map((m): MenuItem => ({ label: t(`${m} meses`, `${m} months`), checked: m === months, run: () => { months = m; run(); } })))));
      const avg = (f: (x: (number | null)[]) => number | null) => days.map((x) => [x, f(d.days[x][sub])] as [string, number | null]).filter((p): p is [string, number] => p[1] !== null);
      const vals = (x: (number | null)[]) => x.filter((y): y is number => y !== null);
      fill(a, h3(`${t("PLD por hora", "PLD by hour")} — ${L2(d.subs.find((x: any) => x.id === sub)?.label)}, ${when(day)} (R$/MWh)`),
        chart(s.v, { kind: "bar", lines: [{ key: "pld", label: ["PLD", "PLD"], points: hours.flatMap((x, i) => (x === null ? [] : [[`${String(i).padStart(2, "0")}h`, x] as [string, number]])) }], unit: "R$/MWh", digits: 2, freq: "H", height: 170 }),
        h3(t("Média, mínima e máxima do dia", "Daily average, minimum and maximum")),
        chart(s.v, { kind: "line", unit: "R$/MWh", digits: 2, freq: "D", height: 170, lines: [
          { key: "avg", label: ["Média", "Average"], points: avg((x) => { const y = vals(x); return y.length ? y.reduce((p, q) => p + q, 0) / y.length : null; }) },
          { key: "max", label: ["Máxima", "Maximum"], points: avg((x) => { const y = vals(x); return y.length ? Math.max(...y) : null; }) },
          { key: "min", label: ["Mínima", "Minimum"], points: avg((x) => { const y = vals(x); return y.length ? Math.min(...y) : null; }) }] }),
        srcLine({ source: "CCEE (CC BY 4.0)", url: d.url, at: d.ingested_at, stale: d.stale }));
      s.setExport(() => ({ name: `BNEF_PLD_${sub}`, header: [t("Dia", "Day"), ...Array.from({ length: 24 }, (_, i) => `${i}h`)], rows: days.map((x) => [x, ...d.days[x][sub]]) }));
      s.status({ source: "CCEE", base: `${sub} · R$/MWh`, published: day, ingested: d.ingested_at, badge: d.stale ? "stale" : "fresh", badgeText: d.stale ? t("desatualizado", "stale") : t("atual", "fresh") });
    };
    draw();
  }, 60_000);
  run();
}

function curtailPage(s: Screen, host: HTMLElement) {
  let months = 2;
  const bar = el("div", {}), box = el("div", {});
  fill(host, bar, box);
  const run = () => {
    fill(bar, line(lbl("Meses", "Months"), pickField(String(months), () => [1, 2, 3, 6].map((m): MenuItem => ({ label: t(`${m} (cerca de ${m * 65} MB na primeira vez)`, `${m} (about ${m * 65} MB the first time)`), checked: m === months, run: () => { months = m; run(); } })))));
    load<any>(s, box, `/api/bnef/grid?${qs({ part: "curtailment", months })}`, t("os cortes (ONS)", "curtailment (ONS)"), (d) => {
      const cell = (x: any, k: "cut" | "rate") => (x == null ? "—" : k === "cut" ? num(x.cut, 0) : x.rate == null ? "—" : `${num(x.rate * 100, 1)}%`);
      const st: Record<string, string> = { ok: "", loading: t("baixando…", "downloading…"), queued: t("na fila", "queued"), error: t("erro", "error") };
      const cols: Col<any>[] = [
        { key: "month", label: t("Mês", "Month"), fmt: (x) => `${x.slice(5)}/${x.slice(0, 4)}` },
        { key: "wc", label: t("Eólica GWh", "Wind GWh"), num: true, fmt: (_, r) => cell(r.wind, "cut"), raw: (r) => r.wind?.cut }, { key: "wr", label: t("Eólica %", "Wind %"), num: true, fmt: (_, r) => cell(r.wind, "rate"), raw: (r) => r.wind?.rate },
        { key: "sc", label: t("Solar GWh", "Solar GWh"), num: true, fmt: (_, r) => cell(r.solar, "cut"), raw: (r) => r.solar?.cut }, { key: "sr", label: t("Solar %", "Solar %"), num: true, fmt: (_, r) => cell(r.solar, "rate"), raw: (r) => r.solar?.rate },
        { key: "status", label: t("Situação", "State"), fmt: (x, r) => el("span", { title: r.error ? errText(new Error(r.error)) : "" }, st[x] || (r.provisional ? t("provisório", "provisional") : t("fechado", "closed"))) }];
      const uf: Col<any>[] = [{ key: "uf", label: "UF" }, { key: "wind", label: t("Eólica GWh", "Wind GWh"), num: true, fmt: (x) => num(x, 0) }, { key: "solar", label: t("Solar GWh", "Solar GWh"), num: true, fmt: (x) => num(x, 0) }, { key: "total", label: "Total", num: true, fmt: (x) => num(x, 0) }];
      fill(box, h3(t("Energia eólica e solar não gerada por ordem do ONS", "Wind and solar energy not generated by order of the ONS")),
        scroll(table(d.months, cols, { kit: false, sortable: false })),
        ...d.months.filter((m: any) => m.error).map((m: any) => note(`${m.month}: ${errText(new Error(m.error))}`)),
        d.lines.length ? h3(t("Por dia e motivo (GWh)", "By day and reason (GWh)")) : null,
        d.lines.length ? chart(s.v, { kind: "bar", lines: d.lines, unit: "GWh", digits: 1, freq: "D", height: 200 }) : d.status === "loading" ? loadingLine(t("os arquivos do ONS (44 + 22 MB por mês)", "the ONS files (44 + 22 MB a month)")) : null,
        d.states.length ? h3(t("Por estado", "By state")) : null, d.states.length ? scroll(table(d.states, uf, { kit: false })) : null,
        note(t("% = não gerado ÷ (gerado + não gerado) das usinas do arquivo do ONS. Soma de val_geracaonaorealizadaapurada em meias horas; o mês corrente é provisório.",
          "% = not generated ÷ (generated + not generated) of the plants in the ONS file. Sum of val_geracaonaorealizadaapurada over half hours; the current month is provisional.")),
        srcLine({ source: "ONS, restrição de operação por constrained-off", url: d.url, at: d.ingested_at }));
      s.setExport(() => tableExport("BNEF_CURTAILMENT", d.months, cols));
      s.status({ source: "ONS", base: "GWh", ingested: d.ingested_at, badge: d.status === "loading" ? "manual" : "fresh", badgeText: d.status === "loading" ? t("baixando", "downloading") : t("atual", "fresh") });
    });
  };
  run();
}

function pipelinePage(s: Screen, host: HTMLElement) {
  load<any>(s, host, "/api/bnef/grid?part=pipeline", t("a base SIGA (ANEEL, 8 MB)", "the SIGA file (ANEEL, 8 MB)"), (d) => {
    if (!d.rows.length) { fill(host, loadingLine(t("a base SIGA da ANEEL (8 MB)", "ANEEL's SIGA file (8 MB)"))); return; }
    const gw = (k: string): Col<any> => ({ key: k, label: { operating: t("Operação GW", "Operating GW"), building: t("Construção GW", "Building GW"), not_started: t("Não iniciada GW", "Not started GW") }[k]!, num: true,
      fmt: (x) => (x == null ? "—" : el("span", { title: t(`${x.n} empreendimentos`, `${x.n} plants`) }, num(x.gw, 2))), raw: (r) => r[k]?.gw });
    const cols: Col<any>[] = [{ key: "label", label: t("Tecnologia", "Technology"), fmt: (_, r) => L2(r.label), raw: (r) => L2(r.label) }, gw("operating"), gw("building"), gw("not_started")];
    const sum = (k: string) => ({ n: d.rows.reduce((a: number, r: any) => a + (r[k]?.n ?? 0), 0), gw: d.rows.reduce((a: number, r: any) => a + (r[k]?.gw ?? 0), 0) });
    const uf: Col<any>[] = [{ key: "uf", label: "UF" }, ...["operating", "building", "not_started"].map((k): Col<any> => ({ key: k, label: { operating: t("Operação GW", "Operating GW"), building: t("Construção GW", "Building GW"), not_started: t("Não iniciada GW", "Not started GW") }[k]!, num: true, fmt: (x) => (x == null ? "—" : num(x, 2)) }))];
    fill(host, h3(`${t("Projetos de geração no Brasil", "Generation projects in Brazil")} — SIGA ${when(d.date)}`),
      scroll(table(d.rows, cols, { kit: false, footer: [{ rows: [{ label: ["Total", "Total"], operating: sum("operating"), building: sum("building"), not_started: sum("not_started") }] }] })),
      h3(t("Capacidade por ano de entrada em operação (GW)", "Capacity by year of entry into operation (GW)")), chart(s.v, { kind: "bar", lines: d.lines, unit: "GW", digits: 2, freq: "A", height: 190 }),
      h3(t("Por estado", "By state")), scroll(table(d.states, uf, { kit: false })),
      note(t("Operação = potência fiscalizada; construção e não iniciada = potência outorgada. Não inclui geração distribuída. Passe o mouse para o número de empreendimentos. O ano corrente é parcial.",
        "Operating = inspected power; building and not started = granted power. Distributed generation is not included. Hover for the number of plants. The current year is partial.")),
      srcLine({ source: d.source, url: d.url, at: d.ingested_at, stale: d.stale, extra: `${t("base de", "file of")} ${when(d.date)}` }));
    s.setExport(() => tableExport("BNEF_PIPELINE", d.rows, cols));
    s.status({ source: "ANEEL SIGA", base: t(`${d.plants} empreendimentos`, `${d.plants} plants`), published: d.date, ingested: d.ingested_at, badge: d.stale ? "stale" : "fresh", badgeText: d.stale ? t("desatualizado", "stale") : t("atual", "fresh") });
  });
}

// ------------------------------------------------------------------ Other Tools | USER

const LINKS: [cmd: string, pt: string, en: string][] = [
  ["SERIES EIA:HENRYHUB", "Séries da EIA, FRED, Ipeadata… (SERIES)", "EIA, FRED, Ipeadata series… (SERIES)"], ["CALC", "Fórmulas com séries (CALC)", "Formulas on series (CALC)"], ["DSET", "Conjuntos de dados prontos (DSET)", "Ready data sets (DSET)"],
  ["ALT ONS", "Carga elétrica por subsistema (ALT)", "Electric load by subsystem (ALT)"], ["ALT ANP", "Preços de combustíveis (ALT)", "Retail fuel prices (ALT)"], ["CCRV BRENT", "Curva do Brent (CCRV)", "Brent curve (CCRV)"],
  ["COMM", "Commodities (COMM)", "Commodities (COMM)"], ["CFTC", "Posicionamento em energia (CFTC)", "Energy positioning (CFTC)"], ["TV", "TV ao vivo (TV)", "Live TV (TV)"], ["BI RENEW", "Energia renovável no BI", "Renewable Energy in BI"],
];

function otherPage(s: Screen, host: HTMLElement) {
  const mine = el("div", {});
  fill(host, h3(t("Ferramentas do terminal", "Terminal tools")),
    ...LINKS.map(([cmd, pt, en], i) => el("div", { class: "bnef-link", role: "button", tabindex: "0", onclick: () => s.v.run(cmd), onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") s.v.run(cmd); } },
      el("span", { class: "bi-rn" }, `${i + 1})`), el("span", { class: "bi-rt" }, t(pt, en)), el("span", { class: "bnef-src" }, cmd.split(" ")[0]))),
    h3(t("Meus índices (CIX)", "My indices (CIX)"), el("button", { type: "button", class: "bi-more bnef-lnk", onclick: () => s.v.run("CIX") }, t("Criar »", "Create »"))), mine);
  const names: string[] = [];
  s.setNumbers((n) => {
    const cmd = LINKS[n - 1]?.[0] ?? (names[n - 1 - LINKS.length] ? `CIX ${names[n - 1 - LINKS.length]}` : "");
    if (cmd) s.v.run(cmd);
    return !!cmd;
  });
  load<any>(s, mine, "/api/cix/saved", "CIX", (d) => {
    const rows: any[] = d.indices ?? [];
    names.splice(0, names.length, ...rows.map((r) => r.name));
    fill(mine, ...(rows.length ? rows.map((r, i) => el("div", { class: "bnef-link", role: "button", tabindex: "0", onclick: () => s.v.run(`CIX ${r.name}`), onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") s.v.run(`CIX ${r.name}`); } },
      el("span", { class: "bi-rn" }, `${LINKS.length + i + 1})`), el("span", { class: "bi-rt" }, r.name), el("span", { class: "bnef-src" }, `v${r.version}`), el("span", { class: "bi-rtime" }, date(r.created_at))))
      : [el("div", { class: "bi-empty" }, t("Nenhum índice salvo. Crie uma cesta de energia em CIX.", "No saved index. Build an energy basket in CIX."))]));
    s.status({ source: "CIX", base: t(`${rows.length} índices seus`, `${rows.length} indices of yours`), badge: "manual", badgeText: "USER" });
  });
}

export function buildPage(s: Screen, host: HTMLElement): void {
  ({ data: dataPage, tools: buildTool, neo: neoPage, evo: evoPage, transition: transitionPage, grid: gridPage, other: otherPage } as Record<string, (a: Screen, b: HTMLElement) => void>)[s.where.page]?.(s, host);
}
