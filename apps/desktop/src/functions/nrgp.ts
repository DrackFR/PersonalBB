// NRGP: physical energy prices (EIA spot), refining margins (cracks), geographic spreads, monthly world benchmarks and
// Brazilian pump prices. Worker energyprices.py: GET /api/nrgp/spot|history|cracks|spreads|global|brazil.
//   NRGP [PRECOS|CRACKS|SPREADS|GLOBAL|BRASIL]    CRKS    CARC
import { api, qs } from "../api";
import { register } from "../command";
import { t } from "../format";
import type { View } from "../types";
import { el, fill, sparkline, table } from "../ui";
import {
  align, chart, COLORS, n, notes, page, scroll, section, signed, stat, stats, status, tabBar, tabFromTails, wrap, type Prov, type Tab,
} from "./energykit";

interface Spot { id: string; group: string; unit: string; name_pt: string; name_en: string; last: number | null; date: string | null;
  d: number | null; d_pct: number | null; w_pct: number | null; m_pct: number | null; ytd_pct: number | null; y_pct: number | null; spark: number[] }
interface Series { id: string; name_pt: string; name_en: string; unit: string; points: [string, number][] }
interface Computed extends Series { last: number | null; date: string | null; d: number | null; w: number | null; m: number | null; y: number | null; avg: number | null; basis?: string }
interface Global { id: string; name_pt: string; name_en: string; unit: string; date: string; last: number; m_pct: number | null; y_pct: number | null; points: [string, number][] }
interface Pump { id: string; name_pt: string; name_en: string; unit: string; date: string; last: number; w_pct: number | null; m_pct: number | null;
  ytd_pct: number | null; low: number | null; low_uf: string | null; high: number | null; high_uf: string | null; spark: number[] }
interface Parity { uf: string; ethanol: number; gasoline: number; ratio: number }

const TABS: Tab[] = [
  { id: "spot", tails: ["PRECOS", "SPOT", "PRICES"], pt: "Preços à vista", en: "Spot prices" },
  { id: "cracks", tails: ["CRACKS"], pt: "Cracks de refino", en: "Refining cracks" },
  { id: "spreads", tails: ["SPREADS", "ARB"], pt: "Arbitragem", en: "Arbitrage" },
  { id: "global", tails: ["GLOBAL", "CARVAO", "GNL"], pt: "Carvão e gás (mensal)", en: "Coal and gas (monthly)" },
  { id: "brazil", tails: ["BRASIL", "BR", "BRAZIL"], pt: "Brasil (bombas)", en: "Brazil (pumps)" },
];

const name = (r: { name_pt: string; name_en: string }) => t(r.name_pt, r.name_en);
const HISTORY = [
  { id: "crude", pt: "Petróleo", en: "Crude", ids: ["BRENT", "WTI"] },
  { id: "gasoline", pt: "Gasolina", en: "Gasoline", ids: ["GAS_NY", "GAS_GC", "RBOB_LA"] },
  { id: "distillate", pt: "Diesel e QAV", en: "Diesel and jet", ids: ["ULSD_NY", "ULSD_GC", "CARB_LA", "JET_GC", "HO_NY"] },
  { id: "gas", pt: "Gás natural", en: "Natural gas", ids: ["HENRYHUB"] },
  { id: "ngl", pt: "Propano", en: "Propane", ids: ["PROPANE"] },
];

async function spotTab(v: View) {
  await page<{ rows: Spot[] } & Prov>(v, "EIA", "/api/nrgp/spot", (d) => {
    const host = el("div", {});
    let group = "crude";
    const draw = async () => {
      const g = HISTORY.find((x) => x.id === group)!;
      const bar = el("div", { class: "chips" }, ...HISTORY.filter((x) => x.ids.some((id) => d.rows.some((r) => r.id === id))).map((x) =>
        el("button", { type: "button", class: x.id === group ? "chip on" : "chip", onclick: () => { group = x.id; void draw(); } }, t(x.pt, x.en))));
      fill(host, bar, el("div", { class: "nrg-note" }, t("carregando…", "loading…")));
      try {
        const h = await api<{ series: Series[] }>(`/api/nrgp/history?${qs({ ids: g.ids.join(",") })}`, { signal: v.signal, timeoutMs: 120_000 });
        if (group !== g.id) return;
        const a = align(h.series.map((s) => s.points));
        fill(host, bar, chart({ labels: a.labels, lines: h.series.map((s, i) => ({ name: `${name(s)} (${s.unit})`, color: COLORS[i], values: a.values[i] })) }));
      } catch (e) {
        if (!v.signal.aborted) fill(host, bar, el("div", { class: "empty" }, String((e as Error).message ?? e)));
      }
    };
    wrap(v,
      scroll(table<Spot>(d.rows, [
        { key: "name", label: t("Produto", "Product"), fmt: (_, r) => name(r), raw: (r) => name(r) },
        { key: "last", label: t("Último", "Last"), num: true, fmt: (x) => n(x, 2) },
        { key: "unit", label: t("Unidade", "Unit") },
        { key: "d_pct", label: "1D %", num: true, fmt: (x) => signed(x, 1) },
        { key: "w_pct", label: "1S %", num: true, fmt: (x) => signed(x, 1) },
        { key: "m_pct", label: "1M %", num: true, fmt: (x) => signed(x, 1) },
        { key: "ytd_pct", label: t("Ano %", "YTD %"), num: true, fmt: (x) => signed(x, 1) },
        { key: "y_pct", label: "12M %", num: true, fmt: (x) => signed(x, 1) },
        { key: "spark", label: t("120 pregões", "120 sessions"), fmt: (_, r) => sparkline(r.spark, 90, 18), raw: () => null },
        { key: "date", label: t("Data", "Date") },
      ])),
      section(t("Histórico", "History"), host),
      notes(d, t("Preços físicos à vista publicados pela EIA (defasagem de alguns dias); não são futuros", "Physical spot prices published by the EIA (a few days late); not futures")));
    void draw();
    status(v, d, 24 * 60, t("preços à vista EIA", "EIA spot prices"));
    v.setExport(() => ({ name: "nrgp_spot", header: ["id", "name", "unit", "date", "last", "d_pct", "w_pct", "m_pct", "ytd_pct", "y_pct"],
      rows: d.rows.map((r) => [r.id, name(r), r.unit, r.date, r.last, r.d_pct, r.w_pct, r.m_pct, r.ytd_pct, r.y_pct]) }));
  });
}

function computedView(v: View, d: { rows: Computed[] } & Prov, what: string, note: string, groups: string[][]) {
  const byId = new Map(d.rows.map((r) => [r.id, r]));
  const charts = groups.map((ids) => ids.map((id) => byId.get(id)).filter((r): r is Computed => !!r)).filter((g) => g.length);
  wrap(v,
    scroll(table<Computed>(d.rows, [
      { key: "name", label: t("Spread", "Spread"), fmt: (_, r) => name(r), raw: (r) => name(r) },
      { key: "last", label: t("Último", "Last"), num: true, fmt: (x) => el("span", { class: "nrg-calc" }, n(x, 2)) },
      { key: "unit", label: t("Unidade", "Unit") },
      { key: "d", label: "1D", num: true, fmt: (x) => signed(x, 2) },
      { key: "w", label: "1S", num: true, fmt: (x) => signed(x, 2) },
      { key: "m", label: "1M", num: true, fmt: (x) => signed(x, 2) },
      { key: "y", label: "12M", num: true, fmt: (x) => signed(x, 2) },
      { key: "avg", label: t("Média da janela", "Window average"), num: true, fmt: (x) => n(x, 2) },
      { key: "basis", label: t("Base", "Basis"), fmt: (x) => (x === "futures" ? t("futuros", "futures") : t("à vista", "spot")) },
      { key: "date", label: t("Data", "Date") },
    ])),
    el("div", { class: "nrg-two" }, ...charts.map((g) => {
      const a = align(g.map((r) => r.points));
      return chart({ labels: a.labels, lines: g.map((r, i) => ({ name: `${name(r)} (${r.unit})`, color: COLORS[i], values: a.values[i] })) });
    })),
    notes(d, note));
  status(v, d, 24 * 60, what);
  v.setExport(() => ({ name: "nrgp_spreads", header: ["id", "name", "unit", "date", "last", "avg"],
    rows: d.rows.map((r) => [r.id, name(r), r.unit, r.date, r.last, r.avg]) }));
}

async function cracksTab(v: View) {
  await page<{ rows: Computed[] } & Prov>(v, "EIA", "/api/nrgp/cracks", (d) => computedView(v, d, t("cracks calculados de preços à vista EIA", "cracks computed from EIA spot prices"),
    t("Margem bruta por barril: 3-2-1 = (2·gasolina + diesel − 3·petróleo)/3; 2-1-1 = (gasolina + diesel − 2·petróleo)/2; produto em US$/gal × 42. Sem rendimento, energia ou frete",
      "Gross margin per barrel: 3-2-1 = (2·gasoline + diesel − 3·crude)/3; 2-1-1 = (gasoline + diesel − 2·crude)/2; product US$/gal × 42. No yields, fuel or freight"),
    [["321_GC", "321_NY", "321_LA"], ["211_GC", "211_NY"], ["GAS_GC", "ULSD_GC", "JET_GC"], ["HO_NY"]]));
}

async function spreadsTab(v: View) {
  await page<{ rows: Computed[] } & Prov>(v, "EIA · Yahoo Finance", "/api/nrgp/spreads", (d) => computedView(v, d, t("diferenciais entre praças", "differences between hubs"),
    t("TTF e JKM são futuros do primeiro mês (Yahoo), convertidos a US$/MMBtu pelo câmbio do dia; não incluem frete, liquefação nem regaseificação, então um diferencial positivo não é lucro de arbitragem",
      "TTF and JKM are front-month futures (Yahoo), converted to US$/MMBtu at the day's FX; freight, liquefaction and regasification are not included, so a positive spread is not an arbitrage profit"),
    [["BRENT_WTI"], ["GAS_NY_GC", "ULSD_NY_GC", "LA_GC"], ["TTF_HH", "JKM_HH"], ["JKM_TTF"]]));
}

async function globalTab(v: View) {
  await page<{ rows: Global[] } & Prov>(v, "World Bank", "/api/nrgp/global", (d) => {
    const pick = (ids: string[]) => {
      const g = d.rows.filter((r) => ids.includes(r.id));
      const a = align(g.map((r) => r.points));
      return chart({ labels: a.labels, lines: g.map((r, i) => ({ name: `${name(r)} (${r.unit})`, color: COLORS[i], values: a.values[i] })) });
    };
    wrap(v,
      scroll(table<Global>(d.rows, [
        { key: "name", label: t("Referência", "Benchmark"), fmt: (_, r) => name(r), raw: (r) => name(r) },
        { key: "last", label: t("Último", "Last"), num: true, fmt: (x) => n(x, 2) },
        { key: "unit", label: t("Unidade", "Unit") },
        { key: "m_pct", label: "1M %", num: true, fmt: (x) => signed(x, 1) },
        { key: "y_pct", label: "12M %", num: true, fmt: (x) => signed(x, 1) },
        { key: "date", label: t("Mês", "Month") },
      ])),
      el("div", { class: "nrg-two" }, pick(["coal_au", "coal_za"]), pick(["gas_us", "gas_eu", "lng_jp"])),
      notes(d, t("Médias mensais. Não há preço diário gratuito de carvão ou GNL físicos", "Monthly averages. There is no free daily physical coal or LNG price")));
    status(v, d, 31 * 24 * 60, "World Bank Pink Sheet");
    v.setExport(() => ({ name: "nrgp_global", header: ["id", "name", "unit", "month", "last", "m_pct", "y_pct"],
      rows: d.rows.map((r) => [r.id, name(r), r.unit, r.date, r.last, r.m_pct, r.y_pct]) }));
  });
}

async function brazilTab(v: View) {
  await page<{ rows: Pump[]; week: string | null; parity: Parity[] } & Prov>(v, "ANP", "/api/nrgp/brazil", (d) => {
    const pays = d.parity.filter((p) => p.ratio < 70).length;
    wrap(v,
      stats(stat(t("Semana da pesquisa", "Survey week"), d.week ?? "—"),
        stat(t("Etanol compensa (< 70%)", "Ethanol pays (< 70%)"), d.parity.length ? `${pays} / ${d.parity.length} UF` : "—")),
      scroll(table<Pump>(d.rows, [
        { key: "name", label: t("Combustível", "Fuel"), fmt: (_, r) => name(r), raw: (r) => name(r) },
        { key: "last", label: t("Média Brasil", "Brazil average"), num: true, fmt: (x) => n(x, 3) },
        { key: "unit", label: t("Unidade", "Unit") },
        { key: "w_pct", label: "1S %", num: true, fmt: (x) => signed(x, 1) },
        { key: "m_pct", label: "1M %", num: true, fmt: (x) => signed(x, 1) },
        { key: "ytd_pct", label: t("Ano %", "YTD %"), num: true, fmt: (x) => signed(x, 1) },
        { key: "low", label: t("Menor UF", "Cheapest state"), num: true, fmt: (x, r) => (r.low_uf ? `${r.low_uf} ${n(x, 3)}` : "—") },
        { key: "high", label: t("Maior UF", "Dearest state"), num: true, fmt: (x, r) => (r.high_uf ? `${r.high_uf} ${n(x, 3)}` : "—") },
        { key: "spark", label: t("52 semanas", "52 weeks"), fmt: (_, r) => sparkline(r.spark, 90, 18), raw: () => null },
      ])),
      section(t("Paridade etanol ÷ gasolina por estado", "Ethanol ÷ gasoline parity by state"),
        scroll(table<Parity>([...d.parity].sort((a, b) => a.ratio - b.ratio), [
          { key: "uf", label: "UF" },
          { key: "ethanol", label: t("Etanol R$/L", "Ethanol R$/L"), num: true, fmt: (x) => n(x, 3) },
          { key: "gasoline", label: t("Gasolina R$/L", "Gasoline R$/L"), num: true, fmt: (x) => n(x, 3) },
          { key: "ratio", label: t("Paridade", "Parity"), num: true, fmt: (x) => el("span", { class: `nrg-calc ${x < 70 ? "nrg-up" : ""}` }, `${n(x, 1)}%`) },
        ]), "tall")),
      notes(d, t("Média simples dos postos pesquisados pela ANP. PLD e CVU: ELXN", "Simple average of the stations ANP surveys. PLD and CVU: ELXN")));
    status(v, d, 24 * 60, t("pesquisa semanal de preços da ANP", "ANP weekly price survey"));
    v.setExport(() => ({ name: "nrgp_brasil", header: ["product", "unit", "week", "brazil", "low_uf", "low", "high_uf", "high"],
      rows: d.rows.map((r) => [name(r), r.unit, r.date, r.last, r.low_uf, r.low, r.high_uf, r.high]) }));
  });
}

const SCREENS: Record<string, (v: View) => Promise<void>> = { spot: spotTab, cracks: cracksTab, spreads: spreadsTab, global: globalTab, brazil: brazilTab };

async function screen(v: View, start: string) {
  const tab = tabFromTails(TABS, v.ctx.tails, start);
  tabBar(v, TABS, tab);
  await SCREENS[tab](v);
}

register({
  name: "NRGP",
  aliases: ["CRUD", "NATG", "NRGB", "ENRG", "EGAS", "OIL", "COAL", "BTU"],
  title: ["Energia: preços físicos", "Energy: physical prices"],
  tails: ["PRECOS", "SPOT", "CRACKS", "SPREADS", "ARB", "GLOBAL", "CARVAO", "GNL", "BRASIL", "BR"],
  usage: "NRGP [PRECOS | CRACKS | SPREADS | GLOBAL | BRASIL]",
  examples: ["NRGP", "NRGP CRACKS", "NRGP BRASIL"],
  help: [
    "Preços físicos de energia: petróleo WTI e Brent, gasolinas, diesel, querosene de aviação, propano e gás Henry Hub à vista (EIA), com variações e histórico. Abas: cracks de refino (3-2-1, 2-1-1 e por produto), arbitragem entre praças (Brent−WTI, NY−Golfo, TTF e JKM contra Henry Hub), carvão, GNL e gás mensais (Banco Mundial) e preços nas bombas do Brasil com a paridade do etanol (ANP). Cracks e diferenciais são calculados aqui.",
    "Physical energy prices: WTI and Brent crude, gasolines, diesel, jet fuel, propane and Henry Hub gas spot (EIA), with changes and history. Tabs: refining cracks (3-2-1, 2-1-1 and by product), arbitrage between hubs (Brent−WTI, NY−Gulf, TTF and JKM against Henry Hub), monthly coal, LNG and gas (World Bank) and Brazilian pump prices with ethanol parity (ANP). Cracks and spreads are computed here.",
  ],
  render: (v) => screen(v, "spot"),
});

register({
  name: "CRKS",
  title: ["Cracks de refino", "Refining cracks"],
  usage: "CRKS",
  examples: ["CRKS"],
  help: [
    "Margens brutas de refino calculadas dos preços à vista da EIA: 3-2-1 e 2-1-1 no Golfo, NY Harbor e Los Angeles e o crack de cada produto, em US$ por barril. Abre a aba de cracks do NRGP.",
    "Gross refining margins computed from EIA spot prices: 3-2-1 and 2-1-1 for the Gulf Coast, NY Harbor and Los Angeles and each product's crack, in US$ per barrel. Opens the cracks tab of NRGP.",
  ],
  render: (v) => screen(v, "cracks"),
});

register({
  name: "CARC",
  title: ["Arbitragem geográfica de energia", "Energy geographic arbitrage"],
  usage: "CARC",
  examples: ["CARC"],
  help: [
    "Diferenciais entre praças para o mesmo produto: Brent−WTI, gasolina e diesel NY−Golfo, Los Angeles−Golfo, TTF e JKM contra Henry Hub e JKM−TTF, sem frete nem liquefação. Abre a aba de arbitragem do NRGP.",
    "Differences between hubs for the same product: Brent−WTI, NY−Gulf gasoline and diesel, Los Angeles−Gulf, TTF and JKM against Henry Hub and JKM−TTF, without freight or liquefaction. Opens the arbitrage tab of NRGP.",
  ],
  render: (v) => screen(v, "spreads"),
});
