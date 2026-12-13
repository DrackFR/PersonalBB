// NRGP: physical energy prices (EIA spot), refining margins (cracks), geographic spreads, monthly world benchmarks and
// Brazilian pump prices; crude grades, gas hubs, MMBtu, coal and relative value are in energyphys.ts.
// Worker energyprices.py: GET /api/nrgp/spot|history|cracks|spreads|global|brazil (+ grades|hubs|btu|coal|relval).
//   NRGP [PRECOS|TIPOS|PRACAS|BTU|CRACKS|SPREADS|CARVAO|RVP|GLOBAL|BRASIL]    CRKS  CARC  CRUD  NATG  EGAS  BTU  COAL  RVP
import { api, qs } from "../api";
import { register } from "../command";
import { t } from "../format";
import type { View } from "../types";
import { el, fill, sparkline, table } from "../ui";
import {
  align, chart, COLORS, n, notes, page, scroll, section, signed, stat, stats, status, tabBar, tabFromTails, wrap, type Prov, type Tab,
} from "./energykit";
import { arbitragePanel, btuTab, coalTab, gradesTab, hubsTab, relvalTab } from "./energyphys";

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
  { id: "grades", tails: ["TIPOS", "GRADES"], pt: "Tipos de petróleo", en: "Crude grades" },
  { id: "hubs", tails: ["PRACAS", "HUBS"], pt: "Praças de gás", en: "Gas hubs" },
  { id: "btu", tails: ["BTU", "MMBTU"], pt: "Por MMBtu", en: "Per MMBtu" },
  { id: "cracks", tails: ["CRACKS"], pt: "Cracks de refino", en: "Refining cracks" },
  { id: "spreads", tails: ["SPREADS", "ARB"], pt: "Arbitragem", en: "Arbitrage" },
  { id: "coal", tails: ["CARVAO", "COAL"], pt: "Carvão", en: "Coal" },
  { id: "relval", tails: ["RVP", "RELVAL"], pt: "Valor relativo", en: "Relative value" },
  { id: "global", tails: ["GLOBAL", "GNL", "MENSAL"], pt: "Carvão e gás (mensal)", en: "Coal and gas (monthly)" },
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

function computedView(v: View, d: { rows: Computed[] } & Prov, what: string, note: string, groups: string[][], extra: HTMLElement | null = null) {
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
    extra,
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
    [["BRENT_WTI"], ["GAS_NY_GC", "ULSD_NY_GC", "LA_GC"], ["TTF_HH", "JKM_HH"], ["JKM_TTF"]], arbitragePanel(v, d.rows)));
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

const SCREENS: Record<string, (v: View) => Promise<void>> = { spot: spotTab, cracks: cracksTab, spreads: spreadsTab, global: globalTab, brazil: brazilTab,
  grades: gradesTab, hubs: hubsTab, btu: btuTab, coal: coalTab, relval: relvalTab };

async function screen(v: View, start: string) {
  const tab = tabFromTails(TABS, v.ctx.tails, start);
  tabBar(v, TABS, tab);
  await SCREENS[tab](v);
}

register({
  name: "NRGP",
  title: ["Energia: preços físicos", "Energy: physical prices"],
  tails: ["PRECOS", "SPOT", "TIPOS", "GRADES", "PRACAS", "HUBS", "BTU", "MMBTU", "CRACKS", "SPREADS", "ARB", "CARVAO", "COAL", "RVP", "GLOBAL", "GNL", "BRASIL", "BR"],
  usage: "NRGP [PRECOS | TIPOS | PRACAS | BTU | CRACKS | SPREADS | CARVAO | RVP | GLOBAL | BRASIL]",
  examples: ["NRGP", "NRGP CRACKS", "NRGP BRASIL"],
  help: [
    "Preços físicos de energia: petróleo, gasolinas, diesel, querosene de aviação, propano e gás Henry Hub à vista (EIA), com variações e histórico. Abas: tipos de petróleo (CRUD), praças de gás e eletricidade (NATG), preço por MMBtu (BTU), cracks de refino, arbitragem com calculadora de frete (CARC), carvão (COAL), valor relativo (RVP), referências mensais e bombas do Brasil (ANP). O preço físico vem das fontes públicas; o menu por fonte e os swaps OTC públicos estão em NRGB; cotações de corretoras são pagas.",
    "Physical energy prices: crude, gasolines, diesel, jet fuel, propane and Henry Hub gas spot (EIA), with changes and history. Tabs: crude grades (CRUD), gas and power hubs (NATG), price per MMBtu (BTU), refining cracks, arbitrage with a freight calculator (CARC), coal (COAL), relative value (RVP), monthly benchmarks and Brazilian pumps (ANP). Physical prices come from public sources; the menu by contributor and the public OTC swaps are in NRGB; broker quotes are paid data.",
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
    "Diferenciais entre praças para o mesmo produto (Brent−WTI, NY−Golfo, Los Angeles−Golfo, TTF e JKM contra Henry Hub) e calculadora: custo entregue de um carregamento de GNL, frete que zera a margem e margem de petróleo, gasolina e diesel com as premissas de frete, liquefação e regaseificação que você editar. Abre a aba de arbitragem do NRGP.",
    "Differences between hubs for the same product (Brent−WTI, NY−Gulf, Los Angeles−Gulf, TTF and JKM against Henry Hub) and a calculator: the delivered cost of an LNG cargo, the freight that breaks even and the margin of crude, gasoline and diesel under freight, liquefaction and regasification assumptions you edit. Opens the arbitrage tab of NRGP.",
  ],
  render: (v) => screen(v, "spreads"),
});

register({
  name: "CRUD",
  title: ["Petróleo: tipos à vista", "Crude oil: spot grades"],
  usage: "CRUD",
  examples: ["CRUD"],
  help: [
    "Tipos de petróleo: Brent e WTI (EIA), Louisiana Light Sweet (EIA), Western Canadian Select (governo de Alberta) e Dubai (Banco Mundial), com a diferença para o Brent na mesma data, °API, enxofre e histórico. Abre a aba de tipos do NRGP.",
    "Crude grades: Brent and WTI (EIA), Louisiana Light Sweet (EIA), Western Canadian Select (Government of Alberta) and Dubai (World Bank), with the difference to Brent on the same date, °API, sulphur and history. Opens the grades tab of NRGP.",
  ],
  render: (v) => screen(v, "grades"),
});

register({
  name: "NATG",
  title: ["Gás natural: preços por praça", "Natural gas: prices by hub"],
  usage: "NATG",
  examples: ["NATG"],
  help: [
    "Gás físico: Henry Hub à vista, preço à vista do Reino Unido (SAP), dez regiões dos EUA com entrega no dia seguinte (gás, eletricidade, spark spread e base contra Henry) e os futuros TTF, JKM e NYMEX. Abre a aba de praças do NRGP.",
    "Physical gas: Henry Hub spot, Britain's spot price (SAP), ten US regions for next-day delivery (gas, power, spark spread and basis to Henry) and the TTF, JKM and NYMEX futures. Opens the hubs tab of NRGP.",
  ],
  render: (v) => screen(v, "hubs"),
});

register({
  name: "EGAS",
  title: ["Gás europeu e mundial", "European and world gas"],
  usage: "EGAS",
  examples: ["EGAS"],
  help: [
    "Gás na Europa e no mundo: preço físico britânico (SAP, National Gas), TTF e JKM (futuros), Henry Hub e as praças dos EUA, em US$/MMBtu. Estocagem europeia: GFLOW EU. Abre a aba de praças do NRGP.",
    "Gas in Europe and the world: the British physical price (SAP, National Gas), TTF and JKM (futures), Henry Hub and the US hubs, in US$/MMBtu. European storage: GFLOW EU. Opens the hubs tab of NRGP.",
  ],
  render: (v) => screen(v, "hubs"),
});

register({
  name: "BTU",
  title: ["Energia por MMBtu", "Energy per MMBtu"],
  usage: "BTU",
  examples: ["BTU"],
  help: [
    "Todos os combustíveis em US$ por milhão de Btu: petróleo, derivados, propano, gás, GNL, carvão, eletricidade e bombas do Brasil, com o conteúdo de calor usado. BTU US é a ação (Peabody). Conversor de unidades: UNTC.",
    "Every fuel in US$ per million Btu: crude, products, propane, gas, LNG, coal, power and Brazilian pumps, with the heat content used. BTU US is the stock (Peabody). Unit converter: UNTC.",
  ],
  render: (v) => screen(v, "btu"),
});

register({
  name: "COAL",
  title: ["Carvão", "Coal"],
  usage: "COAL",
  examples: ["COAL"],
  help: [
    "Carvão: preços físicos semanais das bacias dos EUA (EIA), API2 Roterdã diário (futuro ICE) e médias mensais da Austrália e África do Sul (Banco Mundial). COAL US é o ativo; COAL sozinho é esta função.",
    "Coal: weekly physical prices of the US basins (EIA), daily API2 Rotterdam (ICE future) and monthly Australian and South African averages (World Bank). COAL US is the security; COAL alone is this function.",
  ],
  render: (v) => screen(v, "coal"),
});

register({
  name: "RVP",
  title: ["Valor relativo entre commodities", "Commodity relative value"],
  usage: "RVP",
  examples: ["RVP"],
  help: [
    "Relações entre commodities (Brent−WTI, petróleo÷gás, crack 3-2-1, diesel−gasolina, propano em % do WTI, ouro÷petróleo, cobre÷ouro) com média, escore Z e percentil, mais a posição líquida dos fundos na CFTC. Calculado aqui.",
    "Commodity relationships (Brent−WTI, oil÷gas, 3-2-1 crack, diesel−gasoline, propane as % of WTI, gold÷oil, copper÷gold) with average, Z-score and percentile, plus the funds' net position at the CFTC. Computed here.",
  ],
  render: (v) => screen(v, "relval"),
});
